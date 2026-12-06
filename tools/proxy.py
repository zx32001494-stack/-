"""本机纸面看板代理。

GET 和 HEAD 原样转到上游。POST 只放行 /api/control/*，并且必须带 X-Control-PIN。
其余请求返回 403。PIN 错误（缺头，或上游返回 403）按来源地址限速。

用法：
    python3 tools/proxy.py --listen 127.0.0.1:8790 --upstream http://127.0.0.1:8787
"""

from __future__ import annotations

import argparse
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

HOP = {"host", "content-length", "connection", "proxy-connection", "transfer-encoding"}


class PinGuard:
    def __init__(self, limit: int = 8, window: float = 60.0) -> None:
        self.limit = limit
        self.window = window
        self.fails: dict[str, list[float]] = {}
        self.lock = threading.Lock()

    def _trim(self, ip: str, now: float) -> None:
        kept = [t for t in self.fails.get(ip, []) if now - t < self.window]
        if kept:
            self.fails[ip] = kept
        elif ip in self.fails:
            del self.fails[ip]

    def blocked(self, ip: str, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        with self.lock:
            self._trim(ip, now)
            return len(self.fails.get(ip, [])) >= self.limit

    def fail(self, ip: str, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        with self.lock:
            self._trim(ip, now)
            self.fails.setdefault(ip, []).append(now)


def post_block_reason(path: str, has_pin: bool) -> str:
    """返回拒绝原因。空字符串表示可以转发。"""
    clean = path.split("?", 1)[0]
    if not clean.startswith("/api/control/"):
        return "只允许 POST /api/control/*"
    if not has_pin:
        return "缺少 X-Control-PIN"
    return ""


class Proxy(BaseHTTPRequestHandler):
    upstream = "http://127.0.0.1:8787"
    guard = PinGuard()

    def log_message(self, fmt, *args):
        return

    def _send(self, code: int, body: bytes, content_type: str = "application/json; charset=utf-8") -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _deny(self, code: int, message: str) -> None:
        raw = json.dumps({"ok": False, "error": message}, ensure_ascii=False).encode()
        self._send(code, raw)

    def do_GET(self):
        self._forward("GET")

    def do_HEAD(self):
        self._forward("HEAD")

    def do_OPTIONS(self):
        self._forward("OPTIONS")

    def do_POST(self):
        ip = self.client_address[0]
        if self.guard.blocked(ip):
            self._deny(429, "PIN 错误次数过多，请稍后再试")
            return
        has_pin = bool((self.headers.get("X-Control-PIN") or "").strip())
        reason = post_block_reason(self.path, has_pin)
        if reason:
            self.guard.fail(ip)
            self._deny(403, reason)
            return
        status = self._forward("POST")
        if status == 403:
            self.guard.fail(ip)

    def _forward(self, method: str) -> int:
        url = self.upstream.rstrip("/") + self.path
        length = int(self.headers.get("Content-Length") or 0)
        data = self.rfile.read(length) if method == "POST" and length else None
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP}
        req = Request(url, data=data, headers=headers, method=method)
        try:
            with urlopen(req, timeout=30) as resp:
                body = resp.read()
                status = resp.status
                ctype = resp.headers.get("Content-Type") or "application/octet-stream"
        except HTTPError as e:
            body = e.read()
            status = e.code
            ctype = e.headers.get("Content-Type") if e.headers else "application/json; charset=utf-8"
        except URLError as e:
            self._deny(502, f"上游不可达：{e.reason}")
            return 502
        self._send(status, body, ctype or "application/octet-stream")
        return status


def main() -> None:
    parser = argparse.ArgumentParser(description="OKX 纸面看板代理")
    parser.add_argument("--listen", default="127.0.0.1:8790")
    parser.add_argument("--upstream", default="http://127.0.0.1:8787")
    args = parser.parse_args()
    host, _, port_s = args.listen.rpartition(":")
    Proxy.upstream = args.upstream
    httpd = ThreadingHTTPServer((host or "127.0.0.1", int(port_s)), Proxy)
    print(f"纸面代理  http://{host or '127.0.0.1'}:{port_s}/  ->  {args.upstream}", flush=True)
    httpd.serve_forever()


if __name__ == "__main__":
    main()
