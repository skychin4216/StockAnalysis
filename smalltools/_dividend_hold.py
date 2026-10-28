# -*- coding: utf-8 -*-
"""持仓分红操盘（2026-10-28）

用户诉求（原话）：
> 「基金和高股息这两个页面，更应该重点关注**选中之后后期如何操盘**——跌不担心，因为
>  我们能通过做T改善持有成本；因此持有之后，怎么去拿到股息、拿到分红。」

本模块把「高股息/基金选出来的票」从**选股**推进到**拿到分红**这一段：
1. **分红日程**：下次除权除息日、每股派息（税前）、按持仓股数算税后到手；
2. **红利税**：按持股期限差别化（<1 月 20% / 1 月~1 年 10% / ≥1 年 0），并给出「免税日」；
3. **除权跳空提示**：除权参考价 = 前收 − 每股派息 —— 那天账面"跌了"是机械除权，
   不要当成破位去砍仓（这是持股人最容易犯的错）；
4. **填权概率**：引用 `docs/分红填权贴权统计.md` 的实证（全样本 43.2/44.6/45.0%，
   弱市更高 48.4/51.6/60.6%），换算「除权后回补到除权前收盘」的目标价；
5. **做T摊薄测算**：按近 20 日振幅中位数估每次 T 能抓多少，算「摊到目标成本要几次 T」，
   与 `_t_range.py`（T-1 预测区间）配合使用。

CLI:
    python smalltools/_dividend_hold.py                 # 扫 data/_holdings.json 出卡片
    python smalltools/_dividend_hold.py --code 600188   # 只看一只
    python smalltools/_dividend_hold.py --upload        # 上传 COS 给 APK「🧧 分红操盘」看
"""
import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

HOLDINGS = os.path.join(ROOT, "data", "_holdings.json")
OUT = os.path.join(ROOT, "data", "_dividend_hold.json")
KEY = "stockanalysis/quant/dividend_hold.json"

# 填权概率（来源 docs/分红填权贴权统计.md 实证，2026-09 批次）
FILL_ALL = {5: 43.2, 10: 44.6, 20: 45.0}
FILL_WEAK = {5: 48.4, 10: 51.6, 20: 60.6}


def full_code(bare):
    b = str(bare or "").strip()
    if b[:2] in ("sh", "sz", "bj"):
        return b
    if len(b) != 6:
        return b
    return ("sh" if b[0] in "56" else "sz" if b[0] in "013" else "bj") + b


def bare6(code):
    c = str(code or "")
    return c[2:] if len(c) > 6 else c


def load_holdings(path=None):
    p = path or HOLDINGS
    if not os.path.exists(p):
        return []
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return []
    if isinstance(data, dict):
        data = data.get("holdings") or data.get("result") or []
    return [h for h in data if isinstance(h, dict) and h.get("code")]


def buy_date_of(h):
    """买入日：优先字段，其次从 note 里的日期（如「2026-09-16 实仓」）近似。"""
    for k in ("buy_date", "buyDate", "open_date"):
        v = str(h.get(k) or "")[:10]
        if re.match(r"20\d\d-\d\d-\d\d", v):
            return v
    m = re.search(r"(20\d\d-\d\d-\d\d)", str(h.get("note") or ""))
    return m.group(1) if m else None


def tax_rate(buy_date, today=None):
    """红利税差别化：持股 <1 月 20% / 1 月~1 年 10% / ≥1 年 0。"""
    if not buy_date:
        return 0.10, None          # 未知按 1 月~1 年保守计
    today = today or datetime.now().date()
    try:
        buy = datetime.strptime(buy_date, "%Y-%m-%d").date()
    except ValueError:
        return 0.10, None
    days = (today - buy).days
    rate = 0.20 if days < 30 else (0.10 if days < 365 else 0.0)
    free_day = buy + timedelta(days=365)
    return rate, free_day.strftime("%Y-%m-%d")


def _snaps(code):
    try:
        from _kline_store import load_store
        return (load_store().get(full_code(code)) or {}).get("snaps") or []
    except Exception:  # noqa: BLE001
        return []


def _price(code, snaps):
    """实时价优先（腾讯），失败回昨日收盘。"""
    try:
        from _rt_quote import rt_quote
        q = rt_quote([full_code(code)]) or {}
        p = (q.get(full_code(code)) or {}).get("price")
        if p:
            return float(p), "实时"
    except Exception:  # noqa: BLE001
        pass
    if snaps:
        return float(snaps[-1]["close"]), "昨收"
    return 0.0, "无数据"


def _amp_median(snaps, n=20):
    """近 n 日振幅中位数（%），用于估「一次 T 能抓多少」。"""
    seg = snaps[-n:]
    amps = []
    for s in seg:
        lo = float(s.get("low") or s["close"])
        hi = float(s.get("high") or s["close"])
        if s["close"] > 0:
            amps.append((hi - lo) / s["close"] * 100)
    if not amps:
        return 0.0
    amps.sort()
    return amps[len(amps) // 2]


def build_card(h, divs, today=None, market_weak=None):
    """单只持仓的分红操盘卡（dict）。"""
    today = today or datetime.now().date()
    code, name = full_code(h.get("code")), h.get("name") or h.get("code")
    qty = float(h.get("qty") or 0)
    cost = float(h.get("avg") or 0)
    snaps = _snaps(code)
    price, src = _price(code, snaps)
    recs = (divs or {}).get(bare6(code)) or []

    # 下次除权 + 最近一次已实施（用于估年化股息）
    future = sorted([r for r in recs if r.get("date") and r["date"] >= today.isoformat()],
                    key=lambda r: r["date"])
    past = [r for r in recs if r.get("date") and r["date"] < today.isoformat()]
    nxt = future[0] if future else None
    last = max(past, key=lambda r: r["date"]) if past else None
    has_future = nxt is not None      # 只有「未来还有除权日」才谈「能拿到」和「除权参考价」
    dps12 = sum(float(r.get("dps") or 0) for r in recs
                if r.get("date", "") >= (today - timedelta(days=365)).isoformat())
    dps_next = float((nxt or last or {}).get("dps") or 0.0)

    rate, free_day = tax_rate(buy_date_of(h), today)
    gross = dps_next * qty
    net = gross * (1 - rate)
    dy_now = (dps12 / price * 100) if price > 0 else 0.0

    # 一年派几次息？（2026-10-28 用户问「一年只派一次息么」）
    per_year = {}
    for r in recs:
        d = r.get("date") or ""
        if len(d) >= 4:
            per_year[d[:4]] = per_year.get(d[:4], 0) + 1
    times_desc = "无记录"
    if per_year:
        vals = list(per_year.values())
        hi = max(vals)
        times_desc = ("每年 %d 次" % hi) if hi >= 2 else "每年 1 次"

    # 板块季节性（读 _sector_season.json；低点高发月/最弱月）
    season_note = ""
    try:
        sp = os.path.join(ROOT, "data", "_sector_season.json")
        if os.path.exists(sp):
            with open(sp, encoding="utf-8") as f:
                season = (json.load(f) or {}).get("season") or {}
            sec = (h.get("sector") or "").strip()
            r = season.get(sec)
            if r:
                low = r["low_month_top3"][0] if r.get("low_month_top3") else None
                worst = r.get("worst_month") or {}
                best = r.get("best_month") or {}
                if low:
                    season_note = ("%s：年内低点 %d月最多（%d次）；最弱 %d月 %+.2f%%、"
                                   "最强 %d月 %+.2f%%（近10年）"
                                   % (sec, low["month"], low["cnt"],
                                      worst.get("month", 0), worst.get("mean", 0.0),
                                      best.get("month", 0), best.get("mean", 0.0)))
    except (OSError, ValueError):
        season_note = ""

    # 除权参考价（机械跳空）
    ex_price = max(0.0, price - dps_next) if dps_next else price
    fill = FILL_WEAK if market_weak else FILL_ALL

    # 做T摊薄：一次 T 抓 振幅中位数的一半（保守），动 1/3 仓位
    amp = _amp_median(snaps)
    t_qty = max(100, int(qty / 3.0 / 100) * 100)          # 每次动 1/3 仓，取整百股
    one_t = amp * 0.5 / 100.0 * t_qty * price              # 单次 T 的降本金额（元）
    cost_gap = max(0.0, cost - price) * qty               # 还差多少才回本
    times = int(cost_gap / one_t) + 1 if one_t > 0 and cost_gap > 0 else 0

    return {
        "code": code, "bare": bare6(code), "name": name, "qty": qty,
        "cost": round(cost, 3), "price": round(price, 3), "price_src": src,
        "pnl_pct": round((price / cost - 1) * 100, 2) if cost > 0 else 0.0,
        "dps_next": round(dps_next, 4),
        "div_pending": has_future,
        "next_ex_date": (nxt or {}).get("date") or "",
        "last_ex_date": (last or {}).get("date") or "",
        "div_yield": round(dy_now, 2),
        "tax_rate": int(rate * 100),
        "tax_free_day": free_day or "",
        "gross_div": round(gross, 2),
        "net_div": round(net, 2),
        "ex_ref_price": round(ex_price, 3),
        "fill_prob": {str(k): v for k, v in fill.items()},
        "fill_target": round(price, 3),
        "amp20": round(amp, 2),
        "one_t_benefit": round(one_t, 2),
        "t_times_needed": times,
        # 2026-10-28 补：用户问「摊平要 12 次 T，那买多少股、本金多少」
        "position_value": round(qty * price, 2),      # 当前市值（本金口径）
        "t_qty": t_qty,                               # 每次动多少股
        "t_cash": round(t_qty * price, 2),            # 每次动用的资金
        "div_times": times_desc,                      # 一年派几次息
        "season_note": season_note,                   # 板块季节性（低点月/最弱月）
        "sector": h.get("sector") or "",
        "note": h.get("note") or "",
    }


def render(cards, market_weak=None):
    """中文卡片文本（企微/APK 都能直接看）。"""
    L = ["🧧 持仓分红操盘（%s）" % datetime.now().strftime("%Y-%m-%d %H:%M")]
    if market_weak:
        L.append("　（弱市口径填权概率）")
    L.append("")
    for c in cards:
        L.append("【%s %s】%d股 成本%.3f 现价%.3f（%s）%+.1f%%"
                 % (c["name"], c["bare"], c["qty"], c["cost"], c["price"],
                    c["price_src"], c["pnl_pct"]))
        if c.get("div_pending") and c["next_ex_date"]:
            L.append("　🧾 下次除权 %s ｜ 每股派息 %.4f 元（现价股息率 %.2f%%）"
                     % (c["next_ex_date"], c["dps_next"], c["div_yield"]))
            if c["gross_div"] > 0:
                L.append("　💰 按现持仓【能拿到】税前 %.0f 元 → 税后 %.0f 元（红利税 %d%%%s）"
                         % (c["gross_div"], c["net_div"], c["tax_rate"],
                            "，持满1年免税日 %s" % c["tax_free_day"] if c["tax_free_day"] else ""))
            L.append("　⚠️ 除权参考价 %.3f（= 现价 − 派息）；那天账面跌是机械除权，别当破位砍"
                     % c["ex_ref_price"])
            L.append("　📈 填权概率 5/10/20日 = %s/%s/%s%%，目标价 %.3f（回补除权缺口）"
                     % (c["fill_prob"]["5"], c["fill_prob"]["10"], c["fill_prob"]["20"],
                        c["fill_target"]))
        elif c["last_ex_date"]:
            L.append("　🧾 最近已除权 %s ｜ 派息 %.4f 元/股（年化股息率 %.2f%%，%s）；"
                     "本期已过，等下一年度预案"
                     % (c["last_ex_date"], c["dps_next"], c["div_yield"], c["div_times"]))
            if c["gross_div"] > 0 and c["qty"] > 0:
                L.append("　💰 若按本次派息再持一年：约 税前 %.0f 元 / 税后 %.0f 元（红利税 %d%%%s）"
                         % (c["gross_div"], c["net_div"], c["tax_rate"],
                            "，免税日 %s" % c["tax_free_day"] if c["tax_free_day"] else ""))
        else:
            L.append("　🧾 近 4 年无分红记录（不是收息票，别按高股息拿）")
        # 做T摊薄：把「本金 / 每次动多少股、多少钱」写清楚（用户 2026-10-28 追问）
        if c["qty"] > 0:
            L.append("　🔁 做T摊薄：持仓市值 %.0f 元（%d 股 × %.3f）｜每次动 %d 股 ≈ %.0f 元"
                     % (c["position_value"], c["qty"], c["price"], c["t_qty"], c["t_cash"]))
            L.append("　　 近20日振幅中位 %.2f%% → 单次抓一半约降本 %.0f 元"
                     % (c["amp20"], c["one_t_benefit"]))
        else:
            L.append("　🔁 做T摊薄：近20日振幅中位 %.2f%%（未持仓，按 1 手估算请先填 qty）"
                     % c["amp20"])
        if c["t_times_needed"]:
            L.append("　→ 摊平到成本价约需 %d 次 T（合计约 %.0f 元；区间用 `_t_range.py --batch`）"
                     % (c["t_times_needed"], c["one_t_benefit"] * c["t_times_needed"]))
        else:
            L.append("　→ 已浮盈，做T只为增厚；区间用 `_t_range.py --batch` 出 T-1 预测")
        if c.get("season_note"):
            L.append("　🗓 %s" % c["season_note"])
        if c.get("note"):
            L.append("　📝 %s" % c["note"][:80])
        L.append("")
    L.append("口径：红利税差别化（<1月20% / 1月~1年10% / ≥1年0）；填权概率取自 "
             "docs/分红填权贴权统计.md。")
    return "\n".join(L)


def run(code=None, market_weak=None, holdings_path=None):
    from _dividend_watch import fetch_dividends
    hs = load_holdings(holdings_path)
    if code:
        b = bare6(code)
        hs = [h for h in hs if bare6(h.get("code")) == b] or [
            {"code": code, "name": code, "qty": 0, "avg": 0}
        ]
    if not hs:
        print("无持仓（data/_holdings.json 为空）")
        return {"generated_at": datetime.now().isoformat(), "cards": []}
    divs = fetch_dividends([h["code"] for h in hs])
    cards = [build_card(h, divs, market_weak=market_weak) for h in hs]
    return {"generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "market_weak": bool(market_weak), "cards": cards}


def upload(doc):
    try:
        from cos_utils import load_cloud_config, request, configured
    except Exception as e:  # noqa: BLE001
        print("cos_utils 不可用: %s" % e)
        return False
    cfg = load_cloud_config()
    if not configured(cfg):
        print("云端未配置（跳过上传）")
        return False
    body = json.dumps(doc, ensure_ascii=False).encode("utf-8")
    key = (cfg.get("dividend_hold_key") or KEY).lstrip("/")
    status, _, resp = request(
        cfg["secret_id"], cfg["secret_key"], cfg["bucket"], cfg["region"],
        "put", "/" + key, http_headers={"content-type": "application/json"}, body=body)
    if status == 200:
        print("分红操盘卡已上传 ✓ %s/%s (%d KB)" % (cfg["bucket"], key, len(body) // 1024))
        print("手机端：「💰 股息 → 🧧 分红操盘」")
        return True
    print("上传失败 HTTP %s: %s" % (status, resp.decode("utf-8", "replace")[:300]))
    return False


def main():
    ap = argparse.ArgumentParser(description="持仓分红操盘卡（除权/红利税/填权/做T摊薄）")
    ap.add_argument("--code", default="", help="只看一只（bare6 或 full）")
    ap.add_argument("--weak", action="store_true", help="用弱市填权概率口径")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--upload", action="store_true", help="上传 COS 给手机看")
    a = ap.parse_args()
    doc = run(a.code or None, a.weak)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    if a.json:
        print(json.dumps(doc, ensure_ascii=False, indent=1))
    else:
        print(render(doc["cards"], doc["market_weak"]))
        print("已落盘 %s" % OUT)
    if a.upload:
        upload(doc)


if __name__ == "__main__":
    main()
