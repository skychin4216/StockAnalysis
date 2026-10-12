# -*- coding: utf-8 -*-
"""
_index_track.py —— 大盘五指数起点归一化跟踪 + 偏离度 + 选股/做T/解套指导
（2026-10-12 用户需求：把更多精力放在大盘研究；国家队托底后低位买入者砸盘 → 做T反T 失效）

目标指数（用户指定）：
    上证指数  sh000001  （kline_store 全历史 ✅）
    中证A500  sh000510  （本地暂无，数据齐后自动纳入）
    科创50    sh000688  （kline_store 自2019 ✅）
    创业板    sz399006  （kline_store 全历史 ✅）
    沪深300   sh000300  （本地暂无，数据齐后自动纳入）

算法：
    1) 各指数取窗口内日K，按「共同交易日」对齐，起点归一化：norm = close/close[0] - 1。
    2) 偏离度 = 各指数 norm - 上证 norm（正=跑赢上证/权重，负=跑输）。
    3) 风格信号：
         tech_dev  = (科创50偏离 + 创业板偏离) / 2   → 科技/小盘 相对权重
         broad_dev = (沪深300偏离 + 中证A500偏离) / 2 → 全市场 相对上证
       tech_dev > +0.10 → REDUCE 科技（超买）；< -0.08 → ADD 科技（超卖）；否则 NEUTRAL。
    4) 情绪代理：上证近20日收益 + 振幅 + tech_dev（存量资金博弈强度，正值越大=小盘越弱=托底虚高）。
    5) 指导：根据 tech_dev / broad_dev / 上证趋势 给 选股 / 做T / 解套 三段定性建议，
       直接回应「国家队托底→低点买入者砸盘→反T难拉」的盘面。

输出：
    data/_index_track.json  （供守护推送 / APK 大盘偏离卡片读取）
    data/review_tables/index_track_归一化.png  （五指数起点归一化折线图，matplotlib）
CLI：python smalltools/_index_track.py [--win 120] [--no-chart]
"""
import sys, os, json, argparse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from datetime import datetime

# 目标指数（code -> 名称）；顺序即折线图图例顺序
TARGET = [
    ("sh000001", "上证指数"),
    ("sh000510", "中证A500"),
    ("sh000688", "科创50"),
    ("sz399006", "创业板"),
    ("sh000300", "沪深300"),
]
THRESH_HOT = 0.10   # tech_dev 超买阈值（相对上证 +10%）
THRESH_COLD = -0.08  # tech_dev 超卖阈值


def _load_series(code):
    """返回 (dates, closes) 列表；缺失返回 None。优先 kline_store，其次 _index_market.json。"""
    try:
        from _kline_store import load_store
        store = load_store()
        node = store.get(code)
        if node and node.get("snaps"):
            snaps = node["snaps"]
            ds = [s.get("date") for s in snaps]
            cs = [float(s.get("close") or 0) for s in snaps]
            if len(cs) >= 20 and all(c > 0 for c in cs[-20:]):
                return ds, cs
    except Exception:
        pass
    # 兜底：data/_index_market.json（若后续补齐）
    try:
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "_index_market.json")
        if os.path.exists(p):
            d = json.load(open(p, encoding="utf-8"))
            if isinstance(d, dict) and code in d:
                arr = d[code]
                return [r[0] for r in arr], [float(r[1]) for r in arr]
    except Exception:
        pass
    return None


def track(win=120, make_chart=True):
    raw = {}
    for code, name in TARGET:
        s = _load_series(code)
        if s and len(s[0]) >= win:
            dates, closes = s[0][-win:], s[1][-win:]
            raw[code] = {"name": name, "dates": dates, "closes": closes}
    if not raw:
        print("⚠️ 无可用指数数据（kline_store 至少需上证/科创50/创业板）")
        return None
    # 共同交易日对齐
    common = set(raw[list(raw.keys())[0]]["dates"])
    for v in raw.values():
        common &= set(v["dates"])
    common = sorted(common)
    if len(common) < 10:
        print("⚠️ 共同交易日不足，无法对齐")
        return None
    # 归一化
    norm = {}
    last = {}
    for code, v in raw.items():
        dm = {d: c for d, c in zip(v["dates"], v["closes"])}
        c0 = dm[common[0]]
        series = [(dm[d] / c0 - 1.0) for d in common]
        norm[code] = series
        last[code] = series[-1]
    sh = norm.get("sh000001")
    def dev(code):
        return (norm[code][-1] - sh[-1]) if (code in norm and sh) else None
    tech_codes = [c for c in ("sh000688", "sz399006") if c in norm]
    broad_codes = [c for c in ("sh000300", "sh000510") if c in norm]
    tech_dev = sum(dev(c) for c in tech_codes) / len(tech_codes) if tech_codes else None
    broad_dev = sum(dev(c) for c in broad_codes) / len(broad_codes) if broad_codes else None

    # 风格信号
    def regime(x):
        if x is None: return "N/A"
        if x > THRESH_HOT: return "REDUCE(科技超买)"
        if x < THRESH_COLD: return "ADD(科技超卖)"
        return "NEUTRAL"
    # 上证近20日
    sh20 = (sh[-1] - sh[-min(20, len(sh))]) if sh else 0.0
    sh_amp = (max(sh[-20:]) - min(sh[-20:])) if len(sh) >= 20 else 0.0

    out = {
        "asof": common[-1],
        "window": len(common),
        "indices": {c: {"name": raw[c]["name"], "bars": len(raw[c]["closes"]),
                        "last_close": round(raw[c]["closes"][-1], 2),
                        "norm_pct": round(norm[c][-1] * 100, 2)} for c in raw},
        "deviation_vs_sh": {c: round(dev(c) * 100, 2) for c in raw if dev(c) is not None},
        "tech_dev_pct": round(tech_dev * 100, 2) if tech_dev is not None else None,
        "broad_dev_pct": round(broad_dev * 100, 2) if broad_dev is not None else None,
        "regime": {"tech": regime(tech_dev), "broad": regime(broad_dev)},
        "sentiment": {
            "sh_20d_pct": round(sh20 * 100, 2),
            "sh_20d_amp_pct": round(sh_amp * 100, 2),
            "note": "tech_dev 正值越大=小盘/科技越弱于权重（国家队托底虚高、存量博弈强）"
        },
    }
    # 指导（直接回应「托底后砸盘→反T难拉」）
    out["guidance"] = _guidance(out)
    # 落盘
    root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data")
    os.makedirs(root, exist_ok=True)
    json.dump(out, open(os.path.join(root, "_index_track.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)
    _print_summary(out)
    if make_chart:
        _chart(raw, norm, common, root)
    return out


def _guidance(o):
    td = o.get("tech_dev_pct")
    bd = o.get("broad_dev_pct")
    sh20 = o.get("sentiment", {}).get("sh_20d_pct", 0)
    tech = o.get("regime", {}).get("tech")
    sel, tt, uw = [], [], []
    if td is None:
        sel.append("大盘风格数据不足（沪深300/中证A500 本地缺失），暂按中性；优先主板权重/红利。")
        tt.append("做T 以顺向(跟随)为主，反T(抄底) 仓位减半。")
        uw.append("解套优先顺向降成本，逆势博反弹暂缓。")
    else:
        if td > THRESH_HOT * 100:
            sel.append("科技/小盘相对上证超买 +%.1f%% → 选股回避高位科技，转向主板权重/红利/能源化工。" % td)
            tt.append("做T：科技股反T(抄底)风险极高（托底后低位买入者易砸盘），改顺向跟随；主板权重可正常做T。")
            uw.append("解套：套牢科技票反弹即减仓，不逆势加仓博反转。")
        elif td < THRESH_COLD * 100:
            sel.append("科技/小盘相对上证超卖 %.1f%% → 选股可左侧埋伏超跌科技/双创，但控仓位。" % td)
            tt.append("做T：科技超卖区可小仓反T博反弹，但仍顺向为主、快进快出。")
            uw.append("解套：超卖区暂缓割肉，顺向网格降成本。")
        else:
            sel.append("科技/上证偏离中性(%.1f%%) → 选股均衡，科技与权重各半。" % td)
            tt.append("做T：中性区双向均可，但单笔顺向优先、反T 轻仓。")
            uw.append("解套：顺向降成本为主，反弹减仓节奏不变。")
    if sh20 is not None and sh20 < -3:
        tt.append("上证近20日走弱 %.1f%% → 整体降做T频率，等企稳。" % sh20)
        uw.append("上证走弱期解套以保流动性为先。")
    return {"selection": "；".join(sel), "ttrade": "；".join(tt), "unwind": "；".join(uw)}


def _print_summary(o):
    print("\n=== 大盘五指数起点归一化跟踪（asof=%s, 窗口=%d 交易日）===" % (o["asof"], o["window"]))
    for c, v in o["indices"].items():
        dv = o["deviation_vs_sh"].get(c)
        print("  %-8s 归一化 %+6.2f%%  偏离上证 %s" % (v["name"], v["norm_pct"],
              ("%+6.2f%%" % dv) if dv is not None else "  N/A"))
    print("  tech_dev=%s  broad_dev=%s   regime=%s" % (
        o["tech_dev_pct"], o["broad_dev_pct"], o["regime"]))
    print("  ── 指导 ──")
    print("  选股: " + o["guidance"]["selection"])
    print("  做T : " + o["guidance"]["ttrade"])
    print("  解套: " + o["guidance"]["unwind"])


def _chart(raw, norm, common, root):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib import font_manager
        for fp in ["C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf",
                   "C:/Windows/Fonts/STKAITI.TTF"]:
            if os.path.exists(fp):
                font_manager.fontManager.addfont(fp)
                plt.rcParams["font.sans-serif"] = [font_manager.FontProperties(fname=fp).get_name()]
                break
        plt.rcParams["axes.unicode_minus"] = False
        fig, ax = plt.subplots(figsize=(10, 5.5))
        cmap = {"sh000001": "#C62828", "sh000510": "#1565C0", "sh000688": "#2E7D32",
                "sz399006": "#6A1B9A", "sh000300": "#EF6C00"}
        for c, v in raw.items():
            ax.plot(range(len(common)), [x * 100 for x in norm[c]],
                    label=v["name"], color=cmap.get(c, None), lw=1.6)
        ax.axhline(0, color="#888", lw=0.8)
        ax.set_title("大盘五指数起点归一化涨跌幅（%s 起，窗口 %d 日）" % (common[0], len(common)))
        ax.set_ylabel("归一化涨跌幅 %")
        ax.legend(loc="best", fontsize=9)
        ax.grid(alpha=0.25)
        out_dir = os.path.join(root, "review_tables")
        os.makedirs(out_dir, exist_ok=True)
        fig.savefig(os.path.join(out_dir, "index_track_归一化.png"), dpi=110, bbox_inches="tight")
        plt.close(fig)
        print("📈 折线图已存 data/review_tables/index_track_归一化.png")
    except Exception as e:
        print("⚠️ 图表生成失败: %s" % e)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--win", type=int, default=120)
    ap.add_argument("--no-chart", action="store_true")
    a = ap.parse_args()
    track(win=a.win, make_chart=not a.no_chart)
