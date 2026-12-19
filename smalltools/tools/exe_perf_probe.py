# -*- coding: utf-8 -*-
"""exe 页面切换性能自动巡检：真实 exe + 进程内调试通道 goto/click 逐页计时。"""
import json, os, socket, subprocess, sys, time
from pywinauto import Desktop

ROOT = r"E:/Android/StockAnalysis"
EXE = os.path.join(ROOT, "AutoQuant", "dist", "AutoQuant-GUI.exe")
OUT = os.path.join(ROOT, "output", "exe_perf_report.json")
PORT = 17893

PAGES = [
    "工作台", "选股", "统计", "统计与信号", "正确率基线", "低位大阳线", "中线选股回测",
    "策略信号效率", "QMT持仓统计", "统计档案", "复盘", "回测与拟合", "工作台回测",
    "行情", "AI", "策略库", "策略", "经验笔记",
    "股池", "备选池", "雷达", "雷达top10", "抄底", "ETF", "高息", "因子", "扫描", "指标",
    "龙头", "板块", "持仓", "账户", "做T", "解套", "通知",
    "自动交易", "交易与运维", "QMT", "命令表", "我的", "设置", "Pipeline", "热点新闻",
]
SEGS = ["📦 持仓", "📋 委托", "✅ 成交", "🧾 回执", "📈 巡诊", "🔎 持仓归因", "📊 策略效果"]


def wait_win(timeout=240):
    t0 = time.time()
    while time.time() - t0 < timeout:
        for w in Desktop(backend="uia").windows():
            try:
                if "智能量化交易系统" in w.window_text():
                    return w
            except Exception:
                pass
        time.sleep(2)
    return None


def dbg(cmd, timeout=90):
    s = socket.create_connection(("127.0.0.1", PORT), timeout=5)
    s.sendall(cmd.encode("utf-8"))
    s.settimeout(timeout)
    d = b""
    while True:
        try:
            c = s.recv(65536)
        except socket.timeout:
            break
        if not c:
            break
        d += c
    s.close()
    try:
        return json.loads(d.decode("utf-8", "replace"))
    except Exception:
        return {"raw": d.decode("utf-8", "replace")[:200]}


def main():
    env = os.environ.copy(); env["AQ_NO_AUTO_REFRESH"] = "1"; env["AQ_DEBUG_PORT"] = str(PORT)
    p = subprocess.Popen([EXE], env=env, cwd=os.path.dirname(EXE))
    if wait_win() is None:
        print("no window"); return 2
    time.sleep(8)
    result = {"pages": [], "segments": [], "slow": []}
    # 预热：工作台/QMT 首轮构造不算冷启动
    for kw in ("工作台", "QMT", "策略效果"):
        dbg("goto " + kw if kw != "策略效果" else "goto QMT")
        time.sleep(0.3)
    for rnd in (1, 2):
        for kw in PAGES:
            r = dbg("goto " + kw)
            ms = float(r.get("ms") or 0)
            row = {"round": rnd, "keyword": kw, "ms": ms, "ok": r.get("ok"), "top": r.get("top")}
            result["pages"].append(row)
            if rnd == 2 and (ms >= 300 or not r.get("ok")):
                result["slow"].append(row)
    # QMT 页分段 click（需新调试通道，旧 exe 会返回 unknown）
    dbg("goto QMT"); time.sleep(1)
    for kw in SEGS:
        r = dbg("click " + kw)
        row = {"keyword": kw, "ms": float(r.get("ms") or 0), "ok": r.get("ok"),
               "text": r.get("text"), "err": r.get("err") or r.get("raw")}
        result["segments"].append(row)
        if (r.get("ok") and row["ms"] >= 300) or (not r.get("ok") and r.get("err") == "unknown"):
            result["slow"].append(row)
    json.dump(result, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    rows = sorted([r for r in result["pages"] if r["round"] == 2], key=lambda x: -x["ms"])[:12]
    print("=== 页面切换 Top12 (ms) ===")
    for r in rows:
        print("  %-12s %8.1f  ok=%s top=%s" % (r["keyword"], r["ms"], r.get("ok"), r.get("top")))
    print("=== QMT 分段切换 ===")
    for r in result["segments"]:
        print("  %-12s %8.1f  ok=%s %s" % (r["keyword"], r["ms"], r.get("ok"), r.get("err") or ""))
    print("report ->", OUT)
    try:
        p.terminate(); time.sleep(1.5)
        if p.poll() is None: p.kill()
    except Exception: pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
