# -*- coding: utf-8 -*-
"""候选自动写 orders.json 给 QMT 模拟下单（2026-11-26 用户定稿）。

用户口径：候选自动写 orders.json 给 QMT 下单（现在是模拟，不怕）。
流程：publish 每轮选股 → 本模块读 push_latest.json 的 picks.rows（短线候选）
      → 生成 orders.json（QMT 桥接格式）→ QMT 策略读它执行模拟下单。

安全设计：
- 只处理「短线」候选，且带 WBO 标记优先
- 今日已下单的票去重（读 fills.json 已成交/已发送）
- 单笔数量固定100股（模拟），总仓位上限5只
- 写 orders.json 用原子写（tmp+replace）
"""
from __future__ import print_function
import json, os, sys, time
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)
from util import bootstrap as _bootstrap # noqa: E402
_bootstrap.ensure_path()  # 2026-12-02：QMT 子目录迁入 qmt/ 后仍需裸名可解析
ROOT = _bootstrap.repo_root()  # 2026-12-22：frozen 下 ROOT 指向 _internal/exe 会读写错 data/
PUSH = os.path.join(ROOT, 'data', 'push_latest.json')
ORDERS = os.path.join(ROOT, 'data', 'qmt_bridge', 'orders.json')
FILLS = os.path.join(ROOT, 'data', 'qmt_bridge', 'fills.json')
STATE = os.path.join(ROOT, 'data', 'records', 'auto_orders_state.json')
AUTO_ORDERS_CONFIG = os.path.join(ROOT, 'data', 'qmt_bridge', 'auto_orders_config.json')
# 2026-12-16：策略信号执行台账（append-only jsonl）。
# 用户诉求：「exe 能不能看到策略信号执行的记录？虽然没有结果，也写一行具体的执行时间」。
# 以前 auto_orders 只在**成功下单**时才更新 auto_orders_state.json（sent 集合），
# 0 单的那一轮**什么都不留** → exe 上看不到「今天跑过没有、什么时候跑的、为什么没单」。
EXEC_LOG = os.path.join(ROOT, 'data', 'records', 'auto_orders_exec.jsonl')
MAX_EXEC_ROWS = 500


def _load(p, default):
    try: return json.load(open(p, encoding='utf-8')) or default
    except Exception: return default


def _append_exec_log(rec):
    """追加一条执行记录（失败也不影响主流程）。

    2026-12-17：顺手落实 MAX_EXEC_ROWS（此前定义但未用，台账会无限增长）。
    """
    try:
        import io as _io
        os.makedirs(os.path.dirname(EXEC_LOG), exist_ok=True)
        with _io.open(EXEC_LOG, 'a', encoding='utf-8') as f:
            f.write(json.dumps(rec, ensure_ascii=False) + '\n')
        with _io.open(EXEC_LOG, 'r', encoding='utf-8') as f:
            lines = f.readlines()
        if len(lines) > MAX_EXEC_ROWS:
            with _io.open(EXEC_LOG, 'w', encoding='utf-8') as f:
                f.writelines(lines[-MAX_EXEC_ROWS:])
    except Exception:
        pass


def _log_early(mode, reason, rows=0, sent_count=0, **extra):
    """早退路径也留一行执行记录（2026-12-17）。

    用户诉求「虽然没有结果，也写一行具体的执行时间」。此前 asof 非今日 /
    非交易时段 / 动态闸暂停 / 写盘失败这些早退全部静默 return，exe「执行记录」
    只看到零星几条，无法回答「今天到底跑过没有、几点跑的、为什么没单」。
    """
    rec = {
        'ts': time.strftime('%Y-%m-%d %H:%M:%S'),
        'date': time.strftime('%Y-%m-%d'),
        'mode': mode, 'submitted': 0, 'candidates': rows,
        'reason': reason,
        'push_asof': str(_load(PUSH, {}).get('asof') or ''),
        'sent_count': sent_count,
    }
    rec.update(extra)
    _append_exec_log(rec)


def exec_log(n=30):
    """读最近 n 条执行记录（新的在前）。exe「策略信号执行记录」用。"""
    rows = []
    try:
        with open(EXEC_LOG, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except Exception:
                    continue
    except Exception:
        return []
    return rows[-n:][::-1]


def diagnose():
    """「为什么没有可下单候选」诊断（2026-12-12，exe「预览订单」用）。

    返回 {"ok": bool, "reasons": [str], "asof": str, "rows": int,
          "allowed_periods": [...], "sent": int}
    —— 之前 exe 弹「当前没有可下单候选」但不说原因，用户以为是 bug，
    实际多数情况是「非交易日 / push 不是今日 / 候选里没有短线票」。
    """
    today = time.strftime('%Y-%m-%d')
    reasons = []
    push = _load(PUSH, {})
    asof = str(push.get('asof') or '')
    rows = ((push.get('items') or {}).get('picks') or {}).get('rows') or []
    _periods = os.environ.get('AUTO_ORDERS_PERIODS', '短线').strip() or '短线'
    allowed = {x.strip() for x in _periods.split(',') if x.strip()}
    state = _load(STATE, {})
    sent = set(state.get('sent') or []) if state.get('date') == today else set()
    if not os.path.isfile(PUSH):
        reasons.append("push_latest.json 不存在（PC 守护还没跑过推送）")
    if not asof:
        reasons.append("push_latest.json 缺 asof 字段")
    elif asof != today:
        reasons.append("push_latest.json 是 %s 的数据，不是今日（%s）；"
                       "非交易日/盘后不会自动刷新为今日" % (asof, today))
    if not rows:
        reasons.append("push_latest.json 的 items.picks.rows 为空（本轮无候选）")
    else:
        hdr = ((push.get('items') or {}).get('picks') or {}).get('header') or []
        _ci = lambda names, default: next(
            (hdr.index(n) for n in names if n in hdr), default)
        I_PERIOD = _ci(['周期'], 4)
        periods = []
        for r in rows:
            if len(r) > I_PERIOD:
                p = str(r[I_PERIOD]).strip()
                periods.append({'short': '短线', 'mid': '中线', 'long': '长线'}.get(p, p))
        hit = [p for p in periods if p in allowed]
        if periods and not hit:
            reasons.append("候选里没有「%s」周期的票（现有：%s）"
                           % ("/".join(sorted(allowed)), "、".join(sorted(set(periods)))))
        if sent and not hit:
            reasons.append("今日已下过 %d 只同票（去重）" % len(sent))
    if not reasons:
        reasons.append("候选存在但都缺少有效价格（低吸档为空且 QMT 快照不新鲜）")
    return {"ok": False, "reasons": reasons, "asof": asof, "rows": len(rows),
            "allowed_periods": sorted(allowed), "sent": len(sent)}


def selection_live():
    """已废弃（2026-12-22）：选股实盘改由四周期开关 live_trade_switch 控制。

    保留函数仅为兼容旧调用，恒返回 False（不允许旧“选股:实盘”单键绕过周期开关）。
    """
    return False


def set_selection_live(live):
    """已废弃（2026-12-22）：请改用 live_trade_switch.set_flags 的四周期开关。"""
    return None


def auto_orders_enabled():
    """选股自动下单总开关（2026-12-21 用户口径：只允许逐票实盘标的自动交易时关闭选股自动单）。

    auto_orders_config.json 的 `enabled`（缺省 true 兼容旧行为；显式 false 才停）。
    """
    try:
        cfg = _load(AUTO_ORDERS_CONFIG, {})
        if isinstance(cfg, dict) and cfg.get("enabled") is not None:
            return bool(cfg.get("enabled"))
    except Exception:  # noqa: BLE001
        pass
    return True


def track_config():
    """2026-12-29 双轨口径：paper 与 QMT 各自独立开关 + 周期，公共参数另存。

    `auto_orders_config.json`：
      · selection_target: "both" | "paper" | "qmt"（"both"=paper 模拟选股 + QMT 实盘候选并行）
      · paper_enabled / paper_periods：exe pick_auto 模拟盘选股开关与周期
      · qmt_enabled  / qmt_periods ：本模块写 orders.json 的开关与周期
      · allowed_periods：兼容旧字段，缺省时作为两条轨的共同周期
    """
    cfg = _load(AUTO_ORDERS_CONFIG, {}) or {}
    if not isinstance(cfg, dict):
        cfg = {}
    return cfg


def selection_target():
    try:
        cfg = track_config()
        if cfg.get("selection_target"):
            return str(cfg["selection_target"]).strip().lower()
    except Exception:  # noqa: BLE001
        pass
    return "qmt"


def configured_max_orders(default=5):
    """单轮最多推几笔：配置文件 > 环境变量 > 默认 5（2026-12-07）。

    用户「只推最好的一只看效果」：写
      data/qmt_bridge/auto_orders_config.json = {"max_orders": 1}
    即可，不必改守护启动参数、不必重启（每次 generate 都重读）。
    push_latest.items.picks.rows 本身就是按优先级排好序的，取前 1 行即「最好的一只」。
    """
    cap = default
    try:
        cfg = _load(AUTO_ORDERS_CONFIG, {})
        if isinstance(cfg, dict) and cfg.get('max_orders') is not None:
            cap = int(cfg['max_orders'])
    except (TypeError, ValueError):
        pass
    try:
        cap = int(os.environ.get('AUTO_ORDERS_MAX_ORDERS', str(cap)))
    except (TypeError, ValueError):
        pass
    return max(1, min(cap, 20))


def configured_daily_max_orders(default=2):
    """单日最多下几笔（0=不限制）：配置文件 daily_max_orders > 环境变量 AUTO_ORDERS_DAILY_MAX。

    2026-12-22 用户口径「早上限制一只，只买一手」：max_orders=1 只限单轮，
    多轮推送时仍会继续取下一只；要全天只买 1 只就同时设 daily_max_orders=1。
    """
    cap = default
    try:
        cfg = _load(AUTO_ORDERS_CONFIG, {})
        if isinstance(cfg, dict) and cfg.get("daily_max_orders") is not None:
            cap = int(cfg["daily_max_orders"])
    except (TypeError, ValueError):
        pass
    try:
        env = os.environ.get("AUTO_ORDERS_DAILY_MAX")
        if env not in (None, ""):
            cap = int(env)
    except (TypeError, ValueError):
        pass
    return max(0, int(cap or 0))


def configured_daily_max_by_kind(kind, default=1):
    """单日分品类最多下几只（0=不限）：ETF daily_max_etf_orders / 股票 daily_max_stock_orders。

    2026-12-24 用户口径：「每一个交易日 ETF 下单数控制在 1~2（目前先 1），
    股票下单控制在 1~3 只（目前先 1）」。配置数据与 exe「选股自动单参数」同一份。
    """
    key = 'daily_max_etf_orders' if kind == 'etf' else 'daily_max_stock_orders'
    env = 'AUTO_ORDERS_DAILY_MAX_ETF' if kind == 'etf' else 'AUTO_ORDERS_DAILY_MAX_STOCK'
    cap = default
    try:
        cfg = _load(AUTO_ORDERS_CONFIG, {})
        if isinstance(cfg, dict) and cfg.get(key) is not None:
            cap = int(cfg[key])
    except (TypeError, ValueError):
        pass
    try:
        v = os.environ.get(env)
        if v not in (None, ''):
            cap = int(v)
    except (TypeError, ValueError):
        pass
    return max(0, int(cap or 0))


def configured_lot_by_price(px, cfg=None):
    """按单价分档股数（2026-12-31）：低于价格线买 lot_below，高于买 lot_above。"""
    try:
        cfg = cfg if isinstance(cfg, dict) else (_load(AUTO_ORDERS_CONFIG, {}) or {})
        if not cfg.get("lot_by_price"):
            return None
        th = float(cfg.get("lot_price_threshold") or 20)
        lot = int(cfg.get("lot_below") if float(px or 0) < th else (cfg.get("lot_above") or 100))
        return max(100, (lot // 100) * 100)
    except Exception:  # noqa: BLE001
        return None


def configured_order_qty(default=None):
    """每单股数覆盖（2026-12-22）：auto_orders_config.qty / AUTO_ORDERS_QTY。

    None=按风险预算 qty_for(px)；设 100 即固定「一手」（A 股 1 手=100 股，非整百向下取整）。
    用户口径「只买一手」→ data/qmt_bridge/auto_orders_config.json 写 {"qty": 100}。
    """
    q = default
    try:
        cfg = _load(AUTO_ORDERS_CONFIG, {})
        if isinstance(cfg, dict) and cfg.get("qty") is not None:
            q = cfg.get("qty")
    except Exception:  # noqa: BLE001
        pass
    try:
        env = os.environ.get("AUTO_ORDERS_QTY")
        if env not in (None, ""):
            q = env
    except Exception:  # noqa: BLE001
        pass
    if q is None:
        return None
    try:
        v = int(float(q))
    except (TypeError, ValueError):
        return None
    if v <= 0:
        return None
    return max(100, (v // 100) * 100)


def purge_stale_orders(reason='cross-day purge'):
    """下一个交易日开始前清掉跨日未消费旧单（2026-12-07 用户问「会不会误买」）。

    QMT 侧 core/qmt/WBO.py:1262 已有 `ts[:10] != today -> EXPIRED` 被动闸，
    正常情况不会误买；但 PC 侧此前没有任何主动清空：
      · 旧单一直挂在 orders.json，QMT 重启 / processed 集合重置会重复扫并刷 EXPIRED；
      · 一旦别处重写 orders.json 漏带 ts，被动闸就失效，存在真误买窗口；
      · 中午/盘后生成的单子次日开盘前不该继续留在指令文件里。
    这里做主动清空（双保险）。只清「整份都是上一交易日」的文件，
    同日新单即使未消费也一律保留，避免误抹刚推的有效指令。
    """
    doc = _load(ORDERS, {})
    orders = (doc.get('orders') or []) if isinstance(doc, dict) else []
    if not orders:
        return 0
    today = time.strftime('%Y-%m-%d')
    stale = [o for o in orders
             if str(o.get('ts') or doc.get('updated') or '')[:10] != today]
    if not stale or len(stale) != len(orders):
        return 0
    try:
        # 2026-12-11：不再丢历史。清 active orders 前先归档到 orders_history.jsonl，
        # 供 exe「QMT → 📈 巡诊」统计 D+1~D+5，历史委托/撤单都可复盘。
        hist = os.path.join(os.path.dirname(ORDERS), 'orders_history.jsonl')
        with open(hist, 'a', encoding='utf-8') as f:
            for o in stale:
                rec = dict(o)
                rec['archived_at'] = time.strftime('%Y-%m-%d %H:%M:%S')
                rec['archive_reason'] = reason[:120]
                f.write(json.dumps(rec, ensure_ascii=False) + '\n')
        from qmt import qmt_inner_config as _QC
        _QC.write_orders([], meta={'source': 'auto_orders_purge', 'sim': True,
                                   'reason': reason[:120]}, live=True)
        _QC.write_cancels([str(o.get('id') or '') for o in stale])
    except Exception as e:  # noqa: BLE001
        print('[auto_orders] 跨日旧单清空失败：%s' % str(e)[:100])
        return 0
    print('[auto_orders] 跨日旧单已归档并清空 %d 笔（当日 %s，原单日期 %s）'
          % (len(stale), today, str(stale[0].get('ts') or '')[:10]))
    return len(stale)


def _equity():
    """账户权益（元）：优先 qmt_bridge/account.json 的 total_asset，其次环境变量，最后 10 万默认。"""
    for name in ('account.json', 'asset.json'):
        try:
            d = _load(os.path.join(os.path.dirname(ORDERS), name), {})
            for k in ('total_asset', 'totalAsset', 'asset', 'equity'):
                v = d.get(k) if isinstance(d, dict) else None
                if v:
                    return float(v)
        except Exception:  # noqa: BLE001
            pass
    try:
        return float(os.environ.get('QMT_EQUITY', '100000'))
    except ValueError:
        return 100000.0


def qty_for(price, equity=None, risk_pct=0.005, stop_pct=0.05, max_pos_pct=0.10):
    """风险预算 sizing（2026-12-04）：按「单笔风险 0.5% / 止损 5%」和「单票不超 10%」取小。

    原来固定 100 股：300 元票只有 3 万分之一仓位，5 元票却过重。改为：
      风险预算 = 权益 × risk_pct，可承受股数 = 风险预算 / (价 × stop_pct)
      仓位上限 = 权益 × max_pos_pct / 价
    取两者较小值，向下取整到 100 股，最少 100。
    """
    if not price or price <= 0:
        return 100
    eq = float(equity if equity is not None else _equity())
    by_risk = (eq * risk_pct) / (price * stop_pct)
    by_pos = (eq * max_pos_pct) / price
    lots = int(min(by_risk, by_pos) // 100)
    return max(100, lots * 100)


def _in_trade_window():
    """交易日 09:25~15:05 才允许下单。

    2026-11-30：夜间/周末跑轮生成的订单价格是当日收盘前快照，QMT 端 `ts[:10]` 日期闸
    次日必判 EXPIRED（`WBO.EXPIRED`），等于白写一份 orders.json 并可能覆盖有效文件。
    需要预演时用 AUTO_ORDERS_ANYTIME=1 强制放行。
    """
    if os.environ.get('AUTO_ORDERS_ANYTIME', '').strip().lower() in ('1', 'true', 'yes', 'on'):
        return True
    lt = time.localtime()
    if lt.tm_wday >= 5:
        return False
    hm = lt.tm_hour * 60 + lt.tm_min
    return (9 * 60 + 25) <= hm <= (15 * 60 + 5)


# ── 2026-12-06：默认关闭的「动态风控闸」（AUTO_ORDERS_DYNAMIC=1 打开）──────────
# 背景：生产 orders.json 链此前全天固定（max_orders=5 / risk 0.5% / 单笔 3 万），
# 不读大盘状态、不读突发新闻、没有指数急跌硬闸；market_env / crash_* / news_*
# 的代码都存在，但停在「选股 DAG / 情报推送 / APK 虚拟盘 / 回测」层。
# 本闸只做「少买 / 暂停新开仓 / 撤未消费指令」，**不自动减仓**
#（自动减仓属跨 PC Python + APK Kotlin 的镜像改动，必须开关 A/B 后才能上生产）。
# ⚠ 默认 off；2026-12-06 A/B（smalltools/live/order_dynamic_bt.py，
# data/stats_archive/order_dynamic_bt.json，4595 个交易日）已证伪这三条指数阈值：
# 全样本 fwd5 +0.17%，急跌日 +0.25% / 走弱日 +0.31% / 急涨日 +0.44%，
# 即「跌了停买、涨了不追」在指数口径下都是负增量 → **暂不切 on**。
# 真要做动态风控，应改用「真实推送持仓的前向收益」逐日对齐，而不是拍指数阈值。
NEWS_POOL = os.path.join(ROOT, 'smalltools', 'records', '_offhour_news_pool.jsonl')
SNAPSHOT = os.path.join(ROOT, 'data', 'qmt_bridge', 'market_snapshot.json')


def dynamic_gate(now=None):
    """返回 {enabled, allow_new, max_orders, risk_scale, cancel, reasons[]}。"""
    off = {'enabled': False, 'allow_new': True, 'max_orders': None,
           'risk_scale': 1.0, 'cancel': False, 'reasons': []}
    if os.environ.get('AUTO_ORDERS_DYNAMIC', '').strip().lower() not in ('1', 'true', 'yes', 'on'):
        return off
    now = now or time.time()
    reasons, allow, cancel, cap, scale = [], True, False, None, 1.0
    # ① 指数快照：QMT 每 10s 导一次。必须新鲜且 tick 是当日，否则休市的旧 tick 会误判。
    snap = _load(SNAPSHOT, {})
    fresh = 0 <= (now - float(snap.get('ts') or 0)) <= 300
    idx = snap.get('index_000001') or {}
    tick_day = ''
    try:
        tick_day = time.strftime('%Y-%m-%d', time.localtime(float(idx.get('time') or 0) / 1000))
    except Exception:
        pass
    if not fresh or tick_day != time.strftime('%Y-%m-%d'):
        reasons.append('指数快照非当日/已过期（%.0fs, tick=%s）→ 指数判据跳过'
                       % (now - float(snap.get('ts') or 0), tick_day or '?'))
    else:
        pre, last = float(idx.get('pre_close') or 0), float(idx.get('last') or 0)
        if pre > 0 and last > 0:
            chg = (last / pre - 1) * 100
            reasons.append('上证当日 %+.2f%%' % chg)
            if chg <= -2.0:            # crash_guard.IDX_PANIC_SH 同阈值
                allow, cancel = False, True
                reasons.append('触发指数急跌 → 暂停新开仓 + 撤未消费指令')
            elif chg <= -1.0:
                cap, scale = 2, 0.5
                reasons.append('指数走弱 → 单轮上限 2 只、风险预算减半')
            elif chg >= 2.0:
                cap = 2
                reasons.append('指数急涨 → 不追高，单轮上限 2 只')
    # ② 突发新闻：非交易时段新闻池里 30 分钟内的 MAJOR 条目
    try:
        with open(NEWS_POOL, encoding='utf-8', errors='replace') as f:
            lines = f.read().splitlines()[-200:]
        for line in lines:
            try:
                d = json.loads(line)
                flag = str(d.get('level') or d.get('tag') or d.get('kind') or '')
                ts = float(d.get('ts') or d.get('time_epoch') or 0)
            except Exception:
                if 'MAJOR' not in line.upper():
                    continue
                flag, ts, d = 'MAJOR', 0, {}
            if 'MAJOR' in flag.upper() or d.get('major') is True:
                if ts and 0 <= now - ts <= 1800:
                    allow, cancel = False, True
                    reasons.append('30 分钟内 MAJOR 突发新闻 → 暂停新开仓 + 撤未消费指令')
                    break
    except Exception:
        pass
    # ③ 已存在的熔断判定（AUTO_CRASH_GUARD=1 时才有内容）
    try:
        from crash.crash_guard import evaluate
        halt, level, rs = evaluate()
        if halt:
            allow, cancel = False, True
            reasons.append('crash_guard %s：%s' % (level, '；'.join(rs)[:100]))
    except Exception:
        pass
    return {'enabled': True, 'allow_new': allow, 'max_orders': cap,
            'risk_scale': scale, 'cancel': cancel, 'reasons': reasons}


def _halt_unconsumed(reason):
    """撤掉 PC 侧还没被 QMT 消费的指令：清空 orders.json + 写 cancel_orders.json。"""
    doc = _load(ORDERS, {})
    pending = [o for o in (doc.get('orders') or []) if not o.get('consumed')]
    if not pending:
        return 0
    try:
        from qmt import qmt_inner_config as _QC
        _QC.write_orders([], meta={'source': 'auto_orders_dynamic', 'sim': True,
                                   'reason': reason[:120]}, live=True)
        _QC.write_cancels([str(o.get('id') or o.get('qmt_code') or '') for o in pending])
    except Exception as e:  # noqa: BLE001
        print('[auto_orders][dynamic] 撤单失败：%s' % str(e)[:100])
        return 0
    return len(pending)


def generate(max_orders=None, qty=None, require_wbo=False, dry=False, return_orders=False):
    """从今日候选生成 orders.json。返回生成的订单数。

    dry=True：只返回订单清单，不写 orders.json / 不改 state（exe「预览订单」用），
    且不受交易时段闸限制（预览随时可看）。
    max_orders=None → 读 configured_max_orders()（配置文件 / 环境变量 / 默认 5）。
    """
    if not auto_orders_enabled():
        print('[auto_orders] 选股自动下单已关闭（auto_orders_config.enabled=false），本轮跳过')
        _append_exec_log({
            'ts': time.strftime('%Y-%m-%d %H:%M:%S'), 'date': time.strftime('%Y-%m-%d'),
            'mode': 'dry' if dry else 'write', 'submitted': 0, 'candidates': 0,
            'reason': '选股自动下单已关闭（enabled=false）',
        })
        return 0
    _tc = track_config()
    _tgt = selection_target()
    if _tgt == "paper" or _tc.get("qmt_enabled") is False:
        # 2026-12-29 双轨：paper 轨恒可跑；QMT 轨关闭时不写 orders.json
        reason = "QMT 选股轨未启用（selection_target=%s, qmt_enabled=%s）" % (
            _tgt, _tc.get("qmt_enabled", "未设"))
        print('[auto_orders] %s，本轮不写 orders.json' % reason)
        _log_early('paper', reason)
        return 0
    if max_orders is None:
        max_orders = configured_max_orders()
    # 2026-12-07：跨交易日旧单主动清空（QMT 侧另有 EXPIRED 被动闸，双保险）。
    # dry 预览必须无副作用，不触发。
    if not dry:
        purge_stale_orders()
    if not dry and not _in_trade_window():
        _log_early('write', '非交易时段，跳过下单（需预演设 AUTO_ORDERS_ANYTIME=1）')
        print('[auto_orders] 非交易时段，跳过下单（需预演设 AUTO_ORDERS_ANYTIME=1）')
        return 0
    # 2026-12-06：动态风控闸（默认 off）。dry 预览不受影响，便于随时查看闸的读数。
    gate = dynamic_gate()
    risk_scale = 1.0
    if gate['enabled'] and not dry:
        for _r in gate['reasons']:
            print('[auto_orders][dynamic] ' + _r)
        if not gate['allow_new']:
            n_halt = _halt_unconsumed('；'.join(gate['reasons'])) if gate['cancel'] else 0
            _log_early('write', '动态风控闸暂停新开仓：%s；撤未消费指令 %d 笔'
                       % ('；'.join(gate['reasons'])[:120], n_halt))
            print('[auto_orders][dynamic] 暂停新开仓；撤未消费指令 %d 笔' % n_halt)
            return 0
        if gate.get('max_orders'):
            max_orders = min(max_orders, int(gate['max_orders']))
        risk_scale = float(gate.get('risk_scale') or 1.0)
    push = _load(PUSH, {})
    # 2026-11-26 P1修：只处理当日候选，绝不拿T-1的push下单
    asof = str(push.get('asof') or '')
    if not asof or asof != time.strftime('%Y-%m-%d'):
        _log_early('dry' if dry else 'write',
                   'push asof=%s 非今日（%s），跳过'
                   % (asof or '空', time.strftime('%Y-%m-%d')))
        print('[auto_orders] push asof=%s 非今日，跳过' % asof)
        return 0
    rows = ((push.get('items') or {}).get('picks') or {}).get('rows') or []
    # 2026-12-04：按表头定位列，避免主表列序调整后索引错位导致「永远不下单」
    _hdr = ((push.get('items') or {}).get('picks') or {}).get('header') or []
    def _ci(names, default):
        for _n in names:
            if _n in _hdr:
                return _hdr.index(_n)
        return default
    I_NAME, I_CODE, I_SRC, I_BOARD, I_PERIOD = (
        _ci(['名称'], 0), _ci(['代码', '股票代码'], 1), _ci(['来源', '信号'], 2),
        _ci(['板块'], 3), _ci(['周期'], 4))
    I_PRICE = _ci(['低吸区', '买入区', '现价'], 11)
    # 允许的周期（2026-12-22 四周期开关版）：默认四个周期都参与；真正放行由
    # live_trade_switch.should_live_period(周期) 决定（TRADE_LIVE + 该周期开关）。
    # 2026-12-27：允许周期由「工作台→选股→⚙ 下单参数」写入 auto_orders_config.json
    # 的 allowed_periods 控制；未配置时回落环境变量 / 默认四周期。
    _cfg_p = track_config()
    # 2026-12-29：QMT 轨优先读 qmt_periods，未配置回落 allowed_periods
    _cfg_periods = _cfg_p.get('qmt_periods')
    if not _cfg_periods:
        _cfg_periods = _cfg_p.get('allowed_periods')
    if isinstance(_cfg_periods, (list, tuple)):
        _periods = ','.join(str(x) for x in _cfg_periods)
    elif _cfg_periods:
        _periods = str(_cfg_periods)
    else:
        _periods = os.environ.get('AUTO_ORDERS_PERIODS', '短线,中线,长线,基金')
    _periods = _periods.strip() or '短线,中线,长线,基金'
    allowed_periods = {x.strip() for x in _periods.split(',') if x.strip()}
    _PKEY = {'短线': 'short', '中线': 'mid', '长线': 'long', '基金': 'fund',
             'short': 'short', 'mid': 'mid', 'long': 'long', 'fund': 'fund'}
    fills = _load(FILLS, {})
    state = _load(STATE, {})
    today = time.strftime('%Y-%m-%d')
    sent = set()
    # 2026-12-07 修复：fills.json 是 500 条环形缓冲，跨日 SENT 会把同一批代码
    # 永久判成「已下单」（今日候选恰好与 12-06 的 5 只重合 → 自动推单恒为 0）。
    # 只按「当日」回执去重；状态文件本身已按 date 跨日重置。
    for r in (fills.get('fills') or []):
        c = str(r.get('code') or r.get('symbol') or '')
        ts = str(r.get('ts') or '')
        if not c or r.get('status') not in ('SENT', 'FILLED', 'ACCEPTED'):
            continue
        if ts[:10] and ts[:10] != today:
            continue
        sent.add(c.replace('.SH', '').replace('.SZ', ''))
    if state.get('date') != today:
        state = {'date': today, 'sent': []}
    sent.update(state.get('sent') or [])
    # 2026-12-22 单日总上限（0=不限）：全天只买 N 只，跨多轮推送也生效。
    # 只数 state['sent']（auto_orders 自己已提交的），不把其它策略/手动成交算进来。
    _daily_cap = configured_daily_max_orders()
    _n_auto_today = len(state.get('sent') or [])
    _daily_blocked = bool(_daily_cap and _n_auto_today >= _daily_cap)
    # 2026-12-24 分品类单日上限（ETF / 股票分别计数，0=不限；与 auto_orders_config.json 同一份）
    try:
        from util.stock_filter import is_etf as _is_etf
    except Exception:  # noqa: BLE001
        _is_etf = lambda c: str(c)[-6:][:2] in ('51', '56', '58', '15', '16', '18')  # noqa: E731
    _sent_auto = [str(c).replace('.SH', '').replace('.SZ', '')
                  for c in (state.get('sent') or [])]
    _kind_sent = {
        'etf': sum(1 for c in _sent_auto if _is_etf(c)),
        'stock': sum(1 for c in _sent_auto if not _is_etf(c)),
    }
    _kind_cap = {'etf': configured_daily_max_by_kind('etf'),
                 'stock': configured_daily_max_by_kind('stock')}
    orders = []
    # 2026-12-23：账户级仓位额度（总仓位分层上限/单票20%/前2大55%/可用现金/持仓只数）
    # 下单前先读 QMT account.json + positions_export.json 计算额度，逐单累计扣减。
    _qst = None
    _qbrief = ""
    try:
        from live import position_quota as _PQ
        _qst = _PQ.quota_state()
        _qbrief = _qst.get("brief") or ""
        print('[auto_orders] 仓位额度: %s' % _qbrief)
    except Exception as _qe:  # noqa: BLE001
        _qst = None
        print('[auto_orders] 仓位额度模块不可用，按旧逻辑: %s' % str(_qe)[:100])
    # 2026-12-16：逐票过滤原因台账（0 单时也能说清「为什么没单」）
    _skip = []   # [(code, name, reason)]
    if _daily_blocked:
        _skip.append(('', '', '今日已达单日上限 %d 只（已自动下 %d 只）'
                      % (_daily_cap, _n_auto_today)))
    for row in ([] if _daily_blocked else rows):
        if len(row) < 5:
            _skip.append(('', '', '列数不足')); continue
        _mx = max(I_NAME, I_CODE, I_SRC, I_BOARD, I_PERIOD)
        if len(row) <= _mx:
            _skip.append(('', '', '列数不足')); continue
        name, code = row[I_NAME], row[I_CODE]
        src, board, period = row[I_SRC], row[I_BOARD], row[I_PERIOD]
        # 2026-12-11：PC 主表周期列可能是 short/mid/long，配置白名单是中文；
        # 不归一化会静默 0 单（今天下午 QMT 看不到策略信号的直接原因）。
        period = {'short': '短线', 'mid': '中线', 'long': '长线', 'fund': '基金'}.get(str(period).strip(), period)
        if period not in allowed_periods:
            _skip.append((str(code), str(name), '周期=%s 不在白名单 %s'
                          % (period, sorted(allowed_periods)))); continue
        if require_wbo and 'WBO' not in str(src):
            _skip.append((str(code), str(name), '来源=%s 非WBO' % src)); continue
        bare = str(code).replace('.SH','').replace('.SZ','')
        if bare in sent:
            _skip.append((str(code), str(name), '今日已下单（去重）')); continue
        kind = 'etf' if _is_etf(bare) else 'stock'
        kcap = _kind_cap.get(kind) or 0
        if kcap and _kind_sent[kind] >= kcap:
            _skip.append((str(code), str(name),
                          '今日%s下单已达上限 %d 只'
                          % ('ETF' if kind == 'etf' else '股票', kcap)))
            continue
        # 2026-12-22 四周期开关：只拦新开仓买单；开关未开的周期只模拟统计，不写 QMT。
        period_key = _PKEY.get(str(period).strip(), '')
        try:
            from live import live_trade_switch as _LTS
            _gate_ok, _gate_why = _LTS.should_live_period(period_key)
        except Exception as _ge:  # noqa: BLE001
            _gate_ok, _gate_why = False, '闸门异常:%s' % str(_ge)[:60]
        if not _gate_ok:
            _skip.append((str(code), str(name), '%s（仅模拟，不发QMT）' % _gate_why)); continue
        full = bare + ('.SH' if bare.startswith(('6','5','9')) else '.SZ')
        # QMT策略读 qmt_code + price(必须>0)；价格取候选低吸档首位或实时快照
        px = 0.0
        try:
            if len(row) > I_PRICE and row[I_PRICE]:
                px = float(str(row[I_PRICE]).split('/')[0])
        except Exception:
            pass
        if px <= 0:
            try:
                from qmt.qmt_snapshot import last_of, is_fresh
                px = float(last_of(full) or 0) if is_fresh() else 0
            except Exception:
                pass
        if px <= 0:
            print('[auto_orders] %s 无有效价，跳过' % full)
            continue
        # 2026-12-06：动态闸的风险预算必须真正落到股数上（否则只打印不算数）。
        # 2026-12-22：配置 qty=100 时固定一手（覆盖风险预算 sizing）。
        _cfg_qty = configured_order_qty()
        _price_lot = configured_lot_by_price(px)
        _qty = qty if qty else (_price_lot or _cfg_qty or qty_for(px))
        if risk_scale != 1.0:
            _qty = max(100, int((_qty * risk_scale) // 100) * 100)
        _new = {
            'id': 'AUTO|%s|%s' % (today, bare),
            'qmt_code': full, 'code': full, 'name': name, 'side': 'buy',
            'price': round(px, 2), 'order_type': 'limit',
            'qty': _qty,
            'period': period_key,
            'reason': '周期新开仓·%s·实盘' % str(period),
            'ts': time.strftime('%Y-%m-%d %H:%M:%S'), 'source': 'auto_orders',
            'tag': 'WBO_AUTO',
            'sim': False,   # 实盘账户：仅放行的周期新开仓买单，显式实盘
        }
        if _qst is not None:
            _ok, _rej, _qst = _PQ.check_buy([_new], st=_qst)
            if not _ok:
                _why = _rej[0][1] if _rej else '仓位额度不足'
                _skip.append((str(code), str(name), '仓位额度：%s' % _why))
                continue
        orders.append(_new)
        sent.add(bare)
        _kind_sent[kind] += 1
        if len(orders) >= max_orders: break
    # 2026-12-22 回撤控制（观察/CRASH 分档）：CRASH 时中线半仓 + 同锚点上限2只（其余周期不动）
    try:
        from live import drawdown_guard as _DG
        _dst = _DG.market_state_now()
        _orders2, _dg_acts = _DG.apply_open_policy(orders, _dst)
        if _dg_acts:
            orders = _orders2
            print('[auto_orders] CRASH降仓/限仓 state=%s acts=%s'
                  % (_dst, json.dumps(_dg_acts, ensure_ascii=False)))
    except Exception as _dge:  # noqa: BLE001
        print('[auto_orders] drawdown_guard 跳过: %s' % str(_dge)[:100])
    _ts = time.strftime('%Y-%m-%d %H:%M:%S')
    if not orders:
        # 2026-12-16：0 单也要留执行记录（时间 + 为什么没单）
        _append_exec_log({
            'ts': _ts, 'date': today, 'mode': 'dry' if dry else 'write',
            'submitted': 0, 'candidates': len(rows),
            'allowed_periods': sorted(allowed_periods),
            'sent_count': len(sent),
            'skipped': _skip[:50], 'skip_count': len(_skip),
            'reason': '无候选通过过滤', 'quota': _qbrief,
            'push_asof': str(push.get('asof') or ''),
        })
        print('[auto_orders] 本轮 0 单（候选 %d，通过 0）；已记执行台账 %s'
              % (len(rows), EXEC_LOG))
        for _c, _n, _r in _skip[:8]:
            print('   跳过 %s %s：%s' % (_c, _n, _r))
        return 0
    if dry:
        _append_exec_log({
            'ts': _ts, 'date': today, 'mode': 'dry', 'submitted': 0,
            'preview': len(orders), 'candidates': len(rows),
            'allowed_periods': sorted(allowed_periods),
            'sent_count': len(sent),
            'skipped': _skip[:50], 'skip_count': len(_skip),
            'reason': '预览（未写盘）', 'quota': _qbrief,
            'push_asof': str(push.get('asof') or ''),
        })
        print('[auto_orders] 预览 %d 笔（未写盘）' % len(orders))
        for o in orders:
            print('   %s %s %s %d @ %.2f' % (o['code'], o['name'], o['side'], o['qty'], o['price']))
        return orders if return_orders else len(orders)
    # 2026-11-26 P0修：必须用官方write_orders签发 live+token+心跳，
    # 否则QMT策略 meta.live 检查直接return，订单永远不执行。
    # live=True + 账号属性 sim_account=True = 模拟下单(sim=true)，不会真买。
    try:
        from qmt import qmt_inner_config as _QC 
        meta = {'source': 'auto_orders', 'sim': False, 'selection_live': True,
                'note': '四周期开关放行新开仓买单（实盘账户）'}
        n = _QC.write_orders(orders, meta=meta, live=True)
        print('[auto_orders] write_orders ->', n)
    except Exception as e:
        _log_early('write', 'write_orders失败：%s' % str(e)[:120], rows=len(rows))
        print('[auto_orders] write_orders失败: %s' % str(e)[:100])
        return 0
    state['sent'] = sorted(sent)
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    json.dump(state, open(STATE, 'w', encoding='utf-8'), ensure_ascii=False)
    # 2026-12-16：写盘成功也留执行记录（含具体时间 + 单子明细）
    _append_exec_log({
        'ts': _ts, 'date': today, 'mode': 'write', 'submitted': len(orders),
        'candidates': len(rows),
        'allowed_periods': sorted(allowed_periods),
        'sent_count': len(sent),
        'skipped': _skip[:50], 'skip_count': len(_skip),
        'reason': '已写入 orders.json（四周期开关放行·实盘）', 'quota': _qbrief,
        'selection_live': True,
        'push_asof': str(push.get('asof') or ''),
        'orders': [{'code': o.get('code'), 'name': o.get('name'),
                    'side': o.get('side'), 'qty': o.get('qty'),
                    'price': o.get('price'), 'id': o.get('id')} for o in orders],
    })
    print('[auto_orders] 写入 %d 笔实盘订单 -> orders.json（四周期开关放行）' % len(orders))
    for o in orders: print('  ', o['code'], o['name'], o['side'], o['qty'])
    # 2026-12-07：QMT 轮询 70~140s/轮、心跳/token TTL 只有 30s，
    # 一次性 write_orders 签发的 token 必然在下一轮读到前过期 → 整批 BLOCKED。
    # 只续签 meta/心跳，不放宽任何安全闸；默认 300s，8s 一次，订单消费即提前结束。
    try:
        _keep_sec = int(os.environ.get('AUTO_ORDERS_KEEPALIVE_SEC', '300') or 0)
        if _keep_sec > 0:
            from qmt import qmt_order_keepalive as _KA
            _KA.start_keepalive_bg(seconds=_keep_sec, interval=_KA.KEEPALIVE_INTERVAL,
                                   since_epoch=time.time())
            print('[auto_orders] 心跳续期后台线程已启动（%ds / 每 %ds）'
                  % (_keep_sec, _KA.KEEPALIVE_INTERVAL))
    except Exception as _ke:
        print('[auto_orders] 启动心跳续期失败: %s' % str(_ke)[:100])
    return len(orders)


if __name__ == '__main__':
    import argparse
    ap = argparse.ArgumentParser(description='候选自动写 QMT 模拟订单')
    ap.add_argument('--dry', action='store_true', help='只预览，不写盘')
    ap.add_argument('--purge-stale', action='store_true',
                    help='清掉上一交易日残留的未消费订单（盘前/日切用）')
    a = ap.parse_args()
    if a.purge_stale:
        print('purged', purge_stale_orders('manual'))
        raise SystemExit(0)
    n = generate(dry=a.dry)
    print('generated', n)
    # 独立脚本场景：后台线程会随进程退出而消失，这里等它跑完；
    # publish_candidates 常驻守护进程调用 generate() 时不会走这里。
    try:
        from qmt import qmt_order_keepalive as _KA
        if _KA.wait_keepalive() is not None:
            print('generated + keepalive done')
    except Exception:
        pass
