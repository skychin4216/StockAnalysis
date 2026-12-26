# -*- coding: utf-8 -*-
"""WBO 短线选股（Wave + BB + OBV 波谷共振，2026-11-26 用户定稿）。

用户口径：
- 短线删除三态，只保留主战场：波谷 + BB/OBV 谷拐上买，波峰 + BB/OBV 峰拐下卖。
- 让短线选股调用埋伏（股池四页候选），满足条件直接生成订单。
- 中长线保持三态/四相不变。

本模块是 PC 单一事实源，APK 端 WaveMainBattleNode.kt 镜像同判据。
名字 WBO = Wave-BB-OBV Confluence（浪底三合）。

买点：近 3 日内出现 [底分型/缠论谷 或 ZigZag5% 转折] + BB/OBV 谷拐上 + 可选动态连跌
卖点：波峰形态 + BB/OBV 峰拐下 → 清仓
"""
from __future__ import print_function
import os, sys, json, statistics
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)
from util import bootstrap as _bs_path 
_bs_path.ensure_path()
from wave.wave_main_battle import (is_buy as _mb_buy, is_sell as _mb_sell,
                                   mark as _mb_mark, chan3_hit as _chan3_hit,
                                   limit_pullback_hit as _limit_pullback)
from wave.elliott_wave import wave_signals as _wave_signals
# 2026-12-15：C 档新增 D型+共振+MACD 腿（用户口径）
from tools.turning_d import turning_d_signal as _turning_d
from phase import phase4_indicators as _td_ind
from signals.macd_turn import macd_turn as _macd_turn
from wave.wave_system_bt import build_turn_maps
from resonance.resonance_pool import pool_codes


def _amp_ge3(snaps, i, thr=3.0):
    """振幅>=3%（消融回测最优单因子）。"""
    if i < 20:
        return False
    amps = []
    for k in range(i-19, i+1):
        if k <= 0:
            continue
        pc = float(snaps[k-1]['close'])
        if pc > 0:
            amps.append((float(snaps[k]['high']) - float(snaps[k]['low'])) / pc * 100)
    return statistics.median(amps) >= thr if amps else False


def _sell_conflict(snaps, hit):
    """买点 hit 当日及之后（到末根）是否又出现主战场卖点 → 卖出信号冷却。

    2026-12-06 用户实例：张江高科 sh600895 在 12-01/12-02 明确给出
    「波峰+BB/OBV峰拐下→清仓」（sell_check=True），但旧 scan_short 只看
    「近 3 日有没有 WBO 买点」，卖点不参与选股 → 12-04 连涨后创 60 日新高
    仍可能被推为候选。卖点是清仓级硬信号，买点之后出现即作废。
    """
    for i in range(max(30, hit), len(snaps)):
        try:
            if _mb_sell(snaps[:i+1], i):
                return True, str(snaps[i].get('date') or '')
        except Exception:
            continue
    return False, ''


def _chase_risk(snaps, up_min=3, near=-0.02):
    """末根起连涨天数 + 是否贴近/创 60 日新高（追高）→ (up, near_high, pos60)。"""
    up = 0
    for i in range(len(snaps) - 1, 0, -1):
        c0 = float(snaps[i].get('close') or 0)
        c1 = float(snaps[i-1].get('close') or 0)
        if c1 > 0 and c0 > c1:
            up += 1
        else:
            break
    win = snaps[-60:]
    hi = 0.0
    for x in win:
        try:
            hi = max(hi, float(x.get('high') or x.get('close') or 0))
        except Exception:
            pass
    c = float(snaps[-1].get('close') or 0)
    p60 = (c / hi - 1) if (hi and c) else None
    return up, (p60 is not None and p60 >= near), p60


def _cooldown_mode():
    """卖出信号冷却：on=硬否决（默认，A/B 支持）/ report=只标注扣分 / off=关（A/B 对照用）。"""
    return str(os.environ.get('WBO_SELL_COOLDOWN', 'on')).strip().lower()


def _chase_mode():
    """连涨追高：report=只标注扣分（默认）/ on=硬否决 / off=关。

    A/B（47 锚点 / 1210 笔）：只否决卖出信号组 top5 fwd5 0.165%→0.195%（正增量）；
    只否决追高组 0.165%→0.072%（负增量，n=5 不可信）→ 追高保持 report。
    """
    return str(os.environ.get('WBO_CHASE_GATE', 'report')).strip().lower()


def _pos60_gate_mode():
    """信号日「贴顶闸」：off=关（**默认**）/ report=标注扣分 / on=硬否决。

    2026-12-15 归因（smalltools/bt/loss_attribution.py，141 锚点 / 599 笔）结论：
    「选到跌的票」的真实机制是**选到涨太多的票（追高）**——买入日 pos60 贴顶组（85~100）
    胜率 44.0%、PF 1.90，而极低位组（0~30）胜 66.7%、PF 4.46；短线 A 档在强势大盘时
    81% 的选中票 pos60>85（跌透时仅 17%）。
    现有 `_chase_risk` 只查**末根**且要求「连涨≥3 日」→ 贴顶票大量漏过，本闸按**信号日**判定。

    ⚠ **组合级 A/B 证伪，默认 off**（smalltools/wbo/wbo_pos60_gate_prod_bt.py，
    921 锚点 / 4232 候选 / 2008-2026 生产同款 scan_short + top5 重排）：
      硬否决 on  → 轮均 fwd5 **−0.113pp**、PF 1.03→1.00、兑现≥3% −0.8pp
      标注 report → 轮均 +0.012pp（噪声）、兑现≥3% **−1.4pp**
      峰值止盈口径（ret_t3）下同样为负（on −0.513pp）。
    原因 = **选择效应**：剔掉贴顶票后由排序更靠后的票补位，补位票同样差。
    代码与诊断字段（extra.pos60_sig）保留，阈值 WBO_POS60_THR 可调，供后续复核。
    """
    return str(os.environ.get('WBO_POS60_GATE', 'off')).strip().lower()


def _pos60_gate_thr():
    """贴顶闸阈值：信号日收盘在近 60 日收盘**区间位置**（0~100，>= 阈值即贴顶）。"""
    try:
        return float(os.environ.get('WBO_POS60_THR', '75'))
    except Exception:
        return 75.0


def _pos60_range(snaps, i):
    """i 日（含）收盘在近 60 日收盘区间的位置 0~100。

    同 `smalltools/bt/wbo_pos60_gate_bt._pos60_at` 口径（只用收盘价，不含未来数据）。
    注意与 `extra['pos60']`（距 60 日**高**的百分比，通常为负）不是同一个量。
    """
    if i < 0 or i >= len(snaps):
        return None
    win = []
    for s in snaps[max(0, i - 59):i + 1]:
        try:
            c = float(s.get('close') or 0)
        except Exception:
            c = 0.0
        if c > 0:
            win.append(c)
    if len(win) < 2:
        return None
    lo, hi = min(win), max(win)
    if hi <= lo:
        return 50.0
    try:
        cur = float(snaps[i].get('close') or 0)
    except Exception:
        cur = 0.0
    return (cur - lo) / (hi - lo) * 100.0


# ── 四大指数闸（2026-12-13 用户口径「选股一定要考虑四大指数」）────────────
# 四大指数 = 上证 sh000001 / 科创50 sh000688 / 创业板 sz399006 / 深证成指 sz399001
# 判据：指数 close>MA20 且 MA20(今)>MA20(5日前) 记「UP」。
# 回测（48 锚点 2015-01~2026-12 step3，183 笔短线，明细
# data/backtest/accuracy/_partial_2026-12-08_all-s3.jsonl）：
#   UP 0 个 54.7%/+1.56% | 1 个 55.2%/+1.36% | 2 个 41.4%/-0.34%
#   3 个 43.8%/-1.05% | 4 个 32.4%/-0.66%
#   剔除 UP>=2 → 104 笔 54.8%/+1.50%（被剔除 79 笔 38.0%/-0.62%）
# 结论：短线是低吸型，四大指数集体走强 = 位置高 = 追高失败率高。
FOUR_IDX = (('sh000001', '上证'), ('sh000688', '科创50'),
            ('sz399006', '创业板'), ('sz399001', '深证成指'))


def _idx_mode():
    # 2026-12-26 用户确认：默认 on 使「三类买点豁免四指数闸」真正改变短线选票；
    # report=只标注 / off=不干预 仍可用环境变量显式回退。
    return (os.environ.get('SHORT_IDX_GATE') or 'on').strip().lower()


def _idx_up_threshold():
    try:
        return int(os.environ.get('SHORT_IDX_GATE_UP') or 2)
    except (TypeError, ValueError):
        return 2


def four_index_state(store, asof=None):
    """返回 (up_count, detail)；指数数据不足 2 个时返回 (None, detail) 由调用方 fail-open。"""
    detail = {}
    up = 0
    got = 0
    for code, label in FOUR_IDX:
        snaps = [s for s in ((store.get(code) or {}).get('snaps') or [])
                 if s.get('close') and (asof is None or str(s.get('date')) <= asof)]
        if len(snaps) < 25:
            continue
        cl = [float(s['close']) for s in snaps]
        i = len(cl) - 1
        ma20 = sum(cl[i - 19:i + 1]) / 20.0
        ma20_prev = sum(cl[i - 24:i - 4]) / 20.0
        st = 'UP' if (cl[i] > ma20 and ma20 > ma20_prev) else (
            'DOWN' if (cl[i] < ma20 and ma20 <= ma20_prev) else 'MID')
        got += 1
        up += 1 if st == 'UP' else 0
        detail[label] = st
    if got < 2:
        return None, detail
    return up, detail


def four_index_gate(items, store, asof=None):
    """四大指数闸：on=整轮不新开（默认）/ report=只标注 / off=不干预。

    2026-12-26 用户口径：三类买点（恐慌/左侧共振/右侧确认）任一成立 → 豁免四指数闸，
    结合短线选股**强制打底仓**（top3 标 buy_point_base/base_position），通知同步标注买点。
    与 APK `BuyPointGate.evaluate` + `FourIndexGate.apply` 同口径。
    """
    mode = _idx_mode()
    if mode == 'off' or not items:
        return items
    if str(os.environ.get('SHORT_BUY_POINT_BASE', '1') or '1').strip().lower() in ('0', 'off', 'false', 'no'):
        buy_ok, bp = False, {}
    else:
        try:
            from market import buy_point_signal as BPS
            # 使用全池默认 store（与抄底/回补闸一致），短线宇宙子集会低估恐慌跌停家数
            buy_ok, bp = BPS.gate_ok(asof=asof)
        except Exception:  # noqa: BLE001
            pass
    if buy_ok:
        label = bp.get('label') or '三类买点'
        tag = '🟢 三类买点·%s(%s) → 大盘买点日 WBO 巡诊最佳票·强制打底仓' % (
            label, bp.get('date') or '')
        # 2026-12-27 用户口径：三类买点是「四个大盘」信号，不是个股信号；
        # 大盘买点日当天按 WBO 打分巡诊最佳票入手（不是只豁免指数闸）。
        if not items:
            # 硬门槛把候选全砍空时，放宽 pick_quality_gate/四指数闸再跑一次 WBO 巡诊
            _old = {k: os.environ.get(k) for k in
                    ('SHORT_IDX_GATE', 'SHORT_BUY_POINT_BASE', 'PICK_QUALITY_GATE')}
            try:
                os.environ['SHORT_IDX_GATE'] = 'off'
                os.environ['SHORT_BUY_POINT_BASE'] = '0'
                os.environ['PICK_QUALITY_GATE'] = 'off'
                items = scan_short(store, asof=asof, max_items=max(5, len(items) + 5),
                                   main_board=True)
                for _it in items:
                    _it.setdefault('extra', {})['buy_point_patrol_fallback'] = True
            except Exception:  # noqa: BLE001
                items = []
            finally:
                for k, v in _old.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v
        items.sort(key=lambda x: (-(x.get('score') or 0), x.get('code') or ''))
        for i, it in enumerate(items):
            ex = it.setdefault('extra', {})
            ex['buy_point_base'] = i < 3
            ex['buy_point_patrol'] = True
            ex['wbo_patrol'] = True
            ex['buy_point_label'] = label
            ex['buy_point_types'] = bp.get('types') or []
            ex['buy_point_date'] = bp.get('date') or ''
            if i < 3:
                ex['base_position'] = True
            it['reason'] = ('%s ｜%s%s' % (it.get('reason') or '', tag,
                                          '·底仓' if i < 3 else '')).strip()
        return items
    up, detail = four_index_state(store, asof)
    if up is None:
        return items
    thr = _idx_up_threshold()
    tag = '四大指数UP %d/%d（%s）' % (
        up, len(FOUR_IDX), ' '.join('%s%s' % (k, v) for k, v in detail.items()))
    hot = up >= thr
    for it in items:
        ex = it.setdefault('extra', {})
        ex['idx_up'] = up
        ex['idx_state'] = dict(detail)
        if hot:
            ex['idx_gate'] = tag
            it['reason'] = ('%s ｜⚠%s' % (it.get('reason') or '', tag)).strip()
    if hot and mode == 'on':
        return []
    return items


def _d_market_ok(store, snaps, i, snap):
    """D 型直达单的大盘闸（2026-12-15 回测 market_gate_bt.json）。

    · 大盘三态 = state3(sh000001 截至信号日)，强势 → 禁 D（n=98 PF0.89）
    · 大盘高开 >0.5% → 禁 D（祖训「高开要跑」，高仓位直达单更谨慎）
    · 个股高开 >5% 且非龙头 → 禁 D（全样本胜36.5%/PF1.35）
    回退：指数数据不足 → 放行（fail-open，与 four_index_gate 一致）。
    """
    try:
        from market.market_env import state3
        _idx = (store.get('sh000001') or {}).get('snaps') or []
        _idx = [s for s in _idx if s.get('close') and str(s.get('date')) <= str(snap.get('date'))]
        if len(_idx) < 30:
            return True
        if state3(_idx).get('label') == '强势':
            return False
        _o = float(_idx[-1].get('open') or 0)
        _pc = float(_idx[-2].get('close') or 0)
        if _o > 0 and _pc > 0 and (_o / _pc - 1) * 100 > 0.5:
            return False
        _so = float(snap.get('open') or 0)
        _spc = float(snaps[i - 1].get('close') or 0) if i >= 1 else 0
        if _so > 0 and _spc > 0 and (_so / _spc - 1) * 100 > 5.0:
            return False
    except Exception:
        return True
    return True


def _wave_a():
    """A 档是否用波浪（2026-12-14 用户口径「把 A 改成波浪理论」）。

    回测 `smalltools/bt/elliott_bt.py`（确认日买入，无未来函数）：
      A档分形5  +0.85%/胜47.5%/PF1.49  ·  都用·自适应K3 +1.38%/胜45.3%/PF1.67
    回退：`WBO_WAVE_A=off` 恢复分形5。
    """
    return (os.environ.get('WBO_WAVE_A') or 'on').strip().lower() not in ('0', 'off', 'false', 'no')


def _schemes_allow():
    """WBO 档位开关（单一事实源）。

    2026-12-15 现行档位（代码内 scheme 标记为准）：
      A = 波浪（C浪末端低吸 + 1/3浪突破追，ATR 自适应；默认档）
      B = 共振≥3 + MACD 绿翻红（回测 PF1.84 胜48.4%）
      C = 涨停后回踩低吸 + 竞价龙头秒板零炸（兑现51.5%/均最高+5.33%）
      D = D 型转折确认日买（直达订单；强势大盘禁入）
      E = 深跌长下影 + 右侧确认（2026-12-15 新增，回测右侧确认 PF6.77/兑现82.5%）

    ⚠ 上面的 docstring 早期版本写过一套「A=分形5/B=直达/C=并集/D=涨停回踩」的
      旧映射，与代码实际 scheme 标记不符，已于 2026-12-15 校正（勿再照旧文案改代码）。

    WBO_SCHEMES 默认 'A'（只跑 A 档）。含 'E' 才启用 E 档。
    """
    raw = (os.environ.get('WBO_SCHEMES') or 'A').replace(' ', '')
    return {x.upper() for x in raw.split(',') if x}


def wave_valley_hit(snaps, hit=None):
    """wave谷双拐（单一事实源，PC 短线 WBO 与 APK WboShort 同口径）。

    判据与 `ambush/ambush_source_stats.py` 五条件之一 / `bt/ambush_compare_bt.py` ⑫ 一致：
      ① 收盘上穿 BOLL 下轨：`close[t-1] <= ma20-2sd` 且 `close[t] > ma20-2sd`；
      ② OBV 谷拐上：`obv[t] > obv[t-1]` 且 `obv[t-1] <= min(obv[t-4:t])`；
      ③ 信号日口径（2026-12-26 细化）：当天买共振>=3 且 当天无卖点
         （resonance_gate._res_maps 同日原始计数）。
    只用 `snaps[:hit+1]`（无未来函数）；便宜判据先算，命中才会做重的共振计算。
    """
    bars = list(snaps[:hit + 1]) if hit is not None else list(snaps or [])
    n = len(bars)
    if n < 25:
        return False
    cl = [float(s.get('close') or 0) for s in bars]
    vol = [float(s.get('volume') or 0) for s in bars]
    if min(cl) <= 0:
        return False
    w = cl[-20:]
    m = sum(w) / 20.0
    sd = (sum((x - m) ** 2 for x in w) / 20.0) ** 0.5
    if sd <= 1e-9:
        return False
    dn = m - 2 * sd
    if not (cl[-2] <= dn and cl[-1] > dn):
        return False
    obv = [0.0] * n
    for i in range(1, n):
        obv[i] = obv[i - 1] + (vol[i] if cl[i] > cl[i - 1] else
                               (-vol[i] if cl[i] < cl[i - 1] else 0.0))
    if not (obv[-1] > obv[-2] and obv[-2] <= min(obv[-5:-1])):
        return False
    try:
        from resonance.resonance_gate import _res_maps, signal_day_ok
        bm, sm = _res_maps(bars, 0, 1)
        return signal_day_ok(bm.get(n - 1, 0), sm.get(n - 1, 0), 3)
    except Exception:  # noqa: BLE001
        return False


def scan_short(store, asof=None, max_items=5, lookback_days=3, main_board=True):
    """短线主战场扫描：从股池四页候选里挑近 lookback_days 日出现买点的票。

    返回 [(dict item)]，字段与 usecase_screen 的订单 item 对齐：
      code/name/score/reason/extra/limit_up
    """
    # 2026-11-26 用户任务6：共振埋伏信号接入短线加权
    # 近期回溯 n=9 D+1~D+5 胜率100%/均+14.85%（样本小，仅作加分不当硬门槛）
    resonance_bonus = {}
    try:
        _rp = os.path.join(ROOT, 'data', 'picks', 'resonance_ambush.json')
        _rd = json.load(open(_rp, encoding='utf-8'))
        for _grp in (_rd.get('groups') or []):
            for _it in (_grp.get('items') or _grp.get('hits') or []):
                _code = _it.get('code') or ''
                if _code:
                    resonance_bonus[_code] = resonance_bonus.get(_code, 0) + 20
    except Exception:
        pass
    # 2026-12-21 规则3/8.2：把独立短线库 kline_store_short.json（动态补票，如 003021 兆威机电）
    # 合并进扫描宇宙。短线库是 smalltools/ingest/dynamic_kline.py 维护的「主库没有的小票补线」
    # 独立文件；之前只有 quad_refresh/usecase_screen 的 short_cache 会并，直接调用
    # scan_short 仍扫不到 → 这里统一并入，并把库内代码追加进候选宇宙（标记 source=short_store）。
    _short_codes = []
    try:
        from ingest import dynamic_kline as _DK
        _short = _DK.load_short_store() or {}
        if _short:
            _work = dict(store)
            for _sc, _se in _short.items():
                _cur = _work.get(_sc)
                if _cur is None or len((_se or {}).get('snaps') or []) > len((_cur or {}).get('snaps') or []):
                    _work[_sc] = _se
                _short_codes.append(_sc)
            store = _work
    except Exception:
        _short_codes = []
    _universe = list(pool_codes(store))
    _seen = {x[0] for x in _universe}
    for _sc in _short_codes:
        if _sc not in _seen and not str(_sc).startswith(('sh000', 'sz399')):
            _universe.append((_sc, 'short_store'))
            _seen.add(_sc)
    c = []
    for code, source in _universe:
        item = store.get(code) or {}
        if code.startswith(('sh000', 'sz399')):
            continue
        if main_board:
            from resonance.resonance_executor import is_main_board
            if not is_main_board(code):
                continue
        snaps = [s for s in (item.get('snaps') or [])
                 if s.get('close') and (asof is None or s.get('date', '') <= asof)]
        if len(snaps) < 90:
            continue
        # 近 N 日内任意一天出现主战场买点（不是只看末根）
        # 2026-12-14：A 档改波浪（C浪末端低吸 + 1/3浪突破追，ATR 自适应阈值），
        # 每只票只预计算一次信号集合；WBO_WAVE_A=off 可回退分形5。
        use_wave = _wave_a()
        wave_sig = set()
        if use_wave:
            try:
                _h = [float(s.get('high') or s.get('close') or 0) for s in snaps]
                _l = [float(s.get('low') or s.get('close') or 0) for s in snaps]
                _c = [float(s.get('close') or 0) for s in snaps]
                if min(_h) > 0 and min(_l) > 0 and min(_c) > 0:
                    wave_sig = _wave_signals(_h, _l, _c, mode='both', adaptive=True, k=3.0)
            except Exception:
                wave_sig = set()
        hit = None
        mark = {}
        for k in range(1, lookback_days + 1):
            i = len(snaps) - k
            if i < 30:
                break
            buy_ok = (i in wave_sig) if use_wave else _mb_buy(snaps, i)
            if buy_ok:
                hit = i
                mark = ({'flag': '🎯A·波浪', 'scheme': 'A', 'color': '#42A5F5'}
                        if use_wave else _mb_mark(snaps, i))
                break
        # ── 2026-12-15 用户最终档位映射（与 wbo_abcd_bt 回测同定义）──
        _allow = _schemes_allow()
        # C = 涨停后回踩低吸 + 竞价龙头秒板零炸（都属龙头相关票）
        if hit is None and ('C' in _allow or 'D' in _allow):
            for k in range(1, 7):
                i = len(snaps) - k
                if i < 30: break
                try:
                    if _limit_pullback(snaps, i):
                        hit = i; mark = {'flag': '🎯C·涨停回踩', 'scheme': 'C', 'color': '#AB47BC'}; break
                except Exception: pass
        if hit is None and 'C' in _allow:
            try:
                _ldr = json.load(open(os.path.join(HERE, '..', 'data', 'qmt_bridge',
                                                  'auction_leaders.json'), encoding='utf-8'))
                _lu = {str(x.get('code') or '')[-6:] for x in (_ldr.get('limit_up_leaders') or [])}
                if ''.join(ch for ch in code if ch.isdigit())[-6:] in _lu:
                    hit = len(snaps) - 1
                    mark = {'flag': '🎯C·竞价龙头(秒板零炸)', 'scheme': 'C', 'color': '#FF7043'}
            except Exception: pass
        # D = D 型转折确认日买（直达订单）
        if hit is None and ('D' in _allow or 'C' in _allow):
            try:
                _tdi = _td_ind.compute(snaps)
                for k in range(2, min(lookback_days, 6) + 1):
                    i = len(snaps) - k
                    if i < 32: break
                    if _turning_d(snaps, i - 1, ind=_tdi)[0]:
                        # 2026-12-15 大盘闸（回测 market_gate_bt）：D 型与大盘强相关——
                        #   跌透区 D n=122 胜66.4%/PF4.05（强 beta+alpha）；
                        #   强势区 D n=98  胜38.8%/PF0.89（负期望）→ 强势时硬禁。
                        # 大盘高开(>0.5%)按祖训减仓：D 档为高仓位直达单，同样禁。
                        if _d_market_ok(store, snaps, i, snaps[i]):
                            hit = i
                            mark = {'flag': '🎯D·D型转折(直达)', 'scheme': 'D', 'color': '#7E57C2'}
                            break
            except Exception: pass

        # B = 共振≥3 + MACD 绿翻红（回测 PF1.84 最优）
        if hit is None and ('B' in _allow or 'C' in _allow):
            try:
                from resonance.resonance_signals import _signal_points as _sp
                from signals.indicators import macd as _macd_calc
                _dif, _dea, _hist = _macd_calc([float(s.get('close') or 0) for s in snaps])
                for k in range(1, min(lookback_days, 5) + 1):
                    i = len(snaps) - k
                    if i < 30: break
                    _sub = snaps[max(0, i - 60):i + 1]
                    _bm = {}
                    _sm = {}
                    for _nm, (_bb, _ss) in _sp(_sub).items():
                        for _j in _bb: _bm[_j] = _bm.get(_j, 0) + 1
                        for _j in _ss: _sm[_j] = _sm.get(_j, 0) + 1
                    # 2026-12-26 信号日细化：买>=3 且当天无卖点（同日卖点→买点失效）
                    _nb = len(_sub)
                    _res = False
                    for _d in range(3):
                        _ix = _nb - 1 - _d
                        _b = _bm.get(_ix, 0)
                        _s = _sm.get(_ix, 0)
                        if (_s == 0 and _b >= 3):
                            _res = True
                            break
                    _macd_ok = (_hist[i] > 0 and any(_hist[j] > 0 and _hist[j-1] <= 0
                                                      for j in range(i, max(1, i-5)-1, -1)))
                    if _res and _macd_ok:
                        hit = i; mark = {'flag': '🎯B·共振+MACD翻红', 'scheme': 'B', 'color': '#29B6F6'}; break
            except Exception: pass

        # ── 2026-12-15 E 档：左侧低吸 + 右侧确认 双入口 ──
        # 回测 smalltools/bt/rebound_pattern_bt.py（400 只 × 3000 根，确认日买入，−5% 止损）：
        #   左侧低吸(深跌 pos60≤−30% + 长下影)   n=836  fwd5 +1.66% 胜47.5% PF1.82 兑现52.3%
        #   右侧确认(T+1涨+站MA5/10/20)          n=120  fwd5 +6.05% 胜67.5% PF6.77 兑现82.5%
        #   未确认(T+1 跌)                       n=314  fwd5 −0.81% 胜31.8% PF0.72 → 负期望硬排除
        # 用户口径「长下影后容易反弹，尤其放量」：实测「放量」单独看无增量（PF1.16 < 基准1.28），
        # 超额几乎全部来自超跌（pos60 分层 PF1.83 vs 1.22），故 E 档核心是 **深跌**。
        # 默认只做右侧确认（左侧 PF 仅 1.82）；WBO_E_RIGHT_CONFIRM=off 放开纯左侧试错。
        if hit is None and 'E' in _allow:
            try:
                from wbo import wbo_rebound as _RB
                _e_i, _e_info = _RB.scan(snaps, lookback=min(lookback_days, 4))
                if _e_info is not None:
                    _right_only = _RB.right_only()
                    # 未确认（T+1 继续跌）= 负期望 → 硬排除，不是降权
                    if _right_only and not _e_info.get('confirmed'):
                        _e_info = None
                    if _e_info is not None:
                        hit = _e_i
                        mark = {'flag': _e_info.get('flag') or '🅴E·反弹',
                                'scheme': 'E', 'color': '#26A69A'}
                        _e_extra = _e_info
                    else:
                        _e_extra = None
                else:
                    _e_extra = None
            except Exception:
                _e_extra = None
        else:
            _e_extra = None
        if hit is None:
            continue
        _mk_scheme = str(mark.get('scheme') or '').upper()
        _allow = _schemes_allow()
        if _mk_scheme not in _allow and not ('C' in _allow and _mk_scheme in ('B', 'D')):
            continue
        # 2026-12-06：卖出信号冷却（硬否决默认 on）+ 连涨追高（默认只标注，见 _chase_mode）。
        # 用户口径「卖出信号不得反手买」；龙头直达路径只豁免追高、不豁免卖出信号。
        _cd_mode, _ch_mode = _cooldown_mode(), _chase_mode()
        _sell_hit, _sell_date = _sell_conflict(snaps, hit)
        _up_days, _near_high, _p60_last = _chase_risk(snaps)
        _chase_hit = _up_days >= 3 and _near_high
        _sell_note = (' ⚠卖出信号冷却(%s)' % _sell_date) if _sell_hit else ''
        _chase_note = (' ⚠连涨%d日且贴60日高(%.1f%%)'
                       % (_up_days, (_p60_last or 0) * 100)) if _chase_hit else ''
        # 2026-12-15 信号日「贴顶闸」（区间位置 0~100）：按**信号日**判定位置是否贴顶。
        # 与 `_chase_risk`（末根 + 连涨≥3 日）互补——贴顶但没连涨 3 日的票照样漏过。
        _p60_mode = _pos60_gate_mode()
        _p60_thr = _pos60_gate_thr()
        _p60_sig = _pos60_range(snaps, hit)
        _p60_top = (_p60_sig is not None and _p60_sig >= _p60_thr)
        _p60_note = (' ⚠位置偏高(区间pos60 %.0f%%)' % _p60_sig) if _p60_top else ''
        if (_sell_note and _cd_mode == 'on') or (_chase_note and _ch_mode == 'on') \
                or (_p60_note and _p60_mode == 'on'):
            continue
        _reason_note = ((_sell_note if _cd_mode == 'report' else '') +
                        (_chase_note if _ch_mode == 'report' else '') +
                        (_p60_note if _p60_mode == 'report' else ''))
        # 2026-12-15 杂质过滤（回测 wbo_abcd_bt：B/C 出票多、追高拖累）：
        #  B(共振+MACD)/C(涨停回踩) 信号日涨幅 >5% 直接剔除（不追高）；
        #  A 波浪（含1/3浪突破腿）/D 型本身是转折确认，保留。
        #  WBO_CHASE_FILTER=off 可关闭对照。
        if (str(os.environ.get('WBO_CHASE_FILTER', 'on')).strip().lower()
                not in ('0', 'off', 'false', 'no')) and _mk_scheme in ('B', 'C'):
            _sig_gain = ((float(snaps[hit]['close']) / float(snaps[hit - 1]['close']) - 1.0) * 100
                         if hit >= 1 and float(snaps[hit - 1]['close']) > 0 else 0.0)
            if _sig_gain > 5.0:
                continue
        _report_penalty = 15 if _reason_note else 0
        # 2026-11-28 方法论修正（§120）：WBO 买点本身已含 OBV谷拐上（build_turn_maps），
        # 「MA多头」「OBV近5日不下降」与谷拐互斥（重叠仅3.6%/17.6%），必须移除。
        # 只保留经全池验证的【正向补充】振幅>=3%（重叠65.7%，均值+0.394pp/胜率+0.81pp）。
        # WBO_AMP_FILTER=0 可关闭作对照
        if str(os.environ.get('WBO_AMP_FILTER', '1')).strip().lower() not in ('0', 'off', 'false', 'no'):
            if not _amp_ge3(snaps, hit):
                continue
        last = snaps[-1]
        _bonus = resonance_bonus.get(code, 0)
        # 2026-11-28 §122：pos60<=-30% 深跌强加分（全池 +3.332%/胜63.84%/盈亏比1.16），
        # -30~-15% 半吊子区间降权（盈亏比仅1.02、亏本率28.3%）。
        _hi60 = max(float(x.get('high') or 0) for x in snaps[max(0, hit-59):hit+1])
        _pos = (float(snaps[hit]['close']) / _hi60 - 1) if _hi60 else 0
        _deep_bonus = 0
        _pos_note = ''
        if _pos <= -0.30:
            _deep_bonus = 12; _pos_note = ' +深跌优先(pos60%.0f%%)' % (_pos*100)
        elif _pos <= -0.15:
            _deep_bonus = -5; _pos_note = ' ⚠半吊子下跌(pos60%.0f%%)' % (_pos*100)
        # 2026-11-29 §126：详情页信号共振≥3 加分（全池四档正向 +0.22pp均值/+1.7pp胜率，
        # 重叠36.9%不互斥）。用 state_of_snaps 末根买共振档（与 APK TechChartKit 同口径）。
        # 不删票、只加分+排序优先（历史教训：filter 删票伤 top3/5 覆盖）。
        # WBO_RES_GATE=0 可关闭作对照
        _res_bonus, _res_note = 0, ''
        if str(os.environ.get('WBO_RES_GATE', '1')).strip().lower() not in ('0', 'off', 'false', 'no'):
            try:
                from resonance.resonance_gate import state_of_snaps as _state_of
                _st = _state_of(snaps[:hit+1], min_strong=3, fresh=10)
                # 2026-12-26 信号日细化：active_buy 已按「信号日当天买>=3且卖=0（同日卖点失效；次日卖点+下跌失效）」判定
                if _st and _st.get('active_buy'):
                    _res_bonus = 8
                    _res_note = ' +共振%d' % (_st.get('signal_buy') or _st.get('buy_strength') or 0)
            except Exception:
                pass
        # 2026-12-07 用户口径（覆盖 2026-11-29 §126）：**买点共振是充要条件**，
        # 没有 active_buy 的票直接不选，不再只是 +8 加分。共振埋伏(PC 下发 +20)也算共振。
        # 回退对照：WBO_RES_REQUIRE=0（恢复「不删票、只加分」）。
        # 2026-12-15：E 档（深跌长下影 + 右侧确认）豁免此闸 —— 它自带形态确认
        #   （回测右侧确认组 PF6.77/兑现82.5%），不依赖共振打分；否则 E 档会被全灭。
        # 2026-12-23 用户定稿：共振买信号数必须>=3，E 档/共振埋伏(+20)不再豁免
        # 2026-12-26 信号日口径统一：只看信号日当天 买>=3 且 当天无卖点
        if (str(os.environ.get('WBO_RES_REQUIRE', '1')).strip().lower()
                not in ('0', 'off', 'false', 'no')) and not (_res_bonus > 0):
            continue
        # 2026-12-08 用户反馈「金健米业不是上升趋势，为啥会选到」：
        # WBO 是波谷拐上（均值回归），但**明显下降趋势的接飞刀**必须排除：
        #   近 20 日 ≤ -15% 且 收盘 < MA60 → 不选。WBO_FALLING_GATE=off 可关。
        # 2026-12-15：E 档（右侧确认已站回 MA5/10/20）不属于「接飞刀」，
        #   仅在**未确认**（左侧裸买）时才继续受此闸约束。
        if str(os.environ.get('WBO_FALLING_GATE', 'on')).strip().lower() not in ('0', 'off', 'false', 'no'):
            _e_confirmed = bool((_e_extra or {}).get('confirmed'))
            if _mk_scheme != 'E' or not _e_confirmed:
                _cls = [float(x['close']) for x in snaps[:hit + 1] if float(x.get('close') or 0) > 0]
                if len(_cls) >= 61:
                    _c = _cls[-1]
                    _ma60 = sum(_cls[-60:]) / 60.0
                    _r20 = _c / _cls[-21] - 1.0 if _cls[-21] > 0 else 0.0
                    if _r20 <= -0.15 and _c < _ma60:
                        continue
        # 2026-12-13 A/B（240 只 ×100 根，1232 个 WBO 买点）：
        #   放量(当日量 ≥1.5×前5日均量) → 兑现≥3% 从 62.8% 提到 67.5%、均值 +6.87→+7.24
        #   斜率(MA5 抬升) 只有 +2pp；低位对 WBO 无增量（买点本身就在低位）；三者叠加仅 5 笔。
        # 因此只把「放量」做成**加分软条件**（WBO_VOL_BONUS=0 可关），不删票、不叠低位。
        _vol_bonus, _vol_note = 0, ''
        _vol_stall, _vol_break, _vol_pen, _vol_pen_note = False, False, 0, ''
        try:
            _vs = [float(x.get('volume') or 0) for x in snaps[max(0, hit - 5):hit + 1]]
            _px = [float(x.get('close') or 0) for x in snaps[:hit + 1]]
            _hi = [float(x.get('high') or x.get('close') or 0) for x in snaps[:hit + 1]]
            _op = [float(x.get('open') or x.get('close') or 0) for x in snaps[:hit + 1]]
            if len(_vs) >= 6 and _vs[-1] > 0:
                _vma = sum(_vs[:-1]) / 5.0
                _vr = (_vs[-1] / _vma) if _vma > 0 else 0.0
                if str(os.environ.get('WBO_VOL_BONUS', '1')).strip().lower() \
                        not in ('0', 'off', 'false', 'no') and _vr >= 1.5:
                    _vol_bonus = 8
                    _vol_note = ' +放量%.1f×' % _vr
                if len(_px) >= 10 and _px[-2] > 0:
                    _gain = (_px[-1] / _px[-2] - 1.0) * 100.0
                    _upper = (_hi[-1] - max(_px[-1], _op[-1])) / _px[-2] * 100.0
                    _ma10 = sum(_px[-10:]) / 10.0
                    # 2026-12-21 用户口径：真正该罚的是放量滞涨、破位放量
                    _vol_stall = bool((_vr >= 1.8 and abs(_gain) <= 1.0) or
                                      (_vr >= 1.5 and _gain < 2.0 and _upper >= 2.0))
                    _vol_break = bool(_gain <= -3.0 and _vr >= 1.5 and
                                      _ma10 > 0 and _px[-1] < _ma10 * 0.99)
                    _vp_mode = str(os.environ.get('WBO_VOL_PENALTY', 'on')).strip().lower()
                    if _vol_stall:
                        _vol_pen -= 15
                        _vol_pen_note += ' -放量滞涨%.1f×' % _vr
                    if _vol_break:
                        _vol_pen -= 20
                        _vol_pen_note += ' -破位放量%.1f×' % _vr
                    if _vp_mode in ('0', 'off', 'false', 'no', 'report'):
                        _vol_pen = 0
        except Exception:  # noqa: BLE001
            _vol_bonus, _vol_note = 0, ''
            _vol_stall, _vol_break, _vol_pen, _vol_pen_note = False, False, 0, ''
        # 2026-11-29 §126：市场分档补充（熊市KDJ超卖/已涨缩量，震荡已涨缩量+波峰，牛市不加）
        # WBO_REGIME_BOOST=0 可关闭
        _rg_bonus, _rg_note, _rg = 0, '', ''
        if str(os.environ.get('WBO_REGIME_BOOST', '1')).strip().lower() not in ('0', 'off', 'false', 'no'):
            try:
                from tools.market_regime_boost import regime_boost as _rg_fn
                _mkt = [x for x in (store.get('sh000001', {}).get('snaps') or [])
                        if str(x.get('date') or '') <= str(last.get('date') or '')]
                _rb, _rn, _rg = _rg_fn(snaps, hit, _mkt)
                _rg_bonus = _rb
                _rg_note = (' +' + _rn) if _rn else ''
            except Exception:
                pass
        # 2026-12-14 用户口径：缠论底分型保留为 **+2 加分**（同分排序用，不改变谁入选）
        _chan3_bonus = 0
        _chan3_note = ''
        try:
            if _chan3_hit(snaps, hit):
                _chan3_bonus = 2
                _chan3_note = ' +缠论+2'
        except Exception:
            pass
        # 2026-12-15 统一评分基础分（按 wbo_abcd_bt 干净口径 PF/兑现率排序）：
        #   B 共振+MACD PF1.84 胜48.4% → 90（最高）
        #   C 涨停回踩+竞价 PF1.55 兑现51.5%/均最高+5.33% → 85
        #   A 波浪 PF1.48 → 80
        #   D 型直达 PF1.38（全样本另测 1.64）→ 75（仍直达订单，只是排序靠后）
        # 2026-12-15 E 档（回测 rebound_pattern_bt）：右侧确认 PF6.77 兑现82.5% → 95（最高）；
        #   左侧裸买仅 PF1.82 → 72（弱，且默认只做右侧）。
        _e_bonus, _e_note = 0, ''
        if _mk_scheme == 'E':
            _rc = (_e_extra or {}).get('right') or {}
            _e_conf = bool((_e_extra or {}).get('confirmed'))
            if _e_conf:
                _e_bonus = int(_rc.get('score') or 1) * 5      # 站MA5/10/20 → +5/+10/+15
                _e_note = ' +右侧确认%s(+%d)' % (_rc.get('label') or '', _e_bonus)
            else:
                _e_bonus = 0
                _e_note = ' ⚠左侧未确认(试错仓)'
        _base_score = {'E': (95 if (_e_extra or {}).get('confirmed') else 72),
                       'B': 90, 'C': 85, 'A': 80, 'D': 75}.get(
            str(mark.get('scheme') or 'A').upper(), 70)
        # 2026-12-24：wave谷双拐接入短线的 A/B 开关（默认 0=不接入）。
        # WBO_WAVE_VALLEY_BONUS=20 时给命中票加分并排序优先；A/B 结论为正才把默认值打开。
        _wv_bonus, _wv_note = 0.0, ''
        try:
            _wvb = float(os.environ.get('WBO_WAVE_VALLEY_BONUS', '0') or 0)
        except (TypeError, ValueError):
            _wvb = 0.0
        if _wvb > 0 and wave_valley_hit(snaps, hit):
            _wv_bonus, _wv_note = _wvb, ' +wave谷双拐'
        c.append({
            'code': code, 'name': item.get('name') or code,
            'score': _base_score
                     + _bonus + _deep_bonus + _res_bonus + _rg_bonus + _vol_bonus + _chan3_bonus
                     + _e_bonus + _wv_bonus
                     + _vol_pen
                     - _report_penalty,
            'reason': 'WBO主战场买(%s) %s %s%s%s%s%s%s%s%s%s%s%s' % (
                mark.get('scheme', 'A'), snaps[hit]['date'], mark.get('flag', ''),
                ' +共振埋伏' if _bonus else '', _pos_note, _res_note, _rg_note,
                _vol_note, _vol_pen_note, _chan3_note, _reason_note, _e_note, _wv_note),
            'extra': {
                'wbo_scheme': mark.get('scheme'),
                'wbo_pipeline': 'wbo_short_dag',
                'wbo_flag': 'wbo_short_dag·' + str(mark.get('flag') or '').lstrip('🎯📈⚡🔻🅴'),
                'wbo_signal_date': snaps[hit]['date'], 'pool_source': source,
                'resonance_bonus': _bonus, 'pos60': round(_pos*100, 1), 'deep_bonus': _deep_bonus,
                'res_strong': _res_bonus > 0, 'res_bonus': _res_bonus,
                'wave_valley': _wv_bonus > 0, 'wave_valley_bonus': _wv_bonus,
                'vol_bonus': _vol_bonus,
                'vol_penalty': _vol_pen,
                'vol_climax_stall': bool(_vol_stall),
                'break_vol_down': bool(_vol_break),
                'regime': _rg, 'regime_bonus': _rg_bonus,
                'sell_conflict': _sell_hit, 'sell_signal_date': _sell_date,
                'chase_up': _up_days, 'chase_hit': _chase_hit,
                'pos60_last': (round(_p60_last*100, 1)
                               if _p60_last is not None else None),
                # 2026-12-15 信号日贴顶闸诊断（区间位置 0~100，与 pos60 距高% 不同量纲）
                'pos60_sig': (round(_p60_sig, 1) if _p60_sig is not None else None),
                'pos60_sig_thr': _p60_thr, 'pos60_sig_flag': bool(_p60_top),
                'cooldown_veto': bool(_sell_note or _chase_note or _p60_note),
                # 2026-12-15 E 档字段（APK 端镜像消费）
                'wbo_e_confirmed': bool((_e_extra or {}).get('confirmed')),
                'wbo_e_confirm_score': int(((_e_extra or {}).get('right') or {}).get('score') or 0),
                'wbo_e_confirm_label': ((_e_extra or {}).get('right') or {}).get('label'),
                'wbo_e_pos60': (_e_extra or {}).get('pos60'),
                'wbo_e_vol_ratio': (_e_extra or {}).get('vol_ratio'),
            },
            'limit_up': False,
        })
    c.sort(key=lambda x: (-x['score'], x['code']))
    # 2026-11-26 用户任务1：龙头+WBO+六维 接入短线（回测 L3 18笔 胜77.8%/均+13.54%）
    # 从用户点名龙头池里找「近3日涨停 + WBO买 + 六维买」的票，加 🐲龙头 特殊标记
    try:
        from resonance.resonance_pool import USER_LEADERS
        from wave.wave_point6 import compute_all as _P6c, buy_point as _P6b
        for _lc, _ln in USER_LEADERS.items():
            # 2026-11-26 P1修：跟随main_board开关（机器人sz300024是创业板要排除）
            if main_board:
                try:
                    from resonance.resonance_executor import is_main_board
                    if not is_main_board(_lc): continue
                except Exception:
                    pass
            _sn = [s for s in (store.get(_lc, {}).get('snaps') or [])
                   if s.get('close') and (asof is None or s.get('date','') <= asof)]
            if len(_sn) < 90: continue
            _cl = [float(s['close']) for s in _sn]
            _i = len(_sn) - 1
            # 近3日涨停?
            _lu = any(_cl[k]/_cl[k-1]-1 >= 0.095 for k in range(max(1,_i-2), _i+1))
            if not _lu: continue
            _wbo = any(_mb_buy(_sn, k) for k in range(max(0,_i-2), _i+1))
            if not _wbo: continue
            _ind = _P6c(_sn)
            _six = bool(_P6b(_sn, _i, ind=_ind).get('ok')) if _ind else False
            if not _six: continue
            # 龙头直达路径（用户口径「龙头可以直接到达订单生成」）只豁免「连涨追高」，
            # 不豁免清仓级卖出信号：卖点之后不反手买。
            _lsell, _ldate = False, ''
            _cd_mode = _cooldown_mode()   # 不能复用主循环变量（主循环可能一只票都没扫到）
            if _cd_mode != 'off':
                _lsell, _ldate = _sell_conflict(_sn, max(30, len(_sn) - lookback_days))
                if _lsell and _cd_mode == 'on':
                    continue
            _lnote = ' ⚠卖出信号冷却(%s)' % _ldate if _lsell else ''
            c.append({
                'code': _lc, 'name': _ln, 'score': 95
                        - (15 if (_lnote and _cd_mode == 'report') else 0),
                'reason': '🐲龙头·WBO+六维 TripleConfluence（回测胜77.8%）%s' % _lnote,
                'extra': {'wbo_scheme': 'LEADER_L3', 'main_flag': '🐲龙头L3',
                          'buy_type': '龙头+WBO+六维', 'win_backtest': 77.8,
                          'sell_conflict': _lsell, 'sell_signal_date': _ldate},
                'limit_up': True,
            })
    except Exception:
        pass
    c.sort(key=lambda x: (-x['score'], x['code']))
    # 2026-12-07：龙头 L3 必须优先保留。旧版直接 `c[:max_items]`，主循环票
    # （80 基础 + 共振埋伏20 + 深跌12 + 共振8 = 最高 120）会把 95 分的 L3 挤出前 5，
    # 等于「龙头可直接到达订单生成」形同虚设。改为 L3 全保留在前，主循环票补足。
    _leaders = [x for x in c if (x.get('extra') or {}).get('wbo_scheme') == 'LEADER_L3']
    if _leaders:
        _rest = [x for x in c if (x.get('extra') or {}).get('wbo_scheme') != 'LEADER_L3']
        c = _leaders + _rest
    # 2026-12-20：大涨前四特征（涨停/连阳/放量/向上缺口）—— 加分优先，RALLY4_MODE=on 可硬筛
    try:
        from screen import rally4 as _R4
        if _R4.mode() != 'off':
            _smap = {}
            for _it in c:
                _cd = _it.get('code') or ''
                _sn = [s for s in ((store.get(_cd) or {}).get('snaps') or [])
                       if s.get('close') and (asof is None or s.get('date', '') <= asof)]
                if _sn:
                    _smap[_cd] = _sn
            c = _R4.gate_items(c, _smap)
            c.sort(key=lambda x: (-x['score'], x['code']))
            _leaders = [x for x in c if (x.get('extra') or {}).get('wbo_scheme') == 'LEADER_L3']
            if _leaders:
                _rest = [x for x in c if (x.get('extra') or {}).get('wbo_scheme') != 'LEADER_L3']
                c = _leaders + _rest
    except Exception:
        pass
    # 2026-12-23 用户硬门槛：共振买信号≥3 且 K线末根=当日（E档/埋伏加分不再豁免）
    # 2026-12-26 归因隔离开关 PICK_QUALITY_GATE=off 可单独关闭本硬门槛（默认 on）
    if str(os.environ.get('PICK_QUALITY_GATE', '1') or '1').strip().lower() not in (
            '0', 'off', 'false', 'no'):
        try:
            from push import pick_quality_gate as _PQG
            _asof = str(asof or '')[:10] or None
            # 传入 asof 切片 store 的日线：回测历史锚点不再读最新全量库（未来函数 + 全灭），
            # 生产当日 asof 时与 _merge_snaps 等价（store 已含短线库/QMT 当日补数）。
            def _gated(x):
                _cd = x.get('code') or ''
                _sn = [s for s in ((store.get(_cd) or {}).get('snaps') or [])
                       if s.get('close') and (not _asof or str(s.get('date'))[:10] <= _asof)]
                return _PQG.check(_cd, _asof, snaps=_sn)['ok']
            c = [x for x in c if _gated(x)]
        except Exception:
            pass
    # 2026-12-24：候选不足时用「wave谷双拐」全池补入（WBO_WAVE_FILL_POOL=1 才启用，默认 off）
    # 只补空缺，不挤出已有 WBO 候选；仍过同一道 pick_quality_gate 与四大指数闸。
    if str(os.environ.get('WBO_WAVE_FILL_POOL', '0') or '0').lower() in ('1', 'on', 'true'):
        try:
            need = max(0, int(max_items) - len(c))
            if need > 0:
                from push import pick_quality_gate as PQG
                from resonance.resonance_executor import is_main_board
                taken = {x.get('code') for x in c}
                asof_day = str(asof or '')[:10] or None
                fills = []
                for code, item in (store or {}).items():
                    if len(fills) >= need:
                        break
                    if code in taken or (main_board and not is_main_board(code)):
                        continue
                    snaps = [s for s in ((item or {}).get('snaps') or [])
                             if s.get('close') and (asof is None or str(s.get('date') or '')[:10] <= asof)]
                    if len(snaps) < 60 or not wave_valley_hit(snaps):
                        continue
                    if not PQG.check(code, asof_day, snaps=snaps)['ok']:
                        continue
                    fills.append({'code': code,
                                  'name': (item or {}).get('name') or '',
                                  'score': 60,
                                  'reason': 'WBO主战场买(wave谷双拐补池) 收盘上穿BOLL下轨+OBV谷拐+买共振≥3',
                                  'extra': {'wbo_scheme': 'WAVE_VALLEY_FILL',
                                            'wave_valley': True, 'wave_valley_bonus': 0.0},
                                  'limit_up': False})
                    taken.add(code)
                c = c + fills
        except Exception:
            pass
    return four_index_gate(c[:max_items], store, asof)


def sell_check(store, code, asof=None):
    """卖出检查：波峰 + BB/OBV 峰拐下 → 清仓。"""
    item = store.get(code) or {}
    snaps = [s for s in (item.get('snaps') or [])
             if s.get('close') and (asof is None or s.get('date', '') <= asof)]
    if len(snaps) < 90:
        return False, ''
    if _mb_sell(snaps):
        return True, 'WBO主战场卖：波峰+BB/OBV峰拐下→清仓'
    return False, ''


# ── DAG 节点（XML 注册用，2026-11-26）─────────────────────────────
def _n_wbo_load(ctx, node, inputs):
    """加载股池四页 + K线（store 从 ctx 或全局取）。"""
    store = getattr(ctx, 'store', None) or getattr(ctx, 'cache', None)
    if not store:
        try:
            from kline.kline_store import load_store
            store = load_store()
        except Exception:
            store = {}
    cfg = getattr(node, 'config', {}) or {}
    # 2026-12-08：asof 随 store 一起下发，回测切历史锚点时不得看到未来 K 线
    #（UCR 化后本节点是短线唯一入口，直调 scan_short(asof=...) 的语义必须保持一致）。
    return {'store': store, 'lookback': int(cfg.get('lookbackDays') or 3),
            'asof': getattr(ctx, 'asof', None),
            'main_board': str(cfg.get('mainBoardOnly', 'true')).lower() != 'false'}


def _n_wbo_scan(ctx, node, inputs):
    src = inputs.get('wbo_load') if isinstance(inputs, dict) else None
    if not src:
        src = {'store': {}, 'lookback': 3, 'main_board': True}
    cfg = getattr(node, 'config', {}) or {}
    rows = scan_short(src.get('store') or {},
                      asof=(src.get('asof') or getattr(ctx, 'asof', None)),
                      lookback_days=int(cfg.get('lookbackDays') or src.get('lookback') or 3),
                      max_items=int(cfg.get('maxItems') or 5), main_board=src.get('main_board', True))
    return {'picks': rows, 'count': len(rows)}


def _n_wbo_output(ctx, node, inputs):
    src = inputs.get('wbo_scan') if isinstance(inputs, dict) else None
    picks = (src or {}).get('picks') or []
    # 转成 usecase_pipeline 通用 orders 结构（secid/score/reason）
    # limit_up 一并带出：LEADER_L3 是「近3日涨停」直达标，scan 里写死 True，
    # 下游（次日买入价假设）依赖这个标记，UCR 化后不能丢。
    orders = [{'secid': p['code'], 'score': p['score'], 'reason': p['reason'],
               'limit_up': p.get('limit_up'), 'extra': p.get('extra') or {}}
              for p in picks]
    # 2026-11-28 修回测口径：把 WBO 候选提升到顶层 ctx.orders（=选到就下单）。
    # 之前只 return dict 不写 ctx.orders → RunResult.orders 为空 → 短线回测 n=0/假亏损。
    try:
        ctx.orders = orders
    except Exception:
        pass
    return {'orders': orders, 'rows': [(p['code'], p['name'], p['score']) for p in picks]}


if __name__ == '__main__':
    from kline.kline_store import load_store
    st = load_store()
    rows = scan_short(st)
    print('WBO 短线候选 %d 只' % len(rows))
    for r in rows:
        print(' ', r['code'], r['name'], r['score'], r['reason'])
