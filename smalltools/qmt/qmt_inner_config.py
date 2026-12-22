# -*- coding: utf-8 -*-
"""QMT 内置 Python 桥接配置 + 指令文件（2026-11-18）。

架构（为什么这样设计）：
  QMT 内置策略运行在 QMT 客户端自己的 Python 进程里（ContextInfo/passorder），
  无法 import 我们的 smalltools 模块。因此用**文件桥接**：
    PC exe/GUI（共振交易控制台）→ 写 data/qmt_bridge/orders.json
    QMT 内置策略（run_time 定时）→ 读 orders.json → passorder → 写 fills.json
    PC exe/GUI → 读 fills.json 显示成交
  用户信息只存**非敏感项**（资金账号/QMT_PATH/策略名），
  **绝不存密码**——QMT 客户端已登录，内置策略只需 accid + set_account。

配置文件：data/qmt_inner_config.json
"""
from __future__ import print_function
import json
import os
import sys
import tempfile
import time

# 2026-12-02：搬到 qmt/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT
try:
    from util import bootstrap as _bootstrap
    ROOT = _bootstrap.repo_root()
except Exception:  # noqa: BLE001
    pass
CFG_PATH = os.path.join(ROOT, "data", "qmt_inner_config.json")
BRIDGE_DIR = os.path.join(ROOT, "data", "qmt_bridge")
ORDERS_PATH = os.path.join(BRIDGE_DIR, "orders.json")
FILLS_PATH = os.path.join(BRIDGE_DIR, "fills.json")

DEFAULTS = {
    "enabled": False,           # 总开关（默认关）
    "account_id": "",           # 资金账号（用户从 UI 输入；QMT 客户端内可见）
    "qmt_path": "",             # QMT 安装路径（可选，内置策略通常不需要）
    "strategy_name": "StockAnalysisResonance",  # passorder 的 strategyName（追踪来源）
    "check_interval_sec": 10,   # QMT 内置策略轮询 orders.json 间隔
    "max_order_amount": 30000,  # 单轮最大金额（与半仓 25000 呼应）
    "allow_main_board_only": True,  # 主板限制
    "sim_account": False,          # 当前登录的是否模拟账号；2026-12-22 用户确认 910900002205 为实盘账户 → 默认 False(fail-safe)
    "note": "只存非敏感信息；密码不落盘，由 QMT 客户端登录态提供",
}


def _atomic_write(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="_qmt_", suffix=".json", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
        # 2026-12-07：QMT 策略进程也在写 orders.json，Windows 上目标被占用时
        # os.replace 会瞬发 WinError 5；重试 6 次（累计 ~3s）而不是让心跳续期整体失败。
        last = None
        for _i in range(6):
            try:
                os.replace(tmp, path)
                return
            except PermissionError as e:
                last = e
                time.sleep(0.2 * (_i + 1))
        if last is not None:
            raise last
    except Exception:  # noqa: BLE001
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def load():
    cfg = dict(DEFAULTS)
    try:
        with open(CFG_PATH, "r", encoding="utf-8") as f:
            u = json.load(f)
        if isinstance(u, dict):
            for k in DEFAULTS:
                if k in u:
                    cfg[k] = u[k]
    except Exception:  # noqa: BLE001
        pass
    # 2026-11-18 用户Q7：统一加密库为权威源（account_id 存 account 分区，其余存 qmt 分区）
    # 2026-11-19 审查修：vault 不存在时不用其默认值覆盖旧 JSON（换机保护）
    try:
        from util import user_vault as _UV 
        if os.path.exists(_UV.VAULT):
            qv = _UV.get("qmt") or {}
            av = _UV.get("account") or {}
            for k in DEFAULTS:
                if k == "account_id":
                    if av.get("account_id"):
                        cfg[k] = av["account_id"]
                elif k in qv and not k.startswith("_"):
                    cfg[k] = qv[k]
    except Exception:  # noqa: BLE001
        pass
    return cfg


def save(patch):
    cfg = load()
    if isinstance(patch, dict):
        for k in DEFAULTS:
            if k in patch and k != "note":
                cfg[k] = patch[k]
    _atomic_write(CFG_PATH, cfg)
    # 同步写加密库（GUI/QMT/执行器同一份）
    try:
        from util import user_vault as _UV 
        _UV.update("qmt", {k: v for k, v in cfg.items()
                           if k in DEFAULTS and k != "account_id"})
        if cfg.get("account_id"):
            _UV.update("account", {"account_id": cfg["account_id"]})
    except Exception:  # noqa: BLE001
        pass
    return cfg


HEARTBEAT_PATH = os.path.join(BRIDGE_DIR, "live_heartbeat.json")
CANCEL_PATH = os.path.join(BRIDGE_DIR, "cancel_orders.json")
TOKEN_TTL_SEC = 30


def _hmac_key():
    """HMAC 密钥来自 .secret_pass（与 UserVault 同一口令源），QMT 端需部署同值。"""
    import hashlib
    try:
        p = os.path.join(ROOT, "AutoQuant", ".secret_pass")
        if os.path.exists(p):
            return hashlib.sha256(open(p, "rb").read().strip()).digest()
    except Exception:  # noqa: BLE001
        pass
    return hashlib.sha256(b"NO_SECRET_PASS_CONFIGURED").digest()


def live_token(period=None):
    """PC 侧签发的令牌（2026-11-19 加固）：
    HMAC-SHA256 签名 + 时间戳，QMT 端验签（无法自造）；30秒过期；闸关闭即时心跳撤回。

    2026-12-22 用户确认账号 910900002205 为**实盘账户**：
      - 不再有 sim_account 旁路（哪怕配置误标 sim_account=true 也不再凭它放行）；
      - token 只在 TRADE_LIVE 总闸开启 且 桥接启用/账号已填 时签发；
      - period 指定时额外要求该周期开关（LIVE_SHORT/MID/LONG/FUND）为开；
      - 非周期订单（止损/解套/反T/共振等）只需要总闸（具体个股由 mode/手动开关控制）。
    """
    import hashlib
    import hmac as _hmac
    try:
        from live import live_trade_switch as lts
        if period is not None:
            ok, _ = lts.should_live_period(period)
        else:
            ok, _ = lts.should_live_non_period()
    except Exception:  # noqa: BLE001
        ok = False
    cfg = load()
    sim_account = bool(cfg.get("sim_account", False))
    # 闸关闭 → 立刻写撤单心跳（QMT 轮询检查），并返回空 token
    if not (ok and cfg.get("enabled") and cfg.get("account_id")):
        try:
            _atomic_write(HEARTBEAT_PATH, {"live": False, "ts": time.time()})
        except Exception:  # noqa: BLE001
            pass
        return ""
    ts = int(time.time())
    body = "%s|%s|%s" % (ts, cfg["account_id"], cfg["strategy_name"])
    key = _hmac_key()
    sig = _hmac.new(key, body.encode("utf-8"), hashlib.sha256).hexdigest()
    # 2026-11-19：把 HMAC 密钥落到桥接目录，供 QMT 内置策略验签（QMT 无法 import 本模块）
    try:
        os.makedirs(BRIDGE_DIR, exist_ok=True)
        with open(os.path.join(BRIDGE_DIR, "qmt_hmac.key"), "wb") as f:
            f.write(key)
    except Exception:  # noqa: BLE001
        pass
    try:
        hb = {"live": True, "ts": ts, "account": cfg["account_id"]}
        if sim_account:
            hb["sim"] = True
        _atomic_write(HEARTBEAT_PATH, hb)
        # QMT 端据此区分模拟/真单（真单写 sim=False，不再误标）
        _atomic_write(os.path.join(BRIDGE_DIR, "sim_mode.flag"), {"sim": bool(sim_account), "ts": ts})
    except Exception:  # noqa: BLE001
        pass
    return body + "|" + sig


def verify_token(token, expected_account=None, expected_strategy=None):
    """QMT 端可调用的验签（若 QMT 部署环境能 import 本模块）；返回 (ok, reason)。"""
    import hashlib
    import hmac as _hmac
    parts = str(token or "").split("|")
    if len(parts) != 4:
        return False, "token格式错误"
    ts, acc, st, sig = parts
    try:
        if abs(time.time() - float(ts)) > TOKEN_TTL_SEC:
            return False, "token过期(>%ds)" % TOKEN_TTL_SEC
    except Exception:  # noqa: BLE001
        return False, "token时间戳非法"
    body = "|".join(parts[:3])
    expect = _hmac.new(_hmac_key(), body.encode("utf-8"), hashlib.sha256).hexdigest()
    if not _hmac.compare_digest(sig, expect):
        return False, "签名不匹配(伪造?)"
    if expected_account and acc != expected_account:
        return False, "账号不匹配"
    if expected_strategy and st != expected_strategy:
        return False, "策略名不匹配"
    return True, "OK"


def write_orders(orders, meta=None, live=False):
    """PC 侧写指令文件（2026-12-22 实盘账户 + 四周期开关强制闸）。

    只有 live=True 且 TRADE_LIVE 总闸开 + 桥接启用 + 账号已填 才写真单指令；
    逐单校验：
      · 带 period 的订单（四周期新开仓买单）→ 必须该周期开关=1；
      · 非周期订单（止损/解套/反T/共振等）→ 默认打开，仅受总闸约束；
      · 实盘账号(sim_account=false) 只接受显式 sim=False 的单，模拟标记单一律丢弃；
    任一不满足 → 该单被剔除；全被剔除时 orders=[] 且 token 不签发。
    code 转成 QMT 的 XXXXXX.SH/SZ。"""
    # 2026-11-19：统一走 instrument.to_xt 单一事实源。
    # 旧简单规则（首位6/9→SH）会把可转债 110xxx/113xxx（应 SH）误判成 SZ、
    # 把 12xxxx 深债判对但 11xxxx 沪债判错；完整版 QMT 报单前必须修，否则发到错误市场。
    try:
        import sys as _sys
        if ROOT not in _sys.path:
            _sys.path.insert(0, ROOT)
        from core.trading.instrument import to_xt as _to_xt
    except ImportError:
        def _to_xt(c):
            c = str(c or "")
            if "." in c:
                return c
            d = "".join(ch for ch in c if ch.isdigit())[-6:]
            return d + "." + ("SH" if d[0] in "69" else "BJ" if d[0] in "48" else "SZ")

    def qmt_code(c):
        c = str(c or "")
        if "." in c and c.split(".")[-1].upper() in ("SH", "SZ", "BJ"):
            return c.split(".")[0] + "." + c.split(".")[-1].upper()
        xt = _to_xt(c)          # 600000.SH 形态
        return xt if xt else c
    meta = dict(meta or {})
    _sim_account = bool(load().get("sim_account", False))

    def _order_allowed(o):
        if _sim_account and False:
            pass
        # 实盘账号：只接受显式 sim=False 的单
        if not _sim_account and o.get("sim") is not False:
            return False, "实盘账号只接受 sim=False 的单"
        try:
            from live import live_trade_switch as lts
            p = o.get("period") or meta.get("period")
            if o.get("side", "buy") == "buy" and p is not None:
                ok, why = lts.should_live_period(p)
            else:
                ok, why = lts.should_live_non_period()
            return ok, why
        except Exception as e:  # noqa: BLE001
            return False, "闸门检查失败: %s" % str(e)[:80]

    filtered, dropped = [], []
    for o in (orders or []):
        ok, why = _order_allowed(o)
        if ok:
            filtered.append(o)
        else:
            dropped.append({"id": o.get("id"), "code": o.get("code"),
                           "period": o.get("period") or meta.get("period"), "why": why})
    orders = filtered
    token = live_token() if (live and orders) else ""
    _meta = dict(meta, live=bool(live and token), token=token,
                 sim=bool(_sim_account))
    if dropped:
        _meta["dropped"] = dropped[:20]
    # 2026-11-23 P1-5：每笔订单带 ts（QMT侧据此拒绝跨日旧单，防重启重放）
    _now = time.strftime("%Y-%m-%d %H:%M:%S")
    payload = {
        "updated": _now,
        "meta": _meta,
        "orders": ([dict(o, qmt_code=qmt_code(o.get("code")), consumed=False,
                         ts=o.get("ts") or _now)
                    for o in orders] if (live and token) else []),
    }
    _atomic_write(ORDERS_PATH, payload)
    return payload


def refresh_orders_meta():
    """只续期 orders.json 的 meta（重新签发 token + 刷新 30s 心跳），**不动 orders/consumed**。

    2026-12-06 实测：QMT 极简版 `resonance_poll` 实际间隔被「全历史导出 + 竞价全推」
    拖到 65~76s，而心跳/token TTL 只有 30s → 一次性 `write_orders` 签发的 token
    在 QMT 下一轮读到之前必然过期，QMT 每轮写 `BLOCKED(>30s)`、passorder 永远 0。
    强制选择推送后用本函数每 8s 续期一次直到订单被消费；live/HMAC/账号三闸不变，
    绝不因为续期而放宽 fail-closed。
    """
    try:
        doc = json.load(open(ORDERS_PATH, encoding="utf-8"))
    except Exception:
        return False
    meta = doc.get("meta") or {}
    if not meta.get("live"):
        return False
    token = live_token()
    if not token:
        return False
    # 2026-12-07：读-改-写竞态修复。QMT 写 consumed=True 也是整文件读改写，
    # 旧版「二次读之后直接写」存在把 consumed 覆盖回 False 的窗口 → 同一笔被重复 passorder。
    # 改为写前再读一次比对 orders，未变才落盘；最多重试 3 次，仍冲突就放弃本轮续签
    # （8s 后下一轮再来，绝不因为续签而放宽任何安全闸）。
    for _try in range(3):
        try:
            latest = json.load(open(ORDERS_PATH, encoding="utf-8"))
        except Exception:
            latest = {}
        orders_now = latest.get("orders", doc.get("orders"))
        doc["orders"] = orders_now
        meta["live"] = True
        meta["token"] = token
        doc["meta"] = meta
        doc["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
        try:
            chk = json.load(open(ORDERS_PATH, encoding="utf-8")).get("orders")
        except Exception:
            chk = orders_now
        if chk == orders_now:
            _atomic_write(ORDERS_PATH, doc)
            return True
        time.sleep(0.05)
    return False


def write_cancels(remarks, ts=None):
    """写撤单请求到桥接目录（2026-11-20），QMT 策略 process_cancels 消费。

    remarks: user_order_id 列表（下单时的 B|/BS|... 标记）。
    已 consumed 的请求会保留，QMT 端跳过；新请求追加。
    """
    ts = ts or time.time()
    doc = {"ts": ts, "cancels": [{"remark": str(r), "consumed": False} for r in remarks]}
    _atomic_write(CANCEL_PATH, doc)
    return doc


def read_fills(since_ts=0):
    """PC 侧读 QMT 回写的成交/状态。"""
    try:
        with open(FILLS_PATH, "r", encoding="utf-8") as f:
            d = json.load(f)
        fills = d.get("fills") or []
        return [x for x in fills if float(x.get("ts_epoch", 0)) >= since_ts]
    except Exception:  # noqa: BLE001
        return []


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", nargs="*", default=[])
    a = ap.parse_args()
    if a.set:
        patch = {}
        for kv in a.set:
            if "=" in kv:
                k, v = kv.split("=", 1)
                if k in DEFAULTS and k != "note":
                    if k in ("enabled", "allow_main_board_only"):
                        patch[k] = v.lower() in ("1", "true", "yes")
                    elif k in ("check_interval_sec", "max_order_amount"):
                        patch[k] = float(v)
                    else:
                        patch[k] = v
        print(json.dumps(save(patch), ensure_ascii=False, indent=2))
    else:
        print(json.dumps(load(), ensure_ascii=False, indent=2))
        print("bridge dir:", BRIDGE_DIR)
