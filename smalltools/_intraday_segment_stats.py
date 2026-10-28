# -*- coding: utf-8 -*-
"""
日内分时时段统计
================
统计每个交易日 高点 / 低点 落在哪个 30 分钟时段、低点回收时长，
提炼「做T / 反T 时段建议」。

A股 30 分钟时段划分（8 段）：
  seg0 09:30-10:00  seg1 10:00-10:30  seg2 10:30-11:00  seg3 11:00-11:30
  seg4 13:00-13:30  seg5 13:30-14:00  seg6 14:00-14:30  seg7 14:30-15:00

数据源（按优先级，自动回退）：
  1) 腾讯历史 30 分钟 K 线  fqkline/get?param=CODE,m30,...   （部分网络被 WAF 拦截）
  2) 东方财富 30 分钟 K 线  push2his ... klt=30               （部分环境被墙）
  3) 本地 JSON（--from-json）：由 APK/其他来源导出的 30 分钟 K 线
  4) 腾讯当日 1 分钟分时（--demo）：仅当天，用于验证统计逻辑

指标定义：
  - 低点时段：当日最低价落在的 30 分钟段。
  - 高点时段：当日最高价落在的 30 分钟段。
  - 低点回收时长：自低点段起，到收盘价首次收复
        low + RECOVER_FRAC*(high-low)  （默认 50% 当日振幅）
    所经历的 30 分钟段数；若全天未收复，记到收盘剩余段数。
  - 当日回收率：低点后当天内收复的比例。

用法：
  # 全量回测（需在能访问历史分钟数据的环境运行）
  python smalltools/_intraday_segment_stats.py --codes sh600000,sz000001 --beg 20200101 --end 20261024
  # 单日逻辑验证（本沙箱可用）
  python smalltools/_intraday_segment_stats.py --demo --codes sh600000,sz000001,sh601398
  # 用 APK/本地导出的 30 分钟数据
  python smalltools/_intraday_segment_stats.py --from-json data/_m30.json
"""
import sys
import os
import json
import argparse

try:
    import requests
    HAVE_REQUESTS = True
except Exception:  # noqa: BLE001
    HAVE_REQUESTS = False

SEG_LABELS = ["09:30-10:00", "10:00-10:30", "10:30-11:00", "11:00-11:30",
              "13:00-13:30", "13:30-14:00", "14:00-14:30", "14:30-15:00"]
RECOVER_FRAC = 0.5  # 低点回收阈值：收复 50% 当日振幅算“回收”

PX = {"http": None, "https": None}
HDR = {"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"}


def seg_of(hhmm):
    """930/1000/1430 -> 0..7"""
    h = hhmm // 100
    m = hhmm % 100
    if h < 12:
        base = 9 * 60 + 30
        idx = ((h * 60 + m) - base) // 30
    else:
        base = 13 * 60
        idx = 4 + ((h * 60 + m) - base) // 30
    return max(0, min(7, idx))


def _parse_time(raw):
    """'2026-10-24 14:30' -> (day='20261024', hhmm=1430)"""
    raw = raw.strip()
    if " " in raw:
        dp, tp = raw.split(" ")
    else:
        dp, tp = raw[:8], raw[8:12]
    day = dp.replace("-", "").replace("/", "")[:8]
    tp = tp.replace(":", "")
    hhmm = int(tp[:4]) if tp[:4].isdigit() else 0
    return day, hhmm


# ───────────────────────── 数据获取 ─────────────────────────
def fetch_30m_tencent(code, beg, end):
    if not HAVE_REQUESTS:
        return None
    url = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
    p = {"param": f"{code},m30,{beg},{end},3000"}
    try:
        r = requests.get(url, params=p, timeout=15, headers=HDR, proxies=PX)
        if r.status_code != 200:
            return None
        node = (r.json().get("data") or {}).get(code) or {}
        rows = node.get("qfqm30") or node.get("m30") or []
        out = []
        for x in rows:
            day, hhmm = _parse_time(x[0])
            out.append({"day": day, "seg": seg_of(hhmm),
                        "o": float(x[1]), "c": float(x[2]),
                        "h": float(x[3]), "l": float(x[4]), "v": float(x[5])})
        return out
    except Exception as e:  # noqa: BLE001
        sys.stderr.write(f"[warn] tencent m30 {code}: {e}\n")
        return None


def fetch_30m_eastmoney(secid, beg, end):
    if not HAVE_REQUESTS:
        return None
    url = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
    p = {"secid": secid, "ut": "fa5fd1943c7b386f172d6893dbfba10b",
         "fields1": "f1,f2,f3,f4,f5,f6",
         "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
         "klt": "30", "fqt": "1", "beg": beg, "end": end}
    try:
        r = requests.get(url, params=p, timeout=15, headers=HDR, proxies=PX)
        d = r.json()
        kl = (d.get("data") or {}).get("klines") or []
        out = []
        for line in kl:
            parts = line.split(",")
            day, hhmm = _parse_time(parts[0])
            out.append({"day": day, "seg": seg_of(hhmm),
                        "o": float(parts[1]), "c": float(parts[2]),
                        "h": float(parts[3]), "l": float(parts[4]), "v": float(parts[5])})
        return out
    except Exception as e:  # noqa: BLE001
        sys.stderr.write(f"[warn] eastmoney m30 {secid}: {e}\n")
        return None


def fetch_minute_today(code):
    """腾讯当日 1 分钟分时（minute/query），仅当天，用于 --demo。"""
    if not HAVE_REQUESTS:
        return None
    url = f"https://web.ifzq.gtimg.cn/appstock/app/minute/query?code={code}"
    try:
        r = requests.get(url, timeout=15, headers=HDR, proxies=PX)
        d = r.json()
        arr = d.get("data", {}).get(code, {}).get("data", {}).get("data", [])
        bars = []
        for s in arr:
            parts = s.split()
            if len(parts) < 2:
                continue
            hhmm = int(parts[0])
            price = float(parts[1])
            bars.append((hhmm, price))
        return bars
    except Exception as e:  # noqa: BLE001
        sys.stderr.write(f"[warn] minute/query {code}: {e}\n")
        return None


def minute_to_30m(bars):
    buckets = {}
    for hhmm, price in bars:
        seg = seg_of(hhmm)
        b = buckets.setdefault(seg, {"o": price, "h": price, "l": price, "c": price})
        b["h"] = max(b["h"], price)
        b["l"] = min(b["l"], price)
        b["c"] = price
    out = []
    for seg in sorted(buckets):
        b = buckets[seg]
        out.append({"day": "demo", "seg": seg,
                    "o": b["o"], "h": b["h"], "l": b["l"], "c": b["c"]})
    return out


# ───────────────────────── 统计核心 ─────────────────────────
def analyze_30m(bars):
    """按交易日聚合，返回每日一条记录。"""
    days = {}
    for b in bars:
        days.setdefault(b["day"], []).append(b)
    daily = []
    for day, bs in days.items():
        bs.sort(key=lambda x: x["seg"])
        dlow = min(b["l"] for b in bs)
        dhigh = max(b["h"] for b in bs)
        low_seg = low_idx = None
        for i, b in enumerate(bs):
            if abs(b["l"] - dlow) < 1e-9:
                low_seg, low_idx = b["seg"], i
                break
        high_seg = None
        for b in bs:
            if abs(b["h"] - dhigh) < 1e-9:
                high_seg = b["seg"]
                break
        recover_level = dlow + RECOVER_FRAC * (dhigh - dlow) if dhigh > dlow else dlow
        rec_bars = None
        recovered = False
        for j in range(low_idx, len(bs)):
            if bs[j]["c"] >= recover_level:
                rec_bars, recovered = j - low_idx, True
                break
        if rec_bars is None:
            rec_bars = len(bs) - 1 - low_idx
        daily.append({"day": day, "low_seg": low_seg, "high_seg": high_seg,
                      "rec_bars": rec_bars, "recovered": recovered,
                      "dlow": dlow, "dhigh": dhigh})
    return daily


def aggregate(daily_list):
    low_cnt = [0] * 8
    high_cnt = [0] * 8
    rec_sum = [0] * 8
    rec_n = [0] * 8
    rec_ok = [0] * 8
    for d in daily_list:
        if d["low_seg"] is not None:
            s = d["low_seg"]
            low_cnt[s] += 1
            rec_sum[s] += d["rec_bars"]
            rec_n[s] += 1
            if d["recovered"]:
                rec_ok[s] += 1
        if d["high_seg"] is not None:
            high_cnt[d["high_seg"]] += 1
    low_n = sum(low_cnt)
    high_n = sum(high_cnt)
    return {"n": len(daily_list), "low_n": low_n, "high_n": high_n,
            "low_cnt": low_cnt, "high_cnt": high_cnt,
            "rec_avg": [(rec_sum[i] / rec_n[i]) if rec_n[i] else 0 for i in range(8)],
            "rec_ok": [(rec_ok[i] / rec_n[i]) if rec_n[i] else 0 for i in range(8)]}


def advice(agg):
    tips = []
    if agg["n"] == 0:
        return ["样本为 0，无法给出建议"]
    ln = agg["low_n"]
    hn = agg["high_n"]
    morn_low, aft_low = sum(agg["low_cnt"][:4]), sum(agg["low_cnt"][4:])
    morn_high, aft_high = sum(agg["high_cnt"][:4]), sum(agg["high_cnt"][4:])
    if ln:
        if aft_low > morn_low * 1.3:
            tips.append("低点偏下午/尾盘（%.0f%% 在 13:00 后）：反T买回、日内低吸挂单宜放 13:30 之后，尤其 14:30-15:00 段。" % (aft_low / ln * 100))
        elif morn_low > aft_low * 1.3:
            tips.append("低点偏上午（%.0f%% 在 11:30 前）：早盘惯性下杀常见，低吸可等 10:00-11:30 段。" % (morn_low / ln * 100))
    if hn:
        if morn_high > aft_high * 1.3:
            tips.append("高点偏上午（%.0f%% 在 11:30 前）：做T「卖高」宜放 09:30-11:30，尾盘追高胜率偏低。" % (morn_high / hn * 100))
        elif aft_high > morn_high * 1.3:
            tips.append("高点偏下午（%.0f%% 在 13:00 后）：做T卖点可延后到 13:30-15:00。" % (aft_high / hn * 100))
    avg_rec = (sum(agg["rec_avg"][i] * agg["low_cnt"][i] for i in range(8)) / ln) if ln else 0
    tips.append("低点后平均 %.1f 个 30 分钟收复 50%% 振幅（全天 8 段）：≤2 段=V 型快收，可日内了结；≥6 段=低点在尾盘才现或全天弱势，反T需谨慎。" % avg_rec)
    return tips


def print_table(name, agg):
    print(f"\n=== {name}  (n={agg['n']} 交易日, 低点样本 {agg['low_n']}, 高点样本 {agg['high_n']}) ===")
    print("时段     " + " ".join(f"{SEG_LABELS[i]:>11}" for i in range(8)))
    lp = [f"{(agg['low_cnt'][i] / agg['low_n'] * 100) if agg['low_n'] else 0:>10.1f}%" for i in range(8)]
    hp = [f"{(agg['high_cnt'][i] / agg['high_n'] * 100) if agg['high_n'] else 0:>10.1f}%" for i in range(8)]
    print("低点%    " + " ".join(lp))
    print("高点%    " + " ".join(hp))
    print("回收均段 " + " ".join(f"{agg['rec_avg'][i]:>11.1f}" for i in range(8)))
    print("当日回收 " + " ".join(f"{agg['rec_ok'][i] * 100:>10.0f}%" for i in range(8)))
    for t in advice(agg):
        print("  • " + t)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--codes", default="sh600000,sz000001,sh601398")
    ap.add_argument("--beg", default="20250101")
    ap.add_argument("--end", default="20261024")
    ap.add_argument("--demo", action="store_true", help="用腾讯当日1分钟分时做单日逻辑验证")
    ap.add_argument("--from-json", help="从本地JSON读取30分钟K线（{code:[{day,seg,o,h,l,c}]}]）")
    ap.add_argument("--md", help="输出经验笔记片段到此 md 文件（追加）")
    ap.add_argument("--json-out", help="输出聚合 JSON")
    args = ap.parse_args()

    codes = [c.strip() for c in args.codes.split(",") if c.strip()]
    overall = []
    for code in codes:
        bars = None
        if args.from_json:
            with open(args.from_json, encoding="utf-8") as f:
                data = json.load(f)
            bars = data.get(code)
        elif args.demo:
            mb = fetch_minute_today(code)
            if mb:
                bars = minute_to_30m(mb)
        else:
            bars = fetch_30m_tencent(code, args.beg, args.end)
            if not bars:
                secid = ("1." if code.startswith("sh") else "0.") + code[2:]
                bars = fetch_30m_eastmoney(secid, args.beg, args.end)
        if not bars:
            print(f"[skip] {code}: 无数据（历史30分钟源被网络拦截？用 --demo 或 --from-json）")
            continue
        daily = analyze_30m(bars)
        agg = aggregate(daily)
        overall.extend(daily)
        print_table(code, agg)
        if args.md:
            with open(args.md, "a", encoding="utf-8") as f:
                f.write(f"\n#### {code}（单日样例 {daily[0]['day'] if daily else ''}）\n")
                f.write("时段 " + " | ".join(SEG_LABELS) + "\n")
                f.write("低点% " + " | ".join(f"{(agg['low_cnt'][i]/agg['low_n']*100) if agg['low_n'] else 0:.0f}" for i in range(8)) + "\n")
                f.write("高点% " + " | ".join(f"{(agg['high_cnt'][i]/agg['high_n']*100) if agg['high_n'] else 0:.0f}" for i in range(8)) + "\n")

    if overall:
        print_table("汇总(全部)", aggregate(overall))
    print("\n注：历史30分钟K线在部分网络环境被 WAF/防火墙拦截；"
          "可改用 --demo（单日验证）或 --from-json（APK/其他来源导出）运行全量回测。")


if __name__ == "__main__":
    main()
