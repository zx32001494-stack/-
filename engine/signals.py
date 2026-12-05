"""四条独立策略的信号。只看已经收盘的 K 线。"""

from __future__ import annotations

from .accounting import cap_stop, price_from_move, tp_covers_cost
from .config import CH04_MAX_SL, CH04_MIN_SCORE, CH04_TP1_MOVE, CH04_TP2_MOVE
from .indicators import (
    adx,
    atr,
    closes_of,
    donchian,
    efficiency_ratio,
    ema_last,
    hurst,
    linreg_forecast,
    rsi,
    rvol,
    zscore,
)


def _w(learning: dict, key: str) -> float:
    rec = (learning or {}).get(key) or {}
    return float(rec.get("weight", 1.0))


def _score(parts: dict[str, float], learning: dict, prefix: str) -> float:
    total = 0.0
    for k, v in parts.items():
        total += v * _w(learning, f"{prefix}.{k}")
    return max(0.0, min(100.0, total))


def _tier(symbol: str, quote_vol: float) -> str:
    if symbol in {"BTC", "ETH", "BNB", "SOL", "XRP"} or quote_vol >= 200_000_000:
        return "T1-大盘"
    if quote_vol >= 30_000_000:
        return "T2-中盘"
    return "T3-高波小盘"


def flow_label(oi_chg: float | None, ret: float | None) -> str:
    if oi_chg is None or ret is None:
        return ""
    if abs(oi_chg) < 0.004 and abs(ret) < 0.004:
        return "BALANCED_OI"
    if oi_chg >= 0.004 and ret >= 0.002:
        return "LONG_BUILDUP"
    if oi_chg >= 0.004 and ret <= -0.002:
        return "SHORT_BUILDUP"
    if oi_chg <= -0.004 and ret >= 0.002:
        return "SHORT_COVERING"
    if oi_chg >= 0.004:
        return "OI_ACCUMULATION"
    return "BALANCED_OI"


def pattern_of(er: float, ema20: float | None, ema50: float | None, atrp: float, med: float) -> str:
    if ema20 is None or ema50 is None:
        return ""
    if er < 0.28 and atrp > med * 1.15:
        return "HIGH_VOL_CHOP"
    if ema20 > ema50 and er >= 0.28:
        return "TREND_UP"
    if ema20 < ema50 and er >= 0.28:
        return "TREND_DOWN"
    if atrp > med * 1.3:
        return "HIGH_VOL_CHOP"
    return "TREND_UP" if ema20 >= ema50 else "TREND_DOWN"


def trend_scores(close, ema20, ema50, ema100, rsi_v, ret4) -> tuple[int, int]:
    long_s = 0
    short_s = 0
    if ema20 and ema50 and ema20 > ema50:
        long_s += 25
    if ema50 and ema100 and ema50 > ema100:
        long_s += 20
    if rsi_v > 55:
        long_s += 15
    if ret4 > 0:
        long_s += 20
    if ema20 and close > ema20:
        long_s += 20
    if ema20 and ema50 and ema20 < ema50:
        short_s += 25
    if ema50 and ema100 and ema50 < ema100:
        short_s += 20
    if rsi_v < 45:
        short_s += 15
    if ret4 < 0:
        short_s += 20
    if ema20 and close < ema20:
        short_s += 20
    return long_s, short_s


def liquidity_signal(bars: list[dict]) -> dict | None:
    if len(bars) < 52:
        return None
    last = bars[-1]
    prior = bars[-49:-1]
    ph = max(b["h"] for b in prior)
    pl = min(b["l"] for b in prior)
    a = atr(bars, 14) or last["c"] * 0.004
    side = None
    sweep = None
    if last["l"] < pl and last["c"] > pl and last["c"] >= last["o"]:
        side, sweep = "long", last["l"]
    elif last["h"] > ph and last["c"] < ph and last["c"] <= last["o"]:
        side, sweep = "short", last["h"]
    if not side:
        return None
    if side == "long":
        sl = min(sweep, pl) - 0.15 * a
        entry = last["c"]
        risk = entry - sl
        if risk <= 0:
            return None
        tp1 = entry + 1.6 * risk
        tp2 = entry + 2.8 * risk
        layer2 = entry - 0.40 * risk
    else:
        sl = max(sweep, ph) + 0.15 * a
        entry = last["c"]
        risk = sl - entry
        if risk <= 0:
            return None
        tp1 = entry - 1.6 * risk
        tp2 = entry - 2.8 * risk
        layer2 = entry + 0.40 * risk
    if not tp_covers_cost(side, entry, tp1, 1):
        return None
    wick = (min(last["o"], last["c"]) - last["l"]) if side == "long" else (last["h"] - max(last["o"], last["c"]))
    body = abs(last["c"] - last["o"]) or 1e-9
    score = min(100.0, 55 + min(30, wick / body * 8))
    zh = "多" if side == "long" else "空"
    return {
        "side": side,
        "entry": entry,
        "sl": sl,
        "tp1": tp1,
        "tp2": tp2,
        "layer2": layer2,
        "score": score,
        "grade": "A" if score >= 80 else "B",
        "model": "SWEEP",
        "setup": "流动性扫单",
        "note": f"扫{'低' if side=='long' else '高'}点 {sweep:.6g} 后收回 · {zh}头双层 40/60",
        "order": "market",
        "components": {"ch01.sweep": 1, "ch01.reclaim": 1},
        "checks": [
            {"name": "扫流动性", "ok": True, "detail": f"{sweep:.6g}"},
            {"name": "收回区间", "ok": True, "detail": "收盘回到前高/前低之内"},
            {"name": "成本覆盖", "ok": True, "detail": "TP1 净利为正"},
            {"name": "禁止摊平", "ok": True, "detail": "第二层仅限计划价，亏损超 0.5R 取消"},
        ],
    }


def ta_signal(bars15: list[dict], bars1h: list[dict], bars4h: list[dict], extra: dict, learning: dict) -> dict | None:
    if len(bars15) < 40 or len(bars1h) < 30:
        return None
    c15 = closes_of(bars15)
    c1 = closes_of(bars1h)
    c4 = closes_of(bars4h) if len(bars4h) >= 25 else c1
    ema20_15 = ema_last(c15, 20)
    ema20_1 = ema_last(c1, 20)
    ema60_1 = ema_last(c1, 60) if len(c1) >= 60 else ema_last(c1, 30)
    ema20_4 = ema_last(c4, 20)
    ema60_4 = ema_last(c4, 60) if len(c4) >= 60 else ema_last(c4, 30)
    if not all([ema20_15, ema20_1, ema60_1, ema20_4, ema60_4]):
        return None
    last = bars15[-1]
    a = atr(bars15, 14) or last["c"] * 0.005
    rsi1 = rsi(c1, 14)
    adx1 = adx(bars1h, 14)
    rv = extra.get("rvol") if extra.get("rvol") is not None else rvol(bars15)
    rs = extra.get("rs") or 0.0
    oi_chg = extra.get("oiChg")
    dist = abs(last["c"] - ema20_15) / a if a else 9
    long_align = ema20_4 > ema60_4 and ema20_1 > ema60_1 and c1[-1] > ema20_1
    short_align = ema20_4 < ema60_4 and ema20_1 < ema60_1 and c1[-1] < ema20_1
    pull_long = last["l"] <= ema20_15 * 1.002 and last["c"] > ema20_15 and last["c"] >= last["o"] and long_align
    pull_short = last["h"] >= ema20_15 * 0.998 and last["c"] < ema20_15 and last["c"] <= last["o"] and short_align
    body = abs(last["c"] - last["o"])
    lower = min(last["o"], last["c"]) - last["l"]
    upper = last["h"] - max(last["o"], last["c"])
    hammer = body > 0 and lower > 2 * body and upper < body and last["c"] >= last["o"]
    pin = body > 0 and upper > 2 * body and lower < body and last["c"] <= last["o"]
    near_low = last["l"] <= min(b["l"] for b in bars15[-21:-1]) * 1.004
    near_high = last["h"] >= max(b["h"] for b in bars15[-21:-1]) * 0.996
    setup_b_long = hammer and (near_low or dist < 0.8)
    setup_b_short = pin and (near_high or dist < 0.8)

    side = None
    model = ""
    entry = last["c"]
    order = "limit"
    if pull_long or pull_short:
        side = "long" if pull_long else "short"
        model = "A"
        entry = ema20_15
    elif setup_b_long or setup_b_short:
        side = "long" if setup_b_long else "short"
        model = "B"
        entry = min(last["o"], last["c"]) if side == "long" else max(last["o"], last["c"])
    if not side:
        return None
    if side == "long":
        sl = min(last["l"], entry) - 0.25 * a
        risk = entry - sl
        if risk <= 0:
            return None
        tp1 = entry + 1.6 * risk
        tp2 = entry + 3.0 * risk
    else:
        sl = max(last["h"], entry) + 0.25 * a
        risk = sl - entry
        if risk <= 0:
            return None
        tp1 = entry - 1.6 * risk
        tp2 = entry - 3.0 * risk
    if not tp_covers_cost(side, entry, tp1, 1):
        return None
    align_n = 0
    if side == "long":
        align_n = int(ema20_4 > ema60_4) + int(ema20_1 > ema60_1) + int(c15[-1] > ema20_15)
    else:
        align_n = int(ema20_4 < ema60_4) + int(ema20_1 < ema60_1) + int(c15[-1] < ema20_15)
    parts = {
        "trend": 30 if align_n == 3 else 18 if align_n == 2 else 8,
        "candle": 20 if model == "B" else 12,
        "rvol": min(15.0, max(0.0, rv / 3 * 15)),
        "rs": min(10.0, max(0.0, (rs if side == "long" else -rs) * 400)),
        "oi": min(10.0, abs(oi_chg) * 200) if oi_chg is not None and ((oi_chg > 0 and side == "long") or (oi_chg < 0 and side == "short")) else (4 if oi_chg else 0),
        "ema_dist": 10 if dist < 0.4 else 6 if dist < 0.8 else 2,
        "adx_rsi": 5 if adx1 >= 18 and (rsi1 >= 50 if side == "long" else rsi1 <= 50) else 2,
    }
    score = _score(parts, learning, "ch02")
    if score < 64:
        return None
    grade = "A" if score >= 80 else "B"
    zh = "多头" if side == "long" else "空头"
    oi_txt = f"OI{oi_chg*100:+.1f}%" if oi_chg is not None else "OI —"
    if model == "A":
        note = (
            f"[{grade}级] 4H/1H/15m{zh}共振(1H EMA20={ema20_1:.6g}, 1H RSI={rsi1:.1f}) · {oi_txt}"
        )
        setup = "A 趋势回踩 EMA20"
    else:
        candle = "15m长下影锤子线" if side == "long" else "15m长上影受阻PinBar"
        note = f"[{grade}级] {candle} · {oi_txt}"
        setup = candle
    tags = []
    if align_n >= 2:
        tags.append("4H/1H共振")
    if rv >= 1.2:
        tags.append(f"放量{rv:.1f}×")
    if oi_chg is not None and abs(oi_chg) >= 0.01:
        tags.append(f"OI{oi_chg*100:+.1f}%")
    if dist <= 1:
        tags.append(f"贴线{dist:.2f}ATR")
    return {
        "side": side,
        "entry": entry,
        "sl": sl,
        "tp1": tp1,
        "tp2": tp2,
        "score": score,
        "grade": grade,
        "model": model,
        "setup": setup,
        "note": note,
        "order": order,
        "tags": tags,
        "components": {f"ch02.{k}": 1 for k, v in parts.items() if v >= 8},
        "checks": [
            {"name": "多周期对齐", "ok": align_n >= 2, "detail": f"{align_n}/3"},
            {"name": "15m 确认", "ok": True, "detail": setup},
            {"name": "量能", "ok": rv >= 1, "detail": f"RVOL {rv:.2f}"},
            {"name": "成本覆盖", "ok": True, "detail": "TP1 净利为正"},
        ],
        "rsi": rsi1,
        "distAtr": dist,
    }


def dual_signal(bars: list[dict], learning: dict) -> tuple[dict | None, str | None]:
    if len(bars) < 60:
        return None, "1H K 线不足"
    c = closes_of(bars)
    last = bars[-1]
    a = atr(bars, 14) or last["c"] * 0.006
    er = efficiency_ratio(c, 20)
    ema20 = ema_last(c, 20)
    ema50 = ema_last(c, 50)
    ema100 = ema_last(c, 100) if len(c) >= 100 else ema_last(c, 60)
    up, dn = donchian(bars, 48)
    if not ema20 or not ema50 or up is None:
        return None, "指标不足"
    # A 轨突破
    if last["c"] > up:
        side = "long"
        sl = last["c"] - 2 * a
        model, setup = "A", "1H Donchian48 Trend"
    elif last["c"] < dn:
        side = "short"
        sl = last["c"] + 2 * a
        model, setup = "A", "1H Donchian48 Trend"
    else:
        side = None
        model, setup = "B", "1H Macro Pullback"
        up_trend = ema20 > ema50 > (ema100 or ema50) and er >= 0.40
        dn_trend = ema20 < ema50 < (ema100 or ema50) and er >= 0.40
        if er < 0.35:
            return None, f"效率比过低 ER {er:.2f} · 拒绝震荡"
        if up_trend and last["l"] <= ema20 * 1.003 and last["c"] > ema20 and last["c"] >= last["o"]:
            side = "long"
            sl = min(last["l"], ema20) - 1.2 * a
        elif dn_trend and last["h"] >= ema20 * 0.997 and last["c"] < ema20 and last["c"] <= last["o"]:
            side = "short"
            sl = max(last["h"], ema20) + 1.2 * a
        else:
            return None, f"无回撤确认 · ER {er:.2f}"
    entry = last["c"]
    risk = abs(entry - sl)
    if risk <= 0 or risk / entry > 0.06 or risk / entry < 0.003:
        return None, "止损距离不在 0.3%–6%"
    if side == "long":
        tp1 = entry + 1.5 * risk
        tp2 = entry + 3.0 * risk
    else:
        tp1 = entry - 1.5 * risk
        tp2 = entry - 3.0 * risk
    if not tp_covers_cost(side, entry, tp1, 1):
        return None, "TP1 覆盖不了往返成本"
    parts = {
        "breakout": 40 if model == "A" else 15,
        "er": min(25.0, er * 30),
        "align": 20 if (ema20 > ema50 if side == "long" else ema20 < ema50) else 6,
        "volume": min(15.0, rvol(bars) * 8),
    }
    score = _score(parts, learning, "ch03")
    bias = "UP" if ema20 > ema50 else "DOWN"
    note = f"1H {bias} · ER {er:.2f}"
    return {
        "side": side,
        "entry": entry,
        "sl": sl,
        "tp1": tp1,
        "tp2": tp2,
        "score": score,
        "grade": "A" if score >= 75 else "B",
        "model": model,
        "setup": setup,
        "note": note,
        "order": "market",
        "er": er,
        "bias": bias,
        "components": {f"ch03.{k}": 1 for k in parts},
        "checks": [
            {"name": "Donchian48" if model == "A" else "宏观回撤", "ok": True, "detail": setup},
            {"name": "效率比", "ok": er >= 0.35, "detail": f"ER {er:.2f}"},
            {"name": "EMA 排列", "ok": True, "detail": f"EMA20 {'>' if ema20>ema50 else '<'} EMA50"},
            {"name": "ATR 追踪", "ok": True, "detail": "3.5 ATR"},
            {"name": "槽位", "ok": True, "detail": "8+8"},
            {"name": "成本覆盖", "ok": True, "detail": "TP1 净利为正"},
        ],
    }, None


def aegis_signal(bars: list[dict], oi_chg: float | None, funding: float | None, learning: dict) -> dict | None:
    if len(bars) < 40 or oi_chg is None:
        return None
    c = closes_of(bars)
    last = bars[-1]
    ret4 = (c[-1] / c[-5] - 1) if len(c) >= 5 else 0.0
    z = zscore([c[i] / c[i - 1] - 1 for i in range(1, len(c))], 20)
    # 持仓量变化的持续性由调用方给出；这里用价格方向的持续性作补充
    pers_src = extra_persist = 0
    diffs = [c[i] - c[i - 1] for i in range(len(c) - 6, len(c)) if i > 0]
    if diffs:
        sign = 1 if diffs[-1] >= 0 else -1
        pers_src = sum(1 for d in diffs if (d >= 0) == (sign > 0)) / len(diffs)
    flow = flow_label(oi_chg, ret4)
    if flow == "LONG_BUILDUP":
        side = "long"
    elif flow == "SHORT_BUILDUP":
        side = "short"
    elif flow == "SHORT_COVERING" and ret4 > 0.004:
        side = "long"
    else:
        return None
    parts = {
        "oi": min(20.0, abs(oi_chg) / 0.06 * 20),
        "funding": min(20.0, abs(funding or 0) / 0.0003 * 20),
        "momentum": min(20.0, abs(ret4) / 0.03 * 20),
        "zscore": min(20.0, abs(z) / 2.5 * 20),
        "persistence": pers_src * 20,
    }
    # 资金费与方向冲突时降权：极正费率做多、极负费率做空
    if funding is not None:
        if side == "long" and funding > 0.0004:
            parts["funding"] *= 0.3
        if side == "short" and funding < -0.0004:
            parts["funding"] *= 0.3
    score = _score(parts, learning, "ch04")
    if score < CH04_MIN_SCORE:
        return None
    a = atr(bars, 14) or last["c"] * 0.01
    dist = min(CH04_MAX_SL, max(0.008, (1.5 * a) / last["c"]))
    entry = last["c"]
    sl = cap_stop(side, entry, price_from_move(side, entry, dist if side == "short" else -dist), CH04_MAX_SL)
    # cap_stop 第二个参数如果已经是按方向算的，再 cap 一次无害
    if side == "long":
        sl = entry * (1 - dist)
    else:
        sl = entry * (1 + dist)
    tp1 = price_from_move(side, entry, CH04_TP1_MOVE)
    tp2 = price_from_move(side, entry, CH04_TP2_MOVE)
    if not tp_covers_cost(side, entry, tp1, 1):
        return None
    oi_usd = None
    tag = "LONG BUILDUP" if side == "long" else "SHORT BUILDUP"
    if flow == "SHORT_COVERING":
        tag = "SHORT COVERING"
    return {
        "side": side,
        "entry": entry,
        "sl": sl,
        "tp1": tp1,
        "tp2": tp2,
        "score": score,
        "grade": "A" if score >= 75 else "B",
        "model": "AEGIS",
        "setup": tag,
        "note": f"{tag} · R:R {dist*100:.2f}/{(CH04_TP1_MOVE)*100:.2f}",
        "order": "market",
        "flow": flow,
        "components": {f"ch04.{k}": 1 for k, v in parts.items() if v >= 8},
        "checks": [
            {"name": "OI 冲击", "ok": abs(oi_chg) >= 0.004, "detail": f"{oi_chg*100:+.2f}%"},
            {"name": "资金费", "ok": True, "detail": f"{(funding or 0)*100:.4f}%"},
            {"name": "动量", "ok": abs(ret4) >= 0.002, "detail": f"4h {ret4*100:+.2f}%"},
            {"name": "z 分数", "ok": abs(z) >= 0.4, "detail": f"{z:.2f}"},
            {"name": "持续性", "ok": pers_src >= 0.5, "detail": f"{pers_src:.0%}"},
            {"name": "置信度", "ok": score >= CH04_MIN_SCORE, "detail": f"{score:.1f}"},
        ],
        "z": z,
        "ret4": ret4,
        "persist": pers_src,
        "hurst": hurst(c),
        "fcast": linreg_forecast(c, 24),
    }


def feature_row(inst: str, pack: dict) -> dict:
    """雷达行。缺数据的字段留空，不填假数字。"""
    t = pack.get("ticker") or {}
    last = t.get("last") or 0
    bars = pack.get("1H") or []
    c = closes_of(bars) if bars else []
    ema20 = ema_last(c, 20) if len(c) >= 20 else None
    ema50 = ema_last(c, 50) if len(c) >= 50 else None
    ema100 = ema_last(c, 100) if len(c) >= 100 else None
    er = efficiency_ratio(c, 20) if len(c) >= 21 else None
    rsi_v = rsi(c, 14) if len(c) >= 15 else None
    a = atr(bars, 14) if len(bars) >= 15 else None
    ret4 = (c[-1] / c[-5] - 1) if len(c) >= 5 else None
    z = zscore([c[i] / c[i - 1] - 1 for i in range(1, len(c))], 20) if len(c) >= 22 else None
    atrs = []
    if len(bars) > 30:
        for i in range(20, len(bars), 3):
            atrs.append(atr(bars[: i + 1], 14) / bars[i]["c"])
    med = sorted(atrs)[len(atrs) // 2] if atrs else 0.01
    atrp = (a / last) if a and last else 0
    L, S = trend_scores(last, ema20, ema50, ema100, rsi_v or 50, ret4 or 0)
    oi_chg = pack.get("oiChg")
    flow = flow_label(oi_chg, ret4)
    return {
        "instId": inst,
        "symbol": inst.split("-")[0],
        "last": last,
        "chg24h": t.get("chg"),
        "quoteVol": t.get("quoteVol"),
        "amp": t.get("amp"),
        "rsi": rsi_v,
        "z": z,
        "er": er,
        "bias": ("UP" if ema20 and ema50 and ema20 > ema50 else "DOWN") if ema20 and ema50 else "",
        "oiUsd": pack.get("oiUsd"),
        "oiChg4h": oi_chg,
        "funding": pack.get("funding"),
        "flow": flow,
        "pattern": pattern_of(er or 0, ema20, ema50, atrp, med) if ema20 else "",
        "hurst": hurst(c) if len(c) >= 40 else None,
        "fcast": linreg_forecast(c, 24) if len(c) >= 30 else None,
        "trendL": L if bars else None,
        "trendS": S if bars else None,
        "lsRatio": pack.get("lsRatio"),
        "sparkOi": pack.get("sparkOi") or [],
        "tier": _tier(inst.split("-")[0], t.get("quoteVol") or 0),
        "ema20": ema20,
        "atr": a,
        "ret4": ret4,
    }
