"""JSON 状态。重启后续跑；不写入密钥。"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from .config import BASE_EQUITY, CHANNEL_IDS

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
STATE_PATH = DATA / "state.json"
SNAPSHOT_PATH = DATA / "snapshot.json"
SECRETS_PATH = DATA / "local_secrets.json"


def fresh_channel() -> dict:
    return {
        "cash": BASE_EQUITY,
        "positions": [],
        "plans": [],
        "closed": [],
        "events": [],
        "log": [],
        "curve": [],
        "peak": BASE_EQUITY,
        "maxDd": 0.0,
        "lastEventAt": 0,
        "cooldown": {},
        "seq": 0,
        "idSeq": 0,
        "scan": {
            "cycle": 0,
            "universe": 0,
            "liquid": 0,
            "top": 0,
            "filtered": 0,
            "passed": 0,
            "profile": "balanced",
            "profileScore": 50,
            "btcBias": "FLAT",
            "dayPnlPct": 0.0,
            "openRiskPct": 0.0,
        },
    }


def fresh_state() -> dict:
    return {
        "version": 1,
        "channels": {k: fresh_channel() for k in CHANNEL_IDS},
        "learning": {"components": {}, "watch": []},
        "config": {
            "ch01": {"marginPct": 0.06, "leverage": 5, "riskPct": 0.004, "verified": False, "autopilot": False},
            "ch02": {"marginPct": 0.06, "leverage": 5, "riskPct": 0.004, "verified": False, "autopilot": False},
            "ch03": {"marginPct": 0.05, "leverage": 5, "riskPct": 0.0035, "verified": False, "autopilot": False},
            "ch04": {"marginPct": 0.12, "leverage": 3, "riskPct": 0.004, "verified": False, "autopilot": False},
        },
        "logs": [],
        "cycle": 0,
        "bootAt": 0,
        "view": {"tickers": {}, "rows": [], "doctor": {}, "ws": {"connected": False, "msgs": 0, "error": ""}},
    }


def load_state(path: Path | None = None) -> dict:
    path = path or STATE_PATH
    if not path.exists():
        return fresh_state()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return fresh_state()
    base = fresh_state()
    if not isinstance(data, dict) or "channels" not in data:
        return base
    for k, ch in base["channels"].items():
        got = data.get("channels", {}).get(k) or {}
        ch.update({kk: got[kk] for kk in ch if kk in got})
        if "scan" in got and isinstance(got["scan"], dict):
            ch["scan"].update(got["scan"])
    data_learning = data.get("learning") or {}
    base["learning"]["components"] = data_learning.get("components") or {}
    base["learning"]["watch"] = data_learning.get("watch") or []
    if isinstance(data.get("config"), dict):
        for k, cfg in data["config"].items():
            if k in base["config"] and isinstance(cfg, dict):
                base["config"][k].update(cfg)
    base["logs"] = data.get("logs") or []
    base["cycle"] = int(data.get("cycle") or 0)
    base["bootAt"] = int(data.get("bootAt") or 0)
    if isinstance(data.get("view"), dict):
        base["view"].update(data["view"])
    return base


def save_state(state: dict, path: Path | None = None) -> None:
    path = path or STATE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    blob = json.dumps(state, ensure_ascii=False, separators=(",", ":"))
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(blob)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def apply_channel_status(state: dict) -> None:
    path = DATA / "channel_status.json"
    if not path.exists():
        return
    try:
        status = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    for cid, row in status.items():
        cfg = state["config"].get(cid)
        if not isinstance(row, dict) or cfg is None:
            continue
        ok = bool(row.get("verified"))
        cfg["verified"] = ok
        cfg["autopilot"] = ok


def load_secrets() -> dict:
    if not SECRETS_PATH.exists():
        return {}
    try:
        return json.loads(SECRETS_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def save_secrets(data: dict) -> None:
    SECRETS_PATH.parent.mkdir(parents=True, exist_ok=True)
    SECRETS_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(SECRETS_PATH, 0o600)
    except OSError:
        pass
