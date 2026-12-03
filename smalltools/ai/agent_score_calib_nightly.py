# -*- coding: utf-8 -*-
"""全量题材感知打分校准 · 夜间定时任务（2026-10-05）。

把 agent_score_calib.py 排成夜间任务，跑满全部历史题材（10 个）的
LLM 主题感知打分 + 前向收益 spread 校验，结果落 data/_calib_nightly_YYYYMMDD.log。

为什么单独成脚本：
  - LLM 调用于离线批量（~500 次调用，首跑较慢、后续命中 3 天缓存几乎免费），
    与盘中守护/周一参数保鲜解耦，避免互相拖死。
  - 夜间跑：避开盘中推送高峰；首跑在后台完成，之后每天只需重算前向 spread。

用法：
    python agent_score_calib_nightly.py                 # 真跑一轮（全量 LLM 校准）
    python agent_score_calib_nightly.py --dry            # 只打印将执行什么
    python agent_score_calib_nightly.py --install-task   # 注册 Windows 计划任务（每日 02:30）
    python agent_score_calib_nightly.py --remove-task    # 注销
    python agent_score_calib_nightly.py --status         # 看是否已注册

⚠️ 与 _weekly_refit 互补：周一 16:00 保鲜「选股参数」，本任务每日 02:30 校验「主题感知打分 alpha」。
"""
import argparse
import os
import subprocess
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PY = sys.executable
TASK_NAME = "StockAnalysis_ScoreCalibNightly"


def _run(tag, args, timeout=9000):
    print("\n=== [%s] %s ===" % (tag, " ".join(args)))
    t0 = datetime.now()
    try:
        r = subprocess.run(args, cwd=HERE, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        print("  ⏱ 超时（%ds）" % timeout)
        return False
    out = ((r.stdout or "") + (r.stderr or "")).strip()
    sec = (datetime.now() - t0).total_seconds()
    print("  rc=%s 耗时 %.0fs" % (r.returncode, sec))
    for line in out.splitlines()[-8:]:
        print("  |", line[:160])
    return r.returncode == 0


def run(dry=False, notify=True):
    stamp = datetime.now().strftime("%Y%m%d")
    log = os.path.join(ROOT, "data", "_calib_nightly_%s.log" % stamp)
    cmd = [PY, "-u", os.path.join(HERE, "ai/agent_score_calib.py"),
           "--use-llm", "true", "--gate", "--fwd", "20,60"]
    if dry:
        print("【dry-run】将执行：%s\n  日志: %s" % (" ".join(cmd), log))
        return True
    # 重算并 tee 到带日期的日志（保留每日记录，便于前向验证回溯）
    full = " ".join('"%s"' % c for c in cmd)
    # Windows 下用PowerShell Tee-Object 同时落盘+打印
    ps = 'python -u %s | Tee-Object -File "%s"' % (full, log)
    ok = _run("全量主题感知校准(LLM)",
              ["powershell", "-NoProfile", "-Command", ps])
    if notify:
        try:
            from push import push_channel as PC 
            cfg = PC.load_notify_cfg()
            head = "✅ 夜间校准完成" if ok else "❌ 夜间校准失败"
            PC.push(head, "日志: data/_calib_nightly_%s.log" % stamp, cfg, kind="notice")
        except Exception as e:
            print("推送异常(已忽略):", type(e).__name__, e)
    return ok


def _task_cmd(action):
    if action == "install":
        # 每日 02:30（盘中前，避开周一 16:00 参数保鲜与盘中推送）
        cmd = [PY, os.path.join(HERE, "ai/agent_score_calib_nightly.py")]
        return ["schtasks", "/Create", "/TN", TASK_NAME, "/SC", "DAILY",
                "/ST", "02:30", "/TR", '"%s"' % " ".join('"%s"' % c for c in cmd),
                "/F"]
    if action == "remove":
        return ["schtasks", "/Delete", "/TN", TASK_NAME, "/F"]
    return ["schtasks", "/Query", "/TN", TASK_NAME]


def main():
    ap = argparse.ArgumentParser(description="全量题材感知打分校准（夜间定时）")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--no-notify", action="store_true")
    ap.add_argument("--install-task", action="store_true")
    ap.add_argument("--remove-task", action="store_true")
    ap.add_argument("--status", action="store_true")
    a = ap.parse_args()
    if a.install_task or a.remove_task or a.status:
        action = "install" if a.install_task else ("remove" if a.remove_task else "status")
        cmd = _task_cmd(action)
        print("执行:", " ".join(cmd))
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        print(r.stdout or "", r.stderr or "")
        if r.returncode == 0 and action == "install":
            print("✅ 已注册：每日 02:30 自动跑全量主题感知校准（首跑 LLM ~数百次调用，"
                  "之后命中缓存几乎免费）")
            print("   查看: python agent_score_calib_nightly.py --status ｜ 注销: --remove-task")
        return r.returncode
    return 0 if run(dry=a.dry, notify=not a.no_notify) else 1


if __name__ == "__main__":
    sys.exit(main())
