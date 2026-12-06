#!/usr/bin/env python3
"""下载约 90 天 OKX 公共 1 分钟 K 线，给流动性通道的 1m 入场回测用。可中断续传。"""
from __future__ import annotations
import json, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from engine.okx_client import OkxPublic, _parse_candles  # noqa: E402

CACHE = ROOT / "data" / "cache1m"
DAYS = int(sys.argv[2]) if len(sys.argv) > 2 else 90
SYMS = (sys.argv[1].split(",") if len(sys.argv) > 1 and sys.argv[1] else
        ["BTC", "ETH", "SOL", "XRP", "DOGE", "BNB", "SUI", "HYPE", "ZEC", "PEPE", "NEAR", "ADA"])

def fetch(okx, inst):
    path = CACHE / f"{inst}_1m.json"
    got = {}
    if path.exists():
        got = {r["ts"]: r for r in json.loads(path.read_text())}
    end_ts = int(time.time() * 1000)
    start_ts = end_ts - DAYS * 86400_000
    after = min(got) if got else None
    n = 0
    while True:
        if after is not None and after <= start_ts:
            break
        params = {"instId": inst, "bar": "1m", "limit": "100"}
        if after:
            params["after"] = str(after)
        data = okx.get("/api/v5/market/history-candles", params, ttl=0, retries=6).get("data") or []
        if not data:
            break
        for c in _parse_candles(data):
            got[c["ts"]] = c
        oldest = int(data[-1][0])
        if after is not None and oldest >= after:
            break
        after = oldest
        n += 1
        if n % 100 == 0:
            print(" ", inst, n, len(got), flush=True)
        if n % 200 == 0:
            path.write_text(json.dumps([got[k] for k in sorted(got)]))
    rows = [got[k] for k in sorted(got) if k >= start_ts]
    path.write_text(json.dumps(rows))
    return rows

def main():
    CACHE.mkdir(parents=True, exist_ok=True)
    okx = OkxPublic(gap=0.105)
    for s in SYMS:
        inst = f"{s}-USDT-SWAP"
        t = time.time()
        rows = fetch(okx, inst)
        print(inst, len(rows), f"{time.time()-t:.0f}s", flush=True)

if __name__ == "__main__":
    main()
