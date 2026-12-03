# -*- coding: utf-8 -*-
"""
本地行情 / 选股数据查询 CLI —— 供 CodeBuddy 的 skill 与 MCP server 调用。

数据源：
  · 离线：data/kline_store.json（688 只日K，已在 smalltools 内维护）
  · 在线：腾讯 qt.gtimg.cn（实时价 / 基本面，项目已在用，本机可联网）

命令：
  kline <code> [--days 60]                      近 N 日 OHLC 摘要 + 振幅体制(§4.9)
  realtime <code1,code2>                       腾讯实时价 / 涨跌幅
  fundamentals <code>                          PE / PB / 营收% / 净利% / 总市值
  screen [--grp 扩张启动] [--zone 低位]         按振幅体制筛选（§4.9，全池 688 只）
        [--min-a20 2.5] [--max-a20 7] [--rel 1.5] [--limit 20]

复现：python smalltools/ingest/ask_data.py kline 600519 --days 30
"""
import argparse
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
_HERE = TOOLS
HERE = TOOLS
sys.path.insert(0, TOOLS)
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# _t_range 等同目录模块需可 import
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)


def _store():
    return json.load(open(os.path.join(ROOT, "data", "kline_store.json"), encoding="utf-8"))


def cmd_kline(args):
    st = _store()
    e = st.get(args.code)
    if not e:
        return "未找到 %s" % args.code
    snaps = e.get("snaps") or []
    n = min(args.days, len(snaps))
    tail = snaps[-n:]
    out = ["%s %s 近 %d 日:" % (e.get("name", ""), args.code, n)]
    for b in tail[-10:]:
        out.append("%s 收%.2f 高%.2f 低%.2f 量%.0f" % (
            b["date"][:10], float(b["close"]), float(b["high"]),
            float(b["low"]), float(b.get("volume") or 0)))
    # 振幅体制
    sys.path.insert(0, ROOT)
    from t import t_range as tr 
    if len(snaps) >= 22:
        r = tr.amp_regime(snaps, lookback=20)
        out.append("振幅体制: %s · %s" % (r["grp"], r["note"]))
        out.append("  A20=%.2f%% rel=%.2f zone=%s t_ok=%s" % (
            r["a20"], r["rel"], r["zone"], r["t_ok"]))
    return "\n".join(out)


def _qt(codes):
    """腾讯 qt.gtimg 实时/基本面。返回 {code: [字段...]}。"""
    q = ",".join(codes)
    url = "http://qt.gtimg.cn/q=" + urllib.parse.quote(q)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    raw = urllib.request.urlopen(req, timeout=8).read().decode("gbk", "ignore")
    res = {}
    for line in raw.split(";"):
        line = line.strip()
        if not line.startswith("v_"):
            continue
        key, _, val = line.partition("=")
        code = key[2:-1]
        val = val.strip().strip('"')
        if val:
            res[code] = val.split("~")
    return res


def cmd_realtime(args):
    codes = [c.strip() for c in args.codes.split(",") if c.strip()]
    try:
        d = _qt(codes)
    except Exception as ex:  # noqa: BLE001
        return "实时接口失败: %s（本机需联网；沙箱环境通常无外网）" % ex
    out = []
    for c in codes:
        v = d.get(c)
        if not v:
            out.append("%s: —" % c)
            continue
        name = v[1]
        price = v[3]
        yclose = v[4]
        pct = (float(price) / float(yclose) - 1) * 100 if yclose else 0
        out.append("%s %s 现价%s 涨%.2f%%" % (c, name, price, pct))
    return "\n".join(out)


def cmd_fundamentals(args):
    try:
        d = _qt([args.code])
        v = d.get(args.code)
    except Exception as ex:  # noqa: BLE001
        return "基本面接口失败: %s" % ex
    if not v:
        return "%s: —" % args.code
    # 腾讯字段：3=现价 4=昨收 38=PE(静) 39=PB 44=净利润(亿) 45=营收(亿) 46=总市值(亿)
    def g(i):
        try:
            return v[i]
        except Exception:
            return "—"
    return ("%s %s\n  PE静=%s  PB=%s  净利润=%s亿  营收=%s亿  总市值=%s亿"
            % (args.code, v[1], g(38), g(39), g(44), g(45), g(46)))


def cmd_screen(args):
    sys.path.insert(0, ROOT)
    from t import t_range as tr 
    st = _store()
    hits = []
    for code, e in st.items():
        if code.startswith(("sh000", "sz399")):
            continue
        snaps = e.get("snaps") or []
        if len(snaps) < 22:
            continue
        r = tr.amp_regime(snaps, lookback=20)
        if args.grp and r["grp"] != args.grp:
            continue
        if args.zone and r["zone"] != args.zone:
            continue
        if args.min_a20 and (r["a20"] or 0) < args.min_a20:
            continue
        if args.max_a20 and (r["a20"] or 0) > args.max_a20:
            continue
        if args.rel and (r["rel"] or 0) < args.rel:
            continue
        hits.append((code, e.get("name", ""), r))
    hits = hits[:args.limit]
    if not hits:
        return "无匹配（条件过严？放宽 --min-a20 / --grp）"
    out = ["振幅体制筛选命中 %d 只（条件见命令行）:" % len(hits)]
    for code, name, r in hits:
        out.append("  %s %s | %s·%s | A20=%.2f%% rel=%.2f%s" % (
            code, name, r["grp"].split("(")[0], r["zone"], r["a20"], r["rel"],
            " ★低位扩张" if (r["grp"].startswith("扩张启动") and r["zone"] in ("低位", "中位")) else ""))
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("kline"); p.add_argument("code"); p.add_argument("--days", type=int, default=60)
    p = sub.add_parser("realtime"); p.add_argument("codes")
    p = sub.add_parser("fundamentals"); p.add_argument("code")
    p = sub.add_parser("screen")
    p.add_argument("--grp"); p.add_argument("--zone")
    p.add_argument("--min-a20", type=float, default=0.0)
    p.add_argument("--max-a20", type=float, default=99.0)
    p.add_argument("--rel", type=float, default=0.0)
    p.add_argument("--limit", type=int, default=20)
    args = ap.parse_args()
    fn = {"kline": cmd_kline, "realtime": cmd_realtime,
          "fundamentals": cmd_fundamentals, "screen": cmd_screen}[args.cmd]
    print(fn(args))


if __name__ == "__main__":
    main()
