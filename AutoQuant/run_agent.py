#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AutoQuant 自主决策 Agent 入口（OTDAR 闭环）

用法:
    # 用默认数据目录（data/holdings.json 等）运行
    python run_agent.py --date 2026-08-18 --capital 1000000

    # 显式指定数据文件
    python run_agent.py --holdings data/holdings.json --bars data/daily_bars.json --sectors data/sector_signals.json
    python run_agent.py --out reports/agent_2026-08-18.md

    # 启用大模型深度审阅（需配置 LLM key；未配置时自动退化为规则推理）
    python run_agent.py --llm

数据说明:
    - holdings: [{"symbol","name","quantity","avg_cost","sector"}]（symbol 带 sh/sz 前缀）
    - bars:     {symbol: [{"date","open","high","low","close","volume"}]}
    - sectors:  [{"sector_name","trend_type","change_pct","leader_name"}]
"""
import argparse
import json
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from autoquant.autonomous_agent import AgentConfig, TradingAgent, render_report


def _load_json(path: str, default):
    if not path or not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print(f"[Agent] 读取 {path} 失败: {e}，使用默认值")
        return default


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="AutoQuant 每日自主决策 Agent")
    ap.add_argument("--date", default=datetime.now().strftime("%Y-%m-%d"), help="决策日期")
    ap.add_argument("--capital", type=float, default=1_000_000.0, help="总投资资金")
    ap.add_argument("--periods", type=int, default=4, help="资金池周期数")
    ap.add_argument("--holdings", default=None, help="持仓 JSON 文件（默认 data/holdings.json）")
    ap.add_argument("--bars", default=None, help="日K JSON 文件（默认 data/daily_bars.json）")
    ap.add_argument("--sectors", default=None, help="板块信号 JSON 文件（默认 data/sector_signals.json）")
    ap.add_argument("--index", default=None, help="指数日K JSON（默认 data/index_bars.json）")
    ap.add_argument("--out", default=None, help="报告输出路径（默认打印到控制台）")
    ap.add_argument("--llm", action="store_true", help="启用大模型深度审阅（需配 key，否则退化规则推理）")
    ap.add_argument("--journal", default="data/agent_journal.json", help="决策记忆文件路径")
    return ap.parse_args()


def main() -> int:
    args = parse_args()
    data_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")

    holdings = _load_json(args.holdings or os.path.join(data_dir, "holdings.json"), [])
    bars_by_symbol = _load_json(args.bars or os.path.join(data_dir, "daily_bars.json"), {})
    sector_signals = _load_json(args.sectors or os.path.join(data_dir, "sector_signals.json"), [])
    index_bars = _load_json(args.index or os.path.join(data_dir, "index_bars.json"), {})

    if not holdings:
        print(f"[{args.date}] 无持仓，Agent 无需决策（可先在 data/holdings.json 配置持仓）")
        return 0

    # 实时价：优先用 bars 最后一根 close；后续可接入实时行情接口
    prices = {}
    for h in holdings:
        sym = h.get("symbol", "")
        bars = bars_by_symbol.get(sym) or []
        if bars:
            prices[sym] = float(bars[-1].get("close", 0.0))
        else:
            prices[sym] = float(h.get("price", 0.0))

    config = AgentConfig(
        capital=args.capital,
        periods=args.periods,
        journal_path=args.journal if not args.llm else "",
    )
    agent = TradingAgent(config)
    report = agent.run_daily(
        date=args.date,
        holdings=holdings,
        prices=prices,
        bars_by_symbol=bars_by_symbol,
        candidates=[],
        sector_signals=sector_signals,
        index_bars=index_bars,
    )

    text = render_report(report)
    if args.out:
        os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"[Agent] 报告已写入: {args.out}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
