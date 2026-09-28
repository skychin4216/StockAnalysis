# -*- coding: utf-8 -*-
"""第3问实验：已知结果拟合(稳态) 修正 非已知拟合(递归walk-forward) 的机制验证。

两种回溯的区别：
  非已知拟合 = 只能用"截至 t"的信号拟合规则，再用于未来窗口（无未来泄漏）——
              smalltools/_walk_forward.py 的月度滚动即此；本脚本用递归窗口复现。
  已知拟合   = 用全部(含未来)历史拟合出的稳态规则 —— 稳定性更好但含前视。

修正机制（先验收缩）设计：
  稳态规则矩阵 θ*（全部历史格子拟合）= 每月的"先验中心"；
  月度滚动拟合 θ̂ 以 θ* 为初始化并在其小邻域搜索（先验收缩/邻域微调）。
  若递归 walk-forward 各阶段选出的 θ̂ 与稳态 θ* 高度一致 → 规则时间稳定，
  可以直接用稳态 θ* 初始化月度拟合，减少月度样本噪声造成的漂移。

运行：
  python _tier_wf_shrink.py
输出：阶段递归 OOS 表现 + 每阶段矩阵 vs 上一阶段漂移 → 判定修正机制是否可行。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import _fit_tier_matrix as ftm
import _fit_tier_proto as fp

ORDER = ["H", "M", "R1", "R2"]
STAGES = ["R1", "R2"]  # 样本外池（训练=该池之前的全部历史）


def main():
    pool = {nm: fp.load_pool(nm) for nm in ORDER}
    print("递归 walk-forward（每阶段只用该阶段以前的信号拟合，无泄漏）")
    print("=" * 100)
    prev_rules = None
    for i, oos_name in enumerate(STAGES):
        cut = ORDER.index(oos_name)
        train = []
        for nm in ORDER[:cut]:
            train += pool[nm]
        fitted, bl, cells = ftm.fit_matrix(train)
        rules = {k: (v[1], v[2], v[3]) for k, v in fitted.items()}
        oos = pool[oos_name]
        print("\n阶段%d: 训练=%s (%d笔) → 样本外 %s (%d笔)" %
              (i + 1, "+".join(ORDER[:cut]), len(train), oos_name, len(oos)))
        ftm.report(oos, {}, "baseline(现状)", False)
        ftm.report(oos, fitted, "递归拟合矩阵(无泄漏)", True)
        if prev_rules is not None:
            allk = set(rules) | set(prev_rules)
            drift = sum(1 for k in allk if rules.get(k) != prev_rules.get(k))
            print("  相对上一阶段矩阵漂移格数: %d / %d" % (drift, len(allk)))
            if drift == 0:
                print("  → 规则在时间上完全稳定（适合用历史稳态做先验中心）")
        prev_rules = rules
        if i == len(STAGES) - 1:
            print("\n递归末阶段矩阵（合法稳态 θ̂，可用于下一月）:")
            for k, v in sorted(rules.items(), key=lambda kv: str(kv[0])):
                print("  state=%-12s vol=%-3s → %3dd / tp%s / sl%+.0f" %
                      (k[0] or "?", k[1], v[0], "无" if v[1] == 0 else "+%.0f" % v[1], v[2]))
    # 全样本已知拟合（含未来，仅供对比漂移；实盘不可直接使用）
    full_t = []
    for nm in ORDER:
        full_t += pool[nm]
    fitted_full, _, _ = ftm.fit_matrix(full_t)
    full_rules = {k: (v[1], v[2], v[3]) for k, v in fitted_full.items()}
    allk = set(full_rules) | set(prev_rules)
    drift = sum(1 for k in allk if full_rules.get(k) != prev_rules.get(k))
    print("\n对比: 全样本已知拟合(含未来) vs 递归末阶段(无泄漏)")
    print("  矩阵漂移格数: %d / %d" % (drift, len(allk)))
    if drift == 0:
        print("  → 已知拟合与无泄漏拟合规则一致：前视影响极小，规则本身是历史结构。")
        print("  → 落地建议：每月以该稳态矩阵初始化，邻域微调即可，无需担心前视污染参数。")
    else:
        print("  → 差异格如上，需逐个审视：稳态值仅作为月度拟合的初始化中心。")


if __name__ == "__main__":
    main()
