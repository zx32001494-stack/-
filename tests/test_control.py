import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine.control import ControlError, apply_control, check_pin
from engine.server import Handler
from engine.sim import _enabled, _size
from engine.store import fresh_state, load_state, save_state
from tools.proxy import PinGuard, Proxy, post_block_reason


def _http(port, path, body=None, pin=None, method="POST"):
    data = None if body is None else json.dumps(body).encode()
    headers = {}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if pin is not None:
        headers["X-Control-PIN"] = pin
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            raw = resp.read()
            return resp.status, json.loads(raw.decode() or "{}")
    except urllib.error.HTTPError as e:
        raw = e.read().decode() or "{}"
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = {"error": raw}
        return e.code, payload


class _Paper:
    def __init__(self, state):
        self.state = state
        self.lock = threading.Lock()

    def apply_control(self, channel, body):
        with self.lock:
            result = apply_control(self.state, channel, body)
            save_state(self.state)
            return result


class ControlTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.state_path = self.root / "state.json"
        self.backup = self.root / "backup"
        self.secrets = self.root / "secrets.json"
        self.patches = [
            mock.patch("engine.store.STATE_PATH", self.state_path),
            mock.patch("engine.control.BACKUP_DIR", self.backup),
            mock.patch("engine.control.SECRETS_FILE", self.secrets),
            mock.patch.dict(os.environ, {"OKX_BOARD_PIN": "2468"}, clear=False),
        ]
        for p in self.patches:
            p.start()
        self.state = fresh_state()
        self.state["channels"]["ch02"]["closed"].append({"netPnl": 3, "seq": 1})
        save_state(self.state, self.state_path)
        Handler.engine = _Paper(self.state)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def test_wrong_pin_is_403(self):
        code, body = _http(self.port, "/api/control/ch02", {"autopilot": True}, pin="nope")
        self.assertEqual(code, 403)
        self.assertIn("PIN", body["error"])
        self.assertTrue(check_pin("2468") is None)

    def test_missing_pin_config_rejects(self):
        os.environ["OKX_BOARD_PIN"] = ""
        code, body = _http(self.port, "/api/control/ch02", {"autopilot": True}, pin="2468")
        self.assertEqual(code, 403)
        self.assertIn("未设置", body["error"])

    def test_correct_pin_updates_without_reset(self):
        code, body = _http(
            self.port,
            "/api/control/ch02",
            {"autopilot": True, "capital": 2500, "reset": False, "marginPct": 8},
            pin="2468",
        )
        self.assertEqual(code, 200, body)
        self.assertTrue(body["config"]["autopilot"])
        self.assertEqual(body["config"]["capital"], 2500)
        self.assertAlmostEqual(body["config"]["marginPct"], 0.08)
        self.assertFalse(body["reset"])
        saved = load_state(self.state_path)
        self.assertEqual(saved["channels"]["ch02"]["closed"][0]["netPnl"], 3)
        self.assertTrue(saved["config"]["ch02"]["autopilot"])
        self.assertFalse(saved["config"]["ch02"]["verified"])

    def test_capital_rejected_while_open(self):
        self.state["channels"]["ch01"]["positions"].append(
            {"id": "P1", "qty": 1, "closed": False, "instId": "BTC-USDT-SWAP", "entry": 100}
        )
        code, body = _http(self.port, "/api/control/ch01", {"capital": 8000, "reset": True}, pin="2468")
        self.assertEqual(code, 409)
        self.assertIn("持仓", body["error"])
        self.assertEqual(len(self.state["channels"]["ch01"]["positions"]), 1)

    def test_reset_backs_up_ledger(self):
        code, body = _http(self.port, "/api/control/ch02", {"capital": 1500, "reset": True}, pin="2468")
        self.assertEqual(code, 200, body)
        self.assertTrue(body["reset"])
        self.assertTrue((self.backup).exists())
        files = list(self.backup.glob("ch02-*.json"))
        self.assertEqual(len(files), 1)
        backed = json.loads(files[0].read_text(encoding="utf-8"))
        self.assertEqual(backed["ledger"]["closed"][0]["netPnl"], 3)
        self.assertEqual(self.state["channels"]["ch02"]["cash"], 1500)
        self.assertEqual(self.state["channels"]["ch02"]["closed"], [])

    def test_autopilot_not_verified(self):
        state = fresh_state()
        state["config"]["ch02"]["verified"] = True
        state["config"]["ch02"]["autopilot"] = False
        self.assertFalse(_enabled(state, "ch02"))
        state["config"]["ch02"]["autopilot"] = True
        state["config"]["ch02"]["verified"] = False
        self.assertTrue(_enabled(state, "ch02"))
        state["research"] = True
        state["config"]["ch02"]["autopilot"] = False
        self.assertTrue(_enabled(state, "ch02"))

    def test_margin_usdt_caps_next_order(self):
        state = fresh_state()
        state["config"]["ch01"]["capital"] = 2000
        state["config"]["ch01"]["marginMode"] = "usdt"
        state["config"]["ch01"]["marginUSDT"] = 100
        _qty, margin, _lev, why = _size(state, "ch01", 100, 99.9)
        self.assertEqual(why, "")
        self.assertAlmostEqual(margin, 100)

    def test_bad_range(self):
        with self.assertRaises(ControlError):
            apply_control(self.state, "ch02", {"capital": 0})


class ProxyTests(unittest.TestCase):
    def test_post_rules(self):
        self.assertIn("只允许", post_block_reason("/api/close", True))
        self.assertIn("X-Control-PIN", post_block_reason("/api/control/ch01", False))
        self.assertEqual(post_block_reason("/api/control/ch01", True), "")

    def test_rate_limit(self):
        guard = PinGuard(limit=3, window=60)
        self.assertFalse(guard.blocked("1.1.1.1", 0))
        for i in range(3):
            guard.fail("1.1.1.1", i)
        self.assertTrue(guard.blocked("1.1.1.1", 10))
        self.assertFalse(guard.blocked("1.1.1.1", 80))

    def test_proxy_blocks_other_posts(self):
        class Upstream(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def do_GET(self):
                raw = b'{"ok":true}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self):
                if self.path.startswith("/api/control/") and self.headers.get("X-Control-PIN") == "2468":
                    raw = b'{"ok":true}'
                    code = 200
                else:
                    raw = b'{"ok":false,"error":"bad pin"}'
                    code = 403
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        up = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
        up_port = up.server_address[1]
        threading.Thread(target=up.serve_forever, daemon=True).start()
        Proxy.upstream = f"http://127.0.0.1:{up_port}"
        Proxy.guard = PinGuard(limit=2, window=60)
        proxy = ThreadingHTTPServer(("127.0.0.1", 0), Proxy)
        port = proxy.server_address[1]
        threading.Thread(target=proxy.serve_forever, daemon=True).start()
        try:
            self.assertEqual(_http(port, "/api/snapshot", method="GET")[0], 200)
            code, body = _http(port, "/api/control/ch01", {"autopilot": True}, pin="2468")
            self.assertEqual(code, 200, body)
            self.assertEqual(_http(port, "/api/close", {"channel": "ch01"}, pin="2468")[0], 403)
            self.assertEqual(_http(port, "/api/control/ch01", {"autopilot": True})[0], 403)
            self.assertEqual(_http(port, "/api/control/ch01", {"autopilot": True})[0], 429)
        finally:
            proxy.shutdown()
            proxy.server_close()
            up.shutdown()
            up.server_close()


if __name__ == "__main__":
    unittest.main()
