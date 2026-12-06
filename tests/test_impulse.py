"""大幅波动要被看到并给出判断：能做的突破开仓，走完的和逆势反弹不开。"""

import unittest

from engine.accounting import make_position
from engine.decide import build_feature_rows, decide_dual, decide_impulse, decide_ta, judge_setups
from engine.exits import ch03_on_bar
from engine.filters import geometry_ok
from engine.panel import NOT_EVALUATED, panel_line
from engine.sim import consider_entries
from engine.store import fresh_state
from engine.universe import select_deep_scan


def bar(h, l, c=None, ts=0):
    if c is None:
        c = (h + l) / 2
    return {"h": h, "l": l, "c": c, "o": c, "ts": ts, "vol": 1}


def pos(channel, side="long", entry=100.0, sl=95.0, tp1=108.0, tp2=115.0, lev=5, qty=10, opened=0):
    return make_position(
        channel=channel, pid="T-1", inst_id="BTC-USDT-SWAP", side=side, entry=entry,
        qty=qty, sl=sl, tp1=tp1, tp2=tp2, leverage=lev, opened_at=opened,
    )


TF = 15 * 60_000


def _candle(i, o, h, l, c, vol=100.0):
    return {"ts": i * TF, "o": o, "h": h, "l": l, "c": c, "vol": vol, "confirm": True}


def _agg(bars, n):
    out = []
    for i in range(0, len(bars) - n + 1, n):
        chunk = bars[i : i + n]
        if len(chunk) < n:
            break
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


def _down_then_leg():
    """慢跌确立 1H/4H 向下，中途留一根深针，使 12 小时低点远低于后来的平台破位。"""
    bars = []
    px = 120.0
    for i in range(900):
        vol = 100.0
        if i == 790:
            o = px
            l = px * 0.88
            c = px - 0.05
            h = px + 0.02
            px = c
        elif 824 <= i < 832:
            o = px
            c = px * 0.9965
            h = o + 0.01
            l = c - 0.01
            vol = 480.0
            px = c
        elif 832 <= i < 840:
            o = px
            c = px * 1.002
            h = c + 0.04
            l = o - 0.02
            vol = 180.0
            px = c
        else:
            o = px
            c = px - 0.035
            h = o + 0.04
            l = c - 0.03
            px = c
        bars.append(_candle(i, o, h, l, c, vol))
    return bars


class UniverseTests(unittest.TestCase):
    def _book(self):
        tickers = {}
        for i in range(30):
            inst = f"FLAT{i}-USDT-SWAP"
            tickers[inst] = {"instId": inst, "quoteVol": 80_000_000 - i * 1_000_000, "chg": 0.002, "amp": 0.01}
        tickers["BTC-USDT-SWAP"] = {"instId": "BTC-USDT-SWAP", "quoteVol": 2_000_000_000, "chg": -0.01, "amp": 0.02}
        tickers["MID-USDT-SWAP"] = {"instId": "MID-USDT-SWAP", "quoteVol": 8_000_000, "chg": 0.15, "amp": 0.18}
        tickers["THIN-USDT-SWAP"] = {"instId": "THIN-USDT-SWAP", "quoteVol": 1_500_000, "chg": 0.50, "amp": 0.55}
        tickers["VEE-USDT-SWAP"] = {"instId": "VEE-USDT-SWAP", "quoteVol": 9_000_000, "chg": 0.01, "amp": 0.14}
        return tickers

    def test_liquid_mover_is_scanned_ahead_of_flat_volume(self):
        tickers = self._book()
        picked = select_deep_scan(
            tickers,
            oi_ids=["FLAT0-USDT-SWAP", "FLAT1-USDT-SWAP"],
            held=[],
            core=["BTC-USDT-SWAP"],
            cap=12,
        )
        self.assertIn("MID-USDT-SWAP", picked)
        self.assertIn("VEE-USDT-SWAP", picked)
        self.assertIn("BTC-USDT-SWAP", picked)
        self.assertNotIn("THIN-USDT-SWAP", picked)
        # 12 个名额里，异动不能被 30 个无波动的高成交额挤掉。
        self.assertLess(picked.index("MID-USDT-SWAP"), 8)

    def test_open_position_stays_even_if_illiquid(self):
        tickers = {"THIN-USDT-SWAP": {"instId": "THIN-USDT-SWAP", "quoteVol": 1000, "chg": 0.0, "amp": 0.0}}
        picked = select_deep_scan(tickers, oi_ids=[], held=["THIN-USDT-SWAP"], core=[], cap=4)
        self.assertEqual(picked, ["THIN-USDT-SWAP"])


class PanelTests(unittest.TestCase):
    def test_unevaluated_is_not_called_no_signal(self):
        text = panel_line(False, None, "")
        self.assertEqual(text, NOT_EVALUATED)
        self.assertNotIn("当前无信号", text)

    def test_evaluated_empty_keeps_no_signal_and_reason(self):
        text = panel_line(True, None, "高周期仍向下，不追反弹")
        self.assertTrue(text.startswith("当前无信号"))
        self.assertIn("不追反弹", text)

    def test_signal_names_the_side(self):
        text = panel_line(True, {"side": "short", "score": 74, "setup": "15m 顺势下跌"}, "")
        self.assertIn("空", text)
        self.assertIn("15m 顺势下跌", text)
        self.assertNotIn("当前无信号", text)


class ImpulseTests(unittest.TestCase):
    def test_shelf_break_is_a_short_and_the_old_twelve_hour_rule_is_not(self):
        bars = _down_then_leg()
        b1 = _agg(bars, 4)
        b4 = _agg(bars, 16)
        # 破位发生在平台被击穿的那几根，而不是深针所在的 12 小时低点。
        rows = build_feature_rows(bars[:832], b1, b4)
        self.assertGreater(len(rows), 50)
        hits = []
        for f in rows[-12:]:
            old = decide_ta(f)
            sig, why = decide_impulse(f, quote_vol=20_000_000)
            if sig or old:
                hits.append((f["c"], old.get("side") if old else None, sig.get("side") if sig else None, why, sig))
        shorts = [h for h in hits if h[2] == "short" or h[1] == "short"]
        self.assertTrue(shorts, hits)
        sig = next(h[4] for h in shorts if h[4])
        self.assertEqual(sig["side"], "short")
        self.assertTrue(geometry_ok(sig["side"], sig["entry"], sig["sl"], sig["tp1"]))
        self.assertLessEqual(abs(sig["entry"] - sig["sl"]) / sig["entry"], 0.025)
        self.assertGreaterEqual(abs(sig["entry"] - sig["sl"]) / sig["entry"], 0.005)

    def test_bounce_against_declining_trend_is_not_a_long(self):
        bars = _down_then_leg()[:840]
        b1 = _agg(bars, 4)
        b4 = _agg(bars, 16)
        rows = build_feature_rows(bars, b1, b4)
        bounce = rows[-1]
        self.assertGreater(bounce["c"], bounce["o"])
        sig, why = decide_impulse(bounce, quote_vol=20_000_000)
        self.assertIsNone(sig)
        self.assertIn("不追反弹", why)
        judged = judge_setups(bars, b1, b4, None, None, 20_000_000)
        self.assertTrue(judged["evaluated"])
        self.assertIsNone(judged["sig"]["ch02"])
        self.assertIn("不追反弹", judged["panel"]["ch02"])
        self.assertNotEqual(judged["panel"]["ch01"], NOT_EVALUATED)

    def test_finished_spike_and_small_cap_and_reversal_are_rejected(self):
        base = {
            "o": 90.0, "h": 91.0, "l": 79.5, "c": 80.0, "atr": 1.2,
            "fast_low": 88.0, "fast_high": 96.0, "low8": 87.0, "high8": 95.0,
            "prev_close": 89.0, "close_loc": 0.08, "trend1h": -1, "trend4h": -1,
            "rvol": 2.4, "ret8": -0.09, "dn_bars": 6, "up_bars": 0,
            "ema20_1h": 94.0, "align": -1, "er": 0.6,
        }
        sig, why = decide_impulse(base, quote_vol=40_000_000)
        self.assertIsNone(sig)
        self.assertTrue("不追" in why or "走完" in why or "走远" in why)

        fresh = dict(base)
        fresh.update({"o": 88.2, "h": 88.4, "l": 86.9, "c": 87.0, "atr": 0.7, "fast_low": 88.0, "prev_close": 88.3, "ret8": -0.025, "close_loc": 0.07})
        small, why_s = decide_impulse(fresh, quote_vol=6_000_000)
        self.assertIsNotNone(small, why_s)
        loose = dict(fresh)
        loose["trend4h"] = 0
        loose["align"] = 0
        sig_small, why_small = decide_impulse(loose, quote_vol=6_000_000)
        self.assertIsNone(sig_small)
        self.assertIn("小盘", why_small)

        green = dict(fresh)
        green.update({"o": 86.4, "c": 87.6, "h": 87.8, "l": 86.2, "close_loc": 0.85})
        sig_g, why_g = decide_impulse(green, quote_vol=40_000_000)
        self.assertIsNone(sig_g)
        self.assertIn("不追反弹", why_g)

    def test_upside_break_requires_higher_timeframe_agreement(self):
        feat = {
            "o": 100.0, "h": 102.2, "l": 99.8, "c": 102.0, "atr": 0.8,
            "fast_high": 100.6, "fast_low": 97.0, "high8": 100.4, "low8": 98.0,
            "prev_close": 100.2, "close_loc": 0.9, "trend1h": 1, "trend4h": 1,
            "rvol": 2.0, "ret8": 0.02, "dn_bars": 1, "up_bars": 5, "align": 1, "er": 0.55,
        }
        sig, why = decide_impulse(feat, quote_vol=40_000_000)
        self.assertIsNotNone(sig, why)
        self.assertEqual(sig["side"], "long")
        self.assertTrue(geometry_ok("long", sig["entry"], sig["sl"], sig["tp1"]))
        blocked = dict(feat)
        blocked["trend4h"] = -1
        sig2, why2 = decide_impulse(blocked, quote_vol=40_000_000)
        self.assertIsNone(sig2)
        self.assertIn("向下", why2)

    def test_dual_fresh_break_fits_stop_and_extended_break_does_not(self):
        fresh = {
            "c": 100.0, "o": 101.2, "h": 101.4, "l": 99.7,
            "atr": 0.4, "atr1h": 4.0, "align": -1, "er": 0.5, "rvol": 1.4,
            "ema20_1h": 103.0, "donch_hi": 110.0, "donch_lo": 100.8,
            "close_loc": 0.15, "hour_close": True,
        }
        sig, why = decide_dual(fresh)
        self.assertIsNotNone(sig, why)
        self.assertEqual(sig["side"], "short")
        self.assertLessEqual(abs(sig["entry"] - sig["sl"]) / sig["entry"], 0.025)
        far = dict(fresh)
        far.update({"c": 96.0, "o": 97.0, "h": 97.2, "l": 95.8, "donch_lo": 100.8})
        sig_far, why_far = decide_dual(far)
        self.assertIsNone(sig_far)
        self.assertIn("不追", why_far)

    def test_missing_bars_are_not_labeled_no_signal(self):
        judged = judge_setups([], [], [], None, None, None)
        self.assertFalse(judged["evaluated"])
        for text in judged["panel"].values():
            self.assertEqual(text, NOT_EVALUATED)
            self.assertNotIn("当前无信号", text)


class WalkTests(unittest.TestCase):
    def test_decline_opens_one_short_and_bounce_does_not_flip_long(self):
        bars = _down_then_leg()
        state = fresh_state()
        state["research"] = True
        state["config"]["ch02"]["autopilot"] = True
        state["config"]["ch02"]["maxPos"] = 1
        opened = []
        for i in range(760, len(bars)):
            view = bars[: i + 1]
            bundle = {
                "15m": view,
                "1H": _agg(view, 4),
                "4H": _agg(view, 16),
                "ticker": {"quoteVol": 20_000_000},
            }
            before = len(state["channels"]["ch02"]["positions"])
            consider_entries(
                state,
                "MOVE-USDT-SWAP",
                bundle,
                view[-1]["ts"] + TF,
                allow_15m=True,
                allow_1h=False,
                log_reject=False,
            )
            now_pos = state["channels"]["ch02"]["positions"]
            if len(now_pos) > before:
                opened.append(now_pos[-1])
        self.assertTrue(opened, "下跌这一腿没有开出空单")
        self.assertTrue(all(p["side"] == "short" for p in opened))
        self.assertEqual(len(state["channels"]["ch02"]["positions"]), 1)
        posn = state["channels"]["ch02"]["positions"][0]
        self.assertEqual(posn["side"], "short")
        self.assertGreater(posn["feesPaid"], 0)
        self.assertLessEqual(len(state["channels"]["ch02"]["positions"]), 1)
        # 反弹段没有把空单换成多单。
        self.assertNotEqual(posn["side"], "long")

    def test_ch03_stagnant_trade_exits_on_the_close(self):
        p = pos("ch03", sl=90, tp1=110, tp2=120, opened=0)
        held = 10 * 3600 * 1000 + 5
        ev = ch03_on_bar(p, bar(100.2, 99.8, 100.05), held, atr=1)
        self.assertEqual(ev[0]["reason"], "横盘未覆盖成本")
        self.assertEqual(ev[0]["reasonCode"], "TIME_STOP")
        self.assertAlmostEqual(ev[0]["exit"], 100.05)
        alive = pos("ch03", sl=90, tp1=110, tp2=120, opened=0)
        alive["peakMove"] = 0.02
        ev2 = ch03_on_bar(alive, bar(100.2, 99.9, 100.1), held, atr=1)
        self.assertFalse(any(e.get("reason") == "横盘未覆盖成本" for e in ev2))

    def test_ch04_two_losses_cool_for_an_hour(self):
        from engine.broker import record_event

        state = fresh_state()
        self.assertEqual(state["config"]["ch04"]["lossCoolMin"], 60)
        ch = state["channels"]["ch04"]
        self.assertEqual(ch["lossCoolMin"], 60)
        for i in range(2):
            record_event(
                ch,
                {
                    "netPnl": -0.2,
                    "partial": False,
                    "closedAt": 1_000 + i,
                    "cashDelta": -0.2,
                    "side": "short",
                    "symbol": "BTC",
                    "reason": "触及止损",
                    "reasonCode": "STOP_LOSS",
                    "R": -1,
                    "channel": "ch04",
                    "model": "AEGIS",
                },
                1_000 + i,
            )
        self.assertGreaterEqual(ch["lossCoolUntil"] - 1_001, 60 * 60_000)


if __name__ == "__main__":
    unittest.main()
