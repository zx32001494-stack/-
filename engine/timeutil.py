"""北京时间 (UTC+8)。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

BJ = timezone(timedelta(hours=8))


def now_ms() -> int:
    return int(datetime.now(tz=BJ).timestamp() * 1000)


def to_bj(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, BJ)


def fmt_bj(ms: int | None, pat: str = "%Y-%m-%d %H:%M:%S") -> str:
    if not ms:
        return "—"
    return to_bj(int(ms)).strftime(pat)


def fmt_hold(ms: int) -> str:
    if ms < 0:
        ms = 0
    if ms < 3600_000:
        return f"{ms / 60_000:.0f}m"
    return f"{ms / 3_600_000:.1f}h"


def fmt_px(p: float | None) -> str:
    if p is None:
        return "—"
    a = abs(p)
    if a >= 1000:
        return f"{p:,.1f}"
    if a >= 100:
        return f"{p:,.2f}"
    if a >= 1:
        return f"{p:,.4f}"
    if a >= 0.01:
        return f"{p:.5f}"
    return f"{p:.6f}"


def fmt_u(n: float, digits: int = 1) -> str:
    sign = "+" if n > 0 else ""
    return f"{sign}{n:,.{digits}f}"


def rel_age(ms: int | None, now: int | None = None) -> str:
    if not ms:
        return "无事件"
    now = now if now is not None else now_ms()
    sec = max(0, (now - ms) / 1000)
    if sec < 90:
        return "刚刚"
    if sec < 3600:
        return f"{int(sec // 60)}m 前"
    if sec < 86400:
        return f"{int(sec // 3600)}h 前"
    return f"{int(sec // 86400)}d 前"


def next_funding_ms(ms: int) -> int:
    """OKX 资金费结算：00:00 / 08:00 / 16:00 UTC。"""
    utc = datetime.fromtimestamp(ms / 1000, timezone.utc)
    day = utc.replace(hour=0, minute=0, second=0, microsecond=0)
    slots = [day + timedelta(hours=h) for h in (0, 8, 16, 24)]
    for s in slots:
        t = int(s.timestamp() * 1000)
        if t > ms:
            return t
    return int((day + timedelta(days=1)).timestamp() * 1000)


def funding_slot(ms: int) -> int:
    """当前时刻之前最近的结算时点（含刚好踩点）。"""
    nxt = next_funding_ms(ms)
    return nxt - 8 * 3600 * 1000
