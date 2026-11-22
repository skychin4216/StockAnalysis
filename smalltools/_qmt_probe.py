# -*- coding: utf-8 -*-
"""QMT 共振策略链路自检（2026-11-20）：一分钟内确认策略是否真的在轮询消费订单。

原理（不依赖合法 token、不会真下单）：
  往 orders.json 写一条 meta.live=true 的虚拟单。策略 resonance_poll 若在跑：
   - 第一关 meta.live/token 非空 -> 通过
   - 第二关读 live_heartbeat.json，当前 live=false -> _append_fill 写 fills.json
     （BLOCKED: 三闸心跳关闭）
  所以：fills.json 在 60s 内出现 => 策略在轮询（链路通）；
        不出现 => 策略没在跑（run_time 未触发 / 未订阅）。
  任何 blocking 原因都写在 fills.json 里，不会调用 passorder，绝不真成交。
用法：python smalltools/_qmt_probe.py [--seconds 60] [--restore]
"""
from __future__ import print_function
import argparse, json, os, shutil, time, datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BR = os.path.join(ROOT, "data", "_qmt_bridge")
ORD = os.path.join(BR, "orders.json")
FILL = os.path.join(BR, "fills.json")
BAK = ORD + ".probe_bak"
PROBE_ID = "PROBE_%s" % int(time.time())


def write_probe():
    if os.path.isfile(FILL):
        os.rename(FILL, FILL + ".probe_prev_%d" % int(time.time()))
        print("已把旧 fills.json 改名备份")
    if not os.path.isfile(BAK):
        shutil.copyfile(ORD, BAK)
    else:
        shutil.copyfile(ORD, BAK)  # 每次覆盖备份为最新
    now = time.time()
    token = "%d|910900002205|StockAnalysisResonance|probe_fake_sig" % int(now)
    doc = {
        "updated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "meta": {"tag": "probe", "live": True, "token": token,
                 "max_order_amount": 1000},
        "orders": [{
            "id": PROBE_ID, "qmt_code": "600000.SH", "side": "buy",
            "qty": 100, "price": 10.0, "tag": "probe",
        }],
    }
    with open(ORD, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)
    print("已写探针单:", PROBE_ID, "-> orders.json")


def restore():
    if os.path.isfile(BAK):
        shutil.copyfile(BAK, ORD)
        print("已从备份恢复 orders.json")
    else:
        print("无备份可恢复")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=int, default=60)
    ap.add_argument("--restore", action="store_true", help="只恢复 orders.json，不发探针")
    a = ap.parse_args()
    if a.restore:
        restore(); return
    write_probe()
    deadline = time.time() + a.seconds
    print("等待 %ds，看 fills.json 是否出现 ..." % a.seconds)
    t0 = time.time()
    while time.time() < deadline:
        if os.path.isfile(FILL):
            time.sleep(0.5)
            s = open(FILL, encoding="utf-8", errors="ignore").read()
            print("=== fills.json 出现 (耗时 %.1fs) ===" % (time.time() - t0))
            print(s[-1200:])
            print(">>> 结论：QMT 策略在轮询消费订单（链路通）；被拦原因见上（心跳/验签）。")
            restore()
            return
        time.sleep(1)
    print("=== %ds 内 fills.json 未出现 ===" % a.seconds)
    print(">>> 结论：QMT 策略没有在轮询（run_time 未触发 / 策略未以正确模式运行 / 未订阅）。")
    print("    建议：确认 QMT 里策略以「实盘/交易」模式运行（非 simulation），且策略在运行列表。")
    restore()
    print("已恢复 orders.json（探针清理完毕）")


if __name__ == "__main__":
    main()
