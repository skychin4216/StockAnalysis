# -*- coding: utf-8 -*-
"""持仓 + 板块资金流联合监控守护（2026-09-17 用户需求）。

设计口径：
  - 持仓清单 = data/holdings.json（用户维护，每只票带阈值表）
  - 板块资金流 = 复用 _sector_fundflow.fetch_board_flow()
  - 节奏 = 1 小时一次（与 _market_scan 对齐）
  - 触发即推 1 条；非触发静默
  - 推送去重：
      · 持仓阈值：同一 (code, dim, op, val) 24h 内只推 1 次
      · 板块阈值：同一 (board, 方向)  4h  内只推 1 次（板块切换节奏快，回推即噪音）

监控维度：
  A. 持仓阈值（PB / 价格 / ROE / 营收% / 净利% / 分红率 / MACD / 行业景气）
  B. 板块资金流（单板块净流入/流出阈值 + 持仓票板块联动）
  C. 主力进离场（_main_force 建仓/拉升/洗盘/出货）+ 机构参与（国家队/社保）
     → 反T/持有提示（2026-09-23 用户需求，kline_store + 本地 JSON，零网络）

用法：
  python smalltools/daemon/holdings_flow_daemon.py --once             # 跑一次
  python smalltools/daemon/holdings_flow_daemon.py --daemon           # 守护模式（默认 3600s）
  python smalltools/daemon/holdings_flow_daemon.py --daemon --interval 1800  # 自定义间隔

依赖：
  · sector_fundflow.py（板块资金流）    smalltools 内已有
  · push_channel.py（微信推送统一入口）   smalltools 内已有
  · kline_store.py（K 线 MACD 计算）    smalltools 内已有
"""
import argparse
import datetime
import json
import os
import sys
import time

import requests

# 2026-12-02：搬到 daemon/ 后 records 仍落 smalltools 根，数据/资产仍按仓库根。
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from util import bootstrap as _bootstrap # noqa: E402
_bootstrap.ensure_path()  # 2026-12-02：QMT 子目录迁入 qmt/ 后仍需裸名可解析
HERE = _TOOLS
ROOT = _ROOT
sys.path.insert(0, HERE)

from sector import sector_fundflow as sff # noqa: E402
from push import push_channel # noqa: E402

# 2026-12-16：Windows 下不给 CREATE_NO_WINDOW 会给子进程开控制台窗口 →
# GUI 里表现为「黑色 cmd 框一闪即逝」。守护内所有派生进程统一隐藏窗口。
_NOWIN = (getattr(__import__("subprocess"), "CREATE_NO_WINDOW", 0x08000000)
          if os.name == "nt" else 0)   # 免依赖 import 顺序

# 数据资产
HOLDINGS_JSON = os.path.join(ROOT, "data", "holdings.json")
STATE_FILE = os.path.join(HERE, "records", "_holdings_flow_state.json")
LAST_REPORT = os.path.join(HERE, "records", "_holdings_flow_last.json")
EVENT_LIBRARY = os.path.normpath(os.path.join(
    ROOT, "app", "src", "main", "assets", "macro_events", "event_library.json"))
# 国家队/社保历史（本地 JSON，零网络）：snap[code].{natState,ssState,ssNames,flowLabel}
NAT_FLOW_JSON = os.path.normpath(os.path.join(
    ROOT, "app", "src", "main", "assets", "data", "national_flow_hist.json"))

# 默认阈值
DEFAULT_INTERVAL = 300               # 守护间隔（2026-12-17 由 1h→5min：QMT _export_positions 60s 节流，5min 足够兜底同步持仓）
SECTOR_INFLOW_YI = 10.0              # 单板块主力净流入 ≥10 亿 → 推（避免噪音）
SECTOR_OUTFLOW_YI = -10.0            # 单板块主力净流出 ≤-10 亿 → 推
SECTOR_DELTA_YI = 5.0                # 环比变化 ≥5 亿 → 推
SECTOR_HOLD_LINK_YI = 1.0            # 持仓所在板块异动阈值（更敏感，因只对持仓板块触发，无噪音）
SECTOR_TOP_N = 5                     # 推送 TOP N（按净流入/流出排序）


def in_trading_time(now=None):
    """是否在 A 股交易时段（09:30-11:30 / 13:00-15:00）。"""
    import datetime
    now = now or datetime.datetime.now()
    if now.weekday() >= 5:  # 周六/日
        return False
    t = now.time()
    if datetime.time(9, 30) <= t <= datetime.time(11, 30):
        return True
    if datetime.time(13, 0) <= t <= datetime.time(15, 0):
        return True
    return False
HOLDING_DEDUP_HOURS = 24             # 持仓阈值去重窗口（24h）
SECTOR_DEDUP_HOURS = 4               # 板块阈值去重窗口（4h）

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
      "Referer": "https://quote.eastmoney.com/"}
PX = {"http": None, "https": None}


# ── 持仓清单加载 ─────────────────────────────────────────────────────
def load_holdings():
    """读 data/holdings.json，**只保留 qty>0 的真实持仓**。失败返回 []。

    2026-09-25 踩坑：文件里存在 qty=0 的**僵尸条目**（隆平高科/海南橡胶，
    09-16 记的观察名单，数量一直没填），却被当成持仓参与板块资金流监控与推送
    → 用户看到「持仓、板块监控里有隆平高科」。故一律按 qty>0 过滤。
    """
    if not os.path.isfile(HOLDINGS_JSON):
        return []
    try:
        with open(HOLDINGS_JSON, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        print("读取持仓清单失败:", type(e).__name__, e)
        return []
    if not isinstance(data, list):
        return []
    out, dropped = [], []
    for h in data:
        if not isinstance(h, dict):
            continue
        qty = h.get("qty") if h.get("qty") is not None else h.get("quantity")
        try:
            qty = float(qty or 0)
        except (TypeError, ValueError):
            qty = 0.0
        if qty > 0:
            out.append(h)
        else:
            dropped.append("%s(%s)" % (h.get("name") or "?", h.get("code") or "?"))
    if dropped:
        print("⚠️ 持仓清单跳过 %d 个 qty=0 的僵尸条目: %s" % (len(dropped), "、".join(dropped)))
    # 2026-10-07：按 code 去重（_holdings.json 偶发同票重复，如 600188 兖矿出现两次
    # → 持仓/板块监控推送重复两遍）。保留 qty 较大的条目。
    seen = {}
    deduped = []
    for h in out:
        code = h.get("code") or h.get("stock_code")
        if not code:
            deduped.append(h)
            continue
        if code in seen:
            prev = seen[code]
            try:
                q_new = float(h.get("qty") or h.get("quantity") or 0)
                q_old = float(prev.get("qty") or prev.get("quantity") or 0)
            except (TypeError, ValueError):
                q_new = q_old = 0.0
            if q_new > q_old:
                deduped[deduped.index(prev)] = h
                seen[code] = h
            continue
        seen[code] = h
        deduped.append(h)
    if len(deduped) < len(out):
        print("⚠️ 持仓清单按 code 去重：合并 %d 条重复（%d → %d）" % (len(out) - len(deduped), len(out), len(deduped)))
    return deduped


# ── 状态文件（推送去重） ─────────────────────────────────────────────
def _read_state():
    if not os.path.isfile(STATE_FILE):
        return {"holdings": {}, "sectors": {}}
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            d = json.load(f)
        d.setdefault("holdings", {})
        d.setdefault("sectors", {})
        return d
    except (OSError, ValueError):
        return {"holdings": {}, "sectors": {}}


def _write_state(d):
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
    os.replace(tmp, STATE_FILE)


def _dedup_ok(state_dict, key, window_hours):
    """state_dict[key] 距今 < window_hours 小时 → 已推送过，跳过；否则返回 True（可推）。"""
    if key in state_dict:
        try:
            last = datetime.datetime.strptime(state_dict[key], "%Y-%m-%d %H:%M:%S")
        except (ValueError, TypeError):
            return True
        age = datetime.datetime.now() - last
        if age.total_seconds() < window_hours * 3600:
            return False
    return True


def _mark_pushed(state_dict, key):
    state_dict[key] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ── 推送时间窗（2026-11-15 用户口径）──────────────────────────────────
# 持仓/板块监控：每天仅「早盘 09:30 前」「午盘 13:00 前」各推一次；13:00 后当天不再推。
# 与原来的「每 1h 循环 + 24h/4h 去重」叠加：窗口内只放行 1 次，信号被节流时保留下个窗口再发。
PUSH_WINDOW_FILE = os.path.join(HERE, "records", "_holdings_flow_pushwin.json")


def _window_key(now=None):
    """当前推送窗口键：'YYYY-MM-DD:am'（<09:30）/ 'YYYY-MM-DD:pm'（09:30~13:00）；
    13:00 之后或周末返回 None（不放行）。"""
    now = now or datetime.datetime.now()
    if now.weekday() >= 5:      # 周六/日
        return None
    hm = now.hour * 60 + now.minute
    if hm < 9 * 60 + 30:
        win = "am"
    elif hm < 13 * 60:
        win = "pm"
    else:
        return None             # 13:00 之后当天不再推
    return now.strftime("%Y-%m-%d") + ":" + win


def _window_push_ok(now=None):
    """本窗口是否还没推过（True=可推）。只读判定，真正推成功后调 _mark_window_pushed。"""
    key = _window_key(now)
    if not key:
        return False
    try:
        if os.path.isfile(PUSH_WINDOW_FILE):
            with open(PUSH_WINDOW_FILE, encoding="utf-8") as f:
                d = json.load(f) or {}
            if d.get("last_key") == key:
                return False
    except Exception:
        return True             # 状态读取异常时宁可放行，避免彻底静默
    return True


def _mark_window_pushed(now=None):
    """推送成功后记录本窗口已推（避免同窗口重复推）。"""
    key = _window_key(now)
    if not key:
        return
    try:
        os.makedirs(os.path.dirname(PUSH_WINDOW_FILE), exist_ok=True)
        with open(PUSH_WINDOW_FILE, "w", encoding="utf-8") as f:
            json.dump({"last_key": key,
                       "at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")}, f)
    except Exception:
        pass


# ── 持仓维度：实时行情（PB/PE） ──────────────────────────────────────
def _tencent_one(code6):
    """拉 1 只票的腾讯实时字段。返回 {price, pct, pe_rate, pb_rate} 或 {}。

    腾讯 q= 需带 sh/sz 前缀（沪市 sh+6位、深市 sz+6位），自动按 code 首位判定。
    字段位置（split("~") 后）：f3=现价, f32=涨跌%, f39=PE, f46=PB。
    """
    if not code6 or not code6.isdigit() or len(code6) != 6:
        return {}
    prefix = "sh" if code6.startswith("6") else "sz"
    full = prefix + code6
    try:
        r = requests.get("https://qt.gtimg.cn/q=" + full,
                         timeout=8, headers=UA, proxies=PX)
        r.encoding = "gbk"
    except Exception:
        return {}
    txt = r.text.strip()
    if "=" not in txt or '""' in txt:
        return {}
    try:
        f = txt.split('="', 1)[1].rstrip('"').split("~")
        if len(f) < 47:
            return {}
        return {
            "name": f[1],
            "price": float(f[3] or 0),
            "pct": float(f[32] or 0),
            "pe_rate": float(f[39] or 0) or None,
            "pb_rate": float(f[46] or 0) or None,
            # 2026-12-19 ETF：f78=IOPV, f77=折溢价率%
            "iopv": float(f[78] or 0) if len(f) > 78 else 0.0,
            "premium_pct": float(f[77] or 0) if len(f) > 77 else 0.0,
        }
    except (ValueError, IndexError):
        return {}


# ── 持仓维度：业绩（ROE/营收%/净利%）────────────────────────────────
def _em_perf_map(codes):
    """{code6: {ystz, sjltz, roe}}。复用 _board_peg_report.em_perf_map。"""
    try:
        from market import board_peg_report as bpr 
        perf = bpr.em_perf_map(codes, log=lambda m: print("  [perf]", m)) or {}
    except Exception as e:
        print("em_perf_map 拉取失败:", type(e).__name__, e)
        return {}
    return perf


# ── 持仓维度：MACD（基于 _kline_store） ───────────────────────────────
def _macd_of(secid):
    """拉日 K → 算 MACD 柱值（hist = DIF - DEA × 2）。
    修既有**双重 bug**（2026-09-23）：① 键格式 "1.600188" vs store "sh600188" 永远查不到；
    ② store 每票是 {name, snaps[]} 包装 dict，原代码当裸 list 迭代必 AttributeError。
    即 MACD 阈值维度自上线以来从未生效过。另走 _store() 缓存：每轮只解析一次。"""
    try:
        ent = _store().get(_store_key(secid)) or {}
        bars = (ent.get("snaps") or []) if isinstance(ent, dict) else (ent or [])
        if len(bars) < 26:
            return None
        closes = [float(b.get("close") or 0) for b in bars if b.get("close")]
        if len(closes) < 26:
            return None
        # EMA12 / EMA26 / DEA = EMA(DIF, 9)
        ema12 = closes[0]
        ema26 = closes[0]
        difs = []
        for c in closes:
            ema12 = ema12 * 11 / 13 + c * 2 / 13
            ema26 = ema26 * 25 / 27 + c * 2 / 27
            difs.append(ema12 - ema26)
        dea = difs[0]
        for d in difs:
            dea = dea * 8 / 10 + d * 2 / 10
        hist = (difs[-1] - dea) * 2
        return {"dif": difs[-1], "dea": dea, "hist": hist,
                "bull": hist > 0, "dead": hist < 0 and difs[-2] >= dea}
    except Exception as e:
        print("MACD 计算失败 %s: %s: %s" % (secid, type(e).__name__, e))
        return None


# ── 主力进离场 + 机构参与 → 反T提示（2026-09-23 用户需求 ①）──────────
_STORE_CACHE = {"ts": 0.0, "store": None}


def _store():
    """kline_store 全量（10 分钟模块缓存）。

    ⚠️ _kline_store.load_store() 无内部缓存，全量解析 ~208MB JSON；
    此前 _macd_of 每票调用一次 = 每轮 5 次全量解析（每轮多耗时数十秒）。
    统一走这里：每轮只解析 1 次。"""
    now = time.time()
    if _STORE_CACHE["store"] is None or now - _STORE_CACHE["ts"] > 600:
        from kline import kline_store as ks 
        # 2026-11-20：消毒入口（持仓监控算MACD/振幅，脏数据会误触发风险提示）
        _STORE_CACHE["store"] = ks.load_store_sanitized()[0]
        _STORE_CACHE["ts"] = now
    return _STORE_CACHE["store"]


def _store_key(key):
    """把 secid("1.600188")/裸码("600188") 归一到 kline_store 键格式("sh600188")。

    ⚠️ 既有 bug 修复（2026-09-23）：_macd_of 一直用 "1."+code 查 store，
    而 store 键是 sh/sz 前缀（实测 688 键全部如此）→ MACD 阈值维度
    自上线以来从未命中过。统一走这里归一。
    """
    if not key:
        return ""
    st = _store()
    k = str(key)
    if k in st:
        return k
    code6 = k.split(".")[-1] if "." in k else k
    if code6 in st:
        return code6
    prefix = "sh" if code6.startswith(("6", "9", "5")) else "sz"
    full = prefix + code6
    return full if full in st else ""


def _snaps_of(secid, n=120):
    """某票最近 n 根日 K。store 每票 = {name, snaps[], src} 包装 dict（非裸 list）。
    不在 688 池时返回 [] 并打日志（静默跳过会误以为没信号）。"""
    k = _store_key(secid)
    ent = _store().get(k) or {}
    bars = (ent.get("snaps") or []) if isinstance(ent, dict) else (ent or [])
    if not bars:
        print("  [主力] %s 不在 kline_store 池中，主力阶段跳过（扩池: python cybc_pool.py --history）" % secid)
    return bars[-n:]


def _check_mainforce(h, state, force_push=False):
    """主力生命周期（_main_force.detect）+ 机构参与（国家队/社保）→ 反T/持有提示。

    反T口径：
      · DUMP(出货 conf≥0.65)      → 🔻 反T先卖（逢高减、回落接回）
      · PULL 且 5日涨幅>15%（过热）→ 🟠 反T兑现部分
      · WASH(洗盘：缩量不破MA20)   → 🟡 反T窗口：低吸高抛
      · BUILD(建仓)               → 🟢 持有待涨
      · 社保=流入                 → 🟢 中期底仓可持有（反T只动部分，7 天去重）
      · 国家队/社保=退出          → 🟠 机构撤离，反T不留仓
    返回 (msgs, marks)，走持仓去重（HOLDING_DEDUP_HOURS）。
    """
    code = h.get("code") or ""
    if not code:
        return [], []
    name = h.get("name") or code
    secid = h.get("secid") or ("1." + code)
    msgs, marks = [], []

    # ① 主力生命周期（kline_store 本地数据，零网络）
    try:
        from signals import main_force as mf 
        snaps = _snaps_of(secid)
        if snaps and len(snaps) >= 25:
            r = mf.detect(snaps)
            stage = r.get("stage") or "NONE"
            conf = r.get("conf") or 0.0
            cn = {"BUILD": "建仓", "PULL": "拉升", "WASH": "洗盘",
                  "DUMP": "出货"}.get(stage, stage)
            tip = None
            emoji = "🎯"
            if stage == "DUMP" and conf >= 0.65:
                tip, emoji = "反T先卖（逢高减、回落接回）", "🔻"
            elif stage == "PULL" and (r.get("chg5") or 0) > 15:
                tip, emoji = "拉升过热，反T兑现部分", "🟠"
            elif stage == "WASH":
                tip, emoji = "反T窗口：低吸高抛", "🟡"
            elif stage == "BUILD":
                tip, emoji = "建仓迹象，持有待涨", "🟢"
            if tip:
                key = "holding:%s:mainforce:%s" % (code, stage)
                if force_push or _dedup_ok(state["holdings"], key, HOLDING_DEDUP_HOURS):
                    msgs.append("%s %s(%s) 主力%s(conf%.2f · %s) → %s" % (
                        emoji, name, code, cn, conf,
                        " / ".join((r.get("reasons") or [])[:2]), tip))
                    marks.append(key)
    except Exception as e:  # noqa: BLE001
        print("主力阶段判定失败 %s: %s: %s" % (code, type(e).__name__, e))

    # ② 机构参与（本地 JSON，零网络）
    try:
        if os.path.isfile(NAT_FLOW_JSON):
            with open(NAT_FLOW_JSON, encoding="utf-8") as f:
                snap = (json.load(f).get("snap") or {})
            e = snap.get(code) or {}
            ss, nat = e.get("ssState") or "", e.get("natState") or ""
            if ss == "流入":
                # 机构行为低频 → 7 天去重，不刷屏
                key = "holding:%s:inst:ssin" % code
                if force_push or _dedup_ok(state["holdings"], key, HOLDING_DEDUP_HOURS * 7):
                    msgs.append("🟢 %s(%s) 社保在加仓（%s）→ 中期底仓可持有，反T只动部分" % (
                        name, code, (e.get("ssNames") or "")[:24]))
                    marks.append(key)
            elif "退出" in (nat + ss) or "减持" in (nat + ss):
                key = "holding:%s:inst:out" % code
                if force_push or _dedup_ok(state["holdings"], key, HOLDING_DEDUP_HOURS):
                    msgs.append("🟠 %s(%s) 机构最新期减持/退出（%s）→ 反T不留仓" % (
                        name, code, (e.get("flowLabel") or "")[:32]))
                    marks.append(key)
    except Exception as e:  # noqa: BLE001
        print("机构参与判定失败 %s: %s: %s" % (code, type(e).__name__, e))
    return msgs, marks


# ── 加息周期阶段判定（2026-09-17 用户需求 ③）──────────────────────
def _fed_hike_phase(today=None):
    """读事件库，判定当前是否处于美联储加息周期及所处阶段。

    实证依据（learned_history.fed_rate_hike / docs/美联储加息对A股影响.md）：
      T+5 内   落地期（利空提前定价，勿恐慌）
      T+10~60  杀估值期（高 PE / 亏损票跌幅最深 → 高估值持仓要提示）
      T+60+    周期中段（冲击递减）
    首加息日取 instance.first_hike（无则回退 start）。
    返回 None（无活跃加息实例）或 {first_hike, days, phase}。
    """
    today = today or datetime.date.today()
    try:
        with open(EVENT_LIBRARY, encoding="utf-8") as f:
            lib = json.load(f)
    except (OSError, ValueError):
        return None
    for inst in lib.get("instances") or []:
        if inst.get("event") != "fed_rate_hike":
            continue
        try:
            s = datetime.date.fromisoformat(inst.get("start") or "")
            e = datetime.date.fromisoformat(inst.get("end") or "9999-12-31")
        except ValueError:
            continue
        if not (s <= today <= e):
            continue
        fh = inst.get("first_hike") or inst.get("start")
        try:
            fh_d = datetime.date.fromisoformat(fh)
        except (ValueError, TypeError):
            fh_d = s
        days = (today - fh_d).days
        if days < 0:
            phase = "加息预期期"
        elif days <= 10:
            phase = "落地期"
        elif days <= 60:
            phase = "杀估值期"
        else:
            phase = "周期中段"
        return {"first_hike": fh, "days": days, "phase": phase,
                "note": inst.get("note") or ""}
    return None


# ── 板块资金流（复用现成接口） ──────────────────────────────────────
def _board_flow():
    """全行业板块资金流。失败返回 {}。"""
    try:
        return sff.fetch_board_flow() or {}
    except Exception as e:
        print("板块资金流拉取失败:", type(e).__name__, e)
        return {}


# ── 持仓阈值触发检查 ────────────────────────────────────────────────
def _check_holding(h, quote, perf, macd, state, force_push=False):
    """单个持仓的阈值检查。返回 (messages: list[str], state_marks: list[tuple])。"""
    code = h.get("code") or ""
    name = h.get("name") or code
    msgs = []
    marks = []   # (state_key) 触发的去重 key
    try:
        from util.stock_filter import is_etf as _is_etf
        _etf = _is_etf(code)
    except Exception:  # noqa: BLE001
        _etf = False

    # 2026-12-19：ETF 专属估值告警（IOPV 溢价/折价），替代个股 PE/PB 口径
    if _etf and quote and float(quote.get("iopv") or 0) > 0:
        try:
            from market import index_valuation as _iv
            lvl, emsg = _iv.etf_premium_alert(name, code, quote.get("price"),
                                             quote.get("iopv"), quote.get("premium_pct"))
            if emsg:
                key = "holding:%s:ETF_PREMIUM:%s" % (code, lvl)
                if force_push or _dedup_ok(state["holdings"], key, HOLDING_DEDUP_HOURS):
                    msgs.append(emsg)
                    marks.append(key)
        except Exception:  # noqa: BLE001
            pass

    # 实时行情维度：PB / 价格（PE 暂未列入阈值，但保留扩展位）
    if quote:
        for t in (h.get("thresholds") or []):
            dim = t.get("dim")
            op = t.get("op")
            val = t.get("val")
            action = t.get("action") or ""
            reason = t.get("reason") or ""
            # PB / 价格（来自腾讯实时）
            if dim == "PB":
                cur = quote.get("pb_rate")
                if _etf or cur is None or cur <= 0:
                    continue
            elif dim == "价格":
                cur = quote.get("price")
                if not cur or cur <= 0:
                    continue
            else:
                continue
            ok = (op == "<" and cur < val) or (op == ">" and cur > val)
            if ok:
                key = "holding:%s:%s:%s:%s" % (code, dim, op, val)
                if force_push or _dedup_ok(state["holdings"], key, HOLDING_DEDUP_HOURS):
                    emoji = {"减仓": "🟠", "兑现": "🔴", "加仓候选": "🟢",
                             "持有": "🟡", "止损": "🔴", "减半仓": "🟠"}.get(action, "⚠️")
                    msgs.append("%s %s(%s) %s %.2f %s阈值 %.2f → %s（%s）" % (
                        emoji, name, code, dim, cur,
                        "跌破" if op == "<" else "涨破", val, action, reason))
                    marks.append(key)
    # 业绩维度：ROE / 营收% / 净利%
    if perf:
        for t in (h.get("thresholds") or []):
            dim = t.get("dim")
            op = t.get("op")
            val = t.get("val")
            action = t.get("action") or ""
            reason = t.get("reason") or ""
            if _etf:
                continue          # ETF 无个股 ROE/营收/净利口径
            cur = None
            unit = "%"
            if dim == "ROE":
                cur = perf.get("roe")
            elif dim == "营收%":
                cur = perf.get("ystz")
            elif dim == "净利%":
                cur = perf.get("sjltz")
            if cur is None:
                continue
            try:
                cur = float(cur)
            except (ValueError, TypeError):
                continue
            ok = (op == "<" and cur < val) or (op == ">" and cur > val)
            if ok:
                key = "holding:%s:%s:%s:%s" % (code, dim, op, val)
                if force_push or _dedup_ok(state["holdings"], key, HOLDING_DEDUP_HOURS):
                    emoji = {"减仓": "🟠", "加仓候选": "🟢", "持有": "🟡",
                             "止损": "🔴"}.get(action, "⚠️")
                    msgs.append("%s %s(%s) %s %.2f%s %s %.2f%s → %s（%s）" % (
                        emoji, name, code, dim, cur, unit,
                        "跌破" if op == "<" else "涨破", val, unit,
                        action, reason))
                    marks.append(key)
    # MACD 维度
    if macd and macd.get("hist") is not None:
        for t in (h.get("thresholds") or []):
            if t.get("dim") != "MACD":
                continue
            op = t.get("op")
            val = float(t.get("val") or 0)
            cur = macd["hist"]
            ok = (op == "<" and cur < val) or (op == ">" and cur > val)
            if ok:
                key = "holding:%s:MACD:%s:%s" % (code, op, val)
                if _dedup_ok(state["holdings"], key, HOLDING_DEDUP_HOURS):
                    cross = ""
                    if macd.get("dead"):
                        cross = " · 死叉"
                    msgs.append("🔴 %s(%s) MACD 柱 %.3f %s %.2f%s → 止损（技术破位）" % (
                        name, code, cur,
                        "跌破" if op == "<" else "涨破", val, cross))
                    marks.append(key)
    return msgs, marks


# ── 亏本持仓减仓决策（2026-10-07 用户需求）─────────────────────────
def _cur_for_dim(dim, quote, perf, macd):
    """把持仓阈值里的 dim 映射到当前实时值（与 _check_holding 同口径）。"""
    if dim == "价格":
        v = quote.get("price")
    elif dim == "PB":
        v = quote.get("pb_rate")
    elif dim == "ROE":
        v = perf.get("roe")
    elif dim == "营收%":
        v = perf.get("ystz")
    elif dim == "净利%":
        v = perf.get("sjltz")
    elif dim == "MACD":
        v = macd.get("hist") if isinstance(macd, dict) else None
    else:
        v = None
    try:
        return float(v) if v is not None else None
    except (ValueError, TypeError):
        return None


_RAW_QTY_CACHE = None
def _raw_qty_by_code():
    """同 code 在各账户的原始总持仓（load_holdings 按 code 去重后会丢账户分布，
    这里回读原始文件汇总，保证「保留/减仓多少股」用真实总数）。"""
    global _RAW_QTY_CACHE
    if _RAW_QTY_CACHE is not None:
        return _RAW_QTY_CACHE
    d = {}
    try:
        with open(HOLDINGS_JSON, encoding="utf-8") as f:
            arr = json.load(f)
        for h in arr:
            if not isinstance(h, dict):
                continue
            c = h.get("code")
            q = int(h.get("qty") or 0)
            if c:
                d[c] = d.get(c, 0) + q
    except Exception:
        d = {}
    _RAW_QTY_CACHE = d
    return d


# ── 机构增持披露时效（2026-10-07 ② 机构时效提示）────────────────────
def _is_inst(name):
    """粗略判定十大流通股东是否为「机构」（社保/养老/公募/险资/国家队/北向等）。
    排除「香港中央结算(代理人)」（H股登记处，非北向）与产业母公司。"""
    nm = name or ""
    if "代理人" in nm:
        return False
    for k in ("社保", "养老", "基金", "保险", "汇金", "证金", "国家", "北向",
             "香港中央结算有限公司", "高盛", "瑞银", "QFII", "瑞众"):
        if k in nm:
            return True
    return False


_INST_CACHE = None
def _inst_recency(code):
    """返回该票最新「机构增持」披露距今天数提示；无机构数据返回 None。"""
    global _INST_CACHE
    if _INST_CACHE is None:
        import glob
        _INST_CACHE = {}
        try:
            fs = sorted(glob.glob(os.path.join(
                ROOT, "data", "_inst_buy_recent_*.json")))
            if fs:
                d = json.load(open(fs[-1], encoding="utf-8"))
                for c, items in (d if isinstance(d, dict) else {}).items():
                    latest = None
                    for it in (items or []):
                        if _is_inst(it.get("HOLDER_NAME") or ""):
                            nd = it.get("NOTICE_DATE") or ""
                            if nd and (latest is None or nd > latest):
                                latest = nd
                    if latest:
                        _INST_CACHE[c] = latest
        except Exception:
            _INST_CACHE = {}
    latest = _INST_CACHE.get(code)
    if not latest:
        return None
    try:
        from datetime import date
        days = (date.today() - date.fromisoformat(latest[:10])).days
    except Exception:
        return None
    if days > 35:
        return "机构增持披露%d天前⚠时效偏低" % days
    return "机构增持披露%d天前(时效OK)" % days


def _t_dir_overlay(price, lo, hi):
    """做T方向叠加层（2026-10-07 ③）：复用 _t_range 预测区间，
    据现价在区间的位置给方向——偏下沿宜低吸(正T)，偏上沿宜高抛(反T)。"""
    if not (lo and hi and price):
        return ""
    if price <= lo * 1.02:
        return "偏下沿→宜低吸(正T先买后卖)"
    if price >= hi * 0.98:
        return "偏上沿→宜高抛(反T先卖后买)"
    return "区间中段→等突破再动"


def _check_trim_advice(h, quote, perf, macd, state, force_push=False):
    """亏本持仓减仓决策。

    对**浮亏**持仓，综合 浮亏幅度 / 主力相位(_main_force) / 做T振幅(_t_range) /
    基本面(PE/红利path) / 加息杀估值闸 / 用户预设阈值，
    给出「是否减仓 / 保留多少股 / 为何保留 / 是否做T用」的定性结论。
    非浮亏不产出。返回 (msgs, marks)。
    """
    code = h.get("code") or ""
    name = h.get("name") or code
    avg = float(h.get("avg") or 0)
    qty = int(h.get("qty") or 0)
    if not quote or not quote.get("price") or avg <= 0 or qty <= 0:
        return [], []
    price = float(quote["price"])
    pnl = (price - avg) / avg * 100.0
    if pnl >= -0.5:
        return [], []   # 基本不亏不进减仓决策

    # ── 信号 ──
    snaps = _snaps_of(h.get("secid") or ("1." + code))
    mf_stage, mf_conf = "NONE", 0.0
    amp = pred_low = pred_high = None
    if snaps and len(snaps) >= 25:
        try:
            from signals import main_force as mf 
            r = mf.detect(snaps)
            mf_stage = r.get("stage", "NONE") or "NONE"
            mf_conf = float(r.get("conf", 0.0) or 0.0)
        except Exception:
            pass
        try:
            from t import t_range as tr 
            pr = tr.predict_range(snaps)
            if pr:
                amp = pr.get("amp_pct")
                pred_low = pr.get("pred_low")
                pred_high = pr.get("pred_high")
        except Exception:
            pass
    try:
        from util.stock_filter import is_etf as _is_etf
        _etf = _is_etf(code)
    except Exception:  # noqa: BLE001
        _etf = False
    # ETF/基金无个股 PE 口径（字段 0/缺失会被误判成亏损 → 减仓控风险）
    pe = None if _etf else quote.get("pe_rate")
    sjltz = perf.get("sjltz")
    path = (h.get("path") or "").strip()
    is_div = path in ("高股息", "高股息红利", "红利")
    cyclical = (h.get("sector") in ("煤炭", "小金属", "有色", "化工",
                                    "钢铁", "石油", "农药化肥")
                or is_div)
    fed = _fed_hike_phase()
    in_kill = bool(fed and fed.get("phase") == "杀估值期")

    # 用户预设止损/减仓阈值是否触发
    user_stop = False
    user_cut = False
    user_rule = ""
    for t in (h.get("thresholds") or []):
        act = t.get("action", "")
        if act not in ("止损", "减仓", "减半仓"):
            continue
        dim = t.get("dim"); op = t.get("op"); val = t.get("val")
        cur = _cur_for_dim(dim, quote, perf, macd)
        if cur is None:
            continue
        if (op == "<" and cur < val) or (op == ">" and cur > val):
            arrow = "跌破" if op == "<" else "涨破"
            user_rule = (user_rule + " · " if user_rule else "") + \
                "%s%s%.2f→%s" % (dim, arrow, val, act)
            if act == "止损":
                user_stop = True
            user_cut = True

    # ── 决策 ──
    pe_ok = (pe is not None and 0 < pe <= 25)
    profit_ok = (sjltz is not None and sjltz > 0)
    funda_ok = _etf or pe_ok or is_div or profit_ok or cyclical
    # 明确清仓：仅用户预设「止损」触发
    liq = user_stop
    # 强力减仓：主力出货 或 加息杀估值期高估值/亏损
    strong_reduce = (mf_stage == "DUMP" and mf_conf >= 0.65) or \
                    (in_kill and pe is not None and (pe <= 0 or pe > 50))
    # 加息杀估值期高估值/亏损 → 标注（并入强力减仓依据）
    if in_kill and pe is not None and (pe <= 0 or pe > 50):
        user_rule = (user_rule + " · " if user_rule else "") + "加息杀估值高估值"
    # 做T可行性以「日内振幅」为主判据（能否低吸高抛），主力量化相位仅作风险提示
    t_ok = (amp is not None and amp >= 2.5)
    t_caution = (mf_stage == "DUMP")  # 高位派发期做T慎接飞刀

    if liq:
        keep_ratio = 0.0
        decision = "止损(预设阈值触发)"
    elif strong_reduce:
        keep_ratio = 0.3
        decision = "减仓控风险(主力出货/加息杀估值)"
    elif user_cut:
        keep_ratio = 0.5
        decision = "减仓(预设阈值触发)"
    elif cyclical and mf_stage != "DUMP":
        keep_ratio = 0.6 if t_ok else 0.5
        decision = "减仓留做T底仓" if t_ok else "减仓(周期底仓·暂不做T)"
    elif funda_ok and t_ok:
        keep_ratio = 0.6
        decision = "减仓留做T底仓"
    elif funda_ok and not t_ok:
        keep_ratio = 0.8
        decision = "持有(收息/等基本面修复)"
    else:
        keep_ratio = 0.3
        decision = "减仓控风险(基本面弱)"

    qty_total = _raw_qty_by_code().get(code, qty)
    keep = int(round(qty_total * keep_ratio / 100.0) * 100)
    keep = max(0, min(keep, qty_total))
    cut = qty_total - keep

    # 为何保留
    why = []
    if is_div or cyclical:
        why.append("高股息/周期底仓")
    if pe_ok:
        why.append("估值合理PE%.0f" % pe)
    if profit_ok:
        why.append("盈利正增净利%+d%%" % int(sjltz))
    if not why:
        why.append("基本面偏弱")
    if t_ok:
        why.append("振幅%.1f%%够做T摊成本" % amp)
        if t_caution:
            why.append("⚠高位派发期做T慎接飞刀")
    else:
        why.append("振幅%.1f%%不足暂不做T" % amp if amp is not None else "无K线数据暂不做T")
    inst_note = _inst_recency(code)
    if inst_note:
        why.append(inst_note)
    why_txt = "；".join(why)
    if user_rule:
        why_txt += " · 预设:" + user_rule

    emoji = "🔻" if keep_ratio == 0 else ("🟠" if keep_ratio < 0.5 else "🟡")
    why_label = "清仓依据" if keep_ratio == 0 else "为何保留"
    lines = []
    _phase_txt = {"NONE": "相位未知", "WASH": "洗盘", "BUILD": "建仓",
                  "PULL": "主升", "DUMP": "派发"}.get(mf_stage, mf_stage)
    lines.append("%s %s(%s) 浮亏%.1f%% | 现价%.2f 成本%.2f | 主力%s(conf%.2f)"
                 % (emoji, name, code, pnl, price, avg, _phase_txt, mf_conf))
    if keep <= 0:
        lines.append("   ➤ 清仓（%s）" % decision)
    elif keep >= qty_total:
        lines.append("   ➤ 持有不动（%s）" % decision)
    else:
        lines.append("   ➤ 减 %d股（保留 %d股 / 共%d）· %s" % (cut, keep, qty_total, decision))
    lines.append("   %s：%s" % (why_label, why_txt))
    if t_ok and pred_low and pred_high:
        t_dir = _t_dir_overlay(price, pred_low, pred_high)
        lines.append("   留作做T：✅ 是（低吸≈%.2f / 高抛≈%.2f，%s）" % (pred_low, pred_high, t_dir))
    else:
        lines.append("   留作做T：❌ 否")
    msg = "\n".join(lines)

    key = "trim:%s" % code
    if force_push or _dedup_ok(state["holdings"], key, HOLDING_DEDUP_HOURS):
        return [msg], [key]
    return [], []


# ── 被套持仓解套分析（2026-10-10 用户需求，复用 _unwind）──────────────
def _check_unwind(h, quote, state, force_push=False):
    """被套持仓解套分析（跌不动了才设计）。返回 (msgs, marks)。

    复用 _unwind.analyze_snaps：下跌中→等待止跌(禁止补仓)；
    止跌→补仓解套 / 做T降成本解套两方案。去重 key 含 state，
    状态切换(等待止跌→可解套)才重推，避免刷屏。
    """
    # 2026-12-07 修复：模块名就是 unwind.unwind（内含 analyze_snaps），
    # 旧写法 `from unwind.unwind import unwind` 在目录重构后必抛 ImportError，
    # 导致解套节点从未生效。
    from unwind import unwind as uw
    code = h.get("code") or ""
    name = h.get("name") or code
    avg = float(h.get("avg") or 0)
    qty = int(h.get("qty") or 0)
    if not code or avg <= 0 or qty <= 0:
        return [], []
    price = (quote or {}).get("price")
    if not price or price <= 0:
        snaps0 = _snaps_of(h.get("secid") or ("1." + code))
        if snaps0:
            price = float(snaps0[-1].get("close") or 0)
    if not price or price <= 0:
        return [], []
    if price >= avg:
        return [], []   # 未套牢不分析
    # 2026-11-11：T+0 新仓 / 浅亏不推「解套·补仓·摊薄」（用户「刚买入就说怎么解套」）
    try:
        from screen import hold_age as HA 
        _ok, _gw, _age = HA.unwind_eligible(h, (price / avg - 1) * 100.0)
        if not _ok:
            return [], []
    except ImportError:
        pass
    snaps = _snaps_of(h.get("secid") or ("1." + code))
    if not snaps or len(snaps) < 25:
        return [], []
    last_vol = snaps[-1].get("volume")
    plan = uw.analyze_snaps(snaps, price, avg, qty, vol=last_vol)
    if not plan:
        return [], []
    key = "unwind:%s:%s" % (code, plan["state"])
    if not (force_push or _dedup_ok(state["holdings"], key, HOLDING_DEDUP_HOURS)):
        return [], []
    msg = "🔓 解套[%s] %s(%s) 套牢%.1f%% | %s" % (
        plan["state"], name, code, plan["loss_pct"], plan["summary"])
    return [msg], [key]


# ── 板块阈值触发检查 ────────────────────────────────────────────────
def _check_sectors(flow, prev_flow, holdings_by_sector, state, force_push=False):
    """板块资金流阈值检查。

    flow: 当前全板块资金流 {name: {main_yi, ...}}
    prev_flow: 上一周期（用于算环比变化）
    holdings_by_sector: {sector_name: [holding_name, ...]} 用于持仓联动
    返回 (msgs, marks)。
    """
    msgs = []
    marks = []
    if not flow:
        return msgs, marks

    # 1) 单板块阈值触发（按净流入/流出排序，只推 TOP N）
    inflow = sorted([(n, d) for n, d in flow.items() if (d.get("main_yi") or 0) >= SECTOR_INFLOW_YI],
                    key=lambda x: -(x[1].get("main_yi") or 0))[:SECTOR_TOP_N]
    outflow = sorted([(n, d) for n, d in flow.items() if (d.get("main_yi") or 0) <= SECTOR_OUTFLOW_YI],
                     key=lambda x: (x[1].get("main_yi") or 0))[:SECTOR_TOP_N]

    # 流入 TOP N
    for name, d in inflow:
        main_yi = d.get("main_yi") or 0
        zdf = d.get("zdf_pct") or 0
        key = "sector:%s:in:abs" % name
        if force_push or _dedup_ok(state["sectors"], key, SECTOR_DEDUP_HOURS):
            msgs.append("💸 %s 主力净流入 %.1f亿（板块涨%+.2f%%）" % (
                name, main_yi, zdf))
            marks.append(key)

    # 流出 TOP N
    for name, d in outflow:
        main_yi = d.get("main_yi") or 0
        zdf = d.get("zdf_pct") or 0
        key = "sector:%s:out:abs" % name
        if force_push or _dedup_ok(state["sectors"], key, SECTOR_DEDUP_HOURS):
            msgs.append("💸 %s 主力净流出 %.1f亿（板块涨%+.2f%%）" % (
                name, main_yi, zdf))
            marks.append(key)

    # 2) 环比变化触发（≥ SECTOR_DELTA_YI 即推，1 个板块 1 条 delta）
    if prev_flow:
        deltas = []
        for name, d in flow.items():
            if name in prev_flow:
                prev_yi = prev_flow[name].get("main_yi") or 0
                cur_yi = d.get("main_yi") or 0
                delta = cur_yi - prev_yi
                if abs(delta) >= SECTOR_DELTA_YI:
                    deltas.append((name, d, delta))
        deltas.sort(key=lambda x: -abs(x[2]))
        for name, d, delta in deltas[:SECTOR_TOP_N]:
            direction = "in" if delta > 0 else "out"
            key = "sector:%s:%s:delta" % (name, direction)
            if force_push or _dedup_ok(state["sectors"], key, SECTOR_DEDUP_HOURS):
                zdf = d.get("zdf_pct") or 0
                msgs.append("📊 %s 主力%+.1f亿（环比%+.1f亿）板块涨%+.2f%%" % (
                    name, d.get("main_yi") or 0, delta, zdf))
                marks.append(key)

    # 3) 持仓票板块联动：持仓所在板块资金异动（更敏感阈值，模糊匹配）
    for sector, names in holdings_by_sector.items():
        if not sector:
            continue
        d = flow.get(sector)
        matched_name = sector
        if not d:
            # 模糊匹配：sector 含板块名 或 板块名含 sector
            for k, v in flow.items():
                if sector in k or k in sector:
                    d = v
                    matched_name = k
                    break
        if not d:
            continue
        main_yi = d.get("main_yi") or 0
        if abs(main_yi) >= SECTOR_HOLD_LINK_YI:
            key = "sector:%s:hold_link" % sector
            if force_push or _dedup_ok(state["sectors"], key, SECTOR_DEDUP_HOURS):
                arrow = "流入" if main_yi > 0 else "流出"
                holding_str = "、".join(names[:3])
                msgs.append("🎯 持仓联动：%s 主力净%s %.1f亿（%s）" % (
                    matched_name, arrow, main_yi, holding_str))
                marks.append(key)
    return msgs, marks


# ── 主流程：跑一次 ──────────────────────────────────────────────────
def run_once(force_push=False, dry=False):
    """持仓管理最大闭环统一入口（2026-10-11 起委派 _holdings_mgmt）。

    原有散落检查逻辑（持仓阈值/主力/减仓/解套/板块/加息闸/变盘闸/出口管制/
    10日清仓闸/双端同步/推送）已统一到 holdings_management usecase，由
    smalltools/_holdings_mgmt.py 编排，exe/apk/pc 三端同源。
    本函数仅做委派；守护的调度/心跳/睡眠逻辑保持不变。
    """
    # 2026-12-07：每轮从 QMT 策略导出的 positions_export 同步 qmt_live 事实源
    # （xtquant 直连在无 miniqmt 环境不可用，但 WBO 策略能导出真实持仓），
    # 有变化才合并进 PC 持仓视图并推 APK；这样「银泰证券」账户自动进入后续
    # 做T/解套/阈值监控（下游统一读 data/holdings.json）。失败不阻塞。
    try:
        from qmt import qmt_live as _QL
        _sync = _QL.sync_from_export()
        if _sync.get("ok"):
            # 2026-12-30：即使 QMT 持仓未变化，也要每轮保证 data/holdings.json 的 qmt_live 镜像存在
            # （PC 手工仓清空后若只在 changed 时合并，所有做T下游都会读成空仓）
            _QL.merge_into_view()
            if _sync.get("changed"):
                _QL.publish_to_apk()
                sys.stderr.write("[qmt_live] 持仓同步 %d 只 → PC视图 + APK\n" % _sync["n"])
    except Exception:
        pass
    # 2026-11-19：先处理 QMT 完整版策略的成交回报 → 回写 qmt_live 事实源 → 推 APK。
    # 无 fills/无成交时是廉价的空读，不影响主流程；失败不阻塞持仓监控。
    try:
        from qmt.qmt_fills_apply import apply as _qmt_fills
        _qr = _qmt_fills(dry=dry) or {}
        if _qr.get("n"):
            sys.stderr.write("[qmt_live] 成交回写 %d 笔 apk_push=%s\n"
                             % (_qr["n"], _qr.get("apk_push")))
    except Exception:  # noqa: BLE001
        pass
    # 2026-11-20 暴跌熔断自动清仓（受 CRASH_AUTO_EXIT 开关控制，默认关）
    # 大盘单日<=-3%或3日<=-6% → 立即清掉真仓(备份后写回)，等C浪买点再进。
    try:
        from crash import crash_circuit as _CC 
        from crash import crash_auto_exit as _CAE 
        from kline import kline_store as _KST 
        if _CAE.enabled():
            _st = _KST.load_store()
            _idx = {"kc": [x for x in (_st.get("sh000688", {}).get("snaps") or []) if x.get("close")],
                    "cy": [x for x in (_st.get("sz399006", {}).get("snaps") or []) if x.get("close")]}
            _bb = None
            try:
                from report import huabao_bb as _HBB 
                _bb = _HBB.signal([x for x in (_st.get("sh000688", {}).get("snaps") or []) if x.get("close")], n=6)
            except Exception:
                pass
            _cs = _CC.state(_idx, has_signal=False, mode="r2", bb_action=_bb)
            if _cs.get("clear") or _cs.get("halted"):
                _res = _CAE.run(_cs, dry=dry)
                if _res.get("acted") or _res.get("cleared"):
                    sys.stderr.write("[crash_exit] %s\n" % _res)
    except Exception:  # noqa: BLE001
        pass
    from holding import holdings_mgmt
    run_holdings_management = holdings_mgmt.run_holdings_management
    try:
        m, t = run_holdings_management(force_push=force_push, dry=dry)
        return m + t
    except Exception as e:  # noqa: BLE001
        sys.stderr.write("holdings_management 运行失败: %s\n" % e)
        return 0
    if not holdings:
        print("无持仓清单（%s 空或缺失）" % HOLDINGS_JSON)
        return 0
    print("[holdings] %d 只" % len(holdings))

    # 上一周期板块资金流（环比对比用）
    prev_flow = {}
    if os.path.isfile(LAST_REPORT):
        try:
            with open(LAST_REPORT, encoding="utf-8") as f:
                last = json.load(f)
            prev_flow = (last.get("flow") or {})
        except (OSError, ValueError):
            pass

    state = _read_state()
    if force_push:
        # 强制模式：各检查点以 `force_push or _dedup_ok(...)` 绕过去重直接触发
        #（state 并不清空，本轮 marks 仍照常写入）——手动测试用。
        print("[force] 绕过去重，全部阈值重新触发")
    h_msgs = []           # 持仓阈值消息（任何时间推）
    h_marks = []          # 持仓阈值触发的去重 key
    s_msgs = []           # 板块资金流消息（仅交易时段推）
    s_marks = []          # 板块资金流触发的去重 key
    trim_msgs = []        # 亏本持仓减仓决策（2026-10-07）
    trim_marks = []
    unwind_msgs = []      # 被套持仓解套分析（2026-10-10）
    unwind_marks = []

    # ── A. 持仓维度检查 ────────────────────────────────────────────
    if holdings:
        codes = [h.get("code") for h in holdings if h.get("code")]
        print("[A.持仓] 拉实时行情 ...")
        quotes = {}
        for h in holdings:
            c = h.get("code")
            if not c:
                continue
            q = _tencent_one(c)
            if q:
                quotes[c] = q
        print("  行情 %d/%d 成功" % (len(quotes), len(holdings)))

        print("[A.持仓] 拉业绩（ROE/营收%/净利%） ...")
        perf_map = _em_perf_map(codes)
        print("  业绩 %d/%d 票" % (len(perf_map), len(codes)))

        for h in holdings:
            code = h.get("code") or ""
            quote = quotes.get(code) or {}
            perf = perf_map.get(code) or {}
            macd = _macd_of(h.get("secid") or ("1." + code))
            msgs, marks = _check_holding(h, quote, perf, macd, state, force_push=force_push)
            if msgs:
                print("  [持仓触发] %s: %d 条" % (h.get("name"), len(msgs)))
            h_msgs.extend(msgs)
            h_marks.extend(marks)
            # 2026-09-23：主力进离场 + 机构参与 → 反T/持有提示（走同一去重）
            mf_msgs, mf_marks = _check_mainforce(h, state, force_push=force_push)
            if mf_msgs:
                print("  [主力/机构触发] %s: %d 条" % (h.get("name"), len(mf_msgs)))
            h_msgs.extend(mf_msgs)
            h_marks.extend(mf_marks)
            # 2026-10-07：亏本持仓减仓决策（仅浮亏票产出，走同一去重）
            t_msgs, t_marks = _check_trim_advice(h, quote, perf, macd, state, force_push=force_push)
            if t_msgs:
                print("  [减仓决策] %s: %d 条" % (h.get("name"), len(t_msgs)))
            trim_msgs.extend(t_msgs)
            trim_marks.extend(t_marks)
            # 2026-10-10：被套持仓解套分析（跌不动了才设计）
            u_msgs, u_marks = _check_unwind(h, quote, state, force_push=force_push)
            if u_msgs:
                print("  [解套] %s: %d 条" % (h.get("name"), len(u_msgs)))
            unwind_msgs.extend(u_msgs)
            unwind_marks.extend(u_marks)

    # ── A2. 加息周期杀估值闸（2026-09-17 用户需求 ③）─────────────────
    # 处于 fed_rate_hike 首加息后 10~60 日（实证杀估值期）时，
    # 对 PE>50 高估值或 PE<=0 亏损的持仓推风险提示（24h 去重，每票 1 条）。
    if holdings and quotes:
        ph = _fed_hike_phase()
        if ph:
            print("  [A2.加息闸] 活跃加息周期 → %s（首加 %s 后第 %d 天）" % (
                ph.get("phase"), ph.get("first_hike"), ph.get("days")))
            if ph.get("phase") == "杀估值期":
                for h in holdings:
                    code = h.get("code") or ""
                    try:
                        from util.stock_filter import is_etf as _is_etf
                        if _is_etf(code):
                            continue          # ETF 无个股 PE 杀估值口径
                    except Exception:  # noqa: BLE001
                        pass
                    q = quotes.get(code) or {}
                    pe = q.get("pe_rate")
                    if pe is None:
                        continue
                    if 0 < pe <= 50:
                        continue  # 低/合理估值不提示
                    risk = "亏损(PE=%.0f)" % pe if pe <= 0 else "高估值(PE=%.0f)" % pe
                    key = "fedhike:%s:valuation" % code
                    if force_push or _dedup_ok(state["holdings"], key, HOLDING_DEDUP_HOURS):
                        h_msgs.append("⚠️ 加息杀估值期(%s 后第%d天)：%s(%s) %s "
                                      "→ 历史实证 T+10~T+60 高估值/亏损票跌幅最深"
                                      "（C1 创-25%%/C2 创-8%%），注意仓位与止损" % (
                                          ph.get("first_hike"), ph.get("days"),
                                          h.get("name") or code, code, risk))
                        h_marks.append(key)

    # ── A3. 大盘变盘「提前止损」闸（2026-09-29：全自动，无需人工判断）─────
    # 口径 = regime_exit_bt.py 19 万样本验证的形态：
    #   ✅【变盘转折点】触发 + 仅当持仓【已亏损】时才了结 → 盈亏比 1.24→1.67，期望不降反升
    #   ❌ 证伪形态：变盘就砍（不论盈亏）→ 触发率54%、把赢家也砍、期望 0.40→0.27，切勿采用
    #   2026-10-03 修：按板块路由信号——主板(其余)用上证regime(顶背离/转空)，688/689用科创50偏离，
    #                   300/301用创业板偏离；不再拿科技信号误砍主板周期/资源/化工票。
    if holdings and quotes:
        try:
            from market import regime_exit_monitor as _rem 
            _st = _rem.regime_state()
            if _st:
                print("  [A3.变盘闸] %s 背离%s(前%s) 大盘%s(前%s) 科创50斜率%s 创业板斜率%s 恐慌=%s"
                      % (_st.get("date"), _st.get("div"), _st.get("prev_div"),
                         _st.get("rgm"), _st.get("prev_rgm"),
                         _st.get("dev_slope"), _st.get("dev_slope_cyb"), _st.get("panic")))
                for _r in _rem.evaluate(holdings, quotes, _st):
                    if not _r.get("exit"):
                        continue
                    _key = "regimeexit:%s:%s" % (_r.get("code"), _st.get("date"))
                    if force_push or _dedup_ok(state["holdings"], _key, HOLDING_DEDUP_HOURS):
                        h_msgs.append(
                            "⚠️ 大盘变盘·提前止损：%s(%s) 现价%s 成本%s 盈亏%.2f%% → %s"
                            "（口径：转折点+仅亏损时了结，19万样本盈亏比1.24→1.67）"
                            % (_r.get("name"), _r.get("code"), _r.get("price"),
                               _r.get("cost"), _r.get("pnl") or 0.0, _r.get("reason")))
                        h_marks.append(_key)
        except Exception as e:  # noqa: BLE001
            print("  [A3.变盘闸] 异常（不影响其它检查）：%s" % e)

    # ── A4. 出口管制/实体清单风险闸（2026-10-08 用户需求）─────────────────
    # chip_export_control 类事件活跃时，对暴露行业持仓推风险/受益提示（24h 去重）。
    if holdings:
        try:
            from news.event_kb import export_control_holdings_risk
            _today = datetime.date.today().strftime("%Y-%m-%d")
            for _kind, _code, _name, _ind, _ev in export_control_holdings_risk(holdings, _today):
                _key = "exportctl:%s" % _code
                if not (force_push or _dedup_ok(state["holdings"], _key, HOLDING_DEDUP_HOURS)):
                    continue
                if _kind == "risk":
                    h_msgs.append("⚠️ 出口管制直接靶子(%s 活跃)：%s(%s) 行业「%s」处美国出口管制/实体清单潜在直接限制，短期情绪冲击大，注意仓位与止损（中线看国产替代）" % (_ev, _name, _code, _ind))
                else:
                    h_msgs.append("💡 出口管制国产替代受益(%s 活跃)：%s(%s) 行业「%s」处限制倒逼国产替代，中期逻辑强化；短期受板块情绪拖累，等估值消化" % (_ev, _name, _code, _ind))
                h_marks.append(_key)
        except Exception as e:  # noqa: BLE001
            print("  [A4.出口管制闸] 异常（不影响其它检查）：%s" % e)


    # ── B. 板块资金流维度检查 ────────────────────────────────────────
    print("[B.板块] 拉全行业资金流 ...")
    flow = _board_flow()
    print("  板块 %d 个" % len(flow))

    # 持仓票按行业聚合（用于联动）
    by_sector = {}
    for h in holdings:
        s = h.get("sector") or ""
        if s:
            by_sector.setdefault(s, []).append(h.get("name") or h.get("code") or "")
    sm, sm_marks = _check_sectors(flow, prev_flow, by_sector, state, force_push=force_push)
    if sm:
        print("  [板块触发] %d 条" % len(sm))
    s_msgs.extend(sm)
    s_marks.extend(sm_marks)

    # 2026-10-07：亏本持仓减仓决策并入持仓消息
    h_msgs.extend(trim_msgs)
    h_marks.extend(trim_marks)
    # 2026-10-10：被套持仓解套分析并入持仓消息
    h_msgs.extend(unwind_msgs)
    h_marks.extend(unwind_marks)

    # ── 推送 ──────────────────────────────────────────────────────
    trading = in_trading_time()
    # 持仓消息：任何时间推（基本面信号与日内无关）
    # 板块消息：仅交易时段推（非交易时段东财数据无意义）
    push_h = h_msgs                  # 持仓 always push
    push_s = s_msgs if trading else []  # 板块 only push if trading
    push_msgs = push_h + push_s

    pushed = False
    if push_msgs:
        now = datetime.datetime.now().strftime("%m-%d %H:%M")
        title = "持仓/板块监控 %s（%d 条）" % (now, len(push_msgs))
        if dry:
            print("\n[推送预览] %s\n%s" % (title, "\n".join(push_msgs)))
            print("  [dry] 跳过推送（不消耗推送窗口）")
        elif not _window_push_ok():
            # 2026-11-15 用户口径：持仓/板块监控仅「早盘 09:30 前」「午盘 13:00 前」各推一次，
            # 13:00 后当天不再推；被节流时信号不标记已推，保留下个窗口再发。
            print("[节流] 持仓/板块监控仅限 09:30 前 / 13:00 前各一次；当前跳过（%d 条信号保留至下个窗口）"
                  % len(push_msgs))
        else:
            body = "\n".join(push_msgs)
            print("\n[推送预览] %s\n%s" % (title, body))
            cfg = push_channel.load_notify_cfg()
            sent = push_channel.push(title, body, cfg, kind="notice")
            print("  推送结果:", "成功" if sent else "失败")
            if sent:
                _mark_window_pushed()
            pushed = bool(sent)
    else:
        # 静默也要写明非交易时段板块没推，避免误判守护异常
        if s_msgs and not trading:
            print("[非交易] 持仓无触发 · 板块 %d 条已采集（盘后东财数据无意义，未推）" % len(s_msgs))
        else:
            print("[静默] 无触发（持仓 %d 只 · 板块 %d 个）" % (
                len(holdings), len(flow)))

    # ── 写状态（去重）+ 写 last_report（环比基线） ─────────────────
    # 仅在真正推送后标记已推；被时间闸/失败跳过的信号保留，下个窗口再推。
    if pushed:
        for k in h_marks:
            _mark_pushed(state["holdings"], k)
        for k in s_marks:
            _mark_pushed(state["sectors"], k)
    _write_state(state)
    try:
        with open(LAST_REPORT, "w", encoding="utf-8") as f:
            json.dump({
                "asof": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "flow": flow,
                "holdings_count": len(holdings),
                "h_msgs": len(h_msgs),
                "s_msgs": len(s_msgs),
                "pushed": len(push_msgs),
            }, f, ensure_ascii=False, indent=2)
    except OSError as e:
        print("写 last_report 失败:", e)
    return len(push_msgs)


# ── 仅减仓决策（远程按需触发，2026-10-07）─────────────────────────
def run_trim_only(force_push=True, dry=False):
    """只跑亏本持仓减仓决策并推送（不附带阈值/板块/加息等其它告警）。
    远程命令可触发：python smalltools/daemon/holdings_flow_daemon.py --trim [--dry]。"""
    holdings = load_holdings()
    if not holdings:
        print("[trim] 无持仓")
        return 0
    codes = [h.get("code") for h in holdings if h.get("code")]
    print("[A.持仓] 拉实时行情 ...")
    quotes = {}
    for h in holdings:
        c = h.get("code")
        if not c:
            continue
        q = _tencent_one(c)
        if q:
            quotes[c] = q
    print("  行情 %d/%d 成功" % (len(quotes), len(holdings)))
    perf_map = _em_perf_map(codes)
    state = _read_state()
    msgs, marks = [], []
    for h in holdings:
        code = h.get("code") or ""
        quote = quotes.get(code) or {}
        perf = perf_map.get(code) or {}
        macd = _macd_of(h.get("secid") or ("1." + code))
        t, k = _check_trim_advice(h, quote, perf, macd, state, force_push=force_push)
        msgs.extend(t)
        marks.extend(k)
    if not msgs:
        print("[trim] 当前无浮亏持仓需决策")
        return 0
    now = datetime.datetime.now().strftime("%m-%d %H:%M")
    # 写可同步的减仓决策 JSON（供 APK 持仓内联展示，见 ③）
    try:
        _amap = {}
        for _m in marks:
            _c = _m.get("code")
            if _c:
                _amap[_c] = {
                    "name": _m.get("name", ""),
                    "text": _m.get("text", ""),
                    "decision": _m.get("decision", ""),
                    "ts": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
                }
        _p = os.path.join(ROOT, "data", "_trim_advice.json")
        json.dump(_amap, open(_p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print("  [trim] 已写 %s (%d 只)" % (_p, len(_amap)))
    except Exception as e:  # noqa: BLE001
        print("  [trim] 写 _trim_advice.json 失败:", e)
    title = "亏本持仓减仓决策 %s（%d 只）" % (now, len(msgs))
    body = "\n".join(msgs)
    print("\n[推送预览] %s\n%s" % (title, body))
    if dry:
        print("  [dry] 跳过推送")
    else:
        cfg = push_channel.load_notify_cfg()
        sent = push_channel.push(title, body, cfg, kind="notice")
        print("  推送结果:", "成功" if sent else "失败")
    for kk in marks:
        _mark_pushed(state["holdings"], kk)
    _write_state(state)
    return len(msgs)


# ── 今日做T计划区间推送（2026-10-08）──────────────────────────────
def push_tplan(dry=False, log=None):
    """把 data/t_plans/ 今日做T计划区间推到 APK（覆盖全部持仓，含微利票）。

    与 run_trim_only 写 _trim_advice.json 同理：写可同步 JSON + 推送文本，
    APK 侧 TPlanCache 解析逐标的「低吸/高抛」并缓存，供持仓统一表展示。
    不受「减仓决策仅浮亏持仓」的闸限制（兆易创新等微利票也能看到做T区间）。
    """
    from push import push_channel 
    from t.t_range import list_plans
    plans = list_plans()
    if not plans:
        if log:
            log("做T计划推送跳过：无计划（先跑 _t_range --batch --save）")
        return 0
    try:
        from t import t_plan_text as _TPT
    except Exception:  # noqa: BLE001
        _TPT = None
    holdings = load_holdings()
    name_map = {}
    for h in holdings:
        c = h.get("code")
        if c:
            name_map[str(c).replace("sh", "", 1).replace("sz", "", 1).replace("bj", "", 1)] = h.get("name", "")
    amap = {}
    lines = []
    for code, p in plans.items():
        if not p or p.get("error"):
            continue
        low = p.get("pred_low")
        high = p.get("pred_high")
        if low is None or high is None:
            continue
        bare = str(code).replace("sh", "", 1).replace("sz", "", 1).replace("bj", "", 1)
        name = name_map.get(bare) or p.get("name") or bare
        try:
            lowf = float(low)
            highf = float(high)
        except (TypeError, ValueError):
            continue
        amap[bare] = {
            "name": name,
            "low": round(lowf, 2),
            "high": round(highf, 2),
            "ts": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        }
        lines.append("%s(%s) 低吸%.2f / 高抛%.2f" % (name, bare, lowf, highf))
        if _TPT is not None:
            try:
                _tl = _TPT.stock_timing_line(bare)
                if _tl:
                    lines.append(_tl)
            except Exception:  # noqa: BLE001
                pass
    if not lines:
        if log:
            log("做T计划推送跳过：无有效区间")
        return 0
    # 写可同步 JSON（供 APK 直接读，双保险）
    try:
        _p = os.path.join(ROOT, "data", "t_plan_advice.json")
        json.dump(amap, open(_p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        if log:
            log("  [tplan] 已写 %s (%d 只)" % (_p, len(amap)))
    except Exception as e:  # noqa: BLE001
        if log:
            log("  [tplan] 写 t_plan_advice.json 失败: %s" % e)
    now = datetime.datetime.now().strftime("%m-%d %H:%M")
    title = "今日做T计划 %s（%d 只）" % (now, len(amap))
    _hdr = []
    if _TPT is not None:
        try:
            _hdr = _TPT.timing_header_lines()
        except Exception:  # noqa: BLE001
            _hdr = []
    body = "【今日做T计划】\n" + (("\n".join(_hdr) + "\n\n") if _hdr else "") + "\n".join(lines)
    print("\n[推送预览] %s\n%s" % (title, body))
    if dry:
        if log:
            log("[dry] 做T计划推送跳过")
        return len(lines)
    try:
        cfg = push_channel.load_notify_cfg()
        sent = push_channel.push(title, body, cfg, kind="notice")
        if log:
            log("做T计划推送%s %d 只" % ("成功" if sent else "失败", len(lines)))
    except Exception as e:  # noqa: BLE001
        if log:
            log("做T计划推送失败: %s" % e)
    return len(lines)


# ── 守护主循环 ──────────────────────────────────────────────────────

# 2026-09-22：睡眠分片与周期心跳。
# 本守护每小时才跑一轮，一轮只在结束时打一行日志（「[静默] 无触发…」）。
# 而 `daemon_ctl.py status` 的 stale 判定在**盘中阈值只有 20 分钟** →
# 每轮间隔 60 分钟必然超阈值，**盘中会被长期误判为假死**（实测进程健康）。
# 故把整段 sleep 拆成 5 分钟一片，每片补一条心跳：既不改「一小时一轮」的业务
# 节奏，又让健康探测有信号可依。
HB_INTERVAL = 300
# 2026-12-08 用户要求：短T出场挂进持仓管理，交易时段每 10 分钟跑一次。
# 不提高本守护 1h 业务轮询节奏（会连带改推送/资金流频率），而是在两轮之间插入快循环。
# 2026-12-28 §274：做T轮询 10分钟→2分钟（1~3分钟区间，SHORT_T_EXIT_INTERVAL 可调 60/120/180）
ST_INTERVAL = int(os.environ.get("SHORT_T_EXIT_INTERVAL", "120") or 120)


def _ensure_daily_kline_once():
    """每天首次启动时，把「持仓 + 策略信号 + 关注池」缺的日线补齐（2026-12-13 用户口径）。

    起因：kline_store 只覆盖全池 856 只，持仓里的 ETF（如 588170）根本不在库里 →
    峰值/回撤/趋势全算不出来。`add_kline_codes.py --all` 按需补（只补 <min_bars 的票）。
    开关 `KLINE_AUTOFILL=off` 可关。
    """
    if str(os.environ.get("KLINE_AUTOFILL", "on")).strip().lower() in ("0", "off", "false", "no"):
        return
    flag = os.path.join(ROOT, "data", "records", "kline_autofill.flag")
    today = time.strftime("%Y-%m-%d")
    try:
        if os.path.isfile(flag) and io.open(flag, encoding="utf-8").read().strip() == today:
            return
    except Exception:  # noqa: BLE001
        pass
    ok = False
    try:
        import subprocess
        script = os.path.join(HERE, "tools", "data", "add_kline_codes.py")
        r = subprocess.run([sys.executable, script, "--all"], creationflags=_NOWIN, timeout=900,
                           capture_output=True, text=True)
        tail = (r.stdout or "").strip().splitlines()[-2:]
        print("[kline] 自动补日线:", " | ".join(tail) or "无输出")
        ok = (r.returncode == 0)
    except Exception as e:  # noqa: BLE001
        print("[kline] 自动补日线失败:", type(e).__name__, str(e)[:120])
    if ok:
        try:
            os.makedirs(os.path.dirname(flag), exist_ok=True)
            io.open(flag, "w", encoding="utf-8").write(today)
        except Exception:  # noqa: BLE001
            pass


def _trail_alert_once(dry=False):
    """持仓冲高回落提醒（2026-12-13）。

    `short_t_exit` 2026-12-23 起 ETF 走小仓位滚动反T（t/rolling_t.py），本函数仅补冲高峰值提醒
    没有任何信号；这里用实时价 + 跨日累积的持仓峰值补一个提醒，只提醒不下单。
    开关 `TRAIL_ALERT=off` 可关。
    """
    if str(os.environ.get("TRAIL_ALERT", "on")).strip().lower() in ("0", "off", "false", "no"):
        return
    try:
        from live import position_trail_alert as P
        P.run(push=not dry)
    except Exception as e:  # noqa: BLE001
        print("[trail] 提醒失败:", type(e).__name__, str(e)[:120])
    # 2026-12-31：高息中长线/ETF 动态离场（MACD刚变绿或OBV/BB下穿均线）
    try:
        from t import periodic_dynamic_exit as _PDE
        ex = _PDE.collect()
        if ex and not dry:
            from push import push_channel
            push_channel.push('周期持仓动态离场提醒',
                              '\n'.join('📉 %s：%s' % (r['code'], r['why']) for r in ex),
                              push_channel.load_notify_cfg(), kind="signal")
    except Exception as e:  # noqa: BLE001
        print("[periodic_exit] 失败:", type(e).__name__, str(e)[:120])
    # 2026-12-31：单票「寻找机会卖出」意图（持仓管理手动指定，≥2% 后按量价拐点发信号）
    try:
        from t import seek_sell as _SS
        rows = _SS.collect()
        if rows and not dry:
            from push import push_channel
            push_channel.push('寻找机会卖出信号',
                              '\n'.join('📤 %s：现价 %.3f 浮盈%+.2f%%｜%s'
                                        % (r['code'], r['price'], r['gain_pct'], r['why'][:110])
                                        for r in rows),
                              push_channel.load_notify_cfg(), kind="signal")
    except Exception as e:  # noqa: BLE001
        print("[seek_sell] 失败:", type(e).__name__, str(e)[:120])
    # ETF/LOF 做T信号（2026-12-23 起仅保留提醒；下单统一走 short_t_exit 的
    # t/rolling_t.py 小仓位滚动反T带 REVT 保证回补，避免与旧 ETF_T 双轨重复下单）
    try:
        from live import etf_t_signal as ETF
        ETF.run(push=not dry, exec_orders=False)
    except Exception as e:  # noqa: BLE001
        print("[etf_t] 信号失败:", type(e).__name__, str(e)[:120])


def _short_t_exit_once(dry=False):
    """短T出场（分批兑现/止损/防误卖豁免）。交易时段外不动；ETF 走小仓位滚动反T（t/rolling_t.py，REVT 保证回补）。

    开关：`SHORT_T_EXIT_AUTO=report|on|off`（默认 on=按规则执行，真正卖出仍需 TRADE_LIVE=1）。
    """
    mode = str(os.environ.get("SHORT_T_EXIT_AUTO", "on")).strip().lower()
    if mode in ("0", "off", "false", "no"):
        return
    try:
        if not in_trading_time():
            return
    except Exception:  # noqa: BLE001
        pass
    try:
        from live import short_t_exit as _STE
        _STE.run(apply=(not dry), live=(str(os.environ.get("TRADE_LIVE", "0")).strip() == "1"))
    except Exception as e:  # noqa: BLE001
        print("[短T出场] 失败: %s %s" % (type(e).__name__, e))


def _t_timing_once(dry=False):
    """1~3 分钟做T时机评估：读分时图 + 5/10min 量能分桶，落 data/t_timing_latest.json。"""
    try:
        if not in_trading_time():
            return
    except Exception:  # noqa: BLE001
        pass
    try:
        from t import t_timing as _TT
        print(_TT.line(_TT.evaluate("588170", save=not dry)), flush=True)
    except Exception as e:  # noqa: BLE001
        print("[做T时机] 失败: %s %s" % (type(e).__name__, e))


def _fwd_t_once(dry=False):
    """低开正T实盘闭环（09:31~09:35 入场 + 止盈/止损/截止），每 ≤25s 一轮。"""
    try:
        if not in_trading_time():
            return
    except Exception:  # noqa: BLE001
        pass
    try:
        from t import etf_forward_t as _FT
        _FT.run_once(dry=dry)
    except Exception as e:  # noqa: BLE001
        print("[低开正T] 失败: %s %s" % (type(e).__name__, e))


def _resonance_short_track_once(dry=False):
    """2026-12-30 §302：震荡备选池埋伏短线持仓追踪（+2%减半/+5%清余/-3%止损/卖共振/ D+5）。"""
    try:
        from resonance import resonance_short_track as _RST
        _RST.short_candidates(save=True)   # 震荡备选埋伏 → 短线选股候选落盘
        return _RST.track_and_sell(dry=dry, place=not dry)
    except Exception as e:  # noqa: BLE001
        print("[备选埋伏短线追踪] 失败: %s %s" % (type(e).__name__, str(e)[:120]))
        return None


def _apk_short_exit_once(dry=False):
    """2026-12-31：APK/PC 短线持仓 1m 分时高抛 + 5% 坚决清 + 超期清理（只出信号，不碰 QMT 真单）。"""
    try:
        from t import apk_short_holding_exit as _ASH
        return _ASH.scan(overdue_clear=False, save=not dry)
    except Exception as e:  # noqa: BLE001
        print("[APK短线持仓清理] 失败: %s %s" % (type(e).__name__, str(e)[:120]))
        return None


def _ambush_track_once(dry=False):
    """2026-12-30：备选池埋伏独立追踪（分时VWAP+斜率+大盘/板块动态高抛，区别于三周期选股）。"""
    try:
        from resonance import ambush_track as _AT
        return _AT.track_once(dry=dry, place=not dry)
    except Exception as e:  # noqa: BLE001
        print("[备选池埋伏追踪] 失败: %s %s" % (type(e).__name__, str(e)[:120]))
        return None


def _combo_t_once(dry=False):
    """2026-12-30 §308：通用「趋势闸+条件两档」做T，满足条件且过闸才执行。"""
    try:
        from t import manual_intent as _MI
        from qmt import qmt_live as _QL
        for _p in (_QL.load() or []):
            _MI.detect(str(_p.get("code") or "")[-6:], hold_now=int(_p.get("qty") or 0))
    except Exception:  # noqa: BLE001
        pass
    try:
        from t import combo_t_engine as _CE
        return _CE.run_once(dry=dry, allow_place=not dry)
    except Exception as e:  # noqa: BLE001
        print("[趋势两档做T] 失败: %s %s" % (type(e).__name__, str(e)[:120]))
        return None


def _overnight_rt_once(dry=False):
    """2026-12-30：隔日反T买回（仅显式设置 overnight_reverse_t 意图且价格≤触发价才执行）。"""
    try:
        from t import overnight_reverse_t as _ORT
        return _ORT.run_once(dry=dry)
    except Exception as e:  # noqa: BLE001
        print("[隔日反T] 失败: %s %s" % (type(e).__name__, str(e)[:120]))
        return None


def _t_mode_once(dry=False):
    """2026-12-30：统一做T模式自动推断/记录 + 隔日反T意图同步（守护每轮留痕）。"""
    if dry:
        return []
    out = []
    try:
        from t import t_mode as _TM
        from qmt import qmt_live as _QL
        seen = set()
        for _p in (_QL.load() or []):
            c6 = str(_p.get("code") or "")[-6:]
            if len(c6) != 6 or c6 in seen:
                continue
            seen.add(c6)
            r = _TM.effective(c6)
            if r.get("effective") == "OVERNIGHT_REVERSE":
                _TM.sync_intent(c6)
            out.append({"code": c6, "effective": r.get("effective"),
                        "auto": r.get("auto_inferred"), "choice": r.get("user_choice"),
                        "score": r.get("score_overnight")})
    except Exception as e:  # noqa: BLE001
        print("[做T模式推断] 失败: %s %s" % (type(e).__name__, str(e)[:120]))
    return out


def _assist_manual_t_once(dry=False):
    """2026-12-30：人工买入后自动挂高抛两档（归属 STRATEGY，在途敞口与人工单聚合去重）。"""
    try:
        from t import assist_manual_t as _AT
        res = _AT.plan("588170")
        if not res.get("ok"):
            return None
        return _AT.place(res, dry=dry)
    except Exception as e:  # noqa: BLE001
        print("[人工买协作做T] 失败: %s %s" % (type(e).__name__, str(e)[:120]))
        return None


def _t_signal_push_once(dry=False):
    """2026-12-28 §277：把做T策略信号推 APK（信号照发，价格条件只在下单前拦截）。

    与短T出场/做T时机同节奏（默认 2 分钟一轮），内部按票 cooldown 600s 去重，
    走 push_channel → 中继箱 signal 通道，不新增 APK 页面读 PC 缓存。
    """
    try:
        from t import t_signal_push as _SP
        _SP.push_signals(dry=dry)
    except Exception as e:  # noqa: BLE001
        print("[做T信号推送] 失败: %s %s" % (type(e).__name__, str(e)[:120]))


def _t_auto_params_once(dry=False):
    """2026-12-30：盘中每 3 分钟按当日 QMT 1m 实时分时重算；收盘后按最新日线 as_of 重算。"""
    if dry:
        return
    try:
        from t import t_auto_params as _AP
        _AP.refresh(live_intraday=True, bar_min=3, interval_min=3)
        _AP.refresh(after_close_only=True)
    except Exception as e:  # noqa: BLE001
        print("[做T参数自算] 失败: %s %s" % (type(e).__name__, str(e)[:120]))


def _refresh_qmt_auth():
    """常驻续期 PC 授权令牌/心跳（2026-12-11）。

    原来只有写单成功后才续 300s，没单时 30s TTL 必然过期 → exe 报「心跳陈旧」，
    QMT 下一轮把新单判 BLOCKED。这里让持仓守护每片睡眠都续期，与是否有订单无关。
    """
    try:
        if str(os.environ.get('QMT_AUTH_KEEPALIVE', '1')).strip().lower() in ('0','false','no','off'):
            return
        from qmt import qmt_inner_config as _QC
        _QC.refresh_orders_meta()
    except Exception as _e:  # noqa: BLE001
        print('[QMT授权续期] 跳过：%s' % str(_e)[:100], flush=True)


def _sleep_with_heartbeat(total, hb=HB_INTERVAL, dry=False):
    """分片睡眠，每 hb 秒打一条日志；每 ≤25s 续一次 QMT 授权心跳并推进低开正T。"""
    elapsed = 0
    while elapsed < total:
        step = min(25, hb, total - elapsed)
        time.sleep(step)
        elapsed += step
        _refresh_qmt_auth()
        _fwd_t_once(dry=dry)
        if elapsed < total and elapsed % hb < step:
            print("[心跳] 监控守护运行中 · 本轮已等 %d 分钟，约 %d 分钟后做下次检查"
                  % (elapsed // 60, (total - elapsed) // 60), flush=True)


def main():
    ap = argparse.ArgumentParser(description="持仓+板块资金流联合监控守护")
    ap.add_argument("--once", action="store_true", help="跑一次退出")
    ap.add_argument("--daemon", action="store_true", help="守护模式")
    ap.add_argument("--interval", type=int, default=DEFAULT_INTERVAL,
                    help="守护间隔秒数（默认 %d）" % DEFAULT_INTERVAL)
    ap.add_argument("--dry", action="store_true", help="只采集不推送（测试用）")
    ap.add_argument("--force", action="store_true", help="忽略去重强制推送")
    ap.add_argument("--trim", action="store_true", help="只跑亏本持仓减仓决策并推送")
    args = ap.parse_args()

    if args.trim:
        return run_trim_only(force_push=True, dry=args.dry)
    if args.daemon:
        print("持仓/板块监控守护启动：每 %d 秒一轮（默认），心跳每 %d 秒"
              % (args.interval, HB_INTERVAL))
        # 2026-12-11：授权心跳独立线程，不等 DAG 一轮跑完（一轮可能 2~3 分钟，
        # 30s TTL 会过期导致 QMT 新单全 BLOCKED）。
        import threading as _th
        def _auth_loop():
            while True:
                _refresh_qmt_auth()
                time.sleep(20)
        _th.Thread(target=_auth_loop, daemon=True, name="qmt-auth-heartbeat").start()
        while True:
            # 2026-12-16：独立心跳文件（不依赖日志 mtime）→ watchdog 可观测「心脏停止」
            try:
                from daemon import daemon_health as _DH
                _DH.write_heartbeat("holdings_flow")
            except Exception:  # noqa: BLE001
                pass
            # 2026-12-06 用户口径：非交易日不运行（此前周末仍每小时跑一次 DAG）。
            try:
                from trade import trade_calendar as _tcal_rest
                if _tcal_rest.daemon_rest_skip():
                    # 2026-12-14 根治：以前 break 退出进程 → 周一 08:00 无人拉起。
                    # 改为原地睡到下一交易日 08:00 再继续（进程常驻不干活）。
                    try:
                        from daemon.rest_sleep import sleep_to_next_open
                        sleep_to_next_open(print)
                    except Exception as _e:  # noqa: BLE001
                        print("[%s] 休市休眠失败(%s) → 回落旧行为：退出"
                              % (datetime.datetime.now().strftime("%m-%d %H:%M"), _e))
                        break
                    continue
            except Exception:  # noqa: BLE001
                pass
            try:
                run_once(force_push=args.force, dry=args.dry)
            except Exception as e:
                print("轮询异常:", type(e).__name__, e)
            _ensure_daily_kline_once()
            try:
                from qmt import tick_push
                tick_push.sync_request()
            except Exception:  # noqa: BLE001
                pass
            # 短T出场 + 5/10min 量能时机：交易时段内每 ST_INTERVAL（默认2分钟）一次
            # 冲高回落提醒仍按原10分钟节奏，避免2分钟轮询导致重复推送
            _trail_every = max(1, 600 // ST_INTERVAL)
            _trail_n = 0
            _short_t_exit_once(dry=args.dry)
            _t_timing_once(dry=args.dry)
            _fwd_t_once(dry=args.dry)
            _t_signal_push_once(dry=args.dry)
            _resonance_short_track_once(dry=args.dry)
            _ambush_track_once(dry=args.dry)
            _apk_short_exit_once(dry=args.dry)
            _assist_manual_t_once(dry=args.dry)
            _t_auto_params_once(dry=args.dry)
            _trail_alert_once(dry=args.dry)
            left = args.interval
            while left > 0:
                step = min(ST_INTERVAL, left)
                _sleep_with_heartbeat(step, dry=args.dry)
                left -= step
                _short_t_exit_once(dry=args.dry)
                _t_timing_once(dry=args.dry)
                _t_signal_push_once(dry=args.dry)
                _t_mode_once(dry=args.dry)          # 做T模式自动推断/记录 + 隔日反T意图同步
                _combo_t_once(dry=args.dry)         # 趋势闸+条件两档：满足即走闸执行
                _overnight_rt_once(dry=args.dry)    # 隔日反T：显式意图+触发价才买回
                _t_auto_params_once(dry=args.dry)   # 内部按 3min 节流，盘中 120s 轮询一次
                if left <= 0:
                    _t_auto_params_once(dry=args.dry)
                _trail_n += 1
                if _trail_n >= _trail_every:
                    _trail_n = 0
                    _trail_alert_once(dry=args.dry)
    else:
        return run_once(force_push=args.force, dry=args.dry)


if __name__ == "__main__":
    # ★ 2026-09-23：接入代码守卫（见 _msg_responder 注释）。
    try:
        from util import codeguard as _codeguard 
        _codeguard.snapshot("holdings_flow")
    except Exception:  # noqa: BLE001
        pass
    sys.exit(0 if main() is not None else 0)