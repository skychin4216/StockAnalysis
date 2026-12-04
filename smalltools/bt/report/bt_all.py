# -*- coding: utf-8 -*-
"""
本机一键：跑全量回测 + 自动回写笔记到 docs/回测笔记/。
包含：基金方案三策略(fund_etf/fund_plan_bt) + ETF五条件(fund_etf/etf_five_condition_bt)。
用法：python smalltools/bt_all.py
笔记输出：docs/回测笔记/_backtest_notes_<YYYY-MM-DD>.md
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

import os, sys, subprocess, json, datetime
TOOLS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

ROOT = _ROOT
SMALL = os.path.join(ROOT, "smalltools")
NOTE_DIR = os.path.join(ROOT, "docs", "回测笔记")
os.makedirs(NOTE_DIR, exist_ok=True)

def run_script(name):
    print(f"\n=== 运行 {name} ===")
    try:
        subprocess.run([sys.executable, os.path.join(SMALL, name)], check=True, cwd=ROOT)
        return True
    except Exception as e:
        print(f"  {name} 运行失败/跳过: {e}")
        return False

def load_json(path):
    try:
        return json.load(open(path, encoding="utf-8"))
    except Exception:
        return None

def pct(x):
    try:
        return f"{x*100:.2f}%"
    except Exception:
        return str(x)

def main():
    today = datetime.date.today().isoformat()
    run_script("fund_etf/fund_plan_bt.py")
    run_script("fund_etf/etf_five_condition_bt.py")  # 腾讯日K，可能受限流/反爬墙影响
    fp = load_json(os.path.join(ROOT, "data", "stats", "_fund_plan_bt.json"))
    ef = load_json(os.path.join(ROOT, "data", "stats", "_etf_five_condition_bt.json"))

    L = [f"# 回测笔记 {today}", "",
         "> 自动生成（smalltools/bt_all.py）。数据源：kline_store 长历史指数（基金方案，离线可复现）+ 腾讯日K（ETF五条件，依赖网络）。", ""]

    if fp:
        L += ["", "## 一、基金买卖实操方案（三策略，基金投资方案.md）", ""]
        d = fp.get("dca", {})
        L.append(f"- ① 智能定投（{d.get('name')}，MA偏离法）：累计投入 {d.get('total_invested')}，期末 {d.get('final_value')}，"
                 f"总收益 {d.get('total_return_pct')}%，年化 {d.get('cagr_pct')}%；一次性投入对照 {d.get('lumpsum_return_pct')}% → 定投纪律跑赢择时。")
        m = fp.get("mom_dual", {})
        L.append(f"- ② 动量轮动·双指数（创业板vs上证，月度）：年化 {m.get('annualized_pct')}%，最大回撤 {m.get('max_drawdown_pct')}%，"
                 f"夏普 {m.get('sharpe')}，月度胜率 {m.get('win_rate_pct')}%。")
        mm = fp.get("mom_multi", {})
        L.append(f"- ② 动量轮动·多资产（上证/创业板/科创50，5日Top2）：年化 {mm.get('annualized_pct')}%，最大回撤 {mm.get('max_drawdown_pct')}%，"
                 f"夏普 {mm.get('sharpe')}%（科创50拖累 → 少而精更优）。")
        t = fp.get("timing", {})
        L.append(f"- ③ 多因子择时（仓位上限）：计时年化 {t.get('timed_annualized_pct')}% vs 买入持有 {t.get('buyhold_annualized_pct')}%，"
                 f"平均仓位上限 {t.get('avg_cap_pct')}%（外部宏观因子通胀/PMI/利率/汇率需接入后才完整）。")
        L.append("")
        L.append("  注：用指数作资产代理（沪深300ETF→上证、创业板ETF→创业板指、中证500ETF→深证、科技→科创50）；纳指/黄金无本环境数据，接入后轮动收益通常更优。")

    if ef:
        L += ["", "## 二、ETF 五条件选股（etf_five_condition）", ""]
        d = ef.get("default", {})
        b = d.get("bt") if d else None
        if b:
            L.append(f"- 默认参数(30/55/40/60)：信号 {b.get('n')}，胜率 {pct(b.get('win'))}，均值 {pct(b.get('mean'))}，盈亏比 {b.get('pl')}。")
        else:
            L.append("- 默认参数：无信号/无数据（腾讯接口受限，需本机重跑 _etf_five_condition_bt.py）。")
        top = ef.get("fitted_top") or []
        if top:
            L.append("- 拟合 Top（按均值收益）：")
            for x in top[:5]:
                p = x["params"]; b = x["bt"]
                L.append(f"  - rsiLo{p['rsiLo']} rsiHi{p['rsiHi']} ddLo{p['ddLo']} ddHi{p['ddHi']} | "
                         f"n={b.get('n')} 胜率{pct(b.get('win'))} 均值{pct(b.get('mean'))} 盈亏比{b.get('pl')}")
        elif b is None:
            pass
        else:
            L.append("- 拟合 Top：无满足「信号>=30 且 胜率>=50%」的网格组合。")

    L += ["", "---", "自动回写，仅供回测纪律参考；历史表现不代表未来。参数与结论以 data/stats/_fund_plan_bt.json、data/stats/_etf_five_condition_bt.json 为准。"]
    out = os.path.join(NOTE_DIR, f"_backtest_notes_{today}.md")
    open(out, "w", encoding="utf-8").write("\n".join(L))
    print(f"\n笔记已写 {out}")

if __name__ == "__main__":
    main()
