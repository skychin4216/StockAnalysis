# -*- coding: utf-8 -*-
"""板块 ETF 趋势闸门（2026-12-18 用户口径）。

按「PC 日更结论、APK 只读」单一事实源：
  · 数据：`data/etf_holdings.json`（ETF → 主题/重仓股）+ `data/etf_kline.json`（ETF 日线）
  · 输出：`data/etf_sector_trend.json` + `app/src/main/assets/data/etf_sector_trend.json`
  · 规则：close < MA20 或 MA20 下行 → down；close > MA5 且 MA20 上行 → up；其余 flat
  · 选股：候选池/优先标签过滤 down 板块成分（PC/APK 同口径）

用法：python smalltools/screen/etf_sector_trend.py [--json]
"""
import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SMALL = os.path.dirname(HERE)
ROOT = os.path.dirname(SMALL)
for _p in (SMALL, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# 补充主题 ETF（etf_holdings.json 的 27 只未覆盖这些行业）
SECTOR_ETF_EXTRA = {"化学制品": "sz159870", "电网设备": "sh561580"}

OUT = os.path.join(ROOT, "data", "etf_sector_trend.json")
APK_ASSET = os.path.join(ROOT, "app", "src", "main", "assets", "data",
                         "etf_sector_trend.json")


def _full(code):
    s = str(code or "").strip().lower()
    d = "".join(ch for ch in s if ch.isdigit())[-6:]
    if len(d) < 6:
        return s
    if s.startswith("sh") or s.endswith(".sh") or d[0] in "5":
        return "sh" + d
    return "sz" + d


def _ma(xs, n):
    return sum(xs[-n:]) / n if len(xs) >= n else (sum(xs) / len(xs) if xs else 0.0)


QMT_STORE = os.path.join(ROOT, "data", "qmt_bridge", "qmt_kline_store.json")
QMT_EXPORT = os.path.join(ROOT, "data", "qmt_bridge", "kline_export.json")
QMT_REQ_STAMP = os.path.join(ROOT, "data", "qmt_bridge", "etf_request_last.json")


def _norm_date(d):
    s = str(d or "")
    if len(s) == 8 and s.isdigit():
        return "%s-%s-%s" % (s[:4], s[4:6], s[6:8])
    return s[:10]


def _refresh_from_qmt(kl, keys):
    """QMT 桥接日线（2026-12-19 接入）：qmt_kline_store 全历史 + kline_export 当日 1 根。

    仅当 QMT 该 ETF 已有 ≥25 根且末根日期不旧于现有缓存时整体替换（不混用两个复权源）。
    """
    qbars = {}
    for path in (QMT_STORE, QMT_EXPORT):
        try:
            b = (json.load(open(path, encoding="utf-8")) or {}).get("bars") or {}
        except Exception:
            continue
        for k in keys:
            if b.get(k):
                by = qbars.setdefault(k, {})
                for r in b[k]:
                    try:
                        d = _norm_date(r.get("date"))
                        c = float(r.get("close") or 0)
                        if not d or c <= 0:
                            continue
                        by[d] = {"date": d, "open": float(r.get("open") or c), "close": c,
                                 "high": float(r.get("high") or c), "low": float(r.get("low") or c),
                                 "volume": float(r.get("volume") or 0)}
                    except (TypeError, ValueError):
                        continue
    n = 0
    for key in keys:
        by = qbars.get(key) or {}
        if len(by) < 25:
            continue
        rows = [by[d] for d in sorted(by)][-400:]
        ent = kl.get(key) or {"name": key}
        old = ent.get("snaps") or []
        old_last = str(old[-1].get("date") or "")[:10] if old else ""
        if rows[-1]["date"] >= old_last:
            ent["snaps"] = rows
            ent.setdefault("name", key)
            kl[key] = ent
            n += 1
    return n


def _request_qmt_etf(keys):
    """每日一次把 ETF 码排进 QMT 桥接队列（历史 + 当日 1 根）；QMT 未运行则无副作用。"""
    try:
        today = time.strftime("%Y-%m-%d")
        try:
            if json.load(open(QMT_REQ_STAMP, encoding="utf-8")).get("date") == today:
                return
        except Exception:
            pass
        os.makedirs(os.path.dirname(QMT_REQ_STAMP), exist_ok=True)
        with open(QMT_REQ_STAMP, "w", encoding="utf-8") as f:
            json.dump({"date": today, "ts": time.time()}, f)
        try:
            from qmt import qmt_history_sync as qh
            qh.request_etf()
        except Exception:
            pass
        try:
            from qmt import qmt_request as qr
            qr.request(keys)
        except Exception:
            pass
    except Exception:  # noqa: BLE001
        pass


def _refresh_kline(kl, codes):
    """补最新 ETF 日线：优先 QMT 桥接已有数据，再腾讯 fqkline 直连（东财在当前代理下不可达）。

    QMT 无数据时静默回落到腾讯；并把 ETF 排进 QMT 请求队列（QMT 运行时下次即用 QMT）。
    """
    try:
        import requests
        today = time.strftime("%Y-%m-%d")
        qmt_n = _refresh_from_qmt(kl, codes)
        sess = requests.Session()
        sess.trust_env = False
        hdr = {"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"}
        updated = 0
        for key in codes:
            ent = kl.get(key) or {}
            snaps = ent.get("snaps") or []
            if snaps and str(snaps[-1].get("date") or "")[:10] >= today:
                continue
            try:
                r = sess.get("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get",
                             params={"param": "%s,day,,,400,qfq" % key},
                             timeout=15, headers=hdr)
                if r.status_code != 200:
                    continue
                node = ((r.json() or {}).get("data") or {}).get(key) or {}
                lines = node.get("qfqday") or node.get("day") or []
                fresh = []
                for p in lines:
                    if len(p) < 6:
                        continue
                    try:
                        fresh.append({"date": str(p[0])[:10], "open": float(p[1]),
                                      "close": float(p[2]), "high": float(p[3]),
                                      "low": float(p[4]), "volume": float(p[5])})
                    except (TypeError, ValueError):
                        continue
                if fresh:
                    kl[key] = {"name": ent.get("name") or key, "snaps": fresh[-400:]}
                    updated += 1
            except Exception:  # noqa: BLE001
                continue
        if updated or qmt_n:
            with open(os.path.join(ROOT, "data", "etf_kline.json"), "w", encoding="utf-8") as f:
                json.dump(kl, f, ensure_ascii=False)
        _request_qmt_etf(codes)
        return updated + qmt_n
    except Exception:
        return 0


def build(refresh=True):
    try:
        funds = json.load(open(os.path.join(ROOT, "data", "etf_holdings.json"),
                               encoding="utf-8")).get("funds") or []
    except Exception as e:
        return {"ok": False, "error": "etf_holdings 读取失败: %s" % e}
    for theme, etf in SECTOR_ETF_EXTRA.items():
        funds.append({"code": etf[-6:], "name": theme + "ETF", "theme": theme, "top": []})
    try:
        kl = json.load(open(os.path.join(ROOT, "data", "etf_kline.json"),
                            encoding="utf-8")) or {}
    except Exception as e:
        return {"ok": False, "error": "etf_kline 读取失败: %s" % e}
    if refresh:
        _refresh_kline(kl, [_full(f.get("code")) for f in funds])

    sectors = {}
    stock_overrides = {}
    asof = ""
    for f in funds:
        code = str(f.get("code") or "")
        key = _full(code)
        ent = kl.get(key) or {}
        snaps = ent.get("snaps") or []
        if len(snaps) < 25:
            continue
        closes = [float(b.get("close") or 0) for b in snaps if b.get("close")]
        if len(closes) < 25:
            continue
        close = closes[-1]
        ma5 = _ma(closes, 5)
        ma20 = _ma(closes, 20)
        ma20_prev = _ma(closes[:-5], 20)
        if close < ma20 or ma20 < ma20_prev:
            trend = "down"
        elif close > ma5 and ma20 >= ma20_prev:
            trend = "up"
        else:
            trend = "flat"
        day = str(snaps[-1].get("date") or "")[:10]
        if day > asof:
            asof = day
        theme = str(f.get("theme") or f.get("name") or code)
        sectors[theme] = {
            "etf": key, "etf_name": f.get("name") or "", "asof": day,
            "trend": trend, "close": round(close, 4),
            "ma5": round(ma5, 4), "ma20": round(ma20, 4),
            "ma20_prev": round(ma20_prev, 4),
        }
        for top in (f.get("top") or []):
            sc = str(top.get("code") or "")
            if not sc:
                continue
            s6 = sc[-6:]
            # 同一票被多 ETF 覆盖时，取偏保守的趋势（down 优先）
            if s6 not in stock_overrides or trend == "down":
                stock_overrides[s6] = {"trend": trend, "sector": theme, "etf": key}
    # 行业映射补全：按 util.industry_map 把成分股映射到板块趋势（不只 ETF 前十大重仓）
    try:
        from util.industry_map import build_industry
        ind = build_industry() or {}
        for code, sector in ind.items():
            hit = sectors.get(sector) or sectors.get(str(sector).replace("Ⅱ", ""))
            if hit and (code not in stock_overrides or hit["trend"] == "down"):
                stock_overrides[str(code)[-6:]] = {
                    "trend": hit["trend"], "sector": sector, "etf": hit.get("etf")}
    except Exception:  # noqa: BLE001
        pass
    try:
        stale_days = (time.mktime(time.strptime(time.strftime("%Y-%m-%d"), "%Y-%m-%d"))
                      - time.mktime(time.strptime(asof, "%Y-%m-%d"))) / 86400 if asof else 999
    except Exception:
        stale_days = 999
    proxy = "etf"
    if stale_days > 10:
        # ETF 日线陈旧/网络不可达 → 用板块成分股（kline_store 最新日线）算同向趋势代理
        try:
            from statistics import median
            from kline.kline_store import load_store_for
            board = json.load(open(os.path.join(ROOT, "data", "board_index.json"),
                                   encoding="utf-8")) or {}
            groups = board.get("industry") or {}
            all_codes = sorted({c for cs in groups.values() for c in cs})
            kstore = {}
            for i in range(0, len(all_codes), 200):
                try:
                    kstore.update(load_store_for(all_codes[i:i + 200], bars=60))
                except Exception:
                    continue
            stock_overrides = {}
            latest = ""
            for sec, codes in groups.items():
                scores = []
                for c in codes:
                    snaps = (kstore.get(c) or {}).get("snaps") or []
                    if len(snaps) < 25:
                        continue
                    cl = [float(b.get("close") or 0) for b in snaps if b.get("close")]
                    if len(cl) < 25:
                        continue
                    px, m5, m20, m20p = cl[-1], _ma(cl, 5), _ma(cl, 20), _ma(cl[:-5], 20)
                    if px < m20 or m20 < m20p:
                        scores.append(-1)
                    elif px > m5 and m20 >= m20p:
                        scores.append(1)
                    else:
                        scores.append(0)
                    d = str(snaps[-1].get("date") or "")[:10]
                    if d > latest:
                        latest = d
                if not scores:
                    continue
                med = median(scores)
                tr = "down" if med < 0 else ("up" if med > 0 else "flat")
                sectors[sec] = {"etf": "(板块成分代理)", "etf_name": sec, "asof": latest,
                                "trend": tr, "proxy_n": len(scores)}
                for c in codes:
                    if c not in stock_overrides or tr == "down":
                        stock_overrides[c] = {"trend": tr, "sector": sec, "etf": "proxy"}
            if latest:
                asof = latest
                stale_days = 0.0
                proxy = "sector_stocks"
        except Exception:
            pass
    # 2026-12-30 早盘承接豁免名单（PC 算、双端消费；09:30~10:00 因果确认，盘后清空）
    exempt = []
    hms = time.strftime("%H%M")
    if "0930" <= hms <= "1000":
        try:
            from t import early_absorb as EA
            for c6, ov in (stock_overrides or {}).items():
                if (ov or {}).get("trend") == "down" and EA.confirm(c6, hms=hms).get("ok"):
                    exempt.append(str(c6)[-6:])
        except Exception:  # noqa: BLE001
            pass
    result = {
        "early_absorb_exempt": sorted(set(exempt)),
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "as_of": asof,
        "stale_days": round(stale_days, 1),
        "stale": stale_days > 10,
        "proxy": proxy,
        "caliber": "ETF close/MA5/MA20 + MA20斜率；down=排除，up/flat=可通过",
        "sectors": sectors,
        "stock_overrides": stock_overrides,
        "down_n": sum(1 for x in stock_overrides.values() if x["trend"] == "down"),
    }
    for path in (OUT, APK_ASSET):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=1)
    result["ok"] = True
    return result


def main():
    ap = argparse.ArgumentParser(description="板块ETF趋势闸门（双端结论资产）")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    r = build()
    if a.json:
        print(json.dumps(r, ensure_ascii=False))
        return 0 if r.get("ok") else 1
    if not r.get("ok"):
        print(r.get("error"))
        return 1
    print("ETF 板块 %d 个，覆盖重仓股 %d 只，down %d 只（asof %s）"
          % (len(r["sectors"]), len(r["stock_overrides"]), r["down_n"], r["as_of"]))
    print("写出", OUT, "和", APK_ASSET)
    return 0


if __name__ == "__main__":
    sys.exit(main())
