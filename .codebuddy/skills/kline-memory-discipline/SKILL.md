---
name: kline-memory-discipline
description: StockAnalysis 行情库（kline_store，400MB+）的内存纪律。凡新增/修改读取行情库的代码、排查 exe 内存暴涨/卡顿、或想加「缓存/兜底/预加载」时必须遵守。核心：按票分片优先、绝不静默回退全量、缓存要申请-释放配对、共享要显式标注，防止再引入 GB 级内存峰值。
---

# kline_store 内存纪律（2026-12-13）

## 0. 为什么必须有纪律（血泪账）

`data/kline_store.json` 是 **413MB / 856 只全历史** 的单点。一次全量
`load_store()` = **6~39 秒 + 峰值 1.5~2GB**（JSON 解析期间持有整个 dict + 中间对象）。
2026-12-12/13 连续踩了 5 次坑，全部是「为几只票付全库代价」或「缓存/兜底叠加」：

| # | 坑 | 后果 | 修法 |
|---|---|---|---|
| 1 | `load_store_for` 分片缺失 → `except Exception: pass` → 回退全量 | exe 启动卡 30s + 1.1GB | `allow_full=False`，缺票返回空 |
| 2 | `trade_params.load_store_slim` 的 `except: return load_store()` | 任何异常兜底成全量 | 改返回空 + 打印 |
| 3 | `patrol_fwd.load_store()` 进程单例全量，只为 56 只票 | 点「巡诊」+807MB | 新增 `load_store_for_codes()` |
| 4 | `indicator_tab` 查 1 只票却 `load_store()` | 点「技术扫描」+707MB | `load_store_for(cands, bars=400)` |
| 5 | `_auction_fwd` 为几位竞价龙头全量 | 点「竞价龙头巡诊」+1.55GB | `load_store_for(codes, bars=30)` |
| 6 | **我自己引入**：`data_freshness._refresh_shards_after()` 又全量 load_store（而 `update_cache_inc._write_cache` 和 `save_store` **已经**内联了 refresh_shards） | 保鲜线程多付 6s + 数百 MB | 删除重复调用 |

+ 分片 `_meta.json` 非原子写（保鲜写/UI 读撞车 → 半截 JSON → 页面闪空）→ 改 `tmp + os.replace`。

**结论**：内存 bug 几乎都不是某行代码错，而是「保险叠保险」——分片失败保险回退全量、
缓存失败保险重算全库。每加一层兜底前先问：**这层兜底会不会把 400MB 拖进来？**

## 1. 铁律（新增/修改代码必遵守）

### 1.1 取数优先级
1. **按票分片**：`kline_store.load_store_for(codes, bars=N)` —— 毫秒级 / 几 MB。
2. **调用方已加载的 store**：传进来复用（`fallback_store`），零成本。
3. **轻量名表**：`data/_code_names.json`（47KB），不要为取名字 load_store。
4. **全量 `load_store()`**：**仅**在确实需要全池扫描时用（股票池/回测/拟合），且必须在后台线程/不阻塞首绘。

### 1.2 禁止模式（grep 自查）
```python
# ❌ 禁止：为几只票解析全库
store = load_store()
snaps = store.get(code, {}).get("snaps")

# ❌ 禁止：异常兜底回退全量
try:
    return load_store_for(codes)
except Exception:
    return load_store()          # 2026-12-12 的 2GB 元凶

# ❌ 禁止：静默吞异常后走昂贵路径
except Exception:
    pass
# ... 后面紧跟 load_store()

# ✅ 正确
store = load_store_for(codes, bars=N)   # 缺票返回空，不回退
```

### 1.3 申请-释放纪律（用户 2026-12-13 明确要求）
- **谁申请谁释放**：后台线程/一次性任务里 `load_store()` 后，结束前 `del store; gc.collect()`。
  参考 `ui/data_freshness.py::_worker`（保鲜后 gc.collect）。
- **不长期持有**：不要把全量 store 存进模块级单例/类属性跨请求复用（那是 `patrol_fwd._STORE` 的坑）。
  真要复用必须显式标注生命周期 + 失效条件，且只存**需要的列**（如 `{code: name}`，不是整个 snaps）。
- **缓存要配对**：加了 `*_cache` / `*_memo` / `lru_cache` 就要写明失效条件（mtime/指纹/日期），
  并检查缓存本身是不是把全量数据又留了一份（`_STORE_MEMO` 是全进程单例，必须知晓）。
- **一次性探针转正前先审**：临时脚本里为了方便写的 `load_store()`，转正时**必须**改成分片或标注后台用途。

### 1.4 原子写（并发安全）
- 分片 pkl 与 `_meta.json` 一律 **`.tmp + os.replace`**（`_write_shard` / `_write_shard_meta`）。
- 禁止 `open(path,'w')` 直接覆盖正在被 UI 读的文件（截断瞬间读者拿到半截 → 页面闪空/异常）。

## 2. 防复发的三道闸

1. **静态门禁**：`smalltools/tools/check_name_fallback.py` 是名称污染的门禁；
   内存侧用 grep 自查（提交前）：
   ```bash
   grep -rn "load_store()" AutoQuant/ui/gui/ | grep -v "load_store_for"
   ```
   每一处都要能解释「为什么这里必须全量 + 是否在 UI 线程」。
2. **逐页内存 profiling**：改完 exe UI 必须跑
   `python smalltools/tools/exe_ui_memory.py <exe>`，任何页 Δ > 100MB 就是残留全量。
3. **py-spy / 打桩**：抓不到瞬间就用源码态给 `kline_store.load_store` 打栈（见 exe-uia-selftest skill §4）。

## 3. 关于「kline_store 引用能否设计成共享内存」（用户疑问）

**结论：OS 级共享内存技术上可行（2026-12-13 本机实测通过），但当前不建议为它重写存储格式；
先靠分片 + 严格申请-释放把问题消掉。** 用户提到「Android 的 shared memory，不同进程/线程都能访问」
—— 那个机制对应到 Windows 就是 `CreateFileMapping/MapViewOfFile`，Python 封装为
`multiprocessing.shared_memory`，**可用**。

### 3.1 为什么现状不是共享内存
- Python **对象**不跨进程共享：`load_store()` 每个进程各解析一份 413MB → 守护/exe/回测同时跑就是 3×2GB。
- `_STORE_MEMO` 是**进程内**单例，跨进程无效。
- 但 **OS 级共享内存块**可跨进程（实测 `SharedMemory(create=True)` → 另一进程 `SharedMemory(name=...)` attach 读成功）；
  限制是里面放的是**字节**，仍需各进程自己 `json.loads`/反序列化成 dict —— 省的是「重复读盘 + 一份原始字节」，
  省不了「每进程一份 Python 对象 + 解析 CPU」。

### 3.2 可选方案与推荐度

| 方案 | 做法 | 收益 | 代价 / 风险 | 推荐 |
|---|---|---|---|---|
| **A. 按票分片（现状）** | 每票一个 pkl，按需 mmap/read | 单次几 MB，无共享复杂度 | 无 | ⭐⭐⭐⭐⭐ 已做 |
| **B. shared_memory / mmap 字节块** | `multiprocessing.shared_memory`（Windows=`CreateFileMapping`，等价 Android `ashmem`）放**序列化后的 bytes**，各进程 attach 后反序列化 | 省重复读盘 + 只一份原始字节；跨进程/线程可读 | 仍是每进程一份 Python dict + 解析 CPU（400MB JSON 解析 20~40s 省不掉）；需生命周期管理（create/attach/unlink）、大小上限、并发写锁 | ⭐⭐（仅当多进程同时全量读时才有意义） |
| **C. 共享内存库** | `multiprocessing.shared_memory` / mmap 一个**列式二进制**（code→offset，snaps 打包成 struct/arrow） | 真共享、零解析 | 要重写存储格式 + 全部读端；索引/变长字符串复杂；跨进程同步/生命周期管理难 | ⭐⭐（长期选项） |
| **D. 独立数据服务** | 一个常驻进程持有 store，其它进程走 IPC（项目已有 `data_service` HTTP） | 单一副本、统一失效 | IPC 延迟/序列化开销；服务可用性依赖 | ⭐⭐⭐（已有雏形，可评估） |

### 3.3 落地建议（如果决定做）
1. **先做 A 的极致**：把「全池扫描」也改成流式/分块（如 `stock_tab._pool_from_store` 逐票 yield），
   消除最后几个必须全量的场景。
2. **再做 D**：项目已有 `ui/data_service.py` 的常驻 HTTP 服务，把「取票 K 线」做成一个 endpoint，
   exe/守护按需取，服务端只持一份 + LRU。比 C 的共享内存方案改动小、可观测性好。
3. **C 作为终态**：若将来确实要多进程高频全池访问，用 pyarrow/parquet 列式存储 + mmap，
   按 code 建索引，读端零解析。先做技术验证（A/B 内存与延迟），不要直接重写 400MB 格式。

**当前纪律**：除非用户明确立项，禁止为了「共享内存」重写整个 kline_store 格式 ——
分片 + 申请-释放已把 exe 峰值从 1.68GB 压到 194MB，收益已拿到，重写风险不划算。

### 3.4 QMT 实时回写与共享内存的正确切分（2026-12-13 补充）

用户问「QMT 实时拉的数据能否更新到 kstore？取数和更新都访问同一块内存、不用重新打开」。
实测数据量决定了**不该把整个 400MB 库放共享内存**，而应只共享「当日增量」：

| 数据 | 实测大小 | 角色 | 适不适合共享内存 |
|---|---|---|---|
| `data/qmt_bridge/kline_export.json` | **0.4MB / 851 只** | QMT 每 10 秒导出的**当日增量**（WBO.py `_export_market_data`） | ✅ **适合**：小、高频、多进程都要读 |
| `data/kline_store.json` | 395MB | 历史全库，15:25/启动才写一次 | ❌ 不适合：整份序列化/反序列化才是瓶颈，共享字节省不了解析 |
| `data/qmt_bridge/qmt_kline_store.json` | 88MB | QMT 进程独占写的**另一份整库**（DATA_SOURCE=QMT 分流） | ❌ 首期排除：跨 QMT 内置 Python 运行时 |

**现状的三个写端**（都要继续落盘持久化）：
- `update_cache_inc._write_cache()`（15:25 + exe 启动保鲜，无缺口时不写）
- `qmt_store_sync.sync()`（**每 10 分钟**，整份 `json.load`+`json.dump` 400MB，
  `fcntl.flock` 在 Windows 上是死代码——`import fcntl` 失败被 `except` 吞掉 → 实际无锁）
- `kline_store.save_store()`（维护脚本）
- 三者都内联 `refresh_shards()` 同步分片。

**Windows 互斥可用**：`ctypes.windll.kernel32.CreateMutexW(None, True, "Local\\name")` 实测 OK，
可替代失效的 fcntl，解决多进程写冲突。

**如果做「当日增量共享内存」**，正确边界：
- 共享内存只放 `kline_export.json` 的 `{ts, bars}`（0.4MB）→ 各进程 attach 即读，不必每轮读盘；
- 读取端 `qmt_data_source._bars_qmt()` 改为「先读共享内存，未命中再读文件」；
- 写端仍是 QMT 进程写 `kline_export.json`（不跨运行时），由一个 bridge 进程负责把文件同步进共享内存；
- **不要**让多个进程直接往共享内存写整库（撕裂读 + 持久化语义 + 孤儿句柄）。

「整库共享内存 + 原地更新」在 Windows/CPython 下风险过高，不在首期范围。

## 4. 与其它 skill 的关系
- exe UI 实机验证：`exe-uia-selftest` skill。
- 分片取数实现：`smalltools/kline/kline_store.py`（`load_store_for` / `build_shards` / `refresh_shards`）。
- 打包与 safe-delete 坑：`AGENTS.md` §0/§2。
