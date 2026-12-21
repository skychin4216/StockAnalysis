# -*- coding: utf-8 -*-
"""涨停强趋势「防卖飞」豁免共享层（2026-12-21，PC/APK 同口径）。

回答用户两个问题：
  1) 豁免会不会导致后续承受下跌风险？→ 加**四大指数闸门**：四大指数（上证 sh000001 /
     科创50 sh000688 / 创业板 sz399006 / 深证成指 sz399001）至少 2 个 UP
     （close>MA20 且 MA20>5日前MA20）才允许豁免；大盘弱势(<=1)直接不豁免，
     个股自身仍要求 MA5>MA10>MA20 且 MA20 上行、守 MA10。
  2) 同一只票执行过一次防卖飞后，下一次是否减小豁免概率？→ 是。按「涨停波段」计数：
     第 1 次：高抛只减 1/3（卖 0.33 留 0.67）；
     第 2 次：递减为只减 1/2（卖 0.50 留 0.50）；
     第 3 次起：豁免关闭，按正常做T/止盈规则执行。
     换新涨停（lu_date 变化）或距上次使用超过 10 天则重新计数。

状态文件：data/limit_guard_state.json（PC 与 APK 各自维护本机计数）。
"""
from __future__ import print_function

import datetime
import io
import json
import os
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SMALL = os.path.dirname(HERE)
ROOT = os.path.dirname(SMALL)
STATE_PATH = os.path.join(ROOT, "data", "limit_guard_state.json")
INDEX_CODES = ("sh000001", "sh000688", "sz399006", "sz399001")
MARKET_MIN_UP = 2
MAX_EXEMPT = 2          # 最多豁免 2 次（第3次起关闭）
RESET_DAYS = 10

_INDEX_CACHE = {"ts": 0.0, "store": None}


def _f(x, k):
    try:
        return float(x.get(k) or 0)
    except (TypeError, ValueError, AttributeError):
        return 0.0


def _thr(code, name=""):
    c = str(code or "")[-6:]
    nm = str(name or "").upper().replace("*", "")
    if nm.startswith("ST") or "退" in str(name or ""):
        return 4.8
    if c.startswith(("30", "68")):
        return 19.0
    if c.startswith(("8", "4")):
        return 29.0
    return 9.5


def _load_index_store():
    """轻量加载四大指数日线（分片优先，绝不回退全量 400MB 库）。"""
    now = time.time()
    if _INDEX_CACHE["store"] and now - _INDEX_CACHE["ts"] < 120:
        return _INDEX_CACHE["store"]
    store = {}
    try:
        from kline import kline_store as K
        store = K.load_store_for(list(INDEX_CODES)) or {}
    except Exception:
        store = {}
    if len(store) < 2:
        try:
            p = os.path.join(ROOT, "data", "index_market.json")
            doc = json.load(io.open(p, encoding="utf-8"))
            for c in INDEX_CODES:
                ent = (doc.get("codes") or {}).get(c)
                if ent and c not in store:
                    store[c] = ent
        except Exception:
            pass
    _INDEX_CACHE["ts"] = now
    _INDEX_CACHE["store"] = store
    return store


def four_index_state(store=None, asof=None):
    """返回 (up_count, total, detail)。UP=close>MA20 且 MA20>5日前MA20。"""
    st = store if store else _load_index_store()
    detail = {}
    up = total = 0
    for ic in INDEX_CODES:
        snaps = [s for s in ((st.get(ic) or {}).get("snaps") or [])
                 if _f(s, "close") > 0 and (asof is None or str(s.get("date") or "") <= str(asof))]
        if len(snaps) < 25:
            continue
        cl = [_f(s, "close") for s in snaps]
        ma20 = sum(cl[-20:]) / 20.0
        ma20_prev = sum(cl[-25:-5]) / 20.0
        is_up = bool(cl[-1] > ma20 and ma20 > ma20_prev)
        detail[ic] = "UP" if is_up else "MID/DOWN"
        total += 1
        if is_up:
            up += 1
    return up, total, detail


def market_ok(store=None, asof=None, min_up=MARKET_MIN_UP):
    up, total, detail = four_index_state(store=store, asof=asof)
    if total < 2:
        return True, up, total, "指数数据不足(放行)"
    ok = up >= min_up
    names = {"sh000001": "上证", "sh000688": "科创50",
             "sz399006": "创业板", "sz399001": "深成指"}
    note = "四大指数UP %d/%d(%s)" % (
        up, total, " ".join("%s%s" % (names.get(k, k), v) for k, v in detail.items()))
    return ok, up, total, note


def load_state():
    try:
        doc = json.load(io.open(STATE_PATH, encoding="utf-8"))
        if isinstance(doc, dict):
            doc.setdefault("codes", {})
            return doc
    except Exception:
        pass
    return {"updated": "", "codes": {}}


def save_state(doc):
    try:
        doc["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
        os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
        tmp = STATE_PATH + ".tmp"
        with io.open(tmp, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=1)
        os.replace(tmp, STATE_PATH)
    except Exception:
        pass


def _days_between(d1, d2):
    try:
        a = datetime.date.fromisoformat(str(d1)[:10])
        b = datetime.date.fromisoformat(str(d2)[:10])
        return abs((b - a).days)
    except Exception:
        return 999


def use_count(code, lu_date, today=None):
    """返回该票在当前涨停波段的已豁免次数（换涨停日/超10天自动归零）。"""
    today = str(today or datetime.date.today().isoformat())[:10]
    doc = load_state()
    row = (doc.get("codes") or {}).get(str(code)[-8:]) or (doc.get("codes") or {}).get(str(code)) or {}
    if not row:
        return 0
    if str(row.get("lu_date") or "") != str(lu_date or ""):
        return 0
    if _days_between(row.get("last_date") or today, today) > RESET_DAYS:
        return 0
    return int(row.get("count") or 0)


def record_use(code, lu_date, today=None, action=""):
    """记录一次「防卖飞」豁免（同一天幂等，只记一次）。"""
    today = str(today or datetime.date.today().isoformat())[:10]
    doc = load_state()
    codes = doc.setdefault("codes", {})
    key = str(code)[-8:]
    row = codes.get(key) or {}
    if str(row.get("lu_date") or "") != str(lu_date or "") or \
            _days_between(row.get("last_date") or today, today) > RESET_DAYS:
        row = {"count": 0, "last_date": "", "lu_date": str(lu_date or "")}
    if str(row.get("last_date") or "") != today:
        row["count"] = int(row.get("count") or 0) + 1
        row["last_date"] = today
        row["last_action"] = str(action or "")
        codes[key] = row
        save_state(doc)
    return int(row.get("count") or 0)


def _cap_for(count):
    if count <= 0:
        return 0.33, "首次豁免"
    if count == 1:
        return 0.50, "第2次递减"
    return 1.0, "豁免已用尽"


def evaluate(snaps=None, code=None, px=0.0, store=None, today=None, name=""):
    """涨停强趋势 + 大盘闸 + 递减计数 综合判定。

    返回 dict：hit / base_hit / market_ok / market_up / market_note /
    use_count / level / cap_sell_pct / keep_pct / ma5/ma10/ma20 / lu_low / lu_date / why。
    """
    today = str(today or datetime.date.today().isoformat())[:10]
    out = {"hit": False, "base_hit": False, "market_ok": False, "market_up": 0,
           "market_total": 0, "market_note": "", "use_count": 0, "level": "",
           "cap_sell_pct": 1.0, "keep_pct": 0.0, "why": "K线不足"}
    rows = [s for s in (snaps or []) if _f(s, "close") > 0]
    if len(rows) < 25:
        return out
    cl = [_f(s, "close") for s in rows]
    lo = [_f(s, "low") or _f(s, "close") for s in rows]
    n = len(cl)
    thr = _thr(code, name)
    lu = None
    for j in range(max(1, n - 10), n):
        if cl[j - 1] > 0 and (cl[j] / cl[j - 1] - 1.0) * 100.0 >= thr:
            lu = j
    ma5 = sum(cl[-5:]) / 5.0
    ma10 = sum(cl[-10:]) / 10.0
    ma20 = sum(cl[-20:]) / 20.0
    ma20p = sum(cl[-25:-5]) / 20.0 if n >= 25 else ma20
    try:
        pxv = float(px) if px and float(px) > 0 else cl[-1]
    except (TypeError, ValueError):
        pxv = cl[-1]
    out.update({"ma5": round(ma5, 3), "ma10": round(ma10, 3), "ma20": round(ma20, 3)})
    if lu is None:
        out["why"] = "近10日无涨停"
        return out
    lu_low = min(lo[max(0, lu - 1):min(n, lu + 2)])
    lu_date = str(rows[lu].get("date") or "")
    base_hit = bool(ma5 > ma10 > ma20 and ma20 >= ma20p and pxv >= ma10 * 0.99)
    out.update({"lu_low": round(lu_low, 3), "lu_date": lu_date, "base_hit": base_hit})
    mok, mup, mtot, mnote = market_ok(store=store, asof=None)
    out.update({"market_ok": mok, "market_up": mup, "market_total": mtot, "market_note": mnote})
    cnt = use_count(code, lu_date, today=today)
    cap, level = _cap_for(cnt)
    out.update({"use_count": cnt, "level": level, "cap_sell_pct": cap,
                "keep_pct": round(1.0 - cap, 2)})
    if not base_hit:
        out["why"] = "涨停但趋势/MA10未满足"
        return out
    if not mok:
        out["why"] = "涨停强趋势但大盘弱势不豁免(%s)" % mnote
        return out
    if cnt >= MAX_EXEMPT:
        out["why"] = "涨停强趋势但同票已豁免%d次→第%d次不再豁免(%s)" % (cnt, cnt + 1, mnote)
        return out
    out["hit"] = True
    out["why"] = ("%s(%s涨停,MA5>MA10>MA20,守MA10 %.2f,卖%.0f%%留%.0f%%,%s)"
                  % (level, lu_date, ma10, cap * 100, (1 - cap) * 100, mnote))
    return out
