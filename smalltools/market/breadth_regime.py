# -*- coding: utf-8 -*-
"""市场宽度（冰点/沸点）做T偏置 —— 单一事实源（PC/APK 同口径，2026-12-22）。

数据：`data/stats/ice_boil_stats_latest.json`（smalltools/market/ice_boil_stats.py 产出；
今日全市场上涨占比 up_ratio = 上涨家数 / (上涨+下跌)）。

A/B 证据（`smalltools/bt/breadth_t_direction_ab.py`，2010-12~2026-12，841 只，日线近似）：
  · 冰点(<=20%)：正T 胜率 83.0% / 均 +0.67pp（超额 +0.14pp）；反T 76.3% / +0.40pp（超额 -0.05pp）
  · 偏冷(20~35%)：正T 78.5% / +0.58pp（超额 +0.06pp）；反T 75.9% / +0.45pp（超额 +0.00pp）
  · 中性/偏热/沸点：正T/反T 超额都≈0（沸点正T 76.1%/+0.54 vs 反T 76.4%/+0.45，不足以硬反T）
  → 结论：冰点/偏冷 → 做T方向偏高正T（先买后卖），且不恐慌低位多卖；沸点只提示不追高，不改方向。
"""
from __future__ import annotations
import json
import os
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LATEST = os.path.join(ROOT, "data", "stats", "ice_boil_stats_latest.json")
NOTIFY_STATE = os.path.join(ROOT, "data", "stats", "ice_notify_state.json")
_IDX_CODES = ("sh000001", "sh000688", "sz399006", "sz399001")
_IDX_NAMES = {"sh000001": "上证", "sh000688": "科创50", "sz399006": "创业板", "sz399001": "深证成指"}
_CACHE = {"mtime": 0.0, "data": None}
_DOC_CACHE = {"mtime": 0.0, "doc": None}
_IDX_CACHE = {"ts": 0.0, "res": None}

BUCKETS = (
    ("冰点", 0.0, 0.20),
    ("偏冷", 0.20, 0.35),
    ("中性", 0.35, 0.65),
    ("偏热", 0.65, 0.80),
    ("沸点", 0.80, 1.01),
)

# 做T偏置表（与 A/B 结论一致；改这里必须同步 APK PositionAdvice.MarketBreadth）
BIAS = {
    "冰点": {"prefer": "T_BUY", "label": "正T优先", "sell_cap": 0.40,
             "note": "宽度冰点(<=20%)：正T胜率83.0%/均+0.67pp，反T76.3%/+0.40pp → 先买后卖(正T)为主，不恐慌低位多卖",
             "ev": "冰点历史：正T胜率83.0%/均+0.67%、反T胜率76.3%/均+0.40%（2010-2026 A/B）"},
    "偏冷": {"prefer": "T_BUY", "label": "正T优先", "sell_cap": 0.40,
             "note": "宽度偏冷(20~35%)：正T胜率78.5%/均+0.58pp，反T75.9%/+0.45pp → 正T略优，少追跌卖出",
             "ev": "偏冷历史：正T胜率78.5%/均+0.58%、反T胜率75.9%/均+0.45%（2010-2026 A/B）"},
    "中性": {"prefer": "", "label": "无偏置", "sell_cap": 1.0,
             "note": "宽度中性(35~65%)：正反T历史超额均≈0，方向按原缺口/趋势规则",
             "ev": "中性历史：正T胜率74.2%/均+0.47%、反T76.6%/均+0.46%（无明显方向优势）"},
    "偏热": {"prefer": "", "label": "不追高", "sell_cap": 1.0,
             "note": "宽度偏热(65~80%)：不追高，冲高可先减(反T谨慎)，但不强制方向",
             "ev": "偏热历史：正T胜率74.0%/均+0.50%、反T76.4%/均+0.45%（差≈0）"},
    "沸点": {"prefer": "", "label": "不追高", "sell_cap": 1.0,
             "note": "宽度沸点(>=80%)：过热不追高、冲高先卖(反T谨慎)，统计不足以强制反T",
             "ev": "沸点历史：正T胜率76.1%/均+0.54%、反T76.4%/均+0.45%（差≈0）"},
}


def classify(up_ratio):
    try:
        u = float(up_ratio)
    except (TypeError, ValueError):
        return ""
    for name, lo, hi in BUCKETS:
        if lo <= u < hi:
            return name
    return ""


def _load_doc():
    """读 ice_boil_stats_latest.json 全文（mtime 缓存）。"""
    try:
        st = os.stat(LATEST)
        if _DOC_CACHE["doc"] is not None and _DOC_CACHE["mtime"] == st.st_mtime:
            return _DOC_CACHE["doc"]
        with open(LATEST, encoding="utf-8") as f:
            doc = json.load(f) or {}
    except Exception:  # noqa: BLE001
        return {}
    _DOC_CACHE["mtime"] = st.st_mtime
    _DOC_CACHE["doc"] = doc
    return doc


def load_current():
    """读最新宽度统计（按 mtime 缓存）：{ok, date, regime, up_ratio, up, down, vol_kind, ...}。"""
    try:
        st = os.stat(LATEST)
    except OSError:
        return {"ok": False, "regime": "", "up_ratio": None}
    if _CACHE["data"] is not None and _CACHE["mtime"] == st.st_mtime:
        return _CACHE["data"]
    try:
        with open(LATEST, encoding="utf-8") as f:
            d = json.load(f)
        t = d.get("today") or {}
        ur = t.get("up_ratio")
        if ur is None:
            raise ValueError("no up_ratio")
        reg = classify(ur)
        out = {"ok": True, "date": t.get("date"), "regime": reg,
               "up_ratio": round(float(ur), 4), "up": t.get("up"),
               "down": t.get("down"), "flat": t.get("flat"),
               "limit_up": t.get("limit_up"), "limit_down": t.get("limit_down"),
               "amount_yi": t.get("amount_yi"),
               "vol_ratio20": t.get("vol_ratio20"),
               "vol_kind": t.get("vol_kind") or "",
               "ts": d.get("ts")}
    except Exception:  # noqa: BLE001
        out = {"ok": False, "regime": "", "up_ratio": None}
    _CACHE["mtime"] = st.st_mtime
    _CACHE["data"] = out
    return out


def is_volume_ice():
    """今日是否「放量冰点」（宽度冰点且量比>=1.2）。

    2026-12-26：要求统计日期=当天，避免旧文件（未更新）跨日误放行回补。
    """
    cur = load_current()
    if not cur.get("ok") or cur.get("regime") != "冰点":
        return False
    if str(cur.get("date") or "") != time.strftime("%Y-%m-%d"):
        return False
    return str(cur.get("vol_kind") or "") == "放量冰点"


def four_index_up(store=None, asof=None):
    """四大指数（上证/科创50/创业板/深证成指）趋势 UP 数。

    口径与 PC wbo_short.four_index_state / APK FourIndexGate 一致：
    UP = close > MA20 且 MA20(今) > MA20(5日前)。缺数据返回 ok=False。
    """
    now = time.time()
    if store is None and asof is None and _IDX_CACHE["res"] and now - _IDX_CACHE["ts"] < 60:
        return _IDX_CACHE["res"]
    st = store
    if st is None:
        try:
            from kline.kline_store import load_store_for
            st = load_store_for(list(_IDX_CODES)) or {}
        except Exception:  # noqa: BLE001
            st = {}
    up = 0
    detail = {}
    for c in _IDX_CODES:
        item = (st or {}).get(c) or {}
        snaps = [s for s in (item.get("snaps") or [])
                 if s.get("close") and (asof is None or str(s.get("date") or "") <= str(asof))]
        if len(snaps) < 25:
            continue
        cl = [float(s.get("close") or 0) for s in snaps]
        i = len(cl) - 1
        ma20 = sum(cl[i - 19:i + 1]) / 20.0
        ma20_prev = sum(cl[i - 24:i - 4]) / 20.0
        is_up = bool(cl[i] > ma20 and ma20 > ma20_prev)
        detail[_IDX_NAMES[c]] = "UP" if is_up else "MID/DOWN"
        if is_up:
            up += 1
    res = {"up": up, "total": len(detail), "detail": detail,
           "ok": len(detail) >= 2,
           "note": "四大指数UP %d/%d（%s）" % (
               up, len(detail) or 4,
               " ".join("%s%s" % (k, v) for k, v in detail.items()) or "无数据")}
    if store is None and asof is None:
        _IDX_CACHE.update(ts=now, res=res)
    return res


def four_index_up_ok(min_up=3, store=None, asof=None):
    """四指数至少 min_up 个 UP（2026-12-26 晚起不再作抄底/回补前置闸，改由 market.buy_point_signal 三类买点；保留兼容/旧报告对照）。数据不足 fail-closed。"""
    r = four_index_up(store=store, asof=asof)
    return bool(r["ok"] and r["total"] >= min_up and r["up"] >= min_up), r


def _vol_split_map():
    doc = _load_doc()
    out = {}
    for r in ((doc.get("breadth_stats") or {}).get("ice_vol_split") or []):
        label = str(r.get("bucket") or "")
        if "缩量" in label:
            key = "缩量冰点"
        elif "放量" in label:
            key = "放量冰点"
        elif "平量" in label:
            key = "平量冰点"
        else:
            continue
        f5 = r.get("fwd5") or {}
        out[key] = {"n": int(r.get("days") or 0),
                    "win": f5.get("up_prob"), "avg": f5.get("avg")}
    return out


def ice_notification_text(cur=None):
    """构造宽度冰点通知 (title, content)；非冰点返回 None。"""
    cur = cur or load_current()
    if not cur.get("ok") or cur.get("regime") != "冰点":
        return None
    d = str(cur.get("date") or "")
    ur = float(cur.get("up_ratio") or 0) * 100
    up, down, flat = cur.get("up"), cur.get("down"), cur.get("flat")
    lu, ld = cur.get("limit_up"), cur.get("limit_down")
    amt = cur.get("amount_yi")
    vol_kind = str(cur.get("vol_kind") or "")
    vr = cur.get("vol_ratio20")
    idx = four_index_up()
    split = _vol_split_map()
    title = "🧊 宽度冰点通知 %s" % (d or "")
    lines = [
        "今日(%s)全市场：涨%s / 跌%s / 平%s，上涨占比 %.1f%%（<=20%% 宽度冰点）；涨停%s 跌停%s；成交额%s亿。"
        % (d or "—", up, down, flat, ur, lu, ld, amt),
        "量能定性：%s%s" % (
            vol_kind or "量能未知",
            ("（量比20日 %.2f；<0.8 缩量 / >=1.2 放量）" % float(vr)) if vr is not None else ""),
        "历史同窗口径（宽度冰点按量能拆分）：",
        "· 缩量冰点(vr<0.8) n=%s 近5日上涨概率 %s%% / 均值 %s%%（更危险，缩量阴跌不闭眼抄）"
        % ((split.get("缩量冰点") or {}).get("n", "—"),
           (split.get("缩量冰点") or {}).get("win", "—"),
           (split.get("缩量冰点") or {}).get("avg", "—")),
        "· 放量冰点(vr>=1.2) n=%s 近5日上涨概率 %s%% / 均值 %s%%（恐慌换手，反弹胜率更高）"
        % ((split.get("放量冰点") or {}).get("n", "—"),
           (split.get("放量冰点") or {}).get("win", "—"),
           (split.get("放量冰点") or {}).get("avg", "—")),
        "· 平量冰点(0.8~1.2) n=%s 近5日上涨概率 %s%% / 均值 %s%%"
        % ((split.get("平量冰点") or {}).get("n", "—"),
           (split.get("平量冰点") or {}).get("win", "—"),
           (split.get("平量冰点") or {}).get("avg", "—")),
        "四指数：%s → 抄底闸（需>=3个共振UP）%s"
        % (idx.get("note"), "通过" if (idx.get("ok") and idx.get("up", 0) >= 3) else "未通过"),
        "操作口径：宽度冰点≠直接抄底；后续只有上证/深证/科创50/创业板至少3个共振向上才抄底；"
        "出现抄底信号会推送通知。放量冰点或四指数≥3 UP 时 NET_REDUCE/做T需要买回；"
        "缩量冰点（今日属此类则）不追高、低位不恐慌多卖。",
    ]
    return title, "\n".join(lines)


def notify_ice(force=False, repeat=False):
    """宽度冰点时写入通知/推送（同一交易日+同量能只发一次；repeat=True 允许重发）。"""
    cur = load_current()
    msg = ice_notification_text(cur)
    if not msg:
        return {"ok": False, "skipped": True, "why": "非宽度冰点"}
    title, content = msg
    day_key = "%s|%s" % (cur.get("date") or "", cur.get("vol_kind") or "")
    state = {}
    try:
        with open(NOTIFY_STATE, encoding="utf-8") as f:
            state = json.load(f) or {}
    except Exception:  # noqa: BLE001
        state = {}
    if not repeat and state.get("last_key") == day_key:
        return {"ok": False, "skipped": True, "why": "今日已通知(%s)" % day_key}
    try:
        from push import push_channel as PC
        cfg = PC.load_notify_cfg() or {}
        sent = bool(PC.push(title, content, cfg, kind="notice", relay=False,
                            force=bool(force)))
        if not sent:
            # 微信被时段门控/失败时也确保落入 PC「通知」历史（APK 中继由 relay_push force 推）
            try:
                PC._record_notify(title, content, "notice")
            except Exception:  # noqa: BLE001
                pass
        try:
            PC.relay_push(title, content, cfg, kind="notice", force=True)
        except Exception:  # noqa: BLE001
            pass
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)[:120], "title": title}
    try:
        state.update(last_key=day_key, ts=time.strftime("%Y-%m-%d %H:%M:%S"), title=title)
        os.makedirs(os.path.dirname(NOTIFY_STATE), exist_ok=True)
        with open(NOTIFY_STATE, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=1)
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, "title": title, "content": content, "sent": sent}


def bias(regime=None):
    """返回偏置 dict：{ok, regime, up_ratio, prefer, label, sell_cap, note, ev}。"""
    cur = load_current()
    if not regime:
        regime = cur.get("regime") if cur.get("ok") else ""
    b = BIAS.get(regime or "")
    if not b:
        return {"ok": False, "regime": regime or "", "up_ratio": cur.get("up_ratio"),
                "date": cur.get("date"), "prefer": "", "label": "",
                "sell_cap": 1.0, "note": "", "ev": ""}
    out = {"ok": True, "regime": regime, "up_ratio": cur.get("up_ratio"),
           "date": cur.get("date"), **b}
    return out


if __name__ == "__main__":
    cur = load_current()
    print(json.dumps(cur, ensure_ascii=False, indent=1))
    print(json.dumps(bias(cur.get("regime")), ensure_ascii=False, indent=1))
