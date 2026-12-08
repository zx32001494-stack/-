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
        self.assertEqual(again["config"]["ch00"]["riskPct"], 0.03)
        self.assertEqual(again["config"]["ch00"]["sideCap"], 1)
        self.assertEqual(again["config"]["ch00"]["variant"], "B")
        self.assertEqual(again["config"]["ch00"]["pyramid"], {"adds": 1, "r": 1.0, "size": 1.0})
        self.assertEqual(again["config"]["ch00"]["eqFilter"], {"mode": "lastn", "n": 3, "scale": 0.5})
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


def _spec_state():
    state = fresh_state()
    spec = {"ctVal": 0.01, "lotSz": 1.0, "minSz": 1.0, "tickSz": 0.1}
    state["_specs"] = {"BTC-USDT-SWAP": spec, "ETH-USDT-SWAP": spec, "SOL-USDT-SWAP": spec}
    return state


def _open_slow(state, inst, side, entry, sl, now):
    from engine.sim import _enrich, _size

    qty, margin, lev, why = _size(state, "ch00", entry, sl, inst=inst, lev_cap=5)
    if qty <= 0:
        raise AssertionError(why)
    tp1 = entry + abs(entry - sl) * 2 if side == "long" else entry - abs(entry - sl) * 2
    sig = _enrich(
        {
            "side": side, "entry": entry, "sl": sl, "tp1": tp1, "tp2": tp1,
            "order": "market", "model": "SLOW", "source": "ch02", "sourceName": "4H回踩",
            "exitMode": "slow",
        },
        inst, qty, margin, lev, now, now + 1, True,
    )
    pos = open_from_signal(state, "ch00", sig, now, radar=True)
    if pos is None:
        raise AssertionError("open rejected")
    return pos


def _bar(ts, o, h, l, c, trend, atr=1.0):
    return {"ts": ts, "o": o, "h": h, "l": l, "c": c, "atr": atr, "trend": trend}


class VariantBTests(unittest.TestCase):
    def test_defaults_and_status_file_are_variant_b(self):
        from engine.config import POOL_EQ_FILTER, POOL_PYRAMID, POOL_RISK, POOL_SIDE_CAP
        from engine.store import apply_channel_status

        state = fresh_state()
        cfg = state["config"]["ch00"]
        self.assertEqual(cfg["riskPct"], POOL_RISK)
        self.assertEqual(cfg["riskPct"], 0.03)
        self.assertEqual(cfg["sideCap"], POOL_SIDE_CAP)
        self.assertEqual(cfg["pyramid"], dict(POOL_PYRAMID))
        self.assertEqual(cfg["eqFilter"], dict(POOL_EQ_FILTER))
        self.assertEqual(cfg["leverage"], 5)
        self.assertEqual(cfg["marginPct"], 0.2)
        self.assertEqual(cfg["maxPos"], 2)
        self.assertEqual(cfg["lossCoolMin"], 60)
        self.assertTrue(cfg["autopilot"])
        self.assertTrue(cfg["sources"]["ch02"])
        self.assertFalse(cfg["sources"]["ch01"])
        self.assertFalse(cfg["sources"]["ch03"])
        self.assertFalse(cfg["sources"]["ch04"])
        self.assertEqual(state["config"]["ch02"]["riskPct"], 0.02)

        cfg["riskPct"] = 0.02
        cfg.pop("pyramid")
        cfg.pop("eqFilter")
        cfg.pop("sideCap")
        apply_channel_status(state, Path(__file__).resolve().parents[1] / "data" / "channel_status.json")
        self.assertEqual(cfg["riskPct"], 0.03)
        self.assertEqual(cfg["sideCap"], 1)
        self.assertEqual(cfg["pyramid"], {"adds": 1, "r": 1.0, "size": 1.0})
        self.assertEqual(cfg["eqFilter"], {"mode": "lastn", "n": 3, "scale": 0.5})
        self.assertEqual(cfg["leverage"], 5)
        self.assertEqual(cfg["marginPct"], 0.2)

    def test_existing_pool_ledger_adopts_b_without_wiping(self):
        old = {
            "version": 1,
            "poolMigrated": True,
            "accountBase": 10.0,
            "channels": {
                "ch00": {
                    "cash": 37.5,
                    "positions": [{"id": "PX-009", "qty": 2, "instId": "BTC-USDT-SWAP"}],
                    "closed": [{"netPnl": -2.5, "partial": False}],
                    "curve": [{"ts": 3, "eq": 37.5}],
                },
                "ch01": {"cash": 12.0, "positions": [], "closed": [{"netPnl": 1.0}], "curve": []},
            },
            "config": {
                "ch00": {
                    "riskPct": 0.02,
                    "autopilot": True,
                    "marginPct": 0.2,
                    "leverage": 5,
                    "maxPos": 2,
                    "sources": {"ch01": False, "ch02": True, "ch03": False, "ch04": False},
                },
            },
            "learning": {"components": {}, "watch": []},
        }
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "state.json"
            path.write_text(json.dumps(old), encoding="utf-8")
            state = load_state(path)
            self.assertEqual(state["channels"]["ch00"]["cash"], 37.5)
            self.assertEqual(state["channels"]["ch00"]["positions"][0]["id"], "PX-009")
            self.assertEqual(state["channels"]["ch00"]["closed"][0]["netPnl"], -2.5)
            self.assertEqual(state["channels"]["ch00"]["curve"][0]["eq"], 37.5)
            self.assertEqual(state["channels"]["ch01"]["cash"], 12.0)
            self.assertEqual(state["config"]["ch00"]["riskPct"], 0.03)
            self.assertEqual(state["config"]["ch00"]["variant"], "B")
            self.assertTrue(state["config"]["ch00"]["sources"]["ch02"])
            self.assertFalse(state["config"]["ch00"]["sources"]["ch03"])
            state["config"]["ch00"]["riskPct"] = 0.04
            save_state(state, path)
            again = load_state(path)
        self.assertEqual(again["channels"]["ch00"]["cash"], 37.5)
        self.assertEqual(again["channels"]["ch00"]["closed"][0]["netPnl"], -2.5)
        self.assertEqual(again["config"]["ch00"]["riskPct"], 0.04)
        self.assertEqual(again["config"]["ch00"]["pyramid"]["adds"], 1)

    def test_side_cap_allows_one_long_and_one_short(self):
        state = _spec_state()
        first = _open_slow(state, "BTC-USDT-SWAP", "long", 100.0, 96.0, 1_000)
        self.assertEqual(first["side"], "long")
        self.assertIsNone(_open_slow_or_none(state, "ETH-USDT-SWAP", "long", 100.0, 96.0, 2_000))
        self.assertEqual(len(state["channels"]["ch00"]["positions"]), 1)
        second = _open_slow(state, "ETH-USDT-SWAP", "short", 100.0, 104.0, 3_000)
        self.assertEqual(second["side"], "short")
        self.assertEqual(len(state["channels"]["ch00"]["positions"]), 2)
        self.assertIsNone(_open_slow_or_none(state, "SOL-USDT-SWAP", "short", 100.0, 104.0, 4_000))
        held = state["channels"]["ch00"]["positions"]
        ok, why = can_open(
            held, channel="ch00", inst_id="SOL-USDT-SWAP", side="long",
            margin=1, equity=40, max_positions=4, side_cap=None,
        )
        self.assertTrue(ok, why)

    def test_last_three_net_loss_halves_the_next_entry(self):
        from engine.sim import _size, eq_risk_scale, realized_equity

        def closed(net, partial=False):
            return {"netPnl": net, "partial": partial}

        state = _spec_state()
        ch = state["channels"]["ch00"]
        self.assertEqual(eq_risk_scale(state, "ch00"), 1.0)
        ch["closed"] = [closed(-1), closed(-1)]
        self.assertEqual(eq_risk_scale(state, "ch00"), 1.0)
        ch["closed"] = [closed(-1), closed(2), closed(-1)]
        self.assertEqual(eq_risk_scale(state, "ch00"), 1.0)
        ch["closed"] = [closed(-1, True), closed(-1, True), closed(-0.2), closed(0.05), closed(-0.05)]
        self.assertEqual(eq_risk_scale(state, "ch00"), 0.5)
        state["channels"]["ch02"]["closed"] = [dict(t) for t in ch["closed"]]
        self.assertEqual(eq_risk_scale(state, "ch02"), 1.0)
        full = _spec_state()
        full["channels"]["ch00"]["closed"] = [dict(t) for t in ch["closed"]]
        full["config"]["ch00"]["eqFilter"] = {"mode": "off", "n": 3, "scale": 0.5}
        qty_full, _, lev_full, why = _size(full, "ch00", 100.0, 97.0, inst="BTC-USDT-SWAP", lev_cap=5)
        qty_half, _, lev_half, why_half = _size(state, "ch00", 100.0, 97.0, inst="BTC-USDT-SWAP", lev_cap=5)
        self.assertEqual(why, "")
        self.assertEqual(why_half, "")
        self.assertLess(qty_half, qty_full)
        eq = realized_equity(state, "ch00")
        self.assertLessEqual(qty_half * 3.0, eq * 0.015 + 1e-6)
        self.assertLessEqual(qty_full * 3.0, eq * 0.03 + 1e-6)
        self.assertGreater(qty_full * 3.0, eq * 0.015)
        self.assertLessEqual(lev_half, 5)
        self.assertLessEqual(lev_full, 5)

    def test_four_hour_close_pyramids_once_at_one_r(self):
        from engine.accounting import side_cost
        from engine.broker import maybe_pyramid
        from engine.sim import _settle_slow_bar, maintain_symbol

        state = _spec_state()
        pos = _open_slow(state, "BTC-USDT-SWAP", "long", 100.0, 96.0, 1_000)
        qty0 = pos["qty"]
        cash = state["channels"]["ch00"]["cash"]
        maintain_symbol(
            state, "BTC-USDT-SWAP",
            {"ts": 2_000, "o": 104, "h": 104, "l": 104, "c": 104},
            2_000, 1.0, 1.0, None,
        )
        self.assertEqual(pos["qty"], qty0)
        self.assertEqual(pos["pyramidAdds"], 0)
        self.assertFalse(maybe_pyramid(state, "ch00", pos, {"c": 104, "h": 104, "l": 104}, 2_000))

        _settle_slow_bar(state, "BTC-USDT-SWAP", _bar(3_000, 100, 103, 100, 103, 1), 3_000)
        self.assertEqual(pos["qty"], qty0)
        self.assertEqual(pos["pyramidAdds"], 0)
        self.assertEqual(pos["sl"], 96)

        _settle_slow_bar(state, "BTC-USDT-SWAP", _bar(4_000, 100, 104, 100, 104, 1), 4_000)
        self.assertEqual(pos["pyramidAdds"], 1)
        self.assertAlmostEqual(pos["qty"], qty0 * 2)
        self.assertAlmostEqual(pos["entry"], 102)
        self.assertGreaterEqual(pos["sl"], pos["entry"] - 1e-9)
        self.assertEqual(pos["entry0"], 100)
        fee = side_cost(104 * qty0)
        self.assertAlmostEqual(state["channels"]["ch00"]["cash"], cash - fee)
        self.assertGreater(fee, 0)

        _settle_slow_bar(state, "BTC-USDT-SWAP", _bar(8_000, 104, 110, 103, 108, 1, atr=1), 8_000)
        self.assertEqual(pos["pyramidAdds"], 1)
        self.assertAlmostEqual(pos["qty"], qty0 * 2)
        self.assertGreater(pos["sl"], 102)

        other = _spec_state()
        blocked = _open_slow(other, "ETH-USDT-SWAP", "long", 100.0, 96.0, 1_000)
        blocked["margin"] = 30
        blocked["leverage"] = 5
        self.assertFalse(maybe_pyramid(
            other, "ch00", blocked,
            {"ts": 4_000, "o": 100, "h": 104, "l": 100, "c": 104, "trendDaily": 1, "atrSlow": 1},
            4_000,
        ))
        self.assertEqual(blocked["pyramidAdds"], 0)

    def test_pyramid_does_not_add_into_a_stop_or_a_trend_flip(self):
        from engine.sim import _settle_slow_bar

        state = _spec_state()
        pos = _open_slow(state, "BTC-USDT-SWAP", "long", 100.0, 96.0, 1_000)
        _settle_slow_bar(state, "BTC-USDT-SWAP", _bar(4_000, 100, 110, 90, 110, 1), 4_000)
        self.assertEqual(state["channels"]["ch00"]["positions"], [])
        self.assertEqual(pos["pyramidAdds"], 0)
        self.assertTrue(pos["closed"])

        state = _spec_state()
        pos = _open_slow(state, "BTC-USDT-SWAP", "long", 100.0, 96.0, 1_000)
        _settle_slow_bar(state, "BTC-USDT-SWAP", _bar(4_000, 100, 110, 99, 108, 0), 4_000)
        self.assertEqual(state["channels"]["ch00"]["positions"], [])
        self.assertEqual(pos["pyramidAdds"], 0)
        self.assertEqual(state["channels"]["ch00"]["closed"][-1]["reason"], "日线趋势结束")

    def test_short_pyramid_moves_stop_to_the_new_average(self):
        from engine.sim import _settle_slow_bar

        state = _spec_state()
        pos = _open_slow(state, "BTC-USDT-SWAP", "short", 100.0, 104.0, 1_000)
        qty0 = pos["qty"]
        _settle_slow_bar(state, "BTC-USDT-SWAP", _bar(4_000, 100, 101, 96, 96, -1), 4_000)
        self.assertEqual(pos["pyramidAdds"], 1)
        self.assertAlmostEqual(pos["qty"], qty0 * 2)
        self.assertAlmostEqual(pos["entry"], 98)
        self.assertLessEqual(pos["sl"], pos["entry"] + 1e-9)


def _open_slow_or_none(state, inst, side, entry, sl, now):
    try:
        return _open_slow(state, inst, side, entry, sl, now)
    except AssertionError:
        return None


if __name__ == "__main__":
    unittest.main()
