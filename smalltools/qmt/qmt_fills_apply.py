# -*- coding: utf-8 -*-
"""QMT 成交回报 → qmt_live 持仓事实源 回写（2026-11-19）。

闭环（完整版 QMT 内置策略）：
  PC策略 candidates → QMT.write_orders(orders.json) → QMT内置策略 passorder
    → 成交回调写 fills.json(DEAL, 带 side/id) → **本模块** 回写 qmt_live 事实源
    → _qmt_live.merge_into_view() 合并进 PC 视图 → _notify_apk() 推 APK

此前 fills.json 只供 GUI「查看」，成交不会更新持仓——这是策略关联的关键缺口，本模块补上。

去重：按 (订单id 或 remark) 记入 data/_qmt_fills_applied.json，防 QMT 回调重放重复加仓。
买：加权成本 = (旧成本×旧量 + 成交价×成交量)/(旧量+成交量)；卖：减量，减到 0 则移除。
方向来源：fills.DEAL.side（B|S 前缀解析）；缺失时按 remark 关联同批 SENT 记录兜底。

CLI:
  python smalltools/qmt/qmt_fills_apply.py            # 处理未应用的 DEAL
  python smalltools/qmt/qmt_fills_apply.py --dry      # 只看不写
  python smalltools/qmt/qmt_fills_apply.py --selftest # mock 测试
"""
from __future__ import print_function
import datetime
import json
import os
import sys

# 2026-12-02：搬到 qmt/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT

APPLIED = os.path.join(ROOT, "data", "_qmt_fills_applied.json")
FILLS = os.path.join(ROOT, "data", "_qmt_bridge", "fills.json")
ORDERS = os.path.join(ROOT, "data", "_qmt_bridge", "orders.json")
WAVE_ACTIONS = os.path.join(ROOT, "data", "_records", "_wave_sell_actions.json")


def _take_wave_action(code):
    """读取并消费 wave 卖出动作标记（2 小时内有效，读完即删防重复）。"""
    try:
        d = _load(WAVE_ACTIONS, {}) or {}
        rec = d.get(code)
        if not rec:
            return None
        import time
        expired = time.time() - float(rec.get("ts") or 0) > 7200
        act = None if expired else rec.get("action")
        d.pop(code, None)
        _atomic(WAVE_ACTIONS, d)
        return act
    except Exception:  # noqa: BLE001
        return None


def _load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _atomic(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _sent_direction_map():
    """从 orders.json 的 SENT 记录建立 id→side 映射，供 DEAL 缺 side 时兜底。"""
    fills = _load(FILLS, {})
    m = {}
    for x in (fills.get("fills") or []):
        if x.get("status") == "SENT" and x.get("id") and x.get("side"):
            m[str(x["id"])] = str(x["side"])
    return m


def _parse_side(rid):
    """兼容真实单 B|/S| 与模拟单 BS|/SS| 前缀（2026-11-20）。"""
    r = str(rid or "")
    if r.startswith("BS|") or r.startswith("B|"):
        return "buy"
    if r.startswith("SS|") or r.startswith("S|"):
        return "sell"
    return ""


def apply(dry=False, log=None):
    """处理 fills.json 中未应用的 DEAL 回报，更新 qmt_live 事实源。"""
    from qmt import qmt_live as QL 
    fills = _load(FILLS, {})
    deals = [x for x in (fills.get("fills") or [])
             if str(x.get("status") or "") == "DEAL"]
    if not deals:
        return {"ok": True, "n": 0, "note": "无 DEAL 回报"}
    applied_doc = _load(APPLIED, {"ids": []})
    applied_ids = set(applied_doc.get("ids") or [])
    sent_map = _sent_direction_map()
    positions = QL.load()
    by_code = {}
    for p in positions:
        c6 = str(p.get("code") or "")[-6:]
        if len(c6) == 6:
            by_code[c6] = p

    changed = 0
    new_ids = []
    for d in deals:
        # 唯一键：优先订单 id（remark），否则 ts+code+qty
        rid = str(d.get("remark") or d.get("id") or (
            "%s|%s|%s|%s" % (d.get("ts_epoch", ""), d.get("code", ""),
                             d.get("qty", ""), d.get("price", ""))))
        if rid in applied_ids:
            continue
        code = "".join(ch for ch in str(d.get("code") or "") if ch.isdigit())[-6:]
        if len(code) < 6:
            new_ids.append(rid)
            continue
        qty = int(d.get("qty") or 0)
        px = float(d.get("price") or 0.0)
        side = str(d.get("side") or "")
        if not side:
            # 兜底：remark 形如 B|/S|/BS|/SS|，再退回 SENT 映射
            side = _parse_side(rid)   # 2026-11-20 修：兼容 BS|/SS| 模拟单前缀
            if not side:
                for k, v in sent_map.items():
                    if rid.endswith(k) or k in rid:
                        side = v
                        break
        if qty <= 0 or px <= 0 or side not in ("buy", "sell"):
            new_ids.append(rid)
            continue

        p = by_code.get(code)
        if side == "buy":
            if p is None:
                p = {"code": code, "name": d.get("name") or "", "qty": 0, "avg": 0.0,
                     "secid": d.get("code", ""), "note": "QMT成交买入"}
                by_code[code] = p
            old_qty, old_avg = int(p.get("qty") or 0), float(p.get("avg") or 0.0)
            new_qty = old_qty + qty
            p["avg"] = round((old_avg * old_qty + px * qty) / new_qty, 3) if new_qty else 0.0
            p["qty"] = new_qty
            p["last_buy"] = _now()
            # 2026-11-25: 回补买入完成 → 之前的「向上 wave 留仓做 T」标记失效，
            # 否则 ATR 追踪止盈/保本清仓会永久跳过（状态泄漏）。
            p.pop("wave_t_keep", None)
        else:  # sell
            if p is None:
                new_ids.append(rid)
                continue
            left = int(p.get("qty") or 0) - qty
            # 2026-11-25 审查P0修：真单成交后回写 wave 状态机
            # 否则 wave_sold_ratio 恒0 → ATR追踪止盈按"未卖过"处理 → 同一持仓重复卖
            try:
                from resonance import resonance_executor as EX 
                EX.apply_sell_filled(code, qty, price=px,
                                     wave_action=_take_wave_action(code))
            except Exception:  # noqa: BLE001
                pass
            if left <= 0:
                by_code.pop(code, None)
            else:
                p["qty"] = left       # 卖出不改成本（A股加权成本口径）
        changed += 1
        new_ids.append(rid)

    result = {"ok": True, "n": changed, "skipped": len(deals) - changed}
    if changed and not dry:
        QL.save(list(by_code.values()), source="qmt_fills")
        QL.merge_into_view(log=log)
        pushed = QL._notify_apk()
        applied_doc["ids"] = list(applied_ids | set(new_ids))[-2000:]
        applied_doc["updated"] = _now()
        _atomic(APPLIED, applied_doc)
        result["apk_push"] = pushed
    return result


def selftest():
    """mock：买加仓加权 / 卖减仓 / 重复回报不重复应用。不碰真实数据。"""
    global APPLIED, FILLS, ORDERS
    import tempfile
    orig = (APPLIED, FILLS, ORDERS)
    tmpd = tempfile.mkdtemp(prefix="qmt_fills_test_")
    try:
        APPLIED = os.path.join(tmpd, "applied.json")
        FILLS = os.path.join(tmpd, "fills.json")
        ORDERS = os.path.join(tmpd, "orders.json")
        from qmt import qmt_live as QL 
        qp, qh, qa = QL.PATH, QL.HOLDINGS, QL.ACCOUNTS
        QL.PATH = os.path.join(tmpd, "qmt_pos.json")
        QL.HOLDINGS = os.path.join(tmpd, "_holdings.json")
        QL.ACCOUNTS = os.path.join(tmpd, "_accounts.json")
        # 防止 selftest 真的上传 push_latest.json 污染生产 COS
        QL._notify_apk = lambda: False
        _atomic(FILLS, {"fills": [
            {"status": "DEAL", "code": "600000.SH", "qty": 1000, "price": 10.0,
             "side": "buy", "remark": "B|id1"},
            {"status": "DEAL", "code": "600000.SH", "qty": 1000, "price": 12.0,
             "side": "buy", "remark": "B|id2"},
            {"status": "DEAL", "code": "000001.SZ", "qty": 500, "price": 11.0,
             "side": "buy", "remark": "B|id3"},
            {"status": "DEAL", "code": "600000.SH", "qty": 500, "price": 13.0,
             "side": "sell", "remark": "S|id4"},
        ]})
        r = apply()
        assert r["n"] == 4, r
        pos = QL.load()
        by = {p["code"]: p for p in pos}
        assert by["600000"]["qty"] == 1500, by
        assert abs(by["600000"]["avg"] - 11.0) < 0.01, by   # (10*1000+12*1000)/2000
        assert by["000001"]["qty"] == 500, by
        # 重复应用：应跳过全部
        r2 = apply()
        assert r2["n"] == 0, r2
        return {"ok": True, "buy_weighted_avg": by["600000"]["avg"],
                "sell_left": by["600000"]["qty"], "dedup": r2["n"] == 0}
    finally:
        APPLIED, FILLS, ORDERS = orig
        QL.PATH, QL.HOLDINGS, QL.ACCOUNTS = qp, qh, qa


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    print(json.dumps(selftest() if a.selftest else apply(dry=a.dry),
                     ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
