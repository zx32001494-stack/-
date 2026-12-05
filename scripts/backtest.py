#!/usr/bin/env python3
"""下载 OKX 公共 K 线并离线回测。结果写到 data/backtest_report.json，可 --seed 写入 state。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from engine.backtest import run_backtest, summarize  # noqa: E402
from engine.okx_client import OkxPublic  # noqa: E402
from engine.store import STATE_PATH, save_state  # noqa: E402

SYMBOLS = [
    "BTC-USDT-SWAP",
    "ETH-USDT-SWAP",
    "BNB-USDT-SWAP",
    "SOL-USDT-SWAP",
    "XRP-USDT-SWAP",
    "DOGE-USDT-SWAP",
    "ADA-USDT-SWAP",
    "AVAX-USDT-SWAP",
    "LINK-USDT-SWAP",
    "LTC-USDT-SWAP",
    "DOT-USDT-SWAP",
    "SUI-USDT-SWAP",
]
CACHE = ROOT / "data" / "cache"
NEED = {"15m": 18 * 96, "1H": 18 * 24, "4H": 18 * 6}


def _load(path: Path):
    if path.exists() and path.stat().st_size > 10:
        return json.loads(path.read_text(encoding="utf-8"))
    return None


def fetch_candles(okx: OkxPublic, inst: str, bar: str, need: int) -> list[dict]:
    path = CACHE / f"{inst}_{bar}.json"
    got = _load(path)
    if got:
        return got
    print(f"  下载 {inst} {bar} ×{need}", flush=True)
    rows = okx.history(inst, bar, need)
    path.write_text(json.dumps(rows), encoding="utf-8")
    return rows


def fetch_oi(okx: OkxPublic, inst: str) -> list[dict]:
    path = CACHE / f"{inst}_oi.json"
    got = _load(path)
    if got:
        return got
    print(f"  下载 {inst} OI", flush=True)
    got_map = {}
    end = None
    for _ in range(6):
        params = {"instId": inst, "period": "1H"}
        if end:
            params["end"] = str(end)
        data = okx.get("/api/v5/rubik/stat/contracts/open-interest-history", params).get("data") or []
        if not data:
            break
        for row in data:
            got_map[int(row[0])] = {"ts": int(row[0]), "oiUsd": float(row[3])}
        end = int(data[-1][0])
        if len(data) < 100:
            break
    rows = [got_map[k] for k in sorted(got_map)]
    path.write_text(json.dumps(rows), encoding="utf-8")
    return rows


def fetch_funding(okx: OkxPublic, inst: str) -> list[dict]:
    path = CACHE / f"{inst}_funding.json"
    got = _load(path)
    if got:
        return got
    print(f"  下载 {inst} funding", flush=True)
    rows = okx.funding_history(inst)
    # 多翻几页
    if rows:
        end = rows[0]["ts"]
        for _ in range(3):
            data = okx.get(
                "/api/v5/public/funding-rate-history",
                {"instId": inst, "limit": "100", "after": str(end)},
            ).get("data") or []
            if not data:
                break
            extra = []
            for row in data:
                extra.append({"ts": int(row["fundingTime"]), "rate": float(row["fundingRate"])})
            rows.extend(extra)
            end = int(data[-1]["fundingTime"])
            if len(data) < 100:
                break
    uniq = {r["ts"]: r for r in rows}
    rows = [uniq[k] for k in sorted(uniq)]
    path.write_text(json.dumps(rows), encoding="utf-8")
    return rows


def load_data(okx: OkxPublic) -> dict:
    CACHE.mkdir(parents=True, exist_ok=True)
    data = {}
    for inst in SYMBOLS:
        try:
            data[inst] = {
                "15m": fetch_candles(okx, inst, "15m", NEED["15m"]),
                "1H": fetch_candles(okx, inst, "1H", NEED["1H"]),
                "4H": fetch_candles(okx, inst, "4H", NEED["4H"]),
                "oi": fetch_oi(okx, inst),
                "funding": fetch_funding(okx, inst),
            }
            print(
                f"  {inst} 15m={len(data[inst]['15m'])} 1H={len(data[inst]['1H'])} oi={len(data[inst]['oi'])}",
                flush=True,
            )
        except Exception as e:  # noqa: BLE001
            print(f"  跳过 {inst}: {e}", flush=True)
    return data


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", action="store_true", help="把回测状态写入 data/state.json")
    args = parser.parse_args()
    okx = OkxPublic(gap=0.12)
    print("下载 OKX 公共数据…", flush=True)
    data = load_data(okx)
    print("回测…", flush=True)
    state = run_backtest(data)
    report = summarize(state)
    out = ROOT / "data" / "backtest_report.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.seed:
        save_state(state, STATE_PATH)
        print(f"已写入 {STATE_PATH}")


if __name__ == "__main__":
    main()
