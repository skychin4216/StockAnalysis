# -*- coding: utf-8 -*-
"""商品链：期货价格 / 库存线索 -> A股板块（2026-10-07 建，同日按用户《期货和库存》清单修订）。

核心规则（来自 docs/选股思路/04_板块专题/期货与库存联动.md）：
  ✅ 资源开采企业（卖方）：期货涨价 = 利好
  ⚠️ 下游加工企业（买方）：期货涨价 = 利空（成本抬升，挤压利润，跷跷板）
     典型：钢铁厂买铁矿石/焦煤、轮胎厂买橡胶、塑料厂买 PP、养殖买豆粕玉米、火电买动力煤
  库存：去库 + 期货涨价 = 最强共振（适合低吸）；累库 + 期货上涨 = 预期炒作，持续性差
  联动强度：有色金属 > 贵金属 > 黑色系 > 能源化工 > 农产品
  不看期货的板块：半导体 / AI / 计算机 / 传媒 / 医药 / 白酒 / 家电 / 银行券商

数据源：
  期货实时  smalltools/_macro_futures.futures_snapshot()（新浪国内期货主连，ttl 300s）
  库存线索  smalltools/data/_macro_topics.json（人工维护：主题 -> evidence / 日期 / A股映射）

设计原则：
  - 拿不到行情返回 0（静默降级），绝不阻塞选股/做T主流程；
  - 只做加减分、不做硬否决；
  - 正T(先买后卖)希望利好方向、反T(先卖后买)相反。
"""
import os

HERE = os.path.dirname(os.path.abspath(__file__))
P = chr(37)

# (板块/行业关键词, ((期货品种, 方向), ...))
# 方向 1  = 同向：企业是**卖方**，期货涨价利好（矿企/煤企/冶炼/种植）
# 方向 -1 = 反向：企业是**买方**，原料涨价利空成本（钢厂/轮胎/塑料/养殖/火电）
# 匹配按顺序，先命中先加入；越具体的关键词放前面。
_CHAIN = (
    (("煤炭", "焦煤", "动力煤", "焦炭", "煤化工"),
     (("ZC0", 1), ("JM0", 1), ("J0", 1))),
    (("铜", "铜业", "铜箔"), (("CU0", 1),)),
    (("铝", "铝业", "电解铝"), (("AL0", 1),)),
    (("锌",), (("ZN0", 1),)),
    (("镍",), (("NI0", 1),)),
    (("锡",), (("SN0", 1),)),
    (("工业硅", "有机硅", "硅料"), (("SI0", 1),)),
    (("黄金", "金矿", "贵金属"), (("AU0", 1),)),
    (("白银", "银业"), (("AG0", 1),)),
    (("铁矿石", "铁矿"), (("I0", 1),)),
    # 钢铁：卖螺纹/热卷同向，买铁矿石/焦煤/焦炭反向（经典跷跷板）
    (("钢铁", "特钢", "普钢", "钢厂"),
     (("RB0", 1), ("HC0", 1), ("I0", -1), ("JM0", -1), ("J0", -1))),
    (("石油", "油气", "原油", "石化", "炼化"),
     (("SC0", 1), ("FU0", 1), ("BU0", 1))),
    (("纯碱", "玻璃"), (("SA0", 1), ("FG0", 1))),
    (("多晶硅", "光伏"), (("PS0", 1),)),
    (("尿素", "氮肥"), (("UR0", 1),)),
    (("化肥", "磷化工", "农药化肥"), (("UR0", 1), ("MA0", -1))),
    (("化工", "化纤", "涤纶", "氯碱"),
     (("TA0", 1), ("EG0", 1), ("MA0", 1), ("PP0", 1), ("L0", 1), ("V0", 1))),
    # 下游加工：买原料，反向
    (("轮胎", "橡胶制品"), (("RU0", -1),)),
    (("橡胶",), (("RU0", 1),)),
    (("塑料加工", "包装印刷"), (("PP0", -1), ("L0", -1))),
    (("糖", "制糖"), (("SR0", 1),)),
    (("棉花", "纺织"), (("CF0", 1),)),
    (("油脂", "棕榈", "食用油"), (("P0", 1), ("OI0", 1), ("Y0", 1))),
    (("饲料", "养殖", "猪", "牧原"), (("M0", -1), ("C0", -1), ("A0", -1))),
    (("种业", "种植", "农牧"), (("C0", 1), ("A0", 1))),
    (("生猪",), (("LH0", 1),)),
    (("火电", "电力", "公用事业"), (("ZC0", -1),)),
    (("风电", "电力设备", "电网"), (("CU0", -1), ("RB0", -1), ("AL0", -1))),
    (("锂", "电池", "锂电"), (("NI0", 1), ("CU0", -1))),
    (("汽车", "整车", "零部件"), (("RB0", -1), ("AL0", -1), ("CU0", -1))),
    (("房地产", "建材", "水泥", "基建"), (("RB0", 1), ("I0", 1))),
)


def chain_pairs(sector=None, name=None):
    """返回 [((品种, 方向))]，已去重、保持 _CHAIN 顺序。"""
    text = str(sector or "") + " " + str(name or "")
    if not text.strip():
        return []
    out = []
    for keys, pairs in _CHAIN:
        if not any(k in text for k in keys):
            continue
        for p in pairs:
            if p not in out:
                out.append(p)
    return out


def chain_syms(sector=None, name=None):
    return [s for s, _d in chain_pairs(sector, name)]


def _snapshot():
    try:
        import _macro_futures as mf
        return mf.futures_snapshot() or {}
    except Exception:
        return {}


def chain_boost(sector=None, name=None, snap=None):
    """返回 (score_pct, reason)。

    score_pct = 相关期货涨跌幅按**方向加权**后的均值（正=利好、负=利空）。
    无匹配品种或无行情返回 (0.0, "")。
    """
    pairs = chain_pairs(sector, name)
    if not pairs:
        return (0.0, "")
    snap = snap if snap is not None else _snapshot()
    if not snap:
        return (0.0, "")
    hits = []
    for sym, d in pairs:
        it = snap.get(sym)
        if not it or it.get("pct") is None:
            continue
        hits.append((sym, it, d))
    if not hits:
        return (0.0, "")
    avg = sum(float(v["pct"]) * d for _s, v, d in hits) / float(len(hits))
    parts = []
    for _s, v, d in hits:
        nm = str(v.get("name") or _s)
        mark = "+" if float(v["pct"]) >= 0 else ""
        parts.append(nm + mark + format(float(v["pct"]), ".2f") + P
                     + ("(同向)" if d > 0 else "(反向)"))
    reason = "商品链" + "/".join(parts)
    return (avg, reason)


def t_adjust(signal_type, sector=None, name=None, snap=None,
             thr_small=0.8, thr_mid=2.0, thr_big=4.0):
    """做T合成用的商品链加减分。返回 (delta, reason)。

    signal_type: T_BUY(正T，先买后卖) / RT_SELL(反T，先卖后买)
    正T：利好方向(score_pct>0) -> 加分；反T相反。
    """
    avg, reason = chain_boost(sector, name, snap)
    if not reason:
        return (0, "")
    a = abs(avg)
    if a < thr_small:
        return (0, reason + "(波动小，不计)")
    d = 3 if a < thr_mid else (6 if a < thr_big else 8)
    if signal_type == "T_BUY":
        return (d if avg > 0 else -d, reason)
    if signal_type == "RT_SELL":
        return (d if avg < 0 else -d, reason)
    return (0, reason)


def inventory_hint(sector=None, name=None):
    """库存 / 消息面线索（人工维护的 _macro_topics.json），返回文本；无则空串。"""
    syms = chain_syms(sector, name)
    if not syms:
        return ""
    try:
        import _macro_futures as mf
        topics = mf._load_topics() or []
    except Exception:
        return ""
    out = []
    for t in topics:
        fs = [str(x) for x in (t.get("futures") or [])]
        if not any(x in syms for x in fs):
            continue
        ev = str(t.get("evidence") or "").strip()
        if ev:
            out.append(str(t.get("theme") or "") + ": " + ev)
    return "；".join(out[:2])


def main():
    import sys
    sys.path.insert(0, HERE)
    snap = _snapshot()
    print("期货品种数", len(snap))
    for sec in ("煤炭", "铜", "镍", "钢铁", "轮胎", "养殖", "火电", "化工"):
        avg, reason = chain_boost(sec, None, snap)
        print(" ", sec, "->", format(avg, "+.2f"), reason)
        print("    库存:", inventory_hint(sec) or "无")


if __name__ == "__main__":
    main()
