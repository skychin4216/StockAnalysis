"""把「PC 推送」变成结构化 JSON（header/rows），供 APK 远程下载后直接出表格 + 图表。

## 为什么不是解析推送正文

`publish_candidates.py` 在拼文本之前本来就有结构化对象（sec["header"]/["body"]、
`_push_holdings._relay_rows_payload`），做T计划的源数据更是天然 JSON
（`data/t_plans/<date>.json`）。解析已发出的中文长文本既脆又容易丢列，所以本模块
直接读上游结构化数据，生成与 `review_bundle.py` 同构的 `items.{key}.{header,rows}`。

## 链路（全部复用既有通道）

PC: 本脚本 `publish_push_bundle()` → `data/push_latest.json` → COS `stockanalysis/quant/push_latest.json`
    （统一出口；内容指纹相同则跳过重复 PUT，`force=True` 可强制上行）
APK: 远程 → 📥 下载 →「选股/做T推送表」→ `CloudSyncManager.downloadPushBundle()`
    → `DownloadResultView.show()` → QuantUiKit 表格 + JsonChartView 图表
通知: `PushDetailActivity` 加「📊 表格/图表」按钮，读同一份本地文件出图。

⚠️ 只做旁路导出，不改动任何已发出的推送文本，对现有微信/邮件/中继零影响。
"""
from __future__ import annotations

import argparse
import datetime
import glob
import hashlib
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import re
import time

ROOT = ROOT
try:
    from util import bootstrap as _bootstrap
    ROOT = _bootstrap.repo_root()
except Exception:  # noqa: BLE001
    pass
OUT = os.path.join(ROOT, "data", "push_latest.json")
# 2026-12-09：静态大块（长线价值表/板块成分/周更宇宙）拆到独立包，主包只留动态段
STATIC_OUT = os.path.join(ROOT, "data", "push_static.json")
PUSH_KEY = "stockanalysis/quant/push_latest.json"
LEDGER = os.path.join(ROOT, "data", "selection_records", "engine_live", "pick_ledger.jsonl")
TPLAN_DIR = os.path.join(ROOT, "data", "t_plans")
PRE8_LIGHT = os.path.join(ROOT, "data", "pre8_light_parts.json")
PUSH_STATE = os.path.join(ROOT, "data", "records", "push_latest_upload.json")
FALLBACK_PICK_HEADER = ["名称", "代码", "板块", "周期", "来源", "评分", "入选价",
                        "低吸", "高抛", "入选日", "入选理由", "账户", "大盘"]
_LAST_PUSH_UPLOAD = [0.0]


def _account_label(code):
    try:
        try:
            from util import account_labels as al 
        except ImportError:
            import importlib
            al = importlib.import_module("smalltools.util.account_labels")
        return al.label(al.accounts_of_code(str(code)[-6:])[0])
    except Exception:
        return "main"


def _latest_ledger():
    """取**当日**账本最后一条有效记录（含 picks）；隔夜/空池一律返回 {}。

    2026-12-10 用户口径：没有当日选股就老实返回空，禁止拿昨天的 picks 充数。
    """
    if not os.path.isfile(LEDGER):
        return {}
    try:
        with open(LEDGER, encoding="utf-8") as f:
            lines = f.readlines()[-60:]
    except OSError:
        return {}
    for ln in reversed(lines):
        try:
            d = json.loads(ln)
        except ValueError:
            continue
        if isinstance(d, dict) and d.get("picks"):
            if str(d.get("asof") or "")[:10] != datetime.date.today().isoformat():
                continue
            return d
    return {}


def _reason_of(p):
    src = str(p.get("src") or p.get("source") or "")
    tags = str(p.get("tags") or p.get("reason") or "")
    if "auction" in src or "竞价" in tags:
        return "竞价龙头"
    if "reso" in tags or "共振" in tags:
        return "主力共振"
    if "dag" in src:
        return "DAG共振"
    if "round" in src:
        return "轮次选股"
    return tags[:20] if tags else "量价入选"


def _ledger_meta():
    out = {}
    try:
        with open(LEDGER, encoding="utf-8") as f:
            lines = f.readlines()[-500:]
    except OSError:
        lines = []
    for ln in lines:
        try:
            d = json.loads(ln)
        except ValueError:
            continue
        for p in (d.get("picks") or []):
            if not isinstance(p, dict):
                continue
            c6 = str(p.get("secid") or p.get("code") or "")[-6:]
            if c6:
                out.setdefault(c6, []).append((str(d.get("asof") or ""),
                                                str(d.get("recorded_at") or "")[11:16],
                                                _reason_of(p)))
    return out


def _source_labels():
    """code(6位) → 四类来源标签（2026-12-07 用户要求，仅用于推送表展示）。

    数据源都是已经落盘的事实：
      · `AutoQuant/data/dag_screen_latest.json` 的 `extra.wbo_scheme`
        = A/B/C → WBO主循环，LEADER_L3 → 龙头L3
      · `data/_auction_direct.json` 的 hits → 竞价直达
      · `fund_flow_pipeline` 的 ffDirectHits 若出现 → 资金流直达
    不改任何选股/下单口径，只影响「分段/来源」这一列的文字。
    """
    out = {}
    try:
        p = os.path.join(ROOT, "AutoQuant", "data", "dag_screen_latest.json")
        d = json.load(open(p, encoding="utf-8")) or {}
        for _period, rows in (d.get("result") or {}).items():
            for x in (rows or []):
                if not isinstance(x, dict):
                    continue
                c6 = str(x.get("code") or x.get("secid") or "")[-6:]
                if not c6:
                    continue
                ex = x.get("extra") or {}
                sch = str(ex.get("wbo_scheme") or "")
                if sch == "LEADER_L3":
                    out[c6] = "龙头L3"
                elif sch:
                    out[c6] = "WBO主循环"
                if ex.get("ff_direct") or ex.get("ffDirect"):
                    out[c6] = "资金流直达"
    except Exception:  # noqa: BLE001
        pass
    try:
        p = os.path.join(ROOT, "data", "_auction_direct.json")
        d = json.load(open(p, encoding="utf-8")) or {}
        for h in (d.get("hits") or []):
            c6 = str(h.get("code") or h.get("secid") or "")[-6:]
            if c6:
                out[c6] = "竞价直达"
    except Exception:  # noqa: BLE001
        pass
    return out


def _short_exit_note():
    """短线持有规则（2026-12-07 用户口径）。

    依据 D+1~D+5 区间统计：71.2% 到过 +1%、45.6% 到过 +3%，但 69.9% 先跌破 -3%。
    所以「到 +1% 不卖」「跌 3% 不止损」是收益被吃掉的主因。
    规则：+1% 卖 1/3、+3% 再卖 1/3、-3% 硬止损、自高点回撤 1.5% 清剩余。
    """
    return "短T规则:+1卖⅓/+3卖⅓/-3止损/回撤1.5清"


def _hold_codes():
    """已持仓代码（用户：锁仓个股不加短T规则）。"""
    out = set()
    try:
        arr = json.load(open(os.path.join(ROOT, "data", "holdings.json"), encoding="utf-8"))
        for h in (arr if isinstance(arr, list) else []):
            c6 = str(h.get("code") or "")[-6:]
            if c6:
                out.add(c6)
    except Exception:  # noqa: BLE001
        pass
    return out


def _tag_source_column(hdr, rows):
    """把 19 列主表的「分段/来源」列改写为四类来源标签；无标记的保留原值。

    同时给短线票的「备注」列追加短T规则（龙头L3 与已持仓票除外）。
    """
    try:
        ci = hdr.index("分段/来源")
        cc = hdr.index("代码")
    except ValueError:
        return rows
    labels = _source_labels()
    holds = _hold_codes()
    note_ci = hdr.index("备注") if "备注" in hdr else -1
    rule = _short_exit_note()
    out = []
    for r in rows:
        r = list(r)
        if len(r) > max(ci, cc):
            c6 = str(r[cc])[-6:]
            src = labels.get(c6) or ""
            if src:
                r[ci] = src
            # 短线票且非龙头、非持仓 → 追加短T规则
            if note_ci >= 0 and len(r) > note_ci:
                tag = str(r[ci])
                if ("短线" in " ".join(map(str, r))) and src != "龙头L3" and c6 not in holds:
                    if rule not in str(r[note_ci]):
                        r[note_ci] = (str(r[note_ci]).rstrip("；; ") + "；" + rule).lstrip("；")
        out.append(r)
    return out


def _indicator_gate_rows(hdr19, rows19):
    """主表指标硬闸 + 优先排序（2026-12-31 用户口径）。

    · 硬剔：KDJ K 从上向下穿 D（近3根内死叉）、MACD 刚刚变绿（红→绿 ≤2根）；
    · 优先：OBV>MAOBV 且 BOLL 中轨(MA20)上方，刚从下向上穿过均线更优先；
    按票分片读日线（绝不整库回退），单行异常保守放行。
    """
    try:
        from signals import indicator_pipeline as IG
        from kline import kline_store as KS
    except Exception:  # noqa: BLE001
        return rows19
    try:
        i_code = list(hdr19).index("代码")
    except ValueError:
        return rows19
    cache = {}
    kept = []
    for r in rows19:
        c6 = str(r[i_code] or "")[-6:]
        if len(c6) != 6:
            kept.append(r)
            continue
        g = cache.get(c6)
        if g is None:
            try:
                full = ("sh" if c6[0] in "569" else ("bj" if c6[0] in "48" else "sz")) + c6
                st = KS.load_store_for([full], bars=100) or {}
                snaps = next(iter(st.values())).get("snaps") or [] if st else []
                g = IG.run_one(snaps)
            except Exception:  # noqa: BLE001
                g = {"hard_veto": False, "priority": 0}
            cache[c6] = g
        if not g.get("hard_veto"):
            kept.append(r)
    # 回测（bt/indicator_gate_bt.py）：OBV+BB 优先应作软加分，不可盖过原动量/选股排序
    return kept


def pick_section():
    doc = _latest_ledger()
    # 2026-11-07：19 列主表由 `_useful_cols.COLS` 单一事实源生成（邮件正文表格、
    # 盘前合集 CSV、APK items.picks 共用）。列名保持稳定，APK localPick 按列名取值，
    # 列顺序变化不破坏兼容。异常时回落到函数下半部分的旧 13 列，保证推送不中断。
    try:
        try:
            from util import useful_cols as UC 
        except ImportError:
            import importlib
            UC = importlib.import_module("smalltools.util.useful_cols")
        hdr19, rows19 = UC.project(doc)
        if hdr19 and rows19:
            # 2026-12-07：来源列改写成四类（竞价直达/资金流直达/龙头L3/WBO主循环）
            rows19 = _tag_source_column(hdr19, rows19)
            # 2026-12-31：全链路统一指标硬闸（KDJ K下穿D / MACD刚变绿）+ OBV&BB均线上方优先
            rows19 = _indicator_gate_rows(hdr19, rows19)
            return {"title": "当日选股主表（19列定稿）",
                    "header": hdr19, "rows": rows19,
                    "note": "列口径=_useful_cols.COLS；定位5/机构国家队/主力成本/BB·WR·股息率/"
                            "执行5/质量4。BB(BOLL)=布林文字位置+%b，WR(10)越大越超跌；"
                            "两者只定买卖点不判方向（5日方向AUC≈0.51，不进打分）。"
                            "股息率仅高息池有值，池外为 —。机构/主力成本/基本面由最近8轮"
                            "round_tables CSV 与推送表同源 join。"}
    except Exception as _e:  # noqa: BLE001
        print("[useful_cols] 回落旧 13 列表:", _e)
    header = list(FALLBACK_PICK_HEADER)
    acc = {}
    hp = os.path.join(ROOT, "data", "holdings.json")
    try:
        for h in json.load(open(hp, encoding="utf-8")):
            if isinstance(h, dict):
                acc[str(h.get("code") or "")[-6:]] = (str(h.get("sector") or ""), _account_label(h.get("code")))
    except (OSError, ValueError):
        pass
    rows = []
    for p in (doc.get("picks") or [])[:80]:
        if not isinstance(p, dict):
            continue
        c6 = str(p.get("secid") or p.get("code") or "")[-6:]
        sector, account = acc.get(c6, ("", _account_label(c6)))
        plan = p.get("plan") or {}
        rows.append([
            str(p.get("name") or ""), c6, sector,
            str(p.get("period") or ""),
            str(p.get("src") or p.get("source") or ""),
            str(p.get("score") or p.get("total") or p.get("grade") or ""),
            str(p.get("close") or p.get("price") or p.get("entry") or p.get("buy_price") or ""),
            "/".join(str(x) for x in (plan.get("buy_tiers") or p.get("buy_tiers") or [])[:3]),
            "/".join(str(x) for x in (plan.get("sell_tiers") or p.get("sell_tiers") or [])[:3]),
            str(doc.get("asof") or ""),
            _reason_of(p), account, str(doc.get("state") or ""),
        ])
    return {"title": "当日选股推送(结构化,含板块/买卖区间/入选理由)",
            "header": header, "rows": rows,
            "note": "源:pick_ledger.jsonl 最近一轮; 账户与 PC 持仓同步; 买卖区间来自 t_plans/订单计划(无则空)。"}


def monitor_section():
    mp = os.path.join(ROOT, "data", "hm_monitor_latest.json")
    try:
        d = json.load(open(mp, encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    hdr = d.get("header") or []
    rows = d.get("rows") or []
    note = "源:_holdings_mgmt.hm_publish 同批生成的 hm_monitor_latest.json; 与邮件 HTML 表格同源。"
    if not rows:
        hdr = ["账户", "名称", "代码", "数量", "成本", "板块", "状态"]
        try:
            holds = json.load(open(os.path.join(ROOT, "data", "holdings.json"), encoding="utf-8"))
            try:
                from util import account_labels as al 
            except ImportError:
                import importlib
                al = importlib.import_module("smalltools.util.account_labels")
            for h in holds:
                if not isinstance(h, dict):
                    continue
                acc = str(h.get("account") or "main")
                rows.append([al.label(acc), str(h.get("name") or ""),
                             str(h.get("code") or "")[-6:], str(h.get("qty") or ""),
                             str(h.get("avg") or ""), str(h.get("sector") or ""),
                             "已删除" if al.is_deleted(acc) else "正常"])
            rows.sort(key=lambda r: r[0])
            note = "QMT 账户代替 PC 账户（本轮持仓闭环尚未产生监控消息）；账户标签来自 holdings_accounts.json。"
        except (OSError, ValueError):
            pass
    return {"title": "持仓/板块监控(按账户分类)", "header": hdr, "rows": rows, "note": note}


def risk_section():
    rp = os.path.join(ROOT, "data", "stats", "review_latest.json")
    try:
        it = (json.load(open(rp, encoding="utf-8")).get("items") or {}).get("holdings") or {}
    except (OSError, ValueError):
        it = {}
    hdr = list(it.get("header") or [])
    rows = [list(r) for r in (it.get("rows") or [])]
    if not hdr:
        return {"title": "持仓风险扫描", "header": [], "rows": [], "note": "先跑一次复盘包"}
    hdr += ["入选时间", "入选理由"]
    meta = _ledger_meta()
    for r in rows:
        c6 = ""
        for cell in r[:3]:
            m = re.findall(r"[0-9]{6}", str(cell))
            if m:
                c6 = m[0]
                break
        rec = (meta.get(c6) or [("", "", "量价入选")])[-1]
        r.append((rec[0] + " " + rec[1]).strip() or "—")
        r.append(rec[2])
    return {"title": "持仓风险扫描(入选时间/成本/周期/PE/PB/理由)",
            "header": hdr, "rows": rows,
            "note": "周期/成本/PE静/PB/浮盈来自复盘包 holdings 表; 入选时间与理由由 _pick_ledger 反查补齐。"}


def _risk_level_map():
    """从复盘包 holdings 表抽 {代码6: 风险级}，供做T计划合并「风险级」列（2026-11-09 用户需求）。"""
    try:
        rs = risk_section()
        hdr = [str(h) for h in (rs.get("header") or [])]
        ri = next((i for i, h in enumerate(hdr) if "风险" in h), None)
        if ri is None:
            return {}
        out = {}
        for r in (rs.get("rows") or []):
            c6 = ""
            for cell in r[:4]:
                m = re.findall(r"[0-9]{6}", str(cell))
                if m:
                    c6 = m[0]
                    break
            if c6:
                out.setdefault(c6, str(r[ri]) if ri < len(r) else "")
        return out
    except Exception:  # noqa: BLE001
        return {}


def tplan_section():
    # 2026-12-17：resolve_name 在 L1073 是函数内局部 import，本函数调用时未定义 → NameError。
    try:
        from util.code_name import resolve_name
    except ImportError:
        def resolve_name(code, fallback=None):
            return fallback or code
    # 只取日期命名计划（排除 etf_t_plan.json 等无 plans 键的特殊文件，否则最新文件选错导致 rows=0）
    fs = sorted(p for p in glob.glob(os.path.join(TPLAN_DIR, "????-??-??.json"))
                if len(os.path.basename(p)) == 15)
    if not fs:
        return {"title": "⏱ 持仓做T计划（结构化）", "header": [], "rows": []}
    try:
        with open(fs[-1], encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return {"title": "⏱ 持仓做T计划（结构化）", "header": [], "rows": []}
    # 2026-12-19 修正：原「只列非 main 账户」过滤 + 12-18 计划只生成了 600127(main) + QMT 实盘持仓
    # 当时未同步 → 远程推送 items.tplan.rows=0「做T消息为空」。现列出全部持仓计划（含 main/qmt_live），
    # 账户列保留用于区分；若某账户已删除仍跳过。
    try:
        from util import account_labels as _al 
    except ImportError:
        import importlib
        _al = importlib.import_module("smalltools.util.account_labels")
    header = ["名称", "代码", "账户", "昨收", "低吸", "高抛", "振幅%", "仓位建议", "风险级"]
    # 2026-11-08：修「做T计划名称列显示 6 位代码」——data/t_plans 某些生成批次不带
    # name 字段，原来直接 `or str(secid)[-6:]` 把代码当名称。先用实仓 _holdings.json 补名称。
    name_map = {}
    try:
        holds = json.load(open(os.path.join(ROOT, "data", "holdings.json"), encoding="utf-8"))
        for h in holds:
            if isinstance(h, dict):
                c6 = str(h.get("code") or "")[-6:]
                nm = str(h.get("name") or "").strip()
                if c6 and nm and not nm.isdigit():
                    name_map[c6] = nm
    except (OSError, ValueError):
        pass
    risk_map = _risk_level_map()
    rows = []
    for secid, p in (doc.get("plans") or {}).items():
        if not isinstance(p, dict) or p.get("error"):
            continue
        acc = _al.of_code(str(secid)[-6:])
        try:
            if _al.is_deleted(acc):
                continue                  # 已删除账户不再出计划
        except Exception:  # noqa: BLE001
            pass
        buy = p.get("buy_tiers") or []
        sell = p.get("sell_tiers") or []
        adv = p.get("pos_advice") or {}
        c6 = str(secid)[-6:]
        rows.append([
            resolve_name(secid, fallback=p.get("name")),
            c6,
            _account_label(secid),
            str(p.get("base") or ""),
            "/".join(str(x) for x in buy[:3]),
            "/".join(str(x) for x in sell[:3]),
            ("%.2f" % float(p["amp_pct"])) if p.get("amp_pct") is not None else "",
            str(adv.get("action_cn") or "") if isinstance(adv, dict) else "",
            risk_map.get(c6, "—"),
        ])
    return {"title": "⏱ 持仓做T计划（结构化 · 全部持仓） %s" % str(doc.get("date") or ""),
            "header": header, "rows": rows, "total": len(rows),
            "note": "源：data/t_plans 最新文件；列出全部持仓（主账户/QMT实盘等，账户列区分）；"
                    "风险级由复盘包 holdings 表合并。"}


def t_cards_section():
    """持仓操作建议卡（通知格式，2026-12-27）。

    按用户口径把 PC 端「做T / 波段 / 解套」结果渲染成通知卡文本，供 APK
    「远程→下载→做T消息」落入本机 Room，再由持仓三页优先展示（不破坏
    apk-pc-data-scope：展示页只读本机数据）。

    格式：
        12-27 11:46 反T 买回 - 晋控煤业（601001）
        [持仓] 16.99 -> 目标 17.20
        建议 200 股 | 预期 1.24%
    """
    try:
        from util.code_name import resolve_name
    except ImportError:
        def resolve_name(code, fallback=None):
            return fallback or code
    fs = sorted(p for p in glob.glob(os.path.join(TPLAN_DIR, "????-??-??.json"))
                if len(os.path.basename(p)) == 15)
    plans = {}
    if fs:
        try:
            with open(fs[-1], encoding="utf-8") as f:
                plans = (json.load(f) or {}).get("plans") or {}
        except (OSError, ValueError):
            plans = {}
    try:
        holds = json.load(open(os.path.join(ROOT, "data", "holdings.json"), encoding="utf-8")) or []
    except (OSError, ValueError):
        holds = []
    mode_label = {"tt": "反T", "swing": "波段", "un": "解套"}
    try:
        profiles = json.load(open(os.path.join(ROOT, "data", "t_stock_profiles.json"),
                                  encoding="utf-8")) or {}
    except (OSError, ValueError):
        profiles = {}
    cards = []
    for h in holds:
        if not isinstance(h, dict):
            continue
        mode = str(h.get("mode") or "")
        if mode not in mode_label:
            continue
        c6 = str(h.get("code") or "")[-6:]
        if not c6:
            continue
        p = None
        for secid, v in plans.items():
            if str(secid)[-6:] == c6 and isinstance(v, dict):
                p = v
                break
        # 无 PC 做T计划就不造卡（避免拿成本价当现价生成 0.00% 假建议）
        if not p:
            continue
        qty = int(float(h.get("qty") or 0) or 0)
        name = str(h.get("name") or "").strip() or resolve_name(c6)
        base = float(p.get("base") or 0)
        if base <= 0:
            continue
        ts = str(p.get("created_at") or datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        hm = ts[5:16]
        prof = profiles.get(c6) or {}
        if mode == "tt":
            target = ((p.get("sell_tiers") or [None])[0])
            # 尊重用户个股最低卖出价（如 588170=0.735），不推会被生产闸门拒绝的高抛
            min_sell = float(prof.get("min_sell_price") or 0) if isinstance(prof, dict) else 0
            if min_sell > 0:
                target = max(float(target or 0), min_sell)
            action = "高抛" if target and target > base else ("买回" if target and target < base else "观望")
        elif mode == "swing":
            _ph = p.get("pred_high")
            _st = p.get("sell_tiers") or []
            target = _ph if _ph is not None else (_st[0] if _st else None)
            action = "见顶减半" if target and target >= base else "趋势持有"
        else:
            target = ((p.get("buy_tiers") or [None])[0])
            action = "低位摊薄" if target and target <= base else "等反弹"
        if not target:
            continue
        lot = p.get("pos_advice") or {}
        tranche = (lot.get("t_plan") or {}).get("tranche_ratio") if isinstance(lot, dict) else None
        prof_lot = int(float(prof.get("lot") or 0)) if isinstance(prof, dict) else 0
        try:
            lot_qty = (max(100, prof_lot // 100 * 100) if prof_lot else
                       (max(100, int(qty * float(tranche) / 100.0) * 100) if tranche
                        else max(100, min(qty, 200))))
        except (TypeError, ValueError):
            lot_qty = max(100, min(qty, 200))
        pct = ((float(target) / base - 1.0) * 100.0) if base > 0 else 0.0
        if abs(pct) < 0.1:
            continue
        pf = (lambda x: "%.3f" % x) if base < 1 else (lambda x: "%.2f" % x)
        text = ("%s %s %s - %s（%s）\n[持仓] %s -> 目标 %s\n建议 %d 股 | 预期 %+.2f%%"
                % (hm, mode_label[mode], action, name, c6, pf(base), pf(float(target)), lot_qty, pct))
        cards.append({
            "mode": mode, "code": c6, "name": name, "time": hm,
            "action": action, "base": round(base, 3), "target": round(float(target), 3),
            "qty": lot_qty, "pct": round(pct, 2), "text": text,
        })
    return {"title": "⏱ 持仓操作建议卡（做T/波段/解套）", "cards": cards, "total": len(cards)}


def accounts_section():
    """账户全景（2026-12-29）：PC账户已移除，仅 QMT 账户推送 APK。"""
    acc_path = os.path.join(ROOT, "data", "holdings_accounts.json")
    hold_path = os.path.join(ROOT, "data", "holdings.json")
    try:
        with open(acc_path, encoding="utf-8") as f:
            groups = json.load(f).get("accounts") or {}
        with open(hold_path, encoding="utf-8") as f:
            holds = json.load(f)
    except (OSError, ValueError):
        return {"title": "👥 账户分类", "header": [], "rows": []}
    cnt = {}
    for h in holds:
        if isinstance(h, dict):
            a = str(h.get("account") or "qmt_live")
            cnt[a] = cnt.get(a, 0) + 1
    rows = []
    for aid, info in groups.items():
        if str(aid) != "qmt_live":
            continue
        info = info or {}
        rows.append([
            str(aid), str(info.get("label") or ""), str(cnt.get(aid, 0)),
            "已删除" if info.get("deleted") else "正常",
        ])
    return {
        "title": "👥 账户分类（QMT 账户）",
        "header": ["账户ID", "显示名", "持仓数", "状态"],
        "rows": rows,
        "note": "PC账户已移除，QMT 账户代替 PC 账户推送 APK。",
    }


def daily_section():
    """2026-11-06：持仓综合日报（单封 HTML 表格邮件同源），供 APK 下载查看。

    旧的三封相近邮件已合并：监控 / 做T定性建议 / 做T计划 / 解套
    按账户 + 按票合并，同一只票只占一行。
    """
    p = os.path.join(ROOT, "data", "holdings_daily_latest.json")
    try:
        d = json.load(open(p, encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    return {
        "title": "💼 持仓综合日报（按账户·单表）",
        "header": d.get("header") or [],
        "rows": d.get("rows") or [],
        "note": "与单封 HTML 表格邮件同源；计划基准 " + str(d.get("plan_date") or "—")
                + "；生成 " + str(d.get("generated_at") or "—"),
    }


def qmt_holdings_section():
    """2026-11-19：QMT 实盘持仓(qmt_live) 段，供 APK 按真实数量/成本只读展示。

    数据源 = data/_qmt_live_positions.json（PC 独立事实源，不被 APK 镜像覆盖）。
    与 picks 段（模拟建仓）严格分离：本段写 real_positions.accountId="qmt_live"。
    """
    empty = {"title": "", "header": [], "rows": [], "note": ""}
    try:
        _ql = os.path.join(ROOT, "data", "_qmt_live_positions.json")
        with open(_ql, encoding="utf-8") as f:
            doc = json.load(f)
        pos = doc.get("positions") or []
    except (OSError, ValueError):
        pos = []
    if not pos:
        # 2026-12-29：PC账户已清除且 positions_export 可能为空，兜底 qmt_live 事实源
        # （含当日持仓日报 QMT实盘行），确保 APK 看到 QMT 账户而不是空/PC账户。
        try:
            from qmt import qmt_live as _QL
            pos = _QL.load() or []
        except Exception:  # noqa: BLE001
            pos = []
    if not pos:
        return empty
    # 逐票实盘标记 + 操作方式来自 holdings.json（live 默认 false=模拟；mode 缺省 manual=手动不自动）
    live_map = {}
    mode_map = {}
    try:
        _hs = json.load(open(os.path.join(ROOT, "data", "holdings.json"), encoding="utf-8"))
        for h in _hs:
            if isinstance(h, dict):
                _c6 = str(h.get("code") or "")[-6:]
                live_map[_c6] = bool(h.get("live"))
                _m = str(h.get("mode") or "manual").strip().lower()
                mode_map[_c6] = _m if _m in ("manual", "tt", "un", "swing") else "manual"
    except (OSError, ValueError):
        pass
    rows = []
    for p in pos:
        if not isinstance(p, dict):
            continue
        c6 = str(p.get("code") or "")[-6:]
        rows.append([
            c6, str(p.get("name") or ""),
            int(p.get("qty") or 0), round(float(p.get("avg") or 0.0), 3),
            str(p.get("secid") or ""), "qmt_live",
            "1" if live_map.get(c6) else "0",
            mode_map.get(c6, "manual"),
        ])
    return {
        "title": "🔴 QMT实盘持仓（银泰证券）",
        "header": ["代码", "名称", "数量", "成本价", "secid", "账户", "实盘", "模式"],
        "rows": rows,
        "note": "QMT 独立事实源 data/_qmt_live_positions.json；APK 只读展示（account=qmt_live）；"
                "实盘列=holdings.json live（默认 0=模拟）；模式列=manual/tt/un/swing（缺省 manual）",
    }


def paper_holdings_section():
    """2026-12-30：paper 模拟账户代替 PC 账户推送 APK（与 qmt_holdings 同 8 列格式）。

    纸面持仓来源（本地只读，不触发任何真实下单）：
      · data/records/paper_pick_signals.jsonl：paper 全周期选股信号（每条模拟买入 100 股）；
      · AutoQuant/data/auto_jobs_log.jsonl：paper 任务 filled 成交（按 side 增减）；
      · data/qmt_bridge/fills.json：BS|/SS|/AUTO| 模拟策略成交回报（按 side 增减）。
    """
    pos = {}

    def _adj(c6, side, qty, px, name=""):
        c6 = str(c6 or "")[-6:]
        qty = int(qty or 0)
        px = float(px or 0)
        if len(c6) != 6 or qty <= 0:
            return
        e = pos.setdefault(c6, {"qty": 0, "cost": 0.0, "name": name or ""})
        if name:
            e["name"] = name
        if str(side or "").lower() == "sell":
            e["qty"] = max(0, e["qty"] - qty)
            e["cost"] = e["cost"] * (1.0 - qty / max(1, e["qty"] + qty))
        else:
            e["qty"] += qty
            e["cost"] += qty * px

    sig = os.path.join(ROOT, "data", "records", "paper_pick_signals.jsonl")
    if os.path.isfile(sig):
        try:
            with open(sig, encoding="utf-8") as f:
                for ln in f:
                    ln = ln.strip()
                    if not ln:
                        continue
                    d = json.loads(ln)
                    _adj(d.get("code"), "buy", 100, d.get("price"), d.get("name"))
        except Exception:  # noqa: BLE001
            pass
    log = os.path.join(ROOT, "AutoQuant", "data", "auto_jobs_log.jsonl")
    if os.path.isfile(log):
        try:
            with open(log, encoding="utf-8") as f:
                for ln in f:
                    ln = ln.strip()
                    if not ln:
                        continue
                    d = json.loads(ln)
                    if "paper" not in str(d.get("channel") or "") or str(d.get("result") or "") != "filled":
                        continue
                    _adj(d.get("symbol"), d.get("side"), d.get("qty"), d.get("price"))
        except Exception:  # noqa: BLE001
            pass
    fills = os.path.join(ROOT, "data", "qmt_bridge", "fills.json")
    if os.path.isfile(fills):
        try:
            with open(fills, encoding="utf-8") as f:
                rows = (json.load(f) or {}).get("fills") or []
            for d in rows:
                if str(d.get("status") or "") != "DEAL":
                    continue
                rm = str(d.get("remark") or "")
                if not rm.startswith(("BS|", "SS|", "AUTO|")):
                    continue
                _adj(d.get("code") or d.get("symbol"), d.get("side"),
                     d.get("qty"), d.get("price"))
        except Exception:  # noqa: BLE001
            pass
    out_rows = []
    for c6, e in sorted(pos.items()):
        if e["qty"] <= 0:
            continue
        secid = ("sh" if c6[0] in "569" else ("bj" if c6[0] in "48" else "sz")) + c6
        out_rows.append([c6, str(e["name"] or ""), e["qty"],
                         round(e["cost"] / e["qty"], 3), secid,
                         "paper", "0", "manual"])
    if not out_rows:
        return {"title": "", "header": [], "rows": [], "note": ""}
    return {
        "title": "🧪 paper模拟账户（策略选股信号）",
        "header": ["代码", "名称", "数量", "成本价", "secid", "账户", "实盘", "模式"],
        "rows": out_rows,
        "note": "paper 模拟账户代替 PC 账户（account=paper，实盘=0）；"
                "来自 paper 每周期选股信号与模拟成交，与 QMT 真账户严格分离。",
    }


STATIC_KEYS = ("long_value_table", "board_members", "candidate_universe")


def _split_static(doc):
    """把静态大块挪到独立包 push_static.json，主包只留 `static_asof` 标记。

    2026-12-09 用户反馈「COS 很费钱」+ 实测主包 1243KB 里
      long_value_table 343KB / board_members 165KB / candidate_universe 99KB（合计 607KB），
    而真正每轮变化的 items(picks/tplan/qmt) 只有 2KB —— 大块每天不变却跟着每轮推。
    拆分后主包约 20~30KB（含 sector_pool），静态包按 asof 变化才上传一次。
    """
    parts = {k: doc.pop(k) for k in STATIC_KEYS if k in doc}
    if not parts:
        return False
    try:
        asof = str((parts.get("long_value_table") or {}).get("asof")
                   or datetime.date.today().isoformat())
        # 内容哈希做指纹：不变就不重写文件（mtime 不变 → upload_static 自动跳过上传）
        body = json.dumps({k: v for k, v in parts.items() if k != "generated_at"},
                          ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        h = hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]
        st = _load_push_state()
        if st.get("static_hash") != h:
            parts["asof"] = asof
            parts["generated_at"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            tmp = STATIC_OUT + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(parts, f, ensure_ascii=False, separators=(",", ":"))
            os.replace(tmp, STATIC_OUT)
            st["static_hash"] = h
            _save_push_state(st)
        doc["static_asof"] = asof
        doc["static_bytes"] = os.path.getsize(STATIC_OUT) if os.path.exists(STATIC_OUT) else 0
        return True
    except Exception as e:  # noqa: BLE001
        print("[static] 拆分失败（主包仍带静态块）: %s" % e)
        return False


def build(skip_picks=False):
    """生成 push_latest.json。

    skip_picks=True 供 `update_picks_from_codes()` 使用：远程 payload 自带精选时
    不再重复跑一次账本版 19 列主表，避免一次发布算两遍 `_useful_cols.project()`。
    """
    empty_picks = {"title": "", "header": [], "rows": [], "note": ""}
    # 2026-11-09 用户口径（重大精简）：推送表只保留 ①当日选股主表 ②持仓做T计划（仅PC精选+风险级）。
    # 账户分类 / 持仓监控 / 综合日报 / 风险扫描 4 段全部下线（风险级已并入做T计划）。
    items = {
        "picks": empty_picks if skip_picks else pick_section(),
        "tplan": tplan_section(),
        "t_cards": t_cards_section(),
    }
    # 2026-11-19：QMT 实盘持仓段（像 PC 精选一样推给 APK，但按真实数量/成本只读展示）
    try:
        qh = qmt_holdings_section()
        if qh.get("rows"):
            items["qmt_holdings"] = qh
    except Exception:  # noqa: BLE001
        pass
    # 2026-12-30：paper 模拟账户代替 PC 账户推送 APK
    try:
        ph = paper_holdings_section()
        if ph.get("rows"):
            items["paper_holdings"] = ph
    except Exception:  # noqa: BLE001
        pass
    # 2027-01-01：单票「寻找机会卖出」意图及按票最低浮盈阈值下发 APK
    try:
        from t import seek_sell as _SS
        _si = _SS.load()
        if _si:
            items["seek_sell_intents"] = {"intents": _si}
    except Exception:  # noqa: BLE001
        pass
    # 2027-01-01：高息周期股 S 级低位候选（PB10年低分位+经营现金流覆盖分红+周期非顶部）
    try:
        _clp = os.path.join(ROOT, "data", "picks", "cyclical_low_position.json")
        if os.path.isfile(_clp):
            _cd = json.load(open(_clp, encoding="utf-8")) or {}
            _srows = _cd.get("s_rows") or []
            if _srows:
                items["cyclical_low_position"] = {
                    "asof": _cd.get("as_of"), "s_codes": _cd.get("s_codes") or [],
                    "rows": [{"code": r["code"], "name": r["name"], "grade": r["grade"],
                              "pb_pct_10y": r.get("pb_pct_10y"), "ocf_div_cover": r.get("ocf_div_cover"),
                              "cycle_stage": r.get("cycle_stage"), "div_yield": r.get("div_yield")}
                             for r in _srows],
                }
    except Exception:  # noqa: BLE001
        pass
    # 2026-12-30：9:25 竞价「稳定层低吸直达」pipeline 命中 → APK 竞价龙头页标记直达票
    try:
        _adp = os.path.join(ROOT, "data", "_auction_direct.json")
        if os.path.isfile(_adp):
            _ad = json.load(open(_adp, encoding="utf-8")) or {}
            if _ad.get("hits"):
                items["auction_direct"] = {
                    "asof": _ad.get("asof"), "at": _ad.get("at"),
                    "source": _ad.get("source"),
                    "hits": [{"code": h.get("code"), "name": h.get("name"),
                              "tier": (h.get("extra") or {}).get("tier"),
                              "score": h.get("score"), "gap_pct": h.get("gap_pct"),
                              "reason": h.get("reason")}
                             for h in _ad["hits"]],
                }
    except Exception:  # noqa: BLE001
        pass
    # 2026-12-30：全市场 ETF 池每日更新一次 → APK「雷达→ETF」搜索覆盖所有 ETF
    try:
        from market import etf_universe as _EU
        _eu = _EU.refresh_if_stale(quiet=True)
        _rows = _EU.compact(_eu)
        if len(_rows) >= 500:
            items["etf_universe"] = {"asof": _eu.get("asof"), "count": len(_rows), "rows": _rows}
    except Exception:  # noqa: BLE001
        pass
    # 2026-11-07：08:30 轻量段写进任意一次 build，避免盘中即时刷新把它覆盖掉。
    try:
        with open(PRE8_LIGHT, encoding="utf-8") as f:
            pre8 = json.load(f)
        if pre8.get("date") == datetime.date.today().isoformat():
            parts = [p for p in (pre8.get("parts") or []) if isinstance(p, dict)]
            items["pre8"] = {
                "title": "🌅 08:30 盘前情报（即时）",
                "header": ["段名", "结论"],
                "rows": [[str(p.get("title") or ""), (str(p.get("body") or ""))[:1500]]
                         for p in parts],
                "note": "08:30 采集（板块情报 / PEG 早报 / 日历季节律 / 抄底纪律），"
                        "邮件随 09:00 合集发出；此处供 APK 提前查看。",
            }
    except (OSError, ValueError):
        pass
    doc = {
        "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "source": "push_bundle",
        "asof": datetime.date.today().isoformat(),
        "items": items,
        "sections": list(items.values()),
    }
    # 2026-12-06：周更基础池（midcap_dynamic 产物），APK 优先读 filesDir 覆盖文件
    try:
        _cu = os.path.join(ROOT, 'data', 'picks', 'candidate_universe.json')
        if os.path.isfile(_cu):
            doc['candidate_universe'] = json.load(open(_cu, encoding='utf-8'))
    except Exception:  # noqa: BLE001
        pass
    # 期货只读监控（2026-12-04）：读哨兵落盘缓存，不额外联网
    try:
        _fut = os.path.join(os.path.dirname(OUT), 'stats', 'futures_monitor.json')
        if os.path.isfile(_fut):
            with open(_fut, encoding='utf-8') as _f:
                doc['futures'] = json.load(_f)
    except Exception:  # noqa: BLE001
        pass
    # 板块成分（APK 兜底）：build 与守护推送两条路径都带上
    try:
        _bm = os.path.join(os.path.dirname(OUT), "board_members.json")
        if os.path.isfile(_bm):
            with open(_bm, encoding="utf-8") as _f:
                _bd = json.load(_f)
            _slim = {}
            for _k, _v in (_bd or {}).items():
                if not isinstance(_v, list):
                    continue
                _codes = [c for c in _v if isinstance(c, str) and len(c) >= 8][:120]
                if 3 <= len(_codes) <= 120:
                    _slim[_k] = _codes
            if _slim:
                doc["board_members"] = {"count": len(_slim), "items": _slim}
    except Exception:  # noqa: BLE001
        pass
    # 2026-12-11：任何进程（含旧版 holdings_flow）无候选轮都不能把当日主表冲成 0。
    # 最终兜底从 pick_round_ledger 恢复今日真实候选，保证 push_latest 不再「今天没票」。
    try:
        if not (doc.get("items", {}).get("picks") or {}).get("rows"):
            _rl = os.path.join(ROOT, "data", "selection_records", "engine_live",
                               "pick_round_ledger.jsonl")
            _today = datetime.date.today().isoformat()
            _rec = None
            if os.path.isfile(_rl):
                with open(_rl, encoding="utf-8") as _rf:
                    for _ln in _rf:
                        try:
                            _d = json.loads(_ln)
                        except ValueError:
                            continue
                        if str(_d.get("asof") or "")[:10] == _today and _d.get("picks"):
                            _rec = _d
            if _rec:
                _ps = _codes_to_picks({str(p.get("code") or p.get("secid")): p
                                       for p in _rec.get("picks") or []})
                from util import useful_cols as _UC
                _tmp = {"asof": _today, "state": "盘中选股", "picks": _ps}
                _hdr, _rws = _UC.project(_tmp)
                if _hdr and _rws:
                    _sec = {"title": "远程推送精选（即时 · 19列主表）",
                            "header": _hdr, "rows": _rws,
                            "note": "无候选轮从 pick_round_ledger 恢复今日主表"}
                    doc.setdefault("items", {})["picks"] = _sec
                    items["picks"] = _sec
                    doc["asof"] = _today
                    print("[push_latest] 已从台账恢复今日候选 %d 行" % len(_rws))
    except Exception as _e:  # noqa: BLE001
        print("[push_latest] 今日候选恢复跳过: %s" % str(_e)[:120])
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)
    print("已生成 %s（选股 %d 行 / 做T %d 行）" % (
        os.path.relpath(OUT, ROOT), len(items["picks"]["rows"]),
        len(items["tplan"]["rows"])))
    return doc


def _put_file(path, key, label="推送表"):
    """通用 PUT：COS 未配置时静默跳过（守护路径不能抛 SystemExit）。"""
    if not os.path.isfile(path):
        return False
    try:
        from cloud.cos_utils import configured, request
        from cloud.cloud_download import load_cloud_config
    except Exception as e:
        print("cos_utils 不可用:", e)
        return False
    cfg = load_cloud_config()
    if not configured(cfg):
        print("云端未配置，跳过%s上传" % label)
        return False
    key = key.lstrip("/")
    with open(path, "rb") as f:
        body = f.read()
    try:
        status, _, resp = request(
            cfg["secret_id"], cfg["secret_key"], cfg["bucket"], cfg["region"],
            "put", "/" + key, http_headers={"content-type": "application/json"}, body=body)
    except Exception as e:
        print("推送表上传失败:", type(e).__name__, e)
        return False
    if 200 <= int(status) < 300:
        print("已上传 ✓ %s/%s (%d KB)" % (cfg["bucket"], key, len(body) // 1024))
        return True
    print("%s上传失败 HTTP %s" % (label, status))
    return False


def upload():
    """上传主包 push_latest.json（只含动态段：picks/tplan/qmt/sector_pool…，约 60KB）。"""
    if not os.path.isfile(OUT):
        build()
    # 2026-12-09：无论 build 还是 publish 产物，上传前统一把静态块拆出去（幂等）
    try:
        with open(OUT, encoding="utf-8") as _f:
            _doc = json.load(_f)
        if _split_static(_doc):
            with open(OUT, "w", encoding="utf-8") as _f:
                json.dump(_doc, _f, ensure_ascii=False, indent=2)
    except Exception as _e:  # noqa: BLE001
        print("[static] 上传前拆分失败: %s" % str(_e)[:100])
    try:
        from cloud.cloud_download import load_cloud_config
        _cfg = load_cloud_config()
    except Exception:  # noqa: BLE001
        _cfg = {}
    ok = _put_file(OUT, _cfg.get("push_key") or PUSH_KEY, "推送表")
    upload_auction_leaders()          # 竞价龙头单独小文件，APK「下载→竞价龙头」用
    upload_ambush_source_stats()      # 2026-12-23：PC当日股池埋伏+来源准确率，APK「远程→下载→股池埋伏结果」用
    upload_resonance_ambush()         # 2026-12-30：PC备选池埋伏执行结果，APK「远程→备选池埋伏」只推并只扫该名单
    return ok


def load_json(path, default=None):
    """读小 JSON（不存在/损坏返回 default），供上传状态去重使用。"""
    try:
        return json.load(open(path, encoding="utf-8")) or default
    except Exception:  # noqa: BLE001
        return default


def upload_ambush_source_stats(force=False):
    """上传 data/ambush_source_stats.json（内容哈希不变则跳过，避免重复 COS 写）。"""
    import hashlib
    src = os.path.join(ROOT, "data", "ambush_source_stats.json")
    if not os.path.isfile(src):
        return False
    st_path = os.path.join(ROOT, "data", "records", "ambush_stats_upload.json")
    st = load_json(st_path, {})
    sig = hashlib.md5(open(src, "rb").read()).hexdigest()
    if not force and st.get("md5") == sig:
        return True
    ok = _put_file(src, "ambush_source_stats.json", "股池埋伏统计")
    if ok:
        st["md5"], st["ts"] = sig, time.strftime("%Y-%m-%d %H:%M:%S")
        with open(st_path, "w", encoding="utf-8") as _f:
            json.dump(st, _f, ensure_ascii=False)
    return ok


def upload_resonance_ambush(force=False):
    """上传 PC 备选池埋伏执行结果 data/picks/resonance_ambush.json（内容哈希不变跳过）。"""
    import hashlib
    src = os.path.join(ROOT, "data", "picks", "resonance_ambush.json")
    if not os.path.isfile(src):
        return False
    st_path = os.path.join(ROOT, "data", "records", "resonance_ambush_upload.json")
    st = load_json(st_path, {})
    sig = hashlib.md5(open(src, "rb").read()).hexdigest()
    # 2026-12-31：即使名单未变，1m 分时也会随时间推进，故每次都重算分时巡诊
    try:
        from resonance import ambush_minute_patrol as _AMP
        mdoc = _AMP.compute()
        st["minute_upload"] = bool(_put_file(_AMP.OUT, "resonance_ambush_minute.json", "备选池埋伏分时巡诊"))
        st["minute_summary"] = mdoc.get("summary") or {}
    except Exception as _e:  # noqa: BLE001
        print("备选池埋伏分时巡诊上传失败: %s" % str(_e)[:120])
    if not force and st.get("md5") == sig:
        with open(st_path, "w", encoding="utf-8") as _f:
            json.dump(st, _f, ensure_ascii=False)
        return True
    ok = _put_file(src, "resonance_ambush.json", "备选池埋伏")
    if ok:
        st["md5"], st["ts"] = sig, time.strftime("%Y-%m-%d %H:%M:%S")
        with open(st_path, "w", encoding="utf-8") as _f:
            json.dump(st, _f, ensure_ascii=False)
    return ok




def _auction_fwd(doc):
    """给竞价龙头补 D+1~D+5 巡诊（2026-12-11）。

    口径：asof=信号日，signal_price=auction_price（回退信号日收盘）；
    D+1~D+5 取信号日之后 5 根日线的高/低相对信号价的百分比，走消毒后的 kline_store。
    """
    if not doc or not doc.get("leaders"):
        return doc
    # 2026-12-25：QMT 竞价快照无 name，score_quotes 用裸码占位 → 上传前统一补中文名
    try:
        _np = os.path.join(ROOT, "data", "code_names.json")
        _names = json.load(open(_np, encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001
        _names = {}
    for _arr_key in ("leaders", "limit_up_leaders"):
        for _ld in (doc.get(_arr_key) or []):
            if not isinstance(_ld, dict):
                continue
            _c6 = str(_ld.get("code") or "")[-6:]
            _nm = str(_ld.get("name") or "").strip()
            if (not _nm or _nm == _c6) and _c6 in _names:
                _ld["name"] = _names[_c6]
    def _code(c):
        s = str(c or '').strip().lower()
        d = ''.join(x for x in s if x.isdigit())
        if len(d) != 6:
            return s
        return ('sh' if d[0] in '659' else 'bj' if d[0] == '8' else 'sz') + d
    try:
        from kline import kline_store as _KS
        # 2026-12-13：只为几位竞价龙头补 D+1~D+5 → 按票分片。
        # 原 `_KS.load_store()` 全量解析 400MB（exe 点开「竞价龙头巡诊」+1.55GB / 卡 20 秒）。
        codes = [_code(ld.get('code')) for ld in doc['leaders']]
        store = _KS.load_store_for(codes, bars=30) or {}  # 信号日前后 + D+1~D+5
    except Exception:  # noqa: BLE001
        return doc
    day0 = str(doc.get('asof') or '')[:10]
    for ld in doc['leaders']:
        snaps = (store.get(_code(ld.get('code'))) or {}).get('snaps') or []
        idx = next((i for i, x in enumerate(snaps)
                    if str(x.get('date') or '')[:10] >= day0), None)
        if idx is None:
            continue
        base = float(ld.get('auction_price') or 0) or float(snaps[idx].get('close') or 0)
        if base <= 0:
            continue
        win = snaps[idx + 1: idx + 6]
        if not win:
            continue
        fwd = {'base': round(base, 3), 'days': 0}
        for i, b in enumerate(win, 1):
            hi = float(b.get('high') or 0)
            lo = float(b.get('low') or 0)
            cl = float(b.get('close') or 0)
            fwd['d%d' % i] = {
                'date': str(b.get('date') or '')[:10],
                'hi%': round((hi / base - 1) * 100, 2) if hi > 0 else None,
                'lo%': round((lo / base - 1) * 100, 2) if lo > 0 else None,
                'close%': round((cl / base - 1) * 100, 2) if cl > 0 else None,
            }
        fwd['days'] = len(win)
        fwd['max_hi%'] = max([x['hi%'] for x in fwd.values() if isinstance(x, dict) and x.get('hi%') is not None] or [0])
        ld['fwd'] = fwd
    return doc


_AUCTION_FWD_CACHE = {'sig': None, 'doc': None}


def upload_auction_leaders(force=False):
    """上传 data/qmt_bridge/auction_leaders.json 到 <push_key 目录>/auction_leaders.json。

    2026-12-09：竞价龙头已走 relay 明细消息，这里补一个可回看的下载项。
    2026-12-11：补 D+1~D+5 巡诊字段，APK 只展示不重算。
    """
    src = os.path.join(ROOT, "data", "qmt_bridge", "auction_leaders.json")
    if not os.path.isfile(src):
        return False
    st = _load_push_state()
    sig = "%d:%d" % (os.path.getsize(src), int(os.path.getmtime(src)))
    if not force and st.get("auction_leaders_sig") == sig:
        return True
    try:
        from cloud.cloud_download import load_cloud_config
        _cfg = load_cloud_config()
    except Exception as _e:  # noqa: BLE001
        _cfg = {}
    if _AUCTION_FWD_CACHE['sig'] != sig:
        try:
            _doc = json.load(open(src, encoding='utf-8'))
            _AUCTION_FWD_CACHE['doc'] = json.dumps(_auction_fwd(_doc), ensure_ascii=False, indent=1)
        except Exception as _e:  # noqa: BLE001
            print('[竞价巡诊] 跳过: %s' % str(_e)[:100])
            _AUCTION_FWD_CACHE['doc'] = None
        _AUCTION_FWD_CACHE['sig'] = sig
    body = _AUCTION_FWD_CACHE['doc']
    base = ((_cfg.get("push_key") or PUSH_KEY).rstrip("/")).rsplit("/", 1)[0]
    if body:
        try:
            from cloud.cos_utils import request as _cos_request  # noqa: F401
        except Exception:  # noqa: BLE001
            pass
        # 直接复用 _put_file 的 COS 调用：写临时文件(body)再上传，避免改公共签名层。
        tmp = src + '.fwd.json'
        with open(tmp, 'w', encoding='utf-8') as f:
            f.write(body)
        ok = _put_file(tmp, base + "/auction_leaders.json", "竞价龙头")
        try:
            os.remove(tmp)
        except OSError:
            pass
    else:
        ok = _put_file(src, base + "/auction_leaders.json", "竞价龙头")
    if ok:
        st["auction_leaders_sig"] = sig
        _save_push_state(st)
    return ok


def upload_static(force=False):
    """上传静态包 push_static.json（长线价值表/板块成分/周更宇宙）。

    2026-12-09：内容不变就不再上传（用 size+mtime 做指纹），一天最多几次。
    """
    if not os.path.isfile(STATIC_OUT):
        return False
    st = _load_push_state()
    sig = "%d:%d" % (os.path.getsize(STATIC_OUT), int(os.path.getmtime(STATIC_OUT)))
    if not force and st.get("static_sig") == sig:
        return True
    # 2026-12-09 用户口径：**静态包每天最多推一次**（数据本身就是日更/周更，
    # 同一天内重复上传只会白花流量费）。需要当天强推用 force=True。
    _today = datetime.date.today().isoformat()
    if not force and st.get("static_upload_date") == _today:
        print("[static] 今日已上传过静态包，跳过（每日最多一次）")
        return True
    try:
        from cloud.cloud_download import load_cloud_config
        _cfg = load_cloud_config()
    except Exception:  # noqa: BLE001
        _cfg = {}
    base = ((_cfg.get("push_key") or PUSH_KEY).rstrip("/")).rsplit("/", 1)[0]
    ok = _put_file(STATIC_OUT, base + "/push_static.json", "静态包")
    if ok:
        st["static_sig"] = sig
        st["static_upload_date"] = _today
        _save_push_state(st)
    return ok


def _load_push_state():
    try:
        with open(PUSH_STATE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save_push_state(state):
    os.makedirs(os.path.dirname(PUSH_STATE), exist_ok=True)
    with open(PUSH_STATE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)


def _stable_sig(doc):
    """内容指纹：排除 generated_at，避免同一份表只因秒级时间戳重复 PUT。"""
    stable = {k: v for k, v in (doc or {}).items() if k != "generated_at"}
    raw = json.dumps(stable, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _maybe_auto_orders(doc, reason):
    """候选包更新后自动生成 QMT 模拟订单（2026-12-07）。

    此前只有 `publish_candidates._do_round()` 调 `auto_orders.generate()`，
    一旦盘段首刷失败（子进程 exit=5）就没有轮次、永远不推单。
    挂到统一发布出口后，任何非 qmt_live_sync 的候选更新都会触发；
    auto_orders 内部有交易时段闸/当日 asof/同码去重，不会重复下单。
    """
    if os.environ.get('AUTO_ORDERS_ON_PUSH', '1').strip().lower() in ('0', 'false', 'no', 'off'):
        return
    if reason == 'qmt_live_sync':
        return
    rows = ((doc.get('items') or {}).get('picks') or {}).get('rows') or []
    if not rows:
        return
    try:
        from live import auto_orders as AO
        n = AO.generate()
        if n:
            print('[auto_orders] 推送出口自动生成 %d 笔模拟订单' % n, flush=True)
    except Exception as e:  # noqa: BLE001
        print('[auto_orders] 推送出口跳过: %s' % str(e)[:120], flush=True)


def publish_push_bundle(reason, codes=None, force=False, dedupe_sec=300.0, asof=None):
    """push_latest 唯一发布出口：重建 → 内容指纹去重 → 单次 PUT。

    codes 非空时走远程推送 payload 的 19 列即时主表；否则走账本版 19 列主表。
    同一稳定内容在 dedupe_sec 内只上传一次，force=True（08:30/复盘包）强制上行。
    """
    _prev = {}
    try:
        if os.path.isfile(OUT):
            with open(OUT, encoding="utf-8") as _pf:
                _prev = json.load(_pf) or {}
    except Exception:
        _prev = {}
    if codes is not None:
        update_picks_from_codes(codes or {}, upload_now=False, asof=asof)
    else:
        build()
    with open(OUT, encoding="utf-8") as f:
        doc = json.load(f)
    # 2026-12-11：无候选的 holdings_flow/情报轮不能把当日主表冲成 0 行。
    # 若上一版就是今天且有候选、本次重建为空，保留 picks 主表与 asof。
    try:
        _today = datetime.date.today().isoformat()
        _prev_picks = (_prev.get("items") or {}).get("picks") or {}
        _new_picks = (doc.get("items") or {}).get("picks") or {}
        if (not codes and str(_prev.get("asof") or "")[:10] == _today
                and len(_prev_picks.get("rows") or []) > 0
                and len(_new_picks.get("rows") or []) == 0):
            doc.setdefault("items", {})["picks"] = _prev_picks
            doc["asof"] = _prev.get("asof")
            print("[push_latest] 本轮无候选，保留今日 %d 行主表" % len(_prev_picks.get("rows") or []))
    except Exception:
        pass
    # 2026-12-26 用户硬门槛（信号日细化）：信号日买>=3且卖=0（同日卖点失效；次日卖点+下跌失效）+ K线末根当日 + 记录买/卖信号时间价
    try:
        from push import pick_quality_gate as _PQG
        _doc, _rej = _PQG.filter_rows(doc)
        doc = _doc
        with open(OUT, "w", encoding="utf-8") as _f:
            json.dump(doc, _f, ensure_ascii=False)
        if _rej:
            print("[pick_quality_gate] 过滤 %d 只: %s" % (
                len(_rej), [(x['code'], x['reason']) for x in _rej[:6]]))
    except Exception as _e:  # noqa: BLE001
        print("[pick_quality_gate] 门槛异常:", _e)
    # 2026-12-07 用户要求：每轮选股记「具体时刻(到秒/分钟)+实时价」，
    # 同时把 pick_meta 挂到推包供 APK 落 ai_selected_stock 的 created_at/buy_price。
    try:
        from pick import pick_round_ledger as _PRL
        _meta = _PRL.record(doc=doc, reason=reason, log=None)
        if _meta:
            _PRL.attach(doc, _meta)
            with open(OUT, "w", encoding="utf-8") as _f:
                json.dump(doc, _f, ensure_ascii=False)
    except Exception:  # noqa: BLE001
        pass
    # 2026-11-23 用户要求：分级(S/A/B/C)同步到 APK。
    # APK 已读同一份 push_latest.json → 把 wave_alerts 挂顶层即可（不动 picks 主表）。
    try:
        from wave import wave_alert_export as _WAE 
        _wa = _WAE.export()
        if _wa and not _wa.get("error"):
            doc["wave_alerts"] = _wa
            with open(OUT, "w", encoding="utf-8") as _f:
                json.dump(doc, _f, ensure_ascii=False)
    except Exception:  # noqa: BLE001
        pass
    # 2026-11-29 §128：共振埋伏候选下发 APK（PC scan_short 的 +20 加分APK无本地数据源）
    # 直接拷 resonance_ambush.json 的 groups，APK 读同名顶层字段加分。
    try:
        _ra = os.path.join(os.path.dirname(OUT), "resonance_ambush.json")
        if os.path.isfile(_ra):
            with open(_ra, encoding="utf-8") as _f:
                _rd = json.load(_f)
            doc["resonance_ambush"] = {
                "updated": _rd.get("updated"), "groups": _rd.get("groups") or [],
                "codes": sorted({it.get("code") for g in (_rd.get("groups") or [])
                                 for it in (g.get("hits") or g.get("items") or []) if it.get("code")}),
            }
            with open(OUT, "w", encoding="utf-8") as _f:
                json.dump(doc, _f, ensure_ascii=False)
    except Exception:  # noqa: BLE001
        pass
    # 2026-12-21：WBO 宇宙收敛 —— PC 股池（pool_codes + 独立短线库）下发 APK。
    # APK WboLoadNode/AutoPickScheduler 读 wbo_pool.json 与 Room 日线取交集，
    # 不再用全量 Room 代码扫描，两端选股宇宙一致。
    try:
        _wp = []
        _seen = set()
        try:
            from resonance.resonance_pool import pool_codes as _pc
            for _c, _src in _pc(None):
                if _c and _c not in _seen:
                    _seen.add(_c); _wp.append(_c)
        except Exception:
            pass
        try:
            from ingest.dynamic_kline import load_short_store as _lss
            for _c in (_lss() or {}):
                if _c and _c not in _seen:
                    _seen.add(_c); _wp.append(_c)
        except Exception:
            pass
        if _wp:
            doc["wbo_pool"] = {"updated": time.strftime("%Y-%m-%d %H:%M:%S"),
                               "n": len(_wp), "codes": _wp}
            with open(OUT, "w", encoding="utf-8") as _f:
                json.dump(doc, _f, ensure_ascii=False)
    except Exception:  # noqa: BLE001
        pass
    # 2026-11-29 §139：长线价值宇宙表下发给 APK（长线价值闸必需）。
    # 表由 `long_value_table.py` 生成：全市场（2026-11-30 修 TTM 窗口后 3738 只）的
    # TTM每股派息 / 分红融资比 / 行业 / ST 标记（约 300KB）。APK 端 LongValueGateNode.kt
    # 用当日收盘价算 TTM 股息率再与阈值比较，两端同口径。
    try:
        _lvt = os.path.join(os.path.dirname(OUT), "long_value_table.json")
        if os.path.isfile(_lvt):
            with open(_lvt, encoding="utf-8") as _f:
                _ld = json.load(_f)
            doc["long_value_table"] = {
                "asof": _ld.get("asof"),
                "minDivYield": _ld.get("minDivYield", 4.0),
                "minDivFinRatio": _ld.get("minDivFinRatio", 1.0),
                "items": _ld.get("items") or {},
            }
            with open(OUT, "w", encoding="utf-8") as _f:
                json.dump(doc, _f, ensure_ascii=False)
    except Exception:  # noqa: BLE001
        pass
    # 2026-12-04：板块成分随包下发（APK 取不到东财成分时的兜底；用户反馈龙头页/股池
    # 经常「正在取成分→限流」）。源 data/board_members.json（496 板块，PC 每日补拉），
    # 只带 3~120 只成员、代码带 sh/sz 前缀，整体约 150~300KB。
    try:
        _bm = os.path.join(os.path.dirname(OUT), "board_members.json")
        if os.path.isfile(_bm):
            with open(_bm, encoding="utf-8") as _f:
                _bd = json.load(_f)
            _slim = {}
            for _k, _v in (_bd or {}).items():
                _codes = [c for c in (_v or []) if isinstance(c, str) and len(c) >= 8][:120]
                if 3 <= len(_codes) <= 120:
                    _slim[_k] = _codes
            if _slim:
                doc["board_members"] = {"asof": _bd.get("asof") if isinstance(_bd, dict) else None,
                                        "count": len(_slim), "items": _slim}
                with open(OUT, "w", encoding="utf-8") as _f:
                    json.dump(doc, _f, ensure_ascii=False)
    except Exception:  # noqa: BLE001
        pass
    # 2026-12-09 用户口径：板块池分类随包下发（PC 主算）——
    # 传统周期/价值 ≤4（龙头+弹性）、冷门 1（只龙头）、暴涨后暴跌 ≤4、其余热门 3大3中3小。
    # APK 只用其中的 `mode` 决定取样（票码仍用本地更全的日线），保证双端分类一致。
    try:
        try:
            from sector import sector_pool as _SP
        except ImportError:
            import importlib
            _SP = importlib.import_module("smalltools.sector.sector_pool")
        _sp = _SP.ensure()
        if _sp and _sp.get("sectors"):
            doc["sector_pool"] = {
                "asof": _sp.get("asof"), "count": _sp.get("count"),
                "stats": _sp.get("stats"), "sectors": _sp.get("sectors"),
            }
            with open(OUT, "w", encoding="utf-8") as _f:
                json.dump(doc, _f, ensure_ascii=False, indent=2)
    except Exception as _e:  # noqa: BLE001
        print("[sector_pool] 跳过: %s" % str(_e)[:100])
    # 2026-12-09：build() 之后 publish 流程又挂了 board_members/long_value_table，
    # 这里**再拆一次**再上传，否则主包又回到 1MB（实测 1071KB）。
    if _split_static(doc):
        with open(OUT, "w", encoding="utf-8") as _f:
            json.dump(doc, _f, ensure_ascii=False, indent=2)
    # 2026-12-07：候选包一旦更新就自动生成 QMT 模拟订单（交易时段内）。
    # 放在去重前：即使内容指纹未变，auto_orders 自身按日/按代码去重，重复调用无副作用。
    _maybe_auto_orders(doc, reason)
    sig = _stable_sig(doc)
    state = _load_push_state()
    now = time.time()
    last_at = float(state.get("at") or 0)
    if (not force and state.get("sig") == sig
            and now - last_at < dedupe_sec):
        return True
    ok = upload()
    if ok:
        _LAST_PUSH_UPLOAD[0] = now
        # 2026-12-09：合并写而不是覆盖 —— 覆盖会把 static_hash/static_sig 冲掉，
        # 导致静态包每轮都被判定"变了"重传（实测 608KB×每轮）。
        _st = _load_push_state()
        _st.update({"sig": sig, "at": now, "reason": reason})
        _save_push_state(_st)
        # 2026-12-09：静态包单独上传（内容不变自动跳过，一天最多几次）
        try:
            if upload_static():
                pass
        except Exception as _e:  # noqa: BLE001
            print("[static] 上传跳过: %s" % str(_e)[:100])
    return ok


def build_and_upload(min_interval=15.0):
    """兼容旧调用：进程内限频后转交统一发布出口。"""
    now = time.time()
    if min_interval > 0 and now - _LAST_PUSH_UPLOAD[0] < min_interval:
        return True
    ok = publish_push_bundle("build_and_upload", force=(min_interval == 0))
    if ok:
        _LAST_PUSH_UPLOAD[0] = now
    return ok


def _codes_to_picks(codes):
    picks = []
    # 2026-12-09：按传入顺序（dict 有序）而不是 sorted —— 档位优先级由调用方决定，
    # 排序会把「短线/中线」等强档打乱成按 secid 字典序。
    # 2026-12-13：统一补名（原 `p.get("name") or secid` 把无 name 的票显示成代码）
    from util.code_name import resolve_name
    for _, p in (codes or {}).items():
        if not isinstance(p, dict):
            continue
        secid = str(p.get("secid") or p.get("code") or "").strip()
        if not secid:
            continue
        picks.append({
            "secid": secid,
            "name": resolve_name(secid, fallback=p.get("name")),
            "src": str(p.get("src") or "远程推送"),
            "period": str(p.get("period") or ""),
            "close": p.get("price") or 0,
            "price": p.get("price") or 0,
            "score": p.get("score") or p.get("total") or 0,
            "reason": str(p.get("reason") or ""),
            "tags": str(p.get("reason") or ""),
        })
    return picks


def update_picks_from_codes(codes, upload_now=True, asof=None):
    """把远程中继 payload 的 codes 写进 items.picks；通常应由 publish_push_bundle 调用。"""
    picks = _codes_to_picks(codes)
    doc = build(skip_picks=bool(picks))
    if picks:
        _asof = str(asof or datetime.date.today().isoformat())[:10]
        tmp = {"asof": _asof, "state": "远程推送", "picks": picks}
        try:
            from util import useful_cols as UC 
            hdr, rows = UC.project(tmp)
            if not (hdr and rows):
                raise ValueError("19 列主表为空")
            sec = {
                "title": "远程推送精选（即时 · 19列主表）",
                "header": hdr,
                "rows": rows,
                "note": "与 PC→APK 中继 kind=candidates 的 payload.list 同源；"
                        "APK 收到推送后立即下载 push_latest.json 并写入 pc 精选。",
            }
        except Exception as e:  # noqa: BLE001
            print("[push_latest] 19 列即时主表回落 13 列:", e)
            rows = [[str(p.get("name") or ""), str(p.get("secid") or "")[-6:], "",
                     str(p.get("period") or ""), "远程推送", str(p.get("score") or ""),
                     str(p.get("price") or ""), "", "", tmp["asof"],
                     str(p.get("reason") or ""), "main", "远程推送"] for p in picks]
            sec = {"title": "远程推送精选（即时）", "header": list(FALLBACK_PICK_HEADER),
                   "rows": rows, "note": "19 列主表不可用时的兼容表。"}
        doc.setdefault("items", {})["picks"] = sec
        doc["asof"] = _asof   # 2026-12-10：不能用打包时的 today 冒充候选日
        doc["sections"] = list(doc["items"].values())
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=2)
    if upload_now:
        ok = upload()
        if ok:
            _LAST_PUSH_UPLOAD[0] = time.time()
        return ok
    return True


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="PC 推送 → 结构化 JSON（表格/图表）")
    ap.add_argument("--upload", action="store_true")
    a = ap.parse_args()
    build()
    if a.upload:
        raise SystemExit(0 if upload() else 1)
