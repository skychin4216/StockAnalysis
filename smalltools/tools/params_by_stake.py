# -*- coding: utf-8 -*-
"""三态参数视图：`{stake}/{period}/{param}`（2026-11-01）。

## 为什么做成嵌套

用户口径：**大盘（涨/跌/震荡）放最外层，里面才是具体选股参数**，回溯时先按当天大盘
锁定哪一块，再按周期找参数，一眼能找到对应 usecase。

```
data/_params_by_stake.json
{
  "bullish":     { "short": {...}, "mid": {...}, "long": {...} },
  "oscillation": { "short": {...}, "mid": {...}, "long": {...} },
  "bearish":     { "short": {...}, "mid": {...}, "long": {...} }
}
```

## 为什么不动 backtest_params.json

`data/backtest_params.json` 是 PC 选股/回测的**唯一参数源**（`dag.dag_selection.py`、
`walk_forward.py`、`weekly_refit.py` 都读它，且 `_weekly_refit` 会回写）。
改它的结构 = 同时改三个消费方，风险大。
所以本模块只做**只读派生视图**：基础值取 `backtest_params.json`，
三态覆盖值取 9 个 usecase 的 `<config>`（stopLossPct / takeProfitPct / positionCap /
maxHoldings / holdingPeriod）。

## 用法

  python smalltools/params_by_stake.py --build     # 生成 data/_params_by_stake.json
  python smalltools/params_by_stake.py --show      # 打印当前视图
  python smalltools/params_by_stake.py --look bullish short   # 查某一块
  python smalltools/params_by_stake.py --build --merge-live    # 顺带并入 backtest_params 最新值
"""
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import argparse
import json
import os
import sys
import xml.etree.ElementTree as ET

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass
ROOT = _ROOT
DATA = os.path.join(ROOT, "data")
UDIR = os.path.join(ROOT, "app", "src", "main", "assets", "usecases")

OUT = os.path.join(DATA, "_params_by_stake.json")
BASE_PARAMS = os.path.join(DATA, "backtest_params.json")

STAKES = ("bullish", "oscillation", "bearish")
PERIODS = ("short", "mid", "long")
STAKE_CN = {"bullish": "上升期", "oscillation": "震荡期", "bearish": "下跌期"}
PERIOD_CN = {"short": "短线", "mid": "中线", "long": "长线"}


def usecase_cfg(period, stake):
    """读 9 个薄壳 usecase 的 <config>。"""
    p = os.path.join(UDIR, "phase_%s_%s_usecase.xml" % (period, stake))
    if not os.path.exists(p):
        return {}
    try:
        root = ET.parse(p).getroot()
    except Exception:  # noqa: BLE001
        return {}
    cfg = {}
    for c in root.findall("config/param"):
        cfg[c.get("name")] = c.get("value")
    return cfg


def _num(v):
    try:
        f = float(v)
        return int(f) if f == int(f) else f
    except Exception:  # noqa: BLE001
        return v


def build(merge_live=True):
    base = {}
    if merge_live and os.path.exists(BASE_PARAMS):
        try:
            base = json.load(open(BASE_PARAMS, encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001
            base = {}

    # 基础参数里挑「每周期一份」的键（backtest_params 是 flat 的 module->params）
    out = {}
    for st in STAKES:
        out[st] = {}
        for per in PERIODS:
            cfg = usecase_cfg(per, st)
            block = {
                "_meta": {
                    "stake": st, "stake_cn": STAKE_CN[st],
                    "period": per, "period_cn": PERIOD_CN[per],
                    "usecase": "phase_%s_%s" % (per, st),
                    # 2026-11-01：四相已拆成 5 个层文件（三个周期共用同一套），
                    # 旧名 phase_select_<period>_pipeline.xml 已不存在，别再按它找文件。
                    "pipeline": "phase_a_prior+phase_b_screen+phase_c_score+phase_d_veto+phase_e_exec",
                    "note": "三态=参数，周期=结构；先按 stake 锁定块，再按 period 取参数",
                },
                "positionCap": _num(cfg.get("positionCap")),
                "stopLossPct": _num(cfg.get("stopLossPct")),
                "takeProfitPct": _num(cfg.get("takeProfitPct")),
                "maxHoldings": _num(cfg.get("maxHoldings")),
                "maxStocksPerStrategy": _num(cfg.get("maxStocksPerStrategy")),
                "holdingPeriod": cfg.get("holdingPeriod"),
                "orderType": cfg.get("orderType"),
            }
            # 并入 backtest_params 的拟合值（同一 module 名优先），保持「唯一参数源」不变
            for k, v in (base.get(per) or {}).items():
                block.setdefault(k, v)
            out[st][per] = block

    json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    return out


def show(view=None, stake=None, period=None):
    view = view or json.load(open(OUT, encoding="utf-8"))
    if stake:
        view = {stake: view.get(stake, {})}
    print("%-14s %-8s %-10s %-10s %-10s %s"
          % ("stake/period", "仓位上限", "止损%", "止盈%", "持仓数", "usecase"))
    print("-" * 78)
    for st, block in view.items():
        for per, b in block.items():
            if period and per != period:
                continue
            meta = b.get("_meta") or {}
            print("%-14s %-8s %-10s %-10s %-10s %s"
                  % ("%s/%s" % (st, per), b.get("positionCap"), b.get("stopLossPct"),
                     b.get("takeProfitPct"), b.get("maxHoldings"),
                     meta.get("usecase")))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--build", action="store_true")
    ap.add_argument("--merge-live", action="store_true", default=True)
    ap.add_argument("--show", action="store_true")
    ap.add_argument("--look", nargs=2, metavar=("STAKE", "PERIOD"))
    args = ap.parse_args()

    if args.build or not os.path.exists(OUT):
        v = build()
        print("已生成:", OUT)
        show(v)
    elif args.look:
        v = json.load(open(OUT, encoding="utf-8"))
        print(json.dumps(v.get(args.look[0], {}).get(args.look[1], {}),
                         ensure_ascii=False, indent=2))
    else:
        show()


if __name__ == "__main__":
    main()
