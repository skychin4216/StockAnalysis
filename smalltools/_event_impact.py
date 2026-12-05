# -*- coding: utf-8 -*-
"""突发消息冲击评分与事件账本（零 LLM，不自动生成订单）。"""
import argparse
import datetime
import email.utils
import hashlib
import json
import math
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, ".."))
EVENT_FILE = os.path.join(ROOT, "app", "src", "main", "assets",
                          "macro_events", "event_library.json")
LEDGER_FILE = os.path.join(HERE, "_records", "_event_impact_ledger.jsonl")
HORIZONS = (5, 15, 30, 60)
_RUMOR_WORDS = ("传闻", "网传", "据悉", "消息人士", "消息称", "或", "可能")
_OLD_WORDS = ("旧闻", "回顾", "此前", "再次传播", "去年")
_REFUTE_WORDS = ("辟谣", "否认", "不实", "未能复现", "无法复现")
_CONFIG_CACHE = {"mtime": 0.0, "data": None}


def _clip(value, low=0.0, high=1.0):
    return max(low, min(high, float(value)))


def _fmt_time(value):
    return value.strftime("%Y-%m-%d %H:%M:%S") if value else ""


def _parse_time(value, now):
    if not value:
        return None
    if isinstance(value, datetime.datetime):
        dt = value
    elif isinstance(value, (int, float)):
        stamp = float(value)
        dt = datetime.datetime.fromtimestamp(stamp / 1000 if stamp > 1e11 else stamp)
    else:
        text = str(value).strip()
        dt = None
        if re.fullmatch(r"\d{1,2}:\d{2}(?::\d{2})?", text):
            fmt = "%H:%M:%S" if text.count(":") == 2 else "%H:%M"
            dt = datetime.datetime.combine(now.date(), datetime.datetime.strptime(text, fmt).time())
            if dt > now + datetime.timedelta(minutes=5):
                dt -= datetime.timedelta(days=1)
        if dt is None:
            try:
                dt = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
            except ValueError:
                pass
        if dt is None:
            try:
                dt = email.utils.parsedate_to_datetime(text)
            except (TypeError, ValueError):
                pass
        if dt is None:
            for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M", "%Y-%m-%d"):
                try:
                    dt = datetime.datetime.strptime(text, fmt)
                    break
                except ValueError:
                    continue
        if dt is None:
            return None
    if dt.tzinfo is not None:
        dt = dt.astimezone().replace(tzinfo=None)
    return dt


def _seconds(later, earlier):
    if later is None or earlier is None:
        return None
    return round(max(0.0, (later - earlier).total_seconds()), 3)


def _fingerprint(item):
    url = (item.get("url") or "").strip()
    if url:
        raw = "url:" + url.lower().split("#")[0]
    else:
        title = (item.get("title") or "").lower()
        raw = "title:" + re.sub(r"[\W_]+", "", title, flags=re.UNICODE)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def load_config():
    try:
        mtime = os.path.getmtime(EVENT_FILE)
    except OSError:
        mtime = 0.0
    if _CONFIG_CACHE["data"] is not None and _CONFIG_CACHE["mtime"] == mtime:
        return _CONFIG_CACHE["data"]
    with open(EVENT_FILE, encoding="utf-8") as f:
        root = json.load(f)
    data = dict(root.get("rapid_impact") or {})
    data["_event_types"] = root.get("event_types") or []
    data["_instances"] = root.get("instances") or []
    _CONFIG_CACHE.update(mtime=mtime, data=data)
    return data


def _match_event(title, events):
    text = (title or "").lower()
    matched = []
    for event in events:
        groups = event.get("all_keywords") or []
        if groups and all(any(str(word).lower() in text for word in group) for group in groups):
            matched.append(event)
    if not matched:
        return None
    return max(matched, key=lambda e: float(e.get("severity", 0)) * float(e.get("surprise", 0)))


def _match_historical(title, config):
    """快速规则未命中时，复用已发生事件的触发词与 seed_map 作为关联骨架。"""
    fallback = config.get("historical_fallback") or {}
    if not fallback.get("enabled"):
        return None
    text = (title or "").lower()
    ignored = set(fallback.get("ignored_triggers") or [])
    instances = config.get("_instances") or []
    matched = []
    for event_type in config.get("_event_types") or []:
        hits = [kw for kw in event_type.get("trigger_keywords") or []
                if kw not in ignored and str(kw).lower() in text]
        if not hits:
            continue
        related = [ins for ins in instances if ins.get("event") == event_type.get("id")]
        latest = max(related, key=lambda ins: ins.get("start") or "", default=None)
        magnitude = float((latest or {}).get("magnitude", 1.0))
        event = dict(event_type)
        event.update({
            "severity": _clip(0.45 + 0.25 * magnitude),
            "surprise": 0.65,
            "propagation": 0.70,
            "default_credibility": 0.55,
            "rumor_ceiling": 0.35,
            "chain": [event_type.get("note") or "历史事件关联"],
            "stocks": [],
            "invalidators": ["权威主体否认或事件逻辑不再成立", "关联板块未跟随且市场快速反向", "候选标的名称命中但无实质业务暴露"],
            "_match_basis": "historical",
            "_associations": [
                {"keyword": kw, "delta": round(float(delta) * magnitude, 3),
                 "direction": 1 if float(delta) > 0 else -1}
                for kw, delta in (event_type.get("seed_map") or {}).items()
            ],
        })
        event["_specificity"] = max(len(str(kw)) for kw in hits)
        matched.append(event)
    if not matched:
        return None
    return max(matched, key=lambda e: (e["_specificity"], e["severity"] * e["surprise"]))


def _empty_outcomes():
    return {"%dm" % minute: None for minute in HORIZONS}


def _stock_assessment(stock, impact, confidence, direction, quotes, invalidated):
    code = stock.get("code") or ""
    relevance = _clip(stock.get("relevance", 0.0))
    exposure = _clip(stock.get("exposure", 0.0))
    stock_impact = round(impact * relevance * exposure, 1)
    quote = (quotes or {}).get(code) or {}
    pct = quote.get("pct")
    priced_in = remaining = None
    tradability_status = "待行情确认"
    if pct is not None:
        try:
            pct_value = float(pct)
            if not math.isfinite(pct_value):
                raise ValueError("non-finite pct")
            priced_in = round(_clip(abs(pct_value) / 10.0), 2)
            crowding = _clip(quote.get("crowding", priced_in))
            liquidity = _clip(quote.get("liquidity", 0.5))
            remaining = round(stock_impact * (1.0 - priced_in) * liquidity * (1.0 - 0.5 * crowding), 1)
            tradability_status = "未充分定价" if remaining >= 20 else "大部分已定价/拥挤"
            if quote.get("limit_up") or quote.get("tradable") is False:
                remaining = 0.0
                tradability_status = "涨停或不可交易"
        except (TypeError, ValueError):
            priced_in = remaining = None
            tradability_status = "行情字段无效"
    if invalidated:
        remaining = 0.0
        tradability_status = "原事件逻辑已被原文证伪"
    return {
        "code": code,
        "name": stock.get("name") or code,
        "role": stock.get("role") or "",
        "relevance": relevance,
        "exposure": exposure,
        "direction": direction,
        "impact_score": stock_impact,
        "confidence": round(confidence * relevance, 2),
        "priced_in": priced_in,
        "remaining_tradability": remaining,
        "tradability_status": tradability_status,
        "first_market_move_at": "",
        "first_move_pct": None,
        "first_move_price": None,
        "outcomes": _empty_outcomes(),
    }


def assess_news(item, now=None):
    """评估一条消息；无行情时 priced_in/remaining_tradability 明确为 null。"""
    now = now or datetime.datetime.now()
    item = item or {}
    title = (item.get("title") or "").strip()
    config = load_config()
    event = _match_event(title, config.get("events") or [])
    if event is None:
        event = _match_historical(title, config)
    if event is None:
        return {"matched": False, "title": title, "reason": "无快速或历史事件映射",
                "stocks": [], "action": "不入账、不下单"}

    published = _parse_time(item.get("time") or item.get("published_at"), now)
    received = _parse_time(item.get("received_at") or item.get("at"), now) or now
    source = item.get("src") or item.get("source") or "unknown"
    source_weights = config.get("source_credibility") or {}
    credibility = _clip(source_weights.get(source, event.get("default_credibility", 0.5)))
    is_official = credibility >= 0.95
    is_rumor = any(word in title for word in _RUMOR_WORDS)
    invalidated = any(word in title for word in _REFUTE_WORDS)
    if is_rumor:
        credibility = min(credibility, _clip(event.get("rumor_ceiling", 0.35)))
        source_status = "rumor"
    elif is_official:
        source_status = "confirmed"
    else:
        source_status = "unconfirmed"
    if invalidated:
        source_status = "refuted"

    if published is None:
        freshness = 0.5
    else:
        age_minutes = max(0.0, (now - published).total_seconds() / 60.0)
        half_life = float(event.get("half_life_minutes",
                                    config.get("default_half_life_minutes", 120)))
        freshness = math.pow(0.5, age_minutes / max(half_life, 1.0))
    novelty = 0.10 if any(word in title for word in _OLD_WORDS) else 1.0
    severity = _clip(event.get("severity", 0.5))
    surprise = _clip(event.get("surprise", 0.5))
    propagation = _clip(event.get("propagation", 0.5))
    importance = round(100.0 * severity * (0.5 + 0.5 * surprise), 1)
    impact = round(100.0 * credibility * surprise * severity * propagation * freshness * novelty, 1)
    direction = 0 if invalidated else int(event.get("direction", 0))
    if invalidated:
        impact = 0.0
    confidence = round(credibility * (1.0 if published else 0.8), 2)
    fingerprint = _fingerprint(item)
    quotes = item.get("quotes") or item.get("market") or {}
    stocks = [_stock_assessment(stock, impact, confidence, direction, quotes, invalidated)
              for stock in event.get("stocks") or []]
    return {
        "matched": True,
        "event_id": "%s-%s" % (event.get("id") or "event", fingerprint[:12]),
        "event_type": event.get("id"),
        "event_name": event.get("name"),
        "match_basis": event.get("_match_basis", "rapid"),
        "fingerprint": fingerprint,
        "title": title,
        "url": item.get("url") or "",
        "source": source,
        "source_status": source_status,
        "published_at": _fmt_time(published),
        "received_at": _fmt_time(received),
        "parsed_at": _fmt_time(now),
        "publish_to_received_seconds": _seconds(received, published),
        "receive_to_parse_seconds": _seconds(now, received),
        "credibility": round(credibility, 2),
        "unexpectedness": surprise,
        "severity": severity,
        "propagation": propagation,
        "freshness": round(freshness, 3),
        "novelty": novelty,
        "importance_score": importance,
        "market_impact_score": impact,
        "direction": direction,
        "direction_label": "原逻辑失效" if direction == 0 else ("正向映射" if direction > 0 else "负向映射"),
        "confidence": confidence,
        "chain": event.get("chain") or [],
        "associations": event.get("_associations") or [],
        "stocks": stocks,
        "outcome_status": "pending" if stocks else "not_applicable",
        "invalidators": event.get("invalidators") or [],
        "invalidation_triggered": "原文含否认/辟谣/无法复现" if invalidated else "",
        "action": "仅评分入账，不自动下单",
    }


def _load_ledger(path):
    rows = []
    if not os.path.exists(path):
        return rows
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    return rows


def process_items(items, now=None, ledger_path=LEDGER_FILE):
    """仅新且已配置映射的消息入账；返回本轮新增事件，重复消息不重复评分。"""
    now = now or datetime.datetime.now()
    rows = _load_ledger(ledger_path)
    seen = {row.get("fingerprint") for row in rows}
    added = []
    for item in items or []:
        result = assess_news(item, now=now)
        if not result["matched"] or result["fingerprint"] in seen:
            continue
        try:
            import _event_knowledge_graph as _kg  # noqa: WPS433
            if os.path.exists(_kg.GRAPH_FILE):
                result["knowledge_graph_prediction"] = _kg.predict_for_assessment(result)
        except Exception:  # noqa: BLE001
            pass
        seen.add(result["fingerprint"])
        added.append(result)
    if added:
        os.makedirs(os.path.dirname(ledger_path), exist_ok=True)
        with open(ledger_path, "a", encoding="utf-8") as f:
            for row in added:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return added


def _save_ledger(path, rows):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def record_outcome(event_id, code, minute, observed_at, return_pct,
                   price=None, ledger_path=LEDGER_FILE):
    """写入真实相对首次接收的收益；minute 只能是 5/15/30/60，不补造缺失值。"""
    if minute not in HORIZONS:
        raise ValueError("minute 必须为 5/15/30/60")
    return_pct = float(return_pct)
    if not math.isfinite(return_pct):
        raise ValueError("return_pct 必须为有限数值")
    rows = _load_ledger(ledger_path)
    changed = False
    for row in rows:
        if row.get("event_id") != event_id:
            continue
        for stock in row.get("stocks") or []:
            if stock.get("code") == code:
                stock.setdefault("outcomes", _empty_outcomes())["%dm" % minute] = {
                    "observed_at": observed_at,
                    "return_pct": return_pct,
                    "price": price,
                }
                values = [s.get("outcomes", {}).get("%dm" % m) for s in row.get("stocks") or [] for m in HORIZONS]
                row["outcome_status"] = "complete" if all(values) else "partial"
                changed = True
    if changed:
        _save_ledger(ledger_path, rows)
        try:
            import _event_knowledge_graph as _kg  # noqa: WPS433
            if os.path.exists(_kg.GRAPH_FILE):
                _kg.ingest_impact_ledger()
        except Exception:  # noqa: BLE001
            pass
    return changed


def record_market_move(event_id, code, observed_at, pct,
                       price=None, ledger_path=LEDGER_FILE):
    """记录实际观察到的首次异动；更晚的回填不会覆盖更早时间。"""
    observed = _parse_time(observed_at, datetime.datetime.now())
    pct = float(pct)
    if observed is None or not math.isfinite(pct):
        raise ValueError("首次异动时间与 pct 必须有效")
    rows = _load_ledger(ledger_path)
    changed = False
    for row in rows:
        if row.get("event_id") != event_id:
            continue
        for stock in row.get("stocks") or []:
            if stock.get("code") != code:
                continue
            previous = _parse_time(stock.get("first_market_move_at"), observed)
            if previous is None or observed < previous:
                stock["first_market_move_at"] = _fmt_time(observed)
                stock["first_move_pct"] = pct
                stock["first_move_price"] = price
                changed = True
    if changed:
        _save_ledger(ledger_path, rows)
    return changed


def pending_outcomes(now=None, ledger_path=LEDGER_FILE):
    """列出待真实行情回填的分钟结果；overdue 只表示采集缺口。"""
    now = now or datetime.datetime.now()
    tasks = []
    for row in _load_ledger(ledger_path):
        received = _parse_time(row.get("received_at"), now)
        if received is None:
            continue
        for stock in row.get("stocks") or []:
            for minute in HORIZONS:
                key = "%dm" % minute
                if (stock.get("outcomes") or {}).get(key) is not None:
                    continue
                due = received + datetime.timedelta(minutes=minute)
                tasks.append({"event_id": row.get("event_id"), "code": stock.get("code"),
                              "horizon": key, "due_at": _fmt_time(due), "overdue": now >= due})
    return tasks


def main(argv=None):
    parser = argparse.ArgumentParser(description="突发消息冲击评分/事件账本")
    parser.add_argument("--title", help="待评估原文标题")
    parser.add_argument("--src", default="unknown")
    parser.add_argument("--time", default="")
    parser.add_argument("--url", default="")
    parser.add_argument("--ingest", action="store_true", help="写入账本并去重")
    parser.add_argument("--pending", action="store_true", help="列出待分钟行情回填项")
    args = parser.parse_args(argv)
    if args.pending:
        result = pending_outcomes()
    else:
        if not args.title:
            parser.error("请提供 --title，或使用 --pending")
        item = {"title": args.title, "src": args.src, "time": args.time, "url": args.url}
        if args.ingest:
            added = process_items([item])
            result = added[0] if added else {"matched": assess_news(item)["matched"], "status": "duplicate"}
        else:
            result = assess_news(item)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
