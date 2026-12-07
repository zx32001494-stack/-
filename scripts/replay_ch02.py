#!/usr/bin/env python3
"""CH-02 走步。参数已经按样本内网格写死，这里只重跑三个窗口。

旧规则：收盘吃单，止损也是吃单加滑点。
新规则：post-only 回踩。开仓费用挂单 0.02%，另一行用 0.005%。止损仍是吃单加滑点。
不改 data/state.json。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from engine.broker import channel_equity, sample_equity
from engine.config import MAKER, MAKER_LOW
from engine.metrics import max_drawdown, profit_factor
from engine.sim import maintain_symbol, place_ch02, settle_ch02_bar
from engine.store import fresh_state
from engine.timeutil import fmt_bj
import engine.config as cfg

CACHE = ROOT / "data" / "cache"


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
    from engine.decide import build_feature_rows

    feats, qvol = {}, {}
    t0, t1 = 10**18, 0
    tf = 15 * 60_000
    for inst, pack in data.items():
        rows = build_feature_rows(pack["15m"], pack["1H"], pack["4H"])
        if len(rows) < 80:
            continue
        feats[inst] = {r["close_ts"]: r for r in rows}
        ct = float((specs.get(inst) or {}).get("ctVal") or 0)
        by_close, window, acc = {}, [], 0.0
        if ct > 0:
            for b in pack["15m"]:
                usd = b["vol"] * ct * b["c"]
                window.append(usd)
                acc += usd
                if len(window) > 96:
                    acc -= window.pop(0)
                by_close[b["ts"] + tf] = acc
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


def _report(state, start, end) -> dict:
    ch = state["channels"]["ch02"]
    groups: dict[str, dict] = {}
    for ev in ch["closed"]:
        g = ev.get("group") or ev.get("id")
        row = groups.setdefault(g, {"net": 0.0, "fees": 0.0, "model": ev.get("model")})
        row["net"] += float(ev.get("netPnl") or 0)
        row["fees"] += float(ev.get("fees") or 0)
    trips = list(groups.values())
    nets = [t["net"] for t in trips]
    wins = sum(1 for n in nets if n > 0)
    curve = [10.0] + [p["eq"] for p in ch["curve"]]
    pf = profit_factor(nets) if nets else None
    return {
        "window": f"{fmt_bj(start)} → {fmt_bj(end)}",
        "net": round(curve[-1] - 10.0, 4),
        "trades": len(trips),
        "impulse": sum(1 for t in trips if t["model"] == "IMPULSE"),
        "ta": sum(1 for t in trips if t["model"] != "IMPULSE"),
        "winRate": round(wins / len(trips), 4) if trips else None,
        "pf": None if pf is None or pf == float("inf") else round(pf, 3),
        "maxDd": round(max_drawdown(curve), 4),
        "fees": round(sum(t["fees"] for t in trips), 4),
        "open": len([p for p in ch["positions"] if p.get("qty", 0) > 0]),
    }


def run(feats, data, qvol, start, end, mode: str, maker: float) -> dict:
    state = fresh_state()
    for cid in ("ch01", "ch03", "ch04"):
        state["config"][cid]["autopilot"] = False
    state["config"]["ch02"]["autopilot"] = True
    state["config"]["ch02"]["entryMode"] = mode
    state["config"]["ch02"]["makerRate"] = maker
    state["config"]["ch02"]["lossCoolMin"] = 60
    state["channels"]["ch02"]["lossCoolMin"] = 60
    spec = {"ctVal": 0.001, "lotSz": 0.001, "minSz": 0.001, "tickSz": 0.0000001}
    names = list(feats)
    state["_specs"] = {inst: spec for inst in names}
    times = sorted({ts for inst in names for ts in feats[inst] if start <= ts < end})
    fund = {inst: [0] for inst in names}
    ch = state["channels"]["ch02"]
    for ts in times:
        marks = {}
        for inst in names:
            f = feats[inst].get(ts)
            if not f:
                continue
            marks[inst] = f["c"]
            bar = {"ts": f["ts"], "o": f["o"], "h": f["h"], "l": f["l"], "c": f["c"]}
            rate = _asof(data[inst]["funding"], ts, fund[inst])
            state["marks"] = marks
            maintain_symbol(state, inst, bar, ts, f.get("atr") or 0, f.get("atr1h") or 0, rate)
        state["marks"] = marks
        if marks:
            sample_equity(ch, channel_equity(ch, marks), ts, None)
        for inst in names:
            f = feats[inst].get(ts)
            if not f:
                continue
            if mode == "limit":
                settle_ch02_bar(state, inst, f, ts)
            place_ch02(state, inst, f, ts, qvol.get(inst, {}).get(ts))
    if times:
        sample_equity(ch, channel_equity(ch, state.get("marks") or {}), times[-1], None)
    return _report(state, start, end)


def main() -> None:
    if not (CACHE / "symbols.json").exists():
        print("缺少 data/cache/symbols.json")
        return
    specs = {}
    spec_path = CACHE / "specs.json"
    if spec_path.exists():
        specs = json.loads(spec_path.read_text(encoding="utf-8"))
    data = load_market()
    feats, qvol, t0, t1 = prepare(data, specs)
    print(f"样本 {fmt_bj(t0)} → {fmt_bj(t1)}  合约 {len(feats)}", flush=True)
    _ = cfg.CH02_PULL
    for seg, (start, end) in bounds(t0, t1).items():
        for name, mode, maker in (
            ("old", "market", 0.0),
            ("maker20", "limit", MAKER),
            ("maker05", "limit", MAKER_LOW),
        ):
            row = run(feats, data, qvol, start, end, mode, maker)
            row["name"] = f"{seg}:{name}"
            print(json.dumps(row, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
