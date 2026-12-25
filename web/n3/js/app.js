(() => {
  const cfg = window.N3 || {};
  const OKX = "https://www.okx.com";
  const TF = ["1m", "5m", "15m", "1H", "4H"];
  const TFL = { "1m": "1分", "5m": "5分", "15m": "15分", "1H": "1小时", "4H": "4小时" };
  let SYM = ["BTC", "ETH", "SOL", "BNB", "XRP", "DOGE", "LINK", "AVAX", "ADA", "LTC"];
  let snap = null, prices = {}, chg = {}, prevPx = {};
  let activeSym = "BTC", activeTf = "15m";
  let chart, series, markersApi = null, lines = [], lastCandleKey = "", candleGen = 0;
  let ws = null, wsOk = false, wsBackoff = 1000, wsSubs = new Set(), lastWsMsg = 0, pingTimer = null;
  let lastEq = null, eqHist = [];
  const $ = (id) => document.getElementById(id);
  const num = (x) => Number(x);
  const fmt = (n, d = 2) => (Number.isFinite(num(n)) ? num(n).toFixed(d) : "—");
  const sg = (n, d = 2) => (Number.isFinite(num(n)) ? (num(n) >= 0 ? "+" : "") + num(n).toFixed(d) : "—");
  const cls = (n) => (num(n) > 0 ? "up" : num(n) < 0 ? "dn" : "");
  const px = (n) => { n = num(n); if (!Number.isFinite(n)) return "—"; const a = Math.abs(n);
    return a >= 1000 ? n.toFixed(1) : a >= 100 ? n.toFixed(2) : a >= 1 ? n.toFixed(4) : a >= 0.01 ? n.toFixed(6) : n.toFixed(7); };
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const bjFromSec = (t) => new Date((typeof t === "number" ? t : 0) * 1000).toLocaleString("zh-CN", { hour12: false, timeZone: "Asia/Shanghai", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" }).replace(/\//g, "-");
  const bust = (u) => u + (u.includes("?") ? "&" : "?") + "t=" + Date.now();
  async function getJSON(u, opt) { const r = await fetch(u, { cache: "no-store", ...(opt || {}) }); if (!r.ok) throw new Error(r.status); return r.json(); }

  // 与三号引擎 paper._upl 完全一致：方向 × (标记价 − 开仓价) / 开仓价 × 名义
  function markOf(p) { const m = prices[p.symbol]; return Number.isFinite(m) ? m : num(p.mark || p.entry); }
  function uplOf(p) { const m = markOf(p); const sd = p.side === "long" ? 1 : -1; return sd * (m - p.entry) / p.entry * p.notional; }
  function roiOf(p) { const mg = num(p.margin); return mg > 0 ? uplOf(p) / mg * 100 : NaN; }

  function flash(el, up) { if (!el) return; el.classList.remove("flash-up", "flash-dn"); void el.offsetWidth; el.classList.add(up ? "flash-up" : "flash-dn"); }

  // ---------- 账本快照 ----------
  let ghGate = 0;
  async function loadSnap() {
    const tries = [];
    if (cfg.rawURL) tries.push(() => getJSON(bust(cfg.rawURL)));
    if (cfg.contentsURL) tries.push(async () => {
      if (Date.now() < ghGate) throw new Error("gate");
      const r = await fetch(bust(cfg.contentsURL), { cache: "no-store", headers: { Accept: "application/vnd.github.raw" } });
      if (!r.ok) { ghGate = Date.now() + 600000; throw new Error(r.status); }
      return r.json();
    });
    for (const f of tries) { try { const j = await f(); if (j && j.global) return j; } catch (_) {} }
    return null;
  }

  function universe() {
    const set = [];
    const add = (s) => { if (s && !set.includes(s)) set.push(s); };
    SYM.forEach(add);
    ((snap && snap.managedOnly) || []).forEach(add);
    ((snap && snap.open) || []).forEach((p) => add(p.symbol));
    return set;
  }

  // ---------- OKX WebSocket ----------
  function setLive(state, text) {
    const box = $("liveBox");
    box.classList.remove("warn", "bad");
    if (state !== "ok") box.classList.add(state);
    $("liveLabel").textContent = text;
  }
  function wantedInsts() { return universe().map((s) => s + "-USDT-SWAP"); }
  function syncSubs() {
    if (!ws || ws.readyState !== 1) return;
    const want = new Set(wantedInsts());
    const add = [...want].filter((x) => !wsSubs.has(x));
    const del = [...wsSubs].filter((x) => !want.has(x));
    if (add.length) ws.send(JSON.stringify({ op: "subscribe", args: add.map((instId) => ({ channel: "tickers", instId })) }));
    if (del.length) ws.send(JSON.stringify({ op: "unsubscribe", args: del.map((instId) => ({ channel: "tickers", instId })) }));
    add.forEach((x) => wsSubs.add(x)); del.forEach((x) => wsSubs.delete(x));
  }
  function connectWS() {
    try { ws = new WebSocket(cfg.wsURL || "wss://ws.okx.com:8443/ws/v5/public"); } catch (_) { scheduleReconnect(); return; }
    ws.onopen = () => {
      wsOk = true; wsBackoff = 1000; wsSubs = new Set(); lastWsMsg = Date.now();
      syncSubs();
      setLive("ok", "LIVE · 实时行情直连");
      clearInterval(pingTimer);
      pingTimer = setInterval(() => { if (ws && ws.readyState === 1) { try { ws.send("ping"); } catch (_) {} if (Date.now() - lastWsMsg > 45000) { try { ws.close(); } catch (_) {} } } }, 20000);
    };
    ws.onmessage = (ev) => {
      lastWsMsg = Date.now();
      if (ev.data === "pong") return;
      let m; try { m = JSON.parse(ev.data); } catch (_) { return; }
      if (!m || !m.arg || m.arg.channel !== "tickers" || !Array.isArray(m.data)) return;
      let touched = false;
      for (const x of m.data) {
        if (!x.instId || !x.instId.endsWith("-USDT-SWAP")) continue;
        const s = x.instId.slice(0, -10);
        const last = num(x.last); if (!Number.isFinite(last)) continue;
        const o = num(x.sodUtc8 || x.open24h || last);
        prevPx[s] = prices[s];
        prices[s] = last; chg[s] = o ? last / o - 1 : 0;
        touched = true;
      }
      if (touched) renderLive();
    };
    ws.onclose = () => { wsOk = false; scheduleReconnect(); };
    ws.onerror = () => { try { ws.close(); } catch (_) {} };
  }
  function scheduleReconnect() {
    setLive("warn", "行情重连中 · 快照兜底");
    const d = wsBackoff; wsBackoff = Math.min(wsBackoff * 2, 30000);
    setTimeout(connectWS, d);
  }

  // WS 断开时用 OKX REST 行情兜底
  async function pollPricesFallback() {
    if (wsOk && Date.now() - lastWsMsg < 30000) return;
    try {
      const j = await getJSON(OKX + "/api/v5/market/tickers?instType=SWAP");
      const want = new Set(universe());
      for (const x of j.data || []) {
        if (!x.instId.endsWith("-USDT-SWAP")) continue;
        const s = x.instId.slice(0, -10); if (!want.has(s)) continue;
        const last = num(x.last), o = num(x.sodUtc8 || x.open24h || last);
        prevPx[s] = prices[s]; prices[s] = last; chg[s] = o ? last / o - 1 : 0;
      }
      if (!wsOk) setLive("warn", "REST 轮询兜底 · WS 重连中");
      renderLive();
    } catch (_) { if (!wsOk) setLive("bad", "行情连接失败"); }
  }

  // ---------- 图表 ----------
  function ensureChart() {
    if (chart) return;
    const el = $("tv");
    chart = LightweightCharts.createChart(el, {
      layout: { background: { type: "solid", color: "rgba(0,0,0,0)" }, textColor: "#8fb3d6", fontSize: 12 },
      grid: { vertLines: { color: "rgba(62,224,255,.06)" }, horzLines: { color: "rgba(62,224,255,.06)" } },
      rightPriceScale: { borderColor: "rgba(62,224,255,.2)" },
      timeScale: { borderColor: "rgba(62,224,255,.2)", timeVisible: true, secondsVisible: false, tickMarkFormatter: (t, type) => { const s = bjFromSec(t); return type >= 3 ? s.slice(-5) : s.slice(0, 5); } },
      localization: { timeFormatter: (t) => bjFromSec(t) }, crosshair: { mode: 0 },
    });
    series = chart.addSeries(LightweightCharts.CandlestickSeries, { upColor: "#2dffb2", downColor: "#ff5d7a", borderUpColor: "#2dffb2", borderDownColor: "#ff5d7a", wickUpColor: "#2dffb2", wickDownColor: "#ff5d7a" });
    if (LightweightCharts.createSeriesMarkers) markersApi = LightweightCharts.createSeriesMarkers(series, []);
    new ResizeObserver(() => chart.applyOptions({ width: el.clientWidth, height: el.clientHeight })).observe(el);
  }
  const toBar = (c) => ({ time: Math.floor(num(c[0]) / 1000), open: num(c[1]), high: num(c[2]), low: num(c[3]), close: num(c[4]) });
  function resetChartView() {
    try { series.priceScale().applyOptions({ autoScale: true }); } catch (_) {}
    try { chart.priceScale("right").applyOptions({ autoScale: true }); } catch (_) {}
    try { chart.timeScale().fitContent(); } catch (_) {}
  }
  async function loadCandles(full) {
    ensureChart();
    const gen = ++candleGen;
    const sym = activeSym, tf = activeTf;
    const key = sym + tf;
    const j = await getJSON(OKX + "/api/v5/market/candles?instId=" + sym + "-USDT-SWAP&bar=" + tf + "&limit=" + (full || key !== lastCandleKey ? 300 : 3));
    if (gen !== candleGen || sym !== activeSym || tf !== activeTf) return;
    const rows = (j.data || []).map(toBar).reverse();
    const switched = full || key !== lastCandleKey;
    if (switched) {
      lines.forEach((x) => { try { series.removePriceLine(x); } catch (_) {} }); lines = [];
      series.setData(rows); lastCandleKey = key; resetChartView();
    } else rows.forEach((b) => { try { series.update(b); } catch (_) {} });
    const l = rows[rows.length - 1];
    if (l) $("legend").textContent = sym + "-USDT-SWAP · " + TFL[tf] + " · 开 " + px(l.open) + " 高 " + px(l.high) + " 低 " + px(l.low) + " 收 " + px(l.close) + " · 现价 " + px(prices[sym]) + " · OKX 实时";
  }
  function overlay() {
    if (!series || !snap) return;
    lines.forEach((x) => { try { series.removePriceLine(x); } catch (_) {} }); lines = [];
    const add = (p, color, title, style = 2) => { if (Number.isFinite(num(p)) && num(p) > 0) lines.push(series.createPriceLine({ price: num(p), color, lineWidth: 2, lineStyle: style, axisLabelVisible: true, title })); };
    const tr = (snap.trends || {})[activeSym] || {};
    const pill = $("trendPill");
    const dir = tr.trend > 0 ? "▲ 4H 多头" : tr.trend < 0 ? "▼ 4H 空头" : "◆ 4H 中性";
    pill.textContent = activeSym + " · " + dir + " · " + (tr.regimeCn || tr.label || "—") + (tr.playbookCn ? " · " + tr.playbookCn : "");
    pill.className = "trendpill " + (tr.trend > 0 ? "up" : tr.trend < 0 ? "dn" : "");
    const pos = (snap.open || []).find((p) => p.symbol === activeSym);
    if (pos) {
      add(pos.entry, "#3ee0ff", "开仓 " + (pos.side === "long" ? "多" : "空"), 0);
      add(pos.sl, "#ff5d7a", pos.partialDone ? "追踪止损" : "止损");
      if (!pos.partialDone) add(pos.tp1 || pos.tp, "#2dffb2", "分批止盈");
      else add(pos.tp1 || pos.tp, "#2dffb2", "已分批", 3);
    } else if (tr.rangeHi || tr.rangeLo) {
      if (tr.trend >= 0) add(tr.rangeHi, "#ffc857", "多头突破触发");
      if (tr.trend <= 0) add(tr.rangeLo, "#ffc857", "空头跌破触发");
    }
    const mk = [];
    const all = (snap.closed || []).concat(snap.open || []);
    for (const t of all.filter((x) => x.symbol === activeSym)) {
      const L = t.side === "long";
      if (t.openedAtMs) mk.push({ time: Math.floor(t.openedAtMs / 1000), position: L ? "belowBar" : "aboveBar", color: L ? "#2dffb2" : "#ff5d7a", shape: L ? "arrowUp" : "arrowDown", text: (L ? "开多 " : "开空 ") + px(t.entry) });
      if (t.closedAtMs) mk.push({ time: Math.floor(t.closedAtMs / 1000), position: L ? "aboveBar" : "belowBar", color: num(t.net) >= 0 ? "#3ee0ff" : "#ffc857", shape: "circle", text: "平 " + px(t.exit) + " " + sg(t.net) });
    }
    const sec = { "1m": 60, "5m": 300, "15m": 900, "1H": 3600, "4H": 14400 }[activeTf];
    mk.forEach((m) => (m.time = Math.floor(m.time / sec) * sec));
    mk.sort((a, b) => a.time - b.time);
    if (markersApi) markersApi.setMarkers(mk); else if (series.setMarkers) series.setMarkers(mk);
  }

  // ---------- 渲染 ----------
  function buildTabs() {
    const syms = universe();
    $("symtabs").innerHTML = syms.map((s) => '<button data-s="' + esc(s) + '" class="' + (s === activeSym ? "on" : "") + '">' + esc(s) + "</button>").join("");
    $("tftabs").innerHTML = TF.map((t) => '<button data-t="' + t + '" class="' + (t === activeTf ? "on" : "") + '">' + TFL[t] + "</button>").join("");
  }
  function pick(s) { if (!s || s === activeSym) return; activeSym = s; buildTabs(); renderTicks(); loadCandles(true).then(overlay).catch(() => {}); }
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-s]"); if (b) return pick(b.dataset.s);
    const t = e.target.closest("[data-t]"); if (t) { activeTf = t.dataset.t; buildTabs(); loadCandles(true).then(overlay).catch(() => {}); }
  });

  function renderHero() {
    if (!snap) return;
    const g = snap.global || {};
    const fl = (snap.open || []).reduce((a, p) => a + uplOf(p), 0);
    const eq = num(g.base) + num(g.realized) + fl;
    const net = eq - num(g.base);
    const el = $("eq");
    el.innerHTML = fmt(eq) + "<small>U</small>";
    if (lastEq != null && Math.abs(eq - lastEq) > 1e-9) flash(el, eq > lastEq);
    lastEq = eq;
    $("eqSrc").textContent = wsOk ? "WS 实时" : "兜底";
    $("base").textContent = fmt(g.base, 0);
    $("ret").innerHTML = '<span class="' + cls(net) + '">' + sg((eq / g.base - 1) * 100) + "%</span>";
    $("net").textContent = sg(net) + " U"; $("net").className = "v mono " + cls(net);
    $("floating").textContent = sg(fl, 3) + " U"; $("floating").className = "v mono " + cls(fl);
    $("realized").textContent = sg(g.realized);
    $("realized2").textContent = sg(g.realized) + " U"; $("realized2").className = "v mono " + cls(g.realized);
    $("fees").textContent = fmt(g.fees);
    $("openN").textContent = (snap.open || []).length;
    $("openCap").textContent = (snap.rules && snap.rules.max_pos) || 4;
    $("wr").textContent = g.closed ? fmt(g.winRatePct, 1) + "%" : "—";
    $("wl").textContent = (g.wins || 0) + " 胜 / " + (g.losses || 0) + " 负 · 共 " + (g.closed || 0) + " 笔";
    $("dd").textContent = fmt((g.maxDd || 0) * 100, 2) + "%"; $("peak").textContent = fmt(g.peak);
    const armed = snap.runtime && snap.runtime.strategyArmed;
    $("armedPill").textContent = armed ? "运行中 · " + ((snap.marketRegime && snap.marketRegime.dominantCn) || "策略启用") : "策略未启用";
    document.title = "三号 · 权益 " + fmt(eq) + " U · 实时";
  }

  function renderTicks() {
    const q = ($("tickFind").value || "").trim().toUpperCase();
    const openMap = {};
    ((snap && snap.open) || []).forEach((p) => (openMap[p.symbol] = p));
    const syms = universe().filter((s) => !q || s.includes(q));
    const box = $("tickers");
    const existing = {};
    box.querySelectorAll(".tk").forEach((el) => (existing[el.dataset.s] = el));
    const html = syms.map((s) => {
      const p = prices[s], c = chg[s];
      const op = openMap[s];
      return '<div class="tk' + (s === activeSym ? " on" : "") + '" data-s="' + esc(s) + '"><div class="sy"><b>' + esc(s) + "</b><span>" + (SYM.includes(s) ? "主流" : "持仓管理") + '</span></div><div class="pr" data-px="' + esc(s) + '">' + px(p) + '</div><div class="cg ' + cls(c) + '">' + (Number.isFinite(c) ? sg(c * 100) + "%" : "—") + "</div>" + (op ? '<span class="pos ' + (op.side === "long" ? "up" : "dn") + '">' + (op.side === "long" ? "多" : "空") + "</span>" : "") + "</div>";
    }).join("");
    box.innerHTML = html || '<div class="empty">无匹配合约</div>';
    $("tickN").textContent = " · " + universe().length + " 个合约";
    $("tickSrc").textContent = wsOk ? " · WebSocket 逐笔" : " · 轮询";
  }

  function updateTickPrices() {
    $("tickers").querySelectorAll(".tk").forEach((el) => {
      const s = el.dataset.s;
      const pe = el.querySelector(".pr");
      const v = px(prices[s]);
      if (pe && pe.textContent !== v) {
        const prev = prevPx[s];
        pe.textContent = v;
        if (Number.isFinite(prev)) flash(el, prices[s] >= prev);
      }
      const ce = el.querySelector(".cg");
      if (ce) { const c = chg[s]; ce.textContent = Number.isFinite(c) ? sg(c * 100) + "%" : "—"; ce.className = "cg " + cls(c); }
    });
  }

  function renderOpen() {
    const list = (snap && snap.open) || [];
    $("openCount").textContent = list.length;
    $("posSrc").textContent = wsOk ? " · 标记价实时" : "";
    if (!list.length) { $("openList").innerHTML = '<div class="empty">当前空仓 · 等待 15m 压缩突破信号</div>'; return; }
    $("openList").innerHTML = list.map((p) => {
      const L = p.side === "long";
      const u = uplOf(p), r = roiOf(p);
      const legacy = !SYM.includes(p.symbol);
      return '<div class="pos" data-s="' + esc(p.symbol) + '" data-id="' + esc(p.id) + '"><div class="r1"><div><span class="sym">' + esc(p.symbol) + '</span><span class="sidebadge ' + (L ? "up" : "dn") + '">' + (L ? "做多" : "做空") + "</span>" + (legacy ? '<span class="sidebadge" style="color:#ffc857">历史仓</span>' : "") + (p.partialDone ? '<span class="sidebadge" style="color:#3ee0ff">已分批·追踪</span>' : "") + '</div><div class="pnl ' + cls(u) + '" data-upl>' + sg(u, 3) + " U</div></div>" +
        '<div class="grid"><div>开仓价<b>' + px(p.entry) + '</b></div><div>实时标记价<b data-mark>' + px(markOf(p)) + '</b></div><div>收益率<b data-roi class="' + cls(r) + '">' + (Number.isFinite(r) ? sg(r) + "%" : "—") + "</b></div>" +
        "<div>" + (p.partialDone ? "追踪止损" : "止损") + "<b>" + px(p.sl) + "</b></div><div>分批止盈<b>" + px(p.tp1 || p.tp) + "</b></div><div>杠杆<b>" + fmt(p.leverage, 0) + "x</b></div>" +
        "<div>名义<b>" + fmt(p.notional, 1) + " U</b></div><div>保证金<b>" + fmt(p.margin, 2) + " U</b></div><div>开仓<b>" + esc((p.openedAt || "").slice(5, 16)) + "</b></div></div>" +
        '<div class="s">' + esc(p.reason || "") + "</div></div>";
    }).join("");
  }

  function updateOpenLive() {
    const list = (snap && snap.open) || [];
    for (const p of list) {
      const el = $("openList").querySelector('.pos[data-id="' + p.id + '"]');
      if (!el) { renderOpen(); return; }
      const m = markOf(p), u = uplOf(p), r = roiOf(p);
      const me = el.querySelector("[data-mark]");
      const nv = px(m);
      if (me && me.textContent !== nv) { const prev = prevPx[p.symbol]; me.textContent = nv; if (Number.isFinite(prev)) flash(me, m >= prev); }
      const ue = el.querySelector("[data-upl]");
      if (ue) { ue.textContent = sg(u, 3) + " U"; ue.className = "pnl " + cls(u); }
      const re = el.querySelector("[data-roi]");
      if (re) { re.textContent = Number.isFinite(r) ? sg(r) + "%" : "—"; re.className = cls(r); }
    }
  }

  function renderRegime() {
    const mr = (snap && snap.marketRegime) || {};
    $("regimeDom").textContent = mr.dominantCn || "—";
    const cn = { uptrend: "4H 多头", downtrend: "4H 空头", range: "4H 中性", unknown: "数据不足" };
    $("regimeCounts").innerHTML = Object.entries(mr.counts || {}).map(([k, v]) => '<span class="chip">' + esc(cn[k] || k) + "<b>" + v + "</b></span>").join("");
    if (snap && snap.strategyDesc) $("regimeNote").textContent = snap.strategyDesc;
    if (snap && snap.strategyName) $("stratSub").textContent = snap.strategyName + " · OKX USDT 永续 · 全仓 · 北京时间";
  }

  function renderTrends() {
    const tr = (snap && snap.trends) || {};
    const rows = SYM.filter((s) => tr[s]).map((s) => {
      const t = tr[s];
      const d = t.trend > 0 ? '<span class="up">▲ 多</span>' : t.trend < 0 ? '<span class="dn">▼ 空</span>' : "<span>◆ 中性</span>";
      return '<div class="tr" data-s="' + s + '"><b>' + s + '</b><span class="st">' + esc(t.regimeCn || t.label || "") + (t.compressed ? " · 压缩" : "") + (t.hasSignal ? ' · <span class="up">有信号</span>' : "") + "</span><span>" + d + "</span></div>";
    });
    $("trendList").innerHTML = rows.join("") || '<div class="empty">暂无</div>';
  }

  function renderTrades() {
    const rows = (snap && snap.closed) || [];
    $("tradesBody").innerHTML = rows.map((t) => "<tr><td>" + esc(t.symbol) + '</td><td class="' + (t.side === "long" ? "up" : "dn") + '">' + (t.side === "long" ? "多" : "空") + "</td><td>" + esc(t.openedAt || "") + "</td><td>" + px(t.entry) + "</td><td>" + esc(t.closedAt || "") + "</td><td>" + px(t.exit) + '</td><td class="' + cls(t.net) + '">' + sg(t.net, 3) + "</td><td>" + esc(t.closeReason || "") + "</td><td>" + fmt(num(t.holdMin) / 60, 1) + " 小时</td></tr>").join("") || '<tr><td colspan="9" class="empty">暂无成交</td></tr>';
  }

  function renderBT() {
    const bt = (snap && snap.backtest) || {};
    const blocks = [["oos43d", "样本外 43 天"], ["fresh21d", "最近 21 天"], ["roll143d", "滚动 143 天"]];
    let h = "";
    for (const [k, name] of blocks) {
      const b = bt[k]; if (!b) continue;
      h += '<div class="b">' + name + " · 日均净利<b class=\"" + cls(b.dailyAvgU) + "\">" + sg(b.dailyAvgU) + " U</b></div>";
      h += '<div class="b">' + name + " · 胜率 / 回撤<b>" + fmt(b.winRatePct, 1) + "% / " + fmt(b.maxDdPct, 1) + "%</b></div>";
    }
    if (bt.version) h += '<div class="b">版本<b>' + esc(bt.version) + "</b></div>";
    $("btBox").innerHTML = h || '<div class="empty">暂无回测摘要</div>';
  }
  function renderLogs() {
    const lg = (snap && snap.logs) || [];
    $("logs").innerHTML = lg.map((x) => "<div><span class=\"muted\" style=\"margin:0 6px 0 0\">" + esc(x.t || "") + "</span>" + esc(x.msg || "") + "</div>").join("") || '<div class="empty">暂无日志</div>';
  }

  function renderLive() { renderHero(); updateTickPrices(); updateOpenLive(); }
  function renderAll() { if (!snap) return; renderHero(); renderTicks(); renderOpen(); renderRegime(); renderTrends(); }

  async function slow() {
    const s = await loadSnap();
    if (s) {
      const changed = !snap || s.generatedAtMs !== snap.generatedAtMs;
      const prevUni = universe().join(",");
      snap = s;
      if (Array.isArray(s.symbols) && s.symbols.length) SYM = s.symbols;
      // 快照价格作为初始值（WS 尚未推送时）
      for (const [k, v] of Object.entries(s.tickers || {})) { if (!Number.isFinite(prices[k])) { prices[k] = num(v.price); chg[k] = num(v.chg24h); } }
      $("snapAt").textContent = s.generatedAt || "—";
      if (universe().join(",") !== prevUni) { buildTabs(); syncSubs(); }
      if (changed) { renderAll(); renderTrades(); renderBT(); renderLogs(); overlay(); }
      else renderLive();
    }
  }

  $("tickFind").addEventListener("input", () => renderTicks());
  setInterval(() => { $("clock").textContent = new Date().toLocaleTimeString("zh-CN", { hour12: false, timeZone: "Asia/Shanghai" }) + " 北京"; }, 500);
  buildTabs(); ensureChart();
  loadCandles(true).catch(() => {});
  setInterval(() => loadCandles(false).catch(() => {}), 5000);
  connectWS();
  slow();
  setInterval(slow, cfg.snapMs || 10000);
  setInterval(pollPricesFallback, 4000);
  window.__N3 = { get snap() { return snap; }, prices, get wsOk() { return wsOk; }, uplOf };
})();
