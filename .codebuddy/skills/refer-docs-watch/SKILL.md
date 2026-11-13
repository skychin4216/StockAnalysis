---
name: refer-docs-watch
description: 扫描 E:\Android\refer_docs 是否有新文档（PDF/Word/MD/TXT），未分析过的自动提取内容→分析核心观点→落到 docs/refer_docs/ 并做「运用」（对照当前持仓/近期选股给可操作建议）。当用户说「看看 refer_docs 有没有新文档」「分析一下新文档」「外部资料分析」「有没有新的参考文档」等时使用。
---

# refer_docs 新文档扫描与运用

## 目录与状态约定

- **扫描目录**：`E:\Android\refer_docs`（用户手动放入的外部资料：直播课笔记/研报/观点 PDF 等）
- **分析产物**：`E:\Android\StockAnalysis\docs\refer_docs\<YYYYMMDD>_<原文件名>.md`
- **已分析台账**：`E:\Android\StockAnalysis\data\refer_docs\_analyzed.json`
  （键=文件名，值=`{"mtime":..., "size":..., "analyzed_at":..., "report":...}`；
  mtime+size 变化视为「新版本需重析」）

## 执行流程（用户说「看看 refer_docs」时）

### 第 1 步：扫描（脚本，秒级）

```powershell
python E:\Android\StockAnalysis\smalltools\_refer_docs_watch.py
```

输出 JSON：`{"new": [...], "updated": [...], "clean": true}`。
- `new` = 台账里没有的文件；`updated` = mtime/size 变了的文件。
- 无新文档 → 直接回答「refer_docs 无新文档（最近一次分析 <date> 的 <name>）」即止。

### 第 2 步：提取内容（有新文档才做）

- `.pdf` → `python -c` 用 pdfplumber 逐页 `extract_text()` 存临时 txt 再读（大 PDF 分段读）
- `.docx` → python-docx / docx skill
- `.md/.txt` → 直接读
- 纯图片型 PDF（文本提取 <100 字符）→ 用 read_file 直接读图片页

### 第 3 步：分析 + 运用（AI 主体工作）

分析报告固定结构（写入 `docs/refer_docs/<YYYYMMDD>_<名>.md`）：

1. **文档是什么**：来源/日期/作者视角一句话
2. **核心观点**：3~6 条（宏观判断 / 板块方向 / 具体标的 / 风险信号）
3. **对我们系统的运用**（重点，不写空话）：
   - 对照当前实仓（`data/_holdings.json` 5 票）：哪些持仓与文档方向一致/冲突
   - 对照近期选股（`data/selection_records/engine_live/_pick_ledger.jsonl` 最近几日 picks）：文档视角下哪些候选加分/减分
   - 可操作动作：仓位建议、回调/企稳的触发条件（指数新低=减仓线之类）、做T区间思路
4. **失效信号**：文档自己给出的「什么时候这个思路作废」条件，便于日后复核

同时把要点存进 agent memory（update_memory），键名带日期，便于后续对话直接引用。

### 第 4 步：登记台账

```powershell
python E:\Android\StockAnalysis\smalltools\_refer_docs_watch.py --mark "<文件名>"
```

（mtime/size 由脚本自动读当前值；`--mark` 成功才算完成，防止下次重复分析。）

## 铁律

1. **先扫描再说话**：不要凭记忆说「没有新文档」，必须跑第 1 步。
2. **分析必须落到文件**：只留在对话里 = 下次会话丢失，违反 stats-knowledge-base 同款纪律。
3. **运用要具体到票**：引用文档标的时给代码+当前价位/位置（pos60/距60高），用 `_kline_store` 或 `_review_tools._Bars` 现算，不许拍脑袋。
4. **文档观点 ≠ 事实**：报告里明确标注哪些是文档作者的主观判断、哪些有数据可验证。
