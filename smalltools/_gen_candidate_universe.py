"""生成统一备选项池 candidate_universe.json（对齐 PC 口径，供 APK 备选池消费）。

组成：
  1) leaders    : PC 权威产业主线龙头（usecase_pipeline._leader_mainline_configs，20 板块×3）
  2) midcap     : 中等市值池（data/_small_pool.json，20~120 亿、≤40 元，剔除核心池）
  3) etf_top10  : ETF 每板块(主题) top10 重仓（data/_etf_holdings.json）

输出 data/candidate_universe.json，复制到 APK assets/data/ 后由 CandidatePool/LeaderStockPool 加载。
APK 端会限量并入（核心+ETF 优先，中市值截断），整机扫描规模可控。
"""
import sys, os, json
from collections import defaultdict
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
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
    mp = json.load(open(os.path.join(ROOT, 'data', '_small_pool.json'), encoding='utf-8'))['pool']
    midcap = [x['secid'] for x in mp]
    lead_set = set(c for x in leaders for c in x['codes'])
    midcap = [c for c in midcap if c not in lead_set]

    # 3) ETF 每板块 top10
    eh = json.load(open(os.path.join(ROOT, 'data', '_etf_holdings.json'), encoding='utf-8'))['funds']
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

    out = {
        'updated': date.today().isoformat(),
        'leaders': leaders,
        'midcap': midcap,
        'etf_top10': etf_top10,
    }
    dst = os.path.join(ROOT, 'data', 'candidate_universe.json')
    json.dump(out, open(dst, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('leaders=%d(%d stocks) midcap=%d etf_sectors=%d -> %s'
          % (len(leaders), n_lead, len(midcap), len(etf_top10), dst))


if __name__ == '__main__':
    main()
