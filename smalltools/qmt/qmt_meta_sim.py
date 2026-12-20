# -*- coding: utf-8 -*-
"""WBO_Meta 策略 PC 侧模拟自检（不依赖 QMT 客户端，2026-12-07）。

用途：
  1. 用 mock ContextInfo 强制运行 core/qmt/WBO_Meta.py 的 init()/handlebar()/meta_poll()，
     验证中文日志、111 个 API 探测、可转债票池与 600s 节流；
  2. 导出到独立目录（默认 output/qmt_meta_sim/），**绝不覆盖 QMT 独占写的
     data/qmt_bridge/meta_full_export.json / cb_export.json**；
  3. --runs N 模拟多轮（重置 meta_last_poll 绕过节流）；
  4. --cb-codes 写 cb_request.json，验证可转债票池分支。

用法：
    python smalltools/qmt/qmt_meta_sim.py
    python smalltools/qmt/qmt_meta_sim.py --runs 2 --cb-codes 113050.SH 123138.SZ

注意：本脚本是「模拟」，目的是验证策略文件逻辑与日志可读性；
QMT 里真正导出仍需用户在模型交易界面重新运行 v20261207a 版策略。
"""
from __future__ import annotations

import argparse
import contextlib
import importlib.util
import io
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
META_SRC = os.path.join(ROOT, "core", "qmt", "WBO_Meta.py")
DEFAULT_BRIDGE = os.path.join(ROOT, "output", "qmt_meta_sim")


class FakeContextInfo:
    """模拟 QMT 注入的 ContextInfo：未实现的接口返回 None → 探测记 missing。

    显式实现的少数只读接口返回确定性假数据，便于验证 api_ok 分支；
    不下单、不连账户、不订阅行情。
    """

    def __init__(self, period: str = "1d"):
        self.period = period
        self.cycle = period
        self.meta_last_poll = 0.0
        self.meta_hb_last = 0.0
        self.run_time_calls: list = []

    def run_time(self, *args, **kwargs):
        self.run_time_calls.append(args)

    def __getattr__(self, name):
        return None

    def get_stock_name(self, code, *a):
        return {"000001.SZ": "平安银行"}.get(code, code)

    def get_last_close(self, code, *a):
        return 11.23

    def get_last_volume(self, code, *a):
        return 123456

    def get_instrument_detail(self, code, *a):
        return {"code": code, "name": "模拟合约"}

    def get_instrumentdetail(self, code, *a):
        return {"code": code}

    def get_all_subscription(self, *a):
        return []

    def get_trading_dates(self, *a):
        return ["20261204", "20261207"]

    def get_sector(self, *a):
        return ["沪深A股"]

    def get_stock_list_in_sector(self, *a):
        return []

    def get_universe(self, *a):
        return []

    def get_commission(self, *a):
        return {"rate": 0.0003}

    def get_slippage(self, *a):
        return {"slippage": 0.0}


def load_meta_module():
    spec = importlib.util.spec_from_file_location("wbo_meta_sim", META_SRC)
    assert spec and spec.loader, "无法加载 %s" % META_SRC
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _patch(mod, bridge: str):
    mod._bridge_dir = lambda: bridge
    # 强制禁用真实 xtquant：PC 侧若装了 xtquant，探测会去连 miniqmt 服务而卡住。
    mod._xd_cache = False
    mod._xt_cache = False
    # QMT 注入到策略命名空间的全局函数（模拟只读实现）
    mod.get_full_tick = lambda codes: {c: {"last": 100.0, "askPrice": [100.1]} for c in codes}
    mod.get_trade_detail_data = lambda *a: []
    mod.get_sector_list = lambda *a: ["沪深A股"]
    mod.get_sector_info = lambda *a: {"name": "沪深A股"}


def _read_json(path):
    try:
        return json.load(io.open(path, encoding="utf-8"))
    except Exception as e:
        return {"_error": str(e)}


def main():
    ap = argparse.ArgumentParser(description="WBO_Meta 策略 PC 侧模拟自检")
    ap.add_argument("--bridge-dir", default=DEFAULT_BRIDGE, help="模拟导出目录（不碰 QMT 桥接文件）")
    ap.add_argument("--runs", type=int, default=1, help="模拟轮数（每轮重置节流）")
    ap.add_argument("--cb-codes", nargs="+", default=None, help="写入 cb_request.json 的可转债代码")
    args = ap.parse_args()

    if not os.path.isfile(META_SRC):
        print("❌ 找不到 %s" % META_SRC)
        return 2
    bridge = os.path.abspath(args.bridge_dir)
    os.makedirs(bridge, exist_ok=True)
    for name in ("meta_full_export.json", "cb_export.json"):
        p = os.path.join(bridge, name)
        if os.path.isfile(p):
            os.remove(p)
    if args.cb_codes:
        with io.open(os.path.join(bridge, "cb_request.json"), "w", encoding="utf-8") as f:
            json.dump({"codes": args.cb_codes}, f, ensure_ascii=False)

    mod = load_meta_module()
    _patch(mod, bridge)
    ctx = FakeContextInfo(period="1d")
    print("=" * 72)
    print("WBO_Meta 模拟运行｜源码 %s" % META_SRC)
    print("导出目录 %s（与 data/qmt_bridge 隔离）｜模拟轮数 %d" % (bridge, args.runs))
    print("=" * 72)

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        mod.init(ctx)
        for i in range(max(1, args.runs)):
            ctx.meta_last_poll = 0.0     # 绕过 600s 节流，模拟下一轮
            ctx.meta_hb_last = 0.0
            mod.handlebar(ctx)
    logs = buf.getvalue().splitlines()
    for line in logs:
        print("  " + line[:220])

    meta = _read_json(os.path.join(bridge, "meta_full_export.json"))
    cb = _read_json(os.path.join(bridge, "cb_export.json"))
    print("-" * 72)
    print("meta_full_export.json : probes=%s counts=%s elapsed=%ss" % (
        meta.get("probes"), meta.get("counts"), meta.get("elapsed_sec")))
    print("cb_export.json        : count=%s source=%s api_ok=%d" % (
        cb.get("count"), cb.get("source"), len(cb.get("api_ok") or {})))
    cn = [l for l in logs if "[" in l and any("\u4e00" <= ch <= "\u9fff" for ch in l)]
    print("中文日志行数          : %d / %d" % (len(cn), len(logs)))
    print("run_time 注册         : %d 次" % len(ctx.run_time_calls))
    # 2026-12-20：WBO_Meta 为秒开默认走 quick 模式（12 项快探测），
    # 111 项全量探测只在 --full 时出现；两种模式都算出有效模拟通过。
    probes_ok = (meta.get("probes") == 111 or
                 (meta.get("mode") == "quick" and (meta.get("probes") or 0) >= 12))
    ok = (probes_ok and "counts" in meta
          and cb.get("trade_gate", {}).get("enabled") is False and cn)
    print("结果                  : %s" % ("✅ 模拟通过" if ok else "❌ 模拟未通过"))
    print("-" * 72)
    print("提示：QMT 里真正生效仍需重新粘贴 v20261207a 并在「模型交易」运行；")
    print("      第二个模型的 handlebar 实测不持续触发，init 首导出是唯一稳定来源。")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
