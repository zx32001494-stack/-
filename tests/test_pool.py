"""总账户：旧账本还在，新信号记在 40U 上，同合约不反向，保证金不超过 80%。"""

import json
import tempfile
import unittest
from pathlib import Path

from engine.accounting import make_position
from engine.broker import open_from_signal, record_event
from engine.exits import ch02_on_bar
from engine.risk import can_open
from engine.sim import _loss_cooled, realized_equity
from engine.sizing import size_coin
from engine.store import fresh_state, load_state, save_state


def _pos(channel, inst, side, margin=8.0):
    return {
        "channel": channel,
        "instId": inst,
        "side": side,
        "qty": 1,
        "margin": margin,
        "closed": False,
    }


class PoolMigrationTests(unittest.TestCase):
    def test_old_ledger_stays_and_pool_starts_at_forty(self):
        old = {
            "version": 1,
            "channels": {
                "ch01": {"cash": 91309.18, "positions": [], "closed": [{"netPnl": -1.0, "seq": 1}], "curve": [{"ts": 1, "eq": 91309.18}]},
                "ch02": {"cash": 97763.0, "positions": [{"id": "TA-001", "qty": 0}], "closed": [{"netPnl": 2.0}], "curve": []},
                "ch03": {"cash": 10.0, "positions": [], "closed": [], "curve": []},
                "ch04": {"cash": 10.0, "positions": [], "closed": [], "curve": []},
            },
            "config": {
                "ch01": {"autopilot": True, "equity": 10, "marginPct": 0.5},
                "ch02": {"autopilot": True, "equity": 10},
                "ch04": {"autopilot": True},
            },
            "learning": {"components": {"ch02.trend": {"n": 4}}, "watch": []},
        }
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "state.json"
            path.write_text(json.dumps(old), encoding="utf-8")
            state = load_state(path)
            save_state(state, path)
            again = load_state(path)
        from engine.store import ensure_account_base

        self.assertFalse(ensure_account_base(again))
        self.assertEqual(again["channels"]["ch01"]["cash"], 91309.18)
        self.assertEqual(again["channels"]["ch01"]["closed"][0]["netPnl"], -1.0)
        self.assertEqual(again["channels"]["ch02"]["positions"][0]["id"], "TA-001")
        self.assertEqual(again["channels"]["ch00"]["cash"], 40.0)
        self.assertEqual(again["channels"]["ch00"]["closed"], [])
        self.assertFalse(again["config"]["ch01"]["autopilot"])
        self.assertFalse(again["config"]["ch02"]["autopilot"])
        self.assertFalse(again["config"]["ch04"]["autopilot"])
        self.assertTrue(again["config"]["ch00"]["autopilot"])
        self.assertFalse(again["config"]["ch00"]["verified"])
        self.assertEqual(again["learning"]["components"]["ch02.trend"]["n"], 4)
        self.assertEqual(again["accountBase"], 10.0)
        self.assertTrue(again["poolMigrated"])


class PoolSourceTests(unittest.TestCase):
    def test_dual_track_is_off_and_four_hour_still_reaches_the_pool(self):
        from engine.sim import _book, _pool_sources

        state = fresh_state()
        self.assertFalse(_pool_sources(state)["ch03"])
        self.assertFalse(_pool_sources(state)["ch01"])
        self.assertFalse(_pool_sources(state)["ch04"])
        self.assertTrue(_pool_sources(state)["ch02"])
        self.assertIsNone(_book(state, "ch03"))
        self.assertEqual(_book(state, "ch02"), "ch00")
        state["config"]["ch00"]["sources"] = {"ch03": True}
        self.assertEqual(_book(state, "ch03"), "ch00")
        self.assertEqual(_book(state, "ch02"), "ch00")
        from engine.sim import source_live

        bare = fresh_state()
        self.assertTrue(source_live(bare, "ch02"))
        self.assertFalse(source_live(bare, "ch01"))
        bare["config"]["ch00"]["showLegacy"] = True
        bare["config"]["ch03"]["autopilot"] = True
        self.assertTrue(source_live(bare, "ch03"))


class PoolSnapshotTests(unittest.TestCase):
    def test_dashboard_headline_is_the_forty_u_pool(self):
        from engine.snapshot import build_snapshot

        snap = build_snapshot(fresh_state(), {"local": True, "paper": True, "liveArmed": False})
        self.assertFalse(snap["runtime"]["liveArmed"])
        self.assertEqual(snap["channels"][0]["id"], "ch00")
        self.assertEqual(snap["global"]["base"], 40.0)
        self.assertEqual([c["id"] for c in snap["channels"]], ["ch00"])
        self.assertEqual(snap["global"]["base"], 40.0)
        self.assertEqual([row["id"] for row in snap["channels"][0]["sources"]], ["ch01", "ch02", "ch03", "ch04"])
        state = fresh_state()
        state["channels"]["ch01"]["closed"] = [{"netPnl": 1.0, "side": "long", "fees": 0, "funding": 0, "R": 1, "reason": "x", "instId": "BTC-USDT-SWAP", "symbol": "BTC", "channel": "ch01", "closedAt": 1, "entry": 1, "exit": 1, "grossPnl": 1, "holdMs": 1}]
        state["config"]["ch00"]["showLegacy"] = True
        shown = build_snapshot(state, {"local": True, "paper": True, "liveArmed": False})
        self.assertEqual({c["id"] for c in shown["channels"]}, {"ch00", "ch01", "ch02", "ch03", "ch04"})
        self.assertEqual(shown["global"]["base"], 40.0)
        self.assertEqual(snap["channels"][0]["id"], "ch00")


class PoolRiskTests(unittest.TestCase):
    def test_one_symbol_one_direction_and_margin_cap(self):
        held = [_pos("ch00", "BTC-USDT-SWAP", "long", 8)]
        ok, why = can_open(held, channel="ch00", inst_id="BTC-USDT-SWAP", side="short", margin=8, equity=40, max_positions=4)
        self.assertFalse(ok)
        self.assertIn("反向", why)
        ok, why = can_open(held, channel="ch00", inst_id="ETH-USDT-SWAP", side="long", margin=8, equity=40, max_positions=4)
        self.assertTrue(ok, why)
        full = [_pos("ch00", f"S{i}-USDT-SWAP", "long", 8) for i in range(4)]
        ok, why = can_open(full, channel="ch00", inst_id="NEW-USDT-SWAP", side="long", margin=8, equity=40, max_positions=4)
        self.assertFalse(ok)
        self.assertIn("上限", why)
        heavy = [_pos("ch00", "ETH-USDT-SWAP", "long", 30)]
        ok, why = can_open(heavy, channel="ch00", inst_id="SOL-USDT-SWAP", side="long", margin=8, equity=40, max_positions=4)
        self.assertFalse(ok)
        self.assertIn("80%", why)

    def test_risk_uses_realized_equity_not_a_bigger_book(self):
        spec = {"ctVal": 0.01, "lotSz": 1, "minSz": 1}
        coin, margin, lev, why = size_coin(100.0, 97.0, 40.0, 5, spec, 0.02, margin_frac=0.20)
        self.assertEqual(why, "")
        loss = coin * 3.0
        self.assertLessEqual(loss, 40.0 * 0.02 + 1e-6)
        self.assertLessEqual(margin, 40.0 * 0.20 + 1e-6)
        self.assertLessEqual(lev, 5)
        state = fresh_state()
        state["channels"]["ch00"]["closed"] = [{"netPnl": -4.0}]
        self.assertAlmostEqual(realized_equity(state, "ch00"), 36.0)
        state["channels"]["ch00"]["positions"] = [_pos("ch00", "BTC-USDT-SWAP", "long")]
        self.assertAlmostEqual(realized_equity(state, "ch00"), 36.0)

    def test_open_records_source_and_two_losses_cool_that_source(self):
        state = fresh_state()
        state["config"]["ch00"]["autopilot"] = True
        spec = {"ctVal": 0.01, "lotSz": 1.0, "minSz": 1.0, "tickSz": 0.1}
        state["_specs"] = {"ETH-USDT-SWAP": spec}
        from engine.sim import _enrich, _size

        entry, sl = 100.0, 97.0
        qty, margin, lev, why = _size(state, "ch00", entry, sl, inst="ETH-USDT-SWAP", lev_cap=5)
        self.assertEqual(why, "")
        sig = _enrich(
            {
                "side": "long", "entry": entry, "sl": sl, "tp1": 106.0, "tp2": 112.0,
                "order": "market", "model": "SLOW", "source": "ch02", "sourceName": "4H回踩",
                "exitMode": "slow",
            },
            "ETH-USDT-SWAP", qty, margin, lev, 1_000, 2_000, True,
        )
        pos = open_from_signal(state, "ch00", sig, 1_000, radar=True)
        self.assertIsNotNone(pos)
        self.assertEqual(pos["source"], "ch02")
        self.assertEqual(pos["channel"], "ch00")
        self.assertTrue(pos["id"].startswith("PX-"))
        ch = state["channels"]["ch00"]
        for i, src in enumerate(("ch02", "ch02")):
            record_event(
                ch,
                {
                    "netPnl": -0.2, "partial": False, "closedAt": 5_000 + i, "cashDelta": -0.2,
                    "side": "long", "symbol": "ETH", "reason": "触及止损", "reasonCode": "STOP_LOSS",
                    "R": -1, "channel": "ch00", "model": "SLOW", "source": src, "sourceName": "4H回踩",
                },
                5_000 + i,
            )
        self.assertTrue(_loss_cooled(state, "ch00", ch["lossCoolUntil"] - 1))
        self.assertGreater(ch["sourceLoss"]["ch02"]["until"], 5_000)
        self.assertFalse(ch["sourceLoss"].get("ch03", {}).get("until"))

    def test_pool_position_uses_the_source_exit(self):
        p = make_position(
            channel="ch00", pid="PX-001", inst_id="BTC-USDT-SWAP", side="long",
            entry=100, qty=1, sl=96, tp1=108, tp2=116, leverage=2, opened_at=0,
        )
        p["source"] = "ch02"
        p["exitMode"] = "slow"
        ev = ch02_on_bar(
            p,
            {"o": 100, "h": 101, "l": 98, "c": 99, "atrSlow": 2.0, "trendDaily": 0},
            4 * 3600 * 1000,
        )
        self.assertEqual(ev[0]["reason"], "日线趋势结束")
        self.assertEqual(ev[0]["source"], "ch02")


if __name__ == "__main__":
    unittest.main()
