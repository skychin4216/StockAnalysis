# -*- coding: utf-8 -*-
"""共振交易·真实下单执行器（2026-11-18 用户：「上面的思路应用到真实下单里」）。

把已验证的动态挂单闭环接到真实下单链路：
  买：候选(有效票) → 动态挂单价(_resonance_order) → 实盘开关(_live_trade_switch 总闸+子闸)
      → _trade_gateway.build("qmt"/"paper") → 限价单
  卖：持仓 → 卖共振确认 → 次日开盘卖（用户铁律：**卖共振信号发出前不卖**）

安全（fail-closed）：
  - 真单必须 总闸TRADE_LIVE=1 AND 子闸LIVE_RESONANCE=1（两总闸已合一，无LIVE_TRADING）；默认全关=模拟。
  - 有效性过滤：历史共振买入均收益≤0 的票不买（_resonance_trade.eval_effectiveness）。
  - 风控：复用 trade_gateway.place 的 risk_check + data/trade_guard.json 闸门。
  - 状态去重：每日每票只买一次（data/resonance_orders.jsonl）。

用法：
  python smalltools/resonance/resonance_executor.py --dry              # 模拟（默认，不真下单）
  python smalltools/resonance/resonance_executor.py --dry --check      # 只检查候选与挂单价，不下单
  python smalltools/resonance/resonance_executor.py                    # 走开关判定（默认仍模拟，除非总闸+子闸开）
  python smalltools/resonance/resonance_executor.py --sell             # 卖共振平仓检查
"""
from __future__ import print_function
import argparse
import datetime as dt
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)
from util import bootstrap as _bs_path 
_bs_path.ensure_path()

from kline.kline_store import load_store, sanitize_snaps       # noqa: E402
from resonance.resonance_signals import _signal_points           # noqa: E402

# 2026-11-20：共振选股数据新鲜度硬闸——末根K线距今超过该天数则整票跳过，
# 防止用陈旧日线（如停在11-13）算「假共振」选中下跌票。
FRESH_MAX_DAYS = 5
from resonance import resonance_signals as _RS # noqa: E402  ST过滤单一来源
from resonance.resonance_trade import eval_effectiveness           # noqa: E402
from resonance.resonance_order import dynamic_order                # noqa: E402
from resonance.resonance_range import predict_resonance_range      # noqa: E402  多档挂单价
from resonance import resonance_config as _cfg # noqa: E402  GUI可改配置单一来源
from resonance import resonance_quality as _quality # noqa: E402  趋势+基本面评分
from resonance.resonance_quality import load_snapshot as _load_snapshot  # noqa: E402
from resonance.resonance_pool import pool_codes as _pool_codes           # noqa: E402  股池四页候选（龙头/行业/概念/备选）
from tools.proc_lock import try_lock as _try_lock                    # noqa: E402  跨进程下单锁（2026-11-19）

ORDER_LOG = os.path.join(ROOT, "data", "resonance_orders.jsonl")
HOLDINGS = os.path.join(ROOT, "data", "quant_holdings.json")


def holding_days(code, asof=None):
    """从成交台账查该票最近一次买入距 asof 的交易日数（到期清仓用）。"""
    try:
        import datetime as _dt
        today = _dt.datetime.strptime(asof, "%Y-%m-%d").date() if asof else _dt.date.today()
        last = None
        with open(ORDER_LOG, encoding="utf-8") as _f:
            for _line in _f:
                try:
                    _r = json.loads(_line)
                    if (_r.get("code") or _r.get("symbol")) == code and \
                            _r.get("side") == "buy" and _r.get("status") == "FILLED":
                        _d = _dt.datetime.strptime(_r["date"], "%Y-%m-%d").date()
                        if last is None or _d > last:
                            last = _d
                except Exception:  # noqa: BLE001
                    continue
        return max(0, (today - last).days) if last else 0
    except Exception:  # noqa: BLE001
        return 0

# ── 2026-11-18 用户口径：三模式 + 资金约束（参数从 _resonance_config 读，GUI 可改）───
# WEB_SIM  = 抓网页数据 + 模拟买卖（旧模式，零接口依赖）
# API_SIM  = 真实行情接口 + 模拟买卖（当前测试阶段用这个：真实数据，不真下单）
# API_LIVE = 真实行情接口 + 真实交易（需总闸+子闸开）
MODE_WEB_SIM, MODE_API_SIM, MODE_API_LIVE = "WEB_SIM", "API_SIM", "API_LIVE"


def cfg():
    """每次调用读最新配置（GUI 改完立即生效，不需重启守护）。"""
    return _cfg.load()


def available_capital():
    """每轮实际可用资金 = 仓位上限 × 半仓比例。"""
    return _cfg.available_capital()


def is_main_board(code):
    """薄包装：口径单一事实源 = `util.stock_filter.is_main_board`（2026-12-13 统一）。

    主板 = 排除 创业板(300/301)、科创板(688)、北交所(bj/43/83/87/92)；
    入参兼容 sz300750 / sh688981 / 裸码 300750（旧白名单写法对裸码同样成立，这里只做归一）。
    """
    from util.stock_filter import is_main_board as _f
    return _f(code)


def mode_of(arg=None):
    """解析模式：默认 API_SIM（真实接口+模拟买卖，测试阶段安全）。"""
    m = (arg or os.environ.get("RESONANCE_MODE") or MODE_API_SIM).strip().upper()
    return m if m in (MODE_WEB_SIM, MODE_API_SIM, MODE_API_LIVE) else MODE_API_SIM


def log_mode(log, mode, msg):
    """每条日志带模式标识，一眼看清在执行哪种。"""
    tag = {"WEB_SIM": "📄网页+模拟", "API_SIM": "🔌真实接口+模拟", "API_LIVE": "🔴真实接口+实盘"}[mode]
    if log:
        log("[MODE=%s %s] %s" % (mode, tag, msg))
    else:
        print("[MODE=%s %s] %s" % (mode, tag, msg))


def build_ladder(price, buy_range, total=None, max_ladder=None):
    """多档挂单：价越低档越多；每档资金 = 可用资金/档数，按手数取整。
    可用资金 = 配置仓位上限 × 半仓比例（默认 50000×0.5=25000）。"""
    c = cfg()
    total = available_capital() if total is None else total
    max_ladder = int(c["ladder_max"]) if max_ladder is None else max_ladder
    tiers = buy_range.get("tiers") or [buy_range.get("low")]
    tiers = [t for t in tiers if t and t > 0]
    if not tiers:
        return []
    if price >= float(c["max_price"]):     # GUI 可改的股价上限
        return []
    n_ladder = 6 if price < 10 else (5 if price < 20 else (4 if price < 35 else 3))
    n_ladder = min(n_ladder, max_ladder, len(tiers))
    use_tiers = tiers[:n_ladder] if len(tiers) >= n_ladder else tiers
    per = total / n_ladder
    out = []
    for i, px in enumerate(use_tiers):
        # 2026-11-18：去掉 max(100) —— 资金不足100股时该档直接丢弃，不能强行买一手超预算。
        qty = int(per / px / 100) * 100
        if qty <= 0:
            continue
        out.append({"tier": i + 1, "price": round(px, 3),
                    "qty": qty, "amount": round(qty * px, 2)})
    return out


def _today():
    return dt.date.today().isoformat()


def _already_bought(code, today):
    try:
        with open(ORDER_LOG, "r", encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                # 2026-11-18：只有成功报单(FILLED)才阻止当日重复买；被拒单不该让"今日已买"误判。
                if (r.get("code") == code and r.get("date") == today and r.get("side") == "buy"
                        and r.get("status", "FILLED") == "FILLED"):
                    return True
    except Exception as e:  # noqa: BLE001
        # 2026-11-19 审查修：台账损坏/读到半行时 fail-closed（拒买）而非放行重复下单
        print("[resonance_executor] ⚠️ 台账读取异常，fail-closed 拒买：%s" % e)
        return True
    return False


def _log(rec):
    rec = dict(rec)
    rec.setdefault("ts", dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    with open(ORDER_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        f.flush()
        try:
            os.fsync(f.fileno())       # 落盘：防止并发/崩溃时半行被下一进程读到
        except Exception:
            pass


def today_spent(today=None):
    """当日已成功买入的总金额（跨进程共享预算池的事实源）。

    多进程各自从配置读完整预算会重复占用同一份资金；这里从台账累加当日 FILLED 买单
    实际成交额，place_buys 在锁内扣掉它，保证跨进程合计不超预算。台账读异常返回 0
    （此时 _already_bought 会 fail-closed 拒买，整体仍安全）。
    """
    today = today or _today()
    total = 0.0
    try:
        with open(ORDER_LOG, "r", encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                if (r.get("date") == today and r.get("side") == "buy"
                        and r.get("status", "FILLED") == "FILLED"):
                    total += float(r.get("price") or 0) * int(r.get("qty") or 0)
    except Exception:
        return 0.0
    return total


def candidates(store, max_items=5, min_strong=None):
    """从全池挑：当日买共振≥N、趋势/基本面综合评分最优，只返回配置只数（默认1）。"""
    c = cfg()
    min_strong = int(c["min_resonance"]) if min_strong is None else min_strong
    snapshot = _load_snapshot()
    out = []
    # 2026-11-18 用户口径：必须从股池页签获取（龙头/行业/概念/备选池热门 + 共振≥3），
    # 不再全池乱扫。pool 给 (code, source) 且已按优先级排序，与 pipeline 的分工见 _resonance_pool 文档。
    pool = _pool_codes(store)
    for code, source in pool:
        item = store.get(code) or {}
        if code.startswith(("sh000", "sz399")):
            continue
        # 主板开关（GUI 可改，默认开）：只买主板标的，排除科创/创业/北交
        if bool(c["main_board_only"]) and not is_main_board(code):
            continue
        # 2026-11-19 审查修：ST 过滤统一走 _resonance_signals.is_tradeable（多来源取值），
        # 与埋伏/APK 同口径，避免 item.name 缺失时 ST 票进实盘下单候选。
        _sn = (item.get("snaps") or []) if isinstance(item, dict) else []
        if not _RS.is_tradeable(code, item=item, snaps=_sn):
            continue
        raw_snaps = [s for s in (item.get("snaps") or [])
                     if s.get("close") and s.get("date", "") >= "2022-01-01"]
        # 2026-11-20：① 消费端消毒（平安银行11-13串码3634等脏点，否则共振/ATR全错）
        snaps = sanitize_snaps(raw_snaps)
        if len(snaps) < 90:
            continue
        # ② 末根新鲜度硬闸：陈旧日线（如停在几天前）算出来的共振是假的，绝不下单
        try:
            import datetime as _dt
            last_date = str(snaps[-1].get("date", ""))
            days_old = (_dt.date.today() - _dt.datetime.strptime(last_date, "%Y-%m-%d").date()).days
            if days_old > FRESH_MAX_DAYS:
                continue
        except (ValueError, TypeError, IndexError):
            continue
        sig = _signal_points(snaps[-80:])
        buy = {}; sell = {}
        for name, (bs, ss) in sig.items():
            for i in bs: buy[i] = buy.get(i, 0) + 1
            for i in ss: sell[i] = sell.get(i, 0) + 1
        last = len(snaps[-80:]) - 1
        # 2026-11-25 用户定稿：主战场 = 波谷+谷拐上买 / 波峰+峰拐下卖
        # 共振不再是唯一硬门槛，而是「或」关系 + 加分项（data/stats/wave_peak_trough_core.json）
        _main_buy = False
        _main_mark = {}
        try:
            from wave import wave_main_battle as _MB 
            _main_buy = _MB.is_buy(snaps)
            if _main_buy:
                _main_mark = _MB.mark(snaps)
        except Exception:  # noqa: BLE001
            _main_buy = False
        # 2026-12-26 信号日细化（与埋伏/选股统一）：当天买>=min 且当天无卖点（同日卖点→买点失效）；主战场买不受此闸。
        _b_n, _s_n = buy.get(last, 0), sell.get(last, 0)
        _buy_day_ok = (_s_n == 0 and _b_n >= min_strong)
        if not _buy_day_ok and not _main_buy:
            continue
        win = snaps[-80:]
        # 2026-11-25 P0审查：所有分支变量必须每票初始化，否则「有效票」走else分支
        # 到 out.append 时 _obv_turn/_d_ok/cur 未定义 → NameError 全链路崩溃
        _adj, _why_adj = 0, ""
        cur = float(win[-1]["close"]) if win else 0.0
        _d_ok = False
        _p6_ok = False
        _obv_turn = False
        _bb_turn = False
        _wst = {"dir": "FLAT", "action": "HOLD", "keep_ratio": 0.0, "why": ""}  # 2026-11-26 P0修：主战场票无wave分支
        order = dynamic_order(win, idx=last, live_price=0.0, strength=buy.get(last, 0), code=code)
        if order.get("action") == "SKIP":
            # 2026-11-26 修：主战场买点(波谷+谷拐上)是独立战场，
            # 不受 dynamic_order 的 SKIP 拦截（其判据基于共振动量，与主战场冲突）。
            if _main_buy:
                order = {"action": "ORDER_MID", "trend": "波谷拐头", "price": cur,
                         "reason": "主战场买：波谷+BB/OBV谷拐上"}
            else:
                continue
        # 有效性过滤（均收益≤0 的票不买）——但下跌趋势票走「波段模式」例外：
        # 用户口径：兖矿这类虽然下跌，但波段底买/波段高卖也赚钱，共振低吸"得一点是一点"。
        # 波段模式条件：趋势向下 + 共振≥3 + 低吸价距当前价有 ≥1.5% 折价（确保真低吸不追高）。
        avg, wr, n, valid = eval_effectiveness(win, min_strong=min_strong, max_hold=10, code=code)
        wave_mode = bool(_main_buy)   # 主战场本身就是波段模式，跳过有效性过滤
        if n >= 2 and not valid and not _main_buy:
            # 2026-11-18：wave_allow GUI 开关必须生效（之前无条件放行，取消勾选仍买下跌票）。
            # 2026-11-26 修：主战场买点(_main_buy)不受「向下趋势」拦截，
            # 因为主战场本身就是「波谷+谷拐上」的低吸逻辑（数据胜59.1%）。
            if bool(c["wave_allow"]) and order.get("trend") == "向下" and (_buy_day_ok or _main_buy):
                cur = float(win[-1]["close"])
                # 2026-11-22 网格回测(data/stats/wave_grid_opt.json, 300只n=13720)：
                # 3.0%低吸折扣+1.5%止盈 胜率88.1%，优于原1.5%折扣。

                # 2026-11-22 §71.4：按票的走势/板块分组取参数（VOLATILE 6%/MID 5%/LOW 4%/WEAVE 2.5%）
                _wave_disc = None
                try:
                    from wave import wave_group_profile as _WGP 
                    _gp = _WGP.profile_for(code, snaps)
                    _wave_disc = float(_gp['params'].get('wave_disc_pct'))
                    wave_mode_src = _gp['source']
                except Exception:  # noqa: BLE001
                    pass
                if _wave_disc is None:
                    _wave_disc = float(cfg().get("wave_disc_pct", 6.0))
                # 2026-11-23 档位开关：uniform = 全市场统一折价（激进档，信号少但胜率高）
                #   默认 sector = 板块自适应，不改变现有行为
                if str(cfg().get("wave_disc_mode", "sector")) == "uniform":
                    _wave_disc = float(cfg().get("wave_disc_uniform", 5.0))
                # 2026-11-24 用户确认：D型「左侧变右侧+次日确认」作为 wave 并列买点
                # 回测 n=1718 胜54.5% 期望+3.18%（优于六维确认46.5%/+1.34%）
                _d_ok = False
                if bool(cfg().get("wave_d_enabled", True)):
                    try:
                        from tools import turning_d as _TD 
                        # 2026-11-25 审查P1修：last=79是相对win的索引，
                        # D型需昨日转折+今日确认 → 传 len(snaps)-2（完整坐标系）
                        _d_ok, _d_why = _TD.turning_d_signal(snaps, len(snaps) - 2)
                    except Exception:  # noqa: BLE001
                        _d_ok = False

                # 2026-11-24 用户要求：六维波谷也接入生产，与其他算法PK（排序分决定谁出单）
                _p6_ok = False
                if bool(cfg().get("wave_point6_enabled", True)):
                    try:
                        from wave import wave_point6 as _P6 
                        _p6_ind = _P6.compute_all(snaps)
                        if _p6_ind:
                            # 2026-11-25 审查P1修：六维也用完整坐标系最新根
                            _p6r = _P6.buy_point(snaps, len(snaps) - 1, ind=_p6_ind)
                            _p6_ok = bool(_p6r.get('ok'))
                    except Exception:  # noqa: BLE001
                        _p6_ok = False

                # 2026-11-25 用户要求：wave共振也检查 BB/OBV 谷拐上（像扫描股票池找低吸点）
                # 回测: OBV谷拐上 75%/+14.24%(n=12)→S级标志; BB谷拐上 62.4%/+4.36%→A级标志
                _obv_turn = False
                _bb_turn = False
                try:
                    _cs = [float(x.get("close") or 0) for x in snaps]
                    _vs = [float(x.get("volume") or 0) for x in snaps]
                    _ln = len(_cs) - 1
                    if _ln >= 10:
                        _ov = [0.0] * (_ln + 1)
                        for _k in range(1, _ln + 1):
                            _ov[_k] = _ov[_k-1] + (_vs[_k] if _cs[_k] > _cs[_k-1]
                                                    else (-_vs[_k] if _cs[_k] < _cs[_k-1] else 0))
                        _obv_turn = (_ov[_ln-2] < _ov[_ln-1] < _ov[_ln] and
                                     _ov[_ln] > sum(_ov[_ln-9:_ln+1]) / 10)
                    if _ln >= 22:
                        _w = _cs[-20:]
                        _mu = sum(_w) / 20
                        _sd = (sum((x-_mu)**2 for x in _w) / 20) ** 0.5
                        if _sd > 1e-9:
                            _pb0 = (_cs[_ln-2] - (_mu-2*_sd)) / (4*_sd)
                            _pb1 = (_cs[_ln-1] - (_mu-2*_sd)) / (4*_sd)
                            _pb2 = (_cs[_ln] - (_mu-2*_sd)) / (4*_sd)
                            _bb_turn = (_pb1 <= _pb0 and _pb2 > _pb1 and _pb2 < 0.5)
                except Exception:  # noqa: BLE001
                    pass

                # 2026-11-25 用户口径：wave 双向（向上回补 / 向下低吸），不只是下跌波段
                _wst = {"dir": "FLAT", "action": "HOLD", "keep_ratio": 0.0, "why": ""}
                try:
                    from tools import wave_direction as _WD 
                    _wst = _WD.state(snaps)
                except Exception:  # noqa: BLE001
                    pass

                if cur > 0 and (order["price"] <= cur * (1 - _wave_disc / 100.0) or _d_ok or _p6_ok):
                    wave_mode = True   # 波段例外：深折价 / D型转折 / 六维波谷 三路并列
                    # 2026-11-23 §87：按市场匹配对应指数（用户纠正：兖矿是上证不该看科创50）
                    # 各市场方向相反：上证涨时好、创业板跌时好、深证深跌时好
                    if bool(cfg().get("wave_market_gate", True)):
                        try:
                            from market import market_gate_prod as _MG 
                            _dt = snaps[-1]["date"]
                            _ok_mk, _why_mk = _MG.hard_gate(store, code, _dt)
                            if not _ok_mk:
                                continue   # 上证深跌>10% → 本轮不买（历史胜44%/-1.36%）
                            _adj, _why_adj = _MG.score_adjust(store, code, _dt)
                        except Exception:  # noqa: BLE001
                            _adj, _why_adj = 0, ""
                    else:
                        _adj, _why_adj = 0, ""
                    # 2026-11-22 §76：wave票改「次日走弱市价」入场（端到端回测最优）
                    try:
                        _wo = dynamic_order(win, idx=last, live_price=0.0,
                                            strength=buy.get(last, 0), code=code, wave_mode=True)
                        if _wo.get("action") != "SKIP":
                            order = _wo
                    except Exception:  # noqa: BLE001
                        pass
                else:
                    continue
            else:
                continue
        price = round(order["price"], 3)
        # GUI 可改：股价上限（默认 50），超过不买
        if price > float(c["max_price"]):
            continue
        # 多档挂单：资金 = 仓位上限×半仓比例（默认 25000），档数 GUI 可改
        rng = predict_resonance_range(snaps[-80:], idx=last, buy_strength=buy.get(last, 0))
        ladder = build_ladder(price, rng)
        if not ladder:
            continue
        # 趋势+基本面综合评分（只做一只，必须选最优）
        quality = _quality.score_candidate(code, snaps[-80:], item, order.get("trend", ""),
                                           avg, wr, n, buy.get(last, 0), snapshot)
        # 2026-11-21 BB家族三信号加成（bonus来自bb_family_bt.json统计）
        _bbboost = {"delta": 0, "parts": [], "bb": {}}
        try:
            from signals import bb_pick_boost as _BBB 
            _bbboost = _BBB.boost(snaps[-120:])
        except Exception:
            pass
        # 2026-11-22 任务4：历史wave高分票加权（当前处于wave状态额外+4）
        _waveboost = (0, '')
        try:
            from wave import wave_boost as _WB 
            _waveboost = _WB.boost(code, cur_wave=bool(wave_mode), snaps=snaps)
        except Exception:
            pass
        # 2026-11-22：板块启动信号（TECH_CONFIRM三段回测全正+1.7~2.6%，小加分+2）
        _sectorboost = 0
        try:
            from sector import sector_entry as _SE 
            _sr = _SE.detect(snaps[-150:])
            if _sr.get('signal') in ('TECH_CONFIRM','BANK_VALUE'):
                _sectorboost = 2
        except Exception:
            pass
        out.append({
            "code": code, "name": item.get("name", ""), "resonance": buy.get(last, 0),
            "pool_source": source,
            "trend": order.get("trend"), "action": order["action"],
            "price": price,
            "eff_avg": avg, "eff_win": wr, "eff_n": n,
            "wave_mode": wave_mode,
            # 2026-11-25 双向 wave 字段（APK 精选卡片/推送消费）
            "wave_dir": _wst.get("dir"),
            "wave_action": _wst.get("action"),
            "wave_keep_ratio": float(_wst.get("keep_ratio") or 0),
            "wave_why": _wst.get("why"),
            # 2026-11-25 主战场标记（APK 精选卡片显示 ⚡C/📈B/▲A）
            "main_flag": _main_mark.get("flag"),
            "main_scheme": _main_mark.get("scheme"),
            "main_color": _main_mark.get("color"),
            "buy_type": ("S级·OBV谷拐上(胜75%)" if _obv_turn else
                         ("S级·向上Wave回补" if _wst.get("action") == "T_BUY_BACK" else
                          ("D型转折" if _d_ok else
                           ("A级·BB谷拐上(胜62%)" if _bb_turn else
                            ("六维波谷" if _p6_ok else
                             ("深折价" if wave_mode else "趋势回踩")))))),
"reason": ("[波段低吸] " if wave_mode else "") + order["reason"] + (" [BB:%s]" % ",".join(_bbboost.get("parts") or [])) + (" [WAVE:%s]" % _waveboost[1] if _waveboost[1] else ""),
            "ladder": ladder, "total_amount": round(sum(x["amount"] for x in ladder), 2),
"quality": quality,  # 保留供GUI/诊断显示，但不再参与排序
            # 2026-11-22 选股范式回测定案(data/stats/selection_paradigm_bt.json)：
            # A原始(质量+共振) -0.562%/胜41.6% → B(+BB+Wave) -0.112% → C纯新 +0.527%/胜47.7%
            # 组件分解：C无四阶段 +0.761%/胜49.1%(最优)、C无共振 +0.640%。
            # 最终排序 = Wave历史加权 + BB加成（去掉质量分/共振/四阶段，它们只做过滤或单票风控）。
            "score": int(_bbboost.get("delta", 0)) + int(_waveboost[0]) + _sectorboost + int(_adj),
            "market_adj": _adj, "market_reason": _why_adj,
            # 2026-11-23 P0修：分级需要 date/disc，原来没带 → grade_signal 拿空值恒为 C 级
            "date": snaps[-1]["date"],
            "disc": _actual_disc(snaps, cur),
        })
    # 2026-11-23 用户要求：信号质量分级（S/A/B/C）+ S/A 级提醒多买
    try:
        from wave import wave_signal_grade as _WSG 
        for _c in out:
            try:
                _g = _WSG.grade_signal(store, _c["code"], _c.get("date", ""),
                                       _c.get("disc") or _c.get("wave_disc") or 0)
                _c["grade"] = _g["grade"]
                _c["grade_label"] = _g["label"]
                _c["grade_reason"] = _g["reason"]
                _c["grade_action"] = _g["action"]
                _c["grade_win"] = _g["win"]
                _c["grade_avg"] = _g["avg"]
                _c["grade_alert"] = _WSG.should_alert(_g)
                # 分级加分：S+8 A+5 B+2 C+0（让优质信号排前面）
                _c["score"] = int(_c.get("score", 0)) + {"S": 8, "A": 5, "B": 2, "C": 0}[_g["grade"]]
            except Exception:  # noqa: BLE001
                pass
        # S/A 级单独提醒（用户口径："出现这种条件你就显示提醒我多买点"）
        try:
            _alerts = [_WSG.alert_text(
                {"grade": _c["grade"], "label": _c["grade_label"], "win": _c["grade_win"],
                 "avg": _c["grade_avg"], "action": _c["grade_action"],
                 "reason": _c["grade_reason"]}, _c["code"], _c.get("name", ""))
                for _c in out if _c.get("grade_alert")]
            if _alerts:
                print("\n" + "=" * 56)
                print("⚡ 高胜率信号提醒（建议加仓）")
                print("=" * 56)
                for _a in _alerts:
                    print(_a)
                print("=" * 56 + "\n")
        except Exception:  # noqa: BLE001
            pass
    except Exception:  # noqa: BLE001
        pass

    out.sort(key=lambda x: -x["score"])
    # 2026-11-23 用户口径：当日信号>3只时只买评分最高的3只（避免分散过度）
    _cap = int(cfg().get("max_signals_per_day", 3))
    if _cap > 0 and len(out) > _cap:
        out = out[:_cap]
    _sel = out[:int(cfg().get("max_per_round", 1))]   # 每轮选1只最优质
    # 2026-11-23 AI仓位管理：给选中票附仓位建议（总仓按科创50状态，单票按强度）
    try:
        from ai import ai_position_sizer as _APS 
        _sig = [{"code": c["code"],
                 "strength": 85 if c.get("wave_mode") else 45} for c in _sel]
        _ps = _APS.size_positions(store, signals=_sig,
                                  total_capital=available_capital())
        for c in _sel:
            c["pos_plan"] = _ps
        if _sel:
            print("[AI仓位] 总仓%.0f%% | %s" % (
                _ps["total_ratio"] * 100, "；".join(_ps["reasons"])))
    except Exception as _e:  # noqa: BLE001
        print("[AI仓位] 计算跳过：%s" % _e)
    return _sel




# ── 2026-11-23 P0修：统一持仓事实源 ──────────────────────────
_HOLD_FILES = [
    os.path.join(ROOT, "data", "holdings.json"),          # QMT成交回写/实仓
    os.path.join(ROOT, "data", "quant_holdings.json"),    # auto_trader 旧文件
]


def load_positions():
    """统一读持仓：合并两个文件，字段兼容 code/stockCode、qty/quantity、avg/avgBuyPrice。

    返回 [{code, qty, avg, account, src}]
    """
    out = []
    seen = set()
    for fp in _HOLD_FILES:
        try:
            if not os.path.exists(fp):
                continue
            doc = json.load(open(fp, encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        # 兼容 list 或 {positions:[...]}
        pos = doc if isinstance(doc, list) else (doc.get("positions") or [])
        for p in (pos or []):
            if not isinstance(p, dict):
                continue
            code = p.get("code") or p.get("stockCode") or p.get("symbol") or ""
            if not code:
                continue
            qty = p.get("qty")
            if qty is None:
                qty = p.get("quantity")
            avg = p.get("avg")
            if avg is None:
                avg = p.get("avgBuyPrice") or p.get("cost")
            try:
                qty = int(float(qty or 0))
            except Exception:  # noqa: BLE001
                qty = 0
            try:
                avg = float(avg or 0)
            except Exception:  # noqa: BLE001
                avg = 0.0
            if qty <= 0:
                continue
            key = (code, p.get("account") or p.get("accountId") or "")
            if key in seen:
                continue
            seen.add(key)
            # 2026-11-23 P0修：持仓是 6 位裸码(159928)，K线库是带前缀(sh600000)，
            # 不归一会导致 store.get 全 miss → 卖信号恒为空（只买不卖）。
            try:
                from resonance.resonance_pool import _full_code as _fc
                secid = _fc(code)
            except Exception:  # noqa: BLE001
                secid = code
            out.append({"code": code, "secid": secid or code, "qty": qty, "avg": avg,
                        "account": p.get("account") or p.get("accountId") or "",
                        "src": os.path.basename(fp),
                        "raw": p})
    return out


def _actual_disc(snaps, cur=None):
    """实际折价%（相对近5日均值），与回测口径一致。"""
    try:
        c = [s["close"] for s in snaps[-5:]]
        if len(c) < 5:
            return 0.0
        avg5 = sum(c) / len(c)
        px = float(cur if cur else c[-1])
        return round((1 - px / avg5) * 100, 2) if avg5 > 0 else 0.0
    except Exception:  # noqa: BLE001
        return 0.0


def _resolve_hold_file(code):
    """找出该票所在的实际持仓文件（优先 _holdings.json）。"""
    for fp in _HOLD_FILES:
        try:
            if not os.path.exists(fp):
                continue
            doc = json.load(open(fp, encoding="utf-8"))
            pos = doc if isinstance(doc, list) else (doc.get("positions") or [])
            for p in (pos or []):
                if isinstance(p, dict) and ((p.get("code") or p.get("stockCode") or "") == code):
                    return fp
        except Exception:  # noqa: BLE001
            continue
    return _HOLD_FILES[0]


def apply_sell_filled(code, filled_qty, sell_ratio=None, price=None, wave_action=None):
    """2026-11-23 P0-3：**成交回报**驱动——卖出成交后才减仓 + 累计 sold_ratio。

    - filled_qty: 实际成交股数
    - 同步更新 _holdings.json 的 qty 与 wave_sold_ratio/wave_peak
    - 全卖(qty<=0)时移除该 position（避免永久占坑）
    - 2026-11-25: wave_action=HIGH_SELL_KEEP 时写 wave_t_keep=1，
      让 ATR 出场的「追踪止盈/保本清仓」跳过该留仓（留仓是做 T 用，不能被立刻清掉）。
    """
    fp = _resolve_hold_file(code)
    try:
        doc = json.load(open(fp, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return False
    is_list = isinstance(doc, list)
    pos = doc if is_list else (doc.get("positions") or [])
    changed = False
    remain = []
    for p in (pos or []):
        if not isinstance(p, dict):
            remain.append(p); continue
        pc = p.get("code") or p.get("stockCode") or ""
        if pc != code:
            remain.append(p); continue
        cur_qty = int(p.get("qty") if p.get("qty") is not None else (p.get("quantity") or 0))
        new_qty = max(0, cur_qty - int(filled_qty or 0))
        p["qty"] = new_qty
        if "quantity" in p:
            p["quantity"] = new_qty
        # 累计已卖比例
        old_sold = float(p.get("wave_sold_ratio") or 0)
        if sell_ratio is not None:
            p["wave_sold_ratio"] = round(min(1.0, old_sold + float(sell_ratio)), 2)
        elif cur_qty > 0:
            p["wave_sold_ratio"] = round(min(1.0, old_sold + (cur_qty - new_qty) * 1.0 / cur_qty), 2)
        if price:
            try:
                p["wave_peak"] = max(float(p.get("wave_peak") or 0), float(price))
            except Exception:  # noqa: BLE001
                pass
        if wave_action == "HIGH_SELL_KEEP" and new_qty > 0:
            p["wave_t_keep"] = 1
        elif wave_action == "T_SELL":
            p.pop("wave_t_keep", None)   # 转入下跌波段卖出模式，留仓标记失效
        changed = True
        if new_qty > 0:
            remain.append(p)
        # new_qty==0 → 不再 append（移除，释放持仓坑位）
    if not changed:
        return False
    if is_list:
        doc = remain
    else:
        doc["positions"] = remain
    try:
        tmp = fp + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=2)
        os.replace(tmp, fp)
    except Exception:  # noqa: BLE001
        return False
    return True


def _update_hold_state(holdings_path, code, patch):
    """更新 _holdings.json 中某票的状态字段（wave_half_sold/wave_peak等）。"""
    try:
        with open(holdings_path, "r", encoding="utf-8") as f:
            doc = json.load(f)
    except Exception:
        return False
    pos = doc.get("positions") or []
    changed = False
    for p in pos:
        if (p.get("code") or p.get("symbol")) == code:
            p.update(patch); changed = True
    if changed:
        try:
            tmp = holdings_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(doc, f, ensure_ascii=False, indent=2)
            os.replace(tmp, holdings_path)
        except Exception:
            return False
    return changed


def take_profit_candidates(store, target_pct=None):
    """2026-11-22 网格回测新增：持仓浮盈达 target% 即止盈（胜率关键，data/stats/wave_grid_opt.json）。
    300只n=13720：3%低吸+1.5%止盈 胜率88.1%。用户口径"价差为正即成功、小波动也算"。
    """
    # 2026-11-22 §72：改ATR自适应止盈（固定百分比扣成本后为负）
    tgt = float(target_pct if target_pct is not None else cfg().get("wave_take_profit_pct", 0))
    holds = load_positions()          # 2026-11-23 P0：统一两套持仓文件+字段
    out = []
    for p in holds:
        code = p.get("code")
        secid = p.get("secid") or code          # 2026-11-23 P0：K线库键带前缀
        cost = float(p.get("avg") or 0)
        if cost <= 0:
            continue
        snaps = [s for s in (store.get(secid, {}).get("snaps") or []) if s.get("close")]
        if len(snaps) < 20:
            continue
        cur = float(snaps[-1]["close"])
        # ATR自适应出场
        try:
            from wave import wave_atr_exit as _WAE 
            sold = float(p.get("wave_sold_ratio") or 0)
            peak = float(p.get("wave_peak") or 0)
            # 2026-11-23 P2修：出场参数按「板块→走势→全局」取（原来只读GUI全局，板块参数形同虚设）
            _fp = {}
            try:
                from wave import wave_group_profile as _WGP 
                _fp = _WGP.profile_for(code, snaps)['params']
            except Exception:  # noqa: BLE001
                _fp = {}
            _hdays = holding_days(code, snaps[-1].get("date"))
            # 2026-11-27 回测定稿：长线用 -5%硬止损(盈亏比3.52)+持有40日(wbo_exit_opt.json)
            _is_long = str(p.get("period") or p.get("cycle") or "").lower() in (
                "long", "长线", "long_term", "长")
            r = _WAE.exit_signal(snaps[-120:], cost, half_sold=sold > 0, peak_price=peak,
                                 sold_ratio=sold, t_keep=bool(p.get("wave_t_keep")),
                                 hold_days=_hdays,
                                 hard_sl_pct=5.0 if _is_long else None,
                                 first_k=float(_fp.get("wave_first_atr") or cfg().get("wave_first_atr", 3.0)),
                                 trail_k=float(_fp.get("wave_trail_atr") or cfg().get("wave_trail_atr", 2.0)),
                                 sl_k=float(_fp.get("wave_stop_atr") or cfg().get("wave_stop_atr", 2.0)),
                                 max_hold=int(_fp.get("wave_hold_max") or cfg().get("wave_hold_max", 25)))
            act = r.get("action")
        except Exception:  # noqa: BLE001
            act = "HOLD"; r = {"reason": "ATR出场异常"}
        if act in ("SELL_ALL", "SELL_PARTIAL", "SELL_HALF"):
            _ratio = float(r.get("ratio") or (1.0 if act == "SELL_ALL" else 0.5))
            _held = int(p.get("qty") or 0)
            # 2026-11-25 审查P2修：qty 与 sell_ratio 必须一致。
            # 不足1手时卖全部并把 ratio 校正为 1.0，否则 apply_sell_filled 累加0.2但qty清零→状态错乱。
            _real_qty = (int(_held * _ratio / 100) * 100
                         if _held * _ratio >= 100 else _held) if _held > 0 else 0
            if _held > 0:
                _ratio = round(_real_qty * 1.0 / _held, 4)
            out.append({"code": code, "name": p.get("name", ""),
                        "reason": r.get("reason", ""),
                        "partial": act != "SELL_ALL", "sell_ratio": round(_ratio, 2),
                        "strength": r.get("strength"),
                        "cost": cost, "cur": cur, "price": cur,
                        "qty": _real_qty, "held_qty": _held,
                        "date": snaps[-1]["date"]})
            # 2026-11-23 P0-3：状态改由【成交回报】写（见 apply_sell_filled），
            # 选股阶段不再写盘 —— 否则 dry 轮/未成交轮也会累加 sold_ratio 导致卖 0 股。
        elif tgt > 0 and (cur / cost - 1) * 100 >= tgt:
            out.append({"code": code, "name": p.get("name", ""),
                        "reason": "止盈+%.1f%%" % ((cur / cost - 1) * 100),
                        "cost": cost, "cur": cur, "date": snaps[-1]["date"]})
    return out


def _is_long_hold(p):
    """长线/吃息持仓判定（2026-11-29 §139：未到期不清仓、至少留一手）。"""
    per = str((p or {}).get("period") or (p or {}).get("periodType") or "")
    return ("Long" in per or "Mid" in per or "长线" in per or
            "中长" in per or "Div" in per or "息" in per)


def _risk_confirm(snaps, p):
    """BB/OBV/WR/KDJ/量能卖出确认（与 APK PositionRisk.kt 同口径）。

    返回 (level, ratio)；R0/R1/R2 = 确认可减，R4/NA = 只有软信号，长线降为半仓。
    """
    try:
        from holding.position_risk import risk_action
        act = risk_action(snaps, cost=p.get("avg") or p.get("avgBuyPrice"),
                          qty=p.get("qty"))
        return str(act.get("level") or "NA"), act.get("ratio")
    except Exception:  # noqa: BLE001
        return "NA", None


def sell_candidates(store):
    """持仓中当日出现卖共振 → 次日开盘卖（用户铁律：卖共振前不卖）。"""
    holds = load_positions()          # 2026-11-23 P0：统一持仓
    out = []
    for p in holds:
        code = p.get("code")
        secid = p.get("secid") or code          # 2026-11-23 P0：K线库键带前缀
        snaps = [s for s in (store.get(secid, {}).get("snaps") or []) if s.get("close")][-80:]
        if len(snaps) < 30:
            continue
        sig = _signal_points(snaps)
        buy = {}; sell = {}
        for name, (bs, ss) in sig.items():
            for i in bs: buy[i] = buy.get(i, 0) + 1
            for i in ss: sell[i] = sell.get(i, 0) + 1
        last = len(snaps) - 1
        # 2026-11-25 用户定稿：卖点 = 波峰形态 + BB/OBV峰拐下 → 清仓（不留 T）
        # 数据依据 wave_peak_trough_core.json：加峰拐卖胜率 51.2%→59.1%
        _main_sell = False
        _main_mark = {}
        try:
            from wave import wave_main_battle as _MB 
            _main_sell = _MB.is_sell(snaps)
            if _main_sell:
                _main_mark = _MB.mark(snaps)
        except Exception:  # noqa: BLE001
            _main_sell = False
        _long = _is_long_hold(p)
        _lvl, _rr = _risk_confirm(snaps, p) if _long else ("NA", None)
        if _main_sell:
            _held = int(p.get("qty") or 0)
            # 长线：波峰+BB/OBV峰拐已是硬确认；未到期只减不清由 _place_sells 的留一手闸门保证。
            out.append({
                "code": code, "name": p.get("name", ""),
                "sell_signal": sell.get(last, 0), "date": snaps[last]["date"],
                "price": float(snaps[last]["close"]), "qty": _held,
                "held_qty": _held, "sell_ratio": 1.0,
                "wave_action": "MAIN_PEAK_SELL",
                "main_flag": _main_mark.get("flag"),
                "keep_one_lot": _long,
                "risk_level": _lvl,
                "reason": "主战场卖：波峰+BB/OBV峰拐下→减仓(长线留一手)",
            })
            continue
        # 2026-12-26 信号日细化（卖侧对称）：当天卖>=3 且当天无买点（同日买点→卖点失效）
        _s_n2, _b_n2 = sell.get(last, 0), buy.get(last, 0)
        _sell_day_ok = (_b_n2 == 0 and _s_n2 >= 3)
        if _sell_day_ok:
            _px = float(snaps[last]["close"])
            _held = int(p.get("qty") or 0)
            # 长线软信号必须有 R1/R2 硬确认，否则只减半（手册 §139.6 三档分批）。
            _ratio = 1.0 if (not _long or _lvl in ("R0", "R1", "R2")) else 0.5
            out.append({
                "code": code, "name": p.get("name", ""),
                "sell_signal": sell[last], "date": snaps[last]["date"],
                "price": _px, "qty": _held, "held_qty": _held,
                "sell_ratio": _ratio, "keep_one_lot": _long, "risk_level": _lvl,
                "reason": ("长线卖信号未过硬确认(%s)→只减半" % _lvl) if _ratio < 1 else "",
            })
    return out


def place_sells(sells, mode=None, log=None):
    """2026-11-19 P0 修复：卖共振→次日开盘卖单（此前只有信号无执行，该卖不卖）。
    走与买入同一网关/风控/台账；sells 由 sell_candidates() 产出。

    P1：真单卖单与买入共用同一把跨进程锁，杜绝 GUI/守护同时对同一票重复卖。
    """
    from trade import trade_gateway as tg 
    mode = mode_of(mode)
    ok_live, why = live_allowed()
    real = (mode == MODE_API_LIVE and ok_live)
    gateway = "qmt" if real else "paper"
    gw = tg.build(gateway, dry_run=not real)
    if not sells:
        return {"gateway": gateway, "mode": mode, "real": real, "ok": [], "rejected": []}
    if not real:
        return _place_sells_unlocked(sells, mode, log, gw, gateway, real)
    with _try_lock("resonance_order") as got:
        if not got:
            if log:
                log("[下单锁] 其他进程正在下单，卖单本轮跳过")
            return {"gateway": gateway, "mode": mode, "real": True, "ok": [], "rejected": [], "skipped": "locked"}
        return _place_sells_unlocked(sells, mode, log, gw, gateway, real)


def _place_sells_unlocked(sells, mode, log, gw, gateway, real):
    """place_sells 实际逻辑（调用方已按需持有跨进程锁）。"""
    from trade import trade_gateway as tg # 2026-11-23 实测发现：此处用 tg.Order 但未 import → NameError
    if not sells:
        return {"gateway": gateway, "mode": mode, "real": real, "ok": [], "rejected": []}
    built = []
    _posmap = {}
    try:
        for _p in load_positions():
            _posmap[_p["code"]] = _p
    except Exception:  # noqa: BLE001
        pass
    for s in sells:
        code = s.get("code") or ""
        # 2026-11-23 P0：卖价兜底（信号源现在会给 price；再兜底用持仓/1）
        px = float(s.get("next_open") or s.get("price") or 0)
        held = int(s.get("held_qty") or 0)
        if held <= 0:
            _pp = _posmap.get(code) or {}
            held = int(_pp.get("qty") or 0)
        ratio = float(s.get("sell_ratio") or 0)
        qty = int(s.get("qty") or 0)
        if qty <= 0 and held > 0:
            _r = ratio if 0 < ratio <= 1 else 1.0
            # 2026-11-25 审查P2修：不足1手时卖全部（原max(100)会把20股放大到100股）
            qty = (int(held * _r / 100) * 100) if held * _r >= 100 else held
            qty = min(qty, held)
        # 2026-11-29 §139 用户口径：长线未到期不清仓、最少保留一手（100股）。
        # 统一在下单点生效，覆盖波峰清仓、卖共振、止盈三条路径。
        _pp0 = _posmap.get(code) or {}
        if _is_long_hold(_pp0) or s.get("keep_one_lot"):
            if held <= 100:
                if log:
                    log("长线 %s 仅剩一手，跳过卖单" % code)
                continue
            if qty >= held:
                qty = ((held - 100) // 100) * 100
            else:
                qty = min(qty, held - 100)
            s["reason"] = str(s.get("reason") or "") + "｜长线留一手"
        if qty <= 0 or px <= 0:
            if log:
                log("卖单跳过 %s：持仓%d 比例%.2f 价格%.2f" % (code, held, ratio, px))
            continue
        built.append(tg.Order(symbol=code, side="sell", qty=qty, price=px,
                              order_type="limit",
                              reason="卖共振%s(%s) → 次日开盘卖" % (
                                  s.get("sell_signal", 0), s.get("date", ""))))
    if not built:
        return {"gateway": gateway, "mode": mode, "real": real, "ok": [], "rejected": []}
    res = gw.place(built, reason="resonance sell [%s]" % mode)
    # 2026-11-23 P0-5修：apply_sell_filled 之前全仓无调用者，
    # wave_sold_ratio / wave_peak 永不写盘 → 追踪止盈、保本止损、防重复卖全部失效。
    # 模拟档(paper)下单即成交 → 立即回写；真单由 QMT 成交回报(_qmt_fills_apply)回写。
    _ratio_map = {}
    _action_map = {}
    for _s in sells:
        _c = _s.get("code") or ""
        if _c:
            _ratio_map[_c] = float(_s.get("sell_ratio") or 0)
            _action_map[_c] = _s.get("wave_action") or ""
    # 2026-11-25: 真单的 wave_action 经状态文件交付成交回报(_qmt_fills_apply)，
    # 避免「向上 wave 留仓做 T」被 ATR 追踪止盈立刻清掉。2 小时内有效。
    if real and any(_action_map.values()):
        try:
            import time
            _af = os.path.join(ROOT, "data", "records", "_wave_sell_actions.json")
            os.makedirs(os.path.dirname(_af), exist_ok=True)
            _prev = {}
            if os.path.exists(_af):
                _prev = json.load(open(_af, encoding="utf-8")) or {}
            for _c, _a in _action_map.items():
                if _a:
                    _prev[_c] = {"action": _a, "ts": time.time()}
            json.dump(_prev, open(_af, "w", encoding="utf-8"), ensure_ascii=False)
        except Exception:  # noqa: BLE001
            pass
    for rec in (res.get("ok") or []):
        od = rec.get("order") or {}
        _sym = od.get("symbol") or ""
        _q = int(od.get("qty") or 0)
        _px = float(od.get("price") or 0)
        _log({"date": _today(), "code": _sym, "side": "sell",
              "price": _px, "qty": _q, "gateway": gateway,
              "mode": mode, "live": real, "status": "FILLED", "reason": od.get("reason", "")})
        if not real:
            # 模拟：立即按成交回写持仓（减 qty + 累加 sold_ratio + 全卖则移出）
            try:
                apply_sell_filled(_sym, _q, sell_ratio=_ratio_map.get(_sym), price=_px,
                                  wave_action=_action_map.get(_sym))
            except Exception:  # noqa: BLE001
                pass
    return dict(res, gateway=gateway, mode=mode, real=real)


def live_allowed():
    try:
        from live import live_trade_switch as lts 
        return lts.should_live("resonance")
    except Exception as e:  # noqa: BLE001
        return False, "实盘开关模块不可用：%s" % e


def today_bought_count(today=None):
    """当日已成功买入的**不同票**数（跨进程共享，来自台账 FILLED 买单）。"""
    today = today or _today()
    codes = set()
    try:
        with open(ORDER_LOG, "r", encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                if (r.get("date") == today and r.get("side") == "buy"
                        and r.get("status", "FILLED") == "FILLED"):
                    codes.add(r.get("code"))
    except Exception:  # noqa: BLE001
        pass
    return len(codes)


def current_holdings_count():
    """当前持仓只数（quant_holdings.json positions 中数量>0 的票）；读失败返回0。"""
    try:
        with open(HOLDINGS, "r", encoding="utf-8") as f:
            d = json.load(f)
        pos = (d or {}).get("positions") or []
        return sum(1 for p in pos if float(p.get("quantity") or p.get("qty") or 0) > 0)
    except Exception:  # noqa: BLE001
        return 0


def place_buys(cands, mode=None, log=None):
    """按模式下单：API_SIM(默认,真实接口+模拟) / API_LIVE(真实+实盘) / WEB_SIM(抓网页+模拟)。
    只做一只票，多档挂单，总额≤MAX_CAPITAL，剩余冻结。

    2026-11-19 P1 修跨进程竞态：整个 check→place→log 临界区加跨进程文件锁，
    并扣除当日其他进程已花的预算（today_spent），防止守护/GUI/CLI 三方重复下单/超预算。
    真单（real）必须持锁；模拟单不持锁（无资金风险，避免守护模拟与手工模拟互相阻塞）。
    """
    mode = mode_of(mode)
    ok_live, why = live_allowed()
    real = (mode == MODE_API_LIVE and ok_live)
    if not real:
        return _place_buys_unlocked(cands, mode, log, real_override=False)
    with _try_lock("resonance_order") as got:
        if not got:
            if log:
                log("[下单锁] 其他进程正在下单，本轮跳过（防重复）")
            else:
                print("[下单锁] 其他进程正在下单，本轮跳过（防重复）")
            return {"gateway": "qmt", "mode": mode, "real": True, "ok": [], "rejected": [], "skipped": "locked"}
        return _place_buys_unlocked(cands, mode, log, real_override=True)


def _place_buys_unlocked(cands, mode, log, real_override=False):
    """place_buys 的实际下单逻辑（调用方已按需持有跨进程锁）。"""
    from trade import trade_gateway as tg 
    ok_live, why = live_allowed()
    real = bool(real_override and ok_live) if real_override else False
    gateway = "qmt" if real else "paper"
    gw = tg.build(gateway, dry_run=not real)
    log_mode(log, mode, "网关=%s 真实下单=%s%s" % (
        gateway, real, ("（闸未开：%s）" % why) if (mode == MODE_API_LIVE and not ok_live) else ""))
    today = _today()
    built = []
    # 2026-11-18 安全：全局预算池（不因 max_stocks>1 放大 N 倍），逐票逐档按剩余额度裁剪。
    # 2026-11-19：扣掉当日其他进程已成交金额（跨进程共享预算），防止多进程各花满预算。
    remaining = available_capital() - today_spent(today)
    # 2026-11-23 P1修：AI仓位原来只挂在 cands[0]["pos_plan"]，place_buys 从不读
    # → 实际下单完全忽略 AI 仓位（会超配）。这里按总仓比例缩放本轮可用资金。
    try:
        _pp = (cands[0].get("pos_plan") if cands else None) or {}
        _tr = float(_pp.get("total_ratio") if _pp.get("total_ratio") is not None else 1.0)
        if 0 < _tr < 1.0:
            _before = remaining
            remaining = remaining * _tr
            log_mode(log, mode, "AI仓位：总仓%.0f%% → 本轮可用 %.0f（原 %.0f）" % (
                _tr * 100, remaining, _before))
    except Exception:  # noqa: BLE001
        pass
    budget0 = remaining
    if remaining <= 0:
        log_mode(log, mode, "当日跨进程预算已用尽（已花%.0f），跳过" % today_spent(today))
        return {"gateway": gateway, "mode": mode, "real": real, "ok": [], "rejected": []}
    # 2026-11-20 用户三层约束：当日最多 max_per_day 只、最多持有 max_holdings 只
    _c = cfg()
    bought_n = today_bought_count(today)
    held_n = current_holdings_count()
    if bought_n >= int(_c["max_per_day"]):
        log_mode(log, mode, "当日已买 %d 只（上限 %d），本轮跳过" % (
            bought_n, int(_c["max_per_day"])))
        return {"gateway": gateway, "mode": mode, "real": real, "ok": [], "rejected": []}
    if held_n >= int(_c["max_holdings"]):
        log_mode(log, mode, "当前持仓 %d 只（上限 %d），本轮跳过" % (
            held_n, int(_c["max_holdings"])))
        return {"gateway": gateway, "mode": mode, "real": real, "ok": [], "rejected": []}
    # 2026-11-20 暴跌熔断闸（用户口径：暴跌立刻清仓/不新开仓，回撤-20.8%->-2.3%）
    try:
        from crash import crash_circuit as CC 
        from kline.kline_store import load_store as _LS
        _st = _LS()
        _idx = {'kc': [x for x in (_st.get("sh000688", {}).get("snaps") or []) if x.get("close")],
                'cy': [x for x in (_st.get("sz399006", {}).get("snaps") or []) if x.get("close")]}
        # 2026-11-20：接 ABC 浪闸——只有 C 浪末端新鲜买点才允许从熔断恢复
        _abc = None
        try:
            from signals import abc_wave as _AW 
            _abc = _AW.signal(_idx['kc'], pct=5.0, fresh_days=3)
        except Exception as _e:  # noqa: BLE001
            log_mode(log, mode, '[ABC/BB] 信号异常(按无信号处理): %s' % _e)
            pass
        # 2026-11-21 BB乖离率(BIAS6)(BIAS6)拐头：BB线拐头向下=常态清仓信号
        _bb = None
        try:
            from report import huabao_bb as _BT 
            _bb = _BT.signal(_idx['kc'], n=6)
        except Exception as _e:  # noqa: BLE001
            log_mode(log, mode, '[ABC/BB/熔断] 信号异常(按无信号处理): %s' % _e)
            pass
        _cs = CC.state(_idx, has_signal=bool(cands), mode="r2", abc_action=_abc, bb_action=_bb)
        if _cs.get("halted") or _cs.get("clear"):
            log_mode(log, mode, "暴跌熔断[%s]：暂停新开仓（%s, weight=%s）" % (mode, _cs.get("reason"), _cs.get("weight")))
            return {"gateway": gateway, "mode": mode, "real": real, "ok": [], "rejected": [],
                    "crash_halt": _cs.get("reason")}
    except Exception as _e:  # noqa: BLE001
        log_mode(log, mode, '[ABC/BB/熔断] 信号异常(按无信号处理): %s' % _e)
        pass
    for c in cands[:int(_c["max_per_day"]) - bought_n]:   # 只补当日剩余额度
        if _already_bought(c["code"], today):
            log_mode(log, mode, "%s 今日已买过，跳过" % c["code"])
            continue
        for rung in (c.get("ladder") or []):
            px, qty = float(rung["price"]), int(rung["qty"])
            while qty > 0 and qty * px > remaining:
                qty -= 100                     # 按手递减直到装进剩余预算
            if qty <= 0:
                log_mode(log, mode, "%s 第%d档超出剩余预算%.0f，跳过" % (
                    c["code"], rung["tier"], remaining))
                continue
            remaining -= qty * px
            built.append(tg.Order(
                symbol=c["code"], side="buy", qty=qty, price=px, order_type="limit",
                reason="共振多档[%s/%d档] %s res%d trend%s eff%.2f%% [%s]" % (
                    c["action"], int(rung["tier"] or 0), mode, int(c["resonance"] or 0), c["trend"],
                    c["eff_avg"], c["code"])))
    if not built:
        log_mode(log, mode, "无有效挂单档位（或预算不足）")
        return {"gateway": gateway, "mode": mode, "real": real, "ok": [], "rejected": []}
    total = sum(o.qty * o.price for o in built)
    log_mode(log, mode, "多档挂单 %d 档 总额%.0f/预算%.0f（剩余%.0f冻结）" % (
        len(built), total, budget0, remaining))
    res = gw.place(built, reason="resonance ladder [%s]" % mode)
    # 2026-11-18：只把**成功报单**记入台账；被风控/闸门拒绝的不写入"今日已买"，
    # 否则当日后续轮次会误跳过该票导致真漏买。
    # 2026-11-19 审查修：按 (symbol, price, qty) 精确匹配成功档位，
    # 旧版按 symbol 集合判定 → 同票6档中1档成功就把6档全标FILLED，漏买/重复买风险。
    ok_keys = set()
    for rec in (res.get("ok") or []):
        od = rec.get("order") or {}
        ok_keys.add((od.get("symbol"), round(float(od.get("price") or 0), 3), int(od.get("qty") or 0)))
    for o in built:
        hit = (o.symbol, round(float(o.price), 3), int(o.qty)) in ok_keys
        log_rec = {"date": today, "code": o.symbol, "side": "buy", "price": o.price,
                   "qty": o.qty, "gateway": gateway, "mode": mode, "live": real,
                   "status": "FILLED" if hit else "REJECTED",
                   "reason": o.reason}
        _log(log_rec)
    return dict(res, gateway=gateway, mode=mode, real=real)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default=None,
                    help="WEB_SIM(网页抓+模拟) / API_SIM(真实接口+模拟,默认) / API_LIVE(真实接口+实盘)")
    ap.add_argument("--dry", action="store_true", help="强制模拟（等价 API_SIM，安全）")
    ap.add_argument("--check", action="store_true", help="只检查候选/挂单价，不下单")
    ap.add_argument("--sell", action="store_true", help="卖共振平仓检查")
    ap.add_argument("--max", type=int, default=5)
    a = ap.parse_args()

    mode = MODE_API_SIM if a.dry else mode_of(a.mode)
    log_mode(None, mode, "启动")

    store = load_store()
    if a.sell:
        sells = sell_candidates(store)
        print("=== 卖共振平仓信号（卖共振前不卖）===")
        for s in sells:
            print("  %s %s 卖共振%d @%s → 次日开盘卖" % (
                s["code"], s["name"], s["sell_signal"], s["date"]))
        if not sells:
            print("  无卖共振信号，继续持有")
        return

    cands = candidates(store, max_items=a.max)
    _c = cfg()
    log_mode(None, mode, "共振买入候选（每轮选最优质1只·当日最多%d只，股价≤%.0f，仓位≤%.0f×%.0f%%=%.0f可用）" % (
        int(_c["max_per_day"]), float(_c["max_price"]), float(_c["capital_limit"]),
        float(_c["position_ratio"]) * 100, available_capital()))
    for c in cands:
        print("  %s %s 质量%.1f(趋势%.0f/有效%.0f/基本面%.0f) 共振%d 趋势%s → %s %.2f" % (
            c["code"], c["name"], c["quality"]["score"], c["quality"]["trend_score"],
            c["quality"]["eff_score"], c["quality"]["fundamental_proxy"],
            c["resonance"], c["trend"], c["action"], c["price"]))
        for rung in c.get("ladder") or []:
            print("     第%d档 %.2f × %d股 = %.0f元" % (
                rung["tier"], rung["price"], rung["qty"], rung["amount"]))
        print("     合计投资 %.0f 元（剩余冻结）" % c.get("total_amount", 0))
    if not cands:
        log_mode(None, mode, "无符合条件的候选")
        return
    if a.check:
        log_mode(None, mode, "--check 只检查不下单")
        return
    res = place_buys(cands, mode=mode)
    log_mode(None, mode, "下单结果 gateway=%s real=%s ok=%d rejected=%d" % (
        res.get("gateway"), res.get("real"),
        len(res.get("ok") or []), len(res.get("rejected") or [])))


if __name__ == "__main__":
    main()
