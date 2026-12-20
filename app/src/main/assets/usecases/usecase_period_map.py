# -*- coding: utf-8 -*-
"""四周期选股 usecase 映射的唯一事实源（PC 生产 / 回测 / exe 刷新 / APK 同口径）。

2026-12-20：quad_refresh.py 曾因手抄映射仍跑 short_term_period/mid_term_period，
而 usecase_screen.py 早已切到 wbo_short/mid/phase_long_{stake}，造成同一天
exe 四周期页与 PC 生产/APK 精选结果不一致。此类 bug 的根因是「两处各写一份周期表」，
因此统一到本文件：任何入口都调用 resolve_usecase()，不再自己写 PERIOD_USECASE。

口径（2026-12-20 定稿）：
  short  -> wbo_short                WBO 主战场（Wave+BB+OBV）
  mid    -> wbo_mid                  WBO 选股 + 中线持有规则（2026-12-20 A/B 胜出后切换）
  long   -> phase_long_{stake}       长线四相五层，stake 按大盘 regime 动态选
  fund   -> etf_five_condition       ETF/基金五条件（+ WBO 低位补充买点）

注意：short_term_period / mid_term_period 是 APK 工作台「并行版」仍在用的三态
usecase（公共研判由工作台播种一次），不是生产主链别名；不参与本表的周期解析，
也不需要从本表删除。
"""
from __future__ import annotations

PERIOD_USECASE = {
    "short": "wbo_short",
    "mid": "wbo_mid",
    "long": "phase_long_{stake}",
    "fund": "etf_five_condition",
}
PHASE_ONLY_PERIODS = frozenset({"long"})
STAKES = ("bullish", "oscillation", "bearish")
# 基金页调用 etf_five_condition 时仍按中线参数取自适应阈值（历史行为，勿改成 fund）
PERIOD_PARAM = {"fund": "mid"}
# usecase id → XML 文件名（仅 mid 走 USECASE_FILE 别名，其余同名）
ID_TO_FILE = {"mid": "mid_term"}


def stake_of(state_or_label) -> str:
    """把大盘状态/中文标签归一成三态 stake（小写 bullish/oscillation/bearish）。"""
    s = str(state_or_label or "").strip().lower()
    if "bull" in s or "强势" in s or "上涨" in s:
        return "bullish"
    if "bear" in s or "跌透" in s or "下跌" in s or "crash" in s or "crsh" in s:
        return "bearish"
    return "oscillation"


def resolve_usecase(period, stake=None) -> str:
    """按周期（和可选的大盘 stake）解析唯一 usecase id。"""
    key = str(period or "").strip().lower()
    template = PERIOD_USECASE.get(key, key)
    if key in PHASE_ONLY_PERIODS:
        if not stake:
            raise ValueError("长线必须提供 stake（bullish/oscillation/bearish）")
        return template.format(stake=stake_of(stake))
    return template


def usecase_file_of(uid) -> str:
    """usecase id 对应的 XML 文件名（对应 usecase_pipeline.USECASE_FILE 别名）。"""
    return ID_TO_FILE.get(uid, uid)


def period_param_of(period) -> str:
    """UseCaseRunner 的 period 参数（基金沿用中线参数）。"""
    key = str(period or "").strip().lower()
    return PERIOD_PARAM.get(key, key)


def all_usecase_ids() -> list:
    """全部可能的 usecase id（含三种长线变体），供自检/审计用。"""
    out = set()
    for key, template in PERIOD_USECASE.items():
        if key in PHASE_ONLY_PERIODS:
            out.update(template.format(stake=s) for s in STAKES)
        else:
            out.add(template)
    return sorted(out)


if __name__ == "__main__":
    import argparse
    import os
    import re

    ap = argparse.ArgumentParser(description="四周期 usecase 映射自检")
    ap.add_argument("--check", action="store_true", help="检查两个入口都引用本文件且没有本地副本")
    args = ap.parse_args()
    print("PERIOD_USECASE =", PERIOD_USECASE)
    print("all ids =", all_usecase_ids())
    if args.check:
        here = os.path.dirname(os.path.abspath(__file__))
        root = os.path.normpath(os.path.join(here, "..", "..", "..", "..", ".."))
        callers = [os.path.join(root, "AutoQuant", "usecase_screen.py"),
                   os.path.join(root, "smalltools", "workbench", "quad_refresh.py"),
                   os.path.join(root, "smalltools", "bt", "usecase_bt_accuracy.py")]
        bad = []
        for p in callers:
            txt = open(p, encoding="utf-8").read()
            if "usecase_period_map" not in txt:
                bad.append("%s 未引用 usecase_period_map" % p)
            if re.search(r"^\s*PERIOD_USECASE\s*=", txt, re.M):
                bad.append("%s 仍有本地 PERIOD_USECASE 副本" % p)
        # 映射指向的 XML 必须存在；已删老 usecase 不得复活
        for uid in all_usecase_ids():
            fname = usecase_file_of(uid) + "_usecase.xml"
            if not os.path.exists(os.path.join(here, fname)):
                bad.append("映射指向的 XML 不存在: %s" % fname)
        deleted = ("complete_closed_loop", "board_pos_gate", "control_identify", "fund_flow",
                   "inst_holding", "sector_ambush_hot", "sector_ambush_cyclical",
                   "screening", "closed_loop", "long_term_period")
        for uid in deleted:
            if os.path.exists(os.path.join(here, uid + "_usecase.xml")):
                bad.append("已删老 usecase 复活: %s_usecase.xml" % uid)
        # Kotlin 侧：长线四相路由 + 三态别名 + 基金页默认 usecase
        kt_dir = os.path.join(root, "app", "src", "main", "java", "com", "chin", "stockanalysis")
        loader = os.path.join(kt_dir, "strategy", "topology", "xml", "UseCaseLoader.kt")
        fund = os.path.join(kt_dir, "strategy", "trade", "FundQuantFragment.kt")
        kt = open(loader, encoding="utf-8").read()
        for needle in ('PHASE_ONLY_PERIODS = setOf("long")', 'phase_${period}_$stake',
                       '"short_term_period" to "short"', '"mid_term_period" to "mid"'):
            if needle not in kt:
                bad.append("APK UseCaseLoader 缺少: %s" % needle)
        if 'etf_five_condition' not in open(fund, encoding="utf-8").read():
            bad.append("APK 基金页默认 usecase 不是 etf_five_condition")
        if bad:
            raise SystemExit("映射自检失败：\n" + "\n".join(bad))
        print("三入口共用唯一映射；XML 齐备；APK 长线四相/基金页口径一致。")
