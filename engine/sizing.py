"""按固定保证金换成 OKX 张数。只读公共合约规格，不下单。"""

from __future__ import annotations

import math

MAX_LEVERAGE = 10
MAX_POSITIONS = 2
# 每单保证金 = 已实现权益的一半。本金 10 U 时就是 5 U，所以最多同时 2 单。
MARGIN_FRAC = 0.50
# 止损打满时，单笔亏损不超过已实现权益的这个比例。5 倍杠杆、一半保证金时，大约对应 4% 的价格止损。
ORDER_RISK_CAP = 0.10


def order_margin(realized_equity: float) -> float:
    """已实现权益的 50%。权益回到 10 U 就是 5 U；亏损后变小，不会加码。"""
    if realized_equity <= 0:
        return 0.0
    return realized_equity * MARGIN_FRAC


def size_coin(entry: float, sl: float, realized_equity: float, leverage: int, spec: dict | None, risk_cap: float = ORDER_RISK_CAP) -> tuple[float, float, str]:
    """返回 (币数量, 实际保证金, 原因)。原因非空表示跳过。

    名义价值 = 保证金 × 杠杆，张数向下取整到 lotSz。
    不到 minSz，或者这笔止损亏损超过已实现权益的风险上限，就跳过。
    """
    spec = spec or {}
    ct = float(spec.get("ctVal") or 0)
    lot = float(spec.get("lotSz") or 0)
    mn = float(spec.get("minSz") or 0)
    if ct <= 0 or lot <= 0 or mn <= 0:
        return 0.0, 0.0, "没有合约面值或最小张数"
    if entry <= 0 or sl is None or realized_equity <= 0:
        return 0.0, 0.0, "价格或本金无效"
    stop = abs(entry - sl)
    if stop <= 0:
        return 0.0, 0.0, "止损距离为 0"
    lev = min(MAX_LEVERAGE, max(1, int(leverage or 1)))
    margin = order_margin(realized_equity)
    if margin <= 0:
        return 0.0, 0.0, "已实现权益不够支付保证金"
    target = margin * lev
    steps = math.floor((target / entry) / ct / lot + 1e-9)
    cts = steps * lot
    if cts + 1e-9 < mn:
        return 0.0, 0.0, f"保证金 {margin:.4f}U × {lev}x 取整后 {cts:g} 张，不到最小 {mn:g} 张"
    coin = cts * ct
    notional = coin * entry
    actual_margin = notional / lev
    loss = coin * stop
    cap = realized_equity * float(risk_cap)
    if loss > cap + 1e-9:
        return 0.0, 0.0, f"止损亏损 {loss:.4f}U 超过已实现权益的 {float(risk_cap):.0%}（{cap:.4f}U）"
    return coin, actual_margin, ""
