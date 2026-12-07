"""1 小时突破：横盘不做，只顺 4 小时，止损在 ATR 外面。"""

import unittest

from engine.exits import ch02_on_bar
from engine.htf import build_htf_rows, htf_signal
from engine.accounting import make_position


def _row(**kw):
    base = {
        "c": 100.0,
        "o": 99.2,
        "h": 100.4,
        "l": 98.8,
        "atr": 0.8,
        "trend4h": 1,
        "don": {48: (99.4, 96.0)},
    }
    base.update(kw)
    return base


class HtfSignalTests(unittest.TestCase):
    def test_flat_trend_does_not_trade(self):
        sig, why = htf_signal(_row(trend4h=0), None, don=48, atr_mult=2.0, fund_max=0.0)
        self.assertIsNone(sig)
        self.assertIn("趋势", why)

    def test_long_break_and_short_break(self):
        sig, why = htf_signal(_row(), None, don=48, atr_mult=2.0, fund_max=0.0)
        self.assertIsNotNone(sig, why)
        self.assertEqual(sig["side"], "long")
        self.assertLessEqual(sig["sl"], 98.8)
        self.assertGreaterEqual(abs(sig["entry"] - sig["sl"]) / sig["entry"], 0.005)
        self.assertLessEqual(abs(sig["entry"] - sig["sl"]) / sig["entry"], 0.025)

        short, why_s = htf_signal(
            _row(c=90.0, o=91.0, h=91.2, l=89.6, trend4h=-1, don={48: (100.0, 90.4)}),
            None,
            don=48,
            atr_mult=2.0,
            fund_max=0.0,
        )
        self.assertIsNotNone(short, why_s)
        self.assertEqual(short["side"], "short")
        self.assertGreaterEqual(short["sl"], 91.2)

    def test_crowded_funding_blocks_the_long(self):
        sig, why = htf_signal(_row(), 0.0004, don=48, atr_mult=2.0, fund_max=0.0003)
        self.assertIsNone(sig)
        self.assertIn("资金费", why)
        ok, why_ok = htf_signal(_row(), 0.0001, don=48, atr_mult=2.0, fund_max=0.0003)
        self.assertIsNotNone(ok, why_ok)

    def test_extended_break_is_not_chased(self):
        sig, why = htf_signal(_row(c=101.5, h=101.6), None, don=48, atr_mult=2.0, fund_max=0.0)
        self.assertIsNone(sig)
        self.assertIn("走远", why)

    def test_future_4h_bar_does_not_change_the_past(self):
        bars1 = []
        px = 100.0
        for i in range(360):
            px *= 1.002
            bars1.append({"ts": i * 3_600_000, "o": px * 0.998, "h": px * 1.004, "l": px * 0.996, "c": px, "vol": 1})
        bars4 = []
        for i in range(0, len(bars1) - 3, 4):
            chunk = bars1[i : i + 4]
            bars4.append(
                {
                    "ts": chunk[0]["ts"],
                    "o": chunk[0]["o"],
                    "h": max(b["h"] for b in chunk),
                    "l": min(b["l"] for b in chunk),
                    "c": chunk[-1]["c"],
                    "vol": 4,
                }
            )
        first = build_htf_rows(bars1, bars4)
        self.assertGreater(len(first), 10)
        past = first[10]["trend4h"]
        bars4.append({"ts": bars4[-1]["ts"] + 4 * 3_600_000, "o": 1, "h": 1, "l": 0.5, "c": 0.5, "vol": 1})
        second = build_htf_rows(bars1, bars4)
        self.assertEqual(second[10]["trend4h"], past)
        self.assertEqual(second[10]["c"], first[10]["c"])


class HtfExitTests(unittest.TestCase):
    def _pos(self):
        p = make_position(
            channel="ch02", pid="T", inst_id="BTC-USDT-SWAP", side="long",
            entry=100, qty=1, sl=97, tp1=106, tp2=112, leverage=2, opened_at=0,
        )
        p["exitMode"] = "htf"
        p["atrMult"] = 2.0
        return p

    def test_trend_end_closes_and_trail_uses_atr(self):
        p = self._pos()
        held = ch02_on_bar(p, {"o": 100, "h": 101, "l": 99.5, "c": 100.2, "atr1h": 1.0, "trend4h": 0}, 3_600_000)
        self.assertEqual(held, [])
        ev = ch02_on_bar(p, {"o": 100, "h": 101, "l": 99.5, "c": 100.2, "atr1h": 1.0, "trend4h": -1}, 7_200_000)
        self.assertEqual(ev[0]["reason"], "4H趋势结束")

        p = self._pos()
        p["openedAt"] = 0
        quiet = {"o": 100, "h": 102, "l": 99.8, "c": 101.5, "atr1h": 1.0, "trend4h": 1}
        self.assertEqual(ch02_on_bar(p, quiet, 3_600_000), [])
        self.assertAlmostEqual(p["sl"], 97)
        armed = {"o": 101, "h": 104, "l": 100.5, "c": 103, "atr1h": 1.0, "trend4h": 1}
        from engine.config import CH02_HTF_TRAIL

        self.assertEqual(ch02_on_bar(p, armed, 7_200_000), [])
        self.assertAlmostEqual(p["sl"], 104 - CH02_HTF_TRAIL * 1.0)


if __name__ == "__main__":
    unittest.main()
