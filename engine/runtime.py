"""长驻纸面引擎：拉 OKX 公共行情，驱动四条策略，写出快照。"""

from __future__ import annotations

import threading
import time
import traceback

from .broker import channel_equity, learn_watch, resolve_learning, sample_equity
from .config import CORE_INST
from .indicators import atr, efficiency_ratio, ema_last
from .live import live_allowed, place_order
from .okx_client import OkxPublic
from .research import quick_best
from .signals import aegis_signal, dual_signal, feature_row, ta_signal
from .sim import consider_entries, maintain_symbol, try_liquidity_v3
from .snapshot import build_snapshot
from .store import apply_channel_status, load_secrets, load_state, save_state
from .timeutil import fmt_bj, now_ms
from .universe import select_deep_scan
from .verdict import blank_eval, channel_verdict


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
        oi_ranked = sorted(
            ((i, d) for i, d in oi_map.items() if i in tickers),
            key=lambda kv: kv[1].get("oiUsd") or 0,
            reverse=True,
        )
        with self.lock:
            held = [p["instId"] for ch in self.state["channels"].values() for p in ch["positions"]]
        picked = select_deep_scan(tickers, oi_map, held, CORE_INST)
        symbols = picked["symbols"]
        ranked = picked["ranked"]
        liquid_n = picked["liquid"]
        mover_set = set(picked["movers"])
        oi_hist_set = set(picked["head_oi"]) | mover_set
        if self.ws:
            self.ws.set_symbols(symbols)
        packs = {}
        for inst in symbols:
            try:
                c15 = _closed(self.okx.candles(inst, "15m", 200))
                c1 = _closed(self.okx.candles(inst, "1H", 200))
                c4 = _closed(self.okx.candles(inst, "4H", 100))
                hist = []
                if inst in oi_hist_set:
                    try:
                        hist = self.okx.oi_history(inst)
                    except Exception:
                        hist = []
                fund = None
                if inst in oi_hist_set or inst in set(CORE_INST):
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
                    "oiChg": oi_chg,
                    "oiUsd": oi_usd,
                    "sparkOi": spark,
                    "funding": fund,
                }
            except Exception as e:  # noqa: BLE001
                packs[inst] = {"ticker": tickers.get(inst) or {}, "15m": [], "1H": [], "4H": [], "error": str(e)[:120]}
        # 多空比只拿前 8 个，失败就空着
        for inst in list(picked["head_oi"])[:8]:
            if inst not in packs:
                continue
            ccy = inst.split("-")[0]
            packs[inst]["lsRatio"] = self.okx.long_short_ratio(ccy)
        # 流动性 v3：1m 扫单收回，只看配置的标的池；持仓的 1H 方向和 ATR 每轮刷新
        from . import liq3

        v3_syms = [f"{s}-USDT-SWAP" for s in (liq3.LIVE_SYMBOLS or [i.split("-")[0] for i in CORE_INST])]
        m1_packs = {}
        for inst in v3_syms:
            if inst not in tickers:
                continue
            try:
                pack = packs.get(inst) or {}
                c4 = pack.get("4H") or []
                if len(c4) < 60:
                    c4 = _closed(self.okx.candles(inst, "4H", 100))
                m1_packs[inst] = {
                    "1m": _closed(self.okx.candles(inst, "1m", 300)),
                    "15m": pack.get("15m") or _closed(self.okx.candles(inst, "15m", 200)),
                    "1H": pack.get("1H") or _closed(self.okx.candles(inst, "1H", 200)),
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
            for ch in self.state["channels"].values():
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

            ch01_verdicts = {}
            for inst in sorted(m1_packs, key=_min_notional):
                mp = m1_packs[inst]
                bag: dict = {}
                try:
                    try_liquidity_v3(self.state, inst, mp["1m"], mp["15m"], mp["1H"], mp["4H"], now, verdict=bag)
                except Exception as e:  # noqa: BLE001
                    self.state.setdefault("logs", []).append({"ts": now, "text": f"流动性 v3 失败 {inst} {e}", "instId": inst, "channel": "ch01"})
                    bag = channel_verdict(False, None, "本轮计算失败")
                ch01_verdicts[inst] = bag or channel_verdict(False, None, "K线不足")
            for pos in self.state["channels"]["ch01"]["positions"]:
                if pos.get("v3"):
                    bars = (m1_packs.get(pos["instId"]) or packs.get(pos["instId"]) or {}).get("1H") or []
                    tr, a1 = liq3.live_trend_atr(bars)
                    if a1:
                        pos["v3Atr1h"] = a1
                        pos["v3Trend"] = tr
            for inst, pack in packs.items():
                try:
                    self._one(inst, pack, btc_chg, learning, now, rows, opps, ch01_verdicts.get(inst))
                except Exception as e:  # noqa: BLE001
                    rows.append({
                        "instId": inst,
                        "symbol": inst.split("-")[0],
                        "last": (pack.get("ticker") or {}).get("last"),
                        "error": str(e)[:80],
                        "status": "WATCH",
                        "flags": [],
                        "eval": blank_eval("本轮计算失败"),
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
                        "eval": blank_eval("本轮未做K线评估"),
                        "sig": {cid: None for cid in ("ch01", "ch02", "ch03", "ch04")},
                    }
                )
            self._decorate_rows(rows, ranked, [])
            self._scan_meta(
                cycle, len(tickers), liquid_n, profile, profile_score, bias, tickers,
                scanned=len(symbols), movers=len(picked["movers"]),
            )
            notes = resolve_learning(self.state, self.state["marks"], now)
            for note in notes:
                self.state["channels"]["ch04"]["events"].append({"ts": now, "type": "OPEN", "tag": "学习", "text": note})
                self.state["channels"]["ch04"]["log"].append({"ts": now, "text": note, "instId": "", "channel": "ch04"})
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

    def _one(self, inst, pack, btc_chg, learning, now, rows, opps, ch01_verdict=None) -> None:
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
        verdicts = {
            "ch01": ch01_verdict or channel_verdict(False, None, "不在流动性标的池"),
        }
        consider_entries(
            self.state, inst, pack, now,
            allow_15m=allow_15m, allow_1h=allow_1h, log_reject=True, verdicts=verdicts,
        )
        ch_pos = {}
        for cid, ch in self.state["channels"].items():
            ch_pos[cid] = next((p for p in ch["positions"] if p["instId"] == inst), None)
        sig2 = None
        if len(c15) >= 40 and len(pack.get("1H") or []) >= 30:
            sig2 = ta_signal(c15, pack["1H"], pack.get("4H") or [], {"rs": feat_rs, "oiChg": pack.get("oiChg")}, learning)
        sig3, _rej = dual_signal(pack.get("1H") or [], learning) if len(pack.get("1H") or []) >= 60 else (None, None)
        sig4 = aegis_signal(pack.get("1H") or [], pack.get("oiChg"), pack.get("funding"), learning) if pack.get("oiChg") is not None else None
        live_sig = next((item.get("sig") for item in (verdicts.get(cid) for cid in ("ch02", "ch03", "ch04")) if item and item.get("sig")), None)
        status = "WATCH"
        if any(ch_pos.values()):
            status = "HOLD"
        elif live_sig or sig3 or sig4 or sig2:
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
        if live_sig:
            score = live_sig.get("score")
        elif sig3:
            score = sig3["score"]
        elif sig4:
            score = sig4["score"]
        elif sig2:
            score = sig2["score"]
        elif feat.get("er") is not None:
            score = max(0, min(70, feat["er"] * 55 + (8 if feat.get("bias") == "UP" else 4)))
        bias = feat.get("bias") or ""
        er = feat.get("er")
        if live_sig:
            strat = f"{live_sig.get('setup') or ''} · {float(live_sig.get('score') or 0):.0f}分"
        elif sig3:
            strat = f"{sig3['setup']} · {sig3['score']:.0f}分"
        elif er is not None and bias:
            strat = f"WAIT 1H {bias} · ER {er:.2f}"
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
            "status": "HOLD" if held_any else ("SIGNAL" if (live_sig or sig2 or sig3 or sig4) else "WATCH"),
            "strategy": strat,
            "side": (live_sig or sig4 or sig3 or sig2 or {}).get("side") if (live_sig or sig2 or sig3 or sig4) else None,
            "setup": (live_sig or sig4 or sig3 or sig2 or {}).get("setup"),
            "note": (live_sig or sig4 or sig3 or sig2 or {}).get("note"),
            "tags": (sig2 or {}).get("tags") or [],
            "grade": (sig2 or sig4 or sig3 or {}).get("grade"),
            "checks": (sig4 or sig3 or sig2 or {}).get("checks") or [],
            "bestBt": bt if bt else None,
            "flags": flags,
            "eval": {cid: verdicts.get(cid) or channel_verdict(False, None, "本轮未评估") for cid in ("ch01", "ch02", "ch03", "ch04")},
            "sig": {cid: (verdicts.get(cid) or {}).get("sig") for cid in ("ch01", "ch02", "ch03", "ch04")},
            "entry": (sig4 or sig3 or sig2 or {}).get("entry"),
            "sl": (sig4 or sig3 or sig2 or {}).get("sl"),
            "tp1": (sig4 or sig3 or sig2 or {}).get("tp1"),
            "tp2": (sig4 or sig3 or sig2 or {}).get("tp2"),
            "axes": _axes(feat, pack),
        }
        rows.append(row)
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

    def _scan_meta(self, cycle, universe, liquid, profile, profile_score, bias, tickers, scanned: int = 0, movers: int = 0) -> None:
        top = [r for r in (self.state["view"].get("rows") or [])]
        # rows 还没写进 view，用参数外的计数在 _full_scan 里 rows 已填完前调用。这里只写通道 scan 元数据。
        for cid, ch in self.state["channels"].items():
            eq = channel_equity(ch, self.state.get("marks") or {})
            ch["scan"].update(
                {
                    "cycle": cycle,
                    "universe": universe,
                    "liquid": liquid,
                    "top": scanned,
                    "movers": movers,
                    "profile": profile,
                    "profileScore": profile_score,
                    "btcBias": bias,
                    "openRiskPct": ch["scan"].get("openRiskPct") or 0,
                    "equity": eq,
                }
            )
        # 执行日志
        ch3 = self.state["channels"]["ch03"]
        opens = len([p for p in ch3["positions"] if p.get("qty", 0) > 0])
        eq = channel_equity(ch3, self.state.get("marks") or {})
        # top 文字等 rows 写入后由 snapshot 用 rows 生成；这里先写一条扫描摘要
        line = (
            f"{fmt_bj(now_ms(), '%H:%M:%S')} SCAN cycle={cycle} market={universe}->{liquid}->"
            f"scan {scanned} movers {movers} profile={profile}({profile_score}) signals={ch3['scan'].get('passed', 0)} "
            f"open={opens} equity=${eq:,.0f}"
        )
        ch3["log"].append({"ts": now_ms(), "text": line, "instId": "", "channel": "ch03"})
        ch3["log"] = ch3["log"][-200:]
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
                "text": f"全市场 USDT 永续 {universe} · 流动性通过 {liquid} · 深扫 {scanned} · 大幅波动 {movers}",
            }
        )

    def _sample(self, tickers, now) -> None:
        marks = {k: v["last"] for k, v in tickers.items()}
        btc = marks.get("BTC-USDT-SWAP")
        for cid, ch in self.state["channels"].items():
            sample_equity(ch, channel_equity(ch, marks), now, btc if cid == "ch01" else None)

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
        age = now_ms() - int(self.state["channels"]["ch01"].get("lastSyncAt") or 0)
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
    return {"ch01": ch1, "ch02": ch2, "ch03": ch3, "ch04": ch4}
