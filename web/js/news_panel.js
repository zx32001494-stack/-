/* 一号 · 消息与市场异动实时面板（只读 /api/news-panel 与 /api/arena，纯代码规则，不接 AI） */
(() => {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const st = { data: null, filter: "all", local: null, arena: null };
  const pct = (x) => (x === null || x === undefined) ? "—" : (Number(x) > 0 ? "+" : "") + Number(x).toFixed(2) + "%";
  const vr = (x) => (x === null || x === undefined) ? "—" : Number(x).toFixed(2);
  const pc = (x) => Number(x) > 0 ? "up" : Number(x) < 0 ? "dn" : "";
  const sgn = (x) => (Number(x) > 0 ? "+" : "") + Number(x).toFixed(2);
  const fmt = (x, d = 2) => (x === null || x === undefined || Number.isNaN(Number(x))) ? "—" : Number(x).toFixed(d);

  async function isLocal() {
    if (st.local !== null) return st.local;
    try { const r = await fetch("api/health", { cache: "no-store" }); st.local = r.ok; } catch { st.local = false; }
    return st.local;
  }

  // 方向：按引擎给出的纯代码评分判断；评分接近 0 视为中性
  function dirOf(x) {
    const has = x.impacts && x.impacts.length;
    const s = Number(x.score) || 0;
    if (!has || Math.abs(s) < 0.05) return { cls: "neu", txt: "中性" };
    return s > 0 ? { cls: "bull", txt: "看涨" } : { cls: "bear", txt: "看跌" };
  }

  function renderSurge(s) {
    const lamp = $("sg-lamp");
    lamp.className = "sg-lamp " + (s.regime || "unknown");
    $("sg-state").textContent = s.label || "—";
    let meta = "检查 " + esc(s.checkedAt ? String(s.checkedAt).slice(5) : "—");
    if (s.cooldownSec !== null && s.cooldownSec !== undefined) {
      const m = Math.floor(s.cooldownSec / 60), sec = s.cooldownSec % 60;
      meta = "冷却剩余 " + m + "分" + String(sec).padStart(2, "0") + "秒<br>" + meta;
    }
    if (s.dataOk === false) meta += "<br>行情数据异常";
    $("sg-meta").innerHTML = meta;
    $("sg-detail").textContent = s.detail ? "触发详情：" + s.detail : (s.regime === "normal" ? "BTC/ETH 未出现放量急涨 / 急跌，正常开仓规则生效" : "");
    $("sg-body").innerHTML = (s.markets || []).map((m) =>
      "<tr><td class='l'><b>" + esc(m.sym) + "</b></td>" +
      "<td class='" + pc(m.ret5) + "'>" + pct(m.ret5) + "</td><td>" + vr(m.vr5) + "</td>" +
      "<td class='" + pc(m.ret15) + "'>" + pct(m.ret15) + "</td><td>" + vr(m.vr15) + "</td>" +
      "<td class='" + pc(m.ret30) + "'>" + pct(m.ret30) + "</td><td>" + vr(m.vr30) + "</td></tr>").join("") ||
      "<tr><td colspan='7' class='l sub'>暂无行情数据</td></tr>";
    const t = s.thresholds || {};
    $("sg-rules").textContent = t.m5 ? ("触发阈值：5m " + t.m5 + " · 15m " + t.m15 + " · 30m " + t.m30 + " · " + t.hold + "。急涨保护：禁开空；急跌保护：禁开多。") : "";
    const g = $("g-surge");
    if (g) {
      g.textContent = s.label || "暂无";
      g.className = "v " + (s.regime === "normal" ? "up" : s.regime === "bear_dump" ? "dn" : s.regime === "bull_surge" ? "warn" : "");
      const mk = (s.markets || []).map((m) => m.sym + " 15m " + pct(m.ret15)).join(" · ");
      $("g-surge-s").textContent = (mk || "暂无行情数据") + (s.checkedAt ? " · 检查 " + String(s.checkedAt).slice(5) : "");
    }
  }

  function renderScores(n) {
    const rows = n.scores || [];
    $("np-scores").innerHTML = rows.length ? rows.map((r) => {
      const c = r.score > 0 ? "bull" : r.score < 0 ? "bear" : "neu";
      const t = r.score > 0 ? "看涨" : r.score < 0 ? "看跌" : "中性";
      return "<div class='sc-cell " + c + "'><span>" + esc(r.sym) + "</span><b class='dir " + c + "'>" + t + " " + sgn(r.score) + "</b></div>";
    }).join("") : "<div class='sub'>暂无：当前窗口内没有有效消息面评分</div>";
    $("np-scores-note").textContent = "引擎评分 " + (n.engineFetchedAt ? String(n.engineFetchedAt).slice(5) : "—") + " · 强消息 ±" + (n.strong ?? 2.5);
    const ck = n.checks || [];
    $("np-checks").innerHTML = ck.length ? ck.map((c) =>
      "<div class='chk'><span class='s'>" + esc(c.sym) + "</span><span class='dir " + (c.side === "long" ? "bull" : c.side === "short" ? "bear" : "neu") + "'>" + (c.side === "long" ? "看涨" : c.side === "short" ? "看跌" : "—") + "</span>" +
      "<span><span class='vtag " + esc(c.status) + "'>" + esc(c.statusCn) + "</span></span><span class='why'>" + esc(c.why || "") + "</span></div>").join("")
      : "<div class='sub'>暂无强消息标的需要量价验证</div>";
    const g = $("g-news");
    if (g) {
      if (!rows.length) { g.textContent = "暂无"; g.className = "v"; $("g-news-s").textContent = "当前窗口内没有有效消息评分"; return; }
      const strong = Number(n.strong ?? 2.5);
      const bull = rows.filter((r) => Number(r.score) >= strong);
      const bear = rows.filter((r) => Number(r.score) <= -strong);
      const top = rows[0];
      if (bear.length > bull.length) { g.textContent = "偏空"; g.className = "v dn"; }
      else if (bull.length > bear.length) { g.textContent = "偏多"; g.className = "v up"; }
      else if (bull.length) { g.textContent = "多空分歧"; g.className = "v warn"; }
      else { g.textContent = "无明显方向"; g.className = "v"; }
      const names = (a) => a.slice(0, 4).map((r) => r.sym + " " + sgn(r.score)).join("、");
      $("g-news-s").textContent = "强消息：偏多 " + bull.length + " 个" + (bull.length ? "（" + names(bull) + "）" : "") +
        " · 偏空 " + bear.length + " 个" + (bear.length ? "（" + names(bear) + "）" : "") + " · 最强 " + top.sym + " " + sgn(top.score);
    }
  }

  function renderEvents(ev) {
    $("np-events").innerHTML = (ev && ev.length) ? ev.slice(0, 8).map((e) =>
      "<div class='ev-row'><span class='t'>" + esc(e.t) + "</span><span><span class='vtag " + (e.tag === "防利好出货" || e.tag === "逆向拦截" ? "divergence" : e.tag === "消息顺势开仓" ? "confirmed" : "") + "'>" + esc(e.tag) + "</span> " + esc(String(e.msg).replace(/^\[[A-Z_]+\]\s*/, "")) + "</span></div>").join("")
      : "<div class='sub'>暂无消息面 / 异动风控事件</div>";
  }

  function renderFeed(n) {
    const all = n.items || [];
    let items = all.slice();
    const f = st.filter;
    if (f === "sig") items = items.filter((x) => x.tier === "T1" || x.tier === "T2");
    else if (f !== "all") items = items.filter((x) => x.category === f);
    items = items.slice(0, 30); // 保持时间顺序（新→旧）
    $("feed-count").textContent = all.length ? ("显示 " + items.length + " / " + all.length + " 条 · 近 3 小时") : "暂无消息";
    $("feed-body").innerHTML = items.map((x) => {
      const d = dirOf(x);
      const tier = (x.tier === "T1" || x.tier === "T2") ? x.tier : "";
      const imp = (x.impacts || []).slice(0, 4).map((i) => "<span class='dir " + (i.w > 0 ? "bull" : "bear") + "'>" + esc(i.sym) + " " + (i.w > 0 ? "看涨" : "看跌") + "</span>").join(" ");
      const main = x.titleZh || x.title;
      const sub = x.titleZh ? x.title : "";
      return "<tr class='" + (x.noise ? "noise" : "") + "'><td class='m'>" + esc(x.time) + "</td>" +
        "<td><span class='dirbadge " + d.cls + "'>" + d.txt + "</span>" + (d.cls !== "neu" ? "<div class='dsc m'>" + sgn(x.score) + "</div>" : "") + "</td>" +
        "<td><div class='ttl'>" + (tier ? "<span class='tier " + tier + "'>" + tier + "</span> " : "") + esc(main) + "</div>" +
        (sub ? "<div class='ttl-en'>" + esc(sub) + "</div>" : "") +
        "<div class='lbl'><span class='cat " + esc(x.category) + "'>" + esc(x.category) + "</span> " + esc(x.source) + ((x.labels || []).length && !x.noise ? " · " + esc((x.labels || []).join(" / ")) : "") + "</div></td>" +
        "<td class='imp'>" + (imp || "<span class='sub'>—</span>") + "</td></tr>";
    }).join("") || "<tr><td colspan='4' class='sub'>暂无符合条件的消息</td></tr>";
  }

  function renderDirectional(n) {
    const box = $("dir-list");
    if (!box) return;
    const rows = (n.items || []).filter((x) => dirOf(x).cls !== "neu").slice(0, 8);
    $("dir-count").textContent = rows.length ? rows.length + " 条 · 近 3 小时" : "暂无";
    box.innerHTML = rows.length ? rows.map((x) => {
      const d = dirOf(x);
      const imp = (x.impacts || []).slice(0, 4).map((i) => "<span class='dir " + (i.w > 0 ? "bull" : "bear") + "'>" + esc(i.sym) + "</span>").join(" ");
      return "<div class='dir-item'><span class='m'>" + esc(x.time) + "</span><span class='dirbadge " + d.cls + "'>" + d.txt + "</span>" +
        "<span class='dt' title='" + esc(x.title) + "'>" + esc(x.titleZh || x.title) + "<span class='lbl'> · " + esc(x.source) + "</span></span>" +
        "<span class='imp'>" + imp + "</span></div>";
    }).join("") : "<div class='sub'>暂无：近 3 小时没有带方向判断的消息</div>";
  }

  function renderSources(n) {
    const ok = new Set(n.sourcesOk || []);
    const all = ["Cointelegraph", "CryptoSlate", "The Block", "CNBC Top", "WSJ Markets", "Yahoo Finance", "CNBC Economy"];
    const bad = (n.errors || []).map((e) => String(e).split(":")[0]);
    $("np-src").innerHTML = "<span class='sub'>" + ok.size + "/" + (n.sourceCount || 7) + " 源在线 · 抓取 " + esc(n.fetchedAt ? String(n.fetchedAt).slice(5) : "—") + " 北京</span>" +
      all.map((s) => "<span class='src-pill " + (ok.has(s) ? "ok" : bad.includes(s) ? "bad" : "") + "'>" + esc(s) + "</span>").join("");
  }

  // 顶部一览：持仓 + 趋势门槛（只读账本视图 /api/arena）
  function renderGlance(d) {
    const box = $("g-pos");
    if (!box) return;
    if (!d) { box.innerHTML = "<span class='sub'>暂无数据</span>"; return; }
    const pos = d.openPositions || [];
    box.innerHTML = pos.length ? pos.map((p) =>
      "<div class='gp'><b>" + esc(p.symbol) + "</b><span class='dir " + (p.side === "long" ? "bull" : "bear") + "'>" + (p.side === "long" ? "多" : "空") + " " + esc(p.leverage || "") + "x</span>" +
      "<span class='mono " + pc(p.unrealizedNet) + "'>" + (Number(p.unrealizedNet) > 0 ? "+" : "") + fmt(p.unrealizedNet, 3) + " U</span></div>").join("")
      : "<div class='v'>空仓</div><div class='s'>当前没有持仓 · 浮盈 " + fmt(d.floatPnl) + " U</div>";
    const th = ((d.arena || {}).thinking) || [];
    const hits = th.filter((x) => /HTF_GATE|4H\/日线/.test(String(x.msg || "")));
    const gs = $("g-gate-s");
    if (gs) gs.textContent = "只有 4 小时与日线趋势都和开仓方向一致才允许新开仓" + (hits.length ? " · 最近拦截 " + hits[0].t + "：" + String(hits[0].msg).replace("[HTF_GATE] ", "") : " · 近期记录中暂无门槛拦截");
  }

  function render(d) {
    renderSurge(d.surge || {});
    renderScores(d.news || {});
    renderEvents(d.events || []);
    renderFeed(d.news || {});
    renderDirectional(d.news || {});
    renderSources(d.news || {});
  }

  async function tick() {
    try {
      if (await isLocal()) {
        const r = await fetch("api/news-panel", { cache: "no-store" });
        if (!r.ok) throw new Error("news-panel " + r.status);
        st.data = await r.json();
        try { const a = await fetch("api/arena", { cache: "no-store" }); st.arena = a.ok ? await a.json() : null; } catch { st.arena = null; }
      } else {
        // 静态托管：从账本快照读取引擎发布的消息面与异动状态
        const cfg = window.OKX_BOARD || {};
        const r = await fetch((cfg.snapshotURL || "data/snapshot.json") + "?t=" + Date.now(), { cache: "no-store" });
        const snap = await r.json();
        const led = snap.challenge100 || {};
        st.arena = led;
        // 推送脚本附带的本机 /api/news-panel 完整结果（消息标题、方向、评分、异动 markets、事件）
        if (snap.newsPanel && typeof snap.newsPanel === "object" && (snap.newsPanel.news || snap.newsPanel.surge)) {
          st.data = snap.newsPanel;
          render(st.data);
          renderGlance(st.arena);
          return;
        }
        const a = led.arena || {};
        const ne = a.newsEngine || {};
        const sg = a.surgeGuard || {};
        st.data = {
          surge: { ...sg, label: { normal: "正常", bull_surge: "急涨保护", bear_dump: "急跌保护" }[sg.regime] || "—", markets: [] },
          news: { ...ne, scores: Array.isArray(ne.scores) ? ne.scores : Object.entries(ne.scores || {}).map(([sym, score]) => ({ sym, score, bias: score > 0 ? "偏多" : score < 0 ? "偏空" : "中性" })).sort((p, q) => Math.abs(q.score) - Math.abs(p.score)), sourceCount: 7, items: (ne.signals || ne.items || []).map((x) => { const im = Object.entries(x.impacts || {}).sort((p, q) => Math.abs(q[1]) - Math.abs(p[1])); return { ...x, impacts: im.map(([sym, w]) => ({ sym, w })), score: im.length ? im[0][1] : 0, bias: im.length ? (im[0][1] > 0 ? "偏多" : "偏空") : "中性", verify: [] }; }) },
          events: [],
        };
      }
      render(st.data);
      renderGlance(st.arena);
    } catch (e) {
      $("np-src").innerHTML = "<span class='src-pill bad'>消息面读取失败</span>";
    }
  }

  window.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll("#feed-filter .btn").forEach((b) => b.onclick = () => {
      st.filter = b.dataset.f;
      document.querySelectorAll("#feed-filter .btn").forEach((x) => x.classList.toggle("on", x === b));
      if (st.data) renderFeed(st.data.news || {});
    });
    tick(); setInterval(tick, 15000);
  });
})();
