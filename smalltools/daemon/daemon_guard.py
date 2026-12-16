# -*- coding: utf-8 -*-
"""守护看门狗：08:55 自检 5 个后台守护，缺的自动拉起（2026-12-08 用户要求）。

## 为什么需要
2026-12-08 发现 `bridge/scan/publish/holdings_flow/responder` **全部 stopped 超过 12 小时**
（最后心跳 12-07 13:34），当天 08:00 盘前情报 / 09:25 竞价 / 盘中每 10 分钟选股全没跑，
用户看到的就是「今天怎么没有策略信号」。守护进程不会自愈，必须有个定时自检。

## 用法
```
python smalltools/daemon/daemon_guard.py              # 自检一次（缺的 start，已有跳过）
python smalltools/daemon/daemon_guard.py --dry        # 只报告不启动
python smalltools/daemon/daemon_guard.py --install-task   # 注册 Windows 计划任务 08:55（每天）
python smalltools/daemon/daemon_guard.py --remove-task
```

## 计划任务
- 任务名 `StockAnalysis-daemon-guard-0855`，每天 08:55 触发（工作日全跑；休市日由
  `daemon_ctl.skip_on_rest` 自己跳过 → 不会在周末空转拉起）。
- 注册用 `schtasks`（当前用户级，不需要管理员）；失败则打印可复制的手工命令。
"""
from __future__ import print_function

import argparse
import datetime
import os
import subprocess
import sys

# 2026-12-16：Windows 下不给 CREATE_NO_WINDOW 会给子进程开控制台窗口 →
# GUI 里表现为「黑色 cmd 框一闪即逝」。守护内所有派生进程统一隐藏窗口。
_NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) \
    if os.name == "nt" else 0

_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

TASK_NAME = "StockAnalysis-daemon-guard-0855"
LOG = os.path.join(_HERE, "run", "daemon_guard.log")
TAGS = ["watchdog", "bridge", "scan", "publish", "holdings_flow", "responder"]


def _log(msg):
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    line = "%s %s" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
    print(line)
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def check_start(dry=False):
    """缺的启动、坏的接管。返回 {tag: 状态}。"""
    from daemon import daemon_ctl as C
    by_name = {d["name"]: d for d in C.DAEMONS}
    states = {row["name"]: row for row in (C.status_all() or [])}
    out = {}
    for tag in TAGS:
        d = by_name.get(tag)
        if not d:
            out[tag] = "未注册"
            continue
        state = (states.get(tag) or {}).get("state") or ""
        if state == "running":
            out[tag] = "running"
            continue
        if dry:
            out[tag] = "would-start(%s)" % (state or "stopped")
            continue
        r = C.start_one(d)
        out[tag] = "started" if r.get("ok") else ("fail:%s" % r.get("msg"))
    return out


def install_task():
    py = sys.executable
    script = os.path.join(_HERE, "daemon_guard.py")
    cmd = '"%s" "%s"' % (py, script)
    args = ["schtasks", "/Create", "/TN", TASK_NAME, "/TR", cmd,
            "/SC", "DAILY", "/ST", "08:55", "/F"]
    try:
        p = subprocess.run(args, creationflags=_NOWIN, capture_output=True, text=True, timeout=60)
    except Exception as e:  # noqa: BLE001
        _log("计划任务注册异常: %s" % e)
        return False
    if p.returncode == 0:
        _log("已注册计划任务 %s（每天 08:55）" % TASK_NAME)
        return True
    _log("计划任务注册失败 rc=%d: %s" % (p.returncode, (p.stderr or p.stdout)[:200]))
    _log("可手工执行：\n  %s" % subprocess.list2cmdline(args))
    return False


def remove_task():
    p = subprocess.run(["schtasks", "/Delete", "/TN", TASK_NAME, "/F"],
                       creationflags=_NOWIN, capture_output=True, text=True, timeout=60)
    _log("删除计划任务 rc=%d %s" % (p.returncode, (p.stdout or p.stderr)[:120]))
    return p.returncode == 0


def main():
    ap = argparse.ArgumentParser(description="守护看门狗（08:55 自检并补启动）")
    ap.add_argument("--dry", action="store_true", help="只报告不启动")
    ap.add_argument("--install-task", action="store_true")
    ap.add_argument("--remove-task", action="store_true")
    a = ap.parse_args()
    if a.install_task:
        return 0 if install_task() else 1
    if a.remove_task:
        return 0 if remove_task() else 1
    res = check_start(dry=a.dry)
    _log("自检：%s" % " · ".join("%s=%s" % kv for kv in res.items()))
    bad = [k for k, v in res.items() if str(v).startswith("fail")]
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
