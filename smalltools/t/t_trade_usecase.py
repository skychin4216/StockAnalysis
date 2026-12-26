# -*- coding: utf-8 -*-
"""PC 端做T定性引擎（2026-10-07 移植自 APK TTradePipelineNodes.kt / TInstIntentNode / TSignalSynthesizeNode）。

与 APK 同一份 t_trade_pipeline.xml 在 PC 守护也能跑通，产出「正T / 反T / 观望」定性建议 + 价位区间。

2026-10-07 对齐 APK 合成口径：
  基准分 50 + 8 项加减（机构意图 / K线形态 / 外盘情绪 / 新闻 / 技术 / 日内 / 大盘 / 时段），
  confidence = score/100 乘时段系数，minConfidence=0.3，priority HIGH>=0.7 / MEDIUM>=0.5 / LOW。
并补齐 APK 做T链里**实际空转**的三个节点（candle_pattern / news_strength / news_guard）：
  APK 里 t_hold 输出的是 THoldingsData，不匹配 MergedSignalPool/Set/List，故三节点从不执行；
  PC 侧按持仓代码真正计算，并额外写 t_nguard_blocked（APK 读的 key 无人写入，其 -20 恒不生效）。

用法：
  python smalltools/t/t_trade_usecase.py
  python smalltools/t/t_trade_usecase.py --push
  python smalltools/t/t_trade_usecase.py --dag        # 走 UseCaseRunner(t_trade)，与 APK 同一份 XML
  python smalltools/t/t_trade_usecase.py --asof 2026-10-08
"""
import os, sys, json, math, datetime, subprocess
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
from signals import signal_lib  # 2026-10-11 顺带注册持仓信号三合一节点（signal_*_pipeline）

# 2026-12-16：Windows 下不给 CREATE_NO_WINDOW 会给子进程开控制台窗口 →
# GUI 里表现为「黑色 cmd 框一闪即逝」。守护内所有派生进程统一隐藏窗口。
_NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) \
    if os.name == "nt" else 0

BUY = 'T_BUY'
RTS = 'RT_SELL'
ACC = 'ACCUMULATING'
SHK = 'SHAKING'
DIS = 'DISTRIBUTING'
PUL = 'PULLING_UP'
NEU = 'NEUTRAL'
MIN_CONF = 0.3

# 2026-10-07 回测校准（smalltools/t/t_trade_backtest.py，限价单口径 2024 至今）：
# 加「机构意图四态」筛选后单笔期望反而低于不挑信号的基线
# （正T 0.494 vs 无脑 0.605；反T 0.271 vs 0.378），说明该信号**不具方向预测力**。
# 故保留 APK 的加减分结构但整体降权，定位为「描述当前处于什么状态」，
# 而非「预测明天往哪走」。1.0 = 与 APK 同权；0 = 完全不参与打分。
INST_SCALE = 0.4

# 2026-10-07：建议正文全部用中文展示（英文枚举仅内部使用，兼容旧字段）
CN_INTENT = {ACC: "建仓吸货", SHK: "震仓洗盘", DIS: "出货",
             PUL: "拉升中", NEU: "无法判断"}
CN_PRIORITY = {"HIGH": "高", "MEDIUM": "中", "LOW": "低"}
CN_SIGNAL = {BUY: "正T", RTS: "反T", "NONE": "无"}


def _tt_swing(snaps):
    """2026-11-21：自动识别股票类型选信号引擎（织布机专属，其它默认+模板参数）。"""
    try:
        from signals import archetype_signal as _AS 
        from stock.stock_archetype import weave_score
        if weave_score(snaps)>=0.3:
            return _AS.auto_signal(snaps)
        import swing_indicators as _SI, swing_signal as _SS, style_profile as _SP
        params=(_SP.match(snaps)[1] or {}).get('params',{})
        return _SS.state_at(_SI.compute(snaps),len(snaps)-1,params)
    except Exception:
        return {'action':'HOLD','score':0,'parts':[]}


def _cn_intent(v):
    return CN_INTENT.get(v, v)


def _cn_priority(v):
    return CN_PRIORITY.get(v, v)


def _cn_signal(v):
    return CN_SIGNAL.get(v, v)

_TT_LAST = {'date': None, 'recommendations': []}
_TT_ENV = {'asof': None, 'overseas': 'NEUTRAL', 'trend': 'NEUTRAL',
           'news_score': 50, 'slot_scale': 1.0, 'news_items': None}


def _tt_repo_root():
    d = TOOLS
    while d and d != os.path.dirname(d):
        if os.path.isdir(os.path.join(d, 'data')) and os.path.exists(os.path.join(d, 'data', 'holdings.json')):
            return d
        if os.path.isdir(os.path.join(d, 'smalltools')):
            return d
        d = os.path.dirname(d)
    return os.getcwd()


ROOT = _tt_repo_root()
_KLINE = None


def _tt_store():
    global _KLINE
    if _KLINE is None:
        try:
            from kline.kline_store import load_store
            _KLINE = load_store()
        except Exception:
            p = os.path.join(ROOT, 'data', 'kline_store.json')
            _KLINE = json.load(open(p, encoding='utf-8'))
    return _KLINE


def _tt_full(code):
    return ('sh' if code[0] in '56' else 'sz') + code


def _tt_snaps(code):
    try:
        from review.review_tools import _Bars
        return _Bars().snaps(_tt_full(code))
    except Exception:
        return []


def _tt_load_holdings():
    p = os.path.join(ROOT, 'data', 'holdings.json')
    try:
        arr = json.load(open(p, encoding='utf-8'))
    except Exception:
        return []
    out = []
    for h in arr:
        if not h.get('code'):
            continue
        # 2026-12-20：逐票操作方式（manual=手动 / tt=做T / un=解套 / swing=波段）随持仓带入，
        # 做T管线只处理 tt/swing；un 走解套管线、manual 不自动交易（缺省 manual）。
        try:
            from t.t_range import mode_of_holding as _mode_of
            _mode = _mode_of(h)
        except Exception:
            _m = str(h.get('mode') or '').strip().lower()
            _mode = _m if _m in ('manual', 'tt', 'un', 'swing') else 'manual'
        out.append({
            'code': h['code'],
            'name': h.get('name', ''),
            'qty': h.get('quantity') or h.get('qty') or 0,
            'avg': h.get('avg_buy_price') or h.get('avg') or h.get('cost') or 0.0,
            'sector': h.get('sector', ''),
            "account": h.get("account") or "main",  # 2026-11-06：保留 APK 账户归属
            'mode': _mode,
            # 2026-12-16：做T信号 T+1 闸门需要买入日期（holdings.json 用 entered_date）
            'buy_date': h.get('entered_date') or h.get('buy_date') or h.get('buyDate') or '',
            'can_use': h.get('can_use'),
        })
    return out


def _tt_t1_gate(h, asof=None):
    """做T信号 T+1 闸门（用户 2026-12-16 口径：持仓需满 T+1 才有做T信号）。

    返回 (ok, why)；当天买入（T+0）→ 不出信号。

    2026-12-17 复查修：**必须传 asof**。原来固定用 `datetime.date.today()`，
    `run_t_trade(asof=历史日期)` 回测时会拿「今天」判定历史持仓 → 未来函数。
    回测 asof 为过去时用 asof 判定；实盘 asof>=今天 才用今天。
    """
    try:
        from screen import hold_age as HA
        _when = None
        if asof:
            try:
                _when = datetime.date.fromisoformat(str(asof)[:10])
            except (TypeError, ValueError):
                _when = None
        return HA.t_signal_eligible(h, today=_when)
    except Exception:  # noqa: BLE001
        return True, ""


def _tt_ma(closes, k):
    if not closes:
        return 0.0
    if len(closes) < k:
        return sum(closes) / len(closes)
    return sum(closes[-k:]) / k


def _tt_rsi(closes, period=14):
    if len(closes) < period + 1:
        return 50.0
    gains = 0.0
    losses = 0.0
    for i in range(len(closes) - period, len(closes)):
        d = closes[i] - closes[i - 1]
        if d >= 0:
            gains += d
        else:
            losses -= d
    if losses == 0:
        return 100.0 if gains > 0 else 50.0
    rs = (gains / period) / (losses / period)
    return 100.0 - 100.0 / (1.0 + rs)


def _tt_basics(snaps, n=20):
    s = snaps[-n:] if len(snaps) >= n else snaps
    if len(s) < 5:
        return None
    closes = [x['close'] for x in s]
    highs = [x['high'] for x in s]
    lows = [x['low'] for x in s]
    vols = [x.get('volume') for x in s if x.get('volume')]
    last = closes[-1]
    ma5 = _tt_ma(closes, 5)
    ma10 = _tt_ma(closes, 10)
    ma20 = _tt_ma(closes, 20)
    support = min(lows)
    resistance = max(highs)
    avg_range = (sum((highs[i] - lows[i]) / closes[i] for i in range(len(s))) / len(s))
    vol_ratio = (sum(vols[-3:]) / 3.0) / (sum(vols) / len(vols)) if vols and sum(vols) else 1.0
    price_pos = (last - support) / (resistance - support) if resistance > support else 0.5
    return {'close': last, 'ma5': ma5, 'ma10': ma10, 'ma20': ma20,
            'support': support, 'resistance': resistance, 'avg_range': avg_range,
            'vol_ratio': vol_ratio, 'price_pos': price_pos, 'closes': closes}

def _tt_inst_intent(snaps, basics):
    """机构意图：对齐 APK InstIntent 四态 ACCUMULATING/SHAKING/DISTRIBUTING/PULLING_UP。"""
    if basics is None or len(basics['closes']) < 6:
        return (NEU, NEU, False, '数据不足，无法判断机构意图')
    closes = basics['closes']
    prev = closes[-2]
    ma5 = basics['ma5']
    ma10 = basics['ma10']
    ma20 = basics['ma20']
    rsi = _tt_rsi(closes, 14)
    sl = snaps[-1]
    O = sl['open']
    H = sl['high']
    L = sl['low']
    C = sl['close']
    rng = (H - L) if (H - L) > 0 else (abs(C - prev) or 1e-9)
    up_shadow = H - max(O, C)
    down_shadow = min(O, C) - L
    below_ma = prev <= ma5 * 1.005 and prev <= ma10 * 1.01 and (not ma20 or prev <= ma20 * 1.01)
    above_ma = prev >= ma5 * 0.995 and prev >= ma10 * 0.99 and (not ma20 or prev >= ma20 * 0.99)
    strong = rsi < 25 or rsi > 75
    intent = NEU
    if below_ma and (down_shadow > up_shadow * 1.3 and down_shadow > rng * 0.4 or rsi < 25):
        intent = ACC
    elif above_ma and (up_shadow > down_shadow * 1.3 and up_shadow > rng * 0.4 or rsi > 75):
        intent = DIS
    elif rsi < 45 and below_ma:
        intent = SHK
    elif rsi > 60 and above_ma:
        intent = PUL
    if below_ma and above_ma:
        pos_word = '紧贴'
    elif below_ma:
        pos_word = '低于'
    elif above_ma:
        pos_word = '高于'
    else:
        pos_word = '邻近'
    shadow_word = '下' if down_shadow >= up_shadow else '上'
    reason = 'RSI ' + format(rsi, '.1f') + '; 价' + pos_word + 'MA5/10; 末K' + shadow_word + '影线占优'
    return (intent, intent, strong, reason)


def _tt_detect_patterns(snaps, n=12):
    """K线形态识别：优先复用项目内已与 APK 同口径的实现，不另写简化版。

    ① usecase_pipeline._near_pattern_tail —— 逐条镜像 APK CandlePatternDetector
       对 takeLast(6) 的判定（12 条经典形态，强度与 APK 一致：早晨之星5/看涨吞没4/
       上升三法4/红三兵3/刺透3/锤子线3，看空镜像）；
    ② smalltools.signals.reversal_patterns.detect —— 项目内底部反转库（双锤子/早晨之星/
       看涨吞没/底部岛形/V形底/圆弧底），补齐 APK 需 30 根以上才触发的复杂形态；
    ③ 两者都不可用或无命中时才回退内置实现 _tt_detect_patterns_builtin。
    """
    out = []
    try:
        ud = _tt_usecases_dir()
        if ud and ud not in sys.path:
            sys.path.insert(0, ud)
        import usecase_pipeline as up
        tail = snaps[-6:] if len(snaps) >= 6 else snaps
        bn, bs, rn_, rs = up._near_pattern_tail(tail)
        if bn:
            out.append({'patternName': bn, 'direction': 'BULLISH',
                        'description': '近端经典看多形态', 'kStrength': int(bs or 3)})
        if rn_:
            out.append({'patternName': rn_, 'direction': 'BEARISH',
                        'description': '近端经典看空形态', 'kStrength': int(rs or 3)})
    except Exception:
        pass
    # 仅在近端经典形态无命中时才用底部反转库补充：避免两个来源同时给出
    # 看多+看空，导致「展示看跌形态、打分却按看多加 15」的自相矛盾。
    if not out and len(snaps) >= 30:
        try:
            sp = os.path.join(ROOT, 'smalltools')
            if sp not in sys.path:
                sys.path.insert(0, sp)
            from signals import reversal_patterns as _rp 
            d = _rp.detect(snaps) or {}
            for p in (d.get('patterns') or []):
                out.append({'patternName': str(p.get('type') or ''),
                            'direction': 'BULLISH',
                            'description': str(p.get('detail') or '底部反转形态'),
                            'kStrength': int(round(float(p.get('score') or 3.0)))})
        except Exception:
            pass
    if out:
        out.sort(key=lambda x: -x['kStrength'])
        return out
    return _tt_detect_patterns_builtin(snaps, n)


def _tt_detect_patterns_builtin(snaps, n=12):
    """内置回退：仅当 usecase_pipeline / _reversal_patterns 都不可用时使用。"""
    s = snaps[-n:] if len(snaps) >= n else snaps
    if len(s) < 5:
        return []
    out = []

    def _g(x, k, d=0.0):
        v = x.get(k)
        return float(v) if v else d

    def _body(x):
        return abs(_g(x, 'close') - _g(x, 'open'))

    def _up(x):
        return _g(x, 'high') - max(_g(x, 'close'), _g(x, 'open'))

    def _dn(x):
        return min(_g(x, 'close'), _g(x, 'open')) - _g(x, 'low')

    def _add(name, direction, desc, strength):
        out.append({'patternName': name, 'direction': direction,
                    'description': desc, 'kStrength': strength})

    last = s[-1]
    prev = s[-2]
    c0 = _g(last, 'close')
    o0 = _g(last, 'open')
    b0 = _body(last)
    up0 = _up(last)
    dn0 = _dn(last)
    rng0 = (_g(last, 'high') - _g(last, 'low'))
    if rng0 <= 0:
        rng0 = 1e-9
    c1 = _g(prev, 'close')
    o1 = _g(prev, 'open')
    b1 = _body(prev)
    closes5 = [_g(x, 'close') for x in s[-6:-1]]
    uptrend = (c0 > (sum(closes5) / len(closes5))) if closes5 else False
    if dn0 >= 2.0 * max(b0, 1e-9) and up0 <= 0.3 * rng0 and b0 > 0:
        if uptrend:
            _add('吊颈线', 'BEARISH', '上涨末端长下影，警惕反转', 3)
        else:
            _add('锤子线', 'BULLISH', '下跌末端长下影，下探回升', 4)
    if up0 >= 2.0 * max(b0, 1e-9) and dn0 <= 0.3 * rng0 and b0 > 0:
        if uptrend:
            _add('射击之星', 'BEARISH', '上涨末端长上影，冲高回落', 4)
        else:
            _add('倒锤子线', 'BULLISH', '下跌末端长上影，试探上方', 3)
    if b0 > 0 and b1 > 0:
        if c1 < o1 and c0 > o0 and c0 >= o1 and o0 <= c1:
            _add('看涨吞没', 'BULLISH', '阳线实体包住前一日阴线', 5)
        if c1 > o1 and c0 < o0 and c0 <= o1 and o0 >= c1:
            _add('看跌吞没', 'BEARISH', '阴线实体包住前一日阳线', 5)
    if b0 <= 0.1 * rng0:
        _add('十字星', 'BULLISH' if c0 >= o0 else 'BEARISH', '多空僵持，方向待选', 2)
    if len(s) >= 3:
        a = s[-3]
        mid = s[-2]
        ca = _g(a, 'close')
        oa = _g(a, 'open')
        bm = _body(mid)
        rngm = (_g(mid, 'high') - _g(mid, 'low'))
        if rngm <= 0:
            rngm = 1e-9
        if ca < oa and bm <= 0.3 * rngm and c0 > o0 and c0 > (ca + oa) / 2.0:
            _add('早晨之星', 'BULLISH', '大阴+星+大阳，底部反转', 5)
        if ca > oa and bm <= 0.3 * rngm and c0 < o0 and c0 < (ca + oa) / 2.0:
            _add('黄昏之星', 'BEARISH', '大阳+星+大阴，顶部反转', 5)
    if len(s) >= 3:
        t = s[-3:]
        up3 = True
        dn3 = True
        for x in t:
            if _g(x, 'close') <= _g(x, 'open'):
                up3 = False
            if _g(x, 'close') >= _g(x, 'open'):
                dn3 = False
        if up3:
            _add('红三兵', 'BULLISH', '连续三根阳线，多头推进', 3)
        if dn3:
            _add('三只乌鸦', 'BEARISH', '连续三根阴线，空头压制', 3)
    if b0 > 0 and b0 >= 0.7 * rng0:
        if c0 > o0:
            _add('光头大阳线', 'BULLISH', '实体占绝对优势，单边上行', 3)
        else:
            _add('光头大阴线', 'BEARISH', '实体占绝对优势，单边下行', 3)
    out.sort(key=lambda x: -x['kStrength'])
    return out

_NEWS_POS = ('涨', '利好', '突破', '创新高', '增持', '中标', '扩产', '提价', '复苏', '超预期', '订单', '增长')
_NEWS_NEG = ('跌', '利空', '减持', '亏损', '下滑', '调查', '问询', '退市', '风险', '不及预期', '预警', '处罚')
_GUARD_STRONG = ('退市', '立案', '面值退市', '业绩变脸', 'st ', 'ST ')
_GUARD_WEAK = ('调查', '问询函', '警示函', '处罚', '减持', '风险警示')


def _tt_news_items():
    """PC 侧新闻条目：market_scan 的 last_scan.json + 非交易时段新闻池。"""
    if _TT_ENV.get('news_items') is not None:
        return _TT_ENV['news_items']
    items = []
    try:
        p = os.path.join(ROOT, 'smalltools', 'last_scan.json')
        d = json.load(open(p, encoding='utf-8'))
        for k in ('news', 'flash', 'alerts', 'headlines'):
            v = d.get(k)
            if isinstance(v, list):
                for it in v:
                    if isinstance(it, dict):
                        items.append(str(it.get('title') or it.get('text') or ''))
                    else:
                        items.append(str(it))
        rot = d.get('rotation')
        if isinstance(rot, list):
            for it in rot:
                if isinstance(it, dict):
                    items.append(str(it.get('catalyst') or it.get('name') or ''))
    except Exception:
        pass
    try:
        p = os.path.join(ROOT, 'smalltools', 'records', '_offhour_news_pool.jsonl')
        if os.path.exists(p):
            for ln in open(p, encoding='utf-8').read().splitlines()[-60:]:
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    o = json.loads(ln)
                    items.append(str(o.get('title') or o.get('text') or ''))
                except Exception:
                    items.append(ln)
    except Exception:
        pass
    items = [x for x in items if x]
    _TT_ENV['news_items'] = items
    return items


def _tt_news_strength():
    """对齐 APK NewsStrengthNode：返回 0-100 的 int。无新闻=50，无相关=40，异常=50。"""
    try:
        items = _tt_news_items()
        if not items:
            return 50
        pos = 0
        neg = 0
        for t in items:
            for w in _NEWS_POS:
                if w in t:
                    pos += 1
                    break
            for w in _NEWS_NEG:
                if w in t:
                    neg += 1
                    break
        if pos + neg == 0:
            return 40
        sentiment = (pos - neg) / float(pos + neg)
        impact = min(100.0, 40.0 + 6.0 * len(items))
        score = int(round(impact * (0.5 + sentiment * 0.3)))
        return max(0, min(100, score))
    except Exception:
        return 50


def _tt_news_guard(codes, snaps_map, name_map=None, news_items=None):
    """对齐 APK NewsGuardNode：新闻黑名单拦截（按个股命中，非全局一刀切）+ 4 条技术过滤。"""
    blocked = []
    reasons = {}
    tech = []
    passed = []
    items = news_items if news_items is not None else _tt_news_items()
    name_map = name_map or {}
    for code in codes:
        snaps = snaps_map.get(code) or []
        nm = name_map.get(code) or ''
        hit = None
        for t in items:
            rel = (nm and nm in t) or (code in t)
            if not rel:
                continue
            for w in _GUARD_STRONG:
                if w in t:
                    hit = w
                    break
            if hit:
                break
            for w in _GUARD_WEAK:
                if w in t:
                    hit = w
                    break
            if hit:
                break
        if hit:
            blocked.append(code)
            reasons[code] = '利空拦截: 个股新闻含' + hit
            continue
        if len(snaps) >= 2:
            s = snaps[-1]
            c = float(s.get('close') or 0)
            h = float(s.get('high') or 0)
            l = float(s.get('low') or 0)
            pc = float((snaps[-2].get('close') or c) or c)
            chg = (c - pc) / pc if pc else 0.0
            basics = _tt_basics(snaps, 20)
            if chg <= -0.07:
                tech.append(code)
                continue
            if h > 0 and l > 0 and (h - l) / h < 0.001:
                tech.append(code)
                continue
            if basics and basics['ma5'] and basics['ma10'] and basics['ma20']:
                if basics['close'] < basics['ma5'] < basics['ma10'] < basics['ma20']:
                    tech.append(code)
                    continue
        passed.append(code)
    return {'blockedCodes': blocked, 'blockedReasons': reasons,
            'technicalFilteredCodes': tech, 'passedCodes': passed}


def _tt_dir_of(raw):
    u = str(raw).upper()
    if 'BULL' in u or raw in ('涨', '多', '强', 'up'):
        return 'BULLISH'
    if 'BEAR' in u or raw in ('跌', '空', '弱', 'down'):
        return 'BEARISH'
    return 'NEUTRAL'


def _tt_market_ctx():
    """外盘情绪 + 大盘方向（读 last_scan.json；无数据返回中性）。"""
    ov = 'NEUTRAL'
    tr = 'NEUTRAL'
    try:
        p = os.path.join(ROOT, 'smalltools', 'last_scan.json')
        d = json.load(open(p, encoding='utf-8'))
        ov = _tt_dir_of(d.get('overseas_direction') or d.get('overseas') or '')
        tr = _tt_dir_of(d.get('trend_direction') or d.get('market_direction') or d.get('direction') or '')
    except Exception:
        pass
    return (ov, tr)


def _tt_next_trade_date():
    try:
        sp = os.path.join(ROOT, 'smalltools')
        if sp not in sys.path:
            sys.path.insert(0, sp)
        from trade import trade_calendar as _tcal 
        nxt = _tcal.next_trading_at(datetime.datetime.now(), 8, 0)
        if nxt is not None:
            return nxt.date().strftime('%Y-%m-%d')
    except Exception:
        pass
    d = datetime.date.today()
    while d.weekday() >= 5:
        d = d + datetime.timedelta(days=1)
    return d.strftime('%Y-%m-%d')


def _tt_slot_scale(now=None):
    """交易时段 scale=1.0；非交易时段（出次日计划）scale=0.9 并标注。"""
    now = now or datetime.datetime.now()
    hm = now.hour * 60 + now.minute
    if (9 * 60 + 25) <= hm <= (11 * 60 + 35):
        return 1.0, '盘中'
    if (13 * 60) <= hm <= (15 * 60 + 5):
        return 1.0, '盘中'
    return 0.9, '盘后/非交易时段(次日计划)'

def _tt_predict_tiers(full, asof, snaps, current=None):
    """次日做T范围 + 大盘regime提示（2026-10-12：range 已按大盘连跌/连涨平移）。
    current：实时价（盘中传入），使区间中枢锚定实时价（低吸在均价下方/高抛在上方）。"""
    regime_str = ""
    try:
        from t.t_range import predict_range, market_streak, regime_shift_pct
        shift = 0.0
        try:
            ms = market_streak()
            if ms and ms.get("ok"):
                shift = regime_shift_pct(ms["down_streak"], ms["up_streak"])
                if ms["down_streak"] >= 6:
                    regime_str = "大盘连跌%d天→买区下移抓反弹" % ms["down_streak"]
                elif ms["up_streak"] >= 9:
                    regime_str = "大盘连涨%d天→防追高" % ms["up_streak"]
        except Exception:
            pass
        pr = predict_range(snaps, market_shift=shift, live=current)
        if pr and pr.get('pred_high', 0) > pr.get('pred_low', 0):
            return (pr['pred_low'], pr['pred_high'], pr.get('amp_pct', 0.0),
                    pr.get('buy_tiers', []), pr.get('sell_tiers', []), regime_str)
    except Exception:
        pass
    s = snaps[-20:] if len(snaps) >= 20 else snaps
    if len(s) < 2:
        return (0, 0, 0, [], [], "")
    closes = [x['close'] for x in s]
    lows = [x['low'] for x in s]
    highs = [x['high'] for x in s]
    last = closes[-1]
    amp = (sum((highs[i] - lows[i]) / closes[i] for i in range(len(s))) / len(s)) * 100.0
    lo = last * (1 - amp / 100.0 * 0.55)
    hi = last * (1 + amp / 100.0 * 0.55)
    return (lo, hi, amp,
            [last * (1 - amp / 100.0 * 0.3), last * (1 - amp / 100.0 * 0.5)],
            [last * (1 + amp / 100.0 * 0.3), last * (1 + amp / 100.0 * 0.5)], regime_str)


def range_context(snaps, current=None, lookback=10):
    """近 lookback 个交易日真实高低 + 趋势 + 日内时段倾向（做T 区间位置守卫）。

    current: 实时价（盘中传入，避开昨收滞后）；不传则用末根收盘（T-1 计划/非实时）。
    返回 dict: hi/lo/pos(0~100,%)/cur/downtrend/uptrend/timing。
    """
    if not snaps or len(snaps) < lookback:
        return None
    w = snaps[-lookback:]
    try:
        hi = max(float(b.get('high') or 0) for b in w)
        lo = min(float(b.get('low') or 0) for b in w)
        last = float(w[-1].get('close') or 0)
    except (TypeError, ValueError):
        return None
    if hi <= 0 or lo <= 0 or hi <= lo:
        return None
    cur = float(current) if current else last
    pos = (cur - lo) / (hi - lo) * 100.0
    half = max(1, lookback // 2)
    first, second = w[:half], w[half:]
    ph = max(float(b.get('high') or 0) for b in first)
    pl = min(float(b.get('low') or 0) for b in first)
    ch = max(float(b.get('high') or 0) for b in second)
    cl = min(float(b.get('low') or 0) for b in second)
    downtrend = ch <= ph and cl <= pl
    uptrend = ch >= ph and cl >= pl
    # 日内时段倾向：近10日 上影 vs 下影 主导 → 早盘冲高回落 / 探底回升
    up_w = sum(float(b.get('high') or 0) - max(float(b.get('open') or 0), float(b.get('close') or 0)) for b in w)
    lo_w = sum(max(float(b.get('open') or 0), float(b.get('close') or 0)) - float(b.get('low') or 0) for b in w)
    if up_w > lo_w * 1.3:
        timing = "早盘冲高回落→反T宜9:30-10:00卖"
    elif lo_w > up_w * 1.3:
        timing = "探底回升→正T宜14:30后买"
    else:
        timing = "上下影均衡→按缺口/意图决策"
    return {"hi": round(hi, 2), "lo": round(lo, 2), "pos": round(pos, 1),
            "cur": round(cur, 2), "downtrend": downtrend, "uptrend": uptrend,
            "timing": timing}


def range_guard(st, rc):
    """区间位置+趋势 → 做T 方向修正。返回 (st_override, note, score_delta)。

    核心：下跌趋势创新低(pos<35%) 时，禁止无脑正T接飞刀，改反T/减仓。
    st 取值: BUY('T_BUY') / RTS('RT_SELL') / None(观望)。
    """
    if rc is None:
        return st, "", 0
    pos = rc['pos']
    if rc['downtrend']:
        if pos < 35:
            return RTS, "区间破位(近10日新低+下跌趋势):禁正T接飞刀→反T/减仓", -25
        if pos > 65:
            return RTS, "下跌趋势高位→反T高抛", 0
        return None, "下跌趋势弱势→观望减仓", -15
    if rc['uptrend']:
        if pos > 65:
            return RTS, "上升趋势高位超买→反T", 0
        if pos < 35:
            return BUY, "上升趋势低位→正T低吸", 0
        return st, "上升趋势中位→按意图", 0
    if pos > 70:
        return RTS, "震荡高位→反T高抛", 0
    if pos < 30:
        return BUY, "震荡低位→正T低吸", 0
    return st, "区间中位→按意图", 0


_TT_SECTOR_REPS = {
    '光通信': ['300308', '300502', '002281', '300394'],
    '光模块': ['300308', '300502', '002281', '300394'],
    'CPO': ['300308', '300502', '002281', '300394'],
    '通信设备': ['002281', '000063', '600498'],
    '半导体': ['688981', '002049', '603986'],
    'PCB': ['002463', '300476', '603228'],
}


def _tt_rt_currents(codes):
    """批量实时价 -> {code: {price,pre_close,chg_pct,open,high,low}}（腾讯 qt.gtimg）。失败返回 {}。"""
    try:
        from market.rt_quote import rt_quote
        out = {}
        for c, d in rt_quote(codes).items():
            if isinstance(d, dict) and d.get('price'):
                out[c] = {
                    'price': d['price'],
                    'pre_close': d.get('pre_close', 0.0),
                    'chg_pct': d.get('chg_pct', 0.0),
                    'open': d.get('open', 0.0),
                    'high': d.get('high', 0.0),
                    'low': d.get('low', 0.0),
                }
        return out
    except Exception:
        return {}


def _tt_live_snaps(snaps, rt):
    """把实时价并入末根 K（盘中用实时价替代昨收做当前位），其余日 K 不变。回溯时 rt=None 原样返回。"""
    if not snaps or not rt or not rt.get('price'):
        return snaps
    s = list(snaps)
    last = dict(s[-1])
    p = float(rt['price'])
    last['close'] = p
    last['high'] = max(float(last.get('high') or 0), p, float(rt.get('high') or 0))
    last['low'] = min(float(last.get('low') or 0), p, float(rt.get('low') or 0))
    s[-1] = last
    return s


# code -> 板块 直查（名字不含板块关键词时兜底，如「光迅科技」需归到 光通信）
_TT_CODE_SECTOR = {
    '002281': '光通信', '300308': '光通信', '300502': '光通信', '300394': '光通信',
    '000063': '通信设备', '600498': '通信设备', '688981': '半导体', '002049': '半导体',
    '603986': '半导体', '002463': 'PCB', '300476': 'PCB', '603228': 'PCB',
}


def _tt_sector_trend(name, sector, code=None):
    """返回 (avg5, label) 或 None。板块代表票近5日均涨%；无 kline 退实时当日%。

    2026-10-09：新增 code 直查兜底——名字不含板块词的票（如光迅科技）用 code 映射，
    避免「持仓跌但板块闸永不触发」。
    """
    try:
        key = None
        if code and code in _TT_CODE_SECTOR:
            key = _TT_CODE_SECTOR[code]
        else:
            blob = (name or '') + ' ' + (sector or '')
            for k in _TT_SECTOR_REPS:
                if k in blob:
                    key = k
                    break
        if not key:
            return None
        reps = _TT_SECTOR_REPS[key]
        try:
            from kline.kline_store import load_store
            st = load_store()
            ch = []
            for rp in reps:
                sn = (st.get(rp) or st.get('sz' + rp) or st.get('sh' + rp) or {}).get('snaps') or []
                if len(sn) >= 6:
                    ch.append(sn[-1]['close'] / sn[-6]['close'] * 100 - 100)
            if ch:
                return (round(sum(ch) / len(ch), 2), key)
        except Exception:
            pass
        from market.rt_quote import rt_quote
        q = rt_quote(reps)
        vals = [d['chg_pct'] for d in q.values() if isinstance(d, dict)]
        if not vals:
            return None
        return (round(sum(vals) / len(vals), 2), key)
    except Exception:
        return None


def _tt_synthesize(h, basics, intent_tuple, snaps, asof, extra=None):
    """对齐 APK TSignalSynthesizeNode：基准 50 分 + 8 项加减。

    ① 机构意图 ② K线形态 ③ 外盘情绪 ④ 新闻 ⑤ 技术 ⑥ 日内(PC 无分时=0) ⑦ 大盘 ⑧ 时段
    """
    code = h['code']
    name = h['name']
    qty = h.get('qty', 0)
    intent = intent_tuple[0]
    strong = intent_tuple[2]
    reason = intent_tuple[3]
    rsi = _tt_rsi(basics['closes'], 14) if basics else 50.0
    if intent in (ACC, SHK):
        st = BUY
    elif intent in (DIS, PUL):
        st = RTS
    else:
        st = None
    extra = extra or {}
    patterns = extra.get('patterns') or []
    news_score = int(extra.get('news_score') or 0)
    blocked = bool(extra.get('blocked'))
    blocked_reason = extra.get('blocked_reason') or ''
    ov = extra.get('overseas') or 'NEUTRAL'
    tr = extra.get('trend') or 'NEUTRAL'
    slot_scale = float(extra.get('slot_scale') or 1.0)
    score = 50
    bd = []
    # 区间位置+趋势守卫（2026-10-09）：修正"意图看多但实创新低"的破位误判
    # （如光迅科技 199→150 下跌趋势被误判为正T）。current 留给盘中实时价传入。
    rc = range_context(snaps, current=extra.get('rt_current'))
    if rc is not None:
        st, _rg_note, _rg_delta = range_guard(st, rc)
        if _rg_note:
            score += _rg_delta
            bd.append('区间' + format(_rg_delta, '+d') + '(' + _rg_note + ')')
    # 板块同步下跌 → 禁止接飞刀（2026-10-09 强化）：个股日内转跌且所在板块也跌，正T 直接降级观望
    _stt = extra.get('sector_trend')
    if _stt and extra.get('rt_current'):
        _savg, _slabel = _stt
        _rtp = extra.get('rt_current')
        _rtpre = extra.get('rt_preclose') or 0.0
        _intraday_down = (_rtpre and _rtp < _rtpre * 0.997) or float(extra.get('rt_chg', 0) or 0) < -0.3
        if _savg <= -3.0 and _intraday_down and st == BUY:
            st = None
            bd.append('板块同步跌-硬闸(不接飞刀·' + str(_slabel) + ')')
    _iw = INST_SCALE
    if st == BUY and intent in (ACC, SHK):
        score += int(round(20 * _iw))
        bd.append('机构+' + str(int(round(20 * _iw))) + '(' + _cn_intent(intent) + ')')
    elif st == RTS and intent == DIS:
        score += int(round(20 * _iw))
        bd.append('机构+' + str(int(round(20 * _iw))) + '(出货)')
    elif st == RTS and intent == PUL:
        score -= int(round(30 * _iw))
        bd.append('机构-' + str(int(round(30 * _iw))) + '(拉升中勿卖)')
    elif st == BUY and intent == DIS:
        score -= int(round(15 * _iw))
        bd.append('机构-' + str(int(round(15 * _iw))) + '(出货勿接)')
    elif st == RTS and intent in (ACC, SHK):
        score -= int(round(15 * _iw))
        bd.append('机构-' + str(int(round(15 * _iw))) + '(吸货勿卖)')
    elif intent == NEU:
        bd.append('机构0(意图不明)')
    has_bull = False
    has_bear = False
    for p in patterns:
        if p.get('direction') == 'BULLISH':
            has_bull = True
        if p.get('direction') == 'BEARISH':
            has_bear = True
    if st == BUY and has_bull:
        score += 15
        bd.append('K线+15(看多形态)')
    elif st == RTS and has_bear:
        score += 15
        bd.append('K线+15(看空形态)')
    elif st == BUY and has_bear:
        score -= 10
        bd.append('K线-10(看空形态)')
    elif st == RTS and has_bull:
        score -= 10
        bd.append('K线-10(看多形态)')
    if ov == 'BULLISH':
        if st == BUY:
            score += 10
            bd.append('外盘+10(多头)')
        else:
            score -= 5
            bd.append('外盘-5(多头反T)')
    elif ov == 'BEARISH':
        if st == RTS:
            score += 10
            bd.append('外盘+10(空头)')
        else:
            score -= 15
            bd.append('外盘-15(空头正T)')
    if blocked:
        score -= 20
        bd.append('新闻-20(黑名单)')
    elif news_score > 60:
        score += 5
        bd.append('新闻+5(正面)')
    if st == BUY and 30.0 <= rsi <= 50.0:
        score += 10
        bd.append('技术+10(RSI合理)')
    elif st == RTS and 65.0 <= rsi <= 85.0:
        score += 10
        bd.append('技术+10(RSI超买)')
    if basics and basics['avg_range'] < 0.015:
        score -= 10
        bd.append('技术-10(振幅不足)')
    if tr == 'BEARISH' and st == BUY:
        score -= 10
        bd.append('大盘-10(空头正T)')
    elif tr == 'BULLISH' and st == RTS:
        score -= 10
        bd.append('大盘-10(多头反T)')
    # (8b) 板块趋势（2026-10-09）：光通信等下跌板块禁止无脑正T
    _st = extra.get('sector_trend')
    if _st:
        _savg, _slabel = _st
        if _savg <= -3.0 and st == BUY:
            score -= 10
            bd.append('板块-10(%s继续寻底)' % _slabel)
        elif _savg <= -3.0 and st == RTS:
            score += 5
            bd.append('板块+5(%s弱→反T占优)' % _slabel)
        elif _savg >= 3.0:
            score += 5
            bd.append('板块+5(%s强)' % _slabel)
    # (8c) 2026-11-21 波段组合信号（用户瑞芯微口径）：高抛低吸方向与做T方向一致性
    _sw = extra.get('swing_signal') or {}
    _swa = _sw.get('action')
    if _swa == 'SELL_TRADE' and st == BUY:
        score -= 8; bd.append('波段-8(高位该高抛,不宜正T买)')
    elif _swa == 'SELL_TRADE' and st == RTS:
        score += 8; bd.append('波段+8(高位反T卖占优)')
    elif _swa == 'BUY' and st == BUY:
        score += 8; bd.append('波段+8(低位正T买占优)')
    elif _swa == 'BUY' and st == RTS:
        score -= 8; bd.append('波段-8(低位该低吸,不宜反T卖)')
    # (8d) 2026-11-21 做T作战手册闸：正T六条件全满足/反T高抛≥4项才动手
    _mg = extra.get('manual_gate') or {}
    _mact = _mg.get('action')
    if _mact == 'SELL_FIRST' and st == BUY:
        score -= 12; bd.append('手册闸-12(该反T高抛,不宜正T买)')
    elif _mact == 'SELL_FIRST' and st == RTS:
        score += 12; bd.append('手册闸+12(反T高抛成立)')
    elif _mact == 'BUY_FIRST' and st == BUY:
        score += 12; bd.append('手册闸+12(正T六条件成立)')
    elif _mact == 'BUY_FIRST' and st == RTS:
        score -= 12; bd.append('手册闸-12(该正T低吸,不宜反T卖)')
    elif _mact == 'HOLD' and st in (BUY, RTS):
        score -= 6; bd.append('手册闸-6(未达做T门槛,不动手)')
    # (8f) 2026-11-27 盘前强信号计划（WR<10/>90 + %B + OBV + 1.5ATR + 振幅>=3%）
    # 回测 249笔 单笔+0.149% 胜47.4% 盈亏比1.44（data/stats/wbo_t_opt.json）
    _tp = extra.get('t_plan') or {}
    _tpa = _tp.get('action')
    if _tpa in ('BUY', 'RTS'):
        if (_tpa == 'BUY' and st == BUY) or (_tpa == 'RTS' and st == RTS):
            score += 8; bd.append('盘前参考+8(%s)' % _tpa)
        else:
            score -= 5; bd.append('盘前参考-5(方向冲突:%s)' % _tpa)
    # (8g) 2026-11-27 用户定稿：盘中实时动态做T【主导】
    # 实时量能+VWAP趋势+每票时段经验；权重高于盘前静态计划
    _rt = extra.get('t_realtime') or {}
    _rta = _rt.get('action')
    _rtc = int(_rt.get('confidence') or 0)
    if _rta in ('BUY', 'RTS') and _rtc >= 60:
        if (_rta == 'BUY' and st == BUY) or (_rta == 'RTS' and st == RTS):
            score += 20; bd.append('实时+20(%s 置信%d)' % (_rta, _rtc))
        else:
            score -= 15; bd.append('实时-15(方向冲突:%s)' % _rta)
        if _rt.get('session_hint'):
            bd.append(_rt['session_hint'])
        bd.append('实时 买%s/卖%s' % (_rt.get('buy_px'), _rt.get('sell_px')))
        # 实时信号置信>=80 且方向冲突 → 直接改向（时效性优先）
        if _rtc >= 80 and ((_rta == 'BUY' and st != BUY) or (_rta == 'RTS' and st != RTS)):
            st = BUY if _rta == 'BUY' else RTS
            bd.append('实时改向→%s(置信%d)' % (_rta, _rtc))
    elif _rt.get('reason'):
        bd.append('实时: %s' % _rt['reason'])
    # (8e) 2026-11-26 分时信号（QMT实时1分钟）：数据时效性优先，方向一致加分/冲突减分
    _itd = extra.get('intraday') or {}
    _ita = _itd.get('action')
    if _ita in ('BUY', 'RTS') and int(_itd.get('confidence') or 0) >= 60:
        if _ita == 'BUY' and st == BUY:
            score += 12; bd.append('分时+12(低位正T,%.2f%%)' % _itd.get('dev', 0))
        elif _ita == 'RTS' and st == RTS:
            score += 12; bd.append('分时+12(高位反T,%.2f%%)' % _itd.get('dev', 0))
        elif _ita == 'BUY' and st == RTS:
            score -= 10; bd.append('分时-10(低位该正T,不宜反T)')
        elif _ita == 'RTS' and st == BUY:
            score -= 10; bd.append('分时-10(高位该反T,不宜正T)')
        # 分时方向强于日线意图时，直接改向
        if int(_itd.get('confidence') or 0) >= 75 and st != _ita and _ita in ('BUY','RTS'):
            st = BUY if _ita == 'BUY' else RTS
            bd.append('分时改向→%s(置信%d)' % (_ita, _itd['confidence']))
    # (9) 商品链（期货/库存，2026-10-07 新增）：周期/资源票吃期现联动
    try:
        from util import commodity_chain as _cc 
        _cd, _cr = _cc.t_adjust(st or '', h.get('sector', ''), name,
                                extra.get('commodity_snap'))
        if _cd:
            score += _cd
            bd.append('商品链' + format(_cd, '+d') + '(' + _cr + ')')
    except Exception:
        pass
    # (10) 港股板块联动（2026-10-07 新增）：港股与 A股同源，板块涨跌映射到 A股
    try:
        from screen import hk_sectors as _hk 
        _hd, _hr = _hk.hk_t_adjust(st or '', h.get('sector', ''), name,
                                   extra.get('hk_snap'))
        if _hd:
            score += _hd
            bd.append('港股' + format(_hd, '+d') + '(' + _hr + ')')
    except Exception:
        pass
    raw_conf = max(0.0, min(1.0, score / 100.0))
    conf = max(0.0, min(1.0, raw_conf * slot_scale))
    priority = 'HIGH' if conf >= 0.7 else ('MEDIUM' if conf >= 0.5 else 'LOW')
    action = '观望'
    if st is not None and conf >= MIN_CONF and not blocked:
        if st == BUY:
            action = '正T(低吸高抛·先买后卖)'
        else:
            action = '反T(高抛低吸·先卖后买)'
    lo, hi, amp, buy_tiers, sell_tiers, regime_str = _tt_predict_tiers(_tt_full(code), asof, snaps, current=extra.get('rt_current'))
    pname = patterns[0]['patternName'] if patterns else ''
    note = '机构意图:' + _cn_intent(intent) + '(' + reason + '); K线:' + (pname or '无')
    if regime_str:
        note = note + '; ' + regime_str
    if blocked_reason:
        note = note + '; ' + blocked_reason
    note = note + '; 打分:' + (', '.join(bd) if bd else '无加减')
    if rc is not None:
        _trend = '下跌' if rc['downtrend'] else ('上升' if rc['uptrend'] else '震荡')
        note = note + '; 区间位置' + str(rc['pos']) + '%(' + _trend + ',10日' + str(rc['lo']) + '~' + str(rc['hi']) + '); ' + rc['timing']
    return {
        'code': code, 'name': name, 'qty': qty, 'action': action,
        'signalType': st or 'NONE', 'intent': intent, 'strong': strong,
        'score': score, 'confidence': round(conf, 2), 'priority': priority,
        'signal_cn': _cn_signal(st or 'NONE'), 'intent_cn': _cn_intent(intent),
        'priority_cn': _cn_priority(priority),
        'klinePattern': pname, 'newsScore': news_score,
        'range_low': round(lo, 2), 'range_high': round(hi, 2), 'amp_pct': round(amp, 2),
        'range_pos': rc['pos'] if rc else None,
        'range_10d_lo': rc['lo'] if rc else None,
        'range_10d_hi': rc['hi'] if rc else None,
        'range_trend': ('下跌' if rc and rc['downtrend'] else ('上升' if rc and rc['uptrend'] else '震荡')) if rc else '-',
        'range_timing': rc['timing'] if rc else '-',
        'buy_tiers': [round(x, 2) for x in buy_tiers],
        'sell_tiers': [round(x, 2) for x in sell_tiers],
        'note': note,
        'regime': regime_str,
        'swing_signal': {'action': _sw.get('action', 'HOLD'), 'score': _sw.get('score', 0),
                         'parts': _sw.get('parts', [])} if _sw else None,
        # 2026-11-26 分时做T信号（QMT 1分钟实时）
        'intraday': {k: _itd.get(k) for k in ('action', 'reason', 'confidence', 'vwap',
                                              'pos', 'dev', 'buy_px', 'sell_px')} if _itd else None,
        # 2026-11-27 盘中实时动态做T（主导决策）
        't_realtime': {k: _rt.get(k) for k in ('action','reason','confidence','seg','vwap',
                                               'dev','vol_ratio','trend','session_hint',
                                               'buy_px','sell_px')} if _rt else None,
    }


def _tt_acc(r):
    """做T 推荐结果的账户归属：_tt_synthesize 可能丢字段，按代码回查 _holdings.json。"""
    a = str(r.get("account") or "").strip()
    if a:
        return a
    try:
        try:
            from util import account_labels as _AL 
        except ImportError:
            import importlib
            _AL = importlib.import_module("smalltools.util.account_labels")
        return _AL.of_code(r.get("code"))
    except Exception:
        return "main"


def _tt_render(results, asof, slot_label=''):
    P = chr(37)
    L = []
    L.append('持仓做T定性建议 ' + str(asof) + ('（' + slot_label + '）' if slot_label else ''))
    L.append('口径与 APK t_trade_pipeline.xml 一致：基准50分 + 机构意图/K线/外盘/新闻/技术/大盘 加减')
    L.append('正T=低位吸筹冲高抛；反T=高位派发回落接；按区间低吸档/高抛档挂单')
    L.append('')
    if not results:
        L.append('（无持仓或无K线数据）')
        return '\n'.join(L)
    # 2026-11-06：按 APK 账户分组（apk精选/pc精选/ID1…），不再全池平铺
    results = sorted(results, key=_tt_acc)
    _last_acc = None
    for r in results:
        _acc = _tt_acc(r)
        if _acc != _last_acc:
            try:
                try:
                    from util import account_labels as _AL 
                except ImportError:
                    import importlib
                    _AL = importlib.import_module("smalltools.util.account_labels")
                L.append("【%s】" % _AL.label(_acc))
            except Exception:
                L.append("【%s】" % _acc)
            _last_acc = _acc
        L.append(r['name'] + '(' + r['code'] + ') x' + str(r['qty']) + '  -> ' + r['action'])
        L.append('  ' + str(r.get('priority_cn') or r['priority']) + '优先级 置信'
                 + str(r['confidence']) + ' 得分' + str(r['score'])
                 + ' 机构意图' + str(r.get('intent_cn') or r['intent'])
                 + ' 形态' + (str(r['klinePattern']) or '无'))
        L.append('  区间 ' + str(r['range_low']) + '~' + str(r['range_high']) + '  振幅' + str(r['amp_pct']) + P)
        if r.get('regime'):
            L.append('  大盘: ' + r['regime'])
        L.append('  低吸 ' + '/'.join(str(x) for x in r['buy_tiers'])
                 + '   高抛 ' + '/'.join(str(x) for x in r['sell_tiers']))
        L.append('  ' + r['note'])
        L.append('')
    return '\n'.join(L)

def _tt_plan_of(snaps, price):
    """盘前计划保留作参考（不主导决策）；t_plan_signal 已迁出，缺模块时不阻断 DAG。"""
    try:
        return __import__('t_plan_signal', fromlist=['plan']).plan(snaps[-120:], price)
    except (ImportError, AttributeError, Exception):  # noqa: BLE001
        return {}


def _tt_stage(ctx, key):
    try:
        return ctx.stage_outputs.get(key)
    except Exception:
        return None


def _tt_is_ttrade(ctx):
    return bool(_tt_stage(ctx, 't_hold'))


def _tt_fallback(ctx, node, inputs):
    """非做T链（选股主线）：回退到 usecase_pipeline 原有透传，行为不变。"""
    try:
        import usecase_pipeline as up
        fn = getattr(up, '_passthrough', None)
        if fn:
            return fn(ctx, node, inputs)
    except Exception:
        pass
    return None


def _tt_n_holdings_load(ctx, node, inputs):
    holdings = _tt_load_holdings()
    # 2026-12-20：按逐票操作方式分流 —— 做T管线跑 mode=tt/swing（波段默认也支持做T）；
    # un（解套）由 holdings_mgmt.hm_unwind_check / signal_unwind 处理。
    def _m(h):
        return str(h.get('mode') or 'manual').strip().lower() or 'manual'
    skipped = [h for h in holdings if _m(h) in ('un', 'manual')]
    if skipped:
        try:
            ctx.notes.append('做T管线跳过非自动持仓 %d 只（un 走解套 / manual 手动）：%s' % (
                len(skipped), ','.join(str(h.get('code')) for h in skipped)))
        except Exception:
            pass
    holdings = [h for h in holdings if _m(h) not in ('un', 'manual')]
    data = []
    for h in holdings:
        snaps = _tt_snaps(h['code'])
        data.append({'code': h['code'], 'name': h['name'], 'qty': h['qty'], 'sector': h.get('sector', ''),
                     # 2026-12-16：T+1 闸门需要买入日期
                     'buy_date': h.get('buy_date', ''), 'can_use': h.get('can_use'),
                     'mode': _m(h),
                     'basics': _tt_basics(snaps, 20),
                     'snaps': snaps[-20:] if len(snaps) >= 20 else snaps})
    ctx.stage('t_hold', data)
    return data


def _tt_n_inst_intent(ctx, node, inputs):
    holds = _tt_stage(ctx, 't_hold') or []
    out = {}
    for h in holds:
        it = _tt_inst_intent(h.get('snaps', []), h.get('basics'))
        out[h['code']] = {'intent': it[0], 'direction': it[1], 'strong': it[2], 'reason': it[3]}
    ctx.stage('t_inst', out)
    return out


def _tt_n_candle_pattern(ctx, node, inputs):
    holds = _tt_stage(ctx, 't_hold')
    if not holds:
        return _tt_fallback(ctx, node, inputs)
    nid = getattr(node, 'id', None) or 't_kline'
    m = {}
    for h in holds:
        m[h['code']] = _tt_detect_patterns(h.get('snaps', []), 12)
    ctx.stage(nid, m)
    # PC 执行器（UseCaseRunner.run）会用节点返回值覆盖 stage[node_id]，
    # 故这里必须返回形态映射本身；APK 是节点自写 stageOutput、执行器不覆盖，
    # 所以 APK 可以 return input —— 这是双端执行器差异，勿照抄 APK。
    return m


def _tt_n_news_strength(ctx, node, inputs):
    if not _tt_is_ttrade(ctx):
        return _tt_fallback(ctx, node, inputs)
    nid = getattr(node, 'id', None) or 't_news'
    sc = _TT_ENV.get('news_score')
    if sc is None:
        sc = _tt_news_strength()
    ctx.stage(nid, int(sc))
    return int(sc)


def _tt_n_news_guard(ctx, node, inputs):
    holds = _tt_stage(ctx, 't_hold')
    if not holds:
        return _tt_fallback(ctx, node, inputs)
    nid = getattr(node, 'id', None) or 't_nguard'
    snaps_map = {}
    for h in holds:
        snaps_map[h['code']] = h.get('snaps', [])
    nm = {}
    for h in holds:
        nm[h['code']] = h.get('name', '')
    res = _tt_news_guard([h['code'] for h in holds], snaps_map, nm)
    ctx.stage(nid, res)
    blocked = {}
    for c in res['blockedCodes']:
        blocked[c] = [res['blockedReasons'].get(c, '黑名单')]
    ctx.stage('t_nguard_blocked', blocked)
    return res


def _tt_n_signal_synthesize(ctx, node, inputs):
    holds = _tt_stage(ctx, 't_hold') or []
    intents = _tt_stage(ctx, 't_inst') or {}
    candles = _tt_stage(ctx, 't_kline') or {}
    news_score = _tt_stage(ctx, 't_news')
    if news_score is None:
        news_score = _TT_ENV.get('news_score') or 0
    guard_blocked = _tt_stage(ctx, 't_nguard_blocked') or {}
    asof = _TT_ENV.get('asof') or getattr(ctx, 'asof', None) or _tt_next_trade_date()
    _live = (asof >= datetime.date.today().strftime('%Y-%m-%d'))
    cur_map = _tt_rt_currents([h['code'] for h in holds]) if _live else {}
    out = []
    for h in holds:
        # 2026-12-16 用户口径：**持仓需满 T+1 才有做T信号**。
        # 当天买入（T+0）的票 → 不产出做T信号（原来当天就能出，例如今天刚买的德龙汇能）。
        _t1_ok, _t1_why = _tt_t1_gate(h, asof=asof)
        if not _t1_ok:
            out.append({
                'code': h['code'], 'name': h.get('name', ''), 'qty': h.get('qty', 0),
                'sector': h.get('sector', ''),
                'action': 'HOLD', 'score': 0, 'action_label': '观望（T+1 未满）',
                't1_blocked': True, 't1_reason': _t1_why,
                'reason': _t1_why, 'asof': asof,
            })
            continue
        it = intents.get(h['code']) if isinstance(intents, dict) else None
        intent_t = (it['intent'], it.get('direction'), it.get('strong', False), it.get('reason', '')) if it else (NEU, NEU, False, '无')
        br = ''
        if h['code'] in guard_blocked:
            v = guard_blocked.get(h['code'])
            br = v[0] if isinstance(v, list) else str(v)
        extra = {
            'patterns': candles.get(h['code']) or [],
            'news_score': news_score,
            'blocked': h['code'] in guard_blocked,
            'blocked_reason': br,
            'overseas': _TT_ENV.get('overseas', 'NEUTRAL'),
            'trend': _TT_ENV.get('trend', 'NEUTRAL'),
            'slot_scale': _TT_ENV.get('slot_scale', 1.0),
            'rt_current': (cur_map.get(h['code']) or {}).get('price'),
            'rt_preclose': (cur_map.get(h['code']) or {}).get('pre_close'),
            'rt_chg': (cur_map.get(h['code']) or {}).get('chg_pct', 0.0),
            'sector_trend': _tt_sector_trend(h.get('name', ''), h.get('sector', ''), h.get('code', '')),
            # 2026-11-21 波段组合信号（用户瑞芯微口径）：做T高抛低吸，非清仓依据
            'swing_signal': _tt_swing(h.get('snaps', [])),
            # 2026-11-21 做T作战手册闸
            'manual_gate': (lambda: __import__('t_manual_gate', fromlist=['gate']).gate(
                h.get('snaps', [])))() if len(h.get('snaps', []))>=65 else {'action':'HOLD','score':0},
            # 2026-11-26 分时做T信号（QMT实时1分钟K线，数据时效性）
            'intraday.intraday': (lambda: __import__('intraday.intraday_t_signal', fromlist=['load_minute','analyze']).analyze(
                __import__('intraday.intraday_t_signal', fromlist=['load_minute']).load_minute(
                    h.get('code', '')),
                (cur_map.get(h['code']) or {}).get('price')))() if cur_map is not None else {},
            # 2026-11-27 用户定稿：盘中实时动态做T（方向闸+实时量能+VWAP+时段经验）
            't_realtime': (lambda: __import__('intraday.intraday_realtime_t', fromlist=['analyze']).analyze(
                h.get('code', ''), (cur_map.get(h['code']) or {}).get('price'),
                snaps=h.get('snaps', []),
                index_snaps=(lambda: __import__('kline_store',fromlist=['load_store']).load_store()
                             .get('sh000001',{}).get('snaps') or [])()))(),
            # 盘前计划保留作参考（不主导决策）
            't_plan': _tt_plan_of(h.get('snaps', []),
                                  (cur_map.get(h['code']) or {}).get('price')),
        }
        rec = _tt_synthesize({'code': h['code'], 'name': h['name'], 'qty': h.get('qty', 0), 'sector': h.get('sector', '')},
                             h.get('basics'), intent_t, h.get('snaps', []), asof, extra)
        out.append(rec)
    ctx.stage('t_synth', out)
    return out


def _tt_n_recommend_save(ctx, node, inputs):
    recs = _tt_stage(ctx, 't_synth') or []
    asof = _TT_ENV.get('asof') or _tt_next_trade_date()
    _TT_LAST['date'] = asof
    _TT_LAST['recommendations'] = recs
    try:
        data = {'date': asof, 'recommendations': recs}
        json.dump(data, open(os.path.join(ROOT, 'data', 't_trade_recommendations.json'), 'w', encoding='utf-8'),
                  ensure_ascii=False, indent=2)
    except Exception as e:
        sys.stderr.write('t_recommend_save failed: ' + str(e) + '\n')
    ctx.stage('t_recos', recs)
    return recs


def _tt_n_trade_eval(ctx, node, inputs):
    return _tt_n_signal_synthesize(ctx, node, inputs)


MODULES = {
    't_holdings_load': _tt_n_holdings_load,
    't_inst_intent': _tt_n_inst_intent,
    't_signal_synthesize': _tt_n_signal_synthesize,
    't_recommend_save': _tt_n_recommend_save,
    't_trade_eval': _tt_n_trade_eval,
    'candle_pattern': _tt_n_candle_pattern,
    'news_strength': _tt_n_news_strength,
    'news_guard': _tt_n_news_guard,
}


def register_t_trade_modules(target=None):
    import usecase_pipeline as up
    reg = target if target is not None else getattr(up, 'NODE_IMPLS', None)
    if reg is None:
        reg = {}
        up.NODE_IMPLS = reg
    for name, fn in MODULES.items():
        reg[name] = fn
    # 2026-10-11 一并注册持仓信号三合一节点（signal_*_pipeline）
    try:
        from signals import signal_lib as _sig
        _sig.register_signal_modules(up)
    except Exception:
        pass
    return reg

def _tt_usecases_dir():
    p = os.path.join(ROOT, 'app', 'src', 'main', 'assets', 'usecases')
    return p if os.path.isdir(p) else None


def run_t_trade(asof=None, use_realtime=None):
    """直接计算（不经 DAG）。盘中实时价并入当前位；回溯(asof 为过去日期)时退 daily 收盘。"""
    if not asof:
        asof = _tt_next_trade_date()
    if use_realtime is None:
        use_realtime = (asof >= datetime.date.today().strftime('%Y-%m-%d'))
    holdings = [h for h in _tt_load_holdings()
                if str(h.get('mode') or 'manual').strip().lower() not in ('un', 'manual')]
    scale, slabel = _tt_slot_scale()
    ov, tr = _tt_market_ctx()
    news_score = _tt_news_strength()
    items = _tt_news_items()
    snaps_map = {}
    for h in holdings:
        snaps_map[h['code']] = _tt_snaps(h['code'])
    name_map = {}
    for h in holdings:
        name_map[h['code']] = h.get('name', '')
    guard = _tt_news_guard([h['code'] for h in holdings], snaps_map, name_map, items)
    cur_map = _tt_rt_currents([h['code'] for h in holdings]) if use_realtime else {}
    results = []
    for h in holdings:
        snaps = snaps_map.get(h['code']) or []
        if not snaps:
            continue
        rt = cur_map.get(h['code'])
        live = _tt_live_snaps(snaps, rt) if rt else snaps
        basics = _tt_basics(live, 20)
        it = _tt_inst_intent(live, basics)
        extra = {
            'patterns': _tt_detect_patterns(snaps, 12),
            'news_score': news_score,
            'blocked': h['code'] in guard['blockedCodes'],
            'blocked_reason': guard['blockedReasons'].get(h['code'], ''),
            'overseas': ov, 'trend': tr, 'slot_scale': scale,
            'rt_current': rt['price'] if rt else None,
            'rt_preclose': rt.get('pre_close') if rt else None,
            'rt_chg': rt.get('chg_pct') if rt else 0.0,
            'sector_trend': _tt_sector_trend(h.get('name', ''), h.get('sector', ''), h.get('code', '')),
            # 2026-11-21 波段组合信号（做T高抛低吸）
            'swing_signal': _tt_swing(live),
            # 2026-11-21 做T作战手册闸
            'manual_gate': (lambda: __import__('t_manual_gate', fromlist=['gate']).gate(
                live))() if len(live)>=65 else {'action':'HOLD','score':0},
            # 2026-11-26 分时做T信号（QMT实时1分钟K线）
            'intraday.intraday': (lambda: (lambda m: __import__('intraday.intraday_t_signal', fromlist=['analyze']).analyze(
                __import__('intraday.intraday_t_signal', fromlist=['load_minute']).load_minute(
                    h.get('code', '')), (m.get(h.get('code')) or {}).get('price')))(cur_map))(),
            # 2026-11-27 盘中实时动态做T（含方向闸）
            't_realtime': __import__('intraday.intraday_realtime_t', fromlist=['analyze']).analyze(
                h.get('code', ''), (cur_map.get(h.get('code')) or {}).get('price'),
                snaps=live,
                index_snaps=(__import__('kline_store',fromlist=['load_store']).load_store()
                             .get('sh000001',{}).get('snaps') or [])),
            't_plan': _tt_plan_of(live, (cur_map.get(h['code']) or {}).get('price')),  #
                # t_plan_signal 已迁出，不再调用
        }
        results.append(_tt_synthesize(h, basics, it, live, asof, extra))
    _tt_persist(asof, results)
    return results, _tt_render(results, asof, slabel)


def _tt_persist(asof, results):
    _TT_LAST['date'] = asof
    _TT_LAST['recommendations'] = results
    try:
        data = {'date': asof, 'recommendations': results}
        json.dump(data, open(os.path.join(ROOT, 'data', 't_trade_recommendations.json'), 'w', encoding='utf-8'),
                  ensure_ascii=False, indent=2)
        json.dump(data, open(os.path.join(ROOT, 'data', 't_trade_recommendations_' + str(asof) + '.json'), 'w', encoding='utf-8'),
                  ensure_ascii=False, indent=2)
    except Exception as e:
        sys.stderr.write('t_trade save failed: ' + str(e) + '\n')


def run_t_trade_dag(asof=None):
    """走与 APK 完全相同的 usecase（t_trade_usecase.xml → t_trade_pipeline.xml）。"""
    udir = _tt_usecases_dir()
    if udir and udir not in sys.path:
        sys.path.insert(0, udir)
    sp = os.path.join(ROOT, 'smalltools')
    if sp not in sys.path:
        sys.path.insert(0, sp)
    import usecase_pipeline as up
    register_t_trade_modules(getattr(up, 'NODE_IMPLS', None))
    if not asof:
        asof = _tt_next_trade_date()
    scale, slabel = _tt_slot_scale()
    ov, tr = _tt_market_ctx()
    _TT_ENV.update({'asof': asof, 'slot_scale': scale, 'overseas': ov,
                    'trend': tr, 'news_score': _tt_news_strength()})
    try:
        up.UseCaseRunner('t_trade').run()
    except Exception as e:
        sys.stderr.write('t_trade usecase run failed: ' + str(e) + '\n')
    recs = _TT_LAST.get('recommendations') or []
    if not recs:
        return run_t_trade(asof)
    return recs, _tt_render(recs, _TT_LAST.get('date') or asof, slabel)


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('--push', action='store_true')
    ap.add_argument('--asof', default=None)
    ap.add_argument('--dag', action='store_true')
    args = ap.parse_args()
    if args.dag:
        results, text = run_t_trade_dag(args.asof)
    else:
        results, text = run_t_trade(args.asof)
    print(text)
    if args.push:
        asof = _TT_LAST.get('date') or _tt_next_trade_date()
        tmp = os.path.join(ROOT, 'data', '_t_trade_push.txt')
        open(tmp, 'w', encoding='utf-8').write(text)
        cli = os.path.join(ROOT, 'smalltools', 'push/push_text_cli.py')
        subprocess.run([sys.executable, cli, '--title', '持仓做T定性建议 ' + str(asof), '--file', tmp],
                       creationflags=_NOWIN)


if __name__ == '__main__':
    main()
