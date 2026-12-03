# `smalltools/tmp` — 临时脚本唯一存放地

> **所有一次性脚本、探针、试验代码都必须放这里**；任何其它目录出现临时脚本都算违规。
> 上级索引：[`../README.md`](../README.md) · 架构：[`../ARCHITECTURE.md`](../ARCHITECTURE.md)

## 规则

1. 命名带明确用途 + 日期：`probe_xxx.py`、`try_yyy.py`，禁止 `test1.py` / `a.py`。
2. **跑完就处理**，二选一，不允许长期堆着：
   - **转正**：结论被采用 → 改名去掉 `probe_`/`try_` 前缀，移入对应功能目录（如 `bt/`、`tools/`），
     并在该目录 `README.md` 与 [`../SCRIPTS.md`](../SCRIPTS.md) 登记；
   - **删除**：只是一次性验证 → 直接删脚本 + 删它产出的中间文件。
3. 脚本不得被生产代码 import；需要被复用时必须先转正。
4. 产物写仓库根 `data/` 或 `smalltools/data/` 下的临时名，不覆盖生产文件。

## 现有脚本

当前为空（2026-12-03 清理：`probe_dip_rebound.py` / `probe_last_week_funnel.py` 结论已进手册，
一次性验证完成 → 删除；`_ambush_leader_fwd5_bt.py` 因手册要复现 → 转正到 `bt/ambush_leader_fwd5_bt.py`）。

新增临时脚本时请在上表登记一行，处理完删掉该行。
