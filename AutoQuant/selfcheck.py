# -*- coding: utf-8 -*-
"""AutoQuant 功能自检（离线，无网络、无下单）

比 ui_smoke.py 更进一步：不只验证「Tab 能不能构造」，而是**直接调算法函数做断言**，
并把「exe/smalltools ↔ APK」的关键常量做一次跨端比对，把不同步问题当成测试失败项暴露出来。

用法：
  python selfcheck.py                # 跑全部
  python selfcheck.py --strict       # 跨端不一致也算失败（默认只警告）
  python selfcheck.py --json out.json
  python selfcheck.py --only p_dynsell,t_range

退出码：0 = 无 FAIL；1 = 有 FAIL。
"""
import argparse
import json
import os
import re
import sys
import tempfile
import traceback

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.abspath(__file__))           # AutoQuant/
REPO = os.path.dirname(ROOT)                                # 仓库根
SMALL = os.path.join(REPO, "smalltools")
KT = os.path.join(REPO, "app", "src", "main", "java", "com", "chin", "stockanalysis")
ASSETS = os.path.join(REPO, "app", "src", "main", "assets")
for p in (ROOT, SMALL):
    if p not in sys.path:
        sys.path.insert(0, p)

RESULTS = []   # (name, status, detail)  status: PASS / FAIL / DRIFT / SKIP


def rec(name, ok, detail="", drift=False):
    if ok is None:
        RESULTS.append((name, "SKIP", detail))
    elif ok:
        RESULTS.append((name, "PASS", detail))
    else:
        RESULTS.append((name, ("DRIFT" if drift else "FAIL"), detail))


def _read(path):
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def _synth(n=40, base=10.0):
    rows = []
    for i in range(n):
        c = base + (i % 7) * 0.05
        rows.append({"date": "2026-09-%02d" % (i % 28 + 1), "open": c,
                     "high": c * 1.03, "low": c * 0.97, "close": c,
                     "volume": 100000 + i * 10})
    return rows


# ── 1) exe/smalltools 核心算法不变量 ─────────────────────────────────
def t_dynamic_sell():
    import _dynamic_sell as DS
    for period in ("SHORT", "MID", "LONG"):
        for severe in (False, True):
            plan = DS.build_plan(10.0, period=period, day=0, lots=3,
                                 mkt_open_chg=-1.6 if severe else 0.0,
                                 sector_open_chg=-2.0 if severe else 0.0,
                                 bad_news=severe)
            tiers = plan.get("tiers") or []
            if not tiers:
                raise AssertionError("%s severe=%s 无档位" % (period, severe))
            frac = sum(t.get("qty_frac") or 0 for t in tiers)
            if frac > 1.0001:
                raise AssertionError("%s severe=%s 档位占比合计 %.2f >1" % (period, severe, frac))
            for t in tiers:
                px = t.get("price") or 0
                if px <= 0:
                    raise AssertionError("%s severe=%s 档位价格<=0: %s" % (period, severe, t))
                if t.get("kind") == "stop" and px >= 10.0:
                    raise AssertionError("止损档价格 %.3f >= 成本 10.0" % px)
                if t.get("kind") == "tp" and px <= 10.0:
                    raise AssertionError("止盈档价格 %.3f <= 成本 10.0" % px)
                if not t.get("slot"):
                    raise AssertionError("档位缺时段 slot: %s" % t)
    rec("p_dynsell", True, "4 档位/三段位不变量通过（价格方向、占比、时段齐全）")


def t_t_range():
    import _t_range as TR
    snaps = _synth(40)
    rng = TR.predict_range(snaps)
    lo, hi = rng.get("pred_low"), rng.get("pred_high")
    if not (lo and hi and lo < hi):
        raise AssertionError("预测区间非法: %s" % rng)
    t = TR.tiers(rng, 3)
    buy, sell = t.get("buy_tiers") or [], t.get("sell_tiers") or []
    if not buy or not sell:
        raise AssertionError("tiers 缺买/卖档: %s" % t)
    if max(buy) >= min(sell):
        raise AssertionError("买档 %s 与卖档 %s 重叠" % (buy, sell))
    if not (lo <= min(buy) and max(sell) <= hi + 1e-6):
        raise AssertionError("档位越界: range=[%s,%s] buy=%s sell=%s" % (lo, hi, buy, sell))
    rec("t_range", True, "区间 %.3f~%.3f，买档/卖档不重叠且落在区间内" % (lo, hi))


def t_dividend_score():
    import _dividend_watch as DW
    g = [DW.grade_of(s) for s in (100, 70, 60, 55, 45, 42, 10)]
    if g[0] != "S" or g[3] != "A" or g[5] != "B":
        raise AssertionError("评级边界异常: %s" % g)
    s_low = DW.score_row(2.5, 0.2, -0.3, 3)
    s_high = DW.score_row(6.5, 0.2, -0.3, 3)
    if not s_high > s_low:
        raise AssertionError("股息率越高分越低? %.1f vs %.1f" % (s_high, s_low))
    st = DW.state_of(0.2, -0.30)
    if not st:
        raise AssertionError("state_of 返回空")
    rec("dividend_score", True, "评级 %s；股息 6.5%%->%.1f > 2.5%%->%.1f；状态=%s"
        % ("/".join(g), s_high, s_low, st))


def t_table_img():
    import _table_img as TI
    out = os.path.join(tempfile.gettempdir(), "selfcheck_table.png")
    TI.render_table("自检", ["A", "B"], [["1", "2"], ["3", "4"]], out)
    size = os.path.getsize(out) if os.path.exists(out) else 0
    if size < 2000:
        raise AssertionError("PNG 未生成或过小: %s bytes" % size)
    rec("table_img", True, "PNG %d bytes" % size)


def t_unwind():
    """解套：除了字段完整性，重点验「补仓参考价不能高于现价」——这是 2026-10-29 审计发现的真 bug：
    `support = max(recent_low, ma10*0.99, ma20*0.98)` 在深跌票里会高于市价，
    于是文案给出「于 X 补仓」而 X > 现价（PC `_unwind.py` 与 APK `PositionUnwindAnalyzer.kt` 同病）。"""
    import _unwind as UW
    price = 18.0
    r = UW.analyze_snaps(_synth(60, base=20.0), price=price, cost=22.0, qty=1000)
    if not isinstance(r, dict) or "loss_pct" not in r:
        raise AssertionError("解套输出缺 loss_pct: %s" % (list(r)[:8] if isinstance(r, dict) else type(r)))
    sup = r.get("support")
    if sup is not None and sup > price * 1.001:
        raise AssertionError("补仓参考价 %.2f 高于现价 %.2f（不可执行，PC/APK 同病）" % (sup, price))
    lo, hi = r.get("t_range_low"), r.get("t_range_high")
    if lo and hi and not lo < hi:
        raise AssertionError("日内区间非法 %s~%s" % (lo, hi))
    rec("unwind", True, "loss=%.1f%% 支撑=%.2f 区间=%s~%s" % (r["loss_pct"], sup or 0, lo, hi))


def t_review_sep():
    from PyQt5.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])  # noqa: F841
    from autoquant.gui.review_tab import ReviewTab
    tab = ReviewTab()
    tab._on_done({"ok": True, "title": "自检", "header": ["A", "B"],
                  "rows": [["1", "2"], ["", ""], ["3", "4"]],
                  "sep_rows": {1: "✂ 分隔"}, "note": ""})
    spans = [tab.table.columnSpan(r, 0) for r in range(tab.table.rowCount())]
    if tab.table.rowCount() != 3:
        raise AssertionError("行数异常 %d" % tab.table.rowCount())
    if max(spans) < 2:
        raise AssertionError("分隔行未合并整行: spans=%s" % spans)
    rec("review_sep", True, "3 行（含 1 分隔行），colspan=%d" % max(spans))


# ── 2) 跨端一致性（exe/smalltools ↔ APK） ───────────────────────────
def _regex_nums(text, patterns):
    out = {}
    for key, pat in patterns.items():
        m = re.search(pat, text)
        out[key] = m.groups() if m else None
    return out


def t_sync_dividend():
    py = _read(os.path.join(SMALL, "_dividend_watch.py"))
    kt = _read(os.path.join(KT, "strategy", "data", "DividendScanner.kt"))
    pairs = [("MIN_DIV_YIELD", r"MIN_DIV_YIELD\s*=\s*([\d.]+)"),
             ("HIGH_DIV_YIELD", r"HIGH_DIV_YIELD\s*=\s*([\d.]+)"),
             ("BANK_DEPOSIT_YIELD", r"BANK_DEPOSIT_YIELD\s*=\s*([\d.]+)")]
    bad = []
    for name, pat in pairs:
        a, b = re.search(pat, py), re.search(pat, kt)
        av = a.group(1) if a else None
        bv = b.group(1) if b else None
        if av != bv:
            bad.append("%s py=%s kt=%s" % (name, av, bv))
    rec("sync_dividend", not bad, "；".join(bad) or "MIN/HIGH/BANK 三条线两端一致", drift=True)


def t_sync_dip():
    py = _read(os.path.join(SMALL, "_dip_scan.py"))
    kt = _read(os.path.join(KT, "strategy", "trade", "QuantWorkbenchFragment.kt"))
    py_nums = {"streak_hot": r"st\s*>=\s*(\d+)",
               "drop_deep": r"drop\s*>=\s*(\d+)",
               "rsi_max": r"rsi\s*<=\s*(\d+)",
               "wr_min": r"wr\s*>=\s*(\d+)"}
    kt_nums = {"streak": r"streak\s*>=\s*(\d+)",
               "drop": r"drop\s*>=\s*(\d+)",
               "rsi": r"rsi\s*<=\s*(\d+)",
               "wr": r"wr\s*>=\s*(\d+)"}
    a = {k: (re.search(v, py).group(1) if re.search(v, py) else None) for k, v in py_nums.items()}
    b = {k: sorted(set(re.findall(v, kt))) for k, v in kt_nums.items()}
    detail = "PC=%s ｜ APK=%s" % (a, b)
    ok = (a["drop_deep"] in b["drop"] and a["rsi_max"] in b["rsi"] and a["wr_min"] in b["wr"])
    rec("sync_dip", ok, detail if ok else "抄底阈值两端不同：" + detail, drift=True)


def t_sync_params():
    """两份 backtest_params.json 是否已经分叉（1.5 号问题）"""
    a_p = os.path.join(ASSETS, "backtest_params.json")
    b_p = os.path.join(ROOT, "data", "params", "backtest_params.json")
    if not (os.path.exists(a_p) and os.path.exists(b_p)):
        rec("sync_params", None, "缺文件: %s / %s" % (a_p, b_p))
        return
    a, b = json.loads(_read(a_p)), json.loads(_read(b_p))

    def flat(d, pre=""):
        out = {}
        if isinstance(d, dict):
            for k, v in d.items():
                out.update(flat(v, pre + "/" + str(k)))
        elif isinstance(d, list):
            out[pre] = json.dumps(d, ensure_ascii=False, sort_keys=True)
        else:
            out[pre] = d
        return out

    fa, fb = flat(a), flat(b)
    keys = sorted(set(fa) | set(fb))
    diff = [(k, fa.get(k), fb.get(k)) for k in keys if fa.get(k) != fb.get(k)]
    if not diff:
        rec("sync_params", True, "assets 与 AutoQuant/data/params 完全一致")
        return
    head = "；".join("%s assets=%s exe=%s" % (k, va, vb) for k, va, vb in diff[:6])
    rec("sync_params", False, "分叉 %d 处：%s" % (len(diff), head), drift=True)


def t_sync_cloud():
    kt = _read(os.path.join(KT, "cloud", "CloudSyncManager.kt"))
    pc = _read(os.path.join(SMALL, "cos_utils.py"))
    kt_db = re.findall(r"stockanalysis/db/[\w\-.]+", kt)
    pc_db = re.findall(r"stockanalysis/db/[\w\-.]+", pc)
    ok = bool(set(kt_db) & set(pc_db))
    rec("sync_cloud_dbkey", ok,
        "APK=%s ｜ PC=%s" % (sorted(set(kt_db)), sorted(set(pc_db))), drift=True)


CHECKS = [
    ("p_dynsell", t_dynamic_sell),
    ("t_range", t_t_range),
    ("dividend_score", t_dividend_score),
    ("table_img", t_table_img),
    ("unwind", t_unwind),
    ("review_sep", t_review_sep),
    ("sync_dividend", t_sync_dividend),
    ("sync_dip", t_sync_dip),
    ("sync_params", t_sync_params),
    ("sync_cloud", t_sync_cloud),
]


def main(argv=None):
    ap = argparse.ArgumentParser(description="AutoQuant 功能自检（离线）")
    ap.add_argument("--only", default="", help="逗号分隔的检查名，如 p_dynsell,t_range")
    ap.add_argument("--strict", action="store_true", help="跨端不一致(DRIFT)也算失败")
    ap.add_argument("--json", default="", help="结果落 JSON")
    a = ap.parse_args(argv)
    only = {x.strip() for x in a.only.split(",") if x.strip()}

    print("=" * 78)
    print("AutoQuant 功能自检（离线，无网络/无下单）")
    print("=" * 78)
    for name, fn in CHECKS:
        if only and name not in only:
            continue
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            rec(name, False, "%s: %s" % (type(e).__name__, e))
            if os.environ.get("SELFCHECK_TRACE"):
                traceback.print_exc()
    for name, status, detail in RESULTS:
        icon = {"PASS": "✓", "FAIL": "✗", "DRIFT": "≠", "SKIP": "-"}[status]
        print("  %s %-16s %-5s %s" % (icon, name, status, detail))
    n_fail = sum(1 for _, s, _ in RESULTS if s == "FAIL")
    n_drift = sum(1 for _, s, _ in RESULTS if s == "DRIFT")
    print("-" * 78)
    print("结果：%d 通过 / %d 失败 / %d 跨端不一致"
          % (sum(1 for _, s, _ in RESULTS if s == "PASS"), n_fail, n_drift))
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump([{"name": n, "status": s, "detail": d} for n, s, d in RESULTS],
                      f, ensure_ascii=False, indent=1)
        print("已落盘 %s" % a.json)
    bad = n_fail + (n_drift if a.strict else 0)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
