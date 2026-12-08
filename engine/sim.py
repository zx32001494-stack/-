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


def eq_risk_scale(state: dict, channel: str) -> float:
    """近 n 笔完整平仓合计为亏时，下一笔开仓风险乘上 scale。笔数不够就用满风险。"""
    from .config import eq_filter_spec

    spec = eq_filter_spec((state.get("config") or {}).get(channel))
    if not spec:
        return 1.0
    closed = [t for t in (state["channels"][channel].get("closed") or []) if not t.get("partial")]
    n = int(spec["n"])
    if len(closed) < n:
        return 1.0
    net = sum(float(t.get("netPnl") or 0) for t in closed[-n:])
    if net < 0:
        return float(spec["scale"])
    return 1.0


def _size(state: dict, channel: str, entry: float, sl: float | None = None, frac: float = 1.0, inst: str | None = None, lev_cap: int | None = None) -> tuple[float, float, int, str]:
    """每单保证金按通道比例，止损亏损不超过已实现权益乘风险比例。有规格时按张取整。"""
    from .sizing import MAX_LEVERAGE, size_coin

    cfg = state["config"][channel]
    lev = min(MAX_LEVERAGE, int(cfg["leverage"]))
    if lev_cap:
        lev = min(lev, int(lev_cap))
    _ = frac
    realized = realized_equity(state, channel)
    margin_frac = _margin_frac(cfg, realized)
    risk_cap = float(cfg.get("riskPct") or 0.02) * eq_risk_scale(state, channel)
    spec = (state.get("_specs") or {}).get(inst) if inst else None
    if inst and spec:
        coin, margin, used, why = size_coin(
            entry, sl or entry, realized, lev, spec,
            risk_cap,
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


def _quote_vol(bundle: dict) -> float | None:
    raw = (bundle.get("ticker") or {}).get("quoteVol")
    if raw is None:
        raw = bundle.get("quoteVol")
    if raw is None:
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _pool_on(state: dict) -> bool:
    """总账户开着时，四个来源的信号都记在总账户上。研究回放仍写原来的通道。"""
    if state.get("research"):
        return False
    if "ch00" not in state.get("channels", {}):
        return False
    return bool((state.get("config") or {}).get("ch00", {}).get("autopilot"))


def show_legacy(state: dict) -> bool:
    """旧四通道仍留在账本里。只有这个开关打开才重新出现在看板上并跑自己的引擎。"""
    cfg = (state.get("config") or {}).get("ch00") or {}
    return bool(cfg.get("showLegacy"))


def source_live(state: dict, source: str) -> bool:
    """总账户打开了这个来源，或旧账本被放出来并且自己的自动开单开着。"""
    if state.get("research"):
        return True
    if _pool_on(state) and _pool_sources(state).get(source):
        return True
    return bool(show_legacy(state) and _enabled(state, source))


def _pool_sources(state: dict) -> dict:
    from .config import POOL_SOURCES

    cfg = (state.get("config") or {}).get("ch00") or {}
    raw = cfg.get("sources")
    if not isinstance(raw, dict):
        return dict(POOL_SOURCES)
    out = dict(POOL_SOURCES)
    out.update({k: bool(v) for k, v in raw.items() if k in POOL_SOURCES})
    return out


def _book(state: dict, source: str) -> str | None:
    if _pool_on(state):
        if _pool_sources(state).get(source):
            return "ch00"
        return None
    if _enabled(state, source):
        return source
    return None


def _source_cooled(ch: dict, source: str, now: int) -> bool:
    rec = (ch.get("sourceLoss") or {}).get(source) or {}
    return now < int(rec.get("until") or 0)


def _stamp_source(sig: dict, source: str) -> dict:
    from .config import SOURCE_NAMES

    sig["source"] = source
    sig["sourceName"] = SOURCE_NAMES.get(source, source)
    return sig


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


def _atr_for(pos: dict, channel: str, atr15: float, atr1h: float) -> float:
    src = pos.get("source") if channel == "ch00" else channel
    if src in ("ch03", "ch04"):
        return atr1h or atr15
    return atr15


def maintain_symbol(state: dict, inst: str, bar: dict, now: int, atr15: float, atr1h: float, funding: float | None) -> None:
    channels = ("ch00", "ch01", "ch02", "ch03", "ch04") if show_legacy(state) or state.get("research") else ("ch00",)
    for channel in channels:
        ch = state["channels"].get(channel)
        if not ch:
            continue
        for pos in list(ch["positions"]):
            if pos["instId"] != inst or pos.get("qty", 0) <= 0:
                continue
            if funding is not None:
                settle_funding(pos, funding, bar["c"], now)
            src = pos.get("source") if channel == "ch00" else channel
            if src == "ch01":
                maybe_scale(ch, state, pos, bar["l"] if pos["side"] == "long" else bar["h"], now)
            manage_position(ch, state, pos, bar, now, _atr_for(pos, channel, atr15, atr1h))
        fill_plans(state, channel, inst, bar, now)


def consider_entries(state: dict, inst: str, bundle: dict, now: int, *, allow_15m: bool, allow_1h: bool, log_reject: bool) -> None:
    learning = state["learning"]["components"]
    symbol = inst.split("-")[0]
    bars15 = bundle.get("15m") or []
    bars1h = bundle.get("1H") or []
    bars4h = bundle.get("4H") or []
    mode = (state["config"].get("ch02") or {}).get("entryMode") or "slow"
    bars1d = bundle.get("1D") or []
    if allow_15m and len(bars15) >= 60 and len(bars1h) >= 60:
        if source_live(state, "ch01"):
            _try_liquidity(state, inst, bars15, bars1h, bars4h, now)
        if mode not in ("htf", "slow") and source_live(state, "ch02"):
            _try_ta(state, inst, bars15, bars1h, bars4h, bundle, learning, now)
    if allow_1h and len(bars1h) >= 60:
        if mode == "htf" and source_live(state, "ch02"):
            _try_ch02_htf(state, inst, bars1h, bars4h, bundle.get("funding"), now)
        if mode == "slow" and len(bars4h) >= 80 and len(bars1d) >= 120 and source_live(state, "ch02"):
            _try_ch02_slow(state, inst, bars4h, bars1d, now)
        if source_live(state, "ch03"):
            _try_dual(state, inst, bars15, bars1h, bars4h, learning, now, log_reject, symbol, bundle)
        if source_live(state, "ch04"):
            _try_aegis(state, inst, bars15, bars1h, bars4h, bundle, learning, now, symbol)


def try_liquidity_v3(state, inst, bars1m, bars15, bars1h, bars4h, now) -> dict | None:
    """流动性 v3 纸面开仓：1m 扫单收回 + 1H 顺势，规则与 scripts/wf_liq3.py 走步回测相同。"""
    from . import liq3
    from .accounting import side_cost

    book = _book(state, "ch01")
    ch = state["channels"][book] if book else state["channels"]["ch01"]
    if not book:
        _bump(state["channels"]["ch01"], "autopilot")
        return None
    if liq3.LIVE_SYMBOLS and inst.split("-")[0] not in liq3.LIVE_SYMBOLS:
        return None
    p = liq3.params()
    cooled = _loss_cooled(state, book, now) or (book == "ch00" and _source_cooled(ch, "ch01", now))
    if cooled or _cooling(ch, inst, now, int(p["cooldown_min"]) * 60_000):
        _bump(ch, "cooldown")
        return None
    if any(x["instId"] == inst and x.get("qty", 0) > 0 for x in ch["positions"]):
        _bump(ch, "open")
        return None
    slots = int(state["config"][book].get("maxPos") or 1)
    if book != "ch00" and len([x for x in ch["positions"] if x.get("qty", 0) > 0]) >= slots:
        _bump(ch, "max_pos")
        return None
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
    if not sig:
        _bump(ch, why or "no_setup")
        return None
    entry, sl = sig["entry"], sig["sl"]
    from .config import SOURCE_LEVERAGE

    qty, margin, lev, why = _size(state, book, entry, sl, inst=inst, lev_cap=SOURCE_LEVERAGE["ch01"])
    if qty <= 0:
        _bump(ch, "lot")
        from .broker import _log

        _log(ch, state, now, f"SKIP {inst.split('-')[0]} · {why}", inst, book)
        return None
    st = liq3.exit_state(sig["side"], entry, sl, now, p)
    packed = {
        "side": sig["side"], "entry": entry, "sl": sl, "tp1": st["tp1"], "tp2": 0.0,
        "order": "market", "model": "SWEEP-1m", "grade": "A", "score": 70,
        "setup": "震荡区间扫单收回" if (sig.get("feats") or {}).get("chop") else "1H 顺势 · 1m 扫单收回",
        "note": f"扫单收回 · 止损 {sig['dist']*100:.2f}%",
        "components": {f"ch01.{k}": 1 for k, on in sig["feats"].items() if on},
    }
    packed = _enrich(packed, inst, qty, margin, lev, now, now + int(p["max_hold_min"]) * 60_000, False)
    packed["layer2Qty"] = 0
    _stamp_source(packed, "ch01")
    pos = open_from_signal(state, book, packed, now, radar=False)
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


def settle_ch02_bar(state, inst: str, f: dict, now: int) -> None:
    """15 分钟收盘用整根 K 线走出场。每个收盘只跑一次。轮询里的最新价只检查已经挂上的止损。"""
    from .broker import manage_position

    ch = state["channels"]["ch02"]
    bar_ts = int(f.get("ts") or 0)
    bar = {
        "ts": bar_ts,
        "o": f["o"],
        "h": f["h"],
        "l": f["l"],
        "c": f["c"],
        "atr1h": f.get("atr1h") or 0.0,
        "atr15": f.get("atr") or 0.0,
        "trend1h": f.get("trend1h"),
    }
    for pos in list(ch["positions"]):
        if pos.get("instId") != inst or pos.get("qty", 0) <= 0:
            continue
        if int(pos.get("ch02ExitTs") or 0) == bar_ts:
            continue
        pos["ch02ExitTs"] = bar_ts
        manage_position(ch, state, pos, bar, now, f.get("atr") or 0.0)


def place_ch02(state, inst: str, f: dict, now: int, quote_vol: float | None = None) -> None:
    """15 分钟路径。entryMode 为 slow 或 htf 时不从这里开仓。"""
    import engine.config as cfg
    from .broker import _log, _push_event, open_from_signal
    from .config import MAKER
    from .decide import ch02_pullback_limit, decide_impulse, decide_ta

    ch = state["channels"]["ch02"]
    conf = state["config"]["ch02"]
    if not _enabled(state, "ch02"):
        _bump(ch, "autopilot")
        return
    if _loss_cooled(state, "ch02", now) or _cooling(ch, inst, now, 3 * TF_1H):
        _bump(ch, "cooldown")
        return
    mode = conf.get("entryMode") or "slow"
    if mode in ("htf", "slow"):
        return
    if any(p.get("qty", 0) > 0 for p in ch["positions"]):
        _bump(ch, "open")
        return
    if any(p["instId"] == inst for p in ch["plans"]):
        _bump(ch, "open")
        return
    if mode == "limit" and ch["plans"]:
        _bump(ch, "open")
        return
    sig = decide_ta(f)
    if not sig:
        sig, _why = decide_impulse(f, quote_vol=quote_vol)
    if not sig:
        _bump(ch, "no_setup")
        return
    if mode == "limit":
        sig = ch02_pullback_limit(sig, f)
        if not sig:
            _bump(ch, "no_setup")
            return
        sig["entryRate"] = float(conf.get("makerRate") or MAKER)
        sig["afterTs"] = int(f.get("ts") or 0)
        sig["exitMode"] = "trail"
        expiry = now + int(cfg.CH02_LIMIT_BARS) * TF_15
    else:
        sig["exitMode"] = "partial"
        sig.pop("entryRate", None)
        expiry = now + 6 * TF_1H
    qty, margin, lev, why = _size(state, "ch02", sig["entry"], sig["sl"], 1.0, inst=inst)
    if qty <= 0:
        _bump(ch, "lot")
        _log(ch, state, now, f"SKIP {inst.split('-')[0]} · {why}", inst, "ch02")
        return
    sig = _enrich(sig, inst, qty, margin, lev, now, expiry, True)
    sig["expiry"] = expiry
    if sig["order"] == "limit":
        ch["plans"].append(sig)
        ch["scan"]["passed"] = ch["scan"].get("passed", 0) + 1
        _push_event(ch, now, f"挂单 {sig['symbol']} {sig['side']} @{sig['entry']:.6g} · {sig['score']:.0f}分", "OPEN")
        _log(ch, state, now, f"PLAN {sig['symbol']} {sig['note']}", inst, "ch02")
    else:
        open_from_signal(state, "ch02", sig, now, radar=True)
    learn_watch(state, "ch02", inst, sig["side"], sig["entry"], sig.get("components") or {}, now, 8 * TF_15)


def _settle_slow_bar(state, inst: str, f: dict, now: int) -> None:
    from .broker import manage_position, maybe_pyramid

    bar = {
        "ts": f["ts"],
        "o": f["o"],
        "h": f["h"],
        "l": f["l"],
        "c": f["c"],
        "atrSlow": f["atr"],
        "trendDaily": f["trend"],
    }
    for cid in (("ch02", "ch00") if show_legacy(state) or state.get("research") else ("ch00",)):
        ch = state["channels"].get(cid)
        if not ch:
            continue
        for pos in list(ch["positions"]):
            if pos.get("instId") != inst or pos.get("qty", 0) <= 0 or pos.get("exitMode") != "slow":
                continue
            if cid == "ch00" and pos.get("source") not in (None, "", "ch02"):
                continue
            if int(pos.get("ch02ExitTs") or 0) == int(f["ts"]):
                continue
            pos["ch02ExitTs"] = int(f["ts"])
            manage_position(ch, state, pos, bar, now, f["atr"])
            if float(pos.get("qty") or 0) > 0 and not pos.get("closed"):
                maybe_pyramid(state, cid, pos, bar, now)


def _try_ch02_slow(state, inst, bars4h, bars1d, now) -> None:
    """慢趋势。4 小时回踩或日线对齐，同一根 K 线只处理一次。"""
    import engine.config as cfg
    from .broker import _log, fill_plans, open_from_signal
    from .config import MAKER, SOURCE_LEVERAGE
    from .slow import build_1d_rows, build_4h_rows, slow_1d_signal, slow_4h_signal, slow_limit

    book = _book(state, "ch02")
    kind = cfg.CH02_SLOW_KIND
    fast, mid, slow_n = cfg.CH02_SLOW_FAST, cfg.CH02_SLOW_MID, cfg.CH02_SLOW_SLOW
    if kind == "1d":
        rows = build_1d_rows(bars1d, fast, mid, slow_n)
    else:
        rows = build_4h_rows(bars4h, bars1d, fast, mid, slow_n)
    if not rows:
        return
    f = rows[-1]
    if int(f["close_ts"]) > int(now) + 60_000:
        return
    seen = state.setdefault("ch02SlowSeen", {})
    key = f"{inst}:{kind}"
    if int(seen.get(key) or 0) == int(f["ts"]):
        return
    seen[key] = int(f["ts"])
    bar = {
        "ts": f["ts"],
        "o": f["o"],
        "h": f["h"],
        "l": f["l"],
        "c": f["c"],
        "atrSlow": f["atr"],
        "trendDaily": f["trend"],
    }
    _settle_slow_bar(state, inst, f, now)
    if not book:
        return
    ch = state["channels"][book]
    conf = state["config"]["ch02"]
    if conf.get("entryStyle") == "maker":
        fill_plans(state, book, inst, bar, now)
    cooled = _loss_cooled(state, book, now) or (book == "ch00" and _source_cooled(ch, "ch02", now))
    if cooled or _cooling(ch, inst, now, 4 * TF_1H):
        return
    if book != "ch00" and (any(p.get("qty", 0) > 0 for p in ch["positions"]) or ch["plans"]):
        return
    if any(p.get("instId") == inst and p.get("qty", 0) > 0 for p in ch["positions"]):
        return
    sig, _why = slow_1d_signal(f) if kind == "1d" else slow_4h_signal(f)
    if not sig:
        return
    if conf.get("entryStyle") == "maker":
        sig = slow_limit(sig, f)
        if not sig:
            return
        sig["entryRate"] = float(conf.get("makerRate") or MAKER)
        sig["afterTs"] = int(f["ts"])
        expiry = now + (2 * 24 * 60 * 60 * 1000 if kind == "1d" else 2 * 4 * 60 * 60 * 1000)
    else:
        expiry = now + int(cfg.CH02_SLOW_HOLD_MS)
    qty, margin, lev, why = _size(state, book, sig["entry"], sig["sl"], 1.0, inst=inst, lev_cap=SOURCE_LEVERAGE["ch02"])
    if qty <= 0:
        _log(ch, state, now, f"SKIP {inst.split('-')[0]} · {why}", inst, book)
        return
    sig = _enrich(sig, inst, qty, margin, lev, now, expiry, True)
    sig["expiry"] = expiry
    _stamp_source(sig, "ch02")
    if sig["order"] == "limit":
        ch["plans"].append(sig)
    else:
        open_from_signal(state, book, sig, now, radar=True)


def _try_ch02_htf(state, inst, bars1h, bars4h, funding, now) -> None:
    """1 小时收盘才看突破。同一根小时 K 只处理一次。"""
    from .broker import _log, fill_plans, open_from_signal
    from .config import MAKER
    from .htf import build_htf_rows, htf_retest_limit, htf_signal

    ch = state["channels"]["ch02"]
    conf = state["config"]["ch02"]
    if not _enabled(state, "ch02"):
        return
    rows = build_htf_rows(bars1h, bars4h)
    if not rows:
        return
    f = rows[-1]
    seen = state.setdefault("ch02HtfSeen", {})
    if int(seen.get(inst) or 0) == int(f["ts"]):
        return
    seen[inst] = int(f["ts"])
    bar = {
        "ts": f["ts"],
        "o": f["o"],
        "h": f["h"],
        "l": f["l"],
        "c": f["c"],
        "atr1h": f["atr"],
        "trend4h": f["trend4h"],
    }
    fill_plans(state, "ch02", inst, bar, now)
    for pos in list(ch["positions"]):
        if pos.get("instId") != inst or pos.get("qty", 0) <= 0:
            continue
        if int(pos.get("ch02ExitTs") or 0) == int(f["ts"]):
            continue
        pos["ch02ExitTs"] = int(f["ts"])
        from .broker import manage_position

        manage_position(ch, state, pos, bar, now, f["atr"])
    if not _enabled(state, "ch02"):
        return
    if _loss_cooled(state, "ch02", now) or _cooling(ch, inst, now, 3 * TF_1H):
        return
    if any(p.get("qty", 0) > 0 for p in ch["positions"]) or ch["plans"]:
        return
    rate = funding if isinstance(funding, (int, float)) else None
    sig, _why = htf_signal(f, rate)
    if not sig:
        return
    maker = conf.get("entryStyle") == "maker"
    if maker:
        sig = htf_retest_limit(sig, f)
        if not sig:
            return
        sig["entryRate"] = float(conf.get("makerRate") or MAKER)
        sig["afterTs"] = int(f["ts"])
        expiry = now + 4 * TF_1H
    else:
        expiry = now + 6 * TF_1H
    qty, margin, lev, why = _size(state, "ch02", sig["entry"], sig["sl"], 1.0, inst=inst)
    if qty <= 0:
        _log(ch, state, now, f"SKIP {inst.split('-')[0]} · {why}", inst, "ch02")
        return
    sig = _enrich(sig, inst, qty, margin, lev, now, expiry, True)
    sig["expiry"] = expiry
    if sig["order"] == "limit":
        ch["plans"].append(sig)
    else:
        open_from_signal(state, "ch02", sig, now, radar=True)


def _try_ta(state, inst, bars15, bars1h, bars4h, bundle, learning, now) -> None:
    _ = learning
    from .broker import fill_plans
    from .decide import build_feature_rows

    if bars15:
        last = bars15[-1]
        # 先让上一根挂单在这根收盘里成交。新挂单要等下一根。
        fill_plans(
            state,
            "ch02",
            inst,
            {"ts": last["ts"], "o": last["o"], "h": last["h"], "l": last["l"], "c": last["c"], "atr15": 0.0},
            now,
        )
    rows = build_feature_rows(bars15, bars1h, bars4h) if bars15 and bars1h else []
    if not rows:
        return
    settle_ch02_bar(state, inst, rows[-1], now)
    place_ch02(state, inst, rows[-1], now, _quote_vol(bundle))


def _try_dual(state, inst, bars15, bars1h, bars4h, learning, now, log_reject, symbol, bundle) -> None:
    book = _book(state, "ch03")
    if not book:
        _bump(state["channels"]["ch03"], "autopilot")
        return
    ch = state["channels"][book]
    cooled = _loss_cooled(state, book, now) or (book == "ch00" and _source_cooled(ch, "ch03", now))
    if cooled or _cooling(ch, inst, now, 6 * TF_1H):
        _bump(ch, "cooldown")
        return
    if any(p["instId"] == inst and p.get("qty", 0) > 0 for p in ch["positions"]):
        _bump(ch, "open")
        return
    if book != "ch00" and any(p.get("qty", 0) > 0 for p in ch["positions"]):
        _bump(ch, "open")
        return
    from .decide import build_feature_rows, decide_dual

    rows = build_feature_rows(bars15, bars1h, bars4h)
    feat = rows[-1] if rows else None
    sig, reject = (None, None)
    if feat and feat.get("hour_close"):
        sig, reject = decide_dual(feat)
    _ = learning
    if reject:
        _bump(ch, "rule")
        if log_reject and ("槽位" in reject or "成本" in reject or "止损" in reject):
            from .broker import _log

            _log(ch, state, now, f"FILTERED {symbol} · {reject}", inst, "ch03")
        return
    if not sig:
        _bump(ch, "no_setup")
        return
    from .config import SOURCE_LEVERAGE

    qty, margin, lev, why = _size(state, book, sig["entry"], sig["sl"], 1.0, inst=inst, lev_cap=SOURCE_LEVERAGE["ch03"])
    if qty <= 0:
        _bump(ch, "lot")
        from .broker import _log

        _log(ch, state, now, f"SKIP {symbol} · {why}", inst, book)
        return
    sig = _enrich(sig, inst, qty, margin, lev, now, now + TF_1H, True)
    sig["tier"] = (bundle.get("tier") or sig.get("tier") or "")
    _stamp_source(sig, "ch03")
    opened = open_from_signal(state, book, sig, now, radar=True)
    if opened:
        learn_watch(state, "ch03", inst, sig["side"], sig["entry"], sig.get("components") or {}, now, 8 * TF_1H)


def _try_aegis(state, inst, bars15, bars1h, bars4h, bundle, learning, now, symbol) -> None:
    book = _book(state, "ch04")
    if not book:
        _bump(state["channels"]["ch04"], "autopilot")
        return
    ch = state["channels"][book]
    cooled = _loss_cooled(state, book, now) or (book == "ch00" and _source_cooled(ch, "ch04", now))
    if cooled or _cooling(ch, inst, now, 8 * TF_1H):
        _bump(ch, "cooldown")
        return
    if any(p["instId"] == inst and p.get("qty", 0) > 0 for p in ch["positions"]):
        _bump(ch, "open")
        return
    if book != "ch00" and any(p.get("qty", 0) > 0 for p in ch["positions"]):
        _bump(ch, "open")
        return
    from .decide import build_feature_rows, decide_aegis

    rows = build_feature_rows(bars15, bars1h, bars4h)
    feat = rows[-1] if rows else None
    sig = None
    if feat and feat.get("hour_close"):
        sig = decide_aegis(feat, bundle.get("oiChg"), bundle.get("funding"))
    _ = learning
    if not sig:
        _bump(ch, "no_setup")
        return
    from .config import SOURCE_LEVERAGE

    qty, margin, lev, why = _size(state, book, sig["entry"], sig["sl"], 1.0, inst=inst, lev_cap=SOURCE_LEVERAGE["ch04"])
    if qty <= 0:
        _bump(ch, "lot")
        from .broker import _log

        _log(ch, state, now, f"SKIP {symbol} · {why}", inst, book)
        return
    # 杠杆与保证金以配置为准。总账户用神盾自己的 3 倍上限。
    sig = _enrich(sig, inst, qty, margin, lev, now, now + TF_1H, True)
    _stamp_source(sig, "ch04")
    note_oi = bundle.get("oiUsd")
    if note_oi:
        sig["note"] = f"OI ${note_oi/1e6:.0f}M · {sig['note']}"
    opened = open_from_signal(state, book, sig, now, radar=True)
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
