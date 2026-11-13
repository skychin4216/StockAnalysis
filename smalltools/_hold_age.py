# -*- coding: utf-8 -*-
"""持仓「年龄」闸门（2026-11-11）—— 防止 T+0 新仓被当成套牢盘。

用户口径：今天 PC 刚买入的票，统计 / 复盘 / 日报里不能立刻写「解套 / 摊薄 /
回本 / 补仓」，也不该把当日微亏计入解套类统计分母。

单一事实源：买入日期写在 data/_holdings.json 每条的 `buy_date`
（格式 YYYY-MM-DD，由写入方 _sync_remote_picks / 持仓编辑同步补写）。
历史条目没有 buy_date 视为存量老仓（不误伤）。

用法：
    from _hold_age import unwind_eligible, hold_age_days, annotate
    ok, reason, age = unwind_eligible(h, pnl_pct)
"""
import datetime
import os

MIN_HOLD_DAYS = int(os.environ.get("UNWIND_MIN_HOLD_DAYS") or 3)
LOSS_GATE = float(os.environ.get("UNWIND_LOSS_GATE") or -3.0)
BUY_DATE_KEYS = ("buy_date", "entry_date", "bought_at", "open_date",
                 "first_buy_date", "since", "asof", "date")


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
                    min_days=None, loss_gate=None):
    """是否允许输出「解套 / 摊薄 / 回本 / 补仓」类文案。

    返回 (ok: bool, reason: str, age: int|None)：
      · 新仓（age < min_days）→ False，不产出解套文案；
      · 浮亏未达 loss_gate（如 -0.5% 未到 -3%）→ False；
      · 买入日缺失 → True（存量老仓，不误伤历史数据）。
    """
    md = MIN_HOLD_DAYS if min_days is None else int(min_days)
    lg = LOSS_GATE if loss_gate is None else float(loss_gate)
    age = hold_age_days(h, today=today)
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
