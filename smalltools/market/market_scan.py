# -*- coding: utf-8 -*-
"""盘中情报扫描器：每 10 分钟收集 → 与上次快照对比 → 有变动才推送微信。

覆盖（用户需求）：
  1. A股热门板块及切换情况（板块动量轮动，龙头）
  2. 美股涨幅 TOP10（权重股池实时）
  3. 韩国股市 TOP3（KOSPI 指数 + 权重股）
  4. 中国股市各板块龙头（轮动引擎 leaders）
  5. 投研机构 TOP5 最新研报（东财研报中心，按机构聚合）
  6. 实时财经快讯（东财 7x24）

用法：
  python market_scan.py --once            # 跑一次（采集+对比+通知）
  python market_scan.py --daemon          # 交易时段每 600 秒轮询（默认，与选股守护v3同频）
  python market_scan.py --daemon --interval 600
  python market_scan.py --once --force    # 强制推送（忽略变动检测）
"""
import argparse
import datetime
import json
import os
import re
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import time

sys.path.insert(0, TOOLS)
import requests  # noqa: E402
from util.industry_map import build_industry  # noqa: E402
from screen.rotation_engine import load_cache as rotation_load_cache, rotate as rotation_rotate  # noqa: E402
from push import push_channel # noqa: E402
import news.news_watch as _news_watch  # noqa: E402

ROOT = os.path.dirname(HERE)
APP_CONFIG = os.path.join(ROOT, "app", "src", "main", "assets", "data", "app_config.json")
LAST_SNAP = os.path.join(ROOT, "data", "last_scan.json")

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
PROXIES = {"http": None, "https": None}

# 美股权重股池（腾讯代码）
US_POOL = ("usAAPL,usMSFT,usNVDA,usGOOGL,usAMZN,usMETA,usTSLA,usAVGO,"
           "usAMD,usNFLX,usTSM,usCOST,usLLY,usJPM,usORCL,usCRM,usINTC,"
           "usQCOM,usCSCO,usMRK")
US_TOP = 10

# 韩国权重股池（腾讯韩股代码 + 中文名）
KR_POOL = [("kr005930", "三星电子"), ("kr000660", "SK海力士"),
           ("kr373220", "LG新能源"), ("kr005380", "现代汽车"),
           ("kr035420", "NAVER"), ("kr000270", "起亚")]
KR_TOP = 3
KR_INDEX = "100.KS11"  # 东财全球 KOSPI

# 全球指数（东财 secid → 中文名）
GLOBAL_INDEX = {
    "100.KS11": "韩国KOSPI",
    "100.NDX": "纳斯达克100",
    "100.DJIA": "道琼斯",
    "100.SPX": "标普500",
    "100.399001": "沪深300",  # 占位（东财A股用不同secid，忽略）
}

DEFAULT_INTERVAL = 3600  # 1 小时（2026-09-17 用户口径：交易时段间隔 1h 推送一次；
#                          非交易时段只采集存库去重，不推送。原 600s/10 分钟太频繁）


# ── 1. 采集 ─────────────────────────────────────────────────────────────
def _u(name, fallback, **fmt):
    """2026-09-19：URL 统一走 data/datasources.json（_sources）；缺失回退硬编码。"""
    try:
        from ingest import sources as _src 
        u = _src.url(name)
        return u.format(**fmt) if fmt else u
    except Exception:  # noqa: BLE001
        return fallback.format(**fmt) if fmt else fallback


def _hosts(name, fallback):
    """多主机列表（优先配置的 alt_hosts）。"""
    try:
        from ingest import sources as _src 
        hs = _src.alt_hosts(name)
        return hs or list(fallback)
    except Exception:  # noqa: BLE001
        return list(fallback)


def _tencent(codes):
    """腾讯批量实时行情，返回 {code: {name, price, pct, ts}}。"""
    try:
        r = requests.get(_u("tencent_qt", "https://qt.gtimg.cn/q={codes}", codes=codes),
                         timeout=10, headers=HEADERS, proxies=PROXIES)
        r.encoding = "gbk"
    except Exception as e:
        print("腾讯行情失败:", e)
        return {}
    out = {}
    for line in r.text.strip().split(";"):
        if "=" not in line:
            continue
        code = line.split("=")[0].replace("v_", "").strip()
        f = line.split('="', 1)[1].rstrip('"').split("~")
        if len(f) < 33:
            continue
        try:
            out[code] = {
                "name": f[1], "price": float(f[3]), "pct": float(f[32]),
                "ts": f[30],
            }
        except (ValueError, IndexError):
            continue
    return out


def collect_us():
    """美股 TOP10（权重池按涨幅排序）。"""
    d = _tencent(US_POOL)
    rows = sorted(d.values(), key=lambda x: x["pct"], reverse=True)[:US_TOP]
    return [{"name": r["name"], "pct": r["pct"], "price": r["price"]} for r in rows]


def collect_kr():
    """韩国 TOP3 + KOSPI 指数。"""
    d = _tencent(",".join(c[0] for c in KR_POOL))
    rows = []
    for code, cn in KR_POOL:
        it = d.get(code)
        if it:
            rows.append({"name": cn, "code": code, "pct": it["pct"],
                         "price": it["price"]})
    rows.sort(key=lambda x: x["pct"], reverse=True)
    top = rows[:KR_TOP]
    # KOSPI 指数（多 host 重试）
    kospi = None
    for host in _hosts("east_clist", ("https://push2.eastmoney.com",
                                      "https://90.push2.eastmoney.com",
                                      "https://92.push2.eastmoney.com")):
        try:
            r = requests.get(
                host + "/api/qt/stock/get",
                params={"secid": KR_INDEX, "fields": "f43,f58,f170"},
                timeout=8, headers=HEADERS, proxies=PROXIES)
            data = (r.json().get("data") or {})
            if data.get("f43") is not None:
                kospi = {"name": data.get("f58") or "韩国KOSPI",
                         "last": data["f43"] / 100.0, "pct": data.get("f170", 0) / 100.0}
                break
        except Exception as e:
            print("KOSPI %s 获取失败: %s" % (host, e))
    return {"stocks": top, "index": kospi}


def collect_rotation():
    """A股热门板块及切换情况（轮动引擎）+ 龙头。"""
    cache = rotation_load_cache()
    industry = build_industry()
    all_dates = sorted({d for e in cache.values()
                        for s in e.get("snaps", []) for d in [s["date"]]})
    if not all_dates:
        return []
    asof = all_dates[-1]
    rot = rotation_rotate(cache, asof, industry, top=10)
    out = []
    for r in rot[:8]:
        leaders = [{"name": l["name"], "secid": l["secid"]}
                   for l in (r.get("leaders") or [])[:3]]
        out.append({
            "industry": r["industry"], "sec_mom": r["sec_mom"],
            "catalyst": r.get("catalyst_reason", ""), "leaders": leaders,
            "asof": asof,
        })
    return out


def collect_reports(days=2, per_org=5, top_org=5):
    """东财研报中心：最近 N 天研报，按机构聚合 → TOP 机构各前 N 条。"""
    end = datetime.date.today()
    begin = end - datetime.timedelta(days=days)
    items = []
    for page in (1, 2):
        try:
            r = requests.get(
                _u("east_reportapi", "https://reportapi.eastmoney.com/report/list"),
                params={"industryCode": "*", "pageSize": 50, "pageNo": page,
                        "qType": 0, "code": "*",
                        "beginTime": begin.strftime("%Y-%m-%d"),
                        "endTime": end.strftime("%Y-%m-%d")},
                timeout=10, headers=HEADERS, proxies=PROXIES)
            lst = (r.json().get("data") or []) or []
            items.extend(lst)
            if len(lst) < 50:
                break
        except Exception as e:
            print("研报拉取失败:", e)
            break
    # 按机构聚合
    by_org = {}
    for it in items:
        org = it.get("orgSName") or it.get("orgName") or "未知机构"
        by_org.setdefault(org, []).append({
            "title": it.get("title", ""),
            "stock": it.get("stockName", ""),
            "date": it.get("publishDate", "")[:10] or it.get("infoPublishDate", "")[:10],
            "author": it.get("author", ""),
        })
    ranked = sorted(by_org.items(), key=lambda kv: len(kv[1]), reverse=True)[:top_org]
    out = []
    for org, lst in ranked:
        out.append({"org": org, "count": len(lst),
                    "items": sorted(lst, key=lambda x: x["date"], reverse=True)[:per_org]})
    return out


# A 股大盘指数（sina hq 一次性拉；含用户提到的上证/沪深300/科创50）
CN_INDEX_POOL = (
    ("sh000001", "上证指数"), ("sz399001", "深证成指"), ("sh000300", "沪深300"),
    ("sh000688", "科创50"), ("sz399006", "创业板指"), ("sh000852", "中证1000"),
    ("sh000905", "中证500"), ("sz399303", "国证2000"),
)
_INDEX_RE = re.compile(r'hq_str_(\w+)="([^"]+)"')


def collect_indices():
    """A 股大盘指数实时涨跌幅（sina hq，参照 _kline_store / usecase_pipeline 沪深300/sh000001 约定）。"""
    try:
        codes = ",".join(c for c, _ in CN_INDEX_POOL)
        r = requests.get(
            _u("sina_quote", "https://hq.sinajs.cn/list={codes}", codes=codes),
            timeout=10,
            headers={**HEADERS, "Referer": "https://finance.sina.com.cn"},
                         proxies=PROXIES)
        r.encoding = "gbk"
    except Exception as e:  # noqa: BLE001
        print("A股大盘拉取失败:", e)
        return []
    name_map = dict(CN_INDEX_POOL)
    out = []
    for line in (r.text or "").splitlines():
        m = _INDEX_RE.search(line)
        if not m or not m.group(2):
            continue
        f = m.group(2).split(",")
        if len(f) < 33:
            continue
        code = m.group(1)
        try:
            price = float(f[3])
            prev = float(f[2]) or float(f[30])
            pct = float(f[32]) if f[32] else ((price / prev - 1) * 100 if prev else 0.0)
        except (ValueError, IndexError):
            continue
        out.append({"code": code, "name": name_map.get(code, f[0] or code),
                    "price": price, "pct": pct})
    return out


def collect_news(top=10):
    """东财 7x24 财经快讯。"""
    try:
        r = requests.get(
            _u("east_fast_news",
               "https://np-listapi.eastmoney.com/comm/web/getFastNewsList"),
            params={"client": "web", "biz": "web_724", "fastColumn": "102",
                    "sortEnd": "", "pageSize": top, "req_trace": "1"},
            timeout=10, headers=HEADERS, proxies=PROXIES)
        d = r.json()
        lst = (d.get("data") or {}).get("fastNewsList") or []
    except Exception as e:
        print("快讯拉取失败:", e)
        return []
    out = []
    for it in lst[:top]:
        code = str(it.get("code") or "").strip()
        out.append({
            "title": it.get("title") or it.get("summary", "")[:60],
            "time": it.get("showTime") or it.get("digestTime") or "",
            # 原文网页 URL（2026-09-17 用户需求：参考过的消息保留网页方便整理）
            "url": it.get("uniqueUrl") or (
                "https://finance.eastmoney.com/a/%s.html" % code if code else ""),
        })
    return out


def collect_all():
    out = {
        "ts": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "us": collect_us(),
        "kr": collect_kr(),
        "rotation": collect_rotation(),
        "reports": collect_reports(),
        "news": collect_news(),
        "session": collect_session_factor(),
        # 2026-09-17：A 股大盘八指数实时（情报卡呈现；不进入 DAG 主线）
        "indices": collect_indices(),
    }
    # 每晚/每次采集顺带刷新外围历史缓存（纳指/韩股代理日K，供隔夜外围因子）
    try:
        from ingest import overseas_fetch as _overseas_fetch 
        _overseas_fetch.fetch_all()
    except Exception as e:
        print("外围缓存刷新失败: %s" % type(e).__name__)
    return out


def collect_session_factor():
    """大盘时段因子（早盘下杀企稳 / 尾盘勿追），用上证指数当日分时判定。"""
    try:
        from signals import session_factor as _session_factor 
        f = _session_factor.session_factor_for("sh000001")
        out = {
            "morning_verdict": f.morning_verdict,
            "reason": f.reason,
            "late_zone_active": f.late_zone_active,
        }
        return out
    except Exception as e:
        print("时段因子采集失败: %s" % type(e).__name__)
        return {}


# ── 2. 变动检测 ─────────────────────────────────────────────────────────
def fingerprint_news(items):
    return {it["title"] for it in items}


def diff_snap(prev, cur):
    """返回 [(标题, 内容行列表)]，无变动返回 []。"""
    changes = []
    # 美股 TOP10：新进前10 或 涨幅变化>1%
    prev_us = {r["name"]: r["pct"] for r in (prev or {}).get("us", [])}
    cur_us = {r["name"]: r["pct"] for r in cur["us"]}
    us_new = [n for n in cur_us if n not in prev_us]
    us_big = [n for n in cur_us if n in prev_us and abs(cur_us[n] - prev_us[n]) > 1.0]
    if us_new or us_big:
        lines = ["%s %+.2f%%" % (n, cur_us[n]) for n in (us_new + us_big)[:5]]
        changes.append(("🇺🇸 美股异动", lines))
    # 韩国：新进前3 或 KOSPI 波动>0.5%
    prev_kr = {(r["name"]): r["pct"] for r in (prev or {}).get("kr", {}).get("stocks", [])}
    cur_kr = {r["name"]: r["pct"] for r in cur["kr"]["stocks"]}
    kr_new = [n for n in cur_kr if n not in prev_kr]
    prev_kpi = (prev or {}).get("kr", {}).get("index") or {}
    cur_kpi = cur["kr"]["index"] or {}
    kpi_delta = abs(cur_kpi.get("pct", 0) - prev_kpi.get("pct", 0))
    if kr_new or kpi_delta > 0.5:
        lines = []
        if kr_new:
            lines += ["%s %+.2f%%" % (n, cur_kr[n]) for n in kr_new]
        if cur_kpi and kpi_delta > 0.5:
            lines.append("KOSPI %+.2f%%" % cur_kpi.get("pct", 0))
        changes.append(("🇰🇷 韩国异动", lines))
    # A股板块轮动：新进板块
    prev_rot = {r["industry"] for r in (prev or {}).get("rotation", [])}
    cur_rot = {r["industry"]: r for r in cur["rotation"]}
    rot_new = [n for n in cur_rot if n not in prev_rot]
    if rot_new:
        lines = []
        for n in rot_new[:5]:
            r = cur_rot[n]
            lead = " ".join(l["name"] for l in r["leaders"][:3])
            lines.append("%s %+.1f%% 龙头:%s" % (n, r["sec_mom"], lead))
        changes.append(("🎡 A股板块轮动切换", lines))
    # 研报：新研报标题
    prev_rep = set()
    for o in (prev or {}).get("reports", []):
        for it in o["items"]:
            prev_rep.add((o["org"], it["title"]))
    cur_rep = {}
    for o in cur["reports"]:
        for it in o["items"]:
            cur_rep[(o["org"], it["title"])] = (o["org"], it["stock"], it["date"])
    rep_new = [k for k in cur_rep if k not in prev_rep]
    if rep_new:
        lines = []
        for org, title in rep_new[:6]:
            stock, dt = cur_rep[(org, title)][1], cur_rep[(org, title)][2]
            lines.append("%s|%s %s" % (org, stock, title[:30]))
        changes.append(("📄 机构新研报", lines))
    # 财经快讯：新标题
    prev_n = fingerprint_news((prev or {}).get("news", []))
    cur_n = fingerprint_news(cur["news"])
    n_new = [t for t in cur_n if t not in prev_n]
    if n_new:
        lines = [t[:50] for t in n_new[:5]]
        changes.append(("📰 财经快讯", lines))
    # 外媒·宏观 / 名人·大行 / 券商宏观策略（_news_watch 附加组）
    pe, ce = (prev or {}).get("ext") or {}, cur.get("ext") or {}
    # 2026-09-09：气候/极端天气(厄尔尼诺/拉尼娜等)最优先推——大事件需第一时间主动看到
    for head, key in (("☀️ 气候·极端天气", "climate"), ("🌐 外媒·宏观", "world"),
                      ("🗣️ 名人·大行动态", "names"),
                      ("📑 券商宏观·策略", "macro_reports")):
        fresh = [t for t in ce.get(key, []) if t not in set(pe.get(key, []))]
        if fresh:
            changes.append((head, [t[:55] for t in fresh[:3]]))
    # 权威源六类（2026-09-17 用户口径：美/中各 1财经+1政治+1机构）
    # 条目为 {title,url,time,src}，比较/展示只取标题；原文 URL 已归档 records/_news_links.jsonl
    pa, ca = (prev or {}).get("auth") or {}, cur.get("auth") or {}
    for key in ("us_finance", "us_politics", "us_agency",
                "cn_finance", "cn_politics", "cn_agency"):
        pt = set(_news_watch._titles(pa.get(key) or []))
        fresh = [t for t in _news_watch._titles(ca.get(key) or []) if t and t not in pt]
        if fresh:
            changes.append((_news_watch.AUTH_LABEL.get(key, key), [t[:55] for t in fresh[:3]]))
    return _gate_changes(changes)


# ── 2026-09-19 用户需求③：消息类推送改「早盘集中」模式 ─────────────────────
#   盘中（09:30-15:00）消息类只**累积到当日缓存**，不逐轮刷屏（原来每 10 分钟一轮，
#   消息被切得零碎）；早盘(08:00/09:00)与收盘(15:10+)一次性展示全部。
#   重大类别（气候/外媒宏观/权威源政治金融）不受限——大事件仍需第一时间看到。
_QUIET_KEYS = ("📰 财经快讯", "📄 机构新研报", "🗣️ 名人·大行动态", "📑 券商宏观·策略")
# 2026-09-19 用户确认：「盘中仍保留重大资讯即时推」——普通快讯收进早盘，
# 命中下面关键词的**重大快讯**照常即时推（另起「🔥 重大快讯」段，避免混在累积里）。
_MAJOR_KW = ("降准", "降息", "加息", "央行", "美联储", "议息", "国务院", "证监会",
             "财政部", "发改委", "关税", "制裁", "战争", "冲突", "停火", "谈判",
             "重组", "并购", "要约", "退市", "立案", "处罚", "暂停交易", "熔断",
             "暴雷", "违约", "减持新规", "印花税", "扩大内需", "刺激", "紧急")


def _accum_path(day):
    return os.path.join(HERE, "records", "_news_accum_%s.jsonl" % day)


def accum_summary(day, max_lines=12, as_table=True):
    """读某日累积的盘中消息 → 推送内容。

    2026-09-19 用户需求：普通快讯累积到当日缓存（避免刷屏），早盘/收盘**整合成表格**
    推送（分类 × 条数 × 最新标题），供一眼扫完；重大/名人言论另设专题行。
    """
    p = _accum_path(day)
    if not os.path.exists(p):
        return []
    seen, items = set(), []
    try:
        for ln in open(p, encoding="utf-8"):
            try:
                x = (json.loads(ln) or {}).get("x") or ""
            except ValueError:
                continue
            head, _, txt = x.partition("|")
            if not txt or txt in seen:
                continue
            seen.add(txt)
            items.append((head, txt))
    except OSError:
        return []
    if not items:
        return []
    groups = {}
    for head, txt in items:
        groups.setdefault(head, []).append(txt)
    if not as_table:
        return ["共 %d 条（去重）" % len(items)] + \
               ["%s %s" % (h, t) for h, t in items[:max_lines]]
    # markdown 表格（企微机器人支持 markdown 渲染）
    out = ["📥 盘中消息累积（%s，去重后 %d 条）" % (day, len(items)),
           "| 类别 | 条数 | 最新标题 |", "| --- | --- | --- |"]
    for head, arr in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        out.append("| %s | %d | %s |" % (head, len(arr), arr[-1][:38]))
    # 重大/名人专题（用户 2026-09-19：可能影响走势的单独拎出来）
    pick = []
    for head, arr in groups.items():
        for t in arr:
            if any(k in t for k in _MAJOR_KW):
                pick.append("%s %s" % (head, t[:46]))
    if pick:
        out.append("")
        out.append("🔥 重大/名人（可能影响走势，共 %d 条）" % len(pick))
        out.extend("  · " + x for x in pick[:max_lines])
    return out


def _gate_changes(changes):
    """档位门控：盘中只累积消息类；早盘/收盘全推 + 带累积汇总。"""
    import datetime as _dt
    now = _dt.datetime.now()
    hm = now.hour * 60 + now.minute
    quiet = (9 * 60 + 30) <= hm < 15 * 60
    if quiet:
        keep, acc = [], []
        for head, lines in changes:
            if head not in _QUIET_KEYS:
                keep.append((head, lines))          # 重大类（气候/外媒/权威源）照常推
                continue
            if head == "📰 财经快讯":
                # 用户 2026-09-19 确认：**重大快讯即时推**，普通快讯收进早盘累积
                hot = [x for x in lines if any(k in x for k in _MAJOR_KW)]
                rest = [x for x in lines if x not in hot]
                if hot:
                    keep.append(("🔥 重大快讯(即时)", hot))
                if rest:
                    acc.extend("%s|%s" % (head, x) for x in rest)
            else:
                acc.extend("%s|%s" % (head, x) for x in lines)
        if acc:
            try:
                os.makedirs(os.path.dirname(_accum_path("x")), exist_ok=True)
                with open(_accum_path(now.strftime("%Y%m%d")), "a", encoding="utf-8") as f:
                    for x in acc:
                        f.write(json.dumps(
                            {"t": now.strftime("%Y-%m-%d %H:%M"), "x": x},
                            ensure_ascii=False) + "\n")
            except Exception:  # noqa: BLE001
                pass
        return keep
    # 早盘/收盘：把盘中累积一次性汇总带上（早盘看昨日、收盘看当日）
    day = (now.strftime("%Y%m%d") if hm >= 15 * 60
           else (now - _dt.timedelta(days=1)).strftime("%Y%m%d"))
    summ = accum_summary(day)
    if summ:
        changes = list(changes) + [("📥 盘中消息累积(早盘集中显示)", summ[1:])]
    return changes


# ── 3. 微信推送 ─────────────────────────────────────────────────────────
def load_notify_cfg():
    # 2026-09-14 密钥迁移：notify 段改存 AutoQuant/cloud_config.json（AES-GCM 加密入库），
    # 统一入口 = push_channel.load_notify_cfg()（支持从 .enc 内存解密）
    return push_channel.load_notify_cfg()


def _push_wechat(title, content, cfg):
    """推送微信。渠道顺序：企业微信机器人(wecom_key) > pushplus > serverchan。

    统一实现见 push_channel.py：企微机器人为本机 POST 直推（零审核，
    不依赖第三方公众号）；pushplus/serverchan 仅作未配 wecom 时的兜底。
    """
    return push_channel.push(title, content, cfg, kind="news")


def format_content(cur, changes):
    lines = []
    # 顶部先放大盘指数（用户需求：盘中能直接看到上证/沪深300/科创50 走势）
    idx = cur.get("indices") or []
    if idx:
        lines.append("🇨🇳 A 股大盘: " + " | ".join(
            "%s%+.2f%%" % (it["name"], it["pct"]) for it in idx))
    for head, rows in changes:
        lines.append(head)
        lines += ["  " + r for r in rows]
    # 附当前轮动板块（轻量）
    rot = cur.get("rotation") or []
    if rot:
        lines.append("🎡 当前轮动: " + ", ".join(
            "%s%+.1f%%" % (r["industry"], r["sec_mom"]) for r in rot[:5]))
    return "\n".join(lines)


# ── 4. 交易时段 ─────────────────────────────────────────────────────────
def _is_trading_day(d=None):
    """交易日判断（周末必非；节假日查 _trade_calendar；拿不到日历当交易日）。"""
    try:
        from trade import trade_calendar as _tcal 
        return _tcal.is_trading_day(d)
    except Exception:  # noqa: BLE001
        return (d or datetime.date.today()).weekday() < 5


def in_trading_time(now=None):
    now = now or datetime.datetime.now()
    if not _is_trading_day(now.date()):
        return False
    hm = now.hour * 60 + now.minute
    return (9 * 60 + 30) <= hm <= (11 * 60 + 30) or (13 * 60) <= hm <= (15 * 60)


def next_trading_start(now=None):
    """下一个交易时段开始时间：当天 09:30（开盘前）/ 13:00（午休）或次一交易日 9:30。"""
    now = now or datetime.datetime.now()
    if _is_trading_day(now.date()):
        hm = now.hour * 60 + now.minute
        if hm < 9 * 60 + 30:
            return now.replace(hour=9, minute=30, second=0, microsecond=0)
        if hm < 13 * 60:
            return now.replace(hour=13, minute=0, second=0, microsecond=0)
    d = now.date()
    for _ in range(30):
        d += datetime.timedelta(days=1)
        if _is_trading_day(d):
            return datetime.datetime.combine(d, datetime.time(9, 30))
    return datetime.datetime.combine(d, datetime.time(9, 30))


def run_once(force=False, dry=False, push=True):
    """采集 → 对比上次快照 → 有变动才推送。

    push=False（2026-09-17 用户口径）：非交易时段只采集 + 写快照做去重基线，**不推送**。
    dry=True 同理不推送（但采集与快照仍执行，保证下一轮 diff 基线正确）。
    """
    t0 = time.time()
    cur = collect_all()
    cur["ext"] = _news_watch.collect_ext()  # 外媒/宏观/名人/券商宏观策略
    # 2026-09-17 用户口径：权威源收敛为「美/中各 1财经+1政治+1机构」（≤18 条，5 分钟复用缓存）
    cur["auth"] = _news_watch.collect_authoritative()
    # 东财 7x24 快讯同样保留原文网页 URL（归档 → records/_news_links.jsonl）
    try:
        _news_watch.archive_links({"east_724": cur.get("news") or []})
    except Exception:  # noqa: BLE001
        pass
    # 东财 102 快讯补充快速事件筛查；账本去重，不影响现有推送节奏。
    try:
        import _event_impact
        cur["event_impacts"] = _event_impact.process_items(cur.get("news") or [])
    except Exception as e:  # noqa: BLE001
        print("事件冲击评分失败:", type(e).__name__, e)
        cur["event_impacts"] = []
    # 四根宏观哨兵（美债/日元/油价/费半）：随每次扫描刷新，新越阈时随情报推送提醒
    try:
        import news.macro_sentinel as msent
        cur["sentinel"] = msent.refresh()
    except Exception as e:  # noqa: BLE001
        print("宏观哨兵采集失败:", type(e).__name__, e)
        cur["sentinel"] = {}
    # 2026-12-04：期货只读监控（股指基差 + 美股期货 + 商品主连），盘中每次扫描刷新
    try:
        from futures import futures_monitor as fmon
        _f = fmon.collect()
        cur["futures"] = _f
        print("  " + " | ".join(fmon.render(_f)[1:]))
    except Exception as e:  # noqa: BLE001
        print("期货监控采集失败:", type(e).__name__, e)
        cur["futures"] = {}
    print("[%s] 采集完成 %.1fs" % (cur["ts"], time.time() - t0))
    print("  🇺🇸 美股TOP: %s" % ", ".join(
        "%s%+.1f%%" % (r["name"], r["pct"]) for r in cur["us"][:5]))
    print("  🇰🇷 韩股TOP: %s | KOSPI %s" % (
        ", ".join("%s%+.1f%%" % (r["name"], r["pct"]) for r in cur["kr"]["stocks"]),
        cur["kr"]["index"] and "%.1f%%" % cur["kr"]["index"]["pct"] or "-"))
    print("  🎡 轮动: %s" % ", ".join(
        "%s%+.1f%%" % (r["industry"], r["sec_mom"]) for r in cur["rotation"][:5]))
    print("  📄 研报机构: %s" % ", ".join(
        "%s(%d)" % (o["org"], o["count"]) for o in cur["reports"]))
    print("  📰 快讯: %s" % " | ".join(
        n["title"][:24] for n in cur["news"][:3]))
    # 2026-09-17：A 股八指数实时涨跌
    idx = cur.get("indices") or []
    print("  🇨🇳 大盘: %s" % " | ".join(
        "%s%+.2f%%" % (it["name"], it["pct"]) for it in idx))

    prev = {}
    if os.path.exists(LAST_SNAP):
        try:
            with open(LAST_SNAP, encoding="utf-8") as f:
                prev = json.load(f)
        except (OSError, ValueError):
            prev = {}
    changes = diff_snap(prev, cur) if prev else []
    # 宏观哨兵：仅「新越阈」提醒（相对上次扫描；持续越阈/回落再触发不重复刷屏）
    _prev_ids = {x.get("id") for x in ((prev or {}).get("sentinel") or {}).get("alerts") or []}
    _new_alerts = [x.get("text") for x in ((cur.get("sentinel") or {}).get("alerts") or [])
                   if x.get("id") not in _prev_ids]
    if _new_alerts:
        changes.append(("🛰 宏观哨兵", _new_alerts))
    # 首轮或强制：推送完整概览
    if force or not prev:
        changes = [("📡 首次采集", [])] + changes if changes else [("📡 首次采集", [])]

    # 写快照
    with open(LAST_SNAP, "w", encoding="utf-8") as f:
        json.dump(cur, f, ensure_ascii=False, indent=1)

    if dry or not push:
        print("[skip] 不推送（dry=%s push=%s），已采集+写快照去重" % (dry, push))
        return 0
    if not changes:
        print("✅ 无变动，不推送")
        return 0
    title = "📡 盘中情报 %s" % datetime.datetime.now().strftime("%m-%d %H:%M")
    content = format_content(cur, changes)
    # 追加大盘时段因子提示（早盘下杀企稳 / 尾盘勿追）
    sess = cur.get("session") or {}
    if sess.get("reason"):
        tag = "🕐 时段因子"
        if sess.get("late_zone_active"):
            tag = "⚠️ 尾盘警示"
        content = f"{tag} 上证指数: {sess['reason']}\n" + content
    _push_wechat(title, content, load_notify_cfg())
    return 0


def main():
    ap = argparse.ArgumentParser(description="盘中情报扫描器（10分钟收集+变动通知）")
    ap.add_argument("--once", action="store_true", help="执行一次")
    ap.add_argument("--daemon", action="store_true", help="守护轮询（交易时段每 600 秒）")
    ap.add_argument("--interval", type=int, default=DEFAULT_INTERVAL)
    ap.add_argument("--force", action="store_true", help="强制推送")
    ap.add_argument("--dry", action="store_true", help="采集但不推送")
    args = ap.parse_args()
    if args.daemon:
        print("情报守护启动：交易时段每 %d 分钟采集+推送；非交易时段仅采集去重（不推送）"
              % max(args.interval // 60, 1))
        while True:
            # 2026-12-16：独立心跳文件（不依赖日志 mtime；scan 每小时才写一次日志，
            # 日志心跳必然陈旧 → 独立心跳才是可靠判据）。
            try:
                from daemon import daemon_health as _DH
                _DH.write_heartbeat("scan", interval=args.interval)
            except Exception:  # noqa: BLE001
                pass
            # 2026-12-06 用户口径：非交易日不必运行 → 休市日直接退出守护，
            # 不再每 30 分钟「仅采集去重」。开关/日历单一事实源 trade_calendar。
            try:
                from trade import trade_calendar as _tcal_rest
                if _tcal_rest.daemon_rest_skip():
                    # 2026-12-14 根治：以前 break 退出进程 → 周一 08:00 无人拉起。
                    # 改为原地睡到下一交易日 08:00 再继续（进程常驻不干活）。
                    try:
                        from daemon.rest_sleep import sleep_to_next_open
                        sleep_to_next_open(print)
                    except Exception as _e:  # noqa: BLE001
                        print("[%s] 休市休眠失败(%s) → 回落旧行为：退出"
                              % (datetime.datetime.now().strftime("%m-%d %H:%M"), _e))
                        break
                    continue
            except Exception:  # noqa: BLE001
                pass
            if in_trading_time():
                try:
                    run_once(force=False, dry=args.dry, push=True)
                except KeyboardInterrupt:
                    break
                except Exception as e:
                    print("轮询异常:", type(e).__name__, e)
                time.sleep(args.interval)
            else:
                # 非交易时段：只采集 + 写快照做去重基线（不推送），30 分钟一次
                try:
                    run_once(force=False, dry=True, push=False)
                except KeyboardInterrupt:
                    break
                except Exception as e:
                    print("非交易采集异常:", type(e).__name__, e)
                nxt = next_trading_start()
                wait = max((nxt - datetime.datetime.now()).total_seconds(), 1)
                print("[%s] 非交易时段（仅采集去重，不推送），等待 %.1f 分钟 → %s" % (
                    datetime.datetime.now().strftime("%H:%M"), wait / 60,
                    nxt.strftime("%m-%d %H:%M")))
                time.sleep(min(wait, 1800))
        return 0
    return run_once(force=args.force, dry=args.dry)


if __name__ == "__main__":
    # ★ 2026-09-23：接入代码守卫（见 _msg_responder 注释）。
    try:
        from util import codeguard as _codeguard 
        _codeguard.snapshot("market_scan")
    except Exception:  # noqa: BLE001
        pass
    main()
