# -*- coding: utf-8 -*-
"""批量把 channel_weave_filter 节点接入 live 选股 pipeline（短/中/长 × bullish/oscillation/bearish + 基础 mid/long）。

插入位置：n_smart 之后、n_newsguard 之前。
长线 pipeline 关掉织布机(weavePeriods="")，只保留上升通道破位软罚。
脚本写盘（per 环境约定，script 写盘可靠）。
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

USCASE_DIR = os.path.abspath(os.path.join(_ROOT, "..",
                                          "app", "src", "main", "assets", "usecases"))

TARGET_PREFIXES = ("short_term_", "mid_term_", "long_term_")
SKIP_FILES = {"ai_filter_pipeline.xml"}

NODE_BLOCK = '''    <Node id="n_channel_weave" name="上升通道破位/织布机过滤" module="channel_weave_filter">
      <Param name="enabled" value="true" />
      <Param name="channelWin" value="120" />
      <Param name="channelPenalty" value="4.0" />
      <Param name="channelBuyDipMult" value="1.5" />
      <Param name="weaveWin" value="10" />
      <Param name="weaveAmpMax" value="2.5" />
      <Param name="weaveRevRatio" value="0.5" />
      <Param name="weavePenalty" value="5.0" />
      <Param name="weavePeriods" value="%s" />
    </Node>
'''

NEW_LINK = '''    <Link>
      <SourceNodeId>n_channel_weave</SourceNodeId>
      <SourcePortId>0</SourcePortId>
      <TargetNodeId>n_newsguard</TargetNodeId>
      <TargetPortId>0</TargetPortId>
    </Link>'''

LINK_RE = re.compile(
    r'(<Link>\s*<SourceNodeId>n_smart</SourceNodeId>.*?<TargetNodeId>)n_newsguard(</TargetNodeId>.*?</Link>)',
    re.DOTALL)


def process(fname):
    fpath = os.path.join(USCASE_DIR, fname)
    if not os.path.exists(fpath):
        return (fname, "MISSING")
    with open(fpath, "r", encoding="utf-8") as fh:
        text = fh.read()
    if "channel_weave_filter" in text:
        return (fname, "ALREADY")
    if "n_smart" not in text or "n_newsguard" not in text:
        return (fname, "SKIP(no n_smart/n_newsguard)")
    if "</NodeList>" not in text:
        return (fname, "SKIP(no </NodeList>)")
    if not LINK_RE.search(text):
        return (fname, "SKIP(no n_smart->n_newsguard link)")

    weave = "" if fname.startswith("long_term_") else "short,mid"
    text = text.replace("</NodeList>", NODE_BLOCK % weave + "</NodeList>")
    text = LINK_RE.sub(lambda m: m.group(1) + "n_channel_weave" + m.group(2) + "\n" + NEW_LINK, text)

    with open(fpath, "w", encoding="utf-8") as fh:
        fh.write(text)
    return (fname, "OK(weave=%s)" % weave)


def main():
    files = sorted(f for f in os.listdir(USCASE_DIR)
                   if f.endswith("_pipeline.xml") and f not in SKIP_FILES
                   and any(f.startswith(p) for p in TARGET_PREFIXES))
    results = [process(f) for f in files]
    lines = ["channel_weave_filter 注入结果:"] + ["  %-40s %s" % (a, b) for a, b in results]
    report = "\n".join(lines)
    print(report)
    dst = os.path.join(_ROOT, "..",
                       "data", "_inject_channel_weave_report.txt")
    with open(dst, "w", encoding="utf-8") as fh:
        fh.write(report)
    print("[report] " + dst)


if __name__ == "__main__":
    main()
