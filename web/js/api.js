import { retryAfterMs } from "./live.js";

function guessRaw() {
  const cfg = window.OKX_BOARD || {};
  if (cfg.snapshotURL) return cfg.snapshotURL;
  const host = location.hostname;
  if (host.endsWith("github.io")) {
    const owner = host.split(".")[0];
    const parts = location.pathname.split("/").filter(Boolean);
    const repo = parts[0] || "";
    if (owner && repo) {
      return `https://raw.githubusercontent.com/${owner}/${repo}/data/data/snapshot.json`;
    }
  }
  return "";
}

function guessContents() {
  const cfg = window.OKX_BOARD || {};
  if (cfg.contentsURL) return cfg.contentsURL;
  const raw = guessRaw();
  const m = String(raw).match(/^https?:\/\/raw\.githubusercontent\.com\/([^/]+)\/([^/]+)\/([^/]+)\/(.+?)(?:\?.*)?$/);
  if (!m) return "";
  return `https://api.github.com/repos/${m[1]}/${m[2]}/contents/${m[4]}?ref=${encodeURIComponent(m[3])}`;
}

function bust(url) {
  const hashAt = url.indexOf("#");
  const hash = hashAt >= 0 ? url.slice(hashAt) : "";
  const base = hashAt >= 0 ? url.slice(0, hashAt) : url;
  const join = base.includes("?") ? "&" : "?";
  return `${base}${join}t=${Date.now()}${hash}`;
}

function newer(a, b) {
  if (!a) return b;
  if (!b) return a;
  const am = Number(a.generatedAtMs) || 0;
  const bm = Number(b.generatedAtMs) || 0;
  if (am !== bm) return am > bm ? a : b;
  const as = String(a.generatedAt || "");
  const bs = String(b.generatedAt || "");
  return as >= bs ? a : b;
}

let apiNotBefore = 0;
let apiGap = 70000;

function decodeContent(body) {
  if (!body || body.encoding !== "base64" || !body.content) return null;
  const bin = atob(String(body.content).replace(/\s/g, ""));
  const bytes = Uint8Array.from(bin, (c) => c.charCodeAt(0));
  return JSON.parse(new TextDecoder().decode(bytes));
}

async function readSnap(res) {
  const text = await res.text();
  const body = JSON.parse(text);
  if (body && (body.generatedAt || body.channels)) return body;
  const decoded = decodeContent(body);
  if (decoded && (decoded.generatedAt || decoded.channels)) return decoded;
  throw new Error("快照格式不对");
}

async function fetchGithubContents() {
  const url = guessContents();
  if (!url || Date.now() < apiNotBefore) return null;
  apiNotBefore = Date.now() + apiGap;
  let res;
  try {
    res = await fetch(url, {
      cache: "no-store",
      headers: { Accept: "application/vnd.github.raw" },
    });
  } catch (e) {
    return null;
  }
  const retry = retryAfterMs(res.status, res.headers, Date.now());
  if (retry > 0) {
    apiGap = retry;
    apiNotBefore = Date.now() + retry;
    const err = new Error("GitHub 接口超过未登录限额，快照轮询已降速");
    err.rateLimited = true;
    err.retryMs = retry;
    throw err;
  }
  if (!res.ok) return null;
  const remain = Number(res.headers.get("x-ratelimit-remaining"));
  if (Number.isFinite(remain) && remain <= 2) {
    const reset = Number(res.headers.get("x-ratelimit-reset") || 0) * 1000;
    apiGap = Math.min(15 * 60 * 1000, Math.max(70000, reset > Date.now() ? reset - Date.now() : 70000));
    apiNotBefore = Date.now() + apiGap;
  } else {
    apiGap = 70000;
  }
  try {
    return await readSnap(res);
  } catch (e) {
    return null;
  }
}

export async function loadSnapshot() {
  try {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 8000);
    let r;
    try {
      r = await fetch("api/snapshot", { cache: "no-store", signal: ctrl.signal });
    } finally {
      clearTimeout(timer);
    }
    if (r.ok) {
      const body = await r.json();
      if (body && (body.generatedAt || body.channels)) return body;
    }
  } catch (e) { /* 静态页没有本地接口 */ }

  const raw = guessRaw();
  let rawSnap = null;
  let rawErr = null;
  if (raw) {
    try {
      const r = await fetch(bust(raw), { cache: "no-store" });
      if (r.ok) rawSnap = await readSnap(r);
      else rawErr = new Error("快照 HTTP " + r.status);
    } catch (e) {
      rawErr = e;
    }
  }

  let apiSnap = null;
  let limited = null;
  try {
    apiSnap = await fetchGithubContents();
  } catch (e) {
    if (e && e.rateLimited) limited = e;
  }

  const snap = newer(rawSnap, apiSnap);
  if (snap) return snap;

  try {
    const local = await fetch("data/snapshot.json", { cache: "no-store" });
    if (local.ok) return local.json();
  } catch (e) { /* 没有随页面发布的快照 */ }

  if (limited) throw limited;
  throw rawErr || new Error("没有快照");
}

export function subscribe(onSnap) {
  let es;
  try {
    es = new EventSource("api/stream");
  } catch (e) {
    return poll(onSnap);
  }
  let got = false;
  es.onmessage = (ev) => {
    got = true;
    try { onSnap(JSON.parse(ev.data)); } catch (e) { /* 忽略坏帧 */ }
  };
  es.onerror = () => {
    es.close();
    if (!got) poll(onSnap);
  };
  return () => es.close();
}

function poll(onSnap) {
  let stop = false;
  const base = () => {
    const n = window.OKX_BOARD && Number(window.OKX_BOARD.pollMs);
    return n > 0 ? n : 5000;
  };
  let delay = base();
  const tick = async () => {
    if (stop) return;
    const started = Date.now();
    try {
      onSnap(await loadSnapshot());
      delay = base();
    } catch (e) {
      if (e && e.rateLimited) delay = Math.max(base(), e.retryMs || 60000);
      else delay = Math.min(60000, Math.max(delay, base()) * 2);
    }
    setTimeout(tick, Math.max(200, delay - (Date.now() - started)));
  };
  tick();
  return () => { stop = true; };
}

export async function post(url, body) {
  const r = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {}),
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || r.statusText);
  return data;
}
