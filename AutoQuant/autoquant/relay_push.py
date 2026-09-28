# -*- coding: utf-8 -*-
"""PC → APK 主动推送（P3）—— 与既有企业微信推送**并联**，不是替换。

设计定稿见 `docs/bridge-relay-design.md` §6.2：
    「推送落点增加：企业微信推送的同时写 `pc/push/{deviceId}/`」

为什么两条都要
--------------
* 企业微信推给**人**：人在外面、PC 关机也能收到，适合"提醒你去看"；
* 中继箱推给**APK 本身**：APK 一打开就能看到完整结果，不依赖第三方通道、
  不怕企微限流/折叠，也不需要「PC 主动找到手机」（手机多半在 NAT 后面）。

两者职责不同，所以是**并联**而非替换。

键空间（与 `cos_relay` 严格一致）
---------------------------------
```
{prefix}/devices/{deviceId}.json                      设备心跳（APK 注册时写）
{prefix}/pc/push/{deviceId}/{seq:08d}-{msgId}.json     PC → APK 主动推送
```

投递语义
--------
* 广播：默认写给**所有已登记设备**（`devices/` 心跳 ∪ 在 `pc/inbox`、`pc/outbox`
  出现过的 deviceId —— 后者是兜底，因为心跳是后加的，老版本 APK 没有）；
* 定向：`device_id=` 只写一台；
* 保留：每台设备箱只留最近 `keep` 条，写完立即清理更旧的（COS 按量计费，
  不清会无限增长）；
* best-effort：任何异常都吞掉并返回 0 —— 推送是**旁路**，
  **绝不能让选股主流程因为 COS 抖动而失败**。

用法::

    python relay_push.py --devices                 # 列出已登记设备
    python relay_push.py --test 标题 内容           # 广播一条测试推送
    python relay_push.py --device apk-xxxx --test   # 定向推送
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from typing import Dict, List, Optional

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import cos_relay as R  # noqa: E402

DEFAULT_KEEP = 50                 # 每台设备保留的推送条数
MAX_PUSH_BYTES = 400 * 1024       # 单条推送上限（超了只留标题+正文前 2000 字）


def _devices_in_box(cfg: Dict, box: str) -> List[str]:
    """从 `{box}/{deviceId}/...` 的键里提取出现过的 deviceId。"""
    prefix = "%s/%s/" % (R.bridge_prefix(cfg), box)
    out = []
    for k in R.list_keys(cfg, prefix):
        rest = k[len(prefix):] if k.startswith(prefix) else ""
        dev = rest.split("/", 1)[0]
        if dev:
            out.append(dev)
    return out


def registered_devices(cfg: Optional[Dict] = None) -> List[str]:
    """已登记设备 = `devices/` 心跳 ∪ `pc/inbox` / `pc/outbox` 里出现过的 deviceId。"""
    cfg = cfg or R.load_cfg()
    devs = set()
    prefix = "%s/devices/" % R.bridge_prefix(cfg)
    for k in R.list_keys(cfg, prefix):
        name = k[len(prefix):] if k.startswith(prefix) else os.path.basename(k)
        if name.endswith(".json"):
            devs.add(name[:-5])
    for box in ("pc/inbox", "pc/outbox"):
        devs.update(_devices_in_box(cfg, box))
    return sorted(d for d in devs if d and d != "default")


def _prune(cfg: Dict, device: str, keep: int) -> int:
    """把该设备 push 箱裁到最近 keep 条，返回删除条数。"""
    prefix = "%s/pc/push/%s/" % (R.bridge_prefix(cfg), device)
    keys = sorted(R.list_keys(cfg, prefix), key=R.parse_seq)
    if keep <= 0 or len(keys) <= keep:
        return 0
    n = 0
    for k in keys[:-keep]:
        try:
            R.delete_key(cfg, k)
            n += 1
        except Exception:  # noqa: BLE001  清理失败无所谓，下轮再删
            pass
    return n


def push(title: str, content: str, kind: str = "notice",
         payload: Optional[Dict] = None, device_id: Optional[str] = None,
         keep: int = DEFAULT_KEEP, cfg: Optional[Dict] = None) -> int:
    """把一条通知写进 `pc/push/{deviceId}/`，返回成功投递的设备数（best-effort）。

    @param kind    push 类型，APK 可据此分类展示/通知（notice / candidates / intel / signal）
    @param payload 结构化附加数据；APK 端优先读它，正文只作兜底展示
    """
    try:
        cfg = cfg or R.load_cfg()
        token = R.device_token(cfg["secret_key"])
        devs = [device_id] if device_id else registered_devices(cfg)
        if not devs:
            print("中继推送跳过：无已登记设备（APK 需先通过中继调用过一次）")
            return 0
        body: Dict = {"title": title, "content": content, "payload": payload or {}}
        raw = json.dumps(body, ensure_ascii=False)
        if len(raw.encode("utf-8")) > MAX_PUSH_BYTES:
            body = {"title": title, "content": content[:2000], "payload": {},
                    "truncated": True}
        ok = 0
        for dev in devs:
            try:
                seq = R.next_seq(cfg, dev, "pc/push")
                env = R.make_envelope("push", kind, params=body, device_id=dev, seq=seq)
                R.send_msg(cfg, token, "pc/push", env)
                _prune(cfg, dev, keep)
                ok += 1
            except Exception as e:  # noqa: BLE001  单台失败不影响其他设备
                print("中继推送 %s 失败: %s %s" % (dev, type(e).__name__, e))
        if ok:
            print("中继推送 %d/%d 台设备: %s" % (ok, len(devs), title))
        return ok
    except Exception as e:  # noqa: BLE001
        # 推送是旁路：绝不让调用方（选股主流程）因 COS 抖动而失败
        print("中继推送整体跳过: %s %s" % (type(e).__name__, e))
        return 0


def _cli() -> int:
    ap = argparse.ArgumentParser(description="PC → APK 主动推送（COS 中继）")
    ap.add_argument("--devices", action="store_true", help="只列出已登记设备")
    ap.add_argument("--device", default="", help="只推给指定 deviceId")
    ap.add_argument("--keep", type=int, default=DEFAULT_KEEP, help="每设备保留条数")
    ap.add_argument("--test", nargs="*", help="发送测试推送 [标题] [内容]")
    args = ap.parse_args()

    cfg = R.load_cfg()
    print("prefix = %s" % R.bridge_prefix(cfg))
    if args.devices or not args.test:
        devs = registered_devices(cfg)
        print("已登记设备 %d 台: %s" % (len(devs), devs))
        return 0

    title = args.test[0] if args.test else "中继测试"
    content = (args.test[1] if len(args.test) > 1
               else "P3 主动推送链路自检 %s" % time.strftime("%Y-%m-%d %H:%M:%S"))
    n = push(title, content, kind="notice", keep=args.keep,
             device_id=args.device or None, cfg=cfg)
    print("投递 %d 台" % n)
    return 0 if n else 1


if __name__ == "__main__":
    sys.exit(_cli())
