window.N3 = {
  // 账本快照：GitHub pk3 分支（引擎约每 15 秒推送）；价格由浏览器直连 OKX 公共 WebSocket 实时刷新
  rawURL: "https://raw.githubusercontent.com/zx32001494-stack/-/refs/heads/pk3/data/snapshot.json",
  contentsURL: "https://api.github.com/repos/zx32001494-stack/-/contents/data/snapshot.json?ref=pk3",
  wsURL: "wss://ws.okx.com:8443/ws/v5/public",
  snapMs: 10000
};
