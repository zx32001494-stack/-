import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine.accounting import make_position
from engine.exits import ch01_on_bar, ch02_on_bar, ch03_on_bar, ch04_lock_ratio, ch04_on_bar
from engine.config import CH02_TIME_STOP_MS


def bar(h, l, c=None, ts=0):
    if c is None:
        c = (h + l) / 2
    return {"h": h, "l": l, "c": c, "o": c, "ts": ts, "vol": 1}


def pos(channel, side="long", entry=100.0, sl=95.0, tp1=108.0, tp2=115.0, lev=5, qty=10, opened=0):
    return make_position(
        channel=channel,
        pid="T-1",
        inst_id="BTC-USDT-SWAP",
        side=side,
        entry=entry,
        qty=qty,
        sl=sl,
        tp1=tp1,
        tp2=tp2,
        leverage=lev,
        opened_at=opened,
    )


class Ch04Rules(unittest.TestCase):
    def test_hard_stop(self):
        p = pos("ch04", sl=96.2, lev=3, tp1=102.5, tp2=105)
        ev = ch04_on_bar(p, bar(100, 96.2, 97), 1)
        self.assertEqual(len(ev), 1)
        self.assertEqual(ev[0]["reasonCode"], "STOP_LOSS")
        self.assertTrue(p["closed"])
        self.assertLess(ev[0]["netPnl"], 0)

    def test_breakeven_shield(self):
        p = pos("ch04", sl=96.2, lev=3)
        ev = ch04_on_bar(p, bar(101.5, 100.2, 101.2), 1)
        self.assertEqual(ev, [])
        self.assertTrue(p["beDone"])
        self.assertAlmostEqual(p["sl"], 100.12)
        ev = ch04_on_bar(p, bar(101.2, 100.12, 100.4), 2)
        self.assertEqual(ev[0]["reasonCode"], "BREAKEVEN_PROFIT_SHIELD")
        self.assertAlmostEqual(ev[0]["exit"], 100.12)
        # 0.12% 锁盈对冲大部分往返成本，亏损远小于初始止损
        self.assertGreater(ev[0]["netPnl"], -5)

    def test_trail_locks_65pct_at_6pct_roe(self):
        p = pos("ch04", sl=96.2, lev=3)
        ch04_on_bar(p, bar(102, 100.4, 101.6), 1)
        self.assertTrue(p["trailOn"])
        self.assertAlmostEqual(p["peakRoe"], 0.02 * 3)
        self.assertAlmostEqual(ch04_lock_ratio(0.06), 0.65)
        self.assertAlmostEqual(p["sl"], 100 + 0.65 * 2)
        ev = ch04_on_bar(p, bar(101.8, p["sl"], 101.5), 2)
        self.assertEqual(ev[0]["reasonCode"], "TRAILING_PROFIT_LOCK")

    def test_trail_ratio_ramps_to_75(self):
        self.assertAlmostEqual(ch04_lock_ratio(0.12), 0.75)
        self.assertAlmostEqual(ch04_lock_ratio(0.09), 0.70)

    def test_tp1_tp2_partials_and_tighter_stop(self):
        p = pos("ch04", sl=96.2, lev=3, qty=10)
        ev = ch04_on_bar(p, bar(102.5, 100, 102), 1)
        self.assertEqual(ev[0]["reasonCode"], "TP1_PARTIAL")
        self.assertAlmostEqual(ev[0]["qty"], 3.5)
        self.assertAlmostEqual(p["qty"], 6.5)
        self.assertGreaterEqual(p["sl"], 100.6)
        ev = ch04_on_bar(p, bar(105, 102, 104), 2)
        self.assertEqual(ev[0]["reasonCode"], "TP2_PARTIAL")
        self.assertAlmostEqual(ev[0]["qty"], 3.5)
        self.assertAlmostEqual(p["qty"], 3.0)
        # 尾仓止损至少抬到 TP1，追踪若更紧则更高
        self.assertGreaterEqual(p["sl"], 102.5)

    def test_stop_does_not_widen(self):
        p = pos("ch04", sl=99, lev=3)
        p["sl"] = 101
        p["slKind"] = "be"
        p["beDone"] = True
        ch04_on_bar(p, bar(100.4, 100.2, 100.3), 1)
        self.assertGreaterEqual(p["sl"], 101)


class Ch02Rules(unittest.TestCase):
    def test_stop(self):
        p = pos("ch02")
        ev = ch02_on_bar(p, bar(101, 95, 96), 1)
        self.assertEqual(ev[0]["reason"], "触及止损")

    def test_time_stop(self):
        p = pos("ch02", opened=0)
        ev = ch02_on_bar(p, bar(101, 99, 100.4), CH02_TIME_STOP_MS + 5)
        hours = CH02_TIME_STOP_MS // (3600 * 1000)
        self.assertEqual(ev[0]["reason"], f"满{hours}h时间止损离场")

    def test_time_stop_is_eighteen_hours(self):
        self.assertEqual(CH02_TIME_STOP_MS, 18 * 3600 * 1000)

    def test_trail_arms_after_one_r_and_uses_one_hour_atr(self):
        p = pos("ch02", entry=100, sl=98, tp1=110, tp2=120)
        p["openedAt"] = 0
        quiet = {"o": 100, "h": 101.5, "l": 99.5, "c": 101, "atr1h": 1.0, "trend1h": 1}
        self.assertEqual(ch02_on_bar(p, quiet, 1), [])
        self.assertAlmostEqual(p["sl"], 98)
        armed = {"o": 101, "h": 103, "l": 100.5, "c": 102.5, "atr1h": 1.0, "trend1h": 1}
        self.assertEqual(ch02_on_bar(p, armed, 2), [])
        self.assertAlmostEqual(p["sl"], 101.5)
        hit = {"o": 102, "h": 102.2, "l": 100.9, "c": 101.2, "atr1h": 1.0, "trend1h": 1}
        ev = ch02_on_bar(p, hit, 3)
        self.assertEqual(ev[0]["reason"], "1H追踪止盈")
        self.assertAlmostEqual(ev[0]["exit"], 101.5)

    def test_trend_flip_exits_at_the_close(self):
        p = pos("ch02", entry=100, sl=97, tp1=110, tp2=120)
        p["openedAt"] = 0
        ev = ch02_on_bar(p, {"o": 100.2, "h": 100.8, "l": 99.6, "c": 99.9, "atr1h": 1.0, "trend1h": -1}, 2)
        self.assertEqual(ev[0]["reason"], "1H趋势翻转离场")
        self.assertAlmostEqual(ev[0]["exit"], 99.9)

    def test_fill_bar_does_not_trail_on_the_earlier_high(self):
        p = pos("ch02", entry=100, sl=98, tp1=110, tp2=120)
        p["openedAt"] = 5
        ev = ch02_on_bar(p, {"o": 101, "h": 104, "l": 99.2, "c": 100.1, "atr1h": 1.0, "trend1h": 1}, 5)
        self.assertEqual(ev, [])
        self.assertAlmostEqual(p["sl"], 98)


class Ch02FeeAndFill(unittest.TestCase):
    def test_post_only_waits_for_a_later_bar_and_cancels_a_gap(self):
        from engine.broker import fill_plans, post_only_touch
        from engine.config import COST_RATE, MAKER
        from engine.store import fresh_state

        plan = {
            "instId": "BTC-USDT-SWAP", "symbol": "BTC", "side": "long", "entry": 99.0,
            "sl": 97.0, "tp1": 103.0, "tp2": 107.0, "qty": 1.0, "margin": 5.0, "leverage": 2,
            "order": "limit", "postOnly": True, "afterTs": 1_000, "expiry": 9_000_000,
            "entryRate": MAKER, "exitMode": "trail", "model": "IMPULSE", "score": 70,
            "setup": "15m 顺势上涨", "note": "", "components": {},
        }
        self.assertEqual(post_only_touch(plan, {"ts": 1_000, "o": 100, "h": 101, "l": 98, "c": 99}), "wait")
        self.assertEqual(post_only_touch(plan, {"ts": 2_000, "o": 98.5, "h": 99.5, "l": 98.0, "c": 99}), "cancel")
        self.assertEqual(post_only_touch(plan, {"ts": 2_000, "o": 100, "h": 100.4, "l": 99.2, "c": 99.6}), "wait")
        self.assertEqual(post_only_touch(plan, {"ts": 2_000, "o": 100, "h": 100.2, "l": 98.8, "c": 99.4}), "fill")

        state = fresh_state()
        state["config"]["ch02"]["autopilot"] = True
        ch = state["channels"]["ch02"]
        ch["plans"] = [dict(plan)]
        fill_plans(state, "ch02", "BTC-USDT-SWAP", {"ts": 1_000, "o": 100, "h": 101, "l": 97, "c": 99}, 1_000 + 15 * 60_000)
        self.assertEqual(len(ch["positions"]), 0)
        self.assertEqual(len(ch["plans"]), 1)
        fill_plans(state, "ch02", "BTC-USDT-SWAP", {"ts": 2_000, "o": 100, "h": 100.5, "l": 98.5, "c": 99.2}, 2_000 + 15 * 60_000)
        self.assertEqual(len(ch["positions"]), 1)
        posn = ch["positions"][0]
        self.assertAlmostEqual(posn["entryFeeLeft"], 99.0 * MAKER)
        self.assertAlmostEqual(posn["exitRate"], COST_RATE)
        self.assertGreater(posn["exitRate"], posn["entryFeeLeft"] / (99.0 * posn["qty"]))

    def test_stop_exit_pays_taker_not_maker(self):
        from engine.config import COST_RATE, MAKER

        p = pos("ch02", entry=100, sl=98, qty=2, opened=0)
        p["exitRate"] = COST_RATE
        p["entryFeeLeft"] = 100 * 2 * MAKER
        ev = ch02_on_bar(p, {"o": 100, "h": 100.2, "l": 97.5, "c": 98.2, "atr1h": 1.0, "trend1h": 1}, 10)
        self.assertEqual(ev[0]["reason"], "触及止损")
        exit_fee = 98 * 2 * COST_RATE
        self.assertAlmostEqual(ev[0]["fees"], 100 * 2 * MAKER + exit_fee)


class Ch03Rules(unittest.TestCase):
    def test_stop_partial_and_lock(self):
        p = pos("ch03", sl=96, tp1=104, tp2=120)
        ev = ch03_on_bar(p, bar(100, 96, 97), 1, atr=1)
        self.assertEqual(ev[0]["reasonCode"], "STOP_LOSS")
        p = pos("ch03", sl=96, tp1=104, tp2=120)
        ev = ch03_on_bar(p, bar(104, 100, 103), 1, atr=1)
        self.assertEqual(ev[0]["reasonCode"], "TP1_PARTIAL")
        self.assertAlmostEqual(p["qty"], 3.5)
        self.assertTrue(p["t1Lock"])
        self.assertGreaterEqual(p["sl"], 100.6)
        ev = ch03_on_bar(p, bar(103, p["sl"], 101), 2, atr=1)
        self.assertEqual(ev[0]["reason"], "ATR 移动止盈")
        self.assertEqual(ev[0]["reasonCode"], "TRAIL_STOP")


class Ch01Rules(unittest.TestCase):
    def test_stop_and_target(self):
        p = pos("ch01", sl=95, tp1=108, tp2=114)
        ev = ch01_on_bar(p, bar(101, 95, 96), 1, atr=1)
        self.assertEqual(ev[0]["reason"], "触及止损")
        p = pos("ch01", sl=95, tp1=108, tp2=114)
        ev = ch01_on_bar(p, bar(114, 100, 112), 1, atr=1)
        self.assertEqual(ev[0]["reason"], "提前锁定波段")
        self.assertEqual(ev[-1]["reason"], "止盈落袋")
        self.assertTrue(p["closed"])

    def test_partial_locks_half(self):
        p = pos("ch01", sl=95, tp1=105, tp2=130)
        ev = ch01_on_bar(p, bar(105, 100, 104), 1, atr=10)
        self.assertEqual(ev[0]["reason"], "提前锁定波段")
        self.assertAlmostEqual(p["qty"], 3.5)
        self.assertAlmostEqual(p["sl"], 100)

    def test_scale_roundtrip_exit(self):
        p = pos("ch01", sl=95, tp2=130)
        p["layers"] = 2
        ch01_on_bar(p, bar(103.5, 100.2, 103), 1, atr=10)
        self.assertEqual(p["slKind"], "scale")
        self.assertAlmostEqual(p["sl"], 100)
        ev = ch01_on_bar(p, bar(101, 100, 100.4), 2, atr=10)
        self.assertEqual(ev[0]["reason"], "加仓后回本离场")


if __name__ == "__main__":
    unittest.main()
