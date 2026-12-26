# -*- coding: utf-8 -*-
"""
XML DAG 当日选股（exe/APK 共用 XML 的 Python 引擎接口，供 codebuddy 盘段守护调用）。

背景：codebuddy PC 守护原先盘段首刷跑 smalltools/bt/regime/full_cycle_backtest.py
（回溯+拟合）。用户决策（2026-09-04）：codebuddy 不再调用 smalltools 的回溯与拟合，
改由本接口直接跑 APK/exe 共用的 assets/usecases XML DAG（usecase_pipeline.py），
选股结果与 App/PC DAG 完全同源。

逻辑：
  1. 读 data/kline_store.json（与回测同源数据，只作行情输入，不做回溯/拟合）；
  2. 按 usecase XML（short/mid/long）依次跑 UseCaseRunner(asof=当日)；
  3. 每周期取 DAG 订单（generate_orders 输出，已含各过滤环节）→ 当日 DAG 候选；
  4. 写 AutoQuant/data/dag_screen_latest.json，供 codebuddy 整轮推送读取展示。

两段式提速（2026-09-10 加入，默认行为不变）：
  - 全池 224 只若每段都拉当日数据很慢（逐只日K接口 network 抖动时 17min）。
  - 新增 --prescreen：只用缓存截至 asof(=T-1) 的历史做「单调判死」过滤（ST/退市/
    历史<30日/均线深度空头/收盘远低于MA20/年线下深跌），输出幸存 secid 名单。
    这些项 T-1 不满足则 T 盘中也不可能翻盘，可安全前置、零下载、零误杀当日订单。
    注意：不能用「把 T-1 整跑一遍 DAG」当预筛——analyze_snaps/trend_follow_scan
    的当日动量确认项（当日涨幅/放量/站上均线/贴新高）会把「今天才启动」的票误杀
    （实测 9/8→9/9：通鼎互联 sz002491 会被误杀）。
  - 新增 --codes：只对指定候选精筛，当日仅需给这些票拉数据。
    过滤个股时始终保留指数键（sh000001/sz399001/sz399006…），供引擎大盘研判兜底。
    警告(实测 2026-09-10)：XML DAG 收敛节点(smart_money_filter top50 / ai_predict takeN)
    是【全池级排序】——裁池会改变竞争边界，输出订单与全池精筛不一致（9/8→9/9 实测：
    订单从 华新/长飞/景旺 漂成 石化/生益/江铜）。因此 --codes 仅用于降级探查/离线
    对比，正式盘段流程请用全池精筛（下载瓶颈已被批量实时快路径消除：224只≈8请求~20s）。

用法：
  python usecase_screen.py                                  # 全池精筛 asof=缓存最新
  python usecase_screen.py --prescreen --asof 2026-09-08    # T-1 预筛输出幸存名单
  python usecase_screen.py --codes data/prescreen_2026-09-08.json --asof 2026-09-09
  python usecase_screen.py --codes sh600801,sh601869,...    # 内联候选
  python usecase_screen.py --snapshot 20260910 --out data/dag_screen_lunch.json
      # 盘中实时快照层(2026-09-10)：qtg 批量实时拉全池当日价(20s, 不写历史缓存)
      # → 内存叠当日记根(asof=今日) → 全池 DAG 当日盘中选股。仅供 11:30/午间推送，
      # 收盘定格仍以 15:00 后固化日K + --asof 今日 的全池精筛为准。
"""
import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
_AUTOQUANT = HERE
_SMALLTOOLS = os.path.normpath(os.path.join(HERE, "..", "smalltools"))
_USECASES = os.path.normpath(os.path.join(HERE, "..", "app", "src", "main", "assets", "usecases"))
for _p in (_AUTOQUANT, _SMALLTOOLS, _USECASES):
    if _p not in sys.path:
        sys.path.insert(0, _p)

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from bt.regime.full_cycle_backtest import limit_up_flag, load_cache  # noqa: E402
from usecase_pipeline import NODE_IMPLS, UseCaseRunner, engine_fingerprint  # noqa: E402
from usecase_period_map import resolve_usecase, stake_of  # noqa: E402

# 周期: usecase id -> 中文标签
PERIODS = [("short", "短线"), ("mid", "中线"), ("long", "长线")]
DEFAULT_OUT = os.path.join(_AUTOQUANT, "data", "dag_screen_latest.json")
INDEX_PREFIX = ("sh000", "sz399")  # 引擎大盘研判/市场MA所需的指数键，过滤时始终保留


def _market_stake(cache, asof):
    """当日大盘 regime -> 三态 stake（与四相 A 相同口径 `_market_env.state3`）。

    四相链把「哪种行情」做成 usecase 的一部分：结构由 period 定，
    stake 定仓位上限与止损档。这里按实测 regime 选，避免「已经跌透还按
    bullish 的 15% 仓位干」。
    """
    label = "中线"
    try:
        from market.market_env import state3
        snaps = (cache.get("sh000001") or {}).get("snaps") or []
        if not snaps:
            snaps = (cache.get("sh000300") or {}).get("snaps") or []
        if asof:
            snaps = [s for s in snaps if (s.get("date") or "") <= asof]
        st = state3(snaps) if snaps else {}
        label = st.get("label") or "中线"
    except Exception:  # noqa: BLE001
        pass
    return stake_of(label)  # 与 quad_refresh/回测共用同一套三态归一

# ───────────────────────── 单调判死预筛 ─────────────────────────
_STOP_WORDS = ("ST", "退", "PT")


def _avg(x):
    return sum(x) / len(x) if x else 0.0


def prescreen_reasons(snaps, name):
    """宽松单调判死：asof 前不满足 -> asof+1 几乎不可能满足。宁放过、不漏杀。"""
    reasons = []
    if len(snaps) < 30:
        reasons.append("历史<30日")
    if any(w in name for w in _STOP_WORDS):
        reasons.append("ST/退市")
    if reasons:
        return reasons
    closes = [s["close"] for s in snaps]
    latest = snaps[-1]
    ma5 = _avg(closes[-5:])
    ma10 = _avg(closes[-10:])
    ma20 = _avg(closes[-20:])
    ma60 = _avg(closes[-60:]) if len(closes) >= 60 else None
    ma250 = _avg(closes[-250:]) if len(closes) >= 250 else None
    if ma20 and ma5 < ma20 * 0.95 and ma10 < ma20 * 0.97:
        reasons.append("均线深度空头 ma5<ma20*0.95")
    if ma60 and ma20 < ma60 * 0.97 and latest["close"] < ma20:
        reasons.append("MA20<MA60*0.97 且收于MA20下")
    if ma20 and latest["close"] < ma20 * 0.92:
        reasons.append("收盘远低于MA20(>8%)")
    if ma250 and ma20 < ma250 * 0.95 and latest["close"] < ma250:
        reasons.append("MA20<MA250*0.95 且收于年线下")
    return reasons


def prescreen(cache, asof):
    """跑单调判死，返回 (survivors 列表, dead dict: secid -> {name, reason})。"""
    survivors, dead = [], {}
    for secid, ent in cache.items():
        name = ent.get("name") or secid
        snaps = [s for s in ent.get("snaps", []) if s["date"] <= asof]
        reasons = prescreen_reasons(snaps, name)
        if reasons:
            dead[secid] = {"name": name, "reason": ";".join(reasons)}
        else:
            survivors.append(secid)
    return survivors, dead


def _parse_codes(codes_arg):
    """--codes 支持内联逗号列表 / json(取 survivors 键) / txt(逐行)。"""
    if not codes_arg:
        return None
    if os.path.isfile(codes_arg):
        try:
            with open(codes_arg, "r", encoding="utf-8") as f:
                obj = json.load(f)
            if isinstance(obj, dict) and obj.get("survivors"):
                return obj["survivors"]
            if isinstance(obj, dict) and obj.get("result"):
                # dag_screen_latest.json 兼容：取全周期订单并集
                codes = set()
                for v in obj["result"].values():
                    if isinstance(v, list):
                        codes.update(i["code"] for i in v if isinstance(i, dict))
                return sorted(codes)
            return None
        except Exception:
            with open(codes_arg, "r", encoding="utf-8") as f:
                return [ln.strip() for ln in f if ln.strip()]
    return [c.strip() for c in codes_arg.split(",") if c.strip()]


def _restrict_cache(cache, codes):
    """保留指数键 + codes 命中的个股；其余剔除（个股间无跨股统计依赖）。"""
    codes = set(codes)
    keep = set(codes) | {k for k in cache if k.startswith(INDEX_PREFIX)}
    return {k: v for k, v in cache.items() if k in keep}


def _attach_mid_arms(runner, items, cache, asof, notes=None):
    """中线四臂打标的安全外壳：任何异常都退化成「D 臂单标」，绝不影响中线出票。"""
    try:
        return _attach_mid_arms_impl(runner, items, cache, asof, notes)
    except Exception as e:  # noqa: BLE001
        print("[四臂] 打标失败，保持 D 臂单标: %s" % e, file=sys.stderr)
        for it in items:
            it.setdefault("arm", "D")
            it.setdefault("arm_agree", 1)
        return items


def _attach_mid_arms_impl(runner, items, cache, asof, notes=None):
    """中线四臂打标（2026-11-30，用户口径「A/B/C/D 全部保留 + 出票带标记」）。

    同一份 DAG stage 输出上重算 A/B/C/D/E（只重跑 n_ai→n_orders，毫秒级），然后：
      · MID_ARM_TAG=off  → 不重算，全部标 D（旧行为）
      · MID_ARM_TAG=tag  → 只打标，票集仍是 D 臂
      · MID_ARM_TAG=union（默认）→ D 臂整臂保留 + 名额余额用其它臂补齐
    每只票写入 arm（"B,C,D"）与 arm_agree（命中臂数）。
    """
    import usecase_pipeline as _UP
    mode = os.environ.get("MID_ARM_TAG", "union").strip().lower()
    if mode == "off":
        for it in items:
            it.setdefault("arm", _UP.MID_ARM_DEFAULT)
            it.setdefault("arm_agree", 1)
        return items
    try:
        arm_orders = _UP.eval_mid_arms(runner.ctx)
    except Exception as e:  # noqa: BLE001
        print("[四臂] 重算失败，按 D 臂单标: %s" % e, file=sys.stderr)
        arm_orders = {}
    if not arm_orders:
        for it in items:
            it.setdefault("arm", _UP.MID_ARM_DEFAULT)
            it.setdefault("arm_agree", 1)
        return items
    detail = " ".join("%s=%d" % (k, len(v or [])) for k, v in arm_orders.items())
    # 2026-12-01：按行情状态选主臂（用户口径「牛市/震荡/熊市各选哪个臂」）。
    #   MID_ARM_MODE=state（默认）→ 主臂取 MID_STATE_ARMS[state]，其余臂只补名额余额；
    #   MID_ARM_MODE=single       → 固定 D（旧口径，行为与打标前一致）。
    _arm_mode = os.environ.get("MID_ARM_MODE", "state").strip().lower()
    _prefer = [_UP.MID_ARM_DEFAULT]
    _state = ""
    if _arm_mode == "state":
        try:
            _md = (runner.ctx.stage_outputs or {}).get("n_market_direction") or {}
            if isinstance(_md, dict):
                _state = str(_md.get("direction") or _md.get("state") or "").upper()
            _state = _state or str(getattr(runner.ctx, "direction", "") or "").upper()
        except Exception:  # noqa: BLE001
            _state = ""
        _primary = _UP.MID_STATE_ARMS.get(_state) or _UP.MID_ARM_DEFAULT
        _prefer = [_primary] if _primary == _UP.MID_ARM_DEFAULT else [_primary, _UP.MID_ARM_DEFAULT]
        detail += " | state=%s 主臂=%s" % (_state or "?", _primary)
    if mode == "tag":
        tags = {}
        for arm, lst in arm_orders.items():
            for o in lst or []:
                _sid = o.get("secid") or o.get("code")
                if _sid:
                    tags.setdefault(_sid, []).append(arm)
        for it in items:
            _t = tags.get(it.get("code")) or [_UP.MID_ARM_DEFAULT]
            it["arm"] = ",".join(_t)
            it["arm_agree"] = len(_t)
        if notes is not None:
            notes.append("[四臂] %s（只打标，票集=D 臂）" % detail)
        print("[四臂] %s → 只打标" % detail)
        return items
    try:
        merged = _UP.merge_arm_orders(arm_orders, cap=5, prefer=_prefer)
    except Exception as e:  # noqa: BLE001
        print("[四臂] 合并失败，按 D 臂单标: %s" % e, file=sys.stderr)
        for it in items:
            it.setdefault("arm", _UP.MID_ARM_DEFAULT)
            it.setdefault("arm_agree", 1)
        return items
    if not merged and items:
        # 兜底：重算意外全空但基础运行有票 → 保留原票，单标 D（绝不凭空清空中线）
        print("[四臂] 重算结果为空但基础有 %d 只 → 保留原票并单标 D" % len(items),
              file=sys.stderr)
        for it in items:
            it.setdefault("arm", _UP.MID_ARM_DEFAULT)
            it.setdefault("arm_agree", 1)
        return items
    out = []
    for o in merged:
        sid = o.get("secid") or o.get("code")
        ent = cache.get(sid, {}) or {}
        out.append({
            "code": sid,
            "name": ent.get("name") or sid,
            "score": o.get("score", 0),
            "reason": (o.get("reason") or "pipeline")
                      + "｜臂" + str(o.get("arm") or _UP.MID_ARM_DEFAULT),
            "extra": dict(o.get("extra") or {}, arm=o.get("arm"),
                          arm_agree=o.get("arm_agree")),
            "limit_up": limit_up_flag(ent.get("snaps"), sid, ent.get("name") or "", asof),
            "arm": o.get("arm") or _UP.MID_ARM_DEFAULT,
            "arm_agree": o.get("arm_agree") or 1,
        })
    if notes is not None:
        _agree = sum(1 for x in out if (x.get("arm_agree") or 1) > 1)
        notes.append("[四臂] %s → 合并 %d 只（%d 只多臂共识；%s 优先保留，余额用其它臂补）"
                     % (detail, len(out), _agree, _prefer[0]))
    print("[四臂] %s → 合并 %d 只：%s"
          % (detail, len(out), ", ".join("%s[%s]" % (x["code"], x["arm"]) for x in out)))
    return out


def _nat_etf_banner(cache, asof):
    """国家队（汇金）宽基 ETF 份额动向（市场级横幅，无订单；2026-09-13 新增）。

    跑 `national_etf_share` usecase（与 APK 共用同一份 XML DAG），把 `n_nat_etf` 阶段输出
    收敛成推送/展示用的瘦身字典。**只贴市场级标签，不产生个股订单**，失败不影响主线选股。
    回答两件事：① 国家队（汇金）在买还是在卖；② 拐点发生在什么时间点。
    判定算法单一事实源 = smalltools/_etf_share_flow.py（本处只读资产，不重算）。
    """
    try:
        runner = UseCaseRunner("national_etf_share", cache=cache, asof=asof, period="mid")
        runner.run()
        s = runner.ctx.stage_outputs.get("n_nat_etf") or {}
    except Exception as e:  # noqa: BLE001
        print("[国家队ETF份额] 执行失败: %s" % e, file=sys.stderr)
        return {}
    if not s:
        return {}
    return {
        "as_of": s.get("as_of"),
        "available": s.get("available"),
        "updated": s.get("updated"),
        "verdict": s.get("verdict"),
        "level": s.get("level"),
        "lines": s.get("lines") or [],
        "lastTurn": s.get("lastTurn"),
        "huijin": s.get("huijin"),
        "attr": s.get("attr"),
        "push": s.get("push"),
        "why": s.get("why") or [],
        "funds": (s.get("funds") or [])[:10],
        "rule": s.get("rule"),
        "note": s.get("note"),
    }


def screen_dag(asof=None, out=None, prescreen_only=False, codes=None,
               cache=None, snapshot_meta=None):
    cache = load_cache() if cache is None else cache
    if not cache:
        print("缓存为空", file=sys.stderr)
        return 2
    # 2026-12-08 用户口径「无论如何都要过滤 ST 票」：全池在进入任何 pipeline 之前就剔除，
    # 避免 ST/退市票被选进短线/中线/长线/抄底（实测 kline_store 里仍有 *ST泉为/ST人福 等）。
    try:
        from util import stock_filter as _sf
        _st_codes = [c for c, e in cache.items()
                     if _sf.is_st_name((e or {}).get("name"))]
        for _c in _st_codes:
            cache.pop(_c, None)
        if _st_codes:
            print("[ST过滤] 剔除 %d 只：" % len(_st_codes)
                  + "、".join(str((_sf.name_of(_c, store=None) or _c)) for _c in _st_codes[:8]))
    except Exception as _e:  # noqa: BLE001
        print("[ST过滤] 跳过：%s" % str(_e)[:80])
    # 2026-12-08 用户口径「过滤完再取前 500，并配合主板开关」——与 APK StockPoolAggregator 同口径：
    #   次新（<60 根）/ 停牌（末根 volume=0）/ 面值 <1 元 / 主板开关（SCREEN_MAINBOARD=1）。
    try:
        _mb = str(os.environ.get("SCREEN_MAINBOARD", "0")).strip().lower() in ("1", "true", "on")
        _drops = {"new": 0, "susp": 0, "penny": 0, "board": 0}
        for _c in list(cache.keys()):
            _e0 = cache.get(_c) or {}
            _sn = [x for x in (_e0.get("snaps") or []) if float(x.get("close") or 0) > 0]
            if len(_sn) < 60:
                cache.pop(_c, None); _drops["new"] += 1; continue
            _last = _sn[-1]
            if float(_last.get("volume") or 0) <= 0:
                cache.pop(_c, None); _drops["susp"] += 1; continue
            if float(_last.get("close") or 0) < 1.0:
                cache.pop(_c, None); _drops["penny"] += 1; continue
            if _mb:
                _b = str(_c)[2:]
                if not (_b[:3] in ("600", "601", "603", "605", "000", "001", "002", "003")):
                    cache.pop(_c, None); _drops["board"] += 1; continue
        # 2026-12-08：池上限（默认 0=不截断，与 APK 的 300/500/800 设置项对应）
        _pmax = int(os.environ.get("SCREEN_POOL_MAX", "0") or 0)
        if _pmax > 0 and len(cache) > _pmax:
            _rank = []
            for _c, _e in cache.items():
                _sn = [x for x in (_e.get("snaps") or []) if float(x.get("close") or 0) > 0][-5:]
                _amt = sum(float(x.get("close") or 0) * float(x.get("volume") or 0) for x in _sn)
                _rank.append((_amt, _c))
            _rank.sort(reverse=True)
            _keep = {c for _, c in _rank[:_pmax]}
            for _c in list(cache.keys()):
                if _c not in _keep:
                    cache.pop(_c, None)
            print("[池过滤] 截断到前 %d 只（按近5日成交额）" % _pmax)
        print("[池过滤] 次新%d 停牌%d 面值%d 非主板%d → 剩余 %d 只" % (
            _drops["new"], _drops["susp"], _drops["penny"], _drops["board"], len(cache)))
    except Exception as _e:  # noqa: BLE001
        print("[池过滤] 跳过：%s" % str(_e)[:80])
    all_dates = sorted({d for e in cache.values() for s in e.get("snaps", []) for d in [s["date"]]})
    asof = asof or all_dates[-1]
    if asof not in all_dates:
        prev = [d for d in all_dates if d <= asof]
        if not prev:
            print("asof=%s 早于全部数据" % asof, file=sys.stderr)
            return 2
        asof = prev[-1]
        print("[提示] asof 取最近交易日 %s" % asof)

    # ── 两段式第一段：T-1 单调判死预筛（零下载，本地秒级） ──
    if prescreen_only:
        survivors, dead = prescreen(cache, asof)
        payload = {
            "asof": asof,
            "engine": "xml_dag_prescreen",
            "mode": "monotonic_dead_screen (T-1 可判死项, 不含当日动量确认)",
            "pool_total": len(cache),
            "survivors": survivors,
            "survivor_count": len(survivors),
            "dead": dead,
            "dead_count": len(dead),
        }
        os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
        with open(out, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=1)
        print("预筛完成: asof=%s 全池 %d -> 幸存 %d (判死 %d, 压缩 %.0f%%) -> %s"
              % (asof, len(cache), len(survivors), len(dead),
                 (1 - len(survivors) / len(cache)) * 100 if cache else 0, out))
        return 0

    # ── 两段式第二段：仅对幸存候选精筛（当日已拉好这些票的数据） ──
    if codes:
        cache = _restrict_cache(cache, codes)
        print("[提示] --codes 精筛: 池 %d 只 (含指数), asof=%s" % (len(cache), asof))

    # 恐慌日抄底 dip_buy（仅大盘恐慌窗口触发，不影响三周期主线）
    def _dip_items():
        try:
            runner = UseCaseRunner("dip_buy", cache=cache, asof=asof, period="short")
            runner.run()
            ex = runner.ctx.stage_outputs.get("n_dip_exit") or {}
            gate = ex.get("gate") or {}
            items = []
            for row in ex.get("signal_today") or []:
                ent = cache.get(row.get("code", ""), {}) or {}
                ret = row.get("ret60") or 0
                drop = row.get("drop_pct") or 0
                items.append({
                    "code": row.get("code"),
                    "name": row.get("name") or ent.get("name") or row.get("code"),
                    "score": round(ret + abs(drop), 1),
                    "reason": "恐慌日抄底: 热门+连跌%d(跌%.1f%%) 缩量vr=%s" % (
                        row.get("streak"), drop, row.get("vr")),
                    "extra": dict(row),
                    "limit_up": False,
                })
            return items, gate
        except Exception as e:  # noqa: BLE001
            print("[抄底] dip_buy 执行失败: %s" % e, file=sys.stderr)
            return [], {}

    result = {}
    notes_all = []
    # 2026-11-01 四相五层：选股主入口可切到 phase_{period}_{stake}。
    #   period 决定结构（同一套 5 层 XML）+ 周期档位；
    #   stake   决定仓位上限/止损档，按当日实测大盘 regime 选，不写死。
    # 2026-11-04 用户口径（定稿）：**只有长线走四相**，短线/中线继续三态链。
    #   长线：四相净值 1.06 vs 三态 0.61（三态长线 18 年负收益、胜率 47.1%）
    #   短线：三态 20 日净值 4.27 vs 四相 2.85（5 日 7.70 vs 1.46）→ 三态
    #   中线：打平（1.35 vs 1.24）→ 沿用三态
    #   旧的旧长线链 XML 已删除，长线不再有"回退三态"的路径。
    _stake = _market_stake(cache, asof)  # PHASE_ONLY_PERIODS 来自 usecase_period_map
    # 2026-12-20 用户口径：大盘下跌/震荡转弱 → 中线/长线/ETF 清仓不选股，只保留短线
    try:
        from market import risk_regime as _RR
        _risk_off, _risk_why, _risk_detail = _RR.risk_off(cache, asof)
    except Exception:  # noqa: BLE001
        _risk_off, _risk_why, _risk_detail = False, "", {}
    if _risk_off:
        print("[风险闸] %s → 中线/长线/ETF 清仓跳过，只保留短线选股" % _risk_why)

    # 2026-11-11 短线专用宇宙：独立短线库 + 运行时按需拉取缺 K 线的候选票。
    # 只作用于短线链，中/长线与回测仍走主库 714（主库体积、行为零变化）。
    # 外网被墙时单轮最多 10 只 × 3s + 8s 总预算，且失败冷却 24h，不拖慢守护。
    short_cache = cache
    try:
        from ingest import dynamic_kline as _dk 
        short_cache, _dk_stat = _dk.prepare(cache, period="short")
        if _dk_stat["merged"] or _dk_stat["fetched"]:
            print("[短线宇宙] 独立库并入 %d 只 / 动态拉取 %d 只（失败%d 冷却%d 垃圾%d）→ 池 %d 只"
                  % (_dk_stat["merged"], _dk_stat["fetched"], _dk_stat["failed"],
                     _dk_stat["cooled"], _dk_stat["junk"], len(short_cache)))
    except Exception as e:  # noqa: BLE001
        print("[短线宇宙] 跳过（不影响主线）: %s" % e, file=sys.stderr)

    # 2026-12-08 用户要求：短线也改走 UseCaseRunner（uid=wbo_short），
    #   PC/APK 共用同一份 wbo_short_usecase.xml + 同一组节点参数。
    #   旧写法是 `from wbo import wbo_short; scan_short(...)` 直调 → 与 APK 的 DAG 链
    #   是两套入口，XML 参数改动对 PC 无效（"两端不同步"的根源）。
    print("[链路] 短线→WBO主战场(usecase=wbo_short)；中线→WBO中线(wbo_mid)；长线→四相 phase_long_%s" % _stake)
    for pkey, label in PERIODS:
        try:
            if _risk_off and pkey in ("mid", "long", "fund"):
                print("[%s] ⛔ 风险闸：%s → 清仓不选股（只保留短线）" % (label, _risk_why))
                result[label] = []
                notes_all.append("[风险闸] %s：%s → 跳过" % (label, _risk_why))
                continue
            _cache = short_cache if pkey == "short" else cache
            uid = resolve_usecase(pkey, _stake)  # 唯一映射源，杜绝与 quad_refresh 漂移
            runner = UseCaseRunner(uid, cache=_cache, asof=asof, period=pkey)
            res = runner.run()
            items = []
            for o in res.get("orders") or []:
                sid = o["secid"]
                ent = _cache.get(sid, {}) or {}
                _lu = o.get("limit_up")
                items.append({
                    "code": sid,
                    "name": ent.get("name") or sid,
                    "score": o.get("score", 0),
                    "reason": o.get("reason", "pipeline"),
                    "extra": o.get("extra") or {},
                    "limit_up": limit_up_flag(
                        ent.get("snaps"), sid, ent.get("name") or "", asof)
                    if _lu is None else bool(_lu),
                })
            if pkey == "mid":
                items = _attach_mid_arms(runner, items, _cache, asof, notes_all)
            result[label] = items
            notes_all.extend(res.get("notes") or [])
            if pkey == "short":
                _sch = {}
                for _it in items:
                    _k = (_it.get("extra") or {}).get("wbo_scheme") or "SCAN"
                    _sch[_k] = _sch.get(_k, 0) + 1
                notes_all.append("[WBO短线] 主战场候选 %d 只（%s）" % (
                    len(items), "、".join("%s×%d" % kv for kv in _sch.items()) or "无"))
                print("[%s] WBO主战场 %d 只" % (label, len(items)))
            else:
                print("[%s] DAG 订单 %d 只" % (label, len(items)))
        except Exception as e:  # noqa: BLE001
            print("[%s] XML DAG 执行失败: %s" % (label, e), file=sys.stderr)
            result[label] = []

    # 2026-12-21 规则4/8.1：涨停强趋势候选池并入短线订单（与 quad_refresh/publish 同源）
    # 开关 LIMIT_TREND_GATE=on(默认)/report/off，门槛 LIMIT_TREND_MIN_SCORE(默认 75)
    try:
        from first_limit import limit_trend_pool as _LTP
        _ltp_rows = _LTP.scan(short_cache, asof=asof)
        _short_items, _ltp_added = _LTP.merge_items(result.get("短线") or [], _ltp_rows, asof=asof)
        if _ltp_added:
            result["短线"] = _short_items
            _names = ["%s(%s)" % (r.get("name"), r.get("code"))
                      for r in _ltp_rows if r.get("code") in set(_ltp_added)]
            notes_all.append("[涨停强趋势] 并入短线 %d 只: %s" % (len(_ltp_added), "、".join(_names)))
            print("[涨停强趋势] 并入短线 %d 只: %s" % (len(_ltp_added), "、".join(_names)))
    except Exception as _e:  # noqa: BLE001
        print("[涨停强趋势] 并入跳过（不影响原 DAG 订单）: %s" % _e, file=sys.stderr)

    # ── 9:25 竞价直达订单（2026-11-05）────────────────────────────────
    # 数据：core.auction_feed（统一 wrapper：券商 L2 / 东财 / 腾讯 L1 / 离线）→
    #       smalltools/_auction_leader 打分 → data/auction_leaders/YYYY-MM-DD.jsonl 台账。
    # 合并到 result["短线"] 的**最前面**，下游 build_candidates / 推送 / APK 精选
    # 全都消费同一份 dag_screen_latest.json，所以这里并入 = 真正进入当日生成订单。
    # 开关：AUCTION_DIRECT=on(默认，只放 stable 层) / report(只记录不并入) / off
    #       AUCTION_DIRECT_LEADER=1 才额外放行「竞价龙头打分」层（该层仅 2024 后有 alpha）。
    # 台账不存在（历史 asof / 未到 9:25 / 非交易日）时 direct_hits 返回空，零影响。
    _auction_mode = os.environ.get("AUCTION_DIRECT", "on").strip().lower()
    if _auction_mode != "off":
        try:
            from screen import auction_leader as _AL 
            _hits = _AL.direct_hits(
                asof=asof, mode=_auction_mode,
                leader_boost=(os.environ.get("AUCTION_DIRECT_LEADER") == "1"))
            if _hits and _auction_mode == "report":
                notes_all.append("[auction_direct] 观察模式 %d 只（未并入订单）: %s" % (
                    len(_hits), "、".join(x["name"] for x in _hits[:5])))
                print("[竞价] report 模式：%d 只只记录不并入" % len(_hits))
            elif _hits:
                _short = result.setdefault("短线", [])
                _have = {it.get("code") for it in _short}
                _added = []
                for h in _hits:
                    if h["code"] in _have:
                        continue
                    _short.insert(0, {
                        "code": h["code"], "name": h["name"],
                        "score": h.get("score", 0), "reason": h["reason"],
                        "extra": h.get("extra") or {}, "limit_up": False,
                    })
                    _have.add(h["code"])
                    _added.append("%s(%s)" % (h["name"], h.get("tier")))
                if _added:
                    notes_all.append("[auction_direct] 竞价直达 %d 只 → 短线订单: %s" %
                                     (len(_added), "、".join(_added)))
                    print("[竞价] 直达 %d 只并入短线订单: %s" % (len(_added), "、".join(_added)))
        except Exception as e:  # noqa: BLE001
            print("[竞价] 直达合并失败（不影响原 DAG 订单）: %s" % e, file=sys.stderr)

    # 恐慌日抄底并入当日选股（gate 关闭时返回空，不影响日常）
    dip_items, dip_gate = _dip_items()
    if dip_items:
        result["抄底"] = dip_items
        notes_all.append("[dip_buy] %s 恐慌日抄底命中 %d 只: %s" %
                         (asof, len(dip_items), dip_gate.get("note", "")))
        print("[抄底] 恐慌日命中 %d 只 → 并入选股" % len(dip_items))

    # 国家队（汇金）宽基 ETF 份额动向：市场级横幅（买/卖 + 时间点），不并入订单
    nat_etf = _nat_etf_banner(cache, asof)
    if nat_etf.get("available"):
        notes_all.append("[national_etf_share] 🏛️ %s（置信 %s）｜%s" % (
            nat_etf.get("verdict"), nat_etf.get("level"),
            (nat_etf.get("lines") or [""])[0]))
        print("[国家队ETF份额] %s（置信 %s）" % (nat_etf.get("verdict"), nat_etf.get("level")))
    elif nat_etf:
        print("[国家队ETF份额] 资产缺失/未启动: %s" % nat_etf.get("note"), file=sys.stderr)

    # 降级管线指纹：区分「未实现 module」(功能缺失→告警) 与「无回测数据透传」(非关键)
    _missing = set()
    _pt = set()
    for _n in notes_all:
        if "未实现 module" in _n:
            _missing.add(_n.split("]")[0].lstrip("["))
        elif "降级为透传" in _n:
            _pt.add(_n.split("]")[0].lstrip("["))
    payload = {
        "asof": asof,
        "engine": "xml_dag",
        "source": "assets/usecases/*.xml via usecase_pipeline.py",
        "result": result,
        # 2026-09-13：归档新鲜度指纹 —— 防止「旧归档被当当日结果」再次发生。
        # 事故复盘：dag_screen_latest.json(生成于 09-12 12:05) 被当作 9.11 盘后结果推送，
        # 而它其实是「趋势下跌拦截」门控上线(09-12 19:19)之前的产物，选出了 9.11 大跌
        # -5% 的票（驰宏锌锗/昊华科技/锡业股份）。consumers 读归档前先比对 built_at /
        # cache_last，与当前 cache 不一致即视为过期，必须重跑而非直接展示。
        "built_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "cache_last": all_dates[-1],
        # 2026-09-13：引擎版本指纹 —— built_at/cache_last 只保证「数据新鲜」，管不住
        # 「引擎版本」。改过 XML/usecase_pipeline.py 却没重跑，归档就会是旧引擎产物
        # （事故：09-13 12:40 归档缺 6 个 P1 节点 degraded=true，14:15 补齐后同 asof
        # 重跑订单已漂移）。consumers 比对不一致即告警并重跑。
        "engine_fingerprint": engine_fingerprint(),
        "engine_modules": len(NODE_IMPLS),
        # 市场级横幅（不产生订单）：供推送显示「国家队在买还是在卖 + 时间点 + 汇金点名」
        "nat_etf": nat_etf,
        # 2026-09-12：落库 DAG 执行 notes（含「未实现 module=」=真 bypass 节点、
        # 「已降级为透传」= 空跑节点、各节点自我降级提示），供复盘核对哪些 node 没执行。
        "notes": notes_all,
        # ─── 降级管线指纹（2026-09-13）── 事故复盘：09-12 12:05 的 dag_screen_latest.json
        # 把 n_direction(下跌趋势剔除)/n_base_guard 静默透传，导致 9.11 -5% 大跌票被选上。
        # 归档里区分两类：bypass_missing=未实现 module（必须告警 degraded）、
        # bypass_passthrough=无回测数据透传（非关键提示）。
        "bypassed": sorted(_missing | _pt),
        "bypass_missing": sorted(_missing),
        "bypass_passthrough": sorted(_pt),
        "degraded": bool(_missing),  # ← 推送侧读取时若 True 必须显式告警
        "notes_count": len(notes_all),
    }
    if snapshot_meta:
        payload["mode"] = "snapshot_intraday"
        payload["snapshot"] = snapshot_meta
    # 2026-12-26 用户口径：三类买点接入短线选股——出现买点时一定要打一个底仓，归档/通知标注买点
    try:
        from market import buy_point_signal as _BPS
        _bp_ok, _bp = _BPS.gate_ok(asof=asof)
    except Exception as _e:  # noqa: BLE001
        _bp_ok, _bp = False, {"label": "无买点", "note": str(_e)[:80]}
    payload["buy_point"] = {
        "ok": bool(_bp_ok), "date": _bp.get("date") or asof,
        "label": _bp.get("label") or ("三类买点" if _bp_ok else "无买点"),
        "types": _bp.get("types") or [], "note": _bp.get("note") or "",
    }
    if _bp_ok:
        _bp_label = payload["buy_point"]["label"]
        _bp_tag = '🟢 三类买点·%s(%s) → 强制打底仓' % (_bp_label, payload["buy_point"]["date"])
        _short = result.setdefault("短线", [])
        for _i, _it in enumerate(_short[:3]):
            _ex = _it.setdefault("extra", {})
            _ex.update(buy_point_base=True, base_position=True, buy_point_label=_bp_label,
                       buy_point_types=payload["buy_point"]["types"],
                       buy_point_date=payload["buy_point"]["date"])
            _it["reason"] = ('%s ｜%s·底仓' % (_it.get("reason") or "", _bp_tag)).strip()
        if not _short:
            # 当日 WBO 闸后为空：沿用最近一次归档的短线候选 top3 作底仓，保证买点日不空仓
            try:
                out = out or DEFAULT_OUT
                if os.path.exists(out):
                    _prev = json.load(open(out, encoding="utf-8")) or {}
                    for _it in (((_prev.get("result") or {}).get("短线") or [])[:3]):
                        _ex = _it.setdefault("extra", {})
                        _ex.update(buy_point_base=True, base_position=True, buy_point_label=_bp_label,
                                   buy_point_types=payload["buy_point"]["types"],
                                   buy_point_date=payload["buy_point"]["date"])
                        _it["reason"] = ('%s ｜%s·底仓(沿用前次候选)' % (
                            _it.get("reason") or "", _bp_tag)).strip()
                        _short.append(_it)
            except Exception:  # noqa: BLE001
                pass
        notes_all.append("[三类买点] %s → 短线打底仓 %d 只" % (_bp_label, len(_short[:3])))
        print("[三类买点] %s → 短线强制打底仓 %d 只" % (_bp_label, len(_short[:3])))
    out = out or DEFAULT_OUT
    os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    total = sum(len(v) for v in result.values())
    print("XML DAG 当日选股完成：asof=%s 共 %d 只 → %s" % (asof, total, out))
    return 0


def _prev_trading_day(end_iso):
    """T-1 交易日（跳过周末；节假日近似由日期差自然兜住）。"""
    import datetime as _dt
    d = _dt.date.fromisoformat(end_iso) - _dt.timedelta(days=1)
    while d.weekday() >= 5:
        d -= _dt.timedelta(days=1)
    return d.isoformat()


def snapshot_screen_dag(end_ymd, out=None):
    """盘中实时快照选股（11:30 午间 / 15:00 收盘触发）。

    实时拉取全池当日价（qtg 批量 20s + sina 兜底），在【内存】把当日记根叠到
    asof=今日 → 全池 XML DAG 当日盘中选股。绝不写 data/kline_store.json 历史缓存
    （当日未收盘前固化 = 污染；收盘定格改走固化日K + --asof 精筛）。
    XD/除权票（实时昨收与缓存前收偏差>0.5%）剔除，避免实际价混入 qfq 序列失真。
    """
    import datetime as _dt
    import time as _t
    import json as _json

    end_iso = "%s-%s-%s" % (end_ymd[:4], end_ymd[4:6], end_ymd[6:])
    cache = load_cache()
    if not cache:
        print("缓存为空，无法快照选股", file=sys.stderr)
        return 2
    codes = list(cache.keys())
    t0 = _t.time()
    try:
        from ingest.update_cache_inc import batch_quote_day  # noqa: E402
        from ingest.multi_source import fetch_sina_realtime  # noqa: E402
    except Exception as e:  # noqa: BLE001
        print("导入实时抓取失败: %s" % e, file=sys.stderr)
        return 2
    # 2026-12-08 用户口径「我们现在用 QMT，请用实时数据」：
    #   源优先级 QMT（market_snapshot / minute_export / 当日日K导出）> 腾讯批量 > 新浪。
    #   QMT 桥是请求-响应式，覆盖只有「被策略请求的票 + 指数」，缺口用腾讯补全（QMT 优先不覆盖）。
    nows, qmt_meta = {}, {}
    try:
        from ingest.qmt_realtime import today_bars as _qmt_today  # noqa: E402
        nows, qmt_meta = _qmt_today(codes, end_iso)
        if nows:
            print("[快照] QMT 实时 %d 只（源 %s）" % (len(nows), ",".join(qmt_meta.get("src") or []) or "?"))
    except Exception as _e:  # noqa: BLE001
        print("[快照] QMT 实时读取失败，回落腾讯: %s" % str(_e)[:80])
    miss = [c for c in codes if c not in nows]
    if miss:
        nows.update(batch_quote_day(miss, end_ymd))
    miss = [c for c in codes if c not in nows]
    if miss:
        for sid, s in fetch_sina_realtime(miss).items():
            if (s.get("date") or "")[:10] == end_iso:
                s = dict(s)
                s.setdefault("src", "sina")
                nows.setdefault(sid, s)
    # XD/除权票剔除 + 覆盖统计
    # 2026-12-08 修：缓存若落后 ≥2 个交易日（守护停过），「实时昨收 vs 缓存最后一根」的 0.5% 闸
    # 会把**正常波动**全判成除权 → 实测把 852 只砍到 109 只（快照选股直接放弃）。
    # 只有缓存正好停在 T-1 时才做 XD 比对，否则跳过并标注。
    _last_cache = ""
    try:
        _dts = sorted({x["date"] for x in cache.get("sh000001", {}).get("snaps", []) if x.get("date")})
        _last_cache = _dts[-1] if _dts else ""
    except Exception:  # noqa: BLE001
        _last_cache = ""
    _cache_fresh = (_last_cache == _prev_trading_day(end_iso))
    drop = []
    for c in codes:
        s = nows.get(c)
        if s is None:
            continue
        snaps = cache[c].get("snaps") or []
        prev = None
        for x in reversed(snaps):
            if x["date"] < end_iso:
                prev = x["close"]
                break
        if (_cache_fresh and prev and s.get("prev_close") and not c.startswith(INDEX_PREFIX)
                and abs(s["prev_close"] - prev) / prev > 0.005):
            nows.pop(c)
            drop.append(c)
            continue
        snap = {k: v for k, v in s.items() if k != "prev_close"}
        snap.setdefault("src", s.get("src", "tqb"))
        old = {x["date"]: x for x in snaps}
        old[end_iso] = snap
        cache[c]["snaps"] = sorted(old.values(), key=lambda x: x["date"])
        if not cache[c].get("name") and snap.get("name"):
            cache[c]["name"] = snap["name"]
    indiv = [c for c in codes if not c.startswith(INDEX_PREFIX)]
    covered = [c for c in indiv if c in nows]
    meta = {
        "asof": end_iso,
        "pull_ms": int((_t.time() - t0) * 1000),
        "pool_total": len(indiv),
        "covered": len(covered),
        "xd_dropped": len(drop),
        "sources": ("qmt(%s)+qtg_batch+sina_fallback" % (",".join(qmt_meta.get("src") or []) or "-")
                    if qmt_meta.get("n") else "qtg_batch+sina_fallback"),
        "qmt_covered": int(qmt_meta.get("n") or 0),
        "cache_last": _last_cache,
        "xd_check": ("on" if _cache_fresh else "skip(cache_last=%s 非T-1)" % (_last_cache or "?")),
        "note": "盘中实时快照层: 不写历史缓存, 收盘定格以固化日K+--asof 为准",
    }
    if not covered or len(covered) < max(20, int(len(indiv) * 0.3)):
        print("实时快照覆盖不足 %d/%d → 放弃当日盘中选股" % (len(covered), len(indiv)),
              file=sys.stderr)
        return 3
    print("快照覆盖 %d/%d 只(XD剔除%d) 拉取%.1fs → 全池 DAG asof=%s"
          % (len(covered), len(indiv), len(drop), (meta["pull_ms"] / 1000.0), end_iso))
    return screen_dag(cache=cache, asof=end_iso, out=out, snapshot_meta=meta)


def main():
    ap = argparse.ArgumentParser(description="XML DAG 当日选股（exe/APK 共用 XML 引擎）")
    ap.add_argument("--asof", default=None, help="选股日期 YYYY-MM-DD（默认缓存最新交易日）")
    ap.add_argument("--out", default=None, help="输出 json 路径")
    ap.add_argument("--prescreen", action="store_true",
                    help="只跑单调判死预筛（用 asof 前数据判死，零下载），输出幸存名单")
    ap.add_argument("--codes", default=None,
                    help="只精筛指定候选：逗号列表 / prescreen json / txt 文件")
    ap.add_argument("--snapshot", default=None,
                    help="YYYYMMDD 盘中实时快照选股（qtg批量+sina兜底，不写历史缓存）")
    ap.add_argument("--light-bars", type=int, default=0,
                    help="用轻量 K 线缓存（每只最后 N 根；≥800 才覆盖长线 pos750）。"
                         "0=全量（默认）。盘中快照建议 800：峰值 ~0.6GB vs ~3GB")
    args = ap.parse_args()
    if getattr(args, "light_bars", 0):
        os.environ["KLINE_LIGHT_BARS"] = str(args.light_bars)
    out = args.out
    if args.prescreen:
        out = out or os.path.join(_AUTOQUANT, "data", "prescreen_%s.json" % (args.asof or "latest"))
    if args.snapshot:
        return snapshot_screen_dag(args.snapshot, out=out)
    return screen_dag(asof=args.asof, out=out, prescreen_only=args.prescreen,
                      codes=_parse_codes(args.codes))


if __name__ == "__main__":
    sys.exit(main())
