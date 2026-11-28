# -*- coding: utf-8 -*-
"""QMT 全景状态汇总（2026-11-28）：CLI + exe UI 单一事实源。

把此前要靠多条命令/翻日志才能看到的信息收敛成一个 status dict：
  · QMT 策略版本 banner / 日志心跳 / 最近关键工作（KLINE_EXPORT / MINUTE_EXPORT /
    POSITIONS_EXPORT / QMT_HIST / SUBMIT / PASSORDER / DEAL）
  · 历史全历史导出进度 qmt_kline_store.json（只数/日期范围/根数）
  · 桥接文件新鲜度（orders/fills/kline_export/heartbeat/sim_positions）
  · 模拟盘对账（已报未成交 / 已成交）
  · 数据源开关 DATA_SOURCE 当前档位

用法：
  python smalltools/_qmt_status.py            # 终端表格
  python smalltools/_qmt_status.py --json     # 机器可读（exe UI 调用）
"""
from __future__ import print_function
import argparse, datetime, glob, io, json, os, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BR = os.path.join(ROOT, 'data', '_qmt_bridge')
sys.path.insert(0, HERE)
QMT_LOG_GLOB = r'D:\QMT\userdata\log\XtClient_FormulaOutput_*.log'

KEYWORDS = ('QMT_HIST', 'KLINE_EXPORT', 'MINUTE_EXPORT', 'POSITIONS_EXPORT',
            'HISTORY_EXPORT', 'WBO_BUILD', 'SUBMIT', 'SUBMIT_RESULT',
            'PASSORDER', 'DEAL', 'BLOCKED', 'FINANCIAL_EXPORT', 'EXTENDED_EXPORT')


def _jload(p, default=None):
    try:
        return json.load(io.open(p, encoding='utf-8'))
    except Exception:
        return {} if default is None else default


def _age(ts):
    try:
        return round(time.time() - float(ts), 1)
    except Exception:
        return None


def _fmt_time(ts):
    try:
        return datetime.datetime.fromtimestamp(float(ts)).strftime('%Y-%m-%d %H:%M:%S')
    except Exception:
        return '-'


def collect():
    out = {}

    # 1. DATA_SOURCE 档位（2026-11-29：周末backup显式标注，避免误判为QMT在线）
    out['data_source'] = os.environ.get('DATA_SOURCE', 'AUTO').upper()
    out['weekend_backup'] = os.environ.get('QMT_WEEKEND_BACKUP', '0').strip().lower() in ('1','true','yes','on')

    # 2. 桥接文件新鲜度
    files = {}
    for name in ('live_heartbeat.json', 'orders.json', 'fills.json', 'kline_export.json',
                 'minute_export.json', 'positions_export.json', 'sim_positions.json',
                 'kline_history_request.json', 'qmt_kline_store.json'):
        p = os.path.join(BR, name)
        if not os.path.isfile(p):
            files[name] = {'exists': False, 'size': 0, 'mtime': '-', 'age_min': None}
            continue
        doc = _jload(p, {})
        ts = doc.get('ts') if isinstance(doc, dict) else None
        if ts is None:
            ts = os.path.getmtime(p)
        age = _age(ts)
        files[name] = {'exists': True, 'size': os.path.getsize(p),
                       'mtime': _fmt_time(os.path.getmtime(p)),
                       'age_min': round(age / 60, 1) if age is not None else None}
    out['bridge_files'] = files

    hb = _jload(os.path.join(BR, 'live_heartbeat.json'), {})
    out['heartbeat'] = {'live': bool(hb.get('live')), 'sim': bool(hb.get('sim')),
                        'account': hb.get('account'), 'age_sec': _age(hb.get('ts')),
                        'time': _fmt_time(hb.get('ts'))}

    # 3. 历史导出进度
    req = _jload(os.path.join(BR, 'kline_history_request.json'), {})
    qp = os.path.join(BR, 'qmt_kline_store.json')
    qdoc = _jload(qp, {}) if os.path.isfile(qp) else {}
    qbars = qdoc.get('bars') or {}
    good = [(c, len(v)) for c, v in qbars.items() if len(v) >= 20]
    out['history'] = {
        'req_status': req.get('status'), 'req_total': len(req.get('codes') or []) or req.get('n'),
        'exported': len(good), 'bars_median': sorted(v for _, v in good)[len(good)//2] if good else 0,
        'first_date': min((v[0].get('date', '') for v in qbars.values() if v), default='-'),
        'last_date': max((v[-1].get('date', '') for v in qbars.values() if v), default='-'),
        'exists': os.path.isfile(qp),
    }

    # 4. 模拟盘对账
    try:
        import _qmt_sim_audit as QA
        audit_doc = QA.parse_qmt_logs()  # 只取 QMT 日志 passorder，避免写文件
        out['sim'] = {'passorder_total': len(audit_doc),
                      'sim_positions': len((_jload(os.path.join(BR, 'sim_positions.json'), {}).get('positions') or {}))}
        out['sim']['last_orders'] = [
            {'time': e['time'], 'code': e['code'], 'price': e['price'], 'qty': e['qty']}
            for e in audit_doc[-5:]]
    except Exception as e:
        out['sim'] = {'error': str(e)}

    # 5. QMT 日志关键工作（当天 + 昨天兜底）
    logs = sorted(glob.glob(QMT_LOG_GLOB))[-2:]
    counts = {}
    recent = []
    last_mtime = 0
    banner = '-'
    for p in logs:
        try:
            last_mtime = max(last_mtime, os.path.getmtime(p))
            lines = io.open(p, encoding='utf-8', errors='ignore').read().splitlines()
        except Exception:
            continue
        for ln in lines:
            if 'output = [StockAnalysis]' in ln or '[StockAnalysis]' in ln:
                for kw in KEYWORDS:
                    if '[' + kw + ']' in ln:
                        counts[kw] = counts.get(kw, 0) + 1
                if 'WBO_BUILD' in ln:
                    banner = ln.split('WBO_BUILD]', 1)[-1].strip()
                if any('[' + kw + ']' in ln for kw in ('QMT_HIST', 'DEAL', 'SUBMIT', 'PASSORDER', 'BLOCKED')):
                    recent.append(ln.split('output = ', 1)[-1][:160])
    out['log'] = {'file': os.path.basename(logs[-1]) if logs else '-',
                  'last_mtime': _fmt_time(last_mtime), 'age_min': round((time.time()-last_mtime)/60, 1) if last_mtime else None,
                  'banner': banner, 'counts': counts, 'recent': recent[-12:]}
    return out


def show(d):
    print('=== QMT 全景状态 ===')
    print('数据源 DATA_SOURCE = %s' % d['data_source'])
    hb = d['heartbeat']
    print('心跳: live=%s sim=%s account=%s age=%ss @%s' % (
        hb['live'], hb['sim'], hb['account'], hb['age_sec'], hb['time']))
    lg = d['log']
    print('策略版本: %s' % lg['banner'])
    print('日志: %s 最后更新 %s (%.1f分钟前)' % (lg['file'], lg['last_mtime'], lg['age_min'] or 0))
    print('关键工作计数: %s' % ', '.join('%s=%d' % (k, v) for k, v in sorted(lg['counts'].items())))
    hs = d['history']
    print('全历史导出: status=%s %d/%d 只 | 中位%d根 | %s~%s | 文件=%s' % (
        hs['req_status'], hs['exported'], hs['req_total'], hs['bars_median'],
        hs['first_date'], hs['last_date'], hs['exists']))
    sm = d['sim']
    print('模拟盘: QMT日志passorder %s 次 | 台账持仓 %s 只' % (sm.get('passorder_total'), sm.get('sim_positions')))
    print('--- 桥接文件 ---')
    for n, info in d['bridge_files'].items():
        print('  %-28s %8d B  %s (%.1f分钟前)' % (
            n, info['size'], info['mtime'] or '-', info['age_min'] or 0))
    if lg['recent']:
        print('--- 最近关键日志 ---')
        for ln in lg['recent']:
            print('  ' + ln[:150])


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--json', action='store_true')
    a = ap.parse_args()
    d = collect()
    if a.json:
        print(json.dumps(d, ensure_ascii=False, indent=1))
    else:
        show(d)
