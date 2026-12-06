#!/usr/bin/env python3
"""策略-流动性 v3 走步：参数只在样本内挑，验证和样本外各跑一次。"""
from __future__ import annotations
import itertools, json, math, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from engine import liq3  # noqa: E402
from engine.timeutil import fmt_bj  # noqa: E402

SYMS = ["BTC", "ETH", "SOL", "XRP", "DOGE", "BNB", "SUI", "HYPE", "ZEC", "PEPE", "NEAR", "ADA"]


def line(r):
    pf = "—" if r["pf"] is None else f"{r['pf']:.2f}"
    return (f"net {r['net']:+8.0f} n {r['trades']:4d} WR {r['winRate']*100:5.1f}% PF {pf:>5} "
            f"DD {r['maxDd']*100:4.1f}% tp1 {r['tp1Rate']*100:4.0f}% L/S {r['longs']}/{r['shorts']} share {r['maxWinShare']*100:.0f}%")


def passes(r):
    return bool(r["net"] > 0 and r["trades"] >= 30 and r["maxDd"] <= 0.08 and r["pf"] is not None
                and r["pf"] >= 1.3 and r["maxWinShare"] <= 0.35)


def score(r):
    pf = r["pf"] if r["pf"] is not None else 0
    pf = min(pf, 4)
    s = (pf - 1) * math.sqrt(max(r["trades"], 1)) - r["maxDd"] * 10
    # 样本内笔数太少的组合到验证/样本外会凑不够 30 笔
    if r["trades"] < 90:
        s -= 3
    if r["maxDd"] > 0.08:
        s -= 2
    return s


def pick_coins(mkt, p, b):
    """只用样本内：逐个标的跑一遍，留下样本内净利 > 0 的。"""
    keep = []
    for inst in mkt.d:
        sym = inst.split("-")[0]
        r = liq3.run(mkt, p, *b["IS"], symbols=[sym])
        if r["net"] > 0:
            keep.append(sym)
    return keep


def run_combo(mkt, p, b, seg, coins=None):
    q = {k: v for k, v in p.items() if not k.startswith("_")}
    warm = b["IS"][0] if seg != "IS" else None
    return liq3.run(mkt, q, *b[seg], warm=warm, symbols=coins)


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "is"
    grid_name = sys.argv[2] if len(sys.argv) > 2 else "g1"
    mkt = liq3.Market([f"{s}-USDT-SWAP" for s in SYMS])
    b = mkt.bounds()
    print("标的", len(mkt.d), {k: (fmt_bj(x), fmt_bj(y)) for k, (x, y) in b.items()}, flush=True)
    grids = json.loads((ROOT / "scripts" / "liq3_grids.json").read_text())
    grid = grids[grid_name]
    keys = list(grid)
    combos = [dict(zip(keys, vals)) for vals in itertools.product(*[grid[k] for k in keys])]
    out = ROOT / "data" / f"liq3_{grid_name}.json"
    if mode == "is":
        res = []
        for k, p in enumerate(combos):
            t = time.time()
            coins = None
            if p.get("_coins") == "is_pos":
                coins = pick_coins(mkt, {k: v for k, v in p.items() if not k.startswith("_")}, b)
            r = run_combo(mkt, p, b, "IS", coins)
            res.append({"params": p, "coins": coins, "is": {kk: r[kk] for kk in r if kk not in ("learnedWeights",)}, "score": score(r)})
            print(f"{k:3d} {json.dumps(p)} {line(r)} sc {score(r):.2f} ({time.time()-t:.0f}s)", flush=True)
        res.sort(key=lambda x: -x["score"])
        out.write_text(json.dumps(res, ensure_ascii=False, indent=1))
        print("best", res[0]["params"], flush=True)
    elif mode == "confirm":
        res = json.loads(out.read_text())
        p = res[0]["params"]
        coins = res[0].get("coins")
        print("参数", p, "标的", coins or "全部", flush=True)
        rep = {"params": p, "coins": coins, "bounds": {k: [fmt_bj(x), fmt_bj(y)] for k, (x, y) in b.items()}, "segments": {}}
        for seg in ("IS", "Val", "OOS"):
            r = run_combo(mkt, p, b, seg, coins)
            rep["segments"][seg] = r
            print(seg, "PASS" if passes(r) else "FAIL", line(r), r["reasons"], flush=True)
        (ROOT / "data" / f"liq3_{grid_name}_confirm.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
