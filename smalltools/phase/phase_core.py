# -*- coding: utf-8 -*-
"""四相选股核心（Phase A/B/C/D）—— P0~P5 的算法侧单一事实源（2026-11-01）。

设计原则（来自 `phase_coef_bt.py` 的回测结论与 docs「四相选股架构」章节）
--------------------------------------------------------------------------
1. **大盘不是层，是参数**：Phase A 只产出 regime / 仓位上限 / 板块排名，
   **不产出候选、不做硬筛**（硬筛在历史验证里会丢好票）。
2. **越贵越往后**：Phase B 只做便宜的横截面粗筛（高召回），
   Phase C 才做深度特征 + 统一打分，Phase D 才做否决。
3. **只改排序不删票是默认**：扩散系数只乘分（`_phase_coef_bt` 显示 top2/3 有增益），
   真正剔除只留给 Phase D 的少数几条硬规则。
4. **状态与排名分开用**：`state`（绝对，判该不该进攻）/ `relScore`（横向，判选哪几个板块）。
   普跌市里 state 全判「衰竭」无区分度，必须用 relScore。

与三态的关系
------------
本模块**不修改**任何现有 DAG 链，只作为 `phase_select_pipeline.xml` 的实现。
旧 9 条三态链保持原样，可随时回退对照。
"""
import json
import math
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

DATA = os.path.join(os.path.dirname(HERE), "data")
sys.path.insert(0, HERE)
from util import bootstrap as _bs_path 
_bs_path.ensure_path()

_IND_CACHE = {}
_IND_EXT = {}


_BG = {}


def _use_analyze():
    """C1 基础分是否复用三态 `analyze_snaps`（默认开；PHASE_C1_ANALYZE=0 关闭）。

    关掉 = 回到四相自写的 5 因子口径（mom5/pos60/amp20/volr/board）。
    """
    return str(os.environ.get("PHASE_C1_ANALYZE", "1")).lower() not in (
        "0", "false", "off", "no")


def _board_pref(cid):
    """板块偏好系数：主板 / 双创（创业板+科创）/ 北交。

    PHASE_BOARD_PREF：
      · 0/off        关闭（=1.0）
      · 1/on/true    默认档（主板 ×1.10，双创 ×0.90，北交 ×0.85）
      · 数值（如 1.2）主板 ×1.2，双创镜像 ×(2-1.2)=0.8
    """
    # 默认关闭：根因已在 `phase_screen` 修掉（B 相原来按文件顺序取前 N，永远只盯着同一批双创），
    # 这里保留系数只作为「想额外偏主板」时的可调项，不再默认介入。
    mode = str(os.environ.get("PHASE_BOARD_PREF", "0")).strip().lower()
    if mode in ("0", "off", "false", "no", ""):
        return 1.0
    main = 1.10
    if mode not in ("1", "on", "true", "yes"):
        try:
            main = max(1.0, min(1.5, float(mode)))
        except ValueError:
            main = 1.10
    c = str(cid or "")
    if c.startswith(("sz300", "sz301", "sh688")):
        return max(0.6, 2.0 - main)
    if c.startswith("bj"):
        return 0.85
    return main


def _relax_value_keep(ctx, cid, period):
    """长线价值豁免（2026-11-29）：价值闸（高息×周期×分红融资比>1）放行的票，
    不过六项严选时降权保留而不是淘汰。

    六项严选是**短线入场**条件（站上所有均线/年线、MA250 上行、缩量回踩），
    高息周期股在周期低位时几乎必然不满足。若硬淘汰，长线价值宇宙恒为空
    （实测：闸门出 11 只 → C1 严选后只剩 1 只）。

    仅长线生效（mid/short 口径不变）。开关：
      XML <param name="relaxValueKeep" value="false"/> 或 PHASE_RELAX_VALUE=0 关闭。
    """
    if str(os.environ.get("PHASE_RELAX_VALUE", "1")).lower() in ("0", "false", "off", "no"):
        return False
    if period != "long":
        return False
    gate = ctx.get("long_value_gate") or ctx.get("n_long_value_gate") or []
    try:
        codes = set()
        for it in gate:
            if isinstance(it, (list, tuple)) and it:
                codes.add(str(it[0]))
            elif isinstance(it, dict):
                codes.add(str(it.get("code") or ""))
            elif isinstance(it, str):
                codes.add(it)
    except TypeError:
        return False
    if not codes:
        return False
    bare = str(cid or "")[-6:]
    return any(str(c)[-6:] == bare for c in codes)


def _guangmo():
    """惰性加载三态核心打分器（`backtest_guangmo.analyze_snaps` + PARAMS）。"""
    if not _BG:
        from backtest import backtest_guangmo as _bg 
        _BG["m"] = _bg
    return _BG["m"]


def _industry():
    """行业映射只加载一次（原实现在 phase_veto 的循环里反复调用 build_industry，极慢）。"""
    if not _IND_CACHE:
        from util.industry_map import build_industry
        _IND_CACHE.update(build_industry())
    return _IND_CACHE


def _industry_ext():
    """东财行业映射 + 离线兜底（只补缺、不覆盖）。

    2026-11-01：`_industry_map.build_industry()` 对 kline_store 714 只只覆盖 220 只
    （30.8%），意味着板块层（GSP + 龙头启动）只作用到三成候选。东财接口本机被代理挡住，
    离线兜底来源按优先级：
      1. `data/market_snapshot.json` —— 全市场快照，带 `industry`（东财行业口径，覆盖接近全池）
      2. `data/picks/hot_sector_pool.json` —— ETF 主题归属（仅补 1 的缺口，名字带 "ETF" 不会串组）
    """
    if _IND_EXT:
        return _IND_EXT
    base = dict(_industry())

    try:
        snap = json.load(open(os.path.join(DATA, "market_snapshot.json"),
                              encoding="utf-8")) or {}
        for full, info in snap.items():
            code = str(full)[-6:]
            if code in base:
                continue
            sec = (info or {}).get("industry") or ""
            if sec:
                base[code] = sec
    except Exception:  # noqa: BLE001
        pass

    try:
        hs = json.load(open(os.path.join(DATA, "picks", "hot_sector_pool.json"),
                            encoding="utf-8")).get("stocks") or {}
        for code, info in hs.items():
            if code in base:
                continue
            secs = info.get("sectors") or []
            if secs:
                base[code] = secs[0]
    except Exception:  # noqa: BLE001
        pass

    _IND_EXT.update(base)
    return _IND_EXT


STAKE = {
    "跌透": {"positionCap": 0.05, "note": "跌透：只做超跌反弹，小仓位"},
    "中线": {"positionCap": 0.10, "note": "中线：常规仓位"},
    "强势": {"positionCap": 0.15, "note": "强势：可加仓，但贴新高不追"},
}

# 9 个 usecase 声明的三态 → state3 的绝对标签
_STAKE_ALIAS = {"bullish": "强势", "oscillation": "中线", "bearish": "跌透"}

# ── 顶层「轮次闸门」：大盘 × 科创50（2026-11-01 实测）─────────────────
# 依据 `phase_gate_bt.py`（69 锚点 / 2021-01 起 / 短线 top-k / 20 日收盘口径）：
#   大盘中线 + 科创50 不下 → 个股分>=65 取 2~3 只：+6.34%、胜率 60.3%、盈亏比 1.75（24/69 轮开仓）
#   大盘强势 + 科创50 上   → 个股分>=70 取 3 只：+11.5%(10日)、胜率 65.2%、盈亏比 2.48（11/69 轮）
#   科创50 空头（close<MA20<MA60）时**无论大盘**：k1 20日 −7.63%、胜率 16.7% → 一律不开新仓
#   大盘「强势」+ 科创「上」的 k1 反而 −4.06%/胜率 22.2% → 追高集中单票最差，默认 k=2~3
# ⚠ 胜率天花板约 60~66%（20日收盘口径），80% 只能靠「小止盈+口径」实现，不要承诺。
GATE_MODES = ("stock", "etf", "dividend", "dip")


def gate_of(regime, kc_label, mode="stock", idx_chg5=0.0, resonance=None):
    """顶层闸门：返回 (allow, capScale, level, reason)。

    regime   : 大盘 state3 标签（跌透/中线/强势）
    kc_label : 科创50 趋势（上/平/下，`_market_env.trend3`）
    mode     : stock 个股 / etf 基金 / dividend 高息 / dip 恐慌抄底
    idx_chg5 : 大盘近 5 日涨跌（%，dip 模式用来判「恐慌」）
    resonance: 三指数(上证/深成/创业) 共振（`_market_env.index_resonance`），
               三顶共振 → 个股强制只卖不买（参考文档「高估共振只卖不买」）
    """
    mode = str(mode or "stock").strip().lower()
    kc = kc_label or "平"
    # 参考文档「三顶共振」：三指数全高位 → 只卖不买（严格控仓，不追高）
    if mode == "stock" and resonance == "三顶共振":
        return False, 0.0, "只卖不买", "三指数高估共振(上证/深成/创业全高位)：只卖不买，控仓等沉淀"

    if mode == "dip":
        # 抄底是**逆势**策略：只在恐慌/跌透时开，其余时间空仓（与 stock 完全相反的闸门）
        if regime == "跌透" or idx_chg5 <= -4.0:
            return True, 1.0, "恐慌低吸", "大盘跌透或近5日≤-4%：分批低吸"
        if kc == "下":
            return True, 0.6, "阴跌试仓", "科创空头但未极端：只小仓试"
        return False, 0.0, "不抄底", "没有恐慌：抄底策略空仓等机会"

    if mode == "dividend":
        # 高息=防御，永不空仓；强势时降权（资金去成长），弱势/科创空头时加成避险
        if kc == "下" or regime == "跌透":
            return True, 1.0, "避险", "科创空头/大盘跌透：高息是避风港"
        if regime == "强势":
            return True, 0.6, "降权", "大盘强势：资金偏成长，高息只留底仓"
        return True, 0.8, "常规", "中线：高息按常规配"

    if mode == "etf":
        # 基金：波动小于个股，不因科创空头一票空仓，但跌透要等企稳、强势要防追高
        if kc == "下" and regime == "跌透":
            return False, 0.0, "空仓", "科创空头+大盘跌透：等企稳再买"
        if regime == "跌透":
            return True, 0.4, "低吸", "大盘跌透：ETF 可开始分批（小仓）"
        if kc == "下":
            return True, 0.5, "防守", "科创空头：只买红利/低波类，不买科技类"
        if regime == "强势" and kc == "上":
            return True, 1.0, "进攻", "大盘强势+科创上行：可满仓 ETF"
        return True, 0.8, "常规", "中线：ETF 常规配"

    # ── stock（个股，默认）──
    # 2026-11-03 用户口径翻案：熊市不能完全空仓，改「超跌博 β 反弹、弹了就跑」。
    # 依据 `_bear_rebound_bt`（708 票 / 43.9 万样本）：
    #   科创50空头/大盘跌透 + 个股「5日跌≥8% 且 pos60≤20」→ 峰值口径正确率 94.2%、
    #   收盘 5 日 +3.44%/胜 58.5%；而熊市追动量 20 日 −7.6%/胜 16.7%（旧结论=空仓的理由）。
    #   两者不矛盾：空仓避的是「追趋势/追高」，而「深跌超跌反弹」是正期望的 β 机会。
    # 关键纪律：小仓（capScale 0.30）+ 只买超跌票（Phase C 的 _bear_bias 已把候选拉到超跌侧）
    #   + 弹了就跑（峰值止盈）。PHASE_BEAR_REBOUND=0 可回退旧「空仓」口径做 A/B。
    _bear_rebound = str(os.environ.get("PHASE_BEAR_REBOUND", "1")).strip().lower() not in (
        "0", "off", "false", "no")
    if kc == "下":
        if _bear_rebound:
            return True, 0.30, "超跌反弹", (
                "科创50空头：科创板票只博超跌β反弹；上证主板/深证/创业非科创票"
                "按大盘自身趋势正常选（不受科创50一票否决），弹了就跑")
        return False, 0.0, "空仓", (
            "科创50空头排列：仅禁科创板票新开仓；非科创票按大盘趋势正常选")
    if regime == "跌透":
        if _bear_rebound:
            return True, 0.30, "超跌反弹", "大盘跌透：超跌博反弹，小仓弹了就跑"
        return False, 0.0, "空仓", "大盘跌透：个股先等企稳（ETF/抄底另走自己的闸门）"
    if regime == "强势" and kc == "上":
        return True, 1.0, "进攻", "大盘强势+科创上行：可满仓位，k=2~3 分散"
    if regime == "中线":
        return True, 0.6, "保守", "中线+科创不下：六成仓位，只做强势板块内低吸"
    return True, 0.5, "试探", "大盘强势但科创纠缠：半仓，不追高"

# Phase C 打分权重（先验值，待 `_phase_coef_bt` 扩样本后校准）
W_MOM5 = 8.0
W_POS = 10.0
W_AMP = 6.0
W_VOLR = 5.0
W_BOARD = 12.0
W_DIFF = 6.0
P_HIGH = 10.0


def _f(x, d=0.0):
    try:
        return float(x)
    except Exception:
        return d


# ── 周期档位（2026-11-01）─────────────────────────────────────────────
# 实测三条周期链**节点结构完全相同**，只有下面这几个数不同（旧 XML 各存一份，
# 白白多出 3 倍文件与 3 倍改参数的地方）。现在一套 5 层 pipeline + period 档位。
#
# ⚠️ 层 pipeline 的 XML 里**不要写**这些参数：写了就永远用 XML 的值，档位失效。
PERIOD_TUNE = {
    "short": {"minBars": 120, "maxDrop20": 30.0, "screenMaxOut": 220,
              "c1MaxOut": 60, "expScale": 0.5, "wLaunch": 0.5,
              "chasePos": 95.0, "chaseChg": 7.0,
              # minScore：C 相入选分下限。2026-11-04 起与 scorePct **串联**（先分位再卡绝对分）：
              # 短线 15 = 网格寻优唯一稳的改进（20 日胜率 +2.3pp / 均值 +0.49pp，46 锚点，样本 44->42）；
              # 25 以上只剩 14 个样本不可信。中线/长线暂留 0（周度回测出结论前不动）。
              "minScore": 15.0,
              # scorePct：C2 入选线按**池内分位**保留前 K%（0.3=保留前 30%）。
              # 2026-11-02 归因：analyze_snaps 做基础分后标尺整体下移（C1 中位仅 8.7），
              # 绝对分 65 落在极右尾 → 每轮坍缩到 0~2 只（「18 年只买 4 只」的根因）。
              # 分位线不随口径漂移；0=退回绝对分 minScore。
              "scorePct": 0.3},
    "mid":   {"minBars": 160, "maxDrop20": 40.0, "screenMaxOut": 240,
              "c1MaxOut": 80, "expScale": 1.0, "wLaunch": 1.0,
              "chasePos": 97.0, "chaseChg": 8.0, "minScore": 0.0, "scorePct": 0.3},
    "long":  {"minBars": 250, "maxDrop20": 50.0, "screenMaxOut": 260,
              # 2026-11-29：PHASE_TUNE_WLAUNCH=0 与 baseline 完全一致 → 长线板块启动系数无正贡献，归零
              "c1MaxOut": 100, "expScale": 1.0, "wLaunch": 0.0,
              "chasePos": 99.0, "chaseChg": 10.0, "minScore": 0.0, "scorePct": 0.3},
}


# ── C 相两个「乘性层」的周期默认值（唯一事实源）──────────────────────
# 三元组 = (expScale 经验因子强度, launchSign 板块启动方向, wLaunch 板块启动强度)。
# ⚠️ sign 只表达方向，**三周期统一 +1**；觉得太强就调 wLaunch，不要翻 sign（见 phase_score 注释）。
PERIOD_DEF = {
    "short": (0.5, 1.0, 0.5),
    "mid":   (1.0, 1.0, 1.0),
    "long":  (1.0, 1.0, 1.0),
}


def _tune(ctx, key, default=None):
    """取周期档位值。优先级：环境变量 > usecase <config> > period 档位 > default。

    2026-11-01：加环境变量覆盖，专供 A/B 实验（不改代码默认值）。
    例：`PHASE_TUNE_C1MAXOUT=0` = C1 不截断，用来验证「截断会不会切掉赢家」。
    """
    _env = os.environ.get("PHASE_TUNE_" + str(key).upper())
    if _env not in (None, ""):
        try:
            return float(_env)
        except (TypeError, ValueError):
            pass
    ucfg = getattr(ctx, "usecase_cfg", None) or {}
    if key in ucfg and str(ucfg.get(key, "")).strip() != "":
        return ucfg[key]
    period = str(ucfg.get("period") or "short").lower()
    return PERIOD_TUNE.get(period, PERIOD_TUNE["short"]).get(key, default)


def _snaps(cache, cid):
    ent = cache.get(cid) or {}
    return sorted(ent.get("snaps") or [], key=lambda s: s.get("date") or "")


def _pairs(x):
    """把上游输出规范成 [(code, score)]。

    DagPipeline 会把多个上游的 stage 输出合并成 inputs，里面可能混着 dict / 嵌套 list，
    直接当候选用会把整池（如 220 只）再喂一遍。这里统一过滤成二元组。
    """
    out = []
    if not isinstance(x, (list, tuple)):
        return out
    for it in x:
        if isinstance(it, (list, tuple)) and len(it) >= 2 and isinstance(it[0], str):
            try:
                out.append((it[0], float(it[1])))
            except Exception:  # noqa: BLE001
                continue
        elif isinstance(it, str):
            out.append((it, 0.0))
    return out


def _closes(snaps):
    return [_f(s.get("close")) for s in snaps]


def _ma(closes, n):
    if len(closes) < n or n <= 0:
        return None
    seg = closes[-n:]
    return sum(seg) / float(n)


def _pos60(closes):
    """60 日位置 0~100（100=最高）。"""
    seg = closes[-60:] if len(closes) >= 60 else closes
    if not seg:
        return 50.0
    lo, hi = min(seg), max(seg)
    if hi - lo < 1e-9:
        return 50.0
    return (closes[-1] - lo) / (hi - lo) * 100.0


def _amp20(snaps):
    """近 20 日单日振幅（%）中位数。"""
    seg = snaps[-21:]
    if len(seg) < 5:
        return 0.0
    amps = []
    for i in range(1, len(seg)):
        h = _f(seg[i].get("high"))
        l = _f(seg[i].get("low"))
        pc = _f(seg[i - 1].get("close"))
        if pc > 0 and h > 0:
            amps.append((h - l) / pc * 100.0)
    if not amps:
        return 0.0
    amps.sort()
    return amps[len(amps) // 2]


def _volr(snaps):
    """当日量 / 前 5 日均量。"""
    vols = [_f(s.get("volume")) for s in snaps]
    if len(vols) < 6:
        return 1.0
    base = sum(vols[-6:-1]) / 5.0
    return (vols[-1] / base) if base > 1e-9 else 1.0


def _chg(closes, n):
    if len(closes) <= n or closes[-n - 1] <= 0:
        return 0.0
    return (closes[-1] / closes[-n - 1] - 1.0) * 100.0


def _board_snapshot(cache, max_boards=40, max_stocks=40, min_bars=160, pool_codes=None):
    """扫全行业算扩散快照（Phase A 的唯一重活，约 3~5s）。

    2026-11-01：除 GSP 扩散外，叠加 `_sector_launch.judge` 的「龙头启动」判定
    （纯当天实时）+ 两者融合系数。见 docs §29：启动信号只有 +0.6~0.7pp/20日，
    所以只作为排序系数使用，不做硬筛。
    """
    from signals.gsp_diffusion import board_features
    try:
        from tools.sector_launch import judge as _launch_judge
    except Exception:  # noqa: BLE001
        _launch_judge = None

    ind = _industry_ext()
    groups = {}
    for cid, ent in (cache or {}).items():
        if cid.startswith("sh000") or cid.startswith("sz399"):
            continue
        snaps = (ent or {}).get("snaps") or []
        if len(snaps) < min_bars:
            continue
        sec = ind.get(cid[-6:], "")
        if not sec:
            continue
        srt = sorted(snaps, key=lambda s: s.get("date") or "")
        cl = _closes(srt)
        if not cl or cl[-1] <= 0:
            continue
        groups.setdefault(sec, []).append({
            "code": cid, "name": ent.get("name", ""), "close": cl, "marketCap": 0.0})

    bench_ent = cache.get("sh000001") or cache.get("sh000300") or {}
    bench = sorted(bench_ent.get("snaps") or [], key=lambda s: s.get("date") or "")
    bench_closes = _closes(bench)
    dates = [s.get("date") for s in bench]
    if len(bench_closes) < 60:
        return {}, {}

    boards, cand_map = {}, {}
    # 选哪些板块做扩散快照：优先覆盖「本轮候选所在的板块」，其次按成员数
    # （154 个真实行业里只算 max_boards 个，纯按成员数会让大多数候选拿不到系数）
    def _rank(kv):
        sec, stocks = kv
        n_pool = 0
        if pool_codes:
            n_pool = sum(1 for s in stocks if str(s.get("code")) in pool_codes)
        return (-n_pool, -len(stocks))

    picked = sorted(groups.items(), key=_rank)[:max_boards]
    for sec, stocks in picked:
        if len(stocks) < 5:
            continue
        try:
            r = board_features(sec, sec, stocks[:max_stocks], bench_closes, dates)
        except Exception:
            r = None
        if not r:
            continue
        laun = None
        if _launch_judge:
            try:
                laun = _launch_judge(stocks[:max_stocks], bench_closes)
            except Exception:  # noqa: BLE001
                laun = None
        boards[sec] = {
            "state": r["state"], "breadth": round(r["breadth"], 3),
            "tau": round(r["tau"], 2), "leadShare": r["leadShare"],
            "diffusion": r["diffusion"], "relScore": r["relScore"],
            "leaderCode": r["leaderCode"], "leaderName": r["leaderName"],
            "launch": laun,
        }
        cand_map[sec] = {c["code"]: (c["relayScore"], c["energy"], c["score"])
                         for c in r["candidates"]}

    order = sorted(boards.items(), key=lambda kv: -kv[1]["relScore"])
    n = len(order)
    for i, (sec, _b) in enumerate(order):
        boards[sec]["relRank"] = round(1.0 - (i / float(n - 1) if n > 1 else 0.5), 4)
    return boards, cand_map


# ======================== Phase A：先验相（只出参数，不出候选） ========================

def build_prior(cache, max_boards=40, max_stocks=40, pool_codes=None, stake=None,
                gate_mode="stock"):
    """大盘 regime + 科创50 趋势 + 轮次闸门 + 仓位上限 + 板块扩散排名。

    这是四相里唯一的「重活」，每轮跑一次。

    stake: 9 个 usecase 显式声明的三态（bullish/oscillation/bearish）。声明值决定
    **仓位上限**（该 usecase 是为哪种行情设计的）；实测 regime 仍以 state3 为准并记进
    `regime`，两者不一致时置 `stakeMismatch=True` 供上层告警（不擅自改执行）。

    gate_mode: stock/etf/dividend/dip —— 同一份大盘/科创状态，四种策略的闸门规则不同
    （个股在科创空头时必须空仓；抄底恰恰只在恐慌时开仓；高息永不空仓）。
    """
    from market.market_env import state3, trend3, index_resonance

    bench = _snaps(cache, "sh000001") or _snaps(cache, "sh000300")
    st = state3(bench) if bench else {"label": "中线", "pos60": None,
                                      "chg5": 0.0, "chg20": 0.0, "note": "指数缺失"}
    label = st.get("label") or "中线"
    kc = _snaps(cache, "sh000688")
    kc_st = trend3(kc) if kc else {"label": "平", "chg20": 0.0, "pos60": 50.0,
                                   "ma20": None, "ma60": None, "note": "科创50 数据缺失"}
    # 2026-11-18 用户口径：创业板票(sz300/sz301)方向看创业板指(sz399006)，不看科创50
    cyb = _snaps(cache, "sz399006")
    cyb_st = trend3(cyb) if cyb else {"label": "平", "chg20": 0.0, "pos60": 50.0,
                                      "ma20": None, "ma60": None, "note": "创业板指 数据缺失"}
    reso = index_resonance(cache)
    allow, cap_scale, level, g_reason = gate_of(
        label, kc_st.get("label"), mode=gate_mode,
        idx_chg5=st.get("chg5") or 0.0, resonance=reso.get("resonance"))

    boards, cand_map = _board_snapshot(cache, max_boards, max_stocks, pool_codes=pool_codes)
    declared = _STAKE_ALIAS.get(str(stake or "").strip().lower(), label)
    st_cfg = STAKE.get(declared, STAKE["中线"])
    cap = round(st_cfg["positionCap"] * cap_scale, 4) if allow else 0.0
    return {
        "regime": label,
        "regimeDeclared": declared,
        "stakeMismatch": bool(declared != label),
        "regimeNote": st.get("note") or "",
        "pos60Index": st.get("pos60"),
        "chg5": st.get("chg5"),
        "chg20": st.get("chg20"),
        "kc": kc_st,
        "cyb": cyb_st,
        "resonance": reso,
        "gate": {"allow": bool(allow), "mode": str(gate_mode or "stock"),
                 "level": level, "capScale": cap_scale, "reason": g_reason},
        "positionCap": cap,
        "stakeNote": st_cfg["note"],
        "boards": boards,
        "boardCand": cand_map,
        "nBoards": len(boards),
        "stateDist": _state_dist(boards),
    }


def _state_dist(boards):
    out = {}
    for b in (boards or {}).values():
        out[b["state"]] = out.get(b["state"], 0) + 1
    return out


def phase_prior(ctx, node, inputs):
    """Phase A：写 ctx.market（供下游读）+ stage 输出完整先验。**不筛票**。"""
    cfg = node.config or {}
    pool = getattr(ctx, "stock_pool", None)
    pool_codes = set(str(x) for x in pool) if pool else None
    ucfg = getattr(ctx, "usecase_cfg", None) or {}
    prior = build_prior(ctx.cache or {},
                        max_boards=int(_f(cfg.get("maxBoards"), 40)),
                        max_stocks=int(_f(cfg.get("maxStocks"), 40)),
                        pool_codes=pool_codes,
                        stake=cfg.get("stake") or ucfg.get("stake"),
                        gate_mode=cfg.get("gateMode") or ucfg.get("gateMode") or "stock")
    mk = getattr(ctx, "market", None)
    if isinstance(mk, dict):
        mk["regime"] = prior["regime"]
        mk["positionCap"] = prior["positionCap"]
        mk["kc"] = prior["kc"]
        mk["gate"] = prior["gate"]
        mk["boardRank"] = {k: v["relRank"] for k, v in prior["boards"].items()}
    ctx.stage(node.id, prior)
    return prior


# ======================== Phase B：横截面相（便宜、高召回） ========================

_DEFENSIVE_KW = ("银行", "保险", "电力", "高速", "煤炭", "石油", "油气", "电信",
                 "水务", "燃气", "铁路", "港口", "机场")


def _defensive_codes(ctx, top_n=15):
    """防守高息候选（2026-11-02，对标三态 `defensive_dividend`）。

    只在震荡/跌透（三态 BEARISH/OSCILLATION）启动：把防御板块（银行/电力/高速/
    煤炭/石油/电信等）里「近 20 日未大跌（>=-10%）」的蓝筹并入候选池，让中长线在
    弱势行情里优先挑到抗跌稳健的防守票，而不是追题材。PC 缓存无基本面字段，走
    「防御板块关键词 + 稳定性 + 流动性」降级口径（与三态 n_defensive 同思路）。
    """
    regime = str(((getattr(ctx, "market", None) or {}).get("regime") or ""))
    if regime not in ("中线", "跌透"):
        return []
    ind = _industry_ext()
    cache = ctx.cache or {}
    rows = []
    for cid, ent in cache.items():
        c = str(cid)
        if c.startswith(("sh000", "sz399", "bj")):
            continue
        sec = ind.get(c[-6:], "")
        name = str(ent.get("name") or "")
        if not any(k in sec or k in name for k in _DEFENSIVE_KW):
            continue
        snaps = _snaps(cache, cid)
        cl = _closes(snaps)
        if len(cl) < 20:
            continue
        chg20 = _chg(cl, 20)
        if chg20 < -10.0:
            continue
        stab = max(0.0, 1.0 - abs(chg20) / 10.0)
        v20 = [_f(s.get("volume")) for s in snaps[-20:]]
        amt20 = (sum(v20) / max(1, len(v20))) * 100.0 * cl[-1]
        rows.append((cid, stab, amt20))
    rows.sort(key=lambda r: (-r[1], -r[2]))
    return [c for c, _s, _a in rows[:top_n]]


def phase_screen(ctx, node, inputs):
    """全池一次便宜特征 + 高召回粗筛。只砍「不可能」，不砍方向。"""
    cfg = node.config or {}
    min_price = _f(cfg.get("minPrice"), 2.0)
    # 三条周期链原来各存一份 XML，差异只在 minBars/maxDrop20/maxOut 三个数，
    # 现统一走 period 档位（XML 不写即生效）。
    min_bars = int(_f(cfg.get("minBars"), _tune(ctx, "minBars", 120)))
    max_drop20 = _f(cfg.get("maxDrop20"), _tune(ctx, "maxDrop20", 30.0))
    max_out = int(_f(cfg.get("maxOut"), _tune(ctx, "screenMaxOut", 220)))

    cache = ctx.cache or {}
    codes = list(getattr(ctx, "stock_pool", None) or [])
    if not codes:
        codes = [c for c in cache.keys()
                 if not c.startswith("sh000") and not c.startswith("sz399")]
    # 仅主板（2026-11-01 修订）：**默认继承全局「只选主板」开关** `MAIN_BOARD_ONLY`（默认 1）。
    # 背景：系统里这个开关默认就是打开的（`_pool_filters.MAIN_BOARD`、APK
    # `DataFeedConfig.onlyMainBoard=true`），而四相 B 相此前没接 → 回测里 top1 43/43 全双创，
    # 与线上真实候选分布（三态 26/26 全主板）不一致，统计结论失真。
    # 显式覆盖：PHASE_BOARD_ONLY=all/0 放开双创；=main/1 强制只选主板。
    _pb = str(os.environ.get("PHASE_BOARD_ONLY", "")).strip().lower()
    if _pb in ("all", "0", "off", "false", "no"):
        only_main = False
    elif _pb in ("main", "1", "on", "true", "yes"):
        only_main = True
    else:
        only_main = str(os.environ.get("MAIN_BOARD_ONLY", "1")).strip().lower() not in (
            "0", "false", "no")
    out, dropped = [], {"st": 0, "price": 0, "bars": 0, "drop": 0, "halt": 0, "board": 0}
    for cid in codes:
        ent = cache.get(cid) or {}
        if only_main and str(cid).startswith(("sz300", "sz301", "sh688", "bj")):
            dropped["board"] += 1
            continue
        name = str(ent.get("name") or "")
        if "ST" in name.upper():
            dropped["st"] += 1
            continue
        snaps = _snaps(cache, cid)
        if len(snaps) < min_bars:
            dropped["bars"] += 1
            continue
        cl = _closes(snaps)
        if cl[-1] < min_price:
            dropped["price"] += 1
            continue
        vols = [_f(s.get("volume")) for s in snaps[-5:]]
        if max(vols) <= 0:
            dropped["halt"] += 1
            continue
        if _chg(cl, 20) < -abs(max_drop20):
            dropped["drop"] += 1
            continue
        # 便宜特征：20 日均成交额（= 流动性代理，volume 手 × 100 × 收盘价）
        v20 = [_f(s.get("volume")) for s in snaps[-20:]]
        amt20 = (sum(v20) / max(1, len(v20))) * 100.0 * cl[-1]
        out.append((cid, amt20))

    # 2026-11-01 **关键修复**：原来直接 `out[:max_out]` —— 按池子原序取前 220 只，
    # 等于永远只在 kline_store 文件里排最前的同一批票里选（实测四相 top1 **22/22 全是
    # 双创/科创**，而三态 26/26 全主板，牛市胜率 42% vs 60%）。
    # 现在按流动性排序后再截断，让候选结构由「市场活跃度」决定，而不是由数据文件顺序决定。
    out.sort(key=lambda x: -x[1])
    out = [(c, 0.0) for c, _ in out[:max_out]]
    # 防守高息候选并入（2026-11-02）：震荡/跌透时把防御蓝筹并入候选池，对标三态
    # n_defensive。三态中长线的高胜率本质 = 弱势行情里防守蓝筹抗跌稳健；四相此前只有
    # 全池流动性截断，选出的是题材小票（黄金/半导体），与三态 0% 重合、收益落后的主因。
    _def = _defensive_codes(ctx)
    if _def:
        have = {c for c, _s in out}
        added = [c for c in _def if c not in have]
        out = out + [(c, 0.0) for c in added]
        ctx.stage("defensive_codes", set(_def))  # 供 C 相豁免六项严选硬筛（对标三态 n_smart 防守兜底）
        if getattr(ctx, "notes", None) is not None:
            ctx.notes.append("phase_screen 防守高息并入 %d 只" % len(added))
    ctx.stage(node.id, out)
    if getattr(ctx, "notes", None) is not None:
        ctx.notes.append("phase_screen %d->%d %s" % (len(codes), len(out), dropped))
    return out


# ======================== Phase C：深度相（特征一次算 + 统一打分） ========================

def phase_score(ctx, node, inputs):
    """统一打分器：所有特征只算一次，板块/扩散系数只乘分不改候选集。

    2026-11-01 重构：除原有 5 个便宜技术特征外，接入 `_phase_factors.exp_factors`
    的**经验因子**（主力阶段 / 控盘类型 / 筹码 / 振幅），并叠加 `_sector_launch.board_coef`
    的龙头启动系数 —— 这是「三态 经验」与「板块层实时判定」的汇合点。

    config:
      useFactors  true/false   是否启用经验因子（默认 true，可关做对照）
      factorOff   逗号分隔     关掉个别因子，如 "ctl,chip"
      wLaunch     0~2          龙头启动系数强度（0=不使用该层）
      wGsp        0~2          覆盖 GSP 状态系数（默认 1.0）
    """
    cfg = node.config or {}
    # period 优先取 usecase 的 <config>（9 个 usecase 共用同一条 pipeline，只在 config 上区分）
    ucfg = getattr(ctx, "usecase_cfg", None) or {}
    period = str(cfg.get("period") or ucfg.get("period") or "short").lower()
    prior_key = cfg.get("priorNode") or "n_prior"
    prior = ctx.get(prior_key) or {}
    boards = prior.get("boards") or {}
    cand_map = prior.get("boardCand") or {}
    use_factors = str(cfg.get("useFactors", "true")).lower() != "false"
    factor_off = set(x.strip() for x in str(cfg.get("factorOff") or "").split(",") if x.strip())
    w_launch = _f(cfg.get("wLaunch"), 1.0)
    w_gsp = _f(cfg.get("wGsp"), 1.0)
    # 按周期取默认（`phase_factor_bt.py` 实测），三元组 = (expScale, launchSign, wLaunch)。
    #
    # ⚠️ 关键教训（**已翻案，勿再引用旧结论**）：行业映射覆盖率从 30.8% 补到 98.3% 之前，
    #    板块层系数只落到三成候选上，等于随机扰动 —— 当时测出「launch sign=+1 全部 -2pp、
    #    0% 锚点跑赢」，据此让人传 sign=-1。补全覆盖后同一配置变成 -0.09~+1.21pp。
    #    **覆盖率不修，板块层结论一律不可信**；`_sector_launch.board_coef` 的 docstring
    #    曾残留旧的「sign 要取 -1」，2026-11-01 已改成与下面完全一致（唯一事实源 = 本表）。
    #
    # 2026-11-01 全锚点复测（`phase_factor_bt.py --sample 1`，81 锚点 / 短线 / k=1,2,3，
    # 20 日配对差）：
    #   k=1  exp +1.04pp(t=+0.50)  launch +0.60pp(t=+0.76)  launchI -0.85pp(t=-1.04)
    #   k=2  exp +0.20pp(t=+0.26)  launch +0.80pp(t=+1.24)  launchI +0.34pp(t=+0.52)
    #   k=3  exp -0.94pp(t=-1.81)  launch +0.37pp(t=+0.97)  launchI -0.30pp(t=-0.64)
    # 三周期抽样（--sample 2）：中线 launch 配对差 +0.00~+1.52pp(t<=1.00)、
    # 长线 -0.83~+0.48pp(|t|<1.6)，均落在噪声内。
    #
    # 现结论：
    #   短线：exp 全权重在 k=3 有害（本次 -0.94pp、t=-1.81 显著）→ expScale 0.5；
    #         launch **方向 +1**（三个 k 上均优于 -1），但 |t|<1.3 证据不足 → 只弱化权重到 0.5。
    #   中线：launch/exp 均为正但 t<=1.0 → 维持全权重 1.0、sign=+1（不因噪声调方向）。
    #   长线：方向不明（正负交替）→ 走中线默认，sign=+1。
    #   **三周期 sign 统一 +1**：sign 只表达方向，强度一律交给 expScale / wLaunch。
    # XML 显式传参（expScale / launchSign / wLaunch）可覆盖档位。
    d_exp, d_sign, d_wl = PERIOD_DEF.get(period, PERIOD_DEF["mid"])
    exp_scale = _f(cfg.get("expScale"), d_exp)
    launch_sign = _f(cfg.get("launchSign"), d_sign)
    if cfg.get("wLaunch") is None:
        # 2026-11-04 修：原来直接取 PERIOD_DEF 的字面值，绕过了 `_tune`，
        # 导致环境变量 PHASE_TUNE_WLAUNCH（A/B 实验专用）**完全失效** ——
        # 之前所有「wLaunch 0/0.5/1.0 对比」跑出来的其实都是同一个值。
        w_launch = _tune(ctx, "wLaunch", d_wl)
    # C 相分段（2026-11-01）：c1=只算便宜基础因子并截断；c2=只对截断后的候选加贵因子+板块系数。
    # 不拆段的话 ai_predict / 主力 / 筹码会在全池上跑，慢 5~10 倍。
    stage = str(cfg.get("stage") or "all").lower()
    # c1 截断数：走周期档位（短 60 / 中 80 / 长 100），XML 不写即生效；0=不截断
    _mo = cfg.get("maxOut")
    if _mo in (None, ""):
        _mo = _tune(ctx, "c1MaxOut", 0) if stage == "c1" else 0
    max_out = int(_f(_mo, 0))
    # C2 入选分下限（走周期档位，XML 可覆盖）。C1 是粗筛段不过滤，否则截断前就把池子砍没了。
    min_score = _f(cfg.get("minScore"), _tune(ctx, "minScore", 0.0))

    try:
        from phase.phase_factors import exp_factors
    except Exception:  # noqa: BLE001
        exp_factors = None
    try:
        from tools.sector_launch import board_coef
    except Exception:  # noqa: BLE001
        board_coef = None

    ind = _industry_ext()

    # 显式取上游：C2 必须先吃 C1 的截断结果，而不是被合并回来的全池
    src = cfg.get("srcNode")
    pool = _pairs(ctx.get(src)) if src else []
    if not pool:
        pool = _pairs(inputs) or _pairs(ctx.get("n_score1")) or _pairs(ctx.get("n_screen"))
    scored, feats, hard = [], {}, []
    _bear_bias = str(os.environ.get("PHASE_BEAR_BIAS", "1")).strip().lower() not in (
        "0", "off", "false", "no")
    for item in pool:
        cid = item[0] if isinstance(item, (list, tuple)) else item
        snaps = _snaps(ctx.cache or {}, cid)
        if len(snaps) < 60:
            continue
        cl = _closes(snaps)
        pos = _pos60(cl)
        amp = _amp20(snaps)
        vr = _volr(snaps)
        m5 = _chg(cl, 5)
        _rg = str(((getattr(ctx, "market", None) or {}).get("regime") or ""))
        _kc_lbl = ((prior.get("kc") or {}).get("label") or "") if isinstance(prior, dict) else ""

        s = 50.0
        # ── 基础分：默认复用三态验证过的 analyze_snaps（六项严选/趋势跟随/粘合低吸）──
        # 2026-11-01 数据驱动修正：70 锚点对照显示「四相 vs 三态选出结果重合率 0%」，
        # 且 C1 截断开关（c1MaxOut 60→0）对 top1/top2 完全没有影响 —— 说明问题不在截断，
        # 而在 C1 自己写了一套 5 因子口径（mom5/pos60/amp20/volr/board），选出的是另一批票。
        # 三态的中长线收益来自 analyze_snaps，这里直接拿它当基础分，四相只在其上叠
        # 经验因子与板块系数（分层/闸门/可回溯仍归四相）。
        # 关闭：PHASE_C1_ANALYZE=0 或 XML useAnalyze=false → 回退 5 因子口径。
        s_an, an_passed = None, None
        if _use_analyze():
            try:
                _bg = _guangmo()
                _per = str((getattr(ctx, "adaptive", None) or {}).get("period") or "short").lower()
                _base = _bg.PARAMS.get({"short": "短线", "mid": "中线",
                                        "long": "长线"}.get(_per, "短线"), _bg.PARAMS["短线"])
                _snap2 = [dict(x) for x in snaps]
                _snap2[-1]["name"] = (ctx.cache.get(cid) or {}).get("name") or ""
                # 2026-11-02 修两个 bug：
                # ① 方向参数原传 ctx.direction（四相链无 market_direction 节点，恒 UNKNOWN）
                #    → 牛市不放宽收敛、熊市不收紧。改按 A 相 regime 映射。
                # ② analyze_snaps 没有 score 字段，原 _r.get("score") 恒 0 → 六项严选分数
                #    完全丢失、基础分退化为纯动量+板块排名（选出题材小票与三态蓝筹 0% 重合的根因）。
                #    改用 passCount×6 构造 0~78 严选分。
                _rg0 = (prior.get("regime") if isinstance(prior, dict) else "") or ""
                if period in ("mid", "long"):
                    # 中长线：方向参数用 A 相 regime 映射 + 中线细化（对齐三态熊市收紧口径）
                    _adir = {"强势": "BULLISH", "跌透": "BEARISH"}.get(_rg0)
                    if _adir is None:
                        # 中线：细分为偏熊/偏牛 —— 三态 market_state 用「MA5>10>20 多头 /
                        # MA5<10<20 空头」投票判牛熊，而 state3 只看上证涨跌幅，故均线空头但近5日
                        # 微涨时 state3 判「中线」、market_state 判 BEARISH → 四相六项严选用
                        # NEUTRAL 不收紧、比三态多筛一大批票。这里用上证 MA 空头排列 + 大盘位置/涨跌
                        # 把「中线」再切一刀，对齐三态熊市收紧口径。
                        _bench = _snaps(ctx.cache or {}, "sh000001")
                        _bcl = _closes(_bench)
                        _ma_bear = False
                        if len(_bcl) >= 20:
                            _m5 = sum(_bcl[-5:]) / 5.0
                            _m10 = sum(_bcl[-10:]) / 10.0
                            _m20 = sum(_bcl[-20:]) / 20.0
                            _ma_bear = _m5 < _m10 < _m20
                        _kc = prior.get("kc") or {}
                        _kc_label = _kc.get("label") or "平"
                        _p60 = prior.get("pos60Index")
                        _c20 = prior.get("chg20")
                        # 2026-11-18 用户口径：按板块选对应指数——
                        #   科创板(sh688/689)→科创50；创业板(sz300/301)→创业板指(sz399006)；其余→上证自身。
                        #   不得用科创50一刀切到主板/创业板票。
                        _code = str(cid or "")
                        _is_star = _code.startswith(("sh688", "sh689"))
                        _is_chinext = _code.startswith(("sz300", "sz301"))
                        if _is_star:
                            _board_label = _kc_label
                        elif _is_chinext:
                            _board_label = ((prior.get("cyb") or {}).get("label") or "平")
                        else:
                            _board_label = "平"   # 主板只看上证均线（_ma_bear/_c20/_p60）
                        _kc_bear = _board_label == "下"
                        _kc_bull = _board_label == "上"
                        if _ma_bear or _kc_bear or (_c20 is not None and _c20 < -3.0) or (_p60 is not None and _p60 <= 30.0):
                            _adir = "BEARISH"
                        elif (_kc_bull and (_c20 is None or _c20 > 0)) or (_c20 is not None and _c20 > 3.0) or (_p60 is not None and _p60 >= 70.0):
                            _adir = "BULLISH"
                        else:
                            _adir = "OSCILLATION"
                else:
                    # 短线：保持原口径（UNKNOWN→NEUTRAL，不放宽不收紧），短线靠动量不靠左侧严选
                    _adir = "OSCILLATION"
                _r = _bg.analyze_snaps(
                    [x for x in _snap2 if (x.get("date") or "") <= ctx.asof],
                    _base, _adir)
                if _r:
                    if period in ("mid", "long"):
                        # 中长线：analyze_snaps 无 score 字段，用 passCount×6 构造严选分
                        s_an = float(_r.get("passCount") or 0.0) * 6.0
                    else:
                        # 短线：保持原「纯动量」口径（s_an=0，六项严选仅作软通过标记）
                        s_an = 0.0
                    an_passed = bool(_r.get("passed"))
            except Exception:  # noqa: BLE001
                s_an = None
        if s_an is not None:
            # 中长线：六项严选硬筛（passed=False 淘汰，恢复三态语义）；短线保持软分 ×0.75。
            # 防守高息候选豁免：银行/电力等蓝筹不满足「温和放量/距高点跌15%」，但弱势里
            # 抗跌稳健（对标三态 n_smart 的防守兜底保留），不过则给保底分 30 而非淘汰。
            # 防守豁免仅中长线生效 —— 短线保持原口径（不受防守候选干扰）。
            _def_set = ctx.get("defensive_codes") or set()
            # 熊市深跌超跌豁免（2026-11-03）：科创50空头/大盘跌透时，5日跌≥8%且pos60≤20
            # 的票即使不过六项严选也给保底分，让「超跌博β反弹」能进候选（否则熊市0开仓）。
            _bear_oversold = False
            # 2026-11-18：熊市超跌豁免的板块指数也按票选（创业→cyb，科创→kc，主板→跌透rg）
            _cc = str(cid or "")
            _board_bear = ((_kc_lbl == "下") if _cc.startswith(("sh688", "sh689"))
                           else (((prior.get("cyb") or {}).get("label") == "下")
                                 if _cc.startswith(("sz300", "sz301")) else False))
            if _bear_bias and (_rg == "跌透" or _board_bear):
                if -m5 >= 8.0 and pos <= 20.0:
                    _bear_oversold = True
            if period in ("mid", "long") and cid in _def_set and not an_passed:
                s = max(s_an, 30.0)
            elif period in ("mid", "long") and _bear_oversold and not an_passed:
                s = max(s_an, 35.0)
            elif (not an_passed and period in ("mid", "long")
                  and _relax_value_keep(ctx, cid, period)):
                # 2026-11-29 长线价值豁免：过了「高息×周期×分红融资比」价值闸的票，
                # 不过六项严选（站年线/MA250上行/缩量…）时**降权保留**而不是淘汰 ——
                # 六项严选是短线入场条件，高息周期股常在周期低位（股价低于年线），
                # 硬淘汰会让长线宇宙恒定为空。降权分 = 严选通过数×6（越接近通过越优先）。
                s = max(s_an, 20.0)
            elif not an_passed and period in ("mid", "long"):
                continue
            else:
                s = s_an if an_passed else s_an * 0.75
            # ── 左右互补：右侧动量项（2026-11-02 用户需求）────────────────────
            # 四相基础分全部来自 analyze_snaps（六项严选/粘合低吸 = 纯左侧），
            # 牛市里系统性漏掉"已经在走强"的票（三态 n_multihot/n_merge 的强项）。
            # 这里叠一个 0~1 的动量强度：20 日涨幅 + 距 60 日高 + 放量。
            # 关掉：PHASE_MOM_W=0；权重：XML momentumW / 环境变量 PHASE_MOM_W（默认 10）。
            try:
                _wm = float(cfg.get("momentumW") if cfg.get("momentumW") is not None
                            else os.environ.get("PHASE_MOM_W", "10") or 10)
            except (TypeError, ValueError):
                _wm = 10.0
            if _wm:
                c20 = _chg(cl, 20) or 0.0
                _hi = max(cl[-60:]) if len(cl) >= 60 else max(cl)
                _dist = ((cl[-1] / _hi - 1.0) * 100.0) if _hi else -15.0
                mom = (0.45 * min(1.0, max(-1.0, c20 / 20.0))
                       + 0.35 * min(1.0, max(0.0, (_dist + 15.0) / 15.0))
                       + 0.20 * min(1.0, max(0.0, (vr - 1.0))))
                s += _wm * mom
        else:
            s += W_MOM5 * min(1.5, max(-1.0, m5 / 5.0))
            s += W_POS * (1.0 - abs(pos - 55.0) / 55.0)
            s += W_AMP * (1.0 if 2.0 <= amp <= 6.0 else (0.4 if amp < 2.0 else 0.55))
            s += W_VOLR * (1.0 if 1.0 <= vr <= 2.5 else (0.30 if vr < 1.0 else 0.20))

        sec = ind.get(str(cid)[-6:], "")
        b = boards.get(sec) or {}
        rel_rank = _f(b.get("relRank"), 0.5)
        s += W_BOARD * (rel_rank - 0.5) * 2.0
        cd = (cand_map.get(sec) or {}).get(cid)
        if cd:
            s += W_DIFF * (_f(cd[0], 0.5) - 0.5) * 2.0
        s -= P_HIGH * max(0.0, pos - 90.0) / 10.0

        # ── 经验因子（三态 的沉淀）：C1 段跳过，只留给 C2 ──
        exp = {"delta": 0.0, "tags": [], "parts": {}}
        if stage in ("all", "c2") and use_factors and exp_factors:
            try:
                exp = exp_factors(snaps, off=factor_off, code=cid, period=period)
                s += exp["delta"] * exp_scale
                if exp.get("hard"):
                    hard.append((cid, "high_dump_stall"))
            except Exception:  # noqa: BLE001
                pass

        # ── 板块层系数（龙头启动 + GSP 状态），只乘不改候选集：同样只留给 C2 ──
        coef = 1.0
        if stage in ("all", "c2") and board_coef:
            try:
                coef = board_coef(b.get("launch"), None,
                                  b.get("state") if w_gsp else None,
                                  w_launch=w_launch, sign=launch_sign)
                s *= coef
            except Exception:  # noqa: BLE001
                coef = 1.0

        # ── 板块偏好（2026-11-01 数据驱动修正）──────────────────────────────
        # 实测对照（70 锚点，短线 top1，fwd20）：
        #   三态 26 个样本 **26/26 全主板**，胜率 57.7%
        #   四相 19 个样本 **19/19 全双创/科创**，胜率 42.1%（牛市 -0.03% vs 三态 +3.88%）
        # 双创弹性大但方差大，在「N 日收盘胜率」口径上系统吃亏。给主板小幅加成、
        # 双创/科创折价，把候选结构拉回与三态同分布。PHASE_BOARD_PREF=0 可关闭。
        s *= _board_pref(cid)

        # ── 群体心理「位置 × 市场状态」系数（2026-11-01 横截面实证，docs §33）──
        # 样本：主板池 2016-2026、每 5 交易日采样（强势 82 / 震荡 393 / 跌透 46 个 top1 样本）、
        # fwd20 胜率。结论是**同一套位置规则不能跨状态通用**：
        #   强势市：pos60≥90 且放量 → 57.5%（基线 50.0%）；低位≤40 → 40.3%（-9.7pp）
        #   震荡市：pos60≤20 → 49.5%（基线 45.8%，+3.7pp）；「低位+放量+MA20上翘」仅 46.2%
        #   跌透市：pos60≥90 且放量 → 63.6%（基线 56.5%）；单纯超跌 ≤20 只有 58.7%
        # → 强势/跌透都该「要位置 + 要放量」，只有震荡市该「要低位」。
        # 关掉：PHASE_PSY_POS=0 / PHASE_PSY_VOLUP=0。
        # 注意：regime 是 `_market_env.state3` 的中文标签（跌透/中线/强势），不是英文枚举
        _rg = str(((getattr(ctx, "market", None) or {}).get("regime") or ""))
        # ⚠️ 2026-11-01 实测翻案：位置系数**默认关闭**。
        # 隔离实验 `psy_pos_bt.py`（71 周锚点、top1、fwd20，口径 = analyze_snaps 打分）：
        #   · 乘系数（×1.10/×0.85）：选了同一只票 100%（连 amp5 都不变）→ 完全无效，
        #     因为 analyze_snaps 选出的 top1 位置本就在 pos60 40~70。
        #   · 换绝对分（+10/-6）：top1 只有 24% 不变，但**震荡市胜率 64.2% → 49.1%（-15.1pp）**、
        #     强势 28.6% → 35.7%（略好）、跌透 n=4 不可信。
        # → 教训：横截面单因子（全池 pos60 分桶）的边际效应，**不能硬叠加到已高度筛选的打分顶部**，
        #   否则等于用弱信号替换强信号。保留开关供后续实验：PHASE_PSY_POS=1 才启用（加法版）。
        if (str(os.environ.get("PHASE_PSY_POS", "0")).strip().lower() in ("1", "on", "true", "yes")):
            _adj = 0.0
            if _rg == "强势":
                _adj += 8.0 if pos >= 90.0 else (-8.0 if pos <= 40.0 else 0.0)
            elif _rg == "跌透":
                _adj += 8.0 if pos >= 90.0 else 0.0
            else:                                     # 中线（震荡市）
                _adj += 10.0 if pos <= 20.0 else (4.0 if pos <= 40.0 else (-6.0 if pos >= 70.0 else 0.0))
            s += _adj
        # 群体心理要素①「成交量持续跟进」：强势/跌透市 top1 胜率 +7pp 以上（横截面 +4.9pp），
        # 震荡市仅 +1.5pp → 只在强势/跌透给**绝对加分**（乘数在这里同样推不动排序）。
        if (str(os.environ.get("PHASE_PSY_VOLUP", "1")).strip().lower() not in ("0", "off", "false", "no")
                and _rg in ("强势", "跌透") and len(snaps) >= 2):
            _v1, _v0 = _f(snaps[-1].get("volume")), _f(snaps[-2].get("volume"))
            if vr >= 1.2 and _v1 > _v0:
                s += 4.0

        # ── 熊市超跌反弹（2026-11-03 用户需求 + `_bear_rebound_bt` 实证）──────────
        # 科创50空头/大盘跌透不再空仓，改「超跌博 β 反弹、弹了就跑」：
        #   实测 708 票/43.9 万样本：5日跌≥8% 且 pos60≤20 → 峰值口径 94.2%、收盘5日
        #   +3.44%/胜 58.5%；熊市追动量（20日仍涨）20 日 −7.6%/胜 16.7% 是唯一该避开的。
        #   故熊市给深跌超跌票加分、给「仍在高位上涨」的票减分，把候选拉到超跌侧。
        # 2026-11-18：熊市 bias 也按板块指数（复用上方 _board_bear，不再用科创50一刀切）
        if _bear_bias and (_rg == "跌透" or _board_bear):
            _drop5 = -(_chg(cl, 5) or 0.0)          # 5 日跌幅（正=跌）
            _c20 = _chg(cl, 20) or 0.0
            if _drop5 >= 8.0 and pos <= 20.0:
                s += 16.0                           # 深跌超跌：最值得博反弹
            elif _drop5 >= 5.0:
                s += 6.0
            if _c20 > 3.0 and pos > 50.0:
                s -= 12.0                           # 熊市里仍高位上涨：不追

        # ── WBO 低位买点作为标准买入时机加分（2026-12-20 用户口径：WBO 通用化）──
        # 长线四相 C2 段（池 ~100 只）叠加：当前 bar 处于 WBO 波浪买点 → +6 分（提高买点盈亏比）。
        # 中线已直接改用 wbo_mid（WBO 选股）；ETF 已内置 wboLowBuy；短线本来就是 wbo_short。
        # 开关 PHASE_WBO_BONUS=0 可关。
        if period == "long" and stage in ("c2", "all"):
            try:
                _wbo_b = float(os.environ.get("PHASE_WBO_BONUS", "6") or 6)
            except (TypeError, ValueError):
                _wbo_b = 6.0
            if _wbo_b > 0 and len(snaps) >= 80:
                try:
                    from wave.elliott_wave import wave_signals as _wave_signals
                    _sub = snaps[-250:]
                    _h = [_f(x.get("high")) or _f(x.get("close")) for x in _sub]
                    _l = [_f(x.get("low")) or _f(x.get("close")) for x in _sub]
                    _c = [_f(x.get("close")) for x in _sub]
                    if min(_h) > 0 and min(_l) > 0 and min(_c) > 0:
                        _ws = _wave_signals(_h, _l, _c, mode="both", adaptive=True, k=3.0)
                        if (len(_sub) - 1) in _ws:
                            s += _wbo_b
                except Exception:  # noqa: BLE001
                    pass

        s = max(0.0, min(100.0, s))
        scored.append((cid, round(s, 3)))
        feats[cid] = {"pos60": round(pos, 1), "amp20": round(amp, 2),
                      "volr": round(vr, 2), "chg5": round(m5, 2),
                      "board": sec, "relRank": round(rel_rank, 3),
                      "launch": (b.get("launch") or {}).get("score"),
                      "coef": round(coef, 3), "exp": exp["delta"],
                      "expTags": exp["tags"], "period": period}
    scored.sort(key=lambda x: -x[1])
    n_before = len(scored)
    # 入选线：默认绝对分 minScore（65/60/55）；scorePct>0 时改用**池内分位**
    # （2026-11-02：绝对分标尺会随基础分口径漂移，实测 C1 中位只剩 8.7、最高 58.5，
    #  65 分线落在极右尾 → 候选坍缩到 0~2 只。分位线不随口径漂移。）
    try:
        score_pct = float(cfg.get("scorePct") if cfg.get("scorePct") is not None
                          else _tune(ctx, "scorePct", 0.0))
    except (TypeError, ValueError):
        score_pct = 0.0
    if stage != "c1":
        if 0 < score_pct < 1 and len(scored) >= 5:
            _k = max(1, int(round(len(scored) * score_pct)))
            scored = scored[:_k]
        # 2026-11-04 修：minScore 与 scorePct 必须**串联**。原来写的是 elif，
        # 只要配了 scorePct（=0.3，生产默认）就把 minScore 彻底旁路 ——
        # 因此历史上把 minScore 调 15/25/65 都完全没反应，也不要据此下任何结论。
        # 口径对齐 `_phase_c_tune --grid`：先按分位截断出 C2 池，再卡绝对分。
        if min_score > 0:
            scored = [(c, s) for c, s in scored if s >= min_score]
    n_min_cut = n_before - len(scored)      # C1 段恒为 0（不过滤），别把截断算成 minScore 砍的
    if stage == "c1" and max_out > 0:
        scored = scored[:max_out]
    # 2026-12-17：MACD 绿区过滤 —— 仅中线/长线四相链（period ∈ mid/long）。
    # 短线 phase 链 period=short → filter_pairs 原样透传，做T链不走本函数。
    # 回测 §194：20日绿区 PF 0.97(负期望) vs 红区 1.37；5日几乎无差，故不含短线。
    if stage != "c1" and period in ("mid", "long"):
        try:
            from signals.macd_hist_gate import filter_pairs as _macd_filter
            scored = _macd_filter(ctx, scored, {"mid", "long"})
        except Exception:  # noqa: BLE001
            pass
    ctx.stage(node.id, scored)
    ctx.stage("phase_feats", feats)
    if stage != "c1":
        ctx.stage("phase_hard", hard)
        # 2026-11-01：给「三态验证节点」当上游别名。
        # 旧节点（strict_selection / reversal_pick / macro_event_bias …）内部硬编码
        # 读 ctx.get("n_boost") / ctx.get("n_merge")，四相链里没有这两个 node id，
        # 不广播就会读到空 → 整段旧节点直接清空候选（静默断链）。
        # 只做别名广播，不改分值、不改候选集。
        ctx.stage("n_boost", scored)
        ctx.stage("n_merge", scored)
    if getattr(ctx, "notes", None) is not None:
        ctx.notes.append("phase_score[%s] %d 只（minScore=%.0f 砍 %d；经验因子=%s，硬剔除候选=%d%s）"
                         % (stage, len(scored), min_score, max(0, n_min_cut),
                            "on" if use_factors else "off", len(hard),
                            "，截断到 %d" % max_out if (stage == "c1" and max_out > 0) else ""))
    return scored


# ======================== Phase D：决策相（只否决，不改分） ========================

def _swing_lows(lows, left=5, right=2):
    """摆动低点索引（窗口内局部最小），对应三态 `_cw_swing_lows`。"""
    out = []
    n = len(lows)
    for i in range(left, n - right):
        w = lows[i - left:i + right + 1]
        if lows[i] == min(w):
            out.append(i)
    return out


def _channel_state(snaps, idx, win=120):
    """上升通道破位（摆动低点连线为下轨、外推到当前收盘）。

    对应三态 `channel_weave_filter` 的 `_cw_channel_state`。
    返回 (in_up_channel, broken)：in_up=低点抬升(斜率>0)，broken=升势中收盘跌破下轨。
    """
    if idx < win:
        return (None, None)
    seg = snaps[idx - win:idx + 1]
    lows = [_f(s.get("low")) for s in seg]
    cl = _f(snaps[idx].get("close"))
    if cl <= 0:
        return (None, None)
    sl = _swing_lows(lows)
    if len(sl) < 2:
        return (None, None)
    i1, i2 = sl[-2], sl[-1]
    if i2 - i1 < 5:
        return (None, None)
    y1, y2 = lows[i1], lows[i2]
    slope = (y2 - y1) / float(i2 - i1)
    if slope <= 0:
        return (False, False)
    lower_now = y2 + slope * float((win - 1) - i2)
    return (True, cl < lower_now)


def _weave(snaps, idx, win=10, amp_max=0.025, rev_ratio=0.5):
    """日线织布机：近 win 日平均振幅小 + 涨跌方向频繁反转。对应三态 `_cw_weave`。"""
    if idx < win:
        return None
    seg = snaps[idx - win + 1:idx + 1]
    amps, rev, prev = [], 0, None
    for s in seg:
        h = _f(s.get("high")); lo = _f(s.get("low"))
        o = _f(s.get("open")); c = _f(s.get("close"))
        if lo <= 0:
            return None
        amps.append((h - lo) / lo)
        d = 1 if c >= o else -1
        if prev is not None and d != prev:
            rev += 1
        prev = d
    if not amps:
        return None
    return (sum(amps) / len(amps) < amp_max) and (rev >= win * rev_ratio)


def phase_veto(ctx, node, inputs):
    """否决环：只做少数几条有把握的硬规则，其余一律保留（否决不改分）。"""
    cfg = node.config or {}
    drop_downtrend = str(cfg.get("dropDowntrend", "true")).lower() != "false"
    # 追高阈值走周期档位（短 95/7、中 97/8、长 99/10），XML 不写即生效
    drop_chase_pos = _f(cfg.get("chasePos"), _tune(ctx, "chasePos", 95.0))
    drop_chase_chg = _f(cfg.get("chaseChg"), _tune(ctx, "chaseChg", 7.0))
    drop_lone = str(cfg.get("dropLoneLeader", "true")).lower() != "false"
    # 2026-11-02：上升通道破位/织布机 否决（对应三态 channel_weave_filter，regime-conditional）
    drop_cw = str(cfg.get("dropChannelWeave", "true")).lower() != "false"
    # 2026-11-02：追涨中段否决（_phase_loser_mine 挖出：pos>80 高位 胜率48.5%、chg20 0~10 温和上涨47.9%）
    drop_chase_loose = str(cfg.get("dropChaseLoose", "true")).lower() != "false"
    # 2026-11-02：机构票否决（仅短线；_phase_loser_mine 短线 机构票 -2.79%/44.4%，中线转正故不分周期）
    drop_inst = str(cfg.get("dropInstitution", "true")).lower() != "false"
    prior_key = cfg.get("priorNode") or "n_prior"
    prior = ctx.get(prior_key) or {}
    boards = prior.get("boards") or {}
    regime = prior.get("regime") if isinstance(prior, dict) else ""
    period = (ctx.adaptive or {}).get("period", "short")

    # 顶层轮次闸门（2026-11-01）：大盘 × 科创50 不满足就整轮空仓。
    # 放在 D 相是最省事的位置 —— 5 层结构不变，E 相自然拿到空候选、不下单。
    apply_gate = str(cfg.get("gate", "true")).lower() != "false"
    gate = prior.get("gate") or {}
    if apply_gate and gate and gate.get("allow") is False:
        ctx.stage(node.id, [])
        ctx.stage("phase_veto", [])
        if getattr(ctx, "notes", None) is not None:
            ctx.notes.append("phase_veto 整轮空仓（闸门：%s / %s）"
                             % (gate.get("level") or "-", gate.get("reason") or "-"))
        return []

    src = cfg.get("srcNode")
    # 2026-11-04 A/B 开关：`PHASE_LEGACY_WEIGHT=0` → 忽略 C 相新移植的
    # 「量价/板块/反转/通道」加权层，直接读 C2 原生分（= 移植前的四相行为）。
    # 用途：`phase_attr.py` / `phase_chain_bt.py` 回溯时可复现「改前 vs 改后」。
    if os.environ.get("PHASE_LEGACY_WEIGHT", "1").strip().lower() in ("0", "false", "off", "no"):
        src = "n_score2"
    pool = _pairs(ctx.get(src)) if src else []
    if not pool:
        pool = _pairs(inputs) or _pairs(ctx.get("n_score2")) or _pairs(ctx.get("n_score"))
    # Phase C 标记的「高位放量滞涨」（DUMP 里唯一前向显著为负的子集）
    hard_list = ctx.get("phase_hard") or []
    hard_set = {h[0] if isinstance(h, (list, tuple)) else h for h in hard_list}
    out, veto = [], []
    for cid, sc in pool:
        if cid in hard_set:
            veto.append((cid, "high_dump_stall"))
            continue
        snaps = _snaps(ctx.cache or {}, cid)
        cl = _closes(snaps)
        if len(cl) < 60:
            out.append((cid, sc))
            continue
        ma5, ma10, ma20 = _ma(cl, 5), _ma(cl, 10), _ma(cl, 20)
        pos = _pos60(cl)
        chg1 = _chg(cl, 1)
        chg20 = _chg(cl, 20)
        if drop_downtrend and ma5 and ma10 and ma20 and ma5 < ma10 < ma20 and chg20 < -10:
            # 2026-11-27 用户口径：阳包阴豁免。下跌趋势中若今日出现阳包阴
            #（昨阴今阳、实体完全吞没、放量），视为转折候选，不硬删、只降权保留。
            # BUG8修：①默认关闭（阳包阴整体 f5 +0.48%/胜48.5% 无边际，不该默认放松硬风控）；
            # ②统一调 _engulf_bull.engulf_detect()（含 high>low 非一字校验），不自己手搓口径。
            _yby_ok = False
            if str(os.environ.get("PHASE_ENGULF_EXEMPT", os.environ.get("PHASE_YBY_EXEMPT", "0"))).strip().lower() in ("1","on","true","yes") and len(snaps) >= 6:
                try:
                    from signals.engulf_bull import engulf_detect as _engulf_detect
                    _yby_ok = bool(_engulf_detect(snaps, len(snaps)-1, 1.0))
                except Exception:
                    _yby_ok = False
            if _yby_ok:
                out.append((cid, sc - 6.0))  # 保留但降权（阳包阴是弱信号：f5 +0.48%/胜48.5%）
                if getattr(ctx, "notes", None) is not None:
                    ctx.notes.append("phase_veto 阳包阴豁免 %s（下跌趋势但形态转折，降权保留）" % cid)
            else:
                veto.append((cid, "downtrend"))
                continue
        if pos > drop_chase_pos and chg1 > drop_chase_chg:
            veto.append((cid, "chase_high"))
            continue
        # 追涨中段否决（regime-conditional，2026-11-02 数据驱动）：
        #   强势市允许追龙头（强势市 pos>90+放量 胜率 57.5% 最优）；中线/跌透里追高必亏。
        if drop_chase_loose and regime != "强势":
            if pos >= 80 and chg20 > 0:
                veto.append((cid, "chase_high_loose"))
                continue
            if pos >= 50 and 0 < chg20 <= 10:
                veto.append((cid, "mid_trend_chase"))
                continue
        # 强动量追涨（短线）：20日已涨 ≥12% 仍在追，短线均值回归（挖矿：chg20>=10 短线 -1.27%）
        # 注：2026-11-02 试过扩展到中长线（chg20>=20），反而误杀「趋势启动」票，配对差
        # -6.23→-6.90pp，故保持仅短线。中长线追高靠别的规则（chase_high_loose/通道破位）。
        if drop_chase_loose and period == "short" and chg20 >= 12:
            veto.append((cid, "momentum_chase"))
            continue
        if drop_lone:
            sec = _industry_ext().get(str(cid)[-6:], "")
            b = boards.get(sec) or {}
            if b.get("diffusion") == "恶性孤龙" and b.get("leaderCode") == cid:
                veto.append((cid, "lone_leader"))
                continue
        # 机构票否决（仅短线，2026-11-02 _phase_loser_mine：短线机构票 -2.79%/44.4%，
        # 中线 +1.65%、长线 +9.99% 转正 → 只砍短线，不误杀中长线）
        if drop_inst and period == "short":
            try:
                from phase.phase_factors import control_factor as _ctl
                _c = _ctl(snaps, code=cid)
                if getattr(_c, "label", "") in ("机构票", "多主力博弈"):
                    veto.append((cid, "institution"))
                    continue
            except Exception:  # noqa: BLE001
                pass
        if drop_cw:
            # 2026-11-02：上升通道破位 / 织布机（三态 channel_weave_filter 的 D 相否决版）
            _n = len(snaps)
            in_up, broken = _channel_state(snaps, _n - 1, 120)
            # 破位 = 走弱；但只在强势市才否决——中线/跌透里「破位」多为洗盘/超跌反弹前兆，
            # 实测(70锚点)强势市否决可提升 top1 +0.9pp，中线/熊市否决反而砍掉反弹票(-2.2pp)。
            if in_up is True and broken and regime == "强势":
                veto.append((cid, "channel_break"))
                continue
            if period in ("short", "mid") and _weave(snaps, _n - 1, 10, 0.025, 0.5):
                veto.append((cid, "weave"))
                continue
        out.append((cid, sc))
    ctx.stage(node.id, out)
    ctx.stage("phase_veto", veto)
    if getattr(ctx, "notes", None) is not None:
        ctx.notes.append("phase_veto 保留 %d 剔除 %d" % (len(out), len(veto)))
    return out


# ================= 通用轮次闸门（ETF / 分红 / 抄底 等非四相链复用） =================

def phase_gate(ctx, node, inputs):
    """通用顶层闸门：读 A 相先验（或现场算），不满足就输出空 → 下游自然不下单。

    config:
      mode       stock / etf / dividend / dip（默认 stock，规则见 `gate_of`）
      priorNode  默认 n_prior。找不到时现场只算「大盘 state3 + 科创50 trend3」，不算板块（快）
      dropAll    true（默认）=不通过返回空；false=只打标记放行（观察用，不拦）
      srcNode    可选，显式指定要过滤的上游；缺省用 inputs

    为什么单独做一个节点：ETF / 分红 / 抄底原来各写各的门控（有的干脆没有），
    现在统一成「同一份大盘×科创判定 + 不同 mode」，规则差异集中在 `gate_of` 一处。
    """
    cfg = node.config or {}
    # gateMode 优先取节点 cfg，其次 usecase 的 <config>（usecase 只有一份，node 各链共用）
    _ucfg = getattr(ctx, "usecase_cfg", None) or {}
    mode = str(cfg.get("mode") or _ucfg.get("gateMode") or "stock").strip().lower()
    prior_key = cfg.get("priorNode") or "n_prior"
    drop_all = str(cfg.get("dropAll", "true")).lower() != "false"

    prior = ctx.get(prior_key) or {}
    gate = prior.get("gate") if isinstance(prior, dict) else None
    kc = prior.get("kc") if isinstance(prior, dict) else None
    if not gate:
        # 现场兜底：只要大盘 + 科创，不算板块（避免在 ETF 链上跑 GSP 重活）
        from market.market_env import state3, trend3
        bench = _snaps(ctx.cache or {}, "sh000001") or _snaps(ctx.cache or {}, "sh000300")
        st = state3(bench) if bench else {"label": "中线", "chg5": 0.0}
        kc_snaps = _snaps(ctx.cache or {}, "sh000688")
        kc = trend3(kc_snaps) if kc_snaps else {"label": "平"}
        allow, cap_scale, level, reason = gate_of(
            st.get("label") or "中线", kc.get("label"), mode=mode,
            idx_chg5=st.get("chg5") or 0.0)
        gate = {"allow": allow, "mode": mode, "level": level,
                "capScale": cap_scale, "reason": reason}

    payload = {
        "as_of": getattr(ctx, "asof", None),
        "mode": mode,
        "allow": bool(gate.get("allow")),
        "level": gate.get("level"),
        "capScale": gate.get("capScale"),
        "reason": gate.get("reason"),
        "regime": (prior or {}).get("regime") if isinstance(prior, dict) else None,
        "kc": kc,
    }
    ctx.stage(node.id, payload)

    src = cfg.get("srcNode")
    data = ctx.get(src) if src else inputs
    if not payload["allow"] and drop_all:
        if getattr(ctx, "notes", None) is not None:
            ctx.notes.append("phase_gate[%s] 空仓：%s" % (mode, payload["reason"]))
        # emptyAs=json：把空值做成「上游同类型的否决对象」，插在 DAG 中间也不会把
        # 下游（如 etf_pure_screen 期待 {ok:bool}）喂成 list 而崩掉。
        if str(cfg.get("emptyAs") or "").strip().lower() == "json":
            return {"ok": False, "allow": False, "mode": mode,
                    "note": payload["reason"] or "轮次闸门不放行"}
        return []
    if getattr(ctx, "notes", None) is not None:
        ctx.notes.append("phase_gate[%s] %s（%s）" % (
            mode, "放行" if payload["allow"] else "只标记", payload["level"]))
    return data if data is not None else []
