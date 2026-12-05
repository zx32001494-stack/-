"""开仓前的硬风控。返回 (允许, 原因)。"""

from __future__ import annotations

from .accounting import tp_covers_cost
from .config import CH03_SLOTS, CH04_MIN_SCORE


def open_positions(positions: list[dict], channel: str | None = None) -> list[dict]:
    out = []
    for p in positions:
        if p.get("closed") or p.get("qty", 0) <= 0:
            continue
        if channel and p["channel"] != channel:
            continue
        out.append(p)
    return out


def can_open(
    positions: list[dict],
    *,
    channel: str,
    inst_id: str,
    side: str,
    margin: float,
    equity: float,
    model: str = "",
    score: float | None = None,
    entry: float = 0,
    tp1: float = 0,
    qty: float = 0,
) -> tuple[bool, str]:
    if entry and tp1 and qty and not tp_covers_cost(side, entry, tp1, qty):
        return False, "TP1 覆盖不了往返成本"
    ch = open_positions(positions, channel)
    if any(p["instId"] == inst_id for p in ch):
        return False, "已持有该合约"
    if channel == "ch04":
        if score is not None and score < CH04_MIN_SCORE:
            return False, f"置信度 {score:.1f} < {CH04_MIN_SCORE:.0f}"
        if len(ch) >= 5:
            return False, "已达 5 仓上限"
        same = [p for p in ch if p["side"] == side]
        if len(same) >= 3:
            return False, "同向已达 3 仓"
    elif channel == "ch03":
        if len(ch) >= 16:
            return False, "16 个槽位已满"
        slot = [p for p in ch if p.get("model") == model]
        if model in ("A", "B") and len(slot) >= CH03_SLOTS:
            track = "趋势" if model == "A" else "回撤"
            return False, f"{track}轨槽位已满 {CH03_SLOTS}/{CH03_SLOTS}"
    else:
        limit = 4
        if len(ch) >= limit:
            return False, f"已达 {limit} 仓上限"
    used = sum(p.get("margin") or 0 for p in ch)
    if equity <= 0 or used + margin > equity * 0.98:
        return False, "可用保证金不足"
    return True, ""
