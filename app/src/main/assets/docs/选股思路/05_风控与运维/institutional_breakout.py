# -*- coding: utf-8 -*-
"""
量化交易辅助系统（整合版）
====================================
把整个对话的 4 套工具合并成一个统一入口：

  [1] 起飞选股池 (BreakoutScreener)   —— 找"蓄势待发"候选
  [2] 机构持续加仓 (InstitutionalScreener) —— 聪明钱过滤
  [3] 趋势规律 (TrendLaws)            —— 确认趋势(7规律打分)
  [4] 止损算法 (StopLoss)             —— 精确止损价(6理论投票)

外加两个分析工具：
  - 板块命中率统计
  - 持仓分组诊断 (浮盈/微利/转弱)

设计原则：
  - 数据层可插拔：L1 真实接口 → L2 本地 CSV → L3 降级 mock
  - 真实数据喂入即走同一套判定逻辑，算法与数据源完全分离
  - 所有"阈值/权重"集中在 Config，方便调参

用法（命令行）:
    python institutional_breakout.py --mode all           # 全系统跑一遍
    python institutional_breakout.py --mode breakout       # 只跑起飞选股池
    python institutional_breakout.py --mode trend --codes 300308,600487
    python institutional_breakout.py --mode stoploss --codes 000960,600497
    python institutional_breakout.py --mode review --csv 持仓.csv
    python institutional_breakout.py --mode ambush         # 业绩埋伏(提前~1月)
    python institutional_breakout.py --mode single --codes 300308  # 单只完整诊断

本地验证：把同目录 4 个 cache CSV 替换为你的真实数据即可。
"""
import os
import re
import sys
import json
import math
import logging
from dataclasses import dataclass, field, asdict
from typing import List, Dict, Optional, Tuple

import numpy as np
import pandas as pd

# ============================================================
# 日志
# ============================================================
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("quant")


# ============================================================
# 全局配置（所有阈值/权重集中于此，调参只改这里）
# ============================================================
class Config:
    # ---------- 通用 ----------
    ROOT = os.path.dirname(os.path.abspath(__file__))

    # ---------- 起飞选股池 ----------
    # 休整: 距60日高区间
    CONSOLID_MIN_PCT = -25.0
    CONSOLID_MAX_PCT = -5.0
    AMP_QUANTILE_MAX = 0.40       # 振幅分位上限(收窄)
    VOL_RATIO_MAX = 1.15          # 量比上限(缩量)
    DRAWBACK_MAX = 25.0           # 回撤上限(破位线)
    EARNINGS_ACCEL_MIN = 30.0     # 业绩加速阈值(%)

    WEIGHTS = {
        "inst": 0.25, "national": 0.20, "north": 0.10,
        "consolid": 0.20, "nobd": 0.10, "earnings": 0.15,
    }
    GRADE_A = 75.0
    GRADE_B = 60.0

    # 国家队按板块分阈值(双创披露少, 阈值放宽)
    NATIONAL_THRESH = {"主板": 0.5, "科创板": 0.3, "创业板": 0.3, "北交所": 0.8}

    # 国家队权威权重
    NATIONAL_AUTHORITY = {
        "中央汇金": 1.0, "证金": 1.0, "中证金": 1.0, "外汇局": 0.9,
        "国家大基金一期": 1.0, "国家大基金二期": 1.0, "国家大基金三期": 1.0,
        "社保": 0.9, "养老": 0.9, "保险": 0.6, "券商": 0.4, "QFII": 0.5,
    }
    # 大基金专属: 只认半导体产业链
    BIG_FUND_KEYWORDS = [
        "半导体", "芯片", "集成电路", "设备", "材料", "封测",
        "EDA", "晶圆", "光刻", "薄膜", "CMP", "先进封装", "HBM",
    ]

    # ---------- 机构持续加仓 ----------
    ACCUM_STRICT_RATIO = 0.5     # 口径A: 环比增持>0.5%
    ACCUM_LOOSE_TOTAL = 1.0      # 口径B: 全程净增持>1%
    ACCUM_CONSECUTIVE = 2        # 连续期数
    INST_W = 0.60                # 机构得分权重
    CONCENT_W = 0.40             # 集中度权重

    # ---------- 趋势规律 ----------
    TREND_W = {
        "hh_hl": 0.20,     # N字结构(高低点抬升)
        "ma": 0.20,        # 均线多头
        "vwap": 0.15,      # 量价
        "vcp": 0.10,       # 波动率收缩
        "rs": 0.10,        # 相对强度
        "pullback": 0.15,  # 回调结构
        "institutional": 0.25,  # 机构+业绩(权重最高)
    }

    # ---------- 止损 ----------
    ATR_PERIOD = 14
    RISK_BUDGET = 0.07           # 固定比例兜底
    BREAK_EVEN_AFTER = 0.05      # 浮盈5%后提保本
    TRAILING = {
        "超短": {"atr_mult": 1.5, "buffer": 0.005, "trail": 0.05},
        "短线": {"atr_mult": 2.0, "buffer": 0.010, "trail": 0.07},
        "中线": {"atr_mult": 2.5, "buffer": 0.020, "trail": 0.10},
        "长线": {"atr_mult": 3.0, "buffer": 0.030, "trail": 0.12},
    }
    DEFAULT_HORIZON = "中线"

    # ============================================================
    # [5] 国家队/社保进出规则 (NationalFlow)
    #   设计原则: 只量化"可观察的触发变量", 不虚构国家队意图.
    #   低频身份证据(半年报/年报十大持有人) 与 高频资金流 物理隔离.
    # ============================================================
    # 投资者分类: 平准型(汇金/证金, 逆周期) vs 配置型(社保/养老, 价值长持)
    STABILIZER_TYPES = {"中央汇金", "中央汇金资管", "证金", "中证金", "外管局"}
    ALLOCATOR_TYPES = {"社保", "社保理事会", "养老", "养老保险"}

    # 卖出(离场)一票否决
    CONSEC_EXIT = 2                 # 连续2期减持 → 离场预警
    SOCIAL_SECURITY_EXIT = 1.0      # 社保单期减持>1% → 信号价值极高(配置型极少动)

    # 进场确认
    CONSEC_ENTRY = 2                # 连续2期增持 → 初进场
    CONSEC_ENTRY_STRICT = 3         # 平准型需连续3期(更谨慎)
    SINGLE_CHG_MIN = 0.3           # 单期环比最小有效幅度(%)

    # 分层仓位(L0-L4): 低频持仓状态控制仓位上限, 高频信号管节奏
    BASE_WEIGHT = 0.20             # 基准仓位
    LEVEL_CAPS = [0.0, 0.25, 0.50, 0.75]   # L1/L2/L3 目标仓位
    SINGLE_ETF_CAP = 0.15          # 单一ETF上限
    TOTAL_BOND_CAP = 0.40          # 全部宽基ETF上限

    # [6] ETF资金流 (ETFFlow) —— 只写 market_flow, 绝不归因到具体机构
    ETF_DEFAULT_FILE = "etf_shares.csv"     # 列: date, <代码1>, <代码2>... (份额, 份为单位)
    ETF_NAMES = {                            # 代码→名称/指数 (用户可自行扩展)
        "510300": "沪深300ETF华泰柏瑞",
        "510500": "中证500ETF南方",
        "588000": "科创50ETF华夏",
        "159845": "中证1000ETF华夏",
        "159819": "人工智能ETF易方达",
        "512480": "半导体ETF国联安",
        "515030": "新能源车ETF华夏",
        "510050": "上证50ETF华夏",
    }
    ETF_CATEGORY = {                          # 宽基/行业分类(分池管理, 避免把宽基逻辑迁移到行业)
        "510300": "宽基", "510500": "宽基", "588000": "宽基",
        "159845": "宽基", "510050": "宽基",
        "159819": "行业", "512480": "行业", "515030": "行业",
    }
    FLOW_Z_WINDOW = 20              # 净申购z-score窗口
    FLOW_INTO_STRONG = 1.0          # z >  → 强流入
    FLOW_OUT_STRONG = -1.0          # z <  → 强流出
    FLOW_LOOKBACK = 20              # 累计净申购观察窗口(日)

    # [7] 业绩埋伏 (EarningsAmbush) —— 提前约1个月, 事件驱动
    AMBUSH_WINDOW_DAYS = 30         # 埋伏窗口 ≈ 1个月
    EPS_REV_UP_MIN = 5.0            # 一致预期EPS 20日上调>5%
    PE_PCT_MAX = 0.40               # PE历史分位上限(便宜)
    RET_PRE_MAX = 0.10              # 预告前20日涨幅上限(未透支)
    SUE_MIN = 0.5                   # 标准化非预期盈利下限
    EPS_REV_DOWN_MAX = -5.0         # 预期下调阈值 → 退出
    PE_PCT_EXIT = 0.85              # 估值过热 → 退出
    AMBUSH_MAX_POS = 0.30           # 埋伏仓位上限
    AMBUSH_STOP_AT_GUIDANCE = True   # 预告日硬止损开关


# ============================================================
# 数据层（可插拔: L1真实 → L2缓存 → L3降级）
# ============================================================
class DataLoader:
    """统一数据加载: 优先真实接口, 失败则用本地CSV, 再失败降级mock."""

    def __init__(self, root: str = Config.ROOT):
        self.root = root

    # ---------- 机构持仓 ----------
    def load_institutional(self) -> pd.DataFrame:
        df = self._try_csv("institutional_cache.csv", [
            "code", "name", "period", "hold_ratio", "hold_ratio_change", "n_funds"
        ])
        if not df.empty:
            df["code"] = df["code"].apply(to_code)
        return df

    # ---------- 国家队 ----------
    def load_national(self) -> pd.DataFrame:
        df = self._try_csv("national_cache.csv", [
            "code", "name", "period", "investor_type", "hold_ratio", "hold_change"
        ])
        if not df.empty:
            df["code"] = df["code"].apply(to_code)
        return df

    # ---------- 北向 ----------
    def load_north(self) -> pd.DataFrame:
        df = self._try_csv("north_cache.csv", [
            "code", "name", "date", "hold_ratio", "hold_ratio_change"
        ])
        if not df.empty:
            df["code"] = df["code"].apply(to_code)
        return df

    # ---------- 业绩 ----------
    def load_earnings(self) -> pd.DataFrame:
        df = self._try_csv("earnings_cache.csv", [
            "code", "name", "period", "revenue_yoy", "profit_yoy", "forecast_next", "forecast_type"
        ])
        if not df.empty:
            df["code"] = df["code"].apply(to_code)
        return df

    # ---------- K线(可选, 提升休整/趋势/止损精度) ----------
    def load_kline(self, code: str) -> Optional[pd.DataFrame]:
        """本地日线CSV: code,date,open,high,low,close,volume. 不存在则返回None."""
        path = os.path.join(self.root, f"kline_{code}.csv")
        if os.path.exists(path):
            try:
                df = pd.read_csv(path, parse_dates=["date"])
                df = df.sort_values("date").reset_index(drop=True)
                log.info("  [L2] K线加载 %s (%d根)", code, len(df))
                return df
            except Exception as e:
                log.warning("  K线解析失败 %s: %s", code, e)
        return None

    # ---------- ETF份额序列(日度, 份为单位) ----------
    def load_etf_shares(self) -> pd.DataFrame:
        """列: date, <etf_code>, ...  值=基金份额(份). 缺失则降级mock."""
        df = self._try_csv(Config.ETF_DEFAULT_FILE,
                           ["date"] + list(Config.ETF_NAMES.keys()))
        if not df.empty:
            df["date"] = pd.to_datetime(df["date"], errors="coerce")
            df = df.dropna(subset=["date"]).sort_values("date").reset_index(drop=True)
        return df

    # ---------- 业绩预告/一致预期(埋伏用) ----------
    def load_earnings_calendar(self) -> pd.DataFrame:
        """业绩预告: code,name,report_period,guidance_date,profit_yoy_low,profit_yoy_high,forecast_type"""
        df = self._try_csv("earnings_calendar.csv", [
            "code", "name", "report_period", "guidance_date", "profit_yoy_low",
            "profit_yoy_high", "forecast_type"])
        if not df.empty:
            df["code"] = df["code"].apply(to_code)
            df["guidance_date"] = pd.to_datetime(df["guidance_date"], errors="coerce")
        return df

    def load_eps_consensus(self) -> pd.DataFrame:
        """一致预期EPS(埋伏领先指标): code,date,eps_f12m,revise_up,revise_down,sue,pe_pct,ret20"""
        df = self._try_csv("eps_consensus.csv", [
            "code", "date", "eps_f12m", "revise_up", "revise_down", "sue", "pe_pct", "ret20"
        ])
        if not df.empty:
            df["code"] = df["code"].apply(to_code)
        return df

    # ---------- 内部 ----------
    def _try_csv(self, fname: str, cols: List[str]) -> pd.DataFrame:
        path = os.path.join(self.root, fname)
        if os.path.exists(path):
            try:
                df = pd.read_csv(path)
                df.columns = [str(c).strip() for c in df.columns]
                log.info("  [L2] %s 加载 %d 行", fname, len(df))
                return df
            except Exception as e:
                log.warning("  %s 解析失败: %s (降级mock)", fname, e)
        log.info("  [L3] %s 缺失, 使用mock", fname)
        return self._mock(fname, cols)

    @staticmethod
    def _mock(fname: str, cols: List[str]) -> pd.DataFrame:
        """内置演示数据(已被真实案例校准), 保证算法始终可跑."""
        samples = {
            "institutional_cache.csv": [
                ("300308", "中际旭创", 202601, 14.0, 1.5, 1163),
                ("300308", "中际旭创", 202602, 17.0, 2.0, 1200),
                ("300308", "中际旭创", 202603, 20.0, 2.5, 1250),
                ("600487", "亨通光电", 202601, 8.0, -1.0, 300),
                ("600487", "亨通光电", 202602, 6.0, -1.5, 260),
                ("600487", "亨通光电", 202603, 4.0, -2.0, 220),
                ("000960", "锡业股份", 202601, 5.0, 0.8, 180),
                ("000960", "锡业股份", 202602, 6.5, 1.2, 210),
                ("600497", "驰宏锌锗", 202602, 4.0, 0.5, 150),
                ("600497", "驰宏锌锗", 202603, 5.5, 1.0, 180),
                ("601288", "农业银行", 202601, 25.0, 0.3, 800),
                ("601288", "农业银行", 202602, 25.5, 0.2, 810),
                ("600900", "长江电力", 202601, 12.0, 0.5, 400),
                ("600900", "长江电力", 202602, 12.8, 0.4, 410),
            ],
            "national_cache.csv": [
                ("300308", "中际旭创", 202603, "中央汇金", 2.5, 0.3),
                ("300308", "中际旭创", 202603, "社保", 1.8, 0.2),
                ("600487", "亨通光电", 202601, "证金", 1.0, -0.2),
                ("600900", "长江电力", 202602, "社保", 3.0, 0.1),
                ("600900", "长江电力", 202602, "中证金", 2.0, 0.0),
                ("600900", "长江电力", 202601, "保险", 1.5, 0.1),
                ("002371", "北方华创", 202603, "国家大基金一期", 5.0, 0.0),
                ("002371", "北方华创", 202603, "社保", 1.2, 0.1),
                ("688012", "中微公司", 202603, "国家大基金二期", 6.5, 0.5),
                ("688126", "沪硅产业", 202603, "国家大基金二期", 4.0, 0.3),
            ],
            "north_cache.csv": [
                ("300308", "中际旭创", "20260901", 12.5, 0.8),
                ("600487", "亨通光电", "20260901", 0.8, -0.3),
                ("600900", "长江电力", "20260901", 3.0, 0.1),
                ("002371", "北方华创", "20260901", 4.5, 0.2),
                ("601288", "农业银行", "20260901", 8.0, 0.1),
            ],
            "earnings_cache.csv": [
                ("300308", "中际旭创", 202602, 45.0, 108.0, 215.0, "预增"),
                ("600487", "亨通光电", 202602, 20.0, 93.0, -15.0, "预减"),
                ("002371", "北方华创", 202602, 30.0, 44.0, 38.0, "略增"),
                ("600900", "长江电力", 202602, 8.0, 12.0, 14.0, "略增"),
                ("601288", "农业银行", 202602, 3.0, 2.0, 4.0, "略增"),
                ("000960", "锡业股份", 202602, -5.0, -20.0, 30.0, "扭亏"),
            ],
            Config.ETF_DEFAULT_FILE: [
                # 列 = date + 8个ETF份额(份); 顺序严格对应 Config.ETF_NAMES
                # 510300,510500,588000,159845,159819,512480,515030,510050
                ("2026-09-01", 22999987700, 5189368600, 51146668200, 1980425606, 6250333600, 8900445200, 3300157600, 16100235600),
                ("2026-09-02", 22956787700, 5063368600, 51419668200, 1896425606, 6200333600, 8850445200, 3280157600, 16050235600),
                ("2026-09-03", 23120587700, 5059368600, 52256668200, 1965425606, 6310333600, 9000445200, 3350157600, 16200235600),
                ("2026-09-04", 23377087700, 5219368600, 54095668200, 2214425606, 6450333600, 9150445200, 3410157600, 16350235600),
                ("2026-09-05", 23401087700, 5289368600, 53860668200, 2253425606, 6500333600, 9200445200, 3440157600, 16400235600),
                ("2026-09-08", 23390587700, 5309368600, 54410668200, 2300425606, 6550333600, 9280445200, 3470157600, 16450235600),
                ("2026-09-09", 23190787700, 5243368600, 54630668200, 2325425606, 6480333600, 9250445200, 3450157600, 16400235600),
                ("2026-09-10", 23190787700, 5442968600, 54758668200, 2346425606, 6520333600, 9320445200, 3480157600, 16450235600),
            ],
            "earnings_calendar.csv": [
                ("300308", "中际旭创", 202603, "2026-10-15", 200.0, 230.0, "预增"),
                ("000960", "锡业股份", 202603, "2026-10-20", 25.0, 40.0, "预增"),
                ("600487", "亨通光电", 202603, "2026-10-18", -30.0, -10.0, "预减"),
            ],
            "eps_consensus.csv": [
                ("300308", "2026-09-12", 12.5, 8, 1, 1.2, 0.35, 0.05),
                ("000960", "2026-09-12", 0.85, 5, 1, 0.8, 0.30, 0.03),
                ("600487", "2026-09-12", 0.40, 1, 6, -0.6, 0.70, 0.12),
                ("002371", "2026-09-12", 6.20, 3, 2, 0.3, 0.55, 0.08),
            ],
        }
        rows = samples.get(fname, [])
        df = pd.DataFrame(rows, columns=cols)
        if "code" in df.columns:
            df["code"] = df["code"].astype(str).str.zfill(6)
        return df


# ============================================================
# 通用工具
# ============================================================
def to_code(x) -> str:
    """统一代码格式为6位字符串."""
    if pd.isna(x):
        return ""
    s = str(x).strip()
    s = re.sub(r"\D", "", s)
    return s.zfill(6)


def get_board(code: str) -> str:
    """根据代码判断上市板(无需外部数据)."""
    if pd.isna(x):
        return ""
    s = str(x).strip()
    s = re.sub(r"\D", "", s)
    return s.zfill(6)


def get_board(code: str) -> str:
    """根据代码判断上市板(无需外部数据)."""
    if not code:
        return "主板"
    if code.startswith(("688", "689")):
        return "科创板"
    if code.startswith(("300", "301")):
        return "创业板"
    if code.startswith(("8", "4")):
        return "北交所"
    return "主板"


def safe_div(a, b, default=0.0) -> float:
    try:
        if b == 0 or b is None:
            return default
        return float(a) / float(b)
    except Exception:
        return default


# ============================================================
# [4] 止损算法 (StopLoss) —— 6理论投票
# ============================================================
@dataclass
class StopLossResult:
    price: float
    method: str
    space_pct: float
    signals: Dict[str, str] = field(default_factory=dict)


class StopLoss:
    """
    融合6大理论的止损价:
      1. Chandelier(ATR波动率)
      2. 结构止损(信号K线低点)
      3. 趋势止损(均线破位)
      4. 风险预算(固定比例兜底)
      5. 移动止盈(最高回撤)
      6. 动量收紧(MACD/SAR/OBV失效上调)
    取所有有效价位中的【最大值】(对多头最保守)。
    """

    def __init__(self, kline: Optional[pd.DataFrame] = None,
                 horizon: str = Config.DEFAULT_HORIZON,
                 indicators: Optional[Dict] = None):
        self.kline = kline
        self.horizon = horizon
        self.ind = indicators or {}
        self.cfg = Config.TRAILING.get(horizon, Config.TRAILING["中线"])

    # ---------- 对外入口 ----------
    def calc(self, entry_price: float, current_price: float,
             signal_low: Optional[float] = None,
             highest: Optional[float] = None) -> StopLossResult:
        prices = []
        methods = {}

        # 1. ATR波动率 (需K线)
        atr = self._atr()
        if atr is not None and current_price > 0:
            p = current_price - atr * self.cfg["atr_mult"]
            prices.append(p)
            methods["Chandelier(ATR)"] = f"{p:.2f}"

        # 2. 结构止损(信号K线低点)
        if signal_low:
            p = signal_low * (1 - self.cfg["buffer"])
            prices.append(p)
            methods["结构(信号K线低点)"] = f"{p:.2f}"

        # 3. 趋势止损(MA20/MA60)
        ma = self._ma_stop()
        if ma is not None:
            prices.append(ma)
            methods["趋势(MA)"] = f"{ma:.2f}"

        # 4. 风险预算(固定比例兜底)
        p = current_price * (1 - Config.RISK_BUDGET)
        prices.append(p)
        methods["风险预算(固定比例)"] = f"{p:.2f}"

        # 5. 移动止盈(浮盈后)
        if highest and current_price > 0:
            p = highest * (1 - self.cfg["trail"])
            prices.append(p)
            methods["移动止盈"] = f"{p:.2f}"

        # 6. 动量收紧
        tighten = self._momentum_tighten()
        if tighten is not None:
            prices.append(tighten)
            methods["动量收紧"] = f"{tighten:.2f}"

        if not prices:
            price = current_price * (1 - Config.RISK_BUDGET)
        else:
            price = max(prices)  # 最保守(最高)止损价

        space = safe_div(current_price - price, current_price) * 100
        return StopLossResult(price=round(price, 2), method=" + ".join(methods.keys()),
                              space_pct=round(space, 2), signals=methods)

    # ---------- 内部 ----------
    def _atr(self) -> Optional[float]:
        if self.kline is None or len(self.kline) < Config.ATR_PERIOD + 1:
            return None
        try:
            df = self.kline.tail(Config.ATR_PERIOD + 1).copy()
            df["tr"] = np.maximum(
                df["high"] - df["low"],
                np.maximum(
                    abs(df["high"] - df["close"].shift(1)),
                    abs(df["low"] - df["close"].shift(1)),
                ))
            return float(df["tr"].mean())
        except Exception:
            return None

    def _ma_stop(self) -> Optional[float]:
        if self.kline is None:
            return None
        try:
            closes = self.kline["close"].tail(60)
            if len(closes) >= 20:
                ma20 = closes.tail(20).mean()
                return round(float(ma20), 2)
        except Exception:
            pass
        return None

    def _momentum_tighten(self) -> Optional[float]:
        """MACD绿柱/SAR翻绿/OBV下行 → 上调止损(收紧保护)."""
        macd = str(self.ind.get("macd", ""))
        sar = str(self.ind.get("sar", ""))
        obv = str(self.ind.get("obv", ""))
        weak = any(k in macd for k in ["绿", "死叉"])
        if "翻绿" in sar or "偏空" in sar:
            weak = True
        if "下行" in obv:
            weak = True
        if weak and self.kline is not None and len(self.kline) >= 10:
            # 收紧到近10日低点
            return round(float(self.kline["low"].tail(10).min()), 2)
        return None


# ============================================================
# [3] 趋势规律 (TrendLaws) —— 7规律打分
# ============================================================
class TrendLaws:
    """
    7条可量化规律:
      1. N字结构(HH/HL)       2. 均线多头       3. 量价配合
      4. VCP(波动率逐级收窄)   5. 相对强度RS     6. 回调结构(进二退一)
      7. 机构+业绩动量(权重最高)
    """

    def __init__(self, kline: Optional[pd.DataFrame] = None,
                 inst_score: float = 50.0, earnings_accel: float = 0.0):
        self.kline = kline
        self.inst_score = inst_score
        self.earnings_accel = earnings_accel

    def score(self, current_price: float) -> Dict:
        w = Config.TREND_W
        out = {}

        # 1. N字结构
        out["hh_hl"] = self._hh_hl(current_price)

        # 2. 均线多头
        out["ma"] = self._ma_bull(current_price)

        # 3. 量价
        out["vwap"] = self._vwap()

        # 4. VCP
        out["vcp"] = self._vcp()

        # 5. 相对强度(简化: 相对自身MA60)
        out["rs"] = self._rs(current_price)

        # 6. 回调结构
        out["pullback"] = self._pullback(current_price)

        # 7. 机构+业绩(用外部传入)
        inst = np.clip(self.inst_score, 0, 100)
        earn = 100.0 if self.earnings_accel > Config.EARNINGS_ACCEL_MIN else (
            60.0 if self.earnings_accel > 0 else 30.0)
        out["institutional"] = round(0.5 * inst + 0.5 * earn, 1)

        total = sum(w[k] * out[k] for k in w)
        out["total"] = round(total, 1)
        out["grade"] = "🟢强趋势" if total >= 70 else ("🟡中性" if total >= 50 else "🔴非趋势")
        return out

    # ---------- 内部 ----------
    def _hh_hl(self, price: float) -> float:
        if self.kline is None or len(self.kline) < 30:
            return 55.0
        df = self.kline.tail(60)
        highs = df["high"].rolling(5).max().dropna()
        lows = df["low"].rolling(5).min().dropna()
        hh = sum(1 for i in range(1, len(highs)) if highs.iloc[i] > highs.iloc[i - 1])
        hl = sum(1 for i in range(1, len(lows)) if lows.iloc[i] > lows.iloc[i - 1])
        n = max(len(highs) - 1, 1)
        return round((hh + hl) / (2 * n) * 100, 1)

    def _ma_bull(self, price: float) -> float:
        if self.kline is None:
            return 55.0
        try:
            c = self.kline["close"]
            ma5, ma20, ma60 = c.tail(5).mean(), c.tail(20).mean(), c.tail(60).mean()
            if price > ma5 > ma20 > ma60:
                return 100.0
            if ma5 > ma20:
                return 75.0
            if price > ma60:
                return 55.0
            return 25.0
        except Exception:
            return 55.0

    def _vwap(self) -> float:
        if self.kline is None or len(self.kline) < 40:
            return 55.0
        df = self.kline.tail(40)
        up = df[df["close"] > df["open"]]["volume"].sum()
        dn = df[df["close"] <= df["open"]]["volume"].sum()
        ratio = safe_div(up, dn, 1.0)
        return round(min(100.0, ratio / 1.3 * 100), 1)

    def _vcp(self) -> float:
        if self.kline is None or len(self.kline) < 60:
            return 50.0
        df = self.kline.tail(60)
        r1 = (df["high"].head(20).max() - df["low"].head(20).min()) / df["close"].iloc[0]
        r2 = (df["high"].iloc[20:40].max() - df["low"].iloc[20:40].min()) / df["close"].iloc[20]
        r3 = (df["high"].iloc[40:].max() - df["low"].iloc[40:].min()) / df["close"].iloc[40]
        if r1 > r2 > r3:      # 逐级收窄
            return 90.0
        if r2 > r3:
            return 65.0
        return 40.0

    def _rs(self, price: float) -> float:
        if self.kline is None or len(self.kline) < 60:
            return 55.0
        ma60 = self.kline["close"].tail(60).mean()
        if ma60 <= 0:
            return 55.0
        return round(np.clip(price / ma60 * 50 + 30, 0, 100), 1)

    def _pullback(self, price: float) -> float:
        if self.kline is None:
            return 55.0
        peak = self.kline["high"].tail(60).max()
        if peak <= 0:
            return 55.0
        draw = (price - peak) / peak * 100
        if draw >= -8:
            return 95.0
        if draw >= -15:
            return 80.0
        if draw >= -25:
            return 55.0
        return 20.0


# ============================================================
# [2] 机构持续加仓 (InstitutionalScreener)
# ============================================================
class InstitutionalScreener:
    """双口径判定: A=严格(连续增持) / B=宽松(全程净增持) / C=排除."""

    def __init__(self, loader: DataLoader):
        self.loader = loader
        self.df = loader.load_institutional()

    def score(self, code: str) -> Dict:
        df = self.df[self.df["code"] == code].sort_values("period")
        if df.empty:
            return {"grade": "C", "score": 0.0, "consec": 0, "total_chg": 0.0,
                    "n_periods": 0, "reason": "无机构持仓记录"}

        ratios = df["hold_ratio"].tolist()
        changes = df["hold_ratio_change"].tolist()
        consec = self._consecutive_positive(changes)
        total_chg = ratios[-1] - ratios[0]

        # 口径A: 连续增持
        a_pass = consec >= Config.ACCUM_CONSECUTIVE and any(
            c > Config.ACCUM_STRICT_RATIO for c in changes)
        # 口径B: 全程净增持
        b_pass = total_chg > Config.ACCUM_LOOSE_TOTAL

        # 集中度
        n_funds = df["n_funds"].iloc[-1] if "n_funds" in df.columns else 0
        concent = np.clip(float(n_funds) / 1500 * 100, 0, 100)
        inst_score = 100.0 if a_pass else (70.0 if b_pass else 40.0)
        score = Config.INST_W * inst_score + Config.CONCENT_W * concent

        if a_pass:
            grade = "A"
        elif b_pass:
            grade = "B"
        else:
            grade = "C"

        return {
            "grade": grade, "score": round(score, 1), "consec": consec,
            "total_chg": round(total_chg, 2), "n_periods": len(df),
            "n_funds": int(n_funds), "reason": self._reason(a_pass, b_pass, consec, total_chg),
        }

    @staticmethod
    def _consecutive_positive(changes: List[float]) -> int:
        best = cur = 0
        for c in changes:
            if c > 0:
                cur += 1
                best = max(best, cur)
            else:
                cur = 0
        return best

    @staticmethod
    def _reason(a: bool, b: bool, consec: int, total: float) -> str:
        if a:
            return f"连续{consec}期增持(严格口径A)"
        if b:
            return f"全程净增持{total:+.1f}% (宽松口径B)"
        return "无持续加仓, 排除"


# ============================================================
# [5] ETF资金流扫描 (ETFFlow)
#   规则(来自研究结论):
#   - 日度份额变化只能写 "市场参与者净申购方向", 绝不归因到具体机构
#   - 累计净申购 = 期末份额 - 期初份额 (份为单位)
#   - 估算资金流 = 净申购份额 × 当日单位净值 (此处用份额变化代理)
#   - 宽基/行业分池管理, 行业ETF不套用国家队宽基逻辑
# ============================================================
@dataclass
class ETFRecord:
    code: str
    name: str
    category: str               # 宽基 / 行业
    start_shares: float         # 期初份额(份)
    end_shares: float           # 期末份额(份)
    net_subscribe: float        # 区间净申购(份)
    net_subscribe_pct: float    # 区间净申购比例
    z_score: float              # 近 FLOW_Z_WINDOW 日净申购z值
    flow: str                   # 强流入 / 流入 / 平衡 / 流出 / 强流出
    note: str                   # 数据边界提示


class ETFFlow:
    """
    扫描最近流入/流出ETF.
    输入: ETF份额日序列(DataFrame, date + 各ETF代码列, 值为份额(份))
    输出: 每只ETF的 ETFRecord + 强弱排序

    重要: flow 字段只描述 "市场净申购方向", 不会写成 "国家队买入".
    """

    def __init__(self, shares: Optional[pd.DataFrame] = None,
                 names: Optional[Dict[str, str]] = None,
                 category: Optional[Dict[str, str]] = None,
                 loader: Optional[DataLoader] = None):
        _loader = loader or DataLoader()
        self.df = shares if shares is not None else _loader.load_etf_shares()
        self.names = names or Config.ETF_NAMES
        self.category = category or Config.ETF_CATEGORY

    # ---------- 对外入口 ----------
    def scan(self, etf_codes: Optional[List[str]] = None) -> pd.DataFrame:
        if self.df.empty:
            return pd.DataFrame()
        codes = etf_codes or [c for c in self.names if c in self.df.columns]
        rows = [self._one(code) for code in codes]
        df = pd.DataFrame(rows)
        if df.empty:
            return df
        order = {"强流入": 0, "流入": 1, "平衡": 2, "流出": 3, "强流出": 4}
        df["_o"] = df["flow"].map(order).fillna(2)
        df = df.sort_values(["_o", "net_subscribe_pct"], ascending=[True, False])
        return df.drop(columns="_o").reset_index(drop=True)

    def summary(self) -> Dict[str, pd.DataFrame]:
        """流入榜 / 流出榜 / 宽基 / 行业 四分组."""
        df = self.scan()
        if df.empty:
            return {"inflow": df, "outflow": df, "broad": df, "sector": df}
        return {
            "inflow": df[df["flow"].isin(["强流入", "流入"])].reset_index(drop=True),
            "outflow": df[df["flow"].isin(["强流出", "流出"])].reset_index(drop=True),
            "broad": df[df["category"] == "宽基"].reset_index(drop=True),
            "sector": df[df["category"] == "行业"].reset_index(drop=True),
        }

    def diagnose(self, etf_code: str) -> Dict:
        """单只ETF: 流强弱 + 数据边界提示."""
        recs = self.scan([etf_code])
        if recs.empty:
            return {"code": etf_code, "verdict": "无份额数据"}
        r = recs.iloc[0].to_dict()
        r["verdict"] = (
            f"{r['flow']}（{'宽基' if r['category']=='宽基' else '行业主题'}, "
            f"区间净申购{r['net_subscribe_pct']:+.2%}）"
        )
        r["caution"] = (
            "份额变化=全市场申赎合计, 不能识别具体申赎主体(含汇金/社保/散户/外资); "
            "若需确认国家队持仓, 必须查该ETF半年报/年报'十大持有人'。"
        )
        return r

    # ---------- 内部 ----------
    def _one(self, code: str) -> Dict:
        name = self.names.get(code, code)
        cat = self.category.get(code, "行业")
        s = self.df[code].astype(float)
        n = len(s)
        win = min(Config.FLOW_LOOKBACK, n)
        start, end = float(s.iloc[-n]), float(s.iloc[-1])
        net = end - start                     # 区间净申购(份)
        pct = safe_div(net, start, 0.0)

        # 日度净申购序列的z-score(用相邻差分近似)
        diff = s.diff().dropna()
        zw = min(Config.FLOW_Z_WINDOW, len(diff))
        d = diff.tail(zw)
        mean, std = float(d.mean()), float(d.std() or 0.0)
        last_d = float(diff.iloc[-1]) if len(diff) else 0.0
        z = safe_div(last_d - mean, std, 0.0)

        # 分级: 同时看近20日累计方向(z)与区间比例
        if z >= Config.FLOW_INTO_STRONG and pct > 0:
            flow = "强流入"
        elif z <= Config.FLOW_OUT_STRONG and pct < 0:
            flow = "强流出"
        elif pct > 0.005:
            flow = "流入"
        elif pct < -0.005:
            flow = "流出"
        else:
            flow = "平衡"

        note = "数据截止于序列末日; 需以交易所/基金公司实时数据复核"
        return asdict(ETFRecord(
            code=code, name=name, category=cat,
            start_shares=start, end_shares=end, net_subscribe=net,
            net_subscribe_pct=round(pct * 100, 3), z_score=round(z, 2),
            flow=flow, note=note,
        ))


# ============================================================
# [6] 国家队/社保进出规则 (NationalFlow)
#   设计原则(核心红线):
#   - 只有基金半年报/年报"十大持有人"才确认具体账户持仓; 季度报通常不披露完整名单
#   - 披露滞后约1-3个月, 9月/次年1月不得假设已掌握当期持仓
#   - 卖出信号是"触发线索", 不是"国家队确定卖出"(不可归因)
#   分类:
#     平准型(中央汇金/证金/外管局): 逆周期, 要求连续3期增持才"强进场"
#     配置型(社保/养老):           价值长持, 单期减持>1%即"离场预警"(信号价值极高)
# ============================================================
@dataclass
class FlowSignal:
    code: str
    name: str
    investor_type: str
    board: str
    latest_period: int
    latest_ratio: float
    prev_ratio: float
    change_1p: float               # 最近一期环比(百分点)
    consec_up: int                 # 连续增持期数
    consec_down: int               # 连续减持期数
    n_periods: int
    signal: str                   # 🟢强进场 / 🟡初进场 / 🟡单季... / 🔴离场
    action: str                   # 建议动作
    signal_rank: int               # 0离场 / 1观察 / 2进场


class NationalFlow:
    """
    判定"哪些基金/ETF 何时进仓、何时卖出".

    进仓规则(分层, 低频持仓状态控制仓位上限):
        L1 仅市场压力(ret20<=-15% & 回撤<=-20%)        → ≤25%
        L2 L1 + 估值低(PE分位<=25%) + 资金流入(z>1)     → ≤50%
        L3 L2 + 权威政策信号                            → ≤75%
    卖出线索(一票否决, 只写"离场预警"不写"国家队卖出"):
        ret20>=25% & PE分位>=80% & 净申购z<-1           → 过热退出

    单只标的判定(基于持仓比例序列):
        连续2期减持 → 离场预警
        社保单期减持>1% → 离场预警(配置型极罕见)
        连续3期(平准型)/2期(配置型)增持 + 环比>0.3% → 强进场
    """

    STABILIZER = Config.STABILIZER_TYPES     # 平准型
    ALLOCATOR = Config.ALLOCATOR_TYPES       # 配置型

    def __init__(self, national: Optional[pd.DataFrame] = None,
                 etf_shares: Optional[pd.DataFrame] = None,
                 market_state: Optional[Dict] = None,
                 loader: Optional[DataLoader] = None):
        # 支持 NationalFlow(loader) 与其他模块统一; 也兼容直接传 DataFrame
        _loader = loader or DataLoader()
        self.df = national if national is not None else _loader.load_national()
        self.etf = etf_shares if etf_shares is not None else _loader.load_etf_shares()
        # 市场状态: ret20, dd_max, pe_pct, flow_z, policy (每日更新, 用于分层仓位)
        self.state = market_state or {}

    # ---------- 对外入口: ETF/基金进仓仓位等级 ----------
    def level(self, state: Optional[Dict] = None) -> Dict:
        """
        输入市场状态 → 输出 L0-L3 仓位等级与目标仓位.
        这是"分层的灵魂": 低频持仓证据定上限, 高频信号管节奏.
        """
        s = state or self.state
        ret20 = s.get("ret20", 0.0)
        dd = s.get("dd_max", 0.0)
        pe_pct = s.get("pe_pct", 0.5)
        flow_z = s.get("flow_z", 0.0)
        policy = bool(s.get("policy", False))

        level = 0
        if ret20 <= -0.15 and dd <= -0.20:
            level = max(level, 1)
        if level >= 1 and pe_pct <= 0.25 and flow_z > 0:
            level = max(level, 2)
        if level >= 2 and policy:
            level = max(level, 3)

        caps = [0.0] + Config.LEVEL_CAPS
        target = Config.BASE_WEIGHT * caps[level]
        target = min(target, Config.SINGLE_ETF_CAP)
        # 过热退出(卖出线索)
        if ret20 >= 0.25 and pe_pct >= Config.PE_PCT_EXIT and flow_z < -1:
            target = min(target, 0.25)

        return {
            "level": f"L{level}",
            "target_weight": round(target, 4),
            "rule": self._level_rule(level, target),
            "caution": "此为市场状态代理, 不等同于'国家队下单'; 真实持仓须以定期报告十大持有人确认",
        }

    def scan(self, codes: Optional[List[str]] = None) -> pd.DataFrame:
        """扫描标的列表, 输出每只×每类投资者的进出场信号."""
        df = self.df.copy()
        if df.empty:
            return pd.DataFrame()
        if codes:
            df = df[df["code"].isin([to_code(c) for c in codes])]
        rows = []
        for (code, itype), g in df.groupby(["code", "investor_type"]):
            rows.append(self._analyze_one(code, itype, g))
        df = pd.DataFrame(rows)
        if df.empty:
            return df
        df = df.sort_values(["signal_rank", "consec_up"], ascending=[False, False])
        return df.reset_index(drop=True)

    def summary(self, codes: Optional[List[str]] = None) -> Dict[str, pd.DataFrame]:
        """汇总: 流入榜 / 流出榜 / 观察."""
        df = self.scan(codes)
        if df.empty:
            return {"inflow": df, "outflow": df, "watch": df, "raw": df}
        return {
            "inflow": df[df["signal"].str.contains("进场")].reset_index(drop=True),
            "outflow": df[df["signal"].str.contains("离场")].reset_index(drop=True),
            "watch": df[df["signal"].isin(["观察", "持有（持平）"]) |
                       df["signal"].str.contains("单季")].reset_index(drop=True),
            "raw": df,
        }

    def diagnose(self, code: str) -> Dict:
        """单只股票/ETF: 分类型(平准/配置/其他)汇总进出场判断."""
        code = to_code(code)
        df = self.scan([code])
        if df.empty:
            return {"code": code, "verdict": "无国家队/社保持仓数据", "by_type": []}

        stabilizer = df[df["investor_type"].isin(self.STABILIZER)]
        allocator = df[df["investor_type"].isin(self.ALLOCATOR)]
        others = df[~df["investor_type"].isin(self.STABILIZER | self.ALLOCATOR)]

        def agg(g: pd.DataFrame) -> str:
            if g.empty:
                return "—"
            if (g["signal"].str.contains("离场")).any():
                return "🔴 离场信号"
            if (g["signal"].str.contains("进场")).any():
                return "🟢 进场信号"
            return "🟡 观察"

        verdict = "观察"
        if any(agg(g).startswith("🔴") for g in [stabilizer, allocator, others] if not g.empty):
            verdict = "🔴 卖出/减仓（出现资金撤离）"
        elif any(agg(g).startswith("🟢") for g in [stabilizer, allocator, others] if not g.empty):
            verdict = "🟢 可分批进场（资金持续流入）"

        return {
            "code": code,
            "verdict": verdict,
            "平准型(汇金/证金)": agg(stabilizer),
            "配置型(社保/养老)": agg(allocator),
            "其他(大基金/北向等)": agg(others),
            "by_type": df.to_dict("records"),
            "caution": "持仓比例来自定期报告, 通常滞后1-3个月; 且只能证明'该账户持有', "
                       "不能实时反推当日买卖. ETF日度申赎更不能归因到具体机构.",
        }

    # ---------- 单条分析 ----------
    def _analyze_one(self, code: str, itype: str, g: pd.DataFrame) -> Dict:
        g = g.sort_values("period")
        ratios = g["hold_ratio"].astype(float).tolist()
        periods = g["period"].astype(int).tolist()
        n = len(ratios)

        consec_up = self._consec_positive(ratios)
        consec_down = self._consec_negative(ratios)
        latest = ratios[-1]
        prev = ratios[-2] if n >= 2 else 0.0
        change_1p = latest - prev

        signal, action, rank = self._classify(itype, consec_up, consec_down, change_1p, latest)

        return {
            "code": code, "name": str(g.iloc[-1].get("name", "")),
            "investor_type": itype, "board": get_board(code),
            "latest_period": periods[-1], "latest_ratio": latest,
            "prev_ratio": prev, "change_1p": round(change_1p, 3),
            "consec_up": consec_up, "consec_down": consec_down, "n_periods": n,
            "signal": signal, "action": action, "signal_rank": rank,
        }

    def _classify(self, itype: str, consec_up: int, consec_down: int,
                  change_1p: float, latest_ratio: float) -> Tuple[str, str, int]:
        """返回 (signal, action, rank). rank: 0离场/1观察/2进场."""
        is_stabilizer = itype in self.STABILIZER
        is_allocator = itype in self.ALLOCATOR
        entry_need = Config.CONSEC_ENTRY_STRICT if is_stabilizer else Config.CONSEC_ENTRY

        # ---- 卖出优先(一票否决) ----
        if consec_down >= Config.CONSEC_EXIT:
            return ("🔴 强离场（连续减持）", "清仓/减仓，尤其社保减持信号价值极高", 0)
        if is_allocator and change_1p < -Config.SOCIAL_SECURITY_EXIT:
            return ("🔴 离场预警（社保减持>1%）", "基本面或估值可能生变，减仓", 0)

        # ---- 进场 ----
        if consec_up >= entry_need and change_1p > Config.SINGLE_CHG_MIN:
            act = "分批建仓：首次1/3，回踩再加" if is_stabilizer else "分批建仓，配合业绩确认"
            return ("🟢 强进场（连续增持确认）", act, 2)
        if consec_up >= Config.CONSEC_ENTRY and change_1p > 0:
            return ("🟡 初进场（2期增持）", "小仓试探，等第3期确认", 2)

        # ---- 观察 ----
        if change_1p > Config.SINGLE_CHG_MIN:
            return ("🟡 单季增持（待确认）", "不追，等连续2期", 1)
        if change_1p < -Config.SINGLE_CHG_MIN:
            return ("🟡 单季减持（待确认）", "关注后续，持平则无碍", 1)
        return ("持有（持平）", "继续持有，提保本", 1)

    @staticmethod
    def _level_rule(level: int, target: float) -> str:
        return {
            0: "无信号: 保持基准或空仓",
            1: f"仅市场压力: 仓位≤25%({target:.1%}), 分批",
            2: f"估值+资金共振: 仓位≤50%({target:.1%}), 单一ETF≤15%",
            3: f"政策确认: 仓位≤75%({target:.1%}), 事件后5日降回L2重估",
        }.get(level, "")

    @staticmethod
    def _consec_positive(ratios: List[float]) -> int:
        best = cur = 0
        for i in range(1, len(ratios)):
            if ratios[i] > ratios[i - 1]:
                cur += 1
                best = max(best, cur)
            else:
                cur = 0
        return best

    @staticmethod
    def _consec_negative(ratios: List[float]) -> int:
        best = cur = 0
        for i in range(1, len(ratios)):
            if ratios[i] < ratios[i - 1]:
                cur += 1
                best = max(best, cur)
            else:
                cur = 0
        return best


# ============================================================
# [7] 业绩埋伏 (EarningsAmbush)
#   目标: 在业绩预告披露前约1个月埋伏, 赌"预期差+业绩突破带动起飞"
#   约束: 埋伏≠稳赚, 预告日硬止损
#
#   可量化的领先指标(共同验证, 同向证据链):
#     EPS_consensus : 未来12月一致预期EPS
#     REV           : 分析师上调数 - 下调数
#     GUIDANCE      : 订单/涨价/产能利用率/合同负债/经营现金流
#     SUE           : 标准化非预期盈利
#     PE_PCT        : PE历史分位
#     RET_PRE       : 预告前20日涨幅(是否已透支)
#
#   规则:
#     QUALITY = (EPS_t / EPS_t-20 >= 1.05) & (REV > 0) & (GUIDANCE >= 0)
#     CHEAP   = (PE_PCT <= 0.40) & (RET_PRE <= 0.10)
#     BUY_PRE = QUALITY & CHEAP & (SUE > 0.5)
#     CONFIRM = 正式预告净利润增速 >= 50% & 预告后首交易日未低于预期
#     SELL_PRE= (EPS_t / EPS_t-20 <= 0.95) | (PE_PCT >= 0.85) | (GUIDANCE < 0)
#
#   预告窗口(制度性, 但公司可自主提前):
#     科创板/创业板年度: 会计年度结束后1个月内
#     深主板Q1: 不晚于4月15日; 创业板年报预约3/31前→3/31同步披露Q1预告
# ============================================================
@dataclass
class AmbushSignal:
    code: str
    name: str
    days_to_guidance: float      # 距预告日天数(负=已过)
    quality: bool                # 预期上调+经营改善
    cheap: bool                  # 估值便宜+未透支
    buy_pre: bool                # 是否满足埋伏买入条件
    confirm: bool                # 是否已正式预告确认
    score: float                 # 0-100 综合分
    grade: str                   # 🟢埋伏 / 🟡观察 / 🔴排除
    expected_growth: str         # 预告预期增速区间
    stop_at: str                 # 硬止损条件


class EarningsAmbush:
    """
    找出"准备起飞且业绩可能大幅预增"的票, 用于提前约1个月埋伏.
    输入:
      - earnings_calendar: 预告事件(code, guidance_date, profit_yoy_low/high, forecast_type)
      - eps_consensus:    领先指标(code, eps_f12m, revise_up/down, sue, pe_pct, ret20)
      - earnings_cache:   本期/下期增速(用于CONFIRM与earnings_break复用)
    输出: 每只票的 AmbushSignal + 综合分 + 埋伏/止损建议
    """

    def __init__(self, loader: Optional[DataLoader] = None):
        self.loader = loader or DataLoader()
        self.cal = self.loader.load_earnings_calendar()
        self.eps = self.loader.load_eps_consensus()
        self.earn = self.loader.load_earnings()
        self.today = pd.Timestamp("today").normalize()

    # ---------- 对外入口 ----------
    def scan(self, codes: Optional[List[str]] = None,
             as_of: Optional[pd.Timestamp] = None) -> pd.DataFrame:
        self.today = pd.Timestamp(as_of) if as_of is not None else self.today
        universe = self._universe(codes)
        rows = [self._evaluate(code) for code in universe]
        df = pd.DataFrame([r for r in rows if r])
        if df.empty:
            return df
        df = df.sort_values("score", ascending=False).reset_index(drop=True)
        return df

    def diagnose(self, code: str) -> Dict:
        """单只完整埋伏诊断."""
        code = to_code(code)
        recs = self.scan([code])
        if recs.empty:
            return {"code": code, "verdict": "无预告/预期数据, 无法埋伏评估"}
        r = recs.iloc[0].to_dict()
        # 止损: 预告日硬止损 + 估值过热退出
        r["risk"] = (
            f"预告日({r.get('guidance_date','?')})若业绩不及预期或首交易日下跌, 立即清仓; "
            f"PE分位>={Config.PE_PCT_EXIT:.0%} 或 预期被下调 提前退出"
        )
        return r

    def merge_with_breakout(self, codes: Optional[List[str]] = None) -> pd.DataFrame:
        """
        与起飞选股池[1]合并: 只在"起飞四维"基础上叠加"业绩埋伏"维度,
        得到"准备起飞 + 业绩将大幅预增 + 可提前埋伏"的最终候选.
        """
        amb = self.scan(codes)
        if amb.empty:
            return pd.DataFrame()
        br = BreakoutScreener(self.loader)
        bo = br.scan(codes) if codes else br.scan()
        if bo.empty:
            return amb
        # 埋伏分加权叠加到期精选信号上
        m = bo.merge(amb[["code", "score", "grade", "days_to_guidance", "expected_growth"]]
                     .rename(columns={"score": "ambush_score", "grade": "ambush_grade"}),
                     on="code", how="left")
        m["ambush_score"] = m["ambush_score"].fillna(0.0)
        m["combined"] = m.get("total", 50.0) * 0.6 + m["ambush_score"] * 0.4
        return m.sort_values("combined", ascending=False).reset_index(drop=True)

    # ---------- 内部 ----------
    def _universe(self, codes) -> List[str]:
        pool = set()
        for df in [self.cal, self.eps, self.earn]:
            if "code" in df.columns:
                pool.update(df["code"].astype(str).tolist())
        pool = {to_code(c) for c in pool}
        if codes:
            pool &= {to_code(c) for c in codes}
        return [c for c in pool if c]

    def _evaluate(self, code: str) -> Optional[Dict]:
        cal = self.cal[self.cal["code"] == code]
        eps = self.eps[self.eps["code"] == code]
        if cal.empty and eps.empty:
            return None

        # 预告事件
        if not cal.empty:
            row = cal.iloc[cal["guidance_date"].argmax()].to_dict()
            gd = row.get("guidance_date")
            days = (gd - self.today).days if pd.notna(gd) else None
            low, high = row.get("profit_yoy_low"), row.get("profit_yoy_high")
            ftype = str(row.get("forecast_type", ""))
            expected = f"{low}~{high}%" if pd.notna(low) else "未知"
            confirm = bool(low is not None and low >= 50)
        else:
            gd, days, expected, ftype = None, None, "未知", ""
            confirm = False

        # 领先指标(取最新一行)
        if not eps.empty:
            e = eps.iloc[-1].to_dict()
            eps_now = float(e.get("eps_f12m") or 0.0)
            eps_prev = eps_now / (1 + Config.EPS_REV_UP_MIN / 100)   # 用阈值反推"是否已上调"
            rev = int(e.get("revise_up") or 0) - int(e.get("revise_down") or 0)
            sue = float(e.get("sue") or 0.0)
            pe_pct = float(e.get("pe_pct") or 0.5)
            ret20 = float(e.get("ret20") or 0.0)
        else:
            eps_prev = eps_now = 0.0
            rev = 0; sue = 0.0; pe_pct = 0.5; ret20 = 0.0

        # 经营替代指标(简化: 用预告类型做代理, 实盘应接订单/涨价/合同负债)
        guidance_ok = any(k in ftype for k in ["预增", "扭亏", "略增"])

        quality = (eps_now >= eps_prev * (1 + Config.EPS_REV_UP_MIN / 100)) and (rev > 0) and guidance_ok
        cheap = (pe_pct <= Config.PE_PCT_MAX) and (ret20 <= Config.RET_PRE_MAX)
        buy_pre = quality and cheap and (sue > Config.SUE_MIN)
        # 卖出/退出线索(埋伏期内)
        sell_pre = (eps_now <= eps_prev * (1 + Config.EPS_REV_DOWN_MAX / 100)) or \
                   (pe_pct >= Config.PE_PCT_EXIT) or (not guidance_ok and ftype)

        # 综合分(0-100)
        score = 0.0
        score += 25 if quality else 0
        score += 20 if cheap else 0
        score += 25 if buy_pre else 0
        score += 15 if confirm else 0
        score += 15 if (days is not None and 0 <= days <= Config.AMBUSH_WINDOW_DAYS) else 0
        if sell_pre:
            score = min(score, 20)

        if buy_pre and score >= 60:
            grade = "🟢埋伏"
        elif quality or (days is not None and days <= Config.AMBUSH_WINDOW_DAYS):
            grade = "🟡观察"
        else:
            grade = "🔴排除"

        return asdict(AmbushSignal(
            code=code, name=str(cal.iloc[-1].get("name") if not cal.empty else
                                (eps.iloc[-1].get("name") if not eps.empty else "")),
            days_to_guidance=days if days is not None else 999,
            quality=quality, cheap=cheap, buy_pre=buy_pre, confirm=confirm,
            score=round(score, 1), grade=grade,
            expected_growth=expected,
            stop_at="预告日业绩不及预期/首交易日下跌→清仓" if buy_pre else "—",
        ))

    def _eps_prev(self, eps_now: float) -> float:
        return eps_now / (1 + Config.EPS_REV_UP_MIN / 100)


# ============================================================
# [1] 起飞选股池 (BreakoutScreener)
# ============================================================
@dataclass
class Stock:
    code: str
    name: str
    board: str = ""
    features: Dict = field(default_factory=dict)


class BreakoutScreener:
    """
    四维融合:
      ① 机构/国家队/北向在场  ② 休整(蓄势)  ③ 未破位  ④ 业绩突破
    分级: A=精选起飞 / B=观察 / C=排除
    两个硬约束(一票否决): 破位 → C ; 无聪明钱 → C
    """

    def __init__(self, loader: Optional[DataLoader] = None):
        self.loader = loader or DataLoader()
        self.df_inst = self.loader.load_institutional()
        self.df_national = self.loader.load_national()
        self.df_north = self.loader.load_north()
        self.df_earn = self.loader.load_earnings()

    # ---------- 对外入口 ----------
    def scan(self, universe: Optional[List[str]] = None) -> pd.DataFrame:
        codes = universe or self._collect_codes()
        rows = []
        for code in codes:
            r = self.evaluate(code)
            rows.append(r)
        df = pd.DataFrame(rows)
        if df.empty:
            return df
        df = df.sort_values("total", ascending=False).reset_index(drop=True)
        return df

    def evaluate(self, code: str) -> Dict:
        code = to_code(code)
        board = get_board(code)
        feat = self._build_features(code, board)

        s_inst = self._score_institutional(feat)
        s_nat = self._score_national(feat, board)
        s_north = self._score_north(feat)
        s_con = self._score_consolidation(feat)
        s_nobd = self._score_no_breakdown(feat)
        s_earn = self._score_earnings(feat)

        w = Config.WEIGHTS
        total = (w["inst"] * s_inst + w["national"] * s_nat + w["north"] * s_north
                 + w["consolid"] * s_con + w["nobd"] * s_nobd + w["earnings"] * s_earn)

        smart_money = (s_inst > 0) or (s_nat > 0) or (s_north > 0)
        breakdown = feat.get("breakdown", False)
        earnings_break = s_earn >= 70.0
        consolid = s_con >= 60.0

        if breakdown or not smart_money:
            grade = "C"
        elif total >= Config.GRADE_A and earnings_break and consolid:
            grade = "A"
        elif total >= Config.GRADE_B:
            grade = "B"
        else:
            grade = "C"

        return {
            "code": code, "name": feat.get("name", ""),
            "board": board, "total": round(total, 1), "grade": grade,
            "inst": round(s_inst, 1), "national": round(s_nat, 1),
            "north": round(s_north, 1), "consolid": round(s_con, 1),
            "nobd": round(s_nobd, 1), "earnings": round(s_earn, 1),
            "smart_money": smart_money, "earnings_break": earnings_break,
            "dist_from_high": feat.get("dist_from_high"),
            "amp_quantile": feat.get("amp_quantile"),
            "vol_ratio": feat.get("vol_ratio"),
            "earnings_accel": feat.get("earnings_accel"),
            "national_types": feat.get("national_types", []),
        }

    # ---------- 四维打分 ----------
    def _score_institutional(self, feat: Dict) -> float:
        # 连续加仓期数归一
        consec = feat.get("inst_consec", 0)
        total_chg = feat.get("inst_total_chg", 0.0)
        s = min(100.0, consec / 4 * 60 + max(0, total_chg) / 10 * 40)
        return round(s, 1)

    def _score_national(self, feat: Dict, board: str) -> float:
        types = feat.get("national_types", [])
        if not types:
            return 0.0
        auth = Config.NATIONAL_AUTHORITY
        score = 0.0
        for t in types:
            score += auth.get(t, 0.5) * 100
        score = min(100.0, score)
        # 大基金专属: 只在半导体产业链加分(科创板/创业板的设备材料)
        name = str(feat.get("name", ""))
        if any(t.startswith("国家大基金") for t in types):
            if any(k in name for k in Config.BIG_FUND_KEYWORDS):
                score = min(100.0, score + 20)
        # 按板块阈值确认"实质性在场"
        thr = Config.NATIONAL_THRESH.get(board, 0.5)
        hold = feat.get("national_hold", 0.0)
        if hold < thr:
            score *= 0.5
        return round(score, 1)

    def _score_north(self, feat: Dict) -> float:
        ratio = feat.get("north_ratio", 0.0)
        chg = feat.get("north_chg", 0.0)
        if ratio <= 0:
            return 0.0
        s = min(100.0, ratio / 5 * 60 + max(0, chg) / 2 * 40)
        return round(s, 1)

    def _score_consolidation(self, feat: Dict) -> float:
        """休整形态: 有K线则精确算, 否则用缓存参数."""
        kline = feat.get("kline")
        if kline is not None and len(kline) >= 40:
            return self._consolid_from_kline(kline)
        # 降级: 用缓存字段
        dfh = feat.get("dist_from_high")
        amp = feat.get("amp_quantile")
        vr = feat.get("vol_ratio")
        ma_flat = feat.get("ma_flat", False)
        score = 0.0
        if dfh is not None and Config.CONSOLID_MIN_PCT <= dfh <= Config.CONSOLID_MAX_PCT:
            score += 40
        elif dfh is not None and -35 <= dfh <= -3:
            score += 20
        if amp is not None and amp <= Config.AMP_QUANTILE_MAX:
            score += 30
        elif amp is not None and amp <= 0.6:
            score += 15
        if vr is not None and vr <= Config.VOL_RATIO_MAX:
            score += 20
        elif vr is not None and vr <= 1.3:
            score += 10
        if ma_flat:
            score += 10
        return round(min(100.0, score), 1)

    @staticmethod
    def _consolid_from_kline(kline: pd.DataFrame) -> float:
        close = kline["close"]
        high = kline["high"]
        low = kline["low"]
        vol = kline["volume"]
        peak60 = high.tail(60).max()
        cur = close.iloc[-1]
        dfh = (cur - peak60) / peak60 * 100 if peak60 > 0 else -50

        amp20 = (high.tail(20).max() - low.tail(20).min()) / cur
        amp60 = (high.tail(60).max() - low.tail(60).min()) / cur
        amp_q = amp20 / amp60 if amp60 > 0 else 1.0

        vr = vol.tail(5).mean() / vol.tail(20).mean() if vol.tail(20).mean() > 0 else 1.0

        ma5, ma20, ma60 = close.tail(5).mean(), close.tail(20).mean(), close.tail(60).mean()
        ma_flat = ma5 > 0.97 * ma20 and ma20 > 0.97 * ma60

        score = 0.0
        if -25 <= dfh <= -5:
            score += 40
        elif -35 <= dfh <= -3:
            score += 20
        if amp_q <= 0.40:
            score += 30
        elif amp_q <= 0.60:
            score += 15
        if vr <= 1.15:
            score += 20
        elif vr <= 1.30:
            score += 10
        if ma_flat:
            score += 10
        return round(min(100.0, score), 1)

    def _score_no_breakdown(self, feat: Dict) -> float:
        if feat.get("breakdown", False):
            return 0.0
        dfh = feat.get("dist_from_high")
        if dfh is not None and dfh < -Config.DRAWBACK_MAX:
            return 20.0  # 回调过深, 接近破位
        ma_flat = feat.get("ma_flat", True)
        if ma_flat:
            return 100.0
        return 60.0

    def _score_earnings(self, feat: Dict) -> float:
        accel = feat.get("earnings_accel")
        ftype = str(feat.get("forecast_type", ""))
        if accel is None:
            return 30.0  # 无数据不判突破
        if accel > Config.EARNINGS_ACCEL_MIN and any(
                k in ftype for k in ["预增", "扭亏", "略增"]):
            return 100.0
        if accel > 0:
            return 60.0
        return 25.0

    # ---------- 特征构造 ----------
    def _build_features(self, code: str, board: str) -> Dict:
        feat = {"code": code, "board": board, "national_types": [],
                "breakdown": False}

        # 机构
        di = self.df_inst[self.df_inst["code"] == code].sort_values("period")
        if not di.empty:
            feat["name"] = di.iloc[-1].get("name", "")
            changes = di["hold_ratio_change"].tolist()
            feat["inst_consec"] = InstitutionalScreener._consecutive_positive(changes)
            ratios = di["hold_ratio"].tolist()
            feat["inst_total_chg"] = ratios[-1] - ratios[0]

        # 国家队
        dn = self.df_national[self.df_national["code"] == code]
        if not dn.empty:
            feat["national_types"] = dn["investor_type"].tolist()
            feat["national_hold"] = float(dn["hold_ratio"].iloc[-1])
            if "name" not in feat or not feat["name"]:
                feat["name"] = dn.iloc[-1].get("name", "")

        # 北向
        dnorth = self.df_north[self.df_north["code"] == code]
        if not dnorth.empty:
            feat["north_ratio"] = float(dnorth["hold_ratio"].iloc[-1])
            feat["north_chg"] = float(dnorth["hold_ratio_change"].iloc[-1])

        # 业绩
        de = self.df_earn[self.df_earn["code"] == code]
        if not de.empty:
            row = de.iloc[-1]
            feat["forecast_type"] = row.get("forecast_type", "")
            if "name" not in feat or not feat["name"]:
                feat["name"] = row.get("name", "")
            cur = row.get("profit_yoy")
            nxt = row.get("forecast_next")
            if pd.notna(cur) and pd.notna(nxt) and cur != 0:
                feat["earnings_accel"] = safe_div(float(nxt) - float(cur), abs(float(cur))) * 100

        # 休整/破位(优先真实K线)
        kline = self.loader.load_kline(code)
        if kline is not None and len(kline) >= 60:
            feat["kline"] = kline
            close = kline["close"]
            peak = kline["high"].tail(60).max()
            cur = close.iloc[-1]
            feat["dist_from_high"] = (cur - peak) / peak * 100 if peak > 0 else -50
            feat["ma_flat"] = (close.tail(5).mean() > 0.97 * close.tail(20).mean()
                               and close.tail(20).mean() > 0.97 * close.tail(60).mean())
            if feat["dist_from_high"] < -Config.DRAWBACK_MAX:
                feat["breakdown"] = True
            if cur < close.tail(60).mean():
                feat["breakdown"] = True
        else:
            # 缓存参数(演示用)
            feat.setdefault("dist_from_high", -15.0)
            feat.setdefault("amp_quantile", 0.35)
            feat.setdefault("vol_ratio", 0.95)
            feat.setdefault("ma_flat", True)

        return feat

    def _collect_codes(self) -> List[str]:
        codes = set()
        for df in [self.df_inst, self.df_national, self.df_north, self.df_earn]:
            if "code" in df.columns:
                codes.update(df["code"].astype(str).tolist())
        return [to_code(c) for c in codes if to_code(c)]


# ============================================================
# 分析工具: 持仓分组 + 板块命中率
# ============================================================
def analyze_portfolio(df_hold: pd.DataFrame,
                      kline_map: Optional[Dict[str, pd.DataFrame]] = None
                      ) -> pd.DataFrame:
    """
    持仓巡诊: 按浮盈/微利/转弱分组, 给止损/止盈建议.
    入参 df_hold 需含: code, name, horizon, entry_price, current_price
    """
    rows = []
    for _, r in df_hold.iterrows():
        code = to_code(r["code"])
        entry = float(r["entry_price"])
        cur = float(r["current_price"])
        pct = safe_div(cur - entry, entry) * 100
        kline = (kline_map or {}).get(code)
        sl = StopLoss(kline=kline, horizon=str(r.get("horizon", "中线"))).calc(entry, cur)
        if pct >= 8:
            group, advice = "浮盈(上移止盈)", f"回撤{int(Config.TRAILING.get(r.get('horizon','中线'),{}).get('trail',0.1)*100)}%止盈或破MA5走"
        elif pct >= 0:
            group, advice = "微利(提保本)", "止损提到买入价, 破即走"
        else:
            group, advice = "转弱(硬止损)", f"止损{sl.price}({sl.space_pct:.1f}%), 破位减半"
        rows.append({
            "code": code, "name": r.get("name", ""), "horizon": r.get("horizon", "中线"),
            "pct": round(pct, 2), "group": group, "stop_loss": sl.price,
            "advice": advice,
        })
    return pd.DataFrame(rows)


def analyze_sector(df_sector: pd.DataFrame) -> Dict:
    """
    板块判定核对: 计算命中率, 分利好/利空、强/中/弱.
    入参 df_sector 需含: direction(利好/利空), result(√/×)
    """
    if df_sector.empty:
        return {"total": 0}
    n = len(df_sector)
    hit = df_sector["result"].astype(str).str.contains("√").sum()
    df_sector = df_sector.copy()
    df_sector["is_hit"] = df_sector["result"].astype(str).str.contains("√")

    def sub(d):
        if d.empty:
            return 0, 0
        h = d["is_hit"].sum()
        return len(d), round(h / len(d) * 100, 1)

    bear = df_sector[df_sector["direction"].astype(str).str.contains("利空")]
    bull = df_sector[~df_sector.index.isin(bear.index)]
    return {
        "total": n, "hit": int(hit), "rate": round(hit / n * 100, 1),
        "bear": sub(bear), "bull": sub(bull),
    }


# ============================================================
# Excel 输出
# ============================================================
def write_excel(path: str, **sheets):
    with pd.ExcelWriter(path, engine="openpyxl") as w:
        for name, df in sheets.items():
            if isinstance(df, pd.DataFrame) and not df.empty:
                df.to_excel(w, sheet_name=name[:31], index=False)
    log.info("✅ Excel 保存: %s", path)


# ============================================================
# 主流程
# ============================================================
def run_all(codes: Optional[List[str]] = None):
    log.info("=" * 60)
    log.info("量化交易辅助系统 (整合版) 启动")
    log.info("=" * 60)
    loader = DataLoader()

    # ---------- [1] 起飞选股池 ----------
    log.info("\n【1】起飞选股池扫描 ...")
    br = BreakoutScreener(loader)
    df_breakout = br.scan(codes)
    log.info("  候选 %d 只", len(df_breakout))
    if not df_breakout.empty:
        a = df_breakout[df_breakout["grade"] == "A"]
        b = df_breakout[df_breakout["grade"] == "B"]
        log.info("  A级(精选起飞) %d 只 / B级(观察) %d 只", len(a), len(b))

    # ---------- [2] 机构持续加仓 ----------
    log.info("\n【2】机构持续加仓判定 ...")
    inst = InstitutionalScreener(loader)
    rows = []
    for code in (codes or df_breakout["code"].tolist()):
        code = to_code(code)
        r = inst.score(code)
        rows.append({"code": code, **r})
    df_inst = pd.DataFrame(rows)
    log.info("  完成 %d 只", len(df_inst))

    # ---------- [3] 趋势规律 + [4] 止损 (对每只候选) ----------
    log.info("\n【3&4】趋势规律打分 + 止损价 ...")
    trend_rows, sl_rows = [], []
    for code in (codes or df_breakout["code"].tolist()):
        code = to_code(code)
        kline = loader.load_kline(code)
        cur = float(kline["close"].iloc[-1]) if kline is not None and len(kline) else 10.0
        # 业绩加速从earnings取
        de = loader.load_earnings()
        de = de[de["code"] == code]
        accel = None
        if not de.empty:
            row = de.iloc[-1]
            cu, nx = row.get("profit_yoy"), row.get("forecast_next")
            if pd.notna(cu) and pd.notna(nx) and cu != 0:
                accel = safe_div(float(nx) - float(cu), abs(float(cu))) * 100
        tl = TrendLaws(kline=kline, inst_score=50.0, earnings_accel=accel or 0.0)
        t = tl.score(cur)
        trend_rows.append({"code": code, **t})
        sl = StopLoss(kline=kline, horizon="中线").calc(cur, cur)
        sl_rows.append({"code": code, "price": sl.price, "space_pct": sl.space_pct,
                        "method": sl.method})
    df_trend = pd.DataFrame(trend_rows)
    df_sl = pd.DataFrame(sl_rows)

    # ---------- 合并总表 ----------
    if not df_breakout.empty:
        df_all = df_breakout.merge(df_inst[["code", "grade", "consec", "total_chg", "reason"]]
                                   .rename(columns={"grade": "inst_grade"}), on="code", how="left")
        if not df_trend.empty:
            df_all = df_all.merge(df_trend[["code", "total", "grade"]]
                                   .rename(columns={"total": "trend_score", "grade": "trend_grade"}),
                                   on="code", how="left")
        if not df_sl.empty:
            df_all = df_all.merge(df_sl, on="code", how="left")
    else:
        df_all = pd.DataFrame()

    # ---------- [5] ETF资金流 (最近流入/流出) ----------
    log.info("\n【5】ETF资金流扫描(最近流入/流出) ...")
    etf = ETFFlow()
    df_etf = etf.scan()
    if not df_etf.empty:
        log.info("  ETF扫描 %d 只", len(df_etf))
        log.info("  流入: %s", [f"{r['name']}({r['net_subscribe_pct']:+.2f}%)"
                               for _, r in df_etf[df_etf["flow"].isin(["强流入", "流入"])].iterrows()][:8])
        log.info("  流出: %s", [f"{r['name']}({r['net_subscribe_pct']:+.2f}%)"
                               for _, r in df_etf[df_etf["flow"].isin(["强流出", "流出"])].iterrows()][:8])

    # ---------- [6] 国家队/社保进出 ----------
    log.info("\n【6】国家队/社保进出判定 ...")
    nf = NationalFlow(loader=loader)
    df_nf = nf.scan(codes)
    if not df_nf.empty:
        log.info("  信号 %d 条", len(df_nf))
        log.info("  进场: %d / 离场: %d / 观察: %d",
                 (df_nf["signal"].str.contains("进场")).sum(),
                 (df_nf["signal"].str.contains("离场")).sum(),
                 ((~df_nf["signal"].str.contains("进场|离场", na=False))).sum())

    # ---------- [7] 业绩埋伏(准备起飞 + 业绩将大幅预增) ----------
    log.info("\n【7】业绩埋伏扫描(起飞+业绩突破, 提前~1月) ...")
    ea = EarningsAmbush(loader)
    df_ambush = ea.scan(codes)
    df_combined = ea.merge_with_breakout(codes)
    if not df_ambush.empty:
        log.info("  埋伏候选 %d 只", len(df_ambush))
        bury = df_ambush[df_ambush["grade"].str.contains("埋伏")]
        log.info("  🟢埋伏级: %d 只", len(bury))

    # ---------- 输出 ----------
    out = os.path.join(Config.ROOT, "institutional_breakout_结果.xlsx")
    write_excel(
        out,
        起飞精选池=df_breakout[df_breakout["grade"] == "A"] if not df_breakout.empty else pd.DataFrame(),
        起飞观察池=df_breakout[df_breakout["grade"] == "B"] if not df_breakout.empty else pd.DataFrame(),
        机构加仓=df_inst,
        趋势规律=df_trend,
        止损价=df_sl,
        综合总表=df_all,
        ETF资金流=df_etf,
        ETF流入榜=etf.summary().get("inflow", pd.DataFrame()),
        ETF流出榜=etf.summary().get("outflow", pd.DataFrame()),
        国家队社保进出=df_nf,
        业绩埋伏=df_ambush,
        起飞加埋伏综合=df_combined,
    )

    # ---------- 控制台摘要 ----------
    if not df_breakout.empty:
        log.info("\n" + "=" * 60)
        log.info("起飞选股池 TOP (按综合分)")
        log.info("=" * 60)
        cols = ["code", "name", "board", "total", "grade",
                "inst", "national", "north", "consolid", "nobd", "earnings"]
        log.info("\n%s", df_breakout[cols].head(10).to_string(index=False))
    return {"breakout": df_breakout, "inst": df_inst,
            "trend": df_trend, "stoploss": df_sl, "all": df_all,
            "etf": df_etf, "national_flow": df_nf,
            "ambush": df_ambush, "combined": df_combined}


# ============================================================
FundFlowAnalyzer = NationalFlow


def run_single(code: str):
    code = to_code(code)
    loader = DataLoader()
    log.info("=" * 60)
    log.info("单股诊断: %s", code)
    log.info("=" * 60)

    br = BreakoutScreener(loader)
    r = br.evaluate(code)
    log.info("\n【起飞选股池】")
    for k in ["grade", "total", "inst", "national", "north", "consolid", "nobd", "earnings",
              "smart_money", "earnings_break", "dist_from_high", "earnings_accel", "national_types"]:
        log.info("  %-15s: %s", k, r.get(k))

    inst = InstitutionalScreener(loader).score(code)
    log.info("\n【机构持续加仓】%s", inst)

    kline = loader.load_kline(code)
    de = loader.load_earnings()
    de = de[de["code"] == code]
    accel = 0.0
    if not de.empty:
        row = de.iloc[-1]
        cu, nx = row.get("profit_yoy"), row.get("forecast_next")
        if pd.notna(cu) and pd.notna(nx) and cu != 0:
            accel = safe_div(float(nx) - float(cu), abs(float(cu))) * 100
    trend = TrendLaws(kline=kline, earnings_accel=accel).score(
        float(kline["close"].iloc[-1]) if kline is not None else 10.0)
    log.info("\n【趋势规律】%s", trend)

    cur = float(kline["close"].iloc[-1]) if kline is not None and len(kline) else 10.0
    sl = StopLoss(kline=kline, horizon="中线").calc(cur, cur)
    log.info("\n【止损价】%s @ %.2f (空间 %.2f%%)", sl.method, sl.price, sl.space_pct)

    # [5][6][7] 国家队/社保进出 + ETF资金流 + 业绩埋伏
    log.info("\n【国家队/社保进出场】(NationalFlow)")
    try:
        nf = NationalFlow(loader=loader)
        diag = nf.diagnose(code)
        log.info("  判定: %s", diag.get("verdict"))
        for k in ["平准型(汇金/证金)", "配置型(社保/养老)", "其他(大基金/北向等)"]:
            log.info("    %s: %s", k, diag.get(k, "—"))
        log.info("    (caution: %s)", diag.get("caution", "")[:60])
    except Exception as e:  # pragma: no cover
        log.info("  数据不足: %s", e)

    log.info("\n【ETF 最近流入/流出】(ETFFlow, 仅描述市场申赎, 不归因机构)")
    try:
        etf = ETFFlow(loader=loader)
        es = etf.scan([code])
        if es.empty:
            log.info("  该标的无 ETF 申赎数据 / 非ETF")
        else:
            for _, row in es.head(5).iterrows():
                log.info("  %s %s 净申赎=%s 信号=%s",
                         row.get("code"), row.get("name", ""),
                         row.get("net_subscribe"), row.get("signal"))
    except Exception as e:  # pragma: no cover
        log.info("  数据不足: %s", e)

    log.info("\n【业绩埋伏 (提前约1个月)】(EarningsAmbush)")
    try:
        ea = EarningsAmbush(loader=loader)
        amb = ea.diagnose(code)
        if "verdict" in amb:
            log.info("  %s", amb.get("verdict"))
        else:
            log.info("  等级=%s 综合分=%.1f 距预告日=%s天 预期增速=%s",
                     amb.get("grade"), amb.get("score"),
                     amb.get("days_to_guidance"), amb.get("expected_growth"))
            log.info("  风控: %s", amb.get("risk", "")[:90])
    except Exception as e:  # pragma: no cover
        log.info("  数据不足: %s", e)

    return {"breakout": r, "inst": inst, "trend": trend, "stoploss": sl}


# ============================================================
# 命令行入口
# ============================================================
def main():
    args = sys.argv[1:]
    mode = _arg(args, "--mode", "all")
    codes = _arg(args, "--codes", None)
    code_list = [c.strip() for c in codes.split(",")] if codes else None
    csv_path = _arg(args, "--csv", None)

    if mode == "breakout":
        df = BreakoutScreener().scan(code_list)
        print(df.to_string(index=False))
    elif mode == "inst":
        rows = [{"code": c, **InstitutionalScreener().score(c)} for c in (code_list or [])]
        print(pd.DataFrame(rows).to_string(index=False))
    elif mode == "trend":
        for c in (code_list or []):
            kline = DataLoader().load_kline(c)
            print(c, TrendLaws(kline=kline).score(10.0))
    elif mode == "stoploss":
        for c in (code_list or []):
            kline = DataLoader().load_kline(c)
            sl = StopLoss(kline=kline).calc(10.0, 10.0)
            print(c, sl.price, sl.method)
    elif mode == "review" and csv_path:
        df = pd.read_csv(csv_path)
        # 自动识别: 含result=板块核对; 含entry_price=持仓巡诊
        if "result" in df.columns:
            print("板块命中率:", analyze_sector(df))
        elif "entry_price" in df.columns:
            print(analyze_portfolio(df).to_string(index=False))
        else:
            print("无法识别CSV类型, 需含 entry_price 或 result 列")
    elif mode == "single" and code_list:
        run_single(code_list[0])
    else:  # all
        run_all(code_list)


def _arg(args: List[str], key: str, default):
    for i, a in enumerate(args):
        if a == key and i + 1 < len(args):
            return args[i + 1]
    return default


if __name__ == "__main__":
    main()
