# -*- coding: utf-8 -*-
"""龙头识别 v2.5 增量：题材周期年龄 AGE + 中/大周期升级判定（2026-12-03 接入）。

来源：`E:/Android/refer_docs/v2.5算法与回测/龙头识别算法_v2.5_新增章节.md`
（同目录 `algo_v25.py` 是参考实现，本文件按其口径移植到本仓日线数据）。

**只接有证据的部分**（报告 §6）：
  ✅ AGE + 四档仓位系数（超期区 5/5 全亏，LIFE_h 40~75 不敏感）
  ✅ 中/大周期升级与降级通道（消融 −1.40pp，最有效组件）
  ✅ 真实交易日历（用 trade/trade_calendar，不用自然日）
  ⚠️ CAT / TIM 默认关闭（共线/幅度是猜的）
  ❌ DIV / SEAT / IDX10 不接（本轮无证据）

AGE = 题材存续交易日数 / LIFE_h
LIFE_h 初值：A 产业趋势 120 / B 借壳重组 45 / C 情绪龙头 60 / D 政策脉冲 25
AGE 仓位系数：<0.5 → 1.0；0.5~0.8 → 0.7；0.8~1.0 → 0.4；>1.0 → 0.2
H_eff = H × (1.2 − 0.4×clip(AGE,0,1.2))
升级（满足 2/3）：存续>40日且龙头未换 / ≥2只大二波 / H 由<0.5 回升>0.7 → LIFE 60→120（AGE 减半）

用法：
    from leader.leader_age import age_of, age_coef, h_effective, upgrade_check, theme_start
    python smalltools/leader/leader_age.py --code sh600141        # 打印单票 AGE
"""
import argparse
import os
import sys

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
sys.path.insert(0, ROOT)

LIFE_H = {'A': 120, 'B': 45, 'C': 60, 'D': 25}
AGE_BAND = [(0.5, 1.0), (0.8, 0.7), (1.0, 0.4)]
AGE_FLOOR = 0.2
H_EFF_BASE, H_EFF_K = 1.2, 0.4
UPGRADE_NEED = 2
UPGRADE_DAYS = 40

_CAL = None


def _calendar():
    """交易日历（复用 trade_calendar 的缓存；失败退化为工作日估算）。"""
    global _CAL
    if _CAL is None:
        try:
            from trade import trade_calendar as tc
            _CAL = sorted(tc._load().get("days") or [])
        except Exception:
            _CAL = []
    return _CAL


def clip(x, lo, hi):
    return max(lo, min(hi, x))


def trading_days_between(d0, d1):
    """(d0, d1] 的真实交易日数；日历不可用时按 5/7 估算。"""
    if not d0 or not d1 or d1 <= d0:
        return 0
    cal = _calendar()
    a, b = str(d0)[:10], str(d1)[:10]
    if cal:
        return sum(1 for x in cal if a < x <= b)
    import datetime as dt
    try:
        days = (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days
    except ValueError:
        return 0
    return max(int(days * 5 / 7.0), 0)


def age_of(start_date, cur_date, ttype='C', upgraded=False):
    """AGE = 交易日数 / LIFE_h；升级后 LIFE_h 翻倍（AGE 自动减半）。"""
    life = LIFE_H.get(str(ttype).upper(), 60)
    if upgraded:
        life = life * 2
    if not life:
        return 0.0
    return trading_days_between(start_date, cur_date) / float(life)


def age_coef(age):
    """四档仓位系数。"""
    for hi, coef in AGE_BAND:
        if age <= hi:
            return coef
    return AGE_FLOOR


def age_state(age):
    if age < 0.5:
        return '青春期'
    if age < 0.8:
        return '成熟期'
    if age <= 1.0:
        return '末期'
    return '超期'


def h_effective(H, age):
    """有效叙事强度：AGE=0 放大 1.2，AGE=1 打 8 折（H 归零仍是一票否决）。"""
    return float(H) * (H_EFF_BASE - H_EFF_K * clip(age, 0, 1.2))


def upgrade_check(days_alive, leader_changed, big2_count, H_now, H_was):
    """满足 2/3 升级为大周期。返回 (是否升级, 满足条数)。"""
    ok = [days_alive > UPGRADE_DAYS and not leader_changed,
          big2_count >= 2,
          (H_was < 0.5 and H_now > 0.7)]
    hit = sum(1 for x in ok if x)
    return hit >= UPGRADE_NEED, hit


def theme_start(snaps, code="", lookback=250):
    """题材启动日 = 窗口内首根「前 20 日无涨停」的涨停日（v2.5 §1.2 START）。"""
    from leader import leader_score as LS
    win = list(snaps or [])[-lookback:]
    start = ""
    for i in range(20, len(win)):
        prev = float(win[i - 1].get("close") or 0)
        if prev <= 0:
            continue
        if not LS._is_limit(win[i], prev, code):
            continue
        prior = False
        for j in range(i - 20, i):
            p0 = float(win[j - 1].get("close") or 0)
            if p0 > 0 and LS._is_limit(win[j], p0, code):
                prior = True
                break
        if not prior:
            start = str(win[i].get("date") or "")[:10]
    return start


def evaluate(snaps, start_date="", ttype='C', upgraded=False, H=0.5):
    """给定日线与启动日，返回 AGE 相关读数（供推送/页面展示）。"""
    snaps = list(snaps or [])
    if not snaps:
        return {}
    cur = str(snaps[-1].get("date") or "")[:10]
    if not start_date:
        start_date = theme_start(snaps)
    age = age_of(start_date, cur, ttype, upgraded) if start_date else 0.0
    return {
        "age": round(age, 3),
        "age_state": age_state(age) if start_date else '无题材',
        "age_coef": age_coef(age) if start_date else 1.0,
        "life_h": LIFE_H.get(str(ttype).upper(), 60) * (2 if upgraded else 1),
        "start": start_date,
        "days_alive": trading_days_between(start_date, cur) if start_date else 0,
        "h_eff": round(h_effective(H, age), 3),
        "upgraded": bool(upgraded),
    }


def main():
    ap = argparse.ArgumentParser(description="v2.5 AGE 题材周期年龄")
    ap.add_argument("--code", required=True, help="如 sh600141")
    ap.add_argument("--type", default="C", help="题材类型 A/B/C/D")
    ap.add_argument("--upgraded", action="store_true", help="已升级为大周期（LIFE 翻倍）")
    a = ap.parse_args()
    from kline import kline_store as K
    store = K.load_store_sanitized() if hasattr(K, "load_store_sanitized") else K.load_store()
    ent = store.get(a.code) or {}
    snaps = ent.get("snaps") or []
    r = evaluate(snaps, ttype=a.type, upgraded=a.upgraded)
    print("%s %s -> %s" % (a.code, ent.get("name", ""), r))


if __name__ == "__main__":
    main()
