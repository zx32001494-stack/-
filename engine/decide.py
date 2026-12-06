"""开仓决策。只吃已经算好的特征，实盘和走步回测走同一套。"""

from __future__ import annotations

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
    RVOL_MIN,
    geometry_ok,
    regime_ok,
)
from .impulse import leg_features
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
    if not regime_ok(side, align, er, f.get("rvol"), er_min, 0.8):
        return None, "趋势过滤"
    if side == "long":
        sl = c - 1.6 * a
    else:
        sl = c + 1.6 * a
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
        out.append(
            {
                **leg_features(bars15, i),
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
            }
        )
    return out
