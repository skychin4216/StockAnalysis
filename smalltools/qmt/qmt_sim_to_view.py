# -*- coding: utf-8 -*-
"""QMT 模拟持仓台账 sim_positions.json → PC 银泰账户(qmt_live)持仓视图（2026-11-27）。

用户口径：QMT 走真实资金账号 910900002205，模拟单带 BS|/SS| 前缀，
deal_callback 持久写 data/qmt_bridge/sim_positions.json；本脚本把它桥接到
data/_qmt_live_positions.json（qmt_live 独立事实源）→ merge_into_view() 合并进
data/holdings.json + holdings_accounts.json，PC 端「QMT实盘·银泰证券」账户即可看到。

用法：
  python smalltools/qmt/qmt_sim_to_view.py            # 桥接 + 合并 + 推 APK
  python smalltools/qmt/qmt_sim_to_view.py --dry      # 只预览不写
"""
from __future__ import print_function
import argparse, io, json, os, sys, time

# 2026-12-02：搬到 qmt/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
try:
    from util import bootstrap as _bs_root
    _r = _bs_root.repo_root()
    if _r and os.path.isdir(os.path.join(_r, "data")):
        _ROOT = _r
except Exception:  # noqa: BLE001
    pass
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT
SIM = os.path.join(ROOT, 'data', 'qmt_bridge', 'sim_positions.json')


def sim_to_positions(sim_doc):
    """sim_positions.json → _qmt_live.save() 的 positions 格式。"""
    out = []
    for bare, p in (sim_doc.get('positions') or {}).items():
        qty = int(p.get('qty') or 0)
        if qty <= 0:
            continue
        code = str(p.get('code') or '')
        secid = (('sh' if bare.startswith(('6', '5', '9')) else
                  'bj' if bare.startswith(('4', '8')) else 'sz') + bare)
        out.append({'code': bare, 'secid': secid, 'name': p.get('name') or bare,
                    'qty': qty, 'avg': float(p.get('cost') or 0.0),
                    'cost': float(p.get('cost') or 0.0),
                    'xt': code, 'market_value': 0.0, 'pnl_pct': 0.0,
                    'source': 'qmt_sim',
                    'note': 'QMT模拟单(BS|前缀)·银泰账户·%d笔' % int(p.get('trades') or 0)})
    return out


def bridge(dry=False, push=True):
    try:
        sim = json.load(io.open(SIM, encoding='utf-8'))
    except Exception:
        sim = {}
    positions = sim_to_positions(sim)
    if dry:
        print('[dry] 将写入 qmt_live %d 只: %s' % (len(positions), [p['code'] for p in positions]))
        return positions
    from qmt import qmt_live as QL 
    # 只覆盖 qmt_sim 来源的条目，保留 QMT API 真实持仓（若未来同时存在）
    existing = [p for p in QL.load() if p.get('source') != 'qmt_sim']
    merged = existing + positions
    QL.save(merged, source='qmt_sim_bridge')
    QL.merge_into_view()
    if push and positions:
        QL._notify_apk()
    print('[qmt_sim_to_view] 写入 qmt_live %d 只(模拟) + 保留真实 %d 只' % (
        len(positions), len(existing)))
    return positions


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--dry', action='store_true')
    ap.add_argument('--no-push', action='store_true')
    a = ap.parse_args()
    bridge(a.dry, not a.no_push)
