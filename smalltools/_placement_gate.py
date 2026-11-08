# -*- coding: utf-8 -*-
"""事件拦截闸（2026-10-31）：定增计划等「一票否决」事件，可扩展。

用户口径：「如果是有定增计划，则直接拦截；后续可以扩展（集成到现有 pipeline）」。
所以这里做成**通用事件表 + 类型开关**，不写死「定增」一个词：
定增 / 减持 / 问询函 / 立案调查 / 退市风险 / 商誉爆雷 … 都只是 `type` 的不同取值。

## 数据文件（唯一事实源，可被脚本/人工/外部接口刷新）
`data/_placement_plan.json`
```json
{
  "updated": "2026-10-31",
  "default_days": 180,
  "rules": [
    {"code": "sh600141", "type": "定增", "date": "2026-09-20", "days": 180,
     "note": "定增预案 30 亿，摊薄 8%", "block": true}
  ]
}
```
- `days` 缺省用 `default_days`；超过窗口自动失效（避免永久拉黑）。
- `block=false` 可降级为「只记提示不拦截」（用于观察期类型）。

## 接入点
- PC/exe：`app/src/main/assets/usecases/usecase_pipeline.py` 的 `generate_orders`
  在 ST 剔除之后、三重拦截之前调用 `hit()` → 命中即 `continue`（全部 usecase 生效）。
- APK：`PlacementGate.kt`（读 filesDir/placement_plan.json，同结构）+ `OrderGenerationNode`。

## 为什么放 generate_orders 而不是新增 DAG 节点
顶背离（`_top_divergence`）也是这么做的：**一处改动，12 条三态链 + ETF + 资金流全部生效**，
不必逐个 XML 改边；将来若要单独成节点，再包一层 `@register("placement_block")` 即可。
"""
from __future__ import annotations

import datetime
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PLAN_JSON = os.path.join(ROOT, "data", "_placement_plan.json")
# PC→APK 通道（2026-10-31）：上传后手机「远程控制 → 事件拦截表」拉取，
# 落 filesDir/placement_plan.json 供 PlacementGate.kt 下单前拦截。可用 cloud_sync.placement_key 覆盖。
UPLOAD_KEY = "stockanalysis/quant/placement_plan.json"

_CACHE = {"mtime": None, "rules": [], "default_days": 180}


def _today():
    return datetime.date.today()


def load(force=False):
    """读规则（按 mtime 缓存，改文件即时生效）。"""
    try:
        mt = os.path.getmtime(PLAN_JSON)
    except OSError:
        _CACHE["rules"] = []
        return _CACHE
    if not force and _CACHE["mtime"] == mt:
        return _CACHE
    try:
        with open(PLAN_JSON, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    _CACHE["rules"] = [r for r in (d.get("rules") or []) if isinstance(r, dict)]
    try:
        _CACHE["default_days"] = int(d.get("default_days") or 180)
    except (TypeError, ValueError):
        _CACHE["default_days"] = 180
    _CACHE["mtime"] = mt
    return _CACHE


def _bare(code):
    c = str(code or "").strip().lower()
    for p in ("sh", "sz", "bj"):
        if c.startswith(p):
            return c[2:]
    return c[-6:] if len(c) >= 6 else c


def hit(code, asof=None, types=None):
    """命中返回规则 dict（含 age_days），否则 None。

    types：只关心某些类型（如 ("定增", "立案调查")），None = 全部 block 类型。
    """
    c = _bare(code)
    if not c:
        return None
    try:
        ref = datetime.date.fromisoformat(str(asof)[:10]) if asof else _today()
    except (TypeError, ValueError):
        ref = _today()
    st = load()
    for r in st["rules"]:
        if _bare(r.get("code")) != c:
            continue
        if not bool(r.get("block", True)):
            continue
        if types and str(r.get("type")) not in types:
            continue
        try:
            d0 = datetime.date.fromisoformat(str(r.get("date"))[:10])
        except (TypeError, ValueError):
            continue
        age = (ref - d0).days
        try:
            days = int(r.get("days") or st["default_days"])
        except (TypeError, ValueError):
            days = st["default_days"]
        if age < 0:            # 未来日期（公告日填错）也按有效处理
            age = 0
        if age <= days:
            out = dict(r)
            out["age_days"] = age
            return out
    return None


def describe(rule):
    """一行话术（推送/日志复用）。"""
    if not rule:
        return ""
    t = rule.get("type") or "事件"
    return "%s（%s，第 %s 天）%s" % (
        t, str(rule.get("date") or "")[:10], rule.get("age_days", "?"),
        ("：" + str(rule.get("note"))) if rule.get("note") else "")


def all_hits(asof=None):
    st = load()
    out = []
    for r in st["rules"]:
        h = hit(r.get("code"), asof)
        if h:
            out.append(h)
    return out


def upload(log=None):
    """把 data/_placement_plan.json PUT 到 COS（PC → APK `PlacementGate`，2026-10-31）。

    手机端「远程控制 → PC→APK 下载 → 事件拦截表」拉取后落
    `filesDir/placement_plan.json`，下单前据此拦单。
    """
    log = log or (lambda s: None)
    if not os.path.exists(PLAN_JSON):
        log("  事件表不存在（先写 data/_placement_plan.json）")
        return False
    try:
        from cos_utils import load_cloud_config, request, configured
    except Exception as e:  # noqa: BLE001
        log("  cos_utils 不可用: %s" % e)
        return False
    cfg = load_cloud_config()
    if not configured(cfg):
        log("  云端未配置（跳过上传，本地文件已保留）")
        return False
    try:
        body = open(PLAN_JSON, "rb").read()
        key = (cfg.get("placement_key") or UPLOAD_KEY).lstrip("/")
        status, _, resp = request(
            cfg["secret_id"], cfg["secret_key"], cfg["bucket"], cfg["region"],
            "put", "/" + key,
            http_headers={"content-type": "application/json"}, body=body)
    except Exception as e:  # noqa: BLE001
        log("  上传异常: %s %s" % (type(e).__name__, e))
        return False
    if status == 200:
        log("  事件拦截表已上传 ✓ %s/%s (%d KB)" % (cfg["bucket"], key, len(body) // 1024))
        return True
    log("  上传失败 HTTP %s: %s" % (status, resp.decode("utf-8", "replace")[:300]))
    return False


if __name__ == "__main__":
    import sys
    a = sys.argv[1:] or []
    if a and a[0] == "--upload":
        upload(log=print)
    elif a and a[0] not in ("--list",):
        h = hit(a[0], a[1] if len(a) > 1 else None)
        print(describe(h) if h else "未命中（可买）")
    else:
        hs = all_hits()
        print("当前生效拦截 %d 条：" % len(hs))
        for h in hs:
            print("  %s %s %s" % (h.get("code"), h.get("type"), describe(h)))
