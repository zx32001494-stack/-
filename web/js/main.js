import { loadSnapshot, post } from "./api.js";
import { fetchCandles, fetchSwapTickers, marketMode, modeLabel } from "./okxpublic.js";
import { esc, num, u, pct, pf, px, cls, pill, clock, odo, compactUsd } from "./fmt.js";
import { equityChart, spark, radar, progressBar } from "./charts.js";
import { tvKline } from "./tvkline.js";
import { findBox } from "./charts.js";
import { closeKey } from "./live.js";
import { watchQuotes, announce, isFresh } from "./quote.js";
import { rollLastBar } from "./live.js";

const ui = {
  view: location.hash.replace("#", "") || "single",
  ch: "ch00",
  tab: "closed",
  q: "",
  cycle: false,
  wallTab: {},
  closedCh: "all",
  outcome: "all",
  cq: "",
  shown: 48,
  sym: "BTC-USDT-SWAP",
  tf: "15m",
  fav: JSON.parse(localStorage.getItem("okx-fav") || "[]"),
  listTab: "all",
  sq: "",
  bottom: "pos",
  theme: localStorage.getItem("okx-theme") || "dark",
};
document.documentElement.dataset.theme = ui.theme;
if (!["single", "wall", "kline"].includes(ui.view)) ui.view = "single";

let snap = null;
const $ = (id) => document.getElementById(id);

function chBy(id) { return (snap?.channels || []).find((c) => c.id === id) || snap?.channels?.[0]; }

function applyView() {
  const m4 = $("m4");
  if (m4) m4.hidden = ((snap && snap.channels) || []).length < 2;
  $("view-single").hidden = ui.view !== "single";
  $("view-wall").hidden = ui.view !== "wall";
  $("view-kline").hidden = ui.view !== "kline";
  $("m1").classList.toggle("on", ui.view === "single");
  $("m4").classList.toggle("on", ui.view === "wall");
  $("m3").classList.toggle("on", ui.view === "kline");
  $("deck").style.display = ui.view === "kline" ? "none" : "";
  $("gkpi").style.display = ui.view === "kline" ? "none" : "";
  const ch100 = $("challenge100");
  if (ch100) ch100.style.display = ui.view === "kline" ? "none" : "";
}

function render() {
  if (!snap) {
    const live = $("live");
    if (live) { live.textContent = "快照"; live.classList.add("stale"); }
    if (ui.view === "kline") {
      applyView();
      renderKline();
    }
    return;
  }
  applyView();
  renderTickers();
  renderGlobal();
  renderChallenge();
  renderDeck();
  const age = Date.now() - (snap.generatedAtMs || 0);
  const live = $("live");
  if (snap.booting) { live.textContent = "启动"; live.classList.add("stale"); }
  else if (snap.runtime?.local && age < 120000) { live.textContent = snap.runtime.wsConnected ? "LIVE" : "PAPER"; live.classList.remove("stale"); }
  else { live.textContent = snap.runtime?.local ? "等待" : "快照"; live.classList.add("stale"); }
  const ret = $("ret");
  if (ret) {
    ret.textContent = pct(snap.global?.returnPct) + " (" + u(snap.global?.delta, 0) + " U)";
    ret.classList.toggle("red", (snap.global?.returnPct || 0) < 0);
  }
  if (ui.view !== "kline") renderClosed();
  if (ui.view === "single") renderSingle();
  if (ui.view === "wall") renderWall();
  if (ui.view === "kline") renderKline();
}

function renderTickers() {
  const box = $("tickers");
  const items = [["XAU", "XAU"], ["BTC", "BTC"], ["ETH", "ETH"], ["SOL", "SOL"]];
  box.innerHTML = items.map(([k, name]) => {
    const t = snap.tickers?.[k] || {};
    const id = "tk-" + k;
    const inst = esc(t.instId || "");
    return `<div class="ticker"><div class="sym">${name}</div><div class="row"><span class="mono" id="${id}" data-live="tk" data-inst="${inst}">${t.price ? "$" + px(t.price) : "—"}</span><span class="chip ${cls(t.chg24h)}" data-live="tkchg" data-inst="${inst}">${pct(t.chg24h)}</span></div></div>`;
  }).join("");
  items.forEach(([k]) => {
    const t = snap.tickers?.[k];
    if (t?.price) odo($("tk-" + k), "$" + px(t.price));
  });
}


function gateClass(g) {
  if (!g) return "unk";
  if (g.verified === false) return "unk";
  if (g.ok) return "ok";
  return "bad";
}

function holdText(sec) {
  const s = Math.max(0, Math.floor(Number(sec) || 0));
  const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
  if (d) return `${d}d${h}h${m}m`;
  if (h) return `${h}h${m}m`;
  return `${m}m${s % 60}s`;
}

setInterval(() => {
  document.querySelectorAll("[data-hold-from]").forEach((el) => {
    const t0 = Number(el.dataset.holdFrom);
    if (t0) el.textContent = holdText((Date.now() - t0) / 1000);
  });
}, 1000);

function renderChallenge() {
  const box = $("challenge100");
  if (!box) return;
  const c = snap && snap.challenge100;
  if (!c || ui.view === "kline") { box.hidden = true; return; }
  box.hidden = false;
  const eq = Number(c.equity);
  const eq0 = Number(c.equity0) || 100;
  const mult = Number(c.multiple) || (eq0 ? eq / eq0 : 0);
  const target = Number(c.target) || 10000;
  const eqEl = $("ch100-equity");
  if (eqEl) eqEl.innerHTML = `${num(eq, 2)}<span>U</span>`;
  if (eqEl) eqEl.dataset.ch100Eq = "1";
  const multEl = $("ch100-mult");
  if (multEl) multEl.textContent = `${mult.toFixed(2)}x  /  目标 100x`;
  const bar = $("ch100-bar");
  const mark = $("ch100-mark");
  const ratio = Math.max(eq, 1) / Math.max(eq0, 1);
  const logPct = Math.max(0, Math.min(100, (Math.log(Math.max(ratio, 1)) / Math.log(target / eq0)) * 100));
  if (bar) bar.style.width = logPct.toFixed(2) + "%";
  if (mark) mark.style.left = logPct.toFixed(2) + "%";
  const ticks = $("ch100-ticks");
  if (ticks && !ticks.dataset.ready) {
    const marks = [1, 2, 5, 10, 25, 50, 100];
    ticks.innerHTML = marks.map((m) => {
      const left = (Math.log(m) / Math.log(100)) * 100;
      const u = Math.round(eq0 * m);
      return `<span style="left:${left.toFixed(2)}%"><b>${m}x</b><i>${u}U</i></span>`;
    }).join("");
    ticks.dataset.ready = "1";
  }
  const wr = c.winRatePct == null ? "—" : (c.winRatePct + "%");
  const sub = $("ch100-sub");
  if (sub) {
    sub.textContent = `${c.marketLabel || "OKX 永续合约"} · 多空双向 · 纸面`;
  }
  const upd = $("ch100-updated");
  if (upd) upd.textContent = c.updatedAt ? `更新 ${c.updatedAt}` : "—";
  $("ch100-kpi").innerHTML = `
    <article class="kpi"><div class="k">扣费后净利</div><div class="v mono" data-ch100-net="1">${u(Number(c.realizedNet || 0) + Number(c.floatPnl || 0), 2)}</div><div class="s">已实现 ${u(c.realizedNet, 2)} · 浮盈 <span data-ch100-float="1">${u(c.floatPnl, 2)}</span></div></article>
    <article class="kpi"><div class="k">胜率 / 平仓</div><div class="v">${(c.trades || 0) ? (wr + " · " + c.trades + " 笔") : "尚未平仓"}</div><div class="s">${c.wins || 0} 胜 / ${c.losses || 0} 负 · 持仓 ${(c.openPositions || []).length}</div></article>
    <article class="kpi"><div class="k">峰值 / 回撤</div><div class="v mono">${num(c.peakEquity, 2)}</div><div class="s">回撤 ${num(c.maxDrawdownPct, 2)}%</div></article>`;
  const gn = c.gatesNote || {};
  $("ch100-gates-note").textContent = `跑路：${gn.rug || "—"}；捆绑：${gn.bundle || "—"}；大户：${gn.whale || "—"}；热度：${gn.heat || "—"}`;
  const cands = c.candidates || [];
  $("ch100-cands").innerHTML = cands.length ? cands.map((row) => {
    const g = row.gates || {};
    const gates = ["rug","bundle","whale","heat"].map((k) => {
      const label = ({rug:"跑路",bundle:"捆绑",whale:"大户",heat:"热度"})[k];
      const gg = g[k] || {};
      const st = gg.status || "—";
      return `<span class="gate ${gateClass(gg)}">${label}·${esc(st)}</span>`;
    }).join("");
    return `<div class="ch100-row"><div class="nm">${esc(row.symbol || row.name || "—")} <span class="sub">${esc(row.source || "")}</span></div>
      <div class="sub mono">价 ${row.price_usd != null ? Number(row.price_usd).toPrecision(4) : "—"} · 池 ${num(row.reserve_usd, 0)} · 1h量 ${num(row.vol_h1, 0)} · 买比 ${row.buy_ratio != null ? Number(row.buy_ratio).toFixed(2) : "—"}</div>
      <div class="gates">${gates}</div></div>`;
  }).join("") : `<div class="sub">暂无扫描结果（引擎启动后出现）</div>`;
  const opens = c.openPositions || [];
  const sideTxt = (p) => (String(p.side) === "short" || Number(p.side) < 0) ? `<span class="side-s">空</span>` : `<span class="side-l">多</span>`;
  const P = (v) => v == null || v === "" ? "—" : px(Number(v));
  const levTxt = (p) => p.leverage ? `${Number(p.leverage)}x` : "—";
  $("ch100-pos").innerHTML = opens.length ? `<div class="ch100-pos tbl-scroll"><table><thead><tr><th>合约</th><th>方向</th><th>杠杆</th><th>开仓点位</th><th>现价</th><th>止损(移动)</th><th>名义</th><th>扣费浮盈</th><th>开仓时间</th><th>持仓时间</th></tr></thead><tbody>${opens.map((p) => `<tr><td>${esc(p.symbol || "")}</td><td>${sideTxt(p)}</td><td class="mono">${levTxt(p)}</td><td class="mono">${P(p.entry)}</td><td class="mono" data-ch100-mark="${esc(p.instId || "")}">${P(p.mark)}</td><td class="mono">${P(p.sl)}</td><td class="mono">${num(p.notional, 2)}</td><td class="mono ${cls(p.unrealizedNet)}" data-ch100-upl="${esc(p.instId || "")}">${u(p.unrealizedNet, 2)}</td><td class="mono">${esc(p.openedAt || "")}</td><td class="mono" data-hold-from="${Number(p.openedAtMs) || ""}">${holdText(p.holdSec)}</td></tr>`).join("")}</tbody></table></div>` : `<div class="sub">无持仓（等待顺势信号，横盘不开）</div>`;
  const closed = c.closedTrades || [];
  $("ch100-closed").innerHTML = closed.length ? `<div class="ch100-closed-wrap tbl-scroll"><table><thead><tr><th>合约</th><th>方向</th><th>开仓点位</th><th>平仓点位</th><th>扣费净利</th><th>平仓原因</th><th>开仓时间</th><th>平仓时间</th><th>持仓时间</th></tr></thead><tbody>${closed.slice(0, 20).map((p) => `<tr><td>${esc(p.symbol || "")}</td><td>${sideTxt(p)}</td><td class="mono">${P(p.entry)}</td><td class="mono">${P(p.exit)}</td><td class="mono ${cls(p.pnlNet)}">${u(p.pnlNet, 2)}</td><td>${esc(p.why || "")}</td><td class="mono">${esc(p.openedAt || "")}</td><td class="mono">${esc(p.closedAt || "")}</td><td class="mono">${holdText(p.holdSec)}</td></tr>`).join("")}</tbody></table></div>` : `<div class="sub">已平仓 0 笔</div>`;
  const logs = (c.scanLog || []).slice(0, 6).map((x) => `${esc(x.t || "")} ${esc(x.msg || "")}`).join(" · ");
  $("ch100-log").textContent = logs || "";
}


function renderGlobal() {
  const g = snap.global || {};
  $("gkpi").innerHTML = `
    <article class="card kpi"><div class="k">总账户权益</div><div class="v mono" id="g-eq" data-live="eq" data-ch="all">${num(g.equity, 0)}</div><div class="s">基准 ${num(g.base, 0)} U · <span data-live="gdelta" class="${cls(g.delta)}">${u(g.delta, 0)} U</span></div></article>
    <article class="card kpi g"><div class="k">累计已实现净盈亏 / 浮盈</div><div class="v">${u(g.realized, 0)}</div><div class="s">当前浮盈 <span data-live="flt" data-ch="all">${u(g.floating, 0)}</span> U（${g.openCount || 0} 仓在途 · ${g.pendingCount || 0} 笔挂单）</div></article>
    <article class="card kpi b"><div class="k">综合胜率 / Profit Factor</div><div class="v">${((g.winRate || 0) * 100).toFixed(1)}% · PF ${pf(g.pf, g.closed)}</div><div class="s">${g.wins || 0} 胜 / ${g.losses || 0} 负（共 ${g.closed || 0} 笔已平仓） · 多头占比 ${((g.longRatio || 0) * 100).toFixed(1)}%</div></article>
    <article class="card kpi a"><div class="k">历史总峰值 / 最大回撤</div><div class="v">${num(g.peak, 0)}</div><div class="s">单频道最大回撤 ${g.maxDdChannel || "—"} ${((g.maxDdChannelPct || 0) * 100).toFixed(1)}% · 累计手续费 ${num(g.fees, 0)} U</div></article>`;
  odo($("g-eq"), num(g.equity, 0));
}

function controlBox(c) {
  const cfg = c.config || {};
  const on = !!cfg.autopilot;
  const local = !!(snap.runtime && snap.runtime.local);
  if (!local) {
    return `<div class="ctrl">
      <label class="switch"><input type="checkbox" disabled ${on ? "checked" : ""}> 自动开单 ${on ? "开" : "关"}</label>
      <div class="sub">需在实时看板修改</div>
    </div>`;
  }
  const capital = cfg.capital != null ? Number(cfg.capital) : Number(c.base || 100000);
  const mode = cfg.marginMode === "usdt" ? "usdt" : "pct";
  const pctShown = ((cfg.marginPct != null ? Number(cfg.marginPct) : 0.06) * 100);
  const marginValue = mode === "usdt" ? (cfg.marginUSDT != null ? Number(cfg.marginUSDT) : "") : pctShown;
  return `<form class="ctrl" data-ctrl="${c.id}" data-capital="${capital}">
    <label class="switch"><input type="checkbox" data-k="auto" ${on ? "checked" : ""}> 自动开单</label>
    <label>本金 USDT<input data-k="capital" type="number" min="1" step="0.01" value="${capital}"></label>
    <label class="switch"><input type="checkbox" data-k="reset"> 用新本金重置账本</label>
    <label>每单保证金
      <select data-k="mode">
        <option value="pct" ${mode === "pct" ? "selected" : ""}>已实现权益 %</option>
        <option value="usdt" ${mode === "usdt" ? "selected" : ""}>USDT</option>
      </select>
    </label>
    <input data-k="margin" type="number" min="0" step="0.01" value="${marginValue}">
    <button type="button" data-save="${c.id}">保存</button>
    <div class="sub" data-k="msg"></div>
  </form>`;
}

function askPin() {
  const mask = $("pinmask");
  const input = $("pininput");
  const form = $("pinform");
  if (!mask || !input || !form) return Promise.resolve(null);
  input.value = localStorage.getItem("okx-board-pin") || "";
  mask.hidden = false;
  input.focus();
  return new Promise((resolve) => {
    const finish = (val) => {
      mask.hidden = true;
      form.onsubmit = null;
      const cancel = $("pincancel");
      if (cancel) cancel.onclick = null;
      resolve(val);
    };
    form.onsubmit = (e) => {
      e.preventDefault();
      const pin = input.value.trim();
      if (!pin) return;
      localStorage.setItem("okx-board-pin", pin);
      finish(pin);
    };
    const cancel = $("pincancel");
    if (cancel) cancel.onclick = () => finish(null);
  });
}

async function saveControl(channel, form) {
  const msg = form.querySelector("[data-k=msg]");
  const pin = await askPin();
  if (!pin) return;
  const mode = form.querySelector("[data-k=mode]").value;
  const margin = Number(form.querySelector("[data-k=margin]").value);
  const capital = Number(form.querySelector("[data-k=capital]").value);
  const reset = form.querySelector("[data-k=reset]").checked;
  const body = {
    autopilot: form.querySelector("[data-k=auto]").checked,
    reset,
  };
  const previous = Number(form.dataset.capital);
  if (reset || Math.abs(capital - previous) > 1e-6) body.capital = capital;
  if (mode === "usdt") body.marginUSDT = margin;
  else body.marginPct = margin / 100;
  try {
    const r = await fetch(`api/control/${channel}`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Control-PIN": pin },
      body: JSON.stringify(body),
    });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.error || "保存失败");
    const fresh = await loadSnapshot();
    snap = fresh;
    render();
    const again = document.querySelector(`[data-ctrl="${channel}"] [data-k="msg"]`);
    if (again) again.textContent = `已保存 ${clock()}（UTC+8） · 纸面`;
  } catch (e) {
    if (msg) msg.textContent = e.message || "保存失败";
  }
}

function renderDeck() {
  $("deck").innerHTML = (snap.channels || []).map((c) => `
    <article class="card chcard ${c.id === ui.ch ? "on" : ""}" data-ch="${c.id}">
      <div class="hd"><span class="tag">${c.code}</span><span class="chip ${c.heartbeat.level === "green" ? "" : "amber"}">${esc(c.heartbeat.label)}</span></div>
      <strong>${esc(c.name)}</strong> <span class="chip gold">${esc(c.badge)}</span> ${c.verified ? "" : `<span class="chip amber">未验证</span>`}
      <div class="row" style="display:flex;justify-content:space-between;align-items:baseline;margin-top:6px">
        <span class="mono" style="font-size:20px" data-live="eq" data-ch="${c.id}">${num(c.equity, 0)}</span>
        <span class="chip ${cls(c.returnPct)}" data-live="ret" data-ch="${c.id}">${pct(c.returnPct)}</span>
      </div>
      <canvas class="spark" id="sp-${c.id}"></canvas>
      <div class="foot">胜率 ${((c.nav.winRate || 0) * 100).toFixed(1)}% · PF ${pf(c.nav.pf, c.nav.closed)}<br>${c.openCount ? `在途 ${c.openCount} · 挂单 ${c.pendingCount}` : `已结 ${c.nav.closed} 笔 · 回撤 ${((c.nav.maxDd || 0) * 100).toFixed(1)}%`}</div>
      ${controlBox(c)}
      ${c.id === "ch03" || c.id === "ch04" ? `<div style="margin-top:6px"><a class="chip" href="${c.id === "ch03" ? "ch03.html" : "ch04.html"}">打开独立看板 ↗</a></div>` : ""}
    </article>`).join("");
  (snap.channels || []).forEach((c) => spark($("sp-" + c.id), c.spark || []));
}

function renderSingle() {
  const c = chBy(ui.ch);
  if (!c) return;
  const link = c.id === "ch03" ? `<a class="chip" href="ch03.html">打开独立看板 ↗</a>` : c.id === "ch04" ? `<a class="chip" href="ch04.html">打开独立看板 ↗</a>` : "";
  $("single").innerHTML = `
    <section class="card section">
      <div class="hd" style="display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap">
        <div><h2 style="margin:0">${esc(c.name)} · 实时交易战报</h2>
        <div class="sub">${esc(c.arch)}${c.verified ? "" : " · 未验证"}${c.config?.autopilot ? "" : " · 自动开单已关闭"}</div>
        <div class="sub">最新同步 ${esc(c.lastSync)} (UTC+8) · ${esc(c.heartbeat.syncLabel)}</div></div>
        <div style="display:flex;gap:8px;align-items:center">${link}<span class="chip ${c.heartbeat.level === "green" ? "" : "amber"}">${esc(c.heartbeat.label)}</span><span class="chip ${cls(c.returnPct)}" data-live="retu" data-ch="${c.id}">${pct(c.returnPct)} (${u(c.returnU, 0)} U)</span></div>
      </div>
    </section>
    <section class="kpi4">
      <article class="card kpi"><div class="k">当前账户净值</div><div class="v mono" data-live="eq" data-ch="${c.id}">${num(c.nav.equity, 0)}</div><div class="s">基准 ${num(c.base || 10, 2)} U → <span data-live="eq" data-ch="${c.id}">${num(c.nav.equity, 0)}</span> · 最大回撤 ${((c.nav.maxDd || 0) * 100).toFixed(2)}%</div></article>
      <article class="card kpi g"><div class="k">已实现净盈亏</div><div class="v">${u(c.nav.realized, 0)}</div><div class="s">总盈 ${u(c.nav.grossWin, 0)} / 总亏 ${u(c.nav.grossLoss, 0)} · 浮盈 <span data-live="flt" data-ch="${c.id}">${u(c.nav.floating, 0)}</span></div></article>
      <article class="card kpi b"><div class="k">累计胜率 / PF</div><div class="v">${((c.nav.winRate || 0) * 100).toFixed(1)}% · ${pf(c.nav.pf, c.nav.closed)}</div><div class="s">均 R ${u(c.nav.avgR, 2)} · TP1 触达率 ${((c.nav.tp1Rate || 0) * 100).toFixed(1)}% · 共 ${c.nav.closed} 笔平仓</div></article>
      <article class="card kpi a"><div class="k">历史峰值 / 成本与回撤</div><div class="v">${num(c.nav.peak, 0)}</div><div class="s">手续费 ${num(c.nav.fees, 1)} · 资费净收 ${u(c.nav.funding, 2)}</div></article>
    </section>
    ${sourceStrip(c)}
    <section class="card section">
      <div class="tabs" id="ltabs">
        ${tabBtn("closed", `已平仓完整明细 ${c.closed.length}`)}
        ${tabBtn("open", `在途持仓 ${c.open.length}`)}
        ${tabBtn("pending", `挂单计划 ${c.pending.length}`)}
        ${tabBtn("radar", `${esc(c.radarName)}`)}
        ${tabBtn("live", `实时动态 ${c.events.length}`)}
      </div>
      <div class="tools"><input type="search" id="q" placeholder="筛选标的 / 原因..." value="${esc(ui.q)}" /></div>
      <div id="lbody"></div>
    </section>
    <section class="card section" id="attr"></section>
    <section class="card section" id="hl"></section>
    <section class="card section">
      <h3 style="margin:0">${esc(c.name)} · 资产净值曲线</h3>
      <div class="sub">全周期实时净值走势（${num(c.base || 10, 0)} U 起步） · 绿色高亮带标注近期活跃区间 · 共 ${c.sampleCount} 个采样点</div>
      <div class="kpi4" style="margin-top:8px">
        <article class="card kpi"><div class="k">账户总权益</div><div class="v" style="font-size:18px" data-live="eq" data-ch="${c.id}">${num(c.equity, 0)}</div></article>
        <article class="card kpi"><div class="k">已实现 / 浮盈</div><div class="v" style="font-size:18px">${u(c.nav.realized, 0)}</div><div class="s">浮盈 <span data-live="flt" data-ch="${c.id}">${u(c.floating, 0)}</span>（${c.openCount} 仓在途）</div></article>
        <article class="card kpi"><div class="k">胜率 / PF</div><div class="v" style="font-size:18px">${((c.nav.winRate || 0) * 100).toFixed(1)}%</div><div class="s">${c.nav.wins} 胜 / ${c.nav.losses} 负（共 ${c.nav.closed} 笔）</div></article>
        <article class="card kpi"><div class="k">峰值 / 回撤</div><div class="v" style="font-size:18px">${((c.nav.maxDd || 0) * 100).toFixed(2)}%</div></article>
      </div>
      <div class="curve-wrap"><canvas id="curve"></canvas></div>
      <div class="foot">OKX 总账户 · ${esc(c.engine)} · 更新于 ${esc(snap.generatedAt)} (UTC+8)</div>
    </section>`;
  $("q").addEventListener("input", (e) => { ui.q = e.target.value; paintLedger(); });
  document.querySelectorAll("#ltabs button").forEach((b) => b.onclick = () => { ui.tab = b.dataset.tab; renderSingle(); });
  paintLedger();
  paintAttr(c);
  const cv = $("curve");
  if (cv) equityChart(cv, c.curve, { baseline: c.base || 10, compare: c.compare, band: c.band });
}

function sourceStrip(c) {
  const rows = c.sources || [];
  if (c.id !== "ch00" || !rows.length) return "";
  return `<div class="deck">${rows.map((s) => `<article class="card kpi"><div class="k">${esc(s.name)}${s.enabled ? "" : " · 关"}</div><div class="v">${u(s.net, 1)}</div><div class="s">${s.trades || 0} 笔 · 胜率 ${((s.winRate || 0) * 100).toFixed(1)}% · PF ${pf(s.pf, s.trades)} · 在途 ${s.open || 0}</div></article>`).join("")}</div>`;
}

function tabBtn(id, label) {
  return `<button type="button" data-tab="${id}" class="${ui.tab === id ? "on" : ""}">${label}</button>`;
}

function matchQ(text) {
  const q = ui.q.trim().toLowerCase();
  return !q || text.toLowerCase().includes(q);
}

function paintLedger() {
  const c = chBy(ui.ch);
  const body = $("lbody");
  if (!c || !body) return;
  if (ui.tab === "closed") {
    const rows = c.closed.filter((t) => matchQ(t.symbol + t.reason + t.instId));
    const wins = rows.filter((t) => t.netPnl > 0).length;
    const losses = rows.filter((t) => t.netPnl < 0).length;
    body.innerHTML = `<div class="cap">按平仓时间倒序 · 显示 ${rows.length} 笔</div>
      <table><thead><tr><th>编号</th><th>标的</th><th>来源</th><th>方向</th><th>平仓时间</th><th>持仓</th><th>净盈亏</th><th>R</th><th>平仓原因</th></tr></thead><tbody>
      ${rows.slice(0, 200).map((t) => `<tr data-fresh="close:${esc(closeKey(t))}" class="${isFresh("close:" + closeKey(t)) ? "flash" : ""}"><td class="mono">#${t.seq ?? ""}</td><td class="star">${esc(t.symbol)}${t.radar ? " *" : ""} <span class="sub">${esc(t.instId)}</span></td><td>${esc(t.sourceName || t.code || "")}</td><td>${pill(t.side)}</td><td class="mono">${esc(t.closedText)}</td><td>${esc(t.hold)}</td><td class="num ${cls(t.netPnl)}">${u(t.netPnl, 1)}</td><td class="num ${cls(t.R)}">${u(t.R, 2)}R</td><td>${esc(t.reason)}</td></tr>`).join("") || `<tr><td colspan="9">当前没有符合筛选的平仓</td></tr>`}
      </tbody></table>
      <div class="foot">* 标注为动态雷达 / 特殊追踪标的 · ${wins} 胜 / ${losses} 负 · 胜率 ${rows.length ? ((wins / rows.length) * 100).toFixed(1) : "0.0"}%</div>`;
  } else if (ui.tab === "open") {
    const rows = c.open.filter((t) => matchQ(t.symbol + t.instId));
    const sum = rows.reduce((s, t) => s + t.upl, 0);
    body.innerHTML = rows.length ? `<div class="cap">实时逐笔盯市 · 共 ${rows.length} 仓在途</div>
      <table><thead><tr><th>标的</th><th>来源</th><th>方向</th><th>开仓均价</th><th>最新标记</th><th>止损 → 止盈进度</th><th>浮动盈亏</th><th>ROE</th><th>开仓时间</th><th></th></tr></thead><tbody>
      ${rows.map((t) => {
        const pk = `${c.id}:${t.id}`;
        return `<tr data-fresh="open:${esc(pk)}" class="${isFresh("open:" + pk) ? "flash" : ""}"><td>${esc(t.symbol)} <span class="chip">${t.leverage}×</span><div class="sub">${esc(t.instId)}</div></td><td>${esc(t.sourceName || "")}</td><td>${pill(t.side)}</td><td class="mono">${px(t.entry)}</td><td class="mono" data-live="mark" data-pos="${esc(pk)}">${px(t.mark)}</td><td data-live="bar" data-pos="${esc(pk)}">${progressBar(t.progress)}<div class="sub">SL ${px(t.sl)} · <span data-prog>${(t.progress * 100).toFixed(0)}%</span> · TP ${px(t.tp2 || t.tp1)}</div></td><td data-live="upl" data-pos="${esc(pk)}" class="${cls(t.upl)}">${u(t.upl, 1)}</td><td data-live="roe" data-pos="${esc(pk)}" class="${cls(t.roe)}">${pct(t.roe)}</td><td class="mono">${esc(t.openedText)}</td><td>${snap.runtime?.local ? `<button data-close="${c.id}|${esc(t.id)}">市价平仓</button>` : ""}</td></tr>`;
      }).join("")}
      </tbody></table><div class="foot">在途合计浮盈 <b data-live="flt" data-ch="${c.id}" data-digits="1" data-suffix=" U" class="${cls(sum)}">${u(sum, 1)} U</b></div>` : `<div class="cap">当前频道空仓观望中，等待高胜率信号触发</div>`;
  } else if (ui.tab === "pending") {
    const rows = c.pending.filter((t) => matchQ(t.symbol + t.note));
    body.innerHTML = rows.length ? `<div class="cap">按信号评分降序 · 共 ${rows.length} 笔待触发</div>
      <table><thead><tr><th>标的</th><th>方向</th><th>模型</th><th>评分</th><th>预设入场价</th><th>止损 / TP1</th><th>距触发</th><th>状态说明</th></tr></thead><tbody>
      ${rows.map((t) => `<tr><td>${esc(t.symbol)}<div class="sub">${esc(t.instId)}</div></td><td>${pill(t.side)}</td><td>${esc(t.model)}</td><td>${esc(t.grade || "")} · ${num(t.score, 1)}分</td><td class="mono">${px(t.entry)}</td><td class="mono">${px(t.sl)} / ${px(t.tp1)}</td><td class="${cls(-(t.distPct || 0))}">${t.distPct == null ? "—" : u(t.distPct, 2) + "%"}</td><td>${esc(t.note)}</td></tr>`).join("")}
      </tbody></table><div class="foot">达到预设价位与 PA 确认后自动入场 · 失效 ${rows[0] ? esc(rows[0].expiryText) : ""}</div>` : `<div class="cap">当前暂无待触发挂单计划</div>`;
  } else if (ui.tab === "radar") {
    const pack = (snap.radar || {})[c.id] || [];
    const scanned = c.scan?.universe || snap.universe?.length || pack.length;
    body.innerHTML = `<div class="cap">${c.id === "ch02" ? `全市场 ${scanned} 合约扫描 · 入选 ${pack.length} 标的` : c.id === "ch01" ? "核心池 BTC / ETH / BNB / SOL" : `扫描结果 ${pack.length}`}</div>
      <div class="grid3">${pack.map((r) => radarCard(c.id, r)).join("") || `<div class="cap">雷达还没有样本，引擎正在同步 OKX</div>`}</div>
      <div class="foot">上次雷达扫描 ${esc(c.lastSync)} (UTC+8)</div>`;
  } else {
    body.innerHTML = `<div class="logbox" style="height:280px;background:transparent">${c.events.map((e) => `<div><span class="chip ${e.type === "REJECT" ? "red" : e.type === "FULL_CLOSE" ? "amber" : ""}">${esc(e.tag || e.type)}</span> ${esc(e.text)} <span class="sub">${esc(fmtTime(e.ts))}</span></div>`).join("") || "暂无动态"}</div><div class="foot">所有记录已自动脱敏处理</div>`;
  }
  body.querySelectorAll("[data-close]").forEach((b) => b.onclick = async () => {
    const [channel, id] = b.dataset.close.split("|");
    await post("api/close", { channel, id });
  });
}

function radarCard(cid, r) {
  if (cid === "ch01") {
    return `<article class="card rcard"><div class="sym">${esc(r.symbol)}</div><div class="chip">${esc(r.status || "观察")}</div><div class="mono">${r.last ? px(r.last) : "—"}</div><div class="${cls(r.chg24h)}">${pct(r.chg24h)}</div></article>`;
  }
  if (cid === "ch03") {
    return `<article class="card rcard"><div class="sym">${esc(r.symbol)} ☆</div><span class="chip">${r.score != null ? num(r.score, 1) + " 分" : "—"}</span><div>${esc(r.bias || "")} ${r.er != null ? "· ER " + Number(r.er).toFixed(2) : ""}</div><div class="sub">${esc(r.strategy || r.note || "")}</div><div class="${cls(r.chg24h)}">${pct(r.chg24h)}</div></article>`;
  }
  if (cid === "ch04") {
    const bias = r.side === "short" ? "看空" : r.side === "long" ? "看多" : "观望";
    return `<article class="card rcard"><div class="sym">${esc(r.symbol)}</div><span class="chip">${r.score != null ? num(r.score, 1) + " 分" : "—"}</span><div>${bias} · ${compactUsd(r.oiUsd)}</div><div class="sub">${esc(r.flow || "")}</div></article>`;
  }
  const tags = (r.tags || []).map((t) => `<span class="chip">${esc(t)}</span>`).join(" ");
  return `<article class="card rcard"><div class="sym">${esc(r.symbol)} ☆</div><span class="chip">入选</span> ${tags}<div class="${cls(r.chg24h)}">${pct(r.chg24h)}</div><div class="sub">${esc(r.note || r.strategy || "")}</div><span class="chip ${r.status === "HOLD" ? "amber" : ""}">${esc(r.status || "活跃")}</span></article>`;
}

function paintAttr(c) {
  const rows = c.attribution || [];
  const max = Math.max(...rows.map((r) => Math.abs(r.pnl)), 1);
  $("attr").innerHTML = `<div class="hd" style="display:flex;justify-content:space-between"><h3 style="margin:0">平仓原因归因 · 盈亏引擎拆解</h3><span class="chip">${c.nav.closed} 笔平仓归因</span></div>
    <div class="attr" style="margin-top:8px">${rows.map((r) => `<div class="row"><span>${esc(r.reason)}</span><div class="track"><i style="width:${Math.abs(r.pnl) / max * 100}%;background:${r.pnl >= 0 ? "var(--green)" : "var(--red)"}"></i></div><span class="${cls(r.pnl)}">(${r.count}笔) ${u(r.pnl, 0)} U</span></div>`).join("") || "暂无归因"}</div>`;
  const h = c.highlights || { chips: [], bullets: [] };
  $("hl").innerHTML = `<div class="hd" style="display:flex;justify-content:space-between"><h3 style="margin:0">盈利功臣 & 复盘要点</h3><span class="chip">实时自动归档</span></div>
    <div class="hl">${(h.chips || []).map((x) => `<span class="chip ${cls(x.pnl)}">${esc(x.label)}</span>`).join("") || "<span class='sub'>还没有盈利样本</span>"}</div>
    <ul class="bul">${(h.bullets || []).map((b) => `<li>${esc(b)}</li>`).join("")}</ul>`;
}

function renderClosed() {
  const box = $("closed-col");
  if (!box || ui.view === "kline") return;
  const all = snap.allClosed || [];
  const counts = { all: all.length };
  (snap.channels || []).forEach((c) => { counts[c.id] = all.filter((t) => t.channel === c.id).length; });
  let rows = all.filter((t) => ui.closedCh === "all" || t.channel === ui.closedCh);
  if (ui.outcome === "win") rows = rows.filter((t) => t.netPnl > 0);
  if (ui.outcome === "loss") rows = rows.filter((t) => t.netPnl < 0);
  const q = ui.cq.trim().toLowerCase();
  if (q) rows = rows.filter((t) => (t.symbol + t.strategy + t.reason + t.instId).toLowerCase().includes(q));
  const wins = rows.filter((t) => t.netPnl > 0).length;
  const net = rows.reduce((s, t) => s + t.netPnl, 0);
  const shown = rows.slice(0, ui.shown);
  const active = document.activeElement;
  box.innerHTML = `<div class="hd" style="display:flex;justify-content:space-between"><strong>全策略平仓战报</strong><span class="chip">CLOSED ${all.length}</span></div>
    <div class="tools" id="cfilters">
      ${["all", ...(snap.channels || []).map((c) => c.id)].map((id) => {
        const label = id === "all" ? "全部" : (snap.channels.find((c) => c.id === id)?.code || id);
        return `<button type="button" data-fch="${id}" class="${ui.closedCh === id ? "on" : ""}">${label} ${counts[id] || 0}</button>`;
      }).join("")}
    </div>
    <div class="tools">
      ${[["all", "全"], ["win", "盈"], ["loss", "亏"]].map(([k, n]) => `<button type="button" data-out="${k}" class="${ui.outcome === k ? "on" : ""}">${n}</button>`).join("")}
      <input type="search" id="cq" placeholder="搜标的 / 策略 / 原因..." value="${esc(ui.cq)}" />
    </div>
    <div class="cap">共 ${rows.length} 笔 · 胜率 ${rows.length ? ((wins / rows.length) * 100).toFixed(1) : "0.0"}% · 净盈亏 ${u(net, 0)} U</div>
    <div id="clist">${shown.map(closedCard).join("") || "<div class='cap'>没有匹配的平仓</div>"}</div>
    <div class="foot">已展示 ${shown.length} / ${rows.length} 笔平仓
      <button type="button" id="more">+40 笔</button>
      <button type="button" id="allc">全部</button>
    </div>`;
  box.querySelectorAll("[data-fch]").forEach((b) => b.onclick = () => { ui.closedCh = b.dataset.fch; ui.shown = 48; renderClosed(); });
  box.querySelectorAll("[data-out]").forEach((b) => b.onclick = () => { ui.outcome = b.dataset.out; ui.shown = 48; renderClosed(); });
  $("cq").addEventListener("input", (e) => { ui.cq = e.target.value; renderClosed(); });
  if (active && active.id === "cq") $("cq").focus();
  $("more").onclick = () => { ui.shown += 40; renderClosed(); };
  $("allc").onclick = () => { ui.shown = rows.length; renderClosed(); };
}

function closedCard(t) {
  const fk = "close:" + closeKey(t);
  return `<article class="closed-card ${t.netPnl < 0 ? "loss" : ""} ${isFresh(fk) ? "flash" : ""}" data-fresh="${esc(fk)}">
    <div class="sub">${esc(t.sourceName || t.code)} · ${esc(t.strategy)} | ${esc(t.closedShort)}</div>
    <div style="display:flex;justify-content:space-between;gap:8px"><strong>${esc(t.symbol)} ${t.radar ? "☆" : ""}</strong><span class="pill ${t.side === "long" ? "long" : "short"}">${t.side === "long" ? "做多 LONG" : "做空 SHORT"}</span></div>
    <div class="sub">${esc(t.reason)}</div>
    <div class="big ${cls(t.netPnl)}">${u(t.netPnl, 1)} U</div>
    <div class="sub">${u(t.R, 2)}R · 持仓 ${esc(t.hold)}</div>
    <div class="foot">开 ${px(t.entry)} / 平 ${px(t.exit)} / ${compactUsd(t.notional)} U (${t.leverage}x) · ${esc(t.instId)}</div>
  </article>`;
}

function renderWall() {
  const box = $("view-wall");
  const cols = (snap.channels || []).map((c) => {
    const tab = ui.wallTab[c.id] || "mix";
    return `<section class="card mini" data-wch="${c.id}">
      <div class="tag">${c.code}</div><strong>${esc(c.name)}</strong>
      <div class="sub"><span class="chip ${c.heartbeat.level === "green" ? "" : "amber"}">${esc(c.heartbeat.label)}</span></div>
      <button type="button" data-open="${c.id}">↗ 展开单频道完整战报</button>
      <div class="card" style="padding:8px;margin-top:6px"><div class="mono" style="font-size:18px" data-live="eq" data-ch="${c.id}">${num(c.equity, 0)}</div><div class="sub">已实现 ${u(c.nav.realized, 0)} · 浮盈 <span data-live="flt" data-ch="${c.id}">${u(c.floating, 0)}</span></div><span class="chip ${cls(c.returnPct)}" data-live="ret" data-ch="${c.id}">${pct(c.returnPct)}</span></div>
      <div class="foot">胜率 ${((c.nav.winRate || 0) * 100).toFixed(1)}% / PF ${pf(c.nav.pf, c.nav.closed)}（${c.nav.wins}胜 ${c.nav.losses}负 共${c.nav.closed}笔）<br>峰值 ${num(c.nav.peak, 0)} / 回撤 ${((c.nav.maxDd || 0) * 100).toFixed(1)}%<br>在途 ${c.openCount} 仓 / ${c.pendingCount} 挂</div>
      <canvas class="spark" id="wsp-${c.id}" style="height:84px"></canvas>
      <div class="tabs">
        <button type="button" data-wt="${c.id}|recent" class="${tab === "recent" ? "on" : ""}">最近平仓 ${Math.min(3, c.closed.length)}</button>
        <button type="button" data-wt="${c.id}|mix" class="${tab === "mix" ? "on" : ""}">在途/挂单 ${c.openCount + c.pendingCount}</button>
        <button type="button" data-wt="${c.id}|attr" class="${tab === "attr" ? "on" : ""}">盈亏归因 ${c.attribution.length}</button>
      </div>
      <div>${wallBody(c, tab)}</div>
    </section>`;
  }).join("");
  box.innerHTML = cols + `<aside class="card mini" id="wall-closed"></aside>`;
  (snap.channels || []).forEach((c) => {
    const canvas = $("wsp-" + c.id);
    if (canvas) equityChart(canvas, (c.curve || []).slice(-80), { baseline: c.base || 10, band: c.band, compact: true });
  });
  box.querySelectorAll("[data-open]").forEach((b) => b.onclick = () => { ui.ch = b.dataset.open; ui.view = "single"; render(); });
  box.querySelectorAll("[data-wt]").forEach((b) => b.onclick = () => {
    const [id, tab] = b.dataset.wt.split("|");
    ui.wallTab[id] = tab;
    renderWall();
  });
  const host = $("wall-closed");
  if (host) {
    host.innerHTML = $("closed-col").innerHTML;
    host.querySelectorAll("[data-fch]").forEach((b) => b.onclick = () => { ui.closedCh = b.dataset.fch; ui.shown = 48; render(); });
    host.querySelectorAll("[data-out]").forEach((b) => b.onclick = () => { ui.outcome = b.dataset.out; ui.shown = 48; render(); });
    const q = host.querySelector("#cq");
    if (q) q.addEventListener("input", (e) => { ui.cq = e.target.value; render(); });
    const more = host.querySelector("#more");
    const allc = host.querySelector("#allc");
    if (more) more.onclick = () => { ui.shown += 40; render(); };
    if (allc) allc.onclick = () => { ui.shown = 10000; render(); };
  }
}

function wallBody(c, tab) {
  if (tab === "recent") {
    return (c.closed.slice(0, 3).map((t) => `<div class="sub">${esc(t.symbol)} ${t.side === "long" ? "多" : "空"} <span class="${cls(t.netPnl)}">${u(t.netPnl, 0)}</span> ${esc(t.reason)}</div>`).join("")) || "<div class='cap'>暂无平仓</div>";
  }
  if (tab === "attr") {
    return (c.attribution.slice(0, 4).map((r) => `<div class="sub">${esc(r.reason)} ${u(r.pnl, 0)}</div>`).join("")) || "<div class='cap'>暂无</div>";
  }
  const opens = c.open.slice(0, 3).map((t) => `<div class="sub">在途 ${esc(t.symbol)} <span data-live="upl" data-pos="${esc(c.id + ":" + t.id)}" data-digits="0" class="${cls(t.upl)}">${u(t.upl, 0)}</span></div>`).join("");
  const plans = c.pending.slice(0, 3).map((t) => `<div class="sub">挂单 ${esc(t.symbol)} ${num(t.score, 1)}分</div>`).join("");
  return opens + plans || "<div class='cap'>在途与挂单都空着</div>";
}

function renderKline() {
  const host = $("view-kline");
  if (!host.dataset.ready) {
    host.dataset.ready = "1";
    host.innerHTML = `<div class="kline">
      <section class="card section slist">
        <div class="tabs"><button type="button" id="favtab">自选</button><button type="button" id="alltab" class="on">全部</button></div>
        <input type="search" id="sq" placeholder="搜索 BTC-USDT-SWAP" style="width:100%" />
        <div id="slist"></div>
      </section>
      <section class="card section">
        <div class="tools" id="tfs"></div>
        <div class="kstatus" id="kstatus"></div>
        <div class="kwrap"><div id="kc" class="tvchart"></div><div class="tip" id="tip" hidden></div></div>
        <div class="tabs" id="btabs">
          <button type="button" data-b="pos" class="on">当前持仓</button>
          <button type="button" data-b="plan">当前委托</button>
          <button type="button" data-b="hist">历史委托</button>
          <button type="button" data-b="log">交易日志</button>
        </div>
        <div id="bb"></div>
      </section>
      <section class="card section" id="sigp"></section>
    </div>
    <div class="float" id="flog"><header class="tools"><strong>执行日志</strong><button type="button" id="theme">深色/浅色</button></header><pre id="flogbody"></pre></div>`;
    const tfs = ["1m", "3m", "5m", "15m", "30m", "1H", "4H", "1D"];
    $("tfs").innerHTML = tfs.map((t) => `<button type="button" data-tf="${t}" class="${t === ui.tf ? "on" : ""}">${t}</button>`).join("");
    $("tfs").onclick = (e) => {
      const b = e.target.closest("[data-tf]");
      if (!b) return;
      ui.tf = b.dataset.tf;
      [...$("tfs").children].forEach((x) => x.classList.toggle("on", x.dataset.tf === ui.tf));
      loadK();
    };
    $("sq").oninput = (e) => { ui.sq = e.target.value; paintSymbols(); };
    $("favtab").onclick = () => { ui.listTab = "fav"; paintSymbols(); };
    $("alltab").onclick = () => { ui.listTab = "all"; paintSymbols(); };
    $("btabs").onclick = (e) => {
      const b = e.target.closest("[data-b]");
      if (!b) return;
      ui.bottom = b.dataset.b;
      [...$("btabs").children].forEach((x) => x.classList.toggle("on", x.dataset.b === ui.bottom));
      paintBottom();
    };
    $("theme").onclick = () => {
      ui.theme = ui.theme === "dark" ? "light" : "dark";
      document.documentElement.dataset.theme = ui.theme;
      localStorage.setItem("okx-theme", ui.theme);
    };
    drag($("flog"));
    loadK();
    refreshStaticTickers();
  }
  paintSymbols();
  paintBottom();
  paintSignal();
  const logs = ((snap && snap.logs) || []).filter((l) => !ui.sym || !l.instId || l.instId === ui.sym).slice(0, 80);
  const pre = $("flogbody");
  if (pre) pre.textContent = logs.map((l) => `${fmtTime(l.ts)} ${l.text}`).join("\n") || "暂无该合约的执行日志";
}

let kbars = [];
let restBars = [];
let kReq = 0;
let okxList = null;
let okxListErr = "";

async function loadK() {
  const req = ++kReq;
  quotes.sync();
  const sym = ui.sym;
  const tf = ui.tf;
  const box = $("kstatus");
  if (box && !kbars.length) box.textContent = "正在读取 K 线…";
  try {
    const { bars, source } = await fetchCandles(sym, tf);
    if (req !== kReq) return;
    restBars = bars.map((b) => ({ ...b }));
    kbars = bars.map((b) => ({ ...b }));
    if (box) box.textContent = `${modeLabel(source)} · ${sym} · ${tf} · ${bars.length} 根 · 北京时间 (UTC+8)`;
    drawK();
  } catch (e) {
    if (req !== kReq) return;
    restBars = [];
    kbars = [];
    drawK();
    if (box) box.textContent = `K 线读取失败：${e.message || e}。图上没有填入假数据。`;
  }
}

async function refreshStaticTickers() {
  if ((await marketMode()) !== "static") return;
  try {
    okxList = await fetchSwapTickers();
    okxListErr = "";
  } catch (e) {
    okxList = null;
    okxListErr = e.message || String(e);
  }
  if (ui.view === "kline") paintSymbols();
}

function drawK() {
  const canvas = $("kc");
  if (!canvas || canvas.tagName === "CANVAS") return;
  const channels = (snap && snap.channels) || [];
  const opens = channels.flatMap((c) => (c.open || []).filter((p) => p.instId === ui.sym));
  const lines = [];
  opens.forEach((p, q) => {
    const sfx = opens.length > 1 ? ` ${q + 1}` : "";
    lines.push(
      { price: p.entry, color: "#f0c36a", label: `开仓${sfx}` },
      { price: p.sl, color: "#ff5d73", label: `止损${sfx}` },
      { price: p.tp1, color: "#3ef2a0", label: `止盈1${sfx}` },
      { price: p.tp2, color: "#8eb7ff", label: `止盈2${sfx}` },
    );
  });
  const bands = [];
  const row = ((snap && snap.rows) || []).find((r) => r.instId === ui.sym);
  const plan = row && row.plan;
  // 真实持仓优先：这个合约已经有仓位时，不画计划线。
  if (plan && !opens.length) {
    const soft = plan.blocked ? 0.45 : 0.8;
    const tag = plan.blocked ? "计划·暂不满足" : "计划";
    const zh = plan.side === "long" ? "多" : "空";
    bands.push({ lo: plan.entryLo, hi: plan.entryHi, fit: true, label: `${tag}入场区 ${zh}`, fill: "rgba(240,195,106,0.10)", stroke: "rgba(240,195,106,0.6)" });
    lines.push(
      { price: plan.sl, color: "#ff5d73", dash: [6, 4], alpha: soft, fit: true, label: `${tag}止损 ${px(plan.sl)}` },
      { price: plan.tp1, color: "#3ef2a0", dash: [6, 4], alpha: soft, fit: true, label: `${tag}止盈1 ${px(plan.tp1)}` },
      { price: plan.tp2, color: "#8eb7ff", dash: [6, 4], alpha: soft, fit: true, label: `${tag}止盈2 ${px(plan.tp2)}` },
    );
  }
  const markers = [];
  ((snap && snap.allClosed) || []).filter((t) => t.instId === ui.sym).forEach((t) => {
    const i = nearest(kbars, t.closedAt);
    markers.push({ i, side: t.side === "long" ? "sell" : "buy", label: t.reason });
    const j = nearest(kbars, t.openedAt);
    markers.push({ i: j, side: t.side === "long" ? "buy" : "sell", label: t.setup || t.reason });
  });
  tvKline(canvas, kbars, { key: `${ui.sym}|${ui.tf}`, box: findBox(kbars), lines, bands, markers });
}

function nearest(bars, ts) {
  if (!ts || !bars.length) return -1;
  let best = 0;
  let d = 1e18;
  bars.forEach((b, i) => { const dd = Math.abs(b.ts - ts); if (dd < d) { d = dd; best = i; } });
  return best;
}

function paintSymbols() {
  const list = $("slist");
  if (!list) return;
  let rows = okxList || (snap && snap.universe) || [];
  if (ui.listTab === "fav") rows = rows.filter((r) => ui.fav.includes(r.instId));
  const q = ui.sq.trim().toLowerCase();
  if (q) rows = rows.filter((r) => (r.instId + r.symbol).toLowerCase().includes(q));
  const empty = okxListErr
    ? `<div class="warn">合约列表读取失败：${esc(okxListErr)}。没有用假价格填列表。</div>`
    : "<div class='cap'>无合约</div>";
  list.innerHTML = rows.slice(0, 120).map((r) => `<div class="srow ${r.instId === ui.sym ? "on" : ""}" data-sym="${esc(r.instId)}"><span>${esc(r.symbol)} <span class="sub">${esc(r.instId)}</span></span><span class="mono" data-live="sympx" data-inst="${esc(r.instId)}">${px(r.last)}</span><span data-live="symchg" data-inst="${esc(r.instId)}" class="${cls(r.chg)}">${pct(r.chg)}</span></div>`).join("") || empty;
  list.querySelectorAll("[data-sym]").forEach((n) => n.onclick = () => {
    ui.sym = n.dataset.sym;
    if (!ui.fav.includes(ui.sym)) { ui.fav.push(ui.sym); ui.fav = ui.fav.slice(-30); localStorage.setItem("okx-fav", JSON.stringify(ui.fav)); }
    quotes.sync();
    paintSymbols();
    loadK();
    paintSignal();
  });
}

function paintBottom() {
  const el = $("bb");
  if (!el) return;
  const channels = (snap && snap.channels) || [];
  const opens = channels.flatMap((c) => (c.open || []).filter((p) => p.instId === ui.sym).map((p) => ({ ...p, ch: c.code, cid: c.id })));
  const plans = channels.flatMap((c) => (c.pending || []).filter((p) => p.instId === ui.sym));
  const hist = ((snap && snap.allClosed) || []).filter((t) => t.instId === ui.sym).slice(0, 30);
  const logs = ((snap && snap.logs) || []).filter((l) => l.instId === ui.sym).slice(0, 40);
  if (ui.bottom === "pos") {
    el.innerHTML = opens.length ? `<table><tr><th>来源</th><th>方向</th><th>开仓</th><th>止损</th><th>止盈</th><th>标记</th><th>浮盈</th></tr>${opens.map((p) => {
      const pk = esc(p.cid + ":" + p.id);
      return `<tr><td>${esc(p.sourceName || p.ch)}</td><td>${pill(p.side)}</td><td>${px(p.entry)}</td><td>${px(p.sl)}</td><td>${px(p.tp1)}${p.tp2 ? " / " + px(p.tp2) : ""}</td><td class="mono" data-live="mark" data-pos="${pk}">${px(p.mark)}</td><td data-live="upl" data-pos="${pk}" class="${cls(p.upl)}">${u(p.upl, 1)}</td></tr>`;
    }).join("")}</table>` : "<div class='cap'>这个合约当前没有持仓</div>";
  } else if (ui.bottom === "plan") {
    el.innerHTML = plans.length ? plans.map((p) => `<div>${esc(p.symbol)} ${pill(p.side)} 入场 ${px(p.entry)} · ${esc(p.note)}</div>`).join("") : "<div class='cap'>没有委托</div>";
  } else if (ui.bottom === "hist") {
    el.innerHTML = hist.length ? hist.map((t) => `<div class="sub">${esc(t.code)} ${esc(t.closedText)} ${esc(t.reason)} <span class="${cls(t.netPnl)}">${u(t.netPnl, 1)}</span></div>`).join("") : "<div class='cap'>没有历史成交</div>";
  } else {
    el.innerHTML = `<div class="logbox" style="height:140px">${logs.map((l) => esc(l.text)).join("\n") || "无日志"}</div>`;
  }
}

function rowEvaluated(row) {
  if (!row || row.evaluated === false) return false;
  if (row.evaluated === true) return true;
  return row.er != null || row.rsi != null;
}

function signalHeadline(row, id) {
  if (row && row.panel && row.panel[id]) return row.panel[id];
  if (!rowEvaluated(row)) return "本轮未评估";
  const sig = row.sig && row.sig[id];
  if (!sig) return "当前无信号";
  return `${sig.side === "long" ? "多" : "空"} · ${num(sig.score, 1)}分 · ${sig.setup || ""}`;
}

function planBlock(row) {
  if (!row || row.plan === undefined) return "";
  const hold = ((snap && snap.channels) || []).some((c) => (c.open || []).some((p) => p.instId === row.instId));
  if (!row.plan) {
    return `<div style="margin-bottom:8px;border-left:3px solid #8ea3bb;padding-left:8px"><strong>计划点位</strong><div class="sub">暂无：${esc(row.planReason || "不满足规则")}</div></div>`;
  }
  const p = row.plan;
  const zh = p.side === "long" ? "做多" : "做空";
  const miss = (p.missing || []).map((m) => `<li>○ ${esc(m)}</li>`).join("");
  const paths = (p.paths || []).map((x) => `<li>${esc(x.name)}：触发 ${px(x.trigger)}${x.entry && !x.error ? ` · 止损 ${px(x.sl)}（${num(x.slPct, 2)}%）· 止盈 ${px(x.tp1)} / ${px(x.tp2)}` : ""}</li>`).join("");
  const color = p.blocked ? "#8ea3bb" : "#f0c36a";
  return `<div style="margin-bottom:8px;border-left:3px solid ${color};padding-left:8px"><strong>计划点位 · ${zh}</strong> <span class="sub">${p.blocked ? "暂不满足" : "等触发"}</span>
    <div>入场区 ${px(p.entryLo)} – ${px(p.entryHi)}</div>
    <div>止损 ${px(p.sl)}（${num(p.slPct, 2)}%）· 止盈1 ${px(p.tp1)} · 止盈2 ${px(p.tp2)}</div>
    <div class="sub">还差：</div><ul class="bul">${miss}</ul>
    <ul class="bul">${paths}</ul>
    <div class="sub">${hold ? "这个合约已有持仓，图上只画真实仓位线。" : "按当前 1H K 线估算，实际以收盘价为准；虚线是计划，不是已开仓位。"}${p.asOf ? " · 截至 " + fmtTime(p.asOf) + "（北京时间）" : ""}</div></div>`;
}

function paintSignal() {
  const el = $("sigp");
  if (!el) return;
  const row = ((snap && snap.rows) || []).find((r) => r.instId === ui.sym);
  const pool = ((snap && snap.channels) || []).find((c) => c.id === "ch00");
  const ids = (pool && pool.sources || []).filter((s) => s.enabled).map((s) => s.id);
  const blocks = (ids.length ? ids : ["ch00"]).map((id) => {
    const meta = ((snap && snap.channels) || []).find((c) => c.id === id) || { name: (pool && pool.sources || []).find((s) => s.id === id)?.name || id };
    const sig = row?.sig?.[id];
    const checks = (sig?.checks || (rowEvaluated(row) ? row?.checks : []) || []).map((c) => `<li>${c.ok ? "●" : "○"} ${esc(c.name)} <span class="sub">${esc(c.detail || "")}</span></li>`).join("");
    return `<div style="margin-bottom:8px"><strong>${esc(meta?.name || id)}</strong><div>${esc(signalHeadline(row, id))}</div><ul class="bul">${checks}</ul></div>`;
  }).join("");
  const missing = !snap
    ? "<div class='cap'>快照还没读到。止损、止盈和方向判断先空着，不会编造。K 线只来自 OKX 公共接口。</div>"
    : (rowEvaluated(row) ? "" : "<div class='cap'>这个合约本轮未评估，不能当成没有信号</div>");
  el.innerHTML = `<h3 style="margin-top:0">信号分解 · ${esc(ui.sym)}</h3>${missing}<canvas id="radar" style="width:100%;height:220px"></canvas>${planBlock(row)}${blocks}`;
  radar($("radar"), (row && row.axes) || {});
}

function renderDrawer() {
  $("drawer").innerHTML = `<h3>OKX 设置</h3>
    <p class="sub">交易所只有 OKX。默认纸面，不会把密钥发到除 OKX 以外的地方，也不会写入仓库。</p>
    <label>交易所</label><input value="OKX USDT 本位永续" disabled />
    <label>API Key</label><input id="k" type="password" autocomplete="off" placeholder="留空表示不修改" />
    <label>Secret</label><input id="s" type="password" autocomplete="off" />
    <label>Passphrase</label><input id="p" type="password" autocomplete="off" />
    <label>杠杆</label><input id="lev" type="number" value="3" min="1" max="10" />
    <label>单笔保证金比例</label><input id="mp" type="number" step="0.01" value="0.18" />
    <label><input id="live" type="checkbox" /> 自动实盘</label>
    <p class="warn">实盘有亏损风险。打开前必须原样输入：我确认开启OKX实盘。测试和 GitHub Actions 里即使打开也不会发单。</p>
    <input id="confirm" type="text" placeholder="我确认开启OKX实盘" />
    <div class="tools"><button type="button" id="save">保存</button><button type="button" id="close-d">关闭</button></div>
    <div id="setmsg" class="sub"></div>`;
  $("close-d").onclick = () => $("drawer").classList.remove("show");
  $("save").onclick = async () => {
    try {
      const res = await post("api/settings", {
        apiKey: $("k").value, secret: $("s").value, passphrase: $("p").value,
        leverage: Number($("lev").value), marginPct: Number($("mp").value),
        live: $("live").checked, confirmText: $("confirm").value,
      });
      $("setmsg").textContent = res.armed ? "实盘已武装，仅会向 OKX 发单" : "已保存。当前仍是纸面：" + (res.reason || "未武装");
    } catch (e) {
      $("setmsg").textContent = e.message;
    }
  };
}

function drag(el) {
  const h = el.querySelector("header");
  let sx, sy, ox, oy;
  h.onmousedown = (e) => {
    sx = e.clientX; sy = e.clientY;
    const r = el.getBoundingClientRect();
    ox = r.left; oy = r.top;
    el.style.right = "auto"; el.style.bottom = "auto";
    const mv = (ev) => { el.style.left = ox + ev.clientX - sx + "px"; el.style.top = oy + ev.clientY - sy + "px"; };
    const up = () => { window.removeEventListener("mousemove", mv); };
    window.addEventListener("mousemove", mv);
    window.addEventListener("mouseup", up, { once: true });
  };
}

function fmtTime(ts) {
  if (!ts) return "";
  return new Intl.DateTimeFormat("zh-CN", { timeZone: "Asia/Shanghai", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false }).format(new Date(ts));
}

$("m1").onclick = () => { ui.view = "single"; render(); };
$("m4").onclick = () => { ui.view = "wall"; render(); };
$("m3").onclick = () => { ui.view = "kline"; render(); };
$("cycle").onclick = () => { ui.cycle = !ui.cycle; $("cycle").classList.toggle("on", ui.cycle); };
$("reload").onclick = async () => { try { snap = await loadSnapshot(); render(); } catch (e) { /* noop */ } };
$("full").onclick = () => { if (!document.fullscreenElement) document.documentElement.requestFullscreen(); else document.exitFullscreen(); };
$("gear").onclick = () => { if (!$("drawer").innerHTML) renderDrawer(); $("drawer").classList.add("show"); };
$("deck").addEventListener("click", (e) => {
  if (e.target.closest(".ctrl")) e.stopPropagation();
  const btn = e.target.closest("[data-save]");
  if (!btn) return;
  const form = btn.closest(".ctrl");
  if (form) saveControl(btn.dataset.save, form);
});
document.body.addEventListener("click", (e) => {
  const card = e.target.closest("[data-ch]");
  if (card && !e.target.closest("a, .ctrl")) { ui.ch = card.dataset.ch; ui.view = "single"; render(); }
});
document.addEventListener("keydown", (e) => {
  if (e.target.matches("input,textarea")) return;
  if (e.key === "1") { ui.view = "single"; render(); }
  if (e.key === "4") { ui.view = "wall"; render(); }
  if (e.key === "3") { ui.view = "kline"; render(); }
});
setInterval(() => { const el = $("clock"); if (el) el.textContent = clock() + " (UTC+8)"; }, 1000);
setInterval(() => {
  if (!(ui.cycle && ui.view === "single" && snap?.channels?.length)) return;
  const ids = snap.channels.map((c) => c.id);
  ui.ch = ids[(ids.indexOf(ui.ch) + 1) % ids.length];
  render();
}, 12000);
setInterval(() => {
  if (ui.view !== "kline") return;
  loadK();
  refreshStaticTickers();
}, 20000);

function rollCandle(book) {
  if (ui.view !== "kline" || !book || !book.connected) return;
  const pxv = Number(book.last[ui.sym]);
  if (rollLastBar(kbars, pxv, Date.now())) drawK();
}

function restoreBars() {
  if (!restBars.length) return;
  kbars = restBars.map((b) => ({ ...b }));
  if (ui.view === "kline") drawK();
}

function touchList(book) {
  if (!okxList || !book || !book.connected) return;
  for (const row of okxList) {
    const last = Number(book.last[row.instId]);
    if (!(last > 0)) continue;
    row.last = last;
    const open = Number(book.open24h[row.instId]);
    if (open > 0) row.chg = (last - open) / open;
  }
}

renderDrawer();
let seenSnap = false;
const quotes = watchQuotes({
  extraInstIds: () => (ui.sym ? [ui.sym] : []),
  onUpdate(pack) {
    const incoming = pack.view || pack.raw;
    if (incoming) {
      seenSnap = true;
      snap = incoming;
    } else if (!snap) {
      return;
    }
    if (pack.reason === "tick") {
      touchList(pack.book);
      rollCandle(pack.book);
      return;
    }
    const quiet = pack.reason === "snapshot" && pack.diff && !pack.diff.first && !pack.diff.generated && !pack.diff.opens.length && !pack.diff.closes.length;
    if (pack.reason === "snapshot" && pack.diff) announce(pack.diff, pack.hhmm);
    if (quiet) return;
    render();
    if (pack.status === "down") restoreBars();
    else if (ui.view === "kline" && kbars.length) drawK();
  },
});
render();
loadSnapshot().then((s) => {
  if (seenSnap) return;
  snap = s;
  render();
}).catch(() => {
  if (seenSnap) return;
  render();
});
