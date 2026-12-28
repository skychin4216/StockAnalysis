# -*- coding: utf-8 -*-
"""事件 → 股票 知识图谱：历史收集、walk-forward 预测、验证、校准。

设计原则：
1. 单一事实源仍是 app/src/main/assets/macro_events/event_library.json。
2. 预测只用事件发生前已观察到的样本，避免未来函数。
3. 没有真实行情时明确记录 pending，不伪造收益。
4. 未来新消息通过 _event_impact 账本接入；真实收益回填后再校准。
"""
from __future__ import annotations

import argparse
import bisect
import csv
import datetime as dt
import glob
import json
import math
import os
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, Iterable, List, Optional, Tuple

try:
    import requests
    from requests.adapters import HTTPAdapter
    from urllib3.util.retry import Retry
except Exception:  # noqa: BLE001
    requests = None
    HTTPAdapter = None
    Retry = None

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, ".."))
EVENT_FILE = os.path.join(ROOT, "app", "src", "main", "assets",
                          "macro_events", "event_library.json")
GRAPH_FILE = os.path.join(ROOT, "data", "event_knowledge_graph.json")
PRICE_CACHE_DIR = os.path.join(ROOT, "data", "_event_kg_prices")
UNIVERSE_CACHE = os.path.join(ROOT, "data", "_event_kg_universe.json")
CACHE_CSV_GLOB = os.path.join(ROOT, "data", "cache", "*.csv")

DAY_HORIZONS = (1, 3, 5, 10, 20, 60, 120)
MINUTE_HORIZONS = (5, 15, 30, 60)
_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Referer": "https://quote.eastmoney.com/",
}
_EM_KLINE_HOSTS = ["https://push2his.eastmoney.com", "https://90.push2his.eastmoney.com"]
_EM_LIST_HOSTS = ["https://push2.eastmoney.com", "https://80.push2.eastmoney.com"]
_SESSION = None
if requests is not None:
    _SESSION = requests.Session()
    if HTTPAdapter is not None and Retry is not None:
        retry = Retry(total=3, backoff_factor=0.5, status_forcelist=(429, 500, 502, 503, 504),
                      allowed_methods=("GET",))
        _SESSION.mount("https://", HTTPAdapter(max_retries=retry))
        _SESSION.mount("http://", HTTPAdapter(max_retries=retry))


# --------------------------------------------------------------------------- path / IO helpers
def _today() -> str:
    return dt.date.today().strftime("%Y-%m-%d")


def _json_default(value: Any) -> Any:
    if isinstance(value, (dt.date, dt.datetime)):
        return value.isoformat()
    if isinstance(value, set):
        return sorted(value)
    raise TypeError(type(value).__name__)


def _dump_json(obj: Any, path: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, default=_json_default)


def _load_json(path: str) -> Optional[Any]:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def load_event_root() -> Dict[str, Any]:
    with open(EVENT_FILE, encoding="utf-8") as f:
        return json.load(f)


# --------------------------------------------------------------------------- secid / price readers
def secid_from_code(code: str) -> str:
    raw = str(code).strip().lower()
    if raw.startswith(("sh", "sz", "bj")):
        return raw
    sep = raw.find("_")
    if sep > 0:
        return raw[sep + 1:] + raw[:sep]
    if raw.startswith(("6", "9", "5", "11", "13", "50", "51", "56", "58", "688", "689")):
        return "sh" + raw
    return "sz" + raw


def _snaps_from_csv(path: str) -> Tuple[str, str, List[Dict[str, Any]]]:
    snaps: List[Dict[str, Any]] = []
    secid = ""
    with open(path, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            try:
                date = (row.get("date") or "")[:10]
                close = float(row["close"])
            except (KeyError, ValueError):
                continue
            secid = secid or secid_from_code((row.get("symbol") or os.path.basename(path)).replace(".", "_"))
            snaps.append({
                "date": date,
                "open": float(row.get("open") or close),
                "high": float(row.get("high") or close),
                "low": float(row.get("low") or close),
                "close": close,
                "volume": float(row.get("volume") or 0.0),
            })
    snaps.sort(key=lambda x: x["date"])
    return secid, os.path.basename(path).split("_")[0], snaps


def load_local_prices() -> Dict[str, Dict[str, Any]]:
    prices: Dict[str, Dict[str, Any]] = {}
    for path in sorted(glob.glob(CACHE_CSV_GLOB)):
        secid, code, snaps = _snaps_from_csv(path)
        if secid and snaps:
            prices[secid] = {"name": code, "snaps": snaps, "src": "cache_csv"}
    return prices


def fetch_universe(use_cache: bool = True) -> List[Dict[str, Any]]:
    if use_cache:
        cached = _load_json(UNIVERSE_CACHE)
        if isinstance(cached, list) and cached:
            return cached
    if requests is None:
        return []
    rows: List[Dict[str, Any]] = []
    seen_codes = set()
    sina_url = "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeData"
    for page in range(1, 120):
        params = {"page": page, "num": 100, "sort": "mktcap", "asc": 0,
                  "node": "hs_a", "symbol": "", "_s_r_a": "page"}
        diff = []
        try:
            resp = _SESSION.get(sina_url, params=params, headers=_HEADERS, timeout=20)
            resp.encoding = "gbk"
            diff = resp.json() or []
        except Exception:  # noqa: BLE001
            time.sleep(0.5)
        if not diff:
            break
        for x in diff:
            code = str(x.get("code") or "")
            if code and code not in seen_codes:
                seen_codes.add(code)
                rows.append({"code": code, "name": str(x.get("name") or code),
                             "mcap": float(x.get("mktcap") or 0)})
        if len(diff) < 100:
            break
        time.sleep(0.05)
    if len(rows) <= 200:
        for host in _EM_LIST_HOSTS:
            for pn in range(1, 120):
                params = {
                    "pn": pn, "pz": 100, "po": 1, "np": 1, "fltt": 2, "invt": 2,
                    "fid": "f20", "fs": "m:0 t:6,m:0 t:80,m:1 t:2,m:1 t:23",
                    "fields": "f12,f14,f20",
                }
                try:
                    data = (_SESSION.get(host + "/api/qt/clist/get", params=params,
                                         headers=_HEADERS, timeout=20).json().get("data") or {})
                    diff = data.get("diff") or []
                except Exception:  # noqa: BLE001
                    diff = []
                if not diff:
                    break
                for x in diff:
                    code = str(x.get("f12") or "")
                    if code and code not in seen_codes:
                        seen_codes.add(code)
                        rows.append({"code": code, "name": str(x.get("f14") or code),
                                     "mcap": float(x.get("f20") or 0)})
                if len(diff) < 100:
                    break
                time.sleep(0.05)
            if len(rows) > 200:
                break
    rows = [r for r in rows if r["code"] and r["name"]]
    if rows:
        _dump_json(rows, UNIVERSE_CACHE)
    return rows


def _em_secid(secid: str) -> str:
    if secid.startswith("sh"):
        return "1." + secid[2:]
    if secid.startswith("sz"):
        return "0." + secid[2:]
    return secid


def _parse_em_klines(klines: List[str]) -> List[Dict[str, Any]]:
    snaps = []
    for k in klines:
        p = k.split(",")
        snaps.append({
            "date": p[0],
            "open": float(p[1]), "close": float(p[2]),
            "high": float(p[3]), "low": float(p[4]),
            "volume": float(p[5]),
        })
    return snaps


def fetch_kline(secid: str, beg: str = "20120101", end: Optional[str] = None) -> Tuple[Optional[str], List[Dict[str, Any]], str]:
    if requests is None:
        return None, [], "no_requests"
    end = end or dt.date.today().strftime("%Y%m%d")
    params = {
        "secid": _em_secid(secid), "klt": "101", "fqt": "1",
        "beg": beg, "end": end,
        "fields1": "f1,f2,f3,f4,f5,f6",
        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
    }
    for host in _EM_KLINE_HOSTS:
        for _ in range(2):
            try:
                data = (_SESSION.get(host + "/api/qt/stock/kline/get",
                                     params=params, headers=_HEADERS, timeout=20).json().get("data") or {})
                klines = data.get("klines") or []
                if klines:
                    return data.get("name") or secid, _parse_em_klines(klines), "eastmoney"
            except Exception:  # noqa: BLE001
                time.sleep(0.4)
    return None, [], "fetch_failed"


def fetch_price_cached(secid: str) -> Dict[str, Any]:
    path = os.path.join(PRICE_CACHE_DIR, secid + ".json")
    cached = _load_json(path)
    if cached and cached.get("snaps"):
        return cached
    name, snaps, src = fetch_kline(secid)
    entry = {"secid": secid, "name": name or secid, "snaps": snaps, "src": src}
    if snaps:
        _dump_json(entry, path)
    return entry


# --------------------------------------------------------------------------- graph construction
def _normalize_exposure(event_type: Dict[str, Any], stock: Dict[str, Any]) -> Tuple[float, List[str]]:
    name = str(stock.get("name") or "")
    exposure = 0.0
    hits: List[str] = []
    for keyword, delta in (event_type.get("seed_map") or {}).items():
        if keyword and keyword.lower() in name.lower():
            exposure += float(delta)
            hits.append(keyword)
    return exposure, hits


def select_candidates(root: Dict[str, Any], max_per_keyword: int = 6,
                      universe: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    universe = universe if universe is not None else fetch_universe()
    candidates: Dict[str, Dict[str, Any]] = {}

    def add(secid: str, name: str, event_id: str, keyword: str, exposure: float, role: str = "") -> None:
        secid = secid_from_code(secid)
        if secid not in candidates:
            candidates[secid] = {"secid": secid, "code": secid[2:], "name": name, "links": []}
        candidates[secid]["links"].append({
            "event_type": event_id, "keyword": keyword,
            "exposure": round(float(exposure), 4), "role": role,
        })

    rapid = (root.get("rapid_impact") or {}).get("events") or []
    for evt in rapid:
        for stk in evt.get("stocks") or []:
            add(stk.get("code"), stk.get("name") or stk.get("code"), evt.get("id"),
                evt.get("id"), stk.get("exposure") or stk.get("relevance") or 0.5,
                stk.get("role") or "")

    by_name_sorted = sorted(universe, key=lambda x: float(x.get("mcap") or 0), reverse=True)
    for evt in root.get("event_types") or []:
        for keyword, delta in (evt.get("seed_map") or {}).items():
            matched = [u for u in by_name_sorted if keyword and keyword.lower() in str(u.get("name") or "").lower()]
            for u in matched[:max_per_keyword]:
                add(u.get("code"), u.get("name") or u.get("code"), evt.get("id"), keyword, delta)

    for secid, c in list(candidates.items()):
        links = c["links"]
        merged: Dict[Tuple[str, str], Dict[str, Any]] = {}
        for link in links:
            key = (link["event_type"], link["keyword"])
            if key not in merged:
                merged[key] = dict(link)
            else:
                old, new = merged[key]["exposure"], link["exposure"]
                merged[key]["exposure"] = old if abs(old) >= abs(new) else new
        c["links"] = list(merged.values())
        if not c["links"]:
            candidates.pop(secid, None)
    return sorted(candidates.values(), key=lambda x: x["secid"])


def _first_le_index(dates: List[str], target: str) -> Optional[int]:
    pos = bisect.bisect_right(dates, target) - 1
    return pos if pos >= 0 else None


def _forward_returns(snaps: List[Dict[str, Any]], base_idx: int, horizons: Iterable[int]) -> Dict[str, Optional[float]]:
    out: Dict[str, Optional[float]] = {}
    base_close = snaps[base_idx]["close"]
    for h in horizons:
        j = base_idx + int(h)
        if 0 <= j < len(snaps) and base_close:
            out[str(h)] = round((snaps[j]["close"] / base_close - 1) * 100, 4)
        else:
            out[str(h)] = None
    return out


def _stats(values: List[float]) -> Dict[str, Any]:
    if not values:
        return {"count": 0, "mean": None, "std": None, "median": None,
                "hit_rate": None, "min": None, "max": None}
    return {
        "count": len(values),
        "mean": round(statistics.mean(values), 4),
        "std": round(statistics.pstdev(values), 4) if len(values) > 1 else 0.0,
        "median": round(statistics.median(values), 4),
        "hit_rate": round(sum(1 for v in values if v > 0) / len(values), 4),
        "min": round(min(values), 4),
        "max": round(max(values), 4),
    }


def _corr(xs: List[float], ys: List[float]) -> Optional[float]:
    if len(xs) < 2:
        return None
    mx, my = statistics.mean(xs), statistics.mean(ys)
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    den = math.sqrt(sum((x - mx) ** 2 for x in xs) * sum((y - my) ** 2 for y in ys))
    return round(num / den, 4) if den else None


def _prediction_from_prior(prior_values: List[float], exposure: float,
                           fallback_direction: float, magnitude: float, horizon: int) -> Tuple[Optional[float], str, float]:
    if prior_values:
        mean_ret = statistics.mean(prior_values)
        sign = 1.0 if exposure >= 0 else -1.0
        norm = min(1.5, max(0.3, abs(exposure) / 1.0))
        pred = mean_ret * sign * norm
        confidence = min(1.0, len(prior_values) / 15.0)
        return round(pred, 4), "walk_forward", round(confidence, 4)
    if fallback_direction and exposure:
        # 无历史样本时只给低置信启发式；后续真实收益到达后会替换为校准值。
        scale = math.sqrt(max(1, horizon) / 5.0)
        pred = exposure * magnitude * 2.0 * scale / 3.0
        return round(pred, 4), "seed_heuristic", 0.15
    return None, "unavailable", 0.0


def _group_key(sample: Dict[str, Any]) -> str:
    return sample.get("group") or sample.get("event_type") or sample.get("event_id") or ""


def _exposure_sign(exposure: Any) -> str:
    return "pos" if float(exposure or 0) >= 0 else "neg"


def _candidate_prior_keys(sample: Dict[str, Any]) -> List[str]:
    group = _group_key(sample)
    keys = [f"{group}::{kw}" for kw in sample.get("keywords") or [] if kw]
    keys.append(f"{group}::{_exposure_sign(sample.get('exposure'))}")
    keys.append(group)
    return keys


def _sample_matches_key(sample: Dict[str, Any], key: str) -> bool:
    parts = key.split("::", 1)
    if _group_key(sample) != parts[0]:
        return False
    if len(parts) == 1:
        return True
    sub = parts[1]
    if sub in ("pos", "neg"):
        return _exposure_sign(sample.get("exposure")) == sub
    return sub in (sample.get("keywords") or [])


def _prior_values(samples: List[Dict[str, Any]], sample: Dict[str, Any], horizon: str,
                  as_of: str, unit: str = "day") -> Tuple[List[float], str]:
    options: List[Tuple[str, List[float]]] = []
    for key in _candidate_prior_keys(sample):
        vals = []
        for s in samples:
            if s.get("status") not in ("done", "partial") or s.get("unit", "day") != unit:
                continue
            if str(s.get("observed_at") or "") >= str(as_of):
                continue
            if not _sample_matches_key(s, key):
                continue
            ret = (s.get("actual_returns") or {}).get(horizon)
            if ret is not None:
                vals.append(float(ret))
        if vals:
            options.append((key, vals))
    for key, vals in options:
        if "::" in key and len(vals) >= 5:
            return vals, key
    return (options[0][1], options[0][0]) if options else ([], "unavailable")


def _entry_date(instance: Dict[str, Any], snaps: List[Dict[str, Any]]) -> Tuple[Optional[int], Optional[str], Optional[str]]:
    start = str(instance.get("first_hike") or instance.get("start") or "")
    if not start:
        return None, None, None
    dates = [s["date"] for s in snaps]
    if dates[0] > start:
        return None, None, dates[0]
    base_idx = _first_le_index(dates, start)
    return base_idx, start, dates[-1]


def build_day_samples(root: Dict[str, Any], candidates: List[Dict[str, Any]],
                      prices: Dict[str, Dict[str, Any]], horizons: Iterable[int]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    done: List[Dict[str, Any]] = []
    pending: List[Dict[str, Any]] = []
    horizons = tuple(horizons)
    instances = sorted(root.get("instances") or [], key=lambda x: str(x.get("start") or ""))
    evt_types = {e.get("id"): e for e in root.get("event_types") or []}
    rapid = {e.get("id"): e for e in (root.get("rapid_impact") or {}).get("events") or []}

    for cand in candidates:
        secid = cand["secid"]
        price = prices.get(secid) or fetch_price_cached(secid)
        snaps = price.get("snaps") or []
        if not snaps:
            continue
        for instance in instances:
            evt_type = evt_types.get(instance.get("event"))
            if not evt_type:
                continue
            exposure, hits = _normalize_exposure(evt_type, {"name": cand.get("name")})
            if not exposure:
                continue
            base_idx, start, latest = _entry_date(instance, snaps)
            if base_idx is None:
                pending.append({
                    "sample_id": f"{instance.get('id')}__{secid}__day",
                    "event_id": instance.get("id"), "event_type": instance.get("event"),
                    "group": instance.get("event"), "secid": secid, "code": secid[2:],
                    "name": price.get("name") or cand.get("name"),
                    "exposure": round(exposure, 4), "keywords": hits,
                    "unit": "day", "observed_at": start,
                    "status": "pending", "reason": "no_pre_event_price",
                    "first_available": latest,
                })
                continue
            actual = _forward_returns(snaps, base_idx, horizons)
            completed_horizons = {k: v for k, v in actual.items() if v is not None}
            record = {
                "sample_id": f"{instance.get('id')}__{secid}__day",
                "event_id": instance.get("id"), "event_type": instance.get("event"),
                "group": instance.get("event"), "secid": secid, "code": secid[2:],
                "name": price.get("name") or cand.get("name"),
                "exposure": round(exposure, 4), "keywords": hits,
                "unit": "day", "observed_at": start,
                "base_date": snaps[base_idx]["date"],
                "magnitude": float(instance.get("magnitude") or 1.0),
                "actual_returns": actual,
            }
            if len(completed_horizons) >= len(horizons):
                record["status"] = "done"
                done.append(record)
            elif completed_horizons:
                record["status"] = "partial"
                record["reason"] = "forward_window_not_complete"
                record["available_horizons"] = sorted(int(k) for k in completed_horizons)
                done.append(record)
            else:
                record["status"] = "pending"
                record["reason"] = "forward_window_not_complete"
                record["available_horizons"] = []
                pending.append(record)
    for rapid_evt in rapid.values():
        for stk in rapid_evt.get("stocks") or []:
            secid = secid_from_code(stk.get("code"))
            price = prices.get(secid) or fetch_price_cached(secid)
            snaps = price.get("snaps") or []
            if not snaps:
                continue
            start = _today()
            base_idx, _, latest = _entry_date({"start": start}, snaps)
            pending.append({
                "sample_id": f"{rapid_evt.get('id')}__{secid}__day",
                "event_id": rapid_evt.get("id"), "event_type": rapid_evt.get("id"),
                "group": rapid_evt.get("id"), "secid": secid, "code": secid[2:],
                "name": price.get("name") or stk.get("name"),
                "exposure": round(float(stk.get("exposure") or 0.5), 4),
                "keywords": [rapid_evt.get("id")], "unit": "day",
                "observed_at": start, "status": "pending",
                "reason": "rapid_event_waiting_for_outcome", "first_available": latest,
            })
    return done, pending


def build_graph(as_of: Optional[str] = None, max_per_keyword: int = 6,
                horizons: Iterable[int] = DAY_HORIZONS, fetch_missing: bool = True) -> Dict[str, Any]:
    root = load_event_root()
    horizons = tuple(horizons)
    as_of = as_of or _today()
    prices = load_local_prices()
    universe = fetch_universe()
    candidates = select_candidates(root, max_per_keyword=max_per_keyword, universe=universe)
    if fetch_missing:
        missing = [c["secid"] for c in candidates if c["secid"] not in prices or not (prices[c["secid"]].get("snaps") or [])]
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = {pool.submit(fetch_price_cached, secid): secid for secid in missing}
            for fut in as_completed(futures):
                entry = fut.result()
                if entry.get("snaps"):
                    prices[entry["secid"]] = entry
    done, pending = build_day_samples(root, candidates, prices, horizons)
    day_samples = _walk_forward_predictions(done + pending, root, horizons, as_of)
    graph = {
        "meta": {
            "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
            "as_of": as_of,
            "schema_version": 1,
            "horizons": list(horizons),
            "candidate_count": len(candidates),
            "price_source": "local_data_cache/eastmoney_qfq_daily",
            "limitations": [
                "当前工作区缺少 data/market_data.db 与 data/kline_store.json，历史日线按事件候选标的从东财前复权接口补齐。",
                "历史样本来自 event_library.json 已登记事件窗口，不是完整新闻文本数据库；不能声称完成多年新闻语义回测。",
                "分钟级验证依赖 _event_impact 账本真实回填；当前先提供日线事件研究闭环。",
            ],
        },
        "nodes": {
            "event_types": [{"id": e.get("id"), "name": e.get("name"), "direction": e.get("direction"),
                             "seed_map": e.get("seed_map")} for e in root.get("event_types") or []],
            "rapid_events": [{"id": e.get("id"), "name": e.get("name"), "direction": e.get("direction")}
                             for e in (root.get("rapid_impact") or {}).get("events") or []],
            "instances": root.get("instances") or [],
            "stocks": [{k: c[k] for k in ("secid", "code", "name", "links")} for c in candidates],
            "keywords": sorted({kw for c in candidates for link in c.get("links") or []
                                for kw in ([link["keyword"]] if link.get("keyword") else [])}),
        },
        "samples": day_samples,
        "pending_samples": [s for s in day_samples if s.get("status") == "pending"],
        "validation": _summarize_validation(day_samples, horizons),
        "calibration": _build_calibration(day_samples, horizons),
    }
    return graph


def _walk_forward_predictions(samples: List[Dict[str, Any]], root: Dict[str, Any],
                              horizons: Iterable[int], as_of: str) -> List[Dict[str, Any]]:
    horizons = tuple(horizons)
    evt_types = {e.get("id"): e for e in root.get("event_types") or []}
    rapid = {e.get("id"): e for e in (root.get("rapid_impact") or {}).get("events") or []}
    ordered = sorted(samples, key=lambda s: (str(s.get("observed_at") or ""), _group_key(s), s.get("secid") or ""))
    history: List[Dict[str, Any]] = []
    for s in ordered:
        group = _group_key(s)
        evt_type = evt_types.get(s.get("event_type")) or rapid.get(s.get("event_type")) or {}
        fallback_direction = float(evt_type.get("direction") or 0.0)
        magnitude = float(s.get("magnitude") or evt_type.get("magnitude") or 1.0)
        exposure = float(s.get("exposure") or 0.0)
        observed_at = str(s.get("observed_at") or "")
        predictions: Dict[str, Any] = {}
        for h in horizons:
            prior, prior_key = _prior_values(history, s, str(h), observed_at)
            pred, basis, conf = _prediction_from_prior(prior, exposure, fallback_direction, magnitude, int(h))
            predictions[str(h)] = {"predicted": pred, "basis": basis, "confidence": conf,
                                   "prior_count": len(prior), "prior_group": prior_key}
        s["predictions"] = predictions
        if s.get("status") in ("done", "partial") and observed_at < as_of:
            history.append(s)
    return ordered


def _summarize_validation(samples: List[Dict[str, Any]], horizons: Iterable[int]) -> Dict[str, Any]:
    out: Dict[str, Any] = {"overall": {}, "by_event_type": {}, "by_event_type_horizon": {}}
    for h in horizons:
        hs = str(h)
        preds, actuals, groups = [], [], []
        for s in samples:
            if s.get("status") not in ("done", "partial"):
                continue
            pred = (s.get("predictions") or {}).get(hs, {}).get("predicted")
            act = (s.get("actual_returns") or {}).get(hs)
            if pred is None or act is None:
                continue
            preds.append(float(pred))
            actuals.append(float(act))
            groups.append(s.get("event_type"))
        if not preds:
            continue
        direction = sum(1 for p, a in zip(preds, actuals) if (p > 0) == (a > 0)) / len(preds)
        mae = sum(abs(p - a) for p, a in zip(preds, actuals)) / len(preds)
        bias = sum(p - a for p, a in zip(preds, actuals)) / len(preds)
        out["overall"][hs] = {
            "count": len(preds),
            "mae": round(mae, 4),
            "bias": round(bias, 4),
            "direction_hit_rate": round(direction, 4),
            "correlation": _corr(preds, actuals),
            "baseline_zero_mae": round(sum(abs(a) for a in actuals) / len(actuals), 4),
        }
        for group in sorted(set(groups)):
            gp = [p for p, g in zip(preds, groups) if g == group]
            ga = [a for a, g in zip(actuals, groups) if g == group]
            if not gp:
                continue
            gd = sum(1 for p, a in zip(gp, ga) if (p > 0) == (a > 0)) / len(gp)
            out["by_event_type_horizon"].setdefault(group, {})[hs] = {
                "count": len(gp),
                "mae": round(sum(abs(p - a) for p, a in zip(gp, ga)) / len(gp), 4),
                "direction_hit_rate": round(gd, 4),
                "correlation": _corr(gp, ga),
            }
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for s in samples:
        if s.get("status") in ("done", "partial"):
            grouped.setdefault(s.get("event_type") or "unknown", []).append(s)
    out["by_event_type"] = {k: {"sample_count": len(v),
                               "stock_count": len({s.get("secid") for s in v}),
                               "instance_count": len({s.get("event_id") for s in v})}
                           for k, v in grouped.items()}
    return out


def _build_calibration(samples: List[Dict[str, Any]], horizons: Iterable[int]) -> Dict[str, Any]:
    calibration: Dict[str, Any] = {"by_event_type": {}, "by_event_type_sign": {},
                                   "by_event_type_keyword": {}, "rapid_events": {}}
    horizons = tuple(horizons)
    for s in samples:
        if s.get("status") not in ("done", "partial"):
            continue
        grp = s.get("event_type") or s.get("event_id")
        sign_key = f"{grp}::{_exposure_sign(s.get('exposure'))}"
        for container, key in ((calibration["by_event_type"], grp),
                               (calibration["by_event_type_sign"], sign_key)):
            target = container.setdefault(key, {str(h): [] for h in horizons})
            for h in horizons:
                v = (s.get("actual_returns") or {}).get(str(h))
                if v is not None:
                    target[str(h)].append(float(v))
        for kw in s.get("keywords") or []:
            key = f"{grp}::{kw}"
            target = calibration["by_event_type_keyword"].setdefault(key, {str(h): [] for h in horizons})
            for h in horizons:
                v = (s.get("actual_returns") or {}).get(str(h))
                if v is not None:
                    target[str(h)].append(float(v))
    for grp, hs in calibration["by_event_type"].items():
        calibration["by_event_type"][grp] = {h: _stats(v) for h, v in hs.items() if v}
    for key, hs in calibration["by_event_type_sign"].items():
        calibration["by_event_type_sign"][key] = {h: _stats(v) for h, v in hs.items() if v}
    for key, hs in calibration["by_event_type_keyword"].items():
        calibration["by_event_type_keyword"][key] = {h: _stats(v) for h, v in hs.items() if len(v) >= 5}
    return calibration


# --------------------------------------------------------------------------- live / future message ingestion
def load_graph(path: str = GRAPH_FILE) -> Dict[str, Any]:
    return _load_json(path) or {}


def _event_group(assessment: Dict[str, Any]) -> str:
    return str(assessment.get("event_type") or assessment.get("event_id") or
               assessment.get("matched_event") or assessment.get("historical_event") or "")


def _stock_keywords(graph: Dict[str, Any], stk: Dict[str, Any], group: str) -> List[str]:
    secid = secid_from_code(stk.get("code") or stk.get("secid") or "")
    code = str(stk.get("code") or secid[2:] if secid else "")
    for node in (graph.get("nodes") or {}).get("stocks") or []:
        if node.get("secid") == secid or node.get("code") == code:
            return [link.get("keyword") for link in node.get("links") or []
                    if link.get("event_type") == group and link.get("keyword")]
    return []


def _calibrated_stats(graph: Dict[str, Any], group: str, keywords: List[str],
                      exposure: float, horizon: str) -> Tuple[Dict[str, Any], str]:
    calibration = graph.get("calibration") or {}
    containers = [calibration.get("by_event_type_keyword") or {},
                  calibration.get("by_event_type_sign") or {},
                  calibration.get("by_event_type") or {}]
    keys = [f"{group}::{kw}" for kw in keywords or []]
    keys.append(f"{group}::{_exposure_sign(exposure)}")
    keys.append(group)
    for key in keys:
        for container in containers:
            stats = (container.get(key) or {}).get(horizon) or {}
            if stats and stats.get("count"):
                if "::" in key and int(stats.get("count") or 0) >= 5:
                    return stats, key
    for key in keys:
        for container in containers:
            stats = (container.get(key) or {}).get(horizon) or {}
            if stats and stats.get("count"):
                return stats, key
    return {}, "unavailable"


def predict_for_assessment(assessment: Dict[str, Any], graph: Optional[Dict[str, Any]] = None,
                           as_of: Optional[str] = None) -> Dict[str, Any]:
    graph = graph if graph is not None else load_graph()
    as_of = as_of or assessment.get("received_at") or _today()
    as_of = str(as_of)[:10]
    group = _event_group(assessment)
    input_stocks = assessment.get("stocks") or []
    if not input_stocks:
        graph_stocks = (graph.get("nodes") or {}).get("stocks") or []
        resolved = []
        for stk in graph_stocks:
            links = [link for link in stk.get("links") or [] if link.get("event_type") == group]
            if not links:
                continue
            exposure = max((float(link.get("exposure") or 0) for link in links), key=abs, default=0.0)
            resolved.append({"code": stk.get("code"), "secid": stk.get("secid"), "name": stk.get("name"),
                             "exposure": exposure, "direction": assessment.get("direction") or 0.0})
        input_stocks = sorted(resolved, key=lambda x: abs(float(x.get("exposure") or 0)), reverse=True)[:12]
    stock_predictions = []
    for stk in input_stocks:
        code = str(stk.get("code") or stk.get("secid") or "")
        secid = secid_from_code(code) if code else ""
        exposure = float(stk.get("exposure") or stk.get("relevance") or 0.5)
        direction = float(stk.get("direction") or assessment.get("direction") or 0.0)
        keywords = _stock_keywords(graph, stk, group)
        predicted_returns: Dict[str, Any] = {}
        for h in DAY_HORIZONS + MINUTE_HORIZONS:
            hs = str(h)
            stats, prior_group = _calibrated_stats(graph, group, keywords, exposure, hs)
            mean = stats.get("mean")
            count = stats.get("count") or 0
            if mean is not None and count:
                sign = 1.0 if exposure >= 0 else -1.0
                pred = round(mean * sign * min(1.5, max(0.3, abs(exposure))), 4)
                basis = "calibrated_graph"
                confidence = round(min(1.0, count / 15.0), 4)
            else:
                scale = math.sqrt(max(1, int(h)) / 5.0)
                pred = round(exposure * 0.02 * scale, 4) if exposure else None
                basis = "seed_heuristic"
                confidence = 0.15
            predicted_returns[hs] = {"predicted": pred, "basis": basis, "confidence": confidence,
                                     "prior_count": count, "prior_group": prior_group}
        stock_predictions.append({
            "code": code, "secid": secid, "name": stk.get("name"), "exposure": exposure,
            "direction": direction, "predicted_returns": predicted_returns,
        })
    return {
        "event_group": group,
        "as_of": as_of,
        "source": "event_knowledge_graph",
        "stock_predictions": stock_predictions,
        "note": "事件图谱预测用于排序/观察优先级；非自动交易指令，需等待真实收益回填后校准。",
    }


def ingest_impact_ledger(graph_path: str = GRAPH_FILE) -> Dict[str, Any]:
    """把未来突发消息账本写入图谱：未完成预测给预测，已完成真实收益参与校准。"""
    import _event_impact as impact  # noqa: WPS433
    graph = load_graph(graph_path)
    samples = graph.setdefault("samples", [])
    seen = {s.get("sample_id") for s in samples}
    rows = impact._load_ledger(impact.LEDGER_FILE)
    added = updated = 0
    for row in rows:
        if row.get("event_type"):
            group = str(row["event_type"])
        else:
            group = _event_group(row)
        if not group:
            continue
        event_predictions = predict_for_assessment(row, graph, as_of=str(row.get("received_at") or _today())[:10])
        if not row.get("knowledge_graph_prediction"):
            row["knowledge_graph_prediction"] = event_predictions
            updated += 1
        outcomes_by_code = {str(s.get("code")): s.get("outcomes") or {} for s in row.get("stocks") or []}
        for stk in event_predictions.get("stock_predictions") or []:
            sid = f"{row.get('fingerprint') or row.get('event_id')}__{stk.get('secid')}__minute"
            actual = {}
            outcomes = outcomes_by_code.get(str(stk.get("code"))) or {}
            for m in MINUTE_HORIZONS:
                v = outcomes.get("%dm" % m)
                actual[str(m)] = v.get("return_pct") if isinstance(v, dict) else v
            status = "done" if all(actual.get(str(m)) is not None for m in MINUTE_HORIZONS) else "pending"
            sample = {
                "sample_id": sid, "event_id": row.get("event_id"), "event_type": group, "group": group,
                "secid": stk.get("secid"), "code": stk.get("code"), "name": stk.get("name"),
                "exposure": stk.get("exposure"), "keywords": [group],
                "unit": "minute", "observed_at": str(row.get("received_at") or _today())[:10],
                "status": status, "actual_returns": actual,
                "predictions": {str(m): {"predicted": (stk.get("predicted_returns") or {}).get(str(m), {}).get("predicted"),
                                          "basis": (stk.get("predicted_returns") or {}).get(str(m), {}).get("basis", "seed_heuristic"),
                                          "confidence": (stk.get("predicted_returns") or {}).get(str(m), {}).get("confidence", 0.15),
                                          "prior_count": 0}
                                  for m in MINUTE_HORIZONS},
            }
            if sid in seen:
                for i, old in enumerate(samples):
                    if old.get("sample_id") == sid:
                        samples[i] = sample
                        break
            else:
                samples.append(sample)
                seen.add(sid)
                added += 1
    impact._save_ledger(impact.LEDGER_FILE, rows)
    graph["calibration"] = _build_calibration(samples, DAY_HORIZONS + MINUTE_HORIZONS)
    graph.setdefault("meta", {})["last_ledger_sync"] = dt.datetime.now().isoformat(timespec="seconds")
    _dump_json(graph, graph_path)
    return {"added": added, "updated_ledger": updated, "samples": len(samples)}


# --------------------------------------------------------------------------- CLI
def _print_summary(graph: Dict[str, Any]) -> None:
    meta = graph.get("meta") or {}
    print("event knowledge graph generated: %s" % meta.get("generated_at"))
    print("candidate stocks: %d | horizons: %s" % (meta.get("candidate_count"), meta.get("horizons")))
    validation = graph.get("validation") or {}
    overall = validation.get("overall") or {}
    print("validation overall:")
    for h, v in overall.items():
        print("  T%-3s count=%3d MAE=%.3f bias=%.3f dir_hit=%.2f corr=%s zero_mae=%.3f" %
              (h, v.get("count", 0), v.get("mae", 0), v.get("bias", 0),
               v.get("direction_hit_rate", 0), v.get("correlation"), v.get("baseline_zero_mae", 0)))
    print("by_event_type:", json.dumps(validation.get("by_event_type") or {}, ensure_ascii=False))
    print("pending samples: %d" % len(graph.get("pending_samples") or []))


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Build/refresh event knowledge graph")
    parser.add_argument("--build", action="store_true", help="build graph from event library + real prices")
    parser.add_argument("--ingest-ledger", action="store_true", help="attach predictions to event impact ledger and calibrate real outcomes")
    parser.add_argument("--as-of", default=None, help="walk-forward cutoff date YYYY-MM-DD")
    parser.add_argument("--max-per-keyword", type=int, default=6)
    parser.add_argument("--output", default=GRAPH_FILE)
    args = parser.parse_args(argv)
    if args.build:
        graph = build_graph(as_of=args.as_of, max_per_keyword=args.max_per_keyword)
        _dump_json(graph, args.output)
        _print_summary(graph)
        return 0
    if args.ingest_ledger:
        result = ingest_impact_ledger(args.output)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
