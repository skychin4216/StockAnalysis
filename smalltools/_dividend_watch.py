# -*- coding: utf-8 -*-
"""高息 + 周期股「低位埋伏」每日扫描（2026-10-27；2026-10-29 更名「高股息」→「高息」）

落地 PDF《高股息周期股埋伏策略》的四维框架 + `_dividend_cycle_bt.py` 的回测结论，
输出一张可直接执行的候选表：

    股息率（近 12 个月已除权每股分红 / 现价）
    × 位置（pos60 / 距 52 周高 —— 回测证明「跌透了」比「刚跌一点」好得多）
    × 周期属性（银行/煤炭/石油/钢铁/电力/高速/港口/建材/化工）
    × 不暴雷（非 ST、近 3 年有 ≥2 年分红、有 K 线可算位置）

对每个候选给出：得分 / 等级 / 建议买入金额 / 历史中位预期收益 / 预期持有期 / 做T提示。
`--auto-buy` 会把 S/A 级候选写成「自动交易」的单票条件买入任务（paper 模拟盘先跑）。

数据源（本机实测）：
    分红 = 东财 datacenter RPT_SHAREBONUS_DET（clist 被墙，datacenter 仍通，支持批量 in 查询）
    现价 = 腾讯 qt.gtimg（smalltools/_rt_quote）
    位置 = data/kline_store.json（唯一 K 线源）

用法：
    python smalltools/_dividend_watch.py                 # 打印候选表
    python smalltools/_dividend_watch.py --json          # 机器可读
    python smalltools/_dividend_watch.py --daily --push  # 每日任务：落盘 + 推送（17:00 后自动静默）
    python smalltools/_dividend_watch.py --auto-buy      # 额外生成自动交易任务（模拟盘）
    python smalltools/_dividend_watch.py --install-task  # 注册每天 08:10 的计划任务
"""
import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

# frozen（exe）时数据目录 = exe 同级 data/（与 _kline_store/_data_mode 同惯例）
if getattr(sys, "frozen", False):
    DATA_DIR = os.path.join(os.path.dirname(sys.executable), "data")
else:
    DATA_DIR = os.path.join(os.path.dirname(HERE), "data")

CACHE = os.path.join(DATA_DIR, "_dividend_watch.json")
DIV_CACHE = os.path.join(DATA_DIR, "_dividend_cache.json")
TASK_NAME = "StockAnalysis_DividendWatch"
# PC→APK 通道（2026-10-27）：扫描结果 PUT 到 COS，手机「📊 量化选股 → 股息」页
# 「☁ 拉取」读它（CloudSyncManager.downloadDividend）。可用 cloud_sync.dividend_key 覆盖。
UPLOAD_KEY = "stockanalysis/quant/dividend_watch.json"
# APK → PC 上行（2026-10-27；2026-10-29 「股息」页更名「高息」）：手机「💰 高息 → ☁ 云同步」
# 把本机自算结果传这里，PC 用 pull_apk() 取（exe「💰 高息 → 📱 取手机结果」）。
APK_UPLOAD_KEY = "stockanalysis/quant/dividend_apk.json"
APK_CACHE = os.path.join(DATA_DIR, "_dividend_watch_apk.json")

# 2026-10-29 用户口径（修订版；高息线二次上调 4.0→**5.0**）：
#   · MIN_DIV_YIELD = 2.0 → 入池**底线**，取「银行定存利率 2%」作参考线（低于它不值得当收息票）
#   · HIGH_DIV_YIELD = 5.0 → **高息线 / 表格分隔线**：≥5.0% 排在上方（可给 S/A 级与建议买入金额），
#     2.0%~5.0% 排在分隔线下方，只作「低于高息线的参考/机会仓」（最高只给 B 级）
# APK `DividendScanner.MIN_DIV_YIELD / HIGH_DIV_YIELD` 必须与此保持一致。
MIN_DIV_YIELD = 2.0
HIGH_DIV_YIELD = 5.0
BANK_DEPOSIT_YIELD = 2.0   # 银行定存利率参考线（= 入池底线，仅用于文案展示）

# 池子：高息 + 强周期（A 股代表性标的，含 PDF 明确的 9 只）
# 2026-10-29 依《四大行业高股息分析与操作指引》补充 10 个高息行业（原池只有银行/煤炭/石油/钢铁/
# 电力/高速/港口/建材/化工/消费）：保险、通信运营、铁路、水务燃气、白酒、有色、券商、出版传媒、
# 医药商业、汽车零部件。入池后仍按股息率底线 2.0% 过滤，低息票不会污染结果。
POOL_GROUPS = {
    "银行": "601398 601939 601288 601988 601328 600036 601166 600000 600016 601818 "
            "601998 600015 601169 601229 600926 601838 601658 601916",
    "煤炭": "601088 601225 600188 601898 600971 600985 601699 000983",
    "石油": "600028 601857 600938 601808 600583",
    "钢铁": "600019 600010 000898 000709 600282",
    "电力": "600900 600011 600886 600795 000883 601985",
    "高速": "600548 601518 600377",
    "港口": "600018 601018",
    "建材": "600585 600801",
    "化工资源": "600141 600096 000792 600426",
    "消费": "000651 000333 600690",
    # ── 2026-10-29 新增高息行业 ──
    "保险": "601318 601601 601628 601336 601319",
    "通信运营": "600941 601728 600050",
    "铁路": "601006 601333 600125",
    "水务燃气": "601158 600461 000685 601139 002267",
    "白酒": "000568 002304 000858 600519 600809",
    "有色": "601600 000807 600362 000630",
    "券商": "600030 601688 601211 000776",
    "出版传媒": "601098 601928 600373 601900",
    "医药商业": "000028 601607 600998",
    "汽车零部件": "600741 000559",
}

GRADE_TH = [(70, "S"), (55, "A"), (42, "B")]
AMOUNT = {"S": 15000.0, "A": 10000.0, "B": 5000.0}


def full_code(bare):
    b = str(bare).strip()
    if len(b) != 6 or not b.isdigit():
        return b
    if b[0] == "6":
        return "sh" + b
    if b[0] in "03":
        return "sz" + b
    return "bj" + b


def pool():
    out = []
    for sector, s in POOL_GROUPS.items():
        for bare in s.split():
            out.append((full_code(bare), sector))
    return out


# ── 数据层 ────────────────────────────────────────────────────────────
def _load_store():
    try:
        from _kline_store import load_store
        return load_store()
    except Exception as e:  # noqa: BLE001
        print("[warn] kline_store 不可用: %s" % e)
        return {}


def fetch_dividends(codes, ttl_hours=12):
    """东财批量分红（近 4 年），带本地缓存。返回 {bare6: [ {date, dps} ]}。

    2026-10-29 修：缓存命中时**也要检查池子新增的代码**——原实现只要 `_ts` 未过期就整包返回，
    池子扩容（新增保险/白酒/券商等行业）后新代码永远取不到分红 → 静默不入池（当天实测
    n_pool 从 56 涨到 94，命中数却一个不增）。现改为「缓存命中 → 只补拉缺失代码 → 合并回写」。
    """
    cache = {}
    if os.path.exists(DIV_CACHE):
        try:
            with open(DIV_CACHE, encoding="utf-8") as f:
                cache = json.load(f)
        except Exception:  # noqa: BLE001
            cache = {}
    stamp = time.time()
    fresh = cache.get("_ts", 0)
    bares = [c[2:] if len(c) > 6 else c for c in codes]
    cached_data = dict(cache.get("data") or {})
    if fresh and stamp - fresh < ttl_hours * 3600 and cached_data:
        missing = [c for c in bares if c not in cached_data]
        if not missing:
            return cached_data
        bares = missing                      # 增量补拉（池子扩容 / 新股）

    import urllib.parse

    import requests
    q = chr(34)
    out = {}
    for i in range(0, len(bares), 50):
        chunk = bares[i:i + 50]
        flt = "(SECURITY_CODE in (" + ",".join(q + c + q for c in chunk) + "))"
        params = {
            "reportName": "RPT_SHAREBONUS_DET",
            "columns": ("SECURITY_CODE,SECURITY_NAME_ABBR,REPORT_DATE,"
                        "PRETAX_BONUS_RMB,EX_DIVIDEND_DATE"),
            "filter": flt, "pageSize": "500",
            "sortColumns": "EX_DIVIDEND_DATE", "sortTypes": "-1",
            "source": "WEB", "client": "WEB",
        }
        url = ("https://datacenter-web.eastmoney.com/api/data/v1/get?"
               + urllib.parse.urlencode(params))
        try:
            r = requests.get(url, timeout=15, proxies={"http": None, "https": None},
                             headers={"User-Agent": "Mozilla/5.0",
                                      "Referer": "https://data.eastmoney.com/"})
            data = ((r.json() or {}).get("result") or {}).get("data") or []
        except Exception:  # noqa: BLE001
            continue
        cutoff = (datetime.now() - timedelta(days=1500)).strftime("%Y-%m-%d")
        for x in data:
            exd = (x.get("EX_DIVIDEND_DATE") or "")[:10]
            if not exd or exd < cutoff:
                continue
            code = str(x.get("SECURITY_CODE") or "")
            bonus = x.get("PRETAX_BONUS_RMB")
            if not code or bonus is None:
                continue
            out.setdefault(code, []).append(
                {"date": exd, "dps": float(bonus) / 10.0,
                 "name": x.get("SECURITY_NAME_ABBR") or ""})
    merged = dict(cached_data)
    merged.update(out)
    if out:
        try:
            os.makedirs(os.path.dirname(DIV_CACHE), exist_ok=True)
            with open(DIV_CACHE, "w", encoding="utf-8") as f:
                json.dump({"_ts": stamp, "data": merged}, f, ensure_ascii=False)
        except Exception:  # noqa: BLE001
            pass
    return merged or cached_data or {}


def quotes(codes):
    try:
        from _rt_quote import rt_quote
        return rt_quote(codes) or {}
    except Exception:  # noqa: BLE001
        return {}


# ── 指标 ──────────────────────────────────────────────────────────────
def _snaps(store, code):
    return (store.get(code) or {}).get("snaps") or []


def pos_in_range(snaps, win=60):
    if len(snaps) < win + 1:
        return None
    seg = snaps[-win:]
    lo = min(s["low"] for s in seg)
    hi = max(s["high"] for s in seg)
    return (seg[-1]["close"] - lo) / (hi - lo) if hi > lo else None


def dist_52w(snaps):
    seg = snaps[-250:] if len(snaps) >= 250 else snaps
    if len(seg) < 60:
        return None
    hi = max(s["high"] for s in seg)
    return (seg[-1]["close"] / hi - 1.0) if hi > 0 else None


def ma(snaps, win):
    if len(snaps) < win:
        return None
    return sum(s["close"] for s in snaps[-win:]) / win


def stale_days(snaps):
    try:
        return (datetime.now() - datetime.strptime(snaps[-1]["date"], "%Y-%m-%d")).days
    except Exception:  # noqa: BLE001
        return 999


# ── 打分 ──────────────────────────────────────────────────────────────
def score_row(div_yield, pos, dist, div_years):
    """0~100，5 维（2026-11-08 起加「银行利息对比」第 5 维，与 APK 同步）：
        ① 股息率(绝对) 25      —— ≥8% 满分
        ② 银行利息对比(超额) 15 —— max(股息率−银行定存2%,0)/5% 满分，相对无风险收益吸引力
        ③ 位置 pos60 35        —— 越低(深埋)越好
        ④ 距52周高(深跌) 15    —— 越远越好
        ⑤ 分红连续性 10        —— 连续年数/10
    """
    s = 0.0
    y = max(div_yield, 0.0)
    s += min(y / 8.0, 1.0) * 25.0                       # ① 股息率(绝对)
    excess = max(y - BANK_DEPOSIT_YIELD, 0.0)
    s += min(excess / 5.0, 1.0) * 15.0                   # ② 银行利息对比(超额)
    if pos is not None:                                   # ③ 位置
        if pos <= 0.20:
            s += 35.0
        elif pos <= 0.35:
            s += 29.0
        elif pos <= 0.45:
            s += 21.0
        elif pos <= 0.60:
            s += 11.0
        elif pos <= 0.80:
            s += 4.0
    if dist is not None:                                  # ④ 距52周高(深跌)
        if dist <= -0.40:
            s += 15.0
        elif dist <= -0.30:
            s += 11.0
        elif dist <= -0.20:
            s += 6.0
    if div_years >= 3:                                    # ⑤ 分红连续性
        s += 10.0
    elif div_years == 2:
        s += 6.0
    elif div_years == 1:
        s += 2.0
    return round(min(100.0, s), 1)


def grade_of(score):
    for th, g in GRADE_TH:
        if score >= th:
            return g
    return "观察"


def expect_of(pos):
    """历史中位近似：pos 越低预期越高（`_dividend_cycle_bt` 口径 pos≤0.45/62日 +11.49%）。"""
    if pos is None:
        return 8.0, 55
    p = min(0.60, max(0.0, pos))
    ret = 8.0 + (0.45 - p) * 12.0
    days = int(round(45 + (0.45 - p) * 40))
    return round(ret, 2), max(25, days)


def state_of(pos, dist):
    if pos is None:
        return "数据不足"
    if pos <= 0.20 and (dist is None or dist <= -0.35):
        return "🟢 深度埋伏"
    if pos <= 0.35:
        return "🟢 埋伏区"
    if pos <= 0.45:
        return "🟡 可小仓"
    if pos <= 0.60:
        return "⚪ 等回落"
    return "🔴 高位勿追"


def tt_hint(pos):
    if pos is None:
        return "—"
    if pos <= 0.45:
        return "底仓不动吃趋势（回测：埋伏段做T是负贡献）"
    if pos >= 0.80:
        return "高位可分批减 1/3（pos≥0.8），回落 pos≤0.4 再接"
    return "小仓可做T（_t_range 区间），别动底仓"


# ── 主扫描 ────────────────────────────────────────────────────────────
def scan(capital=100000.0, top=20):
    store = _load_store()
    items = pool()
    codes = [c for c, _ in items]
    divs = fetch_dividends(codes)
    qs = quotes(codes)
    rows = []
    for code, sector in items:
        bare = code[2:] if len(code) > 6 else code
        snaps = _snaps(store, code)
        if len(snaps) < 80:
            continue
        q = qs.get(code) or {}
        price = float(q.get("price") or snaps[-1]["close"] or 0)
        if price <= 0:
            continue
        recs = divs.get(bare) or []
        cutoff = (datetime.now() - timedelta(days=365)).strftime("%Y-%m-%d")
        dps12 = sum(r["dps"] for r in recs if r["date"] >= cutoff)
        years = len({r["date"][:4] for r in recs})
        div_yield = dps12 / price * 100.0
        name = (recs[0]["name"] if recs else "") or code
        if "ST" in name.upper():
            continue                      # 退市/风险警示直接排除
        if div_yield < MIN_DIV_YIELD:
            continue                      # 低于 2%（银行定存参考线）不值得当收息票
        pos = pos_in_range(snaps)
        dist = dist_52w(snaps)
        score = score_row(div_yield, pos, dist, years)
        grade = grade_of(score)
        # 2026-11-08：取消「股息率<5% 一律压 B」硬闸（不能只按股息率定级）；
        # 评级改由 5 维评分决定，股息率≥5% 仅作「合格高息线」标签。
        if div_yield < BANK_DEPOSIT_YIELD and grade != "B":
            grade = "B"
        exp_ret, exp_days = expect_of(pos)
        amount = min(AMOUNT.get(grade, 0.0), capital * 0.15)
        rows.append({
            "code": code, "name": name, "sector": sector,
            "price": round(price, 2),
            "div_yield": round(div_yield, 2),
            "div_years": years,
            "pos60": None if pos is None else round(pos, 3),
            "dist52w": None if dist is None else round(dist, 3),
            "ma20": None if ma(snaps, 20) is None else round(ma(snaps, 20), 2),
            "score": score, "grade": grade,
            "state": state_of(pos, dist),
            "suggest_amount": round(amount, 0),
            "exp_ret_pct": exp_ret, "exp_days": exp_days,
            "tt_hint": tt_hint(pos),
            "stale_days": stale_days(snaps),
        })
    # 2026-10-29 用户口径（二次修正）：先按「高息线 5.0%」分组（≥5.0% 在上，2%~5.0% 在下），
    # **组内按股息率从高到低排**（原来按得分排，会出现 5.67% 排在 4.x% 下面的错觉）
    rows.sort(key=lambda r: (0 if r["div_yield"] >= HIGH_DIV_YIELD else 1,
                             -r["div_yield"],
                             -r["score"]))
    # 2026-11-08：补 `data_date`（**行情数据日期**，不是生成时间）—— APK 高息页读它显示
    # 「数据 <日期>」；此前文件里只有 generated_at，页面只能退回生成日期，看起来像「日期不对」。
    data_date = ""
    try:
        import _kline_store as _KS
        # ⚠ 变量名不能叫 _snaps —— 本模块有同名函数 `_snaps(store, code)`，会被当成局部变量
        _idx = ((_KS.load_store() or {}).get("sh000001") or {}).get("snaps") or []
        data_date = _idx[-1]["date"] if _idx else ""
    except Exception:  # noqa: BLE001
        data_date = ""
    if not data_date:
        _dates = [str(r.get("date") or "") for r in rows[:top]]
        data_date = max([d for d in _dates if d], default="")
    return {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "data_date": data_date,
        "capital": capital,
        "n_pool": len(items),
        "n_hit": len(rows),
        "rows": rows[:top],
    }


# ── 输出 ──────────────────────────────────────────────────────────────
def sep_line(text, width=92):
    """表格分组分隔线（高息线 5.0%）：`—— 文字 ———————…`"""
    t = "— %s " % text
    return t + "—" * max(0, width - len(t))


def print_table(res):
    rows = res["rows"]
    hdr = ("%-6s %-6s %-5s %7s %7s %6s %8s %5s %4s %9s %7s %5s"
           % ("名称", "代码", "板块", "现价", "股息率", "pos60", "距52高", "得分", "级",
              "建议买入", "预期", "持有"))
    print(hdr)
    print("-" * len(hdr))
    n_high = sum(1 for r in rows if (r["div_yield"] or 0) >= HIGH_DIV_YIELD)
    for i, r in enumerate(rows):
        if i == n_high:
            # 高息线分隔：上面 ≥5.0%（合格），下面 2.0%~5.0%（参考，2.0% ≈ 银行定存利率）
            print(sep_line("✂ 高息线 %.1f%% ｜ 下方 %.1f%%~%.1f%% 仅参考（%.1f%% ≈ 银行定存利率）"
                           % (HIGH_DIV_YIELD, BANK_DEPOSIT_YIELD, HIGH_DIV_YIELD,
                              BANK_DEPOSIT_YIELD)))
        print("%-6s %-6s %-5s %7.2f %6.2f%% %6s %8s %5.1f %4s %9.0f %6.1f%% %4d日  %s"
              % (r["name"][:6], r["code"], r["sector"], r["price"], r["div_yield"],
                 "—" if r["pos60"] is None else "%.2f" % r["pos60"],
                 "—" if r["dist52w"] is None else "%.0f%%" % (r["dist52w"] * 100),
                 r["score"], r["grade"], r["suggest_amount"], r["exp_ret_pct"],
                 r["exp_days"], r["state"]))


def to_markdown(res):
    L = ["## 高息 + 周期股埋伏候选（%s）" % res["generated_at"],
         "",
         "| 名称 | 代码 | 板块 | 现价 | 股息率 | pos60 | 距52周高 | 得分 | 级 | 建议买入 | 预期(中位) | 预期持有 | 状态 |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    rows = res["rows"]
    n_high = sum(1 for r in rows if (r["div_yield"] or 0) >= HIGH_DIV_YIELD)
    for i, r in enumerate(rows):
        if i == n_high:
            L.append("| **✂ 高息线 %.1f%%** | 下方 %.1f%%~%.1f%% 仅参考 | %.1f%% ≈ 银行定存利率 |  |  |  |  |  |  |  |  |  |  |"
                     % (HIGH_DIV_YIELD, BANK_DEPOSIT_YIELD, HIGH_DIV_YIELD, BANK_DEPOSIT_YIELD))
        L.append("| %s | %s | %s | %.2f | %.2f%% | %s | %s | %.1f | %s | %.0f | +%.1f%% | %d日 | %s |"
                 % (r["name"], r["code"], r["sector"], r["price"], r["div_yield"],
                    "—" if r["pos60"] is None else "%.2f" % r["pos60"],
                    "—" if r["dist52w"] is None else "%.0f%%" % (r["dist52w"] * 100),
                    r["score"], r["grade"], r["suggest_amount"], r["exp_ret_pct"],
                    r["exp_days"], r["state"]))
    L.append("")
    L.append("> 规则（5 维评分，2026-11-08）：股息率(绝对)25 + 相对银行利息的超额收益15 + 位置35 + 距52周高(深跌)15 + 分红连续性10；"
             "已排除 ST 与股息率<%g%%。预期收益为 `_dividend_cycle_bt` 的历史中位近似，非承诺。"
        % MIN_DIV_YIELD)
    return "\n".join(L)


def push_summary(res):
    try:
        from push_channel import push
        top = [r for r in res["rows"] if r["grade"] in ("S", "A")][:8]
        if not top:
            return False
        lines = ["💰 高息埋伏候选（%s）" % res["generated_at"][:16],
                 "高息线 %.1f%%（≥此线）%d 只 / 池 %d 只（%.1f%%~%.1f%% 仅参考，不推）"
                 % (HIGH_DIV_YIELD,
                    sum(1 for r in res["rows"] if (r["div_yield"] or 0) >= HIGH_DIV_YIELD),
                    res["n_pool"], BANK_DEPOSIT_YIELD, HIGH_DIV_YIELD)]
        for r in top:
            lines.append("%s %s %s 股息%.1f%% pos%.2f 距高%.0f%% 建议%.0f元 预期+%.1f%%/%d日 %s"
                         % (r["grade"], r["name"], r["code"], r["div_yield"],
                            r["pos60"] or 0, (r["dist52w"] or 0) * 100,
                            r["suggest_amount"], r["exp_ret_pct"], r["exp_days"], r["state"]))
        push("\n".join(lines))
        return True
    except Exception as e:  # noqa: BLE001
        print("[warn] 推送失败: %s" % e)
        return False


def make_auto_jobs(res, only_grades=("S", "A")):
    """把 S/A 级候选写成自动交易单票条件买入任务（paper 模拟盘）。"""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, os.path.join(root, "AutoQuant"))
    try:
        from autoquant import auto_jobs as AJ
    except Exception as e:  # noqa: BLE001
        print("[warn] auto_jobs 不可用: %s" % e)
        return 0
    jobs = AJ.load_jobs()
    exist = {(j.get("symbol"), j.get("template")) for j in jobs}
    added = 0
    for r in res["rows"]:
        if r["grade"] not in only_grades:
            continue
        if (r["code"], "single_buy") in exist:
            continue
        j = AJ.new_job("single_buy", name="高息埋伏-%s" % r["name"], symbol=r["code"])
        j["params"].update({
            "trigger": "price_le",
            "target": round(r["price"] * 1.005, 2),   # 现价+0.5% 以内都算低吸
            "order_type": "limit", "slippage_pct": 0.2,
            "max_amount": float(r["suggest_amount"]),
            "max_qty": int(max(100, r["suggest_amount"] // max(r["price"], 1) // 100 * 100)),
            "allow_add": False, "valid_days": 5, "max_per_day": 1, "cooldown_min": 60,
        })
        j["enabled"] = True
        jobs.append(j)
        added += 1
    if added:
        AJ.save_jobs(jobs)
    return added


def save(res):
    try:
        os.makedirs(os.path.dirname(CACHE), exist_ok=True)
        with open(CACHE, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=1)
        return True
    except Exception:  # noqa: BLE001
        return False


def upload(res=None, log=None):
    """把 data/_dividend_watch.json PUT 到 COS（PC → 手机「股息」页）。

    注意：cos_utils.require_config() 未配置时会 sys.exit(2)（SystemExit 不被
    except Exception 捕获），所以这里先用 configured() 自己判，绝不让守护进程被打死。
    """
    log = log or (lambda s: None)
    if res is not None:
        save(res)
    if not os.path.exists(CACHE):
        log("  高息包不存在（先扫描一次）")
        return False
    try:
        from cos_utils import load_cloud_config, request, configured
    except Exception as e:  # noqa: BLE001
        log("  cos_utils 不可用: %s" % e)
        return False
    cfg = load_cloud_config()
    if not configured(cfg):
        log("  云端未配置（跳过上传，本地文件已保留）")
        return False
    try:
        body = open(CACHE, "rb").read()
        key = (cfg.get("dividend_key") or UPLOAD_KEY).lstrip("/")
        status, _, resp = request(
            cfg["secret_id"], cfg["secret_key"], cfg["bucket"], cfg["region"],
            "put", "/" + key,
            http_headers={"content-type": "application/json"}, body=body)
    except Exception as e:  # noqa: BLE001
        log("  上传异常: %s %s" % (type(e).__name__, e))
        return False
    if status == 200:
        log("  高息包已上传 ✓ %s/%s (%d KB)" % (cfg["bucket"], key, len(body) // 1024))
        return True
    log("  上传失败 HTTP %s: %s" % (status, resp.decode("utf-8", "replace")[:300]))
    return False


def pull_apk(log=None):
    """取手机端「💰 股息 → ☁ 云同步」上传的自算结果（2026-10-27）。

    APK 端 `DividendScanner.scan()` 与 PC `scan()` 同口径同字段，落 COS
    `stockanalysis/quant/dividend_apk.json`（可用 cloud_sync.dividend_apk_key 覆盖）。
    本函数 GET 下来存 `data/_dividend_watch_apk.json`，供 exe「💰 高股息 → 📱 取手机结果」对比。
    """
    log = log or (lambda s: None)
    try:
        from cos_utils import load_cloud_config, request, configured
    except Exception as e:  # noqa: BLE001
        log("  cos_utils 不可用: %s" % e)
        return None
    cfg = load_cloud_config()
    if not configured(cfg):
        log("  云端未配置（无法取手机结果）")
        return None
    key = (cfg.get("dividend_apk_key") or APK_UPLOAD_KEY).lstrip("/")
    try:
        status, _, resp = request(
            cfg["secret_id"], cfg["secret_key"], cfg["bucket"], cfg["region"],
            "get", "/" + key)
    except Exception as e:  # noqa: BLE001
        log("  下载异常: %s %s" % (type(e).__name__, e))
        return None
    if status != 200 or not resp:
        log("  取手机结果失败 HTTP %s: %s" % (status, (resp or b"")[:200]))
        return None
    try:
        res = json.loads(resp.decode("utf-8", "replace"))
    except ValueError:
        log("  手机结果不是合法 JSON")
        return None
    try:
        os.makedirs(os.path.dirname(APK_CACHE), exist_ok=True)
        with open(APK_CACHE, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=1)
    except OSError:
        pass
    log("  已取手机结果 ✓ %d 只（%s）" % (len(res.get("rows") or []), res.get("generated_at", "")))
    return res


def run_dag(capital=100000.0):
    """跑 usecases/dividend_watch_pipeline.xml（与 APK 共用同一份 XML）。

    dw_scan 打分 → dw_output 落盘 CACHE；返回落盘后的 dict（失败抛异常由调用方兜底）。
    """
    root = os.path.dirname(HERE)
    up_dir = os.path.join(root, "app", "src", "main", "assets", "usecases")
    if up_dir not in sys.path:
        sys.path.insert(0, up_dir)
    import usecase_pipeline as up
    runner = up.UseCaseRunner("dividend_watch", period="long",
                              overrides={"dividend_scan": {"capital": capital}})
    runner.run(with_stages=True)
    if not os.path.exists(CACHE):
        raise RuntimeError("DAG 未落盘 %s" % CACHE)
    with open(CACHE, encoding="utf-8") as f:
        return json.load(f)


def run_daily(capital=100000.0, top=20, upload_file=True, use_dag=True, log=None):
    """守护 15:20 用：优先走 DAG（让 XML 成为唯一执行路径）→ 兜底直接 scan → 上传。

    返回 {"res": dict, "uploaded": bool, "via": "dag"|"scan"}。
    """
    log = log or (lambda s: None)
    res, via = None, "scan"
    if use_dag:
        try:
            res = run_dag(capital=capital)
            via = "dag"
            log("  DAG usecase=dividend_watch 完成 %d 只" % len(res.get("rows") or []))
        except Exception as e:  # noqa: BLE001
            log("  DAG 不可用，回退直接扫描：%s %s" % (type(e).__name__, e))
            res = None
    if not res:
        res = scan(capital=capital, top=top)
        save(res)
        via = "scan"
        log("  直接扫描完成 %d 只" % len(res.get("rows") or []))
    up_ok = upload(log=log) if upload_file else False
    return {"res": res, "uploaded": up_ok, "via": via}


def install_task():
    exe = sys.executable
    script = os.path.abspath(__file__)
    cmd = '"%s" "%s" --daily --push' % (exe, script)
    r = subprocess.run(["schtasks", "/Create", "/F", "/SC", "DAILY", "/ST", "08:10",
                        "/TN", TASK_NAME, "/TR", cmd],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    print((r.stdout or "") + (r.stderr or ""))
    return r.returncode == 0


# ── DAG 节点（usecase_pipeline 注册；APK 端读 PC 同步的缓存 JSON 展示）──────
def _n_dw_scan(ctx, node, inputs):
    cfg = {}
    try:
        cfg = (node.get("config") if isinstance(node, dict)
               else getattr(node, "config", None)) or {}
    except Exception:  # noqa: BLE001
        cfg = {}
    capital = float(cfg.get("capital") or 100000.0)
    res = scan(capital=capital)
    ctx.stage("dw_result", res)
    return {"hit": res["n_hit"], "pool": res["n_pool"]}


def _n_dw_output(ctx, node, inputs):
    res = ctx.stage_outputs.get("dw_result") or scan()
    save(res)
    ctx.stage("dw_rows", res["rows"])
    try:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "data", "dividend_watch_candidates.json"),
                  "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=1)
    except Exception:  # noqa: BLE001
        pass
    return {"rows": len(res["rows"])}


def register_dividend_modules(target=None):
    """供 usecase_pipeline 主动注册（smalltools 侧自注册入口）。"""
    import usecase_pipeline as up
    reg = target if target is not None else (getattr(up, "NODE_IMPLS", None) or {})
    reg["dividend_scan"] = _n_dw_scan
    reg["dividend_output"] = _n_dw_output
    up.NODE_IMPLS = reg
    return reg


def main(argv=None):
    ap = argparse.ArgumentParser(description="高息+周期股低位埋伏每日扫描")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--md", default="", help="另存 markdown")
    ap.add_argument("--daily", action="store_true", help="每日任务：落盘 data/_dividend_watch.json")
    ap.add_argument("--push", action="store_true", help="推送摘要（17:00~08:00 自动静默）")
    ap.add_argument("--auto-buy", action="store_true", help="S/A 级生成自动交易任务（模拟盘）")
    ap.add_argument("--capital", type=float, default=100000.0, help="总资金（算单票上限）")
    ap.add_argument("--top", type=int, default=20)
    ap.add_argument("--install-task", action="store_true", help="注册每天 08:10 计划任务")
    ap.add_argument("--upload", action="store_true", help="扫描后上传 COS（手机「☁ 拉取」）")
    ap.add_argument("--dag", action="store_true", help="走 DAG（usecases/dividend_watch_pipeline.xml）")
    a = ap.parse_args(argv)

    if a.install_task:
        return 0 if install_task() else 1

    res = None
    if a.dag:
        try:
            res = run_dag(capital=a.capital)
            print("[DAG] usecase=dividend_watch 完成 %d 只" % len(res.get("rows") or []))
        except Exception as e:  # noqa: BLE001
            print("[DAG] 失败，回退直接扫描：%s %s" % (type(e).__name__, e))
    if not res:
        res = scan(capital=a.capital, top=a.top)
    if a.daily or a.upload:
        save(res)
    if a.upload:
        print("上传%s" % ("成功" if upload(log=print) else "跳过/失败"))
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
    else:
        print_table(res)
    if a.md:
        try:
            with open(a.md, "w", encoding="utf-8") as f:
                f.write(to_markdown(res) + "\n")
            print("已写入 %s" % a.md)
        except OSError as e:
            print("写 markdown 失败: %s" % e)
    if a.auto_buy:
        n = make_auto_jobs(res)
        print("已生成自动交易任务 %d 个（模拟盘，需在「🤖 自动交易」启用）" % n)
    if a.push:
        print("推送%s" % ("成功" if push_summary(res) else "跳过/失败"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
