"""JSON 状态。重启后续跑；不写入密钥。"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from .config import (
    BASE_EQUITY,
    CHANNEL_IDS,
    LEGACY_IDS,
    POOL_EQUITY,
    POOL_SOURCES,
    POOL_VARIANT,
    ch00_defaults,
)

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
STATE_PATH = DATA / "state.json"
SNAPSHOT_PATH = DATA / "snapshot.json"
SECRETS_PATH = DATA / "local_secrets.json"


def channel_equity_base(cfg: dict | None) -> float:
    cfg = cfg or {}
    try:
        capital = float(cfg.get("capital") or 0)
    except (TypeError, ValueError):
        capital = 0.0
    if capital > 0:
        return capital
    try:
        return float(cfg.get("equity") or BASE_EQUITY)
    except (TypeError, ValueError):
        return BASE_EQUITY


def fresh_channel(cash: float | None = None) -> dict:
    cash = BASE_EQUITY if cash is None else float(cash)
    return {
        "cash": cash,
        "positions": [],
        "plans": [],
        "closed": [],
        "events": [],
        "log": [],
        "curve": [],
        "peak": cash,
        "maxDd": 0.0,
        "lastEventAt": 0,
        "cooldown": {},
        "lossCoolMin": 0,
        "lossCoolUntil": 0,
        "lossStreak": 0,
        "sourceLoss": {},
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
    state = {
        "version": 1,
        "channels": {k: fresh_channel() for k in CHANNEL_IDS},
        "learning": {"components": {}, "watch": []},
        "config": {
            "ch00": ch00_defaults(),
            "ch01": {"marginPct": 0.50, "leverage": 5, "riskPct": 0.02, "maxPos": 1, "equity": 10.0, "verified": True, "autopilot": False, "lossCoolMin": 60},
            "ch02": {"marginPct": 0.50, "leverage": 5, "riskPct": 0.02, "maxPos": 1, "equity": 10.0, "verified": False, "autopilot": False, "lossCoolMin": 60, "entryMode": "slow"},
            "ch03": {"marginPct": 0.50, "leverage": 5, "riskPct": 0.02, "maxPos": 1, "equity": 10.0, "verified": False, "autopilot": False, "lossCoolMin": 60},
            "ch04": {"marginPct": 0.50, "leverage": 3, "riskPct": 0.02, "maxPos": 1, "equity": 10.0, "verified": False, "autopilot": False, "lossCoolMin": 60},
        },
        "logs": [],
        "cycle": 0,
        "bootAt": 0,
        "accountBase": BASE_EQUITY,
        "view": {"tickers": {}, "rows": [], "doctor": {}, "ws": {"connected": False, "msgs": 0, "error": ""}},
    }
    # 连亏两笔后冷静 60 分钟。平仓记账读的是通道上的分钟数。
    for cid in ("ch00", "ch01", "ch02", "ch03", "ch04"):
        state["channels"][cid]["lossCoolMin"] = int(state["config"][cid].get("lossCoolMin") or 60)
    state["channels"]["ch00"]["cash"] = POOL_EQUITY
    state["channels"]["ch00"]["peak"] = POOL_EQUITY
    state["poolMigrated"] = True
    return state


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
    if "accountBase" in data:
        base["accountBase"] = data["accountBase"]
    else:
        base.pop("accountBase", None)
    raw_ch00 = {}
    raw_cfg = data.get("config")
    if isinstance(raw_cfg, dict) and isinstance(raw_cfg.get("ch00"), dict):
        raw_ch00 = raw_cfg["ch00"]
    if isinstance(data.get("seenBars"), dict):
        base["seenBars"] = data["seenBars"]
    if isinstance(data.get("liq3Seen"), dict):
        base["liq3Seen"] = {str(k): int(v) for k, v in data["liq3Seen"].items()}
    if isinstance(data.get("view"), dict):
        base["view"].update(data["view"])
    # fresh_state 自己已经是迁过的形状。读旧文件时要按文件里的标记来，缺了就再迁一次。
    base["poolMigrated"] = bool(data.get("poolMigrated"))
    migrate_pool(base)
    adopt_variant_b(base, raw_ch00)
    return base


def migrate_pool(state: dict) -> bool:
    """补上 40U 总账户，并关掉四个旧通道的自动开单。

    不改它们的现金、持仓、平仓和曲线。已经迁过的账本不再改开关。
    旧账本只要有平仓，就标上 accountBase，避免下次启动把历史清掉。
    """
    changed = False
    channels = state.setdefault("channels", {})
    config = state.setdefault("config", {})
    if "ch00" not in channels:
        channels["ch00"] = fresh_channel(POOL_EQUITY)
        channels["ch00"]["lossCoolMin"] = 60
        changed = True
    if "ch00" not in config:
        config["ch00"] = ch00_defaults()
        changed = True
    else:
        src = config["ch00"].get("sources")
        if not isinstance(src, dict):
            config["ch00"]["sources"] = dict(POOL_SOURCES)
            changed = True
        if "showLegacy" not in config["ch00"]:
            config["ch00"]["showLegacy"] = False
            changed = True
    if not state.get("poolMigrated"):
        for cid in LEGACY_IDS:
            cfg = config.get(cid)
            if isinstance(cfg, dict):
                cfg["autopilot"] = False
        state["poolMigrated"] = True
        changed = True
    legacy_closed = False
    for cid in LEGACY_IDS:
        ch = channels.get(cid) or {}
        if ch.get("closed"):
            legacy_closed = True
            break
    if legacy_closed and state.get("accountBase") != BASE_EQUITY:
        state["accountBase"] = BASE_EQUITY
        changed = True
    return changed


def adopt_variant_b(state: dict, raw_ch00: dict | None) -> bool:
    """把总账户配置收成纸面变体 B。不改现金、持仓、平仓和曲线。

    已经在账本里标过 variant=B 的配置保持操作员后来改过的风险数字。
    缺的 sideCap、pyramid、eqFilter 仍补上。旧账本第一次读到新代码时，
    风险从 2% 改成 3%，并写上加仓、同向上限和近 3 笔减仓。
    """
    cfg = state.setdefault("config", {}).setdefault("ch00", {})
    raw = raw_ch00 if isinstance(raw_ch00, dict) else {}
    defaults = ch00_defaults()
    changed = False
    if raw.get("variant") == POOL_VARIANT:
        for key in ("sideCap", "pyramid", "eqFilter"):
            if key not in raw:
                value = defaults[key]
                cfg[key] = dict(value) if isinstance(value, dict) else value
                changed = True
        return changed
    for key in ("riskPct", "sideCap", "pyramid", "eqFilter", "variant"):
        value = defaults[key]
        cfg[key] = dict(value) if isinstance(value, dict) else value
        changed = True
    return changed


def ensure_account_base(state: dict) -> bool:
    """账本还是旧的 10 万 U 起点时，清成每个通道自己的本金。学习权重保留。"""
    if state.get("accountBase") == BASE_EQUITY:
        return False
    learning = state.get("learning") or {"components": {}, "watch": []}
    for cid in CHANNEL_IDS:
        cfg = (state.get("config") or {}).get(cid) or {}
        cash = channel_equity_base(cfg)
        ch = fresh_channel(cash)
        if cfg.get("lossCoolMin"):
            ch["lossCoolMin"] = int(cfg["lossCoolMin"])
        state["channels"][cid] = ch
    state["learning"] = learning
    state["logs"] = []
    state["cycle"] = 0
    state["accountBase"] = BASE_EQUITY
    state.pop("seenBars", None)
    state.pop("liq3Seen", None)
    state["view"] = {"tickers": {}, "rows": [], "doctor": {}, "ws": {"connected": False, "msgs": 0, "error": ""}}
    hist = DATA / "history" / "equity.jsonl"
    if hist.exists():
        hist.write_text("", encoding="utf-8")
    return True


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


def apply_channel_status(state: dict, path: Path | None = None) -> None:
    path = path or (DATA / "channel_status.json")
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
        # 控制面板改过的开关、本金、保证金优先于 channel_status.json。
        if not cfg.get("panelAutopilot"):
            if "autopilot" in row:
                cfg["autopilot"] = bool(row.get("autopilot"))
            else:
                cfg["autopilot"] = ok
        if "riskPct" in row:
            cfg["riskPct"] = float(row["riskPct"])
        if "sideCap" in row:
            try:
                cfg["sideCap"] = int(row["sideCap"])
            except (TypeError, ValueError):
                pass
        if isinstance(row.get("pyramid"), dict):
            src = row["pyramid"]
            try:
                cfg["pyramid"] = {
                    "adds": int(src.get("adds") or 0),
                    "r": float(src.get("r") or 0),
                    "size": float(src.get("size") or 0),
                }
            except (TypeError, ValueError):
                pass
        if isinstance(row.get("eqFilter"), dict):
            src = row["eqFilter"]
            try:
                scale = src.get("scale")
                cfg["eqFilter"] = {
                    "mode": str(src.get("mode") or ""),
                    "n": int(src.get("n") or 0),
                    "scale": float(1 if scale is None else scale),
                }
            except (TypeError, ValueError):
                pass
        if "equity" in row and not cfg.get("panelCapital"):
            cfg["equity"] = float(row["equity"])
        if "leverage" in row:
            cfg["leverage"] = int(row["leverage"])
        if "maxMinNotional" in row:
            cfg["maxMinNotional"] = float(row["maxMinNotional"])
        if "maxPos" in row:
            cfg["maxPos"] = int(row["maxPos"])
        if "lossCoolMin" in row:
            cfg["lossCoolMin"] = int(row["lossCoolMin"])
            ch = state["channels"].get(cid)
            if ch is not None:
                ch["lossCoolMin"] = int(row["lossCoolMin"])
        if "marginPct" in row and not cfg.get("panelMargin"):
            cfg["marginPct"] = float(row["marginPct"])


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
