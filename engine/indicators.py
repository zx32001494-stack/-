"""K 线指标。bars 为时间升序的 {ts,o,h,l,c,vol}。"""

from __future__ import annotations

import math


def ema_series(values: list[float], n: int) -> list[float]:
    if not values or n <= 0:
        return []
    k = 2 / (n + 1)
    out = [values[0]]
    for v in values[1:]:
        out.append(v * k + out[-1] * (1 - k))
    return out


def ema_last(values: list[float], n: int) -> float | None:
    s = ema_series(values, n)
    return s[-1] if s else None


def atr(bars: list[dict], n: int = 14) -> float:
    if len(bars) < 2:
        return 0.0
    trs = []
    for i in range(1, len(bars)):
        h, l, pc = bars[i]["h"], bars[i]["l"], bars[i - 1]["c"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    if not trs:
        return 0.0
    w = trs[-n:] if len(trs) >= n else trs
    return sum(w) / len(w)


def rsi(closes: list[float], n: int = 14) -> float:
    if len(closes) < n + 1:
        return 50.0
    gains, losses = [], []
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        gains.append(max(d, 0.0))
        losses.append(max(-d, 0.0))
    ag = sum(gains[:n]) / n
    al = sum(losses[:n]) / n
    for i in range(n, len(gains)):
        ag = (ag * (n - 1) + gains[i]) / n
        al = (al * (n - 1) + losses[i]) / n
    if al == 0:
        return 100.0
    rs = ag / al
    return 100 - 100 / (1 + rs)


def adx(bars: list[dict], n: int = 14) -> float:
    if len(bars) < n + 2:
        return 0.0
    trs, pdm, mdm = [], [], []
    for i in range(1, len(bars)):
        up = bars[i]["h"] - bars[i - 1]["h"]
        dn = bars[i - 1]["l"] - bars[i]["l"]
        pdm.append(up if up > dn and up > 0 else 0.0)
        mdm.append(dn if dn > up and dn > 0 else 0.0)
        h, l, pc = bars[i]["h"], bars[i]["l"], bars[i - 1]["c"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))

    def wilder(seq: list[float]) -> list[float]:
        if len(seq) < n:
            return []
        s = sum(seq[:n])
        out = [s]
        for x in seq[n:]:
            s = s - s / n + x
            out.append(s)
        return out

    trw, pw, mw = wilder(trs), wilder(pdm), wilder(mdm)
    dxs = []
    for t, p, m in zip(trw, pw, mw):
        if t == 0:
            dxs.append(0.0)
            continue
        pdi = 100 * p / t
        mdi = 100 * m / t
        dxs.append(100 * abs(pdi - mdi) / (pdi + mdi) if pdi + mdi else 0.0)
    if not dxs:
        return 0.0
    if len(dxs) < n:
        return sum(dxs) / len(dxs)
    a = sum(dxs[:n]) / n
    for d in dxs[n:]:
        a = (a * (n - 1) + d) / n
    return a


def efficiency_ratio(closes: list[float], n: int = 20) -> float:
    if len(closes) < n + 1:
        return 0.0
    change = abs(closes[-1] - closes[-1 - n])
    path = 0.0
    for i in range(len(closes) - n, len(closes)):
        path += abs(closes[i] - closes[i - 1])
    return change / path if path else 0.0


def zscore(values: list[float], n: int = 20) -> float:
    w = values[-n:]
    if len(w) < 5:
        return 0.0
    m = sum(w) / len(w)
    var = sum((x - m) ** 2 for x in w) / len(w)
    sd = math.sqrt(var)
    if sd == 0:
        return 0.0
    return (values[-1] - m) / sd


def donchian(bars: list[dict], n: int, end: int | None = None) -> tuple[float | None, float | None]:
    """end 之前的 n 根（不含 end 本身）。"""
    if end is None:
        end = len(bars)
    start = max(0, end - n)
    window = bars[start:end]
    if len(window) < max(5, n // 4):
        return None, None
    return max(b["h"] for b in window), min(b["l"] for b in window)


def macd(closes: list[float], fast: int = 12, slow: int = 26, sig: int = 9):
    if len(closes) < slow + 2:
        return [], [], []
    ef = ema_series(closes, fast)
    es = ema_series(closes, slow)
    line = [a - b for a, b in zip(ef, es)]
    signal = ema_series(line, sig)
    hist = [a - b for a, b in zip(line, signal)]
    return line, signal, hist


def hurst(closes: list[float]) -> float | None:
    if len(closes) < 40:
        return None
    x = closes[-64:]
    xs, ys = [], []
    for lag in (2, 4, 8, 16):
        if lag >= len(x):
            continue
        diffs = [x[i] - x[i - lag] for i in range(lag, len(x))]
        m = sum(diffs) / len(diffs)
        var = sum((d - m) ** 2 for d in diffs) / len(diffs)
        sd = math.sqrt(var)
        if sd <= 0:
            continue
        xs.append(math.log(lag))
        ys.append(math.log(sd))
    if len(xs) < 2:
        return None
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    num = sum((xs[i] - mx) * (ys[i] - my) for i in range(n))
    den = sum((xs[i] - mx) ** 2 for i in range(n))
    if den == 0:
        return None
    return max(0.0, min(1.0, num / den))


def linreg_forecast(closes: list[float], ahead: int = 24) -> float | None:
    """最近一段收盘价的线性外推，返回 ahead 根之后的涨跌幅。"""
    if len(closes) < 30:
        return None
    y = closes[-48:]
    n = len(y)
    mx = (n - 1) / 2
    my = sum(y) / n
    num = sum((i - mx) * (y[i] - my) for i in range(n))
    den = sum((i - mx) ** 2 for i in range(n))
    if den == 0 or y[-1] == 0:
        return None
    slope = num / den
    return slope * ahead / y[-1]


def rvol(bars: list[dict], n: int = 20) -> float:
    if len(bars) < n + 1:
        return 1.0
    vols = [b.get("vol") or 0 for b in bars]
    base = sum(vols[-n - 1 : -1]) / n
    if base <= 0:
        return 1.0
    return vols[-1] / base


def closes_of(bars: list[dict]) -> list[float]:
    return [b["c"] for b in bars]
