# -*- coding: utf-8 -*-
"""APK ↔ PC 联网中继守护（PC 侧执行体）—— 轮询 COS inbox → 本机执行 → 回写 outbox。

无局域网方案的 PC 端实现，配合 `cos_relay.py`（运输层）使用：

    1. 每 5s LIST `pc/inbox/*/`，取回**验签通过**的命令信封
    2. 按方法表把 `method` 映射为**本机回环 HTTP** 调用（127.0.0.1:8888）
    3. 结果封装为 resp 信封写入 `pc/outbox/{deviceId}/`
    4. msgId 幂等表落盘，重复投递不重复执行

为什么走本机回环 HTTP 而不是重构 handler：
    `data_service.py` 的鉴权/路由/业务逻辑已经稳定，回环调用**等价且零重构风险**；
    `docs/桥接中继设计.md` §6.2 亦要求 HTTP 监听降为仅本机。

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
# deviceId -> 已跑轮数（用于每 12 轮做一次 seq 回退兜底扫描，见 scan_recent）
_scan_round: Dict[str, int] = {}

# method → (HTTP 动词, 本机路径, 允许从信封 params 透传的键；None=全透传)
METHODS: Dict[str, Tuple[str, str, Optional[Tuple[str, ...]]]] = {
    "status.get":       ("GET",  "remote/status", None),
    "task.types":       ("GET",  "task/types", None),
    "task.submit":      ("POST", "task/submit", ("task_type", "params", "requester", "device_id")),
    "task.get":         ("POST", "task/get", ("id",)),
    "task.list":        ("POST", "task/list", ("state", "limit")),
    "task.cancel":      ("POST", "task/cancel", ("id",)),
    "task.logs":        ("POST", "task/logs", ("id", "cursor")),
    # ★ 2026-09-22 多设备：device_id 必须在此白名单内，否则会被静默丢弃
    #   （多 APK 共用一台 PC 时靠它隔离各自的问答，防止串台）
    "msg.send":         ("POST", "remote/msg", ("content", "sender", "device_id")),
    "msg.replies":      ("GET",  "remote/msg", ("after", "device_id")),
    # ★ 2026-09-26 交易风控闸门（手机「远程」面板改 PC 单一事实源 data/trade_guard.json）
    "guard.get":        ("GET",  "guard", None),
    "guard.set":        ("POST", "guard/set", None),
    # ★ 2026-11-20 实盘三闸（手机远程页紧急停手）
    "gate.get":         ("GET",  "gate", None),
    "gate.set":         ("POST", "gate/set", None),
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


def _devices_with_box(cfg: Dict, box: str) -> List[str]:
    """某箱体下出现过的设备。

    清理 outbox 时要用：inbox 被清空后该设备就不再出现在 `_devices_with_inbox`
    里了，只按 inbox 列设备会导致 outbox 永远清不到。
    """
    prefix = "%s/%s/" % (R.bridge_prefix(cfg), box.strip("/"))
    devs = set()
    for k in R.list_keys(cfg, prefix):
        rest = k[len(prefix):] if k.startswith(prefix) else ""
        parts = rest.split("/")
        if len(parts) >= 2 and parts[0]:
            devs.add(parts[0])
    return sorted(devs)


def scan_recent(cfg: Dict, st: Dict, dev: str, n: int = 30,
                fresh_sec: int = 86400) -> List[Dict]:
    """兜底扫描：捞回「seq 回退」导致被游标跳过的新鲜消息。

    2026-09-26 排障：COS 上 `pc/inbox/{dev}/` 存在 **18 个重复 seq**，说明 APK 端
    `nextSeq`（SharedPreferences 计数）曾回退过。而 `drain_box` 的规则是
    `seq <= cursor` 直接跳过 —— 回退后发出的消息 seq 小于游标，会被**静默忽略**，
    APK 显示已发送、PC 永远收不到（对象还留在桶里，肉眼看不到"失败"）。

    故每隔一段时间把**最后 n 个对象**读回来，凡是 msgId 不在幂等表、
    且 ts 在 `fresh_sec` 内的，视为新消息补处理。
    """
    prefix = "%s/pc/inbox/%s/" % (R.bridge_prefix(cfg), dev)
    try:
        keys = sorted(R.list_keys(cfg, prefix), key=R.parse_seq)[-n:]
    except Exception:                                    # noqa: BLE001
        return []
    now, out = time.time(), []
    for k in keys:
        try:
            obj = R.get_json(cfg, k)
        except Exception:                                # noqa: BLE001
            continue
        if not obj:
            continue
        mid = obj.get("msgId") or ""
        if mid and mid in (st.get("processed") or {}):
            continue
        ts = int(obj.get("ts") or 0)
        if ts and (now - ts) > fresh_sec:
            continue                                     # 太旧：正常历史消息，不补处理
        out.append(obj)
    return out


def run_once(cfg: Dict, token: str, st: Dict, verbose: bool = True,
             devices: Optional[List[str]] = None) -> int:
    """处理一轮 inbox；返回本轮处理的消息数。"""
    handled = 0
    # 设备集合 = inbox 里有消息的 ∪ outbox 里有应答的
    # （后者用于清理：inbox 清空后设备就"消失"了，否则 outbox 永远清不到）
    devs = devices or sorted(set(_devices_with_inbox(cfg))
                             | set(_devices_with_box(cfg, "pc/outbox"))
                             | set(_devices_with_box(cfg, "pc/reply")))
    for dev in devs:
        cur = int((st["cursors"] or {}).get(dev, -1))
        msgs, newcur, bad = R.drain_box(cfg, token, "pc/inbox", dev, cur)
        for k in bad:                      # 验签失败/损坏 → 隔离删除，防堆积
            if verbose:
                print("  ⚠ 丢弃非法消息 %s" % k)
            R.delete_key(cfg, k)
        # ── 兜底：seq 回退的新消息（每 12 轮 ≈ 60s 扫一次，避免每轮全读开销）──
        _scan_round[dev] = _scan_round.get(dev, 0) + 1
        if _scan_round[dev] % 12 == 1:
            extra = scan_recent(cfg, st, dev)
            if extra:
                if verbose:
                    print("  ↩ 兜底扫描补回 %d 条（seq 回退）" % len(extra))
                msgs = list(msgs) + extra

        for env in msgs:
            mid = env.get("msgId") or ""
            if mid and mid in (st["processed"] or {}):
                continue                   # 幂等：重复投递不重复执行
            t0 = time.time()
            ok, data, err = execute(env)
            # ★ 与 APK 侧的 seq 空间保持一致：APK 已改用秒级时间戳，若 PC 还从 1 递增，
            #   会出现 `00001024-…` 排在 `1790393664-…` **之前** → seq 序/字典序错乱、
            #   推送游标判断也会乱。故同样取「本端上一个 +1」与「当前秒级时间戳」的较大者。
            oseq = max(int((st["outSeq"] or {}).get(dev, -1)) + 1, int(time.time()))
            resp = R.make_envelope(
                "resp", env.get("method") or "", device_id=dev, seq=oseq,
                reply_to=mid, ok=ok, data=data if isinstance(data, dict) else {"raw": data},
                err=err)
            R.send_msg(cfg, token, "pc/outbox", resp)
            # ★ 2026-09-26 根治（用户要求"一次性完整解决 APK↔PC 通信"）：
            #   再写一份**确定性应答键** `{prefix}/pc/reply/{dev}/{msgId}.json`。
            #   新版 APK 直接 GET「自己 msgId 那一个对象」即可拿到结果 —— 不再需要
            #   「LIST 整个 outbox + 逐条 GET + 客户端匹配 replyTo」（那是 O(n) 请求、
            #   会撞 COS LIST 单次 1000 上限、还要与其它消费者抢游标）。
            #   outbox 保留双写，仅为兼容旧版 APK（下个版本可移除）。
            if mid:
                try:
                    R.put_json(cfg, "%s/pc/reply/%s/%s.json"
                               % (R.bridge_prefix(cfg), dev, mid), resp)
                except Exception as e:                       # noqa: BLE001
                    if verbose:
                        print("  ⚠ 写确定性应答键失败(不影响 outbox 通道): %s" % e)
            st["outSeq"][dev] = oseq
            if mid:
                st["processed"][mid] = time.time()
            handled += 1
            if verbose:
                print("  → %-18s %s  %.2fs%s"
                      % (env.get("method"), "OK" if ok else "FAIL",
                         time.time() - t0, "" if ok else "  " + str(err)[:80]))
        st["cursors"][dev] = max(cur, newcur)

        # ── 滚动清理（2026-09-26 用户要求）──
        # 保留「最近 3 天」+ 至少「最近 100 条」，总量硬上限 500 条，其余**批量删**。
        # inbox 额外限制：只删 seq ≤ 已处理游标的（未处理的一条都不动，绝不丢命令）。
        # 起因：中继箱从不清理，实测 pc/inbox/ 堆到 1001 条 → COS LIST 单次上限 1000
        #       → 最新那条被截断漏掉，relay「本轮处理 0 条」、APK 等不到应答。
        try:
            R.prune_box(cfg, "pc/inbox", dev,
                        after_seq=int(st["cursors"][dev]), verbose=verbose)
            R.prune_box(cfg, "pc/outbox", dev, verbose=verbose)
            # 确定性应答键：每条命令只被读一次（读完即弃），同样按 3 天/100/500 滚动清理
            R.prune_box(cfg, "pc/reply", dev, verbose=verbose)
        except Exception as e:                               # noqa: BLE001
            if verbose:
                print("  ⚠ 清理 %s 失败(忽略本轮): %s" % (dev, e))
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
