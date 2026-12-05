"""OKX 公共 REST。限速、缓存、不带密钥。"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HOST = "https://www.okx.com"
UA = "OkxPaperBoard/1.0"


class OkxError(RuntimeError):
    pass


class OkxPublic:
    def __init__(self, cache_dir: Path | None = None, gap: float = 0.12):
        self.gap = gap
        self._next = 0.0
        self._mem: dict[str, tuple[float, object]] = {}
        self.cache_dir = cache_dir

    def _throttle(self) -> None:
        wait = self._next - time.time()
        if wait > 0:
            time.sleep(wait)
        self._next = time.time() + self.gap

    def get(self, path: str, params: dict | None = None, ttl: float = 0, retries: int = 3) -> dict:
        q = urllib.parse.urlencode(params or {}, doseq=True)
        url = f"{HOST}{path}" + (f"?{q}" if q else "")
        now = time.time()
        if ttl and url in self._mem and now - self._mem[url][0] < ttl:
            return self._mem[url][1]  # type: ignore[return-value]
        last_err = None
        for i in range(retries):
            self._throttle()
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=20) as resp:
                    body = json.loads(resp.read().decode())
                if str(body.get("code")) not in ("0", "None") and body.get("code") not in (0, "0"):
                    raise OkxError(body.get("msg") or str(body)[:200])
                if ttl:
                    self._mem[url] = (time.time(), body)
                return body
            except urllib.error.HTTPError as e:
                last_err = e
                if e.code in (429, 500, 502, 503):
                    time.sleep(0.4 * (i + 1))
                    continue
                raise OkxError(f"HTTP {e.code} {path}") from e
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ConnectionError, OSError) as e:
                last_err = e
                time.sleep(0.3 * (i + 1))
        raise OkxError(f"请求失败 {path}: {last_err}")

    def ping(self) -> tuple[bool, float, str]:
        t0 = time.time()
        try:
            self.get("/api/v5/public/time", ttl=0, retries=1)
            return True, (time.time() - t0) * 1000, "ok"
        except Exception as e:  # noqa: BLE001
            return False, (time.time() - t0) * 1000, str(e)[:160]

    def tickers(self) -> list[dict]:
        data = self.get("/api/v5/market/tickers", {"instType": "SWAP"}, ttl=8).get("data") or []
        out = []
        for t in data:
            inst = t.get("instId") or ""
            if not inst.endswith("-USDT-SWAP"):
                continue
            try:
                last = float(t["last"])
                op = float(t.get("open24h") or last)
                hi = float(t.get("high24h") or last)
                lo = float(t.get("low24h") or last)
                base = float(t.get("volCcy24h") or 0)
            except (TypeError, ValueError):
                continue
            if last <= 0:
                continue
            out.append(
                {
                    "instId": inst,
                    "symbol": inst.split("-")[0],
                    "last": last,
                    "open": op,
                    "high": hi,
                    "low": lo,
                    "chg": (last - op) / op if op else 0,
                    "amp": (hi - lo) / op if op else 0,
                    "quoteVol": base * last,
                    "ts": int(t.get("ts") or 0),
                }
            )
        return out

    def ticker(self, inst: str) -> dict | None:
        data = self.get("/api/v5/market/ticker", {"instId": inst}, ttl=5).get("data") or []
        if not data:
            return None
        rows = self.tickers.__wrapped__ if False else None  # noqa: keep simple parse
        t = data[0]
        last = float(t["last"])
        op = float(t.get("open24h") or last)
        return {
            "instId": inst,
            "symbol": inst.split("-")[0],
            "last": last,
            "open": op,
            "high": float(t.get("high24h") or last),
            "low": float(t.get("low24h") or last),
            "chg": (last - op) / op if op else 0,
            "amp": (float(t.get("high24h") or last) - float(t.get("low24h") or last)) / op if op else 0,
            "quoteVol": float(t.get("volCcy24h") or 0) * last,
            "ts": int(t.get("ts") or 0),
        }

    def candles(self, inst: str, bar: str, limit: int = 200) -> list[dict]:
        data = self.get(
            "/api/v5/market/candles",
            {"instId": inst, "bar": bar, "limit": str(min(limit, 300))},
            ttl=20,
        ).get("data") or []
        return _parse_candles(data)

    def history(self, inst: str, bar: str, need: int) -> list[dict]:
        """合并最新与历史 K 线，升序、去重。"""
        got: dict[int, dict] = {}
        for c in self.candles(inst, bar, min(300, need)):
            got[c["ts"]] = c
        after = None
        guard = 0
        while len(got) < need and guard < 120:
            guard += 1
            params = {"instId": inst, "bar": bar, "limit": "100"}
            if after:
                params["after"] = str(after)
            data = self.get("/api/v5/market/history-candles", params, ttl=0).get("data") or []
            if not data:
                break
            parsed = _parse_candles(data)
            for c in parsed:
                got[c["ts"]] = c
            after = data[-1][0]
            if len(data) < 100:
                break
        rows = sorted(got.values(), key=lambda x: x["ts"])
        return rows[-need:]

    def open_interest(self) -> dict[str, dict]:
        data = self.get("/api/v5/public/open-interest", {"instType": "SWAP"}, ttl=60).get("data") or []
        out = {}
        for row in data:
            inst = row.get("instId") or ""
            if not inst.endswith("-USDT-SWAP"):
                continue
            try:
                out[inst] = {
                    "oi": float(row.get("oi") or 0),
                    "oiCcy": float(row.get("oiCcy") or 0),
                    "oiUsd": float(row.get("oiUsd") or 0),
                    "ts": int(row.get("ts") or 0),
                }
            except ValueError:
                continue
        return out

    def oi_history(self, inst: str) -> list[dict]:
        data = self.get(
            "/api/v5/rubik/stat/contracts/open-interest-history",
            {"instId": inst, "period": "1H"},
            ttl=600,
        ).get("data") or []
        rows = []
        for row in data:
            try:
                rows.append({"ts": int(row[0]), "oi": float(row[1]), "oiCcy": float(row[2]), "oiUsd": float(row[3])})
            except (TypeError, ValueError, IndexError):
                continue
        rows.sort(key=lambda x: x["ts"])
        return rows

    def funding(self, inst: str) -> float | None:
        data = self.get("/api/v5/public/funding-rate", {"instId": inst}, ttl=300).get("data") or []
        if not data:
            return None
        try:
            return float(data[0]["fundingRate"])
        except (KeyError, TypeError, ValueError):
            return None

    def funding_history(self, inst: str) -> list[dict]:
        data = self.get(
            "/api/v5/public/funding-rate-history",
            {"instId": inst, "limit": "100"},
            ttl=600,
        ).get("data") or []
        rows = []
        for row in data:
            try:
                rows.append({"ts": int(row["fundingTime"]), "rate": float(row["fundingRate"])})
            except (KeyError, TypeError, ValueError):
                continue
        rows.sort(key=lambda x: x["ts"])
        return rows

    def books(self, inst: str, sz: int = 50) -> dict:
        data = self.get("/api/v5/market/books", {"instId": inst, "sz": str(sz)}, ttl=3).get("data") or []
        if not data:
            return {"bids": [], "asks": [], "ts": 0}
        row = data[0]
        def side(key):
            out = []
            for lv in row.get(key) or []:
                try:
                    out.append((float(lv[0]), float(lv[1])))
                except (TypeError, ValueError, IndexError):
                    continue
            return out
        return {"bids": side("bids"), "asks": side("asks"), "ts": int(row.get("ts") or 0)}

    def instruments(self) -> dict[str, dict]:
        data = self.get("/api/v5/public/instruments", {"instType": "SWAP"}, ttl=3600).get("data") or []
        out = {}
        for row in data:
            inst = row.get("instId") or ""
            if not inst.endswith("-USDT-SWAP") or row.get("state") != "live":
                continue
            try:
                out[inst] = {
                    "ctVal": float(row.get("ctVal") or 0),
                    "lotSz": float(row.get("lotSz") or 1),
                    "tickSz": float(row.get("tickSz") or 0),
                    "minSz": float(row.get("minSz") or 0),
                }
            except ValueError:
                continue
        return out

    def long_short_ratio(self, ccy: str) -> float | None:
        try:
            data = self.get(
                "/api/v5/rubik/stat/contracts/long-short-account-ratio",
                {"ccy": ccy, "period": "1H"},
                ttl=600,
                retries=1,
            ).get("data") or []
        except OkxError:
            return None
        if not data:
            return None
        row = data[0]
        try:
            return float(row[1] if isinstance(row, list) else row.get("ratio") or row.get("longShortRatio"))
        except (TypeError, ValueError, IndexError, AttributeError):
            return None


def _parse_candles(data: list) -> list[dict]:
    rows = []
    for row in data:
        try:
            rows.append(
                {
                    "ts": int(row[0]),
                    "o": float(row[1]),
                    "h": float(row[2]),
                    "l": float(row[3]),
                    "c": float(row[4]),
                    "vol": float(row[5] or 0),
                    "confirm": (str(row[8]) == "1") if len(row) > 8 else True,
                }
            )
        except (TypeError, ValueError, IndexError):
            continue
    rows.sort(key=lambda x: x["ts"])
    # 去重
    uniq = {}
    for r in rows:
        uniq[r["ts"]] = r
    return [uniq[k] for k in sorted(uniq)]


def depth_bands(book: dict, ct_val: float, bps_list=(5, 10, 25)) -> dict:
    bids, asks = book.get("bids") or [], book.get("asks") or []
    if not bids or not asks:
        return {"mid": None, "spread": None, "bands": []}
    best_bid, best_ask = bids[0][0], asks[0][0]
    mid = (best_bid + best_ask) / 2
    spread = (best_ask - best_bid) / mid if mid else None
    bands = []
    for bps in bps_list:
        width = mid * bps / 10_000
        bid_usd = sum(px * sz * ct_val for px, sz in bids if px >= mid - width)
        ask_usd = sum(px * sz * ct_val for px, sz in asks if px <= mid + width)
        bands.append({"bps": bps, "bidUsd": bid_usd, "askUsd": ask_usd})
    return {"mid": mid, "spread": spread, "bands": bands}
