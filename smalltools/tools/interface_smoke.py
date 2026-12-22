# -*- coding: utf-8 -*-
"""按 data/interface_registry.json 统一冒烟所有登记接口（2026-12-20）。

用法：
  python smalltools/tools/interface_smoke.py                # 跑全部 enabled
  python smalltools/tools/interface_smoke.py --skip-heavy   # 跳过 heavy=true
  python smalltools/tools/interface_smoke.py --only qmt     # 只跑某 category
  python smalltools/tools/interface_smoke.py --list         # 只列出注册表

判据由注册表 success 字段给出：exit_code + stdout_contains/stdout_not_contains。
dangerous/external_send 接口不进注册表，见 excluded_dangerous。
"""
import argparse
import json
import os
import subprocess
import sys
import time

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
REGISTRY = os.path.join(ROOT, "data", "interface_registry.json")
REPORT = os.path.join(ROOT, "data", "stats", "interface_smoke_report.json")


def load_registry():
    with open(REGISTRY, encoding="utf-8") as f:
        return json.load(f)


def run_one(iface):
    cmd = list(iface["command"])
    cmd[0] = sys.executable if cmd and cmd[0] == "python" else cmd[0]
    timeout = int(iface.get("timeout_sec", 60))
    t0 = time.time()
    try:
        r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True,
                           errors="ignore", timeout=timeout)
        code, out = r.returncode, (r.stdout or "") + "\n" + (r.stderr or "")
    except subprocess.TimeoutExpired:
        code, out = "TIMEOUT", ""
    success = iface.get("success") or {}
    reasons = []
    if code != success.get("exit_code", 0):
        reasons.append("exit=%s" % code)
    for needle in success.get("stdout_contains") or []:
        if needle not in out:
            reasons.append("缺少输出: %s" % needle)
    for needle in success.get("stdout_not_contains") or []:
        if needle in out:
            reasons.append("出现禁止输出: %s" % needle)
    first = ""
    for line in out.splitlines():
        if line.strip():
            first = line.strip()[:120]
            break
    return {
        "id": iface["id"], "name": iface["name"], "category": iface["category"],
        "cmd": " ".join(cmd), "code": code, "ms": int((time.time() - t0) * 1000),
        "ok": not reasons, "reasons": reasons, "first": first,
        "side_effect": iface.get("side_effect", "read_only"),
    }


def main():
    ap = argparse.ArgumentParser(description="按注册表统一冒烟接口")
    ap.add_argument("--only", default="", help="只跑某 category，如 qmt/exe/algo")
    ap.add_argument("--skip-heavy", action="store_true")
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args()
    reg = load_registry()
    ifaces = [x for x in reg["interfaces"] if x.get("enabled", True)]
    if args.only:
        ifaces = [x for x in ifaces if x["category"] == args.only]
    if args.skip_heavy:
        ifaces = [x for x in ifaces if not x.get("heavy")]
    if args.list:
        for x in ifaces:
            print("%-34s %-8s %s" % (x["id"], x["category"], " ".join(x["command"])))
        return 0
    rows = [run_one(x) for x in ifaces]
    report = {"generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
              "registry": os.path.relpath(REGISTRY, ROOT),
              "only": args.only, "skip_heavy": args.skip_heavy,
              "total": len(rows), "passed": sum(1 for r in rows if r["ok"]),
              "failed": [r["id"] for r in rows if not r["ok"]], "rows": rows}
    os.makedirs(os.path.dirname(REPORT), exist_ok=True)
    with open(REPORT, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    for r in rows:
        print("%-4s %-34s %6.1fs %s" % (
            "ok" if r["ok"] else "FAIL", r["id"], r["ms"] / 1000,
            r["first"] or "; ".join(r["reasons"])))
    print("\n通过 %d/%d | 失败: %s" % (
        report["passed"], report["total"], report["failed"] or "无"))
    print("报告 ->", REPORT)
    return 0 if not report["failed"] else 1


if __name__ == "__main__":
    sys.exit(main())
