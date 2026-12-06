"""每轮深扫名单。成交额和持仓量的头部还在，流动性达标的大幅波动也要进来。"""

from __future__ import annotations

# 24h 成交额下限，和原来的流动性门槛同一档。纸面单很小，但这条线用来躲开点差失真的名字。
LIQ_FLOOR = 5_000_000.0
# 24h 涨跌或振幅达到这里，才算「大幅波动」。V 型来回往往涨跌不大、振幅很大。
MOVER_CHG = 0.08
MOVER_AMP = 0.12
HEAD_VOL = 8
HEAD_OI = 8
MOVER_CAP = 20
SCAN_CAP = 40


def _vol(row: dict) -> float:
    try:
        return float(row.get("quoteVol") or 0)
    except (TypeError, ValueError):
        return 0.0


def impulse_score(row: dict) -> float:
    try:
        chg = abs(float(row.get("chg") or 0))
    except (TypeError, ValueError):
        chg = 0.0
    try:
        amp = float(row.get("amp") or 0)
    except (TypeError, ValueError):
        amp = 0.0
    return max(chg, amp)


def is_mover(row: dict) -> bool:
    """流动性过线，并且 24h 涨跌或振幅已经是一轮明显波动。"""
    if _vol(row) < LIQ_FLOOR:
        return False
    try:
        chg = abs(float(row.get("chg") or 0))
        amp = float(row.get("amp") or 0)
    except (TypeError, ValueError):
        return False
    return chg >= MOVER_CHG or amp >= MOVER_AMP


def select_deep_scan(
    tickers: dict,
    oi_map: dict | None = None,
    held: list[str] | None = None,
    core: tuple[str, ...] | list[str] = (),
) -> dict:
    """深扫顺序：持仓、核心池、大幅波动、成交额头部、持仓量头部。

    大幅波动必须先过流动性下限。名单有上限时，波动名单排在成交额头部前面，
    避免又被砍回「只看成交额最高的那一截」。
    """
    oi_map = oi_map or {}
    ranked = sorted(tickers.values(), key=_vol, reverse=True)
    liquid = [row for row in ranked if _vol(row) >= LIQ_FLOOR]
    head_vol = [row["instId"] for row in liquid[:HEAD_VOL]]
    oi_ranked = sorted(
        (
            (inst, payload)
            for inst, payload in oi_map.items()
            if inst in tickers and _vol(tickers[inst]) >= LIQ_FLOOR
        ),
        key=lambda kv: float((kv[1] or {}).get("oiUsd") or 0),
        reverse=True,
    )
    head_oi = [inst for inst, _ in oi_ranked[:HEAD_OI]]
    movers = [row for row in liquid if is_mover(row)]
    movers.sort(key=impulse_score, reverse=True)
    mover_ids = [row["instId"] for row in movers[:MOVER_CAP]]

    ordered: list[str] = []
    seen: set[str] = set()

    def add(ids) -> None:
        for inst in ids:
            if inst in tickers and inst not in seen:
                seen.add(inst)
                ordered.append(inst)

    add(held or [])
    add(list(core))
    add(mover_ids)
    add(head_vol)
    add(head_oi)
    symbols = ordered[:SCAN_CAP]
    chosen = set(symbols)
    return {
        "symbols": symbols,
        "movers": [inst for inst in mover_ids if inst in chosen],
        "head_vol": [inst for inst in head_vol if inst in chosen],
        "head_oi": [inst for inst in head_oi if inst in chosen],
        "liquid": len(liquid),
        "mover_candidates": len(movers),
        "ranked": ranked,
    }
