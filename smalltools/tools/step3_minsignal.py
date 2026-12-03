"""## Step3（在 Step2 之前独立执行）：minScore -> minSignalStrength

范围是**自包含**的，不触碰 StrategySignal.strength，因此可在 Step2 之前单独做并编译通过：
  1. SmartMoneyFilterNode 的构造参数/内部字段（PipelineNodes.kt）
  2. NodeRegistry 注册处读取的 config key（NodeRegistry.kt）
  3. XML 中 module="smart_money_filter" 节点的 <param name="minScore">

⚠️ 必须**排除**其它节点的同名参数：
  FinancialHealthNode.minScore 比的是**本地财务分**（`if (score >= minScore)`），
  语义完全不同，改了会改坏。

用法：  --dry 预演 / --apply 执行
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

import os
import re
import sys
import glob

ROOT = _ROOT
JAVA = os.path.join(ROOT, "app", "src", "main", "java")
ASSETS = os.path.join(ROOT, "app", "src", "main", "assets")
WORD = re.compile(r"(?<![\w$])minScore(?![\w])")


def in_class_range(txt, cls):
    """返回 class Xxx 之后到下一个顶层 class/object 之间的 (start, end)。"""
    m = re.search(r"class\s+%s\b" % cls, txt)
    if not m:
        return None
    rest = txt[m.end():]
    nxt = re.search(r"\n(class|object)\s+\w", rest)
    end = m.end() + (nxt.start() if nxt else len(rest))
    return (m.end(), end)


def in_register_range(txt, module):
    m = re.search(r'register\(\s*"%s"\s*\)' % module, txt)
    if not m:
        return None
    rest = txt[m.end():]
    nxt = re.search(r'\n\s*register\(\s*"', rest)
    end = m.end() + (nxt.start() if nxt else len(rest))
    return (m.end(), end)


def plan_java():
    out = []
    for cls, kind in (("SmartMoneyFilterNode", "class"),):
        pass
    hits = {}
    # 1) 节点类本体
    for p in glob.glob(os.path.join(JAVA, "**", "*.kt"), recursive=True):
        try:
            txt = open(p, encoding="utf-8").read()
        except (OSError, UnicodeDecodeError):
            continue
        n = 0
        rng = in_class_range(txt, "SmartMoneyFilterNode")
        if rng:
            n += len(WORD.findall(txt[rng[0]:rng[1]]))
        rng2 = in_register_range(txt, "smart_money_filter")
        if rng2:
            n += len(WORD.findall(txt[rng2[0]:rng2[1]]))
        if n:
            hits[p] = n
    out.extend(hits.items())
    return out


def plan_xml():
    import xml.etree.ElementTree as ET
    out = {}
    for p in glob.glob(os.path.join(ASSETS, "**", "*.xml"), recursive=True):
        try:
            raw = open(p, encoding="utf-8").read()
            root = ET.fromstring(raw)
        except (OSError, ET.ParseError):
            continue
        n = 0
        nl = root.find("NodeList")
        if nl is None:
            continue
        for node in nl.findall("Node"):
            if node.get("module") != "smart_money_filter":
                continue
            c = node.find("config")
            if c is None:
                continue
            for prm in c.findall("param"):
                if prm.get("name") == "minScore":
                    n += 1
        if n:
            out[p] = n
    return out.items()


def main():
    apply = "--apply" in sys.argv
    pj, px = plan_java(), list(plan_xml())
    tj, tx = sum(c for _, c in pj), sum(c for _, c in px)
    print("%s Java %d 文件 %d 处 | XML %d 文件 %d 处"
          % ("【已写入】" if apply else "【预演】", len(pj), tj, len(px), tx))
    for p, c in pj:
        print("   JAVA %-62s x%d" % (os.path.basename(p), c))
    for p, c in px[:20]:
        print("   XML  %-62s x%d" % (os.path.basename(p), c))
    if not apply:
        print("\n(预演结束，未写入。加 --apply 执行)")
        return 0

    for p, _ in pj:
        txt = open(p, encoding="utf-8").read()
        rng = in_class_range(txt, "SmartMoneyFilterNode")
        if rng:
            seg = WORD.sub("minSignalStrength", txt[rng[0]:rng[1]])
            txt = txt[:rng[0]] + seg + txt[rng[1]:]
        txt2 = txt
        rng2 = in_register_range(txt2, "smart_money_filter")
        if rng2:
            seg = WORD.sub("minSignalStrength", txt2[rng2[0]:rng2[1]])
            txt2 = txt2[:rng2[0]] + seg + txt2[rng2[1]:]
        open(p, "w", encoding="utf-8").write(txt2)
    for p, _ in px:
        s = open(p, encoding="utf-8").read()
        for m in re.finditer(
                r'(<Node[^>]*module="smart_money_filter"[^>]*>(.*?)</Node>)', s, re.S):
            blk = m.group(1)
            nb = re.sub(r'(<param\s+name=")minScore(")',
                        r'\1minSignalStrength\2', blk)
            s = s.replace(blk, nb, 1)
        open(p, "w", encoding="utf-8").write(s)
    print("\n✅ Step3 已写入。下一步跑编译验证。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
