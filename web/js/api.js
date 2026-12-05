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

export async function loadSnapshot() {
  try {
    const r = await fetch("/api/snapshot", { cache: "no-store" });
    if (r.ok) return r.json();
  } catch (e) { /* 静态页 */ }
  const raw = guessRaw();
  if (raw) {
    const r = await fetch(raw, { cache: "no-store" });
    if (r.ok) return r.json();
  }
  const local = await fetch("data/snapshot.json", { cache: "no-store" });
  if (local.ok) return local.json();
  throw new Error("没有快照");
}

export function subscribe(onSnap) {
  let es;
  try {
    es = new EventSource("/api/stream");
  } catch (e) {
    return poll(onSnap);
  }
  let got = false;
  es.onmessage = (ev) => {
    got = true;
    try { onSnap(JSON.parse(ev.data)); } catch (e) { /* ignore */ }
  };
  es.onerror = () => {
    es.close();
    if (!got) poll(onSnap);
  };
  return () => es.close();
}

function poll(onSnap) {
  let stop = false;
  const tick = async () => {
    if (stop) return;
    try { onSnap(await loadSnapshot()); } catch (e) { /* keep trying */ }
    setTimeout(tick, (window.OKX_BOARD && window.OKX_BOARD.pollMs) || 15000);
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
