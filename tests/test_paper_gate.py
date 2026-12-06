import json
import tempfile
import unittest
from pathlib import Path

from engine.liq3 import pick_fresh
from engine.sim import _enabled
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
        self.assertFalse(ensure_account_base(state))
        self.assertEqual(sum(ch["cash"] for ch in state["channels"].values()), 40.0)


if __name__ == "__main__":
    unittest.main()
