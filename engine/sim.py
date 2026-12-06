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


def realized_equity(state: dict, channel: str) -> float:
    """本金加上已经落袋的盈亏。浮动盈亏不参与加仓。"""
    from .store import channel_equity_base

    ch = state["channels"][channel]
    cfg = state["config"][channel]
    base = channel_equity_base(cfg)
    booked = sum(float(t.get("netPnl") or 0) for t in ch.get("closed") or [])
    return base + booked


def _margin_frac(cfg: dict, realized: float) -> float:
    """默认用通道的保证金比例。控制面板选了固定 USDT 时，按已实现权益折成比例。"""
    frac = float(cfg.get("marginPct") or 0.20)
    if cfg.get("marginMode") != "usdt":
        return frac
    try:
        fixed = float(cfg.get("marginUSDT") or 0)
    except (TypeError, ValueError):
        return frac
    if fixed > 0 and realized > 0:
        return fixed / realized
    return frac


def _size(state: dict, channel: str, entry: float, sl: float | None = None, frac: float = 1.0, inst: str | None = None) -> tuple[float, float, int, str]:
    """每单保证金是已实现权益的一半，名义价值 = 保证金 × 通道杠杆。有规格时按张取整。"""
    from .sizing import MAX_LEVERAGE, size_coin

    cfg = state["config"][channel]
    lev = min(MAX_LEVERAGE, int(cfg["leverage"]))
    _ = frac
    realized = realized_equity(state, channel)
    margin_frac = _margin_frac(cfg, realized)
    spec = (state.get("_specs") or {}).get(inst) if inst else None
    if inst and spec:
        coin, margin, used, why = size_coin(
            entry, sl or entry, realized, lev, spec,
            float(cfg.get("riskPct") or 0.02),
            cfg.get("maxMinNotional"),
            margin_frac,
        )
        if coin <= 0:
            return 0.0, 0.0, lev, why
        return coin, margin, used, ""
    if inst and state.get("_specs") is not None and not spec:
        return 0.0, 0.0, lev, "没有这个合约的面值"
    from .sizing import order_margin

    margin = order_margin(realized, margin_frac)
    qty = margin * lev / entry if entry else 0
    return qty, margin, lev, ""


def _enabled(state: dict, channel: str) -> bool:
    """纸面开仓看 autopilot。verified 只表示走步过线，不再单独挡住纸面。

    研究回测会打开 research 开关。实盘下单不走这里，仍要过 live_allowed。
    """
    if state.get("research"):
        return True
    cfg = state["config"].get(channel, {})
    if "autopilot" in cfg:
        return bool(cfg.get("autopilot"))
    return bool(cfg.get("verified"))


def _bump(ch: dict, reason: str) -> None:
    ch["scan"]["filtered"] = ch["scan"].get("filtered", 0) + 1
    bag = ch["scan"].setdefault("rejects", {})
    bag[reason] = bag.get(reason, 0) + 1


def _cooling(ch: dict, inst: str, now: int, gap: int) -> bool:
    last = ch["cooldown"].get(inst) or 0
    return now - last < gap


def _loss_cooled(state: dict, channel: str, now: int) -> bool:
    cfg = (state.get("config") or {}).get(channel) or {}
    if int(cfg.get("lossCoolMin") or 0) <= 0:
        return False
    return now < int(state["channels"][channel].get("lossCoolUntil") or 0)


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
    out["layer2"] = None
    out["layer2Qty"] = 0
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


def _latest_feature(bars15, bars1h, bars4h, bundle) -> dict | None:
    from .decide import build_feature_rows

    rows = build_feature_rows(bars15, bars1h, bars4h)
    feat = rows[-1] if rows else None
    if feat is None:
        return None
    quote = (bundle.get("ticker") or {}).get("quoteVol")
    if quote is not None:
        feat["quoteVol"] = quote
    return feat


def _put(verdicts: dict | None, channel: str, ran: bool, sig: dict | None, reason: str) -> None:
    if verdicts is None:
        return
    from .verdict import channel_verdict

    verdicts[channel] = channel_verdict(ran, sig, reason)


def consider_entries(state: dict, inst: str, bundle: dict, now: int, *, allow_15m: bool, allow_1h: bool, log_reject: bool, verdicts: dict | None = None) -> None:
    from .universe import LIQ_FLOOR

    learning = state["learning"]["components"]
    symbol = inst.split("-")[0]
    bars15 = bundle.get("15m") or []
    bars1h = bundle.get("1H") or []
    bars4h = bundle.get("4H") or []
    quote = (bundle.get("ticker") or {}).get("quoteVol")
    if quote is not None and float(quote) < LIQ_FLOOR:
        for cid in ("ch02", "ch03", "ch04"):
            _put(verdicts, cid, True, None, "流动性不足")
        return
    enough = len(bars15) >= 60 and len(bars1h) >= 60
    feat = _latest_feature(bars15, bars1h, bars4h, bundle) if enough else None
    if feat:
        _try_liquidity(state, inst, bars15, bars1h, bars4h, now)
        _try_ta(state, inst, feat, bundle, learning, now, open_bar=allow_15m, verdicts=verdicts)
        _try_dual(
            state, inst, feat, learning, now, log_reject, symbol, bundle,
            open_hour=allow_1h, open_bar=allow_15m, verdicts=verdicts,
        )
        _try_aegis(state, inst, feat, bundle, learning, now, symbol, open_hour=allow_1h, verdicts=verdicts)
        return
    if verdicts is not None:
        for cid in ("ch02", "ch03", "ch04"):
            _put(verdicts, cid, False, None, "K线不足")


def try_liquidity_v3(state, inst, bars1m, bars15, bars1h, bars4h, now, verdict: dict | None = None) -> dict | None:
    """流动性 v3 纸面开仓：1m 扫单收回 + 1H 顺势，规则与 scripts/wf_liq3.py 走步回测相同。"""
    from . import liq3
    from .accounting import side_cost
    from .config import CORE_INST

    def note(ran: bool, sig: dict | None, reason: str) -> None:
        if verdict is None:
            return
        from .verdict import channel_verdict

        verdict.clear()
        verdict.update(channel_verdict(ran, sig, reason))

    pool = liq3.LIVE_SYMBOLS or [item.split("-")[0] for item in CORE_INST]
    if inst.split("-")[0] not in pool:
        note(False, None, "不在流动性标的池")
        return None
    ch = state["channels"]["ch01"]
    p = liq3.params()
    # 上次看过的 1m 收盘时刻。步进间隔常常超过 4 分钟，用水位补上中间的信号，最多回看 3 小时。
    seen = state.setdefault("liq3Seen", {})
    prev = int(seen.get(inst) or 0)
    if prev <= 0:
        prev = now - 15 * 60_000
    else:
        prev = max(prev, now - 180 * 60_000)
    sig, why = liq3.live_signal(inst, bars1m, bars15, bars1h, bars4h, now, since_ms=prev)
    if bars1m:
        seen[inst] = bars1m[-1]["ts"] + 60_000
    display = None
    if sig:
        display = {
            "side": sig["side"],
            "entry": sig["entry"],
            "sl": sig["sl"],
            "score": 70,
            "grade": "A",
            "model": "SWEEP-1m",
            "setup": "震荡区间扫单收回" if (sig.get("feats") or {}).get("chop") else "1H 顺势 · 1m 扫单收回",
            "note": f"扫单收回 · 止损 {sig['dist']*100:.2f}%",
            "checks": [
                {"name": "扫单收回", "ok": True, "detail": "1m 扫过前高前低后收回"},
                {"name": "成本倍数", "ok": True, "detail": "TP1 按走步参数"},
            ],
        }
    if why == "data_short":
        note(False, None, "K线不足")
    elif why == "learn_gate":
        note(True, None, "学习门控未通过")
    else:
        note(True, display, "")
    if not _enabled(state, "ch01"):
        _bump(ch, "autopilot")
        return None
    if _loss_cooled(state, "ch01", now) or _cooling(ch, inst, now, int(p["cooldown_min"]) * 60_000):
        if display:
            note(True, display, "冷却中，本轮不开新仓")
        _bump(ch, "cooldown")
        return None
    if any(x["instId"] == inst for x in ch["positions"]):
        if display:
            note(True, display, "这个合约已有持仓")
        _bump(ch, "open")
        return None
    slots = int(state["config"]["ch01"].get("maxPos") or 1)
    if len([x for x in ch["positions"] if x.get("qty", 0) > 0]) >= slots:
        if display:
            note(True, display, "通道已有持仓")
        _bump(ch, "max_pos")
        return None
    if not sig:
        if why != "data_short":
            _bump(ch, why or "no_setup")
        return None
    entry, sl = sig["entry"], sig["sl"]
    qty, margin, lev, why_size = _size(state, "ch01", entry, sl, inst=inst)
    if qty <= 0:
        _bump(ch, "lot")
        from .broker import _log

        _log(ch, state, now, f"SKIP {inst.split('-')[0]} · {why_size}", inst, "ch01")
        return None
    st = liq3.exit_state(sig["side"], entry, sl, now, p)
    packed = {
        "side": sig["side"], "entry": entry, "sl": sl, "tp1": st["tp1"], "tp2": 0.0,
        "order": "market", "model": "SWEEP-1m", "grade": "A", "score": 70,
        "setup": display["setup"],
        "note": display["note"],
        "checks": display["checks"],
        "components": {f"ch01.{k}": 1 for k, on in sig["feats"].items() if on},
    }
    packed = _enrich(packed, inst, qty, margin, lev, now, now + int(p["max_hold_min"]) * 60_000, False)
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
    qty, margin, lev, _why = _size(state, "ch01", sig["entry"], sig["sl"], 1.0)
    if qty <= 0:
        return
    sig = _enrich(sig, inst, qty, margin, lev, now, now + 6 * TF_1H, False)
    sig["layer2Qty"] = 0
    sig["radar"] = False
    open_from_signal(state, "ch01", sig, now, radar=False)
    learn_watch(state, "ch01", inst, sig["side"], sig["entry"], sig.get("components") or {}, now, 8 * TF_15)


def _try_ta(state, inst, feat, bundle, learning, now, open_bar: bool = True, verdicts: dict | None = None) -> None:
    ch = state["channels"]["ch02"]
    from .decide import decide_ta
    from .impulse import judge_impulse

    sig = decide_ta(feat) if feat else None
    reason = ""
    if feat and not sig:
        judged = judge_impulse(feat, allow=("v_reversal", "momentum"))
        sig = judged["signal"]
        reason = "" if sig else judged["reason"]
    if not feat:
        _put(verdicts, "ch02", False, None, "K线不足")
        return
    _put(verdicts, "ch02", True, sig, reason)
    _ = (bundle, learning)
    if not open_bar:
        return
    if not _enabled(state, "ch02"):
        _bump(ch, "autopilot")
        return
    if _loss_cooled(state, "ch02", now) or _cooling(ch, inst, now, 3 * TF_1H):
        _bump(ch, "cooldown")
        return
    if any(p["instId"] == inst for p in ch["positions"]) or any(p["instId"] == inst for p in ch["plans"]):
        _bump(ch, "open")
        return
    if not sig:
        _bump(ch, "no_setup")
        return
    qty, margin, lev, why = _size(state, "ch02", sig["entry"], sig["sl"], 1.0, inst=inst)
    if qty <= 0:
        _bump(ch, "lot")
        from .broker import _log

        _log(ch, state, now, f"SKIP {inst.split('-')[0]} · {why}", inst, "ch02")
        return
    sig = _enrich(sig, inst, qty, margin, lev, now, now + 6 * TF_1H, True)
    if sig["order"] == "limit":
        ch["plans"] = [p for p in ch["plans"] if p["instId"] != inst]
        if len(ch["plans"]) >= 12:
            ch["plans"] = ch["plans"][-11:]
        ch["plans"].append(sig)
        ch["scan"]["passed"] = ch["scan"].get("passed", 0) + 1
        from .broker import _log, _push_event

        _push_event(ch, now, f"挂单 {sig['symbol']} {sig['side']} @{sig['entry']:.6g} · {sig['score']:.0f}分", "OPEN")
        _log(ch, state, now, f"PLAN {sig['symbol']} {sig['note']}", inst, "ch02")
    else:
        open_from_signal(state, "ch02", sig, now, radar=True)
    learn_watch(state, "ch02", inst, sig["side"], sig["entry"], sig.get("components") or {}, now, 8 * TF_15)


def _try_dual(state, inst, feat, learning, now, log_reject, symbol, bundle, open_hour: bool = True, open_bar: bool = True, verdicts: dict | None = None) -> None:
    ch = state["channels"]["ch03"]
    from .decide import decide_dual
    from .impulse import judge_impulse

    sig, reject = (None, None)
    if feat and feat.get("hour_close"):
        sig, reject = decide_dual(feat)
    judged = judge_impulse(feat, allow=("breakout",)) if feat else None
    if sig is None and judged and judged["signal"]:
        sig = judged["signal"]
        reject = None
    elif sig is None and judged:
        reject = judged["reason"] or reject
    if not feat:
        _put(verdicts, "ch03", False, None, "K线不足")
        return
    _put(verdicts, "ch03", True, sig, "" if sig else (reject or "没有新鲜突破、V型收回或未走完的动量"))
    _ = learning
    opening = bool(sig and sig.get("model") == "IMPULSE" and open_bar)
    opening = opening or bool(sig and sig.get("model") != "IMPULSE" and open_hour)
    judging_bar = open_bar or (open_hour and bool(feat.get("hour_close")))
    if not judging_bar:
        return
    if not _enabled(state, "ch03"):
        _bump(ch, "autopilot")
        return
    if _loss_cooled(state, "ch03", now) or _cooling(ch, inst, now, 6 * TF_1H):
        _bump(ch, "cooldown")
        return
    if any(p["instId"] == inst for p in ch["positions"]):
        _bump(ch, "open")
        return
    if not sig or not opening:
        if sig and not opening:
            return
        interesting = bool(reject) and any(k in reject for k in ("不追", "止损", "成本", "量能", "流动性"))
        _bump(ch, "rule" if interesting else "no_setup")
        if log_reject and interesting and any(k in (reject or "") for k in ("槽位", "成本", "止损")):
            from .broker import _log

            _log(ch, state, now, f"FILTERED {symbol} · {reject}", inst, "ch03")
        return
    qty, margin, lev, why = _size(state, "ch03", sig["entry"], sig["sl"], 1.0, inst=inst)
    if qty <= 0:
        _bump(ch, "lot")
        from .broker import _log

        _log(ch, state, now, f"SKIP {symbol} · {why}", inst, "ch03")
        return
    sig = _enrich(sig, inst, qty, margin, lev, now, now + TF_1H, True)
    sig["tier"] = (bundle.get("tier") or sig.get("tier") or "")
    opened = open_from_signal(state, "ch03", sig, now, radar=True)
    if opened:
        learn_watch(state, "ch03", inst, sig["side"], sig["entry"], sig.get("components") or {}, now, 8 * TF_1H)


def _try_aegis(state, inst, feat, bundle, learning, now, symbol, open_hour: bool = True, verdicts: dict | None = None) -> None:
    ch = state["channels"]["ch04"]
    from .decide import decide_aegis

    if bundle.get("oiChg") is None or not feat:
        _put(verdicts, "ch04", False, None, "无持仓量，未评估" if bundle.get("oiChg") is None else "K线不足")
        return
    sig = decide_aegis(feat, bundle.get("oiChg"), bundle.get("funding"))
    _put(verdicts, "ch04", True, sig, "" if sig else "规则未触发")
    _ = learning
    if not open_hour or not feat.get("hour_close"):
        return
    if not _enabled(state, "ch04"):
        _bump(ch, "autopilot")
        return
    if _loss_cooled(state, "ch04", now) or _cooling(ch, inst, now, 8 * TF_1H):
        _bump(ch, "cooldown")
        return
    if any(p["instId"] == inst for p in ch["positions"]):
        _bump(ch, "open")
        return
    if not sig:
        _bump(ch, "no_setup")
        return
    qty, margin, lev, why = _size(state, "ch04", sig["entry"], sig["sl"], 1.0, inst=inst)
    if qty <= 0:
        _bump(ch, "lot")
        from .broker import _log

        _log(ch, state, now, f"SKIP {symbol} · {why}", inst, "ch04")
        return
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
