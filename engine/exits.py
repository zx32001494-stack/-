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
    CH01_TIME_STOP_MS,
    CH03_TIME_STOP_MS,
    CH03_T1_R,
    CH03_TRAIL_ATR,
    ROUND_TRIP,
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


def _stagnant_exit(pos: dict, bar: dict, now: int) -> list[dict] | None:
    """持仓满 10 小时、顺向波动从未覆盖 3 倍往返成本，按收盘价离场。

    纸面盯市用最新价，这里同样用本根收盘，不因为影线提前判定横盘。
    """
    if now - int(pos.get("openedAt") or 0) < 10 * 3600 * 1000:
        return None
    side = pos["side"]
    fav_move = price_move(side, pos["entry"], _fav(side, bar))
    peak = max(float(pos.get("peakMove") or 0.0), fav_move)
    if peak >= 3 * ROUND_TRIP:
        return None
    ev = close_all(pos, bar["c"], "横盘未覆盖成本", "TIME_STOP", now)
    return [ev] if ev else []


def _stop_or_time(pos: dict, bar: dict, now: int, time_ms: int, time_reason: str, reasons: dict) -> list[dict] | None:
    side = pos["side"]
    if hit_sl(side, _adv(side, bar), pos["sl"]):
        kind = pos.get("slKind") or "hard"
        reason = reasons.get(kind, reasons.get("hard", "触及止损"))
        ev = close_all(pos, pos["sl"], reason, reason if pos["channel"] != "ch03" else ("TRAIL_STOP" if kind in ("t1", "trail", "be") else "STOP_LOSS"), now)
        if pos["channel"] == "ch03" and ev:
            ev["reason"] = reason
        return [ev] if ev else []
    if time_ms and now - pos["openedAt"] >= time_ms:
        ev = close_all(pos, bar["c"], time_reason, "TIME_STOP", now)
        return [ev] if ev else []
    return None


def _partial_and_runner(pos: dict, bar: dict, now: int, atr: float, trail_mult: float, partial_reason: str) -> list[dict]:
    """TP1 先落袋一半，止损抬到开仓价，剩下的用 ATR 追踪，TP2 收掉。"""
    events = []
    side = pos["side"]
    fav = _fav(side, bar)
    if pos.get("tp1") and not pos["tp1Done"] and reached(side, fav, pos["tp1"]):
        ev = realize(pos, pos["qty"] * float(pos.get("partialFrac") or 0.65), pos["tp1"], partial_reason, "TP1_PARTIAL", now)
        if ev:
            events.append(ev)
        pos["tp1Done"] = True
        set_sl(pos, pos["entry"], "be")
        pos["beDone"] = True
    if pos["qty"] <= 0:
        return events
    if pos.get("tp2") and pos["tp1Done"] and reached(side, fav, pos["tp2"]):
        ev = close_all(pos, pos["tp2"], "止盈落袋" if pos["channel"] == "ch01" else ("触及TP2全止盈" if pos["channel"] == "ch02" else "ATR 移动止盈"), "TP2", now)
        if ev:
            events.append(ev)
        return events
    _update_peak(pos, fav)
    if pos["tp1Done"] and atr and atr > 0:
        trail = pos["peakPx"] - trail_mult * atr if side == "long" else pos["peakPx"] + trail_mult * atr
        set_sl(pos, trail, "trail")
        pos["trailOn"] = True
    return events


def ch03_on_bar(pos: dict, bar: dict, now: int, atr: float) -> list[dict]:
    if pos.get("closed") or pos["qty"] <= 0:
        return []
    stopped = _stop_or_time(
        pos,
        bar,
        now,
        CH03_TIME_STOP_MS,
        "超时离场",
        {"hard": "触及止损", "t1": "ATR 移动止盈", "trail": "ATR 移动止盈", "be": "ATR 移动止盈"},
    )
    if stopped is not None:
        return stopped
    stagnant = _stagnant_exit(pos, bar, now)
    if stagnant is not None:
        return stagnant
    events = _partial_and_runner(pos, bar, now, atr, CH03_TRAIL_ATR, "阶梯锁盈止盈")
    if pos.get("qty", 0) <= 0:
        return events
    side = pos["side"]
    risk = _risk(pos)
    if pos["tp1Done"]:
        lock = pos["entry"] + (CH03_T1_R * risk if side == "long" else -CH03_T1_R * risk)
        set_sl(pos, lock, "t1")
        pos["t1Lock"] = True
    return events


def _ch02_partial(pos: dict, bar: dict, now: int) -> list[dict]:
    """改限价追踪之前的出场：TP1 减仓，剩下的用 15m ATR 跟着。对照回放仍用 6 小时。"""
    stopped = _stop_or_time(
        pos,
        bar,
        now,
        6 * 3600 * 1000,
        "满6h时间止损离场",
        {"hard": "触及止损", "be": "保本/移动止盈", "trail": "阶梯锁盈止盈", "lock": "阶梯锁盈止盈"},
    )
    if stopped is not None:
        return stopped
    return _partial_and_runner(pos, bar, now, pos.get("atr") or 0.0, 1.4, "阶梯锁盈止盈")


def _ch02_htf(pos: dict, bar: dict, now: int) -> list[dict]:
    """1 小时突破的出场：先止损，趋势没了就走，浮盈之后用 ATR 追踪。"""
    import engine.config as cfg

    side = pos["side"]
    just_opened = int(pos.get("openedAt") or 0) == int(now)
    if hit_sl(side, _adv(side, bar), pos["sl"]):
        kind = pos.get("slKind") or "hard"
        reason = "ATR追踪止盈" if kind == "trail" else "触及止损"
        ev = close_all(pos, pos["sl"], reason, "TRAIL_STOP" if kind == "trail" else "STOP_LOSS", now)
        return [ev] if ev else []
    if just_opened:
        return []
    hold = int(cfg.CH02_HTF_HOLD_MS or 0)
    if hold and now - int(pos.get("openedAt") or 0) >= hold:
        hours = max(1, hold // (3600 * 1000))
        ev = close_all(pos, bar["c"], f"满{hours}h时间止损离场", "TIME_STOP", now)
        return [ev] if ev else []
    trend = bar.get("trend4h")
    if trend is not None:
        want = 1 if side == "long" else -1
        # 横盘只是不再开新仓。已经持有的单要等 4 小时方向反过来才平。
        if int(trend) == -want:
            ev = close_all(pos, bar["c"], "4H趋势结束", "TREND_FLIP", now)
            return [ev] if ev else []
    atr = float(bar.get("atr1h") or 0.0)
    mult = float(cfg.CH02_HTF_TRAIL or pos.get("atrMult") or cfg.CH02_HTF_ATR)
    if atr > 0 and mult > 0:
        _update_peak(pos, _fav(side, bar))
        risk = abs(float(pos["entry"]) - float(pos.get("sl0") or pos["sl"]))
        peak = float(pos.get("peakPx") or pos["entry"])
        if risk > 0 and abs(peak - float(pos["entry"])) + 1e-12 >= risk:
            trail = peak - mult * atr if side == "long" else peak + mult * atr
            set_sl(pos, trail, "trail")
            pos["trailOn"] = True
    return []


def _ch02_slow(pos: dict, bar: dict, now: int) -> list[dict]:
    """慢趋势出场：止损优先，日线方向没了就走，浮盈之后用 ATR 追踪。"""
    import engine.config as cfg

    side = pos["side"]
    just_opened = int(pos.get("openedAt") or 0) == int(now)
    if hit_sl(side, _adv(side, bar), pos["sl"]):
        kind = pos.get("slKind") or "hard"
        reason = "ATR追踪止盈" if kind == "trail" else "触及止损"
        ev = close_all(pos, pos["sl"], reason, "TRAIL_STOP" if kind == "trail" else "STOP_LOSS", now)
        return [ev] if ev else []
    if just_opened:
        return []
    hold = int(cfg.CH02_SLOW_HOLD_MS or 0)
    if hold and now - int(pos.get("openedAt") or 0) >= hold:
        days = max(1, hold // (24 * 3600 * 1000))
        ev = close_all(pos, bar["c"], f"满{days}天时间止损离场", "TIME_STOP", now)
        return [ev] if ev else []
    trend = bar.get("trendDaily")
    if trend is not None:
        want = 1 if side == "long" else -1
        if int(trend) != want:
            ev = close_all(pos, bar["c"], "日线趋势结束", "TREND_FLIP", now)
            return [ev] if ev else []
    atr = float(bar.get("atrSlow") or 0.0)
    mult = float(cfg.CH02_SLOW_TRAIL or pos.get("atrMult") or cfg.CH02_SLOW_ATR)
    if atr > 0 and mult > 0:
        _update_peak(pos, _fav(side, bar))
        # 加仓后入场价变成均价。1R 仍按原始入场和原始止损量，避免加仓把追踪门槛抬高。
        base = float(pos.get("entry0") or pos["entry"])
        risk = abs(base - float(pos.get("sl0") or pos["sl"]))
        peak = float(pos.get("peakPx") or base)
        if risk > 0 and abs(peak - base) + 1e-12 >= risk:
            trail = peak - mult * atr if side == "long" else peak + mult * atr
            set_sl(pos, trail, "trail")
            pos["trailOn"] = True
    return []


def ch02_on_bar(pos: dict, bar: dict, now: int) -> list[dict]:
    if pos.get("closed") or pos["qty"] <= 0:
        return []
    if pos.get("exitMode") == "partial":
        return _ch02_partial(pos, bar, now)
    if pos.get("exitMode") == "htf":
        return _ch02_htf(pos, bar, now)
    if pos.get("exitMode") == "slow":
        return _ch02_slow(pos, bar, now)
    import engine.config as cfg

    side = pos["side"]
    just_opened = int(pos.get("openedAt") or 0) == int(now)
    if hit_sl(side, _adv(side, bar), pos["sl"]):
        kind = pos.get("slKind") or "hard"
        reason = "1H追踪止盈" if kind == "trail" else "触及止损"
        ev = close_all(pos, pos["sl"], reason, "TRAIL_STOP" if kind == "trail" else "STOP_LOSS", now)
        return [ev] if ev else []
    if just_opened:
        return []
    if cfg.CH02_TIME_STOP_MS and now - int(pos.get("openedAt") or 0) >= cfg.CH02_TIME_STOP_MS:
        hours = max(1, int(cfg.CH02_TIME_STOP_MS // (3600 * 1000)))
        ev = close_all(pos, bar["c"], f"满{hours}h时间止损离场", "TIME_STOP", now)
        return [ev] if ev else []
    trend = bar.get("trend1h")
    if cfg.CH02_TREND_EXIT and trend in (1, -1):
        against = (side == "long" and int(trend) < 0) or (side == "short" and int(trend) > 0)
        if against:
            ev = close_all(pos, bar["c"], "1H趋势翻转离场", "TREND_FLIP", now)
            return [ev] if ev else []
    atr1h = float(bar.get("atr1h") or 0.0)
    if atr1h > 0:
        _update_peak(pos, _fav(side, bar))
        risk = abs(float(pos["entry"]) - float(pos.get("sl0") or pos["sl"]))
        if risk > 0 and abs(float(pos.get("peakPx") or pos["entry"]) - float(pos["entry"])) + 1e-12 >= cfg.CH02_ARM_R * risk:
            peak = float(pos["peakPx"])
            trail = peak - cfg.CH02_TRAIL_ATR * atr1h if side == "long" else peak + cfg.CH02_TRAIL_ATR * atr1h
            set_sl(pos, trail, "trail")
            pos["trailOn"] = True
    return []


def ch01_on_bar(pos: dict, bar: dict, now: int, atr: float) -> list[dict]:
    if pos.get("closed") or pos["qty"] <= 0:
        return []
    stopped = _stop_or_time(
        pos,
        bar,
        now,
        CH01_TIME_STOP_MS,
        "超时离场",
        {
            "hard": "触及止损",
            "trail": "追踪止盈收官",
            "be": "回本/平保离场",
            "early": "提前锁定波段",
            "scale": "加仓后回本离场",
        },
    )
    if stopped is not None:
        return stopped
    events = _partial_and_runner(pos, bar, now, atr, 1.6, "提前锁定波段")
    if pos.get("qty", 0) > 0 and pos.get("layers", 1) >= 2 and not pos["tp1Done"]:
        _update_peak(pos, _fav(pos["side"], bar))
        risk = _risk(pos)
        peak_r = abs(pos["peakPx"] - pos["entry"]) / risk if risk else 0
        if peak_r >= 0.7:
            set_sl(pos, pos["entry"], "scale")
    return events


def ch01_v3_on_bar(pos: dict, bar: dict, now: int) -> list[dict]:
    """流动性 v3：和走步回测共用 liq3.exit_step。比例按初始数量换算。"""
    from . import liq3

    st = pos["v3"]
    p = liq3.params()
    fills = liq3.exit_step(st, bar["h"], bar["l"], bar["c"], bar["ts"], pos.get("v3Atr1h") or 0.0, int(pos.get("v3Trend") or 0), p)
    events = []
    codes = {"触及止损": "STOP_LOSS", "回本/平保离场": "BREAKEVEN", "追踪止盈收官": "TRAIL_STOP", "提前锁定波段": "TP1_PARTIAL", "超时离场": "TIME_STOP", "趋势翻转离场": "TREND_FLIP"}
    for k, (_ts, q, px, reason) in enumerate(fills):
        if k == len(fills) - 1 and st["left"] <= 1e-9:
            ev = close_all(pos, px, reason, codes.get(reason, "EXIT"), now)
        else:
            ev = realize(pos, pos["qtyInit"] * q, px, reason, codes.get(reason, "EXIT"), now)
        if ev:
            events.append(ev)
    pos["sl"] = st["sl"]
    pos["slKind"] = st["kind"]
    pos["tp1Done"] = st["tp1Done"]
    pos["beDone"] = st["tp1Done"]
    pos["trailOn"] = st["kind"] == "trail"
    return events


def on_bar(pos: dict, bar: dict, now: int, atr: float = 0.0) -> list[dict]:
    ch = pos["channel"]
    if ch == "ch00":
        ch = pos.get("source") or "ch02"
    if pos.get("v3"):
        return ch01_v3_on_bar(pos, bar, now)
    if ch == "ch04":
        return ch04_on_bar(pos, bar, now)
    if ch == "ch03":
        return ch03_on_bar(pos, bar, now, atr)
    if ch == "ch02":
        pos["atr"] = atr
        return ch02_on_bar(pos, bar, now)
    return ch01_on_bar(pos, bar, now, atr)
