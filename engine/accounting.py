"""手续费、滑点、盈亏、R 倍数、资金费。价格用信号价，成本单独记入 fees。"""

from __future__ import annotations

from .config import COST_RATE

def side_cost(notional: float, rate: float | None = None) -> float:
    return abs(notional) * (COST_RATE if rate is None else rate)


def gross_pnl(side: str, entry: float, exit_px: float, qty: float) -> float:
    if qty <= 0 or entry <= 0:
        return 0.0
    if side == "long":
        return (exit_px - entry) * qty
    return (entry - exit_px) * qty


def net_pnl(gross: float, fees: float, funding: float) -> float:
    return gross - fees + funding


def r_multiple(net: float, entry: float, sl: float, qty: float) -> float:
    risk = abs(entry - sl) * qty
    if risk <= 1e-12:
        return 0.0
    return net / risk


def funding_cash(side: str, notional: float, rate: float) -> float:
    """正费率多头付给空头。"""
    if side == "long":
        return -rate * abs(notional)
    return rate * abs(notional)


def price_move(side: str, entry: float, price: float) -> float:
    if entry <= 0:
        return 0.0
    if side == "long":
        return (price - entry) / entry
    return (entry - price) / entry


def price_from_move(side: str, entry: float, move: float) -> float:
    if side == "long":
        return entry * (1.0 + move)
    return entry * (1.0 - move)


def tp_covers_cost(side: str, entry: float, tp: float, qty: float) -> bool:
    """到达 TP1 的毛利必须覆盖往返吃单+滑点，并且仍有正的净利。"""
    if entry <= 0 or qty <= 0 or tp <= 0:
        return False
    if side == "long" and tp <= entry:
        return False
    if side == "short" and tp >= entry:
        return False
    gross = gross_pnl(side, entry, tp, qty)
    fees = side_cost(entry * qty) + side_cost(tp * qty)
    return gross - fees > 0


def cap_stop(side: str, entry: float, sl: float, max_dist: float) -> float:
    """初始止损距离不得超过 max_dist（价格百分比）。"""
    dist = abs(sl - entry) / entry if entry else 0
    if dist <= max_dist:
        return sl
    if side == "long":
        return entry * (1 - max_dist)
    return entry * (1 + max_dist)


def tighten_sl(side: str, current: float, new: float) -> float:
    if side == "long":
        return max(current, new)
    return min(current, new)


def hit_sl(side: str, adverse: float, sl: float) -> bool:
    if side == "long":
        return adverse <= sl
    return adverse >= sl


def reached(side: str, favorable: float, target: float) -> bool:
    if side == "long":
        return favorable >= target
    return favorable <= target


def make_position(
    *,
    channel: str,
    pid: str,
    inst_id: str,
    side: str,
    entry: float,
    qty: float,
    sl: float,
    tp1: float,
    tp2: float,
    leverage: int,
    opened_at: int,
    model: str = "",
    score: float = 0,
    note: str = "",
    setup: str = "",
    tier: str = "",
    radar: bool = False,
    components: dict | None = None,
    margin: float | None = None,
    entry_rate: float | None = None,
) -> dict:
    notional = entry * qty
    if margin is None:
        margin = notional / leverage if leverage else notional
    fee = side_cost(notional, entry_rate)
    return {
        "id": pid,
        "channel": channel,
        "instId": inst_id,
        "symbol": inst_id.split("-")[0],
        "side": side,
        "entry": entry,
        "qty": qty,
        "qtyInit": qty,
        "sl": sl,
        "sl0": sl,
        "slKind": "hard",
        "tp1": tp1,
        "tp2": tp2,
        "leverage": leverage,
        "margin": margin,
        "marginInit": margin,
        "openedAt": opened_at,
        "model": model,
        "score": score,
        "note": note,
        "setup": setup,
        "tier": tier,
        "radar": radar,
        "components": components or {},
        "entryFeeLeft": fee,
        "funding": 0.0,
        "feesPaid": fee,
        "tp1Done": False,
        "tp2Done": False,
        "beDone": False,
        "trailOn": False,
        "t1Lock": False,
        "peakPx": entry,
        "peakMove": 0.0,
        "peakRoe": 0.0,
        "peakR": 0.0,
        "layers": 1,
        "closed": False,
        "lastFundingSlot": 0,
        "group": pid,
    }


def open_fee(pos: dict) -> float:
    return side_cost(pos["entry"] * pos["qtyInit"]) if pos.get("qtyInit") else pos.get("feesPaid", 0)


def mark_upl(pos: dict, price: float) -> float:
    """盯市净浮盈：毛利 - 预估平仓成本 + 已累计资金费。开仓费已从现金扣除。"""
    if pos.get("closed") or pos["qty"] <= 0 or price <= 0:
        return 0.0
    gross = gross_pnl(pos["side"], pos["entry"], price, pos["qty"])
    exit_fee = side_cost(price * pos["qty"], pos.get("exitRate"))
    return gross - exit_fee + pos.get("funding", 0.0)


def roe_price(pos: dict, price: float) -> float:
    return price_move(pos["side"], pos["entry"], price) * pos["leverage"]


def realize(pos: dict, qty: float, price: float, reason: str, reason_code: str, now: int) -> dict | None:
    if qty <= 0 or pos["qty"] <= 0:
        return None
    qty = min(qty, pos["qty"])
    gross = gross_pnl(pos["side"], pos["entry"], price, qty)
    portion = qty / pos["qty"]
    entry_fee = pos["entryFeeLeft"] * portion
    exit_fee = side_cost(price * qty, pos.get("exitRate"))
    fund = pos["funding"] * portion
    fees = entry_fee + exit_fee
    net = net_pnl(gross, fees, fund)
    risk_px = abs(pos["entry"] - pos["sl0"])
    r = r_multiple(net, pos["entry"], pos["sl0"], qty)
    pos["qty"] -= qty
    pos["entryFeeLeft"] -= entry_fee
    pos["funding"] -= fund
    pos["feesPaid"] = pos.get("feesPaid", 0) + exit_fee
    if pos["qtyInit"]:
        pos["margin"] = pos["marginInit"] * max(pos["qty"], 0) / pos["qtyInit"]
    if pos["qty"] <= 1e-10:
        pos["qty"] = 0.0
        pos["closed"] = True
        pos["margin"] = 0.0
    hold = max(0, now - pos["openedAt"])
    return {
        "op": "close",
        "channel": pos["channel"],
        "id": pos["id"],
        "group": pos["group"],
        "instId": pos["instId"],
        "symbol": pos["symbol"],
        "side": pos["side"],
        "entry": pos["entry"],
        "exit": price,
        "qty": qty,
        "margin": pos["marginInit"] * (qty / pos["qtyInit"]) if pos["qtyInit"] else 0,
        "leverage": pos["leverage"],
        "notional": pos["entry"] * qty,
        "openedAt": pos["openedAt"],
        "closedAt": now,
        "holdMs": hold,
        "grossPnl": gross,
        "fees": fees,
        "funding": fund,
        "netPnl": net,
        "R": r,
        "reason": reason,
        "reasonCode": reason_code,
        "model": pos.get("model") or "",
        "score": pos.get("score") or 0,
        "setup": pos.get("setup") or "",
        "tier": pos.get("tier") or "",
        "radar": bool(pos.get("radar")),
        "note": pos.get("note") or "",
        "tp1Hit": bool(pos.get("tp1Done") or pos.get("t1Lock")),
        "partial": pos["qty"] > 0,
        "cashDelta": gross - exit_fee + fund,
        "riskPx": risk_px,
        "source": pos.get("source") or "",
        "sourceName": pos.get("sourceName") or "",
    }


def close_all(pos: dict, price: float, reason: str, reason_code: str, now: int) -> dict | None:
    ev = realize(pos, pos["qty"], price, reason, reason_code, now)
    if ev:
        ev["partial"] = False
    return ev


def set_sl(pos: dict, new: float, kind: str) -> None:
    tightened = tighten_sl(pos["side"], pos["sl"], new)
    if abs(tightened - pos["sl"]) > abs(pos["entry"]) * 1e-12:
        pos["sl"] = tightened
        pos["slKind"] = kind
    elif kind == "trail" and abs(tightened - new) <= abs(pos["entry"]) * 1e-8:
        pos["slKind"] = kind


def apply_funding(pos: dict, rate: float, mark: float) -> float:
    notional = (mark or pos["entry"]) * pos["qty"]
    amt = funding_cash(pos["side"], notional, rate)
    pos["funding"] += amt
    return amt


def scale_in(pos: dict, price: float, add_qty: float) -> float:
    """第二层加仓。返回新收取的开仓费。不允许把止损放宽。"""
    if add_qty <= 0 or price <= 0:
        return 0.0
    fee = side_cost(price * add_qty)
    new_qty = pos["qty"] + add_qty
    pos["entry"] = (pos["entry"] * pos["qty"] + price * add_qty) / new_qty
    pos["qty"] = new_qty
    pos["qtyInit"] = pos["qtyInit"] + add_qty
    pos["entryFeeLeft"] += fee
    pos["feesPaid"] = pos.get("feesPaid", 0) + fee
    add_margin = (price * add_qty) / pos["leverage"] if pos["leverage"] else price * add_qty
    pos["marginInit"] = pos["marginInit"] + add_margin
    pos["margin"] = pos["marginInit"] * (pos["qty"] / pos["qtyInit"])
    pos["layers"] = pos.get("layers", 1) + 1
    return fee
