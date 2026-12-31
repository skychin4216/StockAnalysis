# -*- coding: utf-8 -*-
"""做T模式与早盘承接豁免的可显示/可编辑参数（2026-12-31）。

按 588170 248 日 1m 四模式回测 + 864 组 IS/OOS 网格实证设定默认值，
支持全局默认 + 按票覆盖（data/records/t_mode_config.json），
持仓管理面板可显示/编辑并即时生效（无需改代码/重启守护）。
"""
from __future__ import annotations

import json
import os
import sys
import time

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

PATH = os.path.join(ROOT, "data", "records", "t_mode_config.json")
DEFAULTS = {
    "early_a_rally_min_pct": 0.4,   # A 低位快速拉起门槛（%）
    "early_a_vol_min": 1.5,         # A 低点后 3 根量比下限
    "early_b_boll_k": 0.2,          # B 昨 BOLL 下沿浮动系数（lower + k×width）
    "early_b_vol_min": 1.0,         # B 低开近下沿量比下限
    "early_take_profit_pct": 0.8,   # 早盘承接正T止盈（%）
    "early_stop_pct": -0.5,         # 早盘承接正T止损（%）
    "idx_weak_pct": -0.5,           # 上证当日弱势闸（≤此值不放行早盘正T）
    "mid_take_profit_pct": 0.4,     # 午前窗正T止盈（%，原 0.004 元@0.683≈0.59%）
    "reverse_sell_vwap_add_pct": 0.3,  # 当日反T高抛：VWAP+0.3%
    "reverse_buyback_drop_pct": 0.5,   # 当日反T接回：回落-0.5%
    "overnight_reverse_score": -3,  # ≤此分才隔日反T（否则当日反T）
    "overnight_forward_score": 4,   # ≥此分才隔日正T（默认关闭）
    "rally_slope_min_pct": 0.25,    # 1m快速上冲→反T高抛：3根1m斜率下限(%)
    "rally_vwap_min_pct": 0.15,     # 1m快速上冲→反T高抛：现价高于VWAP下限(%)
    "fall_slope_max_pct": -0.30,    # 1m持续下行→不做：3根1m斜率上限(%)
    "dip_vwap_max_pct": -0.05,      # 1m低位承接→正T低吸：现价低于VWAP上限(%)
    "fwd_up_down_vr_min": 0.6,      # 正T低吸量能确认：近10根阳/阴均量比下限（249日网格：净利/盈亏比最优）
    "fwd_r3_p10_min": 1.1,          # 正T低吸量能确认：近3根/前10根均量比下限
    "fwd_vr_min": 0.90,             # 正T低吸量能确认：3根量比下限（排除地量）
    "fwd_vwap_dev_max_pct": 0.20,   # 正T低吸量能确认：现价相对VWAP偏离上限(%)
    "source": "588170 248日1m + 864组IS/OOS网格（手册§315/§317）",
}


def _c6(raw):
    d = "".join(ch for ch in str(raw or "") if ch.isdigit())[-6:]
    return d if len(d) == 6 else ""


def load():
    try:
        with open(PATH, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:  # noqa: BLE001
        return {}


def save(doc):
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    tmp = PATH + ".tmp"
    doc = dict(doc, updated=time.strftime("%Y-%m-%d %H:%M:%S"))
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    os.replace(tmp, PATH)
    return doc


def effective(code=None):
    doc = load()
    out = dict(DEFAULTS)
    out.update({k: v for k, v in (doc.get("global") or {}).items() if k in DEFAULTS})
    c6 = _c6(code)
    if c6:
        out.update({k: v for k, v in ((doc.get("positions") or {}).get(c6) or {}).items() if k in DEFAULTS})
    return out


def set_params(code=None, **kwargs):
    """code=None 写全局，否则写按票覆盖；0=删除该票覆盖恢复全局。"""
    doc = load()
    updates = {k: v for k, v in kwargs.items() if k in DEFAULTS}
    if not _c6(code):
        doc.setdefault("global", {}).update(updates)
    else:
        pos = doc.setdefault("positions", {}).setdefault(_c6(code), {})
        for k, v in updates.items():
            if v is None or v == 0:
                pos.pop(k, None)
            else:
                pos[k] = v
    save(doc)
    return effective(code)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--code", default="")
    ap.add_argument("--set", default="", help="k=v,k2=v2")
    a = ap.parse_args()
    if a.set:
        kw = {}
        for kv in a.set.split(","):
            if "=" in kv:
                k, v = kv.split("=", 1)
                try:
                    kw[k.strip()] = float(v) if "." in v else int(v)
                except ValueError:
                    kw[k.strip()] = v.strip()
        print(json.dumps(set_params(a.code, **kw), ensure_ascii=False, indent=1))
    else:
        print(json.dumps(effective(a.code), ensure_ascii=False, indent=1))
