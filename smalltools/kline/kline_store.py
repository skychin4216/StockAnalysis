# -*- coding: utf-8 -*-
"""K 线统一存储（2026-09-16 用户决策：删除 smalltools/_kline_cache.json，
全链路统一单一数据源 StockAnalysis/data/kline_store.json）。

背景：
  此前有两份不同步的 K 线缓存——
  - smalltools/_kline_cache.json（291 只，_update_cache_inc 保鲜，旧 ETF/机构池）
  - data/_kline_pool_hist.json（434 只，_cybc_pool --history 产出）
  两池重合仅 37 只，exe 回测/守护读前者，双创核心池回测读后者，口径分裂。
  2026-09-16 合并为 data/kline_store.json（688 只全历史 2008 起），
  smalltools 只保留回溯拟合/选股思路，数据文件全部收敛到项目 data/。

用法（所有 smalltools/AutoQuant 脚本统一 import 本模块，禁止再各自拼路径）：
    from kline.kline_store import store_path, load_store

    path = store_path()      # str，绝对路径（frozen/源码双态）
    cache = load_store()     # dict {secid: {name, industry?, src?, snaps:[...]}}
                             # snaps 字段 date/open/close/high/low/volume/
                             #        changePct/turnover（两旧格式完全一致）

写入方（保持唯一性，勿另开新写端）：
  - 日常保鲜：smalltools/ingest/update_cache_inc.py（增量补当日根，daemon/exe 保鲜线程）
  - 月度池扩展：smalltools/ingest/cybc_pool.py --history（merge 模式，只增不删）
"""
import json
import os
import pickle
import sys
import time
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import threading


def _adapt_qmt_bars(doc):
    """QMT qmt_kline_store.json bars schema -> 标准 {secid:{name,snaps}} schema。"""
    out = {}
    for code, rows in (doc.get("bars") or {}).items():
        if not rows:
            continue
        bare = ''.join(ch for ch in str(code) if ch.isdigit())[-6:]
        if bare.startswith(('6', '5', '9')):
            secid = 'sh' + bare
        elif bare.startswith(('4', '8')):
            secid = 'bj' + bare
        else:
            secid = 'sz' + bare
        snaps = []
        for r in rows:
            d = str(r.get('date') or '')
            if len(d) == 8:
                d = d[:4] + '-' + d[4:6] + '-' + d[6:8]
            px = float(r.get('close') or 0)
            if px <= 0:
                continue
            snaps.append({'date': d, 'open': float(r.get('open') or px),
                          'high': float(r.get('high') or px),
                          'low': float(r.get('low') or px),
                          'close': px, 'volume': float(r.get('volume') or 0)})
        snaps.sort(key=lambda x: x['date'])
        out[secid] = {'name': bare, 'src': 'qmt', 'snaps': snaps}
    return out


def _frozen_repo_data():
    """2026-12-22：frozen exe 优先用真实仓库 data/（PC 守护持续更新；exe 旁 data/ 只是旧种子）。
    找不到仓库（独立部署）才返回空，调用方回退 exe 同级 data/。"""
    try:
        from util import bootstrap as _bs
        r = _bs.repo_root()
        if r and os.path.isdir(os.path.join(r, "data")) \
                and os.path.isfile(os.path.join(r, "core", "qmt", "WBO.py")):
            return os.path.join(r, "data")
    except Exception:  # noqa: BLE001
        pass
    return ""


def _source_mode():
    """DATA_SOURCE 档位：环境变量优先，其次 exe「强制选择」落盘档位 data/qmt_bridge/data_source.flag。

    frozen 态档位文件在 exe 同级 data/ 下（与 qmt_kline_store.json 同目录）。
    """
    env = os.environ.get("DATA_SOURCE")
    if env:
        return env.strip().upper()
    try:
        if getattr(sys, "frozen", False):
            base = _frozen_repo_data() or os.path.join(
                os.path.dirname(os.path.abspath(sys.executable)), "data")
        else:
            base = os.path.join(TOOLS, "..", "data")
        p = os.path.normpath(os.path.join(base, "qmt_bridge", "data_source.flag"))
        return str(json.load(open(p, encoding="utf-8")).get("mode") or "AUTO").strip().upper()
    except Exception:
        return "AUTO"


def store_path() -> str:
    """返回统一存储绝对路径（frozen/源码双态感知）。

    frozen(PyInstaller onefile)：与 _market_db 同一模式（2026-09-15 保鲜修复）——
    `__file__` 指向 _MEIPASS 临时目录，退出即焚，不能当持久数据位置。
    持久存储放 exe 同级 data/kline_store.json：
      · exe 旁已有 → 直接用（保鲜线程增量更新的持久文件）；
      · 首次运行 → 把包内种子(_MEIPASS/data/)复制到 exe 旁，之后写读到持久位。
    源码态：仓库 data/kline_store.json。
    """
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        # 2026-12-22：仓库在旁时统一读仓库 data/（唯一事实源），不再复制 240MB 到 exe 旁
        # 导致 exe 读旧副本、与 PC 守护/APK 推送数据割裂。
        repo_data = _frozen_repo_data()
        if repo_data:
            if _source_mode() == "QMT":
                qmt_repo = os.path.join(repo_data, "qmt_bridge", "qmt_kline_store.json")
                if os.path.isfile(qmt_repo):
                    return qmt_repo
                raise FileNotFoundError("DATA_SOURCE=QMT 但仓库 data/qmt_bridge/qmt_kline_store.json 不存在")
            return os.path.join(repo_data, "kline_store.json")
        # BUG4修：QMT 档在 frozen 下也分流（原来 frozen 分支直接返回 kline_store，QMT 分流是死代码）
        if _source_mode() == "QMT":
            qmt_frozen = os.path.join(exe_dir, "data", "qmt_bridge", "qmt_kline_store.json")
            if os.path.isfile(qmt_frozen):
                return qmt_frozen
            raise FileNotFoundError("DATA_SOURCE=QMT 但 exe 旁 qmt_kline_store.json 不存在")
        persistent = os.path.join(exe_dir, "data", "kline_store.json")
        if os.path.isfile(persistent):
            return persistent
        bundled = os.path.join(getattr(sys, "_MEIPASS", exe_dir),
                               "data", "kline_store.json")
        if os.path.isfile(bundled):
            try:
                import shutil
                os.makedirs(os.path.dirname(persistent), exist_ok=True)
                shutil.copy2(bundled, persistent)
                # 2026-10-29：连 pickle 二级缓存一起播种（打包时若带了 .pklcache），
                # 首次启动就能走快路径，不用现场解析 240MB JSON。
                bcache = bundled + _CACHE_SUFFIX
                if os.path.isfile(bcache):
                    try:
                        shutil.copy2(bcache, persistent + _CACHE_SUFFIX)
                    except OSError:
                        pass
            except OSError:
                return bundled          # 只读安装目录等场景：退化为包内只读
        return persistent               # 均无：返回目标路径（写端自行创建）
    here = TOOLS
    # 2026-11-28 全量改造：DATA_SOURCE=QMT → QMT 全历史 qmt_kline_store.json；
    # OFFLINE/AUTO → 原有网络历史 kline_store.json（本地回测例外）。
    mode = _source_mode()
    if mode == "QMT":
        qmt = os.path.normpath(os.path.join(here, "..", "data", "qmt_bridge", "qmt_kline_store.json"))
        if os.path.isfile(qmt):
            return qmt
        # 2026-11-29：周末/盘后 QMT 登不了时，显式开关允许退到 backup（本地回测用），
        # 不静默、不网络 fallback。生产守护不设此开关 → 仍 fail-closed（only-QMT 铁律不变）。
        if os.environ.get("QMT_WEEKEND_BACKUP", "0").strip().lower() in ("1", "true", "yes", "on"):
            return os.path.normpath(os.path.join(here, "..", "data", "kline_store.json"))
        # QMT 源尚未就绪时 fail-closed：不静默回退 kline_store（用户「only QMT」口径）
        raise FileNotFoundError("DATA_SOURCE=QMT 但 qmt_kline_store.json 不存在，请先运行 qmt_history_sync.py --request 并重编译 QMT 策略；周末回测可设 QMT_WEEKEND_BACKUP=1 用离线backup")
    return os.path.normpath(os.path.join(here, "..", "data", "kline_store.json"))


_STORE_MEMO = {"data": None, "mtime": 0.0, "size": -1}  # 2026-09-16 加：守护一轮多次 load_store 时复用

# 2026-11-30 加：清洗结果 memo（清洗是 O(总根数) 的循环，839 只×7000 根≈590 万次，
# 同一进程内对同一份数据只能清洗一次）。key=id(原始 dict 对象)，避免误用别的 store。
_CLEAN_MEMO = {"key": None, "data": None}

# 2026-10-29：并发保护——GUI 预热线程/各页线程可能同时进来，
# 没有锁会各自解析一遍 240MB（CPU 白烧 + GIL 互抢，反而更慢）。
_LOAD_LOCK = threading.RLock()

# 2026-10-29 加：pickle 二级缓存（源 JSON 240MB 解析 26~39s → pickle 加载 ~11s）
# 冷启一次后所有进程（exe/GUI/守护/回测）都走快路径；源文件 mtime+size 变动即失效。
_CACHE_SUFFIX = ".pklcache"


def cache_path(path: str = None) -> str:
    return (path or store_path()) + _CACHE_SUFFIX


def _write_cache(path: str, mtime: float, size: int, data: dict) -> None:
    """原子写 pickle 缓存；失败静默（缓存只是加速，不影响正确性）。"""
    try:
        cp = cache_path(path)
        tmp = cp + ".tmp"
        with open(tmp, "wb") as f:
            pickle.dump({"mtime": mtime, "size": size, "data": data},
                        f, protocol=4)
        os.replace(tmp, cp)
    except Exception:
        try:
            if os.path.exists(cache_path(path) + ".tmp"):
                os.remove(cache_path(path) + ".tmp")
        except OSError:
            pass


def _read_cache(path: str, mtime: float, size: int):
    cp = cache_path(path)
    try:
        if not os.path.isfile(cp):
            return None
        with open(cp, "rb") as f:
            head = pickle.load(f)
        if (isinstance(head, dict) and head.get("mtime") == mtime
                and head.get("size") == size):
            return head.get("data")
    except Exception:
        pass
    return None


def load_store(raw: bool = False, **kwargs) -> dict:
    """加载统一存储。文件不存在时抛 FileNotFoundError（调用方显式处理）。

    2026-09-16：mtime 单例缓存——同进程内多次调用复用上次解析结果。
    2026-10-29：再加 pickle 二级缓存（`kline_store.json.pklcache`）——
        源 JSON 解析 26~39s 是 exe/GUI 启动最大单点（做T页首开卡 30s+），
        pickle 加载约 11s 且源文件一改就失效，冷启也只付一次。

    2026-11-30 **公共清洗收口**：全仓 450+ 处 `load_store()` 调用此前各自拿到**原始**数据，
        脏点（复权口径交错造成的 ±6800% 假涨跌）只能靠每个脚本自己记得调清洗 →
        漏一个就污染一次回测。现改为：**默认在返回前做一次 sanitize + clean**，
        所有回测/统计脚本**零改动**自动拿到干净数据。

        `raw=True` 供**写盘路径**使用（`kline_sanitize.py` / `_kline_repair_adj.py` /
        `expand_kstore.py` / `add_kline_codes.py` 这类 load→改→save 的脚本）：
        它们必须看到原始脏点才能修，写回时不能被清洗层篡改。

    开关：环境变量 `KLINE_CLEAN=0` 关闭（返回原始数据，零拷贝）。
    """
    path = store_path()
    try:
        mtime = os.path.getmtime(path)
        size = os.path.getsize(path)
    except OSError:
        mtime, size = 0.0, -1
    if (_STORE_MEMO["data"] is not None and _STORE_MEMO["mtime"] == mtime
            and _STORE_MEMO["size"] == size):
        return _return(_STORE_MEMO["data"], raw)
    with _LOAD_LOCK:
        # 等锁期间别的线程可能已经加载完 → 二次检查，避免重复解析 240MB
        if (_STORE_MEMO["data"] is not None and _STORE_MEMO["mtime"] == mtime
                and _STORE_MEMO["size"] == size):
            return _return(_STORE_MEMO["data"], raw)
        data = _read_cache(path, mtime, size)
        if data is None:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            # 2026-11-28 BUG1修：QMT qmt_kline_store.json 是 {"bars":{code:[{date:YYYYMMDD...}]}},
            # 全链路消费方期望 {code:{"name","snaps":[{date:YYYY-MM-DD...}]}}。在这里统一适配，
            # 禁止把裸 bars schema 暴露给下游（否则 ent.get("snaps") 对 float 崩溃）。
            if isinstance(data, dict) and "bars" in data and isinstance(data["bars"], dict):
                data = _adapt_qmt_bars(data)
            _write_cache(path, mtime, size, data)
        _STORE_MEMO["data"] = data
        _STORE_MEMO["mtime"] = mtime
        _STORE_MEMO["size"] = size
        return _return(data, raw)


def _return(data: dict, raw: bool) -> dict:
    """load_store 的出口：raw=True 原样返回；否则做一次 sanitize + clean。

    清洗结果单独 memo（`_CLEAN_MEMO`），避免同一进程对同一份数据重复清洗。

    性能：全池清洗是 O(总根数) 的循环（263 万根 ≈ 8.7s），加在每次冷启上偏重。
    → 改为**先快速体检、只对脏票做清洗**：体检只需相邻两根比较（O(总根数) 但无分配，
      实测约 1/3 清洗耗时）；源数据已干净时（全池 0 脏票）直接返回原对象，零拷贝。
    """
    if raw:
        return data
    if os.environ.get("KLINE_CLEAN", "1").strip().lower() in ("0", "false", "off", "no"):
        return data
    key = id(data)
    if _CLEAN_MEMO.get("key") == key:
        return _CLEAN_MEMO["data"]
    KC = _kc()
    up = getattr(KC, "EXTREME_UP", EXTREME_UP) if KC else EXTREME_UP
    dn = getattr(KC, "EXTREME_DOWN", EXTREME_DOWN) if KC else EXTREME_DOWN
    # 第一遍：体检（找极端跳变/负收盘的票）
    dirty_codes = []
    for code, item in (data or {}).items():
        if not isinstance(item, dict):
            continue
        snaps = item.get("snaps") or []
        if len(snaps) < 60:
            continue
        prev = None
        hit = False
        for s in snaps:
            try:
                c = float(s.get("close") or 0)
            except (TypeError, ValueError):
                c = 0.0
            if c <= 0:
                hit = True
                break
            if prev and prev > 0:
                r = c / prev
                if r > up or r < dn:
                    hit = True
                    break
            if c > 0:
                prev = c
        if hit:
            dirty_codes.append(code)
    if not dirty_codes:
        # 源数据已干净（2026-11-30 重建后常态）→ 零拷贝返回
        _CLEAN_MEMO["key"] = key
        _CLEAN_MEMO["data"] = data
        return data
    # 第二遍：只清洗脏票
    out = dict(data)
    for code in dirty_codes:
        item = data[code]
        snaps = item.get("snaps") or []
        clean = _clean_snaps(sanitize_snaps(snaps))
        if clean is not snaps:
            cp = dict(item)
            cp["snaps"] = clean
            out[code] = cp
    _CLEAN_MEMO["key"] = key
    _CLEAN_MEMO["data"] = out
    return out


SHARD_DIR_NAME = "kline_shards"
SHARD_META_NAME = "meta.json"      # 2026-12-13 命名铁律：不再以 _ 开头
SHARD_BARS = 350          # 每票保留的尾部根数（覆盖 250 日线 + 60 周线 + 120 筹码窗）


def _src_sig(path: str) -> str:
    """源文件内容指纹（size + 首尾各 64KB 的 sha1）。

    ⚠ 不能用 mtime 判新鲜度：冻结 exe 会把 store 复制到 exe 旁（mtime 变），
    但**内容相同** → 分片仍然有效。用内容指纹才能让「仓库建的分片」在 exe 里直接复用。
    """
    import hashlib
    try:
        size = os.path.getsize(path)
        h = hashlib.sha1(("%d" % size).encode())
        with open(path, "rb") as f:
            h.update(f.read(65536))
            if size > 131072:
                f.seek(-65536, os.SEEK_END)
                h.update(f.read(65536))
        return h.hexdigest()
    except OSError:
        return ""


def shard_dir(src: str = None) -> str:
    """分片目录：与**源 store 文件同级**的 kline_shards/。

    离线档 → data/kline_shards/；QMT 档 → data/qmt_bridge/kline_shards/；
    冻结 exe → exe旁 data/kline_shards/（与 exe 自带的 store 副本同源）。
    """
    base = os.path.dirname(os.path.abspath(src or store_path()))
    return os.path.join(base, SHARD_DIR_NAME)


def shard_meta_path(src: str = None) -> str:
    return os.path.join(shard_dir(src), SHARD_META_NAME)


def _shard_file(code: str, src: str = None) -> str:
    return os.path.join(shard_dir(src), "%s.pkl" % code)


def _write_shard_meta(src: str, meta: dict) -> None:
    """原子写分片元数据（2026-12-12）。

    ⚠ 保鲜线程在后台 `refresh_shards()` 重写 `_meta.json`，UI 线程可能同时在
    `load_store_for()` 读它。原来直接 `open(path,'w')` 会先把文件截断成 0 字节，
    UI 恰好此时读 → `json.load` 拿到半截 → 解析失败 → 该轮取数返回空（持仓页闪空）。
    改成写 .tmp + os.replace（与单票 pkl 同口径），读者永远看到完整旧版或完整新版。
    """
    path = shard_meta_path(src)
    tmp = path + ".tmp"
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass


def _write_shard(code: str, item: dict, bars: int, src: str = None) -> int:
    """写单票分片，返回写入的根数。

    ⚠ 不做 close>0 过滤 —— 必须与 `load_store()` 的原始 snaps 完全一致，
    否则脏票清洗口径与全量路径分叉（sanitize 只压跳变、不删行）。
    """
    snaps = item.get("snaps") or []
    if not snaps:
        return 0
    tail = snaps[-int(bars):]
    blob = {"name": item.get("name") or "", "industry": item.get("industry") or "",
            "src": item.get("src") or "", "snaps": tail}
    d = shard_dir(src)
    try:
        os.makedirs(d, exist_ok=True)
        f = _shard_file(code, src)
        tmp = f + ".tmp"
        with open(tmp, "wb") as fh:
            pickle.dump(blob, fh, protocol=4)
        os.replace(tmp, f)
        return len(tail)
    except Exception:
        return 0


def _load_raw_store(src: str) -> dict:
    """读指定源文件的原始 store（不做清洗）。"""
    if src == store_path():
        return load_store(raw=True)
    with open(src, "r", encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, dict) and "bars" in data and isinstance(data["bars"], dict):
        data = _adapt_qmt_bars(data)
    return data


def build_shards(store: dict = None, bars: int = SHARD_BARS, src: str = None,
                 log=print) -> dict:
    """从全量 store 生成按票分片（每票一个 pkl）+ _meta.json。

    2026-12-12：合并持仓页/做T页原本要 `load_store()` 解析 400MB JSON
    （8.6s + 峰值 +1.5GB），但实际只需要 5~20 只票 → 改为按票分片，
    打开页面只读需要的几个文件（毫秒级 + 几 MB）。

    返回 {"codes": n, "bytes": mb, "bars": bars, "path": dir}
    """
    src = src or store_path()
    data = store if store is not None else _load_raw_store(src)
    d = shard_dir(src)
    os.makedirs(d, exist_ok=True)
    codes = {}
    total = 0
    for code, item in (data or {}).items():
        if not isinstance(item, dict):
            continue
        n = _write_shard(code, item, bars, src)
        if n:
            snaps = item.get("snaps") or []
            codes[code] = {"n": n, "last": str((snaps[-1] or {}).get("date") or "")}
            total += 1
    meta = {"bars": int(bars), "codes": codes,
            "built_at": time.strftime("%Y-%m-%d %H:%M:%S")}
    meta["src"] = src
    meta["src_sig"] = _src_sig(src)
    _write_shard_meta(src, meta)
    size = sum(os.path.getsize(os.path.join(d, f)) for f in os.listdir(d)
               if f.endswith(".pkl"))
    if log:
        log("分片缓存：%d 只 × ≤%d 根 → %s（%.1fMB）"
            % (total, int(bars), d, size / 1048576.0))
    return {"codes": total, "bytes": size, "bars": int(bars), "path": d}


def refresh_shards(store: dict, bars: int = SHARD_BARS, src: str = None,
                   log=print) -> dict:
    """增量刷新分片（源 store 每日增量更新后调用）。

    只重写「末根日期变化 / 新增 / 缺分片」的票 —— 每日常规只有几十只变化，
    避免每天全量重建（13.6s 解析 + 全量写盘）。
    """
    src = src or store_path()
    meta = {}
    try:
        _mp = shard_meta_path(src)
        if not os.path.isfile(_mp):
            _old = os.path.join(os.path.dirname(_mp), "_meta.json")
            if os.path.isfile(_old):
                _mp = _old
        with open(_mp, encoding="utf-8") as f:
            meta = json.load(f) or {}
    except Exception:
        meta = {}
    old = meta.get("codes") or {}
    codes = {}
    changed = 0
    for code, item in (store or {}).items():
        if not isinstance(item, dict):
            continue
        snaps = item.get("snaps") or []
        last = str((snaps[-1] or {}).get("date") or "") if snaps else ""
        prev = (old.get(code) or {})
        # 2026-12-25：旧判定只看「末根日期变化 / 根数变少」——补历史后某票分片
        # 从 9 根变 640 根（末根仍 12-24、根数变多）永远不刷新 → 做T计划报
        # 「K线不足（需 22+ 日）」（实测 603319/603683 主库 640 根、分片仅 9 根）。
        _want_n = min(len(snaps), int(bars))
        need = ((not prev) or prev.get("last") != last
                or int(prev.get("n") or 0) != _want_n)
        if need:
            n = _write_shard(code, item, bars, src)
            if not n:
                continue
            changed += 1
        else:
            n = prev.get("n") or 0
        codes[code] = {"n": n, "last": last}
    # 清理已不在 store 的票
    removed = 0
    for code in list(old.keys()):
        if code not in codes:
            try:
                os.remove(_shard_file(code, src))
                removed += 1
            except OSError:
                pass
    meta.update({"bars": int(bars), "codes": codes,
                 "built_at": time.strftime("%Y-%m-%d %H:%M:%S")})
    meta["src"] = src
    meta["src_sig"] = _src_sig(src)
    _write_shard_meta(src, meta)
    if log:
        log("分片增量刷新：改写 %d 只 / 清 %d 只 / 共 %d 只"
            % (changed, removed, len(codes)))
    return {"changed": changed, "removed": removed, "codes": len(codes)}


def _normalize_code(code: str) -> str:
    c = str(code or "").strip().lower()
    if c[:2] in ("sh", "sz", "bj") and len(c) >= 8:
        return c[:2] + c[-6:]
    digits = "".join(ch for ch in c if ch.isdigit())
    if len(digits) < 6:
        return c
    return _correct_key(digits[-6:]) or ("sh" + digits[-6:])


def load_store_for(codes, bars: int = None, src: str = None,
                   allow_full: bool = False) -> dict:
    """按票取 K 线（分片缓存优先）。

    返回 {secid: {"name","industry","src","snaps":[...]}}，与 `load_store()` 同构
    （snaps 仍按 `load_store` 的清洗口径处理，见 `_clean_one`）。

    · 分片命中 → 毫秒级、几 MB 内存（合并持仓/做T页只取 5~20 只）
    · 分片缺失或与源文件不同步 → **默认不���退全量**（`allow_full=False`）：
      只返回分片里能给的票，缺的票直接没有。调用方（持仓/做T页）只关心
      自己那几只票 + 指数，缺票应显示"—"而不是把 400MB 全库拖进内存。

    ⚠ 2026-12-12 血泪：exe 启动卡 30 秒 + RSS 1.1GB 的真凶就是这里。
    当时 exe 旁 `data/kline_shards/` 目录**不存在**（打包没同步过去），
    → `open(shard_meta_path(src))` 抛 FileNotFoundError
    → 被 `except Exception: pass` 静默吞掉
    → 回退 `load_store()` 解析 413MB JSON（26~39s + 峰值 +1.5~2GB）。
    现在：**分片不可用就返回空/部分，绝不自动付全量代价**。
    真需要全量的调用方显式传 `allow_full=True`。
    """
    want = []
    for c in (codes or []):
        n = _normalize_code(c)
        if n and n not in want:
            want.append(n)
    if not want:
        return {}
    src = src or store_path()
    # 1) 走分片
    fresh = False
    meta = {}
    try:
        _mp = shard_meta_path(src)
        if not os.path.isfile(_mp):
            _old = os.path.join(os.path.dirname(_mp), "_meta.json")
            if os.path.isfile(_old):
                _mp = _old
        with open(_mp, encoding="utf-8") as f:
            meta = json.load(f) or {}
        fresh = (str(meta.get("src_sig") or "") == _src_sig(src))
    except Exception as _e:  # noqa: BLE001
        # ⚠ 2026-12-12：原来这里是 `except Exception: pass` —— 静默吞异常后
        # 直接回退全量 load_store()（413MB JSON → 26~39s + 2GB 峰值）。
        # 实测 exe 启动就是这样卡住 30 秒（栈：
        #   trade_params.load_store_slim → load_store_for → load_store → _read_cache）。
        # 现在把异常打出来，便于定位；并且**不再自动回退全量**。
        _shard_log("异常", want, {}, src)
        try:
            import traceback as _tb
            print("[kline] 分片读取异常(%s): %s\n%s"
                  % (src, _e, "".join(_tb.format_exc()[-1500:])))
        except Exception:
            pass
        meta = {}
    # 2) 读分片。指纹不匹配（保鲜线程改写了源 store）时**仍然用分片**：
    #    分片最多差一天的数据，但省掉的是 413MB 全量解析（26~39s + 2GB）。
    #    对「持仓做T/解套」这种看最近 350 根的用途，过期一天完全可接受。
    avail = (meta.get("codes") or {}) if meta else {}
    out = {}
    for code in want:
        if code not in avail:
            continue
        try:
            with open(_shard_file(code, src), "rb") as fh:
                blob = pickle.load(fh)
        except Exception:
            continue
        item = {"name": blob.get("name") or "", "industry": blob.get("industry") or "",
                "src": blob.get("src") or "", "snaps": blob.get("snaps") or []}
        if bars:
            item["snaps"] = item["snaps"][-int(bars):]
        out[code] = item
    if out or not want:
        # ⚠ 分片里没有该票 = 该票确实不在库里（不是「缓存没建」）→ 直接返回，
        #    绝不能回退全量（那会把 8.6s 又付一遍，等于分片白做）。
        _shard_log("命中" if fresh else "命中(指纹过期·用旧分片)", want, out, src)
        return {k: _clean_one(v) for k, v in out.items()}
    # 3) 分片目录/元数据都没有 → 默认**不回退全量**（见 docstring）。
    #    allow_full=True 仅供明确需要「这些票必须全都有」的调用方使用。
    if not allow_full:
        _shard_log("无分片(不回退全量)", want, {}, src)
        return {}
    full = load_store() if src == store_path() else _load_raw_store(src)
    out = {}
    for code in want:
        item = full.get(code)
        if item is None:
            tail = code[-6:]
            for k, v in full.items():
                if str(k)[-6:] == tail:
                    item = v
                    code = k
                    break
        if not isinstance(item, dict):
            continue
        cp = dict(item)
        sn = list(item.get("snaps") or [])
        if bars:
            sn = sn[-int(bars):]
        cp["snaps"] = sn
        out[code] = cp
    _shard_log("回退全量", want, out, src)
    return out


def _shard_log(mode, want, out, src):
    """分片取数的一行可观测日志（2026-12-12）。

    目的：exe 里「合并持仓/做T页」到底走了分片还是退回全量 400MB 解析，
    肉眼看不到（页面照样出表）。这行日志让「8.6s/+1.5GB」还是「0.06s/+2MB」
    变成可核对的事实。同一 src 只打一次，避免刷屏。
    """
    try:
        key = (mode, os.path.abspath(src))
        if key in _SHARD_LOG_SEEN:
            return
        _SHARD_LOG_SEEN.add(key)
        print("[kline] 分片%s：请求 %d 只 → 命中 %d 只（%s）"
              % (mode, len(want), len(out), shard_dir(src)))
    except Exception:  # noqa: BLE001
        pass


_SHARD_LOG_SEEN = set()


# 冻结 exe 里 `from kline import kline_clean` 会失败（2026-12-12 实测）：
#   cannot import name 'kline_clean' from 'kline'
#   (…\dist\AutoQuant-GUI\_internal\smalltools\kline\__init__.pyc)
# 原因：PyInstaller 打包后 PYZ 里同时有 `kline.kline_clean`（顶层包路径）
# 与 `smalltools.kline.*`（仓库路径）**两份**，运行时 `kline` 解析到了
# `smalltools/kline/__init__.py` 那份，而它没有 kline_clean 子模块。
# → 统一用 `_kc()` 解析：依次尝试多个候选名，全失败则**优雅降级**
#   （跳过清洗，不影响取数），绝不让清洗模块的 import 问题炸掉整个取数链。
_KC_CACHE = []          # [module_or_None]
_KC_CANDIDATES = ("kline.kline_clean", "smalltools.kline.kline_clean",
                  "kline_clean")


# ── 本地内联的清洗实现（2026-12-12）────────────────────────────────────
# 为什么不直接依赖 `kline_clean`：
#   冻结 exe 里 PyInstaller 会把 `smalltools/kline/` 收成**第二份** `smalltools.kline`
#   （`--collect-submodules smalltools` 所致），而顶层 `kline` 包的
#   submodule_search_locations 会被设成 `<_MEIPASS>/smalltools/kline`
#   → `from kline import kline_clean` 实际去找 `smalltools.kline.kline_clean`
#   → PYZ 里没这个条目 → ImportError
#   （2026-12-12 exe 实测报错原文：
#     cannot import name 'kline_clean' from 'kline'
#      (…\dist\AutoQuant-GUI\_internal\smalltools\kline\__init__.pyc)）
# → 这里内联一份等价的最小实现（判据与 kline_clean.clean_snaps 完全一致），
#   外部模块可用时仍优先用外部实现（保持与 PC 端单一事实源）。
EXTREME_UP = 5.0        # close/prev > 5 倍 → 口径错位
EXTREME_DOWN = 0.2      # close/prev < 0.2 倍 → 口径错位
REGRESSION_LOOKAHEAD = 2  # 往后看几根判断"是否回归正常量级"


def _local_clean_snaps(snaps):
    """剔除**真脏点**（复权口径交错），保留正常前复权与真实除权台阶。

    判据：某根 close 相对前收是极端倍数（>5x 或 <0.2x），且**往后 2 根内就回到
    正常量级**（口径错位插了一根，不是真实台阶）→ 剔除该根。
    与 `kline_clean.clean_snaps` 同式同参（内联版，规避冻结包 import 问题）。
    """
    if not snaps:
        return snaps
    n = len(snaps)
    closes = []
    for s in snaps:
        try:
            closes.append(float(s.get("close") or 0))
        except (TypeError, ValueError):
            closes.append(0.0)
    dirty = set()
    for i in range(1, n):
        prev = closes[i - 1]
        c = closes[i]
        if prev <= 0 or c <= 0:
            continue
        r = c / prev
        if not (r > EXTREME_UP or r < EXTREME_DOWN):
            continue
        for k in range(i + 1, min(n, i + 1 + REGRESSION_LOOKAHEAD)):
            ck = closes[k]
            if ck <= 0:
                continue
            if prev * 0.5 <= ck <= prev * 2.0:
                dirty.add(i)
                break
    if not dirty:
        return snaps
    return [s for i, s in enumerate(snaps) if i not in dirty]


def _kc():
    """取 kline_clean 模块；取不到返回 None（调用方用内联实现兜底）。"""
    if _KC_CACHE:
        return _KC_CACHE[0]
    mod = None
    for name in _KC_CANDIDATES:
        try:
            if "." in name:
                import importlib
                mod = importlib.import_module(name)
            else:
                mod = __import__(name)
            break
        except Exception:
            mod = None
    _KC_CACHE.append(mod)
    return mod


def _clean_snaps(snaps):
    """清洗入口：优先外部 kline_clean，不可用则用内联实现。"""
    if not snaps:
        return snaps
    if os.environ.get("KLINE_CLEAN", "1").strip().lower() in ("0", "false", "off", "no"):
        return snaps
    KC = _kc()
    if KC is not None:
        try:
            return KC.clean_snaps(snaps)
        except Exception:
            pass
    return _local_clean_snaps(snaps)


def _dirty_one(item: dict) -> bool:
    """单票体检：是否有极端跳变/负收盘（与 `_return` 全池体检同判据）。"""
    KC = _kc()
    snaps = item.get("snaps") or []
    if len(snaps) < 60:
        return False
    up = getattr(KC, "EXTREME_UP", EXTREME_UP) if KC else EXTREME_UP
    dn = getattr(KC, "EXTREME_DOWN", EXTREME_DOWN) if KC else EXTREME_DOWN
    prev = None
    for s in snaps:
        try:
            c = float(s.get("close") or 0)
        except (TypeError, ValueError):
            c = 0.0
        if c <= 0:
            return True
        if prev and prev > 0:
            r = c / prev
            if r > up or r < dn:
                return True
        if c > 0:
            prev = c
    return False


def _clean_one(item: dict) -> dict:
    """单票清洗（`load_store` 口径的缩小版）：脏票才 sanitize+clean。"""
    if os.environ.get("KLINE_CLEAN", "1").strip().lower() in ("0", "false", "off", "no"):
        return item
    if not isinstance(item, dict) or not _dirty_one(item):
        return item
    snaps = item.get("snaps") or []
    clean = _clean_snaps(sanitize_snaps(snaps))
    if clean is snaps:
        return item
    cp = dict(item)
    cp["snaps"] = clean
    return cp


BAD_KEY_SUFFIX = None


def _correct_key(key):
    """按 6 位码首字判交易所：6/5/9→sh，0/3→sz，4/8→bj。"""
    k = str(key or "")
    code = "".join(ch for ch in k if ch.isdigit())[-6:]
    if len(code) != 6:
        return ""
    if code[0] in ("6", "5", "9"):
        return "sh" + code
    if code[0] in ("0", "3"):
        return "sz" + code
    if code[0] in ("4", "8"):
        return "bj" + code
    return ""


def find_bad_keys(data):
    """脏键 = 名称恰好等于键本身（说明从没拿到过中文名）且前缀与代码不符。

    2026-12-08 实测 3 个：`sh300548`(应为 sz)、`sz510500`(应为 sh)、`sz603160`(应为 sh)，
    都是正确键的重复拷贝 → 会在共振/选股扫描里冒出 `name="sz603160"` 这种「股票」。
    """
    bad = []
    for k, e in (data or {}).items():
        nm = str((e or {}).get("name") or "").strip()
        if nm and nm.lower() != str(k).lower():
            continue
        right = _correct_key(k)
        if right and right != k:
            bad.append((k, right, right in data))
    return bad


def prune_bad_keys(dry=False):
    """删除/纠正脏键：正确键已存在 → 删重复；不存在 → 改键保留数据。"""
    data = load_store()
    bad = find_bad_keys(data)
    fixed = []
    for k, right, exists in bad:
        if exists:
            data.pop(k, None)
            fixed.append((k, "dropped(dup of %s)" % right))
        else:
            data[right] = data.pop(k)
            fixed.append((k, "rekeyed->%s" % right))
    if not dry and fixed:
        save_store(data)
        try:
            os.remove(store_path() + ".pklcache")
        except OSError:
            pass
    return {"n": len(fixed), "fixed": fixed, "keys": len(data)}


def save_store(data: dict) -> None:
    """原子落盘统一存储（tmp + replace，供写端使用）。

    2026-11-28 P0修：DATA_SOURCE=QMT 时 store_path() 指向 qmt_kline_store.json
    （QMT 策略独占写的 {"bars":...} schema）。load_store() 会把 bars 适配成
    {secid:{"snaps"}}，若本函数原样写回会抹掉 bars/ts，导致 QMT 全历史导出清零。
    故 QMT 档禁止任何 PC 侧写回，必须写到离线 kline_store.json。
    """
    import tempfile
    if os.environ.get("DATA_SOURCE", "AUTO").upper() == "QMT":
        raise RuntimeError(
            "DATA_SOURCE=QMT: 禁止 save_store() 写回 qmt_kline_store.json（QMT 独占写）。"
            "维护脚本请用 DATA_SOURCE=OFFLINE 写 kline_store.json")
    path = store_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path),
                               prefix=".kline_store_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    # 2026-09-16：主动失效 memo——若写盘与 load_store 落在同一 mtime 刻度
    # （低精度文件系统），仅靠 mtime 对比会误判"文件未变"而返回旧数据。
    # 写端明确写入的是最新内存对象，直接用它刷新缓存。
    _STORE_MEMO["data"] = data
    try:
        mtime = os.path.getmtime(path)
        size = os.path.getsize(path)
        _STORE_MEMO["mtime"] = mtime
        _STORE_MEMO["size"] = size
        # 2026-10-29：同步刷新 pickle 二级缓存，否则下次冷启仍要重解析 240MB JSON
        _write_cache(path, mtime, size, data)
    except OSError:
        _STORE_MEMO["data"] = None
        _STORE_MEMO["mtime"] = 0.0
        _STORE_MEMO["size"] = -1
    # 2026-12-12：同步刷新按票分片（exe 合并持仓/做T页的取数源）
    try:
        refresh_shards(data, src=path, log=None)
    except Exception:
        pass


MAX_DAY_CHG = 0.21   # A 股单日最大 20%（创业/科创），>21% 必属复权/拼接脏点


def sanitize_snaps(snaps, max_chg: float = MAX_DAY_CHG):
    """消费端 K 线消毒：把「不可能是真实单日行情」的跳变根压回前一根收盘。

    2026-11-04 修 bug（对应四相/三态回测的假收益来源）：
    `kline_store` 有 125 只票的复权段拼接不连续 —— 例：
      · 山西汾酒 sh600809 2010-11-11 单日 +796%（0.13 → 1.13）
      · 兖矿能源 sh600188 2021-07-12~14 连续 +41%/+49%/+45%
      · 中国神华 sh601088 2008-08 连续 -29%/-36%
    直接喂给回测会产生 ±40%~800% 的假收益，把任何策略的胜率/盈亏比算歪。

    **不改数据文件**（改 240MB 源文件风险太高，另见 `kline_sanitize.py --fix`），
    只在消费端：该根 OHLC 全部贴近前一根收盘、changePct 记 0，
    于是收益率序列不再出现 ±21% 以上的单日跳变（振幅同步归零，避免误判"高振幅"）。

    开关：环境变量 `KLINE_SANITIZE=0` 关闭（返回原对象，零拷贝）。
    """
    if not snaps:
        return snaps
    if os.environ.get("KLINE_SANITIZE", "1").strip().lower() in ("0", "false", "off", "no"):
        return snaps
    out = None
    prev = None
    for i, s in enumerate(snaps):
        try:
            c = float(s.get("close") or 0)
        except (TypeError, ValueError):
            c = 0.0
        # 2026-11-19：整根异常(close 跳变>21%)与单根 high/low 离群分别处理，合并到同一根：
        #  ① close 跳变(如平安银行 11-13 整根=3634, 前收12) → 原逻辑 OHLC 全压回前收；
        #  ② close 正常但 high/low 偏离当根 close>21%(如分时价混入 high) → 钳到 close，
        #     防止 max_high_window/信号巡诊把脏 high 当「N日最高」算出 +30000% 假收益。
        jumped = prev is not None and prev > 0 and c > 0 and abs(c / prev - 1) > max_chg
        # 锚点：跳变根用 prev(前收)，正常根用 c(当收)，确保整根异常和局部异常都能抓到
        anchor = prev if jumped else c
        ohlc_bad = False
        fixed = None
        if anchor and anchor > 0:
            h = float(s.get("high") or 0)
            l = float(s.get("low") or 0)
            hi_bad = h > 0 and h > anchor * (1 + max_chg)
            lo_bad = l > 0 and l < anchor * (1 - max_chg)
            if hi_bad or lo_bad:
                ohlc_bad = True
                fixed = dict(s)
                if hi_bad:
                    fixed["high"] = anchor
                if lo_bad:
                    fixed["low"] = anchor
        if jumped:
            if out is None:
                out = [dict(x) for x in snaps[:i]]
            # 2026-11-29 修（本轮长线价值链实测暴露）：**除权跳变不是脏数据**。
            # 高分红股（兖矿/陕煤/神华…）每年除权，单日 −20%~−40% 是**正常**的
            # 复权台阶，不是「假跳变」。原实现把所有 >21% 的根都压回前收，
            # 267 个除权根级联后把兖矿现价 16.88 压成 **0.035**、陕煤 27.22 压成 3.523，
            # 直接毁掉长线链的核心宇宙（高息周期股）的所有前向收益与回测结论。
            #
            # 修正：只把**极端**跳变（>5 倍或 <0.2 倍，且反向立刻回归）当脏点压回；
            # 其余（复权台阶）**接受新价格**，仅把 changePct 归零（不伪造涨跌幅）。
            #
            # 2026-11-29 深夜补充：`_kline_rebuild.py` 已用腾讯**不复权 raw** +
            # 东财送转记录重建出**全程连续**的前复权序列（600188 跳变 306→0、
            # 601088 366→0、002653 10转10 后全程零跳变），
            # 因此重建后的 store 根本不该再出现 >21% 的台阶 —— 真出现即为脏点。
            extreme = c > 0 and prev > 0 and (c / prev > 5 or c / prev < 0.2)
            if extreme:
                if fixed is None:
                    fixed = dict(s)
                for k in ("open", "high", "low", "close"):
                    if k in fixed:
                        fixed[k] = prev
                fixed["changePct"] = 0.0
            else:
                # 复权台阶：保留真实价格，只把 changePct 置 0（涨跌幅不可比）
                fixed = dict(s)
                fixed["changePct"] = 0.0
            out.append(fixed)
            # 接受新价格台阶作为后续基准（复权因子切换）
            if c > 0:
                prev = c
        elif ohlc_bad:
            if out is None:
                out = [dict(x) for x in snaps[:i]]
            out.append(fixed)
            prev = c
        elif out is not None:
            out.append(s)
            if c > 0:
                prev = c
        else:
            if c > 0:
                prev = c
    return out if out is not None else snaps


def load_store_sanitized(max_chg: float = MAX_DAY_CHG, **kwargs):
    """2026-11-18 审查修：回测/统计消费端统一入口——load_store + 逐票消毒。
    防止 125 只票的复权拼接假跳变（±21% 单日）污染胜率/收益/timing。
    """
    store = load_store(**kwargs)
    out = {}
    fixed = 0
    for code, item in (store or {}).items():
        if not isinstance(item, dict):
            out[code] = item
            continue
        snaps = item.get("snaps") or []
        clean = sanitize_snaps(snaps, max_chg)
        if clean is not snaps:
            fixed += 1
        cp = dict(item)
        cp["snaps"] = clean
        out[code] = cp
    return out, fixed


def sanitize_report(store: dict, max_chg: float = MAX_DAY_CHG) -> dict:
    """体检汇总（不修改任何数据）：返回 {dirty, codes: [...]}。"""
    dirty = []
    for code, v in store.items():
        snaps = v.get("snaps") if isinstance(v, dict) else v
        if not snaps:
            continue
        prev, n = None, 0
        for s in snaps:
            try:
                c = float(s.get("close") or 0)
            except (TypeError, ValueError):
                c = 0.0
            if prev is not None and prev > 0 and c > 0 and abs(c / prev - 1) > max_chg:
                n += 1
            if c > 0:
                prev = c
        if n:
            dirty.append({"code": code,
                          "name": (v.get("name") if isinstance(v, dict) else "") or "",
                          "jumps": n})
    dirty.sort(key=lambda x: -x["jumps"])
    return {"dirty": len(dirty), "codes": dirty}


if __name__ == "__main__":
    import argparse
    _ap = argparse.ArgumentParser(description="K线存储体检/修复")
    _ap.add_argument("--prune-bad-keys", action="store_true", help="删除/纠正错误交易所前缀的脏键")
    _ap.add_argument("--build-shards", action="store_true",
                     help="重建按票分片缓存（data/kline_shards/）")
    _ap.add_argument("--refresh-shards", action="store_true",
                     help="增量刷新按票分片缓存（只改末根日期变化的票）")
    _ap.add_argument("--shard-bars", type=int, default=SHARD_BARS, help="每票保留根数")
    _ap.add_argument("--dry", action="store_true")
    _a, _ = _ap.parse_known_args()
    if _a.prune_bad_keys:
        r = prune_bad_keys(dry=_a.dry)
        print("脏键 %d 个 → %s；剩余 %d 只" % (r["n"], r["fixed"], r["keys"]))
        raise SystemExit(0)
    if _a.build_shards:
        build_shards(bars=_a.shard_bars)
        raise SystemExit(0)
    if _a.refresh_shards:
        refresh_shards(load_store(raw=True), bars=_a.shard_bars)
        raise SystemExit(0)
    p = store_path()
    print("store_path:", p)
    print("exists:", os.path.isfile(p))
    if os.path.isfile(p):
        d = load_store()
        print("股票数:", len(d))
        h = sanitize_report(d)
        print("脏票数:", h["dirty"], "前5:", h["codes"][:5])
