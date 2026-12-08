#!/usr/bin/env python3
"""总账户只接 4 小时回踩，比较最多 2 仓和最多 4 仓。

40U，每笔保证金 20%，风险 2%，总保证金不超过 80%。
这支脚本固定变体 B 之前的参数，用来对照最多 2 仓和最多 4 仓。
费用是吃单 0.05% 加滑点 0.015%。1 分钟和持仓量历史不在这批缓存里。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from engine.broker import channel_equity, manage_position, open_from_signal
from engine.decide import build_feature_rows, decide_dual
from engine.metrics import profit_factor
from engine.sim import _cooling, _enrich, _loss_cooled, _size, _source_cooled
from engine.slow import build_4h_rows, slow_4h_signal
from engine.store import fresh_state
from engine.timeutil import fmt_bj

CACHE = ROOT / "data" / "cache"
SYMS = ["BTC","ETH","SOL","BNB","XRP","DOGE","ADA","LINK","AVAX","LTC","DOT","ATOM","BCH","FIL","NEAR","TRX","APT","ARB","OP","SUI"]
FAST, MID, SLOW = 20, 50, 100
ADX, ATR = 18.0, 3.0
HOLD = 90 * 24 * 3600 * 1000
GAP4 = 4 * 3600 * 1000
GAP3 = 6 * 3600 * 1000
NAMES = {"ch02": "4H回踩", "ch03": "1H双轨"}


def read(inst: str, suffix: str) -> list[dict]:
    path = CACHE / f"{inst}_{suffix}.json"
    if not path.exists():
        return []
    return [b for b in json.loads(path.read_text(encoding="utf-8")) if b.get("confirm", True)]


def load_4h():
    rows4 = {}
    sigs = {"ch02": []}
    for s in SYMS:
        inst = f"{s}-USDT-SWAP"
        built = build_4h_rows(read(inst, "4H"), read(inst, "1D"), FAST, MID, SLOW)
        rows4[inst] = {r["close_ts"]: r for r in built}
        for row in built:
            sig, _why = slow_4h_signal(row, adx_min=ADX, atr_mult=ATR)
            if sig:
                sigs["ch02"].append((row["close_ts"], inst, sig))
    sigs["ch02"].sort(key=lambda x: (x[0], SYMS.index(x[1].split("-")[0])))
    return rows4, {}, {}, sigs


def load():
    rows4, bars15, atr1 = {}, {}, {}
    sigs = {"ch02": [], "ch03": []}
    for s in SYMS:
        inst = f"{s}-USDT-SWAP"
        b4, b1 = read(inst, "4H"), read(inst, "1D")
        built = build_4h_rows(b4, b1, FAST, MID, SLOW)
        rows4[inst] = {r["close_ts"]: r for r in built}
        for row in built:
            sig, _why = slow_4h_signal(row, adx_min=ADX, atr_mult=ATR)
            if sig:
                sigs["ch02"].append((row["close_ts"], inst, sig))
        b15, bh = read(inst, "15m"), read(inst, "1H")
        if len(b15) < 80 or len(bh) < 80:
            print("no 15m", inst, flush=True)
            continue
        print("features", inst, flush=True)
        bars15[inst] = {b["ts"] + 15 * 60_000: b for b in b15}
        atr1[inst] = {}
        for f in build_feature_rows(b15, bh, b4):
            if not f.get("hour_close"):
                continue
            atr1[inst][f["close_ts"]] = float(f.get("atr1h") or f.get("atr") or 0)
            sig, _why = decide_dual(f)
            if sig:
                sigs["ch03"].append((f["close_ts"], inst, sig))
    for src in sigs:
        sigs[src].sort(key=lambda x: (x[0], SYMS.index(x[1].split("-")[0])))
    return rows4, bars15, atr1, sigs


def replay(channel: str, start: int, end: int, rows4, bars15, atr1, sigs, max_pos: int | None = None, sources: set[str] | None = None) -> dict:
    state = fresh_state()
    for cid in ("ch00", "ch01", "ch02", "ch03", "ch04"):
        state["config"][cid]["autopilot"] = cid == channel
    if max_pos:
        state["config"][channel]["maxPos"] = int(max_pos)
    # 实盘默认已经是变体 B。这里仍按写这份对照时的 2%、不加仓、不减半来跑。
    pinned = state["config"][channel]
    pinned["riskPct"] = 0.02
    pinned["sideCap"] = 0
    pinned["pyramid"] = {"adds": 0, "r": 1.0, "size": 1.0}
    pinned["eqFilter"] = {"mode": "off", "n": 3, "scale": 0.5}
    state["channels"][channel]["lossCoolMin"] = 60
    state["channels"][channel]["lossCoolCount"] = 2
    spec = {"ctVal": 0.001, "lotSz": 0.001, "minSz": 0.001, "tickSz": 1e-8}
    insts = [f"{s}-USDT-SWAP" for s in SYMS]
    state["_specs"] = {inst: spec for inst in insts}
    ch = state["channels"][channel]
    base = float(state["config"][channel]["equity"])
    pending = []
    for src, rows in sigs.items():
        if sources is not None and src not in sources:
            continue
        if channel != "ch00" and src != "ch02":
            continue
        pending.extend((ts, src, inst, sig) for ts, inst, sig in rows if start <= ts < end)
    pending.sort(key=lambda x: (x[0], 0 if x[1] == "ch02" else 1, SYMS.index(x[2].split("-")[0])))
    times = {ts for inst in insts for ts in rows4[inst] if start <= ts < end}
    if channel == "ch00" and sources and "ch03" in sources:
        for inst, book in bars15.items():
            times.update(ts for ts in book if start <= ts < end)
    times = sorted(times)
    pi = 0
    last_px: dict[str, float] = {}
    last_atr: dict[str, float] = {}
    peak = base
    max_dd = 0.0
    ti = 0
    while ti < len(times) or pi < len(pending):
        bar_ts = times[ti] if ti < len(times) else None
        sig_ts = pending[pi][0] if pi < len(pending) else None
        ts = bar_ts if sig_ts is None else sig_ts if bar_ts is None else min(bar_ts, sig_ts)
        if bar_ts == ts:
            ti += 1
        marks = dict(last_px)
        if bar_ts == ts:
            for inst in insts:
                row = rows4[inst].get(ts)
                bar = bars15.get(inst, {}).get(ts) if channel == "ch00" else None
                if ts in atr1.get(inst, {}):
                    last_atr[inst] = atr1[inst][ts]
                if row:
                    marks[inst] = row["c"]
                    last_px[inst] = row["c"]
                elif bar:
                    marks[inst] = bar["c"]
                    last_px[inst] = bar["c"]
                pos = next((p for p in ch["positions"] if p["instId"] == inst and p.get("qty", 0) > 0), None)
                if pos is None:
                    continue
                src = pos.get("source") or "ch02"
                if src == "ch03" and bar:
                    manage_position(
                        ch, state, pos,
                        {"ts": bar["ts"], "o": bar["o"], "h": bar["h"], "l": bar["l"], "c": bar["c"]},
                        ts, last_atr.get(inst) or 0.0,
                    )
                elif src != "ch03" and row and pos.get("exitMode") == "slow":
                    manage_position(
                        ch, state, pos,
                        {
                            "ts": row["ts"], "o": row["o"], "h": row["h"], "l": row["l"], "c": row["c"],
                            "atrSlow": row["atr"], "trendDaily": row["trend"],
                        },
                        ts, row["atr"],
                    )
        eq = channel_equity(ch, marks) if marks else base
        if eq > peak:
            peak = eq
        if peak > 0:
            max_dd = max(max_dd, (peak - eq) / peak)
        while pi < len(pending) and pending[pi][0] == ts:
            _ts, src, inst, sig = pending[pi]
            pi += 1
            if any(p.get("qty", 0) > 0 and p["instId"] == inst for p in ch["positions"]):
                continue
            if _loss_cooled(state, channel, ts) or (channel == "ch00" and _source_cooled(ch, src, ts)):
                continue
            if _cooling(ch, inst, ts, GAP3 if src == "ch03" else GAP4):
                continue
            qty, margin, lev, _w = _size(state, channel, sig["entry"], sig["sl"], 1.0, inst=inst, lev_cap=5)
            if qty <= 0:
                continue
            packed = _enrich(dict(sig), inst, qty, margin, lev, ts, ts + HOLD, True)
            packed["source"] = src
            packed["sourceName"] = NAMES.get(src, src)
            open_from_signal(state, channel, packed, ts, radar=True)
    eq = channel_equity(ch, last_px) if last_px else ch["cash"]
    if eq > peak:
        peak = eq
    if peak > 0:
        max_dd = max(max_dd, (peak - eq) / peak)
    groups: dict[str, dict] = {}
    by_src: dict[str, int] = {}
    for ev in ch["closed"]:
        g = groups.setdefault(ev.get("group") or ev["id"], {"net": 0.0, "fees": 0.0, "source": ev.get("source") or ""})
        g["net"] += ev["netPnl"]
        g["fees"] += ev["fees"]
    for g in groups.values():
        by_src[g["source"]] = by_src.get(g["source"], 0) + 1
    nets = [g["net"] for g in groups.values()]
    wins = sum(1 for n in nets if n > 0)
    pf = profit_factor(nets) if nets else None
    return {
        "window": f"{fmt_bj(start)} → {fmt_bj(end)}",
        "net": round(eq - base, 4),
        "trades": len(nets),
        "winRate": round(wins / len(nets), 4) if nets else None,
        "pf": None if pf is None or pf == float("inf") else round(pf, 3),
        "maxDd": round(max_dd, 4),
        "fees": round(sum(g["fees"] for g in groups.values()), 4),
        "open": len([p for p in ch["positions"] if p.get("qty", 0) > 0]),
        "bySource": by_src,
    }


def main() -> None:
    if not (CACHE / "BTC-USDT-SWAP_4H.json").exists():
        print("缺少 data/cache 里的 4H K 线")
        return
    rows4, bars15, atr1, sigs = load_4h()
    btc = rows4["BTC-USDT-SWAP"]
    t0, t1 = min(btc), max(btc)
    is_end = t0 + int((t1 - t0) * 0.50)
    val_end = t0 + int((t1 - t0) * 0.75)
    print("span", fmt_bj(t0), fmt_bj(t1), "ch02", len(sigs["ch02"]), flush=True)
    legs = {"IS": (t0, is_end), "Val": (is_end, val_end), "OOS": (val_end, t1 + 1)}
    for n in (2, 4):
        for seg, (a, b) in legs.items():
            row = replay("ch00", a, b, rows4, bars15, atr1, sigs, max_pos=n, sources={"ch02"})
            row["name"] = f"{seg}:4h:max{n}"
            print(json.dumps(row, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
