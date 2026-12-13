# 待办交接 · 2026-12-04（新会话从这里接手）

> 用途：上一个会话上下文（token 窗口）用完，把**已完成 / 待完成 / 卡点 / 验证命令**固化在这里。
> 新开一个会话，第一句说「按 `docs/architecture/todo_20261204_handoff.md` 继续」，即可无缝接上。
> 当前分支：`dev` = `main` = `alpha/dev` = `alpha/main`；**A~F 全部完成**。

---

## 0. 一分钟上下文

- 仓库：`E:\Android\StockAnalysis`（PC 算法 `smalltools/` + APK `app/` + exe `AutoQuant/`）
- 数据单一事实源：仓库根 `data/`（2026-12-03 已把 `smalltools/data` 合并进来并删除）
- 目录规范：生产脚本 `smalltools/<功能>/`；临时脚本仓库根 `tmp/`；输出 `output/`；
  **新增文件/文件夹不得以 `_` 开头**；`data/` 只放生产数据
- 远端：`alpha` = `https://github.com/skychin4216/AlphaQuantSystem.git`
- 推送前必看：`smalltools/util/secrets_util.py` 是 **git-crypt 加密文件**，永远显示 M，
  切分支/合并前先 `git add` 它再操作（详见 §7）

---

## 1. 已完成（不要重做）

| 项 | 交付物 | 状态 |
|---|---|---|
| v2.5 龙头 AGE | `smalltools/leader/leader_age.py`、`leader_age_bt.py`、APK `strategy/dragon/LeaderAgeAlgo.kt` | ✅ 编译通过 |
| AGE 真实回测 | `data/stats/leader_age_bt.json`（13226 严格样本） | ✅ 见 §3 结论 |
| 每目录 README + 总 README/ARCHITECTURE | `smalltools/README.md`、`ARCHITECTURE.md`、84 个目录 README | ✅ |
| 裸导入全量包限定 | 66 文件 92 处 + 329 个文件级联路径 bug（`TOOLS=dirname(HERE)`） | ✅ |
| data 目录治理 | `smalltools/data` 合并、`stats_archive→stats`、`_inbox→inbox`、`_outbox→outbox`、`_qmt_bridge→qmt_bridge` | ✅ 283 处引用 |
| 日志落 tmp | DAG 日志 `data/_logs → tmp/logs`（`phase_registry.LOG_ROOT`） | ✅ |
| 宏观哨兵加金/币 | `news/macro_sentinel.py` ⑤COMEX 金 ⑥BTC，阈值 ±2.5%/±5% | ✅ 实测触发 |
| 板块成分下发 | `push/push_bundle.py` 写 `board_members`（474 板块 / 164KB；push_latest 298KB） | ✅ PC 侧 |
| 周度选股回测 | `pick/week_pick_bt.py` + `data/stats/week_pick_bt.json` | ✅ |
| GUI/CLI 冒烟工具 | `tools/gui_tab_smoke.py`（75 页 / `--all`）、`tools/cli_smoke.py`（18 入口） | ✅ |
| 大文件清史 | `_daemon_ops.jsonl`(210MB)、`qmt_kline_store.json`(90MB) 已从 103 个提交剔除 | ✅ 需 force 推送（已推） |

---

## 2. 待完成（按优先级，含精确落点）

### A. APK 读 `board_members`（用户最痛：龙头页/股池「正在取成分→限流」）—— ✅ 已完成 2026-12-04
PC 已经把成分下发到 `push_latest.json` 顶层 `board_members = {count, items:{板块名: [sh600000,...]}}`。

APK 侧要改 3 处：
1. `app/src/main/java/com/chin/stockanalysis/daemon/PushBundleIngest.kt`
   —— 仿 `consumeLongValueTable()` 加 `consumeBoardMembers(ctx, text)`：把 `board_members` 落
   `ctx.openFileOutput("board_members.json", MODE_PRIVATE)`；并在 `ingest()` 里调用。
2. 新建 `app/src/main/java/com/chin/stockanalysis/stock/data/sources/SectorMembersStore.kt`
   —— `object`，`load(ctx)` 读 filesDir 的 json，`members(name)` 返回代码列表（容错：去掉 Ⅲ/Ⅱ 后缀再匹配）。
3. `app/src/main/java/com/chin/stockanalysis/ui/SectorLeaderMapFragment.kt` 的 `loadDetail()`
   —— 网络取成分失败/超时后，用 `SectorMembersStore.members(板块名)` 出表，标题标注「📦 PC 缓存 asof」。

可选：`EastMoneySectorSource.fetchSectorComponents()` 返回空时也回退该 store（需注入 Context，或改成单例 holder）。

验证：`./gradlew.bat :app:compileDebugKotlin` + 断网进龙头页看是否仍有成分。

### B. 002177 等票「没有名称」—— ✅ 已完成（PC names 映射 + APK nameOf）
根因：`data/picks/candidate_universe.json` 只存代码，APK 本地无该票日线时名称为空（数据里名字都在，
如 002177=御银股份，见 `data/market_snapshot.json`）。
1. `smalltools/tools/data/gen_candidate_universe.py`：输出增加 `names: {code: 名称}`（从 `market_snapshot.json` 取）。
2. APK `strategy/data/CandidatePool.kt`：解析 `names`，暴露 `nameOf(code)`；列表渲染时用它兜底。

### C. 全量跑批器 —— ✅ 已完成（816 脚本：help_ok 396 / TIMEOUT 9 / no_cli 411）
新建 `smalltools/tools/verify/run_all_scripts.py`：
- 遍历 `smalltools/**/*.py`（812 个），对每个用 `subprocess.run([sys.executable, f, "--help"], timeout=8)`
- 记录 exit / 是否 argparse / 是否超时 / 首行，落 `data/stats/script_run_report.json`
- 结论分三类：`help_ok` / `runs_ok`(无 argparse 但正常退出) / `fail`
- **只删**「fail 且 grep 全仓零引用」的，删除前列清单给用户看

### D. `data/` 根 json 归类 —— ✅ 完成（cache 15 / picks 37 / stats 80，其余 353 留在 data/ 根）
保守三桶：`data/cache/`（`*cache*`）、`data/picks/`（`*_picks/_pool/_ambush*/candidate*`）、
`data/stats/`（`*_bt*`、统计结论）。做法：先 `git mv`，再全仓替换字面路径并 `compileall` 验证；
**每桶单独一次提交**，避免一次性炸掉所有读取方。

### E. GUI `--danger` —— ✅ 已完成（只记录；真点需 --danger-click + AQ_DRY=1）
`tools/gui_tab_smoke.py` 加 `--danger`：放开 DANGER_KW，但必须先设 `AQ_DRY=1`，
并在点击前把风险按钮文案记进 `data/stats/gui_verify.json` 的 `actions[].danger=true`。

### F. 五项功能 —— ✅ 全部处理
1. K线维护/云同步 进 exe UI：**已有**（`ops_tab.py` K线 5 钮 + 云同步 7 钮）
2. 事件库/新闻池/外部资料/新闻留档 进 UI：**已有**（5 个按钮）
3. 长线链牛/熊/震荡回测：**已完成**（`data/stats/long_cycle_pos_bt3state.json`）
4. 涨停后良性震荡：**已完成 A/B**（`first_limit/benign_shakeout_bt.py`）
5. vnpy 期货实盘监控 → 改为**只读监控**（`futures/futures_monitor.py`，已接入宏观哨兵）
1. **K线维护/云同步/事件新闻进 exe UI**：先看 `AutoQuant/ui/gui/ops_tab.py`（「运维命令」页）已有哪些按钮，
   缺的补 `row()`；后端脚本已存在（`kline/*`、`cloud/*`、`news/*`）。
2. **期货实盘监控（vnpy）正式化**：`live/vnpy_broker.py` + `AutoQuant/ui/gui/qmt_monitor_tab.py` 参照；
   需要真实柜台账号，先做「模拟盘 + 只读监控」。
3. **长线链牛/熊/震荡回测**：`term/long_cycle_pos_bt.py` 已能跑，扩成三状态分档输出。
4. **涨停后良性震荡埋伏算法**：与 v2.5 的 CAT（后排补涨）重叠，**先做 A/B 再决定独立模块**；
   可复用 `first_limit/*_bt.py` 的口径。
5. 编译验证：`./gradlew.bat :app:compileDebugKotlin` + `python -m compileall smalltools`。

### G. 用户侧待办
- **手机 adb 连不上**：`adb devices` 空、`Get-PnpDevice` 显示 `SAMSUNG Android ADB Interface → Unknown`。
  需在手机上「撤销 USB 调试授权」→ 重插 → 允许。修好后拉 `stock_analysis.db` 的 `ai_selected_stock`，
  按 `source` 字段确认 景旺电子/金逸影视/中国电影/大湖股份/埃斯顿 是哪条链选的。
- 守护当前全停，需系统终端 `python smalltools/daemon/daemon_ctl.py restart all`。

### H. 台账明细（周度回测的前提）
`data/selection_records/engine_live/pick_ledger.jsonl` 只有 17 条、每天 1 条汇总，
`picks[]` 里 `close` 多为 null。要支持「逐票 D+1~D+5」需在写入处补：`code/name/period/src/score/close`。

---

## 3. 已有结论（避免重复跑）

**v2.5 AGE 在本仓的真实表现**（`leader_age_bt.py`，2010-2026，严格龙头 13226 样本，fwd5）：

| AGE 档 | n | 均值 | 胜率 |
|---|---|---|---|
| 青春期 <0.5 | 6811 | +0.99% | 44.6% |
| 成熟期 0.5~0.8 | 3179 | −0.34% | 41.9% |
| 末期 0.8~1.0 | 1048 | −0.15% | 44.5% |
| 超期 >1.0 | 2134 | +0.01% | 44.9% |

→ 「青春期最好、成熟/末期最差」成立；**「超期必亏」不成立** → AGE 默认 `report` 只展示不压仓位。

**近 30 天选股前向收益**（`week_pick_bt.py`，23 条有日线）：

| 周期 | D+1 | D+3 | D+5 | D+10 |
|---|---|---|---|---|
| 短线 | −0.67%/胜21% | −5.19%/胜0% | −7.92%/胜7% | −12.98%/胜0% |
| 中线 | +1.88%(n=1) | +6.10% | +6.21% | +7.85% |
| 长线 | −0.13%/胜67% | −0.96% | +1.96%/胜67% | — |

→ **短线链近月系统性亏损**，优先查入场位置（追高/逆势）与 `minScore` 口径；
另有 5 只无本地日线（保利发展/中国船舶/片仔癀/三安光电/中国海油），与 B 项同源。

---

## 4. 常用验证命令

```bash
cd /e/Android/StockAnalysis
python -m compileall -q smalltools                      # 语法
python -m pyflakes smalltools | grep "undefined name"   # 未定义名（基线 3 处：holdings_flow_daemon/_rev_flag/review_tools）
python smalltools/tools/cli_smoke.py --timeout 220      # 18 个核心入口
python smalltools/tools/gui_tab_smoke.py --click        # 75 页 + 主动作
./gradlew.bat :app:compileDebugKotlin                   # APK
```

## 5. exe 打包

```bash
cd AutoQuant && python -m PyInstaller AutoQuant-GUI.spec --noconfirm   # 约 8 分钟
cp ../app/src/main/assets/usecases/*.xml dist/AutoQuant-GUI/_internal/app/src/main/assets/usecases/
cp ../app/src/main/assets/usecases/usecase_pipeline.py dist/AutoQuant-GUI/_internal/app/src/main/assets/usecases/
```

## 6. 推送流程

```bash
cd /e/Android/StockAnalysis
git add -A && git commit -m "..."        # 用户要求：任务全部完成后统一提交
git push alpha dev
git branch -f main dev && git push alpha main
```

## 7. git-crypt 假冲突（每次切分支都会遇到）

现象：`error: Your local changes to smalltools/util/secrets_util.py would be overwritten`。
原因：该文件被 git-crypt 加密，工作区是明文、索引是密文 → 永远显示 M。
处理：

```bash
python smalltools/tools/verify/git_prep_switch.py   # 自动对齐索引（2026-12-04 起首选）
git checkout main && git merge --ff-only dev && git push alpha main && git checkout dev
```
（老办法：`git add smalltools/util/secrets_util.py` 也能救急；`.gitattributes` 已给加密文件加 `-text -merge -diff`）
若报 `Entry ... not uptodate. Cannot merge`：先 `git update-index --no-skip-worktree <file>`，再 `git add`。
