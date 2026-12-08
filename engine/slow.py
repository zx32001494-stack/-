"""CH-02 慢趋势。日线三条均线定方向，4 小时回踩顺着做，日线自己也可以在方向刚对齐时进。

横盘不做。ADX 太低不做。止损优先用 ATR，但必须在回踩极值外面，并且落在 1%–3.8%。
ATR 放不进这个区间时改用回踩极值；极值太窄、太宽，或 2 倍空间盖不住 6 倍单边成本，就跳过。
"""

from __future__ import annotations

import engine.config as cfg
from .config import COST_RATE
from .indicators import ema_series

TF_4H = 4 * 60 * 60 * 1000
TF_1D = 24 * 60 * 60 * 1000
# 50% 保证金、2% 风险时，止损宽过 4% 就连 1 倍都开不出。留一点余量。
_SLOW_MAX = 0.038
_SLOW_MIN = 0.010


def adx_series(bars: list[dict], n: int = 14) -> list[float]:
    """Wilder ADX，和 K 线等长。预热不够的位置是 0。"""
    count = len(bars)
    out = [0.0] * count
    if count < n * 2 + 2:
        return out
    trs = [0.0] * count
    plus = [0.0] * count
    minus = [0.0] * count
    for i in range(1, count):
        up = bars[i]["h"] - bars[i - 1]["h"]
        down = bars[i - 1]["l"] - bars[i]["l"]
        plus[i] = up if up > down and up > 0 else 0.0
        minus[i] = down if down > up and down > 0 else 0.0
        prev = bars[i - 1]["c"]
        trs[i] = max(bars[i]["h"] - bars[i]["l"], abs(bars[i]["h"] - prev), abs(bars[i]["l"] - prev))

    def wilder(src: list[float]) -> list[float]:
        sm = [0.0] * count
        seed = sum(src[1 : n + 1]) / n
        sm[n] = seed
        for i in range(n + 1, count):
            sm[i] = sm[i - 1] - (sm[i - 1] / n) + src[i]
        return sm

    tr_s = wilder(trs)
    p_s = wilder(plus)
    m_s = wilder(minus)
    dx = [0.0] * count
    for i in range(n, count):
        if tr_s[i] <= 0:
            continue
        pdi = 100.0 * p_s[i] / tr_s[i]
        mdi = 100.0 * m_s[i] / tr_s[i]
        denom = pdi + mdi
        dx[i] = 100.0 * abs(pdi - mdi) / denom if denom else 0.0
    start = n * 2
    if start >= count:
        return out
    seed = sum(dx[n:start]) / n
    out[start - 1] = seed
    for i in range(start, count):
        out[i] = (out[i - 1] * (n - 1) + dx[i]) / n
    return out


def _stack(fast: float, mid: float, slow: float, close: float) -> int:
    if fast > mid > slow and close > fast:
        return 1
    if fast < mid < slow and close < fast:
        return -1
    return 0


def _atr(bars: list[dict], n: int = 14) -> list[float]:
    out = [0.0] * len(bars)
    if len(bars) < n + 1:
        return out
    trs = [0.0]
    for i in range(1, len(bars)):
        prev = bars[i - 1]["c"]
        trs.append(max(bars[i]["h"] - bars[i]["l"], abs(bars[i]["h"] - prev), abs(bars[i]["l"] - prev)))
    acc = sum(trs[1 : n + 1])
    out[n] = acc / n
    for i in range(n + 1, len(bars)):
        acc += trs[i] - trs[i - n]
        out[i] = acc / n
    return out


def _fits(entry: float, sl: float) -> bool:
    """距离在 1%–3.8%，并且 2 倍止损空间盖住 6 倍单边成本。"""
    dist = abs(entry - sl) / entry
    if dist < _SLOW_MIN - 1e-12 or dist > _SLOW_MAX + 1e-12:
        return False
    return 2.0 * dist > 6.0 * COST_RATE


def _stop(side: str, entry: float, extreme: float, atr: float, mult: float) -> float | None:
    """ATR 在回踩极值外侧且放得进风险带就用它。否则改用极值，极值不合格就放弃。"""
    if atr <= 0 or entry <= 0 or extreme <= 0:
        return None
    if side == "long":
        if extreme > entry:
            return None
        atr_sl = entry - mult * atr
        if atr_sl < extreme and _fits(entry, atr_sl):
            return atr_sl
        if extreme < entry and _fits(entry, extreme):
            return extreme
        return None
    if entry > extreme:
        return None
    atr_sl = entry + mult * atr
    if atr_sl > extreme and _fits(entry, atr_sl):
        return atr_sl
    if extreme > entry and _fits(entry, extreme):
        return extreme
    return None


def _pack(side: str, entry: float, sl: float, atr_mult: float, kind: str) -> dict:
    risk = abs(entry - sl)
    if side == "long":
        tp1, tp2 = entry + 2 * risk, entry + 4 * risk
    else:
        tp1, tp2 = entry - 2 * risk, entry - 4 * risk
    zh = "上涨" if side == "long" else "下跌"
    name = "4H回踩" if kind == "4h" else "日线趋势"
    return {
        "side": side,
        "entry": entry,
        "sl": sl,
        "tp1": tp1,
        "tp2": tp2,
        "order": "market",
        "model": "SLOW",
        "grade": "A",
        "score": 70,
        "setup": f"{name}·顺势{zh}",
        "note": f"止损 {abs(entry - sl) / entry * 100:.2f}%",
        "exitMode": "slow",
        "atrMult": atr_mult,
        "components": {"ch02.slow": 1, "ch02.trend": 1},
    }


def build_4h_rows(bars4h: list[dict], bars1d: list[dict], fast: int, mid: int, slow: int) -> list[dict]:
    """每根已收盘的 4 小时一行。日线只用已经收盘的。"""
    if len(bars4h) < 80 or len(bars1d) < slow + 5:
        return []
    closes = [b["c"] for b in bars1d]
    ef, em, es = ema_series(closes, fast), ema_series(closes, mid), ema_series(closes, slow)
    e4 = ema_series([b["c"] for b in bars4h], 20)
    atr4 = _atr(bars4h, 14)
    adx4 = adx_series(bars4h, 14)
    out = []
    p = 0
    for i, bar in enumerate(bars4h):
        close_ts = bar["ts"] + TF_4H
        while p < len(bars1d) and bars1d[p]["ts"] + TF_1D <= close_ts:
            p += 1
        i_d = p - 1
        if i_d < slow or i < 40 or atr4[i] <= 0 or adx4[i] <= 0:
            continue
        trend = _stack(ef[i_d], em[i_d], es[i_d], bars1d[i_d]["c"])
        slope = ef[i_d] - ef[i_d - 3]
        out.append(
            {
                "ts": bar["ts"],
                "close_ts": close_ts,
                "o": bar["o"],
                "h": bar["h"],
                "l": bar["l"],
                "c": bar["c"],
                "atr": atr4[i],
                "ema": e4[i],
                "adx": adx4[i],
                "trend": trend,
                "slope": slope,
            }
        )
    return out


def build_1d_rows(bars1d: list[dict], fast: int, mid: int, slow: int) -> list[dict]:
    if len(bars1d) < slow + 20:
        return []
    closes = [b["c"] for b in bars1d]
    ef, em, es = ema_series(closes, fast), ema_series(closes, mid), ema_series(closes, slow)
    atrs = _atr(bars1d, 14)
    adx = adx_series(bars1d, 14)
    out = []
    for i, bar in enumerate(bars1d):
        if i < slow or atrs[i] <= 0 or adx[i] <= 0:
            continue
        trend = _stack(ef[i], em[i], es[i], bar["c"])
        prev = _stack(ef[i - 1], em[i - 1], es[i - 1], bars1d[i - 1]["c"])
        out.append(
            {
                "ts": bar["ts"],
                "close_ts": bar["ts"] + TF_1D,
                "o": bar["o"],
                "h": bar["h"],
                "l": bar["l"],
                "c": bar["c"],
                "prev_c": bars1d[i - 1]["c"],
                "atr": atrs[i],
                "ema": ef[i],
                "adx": adx[i],
                "trend": trend,
                "prev_trend": prev,
                "slope": ef[i] - ef[i - 3],
            }
        )
    return out


def slow_4h_signal(
    row: dict,
    *,
    adx_min: float | None = None,
    atr_mult: float | None = None,
) -> tuple[dict | None, str]:
    """日线同向时，4 小时回踩均线后收回。"""
    if not row:
        return None, "指标不足"
    adx_min = cfg.CH02_SLOW_ADX if adx_min is None else float(adx_min)
    atr_mult = cfg.CH02_SLOW_ATR if atr_mult is None else float(atr_mult)
    trend = int(row.get("trend") or 0)
    if trend == 0:
        return None, "趋势不明"
    if float(row.get("adx") or 0) < adx_min:
        return None, "趋势太弱"
    slope = float(row.get("slope") or 0)
    if trend > 0 and slope <= 0:
        return None, "均线没有往上"
    if trend < 0 and slope >= 0:
        return None, "均线没有往下"
    c, o, h, l = float(row["c"]), float(row["o"]), float(row["h"]), float(row["l"])
    ema, atr = float(row["ema"]), float(row["atr"])
    side = "long" if trend > 0 else "short"
    if side == "long":
        touched = l <= ema * 1.001
        resumed = c > ema and c >= o
        stretched = c > ema + atr
    else:
        touched = h >= ema * 0.999
        resumed = c < ema and c <= o
        stretched = c < ema - atr
    if not touched:
        return None, "没有回踩"
    if not resumed or stretched:
        return None, "回踩没有收回"
    sl = _stop(side, c, l if side == "long" else h, atr, atr_mult)
    if sl is None:
        return None, "止损放不进风险上限"
    return _pack(side, c, sl, atr_mult, "4h"), ""


def slow_1d_signal(
    row: dict,
    *,
    adx_min: float | None = None,
    atr_mult: float | None = None,
) -> tuple[dict | None, str]:
    """日线三条均线刚对齐，或者回踩快线后收回。"""
    if not row:
        return None, "指标不足"
    adx_min = cfg.CH02_SLOW_ADX if adx_min is None else float(adx_min)
    atr_mult = cfg.CH02_SLOW_ATR if atr_mult is None else float(atr_mult)
    trend = int(row.get("trend") or 0)
    prev = int(row.get("prev_trend") or 0)
    if trend == 0:
        return None, "趋势不明"
    if float(row.get("adx") or 0) < adx_min:
        return None, "趋势太弱"
    slope = float(row.get("slope") or 0)
    if trend > 0 and slope <= 0:
        return None, "均线没有往上"
    if trend < 0 and slope >= 0:
        return None, "均线没有往下"
    fresh = prev != trend
    c, o, h, l = float(row["c"]), float(row["o"]), float(row["h"]), float(row["l"])
    ema, atr = float(row["ema"]), float(row["atr"])
    prev_c = float(row.get("prev_c") or c)
    side = "long" if trend > 0 else "short"
    if side == "long":
        pull = prev_c <= ema and l <= ema * 1.001 and c > ema and c >= o and not fresh
    else:
        pull = prev_c >= ema and h >= ema * 0.999 and c < ema and c <= o and not fresh
    if not fresh and not pull:
        return None, "没有新的对齐或回踩"
    sl = _stop(side, c, l if side == "long" else h, atr, atr_mult)
    if sl is None:
        return None, "止损放不进风险上限"
    return _pack(side, c, sl, atr_mult, "1d"), ""


def slow_limit(sig: dict, row: dict) -> dict | None:
    """敏感性：挂在被回踩的均线上，不在收盘追。"""
    if not sig or not row:
        return None
    level = float(row.get("ema") or 0)
    c = float(row["c"])
    atr = float(row["atr"])
    side = sig["side"]
    mult = float(sig.get("atrMult") or cfg.CH02_SLOW_ATR)
    if level <= 0 or atr <= 0:
        return None
    if side == "long" and not (float(row["l"]) < level < c):
        return None
    if side == "short" and not (c < level < float(row["h"])):
        return None
    sl = _stop(side, level, float(row["l"] if side == "long" else row["h"]), atr, mult)
    if sl is None:
        return None
    out = _pack(side, level, sl, mult, "4h" if "4H" in sig.get("setup", "") else "1d")
    out["order"] = "limit"
    out["postOnly"] = True
    out["note"] = f"回踩均线 · 止损 {abs(level - sl) / level * 100:.2f}%"
    return out
