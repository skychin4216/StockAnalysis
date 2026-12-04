# `smalltools/cloud` — 云同步与远程控制

COS 上传下载、手机上行包、远程指令、APK 精选同步

- 脚本数：**10**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `apk_picks.py` | APK 选股 / 做T记录 → PC 台账（2026-09-25 新增） | `python smalltools/cloud/apk_picks.py` |
| `cloud_download.py` | 下载手机上传到腾讯云 COS 的数据包，供 PC 回溯对比 / 拟合优化 | `python smalltools/cloud/cloud_download.py` |
| `cloud_upload_db.py` | PC 市场库上传到腾讯云 COS（供 APK「设置 → 云端数据同步 → 下载行情库」使用） | `python smalltools/cloud/cloud_upload_db.py` |
| `cloud_upload_params.py` | PC 拟合参数回流：把 backtest_params.json 上传到腾讯云 COS | `python smalltools/cloud/cloud_upload_params.py` |
| `cos_utils.py` | 腾讯云 COS 签名 V5 + 上传/下载 工具（纯标准库，无第三方依赖） | —（库模块） |
| `remote_cmd.py` | APK 指令消费（2026-09-21 用户需求 · Q1/Q2） | `python smalltools/cloud/remote_cmd.py` |
| `sync_remote_picks.py` | 把远程当日选股推送并入 pc 精选(quant_auto) 持仓。 | `python smalltools/cloud/sync_remote_picks.py` |
| `upload_params_cos.py` | 上传拟合参数到 COS（2026-11-23）。 | `python smalltools/cloud/upload_params_cos.py` |
| `verify_cos_sign.py` | COS 签名 + 本地函数回归校验 | —（库模块） |
| `watchlist_sync.py` | APK 用户备选池 → PC 备选池 `data/picks/_watchlist.json` 单向同步（2026-11-19）。 | `python smalltools/cloud/watchlist_sync.py` |
