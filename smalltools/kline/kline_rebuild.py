# -*- coding: utf-8 -*-
"""K 线价格事实源重建（2026-11-29）。

## 根因（实测）

`data/kline_store.json` 里一批高分红股的历史段是**坏掉的前复权**：
腾讯 `web.ifzq.gtimg.cn/appstock/app/newfqkline/get` 的 `qfq` 参数返回的序列
**自身带 ±20%~80% 的假跳变、还出现负价格**，store 原样抄了进去。

实测 sh600188 兖矿能源：
  · 腾讯 qfq 序列 2012-2026 共 3613 根里有 **306 根**单日跳变 >10.5%，
    2021-03-24 甚至出现 **-0.16 元**的"前复权价"；
  · 同一接口的**不复权（raw）**序列同样 3613 根里只有 **3 根**跳变 >10.5%
    （2023-07-17 / 2024-07-08 / 2026-07-24，全部对应真实除权除息日）。

→ 结论：**raw 是可用的价格事实源，qfq 不可用**。

## 本模块做什么

1. `fetch_raw(code)` —— 腾讯 newfqkline 不复权日 K，按日期段向前翻页取全历史。
2. `rebuild_qcf(raw_snaps, xdg_recs)` —— 用东财送转/派息记录把 raw 还原成
   **连续的前复权价**（复权因子 = Π 每次除权的 (1+送转比例)/(除权参考价比)），
   供收益率/位置类指标使用；raw 本身保留下来供**股息率分母**等绝对量纲使用。
3. `rebuild_store()` —— 只重建**受影响**的票（store 里存在 close<=0 或
   |日涨跌|>21% 的坏点），其余原样保留（避免动 240MB 源文件里正常的票）。

## 为什么不能只靠 store 自带的复权

store 的 `src=tencent0` 段是从**多次不同日期**的分段拼接来的
（600188 有 7 段、601225 有 7 段），拼接点就是 ±20% 假跳变的来源。
用 raw 重取全历史再重算复权因子，才能得到一条**全程连续**的价格序列。

## 用法

    python smalltools/_kline_rebuild.py --audit          # 只体检，不写盘
    python smalltools/_kline_rebuild.py --codes sh600188 sh601225   # 指定票重建
    python smalltools/_kline_rebuild.py --all-affected   # 重建全部受影响票
    python smalltools/_kline_rebuild.py --apply           # 真正写回 kline_store
"""
from __future__ import print_function
import argparse
import datetime as dt
import json
import os
import shutil
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import time

HERE = TOOLS
TOOLS = os.path.dirname(HERE)
for _p in (HERE, TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from util import bootstrap as _bs_path 
ROOT = _bs_path.ensure_path()

STORE = os.path.join(ROOT, "data", "kline_store.json")
XDG_CACHE = os.path.join(ROOT, "data", "_div_xdg_cache.json")
RAW_CACHE = os.path.join(ROOT, "data", "_kline_raw_cache.json")
NET_URL = "https://web.ifzq.gtimg.cn/appstock/app/newfqkline/get"
HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"}
PAGE = 640
MAX_JUMP = 0.21          # A 股单日上限 20%（四舍五入到 21~22%）
RAW_JUMP_OK = 0.105      # raw 序列里允许的真实除权跳变上限（10.5%）
XD_RATIO_MIN = 0.50      # 向下跳空 ratio ≥ 0.5 → 判为年度分红除权（东财送转表未收录科创板）

_C = {}


# ---------------------------------------------------------------- 网络

def fetch_raw(code, end="2026-12-31", max_pages=40, sleep=0.15):
    """腾讯不复权日 K 全历史。返回 {date: [open, close, high, low, volume]}。

    newfqkline 的 raw 用 `day` 键；用「结束日期往前翻页」的方式取全历史
    （每次 640 根），实测稳定。
    """
    import requests
    out = {}
    end = end
    for _ in range(max_pages):
        params = {"param": "%s,day,,%s,%d," % (code, end, PAGE)}
        try:
            r = requests.get(NET_URL, params=params, headers=HEADERS, timeout=25)
            r.raise_for_status()
            node = (r.json().get("data") or {}).get(code) or {}
        except Exception as e:  # noqa: BLE001
            print("    %s 抓取失败: %s" % (code, str(e)[:90]))
            break
        arr = node.get("day") or []
        if not arr:
            break
        for x in arr:
            try:
                out[str(x[0])] = [float(x[1]), float(x[2]), float(x[3]),
                                  float(x[4]), float(x[5])]
            except (TypeError, ValueError, IndexError):
                continue
        if len(arr) < PAGE:
            break
        end = (dt.date.fromisoformat(str(arr[0][0])) - dt.timedelta(days=1)).isoformat()
        time.sleep(sleep)
    return out


def raw_cache_get():
    if "raw" in _C:
        return _C["raw"]
    doc = {}
    try:
        with open(RAW_CACHE, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        doc = {}
    data = doc.get("data") if isinstance(doc, dict) else None
    if not isinstance(data, dict):
        data = {}
    _C["raw"] = data
    return data


def _raw_snaps(code):
    """raw 缓存的 {date: [open, close, high, low, volume]}。"""
    rec = raw_cache_get().get(code)
    if not rec:
        return {}
    out = {}
    for d, v in rec.items():
        try:
            out[str(d)] = [float(v[0]), float(v[1]), float(v[2]),
                            float(v[3]), float(v[4])]
        except (TypeError, ValueError, IndexError):
            continue
    return out


def raw_cache_put(code, rec):
    data = raw_cache_get()
    data[code] = rec
    tmp = RAW_CACHE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"ts": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                   "data": data}, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, RAW_CACHE)


def fetch_raw_many(codes, workers=6, progress_every=20):
    """并行抓 raw 全历史。返回 {code: raw}（不入缓存，由调用方决定）。"""
    from concurrent.futures import ThreadPoolExecutor
    out = {}
    done = [0]

    def one(code):
        r = fetch_raw(code)
        done[0] += 1
        if done[0] % progress_every == 0:
            print("  raw 抓取 %d/%d" % (done[0], len(codes)), flush=True)
        return code, r

    with ThreadPoolExecutor(max_workers=workers) as ex:
        for code, r in ex.map(one, codes):
            if r:
                out[code] = r
    return out


def xdg_records():
    """{裸码: [[除权日, 每股派息, 每10股送转数], ...]}"""
    if "xdg" in _C:
        return _C["xdg"]
    try:
        with open(XDG_CACHE, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        doc = {}
    data = doc.get("data") if isinstance(doc, dict) else None
    if not isinstance(data, dict):
        data = {}
    _C["xdg"] = data
    return data


# ---------------------------------------------------------------- 复权

def _bare(code):
    return str(code)[-6:]


def rebuild_qcf(raw, xdg):
    """把不复权价还原成**连续的前复权价**。

    复权因子（每个除权日 e）：
        f(e) = (close_prev(e) - dps(e)) / ((1 + r(e)) * close_prev(e))
    其中 dps(e)=每股派息，r(e)=每10股送转数/10（转增/送股比例）。
    除权参考价 = (close_prev - dps) / (1 + r)，与前收盘的比值即当日跳空系数。
    qcf(t) = raw(t) × Π_{e > t} f(e)   （前复权：最新价不动，历史价向前缩放）

    送转记录缺失时退化为「纯现金分红」系数，仍能保证连续性。
    """
    dates = sorted(raw)
    if not dates:
        return {}
    # 除权日 → 系数
    fac = {}
    for d, dps, ratio in (xdg or []):
        prev = None
        for x in dates:
            if x < d:
                prev = x
            else:
                break
        if prev is None:
            continue
        p = raw[prev][1]
        if p <= 0:
            continue
        r = (float(ratio or 0.0)) / 10.0
        f = (p - float(dps or 0.0)) / ((1.0 + r) * p)
        if f <= 0:
            f = (p - float(dps or 0.0)) / p
        if f <= 0:
            continue
        fac[d] = f
    # 从后往前累乘
    out = {}
    acc = 1.0
    idx = len(dates) - 1
    edates = sorted(fac)
    ei = len(edates) - 1
    for i in range(len(dates) - 1, -1, -1):
        d = dates[i]
        while ei >= 0 and edates[ei] > d:
            acc *= fac[edates[ei]]
            ei -= 1
        out[d] = raw[d][1] * acc
    _ = idx
    return out


# ---------------------------------------------------------------- 体检

def audit(store, verbose=True):
    """找出 store 里价格**严重损坏**的票。

    判据（任一命中即认为严重损坏）：
      ① 存在 close<=0 的根（复权把价格减成负数）；
      ② 单日 |close/prev-1| > 50% 的根（A 股涨跌停上限 20%，>50% 必是复权毛刺）；
      ③ 历史段大量 close<0.5 元（复权压价，最低值 < 0.5 且根数占比 >5%）。

    注意：21%~50% 的跳变**多数是真实除权**（双创 20% 涨停 + 高送转除权叠加），
    不能一律当坏点 —— 这是 `_kline_repair_adj.py` 当年误删数据的原因。
    """
    bad = {}
    for code, ent in (store or {}).items():
        snaps = (ent or {}).get("snaps") or []
        if len(snaps) < 60:
            continue
        reasons = []
        prev = None
        big_jumps = 0
        negs = 0
        tiny = 0
        for s in snaps:
            try:
                c = float(s.get("close") or 0)
            except (TypeError, ValueError):
                c = 0.0
            if c <= 0:
                negs += 1
            elif c < 0.5:
                tiny += 1
            if prev and prev > 0 and c > 0 and abs(c / prev - 1) > 0.50:
                big_jumps += 1
            if c > 0:
                prev = c
        if negs:
            reasons.append("负收盘×%d" % negs)
        if big_jumps:
            reasons.append("跳变>50%%×%d" % big_jumps)
        if tiny > len(snaps) * 0.05:
            reasons.append("压价<0.5元×%d" % tiny)
        if reasons:
            bad[code] = {"n": len(snaps), "why": reasons}
    if verbose:
        print("严重受损票 %d / %d" % (len(bad), len(store or {})))
        for code, info in sorted(bad.items(), key=lambda kv: -kv[1]["n"])[:40]:
            print("  %-10s %-8s n=%-5d %s"
                  % (code, (store.get(code) or {}).get("name"), info["n"],
                     " ".join(info["why"])))
    return bad


def verify_raw(code, raw, xd=None):
    """raw 序列自身的**真脏点**。

    ⚠ 2026-11-30 修正（此前把大量正常票误判为可疑 → 重建链只跑了 122 只）：
    旧口径「>10.5% 的跳变数 > 总根数 1% 就跳过」**过于严苛**。实测 14756 处 raw 跳变里
    只有 **1936 处**落在东财除权日，其余 **12820 处**是创业板/科创板**正常的 11%~20% 涨幅**
    （双创涨跌停 20%，2021-07-12 sz300394 24.52→27.36 = +11.6% 是真实行情）。
    → 阈值 10.5% 把正常的双创大涨全当成脏点，337 只票因此永远重建不了。

    新判据（按 ratio 分三类）：
      ① 除权日白名单命中 → **真实除权**，放行；
      ② 向上跳（c > prev）→ 双创正常涨停/大涨，放行；
      ③ 向下跳空但 ratio ∈ [XD_RATIO_MIN, 1) → **年度分红除权**（东财送转表未收录科创板，
         实测 sh688313 全序列 ratio 稳定在 0.81~0.89 逐年一次），放行；
      ④ ratio < XD_RATIO_MIN（跌超一半且非除权日）或 >5 倍 → **真脏点**，计入可疑。
    """
    dates = sorted(raw)
    xdays = set()
    for rec in (xd or []):
        try:
            xdays.add(str(rec[0])[:10])
        except (IndexError, TypeError):
            continue
    jumps = []
    prev = None
    for d in dates:
        c = raw[d][1]
        if prev and prev > 0 and abs(c / prev - 1) > RAW_JUMP_OK:
            ratio = c / prev
            on_xdg = d in xdays
            if not on_xdg:
                if c > prev:
                    pass                      # ② 向上：双创正常涨停/大涨 → 放行
                elif ratio >= XD_RATIO_MIN:
                    pass                      # ③ 年度分红除权（东财表未收录科创板）→ 放行
                else:
                    jumps.append((d, prev, c))  # ④ 跌超一半且非除权日 → 真脏点
        if c > 0:
            prev = c
    return jumps


# ---------------------------------------------------------------- 重建

def rebuild_code(code, store_entry, apply_changes=False):
    """重建单只票。返回 (新 snaps, 统计) 或 None（不需要重建）。

    优先用 raw 缓存（已有则不联网），缓存缺失才联网抓。
    """
    raw = _raw_snaps(code)
    if len(raw) < 60:
        raw = fetch_raw(code)
    if len(raw) < 60:
        print("  %s raw 不足（%d 根），跳过" % (code, len(raw)))
        return None
    xd = xdg_records().get(_bare(code)) or []
    jumps = verify_raw(code, raw, xd)
    # 2026-11-30：自检只拦「非除权日的向下跳空/极端倍数」，
    # 阈值放宽到 1%（原口径把双创正常大涨也计入，337 只票被永久跳过）。
    if len(jumps) > max(3, len(raw) * 0.01):
        print("  %s raw 自身可疑（%d 处非除权向下跳空），跳过" % (code, len(jumps)))
        return None
    if code not in raw_cache_get():
        raw_cache_put(code, {d: v for d, v in raw.items()})

    qcf = rebuild_qcf(raw, xd)
    old = (store_entry or {}).get("snaps") or []

    # 保留原 store 的 volume/turnover 等附加信息：按日期对齐
    extra = {}
    for s in old:
        extra[str(s.get("date"))] = s
    snaps = []
    for d in sorted(raw):
        o = extra.get(d) or {}
        c = qcf.get(d, raw[d][1])
        if c <= 0:
            continue
        # ⚠ 2026-11-30 修 **high/low 写反 bug**（本轮实测暴露）：
        #   raw 缓存每条是 [open, close, high, low, volume]
        #   （腾讯 day 数组 [日期,开,收,高,低,量]，fetch_raw 存 x[1..5]）
        #   原实现 high 取 raw[d][3]（实为 low）、low 取 raw[d][2]（实为 high）
        #   → 全池 high<low → 振幅 (high-low)/prev 变**负数**
        #   → `_wbo_short._amp_ge3`（振幅≥3% 硬过滤）全部返回 False
        #   → **生产短线链选不出任何票**（实测 2026-11-27：旧数据 5 只 → 新数据 0 只）。
        #   close 用的是 raw[d][1]（复权后），open/high/low 需按 **同比例**缩放到复权口径。
        hi = raw[d][2]
        lo = raw[d][3]
        op = raw[d][0]
        # 复权比例（close 是复权后的，raw 的开高低是未复权的）
        k = (c / raw[d][1]) if raw[d][1] > 0 else 1.0
        snaps.append({
            "date": d,
            "open": round(op * k, 4),
            "close": round(c, 4),
            "high": round(hi * k, 4),
            "low": round(lo * k, 4),
            "volume": float(o.get("volume") or raw[d][4] or 0),
            "changePct": float(o.get("changePct") or 0),
            "turnover": float(o.get("turnover") or 0),
        })
    # changePct 用重建后的价重算（原来是坏序列算出来的）
    prev = None
    for s in snaps:
        c = s["close"]
        if prev and prev > 0:
            s["changePct"] = round((c / prev - 1.0) * 100.0, 4)
        prev = c
    stats = {
        "old_n": len(old), "new_n": len(snaps),
        "raw_jumps": len(jumps),
        "old_first": old[0]["date"] if old else None,
        "new_first": snaps[0]["date"] if snaps else None,
        "old_last": old[-1]["date"] if old else None,
        "new_last": snaps[-1]["date"] if snaps else None,
    }
    if apply_changes:
        store_entry["snaps"] = snaps
        store_entry["src"] = "tencent_raw_qcf"
    return snaps, stats


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--audit", action="store_true", help="只体检")
    ap.add_argument("--codes", nargs="*", default=None, help="指定票")
    ap.add_argument("--all-affected", action="store_true", help="全部受损票")
    ap.add_argument("--fetch-raw-all", action="store_true",
                    help="并行抓全 store 的 raw（不复权）到 _kline_raw_cache.json")
    ap.add_argument("--apply", action="store_true", help="写回 kline_store")
    ap.add_argument("--limit", type=int, default=0, help="限制处理数量")
    a = ap.parse_args()

    with open(STORE, encoding="utf-8") as f:
        store = json.load(f)

    if a.fetch_raw_all:
        codes = sorted(store.keys())
        if a.limit:
            codes = codes[:a.limit]
        print("并行抓 raw：%d 只（workers=6）" % len(codes))
        t0 = time.time()
        got = fetch_raw_many(codes, workers=6)
        print("抓完 %d 只，用时 %.0fs" % (len(got), time.time() - t0))
        data = raw_cache_get()
        data.update(got)
        tmp = RAW_CACHE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"ts": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                       "data": data}, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, RAW_CACHE)
        print("已写 %s（%d 只）" % (RAW_CACHE, len(data)))
        return

    if a.audit or not (a.codes or a.all_affected):
        bad = audit(store)
        if not (a.codes or a.all_affected):
            return
    else:
        bad = audit(store, verbose=False)

    codes = a.codes or sorted(bad.keys())
    if a.limit:
        codes = codes[:a.limit]
    print("待处理 %d 只" % len(codes))

    results = []
    for i, code in enumerate(codes, 1):
        print("[%d/%d] %s" % (i, len(codes), code))
        r = rebuild_code(code, store.get(code), apply_changes=a.apply)
        if not r:
            continue
        snaps, stats = r
        results.append((code, stats))
        print("    %s→%s n:%d→%d raw跳变%d"
              % (stats["old_first"], stats["old_last"], stats["old_n"],
                 stats["new_n"], stats["raw_jumps"]))

    if a.apply and results:
        bak = STORE + ".bak_" + dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        shutil.copy2(STORE, bak)
        print("已备份 → %s" % bak)
        tmp = STORE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(store, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, STORE)
        print("已写回 %s（%d 只）" % (STORE, len(results)))
    elif results:
        print("未写盘（加 --apply 才落盘），如需写回请重跑 --apply")


if __name__ == "__main__":
    main()
