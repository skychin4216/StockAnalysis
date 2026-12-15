---
name: bt-self-optimizer
description: 回测「自我分析 + 自动寻优」闭环。当用户说「回测时自己分析、自己找最优质算法、自我迭代优化、提高准确率/盈亏比、筛除噪点」，或要系统排查某条选股链「为什么选到跌的票」并自动找改进闸门时使用。核心是 smalltools/bt/self_optimizer.py：一次扫描采集候选+特征 → 离线网格搜索 → 组合级双口径 A/B → 贪心迭代 → 落盘手册与归档。**不自动改生产**，只输出证据与建议。
---

# 回测自分析 + 自动寻优（bt-self-optimizer）

## 何时用

- 「回测的时候自我分析一下，自己去搜索最优质的算法，自我不断地迭代优化，提高准确率，筛除噪点，提高盈亏比」
- 「系统排查这条链为什么选到跌的票」
- 「自动找有没有更好的闸门/参数」

不适用：单点统计（用 `smalltools/bt/loss_attribution.py`）、已定方案的 A/B 复验（用 `smalltools/wbo/*_bt.py`）。

## 一条命令

```bash
# 全量（2008 起，约 15~25 分钟）
python smalltools/bt/self_optimizer.py --start 2008-01-01 --step 10 --rounds 3

# 快速冒烟
python smalltools/bt/self_optimizer.py --start 2024-01-01 --step 30 --rounds 1

# 离线复搜（复用已采集 rows，改门槛不用重跑 15 分钟采集，约 5 秒）
python smalltools/bt/self_optimizer.py --from-json data/stats/self_optimizer.json
```

产物：`data/stats/self_optimizer.json`（全量，含 `rows`）+ `data/stats_archive/self_optimizer.json`（机器读副本，含 `conclusion`）。

## 它是怎么想的（六道门槛）

这六条是本项目已经踩过的坑，**写死在代码里，不要绕过**（常量在 `self_optimizer.py` 顶部）：

1. **组合级验证，不是信号级**
   信号级 A/B 会骗人：生产是「每轮取前 N 只」，剔掉一只会被**下一只补位**，补位票可能同样差。
   → 引擎一律在「生产同款 `scan_short` + top5 重排」上评估。

2. **双口径同向才算数**
   收盘口径（fwd5）与峰值口径（peak5 / 兑现≥3%）必须**同时**改善。
   只改善一个 = 挑好看的口径。

3. **不删票不加负增量**
   靠"少买"抬高胜率是自欺。→ 组合口径用「每锚点 top5 收益**和**」（未填满视为现金 0），
   并同时看 `coverage`（平均选中数）；coverage 明显下降的假设一律不采纳。

4. **分段稳健**（前半 / 后半 / 近端三段都不得明显恶化）
   全样本通过但只在某一段成立 = 过拟合。2026-12-16 实测：`pos60_buy>=80` 全样本通过、
   后半段峰值口径反而恶化。

5. **年度一致 + 单年主导否决**
   真实增量要在**≥60% 年份**成立，且**单一年份贡献占比 ≤50%**。
   实测 `pos60_buy>=80` 的 2021 年单年贡献 +5.63 主导 → 不能采纳。

6. **最小增量幅度**（组合口径 ≥0.20、峰值口径 ≥0.50）
   全样本"微正"多为噪声（实测峰值仅 +0.06）。

另两条口径纪律：
- **无未来函数**：所有特征只用买入日（asof）及之前的数据；候选池按 asof 切片扫描。
- **消前视**：采集期间临时置空 `data/picks/resonance_ambush.json`（当天生成的文件），`--keep-resonance` 可关闭。

## 引擎流程

```
diagnose  候选层面分桶，看每个维度的区分度（最好桶 vs 最差桶的胜率差）
   ↓
hypotheses  候选闸门假设池（pos60 / stk20 / board20 / rel20 / mkt20 / scheme / mkt 三态 / 追高 / 共振）
   ↓  每条假设都生成两种作用方式：drop（硬剔除，走补位）与 pen（标注扣分，不删票）
search   离线网格搜索（一次采集，多假设复用）→ 组合级双口径 A/B + 分段/年度复验
   ↓  裁决门槛：六道全过才算 PASS
iterate  贪心迭代：采纳通过的闸门 → 叠上去 → 再搜一轮 → 直到收敛（默认 3 轮）
   ↓
落盘     data/stats/ + data/stats_archive/ + 手册章节
```

## 读结果

- `diagnose` 段：维度区分度排行（区分度高的维度才有搜索价值）。
- `rounds[].picked`：本轮采纳的闸门 + `delta`（组合/峰值/兑现率/coverage 四项增量）。
- `rounds[].top_candidates`：**最接近通过的假设 + 否决理由**（即使一条都没通过也有，
  这是「为什么都不采纳」的直接证据，写手册时用这张表）。
- `conclusion`：一句话结论。**「无新通过假设 → 已接近局部最优」是正常且有价值的结果**
  （说明当前生产参数在该数据下没有低成本改进空间），不是失败。

## 落盘要求（强制）

跑出结论后必须落三处（见 skill `stats-knowledge-base`）：
1. `docs/量化统计与算法手册.md` —— 结论 + 样本 n + 口径 + 复现命令 + 限制。
2. `data/stats_archive/self_optimizer.json` —— 机器读副本（脚本自动写）。
3. `smalltools/bt/README.md` —— 脚本用法登记（⚠ `smalltools/SCRIPTS.md` 是重构前的旧扁平索引，
   **新脚本不要登记在那里**）。

## 注意

- **引擎不自动改生产**。采纳的闸门只作为**建议**；要落生产必须另跑组合级 A/B
  （参考 `smalltools/wbo/wbo_pos60_gate_prod_bt.py`）并经用户确认。
- 全量跑约 15~25 分钟（锚点扫描是瓶颈，~1.5s/锚点）。建议后台跑。
- `--schemes` 默认 `A`（生产档位）。研究其它档位要显式传 `--schemes ABCDE`，
  但那样得到的建议**不能直接落生产**（生产只跑 A 档）。
