# -*- coding: utf-8 -*-
"""OpenAI 兼容 API 客户端（requests 实现，无 openai 包依赖）。

支持:
    - chat(): 普通对话
    - chat_with_tools(): Function Calling（tools + tool_choice）
    - 多 provider（base_url / api_key / model 由 ai_config 提供）
"""
import json
from typing import Optional

import requests

DEFAULT_TIMEOUT = 90


class AiClientError(Exception):
    pass


def _build_url(base_url: str) -> str:
    return base_url.rstrip("/") + "/chat/completions"


def chat(provider: dict, messages: list, temperature: float = 0.7,
         max_tokens: int = 2048, timeout: int = DEFAULT_TIMEOUT) -> str:
    """普通对话，返回助手文本。"""
    if not provider.get("api_key"):
        raise AiClientError("未配置 API Key（请在 ai_keys.properties 或环境变量中填写）")
    payload = {
        "model": provider["default_model"],
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    resp = requests.post(
        _build_url(provider["base_url"]),
        headers={"Authorization": f"Bearer {provider['api_key']}",
                 "Content-Type": "application/json"},
        json=payload, timeout=timeout)
    if resp.status_code != 200:
        raise AiClientError(f"API 错误 {resp.status_code}: {resp.text[:300]}")
    data = resp.json()
    try:
        return data["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError):
        raise AiClientError(f"响应格式异常: {str(data)[:300]}")


def chat_with_tools(provider: dict, messages: list, tools: list,
                    temperature: float = 0.3, max_tokens: int = 4096,
                    timeout: int = DEFAULT_TIMEOUT) -> dict:
    """Function Calling 调用。

    返回 {"type": "text"|"tool", "content": str, "tool_calls": [..]}
    tool_calls: [{"id","name","arguments(dict)"}]
    """
    if not provider.get("api_key"):
        raise AiClientError("未配置 API Key（请在 ai_keys.properties 或环境变量中填写）")
    payload = {
        "model": provider["default_model"],
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "tools": tools,
        "tool_choice": "auto",
    }
    resp = requests.post(
        _build_url(provider["base_url"]),
        headers={"Authorization": f"Bearer {provider['api_key']}",
                 "Content-Type": "application/json"},
        json=payload, timeout=timeout)
    if resp.status_code != 200:
        raise AiClientError(f"API 错误 {resp.status_code}: {resp.text[:300]}")
    data = resp.json()
    try:
        msg = data["choices"][0]["message"]
    except (KeyError, IndexError):
        raise AiClientError(f"响应格式异常: {str(data)[:300]}")
    if msg.get("tool_calls"):
        calls = []
        for tc in msg["tool_calls"]:
            try:
                args = json.loads(tc["function"]["arguments"] or "{}")
            except json.JSONDecodeError:
                args = {}
            calls.append({"id": tc["id"], "name": tc["function"]["name"],
                          "arguments": args})
        return {"type": "tool", "tool_calls": calls, "content": msg.get("content") or ""}
    return {"type": "text", "content": msg.get("content") or "", "tool_calls": []}
