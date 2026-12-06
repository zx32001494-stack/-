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
    def test_btc_min_lot_opens_at_one_percent_risk(self):
        # ctVal 0.01，minSz 0.01，价格 44000，止损 3%：最小名义约 4.4 U，1% 风险预算 0.10 U 不够一张。
        spec = {"ctVal": 0.01, "lotSz": 0.01, "minSz": 0.01}
        entry, sl = 44000.0, 44000.0 * 0.97
        coin, why = size_coin(entry, sl, 10.0, 0.004, 10, spec)
        self.assertEqual(coin, 0.0)
        self.assertIn("不到最小", why)
        # 1% 风险预算 0.10 U / 3% = 3.33 U 名义，仍不到 4.4 U。
        coin, why = size_coin(entry, sl, 10.0, 0.01, 10, spec)
        self.assertEqual(coin, 0.0)
        # 止损收到 2% 时，1% 预算的名义是 5 U，能覆盖最小一张 4.4 U。
        coin, why = size_coin(entry, 44000.0 * 0.98, 10.0, 0.01, 10, spec)
        self.assertEqual(why, "")
        self.assertAlmostEqual(coin, 0.0001)

    def test_min_lot_risk_above_two_percent_skips(self):
        spec = {"ctVal": 0.01, "lotSz": 1, "minSz": 1}
        entry = 800.0
        # 最小名义 8 U，止损 4% → 亏损 0.32 U > 0.20 U
        coin, why = size_coin(entry, entry * 0.96, 10.0, 0.01, 10, spec)
        self.assertEqual(coin, 0.0)
        self.assertIn("2%", why)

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
