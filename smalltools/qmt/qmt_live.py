# -*- coding: utf-8 -*-
"""QMT 实盘持仓（qmt_live 账户）独立事实源 + 与 PC 持仓视图合并（2026-11-19）。

用户口径：exe 端新增 `qmt_live` 账户，对应 QMT 真实持仓（银泰证券），
与 pc 精选(quant_auto) 同级别，**单向**：QMT → PC 视图，绝不被 APK 云端镜像覆盖。

为什么独立文件而不是直接写 data/holdings.json：
  `_holdings_mirror_apply.apply()` 每轮用 APK 镜像**全量重建** _holdings.json，
  任何写进去的 qmt_live 持仓下一轮就会被抹掉。故：
    1) QMT 持仓事实源 = data/_qmt_live_positions.json（本模块写，镜像不碰）；
    2) 每次镜像重建后调 `merge_into_view()` 把 qmt_live 合并进 _holdings.json
       + holdings_accounts.json 供所有下游（做T/复盘/推送/APK自选页）读取。

代码格式边界：xtquant 返回 600000.SH，统一走 core.trading.instrument.normalize
转内部 secid(sh600000)，与项目其余部分一致（不统一内部格式为 QMT 格式）。

CLI:
  python smalltools/qmt/qmt_live.py --sync      # 从 QMT API 查持仓 → 写独立事实源（需总闸+子闸/QMT就绪）
  python smalltools/qmt/qmt_live.py --merge     # 把事实源合并进 PC 持仓视图
  python smalltools/qmt/qmt_live.py --show      # 显示当前 qmt_live 持仓
  python smalltools/qmt/qmt_live.py --selftest  # mock 测试（不依赖 QMT）
"""
from __future__ import print_function
import argparse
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
try:
    from util import bootstrap as _bootstrap
    ROOT = _bootstrap.repo_root()
except Exception:  # noqa: BLE001
    pass

PATH = os.path.join(ROOT, "data", "_qmt_live_positions.json")     # 独立事实源
EXPORT = os.path.join(ROOT, "data", "qmt_bridge", "positions_export.json")
HOLDINGS = os.path.join(ROOT, "data", "holdings.json")
ACCOUNTS = os.path.join(ROOT, "data", "holdings_accounts.json")
ACCOUNT_ID = "qmt_live"
ACCOUNT_LABEL = "QMT实盘·银泰证券"


def _now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _notify_apk():
    """QMT 持仓变化后重建并发布 push_latest.json 给 APK（像 PC 精选那样走 COS）。
    失败静默（不影响事实源落盘），下一轮选股发布也会顺带带上。
    """
    try:
        from push import push_bundle as PB 
        return bool(PB.publish_push_bundle("qmt_live_sync", force=True))
    except Exception:  # noqa: BLE001
        return False


def _to_secid(code):
    """QMT 码/任意形态 → 内部 secid，走 instrument 单一事实源。"""
    try:
        from core.trading.instrument import to_secid
        return to_secid(code)
    except Exception:  # noqa: BLE001
        c = str(code or "")
        if "." in c:
            num, mkt = c.split(".", 1)
            return mkt.lower() + num
        return c


def _load_daily_qmt_positions():
    """2026-12-29：positions_export 为空时，从当日持仓日报兜底 QMT 实盘持仓。"""
    p = os.path.join(ROOT, "data", "holdings_daily_latest.json")
    try:
        with open(p, encoding="utf-8") as f:
            doc = json.load(f) or {}
    except (OSError, ValueError):
        return []
    hdr = [str(x) for x in (doc.get("header") or [])]
    try:
        ia, ic, iq, ip = (hdr.index("账户"), hdr.index("代码"),
                          hdr.index("数量"), hdr.index("成本"))
    except ValueError:
        ia, ic, iq, ip = 0, 2, 3, 4
    out = []
    for r in (doc.get("rows") or []):
        if "QMT" not in str(r[ia] if ia < len(r) else ""):
            continue
        c6 = str(r[ic] if ic < len(r) else "")[-6:]
        if len(c6) != 6:
            continue
        try:
            qty = int(float(r[iq] if iq < len(r) else 0))
            avg = float(r[ip] if ip < len(r) else 0)
        except (TypeError, ValueError):
            continue
        if qty <= 0:
            continue
        out.append({"code": c6, "name": "", "qty": qty, "avg": avg, "can_use": qty})
    return out


def load():
    """读 QMT 持仓事实源 → list[{code,name,qty,avg,cost,...}]。"""
    try:
        with open(PATH, encoding="utf-8") as f:
            d = json.load(f)
        rows = d.get("positions") or [] if isinstance(d, dict) else []
        if rows:
            return rows
    except (OSError, ValueError):
        pass
    return _load_daily_qmt_positions()


def save(positions, account="", source="qmt_api"):
    """原子写 QMT 持仓事实源。"""
    doc = {
        "updated": _now(), "account_id": account or os.environ.get("QMT_ACCOUNT", ""),
        "source": source, "positions": positions,
    }
    tmp = PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    os.replace(tmp, PATH)
    return PATH


def _names_for(secids):
    """轻量名称映射：候选池 names → 腾讯实时兜底（只查缺的几只，失败留空）。"""
    out = {}
    try:
        with open(os.path.join(ROOT, "data", "picks", "candidate_universe.json"),
                  encoding="utf-8") as f:
            names = (json.load(f) or {}).get("names") or {}
        for s in secids:
            if s in names:
                out[s] = names[s]
    except (OSError, ValueError):
        pass
    # 2026-12-25 修：先用本地名称库补齐（此前 588170 不在 candidate names →
    # 每次持仓页刷新都同步发起腾讯实时请求，单次 ~1.8s，切页卡顿主因）。
    try:
        from util.code_name import resolve_name
        for s in list(secids):
            if s in out:
                continue
            nm = resolve_name(s, fallback="", strict=False)
            if nm:
                out[s] = nm
    except Exception:  # noqa: BLE001
        pass
    missing = [s for s in secids if s not in out and len(s) >= 8]
    if missing:
        try:
            from market.rt_quote import rt_quote
            q = rt_quote(missing) or {}
            for k, v in q.items():
                if isinstance(v, dict) and v.get("name"):
                    out[k] = v["name"]
        except Exception:
            pass
    return out


def _sig(positions):
    return [(str(p.get("code") or "")[-6:], int(p.get("qty") or 0),
             round(float(p.get("avg") or 0.0), 4)) for p in (positions or [])]


def sync_from_export(log=None):
    """从 QMT 策略导出的 positions_export.json 同步 qmt_live 事实源。

    WBO.py 的 `POSITIONS_EXPORT` 每轮导出真实账户持仓（xtquant 直连在部分环境
    不可用，但策略侧 XtItClient 能读）；这是 QMT API 失败时的权威回退源。
    只在持仓内容(code/qty/avg)变化时重写文件，避免每轮无谓刷新。
    """
    try:
        with open(EXPORT, encoding="utf-8") as f:
            doc = json.load(f) or {}
    except (OSError, ValueError) as e:
        return {"ok": False, "error": "读取持仓导出失败: %s" % e}
    raw = doc.get("positions") or []
    secids = []
    for p in raw:
        s = _to_secid(p.get("code") or p.get("secid") or "")
        if s:
            secids.append(s)
    names = _names_for(secids)
    positions = []
    for p in raw:
        secid = _to_secid(p.get("code") or p.get("secid") or "")
        c6 = "".join(ch for ch in secid if ch.isdigit())[-6:]
        if len(c6) != 6:
            continue
        # 2026-12-07：QMT 极简版不同版本导出的键名不一致（新版 qty/avg，旧版
        # volume/open_price/avg_price）。只认一种会把数量/成本读成 0，进而让
        # _holdings.json 的 cost 全空（盈亏/止损/做T全部失效）。这里多键兼容；
        # can_use 允许真 0（T+1 当日买入不可卖），缺键才回落到 qty。
        _qty = p.get("qty")
        if _qty in (None, ""):
            _qty = p.get("volume")
        if _qty in (None, ""):
            _qty = p.get("m_nVolume")
        _avg = p.get("avg")
        if _avg in (None, "", 0, 0.0):
            for _k in ("avg_price", "avg_cost", "open_price", "cost_price",
                       "m_dOpenPrice", "m_dAvgPrice"):
                _v = p.get(_k)
                if _v not in (None, "", 0, 0.0):
                    _avg = _v
                    break
        _cu = p.get("can_use")
        if _cu is None:
            _cu = p.get("canUse")
        if _cu is None:
            _cu = _qty
        # 旧版导出实测 volume=None 但 can_use 有值 → 用 can_use 兜底持仓量，
        # 否则会把「有仓」写成 qty=0，合并视图后持仓直接消失。
        if _qty in (None, "", 0, 0.0) and _cu not in (None, ""):
            _qty = _cu
        positions.append({
            "code": c6, "name": names.get(secid) or p.get("name") or c6,
            "secid": secid, "qty": int(_qty or 0),
            "can_use": int(_cu or 0), "avg": float(_avg or 0.0),
        })
    changed = _sig(positions) != _sig(load())
    if changed:
        save(positions, account=os.environ.get("QMT_ACCOUNT", ""),
             source="qmt_strategy_export")
        if log:
            log("[qmt_live] 已从 QMT 策略导出同步 %d 只持仓" % len(positions))
    return {"ok": True, "n": len(positions), "changed": changed,
            "source": "qmt_strategy_export", "export_ts": doc.get("ts")}


def publish_to_apk():
    """公开包装：qmt_live 持仓变化后重建 push_latest 推 APK。"""
    return _notify_apk()


def fetch_from_qmt(log=None):
    """从 QMT API 查真实持仓 → 写事实源。需总闸+子闸/QMT 就绪；API 失败回退策略导出。"""
    try:
        from trade.trade_gateway import build
        gw = build("qmt", dry_run=False)
        rows = gw.positions()               # 统一网关（内部已做边界转换→内部 secid）
        positions = []
        for r in rows or []:
            secid = r.get("symbol") or r.get("secid") or ""
            positions.append({
                "code": "".join(ch for ch in secid if ch.isdigit())[-6:],
                "name": r.get("name", ""),
                "qty": int(r.get("qty") or 0),
                "avg": float(r.get("avg_cost") or 0.0),
                "secid": secid,
                "xt": r.get("xt") or (secid[:2].upper() + "" if not secid else ""),
                "market_value": float(r.get("market_value") or 0.0),
                "pnl_pct": float(r.get("pnl_pct") or 0.0),
            })
        save(positions, source="qmt_api")
        pushed = _notify_apk()
        if log:
            log("[qmt_live] QMT 持仓 %d 只已写入事实源；推送APK=%s" % (
                len(positions), "OK" if pushed else "待下轮"))
        return {"ok": True, "n": len(positions), "apk_push": pushed}
    except Exception as e:  # noqa: BLE001
        if log:
            log("[qmt_live] QMT API 持仓查询失败，回退策略导出: %s" % str(e)[:100])
        fb = sync_from_export(log)
        if not fb.get("ok"):
            return {"ok": False, "error": "%s: %s" % (type(e).__name__, e),
                    "fallback": fb.get("error")}
        pushed = _notify_apk() if fb.get("changed") else False
        return {"ok": True, "n": fb["n"], "source": fb["source"],
                "changed": fb.get("changed"), "apk_push": pushed,
                "fallback_reason": "%s: %s" % (type(e).__name__, e)}


def merge_into_view(log=None):
    """把 qmt_live 事实源合并进 data/holdings.json + holdings_accounts.json。

    只替换 qmt_live 账户的持仓，其它账户（APK 镜像）原样保留。
    供 _holdings_mirror_apply.apply() 末尾调用，避免镜像重建抹掉 qmt_live。
    """
    try:
        qpos = load()
        with open(HOLDINGS, encoding="utf-8") as f:
            cur = json.load(f)
        if not isinstance(cur, list):
            cur = []
        # 保留非 qmt_live 账户
        kept = [h for h in cur if isinstance(h, dict)
                and str(h.get("account") or "") != ACCOUNT_ID]
        # 2026-11-25 审查P0修：按 code 保留旧 wave 状态字段，否则重建会抹掉
        # wave_sold_ratio/wave_peak → 追踪止盈状态机断裂
        old_wave = {}
        for h in cur:
            if isinstance(h, dict) and str(h.get("account") or "") == ACCOUNT_ID:
                c6old = str(h.get("code") or "")[-6:]
                old_wave[c6old] = h
        for p in qpos:
            c6 = str(p.get("code") or "")[-6:]
            if len(c6) < 6:
                continue
            _ow = old_wave.get(c6) or {}
            _avg = float(p.get("avg") or 0.0)
            # 2026-12-07：可转债（110/111/113/118/123/127/128）是 T+0 可当日回转，
            # A 股是 T+1；can_use 必须原样带上，否则下游做T/回转会误判可卖数量。
            _is_cb = c6.startswith(("110", "111", "113", "118", "123", "127", "128"))
            _item = {
                "code": c6, "name": p.get("name") or c6,
                "secid": p.get("secid") or ("sh" + c6 if c6[0] in "69" else "sz" + c6),
                "qty": int(p.get("qty") or 0),
                # 2026-12-07：下游两套字段都在读（position_diag/holdings_mgmt 读 cost，
                # holdings_daily_mail/stop_order 读 avg），旧版只写 avg → cost 恒空。
                "cost": (_avg or None), "avg": _avg, "avg_buy_price": _avg,
                # 成本缺失必须显式标记：否则盈亏会被静默算成 0（假 0 比空更危险）
                "cost_missing": (_avg <= 0),
                "can_use": int(p.get("can_use") or 0),
                "available_mode": "T+0" if _is_cb else "T+1",
                "t0_ready": bool(_is_cb),
                "path": "", "sector": "", "note": p.get("note") or "QMT实盘持仓",
                "thresholds": [], "account": ACCOUNT_ID,
            }
            for _wk in ("wave_sold_ratio", "wave_peak", "wave_half_sold", "wave_pending_exit",
                        "wave_t_keep", "mode", "locked", "core", "live",
                        "exit_cap_done", "exit_cap_keep",
                        "exit_cap_price", "exit_cap_ratio"):  # 2026-12-24 逐票清仓上限 UI 参数与状态
                if _wk in _ow:
                    _item[_wk] = _ow[_wk]
            kept.append(_item)
        if kept != cur:
            # 2026-12-07：改原子写（tmp+replace）。旧版 open("w") 在守护崩溃/断电时
            # 会把 _holdings.json 截断，下次读失败=持仓全丢。
            _tmp = HOLDINGS + ".tmp"
            with open(_tmp, "w", encoding="utf-8") as f:
                json.dump(kept, f, ensure_ascii=False, indent=2)
            os.replace(_tmp, HOLDINGS)
    except (OSError, ValueError) as e:
        if log:
            log("[qmt_live] 合并持仓视图失败: %s" % e)
        return {"ok": False, "error": str(e)}

    # 2026-12-29 用户口径：PC账户已移除，账户分组只保留 qmt_live（代替 PC 账户推送 APK）
    try:
        doc = {}
        if os.path.exists(ACCOUNTS):
            with open(ACCOUNTS, encoding="utf-8") as f:
                doc = json.load(f) or {}
        groups = {ACCOUNT_ID: {
            "label": ACCOUNT_LABEL,
            "positions": [
                {"code": str(p.get("code") or "")[-6:], "name": p.get("name") or "",
                 "qty": int(p.get("qty") or 0), "avg": float(p.get("avg") or 0.0)}
                for p in qpos
            ],
        }}
        # 2026-12-30：paper 模拟账户代替 PC 账户，与 QMT 账户并列推送 APK
        try:
            from push import push_bundle as _PB
            _ph = _PB.paper_holdings_section()
            groups["paper"] = {
                "label": "paper模拟盘",
                "positions": [
                    {"code": r[0], "name": r[1], "qty": r[2], "avg": r[3]}
                    for r in (_ph.get("rows") or [])
                ],
            }
        except Exception:  # noqa: BLE001
            pass
        doc["accounts"] = groups
        doc["updated"] = _now()
        with open(ACCOUNTS, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=2)
    except (OSError, ValueError) as e:
        if log:
            log("[qmt_live] 合并账户分组失败: %s" % e)
        return {"ok": False, "error": str(e)}
    return {"ok": True, "n": len(qpos)}


def selftest():
    """mock 测试：四种代码格式互转 + 事实源读写 + 合并（用临时目录，不碰真实数据）。"""
    import tempfile
    global PATH, HOLDINGS, ACCOUNTS
    orig = (PATH, HOLDINGS, ACCOUNTS)
    tmpd = tempfile.mkdtemp(prefix="qmt_live_test_")
    try:
        PATH = os.path.join(tmpd, "qmt_pos.json")
        HOLDINGS = os.path.join(tmpd, "holdings.json")
        ACCOUNTS = os.path.join(tmpd, "_accounts.json")
        cases = [
            ("600000.SH", "sh600000"), ("000001.SZ", "sz000001"),
            ("sh600000", "sh600000"), ("600000", "sh600000"),
            ("430047.BJ", "bj430047"),
        ]
        for raw, exp in cases:
            got = _to_secid(raw)
            assert got == exp, "to_secid(%s)=%s 期望 %s" % (raw, got, exp)
        save([{"code": "600000", "name": "浦发银行", "qty": 1000, "avg": 8.0,
               "secid": "sh600000", "xt": "600000.SH"}])
        # 预置一个 APK 账户持仓 + 一个旧 qmt_live（应被替换）
        with open(HOLDINGS, "w", encoding="utf-8") as f:
            json.dump([
                {"code": "510500", "account": "main", "qty": 100, "name": "中证500ETF"},
                {"code": "999999", "account": "qmt_live", "qty": 1, "name": "旧"},
            ], f)
        with open(ACCOUNTS, "w", encoding="utf-8") as f:
            json.dump({"accounts": {"main": {"label": "apk 精选", "positions": []}}}, f)
        r = merge_into_view()
        assert r["ok"], r
        with open(HOLDINGS, encoding="utf-8") as f:
            out = json.load(f)
        accts = {h.get("account") for h in out}
        assert "qmt_live" in accts and "main" in accts, accts
        assert not any(h.get("code") == "999999" for h in out), "旧 qmt_live 未清除"
        qpos = [h for h in out if h.get("account") == "qmt_live"]
        assert len(qpos) == 1 and qpos[0]["code"] == "600000", qpos
        with open(ACCOUNTS, encoding="utf-8") as f:
            adoc = json.load(f)
        assert adoc["accounts"]["qmt_live"]["label"] == ACCOUNT_LABEL
        return {"ok": True, "cases": len(cases), "note": "格式互转+事实源+合并 全通过"}
    finally:
        PATH, HOLDINGS, ACCOUNTS = orig


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sync", action="store_true", help="从 QMT API 查持仓写事实源（失败回退策略导出）")
    ap.add_argument("--sync-export", action="store_true", help="只从 QMT 策略 positions_export 同步事实源")
    ap.add_argument("--merge", action="store_true", help="合并事实源进 PC 持仓视图")
    ap.add_argument("--show", action="store_true", help="显示 qmt_live 持仓")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        print(json.dumps(selftest(), ensure_ascii=False, indent=1))
    elif a.sync:
        print(json.dumps(fetch_from_qmt(), ensure_ascii=False, indent=1))
    elif a.sync_export:
        print(json.dumps(sync_from_export(), ensure_ascii=False, indent=1))
    elif a.merge:
        print(json.dumps(merge_into_view(), ensure_ascii=False, indent=1))
    elif a.show:
        print(json.dumps(load(), ensure_ascii=False, indent=1))
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
