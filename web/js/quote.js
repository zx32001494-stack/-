/** 静态页：快照轮询 + OKX 公共 WebSocket。本地引擎仍走 SSE，不另开行情套接字。 */

import { subscribe } from "./api.js";
import { marketMode, fetchSwapTickers } from "./okxpublic.js";
import { openPublicWs } from "./okxws.js";
import { applyQuotes, diffSnap, emptyBook, instIds, decisionHhmm } from "./live.js";
import { num, u, pct, px, odo } from "./fmt.js";

const fresh = new Set();

export function isFresh(key) {
  return fresh.has(key);
}

export function watchQuotes(opts) {
  const extra = opts.extraInstIds || (() => []);
  let raw = null;
  let book = emptyBook();
  let status = "idle";
  let mode = "";
  let ws = null;
  let scheduled = false;

  function pack(reason, diff) {
    const liveBook = status === "live" ? book : emptyBook();
    return {
      view: applyQuotes(raw, liveBook),
      raw,
      book: liveBook,
      status,
      mode,
      reason,
      diff: diff || null,
      hhmm: decisionHhmm(raw),
    };
  }

  function emit(reason, diff) {
    const next = pack(reason, diff);
    paintChrome(next);
    if (reason === "tick") paintLive(next.view, next.book);
    if (opts.onUpdate) opts.onUpdate(next);
    paintChallengeLive(next.raw, next.book);
  }

  function sync() {
    if (!ws) return;
    ws.setInstIds(instIds(raw, extra()));
  }

  subscribe((s) => {
    const diff = diffSnap(raw, s);
    raw = s;
    if (diff && !diff.first) rememberFresh(diff);
    emit("snapshot", diff);
    sync();
  });

  marketMode().then((kind) => {
    mode = kind;
    if (kind !== "static") {
      status = "local";
      emit("status", null);
      return;
    }
    status = "connecting";
    emit("status", null);
    startRestQuotes();
    ws = openPublicWs({
      onStatus(st) {
        if (st === "live") {
          status = "live";
          book.connected = true;
          emit("status", null);
          sync();
          return;
        }
        if (st === "connecting") {
          if (status === "down" || status === "connecting") return;
          status = "connecting";
          emit("status", null);
          return;
        }
        if (status === "down") {
          book = emptyBook();
          return;
        }
        status = "down";
        book = emptyBook();
        emit("status", null);
      },
      onTicker(instId, last, open24h) {
        if (status !== "live") return;
        book.last[instId] = last;
        if (open24h > 0) book.open24h[instId] = open24h;
        scheduleTick();
      },
      onMark(instId, mark) {
        if (status !== "live") return;
        book.mark[instId] = mark;
        scheduleTick();
      },
    });
    sync();
  });


  function startRestQuotes() {
    const pull = async () => {
      if (mode !== "static") return;
      try {
        const rows = await fetchSwapTickers();
        let n = 0;
        for (const row of rows) {
          const last = Number(row.last);
          if (!(last > 0) || !row.instId) continue;
          book.last[row.instId] = last;
          n += 1;
        }
        if (!n) return;
        status = "live";
        book.connected = true;
        emit("tick", null);
      } catch (e) { /* 公共行情暂时读不到时保留快照价格 */ }
    };
    pull();
    setInterval(pull, 2000);
  }

  function scheduleTick() {
    if (scheduled) return;
    scheduled = true;
    requestAnimationFrame(() => {
      scheduled = false;
      if (status !== "live") return;
      emit("tick", null);
    });
  }

  return {
    sync,
    status: () => status,
  };
}

function rememberFresh(diff) {
  const keys = [];
  (diff.opens || []).forEach((p) => keys.push("open:" + p.key));
  (diff.closes || []).forEach((t) => keys.push("close:" + t.key));
  if (!keys.length) return;
  keys.forEach((k) => fresh.add(k));
  setTimeout(() => {
    keys.forEach((k) => fresh.delete(k));
    document.querySelectorAll(".flash").forEach((el) => {
      if (!fresh.has(el.dataset.fresh)) el.classList.remove("flash");
    });
  }, 20000);
}

export function paintChrome(pack) {
  const hb = document.getElementById("hb");
  const msg = document.getElementById("rt-msg");
  const dec = document.getElementById("decision");
  if (dec) dec.textContent = `交易决策每 10 分钟一轮，上次 ${pack.hhmm || "--:--"}（UTC+8）`;
  if (hb) {
    const on = pack.status === "live" || (pack.status === "local" && !!(pack.raw && pack.raw.runtime && pack.raw.runtime.wsConnected));
    hb.classList.toggle("on", on);
    hb.classList.toggle("off", !on);
  }
  if (msg) msg.textContent = pack.status === "down" ? "实时行情断开" : "";
}

export function paintLive(view, book) {
  if (!view) return;
  const channels = view.channels || [];
  const byId = new Map(channels.map((c) => [c.id, c]));
  const pos = new Map();
  channels.forEach((c) => (c.open || []).forEach((p) => pos.set(`${c.id}:${p.id}`, p)));
  const g = view.global || {};

  document.querySelectorAll("[data-live='tk']").forEach((el) => {
    const t = tickerOf(view, el.dataset.inst);
    if (!t || !(t.price > 0)) return;
    odo(el, "$" + px(t.price));
  });
  document.querySelectorAll("[data-live='tkchg']").forEach((el) => {
    const t = tickerOf(view, el.dataset.inst);
    if (!t || t.chg24h == null || Number.isNaN(Number(t.chg24h))) return;
    paintNum(el, t.chg24h, pct(t.chg24h));
  });
  document.querySelectorAll("[data-live='eq']").forEach((el) => {
    const v = el.dataset.ch === "all" ? g.equity : (byId.get(el.dataset.ch) || {}).equity;
    if (v == null) return;
    const digits = el.dataset.digits != null && el.dataset.digits !== "" ? Number(el.dataset.digits) : 0;
    odo(el, num(v, digits));
  });
  document.querySelectorAll("[data-live='ret']").forEach((el) => {
    const c = byId.get(el.dataset.ch);
    if (!c) return;
    paintNum(el, c.returnPct, pct(c.returnPct));
  });
  document.querySelectorAll("[data-live='retu']").forEach((el) => {
    const c = byId.get(el.dataset.ch);
    if (!c) return;
    paintNum(el, c.returnPct, `${pct(c.returnPct)} (${u(c.returnU, 0)} U)`);
  });
  document.querySelectorAll("[data-live='flt']").forEach((el) => {
    const v = el.dataset.ch === "all" ? g.floating : (byId.get(el.dataset.ch) || {}).floating;
    if (v == null) return;
    const digits = el.dataset.digits != null && el.dataset.digits !== "" ? Number(el.dataset.digits) : 0;
    paintNum(el, v, u(v, digits) + (el.dataset.suffix || ""));
  });
  document.querySelectorAll("[data-live='gdelta']").forEach((el) => {
    paintNum(el, g.delta, u(g.delta, 0) + (el.dataset.suffix || " U"));
  });
  document.querySelectorAll("[data-live='mark']").forEach((el) => {
    const p = pos.get(el.dataset.pos);
    if (!p) return;
    odo(el, px(p.mark));
  });
  document.querySelectorAll("[data-live='upl']").forEach((el) => {
    const p = pos.get(el.dataset.pos);
    if (!p) return;
    const digits = el.dataset.digits != null && el.dataset.digits !== "" ? Number(el.dataset.digits) : 1;
    paintNum(el, p.upl, u(p.upl, digits) + (el.dataset.suffix || ""));
  });
  document.querySelectorAll("[data-live='roe']").forEach((el) => {
    const p = pos.get(el.dataset.pos);
    if (!p) return;
    paintNum(el, p.roe, pct(p.roe));
  });
  document.querySelectorAll("[data-live='bar']").forEach((el) => {
    const p = pos.get(el.dataset.pos);
    if (!p) return;
    const inner = el.querySelector(".bar > div");
    const prog = Math.max(0, Math.min(1, Number(p.progress) || 0));
    if (inner) inner.style.width = `${(prog * 100).toFixed(1)}%`;
    const label = el.querySelector("[data-prog]");
    if (label) label.textContent = `${(prog * 100).toFixed(0)}%`;
  });
  if (book && book.connected) {
    document.querySelectorAll("[data-live='sympx']").forEach((el) => {
      const last = Number(book.last[el.dataset.inst]);
      if (last > 0) odo(el, px(last));
    });
    document.querySelectorAll("[data-live='symchg']").forEach((el) => {
      const last = Number(book.last[el.dataset.inst]);
      const open = Number(book.open24h[el.dataset.inst]);
      if (!(last > 0) || !(open > 0)) return;
      const chg = (last - open) / open;
      paintNum(el, chg, pct(chg));
    });
  }
  const ret = document.getElementById("ret");
  if (ret && g.returnPct != null) {
    ret.textContent = `${pct(g.returnPct)} (${u(g.delta, 0)} U)`;
    ret.classList.toggle("red", Number(g.returnPct) < 0);
  }
}

function tickerOf(view, inst) {
  if (!inst) return null;
  for (const t of Object.values(view.tickers || {})) {
    if (t && t.instId === inst) return t;
  }
  return null;
}

function paintNum(el, value, text) {
  el.textContent = text;
  const n = Number(value);
  el.classList.toggle("up", n > 0);
  el.classList.toggle("dn", n < 0);
}

export function toast(text) {
  const box = document.getElementById("toasts");
  if (!box || !text) return;
  const el = document.createElement("div");
  el.className = "toast";
  el.textContent = text;
  box.appendChild(el);
  while (box.children.length > 4) box.removeChild(box.firstChild);
  setTimeout(() => { if (el.parentNode) el.remove(); }, 6500);
}

export function announce(diff, hhmm) {
  if (!diff || diff.first) return;
  const lines = [];
  if (diff.generated) lines.push(`新一轮决策已写入 · ${hhmm || "--:--"}（UTC+8）`);
  (diff.opens || []).forEach((p) => {
    const side = p.side === "long" ? "多" : p.side === "short" ? "空" : "";
    lines.push(`新开仓 ${p.code || ""} ${p.symbol || ""} ${side}`.replace(/\s+/g, " ").trim());
  });
  (diff.closes || []).forEach((t) => {
    lines.push(`新平仓 ${t.code || ""} ${t.symbol || ""} ${u(t.netPnl, 1)} U`.replace(/\s+/g, " ").trim());
  });
  if (!lines.length) return;
  const shown = lines.slice(0, 4);
  if (lines.length > 4) shown.push(`另有 ${lines.length - 4} 条`);
  shown.forEach(toast);
}

function challengeSide(p) {
  return (String(p.side) === "short" || Number(p.side) < 0) ? -1 : 1;
}

function challengeUnreal(p, mark) {
  const side = challengeSide(p);
  const exitPx = mark * (1 - side * 0.03 / 100);
  const gross = side * (exitPx - Number(p.entry)) / Number(p.entry) * Number(p.notional);
  return gross - Number(p.notional) * 0.05 / 100 - Number(p.fundingPaid || 0);
}

function paintChallengeLive(raw, book) {
  const c = raw && raw.challenge100;
  if (!c || !book || !book.connected) return;
  const opens = c.openPositions || [];
  if (!opens.length) return;
  let floatPnl = 0;
  let used = 0;
  for (const p of opens) {
    const live = Number((book.mark && book.mark[p.instId]) || (book.last && book.last[p.instId]));
    const mark = live > 0 ? live : Number(p.mark);
    if (!(mark > 0)) continue;
    const unreal = live > 0 ? challengeUnreal(p, mark) : Number(p.unrealizedNet || 0);
    floatPnl += unreal + Number(p.feeIn || 0) + Number(p.fundingPaid || 0);
    used += 1;
    const markEl = document.querySelector(`[data-ch100-mark="${p.instId}"]`);
    if (markEl && live > 0) markEl.textContent = px(mark);
    const uplEl = document.querySelector(`[data-ch100-upl="${p.instId}"]`);
    if (uplEl && live > 0) {
      uplEl.textContent = u(unreal, 2);
      uplEl.classList.toggle("up", unreal > 0);
      uplEl.classList.toggle("dn", unreal < 0);
    }
  }
  if (!used) return;
  const cash = Number(c.cash);
  const equity = Number.isFinite(cash) ? cash + floatPnl : Number(c.equity) - Number(c.floatPnl || 0) + floatPnl;
  const eqEl = document.getElementById("ch100-equity");
  if (eqEl && Number.isFinite(equity)) eqEl.innerHTML = `${num(equity, 2)}<span>U</span>`;
  const multEl = document.getElementById("ch100-mult");
  const eq0 = Number(c.equity0) || 100;
  if (multEl && Number.isFinite(equity) && eq0) multEl.textContent = `${(equity / eq0).toFixed(2)}x  /  目标 100x`;
  const netEl = document.querySelector("[data-ch100-net]");
  if (netEl) netEl.textContent = u(Number(c.realizedNet || 0) + floatPnl, 2);
  const flEl = document.querySelector("[data-ch100-float]");
  if (flEl) flEl.textContent = u(floatPnl, 2);
  const upd = document.getElementById("ch100-updated");
  if (upd) {
    const now = new Date(Date.now() + 8 * 3600 * 1000);
    const hh = String(now.getUTCHours()).padStart(2, "0");
    const mm = String(now.getUTCMinutes()).padStart(2, "0");
    const ss = String(now.getUTCSeconds()).padStart(2, "0");
    upd.textContent = `实时 ${hh}:${mm}:${ss}`;
  }
}

