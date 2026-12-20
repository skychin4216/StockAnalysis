# -*- coding: utf-8 -*-
"""最新 XML usecase 回测（三周期 + 基金）→ 正确率归档 + 与历史对比（2026-10-25 新增）

目的：改了 XML / 引擎之后，用**生产同一份 usecase**（UseCaseRunner 读 assets/usecases/*.xml）
跑历史锚点，得到各周期与基金的正确率，并归档到 `data/backtest/accuracy/`，
下次回测直接比对（对比数据在哪找见同目录 README.md）。

## 口径（无未来函数）
- 锚点 = 每月 15 日 ~ 次月 15 日窗口内最后一个交易日（与 `bt_2020.py` 同口径）
- 扫描只喂 asof 及之前的 K 线切片；次日开盘买入
- 卖出 = `_full_cycle_backtest.sell_rule_for(周期, 大盘状态)`（生产 9 格矩阵）
  基金/ETF 默认套用「中线」规则（`--fund-rule` 可改）
- **基金（etf_five_condition）没有 generate_orders 节点**：它的 pipeline 只出信号
  （etf_gate → etf_pure_screen → stop_loss_vote），所以收益不是读 orders，
  而是取 `n_pure_screen.rows` 里 `baseBuy=true` 的票（`--fund-signal t` 改用 tBuy 做T档）
- 正确率 = 单笔收益 > 0 的笔数占比（与 `bt_2020.py` 的 wr 同义）
- 默认**不跑 common**：`stock_picking_common_pipeline` 的 fund_flow 节点走网络，
  单锚点约 3 分钟；默认只播种 `n_market_direction`（market_state 计算），
  三周期按 XML 的 `if` 条件自行路由。`--with-common` 可完全复刻生产（慢）。

## 归档（data 分区）
- `data/backtest/accuracy/history.jsonl`  每次运行一行（引擎指纹 + 窗口 + 各类型指标）
- `data/backtest/accuracy/latest.json`    最近一次
- `data/backtest/accuracy/README.md`      口径 + 「以后回测去哪找对比数据」
- `data/backtest/accuracy/_partial_*.jsonl` 逐锚点明细（断点 / 重聚合）

## 用法
    python smalltools/bt/usecase_bt_accuracy.py --start 2020-01-01 --step 2
    python smalltools/bt/usecase_bt_accuracy.py --compare        # 只打印历史对比
    python smalltools/bt/usecase_bt_accuracy.py --reuse-partial  # 只重聚合已有明细
"""
import argparse
import bisect
import datetime
import glob
import json
import os
import re
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import time

ROOT = os.path.dirname(HERE)
USECASES = os.path.join(ROOT, "app", "src", "main", "assets", "usecases")
for _p in (HERE, USECASES):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from usecase_period_map import resolve_usecase, stake_of  # noqa: E402
from util.prod_paths import bt_accuracy_dir  # noqa: E402
OUT_DIR = bt_accuracy_dir()
HIST_JSONL = os.path.join(OUT_DIR, "history.jsonl")
LATEST_JSON = os.path.join(OUT_DIR, "latest.json")
README_MD = os.path.join(OUT_DIR, "README.md")

INDEXES = ["sh000001", "sz399001", "sz399006", "sh000688"]

# (类型名, usecase id, period 参数)   — 2026-12-08 起**与生产 usecase_screen 对齐**
# 旧版短线写 short_term_period、中线写 mid_term_period，而生产短线已是 wbo_short（2026-11-26 定稿）、
# 中线走 mid_term_usecase（内部按三态 if 路由）→ 回测一套、生产一套（与长线当年的 bug 同型）。
# A/B 回退：BT_SHORT_USECASE=legacy / BT_MID_USECASE=period。
# 2026-12-20：与 usecase_screen/quad_refresh 共用 usecase_period_map 唯一映射。
# A/B 环境开关仅用于同窗口对照旧口径，不改变默认生产口径。
_MID_MODE = os.environ.get("BT_MID_USECASE", "mid").strip().lower()
_SHORT_UC = ("short_term_period" if os.environ.get("BT_SHORT_USECASE", "wbo_short").strip() == "legacy"
             else resolve_usecase("short"))
# 2026-12-20：A/B 支持四相中线 phase_mid_{stake}（BT_MID_USECASE=phase），
# 默认 wbo_mid（WBO 选股 + 中线持有规则）；BT_MID_USECASE=period 回退旧三态 mid_term_period。
_MID_UC = ("mid_term_period" if _MID_MODE == "period"
           else ("phase_mid_oscillation" if _MID_MODE in ("phase", "phase_mid", "四相")
                 else resolve_usecase("mid")))
PERIODS = [
    ("短线", _SHORT_UC, "short"),
    ("中线", _MID_UC, "mid"),
    ("长线", resolve_usecase("long", "oscillation"), "long"),  # 兼容位：run_anchor 按 state 覆盖
    ("基金", resolve_usecase("fund"), "mid"),
]
TYPE_ORDER = [p[0] for p in PERIODS]

# 2026-12-06 修回测口径 bug：长线生产链是 phase_long_{bullish,oscillation,bearish}，
# PC usecase_screen / APK UseCaseLoader.resolvePhaseId 都按 state3 三态路由（maxHoldings 3/1/5）。
# 旧回测把 2008 年以来**所有锚点**写死成 phase_long_oscillation（震荡档=1 只），
# 牛市 3 只 / 熊市 5 只的仓位档从来没进过正确率基线，等于「回测一套、生产一套」。
# BT_LONG_USECASE=fixed 可回落旧口径做同窗口 A/B。
LONG_USECASE = {
    "BULLISH": "phase_long_bullish",
    "OSCILLATION": "phase_long_oscillation",
    "BEARISH": "phase_long_bearish",
}

README = """# 回测正确率归档（data/backtest/accuracy）

> 2026-10-25 建立。**以后任何「回测 / 重跑 / 改了 usecase 看效果」的任务，
> 对比数据先来这里找，不要凭记忆或只留在对话里。**

## 文件

| 文件 | 内容 |
|---|---|
| `history.jsonl` | 每次回测一行：`ts` 时间、`engine_fp` 引擎指纹、`window` 窗口/抽样、`types` 各类型 `n/wr/avg/pf/cum/mdd`、`source` 口径来源 |
| `latest.json` | 最近一次运行的完整结果 |
| `_partial_<date>.jsonl` | 逐个锚点明细（每行=锚点+各类型命中票与单笔收益），用于断点续跑 / `--reuse-partial` 重聚合 |
| `<date>_<fp>.json` | 单次运行的完整快照（便于按引擎版本归档对比） |

## 口径（不读会误比）

- 锚点 = 每月 15 日~次月 15 日窗口内最后一个交易日；`--step N` 为每 N 个锚点取 1。
- 扫描只喂 asof 及之前的 K 线（无未来函数）；**次日开盘买入**。
- 卖出 = `_full_cycle_backtest.sell_rule_for(周期, 大盘状态)`（生产 9 格矩阵）；
  基金/ETF 默认套用「中线」规则。
- 正确率 = 单笔收益 > 0 的占比（与 `bt_2020.py` 的 `wr` 同义，不是「跑赢指数」）。

## 三个易混来源

1. **usecase 口径（本目录主口径）**：`smalltools/bt/usecase_bt_accuracy.py`
   → 直接用 `UseCaseRunner` 跑 `assets/usecases/*.xml`（= PC/APK/exe 生产同一份 XML）。
2. **legacy 粘合链口径**：`smalltools/bt/bt_2020.py` → `records/bt_2020_summary.json`
   （三周期用 `backtest_guangmo.analyze_snaps` 老链，历史对比基准多来自这里；
   历史条目在 `history.jsonl` 里标 `source=bt_2020_legacy`）。
3. **单点统计**：`data/*_bt*.json`（如 `nine_turn_market_bt.json`）——那是单个信号/闸门的
   统计，不是整套选股正确率，别拿来当基线。

## 比对纪律

- 先比 `window`（start/end/step）与 `engine_fp`：窗口或引擎不同 → 只能看方向，不能看具体 pp。
- 同窗口同 step 的两次运行才可直接比 `wr`（正确率）/`avg`/`pf`。
- `engine_fp` 变了说明 XML 或引擎改过，结果漂移属于预期，需记录改了什么。
"""


# ────────────────────────────── 基础工具 ──────────────────────────────
def _now():
    return datetime.datetime.now().isoformat(timespec="seconds")


def _pct(x, nd=2):
    try:
        return "%.*f%%" % (nd, float(x))
    except (TypeError, ValueError):
        return "—"


def month_anchors(all_dates, start_iso, end_iso, step=1, month_day=15):
    """月度锚点：窗口 [本月15日, 次月15日) 内最后一个交易日。"""
    d0 = datetime.date.fromisoformat(start_iso)
    d1 = datetime.date.fromisoformat(end_iso)
    cur = datetime.date(d0.year, d0.month, month_day)
    if cur < d0:
        y, m = (cur.year + 1, 1) if cur.month == 12 else (cur.year, cur.month + 1)
        cur = datetime.date(y, m, month_day)
    anchors, wi = [], 0
    while cur <= d1:
        y, m = (cur.year + 1, 1) if cur.month == 12 else (cur.year, cur.month + 1)
        nxt = datetime.date(y, m, month_day)
        ws, we = cur.isoformat(), nxt.isoformat()
        cands = [d for d in all_dates if ws <= d < we]
        if cands and (wi % max(1, step) == 0):
            anchors.append(cands[-1])
        cur = nxt
        wi += 1
    return anchors


def asof_slice(cache, asof, min_bars=20):
    """只保留 date<=asof 的 K 线（无未来函数）。"""
    out = {}
    for code, ent in cache.items():
        snaps = [s for s in (ent.get("snaps") or []) if s["date"] <= asof]
        if len(snaps) >= min_bars:
            out[code] = {"name": ent.get("name") or code, "snaps": snaps}
    return out


def dir_of(state):
    """CRASH 归入 BEARISH（与 _market_direction / 9 格卖出矩阵同口径）。"""
    return "BEARISH" if state in ("CRASH", "CRSH", "BEARISH") else str(state)


def dirty_dates(store, max_chg=0.21):
    """标记「复权段拼接不连续」的脏 K 线日期：{code: [date, ...]}（已排序）。

    2026-11-29：`sanitize_snaps` 只能把单根异常压回前一根收盘，遇到连续脏段
    （中国神华 2018-06~07 真实股价 ~20 元、库里 4.19→1.62，途中 -25.7%/+34.1% 接连出现）
    会"压平一根再接受新基准"，收益序列仍被带歪。这里只做**标记**，由调用方决定剔除。

    脏点判据（三者满足之一）：close<=0 / OHLC 有非正数 / 相对上一个有效收盘 |涨跌|>21%；
    命中后把**下一根**也标脏（压平后新基准会在下一根体现）。
    """
    bad = {}
    for code, ent in (store or {}).items():
        snaps = (ent or {}).get("snaps") or []
        prev, flag = None, []
        for i, s in enumerate(snaps):
            try:
                c = float(s.get("close") or 0)
            except (TypeError, ValueError):
                c = 0.0
            o = float(s.get("open") or 0)
            h = float(s.get("high") or 0)
            l = float(s.get("low") or 0)
            hit = (c <= 0 or o <= 0 or h <= 0 or l <= 0
                   or (prev is not None and prev > 0 and abs(c / prev - 1) > max_chg))
            if hit:
                flag.append(i)
                if i + 1 < len(snaps):
                    flag.append(i + 1)
            if c > 0:
                prev = c
        if flag:
            bad[code] = sorted({snaps[i]["date"] for i in flag})
    return bad


def window_has_bad(bad_list, d0, d1):
    """[d0, d1] 内是否含脏 K 线（bad_list 为已排序日期串）。"""
    if not bad_list:
        return None
    i = bisect.bisect_left(bad_list, d0)
    if i < len(bad_list) and bad_list[i] <= d1:
        return bad_list[i]
    return None


# ────────────────────────────── 单锚点回测 ──────────────────────────────
def fund_picks(stages, signal="base"):
    """基金/ETF 五条件 usecase **没有 generate_orders 节点**（etf_pure_screen_pipeline 只出信号），
    所以不能读 orders，要从 `n_pure_screen.rows` 里取信号票：
      signal="base" → baseBuy（底仓买）；"t" → tBuy（做T低吸观察）。
    返回与 orders 同构的 [{"secid":..., "name":...}]。
    """
    for key in ("n_pure_screen", "n_etf_stop"):
        ps = stages.get(key) or {}
        rows = ps.get("rows") or []
        if not rows:
            continue
        flag = "tBuy" if signal == "t" else "baseBuy"
        picks = [{"secid": r.get("code"), "name": r.get("name")}
                 for r in rows if r.get(flag)]
        return picks
    return []


def run_anchor(up, cache, all_dates, date_to_idx, asof, types, with_common=False,
               fund_rule="中线", sell_rule_for=None, market_state=None, fund_signal="base",
               bad_dates=None):
    """跑一个锚点：三周期 + 基金，返回 {type: [{code,name,ret,reason}]}。"""
    from usecase_pipeline import UseCaseRunner
    from bt.regime.full_cycle_backtest import simulate_trade

    a_cache = asof_slice(cache, asof)
    idx_snaps = {s: cache.get(s, {}).get("snaps", []) for s in INDEXES}
    idx_snaps = {k: v for k, v in idx_snaps.items() if v}
    state = market_state(idx_snaps, asof, all_dates, date_to_idx)
    buy_idx = date_to_idx.get(asof, -1) + 1

    seed = {"n_market_direction": {"direction": dir_of(state), "state": state}}
    notes = []
    if with_common:
        try:
            res = UseCaseRunner("common", cache=a_cache, asof=asof, period="short").run(
                with_stages=True)
            common_seed = {k: v for k, v in (res.get("stages") or {}).items() if v is not None}
            if common_seed:
                seed = common_seed
                seed.setdefault("n_market_direction",
                                {"direction": dir_of(state), "state": state})
        except Exception as e:  # noqa: BLE001
            notes.append("common 失败: %s" % str(e)[:80])

    out = {}
    if buy_idx >= len(all_dates):
        return out, state, notes

    for name, uc, p in PERIODS:
        if types and name not in types:
            continue
        if name == "长线" and os.environ.get("BT_LONG_USECASE", "state").strip().lower() != "fixed":
            uc = LONG_USECASE.get(dir_of(state), uc)
        if name == "中线" and _MID_MODE in ("phase", "phase_mid", "四相"):
            uc = "phase_mid_" + stake_of(state)
        rows = []
        is_fund = (name == "基金")
        _runner = UseCaseRunner(uc, cache=a_cache, asof=asof, period=p,
                               seed_stage_outputs=seed)
        try:
            r = _runner.run(with_stages=is_fund)
            orders = fund_picks(r.get("stages") or {}, fund_signal) if is_fund \
                else (r.get("orders") or [])
            # 2026-12-14：中线/长线「四臂」打标（eval_mid_arms + merge_arm_orders 此前是孤儿函数，
            #   reason 里从没有「｜臂X」→ 回测 by_scheme 全落「中线_其他」）。
            #   cap=len(orders) + keep_base=True：**只打标，不改变本轮回测的实际选票集合**。
            if name in ("中线", "长线") and orders:
                try:
                    from usecase_pipeline import eval_mid_arms, merge_arm_orders
                    _arms = eval_mid_arms(_runner.ctx)
                    if _arms:
                        _merged = merge_arm_orders(_arms, cap=len(orders), keep_base=True)
                        if _merged:
                            orders = _merged
                        if os.environ.get("BT_ARM_DEBUG"):
                            print("  [arm] arms=%s order0=%s" % (
                                list(_arms), (str((orders[0] or {}).get("reason"))[:90] if orders else "-")))
                except Exception as _e:  # noqa: BLE001
                    notes.append("%s 四臂打标失败: %s" % (name, str(_e)[:60]))
        except Exception as e:  # noqa: BLE001
            notes.append("%s(%s) 失败: %s" % (name, uc, str(e)[:80]))
            out[name] = rows
            continue
        key = fund_rule if name == "基金" else name
        # 2026-12-20：A/B 可把某条链的出场规则统一成另一周期（如 WBO 选股按中线持有口径对照）
        _rule_override = os.environ.get("BT_SELL_RULE_OVERRIDE", "").strip()
        if _rule_override and name != "基金":
            key = _rule_override
        rule = sell_rule_for(key, state)
        for o in orders:
            code = o.get("secid") or o.get("code")
            if not code or code not in cache:
                continue
            nm = (cache.get(code) or {}).get("name") or o.get("name") or code
            sig = (code, nm, asof, buy_idx, state)
            try:
                tr = simulate_trade(cache, all_dates, sig, rule)
            except Exception:  # noqa: BLE001
                tr = None
            if not tr:
                continue
            # 2026-11-29 数据卫生：持仓窗口内出现复权坏点 → 整笔剔除（收益无法信）。
            _bad = window_has_bad((bad_dates or {}).get(code), str(tr.get("buy") or asof),
                                  str(tr.get("sell") or asof))
            if _bad:
                notes.append("%s %s 持仓期含复权坏点(%s) 已剔除" % (asof, code, _bad))
                continue
            # 兜底：成交价本身就不合理（主消毒在 main() 的 load_store_sanitized()）
            _entry = float(tr.get("entry") or 0)
            _exit = float(tr.get("exit") or 0)
            if _entry < 1.0 or _exit < 1.0:
                notes.append("%s %s 成交价异常 entry=%.3f exit=%.3f 已剔除"
                             % (asof, code, _entry, _exit))
                continue
            # 2026-12-08：带上实际持仓交易日数（卖出日-买入日），供「平均持仓多久」直接聚合
            _b, _s = tr.get("buy"), tr.get("sell")
            _days = (date_to_idx.get(_s, buy_idx) - date_to_idx.get(_b, buy_idx)) \
                if (_b and _s) else None
            # 2026-12-13：记录入场 pipeline（scheme），供「按 pipeline 分桶」统计。
            # 老 partial 只有出场 reason，没有这个字段 → 会落「其他」桶，重新回测才分得开。
            _ex = o.get("extra") or {}
            _scheme = (_ex.get("wbo_scheme") or _ex.get("arm")
                       or scheme_of(o.get("reason"), name))
            rows.append(dict(code=code, name=nm, ret=round(tr["ret"], 2),
                             days=_days, reason=tr.get("reason", ""),
                             scheme=_scheme, entry_reason=str(o.get("reason") or "")[:80]))
        out[name] = rows
    return out, state, notes


# ────────────────────────────── 聚合 / 归档 ──────────────────────────────
def _peak_qual(store, code, anchor, n=5, ok_pct=0.2, hit_pct=3.0):
    """用户口径「合格」：锚点次日开盘买入后 **D+1~D+5 任一日最高价** ≥ 买入×(1+ok_pct%)。

    2026-12-13 澄清：统计页的「正确率」是**收盘/出场口径**（持有到期或跌破5日线卖出），
    不是用户说的合格率。两者必须分开输出（合格率 = 峰值口径）。
    """
    ent = (store or {}).get(code) or {}
    sn = [s for s in (ent.get("snaps") or []) if s.get("close")]
    if not sn:
        return None
    dates = [str(s.get("date"))[:10] for s in sn]
    nxt = [i for i, d in enumerate(dates) if d > anchor]
    if not nxt:
        return None
    i = nxt[0]
    entry = float(sn[i].get("open") or 0) or float(sn[i].get("close") or 0)
    if entry <= 0:
        return None
    hi = None
    for s in sn[i:i + n]:
        h = float(s.get("high") or 0)
        if h > 0:
            v = (h / entry - 1) * 100
            hi = v if hi is None else max(hi, v)
    if hi is None:
        return None
    return {"hi": hi, "ok": hi >= ok_pct, "hit": hi >= hit_pct}


def scheme_of(reason, period=None):
    """从 reason 文本解析选股 pipeline（2026-12-13 用户口径：分 pipeline 统计）。

    短线：`🐲龙头·WBO+六维` → LEADER_L3；`WBO主战场买(A/B/C)` → WBO_A/B/C。
    中线：`arm` 标签由 merge_arm_orders 写进 reason（如 `｜臂B`）→ MID_B。
    """
    r = str(reason or '')
    m = re.search(r'WBO主战场买\(([ABC])\)', r)
    if m:
        return 'WBO_' + m.group(1)
    if '龙头' in r and ('WBO' in r or '六维' in r):
        return 'LEADER_L3'
    # 2026-12-14：merge_arm_orders 会把多臂命中写成「臂BCDE」——
    #   多字母 = 多臂共识，必须单列一个桶，否则按首字母会被误读成「只 B 臂」。
    m = re.search(r'臂([A-E]+)', r)
    if m:
        return 'MID_多臂' if len(m.group(1)) > 1 else ('MID_' + m.group(1))
    if 'phase' in r.lower():
        return 'PHASE'
    return (period or '') + '_其他' if period else '其他'


def aggregate(partial_rows, store=None):
    """partial_rows: [{anchor, state, types:{type:[{ret}]}}] → {type:{n,wr,...}}"""
    from bt.regime.full_cycle_backtest import stats
    bag = {t: [] for t in TYPE_ORDER}
    db = {}
    peak = {t: [] for t in TYPE_ORDER}
    by_scheme = {}     # scheme -> [ret]
    for row in partial_rows:
        for t, lst in (row.get("types") or {}).items():
            bag.setdefault(t, []).extend([float(x["ret"]) for x in lst])
            db.setdefault(t, []).extend([int(x["days"]) for x in lst
                                         if isinstance(x.get("days"), int)])
            for x in lst:
                sc = x.get('scheme') or scheme_of(x.get('entry_reason') or x.get('reason'), t)
                by_scheme.setdefault(sc, []).append(float(x.get('ret') or 0))
            if store:
                for x in lst:
                    p = _peak_qual(store, x.get("code"), row.get("anchor"))
                    if p:
                        peak.setdefault(t, []).append(p)
    out = {}
    for t, rets in bag.items():
        if not rets:
            out[t] = dict(n=0)
            continue
        n, avg, wr, cum, pf, mdd = stats(rets)
        ds = db.get(t) or []
        out[t] = dict(n=n, wr=round(wr, 1), avg=round(avg, 2),
                      pf=(None if pf == float("inf") else round(pf, 2)),
                      cum=round(cum, 2), mdd=round(mdd, 2),
                      avg_days=(round(sum(ds) / len(ds), 1) if ds else None),
                      median_days=(sorted(ds)[len(ds) // 2] if ds else None))
        ps = peak.get(t) or []
        if ps:
            # 2026-12-16 用户口径：短线「收盘正确率低但峰值不错」——补峰值分档，
            # 回答「峰值 >1% 的占比是多少」。peak0=峰值>0（摸到过浮盈），
            # peak1/peak2/peak5 = 峰值≥1%/2%/5%，peak3 是原有的兑现≥3%。
            def _pk(th):
                return round(100.0 * sum(1 for p in ps if p["hi"] > th) / len(ps), 1)
            out[t].update(
                qual_peak=round(100.0 * sum(1 for p in ps if p["ok"]) / len(ps), 1),
                peak3=round(100.0 * sum(1 for p in ps if p["hit"]) / len(ps), 1),
                peak0=_pk(0), peak1=_pk(1), peak2=_pk(2), peak5=_pk(5),
                avg_hi=round(sum(p["hi"] for p in ps) / len(ps), 2),
                med_hi=round(sorted(p["hi"] for p in ps)[len(ps) // 2], 2),
                peak_n=len(ps))
    # 按 pipeline 分桶（所有周期混合，靠 scheme 前缀区分）
    if by_scheme:
        from bt.regime.full_cycle_backtest import stats as _st
        out['_by_scheme'] = {}
        for sc, rets in by_scheme.items():
            if not rets:
                continue
            n, avg, wr, cum, pf, mdd = _st(rets)
            out['_by_scheme'][sc] = dict(n=n, wr=round(wr, 1), avg=round(avg, 2),
                                         pf=(None if pf == float('inf') else round(pf, 2)))
    return out


def recompute_days(partial_path=None, out=None):
    """按已有 partial 明细复算「实际持仓交易日」（不重跑选股）。

    2026-12-08 用户问「中线/长线/基金平均持仓多久」：days 从本次起才写进明细，
    历史 partial 没有 → 用同一卖规则复算买/卖日，产出 holding_days_<date>.json。
    """
    import glob as _glob
    from bt.regime.full_cycle_backtest import load_cache, sell_rule_for, simulate_trade
    _cand = sorted(_glob.glob(os.path.join(OUT_DIR, "_partial_*.jsonl")),
                   key=lambda x: os.path.getmtime(x))
    pp = partial_path or (_cand[-1] if _cand else "")
    if not pp or not os.path.exists(pp):
        print("找不到 partial 明细：%s" % pp)
        return None
    cache = load_cache()
    all_dates = sorted({d for e in cache.values() for s in e.get("snaps", []) for d in [s.get("date")]})
    dix = {d: i for i, d in enumerate(all_dates)}
    rows = [json.loads(l) for l in open(pp, encoding="utf-8") if l.strip()]
    bag, reasons = {}, {}
    for row in rows:
        asof, state = row["anchor"], row.get("state") or "OSCILLATION"
        for typ, lst in (row.get("types") or {}).items():
            key = "中线" if typ == "基金" else typ
            rule = sell_rule_for(key, state)
            for it in lst:
                code = it["code"]
                if code not in cache:
                    continue
                bidx = dix.get(asof, -1) + 1
                if bidx >= len(all_dates):
                    continue
                tr = simulate_trade(cache, all_dates, (code, it.get("name"), asof, bidx, state), rule)
                if not tr or not tr.get("buy") or not tr.get("sell"):
                    continue
                d = dix.get(tr["sell"], bidx) - dix.get(tr["buy"], bidx)
                bag.setdefault(typ, []).append(d)
                _r = tr.get("reason", "") or ""
                reasons.setdefault(typ, {})
                reasons[typ][_r] = reasons[typ].get(_r, 0) + 1
    out_data = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                "partial": os.path.basename(pp), "by_type": {}}
    print("\n实际持仓交易日（复算自 %s）" % os.path.basename(pp))
    print("%-6s %5s %7s %7s %6s %6s  %s" % ("类型", "n", "均持日", "中位", "P90", "最长", "规则上限"))
    for typ in TYPE_ORDER:
        ds = sorted(bag.get(typ) or [])
        if not ds:
            continue
        cap = {"短线": 5, "中线": 45, "长线": 180, "基金": 45}.get(typ)
        p90 = ds[max(0, int(len(ds) * 0.9) - 1)]
        out_data["by_type"][typ] = {
            "n": len(ds), "avg": round(sum(ds) / len(ds), 1),
            "median": ds[len(ds) // 2], "p90": p90, "max": max(ds),
            "rule_max_hold": cap, "reasons": reasons.get(typ, {}),
        }
        print("%-6s %5d %7.1f %7d %6d %6d  %s" % (
            typ, len(ds), sum(ds) / len(ds), ds[len(ds) // 2], p90, max(ds), cap))
    op = out or os.path.join(OUT_DIR, "holding_days_%s.json" % time.strftime("%Y%m%d"))
    with open(op, "w", encoding="utf-8") as f:
        json.dump(out_data, f, ensure_ascii=False, indent=1)
    print("→ %s" % op)
    return out_data


def load_history():
    hist = []
    if not os.path.exists(HIST_JSONL):
        return hist
    with open(HIST_JSONL, encoding="utf-8") as f:
        for ln in f:
            ln = ln.strip()
            if ln:
                try:
                    hist.append(json.loads(ln))
                except ValueError:
                    pass
    return hist


def print_compare(summary, prev=None, prev_label=""):
    print("\n" + "=" * 92)
    print("正确率汇总（usecase 口径；正确率=单笔收益>0 占比）")
    print("=" * 92)
    head = "%-6s %5s %8s %9s %8s %10s %9s %7s %7s" % (
        "类型", "n", "正确率", "均收益", "盈亏比", "累计", "回撤", "均持日", "中位日")
    if prev:
        head += "   vs %s" % prev_label
    print(head)
    for t in TYPE_ORDER:
        s = summary.get(t) or {}
        if not s.get("n"):
            print("%-6s %5d %8s" % (t, 0, "无样本"))
            continue
        line = "%-6s %5d %8s %9s %8s %10s %9s %7s %7s" % (
            t, s["n"], _pct(s["wr"], 1), "%+.2f%%" % s["avg"],
            ("∞" if s.get("pf") is None else "%.2f" % s["pf"]),
            "%+.2f%%" % s["cum"], "%.2f%%" % s["mdd"],
            ("—" if s.get("avg_days") is None else "%.1f" % s["avg_days"]),
            ("—" if s.get("median_days") is None else "%d" % s["median_days"]))
        if prev:
            # prev 传的是「上次 entry 的 types 字典」（两个调用点都这样传）
            p = prev.get(t) or {}
            if p.get("n") and s.get("wr") is not None:
                d = s["wr"] - float(p.get("wr") or 0)
                line += "   %s%+.1fpp" % ("正确率", d)
                if p.get("avg") is not None:
                    line += " 均值%+.2fpp" % (s["avg"] - float(p["avg"]))
            else:
                line += "   （无同类型历史）"
        print(line)
    print("=" * 92)


def ensure_readme():
    os.makedirs(OUT_DIR, exist_ok=True)
    if not os.path.exists(README_MD):
        with open(README_MD, "w", encoding="utf-8") as f:
            f.write(README)


def save_entry(entry, write_separate=True):
    os.makedirs(OUT_DIR, exist_ok=True)
    ensure_readme()
    with open(HIST_JSONL, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    with open(LATEST_JSON, "w", encoding="utf-8") as f:
        json.dump(entry, f, ensure_ascii=False, indent=1)
    # 2026-12-13：按「数据截止交易日」归档一份不可变快照（用户口径：每个交易日都保留）。
    # history.jsonl 是「每次回测一行」（同日多次会覆盖视角），latest.json 只有最新；
    # 这里以 window.end 为键落 daily/YYYY-MM-DD.json，exe 可下拉查任意历史交易日。
    # 同一天重复回测：保留 engine_fp 更新、更完整的那次（types 更多者优先），不丢历史。
    try:
        day = str((entry.get("window") or {}).get("end") or "")[:10]
        if re.match(r"^\d{4}-\d{2}-\d{2}$", day):
            daily_dir = os.path.join(OUT_DIR, "daily")
            os.makedirs(daily_dir, exist_ok=True)
            path = os.path.join(daily_dir, day + ".json")
            old = None
            if os.path.isfile(path):
                try:
                    with open(path, encoding="utf-8") as f:
                        old = json.load(f)
                except Exception:
                    old = None
            keep = entry
            if old:
                old_n = sum(1 for v in (old.get("types") or {}).values()
                            if isinstance(v, dict) and v.get("n"))
                new_n = sum(1 for v in (entry.get("types") or {}).values()
                            if isinstance(v, dict) and v.get("n"))
                if old_n > new_n or (old_n == new_n and (old.get("ts") or "") > (entry.get("ts") or "")):
                    keep = old
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(keep, f, ensure_ascii=False, indent=1)
            os.replace(tmp, path)
    except Exception as e:  # noqa: BLE001
        print("  [warn] 按交易日归档失败（不影响主归档）: %r" % (e,))
    if write_separate:
        tag = entry["ts"][:10] + "_" + (entry.get("engine_fp") or "nofp")[:8]
        path = os.path.join(OUT_DIR, "%s.json" % tag)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(entry, f, ensure_ascii=False, indent=1)
        return path
    return None


# ────────────────────────────── 主流程 ──────────────────────────────
def main():
    ap = argparse.ArgumentParser(description="usecase 口径回测（三周期+基金）→ data/backtest/accuracy")
    ap.add_argument("--start", default="2020-01-01")
    ap.add_argument("--end", default=None, help="默认=最新交易日")
    ap.add_argument("--step", type=int, default=1, help="每 N 个月度锚点取 1（默认全跑）")
    ap.add_argument("--types", default="", help="逗号子集，如 短线,中线,长线,基金")
    ap.add_argument("--with-common", action="store_true",
                    help="每个锚点先跑 common（完全复刻生产，含网络节点，慢）")
    ap.add_argument("--fund-rule", default="中线", choices=["短线", "中线", "长线"],
                    help="基金/ETF 套用的卖出规则（默认中线）")
    ap.add_argument("--fund-signal", default="base", choices=["base", "t"],
                    help="基金信号：base=baseBuy 底仓买（默认）/ t=tBuy 做T低吸")
    ap.add_argument("--no-agent", action="store_true", default=True,
                    help="关闭 Agent 打分层（默认开：省时且回测不需要 LLM）")
    ap.add_argument("--with-agent", dest="no_agent", action="store_false")
    ap.add_argument("--partial", default=None, help="指定明细文件（默认按日期自动命名）")
    ap.add_argument("--reuse-partial", action="store_true", help="不重跑，只聚合已有明细")
    ap.add_argument("--compare", action="store_true", help="只打印历史对比")
    ap.add_argument("--no-save", action="store_true", help="不写归档")
    ap.add_argument("--recompute-days", action="store_true",
                    help="只按已有 partial 复算实际持仓交易日（不重跑选股）")
    ap.add_argument("--json-out", default=None,
                    help="额外把本次结果写 JSON（供拟合脚本消费；--no-save 时仍写）")
    ap.add_argument("--backfill-daily", action="store_true",
                    help="从 history.jsonl 回填 daily/<交易日>.json（不重跑回测）")
    args = ap.parse_args()

    if args.backfill_daily:
        hist = load_history()
        n = 0
        for e in hist:
            save_entry(e, write_separate=False)
            n += 1
        print("已回填 %d 条历史到 data/backtest/accuracy/daily/" % n)
        return 0

    if args.no_agent:
        os.environ.setdefault("AGENT_ORDER_SCORE", "off")
        os.environ.setdefault("AGENT_SCORE_LLM", "false")

    if args.recompute_days:
        recompute_days(partial_path=args.partial, out=args.json_out)
        return 0

    if args.compare:
        hist = load_history()
        if not hist:
            print("尚无归档：%s" % HIST_JSONL)
            return
        print("历史回测归档（最近 8 次）：")
        print("%-20s %-9s %-22s %s" % ("时间", "引擎指纹", "窗口/抽样", "口径来源"))
        for h in hist[-8:]:
            w = h.get("window") or {}
            win = "%s→%s step=%s" % (w.get("start"), w.get("end"), w.get("step"))
            print("%-20s %-9s %-22s %s" % (h.get("ts"), h.get("engine_fp"),
                                           win, h.get("source") or "usecase"))
        if len(hist) > 1 and (hist[-1].get("window") != hist[-2].get("window")
                              or hist[-1].get("source") != hist[-2].get("source")):
            print("⚠ 上次与本次口径不同（source/window/step 不一致）→ pp 差值只看方向，"
                  "不能当作精确提升。")
        print_compare(hist[-1].get("types") or {},
                      ((hist[-2].get("types") or {}) if len(hist) > 1 else None),
                      "上次(%s)" % (hist[-2]["ts"][:16] if len(hist) > 1 else ""))
        return

    from kline.kline_store import load_store_sanitized, load_store
    from bt.regime.full_cycle_backtest import market_state, sell_rule_for
    import usecase_pipeline as up

    types = [t for t in (args.types.split(",") if args.types else []) if t in TYPE_ORDER]

    t_all = time.time()
    # 2026-11-29 数据卫生：必须走消毒入口。`load_store()` 原样返回，
    # kline_store 里 125 只票的复权段拼接不连续（招行 2015-03-18~20 三根 0.1~0.4 元、
    # 兖矿 2021-07 连续 +41%/+49%）会做出 +107% 这类假收益，且坏点常在**持仓期中间**，
    # 只在成交价上过滤 entry<1 抓不到（招行入场价 14.4 完全正常）。
    cache, dirty = load_store_sanitized()
    bad_dates = dirty_dates(load_store(), 0.21)
    all_dates = sorted({s["date"] for e in cache.values() for s in e.get("snaps", [])})
    date_to_idx = {d: i for i, d in enumerate(all_dates)}
    end = args.end or all_dates[-1]
    anchors = month_anchors(all_dates, args.start, end, args.step)
    fp = up.engine_fingerprint()
    # 2026-12-06 P1：旧口径所有跑批共用 `_partial_<date>.jsonl` 且以 "w" 打开，
    # 同一天并发跑（如四周期 + 基金专项 + 长线 A/B）会互相 truncate、明细全毁。
    # 按 types+step 分文件；--reuse-partial 用同一组参数仍会命中同一个文件。
    _suffix = ("-".join(types) if types else "all") + "-s%d" % args.step
    tag = args.partial or os.path.join(
        OUT_DIR, "_partial_%s_%s.jsonl" % (datetime.date.today().isoformat(), _suffix))
    print("池 %d 只（消毒 %d 只，脏日期 %d 只）| 交易日 %s~%s | 锚点 %d 个 | step=%d | 引擎 %s"
          % (len(cache), dirty, len(bad_dates), all_dates[0], all_dates[-1],
             len(anchors), args.step, fp))
    print("明细：%s" % tag)

    partial_rows = []
    if args.reuse_partial:
        if not os.path.exists(tag):
            raise SystemExit("无明细可重聚合：%s" % tag)
        with open(tag, encoding="utf-8") as f:
            for ln in f:
                if ln.strip():
                    partial_rows.append(json.loads(ln))
        print("复用明细 %d 个锚点" % len(partial_rows))
    else:
        os.makedirs(OUT_DIR, exist_ok=True)
        fh = open(tag, "w", encoding="utf-8")
        for i, asof in enumerate(anchors):
            t0 = time.time()
            rows, state, notes = run_anchor(
                up, cache, all_dates, date_to_idx, asof, types,
                with_common=args.with_common, fund_rule=args.fund_rule,
                sell_rule_for=sell_rule_for, market_state=market_state,
                fund_signal=args.fund_signal, bad_dates=bad_dates)
            row = {"anchor": asof, "state": state, "types": rows, "notes": notes}
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            fh.flush()
            partial_rows.append(row)
            hit = " ".join("%s=%d" % (k, len(v)) for k, v in rows.items() if v) or "0 命中"
            print("[%2d/%2d] %s 大盘%s %s  %.1fs"
                  % (i + 1, len(anchors), asof, state, hit, time.time() - t0), flush=True)
        fh.close()

    # 2026-12-13：峰值合格率（D+1~D+5 最高价 ≥ 买入+0.2%）与收盘口径并行输出，
    # 避免「统计页 47.5% 被当成合格率」的误读（用户口径：合格率应 >60%）。
    _pstore = None
    try:
        from kline.kline_store import load_store as _ls
        _pstore = _ls()
        print("峰值合格率：已加载 K 线用于区间最高价复算")
    except Exception as _e:  # noqa: BLE001
        print("峰值合格率跳过（K 线加载失败）: %s" % str(_e)[:120])
    summary = aggregate(partial_rows, store=_pstore)
    _by_scheme = summary.pop('_by_scheme', {}) or {}
    hist = load_history()
    prev = hist[-1] if hist else None
    cur_win = {"start": args.start, "end": end, "step": args.step, "anchor": "month"}
    if prev and (prev.get("window") != cur_win or prev.get("source") != "usecase"):
        print("⚠ 上次条目口径不同（source/window/step 不一致）→ pp 差值只看方向，不能当精确提升。")
    print_compare(summary, (prev or {}).get("types"), "上次(%s)" % (prev["ts"][:16] if prev else ""))

    entry = {
        "ts": _now(),
        "source": "usecase",
        "engine_fp": fp,
        "window": {"start": args.start, "end": end, "step": args.step, "anchor": "month"},
        "anchors": len(partial_rows),
        "with_common": bool(args.with_common),
        "agent_score": os.environ.get("AGENT_ORDER_SCORE", ""),
        "fund_rule": args.fund_rule,
        "fund_signal": args.fund_signal,
        "types": summary,
        "by_scheme": _by_scheme,
        "elapsed_s": round(time.time() - t_all, 1),
    }
    if args.json_out:
        jp = os.path.abspath(args.json_out)
        os.makedirs(os.path.dirname(jp), exist_ok=True)
        with open(jp, "w", encoding="utf-8") as f:
            json.dump(entry, f, ensure_ascii=False, indent=1)
        print("已写 JSON：%s" % jp)

    if args.no_save:
        print("\n--no-save：未写归档")
        return

    path = save_entry(entry)
    print("\n已归档：%s\n          %s\n           %s" % (HIST_JSONL, LATEST_JSON, path))
    print("提示：以后回测先读 data/backtest/accuracy/README.md，再用 --compare 看历史基线。")


if __name__ == "__main__":
    main()
