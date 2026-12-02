# -*- coding: utf-8 -*-
# _dilution_feed.py - 拉取东财「全部增发(定向增发)」历史，筛出频繁定增的非银行票。
# 数据源：eastmoney datacenter RPT_SEO_DETAIL（SEO_TYPE=1 定向增发）。
# ⚠ 坑：该接口对复合过滤有结果上限（约 2500 条/窗口）。若一次性按「SEO_TYPE=1 + 日期>2019」
#   拉取，2020 年及更早的票（如兴发集团 2020-10 那次定增）会被截在窗口外、查不到。
#   故改为【按自然年分窗抓取】，每年定增量远小于上限，避免截断。
# 产出：data/_dilution_history.json -> {stocks:[{code,name,count,dates}], codes:[bare6...]}
# 该文件被 _dividend_watch 载入填充 DILUTION_WATCH；网络不可达时不影响运行（仅名单为空）。
import urllib.request, json, os, sys, time

EM_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)      # smalltools/
_ROOT = os.path.dirname(_TOOLS)      # 仓库根
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
OUT = os.path.normpath(os.path.join(_ROOT, "data", "_dilution_history.json"))
SINCE = "2019-01-01"   # 只统计 2019 年起的定增
FREQ = 2               # 期内定向增发 >=2 次算「频繁」
YEARS = list(range(2019, 2027))  # 2019..2026 分年抓取


def _get(page, size, y0, y1):
    # 引号必须 URL 编码为 %22；>= %3E%3D ；<= %3C%3D
    f = ('(SEO_TYPE=%221%22)(ISSUE_DATE%3E%3D%27' + y0 + '%27)(ISSUE_DATE%3C%3D%27' + y1 + '%27)')
    url = (EM_URL + '?sortColumns=ISSUE_DATE&sortTypes=-1&pageSize=%d&pageNumber=%d'
           '&reportName=RPT_SEO_DETAIL&columns=ALL&filter=' + f + '&source=WEB&client=WEB')
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    return json.loads(urllib.request.urlopen(req, timeout=20).read().decode('utf-8', 'replace'))


def fetch_all():
    rows = []
    for y in YEARS:
        y0 = '%d-01-01' % y
        y1 = '%d-12-31' % y
        page = 1
        while True:
            d = _get(page, 500, y0, y1)
            res = d.get('result') or {}
            data = res.get('data') or []
            if not data:
                break
            rows.extend(data)
            if len(data) < 500:
                break
            page += 1
            time.sleep(0.15)
    return rows


def main():
    rows = fetch_all()
    # 去重（分年抓取可能边界重叠）
    seen = set()
    uniq = []
    for r in rows:
        key = (str(r.get('SECURITY_CODE')), str(r.get('ISSUE_DATE') or '')[:10])
        if key in seen:
            continue
        seen.add(key)
        uniq.append(r)
    rows = uniq
    agg = {}
    for r in rows:
        code = str(r.get('SECURITY_CODE') or '').strip()
        name = str(r.get('SECURITY_NAME_ABBR') or '').strip()
        itype = str(r.get('SEO_TYPE') or '')
        date = str(r.get('ISSUE_DATE') or '')[:10]
        if itype != '1':
            continue
        if not code or len(code) != 6:
            continue
        if date < SINCE:
            continue
        if '银行' in name:
            continue
        a = agg.setdefault(code, {'code': code, 'name': name, 'count': 0, 'dates': []})
        a['count'] += 1
        if date:
            a['dates'].append(date)
    frequent = [v for v in agg.values() if v['count'] >= FREQ]
    frequent.sort(key=lambda v: (-v['count'], v['code']))
    codes = [v['code'] for v in frequent]
    out = {
        'generated': time.strftime('%Y-%m-%d'),
        'since': SINCE,
        'freq_threshold': FREQ,
        'source': 'eastmoney RPT_SEO_DETAIL (SEO_TYPE=1 定向增发, 按年分窗避免接口截断)',
        'stocks': frequent,
        'codes': codes,
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, 'w', encoding='utf-8') as fh:
        json.dump(out, fh, ensure_ascii=False, indent=1)
    print('raw rows=%d  frequent(non-bank,>=%d)=%d  codes=%d' % (len(rows), FREQ, len(frequent), len(codes)))
    print('top:', [(v['code'], v['name'], v['count']) for v in frequent[:15]])
    print('兴发集团(600141) included?', '600141' in codes)


if __name__ == '__main__':
    main()
