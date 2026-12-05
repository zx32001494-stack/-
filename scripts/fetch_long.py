#!/usr/bin/env python3
"""下载约 90 天 OKX 公共 K 线、资金费和持仓量。结果进 data/cache，可中断续传。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from engine.okx_client import OkxPublic, _parse_candles  # noqa: E402

CACHE = ROOT / "data" / "cache"
NEED = {"15m": 90 * 96, "1H": 90 * 24, "4H": 90 * 6}
N_SYMBOLS = 24


def _load(path: Path):
    if path.exists() and path.stat().st_size > 10:
        return json.loads(path.read_text(encoding="utf-8"))
    return []


def _save(path: Path, rows) -> None:
    path.write_text(json.dumps(rows), encoding="utf-8")


def pick_symbols(okx: OkxPublic) -> list[str]:
    rows = okx.tickers()
    rows.sort(key=lambda t: t.get("quoteVol") or 0, reverse=True)
    out = []
    for t in rows:
        if (t.get("quoteVol") or 0) < 15_000_000:
            continue
        out.append(t["instId"])
        if len(out) >= N_SYMBOLS:
            break
    return out


def fetch_candles(okx: OkxPublic, inst: str, bar: str, need: int) -> list[dict]:
    path = CACHE / f"{inst}_{bar}.json"
    got = {r["ts"]: r for r in _load(path)}
    after = min(got) if got else None
    pages = 0
    while len(got) < need and pages < 120:
        pages += 1
        params = {"instId": inst, "bar": bar, "limit": "100"}
        if after:
            params["after"] = str(after)
        elif not got:
            # 先拿最近一段
            for c in okx.candles(inst, bar, 300):
                got[c["ts"]] = c
            after = min(got) if got else None
            continue
        data = okx.get("/api/v5/market/history-candles", params, ttl=0).get("data") or []
        if not data:
            break
        oldest = int(data[-1][0])
        if after is not None and oldest >= after:
            break
        for c in _parse_candles(data):
            got[c["ts"]] = c
        after = oldest
        if len(data) < 100:
            break
    rows = [got[k] for k in sorted(got)]
    if len(rows) > need:
        rows = rows[-need:]
    _save(path, rows)
    return rows


def fetch_funding(okx: OkxPublic, inst: str) -> list[dict]:
    path = CACHE / f"{inst}_funding.json"
    got = {r["ts"]: r for r in _load(path)}
    after = min(got) if got else None
    pages = 0
    while pages < 8 and len(got) < 90 * 3:
        pages += 1
        params = {"instId": inst, "limit": "100"}
        if after:
            params["after"] = str(after)
        data = okx.get("/api/v5/public/funding-rate-history", params, ttl=0).get("data") or []
        if not data:
            break
        oldest = None
        for row in data:
            ts = int(row["fundingTime"])
            got[ts] = {"ts": ts, "rate": float(row["fundingRate"])}
            oldest = ts if oldest is None else min(oldest, ts)
        if oldest is None or (after is not None and oldest >= after) or len(data) < 100:
            break
        after = oldest
    rows = [got[k] for k in sorted(got)]
    _save(path, rows)
    return rows


def fetch_oi(okx: OkxPublic, inst: str) -> list[dict]:
    path = CACHE / f"{inst}_oi.json"
    got = {r["ts"]: r for r in _load(path)}
    end = min(got) if got else None
    pages = 0
    while pages < 30 and len(got) < 90 * 24:
        pages += 1
        params = {"instId": inst, "period": "1H"}
        if end:
            params["end"] = str(end)
        try:
            data = okx.get("/api/v5/rubik/stat/contracts/open-interest-history", params, ttl=0).get("data") or []
        except Exception as e:  # noqa: BLE001
            print(f"    OI 停止 {inst}: {e}", flush=True)
            break
        if not data:
            break
        oldest = int(data[-1][0])
        if end is not None and oldest >= end:
            break
        for row in data:
            ts = int(row[0])
            got[ts] = {"ts": ts, "oiUsd": float(row[3])}
        end = oldest
        if len(data) < 100:
            break
    rows = [got[k] for k in sorted(got)]
    _save(path, rows)
    return rows


def main() -> None:
    CACHE.mkdir(parents=True, exist_ok=True)
    okx = OkxPublic(gap=0.11)
    symbols = pick_symbols(okx)
    (CACHE / "symbols.json").write_text(json.dumps(symbols, indent=2), encoding="utf-8")
    print("标的", len(symbols), " ".join(s.split("-")[0] for s in symbols), flush=True)
    for inst in symbols:
        try:
            a = fetch_candles(okx, inst, "15m", NEED["15m"])
            b = fetch_candles(okx, inst, "1H", NEED["1H"])
            c = fetch_candles(okx, inst, "4H", NEED["4H"])
            f = fetch_funding(okx, inst)
            o = fetch_oi(okx, inst)
            print(f"{inst} 15m={len(a)} 1H={len(b)} 4H={len(c)} fund={len(f)} oi={len(o)}", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"跳过 {inst}: {e}", flush=True)


if __name__ == "__main__":
    main()
