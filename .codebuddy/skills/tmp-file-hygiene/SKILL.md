---
name: tmp-file-hygiene
description: 一次性/探针脚本的收尾处置策略 + 全仓命名铁律（2026-12-03 起：临时脚本统一放仓库根 tmp/、测试输出放 output/，禁止新增任何以 _ 开头的文件/文件夹/变量/函数/类/字段/参数，新增数据文件一律 .json 禁止新建 .jsonl）。任务做完先判定“转正 or 删除”，需要转正的移到 smalltools/<功能>/ 并登记，一次性脚本由 AI 自行判断并直接删除，禁止等待用户审批。当用户说“清理临时文件”“一次性文件怎么处理”“tmp 要不要留”“帮我删探针脚本”“新脚本放哪”等时使用。
---

# 一次性/探针脚本收尾策略

## 规则（2026-09-06 制定，2026-09-11 修订，2026-12-03 改口径）

1. **位置即声明（2026-12-03 起）**：只跑一次、任务性、验证性的脚本一律放**仓库根 `tmp/`**
   （`E:\Android\StockAnalysis\tmp\`），**禁止**再放 `smalltools/` 下（`smalltools/tmp/` 已删除）。
   测试输出 / 跑批日志 / 图表同理放仓库根 `output/`（图表落 `output/diagrams/`），不要写进 `smalltools/`。
2. **命名铁律（2026-12-03 用户要求，2026-12-19 强化，2026-12-24 扩展到代码标识符）**：
   **禁止新增任何以 `_` 开头的名字——文件、文件夹、变量、函数、类、字段、参数、JSON key 全部适用**。
   - 文件与文件夹：`_root_cleanup_20261219/` 这类目录名、`_wbo_short.py` 这类脚本名同样违规；
     临时脚本用 `probe_xxx.py` / `try_xxx.py` / `check_xxx.py`，禁止 `_tmp_` / `_probe_` / `_xxx` 前缀。
   - 代码标识符：新增/修改的变量、函数、方法、类、参数、成员字段一律不用 `_` 开头（如用 `no_win`、`calc_amp()`、`load_store()`，
     不用 `_NOWIN`、`_calc_amp()`、`_load_store()`）；**即使历史文件本身带 `_` 前缀，本次新增的符号也不许再带**。
   - 历史遗留的 `smalltools/records/`、`data/stats_archive/`、`data/_kline_*.json` 及旧代码里的 `_xxx` 符号是既有资产，
     **保留兼容、不主动全仓改名**（跨文件大改名按 `refactor-compile-driven` 分步执行，仅用户明确要求时才做）。
   - ⚠ **违例教训（2026-12-19）**：本 AI 清理根目录时新建了 `tmp/_root_cleanup_20261219/` 暂存文件夹，
     被用户当场指出违反铁律并改名为 `tmp/root_cleanup_20261219/`。**任何新建目录（含暂存/归档/备份）一律不带下划线前缀**。
   - ⚠ **违例教训（2026-12-24）**：用户再次明确「禁止生产带下划线开头的文件/文件夹/变量/函数等等」，
     写任何新代码前先自查本次新增符号与文件名是否以 `_` 开头，再落盘。
2b. **禁止新建 `.jsonl` 文件（2026-12-19 用户要求）**：**新增数据文件一律用 `.json`**（含台账、复盘、表格化数据，
   表格式用 `{"columns":[...],"rows":[...]}`），**禁止再创建 `.jsonl` 后缀的新文件**。
   - 既有 `.jsonl`（`pick_signals.jsonl`、`pick_history_ledger.jsonl`、`radar_top10_hist.jsonl`、`lhb_history.jsonl`
     等追加台账）**保留并继续正常运行**（守护照常追加），只是**不再新造 jsonl 类型的文件**。
   - 复盘报告/分析结果这类一次性产物：**写 `.json`，不写 `.md`、不写 `.jsonl`**（见 stats-knowledge-base 的机器可读副本要求）。
3. **任务收尾必审**：每轮改动结束前，遍历本次产生的临时脚本（`tmp/*.py` 及误放 smalltools 的），逐个判定：
   - **后续还要用（含要复用的采集能力）→ 转正**：去掉 `probe_`/`try_` 前缀，移入 `smalltools/<功能>/`，
     补完整 docstring，并在该目录 `README.md` 登记（旧例：`dbschema 探针 → tools/data/inspect_market_db.py`）。
   - **一次性 / 已被正式代码取代 → 直接删除，不用问用户**。
4. **删除自行决定，不得等待审批（2026-09-11 用户明确授权）**：
   删除临时文件是**收尾动作的默认一部分**，AI 必须自行判断并直接执行，**不要**先问用户“要不要删”、
   **不要**列清单等用户批准、**不要**把“等审批”当成收尾方式。
   - 优先用 `delete_file` 工具删除；被拒绝或超时就改用 `Remove-Item -Force -ErrorAction SilentlyContinue` 批量删。
   - 删除前只需自查一件事：该文件是否被正式代码 / skills / SCRIPTS.md 引用（`search_content` 一次即可）。
     无引用 → 删；有引用 → 说明它其实已在用，走“转正”路径而不是删。
   - 只有**确实删不掉**（权限/审批超时都失败）时，才在回复末尾附一条汇总 PowerShell 命令，
     并明确说明“删除未成功”，不要含糊带过。
5. 数据产物（json/db/图片）不是脚本，不在本策略内；但**由一次性脚本生成、且已被正式实现取代的中间产物**
   可随脚本一并清理。新产物写 `output/`，文件名同样**不要带下划线前缀**。

## 流程速查

```
改动收尾 → 列出本轮新增/遗留的临时脚本（tmp/*.py 及误放 smalltools 的）
        → 逐个 search_content 查引用
        → 无引用 → delete_file（失败则 Remove-Item）
        → 有复用价值 → 去掉 probe_/try_ 前缀，转正到 smalltools/<功能>/ 并登记该目录 README
        → 在总结里一句话交代“删了什么 / 转正了什么”
```

## 2026-09-11 清点记录

**已删除 10 件**（均经 `search_content` 自查无代码/skills 引用）：

```
smalltools/_tmp_probe_global.py   # 全球指数/商品/汇率接口探针 → 能力已被 _daily_intel.py 吸收
smalltools/_probe_chart.py        # 历史遗留探针
smalltools/_probe_db.py           # 历史遗留探针
smalltools/_probe_hs300.py        # 历史遗留探针
smalltools/_probe_log.py          # 历史遗留探针
smalltools/_probe_review.py       # 历史遗留探针
smalltools/_probe_run.py          # 历史遗留探针
smalltools/_probe_run2.py         # 历史遗留探针
smalltools/_probe_run3.py         # 历史遗留探针
smalltools/_probe_sel.py          # 历史遗留探针
```

**保留 1 件**：`smalltools/_probe_indices.py` —— 文件头已注明
`[参考归档] 探测脚本（2026-09-03 用户确认留档，勿删）`，属用户点名留档，不在清理范围。
**教训**：删除前除查引用外，还要看文件头是否有「留档/勿删」标注。

## 2026-09-06 清点记录

**转正 1 件**：`_holder_signals.py`（社保/国家队/北向股东信号采集，已登记 SCRIPTS.md）——
由同思路的探针验证（`_probe_holders.py`）直接升级为正式工具。

**转正先例回顾**：`_tmp_dbschema.py → inspect_market_db.py`、`_tmp_dbverify.py → verify_market_db.py`。

待删清单（均确认无代码/skills 引用、已被正式实现取代）：

```
smalltools/_tmp_dry_lowbuy.py        # 低吸干跑(仅验证用)
smalltools/_tmp_dry2.py              # 低吸通过量统计(仅验证用)
smalltools/_tmp_ekb.py               # _event_kb 冒烟
smalltools/_tmp_extend10y.py         # 已被 market_data.db 2008 全史取代
smalltools/_tmp_names.py             # 缓存池名称分桶浏览
smalltools/_tmp_news_probe.py        # 新闻接口探测
smalltools/_tmp_probe2008.py         # qfq/hfq 量一致验证
smalltools/_tmp_probe_daginter.py    # DAG 交叉命中探测
smalltools/_tmp_probe_etf.py         # fundmob/腾讯K线探测(已进正式代码)
smalltools/_tmp_probe_longfetch.py   # 长区间拉取验证
smalltools/_tmp_probe_lowdag.py      # 低吸+DAG 探测
smalltools/_tmp_probe_replay.py      # 回放探测
smalltools/_tmp_push_check.py        # 推送链路验证
smalltools/_tmp_resend904.py         # 9/4 重发(一次性动作)
smalltools/_tmp_verify_pos.py        # 60日位置口径验证
smalltools/_probe_board_rank.py _probe_east.py _probe_east2.py _probe_fflow.py
smalltools/_probe_indices.py _probe_ranks.py _probe_tencent_board.py
smalltools/_probe_tencent_rank.py _probe_tmp.py _probe_boards_tmp.json
# 2026-09-06 本轮新增（数据源/拟合可行性验证，均被正式实现取代）
smalltools/_probe_holders.py _probe_nb.py _probe_ss_fields.py
smalltools/_probe_t5span.py _probe_fitcost.py _holder_progress.json
smalltools/_tmp_dsmsg.py          # 09-06 ds精选名单/微信消息(一次性, 已推送完成)
smalltools/_tmp_fitmulti.py       # 2008→今 多变体单扫拟合(一次性, 结果已落 _etf_top5_fit_resonance.json)
```

批量删除命令（在仓库根目录执行）：

```powershell
cd e:\Android\work\dev\StockAnalysis\smalltools
Remove-Item _tmp_*.py, _probe_*.py, _holder_progress.json, _probe_boards_tmp.json -Force -ErrorAction SilentlyContinue
```
