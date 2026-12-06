"""新鲜突破、V 型收回、还没走完的动量。

只在结构止损放得进风控、TP1 盖住往返成本、并且价格还贴着触发位时才给信号。
已经拉完的尖刺会被看一眼然后拒绝，不会为了多开几单把门槛放宽。
"""

from __future__ import annotations

from .filters import MAX_STOP_PCT, MIN_STOP_PCT, geometry_ok, stop_pct
from .indicators import efficiency_ratio
from .universe import LIQ_FLOOR

# 突破收盘最多离开被突破的位置这么远。再远就是在追已经走完的那一段。
BREAK_MAX_EXT_ATR = 0.75
BREAK_MAX_EXT_PCT = 0.012
BREAK_RVOL_MIN = 1.35
# 这根 K 线自己的振幅超过这个比例，当作尖刺，不在收盘价追。
BAR_RANGE_MAX = 0.06
# 8 小时已经走出这么多，新鲜突破的空间基本没了。
BREAK_MAX_RUN = 0.08
# V 型：先要有一段足够大的单边，收回来的比例落在早段，不能等它走完。
V_MIN_LEG = 0.045
V_MIN_RETRACE = 0.18
V_MAX_RETRACE = 0.45
V_RVOL_MIN = 1.25
V_FRESH_BARS = 3
# 动量延续：8 小时涨跌落在这一段里，并且价格还靠着 15m EMA。
MOM_MIN = 0.03
MOM_MAX = 0.07
MOM_RVOL_MIN = 1.20
MOM_ER_MIN = 0.40
MOM_MAX_ATR = 1.0
TP1_R = 1.05
TP2_R = 2.1
LEG = 32

NO_STRUCTURE = "没有这个结构"
GENERIC = "没有新鲜突破、V型收回或未走完的动量"


def leg_features(bars: list[dict], i: int) -> dict:
    """给已经收盘的 15m 补上突破 / V 型 / 动量要用的窗口。"""
    out = {
        "run8": 0.0,
        "er8": 0.0,
        "drop": 0.0,
        "rip": 0.0,
        "retrace_up": 0.0,
        "retrace_dn": 0.0,
        "bars_since_low": 99,
        "bars_since_high": 99,
        "swing_low": None,
        "swing_high": None,
        "origin_high": None,
        "origin_low": None,
        "prev_h": None,
        "prev_l": None,
        "prev_c": None,
    }
    if i <= 0 or i >= len(bars):
        return out
    prev = bars[i - 1]
    out["prev_h"] = prev["h"]
    out["prev_l"] = prev["l"]
    out["prev_c"] = prev["c"]
    start = i - LEG
    if start < 0:
        return out
    window = bars[start : i + 1]
    base = bars[start]["c"]
    if base:
        out["run8"] = bars[i]["c"] / base - 1.0
    closes = [b["c"] for b in window]
    out["er8"] = efficiency_ratio(closes, 16) if len(closes) > 16 else 0.0
    j_lo = min(range(len(window)), key=lambda k: window[k]["l"])
    j_hi = max(range(len(window)), key=lambda k: window[k]["h"])
    swing_low = window[j_lo]["l"]
    swing_high = window[j_hi]["h"]
    origin_hi = max(b["h"] for b in (window[:j_lo] or window[:1]))
    origin_lo = min(b["l"] for b in (window[:j_hi] or window[:1]))
    span_up = origin_hi - swing_low
    span_dn = swing_high - origin_lo
    close = bars[i]["c"]
    out.update(
        {
            "drop": (origin_hi - swing_low) / origin_hi if origin_hi else 0.0,
            "rip": (swing_high - origin_lo) / origin_lo if origin_lo else 0.0,
            "retrace_up": (close - swing_low) / span_up if span_up > 0 else 0.0,
            "retrace_dn": (swing_high - close) / span_dn if span_dn > 0 else 0.0,
            "bars_since_low": (len(window) - 1) - j_lo,
            "bars_since_high": (len(window) - 1) - j_hi,
            "swing_low": swing_low,
            "swing_high": swing_high,
            "origin_high": origin_hi,
            "origin_low": origin_lo,
        }
    )
    return out


def _levels(side: str, entry: float, risk: float) -> tuple[float, float]:
    if side == "long":
        return entry + TP1_R * risk, entry + TP2_R * risk
    return entry - TP1_R * risk, entry - TP2_R * risk


def _geometry_reason(side: str, entry: float, sl: float, tp1: float) -> str:
    dist = stop_pct(entry, sl)
    if dist < MIN_STOP_PCT:
        return "止损太近，盖不住成本"
    if dist > MAX_STOP_PCT:
        return "止损太宽，一笔打穿风控，不做"
    if not geometry_ok(side, entry, sl, tp1):
        return "止盈盖不住往返成本"
    return ""


def _signal(f: dict, side: str, sl: float, kind: str, setup: str, note: str, score: float) -> dict | None:
    entry = f["c"]
    risk = abs(entry - sl)
    if risk <= 0:
        return None
    tp1, tp2 = _levels(side, entry, risk)
    if _geometry_reason(side, entry, sl, tp1):
        return None
    channel = "ch03" if kind == "breakout" else "ch02"
    return {
        "side": side,
        "entry": entry,
        "sl": sl,
        "tp1": tp1,
        "tp2": tp2,
        "order": "market",
        "model": "IMPULSE",
        "impulse": kind,
        "grade": "A" if score >= 72 else "B",
        "score": score,
        "setup": setup,
        "note": note,
        "components": {f"{channel}.impulse": 1, f"{channel}.{kind}": 1},
        "checks": [
            {"name": "流动性", "ok": True, "detail": "24h 成交额过门槛"},
            {"name": "没有追价", "ok": True, "detail": note},
            {"name": "量能", "ok": True, "detail": f"RVOL {f.get('rvol') or 0:.2f}"},
            {"name": "成本倍数", "ok": True, "detail": "含吃单和滑点，TP1 ≥ 3×往返成本"},
        ],
    }


def _bar(f: dict):
    o, h, l, c = f.get("o"), f.get("h"), f.get("l"), f.get("c")
    if None in (o, h, l, c) or c is None or c <= 0:
        return None
    rng = h - l
    if rng <= 0:
        return None
    body = abs(c - o)
    return {
        "o": o,
        "h": h,
        "l": l,
        "c": c,
        "rng": rng,
        "body_frac": body / rng,
        "bar_pos": (c - l) / rng,
        "wide": rng / c > BAR_RANGE_MAX,
    }


def _try_breakout(f: dict) -> tuple[dict | None, str]:
    bar = _bar(f)
    atr = f.get("atr") or 0
    ph, pl = f.get("prior_high"), f.get("prior_low")
    if not bar or atr <= 0 or ph is None or pl is None:
        return None, NO_STRUCTURE
    c = bar["c"]
    rvol = f.get("rvol") or 0
    run8 = f.get("run8") or 0
    if c > ph and c >= bar["o"]:
        side = "long"
        ext = c - ph
        level = ph
        run_late = run8 > BREAK_MAX_RUN
    elif c < pl and c <= bar["o"]:
        side = "short"
        ext = pl - c
        level = pl
        run_late = run8 < -BREAK_MAX_RUN
    else:
        return None, NO_STRUCTURE
    if level <= 0:
        return None, NO_STRUCTURE
    if ext / atr > BREAK_MAX_EXT_ATR or ext / level > BREAK_MAX_EXT_PCT or run_late:
        return None, "突破已经走远，不追"
    if bar["wide"]:
        return None, "K线振幅过大，不追已完成的尖刺"
    strong = bar["body_frac"] >= 0.40 and (bar["bar_pos"] >= 0.62 if side == "long" else bar["bar_pos"] <= 0.38)
    if not strong:
        return None, "收盘不够强"
    if rvol < BREAK_RVOL_MIN:
        return None, "量能不够"
    sl = (min(bar["l"], ph) - 0.15 * atr) if side == "long" else (max(bar["h"], pl) + 0.15 * atr)
    why = _geometry_reason(side, c, sl, _levels(side, c, abs(c - sl))[0] if abs(c - sl) else c)
    if why:
        return None, why
    sig = _signal(
        f,
        side,
        sl,
        "breakout",
        "15m 新鲜突破",
        f"收盘刚过 {('前高' if side == 'long' else '前低')} · 偏离 {ext / atr:.2f}ATR",
        72,
    )
    if not sig:
        return None, "止损距离或成本不够"
    return sig, ""


def _try_v(f: dict) -> tuple[dict | None, str]:
    bar = _bar(f)
    atr = f.get("atr") or 0
    if not bar or atr <= 0:
        return None, NO_STRUCTURE
    drop = f.get("drop") or 0
    rip = f.get("rip") or 0
    if drop < V_MIN_LEG and rip < V_MIN_LEG:
        return None, NO_STRUCTURE
    if drop >= rip and drop >= V_MIN_LEG:
        side = "long"
        retrace = f.get("retrace_up") or 0
        fresh = (f.get("bars_since_low") or 99) <= V_FRESH_BARS
        extreme = f.get("swing_low")
    elif rip >= V_MIN_LEG:
        side = "short"
        retrace = f.get("retrace_dn") or 0
        fresh = (f.get("bars_since_high") or 99) <= V_FRESH_BARS
        extreme = f.get("swing_high")
    else:
        return None, NO_STRUCTURE
    if not fresh or extreme is None:
        return None, NO_STRUCTURE
    if retrace > V_MAX_RETRACE:
        return None, "反转已经走完，不追"
    if retrace < V_MIN_RETRACE:
        return None, NO_STRUCTURE
    if bar["wide"]:
        return None, "K线振幅过大，不追已完成的尖刺"
    since = f.get("bars_since_low") if side == "long" else f.get("bars_since_high")
    prev_x = f.get("prev_h") if side == "long" else f.get("prev_l")
    confirmed = bar["body_frac"] >= 0.35 and (bar["bar_pos"] >= 0.60 if side == "long" else bar["bar_pos"] <= 0.40)
    confirmed = confirmed and bar["c"] >= bar["o"] if side == "long" else confirmed and bar["c"] <= bar["o"]
    if since and since > 0:
        if prev_x is None or (bar["c"] <= prev_x if side == "long" else bar["c"] >= prev_x):
            confirmed = False
    if not confirmed:
        return None, "收回还没确认"
    if (f.get("rvol") or 0) < V_RVOL_MIN:
        return None, "量能不够"
    sl = (extreme - 0.15 * atr) if side == "long" else (extreme + 0.15 * atr)
    why = _geometry_reason(side, bar["c"], sl, _levels(side, bar["c"], abs(bar["c"] - sl))[0])
    if why:
        return None, why
    sig = _signal(
        f,
        side,
        sl,
        "v_reversal",
        "V 型收回",
        f"收回 {retrace:.0%} · 还在早段",
        70,
    )
    if not sig:
        return None, "止损距离或成本不够"
    return sig, ""


def _try_momentum(f: dict) -> tuple[dict | None, str]:
    bar = _bar(f)
    atr = f.get("atr") or 0
    ema = f.get("ema20_15")
    if not bar or atr <= 0 or not ema:
        return None, NO_STRUCTURE
    run8 = f.get("run8") or 0
    ph, pl = f.get("prior_high"), f.get("prior_low")
    if run8 >= MOM_MIN:
        side = "long"
        late = run8 > MOM_MAX
        broke = ph is not None and bar["c"] > ph
    elif run8 <= -MOM_MIN:
        side = "short"
        late = run8 < -MOM_MAX
        broke = pl is not None and bar["c"] < pl
    else:
        return None, NO_STRUCTURE
    if broke:
        return None, NO_STRUCTURE
    if late:
        return None, "动量已经走远，不追"
    if (f.get("er8") or 0) < MOM_ER_MIN:
        return None, NO_STRUCTURE
    dist_atr = abs(bar["c"] - ema) / atr
    if dist_atr > MOM_MAX_ATR:
        return None, "动量已经走远，不追"
    if side == "long":
        touched = bar["l"] <= ema * 1.004 and bar["c"] > ema and bar["c"] >= bar["o"] and bar["bar_pos"] >= 0.55
        sl = min(bar["l"], ema) - 0.20 * atr
    else:
        touched = bar["h"] >= ema * 0.996 and bar["c"] < ema and bar["c"] <= bar["o"] and bar["bar_pos"] <= 0.45
        sl = max(bar["h"], ema) + 0.20 * atr
    if not touched:
        return None, NO_STRUCTURE
    if bar["wide"]:
        return None, "K线振幅过大，不追已完成的尖刺"
    if (f.get("rvol") or 0) < MOM_RVOL_MIN:
        return None, "量能不够"
    why = _geometry_reason(side, bar["c"], sl, _levels(side, bar["c"], abs(bar["c"] - sl))[0])
    if why:
        return None, why
    sig = _signal(
        f,
        side,
        sl,
        "momentum",
        "动量延续",
        f"8h {run8 * 100:+.1f}% · 贴着 EMA",
        68,
    )
    if not sig:
        return None, "止损距离或成本不够"
    return sig, ""


_KINDS = {
    "breakout": _try_breakout,
    "v_reversal": _try_v,
    "momentum": _try_momentum,
}


def judge_impulse(f: dict | None, allow: tuple[str, ...] = ("v_reversal", "breakout", "momentum")) -> dict:
    """返回这根 K 线被看过之后的结论。take 为假时 reason 说明为什么不做。"""
    if not f:
        return _judged(None, False, "K线不足", None)
    quote = f.get("quoteVol")
    if quote is not None and float(quote) < LIQ_FLOOR:
        return _judged(None, False, "流动性不足", None)
    rejects: list[str] = []
    for kind in allow:
        fn = _KINDS.get(kind)
        if not fn:
            continue
        sig, reason = fn(f)
        if sig:
            return _judged(kind, True, "", sig)
        if reason:
            rejects.append(reason)
    return _judged(None, False, _pick(rejects), None)


def decide_impulse(f: dict | None, allow: tuple[str, ...] = ("v_reversal", "breakout", "momentum")) -> dict | None:
    return judge_impulse(f, allow=allow)["signal"]


def _judged(kind: str | None, take: bool, reason: str, signal: dict | None) -> dict:
    return {"kind": kind, "take": take, "reason": reason, "signal": signal}


def _pick(rejects: list[str]) -> str:
    real = [r for r in rejects if r and r != NO_STRUCTURE]
    for key in ("不追", "止损", "成本", "量能", "收盘", "流动性", "振幅", "收回"):
        for reason in real:
            if key in reason:
                return reason
    if real:
        return real[0]
    return GENERIC
