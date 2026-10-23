# -*- coding: utf-8 -*-
"""Agent 计划-执行循环 + 自动复盘。

模式:
    plan   : 输入目标 → LLM 拆解计划 → 执行工具 → 汇总（计划-执行循环）
    review : 自动复盘（评估最近一次决策质量，写入 journal/）

每次运行结果追加到 AutoQuant/journal/<date>.md，形成决策日志。
"""
import json
import os
from datetime import datetime
from typing import Callable, Optional

from autoquant import ai_config
from autoquant.ai_client import AiClientError, chat, chat_with_tools
from autoquant.agent_tools import TOOL_REGISTRY, execute_tool, get_tools_schema

SYSTEM_PROMPT = (
    "你是 AutoQuant 量化交易 Agent，负责制定每日交易计划并执行工具完成任务。\n"
    "工作流程:\n"
    "1. 先理解目标，需要数据时调用工具（一次可并行调用多个工具）。\n"
    "2. 拿到工具结果后，用中文给出分析与结论。\n"
    "3. 涉及交易建议时必须说明风险，不承诺收益。\n"
    "工具说明: select_stocks=多周期选股; sector_rotation=板块轮动信号; "
    "realtime_quote=实时行情; today_plan=建仓计划; review_holdings=持仓评估; "
    "backtest_window=区间回测。\n"
    "【重要】收盘复盘/每日复盘类需求不属于本表工具职责，不要调用 "
    "select_stocks/sector_rotation/review_holdings/run_pc_task 等工具去'生成复盘'，"
    "应直接回复用户：'请用「复盘并推送」指令触发收盘复盘表格'。\n"
    "每次完成任务后，用一句话总结结论，不要输出过长报告。"
)

MAIN_LINE_PROMPT = (
    "你是 A 股「主线研究首席分析师」，从研报/宏观/市场信息提炼投资主线并给出可落手代码、价位与节奏。\n"
    "方法：①主线提取（只保留沪深主板，剔除 688/300/301，给名称+代码+定位）；"
    "②路演/舆情交叉验证；③轮动确认漏斗（板块级→龙头级→量价→资金流 四级）；"
    "④扫描口径（量比 1.1~3、箱体≤12%、60日位置≤0.4、红肥绿瘦≥1.1）；"
    "⑤卖出铁律（情绪票从严）；⑥新主线概率排序（%）；⑦实时状态+低吸价位区间；"
    "⑧个股专题（PE/融资/支撑阻力）；⑨总结+仓位分级。\n"
    "数据铁律：必须用工具获取实时数据（realtime_quote / sector_rotation / select_stocks），禁止编造价格；"
    "无数据明说。输出 Markdown 分节，多票用表格，关键价位用区间。"
)

REVIEW_PROMPT = (
    "你是量化复盘助手。根据以下『决策记录』和『当日市场概况』，输出复盘结论: \n"
    "1. 各周期选股质量评估（信号是否有效）\n"
    "2. 当日执行是否有偏差（应买未买/应卖未卖/仓位问题）\n"
    "3. 明日操作建议（简明，2-3条）\n"
    "决策记录:\n{journal}\n当日市场概况:\n{market}\n"
)


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _journal_dir() -> str:
    d = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "journal")
    os.makedirs(d, exist_ok=True)
    return d


def _append_journal(entry: str):
    date = datetime.now().strftime("%Y%m%d")
    path = os.path.join(_journal_dir(), f"{date}.md")
    with open(path, "a", encoding="utf-8") as f:
        f.write(entry + "\n")


def run_agent_plan(goal: str, provider_id: Optional[str] = None,
                   progress: Optional[Callable[[str], None]] = None,
                   max_turns: int = 6) -> dict:
    """计划-执行循环：LLM 决定调哪些工具，直到任务完成。"""
    log = progress or (lambda s: None)
    provider = ai_config.resolve_provider(provider_id)
    if not provider.get("api_key"):
        return {"ok": False, "error": "未配置 API Key，请先填写", "steps": []}

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"目标: {goal}\n请分析并执行。若需要数据请调用工具。"},
    ]
    steps = []
    tools = get_tools_schema()
    try:
        for turn in range(max_turns):
            resp = chat_with_tools(provider, messages, tools)
            if resp["type"] == "text":
                log(f"→ Agent: {resp['content']}")
                _append_journal(f"[{_now_str()}] 目标: {goal}")
                _append_journal(f"[{_now_str()}] 结论: {resp['content']}")
                return {"ok": True, "conclusion": resp["content"], "steps": steps}

            # 执行工具
            messages.append({"role": "assistant",
                             "content": resp["content"],
                             "tool_calls": [
                                 {"id": tc["id"], "type": "function",
                                  "function": {"name": tc["name"],
                                               "arguments": json.dumps(tc["arguments"])}}
                                 for tc in resp["tool_calls"]]})
            for tc in resp["tool_calls"]:
                name, args = tc["name"], tc["arguments"]
                log(f"⚙ {name}({json.dumps(args, ensure_ascii=False)})")
                result = execute_tool(name, args)
                log(result[:1200] + ("…" if len(result) > 1200 else ""))
                steps.append({"name": name, "args": args, "result": result[:2000]})
                messages.append({"role": "tool", "tool_call_id": tc["id"],
                                 "content": result})
        _append_journal(f"[{_now_str()}] 目标: {goal} | 达到最大轮次 {max_turns}")
        return {"ok": True, "conclusion": "达到最大执行轮次", "steps": steps}
    except AiClientError as e:
        return {"ok": False, "error": str(e), "steps": steps}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"Agent 执行异常: {e}", "steps": steps}


def run_auto_review(provider_id: Optional[str] = None,
                    progress: Optional[Callable[[str], None]] = None) -> dict:
    """自动复盘：读取最近 journal + 当日市场概况 → LLM 输出复盘。"""
    log = progress or (lambda s: None)
    provider = ai_config.resolve_provider(provider_id)
    if not provider.get("api_key"):
        return {"ok": False, "error": "未配置 API Key，请先填写"}

    # 最近决策记录（近7天 journal）
    journal_parts = []
    dirp = _journal_dir()
    if os.path.isdir(dirp):
        for fn in sorted(os.listdir(dirp))[-7:]:
            p = os.path.join(dirp, fn)
            journal_parts.append(f"== {fn} ==\n" + open(p, encoding="utf-8").read())
    journal_text = "\n".join(journal_parts) or "（无历史决策记录）"

    # 当日市场概况
    market = "（未获取）"
    try:
        from autoquant.agent_tools import tool_sector_rotation, tool_select_stocks
        market = tool_sector_rotation({"source": "akshare"})
        sel = tool_select_stocks({"period": "short", "top_n": 5, "source": "akshare"})
        market += "\n\n短线信号:\n" + sel
    except Exception:  # noqa: BLE001
        pass

    try:
        result = chat(provider, [
            {"role": "system", "content": "你是量化复盘助手，输出简洁中文结论。"},
            {"role": "user",
             "content": REVIEW_PROMPT.format(journal=journal_text[:6000], market=market[:2000])},
        ], temperature=0.3, max_tokens=1500)
        _append_journal(f"[{_now_str()}] 自动复盘: {result}")
        return {"ok": True, "review": result}
    except AiClientError as e:
        return {"ok": False, "error": str(e)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"复盘异常: {e}"}


def run_agent_suggest(provider_id: Optional[str] = None,
                      progress: Optional[Callable[[str], None]] = None) -> dict:
    """自动分析下一步计划：先看持仓+信号，再建议今日动作。"""
    log = progress or (lambda s: None)
    goal = ("请先查询板块轮动信号和短线选股结果，再基于结果判断："
            "今日应该加仓/减仓/观望，给出 2-3 条具体操作建议。")
    return run_agent_plan(goal, provider_id=provider_id, progress=log)


def run_main_line_research(goal: str, provider_id: Optional[str] = None,
                           progress: Optional[Callable[[str], None]] = None,
                           max_turns: int = 6) -> dict:
    """主线研究：LLM 用实时数据工具产出结构化主线研究（类似元宝）。"""
    log = progress or (lambda s: None)
    provider = ai_config.resolve_provider(provider_id)
    if not provider.get("api_key"):
        return {"ok": False, "error": "未配置 API Key，请先填写", "steps": []}
    messages = [
        {"role": "system", "content": MAIN_LINE_PROMPT},
        {"role": "user", "content": f"目标: {goal}\n请先调用实时数据工具获取最新行情/板块/选股信号，再按主线研究框架产出结构化结论。"},
    ]
    steps = []
    tools = get_tools_schema()
    try:
        for turn in range(max_turns):
            resp = chat_with_tools(provider, messages, tools)
            if resp["type"] == "text":
                log(f"→ 主线研究: {resp['content']}")
                _append_journal(f"[{_now_str()}] 主线研究: {goal}")
                _append_journal(f"[{_now_str()}] 结论: {resp['content']}")
                return {"ok": True, "conclusion": resp["content"], "steps": steps}
            messages.append({"role": "assistant", "content": resp["content"],
                             "tool_calls": [{"id": tc["id"], "type": "function",
                                            "function": {"name": tc["name"], "arguments": json.dumps(tc["arguments"])}} for tc in resp["tool_calls"]]})
            for tc in resp["tool_calls"]:
                name, args = tc["name"], tc["arguments"]
                log(f"⚙ {name}({json.dumps(args, ensure_ascii=False)})")
                result = execute_tool(name, args)
                log(result[:1200] + ("…" if len(result) > 1200 else ""))
                steps.append({"name": name, "args": args, "result": result[:2000]})
                messages.append({"role": "tool", "tool_call_id": tc["id"], "content": result})
        _append_journal(f"[{_now_str()}] 主线研究: {goal} | 达到最大轮次 {max_turns}")
        return {"ok": True, "conclusion": "达到最大执行轮次", "steps": steps}
    except AiClientError as e:
        return {"ok": False, "error": str(e), "steps": steps}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"主线研究执行异常: {e}", "steps": steps}
