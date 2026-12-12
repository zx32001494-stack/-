window.N3 = {
  // 本机引擎优先（2 秒），否则读 GitHub pk3 分支上的三号账本快照（引擎每 30 秒推送）
  localURLs: [],
  rawURL: "https://raw.githubusercontent.com/zx32001494-stack/-/refs/heads/pk3/data/snapshot.json",
  contentsURL: "https://api.github.com/repos/zx32001494-stack/-/contents/data/snapshot.json?ref=pk3",
  pollMs: 2000,
  snapMs: 10000
};
