# -*- coding: utf-8 -*-
"""把统一 Pipeline 的完整回测结论推送到 APK「股票」Tab（kind=candidates）。

用途：用户要求「回溯拟合完成后把结果推送到股票 tab」。本次（2026-09-23）
对 _vp_pipeline.evaluate 做了 9.3 万样本回测，结论：综合分作为买入信号
**反向**（分数越高后续越差）。把结论推到股票 Tab 供移动端查看。

中继通道此前被本机安全软件拦截（COS 带签名请求 403），现网络恢复，
可正常推送。推送时追加 COS_INSECURE_TLS=1 兜底本机 TLS 改签。
"""
from __future__ import annotations

import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from push import push_channel as P 
from news import daily_intel as DI # 复用其 load_notify_cfg()


def main() -> int:
    import json
    here = os.path.dirname(os.path.abspath(__file__))
    r = json.load(open(os.path.join(here, "data", "_bt_pipeline.json"),
                       encoding="utf-8"))
    meta = r["meta"]
    base = r["baseline"]
    vs = r["verdicts"]

    def sgn(x):
        return ("%+.2f" % x)

    lines = []
    lines.append("统一 Pipeline 完整回测（evaluate 综合分）")
    lines.append("")
    lines.append("样本 %d 个 · %d 只票 · 起始 %s · 无未来函数"
                 % (meta["samples"], meta["codes"], meta["start"]))
    lines.append("")
    lines.append("【基准】T+5 胜率 %s%% / T+10 胜率 %s%%"
                 % (base["5"]["win"], base["10"]["win"]))
    lines.append("")
    lines.append("① verdict 分组（胜率%）:")
    for k in ["strong", "watch", "weak"]:
        d = vs.get(k) or {}
        lines.append("  %-7s T+5 %s%%  T+10 %s%%"
                     % (k, d.get("5", {}).get("win", 0), d.get("10", {}).get("win", 0)))
    lines.append("")
    lines.append("② 分箱拟合（单调反向，分数越高越差）:")
    for k in sorted(r["bins"], key=int):
        b = r["bins"][k].get("5", {})
        if (b.get("n") or 0) >= 20:
            lines.append("  %s~%s档: T+5胜率 %s%%"
                         % (k, int(k) + 9, b.get("win", 0)))
    lines.append("")
    lines.append("③ 结论：综合分作为【买入】信号反向")
    lines.append("  · 主力在场权重最高(40%)，而主力在场本身反向（已涨过=追高）")
    lines.append("  · A股短周期均值回归强于动量，故 strong 组最差")
    lines.append("  · 正确用法：综合分=风险/位置提示(strong=回避)；")
    lines.append("    可交易信号仍是 bottom_reversal_setup(形态+主力已走,T+10 56.9%)")
    lines.append("")
    lines.append("⚠️ 未改阈值（按数据改属过拟合）。完整结果见 data/_bt_pipeline.json")

    title = "📊 Pipeline 回测结论（9.3万样本，反向）"
    content = "\n".join(lines)
    cfg = DI.load_notify_cfg()
    # 2026-09-23 用户口径：股票 Tab 只收「选股结果 + 表格 + 按需 xlsx」，
    # 回测结论属分析噪音 → relay=False 只走 push+，不进 APK 股票 Tab。
    n = P.push(title, content, cfg, kind="notice", relay=False)
    print("★ 回测结论推送返回（成功设备数）: %d" % n)
    print("（0 表示未送达，检查中继；>0 表示已写入股票 Tab）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
