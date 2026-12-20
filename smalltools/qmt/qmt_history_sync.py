# -*- coding: utf-8 -*-
"""QMT 全历史 qmt_kline_store 管理（2026-11-28 全量改造）。

架构（用户定稿「only QMT」）：
  QMT 策略(core/qmt/WBO.py) 用 get_market_data2 拉 2008 至今全历史，
  分批 50 只累积写 data/qmt_bridge/qmt_kline_store.json（QMT 唯一历史写端）。
  PC 端 _kline_store.store_path() 按 DATA_SOURCE 分流：QMT→qmt_kline_store / OFFLINE→kline_store。

用法：
  python smalltools/qmt/qmt_history_sync.py --request        # 生成全池请求(839只, 含创业板/科创)
  python smalltools/qmt/qmt_history_sync.py --request --all  # 同 --request（全池）
  python smalltools/qmt/qmt_history_sync.py --status         # 查导出进度
  python smalltools/qmt/qmt_history_sync.py --promote        # QMT 全池完成后，把 qmt_kline_store 转正为 store_path 默认源
"""
from __future__ import print_function
import argparse, io, json, os, sys, time

# 2026-12-02：搬到 qmt/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
# 2026-12-12：冻结 exe 里 __file__ 指向 _MEIPASS，_ROOT 会落到 exe 旁的临时/持久目录
#   → 请求文件写到 exe 旁，**QMT 侧根本读不到**（QMT 用 STOCKANALYSIS_ROOT/RECORDED_REPO
#   找 data/qmt_bridge，见 core/qmt/WBO.py::_bridge_dir）。
#   统一口径：优先 STOCKANALYSIS_ROOT（exe 启动时 run_gui._pin_repo_root 已设成真实仓库根），
#   源码态没有这个环境变量 → 仍按 dirname(_TOOLS) 走，行为不变。
_ENV_ROOT = (os.environ.get('STOCKANALYSIS_ROOT') or '').strip()
if _ENV_ROOT and os.path.isdir(os.path.join(_ENV_ROOT, 'data')):
    _ROOT = _ENV_ROOT
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT
BRIDGE = os.path.join(ROOT, 'data', 'qmt_bridge')
REQ = os.path.join(BRIDGE, 'kline_history_request.json')
STORE = os.path.join(ROOT, 'data', 'kline_store.json')
QSTORE = os.path.join(BRIDGE, 'qmt_kline_store.json')


def to_qmt(code):
    c = str(code or '').strip()
    if '.' in c:
        return c.upper()
    bare = ''.join(ch for ch in c if ch.isdigit())[-6:]
    mkt = 'SH' if c.lower().startswith('sh') or bare.startswith(('6', '5', '9')) else \
          ('BJ' if c.lower().startswith('bj') or bare.startswith(('4', '8')) else 'SZ')
    return bare + '.' + mkt


def _codes_from_store(path, chunk_size=4 * 1024 * 1024):
    """只取行情库的**票码集合**：正则扫描，不做 json.load。

    2026-12-12：request() 原来 json.load(data/kline_store.json)（400MB）**只为了拿顶层 key**，
    实测 13.6s 解析 + 1.9s 读取 + 1.5GB 内存 → 按钮点一次要等 16~20s。
    改为正则扫票码：约 1~2s、内存近零，语义与原来一致（同样排除指数前缀）。
    """
    import re
    pat = re.compile(r'"((?:sh|sz|bj)\d{6})"\s*:')
    found = set()
    tail = ''
    with io.open(path, 'r', encoding='utf-8') as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            buf = tail + chunk
            for m in pat.findall(buf):
                found.add(m)
            tail = buf[-64:]   # 防止票码被切在两个 chunk 之间
    return found


def request(all_=False):
    try:
        codes = [to_qmt(c) for c in _codes_from_store(STORE)
                 if not c.startswith(('sh000', 'sz399', 'bj899'))]
    except Exception as e:
        print('读取行情库票码失败: %s' % e)
        return
    codes = sorted(set(codes))
    # 2026-12-12：目录可能不存在（首次部署 / 换了仓库根）→ 先建再写。
    try:
        if not os.path.isdir(BRIDGE):
            os.makedirs(BRIDGE)
    except OSError as e:
        print('创建桥接目录失败 %s: %s' % (BRIDGE, e))
        return
    json.dump({'status': 'pending', 'start': '20080101', 'codes': codes,
               'ts': time.time(), 'n': len(codes)},
              open(REQ, 'w', encoding='utf-8'), ensure_ascii=False)
    print('请求 QMT 导出全历史 %d 只 -> %s (start=20080101)' % (len(codes), REQ))
    print('QMT 重编译策略后每轮拉 50 只累积写 qmt_kline_store.json；用 --status 查进度')


def etf_codes():
    """27 只主题 ETF（data/etf_holdings.json）+ SECTOR_ETF_EXTRA → QMT 码（510050.SH 形式）。"""
    cands = []
    try:
        funds = json.load(open(os.path.join(ROOT, 'data', 'etf_holdings.json'),
                               encoding='utf-8')).get('funds') or []
        for f in funds:
            c = str(f.get('code') or '')
            if c:
                cands.append(c)
    except Exception:
        pass
    try:
        from screen import etf_sector_trend as ET
        cands += list(ET.SECTOR_ETF_EXTRA.values())
    except Exception:
        pass
    out = []
    for c in cands:
        q = to_qmt(c)
        if q and q not in out:
            out.append(q)
    return out


def request_etf():
    """2026-12-19：把 27 只主题 ETF 日线并入 QMT 全历史请求队列（增量，不清进度）。

    QMT 策略 WBO 用 ContextInfo.get_market_data2 拉取任意码日线（含 ETF），
    每轮取 bars<20 的码 → 写 data/qmt_bridge/qmt_kline_store.json；
    因此 ETF 缺 ≥25 根（MA20 需要）时走这里即可，无需另开接口。
    """
    codes = etf_codes()
    if not codes:
        print('无 ETF 代码（data/etf_holdings.json 缺失）')
        return []
    try:
        os.makedirs(BRIDGE, exist_ok=True)
    except OSError as e:
        print('创建桥接目录失败 %s: %s' % (BRIDGE, e))
        return []
    try:
        d = json.load(open(REQ, encoding='utf-8'))
        if not isinstance(d, dict):
            d = {}
    except Exception:
        d = {'start': '20080101'}
    old = [str(c) for c in (d.get('codes') or [])]
    oldset = set(old)
    added = [c for c in codes if c not in oldset]
    merged = old + added
    d['codes'] = merged
    d['n'] = len(merged)
    d.setdefault('start', '20080101')
    d['done'] = int(d.get('done') or 0)
    d['skipped'] = int(d.get('skipped') or 0)
    if added:
        # 有新票：重新置 running，WBO 按「bars<20 才拉」断点续传，已完成票不会重拉
        d['status'] = 'running'
        d['ts'] = time.time()
        tmp = REQ + '.tmp'
        json.dump(d, open(tmp, 'w', encoding='utf-8'), ensure_ascii=False)
        os.replace(tmp, REQ)
    print('QMT 历史请求并入 ETF %d 只（新增 %d）→ 总 %d 只；QMT 运行时自动补齐'
          % (len(codes), len(added), len(merged)))
    return added


def status():
    if not os.path.exists(QSTORE):
        print('qmt_kline_store.json 不存在（QMT 尚未开始导出或策略未重编译）')
        return
    d = json.load(open(QSTORE, encoding='utf-8'))
    bars = d.get('bars') or {}
    good = {c: len(v) for c, v in bars.items() if len(v) >= 20}
    if not good:
        print('QMT 历史导出 bars 为空'); return
    lens = sorted(good.values())
    print('QMT 历史: %d 只(>=20根) | 日期范围 %s ~ %s | 中位根数 %d' % (
        len(good), min((b[0]['date'] for b in bars.values() if b), default='-'),
        max((b[-1]['date'] for b in bars.values() if b), default='-'),
        lens[len(lens)//2]))
    if os.path.exists(REQ):
        r = json.load(open(REQ, encoding='utf-8'))
        # P1修：WBO 现在写独立 done 字段，n 保持总数语义；n 仅作旧文件兼容
        _done = r.get('done', r.get('n', 0))
        print('请求状态', r.get('status'), 'done', _done, '/ total', len(r.get('codes') or []))


def promote():
    """QMT 全池完成后，把 qmt_kline_store 作为 DATA_SOURCE=QMT 的默认源（写标记文件）。"""
    if not os.path.exists(QSTORE):
        print('qmt_kline_store.json 不存在，不能 promote'); return
    d = json.load(open(QSTORE, encoding='utf-8'))
    n = sum(1 for v in (d.get('bars') or {}).values() if len(v) >= 20)
    print('QMT 历史可用 %d 只。设置环境变量 DATA_SOURCE=QMT 即启用（无需 promote）。' % n)
    print('或在守护启动脚本里 export DATA_SOURCE=QMT；本地回测保持 OFFLINE。')


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--request', action='store_true')
    ap.add_argument('--all', action='store_true')
    ap.add_argument('--request-etf', action='store_true')
    ap.add_argument('--status', action='store_true')
    ap.add_argument('--promote', action='store_true')
    a = ap.parse_args()
    if a.status: status()
    elif a.promote: promote()
    elif a.request_etf: request_etf()
    else: request(a.all)
