"""四通道出场。同一根 K 先用旧止损判断，再更新锁盈，新止损下一根才生效。"""

from __future__ import annotations

from .accounting import (
    close_all,
    hit_sl,
    price_from_move,
    price_move,
    reached,
    realize,
    set_sl,
)
from .config import (
    CH02_TIME_STOP_MS,
    CH03_T1_R,
    CH03_TRAIL_ATR,
    CH04_BE_LOCK,
    CH04_BE_MOVE,
    CH04_TP1_FRAC,
    CH04_TP1_LOCK,
    CH04_TP1_MOVE,
    CH04_TP2_FRAC,
    CH04_TP2_MOVE,
    CH04_TRAIL_ROE,
)


def _fav(side: str, bar: dict) -> float:
    return bar["h"] if side == "long" else bar["l"]


def _adv(side: str, bar: dict) -> float:
    return bar["l"] if side == "long" else bar["h"]


def _risk(pos: dict) -> float:
    return abs(pos["entry"] - pos["sl0"]) or pos["entry"] * 0.01


def _update_peak(pos: dict, fav: float) -> None:
    move = price_move(pos["side"], pos["entry"], fav)
    if move > pos.get("peakMove", 0):
        pos["peakMove"] = move
        pos["peakPx"] = fav
        pos["peakRoe"] = move * pos["leverage"]
        risk = _risk(pos)
        pos["peakR"] = abs(fav - pos["entry"]) / risk if risk else 0


def ch04_lock_ratio(peak_roe: float) -> float:
    """峰值 ROE 6% 锁 65%，再高 6 个点升到 75%，单向。"""
    t = min(1.0, max(0.0, (peak_roe - CH04_TRAIL_ROE) / 0.06))
    return 0.65 + 0.10 * t


def _stop_code_ch04(pos: dict) -> tuple[str, str]:
    kind = pos.get("slKind")
    if kind == "trail":
        return "TRAILING_PROFIT_LOCK", "TRAILING_PROFIT_LOCK"
    if kind in ("be", "tp1lock", "tp2lock"):
        return "BREAKEVEN_PROFIT_SHIELD", "BREAKEVEN_PROFIT_SHIELD"
    return "STOP_LOSS", "STOP_LOSS"


def ch04_on_bar(pos: dict, bar: dict, now: int) -> list[dict]:
    if pos.get("closed") or pos["qty"] <= 0:
        return []
    events = []
    side = pos["side"]
    if hit_sl(side, _adv(side, bar), pos["sl"]):
        reason, code = _stop_code_ch04(pos)
        ev = close_all(pos, pos["sl"], reason, code, now)
        return [ev] if ev else []
    fav = _fav(side, bar)
    tp1 = price_from_move(side, pos["entry"], CH04_TP1_MOVE)
    tp2 = price_from_move(side, pos["entry"], CH04_TP2_MOVE)
    if not pos["tp1Done"] and reached(side, fav, tp1):
        ev = realize(pos, pos["qtyInit"] * CH04_TP1_FRAC, tp1, "TP1_PARTIAL", "TP1_PARTIAL", now)
        if ev:
            events.append(ev)
        pos["tp1Done"] = True
        set_sl(pos, price_from_move(side, pos["entry"], CH04_TP1_LOCK), "tp1lock")
    if pos["qty"] > 0 and pos["tp1Done"] and not pos["tp2Done"] and reached(side, fav, tp2):
        ev = realize(pos, pos["qtyInit"] * CH04_TP2_FRAC, tp2, "TP2_PARTIAL", "TP2_PARTIAL", now)
        if ev:
            events.append(ev)
        pos["tp2Done"] = True
        set_sl(pos, tp1, "tp2lock")
    if pos["qty"] <= 0:
        return events
    move = price_move(side, pos["entry"], fav)
    if move >= CH04_BE_MOVE and not pos.get("beDone"):
        set_sl(pos, price_from_move(side, pos["entry"], CH04_BE_LOCK), "be")
        pos["beDone"] = True
    _update_peak(pos, fav)
    if pos["peakRoe"] >= CH04_TRAIL_ROE:
        ratio = ch04_lock_ratio(pos["peakRoe"])
        lock_move = pos["peakMove"] * ratio
        set_sl(pos, price_from_move(side, pos["entry"], lock_move), "trail")
        pos["trailOn"] = True
    return events


def ch03_on_bar(pos: dict, bar: dict, now: int, atr: float) -> list[dict]:
    if pos.get("closed") or pos["qty"] <= 0:
        return []
    side = pos["side"]
    if hit_sl(side, _adv(side, bar), pos["sl"]):
        if pos.get("slKind") in ("t1", "trail"):
            ev = close_all(pos, pos["sl"], "ATR 移动止盈", "TRAIL_STOP", now)
        else:
            ev = close_all(pos, pos["sl"], "触及止损", "STOP_LOSS", now)
        return [ev] if ev else []
    fav = _fav(side, bar)
    _update_peak(pos, fav)
    risk = _risk(pos)
    peak_r = abs(pos["peakPx"] - pos["entry"]) / risk if risk else 0
    if peak_r >= 1.0:
        lock = pos["entry"] + (CH03_T1_R * risk if side == "long" else -CH03_T1_R * risk)
        set_sl(pos, lock, "t1")
        pos["t1Lock"] = True
        pos["tp1Done"] = True
    if atr and atr > 0:
        trail = pos["peakPx"] - CH03_TRAIL_ATR * atr if side == "long" else pos["peakPx"] + CH03_TRAIL_ATR * atr
        set_sl(pos, trail, "trail")
        pos["trailOn"] = True
    return []


def ch02_on_bar(pos: dict, bar: dict, now: int) -> list[dict]:
    if pos.get("closed") or pos["qty"] <= 0:
        return []
    side = pos["side"]
    events = []
    if hit_sl(side, _adv(side, bar), pos["sl"]):
        kind = pos.get("slKind")
        if kind == "lock":
            reason = "阶梯锁盈止盈"
        elif kind == "be":
            reason = "保本/移动止盈"
        else:
            reason = "触及止损"
        ev = close_all(pos, pos["sl"], reason, reason, now)
        return [ev] if ev else []
    if now - pos["openedAt"] >= CH02_TIME_STOP_MS:
        ev = close_all(pos, bar["c"], "满12h时间止损离场", "TIME_STOP", now)
        return [ev] if ev else []
    fav = _fav(side, bar)
    if pos.get("tp1") and not pos["tp1Done"] and reached(side, fav, pos["tp1"]):
        ev = realize(pos, pos["qty"] * 0.40, pos["tp1"], "阶梯锁盈止盈", "LADDER", now)
        if ev:
            events.append(ev)
        pos["tp1Done"] = True
        set_sl(pos, pos["entry"], "be")
        pos["beDone"] = True
    if pos["qty"] <= 0:
        return events
    risk = _risk(pos)
    if pos["tp1Done"]:
        r_fav = abs(fav - pos["entry"]) / risk if risk else 0
        if r_fav >= 2.2:
            lock = pos["entry"] + (0.8 * risk if side == "long" else -0.8 * risk)
            set_sl(pos, lock, "lock")
    if pos.get("tp2") and reached(side, fav, pos["tp2"]):
        ev = close_all(pos, pos["tp2"], "触及TP2全止盈", "TP2", now)
        if ev:
            events.append(ev)
    else:
        _update_peak(pos, fav)
    return events


def ch01_on_bar(pos: dict, bar: dict, now: int, atr: float) -> list[dict]:
    if pos.get("closed") or pos["qty"] <= 0:
        return []
    side = pos["side"]
    if hit_sl(side, _adv(side, bar), pos["sl"]):
        kind = pos.get("slKind")
        reason = {
            "trail": "追踪止盈收官",
            "early": "提前锁定波段",
            "be": "回本/平保离场",
            "scale": "加仓后回本离场",
        }.get(kind, "触及止损")
        ev = close_all(pos, pos["sl"], reason, reason, now)
        return [ev] if ev else []
    fav = _fav(side, bar)
    if pos.get("tp2") and reached(side, fav, pos["tp2"]):
        ev = close_all(pos, pos["tp2"], "止盈落袋", "TP", now)
        return [ev] if ev else []
    _update_peak(pos, fav)
    risk = _risk(pos)
    peak_r = abs(pos["peakPx"] - pos["entry"]) / risk if risk else 0
    if peak_r >= 1.5 and atr and atr > 0:
        trail = pos["peakPx"] - 2 * atr if side == "long" else pos["peakPx"] + 2 * atr
        set_sl(pos, trail, "trail")
    elif peak_r >= 1.2:
        lock = pos["entry"] + (0.45 * risk if side == "long" else -0.45 * risk)
        set_sl(pos, lock, "early")
    if pos.get("layers", 1) >= 2 and peak_r >= 0.7:
        set_sl(pos, pos["entry"], "scale")
    return []


def on_bar(pos: dict, bar: dict, now: int, atr: float = 0.0) -> list[dict]:
    ch = pos["channel"]
    if ch == "ch04":
        return ch04_on_bar(pos, bar, now)
    if ch == "ch03":
        return ch03_on_bar(pos, bar, now, atr)
    if ch == "ch02":
        return ch02_on_bar(pos, bar, now)
    return ch01_on_bar(pos, bar, now, atr)
