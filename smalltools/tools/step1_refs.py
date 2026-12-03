"""## Step1 第二阶段：把编译器列出的**形态引用**推进为 kStrength

前提：此时 StrategySignal 完全没动（Step2 还没开始），
所以 `Unresolved reference: strength` 只可能是形态字段 → 单向推进即可，不会震荡。

编译 → 收集未解析行 → 替换 → 再编译，直到无此类错误。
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
import subprocess

ROOT = _ROOT
ERR = re.compile(r"^e: file:///(.+?):(\d+):(\d+) (.*)$")
WORD = re.compile(r"(?<![\w$])strength(?![\w])")
SHORT = "file:///E:/Android/StockAnalysis/app/src/main/java/com/chin/stockanalysis/"


def build():
    p = subprocess.run([os.path.join(ROOT, "gradlew.bat"),
                        ":app:compileDebugKotlin", "--console=plain"],
                       cwd=ROOT, capture_output=True, text=True,
                       encoding="utf-8", errors="ignore", shell=True)
    txt = (p.stdout or "") + "\n" + (p.stderr or "")
    return [l.strip() for l in txt.splitlines() if l.strip().startswith("e: ")]


for rnd in range(1, 6):
    errs = build()
    fwd = {}
    for e in errs:
        m = ERR.match(e)
        if not m:
            continue
        pth, ln, msg = m.group(1), int(m.group(2)), m.group(4)
        if "Unresolved reference: strength" in msg:
            fwd.setdefault(pth, set()).add(ln)
    print("\n=== Round %d  总错误=%d  形态引用=%d(跨%d文件) ==="
          % (rnd, len(errs), sum(len(v) for v in fwd.values()), len(fwd)))
    if not fwd:
        if not errs:
            print("✅ Step1 完成，编译通过")
        else:
            print("剩余错误（非形态引用）：")
            for e in errs[:10]:
                print("   ", e.replace(SHORT, "")[:130])
        break
    for pth, lns in fwd.items():
        if not os.path.exists(pth):
            continue
        lines = open(pth, encoding="utf-8").read().splitlines()
        n = 0
        for ln in lns:
            i = ln - 1
            if 0 <= i < len(lines) and "strength" in lines[i]:
                lines[i] = WORD.sub("kStrength", lines[i])
                n += 1
        open(pth, "w", encoding="utf-8").write("\n".join(lines) + "\n")
        print("  → %-40s +%d 行" % (os.path.basename(pth), n))
