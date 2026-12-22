# Platform Strategies Skill — 平台策略（四周期选股）

## 模块职责
"量化选股 → 策略 → 平台策略"页面的策略列表、执行与导入。平台策略本质是
`assets/usecases/*.xml` 定义的 UseCase，通过拓扑引擎加载执行。

2026-12-20 起平台策略只保留 APK/exe 选股页在用的四周期链：
**WBO 龙头 / 三态（短中线）/ 四相（长线）/ ETF 基金**。老的 `complete_closed_loop`
（豆包完整闭环）、资金流、控盘识别、机构持仓、板块埋伏等独立 usecase 已删除。

## 触发条件
用户提到以下关键词时，优先查阅本 Skill：
- 平台策略 / 策略列表 / 执行策略 / 运行策略没有输出
- WBO / 龙头 / 三态 / 四相 / ETF / 基金选股
- 策略导入 / 策略详情 / 量化选股

## 关键文件
| 文件 | 职责 |
|------|------|
| `app/src/main/java/com/chin/stockanalysis/ui/StrategyListFragment.kt` | 平台策略列表 UI |
| `app/src/main/java/com/chin/stockanalysis/ui/StrategyDetailFragment.kt` | 策略详情 |
| `app/src/main/java/com/chin/stockanalysis/strategy/StrategyEngine.kt` | 策略引擎（执行入口） |
| `app/src/main/java/com/chin/stockanalysis/strategy/topology/xml/UseCaseExecution.kt` | 统一执行入口 + 隐藏/分组表 |
| `app/src/main/assets/usecases/wbo_short_usecase.xml` | 短线 WBO 主战场 |
| `app/src/main/assets/usecases/mid_term_usecase.xml` | 中线三态 |
| `app/src/main/assets/usecases/phase_long_{bullish,oscillation,bearish}_usecase.xml` | 长线四相五层 |
| `app/src/main/assets/usecases/etf_five_condition_usecase.xml` | 基金/ETF |

## 执行链路
```
StrategyListFragment (列表)
  └─> 点击策略 → UseCaseExecution.runAndSummarize(usecaseId)
        └─> UseCaseLoader.run(usecaseId, tradeDate)
              └─> 加载 assets/usecases/<id>_usecase.xml
                    └─> 逐 pipeline 执行（DagPipeline）
```

## 常见任务指引
### 1. 排查"运行策略没有输出"
1. 确认 usecase XML 能被 `UseCaseLoader` 加载（日志有无 FileNotFoundError）
2. 检查 `UseCaseExecution.HIDDEN_PLATFORM_IDS` 是否把该 id 藏了
3. 检查首个 pipeline 的 `if` 条件（如 `${n_market_direction}.direction`）是否把链路全跳过
4. 在 `UseCaseExecution` 中打印每个 pipeline 的 skipped 原因

### 2. 更新选股逻辑
- 改对应 `*_pipeline.xml` 的节点参数，不要新增平行 usecase
- PC 生产 `AutoQuant/usecase_screen.py` 与 exe `smalltools/workbench/quad_refresh.py`
  必须与 APK 的周期映射同口径（短=WBO / 中=三态 / 长=四相动态 / 基金=ETF）

### 3. 新增平台策略
- 仅在四周期白名单内扩展；确需新增时同步 PC/exe/APK 三端与 `arch_map.py` 文档
- `StrategyListFragment` 自动扫描加载 usecases 目录

## 文件清单
- `skills/platform-strategies/README.md` — 本文件（skill 定义）
