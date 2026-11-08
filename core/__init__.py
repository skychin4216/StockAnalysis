"""core —— 量化交易核心层（2026-09-24 重组）。

把「券商接口 / 实盘记录 / 选股&回测算法 / 复盘」四类能力收口到统一命名空间，
供 exe/ 与 smalltools/ 直接引用，避免到处相对导入、避免把券商授权细节散落。

子包：
  core.broker_api  券商行情/交易接口（契约 + 真实实现入口）
  core.records     实盘/模拟持仓与交易记录（读写 + 落盘定位）
  core.algorithms  选股 / 回测 / 持仓评估算法
  core.review      复盘回溯（命中率、亏损诊断、归因）

迁移策略：先「收口引用」再「搬代码」。本层先以桥接方式复用现有
smalltools/securities/AutoQuant 的实现，待稳定后再把代码逐步迁入对应子包。

## 集合竞价能力（2026-11-05 新增）
  core.auction_feed  竞价数据源中间层 wrapper（券商 L2 / 东财 / 腾讯 L1 / 离线同形契约 + 降级）
  core.preview       只读预览接口（供 PC/exe/APK 桥/策略统一调用）

惰性导出，避免 `import core` 就把 requests/numpy 全部拉起来：
    from core import preview_auction_leaders, preview_auction_feed
    from core.auction_feed import AuctionFeed, AuctionQuote
"""
from __future__ import annotations

_LAZY = {
    "preview_auction_leaders": (".preview", "preview_auction_leaders"),
    "preview_auction_feed": (".preview", "preview_auction_feed"),
    "AuctionFeed": (".auction_feed", "AuctionFeed"),
    "AuctionQuote": (".auction_feed", "AuctionQuote"),
    "AuctionSnapshot": (".auction_feed", "AuctionSnapshot"),
    "get_auction_feed": (".auction_feed", "get_auction_feed"),
}

__all__ = list(_LAZY)


def __getattr__(name):
    hit = _LAZY.get(name)
    if not hit:
        raise AttributeError("module 'core' has no attribute %r" % name)
    import importlib
    mod, attr = hit
    val = getattr(importlib.import_module(mod, __name__), attr)
    globals()[name] = val
    return val


def __dir__():
    return sorted(set(globals()) | set(_LAZY))

