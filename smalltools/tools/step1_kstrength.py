"""## Step1（分步执行第一步）：只改 K线形态强度的**定义文件**

严格分步：本步**只碰形态类定义**，不碰 StrategySignal、不碰 minScore。
改完用编译器驱动 —— 编译器会把所有引用到该字段的地方逐条列出，再逐个修，
避免全仓猜测式替换（上次 273 处一起替换导致错误交叉无法归因，就是这个教训）。

形态强度的定义集中在：
  CandlePatternDetector.kt  （K线形态检测，含形态数据类）
  TechTags.kt               （技术/形态标签）

用法：  python smalltools/step1_kstrength.py --dry
        python smalltools/step1_kstrength.py --apply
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

PATTERN_DEF_FILES = {"CandlePatternDetector.kt", "TechTags.kt"}
# 独立词 strength：前后非 [A-Za-z0-9_$]，天然排除 news_strength（前接下划线）
WORD = re.compile(r"(?<![\w$])strength(?![\w])")


def main():
    apply = "--apply" in sys.argv
    total, todo = 0, []
    for p in glob.glob(os.path.join(JAVA, "**", "*.kt"), recursive=True):
        if os.path.basename(p) not in PATTERN_DEF_FILES:
            continue
        try:
            lines = open(p, encoding="utf-8").read().splitlines()
        except (OSError, UnicodeDecodeError):
            continue
        edits = []
        for i, ln in enumerate(lines):
            if WORD.search(ln):
                # 跳过字符串字面量里的 key（如 "strength"），只改标识符
                hits = []
                for m in WORD.finditer(ln):
                    if m.start() > 0 and ln[m.start() - 1] in "\"'":
                        continue
                    hits.append(m)
                if hits:
                    edits.append((i, WORD.sub("kStrength", ln)))
        if edits:
            for i, new in edits:
                lines[i] = new
            total += len(edits)
            todo.append((p, len(edits)))
            if apply:
                open(p, "w", encoding="utf-8").write("\n".join(lines) + "\n")
    print("%s Step1 形态定义文件：%d 处 / %d 文件"
          % ("【已写入】" if apply else "【预演】", total, len(todo)))
    for p, n in todo:
        print("   %-32s x%d" % (os.path.basename(p), n))
    if apply:
        print("\n下一步：跑编译，把引用到该字段的地方全部列出来逐个修。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
