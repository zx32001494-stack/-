import { loadSnapshot, post } from "./api.js";
import { watchQuotes } from "./quote.js";
import { esc, num, u, pct, px, cls, compactUsd, clock } from "./fmt.js";
import { equityChart, progressBar } from "./charts.js";

const ui = { tab: localStorage.getItem("ch04-tab") || "scan", strat: "ema_atr_trend", bar: "1H", inst: "BTC-USDT-SWAP" };
let snap = null;
const $ = (id) => document.getElementById(id);
function ch() { return (snap?.channels || []).find((c) => c.id === "ch04"); }
const local = () => !!snap?.runtime?.local;

function render() {
  const c = ch();
  if (!c) { $("head").textContent = "等待神盾20数据"; return; }
  const rt = snap.runtime || {};
  const scanIn = 30;
  $("head").innerHTML = `
    <div class="tools"><span class="chip">${rt.local ? "SSE 实时连线" : "快照"}</span><span class="chip">${rt.liveArmed ? "实盘已武装" : "👁 只读实时观摩 · 纸面"}</span></div>
    <h2 style="margin:6px 0">神盾20 (Aegis-20) · 全天候量化交易台 ${c.verified ? "" : "<span class='chip amber'>未验证</span>"}</h2>
    <div>OKX 合约高持仓扫描 → 5 层量化共振 → 自动执行与风控盯盘</div>
    <div class="chip">轮次 #${c.scan.cycle || snap.runtime?.cycle || 0} · 距下次全市场高持仓扫描 ${scanIn}s · ${clock()} (UTC+8)</div>`;
  const oiTop = (snap.rows || []).filter((r) => r.oiUsd).slice(0, 12);
  const oiSum = oiTop.reduce((s, r) => s + (r.oiUsd || 0), 0);
  const longs = (c.open || []).filter((p) => p.side === "long").length;
  const shorts = (c.open || []).filter((p) => p.side === "short").length;
  const notional = (c.open || []).reduce((s, p) => s + (p.notional || 0), 0);
  const margin = (c.open || []).reduce((s, p) => s + (p.margin || 0), 0);
  const lev = c.equity ? notional / c.equity : 0;
  const opps = snap.opps || [];
  $("kpis").innerHTML = `
    <article class="card kpi"><div class="k">账户总权益</div><div class="v" data-live="eq" data-ch="ch04">${num(c.equity, 0)}</div><div class="s">总收益率 <span data-live="ret" data-ch="ch04">${pct(c.returnPct)}</span> · 初始 ${num(c.base || 10, 2)} U</div></article>
    <article class="card kpi ${cls(c.floating)}"><div class="k">当前持仓浮盈/浮亏</div><div class="v" data-live="flt" data-ch="ch04">${u(c.floating, 0)}</div><div class="s">OKX 实时同步 ${esc(c.lastSync)}</div></article>
    <article class="card kpi"><div class="k">累计已实现盈亏</div><div class="v">${u(c.nav.realized, 0)}</div><div class="s">已平仓 ${c.nav.closed} 笔 · 胜率 ${((c.nav.winRate || 0) * 100).toFixed(1)}%</div></article>
    <article class="card kpi"><div class="k">已开仓位 / 总风险敞口</div><div class="v">${c.openCount} / 5 仓 (${lev.toFixed(2)}x)</div><div class="s">总敞口 ${compactUsd(notional)} · 占保证金 ${pct(c.equity ? margin / c.equity : 0)}</div></article>
    <article class="card kpi"><div class="k">OKX Top 高持仓 OI / 交易机会</div><div class="v">${compactUsd(oiSum)}</div><div class="s">${opps.length} 机会 · Top ${oiTop.length}/${c.scan.universe || "—"} · 多 ${longs} / 空 ${shorts}</div></article>`;
  $("curvebox").innerHTML = `<h3 style="margin:0">资产净值走势</h3><div class="sub">含浮动盈亏 · ${c.sampleCount} pts</div><div class="curve-wrap"><canvas id="cv"></canvas></div>
    <div class="foot">🛡️ 利润护盾：单笔 18% × 3x · ROE+4.5%保本 · T1止盈35%+锁盈 · T2再止盈35% · 峰值≥6%ROE追踪锁65–75%利润</div>`;
  equityChart($("cv"), c.curve, { baseline: c.base || 10, band: c.band });
  paintPositions(c);
  paintHub();
  paintOpps(c);
  paintMatrix();
  paintLedger(c);
  paintRules();
  paintOps(c);
}

function paintPositions(c) {
  const rows = c.open || [];
  $("positions").innerHTML = `<h3>已开仓位实时浮盈浮亏</h3>` + (rows.length ? `<table><thead><tr><th>合约/方向</th><th>开仓价 → 实时标记价</th><th>名义仓位</th><th>SL / TP1 / TP2</th><th>实时浮盈 / ROE</th><th></th></tr></thead><tbody>
    ${rows.map((p) => `<tr>
      <td>${esc(p.id)} · ${esc(p.setup || "神盾")}<div>${esc(p.instId)} ${p.side === "long" ? "多" : "空"} ${p.be ? "🛡️ 保本护盾" : ""}</div></td>
      <td class="mono">${px(p.entry)} → <span data-live="mark" data-pos="ch04:${esc(p.id)}">${px(p.mark)}</span></td>
      <td>${compactUsd(p.notional)}<div class="sub">${p.leverage}x / 保证金 ${compactUsd(p.margin)}</div></td>
      <td data-live="bar" data-pos="ch04:${esc(p.id)}">${progressBar(p.progress)}<div class="sub">${px(p.sl)} / ${px(p.tp1)} / ${px(p.tp2)} · <span data-prog>${((p.progress || 0) * 100).toFixed(0)}%</span></div></td>
      <td class="${cls(p.upl)}"><span data-live="upl" data-pos="ch04:${esc(p.id)}">${u(p.upl, 1)}</span><div class="sub"><span data-live="roe" data-pos="ch04:${esc(p.id)}">${pct(p.roe)}</span> · 峰${pct(p.peakRoe)}</div></td>
      <td>${local() ? `<button type="button" data-x="${esc(p.id)}">平仓</button>` : ""}</td>
    </tr>`).join("")}
  </tbody></table>` : `<div class="cap">当前没有神盾持仓</div>`);
  $("positions").querySelectorAll("[data-x]").forEach((b) => b.onclick = () => post("api/close", { channel: "ch04", id: b.dataset.x }));
}

function paintHub() {
  const mods = snap.modules || [];
  const online = mods.filter((m) => m.status !== "停用").length;
  const layers = ["智能体/研判", "学习", "信号", "回测", "下单"];
  $("hub").innerHTML = `<div class="tools"><h3 style="margin:0">5 层引擎星图</h3><span class="chip">${online} / ${mods.length} 在线</span></div>
    <div class="starhub" id="star"></div>
    <div class="foot">流转路径：高持仓扫描 → 信号提取 → 量化学习 → 多因子研判 → 回测确认 → 策略自动执行 · 自动轮询 5m · 浮盈 20s</div>
    <div class="logbox" style="height:120px;background:transparent">${(ch()?.events || []).slice(0, 12).map((e) => `<div><span class="chip">${esc(e.tag || "信号")}</span> ${esc(e.text)}</div>`).join("")}</div>`;
  const host = $("star");
  const w = host.clientWidth || 820;
  const h = host.clientHeight || 640;
  const cx = w / 2;
  const cy = h / 2;
  const R = Math.min(250, Math.max(56, Math.min(w / 2 - 82, (h / 2 - 78) / 0.82)));
  host.innerHTML = `<div class="card" style="position:absolute;left:${cx - 70}px;top:${cy - 36}px;width:140px;text-align:center;padding:10px">神盾雷达<br><span class="sub">${online} 模块</span></div>` +
    mods.map((m, i) => {
      const a = -Math.PI / 2 + (i / mods.length) * Math.PI * 2;
      const x = cx + Math.cos(a) * R - 66;
      const y = cy + Math.sin(a) * (R * 0.82) - 36;
      const layerNo = layers.indexOf(m.layer) + 1;
      return `<article class="card sat" style="left:${x}px;top:${y}px"><div class="mono">${String(i + 1).padStart(2, "0")}</div><strong>${esc(m.name)}</strong><div class="chip">${esc(m.layer)}</div><div>● ${esc(m.status)}</div><div class="pop card">${esc(m.desc)}<div class="sub">层 ${layerNo}</div></div></article>`;
    }).join("");
}

function paintOpps(c) {
  const list = snap.opps || [];
  const margin = (c.config?.marginPct || 0.18) * c.equity;
  $("opps").innerHTML = `<div class="tools"><h3 style="margin:0">高置信度交易机会</h3><span class="chip">${list.length} 个可交易机会</span></div>
    <div class="grid3">${list.slice(0, 9).map((o) => `<article class="card rcard">
      <div><strong>${esc(o.symbol)}</strong> <span class="sub">${esc(o.instId)}</span> · OI ${compactUsd(o.oiUsd)}</div>
      <span class="pill ${o.side === "long" ? "long" : "short"}">${o.side === "long" ? "LONG" : "SHORT"} · ${num(o.score, 1)}分</span>
      ${o.held ? `<span class="chip amber">持仓中</span>` : ""}
      <div class="sub">参考入场 ${px(o.entry)} · 止损 SL ${px(o.sl)} · TP1 (1.5R/2.5%) ${px(o.tp1)} · TP2 (3.0R/5%) ${px(o.tp2)}</div>
      <div class="mono" style="font-size:12px">${esc(o.evidence)}</div>
      <div class="sub">建议仓位: ${compactUsd(margin)} · Funding ${o.funding != null ? (o.funding * 100).toFixed(4) + "%" : "—"}</div>
    </article>`).join("") || "<div class='cap'>本轮没有置信度 ≥ 56 的机会</div>"}</div>`;
}

function paintMatrix() {
  const rows = (snap.rows || []).filter((r) => r.oiUsd).slice(0, 40);
  $("matrix").innerHTML = `<h3>OKX USDT 永续 高持仓量 实时扫描矩阵</h3>
    <table><thead><tr><th>#</th><th>合约/标记价</th><th>OI (USD) & 4h</th><th>OI/Vol · 资金流</th><th>费率 / 多空比</th><th>趋势 L/S · 形态</th><th>方向 · Hurst · 24h预测</th><th>最佳 1h 回测</th><th>方向 & 置信度</th></tr></thead><tbody>
    ${rows.map((r, i) => `<tr data-open="${esc(r.instId)}" style="cursor:pointer">
      <td>${i + 1}</td>
      <td>${esc(r.symbol)} <span class="mono">${px(r.last)}</span><div class="${cls(r.chg24h)}">${pct(r.chg24h)} · ${esc(r.instId)}</div></td>
      <td>${compactUsd(r.oiUsd)} <span class="${cls(r.oiChg4h)}">${r.oiChg4h != null ? pct(r.oiChg4h) : ""}</span><div class="sub">${(r.sparkOi || []).length ? "▁▃▅" : ""}</div></td>
      <td>${r.quoteVol ? (r.oiUsd / r.quoteVol).toFixed(2) : "—"}<div>${esc(r.flow || "—")}</div></td>
      <td>${r.funding != null ? (r.funding * 100).toFixed(4) + "%" : "—"}<div class="sub">${r.lsRatio != null ? num(r.lsRatio, 2) : "—"}</div></td>
      <td>L${r.trendL ?? "—"} / S${r.trendS ?? "—"}<div class="sub">${esc(r.pattern || "")}</div></td>
      <td>${esc(r.bias || "—")} · ${r.hurst != null ? num(r.hurst, 3) : "—"}<div class="sub">${r.fcast != null ? pct(r.fcast) : "—"}</div></td>
      <td>${r.bestBt ? `${esc(r.bestBt.name)} SR ${num(r.bestBt.sharpe, 2)} · WR ${pct(r.bestBt.wr)}` : "—"}</td>
      <td><span class="pill ${r.side === "long" ? "long" : r.side === "short" ? "short" : ""}">${r.side ? r.side.toUpperCase() : "WAIT"}</span> ${r.score != null ? num(r.score, 1) : ""}</td>
    </tr>
    <tr id="x-${esc(r.instId)}" hidden><td colspan="9" class="xray"></td></tr>`).join("")}
    </tbody></table>`;
  $("matrix").querySelectorAll("[data-open]").forEach((tr) => tr.onclick = () => {
    const id = tr.dataset.open;
    const box = document.getElementById("x-" + id);
    if (!box) return;
    const open = box.hidden;
    box.hidden = !open;
    if (open) {
      const r = rows.find((x) => x.instId === id);
      box.querySelector("td").innerHTML = xray(r);
    }
  });
}

function xray(r) {
  if (!r) return "";
  const layers = [
    ["信号", `资金流 ${r.flow || "—"} · OI 4h ${r.oiChg4h != null ? pct(r.oiChg4h) : "—"}`],
    ["学习", `组件权重见总览 · 分数 ${r.score != null ? num(r.score, 1) : "—"}`],
    ["研判", `形态 ${r.pattern || "—"} · 趋势 L${r.trendL ?? "—"}/S${r.trendS ?? "—"} · Hurst ${r.hurst != null ? num(r.hurst, 3) : "—"}`],
    ["回测", r.bestBt ? `${r.bestBt.name} SR ${num(r.bestBt.sharpe, 2)} WR ${pct(r.bestBt.wr)} n=${r.bestBt.n}` : "样本不足或尚未计算"],
    ["下单", r.side ? `${r.side} 置信度 ${num(r.score, 1)} · 入场 ${px(r.entry)} SL ${px(r.sl)}` : "观望，未达开仓条件"],
  ];
  return `<strong>${esc(r.instId)} 五层透视</strong>` + layers.map((l, i) => `<div>${i + 1}. ${l[0]} — ${esc(l[1])}</div>`).join("") +
    `<div class="sub">${(r.checks || []).map((c) => `${c.ok ? "●" : "○"} ${esc(c.name)} ${esc(c.detail || "")}`).join(" · ")}</div>`;
}

function paintLedger(c) {
  $("ledger").innerHTML = `<h3>历史平仓成交台账</h3><table><thead><tr><th>ID</th><th>合约/方向</th><th>开仓 → 平仓</th><th>名义价值</th><th>净盈亏 PnL</th><th>平仓原因</th><th>平仓时间 (UTC+8)</th></tr></thead><tbody>
    ${(c.closed || []).slice(0, 80).map((t) => `<tr>
      <td class="mono">${esc(t.id || "#" + t.seq)}</td>
      <td>${esc(t.instId)} ${t.side === "long" ? "多" : "空"}</td>
      <td class="mono">${px(t.entry)} → ${px(t.exit)}</td>
      <td>${compactUsd(t.notional)}</td>
      <td class="${cls(t.netPnl)}">${u(t.netPnl, 1)} (${t.margin ? pct(t.netPnl / (t.margin || 1)) : ""})</td>
      <td>${esc(t.reasonCode || t.reason)}</td>
      <td class="mono">${esc(t.closedText)}</td>
    </tr>`).join("")}
  </tbody></table>`;
}

function paintRules() {
  $("rules").innerHTML = `<div class="tools"><h3 style="margin:0">自动化风控规则</h3><span class="chip">AUTO-PILOT</span></div>
    <ol>
      <li>100,000 U，18% 保证金 × 3x，初始止损 ≤ 3.8%，最多 5 仓（同向最多 3）。</li>
      <li>保本护盾：ROE ≥ +4.5%（价格移动 ≥ 1.5%）时，把止损移到入场价 ± 0.12%。</li>
      <li>TP1 在价格 2.5%（ROE +7.5%）平掉 35%，止损抬到 +0.6%。TP2 在 5.0%（ROE +15%）再平 35%，剩余 30% 的止损移到 TP1。</li>
      <li>峰值 ROE ≥ +6% 后，单向追踪止损锁定峰值利润的 65–75%。</li>
    </ol>`;
}

function paintOps(c) {
  const box = $("ops");
  if (!local()) { box.hidden = true; return; }
  box.hidden = false;
  const active = document.activeElement;
  if (box.dataset.built === "1" && active && box.contains(active)) return;
  box.dataset.built = "1";
  box.innerHTML = `<h3>操作台（仅本机）</h3>
    <div class="tools">
      <button type="button" id="scan">立即全链路扫描</button>
      <button type="button" id="mark">刷新浮盈</button>
      <button type="button" id="auto">自动巡航 ${c.config?.autopilot === false ? "OFF" : "ON"}</button>
      <button type="button" id="reset">重置 $100K</button>
      <label>保证金 % <input id="mp" type="number" step="1" value="${((c.config?.marginPct || 0.18) * 100).toFixed(0)}" style="width:70px" /></label>
      <label>杠杆 <input id="lv" type="number" value="${c.config?.leverage || 3}" style="width:60px" /></label>
    </div>
    <div class="tabs">
      <button type="button" data-tab="scan" class="${ui.tab === "scan" ? "on" : ""}">① 高持仓扫描 & 交易机会</button>
      <button type="button" data-tab="book" class="${ui.tab === "book" ? "on" : ""}">② 历史成交台账 & 风控细则</button>
      <button type="button" data-tab="lab" class="${ui.tab === "lab" ? "on" : ""}">③ 策略工厂</button>
      <button type="button" data-tab="live" class="${ui.tab === "live" ? "on" : ""}">④ 实盘通道</button>
    </div>
    <div id="opbody"></div>`;
  box.querySelectorAll("[data-tab]").forEach((b) => b.onclick = () => {
    ui.tab = b.dataset.tab;
    localStorage.setItem("ch04-tab", ui.tab);
    box.dataset.built = "";
    paintOps(ch());
  });
  $("scan").onclick = () => post("api/scan", {});
  $("mark").onclick = () => post("api/scan", {});
  $("auto").onclick = () => post("api/config", { channel: "ch04", autopilot: c.config?.autopilot === false });
  $("reset").onclick = async () => {
    const text = prompt("输入 重置 以清空神盾20纸面账本");
    if (text === "重置") await post("api/reset", { channel: "ch04", confirm: "重置" });
  };
  $("mp").onchange = (e) => post("api/config", { channel: "ch04", marginPct: Number(e.target.value) / 100 });
  $("lv").onchange = (e) => post("api/config", { channel: "ch04", leverage: Number(e.target.value) });
  const body = $("opbody");
  if (ui.tab === "lab") body.innerHTML = labHtml();
  else if (ui.tab === "live") body.innerHTML = liveHtml();
  else if (ui.tab === "book") body.innerHTML = "<div class='sub'>台账和规则在上方两块。这里是同一份账本的快捷入口。</div>";
  else body.innerHTML = `<div class="sub">机会 ${(snap.opps || []).length} 个 · 矩阵按 OI 排序。点表格行展开五层透视。</div>`;
  if (ui.tab === "lab") bindLab();
}

function labHtml() {
  return `<div class="tools">
      <input id="inst" value="${esc(ui.inst)}" placeholder="BTC-USDT-SWAP" />
      <select id="bar">${["15m", "1H", "4H", "1D"].map((b) => `<option ${b === ui.bar ? "selected" : ""}>${b}</option>`).join("")}</select>
      <select id="st">${["ema_atr_trend", "donchian_break", "macro_pullback"].map((s) => `<option ${s === ui.strat ? "selected" : ""}>${s}</option>`).join("")}</select>
      <button type="button" id="runbt">运行回测 + Tearsheet</button>
      <button type="button" id="rungates">执行 4 道统计检验门</button>
      <button type="button" id="runic">因子 IC 检验</button>
    </div>
    <div id="labout" class="sub">无前视：信号只用当根及之前的 K 线，下一根开盘才成交。</div>
    <h4>research_log.csv</h4><div id="rlog" class="logbox" style="height:120px"></div>`;
}

function bindLab() {
  const read = () => { ui.inst = $("inst").value.trim(); ui.bar = $("bar").value; ui.strat = $("st").value; };
  $("runbt").onclick = async () => {
    read();
    $("labout").textContent = "回测中…";
    const pack = await post("api/ch04/backtest", { instId: ui.inst, bar: ui.bar, strategy: ui.strat });
    $("labout").innerHTML = tear(pack);
    loadLog();
  };
  $("rungates").onclick = async () => {
    read();
    const pack = await post("api/ch04/gates", { instId: ui.inst, bar: ui.bar, strategy: ui.strat });
    const gates = (pack.gates || []).map((g) => `<div>${g.pass ? "● 通过" : "✕ 未过"} ${esc(g.name)} — ${esc(g.detail)}</div>`).join("");
    $("labout").innerHTML = `<div>通过 ${pack.pass || 0} / ${pack.total || 4}</div>${gates}<div class="sub">OOS Audit：训练与样本外分界 70/30</div>`;
    loadLog();
  };
  $("runic").onclick = async () => {
    read();
    const pack = await post("api/ch04/ic", { instId: ui.inst, bar: ui.bar });
    $("labout").textContent = pack.detail || "无结果";
    loadLog();
  };
  loadLog();
}

function tear(p) {
  const eq = (p.equity || []).map((v, i) => ({ t: String(i), eq: v }));
  setTimeout(() => equityChart($("teq"), eq, { baseline: eq[0]?.eq || 10 }), 0);
  return `<div>净利 ${u(p.net, 0)} · 胜率 ${pct(p.winRate)} · PF ${p.pf == null ? "∞" : num(p.pf, 2)} · 回撤 ${pct(p.maxDd)} · 夏普 ${p.sharpe == null ? "—" : num(p.sharpe, 2)} · 索提诺 ${p.sortino == null ? "—" : num(p.sortino, 2)} · ${p.trades} 笔</div>
    <div class="curve-wrap" style="height:160px"><canvas id="teq"></canvas></div>
    <div class="sub">月度 ${(p.monthly || []).map((m) => `${m.month} ${pct(m.ret)}`).join(" · ") || "—"}</div>`;
}

async function loadLog() {
  try {
    const r = await fetch("api/research-log");
    const data = await r.json();
    const el = $("rlog");
    if (el) el.textContent = (data.rows || []).map((row) => `${row.time_utc8} ${row.action} ${row.instId} ${row.strategy} ${row.detail}`).join("\n") || "日志还是空的";
  } catch (e) { /* ignore */ }
}

function liveHtml() {
  const rt = snap.runtime || {};
  return `<p>交易所：OKX。纸面是默认状态。实盘必须在总看板的设置里输入确认语，密钥只留在本机。</p>
    <div>API 状态：${rt.liveArmed ? "已武装" : "未武装 / 纸面"}</div>
    <div class="sub">Webhook：POST api/webhook/signal ，JSON 字段 instId、side、entry、sl、tp1、tp2。默认只记纸面账。</div>
    <div class="warn">不要把密钥提交到 git。GitHub Actions 强制 PAPER_ONLY。</div>`;
}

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
