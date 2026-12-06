"""本地 HTTP：静态页面、快照、SSE、K 线代理、研究接口。只绑 127.0.0.1。"""

from __future__ import annotations

import json
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .live import CONFIRM, live_allowed
from .okx_client import depth_bands
from .research import STRATS, append_log, factor_ic, read_log, run_gates, run_tearsheet
from .store import DATA, ROOT, load_secrets, save_secrets
from .timeutil import now_ms

WEB = ROOT / "web"


class Handler(BaseHTTPRequestHandler):
    engine = None

    def log_message(self, fmt, *args):
        return

    def _send(self, code: int, body: bytes, content_type: str, extra: dict | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode()
        self._send(code, raw, "application/json; charset=utf-8")

    def _read_json(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode())
        except json.JSONDecodeError:
            return {}

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, HEAD, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Control-PIN")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        url = urlparse(self.path)
        path = url.path
        q = parse_qs(url.query)
        try:
            if path == "/api/snapshot":
                _, snap = self.engine.public_snapshot()
                self._json(snap)
                return
            if path == "/api/stream":
                self._stream()
                return
            if path == "/api/health":
                rev, snap = self.engine.public_snapshot()
                self._json({"ok": True, "rev": rev, "booting": bool(snap.get("booting"))})
                return
            if path == "/api/klines":
                inst = (q.get("instId") or ["BTC-USDT-SWAP"])[0]
                bar = (q.get("bar") or ["15m"])[0]
                if bar not in {"1m", "3m", "5m", "15m", "30m", "1H", "4H", "1D"}:
                    bar = "15m"
                rows = self.engine.okx.candles(inst, bar, 200)
                self._json({"instId": inst, "bar": bar, "bars": rows})
                return
            if path == "/api/books":
                inst = (q.get("instId") or ["BTC-USDT-SWAP"])[0]
                book = self.engine.okx.books(inst, 80)
                if not self.engine.specs:
                    try:
                        self.engine.specs = self.engine.okx.instruments()
                    except Exception:
                        self.engine.specs = {}
                ct = (self.engine.specs.get(inst) or {}).get("ctVal") or 0.01
                depth = depth_bands(book, ct)
                fund = None
                try:
                    fund = self.engine.okx.funding(inst)
                except Exception:
                    fund = None
                oi = None
                view_rows = (self.engine.snap.get("rows") or []) if isinstance(self.engine.snap, dict) else []
                for row in view_rows:
                    if row.get("instId") == inst:
                        oi = row.get("oiUsd")
                        break
                self._json({"instId": inst, "funding": fund, "oiUsd": oi, **depth})
                return
            if path == "/api/doctor":
                _, snap = self.engine.public_snapshot()
                self._json(snap.get("doctor") or {})
                return
            if path == "/api/research-log":
                self._json({"rows": read_log()})
                return
            if path in ("/", "/index.html"):
                self._file(WEB / "index.html")
                return
            if path.startswith("/data/"):
                target = (ROOT / path.lstrip("/")).resolve()
                if not str(target).startswith(str(ROOT.resolve())) or not target.is_file():
                    self._send(404, b"not found", "text/plain")
                    return
                self._file(target)
                return
            rel = path.lstrip("/")
            target = (WEB / rel).resolve()
            if str(target).startswith(str(WEB.resolve())) and target.is_file():
                self._file(target)
                return
            self._send(404, b"not found", "text/plain")
        except BrokenPipeError:
            return
        except Exception as e:  # noqa: BLE001
            self._json({"error": str(e)[:300]}, 500)

    def do_POST(self):
        url = urlparse(self.path)
        body = self._read_json()
        try:
            if url.path == "/api/close":
                ev = self.engine.close_position(body.get("channel") or "", body.get("id") or "")
                self._json({"ok": bool(ev), "trade": ev})
                return
            if url.path == "/api/scan":
                self.engine.rescan()
                self._json({"ok": True})
                return
            if url.path == "/api/config":
                self.engine.set_config(body.get("channel") or "ch04", body)
                self._json({"ok": True})
                return
            if url.path.startswith("/api/control/"):
                self._control(url.path, body)
                return
            if url.path == "/api/reset":
                if body.get("confirm") != "重置":
                    self._json({"ok": False, "error": "需要确认语：重置"}, 400)
                    return
                self.engine.reset_channel(body.get("channel") or "ch04")
                self._json({"ok": True})
                return
            if url.path == "/api/settings":
                self._settings(body)
                return
            if url.path == "/api/ch04/backtest":
                self._backtest(body)
                return
            if url.path == "/api/ch04/gates":
                self._gates(body)
                return
            if url.path == "/api/ch04/ic":
                self._ic(body)
                return
            if url.path == "/api/webhook/signal":
                self._webhook(body)
                return
            self._json({"error": "unknown"}, 404)
        except BrokenPipeError:
            return
        except Exception as e:  # noqa: BLE001
            self._json({"error": str(e)[:300], "trace": traceback.format_exc()[-400:]}, 500)

    def _control(self, path: str, body: dict) -> None:
        from .control import ControlError, check_pin

        channel = path[len("/api/control/") :].strip("/")
        if "/" in channel or not channel:
            self._json({"ok": False, "error": "未知通道"}, 404)
            return
        try:
            check_pin(self.headers.get("X-Control-PIN") or "")
            result = self.engine.apply_control(channel, body)
        except ControlError as e:
            self._json({"ok": False, "error": str(e)}, e.status)
            return
        self._json(result)

    def _settings(self, body: dict) -> None:
        current = load_secrets()
        text = body.get("confirmText") or ""
        want_live = bool(body.get("live"))
        if want_live and text != CONFIRM:
            self._json({"ok": False, "error": f"开启实盘需要原样输入：{CONFIRM}"}, 400)
            return
        updated = {
            "apiKey": body.get("apiKey") or current.get("apiKey") or "",
            "secret": body.get("secret") or current.get("secret") or "",
            "passphrase": body.get("passphrase") or current.get("passphrase") or "",
            "live": want_live,
            "confirmed": want_live,
            "confirmText": text if want_live else "",
            "leverage": body.get("leverage") or current.get("leverage") or 3,
            "marginPct": body.get("marginPct") or current.get("marginPct") or 0.18,
        }
        if body.get("clearKeys"):
            updated["apiKey"] = updated["secret"] = updated["passphrase"] = ""
            updated["live"] = False
        save_secrets(updated)
        ok, reason = live_allowed(updated)
        # 不回传密钥
        self._json(
            {
                "ok": True,
                "live": bool(updated["live"]),
                "armed": ok,
                "reason": reason,
                "hasKey": bool(updated["apiKey"]),
                "exchange": "OKX",
            }
        )

    def _bars(self, inst: str, bar: str) -> list[dict]:
        if bar == "1D":
            return self.engine.okx.history(inst, bar, 180)
        if bar == "4H":
            return self.engine.okx.history(inst, bar, 240)
        return self.engine.okx.history(inst, bar, 300)

    def _backtest(self, body: dict) -> None:
        inst = body.get("instId") or "BTC-USDT-SWAP"
        bar = body.get("bar") or "1H"
        strategy = body.get("strategy") or "ema_atr_trend"
        if strategy not in STRATS:
            strategy = "ema_atr_trend"
        bars = self._bars(inst, bar)
        pack = run_tearsheet(bars, strategy, bar)
        append_log("tearsheet", inst, strategy, f"net {pack['net']:.1f} trades {pack['trades']}")
        self._json(pack)

    def _gates(self, body: dict) -> None:
        inst = body.get("instId") or "BTC-USDT-SWAP"
        bar = body.get("bar") or "1H"
        strategy = body.get("strategy") or "ema_atr_trend"
        bars = self._bars(inst, bar)
        result = run_gates(bars, strategy, bar)
        append_log("gates", inst, strategy, json.dumps({g["name"]: g["pass"] for g in result.get("gates") or []}, ensure_ascii=False))
        self._json(result)

    def _ic(self, body: dict) -> None:
        inst = body.get("instId") or "BTC-USDT-SWAP"
        bar = body.get("bar") or "1H"
        bars = self._bars(inst, bar)
        result = factor_ic(bars)
        append_log("factor_ic", inst, "momentum_z", result.get("detail") or "")
        self._json(result)

    def _webhook(self, body: dict) -> None:
        """外部信号只进纸面账本。实盘镜像仍受 live_allowed 约束，测试环境不会发单。"""
        inst = body.get("instId") or ""
        side = body.get("side")
        if not inst.endswith("-USDT-SWAP") or side not in ("long", "short"):
            self._json({"ok": False, "error": "需要 OKX instId 与 long/short"}, 400)
            return
        try:
            entry = float(body.get("entry") or 0)
            sl = float(body.get("sl") or 0)
            tp1 = float(body.get("tp1") or 0)
            tp2 = float(body.get("tp2") or tp1)
        except (TypeError, ValueError):
            self._json({"ok": False, "error": "价格无效"}, 400)
            return
        channel = body.get("channel") or "ch04"
        if channel not in self.engine.state["channels"]:
            channel = "ch04"
        from .sim import _enrich, _size
        from .broker import open_from_signal

        with self.engine.lock:
            qty, margin, lev, _why = _size(self.engine.state, channel, entry, sl, inst=inst)
            sig = _enrich(
                {
                    "side": side,
                    "entry": entry,
                    "sl": sl,
                    "tp1": tp1,
                    "tp2": tp2,
                    "score": float(body.get("score") or 60),
                    "model": "HOOK",
                    "setup": body.get("setup") or "webhook",
                    "note": body.get("note") or "外部信号",
                    "order": "market",
                    "components": {},
                },
                inst,
                qty,
                margin,
                lev,
                now_ms(),
                now_ms(),
                True,
            )
            pos = open_from_signal(self.engine.state, channel, sig, now_ms(), radar=True)
            from .store import save_state

            save_state(self.engine.state)
            self.engine._publish_locked()
        self._json({"ok": bool(pos), "id": pos["id"] if pos else None})

    def _stream(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        last = -1
        try:
            while True:
                rev, snap = self.engine.public_snapshot()
                if rev != last:
                    payload = json.dumps(snap, ensure_ascii=False)
                    self.wfile.write(f"data: {payload}\n\n".encode())
                    self.wfile.flush()
                    last = rev
                time_sleep()
        except (BrokenPipeError, ConnectionResetError):
            return

    def _file(self, path: Path) -> None:
        data = path.read_bytes()
        ctype = {
            ".html": "text/html; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".js": "text/javascript; charset=utf-8",
            ".json": "application/json; charset=utf-8",
            ".svg": "image/svg+xml",
        }.get(path.suffix, "application/octet-stream")
        self._send(200, data, ctype)


def time_sleep():
    import time

    time.sleep(2)


def serve(engine, host: str = "127.0.0.1", port: int = 8787) -> None:
    Handler.engine = engine
    httpd = ThreadingHTTPServer((host, port), Handler)
    print(f"OKX 四策略量化看板  http://{host}:{port}/  (UTC+8)", flush=True)
    httpd.serve_forever()
