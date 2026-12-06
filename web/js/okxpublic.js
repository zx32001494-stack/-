/** 静态站直连 OKX 公共行情。不含密钥，不下单。 */

const OKX = "https://www.okx.com";
const BARS = new Set(["1m", "3m", "5m", "15m", "30m", "1H", "4H", "1D"]);

let mode = null;

export function modeLabel(kind) {
  return kind === "local" ? "本地引擎" : "OKX 公共行情";
}

export async function marketMode() {
  const cfg = window.OKX_BOARD || {};
  if (cfg.static === true) return "static";
  if (cfg.static === false) return "local";
  if (mode) return mode;
  try {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 1200);
    const r = await fetch("api/health", { cache: "no-store", signal: ctrl.signal });
    clearTimeout(timer);
    mode = r.ok ? "local" : "static";
  } catch (e) {
    mode = "static";
  }
  return mode;
}

function parseCandle(row) {
  try {
    return {
      ts: Number(row[0]),
      o: Number(row[1]),
      h: Number(row[2]),
      l: Number(row[3]),
      c: Number(row[4]),
      vol: Number(row[5] || 0),
      confirm: row.length > 8 ? String(row[8]) === "1" : true,
    };
  } catch (e) {
    return null;
  }
}

async function okxGet(path) {
  let r;
  try {
    r = await fetch(OKX + path, { cache: "no-store" });
  } catch (e) {
    throw new Error("连不上 OKX 公共行情（网络中断或浏览器拦截了跨域）");
  }
  if (!r.ok) throw new Error(`OKX HTTP ${r.status}`);
  let body;
  try {
    body = await r.json();
  } catch (e) {
    throw new Error("OKX 返回的不是行情 JSON");
  }
  if (String(body.code) !== "0") throw new Error(body.msg || "OKX 拒绝了这次查询");
  return body.data || [];
}

async function candlesFromOkx(instId, bar) {
  const q = `instId=${encodeURIComponent(instId)}&bar=${encodeURIComponent(bar)}&limit=300`;
  const data = await okxGet(`/api/v5/market/candles?${q}`);
  const rows = data.map(parseCandle).filter((x) => x && x.ts && x.c);
  rows.sort((a, b) => a.ts - b.ts);
  if (!rows.length) throw new Error(`OKX 没有返回 ${instId} ${bar} 的 K 线`);
  return rows;
}

export async function fetchCandles(instId, bar) {
  const tf = BARS.has(bar) ? bar : "15m";
  const kind = await marketMode();
  if (kind === "local") {
    const r = await fetch(`api/klines?instId=${encodeURIComponent(instId)}&bar=${encodeURIComponent(tf)}`, { cache: "no-store" });
    if (!r.ok) throw new Error(`本地行情接口 HTTP ${r.status}`);
    const data = await r.json();
    if (!Array.isArray(data.bars) || !data.bars.length) throw new Error("本地行情接口没有返回 K 线");
    return { bars: data.bars, source: "local" };
  }
  return { bars: await candlesFromOkx(instId, tf), source: "static" };
}

export async function fetchSwapTickers() {
  const data = await okxGet("/api/v5/market/tickers?instType=SWAP");
  const out = [];
  for (const t of data) {
    const instId = String(t.instId || "");
    if (!instId.endsWith("-USDT-SWAP")) continue;
    const last = Number(t.last);
    const open = Number(t.open24h || last);
    if (!last) continue;
    const base = Number(t.volCcy24h || 0);
    out.push({
      instId,
      symbol: instId.split("-")[0],
      last,
      chg: open ? (last - open) / open : 0,
      quoteVol: base * last,
    });
  }
  out.sort((a, b) => (b.quoteVol || 0) - (a.quoteVol || 0));
  if (!out.length) throw new Error("OKX 没有返回 USDT 永续行情");
  return out;
}
