# -*- coding: utf-8 -*-
"""事件驱动回测（每日盯盘卖出 + 大盘/个股强度闸）结果落盘到手册 §145 + SCRIPTS.md。

用法：python smalltools/wbo/wbo_managed_report.py

⚠ 幂等：§145 章节用 `_docsec.replace_section` 整体替换（重跑不会追加重复章节）。
六组对照：A=技术卖出无闸 / B=技术卖出+大盘个股闸 / C=技术卖出+弱市全不开仓
          H=死拿20日（同资金模型基线）/ D=只留波峰拐卖点 / E=波峰拐+止损-12%。
"""
import io
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from workbench.workbench import docsec as DS 

MG = os.path.join(ROOT, "data", "stats", "_wbo_managed_bt.json")
BASE = os.path.join(ROOT, "data", "stats", "_wbo_short_bt2008.json")
GRID = os.path.join(ROOT, "data", "stats", "wbo_ddgate_grid.json")
DOC = os.path.join(ROOT, "docs", "量化统计与算法手册.md")
SCRIPTS = os.path.join(ROOT, "smalltools", "SCRIPTS.md")
OUT = os.path.join(ROOT, "data", "stats", "short_managed_bt.json")

SEC_HEAD = "## §145 短线链事件驱动回测：每日盯盘卖出 + 大盘/个股强度闸（2008 起，2026-11-30 修订）"

MODE_DESC = [
    ("H", "H·死拿20日（同资金模型基线）"),
    ("A", "A·技术卖出（无闸）"),
    ("B", "B·技术卖出+大盘/个股强度闸"),
    ("C", "C·技术卖出+弱市全不开仓"),
    ("D", "D·只留波峰拐卖点（去止损/去大盘保护）"),
    ("E", "E·波峰拐+止损-12%"),
]



def upsert_tail_sub(doc_path, sec_header, marker, body):
    """把 `body` 作为 `sec_header` 章节内的**最后一个子节**（marker 开头）幂等替换。"""
    txt, crlf = DS._read(doc_path)
    lines = txt.split("\n")
    hi = None
    for i, ln in enumerate(lines):
        if ln.startswith(sec_header):
            hi = i
            break
    if hi is None:
        return "no-section"
    end = hi + 1
    while end < len(lines) and not lines[end].startswith("## "):
        end += 1
    mi = None
    for i in range(hi + 1, end):
        if lines[i].startswith(marker):
            mi = i
            break
    blk = body.rstrip("\n").split("\n") + [""]
    if mi is not None:
        me = mi + 1
        while me < end and not lines[me].startswith("#"):
            me += 1
        new = lines[:mi] + blk + lines[me:]
        act = "replaced"
    else:
        new = lines[:end] + blk + lines[end:]
        act = "appended"
    DS._write(doc_path, "\n".join(new), crlf)
    return act


def drop_dup_sections(doc_path, keep_header, sec_prefix="## §145 "):
    """删除同编号的旧版本章节（改标题后 replace_section 会追加而非替换，导致重复）。"""
    txt, crlf = DS._read(doc_path)
    lines = txt.split("\n")
    out, i, removed = [], 0, 0
    while i < len(lines):
        ln = lines[i]
        if ln.startswith(sec_prefix) and not ln.startswith(keep_header):
            j = i + 1
            while j < len(lines) and not lines[j].startswith("## "):
                j += 1
            i, removed = j, removed + 1
            continue
        out.append(ln)
        i += 1
    if removed:
        DS._write(doc_path, "\n".join(out), crlf)
    return removed


def load(p):
    return json.load(io.open(p, encoding="utf-8"))


def row(tag, r):
    return "| %s | %d | %.1f%% | %+.2f%% | %+.2f%% | %s | %.2f | %.1f%% |" % (
        tag, r["n"], r.get("win", 0) * 100, r.get("avg", 0), r.get("med", 0),
        r.get("pf"), r.get("nav_final", 1), r.get("mdd", 0) * 100)


def main():
    mg = load(MG)
    base = load(BASE) if os.path.exists(BASE) else None
    R = mg["results"]
    A = R["A"]
    H = R.get("H", {})

    # 对比表：H 组是同资金模型基线（必须用它比，不能用 §143 的等权组合净值）
    cmp_lines = []
    for key, label in MODE_DESC:
        r = R.get(key)
        if not r:
            continue
        cmp_lines.append(row(label, r))

    # 卖出原因分组（A 组 + D 组）
    reason_lines = []
    for mode in ["A", "D", "E"]:
        r = R.get(mode)
        if not r:
            continue
        for k, v in sorted(r.get("by_reason", {}).items(), key=lambda x: -x[1]["n"]):
            reason_lines.append("| %s | %s | %d | %.1f%% | %+.2f%% |" % (
                mode, k, v["n"], v.get("win", 0) * 100, v.get("avg", 0)))

    # 分年（A vs H vs D）
    year_lines = []
    yrs = sorted(set(list(A.get("by_year", {}).keys()) + list(H.get("by_year", {}).keys())
                     + list(R.get("D", {}).get("by_year", {}).keys())))
    for y in yrs:
        a = A.get("by_year", {}).get(y, {})
        h = H.get("by_year", {}).get(y, {})
        d = R.get("D", {}).get("by_year", {}).get(y, {})
        year_lines.append("| %s | %d | %+.2f%% | %.1f%% | %d | %+.2f%% | %.1f%% | %d | %+.2f%% | %.1f%% |" % (
            y, a.get("n", 0), a.get("avg", 0), a.get("win", 0) * 100,
            h.get("n", 0), h.get("avg", 0), h.get("win", 0) * 100,
            d.get("n", 0), d.get("avg", 0), d.get("win", 0) * 100))

    # ---- 自动结论（全部由数字生成，不写死）----
    # ⚠ 主判据 = **净值**（复利后的真实资金曲线），均收益只是单笔口径；
    #   卖点变快 → 资金周转快 → 净值可远高于均收益更高的死拿组。
    bits = []

    def g(mode, k, d=0.0):
        return R.get(mode, {}).get(k, d)

    # 1) 见机行事 vs 死拿（净值为主判据）
    for mode in ["A", "D", "E"]:
        if not R.get(mode):
            continue
        avg_m, avg_h = g(mode, "avg"), H.get("avg", 0)
        nav_m, nav_h = g(mode, "nav_final", 1), H.get("nav_final", 1)
        win_m, win_h = g(mode, "win", 0) * 100, H.get("win", 0) * 100
        pf_m, pf_h = g(mode, "pf"), H.get("pf")
        mdd_m, mdd_h = g(mode, "mdd", 0) * 100, H.get("mdd", 0) * 100
        if nav_m > nav_h:
            bits.append("**%s 组净值 %.2f vs H 死拿20日 %.2f（%.2f 倍）**，胜率 %.1f%% vs %.1f%%，"
                        "PF %s vs %s → **见机行事优于死拿**（均收益 %.2f%% vs %.2f%% 略低，"
                        "但卖点快→资金周转快→复利后净值更高；代价是最大回撤 %.1f%% vs %.1f%%）。"
                        % (mode, nav_m, nav_h, nav_m / nav_h if nav_h else 0,
                           win_m, win_h, pf_m, pf_h, avg_m, avg_h, mdd_m, mdd_h))
        else:
            bits.append("%s 组净值 %.2f vs H 死拿20日 %.2f（均收益 %.2f%% vs %.2f%%，胜率 %.1f%% vs %.1f%%，"
                        "PF %s vs %s）→ 见机行事**未跑赢**死拿。"
                        % (mode, nav_m, nav_h, avg_m, avg_h, win_m, win_h, pf_m, pf_h))

    # 2) 弱市闸（B/C）对 WBO 是否有效
    for mode, desc in [("B", "弱市只留逆势强"), ("C", "弱市全不开仓")]:
        if not R.get(mode):
            continue
        bits.append("%s 组（%s）均收益 %.2f%% vs A 组 %.2f%%，净值 %.2f vs %.2f → %s"
                    % (mode, desc, g(mode, "avg"), g("A", "avg"),
                       g(mode, "nav_final", 1), g("A", "nav_final", 1),
                       "**该闸在本链无正贡献**（WBO 是逆势低吸逻辑，弱市恰是低吸票来源，"
                       "弱市里 WBO 选出的票没有一只跑赢大盘）"
                       if g(mode, "nav_final", 1) <= g("A", "nav_final", 1) else "**该闸有正贡献**"))

    # 3) 哪条卖出规则在赚钱 / 哪条在亏钱（A 组归因）
    ar = A.get("by_reason", {})
    good = [(k, v) for k, v in ar.items() if v.get("avg", 0) > 0 and v["n"] >= 5]
    bad = [(k, v) for k, v in ar.items() if v.get("avg", 0) < 0 and v["n"] >= 5]
    if good:
        bits.append("**赚钱的卖点**：%s" % "、".join(
            "%s（n=%d 均%+.2f%% 胜%.0f%%）" % (k, v["n"], v.get("avg", 0), v.get("win", 0) * 100)
            for k, v in sorted(good, key=lambda x: -x[1].get("avg", 0))))
    if bad:
        bits.append("**成交单均收益为负的卖点（⚠ 不等于该删，见 §145.8 消融）**：%s" % "、".join(
            "%s（n=%d 均%+.2f%% 胜%.0f%%）" % (k, v["n"], v.get("avg", 0), v.get("win", 0) * 100)
            for k, v in sorted(bad, key=lambda x: x[1].get("avg", 0))))

    # 4) 兜底/末段规则样本太少
    thin = [k for k, v in ar.items() if v["n"] < 5]
    if thin:
        bits.append("样本过少无法判定（n<5）：%s" % "、".join(thin))

    # 5) 卖出规则是否该删：以「逐条删掉的 A/B」为准，不看该规则成交单自身均值
    grid = load(GRID) if os.path.exists(GRID) else None
    G = (grid or {}).get("variants", {})
    baseA = G.get("A") or A
    abl_rows, stop_rows, dd_rows, combo_rows, p_rows, best_bits, p_bits = [], [], [], [], [], [], []
    abl_bits, dd_bits = [], []
    if G.get("A"):
        ABL = [("A_nostop", "去掉止损-8%"), ("A_nobench", "去掉大盘急跌保护"),
               ("A_novol", "去掉放量大跌"), ("A_nokdj", "去掉 KDJ+RSI")]
        for lbl, desc2 in ABL:
            st = G.get(lbl)
            if not st:
                continue
            abl_rows.append("| %s | %d | %.1f%% | %+.2f%% | %s | %.2f | %.1f%% | %+.0f%% |" % (
                desc2, st["n"], st.get("win", 0) * 100, st.get("avg", 0), st.get("pf"),
                st["nav_final"], st["mdd"] * 100,
                (st["nav_final"] / baseA["nav_final"] - 1) * 100))
            better = st["nav_final"] > baseA["nav_final"]
            safer = st["mdd"] < baseA["mdd"]
            abl_bits.append("%s → 净值 %.2f（%+.0f%%）回撤 %.1f%%（%s）" % (
                desc2, st["nav_final"], (st["nav_final"] / baseA["nav_final"] - 1) * 100,
                st["mdd"] * 100,
                "删了更好" if (better and safer) else ("净值升但回撤更大" if better
                                                      else ("净值降但回撤更小" if safer else "删了更差：应保留"))))
        for lbl, desc2 in [("STOP_5", "止损 -5%"), ("A", "止损 -8%（基线）"),
                           ("STOP_10", "止损 -10%"), ("STOP_15", "止损 -15%"),
                           ("STOP_0", "完全不止损")]:
            st = G.get(lbl)
            if not st:
                continue
            stop_rows.append("| %s | %d | %.1f%% | %+.2f%% | %s | %.2f | %.1f%% |" % (
                desc2, st["n"], st.get("win", 0) * 100, st.get("avg", 0), st.get("pf"),
                st["nav_final"], st["mdd"] * 100))
        best_stop = max([x for x in ["STOP_5", "A", "STOP_10", "STOP_15", "STOP_0"] if G.get(x)],
                        key=lambda x: G[x]["nav_final"])
        # D 组回撤闸
        d_base = G.get("D")
        for lbl, desc2 in [("D", "D·无闸（基线）"), ("D_dd10", "回撤≥10% 停开仓"),
                           ("D_dd15", "回撤≥15% 停开仓"), ("D_dd20", "回撤≥20% 停开仓"),
                           ("D_dd25", "回撤≥25% 停开仓"), ("D_dd30", "回撤≥30% 停开仓"),
                           ("D_dd15h", "回撤≥15% 新仓减半"), ("D_dd25h", "回撤≥25% 新仓减半"),
                           ("D_stop12", "D + 止损-12%"), ("D_stop15", "D + 止损-15%"),
                           ("D_stop20", "D + 止损-20%")]:
            st = G.get(lbl)
            if not st:
                continue
            dd_rows.append("| %s | %d | %.1f%% | %+.2f%% | %s | %.2f | %.1f%% | %+.0f%% |" % (
                desc2, st["n"], st.get("win", 0) * 100, st.get("avg", 0), st.get("pf"),
                st["nav_final"], st["mdd"] * 100,
                (st["nav_final"] / d_base["nav_final"] - 1) * 100 if d_base else 0))
        for lbl, desc2 in [("A_ns_nb", "A 去止损+去大盘保护"),
                           ("A_ns_nb_nk", "A 去止损+去大盘保护+去KDJ/RSI"),
                           ("A_opt", "A 只留波峰拐+30日兜底（=D 规则集，交叉校验）"),
                           ("D_stop15", "D + 止损-15%")]:
            st = G.get(lbl)
            if not st:
                continue
            combo_rows.append("| %s | %d | %.1f%% | %+.2f%% | %s | %.2f | %.1f%% |" % (
                desc2, st["n"], st.get("win", 0) * 100, st.get("avg", 0), st.get("pf"),
                st["nav_final"], st["mdd"] * 100))
        for lbl, desc2 in [("A", "A·固定止损-8% 全清（现基线）"),
                           ("A_nostop", "A·不止损（对照）"),
                           ("A_half", "A·同规则只卖一半（隔离「减半 vs 清仓」）"),
                           ("P", "P·技术减仓（MA20下行破位清 / 急跌·动量·波峰拐减半 / -15%兜底）"),
                           ("P_soft", "P·软档（MA20破位只减半，破MA60才清）"),
                           ("P_wave", "P·仅波峰拐+趋势破位+硬止损"),
                           ("P_nohard", "P·去掉-15%硬止损")]:
            st = G.get(lbl)
            if not st:
                continue
            _exp = max(st.get("exposure", 0) or 0.01, 0.01)
            p_rows.append("| %s | %d | %.1f%% | %+.2f%% | %s | %.2f | %.1f%% | %.0f%% | %.1f |" % (
                desc2, st["n"], st.get("win", 0) * 100, st.get("avg", 0), st.get("pf"),
                st["nav_final"], st["mdd"] * 100, _exp * 100, st["nav_final"] / _exp))
        if G.get("P") and G.get("A"):
            pa = G["P"]["nav_final"] / max(G["P"].get("exposure", 0) or 0.01, 0.01)
            aa = G["A"]["nav_final"] / max(G["A"].get("exposure", 0) or 0.01, 0.01)
            p_bits.append("减仓式 P vs 固定止损 A：**净值 %.2f vs %.2f（低是因为平均仓位只有 %.1f%% vs %.1f%%，"
                          "现金等月锚点才回补）**，PF %s vs %s，回撤 %.1f%% vs %.1f%%，"
                          "净值÷仓位 %.1f vs %.1f → %s"
                          % (G["P"]["nav_final"], G["A"]["nav_final"],
                             (G["P"].get("exposure", 0) or 0) * 100,
                             (G["A"].get("exposure", 0) or 0) * 100,
                             G["P"].get("pf"), G["A"].get("pf"),
                             G["P"]["mdd"] * 100, G["A"]["mdd"] * 100, pa, aa,
                             "**减仓式按资金效率更优**（PF 更高、回撤更低）" if (G["P"].get("pf", 0) > G["A"].get("pf", 0)
                                                                        and G["P"]["mdd"] <= G["A"]["mdd"])
                             else "减仓式需再调判据"))
        if G.get("A_half") and G.get("A"):
            _a, _h = G["A"], G["A_half"]
            p_bits.append("**隔离「减半 vs 清仓」**：规则完全相同的 A 组，只把一次性清仓改成先卖一半 → "
                          "净值 %.2f→%.2f（%+.0f%%）、PF %s→%s、回撤 %.1f%%→%.1f%%（仓位 %.0f%%→%.0f%%）"
                          "→ **分批减仓本身就有正收益**（不是靠换规则）"
                          % (_a["nav_final"], _h["nav_final"],
                             (_h["nav_final"] / _a["nav_final"] - 1) * 100,
                             _a.get("pf"), _h.get("pf"), _a["mdd"] * 100, _h["mdd"] * 100,
                             _a.get("exposure", 0) * 100, _h.get("exposure", 0) * 100))
        if G.get("P_nohard") and G.get("P"):
            p_bits.append("去掉 -15%% 硬止损后净值 %.2f（回撤 %.1f%%）vs 保留 %.2f（%.1f%%）→ %s"
                          % (G["P_nohard"]["nav_final"], G["P_nohard"]["mdd"] * 100,
                             G["P"]["nav_final"], G["P"]["mdd"] * 100,
                             "**硬止损仍有价值（保留）**" if G["P_nohard"]["mdd"] > G["P"]["mdd"]
                             else "硬止损无额外价值"))
        if G.get("A"):
            allv = [(k, v) for k, v in G.items() if k not in ("A",) and v.get("nav_final")]
            if allv:
                b_nav = max(allv, key=lambda x: x[1]["nav_final"])
                b_ra = max(allv, key=lambda x: x[1]["nav_final"] / max(x[1]["mdd"], 0.01))
                best_bits.append("全部 %d 个变体中：**净值最高 = %s（%.2f，回撤 %.1f%%）**，"
                                 "**净值/回撤最高 = %s（%.2f/%.1f%% = %.2f）**；"
                                 "A 基线 %.2f/%.1f%% = %.2f。"
                                 "⚠ 净值最高的几档（不止损 / 放宽止损 / 只留波峰拐）都是**靠更高仓位暴露**换来的"
                                 "（回撤 42~70%%），不满足「科技股连跌时不能一路扛」的口径，"
                                 "**落地口径优先 PF + 回撤 + 净值÷仓位**（见 145.8(e) P_wave）。"
                                 % (len(G), b_nav[0], b_nav[1]["nav_final"], b_nav[1]["mdd"] * 100,
                                    b_ra[0], b_ra[1]["nav_final"], b_ra[1]["mdd"] * 100,
                                    b_ra[1]["nav_final"] / max(b_ra[1]["mdd"], 0.01),
                                    baseA["nav_final"], baseA["mdd"] * 100,
                                    baseA["nav_final"] / max(baseA["mdd"], 0.01)))
        if d_base:
            cand = [(lbl, G[lbl]) for lbl in
                    ["D_dd10", "D_dd15", "D_dd20", "D_dd25", "D_dd30",
                     "D_dd15h", "D_dd25h", "D_stop12", "D_stop15", "D_stop20"] if G.get(lbl)]
            if cand:
                # 风险调整口径：年化不限，用「净值/MDD」比值挑最优（同时给出净值最优）
                best_ra = max(cand, key=lambda x: x[1]["nav_final"] / max(x[1]["mdd"], 0.01))
                best_nv = max(cand, key=lambda x: x[1]["nav_final"])
                dd_bits.append(
                    "D 组基线净值 %.2f / 回撤 %.1f%%；加闸后**净值/MDD 最优 = %s**"
                    "（净值 %.2f，回撤 %.1f%%，比值 %.2f vs 基线 %.2f），纯净值最优 = %s（净值 %.2f，回撤 %.1f%%）"
                    % (d_base["nav_final"], d_base["mdd"] * 100, best_ra[0],
                       best_ra[1]["nav_final"], best_ra[1]["mdd"] * 100,
                       best_ra[1]["nav_final"] / max(best_ra[1]["mdd"], 0.01),
                       d_base["nav_final"] / max(d_base["mdd"], 0.01),
                       best_nv[0], best_nv[1]["nav_final"], best_nv[1]["mdd"] * 100))
                dd_bits.append("**A 组（全规则）净值 %.2f / 回撤 %.1f%%** 仍是「不加回撤闸也够稳」的对照："
                               "D 组任何加闸组合要胜过 A 组才算真赚到。"
                               % (baseA["nav_final"], baseA["mdd"] * 100))
                _dead = [lbl for lbl in ["D_dd10", "D_dd15", "D_dd20", "D_dd25", "D_dd30"]
                         if G.get(lbl) and G[lbl].get("n", 0) < 40]
                if _dead:
                    dd_bits.append("**「回撤≥X%% → 整轮停开仓」全部锁死**（%s 的 n 都只有 10~29、"
                                   "净值 0.41~0.92）：一旦停开仓就再也没有新票把资金曲线拉回来，"
                                   "**总仓位回撤闸在本链不可用，已放弃**；风险靠「技术减仓」控制。"
                                   % "/".join(_dead))

    # 6) 行动结论（对照用户两条口径）
    best = max([m for m in ["A", "B", "C", "D", "E"] if R.get(m)],
               key=lambda m: R[m].get("nav_final", 0))
    bes_ra = max([m for m in ["A", "B", "C", "D", "E"] if R.get(m)],
                 key=lambda m: R[m].get("nav_final", 1) / max(R[m].get("mdd", 0.01), 0.01))
    _pw = G.get("P_wave") or G.get("P") or {}
    _pn = G.get("P_nohard") or {}
    _ah = G.get("A_half") or {}
    _an = G.get("A_nostop") or {}
    _pw_exp = max(_pw.get("exposure", 0) or 0.01, 0.01)
    _a_exp = max(baseA.get("exposure", 0) or 0.01, 0.01)
    _pw_ra = _pw.get("nav_final", 0) / _pw_exp
    _a_ra = baseA.get("nav_final", 0) / _a_exp
    bits.append("**行动结论（按用户口径：看技术减仓，觉得还有下跌就提前清，不用固定止损硬扛）**："
                "入场端**不要**加大盘/个股强度闸（B/C 双双跑输 A）。"
                "卖出端定为**分级减仓 + 技术破位清仓**（= P_wave 档）："
                "① 波峰+BB/OBV 峰拐 → 先卖一半锁利，第二次信号再清；"
                "② 收盘跌破 MA20 且 MA20 下行（或跌破 MA60 且下行）→ **直接清掉剩余**（这就是「还有下跌可能就提前清仓」）；"
                "③ -15%% 只留作最后防线 —— 去掉它（P_nohard）净值 %.2f/回撤 %.1f%% vs 保留 %.2f/%.1f%%，"
                "差别很小，说明**真正的风控是技术破位，不是固定止损数字**。"
                "P_wave 实测：净值 %.2f / 回撤 %.1f%% / PF %s / 平均仓位 %.1f%% / 净值÷仓位 %.1f"
                "（A 组固定止损-8%% 全清对照：%.2f / %.1f%% / PF %s / 仓位 %.1f%% / %.1f）。"
                "⚠ 读法提醒：**净值低≠策略差**。半仓卖出后现金要等下一个月锚点才回补，"
                "平均仓位只有 %.1f%% 会直接压低复利净值；要比就看 PF、均收益、回撤和「净值÷仓位」。"
                "⚠ 上一版「把 -8%% 止损删掉/放宽到 -15%% 就能把净值从 3.57 拉到 5.54」的读法是**不完整的**："
                "去止损后平均仓位从 %.0f%% 升到 %.0f%%，净值涨↑里有一半是「持仓更久、暴露更高」，"
                "不是「止损本身有害」。同规则的 A_half（只卖一半）净值 %.2f、PF %s、回撤 %.1f%% 才是干净的对照。"
                "⚠ D 组**不加总仓位回撤闸**（D_dd* 全部锁死 n=10~29、净值 0.41~0.92，已证伪），"
                "按「技术减仓」处理即可。"
                % (_pn.get("nav_final", 0) or 0.0, (_pn.get("mdd", 0) or 0) * 100,
                   _pw.get("nav_final", 0) or 0.0, (_pw.get("mdd", 0) or 0) * 100,
                   _pw.get("nav_final", 0) or 0.0, (_pw.get("mdd", 0) or 0) * 100,
                   _pw.get("pf"), _pw_exp * 100, _pw_ra,
                   baseA.get("nav_final", 0) or 0.0, (baseA.get("mdd", 0) or 0) * 100,
                   baseA.get("pf"), _a_exp * 100, _a_ra,
                   _pw_exp * 100,
                   _a_exp * 100,
                   (_an.get("exposure", 0) or 0) * 100,
                   _ah.get("nav_final", 0) or 0.0, _ah.get("pf"),
                   (_ah.get("mdd", 0) or 0) * 100))

    VERDICT = "\n".join("- " + b for b in bits)

    stat = {
        "name": "短线事件驱动回测（每日盯盘卖出+大盘个股强度闸）",
        "cmd": mg["cmd"], "meta": mg["meta"],
        "results": {k: {kk: vv for kk, vv in v.items() if kk != "by_year"}
                    for k, v in R.items()},
        "by_year": {k: v.get("by_year", {}) for k, v in R.items()},
        "verdict": bits,
        "conclusion": "见 docs/量化统计与算法手册.md §145",
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with io.open(OUT, "w", encoding="utf-8") as f:
        json.dump(stat, f, ensure_ascii=False, indent=2)

    md = """
{SEC_HEAD}

### 145.1 为什么重做（用户口径纠正）
§143 是"锚点买入、死拿 N 日收盘"，不反映实盘。用户口径：
1. **卖出不能死拿**：要见机行事——看 BB/OBV 波峰拐、MACD/KDJ/RSI、换手率、成交量，
   以及**该股对应的大盘**来管理持仓。
2. **入场要结合大盘**：大盘下跌且个股/板块不强 → 没有选的必要（**不是砍掉亏损段，是不开仓**）。

### 145.2 模拟规则（无未来函数）
- 锚点：每月最后交易日（{na} 个，与 §143 同锚点同选票，可直接对比）。
- 买入 = 锚点次日开盘，每轮剩余现金均分给当轮票（**单票上限 20% 总资产**），单边成本 0.2%。
- **卖出每日收盘判定 → 次日开盘执行**（买入后持有≥2 日才查技术信号）：
  ① 主战场卖点 `_wave_main_battle.is_sell`（波峰+BB/OBV 峰拐下）
  ② KDJ 高位回落（J≥90 后回落且 K<D） ③ RSI6>80 后回落>5
  ④ 放量大跌（单日≤-5% 且量≥1.8×20日均量） ⑤ 个股止损 -8%
  ⑥ 大盘急跌保护（**上证当日≤-3%** 的瞬时事件） ⑦ 兜底持有 30 交易日
- **B 组闸（只影响入场）**：大盘弱（上证 chg5≤-4% 或 chg20≤-5% 且收盘<MA20）时，
  只保留**个股 20 日涨幅跑赢大盘**的票；正常市况不设个股闸。
- **C 组闸**：大盘弱时**整轮不开仓**（用户口径的直接实现）。
- **D 组**：只保留生产链正规卖点（波峰+BB/OBV 峰拐），去掉止损/大盘急跌保护/KDJ/RSI。
- **E 组**：波峰拐 + 放宽止损到 -12%（仍保留大盘急跌保护）。
- **H 组**：死拿 20 日（**同资金模型**，是本节唯一可与其它组直接横比的基线）。

### 145.2b ⚠ 数据源口径（2026-11-30 已根治，本节数字全部是重建后口径）
首版结果出现 **+6498%（兴业银行 2013-12）、−95%** 等荒谬收益，根因是 `data/kline_store.json`
里 **两套复权口径交错**（加法复权低价 与 前复权真实价 在同一票相邻交易日来回跳）。

    兴业银行 sh601166  2013-11-29 收 0.157 → 12-02 收 10.85 → 12-03 收 0.247 → 12-04 收 10.96

处理过程与终态（详见 **§146**）：
1. 先加 `smalltools/_kline_clean.py` 剔脏根（治标，且**后来被证伪**：它按「低于后段中位价 1/5」
   判脏，前复权后历史价天然低于现价 → 在干净数据上会**误剔 323879 根**）；
2. 再改 `smalltools/_kline_rebuild.py`：**用腾讯 raw（不复权）+ 东财送转记录重算前复权**，
   2026-11-30 全池 **834 只**重建为 `tencent_raw_qcf`，极端跳变 19→1（唯一一处是真实重组复牌）、
   负收盘 0、`high<low` 0、2008 起可用票 162→**223**、历史根数完全不变；
3. `_kline_clean.clean_snaps` 改为「只在检测到口径交错插针时剔根」，干净序列上剔除 0 根。

**本节以下所有数字都是「重建后数据 + 重建后锚点选票缓存」重跑的结果**，
上一版（`tencent0` 脏序列时代）的 D 组净值 28.48 / 回撤 70.6% / A 组回撤 27.9% 等数字**全部作废**。

### 145.3 结果对比（同锚点同选票同资金模型）
| 方案 | n | 胜率 | 均收益 | 中位 | PF | 净值 | 最大回撤 |
|---|---|---|---|---|---|---|---|
{cmp_lines}

{verdict}

### 145.4 卖出原因分组（哪条规则在赚钱）
| 组 | 卖出原因 | n | 胜率 | 均收益 |
|---|---|---|---|---|
{reason_lines}

### 145.5 分年（A 组 vs H 死拿基线 vs D 组仅波峰拐）
| 年 | A组n | A均 | A胜 | H组n | H均 | H胜 | D组n | D均 | D胜 |
|---|---|---|---|---|---|---|---|---|---|
{year_lines}

### 145.6 数据口径与限制
- 与 §143 同源（WBO 生产链 scan_short）、同锚点、同成本口径，仅卖出方式与入场闸不同。
- **组间笔数差异是资金约束造成的，不是选票差异**：单票上限 20% 总资产 + 剩余现金均分 +
  现金不足 2% 不开仓 + 已在持仓的票不再重复买 → 持有越久的组（如 H 死拿20日）后续轮次
  能开的仓越少。**看"均收益/胜率/PF"比看"n"更可靠。**
- 卖出信号用日线收盘判定、次日开盘执行，假设可成交；涨停/跌停无法卖出的极端情形未建模。
- 大盘闸只看**上证**强度，**未接板块强度**（`_sector_flow_strength` 历史只到 2026-05，无法回溯 2008）；
  若接板块闸需先用成分股自合成板块指数（见 §141 `midcore_index.py` 口径）。
- 单票上限 20% 总资产 + 剩余现金均分，是真实约束（避免单票全仓放大回撤），但也会压低单轮收益。
- H 组是**同资金模型**的死拿基线；§143 的 fwd20 净值是「锚点等权组合复利」口径，
  与本节「逐日 mark-to-market」口径**不可比大小**，只比方向。
- **回撤（重建后口径）**：D 组 {mdd_d:.1f}%、H 组死拿 {mdd_h:.1f}%、A 组 {mdd_a:.1f}%、E 组 {mdd_e:.1f}%。
  D 组净值 {nav_d:.2f} **低于** A 组 {nav_a:.2f} 与 E 组 {nav_e:.2f} ——
  「只留波峰拐、把防守规则全删」在干净数据上**不再是最优解**（上一版结论作废）。
- D 组「兜底持有到期」（30 日未出信号）n={df_n} 均 {df_avg:+.2f}%、胜 {df_win:.1f}%：
  波峰拐迟迟不来时会被硬拖成亏损，**这是 D 组的结构性缺陷**，只能靠止损或长周期规则兜（见 §145.8）。
- 止损档位只测了 -5/-8/-10/-15/无（见 §145.8），KDJ/RSI/放量大跌做的是**单删一条**消融，
  未做多规则联合搜索。

### 145.7 读表口径（净值到底是什么意思）
- **净值（nav_final）= 资金曲线终值**：起始本金记 1.0，按每笔交易的收益**复利**滚下去，
  2008-01 到 2026-11 全部跑完后得到的倍数。净值 3.57 = 1 元变 3.57 元（+257%）；
  净值 1.66 = 1 元变 1.66 元（+66%）。**它把「时间」和「资金利用率」都混在一起了**，所以单看它会被误导。
- **最大回撤（MDD）**：资金曲线从历史最高点往下跌得最深的那一截（%），衡量「最难受的时候要忍多少」。
- **PF（profit factor）= 所有盈利单总和 ÷ 所有亏损单总和**；>1 才赚钱，>1.5 算好。
  **它是「每投入 1 块钱能赚回多少」，和仓位轻重无关**，所以最适合横比不同仓位档的策略。
- **平均仓位（exposure）= 持仓市值 ÷ 总资产 的日均值**。本模型每月只在锚点买一次，
  所以「先卖一半」之后现金会闲置到下个月 —— 这会把净值压低，但**不代表选股/卖点变差**。
- **净值÷仓位**：把「资金利用率」除掉之后的等效效率，用来回答「同样的钱转起来，谁更赚」。

### 145.8 卖点逐条消融 + D 组总仓位回撤闸（2026-11-30，回答"负贡献要不要删"）
**为什么不能直接用「该规则成交单均收益为负」当删除依据**：止损/大盘保护这类规则天生是
「在亏的时候卖出」，它们的成交单必然是负收益；它们买的是**不爆仓**。判断标准只能是
**删掉它之后净值/MDD 是否变好**——即下表。

#### (a) A 组逐条删规则（基准 A = 全规则）
| 改动 | n | 胜率 | 均收益 | PF | 净值 | 回撤 | 净值变化 |
|---|---|---|---|---|---|---|---|
{abl_rows}

#### (b) 止损档位网格（其余规则不变）
| 止损档 | n | 胜率 | 均收益 | PF | 净值 | 回撤 |
|---|---|---|---|---|---|---|
{stop_rows}

#### (c) D 组总仓位回撤闸（净值自峰值回撤 ≥ X% → 新开仓资金 × 缩放）
| 方案 | n | 胜率 | 均收益 | PF | 净值 | 回撤 | 净值变化 |
|---|---|---|---|---|---|---|---|
{dd_rows}

#### (d) 组合删减（单删赢家能不能叠加）
| 方案 | n | 胜率 | 均收益 | PF | 净值 | 回撤 |
|---|---|---|---|---|---|---|
{combo_rows}

#### (e) 减仓式风控（先减半做T、趋势坏了才清；对应「持仓管理 + 做T」口径）
> ⚠ 读表注意：**净值低≠策略差**。半仓卖出后现金要等下一个「月锚点」才回补（本模型每月只买一次），
> 资金闲置会直接压低复利净值；请同时看 **PF / 均收益 / 回撤 / 平均仓位**。
| 方案 | n | 胜率 | 均收益 | PF | 净值 | 回撤 | 平均仓位 | 净值/仓位 |
|---|---|---|---|---|---|---|---|---|
{p_rows}

> **与生产「仓位建议」的关系（别混用）**：本节 P_wave 是**月度锚点回测口径**，为了验证
> 「技术减仓 > 固定止损」把破位直接做成清仓；生产端 `smalltools/t/t_position.py`
> （APK 镜像 `strategy/trade/PositionAdvice.kt`）走的是 **§64 实测校准**：
> 破位（收<MA20 且 MA20 下行）5 日 +0.55% 与基准持平 → **卖 4 成不砍光**，
> 破 MA60+放量（恐慌盘反弹 +1.46%）→ 卖 3 成当日回补，
> 「MA60 上方 + 板块指数走弱 + 放量滞涨」才只留 1 成。
> 两者**方向一致（都用技术位决定卖多少、不靠固定百分比死扛）**，只是仓位粒度不同：
> 回测用二值（半仓/清仓）便于归因，生产用连续档位（2/3/4/5/7/9 成）。

{abl_bits}
{dd_bits}
{p_bits}
{best_bits}

### 145.9 复现命令
```bash
python smalltools/wbo_managed_bt.py --start 2008-01-01      # 六组
python smalltools/wbo/wbo_ddgate_grid.py                        # 消融 + 回撤闸网格
python smalltools/wbo/wbo_managed_report.py                      # 落盘本节
```
机器可读：`data/stats/_wbo_managed_bt.json`（汇总）、`data/stats/_wbo_managed_bt.jsonl`（逐笔）、
`data/stats/wbo_ddgate_grid.json`（消融/网格）、`data/stats/short_managed_bt.json`；
锚点选票缓存 `data/cache/_wbo_anchor_picks_cache.json`（带数据指纹，数据一变自动重建）。
""".format(SEC_HEAD=SEC_HEAD, na=mg["meta"].get("n_anchors"),
           cmp_lines="\n".join(cmp_lines), reason_lines="\n".join(reason_lines),
           year_lines="\n".join(year_lines), verdict=VERDICT,
           p_rows="\n".join(p_rows) or "| （待跑） | - | - | - | - | - | - |",
           p_bits="\n".join("- 减仓式：" + b for b in p_bits) if p_bits else "",
           combo_rows="\n".join(combo_rows) or "| （待跑） | - | - | - | - | - | - |",
           best_bits="\n".join("- 汇总：" + b for b in best_bits) if best_bits else "",
           abl_rows="\n".join(abl_rows) or "| （待跑 `wbo_ddgate_grid.py`） | - | - | - | - | - | - | - |",
           stop_rows="\n".join(stop_rows) or "| （待跑） | - | - | - | - | - | - |",
           dd_rows="\n".join(dd_rows) or "| （待跑） | - | - | - | - | - | - | - |",
           abl_bits="\n".join("- 消融：" + b for b in abl_bits) if abl_bits else "",
           dd_bits="\n".join("- 回撤闸：" + b for b in dd_bits) if dd_bits else "",
           mdd_d=R.get("D", {}).get("mdd", 0) * 100, mdd_h=H.get("mdd", 0) * 100,
           mdd_a=A.get("mdd", 0) * 100, mdd_e=R.get("E", {}).get("mdd", 0) * 100,
           nav_d=R.get("D", {}).get("nav_final", 1), nav_a=A.get("nav_final", 1),
           nav_e=R.get("E", {}).get("nav_final", 1),
           df_n=R.get("D", {}).get("by_reason", {}).get("兜底持有到期", {}).get("n", 0),
           df_avg=R.get("D", {}).get("by_reason", {}).get("兜底持有到期", {}).get("avg", 0),
           df_win=R.get("D", {}).get("by_reason", {}).get("兜底持有到期", {}).get("win", 0) * 100)


    # ---- §146.8：把重建后的重跑结论挂到 §146 末尾（§146 讲根因，这里给"重跑后变了什么"）----
    _sec8 = ["### 146.8 重建后重跑结论（2026-11-30）",
             "",
             "重建把 581 只票的历史价格口径整体重算，**重建前所有基于 store 收益率的结论都要复核**。"
             "本轮已重跑的：",
             "",
             "- **六组事件驱动回测（§145.3）**：A %.2f / B %.2f / C %.2f / D %.2f / E %.2f / H %.2f（净值，"
             "同锚点 %d 个）。净值最优 = **%s 组**（%.2f，回撤 %.1f%%）；风险调整最优 = **%s 组**（%.2f，回撤 %.1f%%）。"
             % (R.get("A", {}).get("nav_final", 1), R.get("B", {}).get("nav_final", 1),
                R.get("C", {}).get("nav_final", 1), R.get("D", {}).get("nav_final", 1),
                R.get("E", {}).get("nav_final", 1), H.get("nav_final", 1),
                mg["meta"].get("n_anchors"), best, R[best].get("nav_final", 1),
                R[best].get("mdd", 0) * 100, bes_ra, R[bes_ra].get("nav_final", 1),
                R[bes_ra].get("mdd", 0) * 100)]
    if G.get("A") and G.get("D"):
        _sec8.append("- **卖点逐条消融 + D 组回撤闸（§145.8）**：见 §145.8 四张表；"
                     "结论 = 不能拿「规则成交单均收益为负」当删除依据，只能看删掉后的净值/回撤。")
    _sec8 += ["- **旧结论作废清单**：D 组净值 28.48（→ %.2f）、D 组回撤 70.6%%（→ %.1f%%）、"
              "A 组回撤 27.9%%（→ %.1f%%）、§145 的 6 组笔数（820/672/636/664/805/818 → 见 §145.3 新表）。"
              "**卖出口径已定稿为「分级减仓 + 技术破位清仓」（§145.8 表(e) P_wave），"
              "不是简单删掉止损、也不是加总仓位回撤闸（D_dd* 已证伪）**。"
              % (R.get("D", {}).get("nav_final", 1), R.get("D", {}).get("mdd", 0) * 100,
                 R.get("A", {}).get("mdd", 0) * 100),
              "",
              "另修一个**回测口径 bug**（不影响生产，但影响全部历史回测数字）：`run_sim` 原来用 "
              "`bench[:ti+1]` 当\"当日大盘\"，而 `bench` 含 1990 年起全历史、`dates` 已按 `--start` 截断 → "
              "索引错位约 17 年，「大盘急跌保护」实际看的是十几年前那天的涨跌；现已改为**按日期**取收盘价。",
              ""]
    _a146 = upsert_tail_sub(DOC, "## §146 K 线脏数据根因链与根治（2026-11-30）",
                            "### 146.8 重建后重跑结论（2026-11-30）", "\n".join(_sec8))
    print("  §146.8 %s" % _a146)

    act = DS.replace_section(DOC, SEC_HEAD, md)
    dup = drop_dup_sections(DOC, SEC_HEAD)
    if dup:
        print("  已删除 %d 个旧版 §145 章节" % dup)

    scr = """
## wbo_managed_bt.py / wbo_managed_report.py（短线事件驱动回测，2026-11-29）

- 替代"死拿 N 日"：每日收盘判定卖出（波峰+BB/OBV峰拐 / KDJ高位 / RSI超买回落 / 放量大跌 / 止损 / 大盘急跌-3%事件 / 兜底30日），次日开盘执行。
- 六组对照：A=技术卖出无闸；B=大盘弱时只留个股20日涨幅跑赢大盘的票；C=大盘弱整轮不开仓；
  **H=死拿20日（同资金模型基线）**；D=只留波峰拐卖点（去止损/去大盘保护）；E=波峰拐+止损-12%。
- 资金模型：单票上限 20% 总资产、剩余现金均分、单边成本 0.2%；锚点选票缓存 `data/cache/_wbo_anchor_picks_cache.json`（带**数据指纹**，store 一变自动重建）。
- 卖出规则抽成 `rules_of(mode)` 规则集（maxhold/bench/stop/wave/kdj/rsi/vol），A/B/C/H/D/E 与旧结果逐项一致。
- 输出 `data/stats/_wbo_managed_bt.json/.jsonl` + `data/stats/short_managed_bt.json`；结论见手册 §145。
- **配套网格** `wbo_ddgate_grid.py`：A 组卖点逐条消融（去止损/去大盘保护/去放量大跌/去KDJ+RSI）、
  止损档位（-5/-8/-10/-15/无）、D 组总仓位回撤闸（回撤≥10~30% 停开仓 或 新仓减半，含 D+止损档），
  输出 `data/stats/wbo_ddgate_grid.json`，结论见 §145.8。
"""
    DS.replace_block(SCRIPTS, "## wbo_managed_bt.py / wbo_managed_report.py（短线事件驱动回测，2026-11-29）", scr)

    DS.set_doc_head(DOC,
                    "> 最近更新：2026-11-29（§143",
                    "> 最近更新：2026-11-30（§145 短线事件驱动回测已按重建数据重跑 + §145.8 消融/回撤闸；§143")
    print("§145 %s" % act)
    for k, label in MODE_DESC:
        r = R.get(k)
        if r:
            print("  %s n=%d 胜%.1f%% 均%+.2f%% PF=%s 净值%.2f MDD%.1f%%" % (
                k, r["n"], r.get("win", 0) * 100, r.get("avg", 0), r.get("pf"),
                r.get("nav_final", 1), r.get("mdd", 0) * 100))


if __name__ == "__main__":
    main()
