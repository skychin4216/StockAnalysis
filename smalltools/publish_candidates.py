# -*- coding: utf-8 -*-
"""PC 候选清单发布：四周期选股(异动共振) → 双端命中对比 → 微信通知 → 上传 COS → 守护轮询。

v11 盘中共振版：交易时段每 10 分钟一轮(v3 守护)，选股不再只看形态——先收集盘中市场上下文
(market_context.py：实时板块资金流 / 日榜 / 连续上榜焦点 / Android 实仓 / exe 命中)，
对每只候选做「技术买点 + 资金/轮动/热度共振」综合排序；推送同时并列 CodeBuddy 命中
与 exe(AutoQuant screen_report) 命中，并附实仓持仓的持/加/减/止损建议。

用法：
  python publish_candidates.py --once            # 跑一次（选股+对比+通知+上传）
  python publish_candidates.py --once --dry      # 只选股+本地输出，不上传不通知
  python publish_candidates.py --daemon          # 每 600 秒(10分钟)轮询，有更新才推(完整推)
  python publish_candidates.py --daemon --interval 600 --no-ctx
                                                  # 关闭市场上下文，纯形态快速模式

数据流：
  data/kline_store.json(池) + _industry_map(行业) + _market_context(盘中异动/资金/热度/实仓/exe)
  → 候选清单 JSON(schema2, groups 含共振字段 reso/total)
  → 每轮推送微信(pushplus/serverchan)：CodeBuddy + exe 命中并列 + 实仓建议 + 板块资金流
  → PUT 到 COS(candidates_key)，APK 工作台「PC 候选」Tab 下载展示
"""
import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from util import bootstrap as _bootstrap # noqa: E402
_bootstrap.ensure_path()  # 2026-12-02：QMT 子目录迁入 qmt/ 后仍需裸名可解析
from cloud import cos_utils  # noqa: E402
from bt.regime.full_cycle_backtest import INDEXES, load_cache, limit_up_flag, market_state  # noqa: E402
# 2026-11-18: backtest_guangmo(analyze_snaps/PARAMS/score_pool) 死代码已删（三周期严格走 XML DAG）
from util.industry_map import build_industry  # noqa: E402
# 2026-11-19: 板块轮动(rotation_rotate/merge_apk_rotation)已全删——APK无此候选组 concept，
# 龙头/行业/概念靠前票的共振趋势过滤在 APK 侧完成
from screen.rotation_engine import macro_div_pref, HIGH_DIVIDEND_SECTORS, oil_high, OIL_HIGH_SECTORS  # noqa: E402
from market.market_context import (  # noqa: E402
    build_context, resonance_for, secid_of, flow_match, fetch_intraday_prices)
from push import push_channel # noqa: E402
# 2026-12-16 守护健康：独立心跳 + 失败退避（治「心脏停止」与「死循环」）
from daemon import daemon_health as DH # noqa: E402

# 2026-12-16：Windows 下不给 CREATE_NO_WINDOW 会给子进程开控制台窗口 →
# GUI 里表现为「黑色 cmd 框一闪即逝」。守护内所有派生进程统一隐藏窗口。
_NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) \
    if os.name == "nt" else 0


def launch_workbench_stats(log, tag="lunch"):
    """2026-12-24：工作台统计每日只后台跑一次，输出落文件（原 DEVNULL 静默失败→停在 12-17）。"""
    flag = os.path.join(ROOT, "data", "records",
                        "workbench_stats_launch_%s.done" % datetime.date.today().strftime("%Y%m%d"))
    if os.path.isfile(flag):
        log("✓ 工作台统计今日已启动过，跳过重复子进程")
        return False
    os.makedirs(os.path.dirname(flag), exist_ok=True)
    with open(flag, "w", encoding="utf-8") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S") + "\n")
    log_path = os.path.join(ROOT, "smalltools", "daemon", "run", "workbench_stats.log")
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    with open(log_path, "a", encoding="utf-8") as lf:
        lf.write("\n=== 工作台统计启动 %s (%s) ===\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), tag))
        lf.flush()
        subprocess.Popen([_py_exe(), "-u", os.path.join(HERE, "workbench/stats_workbench.py"),
                          "--upload"], creationflags=_NOWIN, cwd=HERE,
                         stdout=lf, stderr=subprocess.STDOUT)
    return True
# 技术指标(零依赖纯 Python)：SAR/MACD/KDJ/RSI/CCI/OBV/ATR/MA 单行摘要。
# exe(frozen) 未打包该模块时静默降级，不影响主流程。
try:  # noqa: E402
    from signals.technicals import analyze as _tech_analyze  # noqa: E402
    from signals.technicals import make_tag as _tech_tag  # noqa: E402
    from signals.technicals import rich_tag as _tech_rich  # noqa: E402
    from signals.technicals import sar_alert as _tech_sar_alert  # noqa: E402
    _TECHS_OK = True
except Exception:  # pragma: no cover - frozen exe 旧包缺失时降级
    _TECHS_OK = False

try:  # noqa: E402 - 换手/量比档位标注（旧包缺失时静默降级，不影响 tech 主摘要）
    from signals.technicals import annotate_quote as _tech_quote  # noqa: E402
    from signals.technicals import volume_ratio_of as _tech_vr  # noqa: E402
    _QUOTE_OK = True
except Exception:  # pragma: no cover
    _QUOTE_OK = False

try:  # noqa: E402 - 2026-12-31 通用指标 pipeline（KDJ/MACD/OBV/BOLL）
    from signals import indicator_pipeline as _IP
    from signals import indicator_gate as _IG
    _IG_OK = True
except Exception:  # pragma: no cover
    _IG_OK = False

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if getattr(sys, "frozen", False):
    # frozen exe：__file__ 在解包目录里，HERE/ROOT 会指到 _internal，
    # 导致 usecase_screen / data / 实仓 全部找不到（--aq-task 实测 WinError 267）。
    # 从 exe 所在目录向上找同时含 smalltools/ 与 app/ 的目录作为工程根。
    def _find_repo_root(_start):
        _d = _start
        for _ in range(6):
            if os.path.isdir(os.path.join(_d, "smalltools")) and \
                    os.path.isdir(os.path.join(_d, "app")):
                return _d
            _up = os.path.dirname(_d)
            if _up == _d:
                break
            _d = _up
        return ""
    _root = _find_repo_root(os.path.dirname(os.path.abspath(sys.executable)))
    if _root:
        ROOT = _root
        HERE = os.path.join(ROOT, "smalltools")

TOOLS = HERE            # 兼容 TOOLS 写法（缓存统一落 data/）


def _py_exe():
    """跑子脚本用的解释器：源码/守护用当前 python；frozen exe 时 sys.executable 是 exe 本身，
    必须换成系统 python（否则 [exe, script.py] 会重新弹 GUI 或 WinError 267）。"""
    if not getattr(sys, "frozen", False):
        return sys.executable
    import shutil
    for _n in ("python", "python3", "py"):
        _p = shutil.which(_n)
        if _p:
            return _p
    return sys.executable


def _resolve_app_config():
    """notify 推送配置（app_config.json）：源码=StockAnalysis 工程内；frozen exe 回退探测工程绝对路径。"""
    p = os.path.join(ROOT, "app", "src", "main", "assets", "data", "app_config.json")
    if os.path.exists(p) or not getattr(sys, "frozen", False):
        return p
    # exe 位于 AutoQuant/dist 下，工程根在其上三级；再按本机绝对路径兜底
    for cand in (
        os.path.join(os.path.dirname(sys.executable), "..", "..", "..",
                     "app", "src", "main", "assets", "data", "app_config.json"),
        r"E:\Android\alpha-quant-trading-system\app\src\main\assets\data\app_config.json",
    ):
        cand = os.path.abspath(cand)
        if os.path.exists(cand):
            return cand
    return p


APP_CONFIG = _resolve_app_config()
LAST_FILE = os.path.join(ROOT, "data", "last_publish.json")
# 守护模式每日推送去重档案: 记录当日已推送的候选 secid 与板块动量, 相同信息不重复发送
DIGEST_FILE = os.path.join(ROOT, "data", "_push_digest.json")
OUT_DEFAULT = os.path.join(ROOT, "AutoQuant", "data", "candidates_quant.json")

# APK 扫描结果（外部板块信号源）+ APK 上传的全量 K 线库（动态补池数据源）
APK_SCAN_FILE = os.path.join(ROOT, "data", "last_scan.json")
# 每日节奏情报（daily_intel.py 产出：08:00 宏观/美股、09:00 亚太 → 利好利空板块 + 候选）
DAILY_INTEL_FILE = os.path.join(ROOT, "data", "daily_intel.json")
MARKET_DB = os.path.join(ROOT, "data", "market_data.db")
APK_MIN_SEC_MOM = 10.0  # 2026-11-19: 仅 enrich_cache_from_db 动态补池用，不再做轮动合并

# 2026-09-06 个股基本面画像（逻辑票分档柔性建议）：holding_thesis.json
#   soft=true  → 有中期逻辑/预期：破 -8% 不机械喊清仓，按 risk_pct(逻辑止损) 分档：
#                 -8%~risk_pct 区间给「减仓应对/留底仓做T」，破 risk_pct 才「止损警戒」。
THESIS_FILE = os.path.join(ROOT, "data", "holding_thesis.json")

def _load_thesis():
    """读取个股基本面画像（失败返回 {}，守护不因此中断）。"""
    try:
        with open(THESIS_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _thesis_of(code):
    """按 6 位代码取画像；无则 None。"""
    code = str(code or "").strip()[-6:]
    return (_load_thesis() or {}).get(code)


DEFAULT_CANDIDATES_KEY = "stockanalysis/quant/candidates.json"
# 2026-09-04：用户要求"先把条件放开看推送效果"。通过比例从 0.55 降到 0.45，
# 让更多达到基础的候选进组观察；后续效果好再逐步收紧。
RATIO_THRESHOLD = {"超短": 0.45, "短线": 0.45, "中线": 0.45, "长线": 0.45}
GROUP_SIZE = 8
# 2026-09-05 机构化收敛：面向用户只露 短线/中线/长线 三档。超短引擎保留
# (walk-forward wr51.3% 薄利稳定)，命中折入"短线⚡"极速档。引擎/DB 键不变。
DISPLAY_PERIODS = ("短线", "中线", "长线")
_FLASH_PERIODS = {"超短", "超短线", "ultra_short", "UltraShortQuant"}


def fold_period(period):
    """内部周期键 → 展示档: 超短类 → (短线, True)，其余原样。"""
    return ("短线", True) if period in _FLASH_PERIODS else (period, False)
PREPARED_SIZE = 0  # 2026-11-19: 预备队已删，保留常量仅为兼容引用


# ── 1. 大盘状态与评分 ───────────────────────────────────────────────────
def market_state_trend(cache):
    all_dates = sorted({d for e in cache.values() for s in e.get("snaps", []) for d in [s["date"]]})
    if not all_dates:
        return None, "NO_DATA", all_dates
    asof = all_dates[-1]
    date_to_idx = {d: i for i, d in enumerate(all_dates)}
    idx_snaps = {s: cache.get(s, {}).get("snaps", []) for s in INDEXES}
    st = market_state(idx_snaps, asof, all_dates, date_to_idx)
    trend = st if st in ("BULLISH", "BEARISH") else ("BEARISH" if st == "CRASH" else "OSCILLATION")
    return asof, trend, all_dates


def board_of(code):
    if code.startswith("688"):
        return "科创板"
    if code.startswith("300") or code.startswith("301"):
        return "创业板"
    return "主板"


def norm_ratio(score):
    """2026-12-19 修 ratio=102.94 口径异常：把 DAG 各臂量级不一（0~1 / 0~100 / 原始涨幅%）
    的 score 统一归一到 0~1 的 ratio 字段（排序仍同序，单调映射）。

    - score <= 1 视为已是 0~1（如长线 0.916）
    - 1 < score <= 100 视为百分制（如中线 70、WBO 96）→ /100
    - score > 100（如抄底 dip 的 ret60+abs(drop)=102.94）→ clamp 到 1.0
    - 负数 → 0
    ratio 只用于排序/展示，不作为真实胜率；原始 score 另存 `score` 字段供追溯。
    """
    try:
        s = float(score or 0)
    except (TypeError, ValueError):
        return 0.0
    if s <= 0:
        return 0.0
    if s <= 1:
        return round(s, 4)
    if s <= 100:
        return round(s / 100.0, 4)
    return 1.0



def hot_sectors(cache, industry, asof, top=8, window=20):
    """行业近 window 日平均涨幅（东财行业口径），供清单展示 + 板块代理过滤。

    ★ 2026-09-21 修复「非开盘时热门行情全是 0」：
    原实现硬性要求 `snaps[-1]["date"] == asof`，而 asof 若不是交易日（周末/节假日/
    盘前），**所有票都被 continue → 整个数组为空 → 前端显示 0**。
    现改为**回退到 <= asof 的最近交易日**（`asof_eff`），非开盘时展示上一交易日数据。
    """
    agg = {}
    # ① 先确定有效基准日：asof 本身有数据就用它，否则用 <= asof 的最近交易日
    asof_eff = asof
    if asof:
        latest = ""
        for code, ent in cache.items():
            if code.startswith("sh000") or code.startswith("sz399"):
                continue
            sn = ent.get("snaps") or []
            if sn:
                d = str(sn[-1].get("date"))[:10]
                if d <= asof and d > latest:
                    latest = d
        asof_eff = latest or asof
    for code, ent in cache.items():
        if code.startswith("sh000") or code.startswith("sz399"):
            continue
        snaps = [s for s in (ent.get("snaps") or [])
                 if not asof_eff or str(s.get("date"))[:10] <= asof_eff]
        if len(snaps) < window:
            continue
        closes = [s["close"] for s in snaps[-window:]]
        if not closes or closes[0] <= 0:
            continue
        pct = (closes[-1] / closes[0] - 1) * 100
        ind = industry.get(code[2:], "其他")
        a = agg.setdefault(ind, {"sum": 0.0, "count": 0, "names": []})
        a["sum"] += pct
        a["count"] += 1
        if len(a["names"]) < 5:
            a["names"].append(ent.get("name") or code)
    rows = [{"industry": k, "avg_pct_20d": round(v["sum"] / v["count"], 1),
             "count": v["count"], "names": v["names"]}
            for k, v in agg.items() if v["count"] >= 2]
    rows.sort(key=lambda r: r["avg_pct_20d"], reverse=True)
    return rows[:top]


# ── 1.5 APK 外部板块信号：动态补池 + 轮动合并 ───────────────────────────
def load_apk_rotation():
    """读取 APK 扫描结果(last_scan.json)的 rotation，作为外部板块信号源。

    APK 扫描覆盖全市场板块（PC 池只有 218 只核心股，可能漏掉池外强势板块，
    如农业种植）。返回 [{industry, sec_mom, catalyst, leaders:[{name,secid}], asof}]。
    """
    try:
        with open(APK_SCAN_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return [r for r in (data.get("rotation") or [])
                if isinstance(r, dict) and r.get("industry")]
    except (OSError, ValueError):
        return []


def enrich_cache_from_db(cache, apk_rotation):
    """动态补池：APK 外部板块龙头若不在 PC 池，从 market_data.db 读 K 线补入。

    这样股票池无需扩大，强势板块龙头也能参与评分与轮动聚合。
    """
    if not apk_rotation:
        return cache
    need = {}
    for r in apk_rotation:
        for l in (r.get("leaders") or []):
            sid = l.get("secid")
            if sid and sid not in cache:
                need[sid] = l.get("name") or sid
    if not need or not os.path.exists(MARKET_DB):
        return cache
    import sqlite3
    added = 0
    try:
        con = sqlite3.connect(MARKET_DB)
        cur = con.cursor()
        for sid, nm in need.items():
            rows = cur.execute(
                "SELECT date,open,high,low,close,volume,change_pct,turnover "
                "FROM kline WHERE secid=? ORDER BY date", (sid,)).fetchall()
            if len(rows) < 20:
                continue
            snaps = [{"date": d, "open": o, "high": h, "low": lo, "close": c,
                      "volume": v, "changePct": ch, "turnover": t}
                     for d, o, h, lo, c, v, ch, t in rows]
            cache[sid] = {"name": nm, "snaps": snaps}
            added += 1
        con.close()
    except Exception as e:
        print("APK 动态补池失败:", e)
    if added:
        print("APK 外部信号动态补池 +%d 只: %s" % (added, ", ".join(need)))
    return cache


# ── 1.8 共振评分：市场上下文融合到候选 ─────────────────────────────────
RESO_WEIGHT = 0.06  # 共振分最多折算成 ratio 加成 0.06（技术买点仍为主排序）


MF_WEIGHT = 0.06  # 与 RESO_WEIGHT 同量级：主力画像分最多折算成 ratio 加成 0.06
_MF_CACHE = {}  # 控盘时机列回填缓存：(secid, period)->(phase,timing,wait_flag)，(secid,None) 为兜底

def _load_mainforce_maps():
    """加载主力画像相关产物（缺失则降级，不阻塞选股）。"""
    base = os.path.join(ROOT, "data")
    maps = {"profile": {}, "control": {}, "holder": None, "lhb": {}}
    pj = os.path.join(base, "main_force_profile.jsonl")
    if os.path.exists(pj):
        try:
            for ln in open(pj, encoding="utf-8"):
                ln = ln.strip()
                if not ln:
                    continue
                r = json.loads(ln)
                maps["profile"][r["code"]] = r
        except Exception:
            pass
    cj = os.path.join(base, "control_identify.jsonl")
    if os.path.exists(cj):
        try:
            for ln in open(cj, encoding="utf-8"):
                ln = ln.strip()
                if not ln:
                    continue
                r = json.loads(ln)
                maps["control"][r["code"]] = r
        except Exception:
            pass
    hj = os.path.join(base, "holder_signals.json")
    if os.path.exists(hj):
        try:
            maps["holder"] = json.load(open(hj, encoding="utf-8"))
        except Exception:
            maps["holder"] = None
    lj = os.path.join(base, "lhb.json")
    if os.path.exists(lj):
        try:
            maps["lhb"] = json.load(open(lj, encoding="utf-8")).get("rows", {})
        except Exception:
            maps["lhb"] = {}
    return maps


def _holder_rec_pub(bare, hsig):
    types = []
    states = {}
    build_time = None
    ss = (hsig.get("social_security") or {}).get(bare)
    if ss:
        types.append("社保")
        acts = ss.get("actions") or []
        st = next((a.get("state") for a in acts
                   if a.get("state") in ("新进", "加仓", "增持", "减持", "不变")), "") or ""
        states["社保"] = st
        bes = [a.get("end") for a in acts
               if a.get("state") in ("新进", "加仓", "增持") and a.get("end")]
        build_time = min(bes) if bes else None
    nat = (hsig.get("national") or {}).get(bare)
    if nat:
        types.append("国家队")
        rows = nat.get("rows") or []
        states["国家队"] = (rows[0].get("HOLDER_STATE") or "") if rows else ""
    nb = (hsig.get("north_quarter") or {}).get(bare)
    if nb:
        types.append("北向")
        states["北向"] = nb.get("trend") or ""
    return {"types": types, "states": states, "build_time": build_time}


def _pseudo_profile(sid, maps):
    """画像文件缺失时，用分散 map 现场拼一份（同样喂给 profile_adjust）。"""
    bare = sid[2:] if sid[:2] in ("sh", "sz", "bj") else sid
    ctrl = maps["control"].get(sid) or maps["control"].get(bare)
    if not ctrl and not maps["holder"] and not maps["lhb"]:
        return None
    holder = _holder_rec_pub(bare, maps["holder"]) if maps["holder"] else {}
    lhb = maps["lhb"].get(bare) or maps["lhb"].get(sid) or {}
    return {"code": sid, "control": ctrl or {}, "main_force": {}, "holder": holder, "lhb": lhb or {}}


def _apply_mainforce(it, maps, env, period=None):
    try:
        from review.review_nodes import profile_adjust, classify_mainforce_phase
        sid = it.get("secid") or ""
        prof = (maps["profile"].get(sid) or maps["profile"].get(sid[2:])
                or _pseudo_profile(sid, maps))
        if not prof:
            return
        adj = profile_adjust(prof, env)
        sd = adj.get("score_delta", 0.0) or 0.0
        phase, timing, wait_flag = classify_mainforce_phase(prof, env, period)
        it["mainforce"] = {"score_delta": sd, "verdict": adj["verdict"],
                           "reasons": adj["reasons"][:3], "parts": adj.get("parts")}
        it["mainforce_phase"] = phase
        it["timing"] = timing
        it["wait_flag"] = wait_flag
        it["mf_tag"] = phase
        # 短周期「仅惩罚」过滤器：已涨控盘/机构(sd>0)是反向有害方向，轻降权等待回调，不加分
        if period in ("超短", "短线") and sd > 0:
            mf_norm = max(-1.0, min(1.0, sd / 10.0))
            it["total"] = round(it["total"] - mf_norm * MF_WEIGHT, 3)
            it["mf_penalty"] = round(mf_norm * MF_WEIGHT, 4)
        # 推前填表缓存：控盘时机列按 (secid, period) 回填
        if sid and period:
            _MF_CACHE[(sid, period)] = (phase, timing, wait_flag)
            _MF_CACHE[(sid, None)] = (phase, timing, wait_flag)
    except Exception:
        pass


def ensure_mainforce_data(asof, max_age_h=6):
    """选股前尽力预刷新 龙虎榜(_lhb) + 主力画像(_main_force_profile)，新鲜则跳过。

    降级：网络/超时失败仅告警，沿用旧数据；设 MF_AUTO=0 可完全关闭自动刷新。
    """
    if os.environ.get("MF_AUTO") == "0":
        return
    base = os.path.join(ROOT, "data")
    prof = os.path.join(base, "main_force_profile.jsonl")
    lhb = os.path.join(base, "lhb.json")

    def fresh(p):
        return os.path.exists(p) and (time.time() - os.path.getmtime(p)) < max_age_h * 3600

    try:
        if not fresh(lhb):
            subprocess.run([_py_exe(), os.path.join(HERE, "signals/lhb.py")],
                           creationflags=_NOWIN, timeout=120, capture_output=True)
        if not fresh(prof):
            subprocess.run([_py_exe(), os.path.join(HERE, "signals/main_force_profile.py")],
                           creationflags=_NOWIN, timeout=600, capture_output=True)
    except Exception as e:
        print("[mainforce] 预刷新失败(降级，沿用旧数据):", e)


def decorate_with_ctx(data, ctx):
    """给候选清单叠加市场上下文共振分，并按综合分重排。

    参考网上主流「技术买点 + 资金/题材/轮动共振」思路：不推翻形态准入门槛
    (ratio/ambush)，只做小幅度提权排序，让同档次买点里共振更强的排前面。
    """
    if not ctx:
        return data
    groups = data.get("groups") or {}
    _mf_maps = _load_mainforce_maps()
    _env = {"BULLISH": "bullish", "OSCILLATION": "oscillation", "BEARISH": "bearish"}.get(
        data.get("market_state"), "oscillation")
    for pname, items in groups.items():
        if pname == "板块轮动":
            continue  # 板块轮动组保持板块动量排序，不重排
        for it in items:
            reso = resonance_for(it["secid"], it.get("industry") or "", ctx)
            it["reso"] = reso
            it["total"] = round(it["ratio"] + min(reso["score"] / 8.0, 1.0) * RESO_WEIGHT, 3)
            _apply_mainforce(it, _mf_maps, _env, period=pname)
        items.sort(key=lambda r: (r["total"], r["ratio"], r.get("pass", 0)), reverse=True)
        items[:] = items[:GROUP_SIZE]
    prep = data.get("prepared") or []
    for it in prep:
        reso = resonance_for(it["secid"], it.get("industry") or "", ctx)
        it["reso"] = reso
        it["total"] = round(it["ratio"] + min(reso["score"] / 8.0, 1.0) * RESO_WEIGHT, 3)
        _apply_mainforce(it, _mf_maps, _env, period=it.get("period"))
    prep.sort(key=lambda r: (r["total"], r["ratio"], r.get("pass", 0)), reverse=True)
    data["prepared"] = prep[:PREPARED_SIZE]
    return data


def summarize_context(ctx):
    """把 ctx 压成候选 JSON 的 market_context 展示字段。"""
    if not ctx:
        return {}
    flow_rank = ctx.get("flow_rank") or []
    hot_stale = bool(ctx.get("hot_stale"))
    hot_date = ((ctx.get("daily_hot") or {}).get("date")) or ""
    return {
        "ts": ctx.get("ts"),
        "trading": ctx.get("trading"),
        "hot_date": hot_date,
        "hot_stale": hot_stale,
        "flow_top": [{k: r.get(k) for k in ("name", "main_yi", "main_pct", "zdf_pct")}
                     for r in flow_rank[:5]],
        "flow_bottom": [{k: r.get(k) for k in ("name", "main_yi", "main_pct", "zdf_pct")}
                        for r in flow_rank[-5:]] if len(flow_rank) >= 10 else [],
        "week_focus_count": sum(1 for v in (ctx.get("week_focus") or {}).values() if v >= 2),
        "positions": len(ctx.get("positions") or []),
        "positions_asof": ctx.get("positions_asof"),
        "etf_top": [{"name": r.get("name"), "in_yi": r.get("in_yi"), "chg_pct": r.get("chg_pct")}
                    for r in (ctx.get("etf_flow") or [])[:5]],
    }


def _ma(snaps, n, idx):
    """snaps 前 idx(含) 近 n 日均线。"""
    if idx + 1 < n:
        return None
    seg = snaps[idx + 1 - n:idx + 1]
    vals = [s["close"] for s in seg if s.get("close")]
    return sum(vals) / len(vals) if vals else None


def assess_positions(ctx, cache, data):
    """评估 Android 实仓：每只持仓给持有/加仓/减仓/止损建议。

    规则（实仓风控为主，不依赖形态回测）：
      - 非逻辑票：盈亏 ≤ -8% 或跌破 MA20 且现价低于成本 → 止损/减仓警戒
      - 逻辑票(个股画像 holding_thesis.json soft=true)：-8%~逻辑止损(risk_pct)
        区间 → 「减仓应对」柔性建议(留底仓/做T/企稳加回)，破 risk_pct 才真止损
      - 本轮候选命中(超短/短/中/长/轮动/prepared) → 加仓候选/持有
      - 行业资金净流入>0 且盈亏>0 → 持有增强
      - 其他 → 持有观察
    返回 [{secid,name,code,qty,avg_buy_price,current_price,pnl_pct,period_type,
           sector,in_candidates,hit_periods,ma20,ma60,soft,verdict,note}]
    """
    if not ctx:
        return []   # use_ctx=False（--no-ctx/预演）时不做实仓评估
    pos = ctx.get("positions") or []
    if not pos:
        return []
    asof = data.get("asof", "")
    hit = {}  # secid -> [period,...]
    for pname, items in (data.get("groups") or {}).items():
        for it in items:
            hit.setdefault(it["secid"], []).append(pname)
    # 2026-11-19：预备队命中判定已删（prepared 字段恒空，仅兼容读取保留）
    out = []
    for p in pos:
        raw_code = str(p.get("stock_code") or "").strip()
        if not raw_code:
            continue
        code6 = secid_of(raw_code)[2:]
        sid = secid_of(raw_code)
        name = p.get("stock_name") or code6
        qty = float(p.get("quantity") or 0)
        cost = float(p.get("avg_buy_price") or 0)
        cur = float(p.get("current_price") or 0)
        pnl = round((cur / cost - 1) * 100, 1) if cost > 0 and cur > 0 else None
        # 尽量用池内最新收盘（比镜像 current_price 更新鲜）
        snaps = (cache.get(sid) or {}).get("snaps") or []
        if snaps and snaps[-1].get("date") == asof:
            cur = float(snaps[-1]["close"] or cur)
            pnl = round((cur / cost - 1) * 100, 1) if cost > 0 else None
        idx = len(snaps) - 1
        ma20 = _ma(snaps, 20, idx) if snaps else None
        ma60 = _ma(snaps, 60, idx) if snaps else None
        hit_periods = hit.get(sid) or []
        # 池外/镜像无价的持仓：盘中用实时行情补一次（每轮一次，TTL 缓存）
        if cur <= 0:
            try:
                rt = fetch_intraday_prices([sid]).get(sid) or {}
                if rt.get("price"):
                    cur = float(rt["price"])
                    pnl = round((cur / cost - 1) * 100, 1) if cost > 0 else None
                    if not snaps:
                        snaps = [{"date": asof, "close": cur}]
                        idx = 0
            except Exception:
                pass
        verdict, note = "持有观察", ""
        soft = _thesis_of(code6)
        if cur <= 0 or cost <= 0:
            verdict, note = "数据不足", "无有效成本/现价"
        else:
            sector = p.get("sector") or ""
            f = flow_match(sector, ctx.get("flow") or {}) if sector else None
            fund_in = bool(f and float(f.get("main_yi") or 0) > 0)
            if soft:
                # 逻辑票（个股画像 soft）：-8% 不机械清仓，破逻辑止损(risk_pct)才警戒
                hard_stop = -abs(float(soft.get("risk_pct") or -20.0))
                if pnl is not None and pnl <= hard_stop:
                    verdict, note = "止损警戒", "亏损%.1f%% 跌破逻辑止损位(%.0f%%)" % (
                        pnl, -hard_stop)
                elif pnl is not None and pnl <= -8.0:
                    verdict = "减仓应对"
                    note = "逻辑票回调%.1f%% %s" % (pnl, soft.get("tone") or "")
                elif ma20 is not None and cur < ma20:
                    verdict = "减仓应对"
                    note = "跌破MA20(%.2f) %s" % (ma20, soft.get("tone") or "")
                elif hit_periods:
                    verdict = "加仓候选"
                    note = "本轮命中:%s" % "/".join(hit_periods[:3])
                elif pnl is not None and pnl > 0:
                    verdict = "持有"
                    note = "行业资金流入 逻辑票浮盈%.1f%%" % pnl
                else:
                    verdict = "持有观察"
                    note = "逻辑票浮亏%.1f%% 等企稳" % (pnl if pnl is not None else 0)
            else:
                if pnl <= -8.0:
                    verdict = "止损警戒"
                    note = "亏损%.1f%% 已达止损位" % pnl
                elif ma20 is not None and cur < ma20 and pnl is not None and pnl < 0:
                    verdict = "减仓警戒"
                    note = "跌破MA20(%.2f) 浮亏%.1f%%" % (ma20, pnl)
                elif hit_periods:
                    verdict = "加仓候选"
                    note = "本轮命中:%s" % "/".join(hit_periods[:3])
                elif fund_in and pnl is not None and pnl > 0:
                    verdict = "持有"
                    note = "行业资金流入 浮盈%.1f%%" % pnl
        # 除权除息提示（2026-09-29）：开盘机械下杀≠真跌，抑制恐慌止损，附做T参考
        try:
            from dividend.dividend_drift import ex_div_check as _exd
            _ec = _exd(sid, snaps) if snaps else {}
            if _ec.get("is_ex_div"):
                _g = _ec.get("gap_pct")
                _extra = ("⚠️今日除权(%s)%s：开盘下杀=机械除权非真跌，不恐慌止损；"
                          "做T摊成本为主（填权率≈43%%非稳赚%s）" % (
                              _ec.get("name", "XD"),
                              (" -%.2f%%" % -_g) if _g is not None else "",
                              "·节前控仓" if _ec.get("holiday_tight") else ""))
                note = (_extra + " " + note).strip()
                # 除权日把机械缺口当破位→降级为持有观察（避免误止损）
                if verdict == "止损警戒":
                    verdict = "持有观察"
        except Exception:
            pass
        out.append({
            "secid": sid, "name": name, "code": code6, "qty": qty,
            "avg_buy_price": round(cost, 3), "current_price": round(cur, 3),
            "pnl_pct": pnl, "period_type": p.get("period_type") or "",
            "sector": p.get("sector") or "",
            "in_candidates": bool(hit_periods), "hit_periods": hit_periods,
            "ma20": round(ma20, 3) if ma20 else None,
            "ma60": round(ma60, 3) if ma60 else None,
            "soft": bool(soft), "verdict": verdict, "note": note,
            # 2026-09-28：账户归属（APK real_positions 的 account_id；
            # main=apk精选 / quant_auto=pc精选 / IDx），老包无该字段兜底 main
            "account": str(p.get("account_id") or p.get("account") or "main").strip() or "main",
        })
    return out


def assess_portfolio(pos_advice, max_single=0.30, top2_max=0.55, stop_pct=-8.0):
    """组合级风控纪律（机构化一期）：单票仓位上限 / 集中度上限 / 整体止损。

    pos_advice: assess_positions() 输出（含 qty/avg_buy_price/current_price）。
    分母 = 持仓总市值(现价)。至少 1 只有效持仓才计算。
    返回 {n, total_mv, pnl_pct, alerts:[...]}，无效返回 {}。
    """
    # 2026-12-07：① 同 code 多账户 → 按 code 合并，避免组合仓位重复计算；
    # ② 成本缺失不再直接剔除（旧版 `avg_buy_price>0` 会把该票从组合里凭空抹掉），
    #    改为「计入市值/集中度，但不计入盈亏分母」，并单独提示，避免盈亏假 0。
    agg = {}
    for p in (pos_advice or []):
        q = float(p.get("qty") or 0)
        px = float(p.get("current_price") or 0)
        if q <= 0 or px <= 0:
            continue
        c6 = str(p.get("code") or "")[-6:]
        e = agg.setdefault(c6, {"qty": 0.0, "price": px, "p": p,
                                "cost_qty": 0.0, "cost_sum": 0.0})
        e["qty"] += q
        a = float(p.get("avg_buy_price") or 0)
        if a > 0:
            e["cost_qty"] += q
            e["cost_sum"] += q * a
    if not agg:
        return {}
    total_mv = sum(e["qty"] * e["price"] for e in agg.values())
    cost_mv = sum(e["cost_sum"] for e in agg.values())
    val_mv = sum(e["qty"] * e["price"] for e in agg.values() if e["cost_qty"] > 0)
    no_cost = [e["p"].get("name") or c for c, e in agg.items() if e["cost_qty"] <= 0]
    if total_mv <= 0:
        return {}
    pnl_ok = (val_mv > 0 and cost_mv > 0)
    pnl_pct = round((val_mv / cost_mv - 1) * 100, 1) if pnl_ok else 0.0
    ranked = sorted(((e["qty"] * e["price"], e) for e in agg.values()), key=lambda m: -m[0])
    alerts = []
    over = [r for r in ranked if r[0] / total_mv > max_single]
    for cur_mv, e in over[:3]:
        p = e["p"]
        ratio = cur_mv / total_mv
        alerts.append("🔴 %s(%s) 占持仓%.0f%% 超单票上限%d%% → 建议减至≤%d%%" % (
            p.get("name") or "", str(p.get("code") or "")[-6:],
            ratio * 100, max_single * 100, max_single * 100))
    if len(over) > 3:
        alerts.append("…另%d只超限" % (len(over) - 3))
    top2 = (ranked[0][0] + ranked[1][0]) if len(ranked) >= 2 else total_mv
    if len(agg) >= 3 and top2 / total_mv > top2_max:
        alerts.append("🟠 前2大持仓占%.0f%% 超集中度上限%d%% → 建议分散至≥3只" % (
            top2 / total_mv * 100, top2_max * 100))
    if pnl_ok and pnl_pct <= stop_pct:
        alerts.append("🔻 组合整体浮亏%.1f%% 达整体止损%d%% → 建议降仓防守" % (
            pnl_pct, -stop_pct))
    if no_cost:
        alerts.append("⚠ 成本缺失 %d 只（%s），已计入仓位但不计入盈亏 —— 盈亏不是 0"
                      % (len(no_cost), "、".join(no_cost[:4])))
    return {"n": len(agg), "total_mv": round(total_mv, 0),
            "pnl_pct": pnl_pct, "pnl_available": pnl_ok,
            "cost_missing": len(no_cost), "alerts": alerts}


# ── 2. 候选清单生成 ────────────────────────────────────────────────────
# 2026-10-11：三周期候选严格来自 XML DAG（usecase_screen.py 跑 assets/usecases 三态 XML，
# 与 APK/exe 同源），不再用四周期回测（_full_cycle_backtest / backtest_guangmo.analyze_snaps）。
_PERIOD_KEY = {"短线": "short", "中线": "mid", "长线": "long"}


def _load_dag_screen(asof):
    """读 XML DAG 当日选股结果（dag_screen_latest.json，与 APK/exe 同源）。
    返回 result（周期标签->订单列表）或 None（未跑/过期/降级）。"""
    try:
        with open(DAG_SCREEN_FILE, encoding="utf-8") as f:
            dag = json.load(f)
    except (OSError, ValueError):
        return None
    if dag.get("asof") != asof:
        # 2026-12-11：盘中 DAG 用今日实时快照产出 asof=今天，而 kline_store 的
        # market_state asof 还是 T-1，旧逻辑会拒绝今天的结果 → 候选恒空。
        # 只接受「DAG 比缓存新」的这一种情况；DAG 更旧仍拒绝。
        try:
            _ok_newer = str(dag.get("asof") or "") > str(asof or "")
        except Exception:
            _ok_newer = False
        if not _ok_newer:
            print("[候选] dag_screen_latest.json asof=%s 与当前 %s 不符，跳过" % (dag.get("asof"), asof))
            return None
        print("[候选] 采用更新的 DAG asof=%s（缓存 asof=%s）" % (dag.get("asof"), asof))
    if dag.get("degraded"):
        print("[候选] dag_screen_latest.json 引擎降级(bypass_missing=%s)，不采用" % dag.get("bypass_missing"))
        return None
    return dag.get("result") or {}


# ── 冷门板块降权（2026-11-09 用户需求 #1，11-09 晚按用户反馈改软模式）────────
# 初版是「短线硬剔除」，用户反馈：①房地产倒可以做做短线（有政策题材脉冲）→ 移出名单；
# ②水电/银行有的短线挺有弹性（但确实偏中长线）→ 不硬删，改**短线降权**；
# ③中长线满足条件要保留 → 本闸门只作用于短线（中线/长线/埋伏/高息不动）。
# 名单 data/selection_cold_sectors.json 可编辑：mode=soft(默认,ratio×COLD_PENALTY)/veto(剔除)/off。
COLD_SECTOR_FILE = os.path.join(ROOT, "data", "selection_cold_sectors.json")
COLD_SECTORS_DEFAULT = [
    "银行", "保险", "电力", "公用事业", "高速公路", "港口", "航运港口",
    "水务", "燃气", "水泥", "钢铁", "基建", "工程设计", "铁路公路",
]
COLD_PENALTY = 0.55          # soft 模式：短线 ratio × 该系数（排名后移但保留）
COLD_IND_CACHE = os.path.join(ROOT, "data", "records", "industry_em.json")


def _em_industry_map(secids):
    """{sh600048: 房地产开发}：优先本地映射（AutoQuant/data CSV 的东财行业，bare6 键），
    缺的用东财 f127 行业字段补（按日缓存）。行业抓不到的票保留（宁可不删不误删）。"""
    import urllib.request
    import datetime as _dt
    ind = {}
    try:
        from util.industry_map import build_industry
        ind.update(build_industry())          # bare6 → 行业名
    except Exception:  # noqa: BLE001
        pass
    today = _dt.date.today().isoformat()
    try:
        j = json.load(open(COLD_IND_CACHE, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        j = {}
    if j.get("date") != today:
        j = {"date": today, "map": {}}
    m = j.get("map") or {}
    ind.update({k: v for k, v in m.items() if v})
    need = [s for s in secids if s[2:] not in ind and s not in m]
    for sid in need:
        try:
            mkt = "1" if sid.startswith("sh") else "0"
            url = ("https://push2.eastmoney.com/api/qt/stock/get?secid=%s.%s"
                   "&fields=f127&invt=2&fltt=2" % (mkt, sid[2:]))
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=6) as r:
                d = json.loads(r.read().decode("utf-8"))
            v = (d.get("data") or {}).get("f127")
            if v:
                m[sid] = str(v)
        except Exception:  # noqa: BLE001
            pass
    j["map"] = m
    try:
        os.makedirs(os.path.dirname(COLD_IND_CACHE), exist_ok=True)
        json.dump(j, open(COLD_IND_CACHE, "w", encoding="utf-8"), ensure_ascii=False)
    except Exception:  # noqa: BLE001
        pass
    return ind


def apply_cold_sector_gate(groups, periods=("短线",)):
    """冷门板块闸门：短线订单对防御行业降权（soft，默认）或剔除（veto）。返回 (新groups, note)。"""
    try:
        cfg = json.load(open(COLD_SECTOR_FILE, encoding="utf-8"))
        cold = cfg.get("sectors") or COLD_SECTORS_DEFAULT
        mode = str(cfg.get("mode") or os.environ.get("COLD_GATE", "soft")).strip().lower()
    except Exception:  # noqa: BLE001
        cold = COLD_SECTORS_DEFAULT
        mode = str(os.environ.get("COLD_GATE", "soft")).strip().lower()
    if mode in ("off", "0", "false", "no"):
        return groups, None
    sids = sorted({it.get("secid") for k in periods for it in (groups.get(k) or []) if it.get("secid")})
    if not sids:
        return groups, None
    ind = _em_industry_map(sids)
    out = dict(groups)
    hit = []       # (名称(行业), 是否被剔除)
    for k in periods:
        lst = []
        for it in (groups.get(k) or []):
            sid = it.get("secid")
            ind_name = ind.get(sid) or ind.get(sid[2:]) or ""
            if ind_name and any(c in str(ind_name) for c in cold):
                hit.append("%s(%s)" % (it.get("name") or sid, ind_name))
                if mode == "veto":
                    continue
                try:                       # soft：ratio 降权，保留在订单里但排名后移
                    it = dict(it)
                    it["ratio"] = round(max(0.0, min(1.0, float(it.get("ratio") or 0) * COLD_PENALTY)), 4)
                except Exception:  # noqa: BLE001
                    pass
            lst.append(it)
        out[k] = lst
    if not hit:
        return groups, None
    verb = "剔除" if mode == "veto" else "降权×%.2f" % COLD_PENALTY
    return out, "短线%s %d 只防御板块：%s" % (
        verb, len(hit), "、".join(hit[:8]) + ("…" if len(hit) > 8 else ""))


def apply_fund_gate(groups, trend, industry, cache=None,
                    periods=("短线", "中线", "长线")):
    """基本面闸门接入生产（2026-10-25）：剔小票 / 龙头加权 / 利润正增加权，阈值按大盘 regime 动态。

    - 开关 FUND_GUARD=on(默认) / report(只统计不改动) / off
    - 阈值来自 _fund_guard.regime_params(trend, shrink)：弱市 min_cap 抬到 120 亿、利润下滑罚更重；
      牛市降到 60 亿、罚更轻（依据见 _fund_guard.FUND_GUARD_REGIME 注释）
    - 2026-11-12 用户口径：大盘缩量（上证当日量/前5日均量 < 0.95）时切「低市值优先」档
      —— min_cap 降到 30 亿、关闭大市值龙头加权、市值分位最低 35% 加 small_cap_boost。
    - **抓不到市值/利润时整体跳过**（不误删候选）；未知市值的单票保留
    返回 (新 groups, note 字符串或 None)。
    """
    mode = str(os.environ.get("FUND_GUARD", "on")).strip().lower()
    if mode in ("off", "0", "false", "no"):
        return groups, None
    try:
        from signals import fund_guard as fg 
    except Exception as e:  # noqa: BLE001
        return groups, "基本面闸门不可用：%s" % e
    vol_ratio, shrink = fg.volume_shrink(cache)
    p = fg.regime_params(trend, shrink=shrink)
    sids = sorted({it.get("secid") for k in periods for it in (groups.get(k) or [])
                   if it.get("secid")})
    if not sids:
        return groups, None
    try:
        cap = fg.load_market_cap_map(sids)
        prof = fg.load_profit_map(sids)
    except Exception as e:  # noqa: BLE001
        return groups, "基本面数据抓取失败（跳过，避免误删）：%s" % e
    if not any(v for v in (cap or {}).values()):
        return groups, "市值全缺（跳过，避免误删）"
    box = {}
    for k in periods:
        for it in (groups.get(k) or []):
            sid = it.get("secid")
            if sid and sid not in box:
                box[sid] = {"ratio": float(it.get("ratio") or 0)}
    keep, stats = fg.apply_fund_guards(box, cap, prof, industry,
                                       min_cap=p["min_cap"],
                                       cap_boost=p["cap_boost"],
                                       profit_boost=p["profit_boost"],
                                       small_cap_boost=p["small_cap_boost"])
    note = ("regime=%s 量比=%s%s min_cap=%.0f亿 leader+%.2f smallcap+%.2f profit+%.2f "
            "→ 剔小票 %d / 龙头加权 %d / 低市值加权 %d / 利润正增 %d / 利润下滑 %d / 保留 %d"
            % (trend, vol_ratio, "(缩量)" if shrink else "", p["min_cap"],
               p["cap_boost"], p["small_cap_boost"], p["profit_boost"],
               stats.get("dropped_cap", 0), stats.get("leader_boost", 0),
               stats.get("small_cap_boost", 0),
               stats.get("profit_up", 0), stats.get("profit_down", 0),
               stats.get("kept", 0)))
    if mode == "report":
        return groups, "[report 不生效] " + note
    out = dict(groups)
    dropped = 0
    for k in periods:
        lst = []
        for it in (groups.get(k) or []):
            sid = it.get("secid")
            if sid in keep:
                it = dict(it)
                it["ratio"] = round(float(keep[sid].get("ratio", it.get("ratio") or 0)), 2)
                if keep[sid].get("leader"):
                    it["fund_leader"] = True
                if keep[sid].get("profit_up"):
                    it["fund_profit_up"] = True
                lst.append(it)
            else:
                dropped += 1
        lst.sort(key=lambda r: -float(r.get("ratio") or 0))
        out[k] = lst
    return out, note + " / 实际剔除 %d" % dropped


# ── 执行层「集合竞价 gap」闸门（2026-10-28）──────────────────────────────────
# 实证：docs/量化统计与算法手册.md §14（33.4 万采样，基准=开盘价买入）：
#   gap<=-5 → T+5 +4.57%/胜率50.6%；gap>=+5 → 当日 T+1 -0.84%、不追。
# 只在 **09:25–09:45** 生效：此时今日开盘价已定，「今日 gap」才等于「买入日 gap」；
# EOD 轮次拿不到次日 gap，直接跳过（绝不用扫描日 gap 冒充 = 未来函数）。
# AUCTION_GATE=on（默认，剔 gap>=+5）/ report（只打标）/ off。
AUCTION_GATE = os.environ.get("AUCTION_GATE", "on").lower()


def _in_auction_window(now=None):
    import datetime as _dt
    now = now or _dt.datetime.now()
    # 2026-12-06：周末不生成竞价台账/直达票，避免 FORCED 快照被当成当日 9:25 结果
    if now.weekday() >= 5:
        return False
    hm = now.hour * 60 + now.minute
    return 9 * 60 + 25 <= hm <= 9 * 60 + 45


def apply_auction_gate(data, cache=None):
    """给候选打 gap 标签；on 模式下剔除「高开>=+5%」的追高票（唯一实证为负的一档）。"""
    if AUCTION_GATE not in ("on", "report") or not _in_auction_window():
        return data
    try:
        from screen import auction as A 
    except Exception:  # noqa: BLE001
        return data
    groups = data.get("groups") or {}
    secids = []
    for grp in groups.values():
        for it in (grp or []):
            sid = it.get("secid")
            if sid:
                secids.append(sid)
    for it in (data.get("prepared") or []):
        sid = it.get("secid") if isinstance(it, dict) else None
        if sid:
            secids.append(sid)
    if not secids:
        return data
    gaps = A.gap_batch(secids)
    if not gaps:
        return data
    blocked, tagged = [], []
    for gname, grp in groups.items():
        kept = []
        for it in (grp or []):
            sid = it.get("secid") or ""
            g = gaps.get(sid)
            d = A.gap_decision(g)
            it["auction_gap"] = g
            it["auction_action"] = d["action"]
            it["auction_note"] = d["tag"]
            if d["action"] == "block":
                blocked.append({"secid": sid, "name": it.get("name"), "gap": g})
                if AUCTION_GATE == "on":
                    continue
            elif d["action"] in ("add", "add_half", "cut"):
                tagged.append({"secid": sid, "name": it.get("name"), "gap": g,
                               "action": d["action"]})
            kept.append(it)
        groups[gname] = kept
    data["auction_gate"] = {
        "mode": AUCTION_GATE,
        "at": time.strftime("%H:%M:%S"),
        "blocked": blocked,
        "tagged": tagged,
        "n": len(gaps),
    }
    return data


# ─────────── 9:25 竞价龙头直达（2026-11-05）───────────
# 数据流：core.auction_feed（券商 L2 / 东财 / 腾讯 L1 / 离线 统一 wrapper）
#   → smalltools/_auction_leader 打分 → data/auction_leaders/YYYY-MM-DD.jsonl 台账
#   → 本函数把「跨期稳定层」并入 groups["短线"]（进入推送 + COS + APK「PC候选」）
#   → AutoQuant/usecase_screen.py 同时把同一份 hits 并入 dag_screen_latest.json 订单。
# 开关：AUCTION_DIRECT=on(默认，只放 stable 层) / report(只记录) / off
#       AUCTION_DIRECT_LEADER=1 才额外放行「竞价龙头打分」层（仅 2024 后有 alpha）。
AUCTION_DIRECT = os.environ.get("AUCTION_DIRECT", "on").lower()
_AUCTION_LEDGER_TRIED = set()

# ── 2026-12-07 P0：竞价链的「启动动作点」──────────────────────────────
# 此前 9:25 台账只在 apply_auction_direct() 里被动触发，而守护 09:00~09:29 的
# pre 段末尾直接 _sleep_until(9:30)，am 段又要先跑 1~7 分钟 run_prep；
# 结果 9:25~9:45 这个窗口内**没有任何代码执行**（今天 rounds={}、
# data/auction_leaders/ 停在 11-25，竞价快照只剩中午 FORCED 演练）。
# 现在由守护在 09:15 / 09:25 显式驱动，且 am 首轮抢在 prep 之前跑。
AUCTION_REQUEST_FILE = os.path.join(ROOT, "data", "qmt_bridge", "auction_request.json")
AUCTION_SNAPSHOT_FILE = os.path.join(ROOT, "data", "qmt_bridge", "auction_snapshot.json")
AUCTION_DAILY_FILE = os.path.join(ROOT, "data", "_auction_direct.json")


def prepare_auction_request(log=print):
    """09:15 写竞价全推票池：WBO._export_auction 只在 9:15~9:25 且本文件有 codes 时导出。

    票池沿用现成 request 的 500 只；force 恒 False —— 演练快照 session=FORCED
    会被 QmtBridgeAuctionSource.available() 拒掉，绝不能拿中午 FORCED 当 9:25 真值。
    """
    codes = []
    try:
        with open(AUCTION_REQUEST_FILE, encoding="utf-8") as f:
            codes = [str(c) for c in (json.load(f).get("codes") or [])][:500]
    except Exception:
        pass
    if not codes:
        try:
            from kline import kline_store as _KS
            store = _KS.load_store() or {}
            for c in list(store)[:500]:
                bare = str(c).split(".")[0][-6:]
                if bare.isdigit() and len(bare) == 6:
                    codes.append(bare + (".SH" if bare[0] in "569" else ".SZ"))
        except Exception as e:  # noqa: BLE001
            log("[竞价] 票池兜底失败：%s" % e)
    if not codes:
        log("[竞价] 无法构造竞价票池，跳过 9:15 全推请求")
        return False
    doc = {"asof": time.strftime("%Y-%m-%d"), "force": False, "codes": codes,
           "n": len(codes), "by": "publish_candidates", "ts": time.time()}
    try:
        os.makedirs(os.path.dirname(AUCTION_REQUEST_FILE), exist_ok=True)
        tmp = AUCTION_REQUEST_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False)
        os.replace(tmp, AUCTION_REQUEST_FILE)
        log("[竞价] 09:15 全推请求已写：%d 只（force=false，等 QMT 导 AUCTION_OPEN 快照）" % len(codes))
        return True
    except Exception as e:  # noqa: BLE001
        log("[竞价] 写全推请求失败：%s" % e)
        return False


def build_auction_925_ledger(log=print):
    """09:25 校验真竞价快照 → 生成当日龙头台账 + 直达名单落盘。

    只认 session=AUCTION_OPEN 且 asof=今日 的快照；FORCED/隔日一律拒绝，
    避免把盘后演练写进实盘台账（手册 §13.7）。
    """
    try:
        with open(AUCTION_SNAPSHOT_FILE, encoding="utf-8") as f:
            snap = json.load(f) or {}
    except Exception as e:  # noqa: BLE001
        log("[竞价] 09:25 快照不可读：%s" % e)
        return False
    session = str(snap.get("session") or "").upper()
    asof = str(snap.get("asof") or "")
    today = time.strftime("%Y-%m-%d")
    # 2026-12-09：只认「当日真实竞价」快照 —— session 必须是 AUCTION_OPEN。
    # 不放宽到 FORCED：FORCED 是窗口外演练导出，volume/amount 是**全天累计量**、
    # 五档可能全 0，拿它算竞价量比/金额会得到错数（手册 §13.7）。
    # 若 QMT 里报源=FORCED，正确做法是更新 QMT 里的 core/qmt/WBO.py（窗口判定），
    # 而不是在消费端放宽。
    if session != "AUCTION_OPEN" or asof != today:
        log("[竞价] 09:25 快照非当日真实竞价（session=%s asof=%s）→ 拒绝生成台账"
            % (session or "?", asof or "?"))
        return False
    age = time.time() - float(snap.get("ts") or 0)
    if age > 1800:
        log("[竞价] 09:25 快照已过期（%.0fs）→ 拒绝生成台账" % age)
        return False
    try:
        if ROOT not in sys.path:
            sys.path.insert(0, ROOT)
        from core import preview_auction_leaders
        r = preview_auction_leaders(save=True)
        _src = str(r.get("source") or "")
        if _src == "offline" or not _src:
            log("[竞价] 实时竞价源全部不可用（source=%s）→ 拒绝生成台账（禁止 offline 兜底）" % (_src or "?"))
            return False
        log("[竞价] 09:25 台账生成：源=%s n=%d → %s"
            % (r.get("source"), r.get("n"), r.get("ledger")))
        from screen import auction_leader as AL
        hits = AL.direct_hits(mode=AUCTION_DIRECT,
                              leader_boost=(os.environ.get("AUCTION_DIRECT_LEADER") == "1"))
        with open(AUCTION_DAILY_FILE, "w", encoding="utf-8") as f:
            json.dump({"asof": today, "at": time.strftime("%H:%M:%S"),
                       "source": r.get("source"), "n": len(hits), "hits": hits},
                      f, ensure_ascii=False, indent=1)
        log("[竞价] 09:25 直达 %d 只 → data/_auction_direct.json" % len(hits))
        # 2026-12-09 用户口径：竞价龙头只几只，直接走「中继/远程」明细推送，
        # 不塞进 1.2MB 的 push_latest 大包（COS 流量费）。APK 读 payload.list 建卡片。
        try:
            from push import push_channel as _PC
            _names = {}
            try:
                _np = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                   "data", "code_names.json")
                _names = json.load(open(_np, encoding="utf-8")) or {}
            except Exception:
                _names = {}
            _md = []
            _plist = []
            for _h in hits[:10]:
                _code = str(_h.get("secid") or "")[-6:]
                _gap = _h.get("gap_pct")
                _h_name = str(_h.get("name") or "").strip()
                _nm = (_names.get(_code) or (_h_name if _h_name and _h_name != _code else None) or _code)
                _md.append("%s  %s  %s" % (
                    _nm, _code,
                    ("%+.2f%%" % _gap) if isinstance(_gap, (int, float)) else "—"))
                _plist.append({"code": _code, "name": _nm,
                               "price": _h.get("price") or 0, "pct": _gap,
                               "reason": "竞价直达"})
            _n = _PC.relay_push("🎯 竞价直达 %d 只（09:25 实时竞价）" % len(hits),
                                "\n".join(_md), None, kind="detail",
                                payload={"list": _plist}, force=True)
            log("[竞价] 明细已推中继（delivered=%d）" % _n)
        except Exception as _e:  # noqa: BLE001
            log("[竞价] 明细推送失败（不阻塞）: %s" % _e)
        return True
    except Exception as e:  # noqa: BLE001
        log("[竞价] 09:25 台账生成失败：%s" % e)
        return False


def _ensure_auction_ledger():
    """9:25~9:45 窗口内幂等生成当日竞价台账（每天最多试一次，失败也只试一次）。"""
    day = time.strftime("%Y-%m-%d")
    if day in _AUCTION_LEDGER_TRIED:
        return
    _AUCTION_LEDGER_TRIED.add(day)
    try:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        ledger = os.path.join(root, "data", "auction_leaders", day + ".jsonl")
        if os.path.exists(ledger):
            return
        if root not in sys.path:
            sys.path.insert(0, root)
        from core import preview_auction_leaders
        r = preview_auction_leaders(save=True)
        _src = str(r.get("source") or "")
        if _src == "offline" or not _src:
            # 2026-12-09 用户口径：竞价必须实时，offline 回放不得冒充实时竞价
            try:
                os.remove(ledger)
            except Exception:  # noqa: BLE001
                pass
            print("[竞价] 实时竞价源全部不可用（source=%s）→ 不生成台账/直达（禁止 offline 兜底）" % (_src or "?"))
            return
        print("[竞价] 9:25 台账生成：源=%s n=%d → %s"
              % (r.get("source"), r.get("n"), r.get("ledger")))
    except Exception as e:  # noqa: BLE001
        print("[竞价] 台账生成失败（本轮跳过直达）: %s" % e)


def apply_auction_direct(data, cache=None):
    """把 9:25 竞价直达候选并入短线订单（groups["短线"] 最前面）。"""
    if not isinstance(data, dict) or AUCTION_DIRECT == "off" or not _in_auction_window():
        return data
    _ensure_auction_ledger()
    try:
        from screen import auction_leader as AL 
        hits = AL.direct_hits(
            mode=AUCTION_DIRECT,
            leader_boost=(os.environ.get("AUCTION_DIRECT_LEADER") == "1"))
    except Exception as e:  # noqa: BLE001
        print("[竞价] 直达读取失败: %s" % e)
        return data
    if not hits:
        return data
    if AUCTION_DIRECT == "report":
        data["auction_direct"] = {"mode": "report", "at": time.strftime("%H:%M:%S"),
                                  "watched": [x["name"] for x in hits]}
        return data
    groups = data.setdefault("groups", {})
    short = groups.setdefault("短线", [])
    have = {x.get("secid") for x in short}
    added, gap_blocked = [], []
    for h in hits:
        sid = h["secid"]
        if sid in have:
            continue
        # 2026-12-06 P0 修「两闸门互搏」：apply_auction_gate 刚剔掉 gap>=5% 的追高票，
        # 直达层不能再用 insert(0) 把它插回最前（旧版后执行者覆盖先执行者且优先级最高）。
        # 复用同一 gap_decision 单一事实源，保证执行层与竞价层同口径。
        g = h.get("gap_pct")
        if AUCTION_GATE == "on" and g is not None:
            try:
                from screen import auction as A
                act = A.gap_decision(float(g)).get("action")
            except Exception:  # noqa: BLE001
                act = "block" if float(g) >= 5 else "keep"
            if act == "block":
                gap_blocked.append("%s(%+.1f%%)" % (h.get("name") or sid, float(g)))
                continue
        short.insert(0, {
            "secid": sid, "name": h.get("name") or sid,
            "industry": (h.get("sector") or "其他"),
            "board": board_of(sid[2:]),
            "pass": 1, "total": 1, "ratio": norm_ratio(h.get("score")),
            "score": round(float(h.get("score") or 0), 4),
            "ambush": False, "flash": "", "signal_period": "短线",
            "auction_direct": h.get("tier"),
        })
        have.add(sid)
        added.append("%s(%s)" % (h.get("name") or sid, h.get("tier")))
    data["auction_direct"] = {"mode": "on", "at": time.strftime("%H:%M:%S"),
                              "added": added, "n": len(added),
                              "gap_blocked": gap_blocked}
    if added:
        print("[竞价] 直达 %d 只并入短线: %s" % (len(added), "、".join(added)))
    return data


def build_candidates(cache, industry, ctx=None):
    asof, trend, _ = market_state_trend(cache)
    if not asof:
        return None
    ensure_mainforce_data(asof)  # ABC：选股前尽力预刷新龙虎榜+主力画像（降级不阻塞）
    # ① 外部板块信号：动态补池（池外龙头 K 线并入）
    apk_rotation = load_apk_rotation()
    cache = enrich_cache_from_db(cache, apk_rotation)

    # ② 三周期候选：2026-10-11 起严格来自 XML DAG（usecase_screen.py 跑 assets/usecases
    #    三态 XML，与 APK/exe 同源），不再用四周期回测 analyze_snaps/score_pool。
    #    板块轮动（rotation_rotate）与三周期选股独立，保留不动。
    groups = {p: [] for p in DISPLAY_PERIODS}
    dag_result = _load_dag_screen(asof)
    if dag_result is None:
        # DAG 未跑/过期/降级：自动补跑一次保证候选可用（不回退四周期回测）
        print("[候选] XML DAG 结果不可用，自动补跑 usecase_screen.py …")
        if _run_python_dag(["--asof", asof]):
            dag_result = _load_dag_screen(asof)
    _dag_asof = asof
    if dag_result:
        try:
            with open(DAG_SCREEN_FILE, encoding="utf-8") as _df:
                _dag_asof = str((json.load(_df) or {}).get("asof") or asof)[:10]
        except Exception:
            _dag_asof = asof
        for p in ("短线", "中线", "长线"):
            for o in (dag_result.get(p) or []):
                sid = (o.get("code") or "").strip()
                if not sid:
                    continue
                ent = cache.get(sid, {}) or {}
                ex = o.get("extra") or {}
                groups[p].append({
                    "secid": sid,
                    "name": o.get("name") or ent.get("name") or sid,
                    "industry": industry.get(sid[2:], "其他"),
                    "board": board_of(sid[2:]),
                    "pass": ex.get("pass", 1), "total": ex.get("total", 1),
                    # 2026-12-19：ratio 统一 0~1（原直接塞 score 导致 102.94 口径异常）；原始分另存 score。
                    "ratio": norm_ratio(o.get("score", 0)),
                    "score": round(float(o.get("score", 0) or 0), 4),
                    "ambush": False, "flash": "", "signal_period": _PERIOD_KEY.get(p, p),
                    # 2026-11-26：WBO主战场特殊标记（区分旧dag+round）
                    "wbo_flag": ex.get("main_flag") or ex.get("wbo_scheme") or "",
                    "src_label": ("WBO主战场" if (ex.get("main_flag") or ex.get("wbo_scheme"))
                                  else "dag+round"),
                    "分段/来源": ("WBO主战场·" + str(ex.get("main_scheme") or "").upper()
                               if (ex.get("main_flag") or ex.get("wbo_scheme")) else "dag+round"),
                })
            groups[p].sort(key=lambda r: r["ratio"], reverse=True)
            groups[p] = groups[p][:GROUP_SIZE]
    else:
        print("[候选] ⚠️ XML DAG 仍不可用，三周期候选为空（检查 usecase_screen.py / 行情库）")

    # ③ 基本面闸门（2026-10-25 接入生产，动态 regime 阈值）：剔小票 / 龙头加权 / 利润正增加权。
    #    2026-11-12：传 cache 让闸门自己判大盘缩量 → 切「低市值优先」档。
    #    必须在 prepared 之前执行，让三周期与并集同步生效；抓不到市值时自动跳过。
    try:
        groups, _fg_note = apply_fund_gate(groups, trend, industry, cache)
        if _fg_note:
            print("[基本面闸门] %s" % _fg_note)
    except Exception as _e:  # noqa: BLE001
        print("[基本面闸门] 跳过：%s" % _e)

    # ③a 缩量低市值 + 超跌反包涨停信号源（2026-11-12 用户口径：资金缩量优先低市值）
    #    正常量能整组不启用；开关 SHRINK_SMALLCAP=on(默认)/report/off。
    try:
        from screen.shrink_smallcap import merge_into as _shrink_merge
        groups, _sk_note = _shrink_merge(groups, cache)
        if _sk_note:
            print("[缩量低市值] %s" % _sk_note)
    except Exception as _e:  # noqa: BLE001
        print("[缩量低市值] 跳过：%s" % _e)

    # ③b 冷门板块排除（2026-11-09 用户需求 #1）：短线订单剔除房地产/银行/公用事业等无题材防御板块
    #    （保利发展 11-06 被选入短线：纯技术多头分，但板块无题材、PE 高 → 占坑不涨）
    try:
        groups, _cs_note = apply_cold_sector_gate(groups)
        if _cs_note:
            print("[冷门板块闸门] %s" % _cs_note)
    except Exception as _e:  # noqa: BLE001
        print("[冷门板块闸门] 跳过：%s" % _e)

    # 2026-12-31：备选池埋伏结果注入四周期选股（可一键切换输入源；按五年 A/B 实证）
    try:
        from resonance import ambush_usecase_filter as _AUF
        groups, _auf_note = _AUF.apply(groups)
        if _auf_note:
            print("[备选池埋伏注入] %s" % _auf_note)
    except Exception as _e:  # noqa: BLE001
        print("[备选池埋伏注入] 跳过：%s" % _e)

    # 2026-12-31：分板块基本面质量软加权（主板PE≤50/创业≤80/科创≤150，均不亏损）
    try:
        from resonance import board_quality_usecase as _BQU
        groups, _bq_note = _BQU.apply(groups)
        if _bq_note:
            print("[分板块质量] %s" % _bq_note)
    except Exception as _e:  # noqa: BLE001
        print("[分板块质量] 跳过：%s" % _e)

    # 2026-12-31：四周期统一指标硬闸（KDJ K下穿D / MACD刚变绿）+ OBV&BOLL 软加分
    try:
        from signals import indicator_gate_usecase as _IGU
        groups, _ig_note = _IGU.apply(groups, cache)
        if _ig_note:
            print("[指标闸] %s" % _ig_note)
    except Exception as _e:  # noqa: BLE001
        print("[指标闸] 跳过：%s" % _e)

    # 2027-01-01：高息周期股 S 级低位候选（PB10年低分位+经营现金流覆盖分红+周期非顶部，剔除频繁定增）
    try:
        from dividend import cyclical_low_position as _CLP
        _CLP.run()
    except Exception as _e:  # noqa: BLE001
        print("[低位S级] 跳过：%s" % _e)

    # 2026-12-31：多源并集/输入（高息→中长线、ETF→基金，均经指标闸；短线固定 WBO+信号共振+公共pipeline）
    try:
        from resonance import multi_source_usecase as _MSU
        groups, _ms_note = _MSU.apply(groups, cache)
        if _ms_note:
            print("[多源输入] %s" % _ms_note)
    except Exception as _e:  # noqa: BLE001
        print("[多源输入] 跳过：%s" % _e)

    # 2026-11-19 用户最终口径：APK 没有板块轮动/预备队候选组（龙头/行业/概念页东财直连，
    # 选股走 common+三周期+基金+首板+缩量）。PC 的 prepared/rotation 全部删除，
    # 字段保留空数组仅为兼容下游读取（所有 `or []` 自动跳过，零崩溃）。
    prepared = []
    rotation = []
    advice = {
        "BULLISH": "大盘多头排列，可积极操作，优先强势板块龙头回踩买点",
        "BEARISH": "大盘弱势，防守为主，只做高确定性买点，控制仓位",
        "OSCILLATION": "震荡市，结构性行情，聚焦板块轮动，快进快出",
        "NO_DATA": "数据不足，等待行情库更新",
    }[trend]
    # 涨停标注：候选当日收盘涨停（无法买入）→ limit_up=True，供推送标注并置后展示
    try:
        for _grp in list(groups.values()):
            for _x in _grp:
                _sid = _x.get("secid") or ""
                _ent = cache.get(_sid) or {}
                _x["limit_up"] = limit_up_flag(
                    _ent.get("snaps"), _sid, _ent.get("name") or "", asof)
    except Exception:
        pass
    data = {
        "schema": 2,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "asof": _dag_asof,
        "market_state": trend,
        "advice": advice,
        "groups": groups,
        "prepared": prepared,
        "hot_sectors": hot_sectors(cache, industry, asof),
        "rotation": rotation,
        "pool_total": len(cache),
    }
    # ③ 市场上下文融合（2026-11-19：删除 PC 板块轮动加权，APK 本地 StrategyMarketContext
    #    predictTomorrow 已做同款板块打分；resonance_for 无 rot_sectors 时自动降级为中性）
    if ctx is not None:
        data = decorate_with_ctx(data, ctx)
    data["market_context"] = summarize_context(ctx)
    data["positions"] = assess_positions(ctx, cache, data)
    data["portfolio"] = assess_portfolio(data["positions"])
    data = _attach_tech(data, cache)
    data = _quality_gate(data, cache)
    # 2026-11-19：板块轮动+预备队已全删（APK 无此概念），_prefiltered_merge 不再调用。
    # 短线竞争的输入 = XML DAG 三周期 + APK本机板块/概念靠前票的共振趋势过滤（APK侧完成）。
    # 2026-10-28：执行层 gap 闸门（仅 09:25–09:45 生效；EOD 轮次自动跳过）
    try:
        data = apply_auction_gate(data, cache)
        _ag = data.get("auction_gate") or {}
        if _ag.get("blocked"):
            print("[auction_gate] 剔除追高开 %d 只：%s"
                  % (len(_ag["blocked"]),
                     "、".join("%s(%+.1f%%)" % ((b.get("name") or b.get("secid")), b.get("gap") or 0)
                               for b in _ag["blocked"])))
    except Exception as _e:  # noqa: BLE001
        print("[auction_gate] 跳过：%s" % _e)
    # 2026-11-05：9:25~9:45 窗口内把竞价直达并入短线订单（非窗口零影响）
    try:
        data = apply_auction_direct(data, cache)
    except Exception as _e:  # noqa: BLE001
        print("[auction_direct] 跳过：%s" % _e)
    # 2026-11-10：首板三闸「二次启动」信号源（手册 §58.4/§58.5）
    #   开关 FIRST_LIMIT_GATE=report(默认，只记录命中不改池) / on(并入短线建仓) / off。
    #   T-1 两闸 = gap∈[6,20]交易日 + 滚动60日连板率<10%；9:25 溢价闸只在竞价窗口生效。
    try:
        from first_limit.first_limit_gate import apply_first_limit
        data = apply_first_limit(data, cache)
        _fl = data.get("first_limit_gate") or {}
        print("[first_limit_gate] mode=%s 冷期=%s(%.1f%% n=%s) 命中=%s 并入=%s%s"
              % (_fl.get("mode"), _fl.get("cold"),
                 round((_fl.get("thermo_rate") or 0) * 100, 1), _fl.get("thermo_n"),
                 _fl.get("final_hits"), _fl.get("added", 0),
                 ("（" + str(_fl.get("skipped")) + "）") if _fl.get("skipped") else ""))
    except Exception as _e:  # noqa: BLE001
        print("[first_limit_gate] 跳过：%s" % _e)
    return data


def _gate_weak(it, cache):
    """形态质量闸门判定：SAR 绿 + 现价跌破 MA5 + 5日动量为负 → 明确走弱（阴跌/均线粘合向下）。
    2026-09-08 用户反馈华能水电等『绿线+粘合向下』仍进中长线候选，加此闸门拦截。"""
    if not it or not it.get("secid"):
        return False
    try:
        snaps = _find_cache_snaps(cache, it["secid"])
        closes = [float(x["close"]) for x in snaps if x.get("close")]
        if len(closes) < 35:
            return False
        ma5 = sum(closes[-5:]) / 5.0
        chg5 = (closes[-1] / closes[-6] - 1) * 100.0 if len(closes) > 6 else 0.0
        if closes[-1] >= ma5 or chg5 >= 0:
            return False
        sar = ((_tech_analyze(snaps) if _TECHS_OK else {}).get("sar") or {})
        return sar.get("dir") == "DOWN"
    except Exception:  # noqa: BLE001
        return False


def _quality_gate(data, cache):
    """候选形态质量闸门：剔除明确走弱票（仅作用于展示/上传的 groups/prepared，
    不动评分模型与 XML DAG）。剔除的票名记入日志，便于核对。"""
    removed = []
    for p, items in list((data.get("groups") or {}).items()):
        keep = []
        for it in items:
            if _gate_weak(it, cache):
                removed.append("%s/%s" % (p, it.get("name") or it.get("secid")))
            else:
                keep.append(it)
        data["groups"][p] = keep
    pre_keep = []
    for it in (data.get("prepared") or []):
        if _gate_weak(it, cache):
            removed.append("预备队/%s" % (it.get("name") or it.get("secid")))
        else:
            pre_keep.append(it)
    data["prepared"] = pre_keep
    if removed:
        print("[质量闸门] 剔除 %d 只走弱候选: %s"
              % (len(removed), "、".join(removed[:12])))
    return data


def _find_cache_snaps(cache, key):
    """候选 secid / 实仓 6 位 code → 日线 snaps；key 带/不带市场前缀均可。"""
    if not cache or not key:
        return []
    if key in cache:
        return (cache.get(key) or {}).get("snaps") or []
    for pref in ("sh", "sz", "bj"):
        if (pref + key) in cache:
            return (cache.get(pref + key) or {}).get("snaps") or []
    return []


def _attach_tech(data, cache):
    """候选(groups/prepared)附技术指标单行摘要；实仓附 SAR 刚转绿预警。
    数据不足或指标模块缺失时静默跳过，不影响主流程。"""
    if not _TECHS_OK:
        return data

    def tech_of(secid):
        snaps = _find_cache_snaps(cache, secid)
        if len(snaps) < 30:
            return ""
        try:
            parts = _tech_rich(snaps)
            if not parts:
                return ""
            q = []
            if _QUOTE_OK:
                s0 = snaps[-1]
                tn = s0.get("turnover") if s0 and isinstance(s0, dict) else None
                for t in _tech_quote(turnover=tn, volume_ratio=_tech_vr(snaps)):
                    # 只留紧凑档位（"换手2.1%"），去冗长点评尾巴
                    q.append(t.split("·")[0])
            if q:
                parts = parts.split()
                if len(parts) > 5:
                    parts = parts[:5]
                return " ".join(parts + q)
            return parts
        except Exception:
            return ""

    for items in (data.get("groups") or {}).values():
        for it in items:
            if it.get("secid") and not it.get("tech"):
                it["tech"] = tech_of(it["secid"])
    for it in (data.get("prepared") or []):
        if it.get("secid") and not it.get("tech"):
            it["tech"] = tech_of(it["secid"])
    for p in (data.get("positions") or []):
        if p.get("secid"):
            snaps = _find_cache_snaps(cache, p["secid"])
        elif p.get("code"):
            snaps = _find_cache_snaps(cache, p["code"])
        else:
            continue
        if len(snaps) < 30:
            continue
        al = _tech_sar_alert(snaps)
        if al:
            p["sar_warn"] = al["days"]
        if not p.get("tech"):
            try:
                tag = " ".join(_tech_tag(_tech_analyze(snaps)).split()[:4])
                if tag:
                    p["tech"] = tag
            except Exception:
                pass
    # XML DAG 主线命中票也补技术标签（DAG json code 带 sh/sz 前缀）
    dag_tech = {}
    try:
        with open(DAG_SCREEN_FILE, encoding="utf-8") as f:
            _dag = json.load(f)
        for items in (_dag.get("result") or {}).values():
            for it in items:
                raw = (it.get("code") or "").strip()
                if raw and raw not in dag_tech:
                    dag_tech[raw] = tech_of(raw)
    except (OSError, ValueError):
        pass
    data["dag_tech"] = dag_tech
    return data


def candidate_secids(data):
    out = set()
    for items in data.get("groups", {}).values():
        for it in items:
            out.add(it["secid"])
    for it in data.get("prepared", []):
        out.add(it["secid"])
    return out


# ── 3. 微信通知 ────────────────────────────────────────────────────────
def load_notify_cfg():
    # 2026-09-14 密钥迁移：notify 段改存 AutoQuant/cloud_config.json（AES-GCM 加密入库），
    # 统一入口 = push_channel.load_notify_cfg()（支持从 .enc 内存解密）
    return push_channel.load_notify_cfg()


def _buy_point_banner(asof=None):
    """通知统一标注当日三类买点（恐慌性/左侧共振/右侧确认）；无买点返回空串不打扰。"""
    try:
        from market import buy_point_signal as BPS
        ok, st = BPS.gate_ok(asof=asof)
        if ok:
            return "🟢 当日三类买点：%s（%s）→ 短线打底仓" % (
                st.get("label") or "三类买点", st.get("date") or "")
    except Exception:  # noqa: BLE001
        pass
    return ""


def send_wechat(new_data, old_data, cfg):
    """推送新买入点。支持 pushplus(优先) / serverchan。返回是否已发送。"""
    added = {}
    for period, items in new_data["groups"].items():
        for it in items:
            if it["secid"] not in old_data:
                added.setdefault(period, []).append(it)
    # 2026-11-18 用户Q1：预备队已并入短线竞争，不再单独推送
    if not added:
        return False
    lines = []
    for period, items in added.items():
        head = "🟢 %s" % period
        body = []
        for it in items[:6]:
            body.append("%s %s(%s) %s" % (it["name"], it["board"], it["secid"][2:], it["industry"]))
        lines.append(head + "\n" + "\n".join("  " + b for b in body))
    _bp = _buy_point_banner(new_data.get("asof"))
    title = "📈 新买入点 %s 共%d只%s" % (
        new_data["asof"], sum(len(v) for v in added.values()), (" · " + _bp) if _bp else "")
    content = ("大盘:%s | 池:%d只\n%s\n" % (new_data["market_state"], new_data["pool_total"], _bp)
               + "\n".join(lines))
    # 2026-11-19：板块轮动文案段已删（APK 板块页东财直连，不消费 PC 轮动分析）
    return _push_wechat(title, content, cfg)


def _push_wechat(title, content, cfg, email_fallback=True):
    """2026-11-24：email_fallback=False 时禁止 push_channel.push 内部回落邮箱
    （避免与专门的 _email_index_charts 邮件重复发两封）。"""
    """推送微信。渠道顺序：企业微信机器人(wecom_key) > pushplus > serverchan。

    统一实现见 push_channel.py：企微机器人为本机 POST 直推（零审核，
    不依赖第三方公众号）；pushplus/serverchan 仅作未配 wecom 时的兜底。

    2026-09-11：所有文本推送统一写入 market_data.db `push_record` 账本
    （slot 按当前盘段，kind=text），满足「推送的股票/资讯存储到数据库」。
    """
    err = ""
    ok = False
    try:
        # 2026-10-22：relay=False 关闭 COS→APK 中继箱写入（选股轮每 5 分钟跑，避免刷 COS）
        ok = push_channel.push(title, content, cfg, relay=False, email_fallback=email_fallback)
    except Exception as e:  # noqa: BLE001
        err = "%s: %s" % (type(e).__name__, e)
        raise
    finally:
        try:
            from market import market_db as mdb 
            conn = mdb.get_conn()
            try:
                mdb.save_push_record(conn, slot=_slot_of() or "", kind="text",
                                     title=title, ok=ok, err=err, content=content)
            finally:
                conn.close()
        except Exception:  # noqa: BLE001
            pass
    return ok


# ── 4. COS 上传 ────────────────────────────────────────────────────────
SECTOR_FLOW_KEY = "stockanalysis/quant/sector_flow_daily.json"


def _cos_put_json(cfg, key, obj):
    body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    uri = "/" + key.lstrip("/")
    status, headers, resp = cos_utils.request(
        cfg["secret_id"], cfg["secret_key"], cfg["bucket"], cfg["region"],
        "put", uri, http_headers={"content-type": "application/json",
                                  "content-length": str(len(body))},
        body=body, timeout=30)
    ok = 200 <= status < 300
    print("COS 上传 %s -> %s (%d, %dB)" % ("成功" if ok else "失败", uri, status, len(body)))
    if not ok:
        print("  resp:", resp.decode("utf-8", "replace")[:300])
    return ok


def upload_candidates(data=None, candidates_key=None):
    """2026-11-09 用户需求⑥：独立 candidates.json 通道已下线（APK 端下载/对话框/消费全部删除，
    PC 主算候选统一走 push_latest.json）。本函数仅保留板块资金流时序上传（原副作用）。"""
    cfg = cos_utils.load_cloud_config()
    if not cos_utils.configured(cfg):
        print("跳过上传：cloud_sync 未配置（bucket/secret_id/secret_key）")
        return False
    # 2026-09-27 顺带固化「板块资金流」时序：与候选同步上传，APK cloud_sync 一并拉取
    upload_sector_flow(cfg)
    return True


def upload_sector_flow(cfg=None):
    """上传 data/sector_flow_daily.json（板块资金流纵向时序）到 COS，供 APK cloud_sync 拉取。"""
    cfg = cfg or cos_utils.load_cloud_config()
    if not cos_utils.configured(cfg):
        return False
    here = os.path.dirname(os.path.abspath(__file__))
    fp = os.path.join(os.path.dirname(here), "data", "sector_flow_daily.json")
    if not os.path.exists(fp):
        print("跳过板块资金流上传：%s 不存在（守护尚未固化）" % fp)
        return False
    try:
        with open(fp, "r", encoding="utf-8") as f:
            obj = json.load(f)
    except Exception as e:
        print("板块资金流读取失败：%s" % e)
        return False
    return _cos_put_json(cfg, SECTOR_FLOW_KEY, obj)


# ── 4.5 交易时间与定时推送 ─────────────────────────────────────────────
def in_trading_time(now=None):
    """是否处于 A 股交易时段(工作日 9:30-11:30, 13:00-15:00)。"""
    now = now or datetime.datetime.now()
    if now.weekday() >= 5:
        return False
    hm = now.hour * 60 + now.minute
    return (9 * 60 + 30) <= hm <= (11 * 60 + 30) or (13 * 60) <= hm <= (15 * 60)


def next_trading_start(now=None):
    """下一个交易时段开始时间：当天 09:30（开盘前）/ 13:00（午休）或次一工作日 9:30。"""
    now = now or datetime.datetime.now()
    if now.weekday() < 5:
        hm = now.hour * 60 + now.minute
        if hm < 9 * 60 + 30:
            return now.replace(hour=9, minute=30, second=0, microsecond=0)
        if hm < 13 * 60:
            return now.replace(hour=13, minute=0, second=0, microsecond=0)
    d = now.date()
    while True:
        d += datetime.timedelta(days=1)
        if d.weekday() < 5:
            return datetime.datetime.combine(d, datetime.time(9, 30))


def send_wechat_timed(data, cfg):
    """定时(每30分钟)概览推送：大盘 + 各周期候选 + 板块轮动，无论有无新信号都发。"""
    lines = []
    # 2026-11-18 用户Q1：板块轮动组已删除，概览只遍历三周期
    for period in DISPLAY_PERIODS:
        items = (data.get("groups") or {}).get(period, [])
        if not items:
            continue
        head = "🟢 %s (%d只)" % (period, len(items))
        body = ["  %s%s %s(%s) %s" % ("⚡" if it.get("flash") else "", it["name"],
                                      it.get("board", ""), it["secid"][2:],
                                      it.get("industry", ""))
                for it in items[:5]]
        lines.append(head + "\n" + "\n".join(body))
    # 2026-11-19：板块轮动文案段已删
    _bp = _buy_point_banner(data.get("asof"))
    title = "⏰ 定时选股 %s %s%s" % (
        data.get("asof", ""),
        datetime.datetime.now().strftime("%H:%M"),
        (" · " + _bp) if _bp else "")
    content = ("大盘:%s | 池:%d只\n%s\n" % (data["market_state"], data["pool_total"], _bp)
               + "\n".join(lines))
    return _push_wechat(title, content, cfg)


def _load_digest():
    try:
        with open(DIGEST_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) and d.get("date") else {"date": "", "secids": [], "sectors": {}}
    except (OSError, ValueError):
        return {"date": "", "secids": [], "sectors": {}}


def _save_digest(d):
    try:
        with open(DIGEST_FILE, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
    except OSError:
        pass


def send_wechat_daily(data, cfg, old_secids=None):
    """每日守护推送：同一交易日相同信息只推送一次，候选 + 板块异动合并一条发送。

    增量规则：
      - 候选：仅上次(last_publish)没有、且当日尚未推送过的 secid
      - 板块异动：板块动量较当日上次推送变化显著(+2pct)或新进轮动 TOP 的板块
    若当日无新信息则不重复推送（返回 False）。
    """
    asof = data.get("asof", "")
    digest = _load_digest()
    if digest.get("date") != asof:   # 新交易日重置
        digest = {"date": asof, "secids": [], "sectors": {}, "sent": False}
    old_secids = old_secids or set()
    sent_secids = set(digest.get("secids") or [])
    # ① 新买入点（候选组 + 预备队，排除已推送）
    new_cands = {}
    for period, items in (data.get("groups") or {}).items():
        for it in items:
            sid = it["secid"]
            if sid in old_secids or sid in sent_secids:
                continue
            new_cands.setdefault(period, []).append(it)
    # 2026-11-19：预备队分组已删（APK 无此概念）
    # ② 板块异动：新进轮动 TOP 或动量较上次 +2pct
    new_sec = []
    prev_sec = digest.get("sectors") or {}
    for r in (data.get("rotation") or [])[:8]:
        ind = r.get("industry")
        if not ind:
            continue
        mom = r.get("sec_mom") or 0
        if ind not in prev_sec or mom - (prev_sec.get(ind) or 0) >= 2.0:
            new_sec.append(r)
    # 大盘状态骤变(如 BULLISH→BEARISH)也算一次异动
    state_now = data.get("market_state", "")
    state_chg = digest.get("state", "") and digest["state"] != state_now
    if not new_cands and not new_sec and not state_chg:
        return False
    lines = []
    for period, items in new_cands.items():
        head = "🟢 %s" % period
        body = []
        for it in items[:8]:
            body.append("%s %s(%s) %s" % (it["name"], it.get("board", ""),
                                          it["secid"][2:], it.get("industry", "")))
        lines.append(head + "\n" + "\n".join("  " + b for b in body))
    if state_chg:
        lines.append("⚠️ 大盘状态: %s → %s" % (digest.get("state", ""), state_now))
    if new_sec:
        rot_lines = ["\n🎡 板块异动:"]
        for r in new_sec[:5]:
            tag = "[催化剂]" if r.get("catalyst_reason") else ""
            names = " ".join(l["name"] for l in (r.get("leaders") or [])[:2])
            rot_lines.append("  %s %s %+.1f%% %s\n    %s" % (
                r["industry"], tag, r["sec_mom"], r.get("catalyst_reason") or "", names))
        lines.append("\n".join(rot_lines))
    title = "📈 板块异动+新买点 %s" % asof
    content = ("大盘:%s | 池:%d只\n" % (state_now, data.get("pool_total", 0))
               + "\n".join(lines))
    ok = _push_wechat(title, content, cfg)
    if ok:
        digest["state"] = state_now
        digest["secids"] = sorted(set(digest.get("secids") or []) | {
            it["secid"] for v in new_cands.values() for it in v})
        for r in new_sec:
            digest["sectors"][r["industry"]] = r.get("sec_mom") or 0
        _save_digest(digest)
    return ok


def _reso_tag(it):
    """候选条目的共振一行摘要（资金/轮动/热度），无则空串。"""
    reso = it.get("reso") or {}
    tags = reso.get("tags") or []
    return " · ".join(tags[:2]) if tags else ""


def _fmt_cand(it):
    ratio = it.get("ratio")
    r = ("%.0f%%" % (ratio * 100)) if ratio is not None else ""
    tag = _reso_tag(it)
    body = "%s %s(%s) %s" % (it.get("name", ""), it.get("board", ""),
                             it["secid"][2:], r)
    return body + ("  [%s]" % tag if tag else "")


def _round_legacy(data, ctx, cfg, old_secids=None):
    """[legacy 2026-09-05] 旧版整轮概览（CodeBuddy 首段 + DAG/exe 尾段），已由新版 send_wechat_round 取代，保留回滚。"""
    old_secids = old_secids or set()
    lines = []
    # 2026-09-05 主次对齐：XML DAG(下方 🤖 段)为选股主线；CodeBuddy 引擎候选仅作对照参考。
    # 参考引擎明细截断，避免再出现"一大串非主线候选"刷屏。
    # ① CodeBuddy 引擎候选（对照参考，非主线）
    groups = data.get("groups") or {}
    # 资金流出候选单独归组（2026-09-04 用户决策：不硬排除，但不再混在正常候选里）
    flow_out = {}
    # 2026-11-18 用户Q1：板块轮动组已删除
    for period in DISPLAY_PERIODS:
        items = groups.get(period) or []
        if not items:
            continue
        # 2026-11-19：只剩三周期，板块轮动分支已删
        keep, drop = [], []
        for it in items:
            tags = (it.get("reso") or {}).get("tags") or []
            if any(str(t).startswith("资金流出") for t in tags):
                drop.append(it)
            else:
                keep.append(it)
        if drop:
            flow_out.setdefault(period, drop)
        items = keep
        if not items:
            continue
        show = items[:5]   # 每周期展示 5（与买入上限对齐）
        head = "🟢 %s" % period
        body = []
        for it in show:
            mark = "🆕" if it["secid"] not in old_secids else ""
            body.append("  %s %s%s" % (
                mark, "⚡" if it.get("flash") else "", _fmt_cand(it)))
        if len(items) > len(show):
            body.append("  …另 %d 只" % (len(items) - len(show)))
        lines.append(head + ("(%d)" % len(items)) + "\n" + "\n".join(body))
    if flow_out:
        fo_total = sum(len(v) for v in flow_out.values())
        fo_lines = []
        for period, items in flow_out.items():
            for it in items:
                # _fmt_cand 已带前 2 个共振标签(通常含"资金流出")；若被其他标签挤出则补注
                shown = _reso_tag(it)
                tag_note = next(
                    (str(t) for t in (it.get("reso") or {}).get("tags") or []
                     if str(t).startswith("资金流出")), "")
                extra = "" if ("资金流出" in shown) else (
                    "  [%s]" % tag_note if tag_note else "")
                fo_lines.append("  %s %s%s" % (period, _fmt_cand(it), extra))
        lines.append("💸 板块资金流出(%d只): 技术/基本面在池但当日资金净流出，非推荐、谨慎不追\n%s" % (
            fo_total, "\n".join(fo_lines)))
    # ①b XML DAG 当日选股（AutoQuant dag_screen_latest.json = exe/APK 共用 XML 引擎）
    # 2026-12-08 用户口径「我们现在用 QMT，请用实时数据」：盘中优先读**今日实时快照**结果
    # （dag_screen_lunch.json，asof=今日，由 usecase_screen --snapshot 用 QMT/腾讯实时价叠当日K），
    # 快照不可用/不新鲜才回落 T-1 定格 latest。
    dag = None
    _dag_src = "latest"
    try:
        with open(DAG_SCREEN_FILE, encoding="utf-8") as f:
            dag = json.load(f)
    except (OSError, ValueError):
        dag = None
    try:
        if in_trading_time():
            _lk = os.path.getmtime(DAG_LUNCH_FILE)
            with open(DAG_LUNCH_FILE, encoding="utf-8") as f:
                _lunch = json.load(f)
            if (_lunch.get("result")
                    and str(_lunch.get("asof") or "") == datetime.date.today().isoformat()
                    and (time.time() - _lk) <= 30 * 60):
                dag = _lunch
                _dag_src = "snapshot"
    except (OSError, ValueError):
        pass
    if dag and (dag.get("result") or {}):
        # ── 2026-09-13 强化：归档降级管线 + 老化告警 ──
        # 事故复盘：09-12 12:05 的 dag_screen_latest.json（n_direction/n_base_guard
        # 未实现透传）被当 9.11 盘后推送；consumers 此前对归档是否"残缺/过期"无感。
        _miss = dag.get("bypass_missing") or []
        if dag.get("degraded") and _miss:
            lines.append("⚠️ 降级管线: 本次 DAG 缺 %d 个未实现节点(%s)，结果可能与设计不符，谨慎采纳" %
                         (len(_miss), "、".join(_miss[:6]) + ("…" if len(_miss) > 6 else "")))
        _eng = _dag_engine_stale(dag)
        if _eng:
            lines.append("⚠️ 引擎已更新: 归档指纹 %s ≠ 现引擎 %s（归档为旧版本产出，"
                         "结果不可直接采纳，请重跑 DAG）" % _eng)
        _built = dag.get("built_at")
        if _built:
            try:
                _age = (datetime.datetime.now() - datetime.datetime.strptime(
                    _built, "%Y-%m-%d %H:%M:%S")).total_seconds()
                if _age > 7200:
                    lines.append("⚠️ 归档老化: built_at=%s cache_last=%s（>2h 未重跑）" %
                                 (_built, dag.get("cache_last", "")))
            except Exception:
                pass
        dag_lines = []
        dag_all = set()
        for period, items in (dag.get("result") or {}).items():
            names = [it.get("name", "") for it in items if it.get("name")]
            if not names:
                continue
            disp, flash = fold_period(period)
            dag_lines.append("  %s%s(%d): %s" % ("⚡" if flash else "", disp,
                                                 len(names), ", ".join(names)))
            for it in items:
                code = (it.get("code") or "").strip()
                if code:
                    dag_all.add(secid_of(code))
        both = sorted(dag_all & candidate_secids(data))
        dag_asof = dag.get("asof") or ""
        stale = " (asof %s)" % dag_asof if (_dag_src != "snapshot"
                                            and dag_asof != data.get("asof", "")) else ""
        _kind = "（今日实时快照·QMT/实时价）" if _dag_src == "snapshot" else ""
        lines.append("⭐ 主线·XML DAG 当日选股%s%s:" % (_kind, " " + stale if stale else "")
                     + "\n" + "\n".join(dag_lines or ["  (空)"]))
        if both:
            names = ", ".join(_find_name(data, sid) for sid in both[:5])
            lines.append("⭐ DAG×CodeBuddy 共同命中: %s" % names)
    # ② exe 命中（screen_report_latest.json）与双端对比
    exe = ctx.get("exe") if ctx else None
    if exe and (exe.get("result") or {}):
        exe_lines = []
        exe_all = set()
        for period, items in (exe.get("result") or {}).items():
            names = [it.get("name", "") for it in items if it.get("name")]
            if not names:
                continue
            disp, flash = fold_period(period)
            exe_lines.append("  %s%s: %s" % (
                "⚡" if flash else "", disp, ", ".join(names)))
            for it in items:
                code = (it.get("code") or "").strip()
                if code:
                    exe_all.add(secid_of(code))
        both = sorted(exe_all & candidate_secids(data))
        exe_asof = exe.get("asof") or ""
        data_asof = data.get("asof", "")
        if exe_asof == data_asof:
            stale = ""
        elif exe_asof > data_asof:
            stale = " (exe 比本池新 asof %s)" % exe_asof
        else:
            stale = " (exe 未同步当前 asof=%s，请在 exe 端运行选股)" % exe_asof
        lines.append("🔷 exe 命中%s:" % stale + "\n" + "\n".join(exe_lines or ["  (空)"]))
        if both:
            names = ", ".join(_find_name(data, sid) for sid in both[:5])
            lines.append("⭐ 双端共同命中: %s" % names)
        elif exe_all:
            lines.append("ℹ️ exe 本轮无与 CodeBuddy 重合的命中")
    # ③ 组合纪律（机构化一期：单票仓位上限/集中度上限/整体止损；仅触发时提示）
    pf = data.get("portfolio") or {}
    if pf and pf.get("alerts"):
        lines.append("⚠️ 组合纪律(持仓%d只 整体%+.1f%%):" % (
            pf["n"], pf["pnl_pct"]) + "\n" + "\n".join("  " + a for a in pf["alerts"]))
    # ③b 实仓建议
    pos_advice = data.get("positions") or []
    verdicts = {"止损警戒": "🔴", "减仓警戒": "🟠", "减仓应对": "🟠", "加仓候选": "🟢",
                "持有": "🟡", "持有观察": "⚪", "数据不足": "⚪"}
    if pos_advice:
        pl = []
        for p in pos_advice[:6]:
            pnl = ("%+.1f%%" % p["pnl_pct"]) if p["pnl_pct"] is not None else "-"
            pl.append("  %s %s %s(%s) 盈亏%s" % (
                verdicts.get(p["verdict"], "⚪"), p["verdict"], p["name"],
                p["code"], pnl))
        lines.append("💼 实仓建议(%d笔):" % len(pos_advice) + "\n" + "\n".join(pl))
    # ④ 板块资金流 + ETF 资金走向异动（流入/流出 TOP）
    flow_top = (ctx or {}).get("flow_rank") or []
    pos_flow = [r for r in flow_top if r.get("main_yi", 0) > 0][:3]
    neg_flow = [r for r in reversed(flow_top) if r.get("main_yi", 0) < 0][:3]
    if pos_flow or neg_flow:
        parts = []
        if pos_flow:
            parts.append("流入 " + " ".join("%s%+.1f亿" % (r["name"], r["main_yi"])
                                            for r in pos_flow))
        if neg_flow:
            parts.append("流出 " + " ".join("%s%.1f亿" % (r["name"], r["main_yi"])
                                            for r in neg_flow))
        lines.append("💸 板块资金流: " + " | ".join(parts))
    etf_top = sorted((ctx or {}).get("etf_flow") or [],
                     key=lambda e: float(e.get("in_yi") or 0), reverse=True)
    etf_total = sum(float(e.get("in_yi") or 0) for e in etf_top)
    etf_in = [e for e in etf_top if float(e.get("in_yi") or 0) > 0][:4]
    etf_out = [e for e in reversed(etf_top) if float(e.get("in_yi") or 0) < 0][:2]
    etf_parts = []
    if etf_in:
        etf_parts.append("入 " + " ".join(
            "%s%+.1f亿" % (e.get("name"), e.get("in_yi")) for e in etf_in))
    if etf_out:
        etf_parts.append("出 " + " ".join(
            "%s%.1f亿" % (e.get("name"), e.get("in_yi")) for e in etf_out))
    if etf_parts and etf_total < -1.0:
        lines.append("⚠️ ETF资金净流出%.1f亿: " % etf_total + " | ".join(etf_parts))
    elif etf_parts:
        lines.append("📈 ETF资金流向: " + " | ".join(etf_parts))
    # 大盘 + 滚动热度提示
    hot_note = ""
    mc = data.get("market_context") or {}
    if mc.get("hot_stale") and mc.get("trading"):
        hot_note = " | 日榜date=%s(盘中陈旧)" % (mc.get("hot_date") or "?")
    title = "⏰ 盘中选股 %s %s" % (
        datetime.datetime.now().strftime("%H:%M"), data.get("asof", ""))
    content = ("大盘:%s | 池:%d只%s\n" % (
        data.get("market_state", ""), data.get("pool_total", 0), hot_note)
        + "\n".join(lines))
    return _push_wechat(title, content, cfg)


def _find_name(data, secid, extra_names=None):
    """secid → 「名称+代码」；名称缺失时依次回退 传入名表 / 全池缓存名。

    2026-09-11：收盘/午间总结的「多轮入选」是全天累计命中，命中 secid 到结算时
    往往已不在当轮 data(prepared/groups) 内；此前直接返回裸 secid → 用户看到
    「预备队只有代码没名称」。现由调用方传入 extra_names（rhythm.hit_name 累计名
    ＋全池缓存名）兜底，只在彻底查不到时才退化。
    """
    for items in (data.get("groups") or {}).values():
        for it in items:
            if it.get("secid") == secid and it.get("name"):
                return "%s%s" % (it.get("name"), secid[2:])
    for it in data.get("prepared") or []:
        if it.get("secid") == secid and it.get("name"):
            return "%s%s" % (it.get("name"), secid[2:])
    nm = (extra_names or {}).get(secid)
    if nm:
        return "%s%s" % (nm, secid[2:])
    return secid[2:] or secid


def _name_index(cache, extra=None):
    """全池缓存名 + 累计命中名 → {secid: 名称}（供 _find_name 兜底，一次构建复用）。"""
    idx = {}
    for sid, ent in (cache or {}).items():
        nm = (ent or {}).get("name")
        if nm:
            idx[sid] = nm
    for sid, nm in (extra or {}).items():
        if nm and not idx.get(sid):
            idx[sid] = nm
    return idx


# ── 5. 主流程 ──────────────────────────────────────────────────────────
def _find_item_by_secid(data, secid):
    for items in (data.get("groups") or {}).values():
        for it in items:
            if it.get("secid") == secid:
                return it
    return None


# ── 统一推送表格（2026-09-12 用户确认）：五段选股 + 实仓镜像共用同一套列 ──
# 此前各段表头各行其是（主线/smalltool 12 列、ETF 全行业扫描 6 列、ETF top5 9 列），
# 无法横向对比。用户决定：把原「ETF 全行业扫描」独有的 距60日高 / 今日 / 所属ETF / 备注
# 上提为公共列，「ETF top5」的 RSI/SAR/MACD/OBV/均线粘合/换手/量比 亦为公共技术列 ——
# 所有选股结果同一套列，在同一张长图 / 同一份 CSV 里逐列对齐可直接横比。
# 2026-09-12 二次改版：曾把「趋势图谱 / 星后形态 / 趋势图」三列合并为一列「趋势形态」，
#   导致 a1~a5 为 14 列、b 实仓镜像为 16 列（多「建议 / 盈亏%」两列）→ 两段列数差 2、
#   列位整体错开、长图列宽对不齐。
# 2026-09-12 三次定稿（用户确认）：统一为 16 列 —— 形态三列恢复分列（信息不丢），
#   b 段「建议 / 盈亏%」不再单开两列，并入「备注」格 → a1~a5 与 b 完全同表头。
# 2026-09-12 四次定稿（用户确认）：再增 1 列「机构股」→ **17 列**，与 APK/exe 的
#   「技术假设(PickTechTable)」同口径；盘中选股与收盘复盘全部用这一套 UI 模板。
#   机构股取值 = A·机构加仓 / B·机构参与 / C·散户票 / —（无季报数据），
#   来源 data/inst_holdings.json（smalltools/screen/inst_holdings.py 每周 --update-pool 刷新，
#   usecase inst_holding）；口径见《机构持续加仓自动选股池.txt》与 _inst_holdings 模块。
# 2026-09-13 五次定稿（用户要求）：再增 1 列「国家队」→ **18 列**（与 APK/exe 的
#   national_flow 节点同一份资产 data/national_flow_hist.json，推送侧只读不算）。
#   国家队取值 = ▲国 06-30（国家队流入+披露日）/ ▼基 03-31（大基金流出）/ 退社 12-31（社保退出）
#   / =国·基·社（有披露但持稳）/ —（无披露记录）；最多并列 2 条，均带季报披露日。
#   用户诉求原话：「要能看到是否有国家队/大基金/机构买入或者卖出，以及买入卖出的时间点」。
# 2026-09-13 同日 v2（用户追问「它们会不会**直接买某只股票**，而不是只买 ETF？」）：
#   该列扩为**三类直接持股证据合流**（详见 _nat_cell 上方区块）：
#   告▲基 04-24（公告级：增减持/定增获配，T+1，最新最及时）/ 锁基 06-30（锁定持股=十大股东
#   可见而流通榜不可见的限售部分）/ ▲国 06-30（季报十大流通股东，原口径）/ 史▼基 25-09
#   （超 365 天窗口的公告历史，仅给时间点、不计分）。对应资产侧新增 blk/ann 两条通道。
# 列口径 = [股票名称, 代码] + 29 格 cells
#          （周期/做T 1 + 主力成本 1 + 机构股 1 + 国家队 1 + 基本面 6 + 距60日高/今日/所属ETF 3
#            + 趋势图谱/星后形态 2 + _tech_cells 10 + 趋势图 1 + 合同(亿)/市值(亿)/周期做T 3 + 备注 1）。
# 2026-09-16 用户需求：技术列从 7 扩到 10，新增 KDJ(短线择时) / BOLL(布林位置) / VOL(成交额)
# 2026-09-16 用户需求：技术列 7→10（KDJ/BOLL/VOL）后，「代码」列后再加「主力成本」列
# （_chip_dist 移动筹码分布，成交量前 30% 大成交日加权，见 _chip_cell）。
# ★ 2026-09-22 用户需求：把「机构股」「国家队」两列从**表尾**移到**「主力成本」之后、
#   「PE静」之前** —— 主力成本 + 机构/国家队 都属于「资金与筹码」，放一起更连贯。
#
# ⚠️ 改这里的顺序**必须同时改 `_unified_cells()` 的单元格拼装顺序**（它按位置对齐
#   `_TABLE_HEAD[2:]`）。好在所有下标（_I_INST/_I_NAT/_I_CON/_I_FUND0/_N_CELLS）
#   都是 `.index()` 派生的，会自动跟随，无需手工调数值。
_TABLE_HEAD = ["股票名称", "代码", "周期/做T", "主力成本", "套牢盘", "底线", "机构股", "国家队", "控盘时机", "振幅体制", "PE静", "PB", "营收%", "净利%", "ROE%", "PEG",
               "距60日高", "今日", "所属ETF",
               "趋势图谱", "星后形态", "RSI", "SAR", "MACD", "OBV",
               "KDJ", "BOLL", "均线粘合", "换手", "量比", "VOL",
               "趋势图", "合同(亿)", "市值(亿)", "备注"]
_N_CELLS = len(_TABLE_HEAD) - 2          # 29：主力成本 … 备注
_I_INST = _TABLE_HEAD.index("机构股") - 2     # cells 下标（随 _TABLE_HEAD 自动位移）
_I_NAT = _TABLE_HEAD.index("国家队") - 2
_I_CON = _TABLE_HEAD.index("合同(亿)") - 2
_I_MCAP = _TABLE_HEAD.index("市值(亿)") - 2
_I_PERIOD = _TABLE_HEAD.index("周期/做T") - 2
_I_MF = _TABLE_HEAD.index("控盘时机") - 2
#   2026-09-17 用户需求「PE/PB/营收%/净利%/ROE%/PEG 加入推送表，指标相关放靠近的列」——
#   基本面 6 列紧跟「主力成本」成组（_annotate_fundamentals 在表格导出前统一回填）：
#   PE静/PB ← 腾讯 qt.gtimg；营收%/净利%/ROE% ← 东财 RPT_LICO_FN_CPD（当日缓存）；
#   PEG = 静态PE ÷ 营收增速%（口径同 选股思路/PEG_营收增速_超跌反转.txt）。
_FUND_COLS = ("PE静", "PB", "营收%", "净利%", "ROE%", "PEG")
_I_FUND0 = _TABLE_HEAD.index(_FUND_COLS[0]) - 2   # cells 下标：基本面块首列
#   2026-09-15 用户需求「通过合同分析前景，同板块对比」，2026-09-27 按用户口径拆分：
#   合同(亿)=近90天订单类合同绝对额（亿元）、市值(亿)=总市值（亿元），均来自
#   _contract_scan.scan_detailed；周期/做T=该票被哪个周期选出 / 用户做T指示。
#   经 _annotate_contracts / _annotate_period 在表格导出前统一回填
#   （只补统一 _N_CELLS 列 rows 段，自定义 body 段不受影响）。

# ── v11b 趋势图谱列（2026-09-08）：识别「连跌x天→十字星→星后大/小阴阳」K线形态 ──
# 口径与 dip_crossstar_stat.py（十字星分歧四形态·18年市场库）完全一致：
#   十字星 = |收-开| ≤ 0.20×(高-低)；大/小K分界 = ±1.5%；星前连跌 = 日涨跌<0 的连续天数。
# 命中则「趋势图谱」填 连跌x天→十字星，「星后形态」填星后第y天走出的大/小阴阳（未走出=今日星待变盘）。
_STAR_DOJI_THR = 0.20
_STAR_BIG_THR = 1.5
_STAR_WINDOW = 7


def _snap_chg_pct(snaps, i):
    """第 i 根较前收涨跌%。缓存 snap 未必带 changePct → 自算兜底。"""
    if i <= 0:
        return 0.0
    prev = snaps[i - 1].get("close") or 0.0
    cur = snaps[i].get("close") or 0.0
    return (cur / prev - 1.0) * 100.0 if prev else 0.0


def _snap_chg(snaps, i):
    c = snaps[i].get("changePct")
    if c is None:
        c = _snap_chg_pct(snaps, i)
    try:
        return float(c)
    except (TypeError, ValueError):
        return _snap_chg_pct(snaps, i)


def _is_doji_snap(s):
    hi, lo = s.get("high"), s.get("low")
    if not hi or not lo:
        return False
    try:
        hi, lo = float(hi), float(lo)
    except (TypeError, ValueError):
        return False
    if hi <= lo:
        return False
    return abs(float(s.get("close") or 0.0) - float(s.get("open") or 0.0)) <= _STAR_DOJI_THR * (hi - lo)


def _down_days_before(snaps, i, cap=15):
    """从第 i 根往回（含 i）数连续阴跌天数；口径=dip_crossstar.down_days（changePct<0 计一天）。"""
    n = 0
    j = i
    while j >= 0 and n < cap:
        if _snap_chg(snaps, j) >= 0:
            break
        n += 1
        j -= 1
    return n


def _k_form_name(chg):
    """涨跌% → 大阴/小阴/大阳/小阳（±1.5% 分界，与 dip_crossstar.classify 同口径）。"""
    if chg <= -_STAR_BIG_THR:
        return "大阴"
    if chg < 0:
        return "小阴"
    if chg >= _STAR_BIG_THR:
        return "大阳"
    if chg > 0:
        return "小阳"
    return None


def _trend_cells(snaps):
    """趋势图谱 2 格。最近 7 根内从最新往回找「星前连跌≥1」的十字星（取最近命中）：
    [图谱="连跌x天→十字星", 星后形态="星后第y天 大阴/小阴/大阳/小阳"｜星=最新日="今日星·待变盘"]。
    未匹配返回 ["",""]（渲染为 —），只对匹配的候选填充。"""
    try:
        snaps = snaps or []
        n = len(snaps)
        if n < 25:
            return ["", ""]
        for i in range(n - 1, max(n - 1 - _STAR_WINDOW, 20) - 1, -1):
            if not _is_doji_snap(snaps[i]):
                continue
            x = _down_days_before(snaps, i - 1)  # 星前连跌天数（不含星日本身）
            if x < 1:
                continue  # 高位/横盘十字星（无前跌）不属于连跌后企稳场景，继续找更早的星
            graph = "连跌%d天→十字星" % x
            after = ""
            for k in range(i + 1, min(i + 1 + _STAR_WINDOW, n)):
                f = _k_form_name(_snap_chg(snaps, k))
                if f:
                    after = "星后第%d天%s" % (k - i, f)
                    break
            if not after:
                after = "今日星·待变盘" if i == n - 1 else "星后未走大K"
            return [graph, after]
        return ["", ""]
    except Exception:
        return ["", ""]


def _tw(s):
    """显示宽度：CJK 算 2 个半角位。"""
    return sum(2 if ord(c) > 127 else 1 for c in str(s or ""))


def _tech_cells(tech="", snaps=None):
    """指标摘要串(rich_tag: RSI.. SAR.. MACD.. OBV.. 均线粘合..) + 可选 snaps
    → 10 个表格单元格 [RSI, SAR, MACD, OBV, KDJ, BOLL, 均线粘合, 换手, 量比, VOL]。
    摘要串缺失时用 snaps 重算；仍缺的置 ''（渲染时显示 —）。

    2026-09-16 用户需求：原 7 列扩 10 列 —— 新增 KDJ(9,3,3) / BOLL(20,2) / VOL。
    KDJ 短线择时：J 值超 100 短期见顶，J<0 短期见底；BOLL 显示价格相对中轨/上下轨位置；
    VOL 显当日成交额（亿/万），方便一眼判断放量/缩量。
    """
    t = tech or ""
    if not t and snaps:
        try:
            t = _tech_rich(snaps)
        except Exception:
            t = ""
    d = {"rsi": "", "sar": "", "macd": "", "obv": "", "sq": "",
         "to": "", "vr": "", "kdj": "", "boll": "", "vol": ""}
    for tok in str(t).split():
        if tok.startswith("RSI"):
            d["rsi"] = tok[3:].lstrip(": ")
        elif tok.startswith("SAR"):
            d["sar"] = tok[3:]
        elif tok.startswith("MACD"):
            d["macd"] = tok[4:]
        elif tok.startswith("OBV"):
            d["obv"] = tok[3:]
        elif "粘合" in tok:
            d["sq"] = "粘合"
        elif tok.startswith("MA多头"):
            d["sq"] = "多头"
        elif tok.startswith("MA偏空"):
            d["sq"] = "偏空"
        elif tok.startswith("换手"):
            m = re.search(r"([\d.]+)%", tok)
            if m:
                d["to"] = m.group(1) + "%"
        elif tok.startswith("量比"):
            m = re.search(r"([\d.]+)", tok)
            if m:
                d["vr"] = m.group(1)
    # 换手/量比在 tech 串缺时用 snaps 补齐
    if (not d["to"] or not d["vr"]) and snaps:
        try:
            last = snaps[-1] or {}
            if not d["to"] and last.get("turnover"):
                d["to"] = "%.1f%%" % float(last["turnover"])
            if not d["vr"]:
                vr = _tech_vr(snaps) if _QUOTE_OK else None
                if vr:
                    d["vr"] = "%.1f" % vr
        except Exception:
            pass
    # 2026-09-16 新增：KDJ / BOLL / VOL 三列直接由 snaps 重算（无摘要串依赖）
    if snaps:
        try:
            kdj = _tech_kdj(snaps)
            if kdj:
                d["kdj"] = kdj
        except Exception:
            pass
        try:
            boll = _tech_boll(snaps)
            if boll:
                d["boll"] = boll
        except Exception:
            pass
        try:
            vol = _tech_vol(snaps, secid="")    # secid 在 _pk_tech_cells 单独传
            if vol:
                d["vol"] = vol
        except Exception:
            pass
        # 2026-12-31：KDJ 显式给出 K/D 上下穿，MACD 标「刚变绿」，OBV/BB 标均线上方/上穿
        if _IG_OK:
            try:
                g = _IP.run_one(snaps)
                if g.get("macd_label"):
                    d["macd"] = g["macd_label"]
                if g.get("kdj_label"):
                    d["kdj"] = g["kdj_label"]
                ob = g.get("obv_bb") or {}
                ob_label = ob.get("label") or ""
                parts = ob_label.split("·")
                if len(parts) >= 2:
                    _o = parts[0].replace("OBV", "")
                    if "上穿均" in _o or not d["obv"]:
                        d["obv"] = parts[0] if not d["obv"] else _o
                    else:
                        d["obv"] = "%s·%s" % (d["obv"], _o)
                    if d["boll"]:
                        d["boll"] = "%s·%s" % (d["boll"], parts[1])
                    else:
                        d["boll"] = parts[1]
            except Exception:
                pass
    return [d["rsi"], d["sar"], d["macd"], d["obv"],
            d["kdj"], d["boll"], d["sq"], d["to"], d["vr"], d["vol"]]


def _tech_kdj(snaps, n=9, m1=3, m2=3):
    """KDJ(9,3,3) 短线择时——给出 J 值（最敏感，>100 短期见顶，<0 短期见底）。
    返回 "J=72↑" / "J=85↓" / "J=42" / ""（数据不足时）。"""
    if len(snaps) < n + 1:
        return ""
    closes = [float(s["close"]) for s in snaps[-(n + 1):]]
    highs = [float(s["high"]) for s in snaps[-(n + 1):]]
    lows = [float(s["low"]) for s in snaps[-(n + 1):]]
    # K/D 状态需迭代初始化 50；只算末态 J 够短线参考
    k_prev = d_prev = 50.0
    k = d = j = 0.0
    for i in range(len(closes) - 1, len(closes) - 1 - n, -1):
        if i < 0:
            break
        hh = max(highs[max(0, i - n + 1):i + 1])
        ll = min(lows[max(0, i - n + 1):i + 1])
        if hh <= ll:
            rsv = 50.0
        else:
            rsv = (closes[i] - ll) / (hh - ll) * 100.0
        k = (k_prev * (m1 - 1) + rsv) / m1
        d = (d_prev * (m2 - 1) + k) / m2
        j = 3 * k - 2 * d
        k_prev, d_prev = k, d
    # 与前日 J 对比给方向
    prev_j = None
    try:
        closes2 = [float(s["close"]) for s in snaps[-(n + 2):-1]]
        highs2 = [float(s["high"]) for s in snaps[-(n + 2):-1]]
        lows2 = [float(s["low"]) for s in snaps[-(n + 2):-1]]
        k_prev = d_prev = 50.0
        for i in range(len(closes2) - 1, len(closes2) - 1 - n, -1):
            if i < 0:
                break
            hh = max(highs2[max(0, i - n + 1):i + 1])
            ll = min(lows2[max(0, i - n + 1):i + 1])
            rsv = (closes2[i] - ll) / (hh - ll) * 100.0 if hh > ll else 50.0
            k = (k_prev * 2 + rsv) / 3
            d = (d_prev * 2 + k) / 3
            j2 = 3 * k - 2 * d
            k_prev, d_prev = k, d
        prev_j = j2
    except Exception:
        pass
    arrow = "↑" if prev_j is not None and j > prev_j else ("↓" if prev_j is not None and j < prev_j else "")
    flag = ""
    if j > 100:
        flag = "超"
    elif j < 0:
        flag = "底"
    return ("J=%d%s%s" % (round(j), arrow, flag)).rstrip("↑↓")


def _tech_boll(snaps, n=20, k=2.0):
    """BOLL(20,2) 中轨/上下轨——给出 close 相对位置：
    '↑破上轨' / '上轨下沿' / '中上' / '中轨' / '中下' / '上轨上沿' / '↓破下轨'。"""
    if len(snaps) < n:
        return ""
    closes = [float(s["close"]) for s in snaps[-n:]]
    mid = sum(closes) / n
    var = sum((c - mid) ** 2 for c in closes) / n
    std = var ** 0.5
    upper = mid + k * std
    lower = mid - k * std
    c = closes[-1]
    bw = upper - lower
    if bw <= 0:
        return ""
    pos = (c - mid) / (bw / 2) * 100    # 中轨=0，上轨=+100，下轨=-100
    if c > upper:
        return "↑破上轨"
    if c < lower:
        return "↓破下轨"
    if pos > 50:
        return "上轨下沿"
    if pos > 0:
        return "中上"
    if pos > -50:
        return "中下"
    return "下轨上沿"


def _tech_vol(snaps, secid=""):
    """当日成交额（元，按亿/万）+ 5 日均量对比 → VOL 一眼判断放量/缩量。
    返回 '4.2亿↑放' / '1.3亿' / '5200万↓缩' / ''（数据不足时）。

    优先用 store 里的 amount 字段（成交额，元）；缺失时按 volume × close × share_factor 估算。
    2026-09-16：用户发现 '24万' 实为 24 万手 ≈ 4 亿元的误读 → 改用金额显示；
    同日发现科创板 volume 单位为「股」（不是「手」），× 100 后会放大 100 倍 → 按板块区分。
    share_factor: sh688/sh689 → 1（股）；其它 → 100（手→股）。
    """
    if not snaps:
        return ""
    sf = 1 if secid.startswith(("sh688", "sh689")) else 100
    last = snaps[-1] or {}
    amt = float(last.get("amount", 0) or 0)
    if amt <= 0:
        v = float(last.get("volume", 0) or 0)
        c = float(last.get("close", 0) or 0)
        if v > 0 and c > 0:
            amt = v * c * sf                    # 手/股 → 成交额
    if amt <= 0:
        return ""
    if amt >= 1e8:
        s = "%.1f亿" % (amt / 1e8)
    elif amt >= 1e4:
        s = "%.0f万" % (amt / 1e4)
    else:
        s = "%d" % int(amt)
    # 与近 5 日均额对比
    avg_amt = None
    if len(snaps) >= 6:
        try:
            amts = []
            for snap in snaps[-6:-1]:
                a = float(snap.get("amount", 0) or 0)
                if a <= 0:
                    sv = float(snap.get("volume", 0) or 0)
                    sc = float(snap.get("close", 0) or 0)
                    if sv > 0 and sc > 0:
                        a = sv * sc * sf
                amts.append(a)
            avg_amt = sum(amts) / len(amts) if amts else None
        except Exception:
            pass
    if avg_amt and avg_amt > 0:
        ratio = amt / avg_amt
        if ratio >= 1.5:
            s += "↑放"
        elif ratio <= 0.6:
            s += "↓缩"
    return s


# ── 趋势图列（2026-09-10）：经典K线形态匹配 → 方向(上涨/中性/下跌) + 形态名 ──
# 口径＝XML DAG 主线引擎 usecase_pipeline._trend_match_3way（与 APK TrendClassGate 同口径）；
# 形态库＝assets/trend_charts/index.html（早晨之星/看涨吞没/红三兵/黄昏之星/三乌鸦…）。
_UP_MOD = None


def _up_module():
    """惰性导入 XML DAG 主线引擎 usecase_pipeline（与 XML 同居 assets/usecases）。"""
    global _UP_MOD
    if _UP_MOD is None:
        p = os.path.normpath(os.path.join(HERE, "..", "app", "src", "main",
                                          "assets", "usecases"))
        if p not in sys.path:
            sys.path.insert(0, p)
        import usecase_pipeline as up  # noqa: E402
        _UP_MOD = up
    return _UP_MOD


def _dag_engine_stale(dag):
    """归档引擎指纹 vs 现引擎指纹；不一致返回 (归档fp, 现fp)，一致/无指纹返回 None。

    算法单一事实源 = `usecase_pipeline.dag_engine_stale`（纯本地、无网络依赖），此处只做
    惰性委托 —— 保持与 `self_review.py` / `history_dag_run.py` 等「不 import 本模块
    （顶层会拉起 network）」的消费端同口径，避免两处实现漂移。
    事故：2026-09-13 12:40 归档缺 6 个 P1 节点(degraded=true)，同日 14:15 补齐后同 asof
    重跑订单即漂移（中线 5 只 → 4 只）——「asof 相同」≠「结果可复现」。
    """
    try:
        return _up_module().dag_engine_stale(dag)
    except Exception:  # noqa: BLE001
        return None


def _trend_chart_cell(snaps):
    """趋势图 1 格：『↑上涨·早晨之星 / →中性 / ↓下跌·三乌鸦』。

    口径＝`_trend_match_3way`（经典K线形态库：早晨之星/看涨吞没/红三兵/黄昏之星/三乌鸦…）
    + 方向标签；与「趋势图谱 / 星后形态」两列（十字星口径）相互独立、各自成列（2026-09-12
    三次定稿恢复三列分列）。K线不足/异常 → —。
    """
    try:
        win = snaps or []
        if len(win) < 30:
            return "—"
        m = _up_module()._trend_match_3way(win)
        lab = m.get("label") or "中性"
        nm = m.get("bull") or m.get("bear") or ""
        arrow = {"上涨": "↑", "下跌": "↓"}.get(lab, "→")
        return "%s%s%s" % (arrow, lab, ("·" + nm) if nm else "")
    except Exception:  # noqa: BLE001
        return "—"


def _pos60_cell(snaps):
    """距60日高（负=低于60日高点；口径同 _etf_holdings._pos60，全表统一）。"""
    try:
        from screen import etf_holdings as _eh 
        v = _eh._pos60(snaps or [])
    except Exception:  # noqa: BLE001
        v = None
    return ("%+.1f%%" % v) if isinstance(v, (int, float)) else ""


def _day_pct_cell(snaps):
    """今日涨跌%（最新K收盘口径；口径同 _etf_holdings._day_pct，全表统一）。"""
    try:
        from screen import etf_holdings as _eh 
        v = _eh._day_pct(snaps or [])
    except Exception:  # noqa: BLE001
        v = None
    return ("%+.1f%%" % v) if isinstance(v, (int, float)) else ""


_IND_MAP = None


def _industry_map():
    """{6位代码: 东财行业名}（进程内缓存；供「所属ETF」按板块关键词回填）。"""
    global _IND_MAP
    if _IND_MAP is None:
        try:
            from util import industry_map as _im 
            _IND_MAP = _im.build_industry() or {}
        except Exception:  # noqa: BLE001
            _IND_MAP = {}
    return _IND_MAP


def _etf_tags(codes, industries=None, strict=False):
    """6位代码集合 → {code: 所属ETF}。

    两级口径（2026-09-12 用户确认「按板块关键词回填」）：
      ① 命中核心 ETF 前十大重仓矩阵（data/etf_holdings.json）→ 直接用它；
      ② 未覆盖 → 用该票的东财行业名去 THEME_RULES 关键词匹配，回填对应行业 ETF 简称；
      ③ 仍空 → ""（渲染为 —）。
    `industries` = {code: 行业名}；`strict=True` 时只认 ①（实仓镜像核对用）。
    """
    codes = list(codes or [])
    try:
        from screen import etf_holdings as _eh 
        m = _eh.etf_tag_map() or {}
    except Exception:  # noqa: BLE001
        _eh, m = None, {}
    out = {}
    ind_map = _industry_map() if industries is None else industries
    for c in codes:
        tag = m.get(c, "")
        if not tag and not strict and _eh is not None:
            ind = ind_map.get(c) or ""
            if ind and ind != "未知":
                tag = _eh.industry_to_etf(ind)
        out[c] = tag
    return out


_INST_MAP = {"key": None, "data": {}}


def _inst_map():
    """机构判定映射 {code: (grade, label, score, verdict)}（按 data/inst_holdings.json mtime 缓存）。

    数据资产由 smalltools/screen/inst_holdings.py 每周 --update-pool 刷新（东财机构持股一览表 +
    股东户数）；缺失或解析失败时返回 {}，调用方降级为「—」，不阻塞推送。
    """
    try:
        from screen import inst_holdings as _I 
    except Exception:  # noqa: BLE001
        return {}
    try:
        key = os.path.getmtime(_I.OUT_FILE)
    except OSError:
        return {}
    if _INST_MAP["key"] == key:
        return _INST_MAP["data"]
    try:
        d = _I.load_cache()
        m = {c: (v.get("grade") or "", _I.grade_label(v), v.get("score"),
                 v.get("verdict") or "") for c, v in (d.get("stocks") or {}).items()}
        _INST_MAP.update({"key": key, "data": m})
        return m
    except Exception:  # noqa: BLE001
        return {}


def _code6(code):
    c = str(code or "").strip().lower()
    if c[:2] in ("sh", "sz", "bj"):
        c = c[2:]
    return c[-6:] if len(c) >= 6 else c


def _inst_cell(code):
    """「机构股」单元格：A·机构加仓 / B·机构参与 / C·散户票 / —（无季报数据）。"""
    v = _inst_map().get(_code6(code))
    txt = v[1] if v else "—"
    if txt[:2] == "C·" and _nat_map().get(_code6(code)):
        return txt + "｜国持"
    return txt


# ── 「国家队」列（2026-09-13 新增；同日 v2 扩为「直接持股证据链」）────────────────
# 用户要求：推送里要能直接看到「国家队 / 大基金 / 社保」是买还是卖、以及**时间点**
#          —— 并且要回答「它们会不会**直接买某只股票**（而不是只买 ETF）」。
# 答：会。ETF 只是汇金 2015 后的主通道；社保（委托组合）、大基金（定增/战投）、
#     证金（2015 救市资管计划）基本都是**直接持股个股**。因此本列合流三类证据，
#     数据源 = data/national_flow_hist.json 的 snap 字段（_national_flow.build_snapshot
#     预计算，与 APK/exe 的 national_flow 节点同一份资产、同一口径，推送侧只读不算）。
#
#   ① 告▲基 04-24  公告级：股东增减持 / 定增获配公告（**T+1**，比季报快 1-3 个月）
#   ② 锁基 06-30    锁定持股：十大股东榜可见、十大流通榜**不可见**＝限售/非流通
#                   （大基金定增锁定 18 个月、战投、发起人股）——原口径的硬缺口
#   ③ ▲国 06-30     季报十大流通股东进出（原口径，②③为季报披露日）
#   ④ 史▼基 25-09   公告历史（超 365 天窗口，只给**时间点**、不计分）
#   「—」= 三类通道均无记录。
#   符号：▲流入 ▼流出 退=退出 =持稳；前缀 告=公告级 锁=锁定持股 史=历史公告。
_NAT_MAP = {"key": None, "snap": {}}
_NAT_SYM = {"流入": "▲", "流出": "▼", "退出": "退", "持稳": "="}
_ANN_SYM = {"增持": "▲", "减持": "▼"}
_NAT_KIND = {"nat": "国", "big": "基", "ss": "社", "nb": "北", "": ""}
_NAT_LAB = (("nat", "国"), ("big", "基"), ("ss", "社"))
_NAT_ASSET = os.path.join(ROOT, "data", "national_flow_hist.json")


def _nat_map():
    """国家队快照 {code: {...}}（按资产 mtime 缓存）；缺失时返回 {}，不阻塞推送。

    资产由 smalltools/national_flow.py 维护（与 APK/exe 的 national_flow 节点同一份）。
    """
    try:
        key = os.path.getmtime(_NAT_ASSET)
    except OSError:
        return {}
    if _NAT_MAP["key"] == key:
        return _NAT_MAP["snap"]
    snap = {}
    try:
        with open(_NAT_ASSET, encoding="utf-8") as f:
            snap = (json.load(f) or {}).get("snap") or {}
    except Exception as e:  # noqa: BLE001
        ops_note("nat_map_fail", "%s: %s" % (type(e).__name__, e))
        snap = {}
    _NAT_MAP.update({"key": key, "snap": snap})
    return snap


def _nat_day(d):
    """披露/公告日 → 单元格短日期（**YY-MM-DD**）。

    2026-09-19 用户反馈修复：原先只显示 MM-DD（`d[5:]`），把 2015-10-28 / 2020-03-27 /
    2023-04-28 这类旧记录显示成"10-28 / 03-27 / 04-28"，看起来像**今年**的事，
    严重误导（用户举例：兆易创新「退社 03-27」实为 2020 年、中科曙光「退国 10-28」
    实为 2015 年）。改为保留两位年份（23-04-28），一眼可辨。
    """
    d = str(d or "")[:10]
    return (" " + d[2:]) if len(d) >= 10 else ""


def _nat_cell(code):
    """「国家队」单元格 = 直接持股证据链（时效性优先，最多 4 段，每段都带时间点）。

    ① 告▲基 04-24（公告级，T+1，参与计分）  ② 锁基 06-30（锁定/限售持股）
    ③ ▲国 06-30（季报十大流通股东）          ④ 史▼基 25-09（超窗口公告，仅时间点）
    详见上方 _NAT_* 区块注释；「—」= 三类通道均无记录。
    """
    v = _nat_map().get(_code6(code))
    if not v:
        return "—"
    fresh, quarter = [], []

    def _item(date_str, kind_short, action, prefix=""):
        """→ '2023-04-28（大基金退出）'（2026-09-19 用户需求：多行 + 带年份 + 带机构名）。"""
        _d = str(date_str or "")[:10]
        # 先经 _NAT_KIND（big→基 / nat→国 / ss→社）再转中文全名
        _ks = _NAT_KIND.get(kind_short, kind_short)
        _cn = {"国": "国家队", "基": "大基金", "社": "社保", "北": "北向"}.get(_ks, _ks)
        return "%s（%s%s%s）" % (_d or "—", prefix, _cn, action)

    # ① 公告级（最新、最及时；只有窗口内才计分）
    ast = v.get("annState")
    if ast in ("流入", "流出"):
        fresh.append(_item(v.get("annNotice"), v.get("annKind") or "",
                           {"流入": "增持", "流出": "减持"}.get(ast, ast), "公告·"))
    # ② 锁定持股（十大股东可见 / 十大流通榜不可见 = 限售、定增锁定中）
    lst = v.get("lockState")
    if lst in ("流入", "流出"):
        fresh.append(_item(v.get("lockNotice"), v.get("lockKind") or "",
                           {"流入": "增持", "流出": "减持"}.get(lst, lst), "锁定·"))
    # ③ 季报十大流通股东——2026-09-19 用户反馈修复：只取近 **2 年**内披露/报告期；
    #    更早的（中科曙光 2015「退国」、兆易创新 2020「退社」）不代表当前状态，
    #    只有当前无任何记录时才以「历史·」前缀展示，避免"旧退出"被当成"刚退出"。
    import datetime as _dt2
    _today = _dt2.date.today()
    stale = []
    for k, short in _NAT_LAB:
        st = v.get(k + "State")
        if st not in ("流入", "流出", "退出"):
            continue
        _d = str(v.get(k + "Notice") or v.get(k + "End") or "")[:10]
        try:
            _age = (_today - _dt2.date.fromisoformat(_d)).days
        except Exception:  # noqa: BLE001
            _age = 99999
        if _age > 730:
            stale.append((short, st, _d))
            continue
        quarter.append(_item(_d, short, st))
    parts = fresh[:2] + quarter[:2]
    # ③b 仅有陈年记录 → 以「历史·」展示（带年份，一眼可辨是历史）
    if not parts and stale:
        parts = [_item(_d, short, st, "历史·") for short, st, _d in stale[:2]]
    # ④ 公告历史（超出 365 天窗口）：最后一次直接买卖的时间点
    if not fresh and v.get("annNotice"):
        parts.append(_item(v.get("annNotice"), v.get("annKind") or "",
                           v.get("annDir") or "买卖", "历史·"))
    if not parts:
        return "—"
    cell = "\n".join(parts[:4])          # ★ 多条 = 多行
    # 情绪标识（2026-09-16 需求；2026-09-19 改为按中文动作词判定，附加到最后一行）
    bull = cell.count("流入") + cell.count("增持")
    bear = cell.count("流出") + cell.count("减持") + cell.count("退出")
    if bear and not bull:
        mood = "↓↓" if "退出" in cell else "↓"
    elif bull > bear:
        mood = "↑"
    elif bear > bull:
        mood = "↓"
    elif "持稳" in cell:
        mood = "→"
    else:
        mood = ""
    lines = cell.split("\n")
    if mood:
        lines[-1] = lines[-1] + " " + mood
    return "\n".join(lines)


def _national_etf_lines(max_lines=4):
    """🏛 国家队（汇金）ETF 份额摘要 —— 直接读 etf_share_signal.json 的 judge 段。

    2026-09-13 新增（用户要求：ETF 页要能看到国家队在买还是在卖 + 时间点 + 判断）。
    资产由 smalltools/_etf_share_flow.py 维护：
      份额(gmbd 季度) + 日频快照(push2 f84) + 持有人结构(cyrjg) + 年报 §9.2 前十名持有人(点名汇金)。
    缺失时返回 []，不影响推送。
    """
    try:
        with open(os.path.join(ROOT, "data", "etf_share_signal.json"), encoding="utf-8") as f:
            sig = json.load(f) or {}
    except Exception:  # noqa: BLE001
        return []
    j = sig.get("judge") or {}
    if not j:
        return []
    mark = {"买入/承接": "🟢买入/承接", "卖出/派发": "🔴卖出/派发"}.get(
        j.get("verdict") or "", "⚪" + (j.get("verdict") or "?"))
    out = ["🏛 国家队ETF份额（汇金动向）",
           "  判断：%s（置信 %s）｜口径：份额↓+价格↑=高位派发（在卖）；份额↑+价格↓=低位承接（在买）"
           % (mark, j.get("level") or "?")]
    for ln in (j.get("lines") or [])[:max_lines]:
        out.append("  · " + ln)
    # 2026-09-28 用户需求：环境感知层结论——把「份额↓+价格↑」四象限翻译成一句人话，
    # 直接给出可执行的仓位/风格指引（少追涨 vs 可积极），而不只是罗列份额数字。
    _v = j.get("verdict") or ""
    if _v == "卖出/派发":
        out.append("  🧭 通俗解读：指数在涨，汇金重仓宽基 ETF 的总份额却大幅缩水，"
                   "而且几乎全是汇金在赎回 → 国家队在宽基指数上逢高兑现筹码。"
                   "大盘缺少国家队增量，震荡环境，少追涨、多做低吸。")
    elif _v == "买入/承接":
        out.append("  🧭 通俗解读：指数在跌、份额却在增加 → 国家队在低位承接筹码，"
                   "有增量资金托底。回调更像机会而非风险，可相对积极（止损纪律照常执行）。")
    return out


_INST_POOL_OUT = os.path.join(ROOT, "data", "picks", "inst_pool.json")
_INST_POOL_ASSET = os.path.join(ROOT, "app", "src", "main", "assets", "data", "picks", "inst_pool.json")


def _write_inst_pool(secs, asof=""):
    """把本轮全部表（五段选股 + 实仓镜像）的股票汇总落盘 data/picks/inst_pool.json。

    与 data/inst_holdings.json 同目录，供 usecase `inst_holding` 的 `inst_pool_build` 节点读取
    （APK / exe 双端），实现「推送选股池 → 机构判定 → 多理论止损」离线闭环。同时镜像到
    assets/data 供 APK 内置读取。失败静默（不阻塞推送）。
    """
    try:
        rows, idx = [], {}
        for s in (secs or []):
            title = str(s.get("title") or "")
            src = "选股池"
            for kw, tag in (("实仓", "实仓"), ("top5", "ETFtop5"), ("top 5", "ETFtop5"),
                            ("全行业扫描", "ETF全行业扫描"), ("ETF 当日", "ETF当日"),
                            ("smalltool", "三周期选股"), ("DAG", "三周期选股")):
                if kw in title:
                    src = tag
                    break
            for r in (s.get("rows") or s.get("body") or []):
                if not isinstance(r, dict):
                    continue
                code = _code6(r.get("code"))
                if len(code) != 6 or not code.isdigit():
                    continue
                name = str(r.get("name") or "").lstrip("·🔒🆕🟡√").strip()
                row = idx.get(code)
                if row is None:
                    idx[code] = {"code": code, "name": name, "from": src, "entry": 0}
                    rows.append(idx[code])
                    continue
                if src and src not in row["from"]:
                    row["from"] = (row["from"] + "+" + src) if row["from"] else src
                if name and not row["name"]:
                    row["name"] = name
        out = {"asof": asof,
               "updated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
               "n": len(rows), "rows": rows,
               "source": "五段选股(三周期+ETF全行业扫描+ETFtop5)+实仓"}
        for p in (_INST_POOL_OUT, _INST_POOL_ASSET):
            try:
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "w", encoding="utf-8") as f:
                    json.dump(out, f, ensure_ascii=False, indent=1)
            except OSError:
                continue
        return out
    except Exception as e:  # noqa: BLE001
        ops_note("inst_pool_write_fail", "%s: %s" % (type(e).__name__, e))
        return None


def _chip_cell(snaps):
    """主力成本格（2026-09-16 用户需求：「代码」列后新增一列显示主力成本价）。

    口径 = _chip_dist.compute（移动筹码分布：成交量前 30% 大成交日按金额加权），
    window=120 交易日。显示「成本价 + 相对现价%」：
      172.0↑+4%  主力成本在现价上方 4%（主力套牢，反弹阻力位）
      168.4↓-3%  主力成本在现价下方 3%（主力获利，支撑参考）
    snaps 不足/异常 → 「—」不阻塞推送。
    """
    try:
        if not snaps or len(snaps) < 30:
            return "—"
        from signals import chip_dist as _chip_dist 
        r = _chip_dist.compute(snaps, window=120)
        mc = r.get("main_cost")
        last = r.get("close")
        if not mc or not last:
            return "—"
        rel = (mc / last - 1.0) * 100
        arrow = "↑" if rel > 0 else "↓"
        return "%.1f%s%+.0f%%" % (mc, arrow, rel)
    except Exception:  # noqa: BLE001
        return "—"


def _trapped_cell(snaps):
    """套牢盘成本格（2026-10-21 用户需求）：高位成交密集被套均价 + 相对现价%。"""
    try:
        if not snaps or len(snaps) < 30:
            return "—"
        from signals import chip_dist as _chip_dist 
        r = _chip_dist.compute(snaps, window=120)
        tc = r.get("trapped_cost")
        last = r.get("close")
        if not tc or not last:
            return "—"
        rel = (tc / last - 1.0) * 100
        arrow = "↑" if rel > 0 else "↓"
        return "%.1f%s%+.0f%%" % (tc, arrow, rel)
    except Exception:  # noqa: BLE001
        return "—"


def _floor_cell(snaps):
    """被守护底线格（2026-10-21 用户需求）：阶梯式底线 + 守/破状态（尤急跌票）。"""
    try:
        if not snaps or len(snaps) < 30:
            return "—"
        from signals import chip_dist as _chip_dist 
        r = _chip_dist.compute(snaps, window=120)
        if "error" in r:
            return "—"
        sub = snaps[-120:]
        lows = [float(s["low"]) for s in sub]
        fc, held, _ = _chip_dist._floor_cost(lows, 0.015)
        return "%.1f(%s)" % (fc, "守" if held else "破")
    except Exception:  # noqa: BLE001
        return "—"


def _annotate_streak_hints(sections, asof=None):
    """§37 A 软标注：统一表每行备注格追加连板提示，只改展示、不改打分与排序。

    N=2 ⚠ 不新开仓 / N=3 ⚠ 仅低位小仓 / N>=4 ⛔ 禁入 / N=1 首板高抛不持有。
    计算失败静默跳过，绝不阻断推送（池外票无 K 线 → 自动无提示）。
    """
    try:
        from first_limit.limit_streak_hint import hints_for
        codes = []
        for sec in sections or []:
            for r in (sec.get("rows") or []):
                c = str(_row_get(r, "code") or "").strip()
                if c and c != "—":
                    codes.append(c)
        hm = hints_for(codes, asof)
        for sec in sections or []:
            for r in (sec.get("rows") or []):
                h = hm.get(str(_row_get(r, "code") or ""))
                if not h:
                    continue
                cells = list(_row_get(r, "cells") or [])
                if cells and isinstance(r, dict):
                    cells[-1] = (("%s %s" % (cells[-1], h)) if cells[-1] else h)[:90]
                    r["cells"] = cells
                if isinstance(r, dict):
                    r["streak_hint"] = h
    except Exception:  # noqa: BLE001
        pass
    return sections


def _unified_cells(snaps, tech="", etf_tag="", note="", tech_cells=None,
                   p60=None, day=None, note_cap=26, inst=None, nat=None):
    """统一表单元格（五段选股 / 实仓镜像共用同一口径），对齐 _TABLE_HEAD[2:]。

    主力成本 / **机构股 / 国家队** / PE静 / PB / 营收% / 净利% / ROE% / PEG /
    距60日高 / 今日 / 所属ETF / 趋势图谱 / 星后形态 / RSI / SAR / MACD / OBV /
    KDJ / BOLL / 均线粘合 / 换手 / 量比 / VOL / 趋势图 / 合同(亿) / 市值(亿) /
    周期/做T / 备注。

    ★ 2026-09-22：「机构股 / 国家队」由表尾移到「主力成本」之后、「PE静」之前
    （主力成本与机构/国家队同属「资金与筹码」，放一起更连贯）。
    **顺序必须与 `_TABLE_HEAD[2:]` 逐位一致**，改动时两者要一起改。
    （合同(亿)/市值(亿) 列 2026-09-27 起由 _annotate_contracts 在导出前回填，
     此处先占位「—」，回填时替换 _I_CON/_I_MCAP 位；周期/做T 由 _annotate_period 回填。）

    - tech_cells：外部已算好的 10 格技术列（如 _etf_holdings._pk_tech_cells），优先；
    - p60 / day：外部已持有的原始数值（ETF 段来自持仓覆盖 + 实时行情），优先于 snaps 重算；
    - 趋势图谱 / 星后形态：十字星口径（_trend_cells），未匹配 → 空（渲染为 —）；
    - 趋势图：经典K线形态 + 方向（_trend_chart_cell，_trend_match_3way 口径）；
    - inst：「机构股」格（None 时不查表，直接给「—」；传 "" 同—）；
    - nat：「国家队」格（2026-09-13 新增，见 _nat_cell）——**直接持股证据链**：
      公告级(告▲基 04-24)/锁定持股(锁基 06-30)/季报十大流通股东(▲国 06-30)/公告历史(史▼基 25-09)；
    - note 里的换行会被压平（CSV 单元格内不能带换行、长图也不画多行），并截断到 note_cap 字；
      实仓段把「建议 / 盈亏%」并入备注格，故传更大的 note_cap 以保信息完整。
    """
    if p60 is None:
        p60_s = _pos60_cell(snaps)
    else:
        p60_s = ("%+.1f%%" % p60) if isinstance(p60, (int, float)) else ""
    if day is None:
        day_s = _day_pct_cell(snaps)
    else:
        day_s = ("%+.1f%%" % day) if isinstance(day, (int, float)) else ""
    mid = list(tech_cells) if tech_cells else _tech_cells(tech, snaps)
    note_s = str(note or "").replace("\r", " ").replace("\n", " ").strip()[:note_cap]
    graph, after = _trend_cells(snaps)
    # 合同(亿)/市值(亿)/周期做T 三列（_I_CON/_I_MCAP/_I_PERIOD 位）2026-09-27 新增：
    # 此处先占位「—」，_annotate_contracts / _annotate_period 在表格导出前回填
    # （构建期不抓公告、不阻塞）。
    # 2026-09-16：「主力成本」列插在「今日」之后（_TABLE_HEAD[3] 位）。
    # 2026-09-17：基本面 6 列（PE静/PB/营收%/净利%/ROE%/PEG）插在「主力成本」后成组，
    # _annotate_fundamentals 在表格导出前统一回填（此处占位「—」，ETF/缺数据自然为 —）。
    fund_ph = ["—"] * len(_FUND_COLS)
    # 2026-10-18：振幅体制列（§4.9 振幅体制统计落地）
    #   死水/高位活跃 = 扣分（⚠），低位+扩张启动 = 加分（★）
    _amp = None
    if snaps and len(snaps) >= 22:
        try:
            from t import t_range as _tr 
            _amp = _tr.amp_regime(snaps)
        except Exception:
            _amp = None
    _amp_cell = "—"
    _amp_advice = ""
    if _amp:
        _amp_cell = "%s·%s" % (_amp["grp"].split("(")[0], _amp["zone"])
        if _amp["grp"].startswith("扩张启动") and _amp["zone"] in ("低位", "中位"):
            _amp_advice = " ★低位扩张优先"
        elif _amp["grp"] == "高位活跃" or (_amp["zone"] == "高位" and (_amp["rel"] or 0) >= 1.2):
            _amp_advice = " ⚠高位活跃只反T"
        elif not _amp["t_ok"]:
            _amp_advice = " ⚠振幅不足不做T"
    # ★ 2026-09-22：单元格顺序必须与 `_TABLE_HEAD[2:]` **逐位一致**。
    #   本次把「机构股 / 国家队」从表尾移到「主力成本」之后（紧接 fund_ph 之前），
    #   即：主力成本 → 机构股 → 国家队 → 基本面6列 → 距今60日高 → …
    #   若只改 _TABLE_HEAD 而不改这里，整张表会**从第 4 列起全部错位**。
    return (["—", _chip_cell(snaps), _trapped_cell(snaps), _floor_cell(snaps), inst if inst else "—", nat if nat else "—", "—", _amp_cell] + fund_ph
            + [p60_s, day_s, str(etf_tag or ""), graph, after] + mid
            + [_trend_chart_cell(snaps), "—", "—", (note_s + _amp_advice)])


def _row_get(r, key, default=None):
    """统一表行兼容 dict 与 list（push_latest.json 的 rows 是 list-of-list）。
    2026-11-27：原代码直接用 r.get("code") → 每轮 AttributeError → QMT 心跳链断裂。

    cells 对 list 行返回**整行**（只要长度与 _N_CELLS 一致），不是 r[-1] 那个单元格；
    push_latest 的平铺行是 19 列(_useful_cols)，与统一表 29 列不同 → 返回 None 让 annotate 跳过，
    避免把错列数据写进表造成错位。"""
    if isinstance(r, dict):
        return r.get(key, default)
    if isinstance(r, (list, tuple)):
        if key == "cells":
            return list(r) if len(r) == _N_CELLS else default
        # 主表头顺序：0名称 1代码 2分段/来源 3板块 4周期 ...
        idx = {"code": 1, "name": 0}.get(key)
        if idx is None:
            return default
        try:
            return r[idx]
        except IndexError:
            return default
    return default


def _annotate_contracts(img_secs):
    """统一表「合同(亿) / 市值(亿)」两列回填（2026-09-27 用户需求重构）。

    旧版「合同/市值」= 近90天订单类合同额÷总市值（比值）。2026-09-27 按用户口径拆分：
      · 合同(亿)：近90天**订单类合同绝对额**（亿元，如「订85亿」；并列借款发债标「借12亿」）；
      · 市值(亿)：该公司总市值（亿元，腾讯实时，_contract_scan 同时取回）。
    数据链路：_contract_scan.scan_detailed（正文按 art_code 永久缓存）。
    只处理「rows 段且 cells 数 = _N_CELLS」的统一表行（五段候选 + 实仓镜像）；
    自定义 body 段（低吸表/绿转红表等自带表头）不受影响；失败静默 → 整列「—」不阻塞推送。
    """
    try:
        from util import contract_scan as _contract_scan 
        codes = [str(_row_get(r, "code") or "") for s in img_secs
                 for r in (s.get("rows") or [])
                 if _row_get(r, "code") and len(_row_get(r, "cells") or []) == _N_CELLS]
        codes = [c for c in dict.fromkeys(codes)
                 if c and not c.startswith(("—", "8", "4")) and len(c) == 6]
        if not codes:
            return
        det = _contract_scan.scan_detailed(codes)
        for s in img_secs:
            if not isinstance(s, dict):
                continue
            for r in (s.get("rows") or []):
                cells = _row_get(r, "cells")
                if cells is None or len(cells) != _N_CELLS:
                    continue
                d = det.get(str(_row_get(r, "code") or "")) or {}
                order_yi = d.get("order_yi") or 0.0
                debt_yi = d.get("debt_yi") or 0.0
                mcap = d.get("mcap") or 0.0
                # 合同(亿)：订单类绝对额（亿元）；并列借款发债一并标注
                con = ""
                if order_yi > 0:
                    con += "订%.0f亿" % order_yi
                if debt_yi > 0:
                    con += ("借%.0f亿" % debt_yi)
                cells[_I_CON] = con if con else "—"
                # 市值(亿)
                cells[_I_MCAP] = ("%.0f亿" % mcap) if mcap else "—"
    except Exception as e:  # noqa: BLE001
        ops_note("contract_col_fail", "%s: %s" % (type(e).__name__, e))
        print("合同/市值列回填失败(整列显示—):", type(e).__name__, e)


def _annotate_period(img_secs):
    """统一表「周期/做T」列回填（2026-09-27 用户需求）。

    展示该票**被哪个周期选出**（超短/短线/中线/长线，取自候选记录的 period），
    便于区分「周期股选股」与「做T 标的」。用户可在添加/编辑时手工覆盖为做T 指示
    （短线/中线），覆盖存于 data/_period_override.json {code: "短线"|"中线"|"超短"|"长线"}，
    CodeBuddy AI 据此设计做T 方案。覆盖优先级高于自动周期；覆盖项前缀「★」。
    """
    try:
        ov = {}
        try:
            with open(os.path.join(ROOT, "data", "_period_override.json"),
                      encoding="utf-8") as f:
                ov = json.load(f) or {}
        except (OSError, ValueError):
            ov = {}
        label = {"ultra_short": "超短", "short": "短线", "mid": "中线", "long": "长线",
                 "超短": "超短", "短线": "短线", "中线": "中线", "长线": "长线",
                 "ultra": "超短"}
        for s in img_secs:
            for r in (s.get("rows") or []):
                cells = _row_get(r, "cells")
                if cells is None or len(cells) != _N_CELLS:
                    continue
                code = str(_row_get(r, "code") or "")
                user = ov.get(code)
                if user in ("短线", "中线", "超短", "长线"):
                    cells[_I_PERIOD] = "★" + user
                    continue
                p = (_row_get(r, "period") or _row_get(r, "signal_period") or "") \
                    if isinstance(r, dict) else ""
                cells[_I_PERIOD] = label.get(str(p).lower(), "—") if p else "—"
    except Exception as e:  # noqa: BLE001
        ops_note("period_col_fail", "%s: %s" % (type(e).__name__, e))


def _annotate_mainforce(img_secs):
    """统一表「控盘时机」列回填（2026-10-01：控盘用于等待时机，不加分）。
    展示主力控盘相位 + 等待时机提示；数据来自 _apply_mainforce 写入的 _MF_CACHE。
    无控盘候选 / 无缓存显示「—」。"""
    flag = {"avoid": "⛔", "wait": "⏳", "entry": "🟢", "hold": "🔵"}
    for s in img_secs:
        for r in (s.get("rows") or []):
            cells = _row_get(r, "cells")
            if cells is None or len(cells) != _N_CELLS:
                continue
            code = str(_row_get(r, "code") or "")
            if not code or code == "—":
                cells[_I_MF] = "—"
                continue
            sid = ("sh" if code[0] in ("5", "6") else "sz") + code
            period = r.get("period") or r.get("signal_period") or ""
            rec = _MF_CACHE.get((sid, period)) or _MF_CACHE.get((sid, None))
            if not rec:
                cells[_I_MF] = "—"
                continue
            phase, timing, wait_flag = rec
            if not timing and not phase:
                cells[_I_MF] = "—"
                continue
            txt = timing or phase
            cells[_I_MF] = (flag.get(wait_flag, "") + txt) if wait_flag else txt


def _annotate_fundamentals(img_secs):
    """统一表基本面 6 列回填（2026-09-17 用户需求）：PE静/PB/营收%/净利%/ROE%/PEG。

    数据源与板块 PEG 早报（_board_peg_report）完全同口径：
      · PE静/PB ← 腾讯 qt.gtimg 批量（_sector_quote.quotes，只处理统一表行）；
      · 营收%/净利%/ROE% ← 东财 RPT_LICO_FN_CPD（_board_peg_report.em_perf_map，
        当日缓存 data/_em_perf_YYYYMMDD.json，daemon 08:00 早报已预热，缺票自动
        回落上一报告期）；
      · PEG = 静态PE ÷ 营收增速%（txt 口径；PE≤0 / 增速≤0 / 微利 PEG>50 → 「—」）。
    ETF 行（无 PE/业绩）与缺数据自然显示「—」；失败静默 → 整块列「—」不阻塞推送。
    """
    try:
        secs = []
        for s in img_secs:
            for r in (s.get("rows") or []):
                c = str(_row_get(r, "code") or "")
                if (c and len(c) == 6 and c.isdigit()
                        and not c.startswith(("4", "8", "9"))
                        and len(_row_get(r, "cells") or []) == _N_CELLS):
                    secs.append((("sh" if c[0] in ("5", "6") else "sz") + c, c))
        secs = list(dict.fromkeys(secs))
        if not secs:
            return
        q = {}
        try:
            from sector.sector_quote import quotes
            q = quotes([(sid, c6, "") for sid, c6 in secs]) or {}
        except Exception as e:  # noqa: BLE001
            ops_note("fund_quote_fail", "%s: %s" % (type(e).__name__, e))
        perf = {}
        try:
            from market import board_peg_report as _board_peg_report 
            perf = _board_peg_report.em_perf_map(
                [c6 for _, c6 in secs],
                log=lambda m: ops_note("fund_col", str(m).strip())) or {}
        except Exception as e:  # noqa: BLE001
            ops_note("fund_perf_fail", "%s: %s" % (type(e).__name__, e))

        def _f1(v):   # PE静/ROE：一位小数
            return "%.1f" % v if isinstance(v, (int, float)) and v == v else "—"

        def _f2(v):   # PEG：两位小数
            return "%.2f" % v if isinstance(v, (int, float)) and v == v else "—"

        def _pct(v):  # 营收/净利同比：带符号整数百分比
            if not isinstance(v, (int, float)) or v != v:
                return "—"
            return "%+.0f%%" % v

        for s in img_secs:
            for r in (s.get("rows") or []):
                # 2026-12-16：rows 可能是 19 列平铺 list（_row_get 兼容），
                # 直接 r.get("cells") 会抛 'list' object has no attribute 'get'。
                cells = _row_get(r, "cells")
                if cells is None or len(cells) != _N_CELLS:
                    continue
                c6 = str(r.get("code") or "")
                qq = q.get(("sh" if c6[:1] in ("5", "6") else "sz") + c6) or {}
                pf = perf.get(c6) or {}
                pe = qq.get("pe_static")
                pb = qq.get("pb")
                if not pe or pe <= 0:
                    pe = None          # ETF/缺字段 腾讯回 0 → 显示 —
                if not pb or pb <= 0:
                    pb = None
                ystz = pf.get("ystz")
                peg = None
                if pe and pe > 0 and ystz and ystz > 0:
                    peg = pe / ystz
                    if peg > 50:      # 微利股静态PE数千 → PEG 无意义（同早报口径）
                        peg = None
                cells[_I_FUND0] = _f1(pe)
                cells[_I_FUND0 + 1] = _f2(pb)
                cells[_I_FUND0 + 2] = _pct(ystz)
                cells[_I_FUND0 + 3] = _pct(pf.get("sjltz"))
                cells[_I_FUND0 + 4] = _f1(pf.get("roe"))
                cells[_I_FUND0 + 5] = _f2(peg)
    except Exception as e:  # noqa: BLE001
        ops_note("fund_col_fail", "%s: %s" % (type(e).__name__, e))
        print("基本面列回填失败(整块显示—):", type(e).__name__, e)


def _table_lines(rows):
    """rows: [{name, code, cells(17)}] → 对齐文本表行(含表头/分隔线)。空列以 — 占位。
    17 = 距60日高/今日/所属ETF 3 + 趋势图谱/星后形态 2
        + 技术 7(RSI/SAR/MACD/OBV/粘合/换手/量比) + 趋势图 1 + 机构股 1 + 国家队 1
        + 合同(亿)/市值(亿)/周期做T 3（_annotate_contracts / _annotate_period 回填）+ 备注 1。"""
    if not rows:
        return []
    body = []
    for r in rows:
        body.append([str(r["name"] or ""), str(r["code"] or "")] + [c or "—" for c in (r["cells"] or [])])
    n = len(_TABLE_HEAD)
    widths = [_tw(_TABLE_HEAD[i]) for i in range(n)]
    for row in body:
        for i in range(n):
            widths[i] = max(widths[i], _tw(row[i]))

    def fmt(row):
        line = ""
        for i in range(n):
            cell = str(row[i])
            line += cell + " " * (widths[i] - _tw(cell))
            if i < n - 1:
                line += "  "
        return line.rstrip()

    out = [fmt(_TABLE_HEAD), fmt(["-" * w for w in widths])]
    out += [fmt(r) for r in body]
    return out


def _grid_lines(header, rows):
    """自定义表头段 → 显示宽度对齐的文本表行（含表头/分隔线）。"""
    head = [str(h) for h in (header or [])]
    if not head:
        return []
    body = [[str(c) if c is not None else "" for c in r] for r in (rows or [])]
    widths = [_tw(h) for h in head]
    for row in body:
        for i in range(len(head)):
            widths[i] = max(widths[i], _tw(row[i] if i < len(row) else ""))

    def fmt(row):
        line = ""
        for i in range(len(head)):
            cell = str(row[i] if i < len(row) else "")
            line += cell + " " * (widths[i] - _tw(cell))
            if i < len(head) - 1:
                line += "  "
        return line.rstrip()

    out = [fmt(head), fmt(["-" * w for w in widths])]
    out += [fmt(r) for r in body]
    return out


def _sec_fallback(sec):
    """分段 → 文本回退行（图片不可用时用；rows 形态走 _table_lines，body 形态走 _grid_lines）。"""
    title = sec.get("title") or ""
    if sec.get("body"):
        return [title] + _grid_lines(sec.get("header"), sec.get("body"))
    return [title] + _table_lines(sec.get("rows") or [])


_AF_CACHE = {}


def _tag_section(sec, target):
    """给分段打上页面归属 + 文本回退，供正文占位/降级共用。

    2026-12-08：**选股段（p1/p2）统一剔除 ST/退市票**（用户口径「无论如何都要过滤 ST」）；
    `b`（实仓镜像）不过滤——自己的持仓即使 ST 也必须看得见。
    """
    if target in ("p1", "p2") and isinstance(sec.get("rows"), list):
        # 2026-12-08：异动票（代理指标命中）名称后加 ❗（PC 侧用文字标；APK 可着色）
        try:
            from screen import abnormal_flag as _af
            _fl = _AF_CACHE.get("items")
            if _fl is None:
                import json as _json
                with open(_af.OUT, encoding="utf-8") as _f:
                    _fl = (_json.load(_f) or {}).get("items") or {}
                _AF_CACHE["items"] = _fl
            for r in sec["rows"]:
                c = str(_row_get(r, "code") or "")
                key = c if c.startswith(("sh", "sz", "bj")) else ("sh" + c if c[:1] in "69" else "sz" + c)
                hit = _fl.get(key) or _fl.get(c[-6:])
                _rname = str(_row_get(r, "name") or "")
                if hit and "❗" not in _rname and isinstance(r, dict):
                    r["name"] = _rname + "❗"
        except Exception:  # noqa: BLE001
            pass
        try:
            from util import stock_filter as _sf
            kept, drop = [], []
            for r in sec["rows"]:
                nm = str(_row_get(r, "name") or "")
                # 表行 name 可能带 "√DAG"/emoji 前缀，取前 12 字判断即可
                if _sf.is_st_name(nm[:12]):
                    drop.append(nm)
                    continue
                kept.append(r)
            if drop:
                sec["rows"] = kept
                sec["title"] = str(sec.get("title") or "").replace(
                    "）", "；已剔ST %d只）" % len(drop), 1)
        except Exception:  # noqa: BLE001
            pass
    sec["target"] = target
    if not sec.get("fallback"):
        sec["fallback"] = _sec_fallback(sec)
    return sec


def _readable_sec_lines(sec):
    """分段 → 微信正文可读行（逐只一行，不依赖等宽对齐）。

    2026-09-12 用户要求：正文必须带出完整表格信息（股票名/形态/技术指标/备注），
    而不是「见长图」占位。微信是比例字体，17 列对齐文本表会错乱（这也正是当初表格
    改发图片的原因），故这里改成「序号) 名称(代码) ｜ 列名 值 ｜ …」的逐只展开：
    信息与长图 / CSV / XLSX 逐列一致，空列与占位符（—/-）自动省略。
    兼容两种分段形态：`rows`（cells 对齐 _TABLE_HEAD[2:]）与 `body`（对齐 header）。
    """
    title = sec.get("title") or ""
    out = [title] if title else []

    def _kv(cells, head, start):
        pairs = []
        for j, c in enumerate(cells):
            v = str(c if c is not None else "").strip()
            if not v or v in ("—", "-", "nan"):
                continue
            h = str(head[start + j]) if 0 <= start + j < len(head) else ""
            pairs.append((h, v))
        # 2026-12-31：核心信号 MACD/KDJ/OBV/BOLL/VOL 优先列，其它保持原序
        if _IG_OK:
            pairs = _IG.priority_order([h for h, _ in pairs], [v for _, v in pairs])
        return [("%s %s" % (h, v)).strip() if h else v for h, v in pairs]

    def _head_line(i, name, code):
        name = (name or "").strip() or "?"
        code = (code or "").strip()
        return "%d) %s(%s)" % (i, name, code) if code and code != "—" else "%d) %s" % (i, name)

    rows = sec.get("rows")
    if rows:
        # 2026-12-16 修 AttributeError: 'list' object has no attribute 'get'
        # 根因：部分段的 rows 是 **19 列平铺 list**（from_records/from_table 的产物），
        # 不是 {name,code,cells} dict → r.get() 直接崩，整轮「选股轮异常」→ 该轮不推送。
        # 统一走 _row_get（已兼容 dict / list 两种行形态）。
        # list 行按本段 header 展开（19 列口径），dict 行按 _TABLE_HEAD 展开。
        _lhead = list(sec.get("header") or [])
        for i, r in enumerate(rows, 1):
            if isinstance(r, dict):
                cells = _kv(_row_get(r, "cells") or [], _TABLE_HEAD, 2)
            else:
                _lst = list(r or [])
                _lh = _lhead or []
                cells = _kv(_lst[2:], _lh, 2) if len(_lst) > 2 else []
            line = _head_line(i, _row_get(r, "name"), _row_get(r, "code"))
            out.append(line + ("  ｜ " + " ｜ ".join(cells) if cells else ""))
        return out

    body = sec.get("body")
    if body:
        head = list(sec.get("header") or [])
        same = head == _TABLE_HEAD
        for i, r in enumerate(body, 1):
            cells = [str(c) if c is not None else "" for c in r]
            if same and len(cells) >= 2:
                parts = _kv(cells[2:], head, 2)
                headline = _head_line(i, cells[0], cells[1])
            else:
                # 非统一 17 列表（如「组合纪律」两列）→ 直接「列名 值 ｜ …」，不加序号
                parts = _kv(cells, head, 0)
                headline = ""
            if headline and parts:
                out.append(headline + "  ｜ " + " ｜ ".join(parts))
            elif headline:
                out.append(headline)
            elif parts:
                out.append(" ｜ ".join(parts))
        return out

    return out or [title]


# ── 候选表格 → 图片（2026-09-08：微信 text 非等宽字体导致对齐表错乱 → 表格改发图片）──
TABLE_IMG_DIR = os.path.join(ROOT, "data", "round_tables")
_IMG_MARKS = (("🔒", "封板·"), ("🆕", "新·"), ("🟡", "流出·"))


def _name_cell_img(name):
    """名称前缀 emoji 标记 → 图片可渲染的文字标注（matplotlib 无 emoji 字形，会出豆腐块）。"""
    s = str(name or "")
    for k, r in _IMG_MARKS:
        s = s.replace(k, r)
    return s


def _rows_to_png(out_dir, title, rows, idx, note=None):
    """把统一 rows（{name,code,cells}）渲染成候选表格 PNG。

    成功返回图片路径；失败留痕并返回 None（调用方回退为文本表，不丢内容）。
    """
    try:
        from report import table_img as ti 
        os.makedirs(out_dir, exist_ok=True)
        body = []
        for r in rows:
            cells = [c or "—" for c in (r.get("cells") or [])]
            body.append([_name_cell_img(r.get("name") or ""),
                         str(r.get("code") or "")] + cells)
        path = os.path.join(out_dir, "_tbl_%s_%d.png" % (
            datetime.datetime.now().strftime("%Y%m%d_%H%M%S"), idx))
        ti.render_table(title, _TABLE_HEAD, body, path, note=note)
        return path
    except Exception as e:  # noqa: BLE001
        ops_note("table_png_fail", "%s: %s" % (type(e).__name__, e))
        print("候选表格渲染失败(回退文本表):", type(e).__name__, e)
        return None


def _rows_body(rows):
    """统一 rows({name,code,cells}) → 图片二维行数据（名称 emoji 标记转文字）。"""
    body = []
    for r in rows:
        cells = [c or "—" for c in (r.get("cells") or [])]
        body.append([_name_cell_img(r.get("name") or ""),
                     str(r.get("code") or "")] + cells)
    return body


def _sections_to_png(out_dir, title, sections, idx, note=None):
    """多段表格 → 单张 PNG（2026-09-10：DAG 段 + SmallTool 段合并，各自标题保留）。

    sections: [{"title": 分段标题, "rows": 统一rows}]，共用 _TABLE_HEAD；
    2026-09-11：页2 的低吸表/绿转红表列口径不同 → 支持 {"title","header","body"}
    直接给二维行数据（body 优先于 rows），各段可带自己的表头（图内各表仍独立）。
    成功返回图片路径；失败留痕并返回 None（调用方回退为文本表，不丢内容）。
    """
    try:
        from report import table_img as ti 
        os.makedirs(out_dir, exist_ok=True)
        pack = []
        for s in sections or []:
            if s.get("body"):
                pack.append({"title": s.get("title") or "",
                             "header": s.get("header") or _TABLE_HEAD,
                             "rows": [[("" if c is None else str(c)) for c in r]
                                      for r in s["body"]]})
            elif s.get("rows"):
                pack.append({"title": s.get("title") or "", "header": _TABLE_HEAD,
                             "rows": _rows_body(s.get("rows") or [])})
        if not pack:
            return None
        path = os.path.join(out_dir, "_tbl_%s_%d.png" % (
            datetime.datetime.now().strftime("%Y%m%d_%H%M%S"), idx))
        if len(pack) == 1:
            ti.render_table(pack[0]["title"], pack[0]["header"], pack[0]["rows"],
                            path, note=note)
        else:
            ti.render_multi_table(title, pack, path, note=note)
        return path
    except Exception as e:  # noqa: BLE001
        ops_note("table_png_fail", "%s: %s" % (type(e).__name__, e))
        print("候选合并表格渲染失败(回退文本表):", type(e).__name__, e)
        return None


def _norm_pos_txt(s):
    """归一化实仓文本：数字/价格/百分比→占位符、压缩空白，用于「变化指纹」。"""
    if not s:
        return ""
    s = re.sub(r"[-+]?\d+(?:\.\d+)?%?", "#", str(s))
    s = re.sub(r"\d{4}-\d{2}-\d{2}", "DATE", s)
    return re.sub(r"\s+", " ", s).strip()


def _pos_advice_sig(data):
    """实仓建议变化指纹：每笔(code, verdict, note模板) + 组合纪律条目。

    数字/价格波动不视为「变化」，只有 verdict/建议内容/纪律类型变化才触发展开。"""
    pos = data.get("positions") or []
    pf = data.get("portfolio") or {}
    parts = []
    for p in pos[:8]:
        parts.append("|".join((p.get("code", ""), p.get("verdict", ""),
                               _norm_pos_txt(p.get("note", "")))))
    for a in (pf.get("alerts") or []):
        parts.append("A|" + _norm_pos_txt(a))
    return "\n".join(parts)


def _pos_advice_lines(data):
    """构造实仓建议完整段落（组合纪律 + 逐笔，含个股画像柔性结论）。无实仓返回 []。"""
    pos = data.get("positions") or []
    if not pos:
        return []
    pf = data.get("portfolio") or {}
    lines = []
    if pf and pf.get("alerts"):
        lines.append("⚠️ 组合纪律(持仓%d只 整体%+.1f%%):" % (pf["n"], pf["pnl_pct"]))
        lines.extend("  " + a for a in pf["alerts"])
    verdicts = {"止损警戒": "🔴", "减仓警戒": "🟠", "减仓应对": "🟠", "加仓候选": "🟢",
                "持有": "🟡", "持有观察": "⚪", "数据不足": "⚪"}
    body = []
    try:
        try:
            from util import account_labels as _AL 
        except ImportError:
            import importlib
            _AL = importlib.import_module("smalltools.util.account_labels")
    except Exception:
        _AL = None
    _items = sorted(pos[:8], key=lambda x: str(x.get("account") or "main"))
    _last_acc = None
    for p in _items:
        _acc = str(p.get("account") or "main")
        if _acc != _last_acc:
            body.append("【%s】" % _account_label(_acc))
            _last_acc = _acc
        pnl = ("%+.1f%%" % p["pnl_pct"]) if p["pnl_pct"] is not None else "-"
        warn = " [SAR刚翻绿%d天]" % p["sar_warn"] if p.get("sar_warn") else ""
        note = p.get("note") or ""
        tech = p.get("tech") or ""
        row = "  %s %s%s %s %s 盈亏%s" % (
            verdicts.get(p["verdict"], "⚪"), p["verdict"], warn,
            p.get("name", ""), p.get("code", ""), pnl)
        if tech:
            row += "  | " + tech
        if note:
            row += " " + note
        body.append(row)
    lines.extend(body)
    return lines


# 2026-09-28：账户（「工作台-持仓」各 tab）显示名；未登记的直接用 id（ID1 / D2…）
def _account_label(acc):
    """2026-11-06：账户显示名统一走 _account_labels（读 holdings_accounts.json），       不再写死 main/quant_auto 两个汉字标签，PC 新增账户也能同步。"""
    try:
        try:
            from util import account_labels as _AL 
        except ImportError:
            import importlib
            _AL = importlib.import_module("smalltools.util.account_labels")
        return _AL.label(acc)
    except Exception:
        try:
            from util import account_labels as _AL2 
            return _AL2.FALLBACK.get(str(acc), str(acc))
        except Exception:
            return str(acc)

# 2026-09-28：本轮「ETF 全行业扫描」命中票（SAR 绿转红低吸口径），
# 供 _push_etf_scan_quant() 同步到 APK「量化精选」Tab（此前该 Tab 只有主线选出的票）。
_LAST_ETF_SCAN = []


def _acct_pnl(gpos):
    """单账户整体盈亏%（按持仓市值加权；成本/现价缺失的票跳过）。"""
    cost_mv = cur_mv = 0.0
    for p in gpos:
        try:
            q = float(p.get("qty") or 0)
            c = float(p.get("avg_buy_price") or 0)
            cur = float(p.get("current_price") or 0)
        except (TypeError, ValueError):
            continue
        if q > 0 and c > 0 and cur > 0:
            cost_mv += q * c
            cur_mv += q * cur
    if cost_mv <= 0:
        return None
    return (cur_mv / cost_mv - 1) * 100


def _pos_img_sections(data, cache):
    """实仓镜像 → 合并图分段（**按账户分批**的逐笔建议表 + 组合纪律表）。2026-09-11 Item4。

    2026-09-28 用户需求（分批）：「工作台-持仓」各 tab（apk精选=main / pc精选=quant_auto /
    ID1…）是**各自独立的实仓镜像**，不再混成一池——按 account 分组各出一段，
    段标题带账户名 + 该账户整体盈亏。账户来自 APK 上传的 real_positions.account_id，
    老包无该字段时统一归 main（单段，行为与改造前完全一致）。

    2026-09-12 三次定稿（用户确认）：逐笔表与五段候选**完全同一套 16 列表头**
    （名称/代码 / 距60日高 / 今日 / 所属ETF / 趋势图谱 / 星后形态 / 技术7列 / 趋势图 / 备注），
    2026-09-12 四次定稿：随全局升为 17 列（新增「机构股」列），仍与五段候选逐列对齐；
    使页3 实仓与页1/页2 五段候选在同一张长图 / 同一份 CSV 里逐列直接横向对比；
    原前置的「建议 / 盈亏%」两列并入「备注」格（信息不丢、列数与候选一致）。
    组合纪律/整体盈亏另起一段（项目/说明）。无实仓返回 []。
    """
    pos = data.get("positions") or []
    if not pos:
        return []
    pf = data.get("portfolio") or {}
    shown = pos[:12]
    tagmap = _etf_tags([(p.get("code") or "")[-6:] for p in shown])
    # 2026-10-12: 按选股周期分批为 短线/中线/长线/未设周期 三个子表
    def _plbl(pp):
        v = str(pp.get("period_type") or pp.get("period") or "").strip()
        if v in ("短线","短","short","S","s"): return "短线"
        if v in ("中线","中","mid","M","m"): return "中线"
        if v in ("长线","长","long","L","l"): return "长线"
        return "未设周期"
    groups = {}
    for pp in shown:
        groups.setdefault(_plbl(pp), []).append(pp)
    _porder = ["短线","中线","长线","未设周期"]
    secs = []
    for key in _porder:
        gpos = groups.get(key)
        if not gpos: continue
        label = key
        grp_pnl = _acct_pnl(gpos)
        rows = []
        for p in gpos:
            sid = p.get("secid") or p.get("code") or ""
            snaps = _find_cache_snaps(cache, sid) if cache else []
            tag = p.get("verdict") or "-"
            if p.get("sar_warn"):
                tag += "·SAR绿%d日" % p["sar_warn"]
            pnl = ("%+.1f%%" % p["pnl_pct"]) if p.get("pnl_pct") is not None else "-"
            # 「建议 / 盈亏%」并入备注格（2026-09-12 三次定稿：不再单开两列，保列口径统一）
            note = "建议:%s 盈亏:%s" % (tag, pnl)
            if (p.get("note") or "").strip():
                note += " " + str(p["note"]).strip()
            cells = _unified_cells(snaps, tech=p.get("tech") or "", note=note,
                                   etf_tag=tagmap.get((p.get("code") or "")[-6:], ""),
                                   note_cap=48, inst=_inst_cell(p.get("code")),
                                   nat=_nat_cell(p.get("code")))
            rows.append([p.get("name") or "", p.get("code") or ""] + cells)
        secs.append({
            "title": "💼 实仓·" + label + ("（" + str(len(gpos)) + "只" + (" 整体" + format(grp_pnl, "+.1f") + "%" if grp_pnl is not None else "") + "）") + "逐笔建议（17 列，账户在备注格）",
            "header": _TABLE_HEAD, "body": rows, "target": "p3",
            "fallback": ["💼 实仓·%s 建议变化 ↓" % label] +
                        ["  %s(%s) %s" % (p.get("name") or "", p.get("code") or "",
                                          p.get("verdict") or "") for p in gpos]})
    disc = []
    if pf.get("pnl_pct") is not None:
        disc.append(["组合整体", "持仓%d只 整体%+.1f%%" % (
            pf.get("n", len(pos)), pf["pnl_pct"])])
    for a in (pf.get("alerts") or [])[:5]:
        disc.append(["组合纪律", str(a)])
    if disc:
        secs.append({"title": "◆ 组合纪律与整体（实仓镜像）",
                     "header": ["项目", "说明"], "body": disc, "target": "p3",
                     "fallback": ["◆ 组合纪律"] + ["  " + str(a)
                                                  for a in (pf.get("alerts") or [])]})
    return secs


def _append_pos_block(lines, data):
    """实仓段内嵌选股消息：与上轮指纹相同 → 仅一行概要；不同 → 展开完整建议。

    2026-09-06 用户决策：盘中轮不再单独推实仓独立消息，改为随每轮选股消息
    「有变化才推」——评估每轮都在跑，结论无变化不刷屏，有变化才展开详情。"""
    pos = data.get("positions") or []
    if not pos:
        return
    pf = data.get("portfolio") or {}
    pnl_all = pf.get("pnl_pct") if pf else None
    sig = _pos_advice_sig(data)
    rhythm = _load_rhythm()
    changed = sig and sig != (rhythm.get("pos_sig") or "")
    lines.append("")
    if changed:
        lines.append("💼 实仓·建议变化 ↓")
        lines.extend(_pos_advice_lines(data))
        rhythm["pos_sig"] = sig
        _save_rhythm(rhythm)
    else:
        lines.append("💼 实仓 %d只 整体%s · 建议与上轮一致，无新操作" % (
            len(pos), ("%+.1f%%" % pnl_all) if pnl_all is not None else "-"))


def _intel_lines(max_age_min=150):
    """盘中轮正文·最新情报前导：读 last_scan.json（情报扫描每 10 分钟刷新）。

    快照缺失/过旧(>max_age_min)/时钟超前时返回空（盘外或未启动不误报）。
    只做「展示参考」，不改动选股结果。返回页面行列表(含空行分隔)。
    """
    try:
        with open(APK_SCAN_FILE, encoding="utf-8") as f:
            snap = json.load(f)
    except (OSError, ValueError):
        return []
    ts = (snap.get("ts") or "").strip()
    try:
        t = datetime.datetime.strptime(ts, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return []
    age = (datetime.datetime.now() - t).total_seconds()
    if not (0 <= age <= max_age_min * 60):
        return []
    parts = []
    rot = snap.get("rotation") or []
    if rot:
        toks = []
        for r in rot[:3]:
            s = "%s%+.1f%%" % (r.get("industry", ""), float(r.get("sec_mom") or 0))
            if r.get("catalyst"):
                s += "[催化]"
            toks.append(s)
        if toks:
            parts.append("轮动:" + " ".join(toks))
    news = snap.get("news") or []
    for n in news[:1]:
        ttl = (n.get("title") or "").strip()
        if ttl:
            parts.append("快讯:" + (ttl[:44] + ("…" if len(ttl) > 44 else "")))
    reps = snap.get("reports") or []
    if reps:
        toks = []
        for o in reps[:3]:
            nm = o.get("org") or "?"
            cnt = o.get("count")
            toks.append(nm + ("%d篇" % cnt if cnt else ""))
        if toks:
            parts.append("研报:" + "、".join(toks))
    extra = _daily_intel_lines()
    if not parts and not extra:
        return []
    out = [""]
    if parts:
        out += ["📡 最新情报 %s" % ts[11:16], "  " + " | ".join(parts)]
    out += extra
    return out


def _reversal_patterns_lines(asof=None, max_lines=8):
    """2026-09-16 用户需求：「底部反转形态」抄底参考（双锤子/早晨之星/吞没/岛形/V形/圆弧底）。

    区别于 _oversold_alert（接飞刀预警，仍在阴跌）—— 本工具给「形态反转确认」，
    是真正可抄底的候选。读 smalltools/_reversal_patterns.scan 出 TopN。
    """
    try:
        from signals import reversal_patterns as rp 
        from kline import kline_store as _kline_store 
        # 2026-09-16：load_store 已带 mtime 单例缓存，此处不额外传 store 也几乎零成本
        store = _kline_store.load_store_sanitized()[0]   # 2026-11-20：形态扫描消毒(脏high污染振幅/dd60)
        rows = rp.scan(store, asof=asof or _today_str(), top=max_lines)
    except Exception as e:
        return ["🔁 底部反转形态：扫描失败(%s)" % (type(e).__name__, e)]
    if not rows:
        return ["🔁 底部反转形态：无形态命中（score<3.0）"]
    lines = ["🔁 底部反转形态扫描(%d只·score≥3.0·可抄底)" % len(rows)]
    for r in rows[:max_lines]:
        lines.append("  · %s %s 现价%.2f 60日%+.1f%% %s"
                     % (r["code"], r["name"][:8], r["close"], r["dd60"], r["label"]))
    return lines


def _macro_events_lines(asof=None):
    """2026-09-16 用户需求：08:00 盘前/15:10 收盘推送增加宏观事件行（加息/战争/石油/出口管制等）。

    数据源 = app/src/main/assets/macro_events/event_library.json（_event_kb.active_events）。
    按事件 direction（+1 利好 / -1 利空）+ magnitude 加权排序，取 Top 5。
    """
    try:
        from news.event_kb import active_events
        events = active_events(asof or _today_str())
    except Exception:
        return []
    if not events:
        return []
    bull, bear = [], []
    for ins, t in events:
        try:
            mag = float(ins.get("magnitude", 1.0))
        except (TypeError, ValueError):
            mag = 1.0
        end = ins.get("end") or ""
        end_short = end[5:] if len(end) >= 10 else ""
        # direction 写在 t 顶层（-1 利空 / +1 利好）
        d = int(t.get("direction") or 0)
        name = t.get("name") or ins.get("event") or "?"
        item = "[%s·%s]%s" % (mag, end_short, name)
        if d > 0:
            bull.append(item)
        elif d < 0:
            bear.append(item)
    lines = ["🌐 活跃宏观事件（窗口期内·影响板块）"]
    if bull:
        lines.append("  📈 利好（" + str(len(bull)) + "）: " + " | ".join(bull[:3]))
    if bear:
        lines.append("  📉 利空（" + str(len(bear)) + "）: " + " | ".join(bear[:3]))
    # 等待窗口事件（magnitude ≤ 0.7 或短窗口）单独标注
    wait = []
    for ins, t in events:
        mag = float(ins.get("magnitude", 1.0) or 0)
        end = ins.get("end") or ""
        start = ins.get("start") or ""
        if mag <= 0.7 and end[:7] == start[:7]:
            wait.append(t.get("name") or ins.get("event") or "?")
    if wait:
        lines.append("  ⏰ 待观察: " + " | ".join(wait[:2]))
    return lines


def _daily_intel_lines(max_age_min=480):
    """08:00/09:00 每日节奏情报前导：宏观 → 利好利空板块 → 候选（同日有效）。

    数据源 data/daily_intel.json（daily_intel.py 产出）。只做展示参考，不改选股结果。
    """
    try:
        with open(DAILY_INTEL_FILE, encoding="utf-8") as f:
            it = json.load(f)
    except (OSError, ValueError):
        return []
    ts = (it.get("ts") or "").strip()
    try:
        t = datetime.datetime.strptime(ts, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return []
    age = (datetime.datetime.now() - t).total_seconds()
    if not (0 <= age <= max_age_min * 60):
        return []
    boards = it.get("boards") or []
    out = ["", "🌍 每日节奏情报 %s（%s）" % (ts[11:16], it.get("slot") or "")]
    bulls = [b for b in boards if b.get("side") == "利好"][:4]
    bears = [b for b in boards if b.get("side") == "利空"][:3]
    if bulls:
        out.append("  🟢利好: " + " ".join("%s(%s)" % (b.get("board"), b.get("strength"))
                                         for b in bulls))
    if bears:
        out.append("  🔴利空: " + " ".join("%s(%s)" % (b.get("board"), b.get("strength"))
                                         for b in bears))
    picks = it.get("picks") or []
    if picks:
        out.append("  ⭐候选: " + " ".join(
            "%s%s" % (p.get("name"), ("%+.1f%%" % p["pct"]) if p.get("pct") is not None else "")
            for p in picks[:6]))
    return out


_BIG_IDX = (("sh000001", "上证"), ("sh000688", "科创50"), ("sh000300", "沪深300"))


def _etf_index_cache():
    """ETF/指数缓存（沪深300 在 _etf_cache.json，PC 全量池 cache 无）懒加载。"""
    if not hasattr(_etf_index_cache, "_d"):
        try:
            with open(os.path.join(ROOT, "data", "cache", "_etf_cache.json"), encoding="utf-8") as f:
                _etf_index_cache._d = json.load(f)
        except (OSError, ValueError):
            _etf_index_cache._d = {}
    return _etf_index_cache._d


# ETF 低位 usecase 当日发布物（_etf_publish.py 产出，含 gate + signal_today + approach）
ETF_LIVE_FILE = os.path.join(ROOT, "data", "picks", "etf_live_picks.json")


def _etf_table_rows():
    """ETF 低位低吸当日命中 → 并入推送候选表（2026-09-10）。

    数据源 data/picks/etf_live_picks.json = _etf_publish.py 跑 etf_dip usecase 产出，
    与 APK ETF 页同源；signal_today 为空 → ([], "")，调用方不建段。
    统一 17 列（2026-09-12 四次定稿）单元格映射（ETF 无「均线粘合/所属ETF」口径，置空）：
      距60日高/今日/趋势图谱/星后形态/趋势图←由日K现算（与股票段同口径）；趋势图谱若未命中
      十字星口径，则改用引擎发布的跌后K形态 kline，趋势图为 — 时用 trend 方向回填 ·
      RSI←rsi6 · SAR/MACD/OBV←引擎发布值 · 换手/量比←复用 _tech_cells 同口径 ·
      备注←回撤60（原放段标题，现按统一列放行内）。
    """
    try:
        with open(ETF_LIVE_FILE, encoding="utf-8") as f:
            live = json.load(f)
    except (OSError, ValueError):
        return [], ""
    picks = live.get("signal_today") or []
    if not picks:
        return [], ""
    gate = live.get("gate") or {}
    cache = _etf_index_cache()
    rows = []
    for it in picks:
        code = it.get("code") or ""
        snaps = _find_cache_snaps(cache, code)
        tc = _tech_cells("", snaps)          # [RSI, SAR, MACD, OBV, 粘合, 换手, 量比]
        rsi = it.get("rsi6")
        if isinstance(rsi, (int, float)):
            tc[0] = "%.0f" % rsi
        tc[1] = it.get("sar") or tc[1]
        tc[2] = it.get("macd") or tc[2]
        tc[3] = it.get("obv") or tc[3]
        dd = it.get("dd60")
        note = "回撤60 " + (("%.1f%%" % dd) if isinstance(dd, (int, float)) else "—")
        cells = _unified_cells(snaps, tech_cells=tc, note=note, inst=_inst_cell(code),
                               nat=_nat_cell(code))
        # 趋势图谱：日K现算未命中（趋势图谱/星后形态均空）时，改用引擎发布的跌后K形态；
        # 趋势图若因日K不足落到 — 而引擎给了方向，则用「方向+标签」回填（信息不丢）。
        # 2026-09-16 修复：原硬编码 cells[3]/cells[12] 是 17 列时代的下标，
        # 扩到 KDJ/BOLL/VOL/主力成本 后错位（趋势方向曾被填进「换手」列）→ 改动态下标。
        _i_graph = _TABLE_HEAD.index("趋势图谱") - 2
        _i_chart = _TABLE_HEAD.index("趋势图") - 2
        if not cells[_i_graph] and (it.get("kline") or ""):
            cells[_i_graph] = str(it["kline"])
        tr = str(it.get("trend") or "")
        if tr and cells[_i_chart] in ("", "—"):
            cells[_i_chart] = {"上涨": "↑", "下跌": "↓"}.get(tr, "→") + tr
        rows.append({
            "name": "·" + (it.get("name") or code),
            "code": code[2:] if code[:2] in ("sh", "sz", "bj") else code,
            "cells": cells,
        })
    if not rows:
        return [], ""
    # 字号兼容：Microsoft YaHei 无 U+2713/U+2717 字形（渲染会缺字告警）→ 用 √ / ×
    title = "🎯 ETF 低位低吸·当日命中(%d只) ｜ 沪深300门控:%s" % (
        len(rows), "多头√" if gate.get("ok") else "空头×")
    dds = [it.get("dd60") for it in picks if isinstance(it.get("dd60"), (int, float))]
    if dds:
        title += " ｜ 回撤60 " + ",".join("%.1f%%" % d for d in dds)
    return rows, title


def _big_board_lines(cache, asof):
    """三指数（上证/科创50/沪深300）大盘速览 + 大方向建议。

    守护早盘/盘中推送页1 使用：给选股提供"大盘大方向"指导——
    - 指数日涨跌、5/20 日强弱、连续涨跌天数
    - 依据 _dip_rebound_stat 统计给出操作方向提示（超跌抄底/顺势/震荡防守）
    """
    etf = _etf_index_cache()
    snaps_map = {}
    for code, _ in _BIG_IDX:
        e = ((cache or {}).get(code) or {}).get("snaps") or []
        if not e:
            e = (etf.get(code) or {}).get("snaps") or []
        snaps_map[code] = e
    meta = []
    row_parts = []
    for code, disp in _BIG_IDX:
        snaps = snaps_map.get(code) or []
        if not snaps:
            continue
        dts = [s["date"] for s in snaps]
        stale = False
        if asof not in dts:
            past = [d for d in dts if d <= asof]  # 数据滞后时取最近可用交易日
            if not past:
                continue
            i = dts.index(past[-1])
            stale = True
        else:
            i = dts.index(asof)
        if i < 1:
            continue
        s = snaps[i]
        chg = s.get("changePct")

        def pct_n(n):
            return (s["close"] / snaps[i - n]["close"] - 1) * 100 if i >= n and snaps[i - n].get("close") else None

        p5, p20 = pct_n(5), pct_n(20)
        streak = 0
        if (chg or 0) >= 0:
            for j in range(i, max(i - 10, -1), -1):
                if (snaps[j].get("changePct") or 0) >= 0:
                    streak += 1
                else:
                    break
        else:
            for j in range(i, max(i - 10, -1), -1):
                if (snaps[j].get("changePct") or 0) < 0:
                    streak -= 1
                else:
                    break
        meta.append({"disp": disp, "chg": chg, "p5": p5, "p20": p20, "streak": streak})
        disp_tail = "~%s" % s["date"][5:].replace("-", "/") if stale else ""
        row_parts.append("%s%.0f(%+.1f%%)%s" % (disp, s["close"], chg or 0, disp_tail))
        if streak >= 3 or streak <= -3:
            row_parts[-1] += ("连涨%d" % streak) if streak > 0 else ("连跌%d" % -streak)
    if not row_parts:
        return []
    lines = ["📊 大盘(%s): %s" % (asof, " ".join(row_parts))]
    strong = " ".join("%s 5日%+.1f/20日%+.1f" % (m["disp"], m["p5"] or 0, m["p20"] or 0) for m in meta)
    lines.append("   强弱(5日/20日) %s" % strong)
    # ── 技术面明细 + 关键点（2026-09-13 新增）────────────────────────────
    # 用户要求：大盘总结不能只有涨跌幅，要和个股表同口径给出
    # RSI / SAR / MACD / OBV / 均线粘合 / 量比 / 趋势图，并对 MACD 顶/底背离、
    # 锤子线等**关键点**单独点名（这些点往往就是买卖决策点）。
    try:
        from signals import technicals as _T 
        tech_parts, key_parts, comments = [], [], []
        for code, disp in _BIG_IDX:
            sl = [s for s in (snaps_map.get(code) or []) if (s.get("date") or "") <= asof]
            if len(sl) < 60:
                continue
            brief = _T.index_brief(sl, name=disp)
            if brief:
                tech_parts.append(brief)
            d = _T.macd_divergence(sl)
            p = _T.patterns(sl)
            if d:
                key_parts.append("%s %s(%s·%s｜对比%s)" % (
                    disp, "MACD底背离" if d["kind"] == "bottom" else "MACD顶背离",
                    "跨级" if d.get("level") == "cross" else "就近",
                    "柱" if d.get("by") == "hist" else "DIF", d["p1"]))
                if d["kind"] == "bottom":
                    if p.get("hammer"):
                        comments.append("底背离+锤子线：动能衰竭且下影有承接，"
                                        "可小仓左侧试探（止损设该K线最低点下方，放量阳线再加）；"
                                        "★指数1600根回测该组合无显著超额，仅作观察不作依据")
                    else:
                        comments.append("底背离但未现承接K线：动能衰竭≠止跌，等确认再动"
                                        "（★指数回测底背离无显著超额，勿单用）")
                else:
                    comments.append("顶背离：涨势动能衰竭，勿追高，反弹逢高减仓")
            if p.get("hammer"):
                key_parts.append("%s 锤子线(%s)" % (
                    disp, "缩量" if p.get("shrink") else "量比%.1f" % (p.get("vol_ratio") or 0)))
        if tech_parts:
            lines.append("   技术面: " + "  ｜ ".join(tech_parts))
        if key_parts:
            lines.append("   ⚠ 关键点: " + " ； ".join(key_parts))
        if comments:
            lines.append("   ↳ " + " ； ".join(dict.fromkeys(comments)))
    except Exception:
        pass
    # 大方向建议（依据回溯统计）
    deep = [m for m in meta if (m["p5"] or 0) <= -6]
    down3 = [m for m in meta if (m["streak"] or 0) <= -3]
    up4 = [m for m in meta if (m["streak"] or 0) >= 4]
    bull20 = [m for m in meta if (m["p20"] or 0) >= 6]
    bear20 = [m for m in meta if (m["p20"] or 0) <= -6]
    if deep:
        tip = "⚠️ 大盘5日跌幅≥6% 处超跌区：跌透热门龙头(前60日强+自身连跌)左侧抄底窗口，持2-3日胜率约6成(2015-26统计)"
    elif down3:
        tip = "🟡 指数连跌%d日：跌得越深反弹概率越高(连跌≥4后5日胜率约7成)，可低吸前期热门+已连跌的龙头，暂避追高" % (-down3[0]["streak"])
    elif up4:
        tip = "🔴 指数连涨%d日 顺势强势：主攻热门主线(量价配合)，勿追已大涨高位股" % up4[0]["streak"]
    elif bull20:
        tip = "🔴 中期多头(20日≥6%)：顺势选强势主线，回调缩量低吸为主"
    elif bear20:
        tip = "🟢 中期空头(20日≤-6%)：轻仓防守，仅做超跌反弹(热门跌透龙头快进快出)"
    else:
        tip = "🟡 震荡：精选个股——非牛市只惩罚不追强；优先均线粘合+缩量企稳/超跌热门龙头"
    lines.append("   大方向: %s" % tip)
    # 2026-09-13：上面的反弹统计（_dip_rebound_stat）是按主板/权重样本统计的，
    # 不能直接套到高波动的科创50 —— 1600 根回测显示其「连跌≥4」后 5/10/20 日
    # 胜率仅 47/45/36%、均为负超额。命中时显式提示，避免误导。
    kc = [m for m in meta if m["disp"] == "科创50"]
    if kc and (kc[0]["p20"] or 0) <= -6:
        lines.append("   ↳ 注：科创50 已 20日%+.1f%%，上述反弹统计不适用该指数"
                     "（回测 5/10/20日胜率47/45/36%%，负超额），需放量收复5日线再谈"
                     % (kc[0]["p20"] or 0))
    # 2026-09-28 变盘信号（涨停/跌停密度，与 usecase_pipeline._limit_stats_node 同构）：
    #   运行期实时算 asof 当日密度（永远最新行情）；bias 由 limit_stats.py --sweep
    #   4555 交易日分档回测得出（panic→未来反弹概率高；euphoria→动量延续不逆向减仓）。
    try:
        from stats.limit_stats import signal_from_cache
        _ls = signal_from_cache(cache, asof)
        if _ls:
            _up, _dn = _ls.get("up"), _ls.get("dn")
            _up_pct, _dn_pct = _ls.get("up_pct"), _ls.get("dn_pct")
            _bias = _ls.get("bias")
            if _bias == "buy_dip":
                lines.append("   🔻 变盘信号：跌停 %s只(%.1f%%) 恐慌 → 未来反弹概率高，"
                             "偏向低吸/超跌反弹（放松止损）" % (_dn, _dn_pct))
            elif _bias == "euphoria":
                lines.append("   🔺 变盘信号：涨停 %s只(%.1f%%) 亢奋 → 动量延续，"
                             "保持中性不逆向减仓" % (_up, _up_pct))
            else:
                lines.append("   🔶 变盘信号：涨停 %.1f%% / 跌停 %.1f%% → 常态，无极端信号"
                             % (_up_pct, _dn_pct))
    except Exception:
        pass
    return lines


def _load_intraday_dag(expect=None):
    """当日主线 DAG：取「最新有效」的今日结果（盘中快照 / 收盘定格），避开 T-1 定格。

    2026-09-11 修「当日选股整天不变」：盘中各轮此前只读 dag_screen_latest.json
    （15:00 收盘定格才有当日结果），于是 09:30-14:30 一整天显示的都是一份 T-1 结果。
    现改为同时读取 dag_screen_lunch.json（盘中实时快照）与 dag_screen_latest.json
    （收盘定格），只保留 asof=今日 且有 result 的文件，并按文件修改时间取最新的。
    这样 11:31 午餐快照后优先用午餐快照；15:00 收盘定格后定格文件更新，自动切到
    收盘结果；盘中每 30 分钟刷新的快照也会自动覆盖旧快照。文件缺一或损坏静默跳过。

    2026-09-13 增 [expect]：期望的 asof，默认今日。**盘中/收盘实时不动**（严格今日）；
    仅当盘外回放（收盘复盘 publish_close_round / 历史回放）时由调用方传入报告自身的
    asof —— 否则复盘永远卡在「今日无结果」，主线段恒显示「今日无命中」，
    与同一份报告里的 smalltool 段（同 asof）自相矛盾。
    """
    today = expect or datetime.date.today().isoformat()
    candidates = []
    for f in (DAG_LUNCH_FILE, DAG_SCREEN_FILE):
        try:
            with open(f, encoding="utf-8") as fh:
                dag = json.load(fh)
        except (OSError, ValueError):
            continue
        if not isinstance(dag, dict) or not (dag.get("result") or {}):
            continue
        # 两个文件都必须是今日结果；latest 在 15:00 前可能是 T-1 定格，不能误用
        if dag.get("asof") != today:
            continue
        try:
            mtime = os.path.getmtime(f)
        except OSError:
            mtime = 0
        candidates.append((mtime, dag))
    if not candidates:
        return None
    candidates.sort(key=lambda x: x[0], reverse=True)
    return candidates[0][1]


def _panic_dip_section(cache, asof, ctx=None):
    """恐慌日抄底 dip_buy：大盘门控触发时跑 dip_buy usecase 取热门跌透龙头，渲染成推送段。
    非恐慌日门控关闭 → 返回 None（不影响三周期主线）。与 APK usecase_screen.py 同源(UseCaseRunner)。
    统计支撑：2015→今 恐慌/连跌后反弹概率抬升（龙头子集 H2/H3 胜率 60-68%）。"""
    if not cache:
        return None
    try:
        up = _up_module()
        runner = up.UseCaseRunner("dip_buy", cache=cache, asof=asof, period="ultra_short")
        res = runner.run(with_stages=True)
    except Exception:  # noqa: BLE001
        return None
    stages = res.get("stages") or {}
    gate = stages.get("n_dip_gate") or {}
    if not gate.get("ok"):
        return None
    # 2026-12-26 改版：抄底前置闸 = 三类买点（恐慌 / 左侧共振 / 右侧确认）任一成立
    try:
        from market import buy_point_signal as _BPS
        _dip_ok, _idx = _BPS.gate_ok(store=cache, asof=asof)
        if not _dip_ok:
            print("[抄底] 三类买点闸未通过：%s → 跳过抄底段" % (_idx or {}).get("note", ""))
            return None
    except Exception as _e:  # noqa: BLE001
        print("[抄底] 三类买点闸读取失败(%s) → 保守跳过" % str(_e)[:60])
        return None
    sig = stages.get("n_dip_signal") or {}
    rows = sig.get("rows") or []
    if not rows:
        return None
    exitp = stages.get("n_dip_exit") or {}
    exit_info = exitp.get("exit") or {}
    out_rows = []
    for r in rows:
        code = r.get("code", "")
        snaps = _find_cache_snaps(cache, code)
        dip_note = ("恐慌抄底·连跌%d天·今日%+.1f%%·近期动量%s%.1f%%·距峰值回撤%.1f%%"
                    % (r.get("streak", 0), r.get("today_drop", 0) or 0,
                       "强+" if (r.get("mom20", 0) or 0) >= 0 else "弱", r.get("mom20", 0) or 0,
                       r.get("dd_peak", 0) or 0))
        out_rows.append({
            "name": "🔻" + (r.get("name") or code),
            "code": code[2:] if code[:2].lower() in ("sh", "sz", "bj") else code,
            "cells": _unified_cells(snaps, tech="", note=dip_note,
                                    etf_tag="", inst=_inst_cell(code), nat=_nat_cell(code))})
    strat = exitp.get("strategy") or "恐慌日抄底 dip_buy"
    tp = exit_info.get("tp"); sl = exit_info.get("sl"); hold = exit_info.get("hold")
    if tp is not None:
        strat += "（止盈+%.1f%%/止损%.1f%%/持有≤%s日）" % (tp, sl, hold)
    bp_label = str((_idx or {}).get("label") or "买点")
    return _tag_section({
        "title": "🔻 抄底买点·%s（%d只·%s）" % (bp_label, len(out_rows), (_idx or {}).get("note") or gate.get("note", "")),
        "rows": out_rows, "note": strat}, "p1")


_NEW_STRATEGY_CACHE = {"asof": None, "res": None}


def _new_strategy_section(asof):
    """🐉 龙头/连板战法候选段（2026-11-07 用户授权「有正向立即落盘」）。

    docs §50 同窗口验证：龙头「真龙头+开盘溢价≤1%」+3% 命中 81.8%
    （对全池基准 +29.2pp）、连板 1 板 +15.0pp，而现有推送主链 -21.3pp。
    本段按 `_useful_cols.COLS` **19 列统一口径**出表，作为新增战法接入主链的
    展示出口；不自动生成订单（自动下单仍走 PC 主算主链，避免双端口径漂移）。

    数据源优先当日 `data/dragon_head.json`；非当日才离线重放一次
    `_dragon_head.pick(with_quote=False)` 并落盘（同日内存缓存，零网络、零重复算）。
    """
    import json
    from util import useful_cols as uc 
    path = os.path.join(os.path.dirname(HERE), "data", "dragon_head.json")
    day = str(asof or "")[:10]
    res = None
    try:
        if os.path.exists(path):
            d = json.load(open(path, encoding="utf-8"))
            # 非交易日 / 周末沿用「最近一个交易日」缓存（最多 5 个自然日），
            # 避免 asof 与今日不等就每轮重放 10 秒的龙头面板。
            _ca = str(d.get("asof") or "")[:10]
            _fresh = bool(_ca) and _ca >= (
                datetime.date.today() - datetime.timedelta(days=5)).isoformat()
            if _fresh and (d.get("short_picks") or []):
                res = d
    except Exception:  # noqa: BLE001
        res = None
    if res is None:
        if _NEW_STRATEGY_CACHE["asof"] == day and _NEW_STRATEGY_CACHE["res"]:
            res = _NEW_STRATEGY_CACHE["res"]
        else:
            from dragon import dragon_head as dh 
            res = dh.pick(date=day, with_quote=False)
            _NEW_STRATEGY_CACHE.update(asof=day, res=res)
            try:
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(res, f, ensure_ascii=False, indent=2, default=str)
            except Exception:  # noqa: BLE001
                pass
    picks = (res or {}).get("short_picks") or []
    if not picks:
        return None
    recs = []
    for x in picks:
        low = float(x.get("low_buy") or 0)
        close = round(low / 0.97, 2) if low > 0 else None
        recs.append({
            "名称": x.get("name") or str(x.get("code") or "")[-6:],
            "代码": str(x.get("code") or ""),
            "分段/来源": "龙头战法",
            "板块": x.get("sector") or "",
            "周期": "短线",
            "入选价": close,
            "低吸": low or None,
            "高抛": None,
            "振幅%": x.get("amp"),
            "仓位建议/止损": "%s / 止损 %s" % (x.get("plan") or "—", x.get("stop") or "—"),
            "入选理由": "%s｜龙头分%s｜连板%s" % (
                x.get("kind") or "—", x.get("adj"), x.get("streak")),
            "备注": x.get("notes") or "",
        })
    header, rows = uc.from_records(recs, section="龙头战法", extra_to_note=True)
    if not rows:
        return None
    phase = ((res or {}).get("emotion") or {}).get("phase") or "—"
    return {"title": "🐉 龙头/连板战法 当日候选（%s｜情绪 %s｜19列统一口径）"
                     % (day, phase),
            "header": header, "rows": rows}


def _build_candidate_sections(data, ctx, cache, dag, old_secids, asof, intraday=True):
    """构建盘中选股 5 个模式段（2026-09-12 用户确认结构）。

    返回 (sections, dag_all)。section 可为 {"title","rows"}（统一 _TABLE_HEAD）
    或 {"title","header","body"}（自定义表头）。

    [intraday]（2026-09-13 增）：是否盘中实时轮次。段标题里的「（盘中实时）」此前
    是四处硬编码，导致 `publish_close_round.py --dry`（盘外收盘复盘）也标「盘中实时」，
    与同一份报告里的 DAG 段（stale 标记是按 mode 动态算的）自相矛盾 → 现统一为
    盘中=「（盘中实时）」、盘外/复盘=「（收盘定格）」。
    """
    _rt = "（盘中实时）" if intraday else "（收盘定格）"
    sections = []
    dag_all = set()
    if dag is None:
        dag = _load_intraday_dag()            # 实时：严格 asof=今日（避免误用 T-1 定格）
        if not dag and asof:                  # 盘外回放/收盘复盘：按报告 asof 取当日归档
            dag = _load_intraday_dag(expect=asof)
    dag = dag or {}   # 文件缺失时 _load_intraday_dag() 返回 None → 统一成空字典
    # 2026-12-08 修 UnboundLocalError：n_dip 原先只在「dag 有结果」分支里初始化，
    # 但段标题无条件引用它 → 13:12 起每轮抛 "cannot access local variable 'n_dip'"，
    # 盘中选股整轮失败（候选 0 只）。这里提到函数级初始化。
    n_dip = 0

    # ① 主线 DAG 当日选股
    dag_rows = []
    if dag and (dag.get("result") or {}):
        res = dag.get("result") or {}
        bucket = {"短线": [], "中线": [], "长线": []}
        for period in ("超短", "短线", "中线", "长线", "抄底"):
            disp, _ = fold_period(period)
            if disp not in bucket:
                # 2026-10-31：'抄底' 周期已下线（引擎不再产出），历史归档里仍可能有该键。
                # fold_period("抄底") 原样返回 → bucket["抄底"] KeyError → 整轮 run_once 抛异常 →
                # rhythm_mark_round 被跳过 → 每 2~3 分钟重跑一轮（10-30 下午连推 6 次「第1轮」的根因）。
                disp = "短线"
            for it in res.get(period) or []:
                raw = (it.get("code") or "").strip()
                code = raw[2:] if raw[:2].lower() in ("sh", "sz", "bj") else raw
                nm = it.get("name") or code
                extra = ""
                hit = None
                if raw:
                    hit = (_find_item_by_secid(data, raw)
                           or _find_item_by_secid(data, code))
                if hit:
                    extra = hit.get("tech") or ""
                if not extra and raw:
                    extra = (data.get("dag_tech") or {}).get(raw, "")
                if not extra and raw and cache is not None and raw in cache:
                    try:
                        extra = _tech_rich(cache[raw].get("snaps") or [])
                    except Exception:
                        extra = ""
                lu = bool(it.get("limit_up"))
                if not lu and hit:
                    lu = bool(hit.get("limit_up"))
                # 2026-11-04 用户需求：把「来源周期」带下去。抄底票会被折进短线桶
                # （fold_period 兜底），不记原周期的话推送备注列会写成「短线」，
                # 用户分不清「趋势选股」和「恐慌日接刀」。第 6 位 = 原始 period。
                bucket[disp].append((raw, code, nm, extra, lu, period,
                                     it.get("arm") or "", float(it.get("score") or 0)))
        seen_code = set()
        seq_all = []
        _PERIOD_SRC = {"抄底": "抄底·恐慌日接刀(非趋势)"}
        for disp in ("短线", "中线", "长线"):
            for raw, code, nm, extra, lu, src, arm, sc in bucket[disp]:
                key = code or raw
                if not key or key in seen_code:
                    continue
                seen_code.add(key)
                seq_all.append((raw, code, nm, extra, lu, disp, src, arm, sc))
                if raw:
                    dag_all.add(raw)
        normal = [x for x in seq_all if not x[4]]
        ups = [x for x in seq_all if x[4]]
        # 2026-12-31 指标硬闸 + 软优先（bt/indicator_gate_bt.py 16月A/B：
        # 优先级为主 +3.97 不如动量为主；动量 + 1.5×priority 的软加分 D+5最高 +7.24→+7.88、收盘 -0.00→+0.90）
        if _IG_OK:
            _ig_cache = {}
            def _ig_of(x):
                k = (x[1] or x[0] or "")[-6:]
                if k not in _ig_cache:
                    _sn = _find_cache_snaps(cache, x[0] or x[1])
                    try:
                        _ig_cache[k] = _IP.run_one(_sn) if len(_sn) >= 35 else {"hard_veto": False, "priority": 0}
                    except Exception:
                        _ig_cache[k] = {"hard_veto": False, "priority": 0}
                return _ig_cache[k]
            normal = [x for x in normal if not _ig_of(x).get("hard_veto")]
            ups = [x for x in ups if not _ig_of(x).get("hard_veto")]
            def _soft_rank(items):
                ss = [float(x[8] or 0) for x in items]
                lo, hi = (min(ss), max(ss)) if ss else (0.0, 0.0)
                span = hi - lo
                return lambda x: -(((float(x[8] or 0) - lo) / span if span > 0 else 0.5) * 10.0
                                   + 1.5 * int(_ig_of(x).get("priority") or 0))
            normal.sort(key=_soft_rank(normal))
            ups.sort(key=_soft_rank(ups))
        # 2026-09-18 用户口径：买入上限 3→5，推送展示同步放宽（此前 DAG 段固定 3 只）
        keeps = (normal[:5] + ups[:5])[:5]
        dag_tags = _etf_tags([(k[1] or k[0] or "")[-6:] for k in keeps])
        for raw, code, nm, extra, lu, disp, src, arm, sc in keeps:
            snaps = _find_cache_snaps(cache, raw or code)
            # 备注：来源周期（超短已并入短线）+ 涨停提示，供盘后复盘核对。
            # 2026-11-04：抄底来源单独标注，避免与趋势选股混为一谈。
            # 2026-11-30：中线四臂打标（A/B/C/D/E，多臂命中显示 "B,C,D"）。
            note = (_PERIOD_SRC.get(src) or disp) + ("·涨停不可追" if lu else "")
            if arm:
                note += "｜臂" + str(arm).replace(",", "+")
            if _IG_OK:
                try:
                    _g = _IP.run_one(snaps) if len(snaps) >= 35 else {}
                    if _g.get("obv_bb", {}).get("both_above"):
                        note += ("｜★OBV+BB上穿上均" if _g["obv_bb"].get("cross_up_count")
                                 else "｜★OBV+BB双上")
                except Exception:
                    pass
            if src == "抄底":
                n_dip += 1
            mark = "🔒" if lu else ("🆕" if (raw and raw not in old_secids) else "·")
            dag_rows.append({
                "name": mark + nm, "code": code or raw,
                "cells": _unified_cells(snaps, tech=extra, note=note,
                                        etf_tag=dag_tags.get((code or raw)[-6:], ""),
                                        inst=_inst_cell(code or raw),
                                        nat=_nat_cell(code or raw))})
    dag_real = len(dag_rows)
    if not dag_rows:
        dag_rows = [{"name": "·今日无命中", "code": "—",
                     "cells": [""] * _N_CELLS}]
    dag_asof = dag.get("asof") or ""
    stale = ""
    if dag_asof and asof and dag_asof < asof:
        stale = " (asof %s)" % dag_asof
    elif dag.get("mode") == "snapshot_intraday" or (dag_asof and asof and dag_asof > asof):
        stale = "【盘中实时】"
    # 引擎版本校验（2026-09-13）：归档若由旧引擎产出，表里标的与设计不符 —— 表头直接标红，
    # 避免「引擎已更新但归档没重跑」被当有效选股采纳（12:40 缺 6 个 P1 节点那次的教训）。
    _eng = _dag_engine_stale(dag)
    if _eng:
        stale += " ⚠归档非当前引擎(fp %s≠%s)" % _eng
    sections.append(_tag_section({
        "title": ("主线 DAG 当日选股（%d只）%s%s（形态匹配仅标注，看涨才买入；数据截止 T-1 收盘）"
                  % (dag_real, stale,
                     (" ⚠另有 %d 只来自恐慌日抄底链(接刀·非趋势选股)" % n_dip) if n_dip else "")),
        "rows": dag_rows}, "p1"))

    # ② smalltool 当日选股
    ref_rows = []
    for period in DISPLAY_PERIODS:
        for it in (data.get("groups") or {}).get(period) or []:
            sid = it.get("secid") or ""
            if sid in dag_all or sid[2:] in dag_all:
                continue
            tags = (it.get("reso") or {}).get("tags") or []
            flowout = any(str(t).startswith("资金流出") for t in tags)
            ref_rows.append((period, it, flowout))
    st_rows = []
    if ref_rows:
        ref_rows.sort(key=lambda r: -(r[1].get("ratio") or 0))
        # 同一只票可能同时挂在多个周期（超短/短线/中线）→ 按代码去重，保留 ratio 最高者
        seen_code = set()
        uniq = []
        for period, it, flowout in ref_rows:
            key = it.get("secid") or it.get("code") or it.get("name") or ""
            if not key or key in seen_code:
                continue
            seen_code.add(key)
            uniq.append((period, it, flowout))
        # 2026-09-27：原「按 ratio 取前3」替换为「主力建仓+机构资金 直达命中」重排(fwd5>0 优先)
        keep = mf_focus_keep(data, ctx, cache)
        # 2026-12-31：同口径指标硬闸 + OBV/BB 均线上方优先
        if _IG_OK:
            _sg = {}
            for x in keep:
                _sn = _find_cache_snaps(cache, x[1].get("secid") or x[1].get("code"))
                try:
                    _sg[x[1].get("secid")] = _IP.run_one(_sn) if len(_sn) >= 35 else {"hard_veto": False, "priority": 0}
                except Exception:
                    _sg[x[1].get("secid")] = {"hard_veto": False, "priority": 0}
            keep = [x for x in keep if not _sg.get(x[1].get("secid"), {}).get("hard_veto")]
            keep.sort(key=lambda x: -(float(x[1].get("ratio") or 0) * 100
                                     + 1.5 * int(_sg.get(x[1].get("secid"), {}).get("priority") or 0)))
        st_tags = _etf_tags([(x[1].get("secid") or "")[-6:] for x in keep])
        for period, it, flowout in keep:
            lu = bool(it.get("limit_up"))
            newdot = "🆕" if it["secid"] not in old_secids else ""
            # 已有 🆕 前缀时不再叠「·」占位符（否则 CSV 长图会渲染成「新··中国巨石」；
            # 与 ① DAG 段的标记写法保持一致）
            mark = "🔒" if lu else ("🟡" if flowout else ("" if newdot else "·"))
            sid = it.get("secid") or ""
            snaps = _find_cache_snaps(cache, sid)
            # 备注：命中周期 + 资金流向（原文 reso.tags 里的 资金流出）
            note = period + ("·资金流出" if flowout else "")
            st_rows.append({
                "name": "%s%s%s" % (newdot, mark, it.get("name", "")),
                "code": sid[2:] or "",
                "cells": _unified_cells(snaps, tech=it.get("tech") or "", note=note,
                                        etf_tag=st_tags.get(sid[-6:], ""),
                                        inst=_inst_cell(sid), nat=_nat_cell(sid))})
    st_real = len(st_rows)
    if not st_rows:
        st_rows = [{"name": "·今日无命中", "code": "—",
                    "cells": [""] * _N_CELLS}]
    sections.append(_tag_section({
        "title": "smalltool 当日选股（%d只）%s（形态匹配仅标注，看涨才买入；数据截止 T-1 收盘）" % (st_real, _rt),
        "rows": st_rows}, "p1"))

    # ③④⑤ ETF 相关三段
    dag_codes = set()
    # 2026-12-08：ETF 低吸推送上限（前景闸后只取前 N，默认 3；env ETF_SCAN_TOP 可调）
    try:
        _top_n = int(os.environ.get("ETF_SCAN_TOP", "3") or 3)
    except ValueError:
        _top_n = 3
    _mkt_snaps = None
    if dag and (dag.get("result") or {}):
        for period in ("超短", "短线", "中线", "长线", "抄底"):
            for it in (dag.get("result") or {}).get(period) or []:
                raw = (it.get("code") or "").strip()
                c6 = raw[2:] if raw[:2].lower() in ("sh", "sz", "bj") else raw
                if c6:
                    dag_codes.add(c6)
    if ctx:
        try:
            from screen import etf_holdings as _eh 
            etf_flow = ctx.get("etf_flow") or []

            # ③ ETF 全行业扫描（SAR 绿转红）—— 统一 17 列（2026-09-12）
            fu_rows = []
            _fu_scored = []
            try:
                _mkt_snaps = _eh._snaps_live("sh000001")
            except Exception:  # noqa: BLE001
                _mkt_snaps = None
            for gname, pk in _eh.fresh_up_picks(
                    etf_flow=etf_flow, dag_codes=dag_codes, max_rows=10):
                code6 = str(pk.get("code") or "")
                snaps = _eh._snaps_live(code6)      # 与 _meta_live 同一次拉取（当日缓存）
                if snaps:
                    pk["snaps"] = snaps   # 2026-09-18：注入 snaps → _pk_tech_cells 内部可算 KDJ/BOLL/VOL
                # 备注只留 ETF 扫描自身的「绿转红√」判定：原先还回显 pk.tag
                # （"RSI58 SAR红↑1 MACD红柱扩大"），而 RSI/SAR/MACD 三列由 _pk_tech_cells(pk)
                # 按**当日实时 snaps** 另算 → 同一张表里同一指标出现两个值（59 vs 58 等），
                # 故去掉 tag 回显，避免自相矛盾。
                # 2026-09-13：不再无条件写「绿转红√」。旧实现硬编码，一旦底层
                # snaps 陈旧（hist 冻结在 09-04 却按 09-11 口径推送）就会输出
                # 与事实相反的断言 → 改为按 pk 真实状态判定。
                if pk.get("stale"):
                    note = "⚠%s口径" % (pk.get("data_asof") or "?")
                elif pk.get("fresh_up"):
                    note = "绿转红√"
                else:
                    note = "SAR红非绿转红"
                # 2026-12-08 用户口径：低吸不是买入理由 → 先算「前景/趋势分」，再排序取前 N。
                _ps = {}
                try:
                    _ps = _eh.prospect(snaps, _mkt_snaps)
                    note = "%s｜前景%s %s" % (note, _ps.get("score"), _ps.get("why") or "")
                except Exception:  # noqa: BLE001
                    _ps = {}
                _row = {
                    "name": str(pk.get("name") or code6) + ("√DAG" if pk.get("dag_hit") else ""),
                    "code": code6,
                    "cells": _unified_cells(
                        snaps, etf_tag=gname, note=note,
                        tech_cells=_eh._pk_tech_cells(pk),
                        p60=pk.get("pos60"), day=pk.get("pct"),
                        inst=_inst_cell(code6), nat=_nat_cell(code6))}
                _fu_scored.append((_ps or {"pass": True, "score": 0}, _row))
            # 前景闸：只要「趋势向上 / 启动中」的前 _top_n（默认 3）只，其余进观察不推
            _passed = [(sc, r) for sc, r in _fu_scored if sc.get("pass")]
            _passed.sort(key=lambda x: -float(x[0].get("score") or 0))
            fu_rows = [r for _sc, r in _passed[:_top_n]]
            _fu_obs = len(_fu_scored) - len(fu_rows)
            fu_real = len(fu_rows)
            # 2026-09-28：留一份给「量化精选」Tab（APK 远程面板 kind=candidates）
            try:
                _LAST_ETF_SCAN[:] = [r for r in fu_rows
                                     if str(r.get("code") or "").isdigit()]
            except Exception:  # noqa: BLE001
                pass
            if not fu_rows:
                fu_rows = [{"name": "·今日无命中", "code": "—", "cells": [""] * _N_CELLS}]
            sections.append(_tag_section({
                "title": "ETF 全行业扫描 当日选股（%d只，观察%d只趋势未确认）%s"
                         "（只推趋势向上/启动中；形态匹配仅标注；数据截止 T-1 收盘）"
                         % (fu_real, _fu_obs, _rt),
                "rows": fu_rows}, "p2"))

            # ④ ETF top 5（热门板块前五重仓 · 低吸精选）—— 统一 17 列（2026-09-12）
            flow_top = ctx.get("flow_rank") or []
            pos_f = [r for r in flow_top if r.get("main_yi", 0) > 0][:4]
            themes = [r["name"] for r in pos_f]
            try:
                focus = _eh.load_focus_sectors()
            except Exception:
                focus = []
            for x in (focus or []):
                if x not in themes:
                    themes.append(x)
            lb_rows = []
            _lb_scored = []
            if themes:
                for gname, pk in _eh.low_buy_picks(
                        themes, etf_flow, dag_codes=dag_codes, max_rows=10):
                    code6 = str(pk.get("code") or "")
                    snaps = _eh._snaps_live(code6)
                    if snaps:
                        pk["snaps"] = snaps   # 2026-09-18：注入 snaps → KDJ/BOLL/VOL 可算
                    # 2026-12-08：同「全行业扫描」口径 —— 低吸先过前景闸，再排序取前 N
                    _ps = {}
                    _note = str(pk.get("note") or "")
                    try:
                        _ps = _eh.prospect(snaps, _mkt_snaps)
                        _note = "%s｜前景%s %s" % (_note, _ps.get("score"), _ps.get("why") or "")
                    except Exception:  # noqa: BLE001
                        _ps = {}
                    _lb_scored.append((_ps or {"pass": True, "score": 0}, {
                        "name": str(pk.get("name") or code6) + ("√DAG" if pk.get("dag_hit") else ""),
                        "code": code6,
                        "cells": _unified_cells(
                            snaps, etf_tag=gname, note=_note,
                            tech_cells=_eh._pk_tech_cells(pk),
                            p60=pk.get("pos60"), day=pk.get("pct"),
                            inst=_inst_cell(code6), nat=_nat_cell(code6))}))
            _lb_pass = [(sc, r) for sc, r in _lb_scored if sc.get("pass")]
            _lb_pass.sort(key=lambda x: -float(x[0].get("score") or 0))
            lb_rows = [r for _sc, r in _lb_pass[:_top_n]]
            _lb_obs = len(_lb_scored) - len(lb_rows)
            lb_real = len(lb_rows)
            if not lb_rows:
                lb_rows = [{"name": "·今日无命中", "code": "—", "cells": [""] * _N_CELLS}]
            sections.append(_tag_section({
                "title": "ETF top 5 当日选股（%d只，观察%d只趋势未确认）%s"
                         "（只推趋势向上/启动中；数据截止 T-1 收盘）" % (lb_real, _lb_obs, _rt),
                "rows": lb_rows}, "p2"))
        except Exception as e:  # noqa: BLE001
            ops_note("candidate_etf_err", "%s: %s" % (type(e).__name__, e))

    # ⑤ ETF 当日选股
    etf_rows, _ = _etf_table_rows()
    etf_real = len(etf_rows)
    if not etf_rows:
        etf_rows = [{"name": "·今日无命中", "code": "—",
                     "cells": [""] * _N_CELLS}]
    sections.append(_tag_section({
        "title": "ETF 当日选股（%d只 ETF）%s（形态匹配仅标注，看涨才买入）" % (etf_real, _rt),
        "rows": etf_rows}, "p1"))

    # ── 2026-11-07 质量闸门「正向规则立即落盘」（用户授权，docs §50/§51.2）──
    # 默认隐藏同窗口跑输全池基准的段；env SHOW_WEAK_SECTIONS=1 可一键恢复旧行为。
    #   · 恐慌日抄底：10 只全灭、+3%命中 0%（基准 52.6%）、D+5 -10.08%、alpha -8.72%
    #   · ETF top5 / ETF 当日选股：展示级清单，同窗口 -17.3pp
    _weak_on = str(os.environ.get("SHOW_WEAK_SECTIONS", "0")).lower() in ("1", "true", "on")
    if _weak_on:
        _pd = data.get("panic_dip_section")
        if _pd:
            sections.append(_pd)
    if not _weak_on:
        _weak_kw = ("恐慌日抄底", "ETF top 5", "ETF 当日选股")
        sections = [s for s in sections
                    if not any(w in str(s.get("title") or "") for w in _weak_kw)]

    # 新增战法段（龙头/连板），env NEW_STRATEGY_SECTION=0 可关；失败静默不阻塞主链。
    if str(os.environ.get("NEW_STRATEGY_SECTION", "1")).lower() not in ("0", "off", "false"):
        try:
            _ns = _new_strategy_section(asof)
            if _ns:
                sections.append(_ns)
        except Exception as e:  # noqa: BLE001
            print("[new_strategy] 跳过（不阻塞）：%s" % e)

    _annotate_streak_hints(sections, asof)
    return sections, dag_all


def _file_tag(scene):
    """场景 → 产出文件组标签（2026-09-13 用户要求：CSV/长图/XLSX 用「具体名称_时间」命名）。

    盘中有「盘中选股」/ 盘外有「盘外选股」/ 复盘有「收盘复盘」——便于在目录里按类型 + 时间
    直接辨认。旧名 `_round_<ts>` 无语义，且盘中轮与盘外补推都落 `_round_` 前缀无法区分。
    """
    s = str(scene or "")
    if "盘中" in s:
        return "盘中选股"
    if "盘外" in s:
        return "盘外选股"
    if "复盘" in s:
        return "收盘复盘"
    return "盘中选股" if in_trading_time(datetime.datetime.now()) else "盘外选股"


def round_pages(data, ctx, cfg, old_secids=None, pos_advice=True,
                scene=None, dag=None, cache=None, lowbuy_offline=None,
                note_offline=None, table_img_dir=None, merge_pages=True,
                file_tag=None):
    """整轮消息的纯拼装（不改文件、不推送），实时推送与历史回放共用同一排版。

    - 页1 选股摘要：⭐ 主线·XML DAG 当日选股 + 📋 smalltool 当日选股（超短+短线合并
      去重，每档最多3只，每只附 RSI/SAR/MACD/OBV 等技术指标）+ 🎯 ETF 当日选股
      + ⭐ 双端共同命中
    - 页2 资金与低吸：💸 板块资金流入/流出 + 📈 ETF资金流向 + 🌐 ETF 全行业扫描
      （SAR绿转红） + 🎯 ETF top 5（前五重仓低吸精选）
    - 页3 实仓做T（无实仓不生成）

    scene=None 时按当前时间推导(盘中/盘外)；dag 缺省读 DAG_SCREEN_FILE；
    cache={secid:{"snaps":[]}} 供 DAG 独有票补算技术指标；lowbuy_offline 传
    离线低吸行(历史回放；此时页2 不展示无存档的实时资金流)。

    table_img_dir: 传目录时，页1/页2/页3 所有表先「填充到一份 CSV」，再由该 CSV 统一
    渲染成一张长图，并额外产出一份全左对齐 XLSX；正文同时带出完整信息（2026-09-12
    用户要求，不再只放「见长图」占位），以「序号) 名称(代码) ｜ 列名 值 …」可读行展开
    （微信比例字体，17 列对齐表会错乱），图片/XLSX/CSV 路径经返回值 imgs 带回由调用方
    推送；None = 不出图（正文同口径可读行）。

    返回 (pages, imgs)；pages=[(title, content), ...]，
    imgs=[长图png, 全左对齐xlsx]（CSV 只落盘不推送，2026-09-15）。
    """
    old_secids = old_secids or set()
    imgs = []
    if scene is None:
        now = datetime.datetime.now()
        scene = ("盘中选股 " if in_trading_time(now) else "盘外选股 ") + now.strftime("%H:%M")
    tag = file_tag or _file_tag(scene)      # 产出文件组前缀（2026-09-13 用户要求）
    asof = data.get("asof", "")
    state = data.get("market_state", "")
    state_cn = {"BULLISH": "上涨", "BEARISH": "下跌", "OSCILLATION": "震荡",
                "NO_DATA": "数据不足"}.get(state, state)
    state_mark = {"BULLISH": "🔴", "BEARISH": "🟢", "OSCILLATION": "🟡",
                  "NO_DATA": "⚪"}.get(state, "⚪")
    # 内容不再重复场景头行（该行与推送标题相同，2026-09-06 修复：标题=「%s | %s」）
    p1 = ["%s 大盘: %s %s | 池 %d" % (state_mark, state, state_cn,
                                     data.get("pool_total", 0))]
    # 2026-10-31 用户需求：通知里直接给出「跌透 / 中线 / 强势」三态周期 + 对应操作口径
    try:
        from market import market_env as _ME 
        _bench3 = ((cache or {}).get("sh000001") or (cache or {}).get("sh000300")
                   or (cache or {}).get("sz399001") or {})
        _s3 = _ME.state3_line((_bench3 or {}).get("snaps") or [])
        if _s3:
            p1.append(_s3)
    except Exception as _e3:  # noqa: BLE001
        pass
    p1 += _big_board_lines(cache, asof)  # 📊 上证/科创50/沪深300 大方向
    p1 += _intel_lines()  # 📡 最新情报（scan 10 分钟快照，过旧自动省略）
    # ① ② ③④⑤ 五段候选表（2026-09-12 用户确认结构）：统一由 _build_candidate_sections
    #   构建，正文 / 合并长图 / 原始 CSV 共用同一数据源（避免两处实现口径漂移）。
    #   段→页面归属：①②⑤ 归页1；③④(ETF 全行业扫描 / ETF top5) 归页2。
    cand_secs, dag_all = _build_candidate_sections(
        data, ctx, cache, dag, old_secids, asof, intraday=("盘中" in (scene or "")))
    # 2026-12-11：部分段可能被上游拼成 list（历史回归），统一剔除非 dict，
    # 否则 _annotate_fundamentals 会在 s.get 处抛 list has no attribute get。
    img_secs = [s for s in cand_secs if isinstance(s, dict)]
    cand_p2_secs = [s for s in cand_secs if isinstance(s, dict) and s.get("target") == "p2"]
    if not table_img_dir:  # 不出图：正文输出各段可读文本（页1 段在此，页2 段见 p2）
        for _s in cand_secs:
            if _s.get("target") == "p1":
                p1.append("")
                p1.extend(_readable_sec_lines(_s))
    # ── 各表合并进同一张长图 + 同一份 CSV（2026-09-12 用户方案）──
    #  页1 段(⭐DAG/📋SmallTool/🎯ETF当日) + 页2 段(🌐全行业扫描/🎯ETF top5) + 页3 段(实仓)
    #  一律先「填充到一份 CSV」，再由该 CSV 渲染成一张长图（图 = CSV 内容，逐行一致）；
    #  整轮只发「正文 + 长图 + 原始 CSV」。此处仅收集，待 p2/p3 段收集完再统一渲染。
    img_note = ("统一口径：五段选股 + 实仓镜像 + APK/exe 技术假设同为 18 列（距60日高/今日/"
                "所属ETF/趋势图谱/星后形态/RSI/SAR/MACD/OBV/均线粘合/换手/量比/趋势图/机构股/国家队/备注）"
                " · 趋势图谱=连跌x天"
                "→十字星 · 星后形态=星后第y天 大/小阴阳 · 趋势图=经典K线形态+方向"
                "（如 ↑上涨·早晨之星）· 机构股=A机构加仓/B机构参与/C散户票（季报滞后，非实时信号）"
                " · 国家队（直接持股证据链，三类合流）：告▲基 04-24=股东增减持/定增获配公告"
                "(T+1，最快) · 锁基 06-30=锁定持股(十大股东可见而流通榜不可见=限售，"
                "如大基金定增锁定18个月) · ▲国 26-06-30=季报十大流通股东流入"
                " · 日期统一 YY-MM-DD（**含年份**，2026-09-19 修复：原先只显示 MM-DD，"
                "会把 2015/2020 年的旧记录看成今年）· 退=退出(披露日) · 史=超 2 年旧记录"
                "（仅存档，不代表当前状态）"
                " · 史▼基 25-09=超365天窗口的公告历史(仅给时间点，不计分)"
                " ｜ 标记：封板·=当日涨停不可追 · 新·=本轮新晋 · 流出·=资金流出"
                " · 实仓段「建议/盈亏%」在备注格 · 距60日高负值=低于60日高点")
    # ③ 双端共同命中
    both = sorted(dag_all & candidate_secids(data))
    if both:
        names = " ".join(_find_name(data, sid) for sid in both[:8])
        p1.append("")
        p1.append("⭐ 双端共同命中(%d): %s" % (len(both), names))
    # ── 页面2：资金 / ETF / 低吸（独立消息）──
    p2 = []
    p2_extra = False
    # ③④ 段（ETF 全行业扫描 / ETF top5）：图片化时并入合并长图；文本模式在此输出
    for _s in cand_p2_secs:
        p2_extra = True
        if not table_img_dir:
            p2.append("")
            p2.extend(_readable_sec_lines(_s))
    if ctx:
        flow_top = ctx.get("flow_rank") or []
        pos_f = [r for r in flow_top if r.get("main_yi", 0) > 0][:4]
        neg_f = [r for r in reversed(flow_top) if r.get("main_yi", 0) < 0][:4]
        if pos_f:
            p2.append("")
            p2.append("💸 板块资金流入: " + " ".join(
                "%s%+.1f亿" % (r["name"], r["main_yi"]) for r in pos_f))
            p2_extra = True
        if neg_f:
            p2.append("")
            p2.append("💸 板块资金流出: " + " ".join(
                "%s%.1f亿" % (r["name"], r["main_yi"]) for r in neg_f))
            p2_extra = True
        etf_top = sorted(ctx.get("etf_flow") or [],
                         key=lambda e: float(e.get("in_yi") or 0), reverse=True)
        etf_in = [e for e in etf_top if float(e.get("in_yi") or 0) > 0][:4]
        etf_out = [e for e in reversed(etf_top) if float(e.get("in_yi") or 0) < 0][:2]
        eparts = []
        if etf_in:
            eparts.append("入 " + " ".join(
                "%s%+.1f亿" % (e.get("name"), e.get("in_yi")) for e in etf_in))
        if etf_out:
            eparts.append("出 " + " ".join(
                "%s%.1f亿" % (e.get("name"), e.get("in_yi")) for e in etf_out))
        if eparts:
            p2.append("")
            p2.append("📈 ETF资金流向: " + " | ".join(eparts))
            p2_extra = True
        # ⑥ ETF 低吸精选 / 全行业绿转红补充（2026-09-06 方案B）已升级为 ③④ 段，
        #    由 _build_candidate_sections 统一构建（2026-09-12），此处不再重复实现。
    else:
        # 离线/历史回放：板块/ETF资金流为盘中实时采集、无存档 → 说明 + 全板块前五低吸
        if note_offline:
            p2.append("")
            p2.append(note_offline)
            p2_extra = True
        if lowbuy_offline:
            p2.append("")
            p2.append("🎯 ETF持仓前五·低吸精选")
            p2.extend(lowbuy_offline)
            p2_extra = True
    # ⑦ 🏛 国家队（汇金）ETF 份额动向（2026-09-13 新增；离线回放与实时都带）
    nat_etf = _national_etf_lines()
    if nat_etf:
        p2.append("")
        p2.extend(nat_etf)
        p2_extra = True
    # ── 页面3：实仓与做T（2026-09-11 Item4 用户确认：并入合并图，与候选同口径）──
    #  有实仓且本轮出图时：逐笔建议 + 组合纪律作为 p3 段进同一张 PNG，正文只留标题占位；
    #  不出图（text-only / 无实仓）时沿用指纹「有变化才展开」的纯文本逻辑。
    p3 = []
    pos_in_img = False
    if pos_advice and (data.get("positions") or []):
        if table_img_dir:
            pos_secs = _pos_img_sections(data, cache)
            if pos_secs:
                img_secs.extend(pos_secs)
                pos_in_img = True
        if not pos_in_img:
            _append_pos_block(p3, data)

    # ── 机构判定池落盘（data/picks/inst_pool.json + assets 镜像）──
    #  供 usecase inst_holding 的 inst_pool_build 读取（APK/exe 双端离线跑机构季报判定），
    #  与 data/inst_holdings.json 同目录；失败静默，不影响本轮推送。
    if img_secs:
        _write_inst_pool(img_secs, asof)

    # ── 合同(亿)/市值(亿) 列回填（_contract_scan.scan_detailed）──
    #  近90天 订单类合同额/借款发债额 ÷ 总市值；失败静默 → 整列「—」不阻塞推送。
    if img_secs:
        _annotate_contracts(img_secs)
        _annotate_period(img_secs)
        _annotate_mainforce(img_secs)
        # 2026-09-17 用户需求：基本面 6 列（PE静/PB/营收%/净利%/ROE%/PEG）统一回填
        _annotate_fundamentals(img_secs)

    # ── 统一渲染：各段先填充到「一份 CSV」（2026-09-12 用户方案）──
    #  2026-11-07 用户口径：**只保留 CSV**，不再生成 PNG 长图 / XLSX。
    #  理由：邮件正文已是 HTML 表格（打开即看），PNG 1.7MB + XLSX 13KB 是同一份
    #  数据的重复载体，且长图渲染每轮要 10~15s。CSV 是唯一原始全量数据
    #  （36 列、多分段、utf-8-sig），归档 / 复盘 / 脚本都从它消费。
    csv_path = None
    if table_img_dir and img_secs:
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        stem = "%s_%s" % (tag, ts)
        csv_path = os.path.join(table_img_dir, stem + ".csv")
        try:
            from report import table_csv as tcsv 
            csv_path = tcsv.write_csv(csv_path, img_secs, _TABLE_HEAD)
        except Exception as e:  # noqa: BLE001
            ops_note("round_csv_fail", "%s: %s" % (type(e).__name__, e))
            print("合并表格 CSV 失败(回退文本表):", type(e).__name__, e)
            csv_path = None
        tgt = {"p1": p1, "p2": p2, "p3": p3}
        for s in img_secs:
            tg = tgt.get(s.get("target"), p1)
            # 正文必须带出完整表格信息（股票名/形态/技术指标/备注），与 CSV 同源互为备份。
            tg.append("")
            tg.extend(_readable_sec_lines(s))
            if s.get("target") == "p2":
                p2_extra = True
        if csv_path:
            imgs.append(csv_path)
            hit = set(s.get("target") for s in img_secs)
            for t in ("p1", "p2", "p3"):
                if t in hit:
                    tgt[t].append("  （以上文本与同轮原始 CSV 同源，字段逐列一致）")

    # ── 整轮消息：默认合并为「1 条正文 + 1 张合并图」（2026-09-11，Item4）──
    body_p2 = "\n".join(p2).strip("\n") if p2_extra else ""
    body_p3 = "\n".join(p3).strip("\n")
    if merge_pages:
        body = "\n".join(p1).strip("\n")
        for _t, _b in (("📊 资金流向与低吸", body_p2), ("💼 实仓建议与做T", body_p3)):
            if _b:
                body += ("\n\n" if body else "") + "━━ %s ━━\n%s" % (_t, _b)
        pages = [("%s | %s" % (scene, asof), body)]
    else:
        pages = [("%s | %s" % (scene, asof), "\n".join(p1).strip("\n"))]
        if body_p2:
            pages.append(("📊 资金流向与低吸 | %s" % asof, body_p2))
        if body_p3:
            pages.append(("💼 实仓建议与做T | %s" % asof, body_p3))
    return pages, imgs


def _inst_buy_recent_cache(asof):
    """读取当日 inst_buy_recent 缓存(若有)，返回 {code6: hit}。"""
    if not asof:
        return {}
    d = str(asof).replace("-", "")[:8]
    f = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     "data", "_inst_buy_recent_%s.json" % d)
    if not os.path.isfile(f):
        return {}
    try:
        import json as _json
        rec = _json.load(open(f, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}
    m = {}
    for h in (rec.get("instBuyHits") or []):
        c = str(h.get("code") or "")
        if c:
            m[c] = h
    return m


def mf_focus_keep(data, ctx, cache):
    """替换对照参考「精选前3」：以主力建仓+机构资金 直达命中 按 fwd5>0 概率重排。

    依据近一年回溯(2025-08~2026-08)：机构增持 fwd5胜53%>>基线49%；
    大阳线/WASH 是噪声→不单独立项；BUILD 51%(略胜)作次选。
    运行期 PC 可得信号：当日 inst_buy_recent 缓存 + _main_force.detect(BUILD)。
    返回 [(period, it, flowout)]，与下游 keep 同形。"""
    asof = data.get("asof")
    ref_rows = []
    for period in DISPLAY_PERIODS:
        for it in (data.get("groups") or {}).get(period) or []:
            sid = it.get("secid") or ""
            if not sid:
                continue
            tags = (it.get("reso") or {}).get("tags") or []
            flowout = any(str(t).startswith("资金流出") for t in tags)
            ref_rows.append((period, it, flowout))
    inst_map = _inst_buy_recent_cache(asof)
    hits = []
    for period, it, flowout in ref_rows:
        sid = it.get("secid") or ""
        code6 = sid[2:] if sid[:2].lower() in ("sh", "sz", "bj") else sid
        h = {"code": code6, "name": it.get("name", ""), "source": None,
             "score": 0.0, "days_ago": None, "period": period, "flowout": flowout}
        if code6 in inst_map:
            ih = inst_map[code6]
            h["source"] = "instBuy"
            h["days_ago"] = ih.get("days_ago")
            h["score"] = float(ih.get("score") or 0.0)
        else:
            snaps = _find_cache_snaps(cache, sid)
            if snaps and len(snaps) >= 25:
                try:
                    from signals import main_force as MF 
                    r = MF.detect(snaps[-120:])
                    if r["stage"] == "BUILD":   # 建仓(51%胜率, 略胜基线)；WASH 噪声排除
                        h["source"] = "efDirect"
                        h["score"] = float(r.get("conf") or 0.0)
                except Exception:  # noqa: BLE001
                    pass
        if h["source"]:
            hits.append(h)
    up = _up_module()
    ranked = up._mf_focus_rank(hits)
    out = []
    for r in ranked[:3]:
        code6 = str(r.get("code") or "")
        if len(code6) != 6 or not code6.isdigit():
            continue
        secid = ("sh" if code6[0] in "569" else "sz") + code6
        out.append((r.get("period", ""),
                    {"secid": secid, "name": r.get("name", ""),
                     "limit_up": False, "tech": ""},
                    bool(r.get("flowout"))))
    return out


def send_wechat_round(data, ctx, cfg, old_secids=None, pos_advice=True,
                      table_img_dir=None, **kw):
    """整轮三段独立消息推送（排版见 round_pages，2026-09-05 新版消息结构）。

    - 主线 = ⭐ XML DAG 当日选股（与 exe 共用同一套 XML，等同 exe 选股，不再单列 exe 段）
    - 📋 对照参考（非主线）：CodeBuddy 引擎候选按命中率排序，精选前 3
    - 每票标色：🔴 = 引擎过筛/推荐候选；🟡 = 盘面在池但资金流出
    - 候选行附主流指标摘要(SAR/MACD/RSI/OBV 等)
    - 实仓段内嵌本轮消息（2026-09-06）：与上轮建议指纹相同仅一行概要「无新操作」，
      有变化(verdict/建议内容变化)才展开逐笔详情——每轮评估但不刷屏。
    """
    # relay_force 只给中继通道用，不能透传 round_pages（它没有 **kwargs）
    force_relay = bool(kw.pop("relay_force", False))
    # 2026-09-08：候选表默认渲染成图片推送（微信文本表非等宽 → 错乱），文本给占位提示。
    if table_img_dir is None:
        table_img_dir = TABLE_IMG_DIR
    pages, imgs = round_pages(data, ctx, cfg, old_secids=old_secids,
                              pos_advice=pos_advice, table_img_dir=table_img_dir,
                              **kw)
    ok = False
    for title, content in pages:
        ok = _push_wechat(title, content, cfg) or ok
    # 2026-11-06 用户口径：邮件侧合并成「一封 HTML 表格邮件」。
    #   旧实现每个 page 发一封纯文本镜像、再逐张 send_image / send_file，
    #   同一轮内容会连收 3~5 封邮件（用户「内容差不多且时间差不多，整合」）。
    #   现在微信文本照发（即时通知），邮件只发一封且表格直接进正文；
    #   长图 / XLSX / CSV 仍落盘供 APK 与留档，不再当附件发。
    try:
        _mparts = []
        try:
            from push import push_bundle as _PB 
            _sec = _PB.pick_section()
            if _sec.get("rows"):
                _mparts.append({"title": _sec.get("title") or "选股表格",
                                "header": _sec.get("header") or [],
                                "table_rows": _sec.get("rows") or [],
                                "body": _sec.get("note") or ""})
        except Exception:
            pass
        for _t, _c in pages:
            _mparts.append({"title": _t, "body": _c})
        _mail_title = "📊 选股表格（正文） " + datetime.datetime.now().strftime("%m-%d %H:%M")
        ok = bool(push_channel.push_html_mail(
            _mail_title, push_channel.parts_to_html(_mail_title, _mparts))) or ok
    except Exception as _me:  # noqa: BLE001
        print("选股正文表格邮件失败（不阻塞）：%s" % _me)
    # 2026-09-28 用户需求：ETF 全行业扫描的票也要进 APK「量化精选」Tab
    # （此前该 Tab 只有主线选出的股票；ETF 段虽在推送长图里，却没进「股票」Tab）
    # 2026-12-08 用户口径：**ETF 全行业扫描 / ETF top5 不得进「当日精选」**——
    # 它们只能出现在「ETF 选股」页与雷达埋伏（可加分）。原因：低吸票常是跌得多的，
    # 混进精选会让精选一天冒出 9~10 只、且与三周期口径不一致。
    # 原 `_push_etf_scan_quant(cfg)` 调用已移除（函数保留供手工排查，不再自动触发）。
    # 2026-11-11：远程「命令 → 选股」此前 PC 只回 ACK，APK 收不到结构化候选。
    # 整轮推送后把本轮主线候选以 kind="candidates" 写进 PC→APK 中继箱。
    try:
        _push_main_candidates(data, cfg, force=force_relay, log=print)
    except Exception as e:  # noqa: BLE001
        print("主候选→APK 中继失败（不阻塞）:", e)
    return ok


def _push_main_candidates(data, cfg, force=False, log=print):
    """本轮主线候选 → APK「量化精选/股票」Tab（kind="candidates"）。

    2026-11-11 修复：远程 select.run 只跑 `--once` + 普通微信推送，
    APK 的 `RemoteControlPanel.consumePush` 只认 method/kind=candidates 的
    `params.payload.list`，所以一直「点了选股、手机没反应」。
    这里直接吃 `data["groups"]` 的结构化对象（不解析中文正文），与
    `_push_etf_scan_quant` 同一条中继通道。
    """
    groups = data.get("groups") or {}
    seen, items = set(), []
    for period, rows in groups.items():
        if not isinstance(rows, list):
            continue
        for it in rows:
            if not isinstance(it, dict):
                continue
            sid = str(it.get("secid") or "")
            code = sid[-6:] if len(sid) >= 6 else str(it.get("code") or "")
            if len(code) != 6 or not code.isdigit() or code in seen:
                continue
            seen.add(code)
            _nm = str(it.get("name") or code)
            # 2026-12-08 用户口径：精选/主候选**一律剔 ST**（此前 ST闻泰 等能进 APK 精选）
            try:
                from util import stock_filter as _sf
                if _sf.is_st_name(_nm):
                    log("  [ST过滤] 精选剔除 %s %s" % (_nm, code))
                    continue
            except Exception:  # noqa: BLE001
                pass
            items.append({
                "code": code,
                "secid": sid or secid_of(code),
                "name": _nm,
                "period": str(period or ""),
                "price": it.get("price") or it.get("close") or "",
                "pct": it.get("pct") or it.get("chg") or "",
                "reason": str(it.get("reason") or it.get("signal")
                              or it.get("flash") or period or ""),
                # 2026-12-07：带上竞价直达标记，供共振过滤器豁免（9:25 龙头不能被降噪闸误杀）
                "auction_direct": it.get("auction_direct") or "",
            })
    if not items:
        log("主候选→APK：本轮 0 只，跳过中继")
        return False
    # 2026-11-18 用户Q3：DAG 候选太多（17只）→ 共振≥3 + 趋势向上 + 无强卖 二次过滤。
    # 单一事实源 smalltools/screen/candidate_resonance_filter.py；CAND_RES_FILTER=0 可关闭对照。
    try:
        from screen import candidate_resonance_filter as _CRF 
        items, fstats = _CRF.filter_items(items, log=log)
        log("主候选共振+趋势过滤：%s" % fstats)
    except Exception as e:  # noqa: BLE001
        log("共振过滤异常（不过滤，保留全部）：%s" % e)
        fstats = {"error": str(e)}
    if not items:
        log("主候选→APK：共振+趋势过滤后 0 只，跳过中继")
        return False
    payload = {"list": items, "asof": str(data.get("asof") or ""),
               "source": "pc_main", "n": len(items), "filter": fstats}
    # 2026-12-08 用户澄清：asof 是「数据截止日(T-1 收盘)」，不是选股日。标题必须写**选股日=今天**，
    # 否则 12-08 的推送看起来像 12-07 的旧结果。
    _pick_day = time.strftime("%Y-%m-%d")
    _asof = str(data.get("asof") or "")
    title = "⭐ 本轮主候选（%d只 · 共振+趋势过滤 · 选股日 %s｜数据截止 %s）" % (
        len(items), _pick_day, _asof)
    content = "\n".join("%s(%s) %s" % (i["name"], i["code"], i["period"])
                        for i in items[:20])
    try:
        n = push_channel.relay_push(title, content, cfg or load_notify_cfg(),
                                    kind="candidates", payload=payload, force=force)
    except Exception as e:  # noqa: BLE001
        log("主候选→APK 中继异常: %s" % e)
        return False
    if n:
        log("✓ 主候选 %d 只已推 APK（candidates, delivered=%d）" % (len(items), n))
    return bool(n)


def _push_etf_scan_quant(cfg, log=print):
    """把本轮 ETF 全行业扫描命中票以 kind="candidates" 推到 APK「量化精选」Tab。

    2026-09-28 用户需求：量化精选此前只有主线（XML DAG）选出的股票，ETF 全行业扫描
    （SAR 绿转红低吸口径）的票没进去。APK 的「股票」Tab 按 kind="candidates" +
    payload.list 建卡片（见 _pick_card.push_wechat）。每日只推一次（flag 防刷屏）。
    """
    rows = [r for r in (_LAST_ETF_SCAN or []) if str(r.get("code") or "").isdigit()]
    if not rows:
        return False
    flag = os.path.join(HERE, "records",
                        "_etf_scan_quant_%s.flag" % datetime.date.today().strftime("%Y%m%d"))
    if os.path.exists(flag):
        return False
    payload = {"list": [{"code": str(r.get("code") or ""),
                         "name": str(r.get("name") or ""),
                         "secid": secid_of(str(r.get("code") or ""))} for r in rows]}
    try:
        ok = push_channel.relay_push(
            "🌐 ETF 全行业扫描（%d只 · 低吸）" % len(rows),
            "\n".join("%s(%s)" % (r.get("name") or "", r.get("code") or "") for r in rows),
            cfg or load_notify_cfg(), kind="candidates", payload=payload)
    except Exception as e:  # noqa: BLE001
        log("ETF扫描→量化精选 推送异常: %s" % e)
        return False
    try:
        os.makedirs(os.path.dirname(flag), exist_ok=True)
        with open(flag, "w", encoding="utf-8") as f:
            f.write(datetime.datetime.now().isoformat())
    except OSError:
        pass
    if ok:
        log("✓ ETF 全行业扫描 %d 只已推「量化精选」Tab" % len(rows))
    return bool(ok)


def run_once(dry=False, candidates_key=None, timed_push=False, use_ctx=True,
            pos_advice=True, force_push=False):
    """force_push=True = 用户主动触发（远程「命令→选股」/ `--once`）：
    绕过守护节拍指纹去重，整轮微信推送 + 中继候选都强制发出。"""
    cache = load_cache()
    industry = build_industry()
    ctx = build_context() if use_ctx else None
    data = build_candidates(cache, industry, ctx=ctx)
    if not data:
        print("无有效数据（缓存为空？）")
        return 1
    # ETF 重仓低吸摘要（供 App 端渲染；无缓存数据时为 None 不影响主流程）
    try:
        from screen import etf_holdings as _eh 
        data["etf_holdings"] = _eh.summary_json()
    except Exception:
        data["etf_holdings"] = None
    os.makedirs(os.path.dirname(OUT_DEFAULT), exist_ok=True)
    with open(OUT_DEFAULT, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    # 2026-11-27 修：候选写盘后立即跑 auto_trader 生成「量化入选/持仓」记账，
    # 否则 data/quant_holdings.json 长期不更新 → APK「工作台→持仓」恒空仓。
    # 仅在非 dry 的真实轮次执行；失败不阻塞推送。
    if not dry:
        try:
            import importlib
            _AT = importlib.import_module("core.algorithms.auto_trader")
            _AT.run(reselect=False, live=False, upload=True)
        except Exception as _e:  # noqa: BLE001
            print("[auto_trader] 跳过: %s" % str(_e)[:100])
    # 恐慌日抄底 dip_buy：大盘门控触发才出段（自 2026-09-29 接线，此前整条链在 PC 端是死的）。
    # 仅挂入内存 data 供本轮推送/上传，不写 OUT_DEFAULT（避免污染回放/自检用的归档）。
    try:
        data["panic_dip_section"] = _panic_dip_section(cache, data.get("asof", ""), ctx)
    except Exception:  # noqa: BLE001
        data["panic_dip_section"] = None
    _pd = data.get("panic_dip_section")
    data["panic_dip_secs"] = [r.get("code", "") for r in (_pd or {}).get("rows", [])] if _pd else []
    n_cand = sum(len(v) for v in data["groups"].values())
    print("候选清单 %d 只 → %s" % (n_cand, OUT_DEFAULT))
    print("大盘 %s | asof %s | 池 %d" % (data["market_state"], data["asof"], data["pool_total"]))
    for p, items in data["groups"].items():
        for it in items:
            reso = it.get("reso") or {}
            lv = "[%s共振]" % reso["level"] if reso.get("level") else ""
            print("  [%s] %s%s(%s) ratio%.2f%s" % (
                p, it["name"], it["secid"][2:], it.get("industry", ""),
                it.get("ratio", 0), lv))
    pos_advice = data.get("positions") or []
    if pos_advice:
        print("实仓建议 %d 笔:" % len(pos_advice))
        for p in pos_advice[:8]:
            pnl = ("%+.1f%%" % p["pnl_pct"]) if p["pnl_pct"] is not None else "-"
            print("  [%s] %s %s(%s) 盈亏%s  %s" % (
                p["verdict"], p["name"], p["code"], p["sector"] or "-", pnl, p["note"]))
    mc = data.get("market_context") or {}
    if mc:
        print("市场上下文: 资金流板块%d | 周级焦点%d | 实仓%d(%s) | exe%s" % (
            len(mc.get("flow_top", [])) + len(mc.get("flow_bottom", [])),
            mc.get("week_focus_count", 0), mc.get("positions", 0),
            mc.get("positions_asof") or "-",
            (ctx.get("exe") or {}).get("asof", "-") if ctx else "-"))
    old = {}
    if os.path.exists(LAST_FILE):
        try:
            with open(LAST_FILE, encoding="utf-8") as f:
                old = json.load(f)
        except (OSError, ValueError):
            old = {}
    if dry:
        print("[dry] 跳过通知与上传")
        return 0
    cfg = load_notify_cfg()
    old_secids = candidate_secids(old) if old else set()
    if timed_push:
        # 守护(10分钟)轮：候选构成/实仓建议有变化才完整推送（完整推含与上轮重复入选标的）。
        # 无变化则跳过微信消息，但仍上传 COS、写 LAST_FILE。首轮/换盘段首轮必推。
        # 2026-09-17 D 方案补充：整点（10/11/13/14 点）即使无变化也发 1 行 ⏭ 跟 _market_scan 节奏对齐。
        sig = _cand_sig(data)
        rhythm = _load_rhythm()
        seg = "am" if current_session() == "am" else "pm"
        # 2026-11-11：force_push（远程 select.run / --once）不受「与上轮相同就跳过」限制，
        # 否则用户主动点「选股」时因候选没变化，整轮推送连中继 candidate 都被吞掉。
        if force_push or rhythm.get("cand_sig") != sig or rhythm.get("push_seg") != seg:
            send_wechat_round(data, ctx, cfg, old_secids=old_secids, pos_advice=pos_advice,
                              cache=cache, relay_force=force_push)
            rhythm["cand_sig"] = sig
            rhythm["push_seg"] = seg
            rhythm["last_full_push_at"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            _save_rhythm(rhythm)
        else:
            print("[守护] 候选/实仓建议与上轮一致，跳过本轮微信推送（仍上传 COS）")
            # 2026-10-08 用户需求：空选也需通知（降低频率，便于信号票巡诊）。
            # 候选为 0 时每 2 小时最多推送 1 次「暂无满足条件标的」提示。
            _n_cand = sum(len(v) for v in (data.get("groups") or {}).values())
            if _n_cand == 0:
                _last_ep = rhythm.get("last_empty_push_at")
                _then = None
                if _last_ep:
                    try:
                        _then = datetime.datetime.strptime(_last_ep, "%Y-%m-%d %H:%M:%S")
                    except Exception:
                        _then = None
                _now = datetime.datetime.now()
                if _then is None or (_now - _then).total_seconds() >= 7200:
                    _push_wechat("⏭ 选股节奏",
                                 "盘中选股 本轮 0 只｜当前市场状态 %s 暂无满足条件标的（仍持续监控）｜可做信号票巡诊"
                                 % (data.get("market_state", "?")), cfg)
                    rhythm["last_empty_push_at"] = _now.strftime("%Y-%m-%d %H:%M:%S")
                    _save_rhythm(rhythm)
                    print("[守护] 空选通知推送（2h 节流）")
            # D 方案：整点 ⏭ 单行推送，跟 _market_scan 节奏对齐
            if _is_round_hour():
                last_push_at = _parse_last_push_at(rhythm)
                _push_skip_label(data, cfg, last_push_at=last_push_at)
    else:
        # 盘中新信号：仅在新买点出现时推送
        send_wechat(data, old_secids, cfg)
    # 2026-11-09 用户需求⑥：独立 candidates.json 上传已下线（APK 通道全删）。
    # 每轮资金流时序仍随节流上传（原 upload_candidates 副作用保留）。
    _upload_candidates_throttled(data, candidates_key)
    # 2026-11-07：每轮推送后立即刷新 push_latest.json，供 APK 写入「持仓 → pc 精选」。
    _push_latest_now(data=data)
    with open(LAST_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    return 0


# 2026-10-22：COS 上传限频（原候选上传用；现仅承载板块资金流时序上传）
_UPLOAD_LAST_TS = [0.0]
_UPLOAD_LAST_SIG = [None]


def _upload_candidates_throttled(data, candidates_key=None):
    """候选指纹变化或距上次上传 ≥15 分钟才上传一次（现只做 upload_candidates 的资金流副作用）。"""
    sig = _cand_sig(data)
    now_ts = time.time()
    if _UPLOAD_LAST_TS[0] > 0 and (now_ts - _UPLOAD_LAST_TS[0]) < 900 \
            and _UPLOAD_LAST_SIG[0] == sig:
        return  # 15 分钟内且候选无变化 → 跳过上传
    upload_candidates(data, candidates_key)
    _UPLOAD_LAST_TS[0] = now_ts
    _UPLOAD_LAST_SIG[0] = sig


def _round_codes(data):
    """把本轮实际候选（`data.groups` 各档 + `prepared`）转成 `push_bundle._codes_to_picks`
    需要的 `{secid: {...}}`。

    2026-12-09 修「PC 精选没票」：`items.picks` 此前只由 `pick_ledger.jsonl`（收盘 15:20
    自检才写一条）生成，所以盘中每轮推送的 picks 段恒为空 —— 用户看到的就是「PC 选股了但
    手机 PC 精选一只都没有」。档位顺序按 groups 插入顺序（短线→中线→长线）保留优先级。
    """
    out = {}
    groups = data.get("groups") or {}
    for label, items in groups.items():
        for it in (items or []):
            if not isinstance(it, dict):
                continue
            sid = str(it.get("secid") or it.get("code") or "").strip()
            if not sid or sid in out:
                continue
            out[sid] = {
                "secid": sid,
                "name": it.get("name") or "",
                "src": "盘中选股",
                "period": it.get("signal_period") or label or "",
                "score": it.get("total") or it.get("score") or 0,
                "price": it.get("price") or it.get("close") or 0,
                "reason": it.get("分段/来源") or it.get("src_label") or "",
            }
    for it in (data.get("prepared") or []):
        if not isinstance(it, dict):
            continue
        sid = str(it.get("secid") or it.get("code") or "").strip()
        if not sid or sid in out:
            continue
        out[sid] = {
            "secid": sid,
            "name": it.get("name") or "",
            "src": "预备队",
            "period": it.get("signal_period") or "",
            "score": it.get("total") or it.get("score") or 0,
            "price": it.get("price") or it.get("close") or 0,
            "reason": it.get("分段/来源") or it.get("src_label") or "",
        }
    return out


def _push_latest_now(log=print, data=None):
    """2026-11-07：每轮选股/盘前合集后即时刷新 19 列推送表到 COS。

    2026-12-09：把本轮候选（data）作为 codes 传进去，picks 段 = 本轮真实选股结果；
    否则回落账本版（收盘自检）。
    """
    try:
        from push import push_bundle as PB 
        codes = _round_codes(data) if data else {}
        _asof = str((data or {}).get("asof") or "")[:10] or None
        if codes:
            ok = PB.publish_push_bundle("round_refresh", codes=codes,
                                        dedupe_sec=60.0, asof=_asof)
        else:
            ok = PB.publish_push_bundle("round_refresh", dedupe_sec=60.0, asof=_asof)
        if ok:
            log("✓ push_latest.json 已即时刷新 → COS（本轮 %d 只）" % len(codes))
    except Exception as e:  # noqa: BLE001
        log("push_latest 即时刷新失败（不阻塞）: %s" % e)


def _cand_sig(data):
    """候选变化指纹（推送闸门用，2026-09-08）：
    各档候选 secid 顺序 + 预备队 secid + 实仓(code:verdict) 摘要。
    归一化处理：价格/涨跌幅等数字变化不触发推送；只有候选构成或实仓建议状态变化才推。"""
    parts = []
    for p, items in (data.get("groups") or {}).items():
        parts.append("%s[%s]" % (p, ",".join(it.get("secid", "") for it in items)))
    parts.append("预[%s]" % ",".join(it.get("secid", "") for it in (data.get("prepared") or [])))
    pos = data.get("positions") or []
    parts.append("仓[%s]" % "|".join(
        "%s:%s" % (p.get("code", ""), p.get("verdict", "")) for p in pos))
    # 恐慌日抄底（2026-09-29 接线）：门控触发日抄底票出现 → 候选指纹变化 → 触发完整推送
    pd = data.get("panic_dip_secs") or []
    if pd:
        parts.append("抄[%s]" % ",".join(pd))
    return "\n".join(parts)


def _push_skip_label(data, cfg, last_push_at=None):
    """2026-09-17 D 方案：候选/实仓无变化时，整点发 1 行 ⏭（同步 _market_scan 节奏）。
    内容：[选股] HH:MM 本轮 N 只｜实仓{警示/无变化}｜末次推送 HH:MM
    """
    try:
        now = datetime.datetime.now()
        n_cand = sum(len(v) for v in (data.get("groups") or {}).values())
        pos = data.get("positions") or []
        _ALERT = ("止损警戒", "减仓警戒", "减仓应对")
        pos_alert = any((p.get("verdict") in _ALERT) for p in pos) if pos else False
        pos_label = "实仓有警示" if pos_alert else "实仓无变化"
        last_label = last_push_at.strftime("%H:%M") if last_push_at else "-"
        txt = "[选股] %s 本轮 %d 只｜%s｜末次推送 %s" % (
            now.strftime("%H:%M"), n_cand, pos_label, last_label)
        _push_wechat("⏭ 选股节奏", txt, cfg)
        print("[守护] 整点 ⏭ 推送: %s" % txt)
    except Exception as e:  # noqa: BLE001
        print("[守护] 整点 ⏭ 推送失败：%s %s" % (type(e).__name__, e))


# ── 6. 盘段节奏守护：开盘后先「下载 + XML DAG 当日选股」，之后每 interval 秒推送 ──
# 交易时段分两个盘段：
#   上午段 09:30-11:30：段首跑一次 prep（下载 data/kline_store.json 增量 → XML DAG 当日选股）
#   下午段 13:00-15:00：段首再跑一次 prep（数据更新到当日最新后再跑 XML DAG）
# prep 完成后本段立即选股一次，之后每 interval 秒一轮；非交易时段挂起。
# 状态（当天哪段已 prep / 各段上次选股时间）持久化 daemon/run/daemon_rhythm.json，
# 守护重启或换日期不会重复 prep。
#
# 2026-09-04 用户决策：codebuddy 不再调用 smalltools 的回溯+拟合
# （full_cycle_backtest.py 仅保留代码不执行），选股改由 exe/APK 共用的
# XML DAG 引擎 AutoQuant/usecase_screen.py 提供（同一份 assets/usecases XML）。
# 实测耗时（2026-09-04 本机）：
#   下载 _update_cache_inc：有缺口约 6.2 分钟(218 只并发10)，无缺口秒回
#   XML DAG 当日选股 usecase_screen：约 1 分钟内
#   单轮选股+推送 run_once：约 1 分钟
RHYTHM_FILE = os.path.join(HERE, "daemon", "run", "daemon_rhythm.json")
PREP_DOWNLOAD = os.path.join(HERE, "ingest/update_cache_inc.py")
# 手机 COS 镜像同步（2026-09-11）：拉 APK 上传的实仓 real_positions + 用户关注板块
# 到本地镜像，供 PC/exe 持仓评估与推送「📌 关注板块」消费。此前守护从不自动拉取。
PREP_CLOUD = os.path.join(HERE, "cloud", "cloud_download.py")
PREP_DAG = os.path.normpath(os.path.join(ROOT, "AutoQuant", "usecase_screen.py"))
DAG_SCREEN_FILE = os.path.normpath(os.path.join(ROOT, "AutoQuant", "data", "dag_screen_latest.json"))
# 盘中实时快照层(2026-09-10)：11:31 午间用 qtg 批量实时 asof=今日 做当日盘中选股，
# 输出到独立文件（不覆盖收盘定格 latest）；15:00 尾盘固化日K后追加收盘定格重选(latest)。
DAG_LUNCH_FILE = os.path.normpath(os.path.join(ROOT, "AutoQuant", "data", "dag_screen_lunch.json"))
# 每日选股自检闭环（记忆账本 + 到期结算 + 基线漂移反馈），见 self_review.py
SELF_REVIEW = os.path.join(HERE, "workbench/self_review.py")
_SESSIONS = (("am", 9 * 60 + 30, 11 * 60 + 30), ("pm", 13 * 60, 15 * 60))


def current_session(now=None):
    """当前所处盘段：'am' / 'pm' / None（非交易时段或周末）。"""
    now = now or datetime.datetime.now()
    if now.weekday() >= 5:
        return None
    hm = now.hour * 60 + now.minute
    for sid, start, end in _SESSIONS:
        if start <= hm <= end:
            return sid
    return None


def _load_rhythm():
    try:
        with open(RHYTHM_FILE, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    today = datetime.date.today().isoformat()
    if d.get("date") != today:  # 跨日自动重置
        d = {"date": today}
    d.setdefault("prep", {})      # {"am": bool, "pm": bool}
    d.setdefault("round_at", {})  # {"am": "HH:MM:SS", "pm": ...}
    d.setdefault("rounds", {})    # 当日各盘段已选股轮数 {"am": n, "pm": n}
    d.setdefault("pre", False)    # 09:00 预热(下载+情报暖缓存)是否完成
    d.setdefault("tail", False)   # 15:00 尾盘K线拉取是否完成
    d.setdefault("learn", False)  # 15:00 尾盘后的选股自检(记忆+结算)是否完成
    d.setdefault("sum", False)    # 15:10 收盘总结是否已推送
    d.setdefault("etf", False)    # 15:12 ETF低位useCase当日发布 + 推送行情到手机 是否完成
    d.setdefault("hit", {})       # 当日逐轮命中累计 period -> {secid: 次数}
    # 2026-09-11：命中 secid → 名称 快照。累计命中横跨全天，到收盘时该 secid 往往
    # 已不在当轮 data(prepared/groups) 里，只按当轮 data 反查会退化成裸 secid
    # （收盘总结「预备队」只有代码没名称）。累计时把名称一并落盘，结算时再兜底。
    d.setdefault("hit_name", {})
    d.setdefault("lunch", False)  # 11:31 午间盘中总结是否已推（2026-09-08）
    d.setdefault("lunch_snap", False)  # 11:31 午间实时快照选股是否已跑(每日一次, 失败不再重试)
    d.setdefault("snap_at", {})   # 各盘段最近一次盘中实时快照时刻 {"am":"HH:MM:SS"}(节流用)
    d.setdefault("cfz", False)    # 15:00 尾盘后的收盘定格全池重选是否完成(2026-09-10)
    d.setdefault("quad", False)   # 15:26 四周期选股刷新 data/quad_refresh/<today>.json(2026-12-25)
    d.setdefault("tpatrol", False)  # 15:35 做T巡诊回测 data/stats_archive/t_patrol_bt.json(2026-12-26)
    d.setdefault("cand_sig", "")  # 候选构成/实仓建议指纹（10分钟轮推送闸门）
    d.setdefault("push_seg", "")  # 上次微信推送所在盘段（换盘段首轮必推）
    return d


def _save_rhythm(d):
    # 2026-11-18 审查修 P1：守护/手工 --once/双实例可能并发读写 rhythm JSON，
    # 旧版 open("w") 直接截断，崩溃会留残缺 JSON → _load_rhythm 回落 {} → rounds 归零 →
    # 触发重复首轮推送。改为 tmp + os.replace 原子替换（与 _kline_store 同标准）。
    try:
        import tempfile as _tf
        os.makedirs(os.path.dirname(RHYTHM_FILE), exist_ok=True)
        fd, tmp = _tf.mkstemp(prefix="_rhythm_", suffix=".json", dir=os.path.dirname(RHYTHM_FILE))
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        os.replace(tmp, RHYTHM_FILE)
    except OSError as e:  # noqa: BLE001
        print("节奏状态写入失败:", e)
        try:
            ops_note("rhythm_write_fail", str(e))
        except Exception:  # noqa: BLE001
            pass


def rhythm_need_prep(session):
    """本盘段今天是否尚未做过首刷（下载+回溯+拟合）。"""
    return not bool(_load_rhythm()["prep"].get(session))


def rhythm_mark_prep(session):
    """标记本盘段首刷（下载+回溯+拟合）已完成，防止重启/跨日重复跑。"""
    d = _load_rhythm()
    d["prep"][session] = True
    _save_rhythm(d)


def rhythm_round_due(session, interval, now=None):
    """本盘段 prep 已完成且（尚无本轮 或 距上轮≥interval）时应跑一轮选股。"""
    now = now or datetime.datetime.now()
    if current_session(now) != session or rhythm_need_prep(session):
        return False
    last = _load_rhythm()["round_at"].get(session)
    if not last:
        return True  # 段内首轮：prep 完成后立即选股
    try:
        t = datetime.datetime.strptime(last, "%H:%M:%S").time()
        last_dt = datetime.datetime.combine(now.date(), t)
        return (now - last_dt).total_seconds() >= interval
    except ValueError:
        return True


def rhythm_mark_round(session, now=None):
    now = now or datetime.datetime.now()
    d = _load_rhythm()
    d["round_at"][session] = now.strftime("%H:%M:%S")
    _save_rhythm(d)


# 2026-09-17 D 方案：盘中轮无变化时，整点（10/11/13/14 点）发 1 行 ⏭ 跟 _market_scan 节奏对齐
# am/pm 段内整点：am 10:00 / 11:00；pm 13:00 / 14:00
# 排除 09:00（盘前）、11:30（close）、15:00/15:10/15:20（收盘后必推）
ROUND_HOUR_PUSH = {10, 11, 13, 14}


def _is_round_hour(now=None):
    """整点推送时刻判定（D 方案）。am 段：10:00/11:00；pm 段：13:00/14:00。"""
    now = now or datetime.datetime.now()
    return now.minute == 0 and now.hour in ROUND_HOUR_PUSH


def _parse_last_push_at(rhythm):
    """从 rhythm["last_full_push_at"] 解析末次完整推送时间（失败返回 None）。"""
    s = (rhythm or {}).get("last_full_push_at")
    if not s:
        return None
    try:
        return datetime.datetime.strptime(s, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


# ── v3 时刻表辅助（2026-09-08 用户确认）───────────────────────────────────
# 交易日时刻表：
#   09:00        预热：K线增量下载 + 情报扫描(dry)暖缓存（美股隔夜/韩股开盘/快讯研报）
#   09:20        开盘前大盘速览：4指数同轴叠加图 + 强弱结论 + 🧭期货与库存速览
#   09:30~11:20  上午 12 轮（09:30 首次，之后每 10 分钟）
#   11:31-12:00  午间盘中总结（每日一次）
#   13:00~14:30  下午 10 轮（每 10 分钟）；14:30 后不再盘中选股，避免尾盘诱导
#   15:00        尾盘最后一次 K 线拉取（仅下载，不再选股）
#   15:10        收盘总结：当日选股汇总 + 持仓回顾 + 纪律 + 鼓励（无做T/买卖点指令）
#   15:12        ETF低位 usecase 当日发布（XML 单一源）+ 推送行情到手机 + 宽基ETF份额快照 + 拐点预警（每日一次）
# 盘中轮推送策略：候选构成/实仓建议有变化才推且完整推（含与上轮重复入选的标的），
# 无变化不推送（仍上传 COS）。守护/选股过程错误写入 _daemon_ops.jsonl。
OPS_LOG = os.path.join(HERE, "daemon", "run", "_daemon_ops.jsonl")


def ops_note(kind, msg):
    """守护/选股过程错误留痕（追加 JSONL，供后续矫正）。

    2026-12-08：该文件从来不轮转，实测涨到 **240MB**（占仓库最大文件第 4）。
    这里做大小守卫：>20MB 时只保留尾部 3000 行，避免无限增长。
    """
    try:
        if os.path.exists(OPS_LOG) and os.path.getsize(OPS_LOG) > 20 * 1024 * 1024:
            with open(OPS_LOG, encoding="utf-8", errors="replace") as f:
                tail = f.readlines()[-3000:]
            with open(OPS_LOG, "w", encoding="utf-8") as f:
                f.write('{"ts":"", "kind":"rotate", "msg":"ops log rotated >20MB"}\n')
                f.writelines(tail)
    except OSError:
        pass
    try:
        with open(OPS_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps({
                "ts": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "kind": kind, "msg": msg}, ensure_ascii=False) + "\n")
    except OSError as e:
        print("ops_note 写入失败:", e)


def rhythm_need_flag(key):
    return not bool(_load_rhythm().get(key))


def rhythm_mark_flag(key):
    d = _load_rhythm()
    d[key] = True
    _save_rhythm(d)


def _slot_of(now=None):
    """守护档位：pre8(08:00-08:59) / pre(09:00-09:29) / am(09:30-11:30) / pm(13:00-14:30) / None。
    14:31 之后由 daemon 空档分支处理「尾盘拉取 + 收盘总结 + 15:20 复盘」。"""
    now = now or datetime.datetime.now()
    if now.weekday() >= 5:
        return None
    hm = now.hour * 60 + now.minute
    if hm < 8 * 60:
        return None
    if hm < 9 * 60:
        return "pre8"
    if hm < 9 * 60 + 30:
        return "pre"
    if hm <= 11 * 60 + 30:
        return "am"
    if hm < 13 * 60:
        return None
    if hm <= 14 * 60 + 30:
        return "pm"
    return None


def _is_quarter(now=None):
    now = now or datetime.datetime.now()
    return now.minute % 15 == 0


def _today_at(hour, minute=0):
    now = datetime.datetime.now()
    return now.replace(hour=hour, minute=minute, second=0, microsecond=0)


def _today_str():
    """今天的 YYYY-MM-DD 字符串。

    2026-09-16 补：_reversal_patterns_lines / _macro_events_lines 都调用了本函数，
    但这个函数当时不存在 → NameError 被 except 吞掉，导致「宏观事件行」静默失效、
    「底部反转形态」一直显示「扫描失败(NameError ...)」。
    """
    return datetime.datetime.now().strftime("%Y-%m-%d")


def next_weekday_0900(now=None):
    now = now or datetime.datetime.now()
    d = now.date()
    while True:
        d += datetime.timedelta(days=1)
        if d.weekday() < 5:
            return datetime.datetime.combine(d, datetime.time(9, 0))


def next_weekday_at(now, hour, minute=0):
    """下一个交易日的 hour:minute（跳过周末）。"""
    d = now.date() + datetime.timedelta(days=1)
    while d.weekday() >= 5:
        d += datetime.timedelta(days=1)
    return datetime.datetime.combine(d, datetime.time(hour, minute))


def _next_slot_at(now=None):
    """空档期下一个动作点。"""
    now = now or datetime.datetime.now()
    hm = now.hour * 60 + now.minute
    if hm < 8 * 60:
        return _today_at(8, 0)   # 08:00 盘前情报
    if hm < 9 * 60:
        return _today_at(9, 0)
    if hm < 9 * 60 + 30:
        return _today_at(9, 30)
    if hm < 13 * 60:
        return _today_at(13, 0)
    if hm < 15 * 60:
        return _today_at(15, 0)   # 尾盘K线
    if hm < 15 * 60 + 10:
        return _today_at(15, 10)  # 收盘总结
    return next_weekday_0900(now)


def _sleep_until(dt, stop_check=None):
    """睡到墙钟时刻 dt。每步用当前时间重算剩余，避免系统睡眠/休眠冻结
    time.sleep 递减计数导致"睡过头"（跨周末/整夜长睡必须按墙钟，勿改回递减式）。"""
    while True:
        if stop_check is not None and stop_check():
            return
        now = datetime.datetime.now()
        if now >= dt:
            return
        time.sleep(min(0.5, (dt - now).total_seconds()))


def _run_script(script, log=print, stop_check=None, extra=None, timeout=None):
    """子进程执行脚本并回显输出；返回是否成功。

    2026-12-07：默认 180s 超时（PUBLISH_SCRIPT_TIMEOUT 可调），避免子进程挂起
    「不输出也不退出」把整个守护主循环卡死（首刷 / 云同步都出现过）。
    """
    cmd = [_py_exe(), script] + (extra or [])
    try:
        _tmo = timeout
        if _tmo is None:
            try:
                _tmo = max(30, int(os.environ.get("PUBLISH_SCRIPT_TIMEOUT", "180")))
            except (TypeError, ValueError):
                _tmo = 180
        proc = subprocess.Popen(
            cmd, creationflags=_NOWIN, cwd=os.path.dirname(script),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        try:
            out = proc.communicate(timeout=_tmo)[0] or ''
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            log("  ✗ %s 超时（%ds），已终止" % (os.path.basename(script), _tmo))
            return False
        for line in (out or '').splitlines():
            if line.strip():
                log("    | " + line.rstrip())
        if proc.returncode != 0:
            log("  ✗ %s 失败 (exit=%d)" % (os.path.basename(script), proc.returncode))
            return False
        log("  ✓ %s 完成" % os.path.basename(script))
        return True
    except Exception as e:  # noqa: BLE001
        log("  ✗ %s 异常：%s" % (os.path.basename(script), e))
        ops_note("script_error", "%s: %s" % (script, e))
        return False


def _push_market_image(log=print, days=125, data=None, pct=True, dev=False, text=None):
    """生成并推送「大盘5指数图」（企微 image；失败仅留痕，不影响文本推送）。

    窗起点默认锚定到数据最新年份的 3 月 1 日（2026-09-30 用户要求：从 3 月份开始统计、
    周期 6 个月）；由 _index_market_chart 内部 _season_start 控制，days 仅作兜底。
    pct=True（2026-09-09 用户选定）推起点归一化涨跌幅折线图——0% 对齐看五指数
    相对强弱/背离，比真实点位蜡烛更清晰；data 传现成刷新结果时图与正文用同一快照。
    text：随图发送的文本说明（大盘五指数强弱结论等）。None 且 data 非空时，自动用
    _index_market_chart.verdict_text 生成（**与微信群正文同源**）——保证图片走 QQ邮箱
    兜底时，邮件正文也带文本（2026-09-29 用户要求：推送图片进 QQ邮箱 要同时粘贴文本）。
    """
    try:
        from market import index_market_chart as imc 
        if dev:
            ok, png = imc.render_deviation_png(data=data)
        elif pct:
            ok, png = imc.render_pct_png(data=data)
        else:
            ok, png = imc.render_png(data=data)
        if not ok:
            log("大盘图生成失败，跳过图片推送")
            return False
        # 随图文本：显式传入优先；否则用五指数结论文本（与微信群正文同源）
        if text is None and data is not None:
            try:
                text = imc.verdict_text(table=False, data=data)
            except Exception:  # noqa: BLE001
                text = None
        sent = push_channel.send_image(png, load_notify_cfg(), body=text,
                                   title="📊 大盘指数图 · " + os.path.basename(png))
        if sent:
            log("✓ 大盘5指数图已推送: %s" % os.path.basename(png))
        else:
            log("大盘图未推送（渠道不支持 / 未配置企微机器人）")
        return sent
    except Exception as e:  # noqa: BLE001
        log("大盘图推送异常：%s" % e)
        ops_note("index_img_error", repr(e))
        return False


def _index_chart_part(data=None, dev=True):
    """渲染「大盘五指数+黄金图」（归一化折线 / 同轴日K / 相对上证偏离），返回 part（**不发送**）。

    返回 {title, body, paths[]}；全部渲染失败返回 None。
    """
    try:
        from market import index_market_chart as imc 
        if data is None:
            data = imc.refresh()
        paths = []
        renders = [imc.render_pct_png, imc.render_png]
        if dev:
            renders.append(imc.render_deviation_png)
        for fn in renders:
            try:
                ok_i, png_i = fn(data=data)
            except Exception:  # noqa: BLE001
                continue
            if ok_i and png_i and os.path.isfile(png_i) and png_i not in paths:
                paths.append(png_i)
        if not paths:
            return None
        body = ("大盘五指数+黄金图（上证/中证A500/科创50/沪深300/创业板/COMEX黄金："
                "① 起点归一化涨跌幅折线 ② 同轴真实点位日K蜡烛（黄金单位美元/盎司）"
                " ③ 相对上证偏离）")
        try:
            body += "\n\n" + imc.verdict_text(table=False, data=data)
        except Exception:  # noqa: BLE001
            pass
        return dict(title="📊 大盘五指数+黄金图", body=body, paths=paths)
    except Exception as e:  # noqa: BLE001
        ops_note("index_chart_error", repr(e))
        return None


def _email_index_charts(title, cfg, data=None, dev=True):
    """单发一封「大盘五指数+黄金图」邮件（盘中总结 / 收盘总结用）。"""
    part = _index_chart_part(data=data, dev=dev)
    if not part:
        return False
    return push_channel.send_mail_digest(title, [part], cfg)


def _render_pre_pick_from_bundle(out, log=print):
    """盘前情报候选池为空时，回退渲染 PC 主算 19 列主表（列列有值，不再整张空白）。

    2026-11-07 用户反馈「pre_pick 很多信息缺空」：根因是 `_daily_intel` 落盘只留
    5 个字段 + 09:00 空 picks 覆盖 08:00 结果。这里保证即使情报侧空池，
    盘前表也用当日 PC 主算产出的真实数据出图。
    """
    try:
        from report import table_img as ti 
        from util import useful_cols as uc 
        path = os.path.join(os.path.dirname(HERE), "data", "push_latest.json")
        with open(path, encoding="utf-8") as f:
            _doc = json.load(f)
        # 2026-12-10：只允许用**当日**主表；隔夜包不能补成今天的候选。
        if str(_doc.get("asof") or "")[:10] != datetime.date.today().isoformat():
            log("盘前候选：今日尚未选股（push_latest 仍是 %s 的旧包，不回退复用）"
                % (_doc.get("asof") or "?"))
            return None
        sec = ((_doc.get("items") or {}).get("picks") or {})
        hdr = sec.get("header") or []
        if not hdr:
            return None
        # 2026-11-07 用户口径：所有股票表统一 19 列，不再只挑 10 列子集。
        # from_table 按列名投影，兼容 17/36 列旧归档表头。
        cols, rows = uc.from_table(hdr, sec.get("rows") or [], section="PC精选")
        if not rows:
            return None
        os.makedirs(os.path.dirname(out), exist_ok=True)
        ti.render_multi_table(
            "开盘前候选标的（PC 主算）",
            [{"title": "PC 精选（19 列统一口径）", "header": cols, "rows": rows}],
            out, note="盘前情报候选池为空 → 回退 push_latest.json 的 PC 主算主表（19 列统一口径）")
        return out
    except Exception as e:  # noqa: BLE001
        log("候选表回退渲染失败: %s" % e)
        return None


def _pre_market_pick_table(log=print):
    try:
        from news import daily_intel as di 
        picks = []
        if os.path.exists(di.INTEL_JSON):
            with open(di.INTEL_JSON, encoding="utf-8") as f:
                picks = json.load(f).get("picks") or []
        out = os.path.join(di.TABLE_DIR, "_pre_picks_%s.png" % datetime.date.today().strftime("%Y%m%d"))
        if picks:
            return di.render_pick_table(picks, out, "开盘前候选标的")
        # 2026-12-10：没有当日盘前候选就返回空，禁止再回退 push_latest/昨日账本。
        log("盘前候选：今日情报 picks 为空，不出表（禁止用隔夜数据补）")
        return None
    except Exception as e:  # noqa: BLE001
        log("候选标的表生成失败: %s" % e)
        return None


def _pre_market_part(log=print):
    """构建「开盘前大盘速览」：五指数强弱结论 + 🧭期货速览 + 四根宏观哨兵 + 候选标的表图。

    **不发送**，返回 part = {title, body, paths[], data}；五指数数据只在线拉一次
    （文本 / 指数图 / 候选表共用同一快照，data 供指数图复用）。
    """
    try:
        from market import index_market_chart as imc 
        data = imc.refresh()
        text = ("📊 五指数+黄金 强弱结论（指数图见邮件附件）：\n"
                "① 起点归一化涨跌幅折线——0% 对齐看相对强弱/背离（含 COMEX 黄金）\n"
                "② 同轴真实点位日K蜡烛——看均线纠缠与形态（含 COMEX 黄金，单位美元/盎司）\n\n"
                + imc.verdict_text(table=False, data=data))
        try:
            from macro import macro_futures as mf 
            extra = mf.render_futures()
            if extra:
                text += "\n\n" + "\n".join(extra)
        except Exception as e:  # noqa: BLE001
            log("期货库存速览获取失败: %s" % e)
            ops_note("macro_fut_fail", repr(e))
        try:
            import news.macro_sentinel as msent
            s_lines = msent.render_sentinel_lines()
            if s_lines:
                text += "\n\n" + "\n".join(s_lines)
        except Exception as e:  # noqa: BLE001
            log("宏观哨兵获取失败: %s" % e)
            ops_note("macro_sentinel_fail", repr(e))
        png_pick = _pre_market_pick_table(log)
        return dict(title="🌅 开盘前大盘速览 %s" % datetime.date.today().strftime("%m-%d"),
                    body=text, paths=[png_pick] if png_pick else [], data=data)
    except Exception as e:  # noqa: BLE001
        log("开盘前大盘速览构建失败：%s" % e)
        ops_note("pre_msg_error", repr(e))
        return None


def _push_pre_market(dry, log=print):
    """单发「开盘前大盘速览」：微信文本 + 候选表图 + 指数图邮件。"""
    part = _pre_market_part(log=log)
    if not part:
        return False
    if dry:
        log("[dry] 开盘前大盘速览（不推送）：\n" + part["body"])
        return True
    cfg = load_notify_cfg()
    sent_txt = _push_wechat(part["title"], part["body"], cfg)
    try:
        _email_index_charts(part["title"], cfg, data=part.get("data"))
    except Exception as _e:  # noqa: BLE001
        log("盘前指数图邮件发送失败（不阻塞）: %s" % _e)
    # 2026-11-06 用户口径：非交易时间不推「盘外选股」图片；选股表格直接复制到
    # 邮件正文（打开邮件一眼看到），不再把 PNG 截图当附件发。
    sent_pick = False
    try:
        _ok_gate, _why = push_channel.push_gate_ok("盘外选股", "")
        if not _ok_gate:
            log("盘外选股表格邮件跳过（非交易时段门控）：" + _why)
            return sent_txt
        _parts = []
        try:
            from push import push_bundle as _PB 
            _sec = _PB.pick_section()
            if _sec.get("rows"):
                _parts.append({"title": "📊 候选标的（正文表格）",
                               "header": _sec.get("header") or [],
                               "table_rows": _sec.get("rows") or [],
                               "body": _sec.get("note") or ""})
        except Exception as _e:  # noqa: BLE001
            log("结构化选股表读取失败（不阻塞）：%s" % _e)
        _parts.append({"title": part["title"] + " · 正文", "body": part["body"]})
        _t = "📊 开盘前选股表格 " + datetime.date.today().strftime("%m-%d")
        sent_pick = bool(push_channel.push_html_mail(
            _t, push_channel.parts_to_html(_t, _parts)))
    except Exception as e:  # noqa: BLE001
        log("候选表正文邮件失败：%s" % e)
    return sent_txt or sent_pick


def _morning_digest_pre8(dry, log=print, send_at=None):
    """08:30 盘前情报采集（2026-11-06 起**不再发邮件**）。

    内容：板块情报 + 板块PEG早报 + 日历季节律 + 上证年度叠加 + 大跌四联图 + 大盘五指数+黄金图。
    用户口径：取消 08:30 盘前合集邮件，只保留 09:00 那封；本函数仍逐项 build_xxx()
    并存库落盘（供 09:00 合集与复盘消费），但不调用任何发送通道。
    send_at / dry 仅为兼容旧调用保留，不再生效。
    """
    from news import daily_intel as di 
    parts = []
    pre8_light = os.path.join(os.path.dirname(HERE), "data", "pre8_light_parts.json")

    # 2026-11-07 用户口径：8:30 合集取消后，把**还能用的文字/表格**并进 09:00，
    # 图全砍。删掉：sector_*.png / cards_*.png（板块情报已有文字）、
    # index_year_overlay_*.png（年度视角日更无意义）、crash_dashboard_*.png、
    # 板块PEG早报_*.xlsx、以及与 09:00 完全同名的 3 张大盘指数图（重复发两遍）。
    # 保留：板块情报正文、PEG 早报表、日历季节律、大跌抄底纪律文字。
    p_intel = di.build_slot("pre8", log=log)
    parts.append(dict(title="📰 板块情报（08:30）", body=p_intel["content"], paths=[]))

    try:
        from market import board_peg_report as bpr 
        _secs, _stat, _rows = bpr.build_rows(kinds=bpr.DEFAULT_KINDS, top=10, log=log)
        if _rows:
            parts.append(dict(title="📊 板块PEG早报 " + datetime.date.today().strftime("%Y%m%d"),
                              body=bpr._brief(_rows, _stat), paths=[],
                              header=bpr.PEG_HEAD,
                              table_rows=[r["cells"] for r in _rows]))
    except Exception as e:  # noqa: BLE001
        log("板块 PEG 早报失败（不阻塞）: %s" % e)

    try:
        from util import calendar_season as cs 
        clines = cs.card()
        if clines:
            parts.append(dict(title="📅 日历季节律", body="\n".join(clines), paths=[]))
    except Exception as e:  # noqa: BLE001
        log("日历季节律卡失败（不阻塞）: %s" % e)

    try:
        from crash import crash_dashboard as cdash 
        _out, ctext = cdash.build(dash_chart=False)   # 只出文字，不出四联图
        if ctext:
            parts.append(dict(title="📉 大跌后的抄底纪律（文字）", body=ctext, paths=[]))
    except Exception as e:  # noqa: BLE001
        log("大跌抄底纪律文字失败（不阻塞）: %s" % e)

    # 落盘给 09:00 复用（不重复联网/不重复出图）；带日期，隔天自动失效。
    try:
        import json as _j
        _j.dump({"date": datetime.date.today().isoformat(), "parts": parts},
                open(pre8_light, "w", encoding="utf-8"), ensure_ascii=False)
    except Exception as e:  # noqa: BLE001
        log("pre8 轻量段落盘失败（不阻塞）: %s" % e)

    # 2026-11-07 用户指出「信息都在 9:00 后获取」：数据本来就是 08:30 采集的，
    # 只是随 09:00 那封邮件才可见。这里把轻量段即时写进 push_latest.json
    # items.pre8 并上传 COS，APK 08:30 下载即可看到；邮件仍只 09:00 一封。
    try:
        from push import push_bundle as PB 
        # build() 会自动并入当天 pre8_light_parts.json；08:30 是时效点，强制上行一次。
        PB.publish_push_bundle("pre8_light", force=True)
        log("✓ 08:30 轻量段已即时同步 push_latest.json items.pre8 → COS")
    except Exception as e:  # noqa: BLE001
        log("08:30 即时同步失败（不阻塞）: %s" % e)

    di.persist_slot(p_intel, pushed=False,
                    err="按用户要求停用 08:30 合集邮件（文字表格并入 09:00）", log=log)
    log("08:30 盘前情报已采集（%d 段文字/表格并入 09:00；本轮不再生成任何图片）"
        % len(parts))
    return True


def _dump_pre9_csv(parts, log=print):
    """09:00 合集的结构化段 → **一个多分段 CSV**（2026-11-07 用户定稿）。

    只收有 header + 表格行的段；纯文字段（板块情报正文 / 日历季节律 / 抄底纪律 /
    环境提示）留在邮件正文里，不进 CSV（否则会出现大片空列）。各段自带表头，
    首列「分段」区分，Excel 按分段筛选即可逐表看 —— 与 `盘中选股_*.csv` 同构，
    一个文件即可归档 / COS / APK 一次拉取，不散落成 4~5 个小文件。
    """
    try:
        from report import table_csv as tcsv 
    except Exception as e:  # noqa: BLE001
        log("盘前合集 CSV：_table_csv 不可用 %s" % e)
        return None
    secs = []
    for p in parts or []:
        hdr = list(p.get("header") or [])
        rows = p.get("table_rows") or p.get("rows") or []
        if hdr and rows:
            secs.append({"title": p.get("title") or "盘前合集",
                         "header": hdr, "body": [list(r) for r in rows]})
    if not secs:
        return None
    try:
        day = datetime.date.today().strftime("%Y%m%d")
        path = os.path.join(TABLE_IMG_DIR, "盘前合集_%s.csv" % day)
        out = tcsv.write_csv(path, secs, secs[0]["header"])
        if out:
            log("✓ 盘前合集 CSV：%s（%d 段）" % (os.path.basename(out), len(secs)))
        return out
    except Exception as e:  # noqa: BLE001
        log("盘前合集 CSV 写盘失败（不阻塞）: %s" % e)
        return None


def _morning_digest_pre9(dry, log=print):
    """09:00 盘前合集：亚太情报 + 08:30 精简段 + 候选主表 + 指数图 → 一封邮件。"""
    from news import daily_intel as di 
    parts, texts = [], []

    p_intel = di.build_slot("pre9", log=log)
    parts.append(dict(title=p_intel["title"], body=p_intel["content"], paths=[]))
    texts.append(p_intel["content"])

    # 2026-11-07 用户口径：并入 08:30 的轻量文字/表格段（读落盘，不重复联网、不带图）。
    try:
        import json as _j
        _f = os.path.join(os.path.dirname(HERE), "data", "pre8_light_parts.json")
        _d = _j.load(open(_f, encoding="utf-8"))
        if _d.get("date") == datetime.date.today().isoformat():
            for _p in _d.get("parts") or []:
                parts.append(_p)
            log("✓ 已并入 08:30 轻量段 %d 段" % len(_d.get("parts") or []))
    except Exception as _e:  # noqa: BLE001
        log("并入 08:30 轻量段失败（不阻塞）: %s" % _e)

    # 环境提示层（2026-10-30）：趋势/震荡、红利-成长风格、券商温度 —— 只提示、不进打分
    try:
        from util import env_hint as _env_hint 
        p_env = _env_hint.build(log=log)
        if p_env:
            parts.append(p_env)
            texts.append(p_env["body"])
    except Exception as e:  # noqa: BLE001
        log("环境提示构建失败（不阻塞）: %s" % e)

    p_pre = _pre_market_part(log=log)
    if p_pre:
        # 2026-11-07：候选标的 PNG 不再当附件，改铺成正文 HTML 表格
        # （与盘中选股 / push_latest.json items.picks 同一份结构化数据）。
        parts.append(dict(title=p_pre["title"], body=p_pre["body"], paths=[]))
        texts.append(p_pre["body"])
        try:
            from push import push_bundle as _PB 
            _sec = _PB.pick_section()
            if _sec.get("rows"):
                parts.append(dict(title="📊 候选标的（正文表格）",
                                  header=_sec.get("header") or [],
                                  table_rows=_sec.get("rows") or [],
                                  body=_sec.get("note") or "", paths=[]))
        except Exception as _e:  # noqa: BLE001
            log("候选标的正文表格失败（不阻塞）: %s" % _e)

    p_idx = _index_chart_part(data=(p_pre or {}).get("data"))
    if p_idx:
        parts.append(p_idx)

    title = "🌅 09:00 盘前合集 · %s" % datetime.date.today().strftime("%Y-%m-%d")
    if dry:
        log("[dry] 09:00 盘前合集（不推送）：%d 段" % len(parts))
        return True
    # 结构化表落一份多分段 CSV（纯文字段不进 CSV，只留在邮件正文）
    _dump_pre9_csv(parts, log=log)
    # 09:00 也即时刷新一次 push_latest（含 08:30 轻量段），APK 无需等盘中首轮。
    _push_latest_now(log=log)
    cfg = load_notify_cfg()
    # 只发一封 HTML 邮件；send_mail_digest 内含「同日同标题幂等锁」，
    # rhythm 标记丢失 / pre9 与 pre_msg 双 flag / 失败重试都不会再发第二封。
    ok = push_channel.send_mail_digest(title, parts, cfg)
    # 微信侧只留一行短提醒，且**禁止回落 QQ 邮箱 / 禁止落盘排队**：
    # 11-06 09:06 日志实测 pushplus handshake timeout 后，整份汇总文本
    # 沿兜底链落到 QQ 邮箱，正是「同一标题第二封邮件」的根因。
    # 邮件 HTML 正文已包含全部 parts 内容，微信不需要再复制一份长文本。
    try:
        push_channel.push(title, "盘前合集已发邮件（%d 段，正文含全部内容）" % len(parts),
                          cfg, relay=False, email_fallback=False)
    except Exception as _e:  # noqa: BLE001
        log("盘前合集微信短提醒失败（不影响邮件）：%s" % _e)
    di.persist_slot(p_intel, pushed=ok, log=log)
    log("✓ 09:00 盘前合集：1 封 HTML 邮件（附件 %d）+ 1 条微信短提醒，%s"
        % (sum(len(p["paths"]) for p in parts), "成功" if ok else "失败"))
    return ok


def _prefetch_indexes(log=print):
    """09:00 预热先行刷新四大指数缓存（data/index_market.json 在线拉取）。

    保证 09:20 开盘速览（结论文本 + XY 轴蜡烛图）用的必然是最新收盘数据；
    在线失败自动回退本地缓存，且失败不阻塞预热主流程（09:20 速览还会再在线重试）。
    """
    try:
        from market import index_market_chart as imc 
        out = imc.refresh()
        parts = []
        for code, name in imc.INDEXES:
            snaps = (out.get(code) or {}).get("snaps") or []
            if snaps:
                last = snaps[-1]
                parts.append("%s %.0f(%+.1f%%)" % (name, last.get("close") or 0,
                                                   last.get("changePct") or 0))
        log("[09:00 预热] 四指数已刷新: %s" % (" | ".join(parts) if parts else "（无数据）"))
    except Exception as e:  # noqa: BLE001
        log("[09:00 预热] 四指数刷新失败（忽略，09:20 速览仍会在线重试）: %s" % e)


def run_pre_preheat(log=print, stop_check=None):
    """09:00 预热：K线增量下载 → 四指数先行拉取 → 情报扫描(dry 暖缓存)。"""
    log("[09:00 预热] 下载K线增量 + 四指数刷新 + 情报扫描暖缓存（美股/韩股开盘前）…")
    steps = ((PREP_DOWNLOAD, None),
             (os.path.join(HERE, "market/market_scan.py"), ["--once", "--dry"]))
    for script, extra in steps:
        if stop_check is not None and stop_check():
            return False
        log("  ▶ %s" % os.path.basename(script))
        if not _run_script(script, log=log, stop_check=stop_check, extra=extra):
            return False
    _prefetch_indexes(log)
    rhythm_mark_flag("pre")
    log("[09:00 预热] 完成，等待 09:20 开盘速览 / 09:30 首轮选股")
    return True


def run_tail_kline(log=print, stop_check=None):
    """15:00 后最后一次K线拉取（仅下载收盘数据，不再选股）。"""
    log("[15:00 尾盘] 最后拉取一次当日K线（收盘定格）…")
    if _run_script(PREP_DOWNLOAD, log=log, stop_check=stop_check):
        rhythm_mark_flag("tail")
        log("[15:00 尾盘] K线拉取完成")
        return True
    # 2026-12-15：子进程被环境拦截(exit=5 秒退) → **进程内**兜底（与 09:00 预热 /
    # 15:25 收盘补 K 线同款，见 AGENTS.md §179.2）。
    # 少了这段会有两个后果：① 当日 K 线永远补不上（停在 T-1）；② 「tail」标记不置位
    # → 主循环每次都重跑 15:00 槽位 → 原地死循环（实测 22:02~22:35 刷了 16 万行日志 / 12MB）。
    log("  ↻ 子进程不可用 → 改用进程内增量更新（不 spawn 子进程）")
    if _inproc_update_kline(log):
        rhythm_mark_flag("tail")
        log("[15:00 尾盘] K线拉取完成（进程内）")
        try:
            _kline_coverage_note(log)
        except Exception:                                        # noqa: BLE001
            pass
        return True
    ops_note("tail_fail", "尾盘K线拉取失败")
    return False


def _run_python_dag(extra, log=print, stop_check=None, out=None):
    """跑 AutoQuant/usecase_screen.py 子进程并流式打日志。返回 bool。"""
    args = [_py_exe(), PREP_DAG] + (["--out", out] if out else []) + extra
    try:
        proc = subprocess.Popen(args, creationflags=_NOWIN, cwd=os.path.dirname(PREP_DAG),
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, encoding="utf-8", errors="replace",
                                bufsize=1,
                                env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        if "--snapshot" in (extra or []):
            try:
                os.makedirs(os.path.dirname(_SNAP_LOCK), exist_ok=True)
                with open(_SNAP_LOCK, "w", encoding="utf-8") as _f:
                    _f.write(str(proc.pid))
            except OSError:
                pass
        for line in proc.stdout:
            line = line.rstrip()
            if line:
                log("    | " + line)
        proc.wait()
        if "--snapshot" in (extra or []):
            try:
                os.remove(_SNAP_LOCK)
            except OSError:
                pass
        if proc.returncode == 0:
            return True
        # 2026-12-14：exit=5（本机沙箱拦截子进程）→ 进程内补跑，避免整段 0 票。
        if proc.returncode == 5:
            log("    ↻ DAG 子进程 exit=5（环境拦截）→ 进程内重跑")
            return _inproc_dag_screen(log, extra)
        return False
    except (MemoryError, OSError) as e:  # noqa: BLE001
        # 2026-12-08：页面文件耗尽（WinError 1455）会让 Popen 直接抛异常，异常文本可能为空
        # （MemoryError）→ 以前只打一行「子进程异常」，看不出是 OOM。这里显式识别并冷却 20 分钟，
        # 避免每轮都去撞一次、把 QMT/守护一起拖崩。
        global _DAG_OOM_UNTIL
        _msg = str(e) or type(e).__name__
        _oom = isinstance(e, MemoryError) or "1455" in _msg or "页面文件" in _msg or "memory" in _msg.lower()
        log("usecase_screen 子进程异常：%s%s" % (_msg, "（判定为内存耗尽）" if _oom else ""))
        ops_note("dag_sub_error", _msg)
        if _oom:
            _DAG_OOM_UNTIL = time.time() + 20 * 60
            log("  ⚠ 内存不足：暂停盘中快照/重 DAG 20 分钟（避免连锁 OOM）")
        return False
    except Exception as e:  # noqa: BLE001
        log("usecase_screen 子进程异常：%s %s" % (type(e).__name__, e))
        ops_note("dag_sub_error", repr(e))
        return False


def _commit_headroom_mb():
    """当前「提交余量」MB（RAM+页面文件还能再提交多少）。取不到返回 None。

    2026-12-08 事故：15.7GB 内存 + 25.6GB 页面文件，多进程各 load 一份 413MB kline_store
    （≈1.5-2GB/进程），最后一轮快照子进程 Popen 直接 WinError 1455 → bridge/QMT 一起崩。
    """
    try:
        import ctypes

        class _M(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong),
                        ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

        m = _M()
        m.dwLength = ctypes.sizeof(_M)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
            return None
        return int(m.ullAvailPageFile / (1024 * 1024))
    except Exception:  # noqa: BLE001
        return None


_SNAP_LOCK = os.path.join(ROOT, "data", "records", "_snap_running.lock")
_DAG_OOM_UNTIL = 0.0     # 子进程因内存失败后的冷却截止（epoch）


def _snap_busy():
    """上一次快照子进程是否还在跑（防并发；每个子进程 ≈2GB）。"""
    try:
        st = os.stat(_SNAP_LOCK)
        if time.time() - st.st_mtime > 30 * 60:
            return False
        pid = int(open(_SNAP_LOCK, encoding="utf-8").read().strip() or 0)
        if pid <= 0:
            return False
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    except (OSError, ValueError):
        return False


SNAPSHOT_GAP_MIN = 0  # 盘中实时快照刷新间隔（分钟）。0 = 每轮必刷。
# 2026-09-12 用户要求「每一次选股都要更新」：守护轮本身已按 10 分钟一次（interval=600，
# 2026-09-13 由 900 改），若再按 30 分钟节流，则相邻两轮共用同一份快照、候选列表整段不变。
# 故取消节流，每轮开始都重跑一次盘中实时快照（qtg 批量约 20s），使「当日选股」逐轮随盘刷新。


def _snap_should_refresh(session, now=None):
    """该盘段距上次实时快照是否已满 SNAPSHOT_GAP_MIN 分钟（无记录/间隔=0=该刷）。"""
    now = now or datetime.datetime.now()
    d = _load_rhythm()
    last = (d.get("snap_at") or {}).get(session) or ""
    if not last:
        return True
    try:
        hh, mm = int(last[:2]), int(last[3:5])
        last_dt = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    except (ValueError, IndexError):
        return True
    return (now - last_dt).total_seconds() >= SNAPSHOT_GAP_MIN * 60


def _mark_snapshot(session, now=None):
    """记录本盘段最近一次实时快照时刻（供节流）。session=None(午间)时不动节流。"""
    if not session:
        return
    now = now or datetime.datetime.now()
    d = _load_rhythm()
    d.setdefault("snap_at", {})[session] = now.strftime("%H:%M:%S")
    _save_rhythm(d)


def run_intraday_snapshot(session=None, log=print, stop_check=None):
    """盘中实时快照选股（asof=今日，qtg 批量实时价，绝不写历史缓存）→ DAG_LUNCH_FILE。

    2026-09-11：原只在 11:31 跑一次（仅午间总结用）。而盘中各轮推送的「当日选股」
    主线读 dag_screen_latest.json —— 那是 15:00 收盘定格才有当日结果，于是 09:30-14:30
    一整天主线都是一份 T-1 结果（用户反馈「当日选股候选一天不变」）。现盘中每
    SNAPSHOT_GAP_MIN 分钟刷新一份今日实时快照，各轮/午间总结共用；失败保留上一份、
    不阻塞轮次（写 ops 留痕）。收盘定格仍由 run_close_freeze 写 latest。
    """
    if stop_check is not None and stop_check():
        return False
    today = datetime.date.today().strftime("%Y%m%d")
    # 2026-12-08 OOM 防线：并发/内存不足时跳过本轮快照（返回 False 不阻塞整轮推送）
    if _snap_busy():
        log("[盘中快照] 上一轮快照子进程仍在跑 → 本轮跳过（防并发吃内存）")
        return False
    if time.time() < _DAG_OOM_UNTIL:
        log("[盘中快照] 近期子进程内存失败（WinError1455）→ 冷却中，跳过本轮")
        return False
    _free = _commit_headroom_mb()
    if _free is not None and _free < 1500:
        log("[盘中快照] 提交余量仅 %d MB < 1500 → 跳过本轮（防 OOM 拖垮 QMT）" % _free)
        ops_note("snap_skip_lowmem", "commit headroom %d MB" % _free)
        return False
    log("[盘中快照] 实时选股 asof=%s：QMT/腾讯 当日价 → XML DAG …" % today)
    # 2026-12-08 OOM 治理：快照子进程改用轻量 K 线（默认 800 根，峰值 ~0.6GB vs ~3GB）。
    # A/B：2026-11-13 / 2026-09-30 两个锚点，全量 vs 轻量 短线/中线/长线 选股集合完全一致。
    _light = str(os.environ.get("SNAPSHOT_LIGHT_BARS", "800") or "").strip()
    _extra = ["--snapshot", today]
    if _light and _light != "0":
        _extra += ["--light-bars", _light]
    if not _run_python_dag(_extra, log=log, stop_check=stop_check,
                           out=DAG_LUNCH_FILE):
        ops_note("intraday_snap_fail", "盘中实时快照选股失败(本轮退回 T-1 主线)")
        return False
    _mark_snapshot(session)
    log("[盘中快照] 完成 → %s" % os.path.basename(DAG_LUNCH_FILE))
    return True


def run_lunch_snapshot(log=print, stop_check=None):
    """11:31 午间实时快照（每日一次；失败不重试、不阻塞午间总结，退回 T-1 主线）。"""
    log("[11:31 快照] 午间实时快照：全池当日价 → XML DAG asof=今日 …")
    if not run_intraday_snapshot(session=None, log=log, stop_check=stop_check):
        ops_note("lunch_snap_fail", "午间实时快照选股失败(退回T-1主线)")
        return False
    log("[11:31 快照] 午间实时快照完成 → %s" % DAG_LUNCH_FILE)
    # 2026-12-23：午间收盘自动生成复盘缓存（exe「统计→复盘」打开即显示）
    try:
        from review import review_auto as _RA
        _d = _RA.build("午间收盘")
        log("[11:31 复盘] 午间复盘缓存已生成 %d 行" % len(_d.get("rows") or []))
    except Exception as _e:  # noqa: BLE001
        log("[11:31 复盘] 生成失败: %s" % str(_e)[:100])
    return True


def run_close_freeze(log=print, stop_check=None):
    """15:00 尾盘固化日K后，追加一次收盘定格全池精筛（asof=今日）覆盖 dag_screen_latest。
    这是当日唯一权威收盘结果（此前盘中轮均基于 T-1 缓存/asof 昨日）。"""
    today = datetime.date.today().isoformat()
    log("[15:00 定格] 收盘定格重选：XML DAG 全池精筛 asof=%s …" % today)
    if stop_check is not None and stop_check():
        return False
    if not _run_python_dag(["--asof", today], log=log, stop_check=stop_check):
        ops_note("cfz_fail", "收盘定格重选失败(稍后轮次自动重试)")
        return False
    log("[15:00 定格] 收盘定格重选完成 → %s" % DAG_SCREEN_FILE)
    return True


def run_quad_refresh(log=print, stop_check=None):
    """15:26 四周期选股刷新（短线/中线/长线/基金）→ data/quad_refresh/<today>.json。

    2026-12-25：此前 quad_refresh 只由 exe「四周期刷新」手动触发，守护从不自动跑，
    收盘后当日文件永远缺失 → 工作台选股/巡诊/任务管理选股结果停在上一交易日。
    失败不阻塞后续收盘流程（退避重试由调用方处理）。
    """
    script = os.path.join(HERE, "workbench", "quad_refresh.py")
    if not os.path.isfile(script):
        log("[四周期] 脚本不存在：%s" % script)
        return False
    extra = ["--types", "短线,中线,长线,基金"]
    log("[四周期] 刷新短线/中线/长线/基金 → data/quad_refresh/…")
    env = {**os.environ, "PYTHONIOENCODING": "utf-8",
           "AGENT_ORDER_SCORE": "off", "AGENT_SCORE_LLM": "false"}
    try:
        proc = subprocess.Popen(
            [_py_exe(), "-u", script] + extra, creationflags=_NOWIN, cwd=HERE,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            encoding="utf-8", errors="replace", bufsize=1, env=env)
        try:
            out = proc.communicate(timeout=600)[0] or ""
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            log("[四周期] 子进程超时 600s，已终止")
            return False
        for line in out.splitlines():
            if line.strip():
                log("    | " + line.rstrip()[:300])
        if proc.returncode == 0:
            return True
        log("[四周期] 子进程退出码=%d，改进程内执行…" % proc.returncode)
    except Exception as e:  # noqa: BLE001
        log("[四周期] 子进程异常：%s" % str(e)[:140])
    # 2026-12-11 同款兜底：IDE/守护沙箱拦子进程(exit=5)时进程内直接跑
    old_argv, old_env = sys.argv[:], {k: os.environ.get(k) for k in ("AGENT_ORDER_SCORE", "AGENT_SCORE_LLM")}
    try:
        import runpy as _runpy
        os.environ["AGENT_ORDER_SCORE"] = "off"
        os.environ["AGENT_SCORE_LLM"] = "false"
        sys.argv = [script] + extra
        _runpy.run_path(script, run_name="__main__")
        return True
    except SystemExit as e:  # noqa: BLE001
        return getattr(e, "code", 0) in (0, None)
    except Exception as e:  # noqa: BLE001
        log("[四周期] 进程内执行失败：%s %s" % (type(e).__name__, str(e)[:140]))
        return False
    finally:
        sys.argv = old_argv
        for k, v in old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def run_self_review(log=print, stop_check=None):
    """15:00 尾盘K线定格后：记录当日选股入记忆账本 + 结算到期信号 + 刷新复盘摘要。

    失败不阻塞收盘总结（总结里若已有自检报告则展示，否则跳过该段）。
    """
    log("[15:00 自检] 记录当日选股 → 结算到期信号 → 刷新复盘摘要…")
    try:
        proc = subprocess.Popen(
            [_py_exe(), SELF_REVIEW], creationflags=_NOWIN, cwd=HERE,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        for line in proc.stdout:
            line = line.rstrip()
            if line:
                log("    | " + line)
        proc.wait()
        if proc.returncode == 0:
            rhythm_mark_flag("learn")
            log("[15:00 自检] 完成（记忆+结算已落盘）")
            return True
        # 2026-12-11：IDE/守护沙箱会拦截守护再派生的子进程（exit=5），
        # 收盘复盘不能因此不跑。子进程失败时在当前进程内直接执行同一套函数。
        log("[15:00 自检] 子进程退出码=%d，改进程内执行…" % proc.returncode)
        try:
            from workbench import self_review as _SR
            _SR.record_day()
            _SR.evaluate_pending()
            _SR.refresh_report()
            try:
                from review.signal_review import build as _build_sr
                _build_sr()
            except Exception as _e2:  # noqa: BLE001
                log("    逐笔复盘跳过: %s" % str(_e2)[:100])
            try:
                from review.daily_review import build as _build_dr
                _build_dr()
            except Exception as _e3:  # noqa: BLE001
                log("    综合复盘跳过: %s" % str(_e3)[:100])
            rhythm_mark_flag("learn")
            log("[15:00 自检] 完成（进程内兜底：记忆+结算+复盘）")
            return True
        except Exception as _e:  # noqa: BLE001
            ops_note("learn_error", "进程内自检失败: %s" % str(_e)[:120])
            log("[15:00 自检] 进程内执行失败: %s" % str(_e)[:160])
        ops_note("learn_fail", "选股自检退出码=%d" % proc.returncode)
    except Exception as e:  # noqa: BLE001
        log("选股自检异常：%s" % e)
        ops_note("learn_error", repr(e))
    log("[15:00 自检] 失败，30 秒后重试")
    return False


def run_etf_publish(log=print):
    """15:12 ETF 低位 usecase 当日发布（XML 单一源选股）+ 推送行情到手机（每日一次）。

    与三周期同源：smalltools/_etf_publish.py 读 assets/usecases/etf_dip_usecase.xml
    （APK 与 Python 引擎共用），刷新 ETF 行情(腾讯 qfq) → 发布 data/picks/etf_live_picks.json
    → 尝试 adb 推送 etf_cache.json 到手机（无设备在线则跳过，不阻塞）。
    失败仅留痕，不影响守护流程。
    2026-09-13：顺带跑一次宽基 ETF 份额快照（见 _etf_share_snap），用于日频跟踪国家队。
    """
    log("[15:12 ETF] 刷新行情(--all) + etf_dip usecase 发布 + 推送手机…")
    try:
        # 2026-09-10 修：原为 --push（只发布不刷行情）→ 缓存长期停在旧交易日，
        # ETF 选股实际跑在过期 K 线上。改 --all = 刷新行情(腾讯 qfq) + 发布 + 推送。
        proc = subprocess.Popen(
            [_py_exe(), os.path.join(HERE, "fund_etf", "etf_publish.py"), "--all"],
            creationflags=_NOWIN, cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1)
        lines = []
        while True:
            ln = proc.stdout.readline()
            if not ln:
                break
            lines.append(ln.rstrip())
            log("  " + ln.rstrip())
        proc.wait()
        if proc.returncode == 0:
            log("…ETF usecase 发布完成（工作台 ETF 页可看当日名单）")
            _etf_share_snap(log)
            DH.backoff_clear("publish.etf")
            return True
        # 2026-12-16：退出码归因 —— 5 = 沙箱/权限拦截（**不是代码 bug**），
        # 与真崩溃分开记，否则排查时会一直往代码里找 bug。
        _cls = DH.classify_exit(proc.returncode)
        ops_note("etf_publish_fail", "退出码=%d [%s] %s | %s" % (
            proc.returncode, _cls["kind"], _cls["label"], " | ".join(lines[-3:])))
        log("  ! ETF 发布失败 rc=%d（%s）→ %s" % (
            proc.returncode, _cls["label"], _cls["hint"]))
        # 进程内兜底（沙箱拦截派生子进程时）：与 tail/pre 同一套处置，
        # 不 spawn 就不会被拦 → 当天 ETF 名单仍能出。
        if _inproc_etf_publish(log):
            DH.backoff_clear("publish.etf")
            log("…ETF usecase 发布完成（进程内兜底；手机推送留到下次正常子进程）")
            return True
    except Exception as e:  # noqa: BLE001
        log("ETF usecase 发布异常：%s" % e)
        ops_note("etf_publish_error", repr(e))
        if _inproc_etf_publish(log):
            DH.backoff_clear("publish.etf")
            log("…ETF usecase 发布完成（进程内兜底）")
            return True
    return False


def _inproc_etf_publish(log=print):
    """ETF 发布子进程被环境拦截(exit=5)时的**进程内**兜底（2026-12-16）。

    与 `_inproc_update_kline` 同一套处置：受限会话（IDE 沙箱）里守护派生的子进程
    会秒退 exit=5 → 15:12 ETF 发布整块失败 → 工作台/APP 的 ETF 页当天没有名单。
    进程内直接调 `fund_etf.etf_publish` 的「刷行情 + 发布」，不经过 spawn。

    只做刷行情 + 发布名单；adb 推手机留到下次正常子进程（推送失败不影响名单）。
    """
    try:
        from fund_etf import etf_publish as _ep
    except Exception as e:  # noqa: BLE001
        log("  ! 进程内 ETF 发布不可用：%s %s" % (type(e).__name__, e))
        return False
    try:
        cache = _ep.ensure_fresh_cache()
        _ep.run_live(cache)
        return True
    except SystemExit as e:                                      # noqa: BLE001
        return int(getattr(e, "code", 0) or 0) == 0
    except Exception as e:  # noqa: BLE001
        log("  ✗ 进程内 ETF 发布失败：%s %s" % (type(e).__name__, str(e)[:160]))
        return False


def _etf_share_snap(log=print):
    """15:12 顺带追加一次宽基 ETF 份额快照 —— 自建「日频」国家队（汇金/证金）观测序列。

    ★ 免费源（天天基金 gmbd）只给**季度**份额，没有日频历史份额，
      所以日频序列只能从今天起靠每个交易日追加累积（data/etf_share_daily.json）。
      时点选 15:12：收盘后当日份额已定。非阻塞：失败只留痕，不影响守护流程。
    2026-09-13 追加：份额「由升转降 / 由降转升」拐点（或机构主导赎回）出现时，
      再单独推一条微信（见 _etf_share_alert）—— 这是唯一能**当日**看到国家队进出的通道
      （个股股东名册要等季报，滞后 1~3 个月）。
    """
    log("[15:12 ETF] 宽基 ETF 份额快照（国家队日频观测）…")
    proc = None
    try:
        proc = subprocess.Popen(
            [_py_exe(), os.path.join(HERE, "fund_etf", "etf_share_flow.py"), "--snap", "--sync-apk"],
            creationflags=_NOWIN, cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace")
        out, _ = proc.communicate(timeout=240)
        for ln in (out or "").strip().splitlines()[-4:]:
            log("  " + ln.rstrip())
        if proc.returncode == 0:
            log("…份额快照已追加（data/etf_share_daily.json）")
            _etf_share_alert(log)
            return True
        ops_note("etf_share_snap_fail", "退出码=%d" % proc.returncode)
    except Exception as e:  # noqa: BLE001
        log("ETF 份额快照异常：%s" % e)
        ops_note("etf_share_snap_error", repr(e))
        if proc is not None:
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass
    return False


_ETFSIG_SENT = os.path.join(ROOT, "data", "etf_share_alert.json")


def _etf_share_alert(log=print):
    """读 etf_share_signal.json：出现份额拐点 / 机构主导赎回 → 单独推一条微信。

    ★ 幂等：以 data/etf_share_alert.json 记账「已推送的日期」，同一交易日只推一次
      （守护可能重启，故不能只用内存标记）。
    """
    try:
        with open(os.path.join(ROOT, "data", "etf_share_signal.json"), encoding="utf-8") as f:
            sig = json.load(f) or {}
    except Exception as e:  # noqa: BLE001
        log("  份额拐点信号读取失败：%s" % e)
        return False
    if not sig.get("push"):
        log("  份额拐点：无（%s）" % ("；".join(sig.get("why") or []) or "未见拐点"))
        return False
    day = str(sig.get("as_of") or "")[:10]
    sent_day = ""
    try:
        with open(_ETFSIG_SENT, encoding="utf-8") as f:
            sent_day = (json.load(f) or {}).get("day") or ""
    except (OSError, ValueError):
        sent_day = ""
    if sent_day == day:
        log("  份额拐点：%s 当日已推送过，跳过" % day)
        return False
    body = "\n".join(_national_etf_lines(max_lines=4))
    why = sig.get("why") or []
    if why:
        body += "\n\n触发：" + "；".join(why)
    try:
        ok = _push_wechat("🏛 国家队ETF份额拐点 %s" % day, body, load_notify_cfg())
        if ok:
            with open(_ETFSIG_SENT, "w", encoding="utf-8") as f:
                json.dump({"day": day, "why": why}, f, ensure_ascii=False, indent=1)
        log("  份额拐点推送%s：%s" % ("成功" if ok else "失败", "；".join(why) or "-"))
        return ok
    except Exception as e:  # noqa: BLE001
        log("  份额拐点推送异常：%s" % e)
        ops_note("etf_share_alert_error", repr(e))
        return False


def _acc_round_picks(log=print):
    """把本轮候选并入当日累计命中（供收盘总结展示高频入选）。"""
    try:
        with open(OUT_DEFAULT, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        ops_note("acc_picks_fail", "读取本轮候选失败: %s" % e)
        return
    d = _load_rhythm()
    hit = d.setdefault("hit", {})
    hit_name = d.setdefault("hit_name", {})

    def _acc(period, it):
        sid = it.get("secid")
        if not sid:
            return
        m = hit.setdefault(period, {})
        m[sid] = m.get(sid, 0) + 1
        nm = (it.get("name") or "").strip()
        if nm and not hit_name.get(sid):
            hit_name[sid] = nm

    for period, items in (data.get("groups") or {}).items():
        for it in items:
            _acc(period, it)
    # 2026-11-19：预备队 rhythm 记录已删
    _save_rhythm(d)


def _mark_round_count(slot):
    d = _load_rhythm()
    d.setdefault("rounds", {})
    d["rounds"][slot] = d["rounds"].get(slot, 0) + 1
    _save_rhythm(d)


T_TRADE_STATE = os.path.join(HERE, "records", "_t_trade_push_state.json")


def _t_trade_sig(recs):
    """做T建议签名（用于「变化才推」判定）。"""
    try:
        return ";".join(str(r.get("code")) + ":" + str(r.get("action")) + ":" + str(r.get("priority"))
                        for r in recs)
    except Exception:
        return ""


def _t_trade_push_once(log, dry=False, force=False, tag="", next_trade=None):
    """2026-10-07 用户需求：做T建议按独立节奏推送。

    交易日盘中：随选股轮评估，节流 60 分钟 + 建议变化才推（避免刷屏）；
    交易日 15:20：force 必推（次日 T-1 完整计划）；
    非交易日/夜间：每日 20:00 后一次（rhythm 标记 tplan 保证每日一次）。
    返回是否推送成功。

    ★ 2026-11-06 已停用**独立推送通道**：盘中/收盘做T统一走 `_t_plan_push` +
      `_holdings_daily_mail`（单封按账户表格邮件）。本函数已无调用点，
      保留代码仅供追溯，禁止再接线，否则会重新出现「开盘跳空缺口做T信号」重复邮件。
      ⚠ 但**算法本身保留且一直在跑**（2026-11-07 用户口径「收益很好，值得保留」）：
      `_tt_gap.tt_gap_signal` 由 APK/exe 的 `tt_gap_pipeline.xml` DAG 独立生成，
      source=TT_GAP、落 `t_trade_recommendations`；停的只是 PC 侧这条重复邮件。
    """
    log("开盘跳空缺口做T：独立邮件通道已停用（算法保留、APK/exe tt_gap DAG 仍在跑；统一走持仓综合日报）")
    return False
    try:
        from t import tt_gap as TG 
    except Exception as e:
        log("做T建议跳过（模块不可用）：" + str(e))
        return False
    try:
        TG.run_tt_gap()
        _p = os.path.join(os.path.dirname(HERE), "data", "tt_gap_signals.json")
        _d = json.load(open(_p, encoding="utf-8")) if os.path.exists(_p) else {"signals": []}
        rows = _d.get("signals", [])
        text = "开盘跳空缺口做T信号（C缺口规则核心 + A技术面否决）\n"
        for r in rows:
            text += "- %s(%s) %s 买%.2f 卖%.2f 置信%.2f\n" % (
                r.get("name"), r.get("code"), r.get("action"),
                r.get("buy_zone") or 0, r.get("sell_zone") or 0, r.get("conf") or 0)
        recs = [{"code": r.get("code"), "action": r.get("action"), "priority": r.get("conf", 0)} for r in rows]
    except Exception as e:
        log("做T建议生成失败（不阻塞）：" + str(e))
        return False
    if not rows:
        log("开盘跳空缺口做T建议：无持仓或无K线数据，跳过推送")
        return False
    sig = _t_trade_sig(recs)
    now_ts = time.time()
    if not force:
        try:
            st = json.load(open(T_TRADE_STATE, encoding="utf-8"))
        except Exception:
            st = {}
        last_ts = float(st.get("ts") or 0)
        if (now_ts - last_ts) < 3600:
            log("做T建议距上次推送不足 60 分钟，跳过（" + tag + "）")
            return False
        if st.get("sig") == sig:
            log("做T建议与上轮一致，跳过推送（" + tag + "）")
            return False
    root = os.path.dirname(HERE)
    tmp = os.path.join(root, "data", "_t_trade_push.txt")
    asof = str(_d.get("date") or "")
    title = "持仓开盘跳空缺口做T信号 " + asof + (("（" + tag + "）") if tag else "")
    try:
        open(tmp, "w", encoding="utf-8").write(text)
    except Exception as e:
        log("做T建议写文件失败：" + str(e))
        return False
    if dry:
        log("[dry] 做T建议推送：" + title)
    else:
        try:
            import subprocess as _ttsp
            _ttsp.run([_py_exe(), os.path.join(HERE, "push/push_text_cli.py"),
                       "--title", title, "--file", tmp], creationflags=_NOWIN)
        except Exception as e:
            log("做T建议推送失败：" + str(e))
            return False
        # 2026-10-07 用户需求：做T建议同步进 QQ 邮箱正文。
        # push_channel.push() 的渠道链是 企微 > pushplus > serverchan，本就不含邮箱，
        # 需显式调 push_email_mirror（与盘前情报/盘中选股/收盘复盘同口径）。
        try:
            from push import push_channel as _ttpc 
            _cfg = _ttpc.load_notify_cfg() or {}
            if _ttpc.qqmail_ready(_cfg):
                _ok = _ttpc.push_email_mirror(title, text, None, _cfg)
                log("做T建议 QQ邮箱镜像：" + ("成功" if _ok else "失败"))
            else:
                log("做T建议 QQ邮箱未配置（notify.qqmail_user/auth），跳过镜像")
        except Exception as e:
            log("做T建议 QQ邮箱镜像异常（不阻塞）：" + str(e))
    try:
        json.dump({"ts": now_ts, "sig": sig, "tag": tag, "asof": asof},
                  open(T_TRADE_STATE, "w", encoding="utf-8"))
    except Exception:
        pass
    log("OK 做T定性建议已推送 " + str(len(recs)) + " 只（" + tag + "，asof " + asof + "）")
    return True


# 2026-10-22 用户需求：每轮选股顺带跑持仓做T/解套分析，推 QQ邮箱 + push+（relay=False 不写 COS）。
_T_UNWIND_STATE = os.path.join(os.path.dirname(HERE), "data", "stats", "t_unwind_state.json")
# 2026-10-31：做T/解套随轮推送的最小间隔（秒）。此前只判「60 分钟内且内容一致」，
# 盘中价格每轮都变 → 内容必然变 → 每轮都推（10-30 下午连推 6 次）。改为一律 ≥120 分钟。
_T_UNWIND_MIN_SEC = int(os.environ.get("T_UNWIND_MIN_SEC") or 7200)

# 2026-10-31：做T计划正文渲染状态（用户指定 2026-10-07 02:05 那条的排版）
T_PLAN_STATE = os.path.join(os.path.dirname(HERE), "data", "stats", "t_plan_push_state.json")
_T_PLAN_MIN_SEC = int(os.environ.get("T_PLAN_MIN_SEC") or 7200)


def _t_plan_push(log, dry=False, force=False, tag="", next_day=False, only_enough=False):
    """推送「持仓做T计划（次日区间）」——排版由 smalltools/t/t_plan_text.py 统一渲染。

    next_day=False → 当日生效计划（上一交易日收盘生成，盘中看）
    next_day=True  → 最近生成的计划（15:20 收盘后=次日计划）
    去重：内容签名一致 或 距上次不足 _T_PLAN_MIN_SEC 秒 → 跳过（force=True 绕过）。
    """
    # 2026-11-06: no tplan push outside 08:30-15:30
    try:
        from push import push_channel as _pc_gate 
        if not _pc_gate.tplan_time_ok():
            log("tplan: only 08:30-15:30, skip")
            return False
    except Exception:
        pass
    import hashlib
    try:
        from t import t_plan_text as TP 
        text = TP.text_for(next_day=next_day, only_enough=only_enough)
    except Exception as e:  # noqa: BLE001
        log("做T计划渲染失败（不阻塞）：%s %s" % (type(e).__name__, e))
        return False
    if not text:
        log("做T计划：data/t_plans 无可推计划，跳过")
        return False
    # 2026-10-31 用户需求：通知里带上当前大盘周期（跌透/中线/强势），做T时才有个仓位基调
    try:
        from market import market_env as _ME 
        from kline import kline_store as _KS 
        _b = ((_KS.load_store_sanitized()[0] or {}).get("sh000001") or {}).get("snaps") or []
        _line3 = _ME.state3_line(_b, prefix="🧭 大盘周期")
        if _line3:
            text = _line3 + "\n\n" + text
    except Exception:  # noqa: BLE001
        pass
    sig = hashlib.md5(text.encode("utf-8", "ignore")).hexdigest()
    now_ts = time.time()
    try:
        st = json.load(open(T_PLAN_STATE, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        st = {}
    if not force:
        if st.get("sig") == sig:
            log("做T计划与上次一致，跳过推送（" + tag + "）")
            return False
        if (now_ts - float(st.get("ts") or 0)) < _T_PLAN_MIN_SEC:
            log("做T计划距上次不足 %d 分钟，跳过推送（%s）"
                % (_T_PLAN_MIN_SEC // 60, tag))
            return False
    # 2026-11-06 用户口径：不再单独发「持仓做T计划」纯文本 + QQ邮箱镜像（两封，
    # 且与「持仓做T定性建议 / 做T解套」内容相近、时间相近）。写片段后由
    # _holdings_daily_mail 按账户+按票合并成单封 HTML 表格邮件，正文保留完整计划明细。
    try:
        from t import t_plan_text as TP2 
        from holding import holdings_daily_mail as HDM
        _pf = TP2.pick_plan_file(next_day=next_day)
        _doc = TP2._load(_pf) if _pf else {}
        plan_by = {}
        for _secid, _pv in (_doc.get("plans") or {}).items():
            if isinstance(_pv, dict) and not _pv.get("error"):
                plan_by[str(_secid)[-6:]] = {"base": _pv.get("base"),
                                             "name": _pv.get("name") or ""}
        HDM.write_part("tplan", {"text": text, "by_code": plan_by,
                                 "date": str(_doc.get("date") or "")})
        HDM.push_once(tag=tag or "做T计划", dry=dry, log=log)
    except Exception as e:  # noqa: BLE001
        log("做T计划统一出口失败（不阻塞）：" + str(e))
    if not dry:      # dry 预演不写状态，否则会挡掉真正的首推
        try:
            json.dump({"ts": now_ts, "sig": sig, "tag": tag},
                      open(T_PLAN_STATE, "w", encoding="utf-8"))
        except Exception:  # noqa: BLE001
            pass
    log("OK 做T计划已并入持仓综合日报（" + tag + "，%d 行）" % len(text.splitlines()))
    return True


def _t_unwind_round(log, dry=False, tag="选股轮随推", with_t=True):
    """做T(当日生效计划) + 解套分析，推送 QQ邮箱 + push+。

    节流：≥_T_UNWIND_MIN_SEC 分钟 且 内容变化 才推（2026-10-31 修正）。
    with_t=False 时只推解套段（收盘时做T计划已由 _t_plan_push 单独推，避免重复）。
    """
    import hashlib
    lines = []
    # —— 做T：当日生效计划（上一交易日收盘生成）→ 统一排版（2026-10-07 格式）——
    # 2026-10-31：原实现跑 _t_trade_usecase.run_t_trade() 输出「完整定性」长文本，
    # 排版与用户认可的「持仓做T计划（次日区间）」不一致，且内容每轮随价格变动 → 反复推送。
    if with_t:
        try:
            from t import t_plan_text as TP 
            # live=True：结合**当日实时盘面**重算档位（用户 2026-10-31：不能照搬前一天的想法）
            tt_text = TP.text_for(next_day=False, live=True)
            if tt_text:
                lines.append(tt_text)
        except Exception as e:  # noqa: BLE001
            log("做T计划渲染异常（不阻塞）：" + str(e))
    # —— 解套（遍历实仓，只输出被套持仓）——
    unwind_lines, unwind_by = [], {}
    try:
        import json as _j, unwind as UW
        try:
            from screen import hold_age as HA 
        except ImportError:
            HA = None
        _hp = os.path.join(os.path.dirname(HERE), "data", "holdings.json")
        hold = _j.load(open(_hp, encoding="utf-8")) if os.path.exists(_hp) else []
        try:
            from t.t_range import mode_of_holding as _mode_of
        except Exception:  # noqa: BLE001
            def _mode_of(h):
                m = str((h or {}).get("mode") or "").strip().lower()
                return m if m in ("tt", "un", "swing") else "tt"
        for h in hold:
            # 2026-12-20：逐票操作方式分流 —— 解套段只跑 mode=un（默认做T/波段不推解套）
            if _mode_of(h) != "un":
                continue
            # 2026-11-11：今天刚买的票不进「做T/解套」段的解套行
            # 2026-12-16：① pnl 取价键修正 —— holdings.json **没有** last_price/price 字段
            #    （只有 avg/avg_buy_price/cost + K 线分片里的 close），原来恒为 None
            #    → 连 -3% 亏损闸都被跳过 → 任意浮亏都出解套行；
            #    ② 现价改用实时价兜底（rt_quote，K 线缺失时也能取）；
            #    ③ 闸门改为含深套闸（一次涨停都解不了套才处理）。
            if HA is not None:
                _a0 = float(h.get("avg_buy_price") or h.get("avg") or h.get("cost") or 0)
                _p0 = float(h.get("last_price") or h.get("price") or 0)
                if _p0 <= 0:
                    try:
                        from market.rt_quote import rt_quote as _rtq
                        _q = (_rtq([str(h.get("code") or "")]) or {}).get(str(h.get("code") or ""))
                        _p0 = float((_q or {}).get("price") or 0)
                    except Exception:  # noqa: BLE001
                        _p0 = 0.0
                _pnl0 = ((_p0 / _a0 - 1) * 100.0) if _a0 > 0 and _p0 > 0 else None
                _ok, _gw, _age = HA.unwind_eligible(h, _pnl0)
                if not _ok:
                    continue
            try:
                # ⚠ _holdings.json 实际字段是 avg / qty，旧代码只读 avg_buy_price → 成本恒为 0
                r = UW.analyze(h.get("code"), float(h.get("avg_buy_price") or h.get("avg") or 0),
                               float(h.get("quantity") or h.get("qty") or 0))
            except Exception:  # noqa: BLE001
                continue
            if r and r.get("loss_pct", 0) > 0:
                _ln = "[解套] %s(%s) 套牢%.1f%% | %s" % (
                    r.get("name") or h.get("name"), h.get("code"),
                    r.get("loss_pct"), r.get("summary", ""))
                lines.append(_ln)
                unwind_lines.append(_ln)
                unwind_by[str(h.get("code") or "")[-6:]] = {
                    "line": "套牢%.1f%% · %s" % (r.get("loss_pct"), r.get("summary", ""))}
    except Exception as e:  # noqa: BLE001
        log("解套分析异常（不阻塞）：" + str(e))
    if not lines:
        log("做T/解套：无内容，跳过")
        return False
    text = "\n\n".join(lines)
    sig = hashlib.md5(text.encode("utf-8", "ignore")).hexdigest()
    now_ts = time.time()
    try:
        st = json.load(open(_T_UNWIND_STATE, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        st = {}
    if (now_ts - float(st.get("ts") or 0)) < _T_UNWIND_MIN_SEC:
        log("做T/解套 距上次不足 %d 分钟，跳过推送" % (_T_UNWIND_MIN_SEC // 60))
        return False
    if st.get("sig") == sig:
        log("做T/解套 内容与上次一致，跳过推送")
        return False
    # 2026-11-06 用户口径：删掉 push() + push_email_mirror() 双通道
    # （11:35 同一份内容连发两封的根因）。解套片段写盘后汇入持仓综合日报
    # 单封 HTML 表格邮件，由统一签名/间隔节流去重。
    try:
        from holding import holdings_daily_mail as HDM
        HDM.write_part("unwind", {"text": "\n".join(unwind_lines),
                                  "by_code": unwind_by})
        HDM.push_once(tag=tag or "做T/解套", dry=dry, log=log)
    except Exception as e:  # noqa: BLE001
        log("做T/解套统一出口失败（不阻塞）：" + str(e))
    if not dry:      # dry 预演不写状态，否则会挡掉真正的首推
        try:
            json.dump({"ts": now_ts, "sig": sig}, open(_T_UNWIND_STATE, "w", encoding="utf-8"))
        except Exception:  # noqa: BLE001
            pass
    log("OK 做T/解套已并入持仓综合日报（" + tag + "）")
    return True


def _do_round(slot, dry, use_ctx, log):
    """守护整轮：选股+推送。实仓段内嵌消息，有变化才展开（pos_advice=True）。"""
    now = datetime.datetime.now()
    label = "上午" if slot == "am" else "下午"
    n_next = _load_rhythm()["rounds"].get(slot, 0) + 1
    log("[%s] 整轮选股（%s 第%d轮）…" % (now.strftime("%H:%M:%S"), label, n_next))
    # 2026-11-22 P2修：每轮导出股池给QMT（原仅在15:10收盘总结导出，日内池变更不同步）
    try:
        from qmt import qmt_pool_export as _QPE 
        _QPE.export()
    except Exception:
        pass
    # 2026-11-26 用户定稿：QMT当日实时写回本地kline_store（唯一数据源，不双源读取）
    try:
        from qmt import qmt_store_sync as _QS 
        _QS.sync()
    except Exception as _e:
        print('[qmt_store_sync] 跳过: %s' % str(_e)[:80])
    # 2026-11-26：归档QMT分时数据到 minute_history/YYYYMMDD.json，攒20天用于做T回测
    try:
        from kline import minute_archive as _MA 
        _MA.archive()
    except Exception:
        pass
    # 2026-11-27：滚动重建「每票日内时段画像」（低点/高点/拉起概率），盘中实时做T用
    try:
        from signals import session_profile as _SP 
        _SP.build()
    except Exception:
        pass
    # 2026-09-11：按间隔先刷新今日盘中实时快照，使本轮「当日选股」主线随盘变化
    # （此前整天读 T-1 定格）。dry 预演不触发子进程；快照失败仅留痕、本轮照跑。
    if not dry and _snap_should_refresh(slot):
        run_intraday_snapshot(session=slot, log=log)
    # 2026-09-18 用户需求：盘中推送前实时检测云端用户持仓是否变更（手机端改仓后
    # 「云同步→立即上传」会产生新 phone_*.zip）。变更 → 先同步镜像再分析，
    # 使本轮实仓评估/持仓建议读到最新持仓；检测/同步失败绝不阻塞本轮推送。
    if not dry:
        try:
            from cloud import cloud_download
            _st, _msg = cloud_download.sync_holdings_if_changed(log=log)
            if _st == "synced":
                log("🔄 %s（本轮实仓分析已用最新持仓）" % _msg)
                ops_note("holdings_synced", _msg)
            elif _st == "fail":
                log("  ! 持仓变更检测失败（%s），本轮沿用旧镜像" % _msg)
        except Exception as e:  # noqa: BLE001
            log("持仓变更检测异常（不阻塞本轮）：%s %s" % (type(e).__name__, e))
    t0 = time.time()
    try:
        rc = run_once(dry=dry, candidates_key=None,
                      timed_push=not dry, use_ctx=use_ctx, pos_advice=True)
        # 2026-12-05：盘中每轮选股后同步刷新雷达 TOP10（只落盘，不重复上传 COS）
        if not dry:
            try:
                from screen import ambush_rank as _ar2
                _ar2.main(["--save"])
            except Exception as _e5:  # noqa: BLE001
                pass
        log("[%s] 整轮完成 rc=%d（耗时 %.0fs）" % (
            datetime.datetime.now().strftime("%H:%M:%S"), rc, time.time() - t0))
        # 2026-11-27：QMT 心跳 TTL 仅30s，必须每轮无条件刷新（即使选股轮异常），
        # 否则 QMT passorder 全部 BLOCKED(>30s) 零买入。generate() 内部有去重无副作用。
        try:
            from live import auto_orders as _AO 
            _AO.generate()
        except Exception as _e:
            log("[auto_orders] 跳过: %s" % str(_e)[:80])
        if rc == 0:
            _mark_round_count(slot)
            _acc_round_picks(log)
        else:
            ops_note("round_fail", "%s rc=%d" % (slot, rc))
    except Exception as e:  # noqa: BLE001
        log("选股轮异常：%s" % e)
        ops_note("round_error", "%s: %s" % (slot, e))
    finally:
        # 2026-10-31：无论成功/失败/异常都必须标记本轮时刻。
        # 否则 rhythm_round_due 认为「本段尚无本轮」→ 每轮循环立刻重跑（10-30 每 2~3 分钟一轮，
        # 且轮次号恒为「第1轮」），做T推送跟着刷屏。
        try:
            rhythm_mark_round(slot)
        except Exception:  # noqa: BLE001
            pass
        # 2026-12-07：轮次异常（例如沙箱里子进程 exit=5）也必须跑一次自动推单，
        # 否则「候选包更新即自动推单」会随选股轮一起停摆（今天 rounds={} 的连锁后果）。
        # generate() 自带当日/同码去重 + 交易时段闸，重复调用无副作用。
        try:
            from live import auto_orders as _AO2
            _AO2.generate()
        except Exception as _e2:  # noqa: BLE001
            log("[auto_orders] 轮次兜底跳过: %s" % str(_e2)[:80])
    # 2026-10-22：每轮顺带跑持仓做T/解套分析并推送（QQ邮箱 + push+，relay=False 不写 COS）
    try:
        _t_unwind_round(log, dry=dry, tag="%s第%d轮" % (label, n_next))
    except Exception as e:  # noqa: BLE001
        log("做T/解套随轮推送异常（不阻塞）：" + str(e))
    # 2026-11-16：每轮顺带产出「强共振埋伏」JSON（近1-3日强共振买且信号日没涨），
    # 与 APK 股池/雷达埋伏页同算法（_resonance_ambush → _t_resonance）。失败不阻塞主推送。
    try:
        from resonance import resonance_ambush as _RA 
        _rr = _RA.scan_and_save(quiet=True)
        if _rr:
            log("🔥 共振埋伏：命中 %d 只 / %d 个交易日 → data/picks/resonance_ambush.json"
                % (_rr.get("hit_count", 0), len(_rr.get("groups", []))))
    except Exception as e:  # noqa: BLE001
        log("共振埋伏扫描异常（不阻塞）：%s" % e)
    # 2026-11-18：共振动态挂单→真实下单（用户要求把动态挂单思路应用到实盘）。
    # 安全：只有 总闸 TRADE_LIVE=1 + 子闸 LIVE_RESONANCE=1才下的真单；
    # 默认（含 dry）只走 paper 网关记台账，绝不误下单。卖共振检查同理，卖信号出现前不卖。
    try:
        from resonance import resonance_executor as _RE 
        _store = _RE.load_store()
        _sells = _RE.sell_candidates(_store)
        # 2026-11-22：止盈单并入（浮盈≥1.5%即卖，胜率关键；网格回测88.1%）
        try:
            _tps = _RE.take_profit_candidates(_store)
            if _tps:
                log("💰 止盈信号 %d 只：%s" % (len(_tps), ",".join(t["code"] for t in _tps[:5])))
                # 2026-11-23 P0修：原来重建 dict 只留 4 个字段，把 price/qty/sell_ratio/held_qty
                # 全丢了 → place_sells 里 px=0、qty=0 全部被跳过（动态出场在生产链路不生效）。
                # 改为保留 take_profit_candidates 的全部字段，只补一个 sell_signal 标记。
                _sells = list(_sells) + [dict(t, sell_signal="止盈") for t in _tps]
        except Exception as _e:
            log("止盈检查异常(忽略)：%s" % _e)
        _ok, _why = _RE.live_allowed()
        # 守护统一走 API_SIM（真实接口+模拟）记账；只有用户显式设 RESONANCE_MODE=API_LIVE
        # 且总闸+子闸全开才真下单 —— 测试阶段绝不误下真单。
        _mode = _RE.mode_of()
        # 2026-11-19 P0 修复：卖共振不再只log——生成次日开盘卖单（走同一风控/台账/模式）
        _sres = _RE.place_sells(_sells, mode=_mode, log=log)
        if _sells:
            log("🛑 共振卖信号 %d 只 → 卖单ok=%d rejected=%d：%s" % (
                len(_sells), len(_sres.get("ok") or []), len(_sres.get("rejected") or []),
                ",".join(s["code"] for s in _sells[:5])))
        _cands = _RE.candidates(_store, max_items=3)
        # 2026-11-23：导出分级提醒给 APK（data/wave_alerts.json，S/A 级单独提醒）
        try:
            from wave import wave_alert_export as _WAE 
            _ad = _WAE.export(_store)
            if _ad.get('alerts'):
                log("⚡ 高胜率信号 %d 只：%s" % (
                    len(_ad['alerts']),
                    ",".join("%s(%s)" % (a.get('name') or a.get('code'), a.get('grade'))
                             for a in _ad['alerts'][:3])))
        except Exception as _ae:  # noqa: BLE001
            log("提醒导出异常(忽略)：%s" % _ae)
        _res = _RE.place_buys(_cands, mode=_mode, log=log)
        _RE.log_mode(log, _mode, "守护轮下单 ok=%d rejected=%d%s" % (
            len(_res.get("ok") or []), len(_res.get("rejected") or []),
            "" if _ok else "（实盘闸关：%s）" % _why))
    except Exception as e:  # noqa: BLE001
        log("共振下单hook异常（不阻塞）：%s" % e)


def _push_eod_summary(dry, use_ctx, log):
    """15:10 收盘总结：当日选股汇总 + 持仓回顾 + 纪律 + 鼓励（无做T/买卖点指令）。"""
    # 2026-11-21：每轮导出我们的股池给 QMT 内置策略（它据此取K线，替代硬编码10只）
    try:
        from qmt import qmt_pool_export as _QPE 
        _QPE.export()
    except Exception:  # noqa: BLE001
        pass
    try:
        cache = load_cache()
        industry = build_industry()
        ctx = build_context() if use_ctx else None
        data = build_candidates(cache, industry, ctx=ctx)
    except Exception as e:  # noqa: BLE001
        log("收盘总结 构建异常：%s" % e)
        ops_note("eod_build_error", repr(e))
        return False
    if not data:
        log("收盘总结：无有效数据（缓存为空？）")
        return False
    r = _load_rhythm()
    rounds = r.get("rounds", {})
    n_am, n_pm = rounds.get("am", 0), rounds.get("pm", 0)
    # 2026-11-24 修：rhythm 里 rounds={} 但 round_at 有 am/pm 时间 → 显示「0轮」是错的
    _rat = r.get("round_at") or {}
    if not n_am and _rat.get("am"):
        n_am = 1
    if not n_pm and _rat.get("pm"):
        n_pm = 1
    hits = r.get("hit", {})
    asof = data.get("asof", "")
    lines = ["交易日 asof=%s" % asof,
             "今日共 %d 轮选股（上午 %d / 下午 %d）" % (n_am + n_pm, n_am, n_pm)]
    # ① 当日主线候选（XML DAG，exe/APK 同源）
    try:
        with open(DAG_SCREEN_FILE, encoding="utf-8") as f:
            dag = json.load(f)
    except (OSError, ValueError):
        dag = None
    _eng = _dag_engine_stale(dag)
    if _eng:
        lines.append("⚠️ 引擎已更新: 归档指纹 %s ≠ 现引擎 %s（归档为旧版本产出，建议重跑 DAG）"
                     % _eng)
    if dag and (dag.get("result") or {}):
        rows = []
        for period in ("超短", "短线", "中线", "长线", "抄底"):
            its = (dag.get("result") or {}).get(period) or []
            if not its:
                continue
            names = ", ".join(
                (it.get("name") or (it.get("code") or "?")).strip()
                for it in its[:8])
            rows.append("%s(%d): %s" % (period, len(its), names))
        if rows:
            lines.append("⭐ 当日主线·XML DAG 选股\n  " + " | ".join(rows))
    # ② 当日多轮入选（名称兜底：累计命中名 + 全池缓存名，避免只剩代码）
    if hits:
        names = _name_index(cache, r.get("hit_name"))
        segs = []
        for period, sidmap in sorted(hits.items(), key=lambda kv: -sum(kv[1].values())):
            top = sorted(sidmap.items(), key=lambda kv: -kv[1])[:5]
            items_txt = ", ".join("%s×%d" % (_find_name(data, sid, names), c)
                                  for sid, c in top if c > 1)
            if items_txt:
                segs.append("%s: %s" % (period, items_txt))
        if segs:
            lines.append("📊 当日多轮入选（共振参考）")
            lines.extend("  · " + s for s in segs)
    # ②.6 宏观事件（2026-09-16 用户需求：加息/战争/石油/美国资本担忧等）
    try:
        me_lines = _macro_events_lines(asof=asof)
        if me_lines:
            lines.append("")
            lines.extend(me_lines)
    except Exception as e:
        log("宏观事件行追加失败: %s" % e)
    # ②.65 大环境多因子打分（2026-09-19 用户需求②：多因子打分替代单链推导）
    #   因子权重取自 macro_gold_chain.py 实测相关系数（TIPS -0.24 / 美元 -0.23 /
    #   油价→CPI +0.38 仅作预警）；输出 黄金/科技/能源 三资产倾向 + CPI 预警。
    try:
        from macro import macro_env_score as _mes 
        _es = _mes.line()
        if _es:
            lines.append("")
            lines.append(_es)
    except Exception as e:  # noqa: BLE001
        log("大环境多因子行追加失败: %s" % e)
    # ②.7 底部反转形态（2026-09-16 用户需求：双锤子/早晨之星等可抄底形态）
    try:
        rp_lines = _reversal_patterns_lines(asof=asof, max_lines=6)
        if rp_lines:
            lines.append("")
            lines.extend(rp_lines)
    except Exception as e:
        log("底部反转形态行追加失败: %s" % e)
    # ②.75 大跌后的市场观点（2026-11-01 用户需求，参考 思路/1101+大跌后的思路.pdf）：
    #   收盘用最新数据重算「回撤分位 / 下山速度 / 3 天不新低」，给出次日抄底纪律与仓位上限。
    try:
        from crash import crash_dashboard as cdash 
        _cv, _ctext = cdash.build(dash_chart=False)
        if _ctext:
            lines.append("")
            lines.extend(_ctext.splitlines())
    except Exception as e:  # noqa: BLE001
        log("收盘市场观点追加失败: %s" % e)
    # ②.5 自检复盘摘要（尾盘已入账本/结算，asof 一致才追加；失败不影响总结）
    try:
        with open(os.path.join(HERE, "records", "selfreview_report.json"),
                  encoding="utf-8") as f:
            sr = json.load(f)
        if sr and sr.get("asof") == asof and sr.get("text"):
            lines.append(sr["text"].strip())
    except (OSError, ValueError):
        pass
    # ③ 持仓回顾 + 纪律 + 鼓励
    pos = data.get("positions") or []
    pf = data.get("portfolio") or {}
    pnl_all = pf.get("pnl_pct") if pf else None
    if pos:
        state_cn = {"止损警戒": "破位风险", "减仓警戒": "仓位偏高", "减仓应对": "回调应对",
                    "加仓候选": "强度尚可", "持有": "持有观察", "持有观察": "观察",
                    "数据不足": "数据不足"}
        lines.append("💼 持仓回顾（%d 笔，整体%s）：" % (
            len(pos), ("%+.1f%%" % pnl_all) if pnl_all is not None else "数据不足"))
        for p in pos[:8]:
            pnl = ("%+.1f%%" % p["pnl_pct"]) if p.get("pnl_pct") is not None else "-"
            note = p.get("note") or ""
            note0 = note.splitlines()[0][:30] if note else ""
            lines.append("  %s %s(%s) 盈亏%s %s" % (
                state_cn.get(p["verdict"], p["verdict"]), p.get("name", ""),
                p.get("code", ""), pnl, note0))
        if pf and pf.get("alerts"):
            lines.append("⚠️ 组合纪律：")
            lines.extend("  " + a for a in pf["alerts"])
    else:
        lines.append("💼 今日无实仓持仓记录（未做持仓评估）")
    if pnl_all is not None:
        # 2026-09-17 用户需求：收盘总结不要千篇一律 → 每档多条随机（cheer 池）
        import random as _rnd
        if pnl_all >= 0:
            cheer = _rnd.choice([
                "今天账户飘红，节奏很棒，继续守住纪律 👏",
                "红盘收官，赚钱的日子记得谢谢纪律，而不是谢谢运气 🎉",
                "今天赚了，请继续保持：赚小钱靠行情，赚大钱靠不乱来 ✨",
                "飘红的日子最危险——容易让人忘记止损这回事。喝杯茶冷静下 🍵",
                "账户在涨，心态别飘。明天开盘前，规则还是那条规则 🌤️"])
        elif pnl_all > -2:
            cheer = _rnd.choice([
                "今天小幅波动，别着急——坚持既定纪律，修复往往就在两三个交易日内 💪",
                "小阴小阳才是常态，大惊小怪才是大敌。按计划走就好 🙂",
                "今天市场在原地踏步，你也没必要加戏。等它先表态 🤔",
                "波动不大的一天，正好用来检查仓位和止损位，而不是刷新盈亏 📐",
                "盘面无聊说明多空都在等信号——别抢答，让子弹再飞一会儿 🕊️"])
        else:
            cheer = _rnd.choice([
                "今天回撤了些，辛苦了。按纪律控住仓位、稳住心态，市场会还你公道 🧘",
                "亏钱的一天，也是离「知道什么不该做」更近的一天 📖",
                "回撤不是失败，失控才是。今天仓位没乱动，就算守住了 🛡️",
                "行情不给面子很正常，止损位就是用来给它面子的边界 🚧",
                "老话说：会买的是徒弟，会等的是师傅，会割肉的是掌门。今天练到哪一课了 ⚔️"])
    else:
        import random as _rnd
        cheer = _rnd.choice([
            "今天也完整跑完了选股流程，辛苦了，好好休息 🌙",
            "没有持仓评估的日子，复盘照做——手艺不能生疏 🔧",
            "空仓也是仓，跑完流程就该下班了 🌆",
            "今天没账户数据，但流程一天没落下，这本身就是纪律 🧱",
            "收工。明天的机会，交给明天的开盘铃 ⏰"])
    # ⑤ 四根宏观哨兵（收盘定格：WTI 当日值入连续天数账，越阈给次日定向动作）
    try:
        import news.macro_sentinel as msent
        s_lines = msent.render_sentinel_lines()
        if s_lines:
            lines.append("")
            lines.extend(s_lines)
    except Exception as e:  # noqa: BLE001
        log("收盘宏观哨兵失败: %s" % e)
        ops_note("macro_sentinel_fail", repr(e))
    lines.append("")
    lines.append("💬 " + cheer)
    content = "\n".join(lines)
    if dry:
        log("[dry] 收盘总结预览（不推送）:\n" + content)
        return True
    try:
        cfg = load_notify_cfg()
        # 2026-11-24 修：禁止回落邮箱，避免与 6412 的指数图邮件重复
        ok_txt = _push_wechat("📅 收盘总结 %s" % asof, content, cfg, email_fallback=False)
        if ok_txt:
            # 收盘后附带「大盘4指数图」两张：① 起点归一化涨跌幅折线 ② 同轴真实点位日K蜡烛
            # （图片单独一条，企微机器人支持；失败仅留痕，不影响总结本体）
            try:
                from market import index_market_chart as _imc 
                _idata = _imc.refresh()
            except Exception:  # noqa: BLE001
                _idata = None
            # 2026-10-08 用户需求：收盘总结正文已含指数信息，不再单独推/邮指数图（避免冗余）
            if False:  # SEND_EOD_INDEX_IMG（默认关闭，防冗余；改 True 恢复）
                _push_market_image(log=log, data=_idata, pct=True)
                _push_market_image(log=log, data=_idata, pct=False)
                _push_market_image(log=log, data=_idata, dev=True)
                # 2026-09-29 用户需求：收盘总结邮件也附两张大盘指数图（与盘前/盘中一致）
                try:
                    _email_index_charts("📅 收盘总结 %s" % asof, cfg, data=_idata, dev=True)
                except Exception as _e:  # noqa: BLE001
                    log("收盘指数图邮件发送失败（不阻塞）: %s" % _e)
        return ok_txt
    except Exception as e:  # noqa: BLE001
        log("收盘总结 推送失败：%s" % e)
        ops_note("eod_push_error", repr(e))
        return False


def _push_lunch_summary(dry, use_ctx, log):
    """11:31 午间盘中总结（2026-09-08 新增，每日一次）：上午轮次 + XML DAG 主线
    + 上午多轮共振 + 持仓快照 + 午后节奏提示。无做T/买卖点指令。"""
    try:
        cache = load_cache()
        industry = build_industry()
        ctx = build_context() if use_ctx else None
        data = build_candidates(cache, industry, ctx=ctx)
    except Exception as e:  # noqa: BLE001
        log("午间总结 构建异常：%s" % e)
        ops_note("lunch_build_error", repr(e))
        return False
    if not data:
        log("午间总结：无有效数据（缓存为空？）")
        return False
    r = _load_rhythm()
    n_am = r.get("rounds", {}).get("am", 0)
    hits = r.get("hit", {})
    asof = data.get("asof", "")
    lines = ["📈 午间盘中总结 asof=%s" % asof,
             "上午完成 %d 轮选股（09:30 起每10分钟）；13:00 恢复每10分钟选股" % n_am]
    # ① 主线 XML DAG（午间优先展示 11:31 实时快照 asof=今日，退回 T-1 latest）
    dag = _load_intraday_dag()
    if dag and (dag.get("result") or {}):
        rows = []
        is_snap = dag.get("mode") == "snapshot_intraday"
        for period in ("超短", "短线", "中线", "长线", "抄底"):
            its = (dag.get("result") or {}).get(period) or []
            if not its:
                continue
            names = ", ".join(
                (it.get("name") or (it.get("code") or "?")).strip() for it in its[:6])
            rows.append("%s(%d): %s" % (period, len(its), names))
        if rows:
            title = "⭐ 主线·午间实时快照(今日盘中)" if is_snap else "⭐ 主线 XML DAG"
            lines.append(title + "\n  " + " | ".join(rows))
    # ② 上午多轮共振（名称兜底同上）
    if hits:
        names = _name_index(cache, r.get("hit_name"))
        segs = []
        for period, sidmap in sorted(hits.items(), key=lambda kv: -sum(kv[1].values())):
            top = sorted(sidmap.items(), key=lambda kv: -kv[1])[:4]
            txt = ", ".join("%s×%d" % (_find_name(data, sid, names), c)
                            for sid, c in top if c > 1)
            if txt:
                segs.append("%s: %s" % (period, txt))
        if segs:
            lines.append("📊 上午多轮入选（>1次共振参考）")
            lines.extend("  · " + s for s in segs)
    # ③ 持仓快照
    pos = data.get("positions") or []
    pf = data.get("portfolio") or {}
    pnl_all = pf.get("pnl_pct") if pf else None
    if pos:
        state_cn = {"止损警戒": "破位风险", "减仓警戒": "仓位偏高", "减仓应对": "回调应对",
                    "加仓候选": "强度尚可", "持有": "持有观察", "持有观察": "观察",
                    "数据不足": "数据不足"}
        lines.append("💼 持仓（%d 笔，整体%s）：" % (
            len(pos), ("%+.1f%%" % pnl_all) if pnl_all is not None else "数据不足"))
        for p in pos[:6]:
            pnl = ("%+.1f%%" % p["pnl_pct"]) if p.get("pnl_pct") is not None else "-"
            note = p.get("note") or ""
            note0 = note.splitlines()[0][:30] if note else ""
            lines.append("  %s %s(%s) 盈亏%s %s" % (
                state_cn.get(p["verdict"], p["verdict"]), p.get("name", ""),
                p.get("code", ""), pnl, note0))
    else:
        lines.append("💼 当前无实仓持仓记录")
    # ④ 四根宏观哨兵（午间刷新实时：日元/费半/油价，越阈给定向动作）
    try:
        import news.macro_sentinel as msent
        s_lines = msent.render_sentinel_lines()
        if s_lines:
            lines.append("")
            lines.extend(s_lines)
    except Exception as e:  # noqa: BLE001
        log("午间宏观哨兵失败: %s" % e)
        ops_note("macro_sentinel_fail", repr(e))
    lines.append("")
    lines.append("💡 午后 13:00 恢复每10分钟选股：候选构成有更新才推送（含与上午重复入选标的"
                 "），无新信号不重复打扰。")
    content = "\n".join(lines)
    if dry:
        log("[dry] 午间盘中总结预览（不推送）：\n" + content)
        return True
    try:
        # 2026-11-24 修：禁止微信回落邮箱——否则和下面的 _email_index_charts 重复发两封
        ok_txt = _push_wechat("☀️ 盘中总结 %s" % asof, content, load_notify_cfg(),
                              email_fallback=False)
        # 2026-09-29 用户需求：盘中总结邮件也附两张大盘指数图（归一化 + 同轴日K）
        try:
            _email_index_charts("☀️ 盘中总结 %s" % asof, load_notify_cfg(), dev=True)
        except Exception as _e:  # noqa: BLE001
            log("盘中指数图邮件发送失败（不阻塞）: %s" % _e)
        return ok_txt
    except Exception as e:  # noqa: BLE001
        log("午间总结推送失败：%s" % e)
        ops_note("lunch_push_error", repr(e))
        return False


def _prep_timeout(kind="dag"):
    """首刷子进程最长等待（秒）。

    盘中节奏每 10 分钟一轮，首刷不该占满；但「下载K线缓存」有缺口时实测要 6.2 分钟，
    给 420s（PUBLISH_PREP_DOWNLOAD_TIMEOUT），DAG 选股 180s（PUBLISH_PREP_TIMEOUT）足够。
    任一步超时即终止并降级用现有缓存，避免把整个盘段卡死。
    """
    if kind == "download":
        key, default = "PUBLISH_PREP_DOWNLOAD_TIMEOUT", "420"
    else:
        key, default = "PUBLISH_PREP_TIMEOUT", "180"
    try:
        return max(30, int(os.environ.get(key, default)))
    except (TypeError, ValueError):
        return int(default)


def _inproc_update_kline(log=print):
    """子进程被环境拦截(exit=5)时的**进程内**兜底：直接调增量模块 main()。

    2026-12-14 根治「数据只到 T-2、成都银行根本不在库」：
    IDE 沙箱里守护派生的子进程会秒退 exit=5（AGENTS.md 已记载），旧逻辑遇到就
    「降级放行盘中轮次（沿用现有缓存）」——于是 K 线永远停在旧日期，而且**静默**
    （用户只看到选股没信号）。进程内调用不经过 spawn，可正常跑完整增量。
    """
    try:
        from ingest import update_cache_inc as _uci
    except Exception as e:  # noqa: BLE001
        log("  ! 进程内增量更新不可用：%s %s" % (type(e).__name__, e))
        return False
    try:
        w = str(int(os.environ.get("KLINE_WORKERS", "16")))
    except (TypeError, ValueError):
        w = "16"
    try:
        _uci.main(["--workers", w])
        return True
    except SystemExit as e:                                      # noqa: BLE001
        return int(getattr(e, "code", 0) or 0) == 0
    except Exception as e:  # noqa: BLE001
        log("  ✗ 进程内增量更新失败：%s %s" % (type(e).__name__, str(e)[:160]))
        return False


def _kline_coverage_note(log=print):
    """补完 K 线后核对覆盖：全池最大日 + 落后只数，落后就留痕（status/推送可见）。"""
    try:
        from ingest import update_cache_inc as _uci
        path = _uci.CACHE_FILE
        with open(path, encoding="utf-8") as f:
            store = json.load(f)
    except Exception:                                            # noqa: BLE001
        return
    last = {}
    for code, ent in store.items():
        sn = (ent or {}).get("snaps") or []
        if sn:
            d = sn[-1].get("date")
            if d:
                last[code] = d
    if not last:
        return
    mx = max(last.values())
    behind = sum(1 for d in last.values() if d < mx)
    log("[K线覆盖] 全池 %d 只，最新 %s，落后 %d 只" % (len(last), mx, behind))
    if behind:
        try:
            ops_note("kline_coverage_gap",
                     "K线落后 %d/%d 只（全池最新 %s）" % (behind, len(last), mx))
        except Exception:                                        # noqa: BLE001
            pass


def _inproc_dag_screen(log=print, extra=None):
    """子进程被环境拦截(exit=5)时的**进程内** DAG 选股兜底。

    2026-12-14：与 `_inproc_update_kline` 同一根因。旧逻辑 DAG 子进程秒退后只打
    「三周期候选为空」→ 一整个盘段 0 票（用户看到的就是「今天没有策略信号」）。
    进程内 import 执行 `usecase_screen.main()`，需临时换 sys.argv（它内部 argparse）。
    """
    import importlib.util
    path = PREP_DAG
    d = os.path.dirname(path)
    old_cwd, old_argv = os.getcwd(), list(sys.argv)
    try:
        if d not in sys.path:
            sys.path.insert(0, d)
        os.chdir(d)
        sys.argv = [path] + list(extra or [])
        spec = importlib.util.spec_from_file_location("_usecase_screen_inproc", path)
        if spec is None or spec.loader is None:
            log("  ✗ 进程内 DAG：无法加载 %s" % path)
            return False
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)          # __main__ 守卫不触发
        rc = mod.main()
        return int(rc or 0) == 0
    except SystemExit as e:                                       # noqa: BLE001
        return int(getattr(e, "code", 0) or 0) == 0
    except Exception as e:  # noqa: BLE001
        log("  ✗ 进程内 DAG 失败：%s %s" % (type(e).__name__, str(e)[:200]))
        return False
    finally:
        os.chdir(old_cwd)
        sys.argv = old_argv


def run_prep(session, interval=600, log=print, stop_check=None):
    """盘段首刷：下载当日K线缓存 → XML DAG 当日选股（不再跑 smalltools 回溯+拟合）。失败不标记，下个检查点重试。"""
    label = "上午" if session == "am" else "下午"
    log("[盘段%s] 首刷开始：下载K线 → XML DAG 当日选股（期间不选股，约 1~7 分钟）" % label)
    ok = True
    sandbox_blocked = False
    for title, script in (("下载K线缓存", PREP_DOWNLOAD), ("XML DAG 当日选股", PREP_DAG)):
        if stop_check is not None and stop_check():
            return False
        log("  ▶ %s：%s" % (title, os.path.basename(script)))
        try:
            proc = subprocess.Popen(
                [_py_exe(), script], creationflags=_NOWIN, cwd=os.path.dirname(script),
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
                env={**os.environ, "PYTHONIOENCODING": "utf-8"})
            # 2026-12-07 P0：首刷子进程可能因沙箱/网络挂起而不输出也不退出，
            # 旧版 `for line in proc.stdout` 会无限阻塞 → 守护整天卡在首刷、
            # 盘中轮次与 9:25 竞价链全部停摆（今天 13:21 实测卡死 2 分钟无输出）。
            # 改成带超时的 communicate，输出仍逐行回显。
            _tmo = _prep_timeout("download" if script == PREP_DOWNLOAD else "dag")
            try:
                out = proc.communicate(timeout=_tmo)[0] or ''
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()
                ok, sandbox_blocked = False, True
                out = ''
                log("  ✗ %s 超时（%ds），已终止并降级" % (title, _tmo))
            for line in (out or '').splitlines():
                if line.strip():
                    log("    | " + line.rstrip())
            if ok:
                if proc.returncode != 0:
                    ok = False
                    if proc.returncode == 5:
                        sandbox_blocked = True
                    log("  ✗ %s 失败 (exit=%d)" % (title, proc.returncode))
                else:
                    log("  ✓ %s 完成" % title)
        except Exception as e:  # noqa: BLE001
            ok = False
            log("  ✗ %s 异常：%s" % (title, e))
        # 2026-12-14：下载步失败（exit=5 秒退 / 超时 / 异常）→ 改用**进程内**增量更新，
        # 不再默默「沿用现有缓存」把数据冻在 T-2（这是「数据反复补不上」的真因）。
        if not ok and script == PREP_DOWNLOAD:
            log("  ↻ 子进程不可用 → 改用进程内增量更新（不 spawn 子进程）")
            if _inproc_update_kline(log):
                ok, sandbox_blocked = True, False
                log("  ✓ 下载K线缓存 完成（进程内）")
                try:
                    _kline_coverage_note(log)
                except Exception:                                # noqa: BLE001
                    pass
        # DAG 子进程同样会 exit=5 秒退 → 进程内跑，别让整个盘段 0 票
        if not ok and script == PREP_DAG:
            log("  ↻ 子进程不可用 → 改用进程内 DAG 选股（不 spawn 子进程）")
            if _inproc_dag_screen(log):
                ok, sandbox_blocked = True, False
                log("  ✓ XML DAG 当日选股 完成（进程内）")
        if not ok:
            break
    # 2026-09-11：同步手机 COS 镜像（实仓 real_positions + 用户关注板块）。PC 侧 exe 与
    # 推送的页3 实仓、📌关注板块都读本地镜像 `records/cloud`/`user_focus_sectors.json`，
    # 而此前守护从不自动拉取 → 镜像长期陈旧（实测停在 09-05，实仓评估失真）。
    # 纯拉取，失败只留痕、不阻塞首刷（离线/无配置时沿用上一份镜像）。
    if not (stop_check is not None and stop_check()):
        if not _run_script(PREP_CLOUD, log=log, stop_check=stop_check,
                           extra=["--max", "1", "--focus"], timeout=30):
            log("  ! 手机镜像同步失败（沿用旧镜像：实仓/关注板块可能滞后）")
            ops_note("prep_cloud_fail", "手机COS镜像同步失败(实仓/关注板块沿用旧镜像)")
    # 2026-12-07 P0：IDE 沙箱里守护派生的子进程会秒退 exit=5（AGENTS.md 已记载），
    # 旧逻辑「失败不标记 prep」→ 守护盘段内无限重试首刷 → rhythm_round_due()
    # 因 prep 未完成永久短路 → 整天 rounds={}、9:25 竞价链从不触发（今天实测）。
    # 这种环境性失败放行盘中轮次：用已有缓存选股，不假装下载成功，并明确留痕。
    if not ok and sandbox_blocked:
        log("[盘段%s] 首刷子进程被环境拦截(exit=5) → 降级放行盘中轮次（沿用现有缓存）" % label)
        try:
            ops_note("prep_degraded_sandbox", "%s exit=5，盘中轮次用现有缓存" % label)
        except Exception:
            pass
        rhythm_mark_prep(session)
        return True
    if ok:
        rhythm_mark_prep(session)
        log("[盘段%s] 首刷完成，开始每 %d 秒选股推送（每段首次立即选股）" % (label, interval))
    else:
        log("[盘段%s] 首刷失败，稍后自动重试" % label)
    return ok


def _interruptible_sleep(seconds, stop_check=None):
    """分段 sleep，便于守护线程快速响应停止。"""
    step = 0.5
    while seconds > 0:
        if stop_check is not None and stop_check():
            return
        time.sleep(min(step, seconds))
        seconds -= step


EXPECT_ROUNDS = {"am": 12, "pm": 10}  # 09:30-11:20 12轮 / 13:00-14:30 10轮，每10分（下限，少则告警）


def _check_rounds(log=print):
    """15:00 尾盘核对当日轮次：少于时刻表期望则留痕告警（多为交易时段休眠/掉轮）。"""
    r = _load_rhythm()
    got = r.get("rounds", {})
    bad = {}
    for k, want in EXPECT_ROUNDS.items():
        if got.get(k, 0) < want:
            bad[k] = got.get(k, 0)
    if bad:
        msg = "  [warn] 轮次核对：%s（可能电脑在交易时段休眠/进程冻结掉轮）" % "、".join(
            "%s %d/%d 轮" % ("上午" if k == "am" else "下午", v, EXPECT_ROUNDS[k])
            for k, v in sorted(bad.items()))
        log(msg)
        ops_note("miss_rounds", msg)
    else:
        log("  ✓ 轮次核对：上午%d/%d 下午%d/%d 达标" % (
            got.get("am", 0), EXPECT_ROUNDS["am"], got.get("pm", 0), EXPECT_ROUNDS["pm"]))


def _monthly_pool_refresh(dry, log):
    """月度双创核心池刷新（用户 2026-09-16 需求：每月 1 日更新股票池和个股板块，
    剔除 ST/亏损）。

    动作：重算 data/picks/cybc_pool.json（东财行业/PE/市值综合评分，剔新 ST/亏损、
    纳入次新）→ 新入池股补 2008 起全历史（cybc_pool.py --history）→ 微信概要。
    幂等：月度 flag（data/picks/cybc_pool_month.json 记已执行月份），
    月 1 日守护未开则当月首个守护日自动补跑。返回 True=已执行。
    """
    import subprocess
    ym = datetime.date.today().strftime("%Y-%m")
    here = os.path.dirname(os.path.abspath(__file__))
    # 2026-12-16：原路径写成 smalltools/data/picks/（目录不存在），写 flag 时
    # FileNotFoundError 冒出 daemon_serve → publish 守护每 77s 崩溃重启。
    # 真实数据根目录是仓库根 data/picks/（与 ingest/cybc_pool.py 的 POOL_FILE 一致）。
    flag = os.path.join(ROOT, "data", "picks", "cybc_pool_month.json")
    try:
        with open(flag, encoding="utf-8") as f:
            if json.load(f).get("ym") == ym:
                return False
    except (OSError, ValueError):
        pass
    log("🔄 月度池刷新（%s）…" % ym)
    py = _py_exe()
    try:
        r1 = subprocess.run([py, "-X", "utf8", os.path.join(here, "ingest/cybc_pool.py")],
                            creationflags=_NOWIN, capture_output=True, text=True, timeout=600,
                            encoding="utf-8", errors="replace")
        n_new = ""
        try:
            with open(os.path.join(os.path.dirname(here), "data", "picks",
                                   "cybc_pool.json"), encoding="utf-8") as f:
                n_new = json.load(f).get("n")
        except (OSError, ValueError):
            pass
        r2 = subprocess.run(
            [py, "-X", "utf8", os.path.join(here, "ingest/cybc_pool.py"), "--history"],
            creationflags=_NOWIN, capture_output=True, text=True, timeout=1800,
            encoding="utf-8", errors="replace")
        ok = r1.returncode == 0 and r2.returncode == 0
        body = ("月度双创核心池刷新 %s：%s 只入池（%s）\n全历史缓存：%s"
                % (ym, n_new or "?",
                   (r1.stdout or "").strip().splitlines()[-1:] or ["—"],
                   (r2.stdout or "").strip().splitlines()[-1] if r2.stdout else "—"))
        if not ok:
            body += "\n⚠ stderr: %s" % ((r1.stderr or r2.stderr or "")[:200])
        log(("✓ " if ok else "✗ ") + "月度池刷新" + ("" if ok else "失败"))
        ops_note("monthly_pool", body[:400])
        if not dry:
            try:
                _push_wechat("🔄 月度池刷新 %s" % ym, body, load_notify_cfg())
            except Exception as e:  # noqa: BLE001
                log("池刷新微信推送失败：%s" % e)
    except Exception as e:  # noqa: BLE001
        log("月度池刷新异常：%s" % e)
        ops_note("monthly_pool_fail", "%s: %s" % (type(e).__name__, e))
        return False
    # 2026-12-16：刷新失败**不写 flag、不返回 True** —— 否则「本月已刷新」被误标记，
    # 本月永不再重试（且调用方的退避分支成死代码）。失败交回调用方走统一退避。
    if not ok:
        return False
    # 2026-12-16：flag 写入不能杀死守护（原来裸 open 抛错 → publish 崩溃重启循环）。
    try:
        os.makedirs(os.path.dirname(flag), exist_ok=True)
        with open(flag, "w", encoding="utf-8") as f:
            json.dump({"ym": ym, "at": datetime.datetime.now().isoformat()}, f,
                      ensure_ascii=False)
    except OSError as e:  # noqa: BLE001
        log("⚠ 月度池 flag 落盘失败（不影响刷新结果）：%s" % e)
        ops_note("monthly_pool_flag_fail", "%s: %s" % (type(e).__name__, e))
    return True


def _offhour_watch_until(target, dry, log, stop_check):
    """非交易时间哨兵（2026-09-17 用户口径修正）：每小时**只采集去重存池**。

    昨晚（09-17 凌晨 02:39）实测每小时推送太频繁，用户要求删除非交易时间的即时推送，
    改为「采集 + 去重 + 写新闻池」（records/_offhour_news_pool.jsonl），
    推送统一交给 08:00 pre8 与盘中 1h 节奏消费（push=False）。
    到 target 时刻返回，交回正常盘段节奏。详见 smalltools/news.offhour_watch.py。
    """
    while stop_check is None or not stop_check():
        now = datetime.datetime.now()
        if now >= target:
            return
        # 2026-12-06 用户口径「非交易日就没必要运行了」：休市日连「每小时采集去重」
        # 也不做，直接返回；由 daemon_serve 的 _rest 分支退出进程。
        try:
            from trade import trade_calendar as _tcal_rest
            if _tcal_rest.daemon_rest_skip():
                log("[%s] 非交易日休市 → 非交易哨兵停止（不采集）；"
                    "下一交易日 08:00 由 rest-wait / start all 拉起" % now.strftime("%m-%d %H:%M"))
                return
        except Exception:
            pass
        # 2026-11-06: nightly tplan push removed; plans only 08:30-15:30
        try:
            import news.offhour_watch as _offhour_watch
            _offhour_watch.run_hourly(dry=dry, log=log, push=False)
        except Exception as e:  # noqa: BLE001
            log("非交易时间哨兵异常: %s %s" % (type(e).__name__, e))
        nxt = (now + datetime.timedelta(hours=1)).replace(
            minute=5, second=0, microsecond=0)   # 下一整点过后 5 分
        if nxt >= target:
            _sleep_until(target, stop_check)
            return
        _sleep_until(nxt, stop_check)


def _ensure_limit_pool_today():
    """每日一次：涨停收盘票积累池 + 近 N 日涨停回调优先名单（2026-12-18）。"""
    try:
        import json as _json
        from first_limit import first_limit_archive as _FL
        stamp = os.path.join(ROOT, "data", "first_limit_pool_last.json")
        today = time.strftime("%Y-%m-%d")
        if os.path.isfile(stamp):
            try:
                if _json.load(open(stamp, encoding="utf-8")).get("date") == today:
                    return
            except Exception:  # noqa: BLE001
                pass
        # 2026-12-19：SQLite 池（data/first_limit_pool.db）：最近10交易日首次触板/涨停（3/2/1星）、
        # 趋势向下直接剔除；回调窗口默认 10 日（5v10 回测 10 日略优，故默认 10）
        _res = _FL.refresh(keep_days=_FL.KEEP_DAYS, days=_FL.PULLBACK_DAYS)
        _pb = _res.get("pullback") or {}
        with open(stamp, "w", encoding="utf-8") as f:
            _json.dump({"date": today, "n": _res.get("kept", 0),
                        "pullback": _pb.get("n", 0)}, f)
        print("[涨停池] 最近%d日首次触板/涨停%d条→入池%d(趋势剔除%d/跌停剔除%d)｜回调%d只(DB)"
              % (_res.get("keep_days", 10), _res.get("scanned_first", 0),
                 _res.get("kept", 0), _res.get("down_pruned", 0),
                 _res.get("limit_down_pruned", 0), _pb.get("n", 0)), flush=True)
        try:
            from screen import etf_sector_trend as _ET
            _et = _ET.build()
            if _et.get("ok"):
                print("[板块趋势] %s 代理=%s 向下%d只" % (
                    _et.get("as_of"), _et.get("proxy"), _et.get("down_n")), flush=True)
        except Exception as _e:  # noqa: BLE001
            print("[板块趋势] 跳过: %s" % str(_e)[:100], flush=True)
    except Exception as e:  # noqa: BLE001
        print("[涨停池] 跳过: %s" % str(e)[:100], flush=True)


def _ensure_etf_trend_live(log=print, min_interval=1800):
    """ETF 日线 + 板块趋势闸门盘中周期刷新（2026-12-19 用户问「ETF 是否实时更新」）。

    原：只在守护启动时 `_ensure_limit_pool_today()` 里 build 一次（08:00 拿到的是昨收）。
    现：交易日每 30 分钟（[min_interval] 秒）重建一次 → 盘中 ETF 当日进行中 K 线 + 趋势闸门随之更新。
    """
    try:
        import json as _json
        stamp = os.path.join(ROOT, "data", "etf_sector_trend_last.json")
        now = time.time()
        last = 0.0
        try:
            last = float(_json.load(open(stamp, encoding="utf-8")).get("ts") or 0)
        except Exception:
            last = 0.0
        if now - last < min_interval:
            return
        # 先写时间戳做节流（失败也不每轮重试刷屏）
        os.makedirs(os.path.dirname(stamp), exist_ok=True)
        with open(stamp, "w", encoding="utf-8") as _f:
            _json.dump({"ts": now, "date": time.strftime("%Y-%m-%d")}, _f)
        if datetime.datetime.now().weekday() >= 5:
            return
        from screen import etf_sector_trend as _ET
        et = _ET.build()
        if et.get("ok"):
            with open(stamp, "w", encoding="utf-8") as _f:
                _json.dump({"ts": now, "date": time.strftime("%Y-%m-%d"),
                            "generated_at": et.get("generated_at"), "as_of": et.get("as_of"),
                            "proxy": et.get("proxy"), "stale": et.get("stale"),
                            "down_n": et.get("down_n")}, _f, ensure_ascii=False)
            log("[板块趋势] 周期刷新 as_of=%s proxy=%s down=%s" % (
                et.get("as_of"), et.get("proxy"), et.get("down_n")))
    except Exception as e:  # noqa: BLE001
        try:
            log("[板块趋势] 周期刷新跳过: %s" % str(e)[:100])
        except Exception:
            pass


def daemon_serve(prep=True, interval=300, dry=False, use_ctx=True,
                 log=print, stop_check=None):
    """盘段守护 v4（2026-09-11 用户确认节奏；2026-09-13 间隔 15→10 分钟）：

    08:00 盘前情报（宏观 + 美股收盘 → 利好利空板块判定 → 候选标的 → 推送+存库）
        → 09:00 预热（K线下载+情报扫描暖缓存）+ 亚太情报（日经/KOSPI/恒生实时→同上）
        → 09:20 开盘前大盘速览（4指数同轴叠加图+强弱结论+🧭期货与库存速览）
        → 09:30-11:30 每 10 分钟选股（09:30 首次，开盘立刻选股）
            * 候选构成/实仓建议有变化才推送；无变化跳过（仍上传 COS 供 APK 查询）
            * 若推送则完整推送（含与上轮重复入选的标的）
        → 11:31-12:00 午间盘中总结（每日一次）
        → 13:00-14:30 每 10 分钟（之后不再盘中选股）
        → 15:00 尾盘最后一次 K 线拉取（仅下载）
        → 15:10 收盘总结：当日选股+持仓回顾+纪律+鼓励（无做T/买卖点指令）
        → 15:12 ETF低位 usecase 当日发布（XML 单一源）+ 推送行情到手机
        → 15:20 收盘复盘（表格化：板块判定对错/当日选股/近5日巡诊/实仓镜像）
    盘中情报：独立 market_scan.py 守护同频扫描，有变动才推送。
    盘中轮推送不再含「实仓买卖/做T」建议；守护/选股错误写入 _daemon_ops.jsonl。
    """
    _inbox_last_ts = [0]  # inbox 扫描节流（每 60 秒最多一次，详见主循环）
    log("盘段守护 v4：08:00 盘前情报 → 09:00 预热/亚太情报 → 09:20 盘前速览 → 09:30 起每10分选股 "
        "→ 11:31 午间总结 → 13:00 起每10分 → 15:00 尾盘 → 15:10 收盘总结 → 15:20 表格化复盘")
    # 2026-12-18：长动作（盘段首刷下载+DAG 选股 1~10 分钟、整轮 598s）期间主循环不回到顶部写心跳，
    # 心跳会被 watchdog/status 判旧；用后台线程每 30s 独立写心跳（与主循环同一 writer，原子替换）。
    try:
        import threading as _thr
        def _hb_loop():
            while stop_check is None or not stop_check():
                try:
                    DH.write_heartbeat("publish", slot=_slot_of(dt.datetime.now()),
                                       interval=interval, dry=bool(dry))
                except Exception:                                # noqa: BLE001
                    pass
                time.sleep(30)
        _thr.Thread(target=_hb_loop, name="publish-hb", daemon=True).start()
    except Exception as _e:                                      # noqa: BLE001
        log("心跳线程启动跳过: %s" % str(_e)[:60])
    # 2026-09-15：启动即冲刷推送积压队列（密钥迁移/断网期间失败落盘的消息，
    # 通道恢复后开机即补发，不等到下一个动作点）
    try:
        push_channel.flush_pending()
    except Exception as e:  # noqa: BLE001
        log("启动冲刷积压异常: %s %s" % (type(e).__name__, e))
    # 2026-12-07：守护启动即做一次「日切旧单清理」，保证下一个交易日开始前
    # orders.json 里没有上一交易日残留的未消费指令（QMT 侧另有 EXPIRED 闸，双保险）。
    try:
        from live import auto_orders as _AO0
        _n = _AO0.purge_stale_orders('daemon startup')
        if _n:
            log("启动日切：清空跨日旧单 %d 笔" % _n)
    except Exception as e:  # noqa: BLE001
        log("启动日切清理跳过: %s" % str(e)[:80])
    _ensure_limit_pool_today()
    while stop_check is None or not stop_check():
        now = datetime.datetime.now()
        # 2026-12-16：每轮写**独立心跳文件**（不依赖日志 mtime）。
        # 目的：watchdog 能区分「进程活着但没干活」与「日志刚好没写」，
        # 同时让「心跳停止」可观测（run/heartbeat/publish.json）。
        try:
            DH.write_heartbeat("publish", slot=_slot_of(now),
                                interval=interval, dry=bool(dry))
        except Exception:                                        # noqa: BLE001
            pass
        # ── 非交易日（周末/节假日）：全天睡眠，醒在下一交易日 08:00 ──
        try:
            from trade import trade_calendar as _tcal 
            _rest = not _tcal.is_trading_day(now.date())
        except Exception as e:  # noqa: BLE001
            log("交易日历不可用（按周末判断兜底）: %s %s" % (type(e).__name__, e))
            _rest = now.weekday() >= 5
        if _rest:
            # 2026-12-06：非交易日直接退出守护（此前是「每小时宏观哨兵」空转一整天）。
            # 交易日的盘后/早间空档仍走 _offhour_watch_until 采集去重，口径不变。
            try:
                from trade import trade_calendar as _tcal_skip
                _skip_rest = _tcal_skip.daemon_rest_skip()
            except Exception:
                _skip_rest = False
            if _skip_rest:
                # 2026-12-14 根治：以前这里直接 return 退出进程，退出后没人保证周一 08:00
                # 拉起（rest-wait 不常驻 / 计划任务未注册 / watchdog 未常驻）→ 12-14 事故。
                # 改为原地睡到下一交易日 08:00 再继续，进程常驻但不干活。
                try:
                    from daemon.rest_sleep import sleep_to_next_open
                    sleep_to_next_open(log)
                except Exception as e:  # noqa: BLE001
                    log("[%s] 休市休眠失败(%s) → 回落旧行为：退出" % (
                        now.strftime("%m-%d %H:%M"), e))
                    return
                continue
            try:
                nxt = _tcal.next_trading_at(now, 8, 0)
            except Exception:  # noqa: BLE001
                nxt = next_weekday_at(now, 8, 0)
            log("[%s] 非交易日 → 每小时宏观哨兵直到 %s 08:00 盘前情报（旧口径/开关已关）" % (
                now.strftime("%m-%d %H:%M"), nxt.strftime("%m-%d")))
            _offhour_watch_until(nxt, dry, log, stop_check)
            continue
        # ── 每 60 秒顺带扫一次 inbox（与盘段节奏解耦，盘段/空档/非交易日均生效）
        # 2026-09-15 接入：用户在 CS 网页上传文本/log，daemon 自动感知并分析
        # 处理流程见 smalltools/workbench/inbox_analyze.py
        try:
            import time as _t
            if _t.time() - _inbox_last_ts[0] >= 60:
                _inbox_last_ts[0] = _t.time()
                # 2026-12-07 修复：模块实际在 workbench/inbox_analyze.py，
                # 旧写法 `from workbench.workbench import inbox_analyze` 每次守护轮询必抛
                # ImportError，inbox 自动分析从未生效。
                from workbench import inbox_analyze as _inbox_analyze
                n = _inbox_analyze.scan_once(log=log)
                if n:
                    log("✓ inbox 本轮处理 %d 个文件（详见微信推送 + data/outbox/）" % n)
        except Exception as e:  # noqa: BLE001
            log("inbox 扫描异常: %s %s" % (type(e).__name__, e))
        # 2026-12-19：交易日每 30 分钟刷新 ETF 日线 + 板块趋势（盘中随 ETF 实时走）
        _ensure_etf_trend_live(log)
        slot = _slot_of(now)
        # ── 08:00-08:59 盘前情报（宏观 + 美股收盘 → 利好利空板块 → 候选标的 → 存库）──
        if slot == "pre8":
            if rhythm_need_flag("pre8"):
                if now.hour * 60 + now.minute < 8 * 60:
                    _sleep_until(_today_at(8, 0), stop_check)
                    continue
                # 2026-11-06 用户口径：08:30 盘前合集邮件取消，只保留 09:00 那一封。
                # 这里仍跑 _morning_digest_pre8 是为了构建 pre8 情报并存库落盘
                # （板块判定 / PEG 早报 / 日历季节律 / 年度叠加 等），函数内部已不再发送。
                try:
                    if _morning_digest_pre8(dry, log, send_at=(8, 30)):
                        rhythm_mark_flag("pre8")
                        log("✓ 08:30 盘前情报已采集入库（合集邮件按用户要求停用）")
                    else:
                        log("08:30 盘前情报采集失败（2 分钟后重试）")
                        _interruptible_sleep(120, stop_check)
                except Exception as e:  # noqa: BLE001
                    log("08:30 盘前情报采集异常：%s（2 分钟后重试）" % e)
                    _interruptible_sleep(120, stop_check)
                continue
            _sleep_until(_today_at(9, 0), stop_check)
            continue
        # ── 09:00-09:29 预热 ──
        if slot == "pre":
            if prep and rhythm_need_flag("pre"):
                if not run_pre_preheat(log=log, stop_check=stop_check):
                    _n_try = DH.backoff_fail("publish.pre")
                    log("[09:00 预热] 失败（第 %d 次），%.0f 秒后重试" % (
                        _n_try, min(900, 60 * (2 ** (_n_try - 1)))))
                    _interruptible_sleep(min(900, 60 * (2 ** (_n_try - 1))), stop_check)
                    continue
                DH.backoff_clear("publish.pre")
            # 2026-10-30：「亚太情报 + 开盘前大盘速览 + 大盘五指数+黄金图」由一个流程函数
            # 整合成一封邮件（多附件）+ 一条汇总文本，09:00 一次发完。
            if rhythm_need_flag("pre9") or rhythm_need_flag("pre_msg"):
                try:
                    ok9 = _morning_digest_pre9(dry, log)
                except Exception as e:  # noqa: BLE001
                    log("09:00 盘前合集异常：%s" % e)
                    ok9 = False
                if ok9:
                    rhythm_mark_flag("pre9")
                    rhythm_mark_flag("pre_msg")
                    DH.backoff_clear("publish.pre9")
                    log("✓ 09:00 盘前合集完成")
                else:
                    _n_try = DH.backoff_fail("publish.pre9")
                    log("09:00 盘前合集失败（第 %d 次），%.0f 秒后重试" % (
                        _n_try, min(900, 60 * (2 ** (_n_try - 1)))))
                    _interruptible_sleep(min(900, 60 * (2 ** (_n_try - 1))), stop_check)
                    continue
            # 2026-12-07 P0：09:15 / 09:25 两个竞价动作点。
            # 旧版 pre 段在 09:00 合集后直接睡到 09:30，9:25 窗口内守护根本不醒，
            # 集合竞价龙头流程从上线起就没在真实时段跑过（台账停在 11-25）。
            if rhythm_need_flag("auction_req"):
                _sleep_until(_today_at(9, 15), stop_check)
                if stop_check is not None and stop_check():
                    continue
                # 守护 9:15 之后才启动时 _sleep_until 立即返回，照样补写请求
                prepare_auction_request(log=log)
                rhythm_mark_flag("auction_req")
                continue
            if rhythm_need_flag("auction925"):
                _sleep_until(_today_at(9, 25), stop_check)
                if stop_check is not None and stop_check():
                    continue
                if rhythm_need_flag("auction_req"):
                    prepare_auction_request(log=log)
                    rhythm_mark_flag("auction_req")
                build_auction_925_ledger(log=log)
                rhythm_mark_flag("auction925")
                continue
            _sleep_until(_today_at(9, 30), stop_check)
            continue
        # ── 交易盘段：首刷 → 每 interval 秒(默认10分钟)轮 ──
        if slot in ("am", "pm"):
            # 2026-12-07 P0：09:30~09:45 竞价窗口内，首轮必须抢在 run_prep 之前跑。
            # run_prep 要 1~7 分钟（或像今天这样 exit=5 无限重试），等它做完
            # 早已过 9:45，apply_auction_gate / apply_auction_direct 永远不生效。
            _hm = now.hour * 60 + now.minute
            if (slot == "am" and 9 * 60 + 30 <= _hm <= 9 * 60 + 45
                    and rhythm_need_flag("auction_rush")):
                if rhythm_need_flag("auction_req"):
                    prepare_auction_request(log=log)
                    rhythm_mark_flag("auction_req")
                if rhythm_need_flag("auction925"):
                    build_auction_925_ledger(log=log)
                    rhythm_mark_flag("auction925")
                log("[竞价] 09:30~09:45 抢跑首轮（不等 run_prep，保证窗口内直达生效）")
                _do_round(slot, dry, use_ctx, log)
                rhythm_mark_flag("auction_rush")
                continue
            if prep and rhythm_need_prep(slot):
                run_prep(slot, interval=interval, log=log, stop_check=stop_check)
                continue
            r = _load_rhythm()
            n_r = r.get("rounds", {}).get(slot, 0)
            last_at = r.get("round_at", {}).get(slot)
            # 2026-11-18 审查修 P0：旧版 n_r==0 短路 → run_once 失败时 rounds 不增，
            # last_at 再新也无视 → 每轮循环立刻重跑（刷屏/重复推送）。
            # 修复：首轮判定必须同时满足 rounds==0 **且没有本段轮次时间**。
            do_round = (n_r == 0 and not last_at)
            if last_at:
                # 距上轮 ≥ interval 即轮（不限于整刻）：守护短轮询若被系统休眠
                # 冻结，唤醒后只要仍在本段内即可补跑错过的轮，避免整段缺轮。
                try:
                    lt = datetime.datetime.combine(
                        now.date(),
                        datetime.datetime.strptime(last_at, "%H:%M:%S").time())
                    elapsed = (now - lt).total_seconds()
                    # 失败轮次用 60s 最小退避（成功轮仍按 interval-30），避免异常时刷屏
                    retry_floor = 60 if n_r == 0 else interval - 30
                    if elapsed >= retry_floor:
                        do_round = True
                except ValueError:
                    do_round = True
            if do_round:
                _do_round(slot, dry, use_ctx, log)
                # 2026-10-31：盘中做T只保留一个通道 —— _do_round 内的 _t_unwind_round
                # （当日生效计划 + 解套，≥120 分钟且内容变化才推）。
                # 原这里再调 _t_trade_push_once（开盘跳空缺口做T信号）→ 同一时段两条做T消息，用户反馈重复。
                continue
            _interruptible_sleep(5, stop_check)
            continue
        # ── 空档（开盘前/午休/14:30 后）──
        hm = now.hour * 60 + now.minute
        # 11:31-12:00 午间盘中总结（每日一次）
        if 11 * 60 + 31 <= hm <= 12 * 60 and (rhythm_need_flag("lunch")
                                            or rhythm_need_flag("dw_lunch")):
            # 2026-12-16：原来整块挂在 rhythm_need_flag("lunch") 下 → lunch 标记置位后
            # 整块不再进入，dw_lunch 失败就**永久静默跳过**（再也没人重试）。
            # 改为两个子槽位各自独立：lunch 成功才置 lunch；dw_lunch 失败走统一退避。
            if rhythm_need_flag("lunch_snap"):
                run_lunch_snapshot(log=log, stop_check=stop_check)
                rhythm_mark_flag("lunch_snap")  # 只尝试一次，失败不阻塞总结
            if rhythm_need_flag("lunch"):
                if _push_lunch_summary(dry, use_ctx, log):
                    rhythm_mark_flag("lunch")
                    DH.backoff_clear("publish.lunch")
                    log("✓ 午间盘中总结完成")
                else:
                    _n_try = DH.backoff_fail("publish.lunch")
                    log("午间盘中总结失败（第 %d 次），%.0f 秒后重试" % (
                        _n_try, min(900, 60 * (2 ** (_n_try - 1)))))
                    _interruptible_sleep(min(900, 60 * (2 ** (_n_try - 1))), stop_check)
            # 2026-11-12 用户需求：午间收盘也统计一次高息（仅刷新命中名单，不写精选/跟踪快照）
            if rhythm_need_flag("dw_lunch"):
                _dw_ok = False
                try:
                    from dividend import dividend_watch as _dw 
                    _dwout = _dw.run_daily(upload_file=not dry, update_selection=False, log=log)
                    log("✓ 午间高息扫描完成 %d 只（via %s%s）"
                        % (len((_dwout.get("res") or {}).get("rows") or []), _dwout.get("via"),
                           "，已上传 COS" if _dwout.get("uploaded") else "，上传跳过"))
                    _dw_ok = True
                except Exception as _e5:  # noqa: BLE001
                    log("午间高息扫描失败（不阻塞）：%s %s" % (type(_e5).__name__, _e5))
                if _dw_ok:
                    try:
                        if launch_workbench_stats(log, tag="lunch"):
                            log("✓ 午间工作台统计重生成已后台启动")
                    except Exception as _e6:  # noqa: BLE001
                        log("午间工作台统计启动失败（不阻塞）：%s %s" % (type(_e6).__name__, _e6))
                    rhythm_mark_flag("dw_lunch")
                    DH.backoff_clear("publish.dw_lunch")
                else:
                    _n_try = DH.backoff_fail("publish.dw_lunch")
                    log("午间高息扫描失败（第 %d 次），%.0f 秒后重试" % (
                        _n_try, min(900, 60 * (2 ** (_n_try - 1)))))
                    _interruptible_sleep(min(900, 60 * (2 ** (_n_try - 1))), stop_check)
            continue
        # 2026-11-12：收盘自我反思 agent（15:20 复盘之后跑一次，不阻塞、不 continue 以免跳过收盘复盘）
        # 用户口径：不要按钮，自动调用 + 落盘 + 推送到通知。
        if 15 * 60 + 15 <= hm <= 15 * 60 + 45 and rhythm_need_flag("eod_reflect"):
            try:
                from workbench.workbench import eod_reflect as _er 
                rep, _llm = _er.reflect(log=log)
                log("✓ 收盘自我反思完成（写 data/records/_eod_reflect_%s.md，llm=%s）" % (_er._today(), _llm))
                try:
                    from push import push_text_cli as P 
                    P.push_text_cli(rep[:1500], title="收盘自我反思 %s" % _er._today())
                except Exception as _e8:  # noqa: BLE001
                    log("收盘自我反思推送失败（不阻塞）：%s %s" % (type(_e8).__name__, _e8))
            except Exception as _e7:  # noqa: BLE001
                log("收盘自我反思失败（不阻塞）：%s %s" % (type(_e7).__name__, _e7))
            rhythm_mark_flag("eod_reflect")
        if hm >= 15 * 60:
            if rhythm_need_flag("tail"):
                if run_tail_kline(log=log, stop_check=stop_check):
                    DH.backoff_clear("publish.tail")
                    if rhythm_need_flag("cfz"):
                        if run_close_freeze(log=log, stop_check=stop_check):
                            rhythm_mark_flag("cfz")
                else:
                    # 2026-12-15：失败必须退避。tail 标记不置位 → 本分支下一轮还会进来，
                    # 不 sleep 就是**原地死循环**（实测 22:02~22:35 刷出 16 万行日志 / 12MB，
                    # 且当日 K 线始终补不上）。
                    # 2026-12-16：改用统一退避表（DH.backoff）——失败次数越多等得越久
                    # （60s→120s→240s…上限 15min），跨轮生效，不必每轮都刷一遍。
                    _n_try = DH.backoff_fail("publish.tail")
                    log("  ! 尾盘K线拉取失败（第 %d 次），%.0f 秒后重试" % (
                        _n_try, min(900, 60 * (2 ** (_n_try - 1)))))
                    _interruptible_sleep(min(900, 60 * (2 ** (_n_try - 1))), stop_check)
                _check_rounds(log)
                continue
            # 尾盘定格后 15:00-15:09 窗口：当日选股入账本 + 到期信号结算。
            # 自检失败仅降级（总结里无该段），绝不让 15:10 收盘总结被拖住。
            if hm < 15 * 60 + 10 and rhythm_need_flag("learn"):
                if not run_self_review(log=log, stop_check=stop_check):
                    _n_try = DH.backoff_fail("publish.learn")
                    _interruptible_sleep(min(900, 30 * (2 ** (_n_try - 1))), stop_check)
                else:
                    DH.backoff_clear("publish.learn")
                continue
            if rhythm_need_flag("sum"):
                if hm < 15 * 60 + 10:
                    _sleep_until(_today_at(15, 10), stop_check)
                    continue
                if _push_eod_summary(dry, use_ctx, log):
                    rhythm_mark_flag("sum")
                    DH.backoff_clear("publish.sum")
                    log("✓ 收盘总结完成")
                else:
                    _n_try = DH.backoff_fail("publish.sum")
                    log("收盘总结失败（第 %d 次），%.0f 秒后重试" % (
                        _n_try, min(900, 60 * (2 ** (_n_try - 1)))))
                    _interruptible_sleep(min(900, 60 * (2 ** (_n_try - 1))), stop_check)
                continue
            # 15:12：ETF 低位 usecase 当日发布 + 推送行情到手机（每日一次）
            if rhythm_need_flag("etf"):
                if hm < 15 * 60 + 12:
                    _sleep_until(_today_at(15, 12), stop_check)
                    continue
                if run_etf_publish(log=log):
                    rhythm_mark_flag("etf")
                    DH.backoff_clear("publish.etf")
                    log("✓ ETF usecase 当日发布 + 手机行情推送完成")
                else:
                    # 2026-12-16：统一退避（实测 exit=5 沙箱拦截时每轮重试 = 刷屏）
                    _n_try = DH.backoff_fail("publish.etf")
                    log("ETF usecase 发布失败（第 %d 次），%.0f 秒后重试" % (
                        _n_try, min(900, 60 * (2 ** (_n_try - 1)))))
                    _interruptible_sleep(min(900, 60 * (2 ** (_n_try - 1))), stop_check)
                continue
            # 15:20：收盘复盘（表格化）a 板块判定对错 / b 当日选股 / c 近5日巡诊 / d 实仓镜像
            if rhythm_need_flag("rev"):
                if hm < 15 * 60 + 20:
                    _sleep_until(_today_at(15, 20), stop_check)
                    continue
                try:
                    # 2026-11-06 用户口径：只保留 15:11「收盘总结」，删除 15:20
                    # 「收盘复盘」邮件调用（失败重试曾导致 15:23 / 15:24 连发两封，
                    # 且正文「· xxx：2 行 / 1 行 / 10 行」这类行数摘要无意义）。
                    # 复盘表格与复盘包仍生成落盘并上传 COS，供 APK「📝 复盘」查看。
                    _rev_ok = True
                    if _rev_ok or dry:
                        rhythm_mark_flag("rev")
                        log("✓ 15:20 复盘邮件已停用，执行收盘数据任务")
                        # 2026-12-23：下午收盘自动生成复盘缓存（exe 打开即显示）
                        try:
                            from review import review_auto as _RA
                            _d = _RA.build("下午收盘")
                            log("[15:20 复盘] 下午复盘缓存已生成 %d 行" % len(_d.get("rows") or []))
                        except Exception as _e:  # noqa: BLE001
                            log("[15:20 复盘] 生成失败: %s" % str(_e)[:100])
                        # 2026-09-29：收盘复盘不再单独发指数图（收盘总结已含），避免重复
                        # 2026-09-25 用户需求：收盘后为持仓票生成「次日做T交易范围」
                        # （T-1 预测；次日开盘前用大盘缺口/板块情绪修正 = _t_range.refine）
                        try:
                            from t import t_range as _t_range 
                            _tout = _t_range.batch(save=True,
                                                   log=lambda s: log("  做T计划" + s))
                            if _tout.get("error"):
                                log("做T计划生成跳过：%s" % _tout["error"])
                            else:
                                log("✓ 次日做T范围已生成 %d 只 → data/t_plans/" % len(_tout))
                        except Exception as e:  # noqa: BLE001
                            log("做T计划生成失败（不阻塞）：%s %s" % (type(e).__name__, e))
                        # 2026-11-08：板块资金流强度 / 板块位置映射收盘重算 + 上传 COS。
                        #   原来只有手工 `--upload` 才推，守护/定时任务都不带该参数，
                        #   COS 上根本没有对象 → APK「远程 → 下载」两个包必然 404。
                        try:
                            from sector import sector_flow_strength as _sfs 
                            _sst = _sfs.build()
                            _sfs.export_map(_sst)
                            if not dry:
                                _sfs.upload()
                            log("板块资金流强度/板块位置映射已刷新" + ("（dry 未上传）" if dry else "并上传"))
                        except Exception as _es:  # noqa: BLE001
                            log("板块资金流刷新失败（不阻塞）：" + str(_es))
                        # 2026-12-06：板块成分收盘补拉（APK 龙头页/股池兜底数据源）。
                        #   data/board_members.json 由 push_bundle 随包下发，原先只有手工
                        #   `--members` 才更新；当日已刷新则跳过，失败不阻塞收盘任务。
                        try:
                            import datetime as _dt
                            import os as _os
                            _mp = _sfs.MEMBERS
                            _fresh = (_os.path.isfile(_mp) and
                                      _dt.date.fromtimestamp(_os.path.getmtime(_mp)) == _dt.date.today())
                            if dry or _fresh:
                                log("板块成分当日已刷新（或 dry），跳过补拉")
                            else:
                                _uni = _sfs.board_universe(_sfs._session(), kind="t2")
                                _bm = _sfs.do_fetch_members(_uni, workers=8)
                                log("✓ 板块成分收盘补拉 %d 个板块 → data/board_members.json" % len(_bm))
                        except Exception as _eb:  # noqa: BLE001
                            log("板块成分补拉失败（不阻塞）：" + str(_eb))
                        # 2026-10-07：收盘复盘必推次日做T计划（T-1）
                        # PC 实现见 smalltools/t/t_trade_usecase.py（与 APK 同一份 t_trade_pipeline.xml）
                        # 2026-10-31：改推「持仓做T计划（次日区间）」排版（用户指定 2026-10-07 02:05 格式），
                        # 并停用旧的「开盘跳空缺口做T信号」独立推送 —— 此前收盘会连发两条做T消息（重复）。
                        try:
                            _t_plan_push(log, dry=dry, force=True, tag="收盘次日计划",
                                         next_day=True)
                        except Exception as _e:  # noqa: BLE001
                            log("做T计划（收盘次日计划）推送失败（不阻塞）：" + str(_e))
                        try:
                            _t_unwind_round(log, dry=dry, tag="收盘解套", with_t=False)
                        except Exception as _e:  # noqa: BLE001
                            log("收盘解套推送失败（不阻塞）：" + str(_e))
                        # 2026-10-07：商品链/港股因子落库（二者只有实时行情、无历史时序，
                        # 先逐日存 data/_factor_snap.jsonl，攒够样本后才能校准权重/回测）
                        try:
                            from ai import factor_snap_log as _fsl 
                            if _fsl.append():
                                log("✓ 商品链/港股快照已落库（data/_factor_snap.jsonl）")
                        except Exception as _e2:  # noqa: BLE001
                            log("因子快照落库失败（不阻塞）：" + str(_e2))
                        # 2026-09-27：收盘后固化「板块资金流」时序（data/sector_flow_daily.json
                        # 按日 key 追加固化，攒够天数后即可做「资金流入后还有多少次流入」纵向统计）
                        try:
                            from sector import sector_heatmap as _sector_heatmap 
                            _n = _sector_heatmap.save_flow_daily()
                            log("✓ 板块资金流已固化 %d 个板块 → data/sector_flow_daily.json" % _n)
                        except Exception as e:  # noqa: BLE001
                            log("板块资金流固化跳过（不阻塞）：%s %s" % (type(e).__name__, e))
                        # 2026-10-27：复盘结果打包 + 上传 COS（PC 的复盘表格手机端也能看）
                        #   手机「工作台 → 📝 复盘 → ☁ 拉取最新」读 data/stats/review_latest.json
                        #   4 类子项各跑一遍 _review_tools（pick/signal/holdings/fedhike，约 3 分钟），
                        #   云端未配置时只生成不上传（_review_bundle 内部已判，不会 sys.exit）
                        try:
                            from review import review_bundle as _rb 
                            _rb_doc = _rb.build(list(_rb.DEFAULT_KEYS))
                            _rb_items = _rb_doc.get("items") or {}
                            _rb_ok = sum(1 for _v in _rb_items.values() if _v.get("ok"))
                            if dry:
                                log("复盘包已生成（dry，不上传）：%d/%d 类 → data/stats/review_latest.json"
                                    % (_rb_ok, len(_rb_items)))
                            elif _rb.upload():
                                log("✓ 复盘包已上传 COS：%d/%d 类（手机端「📝 复盘 → ☁ 拉取最新」）"
                                    % (_rb_ok, len(_rb_items)))
                            else:
                                log("复盘包上传跳过（云端未配置/失败，不影响其它推送）：已留本地 data/stats/review_latest.json")
                        except Exception as _e3:  # noqa: BLE001
                            log("复盘包生成失败（不阻塞）：%s %s" % (type(_e3).__name__, _e3))
                        # 2026-10-27：高股息周期股埋伏（跑 DAG usecase=dividend_watch → 上传 COS）
                        #   手机「📊 量化选股 → 股息」页「☁ 拉取」读它（CloudSyncManager.downloadDividend）
                        try:
                            from dividend import dividend_watch as _dw 
                            _dwout = _dw.run_daily(upload_file=not dry, log=log)
                            _dwn = len((_dwout.get("res") or {}).get("rows") or [])
                            log("✓ 高股息扫描完成 %d 只（via %s%s）"
                                % (_dwn, _dwout.get("via"),
                                   "，已上传 COS" if _dwout.get("uploaded") else "，上传跳过"))
                        except Exception as _e4:  # noqa: BLE001
                            log("高股息扫描失败（不阻塞）：%s %s" % (type(_e4).__name__, _e4))
                        # 2026-11-09 用户需求：① 高息精选跟踪（run_daily 内已做）+ ② 雷达 TOP10 每日快照
                        try:
                            from screen import ambush_rank as _ar 
                            _ar.record_history(log=log)
                            # 2026-12-05：先重算雷达 TOP10 落盘并上传，用户无需手动刷新
                            _ar.main(["--save", "--upload"])
                        except Exception as _e4:  # noqa: BLE001
                            log("雷达快照失败（不阻塞）：%s %s" % (type(_e4).__name__, _e4))
                        # ③ 重生成工作台统计（APK 统计页读 COS 的 workbench_stats.json）
                        #    失败/慢不阻塞复盘推送，后台子进程方式跑。
                        # 2026-12-11 用户需求：收盘巡诊复盘（竞价龙头 / 股池埋伏 D+1~D+5）
                        #   + 行业/概念每日上涨规律，后台跑（共用一次 kline_store，约 1~2 分钟）。
                        try:
                            import subprocess as _sp2
                            _dflag = os.path.join(ROOT, "data", "records", "_daily_patrol_%s.done"
                                                  % datetime.date.today().strftime("%Y%m%d"))
                            if dry:
                                log("收盘巡诊/板块规律：dry 模式跳过")
                            elif os.path.isfile(_dflag):
                                log("今日收盘巡诊/板块规律已跑过，跳过")
                            else:
                                _sp2.Popen([_py_exe(), "-u", os.path.join(HERE, "review/daily_patrol.py")],
                                           creationflags=_NOWIN, cwd=HERE, stdout=_sp2.DEVNULL, stderr=_sp2.DEVNULL)
                                log("✓ 收盘巡诊/板块规律已后台启动（竞价+埋伏巡诊 + 行业/概念上涨统计）")
                        except Exception as _e4:  # noqa: BLE001
                            log("收盘巡诊/板块规律启动失败（不阻塞）：%s %s"
                                % (type(_e4).__name__, _e4))
                        if not dry:
                            try:
                                if launch_workbench_stats(log, tag="close"):
                                    log("✓ 工作台统计重生成已后台启动（含高息精选跟踪 + 雷达 TOP10 走势）")
                            except Exception as _e4:  # noqa: BLE001
                                log("工作台统计重生成启动失败（不阻塞）：%s %s" % (type(_e4).__name__, _e4))

                    else:
                        # 2026-09-24 修复：复盘推送失败加次数上限，避免非交易时段无限重试刷屏
                        _rev_retry_flag = os.path.join(
                            HERE, "records",
                            "_review_retry_%s.count" % datetime.date.today().strftime("%Y%m%d"))
                        _rc = 0
                        try:
                            with open(_rev_retry_flag, "r", encoding="utf-8") as _f:
                                _rc = int((_f.read() or "0").strip() or "0")
                        except (OSError, ValueError):
                            _rc = 0
                        _rc += 1
                        try:
                            with open(_rev_retry_flag, "w", encoding="utf-8") as _f:
                                _f.write(str(_rc))
                        except OSError:
                            pass
                        if _rc >= 5:
                            if not dry:
                                try:
                                    os.makedirs(os.path.dirname(_rev_flag), exist_ok=True)
                                    with open(_rev_flag, "w", encoding="utf-8") as _rf:
                                        _rf.write("retry-giveup " + datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
                                except OSError:
                                    pass
                            rhythm_mark_flag("rev")
                            log("15:20 复盘连续 %d 次推送失败，今日放弃（置位防重发）" % _rc)
                        else:
                            log("15:20 复盘推送失败，2 分钟后重试（%d/5，不置位 rev）" % _rc)
                            _interruptible_sleep(120, stop_check)
                except Exception as e:  # noqa: BLE001
                    log("15:20 复盘失败：%s（2 分钟后重试）" % e)
                    _interruptible_sleep(120, stop_check)
                continue
            # 15:25：K线本地库增量更新（2026-09-19 用户需求「加进守护收盘后例行」）
            #   把当日K线补进 data/kline_store.json —— 它是 ETF 段/巡诊的兜底数据源，
            #   必须新鲜；独立标记 kls（与 15:00 尾盘拉取 tail 分开），晚 25 分钟更稳妥
            #   （收盘后行情源几分钟才写入当日K线，15:00 立刻拉常拿不到）。
            if rhythm_need_flag("kls"):
                if hm < 15 * 60 + 25:
                    _sleep_until(_today_at(15, 25), stop_check)
                    continue
                # 2026-12-14：加 --force —— 盘中快照/QMT 同步会把「当日未收盘」的 K 线写进库
                # （实测 7 只 amount=None 的 12-14 根），收盘后必须强制重拉真实日 K 覆盖。
                if _run_script(PREP_DOWNLOAD, log=log, stop_check=stop_check, extra=["--force"]):
                    rhythm_mark_flag("kls")
                    log("✓ K线库增量更新完成（收盘后 15:25 强制覆盖，兜底数据源已新鲜）")
                    try:
                        _kline_coverage_note(log)
                    except Exception:  # noqa: BLE001
                        pass
                elif _inproc_update_kline(log):
                    # 2026-12-14：子进程被拦截(exit=5)时改进程内跑，避免收盘补 K 线静默失败
                    rhythm_mark_flag("kls")
                    log("✓ K线库增量更新完成（进程内兜底，收盘后 15:25）")
                    try:
                        _kline_coverage_note(log)
                    except Exception:  # noqa: BLE001
                        pass
                else:
                    log("K线库增量更新失败，5 分钟后重试")
                    _interruptible_sleep(300, stop_check)
                continue

            # 2026-12-25：15:26 四周期选股刷新（工作台选股/巡诊/任务管理选股结果数据源
            # data/quad_refresh/<today>.json）。K线库 15:25 更新后再跑，当日文件不再缺失。
            if rhythm_need_flag("quad"):
                if hm < 15 * 60 + 26:
                    _sleep_until(_today_at(15, 26), stop_check)
                    continue
                if run_quad_refresh(log=log, stop_check=stop_check):
                    rhythm_mark_flag("quad")
                    log("✓ 四周期选股刷新完成（短线/中线/长线/基金）")
                    DH.backoff_clear("publish.quad")
                else:
                    _n_try = DH.backoff_fail("publish.quad")
                    log("四周期选股刷新失败（第 %d 次），%.0f 秒后重试" % (
                        _n_try, min(900, 60 * (2 ** (_n_try - 1)))))
                    _interruptible_sleep(min(900, 60 * (2 ** (_n_try - 1))), stop_check)
                continue

            # 15:30：月度池刷新（每月首个守护日；幂等，用户 2026-09-16 需求）
            if rhythm_need_flag("pool"):
                if hm < 15 * 60 + 30:
                    _sleep_until(_today_at(15, 30), stop_check)
                    continue
                if _monthly_pool_refresh(dry, log):
                    rhythm_mark_flag("pool")
                    DH.backoff_clear("publish.pool")
                else:
                    # 2026-12-16：原来失败既不置标记也不 sleep → 主循环下一轮立刻重试
                    # = 原地死循环（跟 tail 同款病灶）。改为统一退避。
                    _n_try = DH.backoff_fail("publish.pool")
                    log("月度池刷新失败（第 %d 次），%.0f 秒后重试" % (
                        _n_try, min(900, 60 * (2 ** (_n_try - 1)))))
                    _interruptible_sleep(min(900, 60 * (2 ** (_n_try - 1))), stop_check)
                continue
            # 2026-12-15：15:32 抓东财涨停池 → 秒板零炸板真龙头候选 → 写竞价龙头产物 → 上传。
            # 进程内 import 调用（subprocess 在本环境 exit=5）。用户口径：一个领涨板块只取1~2个。
            if rhythm_need_flag("dragon"):
                if hm < 15 * 60 + 32:
                    _sleep_until(_today_at(15, 32), stop_check)
                    continue
                try:
                    from leader import limitup_dragon as _ld
                    _qd, _pool = _ld.fetch_pool("")
                    _leaders = _ld.detect(_pool)
                    _ds = (str(_qd)[:4] + "-" + str(_qd)[4:6] + "-" + str(_qd)[6:8]) if len(str(_qd)) == 8 else str(_qd)
                    _ld.write_back(_ds, _leaders)
                    log("✓ 涨停池真龙头：涨停 %d 只 → 秒板零炸板 %d 只 → 竞价龙头产物" % (len(_pool), len(_leaders)))
                    if not dry:
                        try:
                            upload_auction_leaders(force=True)
                            log("✓ 秒板真龙头已上传（APK 下载→竞价龙头可回看）")
                        except Exception as _eu:                  # noqa: BLE001
                            log("秒板真龙头上传失败(不阻塞)：%s" % _eu)
                except Exception as _ed:                          # noqa: BLE001
                    log("涨停池真龙头失败(不阻塞)：%s %s" % (type(_ed).__name__, _ed))
                rhythm_mark_flag("dragon")
                continue
            # 2026-12-26：15:35 做T巡诊回测（为什么做T决策会错 + 配对口径修正前后对照）
            #   等 15:25 K线库更新后再跑；结果写 data/stats_archive/t_patrol_bt.json。
            if rhythm_need_flag("tpatrol"):
                if hm < 15 * 60 + 35:
                    _sleep_until(_today_at(15, 35), stop_check)
                    continue
                if dry:
                    log("做T巡诊回测：dry 模式跳过")
                    rhythm_mark_flag("tpatrol")
                else:
                    try:
                        from bt import t_patrol_bt as _tpb
                        _tpo = _tpb.run(quiet=True)
                        rhythm_mark_flag("tpatrol")
                        DH.backoff_clear("publish.tpatrol")
                        log("✓ 做T巡诊回测完成 n=%d（配对修正增益 %+.2f 元）"
                            % (int(_tpo.get("n") or 0), float(_tpo.get("pairing_delta") or 0)))
                    except Exception as _et:  # noqa: BLE001
                        _n_try = DH.backoff_fail("publish.tpatrol")
                        log("做T巡诊回测失败（第 %d 次），%.0f 秒后重试：%s" % (
                            _n_try, min(900, 60 * (2 ** (_n_try - 1))), _et))
                        _interruptible_sleep(min(900, 60 * (2 ** (_n_try - 1))), stop_check)
                continue
            # 当日流程完毕 → 非交易时间每小时宏观哨兵，直到次日 08:00 盘前情报
            # （2026-09-17 用户需求：大宏观事件先分析再选股并推送，1h 间隔）
            _offhour_watch_until(next_weekday_at(now, 8, 0), dry, log, stop_check)
            continue
        nxt = _next_slot_at(now)
        if nxt:
            if now.hour < 8:
                # 早间空档（00:00→08:00）也是非交易时间：每小时宏观哨兵
                _offhour_watch_until(nxt, dry, log, stop_check)
                continue
            log("[%s] 空档 → 下一动作 %s" % (
                now.strftime("%H:%M:%S"), nxt.strftime("%m-%d %H:%M")))
            _sleep_until(nxt, stop_check)
        else:
            _interruptible_sleep(60, stop_check)
    log("🛑 守护已停止")


def main():
    ap = argparse.ArgumentParser(description="PC 候选清单发布（选股→通知→COS）")
    ap.add_argument("--once", action="store_true", help="执行一次")
    ap.add_argument("--daemon", action="store_true", help="盘段守护 v4（固定时刻表，见 daemon_serve 注释）")
    # 2026-11-07：与 APK AutoPickRhythm 默认 10min + daemon 时刻表注释对齐。
    ap.add_argument("--interval", type=int, default=600,
                    help="盘中轮间隔秒（v4 默认 600=10 分钟，与 APK 一致；首轮在段首立即选股）")
    ap.add_argument("--dry", action="store_true", help="不通知不上传（调试）")
    ap.add_argument("--key", default=None, help="COS candidates_key，默认 stockanalysis/quant/candidates.json")
    ap.add_argument("--timed", action="store_true",
                    help="定时推送模式（**已默认开启**，保留仅为兼容旧调用）")
    ap.add_argument("--no-push", action="store_true",
                    help="只选股+上传 COS，**不推送通知**（2026-09-21 新增）")
    ap.add_argument("--no-pos", action="store_true",
                    help="推送不含实仓段（默认随整轮消息内嵌，有变化才展开详情）")
    ap.add_argument("--no-ctx", action="store_true", help="跳过市场上下文/共振/实仓（纯形态快速选股）")
    ap.add_argument("--no-prep", action="store_true",
                    help="关闭盘段首刷/预热/尾盘(下载+XML DAG 选股)，只做固定轮次选股")
    args = ap.parse_args()
    if args.daemon:
        print("盘段守护 v4：08:00 盘前情报 → 09:00 预热/亚太情报 → 09:20 盘前速览 → "
              "09:30 起每10分选股 → 11:31 午间总结 → 13:00 起每10分 → 15:00 尾盘 → "
              "15:10 收盘总结 → 15:20 表格化复盘 → 15:35 做T巡诊回测")
        daemon_serve(prep=not args.no_prep, interval=args.interval,
                     dry=args.dry, use_ctx=not args.no_ctx)
        return 0
    # ★ 2026-09-21 用户确认：`--once` **默认带推送**（原先必须显式加 --timed，
    #   导致「跑了选股却什么都没发」的踩坑）。要只选股不发通知用 `--no-push`。
    timed = not args.no_push
    if args.timed and args.no_push:
        print("⚠ --timed 与 --no-push 同时给出：以 --no-push 为准（不推送）")
        timed = False
    return run_once(dry=args.dry, candidates_key=args.key, timed_push=timed,
                    use_ctx=not args.no_ctx, pos_advice=not args.no_pos,
                    force_push=args.once and timed)


if __name__ == "__main__":
    sys.exit(main())
