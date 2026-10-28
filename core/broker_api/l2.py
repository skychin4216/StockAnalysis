# -*- coding: utf-8 -*-
"""Level-2 行情框架（2026-10-28）—— 先把架子搭好，拿到授权即插即用。

## 为什么先做框架
L1（3 秒快照）只能算 `gap`（今开/昨收−1）与「竞价量」这类结果量；
**竞价大单净额、09:20 前撤单率、09:24–09:25 价格跃迁** 必须有逐笔委托（order-by-order）
才能算 —— 那是 L2 的范畴。券商多数只把 L2 放在终端里，API 级 L2 需单独申请。

所以这里把「**数据结构 + 抽象源 + 因子纯函数**」先固定下来：
因子函数只吃标准结构，**不关心数据从哪来**；等拿到授权/账户，只写一个 Adapter 就能全通。

## 需要什么（后续要申请的东西）
| 项 | 具体 | 说明 |
|---|---|---|
| 行情权限 | **L2 逐笔委托 + 逐笔成交 + 十档** | 券商月费/资产门槛；只给终端不给 API 的要单独谈 |
| 券商 SDK | 迅投 QMT（`xtquant`）或 华鑫奇点 TORA | `xtdata.get_l2_order / get_l2_transaction / get_full_tick` |
| 账户 | 普通 A 股账户 + QMT 权限（多数券商要求资产 ≥50 万） | 只做行情不报单也需要开通 QMT |
| 鉴权 | 资金账号 + 交易密码 + 行情授权码（部分券商） | 写进 `data/_vnpy_cfg.json` 或环境变量，不要硬编码 |

## 已实现 / 未实现
- ✅ 数据结构、抽象源、注册表、`get_l2_source()` 明确报错指引
- ✅ 三个因子纯函数 + `--selftest`（内置样例数据自测，无需真实源）
- ⬜ 具体 Adapter（`QmtL2` / `ToraL2`）—— 只留骨架，等授权后填 `_fetch_*`

## 用法
    python -m core.broker_api.l2 --status      # 各源可用性/缺什么
    python -m core.broker_api.l2 --selftest    # 用样例数据跑三个因子
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from typing import Dict, List, Optional

_SMALL = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "smalltools")
if _SMALL not in sys.path:
    sys.path.insert(0, _SMALL)


# ────────────────────────── 标准数据结构 ──────────────────────────

@dataclass
class L2Order:
    """逐笔委托。side: 'B' 买 / 'S' 卖；kind: 'ADD' 新挂 / 'CANCEL' 撤单。"""
    time: str            # 'HH:MM:SS.mmm'
    code: str
    price: float
    volume: int          # 股
    side: str = "B"
    kind: str = "ADD"

    @property
    def amount(self) -> float:
        return self.price * self.volume


@dataclass
class L2Trade:
    """逐笔成交。side: 'B' 主动买 / 'S' 主动卖（交易所标记）。"""
    time: str
    code: str
    price: float
    volume: int
    side: str = "B"

    @property
    def amount(self) -> float:
        return self.price * self.volume


@dataclass
class L2Tick:
    """十档快照（集合竞价期间一般只推虚拟价+匹配量，十档可能为空）。"""
    time: str
    code: str
    last: float = 0.0
    cum_volume: int = 0
    cum_amount: float = 0.0
    bids: List[tuple] = field(default_factory=list)   # [(price, volume), ...]
    asks: List[tuple] = field(default_factory=list)
    match_price: float = 0.0      # 集合竞价虚拟撮合价（有则用）
    match_volume: int = 0         # 集合竞价虚拟匹配量


class L2NotAvailable(RuntimeError):
    """无 L2 权限 / 未接入时抛出，文案要能直接指导用户去申请什么。"""


# ────────────────────────── 抽象源 + 注册表 ──────────────────────────

class L2Source:
    """L2 数据源抽象。子类只需实现 `_fetch_orders/_fetch_trades/snapshot`。"""

    name = "base"
    requires = "L2 逐笔委托+逐笔成交权限"

    def available(self) -> bool:
        return False

    def describe(self) -> Dict:
        ok = self.available()
        return {"name": self.name, "available": ok, "requires": self.requires,
                "note": "available=True 仅表示 SDK 已装，仍需 QMT 登录 + L2 权限才有数据" if ok else ""}

    def orders(self, code: str, date: str = "today") -> List[L2Order]:
        raise L2NotAvailable("%s 未实现逐笔委托；需要：%s" % (self.name, self.requires))

    def trades(self, code: str, date: str = "today") -> List[L2Trade]:
        raise L2NotAvailable("%s 未实现逐笔成交；需要：%s" % (self.name, self.requires))

    def snapshot(self, code: str) -> Optional[L2Tick]:
        raise L2NotAvailable("%s 未实现十档快照；需要：%s" % (self.name, self.requires))

    def close(self) -> None:
        pass


_REG: Dict[str, type] = {}


def register_l2(name: str):
    def deco(cls):
        _REG[name] = cls
        return cls
    return deco


@register_l2("qmt")
class QmtL2(L2Source):
    """迅投 QMT（xtquant）：`xtdata.get_l2_order / get_l2_transaction / get_full_tick`。

    已实现的映射（拿到权限即可用）：
      - 委托：`entrust_bs` 1/买 2/卖；`entrust_type` 1/2=挂单、3/撤单（券商字段文档为准）
      - 成交：`trade_type` 或 BS 标记推主动买卖
      - 快照：`get_full_tick` 的 bidPrice/askPrice/bidVol/askVol 十档

    ⚠ 未登录 QMT 时抛 `L2NotAvailable`（带具体原因），上层 try 后降级到 L1。
    ⚠ 字段名以券商实际返回为准 —— 授权后跑 `python -m core.broker_api.l2 --probe-l2 sh600188`
      把第一条原始记录打出来，用 `FIELD_HINTS` 校对，别照抄猜测。
    """
    name = "qmt"
    requires = "xtquant + QMT 登录 + L2 行情权限（券商开通，通常需资产门槛）"

    # 字段别名表：不同版本 xtquant/券商回包字段名有差异，这里按顺序取第一个命中的
    FIELD_HINTS = {
        "time": ("time", "t", "entrust_time", "trade_time"),
        "price": ("price", "entrust_price", "trade_price"),
        "volume": ("volume", "vol", "entrust_vol", "trade_vol", "amount_vol"),
        "side": ("entrust_bs", "bs", "side", "trade_bs"),
        "kind": ("entrust_type", "type", "entrust_flag"),
        "seq": ("entrust_no", "trade_no", "seq", "index"),
    }

    def __init__(self, **kw):
        self._kw = kw

    def available(self) -> bool:
        try:
            import xtquant  # noqa: F401
            return True
        except Exception:  # noqa: BLE001
            return False

    # ── 内部 ──
    def _xtdata(self):
        try:
            from xtquant import xtdata
            return xtdata
        except Exception as e:  # noqa: BLE001
            raise L2NotAvailable("xtquant 未安装或不可导入：%s（pip install xtquant）" % e)

    def _client(self):
        """QMT 客户端必须处于登录态，否则 L2 接口返回空表。"""
        xt = self._xtdata()
        try:
            c = xt.get_client()
        except Exception as e:  # noqa: BLE001
            raise L2NotAvailable("QMT 客户端未连接：%s（先启动 QMT 并登录，再开 L2 权限）" % e)
        if c is None:
            raise L2NotAvailable("QMT 客户端未连接（xtdata.get_client() 返回 None）："
                                 "请启动 QMT 客户端并登录后再试")
        return xt

    @classmethod
    def _pick(cls, row, key):
        for name in cls.FIELD_HINTS[key]:
            v = row.get(name) if hasattr(row, "get") else getattr(row, name, None)
            if v not in (None, ""):
                return v
        return None

    @staticmethod
    def _iter_rows(raw):
        """xtquant 可能返回 DataFrame / list[dict] / list[list]，统一成 dict 序列。"""
        if raw is None:
            return []
        if hasattr(raw, "to_dict"):                       # pandas.DataFrame
            try:
                return raw.to_dict("records")
            except Exception:  # noqa: BLE001
                return []
        out = []
        for r in (raw or []):
            if isinstance(r, dict):
                out.append(r)
        return out

    @classmethod
    def _side(cls, row):
        v = str(cls._pick(row, "side") or "").upper()
        return "S" if v in ("2", "S", "SELL", "卖") else "B"

    @classmethod
    def _kind(cls, row):
        v = str(cls._pick(row, "kind") or "").upper()
        return "CANCEL" if v in ("3", "C", "CANCEL", "撤", "撤单") else "ADD"

    def orders(self, code: str, date: str = "today") -> List[L2Order]:
        xt = self._client()
        try:
            raw = xt.get_l2_order(code)
        except Exception as e:  # noqa: BLE001
            raise L2NotAvailable("get_l2_order 调用失败：%s（多半是没开 L2 权限）" % e)
        out = []
        for r in self._iter_rows(raw):
            try:
                out.append(L2Order(
                    time=str(self._pick(r, "time") or ""), code=code,
                    price=float(self._pick(r, "price") or 0),
                    volume=int(float(self._pick(r, "volume") or 0)),
                    side=self._side(r), kind=self._kind(r)))
            except Exception:  # noqa: BLE001
                continue
        return out

    def trades(self, code: str, date: str = "today") -> List[L2Trade]:
        xt = self._client()
        try:
            raw = xt.get_l2_transaction(code)
        except Exception as e:  # noqa: BLE001
            raise L2NotAvailable("get_l2_transaction 调用失败：%s" % e)
        out = []
        for r in self._iter_rows(raw):
            try:
                out.append(L2Trade(
                    time=str(self._pick(r, "time") or ""), code=code,
                    price=float(self._pick(r, "price") or 0),
                    volume=int(float(self._pick(r, "volume") or 0)),
                    side=self._side(r)))
            except Exception:  # noqa: BLE001
                continue
        return out

    def snapshot(self, code: str) -> Optional[L2Tick]:
        xt = self._client()
        try:
            d = (xt.get_full_tick([code]) or {}).get(code) or {}
        except Exception as e:  # noqa: BLE001
            raise L2NotAvailable("get_full_tick 调用失败：%s" % e)
        bids, asks = [], []
        for i in range(1, 11):
            bp, bv = d.get("bidPrice%d" % i), d.get("bidVol%d" % i)
            ap, av = d.get("askPrice%d" % i), d.get("askVol%d" % i)
            if bp:
                bids.append((float(bp), int(bv or 0)))
            if ap:
                asks.append((float(ap), int(av or 0)))
        return L2Tick(time=str(d.get("t") or ""), code=code,
                      last=float(d.get("lastPrice") or 0),
                      cum_volume=int(d.get("volume") or 0),
                      cum_amount=float(d.get("amount") or 0),
                      bids=bids, asks=asks,
                      match_price=float(d.get("lastPrice") or 0))


@register_l2("tora")
class ToraL2(L2Source):
    """华鑫奇点 TORA —— 与 QMT 同构，字段名不同；授权后用 `--probe-l2` 校对再填。

    目前只做可用性探测与明确报错，避免"看起来实现了其实全错"。
    """
    name = "tora"
    requires = "TORA API + L2 权限"

    def available(self) -> bool:
        try:
            import tora  # noqa: F401
            return True
        except Exception:  # noqa: BLE001
            return False


def get_l2_source(name: str = "qmt", **kw) -> L2Source:
    cls = _REG.get(name)
    if not cls:
        raise L2NotAvailable("未知 L2 源 '%s'，可选：%s" % (name, "/".join(sorted(_REG))))
    src = cls(**kw)
    if not src.available():
        raise L2NotAvailable(
            "L2 源 '%s' 不可用。需要：%s。\n"
            "接入方式：在 core/broker_api/l2.py 继承 L2Source 实现 _fetch_*，"
            "或安装对应 SDK/开通权限后重试。" % (name, src.requires))
    return src


# ────────────────────────── 因子（纯函数，L2 才有意义） ──────────────────────────

def auction_big_net_amount(orders: List[L2Order], min_amount: float = 500000.0,
                           before: str = "09:25:00") -> float:
    """竞价大单净额（元）：min_amount 以上的挂单，买入金额 − 卖出金额，扣掉撤单。

    撤单的处理：同 (price, volume, side) 的 CANCEL 视作撤销一笔 ADD（近似，L2 无委托编号时可用）。
    """
    pend: Dict[tuple, int] = {}
    for o in orders:
        if o.time > before:
            break
        key = (round(o.price, 2), o.volume, o.side)
        if o.kind == "CANCEL":
            pend[key] = pend.get(key, 0) + 1
        else:
            pend[key] = pend.get(key, 0) - 1
    net = 0.0
    for (price, vol, side), n in pend.items():
        if n >= 0 or price * vol < min_amount:
            continue
        net += (-n) * price * vol * (1 if side == "B" else -1)
    return round(net, 2)


def cancel_rate(orders: List[L2Order], t0: str = "09:15:00", t1: str = "09:20:00") -> Optional[float]:
    """09:20 前撤单率 = 撤单量 / 挂单量（只在 09:15–09:20 可撤单窗口有意义）。"""
    add = cancel = 0
    for o in orders:
        if not (t0 <= o.time < t1):
            continue
        if o.kind == "CANCEL":
            cancel += o.volume
        else:
            add += o.volume
    if add <= 0:
        return None
    return round(cancel / add, 4)


def tail_jump(ticks: List[L2Tick], t0: str = "09:24:00", t1: str = "09:25:00") -> Optional[float]:
    """竞价尾段价格跃迁%：末段虚拟撮合价相对 t0 时刻的变化。

    用途：09:24–09:25 是"最后 1 分钟改单"，突然抬价/砸价往往是资金真实意图。
    """
    seg = [t for t in ticks if t0 <= t.time < t1 and (t.match_price or t.last)]
    if len(seg) < 2:
        return None
    a = seg[0].match_price or seg[0].last
    b = seg[-1].match_price or seg[-1].last
    if not a:
        return None
    return round((b / a - 1) * 100, 3)


def auction_profile(code: str, source: str = "qmt", min_amount: float = 500000.0) -> Dict:
    """一次取齐三个 L2 竞价因子。无权限时抛 L2NotAvailable（调用方 try 后降级到 L1）。"""
    src = get_l2_source(source)
    orders = src.orders(code)
    out = {"code": code, "net_big_amount": auction_big_net_amount(orders, min_amount),
           "cancel_rate": cancel_rate(orders)}
    try:
        out["tail_jump_pct"] = tail_jump([t for t in [src.snapshot(code)] if t])
    except L2NotAvailable:
        out["tail_jump_pct"] = None
    return out


# ────────────────────────── CLI ──────────────────────────

def _selftest():
    orders = [
        L2Order("09:16:00.100", "sh600188", 18.60, 300000, "B", "ADD"),
        L2Order("09:17:00.000", "sh600188", 18.50, 100000, "S", "ADD"),
        L2Order("09:18:00.000", "sh600188", 18.60, 300000, "B", "CANCEL"),   # 大买单撤掉
        L2Order("09:21:00.000", "sh600188", 18.70, 200000, "B", "ADD"),
    ]
    ticks = [L2Tick("09:24:10", "sh600188", match_price=18.55),
             L2Tick("09:24:50", "sh600188", match_price=18.68)]
    print("样例：买单 30 万股@18.60 被撤、卖单 10 万股@18.50 留着、09:21 又挂 20 万股@18.70")
    print("  竞价大单净额(≥50万) =", auction_big_net_amount(orders))
    print("  09:20 前撤单率      =", cancel_rate(orders))
    print("  尾段跃迁%           =", tail_jump(ticks))
    print("\n（样例数据自造，仅验证公式；真实值需 L2 源）")


def _status():
    print("L2 数据源状态")
    for name, cls in sorted(_REG.items()):
        src = cls()
        d = src.describe()
        print("  %-6s available=%-5s  requires=%s" % (d["name"], d["available"], d["requires"]))
    print("\n要真正用起来需申请：① 券商 L2 逐笔委托+逐笔成交 API 权限 "
          "② QMT/TORA 登录 + 资金账号 ③ 部分券商另需行情授权码")


def _probe_l2(code: str = "sh600188"):
    """授权后跑这个：把 QMT 第一条 L2 原始记录打出来，校对 FIELD_HINTS。"""
    print("探针 %s（需要 QMT 已登录 + L2 权限）" % code)
    try:
        src = get_l2_source("qmt")
    except L2NotAvailable as e:
        print("❌ 不可用：%s" % e)
        return
    xt = src._xtdata()          # noqa: SLF001
    for fn in ("get_l2_order", "get_l2_transaction"):
        print("\n── %s ──" % fn)
        try:
            raw = getattr(xt, fn)(code)
        except Exception as e:  # noqa: BLE001
            print("  调用失败：%s" % e)
            continue
        rows = QmtL2._iter_rows(raw)          # noqa: SLF001
        print("  条数=%d" % len(rows))
        for r in rows[:3]:
            print("  ", r)
        if rows:
            print("  映射结果：side=%s kind=%s price=%s vol=%s"
                  % (QmtL2._side(rows[0]), QmtL2._kind(rows[0]),
                     QmtL2._pick(rows[0], "price"), QmtL2._pick(rows[0], "volume")))
    print("\n（若字段名对不上，改 QmtL2.FIELD_HINTS 即可，因子函数不用动）")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        _selftest()
    elif "--probe-l2" in sys.argv:
        i = sys.argv.index("--probe-l2")
        c = sys.argv[i + 1] if len(sys.argv) > i + 1 else "sh600188"
        _probe_l2(c)
    else:
        _status()
