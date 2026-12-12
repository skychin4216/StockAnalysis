# -*- coding: utf-8 -*-
"""dist/ 下 exe 验证脚本：控制台 exe 跑完收集输出并分析，GUI exe 验证可启动常驻。

用法:
    python verify_exe.py              # 验证全部
    python verify_exe.py Screen GUI   # 只验证指定子串匹配的 exe
"""
import os
import re
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
DIST = os.path.join(ROOT, "dist")
LOG_DIR = os.path.join(ROOT, "logs")

# 控制台 exe：跑完即退出（结尾 input() 需喂回车）
CONSOLE_TIMEOUT = 300
# GUI exe：启动后等待秒数（onefile 解包 + 启动期网络请求较慢）
GUI_WAIT = 90

ERR_PATTERNS = [
    re.compile(r"Traceback \(most recent call last\)"),
    re.compile(r"^Exception", re.M),
    re.compile(r"ModuleNotFoundError|ImportError|DLL load failed"),
    re.compile(r"\[FAIL\]"),
]
# 结果关键行（用于摘要）
RESULT_PATTERNS = re.compile(
    r"✓|筛选结果|通过筛选|回测|胜率|收益率|夏普|最大回撤|总计|ERROR|失败|Warning")


def run_console_exe(path):
    """运行控制台 exe，返回 (status, elapsed, stdout)。"""
    t0 = time.time()
    try:
        p = subprocess.run(
            [path], cwd=ROOT, input=b"\n", timeout=CONSOLE_TIMEOUT,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        out = p.stdout.decode("utf-8", "replace")
        return ("exit=%d" % p.returncode, time.time() - t0, out)
    except subprocess.TimeoutExpired as e:
        raw = e.stdout or b""
        out = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
        return ("timeout>%ds" % CONSOLE_TIMEOUT, time.time() - t0, out)


def analyze_output(out):
    """返回 (errors[], highlights[])。"""
    errors = []
    for pat in ERR_PATTERNS:
        for m in pat.finditer(out):
            line_start = out.rfind("\n", 0, m.start()) + 1
            line_end = out.find("\n", m.end())
            errors.append(out[line_start:line_end if line_end > 0 else None].strip())
    highlights = []
    for line in out.splitlines():
        if RESULT_PATTERNS.search(line):
            highlights.append(line.strip())
    return errors, highlights


def verify_gui_exe(path):
    """启动 GUI exe，等待 GUI_WAIT 秒，检查进程存活与启动日志。"""
    log_path = os.path.join(LOG_DIR, "gui_exe_verify.log")
    os.makedirs(LOG_DIR, exist_ok=True)
    with open(log_path, "w", encoding="utf-8") as logf:
        t0 = time.time()
        proc = subprocess.Popen([path], cwd=ROOT, stdout=logf,
                                stderr=subprocess.STDOUT)
        time.sleep(GUI_WAIT)
        alive = proc.poll() is None
    # 杀进程树（onefile bootloader + 子进程）
    subprocess.run(["taskkill", "/pid", str(proc.pid), "/t", "/f"],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(2)
    with open(log_path, "r", encoding="utf-8", errors="replace") as f:
        out = f.read()
    errors, highlights = analyze_output(out)
    markers = [k for k in ("步骤3/3", "GUI启动中", "启动GUI") if k in out]
    return alive, time.time() - t0, markers, errors, highlights


def _find_exes():
    """2026-11-11：打包（现 build.py --mode 1）自 2026-10-29 起改 --onedir，
    产物变成 dist/<name>/<name>.exe，旧脚本只扫 dist/*.exe 会误报「无匹配 exe」。
    备份目录 _legacy_ref / *.old / *.bak 不参与验证。
    """
    out = []
    if not os.path.isdir(DIST):
        return out
    for name in os.listdir(DIST):
        p = os.path.join(DIST, name)
        if os.path.isfile(p) and name.lower().endswith(".exe"):
            out.append(p)
    for root, dirs, files in os.walk(DIST):
        dirs[:] = [d for d in dirs
                   if "_legacy" not in d.lower()
                   and not d.lower().startswith(("_new", "_bak", "_old"))
                   and not d.lower().endswith(("_old", ".bak"))]
        for f in files:
            lf = f.lower()
            if lf.endswith(".exe") and "_old" not in lf and not lf.endswith(".bak"):
                out.append(os.path.join(root, f))
    return sorted(set(out))


def main():
    filters = sys.argv[1:]
    exes = _find_exes()
    if filters:
        exes = [e for e in exes if any(k.lower() in os.path.basename(e).lower()
                                       for k in filters)]
    if not exes:
        print("dist/ 无匹配 exe")
        return 1

    print("=" * 70)
    print("验证 %d 个 exe: %s" % (len(exes),
                                  ", ".join(os.path.relpath(e, DIST) for e in exes)))
    report = []
    for name in exes:
        path = os.path.join(DIST, name)
        size_mb = os.path.getsize(path) / 1024 / 1024
        print("\n── %s (%.0f MB) ──" % (name, size_mb))
        if "GUI" in name.upper():
            alive, elapsed, markers, errors, highlights = verify_gui_exe(path)
            status = "PASS(存活%.0fs)" % elapsed if alive else "FAIL(提前退出)"
            print("  状态: %s | 启动标记: %s" % (status, markers or "无"))
        else:
            status, elapsed, out = run_console_exe(path)
            errors, highlights = analyze_output(out)
            print("  状态: %s | 耗时 %.1fs" % (status, elapsed))
        if errors:
            print("  错误(%d):" % len(errors))
            for e in errors[:5]:
                print("    ✗ " + e[:150])
        else:
            print("  错误: 无")
        if highlights:
            print("  关键输出:")
            for h in highlights[:12]:
                print("    " + h[:150])
        ok = ("FAIL" not in status) and not any(
            "Traceback" in e or "ModuleNotFound" in e or "ImportError" in e
            or "DLL load" in e for e in errors)
        report.append((name, ok))

    print("\n" + "=" * 70)
    for name, ok in report:
        print("  %s %s" % ("✓" if ok else "✗", name))
    return 0 if all(ok for _, ok in report) else 1


if __name__ == "__main__":
    sys.exit(main())
