# -*- coding: utf-8 -*-
"""QMT 授权心跳常驻守护（2026-12-15，根治「心跳过期 529 分钟」）。

## 问题
`qmt_order_keepalive` 只在**有未消费订单**期间续 8 秒心跳、最长 300 秒；
无订单时没有任何进程刷新 `data/qmt_bridge/live_heartbeat.json` → 停几小时后
exe 推单预检报「心跳过期需重启 QMT 策略」，但 QMT 其实在跑（导出文件新鲜）。
用户以为「重启 QMT 策略」能修，其实 QMT 侧只写一次，PC 侧没续期。

## 本守护
每 15 秒调一次 `qmt_inner_config.live_token()`（单一事实源）：
  · 闸开 / 模拟账号 + 桥接启用 + 账号已填 → 签发新 token 并刷新心跳（TTL 30s）；
  · 闸关闭 → `live_token()` 自己写 `live=False` 撤销，符合 fail-closed，不放宽任何安全闸；
  · 不改 orders/consumed、不推单、不碰 QMT 进程。

挂进 `daemon_ctl.DAEMONS` 后，`daemon_ctl restart all` 即自动续期；
也可单独 `python smalltools/daemon/qmt_heartbeat_daemon.py --once` 立即刷一次（应急）。
"""
import argparse
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from qmt import qmt_inner_config as C          # noqa: E402

INTERVAL = 15                                  # < 30s TTL
LOG = os.path.join(HERE, "run", "qmt_heartbeat.log")


def _log(msg):
    line = "%s %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass
    print(line, flush=True)


def once():
    """立即刷一次心跳/令牌；返回 (ok, note)。"""
    try:
        tok = C.live_token()          # 内部已原子写 live_heartbeat.json / sim_mode.flag / qmt_hmac.key
        if tok:
            return True, "已签发新 token + 刷新心跳"
        cfg = C.load()
        if not cfg.get("enabled"):
            return False, "桥接未启用（qmt_inner_config.enabled=false）"
        if not cfg.get("account_id"):
            return False, "未配置账号 account_id"
        return True, "闸关闭：已写 live=False 撤单心跳（fail-closed，正常）"
    except Exception as e:                                     # noqa: BLE001
        return False, "%s: %s" % (type(e).__name__, e)


def main(argv=None):
    ap = argparse.ArgumentParser(description="QMT 授权心跳常驻守护")
    ap.add_argument("--once", action="store_true", help="只刷一次就退出（应急）")
    ap.add_argument("--interval", type=int, default=INTERVAL)
    a = ap.parse_args(argv)
    if a.once:
        ok, note = once()
        _log("[once] %s %s" % ("OK" if ok else "FAIL", note))
        return 0 if ok else 1
    _log("QMT 心跳守护启动（每 %ds 续期，TTL 30s）" % a.interval)
    last_state = None
    while True:
        try:
            ok, note = once()
            state = "OK" if ok else "FAIL"
            # 2026-12-16：独立心跳文件 → 「QMT 心脏停止」可观测（不必等 exe 误报）
            try:
                from daemon import daemon_health as _DH
                _DH.write_heartbeat("qmt_heartbeat", state=state, note=str(note)[:120])
            except Exception:  # noqa: BLE001
                pass
            if state != last_state:                             # 状态变化才记日志，避免刷屏
                _log("[hb] %s %s" % (state, note))
                last_state = state
        except Exception as e:                                  # noqa: BLE001
            try:
                from daemon import daemon_health as _DH
                _DH.write_heartbeat("qmt_heartbeat", state="ERR", note=str(e)[:120])
            except Exception:  # noqa: BLE001
                pass
            if last_state != "ERR":
                _log("[hb] ERR %s" % e)
                last_state = "ERR"
        time.sleep(a.interval)


if __name__ == "__main__":
    sys.exit(main())
