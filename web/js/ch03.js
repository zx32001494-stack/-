import { loadSnapshot, post } from "./api.js";
import { watchQuotes } from "./quote.js";
import { esc, num, u, pct, px, cls, compactUsd, clock } from "./fmt.js";

const ui = { tab: localStorage.getItem("ch03-tab") || "radar", sym: "BTC-USDT-SWAP", pos: 0, filter: "全部", q: "", book: null };
let snap = null;
let agentIx = 0;
const $ = (id) => document.getElementById(id);

function ch() { return (snap?.channels || []).find((c) => c.id === "ch03"); }

function render() {
  const c = ch();
  if (!c) { $("head").textContent = snap?.booting ? "引擎启动中" : "没有 CH-03 数据"; return; }
  const rt = snap.runtime || {};
  const mode = rt.liveArmed ? "LIVE" : "PAPER";
  const ws = rt.wsConnected ? `WS LIVE · ${rt.wsMsgs || 0}` : "WS 未连接";
  const opens = c.open || [];
  const upl = opens.reduce((s, p) => s + p.upl, 0);
  const syms = opens.slice(0, 2).map((p) => p.symbol).join(" + ") || "—";
  $("head").innerHTML = `
    <div class="sub">OKX 1H双轨 · USDT 永续终端 / OKX USDT-M Terminal ${c.verified ? "" : "· 未验证，自动开仓已关闭"}</div>
    <div class="tools"><span class="chip">VIEW ONLY</span><span class="chip">${mode}</span><span class="chip">QUANT</span><span class="chip ${rt.wsConnected ? "" : "amber"}">${ws}</span></div>
    <div class="tools"><span class="chip">◆ OKX USDT-M</span><span class="chip">$100,000</span><span class="chip">1H V2 · 16 POS</span></div>
    <div>running · ${clock()} UTC+8</div>
    <div class="tools"><span class="chip">SIZER · 1H V2 (8 TREND + 8 PULLBACK · ATR TRAIL)</span>
      <span class="chip">EXECUTOR · ${mode} ${esc(syms)} (${u(upl, 0)})</span></div>
    <div class="big ${cls(c.returnU)}"><span data-live="eq" data-ch="ch03" data-digits="2">${num(c.equity, 2)}</span> <span style="font-size:16px">${c.returnU >= 0 ? "▲" : "▼"} ${u(c.returnU, 2)}</span></div>
    <div class="sub">balance</div>
    <div class="tools"><span>open ${c.openCount}</span><span>closed ${c.nav.closed}</span><span>wins ${c.nav.wins}</span><span>losses ${c.nav.losses}</span></div>
    <div>SCANNER · 1H BTC ${esc(c.scan.btcBias || "FLAT")} · ${c.scan.universe || 0} PERPS → TOP ${c.scan.top || 0}</div>`;
  renderAgents(c);
  renderFlow(c);
  renderDiagram(c);
  renderTiles(c);
  renderTrade(c);
  renderLog(c);
  renderResult(c);
  renderTabs(c);
}

function renderAgents(c) {
  const s = c.scan || {};
  const cards = [
    ["◎", "SCANNER", "SCAN", `all ${s.universe || 0} → liq ${s.liquid || 0} → top ${s.top || 0} (cycle #${s.cycle || 0})`],
    ["▲", "RISK CHECK", "GUARD", `filtered ${s.filtered || 0} · passed ${s.passed || 0} · day ${pct(s.dayPnlPct || 0)}`],
    ["◆", "SIZER", "ADAPT", `1H Dual-Sleeve (8+8) · risk ${(c.riskPct * 100).toFixed(2)}%`],
    ["●", "EXECUTOR", "PAPER", `${c.openCount}/16 open · uPnL ${u(c.floating, 0)}`],
    ["≡", "LOGGER", "SYNC", `execution.log · ${(c.log || []).length} lines · ${c.nav.closed} closed`],
    ["💧", "EQUITY", "MARK", `eq $${num(c.equity, 0)} · fees $${num(c.nav.fees, 1)}`],
  ];
  $("agents").innerHTML = `<div class="sub">AGENTS · ${cards.length} active</div>` + cards.map((a, i) => `<article class="agent ${i === agentIx % cards.length ? "on" : ""}"><div>${a[0]} ${a[1]} <span class="chip">${a[2]}</span></div><div>${esc(a[3])}</div></article>`).join("");
}

function renderFlow(c) {
  const rows = (snap.radar?.ch03 || snap.rows || []).slice(0, 10);
  $("flowstrip").innerHTML = `<div>LIVE FLOW · ${c.scan.universe || 0} → ${c.scan.top || rows.length} · #${c.scan.cycle || 0}</div>
    <div class="tools">${rows.map((r) => `<button type="button" data-sym="${esc(r.instId)}" class="chip">${esc(r.symbol)} ${pct(r.chg24h)} ${r.score != null ? num(r.score, 1) : ""}</button>`).join("")}</div>`;
  $("flowstrip").querySelectorAll("[data-sym]").forEach((b) => b.onclick = () => { ui.sym = b.dataset.sym; renderTrade(c); });
}

function renderDiagram(c) {
  const opens = c.open || [];
  const p = opens.length ? opens[ui.pos % opens.length] : null;
  const posHtml = p
    ? `<div class="node card">$${esc(p.symbol)} ${p.side === "long" ? "LONG" : "SHORT"} ${u(p.upl, 0)}<div class="sub">entry ${px(p.entry)} · ${u(p.rLive, 2)}R live</div></div>`
    : `<div class="node card">当前无在途仓位</div>`;
  $("diagram").innerHTML = `<div class="flow">
      <div class="node card">${c.scan.universe || 0} OKX<div class="sub">SCANNER · TOP ${c.scan.top || 0}</div></div>
      <div class="node card">RISK CHECK<div class="sub">6 GATES</div><div class="stamp">FILTERED ${c.scan.filtered || 0}</div></div>
      ${posHtml}
      <div class="node card">${c.openCount}/16 OPEN<div class="sub">EXECUTOR · 1H V2</div></div>
    </div>
    <svg class="linksvg" viewBox="0 0 600 40"><path d="M20 20 H580" stroke="#39ff88" stroke-dasharray="6 6" fill="none"><animate attributeName="stroke-dashoffset" from="0" to="-40" dur="1.2s" repeatCount="indefinite"/></path></svg>`;
}

function renderTiles(c) {
  $("tiles").innerHTML = `
    <article class="card kpi"><div class="k">FILTERED</div><div class="v">${c.scan.filtered || 0}</div></article>
    <article class="card kpi"><div class="k">OPEN RISK %</div><div class="v">${(c.riskPct * 100).toFixed(2)}%</div></article>
    <article class="card kpi"><div class="k">LOGGER</div><div class="v">${(c.log || []).length}</div></article>
    <article class="card kpi ${c.nav.realized >= 0 ? "g" : ""}"><div class="k">NET PNL</div><div class="v ${cls(c.nav.realized)}">${u(c.nav.realized, 0)}</div></article>`;
}

function renderTrade(c) {
  const opens = c.open || [];
  const p = opens.find((x) => x.instId === ui.sym) || opens[ui.pos % Math.max(opens.length, 1)] || null;
  const chips = opens.map((x, i) => `<button type="button" data-i="${i}" class="chip ${p && x.id === p.id ? "gold" : ""}">${esc(x.symbol)}</button>`).join("");
  if (!p) {
    $("trade").innerHTML = `<div class="chip">OPEN · 0</div><div class="cap">当前无在途仓位</div>${chips}`;
    return;
  }
  const slLabel = p.trail ? `trailing SL · T1·保本锁盈(+0.15R)` : "stop loss";
  $("trade").innerHTML = `<div class="tools"><span class="chip">OPEN · ${opens.length}</span>${chips}</div>
    <div class="big">$${esc(p.symbol)} <span class="pill ${p.side === "long" ? "long" : "short"}">${p.side === "long" ? "LONG 做多" : "SHORT 做空"} ${p.leverage}x</span></div>
    <div class="${cls(p.upl)}">PnL <span data-live="upl" data-pos="ch03:${esc(p.id)}" data-digits="2">${u(p.upl, 2)}</span> · ${u(p.rLive, 2)}R</div>
    <div>entry <span class="mono">${px(p.entry)}</span></div>
    <div>mark (live) <span class="mono" data-live="mark" data-pos="ch03:${esc(p.id)}">${px(p.mark)}</span></div>
    <div>${slLabel} <span class="mono">${esc(p.slText)}</span></div>
    <div>take profit / trail (3.5x ATR · 峰值${u(p.peakR, 2)}R)</div>
    <div>notional / tier ${compactUsd(p.notional)} · ${esc(p.tier || "—")}</div>
    <div>size / margin (${p.leverage}x) ${compactUsd(p.margin)}</div>
    <div class="foot">${esc(p.setup || p.note)} · ${num(p.score, 1)}分 · ${esc(p.instId)}</div>`;
  $("trade").querySelectorAll("[data-i]").forEach((b) => b.onclick = () => { ui.pos = Number(b.dataset.i); ui.sym = opens[ui.pos].instId; renderTrade(c); });
}

function renderLog(c) {
  const lines = c.log || [];
  $("logn").textContent = `${lines.length} lines`;
  $("log").innerHTML = lines.slice(0, 80).map((l) => esc(typeof l === "string" ? l : l.text)).join("\n") + `\n<span class="cursor"></span>`;
}

function renderResult(c) {
  const pctRet = c.returnPct || 0;
  $("result").innerHTML = `<div class="big">${c.nav.wins}W / ${c.nav.losses}L · ${pct(pctRet)} (${u(c.returnU, 2)})</div>
    <div class="sub">START</div><div class="bar"><div style="width:40%;background:#667"></div></div>
    <div class="sub">NOW</div><div class="bar"><div style="width:${Math.max(8, Math.min(100, 50 + pctRet * 100))}%;background:var(--green)"></div></div>`;
}

function rows() {
  return (snap.rows || []).filter((r) => r.er != null || r.score != null || r.quoteVol);
}

function renderTabs(c) {
  const counts = { radar: rows().length, flow: (c.events || []).length + (c.log || []).length };
  $("tabs").innerHTML = `
    <button type="button" data-tab="radar" class="${ui.tab === "radar" ? "on" : ""}">雷达 ${counts.radar}</button>
    <button type="button" data-tab="flow" class="${ui.tab === "flow" ? "on" : ""}">流水 ${c.events.length}</button>
    <button type="button" data-tab="book" class="${ui.tab === "book" ? "on" : ""}">盘口 & 止损</button>
    <button type="button" data-tab="doctor" class="${ui.tab === "doctor" ? "on" : ""}">体检 & 合约</button>`;
  $("tabs").querySelectorAll("button").forEach((b) => b.onclick = () => {
    ui.tab = b.dataset.tab;
    localStorage.setItem("ch03-tab", ui.tab);
    renderTabs(c);
  });
  const panel = $("panel");
  if (panel.dataset.tab === ui.tab && (ui.tab === "book" || ui.tab === "doctor")) return;
  panel.dataset.tab = ui.tab;
  if (ui.tab === "radar") paintRadar();
  else if (ui.tab === "flow") paintFlow(c);
  else if (ui.tab === "book") paintBook();
  else paintDoctor();
}

function paintRadar() {
  let list = rows();
  if (ui.filter === "信号") list = list.filter((r) => r.status === "SIGNAL" || r.status === "HOLD");
  if (ui.filter === "异动") list = list.filter((r) => (r.flags || []).includes("异动榜"));
  if (ui.filter === "费率") list = list.filter((r) => (r.flags || []).includes("极值费率"));
  if (ui.filter === "成交额") list = list.filter((r) => (r.flags || []).includes("成交额Top"));
  const q = ui.q.trim().toLowerCase();
  if (q) list = list.filter((r) => (r.symbol + r.instId).toLowerCase().includes(q));
  $("panel").innerHTML = `<div class="tools">
      ${["全部", "信号", "异动", "费率", "成交额"].map((n) => `<button type="button" data-ff="${n}" class="${ui.filter === n ? "on" : ""}">${n}</button>`).join("")}
      <input id="rq" type="search" placeholder="搜索币种..." value="${esc(ui.q)}" />
    </div>
    <table><thead><tr><th>标的</th><th>现价 / 24h</th><th>成交额 / OI</th><th>指标</th><th>策略</th><th>得分</th><th>状态</th><th>操作</th></tr></thead><tbody>
    ${list.slice(0, 45).map((r) => `<tr>
      <td>${esc(r.symbol)}<div class="sub">${(r.flags || []).map((f) => esc(f)).join(" · ")}</div></td>
      <td class="mono">${px(r.last)} <span class="${cls(r.chg24h)}">${pct(r.chg24h)}</span></td>
      <td>${compactUsd(r.quoteVol)}<div class="sub">${compactUsd(r.oiUsd)}</div></td>
      <td><span class="pill ${r.bias === "UP" ? "long" : "short"}">${esc(r.bias || "—")}</span> RSI ${r.rsi != null ? num(r.rsi, 1) : "—"} · Z ${r.z != null ? num(r.z, 2) : "—"}</td>
      <td>${esc(r.strategy || "")}</td>
      <td>${r.score != null ? `<div class="bar"><div style="width:${Math.min(100, r.score)}%"></div></div>${num(r.score, 1)}` : "—"}</td>
      <td>${esc(r.status || "WATCH")}</td>
      <td><button type="button" data-pick="${esc(r.instId)}">看</button></td>
    </tr>`).join("")}
    </tbody></table>`;
  $("panel").querySelectorAll("[data-ff]").forEach((b) => b.onclick = () => { ui.filter = b.dataset.ff; paintRadar(); });
  const inp = $("rq");
  if (inp) inp.oninput = (e) => { ui.q = e.target.value; paintRadar(); };
  $("panel").querySelectorAll("[data-pick]").forEach((b) => b.onclick = () => { ui.sym = b.dataset.pick; render(); });
}

function paintFlow(c) {
  const events = c.events || [];
  $("panel").innerHTML = `<table><thead><tr><th>时间 (UTC+8)</th><th>事件</th><th>标的</th><th>原因与明细</th><th>盈亏 / 状态</th></tr></thead><tbody>
    ${events.slice(0, 80).map((e) => {
      const kind = e.type === "REJECT" ? "FILTERED" : e.type === "OPEN" ? "ENTER" : "EXIT";
      return `<tr><td class="mono">${fmt(e.ts)}</td><td>${kind}</td><td></td><td>${esc(e.text)}</td><td class="${e.type === "REJECT" ? "dn" : ""}">${e.type === "REJECT" ? "REJECT" : ""}</td></tr>`;
    }).join("") || "<tr><td colspan='5'>还没有流水</td></tr>"}
  </tbody></table>`;
}

async function paintBook() {
  const syms = ["BTC-USDT-SWAP", "ETH-USDT-SWAP", "SOL-USDT-SWAP", "BNB-USDT-SWAP"];
  $("panel").innerHTML = `<div>Opening Bell · OKX · ${clock()} UTC+8</div>
    <div class="tools">${syms.map((s) => `<button type="button" data-bk="${s}" class="${ui.sym === s ? "on" : ""}">${s.split("-")[0]}</button>`).join("")}
      <input id="bk" value="${esc(ui.sym)}" /><button type="button" id="look">查</button></div>
    <div id="bkbody">读取盘口…</div>
    <h4>止损测算</h4>
    <div class="tools">
      <input id="coin" placeholder="Coin" value="${esc(ui.sym)}" />
      <input id="eq" type="number" value="10" step="0.01" />
      <input id="risk" type="number" value="1" step="0.1" />
      <input id="en" type="number" placeholder="Entry" />
      <input id="st" type="number" placeholder="Stop" />
      <button type="button" id="calc">测算</button>
      <button type="button" id="long1">多 -1%</button>
      <button type="button" id="short1">空 +1%</button>
    </div>
    <div id="calcout" class="sub"></div>`;
  const load = async (inst) => {
    ui.sym = inst;
    try {
      const r = await fetch("api/books?instId=" + encodeURIComponent(inst));
      const data = await r.json();
      $("bkbody").innerHTML = `<div>Mid ${data.mid ? px(data.mid) : "—"} · Funding/8h ${data.funding != null ? (data.funding * 100).toFixed(4) + "%" : "—"} · OI ${compactUsd(data.oiUsd)} · Spread ${data.spread != null ? (data.spread * 10000).toFixed(2) + " bps" : "—"}</div>
        <table><tr><th>带宽</th><th>BID USD</th><th>ASK USD</th></tr>
        ${(data.bands || []).map((b) => `<tr><td>±${b.bps} bps</td><td>${compactUsd(b.bidUsd)}</td><td>${compactUsd(b.askUsd)}</td></tr>`).join("")}
        </table>`;
    } catch (e) {
      $("bkbody").textContent = "盘口需要本地引擎代理 OKX";
    }
  };
  $("panel").querySelectorAll("[data-bk]").forEach((b) => b.onclick = () => load(b.dataset.bk));
  $("look").onclick = () => load($("bk").value.trim());
  const calc = () => {
    const equity = Number($("eq").value);
    const risk = Number($("risk").value) / 100;
    const entry = Number($("en").value);
    const stop = Number($("st").value);
    if (!equity || !entry || !stop || entry === stop) { $("calcout").textContent = "请填权益、风险%、入场和止损"; return; }
    const dist = Math.abs(entry - stop) / entry;
    const budget = equity * risk;
    const notional = budget / dist;
    const stressLoss = notional * dist * 2;
    $("calcout").textContent = `风险预算 $${budget.toFixed(0)} · 名义止损仓位 $${notional.toFixed(0)}（亏 $${budget.toFixed(0)}） · 压力止损（2 倍距离）亏 $${stressLoss.toFixed(0)}`;
  };
  $("calc").onclick = calc;
  $("long1").onclick = () => { const en = Number($("en").value) || 100; $("en").value = en; $("st").value = (en * 0.99).toPrecision(6); calc(); };
  $("short1").onclick = () => { const en = Number($("en").value) || 100; $("en").value = en; $("st").value = (en * 1.01).toPrecision(6); calc(); };
  load(ui.sym);
}

function paintDoctor() {
  const d = snap.doctor || { checks: [] };
  const local = snap.runtime?.local;
  $("panel").innerHTML = `<div class="tools"><strong>Desk Doctor</strong> <span>${d.pass || 0} pass, ${d.warn || 0} warn, ${d.fail || 0} fail</span> ${local ? `<button type="button" id="ref">刷新</button>` : ""}</div>
    ${(d.checks || []).map((c) => `<div>${c.level === "pass" ? "●" : c.level === "warn" ? "▲" : "✕"} ${esc(c.name)} <span class="sub">${esc(c.detail)}</span></div>`).join("") || "<div class='cap'>体检还没跑</div>"}
    <h4>OKX 全量合约搜索</h4>
    <input id="find" placeholder="输入币种，如 PEPE / BNB / WIF..." style="width:100%" />
    <div class="sub">覆盖快照里的 OKX USDT 永续列表</div>
    <div id="found"></div>
    <h4>Journal</h4>
    <div class="logbox" style="height:160px">${(ch()?.closed || []).slice(0, 40).map((t) => `${esc(t.closedText)} ${esc(t.symbol)} ${esc(t.reason)} net ${u(t.netPnl, 1)} R ${u(t.R, 2)} fees ${num(t.fees, 2)} process clean`).join("\n")}</div>`;
  const ref = $("ref");
  if (ref) ref.onclick = async () => { try { await post("api/scan", {}); } catch (e) { /* ignore */ } };
  $("find").oninput = (e) => {
    const q = e.target.value.trim().toLowerCase();
    const hits = (snap.universe || []).filter((r) => !q || (r.symbol + r.instId).toLowerCase().includes(q)).slice(0, 20);
    $("found").innerHTML = hits.map((r) => `<div class="srow"><span>${esc(r.instId)}</span><span>${px(r.last)}</span><span class="${cls(r.chg)}">${pct(r.chg)}</span></div>`).join("");
  };
}

function fmt(ts) {
  if (!ts) return "";
  return new Intl.DateTimeFormat("zh-CN", { timeZone: "Asia/Shanghai", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false }).format(new Date(ts));
}

setInterval(() => { agentIx++; const c = ch(); if (c && snap) { renderAgents(c); if ((c.open || []).length) { ui.pos++; renderDiagram(c); } } }, 3000);
let seenSnap = false;
watchQuotes({
  onUpdate(pack) {
    seenSnap = true;
    snap = pack.view || pack.raw;
    if (pack.reason === "tick") return;
    const quiet = pack.reason === "snapshot" && pack.diff && !pack.diff.first && !pack.diff.generated && !pack.diff.opens.length && !pack.diff.closes.length;
    if (quiet) return;
    render();
  },
});
loadSnapshot().then((s) => { if (!seenSnap) { snap = s; render(); } }).catch(() => { if (!seenSnap) $("head").textContent = "无法读取快照"; });
