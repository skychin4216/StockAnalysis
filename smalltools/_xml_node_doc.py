# -*- coding: utf-8 -*-
"""生成「Node / Pipeline 用途与效果」手册（2026-11-01）。

目的：四相链要取代三态，但三态的 node 是经过验证的资产。要能「换位置 / 在其他
usecase 复用 / 判断该不该删」，就必须有一份自动生成、随 XML 刷新的清单。

产出一份 Markdown：docs/四相链节点手册.md
  1. pipeline 清单（被谁引用 / 节点数 / 属于四相哪一层）
  2. module 清单（用途 / 出现在哪些链 / 是否已进四相 / 关键参数）
  3. 消融效果列（读 data/_node_ablation.json，没有就显示「未测」）

用法：
  python smalltools/_xml_node_doc.py            # 刷新文档
  python smalltools/_xml_node_doc.py --print    # 只在控制台看摘要
"""
import argparse
import json
import os
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
USECASES = os.path.join(ROOT, "app", "src", "main", "assets", "usecases")
OUT_MD = os.path.join(ROOT, "docs", "四相链节点手册.md")
ABLATION = os.path.join(ROOT, "data", "_node_ablation.json")

# module → (类别, 一句话用途)。类别用于判断「该留在哪一相」。
MODULE_META = {
    # ── 四相原生 ──
    "phase_prior": ("A相·先验", "大盘 regime / 仓位上限 / 板块 GSP 扩散 / 龙头启动（只出参数不筛票）"),
    "phase_screen": ("B相·粗筛", "全池便宜特征高召回粗筛（ST/低价/数据不足/20日深跌）"),
    "phase_score": ("C相·打分", "统一打分：基础技术因子 + 经验因子（主力/控盘/筹码/振幅）+ 板块系数"),
    "phase_veto": ("D相·否决", "下跌趋势 / 贴新高追高 / 恶性孤龙 / 高位放量滞涨（只否决不扣分）"),
    "phase_gate": ("通用闸门", "大盘 × 科创50 轮次闸门（不放行→整轮空仓），ETF/高息/抄底链复用"),
    # ── E 相执行 ──
    "generate_orders": ("E相·执行", "候选→买入订单（趋势/形态/口诀三重拦截 + 机构保送 + 动态卖出计划）"),
    "position_merge": ("E相·执行", "与现有持仓/已挂单合并去重"),
    "swap_weak": ("E相·执行", "腾龙换鸟：弱票换强票（唯一执行期删票点）"),
    "crosstab_publish": ("E相·发布", "跨 Tab 发布选股结果"),
    # ── 候选源 / A+B ──
    "multi_period_hot": ("候选源", "多周期热门股聚合（喂候选池）"),
    "sector_stock_pool": ("候选源", "板块成分池（喂候选池）"),
    "candidate_pool": ("B相·硬条件", "ST/停牌/低价/次新等硬条件过滤"),
    "signal_merge": ("候选源", "多信号合并去重"),
    "heat_score": ("C1·加分", "热度打分（换手/量比/资金）"),
    "volume_price_factor": ("C1·加分", "量价因子（相对强度/缩量/地量/龙头加成）"),
    "zipline_factor": ("C1·加分", "量价因子（短线专用）"),
    "intraday_analysis": ("C1·加分", "盘中分时特征（短线专用）"),
    "sector_boost": ("C·加分", "板块加权（对 n_boost 加 bonus 后重排）"),
    "bounce_reversal": ("C·加分", "跌后反弹加分"),
    "reversal_pick": ("C·加分", "反转形态加分（急跌拉高/连跌缩量）"),
    "rotation_penalty": ("C·惩罚", "板块轮动惩罚（同板块超限降分，龙头豁免）"),
    "seasonality_boost": ("A·参数", "季节效应加权"),
    "leader_track": ("C·加分", "龙头跟踪（板块内领先度）"),
    "sector_relative_pe": ("A·参数", "板块相对 PE（板块系数）"),
    "defensive_dividend": ("C·候选", "防御红利：防守模式保留高息候选"),
    "cross_day_aggregation": ("A·参数", "跨日信号聚合（次日惯性）"),
    "macro_event_bias": ("A·参数", "宏观事件偏置（事件窗口加权）"),
    # ── C2 精修（三态验证节点，已搬入四相 C 相）──
    "strict_selection": ("C2·严选", "均线粘合六项严选（震荡/熊市复检剔除，牛市放行）"),
    "ancestral_rules": ("C2·打分", "大 A 祖训 12 条加减分"),
    "kline_idiom": ("C2·打分", "K 线口诀（看涨加/看跌罚，可 veto）"),
    "candle_pattern": ("C2·打分", "K 线形态匹配加减分"),
    "financial_health": ("C2·打分", "财务健康度打分（亏损/ST 硬条件可 veto）"),
    "d5_gate": ("C2·闸门", "买点质量闸门（放量+动量+贴新高；默认只加分不否决）"),
    "ai_predict": ("C2·LLM", "AI 精选打分（**最贵，联网 LLM**）"),
    "smart_money_filter": ("C2·过滤", "主力资金过滤（低于 minScore 剔除或降分）"),
    "main_force_score": ("C2·打分", "主力阶段打分（DUMP/PULL/WASH/BUILD）"),
    "main_force_continuity": ("C2·打分", "主力连续性（多日阶段一致度）"),
    "inst_tips": ("C2·打分", "机构线索（季报十大流通股东）"),
    "direction_label": ("C2·标记", "方向标签（UPTREND/DOWNTREND/OSCILLATION，可剔除 DOWNTREND）"),
    "news_strength": ("C2·打分", "新闻力度（近 N 日新闻情绪）"),
    "news_guard": ("D·否决", "新闻拦截（高影响利空→否决）"),
    "channel_weave_filter": ("D·否决", "上升通道破位 / 织布机形态（硬否决）"),
    "cyclical_tag": ("C2·标记", "周期股标记（只打标不改分）"),
}

# 四相五层链的 pipeline 文件
PHASE_LAYERS = {
    "phase_a_prior_pipeline.xml": "A 相·先验",
    "phase_b_screen_pipeline.xml": "B 相·粗筛",
    "phase_c_score_pipeline.xml": "C 相·打分",
    "phase_d_veto_pipeline.xml": "D 相·否决",
    "phase_e_exec_pipeline.xml": "E 相·执行",
}


def parse_nodes(path):
    """解析一个 XML 的 Node 列表 → [(id, module, {param: value})]。"""
    out = []
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError:
        return out
    for n in root.iter("Node"):
        cfg = {c.get("name"): c.get("value") for c in n.iter("param")}
        out.append((n.get("id"), n.get("module"), cfg))
    return out


def scan():
    """扫描 usecases 目录 → (pipelines, usecases)。"""
    pipelines, usecases = {}, {}
    if not os.path.isdir(USECASES):
        return pipelines, usecases
    for fn in sorted(os.listdir(USECASES)):
        if not fn.endswith(".xml"):
            continue
        path = os.path.join(USECASES, fn)
        try:
            root = ET.parse(path).getroot()
        except ET.ParseError:
            continue
        tag = root.tag.lower()
        if tag == "dagpipeline":
            pipelines[fn] = parse_nodes(path)
        elif tag == "usecase":
            steps = []
            for p in root.findall(".//steps/pipeline"):
                ref = p.get("ref") or ""
                steps.append((os.path.basename(ref), p.get("name") or "", p.get("if") or ""))
            cfg = {c.get("name"): c.get("value") for c in root.findall("config/param")}
            usecases[fn] = {"id": root.get("id"), "name": root.get("name"),
                            "steps": steps, "config": cfg}
    return pipelines, usecases


def load_ablation():
    try:
        with open(ABLATION, "r", encoding="utf-8") as f:
            return json.load(f) or {}
    except (OSError, ValueError):
        return {}


def build():
    pipelines, usecases = scan()
    ablation = load_ablation()

    # pipeline → 引用它的 usecase
    ref_by = {}
    for fn, u in usecases.items():
        for ref, _name, _cond in u["steps"]:
            ref_by.setdefault(ref, []).append(u["id"] or fn)

    # module → 出现的 pipeline
    mod_in = {}
    for fn, nodes in pipelines.items():
        for _nid, mod, _cfg in nodes:
            mod_in.setdefault(mod, []).append(fn)

    lines = []
    A = lines.append
    A("# 四相链节点 / Pipeline 手册")
    A("")
    A("> 由 `smalltools/_xml_node_doc.py` 生成，**勿手改**；改 XML 后重跑即可刷新。")
    A("> 用途：四相链取代三态链时，判断每个 node 该留在哪一相、能否在其他 usecase 复用、该不该删。")
    A("")
    A("## 0. 怎么用这份手册")
    A("")
    A("| 你想做的事 | 看哪一节 |")
    A("|---|---|")
    A("| 换个 node 的位置 | §2 的「所在 pipeline」+ §3 的「类别」：A/B/C/D/E 决定它属于哪一层 |")
    A("| 在别的 usecase 复用某个 node | §2 的「module」→ 复制该 Node 段（node id 尽量保持一致，下游按 id 读上游） |")
    A("| 判断该不该删 | §2 的「效果」列：牛/震荡/熊三态前向配对差为负 → 候选删除 |")
    A("| 想知道某条链谁在用 | §1 的「被哪些 usecase 引用」 |")
    A("")
    A("## 1. Pipeline 清单")
    A("")
    A("| pipeline | 四相层 | 节点数 | 被哪些 usecase 引用 |")
    A("|---|---|---|---|")
    for fn in sorted(pipelines):
        layer = PHASE_LAYERS.get(fn, "")
        users = ref_by.get(fn) or []
        A("| `%s` | %s | %d | %s |"
          % (fn, layer or "-", len(pipelines[fn]),
             "、".join(sorted(set(users))) if users else "**（无引用）**"))
    A("")
    A("## 2. Module 清单（%d 个）" % len(mod_in))
    A("")
    A("| module | 类别 | 用途 | 出现的 pipeline | 效果（牛/震荡/熊 配对差） |")
    A("|---|---|---|---|---|")
    for mod in sorted(mod_in):
        cat, desc = MODULE_META.get(mod, ("未分类", "—"))
        eff = ablation.get(mod)
        eff_s = ("牛 %s / 震 %s / 熊 %s" % (eff.get("bull", "?"), eff.get("osc", "?"),
                                           eff.get("bear", "?"))) if eff else "未测"
        A("| `%s` | %s | %s | %s | %s |"
          % (mod, cat, desc, "、".join(sorted(set(mod_in[mod]))), eff_s))
    A("")
    A("## 3. 各 pipeline 的节点明细")
    A("")
    for fn in sorted(pipelines):
        nodes = pipelines[fn]
        if not nodes:
            continue
        A("### `%s`%s" % (fn, ("（%s）" % PHASE_LAYERS[fn]) if fn in PHASE_LAYERS else ""))
        A("")
        A("| # | node id | module | 类别 | 关键参数 |")
        A("|---|---|---|---|---|")
        for i, (nid, mod, cfg) in enumerate(nodes, 1):
            cat = MODULE_META.get(mod, ("未分类", ""))[0]
            keep = ("minScore", "veto", "bypass", "maxHoldings", "sourceNode",
                    "stage", "srcNode", "useFactors", "gate", "penalty", "take")
            cfgs = "、".join("%s=%s" % (k, v) for k, v in cfg.items() if k in keep)
            A("| %d | `%s` | `%s` | %s | %s |" % (i, nid or "-", mod or "-", cat, cfgs or "—"))
        A("")

    # 未进四相的 **三态选股链** node（删除/搬迁候选）
    phase_mods = set()
    for fn in PHASE_LAYERS:
        for _nid, mod, _c in pipelines.get(fn, []):
            if mod:
                phase_mods.add(mod)
    state3_pipes = [fn for fn in pipelines if "_term_" in fn and fn.endswith("_pipeline.xml")]
    state3_mods = set()
    for fn in state3_pipes:
        for _nid, mod, _c in pipelines[fn]:
            if mod:
                state3_mods.add(mod)
    state3_mods -= phase_mods

    A("## 4. 三态选股链里尚未进四相的 module（%d 个）" % len(state3_mods))
    A("")
    A("口径：只统计 `*_term_*_pipeline.xml`（9 条旧选股链）。要么搬进四相（§2 的类别指出该去哪一层），要么删。")
    A("")
    A("| module | 类别 | 用途 | 出现的 pipeline |")
    A("|---|---|---|---|")
    for mod in sorted(state3_mods):
        cat, desc = MODULE_META.get(mod, ("未分类", "—"))
        A("| `%s` | %s | %s | %s |"
          % (mod, cat, desc, "、".join(sorted(set(mod_in[mod])))))
    A("")
    A("## 5. 其他链路用到的 module（非三周期选股，仅备查）")
    A("")
    A("ETF / 抄底 / 高息 / 做T / 持仓 / 基金 / 预埋 等独立 usecase 的节点，不参与三态下线决策。")
    A("")
    other = sorted(set(mod_in) - state3_mods - phase_mods)
    A("共 %d 个：%s" % (len(other), "、".join("`%s`" % m for m in other)))
    A("")
    return "\n".join(lines), pipelines, usecases, state3_mods


def main():
    ap = argparse.ArgumentParser(description="生成 Node / Pipeline 手册")
    ap.add_argument("--print", action="store_true", help="只打印摘要，不写文件")
    args = ap.parse_args()
    md, pipelines, usecases, state3 = build()
    print("pipelines=%d usecases=%d 未进四相的 module=%d"
          % (len(pipelines), len(usecases), len(state3)))
    print("未进四相: %s" % ", ".join(sorted(state3)))
    if args.print:
        return
    os.makedirs(os.path.dirname(OUT_MD), exist_ok=True)
    with open(OUT_MD, "w", encoding="utf-8") as f:
        f.write(md)
    print("已写入 %s（%d 字）" % (OUT_MD, len(md)))


if __name__ == "__main__":
    main()
