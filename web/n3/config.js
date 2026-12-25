window.N3 = {
  mode: "online",
  // 账本快照：若从本机引擎 :18798 打开则直接走 /api/snapshot，否则拉取 GitHub pk3 分支快照
  rawURL: (location.hostname === "127.0.0.1" || location.hostname === "localhost")
    ? "/api/snapshot"
    : "https://raw.githubusercontent.com/zx32001494-stack/-/refs/heads/pk3/data/snapshot.json",
  contentsURL: "https://api.github.com/repos/zx32001494-stack/-/contents/data/snapshot.json?ref=pk3",
  wsURL: "wss://ws.okx.com:8443/ws/v5/public",
  snapMs: (location.hostname === "127.0.0.1" || location.hostname === "localhost") ? 3000 : 10000,
  apiBase: (location.hostname === "127.0.0.1" || location.hostname === "localhost") ? "" : ""
};
