# -*- coding: utf-8 -*-
"""从今天开始用 QMT API 每日补全池 1m 分钟历史（2026-12-23）。

链路（全部走 QMT 内置策略 WBO 已有的 get_market_data2 API，无需重装策略）：
  PC 本脚本 step() → data/qmt_bridge/minute_history_request.json (status=pending, 每批 limit 只)
  → QMT WBO._fetch_minute_history 按批调 ContextInfo.context.get_market_data2(period='1m')
  → data/minute_history/YYYYMMDD.json（每只票当日 1m 全根，≥100 根才写）
  → PC 下批推进；收盘后当日全池分钟历史齐全，供「开盘30分钟→早盘/下午方向」时段 A/B。

用法：
  python smalltools/qmt/qmt_minute_backfill.py --step        # 推进一步（挂守护每轮调）
  python smalltools/qmt/qmt_minute_backfill.py --status      # 看今日补数进度
  python smalltools/qmt/qmt_minute_backfill.py --reset       # 重置今日队列（次日/补历史）
  python smalltools/qmt/qmt_minute_backfill.py --pool        # 备选池对应票插到队首优先补 1m
  python smalltools/qmt/qmt_minute_backfill.py --pool-only   # 队列只留备选池票（不补全池）
  python smalltools/qmt/qmt_minute_backfill.py --pool-status # 看备选池 1m 覆盖情况
  python smalltools/qmt/qmt_minute_backfill.py --codes 588170,002475
  python smalltools/qmt/qmt_minute_backfill.py --text "帮忙下载今天雷达top10的分时数据"
  python smalltools/qmt/qmt_minute_backfill.py --purge-st    # 清理备选池/分时里的 ST
"""
import argparse, datetime, json, os, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, 'smalltools')
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
BR = os.path.join(ROOT, 'data', 'qmt_bridge')
REQ = os.path.join(BR, 'minute_history_request.json')
HIST = os.path.join(ROOT, 'data', 'minute_history')
STATE = os.path.join(ROOT, 'data', 'cache', 'minute_backfill_state.json')
BATCH = 25          # 每轮 QMT 拉多少只（resonance_poll 70~140s，心跳 30s，小批不拖慢）


def _load(p, default=None):
    try:
        return json.load(open(p, encoding='utf-8'))
    except Exception:  # noqa: BLE001
        return default


def _dump(p, obj):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + '.tmp'
    json.dump(obj, open(tmp, 'w', encoding='utf-8'), ensure_ascii=False)
    os.replace(tmp, p)


def _is_excluded(c):
    try:
        from tools import name_filter as NF
        return NF.is_excluded_code(c)
    except Exception:  # noqa: BLE001
        return False


def all_codes():
    """全池 QMT 码（000001.SZ 格式）：kline_export 884 只 + 持仓兜底。"""
    out = []
    seen = set()

    def add(c):
        c = str(c or '').strip().upper()
        if '.' not in c:
            d = ''.join(ch for ch in c if ch.isdigit())[-6:]
            if len(d) != 6:
                return
            c = d + ('.SH' if d[0] in '569' else ('.BJ' if d[0] in '48' else '.SZ'))
        # ST / *ST / PT / 退市一律不补（含已退市 ST亿利 600277，QMT 永远返回 n=0）
        if _is_excluded(c):
            return
        if c not in seen:
            seen.add(c)
            out.append(c)

    for fn in ('kline_export.json', 'qmt_kline_store.json'):
        d = _load(os.path.join(BR, fn)) or {}
        for k in (d.get('bars') or {}).keys():
            add(k)
    for h in (_load(os.path.join(ROOT, 'data', 'holdings.json'), []) or []):
        add(h.get('code'))
    return out


def _qmt_code(raw):
    """任意写法 -> QMT 000001.SZ / 600000.SH / 430047.BJ。"""
    c = str(raw or '').strip().upper()
    if '.' in c:
        b, suf = c.rsplit('.', 1)
        d = ''.join(ch for ch in b if ch.isdigit())[-6:]
        if len(d) == 6 and suf in ('SH', 'SZ', 'BJ'):
            return d + '.' + suf
        c = d
    else:
        c = ''.join(ch for ch in c if ch.isdigit())[-6:]
    if len(c) != 6:
        return ''
    if c[0] in '569':
        return c + '.SH'
    if c[0] in '48':
        return c + '.BJ'
    return c + '.SZ'


def _first_json(rels):
    for rel in rels:
        p = os.path.join(ROOT, rel)
        if os.path.exists(p):
            d = _load(p)
            if d is not None:
                return d
    return None


def pool_codes(include_cloud=True):
    """备选池对应票（与 AutoQuant/ui/gui/watchlist_tab.py::_build_pool_rows 同口径）。

    覆盖：核心龙头 + 中盘 + ETF每板块top10 + 关注/实仓 + 2008起强势股 + 近期涨停回调
          + 热门股/ETF热门 + 手机云同步 AI精选/自选 + 本机持仓；
    ST/*ST/PT/退 按 name_filter 单点总闸剔除。
    """
    out, seen = [], set()

    def add(c):
        if isinstance(c, dict):
            c = c.get('code') or c.get('stock_code')
        q = _qmt_code(c)
        if not q or _is_excluded(q):
            return
        if q not in seen:
            seen.add(q)
            out.append(q)

    cand = _first_json(['data/picks/candidate_universe.json',
                        'app/src/main/assets/data/candidate_universe.json']) or {}
    for x in (cand.get('leaders') or []):
        for c in (x.get('codes') or []):
            add(c)
    for c in (cand.get('midcap') or []):
        add(c)
    for codes in (cand.get('etf_top10') or {}).values():
        for c in (codes or [])[:10]:
            add(c)
    for c in (cand.get('watch') or []):
        add(c)
    for c in (cand.get('holdings') or []):
        add(c)

    strong = _first_json(['app/src/main/assets/data/strong_leaders_since2008.json',
                          'data/picks/strong_leaders_since2008.json']) or {}
    for x in (strong.get('rows') or []):
        add(x)
    pull = _first_json(['app/src/main/assets/data/recent_limit_pullback.json',
                        'data/picks/recent_limit_pullback.json']) or {}
    for x in (pull.get('rows') or []):
        add(x)
    for rel in ('data/picks/hot_stock_pool.json', 'app/src/main/assets/data/hot_stock_pool.json',
                'data/picks/hot_sector_pool.json', 'app/src/main/assets/data/hot_sector_pool.json'):
        d = _load(os.path.join(ROOT, rel)) or {}
        for c in (d.get('stocks') or {}).keys():
            add(c)

    for h in (_load(os.path.join(ROOT, 'data', 'holdings.json'), []) or []):
        add(h.get('code'))

    if include_cloud:
        import glob as _glob
        mirrors = sorted(_glob.glob(os.path.join(ROOT, 'smalltools', 'records', 'cloud', 'phone_*', 'data.json')))
        if mirrors:
            cd = _load(mirrors[-1]) or {}
            for r in (cd.get('ai_selected_stock') or []):
                add(r.get('stock_code') if isinstance(r, dict) else r)
            for r in (cd.get('user_watchlist') or []):
                add(r.get('stock_code') if isinstance(r, dict) else r)
    return out


def priority_pool(only=False):
    """把备选池代码插到今日补数队首（或设为唯一队列），由现有 watchdog + WBO 链路消费。

    不新建请求文件、不改 WBO.py，因此不需要重启 QMT 或守护；下一轮 step() 即生效。
    """
    today = time.strftime('%Y%m%d')
    st = _load(STATE) or {'date': today, 'done': [], 'batch': 0, 'retries': {}}
    if st.get('date') != today:
        st = {'date': today, 'done': [], 'batch': 0, 'retries': {},
              'started_at': time.strftime('%Y-%m-%d %H:%M:%S')}
    pool = pool_codes()
    pset = set(pool)
    done = [c for c in (st.get('done') or []) if not _is_excluded(c)]
    oldq = [c for c in (st.get('queue') or []) if not _is_excluded(c)]
    if only:
        queue = [c for c in pool if c not in done]
        st['done'] = [c for c in done if c in pset]
    else:
        head = [c for c in pool if c not in done and c not in set(oldq)]
        queue = head + [c for c in oldq if c not in pset or c in done]
        queue = [c for c in queue if c not in done]
    st['date'], st['queue'] = today, queue
    st['pool_n'] = len(pool)
    st['pool_dispatched_at'] = time.strftime('%Y-%m-%d %H:%M:%S')
    st.setdefault('retries', {})
    for c in pool:
        st['retries'].pop(c, None)     # 备选池票给满 2 次重试
    _dump(STATE, st)
    return {'action': 'pool_priority', 'only': bool(only), 'pool_n': len(pool),
            'queue_n': len(queue), 'done_n': len(st['done']),
            'head': queue[:8], 'target_day': _target_day()}


def _jsonl_rows(path, limit=None):
    """轻量读 JSONL（只读尾部/前 N 行，避免整文件内存）。"""
    import glob as _glob
    if os.path.isdir(path):
        fs = sorted(_glob.glob(os.path.join(path, "*.jsonl")))
        path = fs[-1] if fs else ""
    if not path or not os.path.exists(path):
        return []
    lines = open(path, encoding="utf-8", errors="replace").read().splitlines()
    if limit and len(lines) > limit:
        lines = lines[-limit:]
    out = []
    for l in lines:
        try:
            out.append(json.loads(l))
        except Exception:  # noqa: BLE001
            pass
    return out


def _source_codes(source, day_hint=None):
    """按自然语言识别出的来源取代码集合（一律经 _qmt_code + ST 总闸）。"""
    out = []

    def add(c):
        q = _qmt_code(c)
        if q and not _is_excluded(q):
            out.append(q)

    if source == "radar":
        rows = _jsonl_rows(os.path.join(ROOT, "data", "radar_top10_hist.jsonl"), limit=1)
        if day_hint:
            allr = _jsonl_rows(os.path.join(ROOT, "data", "radar_top10_hist.jsonl"))
            rows = [r for r in allr if str(r.get("date") or "").replace("-", "") == day_hint] or rows
        for r in rows:
            for it in (r.get("items") or []):
                add(it.get("code") if isinstance(it, dict) else it)
    elif source == "auction":
        import glob as _glob
        base = os.path.join(ROOT, "data", "auction_leaders")
        fs = sorted(p for p in _glob.glob(os.path.join(base, "*.jsonl"))
                    if not os.path.basename(p).startswith("leaders_history"))
        target = (day_hint[:4] + "-" + day_hint[4:6] + "-" + day_hint[6:]) if day_hint else ""
        picked = [p for p in fs if target and target in os.path.basename(p)] or fs[-1:]
        rows = _jsonl_rows(picked[0]) if picked else []
        # 竞价龙头榜按 score 降序取前 10（不是当日全量快照 50 只）
        rows = sorted(rows, key=lambda r: -float(r.get("score") or 0))[:10]
        for r in rows:
            add(r.get("code") or r.get("qmt_code"))
    elif source == "dividend":
        for rel in ("data/picks/dividend_watch.json", "data/picks/dividend_selection.json"):
            d = _load(os.path.join(ROOT, rel)) or {}
            for r in (d.get("rows") or d.get("picks") or []):
                add(r.get("code"))
    elif source == "holdings":
        for h in (_load(os.path.join(ROOT, "data", "holdings.json"), []) or []):
            add(h.get("code"))
        d = _load(os.path.join(ROOT, "data", "_qmt_live_positions.json")) or {}
        for p in (d.get("positions") or []):
            add(p.get("code"))
    elif source == "pool":
        return pool_codes()
    elif source == "all":
        return all_codes()
    elif source == "strong":
        d = _first_json(["app/src/main/assets/data/strong_leaders_since2008.json",
                         "data/picks/strong_leaders_since2008.json"]) or {}
        for r in (d.get("rows") or []):
            add(r)
    elif source == "pullback":
        d = _first_json(["app/src/main/assets/data/recent_limit_pullback.json",
                         "data/picks/recent_limit_pullback.json"]) or {}
        for r in (d.get("rows") or []):
            add(r)
    elif source == "hot":
        for rel in ("data/picks/hot_stock_pool.json", "data/picks/hot_sector_pool.json"):
            d = _load(os.path.join(ROOT, rel)) or {}
            for c in (d.get("stocks") or {}).keys():
                add(c)
    # 去重保序
    seen, res = set(), []
    for c in out:
        if c not in seen:
            seen.add(c)
            res.append(c)
    return res


def parse_request(text):
    """解析「用户想要的个股 / 描述文本」→ (codes, sources, day_hint)。

    支持：
      · 直接代码：588170,002475 / sh588170 600000 / 588170 与 002475
      · 描述文本：帮忙下载今天雷达top10的分时数据 / 下载今天竞价龙头 / 备选池 / 高息 / 持仓 / 全池
      · 日期：今天 / 昨天 / YYYYMMDD
    """
    import re
    t = str(text or "").strip()
    codes = []

    def add(c):
        q = _qmt_code(c)
        if q and not _is_excluded(q) and q not in codes:
            codes.append(q)

    for m in re.finditer(r"(?:(?:sh|sz|bj)\s*)?(\d{6})(?:\.(?:SH|SZ|BJ))?", t, re.I):
        add(m.group(0))
    sources = []
    pairs = [
        ("radar", ("雷达top10", "雷达 TOP10", "雷达top", "雷达")),
        ("auction", ("竞价龙头", "集合竞价", "竞价")),
        ("dividend", ("高息", "红利", "股息")),
        ("holdings", ("持仓", "实仓", "实盘")),
        ("pool", ("备选池", "候选池", "股票池")),
        ("strong", ("强势股",)),
        ("pullback", ("涨停回调", "回调")),
        ("hot", ("热门股", "热门成分")),
        ("all", ("全池", "全部")),
    ]
    for key, kws in pairs:
        if any(k in t for k in kws):
            sources.append(key)
    day_hint = ""
    m = re.search(r"(20\d{6})", t)
    if m:
        day_hint = m.group(1)
    elif "昨天" in t or "昨日" in t:
        day_hint = (datetime.date.today() - datetime.timedelta(days=1)).strftime("%Y%m%d")
    elif "今天" in t or "今日" in t:
        day_hint = datetime.date.today().strftime("%Y%m%d")
    return codes, sources, day_hint


def request_codes(text="", codes_str="", only=False):
    """按用户输入（代码或描述文本）取并插队首；ST 一律不过队列。"""
    codes, sources, day_hint = parse_request(text)
    for c in str(codes_str or "").replace("，", ",").replace(" ", ",").split(","):
        if c.strip():
            q = _qmt_code(c)
            if q and not _is_excluded(q) and q not in codes:
                codes.append(q)
    for s in sources:
        for c in _source_codes(s, day_hint or None):
            if c not in codes:
                codes.append(c)
    codes = [c for c in codes if not _is_excluded(c)]
    if not codes:
        return {"ok": False, "msg": "未识别到代码或来源（试试：588170 或「安装今天雷达top10的分时数据」）"}
    today = time.strftime("%Y%m%d")
    st = _load(STATE) or {'date': today, 'done': [], 'batch': 0, 'retries': {}}
    if st.get('date') != today:
        st = {'date': today, 'done': [], 'batch': 0, 'retries': {},
              'started_at': time.strftime('%Y-%m-%d %H:%M:%S')}
    done = set(st.get('done') or [])
    oldq = [c for c in (st.get('queue') or []) if not _is_excluded(c)]
    if only:
        queue = [c for c in codes if c not in done]
        st['done'] = [c for c in (st.get('done') or []) if c in set(codes)]
    else:
        queue = [c for c in codes if c not in done] + [c for c in oldq if c not in set(codes) and c not in done]
    st['date'], st['queue'] = today, queue
    st['last_request'] = {"text": text, "codes_str": codes_str, "sources": sources,
                          "day_hint": day_hint, "n": len(codes), "ts": time.strftime("%Y-%m-%d %H:%M:%S")}
    st.setdefault('retries', {})
    for c in codes:
        st['retries'].pop(c, None)
    _dump(STATE, st)
    return {"ok": True, "action": "request", "sources": sources, "day_hint": day_hint,
            "n": len(codes), "queue_n": len(queue), "codes": codes[:20], "target_day": _target_day()}


def purge_st():
    """从备选池来源与分钟历史里删除 ST/*ST/PT/退 记录（总闸兜底）。"""
    removed = {}
    names = None
    try:
        from tools import name_filter as NF
        names = NF.load_names()
    except Exception:  # noqa: BLE001
        pass
    # 分钟历史：删除 ST 票的 bars
    import glob as _glob
    for p in sorted(_glob.glob(os.path.join(HIST, "*.json"))):
        d = _load(p)
        if not isinstance(d, dict) or not isinstance(d.get("bars"), dict):
            continue
        bad = [c for c in (d["bars"] or {}).keys() if _is_excluded(c)]
        if bad:
            for c in bad:
                d["bars"].pop(c, None)
            _dump(p, d)
            removed[os.path.basename(p)] = bad
    # 队列与请求
    for p in (STATE, REQ):
        d = _load(p)
        if not isinstance(d, dict):
            continue
        changed = False
        for key, val in (("queue", list), ("codes", list), ("done", list)):
            if isinstance(d.get(key), list):
                clean = [c for c in d[key] if not _is_excluded(c)]
                if len(clean) != len(d[key]):
                    d[key] = clean
                    changed = True
        if changed:
            _dump(p, d)
            removed[os.path.basename(p)] = True
    return {"ok": True, "removed": removed, "names_loaded": len(names or {})}


def pool_status():
    day = _target_day()
    pool = pool_codes()
    bars = (_load(os.path.join(HIST, day + '.json')) or {}).get('bars') or {}
    st = _load(STATE) or {}
    have = [c for c in pool if len(bars.get(c) or []) >= 100]
    miss = [c for c in pool if c not in set(have)]
    return {'target_day': day, 'pool_n': len(pool), 'covered': len(have),
            'cover_pct': round(100.0 * len(have) / max(1, len(pool)), 1),
            'missing': len(miss), 'missing_sample': miss[:10],
            'in_queue': len([c for c in miss if c in set(st.get('queue') or [])]),
            'req_status': (_load(REQ) or {}).get('status')}


def _last_trading_day():
    """从分片 meta.json 读最近交易日（轻量，不加载 400MB 全库）。"""
    try:
        meta = _load(os.path.join(ROOT, 'data', 'kline_shards', 'meta.json')) or {}
        dates = [v.get('last') for v in (meta.get('codes') or {}).values()
                 if isinstance(v, dict) and v.get('last')]
        if dates:
            return max(dates).replace('-', '')
    except Exception:  # noqa: BLE001
        pass
    return time.strftime('%Y%m%d')


def _target_day():
    """周末/节假日 QMT count=240 返回最近交易日 1m，故请求日要对齐最近交易日；
    否则 start=today 会把全部 K 线滤掉（实测 37 批×25 只全部 n=0）。
    """
    today = time.strftime('%Y%m%d')
    if datetime.date.today().weekday() < 5:
        return today
    last = _last_trading_day()
    return last if last and last <= today else today


def status():
    today = time.strftime('%Y%m%d')
    day = _target_day()
    st = _load(STATE) or {}
    req = _load(REQ) or {}
    day_file = os.path.join(HIST, day + '.json')
    bars = (_load(day_file) or {}).get('bars') or {}
    return {
        'date': today, 'target_day': day,
        'queue_total': len(st.get('queue') or []),
        'done': len(st.get('done') or []), 'batch': st.get('batch'),
        'req_status': req.get('status'), 'req_n': req.get('n'),
        'today_minute_stocks': len(bars),
        'today_minute_bars': sum(len(v) for v in bars.values()),
    }


def step(batch=BATCH):
    """推进一步：初始化今日队列 / 收上一批 / 发下一批 pending。"""
    today = time.strftime('%Y%m%d')
    day = _target_day()
    st = _load(STATE) or {}
    if st.get('date') != today:
        st = {'date': today, 'queue': all_codes(), 'done': [], 'batch': 0,
              'started_at': time.strftime('%Y-%m-%d %H:%M:%S')}
        req = {'status': 'done'}   # 让下面先发第一批
    else:
        req = _load(REQ) or {}
    queue = st.setdefault('queue', [])
    done = st.setdefault('done', [])
    if req.get('status') == 'pending':
        return {'action': 'wait', 'batch': st.get('batch'), 'pending': (req.get('codes') or [])[:3]}

    # 上一批 done → 只把真正落盘 >=100 根的票标记完成；未落盘放回队首重试（最多 2 次）
    if st.get('batch') and req.get('status') == 'done':
        b = req.get('codes') or []
        req_day = str(req.get('start') or day).replace('-', '')
        bars = (_load(os.path.join(HIST, req_day + '.json')) or {}).get('bars') or {}
        ok = [c for c in b if len(bars.get(c) or []) >= 100]
        miss = [c for c in b if c not in ok]
        for c in ok:
            if c not in done:
                done.append(c)
        retries = st.setdefault('retries', {})
        miss = [c for c in miss if retries.get(c, 0) < 2]
        for c in miss:
            retries[c] = retries.get(c, 0) + 1
        queue = miss + [c for c in queue if c not in done and c not in miss]
        queue = [c for c in queue if not _is_excluded(c)]
        st['queue'], st['done'] = queue, done

    if not queue:
        st['finished_at'] = time.strftime('%Y-%m-%d %H:%M:%S')
        _dump(STATE, st)
        return {'action': 'complete', 'done': len(done)}

    cur = queue[:batch]
    new_req = {
        'status': 'pending', 'ts': time.strftime('%Y-%m-%d %H:%M:%S'),
        'codes': cur, 'start': day, 'end': day,
        'limit': batch, 'period': '1m', 'batch': (st.get('batch') or 0) + 1,
        'note': '全池 1m 分钟历史滚动补数（QMT get_market_data2；周末补最近交易日）',
    }
    _dump(REQ, new_req)
    st['batch'] = new_req['batch']
    st['last_dispatch'] = new_req['ts']
    _dump(STATE, st)
    return {'action': 'dispatch', 'batch': new_req['batch'], 'target_day': day,
            'n': len(cur), 'remain': len(queue) - len(cur), 'codes': cur[:3]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--step', action='store_true')
    ap.add_argument('--status', action='store_true')
    ap.add_argument('--reset', action='store_true')
    ap.add_argument('--pool', action='store_true')
    ap.add_argument('--pool-only', action='store_true')
    ap.add_argument('--pool-status', action='store_true')
    ap.add_argument('--codes', default='', help='指定个股代码（逗号/空格分隔）')
    ap.add_argument('--text', default='', help='自然语言描述，如「帮忙下载今天雷达top10的分时数据」')
    ap.add_argument('--dry', action='store_true', help='只解析不写队列')
    ap.add_argument('--purge-st', action='store_true', help='清理备选池/分时历史中的 ST')
    ap.add_argument('--batch', type=int, default=BATCH)
    ap.add_argument('--history-start', default='', help='历史 1m 补数起始日 YYYYMMDD（配 --history-end）')
    ap.add_argument('--history-end', default='', help='历史 1m 补数结束日 YYYYMMDD')
    ap.add_argument('--from-ambush', action='store_true', help='历史补数代码取 PC 备选池埋伏名单')
    a = ap.parse_args()
    if a.history_start:
        codes = []
        if a.from_ambush:
            try:
                _ad = json.load(open(os.path.join(ROOT, 'data', 'picks', 'resonance_ambush.json'), encoding='utf-8'))
                for _g in (_ad.get('groups') or []):
                    for _h in (_g.get('hits') or []):
                        _q = _qmt_code(_h.get('code') or '')
                        if _q and not _is_excluded(_q) and _q not in codes:
                            codes.append(_q)
            except Exception:
                pass
        if not codes:
            codes = [_qmt_code(c) for c in str(a.codes or '').replace('，', ',').replace(' ', ',').split(',')]
            codes = [c for c in codes if c and not _is_excluded(c)]
        if not codes:
            print('历史补数无有效代码（--from-ambush 或 --codes）')
            return
        _req = {
            'status': 'pending', 'ts': time.strftime('%Y-%m-%d %H:%M:%S'),
            'codes': codes[:int(a.batch)], 'start': a.history_start,
            'end': a.history_end or time.strftime('%Y%m%d'),
            'limit': len(codes[:int(a.batch)]), 'period': '1m',
            'download': True, 'batch': 'history',
            'note': 'PC 备选池埋伏分时回测：QMT download_history_data + 区间 get_market_data2 补历史1m',
        }
        _dump(REQ, _req)
        print(json.dumps({'dispatched': len(_req['codes']), 'total': len(codes),
                          'start': _req['start'], 'end': _req['end'], 'download': True},
                         ensure_ascii=False))
        return
    if a.purge_st:
        print(json.dumps(purge_st(), ensure_ascii=False, indent=1))
        return
    if a.codes or a.text:
        if a.dry:
            c, s, d = parse_request(a.text)
            for raw in str(a.codes or "").replace("，", ",").replace(" ", ",").split(","):
                q = _qmt_code(raw)
                if q and not _is_excluded(q) and q not in c:
                    c.append(q)
            print(json.dumps({"codes": c, "sources": s, "day_hint": d,
                              "resolved": _source_codes(s[0], d or None) if len(s) == 1 and c == [] else []},
                             ensure_ascii=False, indent=1))
            return
        print(json.dumps(request_codes(a.text, a.codes), ensure_ascii=False, indent=1))
        return
    if a.reset:
        if os.path.exists(STATE):
            os.remove(STATE)
        print('已重置今日补数队列')
        return
    if a.pool or a.pool_only:
        print(json.dumps(priority_pool(only=a.pool_only), ensure_ascii=False, indent=1))
        return
    if a.pool_status:
        print(json.dumps(pool_status(), ensure_ascii=False, indent=1))
        return
    if a.status:
        print(json.dumps(status(), ensure_ascii=False, indent=1))
        return
    print(json.dumps(step(a.batch), ensure_ascii=False))


if __name__ == '__main__':
    main()
