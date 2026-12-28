# -*- coding: utf-8 -*-
r"""CodeBuddy 多账户配置（JSON 单一事实源，仓库外，不进 git）。

设计（2026-12-28 用户口径）：
  · 配置文件默认 `~/.codebuddy/accounts.json`（可由 `CODEBUDDY_ACCOUNTS_JSON` 覆盖），
    存放 Tanks / skychin 等账户的 api_key 与 environment；
  · `active` 决定默认账户；`apply()` 自动设置进程级
    CODEBUDDY_API_KEY / CODEBUDDY_ENVIRONMENT / CODEBUDDY_INTERNET_ENVIRONMENT；
  · `set_user_env()` 仅把公共的 CODEBUDDY_ENVIRONMENT / CODEBUDDY_INTERNET_ENVIRONMENT
    写入 Windows 用户级环境变量（HKCU\Environment，无需管理员），API Key 默认只留 JSON，
    不落注册表、不进 git；
  · 桥 `openai_bridge.mjs` 读取同一 JSON，支持请求体 `{"account": "Tanks"}` 逐请求切换，
    因此两个账户可同时配置、同时使用。

JSON 结构：
{
  "active": "skychin",
  "environment": "internal",
  "accounts": {
    "skychin": {"api_key": "ck_...", "environment": "internal"},
    "Tanks":   {"api_key": "",       "environment": "internal"}
  }
}
"""
import argparse
import json
import os
import sys

DEFAULT_ENVIRONMENT = "internal"   # 中国版 copilot.tencent.com；海外版留空/不设


def config_path(path=None):
    return path or os.environ.get("CODEBUDDY_ACCOUNTS_JSON") or os.path.join(
        os.path.expanduser("~"), ".codebuddy", "accounts.json")


def load_config(path=None):
    p = config_path(path)
    try:
        d = json.load(open(p, encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001
        d = {}
    d.setdefault("accounts", {})
    d.setdefault("environment", DEFAULT_ENVIRONMENT)
    return d


def save_config(doc, path=None):
    p = config_path(path)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    json.dump(doc, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    os.replace(tmp, p)
    try:
        os.chmod(p, 0o600)
    except Exception:  # noqa: BLE001
        pass
    return p


def mask(key):
    s = str(key or "")
    if not s:
        return "(未配置)"
    return s[:6] + "***" + s[-4:] if len(s) > 12 else "***"


def list_accounts(path=None):
    d = load_config(path)
    return list(d.get("accounts") or {})


def resolve(account=None, path=None):
    """返回 (账户名, {api_key, environment, internet_environment})。"""
    d = load_config(path)
    accounts = d.get("accounts") or {}
    name = account or os.environ.get("CODEBUDDY_ACCOUNT") or d.get("active")
    if name not in accounts:
        raise KeyError("账户 %r 不在 %s（可用：%s）"
                       % (name, config_path(path), ", ".join(accounts) or "空"))
    cfg = dict(accounts[name] or {})
    env = str(cfg.get("environment") or d.get("environment") or DEFAULT_ENVIRONMENT)
    return name, {
        "api_key": str(cfg.get("api_key") or ""),
        "environment": env,
        "internet_environment": str(cfg.get("internet_environment") or env),
    }


def env_for(account=None, path=None):
    """生成可注入子进程/当前进程的环境变量字典（公共环境 + 当前账户 key）。"""
    name, cfg = resolve(account, path)
    out = {
        "CODEBUDDY_ACCOUNT": name,
        "CODEBUDDY_ENVIRONMENT": cfg["environment"],
        "CODEBUDDY_INTERNET_ENVIRONMENT": cfg["internet_environment"],
    }
    if cfg["api_key"]:
        out["CODEBUDDY_API_KEY"] = cfg["api_key"]
    return out


def apply(account=None, path=None, persist_user=False):
    """把账户环境变量写入当前进程；persist_user=True 时同时持久化公共环境到 HKCU。"""
    env = env_for(account, path)
    for k, v in env.items():
        os.environ[k] = v
    if persist_user:
        set_user_env("CODEBUDDY_ENVIRONMENT", env["CODEBUDDY_ENVIRONMENT"])
        set_user_env("CODEBUDDY_INTERNET_ENVIRONMENT", env["CODEBUDDY_INTERNET_ENVIRONMENT"])
    return env


def set_user_env(name, value):
    r"""Windows 用户级环境变量（HKCU\Environment，无需管理员；不写 API Key）。"""
    if os.name != "nt":
        return False
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, name, 0, winreg.REG_SZ, str(value))
    return True


def set_active(name, path=None):
    d = load_config(path)
    if name not in (d.get("accounts") or {}):
        raise KeyError("账户 %r 不存在" % name)
    d["active"] = name
    save_config(d, path)
    return name


def main():
    ap = argparse.ArgumentParser(description="CodeBuddy 多账户 JSON 配置")
    ap.add_argument("--config", help="覆盖 accounts.json 路径")
    ap.add_argument("--init", action="store_true", help="生成空模板（已存在则不覆盖）")
    ap.add_argument("--list", action="store_true", help="列出账户（密钥脱敏）")
    ap.add_argument("--use", metavar="NAME", help="设为默认账户")
    ap.add_argument("--show", metavar="NAME", help="显示某账户生效环境变量（密钥脱敏）")
    ap.add_argument("--user-env", action="store_true", help="把公共 CODEBUDDY_ENVIRONMENT 持久化到用户环境变量")
    a = ap.parse_args()
    p = config_path(a.config)
    if a.init:
        if not os.path.exists(p):
            save_config({"active": "skychin", "environment": DEFAULT_ENVIRONMENT,
                         "accounts": {"skychin": {"api_key": "", "environment": DEFAULT_ENVIRONMENT},
                                      "Tanks": {"api_key": "", "environment": DEFAULT_ENVIRONMENT}}}, p)
        print("配置文件:", p)
    if a.use:
        set_active(a.use, p)
        print("已切换默认账户:", a.use)
    if a.user_env:
        env = env_for(None, p)
        set_user_env("CODEBUDDY_ENVIRONMENT", env["CODEBUDDY_ENVIRONMENT"])
        set_user_env("CODEBUDDY_INTERNET_ENVIRONMENT", env["CODEBUDDY_INTERNET_ENVIRONMENT"])
        print("已写入用户级 CODEBUDDY_ENVIRONMENT=%s / CODEBUDDY_INTERNET_ENVIRONMENT=%s"
              % (env["CODEBUDDY_ENVIRONMENT"], env["CODEBUDDY_INTERNET_ENVIRONMENT"]))
    if a.list or (not a.init and not a.use and not a.user_env and not a.show):
        d = load_config(p)
        print("配置:", p, "｜默认账户:", d.get("active"), "｜公共环境:", d.get("environment"))
        for n, c in (d.get("accounts") or {}).items():
            print("  %-12s key=%s  env=%s" % (n, mask(c.get("api_key")),
                                              c.get("environment") or d.get("environment")))
    if a.show:
        n, c = resolve(a.show, p)
        print("账户:", n)
        for k, v in env_for(n, p).items():
            print("  %s=%s" % (k, mask(v) if k == "CODEBUDDY_API_KEY" else v))


if __name__ == "__main__":
    main()
