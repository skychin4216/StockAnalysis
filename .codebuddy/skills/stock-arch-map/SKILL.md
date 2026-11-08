---
name: stock-arch-map
description: StockAnalysis 架构地图（可选股/做T/解套/回测的 XML DAG 全景 + UI 调用点 + exe 复用模块）。当用户问「这条选股链怎么走」「这个 XML 谁在用」「改了这个 pipeline 影响哪些入口」「APK 哪个按钮调这个 usecase」「exe 哪个 Tab 复用哪个 smalltools 模块」「有没有没接线的孤儿 pipeline」时使用。文档由脚本生成，改代码后重跑即可刷新。
---

# 架构地图（StockAnalysis）

## 用法：先看文档，别翻源码

| 想知道 | 直接看 |
|---|---|
| 有哪些 usecase / pipeline，各自节点数与边数 | `reference/PIPELINES.md` |
| 某 pipeline 被哪些 usecase 引用 / 是否**未引用** | `reference/PIPELINES.md`（反查列） |
| APK 哪个文件哪一行调了哪个 usecase | `reference/UI_MAP.md` |
| exe(AutoQuant) 哪些 Tab / 模块 import 了哪些 `smalltools/_xxx` | `reference/UI_MAP.md` |

两份文档均为**自动生成**，文件头已标「勿手改」。

## 刷新文档（改完代码必做）

```powershell
cd E:\Android\StockAnalysis
python smalltools\_arch_map.py            # 重新生成，打印 CHANGED / same
python smalltools\_arch_map.py --check    # 只比对不写盘，CI/自检用
```

**必须重跑的时机**：新增/删除/改名 `app/src/main/assets/usecases/*.xml`、新增 usecase 引用、Kotlin 里新增 `UseCaseLoader.run(...)` 调用点、exe 新增 Tab 复用 smalltools 模块。

## 生成器扫描口径（`smalltools/_arch_map.py`）

| 产物 | 数据来源 | 提取方式 |
|---|---|---|
| `PIPELINES.md` | `assets/usecases/*.xml` | `ElementTree` 解析；根标签 `usecase` → 入口，否则 → pipeline；`<pipeline ref="...">` 反查「被哪些 usecase 引用」 |
| `UI_MAP.md` | `app/src/main/java/**/*.kt` + `AutoQuant/**/*.py` | 正则找 `UseCaseLoader.run(` / `markSources(`（跳过注释行）；正则找 `import _xxx` |

## 两个必须知道的坑

### 1. XML 有**两套方言**，统计节点/边时两套都要认

- 大写方言：`<Node id= module=>` + `<Link>` 子元素格式，或 `<Link source="a" target="b"/>` 属性简写
- 小写方言：`<nodes><node id= module=>` + `<stages><stage><linkList><link from="a" to="b"/>`

只认一套就会把整片 XML 统计成「0 节点 0 边」（早期生成器就踩过这个坑，`ai_filter_pipeline.xml` 等被误报成空）。

### 2. `0（运行时注入）` 不是错误

`strategy_screening_pipeline.xml` 的 `<nodes>` 是空的——策略节点由 `UseCaseLoader` / `NodeRegistry` 在运行时动态注入。文档里标 `0（运行时注入）`，不要当畸形文件去"修"。

## 与其他审计工具的分工（别用错）

| 工具 | 回答的问题 |
|---|---|
| `smalltools/_arch_map.py`（本 skill） | **骨架**：谁引用谁、节点边数、UI→usecase、exe→smalltools |
| `smalltools/_xml_sync_audit.py` | 三端**注册**对齐：每个 `module` 在 Python / Kotlin 是否都有实现，未调用 pipeline、降档参数 |
| `smalltools/_xml_graph_audit.py` | 图**结构**：孤儿节点、边方向、拓扑序风险（注意它只看 Kotlin NodeRegistry，Python-only 模块会误报） |
| `smalltools/_audit_usecase_refs.py` | Kotlin 里 `run("X")` 的 X 是否真的存在于 assets（防调已删 usecase 静默失败） |

改 XML 的正确顺序：改 → `_arch_map.py`（刷新地图）→ `_xml_graph_audit.py`（结构）→ `_xml_sync_audit.py`（三端注册）→ 重启守护 `python smalltools/_daemon_ctl.py restart all`。

## 已知骨架事实（2026-10-25，仅供快速定位；以生成文档为准）

- **2026-11-04 起链路分工**：短线/中线仍走三态变体链 `short_term_{bullish,oscillation,bearish}_pipeline.xml` / `mid_term_{bullish,oscillation,bearish}_pipeline.xml`；长线改走四相五层链 `phase_long_{bullish,oscillation,bearish}`。旧的 `long_term_*` 三态链已删除；不要再写「三态变体链是全周期唯一线上主链」。
- `short_term_pipeline.xml`（legacy 基线）**未被任何 usecase 引用** → 改它对生产零影响。超短线链已整体删除（见 `ultra-short-removal` skill），`usecases/` 下已无 `ultra_short*`。
- `agent_score_{agent,deep,expert}_pipeline.xml` 目前**未被引用**（仅文档提及）。
- `complete_closed_loop_usecase.xml` 是最大的编排入口（13 个步骤），`holdings_mgmt_pipeline.xml` 边最密（22 边）。

## 与 `stock-algo-sync` 的关系

`stock-algo-sync` 讲**算法写在哪、怎么双端同步**；本 skill 讲**这些算法被谁串起来调用**。改完算法（尤其新增 DAG module / 新 XML）后，两个 skill 都要过一遍。


## 2026-11-07 口径刷新
本 skill 只生成 XML/usecase 骨架与 UI→usecase/exe→smalltools 调用点；PC→APK push_latest、APK→COS apk_picks_latest、通知图表横滑、三个月回测拟合属于链路/统计说明，不扩进 _arch_map.py 扫描口径。改完代码仍按 python smalltools/_arch_map.py --check 然后 python smalltools/_arch_map.py 刷新生成文档。