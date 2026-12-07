"""CH-02 的 1 小时突破。只顺 4 小时均线，横盘不做。

4 小时用 10/20/50 三条指数均线。慢线要 50 根 4 小时，实盘每次取 300 根就够。
1 小时收盘突破前 N 根的高低点才开。止损是 ATR 和这根 K 线极值里更远的那个。
"""

from __future__ import annotations

import engine.config as cfg
from .filters import MAX_STOP_PCT, MIN_STOP_PCT, geometry_ok, stop_pct
from .indicators import ema_series

TF_1H = 60 * 60 * 1000
TF_4H = 4 * TF_1H
_EMA = (10, 20, 50)


def _trend(fast: float, mid: float, slow: float, close: float) -> int:
    if fast > mid > slow and close > fast:
        return 1
    if fast < mid < slow and close < fast:
        return -1
    return 0


def _rolling_atr(bars: list[dict], n: int = 14) -> list[float]:
    out = [0.0] * len(bars)
    if len(bars) < 2:
        return out
    trs = [0.0]
    for i in range(1, len(bars)):
        prev = bars[i - 1]["c"]
        trs.append(max(bars[i]["h"] - bars[i]["l"], abs(bars[i]["h"] - prev), abs(bars[i]["l"] - prev)))
    acc = 0.0
    for i, tr in enumerate(trs):
        acc += tr
        if i >= n:
            acc -= trs[i - n]
        if i >= n:
            out[i] = acc / n
    return out


def _donchian(bars: list[dict], n: int) -> tuple[list, list]:
    hi, lo = [], []
    for i in range(len(bars)):
        w = bars[max(0, i - n) : i]
        if len(w) < n:
            hi.append(None)
            lo.append(None)
        else:
            hi.append(max(b["h"] for b in w))
            lo.append(min(b["l"] for b in w))
    return hi, lo


def build_htf_rows(bars1h: list[dict], bars4h: list[dict], windows: tuple[int, ...] = (24, 48)) -> list[dict]:
    """每根已收盘的 1 小时一行。4 小时只用已经收盘的 K。"""
    if len(bars1h) < 80 or len(bars4h) < 60:
        return []
    c4 = [b["c"] for b in bars4h]
    emas = [ema_series(c4, n) for n in _EMA]
    atrs = _rolling_atr(bars1h, 14)
    dons = {n: _donchian(bars1h, n) for n in windows}
    out = []
    p4 = 0
    for i, bar in enumerate(bars1h):
        close_ts = bar["ts"] + TF_1H
        while p4 < len(bars4h) and bars4h[p4]["ts"] + TF_4H <= close_ts:
            p4 += 1
        i4 = p4 - 1
        if i4 < _EMA[-1] or atrs[i] <= 0:
            continue
        trend = _trend(emas[0][i4], emas[1][i4], emas[2][i4], bars4h[i4]["c"])
        don = {}
        for n, (hi, lo) in dons.items():
            don[n] = (hi[i], lo[i])
        out.append(
            {
                "ts": bar["ts"],
                "close_ts": close_ts,
                "o": bar["o"],
                "h": bar["h"],
                "l": bar["l"],
                "c": bar["c"],
                "atr": atrs[i],
                "trend4h": trend,
                "don": don,
            }
        )
    return out


def _levels(side: str, entry: float, risk: float) -> tuple[float, float]:
    if side == "long":
        return entry + 2.0 * risk, entry + 4.0 * risk
    return entry - 2.0 * risk, entry - 4.0 * risk


def htf_signal(
    row: dict,
    funding: float | None = None,
    *,
    don: int | None = None,
    atr_mult: float | None = None,
    fund_max: float | None = None,
) -> tuple[dict | None, str]:
    """1 小时收盘突破。4 小时方向不明不做。资金费拥挤的一侧不做。"""
    if not row or row.get("atr") is None:
        return None, "指标不足"
    don = cfg.CH02_HTF_DON if don is None else int(don)
    atr_mult = cfg.CH02_HTF_ATR if atr_mult is None else float(atr_mult)
    fund_max = cfg.CH02_HTF_FUND if fund_max is None else float(fund_max)
    trend = int(row.get("trend4h") or 0)
    if trend == 0:
        return None, "趋势不明"
    c = float(row["c"])
    a = float(row["atr"])
    if c <= 0 or a <= 0:
        return None, "指标不足"
    pair = (row.get("don") or {}).get(don)
    if not pair or pair[0] is None:
        return None, "通道不足"
    hi, lo = pair
    side = "long" if trend > 0 else "short"
    level = hi if side == "long" else lo
    if side == "long" and c <= level:
        return None, "未突破"
    if side == "short" and c >= level:
        return None, "未突破"
    ext = (c - level) if side == "long" else (level - c)
    if ext > cfg.CH02_HTF_EXT * a:
        return None, "突破已走远"
    if funding is not None and fund_max > 0:
        if side == "long" and funding > fund_max:
            return None, "资金费拥挤"
        if side == "short" and funding < -fund_max:
            return None, "资金费拥挤"
    if side == "long":
        sl = min(float(row["l"]), c - atr_mult * a)
    else:
        sl = max(float(row["h"]), c + atr_mult * a)
    dist = stop_pct(c, sl)
    if dist < MIN_STOP_PCT - 1e-12 or dist > MAX_STOP_PCT + 1e-12:
        return None, "止损放不进风险上限"
    if side == "long" and not sl < float(row["l"]) + 1e-12:
        return None, "止损放不进风险上限"
    if side == "short" and not sl > float(row["h"]) - 1e-12:
        return None, "止损放不进风险上限"
    risk = abs(c - sl)
    tp1, tp2 = _levels(side, c, risk)
    if not geometry_ok(side, c, sl, tp1):
        return None, "TP1 覆盖不了往返成本"
    zh = "上涨" if side == "long" else "下跌"
    return {
        "side": side,
        "entry": c,
        "sl": sl,
        "tp1": tp1,
        "tp2": tp2,
        "order": "market",
        "model": "HTF",
        "grade": "A",
        "score": 72,
        "setup": f"1H 顺4H{zh}",
        "note": f"突破 {don} 根 · 止损 {dist * 100:.2f}%",
        "exitMode": "htf",
        "atrMult": atr_mult,
        "level": level,
        "components": {"ch02.htf": 1, "ch02.trend": 1},
        "checks": [
            {"name": "4H趋势", "ok": True, "detail": "三条均线同向"},
            {"name": "1H突破", "ok": True, "detail": f"{don}根"},
            {"name": "止损", "ok": True, "detail": f"{dist * 100:.2f}%"},
            {"name": "资金费", "ok": True, "detail": "未拥挤" if funding is not None else "无数据"},
        ],
    }, ""


def htf_retest_limit(sig: dict, row: dict) -> dict | None:
    """敏感性：不在收盘追，挂在刚突破的那条轨道上，等价格打回来。"""
    if not sig or not row:
        return None
    level = float(sig.get("level") or 0)
    c = float(row["c"])
    a = float(row["atr"])
    side = sig["side"]
    mult = float(sig.get("atrMult") or cfg.CH02_HTF_ATR)
    if level <= 0 or a <= 0:
        return None
    if side == "long" and not (float(row["l"]) < level < c):
        return None
    if side == "short" and not (c < level < float(row["h"])):
        return None
    if side == "long":
        sl = min(float(row["l"]), level - mult * a)
    else:
        sl = max(float(row["h"]), level + mult * a)
    dist = stop_pct(level, sl)
    if dist < MIN_STOP_PCT - 1e-12 or dist > MAX_STOP_PCT + 1e-12:
        return None
    risk = abs(level - sl)
    tp1, tp2 = _levels(side, level, risk)
    if not geometry_ok(side, level, sl, tp1):
        return None
    out = dict(sig)
    out.update(
        {
            "entry": level,
            "sl": sl,
            "tp1": tp1,
            "tp2": tp2,
            "order": "limit",
            "postOnly": True,
            "exitMode": "htf",
            "note": f"回踩轨道 · 止损 {dist * 100:.2f}%",
        }
    )
    return out
