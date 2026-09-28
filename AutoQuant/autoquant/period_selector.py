# -*- coding: utf-8 -*-
"""多周期选股模块。

移植自 StockAnalysis 项目的 StockCheckPipeline（13 项检查漏斗 + 四周期参数预设）
与 MarketAdaptiveStrategy（大盘感知自适应），并遵循"熊市不做长线、但短线/超短线
可抢反弹"的交易准则。

用法::

    from autoquant.data import DataFeed
    from autoquant.period_selector import PeriodSelector

    feed = DataFeed(source='csv', data_dir='data')
    selector = PeriodSelector(feed)
    report = selector.select('short', top_n=10)
    for r in report.results:
        print(r.symbol, r.strength, r.advice)
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence

import numpy as np
import pandas as pd

# ---------------------------------------------------------------------------
# 大盘趋势常量
# ---------------------------------------------------------------------------
BULLISH = "BULLISH"
BEARISH = "BEARISH"
OSCILLATION = "OSCILLATION"

# 周期性行业关键词（对齐 StockAnalysis）
CYCLICAL_KEYWORDS = (
    "锂", "矿", "有色", "煤炭", "钢铁", "石化", "稀土",
    "铜", "铝", "钴", "镍", "黄金", "资源", "能源",
)

PERIOD_NAMES = {
    "ultra_short": "超短线",
    "short": "短线",
    "mid": "中线",
    "long": "长线",
}

# 触发类检查：属于"当日启动信号"（爆量/当日涨幅/突破上沿/开盘收复），
# 只作为强度加分与排序依据，不计入 min_pass_count 门槛；
# 门槛只统计形态类(setup)检查，避免牛市/非突破日永远选不出股票。
TRIGGER_CHECKS = {"量能", "涨幅达标", "远离上沿", "开盘收复"}


def _is_trigger_check(name: str, params: "PeriodParams") -> bool:
    """量能项仅 surge/breakout（当日爆量/放量）算触发；
    moderate（温和放量）/dryup（地量）是多日状态条件，归入 setup。"""
    if name == "量能":
        return params.volume_mode in ("surge", "breakout")
    return name in TRIGGER_CHECKS


# ---------------------------------------------------------------------------
# 周期参数预设
# ---------------------------------------------------------------------------
@dataclass
class PeriodParams:
    """单个周期的选股参数（对齐 StockCheckPipeline 四组预设）。"""

    key: str
    name: str
    convergence_threshold: float      # 粘合度阈值（%）
    use_ma60: bool                    # 粘合/多头是否纳入 MA60
    use_ma250: bool = False           # 多头链是否纳入 MA250（长线）
    duration_days: int = 10           # 粘合持续天数窗口
    duration_ratio: float = 0.8       # 窗口内达标比例
    volume_mode: str = "breakout"     # surge/breakout/moderate/dryup
    volume_ratio: float = 1.5         # 放量/爆量倍数
    min_change_pct: Optional[float] = None   # 当日最低涨幅（%）
    min_drawdown_pct: float = 20.0    # 距摆动高点最小回撤（%）
    lookback_days: int = 60           # 回望期
    min_pass_count: int = 6           # 最少通过项（仅统计 setup 形态项，触发项不计入）
    ma60_rising_days: int = 5         # MA60 上翘对比天数
    swing_left: int = 5               # 摆动高点左侧确认
    swing_right: int = 2              # 摆动高点右侧确认
    block_in_bear: bool = True        # 熊市是否拦截（超短/短为 False）


PRESET_PARAMS: Dict[str, PeriodParams] = {
    "ultra_short": PeriodParams(
        key="ultra_short", name="超短线",
        convergence_threshold=3.0, use_ma60=False,
        duration_days=5, volume_mode="surge", volume_ratio=2.5,
        min_change_pct=4.0, min_drawdown_pct=10.0,
        lookback_days=30, min_pass_count=4, block_in_bear=False,
    ),
    "short": PeriodParams(
        key="short", name="短线",
        convergence_threshold=3.0, use_ma60=True,
        duration_days=10, volume_mode="breakout", volume_ratio=1.5,
        min_change_pct=3.0, min_drawdown_pct=20.0,
        lookback_days=60, min_pass_count=5, block_in_bear=False,
    ),
    "mid": PeriodParams(
        key="mid", name="中线",
        convergence_threshold=2.5, use_ma60=True,
        duration_days=15, volume_mode="moderate",
        min_drawdown_pct=30.0,
        lookback_days=120, min_pass_count=5, ma60_rising_days=5,
    ),
    "long": PeriodParams(
        key="long", name="长线",
        convergence_threshold=2.0, use_ma60=True, use_ma250=True,
        duration_days=20, volume_mode="dryup",
        min_drawdown_pct=40.0,
        lookback_days=250, min_pass_count=6, ma60_rising_days=10,
    ),
}


def get_period_params(period: str) -> PeriodParams:
    if period not in PRESET_PARAMS:
        raise ValueError(
            f"未知周期: {period}，可选 {list(PRESET_PARAMS)}")
    return PRESET_PARAMS[period]


# ---------------------------------------------------------------------------
# 大盘自适应配置（对齐 MarketAdaptiveStrategy）
# ---------------------------------------------------------------------------
@dataclass
class AdaptiveProfile:
    direction: str
    strength: float
    score_threshold: float
    max_stock_count: int
    stop_loss: float
    take_profit: float
    lookback_mult: float
    convergence_mult: float
    drawdown_mult: float = 1.0     # 距高点回撤要求的大盘乘数
    force_empty: bool = False


def build_adaptive_profile(direction: str, strength: float) -> AdaptiveProfile:
    """根据大盘方向/强度生成自适应参数。"""
    if direction == BEARISH:
        if strength > 40:
            p = AdaptiveProfile(direction, strength, 55, 2, -0.03, 0.05, 1.5, 0.8, 1.0)
        else:
            p = AdaptiveProfile(direction, strength, 60, 2, -0.04, 0.07, 1.5, 0.8, 1.0)
        # 收敛阈值收紧下限 1.0%
        p.convergence_mult = max(p.convergence_mult, 1.0 / 3.0)
    elif direction == BULLISH:
        # 牛市回调更浅：回撤要求放宽至 60%，避免只选到破位弱势股
        p = AdaptiveProfile(direction, strength, 50, 4, -0.08, 0.15, 0.7, 1.5, 0.6)
    else:
        p = AdaptiveProfile(direction, strength, 55, 3, -0.05, 0.07, 1.0, 1.0, 0.85)
    return p


# ---------------------------------------------------------------------------
# 技术指标（纯 pandas/numpy，无 talib 依赖）
# ---------------------------------------------------------------------------
def moving_average(series: pd.Series, window: int) -> pd.Series:
    return series.rolling(window=window, min_periods=window).mean()


def rsi_wilder(close: pd.Series, period: int = 14) -> pd.Series:
    """Wilder 简化 RSI：近 period 根涨跌的简单平均。"""
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = gain.rolling(period, min_periods=period).mean()
    avg_loss = loss.rolling(period, min_periods=period).mean()
    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    out = 100.0 - 100.0 / (1.0 + rs)
    return out.fillna(50.0)


def atr_simple(df: pd.DataFrame, period: int = 14) -> float:
    """简化 ATR：近 period 日相邻收盘绝对差均值（对齐 StockAnalysis）。"""
    closes = df["close"].to_numpy()
    if len(closes) < period + 1:
        return float("nan")
    diffs = np.abs(np.diff(closes[-(period + 1):]))
    return float(diffs.mean())


def adx(df: pd.DataFrame, period: int = 14) -> float:
    """Wilder ADX(14)，返回最新值。数据不足返回 0。"""
    if len(df) < period * 2 + 1:
        return 0.0
    high = df["high"].to_numpy()
    low = df["low"].to_numpy()
    close = df["close"].to_numpy()

    up = np.diff(high)
    down = -np.diff(low)
    plus_dm = np.where((up > down) & (up > 0), up, 0.0)
    minus_dm = np.where((down > up) & (down > 0), down, 0.0)
    tr = np.maximum.reduce([
        high[1:] - low[1:],
        np.abs(high[1:] - close[:-1]),
        np.abs(low[1:] - close[:-1]),
    ])

    def wilder_smooth(arr: np.ndarray, n: int) -> np.ndarray:
        out = np.empty_like(arr, dtype=float)
        out[:n] = np.nan
        out[n - 1] = arr[:n].sum()
        for i in range(n, len(arr)):
            out[i] = out[i - 1] - out[i - 1] / n + arr[i]
        return out

    atr = wilder_smooth(tr, period)
    plus_di = 100.0 * wilder_smooth(plus_dm, period) / np.where(atr == 0, np.nan, atr)
    minus_di = 100.0 * wilder_smooth(minus_dm, period) / np.where(atr == 0, np.nan, atr)
    denom = np.where((plus_di + minus_di) == 0, np.nan, plus_di + minus_di)
    dx = 100.0 * np.abs(plus_di - minus_di) / denom
    valid = dx[~np.isnan(dx)]
    if len(valid) < period:
        return 0.0
    adx_arr = np.empty_like(valid)
    adx_arr[:period - 1] = np.nan
    adx_arr[period - 1] = valid[:period].mean()
    for i in range(period, len(valid)):
        adx_arr[i] = (adx_arr[i - 1] * (period - 1) + valid[i]) / period
    return float(adx_arr[-1]) if not np.isnan(adx_arr[-1]) else 0.0


def swing_high(df: pd.DataFrame, lookback: int,
               left: int = 5, right: int = 2) -> float:
    """摆动高点（左 left 右 right 确认），找不到则回望期最高价。"""
    window = df.iloc[-lookback:] if len(df) >= lookback else df
    highs = window["high"].to_numpy()
    n = len(highs)
    best = -np.inf
    for i in range(left, n - right):
        seg = highs[i - left: i + right + 1]
        if highs[i] == seg.max():
            best = max(best, highs[i])
    if np.isneginf(best):
        best = highs.max() if n else float("nan")
    return float(best)


def convergence_pct(ma_values: Sequence[float]) -> float:
    """粘合度 = (max-min)/min*100。"""
    vals = [v for v in ma_values if v is not None and not math.isnan(v)]
    if len(vals) < 2:
        return float("inf")
    lo, hi = min(vals), max(vals)
    if lo <= 0:
        return float("inf")
    return (hi - lo) / lo * 100.0


# ---------------------------------------------------------------------------
# 大盘分析
# ---------------------------------------------------------------------------
@dataclass
class MarketState:
    direction: str = OSCILLATION
    strength: float = 50.0
    available: bool = False


def analyze_market(index_df: Optional[pd.DataFrame]) -> MarketState:
    """用指数近 30 日 K 线判断趋势（MA5/10/20 排列 + ADX14）。"""
    if index_df is None or len(index_df) < 30:
        return MarketState(OSCILLATION, 50.0, available=False)
    df = index_df.tail(30).reset_index(drop=True)
    close = df["close"]
    ma5 = moving_average(close, 5).iloc[-1]
    ma10 = moving_average(close, 10).iloc[-1]
    ma20 = moving_average(close, 20).iloc[-1]
    adx_val = adx(df, 14)

    if ma5 > ma10 > ma20:
        direction = BULLISH
    elif ma5 < ma10 < ma20:
        direction = BEARISH
    else:
        direction = OSCILLATION

    # 强度：排列 40 + ADX 贡献(max 40) + 近5日贡献(max 20)
    recent_ret = float(close.iloc[-1] / close.iloc[-6] - 1.0) * 100.0
    if direction in (BULLISH, BEARISH):
        strength = 40.0 + min(adx_val / 50.0 * 40.0, 40.0) \
            + min(abs(recent_ret) / 5.0 * 20.0, 20.0)
    else:
        strength = 50.0 + max(0.0, (30.0 - adx_val)) * 0.5
    return MarketState(direction, float(np.clip(strength, 0, 100)), available=True)


# ---------------------------------------------------------------------------
# 选股结果
# ---------------------------------------------------------------------------
def _mark_top1(results: List["SelectionResult"]) -> None:
    """v3采纳: 每周期只买强度第一 → 排序后标记首个非试探仓候选为首选。"""
    for r in results:
        if not r.is_probe:
            r.is_top1 = True
            r.advice = "★首选 " + r.advice
            break


@dataclass
class SelectionResult:
    symbol: str
    name: str = ""
    period: str = ""
    passed: bool = False
    pass_count: int = 0
    total_checks: int = 0
    strength: float = 0.0          # 信号强度 0-100
    passed_checks: List[str] = field(default_factory=list)
    failed_checks: List[str] = field(default_factory=list)
    convergence: float = float("inf")
    is_probe: bool = False          # 熊市打底仓/试探仓
    relaxed: bool = False           # 放宽通道候选(严选0通过时的次优)
    trigger_count: int = 0          # 触发项通过数(量能/涨幅/远离上沿/开盘收复)
    trigger_total: int = 0          # 触发项总数
    advice: str = ""
    pre20: float = float("nan")     # 信号日20日动量(v3归因: 短线ρ=0.251最强排序特征)
    is_top1: bool = False           # 强度第一(v3采纳TOP1_ONLY: 每周期每日只买强度第一)

    @property
    def display(self) -> str:
        return (f"{self.symbol} {self.name} [{PERIOD_NAMES.get(self.period, self.period)}] "
                f"强度{self.strength:.0f} 通过{self.pass_count}/{self.total_checks}")


@dataclass
class SelectionReport:
    period: str
    market: MarketState
    profile: AdaptiveProfile
    results: List[SelectionResult] = field(default_factory=list)
    blocked: bool = False
    reason: str = ""


# ---------------------------------------------------------------------------
# 选股器
# ---------------------------------------------------------------------------
class PeriodSelector:
    """多周期选股器（超短/短/中/长）。"""

    def __init__(self, feed=None, universe: Optional[Dict[str, pd.DataFrame]] = None,
                 index_df: Optional[pd.DataFrame] = None,
                 names: Optional[Dict[str, str]] = None):
        """
        Args:
            feed: DataFeed 实例（提供 get_price/get_symbols）。
            universe: 直接提供 {symbol: DataFrame}，优先于 feed。
            index_df: 指数（如上证）日线，用于大盘判断；缺省按震荡处理。
            names: {symbol: 名称} 映射，用于周期行业识别与展示。
        """
        self.feed = feed
        self.universe = universe or {}
        self.index_df = index_df
        self.names = names or {}

    # ---------------- 数据装载 ----------------
    def load_universe(self, symbols: Optional[List[str]] = None,
                      days: int = 400, source: str = "csv") -> Dict[str, pd.DataFrame]:
        """通过 DataFeed 批量装载股票池数据。"""
        if self.universe:
            return self.universe
        if self.feed is None:
            return {}
        if symbols is None:
            try:
                symbols = self.feed.get_symbols()
            except Exception:
                symbols = []
        end = pd.Timestamp.today().strftime("%Y-%m-%d")
        start = (pd.Timestamp.today() - pd.Timedelta(days=int(days * 1.8) + 30)).strftime("%Y-%m-%d")
        try:
            if len(symbols) > 5:
                # 逐只拉取并节流，避免行情接口限流/断连
                import time
                self.universe = {}
                for i, sym in enumerate(symbols):
                    df = self.feed.get_price(sym, start, end)
                    if df is not None and not df.empty:
                        self.universe[sym] = df
                    if i % 10 == 9:
                        time.sleep(0.3)
            else:
                self.universe = self.feed.get_prices(symbols, start, end)
        except Exception:
            self.universe = {}
        return self.universe

    # ---------------- 单股检查 ----------------
    def check_stock(self, symbol: str, df: pd.DataFrame,
                    params: PeriodParams, profile: AdaptiveProfile) -> SelectionResult:
        """对单只股票执行该周期的全部检查项。"""
        name = self.names.get(symbol, "")
        result = SelectionResult(symbol=symbol, name=name, period=params.key)

        lookback = params.lookback_days
        # 大盘感知：回望期乘数
        lookback = int(lookback * profile.lookback_mult)
        # 周期性行业再放大
        if lookback >= 60 and any(k in name for k in CYCLICAL_KEYWORDS):
            lookback = int(lookback * 1.3)
        convergence_limit = max(
            params.convergence_threshold * profile.convergence_mult, 1.0)

        need = max(lookback, 260 if params.use_ma250 else 0, 60) + 5
        if df is None or len(df) < min(need, 60):
            result.failed_checks.append("数据不足")
            return result
        data = df.tail(need).reset_index(drop=True)

        close = data["close"]
        ma5 = moving_average(close, 5)
        ma10 = moving_average(close, 10)
        ma20 = moving_average(close, 20)
        ma60 = moving_average(close, 60) if params.use_ma60 else None
        ma250 = moving_average(close, 250) if params.use_ma250 else None

        def valid(*series) -> bool:
            return all(s is not None and not math.isnan(float(s.iloc[-1])) for s in series)

        checks: List[tuple] = []  # (名称, 是否通过)

        # ① 粘合度
        ma_set = [ma5, ma10, ma20] + ([ma60] if ma60 is not None else [])
        conv = float("inf")
        if valid(*ma_set):
            conv = convergence_pct([float(s.iloc[-1]) for s in ma_set])
        result.convergence = conv
        checks.append(("粘合度", conv <= convergence_limit))

        # ② 多头排列
        bullish = False
        if valid(*ma_set):
            vals = [float(s.iloc[-1]) for s in ma_set]
            bullish = all(vals[i] > vals[i + 1] for i in range(len(vals) - 1))
            if bullish and ma250 is not None and valid(ma250):
                bullish = vals[-1] > float(ma250.iloc[-1])
        checks.append(("多头排列", bullish))

        # ③ 粘合持续天数（宽松阈值 +0.5%）
        dur_ok = False
        n = params.duration_days
        if len(data) >= n + 20:
            loose = convergence_limit + 0.5
            hit = 0
            start_i = len(data) - n
            start_i = max(start_i, 19 if ma60 is None else 59)
            for i in range(start_i, len(data)):
                vals = []
                for s in ma_set:
                    v = float(s.iloc[i])
                    if math.isnan(v):
                        vals = None
                        break
                    vals.append(v)
                if vals and convergence_pct(vals) <= loose:
                    hit += 1
            window_len = len(data) - start_i
            dur_ok = window_len > 0 and hit >= math.ceil(window_len * params.duration_ratio)
        checks.append(("粘合持续", dur_ok))

        # ④ 量能条件
        vol = data["volume"].astype(float)
        vol_ok = False
        mode = params.volume_mode
        if mode in ("surge", "breakout") and len(vol) >= 6:
            prev5 = float(vol.iloc[-6:-1].mean())
            vol_ok = prev5 > 0 and float(vol.iloc[-1]) / prev5 >= params.volume_ratio
        elif mode == "moderate" and len(vol) >= 11:
            ma5v_today = float(vol.iloc[-5:].mean())
            ma10v_prev = float(vol.iloc[-11:-1].mean())
            vol_ok = ma10v_prev > 0 and 1.2 <= ma5v_today / ma10v_prev <= 1.8
        elif mode == "dryup" and len(vol) >= 60:
            ma10v = float(vol.iloc[-10:].mean())
            ma60v = float(vol.iloc[-60:].mean())
            vol_ok = ma60v > 0 and ma10v < ma60v * 0.5
        checks.append(("量能", vol_ok))

        # ⑤ 距高点回撤（阈值随大盘自适应：牛市回调浅，要求放宽）
        sh = swing_high(data, lookback, params.swing_left, params.swing_right)
        last_close = float(close.iloc[-1])
        dd_ok = False
        min_dd = params.min_drawdown_pct * profile.drawdown_mult
        if sh > 0 and not math.isnan(sh):
            dd = (sh - last_close) / sh * 100.0
            dd_ok = dd >= min_dd
        checks.append(("距高点回撤", dd_ok))

        # ⑥ MA60 上升（中/长）
        if ma60 is not None and params.key in ("mid", "long") and len(data) > params.ma60_rising_days:
            d = params.ma60_rising_days
            ma60_up = valid(ma60) and not math.isnan(float(ma60.iloc[-1 - d])) \
                and float(ma60.iloc[-1]) > float(ma60.iloc[-1 - d])
            checks.append(("MA60上升", ma60_up))

        # ⑦ 站稳年线（长）
        if params.use_ma250:
            checks.append(("站稳年线", valid(ma250) and last_close > float(ma250.iloc[-1])))

        # ⑧ 涨幅达标（超短/短）
        if params.min_change_pct is not None and len(close) >= 2:
            chg = (float(close.iloc[-1]) / float(close.iloc[-2]) - 1.0) * 100.0
            checks.append(("涨幅达标", chg >= params.min_change_pct))

        # ⑨ 站上所有均线（短/中）
        if params.key in ("short", "mid"):
            above = last_close > float(ma5.iloc[-1]) and last_close > float(ma10.iloc[-1]) \
                and last_close > float(ma20.iloc[-1])
            if ma60 is not None and valid(ma60):
                above = above and last_close > float(ma60.iloc[-1])
            checks.append(("站上均线", above and valid(ma5, ma10, ma20)))

        # ⑩ MA250 上升（长）
        if params.use_ma250 and len(data) > 10:
            ma250_up = valid(ma250) and not math.isnan(float(ma250.iloc[-11])) \
                and float(ma250.iloc[-1]) > float(ma250.iloc[-11])
            checks.append(("MA250上升", ma250_up))

        # ⑪ 收盘远离粘合区上沿（超短）
        if params.key == "ultra_short" and valid(*ma_set):
            ma_max = max(float(s.iloc[-1]) for s in ma_set)
            checks.append(("远离上沿", last_close > ma_max * 1.02))

        # ⑫ 开盘低于三线 + 收复5日线（超短）
        if params.key == "ultra_short" and valid(ma5, ma10, ma20):
            open_ = float(data["open"].iloc[-1])
            recover = open_ < float(ma5.iloc[-1]) and open_ < float(ma10.iloc[-1]) \
                and open_ < float(ma20.iloc[-1]) and last_close > float(ma5.iloc[-1])
            checks.append(("开盘收复", recover))

        # ⑬ 三日不新低（四周期全启用）
        no_new_low = False
        if len(data) >= 4:
            lows = data["low"].to_numpy()
            no_new_low = bool(np.all(lows[-3:] >= lows[-4]))
        checks.append(("三日不新低", no_new_low))

        # 牛市回踩替代形态：牛市中强势股少有收敛粘合形态，
        # 以「多头排列 + 回踩 MA10~MA20 带企稳」替代通过 ①粘合度 ③粘合持续
        # （最佳实践：牛市买回踩，震荡/熊市买收敛突破）
        if profile.direction == BULLISH and valid(*ma_set) and bullish:
            if not (checks[0][1] and checks[2][1]):
                ma10v, ma20v = float(ma10.iloc[-1]), float(ma20.iloc[-1])
                in_band = ma20v > 0 and ma20v * 0.97 <= last_close <= ma10v * 1.05
                not_over = ma20v > 0 and (ma10v - ma20v) / ma20v * 100.0 <= 6.0
                lows_pb = data["low"].to_numpy()
                stable = len(lows_pb) >= 4 and bool(np.all(lows_pb[-3:] >= lows_pb[-4]))
                if in_band and not_over and stable:
                    checks[0] = (checks[0][0], True)
                    checks[2] = (checks[2][0], True)

        passed_names = [c[0] for c in checks if c[1]]
        failed_names = [c[0] for c in checks if not c[1]]
        result.passed_checks = passed_names
        result.failed_checks = failed_names
        # setup/触发分离：门槛只统计形态(setup)项，触发项只作强度加分
        setup = [c for c in checks if not _is_trigger_check(c[0], params)]
        trig = [c for c in checks if _is_trigger_check(c[0], params)]
        setup_pass = sum(1 for c in setup if c[1])
        trig_pass = sum(1 for c in trig if c[1])
        result.total_checks = len(setup)
        result.pass_count = setup_pass
        result.trigger_count = trig_pass
        result.trigger_total = len(trig)
        result.passed = setup_pass >= params.min_pass_count
        setup_rate = setup_pass / len(setup) * 100.0 if setup else 0.0
        trig_rate = trig_pass / len(trig) * 100.0 if trig else 0.0
        result.strength = round(setup_rate * 0.7 + trig_rate * 0.3, 1)
        return result

    # ---------------- 熊市例外 ----------------
    def bear_strict_exception(self, df: pd.DataFrame) -> bool:
        """长线熊市逆势严选（6 条件，基本面缺省时跳过对应条件）。"""
        if df is None or len(df) < 60:
            return False
        data = df.tail(260).reset_index(drop=True)
        close = data["close"]
        ma5 = moving_average(close, 5).iloc[-1]
        ma10 = moving_average(close, 10).iloc[-1]
        ma20 = moving_average(close, 20).iloc[-1]
        if math.isnan(ma5) or math.isnan(ma10) or math.isnan(ma20):
            return False
        # 1. 均线粘合向上
        if not (ma5 > ma10 > ma20):
            return False
        if (ma5 - ma10) / ma10 * 100.0 >= 3.0:
            return False
        # 2. 三日不新低
        lows = data["low"].to_numpy()
        if not np.all(lows[-3:] >= lows[-4]):
            return False
        # 3. 60日区间位置 < 25%
        win = data.tail(60)
        lo, hi = float(win["low"].min()), float(win["high"].max())
        pos = (float(close.iloc[-1]) - lo) / (hi - lo) if hi > lo else 1.0
        if pos >= 0.25:
            return False
        # 5. 周期活跃度：60日内 |close-open|/open > 3% 的天数 >= 3
        recent = data.tail(60)
        amp = (recent["close"] - recent["open"]).abs() / recent["open"].replace(0, np.nan)
        if int((amp > 0.03).sum()) < 3:
            return False
        # 6. 冰点买入（量能部分）：量比 < 1.0
        vols = data["volume"].astype(float)
        if len(vols) >= 20:
            v20 = float(vols.iloc[-20:].mean())
            if v20 > 0 and float(vols.iloc[-1]) / v20 >= 1.0:
                return False
        return True

    def probe_exception(self, df: pd.DataFrame) -> bool:
        """熊市打底仓例外：历史低位 + 企稳。"""
        if df is None or len(df) < 60:
            return False
        data = df.tail(120).reset_index(drop=True)
        close = data["close"]
        ma5 = moving_average(close, 5).iloc[-1]
        ma10 = moving_average(close, 10).iloc[-1]
        ma20 = moving_average(close, 20).iloc[-1]
        last = float(close.iloc[-1])
        high60 = float(data.tail(60)["high"].max())
        # 历史低位
        if not (last < high60 * 0.75 or (not math.isnan(ma20) and last < ma20 * 0.95)):
            return False
        # 企稳（任一）
        lows = data["low"].to_numpy()
        no_new_low = bool(np.all(lows[-3:] >= lows[-4]))
        stable = no_new_low or (ma5 > ma10) or (not math.isnan(ma5) and last > ma5)
        return stable

    # ---------------- 主流程 ----------------
    def select(self, period: str, top_n: Optional[int] = None,
               universe: Optional[Dict[str, pd.DataFrame]] = None) -> SelectionReport:
        params = get_period_params(period)
        market = analyze_market(self.index_df)
        profile = build_adaptive_profile(market.direction, market.strength)
        report = SelectionReport(period=period, market=market, profile=profile)

        uni = universe if universe is not None else (self.universe or self.load_universe())
        if not uni:
            report.reason = "股票池为空"
            return report

        # 熊市拦截：只拦中线/长线
        bear = market.direction == BEARISH and market.available
        if bear and params.block_in_bear:
            exceptions: List[SelectionResult] = []
            for symbol, df in uni.items():
                if params.key == "long" and self.bear_strict_exception(df):
                    r = SelectionResult(symbol=symbol, name=self.names.get(symbol, ""),
                                        period=period, passed=True, is_probe=True,
                                        strength=60.0, advice="熊市逆势严选(每笔100股)")
                    exceptions.append(r)
                elif params.key == "mid" and self.probe_exception(df):
                    r = SelectionResult(symbol=symbol, name=self.names.get(symbol, ""),
                                        period=period, passed=True, is_probe=True,
                                        strength=50.0, advice="熊市打底仓(每笔200股)")
                    exceptions.append(r)
            report.blocked = True
            report.reason = f"熊市防御：{params.name}选股被拦截，仅保留例外通道"
            exceptions.sort(key=lambda x: x.strength, reverse=True)
            report.results = exceptions[: max(profile.max_stock_count, 2)]
            if not report.results:
                profile.force_empty = True
            return report

        results: List[SelectionResult] = []
        near_misses: List[SelectionResult] = []
        for symbol, df in uni.items():
            r = self.check_stock(symbol, df, params, profile)
            if len(df) > 21:
                c = df["close"].to_numpy()
                r.pre20 = float(c[-1] / c[-21] - 1)
            if r.passed:
                r.advice = "买入候选"
                results.append(r)
            elif r.pass_count >= params.min_pass_count - 1:
                near_misses.append(r)

        # 排序：强度降序，粘合度升序
        results.sort(key=lambda x: (-x.strength, x.convergence))
        cap = top_n if top_n is not None else profile.max_stock_count

        # 放宽通道：核心约束 = 必须通过「距高点回撤」（只买回调、禁止追高）；
        # 若该周期存在触发项（超短/短），还需至少 1 个启动信号确认
        if not results and near_misses and market.direction != BEARISH:
            def _relax_ok(r):
                if "距高点回撤" not in r.passed_checks:
                    return False
                if r.trigger_total > 0 and r.trigger_count < 1:
                    return False
                return True
            near_misses = [r for r in near_misses if _relax_ok(r)]
            near_misses.sort(key=lambda x: (-x.pass_count, -x.trigger_count, x.convergence))
            for r in near_misses[:cap]:
                r.relaxed = True
                r.advice = "放宽候选(未达严选,观察)"
            report.results = near_misses[:cap]
            _mark_top1(report.results)
            report.reason = "严选无通过，输出放宽通道候选"
            return report

        report.results = results[:cap]
        _mark_top1(report.results)
        return report

    # ---------------- 多周期联合选股（跨周期去重 + 宏观板块加减分） ----------------
    def select_multi(self, periods: Sequence[str] = ("ultra_short", "short", "mid", "long"),
                     universe: Optional[Dict[str, pd.DataFrame]] = None,
                     sector_bias: Optional[Dict[str, float]] = None,
                     sectors: Optional[Dict[str, str]] = None,
                     top_n: Optional[int] = None) -> Dict[str, SelectionReport]:
        """一次运行多个周期选股，并做跨周期协调。

        规则：
        1. 宏观板块加减分：`sector_bias[板块]` 叠加到候选 strength；
           中/长线候选仅当板块逆风达到「多信号共振」（bias<=-15，即至少两个宏观
           信号同时利空）才剔除；单一信号（尤其 S4 纳指单日跌等噪音）只做强度降权。
        2. 跨周期去重：同一股票出现在多个周期时，只保留最长周期
           （long > mid > short > ultra_short），避免同股双通道逻辑冲突。

        Args:
            sectors: {symbol: 板块名}，用于查 sector_bias。
        Returns:
            {period: SelectionReport}
        """
        uni = universe if universe is not None else (self.universe or self.load_universe())
        reports: Dict[str, SelectionReport] = {}
        for p in periods:
            reports[p] = self.select(p, top_n=top_n, universe=uni)

        # 1) 板块加减分
        if sector_bias and sectors:
            for p in periods:
                rep = reports[p]
                kept = []
                for r in rep.results:
                    bias = sector_bias.get(sectors.get(r.symbol, ""), 0.0)
                    if bias <= -15 and p in ("mid", "long"):
                        rep.reason = (rep.reason + "；" if rep.reason else "") + \
                            f"{r.symbol}板块逆风(多信号共振)剔除"
                        continue
                    if bias:
                        r.strength = max(0.0, r.strength + bias)
                        r.advice = (r.advice or "") + f"(板块{bias:+.0f})"
                    kept.append(r)
                rep.results = kept

        # 2) 跨周期去重：长周期优先占用
        taken: set = set()
        for p in ("long", "mid", "short", "ultra_short"):
            if p not in reports:
                continue
            rep = reports[p]
            dedup = []
            for r in rep.results:
                if r.symbol in taken:
                    continue
                taken.add(r.symbol)
                dedup.append(r)
            rep.results = dedup
        return reports
