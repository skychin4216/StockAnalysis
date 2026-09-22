# -*- coding: utf-8 -*-
"""APK ↔ PC 联网中继守护（PC 侧执行体）—— 轮询 COS inbox → 本机执行 → 回写 outbox。

无局域网方案的 PC 端实现，配合 `cos_relay.py`（运输层）使用：

    1. 每 5s LIST `pc/inbox/*/`，取回**验签通过**的命令信封
    2. 按方法表把 `method` 映射为**本机回环 HTTP** 调用（127.0.0.1:8888）
    3. 结果封装为 resp 信封写入 `pc/outbox/{deviceId}/`
    4. msgId 幂等表落盘，重复投递不重复执行

为什么走本机回环 HTTP 而不是重构 handler：
    `data_service.py` 的鉴权/路由/业务逻辑已经稳定，回环调用**等价且零重构风险**；
    `docs/bridge-relay-design.md` §6.2 亦要求 HTTP 监听降为仅本机。

用法:
    python relay_worker.py --once        # 跑一轮（排障/自检）
    python relay_worker.py               # 常驻守护（5s 轮询）
    python relay_worker.py --interval 3
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Dict, List, Optional, Tuple

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import cos_relay as R  # noqa: E402

_LAN_HOST = os.environ.get("SA_LOCAL_API", "127.0.0.1:8888")
_STATE_FILE = os.path.join(os.path.dirname(_HERE), "data", "bridge_state.json")
_IDEMPOTENT_KEEP = 500
_DEFAULT_INTERVAL = 5.0

# method → (HTTP 动词, 本机路径, 允许从信封 params 透传的键；None=全透传)
METHODS: Dict[str, Tuple[str, str, Optional[Tuple[str, ...]]]] = {
    "status.get":       ("GET",  "remote/status", None),
    "task.types":       ("GET",  "task/types", None),
    "task.submit":      ("POST", "task/submit", ("task_type", "params", "requester")),
    "task.get":         ("POST", "task/get", ("id",)),
    "task.list":        ("POST", "task/list", ("state", "limit")),
    "task.cancel":      ("POST", "task/cancel", ("id",)),
    "task.logs":        ("POST", "task/logs", ("id", "cursor")),
    # ★ 2026-09-22 多设备：device_id 必须在此白名单内，否则会被静默丢弃
    #   （多 APK 共用一台 PC 时靠它隔离各自的问答，防止串台）
    "msg.send":         ("POST", "remote/msg", ("content", "sender", "device_id")),
    "msg.replies":      ("GET",  "remote/msg", ("after", "device_id")),
    "candidates.fetch": ("GET",  "candidates", None),
    "rotation.fetch":   ("GET",  "rotation", None),
    "etf.live":         ("GET",  "etf_live", None),
}


# ───────────────────────── 状态（幂等 + 游标） ─────────────────────────
def load_state() -> Dict:
    try:
        with open(_STATE_FILE, encoding="utf-8") as fh:
            st = json.load(fh)
    except Exception:
        st = {}
    st.setdefault("cursors", {})      # deviceId -> 已消费的 inbox seq
    st.setdefault("processed", {})    # msgId -> ts（幂等表）
    st.setdefault("outSeq", {})       # deviceId -> 本端已用 outbox seq
    return st


def save_state(st: Dict) -> None:
    proc = st.get("processed") or {}
    if len(proc) > _IDEMPOTENT_KEEP:
        keep = dict(sorted(proc.items(), key=lambda kv: kv[1])[-_IDEMPOTENT_KEEP:])
        st["processed"] = keep
    os.makedirs(os.path.dirname(_STATE_FILE), exist_ok=True)
    tmp = _STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(st, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, _STATE_FILE)


# ───────────────────────── 本机执行 ─────────────────────────
def _local_token() -> str:
    """本机 HTTP 的 X-Token（PC 端 remote_token.txt），失败则空串。"""
    try:
        from remote_control import get_token      # type: ignore
        return get_token() or ""
    except Exception:
        return os.environ.get("SA_REMOTE_TOKEN", "")


def _local_call(token: str, verb: str, path: str, params: Optional[Dict],
                timeout: float = 60.0) -> Dict:
    """调用本机 data_service HTTP 接口，返回 JSON dict（异常也返回 dict）。"""
    url = "http://%s/%s" % (_LAN_HOST, path.lstrip("/"))
    headers = {"X-Token": token} if token else {}
    params = params or {}
    if verb == "GET":
        if params:
            url += "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers=headers)
    else:
        headers["Content-Type"] = "application/json; charset=utf-8"
        req = urllib.request.Request(
            url, data=json.dumps(params, ensure_ascii=False).encode("utf-8"),
            headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8") or "{}"
            return json.loads(raw)
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8")[:200]
        except Exception:
            pass
        return {"ok": False, "error": "本机 HTTP %s: %s" % (e.code, detail)}
    except Exception as e:
        return {"ok": False, "error": "本机服务不可达(%s)：%s" % (_LAN_HOST, e)}


def execute(env: Dict) -> Tuple[bool, Dict, Optional[str]]:
    """执行一条命令信封 → (ok, data, err)。"""
    method = (env or {}).get("method") or ""
    spec = METHODS.get(method)
    if not spec:
        return False, {}, "未知 method: %s（可用: %s）" % (method, ", ".join(sorted(METHODS)))
    verb, path, allow = spec
    params = dict(env.get("params") or {})
    if allow is not None:
        params = {k: v for k, v in params.items() if k in allow}
    if method == "msg.send" and not params.get("sender"):
        params["sender"] = "apk"
    out = _local_call(_local_token(), verb, path, params)
    ok = bool(out.get("ok", out.get("success", True)))
    err = None if ok else (out.get("error") or "执行失败")
    return ok, out, err


# ───────────────────────── 轮询一轮 ─────────────────────────
def _devices_with_inbox(cfg: Dict) -> List[str]:
    prefix = "%s/pc/inbox/" % R.bridge_prefix(cfg)
    devs = set()
    for k in R.list_keys(cfg, prefix):
        rest = k[len(prefix):] if k.startswith(prefix) else ""
        parts = rest.split("/")
        if len(parts) >= 2 and parts[0]:
            devs.add(parts[0])
    return sorted(devs)


def run_once(cfg: Dict, token: str, st: Dict, verbose: bool = True,
             devices: Optional[List[str]] = None) -> int:
    """处理一轮 inbox；返回本轮处理的消息数。"""
    handled = 0
    for dev in (devices or _devices_with_inbox(cfg)):
        cur = int((st["cursors"] or {}).get(dev, -1))
        msgs, newcur, bad = R.drain_box(cfg, token, "pc/inbox", dev, cur)
        for k in bad:                      # 验签失败/损坏 → 隔离删除，防堆积
            if verbose:
                print("  ⚠ 丢弃非法消息 %s" % k)
            R.delete_key(cfg, k)
        for env in msgs:
            mid = env.get("msgId") or ""
            if mid and mid in (st["processed"] or {}):
                continue                   # 幂等：重复投递不重复执行
            t0 = time.time()
            ok, data, err = execute(env)
            oseq = int((st["outSeq"] or {}).get(dev, -1)) + 1
            resp = R.make_envelope(
                "resp", env.get("method") or "", device_id=dev, seq=oseq,
                reply_to=mid, ok=ok, data=data if isinstance(data, dict) else {"raw": data},
                err=err)
            R.send_msg(cfg, token, "pc/outbox", resp)
            st["outSeq"][dev] = oseq
            if mid:
                st["processed"][mid] = time.time()
            handled += 1
            if verbose:
                print("  → %-18s %s  %.2fs%s"
                      % (env.get("method"), "OK" if ok else "FAIL",
                         time.time() - t0, "" if ok else "  " + str(err)[:80]))
        st["cursors"][dev] = max(cur, newcur)
    if handled:
        save_state(st)
    return handled


def main() -> int:
    ap = argparse.ArgumentParser(description="APK↔PC 联网中继守护（COS 运输）")
    ap.add_argument("--once", action="store_true", help="只跑一轮后退出")
    ap.add_argument("--interval", type=float, default=_DEFAULT_INTERVAL, help="轮询间隔秒（默认 5）")
    ap.add_argument("--device", default="", help="只处理指定 deviceId（调试）")
    ap.add_argument("--quiet", action="store_true", help="静默（只报错）")
    args = ap.parse_args()

    cfg = R.load_cfg()
    token = R.device_token(cfg["secret_key"])
    st = load_state()
    print("联网中继(PC)：prefix=%s interval=%.0fs 本机API=%s" %
          (R.bridge_prefix(cfg), args.interval, _LAN_HOST))
    if _local_token():
        print("本机鉴权 token 已就绪")
    else:
        print("⚠ 未取到本机 token（remote_control 不可用），远程任务类调用可能 403")

    devs = [args.device] if args.device else None
    if args.once:
        n = run_once(cfg, token, st, verbose=not args.quiet, devices=devs)
        print("本轮处理 %d 条" % n)
        return 0

    try:
        while True:
            try:
                R.heartbeat(cfg, args.device or "pc-daemon", "pc")
                run_once(cfg, token, st, verbose=not args.quiet, devices=devs)
            except KeyboardInterrupt:
                raise
            except Exception as e:
                print("⚠ 轮询异常：%s" % e)
            time.sleep(max(1.0, args.interval))
    except KeyboardInterrupt:
        print("\n已停止")
    return 0


if __name__ == "__main__":
    sys.exit(main())
