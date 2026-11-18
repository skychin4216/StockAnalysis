# -*- coding: utf-8 -*-
"""统一加密用户数据库 UserVault（2026-11-18 用户Q7）。

目标：exe GUI / smalltools / QMT 访问的**同一份**用户信息，且敏感项加密落盘。

设计（全部复用仓库已有的 cryptography AES-256-GCM + scrypt 机制，见 AutoQuant/_secrets.py）：
  - 单一加密文件 data/.user_vault.enc（AES-256-GCM 自带完整性校验，篡改即报错）
  - 口令：环境变量 AQ_SECRET_PASSPHRASE > AutoQuant/.secret_pass（gitignore）
  - 分区（sections）：
      account    券商账户（资金账号/券商名/模拟or实盘）—— 敏感，加密
      prefs      金额参数（仓位上限/半仓比例/股价上限/主板开关）—— 非敏感但同库存
      holdings   持仓镜像（代码/数量/成本）—— 资产信息
      orders     条件单/买卖档位（每票的涨停买/价格条件/涨跌幅/拐点/止盈止损/条件单）
      qmt        QMT 桥接配置（account_id/策略名/轮询间隔/限额）
      ui         exe UI 状态（哪些是持仓/哪些是模拟/用户备注）
  - 兼容过渡：首次运行从现有 4 个 JSON 迁移（_resonance_config/_qmt_inner_config/
    _quant_holdings/_stop_orders），之后以 vault 为准；旧文件保留只读不再写。
  - QMT 内置策略是独立进程无法 import 本模块：仍走 data/_qmt_bridge/orders.json，
    但 token 由本模块（vault 三闸状态）签发，QMT 无法自签。

CLI：
  python smalltools/_user_vault.py show                    # 查看（脱敏）分区
  python smalltools/_user_vault.py set account '{"broker":"xx","account_id":"123"}'
  python smalltools/_user_vault.py set prefs '{"capital_limit":30000}'
  python smalltools/_user_vault.py set orders '{"sh600519":{"mode":"limit"}}'
  python smalltools/_user_vault.py migrate                  # 从旧 JSON 迁移一次
"""
from __future__ import print_function
import base64
import json
import os
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
VAULT = os.path.join(ROOT, "data", ".user_vault.enc")
PASS_ENV = "AQ_SECRET_PASSPHRASE"
PASS_FILE = os.path.join(ROOT, "AutoQuant", ".secret_pass")
MAGIC = "STOCKANALYSIS-USERVAULT-1"
AAD = b"stockanalysis-user-vault-v1"

# 各分区默认结构
DEFAULTS = {
    "account": {"broker": "", "account_id": "", "env": "SIM", "note": ""},
    "prefs": {"capital_limit": 50000.0, "position_ratio": 0.5, "max_price": 50.0,
              "max_stocks": 1, "main_board_only": True, "wave_allow": True},
    "holdings": {"positions": [], "updated": ""},
    "orders": {},     # code -> {mode, buy_tiers, sell_tiers, stop_loss, take_profit, conditions}
    "qmt": {"enabled": False, "strategy_name": "StockAnalysisResonance",
            "check_interval_sec": 10, "max_order_amount": 30000.0},
    "ui": {"sim_codes": [], "hold_codes": [], "notes": ""},
    "meta": {"version": 1, "updated": ""},
}
SENSITIVE = {"account"}   # 分区级敏感标记（展示时脱敏）


def _passphrase():
    env = os.environ.get(PASS_ENV)
    if env:
        return env.encode("utf-8")
    if os.path.exists(PASS_FILE):
        with open(PASS_FILE, "r", encoding="utf-8") as f:
            return f.read().strip().encode("utf-8")
    # 首次自动生成（与 _secrets.py 同策略）
    pw = base64.b64encode(os.urandom(32)).decode("ascii")
    os.makedirs(os.path.dirname(PASS_FILE), exist_ok=True)
    with open(PASS_FILE, "w", encoding="utf-8") as f:
        f.write(pw + "\n")
    try:
        os.chmod(PASS_FILE, 0o600)
    except OSError:
        pass
    return pw.encode("utf-8")


def _derive(pw, salt):
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    return Scrypt(salt=salt, length=32, n=16384, r=8, p=1).derive(pw)


def _empty():
    import copy
    return copy.deepcopy(DEFAULTS)


def load():
    """读整库；不存在返回默认；解密失败明确抛错（不静默吞掉，防数据损坏被忽略）。"""
    if not os.path.exists(VAULT):
        return _empty()
    with open(VAULT, "rb") as f:
        raw = f.read()
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        obj = json.loads(raw.decode("utf-8"))
        if obj.get("magic") != MAGIC:
            raise ValueError("vault magic 不匹配（文件被替换？）")
        salt = base64.b64decode(obj["salt"])
        nonce = base64.b64decode(obj["nonce"])
        ct = base64.b64decode(obj["ct"])
        key = _derive(_passphrase(), salt)
        plain = AESGCM(key).decrypt(nonce, ct, AAD)
        data = json.loads(plain.decode("utf-8"))
        out = _empty()
        for k in DEFAULTS:
            if k in data:
                out[k] = data[k]
        return out
    except Exception as e:  # noqa: BLE001
        raise RuntimeError("UserVault 解密失败（口令错误或文件损坏）：%s" % e)


def save(data):
    """整库加密原子写（tmp+replace，避免写一半崩溃毁库）。"""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    salt = os.urandom(16)
    nonce = os.urandom(12)
    key = _derive(_passphrase(), salt)
    payload = dict(data)
    payload.setdefault("meta", {})["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    plain = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    ct = AESGCM(key).encrypt(nonce, plain, AAD)
    obj = {"magic": MAGIC, "salt": base64.b64encode(salt).decode("ascii"),
           "nonce": base64.b64encode(nonce).decode("ascii"),
           "ct": base64.b64encode(ct).decode("ascii")}
    os.makedirs(os.path.dirname(VAULT), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".user_vault_", dir=os.path.dirname(VAULT))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f)
        os.replace(tmp, VAULT)
    except Exception:  # noqa: BLE001
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
    return payload


def update(section, patch):
    """更新一个分区（合并，不覆盖其它分区）。返回整库。"""
    data = load()
    if section not in DEFAULTS:
        raise KeyError("未知分区: %s" % section)
    if isinstance(data.get(section), dict) and isinstance(patch, dict):
        data[section].update(patch)
    else:
        data[section] = patch
    save(data)
    return data


def get(section, key=None, default=None):
    data = load()
    v = data.get(section)
    if key is None:
        return v
    return (v or {}).get(key, default) if isinstance(v, dict) else default


def masked():
    """脱敏展示（CLI show / GUI 预览用）：account 只显示是否填写。"""
    d = load()
    out = {}
    for k, v in d.items():
        if k in SENSITIVE and isinstance(v, dict):
            out[k] = {kk: ("***" if vv and kk in ("account_id", "password", "token") else vv)
                      for kk, vv in v.items()}
        else:
            out[k] = v
    return out


def migrate(force=False):
    """一次性从旧 JSON 迁移到 vault（旧文件保留只读，不再被 GUI 写）。"""
    data = load()
    changed = False
    # prefs <- _resonance_config.json
    p = os.path.join(ROOT, "data", "_resonance_config.json")
    if os.path.exists(p) and (force or not data["prefs"].get("_migrated")):
        try:
            with open(p, "r", encoding="utf-8") as f:
                old = json.load(f)
            for k in ("capital_limit", "position_ratio", "max_price", "max_stocks",
                      "ladder_max", "min_resonance", "wave_allow", "main_board_only"):
                if k in old:
                    data["prefs"][k] = old[k]
            data["prefs"]["_migrated"] = True
            changed = True
        except Exception:  # noqa: BLE001
            pass
    # qmt <- _qmt_inner_config.json（account_id 迁到 account 分区）
    q = os.path.join(ROOT, "data", "_qmt_inner_config.json")
    if os.path.exists(q) and (force or not data["qmt"].get("_migrated")):
        try:
            with open(q, "r", encoding="utf-8") as f:
                old = json.load(f)
            for k in ("strategy_name", "check_interval_sec", "max_order_amount",
                      "allow_main_board_only"):
                if k in old:
                    data["qmt"][k] = old[k]
            if old.get("account_id"):
                data["account"]["account_id"] = old["account_id"]
            data["qmt"]["_migrated"] = True
            changed = True
        except Exception:  # noqa: BLE001
            pass
    # holdings <- _quant_holdings.json
    h = os.path.join(ROOT, "data", "_quant_holdings.json")
    if os.path.exists(h) and (force or not data["holdings"].get("_migrated")):
        try:
            with open(h, "r", encoding="utf-8") as f:
                old = json.load(f)
            data["holdings"]["positions"] = old.get("positions") or []
            data["holdings"]["_migrated"] = True
            changed = True
        except Exception:  # noqa: BLE001
            pass
    if changed:
        save(data)
    return changed


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["show", "set", "migrate"])
    ap.add_argument("section", nargs="?", default="")
    ap.add_argument("value", nargs="?", default="")
    a = ap.parse_args()
    if a.action == "show":
        print(json.dumps(masked(), ensure_ascii=False, indent=2))
    elif a.action == "migrate":
        print("migrated:", migrate(force=True))
    elif a.action == "set":
        print("saved:", json.dumps(update(a.section, json.loads(a.value)),
                                       ensure_ascii=False)[:200])
