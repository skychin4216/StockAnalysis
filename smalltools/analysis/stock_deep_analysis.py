# -*- coding: utf-8 -*-
"""单票全面分析算法（2026-12-28，参照 refer_docs/588170_科创半导体ETF华夏_全面分析.md）。

口径：
  · 范围：ETF（data/etf_holdings.json 已收录）+ 持仓股（data/holdings.json），其余代码拒绝（--all 可放宽）。
  · 数据：全部本地分片 kline_store / minute_export / etf_holdings / holdings / t_stock_profiles / t_volume_profile；
          M4 产业/政策段优先走 CodeBuddy 输入接口（--m4-text/--m4-file，由 CodeBuddy Agent 直接生成），
          其次走 CodeBuddy 本地桥 ai_config provider='codebuddy'（需 CODEBUDDY_API_KEY），
          再回落 doubao，最后降级本地模板并显式标注；量化事实绝不臆造。
  · 产物：data/stock_analysis/<code>_<asof>.json + docs/stock_analysis/<code>_<asof>.md
  · 参数：--apply 默认把建议参数写回 t_stock_profiles.json（若用户在 UI 手工改过，需点「应用参数」才生效）。

用法：
  python smalltools/analysis/stock_deep_analysis.py --code 588170
  python smalltools/analysis/stock_deep_analysis.py --code 588170 --llm doubao
  python smalltools/analysis/stock_deep_analysis.py --code 588170 --no-apply
"""
from __future__ import print_function

import argparse
import datetime as _dt
import io
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT, os.path.join(ROOT, "AutoQuant")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from t import stock_t_profile as STP  # noqa: E402
from t import t_common as TC  # noqa: E402
from t import t_volume_profile as VP  # noqa: E402

OUT_JSON = os.path.join(ROOT, "data", "stock_analysis")
OUT_MD = os.path.join(ROOT, "docs", "stock_analysis")


def _load(p, default=None):
    try:
        with io.open(p, encoding="utf-8") as f:
            return json.load(f) or default
    except Exception:  # noqa: BLE001
        return default


def _dump(p, obj):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with io.open(p, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


def _snaps(code, bars=400):
    """按票分片读取，严禁 load_store 全量。"""
    from kline import kline_store as KS
    st = KS.load_store_for([code], bars=bars) or {}
    for k, v in st.items():
        if str(k)[-6:] == str(code)[-6:]:
            return (v or {}).get("snaps") or [], (v or {}).get("name") or ""
    return [], ""


def _holdings():
    return _load(os.path.join(ROOT, "data", "holdings.json"), []) or []


def _etf_funds():
    return (_load(os.path.join(ROOT, "data", "etf_holdings.json"), {}) or {}).get("funds") or []


def allowed(code, allow_all=False):
    if allow_all:
        return True
    c6 = str(code)[-6:]
    hs = [x for x in _holdings() if isinstance(x, dict) and str(x.get("code") or "")[-6:] == c6]
    fs = [f for f in _etf_funds() if str(f.get("code")) == c6]
    return bool(hs or fs)


def _ma(vals, n):
    return sum(vals[-n:]) / float(n) if len(vals) >= n else None


def _rsi(vals, n=6):
    if len(vals) < n + 1:
        return None
    ups, dns = 0.0, 0.0
    for i in range(-n, 0):
        d = vals[i] - vals[i - 1]
        ups += max(d, 0.0); dns += max(-d, 0.0)
    if dns <= 0:
        return 100.0
    return 100.0 - 100.0 / (1.0 + ups / dns)


def _macd(vals):
    if len(vals) < 35:
        return {}
    def ema(arr, n):
        k = 2.0 / (n + 1)
        e = arr[0]
        for x in arr[1:]:
            e = x * k + e * (1 - k)
        return e
    dif = ema(vals, 12) - ema(vals, 26)
    dea = ema([ema(vals[:i + 1], 12) - ema(vals[:i + 1], 26) for i in range(26, len(vals))], 9)
    return {"dif": round(dif, 5), "dea": round(dea, 5), "cross": "金叉" if dif > dea else "死叉"}


def _segments(snaps, min_pct=8.0, max_seg=6):
    """按显著 pivot 拆近一年下跌/反弹段（用相对涨跌幅，规避份额折算）。"""
    cl = [float(s.get("close") or s.get("c") or 0) for s in snaps]
    dt = [str(s.get("date") or s.get("d") or "") for s in snaps]
    if len(cl) < 20:
        return []
    piv = [0]
    for i in range(1, len(cl) - 1):
        if cl[i] <= 0:
            continue
        if cl[i] == max(cl[max(0, i - 5):min(len(cl), i + 6)]) or cl[i] == min(cl[max(0, i - 5):min(len(cl), i + 6)]):
            if not piv or i - piv[-1] >= 3:
                piv.append(i)
    if piv[-1] != len(cl) - 1:
        piv.append(len(cl) - 1)
    out = []
    for a, b in zip(piv[:-1], piv[1:]):
        if cl[a] <= 0 or cl[b] <= 0:
            continue
        pct = (cl[b] / cl[a] - 1.0) * 100.0
        if abs(pct) >= min_pct:
            out.append({"start": dt[a], "end": dt[b], "from": cl[a], "to": cl[b],
                        "pct": round(pct, 2), "kind": "上涨/反抽" if pct > 0 else "下跌/回撤"})
    return sorted(out, key=lambda x: x["start"])[-max_seg:]


def _top_buckets(code, gran):
    """历史量能 TOP 桶（来自 246 日 1m 归档），替代午休时 0% 的当前桶。"""
    doc = VP.profile(gran, code)
    rows = sorted(doc.get("buckets") or [], key=lambda x: -(float(x.get("vol_share_pct") or 0)))
    return [{"bucket": r.get("bucket"),
             "vol_share_pct": r.get("vol_share_pct"),
             "vol_mult": r.get("vol_mult_vs_uniform"),
             "day_high_pct": r.get("day_high_pct"),
             "day_low_pct": r.get("day_low_pct")} for r in rows[:3]], (doc.get("n_days") or 0)


def _llm_view(code, fact, provider="codebuddy", timeout=35, m4_text=None):
    """M4 产业/政策：优先 CodeBuddy 输入接口 → CodeBuddy 本地桥 → doubao → 本地模板。"""
    if m4_text and str(m4_text).strip():
        return {"ok": True, "source": "CodeBuddy 输入接口",
                "model": "CodeBuddy Agent", "text": str(m4_text).strip()}
    import requests
    try:
        from ui import ai_config as A
    except Exception:  # noqa: BLE001
        return {"ok": False, "source": "none", "text": "LLM 接口不可用，产业/政策段留空待人工补充。"}
    prompt = (
        "你是A股行业研究员。结合下面已核验的本地量化事实，输出 4 条简短要点（每条≤100字）："
        "①产业/需求周期位置；②政策与利率等主导变量；③做T与持仓纪律；④观点失效信号。"
        "①②可基于行业常识作定性判断并注明「定性判断/非本地核验」；"
        "③④必须严格基于下方本地事实。严禁编造任何未给出的价格、估值、成交额或事件数字，不确定写「需外部数据核验」。\n"
        + json.dumps(fact, ensure_ascii=False)
    )
    tried = []
    for pid in ([provider] if provider == "off" else [provider, "doubao"]):
        if pid == "off":
            break
        try:
            cfg = A.resolve_provider(pid)
            if pid == "codebuddy" and not os.environ.get("CODEBUDDY_API_KEY"):
                tried.append("codebuddy: 未设 CODEBUDDY_API_KEY（桥需 /login 鉴权）")
                continue
            url = cfg["base_url"].rstrip("/") + "/chat/completions"
            hdr = {"Content-Type": "application/json"}
            if cfg.get("api_key"):
                hdr["Authorization"] = "Bearer " + cfg["api_key"]
            r = requests.post(url, headers=hdr, timeout=timeout,
                              json={"model": cfg.get("default_model") or "glm-5.3",
                                    "messages": [{"role": "user", "content": prompt}],
                                    "temperature": 0.2}, proxies={"http": None, "https": None})
            j = r.json()
            txt = ((j.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
            err = str(j.get("error") or "")
            if txt.strip() and "Authentication required" not in txt:
                return {"ok": True, "source": cfg.get("name") or pid,
                        "model": cfg.get("default_model"), "text": txt.strip(),
                        "fallback_note": "; ".join(tried)}
            tried.append("%s: %s" % (pid, (err or txt)[:100]))
        except Exception as e:  # noqa: BLE001
            tried.append("%s: %s" % (pid, str(e)[:100]))
    return {"ok": False, "source": "local_template",
            "text": "LLM 未返回内容（%s）。产业/政策段留空，请人工补充。" % "; ".join(tried)}


def analyze(code, provider="codebuddy", allow_all=False, apply_profile=True, m4_text=None):
    code = str(code or "")[-6:]
    if not (len(code) == 6 and code.isdigit()):
        return {"error": "请输入 6 位代码"}
    if not allowed(code, allow_all):
        return {"error": "仅支持 ETF + 持仓股（如需全市场加 --all）", "code": code}
    snaps, name = _snaps(code, 400)
    if len(snaps) < 60:
        return {"error": "本地日线不足60根（%d）" % len(snaps), "code": code}
    pairs = [(str(s.get("date") or s.get("d") or ""),
              float(s.get("close") or s.get("c") or 0)) for s in snaps]
    pairs = [(d0, c0) for d0, c0 in pairs if c0 > 0]
    cl = [c0 for _, c0 in pairs]
    dt = [d0 for d0, _ in pairs]
    px = cl[-1]
    hs = [x for x in _holdings() if isinstance(x, dict) and str(x.get("code") or "")[-6:] == code]
    h = hs[0] if hs else {}
    fund = next((f for f in _etf_funds() if str(f.get("code")) == code), None)
    prof = STP.profile(code)
    top5, n5 = _top_buckets(code, 5)
    top10, n10 = _top_buckets(code, 10)
    top30, n30 = _top_buckets(code, 30)
    live = VP.live_snapshot(code, 5)
    hi60 = max(cl[-60:]); lo60 = min(cl[-60:])
    ma = {str(n): (round(_ma(cl, n), 4) if _ma(cl, n) else None) for n in (5, 10, 20, 60)}
    boll_mid = _ma(cl, 20)
    boll_std = (sum((x - boll_mid) ** 2 for x in cl[-20:]) / 20.0) ** 0.5 if boll_mid else 0
    today = _dt.datetime.now().strftime("%Y-%m-%d")
    doc = {
        "generated": time.strftime("%Y-%m-%d %H:%M:%S"), "asof": today,
        "code": code, "name": h.get("name") or name or (fund or {}).get("name") or code,
        "type": "ETF" if fund else "股票",
        "M1_profile": {
            "theme": (fund or {}).get("theme") or h.get("sector") or "",
            "top_holdings": (fund or {}).get("top") or [],
            "top10_concentration": round(sum(float(x.get("ratio") or 0)
                                              for x in ((fund or {}).get("top") or [])), 2),
            "cost": h.get("cost") or h.get("avg"), "qty": h.get("qty"), "can_use": h.get("can_use"),
            "rule": "股票ETF二级市场T+1；申赎份额当日可卖" if fund else "T+1",
        },
        "M2_technical": {
            "last_close": px, "bars": len(cl), "last_date": dt[-1],
            "ma": ma, "ma_align": "空头" if (ma["5"] and ma["10"] and ma["20"] and ma["5"] < ma["10"] < ma["20"]) else "非空头",
            "boll": {"mid": round(boll_mid, 4) if boll_mid else None,
                     "upper": round(boll_mid + 2 * boll_std, 4) if boll_mid else None,
                     "lower": round(boll_mid - 2 * boll_std, 4) if boll_mid else None},
            "rsi6": (round(_rsi(cl, 6), 2) if _rsi(cl, 6) is not None else None),
            "macd": _macd(cl),
            "pos60_pct": round(100 * (px - lo60) / (hi60 - lo60), 1) if hi60 > lo60 else None,
            "dist60_pct": round((px / hi60 - 1) * 100, 2),
            "chg20_pct": round((px / cl[-21] - 1) * 100, 2) if len(cl) > 20 else None,
        },
        "M3_segments": _segments(snaps),
        "M4_industry_policy": None,
        "M5_t_params": {
            "current_profile": {k: prof.get(k) for k in (
                "spread", "lot", "min_sell_price", "sell_price_hi", "sell_qty_range",
                "daily_max_sell_qty", "fwd_buy_below", "fwd_qty", "fwd_sell_price", "lotMode")},
            "suggested": {},
            "volume_top_5m": {"top": top5, "n_days": n5},
            "volume_top_10m": {"top": top10, "n_days": n10},
            "volume_top_30m": {"top": top30, "n_days": n30},
            "live_5m": live,
        },
        "M6_levels": {
            "support": sorted(set([x for x in (
                round(lo60, 3), round((boll_mid - 2 * boll_std), 3) if boll_mid else None,
                round(px // 0.01 * 0.01 - 0.01, 3)) if x and x < px])),
            "resistance": sorted(set([x for x in (
                round(hi60, 3), round(ma["5"], 3) if ma["5"] else None,
                round(ma["10"], 3) if ma["10"] else None,
                round(ma["20"], 3) if ma["20"] else None,
                round((boll_mid + 2 * boll_std), 3) if boll_mid else None,
                round(px // 0.01 * 0.01 + 0.01, 3)) if x and x > px])),
            "cost_zone": h.get("cost") or h.get("avg"),
        },
        "M7_invalidation": [],
    }
    # M5：建议参数（以统计最优档位 + 用户当前档案为基线，不臆造）
    sugg = {
        "spread": prof.get("spread") or 0.01,
        "lot": prof.get("lot") or 20000,
        "min_sell_price": prof.get("min_sell_price") or round(max(px, ma["5"] or px) + 0.01, 3),
        "fwd_buy_below": prof.get("fwd_buy_below") or round(px * 0.99, 3),
        "fwd_offset_ticks": TC.FWD_BUY_OFFSET_TICKS,
        "fwd_vr_shrink": TC.FWD_VR_SHRINK, "fwd_vr_expand": TC.FWD_VR_EXPAND,
        "timing_bucket_min": TC.T_VOL_BUCKET_MIN,
        "timing_hot_amp": TC.T_TIMING_HOT_AMP, "timing_cold_amp": TC.T_TIMING_COLD_AMP,
        "basis": "§272/§273 588170 246日1m统计；5min放量桶后5min振幅0.69% vs 地量0.35%；量比自适应挂单",
    }
    doc["M5_t_params"]["suggested"] = sugg
    doc["M7_invalidation"] = [
        "跌破近60日低点 %.3f 且放量 → 暂停正T低吸" % lo60,
        "右侧转强需共振：日线缩量止跌 + MACD金叉 + 主力连续回流 + 5min量能放大桶持续",
        "5min 桶量能 amp≤%.1f 的地量时段只观望，不做T" % TC.T_TIMING_COLD_AMP,
    ]
    # M4：LLM 产业/政策（仅基于已核验事实）
    fact = {"code": code, "name": doc["name"], "type": doc["type"],
            "theme": doc["M1_profile"]["theme"], "top5": doc["M1_profile"]["top_holdings"][:5],
            "last_close": px, "ma": ma, "rsi6": doc["M2_technical"]["rsi6"],
            "pos60_pct": doc["M2_technical"]["pos60_pct"],
            "dist60_pct": doc["M2_technical"]["dist60_pct"],
            "segments": doc["M3_segments"][-3:],
            "volume_5m_top": top5[:2],
            "cost": doc["M1_profile"]["cost"]}
    doc["M4_industry_policy"] = _llm_view(code, fact, provider=provider, m4_text=m4_text)
    # --apply：默认写回建议参数
    if apply_profile:
        patch = {k: v for k, v in sugg.items() if k in (
            "spread", "lot", "min_sell_price", "fwd_buy_below",
            "fwd_offset_ticks", "fwd_vr_shrink", "fwd_vr_expand",
            "timing_bucket_min", "timing_hot_amp", "timing_cold_amp")}
        STP.update(code, patch)
        doc["M5_t_params"]["applied"] = True
    else:
        doc["M5_t_params"]["applied"] = False
    return doc


def to_markdown(d):
    if d.get("error"):
        return "# 分析失败\n\n%s\n" % d["error"]
    m1, m2, m5, m6 = d["M1_profile"], d["M2_technical"], d["M5_t_params"], d["M6_levels"]
    L = ["# %s %s 全面分析（%s）" % (d["code"], d["name"], d["asof"]), "",
         "> 本地数据可复算 ｜ 现价 %.3f ｜ 类型 %s ｜ 产业/政策来源：%s（%s）" % (
             m2["last_close"], d["type"], d["M4_industry_policy"]["source"],
             "CodeBuddy直供" if d["M4_industry_policy"]["ok"] and "CodeBuddy" in d["M4_industry_policy"]["source"]
             else "回落·需人工复核"),
         "", "## 一、标的画像", "",
         "| 项目 | 内容 |", "|---|---|",
         "| 主题 | %s |" % (m1["theme"] or "—"),
         "| 前十大集中度 | %.2f%% |" % m1["top10_concentration"],
         "| 持仓成本 / 数量 | %s / %s |" % (m1["cost"], m1["qty"]),
         "| 交易规则 | %s |" % m1["rule"], ""]
    if m1["top_holdings"]:
        L += ["**前十大重仓**：" + "、".join("%s %.2f%%" % (x["name"], float(x.get("ratio") or 0))
                                      for x in m1["top_holdings"]) + ""]
    L += ["", "## 二、行情与技术面", "",
          "现价 %.3f（%s），MA5/10/20/60=%s/%s/%s/%s（%s），BOLL %s/%s/%s，RSI6=%s，MACD=%s，pos60=%s%%，距60日高 %s%%" % (
              m2["last_close"], m2["last_date"], m2["ma"]["5"], m2["ma"]["10"],
              m2["ma"]["20"], m2["ma"]["60"], m2["ma_align"],
              m2["boll"]["upper"], m2["boll"]["mid"], m2["boll"]["lower"],
              m2["rsi6"], m2["macd"].get("cross", "—"), m2["pos60_pct"], m2["dist60_pct"]),
          "", "## 三、近一年走势分段（相对涨跌幅）", ""]
    for s in d["M3_segments"]:
        L.append("- %s → %s：%.3f → %.3f（%+.2f%%，%s）" % (
            s["start"], s["end"], s["from"], s["to"], s["pct"], s["kind"]))
    m4 = d["M4_industry_policy"]
    L += ["", "## 四、产业与政策（%s）" % m4["source"], "",
          m4["text"], ""]
    if m4.get("fallback_note"):
        L.append("> CodeBuddy 桥状态：%s" % m4["fallback_note"])
    L += ["> 以上为 LLM 观点，仅基于已核验本地事实生成，需人工复核。",
          "", "## 五、量能时段与做T参数建议", ""]
    for g, key in ((5, "volume_top_5m"), (10, "volume_top_10m"), (30, "volume_top_30m")):
        v = m5[key]
        if v["top"]:
            L.append("- %dmin 历史 TOP 量能桶（%d 日样本）：%s" % (
                g, v["n_days"], "、".join("%s 占%.2f%%(%.2fx)" % (
                    r["bucket"], float(r["vol_share_pct"] or 0), float(r["vol_mult"] or 0))
                    for r in v["top"])))
    L += ["- 当前时段：%s ｜ 当日成交额 %.3f 亿 ｜ 1m 量比 %.2f" % (
        m5["live_5m"]["bucket"] or "非交易时段",
        m5["live_5m"]["amount_yi"], m5["live_5m"]["vr_1m"]),
          "- 建议参数：" + json.dumps(m5["suggested"], ensure_ascii=False),
          "- 已写回 t_stock_profiles.json：%s" % ("是" if m5["applied"] else "否"),
          "", "## 六、关键价位与持仓处置", "",
          "支撑：%s ｜ 压力：%s ｜ 成本区：%s" % (
              " / ".join("%.3f" % x for x in m6["support"]),
              " / ".join("%.3f" % x for x in m6["resistance"]), m6["cost_zone"]),
          "", "## 七、失效信号与风险", ""]
    for x in d["M7_invalidation"]:
        L.append("- " + x)
    L += ["", "*风险提示：波动大，受政策/利率/资金面影响；以上为量化梳理与 LLM 观点，不构成投资建议。*", ""]
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--code", required=True)
    ap.add_argument("--llm", default="codebuddy", choices=["codebuddy", "doubao", "off"])
    ap.add_argument("--no-apply", action="store_true", help="不写回 t_stock_profiles.json")
    ap.add_argument("--all", action="store_true", help="允许全市场任意代码（默认仅ETF+持仓股）")
    ap.add_argument("--print", action="store_true", help="打印 Markdown 报告")
    ap.add_argument("--m4-text", default="", help="CodeBuddy 输入接口：直接传入 M4 产业/政策文本")
    ap.add_argument("--m4-file", default="", help="CodeBuddy 输入接口：从文件读取 M4 产业/政策文本")
    a = ap.parse_args()
    m4_text = a.m4_text
    if not m4_text and a.m4_file and os.path.isfile(a.m4_file):
        with io.open(a.m4_file, encoding="utf-8") as f:
            m4_text = f.read()
    d = analyze(a.code, provider=a.llm, allow_all=a.all, apply_profile=not a.no_apply,
                m4_text=m4_text)
    if d.get("error"):
        print("[全面分析] " + d["error"])
        return 1
    p_json = os.path.join(OUT_JSON, "%s_%s.json" % (d["code"], d["asof"]))
    p_md = os.path.join(OUT_MD, "%s_%s.md" % (d["code"], d["asof"]))
    md = to_markdown(d)
    _dump(p_json, d)
    os.makedirs(OUT_MD, exist_ok=True)
    with io.open(p_md, "w", encoding="utf-8") as f:
        f.write(md)
    if a.print:
        print(md)
    print("[全面分析] %s %s → %s ｜ %s" % (d["code"], d["name"], p_md, d["M4_industry_policy"]["source"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
