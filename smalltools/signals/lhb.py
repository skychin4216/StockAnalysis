# -*- coding: utf-8 -*-
"""龙虎榜采集（游资 vs 机构 席位级识别，2026-10-01 新增，ABC 之 C）。

数据源：akshare stock_lhb_stock_statistic_em()（东财龙虎榜近期统计，零本地库）。
目的：补足 `_control_identify` 只能「量价推断游资」的短板——龙虎榜能直接看到
      买入/卖出席位性质（机构专用 vs 营业部游资），从而精确区分：
        机构主导（机构买入净额>0，类型=机构）
        游资主导（类型=游资 / 纯营业部买卖、无机构席位）
        机构+游资共振 / 机构出货（机构净卖）
      并把 机构净额 / 游资上榜次数 / 最近上榜日 交给 `_main_force_profile` 合成主力画像。

输出：data/_lhb.json  {asof, rows:{code:{name,lhb_times,last_date,org_net(亿),
                                       org_buy_num,org_sell_num,type}}}
用法：
  python lhb.py            # 拉最近龙虎榜宇宙，写 data/_lhb.json
说明：无网络/akshare 缺失时写空 rows 并告警，不阻塞下游（control_identify 量价代理仍生效）。
"""
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import time

try:
    import akshare as ak
    AK_OK = True
except Exception:  # noqa: BLE001
    AK_OK = False

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = os.path.join(ROOT, "data", "_lhb.json")


def _norm(code):
    code = str(code).strip()
    if code.startswith(("sh", "sz", "bj")):
        return code
    if len(code) >= 6 and code.isdigit():
        if code[0] in ("6",):
            return "sh" + code
        if code[0] in ("0", "3"):
            return "sz" + code
        if code[0] in ("8", "4"):
            return "bj" + code
    return code


def fetch():
    """返回 {code: {name,lhb_times,last_date,org_net,org_buy_num,org_sell_num,type}}。"""
    if not AK_OK:
        print("[_lhb] akshare 不可用，跳过（下游退回量价代理）")
        return {}
    try:
        df = ak.stock_lhb_stock_statistic_em()
    except Exception as e:  # noqa: BLE001
        print("[_lhb] 拉取失败:", e)
        return {}
    if df is None or len(df) == 0:
        return {}
    cols = {str(c): c for c in df.columns}

    def g(row, *names):
        for n in names:
            if n in cols:
                return row[cols[n]]
        return None

    rows = {}
    for _, r in df.iterrows():
        code = _norm(str(g(r, "代码") or ""))
        if not code or len(code) < 8:
            continue
        org_net = g(r, "机构买入净额")
        try:
            org_net = float(org_net) / 1e8 if org_net not in (None, "") else 0.0
        except (TypeError, ValueError):
            org_net = 0.0
        typ = str(g(r, "类型") or "")
        rows[code] = {
            "name": str(g(r, "名称") or ""),
            "lhb_times": int(g(r, "上榜次数") or 0),
            "last_date": str(g(r, "最近上榜日") or ""),
            "org_net": round(org_net, 3),
            "org_buy_num": int(g(r, "买方机构数") or 0),
            "org_sell_num": int(g(r, "卖方机构数") or 0),
            "type": typ,
        }
    return rows


def main():
    rows = fetch()
    out = {"asof": time.strftime("%Y-%m-%d"), "rows": rows, "count": len(rows)}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)
    print("龙虎榜 → %s (%d 只)" % (OUT, len(rows)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
