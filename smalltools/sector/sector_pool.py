# -*- coding: utf-8 -*-
"""板块池构建（PC 主算，2026-12-09）。

与 APK `HotSectorStockPool.buildBySector` **同口径**（规则表/阈值须同步改两处）：
  · 传统周期/价值板块（煤炭/钢铁/房地产/银行…）→ 龙头 + 弹性 1~3 只（≤4）
  · 冷门板块（成分当日成交额合计 < 20 亿）→ 只取龙头 1 只
  · 暴涨后暴跌（成长板块近 20 日等权 ≤ -8%）→ 龙头 + 弹性 ≤4
  · 其余（热门成长）→ 3 大 + 3 中 + 3 小

数据：`data/market_data.db` 的 kline（secid/date/close/volume/turnover）
     + `data/_board_members.json`（496 板块成分）
     + `data/_code_names.json`（裸码→名称，ST 过滤用）
市值：kline 无 market_cap → 用 **成交额/换手率** 作代理（与 APK 端实测一致：
      中国神华 ~8387 亿、工商银行 ~23592 亿、茅台 ~19247 亿），缺失按股价 30/10 元兜底。

产物 `data/sector_pool.json` → push_bundle 下发 APK（`sector_pool` 顶层字段）；
APK 优先消费，文件缺失才用本地 Kotlin 现算。

用法：
    python -m smalltools.sector.sector_pool --asof 2026-12-08
    python -m smalltools.sector.sector_pool            # 默认最新交易日
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import sqlite3
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DB = os.path.join(ROOT, "data", "market_data.db")
BM = os.path.join(ROOT, "data", "_board_members.json")
NAMES = os.path.join(ROOT, "data", "_code_names.json")
OUT = os.path.join(ROOT, "data", "sector_pool.json")

# ── 与 Kotlin `HotSectorStockPool` 的 TRADITIONAL_KEYWORDS 一字不差 ──────────
TRADITIONAL = [
    "煤炭", "焦煤", "动力煤", "煤化工",
    "钢铁", "长材", "板材", "特钢", "冶钢辅料", "普钢",
    "房地产", "地产", "物业管理", "园区", "房屋建设", "基础建设", "专业工程",
    "装修装饰", "园林工程", "钢结构", "化学工程", "工程咨询", "建筑",
    "水泥", "玻璃", "玻纤", "管材", "耐火", "瓷砖", "其他建材",
    "银行", "保险", "证券", "信托", "资产管理", "金融控股", "多元金融",
    "石油", "油气", "炼化", "油品", "石化",
    "黄金", "铜", "铝", "铅锌", "钴", "稀土", "小金属", "工业金属",
    "电力", "火电", "水电", "核电", "燃气", "水务", "热力", "环保",
    "固废", "大气治理", "电能综合",
    "铁路", "公路", "港口", "机场", "航运", "物流", "公交", "高速公路",
    "化工", "氯碱", "纯碱", "氮肥", "磷肥", "钾肥", "复合肥", "农药",
    "涂料", "钛白粉", "炭黑", "橡胶", "塑料", "氟化工", "磷化工",
    "纺织", "服装", "家纺", "印染", "棉纺", "造纸", "包装", "印刷",
    "种植", "养殖", "饲料", "渔业", "农业", "粮油", "果蔬", "肉制品",
    "白酒", "啤酒", "乳品", "食品", "调味", "餐饮", "熟食",
    "家电", "白电", "厨电", "小家电", "冰洗", "厨卫",
    "汽车", "商用车", "载客车",
    "机床", "工程机械", "通用设备", "楼宇设备", "印刷包装机械",
    "贸易", "百货", "超市", "商业", "专业连锁", "旅游", "酒店", "景区",
    "教育", "人力资源", "会展",
]
# 与 Kotlin GROWTH_KEYWORDS 一字不差（优先级高于传统表）
GROWTH = [
    "药", "医疗", "疫苗", "CXO", "创新", "半导体", "集成电路", "芯片",
    "光伏", "风电", "储能", "锂", "电池", "新能源", "氢", "燃料电池",
    "军工", "航天", "航空", "计算机", "软件", "通信设备", "电子", "元件",
    "传媒", "游戏", "影视", "数字", "机器人", "算力", "低空", "卫星",
    "数据", "云", "人工智能", "信创", "生物", "基因", "美容", "化妆",
]
BIG_CAP = 200e8        # >200 亿=大
MID_CAP = 50e8         # 50~200 亿=中
TRAD_MAX = 4           # 传统/暴涨后暴跌板块上限（龙头 1 + 弹性 ≤3）
TRAD_MIN_CAP = 30e8    # 弹性票市值下限
TRAD_MIN_AMT = 0.5e8   # 弹性票成交额下限
COLD_AMT = 20e8        # 冷门板块：成分当日成交额合计 < 20 亿
CRASH_RET20 = -0.08    # 暴涨后暴跌：近 20 日等权 ≤ -8%
PER_SIZE = 3           # 热门板块：每档 3 只


def is_traditional(name: str) -> bool:
    if any(g in name for g in GROWTH):
        return False
    return any(t in name for t in TRADITIONAL)


def _norm(code: str) -> str:
    c = str(code or "").strip().lower()
    if len(c) > 6:
        return c
    if c.startswith("6"):
        return "sh" + c
    if c.startswith(("0", "2", "3")):
        return "sz" + c
    return c


def load_market(asof: str | None):
    if not os.path.isfile(DB):
        raise SystemExit("缺少行情库 data/market_data.db")
    conn = sqlite3.connect(DB)
    d0 = asof or conn.execute("select max(date) from kline").fetchone()[0]
    rows = conn.execute(
        "select secid, date, close, high, low, volume, turnover, name "
        "from kline where date <= ? order by secid, date", (d0,)
    ).fetchall()
    bars = defaultdict(list)
    for secid, date, close, high, low, vol, tr, name in rows:
        codes = _norm(secid)
        bars[codes].append((date, close or 0.0, high or 0.0, low or 0.0, vol or 0.0, tr or 0.0, name or ""))
    conn.close()

    names = {}
    try:
        names = json.load(open(NAMES, encoding="utf-8"))
    except (OSError, ValueError):
        pass

    latest = {}
    for code, lst in bars.items():
        d, close, high, low, vol, tr, name = lst[-1]
        if d != d0 or close <= 0 or vol <= 0:
            continue
        amt = close * vol * 100.0            # volume 手 → 股；成交额(元)
        mc = (amt / (tr / 100.0)) if tr > 0 else 0.0   # 成交额/换手率 ≈ 流通市值
        nm = names.get(code[-6:], name) or name or ""
        latest[code] = dict(code=code, name=nm, close=close, amt=amt, mc=mc,
                            bars=[(b[1], b[2], b[3]) for b in lst[-21:]])
    return d0, latest


def build_doc(asof: str | None = None, hot_mode: str = "keep", out: str = OUT):
    """构建并写盘，返回 doc（供 CLI 与 [ensure] 复用）。"""
    try:
        bm = json.load(open(BM, encoding="utf-8"))
    except (OSError, ValueError):
        raise SystemExit("缺少板块成分 data/_board_members.json")

    d0, latest = load_market(asof)
    sectors = {}
    stats = defaultdict(int)
    pool = set()

    for sector, codes in bm.items():
        cand = [latest[c] for c in (_norm(x) for x in codes) if c in latest]
        cand = [x for x in cand if x["close"] >= 1.0
                and "ST" not in x["name"].upper() and "退" not in x["name"]]
        if not cand:
            continue
        amt_sum = sum(x["amt"] for x in cand)
        lead = max(cand, key=lambda x: x["amt"])

        def flex(n):
            """与 Kotlin `leadPlusFlex()` 同口径：成交额前 10 里按**近 20 日振幅**降序取 n 只。

            2026-12-09 修双端不一致：此前按成交额取前 n，Kotlin 按振幅，两端弹性票会不同。
            """
            rest = [x for x in cand if x["code"] != lead["code"]
                    and x["amt"] >= TRAD_MIN_AMT
                    and (x["mc"] <= 0 or x["mc"] >= TRAD_MIN_CAP)]
            top10 = sorted(rest, key=lambda x: -x["amt"])[:10]

            def amp20(x):
                vals = [(h - l) / c for (c, h, l) in x["bars"][-20:] if c > 0 and h > 0 and l > 0]
                return sum(vals) / len(vals) if vals else 0.0

            return sorted(top10, key=lambda x: -amp20(x))[:n]

        if is_traditional(sector):
            mode = "传统"
            picked = [lead] + flex(TRAD_MAX - 1)
        elif amt_sum < COLD_AMT:
            mode = "冷门"
            picked = [lead]
        else:
            top6 = sorted(cand, key=lambda x: -x["amt"])[:6]
            rets = []
            for x in top6:
                b = x["bars"]
                if len(b) >= 21 and b[0][0] > 0 and b[-1][0] > 0:
                    rets.append(b[-1][0] / b[0][0] - 1)
            ret20 = sum(rets) / len(rets) if rets else 0.0
            if ret20 <= CRASH_RET20:
                mode = "暴涨后暴跌"
                picked = [lead] + flex(TRAD_MAX - 1)
            else:
                mode = "热门"
                if hot_mode == "lead1":
                    picked = [lead]
                elif hot_mode == "lead4":
                    picked = [lead] + flex(3)
                else:
                    groups = ([], [], [])
                    for x in cand:
                        mc = x["mc"]
                        if mc > 0:
                            b = 0 if mc >= BIG_CAP else (1 if mc >= MID_CAP else 2)
                        else:
                            b = 0 if x["close"] >= 30 else (1 if x["close"] >= 10 else 2)
                        groups[b].append(x)
                    picked = [x for g in groups for x in sorted(g, key=lambda y: -y["amt"])[:PER_SIZE]]
        codes_out = [x["code"] for x in picked]
        if not codes_out:
            continue
        sectors[sector] = {"m": mode, "c": codes_out}
        stats[mode] += 1
        pool.update(codes_out)

    doc = {
        "asof": d0,
        "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "source": "pc_sector_pool",
        "hot_mode": hot_mode,
        "count": len(pool),
        "sector_count": len(sectors),
        "stats": dict(stats),
        "sectors": sectors,
        "rules": {
            "traditional_max": TRAD_MAX, "cold_amt": COLD_AMT, "crash_ret20": CRASH_RET20,
            "big_cap": BIG_CAP, "mid_cap": MID_CAP, "per_size": PER_SIZE,
        },
    }
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, separators=(",", ":"))
    print("板块池 %s：%d 个板块 / %d 只（%s）→ %s" % (
        d0, len(sectors), len(pool), dict(stats), out))
    return doc


def _latest_date() -> str:
    try:
        conn = sqlite3.connect(DB)
        d = conn.execute("select max(date) from kline").fetchone()[0]
        conn.close()
        return str(d or "")
    except Exception:
        return ""


def ensure(asof: str | None = None, hot_mode: str = "keep", out: str = OUT) -> dict:
    """每日一次：`sector_pool.json` 的 asof 已是目标交易日则直接复用，否则重算。

    push_bundle.build() 每轮都会调用 → 已新鲜时零成本（只读一次 JSON）。
    """
    target = asof or _latest_date()
    try:
        if os.path.isfile(out):
            d = json.load(open(out, encoding="utf-8"))
            if str(d.get("asof") or "") == target and d.get("hot_mode") == hot_mode:
                return d
    except (OSError, ValueError):
        pass
    return build_doc(asof=target, hot_mode=hot_mode, out=out)


def main():
    ap = argparse.ArgumentParser(description="板块池构建（传统≤4 / 冷门1 / 暴涨后暴跌≤4 / 热门9）")
    ap.add_argument("--asof", default=None, help="截止交易日 YYYY-MM-DD（默认最新）")
    ap.add_argument("--out", default=OUT)
    # 2026-12-09 用户提问「AI 热门 3大3中3小 会不会太多」：先支持 --hot-mode 做 A/B，
    # 默认 keep=9（热门是主要出票来源，只留龙头会漏弹性票）。
    ap.add_argument("--hot-mode", default="keep", choices=["keep", "lead4", "lead1"],
                    help="热门板块取样：keep=3大3中3小(默认) / lead4=龙头+3 / lead1=只龙头")
    a = ap.parse_args()

    doc = build_doc(asof=a.asof, hot_mode=a.hot_mode, out=a.out)
    return doc


if __name__ == "__main__":
    main()
