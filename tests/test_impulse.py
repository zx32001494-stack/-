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
    """慢跌确立 1H/4H 向下，中途留一根深针，接着横一段，再收盘跌破这段平台。"""
    bars = []
    px = 120.0
    shelf = None
    for i in range(900):
        vol = 100.0
        if i == 790:
            o = px
            l = px * 0.88
            c = px - 0.05
            h = px + 0.02
            px = c
        elif i == 808:
            shelf = px
            o = shelf * 1.002
            c = shelf * 1.001
            h = shelf * 1.008
            l = shelf
            px = c
        elif 808 < i < 824:
            o = shelf * 1.002
            c = shelf * 1.001
            h = shelf * 1.008
            l = shelf
            px = c
        elif i == 830:
            # 跌破之后向上回踩，穿过挂单价，但打不到止损。
            o = px
            h = o * 1.028
            l = o * 0.996
            c = o * 1.004
            vol = 220.0
            px = c
        elif 824 <= i < 832:
            # 收盘跌破平台。高点离收盘约 1.2%，结构止损放得进 2.5%，扣费后 TP1 仍有利润。
            o = px
            c = px * 0.994
            h = c * 1.012
            l = c * 0.998
            vol = 480.0
            px = c
        elif 832 <= i < 840:
            o = px
            c = px * 1.002
            h = c * 1.004
            l = o * 0.998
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


class IncidentTests(unittest.TestCase):
    """2026-12-07 四笔纸面单的特征。新规则都不应再开。"""

    def test_wld_comp_act_are_chop_and_esp_stop_does_not_fit(self):
        wld = {
            "o": 0.2054, "h": 0.2055, "l": 0.2027, "c": 0.2039,
            "atr": 0.0021785714285714286, "atr1h": 0.0038285714285714333,
            "rvol": 1.6931392603247053, "er": 0.3113772455089817,
            "fast_low": 0.2022, "fast_high": 0.2109, "low8": 0.2044, "high8": 0.2096,
            "prev_close": 0.2054, "close_loc": 0.4285714285714314,
            "trend1h": -1, "trend4h": -1, "ret8": -0.01734939759036136,
            "dn_bars": 6, "up_bars": 0, "align": -1,
        }
        sig, why = decide_impulse(wld, quote_vol=50_000_000)
        self.assertIsNone(sig)
        self.assertIn("效率比", why)
        # 效率比够的话，这一笔也只击穿了两小时低点，没有击穿 4 小时平台。
        ranked = dict(wld)
        ranked["er"] = 0.62
        sig, why = decide_impulse(ranked, quote_vol=50_000_000)
        self.assertIsNone(sig)
        self.assertIn("4 小时", why)

        comp = {
            "o": 11.3, "h": 11.3, "l": 11.18, "c": 11.21,
            "atr": 0.11642857142857162, "atr1h": 0.2928571428571427,
            "rvol": 1.7224627928497966, "er": 0.14537444933920676,
            "fast_low": 11.27, "fast_high": 11.62, "low8": 11.27, "high8": 11.62,
            "prev_close": 11.29, "close_loc": 0.2500000000000074,
            "trend1h": -1, "trend4h": -1, "ret8": -0.01752848378615246,
            "dn_bars": 4, "up_bars": 2, "align": -1,
        }
        sig, why = decide_impulse(comp, quote_vol=50_000_000)
        self.assertIsNone(sig)
        self.assertIn("效率比", why)

        act = {
            "o": 0.010314, "h": 0.010579, "l": 0.01028, "c": 0.010513,
            "atr": 0.00015864285714285744, "atr1h": 0.0004632857142857142,
            "rvol": 1.6021509138765224, "er": 0.2739525344271898,
            "fast_low": 0.010071, "fast_high": 0.010483, "low8": 0.010071, "high8": 0.01035,
            "prev_close": 0.010311, "close_loc": 0.7792642140468229,
            "trend1h": 1, "trend4h": 1, "ret8": 0.037706050735366814,
            "dn_bars": 1, "up_bars": 5, "align": 1,
        }
        sig, why = decide_impulse(act, quote_vol=50_000_000)
        self.assertIsNone(sig)
        self.assertIn("效率比", why)

        esp = {
            "o": 0.0971, "h": 0.09997, "l": 0.09685, "c": 0.09975,
            "atr": 0.0016785714285714281, "atr1h": 0.0032064285714285693,
            "rvol": 2.496721628651891, "er": 0.5377777777777776,
            "fast_low": 0.09365, "fast_high": 0.09897, "low8": 0.09466, "high8": 0.09779,
            "prev_close": 0.09719, "close_loc": 0.9294871794871801,
            "trend1h": 1, "trend4h": 1, "ret8": 0.027397260273972712,
            "dn_bars": 2, "up_bars": 4, "align": 1,
        }
        sig, why = decide_impulse(esp, quote_vol=50_000_000)
        self.assertIsNone(sig)
        self.assertIn("止损", why)
        # 旧逻辑会把止损收到突破位下面，大约 0.98%，落在这根 K 线内部。
        self.assertLess(esp["l"], esp["c"] * (1 - 0.012))


class WalkTests(unittest.TestCase):
    def test_decline_opens_one_short_and_bounce_does_not_flip_long(self):
        bars = _down_then_leg()
        state = fresh_state()
        state["research"] = True
        state["config"]["ch02"]["autopilot"] = True
        state["config"]["ch02"]["entryMode"] = "limit"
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
        self.assertLessEqual(len(state["channels"]["ch02"]["positions"]), 1)
        held = state["channels"]["ch02"]["positions"]
        closed = state["channels"]["ch02"]["closed"]
        self.assertTrue(held or closed)
        for p in held:
            self.assertEqual(p["side"], "short")
            self.assertGreater(p["feesPaid"], 0)
        for ev in closed:
            self.assertEqual(ev["side"], "short")
            self.assertGreater(ev["fees"], 0)
        # 反弹段没有开出多单。
        self.assertTrue(all(p["side"] == "short" for p in held))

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

    def test_ch02_two_losses_cool_for_an_hour(self):
        from engine.broker import record_event
        from engine.sim import _loss_cooled

        state = fresh_state()
        self.assertEqual(state["config"]["ch02"]["lossCoolMin"], 60)
        ch = state["channels"]["ch02"]
        self.assertEqual(ch["lossCoolMin"], 60)
        record_event(
            ch,
            {
                "netPnl": -0.2, "partial": False, "closedAt": 5_000, "cashDelta": -0.2,
                "side": "short", "symbol": "WLD", "reason": "触及止损", "reasonCode": "STOP_LOSS",
                "R": -1.14, "channel": "ch02", "model": "IMPULSE",
            },
            5_000,
        )
        self.assertFalse(_loss_cooled(state, "ch02", 5_000 + 30 * 60_000))
        record_event(
            ch,
            {
                "netPnl": -0.22, "partial": False, "closedAt": 9_000, "cashDelta": -0.22,
                "side": "short", "symbol": "COMP", "reason": "触及止损", "reasonCode": "STOP_LOSS",
                "R": -1.14, "channel": "ch02", "model": "IMPULSE",
            },
            9_000,
        )
        self.assertTrue(_loss_cooled(state, "ch02", 9_000 + 15 * 60_000))
        self.assertFalse(_loss_cooled(state, "ch02", 9_000 + 60 * 60_000))
        self.assertFalse(_loss_cooled(state, "ch04", 9_000 + 15 * 60_000))


if __name__ == "__main__":
    unittest.main()
