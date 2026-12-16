# -*- coding: utf-8 -*-
"""复盘结果打包（PC → APK，2026-10-27）

exe 的「📝 复盘」页有 5 个按钮（选股复盘 / 信号票巡诊 / 实仓扫描 / 加息影响表 / 埋伏扫描），
结果只落在 PC 的 `data/review_tables/*.png` —— 手机上完全看不到。本脚本把这几类结果
**合包成一个 JSON**，供 APK「📝 复盘」页直接渲染（表格用 header/rows，PNG 可选看）。

流程：
    ① 逐个调用 `review_tools.py <cmd>`（同一份实现，PC/APK 口径一致）
    ② 解析其 `__JSON__{...}` 输出
    ③ 合并写 `data/stats/review_latest.json`
    ④ `--upload` 时 PUT 到 COS `stockanalysis/quant/review_latest.json`
       → 手机「工作台 → 📝 复盘 → ☁ 拉取最新」

用法：
    python review_bundle.py                      # 默认四类（pick/signal/holdings/fedhike）
    python review_bundle.py --keys pick,holdings # 指定子集
    python review_bundle.py --days 5             # 巡诊/复盘的统计天数
    python review_bundle.py --with-ambush        # 追加埋伏扫描（较慢）
    python review_bundle.py --upload             # 生成后上传 COS
    python review_bundle.py --upload --only-upload   # 只把已有 review_latest.json 再传一次
"""
import argparse
import json
import os
import subprocess
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import time
from datetime import datetime

ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from util.prod_paths import bt_review_history_dir  # noqa: E402

# 2026-12-16：Windows 下不给 CREATE_NO_WINDOW 会给子进程开控制台窗口 →
# GUI 里表现为「黑色 cmd 框一闪即逝」。守护内所有派生进程统一隐藏窗口。
_NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) \
    if os.name == "nt" else 0
OUT_PATH = os.path.join(ROOT, "data", "stats", "review_latest.json")
TOOL = os.path.join(HERE, "review/review_tools.py")
DEFAULT_KEYS = ("pick", "signal", "holdings", "fedhike")
ALL_KEYS = ("pick", "signal", "holdings", "fedhike", "ambush")
REVIEW_KEY = "stockanalysis/quant/review_latest.json"

# ── 历史复盘（2026-10-27）：手机「📝 复盘 → ⟳ 刷新」要能看「PC 端历史推送」，
# 所以每天除了 latest 还归档一份，并维护近 KEEP_DAYS 天的合并包 review_history.json。
HISTORY_DIR = bt_review_history_dir()
HISTORY_PATH = os.path.join(ROOT, "data", "stats", "review_history.json")
HISTORY_KEY = "stockanalysis/quant/review_history.json"
KEEP_DAYS = 10
MAX_ROWS = 200          # 单表单日最多存多少行（控体积，手机要下载）


def run_one(cmd, days=None, timeout=600):
    """跑一个复盘子命令，返回其 __JSON__ dict（失败返回 {"ok": False, "error": ...}）。"""
    args = [sys.executable, TOOL, cmd]
    if days and cmd in ("pick", "signal"):
        args += ["--days", str(days)]
    t0 = time.time()
    try:
        r = subprocess.run(args, creationflags=_NOWIN, cwd=ROOT, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        for line in (r.stdout or "").splitlines():
            if line.startswith("__JSON__"):
                res = json.loads(line[len("__JSON__"):])
                res["_elapsed_s"] = round(time.time() - t0, 1)
                return res
        # 兜底：子命令走「早退」分支时只打印裸 JSON（无 __JSON__ 前缀，rc=1），
        # 例如 signal 的「台账无近5日选股记录」。解析出来才能在手机上显示真实原因。
        _txt = (r.stdout or "").strip()
        if _txt.startswith("{"):
            try:
                res = json.loads(_txt)
                res["_elapsed_s"] = round(time.time() - t0, 1)
                res.setdefault("ok", False)
                return res
            except ValueError:
                pass
        return {"ok": False, "error": "无 __JSON__ 输出 rc=%s" % r.returncode,
                "tail": (r.stdout or "")[-400:] + (r.stderr or "")[-400:]}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "超时 %ds" % timeout}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": "%s: %s" % (type(e).__name__, e)}


_KS_CACHE = None


def _ks():
    global _KS_CACHE
    if _KS_CACHE is None:
        from kline import kline_store as _kline_store 
        # 2026-11-19：消毒入口，防串码脏 high 污染复盘收益
        _KS_CACHE = _kline_store.load_store_sanitized()[0] or {}
    return _KS_CACHE


def _bars_of(code):
    d = _ks().get(code) or {}
    return d.get("snaps") or d.get("bars") or []


def _fwd_of(secid, asof, entry):
    bs = _bars_of(str(secid))
    if not bs:
        c6 = str(secid)[-6:]
        for pre in ("sh", "sz", "bj"):
            if _bars_of(pre + c6):
                bs = _bars_of(pre + c6)
                break
    if not bs:
        return "", ""
    dates = [str(b.get("date") or "")[:10] for b in bs]
    i = dates.index(asof) if asof in dates else next((k for k, d in enumerate(dates) if d >= asof), None)
    if i is None or i + 1 >= len(bs):
        return "", ""
    try:
        c0 = float(bs[i].get("close") or entry or 0)
        c1 = float(bs[i + 1].get("close") or 0)
    except (TypeError, ValueError):
        return "", ""
    if c0 <= 0 or c1 <= 0:
        return "", ""
    fwd1 = (c1 / c0 - 1.0) * 100.0
    bench = 0.0
    idx = _bars_of("sh000001")
    idates = [str(b.get("date") or "")[:10] for b in idx]
    if asof in idates:
        k = idates.index(asof)
        if k + 1 < len(idx):
            try:
                a0 = float(idx[k].get("close") or 0)
                a1 = float(idx[k + 1].get("close") or 0)
                if a0 > 0 and a1 > 0:
                    bench = (a1 / a0 - 1.0) * 100.0
            except (TypeError, ValueError):
                pass
    highs = []
    for b in bs[i + 1:i + 6]:
        try:
            h = float(b.get("high") or b.get("close") or 0)
            if h > 0:
                highs.append(h)
        except (TypeError, ValueError):
            pass
    short5 = (max(highs) / c0 - 1.0) * 100.0 if highs else None
    return (format(short5, ".3f") if short5 is not None else "",
            format(fwd1 - bench, ".3f"))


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
    if tags:
        return tags[:20]
    return "量价入选"


def pick_detail_section(days=6):
    import datetime as _dt
    led = os.path.join(ROOT, "data", "selection_records", "engine_live", "pick_ledger.jsonl")
    pct = chr(37)
    header = ["日期", "选入时间", "名称", "代码", "周期", "入选价", "短5高均" + pct, "T+1超额" + pct, "来源", "入选理由"]
    rows = []
    cutoff = (_dt.date.today() - _dt.timedelta(days=days)).isoformat()
    try:
        with open(led, encoding="utf-8") as f:
            lines = f.readlines()[-800:]
    except OSError:
        lines = []
    if lines:
        _ks()
    for ln in lines:
        try:
            d = json.loads(ln)
        except ValueError:
            continue
        asof = str(d.get("asof") or "")[:10]
        if asof < cutoff:
            continue
        ts = str(d.get("recorded_at") or d.get("time") or "")[11:16]
        for p in (d.get("picks") or []):
            if not isinstance(p, dict):
                continue
            secid = str(p.get("secid") or p.get("code") or "")
            entry = p.get("close") or p.get("price") or p.get("entry") or ""
            s5, ex1 = _fwd_of(secid, asof, entry)
            rows.append([asof, ts, str(p.get("name") or ""), secid[-6:],
                         str(p.get("period") or ""), str(entry), s5, ex1,
                         str(p.get("src") or p.get("source") or ""), _reason_of(p)])
    rows = rows[-MAX_ROWS:]
    return {"title": "逐票选股复盘(具体票/日期/价格/短5高均/T+1超额)",
            "header": header, "rows": rows,
            "note": "短5高均=入选后5日内最高价相对入选价; T+1超额=次日个股涨幅减上证涨幅; 均保留3位小数。",
            "png": "", "ok": bool(rows), "error": ""}


def build(keys, days=None):
    items = {}
    for k in keys:
        print("[复盘包] 运行 %s …" % k, flush=True)
        res = run_one(k, days=days)
        ok = bool(res.get("ok"))
        print("  %s %s 行=%d 用时 %ss" % (
            "✓" if ok else "✗", k,
            len(res.get("rows") or []), res.get("_elapsed_s") or res.get("error", "")[:60]), flush=True)
        items[k] = {
            "title": res.get("title") or k,
            "header": res.get("header") or [],
            "rows": res.get("rows") or [],
            "note": res.get("note") or "",
            "png": os.path.basename(res.get("png") or ""),
            "ok": ok,
            "error": res.get("error") or "",
        }
    items["pick_detail"] = pick_detail_section()
    doc = {"generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
           "source": "review_bundle", "days": days, "items": items}
    os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)
    with open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print("[复盘包] 已写 %s (%d 类)" % (OUT_PATH, len(items)))
    try:
        archive_history(doc)
    except Exception as e:  # noqa: BLE001
        print("[复盘包] 历史归档失败(不影响 latest): %s" % e)
    return doc


def _compact(items):
    """历史包只留表格数据，砍掉 png 名与超长 note，控体积。"""
    out = {}
    for k, it in (items or {}).items():
        rows = (it or {}).get("rows") or []
        out[k] = {
            "title": it.get("title") or k,
            "header": it.get("header") or [],
            "rows": rows[:MAX_ROWS],
            "note": (it.get("note") or "")[:800],
            "ok": bool(it.get("ok", True)),
            "error": it.get("error") or "",
        }
    return out


def archive_history(doc):
    """把本次结果按日期归档 + 重建成近 KEEP_DAYS 天的 review_history.json。

    手机端「⟳ 刷新」= APK 自算表 + 本文件（PC 历史推送）合并展示。
    """
    os.makedirs(HISTORY_DIR, exist_ok=True)
    day = (doc.get("generated_at") or "")[:10] or datetime.now().strftime("%Y-%m-%d")
    one = {"date": day, "generated_at": doc.get("generated_at"),
           "items": _compact(doc.get("items") or {})}
    with open(os.path.join(HISTORY_DIR, "%s.json" % day), "w", encoding="utf-8") as f:
        json.dump(one, f, ensure_ascii=False, indent=1)
    # 近 KEEP_DAYS 天（文件名即日期，天然可排序）
    files = sorted(x for x in os.listdir(HISTORY_DIR) if x.endswith(".json"))[-KEEP_DAYS:]
    days = []
    for fn in files:
        try:
            with open(os.path.join(HISTORY_DIR, fn), encoding="utf-8") as f:
                d = json.load(f)
            if d.get("items"):
                days.append(d)
        except (OSError, ValueError):
            continue
    merged = {"source": "review_history", "generated_at": doc.get("generated_at"),
              "keep_days": KEEP_DAYS, "n_days": len(days),
              "dates": [d.get("date") for d in days], "days": days}
    with open(HISTORY_PATH, "w", encoding="utf-8") as f:
        json.dump(merged, f, ensure_ascii=False, indent=1)
    print("[复盘包] 历史已归档 %s（近 %d 天 → %s）" % (day, len(days), HISTORY_PATH))
    return merged


def upload(path=None, with_history=True):
    """PUT 到 COS，复用 cos_utils（与 cloud_upload_params 同一套签名）。

    with_history=True 时同时上传 review_history.json（手机「⟳ 刷新」看 PC 历史推送）。
    """
    path = path or OUT_PATH
    if not os.path.exists(path):
        print("找不到 %s（先跑一次，或不加 --only-upload）" % path)
        return False
    try:
        from cloud.cos_utils import load_cloud_config, request, require_config, configured
    except Exception as e:  # noqa: BLE001
        print("cos_utils 不可用: %s" % e)
        return False
    cfg = load_cloud_config()
    # 注意：cos_utils.require_config() 未配置时会 sys.exit(2)（SystemExit 不继承 Exception），
    # 被守护进程调用会把整个 daemon 干掉 —— 所以先用 configured() 自己判，绝不让它 exit。
    if not configured(cfg):
        print("云端未配置（跳过上传）：需 app_config.json 的 cloud_sync 或 COS_* 环境变量")
        return False
    try:
        require_config(cfg)
    except SystemExit:
        print("云端配置被 require_config 拒绝（跳过上传）")
        return False

    def _put(local, key):
        if not os.path.exists(local):
            return False
        body = open(local, "rb").read()
        status, _, resp = request(
            cfg["secret_id"], cfg["secret_key"], cfg["bucket"], cfg["region"],
            "put", "/" + key, http_headers={"content-type": "application/json"}, body=body)
        if status == 200:
            print("已上传 ✓ %s/%s (%d KB)" % (cfg["bucket"], key, len(body) // 1024))
            return True
        print("上传失败 %s HTTP %s: %s"
              % (key, status, resp.decode("utf-8", "replace")[:300]))
        return False

    ok = _put(path, (cfg.get("review_key") or REVIEW_KEY).lstrip("/"))
    if with_history:
        _put(HISTORY_PATH, (cfg.get("review_history_key") or HISTORY_KEY).lstrip("/"))
    # 2026-11-06：推送表（选股/做T）结构化旁路导出，与复盘包一起上行。
    try:
        from push import push_bundle as _push_bundle 
        _push_bundle.publish_push_bundle("review_bundle", force=True)
    except Exception as e:
        print("推送表打包跳过:", type(e).__name__, e)
    if ok:
        print("手机端：工作台 → 📝 复盘 → ☁ 云同步（拉最新）/ ⟳ 刷新（含历史）")
    return ok


def main():
    ap = argparse.ArgumentParser(description="复盘结果打包（PC → APK）")
    ap.add_argument("--keys", default=",".join(DEFAULT_KEYS))
    ap.add_argument("--days", type=int, default=None)
    ap.add_argument("--with-ambush", action="store_true", help="追加埋伏扫描（慢）")
    ap.add_argument("--upload", action="store_true")
    ap.add_argument("--only-upload", action="store_true", help="跳过生成，只上传已有文件")
    ap.add_argument("--no-history", action="store_true",
                    help="只传 review_latest.json，不传历史包 review_history.json")
    a = ap.parse_args()

    if not a.only_upload:
        keys = [k.strip() for k in a.keys.split(",") if k.strip() in ALL_KEYS]
        if a.with_ambush and "ambush" not in keys:
            keys.append("ambush")
        if not keys:
            print("无有效 keys（可选：%s）" % ",".join(ALL_KEYS))
            return 1
        build(keys, days=a.days)
    if a.upload:
        return 0 if upload(with_history=not a.no_history) else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
