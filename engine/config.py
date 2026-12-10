"""通道与交易成本常量。实盘默认关闭。"""

from __future__ import annotations

TAKER = 0.0005
SLIPPAGE = 0.00015
COST_RATE = TAKER + SLIPPAGE  # 单边：吃单 + 滑点。止损、追踪、时间止损都用这个。
ROUND_TRIP = COST_RATE * 2
MAKER = 0.0002  # OKX USDT 永续挂单标准费率。CH-02 限价开仓的保守默认。
MAKER_LOW = 0.00005  # 敏感性对照，不是默认。实盘成交可以更低，不拿来当基准。

BASE_EQUITY = 10.0
POOL_EQUITY = 40.0
# 总账户默认最多 2 笔。每笔保证金是已实现权益的 20%，硬顶仍是权益的 80%。
# 样本内 4 仓净利更高；验证和样本外的净利与回撤都是 2 仓更好，默认取 2 仓。
POOL_MAX_POS = 2
POOL_MARGIN_FRAC = 0.20
POOL_MARGIN_CAP = 0.80
# 纸面变体 B：单笔风险是已实现权益的 3%。旧通道仍是 2%。
POOL_RISK = 0.03
# 同时最多 1 笔多、1 笔空。总仓位仍受 POOL_MAX_POS 限制。
POOL_SIDE_CAP = 1
# pyramid=(加仓次数, 触发用的原始入场 R, 相对首笔的数量)。(1, 1.0, 1) 表示加一次、1R、同等数量。
POOL_PYRAMID = {"adds": 1, "r": 1.0, "size": 1.0}
# eqFilter=('lastn', 笔数, 风险倍数)。近 3 笔平仓合计亏损时，下一笔用一半风险。
POOL_EQ_FILTER = {"mode": "lastn", "n": 3, "scale": 0.5}
POOL_VARIANT = "B"
# 总账户来源开关。1 小时双轨默认关。自身走步在可得历史上扣费后为负的来源也关。
# 流动性的 10U 走步样本内净利为负，且这三年窗口没有 1 分钟 K 线，不能并进同一张表。
# 神盾的公共持仓量历史只有大约 4 天，不能做这段走步。
POOL_SOURCES = {"ch01": False, "ch02": True, "ch03": False, "ch04": False}
CHANNEL_IDS = ("ch00", "ch01", "ch02", "ch03", "ch04")
LEGACY_IDS = ("ch01", "ch02", "ch03", "ch04")
SOURCE_NAMES = {
    "ch01": "流动性",
    "ch02": "4H回踩",
    "ch03": "1H双轨",
    "ch04": "神盾20",
}
# 总账户沿用来源策略自己的杠杆上限，再按总账户的风险比例往下收。
SOURCE_LEVERAGE = {"ch01": 5, "ch02": 5, "ch03": 5, "ch04": 3}


def ch00_defaults() -> dict:
    """总账户纸面变体 B。每次返回新字典，避免调用方改到常量。"""
    return {
        "marginPct": POOL_MARGIN_FRAC,
        "marginCap": POOL_MARGIN_CAP,
        "leverage": 5,
        "riskPct": POOL_RISK,
        "maxPos": POOL_MAX_POS,
        "equity": POOL_EQUITY,
        "verified": False,
        "autopilot": True,
        "lossCoolMin": 60,
        "lossCoolCount": 2,
        "sources": dict(POOL_SOURCES),
        "showLegacy": False,
        "sideCap": POOL_SIDE_CAP,
        "pyramid": dict(POOL_PYRAMID),
        "eqFilter": dict(POOL_EQ_FILTER),
        "variant": POOL_VARIANT,
    }


def side_cap_of(cfg: dict | None) -> int | None:
    """同向持仓上限。缺省或小于 1 表示不额外限制。"""
    if not isinstance(cfg, dict) or "sideCap" not in cfg or cfg.get("sideCap") in (None, ""):
        return None
    try:
        cap = int(cfg.get("sideCap"))
    except (TypeError, ValueError):
        return None
    if cap <= 0:
        return None
    return cap


def pyramid_spec(cfg: dict | None) -> dict | None:
    """返回 {adds, r, size}。没有配置或次数为 0 时不加仓。"""
    raw = (cfg or {}).get("pyramid") if isinstance(cfg, dict) else None
    if not isinstance(raw, dict):
        return None
    try:
        adds = int(raw.get("adds") or 0)
        trigger = float(raw.get("r") or 0)
        size = float(raw.get("size") or 0)
    except (TypeError, ValueError):
        return None
    if adds <= 0 or trigger <= 0 or size <= 0:
        return None
    return {"adds": adds, "r": trigger, "size": size}


def eq_filter_spec(cfg: dict | None) -> dict | None:
    """返回 {mode, n, scale}。目前只认 lastn：近 n 笔合计亏损时把风险乘上 scale。"""
    raw = (cfg or {}).get("eqFilter") if isinstance(cfg, dict) else None
    if not isinstance(raw, dict) or str(raw.get("mode") or "") != "lastn":
        return None
    try:
        n = int(raw.get("n") or 0)
        scale = float(raw.get("scale"))
    except (TypeError, ValueError):
        return None
    if n <= 0 or scale < 0:
        return None
    return {"mode": "lastn", "n": n, "scale": scale}


CHANNELS = {
    "ch00": {
        "code": "CH-00",
        "name": "综合策略",
        "badge": "总账户",
        "engine": "POOLED PAPER",
        "radar": "四策略信号",
        "arch": "40U 总账户 · 默认只接 4H回踩 · 1H双轨、流动性和神盾默认关 · 最多 2 仓，同向最多 1 仓 · 同合约只留 1 个方向 · 单笔风险 ≤ 已实现权益的 3% · 近 3 笔合计亏损则下一笔风险减半 · 4H 收盘达到原始入场 1R 且日线仍同向时加仓一次并把止损提到均价 · 杠杆上限 5 倍 · 每笔保证金 20% · 总保证金 ≤ 权益的 80% · 来源和总账户各连亏 2 笔冷静 60 分钟 · 只按已实现盈亏复利 · 仅纸面",
        "leverage": 5,
        "margin_pct": POOL_MARGIN_FRAC,
        "riskPct": POOL_RISK,
        "equity": POOL_EQUITY,
        "max_pos": POOL_MAX_POS,
        "verified": False,
    },
    "ch01": {
        "code": "CH-01",
        "name": "策略-流动性",
        "badge": "流动性引擎",
        "engine": "LIQUIDITY ENGINE",
        "radar": "流动性标的池",
        "arch": "1H/4H 顺势 · 1m 扫单收回 · TP1 后保本 + 1H ATR 追踪 · 学习门控 · 仅纸面",
        "leverage": 5,
        "margin_pct": 0.50,
        "riskPct": 0.02,
        "equity": 10.0,
        "max_pos": 1,
        "verified": True,
    },
    "ch02": {
        "code": "CH-02",
        "name": "策略-Ta模型",
        "badge": "15m-PA",
        "engine": "TA A/B + RADAR ENGINE",
        "radar": "动态雷达",
        "arch": "日线 20/50/100 同向才做 4H 回踩，横盘不开 · ADX≥18 且快线斜率同向 · 止损优先用 3×4H ATR（须在回踩极值外侧且在 1%–3.8%），放不进则改用回踩极值，极值不合格或扣费后空间不够就跳过 · 盈利后 3×4H ATR 追踪，日线不再同向按收盘平 · 90 天兜底 · 吃单 0.05%+滑点 0.015% · 连亏 2 笔冷静 60 分钟",
        "leverage": 5,
        "margin_pct": 0.50,
        "riskPct": 0.02,
        "equity": 10.0,
        "max_pos": 1,
        "verified": False,
    },
    "ch03": {
        "code": "CH-03",
        "name": "策略-OKX 1H双轨",
        "badge": "1H双轨",
        "engine": "1H DUAL-TRACK ENGINE",
        "radar": "1H 双轨雷达",
        "arch": "OKX USDT 永续 · 1H A 轨 Donchian(48) 突破 / B 轨宏观回撤 · 效率比过滤 · 3.5ATR 追踪 · 8+8 槽位",
        "leverage": 5,
        "margin_pct": 0.50,
        "riskPct": 0.02,
        "equity": 10.0,
        "max_pos": 1,
        "verified": False,
    },
    "ch04": {
        "code": "CH-04",
        "name": "策略-神盾20",
        "badge": "神盾20",
        "engine": "AEGIS-20 QUANT",
        "radar": "OI 雷达",
        "arch": "高持仓量资金流 · OI × 资金费 × 动量 × 统计检验 · 置信度≥56 才开仓 · 3x · 同时 1 单 · 保证金为已实现权益的 50%",
        "leverage": 3,
        "margin_pct": 0.50,
        "riskPct": 0.02,
        "equity": 10.0,
        "max_pos": 1,
        "verified": False,
    },
}

CORE_INST = (
    "BTC-USDT-SWAP",
    "ETH-USDT-SWAP",
    "BNB-USDT-SWAP",
    "SOL-USDT-SWAP",
)
TICKER_INST = ("XAU-USDT-SWAP",) + CORE_INST

ID_PREFIX = {"ch00": "PX", "ch01": "LQ", "ch02": "TA", "ch03": "DT", "ch04": "A20"}

# 神盾20 风控（价格变动，不是 ROE）
CH04_MAX_SL = 0.038
CH04_BE_MOVE = 0.015          # ROE +4.5% @ 3x
CH04_BE_LOCK = 0.0012         # 入场价 ±0.12%
CH04_TP1_MOVE = 0.025         # ROE +7.5%
CH04_TP1_LOCK = 0.006         # +0.6%
CH04_TP1_FRAC = 0.35
CH04_TP2_MOVE = 0.050         # ROE +15%
CH04_TP2_FRAC = 0.35
CH04_TRAIL_ROE = 0.06
CH04_MIN_SCORE = 56.0

CH02_TIME_STOP_MS = 18 * 3600 * 1000
# 1 小时突破。数值先放一组，样本内网格结束后改成选中的那组。
CH02_HTF_DON = 24
CH02_HTF_ATR = 3.0
CH02_HTF_TRAIL = 3.0
CH02_HTF_FUND = 0.0
CH02_HTF_EXT = 2.0
CH02_HTF_HOLD_MS = 168 * 3600 * 1000
# 慢趋势。只在 2023-11-20 到 2025-05-29 这段样本内比较过，然后写死。
# 比较过 4 小时回踩和日线开仓、20/50/100 与 10/30/60、ADX 18 与 25、止损 2 倍与 3 倍 ATR。
# 日线止损大多宽过 3.8%，开不出仓。下面这组是样本内净利最高、并且至少 30 笔的一组。
CH02_SLOW_KIND = "4h"
CH02_SLOW_FAST = 20
CH02_SLOW_MID = 50
CH02_SLOW_SLOW = 100
CH02_SLOW_ADX = 18.0
CH02_SLOW_ATR = 3.0
CH02_SLOW_TRAIL = 3.0
CH02_SLOW_HOLD_MS = 90 * 24 * 3600 * 1000
# 样本内网格（回踩 0.382/0.5，挂单 4/8 根，追踪 1.5/2/2.5 倍 1H ATR，6/18 小时，趋势翻转开/关）
# 里，净利最高的是回踩一半、4 根内成交、1.5 倍 1H ATR 追踪、18 小时兜底。趋势翻转在这段样本里没有改变任何一笔。
CH02_PULL = 0.5
CH02_LIMIT_BARS = 4
CH02_TRAIL_ATR = 1.5
CH02_ARM_R = 1.0
CH02_TREND_EXIT = True
CH01_TIME_STOP_MS = 6 * 3600 * 1000
CH03_TIME_STOP_MS = 18 * 3600 * 1000
CH03_SLOTS = 6
CH03_TRAIL_ATR = 2.6
CH03_T1_R = 0.15
