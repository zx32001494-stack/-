#!/usr/bin/env python3
"""样本内选参，再各跑一次验证和样本外。不要把样本外拿来改参数。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from engine.timeutil import fmt_bj  # noqa: E402
from engine.walkforward import (  # noqa: E402
    is_score,
    load_market,
    passes,
    prepare,
    run_window,
    segment_report,
    split_bounds,
)

GRIDS = {
    "ch01": [
        {"er_min": er, "rvol_min": rv, "tp1_r": tp, "tp2_r": round(tp * 2, 2)}
        for er in (0.32, 0.38)
        for rv in (1.1, 1.3)
        for tp in (0.75, 0.90)
    ],
    "ch02": [
        {"style": style, "er_min": er, "rvol_min": 1.1, "tp1_r": tp, "tp2_r": round(tp * 2, 2)}
        for style in ("break", "pull")
        for er in (0.32, 0.40)
        for tp in (0.8, 1.05)
    ],
    "ch03": [
        {"er_min": er, "donchian": 36, "tp1_r": tp, "tp2_r": round(tp * 2, 2)}
        for er in (0.30, 0.36)
        for tp in (0.75, 0.90)
    ],
    "ch04": [
        {"min_score": s, "require_trend": trend}
        for s in (56, 68)
        for trend in (True, False)
    ],
}


def _line(row: dict) -> str:
    pf = "—" if row["pf"] is None else f"{row['pf']:.2f}"
    return (
        f"net {row['net']:+.0f}  n {row['trades']}  WR {row['winRate']*100:.1f}%  "
        f"PF {pf}  DD {row['maxDd']*100:.1f}%  share {row['maxWinShare']*100:.0f}%"
    )


def main() -> None:
    phase = sys.argv[1] if len(sys.argv) > 1 else "is"
    data = load_market()
    print(f"可用标的 {len(data)}", flush=True)
    feats, t0, t1 = prepare(data)
    bounds = split_bounds(t0, t1)
    for name, (a, b) in bounds.items():
        print(name, fmt_bj(a), "→", fmt_bj(b), flush=True)
    print("特征", {k: len(v) for k, v in list(feats.items())[:3]}, "…", flush=True)
    if phase == "is":
        chosen = {}
        for cid, grid in GRIDS.items():
            best = None
            print(f"\n== {cid} 样本内 {len(grid)} 组 ==", flush=True)
            for i, params in enumerate(grid):
                state = run_window(feats, data, *bounds["IS"], {cid: params}, only={cid})
                row = segment_report(state)[cid]
                score = is_score(row)
                print(f"  {i} {params}  {_line(row)}  score {score:.2f}", flush=True)
                if best is None or score > best[0]:
                    best = (score, params, row)
            chosen[cid] = {"params": best[1], "is": best[2], "score": best[0]}
            print("  选中", best[1], _line(best[2]), flush=True)
        path = ROOT / "data" / "wf_is.json"
        path.write_text(json.dumps(chosen, ensure_ascii=False, indent=2), encoding="utf-8")
        print("写入", path, flush=True)
    elif phase == "confirm":
        chosen = json.loads((ROOT / "data" / "wf_is.json").read_text(encoding="utf-8"))
        params = {cid: chosen[cid]["params"] for cid in chosen}
        report = {"bounds": {k: [fmt_bj(a), fmt_bj(b)] for k, (a, b) in bounds.items()}, "symbols": sorted(data), "params": params, "segments": {}}
        for name in ("IS", "Val", "OOS"):
            print(f"\n== {name} ==", flush=True)
            state = run_window(feats, data, *bounds[name], params)
            seg = segment_report(state)
            report["segments"][name] = seg
            for cid, row in seg.items():
                flag = "PASS" if passes(row) else "FAIL"
                print(f"  {cid} {flag}  {_line(row)}", flush=True)
        out = ROOT / "data" / "wf_report.json"
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print("写入", out, flush=True)
        write_docs(report)


def write_docs(report: dict) -> None:
    lines = [
        "# 走步回测",
        "",
        "数据是 OKX 公共 15 分钟、1 小时、4 小时 K 线，加上资金费。持仓量大约覆盖最近 60 天，神盾在更早的样本内只能在有持仓量的日子开仓。",
        "",
        f"标的 {len(report['symbols'])} 个： " + "、".join(s.split('-')[0] for s in report["symbols"]) + "。",
        "",
        "切分按时间，不打乱：前 50% 样本内，接着 25% 验证，最后 25% 样本外。参数只在样本内的网格里用得分挑选。验证和样本外各跑一次，没有再改参数。",
        "",
        "过线标准：验证和样本外的净利都大于 0，盈亏比 ≥ 1.3，最大回撤 ≤ 8%，样本外至少 30 笔，单笔盈利不超过总盈利的 35%。",
        "",
        "成本是吃单 0.05% 加单边滑点 0.015%，资金费按 OKX 结算。止损和止盈打在同一根 K 线里算止损。信号用收盘价成交，下一根才开始管止损。",
        "",
        "## 样本内选中的参数",
        "",
    ]
    for cid, p in report["params"].items():
        lines.append(f"- {cid} `{json.dumps(p, ensure_ascii=False)}`")
    lines += ["", "## 结果", ""]
    header = "| 通道 | 段 | 净利 | 笔数 | 胜率 | PF | 回撤 | 最大单笔/总盈利 | 过线 |"
    lines += [header, "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |"]
    status = {}
    for cid in report["params"]:
        ok = True
        for name in ("Val", "OOS"):
            row = report["segments"][name][cid]
            ok = ok and passes(row)
        # 样本内只是记录，不参与过线
        for name in ("IS", "Val", "OOS"):
            row = report["segments"][name][cid]
            pf = "—" if row["pf"] is None else f"{row['pf']:.2f}"
            flag = "—" if name == "IS" else ("是" if passes(row) else "否")
            lines.append(
                f"| {row['name']} | {name} | {row['net']:+.0f} | {row['trades']} | {row['winRate']*100:.1f}% | {pf} | {row['maxDd']*100:.1f}% | {row['maxWinShare']*100:.0f}% | {flag} |"
            )
        status[cid] = {
            "verified": ok,
            "name": report["segments"]["OOS"][cid]["name"],
        }
    lines += [
        "",
        "过线要验证和样本外同时满足。只过一段不算。",
        "",
        "## 启用",
        "",
    ]
    for cid, row in status.items():
        lines.append(f"- {row['name']}：{'通过，自动开仓打开' if row['verified'] else '未验证，自动开仓关闭'}")
    lines.append("")
    path = ROOT / "docs" / "backtest.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")
    (ROOT / "data" / "channel_status.json").write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8")
    print("写入", path, flush=True)


if __name__ == "__main__":
    main()
