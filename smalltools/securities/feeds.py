# -*- coding: utf-8 -*-
"""证券接口 · 行情源实现。

| 名称 | 状态 | 说明 |
|---|---|---|
| `tencent` | ✅ 可用 | 腾讯 `qt.gtimg.cn` 批量行情，项目主力源（`_etf_holdings` 已验证）|
| `sina` | ✅ 可用 | 新浪 `hq.sinajs.cn`，腾讯失败时回落（需 Referer）|
| `eastmoney` | ✅ 可用 | 东财 `push2delay` 批量，**延迟行情**（`stale=True`）|
| `xtquant` | ⏳ 待实现 | 迅投 QMT 的 `xtdata`，真 tick + 五档 → **实现在 alpha** |
| `level2` | ⏳ 待实现 | Level-2 逐笔委托/成交 → **实现在 alpha** |

## 关于 PE / PB

腾讯/新浪的 PE/PB **字段下标在不同接口变体（`qt.gtimg.cn` vs `web.sqt.gtimg.cn`）
并不一致**，本仓库里 `_etf_holdings._parse_tencent` 就把 47/48 当 52 周高低用。
**不猜下标**：本模块只解析**已在本仓库验证过**的价格类字段，
PE/PB/市值留给 `enrich_fundamentals()` 钩子（复用 `_publish_candidates` 那条
腾讯 `qt.gtimg` + 东财财务的链路），或由 alpha 侧的真实源直接给全。

> 换句话说：**行情归行情，基本面归基本面**，不在一个解析函数里混着猜。
"""
from __future__ import annotations

import time
from typing import Dict, List

from .interfaces import (CAP_HISTORY, CAP_REALTIME, CAP_SNAPSHOT, NotReadyError,
                         QuoteSource)
from .models import Quote
from .registry import register_quote

# 与项目其它模块一致的请求头（多个东财/腾讯模块都用这套）
_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/122.0 Safari/537.36"),
    "Referer": "https://finance.qq.com",
}
_TX_URL = "https://qt.gtimg.cn/q="
_SINA_URL = "https://hq.sinajs.cn/list="
_EM_URL = "https://push2delay.eastmoney.com/api/qt/ulist.np/get"
# 东财批量字段：f2现价 f3涨跌% f8换手 f12代码 f14名称 f15高 f16低 f17开 f18昨收
_EM_FIELDS = "f2,f3,f8,f12,f14,f15,f16,f17,f18"


def _norm6(code) -> str:
    """任意写法 → 6 位数字代码。"""
    import re
    c = re.sub(r"\D", "", str(code or ""))
    return c[-6:] if len(c) >= 6 else c


def _prefixed(code: str) -> str:
    """6 位代码 → sh/sz/bj 前缀写法。"""
    c = _norm6(code)
    if not c:
        return ""
    if c.startswith(("6", "9")):
        return "sh" + c
    if c.startswith(("0", "2", "3")):
        return "sz" + c
    if c.startswith(("4", "8", "92")):
        return "bj" + c
    return "sh" + c


@register_quote("tencent", caps={CAP_SNAPSHOT, CAP_REALTIME},
                note="腾讯 qt.gtimg.cn 批量行情（项目主力源，含 52 周高低）")
class TencentQuoteSource(QuoteSource):
    """腾讯行情源。批量接口，一次可查数百只（URL 长度限制内）。

    字段下标按本仓库 `_etf_holdings._parse_tencent` 的**已验证口径**取，
    不再自行推断新下标。
    """

    name = "tencent"
    capabilities = {CAP_SNAPSHOT, CAP_REALTIME}
    BATCH = 60

    def _fetch(self, codes: List[str]) -> Dict[str, Quote]:
        import requests
        out: Dict[str, Quote] = {}
        pre = [(c, _prefixed(c)) for c in codes if _norm6(c)]
        for i in range(0, len(pre), self.BATCH):
            chunk = pre[i:i + self.BATCH]
            url = _TX_URL + ",".join(p for _, p in chunk)
            try:
                r = requests.get(url, timeout=8, headers=_HEADERS)
                r.encoding = "gbk"
                text = r.text
            except Exception:
                continue
            out.update(self._parse(text))
        return out

    @staticmethod
    def _parse(text: str) -> Dict[str, Quote]:
        now = time.time()
        out: Dict[str, Quote] = {}
        for seg in (text or "").split(";"):
            seg = seg.strip()
            if not seg or "=" not in seg:
                continue
            pref, _, body = seg.partition("=")
            body = body.strip().strip('"')
            f = body.split("~")
            if len(f) < 49 or not body:
                continue
            try:
                code = _norm6(f[2] or pref)
                price = float(f[3])
                if price <= 0:                       # 停牌/无成交，丢弃
                    continue
                ts = now
                if len(f[30]) >= 14:                 # YYYYMMDDHHMMSS
                    try:
                        ts = time.mktime(time.strptime(f[30], "%Y%m%d%H%M%S"))
                    except Exception:
                        pass
                q = Quote(
                    code=code, name=f[1], price=price,
                    prev_close=float(f[4] or 0), open=float(f[5] or 0),
                    high=float(f[33] or 0), low=float(f[34] or 0),
                    volume=float(f[36] or 0) * 100,       # 腾讯给「手」
                    amount=float(f[37] or 0) * 10000,     # 腾讯给「万元」
                    change_pct=float(f[32] or 0),
                    turnover=float(f[38] or 0),
                    ts=ts, stale=False, source="tencent",
                )
                out[code] = q
            except (ValueError, IndexError):
                continue
        return out

    def snapshot(self, codes: List[str]) -> Dict[str, Quote]:
        self._require_connected()
        return self._fetch([_norm6(c) for c in codes])


@register_quote("sina", caps={CAP_SNAPSHOT, CAP_REALTIME},
                note="新浪 hq.sinajs.cn（腾讯失败时回落；需 Referer；无 52 周高低）")
class SinaQuoteSource(QuoteSource):
    """新浪行情源（备选）。字段：0名称 1今开 2昨收 3现价 4最高 5最低 … 8成交量 9成交额。"""

    name = "sina"
    capabilities = {CAP_SNAPSHOT, CAP_REALTIME}

    def snapshot(self, codes: List[str]) -> Dict[str, Quote]:
        self._require_connected()
        import requests
        pre = [_prefixed(c) for c in codes if _norm6(c)]
        if not pre:
            return {}
        hdr = dict(_HEADERS)
        hdr["Referer"] = "https://finance.sina.com.cn"
        out: Dict[str, Quote] = {}
        for i in range(0, len(pre), 60):
            try:
                r = requests.get(_SINA_URL + ",".join(pre[i:i + 60]), timeout=8, headers=hdr)
                r.encoding = "gbk"
                text = r.text
            except Exception:
                continue
            for seg in (text or "").split(";"):
                seg = seg.strip()
                if not seg or "=" not in seg:
                    continue
                key, _, body = seg.partition("=")
                body = body.strip().strip('"')
                f = body.split(",")
                if len(f) < 10 or not body:
                    continue
                try:
                    code = _norm6(key)
                    price = float(f[3])
                    prev = float(f[2])
                    if price <= 0 or prev <= 0:
                        continue
                    out[code] = Quote(
                        code=code, name=f[0], price=price, prev_close=prev,
                        open=float(f[1] or 0), high=float(f[4] or 0), low=float(f[5] or 0),
                        volume=float(f[8] or 0), amount=float(f[9] or 0),
                        change_pct=round((price / prev - 1) * 100, 2),
                        ts=time.time(), stale=False, source="sina",
                    )
                except (ValueError, IndexError):
                    continue
        return out


@register_quote("eastmoney", caps={CAP_SNAPSHOT},
                note="东财 push2delay（**延迟行情**，stale=True，不可用于精确撮合）")
class EastMoneyQuoteSource(QuoteSource):
    """东财延迟行情源。

    ⚠️ `capabilities` **故意不声明 CAP_REALTIME** —— `push2delay` 是延迟接口，
    虚拟交易若用它撮合会得到"能买到已经涨上去的价"这种假收益。
    消费方应检查 `CAP_REALTIME` 决定能否用于撮合。
    """

    name = "eastmoney"
    capabilities = {CAP_SNAPSHOT}

    def snapshot(self, codes: List[str]) -> Dict[str, Quote]:
        self._require_connected()
        import requests
        pre = [_prefixed(c) for c in codes if _norm6(c)]
        if not pre:
            return {}
        out: Dict[str, Quote] = {}
        for i in range(0, len(pre), 50):
            secids = ",".join(("1." if p.startswith("sh") else "0.") + p[2:]
                             for p in pre[i:i + 50])
            params = {"fltt": 2, "invt": 2, "fields": _EM_FIELDS, "secids": secids}
            try:
                r = requests.get(_EM_URL, params=params, timeout=8, headers=_HEADERS)
                diffs = ((r.json() or {}).get("data") or {}).get("diff") or []
            except Exception:
                continue
            for it in diffs:
                try:
                    code = _norm6(it.get("f12"))
                    price = float(it.get("f2") or 0)
                    if price <= 0:
                        continue
                    out[code] = Quote(
                        code=code, name=it.get("f14") or "", price=price,
                        prev_close=float(it.get("f18") or 0),
                        open=float(it.get("f17") or 0),
                        high=float(it.get("f15") or 0),
                        low=float(it.get("f16") or 0),
                        change_pct=float(it.get("f3") or 0),
                        turnover=float(it.get("f8") or 0),
                        ts=time.time(), stale=True, source="eastmoney-delay",
                    )
                except (ValueError, TypeError):
                    continue
        return out


@register_quote("xtquant", caps={CAP_SNAPSHOT, CAP_REALTIME, CAP_HISTORY},
                ready=False, tier="alpha",
                note="迅投 QMT xtdata（真 tick + 五档 + 历史K）—— 真实实现在 alpha")
class XtQuantQuoteSource(QuoteSource):
    """迅投 QMT 行情源 · **框架占位**。

    alpha 侧接入时需实现：
      - `connect()`：`xtdata.connect()`（需 QMT 客户端在运行、账户已开通）
      - `snapshot()`：`xtdata.get_full_tick(codes)` → 归一化成 Quote
      - `history()`：`xtdata.get_market_data_ex(period="1d")`
      - `subscribe()`：`xtdata.subscribe_quote(...)` 真推送
    并把本类搬到 alpha，此处保持未实现以便本仓库零券商依赖。
    """

    name = "xtquant"
    capabilities = {CAP_SNAPSHOT, CAP_REALTIME, CAP_HISTORY}

    def snapshot(self, codes: List[str]) -> Dict[str, Quote]:
        raise NotReadyError(
            "xtquant 行情源的真实实现放在 alpha（需 QMT 客户端 + 账户授权）。"
            "本仓库仅保留契约，请勿在此处补实现。")

    def history(self, code: str, start: str, end: str, period: str = "day") -> List[dict]:
        raise NotReadyError("xtquant 历史K的真实实现放在 alpha")
