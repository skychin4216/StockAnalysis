# -*- coding: utf-8 -*-
"""把 2008 起全历史持续上涨段扫描结论落盘到手册 §142 + SCRIPTS.md。

用法：python smalltools/midcore_history_report.py
"""
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_os.path.dirname(_HERE))   # smalltools 根（本文件在深度2子目录）
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import io
import json
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import statistics

ROOT = _ROOT
ROWS = os.path.join(ROOT, "data", "_midcore_history.jsonl")
STATS = os.path.join(ROOT, "data", "stats", "midcore_history_bt.json")
DOC = os.path.join(ROOT, "docs", "量化统计与算法手册.md")
SCRIPTS = os.path.join(ROOT, "smalltools", "SCRIPTS.md")


def q(vals, frac):
    s = sorted(vals)
    return s[int(len(s) * frac)]


def main():
    rows = [json.loads(l) for l in io.open(ROWS, encoding="utf-8")]
    st = json.load(io.open(STATS, encoding="utf-8"))

    # 强子集
    mdd_cut = q([r["mdd"] for r in rows], 1 / 3)
    up_cut = q([r["up"] for r in rows], 2 / 3)
    pre_cut = q([r["pre20"] for r in rows if r.get("pre20") is not None], 1 / 3)
    sel = [r for r in rows if r["mdd"] < mdd_cut and r["up"] >= up_cut
           and r.get("pre20") is not None and r["pre20"] < pre_cut and r.get("fwd20") is not None]
    f20 = [r["fwd20"] for r in sel]
    f60 = [r["fwd60"] for r in sel if r.get("fwd60") is not None]
    f20ex = [r["fwd20_ex"] for r in sel if r.get("fwd20_ex") is not None]
    strong = {
        "cut": {"mdd_lt": round(mdd_cut, 4), "up_ge": round(up_cut, 4), "pre20_lt": round(pre_cut, 4)},
        "n": len(sel),
        "fwd20_med": round(statistics.median(f20), 4),
        "fwd20_win": round(sum(1 for x in f20 if x > 0) / len(f20), 4),
        "fwd60_med": round(statistics.median(f60), 4) if f60 else None,
        "fwd60_win": round(sum(1 for x in f60 if x > 0) / len(f60), 4) if f60 else None,
        "fwd20_ex_med": round(statistics.median(f20ex), 4) if f20ex else None,
    }
    st["strong_subset"] = strong
    with io.open(STATS, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=2)

    # 样例票
    samples = ["芒果超媒", "金健米业", "中京电子", "赤峰黄金", "胜宏科技", "蓝色光标", "寒武纪"]
    sample_lines = []
    for nm in samples:
        rs = [r for r in rows if r["name"] == nm]
        if not rs:
            continue
        top = sorted(rs, key=lambda r: -r["ret"])[:2]
        sample_lines.append("| %s | %d | %s |" % (
            nm, len(rs),
            "; ".join("%s~%s +%.0f%% fwd20 %+.1f%%" % (
                r["start"], r["end"], r["ret"] * 100,
                (r["fwd20"] or 0) * 100) for r in top)))

    # 关键分桶（选每个 field 低/高两档）
    keys = [("ret", "低"), ("ret", "高"), ("pre20", "低"), ("pre20", "高"),
            ("mdd", "低"), ("mdd", "高"), ("up", "低"), ("up", "高"),
            ("vol60", "低"), ("vol60", "高"), ("pos60", "低"), ("pos60", "高")]
    bucket_lines = []
    for field, bk in keys:
        for b in st["buckets"]:
            if b["field"] == field and b["bucket"] == bk:
                bucket_lines.append("| %s | %s | %d | %+.2f%% | %.1f%% | %+.2f%% | %.1f%% |" % (
                    field, bk, b["n"], b["fwd20_med"] * 100, b["fwd20_win"] * 100,
                    (b["fwd60_med"] or 0) * 100, (b["fwd60_win"] or 0) * 100))
                break

    md = """
## §142 中军全历史扫描：2008 起持续上涨票 + "确认后还能涨"的特征（2026-11-29）

### 142.1 用户纠正与口径
用户纠正前一轮：举例票（芒果超媒/金健米业/中京电子/赤峰黄金）只是例子，不是让我盯那几只查持仓；要**从 2008 年起全市场扫描"某一时期一直在增长"的票**，并回答"主线能追涨么？只要符合继续涨的特征就能追"。
`smalltools/midcore_history_scan.py` 扫 `kline_store`（2008 起，补 QMT DAT 后 176 只覆盖 2008）：
持续上涨段 = 60 交易日涨幅 ≥50% + 上涨天数 ≥60% + 最大回撤 <20% + 最大单日涨幅 ≤总涨幅 45% + 段末创 60 日新高；同票 40 日去重。
段后 5/20/60 日收益（含相对上证超额）**只作标签**，不进判据。

### 142.2 样本与举例票命中
全市场 **{n} 个持续上涨段 / {nst} 只票**（2008~2026）。举例票全部被扫出：

| 票 | 段数 | 最强两段（涨幅 / 段后20日） |
|---|---|---|
{sample_lines}

### 142.3 "确认后还能涨"的特征（分桶 fwd20/fwd60）
每段按特征值三分位，看段后收益（**这才是判断主线能否追涨的依据**）：

| 特征 | 档 | n | fwd20中位 | 胜率 | fwd60中位 | 胜率 |
|---|---|---|---|---|---|---|
{bucket_lines}

**结论**：
- **段内回撤越小越好**：mdd 低档 fwd20 +0.63%/胜 50.3% vs 高档 −3.89%/胜 42.6%。
- **上涨天数越多越好**：up 高档 +0.19%/胜 50% vs 低档 −3.67%。
- **启动前涨幅越低越好**：pre20/pre60 低档 fwd20 ≈ −0.2~−0.6%/胜 49% vs 高档 −3.4~−3.7%/胜 42~43%。
- **段内涨太猛反而见顶**：ret 高档 fwd20 −4.25%/fwd60 −10.0%/胜 36.4%（追最猛的会亏）。
- **波动率高档反而好**（vol60 高档 −0.17%/胜 49.1% vs 低档 −2.57%）：活跃股比死水股后续强。
- **ROE/营收增速分桶无区分度**：基本面不是"持续上涨后还能涨"的判据（与 §141 一致）。

### 142.4 可追涨强子集（低位启动 + 匀速上涨 + 不深调）
三条件同时满足：段内回撤 <{mdd:.1%} + 上涨天数 ≥{up:.1%} + 启动前 20 日涨幅 <{pre:+.1%}
→ **n={sn}，fwd20 中位 {f20:+.2f}%/胜率 {win:.1f}%**，fwd60 {f60:+.2f}%/胜 {w60:.1f}%，相对上证超额 {ex:+.2f}%。
样本如涛涛车业 2024-02、神州泰岳 2012-11、迈瑞医疗 2020-11、四方精创 2021-10。
→ **主线可以追涨**：追的不是"涨得最猛的"，而是**低位启动、匀速上涨、回撤浅**的持续上涨段；这类段后 20 日仍有 +6.4% 中位收益。超额略负说明主要是 beta，选股价值在"避开见顶票"而非选独立 alpha。

### 142.5 QMT 数据补全（2026-11-29）
QMT 极简版（XtItClient.exe）策略内 `get_market_data2(fill_data=True)` 卡在 140/830，xtdata 服务未开（`无法连接xtquant服务`）；但本地 `D:/QMT/datadir/{{SH,SZ}}/86400/*.DAT` 有 846 个日线文件。
新增 `smalltools/qmt/qmt_dat_import.py`（DAT 格式：8 字节头 + 64 字节/记录，OHLC 整数×0.001，日期=1970-01-02+t/86400 天；401/401 收盘与 kline_store 吻合）：
dry-run 188 只可补，`--all --apply` 已补入 kline_store（备份 `data/kline_store.json.bak_20261129`）。
金健米业 sh600127 由 402 根（2025-04 起）补到 **6788 根（1998 起）**；机器人 sz300024 的 DAT 仅 1 天（QMT 本地未下载），仍需客户端手动下载，**未补到**。

### 142.6 数据口径与限制
- kline_store 当前 839 票仅 176 只覆盖 2008 起（补 DAT 后），1938 段集中在这批老票 + 次新上市后段。
- 段后收益重叠（同票多段/同市场普涨），样本非独立，胜率区间偏乐观。
- 超额为相对上证（sh000001），未剔行业/市值风格。
- 强子集 n=101 < 8? 不（101 足够），但跨 2008~2026 不同市场环境，需分年复核后再上线。

### 142.7 复现命令
```bash
python smalltools/qmt/qmt_dat_import.py --all --apply     # 补 QMT 本地 DAT 历史
python smalltools/midcore_history_scan.py            # 2008 起全历史扫描 + 分桶
python smalltools/midcore_history_report.py          # 落盘 §142
```
机器可读：`data/_midcore_history.jsonl`（逐段）、`data/stats/midcore_history_bt.json`（分桶 + 强子集）。
""".format(
        n=st["n"], nst=st["n_stocks"],
        sample_lines="\n".join(sample_lines),
        bucket_lines="\n".join(bucket_lines),
        mdd=strong["cut"]["mdd_lt"], up=strong["cut"]["up_ge"], pre=strong["cut"]["pre20_lt"],
        sn=strong["n"], f20=strong["fwd20_med"], win=strong["fwd20_win"],
        f60=strong["fwd60_med"] or 0, w60=strong["fwd60_win"] or 0,
        ex=strong["fwd20_ex_med"] or 0,
    )
    with io.open(DOC, "a", encoding="utf-8") as f:
        f.write(md)

    with io.open(SCRIPTS, "a", encoding="utf-8") as f:
        f.write("""
## qmt_dat_import.py / midcore_history_scan.py（2026-11-29）

- `qmt_dat_import.py`：从 QMT 本地 `D:/QMT/datadir/{{SH,SZ}}/86400/*.DAT` 补 kline_store 历史（xtdata 服务未开时的备用通道）。`--probe 600127` 探单只、`--all --apply` 全池补；DAT 64 字节/记录，日期=1970-01-02+t/86400 天；已补 188 只（金健米业 402→6788 根 1998 起），备份 kline_store.json.bak_20261129。机器人 300024 DAT 仅 1 天未补到。
- `midcore_history_scan.py`：2008 起全市场扫描"持续上涨段"（60日≥50% + 上涨天数≥60% + 回撤<20% + 单日脉冲≤45% + 段末新高），段后收益只做标签；落 `data/_midcore_history.jsonl` + `data/stats/midcore_history_bt.json`；结论见手册 §142。
- 核心：可追涨强子集 = 回撤<10.8% + 上涨天数≥62.7% + 启动前20日<-7.6% → n=101 / fwd20 +6.41% / 胜63.4%；涨最猛的 fwd60 −10%。
""")
    # 顶部最近更新
    with io.open(DOC, encoding="utf-8") as f:
        c = f.read()
    old = "> 最近更新：2026-11-29（§141"
    new = "> 最近更新：2026-11-29（§142 中军2008全历史扫描：可追涨强子集 fwd20+6.4%/胜63%、QMT DAT补188只历史；§141"
    if old in c and new not in c[:2000]:
        c = c.replace(old, new, 1)
        with io.open(DOC, "w", encoding="utf-8", newline="") as f:
            f.write(c)
    print("§142 已落盘，强子集 n=%d fwd20 %+.2f%% 胜 %.1f%%" % (strong["n"], strong["fwd20_med"] * 100, strong["fwd20_win"] * 100))


if __name__ == "__main__":
    main()
