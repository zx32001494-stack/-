"""纸面成交：开仓、减仓、加仓、资金费、权益。"""

from __future__ import annotations

from .accounting import make_position, mark_upl
from .config import ID_PREFIX
from .exits import on_bar
from .risk import can_open, open_positions
from .timeutil import funding_slot


def channel_equity(ch: dict, marks: dict[str, float]) -> float:
    eq = ch["cash"]
    for p in ch["positions"]:
        if p.get("qty", 0) <= 0:
            continue
        px = marks.get(p["instId"], p["entry"])
        eq += mark_upl(p, px)
    return eq


def open_risk_pct(ch: dict, equity: float) -> float:
    if equity <= 0:
        return 0.0
    risk = 0.0
    for p in open_positions(ch["positions"]):
        dist = abs(p["entry"] - p["sl"]) / p["entry"] if p["entry"] else 0
        risk += dist * p["entry"] * p["qty"]
    return risk / equity


def _push_event(ch: dict, now: int, text: str, kind: str, tag: str = "") -> None:
    ch["events"].append({"ts": now, "type": kind, "tag": tag, "text": text})
    ch["events"] = ch["events"][-400:]
    ch["lastEventAt"] = now


def _log(ch: dict, state: dict, now: int, text: str, inst: str = "", channel: str = "") -> None:
    line = {"ts": now, "text": text, "instId": inst, "channel": channel or ""}
    ch["log"].append(line)
    ch["log"] = ch["log"][-200:]
    state["logs"].append(line)
    state["logs"] = state["logs"][-400:]


def record_event(ch: dict, ev: dict, now: int) -> None:
    ch["seq"] += 1
    ev["seq"] = ch["seq"]
    ch["closed"].append(ev)
    if len(ch["closed"]) > 5000:
        ch["closed"] = ch["closed"][-5000:]
    ch["cash"] += ev["cashDelta"]
    mins = int(ch.get("lossCoolMin") or 0)
    need = max(1, int(ch.get("lossCoolCount") or 2))
    if mins > 0 and not ev.get("partial"):
        if ev.get("netPnl", 0) <= 0:
            ch["lossStreak"] = int(ch.get("lossStreak") or 0) + 1
        else:
            ch["lossStreak"] = 0
        if ch["lossStreak"] >= need:
            ch["lossCoolUntil"] = int(ev.get("closedAt") or now) + mins * 60_000
            ch["lossStreak"] = 0
        src = ev.get("source") or ""
        if src:
            bag = ch.setdefault("sourceLoss", {})
            rec = bag.setdefault(src, {"streak": 0, "until": 0})
            if ev.get("netPnl", 0) <= 0:
                rec["streak"] = int(rec.get("streak") or 0) + 1
            else:
                rec["streak"] = 0
            if rec["streak"] >= need:
                rec["until"] = int(ev.get("closedAt") or now) + mins * 60_000
                rec["streak"] = 0
    side = "LONG" if ev["side"] == "long" else "SHORT"
    model = ev.get("model") or "-"
    text = (
        f"{model}:{ev['symbol']} {side} 平仓 {ev['netPnl']:+,.1f} U "
        f"({ev['R']:+.2f}R) · {ev['reason']}"
    )
    kind = "EARLY_EXIT" if ev["reasonCode"] in ("TRAIL_STOP", "LADDER", "TIME_STOP") else "FULL_CLOSE"
    if ev.get("partial"):
        kind = "EARLY_EXIT"
    tag = "下单" if ev["channel"] == "ch04" else ""
    _push_event(ch, now, text, kind, tag)


def open_from_signal(state: dict, channel: str, sig: dict, now: int, *, radar: bool = False) -> dict | None:
    ch = state["channels"][channel]
    marks = {p["instId"]: p["entry"] for p in ch["positions"]}
    equity = channel_equity(ch, marks)
    # 保证金和风险按已实现权益算。浮盈不加仓，亏损后下一笔跟着缩小。
    from .sim import realized_equity

    booked = realized_equity(state, channel)
    cfg = (state.get("config") or {}).get(channel) or {}
    max_positions = int(cfg.get("maxPos") or 1)
    from .config import side_cap_of

    side_cap = side_cap_of(cfg)
    # 总账户只按已经落袋的权益计算保证金和风险，浮盈不加仓。
    gate_equity = booked if channel == "ch00" else max(booked, equity, 1.0)
    ok, reason = can_open(
        ch["positions"],
        channel=channel,
        inst_id=sig["instId"],
        side=sig["side"],
        margin=sig["margin"],
        equity=gate_equity,
        model=sig.get("model") or "",
        score=sig.get("score"),
        entry=sig["entry"],
        tp1=sig["tp1"],
        qty=sig["qty"],
        max_positions=max_positions,
        side_cap=side_cap,
    )
    if not ok:
        _push_event(ch, now, f"REJECT {sig['instId'].split('-')[0]} · {reason}", "REJECT", "信号" if channel == "ch04" else "")
        _log(ch, state, now, f"FILTERED {sig['symbol']} {sig.get('setup','')} · {reason}", sig["instId"], channel)
        ch["scan"]["filtered"] = ch["scan"].get("filtered", 0) + 1
        return None
    ch["idSeq"] += 1
    pid = f"{ID_PREFIX[channel]}-{ch['idSeq']:03d}"
    pos = make_position(
        channel=channel,
        pid=pid,
        inst_id=sig["instId"],
        side=sig["side"],
        entry=sig["entry"],
        qty=sig["qty"],
        sl=sig["sl"],
        tp1=sig["tp1"],
        tp2=sig["tp2"],
        leverage=sig["leverage"],
        opened_at=now,
        model=sig.get("model") or "",
        score=sig.get("score") or 0,
        note=sig.get("note") or "",
        setup=sig.get("setup") or "",
        tier=sig.get("tier") or "",
        radar=radar or bool(sig.get("radar")),
        components=sig.get("components") or {},
        margin=sig["margin"],
        entry_rate=sig.get("entryRate"),
    )
    pos["layer2"] = None
    pos["entry0"] = pos["entry"]
    pos["qty0"] = pos["qty"]
    pos["pyramidAdds"] = 0
    pos["exitMode"] = sig.get("exitMode") or ""
    if sig.get("atrMult") is not None:
        pos["atrMult"] = float(sig["atrMult"])
    from .config import COST_RATE as _EXIT

    pos["exitRate"] = sig.get("exitRate", _EXIT)
    if sig.get("source"):
        pos["source"] = sig["source"]
        pos["sourceName"] = sig.get("sourceName") or ""
    ch["cash"] -= pos["entryFeeLeft"]
    ch["positions"].append(pos)
    ch["scan"]["passed"] = ch["scan"].get("passed", 0) + 1
    side = "LONG" if sig["side"] == "long" else "SHORT"
    src = f"{pos['sourceName']} · " if pos.get("sourceName") else ""
    text = f"{src}{pos['model'] or '-'}:{pos['symbol']} {side} 开仓 @{pos['entry']:.6g} · {pos['setup'] or pos['note'][:48]}"
    _push_event(ch, now, text, "OPEN", "下单" if channel == "ch04" else "")
    _log(ch, state, now, text, pos["instId"], channel)
    ch["cooldown"][pos["instId"]] = now
    return pos


def manage_position(ch: dict, state: dict, pos: dict, bar: dict, now: int, atr: float) -> None:
    events = on_bar(pos, bar, now, atr)
    for ev in events:
        record_event(ch, ev, now)
        _log(
            ch,
            state,
            now,
            f"EXIT {ev['symbol']} {ev['reasonCode']} entry {ev['entry']:.6g} → {ev['exit']:.6g} "
            f"fees {ev['fees']:.2f} → {ev['netPnl']:+.2f} ({ev['R']:+.2f}R)",
            ev["instId"],
            ev["channel"],
        )
    ch["positions"] = [p for p in ch["positions"] if p.get("qty", 0) > 0 and not p.get("closed")]


def maybe_pyramid(state: dict, channel: str, pos: dict, bar: dict, now: int) -> bool:
    """4H 收盘相对原始入场达到设定 R、日线仍同向时，按首笔数量加一次。

    成交价用这根收盘，费用走和市价开仓一样的吃单加滑点。加完把止损收到不低于新均价。
    只改纸面账本，不下单。止损仍由本根之前的出场检查决定，新止损从下一根开始生效。
    """
    if pos.get("closed") or float(pos.get("qty") or 0) <= 0:
        return False
    if pos.get("exitMode") != "slow":
        return False
    if channel == "ch00" and pos.get("source") not in (None, "", "ch02"):
        return False
    if "trendDaily" not in bar:
        return False
    from .config import POOL_MARGIN_CAP, pyramid_spec

    cfg = (state.get("config") or {}).get(channel) or {}
    spec = pyramid_spec(cfg)
    if not spec:
        return False
    done = int(pos.get("pyramidAdds") or 0)
    if done >= spec["adds"]:
        return False
    side = pos.get("side")
    if side not in ("long", "short"):
        return False
    try:
        trend = int(bar.get("trendDaily"))
    except (TypeError, ValueError):
        return False
    want = 1 if side == "long" else -1
    if trend != want:
        return False
    if not pos.get("entry0"):
        pos["entry0"] = float(pos["entry"])
    if not pos.get("qty0"):
        pos["qty0"] = float(pos.get("qtyInit") or pos["qty"])
    entry0 = float(pos["entry0"])
    sl0 = float(pos.get("sl0") or pos["sl"])
    risk = abs(entry0 - sl0)
    try:
        close = float(bar.get("c") or 0)
    except (TypeError, ValueError):
        return False
    if risk <= 0 or close <= 0 or entry0 <= 0:
        return False
    move = (close - entry0) if side == "long" else (entry0 - close)
    if move + 1e-12 < spec["r"] * risk:
        return False
    add_qty = float(pos["qty0"]) * spec["size"]
    if add_qty <= 0:
        return False
    from .sim import realized_equity

    ch = state["channels"][channel]
    equity = realized_equity(state, channel)
    lev = max(int(pos.get("leverage") or 1), 1)
    add_margin = (close * add_qty) / lev
    used = 0.0
    for held in ch.get("positions") or []:
        if held.get("closed") or float(held.get("qty") or 0) <= 0:
            continue
        used += float(held.get("margin") or 0)
    cap = float(cfg.get("marginCap") or (POOL_MARGIN_CAP if channel == "ch00" else 1.0))
    if equity <= 0 or used + add_margin > equity * cap + 1e-6:
        _log(
            ch,
            state,
            now,
            f"SKIP 加仓 {pos.get('symbol') or ''} · 总保证金会超过权益的 {cap:.0%}",
            pos.get("instId") or "",
            channel,
        )
        return False
    from .accounting import price_move, scale_in, set_sl

    fee = scale_in(pos, close, add_qty)
    ch["cash"] = float(ch.get("cash") or 0) - fee
    pos["pyramidAdds"] = done + 1
    pos["pyramidPx"] = close
    pos["pyramidAt"] = int(now)
    if pos.get("peakPx"):
        pos["peakMove"] = max(0.0, price_move(pos["side"], float(pos["entry"]), float(pos["peakPx"])))
    set_sl(pos, float(pos["entry"]), "be")
    _push_event(
        ch,
        now,
        f"加仓 {pos['symbol']} @{close:.6g} · 均价 {pos['entry']:.6g} · 止损 {pos['sl']:.6g}",
        "OPEN",
    )
    _log(
        ch,
        state,
        now,
        f"PYRAMID {pos['symbol']} +{add_qty:.6g} @{close:.6g} fee {fee:.4f} avg {pos['entry']:.6g} sl {pos['sl']:.6g}",
        pos.get("instId") or "",
        channel,
    )
    return True


def maybe_scale(ch: dict, state: dict, pos: dict, price: float, now: int) -> None:
    """第二层加仓已关掉。旧计划只作废，不逆势补仓。"""
    _ = (ch, state, price, now)
    plan = pos.get("layer2")
    if isinstance(plan, dict):
        plan["active"] = False
    pos["layer2"] = None


def settle_funding(pos: dict, rate: float, mark: float, now: int) -> float:
    slot = funding_slot(now)
    if slot <= 0 or pos.get("lastFundingSlot", 0) >= slot:
        return 0.0
    if pos["openedAt"] > slot:
        pos["lastFundingSlot"] = slot
        return 0.0
    from .accounting import apply_funding

    amt = apply_funding(pos, rate, mark)
    pos["lastFundingSlot"] = slot
    return amt


def manual_close(state: dict, channel: str, pid: str, price: float, now: int) -> dict | None:
    ch = state["channels"][channel]
    pos = next((p for p in ch["positions"] if p["id"] == pid and p.get("qty", 0) > 0), None)
    if not pos:
        return None
    from .accounting import close_all

    reason = "手动市价平仓" if channel != "ch04" else "STOP_LOSS"
    code = "MANUAL" if channel != "ch04" else "STOP_LOSS"
    if channel == "ch03":
        reason, code = "触及止损", "STOP_LOSS"
    ev = close_all(pos, price, reason, code, now)
    if ev:
        ev["reason"] = "手动市价平仓"
        ev["reasonCode"] = "MANUAL"
        record_event(ch, ev, now)
    ch["positions"] = [p for p in ch["positions"] if p.get("qty", 0) > 0]
    return ev


def sample_equity(ch: dict, equity: float, ts: int, btc: float | None = None) -> None:
    if ch["curve"] and ch["curve"][-1]["ts"] == ts:
        ch["curve"][-1]["eq"] = equity
        return
    point = {"ts": ts, "eq": equity}
    if btc:
        point["btc"] = btc
    ch["curve"].append(point)
    if len(ch["curve"]) > 4000:
        ch["curve"] = ch["curve"][-4000:]
    if equity > ch["peak"]:
        ch["peak"] = equity
    if ch["peak"] > 0:
        dd = (ch["peak"] - equity) / ch["peak"]
        if dd > ch["maxDd"]:
            ch["maxDd"] = dd


def learn_watch(state: dict, channel: str, inst: str, side: str, entry: float, components: dict, now: int, horizon: int) -> None:
    if not components:
        return
    state["learning"]["watch"].append(
        {
            "channel": channel,
            "instId": inst,
            "side": side,
            "entry": entry,
            "components": [k for k, v in components.items() if v],
            "due": now + horizon,
        }
    )
    state["learning"]["watch"] = state["learning"]["watch"][-800:]


def resolve_learning(state: dict, marks: dict[str, float], now: int) -> list[str]:
    from .config import COST_RATE

    notes = []
    keep = []
    changed = False
    for w in state["learning"]["watch"]:
        if w["due"] > now:
            keep.append(w)
            continue
        px = marks.get(w["instId"])
        if not px or not w["entry"]:
            continue
        move = (px - w["entry"]) / w["entry"]
        edge = COST_RATE * 2
        good = move > edge if w["side"] == "long" else move < -edge
        for name in w["components"]:
            rec = state["learning"]["components"].setdefault(name, {"n": 0, "correct": 0, "weight": 1.0})
            rec["n"] += 1
            rec["correct"] += 1 if good else 0
            acc = rec["correct"] / rec["n"]
            rec["weight"] = min(1.6, max(0.55, 0.55 + acc))
            changed = True
        if w["components"] and (state["learning"]["components"][w["components"][0]]["n"] % 8 == 0):
            top = w["components"][0]
            rec = state["learning"]["components"][top]
            notes.append(f"学习 · {top} 权重 {rec['weight']:.2f} · 近{rec['n']}次准确率 {rec['correct']/rec['n']*100:.0f}%")
    state["learning"]["watch"] = keep
    return notes if changed else []


def post_only_touch(plan: dict, bar: dict) -> str:
    """post-only：价格要穿过挂单价才成交。跳空穿过撤单。信号那根 K 线不成交。

    返回 fill / cancel / wait。
    """
    side = plan["side"]
    entry = float(plan["entry"])
    o, h, l = float(bar["o"]), float(bar["h"]), float(bar["l"])
    if plan.get("afterTs") is not None and bar.get("ts") is not None and int(bar["ts"]) <= int(plan["afterTs"]):
        return "wait"
    degenerate = h == l == o
    if side == "long":
        if degenerate:
            return "fill" if l < entry else "wait"
        if o <= entry:
            return "cancel"
        return "fill" if l < entry else "wait"
    if degenerate:
        return "fill" if h > entry else "wait"
    if o >= entry:
        return "cancel"
    return "fill" if h > entry else "wait"


def fill_plans(state: dict, channel: str, inst: str, bar: dict, now: int) -> None:
    ch = state["channels"][channel]
    kept = []
    for plan in ch["plans"]:
        if plan["instId"] != inst:
            kept.append(plan)
            continue
        if plan["expiry"] < now:
            _log(ch, state, now, f"计划过期 {plan['symbol']}", inst, channel)
            continue
        if plan.get("postOnly"):
            action = post_only_touch(plan, bar)
            if action == "wait":
                kept.append(plan)
                continue
            if action == "cancel":
                _log(ch, state, now, f"跳空穿过，撤单 {plan['symbol']}", inst, channel)
                continue
            from .config import MAKER

            plan["entryRate"] = float(plan.get("entryRate") or MAKER)
            pos = open_from_signal(state, channel, plan, now, radar=plan.get("radar", False))
            if pos is not None:
                # 成交这根只认止损。有利的影线可能发生在回踩之前，不能拿来锁盈。
                manage_position(ch, state, pos, bar, now, bar.get("atr15") or 0.0)
            continue
        side = plan["side"]
        touched = bar["l"] <= plan["entry"] if side == "long" else bar["h"] >= plan["entry"]
        if touched:
            from .config import MAKER

            plan["entryRate"] = float(plan.get("entryRate") or MAKER)
            open_from_signal(state, channel, plan, now, radar=plan.get("radar", False))
            continue
        kept.append(plan)
    ch["plans"] = kept
