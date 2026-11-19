# -*- coding: utf-8 -*-
"""证券类型与代码规范（PC / exe / APK 共用口径的「单一事实源」）。

用户口径（2026-11-11）：QMT 要能买 **股票 / ETF / 可转债**（股转债），
不能把「600000」这样的裸码直接丢给 xtquant（它只认 `600000.SH`），
也不能把可转债的股票最小单位 100 股套到 10 张上。

## 三种代码形态
  · 项目内部  `sh600000` / `sz000001` / `bj430047`（kline_store / APK）
  · QMT/迅投  `600000.SH` / `000001.SZ` / `430047.BJ`
  · 裸码      `600000`（腾讯/东财常见）

`normalize()` 全部收敛成 `Instrument`，含 `kind` / `lot` / `t_plus` /
涨跌停幅度，供下单校验、风控、BB 信号一起用。

⚠ 本模块只做**纯代码判定**，不联网、不引用 xtquant，缺依赖也能用。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

SUFFIX = {"sh": "SH", "sz": "SZ", "bj": "BJ"}
PREFIX = {"SH": "sh", "SZ": "sz", "BJ": "bj"}

KIND_STOCK = "stock"
KIND_ETF = "etf"
KIND_CB = "convertible_bond"     # 可转债（股转债）
KIND_BJ = "bj_stock"
KIND_INDEX = "index"
KIND_UNKNOWN = "unknown"

# 可下单证券类型白名单（防黑客：默认不接受指数/未知标的）
TRADABLE_KINDS = (KIND_STOCK, KIND_ETF, KIND_CB, KIND_BJ)


@dataclass(frozen=True)
class Instrument:
    raw: str            # 原始输入
    xt: str             # QMT 代码 600000.SH
    secid: str          # 项目内部 sh600000
    bare: str           # 6 位裸码
    market: str         # sh / sz / bj
    kind: str           # stock / etf / convertible_bond / bj_stock / index / unknown
    lot: int            # 最小买入单位（股票/ETF=100 股，可转债=10 张）
    t_plus: int         # 0=当日可卖（转债/ETF跨境），1=T+1
    limit_pct: float    # 涨跌停幅度（小数，0.10=10%）
    name: str = ""      # 2026-11-19：来源名称（resolve 消歧用，normalize 不填）

    @property
    def tradable(self) -> bool:
        return self.kind in TRADABLE_KINDS

    def as_dict(self) -> dict:
        return {
            "raw": self.raw, "xt": self.xt, "secid": self.secid,
            "bare": self.bare, "market": self.market, "kind": self.kind,
            "lot": self.lot, "t_plus": self.t_plus,
            "limit_pct": self.limit_pct, "tradable": self.tradable,
        }


def _prefix_of(bare: str) -> str:
    """裸码推交易所。

    ⚠ 1 开头是冲突区：沪市可转债 110/111/113/118/132 属 SH，
    深市 ETF 15/16/18 与深市转债 12x 属 SZ，不能一律判 SZ。
    """
    if bare.startswith(("110", "111", "113", "118", "132")):
        return "sh"
    if bare.startswith(("15", "16", "18", "12", "00", "30")):
        return "sz"
    if bare[:1] in ("6", "5", "9"):
        return "sh"
    if bare[:1] in ("0", "3"):
        return "sz"
    if bare[:1] in ("4", "8"):
        return "bj"
    return "sh"


def _split(raw: str):
    """返回 (market, bare)；无法识别返回 ('', '')。"""
    s = str(raw or "").strip().lower().replace(" ", "")
    if not s:
        return "", ""
    # 东财 "1.600000" / "0.000001"
    if re.match(r"^[01]\.\d{6}$", s):
        b = s[2:]
        return ("sh" if s[0] == "1" else "sz"), b
    # QMT "600000.SH" / "000001.SZ"
    m = re.match(r"^(\d{6})\.(sh|sz|bj)$", s)
    if m:
        return m.group(2), m.group(1)
    # 项目内部 "sh600000"
    m = re.match(r"^(sh|sz|bj)(\d{6})$", s)
    if m:
        return m.group(1), m.group(2)
    # 裸 6 位
    if re.match(r"^\d{6}$", s):
        return _prefix_of(s), s
    return "", ""


def classify(market: str, bare: str) -> str:
    """按代码段判证券类型（沪深交易所现行编码规则）。"""
    if not bare or len(bare) != 6:
        return KIND_UNKNOWN
    if market == "bj":
        return KIND_BJ
    if market == "sh":
        if bare.startswith(("000", "880", "999")):
            return KIND_INDEX                        # 上证指数/板块指数
        if bare.startswith(("51", "52", "56", "58", "50")):
            return KIND_ETF
        if bare.startswith(("110", "111", "113", "118", "132")):
            return KIND_CB
        if bare.startswith("6"):
            return KIND_STOCK
    if market == "sz":
        if bare.startswith(("15", "16", "18")):
            return KIND_ETF
        if bare.startswith(("120", "121", "123", "125", "126", "127", "128")):
            return KIND_CB
        if bare.startswith(("39", "399")):
            return KIND_INDEX
        if bare.startswith(("00", "30", "002", "301")):
            return KIND_STOCK
    return KIND_UNKNOWN


def normalize(raw: str) -> Instrument:
    """任意形态 → Instrument。不抛异常；未知代码返回 tradable=False。"""
    market, bare = _split(raw)
    if not bare:
        return Instrument(str(raw), "", "", "", "", KIND_UNKNOWN, 0, 1, 0.0)
    kind = classify(market, bare)
    if kind in (KIND_ETF, KIND_CB):
        lot = 10 if kind == KIND_CB else 100
    elif kind == KIND_BJ:
        lot = 100
    else:
        lot = 100
    # 可转债 T+0，其余 T+1
    t_plus = 0 if kind == KIND_CB else 1
    if kind == KIND_BJ:
        lim = 0.30
    elif kind == KIND_CB:
        lim = 0.20
    elif market == "sh" and bare.startswith("688"):
        lim = 0.20
    elif market == "sz" and bare.startswith("30"):
        lim = 0.20
    else:
        lim = 0.10
    return Instrument(
        raw=str(raw),
        xt="%s.%s" % (bare, SUFFIX.get(market, "SH")),
        secid="%s%s" % (market, bare),
        bare=bare, market=market, kind=kind,
        lot=lot, t_plus=t_plus, limit_pct=lim,
    )


def to_xt(raw: str) -> str:
    """项目内部码 → QMT 码；未知返回 ''。"""
    return normalize(raw).xt


def to_secid(raw: str) -> str:
    """QMT 码 → 项目内部码；未知返回 ''。"""
    return normalize(raw).secid


# 2026-11-19：指数名消歧白名单。裸码 000001 有歧义（sh=上证指数 / sz=平安银行），
# 当调用方能提供 name 时据此消歧；字段名做 contains 匹配（兼容"上证指数"/"上证综指"）。
INDEX_NAME_EVIDENCE = (
    ("上证", ("sh", "000001")),
    ("深证成指", ("sz", "399001")),
    ("创业板指", ("sz", "399006")),
    ("科创50", ("sh", "000688")),
    ("沪深300", ("sh", "000300")),
)
# 个股名反证：命中这些则强制按裸码默认市场（防"平安银行"被误当指数）
STOCK_NAME_EVIDENCE = ("平安银行",)


def resolve(raw: str, name: str = "", market: str = "") -> Instrument:
    """带证据的证券解析（2026-11-19，根治 000001 串码）。

    与 normalize 的区别：normalize 只按代码猜（裸码 000001→sz000001 平安银行），
    resolve 额外接受 name / market 证据消歧：
      · name 命中指数白名单 → 强制指数市场+裸码（即使 raw 是裸码 000001）
      · market 显式传入(sh/sz/bj) → 覆盖猜测
      · 否则 → 与 normalize 完全一致（安全默认，不影响 QMT 交易链）

    例：resolve("000001", "上证指数") → sh000001/INDEX；
        resolve("000001", "平安银行") → sz000001/STOCK；
        resolve("000001") → sz000001/STOCK（默认）。
    """
    n = str(name or "").strip()
    raw_s = str(raw or "").strip().lower()
    bare = "".join(ch for ch in raw_s if ch.isdigit())[-6:]
    # ① 指数名证据（最高优先级）
    # 排除 ETF/基金/联接 等派生名（"沪深300ETF"不是指数本身，不能消歧成 sh000300）
    is_fund_name = any(k in n for k in ("ETF", "基金", "联接", "指数增强"))
    if n and not is_fund_name and not any(k in n for k in STOCK_NAME_EVIDENCE):
        for key, (mkt, b) in INDEX_NAME_EVIDENCE:
            if key in n:
                base = normalize("%s%s" % (mkt, b))
                return Instrument(base.raw, base.xt, base.secid, base.bare,
                                  base.market, KIND_INDEX, base.lot, base.t_plus,
                                  base.limit_pct, name=n)
    # ② 显式 market 证据
    if market and market.lower() in ("sh", "sz", "bj") and len(bare) == 6:
        base = normalize(market.lower() + bare)
        return Instrument(base.raw, base.xt, base.secid, base.bare,
                          base.market, base.kind, base.lot, base.t_plus,
                          base.limit_pct, name=n)
    # ③ 默认：与 normalize 一致
    base = normalize(raw)
    return Instrument(base.raw, base.xt, base.secid, base.bare,
                      base.market, base.kind, base.lot, base.t_plus,
                      base.limit_pct, name=n)


def round_qty(raw: str, qty: int, selling: bool = False) -> int:
    """按最小单位整手取整（卖出允许零股，买入不足 1 手直接 0）。"""
    ins = normalize(raw)
    n = int(qty or 0)
    if n <= 0 or ins.lot <= 0:
        return 0
    if selling:
        return n
    return (n // ins.lot) * ins.lot


def selftest() -> dict:
    cases = [
        ("600000", "600000.SH", KIND_STOCK),
        ("sh600000", "600000.SH", KIND_STOCK),
        ("000001", "000001.SZ", KIND_STOCK),   # 2026-11-19：裸码默认=平安银行（无name时安全默认）
        ("sh000001", "000001.SH", KIND_INDEX), # 上证指数需显式带 sh 前缀
        ("000001.SZ", "000001.SZ", KIND_STOCK),
        ("sz300750", "300750.SZ", KIND_STOCK),
        ("510300", "510300.SH", KIND_ETF),
        ("sz159915", "159915.SZ", KIND_ETF),
        ("113050", "113050.SH", KIND_CB),
        ("sz128136", "128136.SZ", KIND_CB),
        ("bj430047", "430047.BJ", KIND_BJ),
        ("1.600000", "600000.SH", KIND_STOCK),
    ]
    out = []
    for raw, xt, kind in cases:
        ins = normalize(raw)
        out.append({"raw": raw, "xt": ins.xt, "kind": ins.kind,
                    "ok": ins.xt == xt and ins.kind == kind})
    return {"cases": out, "all_ok": all(r["ok"] for r in out),
            "tradable_kinds": list(TRADABLE_KINDS)}


if __name__ == "__main__":
    import json
    print(json.dumps(selftest(), ensure_ascii=False, indent=2))
