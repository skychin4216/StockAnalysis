# -*- coding: utf-8 -*-
"""我的工作台 · 动作执行（灵魂在 smalltools）。
被 AutoQuant GUI 的 workbench_home_tab 调用。
动作对齐 APK QuantWorkbenchFragment：
  选股(select)  = 跑 短线+中线+长线+基金 四套选股（usecase_pipeline，与 APK runSelectionRefresh 同口径）
  持仓(holdings)= 跑完整持仓管理闭环 _holdings_mgmt.py --dry（监控消息 + 做T建议）
  做T(ttrade)   = 对全部持仓批量出次日交易范围计划 t_range.py --batch
  解套(unwind)  = 对全部持仓做仓位解套分析 _unwind.analyze（离线，kline_store，无需网络）
  回测(backtest) = 由 GUI 跳到「工作台回测」Tab（该 Tab 是完整回测 UI）
  同步(sync)    = 拉取 APK 云端持仓到本地 cloud_download
  刷新(refresh) = 同 选股（四套选股刷新）

用法：python smalltools/workbench/workbench_actions.py {refresh|sync|run <period>|holdings|ttrade|unwind}
"""
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import json
import subprocess
import argparse

# 2026-12-16：Windows 下不给 CREATE_NO_WINDOW 会给子进程开控制台窗口 →
# GUI 里表现为「黑色 cmd 框一闪即逝」。守护内所有派生进程统一隐藏窗口。
_NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) \
    if os.name == "nt" else 0

ROOT = ROOT
SMALL = os.path.join(ROOT, "smalltools")
USECASE_DIR = os.path.join(ROOT, "app", "src", "main", "assets", "usecases")
PERIOD_USECASE = {
    "short": "short_term_period",
    "mid": "mid_term_period",
    "long": "phase_long_oscillation",
    "fund": "etf_five_condition",
}


def _loader():
    """导入 usecase_pipeline 的执行入口（路径在 assets/usecases）。

    2026-10-25 修复：Python 引擎**没有** `UseCaseLoader`（只有 `UseCaseRunner`），
    旧实现 `from usecase_pipeline import UseCaseLoader` 必然抛 ImportError →
    GUI「刷新」永远返回「导入失败」、四套选股一条都没跑。改为返回 UseCaseRunner。
    """
    if USECASE_DIR not in sys.path:
        sys.path.insert(0, USECASE_DIR)
    try:
        from usecase_pipeline import UseCaseRunner  # 真实 Python 引擎
        return UseCaseRunner, None
    except Exception as e:  # noqa: BLE001
        return None, f"导入 usecase_pipeline 失败: {e}"


def _cache_and_asof():
    """读统一行情库 kline_store + 最新交易日（与 usecase_screen 同源）。"""
    if SMALL not in sys.path:
        sys.path.insert(0, SMALL)
    from kline.kline_store import load_store
    cache = load_store()
    if not cache:
        raise RuntimeError("行情库为空")
    dates = {s["date"] for e in cache.values() for s in e.get("snaps", [])}
    return cache, max(dates) if dates else None


def _seed_from_common(runner_cls, cache, asof):
    """先跑 common（市场公共研判 + 选股公共数据准备），返回 stageOutputs 播种字典。

    2026-10-25 修复：`*_period_usecase.xml` 的每一步都带
    `if="${n_market_direction}.direction == '...'"`，不播种就等于三步全跳过
    （返回 0 只却表面成功）——这正是「三大周期没执行」的根因。
    """
    try:
        r = runner_cls("common", cache=cache, asof=asof, period="short")
        res = r.run(with_stages=True)
        seed = {k: v for k, v in (res.get("stages") or {}).items() if v is not None}
        note = ("  common: 公共研判 OK，stageOutputs %d 个（%s）"
                % (len(seed), "、".join(sorted(seed)[:8])))
        if not seed:
            note += "  ⚠️ 空 → 三周期 if 门控会全部跳过"
        return seed, note
    except Exception as e:  # noqa: BLE001
        return None, f"  common: 失败 {e}（三周期将全部跳过）"


def refresh_selection():
    runner_cls, err = _loader()
    if err:
        return False, err
    try:
        cache, asof = _cache_and_asof()
    except Exception as e:  # noqa: BLE001
        return False, f"读取行情库失败: {e}"
    msgs = [f"  行情库 {len(cache)} 只 · asof={asof}"]
    seed, note = _seed_from_common(runner_cls, cache, asof)
    msgs.append(note)
    for period, uc in PERIOD_USECASE.items():
        p = "mid" if period == "fund" else period
        try:
            r = runner_cls(uc, cache=cache, asof=asof, period=p,
                           seed_stage_outputs=seed)
            res = r.run(with_stages=True)
            orders = res.get("orders") or []
            msgs.append("  %s(%s): 订单 %d 只, notes %d"
                        % (period, uc, len(orders), len(res.get("notes") or [])))
            for o in orders[:8]:
                msgs.append("      · %s %s 分%s"
                            % (o.get("secid") or o.get("code"),
                               o.get("name") or "", o.get("score", "")))
        except Exception as e:  # noqa: BLE001
            msgs.append(f"  {period}({uc}): 失败 {e}")
    return True, "\n".join(msgs)


def sync_holdings():
    try:
        if SMALL not in sys.path:
            sys.path.insert(0, SMALL)
        from cloud.cloud_download import sync_holdings_if_changed
        note = sync_holdings_if_changed()
        return True, str(note)
    except Exception as e:  # noqa: BLE001
        return False, f"同步失败: {e}"


def action_holdings():
    return _run_smalltool("holding/holdings_mgmt.py", ["--dry"], "持仓管理闭环")


def action_ttrade():
    return _run_smalltool("t/t_range.py", ["--batch"], "做T次日计划")


def action_unwind():
    """离线解套分析（kline_store，无需网络）。持仓文件支持 list 或 dict 两种格式。"""
    try:
        if SMALL not in sys.path:
            sys.path.insert(0, SMALL)
        from unwind.unwind import unwind as _unwind # noqa: E402
        hpath = os.path.join(ROOT, "data", "holdings.json")
        if not os.path.exists(hpath):
            return False, "未找到 data/holdings.json（无持仓数据）"
        raw = json.load(open(hpath, encoding="utf-8"))
        holdings = raw if isinstance(raw, list) else list(raw.values())
        lines = []
        for h in holdings:
            code = h.get("code") or h.get("stock_code") or h.get("stockCode")
            cost = h.get("avg") or h.get("avg_buy_price") or h.get("avgBuyPrice")
            qty = h.get("qty") or h.get("quantity") or h.get("share")
            if not code or cost is None or qty is None:
                continue
            r = _unwind.analyze(str(code), float(cost), float(qty))
            if not r:
                lines.append(f"  {code}: 无数据")
                continue
            lines.append(f"  {code}: {json.dumps(r, ensure_ascii=False)}")
        return True, "\n".join(lines) if lines else "无持仓或数据不足"
    except Exception as e:  # noqa: BLE001
        return False, f"解套分析失败: {e}"


def _run_smalltool(script, args, label):
    try:
        if SMALL not in sys.path:
            sys.path.insert(0, SMALL)
        proc = subprocess.run(
            [sys.executable, os.path.join(SMALL, script), *args],
            creationflags=_NOWIN, capture_output=True, text=True, cwd=ROOT, timeout=900)
        out = (proc.stdout or "").strip()
        if proc.stderr and proc.stderr.strip():
            out += "\n[stderr]\n" + proc.stderr.strip()
        ok = proc.returncode == 0
        return ok, f"[{label}] rc={proc.returncode}\n" + (out[:4000] if out else "(无输出)")
    except subprocess.TimeoutExpired:
        return False, f"[{label}] 超时(>900s)"
    except Exception as e:  # noqa: BLE001
        return False, f"[{label}] 失败: {e}"


def run_period(period):
    uc = PERIOD_USECASE.get(period)
    if not uc:
        return False, f"未知周期: {period}"
    runner_cls, err = _loader()
    if err:
        return False, err
    try:
        cache, asof = _cache_and_asof()
    except Exception as e:  # noqa: BLE001
        return False, f"读取行情库失败: {e}"
    seed, note = _seed_from_common(runner_cls, cache, asof)
    p = "mid" if period == "fund" else period
    try:
        r = runner_cls(uc, cache=cache, asof=asof, period=p, seed_stage_outputs=seed)
        res = r.run(with_stages=True)
        orders = res.get("orders") or []
        lines = [note, "  %s(%s): 订单 %d 只, notes %d"
                 % (period, uc, len(orders), len(res.get("notes") or []))]
        for o in orders[:10]:
            lines.append("      · %s %s 分%s"
                         % (o.get("secid") or o.get("code"), o.get("name") or "",
                            o.get("score", "")))
        return True, "\n".join(lines)
    except Exception as e:  # noqa: BLE001
        return False, f"{period}({uc}): 失败 {e}"


def run_action(key, period=None):
    """统一调度：返回 (ok, text)。"""
    if key == "select":
        return True, "请在「选股周期」面板选择并运行"
    if key == "backtest":
        return True, "请切换到「工作台回测」Tab"
    if key == "refresh":
        return refresh_selection()
    if key == "sync":
        return sync_holdings()
    if key == "holdings":
        return action_holdings()
    if key == "ttrade":
        return action_ttrade()
    if key == "unwind":
        return action_unwind()
    return False, f"未知动作: {key}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", nargs="?", default="refresh",
                   choices=["refresh", "sync", "run", "holdings", "ttrade", "unwind"])
    ap.add_argument("period", nargs="?", default=None)
    a = ap.parse_args()
    if a.cmd == "refresh":
        ok, msg = refresh_selection()
    elif a.cmd == "sync":
        ok, msg = sync_holdings()
    elif a.cmd == "run" and a.period:
        ok, msg = run_period(a.period)
    elif a.cmd == "holdings":
        ok, msg = action_holdings()
    elif a.cmd == "ttrade":
        ok, msg = action_ttrade()
    elif a.cmd == "unwind":
        ok, msg = action_unwind()
    else:
        ok, msg = False, "用法: refresh|sync|run <period>|holdings|ttrade|unwind"
    print(("OK\n" if ok else "WARN/ERR\n") + msg)


if __name__ == "__main__":
    main()
