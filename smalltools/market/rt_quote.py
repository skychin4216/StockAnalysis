# -*- coding: utf-8 -*-
"""实时行情（腾讯 qt.gtimg.cn）批量抓取 —— 永远取最新价，不读 kline 缓存昨收。

用途：
 ① agent「看看某只票」一律走实时，替换旧的 kline_store 查价（避免拿到昨收当现价）；
 ② 做T 区间位置守卫(range_context) 传实时 current，修正破位误判。
用法（agent 路由）：
  python -c "from smalltools._rt_quote import rt_quote; import json; print(json.dumps(rt_quote(['sz002281']), ensure_ascii=False, indent=2))"
支持 6 位代码或 sh/sz/bj 前缀；返回 {归一代码: {name,price,pre_close,open,high,low,chg_pct,time}}。
"""
import os
import sys
import threading
import time
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
try:
    from util import bootstrap as _bs_root
    _r = _bs_root.repo_root()
    if _r and os.path.isdir(os.path.join(_r, "data")):
        ROOT = _r
except Exception:  # noqa: BLE001
    pass
sys.path.insert(0, TOOLS)
import re

if HERE not in sys.path:
    sys.path.insert(0, HERE)

# 2026-12-13：连接复用 + 短 TTL 缓存（见 rt_quote() docstring）
_SESSION = None
_CACHE = {}          # 归一代码 -> (epoch, {字段})
_LOCK = threading.Lock()


def _ttl():
    # 2026-12-16：原来 5s，而 GUI 自动刷新周期是 30s → **每次刷新都重新打外网**
    # （实测 1.85s，网络差时 5~10s，且阻塞 GUI 线程 → 「账户页很久不显示」）。
    # 改为 30s：与刷新周期同阶，避免每轮都联网。
    try:
        return float(os.environ.get("RT_QUOTE_TTL") or 30.0)
    except (TypeError, ValueError):
        return 30.0


def _timeout():
    """请求超时（connect, read）。默认 (3, 5) 秒 —— 比原来单值 10s 快得多。

    2026-12-16：原来 timeout=10 且 **不含 DNS 解析时间**，外网抖动时单票兜底
    可拖住 10s+。此处收紧并可用 RT_QUOTE_TIMEOUT 覆盖。
    """
    raw = str(os.environ.get("RT_QUOTE_TIMEOUT") or "3,5").strip()
    try:
        a, b = raw.split(",", 1)
        return (float(a), float(b))
    except (TypeError, ValueError):
        return (3.0, 5.0)


def clear_cache():
    """测试/强制刷新用：清空本进程实时价缓存。"""
    with _LOCK:
        _CACHE.clear()


def warmup():
    """后台预热：导入 requests 并建立 keep-alive 连接（约 1~2s，放线程里做）。

    2026-12-13：GUI 启动时调一次，避免用户第一次点「持仓」时把这 2s 算进刷新。
    """
    try:
        import requests
        global _SESSION
        if _SESSION is None:
            _SESSION = requests.Session()
            _SESSION.headers.update({
                "User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"})
        _SESSION.get("https://qt.gtimg.cn/q=sh000001", timeout=8)
        return True
    except Exception:  # noqa: BLE001
        return False


def _norm(code):
    c = code.strip().lower()
    if c.startswith(("sh", "sz", "bj")) and len(c) >= 8:
        return c
    if len(c) == 6 and c.isdigit():
        return ("sh" if c[0] in "69" else "sz" if c[0] in "03"
                else "bj" if c[0] in "48" else "sh") + c
    return c


def _parse_line(line):
    if "=" not in line:
        return None, None
    code = line.split("=")[0].replace("v_", "").strip()
    m = re.search(r'="([^"]*)"', line)
    if not m:
        return code, None
    f = m.group(1).split("~")
    try:
        return code, {
            "name": f[1],
            "price": float(f[3]),
            "pre_close": float(f[4]),
            "open": float(f[5]),
            "volume": float(f[6]) if len(f) > 6 and f[6] else 0.0,      # 成交量(手，当日累计)
            "amount": float(f[37 - 1]) if len(f) > 36 and f[36] else 0.0,  # 成交额(万元)
            "high": float(f[33]) if len(f) > 33 else 0.0,
            "low": float(f[34]) if len(f) > 34 else 0.0,
            "turnover": float(f[37]) if len(f) > 37 and f[37] else 0.0,    # 换手率%
            "chg_pct": float(f[32]) if len(f) > 32 and f[32] else 0.0,
            "time": f[30] if len(f) > 30 else "",
            # 2026-11-18 审查修：腾讯 PB 下标统一为 f[46]（与 APK TencentStockSource:131、
            # sector_quote.py:88、holdings_flow_daemon.py:263 一致）；旧版 f[43] 取错字段，
            # 导致 _dividend_watch 派息率排序异常。
            "pe": float(f[39]) if len(f) > 39 and f[39] else 0.0,
            "pb": float(f[46]) if len(f) > 46 and f[46] else 0.0,
            # 2026-12-19 ETF：f77=折溢价率%，f78=IOPV（净值估值），f81=昨IOPV
            "iopv": float(f[78]) if len(f) > 78 and f[78] else 0.0,
            "premium_pct": float(f[77]) if len(f) > 77 and f[77] else 0.0,
            "prev_iopv": float(f[81]) if len(f) > 81 and f[81] else 0.0,
        }
    except (ValueError, IndexError):
        return code, None


_TICK_JSON = None


def _qmt_ticks(max_age=180.0):
    """读 QMT 全池快照 tick_export.json（2026-12-13）。

    用户口径：**有 QMT 就用 QMT**，腾讯只在「QMT 没有这只票 / 快照根本不存在」时兜底。
    故新鲜窗口放到 180 秒（盘中 WBO 每 5 秒刷新，正常远小于它；收盘后仍可用最后一份）。
    """
    global _TICK_JSON
    import json as _json
    p = os.path.join(ROOT, 'data', 'qmt_bridge', 'tick_export.json')
    try:
        mt = os.path.getmtime(p)
    except OSError:
        return {}
    now = time.time()
    if now - mt > max_age:
        return {}
    if _TICK_JSON and _TICK_JSON[0] == mt:
        return _TICK_JSON[1]
    try:
        doc = _json.load(io.open(p, encoding='utf-8'))
    except Exception:  # noqa: BLE001
        return {}
    ticks = doc.get('ticks') or {}
    _TICK_JSON = (mt, ticks)
    return ticks


_QMT_SRC_CACHE = {}


def _in_a_session():
    """A股交易时段（工作日 09:15~15:05）；非交易时段现价可用最近交易日收盘。"""
    import datetime as _dt
    now = _dt.datetime.now()
    if now.weekday() >= 5:
        return False
    hhmm = now.hour * 100 + now.minute
    return 915 <= hhmm <= 1505


def _qmt_live_map(max_age=180.0):
    """聚合 QMT 本地实时源（用户口径：**PC 所有数据 QMT 优先**）。

    按新鲜度/精度优先级：
      1. tick_export.json      —— QMT 逐票 get_full_tick 实时快照（盘中每 5s）
      2. market_snapshot.json  —— QMT 指数 + 观测股实时快照（每 ~10s）
      3. kline_export.json     —— QMT 当日日线 bar 的 close（仅 date==今天才算实时）
    返回 {code6: {price, pre_close, open, high, low, volume, src}}。
    """
    import datetime as _dt
    import io as _io
    import json as _json
    now = time.time()
    today = _dt.date.today().isoformat().replace("-", "")
    out = {}

    def _fresh(p, age):
        try:
            return now - os.path.getmtime(p) <= age
        except OSError:
            return False

    # 1) tick_export.json
    p_tick = os.path.join(ROOT, "data", "qmt_bridge", "tick_export.json")
    if _fresh(p_tick, max_age):
        try:
            doc = _json.load(_io.open(p_tick, encoding="utf-8"))
            for k, t in (doc.get("ticks") or {}).items():
                px = float(t.get("price") or 0)
                if px <= 0:
                    continue
                out["".join(ch for ch in str(k) if ch.isdigit())[-6:]] = {
                    "price": px, "pre_close": float(t.get("pre_close") or 0),
                    "open": float(t.get("open") or 0), "high": float(t.get("high") or px),
                    "low": float(t.get("low") or px), "volume": float(t.get("volume") or 0),
                    "src": "qmt_tick", "time": str(t.get("time") or "")}
        except Exception:  # noqa: BLE001
            pass

    # 2) market_snapshot.json（指数 index_XXXXXX / 个股 stock_XXXXXX）
    p_sn = os.path.join(ROOT, "data", "qmt_bridge", "market_snapshot.json")
    if _fresh(p_sn, max_age):
        try:
            doc = _json.load(_io.open(p_sn, encoding="utf-8"))
            for k, t in (doc.get("ticks") or {}).items():
                pass
            for k, v in doc.items():
                if not (k.startswith("index_") or k.startswith("stock_")) or not isinstance(v, dict):
                    continue
                px = float(v.get("last") or 0)
                if px <= 0:
                    continue
                c6 = "".join(ch for ch in k if ch.isdigit())[-6:]
                out.setdefault(c6, {
                    "price": px, "pre_close": float(v.get("pre_close") or 0),
                    "open": float(v.get("open") or 0), "high": float(v.get("high") or px),
                    "low": float(v.get("low") or px), "volume": float(v.get("volume") or 0),
                    "src": "qmt_snapshot"})
        except Exception:  # noqa: BLE001
            pass

    # 3) kline_export.json 当日 bar（交易时段严格 date==今天，绝不用旧收盘当实时价）
    # 2026-12-25：非交易时段（含凌晨/盘前/周末）用 QMT 最近交易日收盘，避免为拿收盘价
    # 走外网 rt_quote（首次 requests 导入+SSL 在后台线程持 GIL，切持仓页卡 1~2s）。
    p_ke = os.path.join(ROOT, "data", "qmt_bridge", "kline_export.json")
    in_sess = _in_a_session()
    if in_sess and _fresh(p_ke, max(600.0, max_age)):
        try:
            doc = _json.load(_io.open(p_ke, encoding="utf-8"))
            for k, arr in (doc.get("bars") or {}).items():
                if not arr:
                    continue
                last = arr[-1]
                d = str(last.get("date") or "").replace("-", "")
                if d != today:
                    continue
                px = float(last.get("close") or 0)
                if px <= 0:
                    continue
                c6 = str(k).split(".")[0][-6:]
                out.setdefault(c6, {
                    "price": px, "pre_close": 0.0,
                    "open": float(last.get("open") or 0), "high": float(last.get("high") or px),
                    "low": float(last.get("low") or px), "volume": float(last.get("volume") or 0),
                    "src": "qmt_kline_today"})
        except Exception:  # noqa: BLE001
            pass
    elif not in_sess:
        try:
            if os.path.isfile(p_ke) and now - os.path.getmtime(p_ke) <= 3 * 86400:
                doc = _json.load(_io.open(p_ke, encoding="utf-8"))
                for k, arr in (doc.get("bars") or {}).items():
                    if not arr:
                        continue
                    last = arr[-1]
                    px = float(last.get("close") or 0)
                    if px <= 0:
                        continue
                    c6 = str(k).split(".")[0][-6:]
                    out.setdefault(c6, {
                        "price": px, "pre_close": 0.0,
                        "open": float(last.get("open") or 0), "high": float(last.get("high") or px),
                        "low": float(last.get("low") or px), "volume": float(last.get("volume") or 0),
                        "src": "qmt_kline_last", "time": str(last.get("date") or "")})
        except Exception:  # noqa: BLE001
            pass
    return out


def rt_quote(codes):
    """codes: 6 位或 sh/sz/bj 前缀。返回 {归一代码: {...实时字段...}}。

    2026-12-13 性能改造（持仓页「刷新很慢」根因）：
      · requests.Session 复用 keep-alive —— 每次新建连接要重做 TLS+代理握手，
        实测 1.05s/次（走 HTTP_PROXY 时更明显），复用后 0.02s/次；
      · 进程内 TTL 缓存（默认 5s，可用 RT_QUOTE_TTL 调整）—— 同一轮页面刷新里
        做T/解套/账户/委托多处取价不重复打网络。
    返回值结构不变；失败时若仍有旧缓存则回旧价（UI 不至于空表）。
    """
    if isinstance(codes, str):
        codes = [codes]
    codes = [c for c in (codes or []) if c]
    if not codes:
        return {}

    now = time.time()
    ttl = _ttl()
    need, out = [], {}
    # 0) QMT 源优先（tick_export / market_snapshot / kline_export 当日）——用户强制口径
    if str(os.environ.get('QMT_TICK_FIRST', 'on')).strip().lower() not in ('0', 'off', 'false', 'no'):
        qm = _qmt_live_map()
        for c in codes:
            k = _norm(c)
            t = qm.get(k[-6:])
            if not t:
                continue
            px = float(t.get('price') or 0)
            if px <= 0:
                continue
            pre = float(t.get('pre_close') or 0)
            out[k] = {'name': '', 'price': px,
                      'pre_close': pre,
                      'open': float(t.get('open') or 0),
                      'high': float(t.get('high') or px),
                      'low': float(t.get('low') or px),
                      'volume': float(t.get('volume') or 0),
                      'amount': float(t.get('amount') or 0),
                      'chg_pct': ((px / pre - 1) * 100) if pre > 0 else 0.0,
                      'time': str(t.get('time') or ''), 'src': t.get('src', 'qmt')}
        out['_qmt_hits'] = len(out)
    with _LOCK:
        for c in codes:
            k = _norm(c)
            if k in out:            # QMT 已命中
                continue
            hit = _CACHE.get(k)
            if hit and (now - hit[0]) <= ttl:
                out[k] = hit[1]
            else:
                need.append(k)
    if not need:
        return out

    # 2026-12-25：requests / 外网校验延迟到真正需要联网才加载（QMT 已覆盖时零 import 开销）
    import requests
    from ingest.data_mode import check_live
    check_live("tencent")
    global _SESSION
    if _SESSION is None:
        _SESSION = requests.Session()
        _SESSION.headers.update({
            "User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"})
    sess = _SESSION

    url = "https://qt.gtimg.cn/q=" + ",".join(need)
    try:
        r = sess.get(url, timeout=_timeout())
        r.encoding = "gbk"
    except Exception as e:  # noqa: BLE001
        # 网络失败：能用旧价就先给旧价（附 _stale 计数），完全没缓存才报错
        with _LOCK:
            stale = {k: v[1] for k, v in _CACHE.items() if k in need}
        if stale:
            out.update(stale)
            out["_stale"] = len(stale)
            return out
        return {"_err": str(e)}

    parsed = {}
    for line in r.text.strip().split(";"):
        line = line.strip()
        if not line:
            continue
        code, d = _parse_line(line)
        if code and d:
            parsed[code] = d
    with _LOCK:
        for k, d in parsed.items():
            _CACHE[k] = (now, d)
        # 缓存裁剪，避免长跑进程无限增长
        if len(_CACHE) > 4000:
            keep = sorted(_CACHE.items(), key=lambda kv: -kv[1][0])[:2000]
            _CACHE.clear()
            _CACHE.update(dict(keep))
    for _k, _d in parsed.items():
        _d['src'] = 'tencent'
    out.update(parsed)
    return out


if __name__ == "__main__":
    import json
    print(json.dumps(rt_quote(sys.argv[1:]), ensure_ascii=False, indent=2))
