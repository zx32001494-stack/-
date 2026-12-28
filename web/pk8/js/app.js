(() => {
  const cfg = window.N3 || {};
  const isDesktop = cfg.mode === "desktop";
  if (isDesktop) document.body.classList.add("mode-desktop");

  const OKX = "https://www.okx.com";
  const TF = ["1m", "5m", "15m", "1H", "4H"];
  const TFL = { "1m": "1分", "5m": "5分", "15m": "15分", "1H": "1小时", "4H": "4小时" };
  let SYM = ["BTC", "ETH", "SOL", "BNB", "XRP", "DOGE", "LINK", "AVAX", "ADA", "LTC", "UNI", "ENA", "SUI", "FIL", "PEPE", "WLD", "AAVE", "ARB", "ZEC", "HYPE", "SOXL", "NVDA", "ANTHROPIC", "SNDK", "SKHYNIX", "MU", "TSLA", "XAU", "XAG", "CL"];
  const STOCKS = ["SOXL", "NVDA", "ANTHROPIC", "SNDK", "SKHYNIX", "MU", "TSLA"];
  const STOCK_CN = {SOXL:"三倍做多半导体",NVDA:"英伟达",ANTHROPIC:"Anthropic",SNDK:"闪迪",SKHYNIX:"SK海力士",MU:"美光",TSLA:"特斯拉"};
  function isStock(s) { const m = metaOf(s); return m.group === "stock" || STOCKS.includes(s); }
  const COMMODITY_CN = {XAU:"黄金",XAG:"白银",CL:"原油"};
  function isCommodity(s) { return metaOf(s).group === "commodity" || Object.prototype.hasOwnProperty.call(COMMODITY_CN,s); }
  function commodityLabel(s) { return "商品/期货 · " + (metaOf(s).name || COMMODITY_CN[s] || s); }
  let snap = null, prices = {}, chg = {}, prevPx = {};
  let activeSym = "BTC", activeTf = "15m", radarCat = "all";
  let chart, series, markersApi = null, lines = [], lastCandleKey = "", candleGen = 0;
  let ws = null, wsOk = false, wsBackoff = 1000, wsSubs = new Set(), lastWsMsg = 0, pingTimer = null;
  let lastEq = null, eqHist = [];
  let pendingLimitPos = null;
  let pendingActionAfterApiSetup = null;

  try {
    const hs = JSON.parse(localStorage.getItem(isDesktop ? "pk8_eqhist" : "pk8_eqhist") || "[]");
    if (Array.isArray(hs)) eqHist = hs.filter((h) => h && Number.isFinite(h.v) && Date.now() - h.t < 6 * 3600e3);
  } catch (_) {}

  let wsTicks = 0, wsLat = null, pingSentAt = 0, mqKey = "";
  const $ = (id) => document.getElementById(id);
  const num = (x) => Number(x);
  const fmt = (n, d = 2) => (Number.isFinite(num(n)) ? num(n).toFixed(d) : "—");
  const sg = (n, d = 2) => (Number.isFinite(num(n)) ? (num(n) >= 0 ? "+" : "") + num(n).toFixed(d) : "—");
  const cls = (n) => (num(n) > 0 ? "up" : num(n) < 0 ? "dn" : "");
  const px = (n) => {
    n = num(n);
    if (!Number.isFinite(n) || n === 0) return "—";
    const a = Math.abs(n);
    return a >= 1000 ? n.toFixed(1) : a >= 100 ? n.toFixed(2) : a >= 1 ? n.toFixed(4) : a >= 0.01 ? n.toFixed(6) : n.toFixed(7);
  };
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const bjFromSec = (t) => new Date((typeof t === "number" ? t : 0) * 1000).toLocaleString("zh-CN", { hour12: false, timeZone: "Asia/Shanghai", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" }).replace(/\//g, "-");
  const bust = (u) => u + (u.includes("?") ? "&" : "?") + "t=" + Date.now();
  async function getJSON(u, opt) { const r = await fetch(u, { cache: "no-store", ...(opt || {}) }); if (!r.ok) throw new Error(r.status); return r.json(); }

  function toast(msg) {
    const el = $("toast");
    if (!el) return;
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(el._t);
    el._t = setTimeout(() => el.classList.remove("show"), 3000);
  }

  function showModal(id) { const m = $(id); if (m) m.classList.add("show"); }
  function hideModal(id) { const m = $(id); if (m) m.classList.remove("show"); }

  // ---------- 控制 API 解析（桌面端/本机 :18803 直连，静态 GitHub Pages 引导配置） ----------
  function isLoopbackHost() {
    const h = (location.hostname || "").toLowerCase();
    return h === "127.0.0.1" || h === "localhost" || h === "::1";
  }
  function getApiConfig() {
    if (isDesktop || isLoopbackHost()) {
      return { ready: true, base: (cfg.apiBase || "").replace(/\/+$/, ""), pin: "" };
    }
    const savedBase = (localStorage.getItem("pk8_api_base") || cfg.apiBase || "").trim().replace(/\/+$/, "");
    const savedPin = (localStorage.getItem("pk8_api_pin") || "").trim();
    if (savedBase) return { ready: true, base: savedBase, pin: savedPin };
    return { ready: false, base: "", pin: "" };
  }

  async function postControl(path, payload) {
    const ac = getApiConfig();
    if (!ac.ready) {
      $("apiBaseInput").value = localStorage.getItem("pk8_api_base") || "";
      $("apiPinInput").value = localStorage.getItem("pk8_api_pin") || "";
      pendingActionAfterApiSetup = () => postControl(path, payload);
      showModal("apiSetupModal");
      return null;
    }
    const headers = { "Content-Type": "application/json" };
    if (ac.pin) headers["X-Board-Pin"] = ac.pin;
    const r = await fetch(ac.base + path, { method: "POST", headers, body: JSON.stringify(payload || {}) });
    let j = {};
    try { j = await r.json(); } catch (_) {}
    if (!r.ok || j.ok === false) {
      throw new Error(j.error || ("HTTP " + r.status));
    }
    return j;
  }

  // 与八号引擎 paper._upl 完全一致：方向 × (标记价 − 开仓价) / 开仓价 × 名义
  function markOf(p) { const m = prices[p.symbol]; return Number.isFinite(m) && m > 0 ? m : num(p.mark || p.entry); }
  function uplOf(p) { const m = markOf(p); const sd = p.side === "long" ? 1 : -1; return sd * (m - p.entry) / p.entry * p.notional; }
  function roiOf(p) { const mg = num(p.margin) || (num(p.notional) / Math.max(num(p.leverage) || 1, 1)); return mg > 0 ? uplOf(p) / mg * 100 : NaN; }
  function flash(el, up) { if (!el) return; el.classList.remove("flash-up", "flash-dn"); void el.offsetWidth; el.classList.add(up ? "flash-up" : "flash-dn"); }

  // ---------- 账本快照 ----------
  let ghGate = 0;
  async function loadSnap() {
    const tries = [];
    const ac = getApiConfig();
    if (ac.ready && ac.base && !isDesktop) {
      tries.push(() => getJSON(bust(ac.base + "/api/snapshot")));
    }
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

  function metaOf(sym) {
    return (snap && snap.symbolMeta && snap.symbolMeta[sym]) || {};
  }

  function filteredSymbols() {
    const q = ($("tickFind") ? $("tickFind").value : "").trim().toLowerCase();
    return universe().filter((s) => {
      const m = metaOf(s);
      if (radarCat === "stock") { if (!isStock(s)) return false; }
      else if (radarCat === "commodity") { if (!isCommodity(s)) return false; }
      else if (radarCat === "core") { if (isStock(s) || isCommodity(s) || SYM.indexOf(s) >= 10) return false; }
      else if (radarCat === "crypto_ext") { if (isStock(s) || isCommodity(s) || SYM.indexOf(s) < 10) return false; }
      if (q) {
        const cn = String(m.cn || "").toLowerCase();
        const nm = String(m.name || STOCK_CN[s] || "").toLowerCase();
        if (!s.toLowerCase().includes(q) && !cn.includes(q) && !nm.includes(q)) return false;
      }
      return true;
    });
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
    for (let i = 0; i < add.length; i += 25) {
      ws.send(JSON.stringify({ op: "subscribe", args: add.slice(i, i + 25).map((instId) => ({ channel: "tickers", instId })) }));
    }
    for (let i = 0; i < del.length; i += 25) {
      ws.send(JSON.stringify({ op: "unsubscribe", args: del.slice(i, i + 25).map((instId) => ({ channel: "tickers", instId })) }));
    }
    add.forEach((x) => wsSubs.add(x));
    del.forEach((x) => wsSubs.delete(x));
  }
  function connectWS() {
    try { ws = new WebSocket(cfg.wsURL || "wss://ws.okx.com:8443/ws/v5/public"); } catch (_) { scheduleReconnect(); return; }
    ws.onopen = () => {
      wsOk = true; wsBackoff = 1000; wsSubs = new Set(); lastWsMsg = Date.now();
      syncSubs();
      setLive("ok", "LIVE · 实时行情直连");
      clearInterval(pingTimer);
      pingTimer = setInterval(() => {
        if (ws && ws.readyState === 1) {
          try { pingSentAt = performance.now(); ws.send("ping"); } catch (_) {}
          if (Date.now() - lastWsMsg > 45000) { try { ws.close(); } catch (_) {} }
        }
      }, 20000);
    };
    ws.onmessage = (ev) => {
      lastWsMsg = Date.now();
      if (ev.data === "pong") { if (pingSentAt) wsLat = Math.max(1, Math.round(performance.now() - pingSentAt)); updateTele(); return; }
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
        touched = true; wsTicks++;
        const xt = num(x.ts); if (Number.isFinite(xt) && xt > 1e12) { const d = Date.now() - xt; if (d > -5000 && d < 60000) wsLat = Math.max(1, Math.round(d)); }
      }
      if (touched) { renderLive(); updateTele(); }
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
    if (!el || typeof LightweightCharts === "undefined") return;
    chart = LightweightCharts.createChart(el, {
      layout: { background: { type: "solid", color: "rgba(0,0,0,0)" }, textColor: "#8fb3d6", fontSize: 12 },
      grid: { vertLines: { color: "rgba(0,229,255,.055)" }, horzLines: { color: "rgba(0,229,255,.055)" } },
      rightPriceScale: { borderColor: "rgba(62,224,255,.2)" },
      timeScale: { borderColor: "rgba(62,224,255,.2)", timeVisible: true, secondsVisible: false, tickMarkFormatter: (t, type) => { const s = bjFromSec(t); return type >= 3 ? s.slice(-5) : s.slice(0, 5); } },
      localization: { timeFormatter: (t) => bjFromSec(t) },
      crosshair: { mode: 0, vertLine: { color: "rgba(0,229,255,.55)", width: 1, style: 3, labelBackgroundColor: "#0a2a44" }, horzLine: { color: "rgba(0,229,255,.55)", width: 1, style: 3, labelBackgroundColor: "#0a2a44" } },
    });
    series = chart.addSeries(LightweightCharts.CandlestickSeries, { upColor: "#00f5a0", downColor: "#ff3b7f", borderUpColor: "#00f5a0", borderDownColor: "#ff3b7f", wickUpColor: "#00f5a0", wickDownColor: "#ff3b7f" });
    if (LightweightCharts.createSeriesMarkers) markersApi = LightweightCharts.createSeriesMarkers(series, []);
    new ResizeObserver(() => chart.applyOptions({ width: el.clientWidth, height: el.clientHeight })).observe(el);
    try {
      chart.subscribeCrosshairMove((param) => {
        const xr = $("xread"); if (!xr) return;
        const d = param && param.seriesData ? param.seriesData.get(series) : null;
        if (!param || !param.time || !param.point || !d) { xr.style.display = "none"; return; }
        const ch = d.open ? (d.close / d.open - 1) * 100 : 0;
        xr.innerHTML = bjFromSec(param.time) + " · 开 <b>" + px(d.open) + "</b> 高 <b>" + px(d.high) + "</b> 低 <b>" + px(d.low) + "</b> 收 <b>" + px(d.close) + '</b> <span class="' + cls(ch) + '">' + sg(ch) + "%</span>";
        xr.style.display = "block";
      });
    } catch (_) {}
  }
  const toBar = (c) => ({ time: Math.floor(num(c[0]) / 1000), open: num(c[1]), high: num(c[2]), low: num(c[3]), close: num(c[4]) });
  const toLocalBar = (b) => ({ time: Math.floor(num(b.ts) / 1000), open: num(b.o), high: num(b.h), low: num(b.l), close: num(b.c) });

  function resetChartView() {
    try { series.priceScale().applyOptions({ autoScale: true }); } catch (_) {}
    try { chart.priceScale("right").applyOptions({ autoScale: true }); } catch (_) {}
    try { chart.timeScale().fitContent(); } catch (_) {}
  }

  async function loadCandles(full) {
    ensureChart();
    if (!series) return;
    const gen = ++candleGen;
    const sym = activeSym, tf = activeTf;
    const key = sym + tf;
    const lim = (full || key !== lastCandleKey) ? 300 : 3;
    let rows = [];
    try {
      const j = await getJSON(OKX + "/api/v5/market/candles?instId=" + sym + "-USDT-SWAP&bar=" + tf + "&limit=" + lim);
      rows = (j.data || []).map(toBar).reverse();
    } catch (_) {
      if (isDesktop || isLoopbackHost()) {
        try {
          const j2 = await getJSON("/api/candles?symbol=" + encodeURIComponent(sym) + "&bar=" + encodeURIComponent(tf) + "&limit=" + lim);
          rows = (j2.bars || []).map(toLocalBar);
        } catch (_) {}
      }
    }
    if (gen !== candleGen || sym !== activeSym || tf !== activeTf || !rows.length) return;
    const switched = full || key !== lastCandleKey;
    if (switched) {
      lines.forEach((x) => { try { series.removePriceLine(x); } catch (_) {} }); lines = [];
      series.setData(rows); lastCandleKey = key; resetChartView();
    } else rows.forEach((b) => { try { series.update(b); } catch (_) {} });
    const l = rows[rows.length - 1];
    const cn = metaOf(sym).cn;
    if ($("chartSym")) $("chartSym").textContent = sym + (isCommodity(sym) ? " (" + commodityLabel(sym) + ")" : isStock(sym) ? " (股票 · " + (metaOf(sym).name || STOCK_CN[sym] || "") + ")" : (cn && cn !== sym ? " (" + cn + ")" : "")) + "-USDT-SWAP · " + TFL[tf];
    if (l) $("legend").textContent = sym + "-USDT-SWAP · " + TFL[tf] + " · 开 " + px(l.open) + " 高 " + px(l.high) + " 低 " + px(l.low) + " 收 " + px(l.close) + " · 现价 " + px(prices[sym]) + " · OKX 实时";
  }

  function overlay() {
    if (!series || !snap) return;
    lines.forEach((x) => { try { series.removePriceLine(x); } catch (_) {} }); lines = [];
    const add = (p, color, title, style = 2) => { if (Number.isFinite(num(p)) && num(p) > 0) lines.push(series.createPriceLine({ price: num(p), color, lineWidth: 2, lineStyle: style, axisLabelVisible: true, title })); };
    const tr = (snap.trends || {})[activeSym] || {};
    const pill = $("trendPill");
    const dir = tr.trend > 0 ? "▲ 4H 多头" : tr.trend < 0 ? "▼ 4H 空头" : "◆ 4H 中性";
    pill.textContent = activeSym + " · " + dir + (tr.compressed ? " · 压缩" : "") + (tr.playbookCn ? " · " + tr.playbookCn : "");
    pill.className = "trendpill " + (tr.trend > 0 ? "up" : tr.trend < 0 ? "dn" : "");
    const pos = (snap.open || []).find((p) => p.symbol === activeSym);
    if (pos) {
      add(pos.entry, "#00e5ff", "开仓 " + (pos.side === "long" ? "多" : "空"), 0);
      add(pos.sl, "#ff3b7f", pos.partialDone ? "追踪止损" : "止损");
      if (!pos.partialDone) add(pos.tp1 || pos.tp, "#00f5a0", "止盈");
      else add(pos.tp1 || pos.tp, "#00f5a0", "已分批", 3);
      if (pos.limitClosePx) add(pos.limitClosePx, "#ffc857", "限价平仓挂单", 1);
    } else if ((snap.pending || []).some((o) => o.symbol === activeSym)) {
      const o = snap.pending.find((x) => x.symbol === activeSym);
      add(o.entry, "#00e5ff", "Fly待入场 " + (o.side === "long" ? "多" : "空"), 0);
      add(o.sl, "#ff3b7f", "止损");
      add(o.tp, "#00f5a0", "止盈");
    } else if (tr.rangeHi || tr.rangeLo) {
      if (tr.trend >= 0) add(tr.rangeHi, "#ffc857", "多头突破触发");
      if (tr.trend <= 0) add(tr.rangeLo, "#ffc857", "空头跌破触发");
    }
    const mk = [];
    const all = (snap.closed || []).concat(snap.open || []);
    for (const t of all.filter((x) => x.symbol === activeSym)) {
      const L = t.side === "long";
      if (t.openedAtMs) mk.push({ time: Math.floor(t.openedAtMs / 1000), position: L ? "belowBar" : "aboveBar", color: L ? "#00f5a0" : "#ff3b7f", shape: L ? "arrowUp" : "arrowDown", text: (L ? "开多 " : "开空 ") + px(t.entry) });
      if (t.closedAtMs) mk.push({ time: Math.floor(t.closedAtMs / 1000), position: L ? "aboveBar" : "belowBar", color: num(t.net) >= 0 ? "#00e5ff" : "#ffc857", shape: "circle", text: "平 " + px(t.exit) + " " + sg(t.net) });
    }
    const sec = { "1m": 60, "5m": 300, "15m": 900, "1H": 3600, "4H": 14400 }[activeTf];
    mk.forEach((m) => (m.time = Math.floor(m.time / sec) * sec));
    mk.sort((a, b) => a.time - b.time);
    if (markersApi) markersApi.setMarkers(mk); else if (series.setMarkers) series.setMarkers(mk);
  }

  // ---------- 渲染 ----------
  function buildTabs() {
    const syms = isDesktop ? filteredSymbols() : universe();
    if (activeSym && !syms.includes(activeSym) && universe().includes(activeSym)) syms.unshift(activeSym);
    $("symtabs").innerHTML = syms.map((s) => '<button data-s="' + esc(s) + '" class="' + (s === activeSym ? "on" : "") + '">' + esc(s) + "</button>").join("");
    $("tftabs").innerHTML = TF.map((t) => '<button data-t="' + t + '" class="' + (t === activeTf ? "on" : "") + '">' + TFL[t] + "</button>").join("");
  }
  function pick(s) { if (!s || s === activeSym) return; activeSym = s; buildTabs(); renderTicks(); loadCandles(true).then(overlay).catch(() => {}); }

  function renderHero() {
    if (!snap) return;
    const g = snap.global || {};
    const fl = (snap.open || []).reduce((a, p) => a + uplOf(p), 0);
    const eq = num(g.base) + num(g.realized) + fl;
    const net = eq - num(g.base);
    const el = $("eq");
    el.innerHTML = fmt(eq) + "<small>U</small>";
    if (lastEq != null && Math.abs(eq - lastEq) > 1e-6) flash(el, eq > lastEq);
    lastEq = eq;
    pushEq(eq);
    drawSpark(eq);
    $("base").textContent = fmt(g.base, 0);
    const ret = g.base ? (eq / g.base - 1) * 100 : 0;
    const re = $("ret"); re.textContent = sg(ret) + "%"; re.className = "mono " + cls(ret);
    const peak = Math.max(num(g.peak) || num(g.base), eq);
    $("peakHero").textContent = fmt(peak);
    $("eqSrc").textContent = wsOk ? "WS 实时" : "快照";
    const ne = $("net"); ne.textContent = sg(net) + " U"; ne.className = "v mono " + cls(net);
    $("realized").textContent = sg(g.realized) + " U";
    const fe = $("floating"); fe.textContent = sg(fl) + " U"; fe.className = "v mono " + cls(fl);
    $("openN").textContent = (snap.open || []).length;
    $("openCap").textContent = (snap.rules && snap.rules.max_pos) || (snap.config && snap.config.maxPositions) || 4;
    const r2 = $("realized2"); r2.textContent = sg(g.realized) + " U"; r2.className = "v mono " + cls(g.realized);
    $("fees").textContent = fmt(g.fees, 3);
    const wr = num(g.winRatePct);
    $("wr").textContent = fmt(wr, 1) + "%";
    $("wrGauge").textContent = Number.isFinite(wr) ? fmt(wr, 0) + "%" : "—";
    const arc = $("wrArc");
    if (arc && Number.isFinite(wr)) arc.setAttribute("stroke-dashoffset", (201.06 * (1 - Math.max(0, Math.min(100, wr)) / 100)).toFixed(2));
    $("wl").textContent = (g.wins || 0) + " 胜 / " + (g.losses || 0) + " 负";
    const ddPct = num(g.maxDd) * 100;
    $("dd").textContent = fmt(ddPct, 2) + "%";
    const ddb = $("ddBar"); if (ddb) ddb.style.width = Math.min(100, Math.max(0, ddPct)).toFixed(1) + "%";
    $("peak").textContent = fmt(peak);
    const armed = snap.runtime && snap.runtime.strategyArmed;
    $("armedPill").textContent = armed ? "运行中 · " + ((snap.marketRegime && snap.marketRegime.dominantCn) || "策略启用") : "监控已暂停";
    document.title = "八号 · 权益 " + fmt(eq) + " U · 实时";

    if (isDesktop) {
      const btnM = $("btnMonitor");
      if (btnM) {
        btnM.className = "btn-mon" + (snap.monitoring ? "" : " paused");
        $("btnMonitorTxt").textContent = snap.monitoring ? "24H 监控运行中" : "监控已暂停 · 点击恢复";
      }
      if (snap.counts && $("deskUnivBadge")) {
        $("deskUnivBadge").textContent = snap.counts.active + " 标的 · 主流币+美股";
      }
      if (snap.config && $("modeBadge")) {
        const mm = { paper: "纸面", demo: "模拟盘", live: "实盘" };
        $("modeBadge").textContent = mm[snap.config.tradeMode] || "纸面";
      }
    }
  }

  function renderTicks() {
    const openMap = {};
    ((snap && snap.open) || []).forEach((p) => (openMap[p.symbol] = p));
    const syms = filteredSymbols();
    const box = $("tickers");
    const trAll = (snap && snap.trends) || {};
    const html = syms.map((s) => {
      const p = prices[s], c = chg[s];
      const op = openMap[s];
      const tr = trAll[s];
      const m = metaOf(s);
      const tb = tr ? (tr.trend > 0 ? '<span class="tb up">▲ 4H 多</span>' : tr.trend < 0 ? '<span class="tb dn">▼ 4H 空</span>' : '<span class="tb">◆ 4H 中性</span>') : '<span>' + (SYM.includes(s) ? "主流" : "持仓管理") + "</span>";
      const tc = tr ? (tr.trend > 0 ? " tu" : tr.trend < 0 ? " tdn" : "") : "";
      const sc = isStock(s) ? " stock-tk" : "";
      const cnSpan = isCommodity(s) ? '<span class="cn stock-tag">' + esc(commodityLabel(s)) + '</span>' : isStock(s) ? '<span class="cn stock-tag">股票 · ' + esc(m.name || STOCK_CN[s] || "") + '</span>' : ((isDesktop && m.cn && m.cn !== s) ? '<span class="cn">' + esc(m.cn) + "</span>" : "");
      const lvSpan = (isDesktop && m.maxLev) ? '<span class="lv">' + m.maxLev + "x</span>" : "";
      return '<div class="tk' + (s === activeSym ? " on" : "") + tc + sc + '" data-s="' + esc(s) + '"><div class="sy"><b>' + esc(s) + "</b>" + cnSpan + lvSpan + tb + '</div><div class="pr" data-px="' + esc(s) + '">' + px(p) + '</div><div class="cg ' + cls(c) + '">' + (Number.isFinite(c) ? sg(c * 100) + "%" : "—") + "</div>" + (op ? '<span class="pos ' + (op.side === "long" ? "up" : "dn") + '">' + (op.side === "long" ? "多" : "空") + "</span>" : "") + "</div>";
    }).join("");
    box.innerHTML = html || '<div class="empty">无匹配合约</div>';
    $("tickN").textContent = " · " + syms.length + " / " + universe().length + " 个合约";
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
    const btnAll = $("btnCloseAll");
    if (btnAll) btnAll.disabled = list.length === 0;
    if (!list.length) { $("openList").innerHTML = '<div class="empty">当前空仓 · 等待 Fly 交易决策</div>'; return; }
    $("openList").innerHTML = list.map((p) => {
      const L = p.side === "long";
      const u = uplOf(p), r = roiOf(p);
      const legacy = !SYM.includes(p.symbol);
      const lmtHtml = p.limitClosePx
        ? '<span class="lmt-badge">限价平仓挂单 @ ' + px(p.limitClosePx) + ' <button class="lmt-cancel" data-cancel-limit="' + esc(p.id) + '" title="取消限价平仓挂单">✕ 撤单</button></span>'
        : '<span class="muted" style="font-size:11px">扣0.10%实测费</span>';
      return '<div class="pos ' + (L ? "L" : "S") + '" data-s="' + esc(p.symbol) + '" data-id="' + esc(p.id) + '">' +
        '<div class="r1"><div><span class="sym">' + esc(p.symbol) + '</span><span class="sidebadge ' + (L ? "up" : "dn") + '">' + (L ? "做多" : "做空") + '</span><span class="levbadge">' + fmt(p.leverage, 0) + "x</span>" +
        (legacy ? '<span class="sidebadge" style="color:#ffc857">历史仓</span>' : "") +
        (p.partialDone ? '<span class="sidebadge" style="color:#3ee0ff">已分批·追踪</span>' : "") +
        '</div><div class="pnl ' + cls(u) + '" data-upl>' + sg(u, 3) + " U</div></div>" +
        '<div class="grid"><div>开仓价<b>' + px(p.entry) + '</b></div><div>实时标记价<b data-mark>' + px(markOf(p)) + '</b></div><div>收益率<b data-roi class="' + cls(r) + '">' + (Number.isFinite(r) ? sg(r) + "%" : "—") + "</b></div>" +
        "<div>" + (p.partialDone ? "追踪止损" : "止损") + "<b>" + px(p.sl) + "</b></div><div>止盈<b>" + px(p.tp1 || p.tp) + "</b></div><div>杠杆<b>" + fmt(p.leverage, 0) + "x</b></div></div>" +
        roiBar(r, p) +
        '<div class="pos-actions">' + lmtHtml +
        '<div class="pos-btns">' +
        '<button class="btn-mkt" data-close-mkt="' + esc(p.id) + '">市价平仓</button>' +
        '<button class="btn-lmt" data-close-lmt="' + esc(p.id) + '">限价平仓</button>' +
        "</div></div></div>";
    }).join("");
  }

  function updateOpenLive() {
    if (!snap || !snap.open || !snap.open.length) return;
    const byId = {}; snap.open.forEach((p) => (byId[p.id] = p));
    $("openList").querySelectorAll(".pos[data-id]").forEach((el) => {
      const p = byId[el.dataset.id]; if (!p) return;
      const u = uplOf(p), r = roiOf(p);
      const ue = el.querySelector("[data-upl]"); if (ue) { ue.textContent = sg(u, 3) + " U"; ue.className = "pnl " + cls(u); }
      const me = el.querySelector("[data-mark]"); if (me) me.textContent = px(markOf(p));
      const re = el.querySelector("[data-roi]"); if (re) { re.textContent = Number.isFinite(r) ? sg(r) + "%" : "—"; re.className = cls(r); }
      const rb = el.querySelector("[data-roibar] i");
      if (rb) {
        const v = Number.isFinite(r) ? r : 0;
        const w = Math.min(50, Math.abs(v) / 100 * 50);
        rb.className = v >= 0 ? "up" : "dn";
        rb.style.left = v >= 0 ? "50%" : "";
        rb.style.right = v < 0 ? "50%" : "";
        rb.style.width = w.toFixed(1) + "%";
      }
    });
  }

  function renderRegime() {
    const rg = (snap && snap.marketRegime) || {};
    $("regimeDom").textContent = rg.dominantCn || "—";
    const c = rg.counts || {};
    const names = { uptrend: "4H 多头", downtrend: "4H 空头", range: "震荡", squeeze: "压缩", unknown: "待判" };
    $("regimeCounts").innerHTML = Object.entries(c).map(([k, v]) => '<div class="chip">' + esc(names[k] || k) + "<b>" + v + "</b></div>").join("");
    if (snap && snap.strategyName) $("stratSub").textContent = snap.strategyName + " · OKX USDT 永续 · 全仓 · 北京时间";
  }

  function renderNews() {
    if (!$("newsList")) return;
    const news = (snap && snap.news) || { items: [], updatedAt: "—" };
    if ($("newsTime")) $("newsTime").textContent = news.updatedAt || "—";
    const items = news.items || [];
    if (!items.length) {
      $("newsList").innerHTML = '<div class="empty">暂无最新快讯或正在拉取翻译，可点击右上角刷新</div>';
      return;
    }
    $("newsList").innerHTML = items.map((n) => {
      const arrow = n.dir === "bull" ? "▲ " : n.dir === "bear" ? "▼ " : "● ";
      return '<div class="news-item">' +
        '<div class="news-meta"><div class="news-tags"><span class="n-cat">' + esc(n.cat || "快讯") + '</span><span class="n-dir ' + esc(n.dir || "flat") + '">' + arrow + esc(n.dirCn || "中性") + '</span><span>' + esc(n.source || "") + '</span></div><span class="mono">' + esc(n.timeBj || "") + "</span></div>" +
        '<div class="news-zh">' + esc(n.titleZh || n.titleOrig || "") + "</div></div>";
    }).join("");
  }

  function renderTrends() {
    const tr = (snap && snap.trends) || {};
    const syms = isDesktop ? filteredSymbols() : SYM;
    const rows = syms.filter((s) => tr[s]).map((s) => {
      const t = tr[s];
      const d = t.trend > 0 ? '<span class="up">▲ 多</span>' : t.trend < 0 ? '<span class="dn">▼ 空</span>' : "<span>◆ 中性</span>";
      return '<div class="tr" data-s="' + esc(s) + '"><b>' + esc(s) + (isCommodity(s) ? '<span class="cn stock-tag">' + esc(commodityLabel(s)) + '</span>' : isStock(s) ? '<span class="cn stock-tag">股票 · ' + esc(metaOf(s).name || STOCK_CN[s] || '') + '</span>' : '') + '</b><span class="st">' + esc(t.regimeCn || t.label || "") + (t.compressed ? " · 压缩" : "") + (t.hasSignal ? ' · <span class="up">有信号</span>' : "") + "</span><span>" + d + "</span></div>";
    });
    $("trendList").innerHTML = rows.join("") || '<div class="empty">暂无</div>';
  }

  function renderTrades() {
    const rows = (snap && snap.closed) || [];
    $("tradesBody").innerHTML = rows.map((t) =>
      "<tr><td>" + esc(t.symbol) + '</td><td class="' + (t.side === "long" ? "up" : "dn") + '">' + (t.side === "long" ? "多" : "空") +
      "</td><td>" + esc(t.openedAt || "") + "</td><td>" + px(t.entry) +
      "</td><td>" + esc(t.closedAt || "") + "</td><td>" + px(t.exit) +
      '</td><td class="' + cls(t.net) + '">' + sg(t.net, 3) +
      "</td><td>" + esc(t.closeReason || "") +
      "</td><td>" + fmt(num(t.holdMin) / 60, 1) + " 小时</td></tr>"
    ).join("") || '<tr><td colspan="9" class="empty">暂无成交</td></tr>';
  }

  function renderBT() {
    const z = snap.sizing || {};
    const rows = [
      ["初始资金", "100 U · 独立纸面账户"],
      ["保证金", "可用余额 × 25%（不按持仓数均分）"],
      ["杠杆 / 模式", "默认 15x（可选 10x）· 全仓"],
      ["手续费", "OKX Taker 单边 0.05% · 往返 0.10%"],
      ["当前可用余额", fmt(z.availableMargin, 2) + " U"],
      ["下一笔目标名义仓位", fmt(z.targetNotional, 2) + " U"],
      ["风控", "硬止损 ≤ 3% · 最多4笔 · 不加仓"]
    ];
    $("btBox").innerHTML = rows.map(([k,v]) => '<div class="b">' + esc(k) + '<b>' + esc(v) + '</b></div>').join("");
  }

  function renderLogs() {
    const lg = (snap && snap.logs) || [];
    $("logs").innerHTML = lg.map((x) => '<div><span class="muted" style="margin:0 6px 0 0">' + esc(x.t || "") + "</span>" + esc(x.msg || "") + "</div>").join("") || '<div class="empty">暂无日志</div>';
  }

  // ---------- 一键平仓操作 ----------
  async function execMarketClose(posId) {
    try {
      const res = await postControl("/api/close_position", { id: posId, mode: "market" });
      if (!res) return;
      const c = res.closed || {};
      toast("市价平仓成功：" + (c.symbol || "") + " 净利 " + sg(c.net, 3) + " U");
      await slow();
    } catch (err) {
      toast("市价平仓失败：" + err.message);
    }
  }

  function openLimitModal(posId) {
    const pos = ((snap && snap.open) || []).find((p) => p.id === posId);
    if (!pos) return;
    pendingLimitPos = pos;
    const m = markOf(pos);
    $("limitModalTitle").textContent = "限价平仓 · " + pos.symbol + " (" + (pos.side === "long" ? "做多" : "做空") + ")";
    $("limitModalInfo").textContent = "开仓价 " + px(pos.entry) + " · 当前标记价 " + px(m) + " · 当前浮盈 " + sg(uplOf(pos), 3) + " U";
    $("limitPxInput").value = Number.isFinite(m) ? String(Number(m.toPrecision(7))) : "";
    showModal("limitModal");
  }

  async function execLimitClose() {
    if (!pendingLimitPos) return;
    const lp = num($("limitPxInput").value);
    if (!Number.isFinite(lp) || lp <= 0) { toast("请输入有效的限价价格"); return; }
    try {
      const res = await postControl("/api/close_position", { id: pendingLimitPos.id, mode: "limit", limit_price: lp });
      if (!res) return;
      hideModal("limitModal");
      if (res.action === "filled") {
        const c = res.closed || {};
        toast("限价平仓立即成交：" + (c.symbol || "") + " @" + px(c.exit) + " 净利 " + sg(c.net, 3) + " U");
      } else {
        toast("已挂限价平仓单：" + pendingLimitPos.symbol + " @" + px(lp));
      }
      pendingLimitPos = null;
      await slow();
    } catch (err) {
      toast("限价平仓失败：" + err.message);
    }
  }

  async function execCancelLimit(posId) {
    try {
      const res = await postControl("/api/close_position", { id: posId, mode: "cancel_limit" });
      if (!res) return;
      toast("已取消限价平仓挂单");
      await slow();
    } catch (err) {
      toast("取消挂单失败：" + err.message);
    }
  }

  function openCloseAllModal() {
    const list = (snap && snap.open) || [];
    if (!list.length) return;
    const fl = list.reduce((a, p) => a + uplOf(p), 0);
    $("closeAllWarn").innerHTML = '即将以当前实时市价一键平掉全部 <b>' + list.length + '</b> 笔持仓，当前预计合计浮盈 <b class="' + cls(fl) + '">' + sg(fl, 3) + ' U</b>。此操作不可撤销。';
    showModal("closeAllModal");
  }

  async function execCloseAll() {
    try {
      const res = await postControl("/api/close_all", {});
      if (!res) return;
      hideModal("closeAllModal");
      toast("全部一键平仓完成：共 " + (res.count || 0) + " 笔，合计净利 " + sg(res.totalNet, 3) + " U");
      await slow();
    } catch (err) {
      toast("全部平仓失败：" + err.message);
    }
  }

  // ---------- 旗舰视觉：遥测 / 滚动行情带 / 权益曲线 / 持仓进度 / 背景 ----------
  function updateTele() {
    const t = $("wsTele"); if (!t) return;
    t.textContent = (wsLat != null ? wsLat + " ms" : "— ms") + " · " + wsTicks + " 笔";
  }
  function roiBar(r, p) {
    const v = Number.isFinite(r) ? r : 0;
    const w = Math.min(50, Math.abs(v) / 100 * 50);
    const pos = v >= 0;
    return '<div class="roibar" data-roibar><i class="' + (pos ? "up" : "dn") + '" style="' + (pos ? "left:50%;" : "right:50%;") + "width:" + w.toFixed(1) + '%"></i></div>' +
      '<div class="roilab"><span>止损 ' + px(p.sl) + "</span><span>收益率 " + (Number.isFinite(r) ? sg(r) + "%" : "—") + "</span><span>" + (p.partialDone ? "追踪中" : "止盈 " + px(p.tp1 || p.tp)) + "</span></div>";
  }
  function renderMarquee() {
    const track = $("mqTrack"); if (!track) return;
    const allSyms = universe();
    const syms = isDesktop ? allSyms.slice(0, 30) : allSyms;
    const key = syms.join(",");
    const openMap = {};
    ((snap && snap.open) || []).forEach((p) => (openMap[p.symbol] = p));
    if (key !== mqKey || !track.querySelector(".mq-i")) {
      mqKey = key;
      const one = syms.map((s) => '<span class="mq-i" data-s="' + esc(s) + '"><b>' + esc(s) + '</b><span class="p" data-mqp="' + esc(s) + '">—</span><span class="c" data-mqc="' + esc(s) + '">—</span><span class="pb" data-mqo="' + esc(s) + '" style="display:none"></span></span>').join("");
      track.innerHTML = one + one;
      track.style.animationDuration = Math.max(30, syms.length * 4.2) + "s";
    }
    syms.forEach((s) => {
      const v = px(prices[s]), c = chg[s];
      track.querySelectorAll('[data-mqp="' + s + '"]').forEach((pe) => {
        if (pe.textContent !== v) {
          const prev = prevPx[s];
          pe.textContent = v;
          if (Number.isFinite(prev) && pe.parentElement) flash(pe.parentElement, prices[s] >= prev);
        }
      });
      track.querySelectorAll('[data-mqc="' + s + '"]').forEach((ce) => { ce.textContent = Number.isFinite(c) ? sg(c * 100) + "%" : "—"; ce.className = "c " + cls(c); });
      const op = openMap[s];
      track.querySelectorAll('[data-mqo="' + s + '"]').forEach((oe) => {
        if (!op) { oe.style.display = "none"; return; }
        const u = uplOf(op);
        oe.style.display = "";
        oe.className = "pb " + (op.side === "long" ? "up" : "dn");
        oe.textContent = (op.side === "long" ? "多 " : "空 ") + sg(u, 2) + "U";
      });
    });
  }
  function pushEq(eq) {
    if (!Number.isFinite(eq)) return;
    const now = Date.now();
    const last = eqHist[eqHist.length - 1];
    if (last && now - last.t < 1500 && Math.abs(last.v - eq) < 1e-9) return;
    eqHist.push({ t: now, v: eq });
    if (eqHist.length > 240) eqHist.shift();
    try { localStorage.setItem(isDesktop ? "pk8_eqhist" : "pk8_eqhist", JSON.stringify(eqHist.slice(-240))); } catch (_) {}
  }
  function drawSpark(eq) {
    const svg = $("sparkSvg"), line = $("sparkLine"), area = $("sparkArea"), dot = $("sparkDot");
    if (!svg || !line || !area || !snap) return;
    const pts = eqHist.map((h) => h.v);
    if (Number.isFinite(eq) && (!pts.length || pts[pts.length - 1] !== eq)) pts.push(eq);
    if (pts.length < 2) pts.push(pts[0]);
    const W = 600, H = 120, padT = 14, padB = 8;
    let mn = Math.min(...pts), mx = Math.max(...pts);
    if (mx - mn < 1e-6) { mx += 1; mn -= 1; }
    const X = (i) => (i / (pts.length - 1)) * W;
    const Y = (v) => padT + (1 - (v - mn) / (mx - mn)) * (H - padT - padB);
    let d = "";
    pts.forEach((v, i) => { d += (i ? "L" : "M") + X(i).toFixed(1) + " " + Y(v).toFixed(1); });
    line.setAttribute("d", d);
    area.setAttribute("d", d + "L" + W + " " + H + "L0 " + H + "Z");
    if (dot) {
      dot.style.display = "block";
      dot.style.left = "99.2%";
      dot.style.top = (Y(pts[pts.length - 1]) / H * 100).toFixed(2) + "%";
    }
    const cap = $("sparkCap");
    if (cap) cap.textContent = "实时权益脉冲 · " + pts.length + " 个采样";
  }

  (function bgfx() {
    const cv = $("bgfx"); if (!cv || !cv.getContext) return;
    const ctx = cv.getContext("2d");
    const reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    let W = 0, H = 0, dpr = 1, stars = [], nodes = [];
    const orbs = [
      { x: .15, y: .12, r: .42, c: "0,229,255", a: .16, sx: .000021, sy: .000017, p: 0 },
      { x: .86, y: .18, r: .38, c: "139,108,255", a: .15, sx: .000017, sy: .000023, p: 2 },
      { x: .55, y: .95, r: .46, c: "0,245,160", a: .07, sx: .000013, sy: .000019, p: 4 },
      { x: .08, y: .80, r: .30, c: "255,59,127", a: .05, sx: .000019, sy: .000011, p: 1 },
    ];
    function resize() {
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      W = window.innerWidth; H = window.innerHeight;
      cv.width = Math.floor(W * dpr); cv.height = Math.floor(H * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      const n = Math.round(Math.min(160, (W * H) / 12000));
      stars = Array.from({ length: n }, () => ({ x: Math.random() * W, y: Math.random() * H, z: Math.random() * .8 + .2, tw: Math.random() * 6.28 }));
      const m = Math.round(Math.min(46, W / 34));
      nodes = Array.from({ length: m }, () => ({ x: Math.random() * W, y: Math.random() * H, vx: (Math.random() - .5) * .12, vy: (Math.random() - .5) * .12 }));
    }
    function frame(t) {
      ctx.clearRect(0, 0, W, H);
      for (const o of orbs) {
        const cx = (o.x + Math.sin(t * o.sx + o.p) * .06) * W, cy = (o.y + Math.cos(t * o.sy + o.p) * .05) * H, rr = o.r * Math.max(W, H) * .6;
        const grd = ctx.createRadialGradient(cx, cy, 0, cx, cy, rr);
        grd.addColorStop(0, "rgba(" + o.c + "," + o.a + ")"); grd.addColorStop(1, "rgba(" + o.c + ",0)");
        ctx.fillStyle = grd; ctx.fillRect(0, 0, W, H);
      }
      const hz = H * 0.62, vx = W / 2;
      ctx.lineWidth = 1;
      const scroll = (t * 0.00006) % 1;
      for (let i = 0; i < 18; i++) {
        const f = ((i + scroll) / 18); const y = hz + Math.pow(f, 2.2) * (H - hz);
        ctx.strokeStyle = "rgba(0,229,255," + (0.02 + f * 0.07).toFixed(3) + ")";
        ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(W, y); ctx.stroke();
      }
      for (let i = -16; i <= 16; i++) {
        const xb = vx + i * (W / 9);
        ctx.strokeStyle = "rgba(0,229,255,0.045)";
        ctx.beginPath(); ctx.moveTo(vx + i * 6, hz); ctx.lineTo(xb, H); ctx.stroke();
      }
      for (const s of stars) {
        s.y += s.z * 0.06; if (s.y > H) { s.y = 0; s.x = Math.random() * W; }
        const a = 0.25 + 0.35 * (0.5 + 0.5 * Math.sin(t * 0.0012 + s.tw));
        ctx.fillStyle = "rgba(190,235,255," + (a * s.z).toFixed(3) + ")";
        ctx.beginPath(); ctx.arc(s.x, s.y, s.z * 1.2, 0, 6.2832); ctx.fill();
      }
      for (const n of nodes) {
        n.x += n.vx; n.y += n.vy;
        if (n.x < 0 || n.x > W) n.vx *= -1; if (n.y < 0 || n.y > H) n.vy *= -1;
      }
      const L = Math.min(190, W / 6);
      for (let i = 0; i < nodes.length; i++) for (let j = i + 1; j < nodes.length; j++) {
        const dx = nodes[i].x - nodes[j].x, dy = nodes[i].y - nodes[j].y, d = Math.hypot(dx, dy);
        if (d < L) {
          ctx.strokeStyle = "rgba(120,200,255," + (0.10 * (1 - d / L)).toFixed(3) + ")";
          ctx.beginPath(); ctx.moveTo(nodes[i].x, nodes[i].y); ctx.lineTo(nodes[j].x, nodes[j].y); ctx.stroke();
        }
      }
      ctx.fillStyle = "rgba(0,229,255,.35)";
      for (const n of nodes) { ctx.beginPath(); ctx.arc(n.x, n.y, 1.3, 0, 6.2832); ctx.fill(); }
      if (!reduce && !document.hidden) requestAnimationFrame(frame);
    }
    resize();
    window.addEventListener("resize", () => { resize(); if (reduce) frame(0); });
    document.addEventListener("visibilitychange", () => { if (!document.hidden && !reduce) requestAnimationFrame(frame); });
    requestAnimationFrame(frame);
  })();

  // ---------- 全局事件委托 ----------
  document.addEventListener("click", (e) => {
    const cm = e.target.closest("[data-close-modal]");
    if (cm) { hideModal(cm.getAttribute("data-close-modal")); return; }

    const mkt = e.target.closest("[data-close-mkt]");
    if (mkt) { e.stopPropagation(); execMarketClose(mkt.getAttribute("data-close-mkt")); return; }

    const lmt = e.target.closest("[data-close-lmt]");
    if (lmt) { e.stopPropagation(); openLimitModal(lmt.getAttribute("data-close-lmt")); return; }

    const cl = e.target.closest("[data-cancel-limit]");
    if (cl) { e.stopPropagation(); execCancelLimit(cl.getAttribute("data-cancel-limit")); return; }

    const qPct = e.target.closest("[data-lmt-pct]");
    if (qPct && pendingLimitPos) {
      const m = markOf(pendingLimitPos);
      const pct = num(qPct.getAttribute("data-lmt-pct")) / 100;
      const sd = pendingLimitPos.side === "long" ? 1 : -1;
      const val = m * (1 + sd * pct);
      if (Number.isFinite(val) && val > 0) $("limitPxInput").value = String(Number(val.toPrecision(7)));
      return;
    }

    const cat = e.target.closest("#radarCatTabs .cat-tab");
    if (cat) {
      radarCat = cat.getAttribute("data-cat") || "all";
      $("radarCatTabs").querySelectorAll(".cat-tab").forEach((b) => b.classList.toggle("on", b === cat));
      buildTabs();
      renderTicks();
      renderTrends();
      return;
    }

    const b = e.target.closest("[data-s]"); if (b) return pick(b.dataset.s);
    const t = e.target.closest("[data-t]"); if (t) { activeTf = t.dataset.t; buildTabs(); loadCandles(true).then(overlay).catch(() => {}); }
  });

  if ($("btnCloseAll")) $("btnCloseAll").addEventListener("click", openCloseAllModal);
  if ($("btnConfirmCloseAll")) $("btnConfirmCloseAll").addEventListener("click", execCloseAll);
  if ($("btnConfirmLimit")) $("btnConfirmLimit").addEventListener("click", execLimitClose);
  if ($("btnSaveApiSetup")) {
    $("btnSaveApiSetup").addEventListener("click", async () => {
      const b = ($("apiBaseInput").value || "").trim().replace(/\/+$/, "");
      const p = ($("apiPinInput").value || "").trim();
      if (b) localStorage.setItem("pk8_api_base", b); else localStorage.removeItem("pk8_api_base");
      if (p) localStorage.setItem("pk8_api_pin", p); else localStorage.removeItem("pk8_api_pin");
      hideModal("apiSetupModal");
      toast(b ? "已保存引擎接口：" + b : "已清除自定义引擎接口");
      const fn = pendingActionAfterApiSetup;
      pendingActionAfterApiSetup = null;
      if (b && fn) { try { await fn(); } catch (err) { toast("请求失败：" + err.message); } }
    });
  }

  // 桌面端专属交互
  if (isDesktop) {
    if ($("btnMonitor")) {
      $("btnMonitor").addEventListener("click", async () => {
        try {
          const d = await postControl("/api/toggle_monitor", {});
          if (d) toast(d.monitoring ? "24H 自动监控已运行" : "已暂停 24H 自动监控");
          await slow();
        } catch (err) { toast("切换失败：" + err.message); }
      });
    }
    if ($("btnScanNow")) {
      $("btnScanNow").addEventListener("click", async () => {
        try {
          await postControl("/api/scan_now", {});
          toast("已触发全市场 45 标的即时扫描");
          setTimeout(() => loadCandles(true).then(overlay).catch(() => {}), 1500);
        } catch (err) { toast("扫描失败：" + err.message); }
      });
    }
    if ($("btnRefreshNews")) {
      $("btnRefreshNews").addEventListener("click", async () => {
        try {
          await fetch("/api/news?force=1");
          toast("正在后台刷新并翻译最新快讯…");
          setTimeout(slow, 2500);
        } catch (_) {}
      });
    }
    if ($("btnLan")) {
      $("btnLan").addEventListener("click", async () => {
        const url = (snap && snap.lanUrl) || location.href;
        try { await navigator.clipboard.writeText(url); toast("已复制手机看盘地址：" + url); }
        catch (_) { toast("手机看盘地址：" + url); }
      });
    }
    if ($("btnSettings")) {
      $("btnSettings").addEventListener("click", () => {
        if (snap && snap.config) {
          const c = snap.config;
          $("cfgMargin").value = Math.round(c.marginPct || 25);
          $("cfgMarginVal").textContent = Math.round(c.marginPct || 25) + "%";
          $("cfgLev").value = Math.round(c.maxLeverage || 100);
          $("cfgLevVal").textContent = Math.round(c.maxLeverage || 100) + "x";
          $("cfgCore").checked = c.enableCore !== false;
          $("cfgExt").checked = c.enableExt !== false;
          $("cfgStock").checked = c.enableStock !== false;
          $("cfgMode").value = c.tradeMode || "paper";
        }
        showModal("settingsModal");
      });
    }
    if ($("cfgMargin")) $("cfgMargin").addEventListener("input", (e) => { $("cfgMarginVal").textContent = e.target.value + "%"; });
    if ($("cfgLev")) $("cfgLev").addEventListener("input", (e) => { $("cfgLevVal").textContent = e.target.value + "x"; });
    if ($("btnSaveSettings")) {
      $("btnSaveSettings").addEventListener("click", async () => {
        try {
          await postControl("/api/config", {
            marginPct: Number($("cfgMargin").value),
            maxLeverage: Number($("cfgLev").value),
            enableCore: $("cfgCore").checked,
            enableExt: $("cfgExt").checked,
            enableStock: $("cfgStock").checked,
            tradeMode: $("cfgMode").value,
          });
          hideModal("settingsModal");
          toast("策略配置已保存并立即生效");
          await slow();
        } catch (err) { toast("保存失败：" + err.message); }
      });
    }
  }

  function renderAI() {
    const a = snap.ai || {};
    const ds = snap.decisions || [];
    const actions = {open:"开仓", close:"平仓", hold:"观望 / 持有", cancel:"取消挂单"};
    const statuses = {opened:"已开仓", closed:"已平仓", pending:"等待入场", recorded:"已记录", rejected:"风控拒绝", cancelled:"已取消", expired:"已过期"};
    const side = d => d.side === "long" ? " 多" : d.side === "short" ? " 空" : "";
    const action = d => (actions[d.action] || d.action || "—") + side(d);
    const price = v => v == null || v === "" ? "—" : px(v);
    const time = ms => ms ? new Date(ms).toLocaleString("zh-CN", {hour12:false,timeZone:"Asia/Shanghai"}) : "—";
    $("aiLatestTime").textContent = a.lastSuccessMs ? time(a.lastSuccessMs) : "—";
    let latest = "";
    if (a.error) latest += '<div class="ai-error">决策异常：' + esc(a.error) + '</div>';
    if (a.running) latest += '<div class="muted ai-running">Fly 正在分析 20 个币、股票永续和商品永续…</div>';
    if (a.waiting && a.lastSuccessMs) latest += '<div class="muted">Fly 尚未提交新决策；以下为上次决策。</div>';
    if (a.summary) latest += '<div class="ai-summary">' + esc(a.summary) + '</div>';
    latest += ds.slice(0,4).map(d => '<div class="news-item"><div class="news-meta"><div class="news-tags"><span class="n-cat">' + esc(d.symbol) + '</span><span class="' + (d.side==="long"?"up":d.side==="short"?"dn":"") + '">' + esc(action(d)) + '</span><span>' + esc(statuses[d.status] || d.status) + '</span></div><span class="mono">' + esc((d.time||"").slice(11)) + '</span></div><div class="news-zh">' + esc(d.reason) + '</div></div>').join("");
    $("aiLatest").innerHTML = latest || '<div class="empty">Fly 尚未决策</div>';
    $("aiStatus").textContent = "决策者：Fly · " + (a.waiting ? "尚未决策" : "最近决策 " + time(a.lastSuccessMs));
    const names = {volume:"成交量",breakout:"突破",momentum:"动量",accumulation:"吸筹",relativeStrength:"相对强度",liquidity:"流动性"};
    const ps = a.perspectives || {};
    $("aiPerspectives").innerHTML = Object.entries(names).map(([k,n]) => '<div class="ai-perspective"><b>' + n + '</b><div>' + esc(ps[k] || "—") + '</div></div>').join("");
    const pending = snap.pending || [];
    $("aiPending").innerHTML = pending.length ? '<div class="ai-pending"><b>Fly 待入场挂单</b> ' + pending.map(o => '<button class="btn-mini" data-s="' + esc(o.symbol) + '">' + esc(o.symbol + (o.side==="long"?" 多 ":" 空 ") + px(o.entry) + " · 止损 " + px(o.sl) + " · 止盈 " + px(o.tp)) + '</button>').join(" ") + '</div>' : "";
    $("pendingCount").textContent = pending.length;
    $("sidePending").innerHTML = pending.map(o => '<button class="pending-item" data-s="' + esc(o.symbol) + '" title="' + esc(o.reason || "") + '"><div class="pending-top"><b class="' + (o.side==="long"?"up":"dn") + '">' + esc(o.symbol) + (o.side==="long"?" · 做多":" · 做空") + '</b><span class="muted">' + esc(o.leverage || 15) + 'x · 限价</span></div><div class="pending-prices"><span>入场<b>' + px(o.entry) + '</b></span><span>止损<b>' + px(o.sl) + '</b></span><span>止盈<b>' + px(o.tp) + '</b></span></div></button>').join("") || '<div class="empty">暂无待入场挂单</div>';
    $("aiDecisions").innerHTML = ds.map(d => '<tr><td>' + esc(d.time) + '</td><td>' + esc(d.symbol) + '</td><td class="' + (d.side==="long"?"up":d.side==="short"?"dn":"") + '">' + esc(action(d)) + '</td><td>' + price(d.fill || d.entry) + '</td><td>' + price(d.sl) + '</td><td>' + price(d.tp) + '</td><td>' + esc(statuses[d.status] || d.status) + '<div class="muted">' + esc(d.result || "") + '</div></td><td class="ai-reason">' + esc(d.reason) + '</td></tr>').join("") || '<tr><td colspan="8" class="empty">Fly 尚未决策</td></tr>';
  }

  if (!isDesktop) {
    if ($("btnRefreshNews")) $("btnRefreshNews").addEventListener("click", async () => { await slow(); toast("已刷新中文快讯"); });
    if ($("btnLan")) $("btnLan").addEventListener("click", async () => {
      const url = "https://zx32001494-stack.github.io/-/pk8/";
      try { await navigator.clipboard.writeText(url); toast("已复制看板地址"); } catch (_) { toast(url); }
    });
    if ($("btnSettings")) $("btnSettings").addEventListener("click", () => {
      $("pk8Settings").innerHTML = $("btBox").innerHTML;
      showModal("settingsModal");
    });
    if ($("btnScanNow")) $("btnScanNow").addEventListener("click", async () => {
      try { if (await postControl("/api/scan_now", {})) toast("已刷新行情，等待 Fly 决策"); }
      catch (err) { toast(err.message); }
    });
  }

  let localComparison = null;
  function renderComparison() {
    if (!snap || !$("comparisonGrid")) return;
    const c = isLoopbackHost() ? (localComparison || snap.comparison) : snap.comparison;
    const g = snap.global || {};
    const fl = (snap.open || []).reduce((a,p) => a + uplOf(p),0);
    const eq = num(g.base) + num(g.realized) + fl;
    const peak = Math.max(num(g.peak) || num(g.base),eq);
    const current = {id:8,name:"八号",ok:true,equity:eq,base:num(g.base),net:eq-num(g.base),
      returnPct:g.base?(eq/num(g.base)-1)*100:0,maxDdPct:Math.max(num(g.maxDd)||0,peak?(peak-eq)/peak:0)*100,
      currentDdPct:peak?(peak-eq)/peak*100:0,fees:g.fees,updatedAtMs:snap.generatedAtMs,openCount:(snap.open||[]).length};
    const rows = c && Array.isArray(c.bots) ? c.bots.slice() : [[1,"一号"],[2,"二号"],[3,"三号"],[5,"五号"],[6,"六号"],[7,"七号AI"]].map(([id,name])=>({id,name,ok:false}));
    rows.push(current);
    const tm = ms => ms ? new Date(ms).toLocaleTimeString("zh-CN",{hour12:false,timeZone:"Asia/Shanghai"}) : "—";
    $("comparisonTime").textContent = c ? "更新 " + tm(c.generatedAtMs) : "等待对比数据";
    $("comparisonGrid").innerHTML = rows.map(b => {
      const isCurrent=b.id===8;
      const tag=isCurrent?'<small>当前</small>':b.ok?'<small>持仓 '+esc(b.openCount ?? 0)+'</small>':'';
      let body;
      if(!b.ok) body='<div class="empty">暂无数据</div>';
      else {
        const stale=!b.updatedAtMs || Date.now()-b.updatedAtMs>10*60*1000;
        body='<div class="compare-equity">'+fmt(b.equity)+'<small>U</small></div>'+
          '<div class="compare-line"><span>扣费净盈亏</span><b class="'+cls(b.net)+'">'+sg(b.net)+' U</b></div>'+
          '<div class="compare-line"><span>收益率</span><b class="'+cls(b.returnPct)+'">'+sg(b.returnPct)+'%</b></div>'+
          '<div class="compare-line"><span>最大回撤</span><b>'+fmt(b.maxDdPct)+'%</b></div>'+
          '<div class="compare-line"><span>当前回撤</span><b>'+fmt(b.currentDdPct)+'%</b></div>'+
          '<div class="compare-line '+(stale?'compare-stale':'')+'"><span>'+(stale?'数据较旧':'更新时间')+'</span><b>'+tm(b.updatedAtMs)+'</b></div>';
      }
      const inner='<div class="compare-head"><span>'+esc(b.name)+'</span>'+tag+'</div>'+body;
      if(!isCurrent && b.link){
        const href="https://zx32001494-stack.github.io/-/"+b.link.replace("../","");
        return '<a class="compare-bot" href="'+esc(href)+'" target="_blank" rel="noopener noreferrer">'+inner+'</a>';
      }
      return '<div class="compare-bot'+(isCurrent?' current':'')+'">'+inner+'</div>';
    }).join("");
  }
  async function loadComparison(){
    if(!isLoopbackHost())return;
    try{localComparison=await getJSON(bust("comparison-live.json"));renderComparison();}catch(_){}
  }

  function renderLive() { renderHero(); updateTickPrices(); updateOpenLive(); renderMarquee(); renderComparison(); }
  function renderAll() { if (!snap) return; renderHero(); renderTicks(); renderOpen(); renderRegime(); renderTrends(); renderNews(); renderAI(); renderComparison(); }

  async function slow() {
    const s = await loadSnap();
    if (s) {
      const changed = !snap || s.generatedAtMs !== snap.generatedAtMs;
      const prevUni = universe().join(",");
      snap = s;
      if (Array.isArray(s.symbols) && s.symbols.length) SYM = s.symbols;
      for (const [k, v] of Object.entries(s.tickers || {})) {
        if (!wsOk || !Number.isFinite(prices[k]) || prices[k] === 0) { prices[k] = num(v.price); chg[k] = num(v.chg24h); }
      }
      $("snapAt").textContent = s.generatedAt || "—";
      if (universe().join(",") !== prevUni) { buildTabs(); syncSubs(); }
      if (changed) { renderAll(); renderTrades(); renderBT(); renderLogs(); overlay(); renderMarquee(); }
      else renderLive();
    }
  }

  loadComparison();
  setInterval(loadComparison,5000);
  $("tickFind").addEventListener("input", () => { buildTabs(); renderTicks(); renderTrends(); });
  setInterval(() => { $("clock").textContent = new Date().toLocaleTimeString("zh-CN", { hour12: false, timeZone: "Asia/Shanghai" }) + " 北京"; }, 500);
  buildTabs(); ensureChart();
  loadCandles(true).catch(() => {});
  setInterval(() => loadCandles(false).catch(() => {}), 5000);
  connectWS();
  slow();
  setInterval(slow, cfg.snapMs || 10000);
  setInterval(pollPricesFallback, 4000);
  window.__N3 = { get snap() { return snap; }, prices, get wsOk() { return wsOk; }, uplOf, mode: cfg.mode || "online" };
})();
