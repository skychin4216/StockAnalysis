# Alpha 智投 · 系统配置与运维部署手册

> 配套文档：
> - 《Alpha智投_自动交易_算法与架构设计.md》
> - 《Alpha智投_券商网关与风控引擎_实现模板.md》
> - 《Alpha智投_研究层算法与回测复盘_模块设计.md》
>
> 范围：本文件给出系统配置规范、运维部署方案、监控告警体系与灾备恢复流程。代码由你在外部实现。

---

## 1. 配置体系

### 1.1 配置分层

配置按三层隔离，避免开发、测试、生产环境互相污染：

| 层级 | 路径 | 内容 | 是否入库 |
|---|---|---|---|
| 系统配置 | `config/system.yaml` | 日志路径、线程池大小、超时时间 | 是 |
| 策略配置 | `config/strategy.yaml` | 因子权重、阈值、股票池、回测参数 | 是 |
| 环境配置 | `config/env/{dev,test,prod}.yaml` | 券商 API 地址、数据源地址、密钥引用 | 否（gitignore） |
| 密钥 | 环境变量 / KMS / Vault | API Key、Secret、资金账户密码 | 绝不入库 |

### 1.2 主配置示例

```yaml
# config/system.yaml
system:
  name: alpha_quant
  version: 1.0.0
  timezone: Asia/Shanghai
  trade_calendar: china  # 交易日历来源

logging:
  level: INFO
  dir: /var/log/alpha
  max_size_mb: 500
  retain_days: 90
  audit_dir: /var/log/alpha/audit
  # 审计日志禁止滚动覆盖，必须追加
  audit_append_only: true

thread_pool:
  research: 8         # 研究层并发数（多标的计算）
  gateway: 4           # 网关调用并发数
  data_fetch: 16       # 数据拉取并发数

timeout:
  broker_api: 5        # 券商接口超时（秒）
  data_source: 10      # 数据源超时（秒）
  reconcile: 30        # 对账周期（秒）
  heartbeat: 15        # 心跳间隔（秒）

# config/strategy.yaml
strategy:
  id: alpha_v1
  version: 1.0.0

  # 因子权重（会自动按 IC 动态调整，此处为初始值）
  weights:
    w_market: 0.20
    w_fundamental: 0.20
    w_theme: 0.15
    w_sentiment: 0.10
    w_capital: 0.25
    w_wyckoff: 0.10

  # 信号阈值
  thresholds:
    buy_score: 0.6         # 综合得分买点阈值
    sell_reversal: 0.3     # 信号反转卖点阈值
    hard_stop: -0.06       # 硬止损
    time_stop_days: 20     # 时间止损
    trailing_stop: 0.04    # 移动止盈回撤
    profit_take: 0.15      # 止盈目标

  # 仓位映射
  position:
    map:
      BULL_low:  { min: 0.60, max: 0.80, single: 0.15 }
      BULL_medium: { min: 0.50, max: 0.70, single: 0.12 }
      BULL_high: { min: 0.30, max: 0.50, single: 0.10 }
      RANGE_low: { min: 0.30, max: 0.50, single: 0.10 }
      RANGE_medium: { min: 0.20, max: 0.40, single: 0.08 }
      RANGE_high: { min: 0.10, max: 0.30, single: 0.05 }
      BEAR_low: { min: 0.10, max: 0.20, single: 0.05 }
      BEAR_medium: { min: 0.05, max: 0.15, single: 0.03 }
      BEAR_high: { min: 0.00, max: 0.05, single: 0.00 }

  # 股票池筛选
  universe:
    exclude:
      - ST
      - 退市风险
      - 审计非标
      - 业绩大幅下修
    market_cap_min: 5e9        # 最小市值 50 亿
    price_min: 5               # 最低股价 5 元
    suspension_check: true

  # 数据过期判定
  data_freshness:
    quote: 60                 # 行情 60 秒
    minute: 120               # 分钟数据 120 秒
    capital_flow: 86400       # 资金流 1 交易日
    financial: 86400          # 财报 1 交易日
    lhb: 86400                # 龙虎榜 1 交易日

  # 主题识别
  theme:
    min_score: 0.6            # 主题信号最低分
    valid_days:
      broker_report: 90       # 研报 1 季度
      news: 7                 # 新闻 1 周

  # 回测
  backtest:
    train_days: 252
    valid_days: 60
    step: 60
    commission: 0.002         # 双边千二
    targets:
      annual_return: 0.20
      sharpe: 2.0
      max_drawdown: -0.15
      win_rate: 0.50
      ic_mean: 0.05

# config/risk.yaml
risk:
  # 组合约束
  single_pos_limit: 0.15      # 单股 ≤ 15%
  industry_limit: 0.30        # 单行业 ≤ 30%
  theme_limit: 0.40           # 单主题 ≤ 40%
  max_correlation: 0.85       # 两两相关性上限
  max_cash_ratio: 0.95        # 最低持仓（防止空仓过度）

  # 熔断
  daily_loss_limit: 0.03      # 单日亏损 3% → cooldown
  single_loss_pause: 0.02     # 单笔亏损 2% → 暂停标的 1h
  consecutive_stops: 3        # 连续止损 3 笔 → 停止开仓
  data_stale_seconds: 300     # 数据过期 5min → 清仓转手动

  # 滑点
  slippage_warn: 0.003        # 滑点告警
  slippage_degrade: 0.005     # 滑点降级阈值
  slippage_window: 20         # 统计窗口

  # 价格合理性
  price_deviation: 0.02       # 下单价偏离最新价上限
  limit_buffer: 0.001         # 限价单缓冲

  # 委托管理
  pending_timeout: 180        # 未成交撤单（秒）
  max_retry: 0                # 超时后禁止重试
  max_pending_per_symbol: 3   # 单标的并发委托上限
```

### 1.3 配置加载与热更新

```python
class ConfigLoader:
    def __init__(self, base="config"):
        self.base = base
        self._cache = {}
        self._watch()

    def load(self, name: str) -> dict:
        """支持环境变量覆盖：${ENV:default}"""
        raw = self._read_yaml(f"{self.base}/{name}.yaml")
        return self._expand_env(raw)

    def _expand_env(self, obj):
        if isinstance(obj, str):
            if obj.startswith("${") and obj.endswith("}"):
                key, default = obj[2:-1].split(":")
                return os.environ.get(key, default)
            return obj
        if isinstance(obj, dict):
            return {k: self._expand_env(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self._expand_env(x) for x in obj]
        return obj

    def _watch(self):
        """文件变更自动重载，30 秒扫描一次"""
        ...

    def get(self, path: str, default=None):
        """点号路径取值：risk.single_pos_limit"""
        ...
```

---

## 2. 部署架构

### 2.1 物理部署拓扑

```
                    ┌──────────────┐
                    │   管理端 Web  │
                    └──────┬───────┘
                           │ HTTPS
              ┌────────────┴────────────┐
              │       Nginx 反向代理      │
              │   (TLS 终止 + 限流)       │
              └────┬───────────────┬─────┘
                   │               │
        ┌──────────┴────┐   ┌─────┴──────────┐
        │  主节点 (Active) │   │ 备节点 (Standby) │
        │  策略 + 风控     │   │  热备，状态 STOP   │
        │  网关            │   │  心跳检测         │
        └──────┬─────────┘   └────┬───────────┘
               │ 心跳               │ 心跳
               └────────┬──────────┘
                        │
            ┌───────────┼───────────────┐
            │           │               │
   ┌────────┴──┐ ┌─────┴─────┐ ┌──────┴─────┐
   │ 时序数据库  │ │ 关系数据库  │ │ 消息队列     │
   │ TDengine  │ │ PostgreSQL│ │ Redis Stream│
   │ (Level-2) │ │ (持仓/订单)│ │ (事件总线)   │
   └───────────┘ └───────────┘ └────────────┘
            │
   ┌────────┴────────┐
   │   券商 API 网关   │
   │  掘金 / vn.py /   │
   │  券商官方接口      │
   └─────────────────┘
```

### 2.2 进程划分

| 进程 | 职责 | 关键参数 | 是否可多实例 |
|---|---|---|---|
| `alpha-research` | 盘前研究、因子计算 | 8 核 16G | 否 |
| `alpha-decision` | 信号融合、买卖点判定 | 4 核 8G | 否 |
| `alpha-gateway` | 券商下单、回报 | 2 核 4G | 否（同一资金账户） |
| `alpha-risk` | 风控引擎 | 2 核 4G | 否 |
| `alpha-reconcile` | 对账巡检 | 1 核 2G | 否 |
| `alpha-review` | 收盘复盘 | 2 核 4G | 否 |
| `alpha-web` | 管理端 API | 2 核 4G | 是 |
| `alpha-alert` | 告警推送 | 1 核 1G | 是 |

> **关键**：`gateway` 与 `research` 必须物理隔离在不同进程甚至不同容器。一旦策略进程崩溃，网关进程继续运行并能响应撤单和风控，避免"策略崩了但委托还挂着"的事故。

### 2.3 Docker Compose 示例

```yaml
version: "3.9"

services:
  redis:
    image: redis:7-alpine
    restart: unless-stopped
    volumes: ["./data/redis:/data"]

  timescale:
    image: timescale/timescaledb:latest-pg15
    restart: unless-stopped
    environment:
      POSTGRES_PASSWORD: ${DB_PASSWORD}
    volumes: ["./data/pg:/var/lib/postgresql/data"]
    ports: ["127.0.0.1:5432:5432"]   # 仅本机访问

  alpha-research:
    build: ./services/research
    restart: unless-stopped
    depends_on: [redis, timescale]
    environment:
      - REDIS_URL=redis://redis:6379
      - DB_URL=postgresql://alpha:${DB_PASSWORD}@timescale:5432/alpha
    volumes:
      - ./config:/app/config:ro
      - ./logs:/app/logs
    deploy:
      resources:
        limits: { cpus: "8.0", memory: 16G }

  alpha-gateway:
    build: ./services/gateway
    restart: unless-stopped
    depends_on: [redis, alpha-risk]
    environment:
      - BROKER_API_KEY=${BROKER_API_KEY}
      - BROKER_API_SECRET=${BROKER_API_SECRET}
    volumes:
      - ./config:/app/config:ro
      - ./logs:/app/logs
    network_mode: host   # 直连券商，绕过代理

  alpha-risk:
    build: ./services/risk
    restart: unless-stopped
    depends_on: [redis]
    volumes:
      - ./config:/app/config:ro
      - ./logs:/app/logs

  alpha-web:
    build: ./services/web
    restart: unless-stopped
    depends_on: [redis]
    ports: ["127.0.0.1:8080:8080"]   # 仅本机，前置 Nginx
    volumes:
      - ./config:/app/config:ro

  nginx:
    image: nginx:alpine
    restart: unless-stopped
    ports: ["443:443"]
    volumes:
      - ./config/nginx:/etc/nginx/conf.d:ro
      - ./certs:/etc/nginx/certs:ro
```

### 2.4 Nginx 关键配置

```nginx
upstream alpha_web {
    server 127.0.0.1:8080;
    keepalive 32;
}

server {
    listen 443 ssl http2;
    server_name alpha.your-domain.com;

    ssl_certificate     /etc/nginx/certs/fullchain.pem;
    ssl_certificate_key /etc/nginx/certs/privkey.pem;

    # 限流：每 IP 每秒 10 请求
    limit_req_zone $binary_remote_addr zone=api:10m rate=10r/s;
    limit_req zone=api burst=20 nodelay;

    # 禁止敏感路径外网访问
    location ~ ^/(audit|config|internal) {
        deny all;
    }

    location / {
        proxy_pass http://alpha_web;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_read_timeout 60s;
    }

    # 下单接口单独限速
    location /api/v1/orders {
        limit_req zone=api burst=5 nodelay;
        proxy_pass http://alpha_web;
    }
}
```

---

## 3. 运维要点

### 3.1 启动顺序

```bash
#!/bin/bash
# scripts/start.sh —— 严格按顺序启动
set -e

log() { echo "[$(date '+%H:%M:%S')] $*"; }

log "1/6 检查配置"
python -c "from config.loader import ConfigLoader; ConfigLoader().validate()"

log "2/6 校验券商连接"
python -m alpha.gateway.health --dry-run

log "3/6 对账（与券商核对持仓与委托）"
python -m alpha.reconcile.full

log "4/6 盘前研究预热"
python -m alpha.research.warmup &
WARMUP_PID=$!
sleep 60; kill -0 $WARMUP_PID 2>/dev/null && log "预热进行中..." || wait $WARMUP_PID

log "5/6 启动依赖服务"
docker compose up -d redis timescale

log "6/6 启动应用服务"
docker compose up -d alpha-risk alpha-gateway alpha-research alpha-decision

log "启动完成，等待 09:25 信号扫描"
```

### 3.2 交易日时序与 Cron

```cron
# /etc/cron.d/alpha
30 8   * * 1-5  alpha  cd /opt/alpha && python -m alpha.research.warmup >> /var/log/alpha/cron.log 2>&1
15 9   * * 1-5  alpha  cd /opt/alpha && python -m alpha.account.reconcile >> /var/log/alpha/cron.log 2>&1
25 9   * * 1-5  alpha  cd /opt/alpha && python -m alpha.decision.scan --open >> /var/log/alpha/cron.log 2>&1
30 15  * * 1-5  alpha  cd /opt/alpha && python -m alpha.review.daily >> /var/log/alpha/cron.log 2>&1
0  16  * * 1-5  alpha  cd /opt/alpha && python -m alpha.backup.full >> /var/log/alpha/cron.log 2>&1
0  2   * * *    alpha  cd /opt/alpha && python -m alpha.cleanup.old_logs --keep-days 90 >> /var/log/alpha/cron.log 2>&1
```

### 3.3 健康检查

```python
class HealthCheck:
    CHECKS = ["broker", "data_source", "redis", "database", "disk", "memory"]

    def run(self) -> dict:
        result = {"status": "OK", "checks": {}, "ts": datetime.now()}
        for name in self.CHECKS:
            fn = getattr(self, f"_check_{name}")
            try:
                ok, msg = fn()
                result["checks"][name] = {"ok": ok, "msg": msg}
                if not ok:
                    result["status"] = "DEGRADED"
            except Exception as e:
                result["checks"][name] = {"ok": False, "msg": str(e)}
                result["status"] = "DEGRADED"
        return result

    def _check_broker(self):
        return self.gateway.ping(timeout=5)

    def _check_data_source(self):
        lag = self.data_source.lag_seconds()
        if lag > 300:
            return False, f"数据延迟 {lag}s"
        return True, f"延迟 {lag}s"

    def _check_disk(self):
        usage = psutil.disk_usage("/var/log/alpha").percent
        if usage > 90:
            return False, f"磁盘使用率 {usage}%"
        return True, f"{usage}%"

    def _check_memory(self):
        mem = psutil.virtual_memory().percent
        if mem > 90:
            return False, f"内存 {mem}%"
        return True, f"{mem}%"
```

### 3.4 关键运维命令

```bash
# 查看系统状态
alpha-cli status

# 查看当日委托与持仓
alpha-cli orders today
alpha-cli positions

# 紧急停止（立即停止所有开仓，允许平仓）
alpha-cli emergency-stop --reason "手动触发"

# 熔断恢复（需人工确认）
alpha-cli cooldown-resume --otp $OTP

# 策略版本切换（滚动，旧信号自动失效）
alpha-cli strategy switch --version 1.0.4

# 对账（与券商核对）
alpha-cli reconcile --full

# 查看风控拦截记录
alpha-cli risk log --date 2026-09-24

# 查看因子贡献度
alpha-cli factor contribution --days 60

# 备份
alpha-cli backup create --tag pre_deploy
alpha-cli backup list
alpha-cli backup restore --tag pre_deploy --confirm
```

---

## 4. 监控告警体系

### 4.1 监控指标清单

| 指标 | 类型 | 告警阈值 | 级别 |
|---|---|---|---|
| 进程存活 | 心跳 | 缺失 45 秒 | P0 |
| 券商连接 | 连通性 | 连续 3 次失败 | P0 |
| 数据延迟 | 秒 | > 300 秒 | P0 |
| 未成交委托 | 数量 | 单标的 > 3 笔 | P1 |
| 滑点 | 比例 | 连续 3 笔 > 0.3% | P1 |
| 撤单率 | 比例 | 日累计 > 20% | P1 |
| 单日亏损 | 比例 | > 3% | P0 |
| 连续止损 | 次数 | ≥ 3 次 | P0 |
| 策略信号量 | 数量 | 盘前 < 预期 50% | P1 |
| 因子 IC | 比例 | 近 20 日 < 0 | P2 |
| 磁盘使用率 | 比例 | > 90% | P1 |
| 内存使用率 | 比例 | > 90% | P1 |
| 对账差异 | 股数 | ≠ 0 | P0 |
| 审计日志写入 | 心跳 | 缺失 5 分钟 | P1 |

### 4.2 告警分级与响应

| 级别 | 定义 | 通知方式 | 响应时限 | 升级路径 |
|---|---|---|---|---|
| P0 | 资金风险、数据中断、进程崩溃 | 电话 + 短信 + 群消息 | 5 分钟 | 30 分钟未响应 → 上级 |
| P1 | 执行质量下降、风控事件 | 短信 + 群消息 | 30 分钟 | 2 小时未响应 → P0 |
| P2 | 策略效果衰减、配置异常 | 群消息 | 当日 | 无 |
| P3 | 常规提示 | 日报汇总 | 不要求 | 无 |

### 4.3 告警推送模板

```python
ALERT_TEMPLATES = {
    "PROCESS_DOWN": """
🚨 [P0] 进程崩溃
服务：{service}
时间：{ts}
最后心跳：{last_heartbeat}
自动恢复：{auto_restart}
操作：请立即检查并决定是否停止当日交易
""",
    "BROKER_TIMEOUT": """
🚨 [P0] 券商连接超时
连续失败：{count} 次
最后成功：{last_success}
影响：下单通道中断，持仓无法管理
操作：确认网络；超时委托转入人工介入队列，禁止自动重试
""",
    "DATA_STALE": """
🚨 [P0] 数据源延迟超限
数据项：{item}
延迟：{lag} 秒（阈值 300 秒）
操作：触发清仓转手动流程
""",
    "CIRCUIT_OPEN": """
⚠️ [P0] 风控熔断已触发
类型：{breach_type}
当前值：{value}
动作：停止开仓，仅允许平仓
恢复：需人工确认 + OTP 验证
""",
    "RECONCILE_DIFF": """
🚨 [P0] 持仓对账差异
标的：{symbol}
本地：{local} 股
券商：{broker} 股
差异：{diff} 股
操作：立即以券商数据为准强制同步
""",
    "SLIPPAGE_WARN": """
⚠️ [P1] 滑点连续超标
近 {window} 笔平均滑点：{avg_slippage:.4%}
动作：切换限价单，仓位减半
""",
    "FACTOR_IC_LOW": """
ℹ️ [P2] 因子 IC 衰减
因子：{factor}
近 20 日 IC：{ic:.4f}
建议：权重临时归零，等待下一轮校准
""",
}
```

### 4.4 Prometheus 指标暴露示例

```python
from prometheus_client import Counter, Gauge, Histogram, start_http_server

# 指标定义
ORDERS_TOTAL = Counter("alpha_orders_total", "总委托数", ["side", "status"])
FILLS_TOTAL = Counter("alpha_fills_total", "总成交数", ["side"])
SLIPPAGE = Histogram("alpha_slippage", "滑点分布", buckets=[0, 0.001, 0.003, 0.005, 0.01])
POSITION_VALUE = Gauge("alpha_position_value", "持仓市值", ["symbol"])
DAILY_PNL = Gauge("alpha_daily_pnl", "当日盈亏")
DATA_LAG = Gauge("alpha_data_lag_seconds", "数据延迟秒数", ["source"])
FACTOR_IC = Gauge("alpha_factor_ic", "因子 IC", ["factor"])
STRATEGY_SIGNALS = Gauge("alpha_strategy_signals", "当日信号数", ["action"])

# 在关键位置埋点
def on_order(resp):
    ORDERS_TOTAL.labels(side=resp.side, status=resp.status).inc()

def on_fill(fill):
    FILLS_TOTAL.labels(side=fill.side).inc()
    SLIPPAGE.observe(abs(fill.slippage))
```

### 4.5 Grafana 看板建议

建议配置 4 个 Dashboard：

1. **实时交易看板**：持仓市值、当日盈亏、信号数、委托状态、滑点实时值
2. **风控看板**：组合约束使用率、熔断状态、连续止损次数、数据延迟
3. **策略效果看板**：各因子 IC 趋势、信号命中率、主题归因、滚动夏普
4. **系统资源看板**：CPU/内存/磁盘、进程存活、队列堆积、对账差异

---

## 5. 灾备与恢复

### 5.1 双机热备

```python
class HAHandler:
    def __init__(self, role="standby"):
        self.role = role           # active / standby
        self.state = "STOP"        # 备机默认 STOP，绝不自动交易
        self.heartbeat_miss = 0

    def heartbeat(self):
        """每秒发送，连续 15 秒缺失判定为主节点失联"""
        try:
            resp = requests.get(f"{self.peer}/health", timeout=3)
            self.heartbeat_miss = 0
        except:
            self.heartbeat_miss += 1

        if self.heartbeat_miss >= 15 and self.role == "standby":
            self._initiate_failover()

    def _initiate_failover(self):
        """
        故障转移流程：
        1. 确认主节点进程不存在（防止脑裂）
        2. 与券商核对当前持仓与委托
        3. 撤掉所有未成交委托
        4. 转为人工介入模式，不自动开仓
        5. 发送 P0 告警
        """
        if not self._confirm_peer_down():
            log("疑似脑裂，放弃切换")
            return

        self.role = "active"
        self.state = "MANUAL"   # 切换到人工模式，不自动开仓

        self.gateway.reconcile_with_broker()
        self.gateway.cancel_all_pending()
        self.alert.p0("主节点失联，已切换备机，当前为人工介入模式")
```

### 5.2 防脑裂

```python
def _confirm_peer_down(self) -> bool:
    """多重确认，避免网络抖动误切换"""
    checks = [
        self._ping_host(),                      # ICMP
        self._check_tcp_port(),                  # 端口探测
        self._check_broker_session_alive(),      # 券商会话是否仍被占用
        self._check_shared_lock(),               # 分布式锁
    ]
    return all(checks)
```

### 5.3 备份策略

| 数据 | 频率 | 保留 | 存储 | 加密 |
|---|---|---|---|---|
| 审计日志 | 每日 | 永久 | 对象存储（多副本） | 是 |
| 时序数据（Level-2） | 每日 | 3 年 | 冷热分层 | 是 |
| 关系数据库 | 每日全量 + 每小时增量 | 1 年 | 本地 + 异地 | 是 |
| 配置文件 | 每次变更 | 永久（git） | Git + 对象存储 | 否（不含密钥） |
| 策略版本 | 每次发布 | 永久 | Git + 制品库 | 否 |

### 5.4 恢复演练清单（每月一次）

```bash
#!/bin/bash
# scripts/dr_drill.sh
echo "=== 灾备演练开始 ==="

echo "1. 模拟主节点宕机"
ssh alpha-prod-01 "systemctl stop alpha-*"

echo "2. 验证备机切换"
sleep 20
curl -s http://alpha-prod-02:8080/health | jq '.role'

echo "3. 验证备机状态为 MANUAL（不自动开仓）"
curl -s http://alpha-prod-02:8080/state | jq '.state'

echo "4. 验证持仓对账一致"
alpha-cli reconcile --full

echo "5. 模拟数据恢复"
alpha-cli backup restore --tag latest --confirm

echo "6. 回放当日信号，验证可复现"
alpha-cli replay --date $(date -d yesterday +%F)

echo "7. 恢复主节点"
ssh alpha-prod-01 "systemctl start alpha-risk alpha-gateway"
sleep 30

echo "8. 验证主备角色回归"
curl -s http://alpha-prod-01:8080/health | jq '.role'
curl -s http://alpha-prod-02:8080/health | jq '.role'

echo "=== 灾备演练结束 ==="
```

### 5.5 RTO / RPO 目标

| 场景 | RTO | RPO | 说明 |
|---|---|---|---|
| 进程崩溃 | 30 秒 | 0 | 自动重启，状态从 Redis 恢复 |
| 主机宕机 | 5 分钟 | 0 | 备机接管，人工介入模式 |
| 券商 API 故障 | 即时 | 0 | 委托转人工，持仓冻结 |
| 数据文件损坏 | 1 小时 | 24 小时 | 从备份恢复 |
| 误下单 | 30 秒 | 0 | 紧急撤单 + 对冲 |

---

## 6. 安全规范

### 6.1 密钥管理

```yaml
# 禁止出现的写法
broker:
  api_key: "ak_1234567890"     # ❌ 明文密钥

# 正确写法
broker:
  api_key: ${BROKER_API_KEY}   # ✅ 环境变量
  # 或
  api_key_ref: vault://alpha/broker/api_key  # ✅ KMS / Vault
```

- 密钥存 KMS（腾讯云 KMS / Vault / AWS Secrets Manager）
- 密钥按环境隔离，开发与生产绝对不共用
- 定期轮换，建议 90 天一次
- 离职人员权限即时回收
- 资金账户密码不得出现在任何配置或日志中

### 6.2 最小权限

| 服务 | 券商权限 | 数据库权限 | 文件系统 |
|---|---|---|---|
| 网关 | 交易 + 查询 | 读写订单表 | 仅日志目录写 |
| 风控 | 无 | 只读 | 仅日志目录写 |
| 研究 | 无 | 只读 | 仅日志目录写 |
| Web | 无 | 只读 | 无 |
| 对账 | 查询 | 只读 | 仅日志目录写 |

### 6.3 审计要求

- 所有写入操作全量留痕，含操作人、时间、参数、结果
- 审计日志**只追加不可修改**，文件权限 600
- 每日生成 SHA-256 链式摘要，异地存储
- 密钥使用记录单独审计
- 策略版本变更需双人审批（代码 review + 配置审批）

### 6.4 网络安全

```yaml
# 防火墙规则（iptables / 安全组）
rules:
  - { direction: out, port: 443, to: "broker.example.com", desc: "券商 API" }
  - { direction: out, port: 443, to: "data.example.com", desc: "数据源" }
  - { direction: out, port: 6379, to: "127.0.0.1", desc: "本地 Redis" }
  - { direction: in, port: 443, from: "办公网网段", desc: "管理端 HTTPS" }
  - { direction: in, port: 22, from: "堡垒机", desc: "SSH" }
  # 默认拒绝所有其他入站
  - { direction: in, action: DENY, all: true }
```

- 管理端只允许从办公网或堡垒机访问
- 券商 API 使用专线或固定 IP，禁止走公网代理
- 所有对外接口启用 mTLS
- 定期漏洞扫描与渗透测试

---

## 7. 日志规范

### 7.1 日志分级

```python
import logging

logger = logging.getLogger("alpha")

# DEBUG：因子原始值、中间计算结果（仅排查时开启）
logger.debug("Gravity factor raw: BFI=%.4f Siphon=%.4f", bfi, siphon)

# INFO：正常流程节点
logger.info("Order submitted: key=%s order_id=%s", key, order_id)

# WARNING：可自愈的异常
logger.warning("Data source retry: %s attempt=%d", source, attempt)

# ERROR：需要关注的错误
logger.error("Broker API error: %s code=%s", e, e.code)

# CRITICAL：资金相关、必须立即处理
logger.critical("Reconcile mismatch: symbol=%s local=%d broker=%d", s, l, b)
```

### 7.2 日志格式

```json
{
  "ts": "2026-09-24T09:31:02.123+08:00",
  "level": "INFO",
  "service": "alpha-gateway",
  "trace_id": "7b3a1c8e-9f2d-4e5a-8b6c-1d2e3f4a5b6c",
  "event": "ORDER_SUBMITTED",
  "strategy_id": "alpha_v1",
  "strategy_version": "1.0.3",
  "symbol": "300750",
  "side": "BUY",
  "order_id": "B20260924000042",
  "idempotency_key": "alpha_v1_300750_20260924_0042",
  "msg": "委托已提交"
}
```

- 全链路 `trace_id` 贯穿：从信号生成到成交回报
- 时间戳统一 ISO 8601 + 时区
- 结构化 JSON，禁止纯文本拼接
- 敏感字段脱敏：账号、金额、密钥

### 7.3 日志切分与归档

```yaml
logrotate:
  alpha:
    path: /var/log/alpha/*.log
    rotate: 90
    daily: true
    compress: true
    delaycompress: true
    copytruncate: true
    size: 500M

  audit:
    path: /var/log/alpha/audit/*.log
    rotate: never        # 审计日志不轮转，按日期新开文件
    daily: true
    compress: false      # 不压缩，便于实时读取
```

---

## 8. 版本与变更管理

### 8.1 策略版本规范

```
alpha_v1.0.3
││││││└─ 补丁：修复类变更（不改变信号逻辑）
│││└─── 次版本：因子/阈值微调
│└───── 主版本：架构级变更（需充分回测）
└────── 策略名
```

- 主/次版本变更必须回测通过才允许上线
- 补丁版本可热更新，主/次版本需重启服务
- 版本号写入每笔委托的 `strategy_version` 字段
- 旧版本信号在新版本上线后**自动失效**，避免混用

### 8.2 上线流程

```
代码提交 → Code Review → 单元测试 → 回测验证 → 测试环境 → 预发对账 → 灰度 → 全量
                                                                              │
                                                                    任一环节失败 → 回滚
```

灰度策略：

1. 先用**模拟盘**跑 5 个交易日
2. 再用**实盘 10% 资金**跑 10 个交易日
3. 验证：无重复下单、无数据延迟事故、滑点在阈值内
4. 最后全量放开

### 8.3 回滚方案

```bash
#!/bin/bash
# scripts/rollback.sh <version>
VERSION=$1

# 1. 停止接收新信号
alpha-cli signal pause

# 2. 等待在途委托完成或撤销
alpha-cli orders wait --timeout 60

# 3. 切换策略版本（信号自动失效）
alpha-cli strategy switch --version $VERSION

# 4. 验证
alpha-cli health check
alpha-cli orders today

# 5. 恢复信号
alpha-cli signal resume
```

---

## 9. 容量规划

### 9.1 数据量估算

| 数据类型 | 单日数据量（单标的） | 3000 标的年数据量 | 保留期 | 总需求 |
|---|---|---|---|---|
| Level-2 逐笔 | 200 万行 / 80MB | 240GB/日 | 3 年 | ~260TB |
| 分钟 K 线 | 240 行 / 20KB | 72MB/日 | 5 年 | ~130GB |
| 日 K 线 | 1 行 / 0.2KB | 0.6MB/日 | 10 年 | ~2GB |
| 财报 | 1 份 / 5MB | 30MB/季 | 永久 | ~10GB |
| 研报/新闻 | 100 条 / 2MB | 300MB/日 | 3 年 | ~330GB |
| 审计日志 | 1 万行 / 5MB | 15MB/日 | 永久 | ~5GB |

### 9.2 硬件建议

| 场景 | CPU | 内存 | 磁盘 | 网络 |
|---|---|---|---|---|
| 开发测试 | 8 核 | 16G | 500G SSD | 100Mbps |
| 小规模（500 标的） | 16 核 | 64G | 2T NVMe | 1Gbps |
| 生产（3000 标的） | 32 核 | 128G | 10T NVMe + 对象存储 | 10Gbps |

### 9.3 性能瓶颈与优化

| 瓶颈 | 现象 | 优化手段 |
|---|---|---|
| Level-2 写入 | 磁盘 IO 打满 | 按标的分片 + 批量写入 |
| 因子计算 | CPU 100% | 向量化（NumPy）、多进程 |
| 券商接口 | 限流 429 | 令牌桶限速、请求合并 |
| 内存增长 | OOM Kill | 数据按时间窗口加载、及时释放 |
| 对账慢 | 锁等待 | 读写分离、快照隔离 |

---

## 10. 常见问题排查

| 现象 | 排查方向 | 处置 |
|---|---|---|
| 委托超时频发 | 网络 / 券商限流 | 检查专线，降频 |
| 滑点突然变大 | 流动性 / 大单冲击 | 切换限价单，降仓位 |
| 信号量骤降 | 数据缺失 / 阈值漂移 | 查数据源，降权旧因子 |
| 重复下单 | 幂等键失效 / 重试逻辑 | 立即停策略，排查键存储 |
| 持仓对账差异 | 手工操作 / 除权除息 | 以券商为准同步 |
| 因子 IC 转负 | 市场环境变化 | 权重归零，等待再训练 |
| 备机误切换 | 网络抖动 | 加固确认逻辑，加仲裁节点 |
| 审计日志写满磁盘 | 轮转策略错误 | 审计日志单独挂载大磁盘 |

---

## 11. 检查清单（上线前必读）

- [ ] 券商 API 连通性测试通过，含超时场景
- [ ] 幂等键存储可用，重复投递返回原结果
- [ ] 风控六条硬规则全部验证（含边界值）
- [ ] 熔断四级全部触发测试
- [ ] 对账差异处理流程演练
- [ ] 模拟盘运行 ≥ 5 个交易日无事故
- [ ] 小资金实盘 ≥ 10 个交易日无重复下单
- [ ] 主备切换演练通过（含防脑裂）
- [ ] 灾备恢复演练通过（RTO/RPO 达标）
- [ ] 告警通道验证（电话/短信/群消息）
- [ ] 密钥无明文，全走 KMS / 环境变量
- [ ] 审计日志可写、不可改、链式摘要正常
- [ ] 防火墙规则最小化，仅开放必要端口
- [ ] 每日备份成功，恢复演练通过
- [ ] 配置中心可用，热更新不影响在途订单
- [ ] Grafana 看板数据完整
- [ ] 文档版本与实际代码一致

---

> **免责声明**：本手册为系统设计与运维参考，不构成投资建议。实盘自动交易存在重大资金风险，上线前务必充分测试与压力验证。投资有风险，决策需谨慎。



参考 deepseek :
# Alpha 智投量化交易系统 — 主力行为识别与自动交易模型 v1.0

> 生成日期：2026-09-24
> 适用平台：A股（亦可扩展至港股、美股）
> 数据粒度：分钟级 / Level-2 逐笔
> 文档性质：可下载的完整模型设计文档


## 一、系统概述

本系统以“主力行为识别”为核心信号源，融合**大盘状态判断、新闻情绪分析、分时量价形态识别、回溯拟合验证**四大模块，输出**买卖点信号**及**买卖时间预测**，并驱动自动交易执行。

系统的底层假设：主力（具有一致行动意愿的大体量资金）在吸筹、洗盘、拉升、出货各阶段，必然在量价数据上留下可量化的痕迹。通过将这些痕迹转化为可计算的因子信号，即可实现自动化识别与交易。


## 二、核心信号因子体系

### 2.1 主力行为识别因子

#### 因子一：引力场因子（主力资金流向强度）

**逻辑**：主买成交量反映买方主动进攻意愿，主卖成交量反映卖方抛压。单纯总成交量无法区分买卖意图，必须引入主买/主卖数据进行因子计算。

**计算公式**：

**主买成交特异性因子**：
\[
\text{BFI}_t = \frac{\text{主买成交量}_t}{\text{总成交量}_t} \times \text{日内主买时刻数}_t
\]

**虹吸效应因子**：
\[
\text{Siphon}_t = \frac{\text{主卖成交量}_t}{\text{总成交量}_t} \times \text{价格偏离度}_t
\]

**合成**：
\[
\text{Gravity}_t = z(\text{BFI}_t) + z(-\text{Siphon}_t)
\]

> 依据民生证券研报，该因子IC均值8.39%，Rank IC 11.14%，多空年化收益42.30%。

#### 因子二：聪明钱因子（Smart Money）

**逻辑**：具备信息优势的交易者会在特定时刻以较小成交量产生较大价格冲击，这些时刻的成交均价与全天均价的偏离度，反映了聪明钱的交易方向。

**聪明度指标**：
\[
S_t = \frac{R_t}{V_t^{0.25}}
\]

其中 \( R_t \) 为分钟收益率，\( V_t \) 为分钟成交量。高 \( S_t \) 意味着小成交量下产生了大价格冲击。

**因子值**：
\[
Q = \frac{\text{VWAP}(\text{高}S_t\text{时刻})}{\text{VWAP}(\text{全天})}
\]

**AI增强版本**：引入前后收益差（Smart_PriceImpact）和前后成交量比（Smart_VolDecay），合成后RankIC为-6.24%，多空年化收益17.49%。

#### 因子三：主力波动率因子（分时状态分类）

**逻辑**：基于日内1分钟频价格和成交量，将每个分钟划分为四种状态：

| 状态 | 定义 | 对应主力行为 |
|:---|:---|:---|
| 放量上涨 | 成交量 > 前区间末分钟量，价格涨 | 拉升 |
| 缩量上涨 | 成交量 < 前区间末分钟量，价格涨 | 锁仓拉升 |
| 放量下跌 | 成交量 > 前区间末分钟量，价格跌 | 出货 |
| 缩量下跌 | 成交量 < 前区间末分钟量，价格跌 | 洗盘/吸筹 |

**主力波动率**：
\[
\text{SmartVol} = \sigma(\text{放量上涨次数}， \text{放量下跌次数})
\]

放量上涨和放量持续上涨状态与主力拉升行为相关性最高；放量下跌和放量持续下跌状态更代表主力出货行为。

### 2.2 大盘状态因子

采用**五维打分体系**判断大盘状态：

| 维度 | 指标 | 信号方向 |
|:---|:---|:---|
| 价格 | 指数偏离20日均线百分比 | 偏离度越高，超买风险越大 |
| 量能 | 两市成交额/20日均值 | 放量突破 = 多头；缩量反弹 = 空头 |
| 趋势 | MACD柱 + ADX | 趋势强度 |
| 波动 | 20日已实现波动率 | 波动率骤升 = 风险信号 |
| 拥挤 | 融资余额变化率 + 换手率 | 拥挤度过高 = 反转风险 |

**大盘状态输出**：`BULL` / `BEAR` / `RANGE`（趋势/震荡二分法可参考zig-zag算法加断点修正）


## 三、主力行为识别引擎

### 3.1 威科夫概率云模型

将威科夫理论中的吸筹/派发五阶段量化为可计算状态机：

**吸筹五阶段**：
1. PS（Preliminary Support）→ 初步支撑
2. SC（Selling Climax）→ 卖出高潮
3. AR（Automatic Rally）→ 自动反弹
4. ST（Secondary Test）→ 二次测试
5. Spring / Test → 弹簧效应/最终测试

**派发五阶段**：
1. PSY（Preliminary Supply）→ 初步供给
2. BC（Buying Climax）→ 买入高潮
3. AR（Automatic Reaction）→ 自动回撤
4. ST（Secondary Test）→ 二次测试
5. UTAD（Upthrust After Distribution）→ 派发后上冲

**量化实现**：采用“似然度”将每根K线的形态识别为叠加态，通过概率坍缩确定最可能的事件形态，形成事件形态时序关系向量。
数值映射方法（WSO）在2010-2024年6月费后年化收益16.78%，规律统计方法（WSS）可达25.04%。

### 3.2 分时行为判定规则

结合分时量价数据，实时判定主力当前行为：

| 判定信号 | 吸筹 | 洗盘 | 拉升 | 出货 |
|:---|:---|:---|:---|:---|
| 成交量 | 温和放大，AD持续上升但价格横盘 | 阶段性萎缩 | 量价齐升，突破时放量 | 放量滞涨/量价背离 |
| 价格 | 底部横盘或缓慢抬升 | 窄幅震荡（<5%） | 快速脱离成本区 | 高位反复 |
| 大单净流入 | 持续正值 | 震荡但OBV向上 | 强劲正值 | 大单净流出 |
| 筹码分布 | 单峰密集，峰值在下方 | 双峰真空带 | 低位锁仓 | 高位密集峰形成 |

> 参考 FinClaw 开源项目的核心指标体系：大单净流入占比 >5% 为强流入，<-5% 为强流出；OBV与价格背离（价跌量增）为吸筹信号；AD持续上升但价格横盘 → 主力吸筹。


## 四、买卖点预测与时间预测

### 4.1 机器学习买卖点预测

**模型架构**：采用集成学习，融合 LightGBM（截面数据优势）和 pegformer（时间序列捕捉能力）。

**输入特征**（分钟频，过去240个5分钟数据）：
- 高开低收 + 成交量（6个指标）
- 聪明钱因子、主力波动率、引力场因子
- 大盘状态得分

**输出**：未来5分钟至当日收盘的收益率预测。

**参考绩效**：中信建投分钟因子模型在千2交易成本下实现年化超额收益64.15%，夏普比率3.53，预测因子IC均值0.087。

### 4.2 强化学习择时信号

以 **DDQN（Double Deep Q-Network）** 为核心模型，采用10分钟频量价数据，目标是在各时间节点输出买入/卖出/继续持有/继续空仓信号。

**状态空间**：`(价格序列, 成交量序列, 持仓状态, 大盘状态得分)`

**动作空间**：`{Buy, Sell, Hold, Flat}`

**奖励函数**：
\[
R_t = \text{持仓收益}_t - \lambda \cdot \text{交易成本}_t - \gamma \cdot \text{风险惩罚}_t
\]

**回测表现**：DDQN策略胜率51.6%，期末累计收益跑赢基准10.9%。强化学习信号平均多空收益0.34%，14:00-15:00胜率最高。

### 4.3 买卖时间预测

基于A股日内模式的统计规律：

| 时段 | 特征 | 最佳操作 |
|:---|:---|:---|
| 9:30-10:00 | 开盘拉升最迅猛 | 适合卖出（若已持仓） |
| 10:00-11:30 | 稳步上升趋势 | 适合买入（若信号确认） |
| 13:00-14:00 | 震荡下行 | 观望/减仓 |
| 14:00-15:00 | 尾盘拉升，胜率最高 | 适合买入/加仓 |

**尾盘买入信号确认**：若14:00后出现「放量上涨 + 聪明钱因子为正 + 大单净流入 > 3%」，则触发买入信号。


## 五、主力构成识别（机构 vs 游资 vs 社保）

### 5.1 龙虎榜席位标签库

构建席位身份识别系统，将龙虎榜席位归类为可维护的身份标签：

| 席位类型 | 标识 | 资金性质 | 操作特征 |
|:---|:---|:---|:---|
| 机构专用 | “机构专用”字样 | 公募/社保/保险/QFII | 中长线布局，不换手机构更优 |
| 深股通/沪股通专用 | “深股通专用” | 北向资金（外资） | 偏好大盘蓝筹 |
| 知名游资营业部 | 固定营业部名称 | 游资 | 短线博弈，高换手 |
| 量化席位 | 特定营业部 | 量化机构 | 助长助跌，频繁做T |

**榜后差额指标**：用个股当日总买入额减去龙虎榜前五席位买入总额，得到隐藏资金流入量。榜后差额极大时，说明存在未上榜的真实主力资金。

### 5.2 十大流通股东分析

季度财报披露的前十大流通股东数据是最精确的主力构成识别来源：
- **社保基金**：以“全国社保基金XX组合”形式出现
- **公募基金**：以基金产品名称出现
- **保险资金、QFII**：有明确标识

**机构专用席位买入强度指标**：机构专用净流入金额、机构专用净流入占比、机构专用买卖席位数。


## 六、系统架构与工程实现

### 6.1 分层架构

```
┌─────────────────────────────────────────────────┐
│                    信号层                        │
│  引力场因子 | 聪明钱因子 | 主力波动率 | 威科夫状态 │
│  大盘状态得分 | 新闻情绪得分 | 龙虎榜标签          │
├─────────────────────────────────────────────────┤
│                    决策层                        │
│  LightGBM + pegformer 集成预测 | DDQN强化学习择时  │
│  买卖点信号生成 | 仓位映射 | 阈值触发              │
├─────────────────────────────────────────────────┤
│                    执行层                        │
│  订单路由 | 成交优化 | 滑点控制 | 风控熔断          │
├─────────────────────────────────────────────────┤
│                    数据层                        │
│  分钟K线 | Level-2逐笔 | 龙虎榜 | 财报股东 | 新闻  │
└─────────────────────────────────────────────────┘
```

### 6.2 推荐技术栈

| 模块 | 推荐工具 |
|:---|:---|
| 回测框架 | PyBroker（支持Walkforward Analysis，模拟实际交易场景） |
| 因子计算 | pandas + NumPy + TA-Lib |
| 机器学习 | LightGBM + PyTorch（pegformer） |
| 强化学习 | Stable-Baselines3（DDQN） |
| 数据源 | AKShare（免费A股数据）+ 东方财富API |
| 新闻情绪 | BERT模型（中文财经新闻情感分析） |
| 实盘对接 | 券商API / 掘金量化 / vn.py |


## 七、回测与验证框架

### 7.1 Walkforward Analysis

采用PyBroker的Walkforward Analysis方法，模拟策略在实际交易中的表现，避免前瞻偏差。

### 7.2 关键评估指标

| 指标 | 目标值 | 说明 |
|:---|:---|:---|
| 年化收益率 | > 20% | 千2交易成本假设下 |
| 夏普比率 | > 2.0 | 风险调整后收益 |
| 最大回撤 | < 15% | 风控核心指标 |
| 胜率 | > 50% | 信号准确率 |
| IC均值 | > 0.05 | 因子预测能力 |


## 八、风险提示

1. **概率性本质**：以上所有模型均为概率性推断，不保证未来表现。量化结论基于历史统计，未来市场环境变化不排除失效可能。
2. **数据滞后**：资金流向数据存在滞后性，不可作为唯一决策依据；大单定义因券商而异，跨数据源对比时需注意口径差异。
3. **短期噪声**：短期资金流向噪声大，建议至少看5-10个交易日趋势。
4. **主力行为演变**：随着量化交易占比提升，传统“洗盘”模式正在演变，主力行为可能更加隐蔽和快速，模型需持续迭代。
5. **本文档为量化辅助工具设计文档，不构成投资建议。**


## 九、迭代路线图

| 阶段 | 目标 | 关键任务 |
|:---|:---|:---|
| **P0** | 因子验证 | 引力场因子+聪明钱因子在历史数据上回测 |
| **P1** | 行为识别 | 威科夫概率云模型 + 分时状态分类器上线 |
| **P2** | 买卖点预测 | LightGBM+pegformer集成模型训练与调参 |
| **P3** | 强化学习 | DDQN择时模型训练，胜率优化 |
| **P4** | 自动交易 | 对接券商API，实盘小资金验证 |
| **P5** | 持续迭代 | AI辅助因子改进（参考聪明钱3.0的AI工作流） |


## 附录：核心公式速查

| 因子 | 公式 | 数据源 |
|:---|:---|:---|
| 聪明度 | \( S_t = R_t / V_t^{0.25} \) | 分钟数据 |
| 引力场 | \( z(\text{BFI}) + z(-\text{Siphon}) \) | Level-2 |
| 主力波动率 | \( \sigma(\text{放量上涨次数}, \text{放量下跌次数}) \) | 1分钟数据 |
| 榜后差额 | 总买入额 - 龙虎榜前五买入额 | 龙虎榜 |
| 大单净流入占比 | 大单净流入 / 总成交额 × 100% | 资金流数据 |
| AD Line | \( \text{AD} += \text{CLV} \times \text{volume} \) | 日K线 |
| OBV | 涨：OBV += 量；跌：OBV -= 量 | 日K线 |


> **文档结束**。将以上内容复制保存为 `Alpha智投_主力行为识别与自动交易模型_v1.0.md` 即可。
> 如需生成可运行的 Python 代码实现，可以基于本文档的公式与架构进一步开发。