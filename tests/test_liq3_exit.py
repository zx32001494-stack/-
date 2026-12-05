import unittest
from engine import liq3
from engine.accounting import make_position
from engine.exits import on_bar

class Liq3Exit(unittest.TestCase):
    def test_tp1_then_trail(self):
        p = liq3.params({"tp1_r": 0.8, "tp1_frac": 0.5, "trail_atr1h": 2.0, "be_buf": 2.2})
        pos = make_position(
            channel="ch01", pid="T1", inst_id="BTC-USDT-SWAP", side="short",
            entry=100.0, qty=10.0, sl=102.0, tp1=0.0, tp2=0.0, leverage=5, opened_at=0,
        )
        pos["v3"] = liq3.exit_state("short", 100.0, 102.0, 0, p)
        pos["v3Atr1h"] = 0.5
        pos["v3Trend"] = -1
        ev = on_bar(pos, {"ts": 60_000, "o": 100, "h": 100.2, "l": 98.3, "c": 98.5}, 60_000)
        self.assertEqual(ev[0]["reason"], "提前锁定波段")
        self.assertAlmostEqual(pos["qty"], 5.0)
        ev2 = on_bar(pos, {"ts": 120_000, "o": 98.5, "h": 99.95, "l": 98.4, "c": 99.9}, 120_000)
        self.assertTrue(any(e["reason"] == "追踪止盈收官" for e in ev2))
        self.assertEqual(pos["qty"], 0.0)

if __name__ == "__main__":
    unittest.main()
