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
    max_positions: int | None = None,
    side_cap: int | None = None,
) -> tuple[bool, str]:
    if entry and tp1 and qty and not tp_covers_cost(side, entry, tp1, qty):
        return False, "TP1 覆盖不了往返成本"
    ch = open_positions(positions, channel)
    for p in ch:
        if p["instId"] != inst_id:
            continue
        if p.get("side") != side:
            return False, "同一合约不做反向"
        return False, "已持有该合约"
    if channel == "ch04" and score is not None and score < CH04_MIN_SCORE:
        return False, f"置信度 {score:.1f} < {CH04_MIN_SCORE:.0f}"
    if side_cap is not None and int(side_cap) > 0:
        same = sum(1 for p in ch if p.get("side") == side)
        if same >= int(side_cap):
            return False, f"同向已达 {int(side_cap)} 仓"
    # 每单用掉已实现权益的一截保证金。总仓数和同向仓数分开限。
    from .sizing import MAX_POSITIONS

    limit = int(max_positions or MAX_POSITIONS)
    if len(ch) >= limit:
        return False, f"已达 {limit} 仓上限"
    _ = (model, side, CH03_SLOTS)
    used = sum(p.get("margin") or 0 for p in ch)
    cap = 1.0
    if channel == "ch00":
        from .config import POOL_MARGIN_CAP

        cap = float(POOL_MARGIN_CAP)
    if equity <= 0 or used + margin > equity * cap + 1e-6:
        if channel == "ch00":
            return False, "总保证金超过权益的 80%"
        return False, "可用保证金不足"
    return True, ""
