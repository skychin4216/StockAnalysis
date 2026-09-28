# -*- coding: utf-8 -*-
"""宏观 -> 板块逻辑 Pipeline（MacroSectorPipeline）。

按大环境动态判断板块利好/利空，输出 sector_bias 供选股加减分。
全部信号 point-in-time（只用截至当日的数据），可回测。

信号层（详见 docs/宏观Pipeline与大盘离场保护设计.md）::

    S1 科创50/上证背离   科创50 5日超额 > +6%      -> 科创科技链防回调
    S2 油价飙升          WTI 5日 >= +8%            -> 资源重估利好，制造业成本利空
    S3 战争风险代理      WTI 5日>=5% 且 黄金5日>=5% -> 避险：资源利好/高估值利空
    S4 美股映射          前一日纳指 <= -2%          -> A股科技链短线承压
    S5 美国CPI/利率      CPI同比回升且未降息        -> 压高估值成长
    S6 KOSPI 联动        KOSPI 5日 <= -5%          -> 存储/半导体链风向标转弱

数据源（akshare，新浪通道为主，已验证可用；东财断连时自动降级跳过）。
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

import pandas as pd

from .logger import get_logger

logger = get_logger(__name__)

CACHE_DIR = os.path.join("data", "cache")

# ---------------------------------------------------------------------------
# 板块逻辑映射：信号 -> {板块: 加减分}
# ---------------------------------------------------------------------------
TECH_SECTORS = ("AI算力", "光通信", "PCB", "存储", "半导体")
RESOURCE_SECTORS = ("有色金属", "稀缺小金属")

SECTOR_BIAS_RULES = {
    "S1_科创过热": {"AI算力": -10, "半导体": -10, "存储": -10, "光通信": -5},
    "S2_油价飙升": {"有色金属": +10, "稀缺小金属": +10, "新能源": -5},
    "S3_战争风险": {"有色金属": +10, "稀缺小金属": +10, "氦气": +10,
                    "AI算力": -10, "光通信": -10},
    "S4_美股映射": {"AI算力": -10, "光通信": -10, "PCB": -10, "存储": -10, "半导体": -5},
    "S5_紧缩预期": {"AI算力": -10, "光通信": -5, "存储": -5,
                    "有色金属": +5, "稀缺小金属": +5},
    "S6_KOSPI走弱": {"存储": -10, "半导体": -10},
    # ↓ 2026-09-11 新增：地缘供给冲击 + 全球加息周期（油价破百/海峡断航/类债重估）
    "S7_油价高位": {"石油石化": +10, "煤炭": +8, "油运航运": +8,
                    "有色金属": +5, "新能源": -5},
    "S8_海峡封锁": {"油运航运": +10, "石油石化": +8, "军工国防": +8,
                    "有色金属": +5, "船舶": +5, "AI算力": -5},
    "S9_全球加息": {"银行红利": +10, "煤炭": +5, "券商金融": +3,
                    "AI算力": -10, "半导体": -10, "存储": -10,
                    "光通信": -8, "机器人": -5, "低空经济": -5},
    "S10_油运运价": {"油运航运": +10, "石油石化": +5},
}

# 手工事件窗口（新闻类事件无法量化回放，可在此声明叠加）
# 例: {"2026-03-01~2026-03-20": {"有色金属": +10, "AI算力": -5, "_note": "中东冲突"}}
EVENT_WINDOWS: Dict[str, Dict] = {
    "2026-09-01~2026-09-30": {
        "油运航运": +10, "石油石化": +8, "军工国防": +5, "银行红利": +5,
        "AI算力": -5, "存储": -5,
        "_note": "红海/霍尔木兹断航 + 油价破百 + 全球加息周期（美/欧/日同步收紧）",
    },
}


# ---------------------------------------------------------------------------
@dataclass
class MacroReport:
    date: pd.Timestamp
    signals: Dict[str, str] = field(default_factory=dict)   # 信号名 -> 说明
    sector_bias: Dict[str, float] = field(default_factory=dict)  # 板块 -> 累计加减分
    notes: List[str] = field(default_factory=list)

    def bias_of(self, sector: str) -> float:
        return self.sector_bias.get(sector, 0.0)


# ---------------------------------------------------------------------------
class MacroDataCollector:
    """宏观数据采集（容错 + 本地缓存）。任一源失败只降级不中断。"""

    def __init__(self, cache_dir: str = CACHE_DIR, refresh_hours: float = 20.0):
        self.cache_dir = cache_dir
        self.refresh_hours = refresh_hours
        os.makedirs(cache_dir, exist_ok=True)

    def _cache_path(self, name: str) -> str:
        return os.path.join(self.cache_dir, f"macro_{name}.csv")

    def _fresh(self, path: str) -> bool:
        if not os.path.exists(path):
            return False
        age_h = (time.time() - os.path.getmtime(path)) / 3600.0
        return age_h <= self.refresh_hours

    def _get(self, name: str, fetch_fn) -> Optional[pd.DataFrame]:
        path = self._cache_path(name)
        if self._fresh(path):
            try:
                return pd.read_csv(path, parse_dates=["date"])
            except Exception:
                pass
        try:
            df = fetch_fn()
            if df is not None and not df.empty:
                df.to_csv(path, index=False)
                return df
        except Exception as e:
            logger.warning(f"宏观数据 {name} 拉取失败: {type(e).__name__}")
        # 过期缓存兜底
        if os.path.exists(path):
            try:
                return pd.read_csv(path, parse_dates=["date"])
            except Exception:
                return None
        return None

    # ---------------- 各数据源 ----------------
    def wti(self) -> Optional[pd.DataFrame]:
        import akshare as ak
        df = self._get("wti", lambda: ak.futures_foreign_hist(symbol="CL"))
        return self._clean(df)

    def gold(self) -> Optional[pd.DataFrame]:
        import akshare as ak
        df = self._get("gold", lambda: ak.futures_foreign_hist(symbol="GC"))
        return self._clean(df)

    def spx(self) -> Optional[pd.DataFrame]:
        import akshare as ak
        df = self._get("spx", lambda: ak.index_us_stock_sina(symbol=".INX"))
        return self._clean(df)

    def nasdaq(self) -> Optional[pd.DataFrame]:
        import akshare as ak
        df = self._get("nasdaq", lambda: ak.index_us_stock_sina(symbol=".IXIC"))
        return self._clean(df)

    def kospi(self) -> Optional[pd.DataFrame]:
        import akshare as ak
        df = self._get("kospi", lambda: ak.index_global_hist_sina(symbol="首尔综合指数"))
        return self._clean(df)

    def cpi_yoy(self) -> Optional[pd.DataFrame]:
        """美国 CPI 同比（月频，point-in-time 用发布日期）。"""
        import akshare as ak

        def _fetch():
            raw = ak.macro_usa_cpi_yoy()
            raw = raw.rename(columns={"发布日期": "date", "现值": "value", "前值": "prev"})
            raw["date"] = pd.to_datetime(raw["date"], errors="coerce")
            out = raw[["date", "value", "prev"]].dropna()
            for col in ("value", "prev"):
                out[col] = pd.to_numeric(out[col].astype(str).str.replace("%", ""), errors="coerce")
            return out.dropna()

        return self._get("cpi_yoy", _fetch)

    def fed_rate(self) -> Optional[pd.DataFrame]:
        """美联储利率决议（point-in-time 用日期）。"""
        import akshare as ak

        def _fetch():
            raw = ak.macro_bank_usa_interest_rate()
            raw = raw.rename(columns={"日期": "date", "今值": "value", "前值": "prev"})
            raw["date"] = pd.to_datetime(raw["date"], errors="coerce")
            out = raw[["date", "value", "prev"]].dropna(subset=["date"])
            for col in ("value", "prev"):
                out[col] = pd.to_numeric(out[col].astype(str).str.replace("%", ""), errors="coerce")
            return out.dropna(subset=["value"])

        return self._get("fed_rate", _fetch)

    @staticmethod
    def _clean(df: Optional[pd.DataFrame]) -> Optional[pd.DataFrame]:
        if df is None or df.empty:
            return None
        out = df.copy()
        out["date"] = pd.to_datetime(out["date"])
        out["close"] = pd.to_numeric(out["close"], errors="coerce")
        out = out[out["close"] > 0]           # 剔除盘中 close=0
        return out.sort_values("date").reset_index(drop=True)


# ---------------------------------------------------------------------------
class MacroPipeline:
    """宏观信号 -> 板块加减分。"""

    def __init__(self, collector: Optional[MacroDataCollector] = None):
        self.col = collector or MacroDataCollector()
        self._data: Dict[str, Optional[pd.DataFrame]] = {}

    def load(self):
        self._data = {
            "wti": self.col.wti(), "gold": self.col.gold(),
            "spx": self.col.spx(), "nasdaq": self.col.nasdaq(),
            "kospi": self.col.kospi(), "cpi": self.col.cpi_yoy(),
            "fed": self.col.fed_rate(),
        }
        missing = [k for k, v in self._data.items() if v is None]
        if missing:
            logger.info(f"宏观数据缺失(降级跳过): {missing}")

    # ---------------- 工具 ----------------
    @staticmethod
    def _last_before(df: Optional[pd.DataFrame], date: pd.Timestamp,
                     strict: bool = True) -> Optional[pd.Series]:
        """取 date 之前（外盘严格小于，避免当日穿越）的最后一行。"""
        if df is None or df.empty:
            return None
        mask = df["date"] < date if strict else df["date"] <= date
        sub = df[mask]
        return sub.iloc[-1] if len(sub) else None

    @staticmethod
    def _ret_over(df: Optional[pd.DataFrame], date: pd.Timestamp,
                  days: int, strict: bool = True) -> Optional[float]:
        """截至 date 之前最近 days 个交易日的涨跌幅(%)。"""
        if df is None:
            return None
        mask = df["date"] < date if strict else df["date"] <= date
        sub = df[mask]
        if len(sub) < days + 1:
            return None
        closes = sub["close"].to_numpy()
        return float((closes[-1] / closes[-1 - days] - 1.0) * 100.0)

    # ---------------- 主评估 ----------------
    def evaluate(self, date: pd.Timestamp,
                 kc50_excess_5d: Optional[float] = None,
                 extra_signals: Optional[Dict[str, str]] = None) -> MacroReport:
        """计算 date 当日（收盘后决策）的宏观报告。

        Args:
            date: 信号日（A股交易日）。
            kc50_excess_5d: 科创50 相对上证的 5 日超额收益(%)，由回测/选股方
                用本地指数缓存提供（避免重复拉取）。
            extra_signals: 外部注入信号 {信号名: 说明}，用于新闻类事件
                （如 S8_海峡封锁 / S10_油运运价）。信号名需在 SECTOR_BIAS_RULES 中。
        """
        date = pd.Timestamp(date)
        rep = MacroReport(date=date)
        d = self._data

        # 外部新闻事件注入（每日新闻自动化产出；无对应规则则仅记录）
        for key, note in (extra_signals or {}).items():
            rep.signals[key] = note
            self._apply(rep, key)

        # S1 科创50/上证背离
        if kc50_excess_5d is not None and kc50_excess_5d > 6.0:
            rep.signals["S1_科创过热"] = f"科创50 5日超额上证 {kc50_excess_5d:+.1f}%，防急速回调"
            self._apply(rep, "S1_科创过热")

        # S2/S3 油价与战争风险（外盘严格用 date 之前的收盘）
        wti5 = self._ret_over(d.get("wti"), date, 5)
        gold5 = self._ret_over(d.get("gold"), date, 5)
        if wti5 is not None and wti5 >= 8.0:
            rep.signals["S2_油价飙升"] = f"WTI 5日 {wti5:+.1f}%，资源重估"
            self._apply(rep, "S2_油价飙升")
        if wti5 is not None and gold5 is not None and wti5 >= 5.0 and gold5 >= 5.0:
            rep.signals["S3_战争风险"] = f"油({wti5:+.1f}%)金({gold5:+.1f}%)同涨，避险模式"
            self._apply(rep, "S3_战争风险")

        # S4 美股映射（date 之前最近一根纳指收盘的当日涨跌）
        nas = d.get("nasdaq")
        if nas is not None:
            sub = nas[nas["date"] < date]
            if len(sub) >= 2:
                nas_chg = float(sub["close"].iloc[-1] / sub["close"].iloc[-2] - 1.0) * 100.0
                if nas_chg <= -2.0:
                    rep.signals["S4_美股映射"] = f"纳指 {nas_chg:+.1f}%，A股科技链短线承压"
                    self._apply(rep, "S4_美股映射")

        # S5 CPI/利率紧缩
        cpi_row = self._last_before(d.get("cpi"), date, strict=False)
        fed_row = self._last_before(d.get("fed"), date, strict=False)
        if cpi_row is not None:
            cpi_rising = cpi_row["value"] > cpi_row["prev"]
            not_cutting = fed_row is None or not (fed_row["value"] < fed_row["prev"])
            if cpi_rising and not_cutting:
                rep.signals["S5_紧缩预期"] = (
                    f"CPI同比回升 {cpi_row['prev']:.1f}%->{cpi_row['value']:.1f}% 且未降息")
                self._apply(rep, "S5_紧缩预期")

        # S6 KOSPI 联动
        k5 = self._ret_over(d.get("kospi"), date, 5)
        if k5 is not None and k5 <= -5.0:
            rep.signals["S6_KOSPI走弱"] = f"KOSPI 5日 {k5:+.1f}%，存储/半导体链转弱"
            self._apply(rep, "S6_KOSPI走弱")

        # S7 油价高位（绝对价 + 中期趋势）→ 石油石化/煤炭/油运
        wti_row = self._last_before(d.get("wti"), date, strict=False)
        wti20 = self._ret_over(d.get("wti"), date, 20)
        wti_px = float(wti_row["close"]) if wti_row is not None else None
        if (wti_px is not None and wti_px >= 95.0) or (wti20 is not None and wti20 >= 15.0):
            rep.signals["S7_油价高位"] = (
                "WTI 收%s 20日%s，油价高位→上游资源重估、航运运距受益"
                % ("%.1f" % wti_px if wti_px is not None else "-",
                   "%+.1f%%" % wti20 if wti20 is not None else "-"))
            self._apply(rep, "S7_油价高位")

        # S9 全球加息（美联储利率实际上调）→ 银行红利/煤炭 加分，高估值成长减分
        if fed_row is not None and float(fed_row["value"]) > float(fed_row["prev"]):
            rep.signals["S9_全球加息"] = (
                "美联储利率 %.2f%%->%.2f%% 上调，全球同步收紧→杀高估值成长、利好银行息差"
                % (fed_row["prev"], fed_row["value"]))
            self._apply(rep, "S9_全球加息")

        # 手工事件窗口叠加
        for window, bias in EVENT_WINDOWS.items():
            try:
                s, e = window.split("~")
                if pd.Timestamp(s) <= date <= pd.Timestamp(e):
                    for sector, score in bias.items():
                        if sector != "_note":
                            rep.sector_bias[sector] = rep.sector_bias.get(sector, 0.0) + score
                    if bias.get("_note"):
                        rep.notes.append(f"事件窗口: {bias['_note']}")
            except Exception:
                continue

        return rep

    @staticmethod
    def _apply(rep: MacroReport, signal: str):
        for sector, score in SECTOR_BIAS_RULES.get(signal, {}).items():
            rep.sector_bias[sector] = rep.sector_bias.get(sector, 0.0) + score
