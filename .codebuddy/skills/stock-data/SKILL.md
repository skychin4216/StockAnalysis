---
name: stock-data
description: 查询 A 股行情与选股数据（离线 kline_store + 腾讯实时接口），并可在 CodeBuddy MCP 中作为工具调用。当用户问"查某只票近期走势/振幅体制/实时价/基本面"，或"按振幅体制筛选低位扩张启动的票"，或"关联 Wind/免费行情源做选股"时使用。
---

# stock-data 股票数据查询技能

本技能把项目已有的离线行情库（`data/kline_store.json`，688 只日K）与腾讯实时接口封装成
可复用命令行，既能在对话里直接跑，也可挂到 CodeBuddy 的 MCP（模型上下文协议）上成为
对话可调用的「工具」。

## 能力
- **kline**：近 N 日 OHLC 摘要 + 振幅体制判定（沉寂/收缩/扩张启动/高位活跃 + 价位 + 做T建议）
- **realtime**：腾讯实时价 / 涨跌幅（需联网）
- **fundamentals**：PE / PB / 营收% / 净利% / 总市值（腾讯，需联网）
- **screen**：按振幅体制全池筛选（低位 + 扩张启动 = 加分，死水 / 高位活跃 = 扣分）

## 直接在对话里用（无需 MCP）
所有能力由 `smalltools/_ask_data.py` 提供：

```bash
cd e:/Android/StockAnalysis
python smalltools/_ask_data.py kline 600519 --days 30
python smalltools/_ask_data.py realtime 600519,000001
python smalltools/_ask_data.py fundamentals 600519
python smalltools/_ask_data.py screen --grp 扩张启动 --zone 低位 --limit 20
```

## 挂到 CodeBuddy MCP（让对话直接「调用工具」而非跑命令）
1. 复制 `smalltools/mcp_stock_server.py`（纯 stdio JSON-RPC，不依赖 mcp 第三方包）。
2. 在 CodeBuddy → Settings → MCP → Add MCP，选 stdio，填入：
```json
{
  "mcpServers": {
    "stock-data": {
      "type": "stdio",
      "command": "python",
      "args": ["E:/Android/StockAnalysis/smalltools/mcp_stock_server.py"],
      "env": {"PYTHONIOENCODING": "utf-8"}
    }
  }
}
```
3. 状态变绿后，对话里直接说「用 stock-data 查 600519 的振幅体制」「筛选低位扩张启动的票」即可，
   Agent 会自动调用 `get_kline` / `screen_stocks` 等工具。

## 与 Wind / 免费源的关系
- **Wind**：机构付费终端，需 WindPy + 客户端账号，没有免费版。若有账号，可用 WindPy 把数据导出
  Excel/CSV 再并入 `data/kline_store.json`，或在 `_ask_data.py` 里加一个 `wind` 数据源分支。
- **免费替代**（项目已在用）：腾讯 qt.gtimg（实时/基本面）、东财 push2delay（板块资金流）、
  AkShare / Baostock / Tushare（更全，需 pip 安装，沙箱环境常被墙，本机可用）。
- 当前 server 以「离线 kline_store + 腾讯接口」为底座，已覆盖 90% 的对话式选股/行情需求。

## 注意事项
- 实时 / 基本面命令需要本机外网；CloudStudio 沙箱通常无外网，会返回友好错误而非崩溃。
- 振幅体制口径见 `docs/大盘环境与节日统计手册.md` §4.9（17.2 万窗口实证）。
