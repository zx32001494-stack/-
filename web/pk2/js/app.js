(() => {
  const cfg = window.PK2 || {};
  const SYM = ["BTC", "ETH", "SOL", "BNB", "XRP"];
  let chart, series, priceSeries = [];
  let snap = null;
  let activeSym = "ETH";
  let activeTf = "1m";
  let chartSeq = 0;
  const TF_LABEL = { "1m": "1 分钟", "5m": "5 分钟", "15m": "15 分钟", "30m": "30 分钟", "1H": "1 小时", "4H": "4 小时" };
  let apiGate = 0;

  const $ = (id) => document.getElementById(id);
  const fmt = (n, d = 2) => (Number.isFinite(n) ? Number(n).toFixed(d) : "—");
  const fmtPx = (n) => {
    if (!Number.isFinite(n)) return "—";
    if (n >= 1000) return n.toFixed(1);
    if (n >= 100) return n.toFixed(2);
    if (n >= 1) return n.toFixed(3);
    return n.toFixed(5);
  };
  const pct = (n) => (Number.isFinite(n) ? `${n >= 0 ? "+" : ""}${(n * 100).toFixed(2)}%` : "—");
  const signed = (n, d = 2) => (Number.isFinite(n) ? `${n >= 0 ? "+" : ""}${n.toFixed(d)}` : "—");

  function bjClock() {
    const t = new Date();
    // page may be anywhere; show Asia/Shanghai
    $("clock").textContent = t.toLocaleTimeString("zh-CN", { hour12: false, timeZone: "Asia/Shanghai" });
  }

  function bust(url) {
    const join = url.includes("?") ? "&" : "?";
    return `${url}${join}t=${Date.now()}`;
  }

  async function fetchJson(url, opts = {}) {
    const res = await fetch(bust(url), { cache: "no-store", ...opts });
    if (!res.ok) throw new Error(String(res.status));
    return res.json();
  }

  async function fetchContents(url) {
    if (!url || Date.now() < apiGate) return null;
    apiGate = Date.now() + 70000;
    const res = await fetch(bust(url), {
      cache: "no-store",
      headers: { Accept: "application/vnd.github.raw" },
    });
    if (res.status === 403 || res.status === 429) {
      apiGate = Date.now() + 15 * 60 * 1000;
      return null;
    }
    if (!res.ok) return null;
    const text = await res.text();
    const body = JSON.parse(text);
    if (body && (body.generatedAt || body.global)) return body;
    if (body && body.encoding === "base64" && body.content) {
      const bin = atob(String(body.content).replace(/\s/g, ""));
      const bytes = Uint8Array.from(bin, (c) => c.charCodeAt(0));
      return JSON.parse(new TextDecoder().decode(bytes));
    }
    return null;
  }

  function newer(a, b) {
    if (!a) return b;
    if (!b) return a;
    const am = Number(a.generatedAtMs) || 0;
    const bm = Number(b.generatedAtMs) || 0;
    if (am !== bm) return am > bm ? a : b;
    return String(a.generatedAt || "") >= String(b.generatedAt || "") ? a : b;
  }

  async function loadSnap() {
    let raw = null;
    let contents = null;
    try {
      raw = await fetchJson(cfg.snapshotURL || "");
    } catch (_) {}
    try {
      contents = await fetchContents(cfg.contentsURL || "");
    } catch (_) {}
    const best = newer(raw, contents);
    if (!best) throw new Error("no snap");
    return best;
  }


  function bjFromUnix(time) {
    const sec = typeof time === "number" ? time : (time && time.timestamp) || 0;
    return new Date(sec * 1000).toLocaleTimeString("zh-CN", {
      hour12: false,
      timeZone: "Asia/Shanghai",
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  function ensureChart() {
    if (chart) return;
    const el = $("tv");
    chart = LightweightCharts.createChart(el, {
      layout: {
        background: { type: "solid", color: "#0b0618" },
        textColor: "#c4b5fd",
        fontSize: 12,
      },
      grid: {
        vertLines: { color: "rgba(168,85,247,0.12)" },
        horzLines: { color: "rgba(62,224,255,0.08)" },
      },
      rightPriceScale: { borderColor: "rgba(255,255,255,0.06)" },
      timeScale: {
        borderColor: "rgba(255,255,255,0.06)",
        timeVisible: true,
        secondsVisible: false,
        tickMarkFormatter: (time) => bjFromUnix(time),
      },
      localization: {
        timeFormatter: (time) => bjFromUnix(time),
      },
      crosshair: { mode: 0 },
    });
    series = chart.addSeries(LightweightCharts.CandlestickSeries, {
      upColor: "#34f5c5",
      downColor: "#ff4d8d",
      borderUpColor: "#34f5c5",
      borderDownColor: "#ff4d8d",
      wickUpColor: "#34f5c5",
      wickDownColor: "#ff4d8d",
    });
    const ro = new ResizeObserver(() => {
      chart.applyOptions({ width: el.clientWidth, height: el.clientHeight });
    });
    ro.observe(el);
    chart.applyOptions({ width: el.clientWidth, height: el.clientHeight });
  }

  function clearPriceLines() {
    priceSeries.forEach((l) => {
      try { series.removePriceLine(l); } catch (_) {}
    });
    priceSeries = [];
  }

  function setCandles(rows) {
    ensureChart();
    const data = (rows || []).map((b) => ({
      time: Math.floor((b.t || b.ts) / 1000),
      open: b.o,
      high: b.h,
      low: b.l,
      close: b.c,
    }));
    // Lightweight Charts wants unique ascending times
    const uniq = [];
    const seen = new Set();
    for (const d of data) {
      if (seen.has(d.time)) continue;
      seen.add(d.time);
      uniq.push(d);
    }
    series.setData(uniq.filter((d) => Number.isFinite(d.time) && d.time > 1577836800));
    if (uniq.length) chart.timeScale().fitContent();
  }

  function setChartTitle() {
    $("chartTitle").textContent = `${activeSym} · ${activeTf}`;
    $("chartSub").textContent = `入场 / 止损叠加 · ${TF_LABEL[activeTf] || activeTf}`;
  }

  async function loadOkxCandles(sym, tf) {
    const inst = `${sym}-USDT-SWAP`;
    const url = `https://www.okx.com/api/v5/market/candles?instId=${encodeURIComponent(inst)}&bar=${encodeURIComponent(tf)}&limit=300`;
    const res = await fetch(url, { cache: "no-store" });
    if (!res.ok) throw new Error(String(res.status));
    const body = await res.json();
    const rows = (body.data || []).map((c) => ({
      t: Number(c[0]),
      o: Number(c[1]),
      h: Number(c[2]),
      l: Number(c[3]),
      c: Number(c[4]),
    }));
    rows.reverse();
    return rows;
  }

  async function refreshChart() {
    const seq = ++chartSeq;
    setChartTitle();
    let rows = null;
    try {
      rows = await loadOkxCandles(activeSym, activeTf);
    } catch (_) {
      rows = null;
    }
    if (seq !== chartSeq) return;
    if ((!rows || !rows.length) && activeTf === "1m" && snap) {
      const pack = (snap.charts && snap.charts[activeSym]) || snap.chart;
      rows = pack && pack.candles;
    }
    if (rows && rows.length) setCandles(rows);
    if (snap) overlayPlans(snap.positions, snap.plans);
  }

  function overlayPlans(positions, plans) {
    clearPriceLines();
    const related = (positions || []).filter((p) => p.symbol === activeSym);
    const plan = (plans || []).find((p) => p.symbol === activeSym);
    const add = (price, color, title) => {
      if (!Number.isFinite(price)) return;
      const style = (LightweightCharts.LineStyle && LightweightCharts.LineStyle.Dashed) || 2;
      const line = series.createPriceLine({
        price,
        color,
        lineWidth: 1,
        lineStyle: style,
        axisLabelVisible: true,
        title,
      });
      priceSeries.push(line);
    };
    related.forEach((p) => {
      add(p.entry, "#67e8f9", "入场");
      add(p.sl, "#ff4d8d", "止损");
      if (p.tp1) add(p.tp1, "#3ddc97", "止盈");
    });
    if (!related.length && plan) {
      add(plan.entry, "#c084fc", "计划入场");
      add(plan.sl, "#ff4d8d", "计划止损");
    }
  }

  function renderQuotes(tickers) {
    SYM.forEach((s) => {
      const el = document.querySelector(`.q[data-sym="${s}"]`);
      if (!el) return;
      const t = (tickers || {})[s];
      const p = el.querySelector(".p");
      const c = el.querySelector(".c");
      if (!t) {
        p.textContent = "—";
        c.textContent = "—";
        return;
      }
      p.textContent = fmtPx(t.price);
      const ch = t.chg24h;
      c.textContent = pct(ch);
      c.className = `c mono ${ch >= 0 ? "up" : "dn"}`;
      el.classList.toggle("on", s === activeSym);
    });
  }

  function renderSignals(signals) {
    const box = $("signals");
    if (!signals || !signals.length) {
      box.innerHTML = `<div class="row muted">暂无信号</div>`;
      return;
    }
    box.innerHTML = signals
      .map((s, i) => {
        const tag =
          s.trend > 0 ? "long" : s.trend < 0 ? "short" : "flat";
        const lab = s.trend > 0 ? "多" : s.trend < 0 ? "空" : "震荡";
        return `<div class="row"><div class="idx n${(i % 5) + 1}">${i + 1}</div><div><div class="top"><b>${s.symbol}</b><span class="tag ${tag}">${lab}</span></div>
          <div class="muted">${s.note || ""} · ADX ${fmt(s.adx15, 1)} · ${fmtPx(s.price)}</div></div></div>`;
      })
      .join("");
  }

  function renderPositions(pos) {
    const box = $("positions");
    if (!pos || !pos.length) {
      box.innerHTML = `<div class="row muted">暂无持仓</div>`;
      return;
    }
    box.innerHTML = pos
      .map((p) => {
        const tag = p.side === "long" ? "long" : "short";
        const lab = p.side === "long" ? "多" : "空";
        const upl = Number(p.upl);
        return `<div class="row"><div class="top"><b>${p.symbol} · ${lab}</b><span class="${upl >= 0 ? "up" : "dn"} mono">${signed(upl)}</span></div>
          <div class="muted">入场 ${fmtPx(p.entry)} · 止损 ${fmtPx(p.sl)} · ${fmt(p.leverage, 1)}x · ${p.openedAt || ""}</div></div>`;
      })
      .join("");
  }

  function renderClosed(rows) {
    const box = $("closed");
    if (!rows || !rows.length) {
      box.innerHTML = `<div class="row muted">暂无平仓</div>`;
      return;
    }
    box.innerHTML = rows
      .slice(0, 12)
      .map((p) => {
        const net = Number(p.net);
        const lab = p.side === "long" ? "多" : "空";
        return `<div class="row"><div class="top"><b>${p.symbol} · ${lab}</b><span class="${net >= 0 ? "up" : "dn"} mono">${signed(net)}</span></div>
          <div class="muted">${p.reason || ""} · ${p.closedAt || ""} · 持仓 ${fmt(p.holdMin, 1)} 分</div></div>`;
      })
      .join("");
  }

  function renderPk(pk, g) {
    if (!pk) return;
    const s1 = pk.site1 || {};
    const s2 = pk.site2 || {};
    const b = pk.baseline || {};
    $("pkNote").textContent = pk.label || "纸面 PK · 比较开赛后新增净利（扣费后）";
    $("pkLeader").textContent = pk.leader || "—";
    const s1eq = s1.equity != null ? s1.equity : null;
    $("s1Eq").innerHTML = `${fmt(s1eq ?? Number(b.site1EquityAtStart), 2)} <small>U</small>`;
    $("s1Base").textContent = fmt(Number(b.site1EquityAtStart), 2);
    const d1 = s1.deltaFromStart;
    $("s1Delta").textContent = signed(d1);
    $("s1Delta").className = `mono ${d1 >= 0 ? "up" : "dn"}`;
    $("s1Pos").textContent = s1.ok === false ? "读取失败" : `${s1.openCount ?? "—"} / ${s1.closed ?? "—"}`;

    $("s2Eq").innerHTML = `${fmt(s2.equity ?? g.equity, 2)} <small>U</small>`;
    $("s2Base").textContent = fmt(Number(b.site2EquityAtStart ?? 40), 2);
    const d2 = s2.deltaFromStart ?? (g.equity - 40);
    $("s2Delta").textContent = signed(d2);
    $("s2Delta").className = `mono ${d2 >= 0 ? "up" : "dn"}`;
    $("s2Pos").textContent = `${s2.openCount ?? g.openCount ?? 0} / ${s2.closed ?? g.closed ?? 0}`;
  }


  function renderLogs(logs) {
    const box = $("logs");
    if (!box) return;
    if (!logs || !logs.length) {
      box.textContent = "暂无日志";
      return;
    }
    box.innerHTML = logs.slice(0, 18).map((l) => `<div>${l.t || ""}  ${l.msg || ""}</div>`).join("");
  }

  function renderEquityCurve(g, closed) {
    const cv = $("eqCurve");
    if (!cv) return;
    const dpr = window.devicePixelRatio || 1;
    const w = cv.clientWidth || 280;
    const h = cv.clientHeight || 150;
    cv.width = Math.floor(w * dpr);
    cv.height = Math.floor(h * dpr);
    const ctx = cv.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    const base = Number(g.base || 40);
    const pts = [base];
    const rows = (closed || []).slice().reverse();
    let eq = base;
    rows.forEach((c) => {
      eq += Number(c.net || 0);
      pts.push(eq);
    });
    if (Number.isFinite(Number(g.equity))) pts.push(Number(g.equity));
    const min = Math.min(...pts);
    const max = Math.max(...pts);
    const pad = (max - min) * 0.15 || 1;
    const lo = min - pad;
    const hi = max + pad;
    const x = (i) => 8 + (pts.length === 1 ? 0 : (i / (pts.length - 1)) * (w - 16));
    const y = (v) => 10 + (1 - (v - lo) / (hi - lo)) * (h - 20);
    ctx.strokeStyle = "rgba(168,85,247,.18)";
    ctx.lineWidth = 1;
    for (let i = 1; i < 4; i++) {
      const yy = (h / 4) * i;
      ctx.beginPath(); ctx.moveTo(0, yy); ctx.lineTo(w, yy); ctx.stroke();
    }
    ctx.beginPath();
    pts.forEach((v, i) => { if (i === 0) ctx.moveTo(x(i), y(v)); else ctx.lineTo(x(i), y(v)); });
    ctx.strokeStyle = "#c084fc";
    ctx.lineWidth = 2;
    ctx.shadowColor = "rgba(192,132,252,.8)";
    ctx.shadowBlur = 8;
    ctx.stroke();
    ctx.shadowBlur = 0;
    const last = pts[pts.length - 1];
    ctx.fillStyle = "#34f5c5";
    ctx.beginPath();
    ctx.arc(x(pts.length - 1), y(last), 3.5, 0, Math.PI * 2);
    ctx.fill();
  }

  function renderAll(data) {
    snap = data;
    const g = data.global || {};
    $("eq").textContent = fmt(g.equity, 2);
    $("pnl").textContent = `${signed(g.realized)} / ${signed(g.floating)}`;
    $("wr").textContent = `${g.closed ? (g.winRate * 100).toFixed(0) + "%" : "—"} / ${g.closed || 0}`;
    $("dd").textContent = `${fmt(g.peak, 2)} / ${(Number(g.maxDd || 0) * 100).toFixed(2)}%`;
    $("gen").textContent = `快照 ${data.generatedAt || "—"}（北京时间）`;
    $("rule").textContent = (data.strategy && data.strategy.summary) || $("rule").textContent;
    renderPk(data.pk, g);
    renderQuotes(data.tickers);
    renderSignals(data.signals);
    renderPositions(data.positions);
    renderClosed(data.closed);
    renderLogs(data.logs);
    renderEquityCurve(g, data.closed);
    const fl = Number(g.floating);
    if ($("floatTile")) {
      $("floatTile").textContent = signed(fl);
    }
    if ($("eqSide")) $("eqSide").textContent = fmt(g.equity, 2);
    $("liveDot").classList.add("on");
    $("liveLabel").textContent = data.booting ? "启动中" : "纸面同步";

    refreshChart();
  }

  async function tick() {
    try {
      const data = await loadSnap();
      renderAll(data);
    } catch (e) {
      $("liveDot").classList.remove("on");
      $("liveLabel").textContent = "等待快照";
    }
  }

  document.querySelectorAll(".q").forEach((el) => {
    el.addEventListener("click", () => {
      activeSym = el.getAttribute("data-sym");
      document.body.dataset.forceChart = "1";
      document.querySelectorAll(".sym-tabs button").forEach((b) => b.classList.toggle("on", b.dataset.sym === activeSym));
      document.querySelectorAll(".q").forEach((q) => q.classList.toggle("on", q.dataset.sym === activeSym));
      refreshChart();
    });
  });
  $("symTabs").addEventListener("click", (ev) => {
    const btn = ev.target.closest("button[data-sym]");
    if (!btn) return;
    activeSym = btn.dataset.sym;
    document.body.dataset.forceChart = "1";
    document.querySelectorAll(".sym-tabs button").forEach((b) => b.classList.toggle("on", b.dataset.sym === activeSym));
    document.querySelectorAll(".q").forEach((q) => q.classList.toggle("on", q.dataset.sym === activeSym));
    refreshChart();
  });

  const tfTabs = $("tfTabs");
  if (tfTabs) {
    tfTabs.addEventListener("click", (ev) => {
      const btn = ev.target.closest("button[data-tf]");
      if (!btn) return;
      activeTf = btn.dataset.tf;
      tfTabs.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.tf === activeTf));
      refreshChart();
    });
  }

  ensureChart();
  bjClock();
  setInterval(bjClock, 1000);
  tick();
  setInterval(tick, cfg.pollMs || 5000);
  setInterval(refreshChart, 15000);
})();
