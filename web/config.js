window.OKX_BOARD = {
  snapshotURL: "https://raw.githubusercontent.com/zx32001494-stack/-/cloud/data/snapshot.json",
  // 静态页大约每 5 秒拉一次。raw 地址会加 cache-bust；并按约 70 秒用 api.github.com 的 contents 核对 cloud 分支。未登录每小时 60 次，超限后自动拉长间隔。
  pollMs: 5000,
  // static: true 强制浏览器直连 OKX 公共行情；false 强制走本地 api/klines。不写则探测 api/health。
};
