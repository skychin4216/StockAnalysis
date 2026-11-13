# -*- coding: utf-8 -*-
"""实盘交易安全层（2026-11-11 用户口径「防止黑客，做好安全检测」）。

## 威胁模型
  · 远程面板 / HTTP 服务被未授权调用 → 直接下真单
  · 重放攻击（截获一条下单请求反复发）
  · 重复点击 / 守护重跑导致重复报单
  · 参数被放大（超大数量 / 超高价格 / 高频刷单）
  · 事后篡改订单日志掩盖痕迹

## 五道闸（下单前 `authorize()` 逐条硬校验）
  ① 白名单：证券类型 + 代码（默认只许 stock/etf/convertible_bond/bj_stock）
  ② 限额：单笔数量 / 单笔金额 / 日累计笔数 / 日累计金额 / 最小间隔
  ③ HMAC-SHA256 + 时间戳窗口 + nonce 重放检测（配了 token 时强制验签）
  ④ 幂等键 client_id 去重（24h）
  ⑤ 审计哈希链：每条记录含 prev_hash，事后 `verify_chain()` 可检出篡改

## 密钥
  环境变量 `TRADE_TOKEN`，或 `data/trade_token.key`（**不进版本库**）。
  没配 token 时只允许**本机调用**并标记 `unsigned_local`，仍保留 ①②④⑤。
  要强制所有订单验签：设 `TRADE_REQUIRE_SIGN=1`。

用法：
    python -m core.trading.security --audit       # 安全检测报告
    python -m core.trading.security --verify      # 审计链完整性
    python -m core.trading.security --genkey      # 生成 32 字节密钥
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import secrets
import sys
import time
from typing import Optional

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_DATA = os.path.join(_ROOT, "data")
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

CFG = os.path.join(_DATA, "trade_security.json")
TOKEN_FILE = os.path.join(_DATA, "trade_token.key")
NONCE_FILE = os.path.join(_DATA, "_trade_nonce.json")
IDEMPOTENCY_FILE = os.path.join(_DATA, "_trade_idempotency.json")
AUDIT_FILE = os.path.join(_DATA, "_trade_audit.jsonl")
GUARD_FILE = os.path.join(_DATA, "trade_guard.json")

DEFAULTS = {
    "allowed_kinds": ["stock", "etf", "convertible_bond", "bj_stock"],
    "code_whitelist": [],              # 非空时只允许这些代码
    "max_qty_per_order": 100000,
    "max_amount_per_order": 500000.0,
    "max_orders_per_day": 50,
    "max_amount_per_day": 2000000.0,
    "min_interval_sec": 1.0,
    "timestamp_window_sec": 300,
    "require_signature": None,         # None=有 token 才强制
}


def _load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:                                        # noqa: BLE001
        return default


def _save(path, obj):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError:
        pass


def token() -> str:
    t = (os.environ.get("TRADE_TOKEN") or "").strip()
    if t:
        return t
    try:
        with open(TOKEN_FILE, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def canonical(obj) -> str:
    """稳定序列化（键排序 + 无空格），签名与哈希链共用。"""
    return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), default=str)


def sign(payload: dict, nonce: str = "", ts: int = 0, secret: str = "") -> str:
    """生成 HMAC-SHA256 签名（供调用方构造订单）。"""
    body = canonical({"payload": payload, "nonce": nonce, "ts": int(ts)})
    return hmac.new((secret or token()).encode("utf-8"),
                    body.encode("utf-8"), hashlib.sha256).hexdigest()


class TradeSecurity:
    """下单前鉴权 + 事后审计。所有失败抛 PermissionError（绝不静默放行）。"""

    def __init__(self, cfg: Optional[dict] = None):
        d = dict(DEFAULTS)
        d.update(_load(CFG, {}) or {})
        if cfg:
            d.update(cfg)
        self.cfg = d
        self._tok = token()
        self._require_sig = d.get("require_signature")
        if self._require_sig is None:
            self._require_sig = bool(self._tok) or os.environ.get("TRADE_REQUIRE_SIGN") == "1"
        self._nonces = _load(NONCE_FILE, {}) or {}
        self._idem = _load(IDEMPOTENCY_FILE, {}) or {}
        self._daily = _load(os.path.join(_DATA, "_trade_daily.json"), {}) or {}
        self._last_ts = 0.0

    # ── ① 白名单 ──────────────────────────────────────────────────────
    def _whitelist(self, o):
        kind = str(o.get("kind") or "")
        code = str(o.get("code") or "")
        if kind not in self.cfg["allowed_kinds"]:
            raise PermissionError("证券类型不在白名单: %s" % kind)
        if not code or len(code) < 8:
            raise PermissionError("代码格式非法（需 600000.SH 形态）: %s" % code)
        wl = self.cfg.get("code_whitelist") or []
        if wl and code not in wl:
            raise PermissionError("代码不在允许清单: %s" % code)

    # ── ② 限额 ────────────────────────────────────────────────────────
    def _limits(self, o):
        qty = int(o.get("qty") or 0)
        price = float(o.get("price") or 0)
        amount = qty * price
        if qty <= 0 or qty > int(self.cfg["max_qty_per_order"]):
            raise PermissionError("单笔数量 %d 超限" % qty)
        if amount > float(self.cfg["max_amount_per_order"]):
            raise PermissionError("单笔金额 %.2f 超限" % amount)
        now = time.time()
        if self._last_ts and now - self._last_ts < float(self.cfg["min_interval_sec"]):
            raise PermissionError("下单频率过高（<%.1fs）" % self.cfg["min_interval_sec"])
        day = time.strftime("%Y-%m-%d")
        cur = self._daily.get(day) or {"n": 0, "amount": 0.0}
        if cur["n"] + 1 > int(self.cfg["max_orders_per_day"]):
            raise PermissionError("当日下单笔数超限")
        if cur["amount"] + amount > float(self.cfg["max_amount_per_day"]):
            raise PermissionError("当日累计金额超限")
        self._daily[day] = {"n": cur["n"] + 1, "amount": cur["amount"] + amount}
        self._last_ts = now
        _save(os.path.join(_DATA, "_trade_daily.json"), self._daily)

    # ── ③ HMAC / 时间戳 / nonce ───────────────────────────────────────
    def _auth(self, o):
        nonce = str(o.get("nonce") or "")
        ts = int(o.get("ts") or 0)
        sig = str(o.get("signature") or "")
        if self._require_sig:
            if not self._tok:
                raise PermissionError("已启用验签但无 TRADE_TOKEN / trade_token.key")
            if not nonce or not ts or not sig:
                raise PermissionError("缺签名要素（signature/nonce/ts）")
            if abs(time.time() - ts) > int(self.cfg["timestamp_window_sec"]):
                raise PermissionError("时间戳超出允许窗口（重放？）")
            if nonce in self._nonces:
                raise PermissionError("nonce 重放")
            payload = {k: o.get(k) for k in
                       ("code", "kind", "side", "qty", "price", "client_id")}
            expect = sign(payload, nonce, ts, self._tok)
            if not hmac.compare_digest(sig, expect):
                raise PermissionError("HMAC 签名不匹配")
            self._nonces[nonce] = int(time.time())
        elif nonce and nonce in self._nonces:
            raise PermissionError("nonce 重放")
        # nonce 保留 24h，防集合无限膨胀
        cut = time.time() - 86400
        self._nonces = {k: v for k, v in self._nonces.items() if v > cut}
        if nonce:
            self._nonces[nonce] = int(time.time())
        _save(NONCE_FILE, self._nonces)

    # ── ④ 幂等 ────────────────────────────────────────────────────────
    def _idempotency(self, o):
        cid = str(o.get("client_id") or "")
        if not cid:
            return
        if cid in self._idem:
            raise PermissionError("重复订单（幂等键 %s 已下过）" % cid)
        self._idem[cid] = int(time.time())
        cut = time.time() - 86400
        self._idem = {k: v for k, v in self._idem.items() if v > cut}
        _save(IDEMPOTENCY_FILE, self._idem)

    def authorize(self, order: dict) -> dict:
        """五道闸全过才返回；任一不过抛 PermissionError。"""
        self._whitelist(order)
        self._limits(order)
        self._auth(order)
        self._idempotency(order)
        self.audit({"event": "authorize", "code": order.get("code"),
                    "side": order.get("side"), "qty": order.get("qty"),
                    "signature_mode": "hmac" if self._require_sig else "unsigned_local"})
        return {"ok": True,
                "signature_mode": "hmac" if self._require_sig else "unsigned_local"}

    # ── ⑤ 审计哈希链 ─────────────────────────────────────────────────
    @staticmethod
    def _last_hash() -> str:
        last = ""
        try:
            with open(AUDIT_FILE, encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        last = (json.loads(line) or {}).get("hash") or last
        except (OSError, ValueError):
            pass
        return last

    def audit(self, event: dict) -> dict:
        rec = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"),
               "ts_epoch": int(time.time()), "event": event}
        rec["prev_hash"] = self._last_hash()
        rec["hash"] = hashlib.sha256(
            (rec["prev_hash"] + canonical(rec)).encode("utf-8")).hexdigest()
        try:
            os.makedirs(_DATA, exist_ok=True)
            with open(AUDIT_FILE, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except OSError:
            pass
        return rec

    @staticmethod
    def verify_chain() -> dict:
        """重算整条哈希链，检出任何篡改 / 删除。"""
        prev, n, bad = "", 0, []
        try:
            with open(AUDIT_FILE, encoding="utf-8") as f:
                lines = f.readlines()
        except OSError:
            return {"ok": True, "n": 0, "note": "尚无审计记录"}
        for i, line in enumerate(lines):
            if not line.strip():
                continue
            try:
                r = json.loads(line)
            except ValueError:
                bad.append("第%d行 JSON 损坏" % (i + 1))
                continue
            if r.get("prev_hash") != prev:
                bad.append("第%d行 prev_hash 断裂" % (i + 1))
            body = {k: v for k, v in r.items() if k != "hash"}
            calc = hashlib.sha256(
                (r.get("prev_hash", "") + canonical(body)).encode("utf-8")).hexdigest()
            if calc != r.get("hash"):
                bad.append("第%d行 内容被篡改" % (i + 1))
            prev = r.get("hash") or ""
            n += 1
        return {"ok": not bad, "n": n, "violations": bad[:20]}


def security_audit() -> dict:
    """安全检测报告（可离线跑，供 UI / 守护自检）。"""
    findings = []

    def add(level, msg):
        findings.append({"level": level, "msg": msg})

    t = token()
    if not t:
        add("WARN", "未配置 TRADE_TOKEN / trade_token.key → 当前只能本机 unsigned 下单")
    elif len(t) < 32:
        add("HIGH", "交易密钥长度 %d < 32，强度不足" % len(t))
    else:
        add("OK", "交易密钥已配置（长度 %d）" % len(t))
    if os.environ.get("TRADE_LIVE") == "1":
        add("WARN", "TRADE_LIVE=1 已开启真实报单，确认是本人操作")
    else:
        add("OK", "TRADE_LIVE≠1，交易通道处于 dry_run")
    if os.path.isfile(GUARD_FILE):
        g = _load(GUARD_FILE, {}) or {}
        add("OK" if g.get("enabled") else "WARN",
            "trade_guard.json %s（maxOrderQty=%s dailyMaxOrders=%s）"
            % ("启用" if g.get("enabled") else "未启用",
               g.get("maxOrderQty"), g.get("dailyMaxOrders")))
    else:
        add("WARN", "data/trade_guard.json 缺失（风控闸门未配置）")
    # CORS 收敛检查
    wide = []
    base = os.path.join(_ROOT, "AutoQuant", "autoquant")
    for root, _dirs, files in os.walk(base):
        for fn in files:
            if not fn.endswith(".py"):
                continue
            p = os.path.join(root, fn)
            try:
                s = open(p, encoding="utf-8", errors="ignore").read()
            except OSError:
                continue
            # 逐行判定，避免把文档里提到 `*` 的文件误报成通配
            for ln in s.splitlines():
                if ("Access-Control-Allow-Origin" in ln
                        and ('"*"' in ln or "'*'" in ln)):
                    wide.append(os.path.relpath(p, _ROOT))
                    break
    if wide:
        add("HIGH", "存在 CORS 通配 `*`：%s" % ", ".join(wide[:5]))
    else:
        add("OK", "未发现 CORS 通配来源")
    # 硬编码密钥扫描
    leaks = []
    for root, _dirs, files in os.walk(os.path.join(_ROOT, "core")):
        for fn in files:
            if not fn.endswith(".py"):
                continue
            p = os.path.join(root, fn)
            try:
                s = open(p, encoding="utf-8", errors="ignore").read()
            except OSError:
                continue
            for kw in ("secret_id=", "secret_key=", "api_key="):
                if kw in s and "os.environ" not in s:
                    leaks.append(os.path.relpath(p, _ROOT))
                    break
    if leaks:
        add("HIGH", "疑似硬编码密钥: %s" % ", ".join(leaks[:5]))
    else:
        add("OK", "core 下未发现硬编码云密钥")
    chain = TradeSecurity.verify_chain()
    add("OK" if chain["ok"] else "HIGH",
        "审计哈希链 %d 条，%s" % (chain["n"], "完整" if chain["ok"] else "被篡改"))
    try:
        from core.algorithms.boll_signal import security_scan
        bb = security_scan()
        add("OK" if bb["ok"] else "HIGH",
            "BB 信号零外部 API 自检：%s" % ("通过" if bb["ok"] else bb["violations"]))
    except Exception as e:                                       # noqa: BLE001
        add("WARN", "BB 安全自检未跑到: %s" % e)
    n_high = sum(1 for f in findings if f["level"] == "HIGH")
    return {"ok": n_high == 0, "n_high": n_high,
            "findings": findings,
            "capabilities": ["whitelist", "limits", "hmac+nonce+ts",
                             "idempotency", "audit_hash_chain"]}


def main() -> int:
    ap = argparse.ArgumentParser(description="实盘交易安全检测")
    ap.add_argument("--audit", action="store_true")
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--genkey", action="store_true")
    a = ap.parse_args()
    if a.genkey:
        os.makedirs(_DATA, exist_ok=True)
        key = secrets.token_hex(32)
        with open(TOKEN_FILE, "w", encoding="utf-8") as f:
            f.write(key)
        print("已生成 %s（64 位十六进制，请勿提交版本库）" % TOKEN_FILE)
        return 0
    if a.verify:
        print(json.dumps(TradeSecurity.verify_chain(), ensure_ascii=False, indent=2))
        return 0
    print(json.dumps(security_audit(), ensure_ascii=False, indent=2))
    return 0 if security_audit()["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
