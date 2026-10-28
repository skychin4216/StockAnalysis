# -*- coding: utf-8 -*-
"""AI Provider 配置（与 StockAnalysis apk 侧 ApiConfigManager 对齐）。

从 apk 的 app/src/main/assets/data/app_config.json 中 ai_providers 拷贝而来，
保持 base_url / default_model 一致，便于 apk 与 exe 使用同一套 Provider。

API Key 读取顺序（与 apk 的 api_keys_local.properties 机制对齐）:
    1. GUI 运行时输入（通过 set_runtime_key 注入，优先级最高）
    2. 环境变量  <PROVIDER_ID>_API_KEY  (如 DOUBAO_API_KEY)；doubao 额外接受 ARK_API_KEY
    3. 本地文件  AutoQuant/ai_keys.properties  (格式: doubao.api_key=ark-xxx)

注意：AI Provider Key 与 COS 的 secret_enc / secrets.enc 加密链**无关**，
      它不是「从服务器解密拿到」的，而是本地明文配置（gitignored）+ 环境变量 + GUI 输入三条路。
"""
import os
import sys
import configparser
import io
from typing import Optional

PROVIDERS = {
    "doubao": {
        "name": "火山引擎 豆包",
        "base_url": "https://ark.cn-beijing.volces.com/api/v3/",
        "default_model": "doubao-seed-2-0-pro-260215",
        # 自定义接入点 ID。2026-09-13 实测 ep-20260515024618-chcvf 已失效
        # （HTTP 500 InternalServiceError），故留空，按模型名直调。
        "endpoint_id": "",
    },
    "qwen3": {
        "name": "阿里云 Qwen3",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1/",
        "default_model": "qwen3-235b-a22b",
    },
    "siliconflow": {
        "name": "硅基流动",
        "base_url": "https://api.siliconflow.cn/v1/",
        "default_model": "Pro/deepseek-ai/DeepSeek-V3",
    },
    "deepseek": {
        "name": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1/",
        "default_model": "deepseek-chat",
    },
    "aliyun_bailian": {
        "name": "阿里云百炼",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1/",
        "default_model": "qwen-plus",
    },
    "zhipu": {
        "name": "智谱 GLM-4",
        "base_url": "https://open.bigmodel.cn/api/paas/v4/",
        "default_model": "glm-4",
    },
    "spark": {
        "name": "讯飞星火",
        "base_url": "https://spark-api-open.xf-yun.com/v1/",
        "default_model": "generalv3.5",
    },
    "openai": {
        "name": "OpenAI",
        "base_url": "https://api.openai.com/v1/",
        "default_model": "gpt-4o",
    },
    # 2026-09-26：预留「APK 大脑切到 CodeBuddy」的接线。
    # 该 provider 不直连云 API，而是指向本机运行的 CodeBuddy Agent SDK 后端
    # （用 init-cbc-sdk-web 脚手架起的 Express 服务，OpenAI 兼容 /v1/chat/completions）。
    # 启用步骤（用户侧）：
    #   1) 安装 Node.js + npm；2) 取得 CodeBuddy Agent SDK 凭证；
    #   3) 起 SDK 后端（监听下方端口）；4) 设环境变量 RESPONDER_PROVIDER=codebuddy 并重启 responder。
    # 若 SDK 后端非 OpenAI 兼容，需在 agent_loop.run_agent_plan 加 codebuddy 专属适配分支。
    "codebuddy": {
        "name": "CodeBuddy Agent（本地 SDK 后端）",
        "base_url": "http://127.0.0.1:8787/v1/",
        "default_model": "glm-5.3",
    },
}

# 2026-09-19：base_url 统一以 data/datasources.json 为准（同一份配置 apk/exe 共用）。
# 映射 provider_id → datasources.json 里的源名；未登记的保持 apk 对齐值不变。
_BASE_MAP = {
    "doubao": "volces_ark",
    "qwen3": "dashscope_api",
    "aliyun_bailian": "dashscope_api",
    "siliconflow": "siliconflow_api",
    "deepseek": "deepseek_api",
    "zhipu": "bigmodel_api",
    "spark": "xfyun_spark",
}


def _apply_sources():
    """用 datasources.json 的 /chat/completions 端点反推 base_url，覆盖 PROVIDERS。"""
    try:
        root = os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))))
        st = os.path.join(root, "smalltools")
        if st not in sys.path:
            sys.path.insert(0, st)
        import _sources as _src  # noqa: PLC0415
        for pid, sid in _BASE_MAP.items():
            if pid not in PROVIDERS:
                continue
            u = _src.url(sid)
            if not u:
                continue
            base = u.rsplit("/chat/completions", 1)[0].rstrip("/") + "/"
            if base.startswith("http"):
                PROVIDERS[pid]["base_url"] = base
    except Exception:  # noqa: BLE001
        pass    # 配置缺失/异常时保持 apk 对齐的默认 base_url


_apply_sources()

_keys_file = None
_runtime_keys: dict = {}  # provider_id -> api_key（GUI 运行时注入）
_runtime_selected = ""    # 当前选中的 provider_id（设置页写入，AI 分析页读取）

# 环境变量别名：火山 Ark 官方示例导出的是 ARK_API_KEY，这里额外认一下
_ENV_ALIASES = {"doubao": ("ARK_API_KEY",)}


def set_keys_file(path: str):
    """指定 key 文件路径（默认 AutoQuant/ai_keys.properties）。"""
    global _keys_file
    _keys_file = path


def set_runtime_key(provider_id: str, api_key: str):
    """GUI 运行时注入 key，优先级最高。"""
    _runtime_keys[provider_id] = api_key.strip()


def keys_path() -> str:
    """本机 key 配置文件路径（exe 侧 = ai_keys.properties，对应 APK 的本机 SharedPreferences）。"""
    return _keys_file or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "ai_keys.properties")


def _set_local_key(key: str, value):
    """改写 ai_keys.properties 里的一行 k=v（value=None 表示删除该行）。

    与 APK「我的 → 设置」一致：Provider / 模型 / API Key 都存本机，重启后仍生效。
    """
    path = keys_path()
    lines = []
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as fh:
                lines = fh.read().splitlines()
        except Exception:  # noqa: BLE001
            lines = []
    out = []
    found = False
    for ln in lines:
        s = ln.strip()
        if s and not s.startswith("#") and "=" in s:
            k = s.split("=", 1)[0].strip()
            if k.replace(".", "_") == key.replace(".", "_"):
                found = True
                if value is not None:
                    out.append(f"{key}={value}")
                continue
        out.append(ln)
    if not found and value is not None:
        out.append(f"{key}={value}")
    try:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(out).rstrip("\n") + "\n")
        return path
    except Exception:  # noqa: BLE001
        return ""


def save_api_key(provider_id: str, api_key: str) -> str:
    """保存 Provider 的 API Key 到本机（留空 = 删除，改用文件/环境变量）。"""
    key = (api_key or "").strip()
    if key:
        _runtime_keys[provider_id] = key
        return _set_local_key(f"{provider_id}.api_key", key)
    _runtime_keys.pop(provider_id, None)
    return _set_local_key(f"{provider_id}.api_key", None)


def set_selected_provider(provider_id: str, persist: bool = True):
    """记住当前选中的 Provider（AI 分析页不再自己选）。"""
    global _runtime_selected
    if provider_id not in PROVIDERS:
        return
    _runtime_selected = provider_id
    if persist:
        _set_local_key("selected_provider", provider_id)


def get_selected_provider() -> str:
    """取当前 Provider：运行时 > 本机文件 > 第一个已配 Key 的 Provider。"""
    global _runtime_selected
    if _runtime_selected in PROVIDERS:
        return _runtime_selected
    local = _load_local_keys()
    for k, v in local.items():
        if k.replace(".", "_") in ("selected_provider", "selectedprovider") and v in PROVIDERS:
            _runtime_selected = v
            return v
    for pid in PROVIDERS:
        if get_api_key(pid):
            return pid
    return "deepseek"


def get_model(provider_id: str) -> str:
    """取用户在设置页指定的模型（未指定返回空，调用方回退 default_model）。"""
    local = _load_local_keys()
    for k, v in local.items():
        if k.replace(".", "_") == f"{provider_id}_model" and v:
            return v.strip()
    return ""


def set_model(provider_id: str, model: str) -> str:
    """保存模型名（留空 = 删除，回退 Provider 默认模型）。"""
    m = (model or "").strip()
    return _set_local_key(f"{provider_id}.model", m or None)


def get_models(provider_id: str) -> list:
    """可选模型列表（Provider 默认模型 + 用户自定义过的模型，去重）。"""
    p = PROVIDERS.get(provider_id) or {}
    out = []
    for m in (get_model(provider_id), p.get("default_model")):
        if m and m not in out:
            out.append(m)
    return out


def _load_local_keys() -> dict:
    """读取 ai_keys.properties（.properties 格式：key=value）。"""
    path = keys_path()
    if not os.path.exists(path):
        return {}
    try:
        cp = configparser.RawConfigParser()
        cp.read_string("[keys]\n" + open(path, encoding="utf-8").read())
        return dict(cp.items("keys"))
    except Exception:  # noqa: BLE001
        return {}


def get_api_key(provider_id: str) -> str:
    """按 运行时 > 环境变量 > 本地文件 顺序取 key。"""
    if provider_id in _runtime_keys and _runtime_keys[provider_id]:
        return _runtime_keys[provider_id]
    for env_name in _ENV_ALIASES.get(provider_id, ()) + (f"{provider_id.upper()}_API_KEY",):
        env_key = os.environ.get(env_name, "")
        if env_key:
            return env_key
    local = _load_local_keys()
    for k, v in local.items():
        if k.replace(".", "_") == f"{provider_id}_api_key" or k == f"{provider_id}.api_key":
            return v
    return ""


def get_provider(provider_id: str) -> Optional[dict]:
    p = PROVIDERS.get(provider_id)
    if not p:
        return None
    cfg = dict(p)
    cfg["api_key"] = get_api_key(provider_id)
    if provider_id == "doubao" and cfg.get("endpoint_id"):
        cfg["default_model"] = cfg["endpoint_id"]
    custom_model = get_model(provider_id)   # 设置页指定的模型优先于 Provider 默认
    if custom_model:
        cfg["default_model"] = custom_model
    return cfg


def get_available_providers() -> list:
    """返回 (id, name, 是否已配 key) 列表。"""
    out = []
    for pid, p in PROVIDERS.items():
        out.append((pid, p["name"], bool(get_api_key(pid))))
    return out


def resolve_provider(provider_id: Optional[str] = None) -> dict:
    """选默认 provider（有 key 的第一个）。"""
    if provider_id and provider_id in PROVIDERS:
        return get_provider(provider_id)
    for pid in PROVIDERS:
        cfg = get_provider(pid)
        if cfg["api_key"]:
            return cfg
    return get_provider("deepseek")
