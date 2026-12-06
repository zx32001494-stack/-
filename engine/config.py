"""通道与交易成本常量。实盘默认关闭。"""

from __future__ import annotations

TAKER = 0.0005
SLIPPAGE = 0.00015
COST_RATE = TAKER + SLIPPAGE  # 单边：吃单 + 滑点
ROUND_TRIP = COST_RATE * 2

BASE_EQUITY = 10.0
CHANNEL_IDS = ("ch01", "ch02", "ch03", "ch04")

CHANNELS = {
    "ch01": {
        "code": "CH-01",
        "name": "策略-流动性",
        "badge": "流动性引擎",
        "engine": "LIQUIDITY ENGINE",
        "radar": "流动性标的池",
        "arch": "1H/4H 顺势 · 1m 扫单收回 · TP1 后保本 + 1H ATR 追踪 · 学习门控 · 仅纸面",
        "leverage": 5,
        "margin_pct": 0.50,
        "riskPct": 0.018,
        "maxMinNotional": 2.0,
        "equity": 10.0,
        "max_pos": 2,
        "verified": True,
    },
    "ch02": {
        "code": "CH-02",
        "name": "策略-Ta模型",
        "badge": "15m-PA",
        "engine": "TA A/B + RADAR ENGINE",
        "radar": "动态雷达",
        "arch": "15m 价格行为确认 · A/B 双模型 · 全市场两阶段动态雷达 · TP1 后保本并阶梯锁盈 · 12 小时时间止损",
        "leverage": 5,
        "margin_pct": 0.50,
        "riskPct": 0.018,
        "maxMinNotional": 2.0,
        "equity": 10.0,
        "max_pos": 2,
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
        "riskPct": 0.018,
        "maxMinNotional": 2.0,
        "equity": 10.0,
        "max_pos": 2,
        "verified": False,
    },
    "ch04": {
        "code": "CH-04",
        "name": "策略-神盾20",
        "badge": "神盾20",
        "engine": "AEGIS-20 QUANT",
        "radar": "OI 雷达",
        "arch": "高持仓量资金流 · OI × 资金费 × 动量 × 统计检验 · 置信度≥56 才开仓 · 3x · 每单保证金为已实现权益的一半",
        "leverage": 3,
        "margin_pct": 0.50,
        "riskPct": 0.018,
        "maxMinNotional": 2.0,
        "equity": 10.0,
        "max_pos": 2,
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

ID_PREFIX = {"ch01": "LQ", "ch02": "TA", "ch03": "DT", "ch04": "A20"}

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

CH02_TIME_STOP_MS = 6 * 3600 * 1000
CH01_TIME_STOP_MS = 6 * 3600 * 1000
CH03_TIME_STOP_MS = 18 * 3600 * 1000
CH03_SLOTS = 6
CH03_TRAIL_ATR = 2.6
CH03_T1_R = 0.15
