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
        self.assertEqual(ev[0]["reason"], "满6h时间止损离场")

    def test_time_stop_label_is_six_hours(self):
        self.assertEqual(CH02_TIME_STOP_MS, 6 * 3600 * 1000)

    def test_partial_then_breakeven(self):
        p = pos("ch02", tp1=108, tp2=120, sl=95)
        ev = ch02_on_bar(p, bar(108, 100, 107), 1)
        self.assertEqual(ev[0]["reason"], "阶梯锁盈止盈")
        self.assertAlmostEqual(p["qty"], 3.5)
        self.assertAlmostEqual(p["sl"], 100)
        ev = ch02_on_bar(p, bar(100.5, 100, 100.2), 2)
        self.assertEqual(ev[0]["reason"], "保本/移动止盈")

    def test_runner_to_tp2(self):
        p = pos("ch02", tp1=108, tp2=115, sl=95)
        ch02_on_bar(p, bar(111, 101, 110), 1)
        self.assertTrue(p["tp1Done"])
        self.assertAlmostEqual(p["qty"], 3.5)
        ev = ch02_on_bar(p, bar(115, 112, 114), 2)
        self.assertEqual(ev[-1]["reason"], "触及TP2全止盈")
        self.assertTrue(p["closed"])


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
