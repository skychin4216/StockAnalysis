# -*- coding: utf-8 -*-
"""守护日志 -> APK 远程 tab 中继（第六个守护）。

把 PC 端各守护的 stdout（smalltools/_daemon_*.log）增量经 COS 中继
下发到 APK 的「远程 -> 日志」Tab，使设备端能直接看到 PC 守护在干嘛。

- 每 INTERVAL 秒轮询一次各守护日志文件的新增行；
- 仅当有新增且距上次推送超过 MIN_GAP 秒时才发一条中继推送（kind=daemon_log）；
- 每条最多带 MAX_LINES 行，避免刷爆 COS push 箱（keep=50）；
- 断点位置（已发送行数）落盘 data/_records/_daemon_log_relay.json。

运行：python _daemon_log_relay.py   （由 _daemon_ctl.py 作为 log_relay 守护托管）
"""
from __future__ import annotations
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RECORDS = os.path.join(HERE, "_records")
STATE_FILE = os.path.join(RECORDS, "_daemon_log_relay.json")

INTERVAL = 60        # 轮询间隔（秒）
MIN_GAP = 120         # 同一守护两次推送最小间隔（秒），防刷屏
MAX_LINES = 60       # 单条推送最多行数
READ_CAP = 2 * 1024 * 1024   # 单文件最多读末 2MB

# 要转发的守护（不含自身，避免自己 tail 自己）
DAEMON_LOGS = [
    ("publish", "_daemon_publish.log"),
    ("scan", "_daemon_scan.log"),
    ("holdings_flow", "_daemon_holdings_flow.log"),
    ("bridge", "_daemon_bridge.log"),
    ("responder", "_daemon_responder.log"),
]



def relay_time_ok(now=None):
    """Only forward daemon logs inside 08:30-15:30 on weekdays."""
    import datetime as _dt
    now = now or _dt.datetime.now()
    if now.weekday() >= 5:
        return False
    hm = now.hour * 60 + now.minute
    return 8 * 60 + 30 <= hm <= 15 * 60 + 30


def load_state():
    try:
        if os.path.isfile(STATE_FILE):
            with open(STATE_FILE, encoding="utf-8") as f:
                return json.load(f) or {}
    except Exception:
        pass
    return {}


def save_state(s):
    try:
        os.makedirs(RECORDS, exist_ok=True)
        tmp = STATE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(s, f, ensure_ascii=False)
        os.replace(tmp, STATE_FILE)
    except Exception as e:
        print("守护日志状态落盘失败: " + str(e))


def read_tail_lines(path):
    """读文件末 READ_CAP 字节，返回全部行（按行数做断点，规避 UTF-8 多字节偏移问题）。"""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            if size > READ_CAP:
                f.seek(size - READ_CAP)
                f.readline()  # 丢掉半个行
            raw = f.read().decode("utf-8", errors="replace")
        return [x for x in raw.splitlines()]
    except Exception as e:
        print("读守护日志失败 " + str(path) + ": " + str(e))
        return []


def main():
    print("守护日志中继启动（每 " + str(INTERVAL) + " 秒轮询，经 COS 下发到 APK 远程日志 Tab）")
    for d in (HERE, os.path.join(ROOT, "AutoQuant", "autoquant")):
        if os.path.isdir(d) and d not in sys.path:
            sys.path.insert(0, d)
    state = load_state()
    last_push = {}
    while True:
        try:
            import push_channel as pc
            cfg = pc.load_notify_cfg() or {}
            now = time.time()
            changed = False
            for name, fname in DAEMON_LOGS:
                path = os.path.join(HERE, fname)
                if not os.path.exists(path):
                    continue
                lines = read_tail_lines(path)
                sent = int(state.get(name, 0))
                if sent > len(lines):      # 文件被截断/轮转
                    sent = 0
                if sent >= len(lines):
                    continue
                new = lines[sent:]
                if not new:
                    continue
                gap = now - float(last_push.get(name, 0) or 0)
                if gap < MIN_GAP and name in last_push:
                    # 间隔太短：先记住断点，下轮再发（避免刷屏）
                    state[name] = len(lines)
                    changed = True
                    continue
                if not relay_time_ok():
                    state[name] = len(lines)
                    changed = True
                    continue
                show = new[-MAX_LINES:]
                content = "\n".join(show)
                title = "守护日志 · " + name
                try:
                    import relay_push as rp
                    rp.push(title, content, kind="daemon_log",
                            payload={"daemon": name, "lines": [content]}, keep=50)
                except Exception as e:
                    print("守护日志推送失败 " + str(name) + ": " + str(e))
                state[name] = len(lines)
                last_push[name] = now
                changed = True
            if changed:
                save_state(state)
        except Exception as e:
            print("守护日志中继异常: " + type(e).__name__ + " " + str(e))
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
