"""胜率、盈亏比、回撤、夏普。"""

from __future__ import annotations

import math


def split_nets(nets: list[float]) -> tuple[int, int, float, float]:
    wins = [n for n in nets if n > 0]
    losses = [n for n in nets if n < 0]
    return len(wins), len(losses), sum(wins), sum(losses)


def profit_factor(nets: list[float]) -> float | None:
    _, _, gp, gl = split_nets(nets)
    if gl == 0:
        return None if gp == 0 else math.inf
    return gp / abs(gl)


def max_drawdown(equity: list[float]) -> float:
    if not equity:
        return 0.0
    peak = equity[0]
    worst = 0.0
    for e in equity:
        peak = max(peak, e)
        if peak > 0:
            worst = max(worst, (peak - e) / peak)
    return worst


def sharpe(rets: list[float], periods_per_year: float) -> float | None:
    if len(rets) < 3:
        return None
    m = sum(rets) / len(rets)
    var = sum((r - m) ** 2 for r in rets) / (len(rets) - 1)
    sd = math.sqrt(var)
    if sd == 0:
        return None
    return (m / sd) * math.sqrt(periods_per_year)


def sortino(rets: list[float], periods_per_year: float) -> float | None:
    if len(rets) < 3:
        return None
    m = sum(rets) / len(rets)
    downs = [min(0.0, r) ** 2 for r in rets]
    dd = math.sqrt(sum(downs) / len(downs))
    if dd == 0:
        return None
    return (m / dd) * math.sqrt(periods_per_year)


def t_stat(nets: list[float]) -> float | None:
    if len(nets) < 3:
        return None
    n = len(nets)
    m = sum(nets) / n
    var = sum((x - m) ** 2 for x in nets) / (n - 1)
    sd = math.sqrt(var)
    if sd == 0:
        return None
    return m / (sd / math.sqrt(n))


def equity_rets(curve: list[float]) -> list[float]:
    out = []
    for i in range(1, len(curve)):
        if curve[i - 1] > 0:
            out.append(curve[i] / curve[i - 1] - 1)
    return out
