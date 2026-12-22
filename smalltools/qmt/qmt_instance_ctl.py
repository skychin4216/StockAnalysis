# -*- coding: utf-8 -*-
"""QMT 客户端 / 策略实例运维（2026-12-06，UI 不可操作时的兜底通道）。

背景：模型交易里反复启停会留下一堆 reqid，QMT 日志刷
`subscribeQuote, formula instance not found`，UI 点「停止」对它们无效；
同时 QMT 的 `.py` 策略文件是客户端自己加密的，PC 直接改写会破坏公式。
`xtquant` SDK 与本仓 `WBO_Meta.py` 的 111 条 API 探测里都没有「从 PC 侧
停止运行中策略」的接口 → **唯一不依赖 QMT UI 的清理方式 = 重启客户端**。
`D:\\QMT\\config\\indexUserConfig.xml` 里 WBO / WBO_Meta 都是
`startupAutorun="1"`，重启后会自动各起一个干净实例。

安全口径：
  · 默认只做状态盘点 / 打印计划，**不改任何东西**；
  · `--apply` 才真正结束并（可选）重启 `XtItClient.exe`，会断开交易连接并需重登；
  · 交易日 09:15~15:05 内拒绝执行，除非显式 `--force`；
  · 执行前打印未消费订单 / 心跳 age / 开机自启状态，避免盲重启。

用法（实例运维）：
  python smalltools/qmt/qmt_instance_ctl.py                 # = --status
  python smalltools/qmt/qmt_instance_ctl.py --status --json
  python smalltools/qmt/qmt_instance_ctl.py --restart       # 只打印计划（dry-run）
  python smalltools/qmt/qmt_instance_ctl.py --stop-only     # 只打印「仅停止」计划
  python smalltools/qmt/qmt_instance_ctl.py --restart --apply --wait 90
  python smalltools/qmt/qmt_instance_ctl.py --stop-only --apply --force

用法（模型周期，配置为 D:\\QMT\\config\\indexUserConfig.xml 的 peroid 秒数）：
  python smalltools/qmt/qmt_instance_ctl.py --show-period
  python smalltools/qmt/qmt_instance_ctl.py --set-period WBO_Meta 1d       # 只预览
  python smalltools/qmt/qmt_instance_ctl.py --set-period WBO_Meta 1d --apply --wait 90
  python smalltools/qmt/qmt_instance_ctl.py --set-period WBO_Meta 1m --apply --wait 90
  可选周期：1m=60 / 5m=300 / 15m=900 / 30m=1800 / 60m=3600 / 1d=86400 / 1w=604800
  ⚠ 改周期只能在客户端停止时写（QMT 退出会覆写配置），所以 --set-period --apply
    固定走「停 → 改配置(带备份) → 启 → 等 banner → 核对 doRun m_period」，
    不接受 --stop-only；也不允许把下单模型 WBO 改成日线（加 --force 才放行）。

⚠ 进程控制在 IDE 沙箱里会被拦（exit=5）；`--apply` 请在**系统终端**执行，
  或把命令复制到剪贴板后到系统终端粘贴。
"""
from __future__ import print_function

import argparse
import collections
import glob
import io
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
for _p in (HERE, TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from qmt_force_select import qmt_log_diag  # noqa: E402  实例判定复用单一事实源

# 2026-12-16：Windows 下不给 CREATE_NO_WINDOW 会给子进程开控制台窗口 →
# GUI 里表现为「黑色 cmd 框一闪即逝」。守护内所有派生进程统一隐藏窗口。
_NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) \
    if os.name == "nt" else 0

try:
    from util import bootstrap as _bsq
    QMT_ROOT = _bsq.qmt_root()
except Exception:  # noqa: BLE001
    QMT_ROOT = r'D:\QMT'
CLIENT_EXE = os.path.join(QMT_ROOT, 'bin.x64', 'XtItClient.exe')
LOG_DIR = os.path.join(QMT_ROOT, 'userdata', 'log')
CONFIG = os.path.join(QMT_ROOT, 'config', 'indexUserConfig.xml')
BRIDGE = os.path.join(ROOT, 'data', 'qmt_bridge')
DAY = time.strftime('%Y%m%d')
MAIN_LOG = os.path.join(LOG_DIR, 'XtClient_%s.log' % DAY)
FORMULA_LOG = os.path.join(LOG_DIR, 'XtClient_Formula_%s.log' % DAY)
OUTPUT_LOG = os.path.join(LOG_DIR, 'XtClient_FormulaOutput_%s.log' % DAY)

PS_STOP = 'Get-Process XtItClient -ErrorAction SilentlyContinue | Stop-Process -Force'
PS_START = "Start-Process -FilePath '" + CLIENT_EXE + "'"
PS_RESTART = PS_STOP + '; Start-Sleep -Seconds 3; ' + PS_START

# QMT 配置里的 peroid 是「秒」：实测 1 分钟 = 60，doRun 日志 m_period=60000(ms)。
# 日线/周线按同一量纲推算（86400 / 604800），重启后用 doRun 的 m_period 复核。
PERIOD_PRESETS = {
    '1m': 60, '5m': 300, '15m': 900, '30m': 1800, '60m': 3600,
    '1d': 86400, '1w': 604800,
}
PERIOD_NAME = dict((v, k) for k, v in PERIOD_PRESETS.items())


def _lines(path):
    if not os.path.isfile(path):
        return []
    try:
        with io.open(path, 'r', encoding='utf-8', errors='replace') as f:
            return f.read().splitlines()
    except Exception:
        return []


def _age_min(ts):
    try:
        t = datetime.strptime(ts, '%Y-%m-%d %H:%M:%S')
        return round((datetime.now() - t).total_seconds() / 60.0, 1)
    except Exception:
        return None


def _model(reqid):
    return 'WBO_Meta' if 'WBO_META' in (reqid or '').upper() else 'WBO'


def client_process():
    try:
        r = subprocess.run(
            ['tasklist', '/FI', 'IMAGENAME eq XtItClient.exe', '/FO', 'CSV', '/NH'],
            creationflags=_NOWIN, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            universal_newlines=True, timeout=20)
        rows = [x for x in (r.stdout or '').splitlines() if 'XtItClient' in x]
        if r.returncode == 0 and rows:
            parts = [x.strip('"') for x in rows[0].split('","')]
            return {'running': True,
                    'pid': parts[1] if len(parts) > 1 else '',
                    'mem': parts[-1] if parts else ''}
        return {'running': False,
                'raw': (r.stdout or r.stderr or '').strip()[:120]}
    except Exception as e:
        return {'running': None, 'err': str(e)[:120]}


def autorun():
    out = {}
    for line in _lines(CONFIG):
        for name in ('WBO', 'WBO_Meta'):
            if 'name="%s"' % name in line:
                m = re.search(r'startupAutorun="(\d)"', line)
                out[name] = bool(m and m.group(1) == '1')
    return out


def bridge_health():
    d = {}
    try:
        o = json.load(io.open(os.path.join(BRIDGE, 'orders.json'), encoding='utf-8'))
        d['unconsumed_orders'] = sum(1 for x in (o.get('orders') or [])
                                     if not x.get('consumed'))
    except Exception:
        d['unconsumed_orders'] = None
    try:
        h = json.load(io.open(os.path.join(BRIDGE, 'live_heartbeat.json'),
                              encoding='utf-8'))
        d['heartbeat_age_sec'] = round(time.time() - float(h.get('ts') or 0), 1)
    except Exception:
        d['heartbeat_age_sec'] = None
    return d


# ───────────────────── 模型周期 / 历史起始（indexUserConfig.xml） ─────────────────────

def _read_config():
    """newline='' 保留 CRLF：QMT 配置有中文 + CRLF，整文件重写会造出全量 diff。"""
    with io.open(CONFIG, 'r', encoding='utf-8', newline='') as f:
        return f.read()


def model_items(text):
    """strategyTrade 里带 peroid 的 <item .../>，返回 (name, start, end, tag)。"""
    out = []
    for m in re.finditer(r'<item\b[^>]*?/>', text):
        tag = m.group(0)
        nm = re.search(r'\bname="([^"]+)"', tag)
        if nm and 'peroid=' in tag:
            out.append((nm.group(1), m.start(), m.end(), tag))
    return out


def periods():
    """当前配置：周期秒数 / 可读名 / 主图 / 开机自启。"""
    out = {}
    try:
        text = _read_config()
    except Exception as e:
        return {'_error': str(e)[:120]}
    for name, _s, _e, tag in model_items(text):
        m = re.search(r'\bperoid="([^"]*)"', tag)
        try:
            sec = int(m.group(1)) if m else None
        except ValueError:
            sec = None
        st = re.search(r'\bstock="([^"]*)"', tag)
        out[name] = {
            'sec': sec,
            'label': PERIOD_NAME.get(sec, (m.group(1) if m else '?')),
            'stock': st.group(1) if st else '',
            'autorun': 'startupAutorun="1"' in tag,
        }
    return out


def last_run_periods():
    """从 Formula 日志的 doRun 取每个模型最近一次真实生效的周期与历史起始时间。"""
    out = {}
    for path in sorted(glob.glob(os.path.join(LOG_DIR, 'XtClient_Formula_*.log')))[-4:]:
        for line in _lines(path):
            if 'doRun:' not in line or 'm_period:' not in line:
                continue
            mf = re.search(r'm_luaFile:([^,]+)', line)
            mp = re.search(r'm_period:(\d+)', line)
            ms = re.search(r'm_startTime:(\d+)', line)
            if not (mf and mp):
                continue
            base = os.path.basename(mf.group(1).strip()).upper()
            name = 'WBO_Meta' if 'WBO_META' in base else 'WBO'
            start_ms = int(ms.group(1)) if ms else None
            out[name] = {
                'period_ms': int(mp.group(1)),
                'start_ms': start_ms,
                'start': datetime.fromtimestamp(start_ms / 1000.0).strftime('%Y-%m-%d')
                         if start_ms else '',
                'ts': (line[:19] if re.match(r'^\d{4}-\d\d-\d\d ', line)
                       else re.search(r'\[(\d\d:\d\d:\d\d)', line).group(1)
                       if re.search(r'\[(\d\d:\d\d:\d\d)', line) else ''),
            }
    return out


def set_period_text(text, name, sec):
    """只替换指定模型那一个 <item> 的 peroid 属性，返回 (新文本, 旧 tag, 新 tag)。"""
    hit = [x for x in model_items(text) if x[0] == name]
    if not hit:
        raise KeyError('配置里找不到模型 %s' % name)
    if len(hit) != 1:
        raise ValueError('模型 %s 在配置里出现 %d 次，拒绝修改' % (name, len(hit)))
    _n, s, e, tag = hit[0]
    new_tag, n = re.subn(r'\bperoid="[^"]*"', 'peroid="%d"' % sec, tag, count=1)
    if n != 1:
        raise ValueError('模型 %s 的 <item> 没有 peroid 属性' % name)
    return text[:s] + new_tag + text[e:], tag, new_tag


def period_of(value):
    """'1d' / '86400' / 秒数 → int 秒。"""
    v = (value or '').strip().lower()
    if v in PERIOD_PRESETS:
        return PERIOD_PRESETS[v]
    if v.isdigit():
        sec = int(v)
        if sec > 0:
            return sec
    raise ValueError('未知周期 %r；可用 %s 或秒数' % (value, '/'.join(PERIOD_PRESETS)))


def show_period():
    cfg = periods()
    run = last_run_periods()
    print('=== QMT 模型周期 ===')
    print('配置文件: %s' % CONFIG)
    if '_error' in cfg:
        print('❌ 读取失败：%s' % cfg['_error'])
        return 1
    for name in sorted(cfg):
        c = cfg[name]
        r = run.get(name) or {}
        print('  · %-10s 配置 %-5s(%s s) 主图=%-9s 自启=%s'
              % (name, c['label'], c['sec'], c['stock'], c['autorun']))
        print('    最近 doRun: m_period=%s ms（%s s）｜历史起始 %s｜%s'
              % (r.get('period_ms', '?'),
                 (r.get('period_ms') or 0) // 1000,
                 r.get('start') or '?', r.get('ts') or '?'))
    print('口径: WBO = 唯一下单实例，必须 1分钟；WBO_Meta = 纯数据实例，可日线。')
    return 0


def print_period_plan(name, sec):
    cfg = periods()
    cur = cfg.get(name) or {}
    print('\n--- 周期变更计划（dry-run，未执行）---')
    print('模型 %s：%s(%s s) → %s(%s s)'
          % (name, cur.get('label', '?'), cur.get('sec', '?'),
             PERIOD_NAME.get(sec, sec), sec))
    print('改动文件: %s（只改该 <item> 的 peroid 属性，CRLF/编码不变）' % CONFIG)
    print('流程    : 停客户端 → 备份配置 → 写 peroid → 启客户端 → 等 banner → 核对 doRun m_period')
    print('已配置历史起始: %s（QMT 运行态里，本命令不改；缩短请在模型交易 UI 改起始时间）'
          % ((last_run_periods().get(name) or {}).get('start') or '?'))
    extra = ' --force' if (name == 'WBO' and sec != 60) else ''
    print('要真正执行（系统终端）：python smalltools/qmt/qmt_instance_ctl.py'
          ' --set-period %s %s --apply --wait 90%s'
          % (name, PERIOD_NAME.get(sec, sec), extra))
    return 0


def write_config(text, name, sec):
    """停客户端后写配置：先备份到 config/Temp，再整文件保 CRLF 写回。"""
    new_text, old_tag, new_tag = set_period_text(text, name, sec)
    bdir = os.path.join(os.path.dirname(CONFIG), 'Temp')
    if not os.path.isdir(bdir):
        os.makedirs(bdir)
    bak = os.path.join(bdir, 'indexUserConfig.xml_before_period_'
                       + time.strftime('%Y%m%d_%H%M%S'))
    with io.open(bak, 'w', encoding='utf-8', newline='') as f:
        f.write(text)
    with io.open(CONFIG, 'w', encoding='utf-8', newline='') as f:
        f.write(new_text)
    print('  · 配置备份: %s' % bak)
    print('  · peroid: %s → %s' % (
        re.search(r'peroid="[^"]*"', old_tag).group(0),
        re.search(r'peroid="[^"]*"', new_tag).group(0)))
    return bak


def wait_process_gone(seconds=30):
    deadline = time.time() + seconds
    while time.time() < deadline:
        p = client_process()
        if p.get('running') is False:
            return True
        time.sleep(1)
    return False


def collect():
    diag = qmt_log_diag()
    last_print = {}
    for line in _lines(OUTPUT_LOG):
        m = re.search(r'reqid\s*=\s*([^,\s]+)', line)
        if m and 'WBO' in m.group(1).upper():
            last_print[m.group(1)] = line[:19]
    ghosts = collections.Counter()
    for line in _lines(FORMULA_LOG):
        if 'formula instance not found' in line:
            m = re.search(r'formula instance not found,\s*([^,\s]+)', line)
            if m:
                ghosts[m.group(1)] += 1
    parse_err = collections.Counter()
    for line in _lines(MAIN_LOG):
        if 'loadFile' in line and 'parse error' in line:
            m = re.search(r'load file \[([^\]]+)\]', line)
            if m:
                parse_err[m.group(1)] += 1
    active = []
    for r in (diag.get('active_reqids') or []):
        ts = last_print.get(r)
        active.append({'reqid': r, 'model': _model(r), 'last_print': ts or '',
                       'last_print_age_min': _age_min(ts) if ts else None})
    return {
        'ts': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'print_log': diag.get('log_path'),
        'print_log_age_min': diag.get('age_min'),
        'active': active,
        'active_by_model': diag.get('active_by_model') or {},
        'last_print_reqid': diag.get('last_print_reqid') or '',
        'ghost_reqids': [{'reqid': k, 'hits': v, 'last_print': last_print.get(k, '')}
                         for k, v in ghosts.most_common()],
        'parse_errors': dict(parse_err),
        'process': client_process(),
        'autorun': autorun(),
        'bridge': bridge_health(),
        'client_exe': CLIENT_EXE,
        'client_exe_exists': os.path.isfile(CLIENT_EXE),
        'periods': periods(),
        'last_run': last_run_periods(),
    }


def print_status(d):
    p = d.get('process') or {}
    proc = ('PID %s / %s' % (p.get('pid'), p.get('mem'))) if p.get('running') \
        else ('未运行' if p.get('running') is False else '查询失败 %s' % p.get('err'))
    print('=== QMT 实例运维 ===')
    print('客户端   : XtItClient.exe %s｜%s 存在=%s'
          % (proc, d.get('client_exe'), d.get('client_exe_exists')))
    print('print日志: %s（%s 分钟前）'
          % (d.get('print_log') or '未找到', d.get('print_log_age_min')))
    cp = d.get('periods') or {}
    lr = d.get('last_run') or {}
    for name in sorted(k for k in cp if not k.startswith('_')):
        c = cp[name]
        r = lr.get(name) or {}
        print('模型周期 : %-9s 配置 %-4s(%s s)｜实际 %s s｜历史起始 %s'
              % (name, c.get('label'), c.get('sec'),
                 (r.get('period_ms') or 0) // 1000 or '?', r.get('start') or '?'))
    bm = d.get('active_by_model') or {}
    print('活跃实例 : WBO %s + WBO_Meta %s（按设计各一个，不是多实例冲突）'
          % (bm.get('WBO', 0), bm.get('WBO_Meta', 0)))
    if bm.get('WBO', 0) == 0:
        print('⚠ 没有 WBO 下单实例在跑：请在「模型交易」界面点运行（编辑器点运行不产生委托）。')
    if bm.get('WBO_Meta', 0) == 0:
        print('⚠ WBO_Meta 没在运行：QMT 内置策略**必须用户在「模型交易」新建第二个模型并点运行**，'
              'PC 改源码不会自动生效；且要 Ctrl+A 粘贴 v20261206d 后重新运行，'
              '否则 META_FULL_EXPORT / CB_EXPORT 恒为 0。')
    for a in d.get('active') or []:
        age = a.get('last_print_age_min')
        print('  · %-34s %-9s 最后 print %s（%s 分钟前）'
              % (a['reqid'], a['model'], a['last_print'] or '无',
                 age if age is not None else '-'))
    g = d.get('ghost_reqids') or []
    print('僵死reqid: %d 个（formula instance not found，UI 点停止通常无效）'
          % len(g))
    for x in g[:8]:
        print('  · %-34s hits=%-3d 最后 print %s'
              % (x['reqid'], x['hits'], x['last_print'] or '无'))
    print('parse err: %s（QMT 启动/保存设置常态噪声，不是故障）'
          % (d.get('parse_errors') or {}))
    au = d.get('autorun') or {}
    print('开机自启 : WBO=%s / WBO_Meta=%s → 重启客户端后会自动各起一个干净实例'
          % (au.get('WBO', '?'), au.get('WBO_Meta', '?')))
    b = d.get('bridge') or {}
    hb = b.get('heartbeat_age_sec')
    print('桥接     : 未消费订单 %s｜心跳 age %s%s'
          % (b.get('unconsumed_orders'),
             ('%.0fs' % hb) if hb is not None else '?',
             '（>30s 一律 BLOCKED）' if (hb or 0) > 30 else ''))
    if d.get('active_by_model', {}).get('WBO', 0) > 1:
        print('⚠ 有 %d 个 WBO 下单实例并存，orders.json 会被重复消费。'
              % d['active_by_model']['WBO'])
    if not au.get('WBO') or not au.get('WBO_Meta'):
        print('⚠ 有模型未开 startupAutorun，重启后不会自动运行，需手动点运行。')


def trading_now():
    n = datetime.now()
    if n.weekday() >= 5:
        return False
    return 9 * 60 + 15 <= n.hour * 60 + n.minute <= 15 * 60 + 5


def print_plan(stop_only):
    ps = PS_STOP if stop_only else PS_RESTART
    print('\n--- %s计划（dry-run，未执行）---' % ('仅停止' if stop_only else '重启'))
    print('1) 结束 XtItClient.exe → 清掉全部 reqid 与挂住的 1m 历史订阅')
    if not stop_only:
        print('2) 等 3 秒')
        print('3) 启动 %s' % CLIENT_EXE)
        print('4) startupAutorun=1 → WBO / WBO_Meta 自动各起一个干净实例')
    print('PowerShell: %s' % ps)
    print('要真正执行（系统终端）：python smalltools/qmt/qmt_instance_ctl.py --%s --apply%s'
          % ('stop-only' if stop_only else 'restart',
             '' if stop_only else ' --wait 90'))
    print('⚠ 会断开交易连接并需重登；交易日 09:15~15:05 内须加 --force。')


def wait_banners(seconds):
    """重启后等新 banner 出现，确认两个模型都 init 了。"""
    if seconds <= 0:
        return []
    t0 = datetime.now() - timedelta(seconds=5)
    deadline = time.time() + seconds
    found = set()
    while time.time() < deadline:
        for line in _lines(OUTPUT_LOG)[-400:]:
            if 'WBO_BUILD' not in line and 'WBO_META_BUILD' not in line:
                continue
            try:
                t = datetime.strptime(line[:19], '%Y-%m-%d %H:%M:%S')
            except Exception:
                continue
            if t >= t0:
                found.add('WBO_META_BUILD' if 'WBO_META_BUILD' in line else 'WBO_BUILD')
        if len(found) >= 2:
            break
        time.sleep(5)
    return sorted(found)


def _ps(cmd):
    """进程控制统一走 PowerShell；IDE 沙箱会拦，返回 (False, 原因) 而不抛。"""
    try:
        r = subprocess.run(
            ['powershell', '-NoProfile', '-NonInteractive', '-Command', cmd],
            creationflags=_NOWIN, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            universal_newlines=True, timeout=45)
    except Exception as e:
        return False, '进程控制失败（IDE 沙箱会拦，请在系统终端执行）：%s' % e
    if r.returncode != 0:
        return False, ('PowerShell 返回 %s：%s'
                       % (r.returncode, (r.stderr or r.stdout or '').strip()[:300]))
    return True, ''


def verify_period(name, sec, bak, wait):
    """重启后核对 doRun 的 m_period 是否真的变成目标周期。"""
    r = last_run_periods().get(name) or {}
    got = r.get('period_ms')
    if got == sec * 1000:
        print('✅ doRun m_period=%s ms = %s s，与 %s(%s s) 一致'
              % (got, got // 1000, PERIOD_NAME.get(sec, sec), sec))
        return True
    print('⚠ 尚未看到新 doRun m_period=%s ms（当前 %s ms，%s）'
          % (sec * 1000, got, r.get('ts') or '无'))
    print('   QMT 可能不认这个周期值，或历史 K 线还在装载（等 %ss 后再看）：' % wait)
    print('   python smalltools/qmt/qmt_instance_ctl.py --show-period')
    print('   若确认不对，从备份还原后重启：%s' % bak)
    return False


def apply(stop_only, force, wait, period_change=None):
    if not os.path.isfile(CLIENT_EXE):
        print('❌ 找不到 QMT 客户端：%s' % CLIENT_EXE)
        return 2
    if trading_now() and not force:
        print('❌ 当前是交易日 09:15~15:05，重启会打断交易；确认后加 --force。')
        return 3
    name, sec = period_change or (None, None)
    if period_change and stop_only:
        print('❌ --set-period 必须重启客户端才能生效，不能配 --stop-only。')
        return 1
    if name == 'WBO' and sec != 60 and not force:
        print('❌ WBO 是唯一下单实例，日线会导致盘中不轮询 orders.json；'
              '坚持要改请加 --force（不建议）。')
        return 3
    print_status(collect())
    bak = ''
    if not period_change:
        ps = PS_STOP if stop_only else PS_RESTART
        print('\n>>> 执行：%s' % ps)
        ok, err = _ps(ps)
        if not ok:
            print('❌ %s' % err)
            return 4
        print('✅ 已%s XtItClient.exe' % ('停止' if stop_only else '重启'))
    else:
        print('\n>>> 1/4 停止客户端：%s' % PS_STOP)
        ok, err = _ps(PS_STOP)
        if not ok:
            print('❌ %s' % err)
            return 4
        if not wait_process_gone(30):
            print('❌ 进程 30s 内未退出，QMT 退出时会覆写配置；已中止，未改任何文件。')
            return 4
        print('>>> 2/4 备份并写周期配置（%s → %s s）' % (name, sec))
        try:
            bak = write_config(_read_config(), name, sec)
        except Exception as e:
            print('❌ 写配置失败：%s（原文件保持不动）' % e)
            return 4
        print('>>> 3/4 启动客户端：%s' % PS_START)
        ok, err = _ps(PS_START)
        if not ok:
            print('❌ 启动失败：%s' % err)
            print('   配置已改但客户端未起，必要时手工还原备份：%s' % bak)
            return 4
        print('>>> 4/4 等 banner 并核对周期')
        print('✅ 已「停止 → 改配置 → 重启」；备份 %s' % bak)
    if wait:
        banners = wait_banners(wait)
        print('等待 %ss 新 banner：%s' % (wait, ', '.join(banners) or '（尚未出现）'))
        if len(banners) < 2:
            print('   提示：QMT 需先装载历史 K 线，WBO_Meta 的 init 可能延迟数分钟；'
                  '再看 python smalltools/qmt/qmt_instance_ctl.py --status')
    if period_change and wait:
        verify_period(name, sec, bak, wait)
    elif period_change:
        verify_period(name, sec, bak, 90)
    return 0


def main():
    ap = argparse.ArgumentParser(description='QMT 客户端 / 策略实例运维')
    ap.add_argument('--status', action='store_true', help='实例盘点（默认动作）')
    ap.add_argument('--restart', action='store_true', help='生成重启计划；加 --apply 才执行')
    ap.add_argument('--stop-only', action='store_true', help='只结束客户端，不重新拉起')
    ap.add_argument('--apply', action='store_true', help='真正执行进程控制（系统终端）')
    ap.add_argument('--wait', type=int, default=0, help='--apply 后等新 banner 的秒数')
    ap.add_argument('--force', action='store_true', help='允许在交易时段执行 / 强行改 WBO 周期')
    ap.add_argument('--json', action='store_true', help='--status 输出 JSON')
    ap.add_argument('--show-period', action='store_true',
                    help='显示两个模型的配置周期、实际 doRun 周期、历史起始时间')
    ap.add_argument('--set-period', nargs=2, metavar=('MODEL', 'PERIOD'),
                    help='改模型周期（默认只预览；加 --apply 停→改→启）；'
                         '1m/5m/15m/30m/60m/1d/1w 或秒数')
    a = ap.parse_args()
    if a.restart and a.stop_only:
        print('❌ --restart 与 --stop-only 不能同时用')
        return 1
    if a.set_period and (a.restart or a.stop_only):
        print('❌ --set-period 自带完整重启流程，不要再配 --restart / --stop-only')
        return 1
    if a.show_period:
        return show_period()
    if a.set_period:
        name = a.set_period[0]
        try:
            sec = period_of(a.set_period[1])
        except ValueError as e:
            print('❌ %s' % e)
            return 1
        cfg = periods()
        if name not in cfg:
            print('❌ 配置里没有模型 %s；现有：%s'
                  % (name, ', '.join(k for k in cfg if not k.startswith('_')) or '无'))
            return 1
        if name == 'WBO' and sec != 60 and not a.force:
            print('⚠ WBO 是下单实例，只建议 1m(60s)；目标 %s s 属于高风险，'
                  '执行时需加 --force。' % sec)
        if a.apply:
            return apply(False, a.force, a.wait, (name, sec))
        show_period()
        return print_period_plan(name, sec)
    if a.apply and not (a.restart or a.stop_only):
        print('❌ --apply 必须配 --restart / --stop-only / --set-period')
        return 1
    if a.apply:
        return apply(a.stop_only, a.force, a.wait)
    if a.restart or a.stop_only:
        d = collect()
        print_status(d)
        print_plan(a.stop_only)
        return 0
    d = collect()
    if a.json:
        print(json.dumps(d, ensure_ascii=False, indent=1))
    else:
        print_status(d)
    return 0


if __name__ == '__main__':
    sys.exit(main())
