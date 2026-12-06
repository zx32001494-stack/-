"""按固定保证金换成 OKX 张数。只读公共合约规格，不下单。"""

from __future__ import annotations

import math

MAX_LEVERAGE = 10
# 每单保证金 = 已实现权益的 50%。本金 10 U 时就是 5 U，同时只开 1 单。
MAX_POSITIONS = 1
MARGIN_FRAC = 0.50
# 止损打满时，单笔亏损不超过已实现权益的 2%。10 U 时就是 0.20 U。
ORDER_RISK_CAP = 0.02


def order_margin(realized_equity: float, margin_frac: float | None = None) -> float:
    """已实现权益乘保证金比例。25 U 的 20% 是 5 U；亏了变小，不会加码。"""
    if realized_equity <= 0:
        return 0.0
    frac = MARGIN_FRAC if margin_frac is None else float(margin_frac)
    return realized_equity * frac


def size_coin(
    entry: float,
    sl: float,
    realized_equity: float,
    leverage: int,
    spec: dict | None,
    risk_cap: float = ORDER_RISK_CAP,
    max_min_notional: float | None = None,
    margin_frac: float | None = None,
) -> tuple[float, float, int, str]:
    """返回 (币数量, 实际保证金, 实际杠杆, 原因)。原因非空表示跳过。

    保证金是已实现权益的 50%。杠杆 = 风险上限 / (保证金 × 止损%)，再封顶到通道原杠杆。
    先按这个杠杆算名义，再把张数向下取整。取整后不到最小张数时，若最小一张的止损仍不超过风险上限，就开最小一张。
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
    margin = order_margin(realized_equity, margin_frac)
    if margin <= 0:
        return 0.0, 0.0, 0, "已实现权益不够支付保证金"
    min_notional = mn * ct * entry
    if max_min_notional is not None and min_notional > float(max_min_notional) + 1e-9:
        return 0.0, 0.0, 0, f"最小一张名义 {min_notional:.2f}U 超过 {float(max_min_notional):.0f}U"
    cap_loss = realized_equity * float(risk_cap)
    one_x_loss = margin * stop_pct
    lev_cap = min(MAX_LEVERAGE, max(1, int(leverage or 1)))
    if one_x_loss > cap_loss + 1e-9:
        return 0.0, 0.0, 0, f"1倍杠杆止损 {one_x_loss:.4f}U 超过风险上限 {cap_loss:.4f}U"
    raw_lev = cap_loss / one_x_loss if one_x_loss else 0.0
    lev_exact = min(float(lev_cap), raw_lev)
    target = margin * lev_exact
    step_notional = ct * lot * entry
    if step_notional <= 0:
        return 0.0, 0.0, 0, "没有合约面值或最小张数"
    steps = math.floor(target / step_notional + 1e-8)
    cts = steps * lot
    min_notional = mn * ct * entry
    if cts + 1e-9 < mn:
        # 向下取整会掉到最小张数下面。最小一张的止损仍在风险上限内就开最小一张。
        if min_notional * stop_pct <= cap_loss + 1e-9 and min_notional <= margin * lev_cap + 1e-6:
            cts = mn
        else:
            return 0.0, 0.0, 0, f"取整后不到最小 {mn:g} 张，最小一张止损 {min_notional * stop_pct:.4f}U 超过风险上限 {cap_loss:.4f}U"
    coin = cts * ct
    notional = coin * entry
    loss = notional * stop_pct
    if loss > cap_loss + 1e-6:
        return 0.0, 0.0, 0, f"止损亏损 {loss:.4f}U 超过已实现权益的 {float(risk_cap):.1%}（{cap_loss:.4f}U）"
    lev = min(lev_cap, max(1, int(math.ceil(notional / margin - 1e-8))))
    actual_margin = notional / lev
    return coin, actual_margin, lev, ""
