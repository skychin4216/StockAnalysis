# -*- coding: utf-8 -*-
"""旧 DAG → 四相（5 层）DAG 映射表生成器（2026-11-01）。

## 做什么

把三态链（short/mid/long × bullish/oscillation/bearish 共 9 条）里用到的
39 个 module，逐条映射到新的 5 层结构，输出 Markdown 表格，供重构时按表搬。

## 为什么需要它

三态的**结构本身几乎是冗余的**：同周期内 bullish/oscillation/bearish 三条链的
节点序列完全相同，只有 config 参数不同（脚本会实测这一点并打印）。真正的复杂度来自
「一条 26~32 节点的长串」，而不是三态本身。所以重构的关键是**结构唯一、参数外显**。

## 层数结论（见 docs）

采用 **5 层 A/B/C/D/E**，并在 C 内部切两段（C1 便宜 / C2 贵）：

  A 先验    只出参数（regime / 仓位上限 / 板块排名 / 龙头启动），**不筛票**
  B 粗筛    全池便宜特征，高召回，只砍「不可能」
  C1 基础   便宜因子（量价/形态/热度/盘中），打完截断 top-M
  C2 经验   贵因子（主力/控盘/筹码/机构/AI/口诀），只跑截断后的候选
  D 否决    少数几条有把握的硬规则（其余降级为 warn）
  E 执行    订单/持仓合并/换股/发布（与选股无关，独立出来才能干净回溯 A-D）

比 4 层多一层 E 的理由：三态把 swap_weak / channel_weave_filter / position_merge /
crosstab_publish 挂在 generate_orders 前后，**执行逻辑反过来删票**，
导致回溯时分不清「是选股规则砍的还是执行规则砍的」——这是三态最难回溯的直接原因。

用法：
  python smalltools/_phase_migration_map.py               # 打印表格
  python smalltools/_phase_migration_map.py --md out.md   # 写入 Markdown
  python smalltools/_phase_migration_map.py --audit       # 只检查三态结构是否冗余
"""
import argparse
import os
import re
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
UDIR = os.path.join(ROOT, "app", "src", "main", "assets", "usecases")

PERIODS = ["short", "mid", "long"]
STATES = ["bullish", "oscillation", "bearish"]
NODE_RE = re.compile(r'<Node\s+id="([^"]+)"\s+name="([^"]*)"\s+module="([^"]+)"')

# ── 映射表：module -> (相, 处置, 说明) ──────────────────────────────────
# 处置取值：
#   keep   = 原样搬进该相
#   split  = 拆到两相（硬条件/软条件分离，或 打分/否决分离）
#   demote = 降级（硬否决改软加分，或降为标签）
#   move   = 移到别的相（如执行相关）
#   merge  = 合并进新节点（如板块加权并入 phase_prior 的板块系数）
MAP = {
    # ---- A 相：先验（只出参数/候选源，不筛票）----
    "multi_period_hot":     ("A", "keep",   "候选源：多周期热门股聚合 → 喂 B 相池子"),
    "sector_stock_pool":    ("A", "keep",   "候选源：板块成分池 → 喂 B 相池子"),
    "cross_day_aggregation": ("A", "keep",  "跨日信号聚合 → A 相参数（次日惯性）"),
    "macro_event_bias":     ("A", "keep",   "宏观事件偏置 → 仓位上限/风格倾斜参数"),
    "seasonality_boost":    ("A", "keep",   "季节效应 → 参数"),
    "sector_relative_pe":   ("A", "keep",   "板块相对 PE → 板块系数"),
    "sector_boost":         ("A", "merge",  "板块加权 → 并入 phase_prior 的板块系数（不逐票加）"),
    "rotation_penalty":     ("A", "merge",  "板块轮动惩罚 → 并入 phase_prior 的板块系数"),
    # ---- B 相：粗筛（高召回，只砍不可能）----
    "candidate_pool":       ("B", "keep",   "ST/停牌/低价/次新等硬条件"),
    "financial_health":     ("B", "split",  "硬条件(亏损/ST)→B；财务打分→C2"),
    # ---- C1：便宜因子 ----
    "zipline_factor":       ("C1", "keep",  "量价因子"),
    "volume_price_factor":  ("C1", "keep",  "量价加权（核心）"),
    "intraday_analysis":    ("C1", "keep",  "盘中 K 线"),
    "signal_merge":         ("C1", "keep",  "多信号合并"),
    "heat_score":           ("C1", "keep",  "热度"),
    "bounce_reversal":      ("C1", "keep",  "跌后反弹加分"),
    "reversal_pick":        ("C1", "keep",  "反转形态"),
    "strict_selection":     ("C1", "split",  "打分→C1；六项严选的剔除项降级为 warn（实测硬否决丢好票）"),
    # ---- C2：贵因子（只跑 C1 截断后的候选）----
    "ancestral_rules":      ("C2", "keep",  "大 A 祖训"),
    "kline_idiom":          ("C2", "keep",  "K 线口诀"),
    "candle_pattern":       ("C2", "keep",  "K 线形态"),
    "inst_tips":            ("C2", "keep",  "机构线索"),
    "direction_label":      ("C2", "demote", "方向标签（只打标不改分）"),
    "cyclical_tag":         ("C2", "demote", "周期股标记（只打标不改分）"),
    "news_strength":        ("C2", "keep",  "新闻力度"),
    "leader_track":         ("C2", "keep",  "龙头跟踪"),
    "defensive_dividend":   ("C2", "keep",  "防御红利"),
    "base_position_guard":  ("C2", "keep",  "底仓守护"),
    "main_force_continuity": ("C2", "keep", "主力连续性"),
    "main_force_score":     ("C2", "merge",  "主力阶段打分 → 已并入 _phase_factors.mf（含硬剔除）"),
    "smart_money_filter":   ("C2", "keep",  "主力资金过滤"),
    "ai_predict":           ("C2", "keep",  "AI 精选（最贵，放最后）"),
    "d5_gate":              ("C2", "demote", "买点质量闸门：硬否决已证伪（_d5_isolation）→ 只加分 veto=false"),
    # ---- D 相：否决（少数硬规则）----
    "news_guard":           ("D", "keep",   "新闻拦截（硬否决）"),
    "channel_weave_filter": ("D", "keep",   "上升通道破位/织布机（硬否决）"),
    # ---- E 相：执行（与选股无关，独立成层）----
    "generate_orders":      ("E", "keep",   "订单生成"),
    "position_merge":       ("E", "keep",   "持仓合并"),
    "swap_weak":            ("E", "move",   "腾龙换鸟（三态挂在出单后还会删票 → 必须挪出选股区）"),
    "crosstab_publish":     ("E", "keep",   "跨 Tab 发布"),
}

NEW_NODES = [
    ("phase_prior",   "A",   "大盘 regime + 仓位上限 + 板块 GSP 扩散排名 + 龙头启动（只出参数）"),
    ("phase_screen",  "B",   "全池便宜特征 + 高召回粗筛"),
    ("phase_score",   "C",   "统一打分：基础技术 + 经验因子（_phase_factors）+ 板块系数"),
    ("phase_veto",    "D",   "下跌趋势 / 贴新高追高 / 恶性孤龙 / 高位放量滞涨"),
    ("sub_pipeline",  "任意", "子管线编排：一相内跑多条已有 pipeline 并合并结果（已实现）"),
]


def read_chains():
    seq, cfg_cnt = {}, {}
    for p in PERIODS:
        for s in STATES:
            f = "%s_term_%s_pipeline.xml" % (p, s)
            path = os.path.join(UDIR, f)
            if not os.path.exists(path):
                continue
            txt = open(path, encoding="utf-8").read()
            mods = [m for _i, _n, m in NODE_RE.findall(txt)]
            seq[f] = mods
            cfg_cnt[f] = len(re.findall(r"<param\s+name=", txt))
    return seq, cfg_cnt


def audit(seq):
    """同周期内三态链的节点序列是否完全一致（一致 ⇒ 三态只是参数冗余）。"""
    print("=== 三态结构冗余检查 ===")
    for p in PERIODS:
        keys = [k for k in seq if k.startswith(p + "_")]
        if len(keys) < 2:
            continue
        base = seq[keys[0]]
        same = all(seq[k] == base for k in keys)
        print("  %-6s 三条链节点序列%s（节点数 %s）"
              % (p, "完全相同 → 三态只是参数副本" if same else "不同 → 需逐链映射",
                 "/".join(str(len(seq[k])) for k in keys)))
    # 短线比中线少的节点
    s = seq.get("short_term_bullish_pipeline.xml", [])
    m = seq.get("mid_term_bullish_pipeline.xml", [])
    l = seq.get("phase_long_bullish_usecase.xml", [])
    print("  仅短线有: %s" % [x for x in s if x not in m and x not in l])
    print("  仅中线有: %s" % [x for x in m if x not in s])
    print("  仅长线有: %s" % [x for x in l if x not in s])


def build_md(seq):
    used = set()
    for v in seq.values():
        used.update(v)
    missing = [m for m in used if m not in MAP]
    extra = [m for m in MAP if m not in used]

    lines = []
    A = lines.append
    A("# 旧 DAG → 四相（5 层）映射表")
    A("")
    A("> 由 `smalltools/_phase_migration_map.py` 生成，勿手改；改脚本重跑。")
    A("")
    A("## 0. 结论先行")
    A("")
    A("| 问题 | 结论 |")
    A("|---|---|")
    A("| 几层？ | **5 层**：A 先验 / B 粗筛 / C 打分 / D 否决 / **E 执行** |")
    A("| 为什么不是 4 层？ | 三态把 `swap_weak` `channel_weave_filter` `position_merge` "
      "`crosstab_publish` 挂在 `generate_orders` 前后，**执行逻辑反过来删票**；"
      "不拆出 E 层，回溯时分不清是选股规则还是执行规则砍的 |")
    A("| C 相要不要再拆？ | 要，但不是拆成两层 XML，而是 **C1 便宜因子 → 截断 top-M → C2 贵因子**，"
      "否则 ai_predict / 主力 / 筹码会在全池上跑，慢 5~10 倍 |")
    A("| 1 条链还是 3 条？ | **3 条（按周期）**。实测：周期之间有 6~8 个**节点级**差异，"
      "三态之间**零结构差异** → 周期=结构、三态=参数 |")
    A("| 9 个 usecase 怎么摆？ | **薄壳入口**：每个 15 行，只声明 `period` + `stake`，"
      "指向对应周期的那条链。真正的结构只有 **3 份** |")
    A("| 参数怎么落盘？ | 嵌套三层 **`{stake}/{period}/{param}`**（大盘在最外层），"
      "落 `data/_params_by_stake.json`，由 `_params_by_stake.py` 从 9 个 usecase 派生。"
      "**不改** `backtest_params.json`（它是 PC 选股/回测唯一参数源，改了要同步三个消费方） |")
    A("| 三态怎处理？ | 不删。旧 9 条三态链原样保留做对照，新链跑通后再逐条下线 |")
    A("")
    A("## 1. 三态结构冗余（为什么三态难回溯）")
    A("")
    A("| 周期 | 三条链节点数 | 节点序列 |")
    A("|---|---|---|")
    for p in PERIODS:
        keys = [k for k in seq if k.startswith(p + "_")]
        if not keys:
            continue
        base = seq[keys[0]]
        same = all(seq[k] == base for k in keys)
        A("| %s | %s | %s |" % (p, "/".join(str(len(seq[k])) for k in keys),
                                "三条完全相同（只有 config 不同）" if same else "不同"))
    A("")
    A("→ 换句话说：三态有 **%d 个节点实例**，但不同 module 只有 **%d 个**，"
      "同周期三态之间**零结构差异**。真正的问题是单条链太长（26~32 节点串行），"
      "每一层都可能删票，却看不到删了多少。"
      % (sum(len(v) for v in seq.values()), len(used)))
    A("")
    A("## 1.5 周期 = 结构 / 三态 = 参数（架构定调）")
    A("")
    short = set(seq.get("short_term_bullish_pipeline.xml", []))
    mid = set(seq.get("mid_term_bullish_pipeline.xml", []))
    lng = set(seq.get("phase_long_bullish_usecase.xml", []))
    A("| 维度 | 实测差异 | 结论 |")
    A("|---|---|---|")
    A("| 牛市 / 震荡 / 熊市（同周期） | 中线、长线三条节点序列**逐字一致**；"
      "短线只多 `cyclical_tag` `main_force_score` 两个「只打标」节点 | **纯参数** |")
    A("| 短线 / 中线 / 长线 | 各 6~8 个节点不同（见下表） | **结构差异** |")
    A("")
    A("| 仅短线有 | `%s` |" % "`, `".join(sorted(short - mid - lng)))
    A("| 仅中线有 | `%s` |" % "`, `".join(sorted((mid - short) - lng)))
    A("| 仅长线有 | `%s` |" % "`, `".join(sorted((lng - short) - mid)))
    A("")
    A("再叠加收益特性（`_sl_tune` / `_bt_2020`）：短线胜率 40% 出头、靠赔率与紧止损；"
      "中线/长线是精选池，胜率 70%+、要松止损（-12）。**周期是本质差异，必须分开建链。**")
    A("")
    A("所以「一条链 + 三态参数」不成立：`d5_gate` / `intraday_analysis`（短线）、"
      "`macro_event_bias`（长线）是**节点级**差异，塞进一条链就得在每个节点内部加 if，"
      "复杂度从「链结构」搬进「节点内部」，比现在更难回溯。")
    A("")
    A("落地形态：")
    A("")
    A("```")
    A("app/src/main/assets/usecases/")
    A("  phase_a_prior_pipeline.xml     A 相（仅出参数，不筛票）")
    A("  phase_b_screen_pipeline.xml    B 相（全池粗筛）")
    A("  phase_c_score_pipeline.xml     C 相（C1 便宜因子 -> 截断 -> C2 贵因子）")
    A("  phase_d_veto_pipeline.xml      D 相（否决）")
    A("  phase_e_exec_pipeline.xml      E 相（订单/合并/换股/发布）")
    A("  phase_{period}_{stake}_usecase.xml   x9  薄壳：5 个 step + period/stake")
    A("")
    A("短/中/长的差异**不在 XML 里**，全部收进 `_phase_core.PERIOD_TUNE` 档位表：")
    A("  {period: {minBars, maxDrop20, screenMaxOut, c1MaxOut, expScale, chasePos, chaseChg}}")
    A("```")
    A("")
    A("## 2. 逐 module 映射（%d 个）" % len(used))
    A("")
    A("| # | module | 新相 | 处置 | 说明 |")
    A("|---|---|---|---|---|")
    order = {"A": 0, "B": 1, "C1": 2, "C2": 3, "D": 4, "E": 5}
    for i, m in enumerate(sorted(used, key=lambda x: (order.get(MAP.get(x, ("Z",))[0], 9), x)), 1):
        ph, act, note = MAP.get(m, ("?", "?", "**未映射，需补**"))
        A("| %d | `%s` | %s | %s | %s |" % (i, m, ph, act, note))
    A("")
    if missing:
        A("> ⚠️ 未映射：%s" % ", ".join("`%s`" % m for m in missing))
        A("")
    if extra:
        A("> 表中多出（三态未用）：%s" % ", ".join("`%s`" % m for m in extra))
        A("")
    A("## 3. 新相构成")
    A("")
    A("| 新节点 | 相 | 职责 |")
    A("|---|---|---|")
    for m, ph, note in NEW_NODES:
        A("| `%s` | %s | %s |" % (m, ph, note))
    A("")
    A("## 4. 5 层链的节点排布")
    A("")
    A("```")
    A("A  n_prior        phase_prior      regime/仓位上限/板块排名/龙头启动  (不筛票)")
    A("B  n_screen       phase_screen     全池便宜特征 + 高召回  (691 -> ~200)")
    A("C1 n_score1       phase_score      基础因子   (200 -> top 60)   ← 截断点")
    A("C2 n_score2       phase_score      经验因子   (只跑 60 只)")
    A("D  n_veto         phase_veto       下跌/追高/恶性孤龙/高位放量滞涨")
    A("E  n_orders       generate_orders  订单")
    A("   n_merge_pos    position_merge   持仓合并")
    A("   n_swap         swap_weak        换股（唯一的执行期删票点，显式标出）")
    A("   n_publish      crosstab_publish 发布")
    A("```")
    A("")
    A("## 5. 一相调用多 pipeline（已实现 2026-11-01）")
    A("")
    A("需求「每一层（相）可以调用多个 pipeline」由通用节点 `sub_pipeline` 实现："
      "一个节点 = 该相的一个子编排槽位，加算法不用改主链拓扑。")
    A("")
    A("```xml")
    A('<Node id="n_c_sub" name="C相·多pipeline" module="sub_pipeline">')
    A("  <config>")
    A('    <param name="refs" value="agent_score_agent_pipeline.xml,tech_signal_pipeline.xml"/>')
    A('    <param name="phase" value="C"/>')
    A('    <param name="merge" value="score"/>   <!-- union(默认)|score|append -->')
    A('    <param name="keyField" value="code"/>')
    A('    <param name="sortField" value="score"/>')
    A('    <param name="maxOut" value="60"/>')
    A("  </config>")
    A("</Node>")
    A("```")
    A("")
    A("| 参数 | 语义 |")
    A("|---|---|")
    A("| `refs` | 逗号分隔子链；`usecases/x.xml` / `x.xml` / `sub/x.xml` 三种写法都认 |")
    A("| `merge` | `union` 按票去重（保留分值高的那条）/ `score` 并集后按分排序 / `append` 直接串接 |")
    A("| `keyField` / `sortField` / `maxOut` | 去重键 / 排序字段 / 合并后截断（0=不截断） |")
    A("")
    A("**隔离约定**：子链共享同一 `Ctx`（能读父链 `n_pool` 等上游），但跑完会**回滚** "
      "`stage_outputs` —— 否则子链同名节点（`n_pool`/`n_orders`…）会覆盖父链结果，"
      "回溯看到的就不是真实执行路径了。")
    A("")
    A("实测：`quant_pick_pipeline` / `tech_signal_pipeline` / `main_force_focus_pipeline` 等"
      "**已存在的小管线可以整段复用**，不必把它们的节点抄进主链。")
    A("")
    A("## 6. 分层日志（已实现 2026-11-01）")
    A("")
    A("**唯一事实源仍是 XML**：pipeline 与参数都只存 `usecases/*.xml`，不另建注册表、"
      "不落 `data/_params/` 这类派生物。分相只影响**日志**的组织方式。")
    A("")
    A("```")
    A("data/_logs/dag/<YYYYMMDD>/<相>.jsonl")
    A("```")
    A("")
    A("一天一相一个文件（行内带 `pipeline` 字段）—— 若按 pipeline 再裂，"
      "一天就会散成几十个文件，反而更难翻。字段：`ts/run/phase/pipeline/node/module/event/in/out/ms`。")
    A("")
    A("双写设计：主日志保持**时间序**（`_dag` → stdout，看一次运行的完整轨迹），"
      "旁路 `_dag_ev` 才按相落 JSONL —— 避免「按相分文件后反而看不到时间顺序」这个反效果。")
    A("")
    A("相归属由 `smalltools/_phase_registry.phase_of(module, node_id)` 裁定"
      "（node_id 前缀 > module 映射 > 默认 C）；该模块**只做归相**，"
      "不维护 pipeline 清单、不存参数 —— XML 该是唯一源就只让它当唯一源。")
    A("")
    A("运行时还会在 stdout 打一行**分相票数流**，一眼看出哪一相砍狠了：")
    A("")
    A("```")
    A("[DAG 12:28:05]    ⇢ 分相票数流: A=13  B=220  C=60  D=45")
    A("```")
    A("")
    A("## 7. 迁移顺序（每步可回退）")
    A("")
    A("| 步 | 动作 | 验收 |")
    A("|---|---|---|")
    A("| 1 | 9 个 usecase 骨架（同一 pipeline，9 份参数） | 每条能跑出非空订单 |")
    A("| 2 | C1/C2 拆段 + 截断点 | 单轮耗时下降，top-k 前向不劣化 |")
    A("| 3 | 搬 C1 便宜因子（量价/形态/热度/盘中） | 与三态同锚点对比前向 5/10/20 |")
    A("| 4 | 搬 C2 贵因子（主力/机构/口诀/AI） | 同上 |")
    A("| 5 | 搬 D 硬否决（news_guard / channel_weave） | 单独统计「被否决组的 fwd5」，确认是负的 |")
    A("| 6 | ~~实现 `sub_pipeline`~~（2026-11-01 已完成）挂已有独立管线 | 子管线开关可独立 A/B |")
    A("| 7 | 三态下线（先停 bullish，再 oscillation，最后 bearish） | 连续 2 周不劣化 |")
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--md", default=None, help="Markdown 输出路径")
    ap.add_argument("--audit", action="store_true", help="只做三态冗余检查")
    args = ap.parse_args()

    seq, cfg_cnt = read_chains()
    print("读取 %d 条三态链" % len(seq))
    audit(seq)
    if args.audit:
        return
    md = build_md(seq)
    if args.md:
        os.makedirs(os.path.dirname(os.path.abspath(args.md)), exist_ok=True)
        open(args.md, "w", encoding="utf-8").write(md)
        print("已写入:", args.md)
    else:
        print()
        print(md)


if __name__ == "__main__":
    main()
