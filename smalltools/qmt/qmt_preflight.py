# -*- coding: utf-8 -*-
"""QMT 模拟交易启动预检（2026-11-23）—— 明天开盘前跑一次。

检查项：
1. 桥接目录/文件齐全
2. QMT 心跳新鲜（策略是否在跑）
3. 验签密钥存在
4. 开关状态（模拟/真闸）
5. 选股链路可用（能选出候选）
6. orders.json 干净（无残留单）
输出：逐项 ✅/❌ + 修复建议
"""
from __future__ import print_function
import io, json, os, sys, time

# 2026-12-02：搬到 qmt/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT
BR = os.path.join(ROOT, 'data', 'qmt_bridge')
HB_MAX_AGE = 60  # 秒


def check(deep=False):
    """deep=True 才跑完整共振链路（会加载 395MB kline_store，实测约 30s）。"""
    ok_all = True
    print('=' * 60)
    print('QMT 模拟交易启动预检')
    print('=' * 60)

    # 1 桥接目录
    print('\n[1] 桥接目录')
    if os.path.isdir(BR):
        files = os.listdir(BR)
        need = ['qmt_hmac.key', 'live_heartbeat.json', 'orders.json']
        miss = [f for f in need if f not in files]
        if miss:
            print('  ❌ 缺少文件: %s' % miss); ok_all = False
        else:
            print('  ✅ 目录存在，关键文件齐全（%d 个文件）' % len(files))
    else:
        print('  ❌ 目录不存在，需先跑一次 exe 侧下单生成'); ok_all = False

    # 2 心跳
    print('\n[2] QMT 策略心跳（判断策略是否在运行）')
    hb_path = os.path.join(BR, 'live_heartbeat.json')
    if os.path.exists(hb_path):
        try:
            hb = json.load(io.open(hb_path, encoding='utf-8'))
            age = time.time() - (hb.get('ts') or 0)
            if age <= HB_MAX_AGE:
                print('  ✅ 心跳新鲜（%.0f 秒前，live=%s）' % (age, hb.get('live')))
            else:
                print('  ❌ 心跳过期 %.1f 分钟（QMT 侧或 PC 侧未续期）' % (age / 60))
                print('     ① 先看 QMT 导出文件是否新鲜（python smalltools/qmt/qmt_status.py --json 的 qmt_alive）；'
                      '新鲜=QMT 在跑，只是 PC 没续期 → '
                      '`python smalltools/daemon/qmt_heartbeat_daemon.py --once` 立即刷新，'
                      '并 `daemon_ctl.py start qmt_heartbeat` 常驻根治。')
                print('     ② 若 qmt_alive 也陈旧 → QMT 策略确实停了：exe「交易与运维 → QMT 强制选择 → '
                      '复制 WBO 源码」→ QMT 编辑器 Ctrl+A 从第一列粘贴（首行顶格 # coding:utf-8）→ 运行。')
                ok_all = False
        except Exception as e:
            print('  ❌ 心跳读取失败 %s' % e); ok_all = False
    else:
        print('  ❌ 无心跳文件 → QMT 策略从未运行'); ok_all = False

    # 3 密钥
    print('\n[3] 验签密钥')
    key = os.path.join(BR, 'qmt_hmac.key')
    if os.path.exists(key) and os.path.getsize(key) > 0:
        print('  ✅ qmt_hmac.key 存在（%d 字节）' % os.path.getsize(key))
    else:
        print('  ❌ 密钥缺失/为空 → exe 侧需先签发一次 token'); ok_all = False

    # 4 开关
    print('\n[4] 交易开关')
    try:
        from live import live_trade_switch as LTS 
        st = LTS.status()
        print('  总闸 TRADE_LIVE: %s' % st.get('TRADE_LIVE'))
        try:
            from qmt import qmt_inner_config as QMC 
            _sim_acct = bool(QMC.load().get('sim_account', True))
        except Exception:
            _sim_acct = True
        print('  模拟账号标注 sim_account: %s' % _sim_acct)
        print('  子闸 resonance: %s' % (st.get('sub') or {}).get('resonance'))
        if st.get('TRADE_LIVE'):
            print('  ⚠️ 真闸已开！模拟阶段建议关闭 TRADE_LIVE')
        if not _sim_acct:
            print('  ℹ️ 当前标注为实盘账号，未开总闸+子闸不会签单')
    except Exception as e:
        print('  ❌ 开关读取失败 %s' % e); ok_all = False

    # 5 orders 残留
    print('\n[5] 残留订单')
    op = os.path.join(BR, 'orders.json')
    if os.path.exists(op):
        try:
            o = json.load(io.open(op, encoding='utf-8'))
            n = len(o.get('orders') or [])
            live = (o.get('meta') or {}).get('live')
            if n == 0:
                print('  ✅ 无残留单（live=%s）' % live)
            else:
                print('  ⚠️ 有 %d 笔残留单，live=%s（建议清空后重跑）' % (n, live))
        except Exception as e:
            print('  ❌ orders.json 解析失败 %s' % e); ok_all = False

    # 6 选股链路（2026-12-09：默认读推送包秒回；--deep 才跑全量共振）
    print('\n[6] 选股链路（exe 侧）')
    if not deep:
        p = os.path.join(ROOT, 'data', 'push_latest.json')
        try:
            d = json.load(io.open(p, encoding='utf-8'))
            rows = ((d.get('items') or {}).get('picks') or {}).get('rows') or []
            print('  ✅ 当前推送候选 %d 只（读 push_latest.json，生成 %s）'
                  % (len(rows), d.get('generated_at') or '-'))
            print('     需要验证完整共振链路请加 --deep（会加载全量 K 线，约 30 秒）')
        except Exception as e:
            print('  ❌ 推送包读取失败 %s' % e); ok_all = False
    else:
        try:
            from kline.kline_store import load_store
            from resonance import resonance_executor as RE
            store = load_store()
            cands = RE.candidates(store)
            print('  ✅ 选股可用，当前候选 %d 只' % len(cands))
            for c in cands[:3]:
                print('     %s %s 质量%.0f 价%.2f' % (
                    c.get('code'), c.get('name', ''),
                    c.get('quality', {}).get('score', 0), c.get('price', 0)))
        except Exception as e:
            print('  ❌ 选股异常 %s' % e); ok_all = False

    print('\n' + '=' * 60)
    print('预检结论: %s' % ('✅ 全部通过，可以开模拟' if ok_all else '❌ 有阻塞项，按上述提示修复'))
    print('=' * 60)
    return ok_all


if __name__ == '__main__':
    import argparse
    ap = argparse.ArgumentParser(description='QMT 模拟交易启动预检')
    ap.add_argument('--deep', action='store_true',
                    help='跑完整共振选股链路（加载全量 K 线，约 30 秒）；默认只读 push_latest')
    check(deep=ap.parse_args().deep)
