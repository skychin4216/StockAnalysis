# `smalltools/verify` — 验证与自检

E2E、审计、自检、参数一致性验证

- 脚本数：**10**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `inspect_market_db.py` | 市场库结构检查工具（由 _tmp_dbschema.py 转正） | `python smalltools/verify/inspect_market_db.py` |
| `script_usage_audit.py` | smalltools 脚本使用情况审计（2026-12-03）。 | `python smalltools/verify/script_usage_audit.py` |
| `verify_market_db.py` | 市场库端到端验证（由 _tmp_dbverify.py 转正） | `python smalltools/verify/verify_market_db.py` |
| `verify_parity.py` | app(Kotlin) vs PC(python) 一致性验证 | `python smalltools/verify/verify_parity.py` |
| `xml_sync_audit.py` | XML DAG 三端同步审计（2026-09-29）。 | `python smalltools/verify/xml_sync_audit.py` |
| `deadcode_cleanup.py` | 不可达脚本清理（配合 script_usage_audit.py），2026-12-07。 | `python smalltools/tools/verify/deadcode_cleanup.py` |
| `git_prep_switch.py` | 切分支 / 合并前的「假冲突」预处理（2026-12-04）。 | `python smalltools/tools/verify/git_prep_switch.py` |
| `run_all_scripts.py` | 全量脚本跑批（2026-12-04）：smalltools 下每个 .py 逐个「安全执行」并分类。 | `python smalltools/tools/verify/run_all_scripts.py` |
| `android_coords.py` | **Android 屏幕坐标探针**（2026-12-14）：uiautomator2 / 原生 `adb shell uiautomator dump` 双通道取控件 `bounds→中心点`，支持按 text/id/class 找、按坐标或控件点、抓 0 高坏控件。口径=屏幕物理像素（含状态栏），与 `input tap` 同系。配套 skill `ui-coord-probe`。 | `python smalltools/tools/verify/android_coords.py find --text 选股` |
| `windows_coords.py` | **Windows 桌面坐标探针**（2026-12-14）：pywinauto UIA 取窗口/控件 `rect→中心点`，脚本启动即 DPI-aware（避免 125%/150% 缩放点偏）。配套 skill `ui-coord-probe`。 | `python smalltools/tools/verify/windows_coords.py find --title AutoQuant --text 选股` |
