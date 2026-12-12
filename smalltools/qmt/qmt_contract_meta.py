# -*- coding: utf-8 -*-
"""QMT 合约/状态元数据消费端（2026-12-06，手册 §13.5）。

`core/qmt/WBO.py::_export_contract_meta()` 把 ContextInfo 的合约/状态/股东/板块
元数据导出到 `data/qmt_bridge/contract_meta.json`（QMT 独占写，10 分钟节流）。
本脚本是 PC 侧唯一消费点：看这个 QMT build 上哪些新接口真的可用、哪些失败，
并列出 ST / 停牌 / 次新等竞价应排除的票。

用法：
  python smalltools/qmt/qmt_contract_meta.py                 # 人读摘要
  python smalltools/qmt/qmt_contract_meta.py --check        # 新鲜度 + API 可用性 + 风险票
  python smalltools/qmt/qmt_contract_meta.py --json         # 机器可读
  python smalltools/qmt/qmt_contract_meta.py --request-codes 600895.SH 000001.SZ --limit 40
  python smalltools/qmt/qmt_contract_meta.py --clear-request

⚠ WBO 是 QMT 编辑器里的策略：改完必须「复制WBO源码」→ 模型编辑器 Ctrl+A/Ctrl/V
  → 重新运行，日志出现 `META_EXPORT` 且 banner = v20261206b 才算生效。
"""
from __future__ import print_function
import argparse
import datetime
import io
import json
import os
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
ROOT = os.path.dirname(_TOOLS)
BR = os.path.join(ROOT, 'data', 'qmt_bridge')
META = os.path.join(BR, 'contract_meta.json')
REQUEST = os.path.join(BR, 'meta_request.json')
FULL = os.path.join(BR, 'meta_full_export.json')       # WBO_Meta.py 全量 API 探测
CB = os.path.join(BR, 'cb_export.json')                  # WBO_Meta.py 可转债 T+0 数据
CB_REQUEST = os.path.join(BR, 'cb_request.json')        # PC 指定可转债票池
TTL_SEC = 900          # 超过 15 分钟视为陈旧（导出节流 600s + 一轮轮询余量）

# 本轮新接入的 23 个 ContextInfo 接口（与 WBO._export_contract_meta 单一事实源一致）
NEW_APIS = (
    'get_instrument_detail', 'get_his_st_data', 'is_suspended_stock',
    'get_open_date', 'get_stock_type', 'get_stock_name', 'get_float_caps',
    'get_total_share', 'get_last_close', 'get_last_volume',
    'get_divid_factors', 'get_finance', 'get_turnover_rate',
    'get_holder_num', 'get_top10_share_holder', 'get_longhubang',
    'get_north_finance_change', 'get_stock_list_in_sector',
    'get_weight_in_index', 'get_his_index_data', 'get_all_subscription',
    'get_sector', 'get_industry',
)


def _jload(p, default=None):
    try:
        with io.open(p, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {} if default is None else default


def load():
    return _jload(META, {})


def freshness(doc):
    if not doc:
        return 'MISSING', None
    try:
        age = time.time() - float(doc.get('ts') or 0)
    except (TypeError, ValueError):
        return 'BAD_TS', None
    return ('FRESH' if age <= TTL_SEC else 'STALE'), round(age, 1)


def _truthy(v):
    if isinstance(v, bool):
        return v
    if v is None:
        return False
    if isinstance(v, (int, float)):
        return v != 0
    s = str(v).strip().lower()
    return bool(s) and s not in ('0', 'false', 'none', 'null', '[]', '{}', '无', '否')


def non_trading_asof(doc):
    """QMT is_suspended_stock 在休市日常把全部票判 True，此时停牌标记不可信。"""
    try:
        d = datetime.date.fromisoformat(str(doc.get('asof') or '')[:10])
        return d.weekday() >= 5
    except (ValueError, TypeError):
        return False


def risk_codes(doc, days=60):
    """→ [(code, [原因...])]：ST 历史 / 停牌 / 上市不足 N 天（次新）。"""
    today = datetime.date.today()
    rest = non_trading_asof(doc)
    out = []
    for code, row in (doc.get('codes') or {}).items():
        if not isinstance(row, dict):
            continue
        why = []
        if row.get('st_history') not in (None, '', [], {}):
            why.append('有ST历史')
        if not rest and _truthy(row.get('suspended')):
            why.append('停牌')
        od = str(row.get('open_date') or '').strip()
        digits = ''.join(ch for ch in od if ch.isdigit())[:8]
        if len(digits) == 8:
            try:
                d = datetime.date(int(digits[:4]), int(digits[4:6]), int(digits[6:8]))
                if 0 <= (today - d).days <= days:
                    why.append('次新(%s)' % digits)
            except ValueError:
                pass
        if why:
            out.append((code, why))
    return sorted(out)


def full_text(doc):
    """WBO_Meta.py 的全量 API 探测报告。"""
    if not doc:
        return '全量 API 探测文件缺失：%s\n⚠ 需在 QMT 里新建第二个模型运行 core/qmt/WBO_Meta.py' % FULL
    ok, fail = doc.get('api_ok') or {}, doc.get('api_fail') or {}
    stub = doc.get('api_stub') or {}
    skipped = doc.get('skipped_invoked') or {}
    cnt = doc.get('counts') or {}
    n_ok, n_fail = cnt.get('ok', len(ok)), cnt.get('fail', len(fail))
    n_stub = cnt.get('stub', len(stub))
    nskip = cnt.get('skipped', (sum(len(v) for v in skipped.values()) if skipped
                               else len(doc.get('skipped_write') or {})))
    lines = [
        '=== WBO_Meta 全量 API 探测 ===',
        'asof=%s ｜ probes=%s ｜ 实调 %s ｜ 可用 %d ｜ 失败 %d ｜ 仅符号 %d ｜ 跳过 %d ｜ 耗时 %ss'
        % (doc.get('asof'), doc.get('probes'), doc.get('invoked', '-'), n_ok, n_fail,
           n_stub, nskip, doc.get('elapsed_sec')),
        '分组数 %d：%s' % (len(doc.get('groups') or {}),
                        '、'.join(sorted((doc.get('groups') or {}).keys()))),
        '', '✅ 可用：',
    ]
    lines += ['  · %s ×%s' % (k, v) for k, v in sorted(ok.items())]
    lines += ['', '❌ 失败（真实探测，xtdata/xttrader 需 miniqmt）：']
    lines += ['  · %s = %s' % (k, v) for k, v in sorted(fail.items())]
    if stub:
        lines += ['', '⚪ 仅确认模块符号存在（需 XtQuantTrader 实例 + miniqmt，不算调用成功）：']
        lines += ['  · %s' % k for k in sorted(stub)]
    if skipped:
        lines += ['', '⏭ 本轮因写副作用未调用：']
        for cat, items in sorted(skipped.items()):
            lines.append('  · %s：%s' % (cat, '、'.join(sorted(items))))
    else:
        lines += ['', '⏭ 有写副作用故未调用（%d）：%s'
                  % (len(doc.get('skipped_write') or {}),
                     '、'.join(sorted((doc.get('skipped_write') or {}).keys())))]
    return '\n'.join(lines)


def cb_text(doc):
    """可转债 T+0 数据 + 为什么当前不接单。"""
    if not doc:
        return '可转债导出缺失：%s\n⚠ 需运行 WBO_Meta.py；票池可由 --cb-codes 写 %s' % (CB, CB_REQUEST)
    rule = doc.get('t0_rule') or {}
    gate = doc.get('trade_gate') or {}
    lines = [
        '=== 可转债（T+0）数据 ===',
        'asof=%s ｜ 票池来源=%s ｜ 票数=%s ｜ api_ok=%d / api_fail=%d'
        % (doc.get('asof'), doc.get('source'), doc.get('count'),
           len(doc.get('api_ok') or {}), len(doc.get('api_fail') or {})),
        'T+0 规则：%s' % rule.get('note'),
        '交易闸：enabled=%s ｜ %s' % (gate.get('enabled'), gate.get('reason')),
        '', '不接单的硬约束：',
    ]
    lines += ['  · %s' % x for x in (gate.get('blockers') or [])]
    codes = doc.get('codes') or {}
    for c, row in list(codes.items())[:10]:
        lines.append('  · %s %s' % (c, json.dumps(row, ensure_ascii=False)[:300]))
    return '\n'.join(lines)


def check(doc):
    state, age = freshness(doc)
    ok = doc.get('api_ok') or {}
    fail = doc.get('api_fail') or {}
    lines = [
        '文件: %s' % META,
        '状态: %s ｜ age=%s ｜ asof=%s ｜ 覆盖 %s 只 ｜ 导出耗时 %ss'
        % (state, age, doc.get('asof') or '-', doc.get('count', 0), doc.get('elapsed_sec', '-')),
        '新接口可用 %d / 失败 %d（本轮共声明 %d 个）' % (len(ok), len(fail), len(NEW_APIS)),
    ]
    if ok:
        lines.append('  ✅ ' + ', '.join('%s×%s' % (k, v) for k, v in sorted(ok.items())))
    if fail:
        lines.append('  ❌ ' + ', '.join('%s=%s' % (k, v) for k, v in sorted(fail.items())))
    never = [a for a in NEW_APIS if a not in ok and a not in fail]
    if never:
        lines.append('  ⚪ 未触发: ' + ', '.join(never))
    risks = risk_codes(doc)
    if non_trading_asof(doc):
        lines.append('⚠ asof 为非交易日：QMT is_suspended_stock 在休市日常把全部票判 True，'
                     '停牌标记不可信，本轮不计入排除；请在交易日复跑。')
    lines.append('竞价应排除（ST/停牌/次新）: %d 只' % len(risks))
    for c, why in risks[:20]:
        lines.append('  · %s %s' % (c, '/'.join(why)))
    if state == 'MISSING':
        lines.append('⚠ 没有导出文件：QMT 模型可能仍在跑旧 WBO（banner 应为 v20261206b）')
    elif state == 'STALE':
        lines.append('⚠ 导出已过期：检查 QMT 模型交易是否点「运行」、心跳是否新鲜')
    return '\n'.join(lines)


def show(doc):
    if not doc:
        return check(doc)
    parts = [check(doc), '', '票样例（前 5 只）：']
    for code, row in list((doc.get('codes') or {}).items())[:5]:
        parts.append('  %s %s' % (code, json.dumps(row, ensure_ascii=False)[:320]))
    for k in ('bulk', 'extra'):
        v = doc.get(k) or {}
        if v:
            parts.append('%s: %s' % (k, json.dumps(v, ensure_ascii=False)[:600]))
    return '\n'.join(parts)


def main():
    ap = argparse.ArgumentParser(description='QMT 合约/状态元数据消费端')
    ap.add_argument('--check', action='store_true', help='新鲜度 + API 可用性 + 风险票')
    ap.add_argument('--full', action='store_true', help='WBO_Meta.py 全量 API 探测报告')
    ap.add_argument('--cb', action='store_true', help='可转债 T+0 数据与交易闸说明')
    ap.add_argument('--cb-codes', nargs='+', default=None,
                    help='写 cb_request.json，指定 WBO_Meta 下轮导出哪些可转债')
    ap.add_argument('--json', action='store_true', help='输出原始 JSON')
    ap.add_argument('--request-codes', nargs='+', default=None,
                    help='写 meta_request.json，指定 WBO 下轮导出哪些票')
    ap.add_argument('--limit', type=int, default=40)
    ap.add_argument('--clear-request', action='store_true')
    a = ap.parse_args()
    if a.cb_codes is not None:
        if not os.path.isdir(BR):
            os.makedirs(BR)
        with io.open(CB_REQUEST, 'w', encoding='utf-8') as f:
            f.write(json.dumps({'codes': a.cb_codes, 'ts': time.time(),
                                'note': 'PC→QMT 指定可转债票池'}, ensure_ascii=False, indent=2))
        print('已写 %s：%d 只可转债' % (CB_REQUEST, len(a.cb_codes)))
        return 0
    if a.full or a.cb:
        fd, cd = _jload(FULL, {}), _jload(CB, {})
        if a.json:
            print(json.dumps({'full': fd, 'cb': cd}, ensure_ascii=False, indent=2))
        else:
            if a.full:
                print(full_text(fd))
            if a.cb:
                if a.full:
                    print()
                print(cb_text(cd))
        return 0 if (fd if a.full else True) and (cd if a.cb else True) else 1
    if a.clear_request:
        try:
            os.remove(REQUEST)
            print('已删除 %s（下轮回到 pool_export 默认票池）' % REQUEST)
        except OSError as e:
            print('删除失败/不存在: %s' % e)
        return 0
    if a.request_codes is not None:
        if not os.path.isdir(BR):
            os.makedirs(BR)
        doc = {'codes': a.request_codes, 'limit': a.limit,
               'ts': time.time(), 'note': 'PC→QMT 指定合约元数据票池'}
        with io.open(REQUEST, 'w', encoding='utf-8') as f:
            f.write(json.dumps(doc, ensure_ascii=False, indent=2))
        print('已写 %s：%d 只 / limit=%d' % (REQUEST, len(a.request_codes), a.limit))
        return 0
    doc = load()
    if a.json:
        print(json.dumps(doc, ensure_ascii=False, indent=2))
    else:
        print(check(doc) if a.check else show(doc))
    return 0 if doc else 1


if __name__ == '__main__':
    sys.exit(main())
