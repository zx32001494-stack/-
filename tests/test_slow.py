"""慢趋势：日线方向不明不做，4 小时要回踩后收回，止损在 ATR 外面。"""

import unittest

from engine.accounting import make_position
from engine.exits import ch02_on_bar
from engine.slow import build_4h_rows, slow_1d_signal, slow_4h_signal


def _4h(**kw):
    base = {
        "c": 100.0, "o": 99.0, "h": 100.6, "l": 97.5,
        "atr": 1.6, "ema": 98.4, "adx": 28.0, "trend": 1, "slope": 0.4,
    }
    base.update(kw)
    return base


class SlowSignalTests(unittest.TestCase):
    def test_flat_daily_trend_is_skipped(self):
        sig, why = slow_4h_signal(_4h(trend=0), adx_min=20, atr_mult=2.0)
        self.assertIsNone(sig)
        self.assertIn("趋势", why)

    def test_chop_filter_blocks_a_low_adx(self):
        sig, why = slow_4h_signal(_4h(adx=12), adx_min=20, atr_mult=2.0)
        self.assertIsNone(sig)
        self.assertIn("太弱", why)

    def test_pullback_long_and_short(self):
        sig, why = slow_4h_signal(_4h(), adx_min=20, atr_mult=2.0)
        self.assertIsNotNone(sig, why)
        self.assertEqual(sig["side"], "long")
        self.assertLess(sig["sl"], 97.5)
        dist = abs(sig["entry"] - sig["sl"]) / sig["entry"]
        self.assertGreaterEqual(dist, 0.01)
        self.assertLessEqual(dist, 0.038)

        short, why_s = slow_4h_signal(
            _4h(c=90, o=91, h=92.2, l=89.4, ema=91.5, trend=-1, slope=-0.3),
            adx_min=20,
            atr_mult=2.0,
        )
        self.assertIsNotNone(short, why_s)
        self.assertEqual(short["side"], "short")
        self.assertGreater(short["sl"], 92.2)

    def test_daily_entry_needs_a_fresh_stack_or_a_reclaim(self):
        quiet = {
            "c": 100, "o": 99, "h": 101, "l": 98, "prev_c": 99,
            "atr": 1.5, "ema": 97, "adx": 30, "trend": 1, "prev_trend": 1, "slope": 0.5,
        }
        sig, why = slow_1d_signal(quiet, adx_min=20, atr_mult=2.0)
        self.assertIsNone(sig)
        fresh = dict(quiet)
        fresh["prev_trend"] = 0
        sig, why = slow_1d_signal(fresh, adx_min=20, atr_mult=2.0)
        self.assertIsNotNone(sig, why)
        self.assertEqual(sig["side"], "long")


class SlowCausalityTests(unittest.TestCase):
    def test_future_bars_do_not_rewrite_past_rows(self):
        bars1, bars4 = [], []
        px = 100.0
        for i in range(160):
            o = px
            px = px * (1.002 if i % 9 else 0.997)
            bars1.append({"ts": i * 86_400_000, "o": o, "h": max(o, px) * 1.004, "l": min(o, px) * 0.996, "c": px, "confirm": True})
        px = bars1[40]["c"]
        for i in range(120 * 6):
            o = px
            px = px * (1.0004 if (i // 6) % 9 else 0.9995)
            bars4.append({
                "ts": 40 * 86_400_000 + i * 14_400_000,
                "o": o, "h": max(o, px) * 1.002, "l": min(o, px) * 0.998, "c": px, "confirm": True,
            })
        # 砍掉末尾 5 天的 4 小时，以及更晚才收盘的 3 根日线。已经算过的行不能变。
        early = build_4h_rows(bars4[:-30], bars1[:-3], 10, 20, 40)
        later = build_4h_rows(bars4, bars1, 10, 20, 40)
        self.assertGreater(len(early), 30)
        by_ts = {row["ts"]: row for row in later}
        for row in early:
            self.assertEqual(row, by_ts[row["ts"]])

    def test_wide_atr_stop_is_skipped(self):
        sig, why = slow_4h_signal(_4h(atr=3.0), adx_min=20, atr_mult=3.0)
        self.assertIsNone(sig)
        self.assertIn("止损", why)


class SlowExitTests(unittest.TestCase):
    def test_daily_trend_end_exits(self):
        p = make_position(
            channel="ch02", pid="T", inst_id="BTC-USDT-SWAP", side="long",
            entry=100, qty=1, sl=96, tp1=108, tp2=116, leverage=2, opened_at=0,
        )
        p["exitMode"] = "slow"
        p["atrMult"] = 2.0
        ev = ch02_on_bar(
            p,
            {"o": 100, "h": 101, "l": 98, "c": 99, "atrSlow": 2.0, "trendDaily": 0},
            4 * 3600 * 1000,
        )
        self.assertEqual(ev[0]["reason"], "日线趋势结束")


if __name__ == "__main__":
    unittest.main()
