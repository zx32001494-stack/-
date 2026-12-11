/** 把 OKX 公共行情叠到快照上。纯计算，不连网、不下单。 */

export const COST_RATE = 0.00065;

export function emptyBook() {
  return { connected: false, last: Object.create(null), open24h: Object.create(null), mark: Object.create(null) };
}

export function decisionHhmm(snap) {
  if (!snap) return "--:--";
  const ms = Number(snap.generatedAtMs);
  if (Number.isFinite(ms) && ms > 0) {
    const text = new Intl.DateTimeFormat("en-GB", {
      timeZone: "Asia/Shanghai",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    }).format(new Date(ms));
    const m = String(text).match(/(\d{2}:\d{2})/);
    if (m) return m[1];
  }
  const hit = String(snap.generatedAt || "").match(/(\d{2}:\d{2})/);
  return hit ? hit[1] : "--:--";
}

export function openKey(channelId, pos) {
  return `${channelId}:${pos && pos.id != null ? pos.id : ""}`;
}

export function closeKey(t) {
  if (!t) return "";
  return `${t.channel || ""}:${t.id || ""}:${t.closedAt || ""}:${t.seq ?? ""}`;
}

export function diffSnap(prev, next) {
  if (!next || !prev) return { first: !prev, generated: false, opens: [], closes: [] };
  const generated = String(prev.generatedAt || "") !== String(next.generatedAt || "")
    || Number(prev.generatedAtMs || 0) !== Number(next.generatedAtMs || 0);
  const prevOpen = new Set();
  const prevClose = new Set();
  for (const c of prev.channels || []) {
    for (const p of c.open || []) prevOpen.add(openKey(c.id, p));
    for (const t of c.closed || []) prevClose.add(closeKey(t));
  }
  const opens = [];
  const closes = [];
  for (const c of next.channels || []) {
    for (const p of c.open || []) {
      const key = openKey(c.id, p);
      if (prevOpen.has(key)) continue;
      opens.push({
        key,
        id: p.id,
        channel: c.id,
        code: c.code || "",
        symbol: p.symbol,
        side: p.side,
        instId: p.instId,
      });
    }
    for (const t of c.closed || []) {
      const key = closeKey(t);
      if (prevClose.has(key)) continue;
      closes.push({
        key,
        id: t.id,
        channel: t.channel || c.id,
        code: t.code || c.code || "",
        symbol: t.symbol,
        side: t.side,
        netPnl: t.netPnl,
        instId: t.instId,
      });
    }
  }
  return { first: false, generated, opens, closes };
}

/** 未登录 GitHub API 超限时，下一跳至少隔这么久。不是限额则返回 0。 */
export function retryAfterMs(status, headers, now) {
  const get = (k) => {
    if (!headers) return "";
    if (typeof headers.get === "function") return headers.get(k) || "";
    return headers[k] || headers[k.toLowerCase()] || "";
  };
  if (status !== 429 && status !== 403) return 0;
  const remain = String(get("x-ratelimit-remaining"));
  if (status === 403 && remain !== "0") return 0;
  const reset = Number(get("x-ratelimit-reset") || 0) * 1000;
  const retryAfter = Number(get("retry-after") || 0);
  let retryMs = 120000;
  if (reset > now) retryMs = reset - now + 1500;
  else if (retryAfter > 0) retryMs = retryAfter * 1000;
  return Math.min(15 * 60 * 1000, Math.max(60000, retryMs));
}

function priceFor(book, instId) {
  if (!book || !book.connected || !instId) return 0;
  const mark = Number(book.mark[instId]);
  if (mark > 0) return mark;
  const last = Number(book.last[instId]);
  if (last > 0) return last;
  return 0;
}

export function liveUpl(pos, price) {
  const mark = Number(pos.mark);
  const snap = Number(pos.upl);
  const qty = Number(pos.qty);
  if (!(price > 0) || !(qty > 0) || !(mark > 0) || !Number.isFinite(snap)) {
    return Number.isFinite(snap) ? snap : 0;
  }
  if (pos.side === "short") return snap + (mark - price) * qty * (1 + COST_RATE);
  return snap + (price - mark) * qty * (1 - COST_RATE);
}

export function liveRoe(pos, price) {
  const entry = Number(pos.entry);
  const lev = Number(pos.leverage) || 1;
  if (!(entry > 0) || !(price > 0)) return Number(pos.roe) || 0;
  const move = pos.side === "short" ? (entry - price) / entry : (price - entry) / entry;
  return move * lev;
}

export function liveProgress(pos, price) {
  const sl = Number(pos.sl);
  const tp = Number(pos.tp2 || pos.tp1 || pos.entry);
  if (!(price > 0) || !Number.isFinite(sl) || !Number.isFinite(tp)) return Number(pos.progress) || 0;
  const span = pos.side === "short" ? sl - tp : tp - sl;
  if (!span) return 0;
  const prog = pos.side === "short" ? (sl - price) / span : (price - sl) / span;
  return Math.max(0, Math.min(1, prog));
}

function positionView(pos, price) {
  const upl = liveUpl(pos, price);
  const roe = liveRoe(pos, price);
  const margin = Number(pos.margin) || 0;
  const roi = margin ? upl / margin : pos.roi;
  const progress = liveProgress(pos, price);
  let move = pos.move;
  const entry = Number(pos.entry);
  if (entry > 0) move = pos.side === "short" ? (entry - price) / entry : (price - entry) / entry;
  return { ...pos, mark: price, upl, roe, roi, progress, move };
}

export function applyQuotes(snap, book) {
  if (!snap || !book || !book.connected) return snap;
  const channels = snap.channels || [];
  let eqSum = 0;
  let floatSum = 0;
  const nextChannels = channels.map((ch) => {
    let floating = 0;
    const open = (ch.open || []).map((p) => {
      const px = priceFor(book, p.instId);
      const row = px ? positionView(p, px) : p;
      floating += Number(row.upl) || 0;
      return row;
    });
    const cash = (Number(ch.equity) || 0) - (Number(ch.floating) || 0);
    const equity = cash + floating;
    const base = Number(ch.base) || 100000;
    eqSum += equity;
    floatSum += floating;
    return {
      ...ch,
      open,
      floating,
      equity,
      returnPct: base ? equity / base - 1 : ch.returnPct,
      returnU: equity - base,
      nav: ch.nav ? { ...ch.nav, equity, floating } : ch.nav,
    };
  });
  const g = snap.global || {};
  const base = Number(g.base) || eqSum || 0;
  const global = { ...g };
  if (channels.length) {
    global.equity = eqSum;
    global.floating = floatSum;
    global.delta = eqSum - base;
    global.returnPct = base ? eqSum / base - 1 : g.returnPct;
  }
  const tickers = { ...(snap.tickers || {}) };
  for (const [k, t] of Object.entries(tickers)) {
    if (!t || !t.instId) continue;
    const last = Number(book.last[t.instId]);
    if (!(last > 0)) continue;
    const open = Number(book.open24h[t.instId]);
    const chg = open > 0 ? (last - open) / open : t.chg24h;
    tickers[k] = { ...t, price: last, chg24h: chg };
  }
  return {
    ...snap,
    tickers,
    channels: nextChannels,
    global,
  };
}

export function instIds(snap, extra) {
  const out = [];
  const add = (id) => {
    if (typeof id !== "string" || !/^[A-Z0-9]+-USDT-SWAP$/.test(id) || out.includes(id)) return;
    out.push(id);
  };
  ["BTC-USDT-SWAP", "ETH-USDT-SWAP", "SOL-USDT-SWAP", "XAU-USDT-SWAP"].forEach(add);
  for (const t of Object.values((snap && snap.tickers) || {})) add(t && t.instId);
  for (const c of (snap && snap.channels) || []) {
    for (const p of c.open || []) add(p.instId);
  }
  for (const p of ((snap && snap.challenge100 && snap.challenge100.openPositions) || [])) add(p.instId);
  for (const id of extra || []) add(id);
  return out.slice(0, 40);
}

/** 用最新成交价改 K 线最后一根。价格不是正数时原样返回。 */
export function rollLastBar(bars, price, now) {
  if (!bars || !bars.length || !(price > 0) || !Number.isFinite(price)) return false;
  const last = bars[bars.length - 1];
  const prev = bars.length > 1 ? bars[bars.length - 2] : null;
  const step = prev && last.ts > prev.ts ? last.ts - prev.ts : 60000;
  if (now >= last.ts + step) {
    const steps = Math.max(1, Math.floor((now - last.ts) / step));
    const ts = last.ts + steps * step;
    bars.push({ ts, o: price, h: price, l: price, c: price, vol: 0, confirm: false });
    return true;
  }
  const h = Math.max(last.h, price);
  const l = Math.min(last.l, price);
  if (last.c === price && last.h === h && last.l === l) return false;
  bars[bars.length - 1] = { ...last, h, l, c: price, confirm: false };
  return true;
}
