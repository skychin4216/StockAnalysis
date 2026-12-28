# -*- coding: utf-8 -*-
"""核心指数 ETF 重仓股跟踪 → 「低位埋伏」候选池（原型）。

背景（2026-09-06 决策）：
  - 行业 ETF 前十大重仓 ≈ 板块权重锚/机构共识核心，与「行业→龙头图谱」交叉验证
  - 数据源：东财基金移动端 F10（FundMNInverstPosition）实测可用（fundf10 HTML 版 404）
  - 行情源：腾讯 qt.gtimg 批量行情（东财 push2 直连被断）+ _overseas_fetch.fetch_kline 日K
  - 披露口径：ETF 前十大重仓为「最新披露(季报级)」，低频更新；盘中行情/位置实时算

产出：data/etf_holdings.json
  {
    "updated": "2026-09-06 15:20",
    "report_note": "前十大重仓为最新定期披露(季报级)口径",
    "funds": [{"code": "512480", "name": "半导体ETF", "theme": "半导体",
               "top": [{"code":"603986","name":"兆易创新","ratio":7.82,
                        "chg_type":"增持","chg_pct":2.74}]}],
    "stocks": { "603986": {"name":"兆易创新", "n":2, "funds":["512480","159995"],
                            "sum_ratio": 12.3, "pos60": -14.2, "last_close": 123.4}}
  }

用法：
  python etf_holdings.py                  # 全量更新（拉重仓 + 逐股算60日位置，约1分钟）
  python etf_holdings.py --no-kline       # 仅刷新重仓（快速）
  python etf_holdings.py --low-buy 半导体,券商   # 读缓存 + 实时行情 → 低吸观察清单

模块内调用（供 _publish_candidates 每轮推送使用）：
  low_buy_lines(hot_themes, etf_flow=None, dag_codes=None, max_rows=5) -> [str]
    # 低吸精选：热门+重点关注板块 ETF 前五 → SAR红(绿排除/绿转红✓) →
    #           企稳/量能/MACD/OBV共振打分 → 分组渲染 ≤max_rows 只
  low_buy_lines_offline(asof, hist=None, dag_codes=None, max_rows=5) -> [str]
    # 离线(收盘K线/回放)全行业同口径
  screen_picks_asof(asof, hist=None, industry_only=True, dag_codes=None)
    # 低吸候选明细(含 _screen_meta 的 SAR/企稳/MACD/OBV/均线字段)，供回溯拟合复用
"""
import argparse
import datetime as _dt
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import time

import requests

DATA_DIR = os.path.join(os.path.dirname(HERE), "data")
OUT_FILE = os.path.join(DATA_DIR, "etf_holdings.json")
MARKET_DB_PATH = os.path.join(DATA_DIR, "market_data.db")
# 行业ETF前五重仓的全史日K（供逐日回放/回溯拟合离线评估；db 优先、腾讯补缺）
TOP5_HIST_FILE = os.path.join(DATA_DIR, "etf_top5_hist.json")

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
MOBILE_UA = {"User-Agent": "Mozilla/5.0 (Linux; Android 12; Pixel) AppleWebKit/537.36"}
PROXIES = {"http": None, "https": None}

# 2026-09-19：URL 统一走 data/datasources.json（_sources），缺失回退硬编码
try:
    from ingest import sources as _SRC 
    FUNDMOB_API = (_SRC.host("east_fundmob")
                   + "/FundMNewApi/FundMNInverstPosition")
    QUOTE_API = _SRC.host("tencent_qt") + "/q="
except Exception:  # noqa: BLE001
    FUNDMOB_API = "https://fundmobapi.eastmoney.com/FundMNewApi/FundMNInverstPosition"
    QUOTE_API = "https://qt.gtimg.cn/q="

# ── 宽基（进覆盖矩阵，但行业低吸推送不参与）──
BASE_FUNDS = [
    ("510050", "上证50ETF"), ("510300", "沪深300ETF"),
    ("510500", "中证500ETF"), ("512100", "中证1000ETF"),
    ("159915", "创业板ETF"), ("588000", "科创50ETF"),
]

# ── 行业主题规则：(关键词元组) -> [(基金代码, 简称), ...] ──
# 关键词对齐东财行业板块榜名（fetch_board_flow 的 key），板块名包含任一关键词即命中
THEME_RULES = [
    (("半导体", "芯片", "集成电路"), [("512480", "半导体ETF"), ("159995", "芯片ETF"),
                                      ("588170", "科创半导体ETF华夏")]),
    (("证券", "券商"), [("512880", "证券ETF")]),
    (("银行",), [("512800", "银行ETF")]),
    (("白酒", "饮料乳品", "食品饮料"), [("512690", "酒ETF")]),
    (("化学制药", "生物制品"), [("159992", "创新药ETF")]),
    (("医疗服务", "医疗器械", "中药", "医药商业", "化学制药", "生物制品"), [("512170", "医疗ETF"), ("512010", "医药ETF")]),
    (("光伏设备", "光伏"), [("515790", "光伏ETF")]),
    (("电池", "能源金属"), [("159755", "电池ETF")]),
    (("航天航空", "船舶制造", "地面兵装", "航空装备"), [("512660", "军工ETF")]),
    (("工业金属", "小金属", "能源金属", "有色金属", "贵金属"), [("512400", "有色金属ETF")]),
    (("煤炭行业", "煤炭"), [("515220", "煤炭ETF")]),
    (("房地产开发", "房地产服务", "房地产"), [("512200", "房地产ETF")]),
    (("通信设备", "通信服务"), [("515880", "通信ETF")]),
    (("软件开发", "计算机设备", "IT服务", "计算机"), [("512720", "计算机ETF")]),
    (("游戏",), [("516010", "游戏ETF")]),
    (("文化传媒", "广告营销", "传媒"), [("512980", "传媒ETF")]),
    (("白色家电", "家用电器"), [("159996", "家电ETF")]),
    (("汽车整车", "汽车零部件", "汽车服务"), [("516110", "汽车ETF")]),
    (("人工智能", "AI", "机器人"), [("515070", "人工智能ETF"), ("562500", "机器人ETF")]),
    (("互联网服务", "软件开发", "人工智能"), [("513050", "中概互联网ETF")]),
    (("化学制品", "化学原料"), [("159870", "化工ETF")]),
    (("钢铁",), [("515210", "钢铁ETF")]),
    (("水泥建材", "玻璃玻纤", "玻璃纤维", "装修建材", "非金属材料"), [("159745", "建材ETF")]),
    (("专用设备", "通用设备", "工程机械"), [("159886", "机械ETF")]),
    (("风电设备", "电源设备"), [("516180", "风电ETF")]),
    (("电力", "公用事业"), [("561560", "电力ETF")]),
    (("石油石化", "石油", "油服工程"), [("561360", "石油ETF")]),
    (("环保",), [("512580", "环保ETF")]),
    (("农牧饲渔", "农业", "种植业", "养殖业"), [("159825", "农业ETF")]),
    (("物流", "交通运输"), [("516910", "物流ETF")]),
    (("光学光电子", "电子化学品", "元件"), [("515260", "电子ETF")]),
    (("旅游酒店", "旅游景区", "酒店餐饮"), [("159766", "旅游ETF")]),
    (("消费电子", "消费"), [("159928", "消费ETF")]),
]

ALL_FUNDS = [(c, n) for _, lst in THEME_RULES for (c, n) in lst] + BASE_FUNDS


def industry_to_etf(industry):
    """东财行业名 → '编码+简称'（如 '516180风电'；未命中 ""）。

    2026-09-16 用户需求：「所属ETF」列不要只写板块名（金风科技→风电、
    中国巨石→建材），要写具体 ETF 编码，能看出是被哪只 ETF 选中的。
    """
    ind = str(industry or "")
    for kws, lst in THEME_RULES:
        if any(k and k in ind for k in kws):
            fc, fn = lst[0]
            return "%s%s" % (fc, fn.replace("ETF", ""))
    return ""



# ══════════════════════════════════════════
# 数据抓取
# ══════════════════════════════════════════

def _norm6(code):
    code = str(code).strip()
    if code[:2].lower() in ("sh", "sz", "bj"):
        return code[2:]
    return code


def _prefixed(code):
    code = _norm6(code)
    if code.startswith(("6", "9")):
        return "sh" + code
    if code.startswith(("0", "2", "3")):
        return "sz" + code
    return "bj" + code


def fetch_holdings(fcode, retries=3):
    """东财基金移动端 F10：前十大重仓。返回 [{code,name,ratio,chg_type,chg_pct}]"""
    params = {"FCODE": fcode, "deviceid": "Wap", "plat": "Wap",
              "product": "EFund", "version": "6.2.8",
              "pageIndex": "1", "pageSize": "15"}
    d = None
    for attempt in range(retries):
        try:
            r = requests.get(FUNDMOB_API, params=params, timeout=20,
                             headers=MOBILE_UA, proxies=PROXIES)
            d = r.json()
            break
        except Exception as e:
            if attempt == retries - 1:
                raise
            time.sleep(1.0 + attempt)
    data = (d or {}).get("Datas") or {}
    fs = data.get("fundStocks") or []
    out = []
    for s in fs:
        code = _norm6(s.get("GPDM") or "")
        name = s.get("GPJC") or ""
        if not code or not name:
            continue
        def _f(v):
            try:
                return float(v)
            except (TypeError, ValueError):
                return 0.0   # 新基金季度变动字段为 '--'
        out.append({
            "code": code,
            "name": name,
            "ratio": _f(s.get("JZBL")),                    # 占净值比%
            "chg_type": s.get("PCTNVCHGTYPE") or "",       # 增减持
            "chg_pct": _f(s.get("PCTNVCHG")),              # 季度变动pp
            "chg_date": s.get("PCTNVCHGDATE") or "",       # 变动日期
        })
    return out


def fetch_kline_pos(code, count=65):
    """腾讯日K → 距60日高点回撤%(负值=低于高点)。复用 _overseas_fetch.fetch_kline"""
    try:
        from ingest import overseas_fetch as _overseas_fetch 
        rows = _overseas_fetch.fetch_kline(_prefixed(code), count=count)
        if len(rows) < 5:
            return None
        closes = [x["close"] for x in rows]
        high = max(closes)
        last = closes[-1]
        if high <= 0:
            return None
        return round((last / high - 1) * 100, 1)
    except Exception:
        return None


def tencent_quotes(codes):
    """腾讯批量行情 → {code: {price,pct,high52,low52,name}}（code 为6位数字）。

    2026-09-16 用户需求（当日 15:12 拉取失败）：加新浪 hq.sinajs.cn 备选源 ——
    腾讯失败/返回空时自动回落。新浪需 Referer 头（2023 起强制），字段比腾讯少
    （无 52 周高低），high52/low52 缺省 None，消费方只用 price/pct/name 不受影响。
    """
    items = [(c, _prefixed(c)) for c in dict.fromkeys(_norm6(x) for x in codes)]
    if not items:
        return {}
    url = QUOTE_API + ",".join(p for _, p in items)
    try:
        r = requests.get(url, timeout=8, headers=HEADERS, proxies=PROXIES)
        r.encoding = "gbk"
    except Exception:
        r = None
    out = _parse_tencent(r.text if r is not None else "")
    if out:
        return out
    # ── 备选：新浪（腾讯超时/被限/返回空时）──
    try:
        sina_headers = dict(HEADERS)
        sina_headers["Referer"] = "https://finance.sina.com.cn"
        try:      # 2026-09-19：URL 统一走 data/datasources.json（_sources）
            from ingest import sources as _SRC2 
            surl = _SRC2.url("sina_quote", codes=",".join(p for _, p in items))
        except Exception:  # noqa: BLE001
            surl = "https://hq.sinajs.cn/list=" + ",".join(p for _, p in items)
        sr = requests.get(surl, timeout=8, headers=sina_headers, proxies=PROXIES)
        sr.encoding = "gbk"
        return _parse_sina(sr.text)
    except Exception:
        return {}


def _parse_tencent(text):
    out = {}
    for seg in (text or "").split(";"):
        seg = seg.strip()
        if not seg or "=" not in seg:
            continue
        pref, _, body = seg.partition("=")
        body = body.strip().strip('"')
        f = body.split("~")
        if len(f) < 49 or not body:
            continue
        try:
            # 腾讯行形如 v_sh600519="..." → 去掉 v_ 前缀取市场+代码
            key = pref[2:] if pref.startswith("v_") else pref
            code6 = key[2:] if key[:2] in ("sh", "sz", "bj") else _norm6(key)
        except Exception:
            continue
        try:
            out[code6] = {
                "name": f[1],
                "price": float(f[3]),
                "pct": float(f[32]),
                "high52": float(f[47]),
                "low52": float(f[48]),
            }
        except (ValueError, IndexError):
            continue
    return out


def _parse_sina(text):
    """新浪行情 → 同结构 dict。字段：0名称 1今开 2昨收 3现价 4最高 5最低...；pct 自算。"""
    out = {}
    for seg in (text or "").split(";"):
        seg = seg.strip()
        if not seg or "=" not in seg:
            continue
        pref, _, body = seg.partition("=")
        body = body.strip().strip('"')
        f = body.split(",")
        if len(f) < 4 or not body:
            continue
        key = pref.replace("var hq_str_", "")
        code6 = key[2:] if key[:2] in ("sh", "sz", "bj") else _norm6(key)
        try:
            price = float(f[3])
            prev = float(f[2])
            pct = round((price / prev - 1) * 100, 2) if prev > 0 else 0.0
            out[code6] = {"name": f[0], "price": price, "pct": pct,
                          "high52": None, "low52": None}
        except (ValueError, IndexError):
            continue
    return out


# ══════════════════════════════════════════
# 更新落盘
# ══════════════════════════════════════════

def _fq(v):
    try:
        f = float(v)
        return f if f == f else None
    except (TypeError, ValueError):
        return None

def _bare2full(c):
    if c.startswith(("6", "9")): return "sh" + c
    if c.startswith(("0", "3")): return "sz" + c
    if c.startswith(("8", "4")): return "bj" + c
    return c

def _em_quality(codes):
    """资金面健康 + 应收账款不恶化 质量闸门（东财 RPT_F10_FINANCE_MAINFINADATA）。"""
    import requests
    out = {}
    cols = "REPORT_DATE,REPORT_TYPE,JYXJLYYSR,XSJXLYYSR,YSZKYYSR,YYZSRGDHBZC,NETPROFITRPHBZC,ZCFZL"
    base = "https://datacenter.eastmoney.com/securities/api/data/v1/get"
    hd = {"User-Agent": "Mozilla/5.0", "Referer": "https://data.eastmoney.com/"}
    for c in codes:
        try:
            full = _bare2full(c)
            u = base + "?reportName=RPT_F10_FINANCE_MAINFINADATA&columns=" + cols + "&filter=(SECURITY_CODE=%22" + full + "%22)&pageSize=6&pageNumber=1&sortColumns=REPORT_DATE&sortTypes=-1"
            j = requests.get(u, headers=hd, timeout=15).json()
            d = (j.get("result") or {}).get("data") or []
            if not d:
                continue
            latest = d[0]
            ocf = _fq(latest.get("JYXJLYYSR"))
            cash = _fq(latest.get("XSJXLYYSR"))
            ar = _fq(latest.get("YSZKYYSR"))
            zcfz = _fq(latest.get("ZCFZL"))
            ar_yoy = None
            if ar is not None and len(d) >= 5:
                ya = d[min(4, len(d) - 1)]
                ar_ya = _fq(ya.get("YSZKYYSR"))
                if ar_ya and ar_ya != 0:
                    ar_yoy = ar / ar_ya - 1
            cash_healthy = (cash is not None and cash >= 0.9) and (ocf is not None and ocf >= 0.5) and (zcfz is None or zcfz < 65)
            ar_bad = (ar_yoy is not None and ar_yoy > 0.15) or (cash is not None and cash < 0.8)
            if cash_healthy and not ar_bad:
                q = "健康"
            elif ar_bad or (not cash_healthy and (cash is not None or ocf is not None)):
                q = "预警"
            else:
                q = "关注"
            out[c] = {"ocf": ocf, "cash_sales": cash, "ar_yoy": ar_yoy, "zcfz": zcfz, "quality": q}
        except Exception:
            continue
    return out

def _qrank(x):
    return {"健康": 0, "关注": 1, "预警": 2}.get(x.get("quality"), 1)

def update(with_kline=True):
    import datetime
    os.makedirs(DATA_DIR, exist_ok=True)
    funds = []
    stock_map = {}
    for fcode, fname in ALL_FUNDS:
        try:
            top = fetch_holdings(fcode)
        except Exception as e:
            print("  [warn] %s %s 拉取失败: %s" % (fcode, fname, e))
            continue
        if not top:
            print("  [warn] %s %s 无重仓数据" % (fcode, fname))
            continue
        # 主题名（首条命中规则）
        theme = ""
        for kws, lst in THEME_RULES:
            if any(fcode == c for c, _ in lst):
                theme = kws[0]
                break
        if not theme and any(fcode == c for c, _ in BASE_FUNDS):
            theme = "宽基"
        funds.append({"code": fcode, "name": fname, "theme": theme, "top": top})
        for s in top:
            sc = s["code"]
            ent = stock_map.setdefault(sc, {"name": s["name"], "funds": [], "sum_ratio": 0.0})
            if fcode not in ent["funds"]:
                ent["funds"].append(fcode)
                ent["sum_ratio"] = round(ent["sum_ratio"] + s["ratio"], 1)
        print("  %s %s 重仓 %d 只 (累计 %d 只股票)" % (fcode, fname, len(top), len(stock_map)))
        time.sleep(0.15)

    # 60日位置（低频，可跳过）
    if with_kline:
        codes = list(stock_map.keys())
        for i, sc in enumerate(codes):
            pos = fetch_kline_pos(sc)
            if pos is not None:
                stock_map[sc]["pos60"] = pos
            if i % 20 == 19:
                print("  位置进度 %d/%d" % (i + 1, len(codes)))
    for ent in stock_map.values():
        ent["n"] = len(ent["funds"])
    # 2026-10-12: low-PEG / high-growth monitor (reuse project fundamentals; silent on failure)
    try:
        from sector.sector_quote import quotes as _sq
        _q = _sq([(c, "", "") for c in stock_map.keys()])
    except Exception:
        _q = {}
    try:
        from market.board_peg_report import em_perf_map as _epm
        _perf = _epm(list(stock_map.keys()))
    except Exception:
        _perf = {}
    _qmap = {}
    for _k, _v in (_q or {}).items():
        _qmap[_norm6(_k)] = _v
    for _code, _ent in stock_map.items():
        _qe = _qmap.get(_code) or {}
        _pe = _qe.get("pe_ttm") or _qe.get("pe_static")
        if isinstance(_pe, (int, float)):
            _ent["pe"] = round(float(_pe), 1)
        _pe2 = _ent.get("pe")
        _pv = (_perf.get(_code) or {})
        _rev = _pv.get("revenue_yoy") or _pv.get("revenue_growth")
        _net = _pv.get("netprofit_yoy") or _pv.get("netprofit_growth")
        try:
            _rev = float(_rev); _net = float(_net)
            _ent["growth"] = round(_net, 1)
        except (TypeError, ValueError):
            _rev = _net = None
        if _pe2 and _rev and _rev > 0:
            _ent["peg"] = round(_pe2 / _rev, 2)
    # 质量闸门：资金面健康 + 应收账款不恶化（2026-10-12）
    try:
        _qm = _em_quality(list(stock_map.keys()))
    except Exception:
        _qm = {}
    for _code, _ent in stock_map.items():
        _qd = (_qm.get(_code) or {})
        _ent["ocf"] = _qd.get("ocf")
        _ent["cash_sales"] = _qd.get("cash_sales")
        _ent["ar_yoy"] = _qd.get("ar_yoy")
        _ent["quality"] = _qd.get("quality", "—")

    out = {
        "updated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "report_note": "前十大重仓为最新定期披露(季报级)口径，fundmob F10",
        "funds": funds,
        "stocks": stock_map,
    }
    with open(OUT_FILE, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("✓ 已落盘 %s (基金%d只 股票%d只)" % (OUT_FILE, len(funds), len(stock_map)))
    return out


# ══════════════════════════════════════════
# 低吸观察（供推送 / --low-buy 使用）
# ══════════════════════════════════════════

def load_holdings():
    if not os.path.exists(OUT_FILE):
        return None
    try:
        with open(OUT_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


# ── 用户重点关注板块（来自 APK「量化选股 → AI 分析」输入，经云同步落地）──
FOCUS_FILE = os.path.join(DATA_DIR, "user_focus_sectors.json")


def load_focus_sectors(path=None):
    """读取用户重点关注板块名列表（板块已归一化，可与 THEME_RULES/热门板块关键词匹配）。

    文件 schema（APK 端 CloudSync 上传）：{"asof": "...", "sectors": ["半导体", ...],
    "stocks": [{"code","name","sector"}, ...]}。个股未落到板块名时按 sector 去重兜底。
    文件缺失/为空 → []。
    """
    p = path or FOCUS_FILE
    if not os.path.exists(p):
        return []
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return []
    names = [str(x).strip() for x in (d.get("sectors") or []) if str(x).strip()]
    # 兜底：只有个股时按其所属板块名聚合（名称去重、保序）
    if not names:
        for s in d.get("stocks") or []:
            sec = str(s.get("sector") or "").strip()
            if sec and sec not in names:
                names.append(sec)
    return names


def match_funds_by_theme(hot_themes):
    """热门板块名(东财行业名) → [(fcode,fname,theme)]（主题关键词命中）"""
    hit = []
    for theme_name in hot_themes or []:
        theme_name = str(theme_name or "").strip()
        if not theme_name:
            continue
        for kws, lst in THEME_RULES:
            if any(kw in theme_name for kw in kws):
                for item in lst:
                    hit.append((item[0], item[1], kws[0]))
    # 去重保序
    seen, out = set(), []
    for item in hit:
        if item[0] not in seen:
            seen.add(item[0])
            out.append(item)
    return out


# ══════════════════════════════════════════
# 离线评估基元（回放 / 回溯拟合共用；口径与 data/kline_store.json 一致）
# ══════════════════════════════════════════

def _slice_by_date(snaps, asof):
    return [s for s in snaps if s["date"] <= asof]


def _last_date(snaps):
    """日K序列末日（无数据返回 ''）。"""
    return str((snaps[-1] or {}).get("date") or "") if snaps else ""


def _expected_last_date(now=None):
    """『最近一个应有收盘K线』的日期（仅按周末回退，不处理节假日）。

    15:00 前视为当日未定格 → 取上一工作日；周六/周日继续回退。
    节假日时该值会偏新，最坏后果是多重拉一次行情 —— 方向安全（宁可多拉，
    绝不允许把陈旧数据当成当日口径，正是 2026-09-13 事故要防的事）。
    """
    t = now or _dt.datetime.now()
    d = t.date()
    if t.hour < 15:
        d -= _dt.timedelta(days=1)
    while d.weekday() >= 5:
        d -= _dt.timedelta(days=1)
    return d.isoformat()


def _slice_fresh(snaps, asof):
    """按 asof 截断 → (sliced, last_date, fresh)。

    ★ 2026-09-13 严重事故修复：
    旧口径只做 `date <= asof` 截断、**从不校验末日**。`data/etf_top5_hist.json`
    冻结在 2026-09-04（`build_top5_hist` 只补「缺失 code」，从不刷新「已存在但
    陈旧」的 code），而回放/复盘把 09-04 的切片当成「2026-09-11 收盘K线口径」
    推送 —— 09-04 是普涨日，于是茅台(600519)/五粮液(000858)/洋河(002304)/
    赛力斯(601127)/爱尔眼科(300015)/联影医疗(688271) 等被标成
    「SAR红↑1 · 绿转红✓」，而它们到 09-11 真实 SAR 早已翻绿（下跌趋势）。

    现在统一用本函数：末日 != asof 即 `fresh=False`，调用方**必须**降级标注，
    禁止再输出「当日/绿转红/刚刚翻红」这类当日断言。
    """
    sl = [s for s in snaps if s.get("date") and s["date"] <= asof]
    last = _last_date(sl)
    return sl, last, bool(last and last == asof)


def _pos60(snaps):
    """距60日收盘高点的回撤%（负=低于高点）；样本不足返回 None。与线上 pos60 同口径。"""
    if len(snaps) < 21:
        return None
    closes = [float(s.get("close") or 0) for s in snaps[-60:]]
    hi = max(closes)
    if hi <= 0:
        return None
    return round((closes[-1] / hi - 1) * 100, 1)


def _day_pct(snaps):
    """末根 vs 前一根 的涨跌幅%（收盘口径）。"""
    if len(snaps) < 2:
        return None
    c0 = float(snaps[-2].get("close") or 0)
    c1 = float(snaps[-1].get("close") or 0)
    if c0 <= 0:
        return None
    return round((c1 / c0 - 1) * 100, 1)


def _ema(vals, n):
    """EMA(n) 序列（首值=首个样本，与行情软件近似口径）。"""
    k = 2.0 / (n + 1)
    out, e = [], None
    for v in vals:
        e = v if e is None else v * k + e * (1 - k)
        out.append(e)
    return out


def _ind_tag(snaps):
    """snaps → 紧凑指标串（RSI / SAR / MACD柱趋势 / OBV），样本不足返回 ''。
    与 _technicals 同源；MACD 用连续两日柱体刻画『收窄/扩大』。"""
    try:
        from signals import technicals as T 
        s = T.analyze(snaps)
        if not s:
            return ""
        p = []
        rsi = s.get("rsi")
        if rsi is not None:
            p.append("RSI%d" % int(rsi))
        sar = s.get("sar") or {}
        d, bars = sar.get("dir"), sar.get("bars") or 0
        fa = sar.get("flip_ago")
        if d == "UP":
            p.append("SAR刚翻红" if T.is_sar_flip(sar, "UP") else "SAR红↑%d" % bars)
        elif d == "DOWN":
            p.append("SAR刚翻绿%d天" % (fa or 0)
                     if T.is_sar_flip(sar, "DOWN") else "SAR绿↓%d" % bars)
        mc = s.get("macd") or {}
        if mc.get("cross") == "gold":
            p.append("MACD金叉")
        elif mc.get("cross") == "dead":
            p.append("MACD死叉")
        else:
            hist = mc.get("hist")
            if hist is not None and len(p) < 4:
                try:
                    closes = [float(x.get("close") or 0) for x in snaps]
                    if len(closes) >= 2:
                        dif = _ema(closes, 12)
                        dea = _ema(dif, 9)
                        prev = dif[-2] - dea[-2]
                        color = "红" if hist > 0 else "绿"
                        trend = "收窄" if abs(hist) < abs(prev) else "扩大"
                        p.append("MACD%s柱%s" % (color, trend))
                except Exception:
                    p.append("MACD%s柱" % ("红" if hist > 0 else "绿"))
        obv = s.get("obv_up")
        if obv is True and len(p) < 5:
            p.append("OBV上行")
        elif obv is False and len(p) < 5:
            p.append("OBV下行")
        return " ".join(p[:5])
    except Exception:
        return ""


def _offline_confirm(snaps):
    """对已截断到 asof 的 snaps：末根是否放量企稳。样本不足返回 ''。"""
    return _confirm_note_from_snaps(snaps)


def _confirm_note_from_snaps(snaps):
    """snaps(收盘口径,≥260根启用企稳判定) → 『当日放量企稳✓ / 待企稳(预计N日) / 未企稳·勿接飞刀』。"""
    if len(snaps) < 260:
        return ""
    try:
        from signals import volume_confirm as vc 
        i = len(snaps) - 1
        ind = vc.indicators(snaps)
        if vc.is_confirm(snaps, i, ind=ind):
            return "当日放量企稳✓"
        j = vc.first_confirm(snaps, i, look=5, ind=ind)
        if j >= 0:
            return "待企稳(预计%d日)" % (j - i)
        return "未企稳·勿接飞刀"
    except Exception:
        return ""


def _screen_meta(snaps):
    """snaps → 低吸精选判定明细（SAR方向/绿转红、企稳note、MACD/OBV、站上均线、三日不新低、
    量比等）。离线切片与实时日K共用同一口径。任意异常静默降级为缺字段。"""
    out = {}
    n = len(snaps)
    if n < 2:
        return out
    try:
        closes = [float(x.get("close") or 0) for x in snaps]
        c = closes[-1]
        def _ma(k):
            return (sum(closes[-k:]) / k) if n >= k else None
        ma5, ma10 = _ma(5), _ma(10)
        out["above5"] = bool(ma5 is not None and c > ma5)
        out["above10"] = bool(ma10 is not None and c > ma10)
        last = snaps[-1]
        o = float(last.get("open") or c)
        out["up_day"] = c > o
        if n >= 4:
            prev_low = float(snaps[-4].get("low") or 0)
            out["three_no_low"] = all(float(x.get("low") or 0) >= prev_low
                                      for x in snaps[-3:])
        vols = [float(x.get("volume") or 0) for x in snaps]
        v5 = sum(vols[-6:-1]) / max(len(vols[-6:-1]), 1)
        out["vol_ratio"] = round(vols[-1] / v5, 2) if v5 > 0 else 1.0
    except Exception:
        pass
    try:
        from signals import technicals as T 
        s = T.analyze(snaps) or {}
        sar = s.get("sar") or {}
        out["sar_dir"] = sar.get("dir")
        out["sar_bars"] = sar.get("bars") or 0
        # 绿转红=当前红(dir UP)且前一段为绿(flip_dir DOWN)、翻转≤3日
        out["fresh_up"] = bool(sar.get("dir") == "UP"
                               and sar.get("flip_dir") == "DOWN"
                               and (sar.get("flip_ago") or 99) <= 3)
        mc = s.get("macd") or {}
        out["macd_golden"] = mc.get("cross") == "gold"
        out["macd_hist"] = mc.get("hist")
        out["obv_up"] = s.get("obv_up")
        out["rsi"] = s.get("rsi")
    except Exception:
        pass
    # 豆包×DeepSeek 低位因子（可回溯口径）：52周位置分位、MACD红柱/DIF上行、温和放量
    try:
        if n >= 250:
            w = snaps[-252:]
            wh = max(float(x.get("high") or 0) for x in w)
            wl = min(float(x.get("low") or 0) for x in w)
            if wh > wl > 0:
                out["pos52"] = round((c - wl) / (wh - wl), 3)
        dif = _ema(closes, 12)
        dea = _ema(dif, 9)
        if len(dif) >= 2 and len(dea) >= 2:
            out["macd_bull"] = bool(dif[-1] >= dea[-1])
            out["dif_up"] = bool(dif[-1] >= dif[-2])
        vr = out.get("vol_ratio")
        out["vr_ok"] = bool(vr is not None and 1.05 <= vr <= 2.5)
    except Exception:
        pass
    out["note"] = _confirm_note_from_snaps(snaps)
    out["tag"] = _ind_tag(snaps) if n >= 30 else ""
    # ── 2026-09-16 技术因子扩容（与 usecase_pipeline._etf_pick_score 同口径）──
    # KDJ/BOLL/CCI/ADX/均线形态：ETF 全行业扫描不再只看 SAR 反转。
    try:
        highs = [float(x.get("high") or 0) for x in snaps]
        lows_ = [float(x.get("low") or 0) for x in snaps]
        if n >= 20:
            ma20 = sum(closes[-20:]) / 20.0
            ma60 = (sum(closes[-60:]) / 60.0) if n >= 60 else None
            ma5_ = ma5 if ma5 is not None else None
            # KDJ(9,3,3)
            k = d = 50.0
            for i in range(n):
                lo_i = max(0, i - 8)
                hi_w = max(highs[lo_i:i + 1]); lw_w = min(lows_[lo_i:i + 1])
                rsv = 50.0 if hi_w <= lw_w else (closes[i] - lw_w) / (hi_w - lw_w) * 100.0
                k = 2.0 / 3.0 * k + rsv / 3.0
                d = 2.0 / 3.0 * d + k / 3.0
            j = 3.0 * k - 2.0 * d
            out["kdj_j"] = round(j, 1)
            # 前一日 J（判回升）
            if n >= 11:
                k2 = d2 = 50.0
                for i in range(n - 1):
                    lo_i = max(0, i - 8)
                    hi_w = max(highs[lo_i:i + 1]); lw_w = min(lows_[lo_i:i + 1])
                    rsv = 50.0 if hi_w <= lw_w else (closes[i] - lw_w) / (hi_w - lw_w) * 100.0
                    k2 = 2.0 / 3.0 * k2 + rsv / 3.0
                    d2 = 2.0 / 3.0 * d2 + k2 / 3.0
                out["kdj_j_prev"] = round(3.0 * k2 - 2.0 * d2, 1)
            # BOLL(20,2)
            win = closes[-20:]
            mid = sum(win) / 20.0
            sd = (sum((x - mid) ** 2 for x in win) / 20.0) ** 0.5
            boll_lo = mid - 2.0 * sd
            out["boll_pos"] = ("下轨" if (lows_[-1] <= boll_lo * 1.005 and c > boll_lo)
                               else ("中轨上" if c > mid else "中轨下"))
            # 均线形态
            if ma60 and ma5_:
                mas = [ma5_, ma10, ma20, ma60]
                out["ma_stack"] = bool(ma5_ > ma10 > ma20 > ma60)
                out["ma_glu"] = bool((max(mas) / min(mas) - 1.0) <= 0.03)
            # MA20 趋势线斜率
            if n >= 40:
                ma20_prev = sum(closes[-40:-20]) / 20.0
                out["ma20_slope_up"] = bool(ma20_prev > 0 and ma20 > ma20_prev)
        if n >= 15:
            # CCI(14)
            tps = [(highs[i] + lows_[i] + closes[i]) / 3.0 for i in range(n)]
            def _cci_at(arr):
                w = arr[-14:]
                m = sum(w) / 14.0
                md = sum(abs(x - m) for x in w) / 14.0
                return 0.0 if md <= 1e-12 else (arr[-1] - m) / (0.015 * md)
            out["cci"] = round(_cci_at(tps), 0)
            if n >= 16:
                out["cci_prev"] = round(_cci_at(tps[:-1]), 0)
        # ADX(14) Wilder
        if n >= 29:
            tr_l, pdm_l, mdm_l = [], [], []
            for i in range(1, n):
                tr = max(highs[i] - lows_[i], abs(highs[i] - closes[i - 1]),
                         abs(lows_[i] - closes[i - 1]))
                up = highs[i] - highs[i - 1]
                dn = lows_[i - 1] - lows_[i]
                pdm_l.append(up if (up > dn and up > 0) else 0.0)
                mdm_l.append(dn if (dn > up and dn > 0) else 0.0)
                tr_l.append(tr)
            def _wma14(vals):
                o, acc = [], 0.0
                for i, v in enumerate(vals):
                    acc = acc + v if i < 14 else acc - acc / 14.0 + v
                    o.append(acc)
                return o
            tr_s, pdm_s, mdm_s = _wma14(tr_l), _wma14(pdm_l), _wma14(mdm_l)
            dx_l = []
            for i in range(len(tr_s)):
                if tr_s[i] <= 1e-12:
                    continue
                pdi = 100.0 * pdm_s[i] / tr_s[i]
                mdi = 100.0 * mdm_s[i] / tr_s[i]
                if pdi + mdi > 1e-12:
                    dx_l.append(100.0 * abs(pdi - mdi) / (pdi + mdi))
            if len(dx_l) >= 14:
                adx_v = sum(dx_l[:14]) / 14.0
                for dx in dx_l[14:]:
                    adx_v = (adx_v * 13.0 + dx) / 14.0
                pdi = 100.0 * pdm_s[-1] / tr_s[-1] if tr_s[-1] > 1e-12 else 0.0
                mdi = 100.0 * mdm_s[-1] / tr_s[-1] if tr_s[-1] > 1e-12 else 0.0
                out["adx"] = round(adx_v, 1)
                out["adx_bull"] = bool(pdi > mdi)
    except Exception:
        pass
    # MACD 顶/底背离（2026-09-13 新增）：关键点要在表格里点名。
    # 注意：指数 1600 根回测显示底背离**无显著超额**，故仅作观察标记，
    # 不单独构成买卖依据（文案里已注明）。
    try:
        from signals import technicals as T 
        _d = T.macd_divergence(snaps)
        out["divergence"] = (_d or {}).get("kind") or ""
        out["divergence_txt"] = T.divergence_text(_d)
    except Exception:
        out["divergence"] = ""
        out["divergence_txt"] = ""
    return out


# 低吸精选门槛（2026-09-06 方案B：前五→SAR红→企稳/量能/MACD/OBV共振→最多5只）
_DECIDE_MIN_SCORE = 5.0


def _decide_pick(pk):
    """对单个候选做『符合低吸精选』判定。
    pk 需含 _screen_meta 各字段 + pos60/pct/dag_hit。
    返回 (ok, score)。SAR绿(下跌趋势)直接排除。"""
    if pk.get("sar_dir") != "UP":
        return False, 0.0
    note = pk.get("note") or ""
    stable = note.startswith("当日放量企稳")
    wait_stable = note.startswith("待企稳")
    fresh = bool(pk.get("fresh_up"))
    gold = bool(pk.get("macd_golden"))
    hist = pk.get("macd_hist")
    obv = pk.get("obv_up")
    rsi = pk.get("rsi")
    dag = bool(pk.get("dag_hit"))
    score = 0.0
    if stable:
        score += 3.0
    elif wait_stable:
        score += 0.5
    if fresh:
        score += 2.0
    if gold:
        score += 2.2
    elif isinstance(hist, (int, float)) and hist > 0:
        score += 1.0
    if obv is True:
        score += 1.5
    if isinstance(rsi, (int, float)) and 20 <= rsi <= 55:
        score += 0.8
    pos60 = pk.get("pos60")
    if isinstance(pos60, (int, float)):
        if pos60 <= -20:
            score += 2.0
        elif pos60 <= -12:
            score += 1.5
        elif pos60 <= -6:
            score += 1.0
        else:
            score += 0.3
    if pk.get("above5"):
        score += 0.8
    if pk.get("above10"):
        score += 0.4
    # ── 2026-09-16 新增技术因子打分（与 usecase_pipeline._etf_pick_score 同口径）──
    jj, jjp = pk.get("kdj_j"), pk.get("kdj_j_prev")
    if isinstance(jj, (int, float)) and jj < 20:
        score += 1.2
        if isinstance(jjp, (int, float)) and jjp < 0 <= jj:
            score += 0.5
    bp = pk.get("boll_pos")
    if bp == "下轨":
        score += 1.0
    elif bp == "中轨上":
        score += 0.8
    cci_v, cci_p = pk.get("cci"), pk.get("cci_prev")
    if isinstance(cci_v, (int, float)):
        if isinstance(cci_p, (int, float)) and cci_p < -100 <= cci_v:
            score += 1.0
        elif abs(cci_v) < 100:
            score += 0.3
    if pk.get("ma_stack"):
        score += 1.0
    if pk.get("ma_glu"):
        score += 0.8
    if pk.get("ma20_slope_up"):
        score += 0.4
    adx_v = pk.get("adx")
    if isinstance(adx_v, (int, float)):
        if adx_v >= 25 and pk.get("adx_bull"):
            score += 0.8
        elif adx_v < 20:
            score += 0.4
    if pk.get("three_no_low"):
        score += 1.2
    if pk.get("up_day"):
        score += 0.6
    vr = pk.get("vol_ratio")
    if pk.get("up_day") and isinstance(vr, (int, float)) and 1.0 <= vr <= 3.5:
        score += 1.0
    if dag:
        score += 3.0
    # 核心：须有企稳/刚翻红/金叉/待企稳/主线DAG 之一的转折确认。
    # （仅"站上5日线+三日不新低"不作数——那是反弹可回落的形态，避免重演
    #  "未企稳·勿接飞刀"仍被列进精选的自相矛盾）
    core = stable or fresh or wait_stable or gold or dag
    return (score >= _DECIDE_MIN_SCORE and core), score


def _pct_txt(pk):
    """『今+x%』文案。陈旧切片（stale）显式带实际口径日，避免被读成当日涨幅。"""
    s = "今%+.1f%%" % (pk.get("pct") or 0)
    if pk.get("stale"):
        s += "(截至%s)" % (pk.get("data_asof") or "?")
    return s


def _qualify_line(pk):
    """精选合格票的单行（🔴 候选推荐；含指标/确认/主线DAG标记）。
    精选行不再输出『未企稳·勿接飞刀』等负面标注，改为转折催化剂结论。"""
    line = "    🔴 %s(%s) 距60日高%+.1f%% %s" % (
        pk["name"], pk["code"], pk.get("pos60") or 0, _pct_txt(pk))
    extras = []
    if pk.get("tag"):
        extras.append(pk["tag"])
    note = pk.get("note") or ""
    if note.startswith("当日放量企稳"):
        extras.append("当日放量企稳✓")
    elif note.startswith("待企稳"):
        extras.append(note)
    if pk.get("fresh_up"):
        extras.append("绿转红✓")
    joined = " ".join(extras)
    if pk.get("macd_golden") and "金叉" not in joined:
        extras.append("MACD金叉✓")
    if pk.get("dag_hit") and "主线DAG" not in " ".join(extras):
        extras.append("主线DAG✓")
    if extras:
        line += " | " + " | ".join(extras)
    return line


def _pick_line(pk):
    """低吸候选单行（🔴 名称(代码) 距60日高x% 今y% | 指标 | 确认）。"""
    base = "    🔴 %s(%s) 距60日高%+.1f%% %s" % (
        pk["name"], pk["code"], pk["pos60"], _pct_txt(pk))
    if pk.get("tag"):
        base += " | " + pk["tag"]
    if pk.get("note"):
        base += " | " + pk["note"]
    return base


# ── 行业ETF前五重仓 全史日K（db 优先 + 腾讯补缺；回放/拟合唯一数据源）──
def load_top5_hist():
    try:
        with open(TOP5_HIST_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def hist_stale(codes, want=None):
    """codes({code:{name,snaps}}) 中是否存在「末日 < 期望最近交易日」的票。

    供回放/推送方在复用本地全史前先判断要不要重建（避免再次拿陈旧切片当当日口径）。
    """
    want = want or _expected_last_date()
    for ent in (codes or {}).values():
        if _last_date((ent or {}).get("snaps") or []) < want:
            return True
    return False


def save_top5_hist(codes):
    payload = {"updated": _dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
               "note": "行业ETF前五重仓全史日K(db优先/腾讯补缺)",
               "codes": codes}
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = TOP5_HIST_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
        os.replace(tmp, TOP5_HIST_FILE)
    except OSError as e:
        print("top5 hist 落盘失败:", e)


def industry_funds():
    """THEME_RULES 全部行业主题 ETF（去重保序）→ [(fcode, fname, theme)]"""
    out, seen = [], set()
    for kws, lst in THEME_RULES:
        theme = kws[0]
        for fcode, fname in lst:
            if fcode not in seen:
                seen.add(fcode)
                out.append((fcode, fname, theme))
    return out


def _db_snaps(code6):
    """market_data.db 全史日K → snaps dict 列表；无则 []。"""
    pref = _prefixed(code6)
    try:
        import sqlite3
        con = sqlite3.connect(MARKET_DB_PATH)
        try:
            rows = con.execute(
                "SELECT date,open,high,low,close,volume FROM kline "
                "WHERE secid=? ORDER BY date", (pref,)).fetchall()
        finally:
            con.close()
        return [{"date": d, "open": float(o or 0), "high": float(h or 0),
                 "low": float(l or 0), "close": float(c or 0),
                 "volume": float(v or 0)} for d, o, h, l, c, v in rows]
    except Exception:
        return []


def build_top5_hist(refresh_missing=True, print_log=None):
    """构建/补齐『行业ETF前五重仓』全史日K 映射 {code: {"name","snaps"}}。
    来源：market_data.db 全史优先；腾讯日K 520 根补缺。
    返回 codes dict（已自动落盘增量）。"""
    log = print_log or print
    hold = load_holdings()
    if not hold:
        log("[top5hist] 无 etf_holdings.json，先运行 python etf_holdings.py")
        return {}
    need = {}
    for f in hold.get("funds") or []:
        if f.get("theme") in ("宽基",):
            continue
        for s in (f.get("top") or [])[:5]:
            need.setdefault(s["code"], s.get("name") or "")
    old = (load_top5_hist().get("codes") or {})
    want = _expected_last_date()
    codes, stale = {}, []
    for c, nm in need.items():
        ent = old.get(c) or {}
        sn = ent.get("snaps") or []
        if len(sn) >= 40 and _last_date(sn) >= want:
            codes[c] = {"name": ent.get("name") or nm, "snaps": sn}
        elif len(sn) >= 40:
            stale.append(c)      # 有历史但末日落后 → 必须重取（旧实现漏掉这一步，
                                 # 导致文件一旦生成就永久冻结：实测冻结在 09-04）
    if not refresh_missing:
        return codes
    if stale:
        log("[top5hist] %d 只已存在但末日 < %s，将重新拉取" % (len(stale), want))
    todo = [c for c in need if c not in codes]
    if not todo:
        return codes
    # db 补齐（只对**完全缺失**的票；陈旧票跳过 db —— db 与 hist 同源同样会陈旧，
    # 必须走腾讯直取最新，否则「刷新」会变成把旧数据原样搬回来）
    db_ok, fetched = 0, 0
    for c in todo:
        if c in stale:
            continue
        snaps = _db_snaps(c)
        if snaps and len(snaps) >= 40:
            codes[c] = {"name": need[c], "snaps": snaps}
            db_ok += 1
    todo2 = [c for c in need if c not in codes]
    if todo2:
        try:
            from ingest import overseas_fetch as _overseas_fetch 
            for i, c in enumerate(todo2):
                try:
                    rows = _overseas_fetch.fetch_kline(_prefixed(c), count=520)
                    if rows and len(rows) >= 40:
                        codes[c] = {"name": need[c], "snaps": rows}
                        fetched += 1
                except Exception:
                    pass
                if i % 20 == 19:
                    log("[top5hist] 腾讯补缺 %d/%d" % (i + 1, len(todo2)))
        except Exception as e:
            log("[top5hist] 腾讯补缺失败:", e)
    save_top5_hist(codes)
    log("[top5hist] 覆盖 %d/%d (db补齐%d 腾讯%d)" % (len(codes), len(need), db_ok, fetched))
    return codes


def screen_picks_asof(asof, hist=None, industry_only=True, dag_codes=None):
    """以截至 asof(含当日收盘K线) 的数据，对行业ETF前五重仓做低吸选股。
    返回 {fcode: {"name","theme","picks":[dict]}}；picks 按距60日高优先深伏排序。
    每个 pick 含 _screen_meta 明细字段(SAR方向/绿转红/企稳note/MACD/OBV/均线等)，
    dag_codes 传当日主线DAG命中代码集合时附加 dag_hit。
    hist: {code:{"name","snaps"}}（全史）；缺省用 data/etf_top5_hist.json。"""
    hist = hist or (load_top5_hist().get("codes") or {})
    dag_codes = dag_codes or set()
    hold = load_holdings()
    if not hold:
        return {}
    by_fund = {f["code"]: f for f in hold.get("funds") or []}
    out = {}
    for fcode, fname, theme in industry_funds():
        if industry_only and theme in ("宽基",):
            continue
        top = ((by_fund.get(fcode) or {}).get("top") or [])[:5]
        if not top:
            continue
        picks = []
        for s in top:
            ent = hist.get(s["code"])
            if not ent:
                continue
            snaps, data_asof, fresh = _slice_fresh(ent.get("snaps") or [], asof)
            if len(snaps) < 2:
                continue
            pct = _day_pct(snaps)
            if pct is None or not (-4.0 <= pct <= 4.0):
                continue
            pos60 = _pos60(snaps)
            if pos60 is None or pos60 > -1.0:
                continue
            meta = _screen_meta(snaps)
            pk = {
                "code": s["code"],
                "name": (ent.get("name") or s.get("name") or s["code"]),
                "pos60": pos60, "pct": pct,
                "dag_hit": s["code"] in dag_codes,
                "data_asof": data_asof, "stale": (not fresh),
            }
            pk.update(meta)
            if not fresh:
                # 陈旧切片不得冒充当日：抑制一切「当日」类断言（否则就是
                # 2026-09-13 那批「SAR红↑1 / 绿转红✓」误标的成因）。
                pk["fresh_up_raw"] = pk.get("fresh_up")
                pk["fresh_up"] = False
                pk["note_raw"] = pk.get("note")
                pk["note"] = "⚠%s口径" % (data_asof or "?")
            picks.append(pk)
        if not picks:
            continue
        picks.sort(key=lambda x: x["pos60"])
        out[fcode] = {"name": fname, "theme": theme, "picks": picks}
    return out


def _assemble_lowbuy(seq, groups, stats, max_rows, rejected=None):
    """seq=[(score, gidx, pk)…] 打分组渲染低吸精选文本行。
    同股跨ETF只保留一次；按分数降序取前 max_rows 只；
    SAR绿转红(fresh_up/刚翻红)不占前 N 限额——超出部分追加展示，允许输出 >5 只。
    rejected: SAR红但未过企稳/共振的 pk 列表——2026-09-08 起点名列出(🟡仅观察)，
    不再只数个数，让用户知道"是谁"。无任何符合时给出空因摘要。"""
    seq.sort(key=lambda r: -r[0])
    seen, keep, fresh_extra = set(), [], []
    for score, gidx, pk in seq:
        if pk["code"] in seen:
            continue
        seen.add(pk["code"])
        if len(keep) < max_rows:
            keep.append((gidx, pk))
        elif pk.get("fresh_up"):
            fresh_extra.append((gidx, pk))
    # SAR红但未过企稳/共振 → 点名（与精选/fresh 去重）
    pending = []
    for pk in rejected or []:
        if pk["code"] in seen:
            continue
        seen.add(pk["code"])
        pending.append(pk)
    lines, prev = [], None
    if not keep and not pending:
        sar_ok = max(stats.get("cand", 0) - stats.get("sar_dn", 0), 0)
        tail = ""
        if stats.get("fresh"):
            tail = "；其中绿转红%d只(可留意)" % stats["fresh"]
        return ["  (今日无符合低吸：观察%d只→SAR绿%d排除、SAR红%d只未过企稳/共振精选%s)"
                % (stats.get("cand", 0), stats.get("sar_dn", 0), sar_ok, tail)]

    def _flush(items):
        nonlocal prev
        for gidx, pk in items:
            if gidx != prev:
                g = groups[gidx]
                lines.append("  %s(%s)%s:" % (g["name"], g["code"],
                                              (" 资金入%+.1f亿" % g["fz"]) if g.get("fz") else ""))
                prev = gidx
            lines.append(_qualify_line(pk))

    if not keep:
        lines.append("  (今日无低吸精选通过；SAR红%d只未过企稳/共振，点名如下，仅观察)"
                     % len(pending))
    _flush(keep)
    if fresh_extra:
        lines.append("  ── 以下 SAR 刚翻红(绿转红) 不占前%d限额，放宽列出 ──" % max_rows)
        _flush(fresh_extra)
    if pending:
        if keep:
            lines.append("  ── SAR红但未过企稳/共振(仅观察，勿接飞刀) ──")
        for pk in pending[:max_rows * 2]:
            note = pk.get("note") or ""
            tail = (" | " + note) if note else ""
            lines.append("    🟡 %s(%s) 距60日高%+.1f%% %s%s" % (
                pk["name"], pk["code"], pk.get("pos60") or 0, _pct_txt(pk), tail))
    lines.append("  ── 口径: 前五重仓→SAR红(绿排除)→企稳/量能/MACD/OBV共振打分，取前≤%d只%s ──"
                 % (max_rows, "，绿转红可超限" if fresh_extra else ""))
    return lines


def low_buy_lines_offline(asof, hist=None, dag_codes=None, max_rows=5):
    """离线『🎯 ETF持仓前五·低吸精选』文本行（全行业板块；历史回放页面2用）。

    只输出通过 _decide_pick 的合格票（SAR绿直接不展示）；无符合时明示空因。
    2026-09-13：若切片末日 != asof（本地前五历史K线陈旧），段首插入显式告警行，
    并把陈旧票的「绿转红」断言一并抑制（见 `_slice_fresh`）。
    """
    st = screen_picks_asof(asof, hist=hist, dag_codes=dag_codes)
    groups, seq, rejected = [], [], []
    stats = {"cand": 0, "sar_dn": 0, "fresh": 0}
    seen_code = set()
    for fcode, info in st.items():
        gidx = len(groups)
        groups.append({"code": fcode, "name": info["name"]})
        for pk in info["picks"]:
            c = pk["code"]
            if c in seen_code:
                continue
            seen_code.add(c)
            stats["cand"] += 1
            if pk.get("fresh_up"):
                stats["fresh"] += 1
            if pk.get("sar_dir") != "UP":
                stats["sar_dn"] += 1
                continue
            ok, score = _decide_pick(pk)
            if ok:
                seq.append((score, gidx, pk))
            else:
                rejected.append(pk)  # SAR红但未过企稳/共振 → 点名观察
    lines = _assemble_lowbuy(seq, groups, stats, max_rows, rejected)
    stale = sorted({pk.get("data_asof") for info in st.values()
                    for pk in info.get("picks") or []
                    if pk.get("stale") and pk.get("data_asof")})
    if stale:
        lines.insert(0, "  ⚠ 本地前五重仓K线仅到 %s（非 %s 口径）：本表指标为 %s 值，"
                        "「绿转红/当日」断言已抑制，勿当当日信号执行"
                     % ("、".join(stale), asof, "、".join(stale)))
    return lines


# 当日已取数缓存（code → _screen_meta dict），避免 15 分钟轮询重复拉日K
_KLINE_TODAY = {}
_SNAP_TODAY = {}   # code → 最近 300 根日K（与 _KLINE_TODAY 同一次拉取，2026-09-12）
_KLINE_DATE = ""


def _snaps_live(code):
    """code → 最近 300 根日K（与 _meta_live 同一次拉取、同一份当日缓存；失败 []）。

    2026-09-12：统一表格口径后，所有选股结果都要「距60日高 / 今日 / 趋势图谱 /
    星后形态 / 趋势图」，这些需原始日K；故把 _meta_live 拉到的 rows 一并缓存复用，
    不额外发请求。

    2026-09-19：外部日K源（腾讯 web.ifzq / 东财 push2his）被 WAF 拦截时返回空
    → ETF 全行业扫描 / ETF top5 段会「静默变 0 只」（盘中明明有 9/2 只）。
    故外部源为空时回退项目唯一数据源 data/kline_store.json（离线可用）。
    """
    _meta_live(code)
    rows = _SNAP_TODAY.get(code) or []
    if not rows:
        try:
            from kline.kline_store import load_store
            ent = (load_store() or {}).get(_prefixed(code)) or {}
            rows = ent.get("snaps") or []
            if rows:
                _SNAP_TODAY[code] = rows
        except Exception:  # noqa: BLE001
            rows = []
    return rows


def _meta_live(code):
    """code → 最新日K的 _screen_meta 明细（SAR/企稳/共振/均线等）。单日按 code 缓存；
    拉取失败返回 {}。"""
    global _KLINE_DATE
    today = _dt.date.today().isoformat()
    if _KLINE_DATE != today:
        _KLINE_TODAY.clear()
        _SNAP_TODAY.clear()
        _KLINE_DATE = today
    if code in _KLINE_TODAY:
        return _KLINE_TODAY[code]
    meta = {}
    rows = []
    try:
        from ingest import overseas_fetch as _overseas_fetch 
        rows = _overseas_fetch.fetch_kline(_prefixed(code), count=300) or []
    except Exception:
        # 2026-09-19：外部源被 WAF 拦截时返回 HTML 501 页 → r.json() 抛 JSONDecodeError，
        # 旧实现直接跳到外层 except 把 meta 置空，兜底分支根本没机会执行（ETF 段静默 0 只）。
        rows = []
    if not rows:
        # 回退项目唯一数据源 data/kline_store.json（离线可用，末根可能比当日早一天）。
        try:
            from kline.kline_store import load_store
            # 必须取末 300 根：与外部 fetch_kline(count=300) 同窗口；全历史（2008 起
            # 3000+ 根）会让 _screen_meta 内部异常被吞成空 meta。
            rows = (((load_store() or {}).get(_prefixed(code)) or {})
                    .get("snaps") or [])[-300:]
        except Exception:
            rows = []
    if rows:
        _SNAP_TODAY[code] = rows
        try:
            meta = _screen_meta(rows)
        except Exception:
            meta = {}
    _KLINE_TODAY[code] = meta
    return meta


def _confirm_and_tag(code):
    """兼容壳：返回 (note, tag)，规则同 _screen_meta（企稳/待企稳/未企稳 + 指标串）。"""
    m = _meta_live(code)
    return (m.get("note") or ""), (m.get("tag") or "")


def _confirm_note(code):
    """兼容壳：只返回确认标注。"""
    return _confirm_and_tag(code)[0]


def _lowbuy_collect(hot_themes, etf_flow=None, dag_codes=None):
    """实时『热门+重点关注板块 → ETF 前5重仓 → 低吸候选』收集（low_buy_lines/low_buy_table 共用）。

    hot_themes: 板块名列表（资金流入热门在前、用户重点关注殿后，已按优先级排好）
    etf_flow: ctx["etf_flow"]（东财ETF净流入榜 [{name,in_yi,chg_pct}]，用于标注板块资金）
    dag_codes: 当日主线DAG命中代码集合(6位)；命中票附『主线DAG✓』并加分
    返回 (seq, groups, stats, rejected)；基础数据缺失返回 None。"""
    hold = load_holdings()
    if not hold:
        return None
    theme_funds = match_funds_by_theme(hot_themes)
    if not theme_funds:
        return None
    top_by_fund = {f["code"]: f["top"] for f in hold.get("funds") or []}
    name_by_fund = {f["code"]: f["name"] for f in hold.get("funds") or []}
    theme_of_fund = {fcode: theme for fcode, _, theme in theme_funds}
    stocks = hold.get("stocks") or {}
    dag_codes = dag_codes or set()

    # 候选去重保序 + 归属首个板块ETF（同股跨ETF只显示一次，如兆易创新同时属半导体/芯片）
    own = {}
    for fcode, _, _ in theme_funds:
        for s in (top_by_fund.get(fcode) or [])[:5]:
            own.setdefault(s["code"], (fcode, s))
    quotes = tencent_quotes(list(own.keys()))
    if not quotes:
        return None

    # ETF 当日资金净流入（用于标注，名称含 ETF 主题词或简称）
    flow_in = {}
    for e in etf_flow or []:
        nm = str(e.get("name") or "")
        yi = float(e.get("in_yi") or 0)
        if yi > 0:
            flow_in[nm] = yi

    groups, fidx = [], {}
    seq, stats, rejected = [], {"cand": 0, "sar_dn": 0, "fresh": 0}, []
    for code, (fcode, s) in own.items():
        q = quotes.get(code)
        if not q:
            continue
        pct = q["pct"]
        # 低吸过滤：当日温吞（不追高、不接暴跌中段），且已低于 60 日高点
        if not (-4.0 <= pct <= 4.0):
            continue
        pos60 = (stocks.get(code) or {}).get("pos60")
        if pos60 is None or pos60 > -1.0:
            continue
        meta = _meta_live(code)
        if not meta.get("sar_dir"):
            continue
        stats["cand"] += 1
        pk = {"code": code, "name": s.get("name") or s["code"],
              "pos60": pos60, "pct": pct, "dag_hit": code in dag_codes}
        pk.update(meta)
        if pk.get("fresh_up"):
            stats["fresh"] += 1
        if pk.get("sar_dir") != "UP":
            stats["sar_dn"] += 1
            continue
        ok, score = _decide_pick(pk)
        if not ok:
            rejected.append(pk)  # SAR红但未过企稳/共振 → 点名观察
            continue
        if fcode not in fidx:
            fidx[fcode] = len(groups)
            fname = name_by_fund.get(fcode, fcode)
            theme = theme_of_fund.get(fcode) or ""
            fz = 0.0
            short = fname.replace("ETF", "")
            for fn, yi in flow_in.items():
                if (theme and theme in fn) or short in fn or fname in fn:
                    fz = yi
                    break
            groups.append({"code": fcode, "name": fname, "fz": fz, "theme": theme})
        seq.append((score, fidx[fcode], pk))
    return seq, groups, stats, rejected


def low_buy_lines(hot_themes, etf_flow=None, dag_codes=None, max_rows=5):
    """实时低吸精选 → 文本行（原排版；委托 _lowbuy_collect，逻辑与表格版同源）。"""
    col = _lowbuy_collect(hot_themes, etf_flow, dag_codes)
    if col is None:
        return []
    seq, groups, stats, rejected = col
    return _assemble_lowbuy(seq, groups, stats, max_rows, rejected)


def low_buy_table(hot_themes, etf_flow=None, dag_codes=None, max_rows=5):
    """实时低吸精选 → 对齐文本表（2026-09-08 推送表格化）。

    列：股票名称/代码/RSI/SAR/MACD/OBV/均线粘合/换手/量比；与 low_buy_lines 同源。
    换手率需离线K线、均线粘合为离线因子——实时行情缺字段以 — 占位。
    返回文本行列表（首行为表头）。"""
    col = _lowbuy_collect(hot_themes, etf_flow, dag_codes)
    if col is None:
        return []
    seq, groups, stats, rejected = col
    return _assemble_lowbuy_table(seq, groups, stats, max_rows, rejected)


# 全行业绿转红补充结果缓存（15 分钟 TTL），避免守护 10 分钟轮询重复拉取全市场日K
_FRESH_UP_CACHE = {"date": "", "ts": 0.0, "lines": []}


def fresh_up_lines(etf_flow=None, dag_codes=None, max_rows=6, themes=None, ttl=900):
    """实时『全行业·SAR 绿转红』补充清单（2026-09-10 新增）。

    盘中热门口径（low_buy_table）只覆盖「资金流入热门 + 用户重点关注」板块的 ETF 前五，
    常与 SAR 翻红机会错配（例：09-10 热点在种植业/通用设备/煤炭，而绿转红机会在
    白酒/医疗/汽车）→ 推送低吸段整段为空。本函数放开到全行业 ETF 前五重仓，
    只保留「SAR 刚翻红(绿转红)」且过 _decide_pick（企稳/量能/MACD/OBV 共振）的票，
    按分数取前 max_rows 只。

    themes=None → 全行业主题（industry_funds 全部）；也可传板块名子集。
    同进程内缓存 15 分钟，避免守护轮询反复全量拉取日K。
    返回文本行；无命中返回 []（调用方跳过该段）。
    """
    global _FRESH_UP_CACHE
    import time as _t
    today = _dt.date.today().isoformat()
    if themes is None and _FRESH_UP_CACHE["date"] == today and \
            (_t.time() - _FRESH_UP_CACHE["ts"]) < ttl:
        return _FRESH_UP_CACHE["lines"]
    th = themes or [t for _, _, t in industry_funds()]
    th = list(dict.fromkeys([t for t in th if t]))
    if not th:
        return []
    col = _lowbuy_collect(th, etf_flow, dag_codes)
    if col is None:
        return []
    seq, groups, stats_archive, _rejected = col
    fresh = [(sc, gi, pk) for sc, gi, pk in seq if pk.get("fresh_up")]
    if not fresh:
        return []
    fresh.sort(key=lambda r: -r[0])
    seen, lines = set(), []
    for _sc, gi, pk in fresh:
        if pk["code"] in seen:
            continue
        if len(seen) >= max_rows:
            break
        seen.add(pk["code"])
        gname = ((groups[gi].get("name") if 0 <= gi < len(groups) else "") or "").replace("ETF", "")
        tail = (" | " + pk["tag"]) if pk.get("tag") else ""
        lines.append("  🔴 %s(%s) 距60日高%+.1f%% 今%+.1f%% | %s | 绿转红✓%s" % (
            pk["name"], pk["code"], pk.get("pos60") or 0, pk.get("pct") or 0, gname, tail))
    lines.append("  ── 口径: 全行业ETF前五重仓 → SAR绿转红 + 企稳/量能/MACD/OBV共振，取前≤%d只 ──"
                 % max_rows)
    if themes is None:
        _FRESH_UP_CACHE = {"date": today, "ts": _t.time(), "lines": lines}
        globals()["_FRESH_UP_CACHE"] = _FRESH_UP_CACHE
    return lines


# 全行业绿转红「原始候选」缓存（供推送端统一成 16 列公共表；与 _FRESH_UP_CACHE 同 TTL 同口径）
_FRESH_UP_PICKS_CACHE = {"date": "", "ts": 0.0, "picks": []}


def prospect(snaps, market_snaps=None):
    """个股「前景/趋势」评分（2026-12-08 用户口径：低吸不是买入理由，要看到未来趋势）。

    用户原话：「ETF 全行业扫描 6 只太多，除了低吸，还需要看它是否有前景，
    看所支持的股票的未来趋势，这才是重点，不能因为低吸就推送」。

    评分（0~100，全部用本地日K，无未来函数）：
      趋势结构 0~40：close>MA20 +20｜MA20 高于 5 日前 +10｜MA20>MA60 +10
      动量     0~30：ret5>0 +10｜ret20>0 +10｜近3日>0 +10
      相对强弱 0~15：个股 ret20 − 上证 ret20 >0 +10，>5% 再 +5
      位置     0~15：pos60 ∈(−35%,0] +15（低吸最佳）｜(−60%,−35%] +5｜>+15% 0（追高）｜≤−60% 0（下跌趋势）
    pass 闸门（任一）：
      ① 趋势向上：close>MA20 且 MA20 上行
      ② 启动：ret3>0 且 ret5>0 且 pos60>−40%
    """
    def _f(x):
        try:
            return float(x or 0)
        except (TypeError, ValueError):
            return 0.0

    rows = [x for x in (snaps or []) if _f(x.get("close")) > 0]
    if len(rows) < 30:
        return {"score": 0, "pass": False, "why": "K线不足", "ret3": 0, "ret5": 0, "ret20": 0,
                "pos60": 0, "trend_up": False, "rs20": None}
    c = [_f(x["close"]) for x in rows]
    h = [_f(x.get("high") or x["close"]) for x in rows]
    ma20 = sum(c[-20:]) / 20.0
    ma60 = sum(c[-60:]) / 60.0 if len(c) >= 60 else ma20
    ma20_prev = sum(c[-25:-5]) / 20.0 if len(c) >= 25 else ma20
    last = c[-1]
    ret3 = (last / c[-4] - 1) * 100 if len(c) >= 4 else 0.0
    ret5 = (last / c[-6] - 1) * 100 if len(c) >= 6 else 0.0
    ret20 = (last / c[-21] - 1) * 100 if len(c) >= 21 else 0.0
    hi60 = max(h[-60:]) if h else last
    pos60 = (last / hi60 - 1) * 100 if hi60 else 0.0

    trend_up = bool(last > ma20 and ma20 > ma20_prev)
    score = 0.0
    if last > ma20:
        score += 20
    if ma20 > ma20_prev:
        score += 10
    if ma20 > ma60:
        score += 10
    if ret5 > 0:
        score += 10
    if ret20 > 0:
        score += 10
    if ret3 > 0:
        score += 10
    rs20 = None
    try:
        mkt = [x for x in (market_snaps or []) if _f(x.get("close")) > 0]
        if len(mkt) >= 21:
            mkt_ret20 = (_f(mkt[-1]["close"]) / _f(mkt[-21]["close"]) - 1) * 100
            rs20 = ret20 - mkt_ret20
            if rs20 > 5:
                score += 15
            elif rs20 > 0:
                score += 10
    except Exception:  # noqa: BLE001
        pass
    if -35 < pos60 <= 0:
        score += 15
    elif -60 < pos60 <= -35:
        score += 5
    elif pos60 <= -60:
        score += 0

    ok = trend_up or (ret3 > 0 and ret5 > 0 and pos60 > -40)
    why = []
    if trend_up:
        why.append("趋势向上")
    if ret3 > 0 and ret5 > 0:
        why.append("启动中")
    if rs20 is not None and rs20 > 0:
        why.append("强于大盘%+.1f%%" % rs20)
    return {"score": round(score, 1), "pass": bool(ok), "why": "+".join(why) or "趋势未确认",
            "ret3": round(ret3, 2), "ret5": round(ret5, 2), "ret20": round(ret20, 2),
            "pos60": round(pos60, 1), "trend_up": trend_up,
            "rs20": (round(rs20, 2) if rs20 is not None else None)}


def fresh_up_picks(etf_flow=None, dag_codes=None, max_rows=6, themes=None, ttl=900):
    """全行业 SAR 绿转红 → [(gname, pk), ...]（原始候选，口径与 fresh_up_lines 完全一致）。

    2026-09-12：推送端不再要「预格式化好的表行」，而要原始 pk（含 _screen_meta 明细）
    + 归属 ETF 短名，以便与主线 DAG / smalltool / 实仓镜像拼成同一张 16 列公共表
    （距60日高 / 今日 / 所属ETF / 趋势图谱 / 星后形态 / … / 趋势图 / 备注）。去重、取前 max_rows 只、
    TTL 缓存三者与 fresh_up_lines 一致，故「图 / CSV / 文本段」永远同口径。无命中返回 []。
    """
    global _FRESH_UP_PICKS_CACHE
    import time as _t
    today = _dt.date.today().isoformat()
    if themes is None and _FRESH_UP_PICKS_CACHE["date"] == today and \
            (_t.time() - _FRESH_UP_PICKS_CACHE["ts"]) < ttl:
        return _FRESH_UP_PICKS_CACHE["picks"]
    th = themes or [t for _, _, t in industry_funds()]
    th = list(dict.fromkeys([t for t in th if t]))
    if not th:
        return []
    col = _lowbuy_collect(th, etf_flow, dag_codes)
    if col is None:
        return []
    seq, groups, stats_archive, _rejected = col
    fresh = [(sc, gi, pk) for sc, gi, pk in seq if pk.get("fresh_up")]
    fresh.sort(key=lambda r: -r[0])
    picks, seen = [], set()
    for _sc, gi, pk in fresh:
        if pk["code"] in seen:
            continue
        if len(seen) >= max_rows:
            break
        seen.add(pk["code"])
        # 2026-09-17：所属ETF 短名 → 「编码+板块」（如 '512800银行'），与
        # etf_tag_map/industry_to_etf 的「编码+简称」口径对齐（用户要求带代码）。
        g = groups[gi] if 0 <= gi < len(groups) else {}
        gname = "%s%s" % (g.get("code") or "",
                          g.get("theme") or (g.get("name") or "").replace("ETF", ""))
        picks.append((gname, pk))
    if themes is None:
        globals()["_FRESH_UP_PICKS_CACHE"] = {"date": today, "ts": _t.time(), "picks": picks}
    return picks


def _tw2(s):
    """显示宽度：CJK 算 2 个半角位。"""
    return sum(2 if ord(c) > 127 else 1 for c in str(s or ""))


def _align_table(head, rows):
    """head/rows(等长 list) → 按显示宽度空格对齐的文本行（含表头与分隔线）。"""
    widths = [_tw2(h) for h in head]
    for row in rows:
        for i in range(len(head)):
            widths[i] = max(widths[i], _tw2(row[i]))

    def fmt(row):
        line = ""
        for i in range(len(head)):
            cell = str(row[i] if i < len(row) else "")
            line += cell + " " * (widths[i] - _tw2(cell))
            if i < len(head) - 1:
                line += "  "
        return line.rstrip()

    out = [fmt(head), fmt(["-" * w for w in widths])]
    out += [fmt(r) for r in rows]
    return out


# 公共别名：推送端渲染「任意表头+二维行」的文本回退（图片渲染失败时用），
# 与低吸表/绿转红表同一套对齐口径（2026-09-11）。
align_table = _align_table


def _pk_tech_cells(pk):
    """pk(_screen_meta 明细) → 10 个技术单元格
    [RSI, SAR, MACD, OBV, KDJ, BOLL, 均线粘合, 换手, 量比, VOL]
    （换手需离线K线，实时缺 → —）。

    2026-09-16：技术列从 7 扩 10，新增 KDJ(9,3,3 短线择时) / BOLL(20,2 位置)
    / VOL(当日成交额+缩放量判定)，用户需求。
    """
    rsi = pk.get("rsi")
    rsi_s = ("%d" % int(round(rsi))) if isinstance(rsi, (int, float)) else "—"
    d = pk.get("sar_dir")
    bars = pk.get("sar_bars") or 0
    if d == "UP":
        sar_s = "刚翻红" if pk.get("fresh_up") else ("红↑%d" % bars)
    elif d == "DOWN":
        sar_s = "绿↓%d" % bars
    else:
        sar_s = "—"
    if pk.get("macd_golden"):
        macd_s = "金叉"
    else:
        h = pk.get("macd_hist")
        macd_s = ("红柱" if isinstance(h, (int, float)) and h > 0
                  else ("绿柱" if isinstance(h, (int, float)) and h < 0 else "—"))
    # MACD 单元格顺带点名背离关键点（表格里能一眼看到，无需另加列）
    if pk.get("divergence") == "bottom":
        macd_s += "·底背离"
    elif pk.get("divergence") == "top":
        macd_s += "·顶背离"
    obv = pk.get("obv_up")
    obv_s = "上行" if obv is True else ("下行" if obv is False else "—")
    # KDJ / BOLL / VOL：实时仅当 pk 携带 snaps 时算（与推送端 _publish_candidates 同源）
    snaps = pk.get("snaps") or []
    kdj_s = boll_s = vol_s = ""
    if snaps:
        try:
            from smalltools_path import publish_candidates as _pc  # noqa: F401
        except Exception:
            try:
                import sys as _sys, os as _os
                _p = _os.path.dirname(_os.path.abspath(__file__))
                if _p not in _sys.path:
                    _sys.path.insert(0, _p)
                import publish_candidates as _pc
            except Exception:
                _pc = None
        if _pc:
            try:
                kdj_s = _pc._tech_kdj(snaps)
            except Exception:
                pass
            try:
                boll_s = _pc._tech_boll(snaps)
            except Exception:
                pass
            try:
                vol_s = _pc._tech_vol(snaps, secid=str(pk.get("code") or ""))
            except Exception:
                pass
    tag = str(pk.get("tag") or "")
    sq_s = "粘合" if "粘合" in tag else ("多头" if "多头" in tag else "—")
    vr = pk.get("vol_ratio")
    vr_s = ("%.1f" % vr) if isinstance(vr, (int, float)) else "—"
    return [rsi_s, sar_s, macd_s, obv_s, kdj_s, boll_s, sq_s, "—", vr_s, vol_s]


def _pk_table_row(gname, pk):
    """pk → 文本表行 [名称, 代码, RSI, SAR, MACD, OBV, 均线粘合, 换手, 量比]。"""
    code = str(pk.get("code") or "")
    nm = str(pk.get("name") or code)
    name = ("%s·%s" % (gname, nm)) if gname else nm
    if pk.get("dag_hit"):
        # YaHei 无 U+2713 字形（图片渲染会缺字告警）→ 与推送端统一用 √
        name += "√DAG"
    return [name, code] + _pk_tech_cells(pk)


def _lowbuy_split(seq, max_rows, rejected=None):
    """打分序列 → (keep, fresh_extra, pending)：同股去重、SAR绿转红不占限额。

    2026-09-11 抽出：文本表(_assemble_lowbuy_table) 与推送端候选(low_buy_picks/fresh_up_picks)
    共用同一选取口径，避免两处各写一遍导致口径漂移。
    """
    seq.sort(key=lambda r: -r[0])
    seen, keep, fresh_extra = set(), [], []
    for score, gidx, pk in seq:
        if pk["code"] in seen:
            continue
        seen.add(pk["code"])
        if len(keep) < max_rows:
            keep.append((gidx, pk))
        elif pk.get("fresh_up"):
            fresh_extra.append((gidx, pk))
    pending = []
    for pk in rejected or []:
        if pk["code"] in seen:
            continue
        seen.add(pk["code"])
        pending.append(pk)
    return keep, fresh_extra, pending


# 低吸文本表的列头（_assemble_lowbuy_table 用；推送端改成 16 列公共表后不再用它拼图）
LOWBUY_TABLE_HEAD = ["股票名称", "代码", "RSI", "SAR", "MACD", "OBV",
                     "均线粘合", "换手", "量比"]


def low_buy_picks(hot_themes, etf_flow=None, dag_codes=None, max_rows=5):
    """实时低吸精选 → [(gname, pk), ...]（原始候选，口径与 low_buy_table 完全同源）。

    2026-09-12：推送端把「页1候选表 + 页2低吸表 + 页2绿转红表 + 实仓镜像」统一成同一套
    16 列公共表后再拼一张长图 / 一份 CSV / 一份 XLSX，故这里只返回原始 pk（含 _screen_meta 明细）+
    归属 ETF 短名，行格式化交给推送端（趋势图谱 / 星后形态 / 趋势图 需日K，由 _snaps_live
    提供）。去重与限额口径完全复用 _lowbuy_split → 与 low_buy_table 逐行一致。无数据返回 []。
    """
    col = _lowbuy_collect(hot_themes, etf_flow, dag_codes)
    if col is None:
        return []
    seq, groups, stats_archive, rejected = col
    keep, fresh_extra, _pending = _lowbuy_split(seq, max_rows, rejected)
    single = len(groups) <= 1

    def gname_of(gidx):
        # 2026-09-17：「编码+板块」（如 '512800银行'），与统一表其它段带代码口径一致。
        g = groups[gidx] if 0 <= gidx < len(groups) else None
        if not g:
            return ""
        return "%s%s" % (g.get("code") or "",
                         g.get("theme") or (g.get("name") or "").replace("ETF", ""))

    return [("" if single else gname_of(gi), pk) for gi, pk in (keep + fresh_extra)]


# 「所属ETF」列缓存（覆盖矩阵随季报低频变动，30 分钟足够）
_TAG_MAP_CACHE = {"ts": 0.0, "map": {}}


def etf_tag_map(ttl=1800, max_names=2):
    """{6位代码: '516180风电/159995芯片'}：该票被哪些核心 ETF 持有（行业主题优先、宽基垫底）。

    2026-09-12：统一表格新增「所属ETF」列 —— 主线 DAG / smalltool / ETF 段 / 实仓镜像
    都能一眼看出「这票是被哪只核心 ETF 的重仓带出来的」，便于横向判断 ETF 主线归属。
    2026-09-16：输出从简称（'风电'）改为 '编码+简称'（'516180风电'）——用户要求
    写具体 ETF 编码，能直接看出被哪只 ETF 选中。
    数据源 data/etf_holdings.json（季报级低频），进程内 ttl 缓存；未被覆盖的代码不在
    返回字典里（调用方按 "" 降级为 —）。
    """
    global _TAG_MAP_CACHE
    import time as _t
    if _TAG_MAP_CACHE["map"] and (_t.time() - _TAG_MAP_CACHE["ts"]) < ttl:
        return _TAG_MAP_CACHE["map"]
    hold = load_holdings() or {}
    name_of, theme_of = {}, {}
    for f in (hold.get("funds") or []):
        name_of[f.get("code")] = f.get("name") or ""
        theme_of[f.get("code")] = f.get("theme") or ""
    out = {}
    for code, ent in (hold.get("stocks") or {}).items():
        theme, base = [], []
        for fc in (ent.get("funds") or []):
            nm = (name_of.get(fc) or fc or "").replace("联接", "")
            (base if theme_of.get(fc) == "宽基" else theme).append("%s%s" % (fc, nm.replace("ETF", "")))
        tag = "/".join([n for n in (theme + base) if n][:max_names])
        if tag:
            out[code] = tag
    _TAG_MAP_CACHE = {"ts": _t.time(), "map": out}
    return out


def _assemble_lowbuy_table(seq, groups, stats, max_rows, rejected=None):
    """seq→ 表格行渲染（语义与 _assemble_lowbuy 一致：同股去重、SAR绿转红不占限额、
    SAR红未过企稳/共振只点名列观察，不占表）。"""
    keep, fresh_extra, pending = _lowbuy_split(seq, max_rows, rejected)
    if not keep and not fresh_extra:
        if not pending:
            sar_ok = max(stats.get("cand", 0) - stats.get("sar_dn", 0), 0)
            tail = "；其中绿转红%d只(可留意)" % stats["fresh"] if stats.get("fresh") else ""
            return ["  (今日无符合低吸：观察%d只→SAR绿%d排除、SAR红%d只未过企稳/共振精选%s)"
                    % (stats.get("cand", 0), stats.get("sar_dn", 0), sar_ok, tail)]
        lines = ["  (今日无低吸精选通过；SAR红%d只未过企稳/共振，点名如下，仅观察)" % len(pending)]
        for pk in pending[:max_rows * 2]:
            note = pk.get("note") or ""
            tail = (" | " + note) if note else ""
            lines.append("    🟡 %s(%s) 距60日高%+.1f%% %s%s" % (
                pk["name"], pk["code"], pk.get("pos60") or 0, _pct_txt(pk), tail))
        return lines
    single = len(groups) <= 1

    def gname_of(gidx):
        g = groups[gidx]
        if not g:
            return ""
        return "%s%s" % (g.get("code") or "",
                         g.get("theme") or (g.get("name") or "").replace("ETF", ""))

    rows = [_pk_table_row("" if single else gname_of(gidx), pk) for gidx, pk in keep]
    rows += [_pk_table_row("" if single else gname_of(gidx), pk) for gidx, pk in fresh_extra]
    head = LOWBUY_TABLE_HEAD
    lines = _align_table(head, rows)
    if pending:
        lines.append("  ── SAR红但未过企稳/共振(仅观察勿接飞刀): %s ──" % "、".join(
            "%s(%s)" % (p["name"], p["code"]) for p in pending[:6]))
    lines.append("  ── 口径: 前五重仓→SAR红(绿排除)→企稳/量能/MACD/OBV共振，精选≤%d只%s；"
                 "换手/均线粘合需离线K，实时以 — 占位 ──" % (
                     max_rows, "；SAR刚翻红可超限" if fresh_extra else ""))
    return lines


def summary_json(limit=15):
    """轻量摘要（注入 candidates json 供 App 端展示）：按「被基金覆盖数 n 降序 + 回撤深优先」取 top"""
    hold = load_holdings()
    if not hold:
        return None
    stocks = hold.get("stocks") or {}
    rows = []
    for code, ent in stocks.items():
        rows.append({
            "code": code, "name": ent.get("name"), "n": ent.get("n", 1),
            "funds": ent.get("funds"), "sum_ratio": ent.get("sum_ratio"),
            "pos60": ent.get("pos60"),
            "peg": ent.get("peg"), "growth": ent.get("growth"),
            "ocf": ent.get("ocf"), "cash_sales": ent.get("cash_sales"), "ar_yoy": ent.get("ar_yoy"), "quality": ent.get("quality"),
        })
    rows.sort(key=lambda x: (_qrank(x), x["peg"] if x.get("peg") is not None else 9999, -(x["growth"] if x.get("growth") is not None else -9999), x["pos60"] if x["pos60"] is not None else 0))
    return {
        "updated": hold.get("updated"), "note": hold.get("report_note"),
        "fund_count": len(hold.get("funds") or []), "stock_count": len(stocks),
        "top": rows[:limit],
    }


# ══════════════════════════════════════════
# ETF 在线自动发现 / 按需增量补充（2026-12-28）
# ══════════════════════════════════════════

SUGGEST_API = "https://fundsuggest.eastmoney.com/FundSearch/api/FundSearchAPI.ashx"
ETF_PREFIXES = ("51", "56", "58", "15")
APK_ASSET = os.path.join(DATA_DIR, "..", "app", "src", "main", "assets", "data", "etf_holdings.json")


def search_etf_codes(keyword, limit=30):
    """东财基金搜索建议 → [(ETF代码, 名称)]，按代码或主题关键词自动发现新 ETF。"""
    kw = str(keyword or "").strip()
    if not kw:
        return []
    try:
        r = requests.get(SUGGEST_API, params={"m": 1, "key": kw},
                         headers=HEADERS, timeout=10, proxies=PROXIES)
        ds = (r.json() or {}).get("Datas") or []
    except Exception:  # noqa: BLE001
        return []
    out, seen = [], set()
    for d in ds:
        code = _norm6(d.get("CODE") or "")
        name = str(d.get("NAME") or "")
        if not code.startswith(ETF_PREFIXES) or "ETF" not in name.upper() or code in seen:
            continue
        seen.add(code)
        out.append((code, name))
        if len(out) >= limit:
            break
    return out


def _theme_of(code, name=""):
    for kws, lst in THEME_RULES:
        if any(code == c for c, _ in lst):
            return kws[0]
    if any(code == c for c, _ in BASE_FUNDS):
        return "宽基"
    for kws, _ in THEME_RULES:
        if any(k and k in name for k in kws):
            return kws[0]
    return ""


def _save_doc(doc):
    with open(OUT_FILE, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    # 同步 APK 资产（双端同口径）
    try:
        apk = os.path.normpath(APK_ASSET)
        if os.path.isdir(os.path.dirname(apk)):
            with open(apk, "w", encoding="utf-8") as f:
                json.dump(doc, f, ensure_ascii=False, indent=1)
    except Exception:  # noqa: BLE001
        pass


def add_etf(code, name="", save=True):
    """按 ETF 代码在线拉前十大重仓并增量并入 etf_holdings.json（PC + APK）。"""
    code = _norm6(code)
    if not code.startswith(ETF_PREFIXES):
        return None
    try:
        top = fetch_holdings(code)
    except Exception:  # noqa: BLE001
        return None
    if not top:
        return None
    if not name:
        hits = search_etf_codes(code)
        name = next((n for c, n in hits if c == code), code)
    doc = load_holdings() if os.path.isfile(OUT_FILE) else {"funds": [], "stocks": {}}
    funds = [f for f in (doc.get("funds") or []) if str(f.get("code")) != code]
    funds.append({"code": code, "name": name, "theme": _theme_of(code, name), "top": top})
    stocks = doc.get("stocks") or {}
    for s in top:
        sc = s["code"]
        ent = stocks.setdefault(sc, {"name": s["name"], "funds": [], "sum_ratio": 0.0})
        if code not in ent["funds"]:
            ent["funds"].append(code)
            ent["sum_ratio"] = round(float(ent.get("sum_ratio") or 0) + float(s.get("ratio") or 0), 1)
    for ent in stocks.values():
        ent["n"] = len(ent["funds"])
    doc.update({"updated": _dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
                "report_note": "前十大重仓为最新定期披露(季报级)口径，fundmob F10",
                "funds": funds, "stocks": stocks})
    if save:
        _save_doc(doc)
    return {"code": code, "name": name, "top": top, "funds": len(funds), "stocks": len(stocks)}


def ensure_etf_query(q, max_add=3):
    """搜索词 → 自动发现并补充缺失 ETF；返回本次新增的 [基金字典]。"""
    q = str(q or "").strip()
    if not q:
        return []
    doc = load_holdings() if os.path.isfile(OUT_FILE) else {"funds": [], "stocks": {}}
    known = {str(f.get("code")) for f in (doc.get("funds") or [])}
    hits = search_etf_codes(q)
    if q.isdigit() and _norm6(q) not in known and not hits:
        hits = [(_norm6(q), _norm6(q))]
    added = []
    for code, name in hits:
        if code in known:
            continue
        r = add_etf(code, name)
        if r:
            added.append(r)
            known.add(code)
            if len(added) >= max_add:
                break
    return added


# ══════════════════════════════════════════
# CLI
# ══════════════════════════════════════════

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-kline", action="store_true", help="仅刷新重仓(跳过60日位置)")
    ap.add_argument("--low-buy", type=str, default="", help="读缓存+实时行情输出低吸观察, 如 '半导体,券商'")
    ap.add_argument("--add", type=str, default="", help="自动发现并补充 ETF（代码或主题关键词，如 588170 / 科创半导体）")
    args = ap.parse_args()
    if args.add:
        added = ensure_etf_query(args.add)
        print("自动发现 ETF「%s」→ 新增 %d 只" % (args.add, len(added)))
        for r in added:
            print("  %s %s 重仓 %d 只（总计 %d 基金 / %d 股票）"
                  % (r["code"], r["name"], len(r["top"]), r["funds"], r["stocks"]))
        return 0
    if args.low_buy:
        themes = [x.strip() for x in args.low_buy.split(",") if x.strip()]
        lines = low_buy_lines(themes, etf_flow=None)
        print("🎯 低吸观察（热门: %s）" % "、".join(themes))
        print("\n".join(lines) if lines else "  (无命中或无缓存数据，先跑 python etf_holdings.py 更新)")
        return 0
    print("更新核心 ETF 重仓池...")
    update(with_kline=not args.no_kline)
    return 0


if __name__ == "__main__":
    sys.exit(main())
