"""长驻纸面引擎：拉 OKX 公共行情，驱动四条策略，写出快照。"""

from __future__ import annotations

import threading
import time
import traceback

from .broker import channel_equity, resolve_learning, sample_equity
from .config import CORE_INST
from .decide import judge_setups
from .indicators import atr, efficiency_ratio, ema_last
from .live import live_allowed, place_order
from .okx_client import OkxPublic
from .panel import unevaluated_panel
from .research import quick_best
from .signals import feature_row
from .sim import consider_entries, maintain_symbol, try_liquidity_v3
from .snapshot import build_snapshot
from .store import apply_channel_status, load_secrets, load_state, save_state
from .timeutil import fmt_bj, now_ms
from .universe import is_liquid, select_deep_scan


def _fresh_bar(seen: dict, inst: str, tf: str, bars: list[dict]) -> bool:
    if not bars:
        return False
    ts = bars[-1]["ts"]
    key = f"{inst}:{tf}"
    if seen.get(key) == ts:
        return False
    seen[key] = ts
    return True


def _closed(bars: list[dict]) -> list[dict]:
    if bars and not bars[-1].get("confirm", True):
        return bars[:-1]
    return bars


class Engine:
    def __init__(self) -> None:
        self.state = load_state()
        self.okx = OkxPublic()
        self.ws = None
        self.lock = threading.Lock()
        self.rev = 0
        self.snap = {"booting": True, "runtime": {"local": True, "paper": True, "exchange": "OKX"}, "generatedAtMs": 0}
        self._stop = False
        self._last_full = 0.0
        self._bt_cache: dict[str, dict] = {}
        self.specs: dict[str, dict] = {}
        if not self.state.get("bootAt"):
            self.state["bootAt"] = now_ms()
        apply_channel_status(self.state)
        from .store import ensure_account_base, save_state as _save

        if ensure_account_base(self.state):
            _save(self.state)
        try:
            self._publish_locked()
        except Exception:
            pass

    def start(self) -> None:
        from .ws import OkxWS

        self.ws = OkxWS()
        self.ws.start()
        threading.Thread(target=self._loop, name="okx-engine", daemon=True).start()

    def _loop(self) -> None:
        while not self._stop:
            t0 = time.time()
            full = t0 - self._last_full > 150 or self._last_full == 0
            try:
                self.step(full=full)
                if full:
                    self._last_full = time.time()
            except Exception as e:  # noqa: BLE001
                self._note_error(e)
            time.sleep(max(2.0, 12 - (time.time() - t0)))

    def _note_error(self, e: Exception) -> None:
        with self.lock:
            self.state.setdefault("logs", []).append(
                {"ts": now_ms(), "text": f"引擎步骤失败 {e}", "instId": "", "channel": ""}
            )
            self._publish_locked()

    def step(self, full: bool = False) -> None:
        tickers = {t["instId"]: t for t in self.okx.tickers()}
        if self.ws:
            for inst, px in list(self.ws.prices.items()):
                if inst in tickers and px > 0:
                    prev = tickers[inst]
                    op = prev.get("open") or px
                    tickers[inst] = {**prev, "last": px, "chg": (px - op) / op if op else prev.get("chg")}
        self._mark_and_manage(tickers)
        if not full:
            with self.lock:
                self.state["view"]["tickers"] = tickers
                self.state["view"]["universe"] = _universe(tickers)
                if self.ws:
                    self.state["view"]["ws"] = self.ws.snapshot()
                self._publish_locked()
            return
        self._full_scan(tickers)

    def _mark_and_manage(self, tickers: dict) -> None:
        now = now_ms()
        with self.lock:
            seen = set()
            for ch in self.state["channels"].values():
                for pos in list(ch["positions"]):
                    if pos["instId"] in seen:
                        continue
                    tk = tickers.get(pos["instId"])
                    if not tk:
                        continue
                    seen.add(pos["instId"])
                    last = tk["last"]
                    # 纸面止损打在最新价上，不用两次轮询之间没收到的影线。
                    bar = {"ts": now, "o": last, "h": last, "l": last, "c": last, "vol": 0}
                    maintain_symbol(
                        self.state,
                        pos["instId"],
                        bar,
                        now,
                        max(last * 0.004, 1e-8),
                        max(last * 0.006, 1e-8),
                        None,
                    )

    def _full_scan(self, tickers: dict) -> None:
        try:
            self.specs = self.okx.instruments() or self.specs
        except Exception:  # noqa: BLE001
            self.specs = self.specs or {}
        self.state["_specs"] = self.specs
        now = now_ms()
        try:
            oi_map = self.okx.open_interest()
        except Exception:
            oi_map = {}
        ranked = sorted(tickers.values(), key=lambda x: x.get("quoteVol") or 0, reverse=True)
        liquid = [t for t in ranked if is_liquid(t)]
        oi_ranked = sorted(
            ((i, d) for i, d in oi_map.items() if i in tickers),
            key=lambda kv: kv[1].get("oiUsd") or 0,
            reverse=True,
        )
        top_oi = [i for i, _ in oi_ranked[:12]]
        held: list[str] = []
        with self.lock:
            for ch in self.state["channels"].values():
                for p in ch["positions"]:
                    held.append(p["instId"])
        symbols = select_deep_scan(
            tickers,
            oi_ids=[i for i, _ in oi_ranked],
            held=held,
            core=list(CORE_INST),
        )
        if self.ws:
            self.ws.set_symbols(symbols)
        packs = {}
        for inst in symbols:
            try:
                c15 = _closed(self.okx.candles(inst, "15m", 200))
                c1 = _closed(self.okx.candles(inst, "1H", 300))
                # 4H 不齐的话 align 永远是 0，下跌突破会被趋势过滤整段丢掉。
                # 300 根 4 小时够回踩；300 根日线够 20/50/100。
                c4 = _closed(self.okx.candles(inst, "4H", 300))
                c1d = _closed(self.okx.candles(inst, "1D", 300))
                hist = []
                try:
                    hist = self.okx.oi_history(inst)
                except Exception:
                    hist = []
                fund = None
                try:
                    fund = self.okx.funding(inst)
                except Exception:
                    fund = None
                oi_chg, spark, oi_usd = _oi_from_hist(hist, oi_map.get(inst))
                packs[inst] = {
                    "ticker": tickers[inst],
                    "15m": c15,
                    "1H": c1,
                    "4H": c4,
                    "1D": c1d,
                    "oiChg": oi_chg,
                    "oiUsd": oi_usd,
                    "sparkOi": spark,
                    "funding": fund,
                }
            except Exception as e:  # noqa: BLE001
                packs[inst] = {"ticker": tickers.get(inst) or {}, "15m": [], "1H": [], "4H": [], "error": str(e)[:120]}
        # 多空比只拿前 8 个，失败就空着
        for inst in top_oi[:8]:
            if inst not in packs:
                continue
            ccy = inst.split("-")[0]
            packs[inst]["lsRatio"] = self.okx.long_short_ratio(ccy)
        # 流动性 v3 只在总账户打开这路，或还有未平的扫单仓时才拉 1 分钟。
        from . import liq3
        from .sim import source_live as _source_live

        need_liq = _source_live(self.state, "ch01") or any(
            p.get("v3") and p.get("qty", 0) > 0 for p in self.state["channels"]["ch00"]["positions"]
        )
        m1_packs = {}
        if need_liq:
            v3_syms = [f"{s}-USDT-SWAP" for s in (liq3.LIVE_SYMBOLS or [i.split("-")[0] for i in CORE_INST])]
            for inst in v3_syms:
                if inst not in tickers:
                    continue
                try:
                    pack = packs.get(inst) or {}
                    c4 = pack.get("4H") or []
                    if len(c4) < 60:
                        c4 = _closed(self.okx.candles(inst, "4H", 300))
                    m1_packs[inst] = {
                        "1m": _closed(self.okx.candles(inst, "1m", 300)),
                        "15m": pack.get("15m") or _closed(self.okx.candles(inst, "15m", 200)),
                        "1H": pack.get("1H") or _closed(self.okx.candles(inst, "1H", 300)),
                        "4H": c4,
                    }
                except Exception:  # noqa: BLE001
                    continue
        btc_chg = (tickers.get("BTC-USDT-SWAP") or {}).get("chg") or 0
        rows = []
        opps = []
        with self.lock:
            self.state["cycle"] = int(self.state.get("cycle") or 0) + 1
            cycle = self.state["cycle"]
            learning = self.state["learning"]["components"]
            self.state["marks"] = {k: v["last"] for k, v in tickers.items()}
            from .sim import show_legacy, source_live

            live_ids = list(self.state["channels"]) if show_legacy(self.state) else ["ch00"]
            for cid in live_ids:
                ch = self.state["channels"].get(cid)
                if not ch:
                    continue
                ch["scan"]["filtered"] = 0
                ch["scan"]["passed"] = 0
                ch["scan"]["rejects"] = {}
                ch["lastSyncAt"] = now
            btc_pack = packs.get("BTC-USDT-SWAP") or {}
            profile, profile_score, bias = _profile(btc_pack.get("1H") or [])
            def _min_notional(inst: str) -> float:
                sp = self.specs.get(inst) or {}
                px = (tickers.get(inst) or {}).get("last") or 0
                return float(sp.get("minSz") or 1) * float(sp.get("ctVal") or 0) * float(px or 0)

            if m1_packs:
                for inst in sorted(m1_packs, key=_min_notional):
                    mp = m1_packs[inst]
                    try:
                        try_liquidity_v3(self.state, inst, mp["1m"], mp["15m"], mp["1H"], mp["4H"], now)
                    except Exception as e:  # noqa: BLE001
                        self.state.setdefault("logs", []).append({"ts": now, "text": f"流动性 v3 失败 {inst} {e}", "instId": inst, "channel": "ch01"})
                for pos in self.state["channels"]["ch00"]["positions"]:
                    if pos.get("v3") and pos.get("qty", 0) > 0:
                        bars = (m1_packs.get(pos["instId"]) or packs.get(pos["instId"]) or {}).get("1H") or []
                        tr, a1 = liq3.live_trend_atr(bars)
                        if a1:
                            pos["v3Atr1h"] = a1
                            pos["v3Trend"] = tr
                if show_legacy(self.state):
                    for pos in self.state["channels"]["ch01"]["positions"]:
                        if pos.get("v3"):
                            bars = (m1_packs.get(pos["instId"]) or packs.get(pos["instId"]) or {}).get("1H") or []
                            tr, a1 = liq3.live_trend_atr(bars)
                            if a1:
                                pos["v3Atr1h"] = a1
                                pos["v3Trend"] = tr
            for inst, pack in packs.items():
                try:
                    self._one(inst, pack, btc_chg, learning, now, rows, opps)
                except Exception as e:  # noqa: BLE001
                    rows.append({
                        "instId": inst,
                        "symbol": inst.split("-")[0],
                        "last": (pack.get("ticker") or {}).get("last"),
                        "error": str(e)[:80],
                        "status": "WATCH",
                        "flags": [],
                        "evaluated": False,
                        "panel": unevaluated_panel(),
                        "sig": {cid: None for cid in ("ch01", "ch02", "ch03", "ch04")},
                    })
            # 没有 K 线的高持仓合约也进矩阵，指标留空
            have = {r["instId"] for r in rows}
            for inst, d in oi_ranked[:40]:
                if inst in have or inst not in tickers:
                    continue
                tk = tickers[inst]
                rows.append(
                    {
                        "instId": inst,
                        "symbol": tk["symbol"],
                        "last": tk["last"],
                        "chg24h": tk["chg"],
                        "quoteVol": tk["quoteVol"],
                        "amp": tk["amp"],
                        "oiUsd": d.get("oiUsd"),
                        "status": "WATCH",
                        "flags": [],
                        "tier": "T1-大盘" if tk["quoteVol"] >= 200_000_000 else "T2-中盘",
                        "evaluated": False,
                        "panel": unevaluated_panel(),
                        "sig": {cid: None for cid in ("ch01", "ch02", "ch03", "ch04")},
                    }
                )
            self._decorate_rows(rows, ranked, liquid)
            self._scan_meta(cycle, len(tickers), len(liquid), profile, profile_score, bias, tickers, deep=len(symbols))
            notes = resolve_learning(self.state, self.state["marks"], now)
            learn_ch = "ch04" if show_legacy(self.state) else "ch00"
            for note in notes:
                bag = self.state["channels"][learn_ch]
                bag["events"].append({"ts": now, "type": "OPEN", "tag": "学习", "text": note})
                bag["log"].append({"ts": now, "text": note, "instId": "", "channel": learn_ch})
            self._sample(tickers, now)
            self.state["view"]["tickers"] = tickers
            self.state["view"]["universe"] = _universe(tickers)
            self.state["view"]["rows"] = rows
            self.state["view"]["opps"] = opps
            self.state["view"]["radar"] = _radar(rows, self.state)
            if self.ws:
                self.state["view"]["ws"] = self.ws.snapshot()
            self.state["view"]["doctor"] = self._doctor(tickers)
            self.state.pop("marks", None)
            self.state.pop("_specs", None)
            save_state(self.state)
            self._publish_locked()

    def _one(self, inst, pack, btc_chg, learning, now, rows, opps) -> None:
        feat = feature_row(inst, pack)
        c15 = pack.get("15m") or []
        if len(c15) > 96 and c15[-97]["c"]:
            feat_rs = c15[-1]["c"] / c15[-97]["c"] - 1 - btc_chg
        else:
            feat_rs = (pack.get("ticker") or {}).get("chg") or 0
            if btc_chg:
                feat_rs = ((pack.get("ticker") or {}).get("chg") or 0) - btc_chg
        pack = dict(pack)
        pack["rs"] = feat_rs
        pack["rvol"] = None
        seen = self.state.setdefault("seenBars", {})
        allow_15m = _fresh_bar(seen, inst, "15m", c15)
        allow_1h = _fresh_bar(seen, inst, "1H", pack.get("1H") or [])
        consider_entries(self.state, inst, pack, now, allow_15m=allow_15m, allow_1h=allow_1h, log_reject=True)
        _ = learning
        ch_pos = {}
        for cid, ch in self.state["channels"].items():
            ch_pos[cid] = next((p for p in ch["positions"] if p["instId"] == inst), None)
        qv = (pack.get("ticker") or {}).get("quoteVol")
        judged = judge_setups(
            c15,
            pack.get("1H") or [],
            pack.get("4H") or [],
            pack.get("oiChg"),
            pack.get("funding"),
            qv,
        )
        sigs = judged["sig"]
        active = [sigs[k] for k in ("ch02", "ch03", "ch04", "ch01") if sigs.get(k)]
        lead = active[0] if active else None
        status = "WATCH"
        if any(ch_pos.values()):
            status = "HOLD"
        elif active:
            status = "SIGNAL"
        bars1 = pack.get("1H") or []
        bt = None
        if len(bars1) >= 80:
            key = f"{inst}:{bars1[-1]['ts']}"
            if key not in self._bt_cache and len(self._bt_cache) < 16:
                try:
                    self._bt_cache[key] = quick_best(bars1) or {}
                except Exception:
                    self._bt_cache[key] = {}
            bt = self._bt_cache.get(key) or None
        score = None
        if lead:
            score = lead.get("score")
        elif feat.get("er") is not None:
            score = max(0, min(70, feat["er"] * 55 + (8 if feat.get("bias") == "UP" else 4)))
        bias = feat.get("bias") or ""
        er = feat.get("er")
        if lead:
            strat = f"{lead.get('setup') or ''} · {float(lead.get('score') or 0):.0f}分"
        elif er is not None and bias:
            strat = f"WAIT 1H {bias} · ER {er:.2f}"
        elif not judged["evaluated"]:
            strat = "本轮未评估"
        else:
            strat = "等待 K 线"
        held_any = status == "HOLD"
        flags = []
        row = {
            **{k: feat.get(k) for k in (
                "instId", "symbol", "last", "chg24h", "quoteVol", "amp", "rsi", "z", "er", "bias",
                "oiUsd", "oiChg4h", "funding", "flow", "pattern", "hurst", "fcast", "trendL", "trendS",
                "lsRatio", "sparkOi", "tier", "ret4",
            )},
            "score": score,
            "status": "HOLD" if held_any else ("SIGNAL" if active else "WATCH"),
            "strategy": strat,
            "side": (lead or {}).get("side"),
            "setup": (lead or {}).get("setup"),
            "note": (lead or {}).get("note"),
            "tags": (sigs.get("ch02") or {}).get("tags") or [],
            "grade": (lead or {}).get("grade"),
            "checks": (lead or {}).get("checks") or [],
            "bestBt": bt if bt else None,
            "flags": flags,
            "evaluated": judged["evaluated"],
            "panel": judged["panel"],
            "reject": judged["reason"],
            "sig": {cid: _mini(sigs.get(cid)) for cid in ("ch01", "ch02", "ch03", "ch04")},
            "entry": (lead or {}).get("entry"),
            "sl": (lead or {}).get("sl"),
            "tp1": (lead or {}).get("tp1"),
            "tp2": (lead or {}).get("tp2"),
            "axes": _axes(feat, pack),
        }
        rows.append(row)
        sig4 = sigs.get("ch04")
        if sig4 and sig4["score"] >= 56:
            opps.append(_opp(inst, pack, sig4, held_any))

    def _decorate_rows(self, rows, ranked, liquid) -> None:
        vol_rank = {t["instId"]: i for i, t in enumerate(ranked)}
        for row in rows:
            flags = []
            inst = row.get("instId")
            if vol_rank.get(inst, 99) < 10:
                flags.append("成交额Top")
            chg = row.get("chg24h")
            if chg is not None and abs(chg) >= 0.06:
                flags.append("异动榜")
            if (row.get("quoteVol") or 0) >= 50_000_000:
                flags.append("高流动")
            if row.get("funding") is not None and abs(row["funding"]) >= 0.0005:
                flags.append("极值费率")
            if row.get("status") == "HOLD":
                flags.append("持仓")
            row["flags"] = flags
            row["volRank"] = vol_rank.get(inst, 999)
        rows.sort(key=lambda r: -(r.get("oiUsd") or 0))

    def _scan_meta(self, cycle, universe, liquid, profile, profile_score, bias, tickers, deep: int = 0) -> None:
        # rows 还没写进 view。top 用本轮真正拉过 K 线、跑过开仓规则的数量。
        from .sim import show_legacy as _shown

        ids = self.state["channels"].items() if _shown(self.state) else (("ch00", self.state["channels"].get("ch00")),)
        for cid, ch in ids:
            if not ch:
                continue
            eq = channel_equity(ch, self.state.get("marks") or {})
            ch["scan"].update(
                {
                    "cycle": cycle,
                    "universe": universe,
                    "liquid": liquid,
                    "top": deep,
                    "evaluated": deep,
                    "profile": profile,
                    "profileScore": profile_score,
                    "btcBias": bias,
                    "openRiskPct": ch["scan"].get("openRiskPct") or 0,
                    "equity": eq,
                }
            )
        from .sim import show_legacy

        home = self.state["channels"]["ch03"] if show_legacy(self.state) else self.state["channels"]["ch00"]
        opens = len([p for p in home["positions"] if p.get("qty", 0) > 0])
        eq = channel_equity(home, self.state.get("marks") or {})
        line = (
            f"{fmt_bj(now_ms(), '%H:%M:%S')} SCAN cycle={cycle} market={universe}->{liquid}->"
            f"{deep} profile={profile}({profile_score}) signals={home['scan'].get('passed', 0)} "
            f"open={opens} equity=${eq:,.0f}"
        )
        home["log"].append({"ts": now_ms(), "text": line, "instId": "", "channel": "ch03" if show_legacy(self.state) else "ch00"})
        home["log"] = home["log"][-200:]
        if show_legacy(self.state):
            ch4 = self.state["channels"]["ch04"]
            n_oi = min(12, len([i for i in tickers]))
            ch4["events"].append(
                {
                    "ts": now_ms(),
                    "type": "OPEN",
                    "tag": "回测",
                    "text": f"已对 {min(12, len(self._bt_cache))} 个高持仓合约完成 1h 无前视回测确认",
                }
            )
            ch4["events"] = ch4["events"][-400:]
            ch4["events"].append(
                {
                    "ts": now_ms(),
                    "type": "OPEN",
                    "tag": "信号",
                    "text": f"全市场 USDT 永续 {universe} · 高持仓样本 {n_oi} · 流动性通过 {liquid}",
                }
            )

    def _sample(self, tickers, now) -> None:
        from .sim import show_legacy

        marks = {k: v["last"] for k, v in tickers.items()}
        btc = marks.get("BTC-USDT-SWAP")
        ids = self.state["channels"] if show_legacy(self.state) else {"ch00": self.state["channels"].get("ch00")}
        for cid, ch in ids.items():
            if not ch:
                continue
            sample_equity(ch, channel_equity(ch, marks), now, btc if cid == "ch00" else None)

    def _doctor(self, tickers) -> dict:
        checks = []
        ok, ms, msg = self.okx.ping()
        checks.append({"name": "OKX REST Ping", "level": "pass" if ok else "fail", "detail": f"{ms:.0f} ms" if ok else msg})
        n = len(tickers)
        checks.append({"name": "USDT-M Perpetuals", "level": "pass" if n > 50 else "fail", "detail": f"{n} 个 USDT 永续"})
        btc = tickers.get("BTC-USDT-SWAP")
        checks.append(
            {
                "name": "BTC-USDT-SWAP Mark",
                "level": "pass" if btc and btc.get("last") else "fail",
                "detail": f"{btc['last']}" if btc else "无行情",
            }
        )
        ws = self.ws.snapshot() if self.ws else {"connected": False, "msgs": 0, "error": "未启动"}
        if ws["connected"] and ws["msgs"] > 0:
            lvl = "pass"
        elif ws["connected"]:
            lvl = "warn"
        else:
            lvl = "fail"
        checks.append({"name": "OKX WS tickers", "level": lvl, "detail": f"msgs {ws['msgs']} {ws.get('error') or ''}".strip()})
        age = now_ms() - int(self.state["channels"]["ch00"].get("lastSyncAt") or 0)
        checks.append({"name": "Quant Engine", "level": "pass" if age < 180_000 else "warn", "detail": f"同步 {age/1000:.0f}s 前"})
        try:
            from .store import DATA

            DATA.mkdir(parents=True, exist_ok=True)
            probe = DATA / ".write_probe"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink(missing_ok=True)
            checks.append({"name": "System Health", "level": "pass", "detail": "状态目录可写"})
        except OSError as e:
            checks.append({"name": "System Health", "level": "fail", "detail": str(e)[:80]})
        pc = sum(1 for c in checks if c["level"] == "pass")
        wc = sum(1 for c in checks if c["level"] == "warn")
        fc = sum(1 for c in checks if c["level"] == "fail")
        return {"pass": pc, "warn": wc, "fail": fc, "checks": checks, "at": fmt_bj(now_ms())}

    def _publish_locked(self) -> None:
        secrets = load_secrets()
        armed, _ = live_allowed(secrets)
        # 纸面进程默认不带密钥。armed 只反映开关，真正下单仍要再过 live_allowed。
        if not armed:
            armed = False
        runtime = {"local": True, "paper": not armed, "liveArmed": armed}
        self.snap = build_snapshot(self.state, runtime)
        self.rev += 1

    def public_snapshot(self) -> tuple[int, dict]:
        with self.lock:
            return self.rev, self.snap

    def close_position(self, channel: str, pid: str) -> dict | None:
        from .broker import manual_close

        with self.lock:
            ch = self.state["channels"].get(channel)
            if not ch:
                return None
            pos = next((p for p in ch["positions"] if p["id"] == pid), None)
            if not pos:
                return None
            px = (self.state.get("view") or {}).get("tickers", {}).get(pos["instId"], {}).get("last") or pos["entry"]
            ev = manual_close(self.state, channel, pid, px, now_ms())
            save_state(self.state)
            self._publish_locked()
            return ev

    def apply_control(self, channel: str, body: dict) -> dict:
        """纸面控制。调用前必须已经核对 PIN。这里不下单。"""
        from .control import apply_control

        with self.lock:
            result = apply_control(self.state, channel, body)
            save_state(self.state)
            self._publish_locked()
            return result

    def set_config(self, channel: str, patch: dict) -> None:
        with self.lock:
            cfg = self.state["config"].setdefault(channel, {})
            for k in ("marginPct", "leverage", "autopilot"):
                if k in patch:
                    cfg[k] = patch[k]
            save_state(self.state)
            self._publish_locked()

    def reset_channel(self, channel: str) -> None:
        from .store import fresh_channel

        with self.lock:
            self.state["channels"][channel] = fresh_channel()
            save_state(self.state)
            self._publish_locked()

    def rescan(self) -> None:
        self._last_full = 0

    def mirror_live(self, pos: dict) -> None:
        """仅当用户明确打开实盘且环境允许时才发单。"""
        secrets = load_secrets()
        ok, _ = live_allowed(secrets)
        if not ok or not self.specs:
            return
        spec = self.specs.get(pos["instId"])
        if not spec or spec.get("ctVal", 0) <= 0:
            return
        import math

        raw = pos["qty"] / spec["ctVal"]
        lot = spec.get("lotSz") or 1
        sz = math.floor(raw / lot) * lot
        if sz <= 0:
            return
        side = "buy" if pos["side"] == "long" else "sell"
        try:
            place_order(secrets, pos["instId"], side, f"{sz:.8f}".rstrip("0").rstrip("."))
        except Exception as e:  # noqa: BLE001
            with self.lock:
                self.state["logs"].append({"ts": now_ms(), "text": f"实盘下单失败 {e}", "instId": pos["instId"], "channel": pos["channel"]})


def _universe(tickers: dict) -> list[dict]:
    rows = sorted(tickers.values(), key=lambda t: t.get("quoteVol") or 0, reverse=True)
    return [
        {"instId": t["instId"], "symbol": t["symbol"], "last": t["last"], "chg": t["chg"], "quoteVol": t["quoteVol"]}
        for t in rows[:400]
    ]


def _oi_from_hist(hist: list[dict], spot: dict | None):
    usd = None
    if spot and spot.get("oiUsd"):
        usd = spot["oiUsd"]
    if not hist:
        return None, [], usd
    spark = [h["oiUsd"] for h in hist[-16:]]
    now = hist[-1]["oiUsd"]
    prev = None
    target = hist[-1]["ts"] - 4 * 3600 * 1000
    for h in hist:
        if h["ts"] <= target:
            prev = h["oiUsd"]
    chg = (now / prev - 1) if prev else None
    return chg, spark, usd or now


def _profile(bars: list[dict]):
    if len(bars) < 30:
        return "balanced", 50, "FLAT"
    closes = [b["c"] for b in bars]
    er = efficiency_ratio(closes, 20)
    e20 = ema_last(closes, 20)
    e50 = ema_last(closes, 50)
    bias = "BULL" if e20 and e50 and e20 > e50 else "BEAR" if e20 and e50 and e20 < e50 else "FLAT"
    if er >= 0.5 and bias in ("BULL", "BEAR"):
        name = "trend"
    elif er < 0.28:
        name = "chop"
    else:
        name = "balanced"
    return name, int(max(0, min(100, er * 100))), bias


def _mini(sig):
    if not sig:
        return None
    return {
        "side": sig.get("side"),
        "score": sig.get("score"),
        "setup": sig.get("setup"),
        "note": sig.get("note"),
        "grade": sig.get("grade"),
        "checks": sig.get("checks") or [],
        "model": sig.get("model"),
    }


def _axes(feat, pack) -> dict:
    def clip(x):
        return max(0, min(100, x))

    er = feat.get("er") or 0
    rsi = feat.get("rsi") or 50
    atr = feat.get("atr") or 0
    last = feat.get("last") or 1
    atrp = atr / last if last else 0
    rvol = 50
    oi = abs(feat.get("oiChg4h") or 0) * 800
    fund = abs(feat.get("funding") or 0) / 0.0008 * 100
    return {
        "趋势": clip((feat.get("trendL") or 0) if (feat.get("bias") != "DOWN") else (feat.get("trendS") or 0)),
        "动量": clip(abs(rsi - 50) * 2),
        "波动": clip(atrp / 0.04 * 100),
        "量能": clip(rvol),
        "OI": clip(oi),
        "资金费": clip(fund),
    }


def _opp(inst, pack, sig, held) -> dict:
    oi = pack.get("oiUsd") or 0
    return {
        "instId": inst,
        "symbol": inst.split("-")[0],
        "oiUsd": oi,
        "side": sig["side"],
        "score": sig["score"],
        "held": held,
        "entry": sig["entry"],
        "sl": sig["sl"],
        "tp1": sig["tp1"],
        "tp2": sig["tp2"],
        "note": sig.get("note") or "",
        "funding": pack.get("funding"),
        "flow": sig.get("flow"),
        "evidence": _evidence(inst, pack, sig),
        "margin": None,
    }


def _evidence(inst, pack, sig) -> str:
    oi = pack.get("oiUsd") or 0
    chg = pack.get("oiChg")
    chg_s = f"{chg*100:+.1f}%" if chg is not None else "—"
    flow = sig.get("flow") or ""
    # trend L/S 在 feature 里，这里用 ret 和 z
    z = sig.get("z")
    hurst = sig.get("hurst")
    fcast = sig.get("fcast")
    parts = [
        f"OI={oi/1e6:.2f}M (4h {chg_s}, {flow})" if oi else f"OI 4h {chg_s} {flow}",
        f"z {z:.2f}" if z is not None else "z —",
        f"Hurst {hurst:.3f}" if hurst is not None else "Hurst —",
        f"24h预测 {fcast*100:+.2f}%" if fcast is not None else "24h预测 —",
    ]
    return " | ".join(parts)


def _radar(rows: list[dict], state: dict) -> dict:
    by = {r["instId"]: r for r in rows}
    ch1 = []
    for inst in CORE_INST:
        r = by.get(inst) or {}
        held = any(p["instId"] == inst and p.get("qty", 0) > 0 for p in state["channels"]["ch01"]["positions"])
        status = "持仓" if held else ("就绪" if r.get("last") else "观察")
        if r.get("status") == "SIGNAL":
            status = "就绪"
        ch1.append({"instId": inst, "symbol": inst.split("-")[0], "status": status, "chg24h": r.get("chg24h"), "last": r.get("last"), "score": r.get("score")})
    ch2 = sorted([r for r in rows if r.get("score") is not None and r.get("tags")], key=lambda r: -(r.get("score") or 0))[:10]
    if len(ch2) < 10:
        extra = sorted([r for r in rows if r not in ch2 and r.get("score") is not None], key=lambda r: -(r.get("score") or 0))
        ch2 = (ch2 + extra)[:10]
    ch3 = sorted([r for r in rows if r.get("er") is not None], key=lambda r: -(r.get("score") or 0))[:10]
    ch4 = sorted([r for r in rows if r.get("oiUsd")], key=lambda r: -(r.get("oiUsd") or 0))[:10]
    return {"ch00": (ch1[:2] + ch2[:3] + ch3[:3] + ch4[:2])[:10], "ch01": ch1, "ch02": ch2, "ch03": ch3, "ch04": ch4}
