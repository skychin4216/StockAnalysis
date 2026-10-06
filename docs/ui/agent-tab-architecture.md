# 智能体 TAB 架构

> 最后更新：2026-10-06 | 代码位置：`ui/AgentTabFragment.kt`、`ui/AgentChatFragment.kt`、`ui/AgentListAdapter.kt`、`agent/`

---

## 一、入口层级

```
MainActivity Tab[1] 智能体
└── AgentTabFragment
    ├── 搜索框（按名称/描述/触发关键词过滤）
    ├── Agent 列表（按 usageCount 降序）
    ├── ➕ 创建智能体（btnAddAgent）
    └── Agent 对话页（AgentChatFragment，replace 到 layoutAgentChat）
        ├── 聊天
        ├── 设置（编辑 Agent）→ showEditDialog
        └── 返回（closeAgentChat）
```

## 二、页面结构

### 2.1 AgentTabFragment

| 元素 | 说明 |
|------|------|
| `rvAgentList` | RecyclerView + `AgentListAdapter`，点击项打开对话，长按/更多弹出 `AgentPopupMenu` |
| `etSearchAgent` | 搜索过滤（名称/描述/触发关键词） |
| `btnAddAgent` | 创建智能体，弹 `showCreateDialog` |
| 更多菜单 | 编辑 / 启用-禁用 / 删除 / 统计 |

- 空列表提示：`暂无智能体，点击创建`。
- 排序规则：`getAll().sortedByDescending { it.usageCount }`。

### 2.2 AgentChatFragment

- `AgentChatFragment.newInstance(agent)` 携带 Agent 打开对话。
- `onBackClick` → `closeAgentChat()`（MainActivity 返回键同样会优先关闭智能体对话页而非退出 App）。
- `onSettingsClick` → 编辑 Agent。

### 2.3 组合多选模式（🔗 组合）

点「🔗 组合」进入多选：每个智能体左侧出现勾选框，可多选后「运行组合 ▶」并行分析（见 `AgentComboChatFragment`）。

底部操作栏 `layoutComboBar`：

| 元素 | 说明 |
|------|------|
| `tvComboCount` | 已选 N 个智能体 |
| `btnComboDefault` | **默认组合**按钮（toggle 语义）：点击即填入 `DEFAULT_COMBO_IDS`（1-5 + D + F/卖水人）；**再次点击则清空**（替代原独立「清空」按钮，避免重复控件） |
| `btnComboRun` | 运行组合 ▶，进入 `AgentComboChatFragment` |

> ⚠️ 原「清空」按钮已移除（2026-10-06）：取消选择 = 再点一次「默认组合」即可，或手动逐个取消勾选。
> 进入方式：对话页**长摁** 🤖 智能体 → `AgentHostDialog(startCombo=true)` → 直接进本多选模式。

## 三、与 Agent 框架的联动

1. 用户点击 Agent → `agentManager.recordUsage(id)` 记录使用次数。
2. 对话消息经 `ChatRouter`（AgentRoute=AGENT_FRAMEWORK）→ `AgentChatService` → `ChatAgent.handleMessage()`。
3. `ChatAgent` 将用户的 `quickPrompt` 作为触发指令，按意图路由到 Orchestrator 执行（选股/风控/深度分析）。
4. AI 选股结果经 `AgentPickParser` 解析 → `AgentPick` → 策略/模拟交易优先使用。

## 四、相关文档

- [项目 Agent 架构](../agent/agent-architecture.md)
- [AI 对话框架](../agent/ai-conversation-framework.md)
