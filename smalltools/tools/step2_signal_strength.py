"""## Step2：StrategySignal.strength -> signalStrength

沿用 Step1 验证过的编译驱动法（**改定义 → 编译列出引用 → 单向推进**）：
  ① 先改 StrategySignal.kt 的字段定义（含 brief() 里的 $strength 模板）
  ② 编译，把全部 `Unresolved reference: strength` 逐条推进为 signalStrength
  ③ 迭代直到 0 错误

关键：只做**单向推进**。Step1/Step3 已各自完成，此时仓库里不存在
“形态强度”未改完的情况，所以剩下的 unresolved strength 只属于 StrategySignal，
单向替换即可收敛，不会遇到之前那种 revert/forward 互相打架的震荡。

用法：  python smalltools/step2_signal_strength.py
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
JAVA = os.path.join(ROOT, "app", "src", "main", "java")
SIG = os.path.join(JAVA, "com", "chin", "stockanalysis", "strategy",
                   "models", "StrategySignal.kt")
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


# ── ① 改定义 ──
if os.path.exists(SIG):
    s = open(SIG, encoding="utf-8").read()
    if "signalStrength" not in s:
        s2 = WORD.sub("signalStrength", s)
        s2 = s2.replace("$strength", "$signalStrength")
        if s2 != s:
            open(SIG, "w", encoding="utf-8").write(s2)
            print("① 已改 StrategySignal.kt 定义")
        else:
            print("① StrategySignal.kt 无需改动")
    else:
        print("① StrategySignal.kt 已是 signalStrength（跳过）")

# ── ②③ 编译驱动，单向推进引用 ──
for rnd in range(1, 7):
    errs = build()
    fwd = {}
    for e in errs:
        m = ERR.match(e)
        if not m:
            continue
        pth, ln, msg = m.group(1), int(m.group(2)), m.group(4)
        # 两种都是「引用处还用旧名」→ 单向推进即可，均不会引起震荡：
        if ("Unresolved reference: strength" in msg
                or "Cannot find a parameter with this name: strength" in msg):
            fwd.setdefault(pth, set()).add(ln)
    print("\n=== Round %d  总错误=%d  signal引用=%d(跨%d文件) ==="
          % (rnd, len(errs), sum(len(v) for v in fwd.values()), len(fwd)))
    if not fwd:
        if not errs:
            print("✅ Step2 完成，编译通过")
        else:
            print("剩余错误需人工：")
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
                lines[i] = WORD.sub("signalStrength", lines[i])
                lines[i] = lines[i].replace("$strength", "$signalStrength")
                n += 1
        open(pth, "w", encoding="utf-8").write("\n".join(lines) + "\n")
        print("  → %-40s +%d 行" % (os.path.basename(pth), n))
