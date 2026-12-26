# -*- coding: utf-8 -*-
"""抄底扫描（PC/exe 侧，2026-10-14）—— 与 APK 抄底 tab 同口径。

四路来源合并：
  ① 连跌榜：连跌 ≥ 8 天
  ② 超跌  ：连跌 ≥4 且 连跌段跌幅 ≥12% 且 RSI6 ≤25 且 WR10 ≥80
  ③ ETF低吸：etf_dip usecase 命中
  ④ 埋伏  ：sector_ambush usecase 命中（热门/周期）

扫描池 = ETF持仓池 ∪ 近一年成交额Top（见 hot_sector_pool.py），不扩全市场。
每行标注 ETF持有(基金代码) 或 无ETF持有；低吸/高抛统一用最佳口径
`_t_range.predict_range`（与做T操作表、解套分析同一事实源，2026-10-29 起）。

用法：
  python smalltools/dip/dip_scan.py            # 打印表格式结果
  python smalltools/dip/dip_scan.py --json
"""
import argparse
import json
import os
import sys
import time
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

ROOT = os.path.normpath(os.path.join(HERE, ".."))
for _p in (HERE, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# 2026-12-02：smalltools 子目录重构后，懒加载的 _hot_sector_pool 需一级子目录在 path 上
try:
    from util import bootstrap as _bs_path 
    _bs_path.ensure_path()
    ROOT = _bs_path.repo_root()
except Exception:
    pass


def _f(d, *keys, default=0.0):
    for k in keys:
        if isinstance(d, dict) and d.get(k) is not None:
            try:
                return float(d[k])
            except Exception:
                pass
    return default


def _bars(store, code, limit=250):
    for k in (code, code):
        v = store.get(k)
        if v:
            b = v.get("snaps") if isinstance(v, dict) else v
            return list(b)[-limit:]
    tail = str(code)[-6:]
    for k, v in store.items():
        if str(k)[-6:] == tail:
            b = v.get("snaps") if isinstance(v, dict) else v
            if b:
                return list(b)[-limit:]
    return []


def _streak(bars):
    """连跌天数（跳过平盘/停牌日 0.00%，与 dip_stock_signal 同口径）。"""
    n = 0
    for b in reversed(bars):
        cp = _f(b, "changePct")
        if cp < 0:
            n += 1
        elif abs(cp) < 0.01:
            continue
        else:
            break
        if n >= 15:
            break
    return n


def scan(store=None, use_activity=True, with_usecases=False, notify=False):
    """返回 list[dict]：四源合并后的抄底候选。

    with_usecases=False 时只做本地连跌榜/超跌扫描（快、不走网络）；
    True 时额外跑 etf_dip / sector_ambush 打来源标记（会联网，GUI 里用）。
    """
    if store is None:
        try:
            from kline.kline_store import load_store
            store = load_store()
        except Exception:
            return []
    try:
        from tools.data import hot_sector_pool as hsp 
        pool = hsp.build_pool(use_activity=use_activity)
    except Exception:
        pool = {}
    try:
        from market import market_support as ms 
        mkt = ms.market_bias(store)
    except Exception:
        mkt = {"bias": 0.0}

    rows = {}
    for bare, meta in pool.items():
        bars = _bars(store, bare)
        if len(bars) < 25:
            continue
        st = _streak(bars)
        if st < 4:
            continue
        ck = _f(bars[-1], "close")
        ck0 = _f(bars[-1 - st], "close")
        drop = (ck0 / ck - 1.0) * 100 if ck > 0 else 0.0
        w = bars[-21:]
        cl = [_f(b, "close") for b in w]
        up = dn = 0.0
        for i in range(max(1, len(cl) - 6), len(cl)):
            d = cl[i] - cl[i - 1]
            if d > 0:
                up += d
            else:
                dn -= d
        rsi = up / (up + dn) * 100 if up + dn > 0 else 50.0
        hh = max(_f(b, "high") for b in w[-10:])
        ll = min(_f(b, "low") for b in w[-10:])
        wr = (hh - ck) / (hh - ll) * 100 if hh > ll else 0.0
        amt20 = sum(_f(b, "volume") * _f(b, "close") for b in w) / len(w) if w else 0.0

        srcs = []
        if st >= 8:
            srcs.append("连跌榜")
        if st >= 4 and drop >= 12 and rsi <= 25 and wr >= 80:
            srcs.append("超跌")
        if not srcs:
            continue

        # 2026-10-29：低吸/高抛统一用最佳口径 _t_range.predict_range（与做T操作表/解套分析一致），
        # 不再自算「预测日线均价 ± 振幅半幅」，避免各页面区间口径分裂。
        amp = 0.0
        center = None
        dip_lo = dip_hi = 0.0
        try:
            from t.t_range import predict_range as _predict_range
            _pr = _predict_range(bars) or {}
            _lo = float(_pr.get("pred_low") or 0)
            _hi = float(_pr.get("pred_high") or 0)
            if _lo > 0 and _hi > _lo:
                amp = float(_pr.get("amp_pct") or 0.0)
                # 预测中枢 = base*(1+market_shift*amp/100)：低吸在均价下方、高抛在上方
                center = float(_pr.get("base") or 0) * (
                    1 + float(_pr.get("market_shift") or 0.0) * amp / 100.0)
                center = min(max(center, _lo), _hi)
                dip_lo, dip_hi = _lo, _hi
        except Exception:
            center = None
        if center is None:
            # 兜底（predict_range 不可用时）：预测日线均价 ± 振幅中位数半幅
            tp = [(_f(b, "high") + _f(b, "low") + _f(b, "close")) / 3.0 for b in bars[-11:]]
            tp = [x for x in tp if x > 0]
            if not tp:
                continue
            center = 0.7 * tp[-1] + 0.3 * (sum(tp[-10:]) / len(tp[-10:]))
            amps = []
            for i in range(1, len(bars)):
                pc = _f(bars[i - 1], "close")
                if pc > 0:
                    amps.append((_f(bars[i], "high") - _f(bars[i], "low")) / pc * 100)
            amps.sort()
            amp = amps[len(amps) // 2] if amps else 0.0
            try:
                from market import market_support as _ms 
                center = _ms.apply_bias_to_center(center, mkt.get("bias", 0.0), amp)
            except Exception:
                pass
            half = center * amp / 200.0
            dip_lo, dip_hi = center - half, center + half
        rows[bare] = {
            "name": meta.get("name") or bare,
            "code": bare,
            "sources": srcs,
            "etf_funds": meta.get("etf_funds") or [],
            "sectors": meta.get("sectors") or [],
            "streak": st,
            "drop": round(drop, 2),
            "rsi": round(rsi, 1),
            "wr": round(wr, 1),
            "amt_yi": round(amt20 / 1e8, 2),
            "low": "%.2f~%.2f" % (dip_lo, center),
            "high": "%.2f~%.2f" % (center, dip_hi),
            "amp": round(amp, 2),
            "advice": "短线反弹·持≤3日",
        }

    # ③④ usecase 来源标记（失败静默跳过；默认关闭，避免联网拖慢）
    for uc, tag in ((("etf_dip", "ETF低吸"), ("sector_ambush", "埋伏")) if with_usecases else ()):
        try:
            sys.path.insert(0, os.path.join(ROOT, "app", "src", "main", "assets", "usecases"))
            import usecase_pipeline as up
            from kline.kline_store import load_store as _ls
            cache = {}
            for k, v in store.items():
                cache[k] = v
            runner = up.UseCaseRunner(uc, cache=cache)
            res = runner.run(with_stages=True)
            codes = set()
            def _walk(o):
                if isinstance(o, dict):
                    for r in (o.get("rows") or []):
                        if isinstance(r, dict) and r.get("code"):
                            codes.add(str(r["code"])[-6:])
                    for v in o.values():
                        _walk(v)
                elif isinstance(o, list):
                    for v in o:
                        _walk(v)
            _walk(res.get("stages") or {})
            for c in codes:
                if c in rows and tag not in rows[c]["sources"]:
                    rows[c]["sources"].append(tag)
        except Exception:
            pass

    # ── 抄底确认：指数定档(SSA) + 情绪分大盘化（2026-10-14）──
    rows_list = list(rows.values())
    try:
        from dip.dip_confirm import confirm_dips
        rows_list, _, _, _ = confirm_dips(rows_list, store)
    except Exception:
        pass

    rows_list = sorted(rows_list,
                       key=lambda r: (-len(r["sources"]), -r["drop"]))
    if notify:
        try:
            notify_signals(rows_list)
        except Exception:
            pass
    return rows_list


# ── 抄底信号 → 通知（2026-12-26 改版：三类买点闸通过 + 出现信号推通知）──
DIP_NOTIFY_STATE = os.path.join(ROOT, "data", "stats", "dip_notify_state.json")


def notify_signals(rows, asof=None, force=False):
    """三类买点闸通过的抄底信号推送通知（同一天同名单去重）。

    未通过买点闸（恐慌性 / 左侧共振 / 右侧确认买点均未出现）时不推送、也不视为抄底信号。
    """
    eligible = [r for r in (rows or []) if r.get("dip_gate_ok")]
    if not eligible:
        try:
            from dip.dip_confirm import index_gate
            ok, idx = index_gate()
        except Exception:  # noqa: BLE001
            ok, idx = False, {}
        return {"ok": False, "skipped": True,
                "why": "三类买点闸未通过(%s)" % ((idx or {}).get("note") or (idx or {}).get("label") or "无买点")}
    eligible = sorted(eligible, key=lambda r: (-len(r.get("sources") or []),
                                               -float(r.get("drop") or 0)))[:12]
    day = str(asof or eligible[0].get("date") or "")
    if not day:
        try:
            import datetime
            day = datetime.date.today().isoformat()
        except Exception:  # noqa: BLE001
            day = ""
    key = "%s|%s" % (day, ",".join(sorted(str(r.get("code") or "") for r in eligible)))
    state = {}
    try:
        with open(DIP_NOTIFY_STATE, encoding="utf-8") as f:
            state = json.load(f) or {}
    except Exception:  # noqa: BLE001
        state = {}
    if not force and state.get("last_key") == key:
        return {"ok": False, "skipped": True, "why": "同日同名单已通知"}
    bp_label = eligible[0].get("buy_point_label") or "买点"
    bp_note = eligible[0].get("buy_point_note") or ""
    title = "🔻 抄底信号 %s（%d只｜%s）" % (day or "今日", len(eligible), bp_label)
    lines = [
        "买点闸通过：%s（%s）" % (bp_label, bp_note),
        "抄底候选 %d 只（仅信号·非自动下单；左侧小仓/右侧确认后分批）：" % len(eligible),
    ]
    for i, r in enumerate(eligible, 1):
        lines.append("%d. %s %s 连跌%s 段跌%.1f%% RSI%.1f WR%.1f 低吸%s 高抛%s ｜%s" % (
            i, r.get("code") or "", r.get("name") or "",
            r.get("streak"), float(r.get("drop") or 0), float(r.get("rsi") or 0),
            float(r.get("wr") or 0), r.get("low") or "—", r.get("high") or "—",
            "+".join(r.get("sources") or [])))
    content = "\n".join(lines)
    sent = False
    try:
        from push import push_channel as PC
        cfg = PC.load_notify_cfg() or {}
        sent = bool(PC.push(title, content, cfg, kind="signal", relay=False, force=bool(force)))
        if not sent:
            try:
                PC._record_notify(title, content, "signal")
            except Exception:  # noqa: BLE001
                pass
        try:
            PC.relay_push(title, content, cfg, kind="signal", force=True)
        except Exception:  # noqa: BLE001
            pass
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)[:120], "title": title}
    try:
        os.makedirs(os.path.dirname(DIP_NOTIFY_STATE), exist_ok=True)
        with open(DIP_NOTIFY_STATE, "w", encoding="utf-8") as f:
            json.dump({"last_key": key, "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                       "title": title}, f, ensure_ascii=False, indent=1)
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, "title": title, "content": content, "sent": sent}


def _main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--notify", action="store_true", help="出现抄底信号推送到通知")
    ap.add_argument("--with-usecase", action="store_true", help="额外跑 etf_dip/sector_ambush 打来源标记（联网，慢）")
    a = ap.parse_args()
    rows = scan(with_usecases=a.with_usecase, notify=a.notify)
    if a.json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
        return
    print("抄底候选 " + str(len(rows)) + " 只（连跌≥8 或 连跌≥4+段跌≥12%+RSI6≤25+WR10≥80）\n")
    print("%-14s %-20s %-10s %-5s %-6s %-5s %-5s %-7s %-14s %-14s %s"
          % ("来源", "ETF", "名称", "连跌", "段跌%", "RSI", "WR", "成交额", "低吸", "高抛", "建议"))
    print("-" * 118)
    for r in rows:
        etf = ("✅" + "·".join(r["etf_funds"])) if r["etf_funds"] else "无"
        print("%-14s %-20s %-10s %-5d %-6.1f %-5.1f %-5.1f %-7.2f %-14s %-14s %s"
              % ("+".join(r["sources"]), etf, r["name"][:10], r["streak"],
                 r["drop"], r["rsi"], r["wr"], r["amt_yi"],
                 r["low"], r["high"], r["advice"]))


if __name__ == "__main__":
    _main()
