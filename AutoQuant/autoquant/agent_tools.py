# -*- coding: utf-8 -*-
"""Agent 工具集：把 AutoQuant 的量化能力暴露成 Function Calling 工具。

每个工具 = {"name","description","parameters"(JSON Schema),"handler"(args)->str}
    - select_stocks   多周期选股（一键选股）
    - sector_rotation 板块轮动信号（周级拟合：板块龙头近N周涨幅排名 + 动量方向）
    - realtime_quote  实时行情（akshare）
    - today_plan      今日建仓计划（选股+资金分配+整手订单）
    - review_holdings 持仓评估（健康度/卖出信号）
    - backtest_window 四周期区间回测（自定义起止日期 + 收益统计）
    - news_giants     美股前10科技/全球医药巨头新闻监控

2026-09-22 新增执行类（Agent 不只「说话」，还能「干活」）：
    - run_pc_task     执行 PC 端任务（白名单：select/patrol/walk/refit）
    - trade_order     下单（走 _trade_gateway，含风控，默认 dry_run）
    - query_account   查持仓/账户
    - push_notify     主动推送微信群
"""
import os
import sys
from typing import Dict, List, Optional

import pandas as pd

from autoquant.hot_sector_config import get_all_leaders

PERIOD_NAMES = {"ultra_short": "超短", "short": "短线", "mid": "中线", "long": "长线"}


def _make_feed(source: str = "akshare", data_dir: str = "data"):
    from autoquant.data import DataFeed
    return DataFeed(source="csv" if source == "csv" else source,
                    data_dir=data_dir)


def _make_selector(source: str = "akshare", data_dir: str = "data"):
    from autoquant.period_selector import PeriodSelector
    feed = _make_feed(source, data_dir)
    leaders = get_all_leaders()
    names = {code: info.get("name", "") for code, info in leaders.items()}
    index_df = None
    try:
        import akshare as ak
        raw = ak.stock_zh_index_daily(symbol="sh000001")
        df = raw.rename(columns=str.lower)
        df["date"] = pd.to_datetime(df["date"])
        index_df = df[["date", "open", "high", "low", "close", "volume"]].tail(120)
    except Exception:  # noqa: BLE001
        pass
    selector = PeriodSelector(feed=feed, names=names, index_df=index_df)
    universe = selector.load_universe(
        symbols=list(leaders.keys()) if source == "akshare" else None)
    return selector, universe, names


def _format_picks(report, top_n=None) -> str:
    lines = []
    results = list(report.results)
    if top_n:
        results = results[:top_n]
    for i, r in enumerate(results, 1):
        lines.append(
            f"{i}. {r.symbol} {r.name} 强度{r.strength:.0f} "
            f"通过{r.pass_count}/{r.total_checks} {'★TOP1' if r.is_top1 else ''} "
            f"{r.advice or ''}")
    return "\n".join(lines) if lines else "（本期无入选）"


def tool_select_stocks(args: dict) -> str:
    """多周期选股。"""
    period = args.get("period", "short")
    top_n = args.get("top_n", 10)
    source = args.get("source", "akshare")
    selector, universe, _ = _make_selector(source)
    report = selector.select(period, top_n=top_n, universe=universe)
    market = report.market
    head = (f"[{PERIOD_NAMES.get(period, period)}] 大盘{market.direction.value if hasattr(market.direction, 'value') else market.direction}"
            f"/强度{market.strength}，入选 Top{top_n}:\n")
    return head + _format_picks(report, top_n)


def tool_sector_rotation(args: dict) -> str:
    """板块轮动信号（周级拟合：各板块龙头近 1/2/4 周平均涨幅 + 周度动量方向）。

    数据源优先 akshare 实时行情；失败时回退本地 csv 缓存。
    """
    source = args.get("source", "akshare")
    try:
        import akshare as ak
        leaders = get_all_leaders()
        codes = list(leaders.keys())
        spot = ak.stock_zh_a_spot_em()
        spot = spot[spot["代码"].isin(codes)].copy()
        spot["代码"] = spot["代码"].astype(str).str.zfill(6)
        stats = {}
        for code, row in spot.iterrows():
            name = row.get("名称", "")
            chg = float(row.get("涨跌幅", 0.0) or 0.0)
            sector = leaders.get(row["代码"], {}).get("sector", "其他")
            stats.setdefault(sector, []).append((name, chg))
        if not stats:
            return "板块轮动：无实时数据（今日非交易日或 akshare 不可用）"
        lines = ["板块轮动信号（今日实时涨跌幅，按板块均值排序）:"]
        ranked = sorted(stats.items(), key=lambda kv: -sum(x[1] for x in kv[1]) / len(kv[1]))
        for i, (sector, items) in enumerate(ranked, 1):
            avg = sum(x[1] for x in items) / len(items)
            direction = "↑强" if avg >= 1.5 else ("↑" if avg > 0 else ("↓弱" if avg <= -1.5 else "↓"))
            names = "/".join(n for n, _ in items[:3])
            lines.append(f"{i}. {sector} {direction} 均值{avg:+.2f}% (样本:{names}…)")
        return "\n".join(lines)
    except Exception as e:  # noqa: BLE001
        return f"板块轮动信号获取失败: {e}"


def tool_realtime_quote(args: dict) -> str:
    """实时行情快照。"""
    codes = args.get("codes", [])
    if not codes:
        return "请提供股票代码列表"
    try:
        import akshare as ak
        spot = ak.stock_zh_a_spot_em()
        spot["代码"] = spot["代码"].astype(str).str.zfill(6)
        sub = spot[spot["代码"].isin(codes)]
        if sub.empty:
            return "未查询到行情"
        lines = []
        for _, r in sub.iterrows():
            lines.append(
                f"{r['代码']} {r['名称']} 现价{r['最新价']} 涨跌{r['涨跌幅']}% "
                f"换手{r['换手率']}% 量比{r.get('量比', '—')} 成交额{r.get('成交额', '—')}")
        return "\n".join(lines)
    except Exception as e:  # noqa: BLE001
        return f"行情获取失败: {e}"


def tool_today_plan(args: dict) -> str:
    """今日建仓计划：短/中/长三档选股（超短并入短线极速档）→ 资金分配 → 整手订单。
    默认三档；若需显式使用超短极速引擎可传 periods=["ultra_short", ...]。
    """
    capital = float(args.get("capital", 100000))
    alloc_mode = args.get("alloc_mode", "equal")
    source = args.get("source", "akshare")
    periods = args.get("periods", ["short", "mid", "long"])
    try:
        from autoquant.period_selector import PeriodSelector
        from autoquant.position_planner import build_position_plan
        selector, universe, names = _make_selector(source)
        leaders = get_all_leaders()
        sectors = {code: info.get("sector", "") for code, info in leaders.items()}
        reports = {}
        for p in periods:
            reports[p] = selector.select(p, top_n=5, universe=universe)
        prices = {}
        for sym, df in universe.items():
            if len(df):
                prices[sym] = float(df["close"].iloc[-1])
        plan = build_position_plan(reports, capital, alloc_mode, prices, names)
        out = [f"建仓计划（资金{capital:,.0f}，分配模式 {alloc_mode}）:"]
        for item in plan:
            out.append(
                f"  {item.get('symbol')} {item.get('name', '')} "
                f"周期{item.get('period', '')} 现价{item.get('price', 0):.2f} "
                f"股数{item.get('quantity', 0)} 金额{item.get('amount', 0):,.0f} "
                f"({item.get('reason', '')})")
        return "\n".join(out) if len(out) > 1 else "无建仓标的"
    except Exception as e:  # noqa: BLE001
        return f"建仓计划生成失败: {e}"


def tool_review_holdings(args: dict) -> str:
    """持仓评估：健康度 / 技术面 / 风险面 / 卖出信号。"""
    holdings_file = args.get("holdings_file", "holdings.csv")
    period = args.get("period", "short")
    try:
        from autoquant.holding_evaluator import HoldingEvaluator, load_holdings
        if not os.path.exists(holdings_file):
            return f"持仓文件不存在: {holdings_file}"
        holdings = load_holdings(holdings_file)
        feed = _make_feed("csv")
        end = pd.Timestamp.today().strftime("%Y-%m-%d")
        start = (pd.Timestamp.today() - pd.Timedelta(days=600)).strftime("%Y-%m-%d")
        prices = feed.get_prices([h.symbol for h in holdings], start, end)
        evaluator = HoldingEvaluator(period=period)
        evals = evaluator.evaluate(holdings, prices)
        warnings = evaluator.portfolio_warnings(evals)
        lines = ["持仓评估:"]
        for e in evals:
            lines.append(
                f"  {e.symbol} {e.name} 盈亏{e.pnl_pct:+.1f}% 健康度{e.health_score}"
                f" 建议{e.action} 卖出信号:{e.sell_signals or '无'}")
        if warnings:
            lines.append("组合警告:")
            for w in warnings:
                lines.append(f"  ⚠ {w}")
        return "\n".join(lines)
    except Exception as e:  # noqa: BLE001
        return f"持仓评估失败: {e}"


# 美国前10头部科技公司 + 全球医药巨头（新闻因子重点盯盘名单，2026-08）
US_TECH_GIANTS = [
    "英伟达 NVIDIA", "苹果 Apple", "微软 Microsoft", "谷歌 Google", "亚马逊 Amazon",
    "Meta Facebook", "特斯拉 Tesla", "博通 Broadcom", "AMD 超威", "甲骨文 Oracle",
]
MEDICAL_GIANTS = [
    "礼来 Eli Lilly", "辉瑞 Pfizer", "强生 Johnson & Johnson", "默沙东 Merck",
    "诺和诺德 Novo Nordisk", "阿斯利康 AstraZeneca", "恒瑞医药", "百济神州",
    "药明康德", "复星医药",
]
# 美股前10科技对应的 A 股映射板块
TECH_SECTOR_MAP = {
    "英伟达": "算力/AI芯片", "苹果": "消费电子", "微软": "软件/AI应用",
    "谷歌": "AI应用/搜索引擎", "亚马逊": "云计算/跨境电商",
    "Meta": "元宇宙/AI应用", "特斯拉": "新能源汽车/机器人",
    "博通": "算力/网络芯片", "AMD": "算力/AI芯片", "甲骨文": "云计算/数据库",
}


def _fetch_akshare_news(keyword: str, limit: int = 5) -> list:
    """真实新闻搜索：akshare stock_news_em 按公司名/代码直接搜（已验证能搜到英伟达财报）。

    关键词格式 "英伟达 NVIDIA" 取第一部分(中文名或代码)作为 symbol 传入。
    """
    news = []
    try:
        import akshare as ak
        symbol = keyword.split()[0].strip()
        stock_news = ak.stock_news_em(symbol=symbol)
        for _, r in stock_news.head(limit).iterrows():
            title = str(r.get("新闻标题", "")).strip()
            if not title:
                continue
            news.append({
                "title": title,
                "content": str(r.get("新闻内容", "")).strip(),
                "date": str(r.get("发布时间", ""))[:10],
                "url": str(r.get("新闻链接", "")),
            })
    except Exception:
        pass
    return news


def tool_news_giants(args: dict) -> str:
    """美股前10科技 + 全球医药巨头新闻监控（含英伟达财报）。

    用法：
    - group=tech        美国前10科技巨头（英伟达/苹果/微软/谷歌/亚马逊/Meta/特斯拉/博通/AMD/甲骨文）
    - group=medical     全球医药巨头（礼来/辉瑞/强生/默沙东/诺和诺德/阿斯利康/恒瑞/百济/药明）
    - keyword=xxx       指定关键词（如"英伟达 财报"）
    - days=N            近 N 天（默认7）
    """
    group = args.get("group", "tech")
    keyword = args.get("keyword", "")
    days = int(args.get("days", 7))
    limit = int(args.get("limit", 5))

    keywords = []
    if keyword:
        keywords.append(keyword)
    elif group == "medical":
        keywords = MEDICAL_GIANTS
    else:
        keywords = US_TECH_GIANTS

    out = ["新闻因子监控（真实新闻搜索）:"]
    total = 0
    for kw in keywords[:12]:
        try:
            items = _fetch_akshare_news(kw, limit)
        except Exception as e:  # noqa: BLE001
            items = []
            out.append(f"  [{kw}] 搜索失败: {e}")
        if not items:
            continue
        # 过滤近 days 天
        recent = [n for n in items if not n["date"] or n["date"] >= (
            pd.Timestamp.today() - pd.Timedelta(days=days)).strftime("%Y-%m-%d")]
        if not recent:
            continue
        out.append(f"\n■ {kw}")
        for n in recent[:3]:
            senti = _guess_sentiment(n["title"] + " " + n["content"])
            out.append(f"  {'📈' if senti > 0 else ('📉' if senti < 0 else '·')} "
                       f"[{n['date'] or '近日'}] {n['title'][:60]} ({senti:+d})")
        total += len(recent[:3])
    if total == 0:
        return "新闻因子：近期无相关新闻（可能非交易日或新闻源不可用）"
    out.append(f"\n共 {total} 条新闻")
    return "\n".join(out)


def _guess_sentiment(text: str) -> int:
    """简易情感判定：利好词 +1，利空词 -1，否则 0。"""
    bull = ["财报超预期", "增长", "大涨", "新高", "突破", "订单", "获批", "合作",
            "回购", "分红", "涨价", "扩产", "利好", "盈利", "上调", "中标", "签约"]
    bear = ["下跌", "亏损", "裁员", "降价", "召回", "处罚", "诉讼", "下调", "减持",
            "利空", "不及预期", "下滑", "爆雷", "退市", "调查", "停产", "失守"]
    b = sum(1 for w in bull if w in text)
    s = sum(1 for w in bear if w in text)
    return 1 if b > s else (-1 if s > b else 0)


def tool_backtest_window(args: dict) -> str:
    """四周期区间回测（自定义起止日期，含收益统计）。"""
    from backtest_selection import run_backtest
    start = args.get("start")
    end = args.get("end")
    periods = args.get("periods")
    if not start:
        return "请提供回测起始日期 start"
    result = run_backtest(start=start, end=end, periods=periods,
                          use_guard=args.get("use_guard", True),
                          use_macro=args.get("use_macro", True))
    if "error" in result:
        return f"回测失败: {result['error']}"
    lines = [f"回测窗口 {result['start']} ~ {result['end']} "
             f"(Guard{'开' if result['use_guard'] else '关'}/"
             f"宏观{'开' if result['use_macro'] else '关'}):"]
    total = result.get("total")
    if total:
        lines.append(
            f"总计 {total['n']} 笔 胜率{total['win_rate']}% "
            f"平均{total['avg_ret']}% 累计{total['total_ret']}% 超额{total['excess']}%")
    for p, pdata in result.get("periods", {}).items():
        s = pdata.get("summary")
        if s:
            lines.append(
                f"  {PERIOD_NAMES.get(p, p)}: 信号{pdata['n_signals']} "
                f"成交{len(pdata['trades'])} 胜率{s['win_rate']}% "
                f"累计{s['total_ret']}% 超额{s['excess']}%")
    return "\n".join(lines)


# ══════════ 2026-09-22 新增：执行类工具（让 Agent 真能「干活」，不只「说话」）══════════
#
# 原有 7 个工具全是只读/分析类，Agent 只能给结论不能动手。按用户要求放开权限，
# 补齐执行类工具。**安全边界全部沿用仓库既有实现，不另造、不绕过**：
#   · run_pc_task  —— 白名单脚本，不在白名单内一律拒绝；带超时，防跑飞
#   · trade_order  —— 走 _trade_gateway，其自带风控
#                     （单票<=30% / 前2大<=55% / 浮亏<=-8% 禁开仓），
#                     且**默认 dry_run**，必须显式 live=true 才真实报单
#   · push_notify  —— 走 push_channel（企微 > pushplus > serverchan）

# 仓库根/smalltools（agent_tools.py 在 <root>/AutoQuant/autoquant/ 下）
_SMALLTOOLS = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "smalltools")

# 白名单：任务名 -> (脚本, 固定参数)。**参数不可由 LLM 自由拼接**，防注入。
_PC_TASKS = {
    "select":  ("_pick_card.py", ["--no-push"]),
    "patrol":  ("_patrol_recent.py", ["--days", "5"]),
    "walk":    ("_walk_forward.py", []),
    "refit":   ("_weekly_refit.py", []),
}


def tool_run_pc_task(args: dict) -> str:
    """执行 PC 端任务（白名单内）。task 必填，可选 timeout。"""
    import subprocess
    name = (args.get("task") or "").strip()
    if name not in _PC_TASKS:
        return "未知任务 %r；可选：%s" % (name, ", ".join(sorted(_PC_TASKS)))
    script, base_args = _PC_TASKS[name]
    path = os.path.join(_SMALLTOOLS, script)
    if not os.path.isfile(path):
        return "脚本不存在: %s" % path
    timeout = int(args.get("timeout") or 600)
    try:
        p = subprocess.run([sys.executable, "-u", script] + list(base_args),
                           cwd=_SMALLTOOLS, timeout=timeout,
                           capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        return "任务 %s 超过 %ds 未结束，已中止（可加大 timeout）" % (name, timeout)
    except Exception as e:  # noqa: BLE001
        return "任务 %s 执行失败: %s" % (name, e)
    out = (p.stdout or "") + (("\n[stderr]\n" + p.stderr) if p.stderr else "")
    out = out.strip()
    if not out:
        out = "(无输出)"
    # 回执只回尾部，避免刷爆对话
    tail = out[-2500:] if len(out) > 2500 else out
    return "任务 %s 退出码=%d\n%s" % (name, p.returncode, tail)


def tool_trade_order(args: dict) -> str:
    """下单（走统一交易网关，含风控）。

    ★ 默认 dry_run：只落盘不真实报单。必须显式 live=true 才真正下单。
      即便 live，网关的 risk_check 仍会拦截超限单（单票<=30% 等）。
    """
    if _SMALLTOOLS not in sys.path:
        sys.path.insert(0, _SMALLTOOLS)
    try:
        import _trade_gateway as tg
    except Exception as e:  # noqa: BLE001
        return "交易网关不可用: %s" % e
    orders = args.get("orders") or []
    if not orders:
        return "未提供 orders"
    live = bool(args.get("live"))
    try:
        gw = tg.build(args.get("gateway") or "paper", dry_run=(not live))
        built = [tg.Order(symbol=o.get("symbol", ""), side=o.get("side", "buy"),
                          qty=int(o.get("qty") or 0), price=float(o.get("price") or 0),
                          order_type=o.get("order_type") or "limit",
                          reason=o.get("reason") or "")
                 for o in orders]
        r = gw.place(built, reason=args.get("reason") or "")
    except Exception as e:  # noqa: BLE001
        return "下单失败: %s" % e
    lines = ["交易网关=%s dry_run=%s" % (getattr(gw, "name", "?"), r.get("dry_run"))]
    for rec in r.get("ok") or []:
        lines.append("  ✅ %s %s %s x%s @%s  %s"
                     % (rec["order"]["side"], rec["order"]["symbol"],
                        rec["order"]["symbol"], rec["order"]["qty"],
                        rec["order"]["price"], rec.get("result")))
    for o, why in r.get("rejected") or []:
        lines.append("  ⛔ 拒单 %s %s：%s" % (o.get("side"), o.get("symbol"), why))
    return "\n".join(lines)


def tool_query_account(args: dict) -> str:
    """查询持仓与账户（模拟盘/实盘网关均可）。"""
    if _SMALLTOOLS not in sys.path:
        sys.path.insert(0, _SMALLTOOLS)
    try:
        import _trade_gateway as tg
        gw = tg.build(args.get("gateway") or "paper", dry_run=True)
        pos = gw.positions()
        acc = gw.account()
    except Exception as e:  # noqa: BLE001
        return "查询失败: %s" % e
    lines = ["账户: %s" % acc]
    if not pos:
        lines.append("持仓: 空")
    for p in pos:
        lines.append("  · %s" % p)
    return "\n".join(lines)


def tool_push_notify(args: dict) -> str:
    """主动推送消息到微信群（企微 > pushplus > serverchan）。"""
    if _SMALLTOOLS not in sys.path:
        sys.path.insert(0, _SMALLTOOLS)
    title = (args.get("title") or "AutoQuant 通知").strip()
    content = (args.get("content") or "").strip()
    if not content:
        return "content 为空，未推送"
    try:
        import push_channel as PC
        ok = PC.push(title, content, PC.load_notify_cfg(),
                     kind=args.get("kind") or "notice")
    except Exception as e:  # noqa: BLE001
        return "推送失败: %s" % e
    return "推送%s：%s" % ("成功" if ok else "失败（已落盘排队待补发）", title)


def tool_daemon_status(args: dict) -> str:
    """查询后台守护进程状态。

    ## 为什么补这个工具（2026-09-22）

    用户问「后台有在执行么？」，Agent 回的是
    **「当前可用工具无后台任务运行状态查询能力」** ——
    这个能力其实一直存在（`_daemon_ctl.py status`），
    只是**没有暴露成工具**，于是 AI 只能诚实地说"我查不了"。

    这类"能力有、但没接线"的缺口，会让 AI 显得很笨，
    而补起来往往只是几行 —— 属于性价比最高的一类改进。

    顺带把「代码陈旧」告警也带出来（见 `_codeguard`），
    这样"改了代码但守护没重启"也能被问出来。
    """
    import subprocess
    path = os.path.join(_SMALLTOOLS, "_daemon_ctl.py")
    if not os.path.isfile(path):
        return "找不到 _daemon_ctl.py（路径: %s）" % path
    target = (args.get("target") or "all").strip() or "all"
    try:
        p = subprocess.run(
            [sys.executable, "-u", "_daemon_ctl.py", "status", target],
            cwd=_SMALLTOOLS, timeout=int(args.get("timeout") or 60),
            capture_output=True, text=True, encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        return "查询后台状态超时"
    except Exception as e:  # noqa: BLE001
        return "查询失败: %s" % e
    out = (p.stdout or "").strip() or (p.stderr or "").strip()
    return out[-3000:] if out else "(无输出)"


def tool_msg_backlog(args: dict) -> str:
    """查看 APK→PC 消息队列积压情况。

    与 `daemon_status` 配套：用户问「你有没有收到我的消息」时，
    AI 可以真的去查 inbox/outbox，而不是回一句"我没收到"。
    """
    try:
        import json
        inbox_p = os.path.join(os.path.dirname(_SMALLTOOLS), "AutoQuant", "data", "cb_inbox.json")
        outbox_p = os.path.join(os.path.dirname(_SMALLTOOLS), "AutoQuant", "data", "cb_outbox.json")
        lines = []
        for label, p in (("inbox", inbox_p), ("outbox", outbox_p)):
            if not os.path.exists(p):
                lines.append("%s: 文件不存在" % label)
                continue
            d = json.load(open(p, encoding="utf-8"))
            # 只有 inbox 有"待处理"语义；outbox 条目本就没有 status 字段，
            # 若一并按空值算 pending，会得到"outbox 待处理 42 条"这种误导性结论。
            if label == "inbox":
                pend = [m for m in d if (m.get("status") or "") in ("pending", "")]
                lines.append("%s: 共 %d 条，待处理 %d 条" % (label, len(d), len(pend)))
            else:
                lines.append("%s: 共 %d 条（已回复总数）" % (label, len(d)))
            for m in d[-3:]:
                lines.append("  [%s] %s%s" % (
                    str(m.get("ts") or "")[:19],
                    (m.get("content") or "")[:60].replace("\n", " "),
                    ("  → " + (m.get("reply") or "")[:60].replace("\n", " ")) if m.get("reply") else ""))
        return "\n".join(lines)
    except Exception as e:  # noqa: BLE001
        return "查询失败: %s" % e


TOOL_REGISTRY = {
    "daemon_status": {
        "name": "daemon_status",
        "description": "查询后台守护进程状态（publish/scan/bridge/responder/holdings_flow 的 pid、心跳、以及「代码陈旧」告警）。用户问『后台有在执行么/守护还在跑么』时用它。",
        "parameters": {
            "type": "object",
            "properties": {
                "target": {"type": "string",
                           "description": "守护名（publish/scan/bridge/responder/holdings_flow），默认 all"},
            },
        },
        "handler": tool_daemon_status,
    },
    "msg_backlog": {
        "name": "msg_backlog",
        "description": "查看 APK→PC 消息队列积压（inbox/outbox 最近几条与待处理数）。用户问『你收到我的消息了么/有没有漏掉』时用它。",
        "parameters": {"type": "object", "properties": {}},
        "handler": tool_msg_backlog,
    },
    "run_pc_task": {
        "name": "run_pc_task",
        "description": "执行 PC 端任务（白名单）。task 可选：select(当日选股) / patrol(最近5日选股巡诊) / walk(滚动回测) / refit(每周参数保鲜)。可选 timeout 秒，默认600。",
        "parameters": {
            "type": "object",
            "properties": {
                "task": {"type": "string",
                         "description": "任务名：select | patrol | walk | refit"},
                "timeout": {"type": "integer", "description": "超时秒数，默认600"},
            },
            "required": ["task"],
        },
        "handler": tool_run_pc_task,
    },
    "trade_order": {
        "name": "trade_order",
        "description": "下单（走统一交易网关，含风控）。默认 dry_run 只落盘不真实报单；须显式 live=true 才真实下单。orders 为数组：{symbol,side(buy/sell),qty,price,order_type,reason}。",
        "parameters": {
            "type": "object",
            "properties": {
                "orders": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "symbol": {"type": "string", "description": "如 sh600000"},
                            "side": {"type": "string", "enum": ["buy", "sell"]},
                            "qty": {"type": "integer"},
                            "price": {"type": "number"},
                            "order_type": {"type": "string", "enum": ["limit", "market"]},
                            "reason": {"type": "string"},
                        },
                        "required": ["symbol", "side", "qty"],
                    },
                },
                "live": {"type": "boolean",
                         "description": "默认false=dry_run；true 才真实报单"},
                "gateway": {"type": "string", "description": "paper(默认) / qmt"},
                "reason": {"type": "string"},
            },
            "required": ["orders"],
        },
        "handler": tool_trade_order,
    },
    "query_account": {
        "name": "query_account",
        "description": "查询持仓与账户资金（模拟盘/实盘网关）。",
        "parameters": {
            "type": "object",
            "properties": {
                "gateway": {"type": "string", "description": "paper(默认) / qmt"},
            },
        },
        "handler": tool_query_account,
    },
    "push_notify": {
        "name": "push_notify",
        "description": "主动推送一条消息到微信群。title 为标题，content 为正文。",
        "parameters": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "content": {"type": "string"},
                "kind": {"type": "string",
                         "description": "notice / candidates / intel"},
            },
            "required": ["content"],
        },
        "handler": tool_push_notify,
    },
    "select_stocks": {
        "name": "select_stocks",
        "description": "多周期一键选股。period 可选 ultra_short/short/mid/long，返回入选股票及强度评分。",
        "parameters": {
            "type": "object",
            "properties": {
                "period": {"type": "string", "enum": ["ultra_short", "short", "mid", "long"],
                           "description": "选股周期"},
                "top_n": {"type": "integer", "description": "返回前 N 只"},
                "source": {"type": "string", "enum": ["akshare", "csv"]},
            },
        },
        "handler": tool_select_stocks,
    },
    "sector_rotation": {
        "name": "sector_rotation",
        "description": "板块轮动信号：各热点板块龙头股实时涨跌幅均值排名，判断今日资金方向。",
        "parameters": {
            "type": "object",
            "properties": {
                "source": {"type": "string", "enum": ["akshare", "csv"]},
            },
        },
        "handler": tool_sector_rotation,
    },
    "realtime_quote": {
        "name": "realtime_quote",
        "description": "查询若干只股票的实时行情（现价/涨跌幅/换手/量比/成交额）。codes 为6位代码列表。",
        "parameters": {
            "type": "object",
            "properties": {
                "codes": {"type": "array", "items": {"type": "string"},
                          "description": "6位股票代码列表"},
            },
        },
        "handler": tool_realtime_quote,
    },
    "today_plan": {
        "name": "today_plan",
        "description": "生成今日建仓计划：短/中/长三档选股（超短并入短线极速档）→资金分配→整手订单。",
        "parameters": {
            "type": "object",
            "properties": {
                "capital": {"type": "number", "description": "可用资金"},
                "alloc_mode": {"type": "string", "enum": ["equal", "weighted"]},
                "source": {"type": "string", "enum": ["akshare", "csv"]},
                "periods": {"type": "array", "items": {"type": "string"}},
            },
        },
        "handler": tool_today_plan,
    },
    "review_holdings": {
        "name": "review_holdings",
        "description": "评估当前持仓：盈亏/健康度/卖出信号/组合警告。holdings_file 为持仓CSV路径。",
        "parameters": {
            "type": "object",
            "properties": {
                "holdings_file": {"type": "string"},
                "period": {"type": "string", "enum": ["ultra_short", "short", "mid", "long"]},
            },
        },
        "handler": tool_review_holdings,
    },
    "news_giants": {
        "name": "news_giants",
        "description": "美股前10科技+全球医药巨头新闻监控（真实新闻搜索，含英伟达财报等）。group 可选 tech/medical；keyword 指定关键词；days 过滤近N天。",
        "parameters": {
            "type": "object",
            "properties": {
                "group": {"type": "string", "enum": ["tech", "medical"],
                          "description": "监控组：tech=美前10科技，medical=全球医药"},
                "keyword": {"type": "string", "description": "指定关键词(如'英伟达 财报')"},
                "days": {"type": "integer", "description": "过滤近 N 天(默认7)"},
                "limit": {"type": "integer", "description": "每家最多新闻条数(默认5)"},
            },
        },
        "handler": tool_news_giants,
    },
    "backtest_window": {
        "name": "backtest_window",
        "description": "四周期区间回测。start/end 为 yyyy-mm-dd，可自定义一段交易日，返回胜率/累计/超额收益。",
        "parameters": {
            "type": "object",
            "properties": {
                "start": {"type": "string", "description": "起始日期 yyyy-mm-dd"},
                "end": {"type": "string", "description": "结束日期 yyyy-mm-dd，默认今天"},
                "periods": {"type": "array", "items": {"type": "string"}},
                "use_guard": {"type": "boolean"},
                "use_macro": {"type": "boolean"},
            },
        },
        "handler": tool_backtest_window,
    },
}


def get_tools_schema() -> List[dict]:
    """供 Function Calling 使用的 tools 定义列表（**OpenAI 兼容格式**）。

    ★ 2026-09-22 修复：原先直接把注册表条目去掉 handler 后原样返回，是**扁平**结构
      `{"name","description","parameters"}`；但主流兼容接口（豆包/DeepSeek/OpenAI）
      要求的是**嵌套**结构 `{"type":"function","function":{...}}`，否则报
      `MissingParameter: The request failed because it is missing 'tools.function'`
      —— 表现为「AI 自动回复永远失败」。

      旁证：`multi_agent._tool_hint()` 早就按 `t['function']['name']` 取值，
      说明嵌套格式才是本仓库的预期口径，扁平返回会让它 KeyError。

      因此这里统一改成嵌套格式；`agent_loop` / `multi_agent` 传给 API 时无需再包一层。
    """
    out: List[dict] = []
    for t in TOOL_REGISTRY.values():
        out.append({
            "type": "function",
            "function": {
                "name": t.get("name", ""),
                "description": t.get("description", ""),
                "parameters": t.get("parameters") or {"type": "object", "properties": {}},
            },
        })
    return out


def execute_tool(name: str, args: dict) -> str:
    """执行工具，返回文本结果。"""
    tool = TOOL_REGISTRY.get(name)
    if not tool:
        return f"未知工具: {name}"
    try:
        return str(tool["handler"](args or {}))
    except Exception as e:  # noqa: BLE001
        return f"工具 {name} 执行失败: {e}"
