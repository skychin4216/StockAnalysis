# AutoQuant 量化分析平台

AutoQuant 是一個 Python 量化分析項目，包含本地 CSV 行情讀取、策略信號、回測、風控、績效分析、龍頭股篩選、板塊熱度排名與 GUI。項目已將依賴分成「最小核心」與多個可選能力，新用戶可以先用最小依賴跑通本地回測，再按需要安裝 GUI、行情源、AI、vn.py 或 Qlib。

## 快速開始

建議先建立虛擬環境，避免和系統 Python 套件互相影響。

```powershell
python -m venv .venv
.\.venv\Scripts\activate
python -m pip install -U pip
pip install -r requirements.txt
```

最小核心依賴只包含 `click`、`numpy`、`pandas`，可運行本地資料、策略引擎、回測、風控與基礎命令行功能。

### 安裝可選能力

| 功能 | 安裝命令 | 用途 |
|------|----------|------|
| 開發與測試 | `pip install -r requirements-dev.txt` | 運行 pytest 與覆蓋率工具 |

### 目錄分區（2026-12-09 整理）

| 目錄/前綴 | 用途 | 說明 |
|---|---|---|
| `*.py`（根目錄，無前綴） | **生產入口** | `usecase_screen.py` / `build.py` / `backtest_selection.py` / `selfcheck.py` / `walk_forward.py` / `ml_predict.py` 等，exe 與守護會用 |
| `archive/legacy_scripts_20261209/` | **歷史實驗腳本** | 原 `_*.py` / `_wf_*.py` / `_fit_*.json` / `_legacy/` 全部歸檔；彼此 import 關係保留（同目錄）。**不再維護**，需要時從 git 歷史取 |
| `test_*.py` | 歷史手測腳本 | 保留原地（少數已過時），`verify_parity.py` / `ui_smoke.py` / `verify_exe.py` 是現役自檢 |
| `requirements.txt` + `requirements-*.txt` | 依賴分層 | **不是重複**：`requirements.txt` 為最小集，`-gui/-data/-dev/-ai/-viz/-vnpy/-qlib` 是按用途的 extras，按需 `pip install -r` |
| `build/` | PyInstaller 中間緩存 | 146MB，**保留可加速下次打包**；可隨時刪除（下次重建） |
| `dist/AutoQuant-GUI/` | onedir 打包產物 | 1.2GB（含 data 副本）；`dist/data` 舊副本已刪（386MB） |
| `quant_secrets.py` | **例外保留** | 被 `smalltools/push/push_channel.py` `import quant_secrets` 調用，禁止改名/移動 |

| 行情資料源 | `pip install -r requirements-data.txt` | 使用 `yfinance`、`tushare`、`akshare` 獲取行情 |
| 可視化報告 | `pip install -r requirements-viz.txt` | 使用 Plotly、Matplotlib、Seaborn |
| GUI | `pip install -r requirements-gui.txt` | 啟動 PyQt5 圖形界面 |
| AI 助手 | `pip install -r requirements-ai.txt` | 接入 OpenAI 或 Anthropic |
| vn.py | `pip install -r requirements-vnpy.txt` | 交易接口與實盤框架集成（**已移除集成代碼**，見下） |
| Qlib | `pip install -r requirements-qlib.txt` | 研究環境與因子實驗（**已移除集成代碼**，見下） |

> **2026-10-27 移除 vn.py / Qlib 集成**：`run_qlib.py`、`run_vnpy.py`、`run_*_simple.py`、
> `autoquant/qlib_integration.py`、`autoquant/vnpy_integration.py` 與對應 spec/exe 全部刪除
> （主線選股/守護/GUI/APK 從未調用；它們只是打印寫死結果的 demo 殼，且頂層 import 會讓
> PyInstaller 把 qlib+vnpy 整包塞進 GUI exe）。歷史 exe 僅歸檔在 `dist\_legacy_ref\` 供參考。

也可以用 extras 方式安裝：

```powershell
pip install -e ".[dev]"
pip install -e ".[gui]"
pip install -e ".[data,viz]"
```

## 常用命令

列出內建策略：

```powershell
python -m autoquant.cli list-strategies
```

使用命令行回測：

```powershell
python -m autoquant.cli backtest --strategy sma --symbol AAPL --start-date 2023-01-01 --end-date 2023-12-31
```

多周期選股（短/中/長 + 基金，移植自 StockAnalysis 策略體系，含大盤感知自適應與熊市攔截）：

```powershell
python -m autoquant.cli select --period short --source csv --top 10
python -m autoquant.cli select --period long --source akshare --top 5
```

真實持倉買賣評估（三維健康度評分 + 賣出信號）：

```powershell
python -m autoquant.cli evaluate-holdings --file holdings.csv --period short
```

持倉文件格式見根目錄 `holdings.csv`（symbol,name,quantity,avg_cost,buy_date,sector）。設計細節見 `docs/多周期选股与持仓评估设计.md`。

選股思路回測自測（walk-forward，信號日只用截至當日數據，次日開盤買入，含交易成本，對比指數基準）：

```powershell
python backtest_selection.py --start 2026-07-01
python backtest_selection.py --start 2026-07-01 --periods short,long
python backtest_selection.py --no-guard      # 消融：關大盤離場
python backtest_selection.py --no-macro      # 消融：關宏觀加減分
```

GUI 右側「🔬 四周期回測」tab 與 CLI 同源（`run_backtest()`），可設起始日、開關大盤離場/宏觀，輸出分周期匯總 + 逐筆明細。

自動回測 + 分析 + 參數擬合（信號緩存加速，IS/OOS 防過擬合，報告寫入 `backtest_logs/`）：

```powershell
python auto_fit_backtest.py                  # 默認最近3個月：基線+消融+分周期分析+hold×step擬合
python auto_fit_backtest.py --start 2026-05-01 --skip-fit   # 只回測分析
python auto_fit_backtest.py --refresh        # 強制重建信號緩存
```

打包 exe（`python build.py --mode 1` 或双击 `build.bat`；2026-12-08 起三份 bat 合并）：GUI 入口為 `run_gui.py`（真實界面），需 `--exclude-module PySide6`（環境同時裝 PyQt5/PySide6 會導致 PyInstaller 中止）、`--collect-data akshare`（akshare 導入時需要 `file_fold/calendar.json`）、`--hidden-import charset_normalizer`（消除 requests 依賴警告）。回測緩存在 `data/cache/`，exe 需與 `data/` 同目錄運行。驗證：`python verify_exe.py [Screen GUI ...]`。

exe 運行後可做 C/S + 消息橋冒煙（APK↔exe 協同關鍵鏈路）：`python verify_exe_bridge.py`（自動握手 `dist/data/remote_token.txt`，驗 inbox/outbox/回覆與 `backtest.quarter` 任務輪詢，`--no-task` 跳過任務步）。

GUI 各頁冒煙（不打 exe、不彈窗，改完 Tab 代碼先跑這個）：

```powershell
python ui_smoke.py                  # 21 個 Tab 逐個 offscreen 構造 + 控件統計（秒級）
python ui_smoke.py --main           # 額外造 MainWindow：等延遲建頁跑完並逐頁切換（~17s）
python ui_smoke.py --only ETF,復盤   # 只測名字含關鍵字的頁
python ui_smoke.py --buttons        # 列出每頁按鈕文本
python ui_smoke.py --click 刷新      # 顯式指定才點按鈕（默認不點，避免觸發真實選股/下單/推送）
```

退出碼 0=全通過、1=有頁面構造失敗（失敗會打印異常棧尾）。`--json out.json` 可落詳細結果。


如果只安裝最小依賴，建議先使用本地 CSV 或測試裡的模擬資料；使用 Yahoo、Tushare、AKShare 前需要先安裝 `requirements-data.txt`。

啟動 GUI：

```powershell
pip install -r requirements-gui.txt
python run_gui.py
```

運行測試：

```powershell
pip install -r requirements-dev.txt
python -m pytest
```

`pytest.ini` 已將自動測試範圍限制在 `tests/`，避免舊的手動腳本、GUI 啟動腳本和需要網路的示例被自動收集。

## 依賴設計

核心包不再強制要求 `TA-Lib`、`yfinance`、`plotly`、`PyQt5`、`vn.py`、`Qlib` 等重型或平台敏感依賴。缺少 `TA-Lib` 時，策略模組會使用 pandas/numpy 的 `EMA`、`RSI`、`MACD` 備用實現；缺少行情源套件時，資料模組會提示安裝對應可選依賴或改用本地 CSV。

## 測試策略

自動化測試聚焦在不依賴外部網路、不啟動 GUI、不要求交易接口的核心能力：

- `tests/test_data.py`：本地 CSV 讀取、中文描述檔名映射、資料預處理與 ATR。
- `tests/test_strategy.py`：策略註冊、策略創建、無 `TA-Lib` 情況下的指標策略。
- `tests/test_backtest.py`：持倉、組合、單策略與多策略回測。
- `tests/test_risk_analyzer.py`：風控規則、績效指標、策略比較。

根目錄下的 `test_*.py` 多數是早期手動驗證腳本，保留作為調試入口；正式自動測試以 `tests/` 為準。

---

# AutoQuant 代码架构与测试文档

## 0. APK/Exe 功能同步（XML pipeline 引擎）

XML DAG 引擎 = `../app/src/main/assets/usecases/usecase_pipeline.py`
（XML DAG = 選股主線：引擎與 usecase XML 單一事實源同居 assets/usecases/，
主倉庫版本管理；本倉庫與 smalltools 均 sys.path 指向該目錄 import，不復制
不漂移）。它直接解析 APK 的 `app/src/main/assets/usecases/*.xml`
（單一事實源），在 exe 端復刻 APK 的 UseCase→DagPipeline→Node 執行鏈，
APK 修改 XML 後 exe 無需改代碼即可同步。

- **执行链**：usecase steps（含 `${n_market_direction}.direction == 'BULLISH'` 条件路由）
  → 逐 pipeline 拓扑排序（Kahn）→ 节点分发到注册表实现
- **54 种 module** 中，核心选股链（data_import/market_context/adaptive_params/
  stock_pool/pool_filter/market_ma_unified/candidate_pool/signal_merge/
  sector_boost/bounce_reversal/strict_selection/ancestral_rules/inst_tips/
  smart_money_filter/ai_predict/generate_orders/swap_weak/position_merge）桥接
  smalltools 引擎（analyze_snaps/trend_follow_scan/extra_filter/market_state）；
  依赖 Android 上下文/AI/新闻/持仓的节点在回测中降级为透传并记录 notes
- **信号合并策略动态注入**（对齐 APK）：牛市→趋势跟随引擎；震荡/熊市→
  参数化粘合引擎（strict_selection 的 XML config 覆盖 PARAMS）

```bash
python -X utf8 ..\app\src\main\assets\usecases\usecase_pipeline.py   # 单日用例（读 APK XML，引擎與 XML 同居單一事實源）
python -X utf8 archive\legacy_scripts_20261209\wf_pipeline_vs_smalltools.py   # 窗口回溯对比（历史实验脚本，已归档）
```

### 回溯对比结论（2026-06-01 ~ 2026-08-20，58 交易日）

| 周期 | XML pipeline | smalltools |
|------|--------------|------------|
| 短线 | n=90 胜率28.9% 累计-175.0% | n=68 胜率26.5% 累计-163.1% |

两套引擎高度一致（差异<7pp，同卖出规则同窗口）；短线 XML pipeline 胜率略高但样本更多。

## 1. 项目概述

AutoQuant 是一个基于 Python 的量化交易分析平台，支持龙头股筛选、板块热度分析、策略回测等功能。

**数据时间范围**: 2024-01-01 至 2026-06-14

## 2. 代码架构

### 2.1 整体架构图

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                           AutoQuant 量化分析平台                           │
├─────────────────────────────────────────────────────────────────────────────┤
│  ┌─────────────┐  ┌─────────────┐  ┌─────────────┐  ┌─────────────────┐    │
│  │   GUI层     │  │  命令行层   │  │  数据服务   │  │   API接口层     │    │
│  │  run_gui.py │  │run_screen.py│  │data_service │  │   HTTP API      │    │
│  └──────┬──────┘  └──────┬──────┘  └──────┬──────┘  └────────┬────────┘    │
│         │                │                │                  │             │
│         ▼                ▼                ▼                  ▼             │
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │                        核心业务层                                   │   │
│  │  ┌─────────────┐  ┌─────────────┐  ┌─────────────────────────┐     │   │
│  │  │ dragon_filter│  │SectorHotRank│  │   LeaderStockPool      │     │   │
│  │  │  四层漏斗筛选 │  │  板块热度排名 │  │   龙头股票池管理       │     │   │
│  │  └──────┬──────┘  └──────┬──────┘  └─────────────┬───────────┘     │   │
│  │         │                │                       │                   │   │
│  │         └────────────────┴─────────────┬─────────┘                   │   │
│  │                                       ▼                             │   │
│  │                    ┌─────────────────────────┐                       │   │
│  │                    │   hot_sector_config     │                       │   │
│  │                    │    板块配置中心          │                       │   │
│  │                    └─────────────┬───────────┘                       │   │
│  └───────────────────────────────────┼─────────────────────────────────┘   │
│                                     ▼                                     │
│                    ┌───────────────────────────────────┐                   │
│                    │              数据层               │                   │
│                    │  data.py / CSVDataSource         │                   │
│                    └───────────────────────────────────┘                   │
├─────────────────────────────────────────────────────────────────────────────┤
│  ┌─────────────────────────────────────────────────────────────────────┐   │
│  │                         基础设施层                                  │   │
│  │  logger.py (日志) | vnpy_integration.py | qlib_integration.py      │   │
│  └─────────────────────────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────────────────────────┘
```

### 2.2 模块职责说明

| 层级 | 模块 | 职责 | 状态 |
|------|------|------|------|
| 接入层 | `run_gui.py` | GUI界面入口 | 稳定 |
| 接入层 | `run_screen.py` | 命令行入口 | 稳定 |
| 接入层 | `data_service.py` | HTTP API服务 | 稳定 |
| 业务层 | `dragon_filter.py` | 四层漏斗筛选算法 | 稳定 |
| 业务层 | `period_selector.py` | 多周期选股（短/中/长 + 基金）+大盘自适应 | 新增 |
| 业务层 | `sell_engine.py` | 10规则卖出引擎（硬止损/吊灯/阶梯止盈等） | 新增 |
| 业务层 | `holding_evaluator.py` | 真实持仓三维健康度评估与买卖建议 | 新增 |
| 业务层 | `SectorHotRanker.py` | 板块热度排名计算 | 稳定 |
| 业务层 | `LeaderStockPool.py` | 股票池动态管理 | 稳定 |
| 配置层 | `hot_sector_config.py` | 板块与龙头股配置 | 稳定 |
| 数据层 | `data.py` | 数据加载与管理 | 稳定 |
| 基础设施 | `logger.py` | 统一日志系统 | 稳定 |

### 2.3 数据流

```
数据源 → data.py → LeaderStockPool → dragon_filter → 筛选结果
                                                      ↓
                                              SectorHotRanker → 热度排名
                                                      ↓
                                                  GUI / CLI / API
```

## 3. Bug分析与修复记录

### 3.1 已修复的Bug

| 编号 | 文件 | 问题描述 | 修复方案 | 严重程度 |
|------|------|----------|----------|----------|
| BUG-001 | `dragon_filter.py` | 使用未定义的 `HOT_SECTOR_LEADERS` 变量 | 添加导入失败时的备用定义 | 高 |
| BUG-002 | `dragon_filter.py` | 访问空列表 `stock.roe[-1]` 导致索引错误 | 添加空值检查 | 中 |
| BUG-003 | `run_screen.py` | 访问空列表 `stock.roe[-1]` 导致索引错误 | 添加空值检查 | 中 |
| BUG-004 | `data_service.py` | HTTP服务器循环逻辑错误，导致连接断开 | 修复为 `serve_forever()` | 高 |
| BUG-005 | `data.py` | akshare 东财 `stock_zh_a_hist` 偶发断连且无备用通道，批量拉取返回空 | 东财重试1次 + 回退新浪 `stock_zh_a_daily`（日线、前复权），批量拉取节流 | 中 |
| BUG-006 | `sell_engine.py` | 峰值类止损（最大回撤/吊灯/移动止盈）用固定 `tail(30)` 作峰值窗口，回调股买入当日即因「入场前已存在的回撤」被误杀 | 峰值窗口改为入场日起算（`holding_days+1` 根，上限30）；长线突发利空 3 日累计需持仓≥3 天 | 高 |
| BUG-007 | `period_selector.py` | 触发类检查（爆量/当日涨幅/突破上沿）与形态项混同计数，非突破日永远凑不够 `min_pass_count`，回测 0 成交 | setup/触发分离：触发项只做强度加分，门槛只统计形态项并下调阈值；新增牛市回踩替代形态与放宽通道（须过距高点回撤） | 高 |

### 3.2 潜在风险点

| 风险 | 文件 | 描述 | 建议 |
|------|------|------|------|
| 除零风险 | `dragon_filter.py:258` | `score = avg_roe / (stock.pb if stock.pb > 0 else 1)` | 已处理，使用 `else 1` |
| 空数据风险 | `dragon_filter.py` | 财务数据字段可能为空 | 需要更多空值检查 |
| 网络超时 | `data_service.py` | HTTP请求无超时处理 | 当前已设置10秒超时 |
| 并发问题 | `data_service.py` | 缓存数据可能存在并发访问问题 | 建议添加锁保护 |

### 3.3 代码优化建议

1. **异常处理增强**: 建议对所有外部数据访问添加更详细的异常处理
2. **参数校验**: 建议在函数入口处添加参数类型和范围校验
3. **日志增强**: 建议在关键业务逻辑处添加更详细的日志记录
4. **单元测试**: 建议为核心筛选逻辑添加单元测试

## 4. 核心模块

### 4.1 龙头股筛选模块

| 文件 | 说明 |
|------|------|
| `autoquant/hot_sector_config.py` | 板块配置 - 10大科技板块41子板块，81只龙头股 |
| `autoquant/dragon_filter.py` | 四层漏斗筛选器 |
| `autoquant/LeaderStockPool.py` | 股票池管理 |
| `autoquant/SectorHotRanker.py` | 板块热度排名 |

### 4.2 日志系统模块

| 文件 | 说明 |
|------|------|
| `autoquant/logger.py` | 统一日志系统，支持文件/控制台输出、轮转、异常捕获 |

### 4.3 数据服务模块

| 文件 | 说明 |
|------|------|
| `autoquant/data_service.py` | 后台数据服务，提供HTTP API，支持跨进程数据共享 |

### 4.4 板块配置 (hot_sector_config.py)

```python
from autoquant.hot_sector_config import HOT_SECTOR_CONFIG, get_main_board_leaders

# 获取所有板块配置
print(HOT_SECTOR_CONFIG.keys())
# ['稀缺小金属', '有色金属', '半导体', 'AI算力', '光通信', 'PCB', '电网设备', '氦气', '新能源', '存储']

# 获取主板龙头股
leaders = get_main_board_leaders()
for code, info in leaders.items():
    print(f"{code}: {info['name']} ({info['sector']}-{info['sub_sector']})")
```

### 4.5 四层漏斗筛选 (dragon_filter.py)

```python
from autoquant.dragon_filter import DragonStockFilter

# 创建筛选器
filter = DragonStockFilter()

# 执行筛选
filtered_stocks, stats = filter.run_full_filter()

print(f"筛选结果: {len(filtered_stocks)} 只龙头股")
for stock in filtered_stocks:
    print(f"  {stock.symbol} {stock.name}")
```

### 4.6 板块热度排名 (SectorHotRanker.py)

```python
from autoquant.SectorHotRanker import SectorHotRanker

# 创建排名器
ranker = SectorHotRanker(end_date='20260614', lookback_days=60, rank_days=5)

# 获取热门板块
hot_sectors = ranker.get_top_sectors(n=10)
print(hot_sectors)
```

### 4.7 日志系统使用 (logger.py)

```python
from autoquant.logger import setup_logger, get_logger

# 初始化日志系统
setup_logger(log_level='DEBUG', log_file='autoquant.log')

# 获取日志实例
logger = get_logger(__name__)

# 记录日志
logger.debug("调试信息")
logger.info("普通信息")
logger.warning("警告信息")
logger.error("错误信息", exc_info=True)  # exc_info记录堆栈

# 异常捕获装饰器
from autoquant.logger import log_function_call

@log_function_call()
def my_function():
    # 函数代码
    pass
```

**日志文件位置**: `logs/autoquant.log`

**日志轮转**: 单个文件最大10MB，保留5个备份

### 4.8 数据服务使用 (data_service.py)

**启动服务**:
```bash
python -m autoquant.data_service
# 或
python autoquant/data_service.py
```

**服务地址**: `http://127.0.0.1:8888`

**API端点**:

| 端点 | 说明 | 参数 |
|------|------|------|
| `/health` | 健康检查 | 无 |
| `/status` | 服务状态 | 无 |
| `/sectors` | 获取所有板块 | 无 |
| `/sector` | 获取板块详情 | `name=板块名称` |
| `/subsectors` | 获取子板块 | `sector=板块名称` |
| `/leaders` | 获取龙头股 | `sector`, `sub_sector`, `main_board=true/false` |
| `/filter` | 执行筛选 | `main_board=true/false` |

**Python客户端**:
```python
from autoquant.data_service import DataServiceClient

client = DataServiceClient(host='127.0.0.1', port=8888)

# 检查服务状态
if client.is_service_running():
    print("服务运行中")
    
    # 获取板块列表
    sectors = client.get_sectors()
    print(sectors)
    
    # 获取龙头股
    leaders = client.get_leaders(main_board_only=True)
    print(leaders)
```

## 3. 热门板块结构

### AI硬件供应链主线
```
稀缺小金属(钨钼铌钒钛稀土)
    ↓
有色金属(锂铜铝)
    ↓
半导体(设备/设计/封测/国产替代)
    ↓
AI算力(国产算力/超算/GPU服务器)
    ↓
光通信(光模块/光芯片/铜缆)
    ↓
PCB(服务器PCB/HDI/IC载板)
    ↓
电网设备(特高压/储能)
    ↓
氦气(稀有气体)
    ↓
新能源(锂电/光伏/绿电)
    ↓
存储(HBM/国产存储)
```

### 板块详情

| 板块 | 子板块数 | 主板龙头股数 |
|------|---------|-------------|
| 稀缺小金属 | 6 | 30 |
| 有色金属 | 3 | 15 |
| 半导体 | 4 | 20 |
| AI算力 | 3 | 15 |
| 光通信 | 5 | 25 |
| PCB | 5 | 25 |
| 电网设备 | 5 | 25 |
| 氦气 | 2 | 10 |
| 新能源 | 5 | 25 |
| 存储 | 3 | 15 |
| **合计** | **41** | **81** |

## 5. 测试方法

### 5.1 测试龙头股筛选

```bash
# 测试筛选器
python test_filter_v2.py

# 输出示例:
# 筛选结果: 52 只龙头股
# 📊 光通信
#   📁 光模块
#     ✅ 002281.SZ 光迅科技
#     ✅ 603083.SH 剑桥科技
#     ✅ 000988.SZ 华工科技
```

### 5.2 测试板块配置

```bash
# 打印板块配置
python -c "from autoquant.hot_sector_config import print_sector_config; print_sector_config()"
```

### 5.3 编译exe

```bash
# 编译GUI版本 - 策略分析平台
pyinstaller run_gui.py --name AutoQuant --distpath dist --add-data "autoquant;autoquant" -w

# 编译命令行版本 - 龙头股筛选
pyinstaller run_screen.py --name AutoQuant-龙头股筛选 --distpath dist --add-data "autoquant;autoquant" -c

# 编译命令行版本 - AI因子研究框架
pyinstaller run_qlib.py --name AutoQuant-AI因子研究框架 --distpath dist --add-data "autoquant;autoquant" -c

# 编译命令行版本 - 量化分析系统
pyinstaller run_vnpy.py --name AutoQuant-量化分析系统 --distpath dist --add-data "autoquant;autoquant" -c
```

**依赖说明**:
- `AutoQuant-AI因子研究框架.exe` 需要安装 `pip install qlib`
- `AutoQuant-量化分析系统.exe` 需要安装 `pip install vnpy vnpy_ctp`

## 5. 文件结构

```
e:\workspace\AutoQuant\
├── autoquant/                    # 核心代码包
│   ├── hot_sector_config.py      # 板块配置
│   ├── dragon_filter.py          # 龙头股筛选器
│   ├── LeaderStockPool.py        # 股票池管理
│   ├── SectorHotRanker.py        # 板块排名
│   ├── logger.py                 # 日志系统
│   ├── data_service.py           # 数据服务(HTTP API)
│   ├── data.py                   # 数据加载
│   ├── strategy.py               # 策略
│   ├── backtest.py               # 回测
│   ├── risk.py                   # 风险管理
│   ├── gui/                      # GUI模块
│   │   └── app.py
│   ├── vnpy_integration.py       # vn.py集成
│   └── qlib_integration.py       # Qlib集成
├── data/                         # 数据目录
│   ├── 002281.SZ_光迅科技-光通信龙头.csv
│   ├── 002371.SZ_北方华创-半导体设备龙头.csv
│   └── ...
├── logs/                         # 日志目录
│   └── autoquant.log             # 日志文件(自动生成)
├── dist/                         # 编译输出目录
│   ├── AutoQuant-策略分析平台.exe
│   ├── AutoQuant-龙头股筛选.exe
│   ├── AutoQuant-AI因子研究框架.exe
│   └── AutoQuant-量化分析系统.exe
├── run_gui.py                    # GUI入口
├── run_screen.py                 # 命令行入口
├── run_qlib.py                   # Qlib因子研究入口
├── run_vnpy.py                   # vn.py量化分析入口
└── test_filter_v2.py             # 测试脚本
```

## 6. 运行要求

- Python 3.13+
- PyQt5
- pandas
- numpy
- yfinance
- matplotlib
- ta (技术分析)

## 7. 编译exe

已编译的exe位于 `dist/` 目录:

| exe文件 | 大小 | 说明 | 依赖 |
|---------|------|------|------|
| AutoQuant-策略分析平台.exe | ~175MB | GUI版本，支持AI对话 | 无 |
| AutoQuant-龙头股筛选.exe | ~184MB | 命令行版本，专注龙头股筛选 | 无 |
| AutoQuant-AI因子研究框架.exe | ~200MB | Qlib因子研究框架 | `pip install qlib` |
| AutoQuant-量化分析系统.exe | ~220MB | vn.py实盘交易终端 | `pip install vnpy vnpy_ctp` |

编译命令:
```bash
# GUI版本 - 策略分析平台
pyinstaller run_gui.py --name AutoQuant --distpath dist --add-data "autoquant;autoquant" -w

# 命令行版本 - 龙头股筛选
pyinstaller run_screen.py --name AutoQuant-龙头股筛选 --distpath dist --add-data "autoquant;autoquant" -c

# 命令行版本 - AI因子研究框架
pyinstaller run_qlib.py --name AutoQuant-AI因子研究框架 --distpath dist --add-data "autoquant;autoquant" -c

# 命令行版本 - 量化分析系统
pyinstaller run_vnpy.py --name AutoQuant-量化分析系统 --distpath dist --add-data "autoquant;autoquant" -c
```

## 8. 数据说明

数据文件存储在 `E:\workspace\AutoQuant\data\`，包含:
- A股主板龙头股历史数据 (2024-01-01 起)
- 美股科技龙头数据
- 板块热度排名数据

数据来源:
- AKShare (实时)
- Yahoo Finance (美股)
- 本地模拟数据 (当在线数据不可用时)

## 9. 机密文件（加密入库）

`ai_keys.properties`（腾讯云 secret_id/secret_key、COS secret_master_key、豆包 api_key）
与 `cloud_config.json`（云端同步配置）含真实凭证，**明文不入库**——仓库里只存密文：

| 明文（本地，已 gitignore） | 密文（入库） |
|---|---|
| `ai_keys.properties` | `ai_keys.properties.enc` |
| `cloud_config.json` | `cloud_config.json.enc` |

密文为 AES-256-GCM（带完整性校验），密钥由 scrypt 从口令派生，工具为 `quant_secrets.py`：

```bash
python quant_secrets.py status     # 明文/密文状态一览
python quant_secrets.py decrypt    # 换机器/重装后：密文 -> 明文（还原后程序照常读取）
python quant_secrets.py encrypt    # 改过凭证后：明文 -> 密文，再 git add *.enc 提交
python quant_secrets.py check      # 校验密文与当前明文是否一致
```

口令保存在 `.secret_pass`（已 gitignore，**必须离线备份**，丢失后密文不可恢复，
只能去火山/腾讯云控制台补发凭证）；也可用环境变量 `AQ_SECRET_PASSPHRASE` 覆盖。
