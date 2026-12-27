# -*- coding: utf-8 -*-
"""守护统一健康模块（2026-12-16）—— 解决「死循环 / 后台停止 / 心脏停止」三问题的公共地基。

## 为什么要有这个模块

用户口径（Q3）：「如何从根源解决 守护自身在死循环 和 后台停止 和 心脏停止 的 大问题」。

这三个症状在历史事故里其实是**同一个根因的三种表现**：**没有一个可信的「真相源」**。

| 事故 | 表现 | 真实根因 |
|---|---|---|
| 2026-12-15 watchdog 每 60s 重复拉起 scan/responder/qmt_heartbeat（各 27~33 次） | 后台停止 + 进程泛滥 | watchdog 用 `tasklist`/`psutil` 探测**在 IDE 沙箱内失效** → 把「探不到」当成「全灭了」→ 每轮都派生注定秒退的重复实例。**探针失效 ≠ 进程死亡**。 |
| 2026-12-15 publish 尾盘槽位 22:02~22:35 刷 16 万行日志 / 12MB | 死循环 | 槽位失败 → 标记不置位 → 下一轮立刻重入 → **失败无退避**。 |
| 2026-12-08 bridge/scan/publish/holdings_flow/responder 全 stopped 12 小时 | 后台停止 | 进程真死了，但**没有任何东西在该拉起**（watchdog 当时不在开机自启里）。 |
| 2026-12-15 exe 误报「QMT 策略需重启」（心跳过期 529 分钟） | 心脏停止 | 心跳真相源是**日志 mtime**，日志不写就等于「心跳停」；实际 QMT 一直在跑。 |

## 本模块提供的四件事

1. **存活真相源（单一）**：`probe_alive()` 以 **psutil cmdline 匹配为主、pid 文件为辅**，
   两者都拿不到时返回 `UNKNOWN`（**不是 False**）。调用方必须区分三态：
   `ALIVE` / `DEAD` / `UNKNOWN`。把 UNKNOWN 当 DEAD 就是上面那次重复拉起的直接原因。

2. **探针自检（probe self-test）**：`probe_self_test()` 先验证「探针自己能不能看到自己」，
   看得到才允许用它判断别人。探针失效时 watchdog **跳过本轮并告警**，绝不派生实例。

3. **独立心跳文件**：`write_heartbeat()` 让每个守护写自己的心跳 JSON（原子写），
   心跳不再依赖日志 mtime → 「进程活着但没干活」与「日志刚好没写」可以区分开。

4. **退出码分类**：`classify_exit()` 把子进程退出码翻译成人话：
   `5` = 沙箱/权限拦截（不是代码 bug）、`0` = 正常、非 0 其它 = 真崩溃。
   → 让「后台停止」可归因，而不是只看到「停了」。

## 用法

```python
from daemon import daemon_health as DH

st = DH.probe_alive(tag="publish", key="publish_candidates.py")
if st.state == DH.DEAD:
    ...  # 真的死了 → 拉起
elif st.state == DH.UNKNOWN:
    ...  # 探不到 → 不动，写告警

DH.write_heartbeat("publish", slot="am", round_no=3)
DH.classify_exit(5)   # → {'kind': 'sandbox_blocked', ...}
```
"""
from __future__ import print_function

import datetime
import json
import os
import subprocess
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
RUN = os.path.join(_HERE, "run")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

# 三态
ALIVE = "alive"
DEAD = "dead"
UNKNOWN = "unknown"

HEARTBEAT_DIR = os.path.join(RUN, "heartbeat")
STOP_DIR = os.path.join(RUN, "stop")


def stop_flag_path(tag):
    return os.path.join(STOP_DIR, "stop_%s.flag" % tag)


def request_stop(tag, child_pid=0):
    """写协作停止标记（由 daemon_shim 轮询消费，无需 taskkill）。"""
    import json as _json
    os.makedirs(STOP_DIR, exist_ok=True)
    p = stop_flag_path(tag)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        _json.dump({"tag": tag, "pid": int(child_pid or 0), "ts": time.time()}, f)
    os.replace(tmp, p)
    return p


def stop_requested(tag, child_pid=0):
    """守护 shim  polls：标记存在且 pid 匹配（或标记未指定 pid）即请求停止。"""
    import json as _json
    try:
        with open(stop_flag_path(tag), encoding="utf-8") as f:
            d = _json.load(f) or {}
    except (OSError, ValueError):
        return False
    want = int(d.get("pid") or 0)
    return (not want) or (not child_pid) or (want == int(child_pid))


def clear_stop(tag):
    try:
        os.remove(stop_flag_path(tag))
    except OSError:
        pass

# 退出码分类表
_EXIT_KINDS = {
    0: ("ok", "正常退出"),
    5: ("sandbox_blocked", "沙箱/权限拦截（子进程无法创建）——不是代码 bug"),
    1: ("crash", "通用异常退出"),
    2: ("usage", "命令行参数错误"),
    3: ("internal", "内部错误"),
    126: ("not_exec", "文件不可执行"),
    127: ("not_found", "命令/脚本不存在"),
    137: ("killed", "被强杀（SIGKILL / OOM）"),
    -9: ("killed", "被强杀（SIGKILL）"),
    -15: ("terminated", "被正常终止（SIGTERM）"),
}

# 每个守护的 cmdline 匹配关键字（与 daemon_ctl.DAEMONS 的 script/module 对应）
#   —— cmdline 匹配是**主**真相源：手动启动的实例也能被看到，且不依赖 pid 文件。
DAEMON_KEYS = {
    "bridge": ["bridge_daemon.py", "daemon.bridge_daemon"],
    "scan": ["market_scan.py", "market.market_scan"],
    "publish": ["publish_candidates.py"],
    "holdings_flow": ["holdings_flow_daemon.py", "daemon.holdings_flow_daemon"],
    "qmt_heartbeat": ["qmt_heartbeat_daemon.py", "daemon.qmt_heartbeat_daemon"],
    "qmt_order_monitor": ["qmt_order_monitor.py", "qmt.qmt_order_monitor"],
    "responder": ["msg_responder.py", "daemon.msg_responder"],
    "watchdog": ["watchdog.py", "daemon.watchdog"],
}


# ── 工具 ────────────────────────────────────────────────────────────

def _now():
    return time.time()


def _read_pid(tag):
    try:
        with open(os.path.join(RUN, "_daemon_%s.pid" % tag), encoding="utf-8") as f:
            return int((f.read() or "").strip() or 0)
    except Exception:                                        # noqa: BLE001
        return 0


def _pid_alive(pid):
    """pid 是否活着（不依赖 psutil）。探不到时返回 None（UNKNOWN），不是 False。"""
    if not pid or pid <= 0:
        return False
    # 2026-12-16：先走 psutil（纯 API，不 spawn 进程 → GUI 内不弹黑色 cmd 框）。
    try:
        import psutil
        return bool(psutil.pid_exists(pid))
    except Exception:                                        # noqa: BLE001
        pass
    if os.name == "nt":
        try:
            out = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid],
                                 capture_output=True, text=True, timeout=8,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW",
                                                      0x08000000))
        except Exception:                                    # noqa: BLE001
            return None                                       # 探针本身失效 → UNKNOWN
        if out.returncode != 0:
            return None
        txt = out.stdout or ""
        if not txt.strip():
            return None
        # tasklist 过滤无匹配时会输出「信息: 没有运行的任务匹配...」（中/英两种）
        if "没有运行的任务" in txt or "No tasks" in txt:
            return False
        # 表格格式：Image Name | PID | Session Name | ... → PID 是**第二列**
        # （Windows 中文/英文表头一致，只是列宽不同）
        for line in txt.splitlines():
            if "=" in line and set(line.strip()) <= set("= "):
                continue                                    # 分隔线
            parts = line.split()
            if len(parts) >= 2 and parts[1] == str(pid):
                return True
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except Exception:                                        # noqa: BLE001
        return None


# ── 探针自检 ────────────────────────────────────────────────────────

_PSUTIL_OK = None
_PSUTIL_ERR = ""


def psutil_available():
    """psutil 是否可用（结果缓存，失败原因记录在 _PSUTIL_ERR）。"""
    global _PSUTIL_OK, _PSUTIL_ERR
    if _PSUTIL_OK is None:
        try:
            import psutil  # noqa: F401
            _PSUTIL_OK = True
        except Exception as e:                               # noqa: BLE001
            _PSUTIL_OK = False
            _PSUTIL_ERR = "%s: %s" % (type(e).__name__, e)
    return _PSUTIL_OK


def probe_self_test():
    """探针自检：能不能看到「自己」这个进程？

    看得到 → 探针可信，允许用它判断别人。
    看到 → 探针在当前环境失效（典型：IDE 沙箱内），**禁止**据此拉起/杀进程。

    返回 {"ok": bool, "psutil": bool, "tasklist": bool, "detail": str}
    """
    detail = []
    ok = False
    me = os.getpid()

    ps_ok = psutil_available()
    detail.append("psutil=%s%s" % ("ok" if ps_ok else "fail",
                                    ("" if ps_ok else "(%s)" % _PSUTIL_ERR)))
    if ps_ok:
        try:
            import psutil
            found = False
            cnt = 0
            for p in psutil.process_iter(["pid"]):
                cnt += 1
                if p.info.get("pid") == me:
                    found = True
                    break
            detail.append("psutil_enum=%d" % cnt)
            if found:
                ok = True
            else:
                detail.append("psutil 看不到自身 → 枚举被限制")
        except Exception as e:                               # noqa: BLE001
            detail.append("psutil_except=%s: %s" % (type(e).__name__, e))

    tl = _pid_alive(me)
    detail.append("tasklist_self=%s" % tl)
    if tl is True:
        ok = True

    return {"ok": ok, "psutil": ps_ok, "tasklist": tl is True, "detail": "; ".join(detail)}


# ── 存活真相源 ──────────────────────────────────────────────────────

def _match_cmdline(key):
    """按 cmdline 关键字找运行中的进程 pid（psutil 主路径）。

    返回 (pid, n_matched)；探针失效返回 (None, 0)。
    """
    if not psutil_available():
        return None, 0
    try:
        import psutil
        hits = []
        for p in psutil.process_iter(["pid", "cmdline"]):
            try:
                cl = " ".join(p.info.get("cmdline") or [])
            except Exception:                                # noqa: BLE001
                continue
            if key and key in cl:
                hits.append(p.info.get("pid"))
        if not hits:
            return None, 0
        return int(hits[0]), len(hits)
    except Exception:                                        # noqa: BLE001
        return None, 0


def pid_matches(tag, pid, keys=None):
    """pid 文件里的 pid **是不是这个守护**？

    返回 True / False / None（None = 探针不可用，无法判断）。

    ⚠ 2026-12-16 实测踩坑：Windows PID 会回收 —— 守护 A 退出后，它的 pid 可能被
    系统分给毫不相干的进程（实测 holdings_flow 的 pid 15220 被分给了
    bridge 的 data_api 子进程 `python -u -m ui.data_service`）。
    若只按「pid 还活着」判断，会得出「守护在跑」的错误结论 → 永远不重启它；
    更危险的是 `taskkill /PID <被回收的pid> /T /F` 会**连坐杀掉无关进程树**。
    → 所以 pid 文件只能当线索，必须用 cmdline 关键字复核。
    """
    if not pid or pid <= 0:
        return False
    ks = list(keys or DAEMON_KEYS.get(tag) or [])
    if not ks:
        return None
    if not psutil_available():
        return None
    try:
        import psutil
        cl = " ".join(psutil.Process(pid).cmdline() or [])
    except Exception:                                          # noqa: BLE001
        return None
    for k in ks:
        if k in cl:
            return True
    return False


def probe_alive(tag, key=None, extra_keys=None):
    """守护存活三态判定（真相源）。

    tag    : 守护名（对应 run/_daemon_<tag>.pid）
    key    : cmdline 匹配关键字（脚本名或模块名）；None 时只信 pid 文件
    extra_keys : 额外可接受的 cmdline 关键字（同一守护有多个入口时用）

    返回 {"state": ALIVE|DEAD|UNKNOWN, "pid": int|None, "source": str, "detail": str}
    """
    detail = []
    pid = _read_pid(tag)
    keys = [k for k in ([key] if key else []) + list(extra_keys or []) if k]
    if not keys:
        keys = list(DAEMON_KEYS.get(tag) or [])

    # ① cmdline 匹配（主）：不依赖 pid 文件，手动启动的实例也能被看到
    cmd_pid = None
    n_match = 0
    for k in keys:
        p, n = _match_cmdline(k)
        if p:
            cmd_pid = p
            n_match = n
            detail.append("cmdline[%s]→pid %d(%d个同名)" % (k, p, n))
            break
        detail.append("cmdline[%s]→无" % k)

    if cmd_pid:
        return {"state": ALIVE, "pid": cmd_pid, "source": "cmdline",
                "detail": "; ".join(detail), "matches": n_match}

    # ② pid 文件（辅）—— **必须用 cmdline 复核**（PID 会被系统回收给别的进程）
    if pid:
        alive = _pid_alive(pid)
        if alive is True:
            m = pid_matches(tag, pid, keys)
            if m is True:
                return {"state": ALIVE, "pid": pid, "source": "pidfile",
                        "detail": "; ".join(detail), "matches": 1}
            if m is False:
                # pid 被系统回收给了别的进程 → 这个守护其实没在跑
                detail.append("pidfile pid %d 已被系统回收给别的进程 → 判死" % pid)
                st = probe_self_test()
                if not st["ok"]:
                    return {"state": UNKNOWN, "pid": None, "source": "probe_failed",
                            "detail": "; ".join(detail) + " | 探针自检失败: " + st["detail"],
                            "probe": st}
                return {"state": DEAD, "pid": None, "source": "pid_recycled",
                        "detail": "; ".join(detail), "probe": st}
            # m is None → 探针不可用，无法复核 → 保守当活着（不误杀）
            return {"state": ALIVE, "pid": pid, "source": "pidfile_unverified",
                    "detail": "; ".join(detail) + " | 无法复核 cmdline（探针不可用）",
                    "matches": 1}
        if alive is False:
            detail.append("pidfile pid %d 已死" % pid)
        else:
            detail.append("pidfile pid %d 探不到" % pid)
    else:
        detail.append("无 pid 文件")

    # ③ 两手都没结论 → UNKNOWN（**不是 DEAD**）
    #    探针整体失效（沙箱内 tasklist/psutil 被限制）时必须走这里，
    #    否则会重演 2026-12-15「误判全灭 → 每 60s 重复拉起」事故。
    st = probe_self_test()
    if not st["ok"]:
        return {"state": UNKNOWN, "pid": None, "source": "probe_failed",
                "detail": "; ".join(detail) + " | 探针自检失败: " + st["detail"],
                "probe": st}
    return {"state": DEAD, "pid": None, "source": "confirmed",
            "detail": "; ".join(detail), "probe": st}


# ── 心跳 ────────────────────────────────────────────────────────────

def heartbeat_path(tag):
    return os.path.join(HEARTBEAT_DIR, "%s.json" % tag)


def write_heartbeat(tag, **fields):
    """原子写心跳文件（守护自己调用，不依赖日志）。"""
    try:
        os.makedirs(HEARTBEAT_DIR, exist_ok=True)
        doc = {"ts": _now(),
               "time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
               "pid": os.getpid()}
        doc.update(fields)
        path = heartbeat_path(tag)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False)
        os.replace(tmp, path)
        return True
    except Exception:                                        # noqa: BLE001
        return False


def read_heartbeat(tag):
    try:
        with open(heartbeat_path(tag), encoding="utf-8") as f:
            return json.load(f)
    except Exception:                                        # noqa: BLE001
        return None


def heartbeat_age_min(tag):
    hb = read_heartbeat(tag)
    if not hb or not hb.get("ts"):
        return None
    return round((_now() - float(hb["ts"])) / 60.0, 2)


# ── 退出码分类 ──────────────────────────────────────────────────────

def classify_exit(rc):
    """把退出码翻译成人话（让「后台停止」可归因）。

    返回 {"rc": rc, "kind": str, "label": str, "retryable": bool, "hint": str}
    """
    try:
        rc = int(rc)
    except (TypeError, ValueError):
        return {"rc": rc, "kind": "unknown", "label": "未知退出码 %s" % rc,
                "retryable": False,
                "hint": "非整数退出码，通常是进程被杀或异常终止"}
    kind, label = _EXIT_KINDS.get(rc, ("crash", "异常退出 (exit=%d)" % rc))
    retryable = kind in ("sandbox_blocked", "crash", "internal")
    hint = {
        "ok": "正常",
        "sandbox_blocked": ("IDE 沙箱/安全软件拦截了子进程创建 —— 不是代码问题。"
                            "请在**系统终端**（非 IDE）里启动守护，或关闭 IDE 沙箱后重试。"),
        "crash": "代码异常崩溃 —— 看该守护日志尾部定位栈",
        "usage": "启动参数错了 —— 检查 daemon_ctl.DAEMONS 里的 args",
        "not_found": "脚本路径不存在 —— 检查仓库路径/迁移",
        "killed": "被强杀（可能 OOM 或被其它 stop 误杀）",
        "terminated": "被 SIGTERM 正常终止（多半是 stop/restart 主动停的）",
    }.get(kind, "查日志尾部")
    return {"rc": rc, "kind": kind, "label": label, "retryable": retryable, "hint": hint}


# ── 失败退避（治死循环）────────────────────────────────────────────

_BACKOFF_FILE = os.path.join(RUN, "_slot_backoff.json")


def _load_backoff():
    """读退避表；跨日自动重置（失败计数不该隔天累积）。"""
    try:
        with open(_BACKOFF_FILE, encoding="utf-8") as f:
            doc = json.load(f) or {}
    except Exception:                                        # noqa: BLE001
        return {}
    today = datetime.date.today().isoformat()
    if doc.get("date") != today:
        return {}
    return doc.get("items") or {}


def _save_backoff(items):
    try:
        os.makedirs(RUN, exist_ok=True)
        doc = {"date": datetime.date.today().isoformat(), "items": items or {}}
        tmp = _BACKOFF_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False)
        os.replace(tmp, _BACKOFF_FILE)
    except Exception:                                        # noqa: BLE001
        pass


def backoff_hit(key, base=60.0, cap=900.0, factor=2.0):
    """槽位失败退避：连续失败越多，等待越久（上限 15 分钟）。

    返回 (should_skip: bool, wait_sec: float, tries: int)。
    `should_skip=True` → 本轮不要重试，sleep(wait_sec) 即可。

    用法：
        skip, wait, tries = DH.backoff_hit("publish.tail")
        if skip:
            log("... 退避 %ds（第 %d 次失败）" % (wait, tries))
            sleep(wait)
        else:
            ok = do_work()
            DH.backoff_clear("publish.tail") if ok else DH.backoff_fail("publish.tail")
    """
    doc = _load_backoff()
    rec = doc.get(key) or {}
    tries = int(rec.get("tries") or 0)
    if tries <= 0:
        return False, 0.0, 0
    last = float(rec.get("last") or 0)
    wait = min(cap, base * (factor ** (tries - 1)))
    elapsed = _now() - last
    if elapsed < wait:
        return True, round(wait - elapsed, 1), tries
    return False, 0.0, tries


def backoff_fail(key, base=60.0, cap=900.0, factor=2.0):
    """记一次失败（返回累计次数）。"""
    items = _load_backoff()
    rec = items.get(key) or {}
    tries = int(rec.get("tries") or 0) + 1
    wait = min(cap, base * (factor ** (tries - 1)))
    items[key] = {"tries": tries, "last": _now(), "wait": wait,
                  "last_time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
    _save_backoff(items)
    return tries


def backoff_clear(key):
    """成功后清零。"""
    items = _load_backoff()
    if key in items:
        items.pop(key, None)
        _save_backoff(items)


def backoff_all():
    return _load_backoff()


# ── 运维留痕 ────────────────────────────────────────────────────────

def ops_note(kind, msg):
    """守护侧错误留痕（与 publish_candidates.ops_note 同格式，落同一文件）。"""
    path = os.path.join(RUN, "_daemon_ops.jsonl")
    try:
        os.makedirs(RUN, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps({
                "ts": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "kind": kind, "msg": str(msg)[:500]}, ensure_ascii=False) + "\n")
        return True
    except Exception:                                        # noqa: BLE001
        return False


if __name__ == "__main__":
    print("══ 守护健康自检 ══")
    st = probe_self_test()
    print("探针自检：ok=%s  %s" % (st["ok"], st["detail"]))
    for t in ("bridge", "scan", "publish", "holdings_flow", "qmt_heartbeat", "responder"):
        r = probe_alive(t)
        print("  %-14s %-8s pid=%-8s src=%-12s 心跳=%s 分"
              % (t, r["state"], r.get("pid"), r.get("source"),
                 (heartbeat_age_min(t) if heartbeat_age_min(t) is not None else "—")))
    print("\n退避表：", json.dumps(backoff_all(), ensure_ascii=False))
    print("退出码分类示例：", json.dumps(classify_exit(5), ensure_ascii=False))
