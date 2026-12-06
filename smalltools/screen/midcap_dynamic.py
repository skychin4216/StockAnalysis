# -*- coding: utf-8 -*-
"""动态重建 midcap（2026-12-06）。

问题：旧 midcap 是 2026-09 静态市值快照（800 只），与本机 kline_store 只有 14 只交集，
选出来大多没 K 线 —— 静态池是坑。

新口径（只从**有真实 K 线**的票里选，按活跃度动态取 Top N）：
  ① kline_store 中有 >=120 根日线的股票
  ② 过滤 ST/退/北交/ETF/指数
  ③ 活跃度 = 近 20 日日均成交额（amount），越大越靠前
  ④ 取 Top N（默认 500），保证每只都能立即扫描/回测
同步写回 PC/APK 两份 candidate_universe.json 的 midcap，并留备份。
"""
import argparse, datetime, json, os, shutil, sys, time
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS); sys.path.insert(0, ROOT)
CAND = [os.path.join(ROOT, 'data', 'picks', 'candidate_universe.json'),
        os.path.join(ROOT, 'app', 'src', 'main', 'assets', 'data', 'candidate_universe.json')]


INDEX_CODES = {'000001', '000300', '000905', '000016', '399001', '399006', '399300', '000688'}


def canon(code):
    """统一代码格式并剔除指数/非 A 股（kline_store 里存在 sz603160、sz399006 这类错前缀/指数）。"""
    c = str(code or '').strip().lower()
    bare = c[-6:]
    if len(bare) != 6 or not bare.isdigit():
        return None
    if bare in INDEX_CODES or bare.startswith(('399', '880', '881')):
        return None
    if bare[0] in ('4', '8'):
        return None
    if bare[:2] in ('15', '16', '50', '51', '52', '56', '58'):
        return None
    return ('sh' if bare[0] in ('6', '9') else 'sz') + bare


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--top', type=int, default=500)
    ap.add_argument('--dry', action='store_true')
    ap.add_argument('--buffer', type=int, default=50,
                    help='滞回缓冲：上次池内且本次排名 450~550 的旧票保留')
    a = ap.parse_args()
    from kline import kline_store as K
    st = K.load_store_sanitized()[0] if hasattr(K, 'load_store_sanitized') else K.load_store()
    scored = []
    for code, ent in st.items():
        sn = ent.get('snaps') or []
        name = ent.get('name') or ''
        if len(sn) < 120:
            continue
        if any(t in name for t in ('ST', '退', '*')) or code.startswith('bj'):
            continue
        std = canon(code)
        if std is None:
            continue
        vals = [float(s.get('amount') or 0) for s in sn[-20:]]
        scored.append((sum(vals) / len(vals), std))
    scored.sort(reverse=True)
    ranked = [c for _, c in scored]
    out = ranked[:a.top]

    # 滞回 buffer：保留上次池内、本次排名落在 [top, top+buffer) 的旧票
    # 目的：池子每周更新但不会整批换血，保证统计样本连续（K 线本身从不因池子变化删除）
    prev = set()
    for p in CAND:
        if os.path.isfile(p):
            prev = set(json.load(open(p, encoding='utf-8')).get('midcap') or [])
            break
    keep = [c for c in ranked[a.top:a.top + a.buffer] if c in prev]
    kept = set(out)
    for c in keep:
        if c not in kept:
            out.append(c)
            kept.add(c)
    print('滞回保留旧票 %d 只（上次池 %d 只）' % (len(keep), len(prev)))
    print('kline_store %d 只 → 合格 %d 只 → 取 Top %d（全都有真实K线）' % (len(st), len(scored), len(out)))
    if a.dry:
        print('样例', out[:8]); return
    stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    for p in CAND:
        if not os.path.isfile(p):
            continue
        shutil.copy2(p, p + '.bak_' + stamp)
        d = json.load(open(p, encoding='utf-8'))
        d['midcap'] = out
        d['midcap_source'] = 'dynamic_kline_store_20d_amount'
        d['updated'] = time.strftime('%Y-%m-%d')
        json.dump(d, open(p, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
        print('已写', p, len(out))


if __name__ == '__main__':
    main()
