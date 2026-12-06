"""大幅波动要被看到，并且被判断。没评估过的合约不能写成当前无信号。"""

from __future__ import annotations

import unittest
from pathlib import Path

from engine.backtest import run_backtest
from engine.config import CORE_INST
from engine.decide import build_feature_rows
from engine.impulse import judge_impulse
from engine.sim import consider_entries
from engine.store import fresh_state
from engine.universe import LIQ_FLOOR, MOVER_AMP, MOVER_CHG, select_deep_scan
from engine.verdict import NO_SIGNAL, NOT_EVALUATED, channel_verdict
from engine.walkforward import prepare, run_window, split_bounds

ROOT = Path(__file__).resolve().parents[1]
TF = 15 * 60 * 1000


def _ticker(inst: str, vol: float, chg: float = 0.0, amp: float = 0.01, last: float = 1.0) -> dict:
    return {
        "instId": inst,
        "symbol": inst.split("-")[0],
        "last": last,
        "chg": chg,
        "amp": amp,
        "quoteVol": vol,
    }


def _feat(**kw) -> dict:
    base = {
        "o": 100.02,
        "h": 100.48,
        "l": 99.70,
        "c": 100.42,
        "atr": 0.40,
        "prior_high": 100.20,
        "prior_low": 99.80,
        "rvol": 2.2,
        "run8": 0.004,
        "er8": 0.55,
        "er": 0.4,
        "ema20_15": 100.0,
        "prev_h": 100.15,
        "prev_l": 99.85,
        "prev_c": 100.0,
        "drop": 0.01,
        "rip": 0.01,
        "retrace_up": 0.0,
        "retrace_dn": 0.0,
        "bars_since_low": 10,
        "bars_since_high": 4,
        "swing_low": 99.8,
        "swing_high": 100.2,
        "origin_high": 100.2,
        "origin_low": 99.8,
        "quoteVol": 20_000_000,
    }
    base.update(kw)
    return base


def _bars(n: int, px: float = 100.0, vol: float = 100.0, t0: int = 1_700_000_000_000) -> list[dict]:
    hour = 60 * 60 * 1000
    t0 = t0 - (t0 % hour)
    out = []
    for i in range(n):
        out.append(
            {
                "ts": t0 + i * TF,
                "o": px,
                "h": px + 0.20,
                "l": px - 0.20,
                "c": px + (0.05 if i % 2 == 0 else -0.05),
                "vol": vol,
                "confirm": True,
            }
        )
    return out


def _agg(bars: list[dict], n: int) -> list[dict]:
    out = []
    for i in range(0, len(bars) - n + 1, n):
        chunk = bars[i : i + n]
        out.append(
            {
                "ts": chunk[0]["ts"],
                "o": chunk[0]["o"],
                "h": max(b["h"] for b in chunk),
                "l": min(b["l"] for b in chunk),
                "c": chunk[-1]["c"],
                "vol": sum(b["vol"] for b in chunk),
                "confirm": True,
            }
        )
    return out


def _put(bars: list[dict], i: int, o: float, h: float, l: float, c: float, vol: float) -> None:
    bars[i] = {**bars[i], "o": o, "h": h, "l": l, "c": c, "vol": vol}


def _breakout(bars: list[dict], i: int, px: float = 100.0) -> None:
    _put(bars, i, px + 0.02, px + 0.48, px - 0.30, px + 0.42, 280)


def _climb(bars: list[dict], i: int, steps: int, start: float, end: float) -> None:
    for k in range(1, steps + 1):
        px = start + (end - start) * k / steps
        _put(bars, i + k, px - 0.08, px + 0.12, px - 0.12, px, 110)


def _v_reversal(bars: list[dict], i: int) -> None:
    path = [98.5, 97.2, 96.0, 95.0, 94.4, 94.1]
    for j, close in enumerate(path):
        _put(bars, i - 6 + j, close + 0.35, close + 0.55, close - 0.25, close, 100)
    _put(bars, i - 1, 94.5, 94.6, 93.8, 94.0, 100)
    _put(bars, i, 94.2, 95.9, 94.15, 95.7, 300)


def _spike(bars: list[dict], i: int, px: float = 100.0) -> None:
    _put(bars, i, px, px * 1.12, px - 0.20, px * 1.10, 400)


def _book(symbols: dict[str, list[dict]]) -> dict:
    data = {}
    for inst, bars in symbols.items():
        data[inst] = {"15m": bars, "1H": _agg(bars, 4), "4H": _agg(bars, 16), "funding": [], "oi": []}
    return data


class UniverseTests(unittest.TestCase):
    def test_liquid_mover_is_scanned_ahead_of_quiet_volume(self):
        tickers = {}
        for i in range(30):
            tickers[f"QUIET{i}-USDT-SWAP"] = _ticker(f"QUIET{i}-USDT-SWAP", vol=50_000_000 - i * 100_000, chg=0.01, amp=0.02)
        tickers["MID-USDT-SWAP"] = _ticker("MID-USDT-SWAP", vol=8_000_000, chg=0.22, amp=0.24)
        tickers["ROUND-USDT-SWAP"] = _ticker("ROUND-USDT-SWAP", vol=6_000_000, chg=0.01, amp=0.18)
        tickers["THIN-USDT-SWAP"] = _ticker("THIN-USDT-SWAP", vol=LIQ_FLOOR - 1, chg=0.40, amp=0.45)
        tickers["OPEN-USDT-SWAP"] = _ticker("OPEN-USDT-SWAP", vol=100_000, chg=0.02, amp=0.03)
        for inst in CORE_INST:
            tickers[inst] = _ticker(inst, vol=400_000_000, chg=0.01, amp=0.03)
        picked = select_deep_scan(tickers, {}, ["HELD-USDT-SWAP", "OPEN-USDT-SWAP"], CORE_INST)
        self.assertIn("MID-USDT-SWAP", picked["symbols"])
        self.assertIn("MID-USDT-SWAP", picked["movers"])
        self.assertIn("ROUND-USDT-SWAP", picked["movers"])
        self.assertNotIn("THIN-USDT-SWAP", picked["symbols"])
        self.assertIn(CORE_INST[0], picked["symbols"])
        self.assertIn("QUIET0-USDT-SWAP", picked["head_vol"])
        # 持仓合约不在行情里就不会硬塞进去。
        self.assertNotIn("HELD-USDT-SWAP", picked["symbols"])
        self.assertIn("OPEN-USDT-SWAP", picked["symbols"])
        self.assertNotIn("OPEN-USDT-SWAP", picked["movers"])
        vol_rank = [t["instId"] for t in sorted(tickers.values(), key=lambda t: t["quoteVol"], reverse=True)]
        self.assertGreater(vol_rank.index("MID-USDT-SWAP"), 12)
        self.assertNotIn("WOO", Path(ROOT / "engine/universe.py").read_text())
        self.assertNotIn("JELLY", Path(ROOT / "engine/impulse.py").read_text())

    def test_thresholds_stay_a_floor(self):
        self.assertGreaterEqual(LIQ_FLOOR, 5_000_000)
        self.assertGreaterEqual(MOVER_CHG, 0.08)
        self.assertGreaterEqual(MOVER_AMP, 0.12)


class VerdictTests(unittest.TestCase):
    def test_unevaluated_is_not_called_no_signal(self):
        missed = channel_verdict(False, None, "不在流动性标的池")
        self.assertEqual(missed["headline"], NOT_EVALUATED)
        self.assertNotEqual(missed["headline"], NO_SIGNAL)
        judged = channel_verdict(True, None, "没有新鲜突破、V型收回或未走完的动量")
        self.assertEqual(judged["headline"], NO_SIGNAL)
        taken = channel_verdict(True, {"side": "long", "score": 72, "setup": "15m 新鲜突破"}, "")
        self.assertIn("新鲜突破", taken["headline"])
        self.assertNotIn(NO_SIGNAL, taken["headline"])

    def test_panel_source_checks_evaluation_before_no_signal(self):
        text = (ROOT / "web/js/main.js").read_text(encoding="utf-8")
        fn = text.split("function signalHeadline", 1)[1].split("function paintSignal", 1)[0]
        self.assertLess(fn.index("本轮未评估"), fn.index("当前无信号"))
        self.assertIn("!row", fn)
        self.assertIn("ev.ran === false", fn)


class ImpulseRuleTests(unittest.TestCase):
    def test_fresh_breakout_is_taken_and_finished_spike_is_refused(self):
        fresh = judge_impulse(_feat(), allow=("breakout",))
        self.assertTrue(fresh["take"], fresh["reason"])
        self.assertEqual(fresh["kind"], "breakout")
        self.assertEqual(fresh["signal"]["side"], "long")
        spike = judge_impulse(_feat(o=100, h=112, l=99.8, c=110, run8=0.18, prior_high=100.2), allow=("breakout",))
        self.assertFalse(spike["take"])
        self.assertIn("不追", spike["reason"])

    def test_short_breakout_is_symmetric(self):
        sig = judge_impulse(
            _feat(o=99.98, h=100.30, l=99.52, c=99.58, prior_high=100.2, prior_low=99.80, run8=-0.004),
            allow=("breakout",),
        )
        self.assertTrue(sig["take"], sig["reason"])
        self.assertEqual(sig["signal"]["side"], "short")

    def test_v_reversal_early_is_taken_late_is_refused(self):
        early = judge_impulse(
            _feat(
                o=94.2, h=95.9, l=94.15, c=95.7, atr=1.2, rvol=2.4,
                drop=0.064, rip=0.01, retrace_up=0.30, bars_since_low=1,
                swing_low=93.8, origin_high=100.2, prev_h=94.6, run8=-0.04,
            ),
            allow=("v_reversal",),
        )
        self.assertTrue(early["take"], early["reason"])
        self.assertEqual(early["kind"], "v_reversal")
        late = judge_impulse(
            _feat(
                o=98.4, h=99.2, l=98.2, c=99.0, atr=1.2, rvol=2.0,
                drop=0.064, retrace_up=0.82, bars_since_low=2,
                swing_low=93.8, origin_high=100.2, prev_h=98.0, run8=-0.01,
            ),
            allow=("v_reversal",),
        )
        self.assertFalse(late["take"])
        self.assertIn("不追", late["reason"])

    def test_momentum_needs_room_and_an_ema_hold(self):
        ok = judge_impulse(
            _feat(
                o=104.15, h=104.7, l=104.05, c=104.55, atr=0.8, ema20_15=104.0,
                rvol=1.5, run8=0.045, er8=0.62, prior_high=106.0, prior_low=100.0,
            ),
            allow=("momentum",),
        )
        self.assertTrue(ok["take"], ok["reason"])
        late = judge_impulse(_feat(run8=0.12, ema20_15=104.0, c=108, o=107, h=108.4, l=106.5, prior_high=110), allow=("momentum",))
        self.assertFalse(late["take"])
        self.assertIn("不追", late["reason"])

    def test_cost_and_liquidity_block_the_entry(self):
        thin = judge_impulse(_feat(quoteVol=1_000_000), allow=("breakout",))
        self.assertFalse(thin["take"])
        self.assertIn("流动性", thin["reason"])
        wide = judge_impulse(_feat(l=90, h=100.5, o=99, c=100.42, atr=2), allow=("breakout",))
        self.assertFalse(wide["take"])
        self.assertTrue(wide["reason"])

    def test_feature_pipeline_sees_the_same_bar(self):
        bars = _bars(360)
        _breakout(bars, 359)
        px = 100.0
        _spike(bars, 300, px)
        data_1h = _agg(bars, 4)
        data_4h = _agg(bars, 16)
        rows = build_feature_rows(bars, data_1h, data_4h)
        by_ts = {r["ts"]: r for r in rows}
        fresh = judge_impulse(by_ts[bars[359]["ts"]], allow=("breakout",))
        self.assertTrue(fresh["take"], fresh["reason"])
        blown = judge_impulse(by_ts[bars[300]["ts"]], allow=("breakout",))
        self.assertFalse(blown["take"], blown)
        self.assertIn("不追", blown["reason"])
        bars_v = _bars(360)
        _v_reversal(bars_v, 350)
        rows_v = build_feature_rows(bars_v, _agg(bars_v, 4), _agg(bars_v, 16))
        got = judge_impulse({r["ts"]: r for r in rows_v}[bars_v[350]["ts"]], allow=("v_reversal",))
        self.assertTrue(got["take"], got["reason"])


class WalkForwardTests(unittest.TestCase):
    def _market(self):
        n = 1200
        brk = _bars(n)
        vrv = _bars(n)
        spk = _bars(n)
        for i in (480, 820, 1050):
            _breakout(brk, i)
            _climb(brk, i, 8, 100.5, 102.3)
        for i in (560, 1100):
            _v_reversal(vrv, i)
            _climb(vrv, i, 10, 96.0, 100.4)
        for i in (640, 1120):
            _spike(spk, i)
        return _book({
            "BRK-USDT-SWAP": brk,
            "VRV-USDT-SWAP": vrv,
            "SPK-USDT-SWAP": spk,
        })

    def test_segments_see_and_judge_without_chasing(self):
        data = self._market()
        feats, t0, t1 = prepare(data)
        self.assertGreater(len(feats["BRK-USDT-SWAP"]), 100)
        judgments = {"breakout": [], "v": [], "spike": []}
        for inst, kind, marker in (
            ("BRK-USDT-SWAP", "breakout", "breakout"),
            ("VRV-USDT-SWAP", "v_reversal", "v"),
            ("SPK-USDT-SWAP", "breakout", "spike"),
        ):
            for ts, row in feats[inst].items():
                judged = judge_impulse(row, allow=(kind,))
                if marker == "breakout" and judged["take"]:
                    judgments["breakout"].append(ts)
                elif marker == "v" and judged["take"] and judged["kind"] == "v_reversal":
                    judgments["v"].append(ts)
                elif marker == "spike" and (not judged["take"]) and "不追" in judged["reason"] and row["c"] > 105:
                    judgments["spike"].append(ts)
        bounds = split_bounds(t0, t1)
        for name in ("IS", "OOS"):
            a, b = bounds[name]
            self.assertTrue(any(a <= ts < b for ts in judgments["breakout"]), name)
            self.assertTrue(any(a <= ts < b for ts in judgments["v"]), name)
            self.assertTrue(any(a <= ts < b for ts in judgments["spike"]), name)
        state = run_window(feats, data, t0, t1 + 1, only={"ch02", "ch03"})
        closed = state["channels"]["ch02"]["closed"] + state["channels"]["ch03"]["closed"]
        impulse = [t for t in closed if t.get("model") == "IMPULSE"]
        self.assertTrue(impulse)
        self.assertTrue(all(t["fees"] > 0 for t in impulse))
        self.assertNotIn("SPK-USDT-SWAP", {t["instId"] for t in closed})
        setups = {t.get("setup") for t in impulse}
        self.assertTrue(any("突破" in (s or "") for s in setups))
        self.assertTrue(any("V" in (s or "") for s in setups))
        nets = [t["netPnl"] for t in impulse]
        wins = [n for n in nets if n > 0]
        self.assertGreater(sum(nets), 0)
        self.assertGreaterEqual(len(wins) / len(nets), 0.5)
        for cid in ("ch02", "ch03"):
            self.assertEqual(state["config"][cid]["equity"], 10.0)
            self.assertEqual(state["config"][cid]["maxPos"], 1)
            self.assertLessEqual(len(state["channels"][cid]["positions"]), 1)

    def test_engine_opens_one_paper_position_and_skips_the_spike(self):
        bars = _bars(320)
        _breakout(bars, 319)
        other = _bars(320)
        _breakout(other, 319)
        spike = _bars(320)
        _spike(spike, 319)
        state = fresh_state()
        state["research"] = True

        def bundle(inst, series, vol):
            return {
                "15m": series,
                "1H": _agg(series, 4),
                "4H": _agg(series, 16),
                "ticker": {"quoteVol": vol, "chg": 0.1},
                "oiChg": None,
            }

        now = bars[-1]["ts"] + TF
        consider_entries(state, "BRK-USDT-SWAP", bundle("BRK-USDT-SWAP", bars, 20_000_000), now, allow_15m=True, allow_1h=True, log_reject=False)
        consider_entries(state, "OTH-USDT-SWAP", bundle("OTH-USDT-SWAP", other, 20_000_000), now, allow_15m=True, allow_1h=True, log_reject=False)
        consider_entries(state, "SPK-USDT-SWAP", bundle("SPK-USDT-SWAP", spike, 20_000_000), now, allow_15m=True, allow_1h=True, log_reject=False)
        thin_verdicts = {}
        consider_entries(
            state, "THIN-USDT-SWAP", bundle("THIN-USDT-SWAP", bars, 1_000_000), now,
            allow_15m=True, allow_1h=True, log_reject=False, verdicts=thin_verdicts,
        )
        self.assertTrue(thin_verdicts["ch03"]["ran"])
        self.assertEqual(thin_verdicts["ch03"]["headline"], "当前无信号")
        self.assertIn("流动性", thin_verdicts["ch03"]["reason"])
        held = [p["instId"] for p in state["channels"]["ch03"]["positions"]]
        self.assertEqual(held, ["BRK-USDT-SWAP"])
        self.assertGreater(state["channels"]["ch03"]["positions"][0]["feesPaid"], 0)
        self.assertEqual(state["channels"]["ch03"]["positions"][0]["model"], "IMPULSE")
        self.assertEqual(state["config"]["ch03"]["maxPos"], 1)
        self.assertEqual(state["config"]["ch03"]["equity"], 10.0)
        seeded = fresh_state()
        seeded["research"] = True
        done = run_backtest(_book({"BRK-USDT-SWAP": bars, "SPK-USDT-SWAP": spike}), state=seeded)
        names = {t["instId"] for ch in done["channels"].values() for t in ch["closed"]}
        names |= {p["instId"] for ch in done["channels"].values() for p in ch["positions"]}
        self.assertIn("BRK-USDT-SWAP", names)
        self.assertNotIn("SPK-USDT-SWAP", names)


if __name__ == "__main__":
    unittest.main()
