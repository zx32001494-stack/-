window.PK5_CONFIG = (function () {
  var host = location.hostname || "";
  var isLocal = host === "127.0.0.1" || host === "localhost" || location.protocol === "file:";
  return {
    isLocal: isLocal,
    snapshotUrl: isLocal
      ? "http://127.0.0.1:18800/api/snapshot"
      : "https://raw.githubusercontent.com/zx32001494-stack/-/pk5/data/snapshot.json",
    candlesUrl: isLocal ? "http://127.0.0.1:18800/api/candles" : "",
    pollMs: isLocal ? 4000 : 12000,
    okxPublic: "https://www.okx.com",
  };
})();
