# -*- coding: utf-8 -*-
"""XML DAG 三端同步审计（2026-09-29）。

背景：XML 是单一事实源，但「一个地方修改、三处生效」要求三端都实现了对应 module：
  · Python 端（PC 守护 + smalltools + exe）→ usecase_pipeline.py 的 @register("module")
  · Kotlin 端（APK）                        → NodeRegistry.kt 的 register("module")
只在一端注册 = 该节点在另一端是死节点（APK 上会"运行时才炸"或被跳过）。

检查项：
  1. 三端 module 覆盖矩阵（缺哪端就是不同步）
  2. 未被任何 usecase 引用的 pipeline（永远不会被调用）
  3. 节点声明了但无任何 Link 引用（孤儿）
  4. 显式关闭 / 有意放宽的节点（bypass / enabled=false / veto=false ...）

用法： python smalltools/_xml_sync_audit.py [--only-missing]
"""
import argparse
import glob
import os
import re
import sys
from collections import defaultdict

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
US_DIR = os.path.join(ROOT, "app", "src", "main", "assets", "usecases")
PY_PIPE = os.path.join(US_DIR, "usecase_pipeline.py")
REG_KT = os.path.join(ROOT, "app", "src", "main", "java", "com", "chin", "stockanalysis",
                      "strategy", "topology", "xml", "NodeRegistry.kt")

# 已知「设计如此」：PC 侧专属管线由 Python 实现，不经 App 的 NodeRegistry
PC_ONLY_PIPELINES = {"etf_dip_pipeline.xml", "etf_industry_scan_pipeline.xml",
                     "etf_holdings_top5_pipeline.xml", "main_force_focus_pipeline.xml",
                     "quant_pick_pipeline.xml"}
# 无输入依赖的控制/环境类节点：作为孤儿也安全（Layer0 并行执行）
NO_INPUT_MODULES = {"bg_manager", "adaptive_params", "data_import", "market_context",
                    "news_strength", "a_market_analysis", "fitting_save", "data_export_sync"}


def py_registered():
    """Python 端：usecase_pipeline.py 里 @register("xxx") 的全集。"""
    if not os.path.exists(PY_PIPE):
        return set()
    txt = open(PY_PIPE, encoding="utf-8").read()
    out = set()
    for m in re.finditer(r'@register\(\s*([^)]*)\)', txt):
        for q in re.findall(r'"([^"]+)"', m.group(1)):
            out.add(q)
    return out


def kt_registered():
    """Kotlin 端：NodeRegistry.kt 里 register("xxx") 的全集。"""
    if not os.path.exists(REG_KT):
        return set()
    return set(re.findall(r'register\(\s*"([^"]+)"', open(REG_KT, encoding="utf-8").read()))


def parse_xml(path):
    txt = open(path, encoding="utf-8").read()
    base = os.path.basename(path)
    is_usecase = "<usecase" in txt
    desc = ""
    m = re.search(r'<description>(.*?)</description>', txt, re.S)
    if m:
        desc = " ".join(m.group(1).split())
    if not desc:
        m = re.search(r'name="([^"]+)"', txt)
        desc = m.group(1) if m else ""
    nodes = []
    for nm in re.finditer(r'<Node\s+id="([^"]+)"[^>]*?name="([^"]*)"[^>]*?module="([^"]+)"', txt):
        nodes.append((nm.group(1), nm.group(2), nm.group(3)))
    if not nodes:  # 兼容属性顺序不同的写法
        for blk in re.finditer(r'<Node\b[^>]*>', txt):
            tag = blk.group(0)
            i = re.search(r'id="([^"]+)"', tag)
            n = re.search(r'name="([^"]*)"', tag)
            mo = re.search(r'module="([^"]+)"', tag)
            if i and mo:
                nodes.append((i.group(1), n.group(1) if n else "", mo.group(1)))
    links = re.findall(r'<SourceNodeId>([^<]+)</SourceNodeId>', txt)
    links += re.findall(r'<TargetNodeId>([^<]+)</TargetNodeId>', txt)
    refs = [r.split("/")[-1] for r in re.findall(r'<pipeline ref="([^"]+)"', txt)]
    return dict(file=base, usecase=is_usecase, desc=desc, nodes=nodes,
                touched=set(links), refs=refs)


def main():
    ap = argparse.ArgumentParser(description="XML DAG 三端同步审计")
    ap.add_argument("--only-missing", action="store_true", help="只打印缺失/未调用项")
    args = ap.parse_args()

    files = sorted(glob.glob(os.path.join(US_DIR, "*.xml")))
    docs = [parse_xml(f) for f in files]
    pymods, ktmods = py_registered(), kt_registered()

    used = defaultdict(set)          # module -> files
    for d in docs:
        for _i, _n, mo in d["nodes"]:
            used[mo].add(d["file"])

    print("=" * 78)
    print("XML DAG 三端同步审计  XML=%d（usecase %d / pipeline %d）  Python注册=%d  Kotlin注册=%d"
          % (len(docs), sum(1 for d in docs if d["usecase"]),
             sum(1 for d in docs if not d["usecase"]), len(pymods), len(ktmods)))
    print("=" * 78)

    # 1. 三端覆盖
    miss_py = {m: fs for m, fs in used.items() if m not in pymods}
    miss_kt = {m: fs for m, fs in used.items() if m not in ktmods}
    print("\n【1】三端 module 覆盖（❌ = 该端未实现，节点在此端是死的）")
    if not args.only_missing:
        print("%-26s | %-8s | %-8s" % ("module", "Python", "Kotlin"))
        for m in sorted(used):
            print("%-26s | %-8s | %-8s" % (m, "✅" if m in pymods else "❌",
                                           "✅" if m in ktmods else "❌"))
    print("\n  ❌ Python 未注册（PC/exe 死节点）：%d" % len(miss_py))
    for m, fs in sorted(miss_py.items()):
        print("     %-26s ← %s" % (m, ",".join(sorted(fs))[:70]))
    print("  ❌ Kotlin 未注册（APK 死节点/运行时才炸）：%d" % len(miss_kt))
    for m, fs in sorted(miss_kt.items()):
        mark = "  (PC专属，可豁免)" if fs <= PC_ONLY_PIPELINES else ""
        print("     %-26s ← %s%s" % (m, ",".join(sorted(fs))[:70], mark))

    # 2. 未被任何 usecase 引用的 pipeline
    referenced = set()
    for d in docs:
        if d["usecase"]:
            referenced.update(d["refs"])
    unused = [d for d in docs if not d["usecase"] and d["file"] not in referenced]
    print("\n【2】未被任何 usecase 引用的 pipeline（永不调用）：%d / %d"
          % (len(unused), sum(1 for d in docs if not d["usecase"])))
    for d in unused:
        mods = sorted({mo for _i, _n, mo in d["nodes"]})
        print("  %-42s %s" % (d["file"], d["desc"][:34]))
        print("       模块: %s" % ",".join(mods)[:96])

    # 3. 孤儿节点
    print("\n【3】孤儿节点（声明了但无任何 Link 引用）")
    for d in docs:
        for nid, nname, mo in d["nodes"]:
            if nid not in d["touched"]:
                tag = ("L0并行(可忽略)" if mo in NO_INPUT_MODULES
                       else "PC专属(可忽略)" if d["file"] in PC_ONLY_PIPELINES
                       else "★真孤儿(需接线)")
                print("  %-38s %-16s %-22s %s" % (d["file"], nid, (nname or mo)[:20], tag))

    # 4. 显式关闭 / 有意放宽
    print("\n【4】显式关闭/降档配置")
    pat = re.compile(r'<param name="(bypass|enabled|penalty|dropDump|minScore|veto|'
                     r'useMA60|requireAboveAllMAs)" value="([^"]*)"')
    for f in files:
        txt = open(f, encoding="utf-8").read()
        base = os.path.basename(f)
        for m in pat.finditer(txt):
            k, v = m.group(1), m.group(2)
            if v.lower() in ("0", "false", "none", "") or k == "bypass":
                kind = "显式关闭/跳过" if (k == "bypass" or v.lower() in ("0", "false")) else "降档"
                line = txt[:m.start()].count("\n") + 1
                nid = ""
                seg = txt[:m.start()]
                mi = list(re.finditer(r'<Node\s+id="([^"]+)"', seg))
                if mi:
                    nid = mi[-1].group(1)
                print("  %-38s %-10s %s=%-18s %s" % (base, nid, k, v, kind))
    return 0


if __name__ == "__main__":
    sys.exit(main())
