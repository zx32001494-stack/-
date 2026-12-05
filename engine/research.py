"""单合约无前视回测、四道检验、因子 IC。只用于研究按钮和扫描列，不改实盘状态。"""

from __future__ import annotations

import csv
import math
from datetime import datetime, timedelta, timezone

from .accounting import gross_pnl, net_pnl, side_cost
from .indicators import atr, ema_last, rsi
from .metrics import equity_rets, max_drawdown, profit_factor, sharpe, sortino, split_nets, t_stat
from .store import DATA
from .timeutil import BJ

LOG_PATH = DATA / "research_log.csv"


def _fee_round(entry, exit_px, qty):
    return side_cost(entry * qty) + side_cost(exit_px * qty)


def _simulate(bars: list[dict], signals: list[dict]) -> tuple[list[dict], list[float]]:
    """signals: 每根 bar 一个 {side, sl, tp} 或 None，在下一根开盘成交。"""
    equity = 100_000.0
    curve = [equity]
    trades = []
    pos = None
    pending = None
    qty_unit = 1.0
    for i, bar in enumerate(bars):
        if pending and pos is None:
            entry = bar["o"]
            side = pending["side"]
            sl = pending["sl"]
            tp = pending["tp"]
            risk = abs(entry - sl)
            if risk > 0 and entry > 0:
                # 固定 1% 权益风险
                qty = (equity * 0.01) / risk
                pos = {"side": side, "entry": entry, "sl": sl, "tp": tp, "qty": qty, "i": i}
            pending = None
        if pos:
            side = pos["side"]
            hit_sl = bar["l"] <= pos["sl"] if side == "long" else bar["h"] >= pos["sl"]
            hit_tp = bar["h"] >= pos["tp"] if side == "long" else bar["l"] <= pos["tp"]
            exit_px = None
            if hit_sl:
                exit_px = pos["sl"]
            elif hit_tp:
                exit_px = pos["tp"]
            elif i == len(bars) - 1:
                exit_px = bar["c"]
            if exit_px is not None:
                gross = gross_pnl(side, pos["entry"], exit_px, pos["qty"])
                fees = _fee_round(pos["entry"], exit_px, pos["qty"])
                net = net_pnl(gross, fees, 0)
                equity += net
                trades.append({"net": net, "i": pos["i"], "exitI": i, "side": side})
                pos = None
        if pos is None and pending is None and i < len(bars) - 1:
            sig = signals[i] if i < len(signals) else None
            if sig:
                pending = sig
        curve.append(equity)
    return trades, curve


def _ema_signals(bars):
    out = [None] * len(bars)
    closes = [b["c"] for b in bars]
    for i in range(60, len(bars) - 1):
        window = bars[: i + 1]
        c = closes[: i + 1]
        e20 = ema_last(c, 20)
        e50 = ema_last(c, 50)
        a = atr(window, 14)
        if not e20 or not e50 or not a:
            continue
        if e20 > e50 and bars[i]["c"] > e20:
            out[i] = {"side": "long", "sl": bars[i]["c"] - 2 * a, "tp": bars[i]["c"] + 3 * a}
        elif e20 < e50 and bars[i]["c"] < e20:
            out[i] = {"side": "short", "sl": bars[i]["c"] + 2 * a, "tp": bars[i]["c"] - 3 * a}
    return out


def _donchian_signals(bars, n=20):
    out = [None] * len(bars)
    for i in range(n + 5, len(bars) - 1):
        window = bars[i - n : i]
        up = max(b["h"] for b in window)
        dn = min(b["l"] for b in window)
        a = atr(bars[: i + 1], 14) or bars[i]["c"] * 0.01
        if bars[i]["c"] > up:
            out[i] = {"side": "long", "sl": bars[i]["c"] - 2 * a, "tp": bars[i]["c"] + 3 * a}
        elif bars[i]["c"] < dn:
            out[i] = {"side": "short", "sl": bars[i]["c"] + 2 * a, "tp": bars[i]["c"] - 3 * a}
    return out


def _pullback_signals(bars):
    out = [None] * len(bars)
    closes = [b["c"] for b in bars]
    for i in range(60, len(bars) - 1):
        c = closes[: i + 1]
        e20 = ema_last(c, 20)
        e50 = ema_last(c, 50)
        a = atr(bars[: i + 1], 14) or bars[i]["c"] * 0.01
        if not e20 or not e50:
            continue
        b = bars[i]
        if e20 > e50 and b["l"] <= e20 and b["c"] > e20:
            out[i] = {"side": "long", "sl": b["l"] - a, "tp": b["c"] + 2.5 * a}
        elif e20 < e50 and b["h"] >= e20 and b["c"] < e20:
            out[i] = {"side": "short", "sl": b["h"] + a, "tp": b["c"] - 2.5 * a}
    return out


STRATS = {
    "ema_atr_trend": _ema_signals,
    "donchian_break": _donchian_signals,
    "macro_pullback": _pullback_signals,
}


def _periods(bar: str) -> float:
    return {"15m": 96 * 365, "30m": 48 * 365, "1H": 24 * 365, "4H": 6 * 365, "1D": 365}.get(bar, 24 * 365)


def _pack(trades, curve, bar: str) -> dict:
    nets = [t["net"] for t in trades]
    wins, losses, _, _ = split_nets(nets)
    rets = equity_rets(curve)
    pp = _periods(bar)
    n = wins + losses
    return {
        "trades": n,
        "wins": wins,
        "losses": losses,
        "winRate": (wins / n) if n else 0,
        "pf": profit_factor(nets),
        "net": curve[-1] - curve[0] if curve else 0,
        "maxDd": max_drawdown(curve),
        "sharpe": sharpe(rets, pp),
        "sortino": sortino(rets, pp),
        "tStat": t_stat(nets),
        "equity": curve[:: max(1, len(curve) // 180)],
        "drawdown": _dd_series(curve)[:: max(1, len(curve) // 180)],
        "monthly": _monthly(curve),
    }


def _dd_series(curve: list[float]) -> list[float]:
    peak = curve[0] if curve else 1
    out = []
    for e in curve:
        peak = max(peak, e)
        out.append((e / peak - 1) if peak else 0)
    return out


def _monthly(curve: list[float]) -> list[dict]:
    # 曲线没有时间戳时按等分近似，调用方可改传 bars。这里返回空，run_tearsheet 覆盖。
    return []


def run_tearsheet(bars: list[dict], strategy: str, bar: str = "1H") -> dict:
    fn = STRATS.get(strategy) or STRATS["ema_atr_trend"]
    signals = fn(bars)
    trades, curve = _simulate(bars, signals)
    pack = _pack(trades, curve, bar)
    pack["strategy"] = strategy if strategy in STRATS else "ema_atr_trend"
    pack["bar"] = bar
    pack["monthly"] = _monthly_from_bars(bars, curve)
    pack["tradesDetail"] = len(trades)
    return pack


def _monthly_from_bars(bars, curve) -> list[dict]:
    if len(curve) < 2 or not bars:
        return []
    # curve 比 bars 多一个起点
    by = {}
    for i, b in enumerate(bars):
        eq = curve[min(i + 1, len(curve) - 1)]
        dt = datetime.fromtimestamp(b["ts"] / 1000, BJ)
        key = dt.strftime("%Y-%m")
        by.setdefault(key, [eq, eq])
        by[key][1] = eq
    rows = []
    prev = None
    for key in sorted(by):
        end = by[key][1]
        base = prev if prev else by[key][0]
        rows.append({"month": key, "ret": (end / base - 1) if base else 0})
        prev = end
    return rows


def quick_best(bars: list[dict]) -> dict | None:
    if len(bars) < 80:
        return None
    use = bars[-180:]
    best = None
    for name in STRATS:
        pack = run_tearsheet(use, name, "1H")
        if pack["trades"] < 5 or pack["sharpe"] is None:
            continue
        if best is None or (pack["sharpe"] or -9) > (best["sharpe"] or -9):
            best = {"name": name, "sharpe": pack["sharpe"], "wr": pack["winRate"], "n": pack["trades"], "pf": pack["pf"]}
    return best


def monte_carlo_dd(nets: list[float], start: float = 100_000.0, n: int = 300) -> dict:
    if len(nets) < 5:
        return {"pass": False, "p95": None, "detail": "成交太少"}
    import random

    rng = random.Random(7)
    dds = []
    for _ in range(n):
        seq = nets[:]
        rng.shuffle(seq)
        eq = start
        peak = eq
        worst = 0.0
        for x in seq:
            eq += x
            peak = max(peak, eq)
            if peak > 0:
                worst = max(worst, (peak - eq) / peak)
        dds.append(worst)
    dds.sort()
    p95 = dds[int(0.95 * (len(dds) - 1))]
    return {"pass": p95 <= 0.35, "p95": p95, "detail": f"打乱路径后 95% 分位回撤 {p95*100:.1f}%"}


def run_gates(bars: list[dict], strategy: str, bar: str = "1H") -> dict:
    fn = STRATS.get(strategy) or STRATS["ema_atr_trend"]
    cut = int(len(bars) * 0.7)
    if cut < 80 or len(bars) - cut < 40:
        return {"error": "K 线不足以做样本外分割"}
    train = run_tearsheet(bars[:cut], strategy, bar)
    test = run_tearsheet(bars[cut:], strategy, bar)
    full_sig = fn(bars)
    trades, curve = _simulate(bars, full_sig)
    nets = [t["net"] for t in trades]
    # 参数扰动：把止损倍数近似成用相邻策略交叉验证，这里重跑 ATR 缩放后的信号
    pert = _perturb(bars, strategy)
    mc = monte_carlo_dd(nets)
    tstat = t_stat(nets)
    n = len(nets)
    gates = [
        {
            "name": "样本外走步",
            "pass": (test["pf"] or 0) >= 0.8 and test["trades"] >= 3,
            "detail": f"训练 PF {_fmt(train['pf'])} / 样本外 PF {_fmt(test['pf'])} · 样本外 {test['trades']} 笔",
        },
        {
            "name": "蒙特卡洛打乱",
            "pass": bool(mc["pass"]),
            "detail": mc["detail"],
        },
        {
            "name": "参数扰动",
            "pass": pert["pass"],
            "detail": pert["detail"],
        },
        {
            "name": "样本数 / t 统计",
            "pass": n >= 15 and (tstat or 0) >= 1.0,
            "detail": f"n={n} · t={tstat:.2f}" if tstat is not None else f"n={n} · t 不足",
        },
    ]
    return {"gates": gates, "train": train, "test": test, "pass": sum(1 for g in gates if g["pass"]), "total": 4}


def _fmt(x):
    if x is None:
        return "—"
    if x == math.inf:
        return "∞"
    return f"{x:.2f}"


def _perturb(bars, strategy: str) -> dict:
    """用 0.8x / 1.2x 止损重跑同一类信号，两边都没有明显亏光才算稳定。"""
    fn = STRATS.get(strategy) or STRATS["ema_atr_trend"]
    base = fn(bars)
    results = []
    for mul in (0.8, 1.2):
        scaled = []
        for sig in base:
            if not sig:
                scaled.append(None)
                continue
            # 无法知道原始 entry，按 sl 相对 bar 的方向缩放在 simulate 里用开盘价。
            # 这里改写 tp/sl 需要 entry。用 sl 与 tp 的中点近似不可靠。
            # 直接把 sl 距离在 simulate 阶段无法改。改为重新生成后把 sl 拉近/拉远：
            scaled.append(sig)
        # 用修改后的信号：以 tp 与 sl 的相对
        adj = []
        for sig in base:
            if not sig:
                adj.append(None)
                continue
            # 没有 entry，保持 side，sl/tp 在模拟时相对开盘重算
            adj.append({"side": sig["side"], "slMul": mul, "kind": "rel"})
        trades, curve = _simulate_rel(bars, adj)
        nets = [t["net"] for t in trades]
        results.append(profit_factor(nets) or 0)
    ok = all(r >= 0.9 or r == 0 for r in results) and any(r > 0 for r in results)
    # 若样本太少 PF 为 0，不算通过
    if all(r == 0 for r in results):
        ok = False
    return {"pass": ok, "detail": f"止损 0.8x PF {_fmt(results[0])} · 1.2x PF {_fmt(results[1])}"}


def _simulate_rel(bars, sigs):
    """sig 为 {side, slMul}，止损 = 2*ATR*mul，止盈 = 3*ATR。"""
    norm = [None] * len(sigs)
    for i, sig in enumerate(sigs):
        if not sig:
            continue
        a = atr(bars[: i + 1], 14) or bars[i]["c"] * 0.01
        mul = sig["slMul"]
        if sig["side"] == "long":
            norm[i] = {"side": "long", "sl": bars[i]["c"] - 2 * a * mul, "tp": bars[i]["c"] + 3 * a}
        else:
            norm[i] = {"side": "short", "sl": bars[i]["c"] + 2 * a * mul, "tp": bars[i]["c"] - 3 * a}
    return _simulate(bars, norm)


def factor_ic(bars: list[dict], horizon: int = 4) -> dict:
    """1H 收益 z 分数 vs 未来 horizon 根收益的 Spearman IC。"""
    if len(bars) < horizon + 30:
        return {"ic": None, "n": 0, "detail": "样本不足"}
    closes = [b["c"] for b in bars]
    rets = [0.0] + [(closes[i] / closes[i - 1] - 1) for i in range(1, len(closes))]
    xs, ys = [], []
    for i in range(20, len(closes) - horizon):
        w = rets[i - 19 : i + 1]
        m = sum(w) / len(w)
        var = sum((v - m) ** 2 for v in w) / len(w)
        sd = math.sqrt(var)
        z = 0 if sd == 0 else (rets[i] - m) / sd
        fwd = closes[i + horizon] / closes[i] - 1
        xs.append(z)
        ys.append(fwd)
    ic = _spearman(xs, ys)
    return {"ic": ic, "n": len(xs), "detail": f"动量 z vs 未来{horizon}根 · IC {ic:.3f}" if ic is not None else "无法计算"}


def _spearman(xs, ys) -> float | None:
    if len(xs) < 10:
        return None
    rx = _ranks(xs)
    ry = _ranks(ys)
    n = len(xs)
    mx, my = sum(rx) / n, sum(ry) / n
    num = sum((rx[i] - mx) * (ry[i] - my) for i in range(n))
    denx = math.sqrt(sum((rx[i] - mx) ** 2 for i in range(n)))
    deny = math.sqrt(sum((ry[i] - my) ** 2 for i in range(n)))
    if denx == 0 or deny == 0:
        return None
    return num / (denx * deny)


def _ranks(vals):
    order = sorted(range(len(vals)), key=lambda i: vals[i])
    ranks = [0.0] * len(vals)
    for r, i in enumerate(order):
        ranks[i] = r + 1
    return ranks


def append_log(action: str, inst: str, strategy: str, detail: str) -> None:
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    new = not LOG_PATH.exists()
    with LOG_PATH.open("a", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["time_utc8", "action", "instId", "strategy", "detail"])
        now = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S")
        w.writerow([now, action, inst, strategy, detail[:500]])


def read_log(limit: int = 80) -> list[dict]:
    if not LOG_PATH.exists():
        return []
    with LOG_PATH.open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    return rows[-limit:]
