# -*- coding: utf-8 -*-
"""板块位置闸（2026-11-08，用户口径「砍掉就砍掉」）。

## 为什么
`docs/大盘环境与节日统计手册.md` §56.3 实测（120 交易日 × 496 板块）：
  · 板块指数处 120 日区间**上半部**（pos120 > 0.50）的板块，fwd20 均值 −3.74 ~ −9.74%、
    **亏损率 70~87%**；fwd5 也有 70%。
  · 只有 `pos120 ≤ 0.20` 且 5 日资金强的一格是正的（fwd20 +1.62% / 胜率 57.8%）。
所以「板块位置」是唯一过及格线的**反向指标**，直接当硬闸用。

## 数据
`data/_board_pos_map.json`（`_sector_flow_strength.py --export` 产出）：
    codes{code: {boards, pos_min, pos_max, best_board, mark, a5, a5_rank, keep, keep_strict}}
    threshold{max_pos, ambush_pos, strong_rank}
判定用 **`keep`**（宽松口径：至少一个所属板块不在上半部）。缺失映射的票**放行**
（不因数据缺失误杀）。

## 用法
模块内：

    import _board_pos_gate as BPG
    kept, note = BPG.apply(scored, mode="veto")     # scored = [(code, score), ...]

env `BOARD_POS_GATE`：`report`（默认，只记录命中量）/ `bonus`（分数 **+** 独立因子分，不删票）/
`coef`（分数×系数，旧口径，保留对照）/ `veto`（硬砍，仅对照）/ `off`。

★2026-11-08 用户定稿：**「在个股排序上乘一个窄幅系数，本身不是有效手段」** →
  选股链继续 `mode=report`，不切 coef；要真用板块位置，正解是
  ① 把 pos120 当**独立因子**做加减分（bonus 模式，低位 +8 / 中位 −4 / 高位 −12），
  ② 板块层做「轮次闸门」（整轮判断哪些板块不碰，见 `_phase_core.gate_of`）。
  股池（APK 备选池）开关打开时直接**筛掉高位**（pos120>0.50），见 `filter_high()`。
coef 三档（旧口径）：低位(≤0.20) ×1.00 / 中位(≤0.50) ×0.85 / 高位(>0.50) ×0.70 —— 只改排序不删票
（用户 2026-11-08 口径：硬闸在 d5_gate / 趋势拦截上多次误杀好票，这里不做硬剔）。
CLI：

    python _board_pos_gate.py --codes sh600141,sz300308
    python _board_pos_gate.py --report
"""
from __future__ import annotations

import json
import os
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DATA = os.path.join(ROOT, "data")
MAP = os.path.join(DATA, "_board_pos_map.json")

MAX_POS = 0.50
AMBUSH_POS = 0.20       # 埋伏/低位档上限（与 _sector_flow_strength 同阈）
_CTX = {"mtime": 0.0, "map": {}}


def load_map(force=False):
    """mtime 缓存读取个股映射；文件缺失返回 {}（调用方按「放行」处理）。"""
    try:
        mt = os.path.getmtime(MAP)
    except OSError:
        _CTX["map"] = {}
        _CTX["mtime"] = 0.0
        return {}
    if not force and _CTX["map"] and mt == _CTX["mtime"]:
        return _CTX["map"]
    try:
        with open(MAP, encoding="utf-8") as f:
            m = json.load(f)
    except Exception:                    # noqa: BLE001
        return {}
    _CTX["map"] = m
    _CTX["mtime"] = mt
    return m


def prefixed(code):
    """裸码 → 带市场前缀（与 board_index / kline_store 一致）。"""
    c = str(code or "").strip().lower()
    if not c:
        return ""
    if c[:2] in ("sh", "sz", "bj"):
        return c
    if c.startswith(("6", "9")):
        return "sh" + c
    if c.startswith(("4", "8")):
        return "bj" + c
    return "sz" + c


def judge(code, m=None):
    """单票判定 → dict(keep, pos, boards, mark, reason)；无映射返回 keep=True。"""
    m = m if m is not None else load_map()
    codes = (m or {}).get("codes") or {}
    if not codes:
        return {"keep": True, "pos": None, "boards": [], "mark": "",
                "reason": "无映射数据（放行）"}
    p = prefixed(code)
    ent = codes.get(p) or codes.get(str(code))
    if not ent:
        return {"keep": True, "pos": None, "boards": [], "mark": "",
                "reason": "不在映射表（放行）"}
    # 用户 2026-11-08 口径「pos120>0.5 砍掉就砍掉」→ 默认用**严格**口径：
    # 只要有一个所属板块在 120 日区间上半部就剔除（keep_strict）。
    # 宽松口径（keep，至少一个板块在下半部）可通过 STRICT=0 切回。
    strict = os.environ.get("BOARD_POS_STRICT", "1").strip().lower() not in (
        "0", "off", "false", "no")
    if strict:
        keep = bool(ent.get("keep_strict", ent.get("keep", True)))
        pos = ent.get("pos_max")
        worst = ent.get("boards") or []
        why = "最高板块位置 %.2f" % (pos if pos is not None else -1)
    else:
        keep = bool(ent.get("keep", True))
        pos = ent.get("pos_min")
        worst = ent.get("boards") or []
        why = "最低板块位置 %.2f" % (pos if pos is not None else -1)
    return {
        "keep": keep,
        "pos": pos,
        "pos_min": ent.get("pos_min"),
        "pos_max": ent.get("pos_max"),
        "boards": worst,
        "mark": ent.get("mark") or "",
        "reason": ("%s（%s）%s" % (
            ent.get("best_board") or "/", why, "" if keep else " → 上半部，剔除")),
    }


def _code_of(item):
    """从 scored 元素里取代码（兼容 tuple/list/dict/str）。"""
    if isinstance(item, str):
        return item
    if isinstance(item, dict):
        return str(item.get("code") or item.get("secid") or item.get("stock_code") or "")
    if isinstance(item, (list, tuple)) and item:
        return str(item[0] or "")
    return ""


# ──────────────────────────────────────────────────────────────────────────
# coef 模式（2026-11-08 用户口径）：**不做硬剔，只改排序**
#   「pos120>0.5 档在下跌市里 fwd20 亏损率 70~83%，但它同时也把整轮候选砍掉一半；
#     项目历史上硬闸（d5_gate / 趋势拦截）多次误杀好票。」
#   所以三档系数：低位(≤ambush_pos) 1.00 / 中位(≤max_pos) 0.85 / 高位(>max_pos) 0.70。
#   上线节奏：先 report 跑几天看命中量，再切 coef；veto 保留作对照。
# ──────────────────────────────────────────────────────────────────────────
COEF_LOW = 1.00
COEF_MID = 0.85
COEF_HIGH = 0.70


def coef_of(pos):
    """板块位置档位系数（None=无映射 → 1.0 放行，不误伤）。"""
    try:
        p = float(pos)
    except (TypeError, ValueError):
        return COEF_LOW
    if p <= AMBUSH_POS:
        return COEF_LOW
    if p <= MAX_POS:
        return COEF_MID
    return COEF_HIGH


def band_of(pos):
    """档位名（低/中/高），给 UI/推送用。"""
    try:
        p = float(pos)
    except (TypeError, ValueError):
        return "无数据"
    if p <= AMBUSH_POS:
        return "低位"
    if p <= MAX_POS:
        return "中位"
    return "高位"


# ──────────────────────────────────────────────────────────────────────────
# 独立因子加减分（2026-11-08 用户定稿，推荐口径；coef 只留作对照）
#   「在个股排序上乘一个窄幅系数，本身不是有效手段」—— ×0.85/×0.70 只有
#   当所有候选分数接近时才起作用，分数拉开就压不住高位票。
#   改成加减分：口径可解释（低位 +8 分 / 高位 −12 分）、可单独开关、可单独调。
# 分值量纲 = 选股打分（0~100 的 ratio 分），可用 env BOARD_POS_BONUS="8,-4,-12" 覆盖。
# ──────────────────────────────────────────────────────────────────────────
BONUS_LOW = 8.0
BONUS_MID = -4.0
BONUS_HIGH = -12.0


def _bonus_cfg():
    """读 env BOARD_POS_BONUS（形如 "8,-4,-12"）；解析失败回退默认三档。"""
    raw = (os.environ.get("BOARD_POS_BONUS") or "").strip()
    if not raw:
        return BONUS_LOW, BONUS_MID, BONUS_HIGH
    try:
        lo, mid, hi = [float(x) for x in raw.split(",")]
        return lo, mid, hi
    except Exception:                    # noqa: BLE001
        return BONUS_LOW, BONUS_MID, BONUS_HIGH


def bonus_of(pos):
    """板块位置的独立因子分（None=无映射 → 0.0，不加不减，绝不误伤）。"""
    try:
        p = float(pos)
    except (TypeError, ValueError):
        return 0.0
    lo, mid, hi = _bonus_cfg()
    if p <= AMBUSH_POS:
        return lo
    if p <= MAX_POS:
        return mid
    return hi


def filter_high(codes):
    """股池硬筛：剔除 pos120 > MAX_POS（高位）的票；无映射放行。

    用途 = APK「备选池 / 因子」这类**股池展示**（用户 2026-11-08 口径：
    「板块位置打开之后筛选掉 pos120」）。选股链不走这里（仍 report）。
    返回 (kept, dropped) 两个列表。
    """
    kept, dropped = [], []
    m = load_map()
    for c in (codes or []):
        j = judge(c, m)
        pos = j.get("pos")
        if pos is None or pos <= MAX_POS:
            kept.append(c)
        else:
            dropped.append(c)
    return kept, dropped


def _set_score(item, new_score):
    """把 scored 元素的分数换成 new_score（tuple/list 换第 2 位，dict 换 score 键）。"""
    if isinstance(item, dict):
        d = dict(item)
        d["score"] = new_score
        d["board_pos_coef"] = round(new_score / max(1e-9, float(item.get("score") or 1.0)), 4)
        return d
    if isinstance(item, (list, tuple)) and len(item) >= 2:
        seq = list(item)
        seq[1] = new_score
        return tuple(seq)
    return item


def _apply_coef(rows, m):
    """返回 (new_rows, note)。分数 × 档位系数，**不删任何票**。"""
    codes = (m or {}).get("codes") or {}
    out, n_mid, n_high, no_map = [], 0, 0, 0
    for it in rows:
        c = _code_of(it)
        if not c:
            out.append(it)
            continue
        j = judge(c, m)
        pos = j.get("pos")
        if pos is None:
            no_map += 1
            out.append(it)
            continue
        k = coef_of(pos)
        if k == COEF_HIGH:
            n_high += 1
        elif k == COEF_MID:
            n_mid += 1
        if isinstance(it, (list, tuple)) and len(it) >= 2:
            out.append(_set_score(it, float(it[1] or 0.0) * k))
        elif isinstance(it, dict) and it.get("score") is not None:
            out.append(_set_score(it, float(it["score"] or 0.0) * k))
        else:
            out.append(it)
    out.sort(key=lambda x: -(float(x[1]) if isinstance(x, (list, tuple)) and len(x) > 1
                             else float((x or {}).get("score") or 0) if isinstance(x, dict) else 0.0))
    note = ("加权（不删票）中位×%.2f %d 只 / 高位×%.2f %d 只 / 无映射 %d 只"
            % (COEF_MID, n_mid, COEF_HIGH, n_high, no_map))
    return out, note


def _apply_bonus(rows, m):
    """返回 (new_rows, note)：分数 **+** 独立因子分（低位加分 / 高位减分），不删任何票。"""
    codes = (m or {}).get("codes") or {}
    lo, mid, hi = _bonus_cfg()
    out, n_low, n_mid, n_high, no_map = [], 0, 0, 0, 0
    for it in rows:
        c = _code_of(it)
        if not c:
            out.append(it)
            continue
        j = judge(c, m)
        pos = j.get("pos")
        if pos is None:
            no_map += 1
            out.append(it)
            continue
        b = bonus_of(pos)
        if b == lo:
            n_low += 1
        elif b == mid:
            n_mid += 1
        elif b == hi:
            n_high += 1
        if isinstance(it, (list, tuple)) and len(it) >= 2:
            out.append(_set_score(it, float(it[1] or 0.0) + b))
        elif isinstance(it, dict) and it.get("score") is not None:
            out.append(_set_score(it, float(it["score"] or 0.0) + b))
        else:
            out.append(it)
    out.sort(key=lambda x: -(float(x[1]) if isinstance(x, (list, tuple)) and len(x) > 1
                             else float((x or {}).get("score") or 0) if isinstance(x, dict) else 0.0))
    note = ("加减分（不删票）低位%+.0f %d 只 / 中位%+.0f %d 只 / 高位%+.0f %d 只 / 无映射 %d 只"
            % (lo, n_low, mid, n_mid, hi, n_high, no_map))
    return out, note


def apply(scored, mode="veto", m=None):
    """过滤/加权 scored。返回 (kept, note)。

    mode:
      bonus   分数 **+** 独立因子分（低 +8 / 中 −4 / 高 −12），**不删票**，重排后返回（推荐）
      coef    分数 × 档位系数（低 1.00 / 中 0.85 / 高 0.70），旧口径，保留对照
      report  只统计不改变（kept 与输入相同；统计按 bonus 口径）
      veto    硬剔（只保留通过；仅对照，会砍掉半轮候选）
      off     原样返回
    """
    rows = list(scored or [])
    m = m if m is not None else load_map()
    if mode == "off":
        return rows, ""
    if not m:
        return rows, "无 _board_pos_map.json（跳过，全部放行）"
    if mode in ("bonus", "coef", "report"):
        out, note = (_apply_coef if mode == "coef" else _apply_bonus)(rows, m)
        # report：只把「低/中/高位命中量」记下来，输出原样透传（选股链默认口径）
        return (rows, "[report] " + note) if mode == "report" else (out, note)
    kept, dropped, no_map = [], [], 0
    for it in rows:
        c = _code_of(it)
        if not c:
            kept.append(it)
            continue
        j = judge(c, m)
        if j["pos"] is None:
            no_map += 1
            kept.append(it)
            continue
        if j["keep"]:
            kept.append(it)
        else:
            dropped.append("%s(%s %.2f)" % (c, j["boards"][0] if j["boards"] else "/", j["pos"]))
    note = "放行 %d / 剔除 %d（上半部）/ 无映射 %d" % (len(kept), len(dropped), no_map)
    if dropped:
        note += "：剔 " + "、".join(dropped[:8]) + ("…" if len(dropped) > 8 else "")
    if mode == "report":
        return rows, "[report] " + note
    return kept, note


def filter_codes(codes, mode="veto", m=None):
    """代码列表版（给 ETF/高息/抄底这类只有 code 的场景）。"""
    rows = [(c, 0.0) for c in (codes or [])]
    kept, note = apply(rows, mode=mode, m=m)
    return [c for c, _s in kept], note


def summary(m=None):
    """当日概览（给 UI/推送用）：三档只数、埋伏板块、回避板块。"""
    m = m if m is not None else load_map()
    codes = (m or {}).get("codes") or {}
    if not codes:
        return {}
    keep = sum(1 for v in codes.values() if v.get("keep"))
    n_low = n_mid = n_high = 0
    for v in codes.values():
        b = band_of(v.get("pos_max"))
        if b == "低位":
            n_low += 1
        elif b == "中位":
            n_mid += 1
        elif b == "高位":
            n_high += 1
    return {
        "asof": m.get("asof"),
        "generated": m.get("generated"),
        "threshold": m.get("threshold") or {"max_pos": MAX_POS, "ambush_pos": AMBUSH_POS},
        "n_codes": len(codes),
        "n_keep": keep,
        "n_drop": len(codes) - keep,
        "n_low": n_low, "n_mid": n_mid, "n_high": n_high,
        "coef_mid": COEF_MID, "coef_high": COEF_HIGH,
        "ambush_boards": m.get("ambush_boards") or [],
        "avoid_boards": m.get("avoid_boards") or [],
    }


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--codes", help="逗号分隔代码")
    ap.add_argument("--report", action="store_true", help="打印当日概览")
    ap.add_argument("--refresh", action="store_true", help="强制重读映射")
    a = ap.parse_args()
    m = load_map(force=a.refresh)
    if not m:
        print("无 data/_board_pos_map.json —— 先跑 _sector_flow_strength.py --export")
        return
    if a.report or not a.codes:
        s = summary(m)
        print("板块位置闸 asof %s（映射 %d 只）" % (s["asof"], s["n_codes"]))
        _lo, _mid, _hi = _bonus_cfg()
        print("  三档（bonus 口径，不删票）：低位%+.0f %d 只 / 中位%+.0f %d 只 / 高位%+.0f %d 只"
              % (_lo, s.get("n_low", 0), _mid, s.get("n_mid", 0),
                 _hi, s.get("n_high", 0)))
        print("  对照（coef 旧口径）：低位×%.2f / 中位×%.2f / 高位×%.2f"
              % (COEF_LOW, COEF_MID, COEF_HIGH))
        print("  若按 veto 硬剔：通过 %d / 剔除 %d" % (s["n_keep"], s["n_drop"]))
        print("阈值 max_pos=%.2f ambush_pos=%.2f" % (
            s["threshold"].get("max_pos") or MAX_POS,
            s["threshold"].get("ambush_pos") or AMBUSH_POS))
        if s["ambush_boards"]:
            print("⤒ 埋伏板块：%s" % "、".join(s["ambush_boards"][:12]))
        if s["avoid_boards"]:
            print("⊘ 回避板块：%s" % "、".join(s["avoid_boards"][:12]))
        return
    for c in [x.strip() for x in a.codes.split(",") if x.strip()]:
        j = judge(c, m)
        print("%-10s %s 位置%s 板块%s %s" % (
            c, "✓放行" if j["keep"] else "✗剔除",
            ("%.2f" % j["pos"]) if j["pos"] is not None else "—",
            "/".join(j["boards"][:3]) or "—", j["mark"]))


if __name__ == "__main__":
    main()
