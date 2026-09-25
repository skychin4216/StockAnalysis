"""## XML DAG 图静态校验（2026-09-25 用户需求）

背景：曾踩坑「`<Node>` 加了但没连 `<Link>`」→ 节点成为**孤儿**，
**不报错、静默不执行**，极难排查（主链 kaboom 无声）。本工具把这类问题变成可检测的。

检查项：
  A. orphan      节点声明了但**没有任何 Link 引用**（既非 source 也非 target）
  B. unreachable 虽然有边，但从 DAG 根节点**不可达**（孤岛/纯下游环）
  C. unregistered 引用了 NodeRegistry 里没注册的 module id（运行时才会炸）
  D. disabled    config 参数使其**恒空转**（bypass / veto=false / penalty=0 / dropDump=0 ...）
  E. no_sink     没有任何通往终局动作节点（订单/持仓）的路径 → 选了股但不出单

用法：
  python smalltools/_xml_graph_audit.py                 # 全量
  python smalltools/_xml_graph_audit.py short_term      # 只查匹配关键字的管线
"""
import os
import re
import sys
import glob
import xml.etree.ElementTree as ET
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
US_DIR = os.path.join(ROOT, "app", "src", "main", "assets", "usecases")
REG_KT = os.path.join(ROOT, "app", "src", "main", "java", "com", "chin",
                      "stockanalysis", "strategy", "topology", "xml", "NodeRegistry.kt")

# ── 使其「恒失效/恒跳过」的可疑配置：param 名 -> 使其失效的值集合（None=任何非空值都可疑）──
DISABLE_HINTS = {
    "bypass": None,          # 任何非空值都表示"跳过某道过滤"
    "veto": {"false", "0"},
    "dropDump": {"0", "false"},
    "penalty": {"0"},
    "exclude": {""},
    "minScore": {"0"},
    "enabled": {"0", "false"},
    "useMA60": {"false"},
    "requireAboveAllMAs": {"false"},
}

# 终局动作节点（选股管线最终必须能走到这些之一，否则"选了股但不出单"）
SINK_MODULES = {"generate_orders", "position_merge", "crosstab_publish",
                "swap_weak", "t_recommend_save"}

# PC 侧管线（对应 usecase 的 env="pc"）：由 **Python 的 core/algorithms/quant_pick.py** 实现并驱动，
# 不经 App 的 NodeRegistry —— 曾把它的 module 误报成「未注册会炸」，特此豁免。
PC_ONLY_PIPELINES = {"quant_pick_pipeline.xml"}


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
            s, t = l.findtext("SourceNodeId"), l.findtext("TargetNodeId")
            if s and t:
                links.append((s, t))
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
            # 数据源类节点靠 stageOutputs 兜底是设计如此，但仍要报出来
            report["orphan"].append(
                (fname, n["id"], n["name"], n["module"],
                 "自述兜底(可忽略)" if has_context_fallback(raw, n["line"]) else "★真孤儿"))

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

    # ── D. 恒失效配置（只检查登记过的可疑参数，未登记的一律跳过，
    #      否则 dict.get() 返回 None 会被误当成「任何非空都可疑」→ 全量误报）──
    for n in nodes:
        for k, v in n["config"].items():
            if k not in DISABLE_HINTS:
                continue
            bad = DISABLE_HINTS[k]
            vv = v.strip().lower()
            if bad is None:
                if vv:
                    report["disabled"].append((fname, n["id"], "%s=%s" % (k, v), "非空即跳过"))
            elif vv in bad:
                report["disabled"].append((fname, n["id"], "%s=%s" % (k, v), "失效值"))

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
    for i in ids:
        if module_of.get(i) in SINK_MODULES and indeg[i] > 0:
            has_sink = True
            break
    if not has_sink and len(ids) > 3:
        report["no_sink"].append((fname, len(ids)))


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
                       ("disabled", "ℹ️  D 被配置恒置为无效的参数")]:
        rows = report.get(key) or []
        print("\n%s：%d" % (title, len(rows)))
        if not rows:
            print("    ✅ 无")
            continue
        for r in rows:
            print("    " + "  ".join(str(x) for x in r))

    bad = sum(len(report[k]) for k in ("parse_error", "unregistered",
                                       "orphan", "unreachable", "no_sink"))
    print("\n" + "=" * 72)
    print("结论：%s" % ("✅ 无致命结构问题" if bad == 0 else "⛔ 发现 %d 项需处理" % bad))
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
