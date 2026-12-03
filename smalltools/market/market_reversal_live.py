# -*- coding: utf-8 -*-
"""market_reversal_live.py - 放量反转实时检测（只读；只写 data/_stats/*.json）"""
import argparse
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
from datetime import datetime

# 2026-12-02：搬到 market/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = TOOLS
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT


TARGETS = [
    ("sh000001", "上证指数", "指数"),
    ("sz399001", "深证成指", "指数"),
    ("sh000688", "科创50", "指数"),
    ("sz399006", "创业板指", "指数"),
    ("sh000300", "沪深300", "指数"),
    ("sh510500", "中证500ETF南方", "宽基ETF"),
    ("sh510050", "上证50ETF华夏", "宽基ETF"),
    ("sz159915", "创业板ETF易方达", "宽基ETF"),
]

WEB_NEWS_20261127 = [
    {"title": "国常会：完善资本市场稳市机制，发挥国家队稳市作用，优化汇金类平准基金功能，谋划增量政策", "source": "新华社/中国金融信息网", "url": "https://m.cnfin.com/yw-lb//zixun/20261127/4501353_1.html", "kind": "政策利好", "summary": "交易时段罕见发布通稿；一个月内二次提及资本市场，稳市转向制度化。"},
    {"title": "A股放量反攻：三市成交2.02万亿、放量6913亿；5382只涨、426涨停、零跌停", "source": "中国金融信息网", "url": "https://m.cnfin.com/yw-lb//zixun/20261127/4501353_1.html", "kind": "量价广度", "summary": "资金净流入约1163.87亿，普涨格局。"},
    {"title": "半导体/算力/华为产业链领涨，科创50涨15.07%、创业板指涨11.61%", "source": "广州日报大洋网", "url": "https://news.dayoo.com/finance/202611/27/171077_55028168.htm", "kind": "板块催化", "summary": "芯片、算力硬件多股涨停。"},
    {"title": "券商解读国常会稳市定调：增量资金入市、流动性保障、制度改革组合拳", "source": "中国基金报", "url": "https://www.chnfund.com/article/AR10648a6d-9c1f-c80b-d391-3a252ecf9aab", "kind": "政策解读", "summary": "风险偏好修复，前期调整充分的科技成长弹性最大。"},
    {"title": "本地缓存：稳市政策与算力共振 科创50ETF易方达涨14.41%", "source": "smalltools/_records/_news_accum_20261127.jsonl", "url": "", "kind": "本地缓存", "summary": "14:26抓取，同日含国常会、中长期资金入市条目。"},
]

TEAM_NEWS_20261127 = [
 {"title":"国常会盘中部署资本市场：一个月内两次提及，首提国家队稳市，优化中央汇金类平准基金，引导保险/年金/社保中长期资金入市","source":"team-lead/web_search","url":"https://news.qq.com/rain/a/20261127A0BRCO00","kind":"政策超预期","summary":"稳市从应急托底转为制度化安排，盘中通稿释放明确稳预期信号。"},
 {"title":"指数全线爆发：上证+3.73%(3606.49)、深证+7.24%、创业板+11.61%、科创50+15.07%(历史第三高单日)、北证50+13.21%","source":"team-lead/web_search","url":"https://www.toutiao.com/article/7712764458326327842/","kind":"指数行情","summary":"双创弹性最大，科创50单日涨幅跻身历史前三。"},
 {"title":"成交2.02万亿，较前日放量近7000亿(+52%)；5382只上涨、439只涨停，仅181只下跌","source":"team-lead/web_search","url":"https://m.cnfin.com/yw-lb//zixun/20261127/4501353_1.html","kind":"量价广度","summary":"普涨格局，赚钱效应集中释放。"},
 {"title":"催化叠加：第23届中国国际半导体博览会 + 1-10月电子行业工业利润同比增1倍(AI算力带动存储芯片)","source":"team-lead/web_search","url":"","kind":"产业催化","summary":"产业景气与政策共振，科技成长领涨。"},
 {"title":"半导体掀涨停潮：先进封装/国产算力/CPO/人形机器人集体走强，银行煤炭逆势下跌","source":"team-lead/web_search","url":"https://news.dayoo.com/finance/202611/27/171077_55028168.htm","kind":"板块结构","summary":"资金从红利防御切向超跌科技成长，风格切换明确。"},
]

LOCAL_NEWS_KEYS = ("利好", "稳市", "国常会", "算力", "半导体", "国产替代", "科创", "政策", "反弹", "大涨", "汇金", "中长期资金")


def load_store():
    try:
        from kline import kline_store as K 
        return K.load_store()
    except Exception:
        with open(os.path.join(ROOT, "data", "kline_store.json"), "r", encoding="utf-8") as f:
            return json.load(f)


def _mean(vals):
    return sum(vals) / float(len(vals)) if vals else None


def _idx_at(bars, asof):
    hit = None
    for i in range(len(bars) - 1, -1, -1):
        if str(bars[i].get("date", "")) <= asof:
            hit = i
            break
    return hit


def detect_one(bars, asof):
    i = _idx_at(bars, asof)
    if i is None or i < 30:
        return None
    s, prev = bars[i], bars[i - 1]
    date = str(s.get("date", ""))
    closes = [float(x["close"]) for x in bars[: i + 1]]
    vols = [float(x.get("volume") or 0) for x in bars[: i + 1]]
    v20 = _mean(vols[-21:-1]) if len(vols[:-1]) >= 20 else None
    vr20 = s["volume"] / v20 if v20 else None
    vr1 = s["volume"] / prev["volume"] if prev.get("volume") else None
    rng = float(s["high"]) - float(s["low"])
    clpos = (float(s["close"]) - float(s["low"])) / rng * 100.0 if rng > 0 else 50.0
    chg = s.get("changePct")
    if chg is None:
        chg = (float(s["close"]) / float(prev["close"]) - 1.0) * 100.0
    chg = float(chg)
    ma5 = _mean(closes[-5:])
    ma20 = _mean(closes[-20:])
    pre_closes = closes[:-1]
    pre_ma20 = _mean(pre_closes[-20:]) if len(pre_closes) >= 20 else None
    pre_r5 = (float(prev["close"]) / float(bars[i - 6]["close"]) - 1.0) * 100.0 if i >= 6 else None
    hi20 = max(float(x["high"]) for x in bars[i - 20 : i])
    pre_dist20hi = (float(prev["close"]) / hi20 - 1.0) * 100.0
    down_context = bool((pre_r5 is not None and pre_r5 <= -3.0) or (pre_ma20 is not None and float(prev["close"]) < pre_ma20) or pre_dist20hi <= -4.0)
    vol_confirm = bool((vr20 is not None and vr20 >= 1.5) or (vr1 is not None and vr20 is not None and vr1 >= 1.35 and vr20 >= 1.25))
    lows = [float(x["low"]) for x in bars]
    no_new_low3 = min(lows[-3:]) >= min(lows[-6:-3]) if len(lows) >= 6 else False
    v3 = vols[-3:]
    base3 = _mean(vols[max(0, i - 23) : i - 3])
    vol_dry3 = bool(base3 and all(v < base3 for v in v3))
    tags = []
    if down_context and chg >= 2.0 and vol_confirm and clpos >= 70.0:
        tags.append("放量长阳")
    if chg <= -2.0 and vol_confirm:
        tags.append("放量长阴恐慌")
    if down_context and vol_dry3 and no_new_low3:
        tags.append("缩量止跌")
    if ma5 is not None and float(s["close"]) > ma5:
        tags.append("站回MA5")
    score = 0
    if down_context:
        score += 20
    if chg >= 2.0:
        score += min(30, int(round(chg / 15.0 * 30)))
    if vol_confirm:
        score += 25
    if clpos >= 70.0:
        score += 15
    if ma5 is not None and float(s["close"]) > ma5:
        score += 10
    if no_new_low3:
        score += 5
    score = min(100, score)
    if score >= 80 and "放量长阳" in tags:
        level = "强反转确认"
    elif score >= 60 and "放量长阳" in tags:
        level = "反转确认"
    elif score >= 40:
        level = "弱信号/观察"
    else:
        level = "无信号"
    return {
        "date": date, "fresh": date == asof,
        "close": round(float(s["close"]), 4), "chg_pct": round(chg, 2),
        "volume": round(float(s.get("volume") or 0), 2),
        "vol_ratio20": round(vr20, 3) if vr20 is not None else None,
        "vol_ratio_prev": round(vr1, 3) if vr1 is not None else None,
        "close_position_pct": round(clpos, 1),
        "ma5": round(ma5, 4) if ma5 is not None else None,
        "ma20": round(ma20, 4) if ma20 is not None else None,
        "pre_day_r5_pct": round(pre_r5, 2) if pre_r5 is not None else None,
        "pre_day_vs_ma20_pct": round((float(prev["close"]) / pre_ma20 - 1.0) * 100.0, 2) if pre_ma20 else None,
        "down_context": down_context, "vol_confirm": vol_confirm, "no_new_low_3d": no_new_low3,
        "signals": tags, "reversal_confirmed": level in ("强反转确认", "反转确认"),
        "strength": score, "level": level,
    }


def node_and_position(signals):
    fresh = [x for x in signals if x and x.get("fresh")]
    strong = [x for x in fresh if x["level"] == "强反转确认"]
    confirm = [x for x in fresh if x.get("reversal_confirmed")]
    panic = [x for x in fresh if "放量长阴恐慌" in x["signals"]]
    if len(strong) >= 3:
        return {"node": "B反起点（A杀后全市场放量长阳确认）", "position_pct": "3~5成", "position_num": 40,
                "plan": "首笔≤3成（核心龙头首板/反包低吸），确认三天不新低且梯队成型后加至5成；不追长阳上沿。"}
    if len(confirm) >= 2:
        return {"node": "B反早期（部分指数放量确认）", "position_pct": "2~3成", "position_num": 25,
                "plan": "只做核心龙头首板/反包，等多数指数共振放量再加。"}
    if panic:
        return {"node": "A杀恐慌（放量长阴，次日观察反转）", "position_pct": "0~2成", "position_num": 10,
                "plan": "不接飞刀，等次日长阳或缩量止跌确认。"}
    return {"node": "震荡/无明确反转节点", "position_pct": "0~2成", "position_num": 10,
            "plan": "等待放量长阳或缩量止跌信号。"}


def collect_news(asof, news_file=None):
    out = []
    if news_file and os.path.exists(news_file):
        with open(news_file, "r", encoding="utf-8") as f:
            loaded = json.load(f)
        out.extend(loaded if isinstance(loaded, list) else [loaded])
    elif asof == "2026-11-27":
        out.extend(WEB_NEWS_20261127)
        out.extend(TEAM_NEWS_20261127)
    local = os.path.join(ROOT, "smalltools", "_records", "_news_accum_" + asof.replace("-", "") + ".jsonl")
    if os.path.exists(local):
        with open(local, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except Exception:
                    continue
                text = str(row.get("x", ""))
                if any(k in text for k in LOCAL_NEWS_KEYS):
                    sep = chr(124)
                    out.append({"title": text.split(sep, 1)[-1] if sep in text else text,
                                "source": "本地新闻缓存", "url": "", "kind": "本地缓存",
                                "summary": row.get("t", "")})
    return out


def main():
    ap = argparse.ArgumentParser(description="底部反转/放量长阳实时检测")
    ap.add_argument("--asof", default="2026-11-27")
    ap.add_argument("--out", default=None)
    ap.add_argument("--news-file", default=None)
    args = ap.parse_args()
    asof = args.asof
    out = args.out or os.path.join(ROOT, "data", "_stats", "market_reversal_" + asof.replace("-", "") + ".json")
    store = load_store()
    signals = []
    for code, name, kind in TARGETS:
        row = store.get(code)
        if not row or not row.get("snaps"):
            signals.append({"code": code, "name": name, "kind": kind, "date": None, "fresh": False, "level": "无数据", "signals": [], "note": "kline_store无此标的"})
            continue
        sig = detect_one(row["snaps"], asof) or {"date": None, "fresh": False, "level": "数据不足", "signals": [], "note": "有效K线不足30根"}
        sig["code"] = code
        sig["name"] = name
        sig["kind"] = kind
        if not sig["fresh"] and not sig.get("note"):
            sig["note"] = "数据只到 " + str(sig.get("date")) + "，未更新到 " + asof
        signals.append(sig)
    dec = node_and_position(signals)
    news = collect_news(asof, args.news_file)
    result = {
        "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "asof": asof,
        "signals": signals,
        "node": dec["node"],
        "position_pct": dec["position_pct"],
        "position_num": dec["position_num"],
        "position_plan": dec["plan"],
        "market_breadth": {"turnover_yi": 20173, "turnover_delta_yi": 6913, "turnover_delta_pct": 52, "up_count": 5382, "down_count": 181,
                           "limit_up_count": 439, "limit_down_count": 0, "source": "web_search 2026-11-28 / 中国金融信息网"},
        "no_kline_indices": [{"name": "北证50", "chg_pct": 13.21, "source": "team-lead新闻，kline_store无北证50K线，不参与信号检测"}],
        "news": news,
        "news_hit": bool(news),
        "catalyst": "11-27午间国常会稳市部署（一月内两次、首提国家队稳市/汇金平准基金/中长期资金入市）+ 第23届半导体博览会 + 1-10月电子行业利润同比翻倍；科创50 +15.07%（历史第三高单日）、北证50 +13.21%（无K线，仅新闻口径）；先进封装/国产算力/CPO/人形机器人领涨，银行煤炭逆势跌",
        "note": ("放量口径：vr20=当日量/前20日均量，vr_prev=当日量/前一日量；指数聚合量近20日基数已偏高，vr20多在1.3~1.4，"
                 "故确认采用vr20>=1.5或(vr_prev>=1.35且vr20>=1.25)，并用全市场成交额2.02万亿(环比+6913亿)交叉验证。"
                 "11-27放量长阳在国常会午间通稿后盘中即可实时感知，收盘量价确认最强；按core-leader-hunter节点口径属A杀后B反起点，"
                 "首笔≤3成、三天不新低后加至5成，不追长阳上沿。形态参考reversal-bottom-pattern：实体收在当日振幅95%以上，非长上影诱多。"),
    }
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print("OUT=" + out)
    for s in signals:
        if s["fresh"]:
            print(s["code"], s["name"], "chg", s["chg_pct"], "vr20", s["vol_ratio20"], "vr1", s["vol_ratio_prev"],
                  "score", s["strength"], s["level"], ",".join(s["signals"]))
        else:
            print(s["code"], s["name"], "SKIP", s.get("note", ""))
    print("NODE=" + result["node"] + " POS=" + result["position_pct"] + " NEWS=" + str(len(news)))


if __name__ == "__main__":
    main()
