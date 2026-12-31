# -*- coding: utf-8 -*-
"""做T「大盘 > 板块 > 个股」层级闸的板块层（2026-12-29）。

板块口径直接复用 `data/etf_sector_trend.json`（当日 ETF 代理 close/MA5/MA20 + MA20斜率，
down=排除、up/flat=可通过），与 exe/APK 板块趋势一致，不另造数据源。

层级规则：
  1) 大盘层（t_direction_gate 已有 idx_trend）：大盘 20日跌幅<-8% 全账户停做；
  2) 板块层（本模块）：板块 trend=down → 禁止正T低吸/买回补（只许反T高抛减仓）；
     大盘 UP 但板块 DOWN → 不做正T；大盘 DOWN 且板块 DOWN → 停做新开；
  3) 个股层（t_direction_gate 四维 BB/OBV/WR/KDJ + 1m 扣扳机）最后判定。
"""
from __future__ import annotations
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
SECTOR_FILE = os.path.join(ROOT, "data", "etf_sector_trend.json")
BOARD_MAP = os.path.join(ROOT, "data", "board_pos_map.json")
# ETF/指数代理 → 板块（个股可走 stock_overrides / board_pos_map）
ETF_SECTOR = {"588170": "半导体", "588000": "半导体", "512480": "半导体",
              "588710": "半导体", "159995": "半导体", "512880": "证券",
              "512800": "银行", "512690": "白酒", "512170": "医疗服务",
              "515790": "光伏设备", "159755": "电池", "512400": "工业金属",
              "515220": "煤炭行业", "512200": "房地产开发", "515880": "通信设备",
              "515000": "科技", "159819": "人工智能"}


def _load(p):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:  # noqa: BLE001
        return {}


def sector_info(code, sector=None):
    """返回 {sector, trend, etf, close, ma5, ma20, stale, source}。"""
    c6 = str(code or "")[-6:]
    doc = _load(SECTOR_FILE)
    ov = (doc.get("stock_overrides") or {}).get(c6) or {}
    sname = sector or ov.get("sector") or ETF_SECTOR.get(c6) or ""
    if not sname:
        bm = (_load(BOARD_MAP).get("codes") or {})
        info = bm.get(str(code)[-8:]) or bm.get(str(code)[-6:]) or {}
        for b in (info.get("boards") or []):
            if b in (doc.get("sectors") or {}):
                sname = b
                break
    sec = (doc.get("sectors") or {}).get(sname) or {}
    trend = str(sec.get("trend") or ov.get("trend") or "flat").lower()
    return {"sector": sname or "未分类", "trend": trend if trend in ("up", "flat", "down") else "flat",
            "etf": sec.get("etf") or ov.get("etf") or "",
            "close": sec.get("close"), "ma5": sec.get("ma5"), "ma20": sec.get("ma20"),
            "stale": bool(doc.get("stale")), "source": "etf_sector_trend",
            "as_of": doc.get("as_of") or ""}


def gate(code, prefer=None, index_trend=None, sector=None, allow_early_exemption=True, hms=None):
    """板块层闸。返回 {ok, sector, trend, reason, allow_buy, allow_sell}。

    2026-12-30 回测修正（bt/t_sector_gate_early_bt.py，588170 248日1m）：
    板块 down 不再一刀切禁正T低吸；09:30~10:00 有「快速拉起+低位放量承接」或
    「低开近 BOLL 浮动下沿」因果确认时豁免（大盘 DOWN+板块 DOWN 仍停做新开）。
    """
    info = sector_info(code, sector)
    down = info["trend"] == "down"
    allow_buy = not down
    allow_sell = True   # 高抛减仓方向始终不因板块弱被拦
    reason = ""
    exemption = None
    if down:
        if str(index_trend or "").upper() == "DOWN":
            reason = "大盘DOWN+板块%s(%s)下行 → 停做新开（大盘>板块>个股）" % (
                info["sector"], info["etf"] or "ETF代理")
            allow_sell = False
        elif str(prefer or "").upper() in ("BUY", "T_BUY"):
            if allow_early_exemption:
                try:
                    from t import early_absorb as EA
                    exemption = EA.confirm(code, hms=hms)
                except Exception:  # noqa: BLE001
                    exemption = None
            if exemption and exemption.get("ok"):
                allow_buy = True
                reason = exemption["reason"]
            else:
                reason = "板块%s(%s)trend=down → 禁正T低吸/买回（早盘无放量承接确认，只许反T高抛减仓）" % (
                    info["sector"], info["etf"] or "ETF代理")
        else:
            reason = "板块%s下行 → 仅允许反T高抛减仓，禁止低吸回补" % info["sector"]
    return {"ok": allow_buy or allow_sell, "sector": info["sector"],
            "trend": info["trend"], "allow_buy": allow_buy, "allow_sell": allow_sell,
            "reason": reason, "exemption": exemption, "detail": info}


if __name__ == "__main__":
    for c in ("588170", "688981", "002371", "600036"):
        print(c, sector_info(c), gate(c, prefer="BUY", index_trend="FLAT")["reason"])
