# -*- coding: utf-8 -*-
"""COS 消息中继（PC 侧）—— APK ↔ PC 纯联网通讯：无局域网、不填 IP、不填 token。

设计定稿见 `docs/bridge-relay-design.md`（2026-09-13 修订：彻底取消局域网/IP 模式）。
本模块**只做运输层**：把腾讯云 COS 当消息总线，提供「按键读写 + 统一信封 + 签名 + 幂等」。

键空间（prefix 默认 `stockanalysis/bridge`，与业务数据前缀隔离）:
    devices/{deviceId}.json                       设备心跳 {name, lastSeen, ...}
    pc/inbox/{deviceId}/{seq:08d}-{msgId}.json    APK → PC：命令
    pc/outbox/{deviceId}/{seq:08d}-{msgId}.json   PC → APK：应答
    pc/push/{deviceId}/{seq:08d}-{msgId}.json     PC → APK：主动推送
    cursors/{deviceId}.json                       本端已消费游标

为什么**不需要用户填 token**：两端本来就持有同一个 COS `secret_key`，用它派生 deviceToken
即成共享密钥 —— 能读写该桶的人本就等于能读消息，另设 token 只会多一个要填的字段。

    deviceToken = HMAC-SHA256(secret_key, "sa-bridge-v1")
    sig         = HMAC-SHA256(deviceToken, "v|msgId|deviceId|seq|ts|kind|method|replyTo")[:32]

一条消息一个对象：COS 不支持 append，单对象写可避免读-改-写竞争。
文件名带零填充 seq：`LIST` 按字典序返回即天然有序。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import sys
import re
import time
import uuid
from datetime import datetime
from typing import Dict, List, Optional, Tuple

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(_HERE))          # .../StockAnalysis
_SMALLTOOLS = os.path.join(_ROOT, "smalltools")
if os.path.isdir(_SMALLTOOLS) and _SMALLTOOLS not in sys.path:
    sys.path.insert(0, _SMALLTOOLS)

try:
    import cos_utils                                        # type: ignore
except Exception:                                            # pragma: no cover
    cos_utils = None                                         # type: ignore

BRIDGE_PREFIX_DEFAULT = "stockanalysis/bridge"
TOKEN_SALT = "sa-bridge-v1"
DEFAULT_DEVICE = "default"
MAX_OBJECT_BYTES = 512 * 1024


# ───────────────────────── 配置 ─────────────────────────
def load_cfg() -> Dict:
    """读取 COS 配置（复用 smalltools/cos_utils.load_cloud_config 的解密与 env 覆盖）。"""
    if cos_utils is None:
        raise RuntimeError("cos_utils 不可用：请确认 smalltools/cos_utils.py 存在")
    cfg = cos_utils.load_cloud_config()
    if not cos_utils.configured(cfg):
        raise RuntimeError("COS 未配置（bucket/region/secret_id/secret_key 缺失），无法启用联网中继")
    # 2026-09-19 诊断留痕（**不修改配置值**，实测结论如下）：
    #   · `stockanalysis-1471852701-1471852701.cos.ap-guangzhou.myqcloud.com`
    #      → HTTP 403 AccessDenied ⇒ **bucket 存在**（配置里的"重复 APPID"就是真实 bucket 名）
    #   · 压成单 APPID 的 `...-1471852701.cos...` → 404 NoSuchBucket ⇒ 不存在
    #   故**不可归一**（曾误加归一，反而把 SSL 错误变成 NoSuchBucket，已回滚）。
    #   bridge 报的 `SSL CERTIFICATE_VERIFY_FAILED: Hostname mismatch` 是本机 TLS 层问题
    #   （证书 SAN 与本机信任链不符，多见于企业代理 / 安全软件 / 旧 certifi），与 bucket 名无关。
    #   受拦截环境可用环境变量 COS_INSECURE_TLS=1 让 COS 客户端跳过证书校验（见 cos_utils）。
    return cfg


def bridge_prefix(cfg: Optional[Dict] = None) -> str:
    """中继键前缀；可用 COS_BRIDGE_PREFIX 覆盖。"""
    env = (os.environ.get("COS_BRIDGE_PREFIX") or "").strip()
    if env:
        return env.strip("/")
    cfg = cfg or load_cfg()
    base = (cfg.get("prefix") or "stockanalysis/phone").strip("/")
    root = base.split("/")[0] or "stockanalysis"
    return "%s/bridge" % root


def device_token(secret_key: str) -> str:
    """两端由同一 COS secret_key 派生共享 deviceToken（用户无需配置 token）。"""
    return hmac.new(secret_key.encode("utf-8"), TOKEN_SALT.encode("utf-8"),
                    hashlib.sha256).hexdigest()


# ───────────────────────── 信封 ─────────────────────────
# 签名覆盖的字段（顺序即拼接顺序）。刻意**只签元数据、不签 params**：
# 两端（Python / Kotlin）对 JSON 的浮点、转义、嵌套序列化必然存在细微差异，
# 一旦把 params 纳入签名就会跨端对不上，且排查成本极高。
# 本通道的完整性由 COS 桶写权限保证（deviceToken 由 secret_key 派生，
# 能写桶者本就能算出签名），故元数据签名足以防「串扰 / 误读 / 半途损坏」。
SIGN_FIELDS = ("v", "msgId", "deviceId", "seq", "ts", "kind", "method", "replyTo")


def canonical(payload: Dict) -> str:
    """签名原文：按 SIGN_FIELDS 顺序以 `|` 拼接，缺值记空串。

    ★ 与 Kotlin 端 `CosRelayClient.signBody()` **必须逐字一致**（改一处必须同步改另一处）。
    """
    return "|".join("" if payload.get(k) is None else str(payload.get(k))
                    for k in SIGN_FIELDS)


def sign_payload(payload: Dict, token: str) -> str:
    return hmac.new(token.encode("utf-8"), canonical(payload).encode("utf-8"),
                    hashlib.sha256).hexdigest()[:32]


def seal(payload: Dict, token: str) -> Dict:
    """附上 sig 后返回（原地不改入参）。"""
    out = dict(payload)
    out["sig"] = sign_payload(out, token)
    return out


def verify(payload: Dict, token: str) -> bool:
    """校验 sig；无 sig 一律视为不可信。"""
    sig = (payload or {}).get("sig") or ""
    if not sig:
        return False
    return hmac.compare_digest(sig, sign_payload(payload, token))


def make_envelope(kind: str, method: str, params: Optional[Dict] = None,
                  device_id: str = DEFAULT_DEVICE, seq: int = 0,
                  reply_to: Optional[str] = None, ok: bool = True,
                  data: Optional[Dict] = None, err: Optional[str] = None) -> Dict:
    """构造统一信封（见 docs/bridge-relay-design.md §4.2）。"""
    return {
        "v": 1,
        "msgId": uuid.uuid4().hex,
        "deviceId": device_id,
        "seq": int(seq),
        "ts": int(time.time()),
        "kind": kind,                      # cmd | resp | push | ping
        "method": method,
        "params": params or {},
        "replyTo": reply_to,
        "ok": bool(ok),
        "data": data or {},
        "err": err,
    }


def msg_key(prefix: str, box: str, device_id: str, seq: int, msg_id: str) -> str:
    """箱体对象键：box ∈ {pc/inbox, pc/outbox, pc/push, apk/inbox?}。"""
    return "%s/%s/%s/%08d-%s.json" % (prefix, box.strip("/"), device_id, int(seq), msg_id)


def parse_seq(key: str) -> int:
    """从对象键尾部 `<seq>-<msgId>.json` 解析 seq；失败返回 -1（供排序用）。

    ★ 2026-09-26 修：原来写死 `\\d{8}`（8 位零填充）。而 APK 侧 seq 已改为
    **秒级时间戳（10 位）**，于是所有新命令都解析成 -1 → 在 `drain_box` 里
    `-1 <= 游标` 恒成立 → **被当旧消息静默跳过**（PC 显示"本轮处理 0 条"、
    手机一直等不到应答）。改为**任意位数**，与 msg_key 的 `%08d` 向后兼容。
    """
    m = re.search(r"/(\d+)-([0-9a-zA-Z]+)\.json$", key or "")
    return int(m.group(1)) if m else -1


# ───────────────────────── COS 原语 ─────────────────────────
def _host(cfg: Dict) -> str:
    return "%s.cos.%s.myqcloud.com" % (cfg["bucket"], cfg["region"])


def put_bytes(cfg: Dict, key: str, body: bytes, content_type: str = "application/json") -> int:
    status, _h, resp = cos_utils.request(
        cfg["secret_id"], cfg["secret_key"], cfg["bucket"], cfg["region"],
        "put", "/" + key.strip("/"),
        http_headers={"host": _host(cfg), "content-type": content_type},
        body=body)
    if status not in (200, 204):
        raise RuntimeError("COS PUT %s 失败 HTTP %s: %s"
                           % (key, status, resp[:200]))
    return status


def get_bytes(cfg: Dict, key: str) -> Optional[bytes]:
    status, _h, body = cos_utils.request(
        cfg["secret_id"], cfg["secret_key"], cfg["bucket"], cfg["region"],
        "get", "/" + key.strip("/"), http_headers={"host": _host(cfg)})
    if status == 404:
        return None
    if status != 200:
        raise RuntimeError("COS GET %s 失败 HTTP %s: %s" % (key, status, body[:200]))
    return body


def delete_key(cfg: Dict, key: str) -> int:
    status, _h, _b = cos_utils.request(
        cfg["secret_id"], cfg["secret_key"], cfg["bucket"], cfg["region"],
        "delete", "/" + key.strip("/"), http_headers={"host": _host(cfg)})
    return status


def list_keys(cfg: Dict, prefix: str, max_keys: int = 1000,
              hard_limit: int = 20000) -> List[str]:
    """前缀列举对象键（按字典序，即 seq 顺序）—— **带 marker 分页取全量**。

    2026-09-26 修：原来只发一次请求，取 COS 单次上限内的前 1000 个对象。
    而中继箱**从不清理已处理对象**，`pc/inbox/` 实测已累积到 1000 条 ——
    新设备目录/新消息会被挤出窗口，表现为 relay「本轮处理 0 条」、
    APK 命令发出去了却永远等不到应答（中继超时）。此处按 marker 翻页取全量。
    """
    out: List[str] = []
    marker = None
    guard = 0
    while guard < 50:
        params = {"prefix": prefix, "max-keys": str(max_keys)}
        if marker:
            params["marker"] = marker
        status, _h, body = cos_utils.request(
            cfg["secret_id"], cfg["secret_key"], cfg["bucket"], cfg["region"],
            "get", "/",
            http_params=params,
            http_headers={"host": _host(cfg)})
        if status != 200:
            raise RuntimeError("COS LIST %s 失败 HTTP %s: %s" % (prefix, status, body[:200]))
        text = body.decode("utf-8", "ignore")
        keys = re.findall(r"<Key>(.*?)</Key>", text)
        out.extend(keys)
        if len(keys) < max_keys or len(out) >= hard_limit:
            break
        marker = keys[-1]
        guard += 1
    return out


def put_json(cfg: Dict, key: str, obj: Dict) -> None:
    raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    if len(raw) > MAX_OBJECT_BYTES:
        raise RuntimeError("消息体 %d 字节超过单对象上限 %d（大载荷请走「文件对象 + key」）"
                           % (len(raw), MAX_OBJECT_BYTES))
    put_bytes(cfg, key, raw)


def get_json(cfg: Dict, key: str) -> Optional[Dict]:
    raw = get_bytes(cfg, key)
    if raw is None:
        return None
    try:
        return json.loads(raw.decode("utf-8"))
    except Exception:
        return None


# ───────────────────────── 箱体操作 ─────────────────────────
def drain_box(cfg: Dict, token: str, box: str, device_id: str,
              after_seq: int = -1, verify_sig: bool = True
              ) -> Tuple[List[Dict], int, List[str]]:
    """拉取某箱体中 seq > after_seq 的消息（升序）。

    返回 (消息列表, 新游标 seq, 非法对象键列表)。
    非法对象（验签失败/解析失败）**不推进游标**地单独返回，由调用方决定是否隔离删除。
    """
    prefix = "%s/%s/%s/" % (bridge_prefix(cfg), box.strip("/"), device_id)
    keys = sorted(list_keys(cfg, prefix), key=parse_seq)
    msgs, bad, cursor = [], [], after_seq
    for k in keys:
        seq = parse_seq(k)
        if seq <= after_seq:
            continue
        obj = get_json(cfg, k)
        if not obj:
            bad.append(k)
            continue
        if verify_sig and not verify(obj, token):
            bad.append(k)
            continue
        msgs.append(obj)
        cursor = max(cursor, seq)
    return msgs, cursor, bad


# ─────────────────────── 滚动清理（2026-09-26 用户要求）───────────────────────
# 策略：**只保留「最近 N 天」+ 至少「最近 M 条」**，其余**批量删**。
# 起因：中继箱从不清理，实测 pc/inbox/ 已堆到 1001 条，而 COS 单次 LIST 上限 1000
#      → 最新那条被截断漏掉（relay「本轮处理 0 条」、APK 等不到应答）。
PRUNE_KEEP_DAYS = 3          # 保留最近 3 天写入的
PRUNE_KEEP_MIN = 100         # 且至少保留最近 100 条（3 天内不足时兜底，防误删在用的）
PRUNE_MAX_KEEP = 500         # 总量硬上限：即使都在 3 天内，也只留最新 500 条（用户口径）
PRUNE_BATCH = 1000           # COS DeleteMultipleObjects 单次上限


def _parse_iso(s: str) -> float:
    """`2026-09-26T10:38:33.000Z` → epoch 秒；解析失败返回 0.0（调用方按"不可判定"处理）。"""
    txt = (s or "").strip()
    for fmt in ("%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%SZ"):
        try:
            return datetime.strptime(txt, fmt).timestamp()
        except Exception:                                    # noqa: BLE001
            continue
    return 0.0


def list_objects(cfg: Dict, prefix: str, max_keys: int = 1000,
                 hard_limit: int = 20000) -> List[Tuple[str, float]]:
    """列举 `(key, 最后修改时间 epoch)` —— 与 [list_keys] 同款 marker 分页。

    多解析 `<LastModified>`：滚动清理要按「最近 N 天」判断，不能只看 key 序号。
    """
    out: List[Tuple[str, float]] = []
    marker = None
    guard = 0
    while guard < 50:
        params = {"prefix": prefix, "max-keys": str(max_keys)}
        if marker:
            params["marker"] = marker
        status, _h, body = cos_utils.request(
            cfg["secret_id"], cfg["secret_key"], cfg["bucket"], cfg["region"],
            "get", "/", http_params=params, http_headers={"host": _host(cfg)})
        if status != 200:
            raise RuntimeError("COS LIST %s 失败 HTTP %s: %s" % (prefix, status, body[:200]))
        text = body.decode("utf-8", "ignore")
        chunks = re.findall(r"<Contents>(.*?)</Contents>", text, re.S)
        for chunk in chunks:
            mk = re.search(r"<Key>(.*?)</Key>", chunk)
            if not mk:
                continue
            mt = re.search(r"<LastModified>(.*?)</LastModified>", chunk)
            out.append((mk.group(1), _parse_iso(mt.group(1)) if mt else 0.0))
        if len(chunks) < max_keys or len(out) >= hard_limit or not out:
            break
        marker = out[-1][0]
        guard += 1
    return out


def delete_keys_batch(cfg: Dict, keys: List[str]) -> int:
    """批量删除对象（COS DeleteMultipleObjects，单次 ≤1000 个），返回提交删除条数。

    为什么不用逐条 DELETE：清理几百条要几百次请求（每次 ~100ms，会把 5 秒一轮的
    轮询堵住）；批量接口一次提交，Quiet 模式只回失败项。
    """
    if not keys:
        return 0
    total = 0
    for i in range(0, len(keys), PRUNE_BATCH):
        chunk = keys[i:i + PRUNE_BATCH]
        xml = ("<Delete><Quiet>true</Quiet>"
               + "".join("<Object><Key>%s</Key></Object>" % k for k in chunk)
               + "</Delete>").encode("utf-8")
        headers = {
            "host": _host(cfg),
            "content-type": "application/xml",
            "content-md5": base64.b64encode(hashlib.md5(xml).digest()).decode(),
        }
        status, _h, resp = cos_utils.request(
            cfg["secret_id"], cfg["secret_key"], cfg["bucket"], cfg["region"],
            "post", "/", http_params={"delete": ""},
            http_headers=headers, body=xml)
        if status not in (200, 204):
            raise RuntimeError("COS 批量删除失败 HTTP %s: %s" % (status, resp[:200]))
        total += len(chunk)
    return total


def prune_box(cfg: Dict, box: str, device_id: str,
              keep_days: int = PRUNE_KEEP_DAYS, keep_min: int = PRUNE_KEEP_MIN,
              max_keep: int = PRUNE_MAX_KEEP,
              after_seq: Optional[int] = None, verbose: bool = False) -> int:
    """滚动清理某箱体，保留规则 = **最近 keep_days 天 ∩ 最多 max_keep 条**，下限 keep_min 条。

    即用户两条诉求合并：
    - 「只保留最近 3 天 / 最近 100 条，其余批量删」
    - 「超过 500 就清」→ 即使都还在 3 天内，总量也不超过 500 条（彻底避开 COS LIST 1000 上限）

    安全边界：
    - 最新 keep_min 条**永不删**（哪怕很旧）——覆盖 APK 90 秒等待窗口 + 兜底扫描窗口；
    - `after_seq`（inbox 场景传"已处理游标"）：**只删 seq ≤ 该值的已处理消息**，
      未处理的一条都不动，绝不丢命令；
    - `LastModified` 解析失败的（0.0）按"不可判定"处理 → **不删**（保守优先）——
      但如果是"总量超限"触发的补删，可能轮到它（因为此时优先保证不撞上限）。

    @return 删除条数（0 = 没到阈值或无可删）
    """
    prefix = "%s/%s/%s/" % (bridge_prefix(cfg), box.strip("/"), device_id)
    try:
        objs = list_objects(cfg, prefix)
    except Exception as e:                                   # noqa: BLE001
        if verbose:
            print("  ⚠ 清理 %s 列目录失败(忽略本轮): %s" % (box, e))
        return 0
    keep_min = max(int(keep_min), 1)
    if len(objs) <= keep_min:
        return 0
    objs.sort(key=lambda t: parse_seq(t[0]))                 # 老 → 新
    tail = objs[-keep_min:]                                  # 保底窗口（永不删）
    protect = {k for k, _ in tail}
    cutoff = time.time() - keep_days * 86400
    victims = [k for k, mt in objs[:-keep_min]
               if mt > 0 and mt < cutoff and k not in protect]
    # ① 先按「超过 keep_days 天」挑出
    # ② 再按「总量不超过 max_keep」补删：从剩下的最老者补，保证不撞 LIST 1000 上限
    if max_keep and max_keep > keep_min:
        remain = len(objs) - len(victims)
        if remain > max_keep:
            need = remain - max_keep
            extra = [k for k, _ in objs[:-keep_min]
                     if k not in victims and k not in protect][:need]
            victims += extra
    if after_seq is not None:
        victims = [k for k in victims if parse_seq(k) <= after_seq]
    if not victims:
        return 0
    try:
        deleted = delete_keys_batch(cfg, victims)
    except Exception as e:                                   # noqa: BLE001
        if verbose:
            print("  ⚠ 清理 %s 批量删除失败(忽略本轮): %s" % (box, e))
        return 0
    if verbose:
        print("  🧹 清理 %s/%s：删 %d 条（保留最近 %d 天 + 至少 %d 条，原有 %d）"
              % (box, device_id, deleted, keep_days, keep_min, len(objs)))
    return deleted


def send_msg(cfg: Dict, token: str, box: str, payload: Dict) -> str:
    """写入一条消息，返回其对象键。"""
    payload = seal(payload, token)
    key = msg_key(bridge_prefix(cfg), box, payload.get("deviceId") or DEFAULT_DEVICE,
                  payload.get("seq") or 0, payload.get("msgId") or uuid.uuid4().hex)
    put_json(cfg, key, payload)
    return key


def next_seq(cfg: Dict, device_id: str, box: str) -> int:
    """本端在该箱体的下一个 seq：取该设备**所有**箱体最大 seq + 1（保证本端单调）。"""
    prefix = "%s/" % bridge_prefix(cfg)
    best = -1
    for k in list_keys(cfg, prefix):
        if device_id in k:
            best = max(best, parse_seq(k))
    return best + 1


def load_cursor(cfg: Dict, device_id: str) -> Dict:
    obj = get_json(cfg, "%s/cursors/%s.json" % (bridge_prefix(cfg), device_id))
    return obj or {"inboxSeq": -1, "outboxSeq": -1, "pushSeq": -1}


def save_cursor(cfg: Dict, device_id: str, cur: Dict) -> None:
    put_json(cfg, "%s/cursors/%s.json" % (bridge_prefix(cfg), device_id), cur)


def heartbeat(cfg: Dict, device_id: str, name: str = "pc") -> None:
    put_json(cfg, "%s/devices/%s.json" % (bridge_prefix(cfg), device_id),
             {"deviceId": device_id, "name": name, "lastSeen": int(time.time())})


# ───────────────────────── 自检 CLI ─────────────────────────
def _selftest() -> int:
    """python cos_relay.py selftest —— 验证「不填 IP 也能通」的最小闭环。"""
    cfg = load_cfg()
    token = device_token(cfg["secret_key"])
    prefix = bridge_prefix(cfg)
    print("bucket=%s region=%s" % (cfg["bucket"], cfg["region"]))
    print("bridge_prefix=%s" % prefix)
    print("deviceToken=%s…(%d 字符，两端自动派生，无需填写)" % (token[:12], len(token)))

    dev = "selftest-" + uuid.uuid4().hex[:8]
    seq = 1
    env = make_envelope("cmd", "status.get", device_id=dev, seq=seq)
    key = send_msg(cfg, token, "pc/inbox", env)
    print("[1] PUT   %s" % key)

    keys = list_keys(cfg, "%s/pc/inbox/%s/" % (prefix, dev))
    print("[2] LIST  命中 %d 个: %s" % (len(keys), [os.path.basename(k) for k in keys]))

    msgs, cur, bad = drain_box(cfg, token, "pc/inbox", dev, -1)
    print("[3] DRAIN 取回 %d 条, cursor=%d, 非法=%d" % (len(msgs), cur, len(bad)))
    ok_sig = bool(msgs) and msgs[0].get("method") == "status.get"
    print("    信封解析+验签: %s" % ("OK" if ok_sig else "FAIL"))

    # 篡改检测：改一个字段后必须验签失败
    tampered = dict(msgs[0]) if msgs else {}
    tampered["method"] = "task.submit"
    print("[4] 篡改后验签: %s（应为 False）" % verify(tampered, token))

    for k in keys:
        delete_key(cfg, k)
    print("[5] 清理完成")
    return 0 if (ok_sig and not verify(tampered, token)) else 1


if __name__ == "__main__":
    import sys as _sys
    if len(_sys.argv) > 1 and _sys.argv[1] in ("selftest", "--selftest"):
        _sys.exit(_selftest())
    print(__doc__)
    print("用法: python cos_relay.py selftest")
