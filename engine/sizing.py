"""把币数量换成 OKX 张数。只读公共 instruments，不下单。"""

from __future__ import annotations

import math

MAX_LEVERAGE = 10
# 最小一张的止损亏损超过本金的这个比例就跳过。
MIN_LOT_RISK = 0.02


def size_coin(entry: float, sl: float, equity: float, risk_pct: float, leverage: int, spec: dict | None) -> tuple[float, str]:
    """返回 (币数量, 原因)。原因非空表示跳过。

    先按 risk_pct 算数量，再向下取整到 lotSz。取整后不到 minSz 就跳过。
    最小一张的止损亏损超过本金 2%，或者按不超过 10 倍杠杆放不下保证金，也跳过。
    """
    spec = spec or {}
    ct = float(spec.get("ctVal") or 0)
    lot = float(spec.get("lotSz") or 0)
    mn = float(spec.get("minSz") or 0)
    if ct <= 0 or lot <= 0 or mn <= 0:
        return 0.0, "没有合约面值或最小张数"
    if entry <= 0 or sl is None or equity <= 0:
        return 0.0, "价格或本金无效"
    stop = abs(entry - sl)
    if stop <= 0:
        return 0.0, "止损距离为 0"
    lev = min(MAX_LEVERAGE, max(1, int(leverage or 1)))
    min_coin = mn * ct
    min_loss = min_coin * stop
    cap = equity * MIN_LOT_RISK
    if min_loss > cap + 1e-12:
        return 0.0, f"最小一张止损 {min_loss:.4f}U 超过本金的 2%（{cap:.4f}U）"
    min_margin = min_coin * entry / lev
    if min_margin > equity + 1e-9:
        return 0.0, f"最小一张保证金 {min_margin:.4f}U 超过本金 {equity:.4f}U（{lev}x）"
    risk_cash = equity * float(risk_pct)
    raw_coin = min(risk_cash / stop, equity * lev / entry)
    steps = math.floor((raw_coin / ct) / lot + 1e-9)
    cts = steps * lot
    if cts + 1e-9 < mn:
        return 0.0, f"按风险 {float(risk_pct) * 100:.2f}% 取整后 {cts:g} 张，不到最小 {mn:g} 张"
    coin = cts * ct
    # 保证金帽可能把张数再削掉一截，削完仍要满足最小张数。
    margin_coin = equity * lev / entry
    if coin > margin_coin + 1e-12:
        steps = math.floor((margin_coin / ct) / lot + 1e-9)
        cts = steps * lot
        if cts + 1e-9 < mn:
            return 0.0, f"保证金只够 {cts:g} 张，不到最小 {mn:g} 张"
        coin = cts * ct
    return coin, ""
