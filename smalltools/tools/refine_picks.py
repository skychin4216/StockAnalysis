# -*- coding: utf-8 -*-
"""
refine_picks.py —— PC 端「模拟精选」精炼器（2026-09-26 用户需求 #3）

把 PC 端选股结果（三周期 DAG + ETF全行业 + ETF top10）「再精选最多 3 只」，
写入 `data/sim_picks/pc_refined.json`，供手机经 SimulatedPickEngine.consumePcRefined
精炼进「pc 精选」(quant_auto) 账户（最多持有 5 日 / 同票不重复买入 / 5 日统计）。

数据源（tolerant 解析，缺失即跳过）：
  ① AutoQuant/data/candidates_quant.json 的 groups（短线/中线/长线/板块轮动）—— 三周期选股
  ② 同文件的 etf_holdings.top —— ETF 全行业 / ETF top10
  ③ （可选 --codebuddy）经本地 CodeBuddy 桥 127.0.0.1:8787 让 AI 再选一批并入

排序：按选股得分降序，取前 3；code 去重。price 默认 0（手机端用日K收盘兜底买入价）。

用法：
  python smalltools/refine_picks.py                # 仅 PC 选股源
  python smalltools/refine_picks.py --codebuddy    # 并入 CodeBuddy 选股
  python smalltools/refine_picks.py --top 3 --dry  # 只看不写
"""
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import json
import os
import sys
import urllib.request
import urllib.error
ROOT = _ROOT
CAND = os.path.join(ROOT, "AutoQuant", "data", "candidates_quant.json")
OUT_DIR = os.path.join(ROOT, "data", "sim_picks")
OUT = os.path.join(OUT_DIR, "pc_refined.json")
CB_URL = "http://127.0.0.1:8787/v1/chat/completions"
CB_MODEL = "claude-sonnet-4"
TOP = 3


def _bare(code):
    return code.replace("sh", "", 1).replace("sz", "", 1).replace("bj", "", 1) if code else code


def _score_of(it):
    if not isinstance(it, dict):
        return 0
    if "score" in it and isinstance(it["score"], (int, float)):
        return float(it["score"])
    if "total" in it and isinstance(it["total"], (int, float)):
        return float(it["total"]) * 100
    if "pass" in it and isinstance(it["pass"], (int, float)):
        return float(it["pass"]) * 10
    if "ratio" in it and isinstance(it["ratio"], (int, float)):
        return float(it["ratio"]) * 100
    return 0.0


def _code_of(it):
    for k in ("secid", "code", "stock_code", "stockCode"):
        v = it.get(k)
        if v:
            return str(v)
    return ""


def _name_of(it):
    return it.get("name") or it.get("stock_name") or ""


def gather_from_candidates_quant():
    """从 candidates_quant.json 抽取三周期 + ETF 候选"""
    out = []
    if not os.path.exists(CAND):
        print("  [跳过] candidates_quant.json 不存在")
        return out
    d = json.load(open(CAND, encoding="utf-8"))
    # ① 三周期 groups
    groups = d.get("groups") or {}
    for period, lst in groups.items():
        if not isinstance(lst, list):
            continue
        for it in lst:
            code = _code_of(it)
            if not code:
                continue
            out.append({
                "code": code, "name": _name_of(it),
                "score": _score_of(it), "src": "pc:%s" % period
            })
    # ② ETF 全行业 / top10
    eh = d.get("etf_holdings") or {}
    top = eh.get("top")
    etf_items = []
    if isinstance(top, list):
        etf_items = top
    elif isinstance(top, dict):
        for v in top.values():
            if isinstance(v, list):
                etf_items.extend(v)
            elif isinstance(v, dict):
                etf_items.append(v)
    for it in etf_items:
        if not isinstance(it, dict):
            continue
        code = _code_of(it)
        if not code:
            continue
        out.append({
            "code": code, "name": _name_of(it),
            "score": _score_of(it), "src": "pc:etf"
        })
    print("  [PC源] 抽到候选 %d 只（含三周期+ETF）" % len(out))
    return out


def gather_from_codebuddy():
    """经本地 CodeBuddy 桥再选一批（--codebuddy 才跑）"""
    prompt = (
        "你是一个 A 股选股助手。基于当前市场环境，推荐最多 3 只"
        "「明日可模拟买入」的 A 股票（优先三周期/ETF 共振、趋势向上、非高位）。"
        "只返回 JSON 数组，不要解释，格式："
        "[{\"code\":\"600xxx\",\"name\":\"名称\",\"score\":85}, ...]"
    )
    body = json.dumps({
        "model": CB_MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.3
    }).encode("utf-8")
    req = urllib.request.Request(CB_URL, data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            resp = json.loads(r.read().decode("utf-8"))
        content = resp.get("choices", [{}])[0].get("message", {}).get("content", "")
        # 抽取 JSON 数组
        s = content.find("[")
        e = content.rfind("]")
        if s >= 0 and e > s:
            arr = json.loads(content[s:e + 1])
            out = []
            for it in arr:
                code = str(it.get("code", ""))
                if not code:
                    continue
                out.append({"code": code, "name": it.get("name", ""),
                            "score": float(it.get("score", 60)), "src": "codebuddy"})
            print("  [CodeBuddy] 选入 %d 只" % len(out))
            return out
    except Exception as ex:
        print("  [CodeBuddy] 调用失败（跳过）：%s" % ex)
    return []


def main():
    use_cb = "--codebuddy" in sys.argv
    dry = "--dry" in sys.argv
    top = TOP
    for i, a in enumerate(sys.argv):
        if a == "--top" and i + 1 < len(sys.argv):
            try:
                top = int(sys.argv[i + 1])
            except ValueError:
                pass

    print("=== PC 模拟精选精炼 ===")
    cands = gather_from_candidates_quant()
    if use_cb:
        cands += gather_from_codebuddy()

    # 去重（按裸 code 保留最高分）+ 排序
    best = {}
    for c in cands:
        b = _bare(c["code"])
        if not b:
            continue
        if b not in best or c["score"] > best[b]["score"]:
            best[b] = c
    ranked = sorted(best.values(), key=lambda x: x["score"], reverse=True)
    picks = ranked[:top]

    for p in picks:
        print("  ★ %s %s 得分%.1f 来源%s" % (p["code"], p["name"], p["score"], p["src"]))

    if dry:
        print("[dry] 不写文件")
        return

    os.makedirs(OUT_DIR, exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump([{"code": p["code"], "name": p["name"],
                    "score": round(p["score"], 1), "price": 0.0} for p in picks],
                  f, ensure_ascii=False, indent=1)
    print("✅ 已写 %s (%d 只)" % (OUT, len(picks)))


if __name__ == "__main__":
    main()
