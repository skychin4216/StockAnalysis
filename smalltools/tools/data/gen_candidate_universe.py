"""生成统一备选项池 candidate_universe.json（对齐 PC 口径，供 APK 备选池消费）。

组成：
  1) leaders    : PC 权威产业主线龙头（usecase_pipeline._leader_mainline_configs，20 板块×3）
  2) midcap     : 中等市值池（data/picks/small_pool.json，20~120 亿、≤40 元，剔除核心池）
  3) etf_top10  : ETF 每板块(主题) top10 重仓（data/etf_holdings.json）

输出 data/picks/candidate_universe.json，复制到 APK assets/data/ 后由 CandidatePool/LeaderStockPool 加载。
APK 端会限量并入（核心+ETF 优先，中市值截断），整机扫描规模可控。
"""
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_os.path.dirname(_HERE))   # smalltools 根（本文件在深度2子目录）
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import sys, os, json
from collections import defaultdict
from datetime import date

ROOT = _ROOT
sys.path.insert(0, os.path.join(ROOT, 'smalltools'))
sys.path.insert(0, os.path.join(ROOT, 'app', 'src', 'main', 'assets', 'usecases'))
import usecase_pipeline as up


def main():
    # 1) 核心龙头
    leaders = []
    for sector, codes in up._leader_mainline_configs():
        leaders.append({'sector': sector, 'codes': list(codes)})
    n_lead = sum(len(x['codes']) for x in leaders)

    # 2) 中市值
    mp = json.load(open(os.path.join(ROOT, 'data', 'picks', 'small_pool.json'), encoding='utf-8'))['pool']
    midcap = [x['secid'] for x in mp]
    lead_set = set(c for x in leaders for c in x['codes'])
    midcap = [c for c in midcap if c not in lead_set]

    # 3) ETF 每板块 top10
    eh = json.load(open(os.path.join(ROOT, 'data', 'etf_holdings.json'), encoding='utf-8'))['funds']
    theme_scores = defaultdict(list)
    for f in eh:
        theme = f.get('theme') or f.get('name')
        for t in f.get('top', []):
            theme_scores[theme].append((t.get('ratio', 0.0) or 0.0, t['code']))
    etf_top10 = {}
    for k, v in theme_scores.items():
        seen, lst = set(), []
        for ratio, code in sorted(v, reverse=True):
            if code in seen:
                continue
            seen.add(code)
            lst.append(code)
            if len(lst) >= 10:
                break
        if lst:
            etf_top10[k] = lst

    # 4) 关注池 + 实仓（2026-11-16 用户口径：伊利这类「池外必需票」不能因为
    #    市值>中市值上限、又不是ETF前五就被备选池漏掉 → 强制并入）
    def _codes_from(path, key):
        try:
            d = json.load(open(os.path.join(ROOT, 'data', path), encoding='utf-8'))
        except Exception:
            return []
        rows = d.get(key) if isinstance(d, dict) else d
        out_c = []
        for x in (rows or []):
            c = (x.get('code') or x.get('stock_code')) if isinstance(x, dict) else x
            if c:
                out_c.append(str(c))
        return out_c

    watch = _codes_from('watch_pool.json', 'items')
    holding = _codes_from('holdings.json', 'holdings')

    def _norm(c):
        c = str(c or '').strip().lower()
        if c[:2] in ('sh', 'sz') and len(c) == 8:
            return c
        if len(c) == 6 and c.isdigit():
            return ('sh' if c[0] == '6' else 'sz') + c
        return ''

    def _is_stock(c):
        b = c[2:]
        if b[:2] in ('15', '16', '51', '56', '58'):
            return False          # ETF
        if c.startswith('sh000') or c.startswith('sz399'):
            return False          # 指数
        return b[0] in ('6', '0', '3') and len(b) == 6

    watch = [x for x in (_norm(c) for c in watch) if x and _is_stock(x)]
    holding = [x for x in (_norm(c) for c in holding) if x and _is_stock(x)]
    for c in list(reversed(watch + holding)):
        if c not in midcap and c not in lead_set:
            midcap.insert(0, c)   # 放最前，APK 截断 midcap 时也一定保留

    # 2026-12-04：附带名称映射（APK 本地无该票日线时用它显示名称，修「002177 只有代码」）
    names = {}
    try:
        _snap = os.path.join(ROOT, 'data', 'market_snapshot.json')
        if os.path.isfile(_snap):
            _d = json.load(open(_snap, encoding='utf-8'))
            for _code, _v in (_d or {}).items():
                if isinstance(_v, dict) and _v.get('name'):
                    names[_code] = _v['name']
    except Exception as _e:  # noqa: BLE001
        print('[warn] names 映射失败:', _e)

    # 2026-12-27：改用 name_filter 单一事实源 + code_names.json（原依赖空的 market_snapshot.json 导致闸门失效）
    try:
        from tools import name_filter as NF
        _all_names = dict(NF.load_names())
        _all_names.update(names)
        _bad = {str(c)[-6:] for c in _all_names if NF.is_excluded(_all_names[c])}
        # 名称表里未收录但代码在列表里的票也逐只核验
        for _pool in (midcap, watch, holding):
            for _c in _pool:
                if NF.is_excluded_code(_c, names=_all_names):
                    _bad.add(str(_c)[-6:])
        for _b in leaders:
            for _c in (_b.get('codes') or []):
                if NF.is_excluded_code(_c, names=_all_names):
                    _bad.add(str(_c)[-6:])
        for _v in etf_top10.values():
            for _c in _v:
                if NF.is_excluded_code(_c, names=_all_names):
                    _bad.add(str(_c)[-6:])
        if _bad:
            names = {c: n for c, n in names.items() if str(c)[-6:] not in _bad}
            for _b in leaders:
                _b['codes'] = [c for c in (_b.get('codes') or []) if str(c)[-6:] not in _bad]
            midcap = [c for c in midcap if str(c)[-6:] not in _bad]
            etf_top10 = {k: [c for c in v if str(c)[-6:] not in _bad] for k, v in etf_top10.items()}
            watch = [c for c in watch if str(c)[-6:] not in _bad]
            holding = [c for c in holding if str(c)[-6:] not in _bad]
            print('[ST] 剔除 %d 只 ST/退: %s' % (len(_bad), ','.join(sorted(_bad)[:10])))
    except Exception as _e:  # noqa: BLE001
        print('[warn] ST 过滤失败:', _e)

    out = {
        'names': names,
        'updated': date.today().isoformat(),
        'leaders': leaders,
        'midcap': midcap,
        'etf_top10': etf_top10,
        'watch': watch,
        'holdings': holding,
    }
    dst = os.path.join(ROOT, 'data', 'picks', 'candidate_universe.json')
    json.dump(out, open(dst, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('leaders=%d(%d stocks) midcap=%d etf_sectors=%d -> %s'
          % (len(leaders), n_lead, len(midcap), len(etf_top10), dst))


if __name__ == '__main__':
    main()
