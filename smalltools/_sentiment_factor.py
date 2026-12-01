# -*- coding: utf-8 -*-
"""
中文财经新闻情绪因子（L5 事件因子增强，技术栈落地项）
========================================================================
方法论（对应建议技术栈「BERT 中文财经新闻情感分析」）：

- **默认：轻量金融词典打分**（无需模型/网络，毫秒级，可日级扫全量新闻池）。
  覆盖 A股常见多空措辞 + 否定词 + 程度副词，输出单条情绪分 ∈ [-1, 1]。
- **可热插拔真实 BERT**：设环境变量 SENTIMENT_BERT=1 且装了 transformers +
  可用中文金融 BERT（如 finbert-zh / IDEA-CCNL/Erlangshen 等），自动切换为
  BERT 编码（取 [CLS] 过一层线性头或复用预训练情感头）。缺依赖时**静默回落**
  到词典，绝不影响守护运行。

聚合：把新闻按「提及股票」映射到个股，取近 N 日情绪**加权均值**（新权重高）
      + 命中条数，作为 L5 事件因子的「舆情」子分。

集成点（下一步接 quant_pick DAG 的 L5 节点）：
  build_sentiment_ev_map(news_items, code_name_map) -> {code: float}
  直接并入 _publish_candidates 的 ev_map（与机构保送/事件库同口径相加/取大）。

新闻条目格式（与 _offhour_watch._records/_offhour_news_pool.jsonl 对齐）：
  {"title": str, "body": str, "ts": "YYYY-MM-DD HH:MM", "codes": [..]可选}

用法：
  python _sentiment_factor.py --selftest        # 词典极性自检
  python _sentiment_factor.py --score "央行降准利好银行股"
"""
import os
import re
import sys
import json
import math
import datetime as _dt
from collections import defaultdict

# ── 金融情绪词典（可继续扩充）────────────────────────────────────────────
# 正向：业绩/政策/资金利好类
POS_WORDS = {
    "利好", "大涨", "涨停", "涨停板", "暴涨", "拉升", "上行", "反弹", "回暖", "增长",
    "高增", "倍增", "扭亏", "盈利", "净利润", "营收", "超预期", "预增", "中标", "签约",
    "增持", "回购", "举牌", "入通", "纳入", "扩容", "降准", "降息", "宽松", "扶持",
    "补贴", "订单", "放量", "突破", "创新高", "困境反转", "困境", "拐点", "景气", "供不应求",
    "扩产", "投产", "获批", "获批上市", "大单", "加仓", "净买入", "资金流入", "主力流入",
}
# 负向：业绩/政策/风险利空类
NEG_WORDS = {
    "利空", "大跌", "跌停", "暴跌", "重挫", "下挫", "下滑", "回落", "回调", "破位",
    "亏损", "预亏", "减值", "商誉减值", "爆雷", "退市", "ST", "警示", "风险", "调查",
    "处罚", "罚款", "立案", "问询", "减持", "抛售", "清仓", "解禁", "商誉", "商誉爆雷",
    "质押", "冻结", "违规", "造假", "下调", "降级", "收紧", "加息", "加征", "关税",
    "制裁", "断供", "停产", "停产整顿", "召回", "诉讼", "索赔", "资金流出", "主力流出", "净卖出",
}
# 否定词（反转极性）
NEGATORS = {"不", "没", "无", "未", "非", "并非", "难以", "难", "勿", "别", "尚未", "不再"}
# 程度副词（放大/缩小幅度）
INTENS = {
    "大": 1.5, "暴": 1.8, "巨": 1.7, "猛": 1.6, "大幅": 1.6, "显著": 1.4,
    "微": 0.6, "略": 0.7, "小幅": 0.7, "稍稍": 0.6, "温和": 0.8,
    "超预期": 1.4, "远": 1.5, "极": 1.8, "强势": 1.3, "弱势": 1.3,
}

# BERT 开关（环境变量，默认关 → 走词典）
USE_BERT = os.environ.get("SENTIMENT_BERT", "").strip() in ("1", "true", "yes")


def _bert_score(text):
    """真实 BERT 编码（懒加载；失败回落词典）。返回 [-1,1] 或 None。"""
    try:
        from transformers import pipeline  # 懒导入，缺依赖即回落
        if not hasattr(_bert_score, "_model"):
            # 默认用中文情感模型；可用 SENTIMENT_BERT_MODEL 覆盖
            name = os.environ.get("SENTIMENT_BERT_MODEL") or "IDEA-CCNL/Erlangshen-RoBERTa-330M-Sentiment"
            _bert_score._model = pipeline("sentiment-analysis", model=name,
                                           tokenizer=name, device=-1)
        out = _bert_score._model(text[:512])[0]
        # 统一为 [-1,1]：POSITIVE→+score，NEGATIVE→-score
        s = float(out.get("score") or 0.0)
        return s if out.get("label", "").upper().startswith("POS") else -s
    except Exception as e:  # noqa: BLE001
        print("[sentiment] BERT 不可用，回落词典：%s" % e)
        return None


def score_headline(text):
    """单条新闻情绪分 ∈ [-1, 1]（词典法；BERT 开且可用时优先）。

    否定处理：**局部窗口**（否定词仅在被修饰词前 4 字内才反转该词极性），
    避免「并未下滑反而增长」被整体误翻。单词条降权（×0.6）防止过度敏感。
    """
    if not text:
        return 0.0
    if USE_BERT:
        b = _bert_score(text)
        if b is not None:
            return max(-1.0, min(1.0, b))

    def _negated_at(idx):
        window = text[max(0, idx - 4):idx]
        return any(n in window for n in NEGATORS)

    pos = neg = 0
    for w in POS_WORDS:
        i = text.find(w)
        while i != -1:
            if _negated_at(i):
                neg += 1   # 被否定 → 计为负
            else:
                pos += 1
            i = text.find(w, i + len(w))
    for w in NEG_WORDS:
        i = text.find(w)
        while i != -1:
            if _negated_at(i):
                pos += 1   # 被否定 → 计为正
            else:
                neg += 1
            i = text.find(w, i + len(w))
    if pos == 0 and neg == 0:
        return 0.0
    # 程度副词：取最大值放大
    mult = 1.0
    for k, v in INTENS.items():
        if k in text:
            mult = max(mult, v)
    if (pos + neg) == 1:  # 单词条降权，避免「未出现亏损」等过强
        mult *= 0.6
    raw = (pos - neg) / float(pos + neg)  # ∈ [-1,1]
    return max(-1.0, min(1.0, raw * mult))


def _match_codes(text, code_name_map):
    """从标题/正文抽取提及的股票代码（按名称命中）。code_name_map: {code: name}。"""
    hit = set()
    for code, name in code_name_map.items():
        if len(name) >= 2 and name in text:
            hit.add(code)
    return hit


def aggregate(news_items, code_name_map, lookback_days=3, now=None):
    """聚合近 lookback_days 的新闻到个股情绪。

    @return {code: {"score": 加权均值[-1,1], "n": 命中条数}}
    权重：按时间衰减（新=1.0，每早一天 ×0.7），与 L5 事件衰减同口径。
    """
    import datetime as _dt
    if now is None:
        now = _dt.datetime.now()
    bucket = defaultdict(list)
    for it in news_items:
        ts = it.get("ts") or it.get("time") or ""
        try:
            d = _dt.datetime.strptime(ts[:16], "%Y-%m-%d %H:%M")
        except Exception:  # noqa: BLE001
            d = now
        age_days = max(0, (now - d).days)
        if age_days > lookback_days:
            continue
        w = 0.7 ** age_days
        text = "%s %s" % (it.get("title", ""), it.get("body", ""))
        codes = set(it.get("codes") or []) | _match_codes(text, code_name_map)
        s = score_headline(text)
        for c in codes:
            bucket[c].append((s, w))
    out = {}
    for c, pairs in bucket.items():
        sw = sum(w for _, w in pairs)
        if sw <= 0:
            continue
        out[c] = {"score": round(sum(s * w for s, w in pairs) / sw, 3),
                  "n": len(pairs)}
    return out


def build_sentiment_ev_map(news_items, code_name_map, lookback_days=3, now=None):
    """L5 集成入口：返回 {code: 情绪分[-1,1]}，直接并入 ev_map。"""
    agg = aggregate(news_items, code_name_map, lookback_days=lookback_days, now=now)
    return {c: v["score"] for c, v in agg.items()}


# ── 缓存 producer / consumer（供 _publish_candidates.score_pool 低频消费）──
import time as _time  # noqa: E402

_CACHE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "_records", "_sentiment_cache.json")
_TTL = 6 * 3600  # 缓存 6 小时（新闻时效性够用，且避免每次评分都重算）
_MEM = None
_MEM_TS = 0


def _load_kline_names():
    """从 kline_store 取 {code: name}（排除指数），用于新闻→个股映射。"""
    try:
        import _kline_store  # 本仓统一 K 线源
        store = _kline_store.load_store()
        return {c: (e.get("name") or c)
                for c, e in store.items()
                if not c.startswith(("sh000", "sz399"))}
    except Exception as e:  # noqa: BLE001
        print("[sentiment] kline_store 名称映射失败：%s" % e)
        return {}


def _load_news_pool():
    """加载已采集新闻池（_offhour_watch 去重存池；可扩展 _news_watch 池）。"""
    items = []
    pool = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "_records", "_offhour_news_pool.jsonl")
    if os.path.isfile(pool):
        try:
            with open(pool, encoding="utf-8") as f:
                for ln in f:
                    ln = ln.strip()
                    if not ln:
                        continue
                    try:
                        items.append(json.loads(ln))
                    except ValueError:
                        continue
        except OSError:
            pass
    return items


def update_sentiment_cache(lookback_days=3, force=False):
    """producer：扫新闻池 → 计算个股舆情 → 写 _records/_sentiment_cache.json。

    建议在盘前(pre8)/盘中消费新闻时调用一次；score_pool 也会在缓存缺失时懒构建。
    """
    global _MEM, _MEM_TS
    now = _dt.datetime.now()
    items = _load_news_pool()
    cmap = _load_kline_names()
    ev = build_sentiment_ev_map(items, cmap, lookback_days=lookback_days, now=now)
    out = {c: {"score": s, "n": 1, "ts": now.strftime("%Y-%m-%d %H:%M")}
           for c, s in ev.items()}
    try:
        os.makedirs(os.path.dirname(_CACHE_PATH), exist_ok=True)
        with open(_CACHE_PATH, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
    except OSError as e:
        print("[sentiment] 写缓存失败：%s" % e)
    _MEM, _MEM_TS = out, _time.time()
    print("[sentiment] 舆情缓存更新：%d 只（新闻池 %d 条）" % (len(out), len(items)))
    return out


def load_sentiment_cache():
    """consumer：读缓存（进程内 6h TTL；缺失则懒构建一次）。"""
    global _MEM, _MEM_TS
    if _MEM is not None and (_time.time() - _MEM_TS) < _TTL:
        return _MEM
    try:
        if os.path.isfile(_CACHE_PATH):
            with open(_CACHE_PATH, encoding="utf-8") as f:
                _MEM = json.load(f)
            _MEM_TS = _time.time()
            return _MEM
    except (OSError, ValueError):
        pass
    # 缓存缺失 → 懒构建（仅首次，后续走 TTL）
    if _MEM is None:
        try:
            update_sentiment_cache()
        except Exception as e:  # noqa: BLE001
            print("[sentiment] 懒构建失败：%s" % e)
    return _MEM or {}


def sentiment_boost(code, asof=None):
    """L5 集成：返回该票近期舆情分 [-1,1]；无数据返回 0.0（不影响原评分）。"""
    cache = load_sentiment_cache()
    e = cache.get(code)
    return float(e["score"]) if e else 0.0


def _selftest():
    cases = [
        ("央行降准利好银行股", 1.0),
        ("公司净利润同比增长超200%", 1.0),
        ("机构大幅增持该股", 1.0),
        ("公司暴雷预亏逾10亿", -1.0),
        ("大股东大幅减持套现", -1.0),
        ("监管要求整改，存在退市风险", -1.0),
        ("公司业绩并未下滑，反而增长", 1.0),  # 局部否定：下滑被反转为正
        ("公司未出现亏损", 1.0),             # 局部否定：亏损被反转为正（避损=偏多）
        ("今日大盘窄幅震荡", 0.0),           # 无信号词
    ]
    ok = 0
    for txt, expect_sign in cases:
        s = score_headline(txt)
        good = (expect_sign > 0 and s > 0) or (expect_sign < 0 and s < 0) or (expect_sign == 0 and abs(s) < 0.2)
        ok += 1 if good else 0
        print("  %-28s -> %+.3f  %s" % (txt, s, "✓" if good else "✗(期望%s0)" % ("+" if expect_sign > 0 else "-" if expect_sign < 0 else "")))
    print("\n词典极性自检：%d/%d 通过" % (ok, len(cases)))
    # 聚合示例
    sample = [
        {"title": "新能源板块大涨，龙头获机构增持", "ts": "2026-09-24 09:30", "codes": ["sz300750"]},
        {"title": "某光伏企业暴雷预亏", "ts": "2026-09-23 15:00", "codes": ["sz300274"]},
    ]
    cmap = {"sz300750": "宁德时代", "sz300274": "阳光电源", "sh601318": "中国平安"}
    ev = build_sentiment_ev_map(sample, cmap)
    print("聚合示例:", json.dumps(ev, ensure_ascii=False))


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--selftest":
        _selftest()
    elif len(sys.argv) > 1 and sys.argv[1] == "--score":
        print("%.3f" % score_headline(" ".join(sys.argv[2:])))
    else:
        _selftest()
