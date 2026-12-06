"""按固定保证金换成 OKX 张数。只读公共合约规格，不下单。"""

from __future__ import annotations

import math

MAX_LEVERAGE = 10
MAX_POSITIONS = 2
# 每单保证金 = 已实现权益的一半。本金 10 U 时就是 5 U，所以最多同时 2 单。
MARGIN_FRAC = 0.50
# 止损打满时，单笔亏损不超过已实现权益的这个比例。杠杆按这个上限反推，再封顶到通道原杠杆。
ORDER_RISK_CAP = 0.018


def order_margin(realized_equity: float) -> float:
    """已实现权益的 50%。权益回到 10 U 就是 5 U；亏损后变小，不会加码。"""
    if realized_equity <= 0:
        return 0.0
    return realized_equity * MARGIN_FRAC


def size_coin(
    entry: float,
    sl: float,
    realized_equity: float,
    leverage: int,
    spec: dict | None,
    risk_cap: float = ORDER_RISK_CAP,
    max_min_notional: float | None = None,
) -> tuple[float, float, int, str]:
    """返回 (币数量, 实际保证金, 实际杠杆, 原因)。原因非空表示跳过。

    保证金固定为已实现权益的一半。杠杆 = 风险上限 / (保证金 × 止损%)，再封顶到通道原杠杆。
    张数向下取整。1 倍仍超风险、不到最小张数、或最小张数名义超过上限，就跳过。
    """
    spec = spec or {}
    ct = float(spec.get("ctVal") or 0)
    lot = float(spec.get("lotSz") or 0)
    mn = float(spec.get("minSz") or 0)
    if ct <= 0 or lot <= 0 or mn <= 0:
        return 0.0, 0.0, 0, "没有合约面值或最小张数"
    if entry <= 0 or sl is None or realized_equity <= 0:
        return 0.0, 0.0, 0, "价格或本金无效"
    stop = abs(entry - sl)
    if stop <= 0:
        return 0.0, 0.0, 0, "止损距离为 0"
    stop_pct = stop / entry
    margin = order_margin(realized_equity)
    if margin <= 0:
        return 0.0, 0.0, 0, "已实现权益不够支付保证金"
    min_notional = mn * ct * entry
    if max_min_notional is not None and min_notional > float(max_min_notional) + 1e-9:
        return 0.0, 0.0, 0, f"最小一张名义 {min_notional:.2f}U 超过 {float(max_min_notional):.0f}U"
    cap_loss = realized_equity * float(risk_cap)
    raw_lev = cap_loss / (margin * stop_pct) if margin * stop_pct else 0.0
    lev_cap = min(MAX_LEVERAGE, max(1, int(leverage or 1)))
    if raw_lev < 1 - 1e-9:
        return 0.0, 0.0, 0, f"1倍杠杆止损 {margin * stop_pct:.4f}U 超过风险上限 {cap_loss:.4f}U"
    lev = min(lev_cap, max(1, int(math.floor(raw_lev + 1e-9))))
    target = margin * lev
    steps = math.floor((target / entry) / ct / lot + 1e-9)
    cts = steps * lot
    if cts + 1e-9 < mn:
        return 0.0, 0.0, lev, f"保证金 {margin:.4f}U × {lev}x 取整后 {cts:g} 张，不到最小 {mn:g} 张"
    coin = cts * ct
    notional = coin * entry
    actual_margin = notional / lev
    loss = coin * stop
    if loss > cap_loss + 1e-6:
        return 0.0, 0.0, lev, f"止损亏损 {loss:.4f}U 超过已实现权益的 {float(risk_cap):.1%}（{cap_loss:.4f}U）"
    return coin, actual_margin, lev, ""
