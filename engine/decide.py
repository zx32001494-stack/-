"""开仓决策。只吃已经算好的特征，实盘和走步回测走同一套。"""

from __future__ import annotations

from .config import COST_RATE
from .filters import (
    CH01_TP1_R,
    CH01_TP2_R,
    CH02_ER_MIN,
    CH02_RVOL_MIN,
    CH02_TP1_R,
    CH02_TP2_R,
    CH03_DONCHIAN,
    CH03_ER_MIN,
    CH03_TP1_R,
    CH03_TP2_R,
    ER_MIN,
    MAX_STOP_PCT,
    MIN_STOP_PCT,
    RVOL_MIN,
    geometry_ok,
    regime_ok,
    stop_pct,
)
from .indicators import (
    atr,
    closes_of,
    efficiency_ratio,
    ema_series,
    rsi,
    zscore,
)


def _levels(side: str, entry: float, risk: float, tp1_r: float, tp2_r: float) -> tuple[float, float]:
    if side == "long":
        return entry + tp1_r * risk, entry + tp2_r * risk
    return entry - tp1_r * risk, entry - tp2_r * risk


def decide_liquidity(f: dict, er_min: float = ER_MIN, rvol_min: float = RVOL_MIN, tp1_r: float = CH01_TP1_R, tp2_r: float = CH01_TP2_R) -> dict | None:
    if not f or f.get("atr") is None:
        return None
    c, o, h, l = f["c"], f["o"], f["h"], f["l"]
    pl, ph = f.get("prior_low"), f.get("prior_high")
    if pl is None or ph is None:
        return None
    side = None
    sweep = None
    if l < pl and c > pl and c >= o:
        side, sweep = "long", l
    elif h > ph and c < ph and c <= o:
        side, sweep = "short", h
    if not side or not regime_ok(side, f.get("align"), f.get("er"), f.get("rvol"), er_min, rvol_min):
        return None
    a = f["atr"]
    if side == "long":
        sl = min(sweep, pl) - 0.35 * a
        risk = c - sl
    else:
        sl = max(sweep, ph) + 0.35 * a
        risk = sl - c
    if risk <= 0:
        return None
    tp1, tp2 = _levels(side, c, risk, tp1_r, tp2_r)
    if not geometry_ok(side, c, sl, tp1):
        return None
    return {
        "side": side,
        "entry": c,
        "sl": sl,
        "tp1": tp1,
        "tp2": tp2,
        "order": "market",
        "model": "SWEEP",
        "grade": "A",
        "score": 70 + min(20, (f.get("er") or 0) * 30),
        "setup": "顺势流动性扫单",
        "note": f"顺{'多' if side=='long' else '空'}扫单 · ER {f.get('er') or 0:.2f}",
        "components": {"ch01.sweep": 1, "ch01.trend": 1},
        "checks": [
            {"name": "高周期趋势", "ok": True, "detail": "4H/1H 同向"},
            {"name": "效率比", "ok": True, "detail": f"ER {f.get('er'):.2f}"},
            {"name": "成本倍数", "ok": True, "detail": "TP1 ≥ 3×往返成本"},
        ],
    }


def decide_ta(f: dict, er_min: float = CH02_ER_MIN, rvol_min: float = CH02_RVOL_MIN, tp1_r: float = CH02_TP1_R, tp2_r: float = CH02_TP2_R, style: str = "break") -> dict | None:
    ema = f.get("ema20_15")
    if not f or not ema or not f.get("atr"):
        return None
    c, o, h, l = f["c"], f["o"], f["h"], f["l"]
    a = f["atr"]
    align = f.get("align") or 0
    ph, pl = f.get("prior_high"), f.get("prior_low")
    if style == "break" and ph is not None:
        if align == 1 and c > ph and c >= o:
            side, model = "long", "A"
        elif align == -1 and c < pl and c <= o:
            side, model = "short", "A"
        else:
            return None
        entry = c
        if not regime_ok(side, align, f.get("er"), f.get("rvol"), er_min, rvol_min):
            return None
        sl = (l - 0.15 * a) if side == "long" else (h + 0.15 * a)
        risk = abs(entry - sl)
        if risk <= 0:
            return None
        tp1, tp2 = _levels(side, entry, risk, tp1_r, tp2_r)
        if not geometry_ok(side, entry, sl, tp1):
            return None
        return {
            "side": side,
            "entry": entry,
            "sl": sl,
            "tp1": tp1,
            "tp2": tp2,
            "order": "market",
            "model": "A",
            "grade": "A",
            "score": 74,
            "setup": "顺势突破前高前低",
            "note": f"[{'多' if side=='long' else '空'}] 收盘突破 · ER {f.get('er') or 0:.2f}",
            "tags": ["4H/1H共振"],
            "components": {"ch02.break": 1, "ch02.trend": 1},
            "checks": [
                {"name": "高周期趋势", "ok": True, "detail": "4H/1H"},
                {"name": "收盘突破", "ok": True, "detail": "前高/前低"},
                {"name": "量能", "ok": (f.get("rvol") or 0) >= rvol_min, "detail": f"RVOL {f.get('rvol') or 0:.2f}"},
                {"name": "成本倍数", "ok": True, "detail": "TP1 ≥ 3×往返成本"},
            ],
        }
    pull_long = align == 1 and l <= ema * 1.002 and c > ema and c >= o
    pull_short = align == -1 and h >= ema * 0.998 and c < ema and c <= o
    body = abs(c - o)
    lower = min(o, c) - l
    upper = h - max(o, c)
    hammer = body > 0 and lower > 2 * body and upper < body and c >= o and align == 1
    pin = body > 0 and upper > 2 * body and lower < body and c <= o and align == -1
    if pull_long or pull_short:
        side, model = ("long" if pull_long else "short"), "A"
    elif hammer or pin:
        side, model = ("long" if hammer else "short"), "B"
    else:
        return None
    # 收盘才确认，按收盘价成交，不用这根 K 线里更优的影线价。
    entry = c
    if not regime_ok(side, align, f.get("er"), f.get("rvol"), er_min, rvol_min):
        return None
    if side == "long":
        sl = min(l, entry) - 0.30 * a
        risk = entry - sl
    else:
        sl = max(h, entry) + 0.30 * a
        risk = sl - entry
    if risk <= 0:
        return None
    tp1, tp2 = _levels(side, entry, risk, tp1_r, tp2_r)
    if not geometry_ok(side, entry, sl, tp1):
        return None
    grade = "A" if model == "A" and (f.get("er") or 0) >= 0.45 else "B"
    rsi = f.get("rsi1h")
    setup = "A 顺势回踩 EMA20" if model == "A" else ("15m长下影锤子线" if side == "long" else "15m长上影受阻PinBar")
    note = f"[{grade}级] {setup}"
    if rsi is not None:
        note += f"(1H RSI={rsi:.1f})"
    return {
        "side": side,
        "entry": entry,
        "sl": sl,
        "tp1": tp1,
        "tp2": tp2,
        "order": "market",
        "model": model,
        "grade": grade,
        "score": 68 if model == "A" else 64,
        "setup": setup,
        "note": note,
        "tags": ["4H/1H共振", f"ER {f.get('er') or 0:.2f}"],
        "components": {"ch02.trend": 1, "ch02.candle": 1},
        "checks": [
            {"name": "多周期对齐", "ok": True, "detail": "4H/1H"},
            {"name": "15m 确认", "ok": True, "detail": setup},
            {"name": "量能", "ok": (f.get("rvol") or 0) >= rvol_min, "detail": f"RVOL {f.get('rvol') or 0:.2f}"},
            {"name": "成本倍数", "ok": True, "detail": "TP1 ≥ 3×往返成本"},
        ],
        "rsi": rsi,
    }


def ta_zone_limit(
    f: dict,
    rr_min: float = 1.25,
    max_dev_atr: float = 0.35,
    tp1_r: float = 1.6,
    tp2_r: float = 3.0,
    er_min: float = CH02_ER_MIN,
    rvol_min: float = CH02_RVOL_MIN,
) -> dict | None:
    """15m 收盘确认后在支撑/阻力挂限价。离区太远（追价盈亏比 < 1.25 或偏离 > 0.35 ATR）不追。"""
    if not f or not f.get("atr") or not f.get("ema20_15"):
        return None
    c, o, h, l = f["c"], f["o"], f["h"], f["l"]
    a = f["atr"]
    if not a or a <= 0:
        return None
    align = f.get("align") or 0
    ema = f["ema20_15"]
    ph, pl = f.get("prior_high"), f.get("prior_low")
    cands: list[tuple[str, float, str]] = []
    if align == 1 and l <= ema * 1.002 and c > ema and c >= o:
        cands.append(("long", ema, "回踩 EMA20"))
    elif align == -1 and h >= ema * 0.998 and c < ema and c <= o:
        cands.append(("short", ema, "回踩 EMA20"))
    if align == 1 and ph is not None and c > ph and c >= o:
        cands.append(("long", ph, "前高回踩"))
    elif align == -1 and pl is not None and c < pl and c <= o:
        cands.append(("short", pl, "前低回踩"))
    for side, zone, setup in cands:
        if side == "long":
            sl = min(l, zone) - 0.25 * a
            if not (sl < zone <= c):
                continue
            risk = zone - sl
        else:
            sl = max(h, zone) + 0.25 * a
            if not (c <= zone < sl):
                continue
            risk = sl - zone
        if risk <= 0:
            continue
        if not regime_ok(side, align, f.get("er"), f.get("rvol"), er_min, rvol_min):
            continue
        tp1, tp2 = _levels(side, zone, risk, tp1_r, tp2_r)
        if not geometry_ok(side, zone, sl, tp1):
            continue
        dev = abs(c - zone) / a
        chase_risk = abs(c - sl)
        chase_rr = abs(tp1 - c) / chase_risk if chase_risk else 0.0
        if dev > max_dev_atr or chase_rr + 1e-12 < rr_min:
            continue
        if risk <= 0 or abs(tp1 - zone) / risk + 1e-12 < rr_min:
            continue
        return {
            "side": side,
            "entry": zone,
            "sl": sl,
            "tp1": tp1,
            "tp2": tp2,
            "order": "limit",
            "model": "A",
            "grade": "A",
            "score": 74,
            "setup": setup,
            "note": f"限价 {setup} · 偏离 {dev:.2f}ATR",
            "components": {"ch02.zone": 1, "ch02.trend": 1},
        }
    return None


def squeeze_break(f: dict, tp1_r: float = CH03_TP1_R, tp2_r: float = CH03_TP2_R, er_min: float = CH03_ER_MIN) -> dict | None:
    """15m 布林挤压后的收盘突破。只顺 4H/1H，不逆势。"""
    if not f or not f.get("prev_squeeze") or not f.get("atr"):
        return None
    up, lo = f.get("prev_bb_up"), f.get("prev_bb_lo")
    if up is None or lo is None:
        return None
    c = f["c"]
    align = f.get("align") or 0
    er = f.get("er") or 0.0
    if er < er_min or align == 0:
        return None
    a = f.get("atr1h") or f["atr"]
    if c > up and align == 1:
        side, sl = "long", c - 1.6 * a
    elif c < lo and align == -1:
        side, sl = "short", c + 1.6 * a
    else:
        return None
    risk = abs(c - sl)
    if risk <= 0:
        return None
    tp1, tp2 = _levels(side, c, risk, tp1_r, tp2_r)
    if not geometry_ok(side, c, sl, tp1):
        return None
    return {
        "side": side,
        "entry": c,
        "sl": sl,
        "tp1": tp1,
        "tp2": tp2,
        "order": "market",
        "model": "C",
        "grade": "B",
        "score": 66,
        "setup": "15m 布林挤压突破",
        "note": f"布林挤压 · ER {er:.2f}",
        "components": {"ch03.squeeze": 1, "ch03.trend": 1},
    }


def fresh_stop(side: str, entry: float, structural: float, level: float | None, atr: float) -> float | None:
    """结构止损能放进 0.5%–2.5% 就用它。太宽时，只有破位价还在这个距离里才收紧，否则视为已经走远。"""
    if entry <= 0:
        return None

    def fits(sl: float) -> bool:
        if side == "long" and not sl < entry:
            return False
        if side == "short" and not sl > entry:
            return False
        dist = stop_pct(entry, sl)
        return MIN_STOP_PCT - 1e-9 <= dist <= MAX_STOP_PCT + 1e-9

    if fits(structural):
        return structural
    if level is None:
        return None
    buf = max(entry * 0.0015, 0.12 * (atr or 0.0))
    if side == "short":
        if level <= entry:
            return None
        sl = level + buf
    else:
        if level >= entry:
            return None
        sl = level - buf
    if fits(sl):
        return sl
    # 抬到最小止损时多留一点，避免浮点刚好掉到 0.5% 下面。
    pad = entry * 1e-6
    if side == "short":
        sl = entry * (1 + MIN_STOP_PCT) + pad
        if sl > level and fits(sl):
            return sl
    else:
        sl = entry * (1 - MIN_STOP_PCT) - pad
        if sl < level and fits(sl):
            return sl
    return None


def bullish_reversal(f: dict | None) -> bool:
    """收阳且收在 K 线上半部。这是反弹，不是继续破位。"""
    if not f:
        return False
    c, o = f.get("c"), f.get("o")
    if c is None or o is None or c <= o:
        return False
    loc = f.get("close_loc")
    if loc is None:
        h, l = f.get("h"), f.get("l")
        span = (h - l) if h is not None and l is not None else 0.0
        loc = (c - l) / span if span else 0.5
    return float(loc) >= 0.55


def decide_dual(f: dict, er_min: float = CH03_ER_MIN, donchian: int = CH03_DONCHIAN, tp1_r: float = CH03_TP1_R, tp2_r: float = CH03_TP2_R) -> tuple[dict | None, str | None]:
    if not f or not f.get("atr"):
        return None, "指标不足"
    # 突破用调用方按 donchian 填好的上下轨；默认特征是 36。
    up = f.get("donch_hi") if donchian == CH03_DONCHIAN else f.get(f"donch_hi_{donchian}")
    dn = f.get("donch_lo") if donchian == CH03_DONCHIAN else f.get(f"donch_lo_{donchian}")
    if up is None:
        up, dn = f.get("donch_hi"), f.get("donch_lo")
    c = f["c"]
    a = f["atr1h"] or f["atr"]
    align = f.get("align") or 0
    er = f.get("er") or 0
    if er < er_min or align == 0:
        return None, f"效率比或趋势不够 ER {er:.2f}"
    side = None
    model = "B"
    setup = "1H Macro Pullback"
    ema = f.get("ema20_1h")
    if up is not None and c > up and align == 1:
        side, model, setup = "long", "A", "1H Donchian Trend"
    elif dn is not None and c < dn and align == -1:
        side, model, setup = "short", "A", "1H Donchian Trend"
    elif ema and align == 1 and f["l"] <= ema * 1.003 and c > ema and c >= f["o"]:
        side = "long"
    elif ema and align == -1 and f["h"] >= ema * 0.997 and c < ema and c <= f["o"]:
        side = "short"
    if not side:
        return None, "无顺势回撤"
    if side == "short" and bullish_reversal(f):
        return None, "底部反转，不做空"
    if not regime_ok(side, align, er, f.get("rvol"), er_min, 0.8):
        return None, "趋势过滤"
    level = None
    if model == "A":
        level = up if side == "long" else dn
        if level:
            ext = (c - level) / c if side == "long" else (level - c) / c
            if ext > 0.018:
                return None, "突破已走远，不追"
    structural = (c - 1.6 * a) if side == "long" else (c + 1.6 * a)
    sl = fresh_stop(side, c, structural, level, a) if model == "A" else structural
    if sl is None:
        return None, "止损距离或成本不够"
    risk = abs(c - sl)
    tp1, tp2 = _levels(side, c, risk, tp1_r, tp2_r)
    if not geometry_ok(side, c, sl, tp1):
        return None, "止损距离或成本不够"
    bias = "UP" if align == 1 else "DOWN"
    return {
        "side": side,
        "entry": c,
        "sl": sl,
        "tp1": tp1,
        "tp2": tp2,
        "order": "market",
        "model": model,
        "grade": "A" if model == "A" else "B",
        "score": 72 if model == "A" else 66,
        "setup": setup,
        "note": f"1H {bias} · ER {er:.2f}",
        "er": er,
        "bias": bias,
        "components": {"ch03.trend": 1, "ch03.er": 1},
        "checks": [
            {"name": setup, "ok": True, "detail": model},
            {"name": "效率比", "ok": True, "detail": f"ER {er:.2f}"},
            {"name": "4H/1H", "ok": True, "detail": bias},
            {"name": "成本倍数", "ok": True, "detail": "TP1 ≥ 3×往返成本"},
        ],
    }, None


def decide_aegis(f: dict, oi_chg: float | None, funding: float | None, min_score: float = 68, require_trend: bool = True) -> dict | None:
    """神盾规则加上高周期趋势过滤。护盾出场仍在 exits.py。"""
    if oi_chg is None or not f:
        return None
    ret4 = f.get("ret4") or 0.0
    z = f.get("z") or 0.0
    pers = f.get("persist") or 0.0
    from .signals import flow_label

    flow = flow_label(oi_chg, ret4)
    if flow == "LONG_BUILDUP":
        side = "long"
    elif flow == "SHORT_BUILDUP":
        side = "short"
    elif flow == "SHORT_COVERING" and ret4 > 0.004:
        side = "long"
    else:
        return None
    if side == "short" and bullish_reversal(f):
        return None
    if require_trend:
        want = 1 if side == "long" else -1
        if f.get("align") != want or (f.get("er") or 0) < 0.28:
            return None
    parts = min(20.0, abs(oi_chg) / 0.06 * 20) + min(20.0, abs(funding or 0) / 0.0003 * 20)
    parts += min(20.0, abs(ret4) / 0.03 * 20) + min(20.0, abs(z) / 2.5 * 20) + pers * 20
    if funding is not None:
        if side == "long" and funding > 0.0004:
            parts -= 8
        if side == "short" and funding < -0.0004:
            parts -= 8
    score = max(0.0, min(100.0, parts))
    if score < min_score:
        return None
    from .accounting import price_from_move
    from .config import CH04_MAX_SL, CH04_TP1_MOVE, CH04_TP2_MOVE

    entry = f["c"]
    dist = min(CH04_MAX_SL, max(0.012, (1.6 * (f.get("atr1h") or entry * 0.01)) / entry))
    if side == "long":
        sl = entry * (1 - dist)
    else:
        sl = entry * (1 + dist)
    tp1 = price_from_move(side, entry, CH04_TP1_MOVE)
    tp2 = price_from_move(side, entry, CH04_TP2_MOVE)
    if not geometry_ok(side, entry, sl, tp1):
        # 2.5% 的 TP1 已经远超 3 倍成本；几何不过多半是止损超出 2.5% 上限。放宽到神盾自己的 3.8% 帽。
        if stop_outside_aegis(entry, sl):
            return None
    tag = "LONG BUILDUP" if side == "long" else "SHORT BUILDUP"
    return {
        "side": side,
        "entry": entry,
        "sl": sl,
        "tp1": tp1,
        "tp2": tp2,
        "order": "market",
        "model": "AEGIS",
        "grade": "A" if score >= 75 else "B",
        "score": score,
        "setup": tag,
        "note": f"{tag} · 顺势过滤",
        "flow": flow,
        "components": {"ch04.oi": 1, "ch04.trend": 1},
        "checks": [
            {"name": "OI", "ok": True, "detail": f"{oi_chg*100:+.2f}%"},
            {"name": "趋势", "ok": True, "detail": "4H/1H"},
            {"name": "置信度", "ok": True, "detail": f"{score:.1f}"},
        ],
    }


def stop_outside_aegis(entry: float, sl: float) -> bool:
    dist = abs(entry - sl) / entry if entry else 1
    return dist > 0.038 or dist < 0.008


def build_feature_rows(bars15: list[dict], bars1h: list[dict], bars4h: list[dict]) -> list[dict]:
    """每根已收盘的 15m 一行。高周期只用已经收盘的 K。"""
    if len(bars15) < 60 or len(bars1h) < 60:
        return []
    c1 = closes_of(bars1h)
    e20_1 = ema_series(c1, 20)
    e50_1 = ema_series(c1, 50)
    c4 = closes_of(bars4h) if len(bars4h) >= 30 else []
    e20_4 = ema_series(c4, 20) if c4 else []
    e50_4 = ema_series(c4, 50) if len(c4) >= 50 else (ema_series(c4, 20) if c4 else [])
    # 1H 上的 ER / RSI / ATR / 收益，按 1H 下标
    er1 = []
    rsi1 = []
    atr1 = []
    ret1 = []
    z1 = []
    pers1 = []
    for i in range(len(bars1h)):
        window = bars1h[: i + 1]
        closes = c1[: i + 1]
        er1.append(efficiency_ratio(closes, 20) if i >= 21 else 0.0)
        rsi1.append(rsi(closes, 14) if i >= 15 else 50.0)
        atr1.append(atr(window, 14) if i >= 15 else 0.0)
        ret1.append((closes[-1] / closes[-5] - 1) if i >= 5 else 0.0)
        if i >= 22:
            rets = [closes[j] / closes[j - 1] - 1 for j in range(1, len(closes))]
            z1.append(zscore(rets, 20))
        else:
            z1.append(0.0)
        if i >= 6:
            diffs = [closes[j] - closes[j - 1] for j in range(len(closes) - 6, len(closes))]
            sign = diffs[-1] >= 0
            pers1.append(sum(1 for d in diffs if (d >= 0) == sign) / len(diffs))
        else:
            pers1.append(0.0)
    don_hi = []
    don_lo = []
    don_hi24 = []
    don_lo24 = []
    for i in range(len(bars1h)):
        w = bars1h[max(0, i - 36) : i]
        w24 = bars1h[max(0, i - 24) : i]
        don_hi.append(max(b["h"] for b in w) if len(w) >= 20 else None)
        don_lo.append(min(b["l"] for b in w) if len(w) >= 20 else None)
        don_hi24.append(max(b["h"] for b in w24) if len(w24) >= 16 else None)
        don_lo24.append(min(b["l"] for b in w24) if len(w24) >= 16 else None)

    c15 = closes_of(bars15)
    e20_15 = ema_series(c15, 20)
    out = []
    p1 = 0
    p4 = 0
    tf1 = 60 * 60 * 1000
    tf4 = 4 * tf1
    tf15 = 15 * 60 * 1000
    for i, bar in enumerate(bars15):
        close_ts = bar["ts"] + tf15
        while p1 < len(bars1h) and bars1h[p1]["ts"] + tf1 <= close_ts:
            p1 += 1
        while p4 < len(bars4h) and bars4h[p4]["ts"] + tf4 <= close_ts:
            p4 += 1
        i1 = p1 - 1
        i4 = p4 - 1
        if i1 < 50 or i < 40:
            continue
        up1 = e20_1[i1] > e50_1[i1]
        dn1 = e20_1[i1] < e50_1[i1]
        up4 = dn4 = False
        if i4 >= 20 and e20_4 and e50_4:
            up4 = e20_4[i4] > e50_4[i4]
            dn4 = e20_4[i4] < e50_4[i4]
        align = 1 if up1 and up4 else -1 if dn1 and dn4 else 0
        start = max(0, i - 48)
        prev = bars15[start:i]
        if len(prev) < 20:
            continue
        vol_w = [b.get("vol") or 0 for b in bars15[max(0, i - 20) : i]]
        base = sum(vol_w) / len(vol_w) if vol_w else 0
        rvol = (bar.get("vol") or 0) / base if base else 1.0
        atrs = atr(bars15[max(0, i - 30) : i + 1], 14)
        prev16 = bars15[max(0, i - 16) : i]
        prev8 = bars15[max(0, i - 8) : i]
        span = bar["h"] - bar["l"]
        close_loc = (bar["c"] - bar["l"]) / span if span > 0 else 0.5
        window6 = bars15[max(0, i - 5) : i + 1]
        dn_bars = sum(1 for b in window6 if b["c"] < b["o"])
        up_bars = sum(1 for b in window6 if b["c"] > b["o"])
        ret8 = (bar["c"] / bars15[i - 8]["c"] - 1) if i >= 8 and bars15[i - 8]["c"] else 0.0
        out.append(
            {
                "ts": bar["ts"],
                "close_ts": close_ts,
                "o": bar["o"],
                "h": bar["h"],
                "l": bar["l"],
                "c": bar["c"],
                "atr": atrs,
                "atr1h": atr1[i1],
                "rvol": rvol,
                "er": er1[i1],
                "align": align,
                "ema20_15": e20_15[i],
                "ema20_1h": e20_1[i1],
                "rsi1h": rsi1[i1],
                "prior_high": max(b["h"] for b in prev),
                "prior_low": min(b["l"] for b in prev),
                "donch_hi": don_hi[i1],
                "donch_lo": don_lo[i1],
                "donch_hi_24": don_hi24[i1],
                "donch_lo_24": don_lo24[i1],
                "ret4": ret1[i1],
                "z": z1[i1],
                "persist": pers1[i1],
                "hour_close": (bar["ts"] // 60_000) % 60 == 45,
                "i1": i1,
                "trend1h": 1 if up1 else -1 if dn1 else 0,
                "trend4h": 1 if up4 else -1 if dn4 else 0,
                "fast_high": max(b["h"] for b in prev16) if len(prev16) >= 8 else None,
                "fast_low": min(b["l"] for b in prev16) if len(prev16) >= 8 else None,
                "high8": max(b["h"] for b in prev8) if len(prev8) >= 4 else None,
                "low8": min(b["l"] for b in prev8) if len(prev8) >= 4 else None,
                "prev_close": bars15[i - 1]["c"] if i else None,
                "close_loc": close_loc,
                "dn_bars": dn_bars,
                "up_bars": up_bars,
                "ret8": ret8,
            }
        )
    return out


# 两小时内已经跌/涨超过这个幅度，就当这段动量走完了，不再追。
_RET8_CHASE = 0.04
# 两小时至少走出 1.5%，避免把 0.3% 的平台抖动当成突破。
_LEG_MIN = 0.015
_EXT_MAX = 0.018
_CONT_EXT = 0.008
_IMPULSE_RVOL = 1.2
_SMALL_CAP_VOL = 30_000_000
# 止损至少盖住一根 15m ATR，并且盖住 1H ATR 的六成。更窄的止损会被山寨 2–5 分钟影线一次打满。
_NOISE_ATR = 1.0
_NOISE_ATR1H = 0.6
# 扣掉往返吃单和滑点之后，TP1 至少还剩 0.9R。不够就不开，而不是把止损收到成本里面。
_MIN_NET_R = 0.9


def _impulse_level(f: dict, side: str, allow_near: bool = False) -> tuple[float | None, bool]:
    """返回 (被突破的 4 小时平台, 是否延续)。

    延续表示上一根收盘已经站在平台外面。默认不用更近的 8 根高低点：
    那一档只是两小时内的局部低点，价格往往还没离开上一段平台。
    """
    c = f["c"]
    prev = f.get("prev_close")
    if side == "short":
        level = f.get("fast_low")
        nearer = f.get("low8") if allow_near else None
        if level is None or c >= level:
            if nearer is not None and c < nearer:
                level = nearer
            else:
                return None, False
        cont = prev is not None and prev < level
        return level, cont
    level = f.get("fast_high")
    nearer = f.get("high8") if allow_near else None
    if level is None or c <= level:
        if nearer is not None and c > nearer:
            level = nearer
        else:
            return None, False
    cont = prev is not None and prev > level
    return level, cont


def _impulse_stop(
    side: str,
    entry: float,
    structural: float,
    atr: float,
    atr1h: float,
    noise_atr: float,
    noise_atr1h: float,
    tighten: bool,
    level: float | None,
) -> tuple[float | None, str]:
    """结构止损放在信号 K 线极值外面。放不进 2.5% 就放弃，不把止损收进这根 K 线里。

    结构止损比噪音带更近时，才向外放到噪音带。噪音带本身超过 2.5% 说明这个合约
    的日常波动装不进风险上限。
    """
    if entry <= 0:
        return None, "指标不足"
    if tighten and noise_atr <= 0 and noise_atr1h <= 0:
        sl = fresh_stop(side, entry, structural, level, atr)
        if sl is None:
            return None, "止损放不进风险上限"
        return sl, ""
    if side == "short" and structural <= entry:
        return None, "止损放不进风险上限"
    if side == "long" and structural >= entry:
        return None, "止损放不进风险上限"
    dist = stop_pct(entry, structural)
    noise = max(MIN_STOP_PCT, noise_atr * (atr or 0.0) / entry, noise_atr1h * (atr1h or 0.0) / entry)
    if noise > MAX_STOP_PCT + 1e-9:
        return None, "波动大于风险上限，不做"
    if dist > MAX_STOP_PCT + 1e-9:
        return None, "止损放不进风险上限"
    if dist + 1e-9 < noise:
        structural = entry * (1 + noise) if side == "short" else entry * (1 - noise)
    if side == "short" and structural <= entry:
        return None, "止损放不进风险上限"
    if side == "long" and structural >= entry:
        return None, "止损放不进风险上限"
    if not (MIN_STOP_PCT - 1e-9 <= stop_pct(entry, structural) <= MAX_STOP_PCT + 1e-9):
        return None, "止损放不进风险上限"
    return structural, ""


def _net_r(entry: float, sl: float, tp1: float) -> float:
    stop = stop_pct(entry, sl)
    if stop <= 0 or entry <= 0:
        return 0.0
    reward = abs(tp1 - entry) / entry
    fee = COST_RATE * (1.0 + tp1 / entry)
    return (reward - fee) / stop


def decide_impulse(
    f: dict,
    quote_vol: float | None = None,
    *,
    er_min: float = CH02_ER_MIN,
    ret8_max: float = _RET8_CHASE,
    ext_max: float = _EXT_MAX,
    cont_ext: float = _CONT_EXT,
    leg_min: float = _LEG_MIN,
    noise_atr: float = _NOISE_ATR,
    noise_atr1h: float = _NOISE_ATR1H,
    climax: float | None = None,
    ema_max: float | None = None,
    allow_near: bool = False,
    tighten: bool = False,
    tp1_r: float = CH02_TP1_R,
    tp2_r: float = CH02_TP2_R,
    min_net_r: float = _MIN_NET_R,
) -> tuple[dict | None, str]:
    """15m 顺势动量。只做还没走远的 4 小时平台突破。

    高周期效率比不够、止损会落在信号 K 线里面、或者扣费后 TP1 不够 0.9R 时不开。
    12 小时新低那一档仍由 decide_ta 负责。
    """
    if not f or not f.get("atr") or f.get("fast_low") is None or f.get("fast_high") is None:
        return None, "指标不足"
    c = float(f["c"])
    o = float(f["o"])
    a = float(f["atr"])
    if c <= 0 or a <= 0:
        return None, "指标不足"
    t1 = int(f.get("trend1h") or 0)
    t4 = int(f.get("trend4h") or 0)
    rv = float(f.get("rvol") or 0)
    ret8 = float(f.get("ret8") or 0)
    er = float(f.get("er") or 0)
    small = quote_vol is not None and float(quote_vol) < _SMALL_CAP_VOL
    atr_pct = a / c

    if (t1 < 0 or t4 < 0) and c > o:
        return None, "高周期仍向下，不追反弹"

    side = None
    if t1 < 0 and t4 <= 0 and c <= o:
        side = "short"
    elif t1 > 0 and t4 >= 0 and c >= o:
        side = "long"
    elif t1 < 0 or t4 < 0:
        return None, "高周期仍向下，不追反弹"
    else:
        return None, "1H 未形成方向"

    if side == "short" and bullish_reversal(f):
        return None, "底部反转，不做空"
    if side == "short" and t4 > 0:
        return None, "4H 仍向上，不逆势做空"
    if side == "long" and t4 < 0:
        return None, "4H 仍向下，不逆势做多"
    if er < er_min:
        return None, "效率比不够，震荡不做"
    need_rv = 1.5 if small else _IMPULSE_RVOL
    if small and t4 != (-1 if side == "short" else 1):
        return None, "小盘需要 4H 同向"
    if rv < need_rv:
        return None, "量能不足"
    leg = -ret8 if side == "short" else ret8
    if leg < max(leg_min, atr_pct):
        return None, "这段波动还不够"
    if leg > ret8_max:
        return None, "波动已走完，不追"
    if side == "short" and int(f.get("dn_bars") or 0) < 4:
        return None, "下跌 K 线不够连续"
    if side == "long" and int(f.get("up_bars") or 0) < 4:
        return None, "上涨 K 线不够连续"
    level, cont = _impulse_level(f, side, allow_near=allow_near)
    if level is None:
        return None, "没有击穿近 4 小时平台"
    ext = (level - c) / c if side == "short" else (c - level) / c
    # 新鲜破位最多离开平台 ext_max。上一根已经收在平台外时，再离开 cont_ext 就算在追。
    if ext > ext_max or (cont and ext > cont_ext):
        return None, "突破已走远，不追"
    loc = float(f.get("close_loc") if f.get("close_loc") is not None else 0.5)
    if side == "short" and loc > 0.45:
        return None, "收盘不在下沿，不追"
    if side == "long" and loc < 0.55:
        return None, "收盘不在上沿，不追"
    h, l = float(f["h"]), float(f["l"])
    if climax is not None and atr_pct > 0 and (h - l) / c > climax * atr_pct:
        return None, "这根 K 线已经走完，不追"
    ema = f.get("ema20_15")
    if ema_max is not None and a > 0 and ema:
        stretch = (c - float(ema)) / a if side == "long" else (float(ema) - c) / a
        if stretch > ema_max:
            return None, "偏离均线太远，不追"
    structural = (h + 0.15 * a) if side == "short" else (l - 0.15 * a)
    sl, why = _impulse_stop(
        side, c, structural, a, float(f.get("atr1h") or 0.0),
        noise_atr, noise_atr1h, tighten, level,
    )
    if sl is None:
        return None, why or "止损放不进风险上限"
    risk = abs(c - sl)
    tp1, tp2 = _levels(side, c, risk, tp1_r, tp2_r)
    if not geometry_ok(side, c, sl, tp1):
        return None, "TP1 覆盖不了往返成本"
    net_r = _net_r(c, sl, tp1)
    if net_r + 1e-12 < min_net_r:
        return None, "TP1 扣费后利润不够"
    both = t4 == (-1 if side == "short" else 1)
    zh = "下跌" if side == "short" else "上涨"
    return {
        "side": side,
        "entry": c,
        "sl": sl,
        "tp1": tp1,
        "tp2": tp2,
        "order": "market",
        "model": "IMPULSE",
        "grade": "A" if both else "B",
        "score": 74 if both else 68,
        "setup": f"15m 顺势{zh}",
        "note": f"近端突破 · 止损 {abs(c - sl) / c * 100:.2f}%",
        "tags": ["4H/1H共振" if both else "1H同向"],
        "components": {"ch02.impulse": 1, "ch02.trend": 1},
        "checks": [
            {"name": "高周期", "ok": True, "detail": "4H/1H" if both else "1H"},
            {"name": "效率比", "ok": er >= er_min, "detail": f"ER {er:.2f}"},
            {"name": "近端突破", "ok": True, "detail": "4小时平台"},
            {"name": "量能", "ok": rv >= need_rv, "detail": f"RVOL {rv:.2f}"},
            {"name": "止损", "ok": True, "detail": f"{abs(c - sl) / c * 100:.2f}% 在K线外"},
            {"name": "成本倍数", "ok": True, "detail": f"TP1 净 {net_r:.2f}R"},
            {"name": "不追反弹" if side == "short" else "顺势", "ok": True, "detail": "收盘确认"},
        ],
    }, ""


def ch02_pullback_limit(sig: dict, f: dict, pull: float | None = None) -> dict | None:
    """信号收盘之后，在这根 K 线内部挂 post-only 回踩。止损在极值外，并且离挂单价至少 1 倍 15m ATR。"""
    import engine.config as cfg

    if not sig or not f or not f.get("atr"):
        return None
    pull = cfg.CH02_PULL if pull is None else float(pull)
    if pull <= 0 or pull >= 1:
        return None
    side = sig["side"]
    c, h, l = float(f["c"]), float(f["h"]), float(f["l"])
    a = float(f["atr"])
    if c <= 0 or a <= 0 or h <= l:
        return None
    if side == "long":
        limit = c - pull * (c - l)
        structural = l - 0.15 * a
        if not (l < limit < c):
            return None
    elif side == "short":
        limit = c + pull * (h - c)
        structural = h + 0.15 * a
        if not (c < limit < h):
            return None
    else:
        return None
    sl, why = _impulse_stop(side, limit, structural, a, 0.0, 1.0, 0.0, False, None)
    if sl is None:
        return None
    # 止损必须在信号 K 线极值的外面，不能只是离挂单价够远、却还落在这根 K 线里。
    if side == "long" and sl > l:
        return None
    if side == "short" and sl < h:
        return None
    if stop_pct(limit, sl) + 1e-12 < a / limit:
        return None
    risk = abs(limit - sl)
    tp1, tp2 = _levels(side, limit, risk, 2.0, 4.0)
    if not geometry_ok(side, limit, sl, tp1):
        return None
    fee = cfg.MAKER + COST_RATE * (1.0 + tp1 / limit)
    net_r = (abs(tp1 - limit) / limit - fee) / (risk / limit)
    if net_r < 0.9:
        return None
    out = dict(sig)
    out.update(
        {
            "entry": limit,
            "sl": sl,
            "tp1": tp1,
            "tp2": tp2,
            "order": "limit",
            "postOnly": True,
            "exitMode": "trail",
            "note": f"回踩挂单 · 止损 {stop_pct(limit, sl) * 100:.2f}%",
        }
    )
    return out


def judge_setups(
    bars15: list[dict],
    bars1h: list[dict],
    bars4h: list[dict],
    oi_chg: float | None,
    funding: float | None,
    quote_vol: float | None = None,
) -> dict:
    """和开仓用同一套规则，给信号面板。K 线不够就是没评估。"""
    from .panel import panel_line

    rows = build_feature_rows(bars15, bars1h, bars4h)
    f = rows[-1] if rows else None
    ids = ("ch01", "ch02", "ch03", "ch04")
    sigs: dict[str, dict | None] = {cid: None for cid in ids}
    reasons = {cid: "" for cid in ids}
    evaluated = f is not None
    if f:
        sigs["ch01"] = decide_liquidity(f)
        reasons["ch01"] = "" if sigs["ch01"] else "无顺势扫单收回"
        ta = decide_ta(f)
        if ta:
            sigs["ch02"] = ta
            reasons["ch02"] = ""
        else:
            imp, why = decide_impulse(f, quote_vol=quote_vol)
            sigs["ch02"] = imp
            reasons["ch02"] = "" if imp else (why or "无动量结构")
        if f.get("hour_close"):
            dual, rej = decide_dual(f)
            sigs["ch03"] = dual
            reasons["ch03"] = "" if dual else (rej or "无顺势回撤")
        else:
            reasons["ch03"] = "未到 1H 收盘"
        if oi_chg is None:
            reasons["ch04"] = "持仓量不足"
        else:
            aeg = decide_aegis(f, oi_chg, funding)
            sigs["ch04"] = aeg
            reasons["ch04"] = "" if aeg else "持仓量或趋势未确认"
    return {
        "evaluated": evaluated,
        "sig": sigs,
        "reason": reasons,
        "panel": {cid: panel_line(evaluated, sigs[cid], reasons[cid]) for cid in ids},
        "feature": f,
    }
