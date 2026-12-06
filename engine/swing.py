"""Ta 与双轨的 10U 走步。限价按 maker，止损和市价按吃单加滑点，资金费照结算。"""

from __future__ import annotations

import json
from pathlib import Path

from .accounting import funding_cash, gross_pnl
from .config import (
    CH02_TIME_STOP_MS,
    CH03_TIME_STOP_MS,
    CH04_BE_LOCK,
    CH04_BE_MOVE,
    CH04_TP1_FRAC,
    CH04_TP1_LOCK,
    CH04_TP1_MOVE,
    CH04_TP2_FRAC,
    CH04_TP2_MOVE,
    CH04_TRAIL_ROE,
    COST_RATE,
    MAKER,
)
from .decide import build_feature_rows, decide_aegis, decide_dual, decide_ta, squeeze_break, ta_zone_limit
from .sizing import size_coin

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "data" / "cache"
M15 = 15 * 60_000
H1 = 60 * 60_000


def _load(inst: str, suffix: str):
    path = CACHE / f"{inst}_{suffix}.json"
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def _annotate(rows: list[dict], bars15: list[dict], bars1h: list[dict]) -> None:
    closes = [b["c"] for b in bars15]
    widths: list[float | None] = []
    band: dict[int, tuple] = {}
    n = 20
    for i, bar in enumerate(bars15):
        if i < n - 1:
            widths.append(None)
            continue
        w = closes[i - n + 1 : i + 1]
        mid = sum(w) / n
        var = sum((x - mid) ** 2 for x in w) / n
        sd = var ** 0.5
        up, lo = mid + 2 * sd, mid - 2 * sd
        width = (up - lo) / mid if mid else 0.0
        prev = [x for x in widths[-20:] if x is not None]
        squeeze = bool(prev) and width <= min(prev) and width > 0
        widths.append(width)
        band[bar["ts"]] = (up, lo, squeeze)
    hi48, lo48 = [], []
    for i in range(len(bars1h)):
        w = bars1h[max(0, i - 48) : i]
        hi48.append(max(b["h"] for b in w) if len(w) >= 48 else None)
        lo48.append(min(b["l"] for b in w) if len(w) >= 48 else None)
    prev_sq, prev_up, prev_lo = False, None, None
    by_ts = {b["ts"]: i for i, b in enumerate(bars15)}
    for row in rows:
        i = by_ts.get(row["ts"])
        if i is None:
            continue
        row["prev_squeeze"] = prev_sq
        row["prev_bb_up"] = prev_up
        row["prev_bb_lo"] = prev_lo
        info = band.get(row["ts"])
        if info:
            prev_up, prev_lo, prev_sq = info
        else:
            prev_sq = False
        i1 = row.get("i1") or 0
        if i1 < len(hi48):
            row["donch_hi_48"] = hi48[i1]
            row["donch_lo_48"] = lo48[i1]


def load_market(symbols: list[str]) -> dict:
    out = {}
    for sym in symbols:
        inst = f"{sym}-USDT-SWAP"
        b15, b1, b4 = _load(inst, "15m"), _load(inst, "1H"), _load(inst, "4H")
        rows = build_feature_rows(b15, b1, b4)
        if len(rows) < 100:
            continue
        _annotate(rows, b15, b1)
        bars = {r["close_ts"]: r for r in rows}
        out[inst] = {
            "rows": rows,
            "bars": bars,
            "funding": [(r["ts"], r["rate"]) for r in _load(inst, "funding")],
            "oi": _load(inst, "oi"),
        }
    return out


def _oi_change(series: list[dict], ts: int) -> float | None:
    now = prev = None
    target = ts - 4 * H1
    for row in series:
        if row["ts"] <= target:
            prev = row["oiUsd"]
        if row["ts"] <= ts:
            now = row["oiUsd"]
        elif row["ts"] > ts:
            break
    if now and prev:
        return now / prev - 1
    return None


def _fund_asof(series: list[tuple[int, float]], ts: int) -> float | None:
    rate = None
    for t, r in series:
        if t <= ts:
            rate = r
        else:
            break
    return rate


def signals_for(book: dict, kind: str) -> dict[tuple[str, int], dict]:
    """kind: ta_mkt | ta_lim | dual36 | dual36bb | dual48bb | aegis"""
    out = {}
    for inst, pack in book.items():
        for f in pack["rows"]:
            ts = f["close_ts"]
            sig = None
            if kind == "ta_mkt":
                sig = decide_ta(f)
            elif kind == "ta_lim":
                sig = ta_zone_limit(f)
            elif kind in ("dual36", "dual36bb", "dual48bb"):
                if f.get("hour_close"):
                    n = 48 if kind == "dual48bb" else 36
                    sig, _rej = decide_dual(f, donchian=n)
                if sig is None and kind != "dual36":
                    sig = squeeze_break(f)
            elif kind == "aegis" and f.get("hour_close"):
                sig = decide_aegis(f, _oi_change(pack["oi"], ts), _fund_asof(pack["funding"], ts))
            if sig:
                out[(inst, ts)] = sig
    return out


def _fund_sum(series, t0, t1, side, qty, px) -> float:
    amt = 0.0
    for ts, rate in series:
        if t0 < ts <= t1:
            amt += funding_cash(side, qty * px, rate)
    return amt


def run_segment(
    book: dict,
    sigs: dict,
    specs: dict,
    start: int,
    end: int,
    *,
    kind: str,
    time_ms: int,
    stall_ms: int = 0,
    loss_cool_min: int = 0,
    lev_cap: int = 5,
    base: float = 10.0,
) -> dict:
    order = list(book)
    times = sorted({ts for pack in book.values() for ts in pack["bars"] if start <= ts < end})
    cash = base
    pos = None
    pending = None
    streak = 0
    cool_until = 0
    trades = []
    fees = 0.0
    curve = []
    peak = base
    max_dd = 0.0
    entry_rate = MAKER if kind == "ta_lim" else COST_RATE
    partial = CH04_TP1_FRAC if kind == "aegis" else 0.65
    trail_mult = 2.6 if kind.startswith("dual") else 1.4

    def mark(ts: int) -> float:
        if not pos:
            return cash
        px = book[pos["inst"]]["bars"].get(ts, {}).get("c", pos["entry"])
        sgn = 1 if pos["side"] == "long" else -1
        upl = pos["qty"] * ((px - pos["entry"]) * sgn - px * COST_RATE)
        return cash + upl

    def shut(px: float, ts: int, reason: str) -> None:
        nonlocal cash, pos, streak, cool_until, fees
        if pos["qty"] <= 1e-12:
            pos = None
            return
        sgn = 1 if pos["side"] == "long" else -1
        gross = gross_pnl(pos["side"], pos["entry"], px, pos["qty"])
        fee = pos["qty"] * px * COST_RATE
        fund = _fund_sum(book[pos["inst"]]["funding"], pos["fund_from"], ts, pos["side"], pos["qty"], px)
        _ = sgn
        fees += fee
        cash += gross - fee + fund
        pos["net"] += gross - fee + fund
        pos["qty"] = 0.0
        trades.append(pos["net"])
        if pos["net"] <= 0:
            streak += 1
            if loss_cool_min and streak >= 2:
                cool_until = ts + loss_cool_min * 60_000
                streak = 0
        else:
            streak = 0
        pos = None

    def take_partial(px: float, qty: float, ts: int) -> None:
        nonlocal cash, fees
        if qty <= 0 or qty > pos["qty"]:
            return
        gross = gross_pnl(pos["side"], pos["entry"], px, qty)
        fee = qty * px * COST_RATE
        fees += fee
        cash += gross - fee
        pos["net"] += gross - fee
        pos["qty"] -= qty

    for ts in times:
        for inst in order:
            bar = book[inst]["bars"].get(ts)
            if not bar:
                continue
            if pending and pending["inst"] == inst and ts > pending["ts"]:
                side = pending["side"]
                if ts > pending["expire"]:
                    pending = None
                else:
                    touched = bar["l"] <= pending["entry"] if side == "long" else bar["h"] >= pending["entry"]
                    gapped = bar["o"] <= pending["sl"] if side == "long" else bar["o"] >= pending["sl"]
                    if gapped:
                        pending = None
                    elif touched:
                        qty, _m, lev, why = size_coin(
                            pending["entry"], pending["sl"], cash, lev_cap, specs.get(inst), 0.02, None, 0.50
                        )
                        if qty > 0 and not why:
                            fee = qty * pending["entry"] * MAKER
                            fees += fee
                            cash -= fee
                            pos = {
                                "inst": inst,
                                "side": side,
                                "entry": pending["entry"],
                                "sl": pending["sl"],
                                "sl0": pending["sl"],
                                "tp1": pending["tp1"],
                                "tp2": pending["tp2"],
                                "qty": qty,
                                "qty0": qty,
                                "lev": lev,
                                "opened": ts,
                                "fund_from": ts,
                                "net": -fee,
                                "tp1Done": False,
                                "tp2Done": False,
                                "beDone": False,
                                "peak": pending["entry"],
                            }
                        pending = None
            if pos and pos["inst"] == inst:
                side = pos["side"]
                sgn = 1 if side == "long" else -1
                adv = bar["l"] if side == "long" else bar["h"]
                fav = bar["h"] if side == "long" else bar["l"]
                if (adv - pos["sl"]) * sgn <= 0:
                    shut(pos["sl"], ts, "stop")
                else:
                    if kind == "aegis":
                        _step_aegis(pos, fav, ts, take_partial)
                    else:
                        if not pos["tp1Done"] and (fav - pos["tp1"]) * sgn >= 0:
                            take_partial(pos["tp1"], pos["qty0"] * partial, ts)
                            pos["tp1Done"] = True
                            be = pos["entry"] * (1 + sgn * 2 * COST_RATE)
                            if (be - pos["sl"]) * sgn > 0:
                                pos["sl"] = be
                        if pos["qty"] > 0 and pos["tp2"] and pos["tp1Done"] and (fav - pos["tp2"]) * sgn >= 0:
                            shut(pos["tp2"], ts, "tp2")
                        elif pos:
                            if (fav - pos["peak"]) * sgn > 0:
                                pos["peak"] = fav
                            risk = abs(pos["entry"] - pos["sl0"]) or pos["entry"] * 0.01
                            held = ts - pos["opened"]
                            peak_r = abs(pos["peak"] - pos["entry"]) / risk
                            atr = bar.get("atr1h") if kind.startswith("dual") else bar.get("atr")
                            if pos["tp1Done"] and atr:
                                tr = pos["peak"] - sgn * trail_mult * atr
                                if (tr - pos["sl"]) * sgn > 0:
                                    pos["sl"] = tr
                            if stall_ms and not pos["tp1Done"] and held >= stall_ms and peak_r < 0.5:
                                shut(bar["c"], ts, "stall")
                            elif time_ms and held >= time_ms:
                                shut(bar["c"], ts, "time")
        if pos is None and pending is None and ts >= cool_until:
            for inst in order:
                sig = sigs.get((inst, ts))
                if not sig:
                    continue
                if sig.get("order") == "limit":
                    pending = dict(sig, inst=inst, ts=ts, expire=ts + 4 * H1)
                    break
                qty, _m, lev, why = size_coin(sig["entry"], sig["sl"], cash, lev_cap, specs.get(inst), 0.02, None, 0.50)
                if qty <= 0 or why:
                    continue
                fee = qty * sig["entry"] * entry_rate
                fees += fee
                cash -= fee
                pos = {
                    "inst": inst,
                    "side": sig["side"],
                    "entry": sig["entry"],
                    "sl": sig["sl"],
                    "sl0": sig["sl"],
                    "tp1": sig["tp1"],
                    "tp2": sig.get("tp2") or sig["tp1"],
                    "qty": qty,
                    "qty0": qty,
                    "lev": lev,
                    "opened": ts,
                    "fund_from": ts,
                    "net": -fee,
                    "tp1Done": False,
                    "tp2Done": False,
                    "beDone": False,
                    "peak": sig["entry"],
                }
                break
        eq = mark(ts)
        peak = max(peak, eq)
        if peak > 0:
            max_dd = max(max_dd, (peak - eq) / peak)
        curve.append(eq)
    if pos:
        last = times[-1] if times else end
        px = book[pos["inst"]]["bars"].get(last, {}).get("c", pos["entry"])
        shut(px, last, "end")
    wins = [x for x in trades if x > 0]
    losses = [x for x in trades if x <= 0]
    gw, gl = sum(wins), -sum(losses)
    share = (max(wins) / gw) if gw > 0 else 0.0
    return {
        "net": sum(trades),
        "trades": len(trades),
        "winRate": (len(wins) / len(trades)) if trades else 0.0,
        "pf": (gw / gl) if gl > 0 else (None if gw == 0 else 99.0),
        "maxDd": max_dd,
        "maxWinShare": share,
        "final": cash,
        "fees": fees,
    }


def _step_aegis(pos, fav, ts, take_partial) -> None:
    from .accounting import price_from_move, price_move

    side = pos["side"]
    entry = pos["entry"]
    tp1 = price_from_move(side, entry, CH04_TP1_MOVE)
    tp2 = price_from_move(side, entry, CH04_TP2_MOVE)
    sgn = 1 if side == "long" else -1
    if not pos["tp1Done"] and (fav - tp1) * sgn >= 0:
        take_partial(tp1, pos["qty0"] * CH04_TP1_FRAC, ts)
        pos["tp1Done"] = True
        lock = price_from_move(side, entry, CH04_TP1_LOCK)
        if (lock - pos["sl"]) * sgn > 0:
            pos["sl"] = lock
    if pos["qty"] > 0 and pos["tp1Done"] and not pos["tp2Done"] and (fav - tp2) * sgn >= 0:
        take_partial(tp2, pos["qty0"] * CH04_TP2_FRAC, ts)
        pos["tp2Done"] = True
        if (tp1 - pos["sl"]) * sgn > 0:
            pos["sl"] = tp1
    move = price_move(side, entry, fav)
    if move >= CH04_BE_MOVE and not pos["beDone"]:
        lock = price_from_move(side, entry, CH04_BE_LOCK)
        if (lock - pos["sl"]) * sgn > 0:
            pos["sl"] = lock
        pos["beDone"] = True
    if (fav - pos["peak"]) * sgn > 0:
        pos["peak"] = fav
    peak_move = price_move(side, entry, pos["peak"])
    peak_roe = peak_move * max(pos["lev"], 1)
    if peak_roe >= CH04_TRAIL_ROE:
        t = min(1.0, max(0.0, (peak_roe - CH04_TRAIL_ROE) / 0.06))
        ratio = 0.65 + 0.10 * t
        lock = price_from_move(side, entry, peak_move * ratio)
        if (lock - pos["sl"]) * sgn > 0:
            pos["sl"] = lock
    _ = ts
