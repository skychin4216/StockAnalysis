# -*- coding: utf-8 -*-
"""长线价值链 A/B 重跑（新链 vs 旧链基线，2026-11-29）。

用途：价格事实源重建 + TTM 窗口 bug 修复后，重新验证
「长线价值链」相对「旧长线链（共享 C/D 相 + 无价值豁免）」是否仍然占优。

## 两组口径

| 组 | C/D 相 | 豁免 | 说明 |
|---|---|---|---|
| **新链** | `phase_c_score_long_pipeline.xml` / `phase_d_veto_long_pipeline.xml` | 开 | 闸门前移到 C 相首位、删无效节点、价值票豁免严选 |
| **旧链基线** | `phase_c_score_pipeline.xml` / `phase_d_veto_pipeline.xml` | 关（`PHASE_RELAX_VALUE=0`） | 还原改造前的长线链：闸门不在 C 相首、无价值豁免 |

实现方式：**内存 usecase dict**（2026-11-30 改，见下方「为什么不用改 XML」）。

## ⚠ 为什么不用「改 XML 再还原」（2026-11-30 改）

v1 用临时改写 `phase_long_*_usecase.xml` 的 C/D 引用来跑旧链，跑完 `shutil.copy2` 还原。
实测两个问题：
  ① **生产污染窗口**：A/B 要跑 5~10 分钟，期间守护进程（publish 每 10 分钟一轮）
     读到的长线链是**旧链** → 可能把旧链结果推给用户；进程被 kill 时 `finally`
     不执行，XML 永久停在旧链（2026-11-30 实际发生过一次，需手工恢复 3 个文件）。
  ② 与并行实跑互相污染（同轮实盘读到旧链，结论不可信）。

v2 改为**全程零生产文件改动**：旧链用**内存里的 usecase dict** 构造
（`run_chain(usecase=...)` 直接吃 dict，同 `_phase_chain_bt.state3_usecase` 的用法），
只把 C/D 相的 ref 指向共享文件，其余 steps/config 原样复制。
生产 XML 一个字节都不动，进程被 kill 也没有任何残留。

## 用法

    python smalltools/term/long_chain_ab.py --start 2021-01-01 --fwd 20,60
    python smalltools/term/long_chain_ab.py --out-tag 20261130
"""
from __future__ import print_function
import argparse
import datetime as dt
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "app", "src", "main", "assets", "usecases"))

USC = os.path.join(ROOT, "app", "src", "main", "assets", "usecases")
SHARED_C = "usecases/phase_c_score_pipeline.xml"
SHARED_D = "usecases/phase_d_veto_pipeline.xml"
LONG_C = "usecases/phase_c_score_long_pipeline.xml"
LONG_D = "usecases/phase_d_veto_long_pipeline.xml"


def _legacy_usecase(period, stake):
    """旧链基线的 usecase dict（内存构造，零生产文件改动）。

    做法：读生产 `phase_long_{stake}_usecase.xml` → 解析成 dict →
    把 C/D 相的 ref 换成**共享**文件 → 其余 steps / config 原样保留。
    这样旧链与新链的差异**只有 C/D 相拓扑 + 价值豁免**两项，其余完全同口径。
    """
    import xml.etree.ElementTree as ET
    fname = "phase_long_%s_usecase.xml" % stake
    path = os.path.join(USC, fname)
    root = ET.parse(path).getroot()
    steps = []
    for p in root.findall(".//steps/pipeline"):
        ref = p.get("ref")
        if ref == LONG_C:
            ref = SHARED_C
        elif ref == LONG_D:
            ref = SHARED_D
        steps.append((ref, p.get("if"), p.get("name", "")))
    cfg = {}
    for c in root.findall("config/param"):
        cfg[c.get("name")] = c.get("value")
    return {"id": "phase_%s_%s_legacybase" % (period, stake),
            "name": "旧长线链基线 %s %s" % (period, stake),
            "steps": steps, "config": cfg}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2021-01-01")
    ap.add_argument("--end", default=None)
    ap.add_argument("--fwd", default="20,60")
    ap.add_argument("--k", default="1,3,5")
    ap.add_argument("--recent", type=int, default=0,
                    help="只跑最近 N 个锚点（0=全部 36 个月锚点）")
    ap.add_argument("--picks-from", default="cand", choices=["cand", "orders"])
    ap.add_argument("--cand-node", default="n_vp")
    ap.add_argument("--out-tag", default=dt.date.today().strftime("%Y%m%d"))
    a = ap.parse_args()

    common = ["--period", "long",
              "--start", a.start, "--fwd", a.fwd, "--k", a.k,
              "--board", "main", "--picks-from", a.picks_from,
              "--cand-node", a.cand_node, "--only", "phase",
              "--recent", str(a.recent)]

    # 旧链基线：内存 usecase dict（生产 XML 不动）+ 关价值豁免
    os.environ["PHASE_RELAX_VALUE"] = "0"
    try:
        from phase import phase_chain_bt as B 
        B.PHASE_USECASE_FACTORY = _legacy_usecase
        out_old = os.path.join(ROOT, "data",
                               "_phase_chain_bt_long_oldbase_%s.json" % a.out_tag)
        argv = sys.argv
        sys.argv = ["_phase_chain_bt"] + common + ["--out", out_old]
        if a.end:
            sys.argv += ["--end", a.end]
        print("=== 旧链基线 → %s" % out_old)
        try:
            B.main()
        except SystemExit:
            pass
        finally:
            sys.argv = argv
    finally:
        os.environ["PHASE_RELAX_VALUE"] = "1"

    # 新链（生产链本体）
    from phase import phase_chain_bt as B 
    B.PHASE_USECASE_FACTORY = None
    out_new = os.path.join(ROOT, "data",
                           "_phase_chain_bt_long_value_gate_%s.json" % a.out_tag)
    argv = sys.argv
    sys.argv = ["_phase_chain_bt"] + common + ["--out", out_new]
    if a.end:
        sys.argv += ["--end", a.end]
    print("=== 新链 → %s" % out_new)
    try:
        B.main()
    except SystemExit:
        pass
    finally:
        sys.argv = argv

    _report(out_new, out_old, a.out_tag)


def _anchor_means(rows, k, n):
    """{asof: 该锚点 top-k 前向 n 日均值(%)}。

    注意：JSON 落盘后 dict key 是**字符串**（"1"/"3"/"5"），
    这里统一用 str(k)/str(n) 取值。
    """
    out = {}
    for r in rows or []:
        asof = str(r.get("asof") or "")
        if not asof:
            continue
        cell = ((r.get("phase") or {}).get(str(k)) or {}).get(str(n))
        if not cell:
            continue
        m = cell[0] if isinstance(cell, (list, tuple)) else None
        if m is None:
            continue
        out[asof] = float(m)
    return out


def _pooled_raw(rows, k, n):
    """把所有锚点的逐票前向收益摊平成一个池（算 PF 用）。"""
    vals = []
    for r in rows or []:
        raw = (r.get("phase_rets_raw") or {}).get(str(k)) or {}
        vals.extend([float(v) for v in (raw.get(str(n)) or [])])
    return vals


def _pf(vals):
    """盈亏比 PF = 盈利总和 / |亏损总和|。无亏损返回 None。"""
    if not vals:
        return None
    win = sum(v for v in vals if v > 0)
    lose = -sum(v for v in vals if v <= 0)
    if lose <= 0:
        return None
    return win / lose


def _paired_t(new_rows, old_rows, k, n, rows_a=None, rows_b=None):
    """逐锚点配对 t 检验：新链 top-k 前向 n 日均值 − 旧链同口径均值。

    返回 (t 值, 配对样本数, 正向锚点数, 负向锚点数)。
    样本 < 2 或方差为 0 时 t 返回 None。
    rows_a/rows_b 可传入**已过滤**的 rows（用于隔月子集口径）。
    """
    a = _anchor_means(rows_a if rows_a is not None else new_rows, k, n)
    b = _anchor_means(rows_b if rows_b is not None else old_rows, k, n)
    common = sorted(set(a) & set(b))
    diffs = [a[x] - b[x] for x in common]
    if len(diffs) < 2:
        return None, len(diffs), 0, 0
    m = sum(diffs) / len(diffs)
    var = sum((x - m) ** 2 for x in diffs) / (len(diffs) - 1)
    sd = var ** 0.5
    t = None if sd <= 0 else (m / (sd / (len(diffs) ** 0.5)))
    pos = sum(1 for d in diffs if d > 0)
    neg = sum(1 for d in diffs if d < 0)
    return t, len(diffs), pos, neg


def _step2_subset(rows):
    """隔月子集（每 2 个锚点取 1 个）——与 2026-11-29 那版「36 个月锚点」口径可比。"""
    return [r for i, r in enumerate(rows or []) if i % 2 == 0]


def _state_of(row):
    s = str(row.get("state") or "").upper()
    if s == "BULLISH":
        return "牛市"
    if s == "OSCILLATION":
        return "震荡市"
    return "熊市"


def _group_means(rows, k, n, grp):
    vals = []
    for r in rows or []:
        if _state_of(r) != grp:
            continue
        cell = ((r.get("phase") or {}).get(str(k)) or {}).get(str(n))
        if not cell or cell[0] is None:
            continue
        vals.append(float(cell[0]))
    if not vals:
        return None, 0
    return sum(vals) / len(vals), len(vals)


def _subset_mean_win(rows, k, n):
    """按给定 rows 子集算 (均值%, 胜率%, 样本数)。

    ⚠ 不能直接用 summary 里的聚合值 —— summary 是**全量锚点**的口径；
    隔月小节要的是**子集**口径，必须自己重算。
    """
    vals, wins = [], []
    for r in rows or []:
        cell = ((r.get("phase") or {}).get(str(k)) or {}).get(str(n))
        if not cell or cell[0] is None:
            continue
        vals.append(float(cell[0]))
        wins.append(float(cell[1]))
    if not vals:
        return None, None, 0
    return (sum(vals) / len(vals),
            sum(wins) / len(wins),
            len(vals))


def _report(out_new, out_old, tag):
    def load(p):
        try:
            with open(p, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}
    new = load(out_new)
    old = load(out_old)
    ns = new.get("summary") or {}
    os_ = old.get("summary") or {}
    nrows = new.get("rows") or []
    orows = old.get("rows") or []

    ks, fwds = [], []
    for key in sorted(ns):
        # key 形如 long_k1_fwd20
        parts = key.split("_")
        try:
            k = int(parts[-2][1:])
            f = int(parts[-1][3:])
        except (IndexError, ValueError):
            continue
        if k not in ks:
            ks.append(k)
        if f not in fwds:
            fwds.append(f)
    ks.sort()
    fwds.sort()
    if not ks:
        print("⚠ 无 summary 数据")
        return

    L = []
    L.append("# 长线价值链 A/B（%s）\n" % tag)
    L.append("- 生成时间：%s" % dt.datetime.now().strftime("%Y-%m-%d %H:%M"))
    L.append("- 新链输出：`%s`" % os.path.basename(out_new))
    L.append("- 旧链基线：`%s`" % os.path.basename(out_old))
    L.append("- 锚点数：新 %d / 旧 %d\n" % (len(nrows), len(orows)))

    L.append("## 主表（锚点等权）\n")
    L.append("| top-k | 前向 | 旧链 均值/胜率/样本 | 新链 均值/胜率/样本 | 均值差 | 配对 t | 正/负锚点 | 旧PF | 新PF |")
    L.append("|---:|---:|---|---|---:|---:|:---:|---:|---:|")
    tstat_rows = []
    for k in ks:
        for f in fwds:
            n = ns.get("long_k%d_fwd%d" % (k, f)) or {}
            o = os_.get("long_k%d_fwd%d" % (k, f)) or {}
            if not n.get("phase_n"):
                continue
            nm, nw = n.get("phase_mean"), n.get("phase_win")
            om, ow = o.get("phase_mean"), o.get("phase_win")
            if nm is None:
                continue
            dm = nm - om if om is not None else None
            t, npair, pos, neg = _paired_t(nrows, orows, k, f)
            n_pf = _pf(_pooled_raw(nrows, k, f))
            o_pf = _pf(_pooled_raw(orows, k, f))
            tstat_rows.append((k, f, t, npair))
            L.append("| %d | %d | %s | %s | %s | %s | %d/%d | %s | %s |" % (
                k, f,
                "%.2f%% / %.1f%% / %d" % (om, ow, o.get("phase_n") or 0)
                if om is not None else "—",
                "%.2f%% / %.1f%% / %d" % (nm, nw, n.get("phase_n") or 0),
                "%+.2fpp" % dm if dm is not None else "—",
                ("%+.2f" % t) if t is not None else "—",
                pos, neg,
                ("%.2f" % o_pf) if o_pf is not None else "—",
                ("%.2f" % n_pf) if n_pf is not None else "—"))

    # 市场状态分档（用户口径：牛/震荡/熊 必须分别统计）
    L.append("\n## 市场状态分档\n")
    L.append("| 状态 | top-k | 前向 | 旧链 均值(n) | 新链 均值(n) | 差 |")
    L.append("|---|---:|---:|---|---|---:|")
    for grp in ("牛市", "震荡市", "熊市"):
        for k in ks:
            for f in fwds:
                om, on = _group_means(orows, k, f, grp)
                nm, nn = _group_means(nrows, k, f, grp)
                if om is None and nm is None:
                    continue
                L.append("| %s | %d | %d | %s | %s | %s |" % (
                    grp, k, f,
                    ("%.2f%% (%d)" % (om, on)) if om is not None else "—",
                    ("%.2f%% (%d)" % (nm, nn)) if nm is not None else "—",
                    ("%+.2fpp" % (nm - om)) if (om is not None and nm is not None) else "—"))

    # 候选重合率（诊断：两链选的是不是同一批票）
    nmap = {r.get("asof"): r for r in nrows}
    L.append("\n## 候选重合率（新链 ∩ 旧链 / 旧链）\n")
    L.append("| 锚点 | 旧链候选 | 新链候选 | 重合 | 旧链票 | 新链票 |")
    L.append("|---|---:|---:|---:|---|---|")
    both = 0
    tot_a = tot_b = 0
    for r in orows:
        a = set(r.get("phase_codes") or [])
        nr = nmap.get(r.get("asof")) or {}
        b = set(nr.get("phase_codes") or [])
        if not a and not b:
            continue
        both += len(a & b)
        tot_a += len(a)
        tot_b += len(b)
        L.append("| %s | %d | %d | %d | %s | %s |" % (
            r.get("asof"), len(a), len(b), len(a & b),
            ",".join(sorted(a)) or "—", ",".join(sorted(b)) or "—"))
    L.append("\n合计：旧链候选 %d 只次 / 新链 %d 只次 / 重合 %d 只次（重合率 %.1f%%）。\n"
             % (tot_a, tot_b, both, (both * 100.0 / tot_a) if tot_a else 0.0))

    # 统计显著性汇总（双侧 t 检验，df = n-1）
    L.append("\n## 配对 t 检验汇总（df=n-1，双侧）\n")
    L.append("| top-k | 前向 | t 值 | 配对 n | 显著性 |")
    L.append("|---:|---:|---:|---:|:---|")
    sig_count = 0
    for k, f, t, npair in tstat_rows:
        if t is None:
            sig = "无法计算"
        elif abs(t) >= 2.68:
            sig = "**p<0.01**"
        elif abs(t) >= 2.03:
            sig = "p<0.05"
        elif abs(t) >= 1.70:
            sig = "p<0.10"
        else:
            sig = "不显著"
        if t is not None and abs(t) >= 2.03:
            sig_count += 1
        L.append("| %d | %d | %s | %d | %s |" % (
            k, f, ("%+.2f" % t) if t is not None else "—", npair, sig))
    L.append("\n达到 p<0.05 的格子：%d / %d\n" % (sig_count, len(tstat_rows)))

    # 隔月 36 锚点口径（与 2026-11-29 那版可比）
    sn, so = _step2_subset(nrows), _step2_subset(orows)
    L.append("## 隔月口径（每 2 个锚点取 1 个，与 2026-11-29 版「36 个月锚点」可比）\n")
    L.append("| top-k | 前向 | 旧链 均值/胜率 | 新链 均值/胜率 | 均值差 | 配对 t | 正/负 |")
    L.append("|---:|---:|---|---|---:|---:|:---:|")
    for k in ks:
        for f in fwds:
            om, ow, on = _subset_mean_win(so, k, f)
            nm, nw, nn = _subset_mean_win(sn, k, f)
            if nm is None and om is None:
                continue
            t, npair, pos, neg = _paired_t(nrows, orows, k, f, sn, so)
            L.append("| %d | %d | %s | %s | %s | %s | %d/%d |" % (
                k, f,
                "%.2f%% / %.1f%% / %d" % (om, ow, on) if om is not None else "—",
                "%.2f%% / %.1f%% / %d" % (nm, nw, nn) if nm is not None else "—",
                ("%+.2fpp" % (nm - om)) if (om is not None and nm is not None) else "—",
                ("%+.2f" % t) if t is not None else "—", pos, neg))
    L.append("\n> 注：主表用**全量锚点**（20 天窗口）；隔月表用**每 2 取 1**，与 11-29 版同口径。\n")

    rep = os.path.join(ROOT, "data", "_long_chain_ab_%s.md" % tag)
    with open(rep, "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    # 同时落一份结构化 JSON
    rep_json = os.path.join(ROOT, "data", "_long_chain_ab_%s.json" % tag)
    with open(rep_json, "w", encoding="utf-8") as f:
        json.dump({"new": out_new, "old": out_old,
                   "anchors_new": len(nrows), "anchors_old": len(orows),
                   "paired": [{"k": k, "fwd": f, "t": t, "n": n}
                              for k, f, t, n in tstat_rows]},
                  f, ensure_ascii=False, indent=1)
    print("\n".join(L))
    print("→ %s" % rep)
    print("→ %s" % rep_json)


if __name__ == "__main__":
    main()
