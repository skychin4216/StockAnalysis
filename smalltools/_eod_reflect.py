"""收盘自我反思 agent（2026-11-12）

收集当日真实操作数据 —— 选股台账(引擎实盘 _pick_ledger.jsonl)、做T/反T 台账
(data/t_ledger/trades.jsonl + APK 镜像)、大盘环境(state3 + 指数涨跌) —— 交给 LLM
（ai_config.resolve_provider，与 _agent_score_layer 同路径）做结构化自我反思：
大盘环境评估 / 选股复盘 / 做T反T 复盘 / 改进建议 / 风险提醒。

无 key 或调用失败 → 退回规则化启发式总结（始终产出报告，离线可跑）。

CLI:
    python _eod_reflect.py [--date YYYY-MM-DD] [--push] [--no-llm]
守护接入：15:20 收盘复盘之后跑一次（guard: rhythm_need_flag('eod_reflect')）。
"""
import os
import sys
import json
import datetime

HERE = os.path.dirname(os.path.abspath(__file__))


def _today():
    return datetime.date.today().strftime("%Y-%m-%d")


def _load_jsonl(path):
    out = []
    if not os.path.exists(path):
        return out
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except Exception:
                    pass
    except OSError:
        pass
    return out


def _pick_ledger_rows():
    """引擎实盘选股台账（data/selection_records/**/*.jsonl）。"""
    base = os.path.join(HERE, "data", "selection_records")
    files = []
    if os.path.isdir(base):
        for root, _, fs in os.walk(base):
            for fn in fs:
                if fn.endswith(".jsonl"):
                    files.append(os.path.join(root, fn))
    rows = []
    for p in files:
        rows += _load_jsonl(p)
    return rows


def _t_ledger_rows():
    """做T/反T 台账：PC data/t_ledger/trades.jsonl + APK 镜像(_records/cloud/*/data.json)。"""
    rows = _load_jsonl(os.path.join(HERE, "data", "t_ledger", "trades.jsonl"))
    cloud = os.path.join(HERE, "_records", "cloud")
    if os.path.isdir(cloud):
        for root, _, fs in os.walk(cloud):
            for fn in fs:
                if fn == "data.json":
                    rows += _load_jsonl(os.path.join(root, fn))
    return rows


def _today_picks(date):
    return [r for r in _pick_ledger_rows() if (r.get("date") or "").startswith(date)]


def _t_split(rows, date):
    """当日做T/反T 开仓笔数（开仓腿计：正T=T_BUY/BUY，反T=RT_SELL）。"""
    t_open = t_close = t_win = 0
    rt_open = rt_close = rt_win = 0
    for r in rows:
        d = (r.get("date") or "")
        if not d.startswith(date):
            continue
        side = (r.get("side") or (r.get("tradeType") or "")).upper()
        if side in ("T_BUY", "BUY"):
            t_open += 1
            if (r.get("status") or "") == "CLOSED":
                t_close += 1
            if (r.get("profit") or 0) > 0:
                t_win += 1
        elif side == "RT_SELL":
            rt_open += 1
            if (r.get("status") or "") == "CLOSED":
                rt_close += 1
            if (r.get("profit") or 0) > 0:
                rt_win += 1
    return {"正T": {"open": t_open, "closed": t_close, "win": t_win},
            "反T": {"open": rt_open, "closed": rt_close, "win": rt_win}}


def _market_env():
    try:
        import _kline_store as KS
        idx = ((KS.load_store() or {}).get("sh000001") or {}).get("snaps") or []
        if len(idx) >= 2:
            last = idx[-1]
            prev = idx[-2]
            chg = (last.get("close") - prev.get("close")) / prev.get("close") * 100 if prev.get("close") else 0
            try:
                import _market_env as ME
                state = ME.state3(idx)
                if isinstance(state, dict):
                    state = state.get("label") or state.get("state3") or "?"
            except Exception:
                state = "?"
            return {"date": str(last.get("date")), "chg": round(chg, 2),
                    "close": last.get("close"), "state3": state}
    except Exception:
        pass
    return {"date": _today(), "chg": None, "close": None, "state3": "?"}


def build_context(date):
    picks = _today_picks(date)
    trows = _t_ledger_rows()
    tsplit = _t_split(trows, date)
    menv = _market_env()
    by_period = {}
    for r in picks:
        p = r.get("period") or r.get("cycle") or "?"
        by_period[p] = by_period.get(p, 0) + 1
    picks_list = [{"code": r.get("code"), "name": r.get("name"), "score": r.get("score"),
                   "period": r.get("period") or r.get("cycle"), "strategy": r.get("strategy")}
                  for r in picks[:30]]
    return {
        "date": date,
        "market": menv,
        "picks_count": len(picks),
        "picks_by_period": by_period,
        "picks_list": picks_list,
        "t_split": tsplit,
    }


LLM_SYS = (
    "你是 A股 量化交易员的收盘复盘教练。基于当日真实操作数据（选股、做T/反T、大盘环境）"
    "做简洁、可执行的自我反思与总结。只输出 Markdown，分五节："
    "一、大盘环境评估；二、选股复盘（是否贴合当日环境、有无追高/踩雷）；"
    "三、做T/反T 复盘（方向是否契合大盘高开/低开、胜率如何）；"
    "四、改进建议（按优先级，≤5 条，必须可落地）；五、风险提醒。"
    "不要寒暄、不要罗列无关理论、不要超过 1200 字。"
)


def _call_llm(user_p):
    ai_config = None
    try:
        import ai_config  # 守护运行时由环境路径注入（与 _agent_score_layer 同路径）
    except Exception:
        ai_config = None
    if ai_config is None:
        # 兜底：尝试把 AutoQuant/autoquant 加入搜索路径
        for cand in (os.path.join(HERE, "..", "AutoQuant", "autoquant"),
                     os.path.join(HERE, "AutoQuant", "autoquant")):
            if os.path.isdir(cand) and cand not in sys.path:
                sys.path.insert(0, cand)
        try:
            import ai_config  # noqa: F811
        except Exception as e:  # noqa: BLE001
            return None, "no_ai_config:%s" % e
    prov = ai_config.resolve_provider()
    if not prov or not prov.get("api_key"):
        return None, "no_key"
    url = prov["base_url"].rstrip("/") + "/chat/completions"
    payload = {
        "model": prov.get("default_model") or prov.get("model") or "doubao-seed-2-0-pro-260215",
        "messages": [{"role": "system", "content": LLM_SYS},
                     {"role": "user", "content": "当日操作数据：\n" + user_p}],
        "temperature": 0.4,
        "max_tokens": 1400,
    }
    try:
        import requests
        resp = requests.post(url, json=payload,
                             headers={"Authorization": "Bearer %s" % prov["api_key"]}, timeout=60)
        txt = resp.json()["choices"][0]["message"]["content"]
        return txt, None
    except Exception as e:  # noqa: BLE001
        return None, "llm_err:%s:%s" % (type(e).__name__, e)


def _heuristic(ctx):
    m = ctx["market"]
    t = ctx["t_split"]
    L = []
    L.append("# 收盘自我反思（规则启发式） %s" % ctx["date"])
    L.append("")
    chg = m.get("chg")
    L.append("## 大盘环境")
    L.append("- 状态：%s；上证 %s" % (m.get("state3"),
                                   ("%.2f%%" % chg) if chg is not None else "N/A"))
    if chg is not None:
        if chg > 0.5:
            L.append("- 大盘收涨：做T 高开/冲高优先反T(先卖后买)，警惕追高。")
        elif chg < -0.5:
            L.append("- 大盘收跌：正T 低吸思路，注意仓位与止损。")
        else:
            L.append("- 大盘平盘：正反T 均无边际，按个股支撑/阻力。")
    L.append("")
    L.append("## 选股复盘")
    L.append("- 当日引擎实盘选股 %d 只；分周期：%s" % (ctx["picks_count"], ctx["picks_by_period"]))
    if ctx["picks_list"]:
        L.append("- 示例：" + "、".join("%s(%s)" % (p["name"], p["code"])
                                         for p in ctx["picks_list"][:10]))
    L.append("")
    L.append("## 做T / 反T 复盘")
    for k, v in t.items():
        rate = (v["win"] * 100.0 / v["closed"]) if v["closed"] else 0
        L.append("- %s：开仓 %d 笔、平仓 %d 笔、盈利 %d 笔（胜率 %.1f%%）"
                 % (k, v["open"], v["closed"], v["win"], rate))
    L.append("")
    L.append("## 改进建议")
    L.append("- 选股：结合次日大盘状态(跌透/中线/强势) 复核方向；高PE/亏损候选需降权。")
    L.append("- 做T：高开优先反T(先卖后买)、低开优先正T(先买后卖)，参考 TTradeEngine.gapTDecision。")
    L.append("- 反T 仅在确认大盘弱势/个股高位时做，避免卖飞。")
    L.append("")
    L.append("> 本总结由规则启发式生成（未调用 LLM）；配置 ai_config key 后升级为 LLM 自我反思。")
    return "\n".join(L)


def reflect(date=None, log=None, use_llm=True):
    """收集当日操作 + 生成反思报告。返回 (report_text, llm_used)。"""
    log = log or (lambda s: None)
    date = date or _today()
    ctx = build_context(date)
    user_p = json.dumps(ctx, ensure_ascii=False, indent=2)
    report = None
    llm_used = False
    if use_llm:
        txt, err = _call_llm(user_p)
        if txt:
            report = "# 收盘自我反思（LLM Agent） %s\n\n%s" % (date, txt)
            llm_used = True
            log("  EOD 反思：LLM 生成成功")
        else:
            log("  EOD 反思：LLM 不可用(%s)，退回启发式" % err)
    if not report:
        report = _heuristic(ctx)
    out_dir = os.path.join(HERE, "data", "_records")
    try:
        os.makedirs(out_dir, exist_ok=True)
        with open(os.path.join(out_dir, "_eod_reflect_%s.md" % date), "w", encoding="utf-8") as f:
            f.write(report)
        log("  EOD 反思已写 data/_records/_eod_reflect_%s.md" % date)
    except OSError as e:
        log("  EOD 反思写盘失败：%s" % e)
    return report, llm_used


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=None)
    ap.add_argument("--push", action="store_true")
    ap.add_argument("--no-llm", action="store_true")
    args = ap.parse_args()
    rep, llm = reflect(args.date, use_llm=not args.no_llm)
    print(rep)
    print("\n[llm_used=%s]" % llm)
    if args.push:
        try:
            import _push_text_cli as P
            P.push_text_cli(rep[:1500], title="收盘自我反思 %s" % (args.date or _today()))
        except Exception as e:  # noqa: BLE001
            print("push 失败：%s" % e)


if __name__ == "__main__":
    main()
