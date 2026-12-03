# -*- coding: utf-8 -*-
"""主力画像合成（2026-10-01 新增，ABC 之 B）。

把分散在多处的主力信号合成为「每票一份主力画像」，供选股打分(`_review_nodes.profile_adjust`)
与环境适配后接入 `_publish_candidates.build_candidates` 的共振重排。

合成维度（对应 用户诉求：高控盘 + 主力资金 + 建仓时间 + 趋势 + 买卖点）：
  · 控盘度/性质   ← `_control_identify.classify`（高控盘单主力 / 机构票 / 游资 / 多主力互掐）
  · 主力生命周期   ← `_main_force.detect`（BUILD/PULL/WASH/DUMP，含 conf，即趋势+买卖点）
  · 主力类型       ← `_holder_signals.json`（国家队/社保/北向 + 建仓时间=最早新进/加仓报告期）
  · 游资席位级     ← `data/_lhb.json`（机构净买/游资上榜，补足量价代理）
  · 主力资金       ← `_stock_fflow_*.json`（最新主力净额）

输出：data/_main_force_profile.jsonl
  {code,name,control,main_force,holder,lhb,fflow_main,score_delta(oscillation参考),reasons}
用法：
  python main_force_profile.py                  # 候选并集全量合成
  python main_force_profile.py 300308 sz000651 # 指定票
说明：依赖 kline_store/_market_snapshot/_inst_holdings/_holder_signals（本地，已存在）。
      _lhb.json 缺失时游资退回量价代理（control_identify 已含）。
"""
import glob
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from node import control_identify as ci 
from signals import main_force as MF 
from review import review_nodes as RN 

try:
    from signals import chip_dist as _chip_dist 
except Exception:  # noqa: BLE001
    _chip_dist = None

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def _load_holder():
    p = os.path.join(ROOT, "data", "_holder_signals.json")
    if os.path.exists(p):
        try:
            return json.load(open(p, encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return {}
    return {}


def _holder_rec(bare, hsig):
    """从 `_holder_signals.json` 抽 国家队/社保/北向 类型 + 状态 + 建仓时间。"""
    types = []
    states = {}
    build_time = None
    ss = (hsig.get("social_security") or {}).get(bare)
    if ss:
        types.append("社保")
        acts = ss.get("actions") or []
        st = next((a.get("state") for a in acts
                   if a.get("state") in ("新进", "加仓", "增持", "减持", "不变")), "") or ""
        states["社保"] = st
        bes = [a.get("end") for a in acts
               if a.get("state") in ("新进", "加仓", "增持") and a.get("end")]
        build_time = min(bes) if bes else None
    nat = (hsig.get("national") or {}).get(bare)
    if nat:
        types.append("国家队")
        rows = nat.get("rows") or []
        states["国家队"] = (rows[0].get("HOLDER_STATE") or "") if rows else ""
    nb = (hsig.get("north_quarter") or {}).get(bare)
    if nb:
        types.append("北向")
        states["北向"] = nb.get("trend") or ""
    return {"types": types, "states": states, "build_time": build_time}


def _load_lhb():
    p = os.path.join(ROOT, "data", "_lhb.json")
    if os.path.exists(p):
        try:
            return json.load(open(p, encoding="utf-8")).get("rows", {})
        except Exception:  # noqa: BLE001
            return {}
    return {}


def _load_fflow():
    fs = sorted(glob.glob(os.path.join(ROOT, "data", "_stock_fflow_*.json")))
    if not fs:
        return {}
    try:
        d = json.load(open(fs[-1], encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}
    out = {}
    for c, rows in d.items():
        if rows:
            out[c] = rows[-1].get("main")
    return out


def build_profile(code, store, snap, inst, holder_map, lhb_map, fflow_map):
    ctrl = ci.classify(code, store, snap, inst)
    if not ctrl:
        return None
    ent = store.get(code) or {}
    snaps = (ent.get("snaps") or [])[-120:]
    chip = None
    if _chip_dist is not None and snaps:
        try:
            chip = _chip_dist.compute(snaps)
        except Exception:  # noqa: BLE001
            chip = None
    mf = (MF.detect(snaps, chip=chip) if snaps
          else {"stage": "NONE", "conf": 0.0, "reasons": []})
    bare = code[2:] if code[:2] in ("sh", "sz", "bj") else code
    holder = _holder_rec(bare, holder_map) if holder_map else {}
    lhb = lhb_map.get(bare) or lhb_map.get(code) or {}
    fflow_main = fflow_map.get(code)
    prof = {
        "code": code,
        "name": ctrl.get("name"),
        "control": {"label": ctrl.get("label"), "score_delta": ctrl.get("score_delta"),
                    "ctrl": ctrl.get("ctrl"), "mcap": ctrl.get("mcap")},
        "main_force": {"stage": mf.get("stage"), "conf": mf.get("conf"),
                       "reasons": mf.get("reasons", [])},
        "holder": holder,
        "lhb": lhb,
        "fflow_main": fflow_main,
        "reasons": [],
    }
    # 参考分（oscillation），live 由 profile_adjust(env) 重算
    try:
        adj = RN.profile_adjust(prof, "oscillation")
        prof["score_delta"] = adj["score_delta"]
        prof["reasons"] = adj["reasons"][:4]
    except Exception:  # noqa: BLE001
        prof["score_delta"] = 0.0
    return prof


def main():
    store, snap, inst, _ = ci._load()
    holder_map = _load_holder()
    lhb_map = _load_lhb()
    fflow_map = _load_fflow()
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    codes = [ci._norm(c) for c in args] if args else ci._union_codes()
    rows = []
    for c in codes:
        try:
            p = build_profile(c, store, snap, inst, holder_map, lhb_map, fflow_map)
        except Exception as e:  # noqa: BLE001
            print("skip", c, e)
            continue
        if p:
            rows.append(p)
    out = os.path.join(ROOT, "data", "_main_force_profile.jsonl")
    with open(out, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    from collections import Counter
    lab = Counter(r["control"].get("label") for r in rows)
    htypes = Counter()
    for r in rows:
        for t in (r["holder"].get("types") or []):
            htypes[t] += 1
    print("主力画像 → %s (%d 只)" % (out, len(rows)))
    print("  控盘分布:", dict(lab))
    print("  长线资金:", dict(htypes))
    return 0


if __name__ == "__main__":
    sys.exit(main())
