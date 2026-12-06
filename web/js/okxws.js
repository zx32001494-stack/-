/** 浏览器直连 OKX 公共行情。只订阅 tickers 与 mark-price，不含密钥，不下单。 */

const URL = "wss://ws.okx.com:8443/ws/v5/public";

export function openPublicWs(handlers) {
  let ws = null;
  let stopped = false;
  let retry = 1000;
  let ping = 0;
  let openTimer = 0;
  let ids = [];
  let subscribed = new Set();

  function clearTimers() {
    if (ping) clearInterval(ping);
    if (openTimer) clearTimeout(openTimer);
    ping = 0;
    openTimer = 0;
  }

  function sendSub(list) {
    if (!ws || ws.readyState !== 1) return;
    const fresh = list.filter((id) => !subscribed.has(id));
    if (!fresh.length) return;
    const args = [];
    fresh.forEach((id) => {
      args.push({ channel: "tickers", instId: id });
      args.push({ channel: "mark-price", instId: id });
      subscribed.add(id);
    });
    for (let i = 0; i < args.length; i += 20) {
      ws.send(JSON.stringify({ op: "subscribe", args: args.slice(i, i + 20) }));
    }
  }

  function schedule() {
    if (stopped) return;
    const wait = retry;
    retry = Math.min(retry * 2, 15000);
    setTimeout(connect, wait);
  }

  function connect() {
    if (stopped) return;
    clearTimers();
    handlers.onStatus("connecting");
    try {
      ws = new WebSocket(URL);
    } catch (e) {
      handlers.onStatus("down");
      schedule();
      return;
    }
    openTimer = setTimeout(() => {
      if (ws && ws.readyState !== 1) {
        try { ws.close(); } catch (err) { /* 交给 onclose */ }
      }
    }, 8000);
    ws.onopen = () => {
      clearTimers();
      retry = 1000;
      subscribed = new Set();
      handlers.onStatus("live");
      sendSub(ids);
      ping = setInterval(() => {
        if (ws && ws.readyState === 1) ws.send("ping");
      }, 15000);
    };
    ws.onmessage = (ev) => {
      const data = ev.data;
      if (data === "pong" || data === "ping") {
        if (data === "ping" && ws && ws.readyState === 1) ws.send("pong");
        return;
      }
      let msg;
      try { msg = JSON.parse(data); } catch (e) { return; }
      const ch = msg && msg.arg && msg.arg.channel;
      const rows = msg && msg.data;
      if (!ch || !Array.isArray(rows)) return;
      for (const row of rows) {
        if (!row || !row.instId) continue;
        if (ch === "tickers") {
          const last = Number(row.last);
          const open = Number(row.open24h);
          if (last > 0) handlers.onTicker(row.instId, last, open > 0 ? open : 0);
        } else if (ch === "mark-price") {
          const mark = Number(row.markPx);
          if (mark > 0) handlers.onMark(row.instId, mark);
        }
      }
    };
    ws.onerror = () => { /* onclose 里记断开 */ };
    ws.onclose = () => {
      clearTimers();
      subscribed = new Set();
      ws = null;
      if (stopped) return;
      handlers.onStatus("down");
      schedule();
    };
  }

  connect();
  return {
    setInstIds(next) {
      ids = Array.isArray(next) ? next.slice(0, 40) : [];
      sendSub(ids);
    },
    close() {
      stopped = true;
      clearTimers();
      if (ws) {
        try { ws.close(); } catch (e) { /* 已关 */ }
      }
    },
  };
}
