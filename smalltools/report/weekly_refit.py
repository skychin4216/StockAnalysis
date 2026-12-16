# -*- coding: utf-8 -*-
"""每周参数保鲜：增量回溯 → 导出参数 → 上传 COS → 推送简报（2026-09-20）。

## 为什么单独成一个脚本（而不是塞进守护）

守护（`publish_candidates.py --daemon`）管的是**盘中节奏**（10~15 分钟一轮推送），
而回溯拟合是**离线批量**（哪怕增量也可能跑几分钟~几十分钟）。
混在一起的风险是：**回溯卡住 → 盘中推送被拖死**。故拆开，用计划任务在收盘后跑。

## 为什么每周跑也很快（关键）

`walk_forward.py` **天然增量**：`records/selected_YYYY-MM.json` 已存在就跳过该窗口。
所以第一次全量（216 窗口，数小时）之后，每周只补**新增的 1 个窗口** → **几分钟**。

## 四步流水线

    1. `walk_forward.py`（WF_START=2008-08-15，增量）→ records/selected_*.json
    2. `export_params.py --fit-cache`            → assets/backtest_params.json
    3. `cloud_upload_params.py`                   → COS params_key（供 APK 参数回流下载）
    4. `push_channel` 简报                        → 微信群（成功/失败如实报告）

## 用法

    python weekly_refit.py --dry            # 只打印将要执行什么（安全）
    python weekly_refit.py                  # 真跑一轮完整流水线
    python weekly_refit.py --months 3       # 只回溯最近 3 个窗口（快速验证）
    python weekly_refit.py --install-task   # 注册计划任务：每周日 16:00 拟合 + 登录时超 7 天补跑
    python weekly_refit.py --remove-task    # 注销计划任务
    python weekly_refit.py --status         # 看计划任务是否已注册
    python weekly_refit.py --catch-up       # 每日补跑检查：距上次拟合>7天则立即重跑

⚠️ 需要 `TRADE_LIVE` 之类无关；本脚本只做数据与参数，不涉及交易。
"""
import argparse
import os
import subprocess
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import time

# 2026-12-16：Windows 下不给 CREATE_NO_WINDOW 会给子进程开控制台窗口 →
# GUI 里表现为「黑色 cmd 框一闪即逝」。守护内所有派生进程统一隐藏窗口。
_NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) \
    if os.name == "nt" else 0

ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

TASK_NAME = "StockAnalysis_WeeklyRefit"
WF_START = "2008-08-15"      # 与 2026-09-19 那次全量回溯保持同一窗口起点
PY = sys.executable
CATCHUP_MAX_AGE_DAYS = 7     # 登录补跑阈值：距上次拟合超过该天数则立即补跑
LAST_REFIT_MARKER = os.path.join(ROOT, "data", "records", "last_refit.json")


def _run(tag, args, env_extra=None, timeout=7200):
    """跑一步，返回 (ok, 输出尾部)。"""
    env = {**os.environ, **(env_extra or {})}
    print("\n=== [%s] %s ===" % (tag, " ".join(args)))
    t0 = time.time()
    try:
        r = subprocess.run(args, creationflags=_NOWIN, cwd=HERE, env=env, capture_output=True,
                           timeout=timeout, text=True, encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        print("  ⏱ 超时（%ds）" % timeout)
        return False, "超时"
    out = ((r.stdout or "") + (r.stderr or "")).strip()
    print("  rc=%s 耗时 %.0fs" % (r.returncode, time.time() - t0))
    for line in out.splitlines()[-6:]:
        print("  |", line[:150])
    return r.returncode == 0, out


def _notify(title, text):
    try:
        from push import push_channel as PC # noqa: PLC0415
        cfg = PC.load_notify_cfg()
        ok = PC.push(title, text, cfg, kind="notice")
        print("推送:", "✅" if ok else "❌（已落盘排队）")
        return ok
    except Exception as e:  # noqa: BLE001
        print("推送异常:", type(e).__name__, e)
        return False


def _last_refit_ts():
    """上次成功拟合的时间戳（秒）；优先读标记文件，回退 backtest_params.json mtime。"""
    try:
        import json
        if os.path.exists(LAST_REFIT_MARKER):
            with open(LAST_REFIT_MARKER, encoding="utf-8") as f:
                return float(json.load(f).get("ts", 0))
    except Exception:
        pass
    bp = os.path.join(ROOT, "app", "src", "main", "assets", "backtest_params.json")
    if os.path.exists(bp):
        return os.path.getmtime(bp)
    return 0.0


def _mark_refit():
    try:
        import json, datetime
        os.makedirs(os.path.dirname(LAST_REFIT_MARKER), exist_ok=True)
        with open(LAST_REFIT_MARKER, "w", encoding="utf-8") as f:
            json.dump({"ts": time.time(),
                       "iso": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")}, f)
    except Exception as e:  # noqa: BLE001
        print("写 refit 标记失败:", e)


def _maybe_catch_up():
    """登录补跑：距上次拟合 > CATCHUP_MAX_AGE_DAYS 天则立即重跑一轮。"""
    last = _last_refit_ts()
    age = (time.time() - last) / 86400.0
    if last == 0:
        print("⏳ 未找到上次拟合记录，立即补跑一次")
        return refit()
    if age >= CATCHUP_MAX_AGE_DAYS:
        print("⏳ 距上次拟合已 %.1f 天（>%d天），立即补跑" % (age, CATCHUP_MAX_AGE_DAYS))
        return refit()
    print("✅ 距上次拟合 %.1f 天（<%d天），无需补跑" % (age, CATCHUP_MAX_AGE_DAYS))
    return True


def refit(months=0, dry=False, notify=True):
    steps = []
    wf = [PY, "-u", os.path.join(HERE, "bt/forward/walk_forward.py")]
    if months:
        wf += ["--months", str(months)]
    steps.append(("① 增量回溯（walk-forward）", wf, {"WF_START": WF_START}))
    steps.append(("② 导出参数 → backtest_params.json",
                  [PY, os.path.join(HERE, "util/export_params.py"), "--fit-cache"], None))
    steps.append(("③ 上传 COS（供 APK 回流下载）",
                  [PY, os.path.join(HERE, "cloud", "cloud_upload_params.py")], None))

    if dry:
        print("【dry-run】将依次执行：")
        for tag, args, env in steps:
            print("  %s\n     %s   env=%s" % (tag, " ".join(args), env or {}))
        return True

    t0 = time.time()
    results = []
    for tag, args, env in steps:
        ok, out = _run(tag, args, env)
        results.append((tag, ok, out))
        if not ok:
            print("⚠️ 步骤失败，后续步骤仍会继续（导出可能用旧记录）")

    # 参数导出成功则记录「上次拟合时间」（供登录补跑判断）
    if any(tag.startswith("②") and ok for tag, ok, _ in results):
        _mark_refit()

    el = time.time() - t0
    lines = ["📈 参数保鲜（每周回溯拟合）", "耗时 %.0f 分 %.0f 秒" % (el // 60, el % 60), ""]
    for tag, ok, out in results:
        lines.append("%s %s" % ("✅" if ok else "❌", tag))
        tail = [x for x in (out or "").splitlines() if x.strip()][-2:]
        for t in tail:
            lines.append("    " + t[:120])
    text = "\n".join(lines)
    print("\n" + text)
    if notify:
        _notify("📈 参数保鲜完成（回溯→导出→上传）", text)
    return all(ok for _, ok, _ in results)


def _task_cmd(action):
    weekly = [PY, os.path.join(HERE, "report/weekly_refit.py")]
    catchup = [PY, os.path.join(HERE, "report/weekly_refit.py"), "--catch-up"]
    if action == "install":
        # 每周日 16:00 跑正式拟合；每日 09:00 检查，若超 7 天未拟合则补跑
        return [
            ["schtasks", "/Create", "/TN", TASK_NAME, "/SC", "WEEKLY",
             "/D", "SUN", "/ST", "16:00", "/TR", '"%s"' % " ".join('"%s"' % c for c in weekly),
             "/F"],
            ["schtasks", "/Create", "/TN", TASK_NAME + "_CatchUp", "/SC", "DAILY", "/ST", "09:00",
             "/TR", '"%s"' % " ".join('"%s"' % c for c in catchup), "/F"],
        ]
    if action == "remove":
        return [["schtasks", "/Delete", "/TN", TASK_NAME, "/F"],
                ["schtasks", "/Delete", "/TN", TASK_NAME + "_CatchUp", "/F"]]
    return [["schtasks", "/Query", "/TN", TASK_NAME],
            ["schtasks", "/Query", "/TN", TASK_NAME + "_CatchUp"]]


def main():
    ap = argparse.ArgumentParser(description="每周参数保鲜（增量回溯→导出→上传→推送）")
    ap.add_argument("--dry", action="store_true", help="只打印将执行的步骤")
    ap.add_argument("--months", type=int, default=0, help="只回溯最近 N 个窗口（0=增量全量）")
    ap.add_argument("--no-notify", action="store_true", help="不推送微信")
    ap.add_argument("--install-task", action="store_true")
    ap.add_argument("--remove-task", action="store_true")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--catch-up", action="store_true",
                    help="每日补跑检查：距上次拟合>%d天则立即重跑" % CATCHUP_MAX_AGE_DAYS)
    a = ap.parse_args()

    if a.install_task or a.remove_task or a.status:
        action = "install" if a.install_task else ("remove" if a.remove_task else "status")
        cmds = _task_cmd(action)
        rc = 0
        for cmd in cmds:
            print("执行:", " ".join(cmd))
            r = subprocess.run(cmd, creationflags=_NOWIN, capture_output=True, text=True, encoding="utf-8", errors="replace")
            print(r.stdout or "", r.stderr or "")
            rc = rc or r.returncode
        if action == "install" and rc == 0:
            print("✅ 已注册：")
            print("   • %s     每周日 16:00 自动跑「回溯→导出→上传→推送」" % TASK_NAME)
            print("   • %s_CatchUp  每日 09:00 检查，超 %d 天未拟合则立即补跑" % (TASK_NAME, CATCHUP_MAX_AGE_DAYS))
            print("   查看: python weekly_refit.py --status ｜ 注销: --remove-task")
        return rc

    if a.catch_up:
        return 0 if _maybe_catch_up() else 1

    return 0 if refit(months=a.months, dry=a.dry, notify=not a.no_notify) else 1


if __name__ == "__main__":
    sys.exit(main())
