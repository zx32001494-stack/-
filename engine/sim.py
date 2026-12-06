"""回测与实盘共用的撮合一步：先处理持仓，再产生新信号。"""

from __future__ import annotations

from .broker import (
    channel_equity,
    fill_plans,
    learn_watch,
    manage_position,
    maybe_scale,
    open_from_signal,
    settle_funding,
)
from .config import CORE_INST
from .indicators import atr
from .signals import aegis_signal, dual_signal, liquidity_signal, ta_signal

TF_15 = 15 * 60 * 1000
TF_1H = 60 * 60 * 1000


def _size(state: dict, channel: str, entry: float, sl: float | None = None, frac: float = 1.0) -> tuple[float, float, int]:
    """按止损距离把单笔亏损封在 riskPct，保证金再封顶。"""
    ch = state["channels"][channel]
    marks = dict(state.get("marks") or {})
    for p in ch["positions"]:
        marks.setdefault(p["instId"], p["entry"])
    eq = max(channel_equity(ch, marks), 1000.0)
    cfg = state["config"][channel]
    lev = int(cfg["leverage"])
    risk_pct = float(cfg.get("riskPct") or 0.004) * frac
    if sl and entry and abs(entry - sl) > 0:
        qty = (eq * risk_pct) / abs(entry - sl)
    else:
        qty = eq * float(cfg["marginPct"]) * lev / entry if entry else 0
    margin = qty * entry / lev if lev and entry else 0
    cap = eq * float(cfg["marginPct"])
    if cap > 0 and margin > cap:
        qty *= cap / margin
        margin = cap
    return qty, margin, lev


def _enabled(state: dict, channel: str) -> bool:
    """未通过样本外验证的通道默认不开新仓。研究回测会打开 research 开关。"""
    if state.get("research"):
        return True
    return bool(state["config"].get(channel, {}).get("verified"))


def _cooling(ch: dict, inst: str, now: int, gap: int) -> bool:
    last = ch["cooldown"].get(inst) or 0
    return now - last < gap


def _enrich(sig: dict, inst: str, qty: float, margin: float, lev: int, now: int, expiry: int, radar: bool) -> dict:
    out = dict(sig)
    out.update(
        {
            "instId": inst,
            "symbol": inst.split("-")[0],
            "qty": qty,
            "margin": margin,
            "leverage": lev,
            "expiry": expiry,
            "createdAt": now,
            "radar": radar,
        }
    )
    if sig.get("layer2"):
        q2, m2, _ = (0, 0, lev)
        out["layer2"] = sig["layer2"]
        out["layer2Qty"] = sig.get("layer2Qty") or 0
        out["layer2Margin"] = m2
    return out


def maintain_symbol(state: dict, inst: str, bar: dict, now: int, atr15: float, atr1h: float, funding: float | None) -> None:
    for channel, a in (
        ("ch01", atr15),
        ("ch02", atr15),
        ("ch03", atr1h or atr15),
        ("ch04", atr1h or atr15),
    ):
        ch = state["channels"][channel]
        for pos in list(ch["positions"]):
            if pos["instId"] != inst or pos.get("qty", 0) <= 0:
                continue
            if funding is not None:
                settle_funding(pos, funding, bar["c"], now)
            if channel == "ch01":
                maybe_scale(ch, state, pos, bar["l"] if pos["side"] == "long" else bar["h"], now)
            manage_position(ch, state, pos, bar, now, a)
        fill_plans(state, channel, inst, bar, now)


def consider_entries(state: dict, inst: str, bundle: dict, now: int, *, allow_15m: bool, allow_1h: bool, log_reject: bool) -> None:
    learning = state["learning"]["components"]
    symbol = inst.split("-")[0]
    bars15 = bundle.get("15m") or []
    bars1h = bundle.get("1H") or []
    bars4h = bundle.get("4H") or []
    if allow_15m and len(bars15) >= 60 and len(bars1h) >= 60:
        _try_liquidity(state, inst, bars15, bars1h, bars4h, now)
        _try_ta(state, inst, bars15, bars1h, bars4h, bundle, learning, now)
    if allow_1h and len(bars1h) >= 60:
        _try_dual(state, inst, bars15, bars1h, bars4h, learning, now, log_reject, symbol, bundle)
        _try_aegis(state, inst, bars15, bars1h, bars4h, bundle, learning, now, symbol)


def try_liquidity_v3(state, inst, bars1m, bars15, bars1h, bars4h, now) -> dict | None:
    """流动性 v3 纸面开仓：1m 扫单收回 + 1H 顺势，规则与 scripts/wf_liq3.py 走步回测相同。"""
    from . import liq3
    from .accounting import side_cost

    ch = state["channels"]["ch01"]
    if not _enabled(state, "ch01"):
        return None
    if liq3.LIVE_SYMBOLS and inst.split("-")[0] not in liq3.LIVE_SYMBOLS:
        return None
    p = liq3.params()
    if _cooling(ch, inst, now, int(p["cooldown_min"]) * 60_000):
        return None
    if any(x["instId"] == inst for x in ch["positions"]):
        return None
    if len([x for x in ch["positions"] if x.get("qty", 0) > 0]) >= int(p["max_pos"]):
        return None
    sig = liq3.live_signal(inst, bars1m, bars15, bars1h, bars4h, now)
    if not sig:
        return None
    entry, sl = sig["entry"], sig["sl"]
    # 风险本金 = 本金 + 已实现盈亏（只用已实现利润放大）
    realized = sum(t.get("netPnl", 0) for t in ch["closed"])
    from .config import BASE_EQUITY

    risk_base = max(BASE_EQUITY * 0.5, BASE_EQUITY + realized)
    qty = risk_base * p["risk_pct"] / abs(entry - sl)
    notional = qty * entry
    cap = risk_base * p["margin_cap"] * p["lev_cap"]
    used = sum(x["entry"] * x["qty"] for x in ch["positions"])
    room = min(cap, risk_base * p["lev_cap"] - used)
    if room <= 0:
        return None
    if notional > room:
        qty *= room / notional
        notional = room
    lev = int(p["lev_cap"])
    st = liq3.exit_state(sig["side"], entry, sl, now, p)
    packed = {
        "side": sig["side"], "entry": entry, "sl": sl, "tp1": st["tp1"], "tp2": 0.0,
        "order": "market", "model": "SWEEP-1m", "grade": "A", "score": 70,
        "setup": "1H 顺势 · 1m 扫单收回", "note": f"扫单收回 · 止损 {sig['dist']*100:.2f}%",
        "components": {f"ch01.{k}": 1 for k, on in sig["feats"].items() if on},
    }
    packed = _enrich(packed, inst, qty, notional / lev, lev, now, now + int(p["max_hold_min"]) * 60_000, False)
    packed["layer2Qty"] = 0
    pos = open_from_signal(state, "ch01", packed, now, radar=False)
    if pos is not None:
        pos["v3"] = st
        pos["v3Atr1h"] = sig.get("atr1h") or 0.0
        pos["v3Trend"] = sig.get("trend") or 0
        _ = side_cost
    return pos


def _try_liquidity(state, inst, bars15, bars1h, bars4h, now) -> None:
    """旧版 15m 流动性已由 v3（runtime 里用 1m 调 try_liquidity_v3）替代。"""
    return
    ch = state["channels"]["ch01"]
    if not _enabled(state, "ch01"):
        return
    if _cooling(ch, inst, now, 3 * TF_1H):
        return
    if any(p["instId"] == inst for p in ch["positions"]):
        return
    from .decide import build_feature_rows, decide_liquidity

    rows = build_feature_rows(bars15, bars1h, bars4h)
    sig = decide_liquidity(rows[-1]) if rows else None
    if not sig:
        return
    qty, margin, lev = _size(state, "ch01", sig["entry"], sig["sl"], 1.0)
    if qty <= 0:
        return
    sig = _enrich(sig, inst, qty, margin, lev, now, now + 6 * TF_1H, False)
    sig["layer2Qty"] = 0
    sig["radar"] = False
    open_from_signal(state, "ch01", sig, now, radar=False)
    learn_watch(state, "ch01", inst, sig["side"], sig["entry"], sig.get("components") or {}, now, 8 * TF_15)


def _try_ta(state, inst, bars15, bars1h, bars4h, bundle, learning, now) -> None:
    ch = state["channels"]["ch02"]
    if not _enabled(state, "ch02"):
        return
    if _cooling(ch, inst, now, 3 * TF_1H):
        return
    if any(p["instId"] == inst for p in ch["positions"]) or any(p["instId"] == inst for p in ch["plans"]):
        return
    from .decide import build_feature_rows, decide_ta

    rows = build_feature_rows(bars15, bars1h, bars4h)
    sig = decide_ta(rows[-1]) if rows else None
    _ = (bundle, learning)
    if not sig:
        return
    qty, margin, lev = _size(state, "ch02", sig["entry"], sig["sl"], 1.0)
    if qty <= 0:
        return
    sig = _enrich(sig, inst, qty, margin, lev, now, now + 6 * TF_1H, True)
    if sig["order"] == "limit":
        ch["plans"] = [p for p in ch["plans"] if p["instId"] != inst]
        if len(ch["plans"]) >= 12:
            ch["plans"] = ch["plans"][-11:]
        ch["plans"].append(sig)
        from .broker import _log, _push_event

        _push_event(ch, now, f"挂单 {sig['symbol']} {sig['side']} @{sig['entry']:.6g} · {sig['score']:.0f}分", "OPEN")
        _log(ch, state, now, f"PLAN {sig['symbol']} {sig['note']}", inst, "ch02")
    else:
        open_from_signal(state, "ch02", sig, now, radar=True)
    learn_watch(state, "ch02", inst, sig["side"], sig["entry"], sig.get("components") or {}, now, 8 * TF_15)


def _try_dual(state, inst, bars15, bars1h, bars4h, learning, now, log_reject, symbol, bundle) -> None:
    ch = state["channels"]["ch03"]
    if not _enabled(state, "ch03"):
        return
    if _cooling(ch, inst, now, 6 * TF_1H):
        return
    if any(p["instId"] == inst for p in ch["positions"]):
        return
    from .decide import build_feature_rows, decide_dual

    rows = build_feature_rows(bars15, bars1h, bars4h)
    feat = rows[-1] if rows else None
    sig, reject = (None, None)
    if feat and feat.get("hour_close"):
        sig, reject = decide_dual(feat)
    _ = learning
    if reject:
        ch["scan"]["filtered"] = ch["scan"].get("filtered", 0) + 1
        if log_reject and ("槽位" in reject or "成本" in reject or "止损" in reject):
            from .broker import _log

            _log(ch, state, now, f"FILTERED {symbol} · {reject}", inst, "ch03")
        return
    if not sig:
        return
    qty, margin, lev = _size(state, "ch03", sig["entry"], sig["sl"], 1.0)
    sig = _enrich(sig, inst, qty, margin, lev, now, now + TF_1H, True)
    sig["tier"] = (bundle.get("tier") or sig.get("tier") or "")
    opened = open_from_signal(state, "ch03", sig, now, radar=True)
    if opened:
        learn_watch(state, "ch03", inst, sig["side"], sig["entry"], sig.get("components") or {}, now, 8 * TF_1H)


def _try_aegis(state, inst, bars15, bars1h, bars4h, bundle, learning, now, symbol) -> None:
    ch = state["channels"]["ch04"]
    if not _enabled(state, "ch04"):
        return
    if _cooling(ch, inst, now, 8 * TF_1H):
        return
    if any(p["instId"] == inst for p in ch["positions"]):
        return
    from .decide import build_feature_rows, decide_aegis

    rows = build_feature_rows(bars15, bars1h, bars4h)
    feat = rows[-1] if rows else None
    sig = None
    if feat and feat.get("hour_close"):
        sig = decide_aegis(feat, bundle.get("oiChg"), bundle.get("funding"))
    _ = learning
    if not sig:
        return
    qty, margin, lev = _size(state, "ch04", sig["entry"], sig["sl"], 1.0)
    # 杠杆与保证金以配置为准（默认 3x / 18%）
    sig = _enrich(sig, inst, qty, margin, lev, now, now + TF_1H, True)
    note_oi = bundle.get("oiUsd")
    if note_oi:
        sig["note"] = f"OI ${note_oi/1e6:.0f}M · {sig['note']}"
    opened = open_from_signal(state, "ch04", sig, now, radar=True)
    if opened:
        from .broker import _log, _push_event

        same = sum(1 for p in ch["positions"] if p["side"] == opened["side"])
        _push_event(
            ch,
            now,
            f"智能体研判 · 置信度 {sig['score']:.0f} · {sig['setup']} · 同向 {same}/3",
            "OPEN",
            "研判",
        )
        learn_watch(state, "ch04", inst, sig["side"], sig["entry"], sig.get("components") or {}, now, 8 * TF_1H)
        _log(ch, state, now, f"SIGNAL {symbol} {sig['setup']} {sig['score']:.1f}", inst, "ch04")


def slice_visible(series: list[dict], close_ts: int, tf_ms: int, ptr: int) -> tuple[int, list[dict]]:
    n = len(series)
    while ptr < n and series[ptr]["ts"] + tf_ms <= close_ts:
        ptr += 1
    return ptr, series[:ptr]
