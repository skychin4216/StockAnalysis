# -*- coding: utf-8 -*-
"""集合竞价**统一数据源中间层**（core.auction_feed，2026-11-05）。

## 为什么要有这一层（回答「券商接口和非券商接口怎么设计」）

加这一层之前，项目里取行情是三条互不相干的直连：

| 层 | 位置 | 调法 | 问题 |
|---|---|---|---|
| 免费实时 | `smalltools/market/rt_quote.py`、`sector_quote.py` | 各写各的 `requests.get(qt.gtimg.cn)` | 字段各自定义、无能力位、换源要改 N 处 |
| 免费竞价 L1 | `smalltools/screen/auction.py` | 腾讯分时接口首行 0930 | 只有 gap + 竞价量近似，无全市场排序 |
| 券商/抽象 | `core/data_source.py` + `core/broker_api` | `get_bars()` 是**日线**适配层；`get_quote_source("live_broker")` 恒 `NotReadyError`；`l2.L2Source.available()` 恒 False | 有抽象但没有「竞价」这个能力，日线适配层也管不了 09:25 |

即：**日线有一层薄适配（`get_bars`），竞价/实时没有任何统一契约**，
上层想知道「我现在拿到的量比是真实竞价量比还是日线代理」都做不到。

本模块补的就是这一层，只做四件事：

1. **统一契约** `AuctionQuote`：无论来自券商 L2、东财免费全市场、腾讯 L1
   还是离线历史快照，返回**同形结构**，`quality` 标明数据等级。
2. **能力位** `capabilities()`：显式告诉上层哪些字段是真值、哪些是代理、哪些缺。
   → 上层（打分/回测）按能力位决定权重，绝不会把「日线代理量比」当真值用。
3. **可插拔源 + 降级链** `AuctionFeed`：`l2 → eastmoney → tencent → offline`。
   券商 L2 没权限就自动落到免费源，免费源挂了落到离线快照（回测/预览仍可用）。
   接券商时只需实现 `AuctionSource` 或在 `l2.py` 注册 `L2Source`，**上层零改动**。
4. **预览接口** `core.preview_auction_leaders()`：只读、不写生产状态、不生成订单。

## 源能力矩阵（诚实标注，不假装实现）

| source | gap/撮合价 | 竞价量比 | 竞价金额 | 大单净额 | 撤单率 | 09:24→25 跃迁 | 历史可回测 |
|---|---|---|---|---|---|---|---|
| `offline`（kline_store open） | ✅ 真值 | ❌ 用昨日量比代理 | ❌ | ❌ | ❌ | ❌ | ✅ |
| `tencent_l1`（qt.gtimg + 分时首行） | ✅ 真值 | ⚠ 竞价量上界近似 | ⚠ 有 | ❌ | ❌ | ❌ | ❌ |
| `eastmoney`（push2 全市场竞价榜） | ✅ 真值 | ⚠ 东财量比(折算) | ✅ 成交额 | ❌ | ❌ | ❌ | ❌ |
| `broker_l2`（QMT/L2） | ✅ | ✅ 真值 | ✅ | ✅ | ✅ | ✅ | ❌ |

⚠ A 股 9:25 撮合价 = 当日 `open`，这是 **L1 就能拿到的真值**，
所以「竞价涨幅」完全可以离线回测（`kline_store` 有 open），
真正只有券商能给的是大单净额/撤单率/尾段跃迁这类 L2 微观量。
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import Dict, List, Optional, Sequence

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SMALL = os.path.join(_ROOT, "smalltools")
if _SMALL not in sys.path:
    sys.path.insert(0, _SMALL)
DATA = os.path.join(_ROOT, "data")

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
      "Referer": "https://quote.eastmoney.com/"}
PX = {"http": None, "https": None}          # 本机环境代理会重置连接，强制直连

_CODE_NAMES = None


def _name_of(code):
    """按裸码查 data/code_names.json（QMT 竞价快照只有代码没有名称）。"""
    global _CODE_NAMES
    if _CODE_NAMES is None:
        try:
            import json
            with open(os.path.join(DATA, "code_names.json"), encoding="utf-8") as f:
                _CODE_NAMES = json.load(f) or {}
        except Exception:  # noqa: BLE001
            _CODE_NAMES = {}
    return _CODE_NAMES.get(str(code or "")[-6:], "")


# ══════════════════════════ 统一契约 ══════════════════════════

@dataclass
class AuctionQuote:
    """09:25 集合竞价快照（所有源同形）。价格单位=元，量=手，金额=元。

    quality: L2=券商逐笔 / L1=免费行情真值 / proxy=历史代理 / offline=离线回放
    """
    code: str                                   # 全码，如 sh600188
    name: str = ""
    ts: str = ""
    pre_close: float = 0.0
    auction_price: float = 0.0                  # 09:25 撮合价（= 当日 open）
    gap_pct: Optional[float] = None             # (撮合价/昨收-1)*100
    auction_vol: float = 0.0                    # 竞价成交量（手）
    auction_amount: float = 0.0                 # 竞价成交额（元）
    vol_ratio: Optional[float] = None           # 竞价量/近5日日均量
    prev_limit_days: int = 0                    # 昨日连板数（<=t-1，无未来函数）
    sector: str = ""
    mcap_yi: float = 0.0                        # 流通市值（亿）
    source: str = ""
    quality: str = "L1"
    extra: Dict = field(default_factory=dict)   # L2 才有：大单净额/撤单率/尾段跃迁

    def to_dict(self) -> Dict:
        return asdict(self)


@dataclass
class AuctionSnapshot:
    """Feed 一次取数的结果：数据 + 用了哪个源 + 能力位 + 降级记录。"""
    quotes: List[AuctionQuote] = field(default_factory=list)
    source: str = ""
    asof: str = ""
    generated_at: str = ""
    capabilities: Dict = field(default_factory=dict)
    degraded: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict:
        d = asdict(self)
        return d


# 各源的能力位（True=真值 / "proxy"=近似 / False=缺失）
CAPS: Dict[str, Dict] = {
    "offline": {"gap": True, "price": True, "vol_ratio": "proxy",
                "amount": False, "big_net": False, "cancel_rate": False,
                "tail_jump": False, "backtest": True},
    "tencent_l1": {"gap": True, "price": True, "vol_ratio": "proxy",
                   "amount": "proxy", "big_net": False, "cancel_rate": False,
                   "tail_jump": False, "backtest": False},
    "eastmoney": {"gap": True, "price": True, "vol_ratio": "proxy",
                  "amount": True, "big_net": False, "cancel_rate": False,
                  "tail_jump": False, "backtest": False},
    # 2026-12-06：QMT 内置策略 get_full_tick 导出的竞价快照（L1 真值 + 五档，
    # 但没有 L2 逐笔委托，量比/金额只能标 proxy；绝不冒充 broker_l2）。
    "qmt_l1": {"gap": True, "price": True, "vol_ratio": "proxy",
               "amount": "proxy", "bid_ask": True, "big_net": False,
               "cancel_rate": False, "tail_jump": False, "backtest": False},
    "broker_l2": {"gap": True, "price": True, "vol_ratio": True,
                  "amount": True, "big_net": True, "cancel_rate": True,
                  "tail_jump": True, "backtest": False},
}


class AuctionSource:
    """源适配器契约。新增券商/免费源只要实现 name / available / fetch 三件。"""

    name = "base"

    def available(self) -> bool:
        return True

    def capabilities(self) -> Dict:
        return CAPS.get(self.name, {})

    def fetch(self, codes: Optional[Sequence[str]] = None,
              asof: Optional[str] = None) -> List[AuctionQuote]:
        raise NotImplementedError


def _full(bare: str) -> str:
    s = str(bare or "").strip().lower()
    if len(s) > 6 and s[:2] in ("sh", "sz", "bj"):
        return s
    if len(s) != 6 or not s.isdigit():
        return s
    if s[0] in "56":
        return "sh" + s
    if s[0] in "013":
        return "sz" + s
    if s[0] in "489":
        return "bj" + s
    return "sz" + s


# ══════════════════════════ 源 1：离线历史（可回测） ══════════════════════════

class OfflineAuctionSource(AuctionSource):
    """用 `kline_store` 的 open 回放 09:25 撮合价。

    ★ 这是「竞价策略能严格回测」的关键：A 股 9:25 撮合价就是当日 open，
      kline_store 全历史都有，所以 gap / 撮合价是真值（不是模拟）；
      只有「竞价量比」没有历史，用 **t-1 日量比** 代理并明确标 proxy。
    """

    name = "offline"

    def fetch(self, codes=None, asof=None) -> List[AuctionQuote]:
        from kline import kline_store as K 
        store = K.load_store()
        universe = set(codes or []) if codes else None
        out: List[AuctionQuote] = []
        for code, ent in store.items():
            if universe and code not in universe:
                continue
            snaps = (ent or {}).get("snaps") or []
            if len(snaps) < 7:
                continue
            # asof 指定日期；否则取该票最后一根
            if asof:
                idx = next((i for i in range(len(snaps) - 1, 0, -1)
                            if str(snaps[i].get("date")) == asof), None)
                if idx is None or idx == 0:
                    continue
            else:
                idx = len(snaps) - 1
            cur, prev = snaps[idx], snaps[idx - 1]
            op = float(cur.get("open") or 0)
            pc = float(prev.get("close") or 0)
            if op <= 0 or pc <= 0:
                continue
            gap = (op / pc - 1) * 100
            if abs(gap) > 25:            # 除权/拆股假跳空
                continue
            v5 = [float(s.get("volume") or 0) for s in snaps[max(0, idx - 6):idx - 1]]
            v5 = [v for v in v5 if v > 0]
            v_yes = float(prev.get("volume") or 0)
            ratio = (v_yes / (sum(v5) / len(v5))) if v5 and v_yes > 0 else None
            out.append(AuctionQuote(
                code=code, name=str(ent.get("name") or ""),
                ts=str(cur.get("date") or asof or ""),
                pre_close=pc, auction_price=op, gap_pct=round(gap, 3),
                vol_ratio=None if ratio is None else round(ratio, 4),
                source=self.name, quality="offline",
                extra={"vol_ratio_is": "t-1 日量比代理（竞价量无历史）",
                       "date": str(cur.get("date") or "")},
            ))
        return out


# ══════════════════════════ 源 2：东财免费全市场竞价榜 ══════════════════════════

class EastMoneyAuctionSource(AuctionSource):
    """9:25 后 push2 全市场榜：f2 撮合价 / f3 竞价涨幅 / f6 竞价成交额 / f10 量比。

    唯一能**免费拿到全市场竞价横截面排序**的源（腾讯 L1 只能逐票查）。
    9:25 之前 f2 仍是昨收 → `gap_pct` 全 0，调用方要看 `ts`/`available` 自行判断。
    """

    name = "eastmoney"
    URLS = ("https://push2delay.eastmoney.com/api/qt/clist/get",
            "https://push2.eastmoney.com/api/qt/clist/get")
    FS = "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23"
    FIELDS = "f2,f3,f6,f8,f10,f12,f14,f18,f20,f21,f100"

    def fetch(self, codes=None, asof=None, limit: int = 300) -> List[AuctionQuote]:
        import requests
        want = set(_full(c) for c in codes) if codes else None
        got: Dict[str, AuctionQuote] = {}
        d = None
        for page in (1, 2, 3):
            p = {"pn": page, "pz": 100, "po": 1, "np": 1, "fltt": 2, "invt": 2,
                 "fid": "f3", "fs": self.FS, "fields": self.FIELDS}
            try:
                r = requests.get(self.URLS[0], params=p, headers=UA, timeout=8, proxies=PX)
                d = (r.json() or {}).get("data") or {}
            except Exception:
                try:
                    r = requests.get(self.URLS[1], params=p, headers=UA, timeout=8, proxies=PX)
                    d = (r.json() or {}).get("data") or {}
                except Exception:
                    break
            rows = d.get("diff") or []
            if not rows:
                break
            for x in rows:
                code = _full(str(x.get("f12") or ""))
                if len(code) < 8:
                    continue
                if want and code not in want:
                    continue
                price = _f(x.get("f2"))
                gap = _f(x.get("f3"))
                pc = _f(x.get("f18")) or (price / (1 + gap / 100) if price > 0 and abs(gap) < 30 else 0.0)
                got[code] = AuctionQuote(
                    code=code, name=str(x.get("f14") or ""),
                    ts=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    pre_close=pc, auction_price=price,
                    gap_pct=round(gap, 3) if price > 0 else None,
                    auction_amount=_f(x.get("f6")),
                    vol_ratio=(_f(x.get("f10")) or None),
                    sector=str(x.get("f100") or "").strip(),
                    mcap_yi=round(_f(x.get("f21")) / 1e8, 2),
                    source=self.name, quality="L1",
                    extra={"turnover": _f(x.get("f8")),
                           "vol_ratio_is": "东财量比（分钟折算，非纯竞价量比）"},
                )
            if len(got) >= limit or len(rows) < 100:
                break
            if want and len(got) >= len(want):
                break
        return list(got.values())


# ══════════════════════════ 源 3：腾讯 L1（逐票，复用既有实现） ══════════════════════════

class TencentL1Source(AuctionSource):
    """复用 `smalltools/auction.live()`：gap + 竞价量上界近似 + 分时首行金额。"""

    name = "tencent_l1"

    def available(self) -> bool:
        try:
            from screen import auction as auction # noqa: F401
            return True
        except Exception:
            return False

    def fetch(self, codes=None, asof=None) -> List[AuctionQuote]:
        if not codes:
            return []
        from screen import auction as A 
        rows = A.live(list(codes))
        out = []
        for r in rows:
            if not isinstance(r, dict) or r.get("error") or r.get("gap_pct") is None:
                continue
            mf = None
            try:
                mf = A.minute_first(r["code"])
            except Exception:
                pass
            out.append(AuctionQuote(
                code=r["code"], name=str(r.get("name") or ""),
                ts=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                pre_close=_f(r.get("pre_close")), auction_price=_f(r.get("open")),
                gap_pct=_f(r.get("gap_pct")),
                auction_vol=_f(r.get("vol_auction")),
                auction_amount=_f((mf or {}).get("cum_amount")) * 10000.0,
                vol_ratio=(_f(r.get("vol_ratio")) or None),
                source=self.name, quality="L1",
                extra={"phase": r.get("phase"),
                       "vol_ratio_is": "竞价量上界近似（分时首行累计量含开盘第1分钟）"},
            ))
        return out


# ══════════════════════════ 源 4：券商 L2（预留，未接自动降级） ══════════════════════════

class BrokerL2Source(AuctionSource):
    """券商/QMT L2 适配器：包 `core.broker_api.l2`。

    当前 `L2Source.available()` 恒 False → `available()` 返回 False，Feed 自动降级到免费源。
    将来接券商只需在 `l2.py` 注册一个 `available()=True` 的源，本类**无需改动**即可补上
    大单净额 / 撤单率 / 09:24→25 尾段跃迁三个 L2 因子。
    """

    name = "broker_l2"

    def __init__(self, l2_name: str = "qmt"):
        self.l2_name = l2_name

    def available(self) -> bool:
        # ★ 券商 SDK 装上 ≠ 有 L2 权限/已登录 QMT。默认**不自动启用**，
        #   必须显式 AUCTION_USE_L2=1，否则 import xtquant 会打印横幅污染所有进程，
        #   还容易把「SDK 在」误判成「L2 数据可用」→ 上层拿到假 L2 标记。
        if os.environ.get("AUCTION_USE_L2") != "1":
            return False
        try:
            from core.broker_api.l2 import get_l2_source
            src = get_l2_source(self.l2_name)
            return bool(src and src.available())
        except Exception:
            return False

    def fetch(self, codes=None, asof=None) -> List[AuctionQuote]:
        """先用免费源拿基础快照，再逐票补 L2 微观因子（不重复实现行情拉取）。"""
        base = {q.code: q for q in EastMoneyAuctionSource().fetch(codes=codes)}
        if not base:
            base = {q.code: q for q in TencentL1Source().fetch(codes=codes)}
        if not base:
            return []
        from core.broker_api.l2 import auction_profile, get_l2_source
        src = get_l2_source(self.l2_name)
        for code, q in base.items():
            try:
                prof = auction_profile(code, source=self.l2_name)
                q.extra.update(prof)
                q.source = self.name
                q.quality = "L2"
                q.extra["l2_desc"] = src.describe()
            except Exception:
                continue
        return list(base.values())


# ══════════════════════════ 源 5：QMT 内置策略竞价全推（2026-12-06） ══════════════════════════

class QmtBridgeAuctionSource(AuctionSource):
    """读 `core/qmt/WBO.py::_export_auction` 导出的 `qmt_bridge/auction_snapshot.json`。

    走的是 QMT 客户端进程内的 `ContextInfo.get_full_tick`，**不需要 miniqmt / xtdata 服务**
    （极简版 XtItClient 外部直连本来就不通）。竞价窗口 09:15~09:25 由 PC 写
    `auction_request.json` 指定票池，策略每 10s 导一次。
    ⚠ 这是 L1 全推：撮合价/五档是真值，但没有逐笔委托，
      竞价量比/金额只用当日累计量额做代理，绝不冒充 broker_l2。
    """

    name = "qmt_l1"
    FILE = os.path.join(DATA, "qmt_bridge", "auction_snapshot.json")

    def __init__(self, max_age_sec: float = 1800.0):
        self.max_age_sec = max_age_sec

    def _doc(self) -> Dict:
        import json
        try:
            return json.load(open(self.FILE, encoding="utf-8")) or {}
        except Exception:
            return {}

    def available(self) -> bool:
        import time
        d = self._doc()
        if not d.get("ticks"):
            return False
        if os.environ.get("AUCTION_QMT_FORCE", "").strip().lower() in ("1", "true", "yes", "on"):
            return True
        # 2026-12-06 P0：WBO 在 9:15~9:25 之外导的是 session='FORCED' 快照
        #（周日/盘后、tick 还是上一交易日、五档全 0、volume/amount 是全天累计量），
        # 手册 §13.7 明文「不能当真实 09:25 竞价用」。旧版只看 ticks 非空 + ts 新鲜度，
        # 会把 FORCED 当成有效竞价源且排在 DEFAULT_CHAIN 第一位，吃掉后面四个源。
        session = str(d.get("session") or "").upper()
        if session and session != "AUCTION_OPEN":
            return False
        asof = str(d.get("asof") or "")
        if asof and asof != time.strftime("%Y-%m-%d"):
            return False
        try:
            return (time.time() - float(d.get("ts") or 0)) <= self.max_age_sec
        except Exception:
            return False

    def fetch(self, codes: Optional[Sequence[str]] = None,
              asof: Optional[str] = None) -> List[AuctionQuote]:
        d = self._doc()
        want = set(codes or []) if codes else None
        out: List[AuctionQuote] = []
        for qmt_code, t in (d.get("ticks") or {}).items():
            if not isinstance(t, dict):
                continue
            s = str(qmt_code)
            bare = s.split(".")[0]
            mkt = s.split(".")[-1].lower() if "." in s else ""
            code = (mkt if mkt in ("sh", "sz", "bj") else
                    ("sh" if bare[:1] in "659" else "sz")) + bare
            if want and code not in want:
                continue
            pre = float(t.get("pre_close") or 0)
            px = float(t.get("open") or 0) or float(t.get("last") or 0)
            if pre <= 0 or px <= 0:
                continue
            extra = {"qmt_code": s, "session": d.get("session") or "",
                     "asof": d.get("asof") or "",
                     "snapshot_time": d.get("time") or ""}
            for lv in range(1, 6):
                extra["bid%d" % lv] = float(t.get("bid%d" % lv) or 0)
                extra["ask%d" % lv] = float(t.get("ask%d" % lv) or 0)
                extra["bidvol%d" % lv] = float(t.get("bidvol%d" % lv) or 0)
                extra["askvol%d" % lv] = float(t.get("askvol%d" % lv) or 0)
            out.append(AuctionQuote(
                code=code, name=t.get("name") or _name_of(code),
                ts=str(t.get("time") or d.get("time") or ""),
                pre_close=pre, auction_price=px,
                gap_pct=round((px / pre - 1) * 100, 3),
                auction_vol=round(float(t.get("volume") or 0) / 100.0, 2),  # 股→手
                auction_amount=round(float(t.get("amount") or 0), 2),
                vol_ratio=None, source=self.name, quality="L1", extra=extra))
        return out


def _f(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


# ══════════════════════════ Feed：降级链 ══════════════════════════

# QMT 内置策略竞价全推排在最前：QMT 开着且今天 09:25 导过就有 L1 真值+五档；
# 没有快照自动落到免费源，最后落到 offline 回放（回测/预览仍可跑）。
DEFAULT_CHAIN = ("qmt_l1", "broker_l2", "eastmoney", "tencent_l1", "offline")


def build_source(name: str) -> AuctionSource:
    return {
        "qmt_l1": QmtBridgeAuctionSource,
        "broker_l2": BrokerL2Source,
        "eastmoney": EastMoneyAuctionSource,
        "tencent_l1": TencentL1Source,
        "offline": OfflineAuctionSource,
    }[name]()


class AuctionFeed:
    """统一取数入口（wrapper）。

    用法：
        feed = AuctionFeed()
        snap = feed.fetch()                       # 实时，自动降级
        snap = feed.fetch(prefer=("offline",), asof="2026-11-05")   # 离线回放
        print(snap.capabilities, snap.degraded)

    `prefer` 决定降级顺序；默认 L2 优先但没权限就落到免费源，
    免费源也挂了落到 offline（回测/预览仍能跑）。
    """

    def __init__(self, prefer: Sequence[str] = DEFAULT_CHAIN):
        self.prefer = tuple(prefer)

    def status(self) -> List[Dict]:
        out = []
        for n in self.prefer:
            try:
                s = build_source(n)
                out.append({"name": n, "available": s.available(),
                            "capabilities": s.capabilities()})
            except Exception as e:
                out.append({"name": n, "available": False, "error": str(e)})
        return out

    def fetch(self, codes: Optional[Sequence[str]] = None,
              asof: Optional[str] = None,
              prefer: Optional[Sequence[str]] = None,
              allow_offline: bool = True) -> AuctionSnapshot:
        chain = tuple(prefer or self.prefer)
        snap = AuctionSnapshot(
            asof=asof or datetime.now().strftime("%Y-%m-%d"),
            generated_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        for name in chain:
            if name == "offline" and not allow_offline:
                continue
            try:
                src = build_source(name)
                if not src.available():
                    snap.degraded.append("%s: 未就绪" % name)
                    continue
                rows = src.fetch(codes=codes, asof=asof)
                if not rows:
                    snap.degraded.append("%s: 无数据" % name)
                    continue
                # 9:25 前撮合价还没出，东财榜会返回全 0 gap → 视为无有效数据继续降级
                valid = [q for q in rows if q.gap_pct is not None and abs(q.gap_pct) < 25]
                if not valid:
                    snap.degraded.append("%s: 竞价未撮合/数据无效" % name)
                    continue
                snap.quotes = valid
                snap.source = name
                snap.capabilities = src.capabilities()
                return snap
            except Exception as e:
                snap.errors.append("%s: %s" % (name, e))
        snap.source = ""
        snap.capabilities = {}
        return snap


def get_auction_feed(prefer: Sequence[str] = DEFAULT_CHAIN) -> AuctionFeed:
    """工厂：上层只认这个函数，换源/接券商不改调用方。"""
    return AuctionFeed(prefer)
