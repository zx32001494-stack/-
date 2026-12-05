import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine.accounting import (
    cap_stop,
    funding_cash,
    gross_pnl,
    make_position,
    mark_upl,
    net_pnl,
    r_multiple,
    realize,
    scale_in,
    side_cost,
    tp_covers_cost,
)
from engine.config import COST_RATE


class FeeTests(unittest.TestCase):
    def test_cost_rate_is_taker_plus_slippage(self):
        self.assertAlmostEqual(COST_RATE, 0.0005 + 0.00015)

    def test_side_cost(self):
        self.assertAlmostEqual(side_cost(10_000), 6.5)

    def test_long_short_gross(self):
        self.assertAlmostEqual(gross_pnl("long", 100, 110, 2), 20)
        self.assertAlmostEqual(gross_pnl("short", 100, 90, 2), 20)
        self.assertAlmostEqual(gross_pnl("short", 100, 110, 2), -20)

    def test_net_and_r(self):
        gross = gross_pnl("long", 100, 110, 1)
        fees = side_cost(100) + side_cost(110)
        net = net_pnl(gross, fees, 0)
        self.assertAlmostEqual(fees, 210 * COST_RATE)
        self.assertAlmostEqual(net, 10 - 210 * COST_RATE)
        self.assertAlmostEqual(r_multiple(net, 100, 95, 1), net / 5)

    def test_funding_sign(self):
        self.assertAlmostEqual(funding_cash("long", 10_000, 0.0001), -1)
        self.assertAlmostEqual(funding_cash("short", 10_000, 0.0001), 1)
        self.assertAlmostEqual(funding_cash("long", 10_000, -0.0002), 2)

    def test_tp_must_clear_round_trip(self):
        qty = 1
        entry = 100
        # 往返成本约 0.13%，0.05% 的目标不够
        self.assertFalse(tp_covers_cost("long", entry, 100.05, qty))
        self.assertTrue(tp_covers_cost("long", entry, 101.0, qty))
        self.assertFalse(tp_covers_cost("short", entry, 100.5, qty))
        self.assertTrue(tp_covers_cost("short", entry, 99.0, qty))

    def test_stop_cap_3_8pct(self):
        self.assertAlmostEqual(cap_stop("long", 100, 90, 0.038), 96.2)
        self.assertAlmostEqual(cap_stop("short", 100, 110, 0.038), 103.8)
        self.assertAlmostEqual(cap_stop("long", 100, 98, 0.038), 98)

    def test_open_and_close_cash_conservation(self):
        pos = make_position(
            channel="ch02",
            pid="TA-1",
            inst_id="BTC-USDT-SWAP",
            side="long",
            entry=100,
            qty=10,
            sl=95,
            tp1=108,
            tp2=115,
            leverage=5,
            opened_at=0,
        )
        entry_fee = 100 * 10 * COST_RATE
        self.assertAlmostEqual(pos["entryFeeLeft"], entry_fee)
        cash = 100_000 - entry_fee
        upl = mark_upl(pos, 100)
        # 入场价上预扣平仓成本
        self.assertAlmostEqual(upl, -side_cost(1000))
        ev = realize(pos, 10, 110, "触及TP2全止盈", "TP2", 3_600_000)
        cash += ev["cashDelta"]
        self.assertAlmostEqual(ev["grossPnl"], 100)
        self.assertAlmostEqual(ev["fees"], entry_fee + side_cost(1100))
        self.assertAlmostEqual(ev["netPnl"], ev["grossPnl"] - ev["fees"])
        self.assertAlmostEqual(cash, 100_000 + ev["netPnl"])
        self.assertTrue(pos["closed"])

    def test_scale_in_average_and_fee(self):
        pos = make_position(
            channel="ch01",
            pid="LQ-1",
            inst_id="ETH-USDT-SWAP",
            side="long",
            entry=100,
            qty=4,
            sl=95,
            tp1=110,
            tp2=120,
            leverage=5,
            opened_at=0,
        )
        fee = scale_in(pos, 99, 6)
        self.assertAlmostEqual(fee, 99 * 6 * COST_RATE)
        self.assertAlmostEqual(pos["entry"], (100 * 4 + 99 * 6) / 10)
        self.assertAlmostEqual(pos["qty"], 10)
        self.assertEqual(pos["layers"], 2)
        self.assertLess(pos["sl"], pos["entry"])


if __name__ == "__main__":
    unittest.main()
