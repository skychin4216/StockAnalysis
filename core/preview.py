# -*- coding: utf-8 -*-
"""core 层**预览接口**（只读，2026-11-05）。

用户诉求：「实现预览接口到 core，后续方便调用」。
本模块是上层（PC 守护 / exe GUI / APK 桥 / 未来的券商执行层）调竞价能力的**唯一入口**：

    from core import preview_auction_leaders, preview_auction_feed

    r = preview_auction_leaders()                       # 实时，自动降级
    r = preview_auction_leaders(offline=True, asof="2026-11-05")   # 离线回放/复盘
    r = preview_auction_leaders(codes=["sh600188"], save=True)      # 指定票 + 落台账

约定：
- **绝不写生产状态、绝不生成订单、绝不报单**。只是「看一眼」。
- `save=True` 只写 `data/_auction_leaders/*.jsonl` 台账（审计/复盘用），
  不影响 `dag_screen_latest.json` / 选股结果 / 持仓。
- 真要进订单，走 `smalltools/_auction_leader.direct_hits()` + `AutoQuant/usecase_screen.py`
  的合并分支（由环境变量 AUCTION_DIRECT 控制），与本预览接口解耦。
- 返回的 `capabilities` 必须被消费方读：`vol_ratio` 在免费源是 proxy、L2 才是真值。

分层：core.auction_feed（数据/wrapper）→ smalltools.screen.auction_leader（算法）→ core.preview（门面）。
"""
from __future__ import annotations

import os
import sys
from datetime import datetime
from typing import Optional, Sequence

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SMALL = os.path.join(_ROOT, "smalltools")
for _p in (_ROOT, _SMALL):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from .auction_feed import AuctionFeed, DEFAULT_CHAIN  # noqa: E402


def preview_auction_feed() -> dict:
    """只看数据源状态：谁可用、各自能力位、当前降级链。"""
    feed = AuctionFeed()
    return {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "chain": list(DEFAULT_CHAIN),
        "sources": feed.status(),
        "note": "broker_l2 未就绪会自动降到 eastmoney/tencent_l1，全挂降到 offline",
    }


def preview_auction_leaders(
    codes: Optional[Sequence[str]] = None,
    top: int = 10,
    asof: Optional[str] = None,
    offline: bool = False,
    save: bool = False,
    min_gap: Optional[float] = None,
    include_direct: bool = True,
) -> dict:
    """竞价龙头预览（只读）。

    参数
    ----
    codes     指定代码（None=全市场；免费全市场源取竞价涨幅前 300）
    top       返回前 N 只
    asof      离线回放日期 YYYY-MM-DD（offline=True 时生效）
    offline   强制离线（用 kline_store 的 open 回放 9:25 撮合价），任何时刻可跑
    save      落当日台账 data/_auction_leaders/YYYY-MM-DD.jsonl
    min_gap   只看竞价涨幅 ≥ 此值的票（None=不额外过滤）
    include_direct  附带「若开启直达会进订单」的名单（仍不真的生成订单）

    返回
    ----
    {
      asof, source, capabilities, degraded, errors,
      n, leaders[], by_sector{}, reference{}, source_status{},
      direct_preview[], ledger(可选)
    }
    """
    from screen import auction_leader as AL 

    # 2026-12-09 用户口径：**竞价必须是实时数据，禁止用 offline 回放冒充**。
    # offline 只在显式 offline=True（回测/预览）时使用；生产链路（09:25 台账）若实时源
    # 全挂则直接失败 → 上层不生成台账、不产出直达票（宁缺毋滥）。
    # 临时联调要放开兜底才设 AUCTION_ALLOW_OFFLINE=1。
    if offline:
        chain = ("offline",)
    elif os.environ.get("AUCTION_ALLOW_OFFLINE", "0") == "1":
        chain = DEFAULT_CHAIN
    else:
        chain = tuple(c for c in DEFAULT_CHAIN if c != "offline")
    feed = AuctionFeed(chain)
    snap = feed.fetch(codes=codes, asof=asof)
    rows = AL.score_quotes(snap.quotes, asof=snap.asof)
    if min_gap is not None:
        rows = [r for r in rows if r.get("gap_pct", -99) >= float(min_gap)]

    res = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "asof": snap.asof,
        "source": snap.source,
        "capabilities": snap.capabilities,
        "degraded": snap.degraded,
        "errors": snap.errors,
        "source_status": feed.status(),
        "n": len(rows),
        "leaders": rows[:top],
        "by_sector": AL.by_sector(rows[:60]),
        "reference": AL.reference(),
        "readonly": True,
        "note": "预览只读：不写生产状态、不生成订单。真正进订单见 AUCTION_DIRECT。",
    }
    if include_direct:
        # ★ 与生产 direct_hits() 同口径（手册 §40.5）：stable 层默认进订单，
        #   leader 层仅 AUCTION_DIRECT_LEADER=1 才放行。旧版只列 is_true_dragon()
        #   会误报「会进订单的名单」，且漏掉真正默认放行的粘合低吸层。
        ref = AL.reference()
        cap = 20
        try:
            cap = int(float(ref.get("max_direct", 20)))
        except Exception:
            pass
        prev, seen = [], set()
        for r in rows:
            c = r["code"]
            if c in seen:
                continue
            tier = ""
            if AL.is_stable_entry(r, ref):
                tier = "stable"
            elif AL.is_true_dragon(r, ref):
                tier = "leader"
            if not tier:
                continue
            seen.add(c)
            prev.append({
                "secid": c, "name": r.get("name") or "",
                "sector": r.get("sector") or "", "score": r.get("score", 0),
                "gap_pct": r.get("gap_pct"), "glue": r.get("glue"),
                "tier": tier, "enabled": tier == "stable",
                "reason": ("⏱竞价低吸直达(gap≥%s/粘合≤%s)" % (
                    ref.get("min_gap"), ref.get("stable_glue_max"))
                    if tier == "stable" else
                    "竞价龙头直达(默认关闭，需 AUCTION_DIRECT_LEADER=1)"),
            })
        res["direct_preview"] = prev[:cap]
        res["direct_policy"] = {
            "stable": "on (AUCTION_DIRECT=on 默认)",
            "leader": "off (AUCTION_DIRECT_LEADER=1 才开)",
            "note": "预览名单按打分结果推算；生产以当日台账 direct_hits() 为准",
        }
    if save:
        res["ledger"] = AL.record(rows, asof=snap.asof, top=50,
                                  source=snap.source, caps=snap.capabilities)
    return res
