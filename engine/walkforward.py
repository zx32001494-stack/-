"""走步回测。参数只在样本内比较，验证和样本外只跑最终一次。"""

from __future__ import annotations

import json
import math
from pathlib import Path

from .accounting import mark_upl
from .backtest import summarize
from .broker import channel_equity, sample_equity
from .config import BASE_EQUITY, CHANNELS
from .decide import build_feature_rows, decide_aegis, decide_dual, decide_liquidity, decide_ta
from .impulse import judge_impulse
from .metrics import max_drawdown, profit_factor, split_nets
from .sim import _size, maintain_symbol
from .store import fresh_state

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "data" / "cache"
TF_1H = 60 * 60 * 1000


def load_market(min_15m: int = 60 * 96) -> dict:
    symbols = json.loads((CACHE / "symbols.json").read_text(encoding="utf-8"))
    data = {}
    for inst in symbols:
        def read(suffix):
            path = CACHE / f"{inst}_{suffix}.json"
            if not path.exists():
                return []
            return json.loads(path.read_text(encoding="utf-8"))

        bars15 = read("15m")
        if len(bars15) < min_15m:
            continue
        data[inst] = {
            "15m": bars15,
            "1H": read("1H"),
            "4H": read("4H"),
            "funding": read("funding"),
            "oi": read("oi"),
        }
    return data


def prepare(data: dict) -> tuple[dict, int, int]:
    feats = {}
    t0 = 10**18
    t1 = 0
    for inst, pack in data.items():
        rows = build_feature_rows(pack["15m"], pack["1H"], pack["4H"])
        if len(rows) < 100:
            continue
        feats[inst] = {r["close_ts"]: r for r in rows}
        t0 = min(t0, rows[0]["close_ts"])
        t1 = max(t1, rows[-1]["close_ts"])
    return feats, t0, t1


def split_bounds(t0: int, t1: int) -> dict[str, tuple[int, int]]:
    span = t1 - t0
    a = t0 + int(span * 0.50)
    b = t0 + int(span * 0.75)
    return {"IS": (t0, a), "Val": (a, b), "OOS": (b, t1 + 1)}


def _asof_rate(series: list[dict], ts: int, ptr: list) -> float | None:
    i = ptr[0]
    rate = ptr[1] if len(ptr) > 1 else None
    while i < len(series) and series[i]["ts"] <= ts:
        rate = series[i]["rate"]
        i += 1
    ptr[:] = [i, rate]
    return rate


def _oi_change(series: list[dict], ts: int) -> float | None:
    now = prev = None
    target = ts - 4 * TF_1H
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


def _day_key(ts: int) -> str:
    from .timeutil import fmt_bj

    return fmt_bj(ts, "%Y-%m-%d")


def run_window(feats: dict, data: dict, start: int, end: int, params: dict | None = None, only: set | None = None) -> dict:
    params = params or {}
    state = fresh_state()
    state["research"] = True
    for cid in state["config"]:
        state["config"][cid]["verified"] = True
        state["config"][cid]["autopilot"] = True
    times = sorted({ts for mp in feats.values() for ts in mp if start <= ts < end})
    fund_ptr = {inst: [0] for inst in feats}
    day_eq: dict[str, float] = {}
    opened_day: dict[str, set] = {}
    for ts in times:
        marks = {}
        for inst, mp in feats.items():
            f = mp.get(ts)
            if not f:
                continue
            marks[inst] = f["c"]
            bar = {"ts": f["ts"], "o": f["o"], "h": f["h"], "l": f["l"], "c": f["c"], "vol": 0}
            rate = _asof_rate(data[inst]["funding"], ts, fund_ptr[inst])
            state["marks"] = marks
            maintain_symbol(state, inst, bar, ts, f["atr"] or 0, f.get("atr1h") or 0, rate)
        state["marks"] = marks
        key = _day_key(ts)
        blocked = set()
        for cid, ch in state["channels"].items():
            eq = channel_equity(ch, marks)
            slot = (cid, key)
            day_eq.setdefault(slot, eq)
            if eq < day_eq[slot] * 0.98:
                blocked.add(cid)
        if ts == times[0] or (ts // 60_000) % 60 == 0:
            btc = marks.get("BTC-USDT-SWAP")
            for cid, ch in state["channels"].items():
                sample_equity(ch, channel_equity(ch, marks), ts, btc if cid == "ch01" else None)
        for inst, mp in feats.items():
            f = mp.get(ts)
            if not f:
                continue
            if (not only or "ch01" in only) and "ch01" not in blocked:
                p1 = params.get("ch01") or {}
                _try(state, "ch01", inst, decide_liquidity(f, **p1), ts)
            if (not only or "ch02" in only) and "ch02" not in blocked:
                p2 = params.get("ch02") or {}
                sig2 = decide_ta(f, **p2)
                if not sig2:
                    sig2 = judge_impulse(f, allow=("v_reversal", "momentum"))["signal"]
                _try(state, "ch02", inst, sig2, ts)
            if (not only or "ch03" in only) and "ch03" not in blocked:
                sig3 = None
                if f.get("hour_close"):
                    p3 = params.get("ch03") or {}
                    sig3, _rej = decide_dual(f, **{k: p3[k] for k in p3 if k in ("er_min", "donchian", "tp1_r", "tp2_r")})
                if not sig3:
                    sig3 = judge_impulse(f, allow=("breakout",))["signal"]
                _try(state, "ch03", inst, sig3, ts)
            if f.get("hour_close"):
                if (not only or "ch04" in only) and "ch04" not in blocked:
                    oi = _oi_change(data[inst]["oi"], ts)
                    rate = fund_ptr[inst][1] if len(fund_ptr[inst]) > 1 else None
                    p4 = params.get("ch04") or {}
                    sig = decide_aegis(
                        f,
                        oi,
                        rate,
                        min_score=p4.get("min_score", 64),
                        require_trend=p4.get("require_trend", True),
                    )
                    _try(state, "ch04", inst, sig, ts)
    if times:
        for cid, ch in state["channels"].items():
            sample_equity(ch, channel_equity(ch, state.get("marks") or {}), times[-1], None)
    return state


def _try(state, channel, inst, sig, ts) -> None:
    if not sig:
        return
    ch = state["channels"][channel]
    if any(p["instId"] == inst and p.get("qty", 0) > 0 for p in ch["positions"]):
        return
    last = ch["cooldown"].get(inst) or 0
    gap = 6 * TF_1H if channel in ("ch03", "ch04") else 3 * TF_1H
    if ts - last < gap:
        return
    qty, margin, lev, _why = _size(state, channel, sig["entry"], sig["sl"], inst=inst)
    if qty <= 0 or margin <= 0:
        return
    from .sim import _enrich
    from .broker import open_from_signal

    packed = _enrich(sig, inst, qty, margin, lev, ts, ts + gap, channel != "ch01")
    pos = open_from_signal(state, channel, packed, ts, radar=channel != "ch01")
    if pos is not None and sig.get("partialFrac"):
        pos["partialFrac"] = sig["partialFrac"]


def segment_report(state: dict) -> dict:
    base = summarize(state)
    out = {}
    for row in base["channels"]:
        ch = state["channels"][row["id"]]
        wins = [t["netPnl"] for t in ch["closed"] if t["netPnl"] > 0]
        gross = sum(wins)
        share = (max(wins) / gross) if gross > 0 else 0.0
        pf = row["pf"]
        if pf is not None and math.isinf(pf):
            pf = None
        out[row["id"]] = {
            "name": row["name"],
            "net": row["net"],
            "final": row["final"],
            "trades": row["trades"],
            "wins": row["wins"],
            "losses": row["losses"],
            "winRate": row["winRate"],
            "pf": pf,
            "maxDd": row["maxDd"],
            "fees": row["fees"],
            "maxWinShare": share,
            "open": row["open"],
        }
    return out


def is_score(row: dict) -> float:
    pf = row["pf"] if row["pf"] is not None else 3.0
    share_pen = max(0.0, row["maxWinShare"] - 0.35) * 8
    score = (pf - 1.0) * math.sqrt(max(row["trades"], 1)) - share_pen - row["maxDd"] * 4
    if row["trades"] < 30:
        score -= 3
    if row["net"] <= 0:
        score -= 1
    if row["maxDd"] > 0.12:
        score -= 2
    return score


def passes(row: dict) -> bool:
    pf = row["pf"]
    return bool(
        row["net"] > 0
        and row["trades"] >= 30
        and row["maxDd"] <= 0.08
        and row["maxWinShare"] <= 0.35
        and pf is not None
        and pf >= 1.3
    )
