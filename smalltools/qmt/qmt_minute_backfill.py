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
"""
import argparse, json, os, sys, time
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


def status():
    today = time.strftime('%Y%m%d')
    st = _load(STATE) or {}
    req = _load(REQ) or {}
    day_file = os.path.join(HIST, today + '.json')
    bars = (_load(day_file) or {}).get('bars') or {}
    return {
        'date': today, 'queue_total': len(st.get('queue') or []),
        'done': len(st.get('done') or []), 'batch': st.get('batch'),
        'req_status': req.get('status'), 'req_n': req.get('n'),
        'today_minute_stocks': len(bars),
        'today_minute_bars': sum(len(v) for v in bars.values()),
    }


def step(batch=BATCH):
    """推进一步：初始化今日队列 / 收上一批 / 发下一批 pending。"""
    today = time.strftime('%Y%m%d')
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

    # 上一批 done → 标记完成
    if st.get('batch') and req.get('status') == 'done':
        b = req.get('codes') or []
        for c in b:
            if c not in done:
                done.append(c)
        queue = [c for c in queue if c not in done]
        st['queue'], st['done'] = queue, done

    if not queue:
        st['finished_at'] = time.strftime('%Y-%m-%d %H:%M:%S')
        _dump(STATE, st)
        return {'action': 'complete', 'done': len(done)}

    cur = queue[:batch]
    new_req = {
        'status': 'pending', 'ts': time.strftime('%Y-%m-%d %H:%M:%S'),
        'codes': cur, 'start': today, 'end': today,
        'limit': batch, 'period': '1m', 'batch': (st.get('batch') or 0) + 1,
        'note': '每日全池 1m 分钟历史滚动补数（QMT get_market_data2）',
    }
    _dump(REQ, new_req)
    st['batch'] = new_req['batch']
    st['last_dispatch'] = new_req['ts']
    _dump(STATE, st)
    return {'action': 'dispatch', 'batch': new_req['batch'], 'n': len(cur),
            'remain': len(queue) - len(cur), 'codes': cur[:3]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--step', action='store_true')
    ap.add_argument('--status', action='store_true')
    ap.add_argument('--reset', action='store_true')
    ap.add_argument('--batch', type=int, default=BATCH)
    a = ap.parse_args()
    if a.reset:
        if os.path.exists(STATE):
            os.remove(STATE)
        print('已重置今日补数队列')
        return
    if a.status:
        print(json.dumps(status(), ensure_ascii=False, indent=1))
        return
    print(json.dumps(step(a.batch), ensure_ascii=False))


if __name__ == '__main__':
    main()
