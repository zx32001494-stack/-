"""把引擎状态收成前端快照。数字全部来自状态，不填演示值。"""

from __future__ import annotations

from .accounting import mark_upl, price_move, roe_price
from .broker import channel_equity, open_risk_pct
from .config import BASE_EQUITY, CHANNELS, CHANNEL_IDS, SOURCE_NAMES
from .store import channel_equity_base
from .metrics import max_drawdown, profit_factor, split_nets
from .timeutil import fmt_bj, fmt_hold, fmt_px, now_ms, rel_age, to_bj

MODULES = [
    {"id": "scan", "name": "高持仓扫描", "layer": "信号", "desc": "按 OKX 全市场持仓美元价值排序，取出高持仓合约。"},
    {"id": "flow", "name": "资金流分类", "layer": "信号", "desc": "用 4 小时 OI 变化和价格方向区分多头累积、空头累积、空头回补、均衡与累积。"},
    {"id": "score", "name": "置信度打分", "layer": "信号", "desc": "OI、资金费、动量、z 分数、持续性加权，低于 56 不开仓。"},
    {"id": "learn", "name": "权重学习", "layer": "学习", "desc": "记录信号后的价格路径，按组件真实命中率重配权重。"},
    {"id": "ic", "name": "因子路径", "layer": "学习", "desc": "每个信号组件单独统计方向是否在成本之后仍然正确。"},
    {"id": "judge", "name": "多因子研判", "layer": "智能体/研判", "desc": "把资金流、趋势分数、Hurst 和 24h 线性外推放在一起给方向。"},
    {"id": "pattern", "name": "形态分类", "layer": "智能体/研判", "desc": "用效率比和均线把 1H 分成趋势向上、趋势向下或高波动震荡。"},
    {"id": "bt", "name": "1h 无前视回测", "layer": "回测", "desc": "在已收盘的 1H 上重放三种规则，信号只用当时及之前的 K 线。"},
    {"id": "gates", "name": "统计检验", "layer": "回测", "desc": "样本外、蒙特卡洛路径、参数扰动、样本数与 t 统计，由研究页手动运行。"},
    {"id": "exec", "name": "纸面执行", "layer": "下单", "desc": "默认只在本地账本成交。实盘开关关闭时不会向 OKX 发单。"},
    {"id": "shield", "name": "利润护盾", "layer": "下单", "desc": "ROE+4.5% 保本，TP1/TP2 分批，峰值 ROE≥6% 后单向锁定 65–75% 浮盈。"},
    {"id": "sizer", "name": "仓位管理", "layer": "下单", "desc": "单笔保证金 18%，3 倍，最多 5 仓且同向不超过 3。"},
]


def _ds(points: list[dict], n: int = 360) -> list[dict]:
    if len(points) <= n:
        return points
    step = (len(points) - 1) / (n - 1)
    out = [points[int(round(i * step))] for i in range(n)]
    out[-1] = points[-1]
    return out


def _pf(nets):
    v = profit_factor(nets)
    if v is None:
        return None
    if v == float("inf"):
        return None
    return v


def _heartbeat(ch: dict, now: int, fresh: bool) -> dict:
    ev = ch.get("lastEventAt") or 0
    sync = ch.get("lastSyncAt") or 0
    sync_age = now - sync if sync else 10**12
    if fresh and sync_age < 180_000:
        label, level = "实时在线", "green"
    elif ev:
        label, level = f"{rel_age(ev, now)}事件", "amber"
    else:
        label, level = "等待信号", "amber"
    if ev and now - ev >= 90_000:
        sync_label = f"{rel_age(ev, now)}事件"
    elif sync:
        sync_label = "刚刚同步" if sync_age < 90_000 else f"{rel_age(sync, now)}同步"
    else:
        sync_label = "尚未同步"
    return {"online": level == "green", "label": label, "syncLabel": sync_label, "level": level}


def _agg(closed: list[dict]) -> dict:
    nets = [t["netPnl"] for t in closed]
    wins, losses, gp, gl = split_nets(nets)
    rs = [t["R"] for t in closed if t.get("R") is not None]
    groups: dict[str, dict] = {}
    for t in closed:
        g = groups.setdefault(t.get("group") or t.get("id"), {"tp": False})
        g["tp"] = g["tp"] or bool(t.get("tp1Hit"))
    tp_rate = (sum(1 for g in groups.values() if g["tp"]) / len(groups)) if groups else 0
    longs = sum(1 for t in closed if t["side"] == "long")
    return {
        "wins": wins,
        "losses": losses,
        "n": wins + losses,
        "gp": gp,
        "gl": gl,
        "net": sum(nets),
        "pf": _pf(nets),
        "winRate": (wins / (wins + losses)) if wins + losses else 0,
        "avgR": (sum(rs) / len(rs)) if rs else 0,
        "tp1Rate": tp_rate,
        "longRatio": (longs / len(closed)) if closed else 0,
        "fees": sum(t["fees"] for t in closed),
        "funding": sum(t["funding"] for t in closed),
    }


def _curve_stats(curve: list[dict], base: float) -> dict:
    eqs = [p["eq"] for p in curve] or [base]
    peak = max(eqs)
    dd = max_drawdown(eqs)
    now = eqs[-1]
    band = None
    if curve:
        end = curve[-1]["ts"]
        prev = None
        for p in curve:
            if end - p["ts"] >= 24 * 3600 * 1000:
                prev = p
        if prev and prev["eq"]:
            pct = now / prev["eq"] - 1
            band = {"pct": pct, "label": f"近24h · {fmt_bj(end, '%m-%d')}", "from": fmt_bj(prev["ts"], '%m-%d %H:%M')}
    return {"peak": peak, "maxDd": dd, "last": now, "band": band}


def _open_row(p: dict, mark: float, now: int) -> dict:
    upl = mark_upl(p, mark)
    roi = upl / p["margin"] if p.get("margin") else 0
    tp = p.get("tp2") or p.get("tp1") or p["entry"]
    sl = p["sl"]
    if p["side"] == "long":
        span = tp - sl
        prog = (mark - sl) / span if span else 0
    else:
        span = sl - tp
        prog = (sl - mark) / span if span else 0
    kind = p.get("slKind")
    if p["channel"] == "ch03" and kind in ("t1", "trail"):
        sl_text = f"trailing SL · T1·保本锁盈(+0.15R) · {fmt_px(sl)}"
    elif p["channel"] == "ch04" and kind == "trail":
        sl_text = f"TRAILING · {fmt_px(sl)}"
    elif p["channel"] == "ch04" and kind == "be":
        sl_text = f"保本护盾 · {fmt_px(sl)}"
    else:
        sl_text = fmt_px(sl)
    return {
        "id": p["id"],
        "instId": p["instId"],
        "symbol": p["symbol"],
        "side": p["side"],
        "leverage": p["leverage"],
        "entry": p["entry"],
        "mark": mark,
        "sl": sl,
        "tp1": p.get("tp1"),
        "tp2": p.get("tp2"),
        "slText": sl_text,
        "progress": max(0.0, min(1.0, prog)),
        "upl": upl,
        "roi": roi,
        "roe": roe_price(p, mark),
        "peakRoe": p.get("peakRoe") or 0,
        "peakR": p.get("peakR") or 0,
        "openedAt": p["openedAt"],
        "openedText": fmt_bj(p["openedAt"], "%m-%d %H:%M"),
        "notional": p["entry"] * p["qty"],
        "margin": p.get("margin") or 0,
        "qty": p["qty"],
        "model": p.get("model") or "",
        "source": p.get("source") or "",
        "sourceName": p.get("sourceName") or "",
        "score": p.get("score") or 0,
        "setup": p.get("setup") or "",
        "tier": p.get("tier") or "",
        "note": p.get("note") or "",
        "radar": bool(p.get("radar")),
        "be": bool(p.get("beDone")),
        "trail": bool(p.get("trailOn") or p.get("t1Lock")),
        "tp1Done": bool(p.get("tp1Done")),
        "rLive": (upl / (abs(p["entry"] - p["sl0"]) * p["qty"])) if p.get("sl0") and p["qty"] else 0,
        "move": price_move(p["side"], p["entry"], mark),
    }


def _closed_row(t: dict, code: str, name: str) -> dict:
    return {
        "seq": t.get("seq"),
        "id": t.get("id"),
        "group": t.get("group"),
        "channel": t["channel"],
        "code": code,
        "strategy": name,
        "instId": t["instId"],
        "symbol": t["symbol"],
        "side": t["side"],
        "radar": bool(t.get("radar")),
        "closedAt": t["closedAt"],
        "closedText": fmt_bj(t["closedAt"], "%Y-%m-%d %H:%M"),
        "closedShort": fmt_bj(t["closedAt"], "%m-%d %H:%M"),
        "openedAt": t.get("openedAt"),
        "hold": fmt_hold(t.get("holdMs") or 0),
        "netPnl": t["netPnl"],
        "grossPnl": t["grossPnl"],
        "fees": t["fees"],
        "funding": t["funding"],
        "R": t["R"],
        "reason": t["reason"],
        "reasonCode": t.get("reasonCode") or t["reason"],
        "entry": t["entry"],
        "exit": t["exit"],
        "notional": t.get("notional") or 0,
        "margin": t.get("margin") or 0,
        "leverage": t.get("leverage") or 1,
        "model": t.get("model") or "",
        "source": t.get("source") or "",
        "sourceName": t.get("sourceName") or "",
        "score": t.get("score") or 0,
        "setup": t.get("setup") or "",
        "partial": bool(t.get("partial")),
    }


def _reasons(closed: list[dict]) -> list[dict]:
    box: dict[str, dict] = {}
    for t in closed:
        r = box.setdefault(t["reason"], {"reason": t["reason"], "count": 0, "pnl": 0.0})
        r["count"] += 1
        r["pnl"] += t["netPnl"]
    rows = sorted(box.values(), key=lambda x: abs(x["pnl"]), reverse=True)
    return rows


def _highlights(ch_closed, opens, plans, meta_id: str) -> dict:
    top = sorted(ch_closed, key=lambda t: t["netPnl"], reverse=True)[:3]
    chips = [
        {"label": f"#{t['seq']} {t['symbol']} {t['netPnl']:+,.0f} U", "pnl": t["netPnl"]}
        for t in top
        if t.get("seq")
    ]
    reasons = _reasons(ch_closed)
    best = max(reasons, key=lambda r: r["pnl"]) if reasons else None
    worst = min(reasons, key=lambda r: r["pnl"]) if reasons else None
    worst_trade = min(ch_closed, key=lambda t: t["netPnl"]) if ch_closed else None
    radar_pnl = sum(t["netPnl"] for t in ch_closed if t.get("radar"))
    bullets = []
    if best:
        bullets.append(f"核心盈利来源：{best['reason']} 合计 {best['pnl']:+,.0f} U（{best['count']} 笔）")
    else:
        bullets.append("还没有已平仓交易，盈利来源待形成")
    bullets.append(f"动态雷达标的已实现 {radar_pnl:+,.0f} U")
    bullets.append(f"在途 {len(opens)} 仓 · 挂单 {len(plans)} 笔")
    if worst and worst_trade:
        bullets.append(
            f"主要回撤来源：{worst['reason']} {worst['pnl']:+,.0f} U · 单笔最大亏损 {worst_trade['symbol']} {worst_trade['netPnl']:+,.0f} U"
        )
    else:
        bullets.append("暂无回撤来源")
    if meta_id == "ch03":
        longs = sum(1 for t in ch_closed if t["side"] == "long")
        shorts = sum(1 for t in ch_closed if t["side"] == "short")
        bullets.append(f"多空已平仓对比：多 {longs} / 空 {shorts}")
    return {"chips": chips, "bullets": bullets[:4]}


def _source_stats(ch: dict, sources: dict | None = None) -> list[dict]:
    """总账户按开仓来源拆开的笔数和净利。"""
    from .config import POOL_SOURCES

    enabled = sources if isinstance(sources, dict) else POOL_SOURCES
    rows = []
    closed = ch.get("closed") or []
    positions = [p for p in ch.get("positions") or [] if p.get("qty", 0) > 0]
    for sid, name in SOURCE_NAMES.items():
        mine = [t for t in closed if t.get("source") == sid]
        stats = _agg(mine)
        rows.append(
            {
                "id": sid,
                "name": name,
                "enabled": bool(enabled.get(sid)),
                "net": stats["net"],
                "trades": stats["n"],
                "wins": stats["wins"],
                "losses": stats["losses"],
                "winRate": stats["winRate"],
                "pf": stats["pf"],
                "open": sum(1 for p in positions if p.get("source") == sid),
            }
        )
    return rows


def _visible_ids(state: dict) -> tuple[str, ...]:
    shown = bool(((state.get("config") or {}).get("ch00") or {}).get("showLegacy"))
    if shown:
        return CHANNEL_IDS
    return ("ch00",) if "ch00" in (state.get("channels") or {}) else CHANNEL_IDS


def build_snapshot(state: dict, runtime: dict | None = None) -> dict:
    now = now_ms()
    runtime = runtime or {"local": True, "paper": True, "liveArmed": False}
    view = state.get("view") or {}
    tickers = view.get("tickers") or {}
    rows = view.get("rows") or []
    marks = {k: v.get("last") for k, v in tickers.items() if v.get("last")}
    # 持仓标记价优先用行情
    visible = _visible_ids(state)
    for cid in visible:
        for p in state["channels"][cid]["positions"]:
            if p["instId"] not in marks:
                marks[p["instId"]] = p["entry"]

    def tkr(inst):
        row = tickers.get(inst) or {}
        return {"instId": inst, "price": row.get("last"), "chg24h": row.get("chg")}

    channels_out = []
    all_closed = []
    eq_sum = 0.0
    realized = 0.0
    floating = 0.0
    fees = 0.0
    funding = 0.0
    open_n = 0
    pend_n = 0
    global_nets = []
    long_n = 0
    worst_dd = (0.0, "")
    for cid in visible:
        meta = CHANNELS[cid]
        ch = state["channels"][cid]
        eq = channel_equity(ch, marks)
        eq_sum += eq
        stats = _agg(ch["closed"])
        realized += stats["net"]
        upl = 0.0
        opens = []
        for p in ch["positions"]:
            if p.get("qty", 0) <= 0:
                continue
            mk = marks.get(p["instId"], p["entry"])
            upl += mark_upl(p, mk)
            opens.append(_open_row(p, mk, now))
        floating += upl
        open_n += len(opens)
        pend_n += len(ch["plans"])
        ch_fees = stats["fees"] + sum(p.get("entryFeeLeft", 0) for p in ch["positions"])
        ch_funding = stats["funding"] + sum(p.get("funding", 0) for p in ch["positions"])
        fees += ch_fees
        funding += ch_funding
        global_nets.extend(t["netPnl"] for t in ch["closed"])
        long_n += sum(1 for t in ch["closed"] if t["side"] == "long")
        cv = _curve_stats(ch["curve"], channel_equity_base((state.get("config") or {}).get(cid)))
        if cv["maxDd"] > worst_dd[0]:
            worst_dd = (cv["maxDd"], meta["name"])
        closed_rows = [_closed_row(t, meta["code"], meta["name"]) for t in reversed(ch["closed"])]
        all_closed.extend(closed_rows)
        plans = []
        for plan in ch["plans"]:
            last = marks.get(plan["instId"])
            dist = ((plan["entry"] - last) / last * 100) if last else None
            risk = abs(plan["entry"] - plan["sl"])
            reward = abs(plan["tp1"] - plan["entry"])
            plans.append(
                {
                    "instId": plan["instId"],
                    "symbol": plan["symbol"],
                    "side": plan["side"],
                    "model": plan.get("model"),
                    "grade": plan.get("grade"),
                    "score": plan.get("score"),
                    "entry": plan["entry"],
                    "sl": plan["sl"],
                    "tp1": plan["tp1"],
                    "tp2": plan.get("tp2"),
                    "distPct": dist,
                    "rr": (reward / risk) if risk else None,
                    "note": plan.get("note") or "",
                    "expiry": plan.get("expiry"),
                    "expiryText": fmt_bj(plan.get("expiry"), "%m-%d %H:%M"),
                    "radar": bool(plan.get("radar")),
                    "setup": plan.get("setup") or "",
                }
            )
        held = {p["instId"] for p in ch["positions"]}
        base_eq = channel_equity_base((state.get("config") or {}).get(cid)) or BASE_EQUITY
        channels_out.append(
            {
                "id": cid,
                "code": meta["code"],
                "name": meta["name"],
                "badge": meta["badge"],
                "engine": meta["engine"],
                "arch": meta["arch"],
                "radarName": meta["radar"],
                "heartbeat": _heartbeat(ch, now, bool(runtime.get("local"))),
                "equity": eq,
                "base": base_eq,
                "returnPct": eq / base_eq - 1,
                "returnU": eq - base_eq,
                "spark": [p["eq"] for p in _ds(ch["curve"], 48)],
                "floating": upl,
                "openCount": len(opens),
                "pendingCount": len(plans),
                "nav": {
                    "equity": eq,
                    "maxDd": cv["maxDd"],
                    "peak": cv["peak"],
                    "realized": stats["net"],
                    "grossWin": stats["gp"],
                    "grossLoss": stats["gl"],
                    "floating": upl,
                    "winRate": stats["winRate"],
                    "pf": stats["pf"],
                    "avgR": stats["avgR"],
                    "tp1Rate": stats["tp1Rate"],
                    "closed": stats["n"],
                    "wins": stats["wins"],
                    "losses": stats["losses"],
                    "fees": ch_fees,
                    "funding": ch_funding,
                },
                "closed": closed_rows[:800],
                "open": opens,
                "pending": sorted(plans, key=lambda p: -(p.get("score") or 0)),
                "events": list(reversed(ch["events"][-120:])),
                "log": list(reversed(ch["log"][-120:])),
                "attribution": _reasons(ch["closed"]),
                "highlights": _highlights(ch["closed"], opens, plans, cid),
                "curve": [
                    {"ts": p["ts"], "t": fmt_bj(p["ts"], "%m-%d %H:%M"), "eq": p["eq"]}
                    for p in _ds(ch["curve"], 420)
                ],
                "compare": _btc_compare(ch["curve"]) if cid == "ch01" else None,
                "band": cv["band"],
                "sampleCount": len(ch["curve"]),
                "lastSync": fmt_bj(ch.get("lastSyncAt"), "%Y-%m-%d %H:%M:%S"),
                "scan": ch.get("scan") or {},
                "riskPct": open_risk_pct(ch, eq),
                "verified": bool((state["config"].get(cid) or {}).get("verified")),
                "config": state["config"].get(cid) or {},
                "held": list(held),
                "sources": _source_stats(ch, (state.get("config") or {}).get("ch00", {}).get("sources")) if cid == "ch00" else [],
            }
        )

    all_closed.sort(key=lambda t: t["closedAt"] or 0, reverse=True)
    g_wins, g_losses, g_gp, g_gl = split_nets(global_nets)
    # 抬头用总账户。四个旧账本仍在通道卡片里，不把它们的历史资金再加一遍。
    primary = next((c for c in channels_out if c["id"] == "ch00"), None)
    if primary:
        eq_sum = primary["equity"]
        total_base = primary["base"]
        realized = primary["nav"]["realized"]
        floating = primary["floating"]
        open_n = primary["openCount"]
        pend_n = primary["pendingCount"]
        g_wins = primary["nav"]["wins"]
        g_losses = primary["nav"]["losses"]
        global_nets = [t["netPnl"] for t in state["channels"]["ch00"]["closed"]]
        long_n = sum(1 for t in state["channels"]["ch00"]["closed"] if t["side"] == "long")
        fees = primary["nav"]["fees"]
        funding = primary["nav"]["funding"]
        worst_dd = (primary["nav"]["maxDd"], primary["name"])
        gcurve = state["channels"]["ch00"]["curve"]
        gs = _curve_stats(gcurve, total_base)
    else:
        gcurve = _merge(state)
        total_base = sum(channel_equity_base((state.get("config") or {}).get(cid)) for cid in CHANNEL_IDS) or BASE_EQUITY * len(CHANNEL_IDS)
        gs = _curve_stats(gcurve, total_base)
    snap = {
        "generatedAt": fmt_bj(now, "%Y-%m-%d %H:%M:%S"),
        "generatedAtMs": now,
        "tz": "UTC+8",
        "booting": False,
        "runtime": {
            "local": bool(runtime.get("local", True)),
            "paper": True if not runtime.get("liveArmed") else False,
            "liveArmed": bool(runtime.get("liveArmed")),
            "wsConnected": bool((view.get("ws") or {}).get("connected")),
            "wsMsgs": int((view.get("ws") or {}).get("msgs") or 0),
            "wsError": (view.get("ws") or {}).get("error") or "",
            "cycle": state.get("cycle") or 0,
            "exchange": "OKX",
        },
        "tickers": {
            "XAU": tkr("XAU-USDT-SWAP"),
            "BTC": tkr("BTC-USDT-SWAP"),
            "ETH": tkr("ETH-USDT-SWAP"),
            "SOL": tkr("SOL-USDT-SWAP"),
        },
        "global": {
            "equity": eq_sum,
            "base": total_base,
            "delta": eq_sum - total_base,
            "returnPct": eq_sum / total_base - 1 if total_base else 0,
            "realized": realized,
            "floating": floating,
            "openCount": open_n,
            "pendingCount": pend_n,
            "winRate": (g_wins / (g_wins + g_losses)) if g_wins + g_losses else 0,
            "pf": _pf(global_nets),
            "wins": g_wins,
            "losses": g_losses,
            "closed": g_wins + g_losses,
            "longRatio": (long_n / len(all_closed)) if all_closed else 0,
            "peak": gs["peak"],
            "maxDd": gs["maxDd"],
            "maxDdChannel": worst_dd[1],
            "maxDdChannelPct": worst_dd[0],
            "fees": fees,
            "funding": funding,
        },
        "channels": channels_out,
        "allClosed": all_closed[:1200],
        "universe": view.get("universe") or [],
        "rows": rows,
        "logs": list(reversed((state.get("logs") or [])[-200:])),
        "doctor": view.get("doctor") or {},
        "learning": _learning_view(state),
        "modules": _modules(state, view),
        "opps": view.get("opps") or [],
        "radar": view.get("radar") or {},
    }
    return snap


def _btc_compare(curve: list[dict]) -> list[dict] | None:
    pts = [p for p in curve if p.get("btc")]
    if len(pts) < 2 or not pts[0]["btc"]:
        return None
    base_eq = pts[0]["eq"] or BASE_EQUITY
    base_px = pts[0]["btc"]
    return [
        {"ts": p["ts"], "t": fmt_bj(p["ts"], "%m-%d %H:%M"), "eq": base_eq * p["btc"] / base_px}
        for p in _ds(pts, 420)
    ]


def _merge(state: dict) -> list[dict]:
    last = {cid: channel_equity_base((state.get("config") or {}).get(cid)) for cid in CHANNEL_IDS}
    idx = {cid: 0 for cid in CHANNEL_IDS}
    curves = {cid: state["channels"][cid]["curve"] for cid in CHANNEL_IDS}
    times = sorted({p["ts"] for c in curves.values() for p in c})
    out = []
    for ts in times:
        total = 0.0
        for cid in CHANNEL_IDS:
            c = curves[cid]
            while idx[cid] < len(c) and c[idx[cid]]["ts"] <= ts:
                last[cid] = c[idx[cid]]["eq"]
                idx[cid] += 1
            total += last[cid]
        out.append({"ts": ts, "eq": total})
    return _ds(out, 420)


def _learning_view(state: dict) -> list[dict]:
    rows = []
    for name, rec in (state.get("learning") or {}).get("components", {}).items():
        n = rec.get("n") or 0
        rows.append(
            {
                "name": name,
                "n": n,
                "acc": (rec.get("correct") or 0) / n if n else None,
                "weight": rec.get("weight") or 1,
            }
        )
    rows.sort(key=lambda r: -r["n"])
    return rows[:24]


def _modules(state: dict, view: dict) -> list[dict]:
    fresh = bool(view.get("rows"))
    autopilot = state["config"]["ch04"].get("autopilot", True)
    out = []
    for m in MODULES:
        if m["id"] == "exec" and not autopilot:
            status = "停用"
        elif fresh:
            status = "运行中"
        else:
            status = "就绪"
        out.append({**m, "status": status})
    return out
