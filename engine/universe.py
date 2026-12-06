"""全市场深扫名单。

流动性有地板。大幅波动按波动本身排队，不按成交额或持仓名次把中段合约截掉。
不够地板的合约即使涨跌很大也不进深扫。
"""

from __future__ import annotations

LIQ_VOL = 5_000_000
# 24h 涨跌或振幅达到这里，才算本轮必须评估的异动。振幅覆盖净涨跌接近 0 的 V 型。
SHARP_CHG = 0.06
SHARP_AMP = 0.08
DEEP_CAP = 48
HEAD_VOL = 8
HEAD_OI = 8


def move_score(ticker: dict) -> float:
    return max(abs(float(ticker.get("chg") or 0.0)), float(ticker.get("amp") or 0.0))


def is_liquid(ticker: dict, floor: float = LIQ_VOL) -> bool:
    return float(ticker.get("quoteVol") or 0.0) >= floor


def is_sharp(ticker: dict) -> bool:
    chg = abs(float(ticker.get("chg") or 0.0))
    amp = float(ticker.get("amp") or 0.0)
    return chg >= SHARP_CHG or amp >= SHARP_AMP


def select_deep_scan(
    tickers: dict,
    *,
    oi_ids: list[str],
    held: list[str],
    core: list[str],
    cap: int = DEEP_CAP,
) -> list[str]:
    """持仓和核心池必留。其次是过了流动性地板的大幅波动，最后用高成交和高持仓补位。

    名额先留给异动，再留给成交额榜。榜首再多，也不能把达标的大波动挤出本轮。
    """
    chosen: list[str] = []
    seen: set[str] = set()

    def add(inst: str) -> None:
        if not inst or inst in seen or inst not in tickers:
            return
        seen.add(inst)
        chosen.append(inst)

    for inst in list(held) + list(core):
        add(inst)

    ranked = sorted(tickers.values(), key=lambda t: float(t.get("quoteVol") or 0.0), reverse=True)
    vol_head = [t["instId"] for t in ranked if is_liquid(t)][:HEAD_VOL]
    oi_head: list[str] = []
    for inst in oi_ids:
        ticker = tickers.get(inst)
        if ticker and is_liquid(ticker):
            oi_head.append(inst)
        if len(oi_head) >= HEAD_OI:
            break

    sharps = [t for t in tickers.values() if is_liquid(t) and is_sharp(t)]
    sharps.sort(key=move_score, reverse=True)

    # 异动先占位。核心和持仓已经在里面，不受 cap 之前的截断影响。
    for ticker in sharps:
        if len(chosen) >= cap:
            break
        add(ticker["instId"])
    for inst in vol_head + oi_head:
        if len(chosen) >= cap:
            break
        add(inst)
    return chosen
