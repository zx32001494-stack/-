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
    let label = "正在连接 OKX…", on = false;
    if (wsHealthy()) { label = "OKX 实时直连"; on = true; }
    else if (lastRest && Date.now() - lastRest < 10000) { label = "OKX 轮询行情 · 3 秒"; on = true; }
    else if (!ws || ws.readyState !== 1) {
      if (reconnectTimer || restFailures) label = "行情重连中…";
    }
    const ledger = snap && snap.generatedAt ? " · 账本 " + String(snap.generatedAt).slice(11) : (snap ? "" : " · 账本连接中");
    const el = $("liveLabel");
    if (el && el.textContent !== label + ledger) el.textContent = label + ledger;
    const dot = $("liveDot");
    if (dot) dot.classList.toggle("on", on);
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
      if (ev.data === "pong") { pingAt = 0; return; }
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
          try { ws.send("ping"); pingAt = now; lastPing = now; } catch (_) { dropWS(ws); }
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
      layout: { background: { type: "solid", color: "#070f1a" }, textColor: "#9fb6d0", fontSize: 12 },
      grid: { vertLines: { color: "rgba(56,189,248,.07)" }, horzLines: { color: "rgba(56,189,248,.07)" } },
      rightPriceScale: { borderColor: "rgba(56,189,248,.2)" },
      timeScale: { borderColor: "rgba(56,189,248,.2)", timeVisible: true, secondsVisible: false, tickMarkFormatter: (t, type) => { const s = bjFromSec(t); return type >= 3 ? s.slice(-5) : s.slice(0, 5); } },
      localization: { timeFormatter: (t) => bjFromSec(t) }, crosshair: { mode: 0 },
    });
    series = chart.addSeries(LightweightCharts.CandlestickSeries, { upColor: "#34d399", downColor: "#fb7185", borderUpColor: "#34d399", borderDownColor: "#fb7185", wickUpColor: "#34d399", wickDownColor: "#fb7185" });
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
      applyLiveToCandle();
    }
  }
  function overlay() {
    if (!series || !snap) return;
    lines.forEach((x) => { try { series.removePriceLine(x); } catch (_) {} }); lines = [];
    const add = (p, color, title, style = 2) => { if (Number.isFinite(num(p))) lines.push(series.createPriceLine({ price: num(p), color, lineWidth: 2, lineStyle: style, axisLabelVisible: true, title })); };
    const tr = (snap.trends || {})[activeSym] || {};
    const pill = $("trendPill");
    pill.textContent = activeSym + " · " + (tr.label || "—") + (tr.rsi3 != null ? " · RSI3 " + fmt(tr.rsi3, 0) : "");
    pill.className = "trendpill " + (tr.trend > 0 ? "up" : tr.trend < 0 ? "dn" : "");
    const pos = (snap.open || []).find((p) => p.symbol === activeSym);
    if (pos) {
      add(pos.entry, "#38bdf8", "开仓 " + (pos.side === "long" ? "多" : "空"), 0);
      add(pos.sl, "#fb7185", pos.partialDone ? "追踪止损" : "止损");
      if (!pos.partialDone) add(pos.tp1 || pos.tp, "#34d399", "分批止盈 70%");
    } else if (tr.trend > 0) add(tr.rangeHi, "#fbbf24", "多头突破触发");
    else if (tr.trend < 0) add(tr.rangeLo, "#fbbf24", "空头跌破触发");
    const mk = [];
    const all = (snap.closed || []).concat(snap.open || []);
    for (const t of all.filter((x) => x.symbol === activeSym)) {
      const L = t.side === "long";
      if (t.openedAtMs) mk.push({ time: Math.floor(t.openedAtMs / 1000), position: L ? "belowBar" : "aboveBar", color: L ? "#34d399" : "#fb7185", shape: L ? "arrowUp" : "arrowDown", text: (L ? "开多 " : "开空 ") + px(t.entry) });
      if (t.closedAtMs) mk.push({ time: Math.floor(t.closedAtMs / 1000), position: L ? "aboveBar" : "belowBar", color: num(t.net) >= 0 ? "#22d3ee" : "#fbbf24", shape: "circle", text: "平 " + px(t.exit) + " " + sg(t.net) });
    }
    // snap marker times to the bar grid of the active timeframe
    const sec = { "1m": 60, "5m": 300, "15m": 900, "1H": 3600, "4H": 14400 }[activeTf];
    mk.forEach((m) => (m.time = Math.floor(m.time / sec) * sec));
    mk.sort((a, b) => a.time - b.time);
    if (markersApi) markersApi.setMarkers(mk); else if (series.setMarkers) series.setMarkers(mk);
  }

  // ---- panels ----
  function renderTiles() {
    const g = snap.global || {};
    const fl = (snap.open || []).reduce((a, p) => a + uplOf(p), 0);
    const eq = g.base + g.realized + fl;
    const el = $("eq"); el.textContent = fmt(eq);
    if (lastEq != null && eq !== lastEq) { el.parentElement.classList.remove("flash-up", "flash-dn"); void el.offsetWidth; el.parentElement.classList.add(eq > lastEq ? "flash-up" : "flash-dn"); }
    lastEq = eq;
    $("base").textContent = fmt(g.base, 0);
    const liveNet = eq - g.base;
    $("ret").innerHTML = '<span class="' + cls(eq - g.base) + '">' + sg((eq / g.base - 1) * 100) + '%</span> · 净利 <span class="' + cls(liveNet) + '">' + sg(liveNet) + ' U</span>';
    $("realized").textContent = sg(g.realized); $("realized").className = "tile-v mono " + cls(g.realized);
    $("fees").textContent = fmt(g.fees);
    $("floating").textContent = sg(fl, 3); $("floating").className = "tile-v mono " + cls(fl);
    $("openN").textContent = (snap.open || []).length;
    const cap = (snap.rules && snap.rules.max_pos) || 5;
    if ($("openCap")) $("openCap").textContent = cap;
    $("wr").textContent = g.closed ? fmt(g.winRatePct, 1) + "%" : "—";
    $("wl").textContent = (g.wins || 0) + " 胜 / " + (g.losses || 0) + " 负 · 共 " + (g.closed || 0) + " 笔";
    $("dd").textContent = fmt((g.maxDd || 0) * 100, 2) + "%"; $("peak").textContent = fmt(g.peak);
    $("armedPill").textContent = snap.runtime && snap.runtime.strategyArmed ? "策略运行中 · 纸面" : "策略未启用";
    { const api = snap.api || {}; const mode = snap.tradeMode || api.tradeMode || "paper";
      const ML = { paper: "纸面 paper", demo: "欧易模拟盘 demo", live: "欧易实盘 live" };
      if ($("modePill")) $("modePill").textContent = "模式 " + (ML[mode] || mode);
      if ($("apiPill")) $("apiPill").textContent = "API " + (api.apiStatus || "未配置");
      if ($("modeBadge")) $("modeBadge").textContent = mode === "live" ? "实盘" : mode === "demo" ? "模拟盘" : "纸面";
      if (snap.runtime && snap.runtime.strategyArmed && $("armedPill")) $("armedPill").textContent = "策略运行中 · " + (mode === "paper" ? "纸面" : mode); }
  }
  function renderTicks() {
    const box = $("tickers");
    const top = box.scrollTop;
    const q = (($("tickFind") && $("tickFind").value) || "").trim().toUpperCase();
    const list = SYM.filter((s) => !q || s.indexOf(q) >= 0);
    if ($("tickN")) $("tickN").textContent = q ? (list.length + " / " + SYM.length) : (SYM.length + " 个合约");
    box.innerHTML = list.map((s) => {
      const ch = chg[s] || 0;
      return '<div class="tick ' + (s === activeSym ? "on" : "") + '" data-s="' + s + '"><div class="tick-top"><span class="s">' + s + '</span><span class="c mono ' + cls(ch) + '">' + sg(ch * 100) + '%</span></div><div class="p mono">' + px(prices[s]) + "</div></div>";
    }).join("") || '<div class="tick-empty muted">没有匹配的合约</div>';
    box.scrollTop = top;
  }
  function renderOpen() {
    const list = snap.open || [];
    $("openCount").textContent = list.length + " / " + ((snap.rules && snap.rules.max_pos) || 5);
    $("openList").innerHTML = list.length ? list.map((p) => {
      const u = uplOf(p), m = prices[p.symbol] || p.mark;
      return '<div class="pos"><div class="row hd"><b>' + p.symbol + " · " + (p.side === "long" ? '<span class="up">做多</span>' : '<span class="dn">做空</span>') + '</b><span class="mono ' + cls(u) + '">' + sg(u, 3) + " U</span></div>" +
        '<div class="row"><span class="k">开仓时间</span><span class="mono">' + bjt(p.openedAtMs) + "</span></div>" +
        '<div class="row"><span class="k">开仓点位</span><span class="mono">' + px(p.entry) + "</span></div>" +
        '<div class="row"><span class="k">现价</span><span class="mono">' + px(m) + "</span></div>" +
        '<div class="row"><span class="k">' + (p.partialDone ? "追踪止损" : "止损") + '</span><span class="mono dn">' + px(p.sl) + "</span></div>" +
        '<div class="row"><span class="k">分批止盈 70%</span><span class="mono up">' + (p.partialDone ? "已成交" : px(p.tp1 || p.tp)) + "</span></div>" +
        '<div class="row"><span class="k">名义 / 保证金</span><span class="mono">' + fmt(p.notional) + " / " + fmt(p.margin) + " U · " + fmt(p.leverage, 0) + "x · 全仓</span></div></div>";
    }).join("") : '<div class="muted" style="padding:8px">暂无持仓 · 等待 4H 顺势下的 1H 突破信号</div>';
  }
  function renderTrends() {
    const tr = snap.trends || {};
    $("trendList").innerHTML = SYM.map((s) => {
      const x = tr[s] || {}; const c = x.trend > 0 ? "up" : x.trend < 0 ? "dn" : "";
      const r = Number.isFinite(num(x.rsi3)) ? num(x.rsi3) : 50;
      const col = x.trend > 0 ? "#34d399" : x.trend < 0 ? "#fb7185" : "#64748b";
      const p = prices[s]; let dist = "";
      if (p && x.trend > 0 && x.rangeHi) dist = "距触发 " + sg((x.rangeHi / p - 1) * 100) + "%";
      if (p && x.trend < 0 && x.rangeLo) dist = "距触发 " + sg((x.rangeLo / p - 1) * 100) + "%";
      return '<div class="trenditem" data-s="' + s + '"><b>' + s + '</b><div><div class="' + c + '">' + (x.label || "—") + ' <span class="muted">' + dist + '</span></div><div class="bar"><i style="width:' + r + "%;background:" + col + '"></i></div></div><span class="mono muted">RSI3 ' + fmt(r, 0) + "</span></div>";
    }).join("");
  }
  function renderTrades() {
    const rows = (snap.open || []).map((p) => ({ ...p, _live: true })).concat(snap.closed || []);
    $("tradesBody").innerHTML = rows.slice(0, 120).map((t) => {
      const net = t._live ? uplOf(t) : num(t.net);
      const hold = ((t._live ? Date.now() : t.closedAtMs) - t.openedAtMs) / 3600000;
      return "<tr" + (t._live ? ' class="live"' : "") + "><td>" + t.symbol + '</td><td class="' + (t.side === "long" ? "up" : "dn") + '">' + (t.side === "long" ? "多" : "空") + '</td><td class="mono">' + bjt(t.openedAtMs) + '</td><td class="mono">' + px(t.entry) +
        '</td><td class="mono">' + (t._live ? "持仓中" : bjt(t.closedAtMs)) + '</td><td class="mono">' + (t._live ? "现价 " + px(prices[t.symbol]) : px(t.exit)) + '</td><td class="mono ' + cls(net) + '">' + sg(net, 3) + "</td><td>" + (t._live ? (t.partialDone ? "已分批·追踪中" : "持仓中") : (REASON[t.closeReason] || t.closeReason || "—")) + '</td><td class="mono">' + fmt(hold, 1) + "h</td></tr>";
    }).join("") || '<tr><td colspan="9" class="muted">还没有成交 · 策略只在信号出现时开仓</td></tr>';
  }
  function renderBT() {
    const b = snap.backtest || {}; const w = b["窗口"] || {}; const u = b["未用数据合计"] || {};
    const order = [["IS", "样本内"], ["VAL", "验证"], ["WF1", "样本外1"], ["WF2", "样本外2"], ["WF3", "样本外3"], ["WF4", "样本外4"], ["FRESH", "最新"]];
    $("btBox").innerHTML = '<div class="muted" style="margin-bottom:6px">' + (b["名称"] || "") + "<br>" + (b["费用"] || "") + "</div><table><tr><th>窗口</th><th>日期</th><th>笔数</th><th>胜率</th><th>净利U</th><th>回撤</th></tr>" +
      order.map(([k, n]) => { const x = w[k]; if (!x) return ""; return "<tr><td>" + n + '</td><td class="mono">' + x.from + " ~ " + x.to + '</td><td class="mono">' + x.n + '</td><td class="mono">' + x.wr + '%</td><td class="mono ' + cls(x.net) + '">' + sg(x.net) + '</td><td class="mono">' + x.dd + "%</td></tr>"; }).join("") +
      '<tr><td><b>未用合计</b></td><td>2026-01-01 ~ 2026-12-12</td><td class="mono"><b>' + (u.n || "—") + '</b></td><td class="mono"><b>' + (u.wr || "—") + '%</b></td><td class="mono up"><b>' + sg(u.net) + '</b></td><td class="mono">' + (u.maxdd || "—") + "%</td></tr></table>";
  }
  function renderLogs() { $("logs").innerHTML = (snap.logs || []).map((l) => "<div>" + l.t + "  " + l.msg + "</div>").join(""); }
  function buildTabs() {
    $("symtabs").innerHTML = SYM.map((s) => '<button data-s="' + s + '" class="' + (s === activeSym ? "on" : "") + '">' + s + "</button>").join("");
    $("tftabs").innerHTML = TF.map((t) => '<button data-t="' + t + '" class="' + (t === activeTf ? "on" : "") + '">' + TFL[t] + "</button>").join("");
  }
  function pick(s) { if (!s || s === activeSym) return; activeSym = s; buildTabs(); renderTicks(); syncSubs(); loadCandles(true).then(overlay).catch(() => {}); }
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-s]"); if (b) return pick(b.dataset.s);
    const t = e.target.closest("[data-t]"); if (t) { activeTf = t.dataset.t; buildTabs(); loadCandles(true).then(overlay).catch(() => {}); }
  });

  function renderAll() { if (!snap) return; renderTiles(); renderTicks(); renderOpen(); renderTrends(); renderTrades(); }
  function tickClock() {
    $("clock").textContent = new Date().toLocaleTimeString("zh-CN", { hour12: false, timeZone: "Asia/Shanghai" }) + " 北京";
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
  buildTabs(); ensureChart();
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
