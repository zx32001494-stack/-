"""纸面策略控制。只改本机账本和开关，不向交易所发单。"""

from __future__ import annotations

import hmac
import json
import os

from .config import CHANNEL_IDS
from .store import DATA, fresh_channel
from .timeutil import fmt_bj, now_ms

SECRETS_FILE = DATA / "secrets.json"
BACKUP_DIR = DATA / "backup"
CAPITAL_MIN = 1.0
CAPITAL_MAX = 10_000_000.0
MARGIN_USDT_MAX = 5_000_000.0


class ControlError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def configured_pin() -> str:
    env = (os.environ.get("OKX_BOARD_PIN") or "").strip()
    if env:
        return env
    if not SECRETS_FILE.exists():
        return ""
    try:
        data = json.loads(SECRETS_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ""
    if isinstance(data, dict):
        return str(data.get("pin") or "").strip()
    return ""


def pin_matches(given: str, expected: str) -> bool:
    if not given or not expected:
        return False
    a = given.encode()
    b = expected.encode()
    if len(a) != len(b):
        return False
    return hmac.compare_digest(a, b)


def check_pin(given: str) -> None:
    expected = configured_pin()
    if not expected:
        raise ControlError("未设置控制 PIN，拒绝修改", 403)
    if not pin_matches(given or "", expected):
        raise ControlError("PIN 不正确", 403)


def _num(value, name: str) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        raise ControlError(f"{name} 不是数字") from None
    if num != num or num in (float("inf"), float("-inf")):
        raise ControlError(f"{name} 不是数字")
    return num


def _positions_open(ch: dict) -> int:
    n = 0
    for pos in ch.get("positions") or []:
        if pos.get("closed"):
            continue
        try:
            qty = float(pos.get("qty") or 0)
        except (TypeError, ValueError):
            qty = 0
        if qty > 0:
            n += 1
    return n


def _backup(channel: str, ledger: dict, cfg: dict) -> str:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = fmt_bj(now_ms(), "%Y%m%d-%H%M%S")
    path = BACKUP_DIR / f"{channel}-{stamp}.json"
    # 同一秒内重复保存时换一个文件名，避免覆盖。
    seq = 1
    while path.exists():
        seq += 1
        path = BACKUP_DIR / f"{channel}-{stamp}-{seq}.json"
    payload = {
        "channel": channel,
        "savedAt": fmt_bj(now_ms()),
        "tz": "UTC+8",
        "ledger": ledger,
        "config": cfg,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return f"data/backup/{path.name}"


def apply_control(state: dict, channel: str, body: dict) -> dict:
    """改内存里的 state。调用方负责落盘。不会下单。"""
    if channel not in CHANNEL_IDS or channel not in state.get("channels", {}):
        raise ControlError("未知通道", 404)
    if not isinstance(body, dict):
        raise ControlError("请求体必须是 JSON 对象")
    if not any(k in body for k in ("autopilot", "capital", "marginUSDT", "marginPct")):
        raise ControlError("没有要修改的字段")

    cfg = state["config"].setdefault(channel, {})
    ch = state["channels"][channel]
    reset = bool(body.get("reset")) if "reset" in body else False
    if "reset" in body and not isinstance(body.get("reset"), bool):
        raise ControlError("reset 必须是布尔值")

    autopilot = None
    if "autopilot" in body:
        if not isinstance(body.get("autopilot"), bool):
            raise ControlError("autopilot 必须是布尔值")
        autopilot = body["autopilot"]

    capital = None
    if "capital" in body:
        capital = _num(body.get("capital"), "本金")
        if capital < CAPITAL_MIN or capital > CAPITAL_MAX:
            raise ControlError(f"本金需在 {CAPITAL_MIN:g} 到 {CAPITAL_MAX:g} USDT 之间")
        if _positions_open(ch):
            raise ControlError("该通道还有持仓，不能改本金", 409)

    margin_usdt = None
    if "marginUSDT" in body:
        margin_usdt = _num(body.get("marginUSDT"), "每单保证金")
        if margin_usdt <= 0 or margin_usdt > MARGIN_USDT_MAX:
            raise ControlError(f"每单保证金需大于 0 且不超过 {MARGIN_USDT_MAX:g} USDT")
        ceiling = capital if capital is not None else cfg.get("capital")
        try:
            ceiling_n = float(ceiling) if ceiling else 0
        except (TypeError, ValueError):
            ceiling_n = 0
        if ceiling_n > 0 and margin_usdt > ceiling_n:
            raise ControlError("每单保证金不能大于本金")

    margin_pct = None
    if "marginPct" in body:
        raw = _num(body.get("marginPct"), "保证金比例")
        if raw <= 0:
            raise ControlError("保证金比例必须大于 0")
        if raw > 1:
            if raw > 100:
                raise ControlError("保证金比例不能超过 100%")
            raw = raw / 100.0
        margin_pct = raw

    if reset and capital is None:
        raise ControlError("重置账本需要同时给出新本金")

    backed = ""
    if capital is not None and reset:
        backed = _backup(channel, ch, dict(cfg))
        fresh = fresh_channel(capital)
        if cfg.get("lossCoolMin"):
            fresh["lossCoolMin"] = int(cfg["lossCoolMin"])
        state["channels"][channel] = fresh

    if autopilot is not None:
        cfg["autopilot"] = autopilot
        cfg["panelAutopilot"] = True
    if capital is not None:
        cfg["capital"] = capital
        cfg["equity"] = capital
        cfg["panelCapital"] = True
    if margin_usdt is not None:
        cfg["marginUSDT"] = margin_usdt
        cfg["marginMode"] = "usdt"
        cfg["panelMargin"] = True
    if margin_pct is not None:
        cfg["marginPct"] = margin_pct
        cfg["marginMode"] = "pct"
        cfg["panelMargin"] = True

    return {
        "ok": True,
        "paper": True,
        "channel": channel,
        "reset": bool(capital is not None and reset),
        "backup": backed,
        "config": {
            "autopilot": bool(cfg.get("autopilot")),
            "capital": cfg.get("capital"),
            "marginUSDT": cfg.get("marginUSDT"),
            "marginPct": cfg.get("marginPct"),
            "marginMode": cfg.get("marginMode") or "",
            "verified": bool(cfg.get("verified")),
        },
    }
