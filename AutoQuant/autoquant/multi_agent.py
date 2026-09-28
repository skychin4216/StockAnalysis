# -*- coding: utf-8 -*-
"""多 Agent 编排：用户一条需求 → 父规划器自动拆成 N 个子 Agent → 各自执行 → 汇总。

对齐 CodeBuddy 的多 Agent 范式（一个协调主代理 + 若干可委派的领域子代理）:
    1. Planner（父 Agent）: 分析用户需求 + 可用工具 → 输出 JSON 子任务清单
       {steps: [{agent: 名字, role: 专家提示词, task: 子任务}]}, 1~4 个
    2. 每个子 Agent 用独立 system(role) + 独立消息历史 + 工具循环(chat_with_tools)
       完成自己的任务，产出子结论 —— 互不污染上下文
    3. Aggregator（父 Agent 收口）: 汇总各子结论 → 输出最终报告

用法:
    from autoquant.multi_agent import run_multi_agent
    result = run_multi_agent("分析今天板块轮动并找出最值得低吸的方向",
                             provider_id="deepseek",
                             progress=lambda s: print(s))
"""
import json
import re
from datetime import datetime
from typing import Callable, Optional

from autoquant import ai_config
from autoquant.ai_client import AiClientError, chat, chat_with_tools
from autoquant.agent_tools import TOOL_REGISTRY, execute_tool, get_tools_schema

PLANNER_SYSTEM = (
    "你是一个资深基金经理的『任务规划器』。把用户的一句话需求拆解成若干个"
    "可并行/串行执行的子任务，交给不同专长的子 Agent 完成。\n"
    "规则:\n"
    "1. 子任务数量 1~4 个，宁少勿多；能一步完成就只建 1 个。\n"
    "2. 每个子任务必须能被下面这些工具回答（这些工具是子 Agent 唯一数据来源):\n"
    "{tool_hint}\n"
    "3. 输出必须是严格 JSON（不要 markdown 代码块、不要多余文字）:\n"
    '{"title": "一句话任务名", "steps": ['
    '{"agent": "子Agent名", "role": "该子Agent的专家人设(30字内)", '
    '"task": "给子Agent的具体任务，必须明确调用哪个工具、要什么输出"}'
    "]}\n"
    "4. 角色要专业分工（如 板块轮动分析员/选股信号员/持仓风控员/复盘员），"
    "同质子任务不要重复创建。"
)

AGGREGATOR_SYSTEM = (
    "你是一个量化团队负责人。下面是团队成员（子 Agent）针对同一目标的执行结论。\n"
    "请交叉核对：结论是否互相矛盾？是否回答了用户的原始需求？\n"
    "然后以负责人口吻输出最终结论：1) 先直接回答用户需求 2) 给 1~3 条可执行操作"
    "3) 说明风险。中文，简洁（不超过 400 字），不要复述过程。"
)


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _tool_hint() -> str:
    parts = []
    for t in get_tools_schema():
        parts.append(f"- {t['function']['name']}: {t['function']['description']}")
    return "\n".join(parts)[:1200]


def _parse_steps(text: str):
    """解析 LLM 输出的 JSON steps；剥离代码块/前后缀。失败返回 None。"""
    raw = text.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-zA-Z]*\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
        steps = obj.get("steps") or []
        if not isinstance(steps, list) or not steps:
            return None
        clean = []
        for s in steps[:4]:
            agent = str(s.get("agent") or "分析员").strip()
            role = str(s.get("role") or "你是专业的量化分析员。").strip()
            task = str(s.get("task") or "").strip()
            if task:
                clean.append({"agent": agent[:20], "role": role, "task": task})
        return clean or None
    except Exception:  # noqa: BLE001
        return None


def _run_sub_agent(system: str, task: str, provider: dict,
                   progress: Callable[[str], None],
                   max_turns: int = 3) -> dict:
    """单个子 Agent 的工具循环（与 agent_loop.run_agent_plan 同构，system 可定制）。"""
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": f"任务: {task}\n需要数据就调用工具，完成后给出结论。"},
    ]
    tools = get_tools_schema()
    steps = []
    for _ in range(max_turns):
        try:
            resp = chat_with_tools(provider, messages, tools)
        except AiClientError as e:
            return {"ok": False, "error": str(e), "steps": steps}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": f"子Agent异常: {e}", "steps": steps}
        if resp["type"] == "text":
            content = resp["content"]
            progress(f"✓ [{content[:180]}]") if len(content) > 180 else progress(content)
            return {"ok": True, "conclusion": content, "steps": steps}
        # 工具调用
        messages.append({"role": "assistant", "content": resp["content"],
                         "tool_calls": [
                             {"id": tc["id"], "type": "function",
                              "function": {"name": tc["name"],
                                           "arguments": json.dumps(tc["arguments"])}}
                             for tc in resp["tool_calls"]]})
        for tc in resp["tool_calls"]:
            name, args = tc["name"], tc["arguments"]
            progress(f"⚙ {name}({json.dumps(args, ensure_ascii=False)[:160]})")
            try:
                result = execute_tool(name, args)
            except Exception as e:  # noqa: BLE001
                result = f"工具执行失败: {e}"
            progress(("  ↳ " + result[:220] + ("…" if len(result) > 220 else "")))
            steps.append({"name": name, "args": args, "result": result[:2000]})
            messages.append({"role": "tool", "tool_call_id": tc["id"], "content": result})
    return {"ok": True, "conclusion": "达到最大执行轮次", "steps": steps}


def run_multi_agent(goal: str, provider_id: Optional[str] = None,
                    progress: Optional[Callable[[str], None]] = None,
                    max_agents: int = 4) -> dict:
    """多 Agent 编排入口：拆解 → 各子 Agent 执行 → 汇总。

    Returns dict{ok, conclusion, sub_agents:[{agent, ok, conclusion}], steps}
    """
    log = progress or (lambda s: None)
    provider = ai_config.resolve_provider(provider_id)
    if not provider.get("api_key"):
        return {"ok": False, "error": "未配置 API Key，请先填写", "sub_agents": []}

    # ── 1) 规划：拆解子任务 ──
    log("🧩 父规划器拆解任务…")
    steps = None
    try:
        plan_text = chat(provider, [
            {"role": "system", "content": PLANNER_SYSTEM.format(tool_hint=_tool_hint())},
            {"role": "user", "content": f"用户需求: {goal}\n请拆解为子任务。"},
        ], temperature=0.2, max_tokens=1200)
        steps = _parse_steps(plan_text)
    except Exception as e:  # noqa: BLE001
        log(f"⚠ 规划器调用失败({e})，降级为单 Agent 直接执行")
    if not steps:
        steps = [{"agent": "执行Agent", "role": "你是专业的量化分析员。", "task": goal}]
    log(f"✅ 规划出 {len(steps)} 个子 Agent: " + "、".join(s["agent"] for s in steps))

    # ── 2) 依次执行每个子 Agent（独立上下文 + 工具循环）──
    sub_agents = []
    for idx, s in enumerate(steps, 1):
        log(f"\n—— [{idx}/{len(steps)}] 👤 {s['agent']} ——")
        log(f"   任务: {s['task'][:180]}")
        res = _run_sub_agent(s["role"], s["task"], provider, log)
        sub_agents.append({"agent": s["agent"], "ok": res.get("ok", False),
                           "conclusion": res.get("conclusion", res.get("error", "无输出"))[:1500]})
        if not res.get("ok"):
            log(f"❌ {s['agent']} 失败: {res.get('error')}")
        else:
            log(f"✅ {s['agent']} 完成")

    # ── 3) 汇总：父 Agent 收口 ──
    log("\n🧩 父 Agent 汇总…")
    try:
        digest = "\n\n".join(
            f"【{sa['agent']}】\n{sa['conclusion']}" for sa in sub_agents)
        final = chat(provider, [
            {"role": "system", "content": AGGREGATOR_SYSTEM},
            {"role": "user", "content": f"原始需求: {goal}\n\n成员结论:\n{digest[:8000]}"},
        ], temperature=0.3, max_tokens=1200)
    except Exception as e:  # noqa: BLE001
        final = "汇总失败: " + str(e)
        log(f"❌ {final}")
    log(f"\n━━ 最终结论 ━━\n{final}")

    # ── 写决策日志 ──
    try:
        import os
        from autoquant.agent_loop import _append_journal
        _append_journal(f"[{_now_str()}] 多Agent目标: {goal}")
        for sa in sub_agents:
            _append_journal(f"[{_now_str()}]   {sa['agent']}: {sa['conclusion'][:400]}")
        _append_journal(f"[{_now_str()}] 汇总: {final[:500]}")
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, "conclusion": final, "sub_agents": sub_agents,
            "steps": [s["agent"] for s in steps]}


# 兼容 run_agent_plan 风格别名（agent_tab 直接调用 run_multi_agent 亦可）
def run_multi(goal: str, provider_id: Optional[str] = None,
              progress: Optional[Callable[[str], None]] = None) -> dict:
    return run_multi_agent(goal, provider_id=provider_id, progress=progress)
