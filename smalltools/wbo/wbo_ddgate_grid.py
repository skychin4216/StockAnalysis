# -*- coding: utf-8 -*-
"""短线链「卖点逐条消融 + D 组总仓位回撤闸」网格（2026-11-30）。

回答两个问题：
1. **负贡献的卖出规则要不要直接删？**
   不能只看「该规则成交单的均收益」——止损单天然是负收益单（它就是在亏的时候卖）。
   必须做**逐条删掉的 A/B**：只看净值/MDD 是否变好。
   本脚本对 A 组（全规则）逐条删：止损、大盘急跌保护、放量大跌、KDJ+RSI，
   再做止损档位网格（-5/-10/-15 与无止损）。
2. **D 组净值高但回撤 70% 怎么办？**
   给 D 组加总仓位回撤闸：净值自峰值回撤 ≥ X% 时，新开仓资金 × 缩放（0=停开仓），
   网格 X ∈ {10,15,20,25,30}% × 缩放 {0, 50%}，看过闸后的净值/MDD 组合。
   另加 D+止损档位（D 组兜底到期单均 -20%，看止损能否砍掉这条尾巴）。

用法：python smalltools/wbo/wbo_ddgate_grid.py [--fresh] [--only 标签1,标签2]
输出：data/_stats/wbo_ddgate_grid.json（逐变体增量落盘，可断点续跑）
"""
from __future__ import print_function
import argparse
import io
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)
# 2026-12-02：smalltools 子目录重构后，裸名 import 需先注册一级子目录
from util import bootstrap as _bs_path # noqa: E402
_bs_path.ensure_path()
import wbo_managed_bt as M

OUT = os.path.join(ROOT, "data", "_stats", "wbo_ddgate_grid.json")

D_RULES = dict(maxhold=M.MAX_HOLD, bench=None, stop=None, wave=1, kdj=0, rsi=0, vol=0)
A_RULES = M.rules_of("A")


def _v(label, mode="A", dd=None, rules=None, desc=""):
    return {"label": label, "mode": mode, "dd": dd, "rules": rules, "desc": desc}


VARIANTS = [
    # ---- 0) 基线（应与 wbo_managed_bt.py 的 A 组完全一致，用于校验重构无副作用）----
    _v("A", "A", desc="A·全规则基线（止损-8%+大盘急跌-3%+KDJ/RSI+放量大跌+波峰拐）"),

    # ---- 1) 逐条删规则（消融）----
    _v("A_nostop", "A_nostop", desc="A 去掉止损-8%"),
    _v("A_nobench", "A_nobench", desc="A 去掉大盘急跌保护"),
    _v("A_novol", "A_novol", desc="A 去掉放量大跌"),
    _v("A_nokdj", "A_nokdj", desc="A 去掉 KDJ+RSI"),

    # ---- 2) 止损档位网格（其余规则不变）----
    _v("STOP_5", "STOP_5", desc="止损收紧到 -5%"),
    _v("STOP_10", "STOP_10", desc="止损放宽到 -10%"),
    _v("STOP_15", "STOP_15", desc="止损放宽到 -15%"),
    _v("STOP_0", "STOP_0", desc="完全不止损（等价 A_nostop，交叉校验）"),

    # ---- 3) D 组基线 + 总仓位回撤闸 ----
    _v("D", "D", desc="D·只留波峰拐（无防守规则，回撤最大）"),
    _v("D_dd10", "D", dd=(0.10, 0.0), desc="D + 净值回撤≥10% 停开新仓"),
    _v("D_dd15", "D", dd=(0.15, 0.0), desc="D + 净值回撤≥15% 停开新仓"),
    _v("D_dd20", "D", dd=(0.20, 0.0), desc="D + 净值回撤≥20% 停开新仓"),
    _v("D_dd25", "D", dd=(0.25, 0.0), desc="D + 净值回撤≥25% 停开新仓"),
    _v("D_dd30", "D", dd=(0.30, 0.0), desc="D + 净值回撤≥30% 停开新仓"),
    _v("D_dd15h", "D", dd=(0.15, 0.5), desc="D + 净值回撤≥15% 新仓资金减半"),
    _v("D_dd25h", "D", dd=(0.25, 0.5), desc="D + 净值回撤≥25% 新仓资金减半"),

    # ---- 4) D 组补止损（砍掉「兜底到期」那条长尾）----
    _v("D_stop12", "D", rules=dict(D_RULES, stop=0.12), desc="D + 止损-12%"),
    _v("D_stop15", "D", rules=dict(D_RULES, stop=0.15), desc="D + 止损-15%"),
    _v("D_stop20", "D", rules=dict(D_RULES, stop=0.20), desc="D + 止损-20%"),

    # ---- 5) 组合删减：单删赢家叠加（消融是单变量的，结论要能叠加才可用）----
    _v("A_ns_nb", "A", rules=dict(A_RULES, stop=None, bench=None),
       desc="A 去止损 + 去大盘急跌保护"),
    _v("A_ns_nb_nk", "A", rules=dict(A_RULES, stop=None, bench=None, kdj=0, rsi=0),
       desc="A 去止损 + 去大盘保护 + 去KDJ/RSI"),
    _v("A_opt", "A", rules=dict(A_RULES, stop=None, bench=None, kdj=0, rsi=0, vol=0),
       desc="A 只留波峰拐+30日兜底（= D 的规则集，交叉校验应等于 D）"),

    # ---- 6) 减仓式风控（用户口径：不一次性清仓，先减半做T，趋势坏了才清）----
    _v("A_half", "A_half", desc="A 规则不变，但每次卖出只卖一半（隔离减半 vs 清仓）"),
    _v("P", "P", desc="P·技术减仓：MA20下行破位→清；大盘急跌/浮亏MACD死叉/波峰拐→减半；硬止损-15%兜底"),
    _v("P_soft", "P_soft", desc="P 软档：MA20 破位只减半，跌破 MA60 才清"),
    _v("P_wave", "P_wave", desc="P 仅波峰拐+趋势破位+硬止损（去掉大盘/动量触发）"),
    _v("P_nohard", "P_nohard", desc="P 去掉 -15% 硬止损（验证硬止损是否还需保留）"),
]


def run_one(D_, spec):
    t0 = time.time()
    tr, curve, mdd, exp = M.run_sim(
        spec["mode"], D_["full"], D_["dates"], D_["bench"], D_["picks"],
        D_["stock_idx"], D_["picks_flat"], D_["sorted_dates"],
        dd=spec["dd"], rules=spec["rules"])
    st = M.stats_of([x["ret"] for x in tr])
    st["nav_final"] = round(curve[-1], 4) if curve else 1.0
    st["mdd"] = round(mdd, 4)
    st["exposure"] = round(exp, 4)
    st["n_anchors_hit"] = len(set(x["buy"] for x in tr))
    by_reason = {}
    for x in tr:
        by_reason.setdefault(x["reason"], []).append(x["ret"])
    st["by_reason"] = {k: M.stats_of(v) for k, v in by_reason.items()}
    st["secs"] = round(time.time() - t0, 1)
    return st


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fresh", action="store_true")
    ap.add_argument("--only", default="")
    a = ap.parse_args()

    done = {}
    if os.path.exists(OUT) and not a.fresh:
        try:
            done = json.load(io.open(OUT, encoding="utf-8")).get("variants", {})
            print("续跑：已有 %d 个变体结果" % len(done))
        except (ValueError, OSError):
            done = {}
    only = set(x.strip() for x in a.only.split(",") if x.strip())

    todo = [v for v in VARIANTS if v["label"] not in done and (not only or v["label"] in only)]
    if not todo:
        print("无待跑变体")
        report(done)
        return
    t_all = time.time()
    D_ = M.load_all()
    print("待跑 %d 个变体（已完成 %d）" % (len(todo), len(done)))
    for i, spec in enumerate(todo, 1):
        st = run_one(D_, spec)
        done[spec["label"]] = dict(st, desc=spec["desc"], dd=spec["dd"],
                                   mode=spec["mode"])
        print("[%d/%d] %-12s n=%-5d 胜%5.1f%% 均%+6.2f%% PF=%-6s 净值%6.2f MDD%5.1f%% 仓位%4.1f%%  %.0fs"
              % (i, len(todo), spec["label"], st["n"], st.get("win", 0) * 100,
                 st.get("avg", 0), st.get("pf"), st["nav_final"], st["mdd"] * 100,
                 st.get("exposure", 0) * 100, st["secs"]))
        with io.open(OUT, "w", encoding="utf-8") as f:
            json.dump({"name": "短线链卖点消融 + D 组回撤闸网格",
                       "cmd": "python smalltools/wbo/wbo_ddgate_grid.py",
                       "anchors": len(D_["ans"]), "variants": done,
                       "elapsed_s": round(time.time() - t_all, 1)},
                      f, ensure_ascii=False, indent=2)
    print("总耗时 %.1f 分钟 → %s" % ((time.time() - t_all) / 60, OUT))
    report(done)


def report(done):
    print("\n%-12s %5s %7s %8s %7s %8s %7s" % ("变体", "n", "胜率", "均收益", "PF", "净值", "MDD"))
    for spec in VARIANTS:
        st = done.get(spec["label"])
        if not st:
            continue
        print("%-12s %5d %6.1f%% %+7.2f%% %7s %8.2f %6.1f%%"
              % (spec["label"], st["n"], st.get("win", 0) * 100, st.get("avg", 0),
                 st.get("pf"), st["nav_final"], st["mdd"] * 100))


if __name__ == "__main__":
    main()
