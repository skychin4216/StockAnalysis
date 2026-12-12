# 📥 Inbox 分析报告

- **文件**：`daemon_test.log`
- **类型**：log
- **处理时间**：`2026-09-15 09:13:58`

## 日志统计

- 总行数：10
- ERROR/Exception 行：4
- WARN 行：1
- INFO 行：4
- 时间范围：`2026-09-14 09:30:00` ~ `2026-09-14 10:00:00`

## 首条错误上下文

```
2026-09-14 09:35:22 WARN 指数同步慢：上证指数延迟 2.3s
2026-09-14 09:40:01 ERROR akshare 拉取失败：sh600011 - ConnectTimeout
2026-09-14 09:41:00 ERROR retry 1/3 sh600011 - ConnectionError
2026-09-14 09:42:00 ERROR retry 2/3 sh600011 - ConnectionError
2026-09-14 09:43:00 ERROR retry 3/3 sh600011 - ConnectionError
2026-09-14 09:43:01 CRITICAL 跳过 sh600011，标记 stale
2026-09-14 09:45:00 INFO 首次选股完成：10 只标的入账
```

## 错误行样本

```
2026-09-14 09:40:01 ERROR akshare 拉取失败：sh600011 - ConnectTimeout
2026-09-14 09:41:00 ERROR retry 1/3 sh600011 - ConnectionError
2026-09-14 09:42:00 ERROR retry 2/3 sh600011 - ConnectionError
2026-09-14 09:43:00 ERROR retry 3/3 sh600011 - ConnectionError
```