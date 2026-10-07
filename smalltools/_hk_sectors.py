# -*- coding: utf-8 -*-
"""港股各板块涨跌 -> A股影响（2026-10-07 新增）。

背景：此前盘前情报只参考美股 + 韩国股市，**漏了港股**。港股与 A股同源
（南向资金、中概回归、大量 AH 同标的），对 A股板块的日内指示性通常强于美股。

数据源：腾讯 qt.gtimg.cn/q=hkXXXXX（批量，需 Referer）。
不用东财（本机 push2delay 实测 ConnectionError），也不用恒生行业指数
（新浪 int_hstech 返回空、东财不可达），故改用**各板块港股权重股**聚合代表板块。

口径：板块涨跌幅 = 该组权重股当日涨跌幅的**等权均值**（避免单一巨头主导）。

对外：
  hk_sector_snapshot() -> {板块名: {pct, count, names}}   带 ttl 缓存
  hk_boost(sector, name)  -> (delta, reason)   选股/情报用（板块联动加分）
  hk_t_adjust(signal_type, sector, name) -> (delta, reason)  做T用
"""
import os
import time

HERE = os.path.dirname(os.path.abspath(__file__))
_HEADERS = {"Referer": "https://finance.sina.com.cn", "User-Agent": "Mozilla/5.0"}

# (港股板块名, 权重股代码, 对应 A股板块关键词)
HK_SECTORS = (
    ("科技互联网", ("00700", "09988", "03690", "01810", "09618", "01024", "09888", "09999"),
     ("半导体", "消费电子", "AI算力", "传媒", "软件服务", "计算机", "通信服务", "电子")),
    ("半导体", ("00981", "01347"),
     ("半导体", "芯片", "电子", "元件")),
    ("金融", ("00005", "01299", "02388", "03968", "02318", "00939", "01398"),
     ("银行", "保险", "券商", "非银金融", "多元金融")),
    ("汽车", ("01211", "02015", "09868", "09866", "00175"),
     ("汽车整车", "汽车零部件", "锂电", "新能源车", "电池")),
    ("医药", ("01093", "01177", "02269", "01801"),
     ("医药生物", "创新药", "化学制药", "医疗器械", "中药")),
    ("能源资源", ("00857", "00883", "01088", "02899", "03993"),
     ("石油", "煤炭", "有色金属", "贵金属", "小金属", "能源金属", "工业金属")),
    ("消费", ("09633", "06862", "02020", "02331", "00291"),
     ("食品饮料", "商贸零售", "纺织服装", "家用电器", "社会服务")),
    ("地产", ("01109", "00960", "00688"),
     ("房地产", "建筑材料", "建筑装饰")),
    ("电讯公用", ("00941", "00728", "00762", "00002"),
     ("通信服务", "公用事业", "电力", "运营商")),
)

_S = {}
_TS = 0.0


def _fetch(codes):
    """腾讯港股批量行情 -> {code: {name, price, pct}}。"""
    if not codes:
        return {}
    try:
        import requests
        url = "https://qt.gtimg.cn/q=" + ",".join("hk" + c for c in codes)
        r = requests.get(url, headers=_HEADERS, timeout=12)
        r.encoding = "gbk"
        txt = r.text or ""
    except Exception:
        return {}
    out = {}
    for line in txt.split(";"):
        line = line.strip()
        if "=" not in line:
            continue
        rest = line.partition("=")[2].strip().strip(chr(34))
        if "~" not in rest:
            continue
        fs = rest.split("~")
        if len(fs) < 6:
            continue
        code, name = fs[2], fs[1]
        try:
            price = float(fs[3])
            prev = float(fs[4])
        except Exception:
            continue
        if not code:
            continue
        out[code] = {"name": name, "price": price,
                     "pct": (price - prev) / prev * 100.0 if prev else 0.0}
    return out


def hk_sector_snapshot(ttl=600):
    """{板块名: {pct, count, names}}；失败返回 {}（调用方按无信号处理）。"""
    global _S, _TS
    try:
        if _S and (time.time() - _TS) < ttl:
            return _S
    except Exception:
        pass
    codes = []
    for _n, cs, _a in HK_SECTORS:
        codes.extend(cs)
    q = _fetch(codes)
    if not q:
        return _S or {}
    out = {}
    for name, cs, _amap in HK_SECTORS:
        hits = [(c, q[c]) for c in cs if c in q]
        if not hits:
            continue
        avg = sum(v["pct"] for _c, v in hits) / float(len(hits))
        out[name] = {"pct": round(avg, 2), "count": len(hits),
                     "names": [v["name"] for _c, v in hits]}
    if out:
        _S = out
        _TS = time.time()
    return _S or {}


def _matched(sector=None, name=None, snap=None):
    text = str(sector or "") + " " + str(name or "")
    if not text.strip():
        return []
    exact = [(n, snap[n]) for n, _c, _a in HK_SECTORS if n in snap and n in text]
    if exact:
        return exact
    res = []
    for hkname, _cs, amap in HK_SECTORS:
        if hkname not in snap:
            continue
        if any(a in text for a in amap):
            res.append((hkname, snap[hkname]))
    return res


def hk_boost(sector=None, name=None, snap=None, thr_small=0.8, thr_mid=2.0, thr_big=4.0):
    """选股/情报用：返回 (delta, reason)。港股对应板块涨 -> A股同板块加分。"""
    snap = snap or hk_sector_snapshot()
    if not snap:
        return (0, "")
    ms = _matched(sector, name, snap)
    if not ms:
        return (0, "")
    avg = sum(x["pct"] for _n, x in ms) / float(len(ms))
    names = "/".join(n for n, _x in ms)
    reason = "港股" + names + "均" + format(avg, "+.2f") + chr(37)
    a = abs(avg)
    if a < thr_small:
        return (0, reason + "(波动小，不计)")
    d = 3 if a < thr_mid else (6 if a < thr_big else 8)
    return (d if avg > 0 else -d, reason)


def hk_t_adjust(signal_type, sector=None, name=None, snap=None):
    """做T用：正T(先买后卖)希望港股板块涨；反T(先卖后买)希望跌。"""
    d, reason = hk_boost(sector, name, snap)
    if not d or not reason:
        return (0, reason)
    if signal_type == "T_BUY":
        return (d, reason)
    if signal_type == "RT_SELL":
        return (-d, reason)
    return (0, reason)


def render_lines(snap=None, top=8):
    """情报展示用文本行。"""
    snap = snap or hk_sector_snapshot()
    if not snap:
        return []
    items = sorted(snap.items(), key=lambda kv: -abs(kv[1]["pct"]))[:top]
    out = ["\u6e2f\u80a1\u677f\u5757\u6da8\u8dcc\u2192 A\u80a1映射\uff1a"]
    for name, d in items:
        mark = "\U0001f534" if d["pct"] > 0 else "\U0001f7e2"
        out.append("  " + mark + " " + name + " " + format(d["pct"], "+.2f") + chr(37)
                   + "(" + str(d["count"]) + "\u53ea)")
    return out


def main():
    import sys
    sys.path.insert(0, HERE)
    snap = hk_sector_snapshot()
    for ln in render_lines(snap):
        print(ln)
    print()
    for sec in ("银行", "半导体", "煤炭", "医药"):
        print(" ", sec, "->", hk_boost(sec))


if __name__ == "__main__":
    main()
