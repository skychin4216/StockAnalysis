# -*- coding: utf-8 -*-
"""持仓「年龄」闸门（2026-11-11）—— 防止 T+0 新仓被当成套牢盘。

用户口径：今天 PC 刚买入的票，统计 / 复盘 / 日报里不能立刻写「解套 / 摊薄 /
回本 / 补仓」，也不该把当日微亏计入解套类统计分母。

单一事实源：买入日期写在 data/holdings.json 每条的 `buy_date`
（格式 YYYY-MM-DD，由写入方 _sync_remote_picks / 持仓编辑同步补写）。
历史条目没有 buy_date 视为存量老仓（不误伤）。

用法：
    from screen.hold_age import unwind_eligible, hold_age_days, annotate
    ok, reason, age = unwind_eligible(h, pnl_pct)
"""
import datetime
import os

MIN_HOLD_DAYS = int(os.environ.get("UNWIND_MIN_HOLD_DAYS") or 3)
LOSS_GATE = float(os.environ.get("UNWIND_LOSS_GATE") or -3.0)
# 2026-12-16：holdings.json 实际写入的键是 **entered_date**（QMT 实盘持仓），
# 原来这份清单**不含它** → 买入日永远取不到 → age=None → 「新仓闸」整体失效
# （今天刚买的票照样出解套/摊薄建议）。补齐各端实际用到的键。
BUY_DATE_KEYS = ("buy_date", "buyDate", "entered_date", "entry_date",
                 "bought_at", "open_date", "first_buy_date", "since",
                 "asof", "date")


def _limit_pct(code, name=None):
    """该票一次涨停的幅度（%）：主板 10 / 双创 20 / 北交所 30 / ST 5。

    用于「一次涨停都解不了套才处理」判定（见 deep_loss_gate）。
    2026-12-17 复查修：ST 看**名称前缀**（ST/*ST）而非代码；原代码里
    `if c.startswith("68"): name="ST"` 是死代码且口径错（68 是科创板 20cm，
    不是 ST），只是恰好都返回 20.0 才没出错。
    """
    c = str(code or "")[-6:]
    if name and str(name).upper().lstrip("*").startswith("ST"):
        return 5.0
    if c.startswith(("30", "68")):
        return 20.0
    if c.startswith(("4", "8")):
        return 30.0
    return 10.0


def one_limit_unbind_pct(code, name=None):
    """「一次涨停后仍解不了套」所需的最小亏损幅度（%）。

    现价 P、成本 C；涨停后 P*(1+L) >= C 才解套 ⇒ 临界亏损 = 1 - 1/(1+L)。
    主板 L=10% → 9.09%；双创 L=20% → 16.67%；北交所 L=30% → 23.08%。
    """
    L = _limit_pct(code, name=name) / 100.0
    return (1.0 - 1.0 / (1.0 + L)) * 100.0


def deep_loss_gate(h, pnl_pct, code=None):
    """深套闸门：跌得「一次涨停都解不了套」才值得出解套方案。

    返回 (ok, reason)：
      · 亏损未达该票一次涨停的临界幅度 → False（浅套，一次涨停就能回本，不处理）；
      · 达临界 → True。
    """
    if pnl_pct is None:
        return True, ""
    try:
        p = float(pnl_pct)
    except (TypeError, ValueError):
        return True, ""
    if p >= 0:
        return False, "未套牢（盈亏 %+.2f%%）" % p
    c = code or (h.get("code") if isinstance(h, dict) else "") or ""
    nm = (h.get("name") if isinstance(h, dict) else None) or ""
    need = one_limit_unbind_pct(c, name=nm)
    loss = -p
    if loss < need:
        return False, "浮亏 %.2f%% < 一次涨停解套临界 %.2f%%（一次涨停可回本，暂不处理）" % (
            loss, need)
    return True, "浮亏 %.2f%% ≥ 一次涨停解套临界 %.2f%%" % (loss, need)


def buy_date_of(h):
    """取买入日期字符串；无则返回 ''。"""
    if not isinstance(h, dict):
        return ""
    for k in BUY_DATE_KEYS:
        v = h.get(k)
        if v is None:
            continue
        s = str(v).strip()
        if len(s) >= 10 and s[4] == "-" and s[7] == "-":
            return s[:10]
    return ""


def _trade_days_between(d1, d2):
    """两个日期之间的**交易日**数（不含 d1，含到 d2 为止）。失败返回 None。

    2026-12-16：trade_calendar 只有 is_trading_day/next_trading_day，没有区间计数，
    这里逐日累加（is_trading_day 走已缓存的日历文件，开销很小）。
    """
    try:
        from trade import trade_calendar as _tc
    except Exception:  # noqa: BLE001
        return None
    try:
        n = 0
        cur = d1
        while cur < d2:
            if _tc.is_trading_day(cur):
                n += 1
            cur += datetime.timedelta(days=1)
        return n
    except Exception:  # noqa: BLE001
        return None


def trade_days_held(h, today=None):
    """持有**交易日**数；买入日未知返回 None（按存量老仓处理）。

    2026-12-16：T+1 语义要的是「下一个交易日才能卖」，自然日会失真
    （周五买入、周一已可卖，自然日算 3 天、交易日只算 1 天）。
    交易日口径算不出时（无日历 / 买入日非法）回落自然日。
    """
    d = buy_date_of(h)
    if not d:
        return None
    try:
        b = datetime.date.fromisoformat(d)
    except ValueError:
        return None
    t = today or datetime.date.today()
    if isinstance(t, datetime.datetime):
        t = t.date()
    td = _trade_days_between(b, t)
    if td is not None:
        return max(0, int(td))
    return max(0, (t - b).days)


def is_new_position_today(h, today=None):
    """是否**当天买入**（T+0 新仓）→ 当天不得出做T/解套信号。

    判定优先级：
      ① 买入日 == 今天（entered_date / buy_date 等）；
      ② QMT 可用数量 < 总持仓（can_use < qty）→ 当日有买入、尚不可卖。
    """
    if not isinstance(h, dict):
        return False
    t = today or datetime.date.today()
    if isinstance(t, datetime.datetime):
        t = t.date()
    d = buy_date_of(h)
    if d:
        try:
            if datetime.date.fromisoformat(d) >= t:
                return True
        except ValueError:
            pass
    try:
        qty = float(h.get("qty") or h.get("quantity") or 0)
        can_use = h.get("can_use")
        if can_use is not None and qty > 0:
            if float(can_use) < qty:
                return True
    except (TypeError, ValueError):
        pass
    return False


def t_signal_eligible(h, today=None):
    """做T信号闸门（用户 2026-12-16 口径）：**持仓 T+1 才能有做T信号**。

    返回 (ok: bool, reason: str)：
      · 当天买入（T+0）→ False；
      · 买入日未知 → True（存量老仓，不误伤历史数据）。
    """
    if is_new_position_today(h, today=today):
        return False, "T+0 新仓（买入 %s），持仓需满 T+1 才有做T信号" % (
            buy_date_of(h) or "今日")
    td = trade_days_held(h, today=today)
    if td is not None and td < 1:
        return False, "T+%d 新仓，持仓需满 T+1 才有做T信号" % td
    return True, ("买入日缺失·按存量仓处理" if td is None
                  else "已持有 %d 个交易日" % td)


def hold_age_days(h, today=None):
    """持有自然日数；买入日未知返回 None（按存量老仓处理）。"""
    d = buy_date_of(h)
    if not d:
        return None
    try:
        b = datetime.date.fromisoformat(d)
    except ValueError:
        return None
    t = today or datetime.date.today()
    if isinstance(t, datetime.datetime):
        t = t.date()
    return max(0, (t - b).days)


def unwind_eligible(h, pnl_pct=None, today=None,
                    min_days=None, loss_gate=None, deep_gate=True):
    """是否允许输出「解套 / 摊薄 / 回本 / 补仓」类文案。

    返回 (ok: bool, reason: str, age: int|None)：
      · 新仓（age < min_days）→ False，不产出解套文案；
      · 浮亏未达 loss_gate（如 -0.5% 未到 -3%）→ False；
      · 买入日缺失 → True（存量老仓，不误伤历史数据）。

    2026-12-16 追加两道闸（用户口径）：
      ① **T+1**：当天买入的持仓不出解套信号（``min_days=1`` 时按交易日判定）；
      ② **深套闸**：跌得「一次涨停都解不了套」才处理（浅套一次涨停即可回本 → 不出方案）。
    """
    md = MIN_HOLD_DAYS if min_days is None else int(min_days)
    lg = LOSS_GATE if loss_gate is None else float(loss_gate)
    age = hold_age_days(h, today=today)
    td = trade_days_held(h, today=today)
    # ① T+1：当天买入 → 无论 min_days 多大都不出解套建议
    if is_new_position_today(h, today=today):
        return False, "T+0 新仓（买入 %s），持仓需满 T+1 才有解套信号" % (
            buy_date_of(h) or "今日"), age
    if td is not None and td < max(1, md):
        return False, "T+%d 新仓（买入 %s），未满 %d 日不出解套/摊薄建议" % (
            td, buy_date_of(h), md), age
    if age is not None and age < md:
        return False, "T+%d 新仓（买入 %s），未满 %d 日不出解套/摊薄建议" % (
            age, buy_date_of(h), md), age
    if pnl_pct is not None:
        try:
            p = float(pnl_pct)
        except (TypeError, ValueError):
            p = 0.0
        if p > lg:
            return False, "浮亏 %.2f%% 未达 %.1f%% 解套闸" % (p, lg), age
        # ② 深套闸：一次涨停都解不了套才处理
        if deep_gate:
            _ok, _why = deep_loss_gate(h, p, code=(h.get("code") if isinstance(h, dict) else ""))
            if not _ok:
                return False, _why, age
    return True, ("买入日缺失·按存量仓处理" if age is None
                  else "持有 %d 日·通过新仓闸门" % age), age


def annotate(h, pnl_pct=None, today=None):
    """给持仓 dict 追加机器可读字段，供统计产物 / APK 表格核对。"""
    ok, why, age = unwind_eligible(h, pnl_pct, today=today)
    gate = "eligible" if ok else (
        "new_position" if age is not None and age < MIN_HOLD_DAYS else "shallow_loss")
    return {
        "buy_date": buy_date_of(h),
        "held_days": age,
        "unwind_gate": gate,
        "excluded_reason": "" if ok else why,
    }


def filter_new(rows, pnl_key="pnl%", today=None):
    """统计 / 日报用：返回 (可解套列表, 被挡列表[含 excluded_reason])。"""
    ok_rows, excluded = [], []
    for h in rows or []:
        pnl = h.get(pnl_key) if isinstance(h, dict) else None
        ok, why, age = unwind_eligible(h, pnl, today=today)
        if ok:
            ok_rows.append(h)
        else:
            d = dict(h) if isinstance(h, dict) else {"raw": h}
            d.update(annotate(h, pnl, today=today))
            excluded.append(d)
    return ok_rows, excluded
