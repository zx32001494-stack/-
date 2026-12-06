"""信号面板文案。没评估过的合约不能写成「当前无信号」。"""

from __future__ import annotations

CHANNEL_IDS = ("ch01", "ch02", "ch03", "ch04")
NOT_EVALUATED = "本轮未评估"


def panel_line(evaluated: bool, sig: dict | None, reason: str = "") -> str:
    if not evaluated:
        return NOT_EVALUATED
    if not sig:
        text = "当前无信号"
        if reason:
            text = f"{text} · {reason}"
        return text
    side = "多" if sig.get("side") == "long" else "空"
    setup = sig.get("setup") or ""
    score = sig.get("score")
    if score is None:
        return f"{side} · {setup}".strip()
    return f"{side} · {float(score):.1f}分 · {setup}"


def unevaluated_panel() -> dict[str, str]:
    return {cid: NOT_EVALUATED for cid in CHANNEL_IDS}
