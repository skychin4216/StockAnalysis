# -*- coding: utf-8 -*-
"""盘前「环境提示」段（2026-10-30）——只做提示，绝不进选股打分。

依据 docs/大盘环境与节日统计手册.md 的三项实测结论：
  §24 SSA/趋势强度：日线 |slope| 大 → 前向更强但方向是反向的（下行趋势段反而最强），
       所以这里只说「趋势段 / 震荡段」，不说「该加仓」。
  §27 红利/银行：全样本切换不占优、2026 占优、分年度极端分化（2014 -45.6%）
       → 只给「风格占优方向 + 仓位上限」提示，不给自动切换。
  §25 券商温度：与大盘只有同步相关（lag0 0.78，未来 ≤0.05），
       但「券商 ≥+3% → 成长短线胜率 57%」可用，且此时切银行最差（-1.14%/41%）。

本模块返回 part = {title, body, paths[]}，由 `_publish_candidates._morning_digest_pre9`
合并进 09:00 那一封邮件；不推送、不落库、不改任何候选分数。

用法： python smalltools/_env_hint.py    # 命令行预览
"""
import os
import sys
from datetime import date

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
BANK = ["sh601398", "sh601288", "sh600036", "sh601166", "sh601328"]
DIV = ["sh601088", "sh600900", "sh601857", "sh600028"]
SEC = ["sh600030", "sh601688", "sh601211", "sh512880"]
BENCH = "sh000001"
GROWTH = "sz399006"


def _closes(store, codes):
    """等权组合的收盘序列（按上证日历对齐，缺票当日跳过）。"""
    for c in codes:
        if c not in store:
            return None
    return None


def _ret_series(store, codes, cal):
    """组合日收益%（剔除 ±30% 脏数据跳变）。codes 可为单个代码字符串。"""
    if isinstance(codes, str):
        codes = [codes]
    out = {}
    for i in range(1, len(cal)):
        d0, d1 = cal[i - 1], cal[i]
        rs = []
        for c in codes:
            m = store.get(c) or {}
            a, b = m.get(d0), m.get(d1)
            if a and b:
                ca, cb = a.get("close") or 0, b.get("close") or 0
                if ca and cb:
                    r = cb / ca - 1
                    if -0.3 < r < 0.3:
                        rs.append(r)
        if rs:
            out[d1] = float(np.mean(rs)) * 100
    return out


def _cum(rets, dates):
    nav = 1.0
    for d in dates:
        r = rets.get(d)
        if r is not None:
            nav *= (1 + r / 100.0)
    return (nav - 1) * 100


def build(log=print):
    """构建环境提示 part；数据不足返回 None。"""
    try:
        sys.path.insert(0, HERE)
        from _kline_store import load_store
        store = load_store()

        db = {}
        for code, r in store.items():
            db[code] = {x["date"]: x for x in (r.get("snaps") or []) if x.get("close")}
        rec = store.get(BENCH) or {}
        snaps = sorted(rec.get("snaps") or [], key=lambda s: s.get("date", ""))
        if len(snaps) < 90:
            return None
        cal = [s["date"] for s in snaps]
        close = np.asarray([s["close"] for s in snaps], float)
        last_date = cal[-1]

        lines = ["🌐 环境提示 %s（仅提示，不参与打分）" % last_date]

        # ── ① 趋势段 / 震荡段（§24：只看强度与方向，不给加仓结论）──
        w = close[-60:]
        x = np.arange(len(w), dtype=float)
        slope = float(np.polyfit(x, np.log(w), 1)[0]) * 100          # %/日
        er = float(abs(w[-1] - w[0]) / (np.abs(np.diff(w)).sum() + 1e-12))
        ma20 = float(np.mean(close[-20:]))
        ma20_prev = float(np.mean(close[-25:-5]))
        below = close[-1] < ma20
        down_ma = ma20 < ma20_prev
        if abs(slope) >= 0.15:
            regime = "趋势段（%s，斜率 %+.2f%%/日）" % ("向上" if slope > 0 else "向下", slope)
        else:
            regime = "震荡段（斜率 %+.2f%%/日、ER %.2f）" % (slope, er)
        lines.append("· 趋势：上证收 %.2f，%sMA20(%.2f)，MA20 %s；%s"
                     % (close[-1], "低于" if below else "高于", ma20,
                        "下行" if down_ma else "上行/走平", regime))
        lines.append("  → 趋势向下时别满仓死拿；但§24 实测「下行趋势段」前向反而最强，"
                     "所以这里只作仓位纪律，不作方向预测。")

        # ── ② 风格：红利/银行 60 日相对强度（§27：只给方向 + 仓位上限）──
        d60 = cal[-61:] if len(cal) > 61 else cal
        bank = _ret_series(db, BANK, cal)
        div = _ret_series(db, DIV, cal)
        growth = _ret_series(db, GROWTH, cal)
        rb, rd, rg = _cum(bank, d60), _cum(div, d60), _cum(growth, d60)
        diff = max(rb, rd) - rg
        style = ("防御（红利/银行）占优 %.1fpp" % diff) if diff > 0 else \
                ("成长（创业板）占优 %.1fpp" % -diff)
        lines.append("· 风格：近 60 日 银行 %+.1f%% / 红利 %+.1f%% / 创业板 %+.1f%% → %s"
                     % (rb, rd, rg, style))
        lines.append("  → 若切红利：仓位≤1/3，且别指望反弹段（§23：跌透后 5 日红利 -1.10%/胜47%，"
                     "创业板 +1.02%/胜65%）；全样本「趋势确认后切红利」不占优（§27）。")

        # ── ③ 券商温度（§25：同日温度计，只看短线风格）──
        sec = _ret_series(db, SEC, cal)
        s_last = sec.get(cal[-1])
        if s_last is None:
            temp = "券商温度：数据缺失"
        elif s_last >= 3.0:
            temp = ("券商温度：**热**（昨日 %+.2f%%）→ 短线偏成长（§25：券商≥+3%% 后创业板 5 日 "
                    "+0.98%%/胜57%%）；此刻切银行最差（-1.14%%/胜41%%）" % s_last)
        elif s_last <= -3.0:
            temp = ("券商温度：**冷**（昨日 %+.2f%%）→ 上证 5 日约 0，别当反弹信号；"
                    "创业板弹性更好（+0.76%%/60%%）" % s_last)
        else:
            temp = "券商温度：中性（昨日 %+.2f%%，未触发 ±3%%）→ 无短线风格倾斜" % s_last
        lines.append("· " + temp)

        return dict(title="🌐 环境提示", body="\n".join(lines), paths=[])
    except Exception as e:  # noqa: BLE001
        log("环境提示构建失败（不阻塞）: %s" % e)
        return None


if __name__ == "__main__":
    p = build()
    print(p["body"] if p else "（无数据）")
