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

# 2026-11-15 用户需求③：高息精选「稀释风险」标记（银行结构性 / 非银行频繁定增）。
# · 银行：分红≈左口袋出右口袋进（年年分红转头再融资补资本），且 ROE 高 ROA 低=高杠杆，
#   地产/地方债/小微坏账看不透 → 诚实标签「银行·分红再融资」+ 限仓（单列、压低建议仓位）。
#   ⚠ 不再谎称「定增」——银行的稀释来自配股/可转债/永续债等再融资，并非定向增发。
# · 非银行「频繁定增」：由 data/_dilution_history.json 真实数据驱动（_dilution_feed.py 抓东财
#   RPT_SEO_DETAIL 定向增发历史，取近 ~7 年 >=2 次的非银行票），命中即「定增频繁」+ 限仓。
# · 想直接剔除（而非标记+限仓），把 EXCLUDE_DILUTION 改成 True。
EXCLUDE_DILUTION = False
DILUTION_WATCH = set()   # 非银行、历史上频繁定增的高息票裸码；由 _load_dilution_watch() 从
                         # data/_dilution_history.json 自动载入（_dilution_feed.py 抓东财定向增发历史生成）。


def _load_dilution_watch():
    """载入 data/_dilution_history.json（_dilution_feed.py 抓东财 RPT_SEO_DETAIL 定向增发历史生成）。

    只取「非银行 + 近 ~7 年定向增发 >=2 次」的票，作为高息精选的稀释风险标记。
    网络不可达时该文件为空/缺失 → 名单为空，不影响扫描运行。
    """
    global DILUTION_WATCH
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "_dilution_history.json")
    try:
        with open(p, encoding="utf-8") as f:
            j = json.load(f)
        codes = [str(c) for c in (j.get("codes") or [])]
        DILUTION_WATCH = set(codes)
        if codes:
            print("[dilution] 已载入 %d 只频繁定增(非银行)名单（阈值>=%s，自 %s）"
                  % (len(codes), j.get("freq_threshold"), j.get("since")))
    except FileNotFoundError:
        pass
    except Exception as e:  # noqa: BLE001
        print("[warn] 定增名单载入失败: %s" % e)


_load_dilution_watch()


def _refresh_dilution_feed():
    """每日自动保鲜定增名单（不新建进程——由高息扫描同进程调用）。

    调 _dilution_feed.main() 重抓东财定向增发历史并覆盖 data/_dilution_history.json，
    成功后再重载 DILUTION_WATCH。网络不可达/失败则保留旧名单，不阻塞本次扫描。
    今日已刷新（JSON 的 generated==今天）则直接跳过，避免一天内多次扫描重复抓东财；
    失败日文件日期仍是旧的，后续扫描会继续重试直到成功。
    """
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "_dilution_history.json")
    today = time.strftime("%Y-%m-%d")
    try:
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                if str((json.load(f)).get("generated")) == today:
                    return
    except Exception:
        pass
    try:
        import _dilution_feed as _df
        _df.main()
        _load_dilution_watch()
        print("[dilution] 名单已自动保鲜（%s）" % today)
    except Exception as e:  # noqa: BLE001
        print("[warn] 定增名单自动刷新失败，沿用旧名单: %s" % e)


def _is_bank(code, name, sector):
    return (str(sector or "") == "银行") or ("银行" in (name or ""))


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
        # 2026-11-09 修「年≥5 恒 ✗」：1500 天（≈4.1 年）自然年去重最多 ~4 年，
        # 与 APK DividendScanner（cutoffDays=4500）同步拉长到近 12 年。
        cutoff = (datetime.now() - timedelta(days=4500)).strftime("%Y-%m-%d")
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


# ── 2026-11-11 用户需求⑥：综合评分 grade_score（PC / APK 双端同式）──────────
# 五要素权重 = 派息概率 25 + 股息率 25 + 距低位 20 + 距高位 15 + 板块前景 15。
# 旧 5 维 score_row 保留为「基础分」用于兼容既有台账/CSV；评级、排序、精选、
# 换仓一律改用 grade_score。state 只是状态标签，不参与排序（用户指出 state 不一定对）。
# ⚠ 改这张表或任一权重，必须同步 app/.../strategy/data/DividendScanner.kt。
SECTOR_OUTLOOK = {
    "银行": 7.0, "煤炭": 7.5, "石油": 7.5, "电力": 7.0, "高速": 6.5,
    "港口": 6.5, "铁路": 6.5, "水务燃气": 7.0, "通信运营": 7.0,
    "保险": 6.0, "白酒": 6.0, "消费": 6.0, "化工资源": 6.5,
    "有色": 6.0, "家电": 6.0, "汽车零部件": 5.5, "医药商业": 5.0,
    "出版传媒": 5.0, "券商": 4.5, "钢铁": 4.0, "建材": 3.5, "地产": 3.0,
}


def sector_outlook_of(sector):
    """0~10 板块景气先验（未知板块 = 5 中性，不硬过滤）。双端同表。"""
    s = str(sector or "")
    for k, v in SECTOR_OUTLOOK.items():
        if k in s:
            return v
    return 5.0


def payout_prob_of(div_years, payout):
    """0~1 未来 12 个月继续派息的概率估计。

    连续性为主（≥5年 .92 / 3~4年 .82 / 2年 .68 / 1年 .50 / 0年 .35），
    派息率 payout%（= 股息率% × PE）做健康度修正：30~70% 最健康。
    无 PE/派息率数据时只看连续性，不惩罚缺数据。
    """
    base = (0.92 if div_years >= 5 else 0.82 if div_years >= 3
            else 0.68 if div_years == 2 else 0.50 if div_years == 1 else 0.35)
    try:
        p = float(payout or 0)
    except (TypeError, ValueError):
        p = 0.0
    if p <= 0:
        return base
    if p > 100:
        base -= 0.15
    elif p < 20:
        base -= 0.05
    elif 30 <= p <= 70:
        base += 0.05
    return round(max(0.05, min(1.0, base)), 3)


def grade_score_of(div_yield, pos, dist, div_years, sector, payout=0.0):
    """0~100 综合分：派息概率 / 股息率 / 距低位 / 距高位 / 板块前景。"""
    prob = payout_prob_of(div_years, payout) * 100.0
    yld = min(max(div_yield, 0.0) / 8.0, 1.0) * 100.0
    low = (1.0 - min(max(pos, 0.0), 1.0)) * 100.0 if pos is not None else 50.0
    high = min(abs(dist) / 0.45, 1.0) * 100.0 if dist is not None else 50.0
    outlook = sector_outlook_of(sector) * 10.0
    return round(0.25 * prob + 0.25 * yld + 0.20 * low + 0.15 * high
                 + 0.15 * outlook, 1)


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
        # 2026-11-11：综合分 = 派息概率+股息率+距低位+距高位+板块前景；评级/排序全用它
        # 派息率 = 股息率 × PE（PE 取腾讯实时 f[39]）。实时 PE 偶发脏值（如某股 PE 瞬时上千），
        # 仅 0<PE<200 计入，否则置 0（不入「最高派息率」组、不污染评级）。
        _pe = float(q.get("pe") or 0)
        payout = round(div_yield * _pe, 1) if 0 < _pe < 200 else 0.0
        grade_score = grade_score_of(div_yield, pos, dist, years, sector, payout)
        grade = grade_of(grade_score)
        # 股息率低于银行定存才兜底压 B（入池底线 2.0% 实际不触发）
        if div_yield < BANK_DEPOSIT_YIELD and grade != "B":
            grade = "B"
        exp_ret, exp_days = expect_of(pos)
        amount = min(AMOUNT.get(grade, 0.0), capital * 0.15)
        # 稀释风险标记（2026-11-15 起）：银行结构性「分红≈再融资补资本」+ 非银行「频繁定增」。
        # 2026-11-15 修正：① 银行不再谎称「定增」——其稀释来自配股/可转债/永续债等再融资，
        #   标签改为诚实的「分红再融资」；② 标记仅文字描述、不使用装饰图标；③ 定增标记由
        #   data/_dilution_history.json 真实数据驱动（_dilution_feed.py 抓东财定向增发历史）。
        bare6 = code[2:] if len(code) > 6 else code
        is_bank = _is_bank(code, name, sector)
        dilution = is_bank or (bare6 in DILUTION_WATCH)
        flag = ""
        if dilution:
            flag = "银行·分红再融资" if is_bank else "定增频繁"
        if dilution:
            amount = amount * 0.6          # 限仓：压低建议仓位（单列，避免拖累组合）
        if EXCLUDE_DILUTION and dilution:
            continue                        # 兜底选项：直接剔除而非标记
        rows.append({
            "code": code, "name": name, "sector": sector, "flag": flag,
            "price": round(price, 2),
            "div_yield": round(div_yield, 2),
            "div_years": years,
            "pos60": None if pos is None else round(pos, 3),
            "dist52w": None if dist is None else round(dist, 3),
            "ma20": None if ma(snaps, 20) is None else round(ma(snaps, 20), 2),
            "score": score, "grade_score": grade_score, "grade": grade,
            "payout": payout, "payout_prob": payout_prob_of(years, payout),
            "dist_low": None if pos is None else round(1.0 - pos, 3),
            "dist_high": None if dist is None else round(abs(dist), 3),
            "sector_outlook": sector_outlook_of(sector),
            "state": state_of(pos, dist),
            "suggest_amount": round(amount, 0),
            "exp_ret_pct": exp_ret, "exp_days": exp_days,
            "tt_hint": tt_hint(pos),
            "stale_days": stale_days(snaps),
        })
    # 2026-11-11 用户需求⑥：按「派息概率+股息率+距低位+距高位+板块前景」综合分降序。
    # state 只作状态标签，不参与排序（用户指出 state 不一定对）；同分再按股息率降序。
    rows.sort(key=lambda r: (-r["grade_score"], -r["div_yield"]))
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
        "rows_all": rows,
    }


# ── 输出 ──────────────────────────────────────────────────────────────
def sep_line(text, width=92):
    """表格分组分隔线（高息线 5.0%）：`—— 文字 ———————…`"""
    t = "— %s " % text
    return t + "—" * max(0, width - len(t))


def print_table(res):
    rows = res["rows"]
    hdr = ("%-6s %-6s %-5s %7s %7s %6s %8s %5s %4s %9s %7s %5s"
           % ("名称", "代码", "板块", "现价", "股息率", "pos60", "距52高", "综合分", "级",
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
                 r["grade_score"], r["grade"], r["suggest_amount"], r["exp_ret_pct"],
                 r["exp_days"], r["state"] + (" " + r["flag"] if r.get("flag") else "")))


def to_markdown(res):
    L = ["## 高息 + 周期股埋伏候选（%s）" % res["generated_at"],
         "",
         "| 名称 | 代码 | 板块 | 现价 | 股息率 | pos60 | 距52周高 | 综合分 | 级 | 建议买入 | 预期(中位) | 预期持有 | 状态 |",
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
                    r["grade_score"], r["grade"], r["suggest_amount"], r["exp_ret_pct"],
                    r["exp_days"], r["state"] + (" " + r["flag"] if r.get("flag") else "")))
    L.append("")
    L.append("> 排序与评级口径（综合分 grade_score，2026-11-11）：派息概率25 + 股息率25 + "
             "距低位20 + 距高位15 + 板块前景15，降序排列；`state` 仅为状态标签不参与排序。"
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
                            r["suggest_amount"], r["exp_ret_pct"], r["exp_days"],
                 r["state"] + (" " + r["flag"] if r.get("flag") else "")))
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


# ── 高息精选跟踪（2026-11-09 用户需求）─────────────────────────────────
# 用户口径：① 选中太多不行，最多 5 只；② 选中后要观察很久——每隔 10 个交易日统计一次价格，
#   至少观察一年（250 交易日 ≈ 25+ 次快照）；③ 有更好的才替换，替换必须写记录。
SEL_FILE = os.path.join(DATA_DIR, "_dividend_selection.json")
TRACK_FILE = os.path.join(DATA_DIR, "_dividend_track.json")
REPL_LOG = os.path.join(DATA_DIR, "_dividend_replacements.jsonl")
TOP_SELECT = 5          # 精选组上限（综合分最高，长期跟踪）
TOP_YIELD = 5           # 最高股息率组上限
TOP_PAYOUT = 5          # 最高派息率组上限
TRACK_INTERVAL = 10     # 每隔 N 个交易日快照一次价格
REPLACE_MARGIN = 1.5    # 新候选得分须高出被换者这么多分才允许替换（防抖动）

# 高息精选三组（2026-11 用户需求）：track/replacements 换仓逻辑只作用于「精选」组；
# 另两组每次重算、跨组去重。写进 _dividend_selection.json.groups 供 APK 不猜标题/顺序。
PICK_GROUPS = [
    {"key": "精选",      "title": "💰 高息精选（综合分最高 · 入选后长期跟踪）", "sep": True},
    {"key": "最高股息",  "title": "📈 最高股息率", "sep": True},
    {"key": "最高派息率", "title": "💸 最高派息率", "sep": True},
]


def _read_json(p, dft):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return dft


def _write_json(p, obj):
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
        return True
    except Exception:  # noqa: BLE001
        return False


def _grade_rank(g):
    return {"S": 3, "A": 2}.get(g, 1 if g == "B" else 0)


def candidate_pool(rows):
    """精选候选池：S/A 级优先（B 级只在高息线以上才入池），组内按得分降序。"""
    pool = [r for r in rows
            if r.get("grade") in ("S", "A")
            or (r.get("grade") == "B" and (r.get("div_yield") or 0) >= HIGH_DIV_YIELD)]
    # 2026-11-11：精选按综合分降序（旧 _dividend_selection.json 无 grade_score 时回落 score）
    pool.sort(key=lambda r: -(r.get("grade_score")
                              if r.get("grade_score") is not None else (r.get("score") or 0)))
    return pool


def update_selection_and_track(res, log=None):
    """每日复盘后调用（守护 15:20 / --daily，午间 update_selection=False 仅刷新命中名单）：
    ① 维护「精选」组 ≤5 只——有更好的（得分高出 REPLACE_MARGIN）才换，换仓写 REPL_LOG；
    ② 每隔 TRACK_INTERVAL 个交易日对精选票快照一次价格（入选当天先记一笔）；
    ③ 派生「最高股息率 / 最高派息率」两组（每次重算、跨组去重、不持久化状态）；
    ④ picks 落盘 15 只带 group，groups 元信息供双端不猜标题/顺序。"""
    log = log or (lambda s: None)
    # 用全量命中池（保证「最高股息/最高派息率」在全池里挑，而非仅 top20）
    rows = res.get("rows_all") or res.get("rows") or []
    if not rows:
        return {"picks": [], "snapshots": 0, "note": "扫描结果为空，跳过"}
    today = str(res.get("data_date") or res.get("generated_at", "")[:10])
    sel = _read_json(SEL_FILE, {"picks": []})
    pool = candidate_pool(rows)
    all_by_code = {r["code"]: r for r in rows}

    # 兼容旧精选文件（无 grade_score）：换门槛回落到旧 score，避免第一天全量换仓
    def _gs(d):
        v = d.get("grade_score")
        return v if v is not None else (d.get("score") or 0)

    # ① 精选组（≤5，唯一持久化 since/entry_price；换仓/跟踪只作用于此组）
    def _is_sel(p):
        return p.get("group", "精选") == "精选"
    sel_sel = [p for p in (sel.get("picks") or []) if _is_sel(p)]
    picks = []
    for p in sel_sel:
        r = all_by_code.get(p.get("code"))
        if r is not None:
            picks.append({**p, "price": r.get("price"), "grade": r.get("grade"),
                          "score": r.get("score"), "grade_score": r.get("grade_score"),
                          "div_yield": r.get("div_yield"), "payout": r.get("payout"),
                          "flag": r.get("flag", ""), "group": "精选"})
    held = {p["code"] for p in picks}
    for r in pool:
        if len(picks) >= TOP_SELECT:
            break
        if r["code"] not in held:
            picks.append({"code": r["code"], "name": r.get("name", ""), "grade": r.get("grade", ""),
                          "score": r.get("score"), "grade_score": r.get("grade_score"),
                          "div_yield": r.get("div_yield"), "payout": r.get("payout"),
                          "flag": r.get("flag", ""), "price": r.get("price"), "since": today,
                          "entry_price": r.get("price"), "group": "精选"})
            held.add(r["code"])

    # ② 替换（仅精选组，保持原逻辑；换入项补 "group":"精选"）
    if len(picks) == TOP_SELECT and pool:
        worst_i = min(range(len(picks)), key=lambda i: _gs(picks[i]))
        worst = picks[worst_i]
        cand = pool[0]
        if cand["code"] not in held and _gs(cand) >= _gs(worst) + REPLACE_MARGIN:
            rec = {"date": today,
                   "out": {k: worst.get(k) for k in ("code", "name", "grade", "grade_score")},
                   "in": {k: cand.get(k) for k in ("code", "name", "grade", "grade_score")},
                   "out_since": worst.get("since"),
                   "reason": "候选综合分 %.1f 高出现任最低 %.1f（≥%.1f 防抖线才换）"
                             % (_gs(cand), _gs(worst), REPLACE_MARGIN)}
            picks[worst_i] = {"code": cand["code"], "name": cand.get("name", ""),
                              "grade": cand.get("grade", ""), "score": cand.get("score"),
                              "grade_score": cand.get("grade_score"),
                              "div_yield": cand.get("div_yield"), "payout": cand.get("payout"),
                              "flag": cand.get("flag", ""), "price": cand.get("price"), "since": today,
                              "entry_price": cand.get("price"), "group": "精选"}
            try:
                with open(REPL_LOG, "a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                log("  高息精选换仓：%s → %s（%s）"
                    % (worst.get("name"), cand.get("name"), rec["reason"]))
            except OSError:
                pass
    extra = _derived_groups(rows, set(held))
    if picks != sel_sel:
        sel = {"updated": today, "picks": picks + extra, "groups": PICK_GROUPS}
        _write_json(SEL_FILE, sel)

    # ③ 每 10 个交易日快照一次价格（只快照精选组 5 只）
    trk = _read_json(TRACK_FILE, {"snapshots": []})
    snaps = trk.get("snapshots") or []
    tdates = []
    try:
        import _kline_store as _KS
        _idx = ((_KS.load_store() or {}).get("sh000001") or {}).get("snaps") or []
        tdates = [str(s.get("date") or "") for s in _idx if s.get("date")]
    except Exception:  # noqa: BLE001
        tdates = []
    if not snaps:
        need = True
    elif today in tdates and str(snaps[-1].get("date")) in tdates:
        need = (tdates.index(today) - tdates.index(str(snaps[-1]["date"]))) >= TRACK_INTERVAL
    else:
        need = True   # 交易日历缺失时宁可多记
    if need and picks:
        snap = {"date": today, "prices": {}}
        for p in picks:
            r = all_by_code.get(p["code"])
            snap["prices"][p["code"]] = {"name": p.get("name", ""),
                                         "price": None if r is None else r.get("price")}
        snaps.append(snap)
        _write_json(TRACK_FILE, {"snapshots": snaps})
        log("  高息精选第 %d 次跟踪快照（每 %d 交易日一次，长期观察）" % (len(snaps), TRACK_INTERVAL))
    return {"picks": picks + extra, "snapshots": len(snaps)}


def _derived_groups(rows, used):
    """派生「最高股息率 / 最高派息率」两组（每次重算、跨组去重、不持久化状态）。"""
    extra = []
    dy = sorted((r for r in rows if r["code"] not in used),
                key=lambda r: -(r.get("div_yield") or 0.0))
    for r in dy[:TOP_YIELD]:
        extra.append({"code": r["code"], "name": r.get("name", ""), "grade": r.get("grade", ""),
                      "score": r.get("score"), "grade_score": r.get("grade_score"),
                      "div_yield": r.get("div_yield"), "payout": r.get("payout"),
                      "flag": r.get("flag", ""), "price": r.get("price"), "group": "最高股息"})
        used.add(r["code"])
    po = sorted((r for r in rows if r["code"] not in used and (r.get("payout") or 0) > 0),
                key=lambda r: -(r.get("payout") or 0.0))
    for r in po[:TOP_PAYOUT]:
        extra.append({"code": r["code"], "name": r.get("name", ""), "grade": r.get("grade", ""),
                      "score": r.get("score"), "grade_score": r.get("grade_score"),
                      "div_yield": r.get("div_yield"), "payout": r.get("payout"),
                      "flag": r.get("flag", ""), "price": r.get("price"), "group": "最高派息率"})
        used.add(r["code"])
    return extra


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


def run_daily(capital=100000.0, top=20, upload_file=True, use_dag=True,
              update_selection=True, log=None):
    """守护 15:20 / 午间 11:35 用：优先走 DAG → 兜底直接 scan → 上传。

    午间统计传 update_selection=False：只刷新命中名单（midday 价）并上传，不写精选/
    跟踪快照（快照只在 15:20 收盘发生），picks 仍取上次收盘口径。
    返回 {"res": dict, "uploaded": bool, "via": "dag"|"scan"}。
    """
    log = log or (lambda s: None)
    _refresh_dilution_feed()   # 高息扫描同进程自动保鲜定增名单（今日已刷则跳过）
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
    # 2026-11-09 用户需求：精选 ≤5 只 + 每 10 交易日跟踪 + 换仓写记录（失败不阻塞上传）
    # 午间统计（update_selection=False）跳过精选/跟踪，只刷新命中名单。
    if update_selection:
        try:
            st = update_selection_and_track(res, log=log)
            log("  高息精选 %d 只（跟踪快照累计 %d 次）" % (len(st.get("picks") or []), st.get("snapshots") or 0))
        except Exception as e:  # noqa: BLE001
            log("  高息精选跟踪失败（不阻塞）：%s %s" % (type(e).__name__, e))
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

    _refresh_dilution_feed()   # 08:10 每日任务同进程保鲜定增名单（今日已刷则跳过）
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
