"""用已收盘的 OKX K 线做无前视回测。信号在收盘产生，下一根才开始管止损。"""

from __future__ import annotations

from .broker import channel_equity, sample_equity
from .indicators import atr, rvol
from .metrics import max_drawdown, profit_factor, split_nets
from .sim import TF_15, TF_1H, consider_entries, maintain_symbol, slice_visible
from .store import fresh_state

TF_4H = 4 * TF_1H


def _oi_feat(series: list[dict], close_ts: int) -> tuple[float | None, float | None, list[float]]:
    vis = [x for x in series if x["ts"] <= close_ts]
    if not vis:
        return None, None, []
    now = vis[-1]["oiUsd"]
    target = close_ts - TF_4H
    prev = None
    for x in vis:
        if x["ts"] <= target:
            prev = x["oiUsd"]
    chg = (now / prev - 1) if prev else None
    spark = [x["oiUsd"] for x in vis[-16:]]
    return chg, now, spark


def _fund(series: list[dict], close_ts: int) -> float | None:
    rate = None
    for x in series:
        if x["ts"] <= close_ts:
            rate = x["rate"]
        else:
            break
    return rate


def run_backtest(data: dict, state: dict | None = None) -> dict:
    state = state or fresh_state()
    insts = [k for k, v in data.items() if v.get("15m")]
    ptr = {inst: {"15m": 0, "1H": 0, "4H": 0} for inst in insts}
    times = sorted({b["ts"] for inst in insts for b in data[inst]["15m"]})
    last_px: dict[str, float] = {}
    if times:
        for cid, ch in state["channels"].items():
            if not ch["curve"]:
                sample_equity(ch, ch["cash"], times[0], None)
    for ts in times:
        close_ts = ts + TF_15
        bundles = {}
        for inst in insts:
            pack = data[inst]
            p15, vis15 = slice_visible(pack.get("15m") or [], close_ts, TF_15, ptr[inst]["15m"])
            ptr[inst]["15m"] = p15
            if not vis15 or vis15[-1]["ts"] != ts:
                continue
            p1, vis1 = slice_visible(pack.get("1H") or [], close_ts, TF_1H, ptr[inst]["1H"])
            ptr[inst]["1H"] = p1
            p4, vis4 = slice_visible(pack.get("4H") or [], close_ts, TF_4H, ptr[inst]["4H"])
            ptr[inst]["4H"] = p4
            oi_chg, oi_usd, spark = _oi_feat(pack.get("oi") or [], close_ts)
            bar = vis15[-1]
            last_px[inst] = bar["c"]
            bundles[inst] = {
                "bar": bar,
                "15m": vis15[-240:],
                "1H": vis1[-240:],
                "4H": vis4[-160:],
                "oiChg": oi_chg,
                "oiUsd": oi_usd,
                "funding": _fund(pack.get("funding") or [], close_ts),
                "sparkOi": spark,
            }
        btc = bundles.get("BTC-USDT-SWAP", {}).get("15m") or []
        btc_chg = 0.0
        if len(btc) > 96 and btc[-97]["c"]:
            btc_chg = btc[-1]["c"] / btc[-97]["c"] - 1
        hour = (ts // 60_000) % 60 == 45
        state["marks"] = last_px
        for inst, bdl in bundles.items():
            c15 = bdl["15m"]
            rs = 0.0
            if len(c15) > 96 and c15[-97]["c"]:
                rs = (c15[-1]["c"] / c15[-97]["c"] - 1) - btc_chg
            bdl["rs"] = rs
            bdl["rvol"] = rvol(c15) if len(c15) > 22 else 1.0
            a15 = atr(c15, 14) if len(c15) > 15 else 0.0
            a1 = atr(bdl["1H"], 14) if len(bdl["1H"]) > 15 else 0.0
            maintain_symbol(state, inst, bdl["bar"], close_ts, a15, a1, bdl["funding"])
            consider_entries(
                state,
                inst,
                bdl,
                close_ts,
                allow_15m=True,
                allow_1h=hour,
                log_reject=False,
            )
        if hour:
            btc_px = last_px.get("BTC-USDT-SWAP")
            for cid, ch in state["channels"].items():
                sample_equity(ch, channel_equity(ch, last_px), close_ts, btc_px if cid == "ch01" else None)
    if times:
        btc_px = last_px.get("BTC-USDT-SWAP")
        end = times[-1] + TF_15
        for cid, ch in state["channels"].items():
            sample_equity(ch, channel_equity(ch, last_px), end, btc_px if cid == "ch01" else None)
    state.pop("marks", None)
    return state


def summarize(state: dict) -> dict:
    from .config import BASE_EQUITY, CHANNELS

    rows = []
    for cid, meta in CHANNELS.items():
        ch = state["channels"][cid]
        nets = [t["netPnl"] for t in ch["closed"]]
        wins, losses, gp, gl = split_nets(nets)
        curve = [p["eq"] for p in ch["curve"]] or [BASE_EQUITY]
        final = curve[-1]
        rows.append(
            {
                "id": cid,
                "name": meta["name"],
                "final": final,
                "net": final - BASE_EQUITY,
                "returnPct": (final / BASE_EQUITY - 1) * 100,
                "wins": wins,
                "losses": losses,
                "trades": wins + losses,
                "winRate": (wins / (wins + losses)) if wins + losses else 0,
                "pf": profit_factor(nets),
                "maxDd": max_drawdown(curve),
                "fees": sum(t["fees"] for t in ch["closed"]) + sum(p.get("entryFeeLeft", 0) for p in ch["positions"]),
                "funding": sum(t["funding"] for t in ch["closed"]) + sum(p.get("funding", 0) for p in ch["positions"]),
                "open": len([p for p in ch["positions"] if p.get("qty", 0) > 0]),
            }
        )
    return {"channels": rows, "base": BASE_EQUITY}
