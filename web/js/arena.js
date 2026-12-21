import * as LightweightChartsLib from "../vendor/lightweight-charts-5.0.9.standalone.production.js";
window.LightweightCharts = LightweightChartsLib;
/* 一号 · OKX 永续两级漏斗观战台前端。本地走 /api/arena；静态托管时读快照里的 challenge100.arena。 */
(() => {
  const $ = (id) => document.getElementById(id);
  const FNAMES = { trend1h: "1H 趋势", trend15: "15m EMA15/60", ewo: "EWO(5,35) 动量", rsi: "RSI(12)", flow: "近10m 主动成交差", obi: "盘口前20档失衡", atrvol: "ATR 波动方向" };
  let FORDER = ["trend1h", "trend15", "ewo", "rsi", "flow", "obi", "atrvol"];
  const ftotal = (d) => { const a = (d && d.arena) || {}; return a.factorOrder ? a.factorOrder.filter((k) => k !== "obi").length : 7; };
  const ui = { data: null, sel: null, tf: "1H", rot: true, hover: false, local: null, apiAt: 0, t50: "all", apiSnap: null, lastRot: Date.now(), chartKey: "", lines: [] };
  const ROT_MS = 18000;

  const fmt = (x, d) => (x === null || x === undefined || Number.isNaN(Number(x))) ? "—" : Number(x).toLocaleString("en-US", { minimumFractionDigits: d ?? 2, maximumFractionDigits: d ?? 2 });
  const px = (x) => { if (x === null || x === undefined) return "—"; const v = Number(x); const d = v >= 1000 ? 2 : v >= 10 ? 3 : v >= 1 ? 4 : v >= 0.01 ? 5 : 8; return v.toFixed(d); };
  const sgn = (x, d = 2) => (x === null || x === undefined) ? "—" : (Number(x) > 0 ? "+" : "") + fmt(x, d);
  const cls = (x) => Number(x) > 0 ? "up" : Number(x) < 0 ? "dn" : "";
  const bj = (ms, withDate = false) => { const d = new Date(Number(ms) + 8 * 3600e3); const p = (n) => String(n).padStart(2, "0"); const t = p(d.getUTCHours()) + ":" + p(d.getUTCMinutes()) + ":" + p(d.getUTCSeconds()); return withDate ? p(d.getUTCMonth() + 1) + "-" + p(d.getUTCDate()) + " " + t : t; };
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const dur = (sec) => { sec = Math.max(0, Number(sec) || 0); const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60); return h >= 24 ? Math.floor(h / 24) + "天" + (h % 24) + "时" : h ? h + "时" + m + "分" : m + "分"; };

  async function detectLocal() {
    if (ui.local !== null) return ui.local;
    try { const r = await fetch("api/health", { cache: "no-store" }); ui.local = r.ok; } catch { ui.local = false; }
    return ui.local;
  }
  async function loadData() {
    if (await detectLocal()) {
      const r = await fetch("api/arena", { cache: "no-store" });
      if (!r.ok) throw new Error("arena " + r.status);
      return r.json();
    }
    const cfg = window.OKX_BOARD || {};
    const url = (cfg.snapshotURL || "data/snapshot.json") + "?t=" + Date.now();
    let snap = null;
    try { const r = await fetch(url, { cache: "no-store" }); if (r.ok) snap = await r.json(); } catch (e) { snap = null; }
    const age = (s) => { const c = s && s.challenge100; const ms = c && ((c.arena && c.arena.heartbeatMs) || c.updatedAtMs); return ms ? Date.now() - ms : Infinity; };
    // raw.githubusercontent 有时会缓存几分钟；快照超过 45 秒没更新就改用 GitHub contents 接口（不走 CDN 缓存），最多每 20 秒一次
    if (age(snap) > 45000 && Date.now() - ui.apiAt > 20000) {
      ui.apiAt = Date.now();
      const m = String(cfg.snapshotURL || "").match(/raw\.githubusercontent\.com\/([^/]+)\/([^/]+)\/([^/]+)\/(.+)$/);
      if (m) {
        try {
          const r2 = await fetch("https://api.github.com/repos/" + m[1] + "/" + m[2] + "/contents/" + m[4] + "?ref=" + encodeURIComponent(m[3]) + "&t=" + Date.now(), { cache: "no-store", headers: { Accept: "application/vnd.github.raw" } });
          if (r2.ok) { const s2 = await r2.json(); if (age(s2) < age(snap)) { snap = s2; ui.apiSnap = s2; } }
        } catch (e) { /* 保留 raw 结果 */ }
      }
    } else if (ui.apiSnap && age(ui.apiSnap) < age(snap)) {
      snap = ui.apiSnap;
    }
    if (!snap) throw new Error("snapshot");
    return snap.challenge100 || {};
  }
  async function loadBars(inst, tf) {
    const bar = ["5m", "15m", "1H"].includes(tf) ? tf : "1H";
    if (await detectLocal()) {
      const r = await fetch("api/klines?instId=" + encodeURIComponent(inst) + "&bar=" + bar, { cache: "no-store" });
      const j = await r.json();
      return (j.bars || []).map((b) => ({ ts: b.ts, o: b.o, h: b.h, l: b.l, c: b.c }));
    }
    const r = await fetch("https://www.okx.com/api/v5/market/candles?instId=" + encodeURIComponent(inst) + "&bar=" + bar + "&limit=300");
    const j = await r.json();
    return (j.data || []).map((b) => ({ ts: +b[0], o: +b[1], h: +b[2], l: +b[3], c: +b[4] })).sort((a, b) => a.ts - b.ts);
  }

  let chart, candles, ema15s, ema60s;
  function initChart() {
    const L = window.LightweightCharts;
    chart = L.createChart($("chart"), {
      layout: { background: { color: "transparent" }, textColor: "#9fb0d8", fontSize: 11 },
      grid: { vertLines: { color: "rgba(255,255,255,.04)" }, horzLines: { color: "rgba(255,255,255,.04)" } },
      rightPriceScale: { borderColor: "rgba(255,255,255,.08)" },
      timeScale: { borderColor: "rgba(255,255,255,.08)", timeVisible: true, secondsVisible: false },
      localization: { timeFormatter: (t) => bj(t * 1000, true) },
      autoSize: true,
    });
    candles = chart.addSeries(L.CandlestickSeries, { upColor: "#2ee59d", downColor: "#ff5c7a", borderVisible: false, wickUpColor: "#2ee59d", wickDownColor: "#ff5c7a" });
    ema15s = chart.addSeries(L.LineSeries, { color: "#ffb347", lineWidth: 2, priceLineVisible: false, lastValueVisible: false });
    ema60s = chart.addSeries(L.LineSeries, { color: "#6ea8ff", lineWidth: 2, priceLineVisible: false, lastValueVisible: false });
  }
  function emaArr(vals, n) { const k = 2 / (n + 1); let e = vals[0]; return vals.map((v, i) => { e = i ? v * k + e * (1 - k) : v; return e; }); }
  const tsec = (ts) => Math.floor(ts / 1000) + 8 * 3600;

  async function drawChart(force) {
    const d = ui.data; if (!d || !ui.sel) return;
    const key = ui.sel + "|" + ui.tf;
    let bars;
    try { bars = await loadBars(ui.sel, ui.tf); } catch { return; }
    if (!bars.length || key !== ui.sel + "|" + ui.tf) return;
    const refit = force || key !== ui.chartKey;
    ui.chartKey = key;
    const cs = bars.map((b) => b.c);
    const e15 = emaArr(cs, 15), e60 = emaArr(cs, 60);
    candles.setData(bars.map((b) => ({ time: tsec(b.ts), open: b.o, high: b.h, low: b.l, close: b.c })));
    ema15s.setData(bars.map((b, i) => ({ time: tsec(b.ts), value: e15[i] })));
    ema60s.setData(bars.map((b, i) => ({ time: tsec(b.ts), value: e60[i] })));
    ui.lines.forEach((l) => candles.removePriceLine(l)); ui.lines = [];
    const add = (price, color, title, style) => { if (price) ui.lines.push(candles.createPriceLine({ price: Number(price), color, lineWidth: 1, lineStyle: style ?? 2, axisLabelVisible: true, title })); };
    const pos = (d.openPositions || []).find((p) => p.instId === ui.sel);
    const ev = ((d.arena || {}).evals || {})[ui.sel];
    const labels = [];
    if (pos) {
      add(pos.entry, "#ffffff", "入场", 0); labels.push("入场 " + px(pos.entry));
      const k = pos.slKind === "trail" ? "移动止损" : pos.slKind === "be" ? "保本止损" : "止损";
      add(pos.sl, "#ff5c7a", k, 0); labels.push(k + " " + px(pos.sl));
      if (pos.initSl && Math.abs(pos.initSl - pos.sl) / pos.entry > 1e-6) add(pos.initSl, "rgba(255,92,122,.45)", "初始止损");
      const sd = pos.side === "long" ? 1 : -1;
      const rr = pos.r || Math.abs(pos.entry - (pos.initSl || pos.sl));
      const tgt = pos.target || (pos.entry + sd * 2.5 * rr);
      add(tgt, "#2ee59d", "目标参考 2.5R"); labels.push("目标参考 " + px(tgt));
    } else if (ev && ev.signal) {
      add(ev.price, "#ffc857", ev.signal > 0 ? "信号·拟开多" : "信号·拟开空", 0);
      labels.push("信号触发，等待成交");
    }
    $("c-levels").textContent = labels.join(" · ");
    $("c-px").textContent = px((pos && pos.mark) || (ev && ev.price) || bars[bars.length - 1].c);
    if (refit) chart.timeScale().fitContent();
  }

  function focusList(d) {
    const a = d.arena || {};
    const held = (d.openPositions || []).map((p) => p.instId);
    const f = (a.focus || []).slice();
    held.forEach((h) => { if (!f.includes(h)) f.unshift(h); });
    return f;
  }
  function renderTop(d) {
    const eq = Number(d.equity), e0 = Number(d.equity0 || 100);
    $("k-eq").textContent = fmt(eq, 2);
    const ret = (eq / e0 - 1) * 100;
    $("k-ret").textContent = sgn(ret) + "%"; $("k-ret").className = "v mono " + cls(ret);
    $("k-init").textContent = "初始资金 " + fmt(e0) + " U · 目标 " + fmt(d.target || 10000, 0) + " U";
    $("k-win").textContent = d.winRatePct === null || d.winRatePct === undefined ? "—" : fmt(d.winRatePct, 1) + "%";
    $("k-win-s").textContent = (d.trades || 0) + " 笔 · 胜 " + (d.wins || 0) + " / 负 " + (d.losses || 0);
    $("k-dd").textContent = fmt(d.maxDrawdownPct, 2) + "%";
    $("k-peak").textContent = "峰值 " + fmt(d.peakEquity) + " U";
    $("k-pnl").innerHTML = '<span class="' + cls(d.realizedNet) + '">' + sgn(d.realizedNet) + '</span> / <span class="' + cls(d.floatPnl) + '">' + sgn(d.floatPnl) + "</span>";
    $("k-fee").textContent = "累计手续费 " + fmt(d.feesPaid, 3) + " U · 资金费 " + fmt(d.fundingPaid, 3) + " U";
    const pos = d.openPositions || [];
    const Ln = pos.filter((p) => p.side === "long").length, S = pos.length - Ln;
    $("k-pos").textContent = pos.length + " 仓";
    $("k-pos-s").textContent = "多 " + Ln + " / 空 " + S + " · 同向上限 2";
    $("engine-note").textContent = d.engineNote || "—";
    const hb = (d.arena || {}).heartbeatMs || d.updatedAtMs;
    const age = hb ? (Date.now() - hb) / 1000 : 1e9;
    $("hb").className = "hb " + (age < 90 ? "on" : "off");
    $("hb-txt").textContent = age < 90 ? "引擎在线 · 实时" : "引擎心跳 " + Math.round(age) + " 秒前";
  }
  function renderFocus(d) {
    const a = d.arena || {};
    const list = focusList(d);
    const t50ids = ((((d.arena || {}).top50) || {}).list) || [];
    if (!ui.sel || (!list.includes(ui.sel) && !t50ids.includes(ui.sel))) ui.sel = list[0] || "BTC-USDT-SWAP";
    const held = new Set((d.openPositions || []).map((p) => p.instId));
    const evals = a.evals || {};
    $("focus-chips").innerHTML = list.map((inst) => {
      const e = evals[inst] || {};
      const sc = e.score;
      return '<div class="fchip ' + (inst === ui.sel ? "sel" : "") + '" data-inst="' + inst + '">' +
        '<div class="n">' + esc(inst.split("-")[0]) + (held.has(inst) ? '<span class="lock">持仓锁定</span>' : "") + ((d.arena || {}).assetClass && ({ stock: "美股", commodity: "商品" }[d.arena.assetClass[inst]]) ? '<span class="lock cls">' + ({ stock: "美股", commodity: "商品" }[d.arena.assetClass[inst]]) + "</span>" : "") + '<span class="sub">' + esc(e.bias || "") + "</span></div>" +
        '<div class="sc mono ' + cls(sc) + '">' + (sc === undefined ? "—" : sgn(sc, 1)) + "</div>" +
        '<div class="sub">共振 ' + (e.resonance ?? "—") + "/7</div></div>";
    }).join("");
    const s1 = a.stage1 || {};
    $("stage1-note").textContent = s1.at ? "上次海选 " + s1.at.slice(5, 16) + " · 扫描 " + s1.scanned + " 个主流永续 · 流动性达标 " + s1.liquid + " 个" : "等待首次海选";
    document.querySelectorAll(".fchip").forEach((el) => el.onclick = () => { ui.sel = el.dataset.inst; ui.lastRot = Date.now(); renderAll(true); });
  }
  function renderRadar(d) {
    const a = d.arena || {};
    if (a.factorOrder) FORDER = a.factorOrder;
    const e = (a.evals || {})[ui.sel];
    const sym = (ui.sel || "").split("-")[0];
    $("r-sym").textContent = sym; $("c-sym").textContent = sym + " 永续";
    const bias = e ? e.bias : "观望";
    $("c-bias").textContent = bias || "观望";
    $("c-bias").className = "bias " + (bias === "多头" ? "long" : bias === "空头" ? "short" : "");
    if (!e) { $("r-score").textContent = "—"; $("r-factors").innerHTML = '<div class="sub">等待精审数据</div>'; $("r-decision").textContent = "—"; return; }
    $("r-score").textContent = sgn(e.score, 1); $("r-score").className = "mono score " + cls(e.score);
    $("r-reso").textContent = "共振 " + e.resonance + "/" + ftotal(d) + " · 方向 " + (e.dir > 0 ? "偏多" : "偏空");
    $("r-needle").style.left = "calc(" + (Number(e.score) + 100) / 2 + "% - 2px)";
    const w = a.weights || {};
    const st = a.learnStats || {};
    $("r-factors").innerHTML = FORDER.map((k) => {
      const v = Number((e.factors || {})[k] || 0);
      const wid = Math.abs(v) * 50;
      const left = v >= 0 ? 50 : 50 - wid;
      let extra = "";
      if (k === "rsi") extra = "RSI " + e.rsi12;
      if (k === "flow") extra = sgn(e.flow, 2);
      if (k === "obi") extra = sgn(e.obi, 2);
      if (k === "ewo") extra = sgn(e.ewo, 3);
      if (k === "atrvol") extra = "ATR " + e.atr15Pct + "%";
      if (k === "trend") extra = "ADX " + e.adx + " · EMA20 " + px(e.ema20) + " / EMA50 " + px(e.ema50);
      if (k === "break") extra = "前20根高 " + px(e.hh20) + " / 低 " + px(e.ll20) + " · 1H收盘 " + px(e.close1h);
      if (k === "ema") extra = "EMA7 " + px(e.ema7) + " / EMA25 " + px(e.ema25);
      if (k === "ewo" && e.ewoPrev !== undefined) extra = sgn(e.ewo, 3) + "（前一根 " + sgn(e.ewoPrev, 3) + "）";
      if (k === "rsi" && e.rsi6 !== undefined) extra = "RSI6 " + e.rsi6 + " / RSI14 " + e.rsi14;
      if (k === "cvd") extra = "CVD " + sgn(e.cvd, 3) + (e.cvdSrc === "real" ? " · OKX 真实主动成交" : " · K线代理");
      if (k === "obi" && e.rsi6 !== undefined) extra = sgn(e.obi, 2) + " · 仅展示，不参与开仓";
      const s = st[k] || {};
      const hit = s.n ? " · 命中 " + Math.round(s.hit / s.n * 100) + "%" : "";
      return '<div class="fac"><span>' + (FNAMES[k] || ((d.arena || {}).factorNames || {})[k] || k) + '</span><div class="fb"><i></i><b style="left:' + left + "%;width:" + wid + "%;background:" + (v >= 0 ? "#2ee59d" : "#ff5c7a") + '"></b></div><span class="mono ' + cls(v) + '">' + sgn(v, 2) + '</span><span class="w mono" title="自动学习权重' + hit + '">×' + fmt(w[k] ?? 1, 2) + '</span></div><div class="sub" style="margin:-4px 0 0 128px">' + esc(extra) + hit + "</div>";
    }).join("");
    $("r-decision").textContent = e.decision || "—";
  }

  function renderTop50(d) {
    const a = d.arena || {};
    const t = a.top50 || {};
    const rows = t.rows || [];
    const wall = $("top50-wall"); if (!wall) return;
    if (!rows.length) { wall.innerHTML = '<div class="sub">Top 50 数据准备中…</div>'; return; }
    const cnt = { crypto: 0, stock: 0, commodity: 0 };
    rows.forEach((r) => { cnt[r.cls] = (cnt[r.cls] || 0) + 1; });
    $("top50-count").textContent = "共 " + rows.length + " 个（加密 " + cnt.crypto + " · 美股/ETF " + cnt.stock + " · 商品 " + cnt.commodity + "）";
    const focus = new Set(focusList(d));
    const held = new Set((d.openPositions || []).map((p) => p.instId));
    const evals = a.evals || {};
    const show = rows.filter((r) => ui.t50 === "all" || r.cls === ui.t50);
    const vol = (v) => v >= 1e8 ? (v / 1e8).toFixed(1) + "亿" : (v / 1e6).toFixed(1) + "M";
    wall.innerHTML = show.map((r) => {
      const e = evals[r.instId] || {};
      const sc = e.score !== undefined ? e.score : r.score;
      const inF = focus.has(r.instId);
      const tip = r.symbol + " · " + r.clsCn + " · 现价 " + px(r.last) + " · 24h " + sgn(r.chg24Pct) + "% · 成交额 " + vol(r.quoteVol || 0) + " U · 点差 " + (r.spreadPct ?? "—") + "%" + (sc !== undefined && sc !== null ? " · 击球线 " + sgn(sc, 1) + " · 共振 " + (e.resonance ?? r.resonance ?? "—") + "/6 · " + (e.bias || r.bias || "") : "") + (r.stage1Score !== undefined && r.stage1Score !== null ? " · 海选分 " + r.stage1Score : "");
      return '<div class="t50 ' + (inF ? "focus" : "") + '" data-inst="' + r.instId + '" title="' + esc(tip) + '">' +
        '<div class="r1">' + (inF ? '<i class="dot"></i>' : "") + '<span class="nm">' + esc(r.symbol) + '</span>' +
        (r.cls !== "crypto" ? '<span class="tag ' + r.cls + '">' + esc(r.clsCn) + "</span>" : "") +
        (held.has(r.instId) ? '<b class="held-mark">持</b>' : "") +
        '<span class="sc mono ' + cls(sc) + '">' + (sc === undefined || sc === null ? "" : sgn(sc, 0)) + "</span></div>" +
        '<div class="r2 mono"><span>' + px(r.last) + '</span><span class="' + cls(r.chg24Pct) + '">' + sgn(r.chg24Pct, 1) + "%</span></div>" +
        '<div class="r2 mono"><span>' + vol(r.quoteVol || 0) + "</span><span>" + (r.stage1Score ?? "") + "</span></div></div>";
    }).join("");
    wall.querySelectorAll(".t50").forEach((el) => el.onclick = () => { ui.sel = el.dataset.inst; ui.lastRot = Date.now(); renderAll(true); });
  }
  function renderThink(d) {
    const rows = ((d.arena || {}).thinking || []);
    const kmap = { "海选": "s1", "精审": "", "跳过": "skip", "开仓": "open", "平仓": "close", "守护": "", "系统": "s1" };
    $("think").innerHTML = rows.length ? rows.map((r) => '<div class="ev ' + (kmap[r.kind] ?? "") + '"><span class="t mono">' + esc(r.t) + '</span><span class="kd">' + esc(r.kind) + "</span><span>" + esc(r.msg) + "</span></div>").join("") : '<div class="sub">暂无记录</div>';
  }
  function renderTables(d) {
    const pos = d.openPositions || [];
    $("pos-tbl").querySelector("tbody").innerHTML = pos.length ? pos.map((p) => {
      const k = p.slKind === "trail" ? "移动止损" : p.slKind === "be" ? "保本止损" : "硬止损";
      return "<tr><td>" + esc(p.symbol) + '</td><td><span class="tag ' + p.side + '">' + (p.side === "long" ? "多" : "空") + " " + (p.leverage || "") + 'x</span></td><td class="mono">' + px(p.entry) + '</td><td class="mono">' + px(p.mark) + '</td><td class="mono">' + px(p.sl) + "</td><td>" + k + '</td><td class="mono ' + cls(p.unrealizedNet) + '">' + sgn(p.unrealizedNet, 3) + "</td><td>" + dur(p.holdSec) + "</td></tr>";
    }).join("") : '<tr><td colspan="8" class="sub">当前空仓</td></tr>';
    const cl = d.closedTrades || [];
    $("closed-tbl").querySelector("tbody").innerHTML = cl.length ? cl.map((c) => {
      const roe = c.roePct;
      return "<tr><td>" + esc(c.symbol) + '</td><td><span class="tag ' + c.side + '">' + (c.side === "long" ? "多" : "空") + '</span></td><td class="mono">' + px(c.entry) + '</td><td class="mono">' + px(c.exit) + '</td><td class="mono ' + cls(c.pnlNet) + '">' + sgn(c.pnlNet, 3) + '</td><td class="mono ' + cls(roe) + '">' + (roe === undefined || roe === null ? "—" : sgn(roe, 1) + "%") + '</td><td class="mono">' + fmt(c.fees, 3) + "</td><td>" + esc(c.why) + '</td><td class="mono">' + esc((c.closedAt || "").slice(5, 16)) + "</td></tr>";
    }).join("") : '<tr><td colspan="9" class="sub">暂无平仓</td></tr>';
    const rules = d.rules || {};
    $("rules").innerHTML = Object.entries(rules).map(([k, v]) => '<div class="rule"><b>' + esc(k) + "</b>" + esc(v) + "</div>").join("");
  }
  function renderAll(forceChart) {
    const d = ui.data; if (!d) return;
    renderTop(d); renderFocus(d); renderTop50(d); renderRadar(d); renderThink(d); renderTables(d);
    drawChart(forceChart);
  }
  async function tick() {
    try { ui.data = await loadData(); renderAll(false); }
    catch (e) { $("hb").className = "hb off"; $("hb-txt").textContent = "数据读取失败"; }
  }
  function rotate() {
    if (!ui.rot || ui.hover || !ui.data) return;
    if (Date.now() - ui.lastRot < ROT_MS) return;
    const list = focusList(ui.data);
    if (list.length < 2) return;
    const i = list.indexOf(ui.sel);
    ui.sel = list[(i + 1) % list.length];
    ui.lastRot = Date.now();
    renderAll(true);
  }
  function clock() { $("clock").textContent = bj(Date.now()) + " 北京"; }

  window.addEventListener("DOMContentLoaded", () => {
    initChart();
    document.querySelectorAll(".tf .btn").forEach((b) => b.onclick = () => { ui.tf = b.dataset.tf; document.querySelectorAll(".tf .btn").forEach((x) => x.classList.toggle("on", x === b)); drawChart(true); });
    $("rot-toggle").onclick = () => { ui.rot = !ui.rot; $("rot-toggle").textContent = "自动切镜：" + (ui.rot ? "开" : "关"); $("rot-toggle").classList.toggle("on", ui.rot); ui.lastRot = Date.now(); };
    [document.querySelector(".focus"), $("chart")].forEach((el) => {
      el.addEventListener("mouseenter", () => { ui.hover = true; });
      el.addEventListener("mouseleave", () => { ui.hover = false; ui.lastRot = Date.now(); });
    });
    document.querySelectorAll("#top50-filter .btn").forEach((b) => b.onclick = () => { ui.t50 = b.dataset.cls; document.querySelectorAll("#top50-filter .btn").forEach((x) => x.classList.toggle("on", x === b)); if (ui.data) renderTop50(ui.data); });
    clock(); setInterval(clock, 1000);
    tick(); setInterval(tick, 3000);
    setInterval(rotate, 1000);
    setInterval(() => drawChart(false), 15000);
  });
})();
