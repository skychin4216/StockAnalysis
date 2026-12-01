# -*- coding: utf-8 -*-
"""证券接口 · **契约导出**（三端共用的单一事实源）。

## 要解决的问题（用户 2026-09-22）

> 「我在 smalltools/securities/ 新增 API，apk 和 exe 能够通用么？我需要 smalltool/exe/apk 共用」

现实约束：

| 端 | 语言 | 能否直接 import 本包 |
|---|---|---|
| smalltools（PC 脚本）| Python | ✅ |
| exe（AutoQuant 打包）| Python | ✅（同一运行时）|
| **APK** | Kotlin | ❌ |

所以「一份代码三端跑」在技术上不成立。**能共用的是「契约」，不是「实现」。**

## 本仓库已有的同款范式

`app/src/main/assets/usecases/*.xml` —— 规则定义单一事实源，
PC 的 `usecase_pipeline.py` 与 APK 的 Kotlin 节点**各自实现、同读一份 XML**。
`securities` 沿用这套：把模型字段、能力标签、接口清单**导出成 JSON**，
放进 assets，三端读同一份。

## 落地方式

```bash
python _vpaper.py --contract          # 导出到 assets
```

产物：

```
app/src/main/assets/data/securities_contract.json   ← 单一事实源（APK 与 PC 都读它）
```

APK 侧据此：
- 校验中继收到的 `Quote/Order/Fill` JSON 字段是否齐全
- 决定 UI 显示什么（`capabilities` 里有 `realtime` 才显示「实时」标记）
- 未知接口名给出明确提示，而不是静默失败

## 三端分工（重要）

**实现只在两处，APK 不直连券商**：

    PC  smalltools/securities/   ← 契约实现（行情源/通道），exe 复用
    PC  alpha 工程               ← 真实券商实现（QMT/CTP/柜台）
    APK                          ← **不直连**，经中继消费归一化 JSON

理由：
1. 券商账号/授权**只能在一处**（安全与合规）
2. 现有仓库本就是「PC 桥 + APK 消费」模式（`_bridge_daemon` / COS 中继）
3. Android 上跑不了 QMT/CTP 这类桌面端行情与柜台库

> 换句话说：**APK 要「共用」的不是行情源代码，而是数据格式与能力声明。**
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import MISSING, fields
from typing import Dict, List

from . import QUOTE_SOURCES, TRADE_CHANNELS, describe_all
from .interfaces import (CAP_CANCEL, CAP_HISTORY, CAP_LEVEL2, CAP_LIVE,
                         CAP_QUERY_ACCOUNT, CAP_QUERY_POSITION, CAP_REALTIME,
                         CAP_SNAPSHOT, CAP_SUBMIT, CAP_TICK)
from .models import Account, Fill, Order, Position, Quote, TradeRecord

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(_HERE))
CONTRACT_PATH = os.path.join(
    _ROOT, "app", "src", "main", "assets", "data", "securities_contract.json")

# 数据类型 → py 类型到跨语言类型名的映射（Kotlin 侧可直接对照）
_TYPE_MAP = {float: "number", int: "int", str: "string", bool: "bool"}


def _fields_of(cls) -> List[dict]:
    """dataclass → [{name, type, default, required}]（跨语言可读）。"""
    out = []
    for f in fields(cls):
        has_default = f.default is not MISSING or f.default_factory is not MISSING
        d = f.default if f.default is not MISSING else None
        out.append({
            "name": f.name,
            "type": _TYPE_MAP.get(f.type, "any") if isinstance(f.type, type) else "any",
            "required": not has_default,
            "default": d if isinstance(d, (int, float, str, bool, type(None))) else None,
        })
    return out


def build_contract() -> Dict:
    """生成契约 dict（确定性输出：同代码同结果，便于 diff 与 CI 校验）。"""
    caps = {
        "quote": sorted([CAP_SNAPSHOT, CAP_TICK, CAP_LEVEL2, CAP_REALTIME, CAP_HISTORY]),
        "channel": sorted([CAP_SUBMIT, CAP_CANCEL, CAP_QUERY_POSITION,
                           CAP_QUERY_ACCOUNT, CAP_LIVE]),
    }
    caps_desc = {
        CAP_SNAPSHOT: "支持批量快照（最基本）",
        CAP_TICK: "支持逐笔/推送订阅",
        CAP_LEVEL2: "支持 Level-2 盘口",
        CAP_REALTIME: "真·实时（**未声明即视为延迟行情，虚拟交易拒绝用它撮合**）",
        CAP_HISTORY: "支持历史K线",
        CAP_SUBMIT: "支持报单",
        CAP_CANCEL: "支持撤单",
        CAP_QUERY_POSITION: "支持查持仓",
        CAP_QUERY_ACCOUNT: "支持查账户",
        CAP_LIVE: "支持真实报单（未声明 = 仅虚拟/模拟）",
    }
    return {
        "_comment": "由 smalltools/securities/contract.py 生成，请勿手改；"
                    "改契约请改代码后重跑 `python _vpaper.py --contract`",
        "version": 1,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "conventions": {
            "price_unit": "元",
            "qty_unit": "股",
            "amount_unit": "元",
            "pct_unit": "%（-1.25 表示 -1.25%）",
            "ts_unit": "秒级 Unix 时间戳",
            "code_format": "6 位数字（600111），不带 sh/sz 前缀",
            "board_limit_ratio": {
                "创业板/科创板(300/301/302/688/689)": 0.20,
                "北交所(83/87/43/92)": 0.30,
                "主板(其余)": 0.10,
            },
        },
        "models": {
            "Quote": _fields_of(Quote),
            "Order": _fields_of(Order),
            "Fill": _fields_of(Fill),
            "Position": _fields_of(Position),
            "Account": _fields_of(Account),
            "TradeRecord": _fields_of(TradeRecord),
        },
        "status_enums": {
            "Fill.status": ["filled", "rejected", "pending", "cancelled"],
            "Order.side": ["buy", "sell"],
            "Order.order_type": ["limit", "market"],
        },
        "capabilities": {"groups": caps, "desc": caps_desc},
        "registry": describe_all(),
        "endpoints": {
            "quote_source": {
                "class": "QuoteSource",
                "required": ["snapshot(codes) -> {code: Quote}"],
                "optional": ["connect()", "close()", "subscribe(codes, on_quote)",
                             "history(code, start, end, period)"],
            },
            "trade_channel": {
                "class": "TradeChannel",
                "required": ["submit(orders, reason) -> [Fill]"],
                "optional": ["cancel(order_ref) -> Fill", "positions() -> [Position]",
                             "account() -> Account"],
            },
        },
        "apk_integration": {
            "mode": "relay_only",
            "desc": "APK **不直连券商**，经 PC→APK 中继箱消费归一化 JSON。"
                    "本契约用于字段校验、能力展示与错误提示对齐。",
            "relay": {
                "push_box": "stockanalysis/bridge/pc/push/{deviceId}/",
                "reply_box": "stockanalysis/bridge/pc/replies/{deviceId}/",
            },
        },
    }


def export(path: str = CONTRACT_PATH, quiet: bool = False) -> str:
    """导出契约 JSON 到 assets（三端共用）。返回写入路径。"""
    data = build_contract()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    if not quiet:
        n = len(data["registry"])
        print("已导出契约 → %s" % path)
        print("  模型 %d 个 / 能力标签 %d 个 / 注册接口 %d 个"
              % (len(data["models"]), sum(len(v) for v in data["capabilities"]["groups"].values()), n))
        print("  ready 接口: %s"
              % ", ".join(r["name"] for r in data["registry"] if r["ready"]))
    return path


if __name__ == "__main__":
    export()
