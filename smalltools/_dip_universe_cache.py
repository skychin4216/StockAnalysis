# -*- coding: utf-8 -*-
"""
抄底全宇宙收盘缓存任务（2026-10-24）
=====================================
问题：抄底页每次进页面现扫 714 全样本，性能差且个股太多。
方案：由守护在【收盘】跑一次本脚本，扫全宇宙(714)算出「抄底候选」并按
      【主力控盘 / 产业主线(近期热门) / 周期股 / 其他抄底】分类，落盘到
      data/dip_universe_cache.json。抄底页(APK)读该缓存，不再现扫 714。

分类口径（与 APK 端 ControlIdentifyNode / IndustryThemeClassifier /
CyclicalLowPositionStrategy.CYCLICAL_KEYWORDS 同源）：
  - 周期股：行业名命中周期关键词（煤炭/化工/有色/钢铁/石油/航运…）
  - 产业主线(近期热门)：行业名/概念命中主线关键词（AI/半导体/光模块/PCB/算力…）
  - 主力控盘：量价 heuristic（小中盘 + 低换手 + OBV 上行 + 未处 120 日高位）
  - 其他抄底：满足抄底信号但不属上述三类的票

抄底信号（与 QuantWorkbenchFragment.runDipConsolidated 同口径）：
  - 连跌榜：连续下跌 >=5 根
  - 超跌：连跌 >=4 且区间跌幅 >=10% 且 (RSI<=30 或 WR>=75)
  - 短线连跌：连跌 >=4 且跌幅 >=8%

用法：
  python smalltools/_dip_universe_cache.py            # 扫全宇宙写缓存
  python smalltools/_dip_universe_cache.py --dry      # 只打印统计不落盘
调度：由守护在收盘(约 15:30)调用；windows 用 schtasks / linux 用 crontab。
"""
import sys, os, json, argparse, subprocess

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _kline_store import load_store  # 单一事实源：data/kline_store.json (714 只)
from _industry_map import build_industry  # 代码→东财行业 映射（与 APK EastMoneySectorSource 同口径）

# ---- 分类关键词（与 Kotlin 端同源，保持口径一致）----
CYCLICAL_KEYWORDS = ["煤炭", "化工", "有色", "钢铁", "石油", "石化", "油气", "航运",
                     "港口", "电力", "水泥", "建材", "工程机械", "农化", "化肥",
                     "养殖", "种植", "糖", "棉", "铜", "铝", "锂", "钴", "镍",
                     "稀土", "黄金", "玻纤", "纯碱", "聚氨酯", "炼化", "银行",
                     "证券", "保险", "地产", "建筑", "运输", "燃气", "造纸"]
MAINLINE_KEYWORDS = ["AI", "人工智能", "半导体", "芯片", "集成电路", "光模块",
                     "CPO", "PCB", "算力", "服务器", "存储", "HBM", "先进封装",
                     "消费电子", "机器人", "无人驾驶", "智能驾驶", "低空经济",
                     "卫星", "商业航天", "军工", "创新药", "CXO", "中药",
                     "光伏", "储能", "风电", "锂电", "新能源汽车", "华为",
                     "算力租赁", "数据要素", "信创", "量子", "脑机",
                     # 行业名片段（东财一级/二级行业：电子元件/光学光电子/通信设备/
                     # 医疗器械/生物制品/化学制药/传媒…）。2026-10-30 用户口径修正：
                     # 删掉「能源 / 材料 / 新材 / 装备 / 智能 / 软件 / 网络 / 数据 / 云 /
                     # 信息 / 科技 / 视觉 / 高清」这批过宽片段 —— 「能源金属」曾因含「能源」
                     # 被打成「产业主线(近期热门)」，导致锂矿这种应回避的周期票混进主线。
                     "电子", "光电", "通信", "传媒", "医药", "生物", "制药",
                     "医疗", "健康", "电力设备"]


def _last(snaps, n):
    return snaps[-n:] if len(snaps) >= n else snaps


def _typ(snap):
    return (snap.get("high", 0) + snap.get("low", 0) + snap.get("close", 0)) / 3.0


def classify_category(name, industry, snaps):
    """返回 (categories:list, control_score:float)。
    行业(来自 _industry_map 东财行业映射)优先，名称兜底；主力控盘走量价 heuristic。"""
    cats = []
    nm = name or ""
    ind = industry or ""
    # 周期股：行业 or 名称命中周期关键词
    is_cyclical = any(k in ind or k in nm for k in CYCLICAL_KEYWORDS)
    if is_cyclical:
        cats.append("周期股")
    # 产业主线(近期热门)：行业 or 名称命中主线关键词
    # 2026-10-30 用户口径：**周期优先** —— 已判周期（煤炭/化工/有色/能源金属/锂钴镍…）
    # 就不再同时打「产业主线」标签。否则「锂矿」会一边进主线、一边在因子页被回避，自相矛盾。
    if (not is_cyclical) and any(k in ind or k in nm for k in MAINLINE_KEYWORDS):
        cats.append("产业主线(近期热门)")
    # 主力控盘 heuristic：低波动 + OBV 上行 + 未处 120 日高位
    score = 0.0
    if len(snaps) >= 60:
        w = _last(snaps, 60)
        closes = [s.get("close", 0) for s in w]
        vols = [max(0.0, s.get("volume", 0)) for s in w]
        if closes and closes[-1] > 0:
            # 未处 120 日高位：当前价 < 区间最高 * 0.9
            hi120 = max(s.get("high", 0) for s in _last(snaps, 120))
            if hi120 > 0 and closes[-1] < hi120 * 0.9:
                score += 0.4
            # OBV 上行
            obv = 0.0
            for i in range(1, len(closes)):
                obv += (1 if closes[i] >= closes[i - 1] else -1) * vols[i]
            if obv > 0:
                score += 0.3
            # 低波动：末 20 日振幅中位数 < 5%
            amps = []
            for i in range(1, len(w)):
                if w[i - 1].get("close", 0) > 0:
                    amps.append(abs(w[i].get("close", 0) - w[i - 1].get("close", 0)) / w[i - 1]["close"] * 100)
            if amps and sorted(amps)[len(amps) // 2] < 5.0:
                score += 0.3
    if score >= 0.6:
        cats.append("主力控盘")
    if not cats:
        cats.append("其他")
    return cats, score


def dip_signal(snaps):
    """返回 (sources:list, streak, drop)。"""
    if len(snaps) < 20:
        return [], 0, 0.0
    # 连跌计数
    streak = 0
    for i in range(len(snaps) - 1, 0, -1):
        if snaps[i].get("close", 0) < snaps[i - 1].get("close", 0):
            streak += 1
        else:
            break
    ck = snaps[-1].get("close", 0)
    ref = snaps[max(0, len(snaps) - 1 - streak)].get("close", 0)
    drop = (ck - ref) / ref * 100 if ref > 0 else 0.0
    # 近似 RSI(14) / WR(10)
    w = _last(snaps, 14)
    ups = sum(max(0.0, w[i].get("close", 0) - w[i - 1].get("close", 0)) for i in range(1, len(w)))
    downs = sum(max(0.0, w[i - 1].get("close", 0) - w[i].get("close", 0)) for i in range(1, len(w)))
    rsi = 100 - 100 / (1 + (ups / downs if downs > 0 else 99)) if (ups + downs) > 0 else 50.0
    w10 = _last(snaps, 10)
    hh = max(s.get("high", 0) for s in w10)
    ll = min(s.get("low", 0) for s in w10)
    wr = (hh - ck) / (hh - ll) * 100 if (hh - ll) > 0 else 50.0
    srcs = []
    if streak >= 5:
        srcs.append("连跌榜")
    if streak >= 4 and drop >= 10 and (rsi <= 30 or wr >= 75):
        srcs.append("超跌")
    if streak >= 4 and drop >= 8:
        srcs.append("短线连跌")
    return srcs, streak, drop


def _today():
    import datetime
    return datetime.date.today().strftime("%Y-%m-%d")


def _upload_cos(path):
    """把缓存文件上传到 COS（key=dip_universe_cache.json），供 APK 抄底页下载。"""
    try:
        import cos_utils
        cfg = cos_utils.load_cloud_config()
        if not cos_utils.configured(cfg):
            print("COS 未配置，跳过上传")
            return
        body = open(path, "rb").read()
        host = "%s.cos.%s.myqcloud.com" % (cfg["bucket"], cfg["region"])
        st, _, _ = cos_utils.request(
            cfg["secret_id"], cfg["secret_key"], cfg["bucket"], cfg["region"],
            "put", "/dip_universe_cache.json",
            http_headers={"host": host, "Content-Type": "application/json"},
            body=body)
        print("COS 上传 dip_universe_cache.json -> HTTP", st)
    except Exception as e:
        print("上传失败:", e)


TASK_NAME = "StockAnalysis_DipUniverseCache"
PY = sys.executable


def _task_cmd(action):
    """收盘定时任务：交易日 15:35 扫全宇宙(714)生成抄底缓存并上传 COS（APK 抄底页读取）。"""
    cmd = [PY, os.path.abspath(__file__)]
    if action == "install":
        return [["schtasks", "/Create", "/TN", TASK_NAME, "/SC", "DAILY", "/ST", "15:35",
                 "/TR", '"%s"' % " ".join('"%s"' % c for c in cmd), "/F"]]
    if action == "remove":
        return [["schtasks", "/Delete", "/TN", TASK_NAME, "/F"]]
    return [["schtasks", "/Query", "/TN", TASK_NAME]]


def refresh(upload=True, save=True, log=None):
    """扫描全宇宙(714) -> 写 data/dip_universe_cache.json -> 可选上传 COS。
    2026-10-31：从 main() 抽出，供守护收盘直接调用；原来只有 schtasks(Interactive only)，
    机器未登录那天就整周不刷新。返回 payload(落盘/上传完成)，save=False 时 return {"dry": True}。"""
    lg = log or print
    store = load_store()
    if not isinstance(store, dict):
        lg("kline_store 加载失败")
        return {"error": "kline_store 加载失败"}
    industry_map = build_industry()  # 代码→东财行业（约 200+ 条，覆盖池内主要票）
    out = {"主力控盘": [], "产业主线(近期热门)": [], "周期股": [], "其他抄底": []}
    total = 0
    for code, v in store.items():
        snaps = v.get("snaps") if isinstance(v, dict) else None
        if not snaps or len(snaps) < 60:
            continue
        name = v.get("name", "") if isinstance(v, dict) else ""
        srcs, streak, drop = dip_signal(snaps)
        if not srcs:
            continue
        cats, _ = classify_category(name, industry_map.get(code[-6:], ""), snaps)
        ck = snaps[-1].get("close", 0)
        rec = {"code": code, "name": name, "sources": srcs, "streak": streak, "drop": round(drop, 1), "close": ck}
        if "主力控盘" in cats:
            out["主力控盘"].append(rec)
        if "产业主线(近期热门)" in cats:
            out["产业主线(近期热门)"].append(rec)
        if "周期股" in cats:
            out["周期股"].append(rec)
        if "其他" in cats:
            out["其他抄底"].append(rec)
        total += 1

    for k, lst in out.items():
        lg("%s: %d 只" % (k, len(lst)))
    lg("抄底候选合计: %d 只（全宇宙 %d 只）" % (total, len(store)))
    if not save:
        return {"dry": True}
    dst = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "dip_universe_cache.json")
    dst = os.path.abspath(dst)
    payload = {"as_of": _today(), "universe": len(store), "total": total, "groups": out}
    with open(dst, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    lg("已落盘: " + dst)
    if upload:
        _upload_cos(dst)
    return payload



def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true", help="只打印统计不落盘")
    ap.add_argument("--install-task", action="store_true", help="注册收盘定时任务(每日15:35)")
    ap.add_argument("--remove-task", action="store_true", help="删除收盘定时任务")
    ap.add_argument("--status", action="store_true", help="查看定时任务状态")
    args = ap.parse_args()

    if args.install_task or args.remove_task or args.status:
        action = "install" if args.install_task else ("remove" if args.remove_task else "status")
        ok = True
        for c in _task_cmd(action):
            print(">", " ".join(c))
            rc = subprocess.run(c).returncode
            ok = ok and rc == 0
        print("定时任务%s%s" % (action, "完成" if ok else "失败"))
        return

    payload = refresh(upload=not args.dry, save=not args.dry)
    if payload.get("error"):
        print(payload["error"])


if __name__ == "__main__":
    main()
