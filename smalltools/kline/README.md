# `smalltools/kline` — K 线与分钟线

日线/分钟线重建、清洗、复权修复，`kline_store` 是全局取数入口

- 脚本数：**11**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `kline_add_codes.py` | 把指定代码补进统一行情库 data/kline_store.json（2026-10-25）。 | `python smalltools/kline/kline_add_codes.py` |
| `kline_clean.py` | K 线脏点检测与清洗（2026-11-29 首版 → 2026-11-30 判据重写）。 | `python smalltools/kline/kline_clean.py` |
| `kline_dual_source.py` | K线双源获取（2026-11-22）—— QMT优先 + 非QMT回退，双接口可测。 | `python smalltools/kline/kline_dual_source.py` |
| `kline_expand_highdiv.py` | 扩展 kline_store 覆盖到**高息池**（2026-11-30 新增）。 | `python smalltools/kline/kline_expand_highdiv.py` |
| `kline_rebuild.py` | K 线价格事实源重建（2026-11-29）。 | `python smalltools/kline/kline_rebuild.py` |
| `kline_repair_adj.py` | kline_store 复权坏数据修复（2026-11-02）。 | `python smalltools/kline/kline_repair_adj.py` |
| `kline_rootcause_report.py` | K 线脏数据根因链与根治方案落盘到手册 §146 + SCRIPTS.md。 | `python smalltools/kline/kline_rootcause_report.py` |
| `kline_store.py` | K 线统一存储（2026-09-16 用户决策：删除 smalltools/_kline_cache.json， | `python smalltools/kline/kline_store.py` |
| `minute_archive.py` | 归档QMT分时数据做历史（2026-11-26）。 | `python smalltools/kline/minute_archive.py` |
| `minute_history_fetch.py` | 批量补拉历史分时（腾讯 minute/query 可回溯至 2019）→ minute_history/ 归档。 | `python smalltools/kline/minute_history_fetch.py` |
| `minute_sanitize.py` | 清理补拉分时脏数据（2026-11-27）。 | `python smalltools/kline/minute_sanitize.py` |
