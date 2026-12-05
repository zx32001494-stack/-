#!/usr/bin/env python3
"""GitHub Actions 单步：拉一次公共行情，更新快照后退出。禁止实盘。"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

os.environ["PAPER_ONLY"] = "1"
os.environ["GITHUB_ACTIONS"] = "true"

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from engine.runtime import Engine  # noqa: E402
from engine.store import SNAPSHOT_PATH, save_state  # noqa: E402
from engine.timeutil import fmt_bj, now_ms  # noqa: E402


def main() -> None:
    engine = Engine()
    engine.step(full=True)
    snap = dict(engine.snap)
    rt = dict(snap.get("runtime") or {})
    rt["local"] = False
    rt["paper"] = True
    rt["liveArmed"] = False
    snap["runtime"] = rt
    SNAPSHOT_PATH.parent.mkdir(parents=True, exist_ok=True)
    SNAPSHOT_PATH.write_text(json.dumps(snap, ensure_ascii=False), encoding="utf-8")
    save_state(engine.state)
    hist = ROOT / "data" / "history"
    hist.mkdir(parents=True, exist_ok=True)
    g = (snap.get("global") or {})
    line = {
        "ts": now_ms(),
        "time": fmt_bj(now_ms()),
        "equity": g.get("equity"),
        "realized": g.get("realized"),
        "floating": g.get("floating"),
        "open": g.get("openCount"),
    }
    with (hist / "equity.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(line, ensure_ascii=False) + "\n")
    print(json.dumps({"ok": True, "equity": g.get("equity"), "time": line["time"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
