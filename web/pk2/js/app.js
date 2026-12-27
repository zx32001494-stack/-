(() => {
  const cfg = window.PK2 || window.N3 || {};
  const OKX = "https://www.okx.com";
  const TF = ["1m", "5m", "15m", "1H", "4H"];
  const TFL = { "1m": "1分", "5m": "5分", "15m": "15分", "1H": "1小时", "4H": "4小时" };
  const REASON = { trail: "追踪止损", sl: "止损", time: "持仓超时" };
  // 看板展示币种固定，不跟账本快照里的交易币种池走（快照 symbols 目前只有 5 个）。不改引擎交易池。
  const DISPLAY_SYMS = ["BTC","ETH","SOL","BNB","XRP","DOGE","LINK","AVAX","ADA","LTC","UNI","ENA","SUI","FIL","PEPE","WLD","AAVE","ARB"];
  let SYM = DISPLAY_SYMS.slice();
  let snap = null, snapAt = 0, prices = {}, chg = {};
  let activeSym = "BTC", activeTf = "1H";
  let chart, series, markersApi = null, lines = [], lastCandleKey = "", lastEq = null, candleGen = 0;
  const $ = (id) => document.getElementById(id);
  const num = (x) => Number(x);
  const fmt = (n, d = 2) => (Number.isFinite(num(n)) ? num(n).toFixed(d) : "—");
  const sg = (n, d = 2) => (Number.isFinite(num(n)) ? (num(n) >= 0 ? "+" : "") + num(n).toFixed(d) : "—");
  const cls = (n) => (num(n) > 0 ? "up" : num(n) < 0 ? "dn" : "");
  const px = (n) => { n = num(n); if (!Number.isFinite(n)) return "—"; const a = Math.abs(n);
    if (a >= 1000) return n.toFixed(1);
    if (a >= 100) return n.toFixed(2);
    if (a >= 1) return n.toFixed(4);
    if (a >= 0.0001) return n.toFixed(6);
    if (a === 0) return "0";
    return n.toPrecision(4);
  };
  const bjt = (ms, full = true) => ms ? new Date(ms).toLocaleString("zh-CN", { hour12: false, timeZone: "Asia/Shanghai",
    year: full ? "numeric" : undefined, month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: full ? "2-digit" : undefined }).replace(/\//g, "-") : "—";
  const bjFromSec = (t) => new Date((typeof t === "number" ? t : 0) * 1000).toLocaleString("zh-CN", { hour12: false, timeZone: "Asia/Shanghai", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" }).replace(/\//g, "-");
  const bust = (u) => u + (u.includes("?") ? "&" : "?") + "t=" + Date.now();

  async function getJSON(u, opt) { const r = await fetch(u, { cache: "no-store", ...(opt || {}) }); if (!r.ok) throw new Error(r.status); return r.json(); }

  // ---- ledger snapshot: local engine first, then GitHub branch (raw, then contents API) ----
  let ghGate = 0;
  async function loadSnap() {
    const tries = [];
    for (const u of (cfg.localURLs || [])) tries.push(() => getJSON(bust(u)));
    if (cfg.rawURL) tries.push(() => getJSON(bust(cfg.rawURL)));
    if (cfg.contentsURL) tries.push(async () => {
      if (Date.now() < ghGate) throw new Error("gate");
      ghGate = Date.now() + 60000;
      const r = await fetch(bust(cfg.contentsURL), { cache: "no-store", headers: { Accept: "application/vnd.github.raw" } });
      if (!r.ok) { ghGate = Date.now() + 600000; throw new Error(r.status); }
      return r.json();
    });
    let best = null;
    for (const f of tries) {
      try { const j = await f(); if (j && j.global && (!best || (j.generatedAtMs || 0) > (best.generatedAtMs || 0))) best = j; if (best && (cfg.localURLs || []).length && Date.now() - best.generatedAtMs < 15000) break; } catch (_) {}
    }
    return best;
  }

  // ---- live market: browser connects straight to OKX public WebSocket; REST only as fallback ----
  const WS_URLS = ["wss://ws.okx.com:8443/ws/v5/public", "wss://ws.okx.com/ws/v5/public"];
  const REST_URL = OKX + "/api/v5/market/tickers?instType=SWAP";
  const priceTs = {}, priceSrc = {};
  let ws = null, wsIndex = 0, subscribed = {}, reconnectTimer = null, backoff = 1000;
  let lastWsMsg = 0, lastWsTick = 0, lastRest = 0, pingAt = 0, openedAt = 0, lastPing = Date.now();
  let restBusy = false, restTimer = null, restFailures = 0;
  const startedAt = Date.now();
  let wsTicks = 0, wsLat = null, pingSentAt = 0, prevPx = {};
  let liveRenderTimer = null, liveDirty = false;

  function wantedSyms() {
    const set = new Set(SYM);
    if (snap) {
      (snap.open || []).forEach((p) => { if (p && p.symbol && DISPLAY_SYMS.indexOf(p.symbol) >= 0) set.add(p.symbol); });
    }
    if (activeSym) set.add(activeSym);
    return [...set].filter(Boolean);
  }
  function wantedInsts() { return wantedSyms().map((s) => s + "-USDT-SWAP"); }

  function wsHealthy() {
    return !!ws && ws.readyState === 1 && lastWsTick > 0 && Date.now() - lastWsTick < 15000;
  }
  function setStatus() {
    let label = "正在连接 OKX…", on = false, state = "warn";
    if (wsHealthy()) { label = "LIVE · OKX 实时直连"; on = true; state = "ok"; }
    else if (lastRest && Date.now() - lastRest < 10000) { label = "OKX 轮询行情 · 3 秒"; on = true; state = "warn"; }
    else if (!ws || ws.readyState !== 1) {
      if (reconnectTimer || restFailures) label = "行情重连中…";
    }
    const ledger = snap && snap.generatedAt ? " · 账本 " + String(snap.generatedAt).slice(11) : (snap ? "" : " · 账本连接中");
    const el = $("liveLabel");
    if (el && el.textContent !== label + ledger) el.textContent = label + ledger;
    const box = $("liveBox");
    if (box) { box.classList.remove("warn", "bad"); if (state !== "ok") box.classList.add(state); }
    const dot = $("liveDot");
    if (dot) dot.classList.toggle("on", on);
    const tele = $("wsTele");
    if (tele) tele.textContent = (wsLat != null ? wsLat + " ms" : "— ms") + " · " + wsTicks + " 笔";
    const sa = $("snapAt");
    if (sa) sa.textContent = snap && snap.generatedAt ? snap.generatedAt : "—";
  }

  function scheduleLiveRender() {
    liveDirty = true;
    if (liveRenderTimer) return;
    liveRenderTimer = setTimeout(() => {
      liveRenderTimer = null;
      if (!liveDirty) return;
      liveDirty = false;
      applyLiveToCandle();
      renderAll();
    }, 120);
  }

  function ingest(x, source) {
    if (!x || !x.instId || !String(x.instId).endsWith("-USDT-SWAP")) return false;
    const s = String(x.instId).replace("-USDT-SWAP", "");
    if (!wantedSyms().includes(s)) return false;
    const last = num(x.last);
    if (!(last > 0)) return false;
    const ts = num(x.ts) || Date.now();
    if (source === "ws") lastWsTick = Date.now();
    // Never let an older quote (REST fallback, or a stale snapshot seed) roll a newer live price back.
    if (priceTs[s] && ts < priceTs[s]) return false;
    if (source === "rest" && priceSrc[s] === "ws" && priceTs[s] && Date.now() - priceTs[s] < 15000 && wsHealthy()) return false;
    const o = num(x.sodUtc8 || x.open24h);
    prices[s] = last;
    if (o > 0) chg[s] = last / o - 1;
    priceTs[s] = ts;
    priceSrc[s] = source;
    if (source === "ws") { wsTicks++; const d = Date.now() - ts; if (ts > 1e12 && d > -5000 && d < 60000) wsLat = Math.max(1, Math.round(d)); }
    scheduleLiveRender();
    return true;
  }

  function seedFromSnap(s) {
    const tk = (s && s.tickers) || {};
    Object.keys(tk).forEach((sym) => {
      if (prices[sym] != null) return;
      const x = tk[sym] || {};
      const p = num(x.price);
      if (p > 0) { prices[sym] = p; if (x.chg24h != null) chg[sym] = num(x.chg24h); priceSrc[sym] = "snap"; }
    });
    ((s && s.open) || []).forEach((p) => {
      if (prices[p.symbol] == null && num(p.mark) > 0) { prices[p.symbol] = num(p.mark); priceSrc[p.symbol] = "snap"; }
    });
  }

  function syncSubs() {
    if (!ws || ws.readyState !== 1) return;
    const want = wantedInsts();
    const add = want.filter((id) => !subscribed[id]);
    const del = Object.keys(subscribed).filter((id) => want.indexOf(id) < 0);
    try {
      if (add.length) {
        ws.send(JSON.stringify({ op: "subscribe", args: add.map((id) => ({ channel: "tickers", instId: id })) }));
        add.forEach((id) => { subscribed[id] = true; });
      }
      if (del.length) {
        ws.send(JSON.stringify({ op: "unsubscribe", args: del.map((id) => ({ channel: "tickers", instId: id })) }));
        del.forEach((id) => { delete subscribed[id]; });
      }
    } catch (_) { dropWS(ws); }
  }

  function dropWS(sock) {
    if (!sock || sock !== ws) return;
    const received = lastWsTick > 0 && lastWsTick >= openedAt;
    ws = null; subscribed = {}; pingAt = 0; lastWsTick = 0;
    try { sock.onopen = sock.onmessage = sock.onerror = sock.onclose = null; sock.close(); } catch (_) {}
    if (!received) wsIndex = (wsIndex + 1) % WS_URLS.length;
    if (!reconnectTimer) {
      const delay = backoff;
      backoff = Math.min(backoff * 2, 15000);
      reconnectTimer = setTimeout(() => { reconnectTimer = null; connectWS(); }, delay);
    }
    startFallback();
    setStatus();
  }

  function connectWS() {
    if (ws) return;
    let sock;
    try { sock = new WebSocket(WS_URLS[wsIndex]); }
    catch (_) {
      wsIndex = (wsIndex + 1) % WS_URLS.length;
      startFallback();
      if (!reconnectTimer) reconnectTimer = setTimeout(() => { reconnectTimer = null; connectWS(); }, 2000);
      setStatus(); return;
    }
    ws = sock; openedAt = Date.now(); lastWsMsg = Date.now(); lastWsTick = 0; pingAt = 0; subscribed = {};
    sock.onopen = () => { if (sock !== ws) return; lastWsMsg = Date.now(); syncSubs(); };
    sock.onmessage = (ev) => {
      if (sock !== ws) return;
      lastWsMsg = Date.now();
      if (ev.data === "pong") { pingAt = 0; if (pingSentAt) wsLat = Math.max(1, Math.round(performance.now() - pingSentAt)); return; }
      let m;
      try { m = JSON.parse(ev.data); } catch (_) { return; }
      if (!m) return;
      if (m.event === "error") { dropWS(sock); return; }
      if (m.arg && m.arg.channel === "tickers" && Array.isArray(m.data)) {
        m.data.forEach((x) => ingest(x, "ws"));
        if (wsHealthy()) { backoff = 1000; stopFallback(); }
        setStatus();
      }
    };
    sock.onerror = () => dropWS(sock);
    sock.onclose = () => dropWS(sock);
  }

  function startFallback() {
    if (restTimer || wsHealthy()) return;
    pollRest();
    restTimer = setInterval(pollRest, 3000);
  }
  function stopFallback() {
    if (restTimer) { clearInterval(restTimer); restTimer = null; }
  }
  async function pollRest() {
    if (wsHealthy()) { stopFallback(); return; }
    if (restBusy) return;
    restBusy = true;
    try {
      const j = await getJSON(REST_URL);
      if (!j || String(j.code) !== "0" || !Array.isArray(j.data)) throw new Error("OKX REST error");
      let count = 0;
      j.data.forEach((x) => { if (ingest(x, "rest")) count++; });
      if (!count && !Object.keys(prices).length) throw new Error("OKX REST empty");
      lastRest = Date.now(); restFailures = 0;
    } catch (_) { restFailures++; }
    finally { restBusy = false; setStatus(); }
  }
  function heartbeat() {
    const now = Date.now();
    if (ws) {
      if (ws.readyState === 0 && now - openedAt > 6000) dropWS(ws);
      else if (ws.readyState === 1) {
        if ((pingAt && now - pingAt > 8000) || now - lastWsMsg > 30000 || (now - openedAt > 15000 && (!lastWsTick || now - lastWsTick > 30000))) dropWS(ws);
        else if (!pingAt && now - lastPing >= 15000) {
          try { pingSentAt = performance.now(); ws.send("ping"); pingAt = now; lastPing = now; } catch (_) { dropWS(ws); }
        }
      }
    }
    if (!wsHealthy() && now - startedAt >= 1500) startFallback();
    setStatus();
  }

  function uplOf(p) { const m = prices[p.symbol] || p.mark || p.entry; const sd = p.side === "long" ? 1 : -1; return sd * (m - p.entry) / p.entry * p.notional; }

  // ---- chart ----
  function ensureChart() {
    if (chart) return;
    const el = $("tv");
    chart = LightweightCharts.createChart(el, {
      layout: { background: { type: "solid", color: "rgba(0,0,0,0)" }, textColor: "#8fb3d6", fontSize: 12 },
      grid: { vertLines: { color: "rgba(0,229,255,.055)" }, horzLines: { color: "rgba(0,229,255,.055)" } },
      rightPriceScale: { borderColor: "rgba(62,224,255,.2)" },
      timeScale: { borderColor: "rgba(62,224,255,.2)", timeVisible: true, secondsVisible: false, tickMarkFormatter: (t, type) => { const s = bjFromSec(t); return type >= 3 ? s.slice(-5) : s.slice(0, 5); } },
      localization: { timeFormatter: (t) => bjFromSec(t) },
      crosshair: { mode: 0, vertLine: { color: "rgba(0,229,255,.55)", width: 1, style: 3, labelBackgroundColor: "#0a2a44" }, horzLine: { color: "rgba(0,229,255,.55)", width: 1, style: 3, labelBackgroundColor: "#0a2a44" } },
    });
    series = chart.addSeries(LightweightCharts.CandlestickSeries, { upColor: "#00f5a0", downColor: "#ff3b7f", borderUpColor: "#00f5a0", borderDownColor: "#ff3b7f", wickUpColor: "#00f5a0", wickDownColor: "#ff3b7f" });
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
    if (LightweightCharts.createSeriesMarkers) markersApi = LightweightCharts.createSeriesMarkers(series, []);
    new ResizeObserver(() => chart.applyOptions({ width: el.clientWidth, height: el.clientHeight })).observe(el);
  }
  const toBar = (c) => ({ time: Math.floor(num(c[0]) / 1000), open: num(c[1]), high: num(c[2]), low: num(c[3]), close: num(c[4]) });
  const TFSEC = { "1m": 60, "5m": 300, "15m": 900, "1H": 3600, "4H": 14400 };
  let lastBar = null, lastBarKey = "";
  function legendText(sym, tf, b) {
    return sym + "-USDT-SWAP · " + TFL[tf] + " · 开 " + px(b.open) + " 高 " + px(b.high) + " 低 " + px(b.low) + " 收 " + px(b.close) + (wsHealthy() ? " · OKX 实时直连" : " · OKX 公共行情");
  }
  function applyLiveToCandle() {
    if (!series || !lastBar || lastBarKey !== activeSym + activeTf) return;
    const p = num(prices[activeSym]);
    if (!(p > 0)) return;
    const sec = TFSEC[activeTf] || 3600;
    const bucket = Math.floor(Date.now() / 1000 / sec) * sec;
    let b;
    if (bucket > lastBar.time) b = { time: bucket, open: lastBar.close, high: Math.max(lastBar.close, p), low: Math.min(lastBar.close, p), close: p };
    else b = { time: lastBar.time, open: lastBar.open, high: Math.max(lastBar.high, p), low: Math.min(lastBar.low, p), close: p };
    try { series.update(b); lastBar = b; } catch (_) { return; }
    $("legend").textContent = legendText(activeSym, activeTf, b);
  }
  function resetChartView() {
    // 手动拖过价格轴后 autoScale 会关掉，换币时必须重新打开，否则新币价格落在旧刻度外，图是空的
    try { series.priceScale().applyOptions({ autoScale: true }); } catch (_) {}
    try { chart.priceScale("right").applyOptions({ autoScale: true }); } catch (_) {}
    try { chart.timeScale().fitContent(); } catch (_) {}
  }
  async function loadCandles(full) {
    ensureChart();
    const gen = ++candleGen;
    const sym = activeSym, tf = activeTf;
    const key = sym + tf;
    const inst = sym + "-USDT-SWAP";
    const j = await getJSON(OKX + "/api/v5/market/candles?instId=" + inst + "&bar=" + tf + "&limit=" + (full || key !== lastCandleKey ? 300 : 3));
    if (gen !== candleGen || sym !== activeSym || tf !== activeTf) return;
    const rows = (j.data || []).map(toBar).reverse();
    const switched = full || key !== lastCandleKey;
    if (switched) {
      lines.forEach((x) => { try { series.removePriceLine(x); } catch (_) {} }); lines = [];
      series.setData(rows);
      lastCandleKey = key;
      resetChartView();
    } else rows.forEach((b) => { try { series.update(b); } catch (_) {} });
    const l = rows[rows.length - 1];
    if (l) {
      if (!lastBar || lastBarKey !== key || l.time >= lastBar.time) lastBar = { ...l };
      lastBarKey = key;
      $("legend").textContent = legendText(sym, tf, lastBar);
      if ($("chartSym")) $("chartSym").textContent = sym + "-USDT-SWAP · " + TFL[tf];
      applyLiveToCandle();
    }
  }
  function overlay() {
    if (!series || !snap) return;
    lines.forEach((x) => { try { series.removePriceLine(x); } catch (_) {} }); lines = [];
    const add = (p, color, title, style = 2) => { if (Number.isFinite(num(p))) lines.push(series.createPriceLine({ price: num(p), color, lineWidth: 2, lineStyle: style, axisLabelVisible: true, title })); };
    const tr = (snap.trends || {})[activeSym] || {};
    const pill = $("trendPill");
    const hasTr = tr.trend != null || tr.label;
    pill.textContent = activeSym + " · " + (hasTr ? (tr.label || (tr.trend > 0 ? "4H多头" : tr.trend < 0 ? "4H空头" : "4H中性")) : "引擎未给方向") + rsiText(tr);
    pill.className = "trendpill " + (tr.trend > 0 ? "up" : tr.trend < 0 ? "dn" : "");
    const pos = (snap.open || []).find((p) => p.symbol === activeSym);
    if (pos) {
      add(pos.entry, "#00e5ff", "开仓 " + (pos.side === "long" ? "多" : "空"), 0);
      add(pos.sl, "#ff3b7f", pos.partialDone ? "追踪止损" : "止损");
      if (!pos.partialDone) add(pos.tp1 || pos.tp, "#00f5a0", "分批止盈 70%");
    } else if (tr.trend > 0) add(tr.rangeHi, "#ffc857", "多头突破触发");
    else if (tr.trend < 0) add(tr.rangeLo, "#ffc857", "空头跌破触发");
    const mk = [];
    const all = (snap.closed || []).concat(snap.open || []);
    for (const t of all.filter((x) => x.symbol === activeSym)) {
      const L = t.side === "long";
      if (t.openedAtMs) mk.push({ time: Math.floor(t.openedAtMs / 1000), position: L ? "belowBar" : "aboveBar", color: L ? "#00f5a0" : "#ff3b7f", shape: L ? "arrowUp" : "arrowDown", text: (L ? "开多 " : "开空 ") + px(t.entry) });
      if (t.closedAtMs) mk.push({ time: Math.floor(t.closedAtMs / 1000), position: L ? "aboveBar" : "belowBar", color: num(t.net) >= 0 ? "#00e5ff" : "#ffc857", shape: "circle", text: "平 " + px(t.exit) + " " + sg(t.net) });
    }
    // snap marker times to the bar grid of the active timeframe
    const sec = { "1m": 60, "5m": 300, "15m": 900, "1H": 3600, "4H": 14400 }[activeTf];
    mk.forEach((m) => (m.time = Math.floor(m.time / sec) * sec));
    mk.sort((a, b) => a.time - b.time);
    if (markersApi) markersApi.setMarkers(mk); else if (series.setMarkers) series.setMarkers(mk);
  }

  // ---- panels (三号量子指挥舱布局，数据全部来自二号账本快照) ----
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  function flash(el, up) { if (!el) return; el.classList.remove("flash-up", "flash-dn"); void el.offsetWidth; el.classList.add(up ? "flash-up" : "flash-dn"); }
  function markOf(p) { const m = prices[p.symbol]; return Number.isFinite(m) && m > 0 ? m : num(p.mark || p.entry); }
  function roiOf(p) { const mg = num(p.margin) || (num(p.notional) / Math.max(num(p.leverage) || 1, 1)); return mg > 0 ? uplOf(p) / mg * 100 : NaN; }
  // RSI：只用引擎真实给出的值。优先 rsi14（二号引擎字段），其次 rsi3；都没有就显示横杠，绝不填 50。
  function rsiOf(x) {
    if (!x) return null;
    if (x.rsi14 != null && Number.isFinite(num(x.rsi14))) return { v: num(x.rsi14), n: "RSI14" };
    if (x.rsi3 != null && Number.isFinite(num(x.rsi3))) return { v: num(x.rsi3), n: "RSI3" };
    return null;
  }
  function rsiText(x) { const r = rsiOf(x); return r ? " · " + r.n + " " + fmt(r.v, 0) : ""; }
  function hasTrend(x) { return !!x && (x.trend != null || !!x.label); }

  let eqHist = [];
  const EQKEY = "pk2_eqhist_n3style";
  function loadEqHist() {
    try {
      const hs = JSON.parse(localStorage.getItem(EQKEY) || "[]");
      if (Array.isArray(hs)) eqHist = hs.filter((h) => h && Number.isFinite(h.v) && Date.now() - h.t < 6 * 3600e3);
    } catch (_) {}
  }
  function pushEq(eq) {
    if (!Number.isFinite(eq)) return;
    const now = Date.now();
    const last = eqHist[eqHist.length - 1];
    if (last && now - last.t < 1500 && Math.abs(last.v - eq) < 1e-9) return;
    eqHist.push({ t: now, v: eq });
    if (eqHist.length > 240) eqHist.shift();
    try { localStorage.setItem(EQKEY, JSON.stringify(eqHist.slice(-240))); } catch (_) {}
  }
  function drawSpark(eq) {
    const line = $("sparkLine"), area = $("sparkArea"), dot = $("sparkDot");
    if (!line || !area) return;
    const pts = eqHist.map((h) => h.v);
    if (Number.isFinite(eq) && (!pts.length || pts[pts.length - 1] !== eq)) pts.push(eq);
    if (!pts.length) return;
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

  function renderTiles() {
    const g = snap.global || {};
    const fl = (snap.open || []).reduce((a, p) => a + uplOf(p), 0);
    const base = num(g.base) || 100;
    const eq = base + num(g.realized) + fl;
    const net = eq - base;
    const el = $("eq");
    el.innerHTML = fmt(eq) + "<small>U</small>";
    if (lastEq != null && Math.abs(eq - lastEq) > 1e-6) flash(el, eq > lastEq);
    lastEq = eq;
    pushEq(eq);
    drawSpark(eq);
    $("base").textContent = fmt(base, 0);
    const ret = (eq / base - 1) * 100;
    const re = $("ret"); re.textContent = sg(ret) + "%"; re.className = "mono " + cls(ret);
    const peak = Math.max(num(g.peak) || base, eq);
    $("peakHero").textContent = fmt(peak);
    $("eqSrc").textContent = wsHealthy() ? "WS 实时" : "行情";
    const ne = $("net"); ne.textContent = sg(net) + " U"; ne.className = "v mono " + cls(net);
    $("realized").textContent = sg(g.realized) + " U";
    const fe = $("floating"); fe.textContent = sg(fl, 3) + " U"; fe.className = "v mono " + cls(fl);
    $("openN").textContent = (snap.open || []).length;
    const cap = (snap.rules && snap.rules.max_pos) || 5;
    $("openCap").textContent = cap;
    const r2 = $("realized2"); r2.textContent = sg(g.realized) + " U"; r2.className = "v mono " + cls(g.realized);
    $("fees").textContent = fmt(g.fees, 3);
    const wr = num(g.winRatePct);
    const hasWr = !!g.closed && Number.isFinite(wr);
    $("wr").textContent = hasWr ? fmt(wr, 1) + "%" : "—";
    $("wrGauge").textContent = hasWr ? fmt(wr, 0) + "%" : "—";
    const arc = $("wrArc");
    if (arc) arc.setAttribute("stroke-dashoffset", (201.06 * (1 - (hasWr ? Math.max(0, Math.min(100, wr)) : 0) / 100)).toFixed(2));
    $("wl").textContent = (g.wins || 0) + " 胜 / " + (g.losses || 0) + " 负 · 共 " + (g.closed || 0) + " 笔";
    const ddPct = num(g.maxDd) * 100 || 0;
    $("dd").textContent = fmt(ddPct, 2) + "%";
    const ddb = $("ddBar"); if (ddb) ddb.style.width = Math.min(100, Math.max(0, ddPct)).toFixed(1) + "%";
    $("peak").textContent = fmt(num(g.peak) || peak);
    const mode = snap.tradeMode || (snap.api && snap.api.tradeMode) || "paper";
    const armed = snap.runtime && snap.runtime.strategyArmed;
    $("armedPill").textContent = armed ? "策略运行中 · " + (mode === "paper" ? "纸面" : mode) : "策略未启用";
    if ($("modeBadge")) $("modeBadge").textContent = mode === "live" ? "实盘" : mode === "demo" ? "模拟盘" : "纸面";
    document.title = "二号 · 权益 " + fmt(eq) + " U · 实时";
  }

  function renderTicks() {
    const openMap = {};
    (snap.open || []).forEach((p) => (openMap[p.symbol] = p));
    const q = (($("tickFind") && $("tickFind").value) || "").trim().toUpperCase();
    const syms = SYM.filter((s) => !q || s.indexOf(q) >= 0);
    const trAll = snap.trends || {};
    $("tickers").innerHTML = syms.map((s) => {
      const p = prices[s], c = chg[s];
      const op = openMap[s];
      const tr = trAll[s];
      const tb = hasTrend(tr) ? (tr.trend > 0 ? '<span class="tb up">▲ 4H 多</span>' : tr.trend < 0 ? '<span class="tb dn">▼ 4H 空</span>' : '<span class="tb">◆ 4H 中性</span>') : '<span class="tb">— 未判定</span>';
      const tc = hasTrend(tr) ? (tr.trend > 0 ? " tu" : tr.trend < 0 ? " tdn" : "") : "";
      return '<div class="tk' + (s === activeSym ? " on" : "") + tc + '" data-s="' + esc(s) + '"><div class="sy"><b>' + esc(s) + "</b>" + tb + '</div><div class="pr" data-px="' + esc(s) + '">' + px(p) + '</div><div class="cg ' + cls(c) + '">' + (Number.isFinite(c) ? sg(c * 100) + "%" : "—") + "</div>" + (op ? '<span class="pos ' + (op.side === "long" ? "up" : "dn") + '">' + (op.side === "long" ? "多" : "空") + "</span>" : "") + "</div>";
    }).join("") || '<div class="empty">没有匹配的合约</div>';
    if ($("tickN")) $("tickN").textContent = " · " + syms.length + " / " + SYM.length + " 个合约";
    if ($("tickSrc")) $("tickSrc").textContent = wsHealthy() ? " · OKX 实时直连" : " · 轮询";
  }

  function roiBar(r, p) {
    const v = Number.isFinite(r) ? r : 0;
    const w = Math.min(50, Math.abs(v) / 100 * 50);
    const pos = v >= 0;
    return '<div class="roibar" data-roibar><i class="' + (pos ? "up" : "dn") + '" style="' + (pos ? "left:50%;" : "right:50%;") + "width:" + w.toFixed(1) + '%"></i></div>' +
      '<div class="roilab"><span>止损 ' + px(p.sl) + "</span><span>收益率 " + (Number.isFinite(r) ? sg(r) + "%" : "—") + "</span><span>" + (p.partialDone ? "追踪中" : "止盈 " + px(p.tp1 || p.tp)) + "</span></div>";
  }
  function renderOpen() {
    const list = snap.open || [];
    const cap = (snap.rules && snap.rules.max_pos) || 5;
    $("openCount").textContent = list.length + " / " + cap;
    if ($("posSrc")) $("posSrc").textContent = wsHealthy() ? " · 标记价实时" : "";
    if (!list.length) { $("openList").innerHTML = '<div class="empty">当前空仓 · 等待 4H 顺势下的 1H 信号</div>'; return; }
    $("openList").innerHTML = list.map((p) => {
      const L = p.side === "long";
      const u = uplOf(p), r = roiOf(p);
      return '<div class="pos ' + (L ? "L" : "S") + '" data-s="' + esc(p.symbol) + '" data-id="' + esc(p.id) + '">' +
        '<div class="r1"><div><span class="sym">' + esc(p.symbol) + '</span><span class="sidebadge ' + (L ? "up" : "dn") + '">' + (L ? "做多" : "做空") + '</span><span class="levbadge">' + fmt(p.leverage, 0) + "x</span>" +
        (p.partialDone ? '<span class="sidebadge" style="color:#3ee0ff">已分批·追踪</span>' : "") +
        '</div><div class="pnl ' + cls(u) + '" data-upl>' + sg(u, 3) + " U</div></div>" +
        '<div class="grid"><div>开仓价<b>' + px(p.entry) + '</b></div><div>实时标记价<b data-mark>' + px(markOf(p)) + '</b></div><div>收益率<b data-roi class="' + cls(r) + '">' + (Number.isFinite(r) ? sg(r) + "%" : "—") + "</b></div>" +
        "<div>" + (p.partialDone ? "追踪止损" : "止损") + "<b>" + px(p.sl) + "</b></div><div>分批止盈<b>" + (p.partialDone ? "已成交" : px(p.tp1 || p.tp)) + "</b></div><div>名义/保证金<b>" + fmt(p.notional, 1) + " / " + fmt(p.margin, 1) + "</b></div></div>" +
        roiBar(r, p) +
        '<div class="roilab"><span>开仓 ' + esc(p.openedAt || bjt(p.openedAtMs)) + '</span><span class="muted">' + esc(p.reason || "") + "</span></div></div>";
    }).join("");
  }

  function renderRegime() {
    const tr = snap.trends || {};
    const judged = SYM.filter((s) => hasTrend(tr[s]));
    let up = 0, dn = 0, flat = 0;
    judged.forEach((s) => { const t = tr[s].trend; if (t > 0) up++; else if (t < 0) dn++; else flat++; });
    let dom = "—";
    if (judged.length) dom = up > dn && up >= flat ? "4H 多头为主" : dn > up && dn >= flat ? "4H 空头为主" : "震荡 / 分歧";
    $("regimeDom").textContent = dom;
    const chips = [["4H 多头", up], ["4H 空头", dn], ["4H 中性", flat], ["引擎未判定", SYM.length - judged.length]];
    $("regimeCounts").innerHTML = chips.map(([k, v]) => '<div class="chip">' + k + "<b>" + v + "</b></div>").join("");
  }

  function renderTrends() {
    const tr = snap.trends || {};
    $("trendList").innerHTML = SYM.map((s) => {
      const t = tr[s];
      let d = '<span class="muted">—</span>', st = '<span class="muted">引擎未给方向</span>';
      if (hasTrend(t)) {
        d = t.trend > 0 ? '<span class="up">▲ 多</span>' : t.trend < 0 ? '<span class="dn">▼ 空</span>' : "<span>◆ 中性</span>";
        st = esc(t.label || "");
        if (t.hasSignal) st += ' · <span class="up">有信号</span>';
        const r = rsiOf(t);
        st += ' · <span class="mono">' + (r ? r.n + " " + fmt(r.v, 0) : "RSI —") + "</span>";
      }
      return '<div class="tr" data-s="' + esc(s) + '"><b>' + esc(s) + '</b><span class="st">' + st + "</span><span>" + d + "</span></div>";
    }).join("");
  }

  function renderTrades() {
    const rows = (snap.open || []).map((p) => ({ ...p, _live: true })).concat(snap.closed || []);
    $("tradesBody").innerHTML = rows.slice(0, 120).map((t) => {
      const net = t._live ? uplOf(t) : num(t.net);
      const hold = ((t._live ? Date.now() : t.closedAtMs) - t.openedAtMs) / 3600000;
      return "<tr" + (t._live ? ' class="live"' : "") + "><td>" + esc(t.symbol) + '</td><td class="' + (t.side === "long" ? "up" : "dn") + '">' + (t.side === "long" ? "多" : "空") + '</td><td class="mono">' + esc(t.openedAt || bjt(t.openedAtMs)) + '</td><td class="mono">' + px(t.entry) +
        '</td><td class="mono">' + (t._live ? "持仓中" : esc(t.closedAt || bjt(t.closedAtMs))) + '</td><td class="mono">' + (t._live ? "现价 " + px(prices[t.symbol]) : px(t.exit)) + '</td><td class="mono ' + cls(net) + '">' + sg(net, 3) + "</td><td>" + (t._live ? (t.partialDone ? "已分批·追踪中" : "持仓中") : esc(REASON[t.closeReason] || t.closeReason || "—")) + '</td><td class="mono">' + fmt(hold, 1) + " 小时</td></tr>";
    }).join("") || '<tr><td colspan="9" class="muted">还没有成交 · 策略只在信号出现时开仓</td></tr>';
  }

  function renderBT() {
    const b = snap.backtest || {};
    const f = b.fee010 || {};
    const names = { OOS_60D: "样本外 60 天", VAL_60D: "验证 60 天", LAST_7D: "最近 7 天", LAST_1D: "最近 1 天" };
    let h = '<div class="muted" style="margin-bottom:6px">' + esc(b.strategy || "") + (b.oosWindow ? "<br>样本外窗口 " + esc(b.oosWindow) : "") + " · 扣费后</div>";
    const keys = Object.keys(names).filter((k) => f[k]);
    if (keys.length) {
      h += "<table><tr><th>窗口</th><th>笔数</th><th>胜率</th><th>净利U</th><th>日均U</th><th>回撤</th></tr>" + keys.map((k) => { const x = f[k];
        return "<tr><td>" + names[k] + '</td><td class="mono">' + (x.trades != null ? x.trades : "—") + '</td><td class="mono">' + (x.wrPct != null ? x.wrPct + "%" : "—") + '</td><td class="mono ' + cls(x.net) + '">' + sg(x.net) + '</td><td class="mono ' + cls(x.daily) + '">' + sg(x.daily) + '</td><td class="mono">' + (x.ddPct != null ? x.ddPct + "%" : "—") + "</td></tr>"; }).join("") + "</table>";
    } else h += '<div class="empty">暂无回测摘要</div>';
    $("btBox").innerHTML = h;
  }
  function renderLogs() { $("logs").innerHTML = (snap.logs || []).slice().reverse().map((l) => '<div><span class="muted" style="margin:0 6px 0 0">' + esc(l.t || "") + "</span>" + esc(l.msg || "") + "</div>").join("") || '<div class="empty">暂无日志</div>'; }

  let mqKey = "";
  function renderMarquee() {
    const track = $("mqTrack"); if (!track) return;
    const syms = SYM;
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
      track.querySelectorAll('[data-mqp="' + s + '"]').forEach((pe) => { if (pe.textContent !== v) pe.textContent = v; });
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

  function buildTabs() {
    $("symtabs").innerHTML = SYM.map((s) => '<button data-s="' + s + '" class="' + (s === activeSym ? "on" : "") + '">' + s + "</button>").join("");
    $("tftabs").innerHTML = TF.map((t) => '<button data-t="' + t + '" class="' + (t === activeTf ? "on" : "") + '">' + TFL[t] + "</button>").join("");
  }
  function pick(s) { if (!s || s === activeSym) return; activeSym = s; buildTabs(); renderTicks(); syncSubs(); loadCandles(true).then(overlay).catch(() => {}); }
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-s]"); if (b) return pick(b.dataset.s);
    const t = e.target.closest("[data-t]"); if (t) { activeTf = t.dataset.t; buildTabs(); loadCandles(true).then(overlay).catch(() => {}); }
  });

  function renderAll() { if (!snap) return; renderTiles(); renderTicks(); renderOpen(); renderRegime(); renderTrends(); renderTrades(); renderMarquee(); }
  function tickClock() {
    $("clock").textContent = new Date().toLocaleTimeString("zh-CN", { hour12: false, timeZone: "Asia/Shanghai" });
  }
  async function refreshCandles() {
    try { await loadCandles(false); } catch (_) {}
  }
  async function slow() {
    const s = await loadSnap();
    if (s) {
      const changed = !snap || s.generatedAtMs !== snap.generatedAtMs;
      snap = s; snapAt = Date.now();
      const prevSyms = SYM.join(",");
      SYM = DISPLAY_SYMS.slice();
      // 只展示指定币种，不把股票永续或其它持仓币加进行情栏
      ((s.open) || []).forEach((p) => { if (p && p.symbol && DISPLAY_SYMS.indexOf(p.symbol) >= 0 && SYM.indexOf(p.symbol) < 0) SYM.push(p.symbol); });
      if (SYM.join(",") !== prevSyms) buildTabs();
      seedFromSnap(s);
      syncSubs();
      if (changed) { renderBT(); renderLogs(); overlay(); renderAll(); }
      else renderAll();
    }
    setStatus();
  }
  if ($("tickFind")) $("tickFind").addEventListener("input", () => renderTicks());
  loadEqHist();
  buildTabs(); ensureChart();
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

  loadCandles(true).catch(() => {});
  tickClock();
  setInterval(tickClock, 1000);
  slow();
  connectWS();
  refreshCandles();
  setInterval(refreshCandles, 15000);
  setInterval(slow, cfg.snapMs || 10000);
  setInterval(heartbeat, 1000);
  window.addEventListener("online", () => {
    if (!ws) { if (reconnectTimer) { clearTimeout(reconnectTimer); reconnectTimer = null; } connectWS(); }
    slow();
  });
  document.addEventListener("visibilitychange", () => { if (!document.hidden) { heartbeat(); slow(); } });
})();
