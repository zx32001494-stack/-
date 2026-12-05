"""开仓过滤。样本内选定的阈值写在这里，实盘和回测共用。"""

from __future__ import annotations

from .accounting import tp_covers_cost
from .config import ROUND_TRIP

# 往返成本约 0.13%。TP1 至少是它的 3 倍，止损不能窄到被手续费吃掉，也不能宽到一笔打穿账户。
TP_COST_MULT = 3.0
MIN_STOP_PCT = 0.005
MAX_STOP_PCT = 0.025
ER_MIN = 0.32
RVOL_MIN = 1.3
PARTIAL = 0.50
RISK_PCT = 0.004

# 出场。时间止损按小时，比原来的 12 小时更紧。
CH01_TP1_R = 0.75
CH01_TP2_R = 1.5
CH01_TRAIL_ATR = 1.6
CH01_TIME_H = 6
CH02_TP1_R = 1.05
CH02_TP2_R = 2.1
CH02_ER_MIN = 0.40
CH02_RVOL_MIN = 1.1
CH02_TIME_H = 6
CH03_TP1_R = 0.9
CH03_TP2_R = 1.8
CH03_TRAIL_ATR = 2.6
CH03_TIME_H = 18
CH03_ER_MIN = 0.36
CH03_DONCHIAN = 36
CH04_MIN_SCORE_FROZEN = 68.0


def stop_pct(entry: float, sl: float) -> float:
    if entry <= 0:
        return 0.0
    return abs(entry - sl) / entry


def geometry_ok(side: str, entry: float, sl: float, tp1: float) -> bool:
    dist = stop_pct(entry, sl)
    if dist < MIN_STOP_PCT or dist > MAX_STOP_PCT:
        return False
    reward = abs(tp1 - entry) / entry if entry else 0
    if reward < TP_COST_MULT * ROUND_TRIP:
        return False
    if side == "long" and not (sl < entry < tp1):
        return False
    if side == "short" and not (tp1 < entry < sl):
        return False
    return tp_covers_cost(side, entry, tp1, 1.0)


def regime_ok(side: str, trend: int | None, er: float | None, rvol: float | None, er_min: float = ER_MIN, rvol_min: float = RVOL_MIN) -> bool:
    """1H 与 4H 同向且效率比够高才做。横盘直接跳过。"""
    if trend not in (1, -1) or er is None:
        return False
    if er < er_min:
        return False
    if side == "long" and trend < 0:
        return False
    if side == "short" and trend > 0:
        return False
    if rvol is not None and rvol < rvol_min:
        return False
    return True
