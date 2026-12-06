"""策略-流动性 第三版：高周期定方向，1 分钟扫流动性后收回入场，TP1 早锁利，保本后追踪。

独立实现，实盘纸面和走步回测共用这里的信号与出场规则。只用 OKX 公共 1m K 线和资金费。
成本：吃单 0.05% + 单边滑点 0.015%，资金费按 8 小时结算。同一根 1m 里止损和止盈都碰到时按止损算。
"""

from __future__ import annotations

import json
import math
from pathlib import Path

from .config import COST_RATE

ROOT = Path(__file__).resolve().parents[1]
CACHE1M = ROOT / "data" / "cache1m"
CACHE = ROOT / "data" / "cache"
M1 = 60_000
M15 = 15 * M1
H1 = 60 * M1
H8 = 8 * H1

DEFAULTS = {
    # 高周期方向
    "ema_fast": 20,
    "ema_slow": 50,
    "er_len": 12,
    "er_min": 0.30,
    "need15": True,       # 15m EMA 也要同向
    # 流动性位与扫单
    "lvl_bars": 8,        # 最近 N 根已收盘 15m 的高/低点
    "arm_min": 10,        # 扫过之后多少分钟内必须收回
    "max_depth_atr": 1.2, # 扫得太深（> x 个 15m ATR）视为真突破，不做
    "buf_atr1": 0.5,      # 结构止损：扫单极值外 x 个 1m ATR
    "min_stop": 0.0045,
    "stop_atr1h": 0.0,    # 止损至少 x 个 1H ATR（0 = 只用结构止损）
    "max_stop": 0.04,
    "need4h": False,      # True=4H EMA 必须同向；"soft"=4H 只要不反向；False=不看 4H
    "chop_mr": False,     # 1H 不成趋势时，在 15m 区间上下沿做扫单收回的均值回归
    # 出场
    "tp1_r": 0.8,
    "tp1_frac": 0.5,
    "be_buf": 2.2,        # TP1 后止损挪到开仓价 + be_buf×单边成本（净保本）
    "trail_atr15": 2.0,
    "trail_atr1h": 0.0,   # >0 时改用 1H ATR 追踪
    "time_min": 240,      # TP1 前最长持仓
    "max_hold_min": 1440,
    "flip_exit": True,    # 高周期方向翻转平掉剩余
    # 组合
    "risk_pct": 0.005,
    "lev_cap": 5,
    "margin_cap": 0.30,   # 单笔保证金上限（占风险本金）
    "max_pos": 3,         # 与 risk.can_open 的 3 仓上限一致
    "cooldown_min": 60,
    # 学习
    "learn_gate": 0.0,    # 0 = 只记录；>0 = 学到的胜率估计低于此值的信号跳过
    "learn_min_n": 25,
}


# ---------- 数据 ----------

def load_1m(inst: str) -> dict | None:
    p = CACHE1M / f"{inst}_1m.json"
    if not p.exists():
        return None
    rows = json.loads(p.read_text(encoding="utf-8"))
    rows = [r for r in rows if r.get("confirm", True)]
    if len(rows) < 5000:
        return None
    return {
        "t": [r["ts"] for r in rows],
        "o": [r["o"] for r in rows],
        "h": [r["h"] for r in rows],
        "l": [r["l"] for r in rows],
        "c": [r["c"] for r in rows],
        "v": [r.get("vol") or 0.0 for r in rows],
    }


def load_funding(inst: str) -> list[tuple[int, float]]:
    p = CACHE / f"{inst}_funding.json"
    if not p.exists():
        return []
    return [(r["ts"], r["rate"]) for r in json.loads(p.read_text(encoding="utf-8"))]


def aggregate(d: dict, tf: int) -> dict:
    out = {"t": [], "o": [], "h": [], "l": [], "c": [], "v": []}
    cur = None
    for i, ts in enumerate(d["t"]):
        b = ts - ts % tf
        if b != cur:
            cur = b
            out["t"].append(b)
            out["o"].append(d["o"][i])
            out["h"].append(d["h"][i])
            out["l"].append(d["l"][i])
            out["c"].append(d["c"][i])
            out["v"].append(d["v"][i])
        else:
            if d["h"][i] > out["h"][-1]:
                out["h"][-1] = d["h"][i]
            if d["l"][i] < out["l"][-1]:
                out["l"][-1] = d["l"][i]
            out["c"][-1] = d["c"][i]
            out["v"][-1] += d["v"][i]
    return out


def _cols(rows: list[dict]) -> dict:
    return {
        "t": [r["ts"] for r in rows],
        "o": [r["o"] for r in rows],
        "h": [r["h"] for r in rows],
        "l": [r["l"] for r in rows],
        "c": [r["c"] for r in rows],
        "v": [r.get("vol") or 0.0 for r in rows],
    }


def ema(xs: list[float], n: int) -> list[float]:
    k = 2 / (n + 1)
    out = []
    e = None
    for x in xs:
        e = x if e is None else e + k * (x - e)
        out.append(e)
    return out


def atr_series(h, l, c, n=14) -> list[float]:
    out = []
    a = None
    for i in range(len(c)):
        tr = h[i] - l[i] if i == 0 else max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
        a = tr if a is None else a + (tr - a) / n
        out.append(a)
    return out


def er_series(c: list[float], n: int) -> list[float]:
    out = [0.0] * len(c)
    for i in range(n, len(c)):
        net = abs(c[i] - c[i - n])
        path = sum(abs(c[j] - c[j - 1]) for j in range(i - n + 1, i + 1))
        out[i] = net / path if path else 0.0
    return out


# ---------- 信号 ----------

def build_context(d: dict, p: dict, native: dict | None = None) -> dict:
    """为每根 1m 准备只用已收盘高周期 K 的方向和流动性位。

    回测用 1m 聚合出 15m/1H/4H；实盘纸面直接传 OKX 原生的已收盘 15m/1H/4H（native）。
    """
    if native:
        h1, m15, h4 = (_cols(native["1H"]), _cols(native["15m"]), _cols(native.get("4H") or []))
    else:
        h1 = aggregate(d, H1)
        m15 = aggregate(d, M15)
        h4 = aggregate(d, 4 * H1)
    ef1 = ema(h1["c"], p["ema_fast"])
    es1 = ema(h1["c"], p["ema_slow"])
    er1 = er_series(h1["c"], p["er_len"])
    ef15 = ema(m15["c"], p["ema_fast"])
    es15 = ema(m15["c"], p["ema_slow"])
    atr15 = atr_series(m15["h"], m15["l"], m15["c"])
    atr1 = atr_series(h1["h"], h1["l"], h1["c"])
    ef4 = ema(h4["c"], p["ema_fast"])
    es4 = ema(h4["c"], p["ema_slow"])
    return {"h1": h1, "m15": m15, "ef1": ef1, "es1": es1, "er1": er1, "ef15": ef15, "es15": es15, "atr15": atr15,
            "atr1h": atr1, "h4": h4, "ef4": ef4, "es4": es4}


def trend_parts(ctx: dict, j1: int, j15: int, p: dict) -> dict:
    """拆开趋势条件，方便统计是哪一道把方向挡掉。缺数据时 ready=False。"""
    out = {
        "ready": False, "up_ema": False, "dn_ema": False, "slope_up": False, "slope_dn": False,
        "er_ok": False, "m15_up": False, "m15_dn": False, "h4_ready": False, "h4_up": False, "h4_dn": False,
    }
    if j1 < p["ema_slow"] or j15 < p["ema_slow"] or j1 < 3:
        return out
    out["ready"] = True
    ef, es, er = ctx["ef1"][j1], ctx["es1"][j1], ctx["er1"][j1]
    c1 = ctx["h1"]["c"][j1]
    slope = ef - ctx["ef1"][j1 - 3]
    out["up_ema"] = ef > es and c1 > es
    out["dn_ema"] = ef < es and c1 < es
    out["slope_up"] = slope > 0
    out["slope_dn"] = slope < 0
    out["er_ok"] = er >= p["er_min"]
    out["m15_up"] = ctx["ef15"][j15] > ctx["es15"][j15]
    out["m15_dn"] = ctx["ef15"][j15] < ctx["es15"][j15]
    j4 = ctx.get("_j4", -1)
    out["h4_ready"] = j4 >= 20
    if out["h4_ready"]:
        out["h4_up"] = ctx["ef4"][j4] > ctx["es4"][j4]
        out["h4_dn"] = ctx["ef4"][j4] < ctx["es4"][j4]
    return out


def trend_block(parts: dict, p: dict) -> str:
    """第一道没过的条件。空字符串表示多或空方向成立。"""
    if not parts["ready"]:
        return "warmup"
    up = parts["up_ema"] and parts["slope_up"] and parts["er_ok"]
    dn = parts["dn_ema"] and parts["slope_dn"] and parts["er_ok"]
    if p.get("need15"):
        up = up and parts["m15_up"]
        dn = dn and parts["m15_dn"]
    mode = p.get("need4h")
    if mode and not parts["h4_ready"]:
        return "need4h"
    if mode == "soft":
        if up and parts["h4_dn"]:
            up = False
        if dn and parts["h4_up"]:
            dn = False
    elif mode:
        up = up and parts["h4_up"]
        dn = dn and parts["h4_dn"]
    if up or dn:
        return ""
    if not (parts["up_ema"] or parts["dn_ema"]):
        return "ema"
    if (parts["up_ema"] and not parts["slope_up"]) or (parts["dn_ema"] and not parts["slope_dn"]):
        return "slope"
    if not parts["er_ok"]:
        return "er_min"
    if p.get("need15") and ((parts["up_ema"] and not parts["m15_up"]) or (parts["dn_ema"] and not parts["m15_dn"])):
        return "need15"
    if mode:
        return "need4h"
    return "flat"


def parts_ready(ctx: dict, j1: int, j15: int, p: dict) -> bool:
    return j1 >= p["ema_slow"] and j15 >= p["ema_slow"] and j1 >= 3


def trend_at(ctx: dict, j1: int, j15: int, p: dict) -> int:
    """j1/j15 是最后一根已收盘高周期 K 的下标。"""
    parts = trend_parts(ctx, j1, j15, p)
    if trend_block(parts, p):
        return 0
    up = parts["up_ema"] and parts["slope_up"] and parts["er_ok"]
    dn = parts["dn_ema"] and parts["slope_dn"] and parts["er_ok"]
    if p.get("need15"):
        up = up and parts["m15_up"]
        dn = dn and parts["m15_dn"]
    mode = p.get("need4h")
    if mode == "soft":
        if up and parts["h4_dn"]:
            up = False
        if dn and parts["h4_up"]:
            dn = False
    elif mode:
        up = up and parts["h4_up"]
        dn = dn and parts["h4_dn"]
    return 1 if up else -1 if dn else 0


def gen_signals(inst: str, d: dict, p: dict, t_start: int, t_end: int, ctx: dict | None = None, audit: dict | None = None) -> list[dict]:
    ctx = ctx or build_context(d, p)
    h1t, m15t = ctx["h1"]["t"], ctx["m15"]["t"]
    m15 = ctx["m15"]
    atr1 = atr_series(d["h"], d["l"], d["c"])
    vavg = ema(d["v"], 30)
    t, o, h, l, c, v = d["t"], d["o"], d["h"], d["l"], d["c"], d["v"]
    sigs = []
    j1 = j15 = -1
    j4 = -1
    h4t = ctx["h4"]["t"]
    ctx["_j4"] = -1
    armed = None  # (side, level, extreme, start_i, sweep_vol)
    L = p["lvl_bars"]
    for i in range(len(t)):
        ts = t[i]
        while j1 + 1 < len(h1t) and h1t[j1 + 1] + H1 <= ts:
            j1 += 1
        while j15 + 1 < len(m15t) and m15t[j15 + 1] + M15 <= ts:
            j15 += 1
        while j4 + 1 < len(h4t) and h4t[j4 + 1] + 4 * H1 <= ts:
            j4 += 1
        ctx["_j4"] = j4
        if ts < t_start - 3 * 86400_000 or j15 < L + 2:
            continue
        if ts >= t_end:
            break
        in_win = t_start <= ts < t_end
        tr = trend_at(ctx, j1, j15, p)
        parts = trend_parts(ctx, j1, j15, p) if audit is not None and in_win else None
        chop = bool(p.get("chop_mr")) and tr == 0 and parts_ready(ctx, j1, j15, p)
        if tr == 0 and not chop:
            if audit is not None and in_win:
                audit[trend_block(parts, p)] = audit.get(trend_block(parts, p), 0) + 1
            armed = None
            continue
        lo_lvl = min(m15["l"][j15 - L + 1 : j15 + 1])
        hi_lvl = max(m15["h"][j15 - L + 1 : j15 + 1])
        a15 = ctx["atr15"][j15]
        if chop:
            if armed and len(armed) > 5 and armed[5] != "chop":
                armed = None
        elif armed and ((armed[0] == "long") != (tr == 1) or (len(armed) > 5 and armed[5] != "trend")):
            armed = None
        if armed is None:
            if tr == 1 and l[i] < lo_lvl:
                armed = ["long", lo_lvl, l[i], i, v[i], "trend"]
            elif tr == -1 and h[i] > hi_lvl:
                armed = ["short", hi_lvl, h[i], i, v[i], "trend"]
            elif chop and l[i] < lo_lvl:
                armed = ["long", lo_lvl, l[i], i, v[i], "chop"]
            elif chop and h[i] > hi_lvl:
                armed = ["short", hi_lvl, h[i], i, v[i], "chop"]
            if armed is None:
                if audit is not None and in_win:
                    key = "chop_no_sweep" if chop else "no_sweep"
                    audit[key] = audit.get(key, 0) + 1
                continue
        side, lvl, ext, i0, sv = armed[:5]
        mode = armed[5] if len(armed) > 5 else "trend"
        if side == "long":
            ext = min(ext, l[i])
        else:
            ext = max(ext, h[i])
        armed[2] = ext
        armed[4] = max(sv, v[i])
        depth = abs(lvl - ext)
        if a15 and depth > p["max_depth_atr"] * a15:
            if audit is not None and in_win:
                audit["depth"] = audit.get("depth", 0) + 1
            armed = None
            continue
        if i - i0 > p["arm_min"]:
            if audit is not None and in_win:
                audit["arm_timeout"] = audit.get("arm_timeout", 0) + 1
            armed = None
            continue
        reclaim = (c[i] > lvl and c[i] > o[i]) if side == "long" else (c[i] < lvl and c[i] < o[i])
        if not reclaim:
            continue
        armed = None
        if ts < t_start:
            continue
        entry = c[i]
        buf = p["buf_atr1"] * atr1[i]
        sl = ext - buf if side == "long" else ext + buf
        dist = abs(entry - sl) / entry
        floor = max(p["min_stop"], p["stop_atr1h"] * ctx["atr1h"][j1] / entry)
        if dist < floor:
            sl = entry * (1 - floor) if side == "long" else entry * (1 + floor)
            dist = floor
        if dist > p["max_stop"]:
            if audit is not None and in_win:
                audit["max_stop"] = audit.get("max_stop", 0) + 1
            continue
        if audit is not None and in_win:
            audit["signal"] = audit.get("signal", 0) + 1
            if mode == "chop":
                audit["signal_chop"] = audit.get("signal_chop", 0) + 1
        # 学习用的特征
        er = ctx["er1"][j1]
        feats = {
            "er_hi": er >= p["er_min"] + 0.15,
            "vol_spike": vavg[i - 1] > 0 and armed is None and sv >= 2.5 * vavg[max(0, i0 - 1)],
            "deep": a15 > 0 and depth >= 0.3 * a15,
            "fast": i - i0 <= 2,
            "us_hours": 13 <= (ts // H1) % 24 <= 20,
            "wide_stop": dist >= 0.008,
            "chop": mode == "chop",
        }
        sigs.append({
            "inst": inst, "i": i, "ts": ts + M1, "side": side, "entry": entry, "sl": sl,
            "dist": dist, "feats": feats,
        })
    return sigs


# ---------- 单笔路径（按单位数量，和仓位大小无关） ----------

def exit_state(side: str, entry: float, sl0: float, opened_ts: int, p: dict) -> dict:
    """出场状态。实盘纸面和回测都用 exit_step 一根一根推进。"""
    sgn = 1 if side == "long" else -1
    R = abs(entry - sl0)
    return {"side": side, "sgn": sgn, "entry": entry, "sl0": sl0, "sl": sl0, "R": R,
            "tp1": entry + sgn * p["tp1_r"] * R, "kind": "hard", "left": 1.0, "peak": entry,
            "tp1Done": False, "tp1Ts": None, "openedTs": opened_ts, "beArmed": False, "labelTp": False}


STOP_REASON = {"hard": "触及止损", "be": "回本/平保离场", "trail": "追踪止盈收官"}


def exit_step(st: dict, h: float, l: float, c: float, ts: int, trail_atr: float, trend: int, p: dict) -> list[tuple]:
    """推进一根已收盘 1m。返回 [(时间, 比例, 价格, 原因)]。同根先判止损；新止损下一根才生效。"""
    if st["left"] <= 1e-9:
        return []
    side, sgn, entry = st["side"], st["sgn"], st["entry"]
    adv = l if side == "long" else h
    fav = h if side == "long" else l
    end = ts + M1
    if (adv - st["sl"]) * sgn <= 0:
        q = st["left"]
        st["left"] = 0.0
        return [(end, q, st["sl"], STOP_REASON[st["kind"]])]
    out = []
    R = st["R"]
    fav_move = (fav - entry) * sgn
    if p.get("early_be"):
        # 浮盈到 0.6–1.0R，并且至少盖住两倍往返费用，才把止损挪到开仓价加费用。新止损下一根才生效。
        round_trip = 2 * COST_RATE * entry
        arm = max(float(p.get("be_arm_r") or 0.8) * R, 2 * round_trip)
        if not st.get("beArmed") and fav_move + 1e-12 >= arm:
            be_px = entry * (1 + sgn * 2 * COST_RATE)
            if (be_px - st["sl"]) * sgn > 0:
                st["sl"] = be_px
                st["kind"] = "be"
            st["beArmed"] = True
        if fav_move + 1e-12 >= p["tp1_r"] * R:
            st["labelTp"] = True
            if st["tp1Ts"] is None:
                st["tp1Ts"] = ts
        if not st["tp1Done"] and fav_move + 1e-12 >= 1.5 * R:
            q = min(float(p.get("tp1_frac") or 0.5), st["left"])
            out.append((end, q, entry + sgn * 1.5 * R, "提前锁定波段"))
            st["left"] -= q
            st["tp1Done"] = True
            st["tp1Ts"] = ts
    elif not st["tp1Done"] and (fav - st["tp1"]) * sgn >= 0:
        q = min(p["tp1_frac"], st["left"])
        out.append((end, q, st["tp1"], "提前锁定波段"))
        st["left"] -= q
        st["tp1Done"] = True
        st["tp1Ts"] = ts
        be = entry * (1 + sgn * p["be_buf"] * COST_RATE)
        if (be - st["sl"]) * sgn > 0:
            st["sl"] = be
            st["kind"] = "be"
    if (fav - st["peak"]) * sgn > 0:
        st["peak"] = fav
    held = ts - st["openedTs"]
    if st["tp1Done"] or (p.get("early_be") and st.get("beArmed")):
        if trail_atr:
            mult = p["trail_atr1h"] if p.get("trail_atr1h") else p["trail_atr15"]
            tr = st["peak"] - sgn * mult * trail_atr
            if (tr - st["sl"]) * sgn > 0:
                st["sl"] = tr
                if (st["sl"] - entry) * sgn > p["be_buf"] * COST_RATE * entry:
                    st["kind"] = "trail"
    elif held >= p["time_min"] * M1:
        out.append((end, st["left"], c, "超时离场"))
        st["left"] = 0.0
        return out
    if st["left"] > 1e-9 and held >= p["max_hold_min"] * M1:
        out.append((end, st["left"], c, "超时离场"))
        st["left"] = 0.0
        return out
    if st["left"] > 1e-9 and p["flip_exit"] and trend == -sgn:
        out.append((end, st["left"], c, "追踪止盈收官" if st["tp1Done"] else "趋势翻转离场"))
        st["left"] = 0.0
    return out


def simulate_path(sig: dict, d: dict, ctx_trend, p: dict, funding: list[tuple[int, float]], atr15_at, atr1h_at=None) -> dict:
    side = sig["side"]
    sgn = 1 if side == "long" else -1
    entry = sig["entry"]
    st = exit_state(side, entry, sig["sl"], sig["ts"], p)
    R = st["R"]
    fills = []
    fund = 0.0
    t, h, l, c = d["t"], d["h"], d["l"], d["c"]
    fi = 0
    while fi < len(funding) and funding[fi][0] <= sig["ts"]:
        fi += 1
    i = sig["i"] + 1
    n = len(t)
    mae = 0.0
    use1h = bool(p.get("trail_atr1h")) and atr1h_at is not None
    while i < n and st["left"] > 1e-9:
        ts = t[i]
        while fi < len(funding) and funding[fi][0] <= ts:
            fund += -sgn * funding[fi][1] * c[i] * st["left"]
            fi += 1
        adv = l[i] if side == "long" else h[i]
        mae = max(mae, (entry - adv) * sgn / R)
        ta = (atr1h_at(ts) if use1h else atr15_at(ts)) if st["tp1Done"] or True else 0.0
        tr = ctx_trend(ts) if p["flip_exit"] else 0
        fills += exit_step(st, h[i], l[i], c[i], ts, ta, tr, p)
        i += 1
    if st["left"] > 1e-9:
        fills.append((t[-1] + M1, st["left"], c[-1], "未平仓"))
    exit_ts = fills[-1][0]
    gross = sum(q * (px - entry) * sgn for _, q, px, _ in fills)
    cost = COST_RATE * entry + sum(q * px * COST_RATE for _, q, px, _ in fills)
    unit_net = gross - cost + fund
    return {
        **sig,
        "R": R,
        "fills": fills,
        "exit_ts": exit_ts,
        "unit_net": unit_net,
        "unit_fund": fund,
        "unit_cost": cost,
        "tp1": st.get("labelTp") or st["tp1Done"],
        "tp1_ts": st["tp1Ts"],
        "mae": mae,
        "r_net": unit_net / R,
        "reason": fills[-1][3],
        "open_end": fills[-1][3] == "未平仓",
    }


def make_trend_fn(ctx: dict, p: dict):
    h1t, m15t = ctx["h1"]["t"], ctx["m15"]["t"]
    state = {"j1": -1, "j15": -1, "last": -1}

    def f(ts: int) -> int:
        if ts < state["last"]:
            state["j1"] = state["j15"] = -1
        state["last"] = ts
        j1, j15 = state["j1"], state["j15"]
        while j1 + 1 < len(h1t) and h1t[j1 + 1] + H1 <= ts:
            j1 += 1
        while j15 + 1 < len(m15t) and m15t[j15 + 1] + M15 <= ts:
            j15 += 1
        state["j1"], state["j15"] = j1, j15
        # 翻转只看 1H，避免 15m 抖动
        if j1 < p["ema_slow"]:
            return 0
        ef, es = ctx["ef1"][j1], ctx["es1"][j1]
        c1 = ctx["h1"]["c"][j1]
        if ef < es and c1 < es:
            return -1
        if ef > es and c1 > es:
            return 1
        return 0

    return f


def make_atr15_fn(ctx: dict, key: str = "atr15", bars: str = "m15", tf: int = M15):
    m15t = ctx[bars]["t"]
    a = ctx[key]
    state = {"j": -1, "last": -1}

    def f(ts: int) -> float:
        if ts < state["last"]:
            state["j"] = -1
        state["last"] = ts
        j = state["j"]
        while j + 1 < len(m15t) and m15t[j + 1] + tf <= ts:
            j += 1
        state["j"] = j
        return a[j] if j >= 0 else 0.0

    return f


# ---------- 自学习：按信号后的真实走势给特征加权 ----------

class Learner:
    """每个信号无论是否成交都记一笔“是否先到 TP1”。只用信号发出后已经结束的结果。"""

    def __init__(self, p: dict):
        self.p = p
        self.stats: dict[str, list[float]] = {}
        self.base = [0.0, 0.0]
        self.pending: list[tuple[int, dict, bool]] = []

    def _resolve(self, now: int) -> None:
        keep = []
        for done_ts, feats, ok in self.pending:
            if done_ts <= now:
                self.base[0] += ok
                self.base[1] += 1
                for k, on in feats.items():
                    if on:
                        s = self.stats.setdefault(k, [0.0, 0.0])
                        s[0] += ok
                        s[1] += 1
            else:
                keep.append((done_ts, feats, ok))
        self.pending = keep

    def weights(self) -> dict[str, float]:
        if self.base[1] <= 0:
            return {}
        b = self.base[0] / self.base[1]
        out = {}
        for k, (w, n) in self.stats.items():
            out[k] = ((w + 4 * b) / (n + 4)) - b
        return out

    def estimate(self, feats: dict, now: int) -> float | None:
        self._resolve(now)
        if self.base[1] < self.p["learn_min_n"]:
            return None
        b = (self.base[0] + 2) / (self.base[1] + 4)
        w = self.weights()
        return b + sum(w.get(k, 0.0) for k, on in feats.items() if on)

    def observe(self, trade: dict) -> None:
        done = trade["tp1_ts"] if trade["tp1"] else trade["exit_ts"]
        self.pending.append((done, trade["feats"], bool(trade["tp1"])))


# ---------- 组合层 ----------

def portfolio(paths: list[dict], p: dict, base: float, t_start: int, t_end: int, price_at=None, prior: list[dict] | None = None, specs: dict | None = None) -> dict:
    """按时间撮合：一个标的同时一笔，最多 max_pos 笔；风险本金 = 本金 + 已实现盈亏（只用已实现利润放大）。"""
    paths = sorted(paths, key=lambda x: x["ts"])
    learner = Learner(p)
    # 更早的信号结果先喂给学习器（只用信号前已结束的结果），实盘纸面也会带着历史学习继续跑
    for tr in sorted(prior or [], key=lambda x: x["ts"]):
        learner.observe(tr)
    realized = 0.0
    events = []  # (ts, cash) 已实现
    open_ = []
    taken = []
    last_exit: dict[str, int] = {}
    skipped_learn = 0
    skips: dict[str, int] = {}
    streak = 0
    cool_until = 0
    for tr in paths:
        now = tr["ts"]
        est = learner.estimate(tr["feats"], now)
        learner.observe(tr)
        # 结算已经发生的部分平仓
        for e in [e for e in events if e[0] <= now and not e[2]]:
            realized += e[1]
            e[2] = True
        cool_min = int(p.get("loss_cool_min") or 0)
        if cool_min > 0:
            closed = [x for x in open_ if x["exit_ts"] <= now]
            open_ = [x for x in open_ if x["exit_ts"] > now]
            for x in sorted(closed, key=lambda z: z["exit_ts"]):
                if x["net"] <= 0:
                    streak += 1
                    if streak >= int(p.get("loss_cool_n") or 2):
                        cool_until = x["exit_ts"] + cool_min * M1
                        streak = 0
                else:
                    streak = 0
            if now < cool_until:
                skips["连亏冷静"] = skips.get("连亏冷静", 0) + 1
                continue
        else:
            open_ = [x for x in open_ if x["exit_ts"] > now]
        if tr["inst"] in {x["inst"] for x in open_}:
            continue
        if now - last_exit.get(tr["inst"], 0) < p["cooldown_min"] * M1:
            continue
        pos_cap = int(p["max_pos"])
        if len(open_) >= pos_cap:
            if specs is not None:
                skips["仓位已满"] = skips.get("仓位已满", 0) + 1
            continue
        if p["learn_gate"] > 0 and est is not None and est < p["learn_gate"]:
            skipped_learn += 1
            continue
        booked = base + realized
        risk_base = booked if specs is not None else max(base * 0.5, booked)
        if specs is not None:
            from .sizing import MARGIN_FRAC, size_coin

            if booked <= 0:
                continue
            qty, _margin, _used_lev, _why = size_coin(
                tr["entry"], tr["sl"], booked, int(p["lev_cap"]), specs.get(tr["inst"]),
                float(p.get("risk_cap") or 0.02), p.get("max_min_notional"),
                float(p.get("margin_frac") or MARGIN_FRAC),
            )
            if qty <= 0:
                key = (_why or "size").split(" ")[0]
                skips[key] = skips.get(key, 0) + 1
                continue
            notional = qty * tr["entry"]
            # 每单保证金不超过已实现权益的一半，两单加起来不超过已实现权益。
            used_margin = sum(x["notional"] / max(x.get("lev") or 1, 1) for x in open_)
            if used_margin + _margin > booked * 1.001:
                skips["保证金占满"] = skips.get("保证金占满", 0) + 1
                continue
        else:
            risk_cash = risk_base * p["risk_pct"]
            qty = risk_cash / tr["R"]
            notional = qty * tr["entry"]
            cap = risk_base * p["margin_cap"] * p["lev_cap"]
            if notional > cap:
                qty *= cap / notional
                notional = cap
            tot = sum(x["notional"] for x in open_)
            room = risk_base * p["lev_cap"] - tot
            if room <= 0:
                continue
            if notional > room:
                qty *= room / notional
                notional = room
        net = qty * tr["unit_net"]
        rec = dict(tr, qty=qty, notional=notional, net=net, est=est, lev=_used_lev if specs is not None else int(p["lev_cap"]))
        # 拆成已实现事件（入场费在入场时扣）
        sgn = 1 if tr["side"] == "long" else -1
        events.append([now, -qty * COST_RATE * tr["entry"], False])
        for k, (fts, q, px, _) in enumerate(tr["fills"]):
            cash = qty * (q * (px - tr["entry"]) * sgn - q * px * COST_RATE)
            if k == len(tr["fills"]) - 1:
                cash += qty * tr["unit_fund"]
            events.append([fts, cash, False])
        open_.append(rec)
        taken.append(rec)
        last_exit[tr["inst"]] = tr["exit_ts"]
    # 资金曲线：已实现 + 持仓盯市（按小时）
    curve = mtm_curve(taken, base, t_start, t_end, price_at)
    if learner:
        learner._resolve(t_end + 1)
    out = summarize(taken, curve, base, skipped_learn, learner)
    if learner:
        out["learnBase"] = [learner.base[0], learner.base[1]]
    if skips:
        out["skips"] = skips
    return out


def mtm_curve(taken, base, t_start, t_end, price_at) -> list[tuple[int, float]]:
    pts = []
    evs = []
    for tr in taken:
        sgn = 1 if tr["side"] == "long" else -1
        evs.append((tr["ts"], -tr["qty"] * COST_RATE * tr["entry"]))
        for k, (fts, q, px, _) in enumerate(tr["fills"]):
            cash = tr["qty"] * (q * (px - tr["entry"]) * sgn - q * px * COST_RATE)
            if k == len(tr["fills"]) - 1:
                cash += tr["qty"] * tr["unit_fund"]
            evs.append((fts, cash))
    evs.sort()
    ei = 0
    real = 0.0
    step = 15 * M1
    ts = t_start - t_start % step
    while ts <= t_end:
        while ei < len(evs) and evs[ei][0] <= ts:
            real += evs[ei][1]
            ei += 1
        upl = 0.0
        if price_at:
            for tr in taken:
                if tr["ts"] <= ts < tr["exit_ts"]:
                    left = 1.0 - sum(q for fts, q, _, _ in tr["fills"] if fts <= ts)
                    px = price_at(tr["inst"], ts)
                    if px:
                        sgn = 1 if tr["side"] == "long" else -1
                        upl += tr["qty"] * left * ((px - tr["entry"]) * sgn - px * COST_RATE)
        pts.append((ts, base + real + upl))
        ts += step
    return pts


def summarize(taken, curve, base, skipped_learn=0, learner=None) -> dict:
    nets = [x["net"] for x in taken]
    wins = [x for x in nets if x > 0]
    losses = [x for x in nets if x <= 0]
    gw, gl = sum(wins), -sum(losses)
    peak = base
    dd = 0.0
    for _, eq in curve:
        peak = max(peak, eq)
        dd = max(dd, (peak - eq) / peak if peak else 0)
    reasons: dict[str, int] = {}
    for x in taken:
        reasons[x["reason"]] = reasons.get(x["reason"], 0) + 1
    longs = [x for x in taken if x["side"] == "long"]
    shorts = [x for x in taken if x["side"] == "short"]

    def pf(xs):
        w = sum(x["net"] for x in xs if x["net"] > 0)
        l = -sum(x["net"] for x in xs if x["net"] <= 0)
        return (w / l) if l > 0 else (None if w == 0 else 99.0)

    share = (max(wins) / gw) if gw > 0 else 0.0
    return {
        "net": sum(nets),
        "trades": len(taken),
        "wins": len(wins),
        "winRate": len(wins) / len(taken) if taken else 0.0,
        "pf": (gw / gl) if gl > 0 else (None if gw == 0 else 99.0),
        "maxDd": dd,
        "maxWinShare": share,
        "fees": sum(x["qty"] * x["unit_cost"] for x in taken),
        "funding": sum(x["qty"] * x["unit_fund"] for x in taken),
        "tp1Rate": (sum(1 for x in taken if x["tp1"]) / len(taken)) if taken else 0.0,
        "longs": len(longs),
        "shorts": len(shorts),
        "pfLong": pf(longs),
        "pfShort": pf(shorts),
        "avgNotional": (sum(x["notional"] for x in taken) / len(taken)) if taken else 0.0,
        "reasons": reasons,
        "skippedByLearning": skipped_learn,
        "learnedWeights": learner.weights() if learner else {},
        "final": curve[-1][1] if curve else base,
    }


# ---------- 走步 ----------

class Market:
    def __init__(self, insts: list[str]):
        self.d = {}
        self.fund = {}
        for inst in insts:
            x = load_1m(inst)
            if x:
                self.d[inst] = x
                self.fund[inst] = load_funding(inst)
        self.t0 = max(x["t"][0] for x in self.d.values())
        self.t1 = min(x["t"][-1] for x in self.d.values())
        self._idx = {inst: {ts: k for k, ts in enumerate(x["t"])} for inst, x in self.d.items()}

    def price_at(self, inst: str, ts: int) -> float | None:
        x = self.d[inst]
        k = self._idx[inst].get(ts - M1)
        if k is None:
            k = self._idx[inst].get(ts - 2 * M1)
        return x["c"][k] if k is not None else None

    def bounds(self, warm_days: float = 4) -> dict:
        a0 = self.t0 + int(warm_days * 86400_000)
        span = self.t1 - a0
        a = a0 + int(span * 0.5)
        b = a0 + int(span * 0.75)
        return {"IS": (a0, a), "Val": (a, b), "OOS": (b, self.t1 + 1)}


def run(mkt: Market, p: dict, start: int, end: int, base: float = 100_000.0, warm: int | None = None, symbols: list[str] | None = None, specs: dict | None = None) -> dict:
    q = dict(DEFAULTS)
    q.update(p)
    paths = []
    prior = []
    for inst, d in mkt.d.items():
        if symbols and inst.split("-")[0] not in symbols:
            continue
        ctx = build_context(d, q)
        tf = make_trend_fn(ctx, q)
        af = make_atr15_fn(ctx)
        a1f = make_atr15_fn(ctx, "atr1h", "h1", H1)
        if warm is not None and warm < start:
            for s in gen_signals(inst, d, q, warm, start, ctx):
                prior.append(simulate_path(s, d, tf, q, mkt.fund.get(inst, []), af, a1f))
        sigs = gen_signals(inst, d, q, start, end, ctx)
        tf = make_trend_fn(ctx, q)
        af = make_atr15_fn(ctx)
        a1f = make_atr15_fn(ctx, "atr1h", "h1", H1)
        for s in sigs:
            paths.append(simulate_path(s, d, tf, q, mkt.fund.get(inst, []), af, a1f))
    return portfolio(paths, q, base, start, end, mkt.price_at, prior, specs)


# ---------- 实盘纸面接口 ----------

def params(over: dict | None = None) -> dict:
    q = dict(DEFAULTS)
    q.update(LIVE_PARAMS)
    if over:
        q.update(over)
    return q


LIVE_PARAMS: dict = {}  # 走步样本内选中的参数，见 data/liq3_live.json
LIVE_SYMBOLS: list[str] = []


def _load_live() -> None:
    path = ROOT / "data" / "liq3_live.json"
    if path.exists():
        try:
            cfg = json.loads(path.read_text(encoding="utf-8"))
            LIVE_PARAMS.clear()
            LIVE_PARAMS.update(cfg.get("params") or {})
            LIVE_SYMBOLS[:] = cfg.get("symbols") or []
        except Exception:  # noqa: BLE001
            pass


_load_live()


def live_estimate(feats: dict) -> float | None:
    """用样本内+验证留下的学习权重估 TP1 先到的概率。"""
    path = ROOT / "data" / "liq3_live.json"
    if not path.exists():
        return None
    try:
        cfg = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    learn = cfg.get("learner") or {}
    base = learn.get("base") or [0, 0]
    if base[1] < params().get("learn_min_n", 25):
        return None
    b = (base[0] + 2) / (base[1] + 4)
    w = learn.get("weights") or {}
    return b + sum(w.get(k, 0.0) for k, on in feats.items() if on)


def pick_fresh(sigs: list[dict], now: int, since_ms: int | None, max_age_ms: int) -> dict | None:
    """since_ms 给定时，收下该时刻之后、当前之前的信号。否则只收 max_age 以内的最后一根。"""
    if since_ms is not None:
        fresh = [s for s in sigs if since_ms < s["ts"] <= now]
    else:
        fresh = [s for s in sigs if 0 <= now - s["ts"] <= max_age_ms]
    return fresh[-1] if fresh else None


def live_signal(inst: str, bars1m: list[dict], bars15: list[dict], bars1h: list[dict], bars4h: list[dict], now: int, max_age_ms: int = 4 * M1, since_ms: int | None = None) -> tuple[dict | None, str]:
    """用最近的已收盘 1m + 原生高周期 K 找扫单收回。

    纸面步进往往 10 分钟以上才跑一次，只看 4 分钟会把中间的信号全丢掉。
    传入 since_ms（上次已经看过的收盘时刻）就补上这段缺口。
    """
    p = params()
    if len(bars1m) < 60 or len(bars1h) < p["ema_slow"] + 5 or len(bars15) < p["ema_slow"] + 5:
        return None, "data_short"
    d = _cols(bars1m)
    ctx = build_context(d, p, {"1H": bars1h, "15m": bars15, "4H": bars4h})
    sigs = gen_signals(inst, d, p, d["t"][0] + 30 * M1, d["t"][-1] + M1, ctx)
    s = pick_fresh(sigs, now, since_ms, max_age_ms)
    if not s:
        return None, ("stale" if sigs else "no_setup")
    gate = p.get("learn_gate") or 0.0
    if gate > 0:
        est = live_estimate(s.get("feats") or {})
        if est is not None and est < gate:
            return None, "learn_gate"
    j1 = len(ctx["h1"]["t"]) - 1
    s["atr1h"] = ctx["atr1h"][j1]
    s["trend"] = trend_now(ctx, p)
    return s, ""


def trend_now(ctx: dict, p: dict) -> int:
    j1 = len(ctx["h1"]["t"]) - 1
    if j1 < p["ema_slow"]:
        return 0
    ef, es, c1 = ctx["ef1"][j1], ctx["es1"][j1], ctx["h1"]["c"][j1]
    if ef < es and c1 < es:
        return -1
    if ef > es and c1 > es:
        return 1
    return 0


def live_trend_atr(bars1h: list[dict]) -> tuple[int, float]:
    """给持仓用的 1H 翻转方向和 1H ATR。"""
    p = params()
    if len(bars1h) < p["ema_slow"] + 5:
        return 0, 0.0
    h1 = _cols(bars1h)
    ctx = {"h1": h1, "ef1": ema(h1["c"], p["ema_fast"]), "es1": ema(h1["c"], p["ema_slow"])}
    return trend_now(ctx, p), atr_series(h1["h"], h1["l"], h1["c"])[-1]
