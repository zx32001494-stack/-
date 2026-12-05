import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine.backtest import run_backtest, summarize
from engine.store import fresh_state, load_state, save_state


def _trend(n, start, step, tf_ms, t0=1_700_000_000_000):
    bars = []
    px = start
    for i in range(n):
        o = px
        px = start + step * i
        h = max(o, px) * 1.002
        l = min(o, px) * 0.998
        bars.append({"ts": t0 + i * tf_ms, "o": o, "h": h, "l": l, "c": px, "vol": 100 + i, "confirm": True})
    return bars


class PersistenceTests(unittest.TestCase):
    def test_roundtrip(self):
        state = fresh_state()
        state["channels"]["ch02"]["closed"].append({"netPnl": 12.5, "reason": "触及止损", "seq": 1})
        state["learning"]["components"]["ch02.trend"] = {"n": 4, "correct": 3, "weight": 1.2}
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "state.json"
            save_state(state, path)
            got = load_state(path)
        self.assertEqual(got["channels"]["ch02"]["closed"][0]["netPnl"], 12.5)
        self.assertEqual(got["learning"]["components"]["ch02.trend"]["weight"], 1.2)
        self.assertIn("ch04", got["config"])

    def test_synthetic_backtest_respects_fees(self):
        t0 = 1_700_000_000_000
        # 对齐到 15m 整点，且包含 :45 以便 1H 信号触发
        t0 = t0 - (t0 % (15 * 60 * 1000))
        m15 = 15 * 60 * 1000
        bars = _trend(160, 100, 0.4, m15, t0)
        h1 = []
        for i in range(0, len(bars), 4):
            chunk = bars[i : i + 4]
            if len(chunk) < 4:
                break
            h1.append(
                {
                    "ts": chunk[0]["ts"],
                    "o": chunk[0]["o"],
                    "h": max(x["h"] for x in chunk),
                    "l": min(x["l"] for x in chunk),
                    "c": chunk[-1]["c"],
                    "vol": sum(x["vol"] for x in chunk),
                    "confirm": True,
                }
            )
        data = {"BTC-USDT-SWAP": {"15m": bars, "1H": h1, "4H": h1[::4], "oi": [], "funding": []}}
        state = run_backtest(data)
        report = summarize(state)
        for row in report["channels"]:
            self.assertTrue(row["final"] == row["final"])  # 不是 NaN
            self.assertGreater(row["final"], 0)
        closed = [t for ch in state["channels"].values() for t in ch["closed"]]
        for t in closed:
            self.assertGreater(t["fees"], 0)
            self.assertAlmostEqual(t["netPnl"], t["grossPnl"] - t["fees"] + t["funding"])


if __name__ == "__main__":
    unittest.main()
