import json
import tempfile
import unittest
from pathlib import Path

from engine.liq3 import pick_fresh
from engine.sim import _enabled
from engine.config import MAKER, TAKER
from engine.decide import ta_zone_limit
from engine.signals import liquidity_signal
from engine.sizing import size_coin
from engine.store import apply_channel_status, ensure_account_base, fresh_state, load_state, save_state


class PickFreshTests(unittest.TestCase):
    def test_since_keeps_signal_older_than_four_minutes(self):
        now = 1_800_000_000_000
        sigs = [{"ts": now - 12 * 60_000, "entry": 1}, {"ts": now - 6 * 60_000, "entry": 2}]
        stale = pick_fresh(sigs, now, None, 4 * 60_000)
        self.assertIsNone(stale)
        got = pick_fresh(sigs, now, now - 15 * 60_000, 4 * 60_000)
        self.assertEqual(got["entry"], 2)

    def test_since_does_not_replay_already_seen(self):
        now = 1_800_000_000_000
        sigs = [{"ts": now - 20 * 60_000, "entry": 1}]
        self.assertIsNone(pick_fresh(sigs, now, now - 10 * 60_000, 4 * 60_000))


class AutopilotTests(unittest.TestCase):
    def test_autopilot_opens_paper_when_not_verified(self):
        state = fresh_state()
        state["config"]["ch02"]["verified"] = False
        state["config"]["ch02"]["autopilot"] = True
        self.assertTrue(_enabled(state, "ch02"))
        state["config"]["ch02"]["autopilot"] = False
        self.assertFalse(_enabled(state, "ch02"))

    def test_status_file_keeps_verified_and_autopilot_apart(self):
        state = fresh_state()
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "channel_status.json"
            path.write_text(json.dumps({
                "ch03": {"verified": False, "autopilot": True, "riskPct": 0.004},
            }), encoding="utf-8")
            apply_channel_status(state, path)
        self.assertFalse(state["config"]["ch03"]["verified"])
        self.assertTrue(state["config"]["ch03"]["autopilot"])
        self.assertEqual(state["config"]["ch03"]["riskPct"], 0.004)
        self.assertTrue(_enabled(state, "ch03"))

    def test_liq3_watermark_roundtrip(self):
        state = fresh_state()
        state["liq3Seen"] = {"BTC-USDT-SWAP": 123}
        state["seenBars"] = {"BTC-USDT-SWAP:15m": 456}
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "state.json"
            save_state(state, path)
            got = load_state(path)
        self.assertEqual(got["liq3Seen"]["BTC-USDT-SWAP"], 123)
        self.assertEqual(got["seenBars"]["BTC-USDT-SWAP:15m"], 456)


class TenUsdtTests(unittest.TestCase):
    def test_leverage_follows_risk_cap(self):
        # 本金 10 U，保证金 5 U。止损 4%，风险上限 0.20 U → 杠杆 = 0.20/(5×0.04) = 1。
        spec = {"ctVal": 0.01, "lotSz": 0.01, "minSz": 0.01}
        entry = 44000.0
        coin, margin, lev, why = size_coin(entry, entry * 0.96, 10.0, 5, spec, 0.02, margin_frac=0.50)
        self.assertEqual(why, "")
        self.assertEqual(lev, 1)
        self.assertLessEqual(coin * abs(entry - entry * 0.96), 0.20 + 1e-6)
        # 止损 6% 时 1 倍亏 0.30 U，超过 0.20 U。
        coin, margin, lev, why = size_coin(entry, entry * 0.94, 10.0, 5, spec, 0.02, margin_frac=0.50)
        self.assertEqual(coin, 0.0)
        self.assertIn("1倍", why)
        # 杠杆 1.33 时先取整成 1 倍只会有 5U 名义，够不到 6U 的最小一张。最小一张止损 0.18U，仍在 0.20U 内。
        mid = {"ctVal": 1.0, "lotSz": 1.0, "minSz": 1.0}
        coin, margin, lev, why = size_coin(6.0, 6.0 * 0.97, 10.0, 5, mid, 0.02, margin_frac=0.50)
        self.assertEqual(why, "")
        self.assertAlmostEqual(coin, 1.0)
        self.assertLessEqual(6.0 * 0.03, 0.20 + 1e-6)

    def test_loss_shrinks_margin_and_does_not_increase_it(self):
        spec = {"ctVal": 1.0, "lotSz": 0.01, "minSz": 0.01}
        entry = 10.0
        coin_hi, margin_hi, lev, why = size_coin(entry, entry * 0.99, 16.0, 5, spec, 0.02, margin_frac=0.50)
        self.assertEqual(why, "")
        self.assertAlmostEqual(margin_hi, 8.0)
        coin_lo, margin_lo, lev, why = size_coin(entry, entry * 0.99, 8.0, 5, spec, 0.02, margin_frac=0.50)
        self.assertEqual(why, "")
        self.assertAlmostEqual(margin_lo, 4.0)
        self.assertLess(margin_lo, 5.0)
        self.assertGreater(coin_hi, coin_lo)

    def test_reset_keeps_learning_and_sets_ten(self):
        state = fresh_state()
        state.pop("accountBase")
        state["channels"]["ch01"]["cash"] = 91996.0
        state["channels"]["ch01"]["closed"] = [{"netPnl": 5}]
        state["learning"] = {"components": {"ch01.sweep": {"n": 3}}, "watch": []}
        self.assertTrue(ensure_account_base(state))
        self.assertEqual(state["channels"]["ch01"]["cash"], 10.0)
        self.assertEqual(state["channels"]["ch01"]["closed"], [])
        self.assertEqual(state["learning"]["components"]["ch01.sweep"]["n"], 3)
        self.assertEqual(state["channels"]["ch02"]["lossCoolMin"], 60)
        self.assertEqual(state["channels"]["ch04"]["lossCoolMin"], 60)
        self.assertFalse(ensure_account_base(state))
        self.assertEqual(state["channels"]["ch00"]["cash"], 40.0)
        self.assertEqual(sum(ch["cash"] for ch in state["channels"].values()), 80.0)


class ZoneTests(unittest.TestCase):
    def _feat(self, close):
        return {
            "c": close, "o": 100.02, "h": close + 0.2, "l": 99.8,
            "atr": 2.0, "ema20_15": 100.0, "align": 1, "er": 0.5, "rvol": 2.0,
            "prior_high": 110.0, "prior_low": 90.0,
        }

    def test_maker_fee_is_positive_and_below_taker(self):
        self.assertGreater(MAKER, 0)
        self.assertLess(MAKER, TAKER)
        self.assertAlmostEqual(MAKER, 0.0002)

    def test_zone_limit_skips_when_price_is_far(self):
        near = ta_zone_limit(self._feat(100.05))
        self.assertIsNotNone(near)
        self.assertEqual(near["order"], "limit")
        self.assertAlmostEqual(near["entry"], 100.0)
        self.assertIsNone(ta_zone_limit(self._feat(101.0)))
        self.assertIsNone(ta_zone_limit(self._feat(100.4)))

    def test_liquidity_signal_has_no_second_layer(self):
        bars = []
        px = 100.0
        for i in range(60):
            o = px
            c = px + (0.2 if i % 2 == 0 else -0.1)
            bars.append({"ts": i * 900_000, "o": o, "h": max(o, c) + 0.4, "l": min(o, c) - 0.8, "c": c, "vol": 10})
            px = c
        bars[-1]["l"] = min(b["l"] for b in bars[:-1]) - 1
        bars[-1]["c"] = bars[-1]["o"] + 0.5
        bars[-1]["h"] = bars[-1]["c"] + 0.2
        sig = liquidity_signal(bars)
        if sig:
            self.assertNotIn("layer2", sig)

    def test_scale_in_is_disabled_and_two_losses_cool_ch01(self):
        from engine.broker import maybe_scale, record_event
        from engine.sim import _loss_cooled

        pos = {"layer2": {"price": 99, "qty": 5, "active": True}, "qty": 1, "side": "long", "entry": 100, "sl0": 95, "symbol": "BTC"}
        maybe_scale({}, {}, pos, 99, 0)
        self.assertIsNone(pos["layer2"])
        self.assertEqual(pos["qty"], 1)
        state = fresh_state()
        state["config"]["ch01"]["lossCoolMin"] = 60
        ch = state["channels"]["ch01"]
        ch["lossCoolMin"] = 60
        for i in range(2):
            record_event(
                ch,
                {
                    "netPnl": -0.1,
                    "partial": False,
                    "closedAt": 1_000 + i,
                    "cashDelta": -0.1,
                    "side": "long",
                    "symbol": "BTC",
                    "reason": "触及止损",
                    "reasonCode": "STOP_LOSS",
                    "R": -1,
                    "channel": "ch01",
                    "model": "SWEEP",
                },
                1_000 + i,
            )
        self.assertGreater(ch["lossCoolUntil"], 1_000)
        self.assertTrue(_loss_cooled(state, "ch01", ch["lossCoolUntil"] - 1))
        self.assertFalse(_loss_cooled(state, "ch02", ch["lossCoolUntil"] - 1))


if __name__ == "__main__":
    unittest.main()
