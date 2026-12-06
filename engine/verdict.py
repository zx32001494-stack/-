"""信号面板用的评估结果。没跑过决策函数就不能写成「当前无信号」。"""

from __future__ import annotations

CHANNEL_IDS = ("ch01", "ch02", "ch03", "ch04")

NOT_EVALUATED = "本轮未评估"
NO_SIGNAL = "当前无信号"


def channel_verdict(ran: bool, sig: dict | None, reason: str = "") -> dict:
    mini = None
    if sig:
        mini = {
            "side": sig.get("side"),
            "score": sig.get("score"),
            "setup": sig.get("setup"),
            "note": sig.get("note"),
            "grade": sig.get("grade"),
            "checks": list(sig.get("checks") or []),
            "model": sig.get("model"),
        }
    if not ran:
        headline = NOT_EVALUATED
    elif not mini:
        headline = NO_SIGNAL
    else:
        side = "多" if mini.get("side") == "long" else "空"
        score = float(mini.get("score") or 0)
        headline = f"{side} · {score:.1f}分 · {mini.get('setup') or ''}"
    return {"ran": bool(ran), "reason": reason or "", "headline": headline, "sig": mini}


def blank_eval(reason: str) -> dict:
    return {cid: channel_verdict(False, None, reason) for cid in CHANNEL_IDS}
