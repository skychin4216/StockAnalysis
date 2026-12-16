# -*- coding: utf-8 -*-
"""## 券商通道：迅投 QMT（xtquant）—— `core.broker_api.qmt`（2026-09-26）

用户的券商支持 **QMT**，本模块是「按现有架构落地 QMT」的那一层：
`core/README.md` 约定真实券商实现放本仓库，入口即
`core.broker_api.get_trade_channel("qmt")`。

### 分工（不重复造轮子）
- **实际报单/查询**：复用 `smalltools/_trade_gateway.QmtGateway`（xtquant 已接好：
  `XtQuantTrader.connect / subscribe / order_stock / query_stock_positions / query_stock_asset`）。
- **本模块负责**：依赖与配置自检（**未就绪时明确报错，绝不静默**）、
  通道工厂、以及把「交易风控闸门」`smalltools/trade/trade_guard.py` 接到下单链路上。

### 一次性准备（用户侧）
1. 券商开通 QMT（迅投）权限，安装并登录 **QMT 客户端（极速交易终端）**；
2. `pip install xtquant`（或从 QMT 客户端目录拷贝 xtquant 包）；
3. 配置环境变量（三选一：环境变量 / CLI 参数 / `data/trade_guard.json` 无关）：
   - `QMT_PATH`     QMT 客户端 userdata_mini 目录，如 `C:\\国金QMT交易端\\userdata_mini`
   - `QMT_ACCOUNT`  资金账号
   - `TRADE_LIVE=1` 允许真实报单（否则一律 dry_run，只落盘）

### 安全默认（三层闸门）
1. `TradeGateway.dry_run=True`：只落盘不报单；
2. `TRADE_LIVE=1` 才解除 1；
3. 交易风控闸门（`data/trade_guard.json`）：`enabled / maxOrderQty / maxOrderPrice / dailyMaxOrders …`
   —— **真实下单前逐笔校验**，任一条不过即拒单并写明理由。

### 自检
    python -m core.broker_api.qmt --selftest      # 依赖/配置/连接/账号/持仓 逐项体检
    python -m core.broker_api.qmt --positions     # 查持仓（真实）
    python -m core.broker_api.qmt --guard         # 看风控闸门当前值
"""
from __future__ import annotations

import argparse
import json
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_SMALL = os.path.join(_ROOT, "smalltools")
for _p in (_SMALL,):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from securities import NotReadyError  # noqa: E402


def probe() -> dict:
    """体检（不连接，只查依赖与配置）→ 结构化结论，供 APK/CLI 展示。

    2026-12-16：接入 QMT 通道单一事实源 `core.broker_api.qmt_channels`，
    额外暴露三层能力（bridge/data/trade），避免"连不上 xtquant"被误解为"整套 QMT 坏了"。
    """
    out = {"xtquant": False, "path": "", "path_ok": False,
           "account": "", "live_env": os.environ.get("TRADE_LIVE") == "1",
           "ready": False, "hint": "", "channels": {}}
    try:
        import xtquant  # noqa: F401
        out["xtquant"] = True
    except Exception:                                        # noqa: BLE001
        out["hint"] = ("缺 xtquant：pip install xtquant，或把 QMT 客户端目录里的 "
                       "xtquant 包拷到 Python 环境")
        return out
    path = os.environ.get("QMT_PATH") or r"C:\国金QMT交易端\userdata_mini"
    out["path"] = path
    out["path_ok"] = os.path.isdir(path)
    out["account"] = os.environ.get("QMT_ACCOUNT") or ""
    # 2026-12-16：QMT_PATH / QMT_ACCOUNT 只对**直连**有意义，
    # 文件桥（orders.json）不需要它们。以前这里一失败就 early-return，
    # 于是「路径没配」被当成「整套 QMT 不可用」——判断点与事实错位。
    if not out["path_ok"]:
        out["hint"] = ("QMT_PATH 未指向 userdata_mini（直连需要，文件桥不需要）："
                       "设置环境变量 QMT_PATH")
    elif not out["account"]:
        out["hint"] = ("未配置资金账号 QMT_ACCOUNT（直连需要，文件桥不需要）："
                       "设置环境变量 QMT_ACCOUNT")
    out["ready"] = True
    if not out["live_env"]:
        out["hint"] = ("依赖与配置就绪；当前 TRADE_LIVE!=1 → 通道处于 dry_run（只落盘不报单）。"
                       "要真实交易需显式 TRADE_LIVE=1")
    # 2026-12-16：附上三层通道能力（文件桥 / xtdata / xttrader），供 UI 直接展示
    try:
        from core.broker_api.qmt_channels import qmt_channels
        _c = qmt_channels()
        out["channels"] = {
            "bridge_ok": _c.get("bridge_ok"), "data_ok": _c.get("data_ok"),
            "trade_ok": _c.get("trade_ok"), "preferred": _c.get("preferred"),
            "reason": _c.get("reason"),
        }
        if not _c.get("trade_ok") and _c.get("bridge_ok"):
            out["hint"] += ("｜注意：xttrader 直连不可用（%s），"
                            "下单/撤单走文件桥（orders.json/cancel_orders.json）。"
                            % (_c.get("trade", {}).get("error") or "未启用 xtquantservice"))
    except Exception:  # noqa: BLE001
        pass
    return out


def get_gateway(account_id: str = "", path: str = "", dry_run: bool = True):
    """取 QMT 网关（未就绪 → NotReadyError，带可执行指引）。"""
    info = probe()
    if not info["ready"]:
        raise NotReadyError("QMT 未就绪：%s" % (info["hint"] or "未知原因"))
    from trade import trade_gateway as tg # noqa: PLC0415
    # 2026-11-11 安全修复：不能让 TRADE_LIVE 反向解除调用方显式要求的 dry_run。
    # 未开 env → 一律 dry；开了 env 且调用方显式 dry_run=False → 才允许真实报单。
    return tg.build("qmt",
                    account_id=account_id or info["account"],
                    path=path or info["path"],
                    dry_run=(not info["live_env"]) or bool(dry_run))


def guard_snapshot() -> dict:
    """当前交易风控闸门（与 APK 远程面板同一份 data/trade_guard.json）。"""
    try:
        from trade import trade_guard as g # noqa: PLC0415
        return g.load()
    except Exception as e:                                   # noqa: BLE001
        return {"error": "读取风控闸门失败: %s" % e}


def selftest(verbose: bool = True) -> int:
    """逐项体检并打印；返回进程退出码（0=就绪）。"""
    info = probe()
    rows = [
        ("xtquant 依赖", info["xtquant"]),
        ("QMT 目录(%s)" % info["path"], info["path_ok"]),
        ("资金账号(%s)" % (info["account"] or "未配置"), bool(info["account"])),
        ("TRADE_LIVE=1", info["live_env"]),
    ]
    if verbose:
        print("=== QMT 通道自检 ===")
        for name, ok in rows:
            print("  %s %s" % ("✅" if ok else "❌", name))
        print("  风控闸门: %s" % json.dumps(guard_snapshot(), ensure_ascii=False))
    if not info["ready"]:
        if verbose:
            print("\n⚠️ 未就绪：%s" % info["hint"])
        return 2

    # 依赖与配置就绪 → 试连（只读操作，不下单）
    try:
        gw = get_gateway()
        gw.connect()
        pos = gw.positions() or []
        acc = gw.account() or {}
        if verbose:
            print("\n✅ 连接成功：持仓 %d 只，总资产 %s，可用 %s"
                  % (len(pos), acc.get("total_value"), acc.get("cash")))
            print("   模式: %s" % ("dry_run（只落盘）" if gw.dry_run else "**真实交易**"))
        return 0
    except Exception as e:                                   # noqa: BLE001
        if verbose:
            print("\n❌ 连接失败：%s" % e)
            print("   排查：① QMT 客户端是否已登录 ② QMT_PATH 是否指到 userdata_mini "
                  "③ 账号是否有该终端权限")
        return 3


def main() -> int:
    ap = argparse.ArgumentParser(description="QMT（迅投）交易通道自检/查询（core.broker_api.qmt）")
    ap.add_argument("--selftest", action="store_true", help="依赖/配置/连接/账号 逐项体检")
    ap.add_argument("--positions", action="store_true", help="查真实持仓")
    ap.add_argument("--guard", action="store_true", help="打印交易风控闸门当前值")
    ap.add_argument("--capabilities", action="store_true", help="列出已开放的 xtquant 原生接口")
    ap.add_argument("--security", action="store_true", help="实盘交易安全检测报告")
    ap.add_argument("--boll", default="", help="用 QMT 行情本地计算 BB/WR（零外部 API），如 sh600000")
    a = ap.parse_args()
    if a.capabilities:
        from .xtquant_full import capabilities
        print(json.dumps(capabilities(), ensure_ascii=False, indent=2))
        return 0
    if a.security:
        from core.trading.security import security_audit
        print(json.dumps(security_audit(), ensure_ascii=False, indent=2))
        return 0
    if a.boll:
        from core.algorithms.boll_signal import compute
        print(json.dumps(compute(a.boll, source="qmt"), ensure_ascii=False, indent=2))
        return 0
    if a.guard:
        print(json.dumps(guard_snapshot(), ensure_ascii=False, indent=2))
        return 0
    if a.positions:
        gw = get_gateway()
        gw.connect()
        print(json.dumps(gw.positions(), ensure_ascii=False, indent=2))
        return 0
    return selftest()


if __name__ == "__main__":
    sys.exit(main())
