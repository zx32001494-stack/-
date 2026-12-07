#!/usr/bin/env python3
"""CH-02 纸面走步。用 data/cache 里的 OKX 公共 K 线，比较改规则前后。

每个窗口单独从 10 U 起步。同时只开 1 单，保证金 50%，止损风险 2%，杠杆不超过通道上限。
费用是吃单 0.05% 加滑点 0.015%。同一根 15 分钟里先看止损。不改动 data/state.json。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from engine.broker import channel_equity, open_from_signal, sample_equity
from engine.decide import build_feature_rows, decide_impulse, decide_ta
from engine.metrics import max_drawdown, profit_factor
from engine.sim import TF_1H, _cooling, _enrich, _loss_cooled, _size, maintain_symbol
from engine.store import fresh_state
from engine.timeutil import fmt_bj

CACHE = ROOT / "data" / "cache"
TF_15 = 15 * 60_000

# 改规则之前的动量参数。12 小时突破那一支没有动。
OLD = dict(
    er_min=0.0,
    ret8_max=0.04,
    ext_max=0.018,
    cont_ext=0.008,
    leg_min=0.015,
    noise_atr=0.0,
    noise_atr1h=0.0,
    climax=None,
    ema_max=None,
    allow_near=True,
    tighten=True,
    tp1_r=1.05,
    tp2_r=2.1,
    min_net_r=0.0,
)


def _read(inst: str, suffix: str) -> list:
    path = CACHE / f"{inst}_{suffix}.json"
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def load_market() -> dict:
    symbols = json.loads((CACHE / "symbols.json").read_text(encoding="utf-8"))
    data = {}
    for inst in symbols:
        bars15 = [b for b in _read(inst, "15m") if b.get("confirm", True)]
        if len(bars15) < 400:
            continue
        data[inst] = {
            "15m": bars15,
            "1H": [b for b in _read(inst, "1H") if b.get("confirm", True)],
            "4H": [b for b in _read(inst, "4H") if b.get("confirm", True)],
            "funding": _read(inst, "funding"),
        }
    return data


def prepare(data: dict, specs: dict) -> tuple[dict, dict, int, int]:
    feats, qvol = {}, {}
    t0, t1 = 10**18, 0
    for inst, pack in data.items():
        rows = build_feature_rows(pack["15m"], pack["1H"], pack["4H"])
        if len(rows) < 80:
            continue
        feats[inst] = {r["close_ts"]: r for r in rows}
        ct = float((specs.get(inst) or {}).get("ctVal") or 0)
        by_close = {}
        if ct > 0:
            window, acc = [], 0.0
            for b in pack["15m"]:
                usd = b["vol"] * ct * b["c"]
                window.append(usd)
                acc += usd
                if len(window) > 96:
                    acc -= window.pop(0)
                by_close[b["ts"] + TF_15] = acc
        qvol[inst] = by_close
        t0 = min(t0, rows[0]["close_ts"])
        t1 = max(t1, rows[-1]["close_ts"])
    return feats, qvol, t0, t1


def bounds(t0: int, t1: int) -> dict[str, tuple[int, int]]:
    span = t1 - t0
    a = t0 + int(span * 0.50)
    b = t0 + int(span * 0.75)
    return {"IS": (t0, a), "Val": (a, b), "OOS": (b, t1 + 1)}


def _asof(series, ts, ptr):
    i = ptr[0]
    rate = ptr[1] if len(ptr) > 1 else None
    while i < len(series) and series[i]["ts"] <= ts:
        rate = series[i]["rate"]
        i += 1
    ptr[:] = [i, rate]
    return rate


def _trips(closed: list[dict]) -> list[dict]:
    groups: dict[str, dict] = {}
    for ev in closed:
        g = ev.get("group") or ev.get("id")
        row = groups.setdefault(g, {"net": 0.0, "fees": 0.0, "R": 0.0, "model": ev.get("model")})
        row["net"] += float(ev.get("netPnl") or 0)
        row["fees"] += float(ev.get("fees") or 0)
        row["R"] += float(ev.get("R") or 0)
    return list(groups.values())


def replay(feats, data, qvol, start, end, params, cool_min: int) -> dict:
    state = fresh_state()
    for cid in ("ch01", "ch03", "ch04"):
        state["config"][cid]["autopilot"] = False
    state["config"]["ch02"]["autopilot"] = True
    state["config"]["ch02"]["lossCoolMin"] = cool_min
    state["channels"]["ch02"]["lossCoolMin"] = cool_min
    spec = {"ctVal": 0.001, "lotSz": 0.001, "minSz": 0.001, "tickSz": 0.0001}
    names = list(feats.keys())
    state["_specs"] = {inst: spec for inst in names}
    times = sorted({ts for inst in names for ts in feats[inst] if start <= ts < end})
    fund_ptr = {inst: [0] for inst in names}
    ch = state["channels"]["ch02"]
    for ts in times:
        marks = {}
        for inst in names:
            f = feats[inst].get(ts)
            if not f:
                continue
            marks[inst] = f["c"]
            bar = {"ts": f["ts"], "o": f["o"], "h": f["h"], "l": f["l"], "c": f["c"], "vol": 0}
            rate = _asof(data[inst]["funding"], ts, fund_ptr[inst])
            state["marks"] = marks
            maintain_symbol(state, inst, bar, ts, f["atr"] or 0, f.get("atr1h") or 0, rate)
        state["marks"] = marks
        if not marks:
            continue
        sample_equity(ch, channel_equity(ch, marks), ts, None)
        for inst in names:
            f = feats[inst].get(ts)
            if not f:
                continue
            if _loss_cooled(state, "ch02", ts) or _cooling(ch, inst, ts, 3 * TF_1H):
                continue
            if any(p["instId"] == inst for p in ch["positions"]) or any(p["instId"] == inst for p in ch["plans"]):
                continue
            sig = decide_ta(f)
            if not sig:
                sig, _why = decide_impulse(f, quote_vol=qvol.get(inst, {}).get(ts), **params)
            if not sig:
                continue
            qty, margin, lev, _why = _size(state, "ch02", sig["entry"], sig["sl"], 1.0, inst=inst)
            if qty <= 0:
                continue
            packed = _enrich(sig, inst, qty, margin, lev, ts, ts + 6 * TF_1H, True)
            open_from_signal(state, "ch02", packed, ts, radar=True)
    if times:
        sample_equity(ch, channel_equity(ch, state.get("marks") or {}), times[-1], None)
    state.pop("marks", None)
    state.pop("_specs", None)
    return state


def report(state, start, end) -> dict:
    ch = state["channels"]["ch02"]
    trips = _trips(ch["closed"])
    nets = [t["net"] for t in trips]
    wins = sum(1 for n in nets if n > 0)
    curve = [10.0] + [p["eq"] for p in ch["curve"]]
    final = curve[-1]
    pf = profit_factor(nets) if nets else None
    return {
        "window": f"{fmt_bj(start)} → {fmt_bj(end)}",
        "net": round(final - 10.0, 4),
        "trades": len(trips),
        "impulse": sum(1 for t in trips if t["model"] == "IMPULSE"),
        "ta": sum(1 for t in trips if t["model"] != "IMPULSE"),
        "winRate": round(wins / len(trips), 4) if trips else None,
        "pf": None if pf is None or pf == float("inf") else round(pf, 3),
        "maxDd": round(max_drawdown(curve), 4),
        "fees": round(sum(t["fees"] for t in trips), 4),
        "open": len([p for p in ch["positions"] if p.get("qty", 0) > 0]),
    }


def main() -> None:
    if not (CACHE / "symbols.json").exists():
        print("缺少 data/cache。先跑 scripts/fetch_long.py，并让 symbols.json 带上要回放的合约。")
        return
    specs = {}
    spec_path = CACHE / "specs.json"
    if spec_path.exists():
        specs = json.loads(spec_path.read_text(encoding="utf-8"))
    data = load_market()
    feats, qvol, t0, t1 = prepare(data, specs)
    parts = bounds(t0, t1)
    print(f"样本 {fmt_bj(t0)} → {fmt_bj(t1)}  合约 {len(feats)}")
    for seg, (start, end) in parts.items():
        for name, params, cool in (("baseline", OLD, 0), ("new", {}, 60)):
            state = replay(feats, data, qvol, start, end, params, cool)
            row = report(state, start, end)
            row["name"] = f"{seg}:{name}"
            print(json.dumps(row, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
