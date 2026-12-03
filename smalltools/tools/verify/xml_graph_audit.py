"""## XML DAG 图静态校验（2026-09-25 用户需求）

背景：曾踩坑「`<Node>` 加了但没连 `<Link>`」→ 节点成为**孤儿**，
排查极难（主链 kaboom 无声）。本工具把这类问题变成可检测的。
（注意：孤儿不等同于「不执行」，见下方 A 项说明 —— 它照样在 Layer0 跑。）

检查项：
  A. orphan      节点声明了但**没有任何 Link 引用**（既非 source 也非 target）
  B. unreachable 虽然有边，但从 DAG 根节点**不可达**（孤岛/纯下游环）
  C. unregistered 引用了 NodeRegistry 里没注册的 module id（运行时才会炸）
  D. disabled    config 使其空转或降档，分两档：
       D1 显式关闭/跳过  bypass=xxx / enabled=false / penalty=0 / dropDump=0 / minScore=0
           → 节点这道闸**恒定不生效**，须确认有实验依据（如 bypass=idiom 有注释）
       D2 有意放宽      veto=false / useMA60=false / requireAboveAllMAs=false
           → 只是**少一道条件**，节点仍打分，属调档不是失效，仅提示不告警
  E. no_sink     没有任何通往终局动作节点（订单/持仓）的路径 → 选了股但不出单

关于 A 孤儿的重要事实（2026-09-25 核实 DagPipeline.topologicalSort）：
  执行器用 **Kahn 入度分层**，孤儿节点入度=0 → 落在 **Layer 0 照常执行**，
  并不会"静默不执行"。真正的风险是：孤儿若**依赖上游 stageOutputs**，
  会在 Layer 0 早于上游跑，读到空值。故孤儿按「是否依赖上游」分级：
  - L0并行(可忽略)：无输入依赖的控制/环境类节点（bg_manager/adaptive_params/…）
  - ★真孤儿(需接线)：需要上游数据、却没连边 → 会在 Layer0 空跑

用法：
  python smalltools/verify/xml_graph_audit.py                 # 全量
  python smalltools/verify/xml_graph_audit.py short_term      # 只查匹配关键字的管线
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

import os
import re
import sys
import glob
import xml.etree.ElementTree as ET
from collections import defaultdict

ROOT = _ROOT
US_DIR = os.path.join(ROOT, "app", "src", "main", "assets", "usecases")
REG_KT = os.path.join(ROOT, "app", "src", "main", "java", "com", "chin",
                      "stockanalysis", "strategy", "topology", "xml", "NodeRegistry.kt")

# ── D1：使该道闸「恒不生效」的可疑配置：param 名 -> 失效值集合（None=任何非空值都算）──
DISABLE_HINTS = {
    "bypass": None,          # 任何非空值都表示"跳过某道过滤"
    "enabled": {"false", "0"},
    "penalty": {"0"},
    "dropDump": {"0", "false"},
    "minScore": {"0"},
    "exclude": {""},
}

# ── D2：只是「少一道条件」的调档（节点仍在工作），仅提示不告警 ──
RELAX_HINTS = {
    "veto": {"false", "0"},
    "useMA60": {"false"},
    "requireAboveAllMAs": {"false"},
}

# ── 无输入依赖的控制/环境类节点：作为孤儿也安全（Layer0 并行执行）──
NO_INPUT_MODULES = {
    "bg_manager", "adaptive_params", "data_import", "market_context",
    "news_strength", "a_market_analysis", "fitting_save", "data_export_sync",
    # 2026-10-25：纯源节点 / 有意拆边（自取外部数据，不依赖上游 stageOutputs，孤儿安全）
    "etf_flow_leader",   # 自取 ETF榜+板块资金流；efDirectHits 供其它 pipeline 的 mf_focus_consolidate 按名消费
    "etf_gate",          # 2026-10-24 有意拆掉全部出边（暴跌期也要跑 ETF 低吸），输出仅作备注
}

# 终局动作节点（选股管线最终必须能走到这些之一，否则"选了股但不出单"）
SINK_MODULES = {"generate_orders", "position_merge", "crosstab_publish",
                "swap_weak", "t_recommend_save"}

# PC 侧管线（对应 usecase 的 env="pc"）：由 **Python 的 core/algorithms/quant_pick.py** 实现并驱动，
# 不经 App 的 NodeRegistry —— 曾把它的 module 误报成「未注册会炸」，特此豁免。
PC_ONLY_PIPELINES = {"quant_pick_pipeline.xml",
                     # 2026-11-01：四相五层链仅 PC/exe（GSP 扩散快照由 PC 算，APK 待接缓存）
                     "phase_a_prior_pipeline.xml", "phase_b_screen_pipeline.xml",
                     "phase_c_score_pipeline.xml", "phase_d_veto_pipeline.xml",
                     "phase_e_exec_pipeline.xml"}


# ── 代码引用自动定位（2026-09-26 用户连续问「这些配置真的没被引用吗」）──
# 对每个可疑 param 名 / module id，在源码里搜 `"xxx"` 出现处（Kotlin config["x"] / Python cfg.get("x")）
SRC_DIRS = [
    os.path.join(ROOT, "app", "src", "main", "java"),
    os.path.join(ROOT, "smalltools"),
    os.path.join(ROOT, "app", "src", "main", "assets", "usecases"),
    os.path.join(ROOT, "AutoQuant", "ui"),
]
_REF_CACHE = {}


def code_refs(token, limit=4):
    """在源码里定位 token（参数名/module id）的引用，返回 [相对路径:行]（最多 limit 条）。"""
    if not token:
        return []
    if token in _REF_CACHE:
        return _REF_CACHE[token]
    pat = re.compile(r'["\']' + re.escape(token) + r'["\']')
    hits = []
    for base in SRC_DIRS:
        if not os.path.isdir(base) or len(hits) >= limit:
            continue
        for cur, _dirs, files in os.walk(base):
            if len(hits) >= limit:
                break
            for fn in sorted(files):
                if not fn.endswith((".kt", ".py")):
                    continue
                p = os.path.join(cur, fn)
                try:
                    with open(p, encoding="utf-8", errors="ignore") as fh:
                        for i, line in enumerate(fh, 1):
                            if pat.search(line):
                                hits.append("%s:%d" % (
                                    os.path.relpath(p, ROOT).replace("\\", "/"), i))
                                break          # 每个文件只记首个命中，避免刷屏
                except OSError:
                    continue
                if len(hits) >= limit:
                    break
    _REF_CACHE[token] = hits
    return hits


def registered_modules():
    """从 NodeRegistry.kt 抽 register("xxx") 的 module id 全集。"""
    if not os.path.exists(REG_KT):
        return set()
    txt = open(REG_KT, encoding="utf-8").read()
    return set(re.findall(r'register\(\s*"([^"]+)"', txt))


def parse(path):
    """→ (nodes[{id,name,module,config,src_line}], links[(s,t)], raw_lines)"""
    raw = open(path, encoding="utf-8").read().splitlines()
    root = ET.parse(path).getroot()
    nodes = []
    nl = root.find("NodeList")
    if nl is not None:
        for n in nl.findall("Node"):
            nid = n.get("id") or ""
            # 定位行号，用于回读注释判断是否"自述 stageOutputs 兜底"
            line = next((i for i, l in enumerate(raw) if 'id="%s"' % nid in l), -1)
            cfg = {}
            c = n.find("config")
            if c is not None:
                for p in c.findall("param"):
                    cfg[p.get("name")] = (p.get("value") or "")
            nodes.append({"id": nid, "name": n.get("name") or "",
                          "module": n.get("module") or "", "config": cfg,
                          "line": line})
    links = []
    lks = root.find("Links")
    if lks is not None:
        for l in lks.findall("Link"):
            # 2026-10-25：兼容属性简写 <Link source="a" target="b"/> / <Link from="a" to="b"/>。
            # 与 Kotlin PipelineXmlParser.parseDagEdges 同口径；此前只认子元素，
            # 导致 holdings_mgmt / t_trade / quant_pick 三个文件被整片误报成孤儿。
            s = l.findtext("SourceNodeId") or l.get("source") or l.get("from")
            t = l.findtext("TargetNodeId") or l.get("target") or l.get("to")
            if s and t:
                links.append((s.strip(), t.strip()))
    return nodes, links, raw


def has_context_fallback(raw, line):
    """节点附近注释是否自述「从 stageOutputs/context 兜底读取」——这类无 Link 属正常。"""
    if line < 0:
        return False
    lo, hi = max(0, line - 6), min(len(raw), line + 4)
    seg = " ".join(raw[lo:hi])
    return ("stageOutputs" in seg or "context 兜底" in seg or "根节点" in seg)


def audit(path, mods, report):
    fname = os.path.basename(path)
    try:
        nodes, links, raw = parse(path)
    except ET.ParseError as e:
        report["parse_error"].append((fname, str(e)))
        return
    if not nodes:
        return
    # 整条管线没有 Link ≠ 有 bug：用例可用 UseCase <steps> 顺序编排 + stageOutputs 传递
    # （典型：t_trade 做T管线）。单独归类，不要刷成满屏「真孤儿」。
    if not links:
        report["no_link_pipeline"].append((fname, len(nodes)))
        return
    ids = {n["id"] for n in nodes}
    touched = {x for pair in links for x in pair}
    module_of = {n["id"]: n["module"] for n in nodes}

    # ── A. 孤儿：完全没有被 Link 引用 ──
    for n in nodes:
        if n["id"] not in touched:
            # 无输入依赖（控制/环境类）或自述 stageOutputs 兜底 → Layer0 并行执行，安全
            if n["module"] in NO_INPUT_MODULES:
                tag = "L0并行(可忽略)"
            elif has_context_fallback(raw, n["line"]):
                tag = "自述兜底(可忽略)"
            else:
                tag = "★真孤儿(需接线)"
            report["orphan"].append(
                (fname, n["id"], n["name"], n["module"], tag))

    # ── B. 不可达：不是孤儿，但从根走不到 ──
    out = defaultdict(list)
    indeg = defaultdict(int)
    for s, t in links:
        out[s].append(t)
        indeg[t] += 1
    roots = [i for i in ids if indeg[i] == 0]
    seen, stack = set(roots), list(roots)
    while stack:
        cur = stack.pop()
        for nx in out[cur]:
            if nx not in seen:
                seen.add(nx)
                stack.append(nx)
    for i in sorted(ids - seen):
        # 纯靠 stageOutputs 兜底的根节点会被算 roots，正常；这里只报真的到不了的
        report["unreachable"].append((fname, i, module_of.get(i, "?")))

    # ── C. module 未注册（PC 侧管线由 Python 实现，不在 App 的 NodeRegistry 里）──
    for n in nodes:
        if n["module"] and n["module"] not in mods and fname not in PC_ONLY_PIPELINES:
            report["unregistered"].append((fname, n["id"], n["module"]))

    # ── D. 空转/降档配置（只检查登记过的参数，未登记的一律跳过，
    #      否则 dict.get() 返回 None 会被误当成「任何非空都可疑」→ 全量误报）──
    for n in nodes:
        for k, v in n["config"].items():
            vv = v.strip().lower()
            hint = DISABLE_HINTS.get(k, "__NOT_D1__")
            if hint != "__NOT_D1__":
                if hint is None:
                    if vv:
                        report["disabled"].append((fname, n["id"], "%s=%s" % (k, v), "显式跳过"))
                elif vv in hint:
                    report["disabled"].append((fname, n["id"], "%s=%s" % (k, v), "失效值"))
            elif k in RELAX_HINTS and vv in RELAX_HINTS[k]:
                report["relaxed"].append((fname, n["id"], "%s=%s" % (k, v), "降档(仍在工作)"))

    # ── E. 无出口：到不了任何终局动作节点 ──
    def reach(start):
        s, q = {start}, [start]
        while q:
            c = q.pop()
            for nx in out[c]:
                if nx not in s:
                    s.add(nx)
                    q.append(nx)
        return s
    has_sink = False
    declares_sink = any(module_of.get(i) in SINK_MODULES for i in ids)
    for i in ids:
        if module_of.get(i) in SINK_MODULES and indeg[i] > 0:
            has_sink = True
            break
    if not has_sink and len(ids) > 3:
        # 压根没声明出单节点 = 分析/公共层（ETF扫描、实仓诊断、L0/L1公共层），设计如此；
        # 声明了却没有任何 Link 指向它 = 真「选了股但不出单」
        tag = "★真无出口(出单节点没接线)" if declares_sink else "分析/公共层(可忽略)"
        report["no_sink"].append((fname, len(ids), tag))


def main():
    mods = registered_modules()
    kw = sys.argv[1] if len(sys.argv) > 1 else None
    report = defaultdict(list)
    files = sorted(glob.glob(os.path.join(US_DIR, "*.xml")))
    if kw:
        files = [f for f in files if kw in os.path.basename(f)]
    for f in files:
        audit(f, mods, report)

    print("=" * 72)
    print("XML DAG 图校验  目录=%s  已注册module=%d  待查文件=%d"
          % (os.path.relpath(US_DIR, ROOT), len(mods), len(files)))
    print("=" * 72)

    for key, title in [("parse_error", "⛔ XML 解析失败"),
                       ("unregistered", "⛔ 引用了未注册的 module（运行时才炸）"),
                       ("orphan", "⚠️  A 孤儿节点（无 Link 引用）"),
                       ("unreachable", "⚠️  B 不可达节点（根节点走不到）"),
                       ("no_sink", "⚠️  E 无终局动作节点（选了股但不出单）"),
                       ("disabled", "ℹ️  D1 显式关闭/跳过（须有实验依据）"),
                       ("relaxed", "ℹ️  D2 有意放宽（少一道条件，节点仍工作）")]:
        rows = report.get(key) or []
        print("\n%s：%d" % (title, len(rows)))
        if not rows:
            print("    ✅ 无")
            continue
        for r in rows:
            line = "    " + "  ".join(str(x) for x in r)
            # 附「代码引用」：param 名 / module id 在源码里的落点，证明它到底有没有被用
            tok = None
            if key in ("disabled", "relaxed"):
                tok = str(r[2]).split("=")[0]
            elif key == "orphan":
                tok = r[3] if len(r) > 3 else None
            if tok:
                refs = code_refs(tok)
                line += ("   →引用: " + "、".join(refs)) if refs else "   →引用: ⚠️ 源码未见"
            print(line)

    # 只有「★真孤儿(需接线)」计入致命；L0并行/自述兜底属设计如此，不计
    real_orphan = sum(1 for r in report.get("orphan") or [] if "真孤儿" in str(r[-1]))
    real_nosink = sum(1 for r in report.get("no_sink") or [] if "真无出口" in str(r[-1]))
    bad = sum(len(report[k]) for k in ("parse_error", "unregistered",
                                       "unreachable")) + real_orphan + real_nosink
    print("\n" + "=" * 72)
    print("结论：%s" % ("✅ 无致命结构问题" if bad == 0 else "⛔ 发现 %d 项需处理" % bad))
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
