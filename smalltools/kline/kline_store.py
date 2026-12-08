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


def _source_mode():
    """DATA_SOURCE 档位：环境变量优先，其次 exe「强制选择」落盘档位 data/qmt_bridge/data_source.flag。

    frozen 态档位文件在 exe 同级 data/ 下（与 qmt_kline_store.json 同目录）。
    """
    env = os.environ.get("DATA_SOURCE")
    if env:
        return env.strip().upper()
    try:
        if getattr(sys, "frozen", False):
            base = os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "data")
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
    from kline import kline_clean as KC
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
                if r > KC.EXTREME_UP or r < KC.EXTREME_DOWN:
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
        clean = KC.clean_snaps(sanitize_snaps(snaps))
        if clean is not snaps:
            cp = dict(item)
            cp["snaps"] = clean
            out[code] = cp
    _CLEAN_MEMO["key"] = key
    _CLEAN_MEMO["data"] = out
    return out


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
    _ap.add_argument("--dry", action="store_true")
    _a, _ = _ap.parse_known_args()
    if _a.prune_bad_keys:
        r = prune_bad_keys(dry=_a.dry)
        print("脏键 %d 个 → %s；剩余 %d 只" % (r["n"], r["fixed"], r["keys"]))
        raise SystemExit(0)
    p = store_path()
    print("store_path:", p)
    print("exists:", os.path.isfile(p))
    if os.path.isfile(p):
        d = load_store()
        print("股票数:", len(d))
        h = sanitize_report(d)
        print("脏票数:", h["dirty"], "前5:", h["codes"][:5])
