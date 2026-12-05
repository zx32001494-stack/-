"""OKX 私有下单。默认永不调用。测试、CI、GitHub Actions 一律拒绝。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import urllib.request
from datetime import datetime, timezone

from .okx_client import HOST, UA

CONFIRM = "我确认开启OKX实盘"


def live_allowed(secrets: dict | None) -> tuple[bool, str]:
    if os.environ.get("PAPER_ONLY") == "1":
        return False, "PAPER_ONLY，拒绝实盘"
    if os.environ.get("GITHUB_ACTIONS", "").lower() == "true":
        return False, "GitHub Actions 禁止实盘"
    if os.environ.get("CI"):
        return False, "CI 禁止实盘"
    sec = secrets or {}
    if not sec.get("live") or not sec.get("confirmed"):
        return False, "自动实盘未开启"
    if sec.get("confirmText") != CONFIRM:
        return False, "确认语不匹配"
    if not (sec.get("apiKey") and sec.get("secret") and sec.get("passphrase")):
        return False, "缺少 OKX API 三项"
    return True, ""


def _sign(secret: str, ts: str, method: str, path: str, body: str) -> str:
    pre = f"{ts}{method}{path}{body}"
    mac = hmac.new(secret.encode(), pre.encode(), hashlib.sha256).digest()
    return base64.b64encode(mac).decode()


def place_order(secrets: dict, inst_id: str, side: str, contracts: str, reduce_only: bool = False) -> dict:
    """side: buy/sell。调用方必须先过 live_allowed。本函数在禁止环境下不会联网。"""
    ok, reason = live_allowed(secrets)
    if not ok:
        return {"ok": False, "error": reason}
    path = "/api/v5/trade/order"
    body = {
        "instId": inst_id,
        "tdMode": "cross",
        "side": side,
        "ordType": "market",
        "sz": str(contracts),
    }
    if reduce_only:
        body["reduceOnly"] = True
    raw = json.dumps(body, separators=(",", ":"))
    ts = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    sign = _sign(secrets["secret"], ts, "POST", path, raw)
    req = urllib.request.Request(
        HOST + path,
        data=raw.encode(),
        method="POST",
        headers={
            "User-Agent": UA,
            "Content-Type": "application/json",
            "OK-ACCESS-KEY": secrets["apiKey"],
            "OK-ACCESS-SIGN": sign,
            "OK-ACCESS-TIMESTAMP": ts,
            "OK-ACCESS-PASSPHRASE": secrets["passphrase"],
        },
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode())
