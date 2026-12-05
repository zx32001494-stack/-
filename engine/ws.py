"""OKX 公共 WebSocket。连不上就保持断开，界面不得显示 WS LIVE。"""

from __future__ import annotations

import base64
import json
import os
import socket
import ssl
import struct
import threading
import time


class OkxWS:
    def __init__(self) -> None:
        self.connected = False
        self.msgs = 0
        self.error = ""
        self.prices: dict[str, float] = {}
        self._symbols: list[str] = ["BTC-USDT-SWAP", "ETH-USDT-SWAP", "SOL-USDT-SWAP", "BNB-USDT-SWAP", "XAU-USDT-SWAP"]
        self._stop = False
        self._lock = threading.Lock()

    def set_symbols(self, symbols: list[str]) -> None:
        with self._lock:
            base = ["BTC-USDT-SWAP", "ETH-USDT-SWAP", "SOL-USDT-SWAP", "BNB-USDT-SWAP", "XAU-USDT-SWAP"]
            for s in symbols:
                if s not in base:
                    base.append(s)
            self._symbols = base[:30]

    def start(self) -> None:
        threading.Thread(target=self._loop, name="okx-ws", daemon=True).start()

    def snapshot(self) -> dict:
        return {"connected": self.connected, "msgs": self.msgs, "error": self.error}

    def _loop(self) -> None:
        while not self._stop:
            try:
                self._session()
            except Exception as e:  # noqa: BLE001
                self.connected = False
                self.error = str(e)[:180]
                time.sleep(4)

    def _session(self) -> None:
        host = "ws.okx.com"
        raw = socket.create_connection((host, 8443), timeout=12)
        ctx = ssl.create_default_context()
        sock = ctx.wrap_socket(raw, server_hostname=host)
        sock.settimeout(20)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (
            f"GET /ws/v5/public HTTP/1.1\r\nHost: {host}:8443\r\nUpgrade: websocket\r\n"
            f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n"
            f"User-Agent: OkxPaperBoard/1.0\r\n\r\n"
        )
        sock.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = sock.recv(4096)
            if not chunk:
                raise ConnectionError("握手中断")
            buf += chunk
        head, rest = buf.split(b"\r\n\r\n", 1)
        if b" 101 " not in head:
            raise ConnectionError(head[:120].decode("latin1", "replace"))
        self.connected = True
        self.error = ""
        with self._lock:
            symbols = list(self._symbols)
        args = [{"channel": "tickers", "instId": s} for s in symbols]
        self._send(sock, json.dumps({"op": "subscribe", "args": args}))
        buf = rest
        last_ping = time.time()
        while not self._stop:
            if time.time() - last_ping > 20:
                self._send(sock, "ping")
                last_ping = time.time()
            try:
                chunk = sock.recv(65536)
            except socket.timeout:
                continue
            if not chunk:
                break
            buf += chunk
            while True:
                frame, buf = _pop_frame(buf)
                if frame is None:
                    break
                opcode, payload = frame
                if opcode == 0x8:
                    raise ConnectionError("对端关闭")
                if opcode == 0x9:
                    self._send(sock, payload.decode("latin1", "replace"), opcode=0xA)
                    continue
                if opcode != 0x1:
                    continue
                text = payload.decode("utf-8", "replace")
                if text == "ping":
                    self._send(sock, "pong")
                    continue
                if text == "pong":
                    continue
                self._on_text(text)
        self.connected = False
        sock.close()

    def _on_text(self, text: str) -> None:
        try:
            msg = json.loads(text)
        except json.JSONDecodeError:
            return
        data = msg.get("data")
        if not isinstance(data, list):
            return
        for row in data:
            inst = row.get("instId")
            if not inst or "last" not in row:
                continue
            try:
                self.prices[inst] = float(row["last"])
                self.msgs += 1
            except (TypeError, ValueError):
                continue

    def _send(self, sock, text: str, opcode: int = 0x1) -> None:
        data = text.encode()
        mask = os.urandom(4)
        n = len(data)
        header = bytearray([0x80 | opcode])
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack(">H", n))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack(">Q", n))
        header.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        sock.sendall(bytes(header) + masked)


def _pop_frame(buf: bytes):
    if len(buf) < 2:
        return None, buf
    opcode = buf[0] & 0x0F
    ln = buf[1] & 0x7F
    i = 2
    if ln == 126:
        if len(buf) < 4:
            return None, buf
        ln = struct.unpack(">H", buf[2:4])[0]
        i = 4
    elif ln == 127:
        if len(buf) < 10:
            return None, buf
        ln = struct.unpack(">Q", buf[2:10])[0]
        i = 10
    if len(buf) < i + ln:
        return None, buf
    return (opcode, buf[i : i + ln]), buf[i + ln :]
