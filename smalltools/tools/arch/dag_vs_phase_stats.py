"""DAG（三态链）vs 四相链 —— 2008-2026 成功率 / 盈亏比 回溯（2026-11-04）

数据源
------
`data/_phase_attr_{short,mid,long}.jsonl`（`phase_attr.py` 产出，226 个锚点/周期，
2008-01~2026-10 每月最后一个交易日，两链同数据同日跑）。每行含
`phase_orders` / `state3_orders`（当轮成交票）与 `fwd.{phase,state3}.{code}.{5,10,20}`
（前向 5/10/20 交易日收益，已按 close<=0 与 |日涨跌|>21% 过滤脏点）。

统计口径
--------
- **胜率** = 收益 > 0 的笔数 / 总笔数
- **盈亏比** = 平均盈利 / |平均亏损|（最常用的 profit factor 口径之一）
- **期望** = 平均每笔收益
- **开仓率** = 有成交的锚点数 / 总锚点数
- **等权净值** = 每轮把可用资金平均分给当轮所有票，逐轮复利

用法
----
    python smalltools/arch/dag_vs_phase_stats.py            # 出表 + 出图
    python smalltools/arch/dag_vs_phase_stats.py --fwd 20   # 只看 20 日口径
"""

# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_os.path.dirname(_HERE))   # smalltools 根（本文件在深度2子目录）
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import argparse
import json
import os
import statistics
import sys
import time

ROOT = _ROOT
DATA = os.path.join(ROOT, "data")
from util.prod_paths import review_dir  # noqa: E402
PERIODS = (("short", "短线", 5), ("mid", "中线", 20), ("long", "长线", 20))
NAMES = {"phase": "四相链", "state3": "三态链"}


def load_rows(period):
    p = os.path.join(DATA, "_phase_attr_%s.jsonl" % period)
    rows = []
    with open(p, encoding="utf-8") as f:
        for ln in f:
            ln = ln.strip()
            if ln:
                try:
                    rows.append(json.loads(ln))
                except Exception:
                    pass
    rows.sort(key=lambda r: r.get("asof") or "")
    return rows


RET_CAP = (100.0, -80.0)   # 20 日口径下 A 股几乎不可能出现 >+100% / <-80%（除次新/复牌）


def pick_fwd(row, chain, code, fwd):
    d = ((row.get("fwd") or {}).get(chain) or {}).get(code) or {}
    v = d.get(str(fwd))
    if v is None:
        return None
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    # 2026-11-04：kline_store 少数票有复权脏点，极端值会把「均值/净值」放大成假信号
    if v > RET_CAP[0] or v < RET_CAP[1]:
        return None
    return v


def stats(rows, chain, fwd):
    rets, rounds, opened, nav = [], 0, 0, 1.0
    per_round = []
    for r in rows:
        rounds += 1
        orders = r.get("%s_orders" % chain) or []
        rs = []
        for item in orders:
            code = item[0] if isinstance(item, (list, tuple)) else item
            v = pick_fwd(r, chain, code, fwd)
            if v is not None:
                rs.append(v)
                rets.append(v)
        if rs:
            opened += 1
            avg = sum(rs) / len(rs)
            per_round.append(avg)
            nav *= (1 + avg / 100.0)
    wins = [x for x in rets if x > 0]
    loss = [x for x in rets if x <= 0]
    return {
        "chain": chain,
        "fwd": fwd,
        "rounds": rounds,
        "opened": opened,
        "open_rate": round(100.0 * opened / rounds, 1) if rounds else 0,
        "n": len(rets),
        "win_rate": round(100.0 * len(wins) / len(rets), 1) if rets else None,
        "mean": round(statistics.mean(rets), 2) if rets else None,
        "median": round(statistics.median(rets), 2) if rets else None,
        "avg_win": round(statistics.mean(wins), 2) if wins else None,
        "avg_loss": round(statistics.mean(loss), 2) if loss else None,
        "pl_ratio": (round(abs(statistics.mean(wins) / statistics.mean(loss)), 2)
                     if wins and loss and statistics.mean(loss) != 0 else None),
        "nav": round(nav, 2),
        "round_mean": round(statistics.mean(per_round), 2) if per_round else None,
    }


def draw(res, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import rcParams
    rcParams["font.sans-serif"] = ["SimHei", "Microsoft YaHei", "DejaVu Sans"]
    rcParams["axes.unicode_minus"] = False
    fig, axes = plt.subplots(2, 2, figsize=(14, 9))
    metrics = [("win_rate", "胜率 %"), ("mean", "平均每笔收益 %"),
               ("pl_ratio", "盈亏比"), ("open_rate", "开仓率 %")]
    for ax, (key, title) in zip(axes.flat, metrics):
        labels, pv, lv = [], [], []
        for period, pname, _ in PERIODS:
            labels.append(pname)
            a = res[period].get("phase") or {}
            b = res[period].get("state3") or {}
            pv.append(a.get(key) or 0)
            lv.append(b.get(key) or 0)
        xs = range(len(labels))
        ax.bar([x - 0.2 for x in xs], pv, width=0.38, label="四相链", color="#1565C0")
        ax.bar([x + 0.2 for x in xs], lv, width=0.38, label="三态链", color="#EF6C00")
        ax.set_xticks(list(xs))
        ax.set_xticklabels(labels)
        ax.set_title(title)
        if key not in ("pl_ratio",):
            ax.axhline(0, color="#555", lw=1)
        ax.legend(fontsize=9)
    fig.suptitle("DAG（三态链）vs 四相链：2008-2026 全窗口回溯（226 锚点/周期，主板）",
                 fontsize=14)
    fig.tight_layout()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fig.savefig(path, dpi=130)
    print("图 → %s" % path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fwd", type=int, default=20)
    args = ap.parse_args()
    out = {"generated": time.strftime("%Y-%m-%d %H:%M:%S"), "fwd": args.fwd, "periods": {}}

    print("== DAG（三态链） vs 四相链 · 2008-2026 · 前向 %d 日 ==" % args.fwd)
    print("%-4s %-6s %5s %6s %7s %8s %8s %7s %8s"
          % ("周期", "链", "轮数", "开仓率", "笔数", "胜率%", "均值%", "盈亏比", "净值"))
    for period, pname, _ in PERIODS:
        rows = load_rows(period)
        out["periods"][period] = {}
        for chain in ("phase", "state3"):
            s = stats(rows, chain, args.fwd)
            out["periods"][period][chain] = s
            print("%-4s %-6s %5d %5.1f%% %6d %8s %8s %7s %8s"
                  % (pname, NAMES[chain], s["rounds"], s["open_rate"], s["n"],
                     s["win_rate"], s["mean"], s["pl_ratio"], s["nav"]))

    # 读入锚点范围
    r0 = load_rows("short")
    out["range"] = [r0[0].get("asof"), r0[-1].get("asof")] if r0 else []
    print("\n锚点范围: %s ~ %s（每周期 %d 个）" % (out["range"][0], out["range"][1], len(r0)))

    p = os.path.join(DATA, "stats", "dag_vs_phase_bt.json")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("数据 → %s" % p)
    draw(out["periods"], review_dir(
        "dag_vs_phase_%s.png" % time.strftime("%Y%m%d_%H%M%S")))


if __name__ == "__main__":
    main()
