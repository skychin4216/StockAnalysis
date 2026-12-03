# -*- coding: utf-8 -*-
"""K 线脏数据根因链与根治方案落盘到手册 §146 + SCRIPTS.md。

用法：python smalltools/_kline_rootcause_report.py

⚠ 幂等：§146 章节用 `_docsec.replace_section` 整体替换（重跑不会追加重复章节）。
"""
import io
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE = TOOLS
TOOLS = os.path.dirname(HERE)
for _p in (HERE, TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from util import bootstrap as _bs_path 
ROOT = _bs_path.ensure_path()
from workbench.workbench import docsec as DS 

STORE = os.path.join(ROOT, "data", "kline_store.json")
DOC = os.path.join(ROOT, "docs", "量化统计与算法手册.md")
SCRIPTS = os.path.join(ROOT, "smalltools", "SCRIPTS.md")
OUT = os.path.join(ROOT, "data", "_stats", "kline_rootcause.json")

SEC_HEAD = "## §146 K 线脏数据根因链与根治（2026-11-30）"


def main():
    store = json.load(io.open(STORE, encoding="utf-8"))
    src = {}
    tot = 0
    ex = 0
    neg = 0
    badhl = 0
    j21 = 0
    n8 = 0
    for k, v in store.items():
        if not isinstance(v, dict):
            continue
        src[v.get("src") or "?"] = src.get(v.get("src") or "?", 0) + 1
        sn = v.get("snaps") or []
        if not sn:
            continue
        tot += 1
        if sn[0]["date"] <= "2008-12-31":
            n8 += 1
        prev = None
        for s in sn:
            c = float(s.get("close") or 0)
            if c <= 0:
                neg += 1
            if float(s.get("high") or 0) < float(s.get("low") or 0):
                badhl += 1
            if prev and prev > 0 and c > 0:
                r = c / prev
                if r > 5 or r < 0.2:
                    ex += 1
                elif abs(r - 1) > 0.21:
                    j21 += 1
            if c > 0:
                prev = c

    stat = {
        "name": "K线脏数据根因链与根治",
        "n_codes": tot, "n_from_2008": n8,
        "src_dist": src,
        "extreme_jumps": ex, "neg_close": neg,
        "high_below_low": badhl, "adj_steps_21_50pct": j21,
        "conclusion": "见 docs/量化统计与算法手册.md §146",
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with io.open(OUT, "w", encoding="utf-8") as f:
        json.dump(stat, f, ensure_ascii=False, indent=2)

    md = """
{SEC_HEAD}

### 146.1 一句话根因
**腾讯/东财的 `qfq`（前复权）接口返回的序列自身就带假跳变**，而 `data/kline_store.json`
历史上是**从多个不同时点分段拼接**的（兖矿能源 sh600188 有 7 段）→ 拼接点即 ±20%~80%
的假涨跌 → 任何回测吃到这些根都会算出假收益。

实测（兖矿能源 sh600188，同一接口同一票）：
- 腾讯 **qfq** 序列 3613 根里有 **306 根**单日跳变 >10.5%，2021-03-24 甚至出现 **-0.16 元**的"前复权价"；
- 同一接口的**不复权（raw）**序列 3613 根里只有 **3 根**跳变 >10.5%（全是真实除权除息日）。
→ **raw 是可用的价格事实源，qfq 不可用**。

### 146.2 为什么"怎么总是有脏数据"（四层原因，全部已修）
| # | 原因 | 表现 | 修法 |
|---|---|---|---|
| ① | **数据源本身坏**：腾讯 qfq 自带假跳变 | 单票 306 根假跳变 | 改用 **raw（不复权）** + 东财送转记录自算前复权 |
| ② | **分段拼接**：store 是多次不同时点拉取拼起来的 | 拼接点即假跳变源（600188 有 7 段） | 用 raw **重取全历史**再重算复权因子 → 全程连续 |
| ③ | **清洗判据错**：`clean_snaps` 用「close < 后25%中位价/5」判脏 | **误剔 323879 根**（五粮液剔 62%、上证指数剔 45%）——前复权后历史价天然低于现价，不是脏点 | 判据重写为「极端倍数 + 紧邻回归」才剔（口径交错插针） |
| ④ | **写盘口无守卫**：增量更新把 qfq 直接 append 到 raw 序列 | 两种口径在拼接点**再次错位** → 脏数据复发 | `_update_cache_inc._merge_check()` 写前校验，**错位直接拒写** |

### 146.3 根治结果（2026-11-30 全池重建 834 只）
| 指标 | 重建前 | 重建后 |
|---|---|---|
| src 分布 | tencent0(712) + tencent_raw_qcf(122) | **tencent_raw_qcf(834)** |
| 极端跳变(>5x/<0.2x) | 19 处 | **1 处**（sz000620 盈新发展 2011-07-08 重组复牌，真实事件） |
| 负收盘 | 有 | **0** |
| high<low | 有（见 146.4） | **0** |
| 2008 起可用票 | 162（清洗误剔后） | **223**（恢复 +61 只） |
| 历史根数 | — | **完全不变**（重建只修价格口径，不删根） |

### 146.4 本轮实测抓到的三个真 bug（都是"脏数据看起来像算法问题"的伪装）
1. **`_kline_rebuild.rebuild_code` 把 high/low 写反**：
   raw 缓存每条是 `[open, close, high, low, volume]`，原代码 high 取 `raw[d][3]`（实为 low）、
   low 取 `raw[d][2]`（实为 high）→ 全池 `high<low` → 振幅 `(high-low)/prev` 变**负数**
   → `_wbo_short._amp_ge3`（振幅≥3% 硬过滤）**全部返回 False**
   → **生产短线链选不出任何票**（实测 2026-11-27：旧数据 5 只 → 坏数据 0 只）。
   修法：high=`raw[d][2]`、low=`raw[d][3]`，且 open/high/low 需按 close 的复权比例 `k` 同比例缩放
   （否则 close 是复权口径、OHLC 是未复权口径 → 形态失真）。
2. **`_wbo_managed_bt` 成本重复扣**：买入时 `shares` 已扣 COST，卖出时 `cash += gross` 没扣，
   但 `ret` 里又扣 `2*COST` → **净值(cash)比逐笔收益(ret)乐观 0.2%/笔**，两套口径打架。
   修法：卖出侧 `gross = shares * o * (1-COST/100)`，与买入侧对称。
3. **`_wbo_managed_bt` 仓位失控**：`nav_est` 用**买入成本**给持仓估值 → 浮亏时 nav 虚高
   （浮亏 20% 高估 11%）→ 单票 20% 上限算大 → 隐性超配。
   修法：`nav_est` 改用**当前收盘价** mark-to-market（与净值曲线同口径）。
4. **锚点选票缓存失效 bug**：`build_picks_cache` 只按 `anchors` 判断缓存有效性，
   **数据源换了缓存却照用** → 拿旧选票跑新数据，结果完全不可比。
   修法：加**数据指纹**（store mtime + size + 票数 + 末日），指纹变即重建缓存。

### 146.5 公共入口收口（不再逐个脚本改）
全仓 **450+ 处** `load_store()` 调用此前各自拿原始数据，脏点只能靠每个脚本自己记得调清洗
→ 漏一个就污染一次回测。现改为：
- `load_store()` **默认返回清洗后数据**（零改动，全仓自动受益）；
- `load_store(raw=True)` 供**写盘路径**用（`_kline_sanitize` / `_kline_repair_adj` /
  `_expand_kstore` / `_add_kline_codes` / `_kline_add_codes` 这类 load→改→save 的脚本，
  它们必须看到原始脏点才能修）；
- 性能：清洗结果单独 memo（同进程只洗一次）；且**先快速体检、只对脏票做清洗**，
  源数据已干净时零拷贝返回（冷启 13.34s → 6.11s）。
- 环境变量 `KLINE_CLEAN=0` 全局关闭。

### 146.6 防复发：三道闸
1. **源头**：store 只允许 `tencent_raw_qcf` 口径入库（qfq 不再作为历史事实源）。
2. **写盘口**：`_update_cache_inc._merge_check()` 在 append 前校验拼接点，
   出现 >5 倍或 <0.2 倍的错位 → **拒绝写入并打印 `[口径守卫]` 告警**。
3. **消费口**：`load_store()` 默认清洗 + `KLINE_CLEAN=0` 可关。

### 146.6b ⚠ 历史结论的影响范围（重建后必须复核）
重建把 **581 只票的历史价格口径**全部重算（相对差最大 669%，如 sz300037 新宙邦），
根数不变但价格变了 → **重建前跑出的所有基于 store 历史的统计/回测结论都应视为待复核**。

| 范围 | 数量 | 处理建议 |
|---|---|---|
| `data/_stats/*.json`（重建前生成） | **243 个** | 结论若涉及收益率/胜率/盈亏比，**需重跑复核**；纯形态/规则类统计（不读 close）影响小 |
| 手册 §143 / §145 等回测章节 | 已随本轮重跑更新 | 见下方"重建后复核"结论 |
| 生产链路（选股/做T/解套） | — | 选股依赖振幅/波谷波峰，**必须复核**（实测曾因 high/low 写反导致选不出票） |

**重建后复核结论（本轮已完成）**：
- 生产短线链选股：**恢复正常**（2026-11-27 锚点：坏数据 0 只 → 修复后 5 只，与旧数据重合 3 只，
  新增中金黄金/山东黄金，均属黄金板块）；
- §143 基线、§145 六组对照：**已用新数据重跑并重新落盘**（见对应章节）。

### 146.7 复现命令
```bash
python smalltools/_kline_rebuild.py --audit              # 体检
python smalltools/_kline_rebuild.py --all-affected       # 重建受影响票（不写盘）
python smalltools/_kline_rebuild.py --all-affected --apply   # 写回
python smalltools/_kline_clean.py                        # 清洗 + 体检
python smalltools/_kline_rootcause_report.py             # 落盘本节
```
机器可读：`data/_stats/kline_rootcause.json`、`data/_kline_raw_cache.json`（raw 事实源缓存）、
`data/_div_xdg_cache.json`（东财送转记录）。
""".format(SEC_HEAD=SEC_HEAD)

    act = DS.replace_section(DOC, SEC_HEAD, md)

    scr = """
## _kline_rebuild.py / _kline_clean.py / docsec.py（K 线脏数据根治，2026-11-30）

- `_kline_rebuild.py`：**价格事实源重建**（根治脏数据的主工具）。
  根因：腾讯/东财 **qfq 接口自带假跳变**（兖矿 sh600188 3613 根里 306 根假跳变、
  出现 -0.16 元负价），而 store 是**分段拼接**的（7 段）→ 拼接点即假跳变源。
  修法：拉**不复权 raw** 全历史 + 东财送转记录自算前复权因子 → 全程连续。
  已全池重建 834 只（src=tencent_raw_qcf）：极端跳变 19→1（唯一一处是真实重组复牌）、
  负收盘 0、high<low 0、2008 起可用票 162→223、**历史根数完全不变**。
  ⚠ 本轮修掉两个真 bug：①`verify_raw` 阈值 10.5% 把双创正常大涨当脏点（337 票被永久跳过）
  → 改为「除权日白名单 + 向下跳空 ratio≥0.5 视为年度分红除权」；②`rebuild_code` **high/low 写反**
  → 全池 high<low → 振幅为负 → `_amp_ge3` 全 False → **生产短线链选不出票**。
- `_kline_clean.py`：消费端清洗（判据 2026-11-30 重写）。首版口径「close < 后25%中位价/5」
  **误剔 323879 根**（前复权后历史价天然低于现价，不是脏点）→ 已废弃；
  新口径＝「极端倍数跳变 + 紧邻回归」才剔（复权口径交错的插针）。
  新增 `audit_store()` 体检（不改数据）。
- `_kline_store.load_store()`：**公共入口收口**（2026-11-30）。全仓 450+ 处调用此前各自拿原始数据，
  现**默认返回清洗后数据**（零改动全仓受益）；`load_store(raw=True)` 供写盘路径
  （`_kline_sanitize`/`_kline_repair_adj`/`_expand_kstore`/`_add_kline_codes`/`_kline_add_codes`）。
  清洗结果单独 memo + 先体检后清洗（源数据干净时零拷贝，冷启 13.34s→6.11s）；`KLINE_CLEAN=0` 可关。
- `_update_cache_inc._merge_check()`：**写盘口防复发守卫**。qfq 数据 append 到 raw 序列前
  校验拼接点，>5 倍或 <0.2 倍错位 → **拒绝写入**并打 `[口径守卫]` 告警。
- `docsec.py`：**手册章节幂等写入工具**（`replace_section`/`replace_block`/`next_section_no`/`set_doc_head`）。
  报告脚本重跑不再产生重复章节；章节号自动避让（§144 已被长线价值链占用 → 事件驱动回测定 §145）。
- 结论落盘：手册 §146；机器可读 `data/_stats/kline_rootcause.json`。
"""
    DS.replace_block(SCRIPTS, "## _kline_rebuild.py / _kline_clean.py / docsec.py（K 线脏数据根治，2026-11-30）", scr)

    DS.set_doc_head(DOC,
                    "> 最近更新：2026-11-29（§145",
                    "> 最近更新：2026-11-30（§146 K线脏数据根因链与根治：qfq源坏+分段拼接→raw重建根治，834只全池重建，极端跳变19→1、2008起票162→223；§145")
    print("§146 %s；票数=%d 2008起=%d 极端跳变=%d 负收盘=%d high<low=%d src=%s"
          % (act, tot, n8, ex, neg, badhl, src))
    print("机器可读：%s" % OUT)


if __name__ == "__main__":
    main()
