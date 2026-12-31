# -*- coding: utf-8 -*-
"""
XML DAG Python 引擎 —— APK usecase XML 的 Python 执行端（选股主线）。

归置（2026-09-07）：XML DAG = 选股主线。本引擎与它的单一事实源 XML 同居
app/src/main/assets/usecases/（主仓库版本管理），exe(AutoQuant) 与
smalltools(PC 桥/盘段守护) 两端都指向此处 import/调用；smalltools 旧选股
引擎仅作对照参考（非主线）。本文件内自举定位 smalltools 目录以桥接其引擎
函数；本目录中的 .py 会被 APK 侧 listUseCases/listPipelines 的
"_usecase.xml"/"_pipeline.xml" 后缀过滤自动忽略，不会被打包执行或解析。

设计：直接解析本目录 assets/usecases/*.xml（单一事实源），APK 改 XML 后
exe/PC 无需改代码即可同步。与 smalltools 引擎桥接：
  - data_import / market_context / adaptive_params / stock_pool / pool_filter
    / market_ma_unified / candidate_pool / signal_merge / sector_boost / bounce
    / strict_selection / ancestral_rules / inst_tips / smart_money / news_guard
    / generate_orders / swap_weak / position_merge / etf_gate / etf_dip_signal
    / etf_exit_policy 等映射到 smalltools 函数或同构实现。
  - 依赖 Android 特有上下文（AI/新闻/持仓）的 node 在回测中降级为"通过/空操作"
    并记录到 ctx.notes。

用法（调用方需把本目录 app/src/main/assets/usecases 加入 sys.path）：
    import usecase_pipeline as up
    runner = up.UseCaseRunner(usecase_id="etf_dip", cache=cache)
    result = runner.run(with_stages=True)   # -> {orders, market_state, stages, ...}
"""
import ast
import hashlib
import importlib
import json
import logging
import os
import sys
import time
import xml.etree.ElementTree as ET
from kline import kline_store as _kline_store 

_HERE = os.path.dirname(os.path.abspath(__file__))
USECASES_DIR = _HERE   # 与 usecase/pipeline XML 单一事实源同目录

# 自举：向上定位仓库根（含 smalltools 的祖先目录），供 _st() 桥接 smalltools 引擎。
_REPO_ROOT = _HERE
for _ in range(12):
    if os.path.isdir(os.path.join(_REPO_ROOT, "smalltools")):
        break
    _parent = os.path.dirname(_REPO_ROOT)
    if _parent == _REPO_ROOT:
        break
    _REPO_ROOT = _parent
_SMALLTOOLS_DIR = os.path.join(_REPO_ROOT, "smalltools")
for _p in (_HERE, _SMALLTOOLS_DIR):
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

# 2026-12-02：smalltools 模块已分批迁入 bt/trade/fund/tools/securities 子目录，
# 裸名 import（_board_pos_gate/_dead_cat 等）必须先注册一级子目录，否则静默失效。
try:
    from util import bootstrap as _bs_path 
    _bs_path.ensure_path()
except Exception:
    pass

# 死猫跳（下跌中继）实时检测器：连跌8-9天后弱反弹=选股风险信号（回测见 streak_rebound_bt.py）
try:
    from tools.dead_cat import current_state as _dc_current_state
except Exception:
    _dc_current_state = None


def _st(name):
    """加载 smalltools 顶层模块（smalltools 目录无 _init__.py，按顶层包导入）。"""
    return importlib.import_module(name)


# ──────────────────────────────────────────────────────────────────────────
# 2026-10-25 DAG 执行日志（用户需求：每一个 pipeline / 每个节点的进出都要打印）
#   开关：环境变量 DAG_LOG=0 全关（默认开）；DAG_LOG=debug 额外打印输入条数。
#   输出：stdout（守护日志 / PC 控制台 / exe 控制台），格式统一便于 grep：
#     ▶ Pipeline 开始 / ● 节点完成 / ✗ 节点失败 / ⊘ 跳过 / ◀ Pipeline 完成 / ■ usecase 完成
# ──────────────────────────────────────────────────────────────────────────
_LOG = logging.getLogger("dag")

# 2026-11-04 撤回「四相/DAG 双标签」：DAG 是**共用执行引擎**，标签保持统一 `[DAG]`。
# 想区分这一轮跑的是新链还是三态，看正文即可：
#   四相链 = `phase_a_prior → phase_b_screen → phase_c_score → phase_d_veto → phase_e_exec`
#            usecase 名形如 `phase_short_oscillation`；
#   三态链 = `short/mid/long_term_{bullish,oscillation,bearish}_pipeline`。
if not _LOG.handlers:
    _h = logging.StreamHandler(stream=sys.stdout)
    _h.setFormatter(logging.Formatter("[DAG %(asctime)s] %(message)s", "%H:%M:%S"))
    _LOG.addHandler(_h)
    _LOG.propagate = False
_DAG_LEVEL = (os.environ.get("DAG_LOG", "1") or "1").lower()
_LOG.setLevel(logging.WARNING if _DAG_LEVEL == "0" else logging.INFO)


def _cnt(x):
    """估算一个节点输出的「条数」，供进出日志统一展示（0/None 也可读）。"""
    if x is None:
        return 0
    if isinstance(x, (list, tuple, set)):
        return len(x)
    if isinstance(x, dict):
        for k in ("rows", "orders", "holdings", "watch", "scored", "picks", "candidates"):
            v = x.get(k)
            if isinstance(v, (list, tuple, set)):
                return len(v)
        return len(x)
    if hasattr(x, "shape"):
        try:
            return int(x.shape[0]) if len(x.shape) else 1
        except Exception:  # noqa: BLE001
            return 1
    return 1


def _dag(msg, level="info"):
    try:
        getattr(_LOG, level)(msg)
    except Exception:  # noqa: BLE001
        pass


# ──────────────────────────────────────────────────────────────────────────
# 2026-11-01 分相日志（用户需求：log 与参数都按「相 -> pipeline」存储）
#   与 _dag 双写：_dag 保持时间序 stdout（便于整体回溯一次运行），
#   本函数产出结构化旁路 JSONL（便于按相统计「这一相砍了多少票、耗时多少」）。
#   落盘：data/_logs/dag/<YYYYMMDD>/<相>/<pipeline>.jsonl
#   开关：环境变量 DAG_EV=0 关闭旁路（默认开）
#   相归属由 smalltools/phase/phase_registry.py 统一裁定（module/node_id -> 相）。
# ──────────────────────────────────────────────────────────────────────────
_PHREG = None
_RUN_ID = None


def _phreg():
    """懒加载四相注册表；缺失时静默降级（分相日志不写，主流程不受影响）。"""
    global _PHREG
    if _PHREG is None:
        try:
            _PHREG = _st("phase.phase_registry")
        except Exception:  # noqa: BLE001
            _PHREG = False
    return _PHREG or None


def _run_id():
    global _RUN_ID
    if _RUN_ID is None:
        _RUN_ID = time.strftime("%Y%m%d_%H%M%S")
    return _RUN_ID


def _dag_ev(pipeline, node="", module="", event="", out=None, inp=None,
            ms=None, level="info", phase="", n_out=None):
    """写一条分相结构化日志（失败静默，绝不阻断 DAG 执行）。

    n_out：已算好的「条数」。用于相汇总 / pipeline 级事件 —— 这些地方传的是
    纯整数，若走 _cnt 会被当成标量算成 1（_cnt(220) == 1），日志就失真了。
    """
    if os.environ.get("DAG_EV", "1") == "0":
        return
    reg = _phreg()
    if not reg:
        return
    try:
        ph = phase or reg.phase_of(module=module, node_id=node)
        # pipeline 名统一为「去目录去扩展名」：t_mix.xml / sub/t_mix.xml 都归到 t_mix.jsonl，
        # 否则同一条链会因为调用方写法不同而散落成多个文件。
        _pl = os.path.basename(str(pipeline or "_")).strip() or "_"
        if _pl.lower().endswith(".xml"):
            _pl = _pl[:-4]
        if not _pl:
            _pl = "_"
        _fn = reg.log_file(ph, time.strftime("%Y%m%d"))
        os.makedirs(os.path.dirname(_fn), exist_ok=True)
        rec = {
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
            "run": _run_id(),
            "phase": ph,
            "pipeline": _pl,
            "node": node,
            "module": module,
            "event": event,
            "in": _cnt(inp) if inp is not None else None,
            "out": (n_out if n_out is not None
                    else (_cnt(out) if out is not None else None)),
            "ms": None if ms is None else round(float(ms), 1),
            "level": level,
        }
        with open(_fn, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001
        pass


# ──────────────────────────────────────────────────────────────────────────
# XML 解析
# ──────────────────────────────────────────────────────────────────────────
class Node:
    """DAG 中的单个算法节点：id 用于 stage 输出寻址，module 分派到 NODE_IMPLS 实现。

    config 来自 XML `<config><param name=... value=.../></config>`，全部为字符串，
    由各节点实现自行转型；APK 端同名节点读同一份 XML，保证双端口径一致。
    """
    __slots__ = ("id", "name", "module", "config")

    def __init__(self, node_id, name, module, config):
        self.id = node_id
        self.name = name
        self.module = module
        self.config = config or {}

    def __repr__(self):
        return "<Node %s:%s>" % (self.id, self.module)


class Pipeline:
    """DagPipeline：nodes + links + 分组（Pipeline 内的节点视为原子子图）。"""

    def __init__(self, pid, name, description=""):
        self.id = pid
        self.name = name
        self.description = description
        self.nodes = {}
        self.links = []          # [(src_id, dst_id)]
        self.deps = {}           # node_id -> set(node_id)
        self.order = []          # 拓扑序

    def add_node(self, node):
        self.nodes[node.id] = node

    def add_link(self, src, dst):
        if src in self.nodes and dst in self.nodes:
            self.links.append((src, dst))
            self.deps.setdefault(dst, set()).add(src)

    def build(self):
        """Kahn 拓扑排序，确定节点的执行顺序 `self.order`。

        入口为入度 0 的节点（无上游依赖），每执行一个节点就将其后继入度 -1；
        同层就绪节点按 XML 中出现顺序 `_xml_index` 稳定排序，保证多次回放结果一致。
        若最终排序数 < 节点总数，说明 XML Link 构成环，直接抛 ValueError 而非静默丢节点。
        """
        deg = {nid: len(self.deps.get(nid, ())) for nid in self.nodes}
        out = {nid: [] for nid in self.nodes}
        for src, dst in self.links:
            out[src].append(dst)
        ready = [nid for nid, d in deg.items() if d == 0]
        ready.sort(key=lambda x: self._node_order(x))
        self.order = []
        while ready:
            nid = ready.pop(0)
            self.order.append(nid)
            for nd in out[nid]:
                deg[nd] -= 1
                if deg[nd] == 0:
                    ready.append(nd)
                    ready.sort(key=lambda x: self._node_order(x))
        if len(self.order) != len(self.nodes):
            raise ValueError("pipeline %s 存在环: 已排 %d/%d"
                             % (self.id, len(self.order), len(self.nodes)))
        return self.order

    def _node_order(self, nid):
        """稳定排序：优先按 XML 中出现顺序。"""
        return self._xml_index.get(nid, 10 ** 9)

    def _set_xml_index(self, idx_map):
        self._xml_index = idx_map


def parse_pipeline(xml_path):
    """解析 DagPipeline XML → Pipeline。"""
    tree = ET.parse(xml_path)
    root = tree.getroot()
    pl = Pipeline(root.get("id", os.path.basename(xml_path)),
                  root.get("name", ""), root.get("description", ""))
    idx = {}
    for nl in root.findall(".//NodeList"):
        for n in nl.findall("Node"):
            cfg = {}
            for c in n.findall("config/param"):
                cfg[c.get("name")] = c.get("value")
            nid = n.get("id")
            idx[nid] = len(idx)
            pl.add_node(Node(nid, n.get("name", ""), n.get("module", ""), cfg))
    pl._set_xml_index(idx)
    for lk in root.findall(".//Links/Link"):
        # 2026-10-25：兼容属性简写 <Link source="a" target="b"/> / <Link from="a" to="b"/>。
        # Kotlin PipelineXmlParser.parseDagEdges 早已同时支持两种写法，Python 端此前只认子元素，
        # 导致简写文件在 PC/exe 上所有边被静默丢弃、退化成「按 XML 顺序串行」。
        src = (lk.findtext("SourceNodeId")
               or lk.get("source") or lk.get("from") or "")
        dst = (lk.findtext("TargetNodeId")
               or lk.get("target") or lk.get("to") or "")
        if src and dst:
            pl.add_link(src.strip(), dst.strip())
    pl.build()
    return pl


USECASE_FILE = {
    "short": "short_term_usecase.xml",
    "short_term": "short_term_usecase.xml",
    "mid": "mid_term_usecase.xml",
    "mid_term": "mid_term_usecase.xml",
    # 2026-11-04：长线三态 usecase/pipeline 已删除，长线只走四相 phase_long_{stake}
    # （这里保留映射做兜底，实际调用方一律传 phase_long_*）。
    "long": "phase_long_oscillation_usecase.xml",
    "long_term": "phase_long_oscillation_usecase.xml",
    "common": "common_usecase.xml",
    # 2026-12-20：screening / closed_loop 老 usecase 已删除，别名同步移除。
}


def load_usecase(usecase_id):
    """读取 usecase XML → {id, name, steps:[(ref, if_cond)], config}。"""
    fname = USECASE_FILE.get(usecase_id, "%s_usecase.xml" % usecase_id)
    path = os.path.join(USECASES_DIR, fname)
    if not os.path.exists(path):
        # 直接给文件名时也支持
        path = os.path.join(USECASES_DIR, usecase_id)
    if not os.path.exists(path):
        raise FileNotFoundError("usecase XML 不存在: %s" % path)
    tree = ET.parse(path)
    root = tree.getroot()
    steps = []
    for p in root.findall(".//steps/pipeline"):
        steps.append((p.get("ref"), p.get("if"), p.get("name", "")))
    cfg = {}
    for c in root.findall("config/param"):
        cfg[c.get("name")] = c.get("value")
    return {"id": root.get("id"), "name": root.get("name"),
            "steps": steps, "config": cfg}


def resolve_usecase_pipeline(usecase_id):
    """按 usecase 的 steps 加载，返回 (usecase_dict, pipeline_files)。"""
    u = load_usecase(usecase_id)
    return u


# ──────────────────────────────────────────────────────────────────────────
# Node 注册表 + 上下文
# ──────────────────────────────────────────────────────────────────────────
class Ctx:
    """跨 pipeline 共享上下文（对齐 APK PipelineContext.stageOutputs）。"""

    def __init__(self, cache=None, asof=None, all_dates=None, date_to_idx=None):
        self.cache = cache or {}
        self.asof = asof
        self.all_dates = all_dates or []
        self.date_to_idx = date_to_idx or {}
        self.stage_outputs = {}       # node_id -> 输出
        self.adaptive = {}            # 自适应参数
        self.market = {}              # 大盘状态
        self.direction = "UNKNOWN"    # BULLISH/OSCILLATION/BEARISH
        self.orders = []              # 最终订单
        self.notes = []               # 降级/跳过记录
        self.stock_pool = []          # 股票池 [secid, ...]
        self.candidates = []          # 候选池（带评分）
        self.node_configs = {}        # module -> config（pipeline 内聚合，供 signal_merge 覆盖参数）
        self.event_state = None       # 事件状态（懒计算缓存：active 列表/关键词效应）
        self.limit_stats = None       # 2026-09-28 涨停/跌停密度信号（不被 market_context 重赋值冲掉）

    def stage(self, nid, val):
        self.stage_outputs[nid] = val

    def get(self, nid, default=None):
        return self.stage_outputs.get(nid, default)


NODE_IMPLS = {}   # module -> fn(ctx, node, inputs) -> output

# 消融实验开关（2026-11-01）：PHASE_DROP="n_strict,n_ai" 时这些 node 整体跳过，
# 输出直接透传上游。用途 = 判断某个验证节点到底有没有正贡献（牛/震荡/熊分桶看前向收益）。
# 只影响 DAG 编排，不改任何算法实现，所以「关掉」与「删掉该 Node」等价。
_DROP_SET = set(x.strip() for x in os.environ.get("PHASE_DROP", "").split(",") if x.strip())


def register(*modules):
    """节点注册表装饰器：一个实现函数可绑定多个 XML module 名（兼容历史别名）。

    注册后 `NODE_IMPLS[module] = fn(ctx, node, inputs) -> output`，
    UseCaseRunner.run() 按拓扑序查表执行并把输出写入 ctx.stage(node.id, ...)。
    """
    def deco(fn):
        for m in modules:
            NODE_IMPLS[m] = fn
        return fn
    return deco


def _semantic_digest(path):
    """单个引擎文件的【语义】摘要（20 字节 sha1）：

      · `.py`  → `ast.dump(ast.parse(src))`：排除注释/空白/缩进/换行风格，
                 保留全部代码语义（含 docstring，文档变化亦代表引擎版本推进）；
      · `.xml` → `ElementTree.canonicalize`：排除注释/空白、属性顺序归一；
    两者解析失败则退化为原文 sha1（宁严不漏）。

    为何不直接 hash 字节：改个注释/空行就让归档被判「过期」，告警会被习惯性忽略，
    机制等于失效；语义摘要只在「代码/流水线真的变了」时变化。
    """
    src = None
    try:
        with open(path, "r", encoding="utf-8") as fh:
            src = fh.read()
    except (OSError, UnicodeDecodeError):
        src = None
    if src is not None:
        try:
            if path.lower().endswith(".xml"):
                norm = ET.canonicalize(xml_data=src, strip_text=True)
            else:
                norm = ast.dump(ast.parse(src))
            return hashlib.sha1(norm.encode("utf-8")).digest()
        except Exception:  # noqa: BLE001 — 语法错误/DTD 实体等异常路径统一回退
            pass
    try:
        with open(path, "rb") as fh:
            return hashlib.sha1(fh.read()).digest()
    except OSError:
        return b"missing"


def engine_fingerprint():
    """引擎指纹：本文件 + 同目录全部 `*_usecase.xml`/`*_pipeline.xml` 的【语义】sha1。

    用途（2026-09-13）：DAG 归档 `dag_screen_latest.json` 写入本指纹；consumers 比对
    「归档指纹 vs 现引擎指纹」，不一致即说明引擎/XML 在归档生成后又被改过 —— 归档结果
    由旧版本引擎产出，不可直接展示。事故复盘：
      · 09-12 12:05 归档：`n_direction`(下跌趋势剔除) 静默透传 → 选出 9.11 -5% 大跌票；
      · 09-13 12:40 归档：缺 6 个 P1 节点(seasonality/leader/sector_pool/crossday/
        rotation_penalty/defensive)，`degraded=true`；同日 14:15 补齐实现后同 asof
        重跑订单即漂移（中线 5 只 → 4 只），说明「asof 相同」不等于「结果可复现」。
    摘要口径见 `_semantic_digest`：不取 mtime（避免 clone/checkout 误报），也不取原始
    字节（避免注释/格式误报）；已注册 module 数一并计入，module 增减（=引擎能力变化）
    本身也改变指纹。返回 16 位十六进制短串。
    """
    files = ["usecase_pipeline.py"]
    try:
        files += sorted(f for f in os.listdir(_HERE)
                        if f.endswith(("_usecase.xml", "_pipeline.xml")))
    except OSError:
        pass
    h = hashlib.sha1()
    h.update(("modules=%d|" % len(NODE_IMPLS)).encode("utf-8"))
    for f in files:
        h.update(f.encode("utf-8") + b"|")
        h.update(_semantic_digest(os.path.join(_HERE, f)))
        h.update(b"|")
    return h.hexdigest()[:16]


def dag_engine_stale(dag):
    """比对归档引擎指纹 vs 现引擎指纹；不一致返回 (归档fp, 现fp)，一致/无指纹返回 None。

    归档由旧版本引擎/XML 产出时（改过引擎却没重跑），选股结果与设计不符，不可直接采纳；
    `built_at`/`cache_last` 只保证「数据新鲜」，管不住「引擎版本」。
    本函数纯本地（只读本目录文件，绝不触网），供守护/自检/回放/复盘等所有消费端复用 ——
    `self_review.py` 等模块明确「不 import _publish_candidates（顶层会拉起 network）」，
    故算法落在此处而非 smalltools 侧。
    """
    arch = (dag or {}).get("engine_fingerprint") if isinstance(dag, dict) else None
    if not arch:
        return None
    now = engine_fingerprint()
    return (arch, now) if now != arch else None


def _inputs(ctx, node):
    """读取该节点所有上游输出（供实现消费）。"""
    return ctx.stage_outputs


def _asof_store(asof, _cache={}):
    """按 asof 截断的 kline_store（回测去未来函数）。

    2026-11-04 修：`main_force_stage` / `main_force_continuity` 原来直接
    `load_store()` 读**全量历史**，回测锚点上 `snaps[-120:]` 含 asof 之后的 K 线
    → 主力阶段（BUILD/PULL/WASH/DUMP）偷看了未来，三态中线链的所有回测数字被污染。
    改为按 `ctx.asof` 截断；asof 为空（实盘）时返回全量，行为不变。
    """
    if not asof:
        from kline.kline_store import load_store          # noqa: PLC0415
        return load_store()
    if asof in _cache:
        return _cache[asof]
    from kline.kline_store import load_store              # noqa: PLC0415
    store = load_store() or {}
    out = {}
    for code, ent in store.items():
        snaps = [s for s in (ent.get("snaps") or []) if (s.get("date") or "") <= asof]
        if snaps:
            out[code] = {"name": ent.get("name") or code, "snaps": snaps}
    _cache.clear()                                   # 只保留当前锚点，避免逐锚点累积
    _cache[asof] = out
    return out


# ──────────────────────────────────────────────────────────────────────────
# 通用/降级 node（依赖 Android 上下文的，回测中降级）
# ──────────────────────────────────────────────────────────────────────────
@register("bg_manager", "news_strength", "news_guard", "candle_pattern",
          "financial_health", "inst_tips", "crosstab_publish",
          "intraday_analysis", "zipline_factor", "multi_period_hot",
          "heat_score", "market_sector_leaders", "real_holding_eval",
          "holding_diagnostic", "holding_prediction", "stock_deep_analysis",
          "sector_relative_pe",
          # ── t_trade / real_holding 链路（2026-09-13）：均为「Android 运行时」节点 ──
          #    入参全部来自 Room 持仓库(strategyTradeOrderDao/tTradeRecordDao/
          #    realPositionDao) + 实时行情 + 分时 + 墙上时钟时段，PC 回测均无此数据源，
          #    故按既有约定声明式透传（原因见 _PASSTHROUGH_WHY）。
          # 2026-09-29：t1_auto_sell **已移植到 Python**（见下方 _t1_auto_sell），
          # 不再降级透传 —— PC/exe 的超短 T+1 自动卖出此前是空的。
          # 2026-10-07：做T链的 t_holdings_load / t_inst_intent / t_signal_synthesize /
          # t_recommend_save / t_trade_eval 以及复用的 candle_pattern / news_strength /
          # news_guard 已由 smalltools/t/t_trade_usecase.py 在本文件末尾
          # register_t_trade_modules() 覆盖注册真实现：仅在检测到 t_hold（做T链）时生效，
          # 选股主线仍走本 _passthrough，行为不变。详见 smalltools/SCRIPTS.md。
          "t_trade_eval", "sector_leader_analysis",
          "t_holdings_load", "t_inst_intent", "t_signal_synthesize", "t_recommend_save")
def _passthrough(ctx, node, inputs):
    """回测中无对应数据的 node：透传，记录降级。

    2026-11-01 修：原来返回 None —— 名字叫「透传」，实际把候选清空了。三态里这些
    节点后面还有多级 `ctx.get(a) or ctx.get(b)` 兜底，所以没暴露；四相 C 相把它们
    串成一条直线后，第一个返回 None 的节点就把整条链截断（D 相拿到 0 只）。
    """
    why = _PASSTHROUGH_WHY.get(node.module, "无回测数据")
    ctx.notes.append("[%s] %s %s，已降级为透传" % (node.id, node.module, why))
    return inputs if inputs else (ctx.get(node.id) or [])


# 声明式透传的原因表（让审计报告自解释：是「代码缺失」还是「数据源缺失」）
_PASSTHROUGH_WHY = {
    "t_holdings_load": "需 Android Room 持仓库（realPositionDao + strategyTradeOrderDao），PC 无持仓库",
    "t_inst_intent": "需真实持仓（Android Room strategyTradeOrderDao）+ 日内快照，PC 无持仓库",
    "t_signal_synthesize": "需真实持仓 + 实时行情 + 分时 + K线形态（Android），PC 无持仓库",
    "t_recommend_save": "需写入 Android Room t_trade_recommendations 表并推送微信，PC 无此表",
    "t_trade_eval": "需真实持仓（Android Room realPositionDao）+ TTradeEngine 实时快照",
    "sector_leader_analysis": "需 SectorSignalStore（Android 盘中每 10 分钟刷新的板块龙头状态）",
}


@register("data_import")
def _data_import(ctx, node, inputs):
    min_snaps = int(node.config.get("minSnapshots", 100))
    ok = {cid for cid, e in ctx.cache.items()
          if len(e.get("snaps", [])) >= min_snaps}
    ctx.stage("n_pool_hint", sorted(ok))
    return len(ok)


@register("market_context", "a_market_analysis", "market_direction")
def _market_direction(ctx, node, inputs):
    """大盘方向：复用 smalltools 大盘状态推断（BULLISH/OSCILLATION/BEARISH）。"""
    market_state = _st("bt.regime.full_cycle_backtest").market_state
    idx_snaps = {s: ctx.cache.get(s, {}).get("snaps", [])
                 for s in ("sh000001", "sz399001", "sz399006")}
    st = market_state(idx_snaps, ctx.asof, ctx.all_dates, ctx.date_to_idx)
    if isinstance(st, dict):
        s = st.get("state", "OSCILLATION")
    else:
        s = str(st)
    # 2026-10-25 修：market_state() 会返回 "CRASH"（近 6 日三指数均跌 ≤ -4%），
    # 但三态 pipeline 的 if 只认 BULLISH/OSCILLATION/BEARISH → CRASH 日三条全跳过、
    # 一股不选（回测锚点为 CRASH 时订单恒为 0 的根因）。与 9 格卖出矩阵同口径归入 BEARISH。
    if s in ("CRSH", "CRASH"):
        s = "BEARISH"
    # 2026-10-25：XML 的 if 条件统一写 `${n_market_direction}.direction`，而本节点历史上
    # 只输出 state → `_eval_if` 取不到 direction 就回退 ctx.direction，**播种到新 runner
    # 时 ctx.direction=UNKNOWN，导致三态步骤全跳过**（「刷新三大周期没执行」根因之一）。
    # 这里同时输出 direction 键，让 XML 契约与实际数据一致（APK 端同构修复）。
    ctx.market = {"state": s, "direction": s, "detail": st}
    if s in ("BULLISH", "OSCILLATION", "BEARISH"):
        ctx.direction = s
    return ctx.market


@register("limit_stats")
def _limit_stats_node(ctx, node, inputs):
    """涨停/跌停密度 + 变盘信号（2026-09-28 新增）：运行期从 ctx.cache 算 asof 当日密度。

    写入 ctx.market['limit_stats'] 与 stage 'n_limit_stats'，所有下游节点 / usecase 可读。
    不依赖 limit_stats.json；limitStats=false 可关闭主动选股参与。
    """
    sig = _st("stats.limit_stats").signal_from_cache(ctx.cache, ctx.asof)
    if sig:
        ctx.limit_stats = sig
        ctx.market["limit_stats"] = sig
        ctx.stage("n_limit_stats", sig)
        if str(node.config.get("verbose", "false")).lower() == "true":
            ctx.notes.append("[%s] 🔶 变盘信号：%s 涨停%.1f%%/跌停%.1f%% → %s"
                             % (node.id, sig["date"], sig["up_pct"],
                                sig["dn_pct"], sig["bias"]))
    return sig


@register("adaptive_params")
def _adaptive_params(ctx, node, inputs):
    """大盘分析+自适应参数：按方向给周期参数。"""
    state = ctx.direction
    base = dict(lookbackDays=60, convergenceThreshold=2.5, useMA60=True,
                volumeBreakoutRatio=2.0, minDrawdownPct=20.0, requireChangePct=True,
                convergenceDurationDays=10, convergenceDurationRatio=0.8,
                swingLeftN=5, swingRightN=2, requireAboveAllMAs=True,
                requireThreeDayConfirm=True, minPassCount=6, allowQuietRise=True)
    if state == "BULLISH":
        base.update(convergenceThreshold=3.75, requireThreeDayConfirm=False)
    elif state == "BEARISH":
        base.update(convergenceThreshold=2.0, minDrawdownPct=25.0)
    ctx.adaptive = base
    return base


@register("stock_pool", "pool_filter")
def _stock_pool(ctx, node, inputs):
    """股票池：缓存全量（排除指数）+ 名称黑名单。"""
    if not ctx.stock_pool:
        pool = [cid for cid in ctx.cache
                if not cid.startswith(("sh000", "sz399", "sh880", "bj"))
                and len(ctx.cache[cid].get("snaps", [])) >= 20]
        black = ("ST", "PT", "退", "北交")
        pool = [c for c in pool
                if not any(b in (ctx.cache[c].get("name") or "").upper() for b in black)]
        ctx.stock_pool = pool
    return ctx.stock_pool


@register("market_ma_unified")
def _market_ma_unified(ctx, node, inputs):
    """大盘均线统一检查：BULLISH 要求上证/深证站上 MA20。"""
    def above_ma20(cid):
        snaps = ctx.cache.get(cid, {}).get("snaps", [])
        if len(snaps) < 20:
            return False
        ma20 = sum(s["close"] for s in snaps[-20:]) / 20
        return snaps[-1]["close"] >= ma20
    ok = above_ma20("sh000001") and above_ma20("sz399001")
    return {"above_ma20": ok}


@register("index_deviation")
def _index_deviation(ctx, node, inputs):
    """四指数起点归一化偏离检测（2026-09-29 新增，变盘/风格轮动信号）。

    计算 上证/深证/创业板/科创50（沪深300 若存在也纳入）各自从起点归一化到 100，
    比较 科创50 / 创业板 相对 上证 的累计偏离：
      · 科创50 累计跑赢上证过多（> +thrHot）→ 科技过热 → 降/清仓科技（REDUCE）
      · 科创50 累计跑输上证过多（< -thrCold）→ 科技超跌 → 加仓科技（ADD）
      · 中间 → NEUTRAL
    同时给近 slopeDays 日 divergence 斜率，判断是否正在加速偏离（变盘前兆）。
    输出 stage：{techSignal, pairs{cid:{dev,rel,slope20,signal}}, text}
    下游（style_rotation / orders）可消费 techSignal 做科技仓位倾斜。
    """
    cfg = node.config or {}
    thr_hot = float(cfg.get("thrHot") or 10.0)
    thr_cold = float(cfg.get("thrCold") or -8.0)
    slope_days = int(cfg.get("slopeDays") or 20)
    base = str(cfg.get("base") or "sh000001")
    tech_idx = [c.strip() for c in
                (cfg.get("tech") or "sh000688,sz399006,sh000300").split(",") if c.strip()]
    cache = ctx.cache or {}
    # 数据源优先级：① data/index_market.json（四指数在线缓存，与「大盘4指数图」同源，
    #   含 sh000300 沪深300）② ctx.cache（kline_store）——kline_store 无 sh000300，
    #   故必须走 ① 才能凑齐四指数（2026-09-29：沪深300 已在 index_market.json，无需补库）。
    imc_cache = {}
    try:
        from market import index_market_chart as _imc 
        imc_cache = (_imc._load_cache() or {}).get("codes") or {}
    except Exception:  # noqa: BLE001
        imc_cache = {}

    def _ent(cid):
        return (imc_cache.get(cid) or cache.get(cid) or {})

    names = {cid: (_ent(cid).get("name") or cid) for cid in [base] + tech_idx}

    series, common = {}, None
    for cid in [base] + tech_idx:
        snaps = _ent(cid).get("snaps") or []
        if not snaps:
            continue
        dmap = {s["date"]: s["close"] for s in snaps if s.get("close")}
        series[cid] = dmap
        common = set(dmap.keys()) if common is None else (common & set(dmap.keys()))
    if not series or base not in series or not common:
        out = {"techSignal": "NEUTRAL", "text": "指数数据不足，跳过"}
        ctx.stage(node.id, out)
        return out

    dates = sorted(common)
    norm = {}
    for cid, dmap in series.items():
        c0 = dmap[dates[0]]
        if not c0:
            continue
        norm[cid] = [dmap[d] / c0 * 100.0 for d in dates]
    base_n = norm.get(base)
    if not base_n:
        out = {"techSignal": "NEUTRAL", "text": "基准指数缺失，跳过"}
        ctx.stage(node.id, out)
        return out

    out = {"base": base, "baseName": names.get(base), "asof": dates[-1], "pairs": {}}
    for cid in tech_idx:
        if cid not in norm:
            continue
        tn = norm[cid]
        dev = tn[-1] - base_n[-1]                       # 累计偏离（百分点，起点均为100）
        rel = (tn[-1] / base_n[-1] - 1) * 100.0
        slope = 0.0
        if len(dates) > slope_days:
            slope = (tn[-1] - base_n[-1]) - (tn[-1 - slope_days] - base_n[-1 - slope_days])
        signal = "NEUTRAL"
        if dev > thr_hot:
            signal = "REDUCE"
        elif dev < thr_cold:
            signal = "ADD"
        out["pairs"][cid] = {"name": names.get(cid), "dev": round(dev, 2),
                             "rel": round(rel, 2), "slope20": round(slope, 2), "signal": signal}
    primary = out["pairs"].get("sh000688") or out["pairs"].get("sz399006")
    out["techSignal"] = primary["signal"] if primary else "NEUTRAL"
    parts = []
    for cid, p in out["pairs"].items():
        parts.append("%s %+.1f%%(20日斜率%+.1f)→%s" % (
            p["name"], p["dev"], p["slope20"],
            "降仓科技" if p["signal"] == "REDUCE" else ("加仓科技" if p["signal"] == "ADD" else "中性")))
    out["text"] = "四指数归一化偏离：" + "；".join(parts)
    ctx.stage(node.id, out)
    ctx.notes.append("[%s] 📐 指数偏离 %s：%s" % (node.id, out["techSignal"], out["text"]))
    return out


@register("holding_guard")
def _holding_guard(ctx, node, inputs):
    return {"holdings": []}


# ──────────────────────────────────────────────────────────────────────────
# 选股核心 node —— 桥接 smalltools 引擎
# ──────────────────────────────────────────────────────────────────────────
_PERIOD_TO_CN = {"short": "短线", "mid": "中线", "long": "长线"}


@register("candidate_pool")
def _candidate_pool(ctx, node, inputs):
    """候选池过滤：ST/主板/板块代理过滤（对齐 smalltools extra_filter 中文周期口径）。"""
    extra_filter = _st("screen.pool_filters").extra_filter
    pool = ctx.stock_pool or _stock_pool(ctx, node, inputs)
    cn = _PERIOD_TO_CN.get(ctx.adaptive.get("period", "short"), "短线")
    cands = []
    for cid in pool:
        r = extra_filter(cid, ctx.cache[cid].get("name", ""), {},
                         cn, ctx.cache, ctx.all_dates, ctx.date_to_idx, ctx.asof)
        if r is not None and r is not False:
            cands.append(cid)
    # 板块精选池并入（对齐 APK CandidatePoolNode 合并 sectorStockCodes 口径）
    sec_codes = ctx.get("sector_stock_codes") or []
    added = []
    for cid in sec_codes:
        if cid in cands or cid not in ctx.cache:
            continue
        r = extra_filter(cid, ctx.cache[cid].get("name", ""), {},
                         cn, ctx.cache, ctx.all_dates, ctx.date_to_idx, ctx.asof)
        if r is not None and r is not False:
            cands.append(cid)
            added.append(cid)
    if added:
        ctx.notes.append("[%s] 🧺 板块精选池并入候选 %d 只" % (node.id, len(added)))
    # 2026-12-18：板块 ETF 趋势闸门（ETF 数据陈旧时自动用板块成分代理）
    if str((node.config or {}).get("etfTrendGate", "true")).lower() in ("1", "true", "yes", "on"):
        try:
            _tp = os.path.join(os.getcwd(), "data", "etf_sector_trend.json")
            if os.path.isfile(_tp):
                with open(_tp, encoding="utf-8") as _f:
                    _tr = json.load(_f) or {}
                if not _tr.get("stale"):
                    _down = {str(k)[-6:] for k, v in (_tr.get("stock_overrides") or {}).items()
                             if (v or {}).get("trend") == "down"}
                    # 2026-12-30：板块层早盘承接豁免（bt/t_sector_gate_early_bt.py），
                    # 09:30~10:00 有放量拉起/低开近BOLL下沿确认的票保留入候选，仍过选股后续闸
                    _exempt = {str(c)[-6:] for c in (_tr.get("early_absorb_exempt") or [])}
                    if _down and "0930" <= time.strftime("%H%M") <= "1000":
                        try:
                            _st = os.path.join(os.getcwd(), "smalltools")
                            if _st not in sys.path:
                                sys.path.insert(0, _st)
                            from t import early_absorb as _EA
                            for _c in cands:
                                _c6 = str(_c)[-6:]
                                if _c6 in _down and _c6 not in _exempt and _EA.confirm(_c6).get("ok"):
                                    _exempt.add(_c6)
                        except Exception:  # noqa: BLE001
                            pass
                    if _down:
                        _before = len(cands)
                        cands = [c for c in cands if str(c)[-6:] not in _down or str(c)[-6:] in _exempt]
                        if _before != len(cands):
                            ctx.notes.append("[%s] 📉 板块趋势向下排除 %d 只（%s，asof %s；早盘承接豁免 %d 只）"
                                             % (node.id, _before - len(cands),
                                                _tr.get("proxy") or "etf", _tr.get("as_of"),
                                                len(_exempt & _down)))
        except Exception:  # noqa: BLE001
            pass
    ctx.candidates = cands
    return cands


_XML_PARAM_KEYS = {
    "convergenceThreshold": "convergenceThreshold", "useMA60": "useMA60",
    "convergenceDurationDays": "convergenceDurationDays",
    "convergenceDurationRatio": "convergenceDurationRatio",
    "volumeBreakoutRatio": "volumeBreakoutRatio",
    "minChangePct": "minChangePct", "requireChangePct": "requireChangePct",
    "minDrawdownPct": "minDrawdownPct", "requireCloseAboveConvergenceTop": "requireCloseAboveConvergenceTop",
    "requireOpenBelowMAs": "requireOpenBelowMAs", "requireThreeDayConfirm": "requireThreeDayConfirm",
    "swingLeftN": "swingLeftN", "swingRightN": "swingRightN",
    "lookbackDays": "lookbackDays", "minPassCount": "minPassCount",
    "allowQuietRise": "allowQuietRise", "quietVolumeRatio": "quietVolumeRatio",
    "requireAboveAllMAs": "requireAboveAllMAs",
    "allowStableDip": "allowStableDip",
    "period": "period",
}


def _xml_params(node, base_params):
    """用 XML node config 覆盖 PARAMS 中的同名键（对齐 APK 参数化粘合引擎）。"""
    p = dict(base_params)
    for k in _XML_PARAM_KEYS:
        v = (node.config or {}).get(k)
        if v is None:
            continue
        if k in ("useMA60", "requireChangePct", "requireCloseAboveConvergenceTop",
                 "requireOpenBelowMAs", "requireThreeDayConfirm", "allowQuietRise",
                 "requireAboveAllMAs", "allowStableDip"):
            p[k] = str(v).lower() == "true"
        elif k == "period":
            p["period"] = v
        elif k in ("convergenceDurationDays", "swingLeftN", "swingRightN",
                   "lookbackDays", "minPassCount"):
            p[k] = int(float(v))
        else:
            try:
                p[k] = float(v)
            except ValueError:
                p[k] = v
    return p


# usecase 周期 key -> smalltools PARAMS 键（原实现 mid/long 错误落到"短线"基线，
# 导致中线/长线 DAG 回测参数错配。2026-09-04 修复按周期取对应 PARAMS。）
_PERIOD_PARAM_KEY = {"short": "短线", "mid": "中线", "long": "长线"}

_TF_GUARD_MEMO = {}


def _tf_guard_cfg(period):
    """牛市出单二次过滤 guard（对齐 _self_fit_pipeline.scan_day 的部署口径）：
    读 backtest_params.json trend_follow[中文周期].guard_chg/guard_vr。
    未配置/缺失 → (0.0, 0.0) 表示不过滤。按文件 mtime 缓存。"""
    path = os.path.normpath(os.path.join(_REPO_ROOT, "app", "src", "main",
                                         "assets", "backtest_params.json"))
    try:
        mt = os.path.getmtime(path)
    except OSError:
        return 0.0, 0.0
    hit = _TF_GUARD_MEMO.get(period)
    if hit and hit[0] == mt:
        return hit[1]
    gchg = gvr = 0.0
    try:
        with open(path, encoding="utf-8") as f:
            tf = (json.load(f).get("trend_follow") or {}).get(
                _PERIOD_PARAM_KEY.get(period, "短线")) or {}
        gchg = float(tf.get("guard_chg", 0.0) or 0.0)
        gvr = float(tf.get("guard_vr", 0.0) or 0.0)
    except (OSError, ValueError, TypeError):
        pass
    _TF_GUARD_MEMO[period] = (mt, (gchg, gvr))
    return gchg, gvr


@register("signal_merge")
def _signal_merge(ctx, node, inputs):
    """信号合并：策略动态注入（对齐 APK signal_merge）。

    牛市 → 趋势跟随引擎（S4 强反转）；震荡/熊市 → 参数化粘合引擎
    （XML strict_selection config 覆盖 PARAMS，对齐 APK 六项严选参数）。
    """
    period = ctx.adaptive.get("period", "short")
    mode = "short"
    trend_follow_scan = _st("screen.trend_proto").trend_follow_scan
    bg = _st("backtest.backtest_guangmo")
    analyze_snaps, PARAMS = bg.analyze_snaps, bg.PARAMS
    base = PARAMS.get(_PERIOD_PARAM_KEY.get(period, "短线"), PARAMS["短线"])
    cfg = ctx.node_configs.get("strict_selection") or node.config
    base = _xml_params(type("_n", (), {"config": cfg}), base)
    # 事件驱动：活跃宏观事件的强受益关键词注入 analyze 放宽通道（macroSectorKeywords）
    _kws = _ensure_event_state(ctx)["boost_kws"]
    if _kws:
        base["macroSectorKeywords"] = _kws
    tf_guard = _tf_guard_cfg(period)   # (guard_chg, guard_vr)，0=不过滤
    # 改进B(2026-09-10)：弱市/震荡『强势延续』旁路参数（XML n_strict config，缺省安全默认）
    s_on = str(cfg.get("strongEnable", "true")).lower() == "true"
    s_rsi_lo = float(cfg.get("strongRsiLo", 55.0))
    s_rsi_hi = float(cfg.get("strongRsiHi", 70.0))
    s_near = float(cfg.get("strongNearHigh", 3.0))
    s_vr = float(cfg.get("strongVolRatio", 1.5))
    s_score = float(cfg.get("strongScore", 70.0))
    strong = set()
    # 防守高息候选并入（对齐 APK DefensiveDividend → signal_merge 口径）
    pool = list(ctx.candidates or ctx.stock_pool or [])
    for cid in (ctx.get("defensive_codes") or []):
        if cid in ctx.cache and cid not in pool:
            pool.append(cid)
    scored = []
    for cid in pool:
        snaps = [dict(s) for s in ctx.cache.get(cid, {}).get("snaps", [])
                 if s["date"] <= ctx.asof]
        if len(snaps) < 30:
            continue
        snaps[-1]["name"] = ctx.cache.get(cid, {}).get("name", "")
        try:
            if ctx.direction == "BULLISH" and period == "short":
                res = trend_follow_scan(snaps, ctx.direction, mode)
                passed = bool(res[0]) if isinstance(res, tuple) else bool(res)
                if passed and (tf_guard[0] > 0 or tf_guard[1] > 0):
                    extra = res[4] if isinstance(res, tuple) and len(res) > 4 else {}
                    if (float(extra.get("chg", -99.0)) < tf_guard[0]
                            or float(extra.get("vr", 0.0)) < tf_guard[1]):
                        passed = False
                if passed:
                    scored.append((cid, 100.0))
            else:
                r = analyze_snaps(snaps, base, ctx.direction)
                if r and r.get("passed"):
                    scored.append((cid, float(r.get("score", 0))))
                elif s_on:
                    # 改进B：粘合低吸未过 → 试『强势延续』（多头排列+近高+放量+RSI中强区）
                    ok_s, _det_s = _strong_continuation(snaps, s_near, s_vr, s_rsi_lo, s_rsi_hi)
                    if ok_s:
                        strong.add(cid)
                        scored.append((cid, s_score))
        except Exception:
            continue
    # 2026-12-20：大涨前四特征（涨停/连阳/放量/向上缺口）加分优先；RALLY4_MODE=on 可硬筛。
    # 实证：中线三态 35 笔全中仅 2 笔，硬筛会饿死选股 → 默认 bonus（+5/特征，全中再 +10）。
    try:
        from screen import rally4 as _R4
        _r4m = _R4.mode()
        if _r4m != "off" and scored:
            _out = []
            for _cid, _sc in scored:
                _sn = [dict(s) for s in (ctx.cache.get(_cid, {}).get("snaps") or [])
                       if s.get("date", "") <= ctx.asof]
                _f = _R4.evaluate(_sn, code=_cid,
                                  name=(ctx.cache.get(_cid, {}) or {}).get("name", ""))
                if _f["count"]:
                    _sc = float(_sc) + float(_f["score"])
                if _r4m == "on" and not _f["passed"]:
                    continue
                _out.append((_cid, _sc))
            scored = _out
    except Exception:
        pass
    scored.sort(key=lambda x: -x[1])
    if strong:
        ctx.stage_outputs["strong_codes"] = strong
    ctx.stage("n_merge", scored)
    return scored


def _sb_norm_code(code):
    s = str(code).strip().lower()
    if s.startswith(("sh", "sz", "bj")):
        return s
    if "." in s:
        num, suf = s.split(".", 1)
        return {"sh": "sh", "sz": "sz", "bj": "bj"}.get(suf, "sz") + num
    return s


_SB_FOCUS_MEMO = {}


def _sb_load_focus():
    """读 data/user_focus_sectors.json（用户当前侧重的板块，可随时间改），按 mtime 缓存。"""
    global _SB_FOCUS_MEMO
    path = os.path.normpath(os.path.join(_REPO_ROOT, "data", "user_focus_sectors.json"))
    try:
        mt = os.path.getmtime(path)
    except OSError:
        return {}
    if _SB_FOCUS_MEMO.get("path") == path and _SB_FOCUS_MEMO.get("mt") == mt and _SB_FOCUS_MEMO.get("data") is not None:
        return _SB_FOCUS_MEMO["data"]
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return {}
    _SB_FOCUS_MEMO = {"path": path, "mt": mt, "data": data}
    return data


@register("sector_boost", "bounce_reversal")
def _sector_boost(ctx, node, inputs):
    """板块加权（2026-10-22 接入）：读 data/user_focus_sectors.json 的 focus 分组，
    对 n_merge 中命中板块/个股的 (cid, score) 加 bonus 后重排，stage 到 n_boost。
    这样「随时间侧重的板块」只需改这一个 data 文件即可动态生效。

    2026-11-04：候选改为 **inputs 优先**（四相链没有 n_merge 这个 key，
    原来硬读会让板块加权在四相上静默空转）。"""
    scored = _in_or(ctx, inputs, "n_merge", node=node)
    data = _sb_load_focus()
    if not data or not scored:
        ctx.stage("n_boost", scored)
        return scored
    code_bonus = {}
    kw_bonus = []
    groups = data.get("focus") or []
    if groups:
        for g in groups:
            b = float(g.get("bonus", 0) or 0)
            if b <= 0:
                continue
            for st in (g.get("stocks") or []):
                k = _sb_norm_code(st)
                code_bonus[k] = max(code_bonus.get(k, 0), b)
            for kw in (g.get("sectors") or []):
                kw_bonus.append((kw, b))
    else:
        b = float(data.get("bonus", 6) or 6)
        for st in (data.get("stocks") or []):
            k = _sb_norm_code(st)
            code_bonus[k] = max(code_bonus.get(k, 0), b)
        for kw in (data.get("sectors") or []):
            kw_bonus.append((kw, b))
    if not code_bonus and not kw_bonus:
        ctx.stage("n_boost", scored)
        return scored
    try:
        from util.industry_map import build_industry
        IND = build_industry()
    except Exception:
        IND = {}
    out = []
    for cid, sc in scored:
        bonus = 0.0
        k = _sb_norm_code(cid)
        if k in code_bonus:
            bonus = max(bonus, code_bonus[k])
        nm = IND.get(k, "")
        if nm:
            for kw, b in kw_bonus:
                if kw in nm:
                    bonus = max(bonus, b)
        out.append((cid, sc + bonus))
    # 2026-11-22 短线wave化：历史wave强票+未退潮 → 加分（WAVE_BOOST=1 或 holdingPeriod=SHORT 时生效）
    try:
        import os as _os
        _en = str(_os.environ.get("WAVE_BOOST", "")).lower() in ("1","true","on","yes")
        _hp = str((getattr(getattr(ctx,"node",None),"config",{}) or {}).get("holdingPeriod") or "").upper()
        if _en or _hp == "SHORT":
            import json as _j, wave_decay as _WD
            _wp = _os.path.join(HERE, "..", "..", "..", "..", "data", "stats_archive", "wave_history_stats.json")
            _sc = {}
            try:
                for _r in (_j.load(open(_wp, encoding="utf-8")).get("top") or []):
                    _c = str(_r.get("code") or "")
                    _sc[_c[2:] if _c[:2].isalpha() else _c] = float(_r.get("score") or 0)
            except Exception:  # noqa: BLE001
                pass
            if _sc:
                _m = {}
                try:
                    from kline.kline_store import load_store as _LS
                    _m = _LS()
                except Exception:  # noqa: BLE001
                    pass
                _new = []
                for _cid, _s in out:
                    _bare = str(_cid)[-6:]
                    _w = _sc.get(_bare) or _sc.get(str(_cid)) or 0
                    _add = (8 if _w >= 75 else 5.4) if _w >= 70 else 0
                    if _add and _m:
                        try:
                            _sn = (_m.get(_cid) or {}).get("snaps") or []
                            if _sn and _WD.detect(_sn).get("state") in ("DECAY", "STABLE"):
                                _add = 0
                        except Exception:  # noqa: BLE001
                            pass
                    _new.append((_cid, _s + _add))
                out = sorted(_new, key=lambda x: -x[1])
    except Exception:  # noqa: BLE001
        pass
    out.sort(key=lambda x: -x[1])
    ctx.stage("n_boost", out)
    return out


# ──────────────────────────────────────────────────────────────────────────
# reversal_pick：反转形态加分（2026-10-10 新增，超短 usecase 删除后并入短线）
#   与 APK Kotlin ReversalPickNode 同构（双端读取同一 pipeline XML 参数）。
#   检测三类短线反转形态：急跌拉高 / 连8跌+缩量 / 连9跌，命中即对信号加分。
#   作用对象：sector_boost 输出的 n_boost（=(cid, score) 列表），加分后重排，
#   并同步覆写 n_merge，保证下游 strict_selection 拿到含反转加分的列表。
# ──────────────────────────────────────────────────────────────────────────
# 2026-11-20：env 化供 A/B 回测（不改历史默认：连跌/急跌加分仍 15）
REVERSAL_BONUS = float(os.environ.get("REVERSAL_BONUS", "15"))
# ⚠ 形态detect分支单独默认关：回测(_phase_chain_bt 16锚点)形态加分 ON(15/5) 均差于 OFF
# (fwd10 -2.48 vs -1.69)，候选重合率0%——形态票单独有效(T+10+1.88%)但塞进DAG排序会挤掉更好的票。
# 想重新评估设 REVERSAL_PATTERN=on 再跑 A/B；原有连跌/急跌逻辑不受此开关影响。
REVERSAL_PATTERN_ON = os.environ.get("REVERSAL_PATTERN", "off").lower() in ("1", "on", "true")


@register("reversal_pick")
def _reversal_pick(ctx, node, inputs):
    """反转形态加分：急跌拉高 / 连8跌+缩量 / 连9跌，命中即对信号加分。

    2026-11-04：候选 inputs 优先（四相链无 n_boost/n_merge，否则静默空转）。
    """
    scored = _in_or(ctx, inputs, "n_boost", "n_merge", node=node)
    if not scored:
        ctx.stage("n_boost", [])
        ctx.stage("n_merge", [])
        return []
    out, det = [], {}
    hit = 0
    for cid, sc in scored:
        snaps = [s for s in ctx.cache.get(cid, {}).get("snaps", []) if s["date"] <= ctx.asof]
        bonus, tag = _reversal_score(snaps)
        if bonus:
            hit += 1
            out.append((cid, min(100.0, sc + bonus)))
            det[cid] = tag
        else:
            out.append((cid, sc))
    out.sort(key=lambda x: -x[1])
    ctx.stage("n_boost", out)
    ctx.stage("n_merge", out)
    if det:
        ctx.stage("reversal_detail", det)
    return out


def _reversal_score(snaps):
    """返回 (加分, 标签)；未命中返回 (0, "")。"""
    if len(snaps) < 10:
        return 0, ""
    closes = [float(s["close"]) for s in snaps[-20:]]
    vols = [float(s.get("volume") or 0) for s in snaps[-20:]]
    down = 0
    for i in range(len(closes) - 1, 0, -1):
        if closes[i] < closes[i - 1]:
            down += 1
        else:
            break
    if down >= 8:
        prev5 = vols[-6:-1]
        ma5 = sum(prev5) / len(prev5) if prev5 else 1.0
        vr = (vols[-1] / ma5) if ma5 > 0 else 1.0
        if vr < 0.85:
            return REVERSAL_BONUS, "连%d跌+缩量" % down
    if down >= 9:
        return REVERSAL_BONUS, "连%d跌" % down
    w = closes[-12:]
    low_val = min(w)
    low_idx = w.index(low_val)
    if low_idx >= 3:
        drop = (w[low_idx] / w[low_idx - 3] - 1.0) * 100.0
        reb = (w[-1] / w[low_idx] - 1.0) * 100.0
        if drop <= -8.0 and reb >= 5.0:
            return REVERSAL_BONUS, "急跌拉高"
    # 2026-11-20：接入 R1-R6 底部反转形态库（_reversal_patterns.detect）。
    # 回测(_reversal_signal_bt, 400只/7.9万采样)：纯形态 T+10 +1.879%/胜51.1%/PF1.47，
    # 且**加趋势闸反而毁掉信号**(T+10 +0.375%)——形态是超跌左侧信号，不叠右侧趋势确认。
    # 形态分越高未必越好(高分组T+10 -0.158%)，故只做加分不硬闸、不按分数加权。
    if len(snaps) >= 250 and REVERSAL_PATTERN_ON:
        try:
            from signals import reversal_patterns as _RP 
            _rp = _RP.detect(snaps[-250:])
            if _rp.get("patterns"):
                return REVERSAL_BONUS, "形态:" + str(_rp.get("label") or "底部反转")
        except Exception:
            pass
    return 0, ""


# ──────────────────────────────────────────────────────────────────────────
# volume_price_factor：量价因子加权（2026-09-07 新增）
#   APK/Kotlin VolumePriceFactorNode 同构（双端读取同一 pipeline XML 参数）。
#   作用对象：signal_merge 输出的 scored[(cid, score)]，对每只叠加可正可负的
#   delta 后重排；结果覆写回 n_merge（并输出 n_vp），保证下游
#   sector_boost/bounce_reversal(strict_selection) 与 generate_orders 拿到的
#   即已含量价修正后的列表。
#   三项量价判定（默认参数全在 XML config，缺失用此兜底）：
#     ① 相对强度：个股近 relWinDays 日涨幅 − 基准指数(默认 sh000300 沪深300)
#        同窗口涨幅。跑赢 rsHi → +rsBonus；跑输 ≤ rsLo → rsPenalty。
#        基准缺失时该项跳过（不误伤）。
#     ② 缩量档位：量比 vr=当日量/前5日均量。vr< thinVr(0.5) 无量 → thinPenalty；
#        vr<thinVr~shrinkVr(0.8) 缩量 → shrinkPenalty。
#     ③ 低价龙头加分：收盘价≤ lowPriceMax 且 scored 名次≤ leaderTopK
#        → +leaderBonus（低价中的前排强势近似低价龙头）。
# ──────────────────────────────────────────────────────────────────────────
@register("volume_price_factor")
def _volume_price_factor(ctx, node, inputs):
    """量价因子节点：相对基准(默认沪深300)的风格强度 + 量能确认，输出 n_vp。

    三类规则：① 量能确认——相对近 n_days 均量放大且成交额同步，赋予加分；
    ② 无量/缩量或相对强弱走弱则扣分；③ 牛市(auto 模式)额外给「相对强+低价前排」
    龙头加分。震荡/熊市 auto 只保留惩罚项（实证：追强加分在低吸链为负贡献）。
    支持 overrides.enabled=false 做 A/B 纯透传对照，不修改 XML。
    """
    cfg = node.config or {}
    # 对拍开关：XML 无 enabled 时默认启用；拟合实验用 overrides 注入
    # {volume_price_factor: {enabled: "false"}} 即"未加量价因子"对照组（纯透传）。
    ov = ctx.node_configs.get("volume_price_factor") or {}
    enabled = str(ov.get("enabled", cfg.get("enabled", "true"))).lower() == "true"
    # mode（A/B 拟合实验收敛，2026-09 定稿）：
    #   auto   = 默认。牛市(BULLISH/趋势语境)全量加权，非牛市(analyze 低吸语境)只惩罚——
    #            对拍显示"追强加分(rsHi/低价龙头)"在震荡/熊市低吸链上为负贡献。
    #   full/boost = 全量加权（含追强加分+惩罚）。
    #   penalty = 仅惩罚项（无量/缩量/rs弱），去掉所有加分。
    mode = str(ov.get("mode", cfg.get("mode", "auto"))).lower()
    full_boost = mode in ("full", "boost") or (mode == "auto" and ctx.direction == "BULLISH")
    # overrides 注入优先于 XML param（拟合实验用），未注入时退回 XML 默认。
    g = lambda k, d=None: ov.get(k, cfg.get(k, d))
    # 2026-11-04：inputs 优先 —— 四相链没有 n_merge，硬读会让量价因子在四相上失效
    scored = _in_or(ctx, inputs, "n_merge", node=node)
    if not scored:
        ctx.stage("n_vp", [])
        return []
    if not enabled:
        ctx.stage("n_vp", scored)
        return scored
    n_days = max(3, int(g("relWinDays", 10)))
    bench_code = g("benchmark", "sh000300")
    rs_hi = float(g("rsHi", 3.0)); rs_bonus = float(g("rsBonus", 4.0))
    rs_lo = float(g("rsLo", -2.0)); rs_pen = float(g("rsPenalty", -3.0))
    thin_vr = float(g("thinVr", 0.5)); thin_pen = float(g("thinPenalty", -4.0))
    shrink_vr = float(g("shrinkVr", 0.8)); shrink_pen = float(g("shrinkPenalty", -2.0))
    low_max = float(g("lowPriceMax", 10.0))
    leader_topk = max(1, int(g("leaderTopK", 5)))
    leader_bonus = float(g("leaderBonus", 3.0))
    bench = _bench_snaps(ctx, bench_code)
    bench_ret = _last_ret(bench, n_days) if bench else None
    need = max(n_days + 6, 30)
    out, det = [], {}
    for idx, (cid, sc) in enumerate(scored):
        snaps = [s for s in ctx.cache.get(cid, {}).get("snaps", [])
                 if s["date"] <= ctx.asof]
        delta = 0.0
        tags = []
        if len(snaps) >= need and snaps[-1].get("close", 0) > 0:
            closes = [float(s["close"]) for s in snaps]
            vols = [float(s.get("volume") or 0) for s in snaps]
            cur = closes[-1]
            base = closes[-1 - n_days]
            if bench_ret is not None and base > 0:
                rel = (cur / base - 1.0) * 100.0 - bench_ret
                if rel >= rs_hi:
                    if full_boost:
                        delta += rs_bonus
                        tags.append("rs强%.1f%%+%.1f" % (rel, rs_bonus))
                elif rel <= rs_lo:
                    delta += rs_pen
                    tags.append("rs弱%.1f%%%.1f" % (rel, rs_pen))
            prev5 = sum(vols[-6:-1])
            if prev5 > 0:
                vr = vols[-1] / (prev5 / 5.0)
                if vr < thin_vr:
                    delta += thin_pen
                    tags.append("无量vr=%.2f%.1f" % (vr, thin_pen))
                elif vr < shrink_vr:
                    delta += shrink_pen
                    tags.append("缩量vr=%.2f%.1f" % (vr, shrink_pen))
            if full_boost and cur <= low_max and idx < leader_topk:
                delta += leader_bonus
                tags.append("低价龙头+%.1f" % leader_bonus)
            # ── 死猫跳惩罚：连跌8-9天后弱反弹=下跌中继（回测 fwd+10 胜率仅42.9%、20日新低90.8%）──
            dc_on = str(g("deadCatEnabled", "true")).lower() == "true"
            if dc_on and _dc_current_state is not None:
                dc_pen = float(g("deadCatPenalty", -8.0))
                if dc_pen != 0.0:
                    dc_st = _dc_current_state(snaps, weak_max=float(g("deadCatWeakMax", 0.015)),
                                              max_gap=int(g("deadCatMaxGap", 5)))
                    if dc_st.get("hit"):
                        delta += dc_pen
                        tags.append("死猫跳%s跌%.0f%%%.1f" % (dc_st["case"], dc_st["drop"] * 100, dc_pen))
        if delta != 0.0:
            det[cid] = tags
        out.append((cid, min(100.0, sc + delta)))
    out.sort(key=lambda x: -x[1])
    # 2026-12-17：MACD 绿区过滤 —— 中线三态链（mid_term_*）从这里出候选并写回
    # n_vp/n_merge 两个 key；period=mid 才过滤，短线三态(short)/做T 原样透传。
    # 回测 §194：20日绿区 PF 0.97 负期望、5日几乎无差 → 只在中长线用，不碰短线。
    try:
        from signals.macd_hist_gate import filter_pairs as _macd_filter
        out = _macd_filter(ctx, out, {"mid", "long"})
    except Exception:  # noqa: BLE001
        pass
    ctx.stage("n_vp", out)
    ctx.stage("n_merge", out)          # 覆写，下游（boost/strict/orders）直接可见
    if det:
        ctx.stage("vp_detail", det)
    return out


def _bench_snaps(ctx, code):
    """基准指数日K：优先 ctx.cache（已含则免桥接），否则桥接 smalltools/_etf_cache.json。"""
    ent = ctx.cache.get(code) or {}
    snaps = [s for s in ent.get("snaps", []) if s["date"] <= ctx.asof]
    if snaps:
        return snaps
    try:
        path = os.path.join(_SMALLTOOLS_DIR, "_etf_cache.json")
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                j = json.load(f)
            snaps = [s for s in (j.get(code) or {}).get("snaps", [])
                     if s["date"] <= ctx.asof]
    except Exception as _e:
        ctx.notes.append("volume_price_factor: 基准 %s 不可用(%s)，相对强度项跳过" % (code, _e))
        return []
    return snaps


def _last_ret(snaps, n):
    """snaps 最后一日相对 n 日前收盘的涨跌幅(%)，数据不足返回 None。"""
    if not snaps:
        return None
    closes = [float(s["close"]) for s in snaps]
    if len(closes) <= n or closes[-1 - n] <= 0:
        return None
    return (closes[-1] / closes[-1 - n] - 1.0) * 100.0


# ──────────────────────────────────────────────────────────────────────────
# macro_event_bias：宏观/事件驱动加权（事件库节点，2026-09-05 新增）
#   数据源 = app/src/main/assets/macro_events/event_library.json（与 APK 共用单一事实源）
#   机制：当前窗口内活跃实例(start<=asof<=end) → 事件类型 seed_map(关键词→delta)
#         × 实例 magnitude × boostScale → 候选名命中即加(取 max，不叠加)。
#         · 动态：不硬编码"哪次事件利好哪板块"——每次靠实例 start/end/magnitude
#           区分强度与窗口，影响面由 seed_map 关键词按当期候选名动态命中；
#         · 经验：end < asof 的已结束历史实例为无未来函数样本，供后续学习脚本
#           回写 event_types[].learned 校正（当前版本先走种子先验）。
# ──────────────────────────────────────────────────────────────────────────
_EVENT_JSON = os.path.normpath(os.path.join(
    USECASES_DIR, "..", "macro_events", "event_library.json"))
_event_lib_cache = {}   # mtime -> (types, instances)


def _load_event_library():
    """事件库加载（按 mtime 缓存，改文件即生效）。"""
    try:
        mt = os.path.getmtime(_EVENT_JSON)
    except OSError:
        return None, None
    hit = _event_lib_cache.get(mt)
    if hit:
        return hit
    try:
        with open(_EVENT_JSON, "r", encoding="utf-8") as f:
            lib = json.load(f)
    except (OSError, ValueError):
        return None, None
    out = ({t["id"]: t for t in lib.get("event_types", [])},
           lib.get("instances", []))
    _event_lib_cache[mt] = out
    return out


def _ensure_event_state(ctx):
    """事件上下文懒计算（一次/run）：活跃事件聚合 eff 映射 + 正向强受益词。
    boost_kws 供 signal_merge/strict_selection 注入 macroSectorKeywords（放宽过筛）；
    eff 供 macro_event_bias 节点事后加权。"""
    if ctx.event_state is not None:
        return ctx.event_state
    types, insts = _load_event_library()
    active = []
    if types and insts and ctx.asof:
        for ins in insts:
            if (ins.get("start") or "9999") <= ctx.asof <= (ins.get("end") or "9999"):
                t = types.get(ins.get("event"))
                if t:
                    active.append((ins, t))
    eff = {}
    for ins, t in active:
        mag = float(ins.get("magnitude", 1.0))
        for kw, d in (t.get("seed_map") or {}).items():
            adj = float(d) * mag
            if kw not in eff or abs(adj) > abs(eff[kw]):
                eff[kw] = adj
    # 正向强受益词（放宽筛选用，默认阈值 1.8，可被 XML boostKwDelta 调整）
    kw_th = float((ctx.node_configs.get("macro_event_bias") or {}).get("boostKwDelta", 1.8))
    boost_kws = [kw for kw, d in eff.items() if d >= kw_th]
    st = {"active": active, "eff": eff, "boost_kws": boost_kws}
    ctx.event_state = st
    return st


@register("macro_event_bias")
def _macro_event_bias(ctx, node, inputs):
    """事件窗口加权（读链上最近有数据的一级；无活跃事件则原序透传）。"""
    scored = (ctx.get("n_idiom") or ctx.get("n_ancestral") or ctx.get("n_strict")
              or ctx.get("n_boost") or ctx.get("n_merge") or [])
    st = _ensure_event_state(ctx)
    active, eff = st["active"], st["eff"]
    if not scored or not active:
        ctx.stage("n_event", scored)
        return scored
    boost_scale = float((node.config or {}).get("boostScale", 1.0))
    if boost_scale != 1.0:
        eff = {k: v * boost_scale for k, v in eff.items()}
    out = []
    for cid, sc in scored:
        name = (ctx.cache.get(cid, {}) or {}).get("name", "")
        add = 0.0
        for kw, d in eff.items():
            if kw and kw in name:
                add = d if abs(d) > abs(add) else add
        out.append((cid, sc + add))
    out.sort(key=lambda x: -x[1])
    ctx.stage("n_event", out)
    return out


@register("strict_selection")
def _strict_selection(ctx, node, inputs):
    """均线粘合严选（六项严选）：震荡/熊市用 XML config 参数复检剔除；牛市趋势跟随已严选，直接放行。

    2026-11-04：候选 inputs 优先（四相链上游是 n_reversal=n_* 加权结果，
    inputs 就是它的输出；三态仍回落 n_boost/n_merge，行为不变）。
    """
    scored = _in_or(ctx, inputs, "n_boost", "n_merge", node=node)
    if ctx.direction == "BULLISH":
        ctx.stage("n_strict", scored)
        return scored
    bg = _st("backtest.backtest_guangmo")
    analyze_snaps, PARAMS = bg.analyze_snaps, bg.PARAMS
    period = ctx.adaptive.get("period", "short")
    base = PARAMS.get(_PERIOD_PARAM_KEY.get(period, "短线"), PARAMS["短线"])
    base = _xml_params(node, base)
    # 事件驱动：宏观事件强受益词放宽（与 signal_merge 一致）
    _kws = _ensure_event_state(ctx)["boost_kws"]
    if _kws:
        base["macroSectorKeywords"] = _kws
    strong = (ctx.stage_outputs or {}).get("strong_codes") or set()
    out = []
    for cid, sc in scored:
        if cid in strong:   # 改进B：强势延续旁路已判通过 → 不再受均线粘合严选剔除
            out.append((cid, sc))
            continue
        snaps = [dict(s) for s in ctx.cache.get(cid, {}).get("snaps", [])
                 if s["date"] <= ctx.asof]
        if len(snaps) < 30:
            continue
        snaps[-1]["name"] = ctx.cache.get(cid, {}).get("name", "")
        try:
            r = analyze_snaps(snaps, base, ctx.direction)
            if r and r.get("passed"):
                out.append((cid, sc))
        except Exception:
            continue
    ctx.stage("n_strict", out)
    return out


def _base_position_analyze(snaps):
    """BasePositionAnalyzer.analyze 同构（convergenceThreshold=0.02，纯 K 线，无 IO）。

    总纲：长线看势，中线看价，短线看量，超短看情绪；逃顶要快，抄底要慢。
      ① 三天不新低：近 3 日 low 全部 > 之前所有日最低 low（StabilityChecker.ABOVE_PRIOR_MIN）
      ② MA5/MA10/MA30 离散率 < 2% 且 MA5 上翘 → 粘合向上
      ③ 逃顶急：3 日跌幅 < -5% 或仍在创新低
    返回 dict(ready/converged_up/escape_urgent/hint)。
    """
    closes = [float(s["close"]) for s in snaps]
    lows = [float(s.get("low") if s.get("low") is not None else s["close"]) for s in snaps]
    prev = lows[:-3]
    no_new_low = bool(prev) and all(v > min(prev) for v in lows[-3:])
    ma5 = sum(closes[-5:]) / 5.0
    ma10 = sum(closes[-10:]) / 10.0
    ma30 = sum(closes[-30:]) / 30.0
    lo, hi = min(ma5, ma10, ma30), max(ma5, ma10, ma30)
    divergence = (hi - lo) / lo if lo > 0 else 1.0
    converged = divergence < 0.02
    y_ma5 = sum(closes[-6:-1]) / 5.0 if len(closes) >= 6 else ma5
    upward = ma5 > y_ma5
    chg3 = ((closes[-1] - closes[-4]) / closes[-4] * 100.0
            if len(snaps) >= 4 and closes[-4] > 0 else 0.0)
    ready = no_new_low and converged and upward
    escape = (chg3 < -5.0 or not no_new_low) and not ready
    hint = "%s | MA离散%.1f%%%s%s" % (
        "✅3天不新低" if no_new_low else "⚠️仍在创新低", divergence * 100.0,
        "✅粘合" if converged else "⚠️分散", "↑" if upward else "↓")
    return {"ready": ready, "converged_up": converged and upward,
            "escape_urgent": escape, "hint": hint}


@register("base_position_guard")
def _base_position_guard(ctx, node, inputs):
    """打底仓守门 + 逃顶要快（2026-09-12 新增：APK BasePositionGuardNode 同构移植）。

    背景：本 module 此前在 PC/Python 引擎「未实现」→ exe 跑同一份 pipeline XML 时
    n_base_guard 被 bypass，中线/长线买入缺「打底仓」门控，打分与 APK 漂移
    （见 smalltools/report/nodes_exec_report.py 的 bypass 清单）。

    config：holdingPeriod = MID|SHORT|LONG（默认 MID）
    规则（与 APK 逐字一致，score 为合并池强度 0~100）：
      买入(>50) 且打底仓未就绪 → −20（LONG −30）
      买入 且 MA 粘合向上      → +12（LONG +20）
      卖出(≤50) 且逃顶要快     → +12（LONG +18）
    上游 n_strict，输出 stage 到本节点 id（pipeline 固定 n_base_guard）。
    """
    hp = str(node.config.get("holdingPeriod") or "MID").upper()
    pool = _pool_from(ctx, "n_strict", "n_boost", "n_merge")
    if not pool:
        ctx.stage(node.id, pool)
        return pool
    cache = ctx.cache or {}
    out, hit = [], 0
    for cid, sc in pool:
        snaps = sorted((cache.get(cid) or {}).get("snaps") or [],
                       key=lambda s: s["date"])
        if len(snaps) < 30:
            out.append((cid, sc))
            continue
        a = _base_position_analyze(snaps)
        is_buy = sc > 50
        ns = sc
        if is_buy and not a["ready"]:
            ns = sc - (30 if hp == "LONG" else 20)
            hit += 1
        elif is_buy and a["converged_up"]:
            ns = sc + (20 if hp == "LONG" else 12)
            hit += 1
        elif (not is_buy) and a["escape_urgent"]:
            ns = sc + (18 if hp == "LONG" else 12)
            hit += 1
        out.append((cid, max(0.0, min(100.0, float(ns)))))
    out.sort(key=lambda x: -x[1])
    ctx.stage(node.id, out)
    if hit:
        ctx.notes.append("[%s] 🛡️ 打底仓守门(%s): %d/%d 只触发"
                         % (node.id, hp, hit, len(pool)))
    return out


# ── 板块强弱 / 风格轮动（2026-09-12 新增：APK MarketPublicPipelineNodes.kt 同构移植）──
# 跨端口径说明：APK 的 SectorStrengthNode 从 `sector_daily_record` 表读板块热度记录；
# PC 无该表，改用 `hot_sector_config.HOT_SECTOR_CONFIG` 的板块成分股 K 线重算
# （与本文件 sector_ambush 同源口径，见 2678 行说明）。排序规则与 APK 逐条一致：
#     热门天数 ↓ → 综合分 ↓ → 日均涨跌 ↓ → 主力净流入 ↓
# 其中「主力净流入」PC 侧无资金流数据，恒为 0.0（不引入额外排序差异）。


def _sector_members(hs):
    """板块名 → 成分股 key 列表（'601969.SH' → 'sh601969'）。"""
    out = {}
    for board, bv in (hs or {}).items():
        codes = set()
        for _sub, sv in ((bv or {}).get("sub_sectors") or {}).items():
            for secid in ((sv or {}).get("leaders") or {}):
                codes.add(_amb_secid_to_key(secid))
        if codes:
            out[board] = sorted(codes)
    return out


def _sector_avg_ret(cache, ctx, codes, win):
    """板块成分股近 win 日平均涨幅（%）；样本不足返回 None。"""
    rs = []
    for c in codes:
        snaps = (cache.get(c) or {}).get("snaps") or []
        i = _dip_row_at(ctx, snaps)
        if i < win or not snaps[i].get("close"):
            continue
        c0 = snaps[i - win].get("close")
        if c0:
            rs.append((snaps[i]["close"] / c0 - 1) * 100.0)
    return (sum(rs) / len(rs)) if rs else None


@register("sector_strength")
def _sector_strength(ctx, node, inputs):
    """板块强弱监测：Top N 强势板块 + 热门板块代码。

    config：lookbackDays="20"（统计窗口）、topN="15"（输出数量）
    输出 stage：{as_of, topSectors[], hotSectorCodes[], text}
    下游：style_rotation 读 n_sector_strength 拿强势板块。
    """
    cfg = node.config or {}
    lookback = int(cfg.get("lookbackDays") or 20)
    top_n = int(cfg.get("topN") or 15)
    cache = ctx.cache or {}
    members = _sector_members(_load_hot_sector_config())
    if not members:
        ctx.notes.append("[%s] ⚠️ 无板块成分股映射（hot_sector_config 缺失），板块强弱跳过"
                         % node.id)
        out = {"as_of": "", "topSectors": [], "hotSectorCodes": [], "text": "无板块数据"}
        ctx.stage(node.id, out)
        return out

    stats, as_of = [], ""
    for board, codes in members.items():
        rets, up_days, used = [], [], 0
        for c in codes:
            snaps = (cache.get(c) or {}).get("snaps") or []
            i = _dip_row_at(ctx, snaps)
            if i < lookback or not snaps[i].get("close"):
                continue
            seg = snaps[i - lookback:i + 1]
            c0 = seg[0].get("close")
            if not c0:
                continue
            rets.append((seg[-1]["close"] / c0 - 1) * 100.0)
            up_days.append(sum(1 for k in range(1, len(seg))
                               if seg[k]["close"] > seg[k - 1]["close"]))
            used += 1
            if snaps[i]["date"] > as_of:
                as_of = snaps[i]["date"]
        if not rets:
            continue
        r5 = _sector_avg_ret(cache, ctx, codes, 5)
        r10 = _sector_avg_ret(cache, ctx, codes, 10)
        r20 = _sector_avg_ret(cache, ctx, codes, 20)
        stats.append({
            "code": board, "name": board,
            "avgChangePct": sum(rets) / len(rets),
            "hotDays": (sum(up_days) / len(up_days)) if up_days else 0.0,
            "compositeScore": 0.5 * (r10 or 0.0) + 0.3 * (r20 or 0.0) + 0.2 * (r5 or 0.0),
            "mainNetInflow": 0.0, "memberCount": used,
        })
    if not stats:
        ctx.notes.append("[%s] ⚠️ 板块成分股在缓存中无数据，无法计算板块强弱" % node.id)
        out = {"as_of": "", "topSectors": [], "hotSectorCodes": [], "text": "无板块数据"}
        ctx.stage(node.id, out)
        return out

    stats.sort(key=lambda s: (-s["hotDays"], -s["compositeScore"],
                              -s["avgChangePct"], -s["mainNetInflow"]))
    for k, s in enumerate(stats[:top_n]):
        s["rank"] = k + 1
    top = stats[:top_n]

    lines = ["📊 板块强弱监测（近 %d 日）" % lookback, "最强板块 Top %d：" % len(top)]
    for s in top[:8]:
        lines.append("  #%d %s  日均涨跌 %+.2f%%  上涨 %d 天  动量 %.2f"
                     % (s["rank"], s["name"], s["avgChangePct"],
                        int(round(s["hotDays"])), s["compositeScore"]))
    if len(top) > 8:
        lines.append("  ... 共 %d 个板块上榜" % len(top))
    lines.append("热门板块: %s" % "、".join(s["name"] for s in top[:8]))

    out = {"as_of": as_of, "lookbackDays": lookback, "topSectors": top,
           "hotSectorCodes": [s["name"] for s in top], "text": "\n".join(lines)}
    ctx.stage(node.id, out)
    ctx.stage("n_sector_strength", out)
    ctx.notes.append("[%s] 📊 板块强弱：%s | 共 %d 个板块"
                     % (node.id, "、".join(s["name"] for s in top[:5]), len(stats)))
    return out


_STYLE_SEASON = {
    12: "📅 冬播春耕季：关注化肥/草甘膦/农化（12-1月备耕、2-4月主升浪）",
    1: "📅 冬播春耕季：关注化肥/草甘膦/农化（12-1月备耕、2-4月主升浪）",
    2: "📅 春季主升浪窗口：题材活跃度提升，可适当提高短线参与度",
    3: "📅 春季主升浪窗口：题材活跃度提升，可适当提高短线参与度",
    4: "📅 春季主升浪窗口：题材活跃度提升，可适当提高短线参与度",
    5: "📅 年中震荡期：业绩窗口临近，回避纯题材炒作",
    6: "📅 年中震荡期：业绩窗口临近，回避纯题材炒作",
    7: "📅 年中震荡期：业绩窗口临近，回避纯题材炒作",
    8: "📅 中报密集期：关注业绩确定性（银行/资源/高股息）",
    9: "📅 中报密集期：关注业绩确定性（银行/资源/高股息）",
    10: "📅 四季度：关注低估值修复 + 来年春季行情预演",
    11: "📅 四季度：关注低估值修复 + 来年春季行情预演",
}


@register("style_rotation")
def _style_rotation(ctx, node, inputs):
    """风格轮动判断：大盘环境 + 板块强弱 → 风格 / 风险 / 建议持仓周期 + 提示。

    依赖：n_a_market（a_market_analysis → ctx.market）、n_sector_strength
    输出 stage：{styleLabel, leadingSectors[], suggestedPeriod, riskLevel, text}
    与 APK 一致：大盘缺失时走「均衡震荡」兜底分支（APK 的 market == null 分支）。
    """
    import datetime as _dt
    sec = ctx.get("n_sector_strength") or {}
    leading = [s.get("name") for s in (sec.get("topSectors") or [])[:5] if s.get("name")]
    market = getattr(ctx, "market", None) or {}
    detail = market.get("detail") if isinstance(market.get("detail"), dict) else {}
    state = market.get("state") or getattr(ctx, "direction", None) or "OSCILLATION"

    if state == "BEARISH":
        style, risk, period = "弱势防守（价值防御）", "中高", "长线/高股息防御"
    elif state == "BULLISH":
        style, risk, period = "趋势上行（顺势进攻）", "中低", "中期/趋势跟随"
    else:
        style, risk, period = "均衡震荡（结构性行情）", "中", "超短/短线快进快出"

    names = "".join(leading)
    if any(k in names for k in ("银行", "煤炭", "电力", "保险", "石油", "高速公路")):
        style_hint = "（偏价值/高股息防守）"
    elif any(k in names for k in ("半导体", "通信", "软件", "电子", "传媒", "游戏")):
        style_hint = "（偏成长/科技）"
    elif any(k in names for k in ("有色", "化工", "钢铁", "基建", "地产")):
        style_hint = "（偏周期）"
    else:
        style_hint = ""

    temp = str(detail.get("temp") or detail.get("marketTemp") or "")
    season = _STYLE_SEASON.get(_dt.date.today().month, "")
    lines = ["🎨 风格轮动判断：%s %s" % (style, style_hint),
             "   当前强势板块: %s" % ("、".join(leading) if leading else "暂无"),
             "   建议持仓周期: %s" % period,
             "   风险等级: %s" % risk]
    if temp:
        lines.append("   市场温度: %s" % temp)
    if season:
        lines.append("   " + season)

    out = {"styleLabel": style + style_hint, "leadingSectors": leading,
           "suggestedPeriod": period, "riskLevel": risk,
           "text": "\n".join(lines)}
    ctx.stage(node.id, out)
    ctx.stage("n_style_rotation", out)
    ctx.notes.append("[%s] 🎨 风格轮动：%s | 强势板块 %s"
                     % (node.id, out["styleLabel"], "、".join(leading[:3]) or "无"))
    return out


_DIR_CN = {"UPTREND": "上升趋势", "DOWNTREND": "下降趋势",
           "ACCUMULATION": "横盘蓄势", "BREAKOUT": "放量突破",
           "OSCILLATION": "区间震荡"}


def _direction_of(snaps, price=None):
    """DirectionLabelNode.computeDirection 的「从 K 线重算」分支 + DirectionAnalyzer.analyze 同构。

    PC 引擎没有 APK 的 `strict_selection_eval` 中间产物，故一律走重算路径
    （snaps < 30 根时 APK 亦返回 OSCILLATION，此处保持一致）。
    判定优先级：突破 > 蓄势 > 上升 > 下降 > 震荡。
    """
    if not snaps:
        return "OSCILLATION"
    closes = [float(s["close"]) for s in snaps]
    highs = [float(s.get("high") if s.get("high") is not None else s["close"]) for s in snaps]
    lows = [float(s.get("low") if s.get("low") is not None else s["close"]) for s in snaps]
    vols = [float(s.get("volume") or 0) for s in snaps]
    if len(closes) < 30:
        return "OSCILLATION"
    ma5 = sum(closes[-5:]) / 5.0
    ma10 = sum(closes[-10:]) / 10.0
    ma20 = sum(closes[-20:]) / 20.0
    ma60 = sum(closes[-60:]) / 60.0 if len(closes) >= 60 else None
    ma60_rising = (ma60 is not None and len(closes) >= 66
                   and closes[len(closes) - 61] < ma60)
    high20, low20 = max(highs[-20:]), min(lows[-20:])
    conv = (high20 - low20) / low20 * 100.0 if low20 > 0 else 999.0
    conv_ok = conv <= 6.0
    close_above_top = closes[-1] >= high20 * 0.995
    above_all = closes[-1] > ma20
    vol5 = sum(vols[-5:]) / 5.0
    vol20 = sum(vols[-20:]) / 20.0
    vr = vol5 / vol20 if vol20 > 0 else 1.0
    close = float(price) if price else closes[-1]
    # 粘合持续天数：APK 用 convergenceOk 折算 (10 天 / 0 天)
    converging = 0.1 <= conv <= 6.0 and (10 if conv_ok else 0) >= 8
    if converging and close_above_top and vr >= 1.15 and above_all:
        return "BREAKOUT"
    if converging:
        return "ACCUMULATION"
    if ma5 > ma10 > ma20 and close > ma5 and ma60_rising:
        return "UPTREND"
    if ma5 < ma10 < ma20 and close < ma5 and not ma60_rising:
        return "DOWNTREND"
    return "OSCILLATION"


def _d5_rsi(closes, n=14):
    """Wilder 风格 RSI（无未来函数，仅用入选日及之前收盘价）。"""
    if len(closes) < n + 1:
        return None
    g = l = 0.0
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        g += d if d > 0 else 0.0
        l += -d if d < 0 else 0.0
    g /= n; l /= n
    if l == 0:
        return 100.0 if g > 0 else 50.0
    return 100.0 - 100.0 / (1.0 + g / l)


def _d5_mkt_down(cache):
    """上证(sh000001) 是否运行在 MA20 之下（熊市均线压制判定）。"""
    d = (cache or {}).get("sh000001") or {}
    snaps = d.get("snaps") or []
    if len(snaps) < 20:
        return False
    cl = [float(s.get("close") or 0) for s in snaps]
    ma20 = sum(cl[-20:]) / 20.0
    return cl[-1] < ma20


def _d5_features(snaps):
    """D+5 数据修正版特征（与 smalltools/_feature_mining.features 同口径，无未来函数）。

    snaps 按日期升序；返回 None 表示数据不足。
    """
    if len(snaps) < 65:
        return None
    cl = [float(s.get("close") or 0) for s in snaps]
    hi60, lo60 = max(cl[-60:]), min(cl[-60:])
    cur = cl[-1]
    if cur <= 0 or hi60 <= 0:
        return None
    rng = hi60 - lo60
    cu = 0
    for k in range(len(cl) - 1, 0, -1):
        if cl[k] > cl[k - 1]:
            cu += 1
        else:
            break
    amp = sum((float(s.get("high") or 0) - float(s.get("low") or 0)) / float(s.get("close") or 1) * 100
              for s in snaps[-20:]) / 20.0
    vol5 = sum(float(s.get("volume") or 0) for s in snaps[-5:]) / 5.0
    prev = cl[-2]
    return dict(
        amp20=amp,
        gain5=(cur / cl[-6] - 1) * 100 if len(cl) >= 6 and cl[-6] else 0.0,
        gain20=(cur / cl[-21] - 1) * 100 if len(cl) >= 21 and cl[-21] else 0.0,
        pull20=(hi60 - cur) / hi60 * 100,
        pos60=(cur - lo60) / rng * 100 if rng else 50.0,
        volr=(float(snaps[-1].get("volume") or 0) / vol5) if vol5 else 1.0,
        consec_up=min(cu, 5),
        gap=(float(snaps[-1].get("open") or 0) / prev - 1) * 100 if prev else 0.0,
        rsi=_d5_rsi(cl),
    )


def _d5_avg_cost(snaps, window=120, half_life=60):
    """市场加权平均买入成本（与 smalltools/_chip_dist.compute 同口径，内联以免 assets 依赖 smalltools）。

    典型价 =(H+L+C)/3；权重按半衰期 60 日指数衰减（近期筹码权重高）。
    返回 (avg_cost, main_cost)，数据不足返回 (None, None)。
    """
    sub = snaps[-window:] if len(snaps) > window else snaps
    n = len(sub)
    if n < 20:
        return None, None
    typical, vols = [], []
    for s in sub:
        h = float(s.get("high") or 0)
        lo = float(s.get("low") or 0)
        c = float(s.get("close") or 0)
        if c <= 0:
            return None, None
        typical.append((h + lo + c) / 3.0)
        vols.append(float(s.get("volume") or 0))
    w = [0.5 ** ((n - 1 - i) / float(half_life)) for i in range(n)]
    sw = sum(w) or 1.0
    w = [x / sw for x in w]
    avg_cost = sum(p * x for p, x in zip(typical, w))
    k = max(1, int(n * 0.3))                      # 成交量前 30% 大成交日
    big = sorted(zip(vols, typical), key=lambda x: x[0], reverse=True)[:k]
    v_sum = sum(v for v, _ in big)
    main_cost = (sum(t * v for v, t in big) / v_sum) if v_sum > 0 else avg_cost
    return avg_cost, main_cost


@register("d5_gate")
def _d5_gate(ctx, node, inputs):
    """短线买点质量闸门（d5_gate，即 D+5 数据修正版买点闸门，2026-09-27 新增，超短/短线专用）。

    依据 smalltools/feature_mining.py 在 24435 笔历史台账上的挖掘结果：
      · 硬否决：低波动死股 / 无动量 / 缩量 / 深回调 / 大跌票 / 高开过多
      · 加分  ：放量 / 强动量 / 贴新高 / 连涨 / 小幅低开

    ⚠️ 与 D5 文档「缩量回调低吸」相反：我们数据上【放量+强动量+浅回调】期望显著更高
       （缩量桶 +0.39% vs 放量桶 +1.69%；回调10~14% 桶 +0.47% vs 浅回调桶 +1.42%）。

    config：amp20Min / gain5Min / volrMin / pull20Max / gain20Min / gapMax / bonus
            / belowCost(水下水位 avg|main) / regimeGuard(熊市sh破MA20时仅留水下票)
    """
    cfg = node.config or {}
    amp20_min = float(cfg.get("amp20Min") or 2.46)
    gain5_min = float(cfg.get("gain5Min") or 0.30)
    volr_min = float(cfg.get("volrMin") or 1.00)
    pull20_max = float(cfg.get("pull20Max") or 10.0)
    gain20_min = float(cfg.get("gain20Min") or -11.0)
    gap_max = float(cfg.get("gapMax") or 0.50)
    bonus = float(cfg.get("bonus") or 12)
    penalty = float(cfg.get("penalty") or 0.0)
    # veto=true（默认）：不通过→硬否决（旧行为，直接丢弃该候选，下游 n_ai 看不到）
    # veto=false：只加分不硬否决——通过者 +bonus，未通过者 -penalty（默认 0=仅加分），全部保留
    #   2026-09-29：干净隔离证明被硬否决的票(FAIL)前向收益优于通过的票(PASS)，
    #   硬否决=把更好候选丢给 n_ai 之外；改软模式后 n_ai 仍能看到全部，仅给水下+动量票加权。
    veto = str(cfg.get("veto") or "true").strip().lower() not in ("0", "false", "no", "off")
    # 「水下」= 现价低于市场加权平均买入价(avg) / 主力成本(main)；空=不限
    # 实测（_bt_d5 --ledger --belowcost）：水下<avg成本 期望 +1.34%→+2.25%、盈亏比 1.73→3.48
    below_cost = str(cfg.get("belowCost") or "").strip().lower()
    # regimeGuard=true：熊市均线压制（sh 破 MA20）时，仅保留「水下」票，其余否决
    #   —— 2026-10-01：软模式+纪律止损提升的是盈亏比而非胜率；D+5 失败率(57%)近随机，
    #      唯一可操作尾部是熊市段（强空月失败率 63% vs 强多 47%）。开此闸规避熊市非水下票接刀。默认关。
    regime_guard = str(cfg.get("regimeGuard") or "").strip().lower() in ("1", "true", "yes", "on")
    src = cfg.get("sourceNode")
    pool = (ctx.get(src) if src else None) or ctx.get("n_smart") \
        or ctx.get("n_direction") or ctx.get("n_inst_tips") \
        or ctx.get("n_ancestral") or ctx.get("n_boost") or ctx.get("n_merge") or []
    # 2026-11-02 修复：上游 n_inst_tips / n_finance 等在 PC 是 _passthrough（返回整个 stage dict），
    # ctx.get() 拿到的是 dict → `for cid, sc in pool` 抛 ValueError: too many values to unpack，
    # 该节点在 PC/exe 上 **678/678 锚点全部失败**（买点质量闸门从未生效）。统一归一后再算。
    pool, _bad = _as_score_pairs(pool)
    if _bad:
        ctx.notes.append("[%s] ⚠ 上游候选结构异常（%s），已归一为 (code,score)："
                         "该节点此前会直接报错失效" % (node.id, _bad))
    if not pool:
        ctx.stage(node.id, pool)
        return pool
    cache = ctx.cache or {}
    mkt_down = _d5_mkt_down(cache)
    out, dropped = [], 0
    for cid, sc in pool:
        snaps = sorted((cache.get(cid) or {}).get("snaps") or [],
                       key=lambda s: s["date"])
        f = _d5_features(snaps)
        if f is None:
            if veto:
                continue
            out.append((cid, max(0.0, min(100.0, float(sc)))))   # 无特征：保留不加权
            continue
        passed = True
        water_ok = True
        if below_cost in ("avg", "main"):
            ac, mc = _d5_avg_cost(snaps)
            if ac is None:
                passed = False
                water_ok = False
            else:
                cost = mc if below_cost == "main" else ac
                if float(snaps[-1].get("close") or 0) >= cost:
                    passed = False                      # 水上→不买
                    water_ok = False
        if passed and (f["amp20"] < amp20_min or f["gain5"] < gain5_min or f["volr"] < volr_min
                       or f["pull20"] > pull20_max or f["gain20"] < gain20_min
                       or f["gap"] > gap_max):
            passed = False
        # 熊市均线压制：非水下票接刀风险高 → 否决（水下票保留作均值回归）
        if passed and regime_guard and mkt_down and not water_ok:
            passed = False
        if not passed:
            if veto:
                dropped += 1
                continue
            out.append((cid, max(0.0, min(100.0, float(sc) - penalty))))   # 软模式：扣分保留
            continue
        b = 0.0
        if f["volr"] >= 1.38:
            b += bonus * 0.35                     # 放量（期望最高桶）
        if f["gain5"] >= 4.28:
            b += bonus * 0.25                     # 强动量
        if f["pos60"] >= 80:
            b += bonus * 0.20                     # 贴新高
        if f["consec_up"] >= 3:
            b += bonus * 0.10                     # 连涨
        if f["gap"] <= -0.15:
            b += bonus * 0.10                     # 小幅低开（优于高开）
        out.append((cid, max(0.0, min(100.0, float(sc) + b))))
    out.sort(key=lambda x: -x[1])
    mode = "硬否决" if veto else "只加分(软)"
    ctx.stage(node.id, out)
    _rg = (" · 熊市闸门[开·压制中]" if (regime_guard and mkt_down)
           else (" · 熊市闸门[开·平稳]" if regime_guard else ""))
    ctx.notes.append("[%s] 🚦 短线买点质量闸门[%s] %d/%d（否决 %d 只）%s"
                     % (node.id, mode, len(out), len(pool), dropped, _rg))
    return out


# ──────────────────────────────────────────────────────────────────────────
# 趋势量价辩证体系 过滤/打分节点（tv_dialectic, 2026-10-25）
# 来源 E:\Android\思路\趋势量价辩证交易体系.md（四形态：加速赶顶/加速赶底/缩量滞涨/缩量止跌）。
# 设计：读上游 scored(n_ai)，按体系给每只票 penalty/bonus 后【回写 n_ai】，
#   使下游 generate_orders（默认 sourceNode=n_ai）拿到调整后的列表而无需改其 config。
#   veto=false(默认) 软打分：见顶/缩量滞涨/高位阴后阳/破位 扣分但保留，交给后续排序；
#   veto=true 硬否决：上述四类直接剔除建仓（建仓视角）。
# 与 APK TvDialecticNode 同口径（NodeRegistry.kt），三端共享同一份算法。
# ──────────────────────────────────────────────────────────────────────────
@register("tv_dialectic")
def _tv_dialectic(ctx, node, inputs):
    cfg = node.config or {}
    try:
        _m = _st("ingest.tv_dialectic")
        dialectic_signal, score_adjust = _m.dialectic_signal, _m.score_adjust
    except Exception:  # noqa: BLE001
        _p = ctx.get(cfg.get("sourceNode") or "n_ai") or []
        ctx.stage(node.id, _p)
        ctx.stage("n_ai", _p)
        return _p
    src = cfg.get("sourceNode")
    pool = (ctx.get(src) if src else None) or ctx.get("n_ai") or ctx.get("n_smart") \
        or ctx.get("n_boost") or ctx.get("n_merge") or []
    if isinstance(pool, dict):
        pool = pool.get("scored") or []
    if not pool:
        ctx.stage(node.id, pool)
        ctx.stage("n_ai", pool)
        return pool
    veto = str(cfg.get("veto") or "false").strip().lower() in ("1", "true", "yes", "on")
    scale = float(cfg.get("scale") or 1.0)
    hard = ("见顶减仓", "缩量滞涨减仓", "高位阴后阳卖", "破位禁买")
    cache = ctx.cache or {}
    out, dropped = [], 0
    for cid, sc in pool:
        snaps = sorted((cache.get(cid) or {}).get("snaps") or [], key=lambda s: s["date"])
        if len(snaps) < 62:
            out.append((cid, float(sc)))
            continue
        sig = dialectic_signal(snaps[-260:])
        s = sig.get("signal", "")
        if veto and s in hard:
            dropped += 1
            continue
        out.append((cid, max(0.0, min(100.0, float(sc) + score_adjust(s) * scale))))
    out.sort(key=lambda x: -x[1])
    ctx.stage(node.id, out)
    ctx.stage("n_ai", out)  # 回写 n_ai，下游 generate_orders 直接消费
    ctx.notes.append("[%s] 🧭 趋势量价辩证[%s] %d/%d（剔除 %d）"
                     % (node.id, "硬否决" if veto else "打分", len(out), len(pool), dropped))
    return out


# ──────────────────────────────────────────────────────────────────────────
# 上升通道破位(regime-conditional) + 日线织布机 软罚分节点 (2026-10-11)
# 回测(smalltools/bt/channel_weave_bt.py)结论:
#   · 织布机(日线窄幅频繁反转)短/中线显著弱(fwd10 +0.28% vs +1.08%) → soft-penalty
#   · 通道破位在「恐慌/科创50超卖」regime 反而最弱(fwd60 +2.80% vs +8.39%)，
#     故破位罚分在 buy_dip 时放大(非放宽)——推翻"恐慌期放行"假设
#   · 正常 regime 破位≈在通道内(中性)，罚分小
def _cw_f(snap, key, default=0.0):
    try:
        return float(snap.get(key) or default)
    except (TypeError, ValueError):
        return default


def _cw_swing_lows(lows, left=5, right=2):
    out = []
    n = len(lows)
    for i in range(left, n - right):
        w = lows[i - left:i + right + 1]
        if lows[i] == min(w):
            out.append(i)
    return out


# 2026-11-04：严格筛选「空结果」语义开关（见 _pool_from 注释）。
_STRICT_NO_FALLBACK = os.environ.get("STRICT_NO_FALLBACK", "0").strip().lower() not in (
    "0", "false", "off", "no")


def _stage_first(ctx, *keys):
    """按序取第一个**存在**的 stage 值 —— 空列表 [] 也算「存在」。

    2026-11-04 修 bug：原写法 `ctx.get("n_strict") or ctx.get("n_boost")` 把
    「严格筛选通过 0 只」误当成「没有这个 stage」→ 回落到未经严选的 n_boost 全池，
    严格过滤器因此形同虚设（四相归因实测：n_strict 通过率中位 0%，但下游照旧有票）。
    """
    so = getattr(ctx, "stage_outputs", None) or {}
    for k in keys:
        if k in so:
            return so[k]
    return []


def _pool_from(ctx, *keys):
    """按 keys 优先级取候选并归一为 [(code, score)]。

    `STRICT_NO_FALLBACK=1` → 「存在即用」（严格语义，空就是空）；
    默认 0 → 沿用历史行为 `a or b or c`（空列表继续往下回落）。
    默认关闭的原因：strict_selection 当前参数偏严（通过率中位 0%），
    一旦硬切 «空即空» 三态会几乎每天 0 票；应先用
    `python smalltools/bt/bt_2020.py --types 短线 --months 12` 对比再决定。
    """
    if _STRICT_NO_FALLBACK:
        raw = _stage_first(ctx, *keys)
    else:
        raw = next(((ctx.get(k) or []) for k in keys if ctx.get(k)), [])
    pool, _bad = _as_score_pairs(raw)
    return pool


def _is_stock_code(c):
    """`sh600141` / `000651` 这类合法股票代码（不用正则：本文件未 import re）。"""
    s = str(c or "")
    if len(s) == 6 and s.isdigit():
        return True
    return len(s) == 8 and s[:2] in ("sh", "sz", "bj") and s[2:].isdigit()


def _only_stock_codes(pool):
    """只保留合法股票代码，返回 ``(pairs, (drop_n, drop_names))``。

    2026-11-04 修 bug：四相链里 stage 快照 dict 一旦漏到 `generate_orders`，
    `_as_score_pairs` 会把 key（n_prior / phase_feats …）当票代码，
    生成 `secid="n_prior"` 的假订单 —— 回测前向收益、推送表格、账本都会出现幽灵票。
    """
    try:
        pairs, _bad = _as_score_pairs(pool)
    except Exception:
        return [], (0, [])
    keep, drop = [], []
    for cid, sc in pairs:
        if _is_stock_code(cid):
            keep.append((cid, sc))
        else:
            drop.append(str(cid))
    return keep, (len(drop), drop)


def _in_or(ctx, inputs, *keys, node=None):
    """取候选：**本节点上游输出优先**，其次按 keys 找 stage（三态兼容）。

    2026-11-04 修 bug（第一版）：`volume_price_factor` / `sector_boost` /
    `reversal_pick` 等三态节点原本硬读 `ctx.get("n_merge")`，而四相链没有
    `n_merge` → 节点静默空转（空池）。

    ⚠️ 2026-11-04 二次修（致命）：PC 端 `_inputs(ctx, node)` 返回的是**整张
    `ctx.stage_outputs`**（node_id → 输出），不是本节点的上游输出。旧实现把整张表
    直接交给 `_as_score_pairs`，非股票代码的 key（n_prior/n_screen/n_score1…）被全部
    丢掉 → 恒返回空池。后果：四相 C 相 2026-11-04 新加的
    量价/板块/反转/通道 四个加权节点在 PC/exe 上**全部 out=0 静默空转**，
    而 APK 端 Kotlin 传的是真上游输出 → 两端跑的不是同一条链路，
    所有「四相加权层有效」的 PC 回测结论都不成立。
    修法：识别出「键不是股票代码」= 整张 stage_outputs，按
    `node.config.sourceNode` → keys → 最后一个候选池形状的输出 依次还原真上游。
    """
    raw = inputs
    if isinstance(raw, dict) and raw and not any(_is_stock_code(k) for k in raw):
        cand = []
        src_node = ((node.config or {}).get("sourceNode") if node is not None else None)
        if src_node:
            cand.append(src_node)
        cand.extend(keys)
        raw = None
        for k in cand:
            v = inputs.get(k)
            if v:
                raw = v
                break
        if raw is None:
            # 最后兜底：取 stage_outputs 里最后一个「[(code, score), …]」形状的输出
            for k in reversed(list(inputs.keys())):
                v = inputs.get(k)
                if (isinstance(v, list) and v and isinstance(v[0], (list, tuple))
                        and len(v[0]) >= 2 and _is_stock_code(v[0][0])):
                    raw = v
                    break
    if not raw:
        for k in keys:
            v = ctx.get(k)
            if v:
                raw = v
                break
    pool, _bad = _as_score_pairs(raw)
    return pool


def _as_score_pairs(pool):
    """把各种候选结构统一成 [(code, score)]，返回 (pairs, 异常说明或 None)。

    兼容：list[(code,score)] / list[(code,score,...)] / dict{code:score} / dict{code:{score:..}}
    2026-10-28：修 `channel_weave_filter` 因上游结构变化整节点报错失效。
    """
    if not pool:
        return [], None
    if isinstance(pool, dict):
        # 2026-11-04 修 bug：上游偶尔会把**整张 stage_outputs**（key = n_prior /
        # phase_feats / news_strength_score …）当候选传下来，`dict.items()` 会把
        # 这些 key 当成票代码 → 一路生成 `secid="n_prior"` 的假订单，
        # 回测前向收益/推送表格/账本里出现幽灵票。这里只认合法股票代码。
        out = []
        dropped = 0
        for k, v in pool.items():
            if not _is_stock_code(k):
                dropped += 1
                continue
            sc = v.get("score") if isinstance(v, dict) else v
            try:
                out.append((str(k), float(sc or 0)))
            except (TypeError, ValueError):
                continue
        return out, ("dict(drop %d non-code)" % dropped) if dropped else "dict"
    out = []
    bad = None
    for it in pool:
        if isinstance(it, dict):
            cid = it.get("code") or it.get("secid") or it.get("id")
            sc = it.get("score") or it.get("sc") or 0.0
            bad = bad or "dict-item"
        elif isinstance(it, (list, tuple)):
            if len(it) < 2:
                bad = bad or "short-tuple"
                continue
            cid, sc = it[0], it[1]
            if len(it) > 2:
                bad = bad or "%d-tuple" % len(it)
        else:
            bad = bad or type(it).__name__
            continue
        try:
            out.append((str(cid), float(sc or 0)))
        except (TypeError, ValueError):
            continue
    return out, bad


def _as_score_pairs_loose(pool):
    """在 _as_score_pairs 基础上再兼容 list[str]（如 n_defensive 裸代码池）。"""
    pairs, bad = _as_score_pairs(pool)
    if pairs or not isinstance(pool, (list, tuple)):
        return pairs, bad
    loose = [(str(x), 0.0) for x in pool
             if isinstance(x, str) and _is_stock_code(x)]
    return loose, bad


def _cw_channel_state(snaps, idx, win=120):
    if idx < win:
        return (None, None)
    seg = snaps[idx - win:idx + 1]
    lows = [_cw_f(s, "low") for s in seg]
    cl = _cw_f(snaps[idx], "close")
    if cl <= 0:
        return (None, None)
    sl = _cw_swing_lows(lows)
    if len(sl) < 2:
        return (None, None)
    i1, i2 = sl[-2], sl[-1]
    if i2 - i1 < 5:
        return (None, None)
    y1, y2 = lows[i1], lows[i2]
    slope = (y2 - y1) / float(i2 - i1)
    if slope <= 0:
        return (False, False)
    lower_now = y2 + slope * float((win - 1) - i2)
    return (True, cl < lower_now)


def _cw_weave(snaps, idx, win=10, amp_max=0.025, rev_ratio=0.5):
    if idx < win:
        return None
    seg = snaps[idx - win + 1:idx + 1]
    amps = []
    rev = 0
    prev = None
    for s in seg:
        h = _cw_f(s, "high"); lo = _cw_f(s, "low")
        o = _cw_f(s, "open"); c = _cw_f(s, "close")
        if lo <= 0:
            return None
        amps.append((h - lo) / lo)
        d = 1 if c >= o else -1
        if prev is not None and d != prev:
            rev += 1
        prev = d
    if not amps:
        return None
    return (sum(amps) / len(amps) < amp_max) and (rev >= win * rev_ratio)


@register("channel_weave_filter")
def _channel_weave_filter(ctx, node, inputs):
    """上升通道破位(regime-conditional) + 日线织布机 软罚分(2026-10-11)。

    config: enabled / channelWin / channelPenalty / channelBuyDipMult
            / weaveWin / weaveAmpMax / weaveRevRatio / weavePenalty / weavePeriods
    regime: buy_dip = limit_stats.panic OR 科创50 index_deviation.ADD(超卖)
    软罚分(veto=false 默认)：不剔除，仅降分；破位在恐慌/超卖 regime 时罚分放大。
    """
    cfg = node.config or {}
    enabled = str(cfg.get("enabled", "true")).lower() not in ("0", "false", "no", "off")
    # 2026-11-04：走 `_in_or`（会自动跳过 stage 快照这类非法结构），
    # 否则 inputs 一旦是 dict 就会把 key 当票、输出假候选给 D 相。
    pool = _in_or(ctx, inputs, "n_merge", "n_boost", "n_smart", "n_cand", "n_score2", node=node)
    _bad = None
    if _bad:
        # 2026-10-28 修复：上游 pool 若是 dict（{code: score}）或 3 元组，原来的
        # `for cid, sc in pool` 会抛 ValueError: too many values to unpack，
        # 整个节点判失败 → 通道破位/织布机罚分**静默失效**。这里统一归一 + 明确告警。
        ctx.notes.append("[%s] ⚠ 上游候选结构异常（%s，%d 条），已归一为 (code,score)："
                         "该节点此前会直接报错失效" % (node.id, _bad, len(_raw)))
    if not enabled or not pool:
        ctx.stage(node.id, pool)
        return pool
    cache = ctx.cache or {}
    ls = ctx.limit_stats or (ctx.market or {}).get("limit_stats") or {}
    regime = ls.get("regime", "normal") if isinstance(ls, dict) else "normal"
    idx = ctx.get("n_idx_dev") or {}
    idx_sig = idx.get("techSignal", "NEUTRAL") if isinstance(idx, dict) else "NEUTRAL"
    buy_dip = (regime == "panic") or (idx_sig == "ADD")
    period = (ctx.adaptive or {}).get("period", "short")
    weave_periods = set(str(cfg.get("weavePeriods", "short,mid")).split(","))
    ch_win = int(float(cfg.get("channelWin", 120)))
    ch_pen = float(cfg.get("channelPenalty", 4.0))
    ch_mult = float(cfg.get("channelBuyDipMult", 1.5))
    wv_win = int(float(cfg.get("weaveWin", 10)))
    wv_amp = float(cfg.get("weaveAmpMax", 0.025))
    wv_rev = float(cfg.get("weaveRevRatio", 0.5))
    wv_pen = float(cfg.get("weavePenalty", 5.0))
    out = []
    tagged = 0
    for cid, sc in pool:
        snaps = sorted((cache.get(cid) or {}).get("snaps") or [],
                       key=lambda s: s.get("date", ""))
        delta = 0.0
        if len(snaps) >= ch_win + 5:
            in_up, broken = _cw_channel_state(snaps, len(snaps) - 1, ch_win)
            if in_up is True and broken:
                delta -= ch_pen * (ch_mult if buy_dip else 1.0)
        if period in weave_periods and len(snaps) >= wv_win + 2:
            if _cw_weave(snaps, len(snaps) - 1, wv_win, wv_amp, wv_rev):
                delta -= wv_pen
        if delta < 0:
            tagged += 1
        out.append((cid, max(0.0, min(100.0, float(sc) + delta))))
    out.sort(key=lambda x: -x[1])
    ctx.stage(node.id, out)
    ctx.stage("n_merge", out)
    ctx.notes.append("[%s] 📐 通道/织布机过滤: buy_dip=%s 周期=%s 罚分 %d 只"
                     % (node.id, buy_dip, period, tagged))
    return out


@register("t1_auto_sell")
def _t1_auto_sell(ctx, node, inputs):
    """T+1 自动卖出（超短线）——2026-09-29 移植到 Python（PC/exe 端此前是透传空实现）。

    Kotlin T1AutoSellNode 依赖 Android Room 持仓库(strategyTradeOrderDao)，PC 无该库，
    故此前本节点在 PC/exe 端**什么都不做**（超短 T+1 自动卖出实际不生效）。
    PC 侧改用 `data/apk_picks/orders.jsonl` —— APK 上传的 strategy_trade_orders 归档
    （由 smalltools/cloud/apk_picks.py 增量同步），字段含 trade_date(建仓日)/buy_price/
    quantity/order_type/status，足以判定 T+1 到期与止盈止损。

    规则（与 APK T1AutoSellNode 同）：
      · T+1 到期（建仓日早于当前交易日，即已持有 >=1 个交易日）→ 无论盈亏强制卖出
      · 当日建仓 → 仅止损(stopLossPct) / 止盈(takeProfitPct) 触发

    config：stopLossPct(默认-3) / takeProfitPct(默认3) / ordersFile / orderType /
            forceT1(默认true)
    输出：{"asof", "scanned", "sells":[{code,name,buy,price,pnl,qty,held,reason}], "count"}
    """
    import json as _json
    cfg = node.config or {}
    sl = float(cfg.get("stopLossPct") or -3.0)
    tp = float(cfg.get("takeProfitPct") or 3.0)
    type_kw = str(cfg.get("orderType") or "ShortTerm")
    force_t1 = str(cfg.get("forceT1") or "true").strip().lower() not in ("0", "false", "no", "off")
    asof = getattr(ctx, "asof", "") or ""

    _root = os.path.normpath(os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "..", ".."))
    f = cfg.get("ordersFile") or os.path.join(_root, "data", "apk_picks", "orders.jsonl")

    dates = list(getattr(ctx, "all_dates", None) or [])
    if not dates:
        dates = [s["date"] for s in (ctx.cache or {}).get("sh000001", {}).get("snaps", [])]

    sells, scanned = [], 0
    try:
        if not os.path.isfile(f):
            ctx.notes.append("[%s] ⏭ T+1自动卖出：无订单文件 %s，跳过" % (node.id, f))
            ctx.stage(node.id, {"asof": asof, "scanned": 0, "sells": [], "count": 0})
            return {"asof": asof, "scanned": 0, "sells": [], "count": 0}
        with open(f, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    o = _json.loads(line)
                except ValueError:
                    continue
                if o.get("sell_price"):                       # 已卖出
                    continue
                if str(o.get("status") or "").lower() in ("closed", "sold", "已卖"):
                    continue
                if type_kw and type_kw.lower() not in str(o.get("order_type") or "").lower():
                    continue
                code = o.get("stock_code") or ""
                if not code:
                    continue
                scanned += 1
                buy = float(o.get("buy_price") or 0)
                td = str(o.get("trade_date") or "")
                snaps = (ctx.cache or {}).get(code, {}).get("snaps") or []
                if asof:
                    snaps = [s for s in snaps if s["date"] <= asof] or snaps
                if not snaps or buy <= 0:
                    continue
                price = float(snaps[-1].get("close") or 0)
                if price <= 0:
                    continue
                pnl = (price / buy - 1.0) * 100.0
                held = 0
                if td and dates:
                    if asof:
                        held = sum(1 for d in dates if td < d <= asof)
                    else:
                        held = sum(1 for d in dates if d > td)
                reason = ""
                if force_t1 and held >= 1:
                    reason = "T+1到期强制清仓(持有%d日)" % held
                elif pnl <= sl:
                    reason = "止损 %.2f%% ≤ %.1f%%" % (pnl, sl)
                elif pnl >= tp:
                    reason = "止盈 %.2f%% ≥ %.1f%%" % (pnl, tp)
                if reason:
                    sells.append({"code": code, "name": o.get("stock_name") or code,
                                  "buy": buy, "price": price, "pnl": round(pnl, 2),
                                  "qty": o.get("quantity") or 0, "held": held,
                                  "reason": reason})
    except Exception as e:  # noqa: BLE001
        ctx.notes.append("[%s] T+1自动卖出异常：%s" % (node.id, e))
        ctx.stage(node.id, {"asof": asof, "scanned": scanned, "sells": [], "count": 0})
        return {"asof": asof, "scanned": scanned, "sells": [], "count": 0}

    out = {"asof": asof, "scanned": scanned, "sells": sells, "count": len(sells)}
    ctx.stage(node.id, out)
    if sells:
        ctx.notes.append("[%s] 💰 T+1自动卖出 %d/%d 只触发：%s"
                         % (node.id, len(sells), scanned,
                            "；".join("%s(%s) %+.2f%% %s"
                                      % (s["name"], s["code"], s["pnl"], s["reason"])
                                      for s in sells[:5])))
    else:
        ctx.notes.append("[%s] ⏭ T+1自动卖出：扫描 %d 只未平仓，无触发" % (node.id, scanned))
    return out


@register("direction_label")
def _direction_label(ctx, node, inputs):
    """个股方向标签（先判方向，再定周期，2026-09-12 新增：APK DirectionLabelNode 同构移植）。

    config：exclude="DOWNTREND,OSCILLATION"（要剔除的方向）、penalty="25"（剔除方向扣分）
    上游 n_idiom（经 n_inst_tips 透传），输出 stage 到本节点 id，并把逐股标签写入
    stage 键 `direction_labels`（供 leader_track 复用）。剔除只扣分不硬删，
    与 APK 一致（低于后续过滤线自然被淘汰）。
    """
    cfg = node.config or {}
    exclude = [x.strip().upper() for x in
               str(cfg.get("exclude") or "DOWNTREND,OSCILLATION").split(",") if x.strip()]
    penalty = float(cfg.get("penalty") or 25)
    pool = (ctx.get("n_inst_tips") or ctx.get("n_idiom") or ctx.get("n_ancestral")
            or ctx.get("n_boost") or ctx.get("n_merge") or [])
    # 2026-11-02 修复：同 _d5_gate —— 上游 _passthrough 返回整个 stage dict 时
    # `for cid, sc in pool` 抛 ValueError，本节点在 PC/exe 上 678/678 全部失败（方向剔除从未生效）。
    pool, _bad = _as_score_pairs(pool)
    if _bad:
        ctx.notes.append("[%s] ⚠ 上游候选结构异常（%s），已归一为 (code,score)："
                         "该节点此前会直接报错失效" % (node.id, _bad))
    if not pool:
        ctx.stage(node.id, pool)
        return pool
    cache = ctx.cache or {}
    labels, out, excluded = {}, [], 0
    for cid, sc in pool:
        snaps = sorted((cache.get(cid) or {}).get("snaps") or [],
                       key=lambda s: s["date"])
        d = _direction_of(snaps)
        labels[cid] = d
        if d in exclude:
            excluded += 1
            out.append((cid, max(0.0, min(100.0, float(sc) - penalty))))
        else:
            out.append((cid, sc))
    out.sort(key=lambda x: -x[1])
    ctx.stage(node.id, out)
    ctx.stage("direction_labels", labels)
    dist = " ".join("%s:%d" % (k, sum(1 for v in labels.values() if v == k))
                    for k in ("UPTREND", "ACCUMULATION", "BREAKOUT",
                              "DOWNTREND", "OSCILLATION")
                    if any(v == k for v in labels.values()))
    ctx.notes.append("[%s] 🧭 方向标签 %d 只(%s)，剔除[%s] %d 只"
                     % (node.id, len(labels), dist, "/".join(exclude), excluded))
    return out


# ──────────────────────────────────────────────────────────────────────────
# v6 三节点（季节日历 / 龙头跟踪）+ 板块精选池 + 跨日聚合 + 轮动惩罚 + 防守高息
# 2026-09-13 新增：APK PeriodV23Nodes.kt / QuantTradingPipeline.kt /
# HardcodeCompatNodes.kt / DefensiveDividendNode.kt 同构移植，补齐
# smalltools/report/nodes_exec_report.py 的 P1「未实现 module」清单：
#   seasonality_boost / leader_track / sector_stock_pool /
#   cross_day_aggregation / rotation_penalty / defensive_dividend
# ──────────────────────────────────────────────────────────────────────────

# ── ① 行业季节/周期日历（与 APK IndustrySeasonalityCalendar.ENTRIES 逐条一致）──
# (主题, 名称关键词, monthFrom, monthTo, weight, anchor, anchorUp)
_SEASON_ENTRIES = (
    ("春耕备耕", ("化肥", "农药", "种业", "种子", "农机", "尿素", "钾肥", "磷肥"), 2, 4, 1.2, None, True),
    ("年报预增季", ("预增",), 1, 4, 0.8, None, True),
    ("汛期防汛", ("水利", "防汛", "管网", "水泵"), 5, 7, 0.9, None, True),
    ("夏季用电高峰", ("电力", "电网", "特高压", "智能电网", "变压器", "电线电缆", "光伏", "储能"), 6, 8, 1.1, None, True),
    ("光伏装机旺季", ("光伏", "太阳能", "多晶硅", "逆变器"), 6, 11, 0.9, None, True),
    ("中报预增季", ("预增",), 7, 8, 0.8, None, True),
    ("金九银十", ("消费电子", "汽车电子", "家电", "PCB", "铜缆"), 9, 10, 1.0, None, True),
    ("年底备货", ("半导体", "算力", "存储", "光模块", "光通信", "服务器", "PCB"), 11, 12, 1.0, None, True),
    ("春季拉货", ("半导体", "面板", "PCB"), 2, 3, 0.9, None, True),
    ("供暖季", ("燃气", "煤炭", "供热", "电力"), 11, 1, 0.9, None, True),
    ("锂价上涨", ("锂", "盐湖"), 1, 12, 1.0, "锂价", True),
    ("锂价下跌(电池受益)", ("电池", "正极", "负极", "电解液"), 1, 12, 0.8, "锂价", False),
    ("油价上涨", ("石油", "油气", "油服", "石化"), 1, 12, 1.0, "油价", True),
    ("油价下跌(化工受益)", ("化工", "化纤", "塑料", "PTA"), 1, 12, 0.8, "油价", False),
    ("铜价上涨", ("铜", "电缆"), 1, 12, 1.0, "铜价", True),
    ("金价上涨", ("黄金", "贵金属"), 1, 12, 0.9, "金价", True),
)


def _season_month(ctx):
    """当前月（1..12）：优先 asof 交易日，缺省用系统月（对齐 APK tradeDate 取值）。"""
    d = str(getattr(ctx, "asof", "") or "")
    if len(d) >= 7:
        try:
            return int(d[5:7])
        except ValueError:
            pass
    import datetime as _dt
    return _dt.date.today().month


def _season_anchors():
    """backtest_params.seasonality → (enabled, anchors)。缺文件按(True, {})兜底。"""
    try:
        p = os.path.normpath(os.path.join(_HERE, os.pardir, "backtest_params.json"))
        with open(p, encoding="utf-8") as f:
            s = (json.load(f) or {}).get("seasonality") or {}
        return bool(s.get("enabled", True)), dict(s.get("anchors") or {})
    except Exception:
        return True, {}


def _season_active_themes(month, anchors):
    """当期生效主题 [(theme, keywords, weight)]（含锚定方向确认，支持跨年窗口）。"""
    out = []
    for theme, kws, mf, mt, w, anchor, up in _SEASON_ENTRIES:
        in_win = (mf <= month <= mt) if mf <= mt else (month >= mf or month <= mt)
        if not in_win:
            continue
        if anchor is not None and anchors.get(anchor) != ("up" if up else "down"):
            continue
        out.append((theme, kws, w))
    return out


@register("seasonality_boost")
def _seasonality_boost(ctx, node, inputs):
    """行业季节日历加分（APK SeasonalityBoostNode 同构移植）。

    命中当期主题 → strength += bonus，bonus = int(命中权重和 × 10 × multiplier)
    并 clamp [1,30]；重排后 stage 到本节点 id，生效主题写入 `seasonality_themes`。
    上游 n_direction；config：multiplier（默认 1.0）。
    """
    pool = (ctx.get("n_direction") or ctx.get("n_inst_tips") or ctx.get("n_idiom")
            or ctx.get("n_ancestral") or ctx.get("n_boost") or ctx.get("n_merge") or [])
    if not pool:
        ctx.stage(node.id, pool)
        return pool
    enabled, anchors = _season_anchors()
    if not enabled:
        ctx.notes.append("[%s] 📅 seasonality.enabled=false，跳过" % node.id)
        ctx.stage(node.id, pool)
        return pool
    month = _season_month(ctx)
    active = _season_active_themes(month, anchors)
    if not active:
        ctx.notes.append("[%s] 📅 %d月无生效季节主题（锚定:%s）" % (node.id, month, anchors or {}))
        ctx.stage(node.id, pool)
        return pool
    multiplier = float((node.config or {}).get("multiplier") or 1.0)
    # 2026-11-28：按全池消融胜率增幅加权（用户口径：胜率增加越多加分越多）
    try:
        from node.node_score_weights import node_weight
        multiplier *= node_weight("season", 1.0)
    except Exception:
        pass
    cache = ctx.cache or {}
    out, hit_n = [], 0
    for cid, sc in pool:
        name = (cache.get(cid) or {}).get("name") or ""
        matched = [w for _t, kws, w in active if any(k in name for k in kws)]
        if not matched:
            out.append((cid, sc))
            continue
        hit_n += 1
        bonus = int(max(1, min(30, sum(matched) * 10 * multiplier)))
        out.append((cid, max(0.0, min(100.0, float(sc) + bonus))))
    out.sort(key=lambda x: -x[1])
    ctx.stage(node.id, out)
    ctx.stage("seasonality_themes", [t for t, _k, _w in active])
    ctx.notes.append("[%s] 📅 %d月生效 %d 个主题，%d 只命中（%s）"
                     % (node.id, month, len(active), hit_n,
                        " | ".join(t for t, _k, _w in active)))
    return out


# ── ② 龙头股跟踪（与 APK LeaderTracker 同分 / LeaderTrackNode 同序）──
def _leader_mainline_configs():
    """产业主线板块 → 龙头 secid 列表（PC 侧 data/industry_leader_map.json）。

    对齐 APK LeaderStockPool.getMainlineConfigs（cfg.name + subSectors[].stocks）。
    """
    out, path = [], os.path.join(_REPO_ROOT, "data", "industry_leader_map.json")
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        for sec in (d.get("sectors") or []):
            tname = sec.get("track") or sec.get("board") or ""
            codes = [l.get("secid") for l in (sec.get("core_leaders") or []) if l.get("secid")]
            if tname and codes:
                out.append((tname, codes))
    except Exception:
        pass
    return out


def _leader_dir_bonus(direction):
    """方向加成：突破 4 / 上升 3 / 蓄势 2，其余 0（APK LeaderTracker.directionBonus）。"""
    return {"BREAKOUT": 4.0, "UPTREND": 3.0, "ACCUMULATION": 2.0}.get(direction, 0.0)


@register("leader_track")
def _leader_track(ctx, node, inputs):
    """龙头股跟踪（APK LeaderTrackNode + LeaderTracker 同构移植）。

    同产业主线板块内按 leaderScore 取最高者为龙头 → strength += bonus（默认 8）；
    板块龙头 / 状态写入 `leader_map` / `leader_status`。上游 n_season。
    config：bonus（默认 8）、onlyMainline（PC 只有主线一份口径）。
    """
    pool = (ctx.get("n_season") or ctx.get("n_direction") or ctx.get("n_inst_tips")
            or ctx.get("n_boost") or ctx.get("n_merge") or [])
    if not pool:
        ctx.stage(node.id, pool)
        return pool
    cfg = node.config or {}
    bonus = int(cfg.get("bonus") or 8)
    sector_of = {}
    for tname, codes in _leader_mainline_configs():
        for c in codes:
            sector_of.setdefault(c, tname)
    if not sector_of:
        ctx.notes.append("[%s] 🐲 未找到产业主线板块映射（industry_leader_map.json），跳过"
                         % node.id)
        ctx.stage(node.id, pool)
        return pool
    labels = ctx.get("direction_labels") or {}
    cache = ctx.cache or {}
    groups = {}
    for cid, sc in pool:
        sec = sector_of.get(cid)
        if not sec:
            continue
        snaps = (cache.get(cid) or {}).get("snaps") or []
        chg = float((snaps[-1].get("changePct") if snaps else 0.0) or 0.0)
        # APK 入参固定 volumeRatio=1.0 / passCount=1 / drawdownPct=0.0
        score = (float(sc) * 0.5 + chg * 0.8 + 1.0 * 0.5 + 1 * 1.5
                 + _leader_dir_bonus(labels.get(cid)))
        groups.setdefault(sec, []).append((score, cid))
    leader_map = {sec: max(v)[1] for sec, v in groups.items()}
    if not leader_map:
        ctx.notes.append("[%s] 🐲 候选股未命中产业主线板块，跳过" % node.id)
        ctx.stage(node.id, pool)
        return pool
    leader_codes = set(leader_map.values())
    out, n = [], 0
    for cid, sc in pool:
        if cid in leader_codes:
            n += 1
            out.append((cid, max(0.0, min(100.0, float(sc) + bonus))))
        else:
            out.append((cid, sc))
    out.sort(key=lambda x: -x[1])
    ctx.stage(node.id, out)
    ctx.stage("leader_map", leader_map)
    names = {cid: (cache.get(cid) or {}).get("name", cid) for cid, _ in pool}
    ctx.stage("leader_status", ";".join("%s:%s(%s)" % (s, c, names.get(c, c))
                                        for s, c in leader_map.items()))
    ctx.notes.append("[%s] 🐲 %d 个板块标龙头（%s），龙头加分 %d，共 %d 只"
                     % (node.id, len(leader_map),
                        " | ".join("%s→%s" % (s, names.get(c, c)) for s, c in leader_map.items()),
                        bonus, n))
    return out


# ── ③ 板块精选池（APK SectorStockPoolNode + HotSectorStockPool 同构移植）──
def _amb_is_main_board(code):
    """主板判定（与 APK HotSectorStockPool.isMainBoard 一致）。"""
    return not code.startswith(("sz300", "sz301", "sh688", "bj"))


@register("sector_stock_pool")
def _sector_stock_pool(ctx, node, inputs):
    """板块精选池：热门板块 → 每(子)板块「前 5 主板 + 前 5 科创/创业」合并去重。

    config：hotDims="today,weekly,rotation"（逗号分隔，可含 monthly/quarterly）
    输出 stage `sector_stock_codes`，供 candidate_pool 合并；返回市场上下文透传。
    跨端说明：APK 从 StrategyMarketContext 取各周期热门板块并用 SectorSubDivision
    展开子板块；PC 以 n_sector_strength 折算 today（hotDays 序）/weekly（综合分序）/
    monthly|quarterly（日均涨跌序），rotation 取 n_style_rotation.leadingSectors，
    子板块直接用 hot_sector_config 已内置的 sub_sectors。
    """
    cfg = node.config or {}
    dims = [d.strip() for d in str(cfg.get("hotDims") or "today").split(",") if d.strip()]
    top = list((ctx.get("n_sector_strength") or {}).get("topSectors") or [])
    names = []
    if "today" in dims:
        names += [s["name"] for s in top[:8]]
    if "weekly" in dims:
        names += [s["name"] for s in sorted(top, key=lambda x: -x.get("compositeScore", 0))[:8]]
    if "monthly" in dims or "quarterly" in dims:
        names += [s["name"] for s in sorted(top, key=lambda x: -x.get("avgChangePct", 0))[:8]]
    if "rotation" in dims:
        names += list((ctx.get("n_style_rotation") or {}).get("leadingSectors") or [])
    if not names:
        names = [s["name"] for s in top[:8]]
    names = [n for n in dict.fromkeys(names) if n]
    hs = _load_hot_sector_config() or {}
    picked = []
    for board in names:
        subs = ((hs.get(board) or {}).get("sub_sectors") or {})
        for _sub, sv in subs.items():
            main_b, sci = [], []
            for secid in ((sv or {}).get("leaders") or {}):
                c = _amb_secid_to_key(secid)
                (main_b if _amb_is_main_board(c) else sci).append(c)
            picked += main_b[:5] + sci[:5]
    codes = sorted(set(picked))
    ctx.stage("sector_stock_codes", codes)
    ctx.notes.append("[%s] 🧺 板块精选池：%d 只（维度 %s，覆盖板块 %s）"
                     % (node.id, len(codes), ",".join(dims) or "today",
                        "、".join(names[:8]) or "无"))
    return ctx.get("n_ctx") or ctx.market or {}


# ── ④ 跨日聚合（APK CrossDayAggregationNode 同构移植）──
@register("cross_day_aggregation")
def _cross_day_aggregation(ctx, node, inputs):
    """跨日聚合：回溯最近 windowDays 个交易日逐日重跑策略，统计命中天数取 Top N。

    config：windowDays（默认 5）、topN（默认 20）
    输出 [(code, days), ...] stage 到本节点 id（中线需连续性验证，短线用不上）。
    跨端说明：APK 由 `_strategies` 注入策略列表；PC 用同一套引擎
    （BULLISH+短周期 → trend_follow_scan，否则 → 粘合引擎 analyze_snaps）。
    """
    cfg = node.config or {}
    window = int(cfg.get("windowDays") or 5)
    top_n = int(cfg.get("topN") or 20)
    pool = list(ctx.candidates or ctx.stock_pool or ctx.get("n_multihot") or [])
    if not pool:
        ctx.notes.append("[%s] 🔁 股票池为空，跳过跨日聚合" % node.id)
        ctx.stage(node.id, [])
        return []
    dates = [d for d in (ctx.all_dates or []) if d <= (ctx.asof or "")][-window:]
    if len(dates) < 2:
        ctx.notes.append("[%s] 🔁 可用交易日仅 %d 天，数据不足" % (node.id, len(dates)))
        ctx.stage(node.id, [])
        return []
    period = ctx.adaptive.get("period", "short")
    bg = _st("backtest.backtest_guangmo")
    analyze_snaps, PARAMS = bg.analyze_snaps, bg.PARAMS
    base = PARAMS.get(_PERIOD_PARAM_KEY.get(period, "短线"), PARAMS["短线"])
    base = _xml_params(type("_n", (), {"config": ctx.node_configs.get("strict_selection") or {}}),
                       base)
    tf_scan = _st("screen.trend_proto").trend_follow_scan
    cache = ctx.cache or {}
    hits = {}
    for d in dates:
        for cid in pool:
            snaps = [s for s in (cache.get(cid) or {}).get("snaps") or [] if s["date"] <= d]
            if len(snaps) < 30:
                continue
            snaps = [dict(s) for s in snaps]
            snaps[-1]["name"] = (cache.get(cid) or {}).get("name", "")
            try:
                if ctx.direction == "BULLISH" and period == "short":
                    res = tf_scan(snaps, ctx.direction, "short")
                    ok = bool(res[0]) if isinstance(res, tuple) else bool(res)
                else:
                    r = analyze_snaps(snaps, base, ctx.direction)
                    ok = bool(r and r.get("passed"))
            except Exception:
                ok = False
            if ok:
                hits[cid] = hits.get(cid, 0) + 1
    ranking = sorted(hits.items(), key=lambda kv: (-kv[1], kv[0]))[:top_n]
    ctx.stage(node.id, ranking)
    ctx.notes.append("[%s] 🔁 跨日聚合：回溯 %d 天 / %d 只股票，%d 只入围 Top%d%s"
                     % (node.id, len(dates), len(pool), len(ranking), top_n,
                        ("（" + ", ".join("%s %d天" % (c, n) for c, n in ranking[:3]) + "）")
                        if ranking else ""))
    return ranking


# ── ⑤ 板块轮动惩罚（APK RotationPenaltyNode v2 同构移植）──
_STOCK_SECTOR_MAP = None


def _stock_sector_map():
    """个股 → 板块名列表（反查 hot_sector_config，对齐 APK StockDataCenter.getSectorsByStock）。"""
    global _STOCK_SECTOR_MAP
    if _STOCK_SECTOR_MAP is None:
        rev = {}
        for board, codes in _sector_members(_load_hot_sector_config()).items():
            for c in codes:
                rev.setdefault(c, []).append(board)
        _STOCK_SECTOR_MAP = rev
    return _STOCK_SECTOR_MAP


@register("rotation_penalty")
def _rotation_penalty(ctx, node, inputs):
    """板块轮动惩罚 v3：一票一板块 × 集中度(对数衰减) × 生命周期 × 跨日轮动 × 龙头豁免。

    v3（2026-09-18，对应 docs/选股思路/02_量化模型与系统/策略体系完整分析.md 十二章遗留项）：
      ① 一票一板块——每票只投「当前命中数最少」的所属板块（按代码排序的确定性贪心），
        消除一票多板块（行业+概念）重复累计放大惩罚的误伤；
      ② 龙头豁免——受罚板块内评分前 leaderExempt 只（默认 2，0=关闭）惩罚减半，
        输出 sectorLeaders 供 smart_money_filter 消费（豁免按全部所属板块判定归属）；
      ③ 参数改名 maxCountPerSector（语义=同板块命中只数阈值，兼容旧名 thresholdDays）。
    config：maxCountPerSector/thresholdDays（默认 3）、penaltyPerExcess（默认 10）、
            leaderExempt（默认 2）
    输出 {rotationPenalty, sectorPenalties, sectorLeaders, rotationSpeedFactor, overlap}，
    下游 smart_money_filter 据此对受罚板块个股降分（惩罚闭环）。
    跨端说明：APK 的 sectorDailyRecord（板块连续热门天数 / 昨日 Top10 板块）PC 无此表，
    hotDays 改由 n_sector_strength.hotDays 折算；昨日板块 PC 无历史 → overlap 取 0.5
    默认中等轮动（rotationSpeedFactor=1.0），不引入额外惩罚偏差。
    """
    import math
    cfg = node.config or {}
    threshold = int(cfg.get("maxCountPerSector") or cfg.get("thresholdDays") or 3)
    per_excess = int(cfg.get("penaltyPerExcess") or 10)
    leader_n = int(cfg.get("leaderExempt", 2))
    pool = ctx.get("n_boost") or ctx.get("n_merge") or []
    if not pool:
        res = {"rotationPenalty": 0, "sectorPenalties": {}, "sectorLeaders": {},
               "rotationSpeedFactor": 1.0, "overlap": 0.5}
        ctx.stage(node.id, res)
        return res
    rev = _stock_sector_map()
    # ── v3 ① 一票一板块：每票投当前命中数最少的所属板块（确定性贪心）──
    counts = {}
    for cid, _sc in sorted(pool, key=lambda x: x[0]):
        secs = [s for s in rev.get(cid, ()) if s]
        if not secs:
            continue
        s = min(secs, key=lambda t: (counts.get(t, 0), t))
        counts[s] = counts.get(s, 0) + 1
    hot_days = {s.get("name"): int(round(s.get("hotDays") or 0))
                for s in ((ctx.get("n_sector_strength") or {}).get("topSectors") or [])}
    today_top = {s for s, c in counts.items() if c >= 2}
    y_sectors = set(ctx.get("yesterday_sectors") or ())
    overlap = (len(today_top & y_sectors) / float(len(today_top))
               if (today_top and y_sectors) else 0.5)
    factor = 1.3 if overlap < 0.3 else (0.7 if overlap > 0.7 else 1.0)
    penalty, sector_pen, labels = 0, {}, []
    for s, c in counts.items():
        if c < threshold:
            continue
        base_p = int(math.log2(c - threshold + 2.0) * per_excess)   # log2(excess+1)
        hd = hot_days.get(s, 0)
        lf = 0.5 if hd <= 2 else (1.0 if hd <= 4 else 1.5)
        sp = int(base_p * lf)
        penalty -= sp
        sector_pen[s] = -sp
        labels.append("%s(%d次/%s/-%d)"
                      % (s, c, ("启动%d d" % hd) if hd <= 2 else
                         (("高潮%d d" % hd) if hd <= 4 else ("退潮%d d" % hd)), sp))
    final = max(-100, min(0, int(penalty * factor)))
    scaled = {s: max(-100, min(0, int(p * factor))) for s, p in sector_pen.items()}
    # ── v3 ② 龙头豁免：受罚板块内评分前 N 只（按全部所属板块判定归属）──
    strength = {cid: sc for cid, sc in pool}
    leaders = {}
    if leader_n > 0 and scaled:
        for s in scaled:
            members = [cid for cid in strength if s in rev.get(cid, ())]
            top = sorted(members, key=lambda c: (-strength[c], c))[:leader_n]
            if top:
                leaders[s] = top
    res = {"rotationPenalty": final, "sectorPenalties": scaled, "sectorLeaders": leaders,
           "rotationSpeedFactor": factor, "overlap": overlap}
    ctx.stage(node.id, res)
    if final < 0:
        lead_note = ("；龙头豁免减半：%s" % "、".join(
            "%s[%s]" % (s, "/".join(cid for cid in cs)) for s, cs in leaders.items())
        ) if leaders else ""
        ctx.notes.append("[%s] ⚠️ 轮动惩罚v3 %d 分（轮动因子 %.1f，跨日重合度 %.0f%%，一票一板块）：%s%s"
                         % (node.id, final, factor, overlap * 100, ", ".join(labels), lead_note))
    else:
        ctx.notes.append("[%s] ⚠️ 轮动惩罚v3：无惩罚（板块分散度正常）" % node.id)
    return res


# ── ⑥ 防守高息（APK DefensiveDividendNode 同构移植）──
_DEFENSIVE_SECTORS = ("银行", "保险", "电力", "高速公路", "煤炭", "石油", "电信",
                      "水务", "燃气", "铁路", "港口", "机场")
_HIGH_DEBT_EXEMPT = ("银行", "保险")


def _defensive_fundamentals(cid, cache):
    """取基本面字段（APK daily_snapshot v12）：pb/pe/marketCap/roeTTM/debtToAsset。

    PC 缓存当前只有价量 → 返回 None，节点按「降级口径」运行并在 notes 说明；
    一旦缓存补齐这些字段即自动切到完整口径。
    """
    e = cache.get(cid) or {}
    snaps = e.get("snaps") or []
    if not snaps:
        return None
    s = snaps[-1]
    if not any(k in s for k in ("pb", "pe", "marketCap", "roeTTM", "debtToAsset")):
        return None
    return {"pb": float(s.get("pb") or 0), "pe": float(s.get("pe") or 0),
            "marketCap": float(s.get("marketCap") or 0),
            "roe": float(s.get("roeTTM") or 0),
            "debtToAsset": float(s.get("debtToAsset") or 0)}


def _defensive_cap_proxy(cid):
    """市值代理（亿 → 元）：用 _industry_leader_map 的 mv_yi；无则 0（视为未知）。"""
    _ensure_leader_mv()
    return (_LEADER_MV.get(cid) or 0.0) * 1e8


_LEADER_MV = {}
_LEADER_MV_READY = False


def _ensure_leader_mv():
    global _LEADER_MV, _LEADER_MV_READY
    if _LEADER_MV_READY:
        return
    _LEADER_MV_READY = True
    for sec in (_load_leader_map_raw().get("sectors") or []):
        for l in (sec.get("core_leaders") or []):
            if l.get("secid") and l.get("mv_yi"):
                _LEADER_MV[l["secid"]] = float(l["mv_yi"])


_LEADER_RAW = None


def _load_leader_map_raw():
    global _LEADER_RAW
    if _LEADER_RAW is None:
        try:
            with open(os.path.join(_REPO_ROOT, "data", "industry_leader_map.json"),
                      encoding="utf-8") as f:
                _LEADER_RAW = json.load(f) or {}
        except Exception:
            _LEADER_RAW = {}
    return _LEADER_RAW


@register("defensive_dividend")
def _defensive_dividend(ctx, node, inputs):
    """防守高息：仅在 BEARISH/OSCILLATION 启动，找防御板块的低估值稳定标的。

    config：maxPb / minMarketCap / maxDebt / maxCandidates / maxPerSector。
    输出候选代码列表并 stage `defensive_codes`（供 signal_merge 并入主流程）。
    跨端差异（重要）：APK 从 daily_snapshot v12 读 PB/PE/市值/ROE/负债率做硬性过滤；
    PC 缓存无基本面字段 → 本实现在缺字段时**跳过数值硬过滤**、改用
    「防御板块(名称/板块双口径) + 近 20 日稳定性(≥-10%) + 市值代理」近似评分，
    并在 ctx.notes 明确标注降级；缓存补齐基本面后自动走完整口径。
    """
    cfg = node.config or {}
    max_pb = float(cfg.get("maxPb") or 1.5)
    min_cap = float(cfg.get("minMarketCap") or 5e11)
    max_debt = float(cfg.get("maxDebt") or 70)
    max_cand = int(cfg.get("maxCandidates") or 5)
    max_per_sec = int(cfg.get("maxPerSector") or 2)
    if ctx.direction not in ("BEARISH", "OSCILLATION"):
        ctx.notes.append("[%s] 🛡 大盘 %s，非防守模式，跳过" % (node.id, ctx.direction))
        ctx.stage(node.id, [])
        ctx.stage("defensive_codes", [])
        return []
    cache = ctx.cache or {}
    rev = _stock_sector_map()
    pool = ctx.stock_pool or [cid for cid in cache
                              if not cid.startswith(("sh000", "sz399", "sh880", "bj"))]
    degraded = 0
    rows = []
    for cid in pool:
        name = (cache.get(cid) or {}).get("name") or ""
        sectors = rev.get(cid, ())
        kw = next((k for k in _DEFENSIVE_SECTORS
                   if any(k in s for s in sectors) or k in name), None)
        if kw is None:
            continue
        f = _defensive_fundamentals(cid, cache)
        if f is not None:
            if f["pb"] <= 0 or f["pb"] >= max_pb:
                continue
            if f["pe"] <= 0:
                continue
            if f["marketCap"] < min_cap:
                continue
            exempt = any(k in s for s in sectors for k in _HIGH_DEBT_EXEMPT)
            if not exempt and f["debtToAsset"] > max_debt > 0:
                continue
        else:
            degraded += 1
        snaps = (cache.get(cid) or {}).get("snaps") or []
        closes = [s.get("close") or 0.0 for s in snaps]
        if len(closes) >= 10:
            base = closes[-20] if len(closes) >= 20 else closes[0]
            chg20 = ((closes[-1] / base - 1) * 100.0) if base else 0.0
        else:
            chg20 = 0.0
        if chg20 < -10.0:
            continue
        if f is not None:
            pb_score = (max_pb - f["pb"]) / max_pb * 30.0
            roe_score = min(f["roe"], 20.0) / 20.0 * 20.0
            cap = f["marketCap"] or _defensive_cap_proxy(cid)
        else:
            pb_score, roe_score = 15.0, 10.0        # 缺基本面 → 中性
            cap = _defensive_cap_proxy(cid)
        cap_score = min(cap / 2e12, 1.0) * 20.0 if cap else 10.0
        stab_score = max(0.0, min(1.0, 1.0 - abs(chg20) / 10.0)) * 15.0
        rows.append((cid, kw, chg20, pb_score + roe_score + cap_score + 15.0 + stab_score))
    rows.sort(key=lambda r: -r[3])
    picked, per_sec = [], {}
    for cid, kw, _chg, _sc in rows:
        if per_sec.get(kw, 0) >= max_per_sec:
            continue
        per_sec[kw] = per_sec.get(kw, 0) + 1
        picked.append((cid, kw))
        if len(picked) >= max_cand:
            break
    codes = [c for c, _k in picked]
    ctx.stage(node.id, codes)
    ctx.stage("defensive_codes", codes)
    ctx.notes.append("[%s] 🛡 防守高息：%d 只候选（%s）%s"
                     % (node.id, len(codes),
                        ", ".join("%s(%s)" % ((cache.get(c) or {}).get("name", c), k)
                                  for c, k in picked) or "无",
                        "｜⚠️ 缺基本面字段，走降级口径(%d 只)" % degraded if degraded else ""))
    return codes


@register("ancestral_rules")
def _ancestral_rules(ctx, node, inputs):
    """大A祖训：12 条规则对候选加减分（与 APK AncestralRulesNode 同口径）。

    2026-09-10：补齐原空实现（原仅 stage 透传 → exe 侧祖训完全失效、与 APK
    打分漂移）。规则 1~5 为原有祖训；6~12 为 2026-09-10 新增口诀七条。
    2026-09-12：接线修正 —— mid/long/direction 链为 n_strict → **n_base_guard** → n_ancestral，
    优先读 n_base_guard（无该节点的管线自动回落 n_strict）。"""
    scored = _pool_from(ctx, "n_base_guard", "n_strict", "n_boost")
    hp = str(node.config.get("holdingPeriod") or "SHORT").upper()
    cache = ctx.cache or {}
    out, hit = [], 0
    for cid, sc in scored:
        snaps = (cache.get(cid) or {}).get("snaps") or []
        if len(snaps) < 20:
            out.append((cid, sc))
            continue
        adj, _summary = _ancestral_adjust(snaps, hp)
        if adj:
            hit += 1
            sc = max(0.0, min(100.0, sc + adj))
        out.append((cid, sc))
    out.sort(key=lambda x: -x[1])
    ctx.notes.append("[%s] 📜 大A祖训: %d/%d 只触发" % (node.id, hit, len(scored)))
    ctx.stage("n_ancestral", out)
    return out


@register("kline_idiom")
def _kline_idiom_node(ctx, node, inputs):
    """K 线口诀节点（2026-09-12 新增；《常见K线图.txt》口诀五条 + 经典/大型形态）。

    口径 = `_kline_idiom(snaps)`（与 APK `KlineIdiomNode` 同源），在祖训链之后对候选
    逐只加减分，并可对「离场级」看跌形态直接否决：

      · 看涨：score += bullBoost × 看涨强度（上限 maxBull）
      · 看跌：score -= bearPenalty × 看跌强度（上限 maxBear）
      · 否决：任一看跌形态强度 ≥ vetoStrength 且 veto=true → 剔出候选
        （断头铡刀 4 / 两阴夹一阳·空方炮 4 / 头肩顶 3 视配置）

    config（均可省略，取默认）：bullBoost=0.6 bearPenalty=1.2 veto=true
      vetoStrength=4 maxBull=6 maxBear=6 minBars=30
    上游：n_ancestral → n_strict → n_boost → n_merge；输出 stage 到本节点 id
    （pipeline 里固定为 n_idiom），供 n_event/n_smart/n_ai 继续消费。
    """
    cfg = dict(node.config or {})
    try:
        bull_boost = float(cfg.get("bullBoost", 0.6))
        bear_pen = float(cfg.get("bearPenalty", 1.2))
        max_bull = float(cfg.get("maxBull", 6))
        max_bear = float(cfg.get("maxBear", 6))
        min_bars = int(float(cfg.get("minBars", 30)))
        veto = str(cfg.get("veto", "true")).lower() in ("1", "true", "yes", "on")
        veto_st = int(float(cfg.get("vetoStrength", 4)))
    except (TypeError, ValueError):
        bull_boost, bear_pen, max_bull, max_bear = 0.6, 1.2, 6.0, 6.0
        min_bars, veto, veto_st = 30, True, 4
    # 2026-11-28：全池消融 idiom 胜率 -1.71pp → 权重 0.697，自动降权（不硬删节点）
    try:
        from node.node_score_weights import node_weight
        _iw = node_weight("idiom", 1.0)
        bull_boost *= _iw
        bear_pen *= _iw
    except Exception:
        pass

    scored = _pool_from(ctx, "n_ancestral", "n_strict", "n_boost", "n_merge")
    cache = ctx.cache or {}
    out, n_bull, n_bear, n_veto = [], 0, 0, 0
    for cid, sc in scored:
        snaps = (cache.get(cid) or {}).get("snaps") or []
        if len(snaps) < min_bars:
            out.append((cid, sc))
            continue
        try:
            r = _kline_idiom(snaps)
        except Exception:  # noqa: BLE001
            out.append((cid, sc))
            continue
        hard = [nm for nm, st in (r.get("bearPairs") or []) if st >= veto_st]
        if veto and hard:
            n_veto += 1
            ctx.notes.append("[%s] 🚫 K线口诀否决 %s: %s" % (node.id, cid, "/".join(hard)))
            continue
        if r["bull"]:
            n_bull += 1
            sc += min(max_bull, bull_boost * r["bullStrength"])
        if r["bear"]:
            n_bear += 1
            sc -= min(max_bear, bear_pen * r["bearStrength"])
        out.append((cid, max(0.0, min(150.0, sc))))

    out.sort(key=lambda x: -x[1])
    ctx.stage(node.id, out)
    ctx.notes.append("[%s] 🕯 K线口诀: 看涨%d 看跌%d 否决%d / %d 只"
                     % (node.id, n_bull, n_bear, n_veto, len(scored)))
    return out


def _ancestral_adjust(snaps, hp):
    """12 条祖训/口诀打分（与 APK AncestralRulesNode.evaluateRules 同口径）。

    snaps 按日期升序，≥20 根。返回 (adjustment:int, summary:str)。"""
    def chg(i):
        if i < 1:
            return 0.0
        base = snaps[i - 1].get("close") or 0
        cur = snaps[i].get("close") or 0
        return (cur / base - 1) * 100 if base else 0.0

    today, prev = snaps[-1], snaps[-2]
    win = snaps[-60:]
    closes = [s.get("close") or 0 for s in win]
    hi60 = max(closes) if closes else 0.0
    lo60 = min(closes) if closes else 0.0
    c = today.get("close") or 0
    pos = (c - lo60) / (hi60 - lo60) if hi60 > lo60 else 0.5
    # 位置口径与 APK PricePositionAnalyzer.fromHighLow 一致（0=最低, 1=最高）
    o_ = today.get("open") or 0
    h_ = today.get("high") or 0
    l_ = today.get("low") or 0
    body = abs(c - o_)
    vols = [float(s.get("volume") or 0) for s in win]
    avg_vol = sum(vols) / len(vols) if vols else 0.0
    vol_ratio = (float(today.get("volume") or 0) / avg_vol) if avg_vol > 0 else 1.0
    today_pct = today.get("changePct")
    if today_pct is None:
        today_pct = chg(len(snaps) - 1)
    turnover = float(today.get("turnoverRate") or 0)

    low_pos = pos < 0.15
    high_pos = pos > 0.95
    tags, adj = [], 0

    # 规则1 高开要跑
    gap = ((o_ / (prev.get("close") or 1)) - 1) if (prev.get("close") or 0) else 0.0
    if gap > 0.02 and c < o_:
        pen = {"SHORT": -10, "MID": -5}.get(hp, -3)
        adj += pen
        tags.append("高开要跑(%.1f%%高开收阴%d)" % (gap * 100, pen))

    # 规则2 买无人问津时
    if low_pos and (0 < turnover < 1.0 or vol_ratio < 0.5):
        bon = {"LONG": 15, "MID": 12, "SHORT": 5}.get(hp, 3)
        adj += bon
        tags.append("买无人问津(低位+低量+%d)" % bon)

    # 规则3 卖人声鼎沸时
    if high_pos and (turnover > 8.0 or (vol_ratio > 2.0 and abs(today_pct) < 1.0)):
        pen = {"SHORT": -15, "MID": -10}.get(hp, -8)
        adj += pen
        tags.append("卖人声鼎沸(高位+放量滞涨%d)" % pen)

    # 规则4 低位利空=利好
    lower_shadow = (o_ - l_) > 2 * body and l_ < o_
    if low_pos and (today_pct < -3.0 or lower_shadow):
        bon = {"LONG": 18, "MID": 15, "SHORT": 8}.get(hp, 5)
        adj += bon
        reason = "大跌%.1f%%" % today_pct if today_pct < -3.0 else "长下影线"
        tags.append("低位利空=利好(%s+%d)" % (reason, bon))

    # 规则5 高位利好=利空
    upper_shadow = (h_ - o_) > 2 * body and h_ > o_
    if high_pos and (today_pct > 3.0 or upper_shadow):
        pen = {"SHORT": -12, "MID": -15}.get(hp, -18)
        adj += pen
        reason = "大涨%.1f%%" % today_pct if today_pct > 3.0 else "长上影线"
        tags.append("高位利好=利空(%s%d)" % (reason, pen))

    # 规则6 买横买坑不买竖
    win20 = win[-20:]
    hi20 = max((s.get("high") or s.get("close") or 0) for s in win20) if win20 else 0.0
    lo20 = min((s.get("low") or s.get("close") or 0) for s in win20) if win20 else 0.0
    amp20 = (hi20 / lo20 - 1) * 100 if lo20 > 0 else 0.0
    base5 = closes[-6] if len(closes) > 5 else c
    gain5 = (c / base5 - 1) * 100 if base5 > 0 else 0.0
    dd60 = (c / hi60 - 1) * 100 if hi60 > 0 else 0.0
    if gain5 >= 15.0:
        pen = {"SHORT": -10, "MID": -8}.get(hp, -5)
        adj += pen
        tags.append("不买竖(5日%.1f%%%d)" % (gain5, pen))
    elif (0.001 <= amp20 <= 8.0 and not high_pos) or (dd60 <= -12.0 and pos < 0.35):
        bon = {"SHORT": 6, "MID": 8}.get(hp, 10)
        adj += bon
        if dd60 <= -12.0 and pos < 0.35:
            tags.append("买坑(回撤%.1f%%+%d)" % (dd60, bon))
        else:
            tags.append("买横(20日振幅%.1f%%+%d)" % (amp20, bon))

    # 规则7 连续小涨是真涨
    c1, c2, c3 = chg(len(snaps) - 1), chg(len(snaps) - 2), chg(len(snaps) - 3)
    cum3 = ((1 + c1 / 100) * (1 + c2 / 100) * (1 + c3 / 100) - 1) * 100
    if all(0.3 <= x <= 3.0 for x in (c1, c2, c3)) and cum3 <= 6.0:
        bon = {"SHORT": 8, "MID": 6}.get(hp, 5)
        adj += bon
        tags.append("连续小涨(3日%.1f%%+%d)" % (cum3, bon))

    # 规则8 连续大涨要离场
    big_up = sum(1 for x in (c1, c2, c3) if x >= 6.0)
    if cum3 >= 12.0 or big_up >= 2:
        pen = {"SHORT": -12, "MID": -10}.get(hp, -8)
        adj += pen
        tags.append("连续大涨(3日%.1f%%%d)" % (cum3, pen))

    # 规则9 大幅冲高易回踩
    rng_today = (h_ / l_ - 1) * 100 if l_ > 0 else 0.0
    if rng_today >= 7.0 and (h_ - max(o_, c)) > 2 * body:
        pen = {"SHORT": -8, "MID": -6}.get(hp, -5)
        adj += pen
        tags.append("冲高易回踩(振幅%.1f%%%d)" % (rng_today, pen))

    # 规则10 急跌无量是洗盘
    if today_pct <= -3.0 and vol_ratio < 0.8:
        bon = {"SHORT": 6, "MID": 4}.get(hp, 3)
        adj += bon
        tags.append("急跌无量=洗盘(%.1f%%缩量+%d)" % (today_pct, bon))

    # 规则11 缓跌放量立马撤
    if (-3.0 <= c1 <= -0.1) and (-3.0 <= c2 <= -0.1) and vol_ratio > 1.5:
        pen = {"SHORT": -12, "MID": -10}.get(hp, -8)
        adj += pen
        tags.append("缓跌放量撤(量比%.2f%d)" % (vol_ratio, pen))

    # 规则12 不挖深坑不大买
    if dd60 <= -20.0:
        bon = {"SHORT": 5, "MID": 6}.get(hp, 8)
        adj += bon
        tags.append("深坑大买(回撤%.1f%%+%d)" % (dd60, bon))

    # ── 规则13/14：2026-09-19 新增（来源《选股口诀》量价核心篇）──
    # 规则13 突破不放量，十次九次诓
    #   价格已触及/突破近 20 日高点，但当日量比 < 1.0（未放量）→ 大概率假突破，重罚。
    c_now = float(closes[-1] or 0)
    if hi20 > 0 and c_now >= hi20 * 0.995 and vol_ratio < 1.0:
        pen = {"SHORT": -12, "MID": -9}.get(hp, -7)
        adj += pen
        tags.append("突破不放量=假突破(量比%.2f%d)" % (vol_ratio, pen))

    # 规则14 价涨量缩，小心见顶
    #   近 5 日已涨 ≥8% 却呈缩量（量比 < 0.85）→ 见顶预警，减分。
    chg5 = ((c_now / closes[-6] - 1) * 100
            if len(closes) >= 6 and closes[-6] else 0.0)
    if chg5 >= 8.0 and vol_ratio < 0.85:
        pen = {"SHORT": -10, "MID": -8}.get(hp, -6)
        adj += pen
        tags.append("价涨量缩见顶预警(5日%.1f%%+%d)" % (chg5, pen))

    return adj, ("; ".join(tags) if tags else "无触发")


@register("smart_money_filter")
def _smart_money_filter(ctx, node, inputs):
    """主力资金过滤：无资金数据时取前 minScore 名排序；并施加板块轮动惩罚(v6)。

    惩罚闭环对齐 APK SmartMoneyFilter：读上游 n_rot_pen.sectorPenalties 对所属
    受罚板块的个股降分；防守模式下（defensive_codes 非空）保留防守高息候选。
    """
    scored = (ctx.get("n_event") or ctx.get("n_idiom") or ctx.get("n_ancestral")
              or ctx.get("n_boost") or [])
    scored = sorted(scored, key=lambda x: -x[1])[:50]
    pen = (ctx.get("n_rot_pen") or {}).get("sectorPenalties") or {}
    leaders = (ctx.get("n_rot_pen") or {}).get("sectorLeaders") or {}
    if pen:
        rev = _stock_sector_map()
        adj, n_pen, n_half = [], 0, 0
        for cid, sc in scored:
            cand = [(pen[s], s) for s in rev.get(cid, ()) if s in pen]
            if cand:
                d, s = min(cand)          # 取最重惩罚（对齐 APK minOrNull 口径）
                if cid in leaders.get(s, ()):
                    d = int(d * 0.5)      # v3 龙头豁免：板块内评分前N只惩罚减半
                    n_half += 1
                n_pen += 1
                adj.append((cid, max(0.0, min(100.0, float(sc) + max(-100, d)))))
            else:
                adj.append((cid, sc))
        adj.sort(key=lambda x: -x[1])
        scored = adj
        ctx.notes.append("[%s] 🧊 轮动惩罚施加：%d 只降分（龙头豁免减半 %d 只）"
                         % (node.id, n_pen, n_half))
    # 2026-09-29：minScore 阈值（对齐 APK SmartMoneyFilter）。
    #   此前 PC 端只取前 50 名、**完全忽略 XML 的 minScore** → 配置意图 ≠ 实际行为。
    #   veto=false 软模式：低于阈值者不剔除，只 -penalty 降权保留（与 d5_gate /
    #   financial_health 同一类：紧贴 n_ai 的硬过滤会误杀）。
    cfg = node.config or {}
    _ms = cfg.get("minScore")
    if _ms is None:
        _ms = cfg.get("minSignalStrength")
    min_sc = float(_ms) if _ms not in (None, "") else None
    veto = str(cfg.get("veto") or "true").strip().lower() not in ("0", "false", "no", "off")
    penalty = float(cfg.get("penalty") or 0.0)
    if min_sc is not None and scored:
        if veto:
            _b = len(scored)
            scored = [(c, s) for c, s in scored if float(s) >= min_sc]
            if len(scored) != _b:
                ctx.notes.append("[%s] 🧊 主力资金过滤：剔除 %d 只 < %.0f 分"
                                 % (node.id, _b - len(scored), min_sc))
        else:
            _low = sum(1 for _c, s in scored if float(s) < min_sc)
            scored = [(c, (max(0.0, min(100.0, float(s) - penalty))
                           if float(s) < min_sc else float(s))) for c, s in scored]
            scored.sort(key=lambda x: -x[1])
            if _low:
                ctx.notes.append("[%s] 🧊 主力资金过滤[软]：%d 只 <%.0f 分降权 -%.0f（保留不剔除）"
                                 % (node.id, _low, min_sc, penalty))

    # 防守高息候选兜底保留（APK SmartMoneyFilter 防守模式放宽 minScore）
    have = {c for c, _s in scored}
    kept = [c for c in (ctx.get("defensive_codes") or []) if c not in have]
    if kept:
        scored = sorted(scored + [(c, 25.0) for c in kept], key=lambda x: -x[1])
        ctx.notes.append("[%s] 🛡 防守高息保留 %d 只" % (node.id, len(kept)))
    ctx.stage("n_smart", scored)
    return scored


# ──────────────────────────────────────────────────────────────────────────
# leader_concept_boost：短线「优先龙头/行业/概念」加分（2026-11-11）
#   设计：短线选股优先从 龙头(板块内动量最强)/行业(热门板块成员)/概念(热门板块) 选股，
#         选不到（带标签票未过上游质量闸）时自然回落全量「备选池」（DAG 本就扫全量）。
#   实现：对上游 (cid, score) 列表命中风口标签者 +bonus 后重排，交 n_ai 裁切。
#   中长线不接本节点 → 保持全量广选（即「优先备选池」，不偏向动量热点）。
#   标签来源：① ctx.cache 内 20 日动量（无未来函数，可历史回测）；
#            ② 可选 data/dragon_head.json true_dragon（useFileEnrich=true，生产日更增强）。
#   开关：enabled(默认 on) / env LEADER_CONCEPT_BONUS=off（回测 A/B）/ bonus / topSectors /
#        leaderPerSector / minSectorMom / useFileEnrich。
# ──────────────────────────────────────────────────────────────────────────
def _leader_concept_tags(ctx, node):
    """返回风口标签集合（归一化到 sh/sz/bj 前缀）。"""
    cfg = dict(node.config or {})
    top_sectors = int(cfg.get("topSectors", 8) or 8)
    leader_per = int(cfg.get("leaderPerSector", 3) or 3)
    min_sector_mom = float(cfg.get("minSectorMom", 0.0) or 0.0)
    cache = getattr(ctx, "cache", None) or {}
    if not cache:
        return set()
    try:
        from util.industry_map import build_industry
        IND = build_industry() or {}
    except Exception:  # noqa: BLE001
        IND = {}
    # 每只票 20 日动量（取切片后最后 21 根，历史回测即 as-of 动量，无未来函数）
    mom = {}
    for code, ent in cache.items():
        snaps = (ent.get("snaps") or []) if isinstance(ent, dict) else []
        if len(snaps) < 21:
            continue
        try:
            c0 = float(snaps[-21]["close"]); c1 = float(snaps[-1]["close"])
        except (KeyError, TypeError, ValueError):
            continue
        if not c0 or not c1:
            continue
        mom[code] = c1 / c0 - 1.0
    if not mom:
        return set()
    # 按行业聚合板块动量（中位）。IND 用裸6位键，cache 键为 sh/sz/bj 前缀 → 取后6位匹配
    sec_mom = {}
    for code, m in mom.items():
        ind = IND.get(code[-6:], "")
        if ind:
            sec_mom.setdefault(ind, []).append(m)
    hot = []
    for ind, ms in sec_mom.items():
        med = sorted(ms)[len(ms) // 2]
        if med > min_sector_mom:
            hot.append((med, ind))
    hot.sort(reverse=True)
    hot_sectors = [ind for _, ind in hot[:top_sectors]]
    tags = set()
    for ind in hot_sectors:
        members = [c for c, m in mom.items() if IND.get(c[-6:], "") == ind]
        tags.update(members)                      # 行业/概念：板块全部成员
        members.sort(key=lambda c: -mom[c])
        tags.update(members[:leader_per])         # 龙头：板块内动量 top-N
    # 2026-12-18：近 N 日涨停收盘且回调 3~15% 的票（涨停池积累）并入优先标签。
    # 只用 asof 当日及之前的落盘数据，避免回测未来函数。
    if str(cfg.get("useRecentLimit", "true")).lower() in ("1", "true", "yes", "on"):
        try:
            _pb_path = os.path.join(os.getcwd(), "data", "first_limit_pool.json")
            if os.path.isfile(_pb_path):
                with open(_pb_path, encoding="utf-8") as _f:
                    _pb = json.load(_f) or {}
                _asof = str(_pb.get("asof") or "")[:10]
                _ctx_asof = str(getattr(ctx, "asof", "") or "")[:10]
                if _asof and (not _ctx_asof or _asof <= _ctx_asof):
                    for _r in (_pb.get("pullback") or {}).get("rows") or []:
                        _c = str(_r.get("code") or "")
                        if _c:
                            tags.add(_c)
        except Exception:  # noqa: BLE001
            pass
    # 可选文件增强（生产日更；回测关闭避免未来函数）
    if str(cfg.get("useFileEnrich", "false")).lower() in ("1", "true", "yes", "on"):
        try:
            p = os.path.join(os.getcwd(), "data", "dragon_head.json")
            if os.path.exists(p):
                dh = json.load(open(p, encoding="utf-8")) or {}
                for row in (dh.get("true_dragon") or []):
                    c = row.get("code") or row.get("secid")
                    if c:
                        tags.add(_sb_norm_code(c))
        except Exception:  # noqa: BLE001
            pass
    return tags


@register("leader_concept_boost")
def _leader_concept_boost(ctx, node, inputs):
    """短线「优先龙头/行业/概念」选股。

    mode=priority（默认，对应需求「优先…选不到再去备选池」）：
      在已通过上游质量闸的候选里，先取命中风口标签者（按分数），
      不足 cap 只时再用未标签（备选池）票补齐 → 实现「优先+回退」。
    mode=bonus：命中风口标签候选 +bonus 后整体重排（软加权）。
    中长线不接本节点 → 保持全量广选（优先备选池）。
    """
    cfg = dict(node.config or {})
    enabled = str(cfg.get("enabled", "on")).lower() in ("1", "true", "yes", "on")
    if os.environ.get("LEADER_CONCEPT_BONUS", "on").lower() == "off":
        enabled = False
    src = cfg.get("sourceNode") or "n_d5gate"
    scored = ctx.get(src) or []
    if not scored and isinstance(inputs, list):
        scored = inputs
    if not enabled:
        ctx.stage(node.id, scored)
        return scored
    mode = str(cfg.get("mode", "priority")).lower()
    cap = int(cfg.get("cap", 5) or 5)
    bonus = float(cfg.get("bonus", 8) or 8)
    tags = _leader_concept_tags(ctx, node)
    # 2026-12-19 用户口径：涨停积累池按星级加权（3星一字/不开板 > 2星炸板回封/尾盘封板 > 1星炸板未回封）。
    # 只对「涨停后回调 3~15%」名单加权（已在 tags 里），不改硬规则；可用 node.config star*Bonus 调权重。
    star_bonus = {}
    try:
        import json as _json3
        _lp = os.path.join(_REPO_ROOT, "data", "first_limit_pool.json")
        with open(_lp, encoding="utf-8") as _lf:
            _lpdoc = _json3.load(_lf) or {}
        _pb_asof = str((_lpdoc.get("pullback") or {}).get("asof") or _lpdoc.get("asof") or "")[:10]
        _ctx_asof = str(getattr(ctx, "asof", "") or "")[:10]
        if not _ctx_asof or not _pb_asof or _pb_asof <= _ctx_asof:
            _w3 = float(cfg.get("star3Bonus", 16) or 16)
            _w2 = float(cfg.get("star2Bonus", 8) or 8)
            _w1 = float(cfg.get("star1Bonus", 4) or 4)
            for _r in ((_lpdoc.get("pullback") or {}).get("rows") or []):
                _c = _sb_norm_code(str(_r.get("code") or ""))
                _st = int(_r.get("stars") or 1)
                if _c:
                    star_bonus[_c] = _w3 if _st >= 3 else (_w2 if _st == 2 else _w1)
    except Exception:  # noqa: BLE001
        star_bonus = {}
    if star_bonus:
        ctx.notes.append("[%s] ⭐ 涨停池星级加权：%d 只回调票（3星+%g/2星+%g/1星+%g）"
                         % (node.id, len(star_bonus),
                            float(cfg.get("star3Bonus", 16) or 16),
                            float(cfg.get("star2Bonus", 8) or 8),
                            float(cfg.get("star1Bonus", 4) or 4)))
    # 2026-11-16 用户口径：短线优先「当天 9:30 就封板」的龙头板块。
    # 数据源 smalltools/data/open_lock_leader.py → data/open_lock_leader.json（当日有效），
    # 命中「真龙头板块」的成员直接进 tags（软优先，不改硬规则/不硬剔）。
    if str(os.environ.get("OPEN_LOCK_BOOST", "on")).lower() != "off":
        try:
            import json as _json2
            _p = os.path.join(_REPO_ROOT, "data", "open_lock_leader.json")
            with open(_p, encoding="utf-8") as _f:
                _ol = _json2.load(_f)
            if str(_ol.get("date") or "") == time.strftime("%Y%m%d"):
                _n = 0
                for _s in (_ol.get("sectors") or []):
                    for _c in (_s.get("open_codes") or []) + (_s.get("all_codes") or []):
                        tags.add(_sb_norm_code(_c))
                        _n += 1
                if _n:
                    ctx.notes.append("[%s] 🔥 9:30 封板龙头板块优先：%s（%d 只入优先标签）"
                                     % (node.id, "、".join(s.get("sector", "")
                                                           for s in (_ol.get("sectors") or [])[:4]), _n))
        except Exception:  # noqa: BLE001
            pass
    items = []
    for item in scored:
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            cid, sc = item[0], item[1]
        elif isinstance(item, dict):
            cid = item.get("code") or item.get("secid")
            sc = item.get("score", 0.0)
        else:
            continue
        try:
            items.append((cid, float(sc or 0.0)))
        except (TypeError, ValueError):
            items.append((cid, 0.0))
    def _is_tagged(c):
        cc = _sb_norm_code(c)
        # 2026-12-19：仅当配置为负权重时排除优先标签（当前 1星=+4 正常加权）
        return (cc in tags) and star_bonus.get(cc, 0.0) >= 0.0

    def _sb_adj(c, sc):
        cc = _sb_norm_code(c)
        return sc + (bonus if _is_tagged(c) else 0.0) + star_bonus.get(cc, 0.0)
    if mode == "bonus":
        out = sorted(((c, _sb_adj(c, s)) for c, s in items), key=lambda x: -x[1])
    else:  # priority 两阶段优先（同标签内按 精选分+星级加权 排序）
        tagged = sorted(((c, _sb_adj(c, s)) for c, s in items if _is_tagged(c)),
                        key=lambda x: -x[1])
        untagged = sorted(((c, _sb_adj(c, s)) for c, s in items if not _is_tagged(c)),
                          key=lambda x: -x[1])
        out = (tagged + untagged)[:cap]
    ctx.stage(node.id, out)
    return out


# ── 中线四臂（A/B/C/D/E）兜底顺序表（2026-11-30，用户口径「四臂全部保留 + 出票打标」）──
#   A = 修前基线：兜底只认 n_smart/n_idiom/n_ancestral/n_boost → 牛市链（newsguard/finance 都空）
#       n_ai 空转 → 18 年 0 成交（§140.9 结构性发现）。
#   B = 兜底补齐但 n_merge 排在 n_defensive 之前 + 牛市高位闸 -8。
#   C = B + 牛市关高位闸（maxPos60=0）。
#   D = n_defensive 排 n_merge 之前 + 关高位闸（当前生产口径，§140.12 D 臂）。
#   E = D 的折中：高位闸 -3（用户 2026-11-30 提的「回撤折中」对照）。
#   ⚠ 顺序很关键：n_defensive 必须在 n_merge 之前 —— 震荡/熊市靠防御池供票（§140.9 熊市
#     13 笔 +19.40%），若让 n_merge 抢先，熊市会退化成趋势票（+5.22%）。
_AI_FALLBACK_LEGACY = ("n_smart", "n_idiom", "n_ancestral", "n_boost")
_AI_FALLBACK_DEF_FIRST = ("n_smart", "n_idiom", "n_ancestral", "n_boost",
                          "n_newsguard", "n_finance", "n_pe_peer",
                          "n_defensive", "defensive_dividend", "n_heat", "heat_score",
                          "n_merge", "n_base_guard")
_AI_FALLBACK_MERGE_FIRST = ("n_smart", "n_idiom", "n_ancestral", "n_boost",
                            "n_newsguard", "n_finance", "n_pe_peer",
                            "n_merge", "n_base_guard",
                            "n_defensive", "defensive_dividend",
                            "n_heat", "heat_score")
_AI_FALLBACK_ORDERS = {"def_first": _AI_FALLBACK_DEF_FIRST,
                       "merge_first": _AI_FALLBACK_MERGE_FIRST,
                       "legacy": _AI_FALLBACK_LEGACY}

MID_ARMS = {
    "A": {"fallback": "legacy", "maxPos60": -8, "desc": "修前基线（兜底缺4键）"},
    "B": {"fallback": "merge_first", "maxPos60": -8, "desc": "兜底补齐+merge先+保留高位闸"},
    "C": {"fallback": "merge_first", "maxPos60": 0, "desc": "B+牛市关高位闸"},
    "D": {"fallback": "def_first", "maxPos60": 0, "desc": "防御池先+关高位闸（生产）"},
    "E": {"fallback": "def_first", "maxPos60": -3, "desc": "D 折中：高位闸 -3"},
}
MID_ARM_DEFAULT = "D"

# 2026-12-01：按行情状态选主臂（用户口径「熊市/震荡/牛市各选哪个最好」）。
# 依据（候选级 §140.13.2 + 逐笔 §140.9/§140.12 交叉）：
#   BULLISH     → B 候选级 f20 80.0%/+7.34%、f60 80.0%/+16.38%（n=5）：高位闸在牛市有效
#   OSCILLATION → C B/C 在震荡链上数据完全等价（高位闸只在牛市链切换），C 覆盖 51 笔最多
#   BEARISH     → D 候选级 merge 先亏更少（-4.02% vs -8.72%），但逐笔熊市 13 笔 +19.40%
#                  靠防御池供票；生产是「做T+止损」逐笔口径，故取 D
#   CRASH       → D 候选级 f20 66.7%/+2.21%，四臂中唯一显著抗跌
# ⚠ 分状态每格样本仅 3~26 笔，属小样本方向性结论；MID_ARM_MODE=single 可回落固定 D。
MID_STATE_ARMS = {
    "BULLISH": "B",
    "OSCILLATION": "C",
    "BEARISH": "D",
    "CRASH": "D",
    "UNKNOWN": MID_ARM_DEFAULT,
}


@register("ai_predict")
def _ai_predict(ctx, node, inputs):
    """AI 精选（回测近似，与 APK AIPredictNode 同语义）：
    仅当过滤后候选 >3 才收敛 top take（真实 APK 在此对 >3 候选调 LLM 精选取 top5）；
    ≤3 只全保留，不调用 AI。"""
    # 2026-11-30：四臂并行时记录本次实际用的 config，供 eval_mid_arms 复用（take 等）。
    try:
        ctx.last_ai_cfg = dict(node.config or {})
    except Exception:  # noqa: BLE001
        pass
    # 2026-09-27 重排：n_ai 改为「参数驱动读上游」——sourceNode（重排后 = n_mf_consol）
    # 指向加权后的 scored；上游节点输出为 dict 时取其 "scored" 字段。
    # 现有输入参数全部保留为兜底：n_mf_consol.scored → n_smart → n_idiom →
    # n_ancestral → n_boost；take 仍生效（默认 5）。
    src = node.config.get("sourceNode")
    scored = None
    if src and ctx.get(src):
        _s = ctx.get(src)
        scored = _s["scored"] if isinstance(_s, dict) and "scored" in _s else _s
    if not scored:
        _mf = ctx.get("n_mf_consol")
        if isinstance(_mf, dict) and _mf.get("scored"):
            scored = _mf["scored"]
    if not scored:
        # 2026-11-29：中线删掉 n_smart/n_idiom/n_ancestral/n_boost 后，兜底要能吃到
        # n_pe_peer（Passthrough 可能给 dict），统一走 _as_score_pairs 归一化。
        # 2026-11-30：补齐「删点后真正的上游」。原列表漏了 n_finance/n_pe_peer/n_merge/n_base_guard，
        #   导致看涨链（n_newsguard/n_finance 都输出 0）时 n_ai 空转 → n_orders 无单 →
        #   中线 22 个 BULLISH 锚点 18 年 0 成交（§140.9 结构性发现）。
        #   顺序很关键：n_defensive 必须排在 n_merge 之前 —— 震荡/熊市靠防御池供票
        #   （§140.9：熊市 13 笔 +19.40%），若让 n_merge 抢先，熊市会退化成趋势票（+5.22%）。
        #   牛市里 n_defensive 通常为空，自然回落到 n_merge，正是这次要修的场景。
        # 2026-11-30：顺序可由 config.fallbackOrder 覆盖（四臂 A/B/C/D/E 用），
        #   默认 def_first = 生产口径；APK AIPredictNode 同参数字段。
        _order_key = str(node.config.get("fallbackOrder") or "def_first")
        _order = _AI_FALLBACK_ORDERS.get(_order_key) or _AI_FALLBACK_DEF_FIRST
        for _key in _order:
            _v = ctx.get(_key)
            if not _v:
                continue
            scored, _bad = _as_score_pairs_loose(_v)
            if scored:
                break
    take = int(node.config.get("take", 5))
    top = scored if len(scored) <= 3 else scored[:take]
    ctx.stage("n_ai", top)
    return top


def eval_mid_arms(ctx, arms=None):
    """中线四臂低成本重算（2026-11-30）：复用同一次 DAG 的 stage 输出，
    只重跑 n_ai（换兜底顺序）→ n_orders（换 maxPos60），返回 {arm: [order, ...]}。

    为什么不在 DAG 里跑 5 遍：上游 n_pool→n_merge→n_defensive 才是耗时大头（~100s），
    四臂之间只差「兜底顺序」和「高位闸」两个标量，重跑末两节点即可（毫秒级）。
    调用方（AutoQuant/usecase_screen.py）负责合并去重与打标。
    """
    arms = arms or list(MID_ARMS)
    ai_cfg = dict(getattr(ctx, "last_ai_cfg", None) or {"take": 5})
    od_cfg = dict(getattr(ctx, "last_orders_cfg", None) or {})
    if not od_cfg:
        return {}
    base_ai = ctx.stage_outputs.get("n_ai")
    base_orders = list(ctx.orders or [])
    # 高位闸只在「牛市链」上按臂切换：震荡/熊市链四臂一致（XML 里本来就是 -8，
    # 靠粘合低吸，这道闸有效）。方向取 ctx.direction，缺失则从 n_market_direction 推。
    _dir = str(getattr(ctx, "direction", "") or "").upper()
    if not _dir:
        _md = ctx.stage_outputs.get("n_market_direction") or {}
        if isinstance(_md, dict):
            _dir = str(_md.get("direction") or _md.get("state") or "").upper()
    _is_bull = _dir.startswith("BULL")
    _base_pos = str(od_cfg.get("maxPos60", "-8"))
    # 四臂重算时关掉 agent 打分：n_orders 的 AGENT_ORDER_SCORE 可能走 LLM（每轮 3s+×5 臂）。
    # 它只影响排序不影响成员集合，臂标记不受影响；基础那一次已按生产口径付过成本。
    _prev_ag = os.environ.get("AGENT_ORDER_SCORE")
    os.environ["AGENT_ORDER_SCORE"] = "off"
    out = {}
    try:
        for arm in arms:
            d = MID_ARMS.get(arm)
            if not d:
                continue
            _ai = Node("n_ai", "AI精选", "ai_predict",
                       dict(ai_cfg, fallbackOrder=d["fallback"]))
            _od = Node("n_orders", "买入订单生成", "generate_orders",
                       dict(od_cfg, maxPos60=str(d["maxPos60"]) if _is_bull else _base_pos))
            _n0 = len(ctx.notes)
            try:
                _pairs = _ai_predict(ctx, _ai, None)
                _orders = _generate_orders(ctx, _od, _pairs) or []
            except Exception as e:  # noqa: BLE001
                ctx.notes.append("[%s] 四臂重算失败：%s" % (arm, e))
                _orders = []
            finally:
                del ctx.notes[_n0:]
            out[arm] = [dict(o) for o in _orders]
    finally:
        if base_ai is None:
            ctx.stage_outputs.pop("n_ai", None)
        else:
            ctx.stage_outputs["n_ai"] = base_ai
        ctx.orders = base_orders
        if _prev_ag is None:
            os.environ.pop("AGENT_ORDER_SCORE", None)
        else:
            os.environ["AGENT_ORDER_SCORE"] = _prev_ag
    return out


def merge_arm_orders(arm_orders, cap=5, prefer=None, keep_base=True):
    """把 {arm: [order]} 合并成 [order]，每只票带 arm 标记（多臂命中 → "B,C,D"）。

    合并口径（2026-11-30 用户口径「四臂全部保留 + 出票打标」）：
      · keep_base=True（默认）：**先整臂保留 prefer[0]（默认 D=生产臂）的全部票**，
        名额有余额才用其它臂的票补齐（按「命中臂数 → score」排序）。
        这样生产结果不因打标而变，标记只是信息增量。
      · keep_base=False：完全按「多臂共识优先」重排后取 cap（会牺牲 D 臂独有票）。
    cap = 合并后总名额（用户口径单轮 5 只）。
    """
    prefer = prefer or [MID_ARM_DEFAULT]
    base_arm = prefer[0]
    best = {}
    for arm, lst in arm_orders.items():
        for idx, o in enumerate(lst or []):
            sid = o.get("secid") or o.get("code")
            if not sid:
                continue
            rec = best.get(sid)
            if rec is None:
                rec = {"order": o, "arms": [], "score": float(o.get("score") or 0),
                       "base_rank": None}
                best[sid] = rec
            if arm not in rec["arms"]:
                rec["arms"].append(arm)
            if arm == base_arm and rec["base_rank"] is None:
                rec["base_rank"] = idx
            if float(o.get("score") or 0) > rec["score"]:
                rec["order"], rec["score"] = o, float(o.get("score") or 0)
    rows = list(best.values())
    # 2026-12-14 用户口径：**单 D/E 是弱信号**（87 笔里 9 笔、胜率 33.3%、均值 -4.59%，见手册 §176.3），
    #   MID_ARM_WEAK=down(默认:排序分×0.5) / drop(直接剔除) / off。
    _weak = str(os.environ.get("MID_ARM_WEAK", "down")).strip().lower()
    if _weak != "off":
        _is_weak = lambda rr: bool(rr.get("arms")) and set(rr["arms"]) <= {"D", "E"}
        if _weak == "drop":
            _before = len(rows)
            rows = [r for r in rows if not _is_weak(r)]
            if len(rows) != _before:
                pass  # 剔除数量可由调用方日志观察（保持函数无副作用）
        else:
            for r in rows:
                if _is_weak(r):
                    r["score"] = float(r.get("score") or 0) * 0.5
    if keep_base:
        base = sorted([r for r in rows if r["base_rank"] is not None],
                      key=lambda r: r["base_rank"])
        others = sorted([r for r in rows if r["base_rank"] is None],
                        key=lambda r: (-len(r["arms"]), -r["score"]))
        rows = base[:cap] + others[:max(0, cap - len(base))]
    else:
        rows = sorted(rows, key=lambda r: (-len(r["arms"]), -r["score"]))[:cap]
    out = []
    for r in rows[:max(1, int(cap))]:
        o = dict(r["order"])
        # 弱臂降权要同步落到订单分（否则排序按降后、输出还是原分，回测/展示会不一致）
        if _weak == "down" and set(r.get("arms") or []) <= {"D", "E"}:
            try:
                o["score"] = float(o.get("score") or 0) * 0.5
            except Exception:
                pass
        o["arm"] = ",".join(r["arms"])
        o["arm_agree"] = len(r["arms"])
        # 2026-12-13：臂标也写进入场 reason —— 回测按 pipeline 分桶只看 reason/scheme，
        # 不写进去就会全部落「中线_其他」。
        _rs = str(o.get("reason") or "")
        if o["arm"] and "臂" not in _rs:
            o["reason"] = "%s｜臂%s" % (_rs, o["arm"].replace(",", ""))
        # 弱臂（只有 D/E）加标注，便于台账/回测分桶
        if set(r.get("arms") or []) <= {"D", "E"} and "臂弱" not in str(o.get("reason") or ""):
            o["reason"] = "%s｜臂弱" % o.get("reason")
        out.append(o)
    return out


def _candle_veto_bearish(snaps):
    """近端强看空形态否决（与 APK CandlePatternDetector 同口径，供 generate_orders）。

    形态匹配只做标注、看涨才买入——候选近端(最近≤6 根 K 内收口)命中强看跌反转形态
    (看跌吞没/乌云盖顶/三乌鸦/黄昏之星，对应 APK strength≥3 的 BEARISH 形态)直接剔除。
    规则尽量贴近 APK 实现并宁缺毋滥（宁可放过、不可误杀），返回命中形态名或 None。"""
    try:
        if not snaps or len(snaps) < 30:
            return None
        tail = snaps[-6:]
        n = len(tail)

        def fv(k, i, dflt=0.0):
            try:
                return float(tail[i].get(k, dflt))
            except (TypeError, ValueError):
                return dflt

        def body(i):
            return abs(fv("close", i) - fv("open", i))

        mb = sum(body(i) for i in range(n - 1)) / max(n - 1, 1)
        up = lambda i: fv("close", i) >= fv("open", i)  # noqa: E731
        dn = lambda i: fv("close", i) < fv("open", i)   # noqa: E731

        def engulfs_bearish(i):
            """末根大阴实体完全包裹前一根阳线实体 → 看跌吞没(APK strength=4)。"""
            if i < 1 or not (dn(i) and up(i - 1)):
                return False
            o1, c1 = fv("open", i - 1), fv("close", i - 1)
            o2, c2 = fv("open", i), fv("close", i)
            return (c2 < o1 and o2 >= c1 and (o2 - c2) > 1.2 * max(mb, body(i - 1), 1e-9))

        def dark_cloud(i):
            """前阳线收阴、收盘跌入前阳实体下半且高开 → 乌云盖顶(APK strength=3)。"""
            if i < 1 or not (dn(i) and up(i - 1)):
                return False
            o1, c1 = fv("open", i - 1), fv("close", i - 1)
            o2, c2 = fv("open", i), fv("close", i)
            return (o2 >= c1 and c2 < c1 and c2 > o1
                    and (c1 - c2) >= 0.5 * (c1 - o1) and body(i) > 0.8 * max(mb, 1e-9))

        def three_crows(i):
            """末尾连续 3 根阴线、收盘逐级走低 → 三乌鸦(APK strength=3)。"""
            if i < 2:
                return False
            for j in range(i - 2, i + 1):
                if not dn(j):
                    return False
                if j > i - 2 and fv("close", j) >= fv("close", j - 1):
                    return False
            return True

        def evening_star(i):
            """长阳 → 小实体星 → 长阴(收于首阳实体中下部) → 黄昏之星(APK strength=5)。"""
            if i < 2:
                return False
            if not (up(i - 2) and dn(i) and up(i) is False):
                return False
            o1, c1 = fv("open", i - 2), fv("close", i - 2)
            o2, c2 = fv("open", i - 1), fv("close", i - 1)
            o3, c3 = fv("open", i), fv("close", i)
            star = abs(c2 - o2) <= 0.5 * max(mb, 1e-9)
            mid1 = (o1 + c1) / 2.0
            return (o2 > c1 and star and c3 < mid1 and o3 > o2 and c1 > o1)

        # 只检查近端：从窗口倒数第 1 根(收口处)向前最多 3 根（吞没/乌云=1, 三鸦/星=2）
        for i in range(n - 1, max(n - 3, 0) - 1, -1):
            if engulfs_bearish(i):
                return "看跌吞没"
            if dark_cloud(i):
                return "乌云盖顶"
            if three_crows(i):
                return "三乌鸦"
            if evening_star(i):
                return "黄昏之星"
        return None
    except Exception:  # noqa: BLE001 - 形态否决属增强逻辑，异常时放行不阻塞选股
        return None


def _tail_fv(s, k, dflt=0.0):
    try:
        return float(s.get(k, dflt))
    except (TypeError, ValueError):
        return dflt


def _near_pattern_tail(tail):
    """近端(≤6根)强看涨/看跌经典形态——逐条镜像 APK CandlePatternDetector 对
    candles.takeLast(6) 的判定（复杂度≥30 根的形态在 6 根切片内天然不触发）。

    返回 (bull_name, bull_strength, bear_name, bear_strength)；每方向取 strength≥3
    的最高强度形态：bull=早晨之星5/看涨吞没4/上升三法4/红三兵3/刺透3/锤子线3，
    bear=黄昏之星5/看跌吞没4/下降三法4/三乌鸦3/乌云盖顶3/射击之星3。"""
    n = len(tail)
    if n < 3:
        return None, 0, None, 0

    def fv(i, k):
        return _tail_fv(tail[i], k)

    def body(i):
        return abs(fv(i, "close") - fv(i, "open"))

    mb = sum(body(i) for i in range(n)) / n
    up = lambda i: fv(i, "close") >= fv(i, "open")  # noqa: E731
    dn = lambda i: fv(i, "close") < fv(i, "open")   # noqa: E731

    # ── 看多 ──
    def morning_star():
        if n < 3:
            return False
        o1, c1 = fv(n - 3, "open"), fv(n - 3, "close")
        b2 = abs(fv(n - 2, "close") - fv(n - 2, "open"))
        b3 = fv(n - 1, "close") - fv(n - 1, "open")
        if (o1 - c1) <= 0 or (o1 - c1) < mb * 1.2 or b2 > mb * 0.4:
            return False
        if b3 <= 0 or fv(n - 1, "close") < (o1 + c1) / 2:
            return False
        return fv(n - 2, "low") <= c1

    def rising_three():
        if n < 5:
            return False
        o1, c1 = fv(n - 5, "open"), fv(n - 5, "close")
        b1 = c1 - o1
        b5 = fv(n - 1, "close") - fv(n - 1, "open")
        if b1 <= 0 or b1 < mb * 1.3 or b5 <= 0 or fv(n - 1, "close") <= c1:
            return False
        small = b1 * 0.6
        for off in (n - 4, n - 3, n - 2):
            b = fv(off, "close") - fv(off, "open")
            if b > 0 and abs(b) > small:
                return False
            if fv(off, "close") < o1 or fv(off, "close") > c1:
                return False
        return True

    def bull_engulf():
        if n < 2 or fv(n - 2, "close") >= fv(n - 2, "open"):
            return False
        o2, c2 = fv(n - 1, "open"), fv(n - 1, "close")
        if c2 <= o2 or o2 > fv(n - 2, "open") or c2 < fv(n - 2, "close"):
            return False
        return (c2 - o2) >= mb * 0.8

    def three_white():
        if n < 3:
            return False
        c1, c2, c3 = (fv(n - 3, "close"), fv(n - 2, "close"), fv(n - 1, "close"))
        o1, o2, o3 = (fv(n - 3, "open"), fv(n - 2, "open"), fv(n - 1, "open"))
        for i in (n - 3, n - 2, n - 1):
            if fv(i, "close") <= fv(i, "open") or (fv(i, "close") - fv(i, "open")) < mb * 0.6:
                return False
            if (fv(i, "high") - fv(i, "close")) > (fv(i, "close") - fv(i, "open")) * 0.3:
                return False
        return c2 > c1 and c3 > c2 and o2 >= o1 and o3 >= o2

    def piercing():
        if n < 2 or fv(n - 2, "close") >= fv(n - 2, "open"):
            return False
        o2, c2 = fv(n - 1, "open"), fv(n - 1, "close")
        if c2 <= o2 or o2 > fv(n - 2, "low"):
            return False
        mid1 = (fv(n - 2, "open") + fv(n - 2, "close")) / 2
        return c2 >= mid1 and c2 <= fv(n - 2, "open")

    def hammer():
        if n < 5:
            return False
        b = body(n - 1)
        low_sh = min(fv(n - 1, "open"), fv(n - 1, "close")) - fv(n - 1, "low")
        up_sh = fv(n - 1, "high") - max(fv(n - 1, "open"), fv(n - 1, "close"))
        if b <= 0 or low_sh < b * 2 or up_sh > b * 0.3:
            return False
        return fv(n - 1, "close") < fv(n - 5, "close") * 0.98

    # ── 看空 ──
    def evening_star():
        if n < 3:
            return False
        o1, c1 = fv(n - 3, "open"), fv(n - 3, "close")
        b2 = abs(fv(n - 2, "close") - fv(n - 2, "open"))
        b3 = fv(n - 1, "open") - fv(n - 1, "close")
        if (c1 - o1) <= 0 or (c1 - o1) < mb * 1.2 or b2 > mb * 0.4:
            return False
        if b3 <= 0 or fv(n - 1, "close") > (o1 + c1) / 2:
            return False
        return fv(n - 2, "high") >= c1

    def falling_three():
        if n < 5:
            return False
        o1, c1 = fv(n - 5, "open"), fv(n - 5, "close")
        b1 = o1 - c1
        b5 = fv(n - 1, "open") - fv(n - 1, "close")
        if b1 <= 0 or b1 < mb * 1.3 or b5 <= 0 or fv(n - 1, "close") >= c1:
            return False
        small = b1 * 0.6
        for off in (n - 4, n - 3, n - 2):
            b = fv(off, "open") - fv(off, "close")
            if b > 0 and abs(fv(off, "close") - fv(off, "open")) > small:
                return False
            if fv(off, "close") > o1 or fv(off, "close") < c1:
                return False
        return True

    def bear_engulf():
        if n < 2 or fv(n - 2, "close") <= fv(n - 2, "open"):
            return False
        o2, c2 = fv(n - 1, "open"), fv(n - 1, "close")
        if c2 >= o2 or o2 < fv(n - 2, "open") or c2 > fv(n - 2, "close"):
            return False
        return (o2 - c2) >= mb * 0.8

    def three_crows():
        if n < 3:
            return False
        c1, c2, c3 = (fv(n - 3, "close"), fv(n - 2, "close"), fv(n - 1, "close"))
        o1, o2, o3 = (fv(n - 3, "open"), fv(n - 2, "open"), fv(n - 1, "open"))
        for i in (n - 3, n - 2, n - 1):
            if fv(i, "close") >= fv(i, "open") or (fv(i, "open") - fv(i, "close")) < mb * 0.6:
                return False
            if (fv(i, "low") - fv(i, "close")) > (fv(i, "open") - fv(i, "close")) * 0.3:
                return False
        return c2 < c1 and c3 < c2 and o2 <= o1 and o3 <= o2

    def dark_cloud():
        if n < 2 or fv(n - 2, "close") <= fv(n - 2, "open"):
            return False
        o2, c2 = fv(n - 1, "open"), fv(n - 1, "close")
        if c2 >= o2 or o2 < fv(n - 2, "high"):
            return False
        mid1 = (fv(n - 2, "open") + fv(n - 2, "close")) / 2
        return c2 <= mid1 and c2 >= fv(n - 2, "open")

    def shooting_star():
        if n < 5:
            return False
        b = body(n - 1)
        up_sh = fv(n - 1, "high") - max(fv(n - 1, "open"), fv(n - 1, "close"))
        low_sh = min(fv(n - 1, "open"), fv(n - 1, "close")) - fv(n - 1, "low")
        if b <= 0 or up_sh < b * 2 or low_sh > b * 0.3:
            return False
        return fv(n - 1, "close") > fv(n - 5, "close") * 1.02

    bull = [("早晨之星", 5, morning_star), ("看涨吞没", 4, bull_engulf),
            ("上升三法", 4, rising_three), ("红三兵", 3, three_white),
            ("刺透形态", 3, piercing), ("锤子线", 3, hammer)]
    bear = [("黄昏之星", 5, evening_star), ("看跌吞没", 4, bear_engulf),
            ("下降三法", 4, falling_three), ("三乌鸦", 3, three_crows),
            ("乌云盖顶", 3, dark_cloud), ("射击之星", 3, shooting_star)]
    # 每方向取「命中形态中的最高强度」计分（与 APK detect(takeLast(6)).maxOfOrNull 同口径）
    bull_hit = [st for nm, st, fn in bull if fn()]
    bear_hit = [st for nm, st, fn in bear if fn()]
    bull_st = max(bull_hit) if bull_hit else 0
    bear_st = max(bear_hit) if bear_hit else 0
    bull_name = next((nm for nm, st, fn in bull if fn() and st == bull_st), None)
    bear_name = next((nm for nm, st, fn in bear if fn() and st == bear_st), None)
    return bull_name, bull_st, bear_name, bear_st


# ══════════════════════════════════════════════════════════════════
# K 线口诀识别（2026-09-12 用户新增；《常见K线图.txt》前 25 行）
# ══════════════════════════════════════════════════════════════════

def _idiom_ma(closes, k, i):
    """以 i 为末位的 k 日均线；样本不足返回 None。"""
    if i + 1 < k or i < 0:
        return None
    return sum(closes[i - k + 1:i + 1]) / k


def _kline_idiom(snaps):
    """K 线口诀／经典形态识别（与 APK KlineIdiomNode 同口径）。

    口诀五条（用户原文）：
      ① 三阳不过阴撤退（看跌 3）    ② 三阴不过阳进场（看涨 3）
      ③ 一阳吞三线撤离（高位看跌 2；低位视作反转看涨 2）
      ④ 两阳夹一阴会涨（看涨 4 = 多方炮）  ⑤ 两阴夹一阳离场（看跌 4 = 空方炮）
    经典/大型形态：一阳穿三线(出水芙蓉)、连续下跌T线见、前进红三兵、平底镊子线、
      断头铡刀、倒V型/倒锤线、剧涨并排红、头肩顶、圆弧顶/圆底、底部直角三角形；
      并并入 _near_pattern_tail 的近端 12 条经典形态（避免两份口径打架）。

    snaps 升序、字段 open/high/low/close/volume。返回
      {"bull":[名], "bear":[名], "score":int(正=偏多，负=偏空),
       "bullStrength"/"bearStrength":int, "bullPairs"/"bearPairs":[(名, 强度)],
       "text": "↑名 ↓名"}；样本不足返回空结构。
    """
    empty = {"bull": [], "bear": [], "score": 0, "bullStrength": 0, "bearStrength": 0,
             "bullPairs": [], "bearPairs": [], "text": ""}
    n = len(snaps or [])
    if n < 6:
        return empty
    try:
        o = [float(s.get("open") or 0) for s in snaps]
        c = [float(s.get("close") or 0) for s in snaps]
        hi = [float(s.get("high") or 0) for s in snaps]
        lo = [float(s.get("low") or 0) for s in snaps]
        vol = [float(s.get("volume") or 0) for s in snaps]
    except (TypeError, ValueError):
        return empty
    if not c[-1]:
        return empty

    def ib(i):
        """K 线实体（带符号）：正=阳，负=阴。"""
        return c[i] - o[i]

    def body(i):
        return abs(ib(i))

    recent = range(max(0, n - 10), n)
    mb = sum(body(i) for i in recent) / max(1, len(list(recent))) or c[-1] * 0.005
    win = c[-60:] if n >= 60 else c
    hi60, lo60 = max(win), min(win)
    pos = (c[-1] - lo60) / (hi60 - lo60) if hi60 > lo60 else 0.5
    av = vol[-20:] if len(vol) >= 20 else vol
    avg_vol = sum(av) / len(av) if av else 0.0

    bull, bear = [], []

    # ① 三阳不过阴撤退：连三阳仍未吃掉前一根阴线实体
    if n >= 4 and ib(-4) < 0 and all(ib(j) > 0 for j in (-3, -2, -1)):
        if max(c[-3:]) < o[-4] * 0.998:
            bear.append(("三阳不过阴", 3))

    # ② 三阴不过阳进场：连三阴仍未破前一根阳线实体下沿
    if n >= 4 and ib(-4) > 0 and all(ib(j) < 0 for j in (-3, -2, -1)):
        if min(c[-3:]) > o[-4] * 1.002:
            bull.append(("三阴不过阳", 3))

    # ③ 一阳吞三线：一根放量阳线实体吞没前三根实体
    if n >= 4 and ib(-1) > 0 and body(-1) >= mb * 1.5:
        top3 = max(max(o[j], c[j]) for j in (-4, -3, -2))
        bot3 = min(min(o[j], c[j]) for j in (-4, -3, -2))
        if o[-1] <= bot3 and c[-1] >= top3:
            if pos >= 0.55:
                bear.append(("一阳吞三线(高位诱多)", 2))
            else:
                bull.append(("一阳吞三线(低位反转)", 2))

    # ④ 两阳夹一阴（多方炮）：阳-阴(缩量)-阳且第三根创新高
    if n >= 3 and ib(-3) > 0 and ib(-2) < 0 and ib(-1) > 0:
        if c[-1] > c[-3] and vol[-2] <= vol[-3] and vol[-1] >= vol[-2]:
            bull.append(("两阳夹一阴(多方炮)", 4))

    # ⑤ 两阴夹一阳（空方炮）：阴-阳(缩量)-阴且第三根创新低
    if n >= 3 and ib(-3) < 0 and ib(-2) > 0 and ib(-1) < 0:
        if c[-1] < c[-3] and vol[-2] <= vol[-3] and vol[-1] >= vol[-2]:
            bear.append(("两阴夹一阳(空方炮)", 4))

    # ⑥ 一阳穿三线 / 出水芙蓉：放量阳线上穿 MA5/10/30
    if n >= 31:
        p = (_idiom_ma(c, 5, n - 2), _idiom_ma(c, 10, n - 2), _idiom_ma(c, 30, n - 2))
        q = (_idiom_ma(c, 5, n - 1), _idiom_ma(c, 10, n - 1), _idiom_ma(c, 30, n - 1))
        if None not in p + q and ib(-1) > 0:
            if (c[-2] < min(p) and c[-1] > max(q)
                    and avg_vol > 0 and vol[-1] >= avg_vol * 1.5):
                bull.append(("一阳穿三线(出水芙蓉)", 3))

    # ⑦ 连续下跌 T 线见：连跌≥4 天后长下影小实体（上影极短）
    if n >= 5 and all(c[j] < c[j - 1] for j in range(n - 4, n)):
        low_sh = min(o[-1], c[-1]) - lo[-1]
        up_sh = hi[-1] - max(o[-1], c[-1])
        if body(n - 1) <= mb * 0.8 and low_sh >= max(body(n - 1), c[-1] * 0.01) * 2 \
                and up_sh <= max(body(n - 1), c[-1] * 0.003):
            bull.append(("连续下跌T线见", 2))

    # ⑧ 前进红三兵：低位/盘整后三根连续小阳、逐根收高
    if n >= 22 and all(ib(j) > 0 and body(j) <= mb * 1.2 for j in (-3, -2, -1)):
        if c[-2] > c[-3] and c[-1] > c[-2] and pos <= 0.4:
            bull.append(("前进红三兵", 2))

    # ⑨ 平底镊子线：最近两根最低价几乎相同且落在近 9 日最低区
    if n >= 9 and abs(lo[-1] - lo[-2]) <= max(c[-1] * 0.005, 1e-9):
        if min(lo[-1], lo[-2]) <= min(lo[-9:-2]) * 1.002:
            bull.append(("平底镊子线", 2))

    # ⑩ 断头铡刀：大阴线一刀切断 MA5/10/20（均线取【前一根】位置，避免自证）
    if n >= 21 and ib(-1) < 0 and c[-2] and (c[-1] / c[-2] - 1) <= -0.03:
        m = (_idiom_ma(c, 5, n - 2), _idiom_ma(c, 10, n - 2), _idiom_ma(c, 20, n - 2))
        if None not in m and c[-2] > max(m) and c[-1] < min(m):
            bear.append(("断头铡刀", 4))

    # ⑪ 倒 V 型 / 倒锤线：上涨 8%+ 后的高位长上影
    if n >= 6 and body(n - 1) > 0 and c[-6]:
        if (hi[-1] - max(o[-1], c[-1])) >= body(n - 1) * 2 \
                and (c[-1] / c[-6] - 1) >= 0.08 and pos >= 0.7:
            bear.append(("倒V型/倒锤线", 2))

    # ⑫ 剧涨并排红：短期剧涨后两根同高并排阳（上攻乏力）
    if n >= 4 and c[-4] and (c[-1] / c[-4] - 1) >= 0.15 and ib(-2) > 0 and ib(-1) > 0:
        if abs(c[-1] - c[-2]) <= c[-1] * 0.005 and abs(o[-1] - o[-2]) <= c[-1] * 0.005:
            bear.append(("剧涨并排红", 2))

    # ⑬ 头肩顶：40 根窗口 左肩-头-右肩 + 跌破颈线
    if n >= 40:
        ls, hd, rs = max(c[-40:-25]), max(c[-25:-13]), max(c[-13:])
        if hd > ls and hd > rs and abs(ls - rs) <= max(ls, rs) * 0.04:
            if c[-1] < min(min(c[-40:-25]), min(c[-13:])):
                bear.append(("头肩顶", 3))

    # ⑭ 圆弧顶 / 圆底：30 根三段均线
    if n >= 30:
        a1, a2, a3 = sum(c[-30:-20]) / 10, sum(c[-20:-10]) / 10, sum(c[-10:]) / 10
        if a2 < a1 and a2 < a3:
            bull.append(("圆底/圆弧底", 2))
        elif a2 > a1 and a2 > a3:
            bear.append(("圆弧顶", 3))

    # ⑮ 底部直角三角形：三次探底位置相近 + 放量突破 30 日上边线
    if n >= 31:
        b1, b2, b3 = min(lo[-30:-20]), min(lo[-20:-10]), min(lo[-10:])
        if abs(b1 - b2) <= max(b1, b2) * 0.02 and abs(b2 - b3) <= max(b2, b3) * 0.02:
            if c[-1] > max(hi[-31:-1]) and avg_vol > 0 and vol[-1] >= avg_vol * 1.3:
                bull.append(("底部直角三角形", 2))

    # ⑯ 并入近端 12 条经典形态（早晨之星/三乌鸦/吞没…），强度 ≥3 才计入
    try:
        _bn, _bst, _rn, _rst = _near_pattern_tail(snaps[-6:])
    except Exception:  # noqa: BLE001
        _bn = _rn = None
        _bst = _rst = 0
    if _bn and _bst >= 3:
        bull.append((_bn, _bst))
    if _rn and _rst >= 3:
        bear.append((_rn, _rst))

    bs = sum(st for _, st in bull)
    rs = sum(st for _, st in bear)
    txt = " ".join(["↑" + nm for nm, _ in bull] + ["↓" + nm for nm, _ in bear])
    return {"bull": [nm for nm, _ in bull], "bear": [nm for nm, _ in bear],
            "score": bs - rs, "bullStrength": bs, "bearStrength": rs,
            "bullPairs": bull, "bearPairs": bear, "text": txt}


def _is_stabilize(snaps):
    """止跌企稳（晋控能源型）：前期连跌≥3 天后，最近 3 日 不创新低 且 低点逐日抬高。
    对应「连跌后 3 天不新低 + 最低位连续三天上浮」的企稳形态。"""
    try:
        closes = [float(s["close"]) for s in snaps]
        lows = [float(s["low"]) for s in snaps]
    except (TypeError, ValueError, KeyError):
        return False
    n = len(closes)
    if n < 20:
        return False
    # 基座(最近3日)之前存在 ≥3 连跌（结束于 len-4 .. len-12 之间）
    down3 = any(closes[j] < closes[j - 1] and closes[j - 1] < closes[j - 2]
                for j in range(n - 4, max(n - 12, 2), -1))
    rising = lows[-1] > lows[-2] > lows[-3]
    no_new = min(lows[-3:]) > min(lows[max(n - 13, 0):n - 3])
    return down3 and rising and no_new


def _strong_continuation(snaps, near_high=3.0, vr_min=1.5, rsi_lo=55.0, rsi_hi=70.0):
    """『强势延续』判据（2026-09-10 改进B）：多头排列 + 贴近新高 + 放量 + RSI6 中强区。

    背景：弱市/震荡链只走「均线粘合 + 三日不新低」超跌低吸（防守型），
    强势仍在上行的票（例：超声电子 RSI61/换手20%/量比2.1 放量走高）会被
    形态因子整体挡掉。本判据为其开一条旁路，与 _trend_proto.trend_follow_scan
    同源但更宽松（不要求 MA60、不要求突破大阳）。

    阈值全部来自 XML（n_strict 的 strong* 参数），双端可调。
    返回 (ok, detail)；detail 含 dd/vr/rsi 便于日志与新列标注。
    """
    try:
        cs = [float(s["close"]) for s in snaps if s.get("close") is not None]
        vs = [float(s.get("volume") or 0) for s in snaps]
        hs = [float(s.get("high") or 0) for s in snaps]
    except (TypeError, ValueError, KeyError):
        return False, {}
    n = len(cs)
    if n < 25:
        return False, {}
    ma5 = sum(cs[-5:]) / 5.0
    ma10 = sum(cs[-10:]) / 10.0
    ma20 = sum(cs[-20:]) / 20.0
    bull = ma5 > ma10 > ma20 and cs[-1] > ma5
    hi20 = max(hs[-20:]) if len(hs) >= 20 else max(cs[-20:])
    dd = (hi20 - cs[-1]) / hi20 * 100.0 if hi20 > 0 else 99.0
    v5 = sum(vs[-6:-1]) / 5.0 if len(vs) >= 6 else 0.0
    vr = (vs[-1] / v5) if v5 > 0 else 0.0
    r6 = _etf_rsi(cs, 6)
    rv = r6[-1] if r6 else None
    ok = bool(bull and dd <= near_high and vr >= vr_min
              and rv is not None and rsi_lo <= rv <= rsi_hi)
    return ok, {"dd": dd, "vr": vr, "rsi": rv}


def _trend_match_3way(snaps):
    """个股级三类趋势匹配（2026-09-08，需求：趋势图三类 上涨/中性/下跌 都匹配）。
    与 APK TrendClassGate（QuantTradingPipeline.kt）逐条同口径：
      - 取最近 ≤60 根日K（不足 30 根视为中性）；
      - 打分：多头/空头均线结构、MA20 五日斜率、近5日动量、近端强看涨/看跌形态
        （强度 3-5 直接加入）、止跌企稳(+2)、破位新低(+1)；
      - 判定：下跌≥3 且 > 上涨 → 下跌（买入直接拦截）；
              上涨≥3 且 > 下跌 → 上涨（可进入买入 node 由内部判断是否生成订单）；
              其余 → 中性（继续按原流程执行）。
    返回 dict：label/up/down/bull/bear/stable/detail。"""
    try:
        cs = [float(s["close"]) for s in snaps if s.get("close") is not None]
    except (TypeError, ValueError, KeyError):
        return {"label": "中性", "detail": "数据异常"}
    if len(cs) < 30:
        return {"label": "中性", "detail": "K线不足30根"}
    cs = cs[-60:]
    n = len(cs)

    def avg(xs):
        return sum(xs) / len(xs)

    ma5, ma10, ma20 = avg(cs[-5:]), avg(cs[-10:]), avg(cs[-20:])
    up = down = 0
    if ma5 > ma10 > ma20:
        up += 2
    elif ma5 > ma20 and cs[-1] > ma5:
        up += 1
    if ma5 < ma10 < ma20:
        down += 2
    elif ma5 < ma20 and cs[-1] < ma5:
        down += 1
    if n >= 25:
        ma20_5 = avg(cs[-25:-5])
        if ma20 > ma20_5 * 1.004 and cs[-1] > ma20:
            up += 1
        elif ma20 < ma20_5 * 0.996 and cs[-1] < ma20:
            down += 1
    upd = sum(1 for i in range(max(n - 5, 1), n) if cs[i] > cs[i - 1])
    if upd >= 4:
        up += 2
    elif upd == 3:
        up += 1
    elif upd <= 1:
        down += 2
    win = snaps[-60:]
    bull, bull_st, bear, bear_st = _near_pattern_tail(win[-6:])
    if bull_st >= 3:
        up += bull_st
    if bear_st >= 3:
        down += bear_st
    stable = _is_stabilize(win)
    if stable:
        up += 2
    elif n >= 20 and cs[-1] <= min(cs[-21:-1]):
        down += 1

    detail = "涨%+.1f空%+.1f" % (up, down)
    if bull:
        detail += " 看多[%s]" % bull
    if bear:
        detail += " 看空[%s]" % bear
    if stable:
        detail += " 企稳"
    # v11(2026-09-08): 企稳形态(连跌后3日不新低+低点抬高)不判"下跌"——
    # 刚止跌企稳的票是转折点而非下跌图形，避免 generate_orders 趋势门控误拦低吸机会
    if down >= 3 and down > up and not stable:
        label = "下跌"
    elif up >= 3 and up > down:
        label = "上涨"
    else:
        label = "中性"
    return {"label": label, "up": up, "down": down,
            "bull": bull, "bear": bear, "stable": stable, "detail": detail}


def _idiom_buy_veto(snaps):
    """口诀买前否决（2026-09-10，与 APK GenerateOrdersNode 同口径）。

    命中任一口诀 → 直接剔除不买（返回原因串）：
      · 连续大涨要离场：近3日累计 ≥12% 或含 ≥2 根大阳(≥6%)
      · 买横买坑不买竖：近5日累计 ≥15%（陡直拉升不追高）
      · 大幅冲高易回踩：当日振幅 ≥7% 且留长上影（上影 > 2×实体）
      · 缓跌放量立马撤：连续 2 日小阴 + 量比 >1.5（放量阴跌=出货）
    注：「急跌无量是洗盘」不作否决（反而可低吸），由 n_ancestral 加分体现。
    """
    try:
        if not snaps or len(snaps) < 20:
            return None

        def chg(i):
            if i < 1:
                return 0.0
            base = snaps[i - 1].get("close") or 0
            cur = snaps[i].get("close") or 0
            return (cur / base - 1) * 100 if base else 0.0

        n = len(snaps)
        today = snaps[-1]
        c = today.get("close") or 0
        o_ = today.get("open") or 0
        h_ = today.get("high") or 0
        l_ = today.get("low") or 0
        body = abs(c - o_)
        c1, c2, c3 = chg(n - 1), chg(n - 2), chg(n - 3)
        cum3 = ((1 + c1 / 100) * (1 + c2 / 100) * (1 + c3 / 100) - 1) * 100
        base5 = snaps[n - 6].get("close") or 0
        gain5 = (c / base5 - 1) * 100 if base5 > 0 else 0.0
        vols = [float(x.get("volume") or 0) for x in snaps[-20:]]
        avg_vol = sum(vols) / len(vols) if vols else 0.0
        vr = (float(today.get("volume") or 0) / avg_vol) if avg_vol > 0 else 1.0
        rng = (h_ / l_ - 1) * 100 if l_ > 0 else 0.0

        if cum3 >= 12.0 or sum(1 for x in (c1, c2, c3) if x >= 6.0) >= 2:
            return "连续大涨3日%.1f%%" % cum3
        if gain5 >= 15.0:
            return "不买竖(5日%.1f%%)" % gain5
        if rng >= 7.0 and (h_ - max(o_, c)) > 2 * body:
            return "冲高易回踩(振幅%.1f%%)" % rng
        if (-3.0 <= c1 <= -0.1) and (-3.0 <= c2 <= -0.1) and vr > 1.5:
            return "缓跌放量撤(量比%.2f)" % vr
        return None
    except Exception:  # noqa: BLE001
        return None


def _pos60_pct(snaps):
    """距60日高百分比（负 = 低于60日高点）。数据不足/异常返回 None。"""
    try:
        if not snaps or len(snaps) < 20:
            return None
        win = snaps[-60:]
        c = float(win[-1].get("close") or 0)
        hi = max(float(x.get("high") or x.get("close") or 0) for x in win)
        return (c / hi - 1) * 100 if (hi and c) else None
    except Exception:
        return None


def _excluded(name):
    """ST / *ST / 退市整理 排除（2026-09-19 用户需求：所有 ST 一律剔除）。

    返回原因文案（命中）或空串（未命中）。优先用 smalltools/name_filter.py
    （与 PC 其它脚本同口径），不可用时内联兜底。
    """
    try:
        from tools import name_filter as _nf 
        return _nf.excluded_reason(name)
    except Exception:  # noqa: BLE001
        n = str(name or "").strip().upper().replace(" ", "")
        if "ST" in n:
            return "ST/*ST 股剔除"
        if "PT" in n:
            return "PT 老三板剔除"
        if "退" in n:
            return "退市整理期剔除"
        return ""


@register("ssa_trend")
def _ssa_trend(ctx, node, inputs):
    """试验节点（2026-10-11）：对指定指数做 SSA 走势判断（默认 上证/科创50）。
    结果写入 ctx[node.id] = {code: (direction, last, slope_pct)}。未接任何 usecase，仅供试验。"""
    try:
        from tools import ssa as _ssa 
    except Exception as e:  # noqa: BLE001
        ctx.set(node.id, {"error": str(e)})
        return {"error": str(e)}
    cache = ctx.cache or {}
    codes = node.config.get("codes") or ["sh000001", "sh000688"]
    if isinstance(codes, str):
        codes = [c.strip() for c in codes.split(",") if c.strip()]
    lag = None
    try:
        if node.config.get("lag"):
            lag = int(node.config["lag"])
    except (TypeError, ValueError):
        lag = None
    out = {}
    for c in codes:
        snaps = (cache.get(c) or {}).get("snaps") or []
        out[c] = _ssa.index_trend(snaps, c, lag=lag)
    ctx.set(node.id, out)
    return out


@register("agent_score")
def _agent_score(ctx, node, inputs):
    """Agent 打分节点（题材维度 5 维 = 深度/专家/智能体 multi-agent）。

    与 APK AgentScoreNode 同构、双端同读 usecases/agent_score_*.xml（单一事实源）。
    mode(节点 config 或 env AGENT_ORDER_MODE)：
      - expert（默认）：6 维度专家 agent 打分，加权 total 0-10；
      - deep：同 6 维度但要求深度推理（更强证据链）；
      - agent：单次整体 LLM 打分 0-100 归一化（便宜，1 次调用/票）；
      - fused（2026-10-13，下单排序默认）：四层加权 0.1*quick + 0.6*expert + 0.2*deep + 0.1*agent，
        依据多臂回测（n=52）expert 最优 / deep 次之 / agent 无增益 / quick 为离线保底档。
    输入：候选 list[{code/secid, name}]（来自 inputs 或 ctx.candidates）；
    输出：带 total/breakdown 的排序列表（存 ctx.stage(node.id)）。
    """
    try:
        from ai.agent_score_layer import enrich_candidates as _enrich
        cfg = node.config or {}
        mode = cfg.get("mode") or os.environ.get("AGENT_ORDER_MODE", "expert")
        theme = (cfg.get("theme") or getattr(ctx, "theme", None)
                 or (inputs or {}).get("theme") or "当前热点题材")
        cands = (inputs if isinstance(inputs, list) else None) or getattr(ctx, "candidates", []) or []
        cands = [c for c in cands if isinstance(c, dict)]
        top_k = int(cfg.get("top_k") or 20)
        use_llm = cfg.get("use_llm") or os.environ.get("AGENT_SCORE_LLM", "auto")
        scored = _enrich(theme, cands, top_k=top_k, use_llm=use_llm,
                         asof=getattr(ctx, "asof", None), mode=mode)
        ctx.stage(node.id, scored)
        ctx.notes.append("[%s] 🤖 agent_score(mode=%s)：打分 %d 只"
                         % (node.id, mode, len(scored)))
        return scored
    except Exception as e:  # noqa: BLE001
        ctx.notes.append("[%s] agent_score 节点不可用：%s" % (node.id, e))
        return []


# 2026-10-25 日内形态判定（供 generate_orders 动态闸门使用，自包含不再另设节点）
#   实测依据：smalltools/intraday_pull_backtest.py + smalltools/gate_isolation_intraday.py
#     · 低点被拉高 PULL_BACK（rp>=0.6）：当日从低点→收盘均 +6.37%（深跌 pos60<=-35 时 +11.26%），
#       但**次日涨率仅 48.0%** → 只适合当日 T+0 做T，次日不该追；
#     · 一路拉低 SELL_OFF（rp<=0.33 且当日跌>3%）：当日几乎无反弹（T0 +0.51%），
#       但**次日涨率 52.9%（深跌 53.1%）** → 次日博反弹最有效，
#       而「趋势=下跌」硬拦截恰恰把这类全拦死（被拦组 fwd5 +3.60%/胜率 57.2%，全场最高）。
def _intraday_exempt(snaps, deep_pos60=-35.0):
    """日内形态 + 深跌豁免判定，返回 {shape,rp,chg,pos60,pass}；数据不足返回 None。"""
    try:
        if not snaps or len(snaps) < 8:
            return None
        cur, prev = snaps[-1], snaps[-2]
        lo = float(cur.get("low") or 0)
        hi = float(cur.get("high") or 0)
        cl = float(cur.get("close") or 0)
        pc = float(prev.get("close") or 0)
        if lo <= 0 or cl <= 0 or hi <= lo or pc <= 0:
            return None
        rp = (cl - lo) / (hi - lo)
        chg = (cl / pc - 1) * 100
        pos60 = _pos60_pct(snaps)
        if (lo / pc - 1) <= -0.02 and rp >= 0.60:
            shape = "PULL_BACK"
        elif chg <= -5:
            shape = "CRASH"          # 单日暴跌恐慌抛售（`_bear_sector_bt`：20日 +9.97%/胜67.7% 反弹最猛）
        elif rp <= 0.33 and chg <= -3:
            shape = "SELL_OFF"
        else:
            shape = "NEUTRAL"
        # 2026-11-03 数据驱动：急跌(CRASH)反弹最猛，无条件豁免；SELL_OFF 深跌次之（仍要够深）
        ok = (shape == "CRASH" or (shape == "SELL_OFF" and pos60 is not None and pos60 <= deep_pos60))
        return {"shape": shape, "rp": round(rp, 2), "chg": round(chg, 2),
                "pos60": None if pos60 is None else round(pos60, 1), "pass": ok}
    except Exception:      # noqa: BLE001
        return None


def _hold_aware_trim(ctx, node_id, orders, max_hold, buffer, margin, min_hold_days=5):
    """TopK + buffer 滞回：把选股结果落成订单时，别让持仓每天被"排名波动"挤进挤出。

    思路沿用 Qlib `TopkDropoutStrategy`（TopK + 掉出榜单才换）与公募/指数增强常见的
    「缓冲区」做法，落到本项目场景：
      1. **持仓优先**：已在持仓里的票，只要还排在候选前 `buffer` 名内（默认 max_hold*2）
         → 直接保留，不参与"新票抢位"；
      2. **满仓换仓要有显著优势**：新票得分必须 > 持仓最弱 + `swapMargin`（默认 15 分）
         才替换，避免"今天 88 分换掉昨天 86 分"的无意义换手；
      3. **掉出 buffer 的持仓**只打 `sell_hint` 提示（不自动卖） —— 实盘卖出仍由
         止损 / 做T / 卖出计划决定，避免两套逻辑打架；
      4. 持仓若带 `buy_date`，且持有不足 `min_hold_days` 交易日 → 不允许被换出。

    返回：长度 ≤ max_hold 的新 orders（原 dict 上会加 hold / swap_in 标记，供推送展示）。
    """
    def _bare(c):
        c = str(c or "")
        return c[2:] if len(c) > 6 else c

    holds = {}
    for h in (getattr(ctx, "real_holdings", None) or []):
        if isinstance(h, dict):
            b = _bare(h.get("code") or h.get("secid"))
            if b:
                holds[b] = h
    if not holds:
        return orders[:max_hold]

    ranked = list(enumerate(orders))
    held = [(i, o) for i, o in ranked if _bare(o.get("secid")) in holds]
    fresh = [(i, o) for i, o in ranked if _bare(o.get("secid")) not in holds]

    # ① buffer 内的持仓先占位
    keep = [o for i, o in held if i < buffer]
    for o in keep:
        o["hold"] = True
    if len(keep) > max_hold:
        keep.sort(key=lambda x: -(x.get("score") or 0))
        keep = keep[:max_hold]

    # ② 空位给新票（按原候选顺序 = 分数序）
    free = max_hold - len(keep)
    rest = []
    for _i, o in fresh:
        if free > 0:
            keep.append(o)
            free -= 1
        else:
            rest.append(o)

    # ③ 满仓时才谈换仓，且新票必须"显著"更强
    def _locked(o):
        """持仓且买入不足 min_hold_days → 锁定不可换出。"""
        if not o.get("hold"):
            return False
        h = holds.get(_bare(o.get("secid"))) or {}
        d = str(h.get("buy_date") or h.get("open_date") or h.get("date") or "")[:10]
        if len(d) != 10:
            return False
        try:
            import datetime as _dt
            days = (_dt.date.today() - _dt.datetime.strptime(d, "%Y-%m-%d").date()).days
            return days < min_hold_days * 1.5      # 自然日≈交易日*1.5
        except (ValueError, TypeError):
            return False

    swaps = []
    for o in rest:
        pool = [x for x in keep if not _locked(x)]
        if not pool:
            break
        weakest = min(pool, key=lambda x: (x.get("score") or 0))
        if (o.get("score") or 0) > (weakest.get("score") or 0) + margin:
            keep.remove(weakest)
            o["swap_in"] = _bare(weakest.get("secid"))
            keep.append(o)
            swaps.append((_bare(o.get("secid")), _bare(weakest.get("secid"))))

    out = sorted(keep, key=lambda x: -(x.get("score") or 0))[:max_hold]

    # ④ 提示（不自动卖）
    dropped = [_bare(o.get("secid")) for i, o in held if i >= buffer]
    hints = [_bare(o.get("secid")) for i, o in held if o not in out]
    ctx.notes.append(
        "[%s] 🔁 持仓滞回：持仓 %d 只 → 保留 %d、换入 %d（buffer=%d, margin=%.0f）；"
        "掉出buffer=%s；未入选=%s"
        % (node_id, len(holds), len([o for o in out if o.get("hold")]), len(swaps),
           buffer, margin, ",".join(dropped) or "无", ",".join(hints) or "无"))
    for code, out_code in swaps:
        ctx.notes.append("[%s] ↪️ 换仓 %s ← %s（新票超出 %.0f 分）"
                         % (node_id, code, out_code, margin))
    return out


def _value_keep(ctx, cid):
    """长线价值票判定（2026-11-29）：当前 usecase 是 long 周期，且该票过了
    「高息×周期×分红融资比>1」价值闸（ctx.stage("long_value_gate")）。

    用于两处豁免：
      ① E 相 generate_orders 的「趋势=下跌」短线入场闸；
      ② C 相 phase_score 的六项严选硬淘汰（见 `_phase_core._relax_value_keep`）。

    开关：PHASE_RELAX_VALUE=0 关闭（恢复原口径）。
    """
    if str(os.environ.get("PHASE_RELAX_VALUE", "1")).lower() in ("0", "false", "off", "no"):
        return False
    ucfg = getattr(ctx, "usecase_cfg", None) or {}
    if str(ucfg.get("period") or "").lower() != "long":
        return False
    gate = ctx.get("long_value_gate") or ctx.get("n_long_value_gate") or []
    bare = str(cid or "")[-6:]
    for it in gate:
        code = None
        if isinstance(it, (list, tuple)) and it:
            code = str(it[0])
        elif isinstance(it, dict):
            code = str(it.get("code") or "")
        elif isinstance(it, str):
            code = it
        if code and code[-6:] == bare:
            return True
    return False


def _enrich_with_deadline(fn, budget, *args, **kwargs):
    """2026-11-30：给 Agent 打分区加 wall-clock 预算，防止拖死 n_orders。

    根因：`_call_llm` 单次 timeout=40s，但 `enrich_candidates` 对 top_k 只票 × 多维
    串行调用，最坏 5×5×40≈1000s；期间 n_orders 不返回 → 整轮 publish 卡死 →
    orders.json 不更新 → QMT 无单可下（表现为「有委托记录、无成交」）。
    超预算直接放弃本轮 Agent 分，退回纯 DAG 分排序，订单照常生成。
    预算用 AGENT_ORDER_BUDGET_SEC 覆盖（默认 90s）。
    """
    import threading

    box = {}

    def _run():
        try:
            box["r"] = fn(*args, **kwargs)
        except Exception as e:  # noqa: BLE001
            box["e"] = e

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    t.join(max(1.0, float(budget)))
    if t.is_alive():
        print("[agent_score] 超预算 %.0fs，放弃本轮 Agent 分（退回 DAG 分）" % float(budget), flush=True)
        return None
    if box.get("e") is not None:
        raise box["e"]
    return box.get("r")


@register("generate_orders")
def _generate_orders(ctx, node, inputs):
    """买入订单生成：scored → orders。

    2026-09-08 看空形态否决（与 APK GenerateOrdersNode 同口径，exe/APK 双端一致）：
    形态匹配只做标注；近端(最近≤6根K)命中强看跌形态(看跌吞没/乌云盖顶/三乌鸦/黄昏之星)
    的候选剔除不买——看空还买入属于 Bug。

    2026-09-08 个股级三类趋势匹配门控（需求①，超短/短线/中线/长线统一应用）：
    每只待买候选用自己的近端K线匹配 上涨/中性/下跌 三类趋势——
      匹配到「下跌」→ 直接拦截（不进入买入决策，不生成订单）；
      匹配到「上涨」→ 放行进入买入 node，由买入内部再判断是否生成订单；
      匹配到「中性」→ 继续按原流程执行（含下方看空形态否决等全部原检查）。

    2026-09-17 回测修订（用户质疑「机构增持被拦截是不是不对」）：机构保送输入
    （sourceNode=inst_buy_recent 的 dict）命中票**跳过三重拦截**直接生成订单——
    回测 6398 事件显示放开组 fwd10 胜率57%/均+2.2% 全面优于放行组，机构在下跌
    中接货后反弹概率更高（详见循环内 inst_buy 分支注释）。"""
    # 2026-11-30：四臂并行（eval_mid_arms）需要复用本次真实 config，这里留痕。
    try:
        ctx.last_orders_cfg = dict(node.config or {})
    except Exception:  # noqa: BLE001
        pass
    scored = ctx.get(node.config.get("sourceNode") or "n_ai") or []
    inst_buy = isinstance(scored, dict)
    direct_reason = {}
    if inst_buy:
        # 2026-09-17 用户需求：inst_buy_recent（月内机构买入）命中票保送——dict 输出取 scored。
        # 回测修订（同日二批）：688 只池 6398 个机构增持披露事件（2022-01~2026-06）显示
        # 被三重拦截（趋势下跌/看空形态/口诀）的机构增持票若放开：fwd10 胜率 57%/均 +2.2%、
        # fwd20 胜率 54%/均 +3.2%，全面优于放行组（55%/+1.8%、48%/+2.4%）——机构在下跌中
        # 接货后反弹概率更高。故保送票跳过三重拦截直接生成订单（maxHoldings 上限仍生效）。
        # 2026-09-18 扩展：直达字段名可配（default instBuyHits）——资金流 DAG 的
        # fund_flow_level(level=4) 输出 ffDirectHits，同样直达订单（同一机制两套来源）。
        # 2026-09-19：directField 支持逗号分隔多来源（如 "instBuyHits,superDirectHits"）——
        # level=0 超级权限（super_holder_gate）与机构保送/资金流直达可并存，先到先用。
        direct_field = node.config.get("directField") or "instBuyHits"
        for _f in str(direct_field).split(","):
            for h in (scored.get(_f.strip()) or []):
                if not isinstance(h, dict):
                    continue
                cc = str(h.get("secid") or h.get("code") or "")
                if cc and cc not in direct_reason:
                    direct_reason[cc] = str(h.get("reason") or "机构增持保送")
        scored = scored.get("scored") or []
    # 2026-11-04 防御：四相链里上游若把 **stage 快照 dict**（key = n_prior / phase_feats /
    # phase_hard / direction_labels / n_rot_pen / finance_scores）传到本节点，
    # `_as_score_pairs` 会把 key 当成票代码 → 生成 secid="n_prior" 的**假订单**
    # （`UseCaseRunner.run()["orders"]` 实测就是这 6 个名字，害得回测/推送都能看到幽灵票）。
    # 这里统一只保留合法股票代码，非代码一律丢弃并留痕。
    scored, _dropped = _only_stock_codes(scored)
    if _dropped[0]:
        ctx.notes.append("[%s] ⚠ 丢弃 %d 条非代码候选（上游疑似传了 stage 快照）：%s"
                         % (node.id, _dropped[0], "、".join(_dropped[1][:4])))
    # 2026-11-08 板块位置闸（★2026-11-08 用户改口径：不做硬剔）
    #   实证（docs/量化统计与算法手册.md §56.3）：板块指数处 120 日区间上半部的板块
    #   fwd20 −3.74 ~ −9.74%、亏损率 70~87%；只有 pos120≤0.20 且资金强的一格为正。
    #   但用户 2026-11-08 明确：**不要做硬剔** —— 硬剔会把整轮候选砍掉一半，而历史上
    #   硬闸（d5_gate / 趋势拦截）多次误杀好票。
    #   ★2026-11-08 用户定稿：**「在个股排序上乘一个窄幅系数，本身不是有效手段」**
    #     → 选股链**继续 report**（不切 coef），口径改成「pos120 独立因子加减分」：
    #       低位 ≤0.20 +8 / 中位 ≤0.50 −4 / 高位 >0.50 −12（env BOARD_POS_BONUS 可调）。
    #       真正要用板块位置，正解是板块层的轮次闸门（`_phase_core.gate_of`）或本加分项，
    #       股池（APK 备选池/因子）开关打开时直接筛掉高位。
    #   env BOARD_POS_GATE=report(默认,只记录命中量) / bonus(加减分不删票) / coef(乘系数,旧口径) /
    #       veto(硬剔,仅对照) / off；BOARD_POS_STRICT=0 只影响 veto 口径（默认严格）。
    _bpg_mode = os.environ.get("BOARD_POS_GATE", "report").strip().lower()
    if _bpg_mode in ("veto", "report", "coef", "bonus"):
        try:
            from bt import board_pos_gate as _BPG 
            _bpg_kept, _bpg_note = _BPG.apply(scored, mode=_bpg_mode)
            if _bpg_note:
                ctx.notes.append("[%s] 🧭 板块位置闸(%s)：%s"
                                 % (node.id, _bpg_mode, _bpg_note))
            if _bpg_mode in ("veto", "coef", "bonus"):
                scored = _bpg_kept
        except Exception as _e:  # noqa: BLE001
            ctx.notes.append("[%s] 板块位置闸不可用（跳过）：%s" % (node.id, _e))
    # 2026-11-04：四相链的 maxHoldings 允许由 **usecase 的 <config>** 覆盖。
    # 根因：`phase_e_exec_pipeline.xml` 是五层共用文件，n_orders 的 maxHoldings=6
    # 被三周期共用 → 改 usecase 的 maxHoldings 完全没反应（用户调 topK 不生效的原因）。
    # 只在 usecase config 带 `stake`（=四相链专有键）时覆盖，三态/ETF/抄底等链行为不变。
    _ucfg_mh = getattr(ctx, "usecase_cfg", None) or {}
    _mh = node.config.get("maxHoldings", 5)
    if str(_ucfg_mh.get("stake", "") or "") != "":
        _mh_uc = _ucfg_mh.get("maxHoldings")
        if _mh_uc not in (None, ""):
            _mh = _mh_uc
        # 回测专用：`phase_chain_bt.py` 要按 k=1,2,3,5 评估「每轮买几只」，
        # 若跟着线上 maxHoldings=1 走就只剩 1 只、top2/3/5 全 = top1，结论作废。
        # 回测进程启动前置 PHASE_BT_MAXHOLD=6 即可保留完整排序。
        _bt_mh = os.environ.get("PHASE_BT_MAXHOLD")
        if _bt_mh:
            _mh = _bt_mh
    max_hold = int(_mh)
    # 2026-10-28：TopK + buffer 滞回（Qlib TopkDropoutStrategy 思路）落到「选股→落单」。
    # 问题：原来按当日分数排序硬截 max_hold，已持仓的好票只要今天排名略降就被"挤出"，
    #       明天又买回来 —— 无谓换手，实盘等于天天交手续费。
    # 做法：① 已持仓票只要仍在候选前 holdBuffer 名内就保留（不进新票）；
    #       ② 满仓时新票得分必须比持仓最弱高出 swapMargin 分才替换；
    #       ③ 掉出 buffer 的持仓只打 sell_hint 提示，不自动卖（卖出仍由止损/做T管）。
    hold_aware = _bool_cfg(node.config.get("holdAware"), True)
    hold_buffer = int(node.config.get("holdBuffer", 0)) or max(max_hold * 2, 8)
    swap_margin = float(node.config.get("swapMargin", 15.0))
    min_hold_days = int(node.config.get("minHoldDays", 5))
    # 开了滞回就要多扫一些候选，否则被截掉的"新票"没机会跟持仓比
    loop_cap = max(max_hold * 3, 12) if hold_aware else max_hold
    # 2026-09-19 实验驱动（详见 bypass_lab.py）：
    #   · maxPos60：距60日高上限（默认 -5，即要求距60日高 ≤ -5%）→ 拦掉追高票；
    #   · bypass：可跳过指定拦截（trend / pattern / idiom，逗号分隔），用于按周期/行情
    #     给不同「权限级别」。实验显示当日急拉>5% 组 T+5 胜率 93%/均 +8.37%，
    #     而口诀否决会误杀这批票 → 短线/超短可配 bypass=idiom。
    bypass = set(x.strip().lower() for x in
                 str(node.config.get("bypass") or "").split(",") if x.strip())
    _mp = node.config.get("maxPos60")
    max_pos60 = float(_mp) if _mp not in (None, "", "none") else None
    cache = ctx.cache or {}
    # 2026-09-19 环境层自适应：用大盘（上证）MFI/CMF/A-D 背离 + 季节，对**闸门松紧**做
    # 加减（顶背离/诱多收紧、底背离放宽、熊市收紧），**不改任何选股规则本身**——
    # 历史高胜率的选股链路保持原样。envAdaptive=false 可关闭。
    if str(node.config.get("envAdaptive", "true")).lower() != "false":
        try:
            from market import market_env as _market_env 
            bench = (cache.get("sh000001") or cache.get("sh000300") or {}).get("snaps") or []
            _env = _market_env.env_of(bench)
            _mp0, _bp0 = max_pos60, set(bypass)
            max_pos60, bypass = _market_env.gate_adjust(_env, max_pos60, bypass)
            if (_mp0, _bp0) != (max_pos60, bypass):
                ctx.notes.append(
                    "[%s] 🌐 环境层：%s / A-D%s / %s（MFI=%s CMF=%s）→ 闸门 pos60 %s→%s，bypass %s→%s"
                    % (node.id, _env.get("regime"), _env.get("divergence"),
                       _env.get("season"), _env.get("mfi"), _env.get("cmf"),
                       _mp0, max_pos60, sorted(_bp0), sorted(bypass)))
        except Exception as e:  # noqa: BLE001
            ctx.notes.append("[%s] 环境层不可用（按原配置执行）：%s" % (node.id, e))
    # 2026-11-03 熊市超跌反弹（数据驱动，`_bear_sector_bt` 统计）：
    #   大盘跌透/科创50空头时，下跌票的 β 反弹「形态」差异极大（20日收盘口径）：
    #     急跌(单日<=-5%) +9.97%/胜67.7% > 缓跌 +7.31% > SELL_OFF深跌 +5.93% > 一路拉低(阴跌连跌) +3.50%/胜56%
    #   → 不是「下跌一律放行」，而是「急跌/深跌才豁免 trend 拦截，阴跌连跌仍拦」。
    #   故此处只算 _bear_mode 标记，真正豁免在下方 trend 拦截处按形态（_intraday_exempt）判。
    _bear_mode = False
    if str(os.environ.get("PHASE_BEAR_REBOUND", "1")).strip().lower() not in (
            "0", "off", "false", "no"):
        try:
            from market import market_env as _ME_BEAR 
            _bear_bench = (cache.get("sh000001") or {}).get("snaps") or []
            _bear_kc = (cache.get("sh000688") or {}).get("snaps") or []
            _bear_lbl = _ME_BEAR.state3(_bear_bench).get("label") if _bear_bench else ""
            _bear_kc_lbl = _ME_BEAR.trend3(_bear_kc).get("label") if _bear_kc else ""
            _bear_mode = (_bear_lbl == "跌透" or _bear_kc_lbl == "下")
            if _bear_mode:
                ctx.notes.append("[%s] 🐻 超跌反弹模式（跌透=%s/科创=%s）：按形态豁免——急跌/深跌放行、阴跌仍拦"
                                 % (node.id, _bear_lbl, _bear_kc_lbl))
        except Exception:  # noqa: BLE001
            pass
    # 2026-10-11 大盘 regime 闸门 + 高PE降权（REGIME_GATE=off/report/coef/on）
    #   弱市(BEAR/近5日急跌)只留「超跌反弹」型候选；高PE弱市降权、CRASH直接拦截。
    #   report=只记录不改动（小范围验证），on=硬拦截，coef=只乘系数不删票。
    #   2026-10-31 用户需求：regime **系数**接入选股闸门 → 默认改 coef（软，不动候选集合、
    #   只改排序）；硬拦截(on)在历史验证里会丢好票，保留为可选。
    #   REGIME_PE_HIGH(默认60) / REGIME_OVERSOULD(默认8连跌) / REGIME_CRASH_DROP(默认5)。
    _rg = os.environ.get("REGIME_GATE", "coef").lower()
    if _rg in ("coef", "on", "report"):
        try:
            from screen import regime_gate as _regime_gate 
            _rg_pe = float(os.environ.get("REGIME_PE_HIGH", "60") or 60)
            _rg_ov = int(os.environ.get("REGIME_OVERSOULD", "8") or 8)
            _rg_cd = float(os.environ.get("REGIME_CRASH_DROP", "5") or 5)
            if _rg in ("coef", "report"):
                # 系数版：不删票，只按三态（跌透/中线/强势）+ PE 缩放 ratio
                _scored2, _rg_report = _regime_gate.apply_regime_coef(
                    scored, cache, mode=_rg, pe_high=_rg_pe,
                    oversold_min=_rg_ov, crash_drop=_rg_cd)
                if _rg_report:
                    ctx.notes.append("[%s] 🔒 regime系数(%s)：%s"
                                     % (node.id, _rg, "；".join(_rg_report[:40])))
                if _rg == "coef":
                    scored = _scored2
            else:
                # 硬拦截版（历史验证会丢好票，仅作对照）
                _scored2, _rg_report = _regime_gate.apply_regime_gate(
                    scored, cache, mode="on", pe_high=_rg_pe,
                    oversold_min=_rg_ov, crash_drop=_rg_cd)
                if _rg_report:
                    ctx.notes.append("[%s] 🔒 regime闸门(on)：%s"
                                     % (node.id, "；".join(_rg_report[:60])))
                scored = _scored2
        except Exception as e:  # noqa: BLE001
            ctx.notes.append("[%s] regime闸门不可用（按原配置执行）：%s" % (node.id, e))
    # 2026-11-07 选股质量闸门（样本外正向规则落地，用户授权「有正向立即落盘」）。
    #   low_pe: train alpha +2.60% / valid +2.87%、合格率 65.5%（docs §51.2）。
    #   只乘系数改排序、不删票；PE 缺失不罚。开关在 data/pick_quality_gate.json，
    #   env QUALITY_GATE=off/report/coef 可覆盖。当前只挂 PC 主算钩子（§3.2：PC 主算优先）；
    #   APK 本地兜底尚未镜像该系数闸门（历史遗留，非「APK 不该算」）。
    try:
        from screen import quality_gate as _qg 
        _scored_q, _q_report = _qg.apply_quality_coef(scored, cache)
        if _q_report:
            ctx.notes.append("[%s] 🧪 %s"
                             % (node.id, "；".join(_q_report[:20])))
        scored = _scored_q
    except Exception as e:  # noqa: BLE001
        ctx.notes.append("[%s] 质量闸门不可用（按原配置执行）：%s" % (node.id, e))
    # 2026-09-28 用户需求：「选股也要看大盘和周期规律 / 历史时间点规律」。
    # 日历季节律闸门（实证来自 smalltools/util/calendar_season.py --backtest，全池 689 只 / 2008-2026）：
    #   ① 节前历史偏弱（均值<-0.5%）→ pos_scale<1，压低单轮买入只数；
    #   ② 国庆「黄金坑」成立（节前跌深的票节后 edge +0.78pp，四节唯一为正）→ 深跌票加分重排。
    # calendarGate=false 可关闭；APK(Kotlin) 无本模块 → 静默跳过，不影响双端一致。
    if str(node.config.get("calendarGate", "true")).lower() != "false":
        try:
            from util import calendar_season as _cs 

            def _chg_n(snaps, n):
                """近 n 个交易日累计涨跌%（数据不足返回 None）。"""
                if len(snaps) < n + 1:
                    return None
                c0 = (snaps[-1 - n] or {}).get("close")
                c1 = (snaps[-1] or {}).get("close")
                if not c0 or not c1:
                    return None
                return (c1 / c0 - 1) * 100

            _cg = _cs.gate() or {}
            _ps = float(_cg.get("pos_scale") or 1.0)
            if _ps < 1.0 and _cg.get("phase") == "pre":
                _mh0 = max_hold
                max_hold = max(1, int(round(max_hold * _ps)))
                ctx.notes.append(
                    "[%s] 📅 日历闸门：%s节前（历史偏弱）→ 单轮上限 %d→%d"
                    % (node.id, _cg.get("festival"), _mh0, max_hold))
            # ② 黄金坑加分：仅当该节日实证 edge 为正（如国庆 +0.78pp）
            _emp = _cs.load_empirical() or {}
            _pit = (((_emp.get("festivals") or {}).get(_cg.get("festival") or "")) or {}).get("pit") or {}
            _edge = _pit.get("edge")
            if _cg.get("phase") == "pre" and _edge is not None and float(_edge) > 0.3:
                _bonus = float(node.config.get("calendarDipBonus", 5) or 5)
                _dip_th = float(_pit.get("dip_th") or -5.0)

                def _cal_key(item):
                    _cid, _sc = item
                    _d = _chg_n((cache.get(_cid) or {}).get("snaps") or [], 5)
                    return (_sc + _bonus) if (_d is not None and _d <= _dip_th) else _sc

                _before = [c for c, _ in scored[:max_hold]]
                scored = sorted(scored, key=_cal_key, reverse=True)
                _after = [c for c, _ in scored[:max_hold]]
                if _before != _after:
                    ctx.notes.append(
                        "[%s] 🕳 日历黄金坑（%s，edge +%.2fpp）：节前5日跌超%.0f%%的票 +%.0f 分重排"
                        % (node.id, _cg.get("festival"), float(_edge), _dip_th, _bonus))
        except Exception as e:  # noqa: BLE001
            ctx.notes.append("[%s] 日历闸门不可用（按原配置执行）：%s" % (node.id, e))

    # 2026-10-28 集合竞价 gap 调分（实证见 docs/量化统计与算法手册.md §14）：
    #   全池全历史 334,303 采样、基准=开盘价买入：gap<=-5 → T+5 +4.57%/胜率50.6%（-1~0 档仅 +0.45%）；
    #   gap>=+5 → T+1 -0.84%、+3~+5 胜率 46.8% → 追高开在统计上亏钱。
    #   ⚠ 重要限制：该统计的 gap 是「**买入日**开盘 gap」。DAG 在 EOD 跑、次日开盘买时，
    #     扫描日的 gap ≠ 买入日的 gap（用它会变相引入未来函数）；只有「**当日盘中即买**」
    #     （盘中轮次 10 分钟一轮）时两者才是同一个 gap。
    #   → 故 XML 默认 auctionGap=report（只标注不改分）；确认改走盘中即买口径后再切 on。
    #     次日开盘买的场景应由执行层在 09:25 后用 `auction.gap_decision()` 判定，不在 DAG 里做。
    _ag = str(node.config.get("auctionGap", "report")).lower()
    if _ag in ("on", "report"):
        try:
            _gb = float(node.config.get("gapDeepBonus", 6) or 6)      # 深低开加分
            _gp = float(node.config.get("gapHighPenalty", 8) or 8)    # 高开减分
            _hits = []

            def _gap_pct(cid):
                """扫描日（asof）当日 gap%；不足 2 根返回 None。"""
                sn = (cache.get(cid) or {}).get("snaps") or []
                if len(sn) < 2:
                    return None
                pc = (sn[-2] or {}).get("close") or 0
                op = (sn[-1] or {}).get("open") or 0
                if pc <= 0 or op <= 0:
                    return None
                return (op / pc - 1) * 100

            def _gap_delta(g):
                if g is None:
                    return 0.0
                if g <= -5:
                    return _gb
                if g <= -3:
                    return _gb * 0.5
                if g >= 5:
                    return -_gp
                if g >= 3:
                    return -_gp * 0.5
                return 0.0

            def _gap_key(item):
                cid, sc = item
                d = _gap_delta(_gap_pct(cid))
                if d:
                    _hits.append((cid, _gap_pct(cid), d))
                return sc + d

            _before = [c for c, _ in scored[:max_hold]]
            if _ag == "on":
                scored = sorted(scored, key=_gap_key, reverse=True)
            else:
                for _it in scored:      # report 档：只统计"本可调整"的票
                    _gap_key(_it)
            if _hits:
                _after = [c for c, _ in scored[:max_hold]]
                ctx.notes.append(
                    "[%s] 🎬 竞价gap(%s)：%s%s"
                    % (node.id, _ag,
                       "，".join("%s %+.1f%%→%+.0f分" % (_pf_code6(c), g, d)
                                 for c, g, d in _hits[:12]),
                       ("；前%d名 %s→%s" % (max_hold, _before, _after)) if _ag == "on"
                       and _before != _after else ""))
        except Exception as e:  # noqa: BLE001
            ctx.notes.append("[%s] 竞价gap闸不可用（按原配置执行）：%s" % (node.id, e))

    # 2026-09-28 涨停/跌停密度「变盘信号」主动参与选股（与日历闸门同位置）：
    #   数据来自 smalltools/stats/limit_stats.py --sweep 分档回测（4555 交易日）：
    #     panic(跌停密集)   → 未来大盘反弹概率高（fwd5中位最高+1.70%）→ 超跌票加分、放松；
    #     euphoria(涨停密集)→ 回测显示动量延续（fwd5中位仍为正、极端档+2.47%）→ 不逆向减仓，中性。
    #   故为**非对称主动**：只在恐慌侧参与，过热侧仅标注不干预（证伪「过热减仓」）。
    #   只调分数/标注，不改任何既有选股规则；limitStats=false 可关闭。
    _ls = ctx.limit_stats or ctx.market.get("limit_stats")
    _ls_on = bool(_ls) and str(node.config.get("limitStats", "true")).lower() != "false"
    _ls_bias = (_ls or {}).get("bias")
    if _ls_on and _ls_bias == "buy_dip":
        ctx.notes.append(
            "[%s] 🔻 变盘信号（跌停恐慌 %s只/%.1f%%）：偏向超跌反弹，放松"
            % (node.id, _ls.get("dn"), _ls.get("dn_pct")))
    elif _ls_on and _ls_bias == "euphoria":
        ctx.notes.append(
            "[%s] 🔺 变盘信号（涨停亢奋 %s只/%.1f%%）：动量延续，保持中性不逆向减仓"
            % (node.id, _ls.get("up"), _ls.get("up_pct")))

    # ═══════════════════════════════════════════════════════════════════════════
    # 2026-10-13 Agent 打分排序（用户：PC 端最重要，真实下单前按 Agent 分重排）
    # 两端统一接口：PC=_agent_score_layer.score_batch / APK=AgentScoreLayer.scoreBatch。
    # PC 题材维度 5 维打分(enrich_candidates) 即「深度/专家 multi-agent」本体；
    # 把 DAG 复合分(sc) 与 Agent 分(total) 在批次内归一化后按 AGENT_ORDER_BLEND 合并重排，
    # 再进入下方闸门/订单循环（max_hold 截断自然取 Agent 高分票）。
    # 闸门：AGENT_ORDER_SCORE=on(默认,重排)/report(仅标注不改)/off(关闭)；
    #       LLM 不可用/超时 → 优雅跳过（退回纯 DAG 分）。enrich_candidates 自带 3 日缓存，重复跑不重复烧 key。
    # 2026-10-13 默认档改为 fused（四层加权：quick 0.1 / expert 0.6 / deep 0.2 / agent 0.1）。
    #   依据 agent_score_backtest.py 多臂回测（n=52/臂）：expert 胜率 65.4%(+5.8pp) 最优、
    #   deep 63.5%(+3.9pp) 但 5 日未保本率升到 100%、agent 57.7%(−1.9pp) 实测无增益 →
    #   故 expert 主导、deep 次之、agent 仅最低权重作补充参考；quick 为离线档（本地 DAG，
    #   不烧 token、无网可出分）占 0.1 保底。可用 AGENT_ORDER_MODE 覆盖。
    # ═══════════════════════════════════════════════════════════════════════════
    # 2026-10-25：XML 可用 agentScore=off 关闭本链的 Agent 打分排序（短线抄底链不需要，
    # 且 LLM 不可用时每票重试会把一次选股拖到 20+ 分钟）。优先级：XML > 环境变量。
    _aos = str((node.config or {}).get("agentScore")
               or os.environ.get("AGENT_ORDER_SCORE", "on")).lower()
    # 2026-10-25（用户问「是否有必要加 AI 精选 Pipeline / 是否候选太多才调用」）：
    # 不新增 AI 精选 pipeline —— Agent 打分是「下单前排序层」，本来就该在这里直调；
    # 候选少时排序无意义且白烧 token，故加门槛 AGENT_ORDER_MIN_CANDIDATES（默认 0=不设门槛，
    # 建议线上设 12：候选 ≥12 只才调用；<门槛 直接按 DAG 分下单）。
    try:
        _min_c = int(os.environ.get("AGENT_ORDER_MIN_CANDIDATES", "0") or 0)
    except Exception:  # noqa: BLE001
        _min_c = 0
    if _aos in ("on", "report") and _min_c > 0 and len(scored) < _min_c:
        ctx.notes.append("[%s] 🤖 Agent打分跳过：候选 %d 只 < 门槛 %d（省调用，按 DAG 分下单）"
                         % (node.id, len(scored), _min_c))
        print("[agent_score] skip: candidates=%d < min=%d" % (len(scored), _min_c), flush=True)
        _aos = "off"
    if _aos in ("on", "report"):
        try:
            from ai.agent_score_layer import enrich_candidates
            _theme = (getattr(ctx, "theme", None) or node.config.get("theme")
                      or (inputs or {}).get("theme") or "当前热点题材")
            _cands = [{"code": cid, "name": (cache.get(cid) or {}).get("name") or cid}
                      for cid, _ in scored]
            # 2026-11-01 用户口径：**LLM 每周期只调 1~2 次**（原先隔只一次、top_k=20 →
            # 一次选股 20 次 LLM 调用，短线直接被拖到分钟级）。默认按周期给预算：
            #   短线 2 只（保证 1 分钟内出结果）、中/长线 5 只（可以慢）。
            # 显式设 AGENT_ORDER_TOPK 时以环境变量为准。
            _env_topk = os.environ.get("AGENT_ORDER_TOPK")
            if _env_topk not in (None, ""):
                _topk = min(len(_cands), max(1, int(_env_topk)))
            else:
                _per = str((getattr(ctx, "adaptive", None) or {}).get("period") or "short").lower()
                _topk = min(len(_cands), 2 if _per == "short" else 5)
            _sa = _enrich_with_deadline(
                enrich_candidates,
                os.environ.get("AGENT_ORDER_BUDGET_SEC", "90"),
                _theme, _cands, top_k=_topk,
                use_llm=os.environ.get("AGENT_SCORE_LLM", "auto"),
                mode=os.environ.get("AGENT_ORDER_MODE", "fused"))
            if _sa:
                # 2026-10-25 用户需求「打分系统必须打印」：明细进 notes（→ 推送/归档）与控制台。
                _md = os.environ.get("AGENT_ORDER_MODE", "fused")
                _dk = ("shovel", "hidden_champion", "moat", "earnings",
                       "mainforce", "theme_cycle")
                ctx.notes.append(
                    "[%s] 🤖 Agent打分明细(mode=%s, 题材=%s, n=%d)：%s"
                    % (node.id, _md, _theme, len(_sa),
                       " | ".join(
                           "%s/%s=%.1f[卖水%.0f冠军%.0f壁垒%.0f兑现%.0f控盘%.0f周期%.0f]"
                           % (r.get("code"), (r.get("name") or "")[:6],
                              float(r.get("total") or 0),
                              *[float((r.get("breakdown") or {}).get(k) or 0) for k in _dk])
                           for r in _sa[:10])))
                print("[agent_score] theme=%s mode=%s n=%d\n%s"
                      % (_theme, _md, len(_sa),
                         "\n".join(
                             "  %-9s %-8s total=%5.1f %s gate=%s"
                             % (r.get("code"), (r.get("name") or "")[:8],
                                float(r.get("total") or 0),
                                " ".join("%s=%.0f" % (k, float((r.get("breakdown") or {}).get(k) or 0))
                                         for k in _dk),
                                ((r.get("entry_gate") or {}).get("gate") or "pass"))
                             for r in _sa[:10])), flush=True)
                _amap = {r["code"]: float(r.get("total") or 0.0) for r in _sa}
                _sc_all = [s for _, s in scored]
                _mn_s, _mx_s = min(_sc_all), max(_sc_all)
                _mn_a, _mx_a = min(_amap.values()), max(_amap.values())
                _sp = (_mx_s - _mn_s) or 1.0
                _ap = (_mx_a - _mn_a) or 1.0
                _blend = float(os.environ.get("AGENT_ORDER_BLEND", "0.25") or 0.25)
                _new = []
                for cid, sc in scored:
                    a = _amap.get(cid)
                    if a is None:
                        _new.append((cid, sc))  # 未打分(超出 topk)保持原序
                        continue
                    _sn = (sc - _mn_s) / _sp
                    _an = (_amap[cid] - _mn_a) / _ap
                    _new.append((cid, _sn * (1 - _blend) + _an * _blend))
                if _aos == "report":
                    _rank = sorted(_new, key=lambda x: -x[1])
                    ctx.notes.append(
                        "[%s] 🤖 Agent打分(report,blend=%.2f)：%s"
                        % (node.id, _blend, " > ".join(
                            "%s(%.3f)" % (c, s) for c, s in _rank[:max_hold])))
                else:
                    scored = sorted(_new, key=lambda x: -x[1])
                    ctx.notes.append(
                        "[%s] 🤖 Agent打分已并入下单排序(blend=%.2f, 打分%d/%d)"
                        % (node.id, _blend, len(_amap), len(scored)))
        except Exception as e:  # noqa: BLE001
            ctx.notes.append("[%s] Agent打分排序不可用（按原 DAG 分执行）：%s"
                             % (node.id, e))

    # ── 2026-11-16 大盘闸（用户口径「非常重要」；算法单一事实源 = smalltools/screen/bench_gate.py）──
    #   基准：688→科创50 / 300·301→创业板 / 其余(传统·高息·能源)→上证；本机缺指数日线回落上证
    #   放行：基准买点共振 >= benchMinStrong(默认2) 档 **或** 基准收盘站上 MA20
    #         两者都不满足 → 这只票不建仓（股价下跌时做T价差补不回持仓亏损）
    #   benchGate = on(默认) / report(只记录不拦) / off；env BENCH_GATE 可全局覆盖
    _bg_mode = str(node.config.get("benchGate") or os.environ.get("BENCH_GATE", "on")).strip().lower()
    _bench_min = int(node.config.get("benchMinStrong") or 2)
    _bench_states = {}
    _bench_blocked = []

    def _bench_allow(cid, nm):
        from screen import bench_gate as _BG # noqa: PLC0415
        _a, _t, _b, _st = _BG.gate_from_cache(cache, cid, nm, "", _bench_min, _bench_states)
        return _a, _t

    orders = []
    for cid, sc in scored:
        snaps = (cache.get(cid) or {}).get("snaps") or []
        name = (cache.get(cid) or {}).get("name") or cid
        # 2026-09-19 用户需求：ST / *ST / 退市整理票一律剔除（含直达保送票，红线优先）
        if _excluded(name):
            ctx.notes.append("[%s] ❌ %s(%s) %s，不生成订单"
                             % (node.id, name, cid, _excluded(name)))
            continue
        # 2026-10-31 用户需求：「有定增计划就直接拦截，后续可扩展」——
        # 做成通用事件闸（定增/减持/问询/立案…），数据源 data/placement_plan.json。
        # 放在 ST 剔除之后、三重拦截之前：全部 usecase（三周期/ETF/资金流）一处生效。
        try:
            from screen import placement_gate as _PG 
            _ph = _PG.hit(cid)
            if _ph:
                ctx.notes.append("[%s] 🚫 %s(%s) 命中事件拦截：%s，不生成订单"
                                 % (node.id, name, cid, _PG.describe(_ph)))
                continue
        except Exception:  # noqa: BLE001
            pass
        # ── 大盘闸（在直达保送之前，属于择时硬约束：大盘不走强，保送票也不买）──
        if _bg_mode != "off":
            try:
                _bg_ok, _bg_txt = _bench_allow(cid, name)
                if not _bg_ok:
                    if _bg_mode == "report":
                        ctx.notes.append("[%s] 📝 %s(%s) 大盘闸本应拦截（%s），report 档放行"
                                         % (node.id, name, cid, _bg_txt))
                    else:
                        ctx.notes.append("[%s] ⛔ %s(%s) 大盘闸拦截：%s"
                                         % (node.id, name, cid, _bg_txt))
                        _bench_blocked.append(cid)
                        continue
            except Exception as _bge:  # noqa: BLE001
                ctx.notes.append("[%s] 大盘闸不可用（放行）：%s" % (node.id, _bge))
        if cid in direct_reason:
            ctx.notes.append("[%s] 🚨 %s(%s) %s：跳过趋势/形态/口诀三重拦截直接生成订单"
                             "（机构增持回测2022-2026放行组fwd10胜率57%%均+2.2%%优于拦截组）"
                             % (node.id, name, cid, direct_reason[cid]))
            orders.append({"secid": cid, "score": sc, "reason": direct_reason[cid]})
            if len(orders) >= loop_cap:
                break
            continue
        # 2026-09-19「高位闸」：距60日高过近 = 追高。实验（bypass_lab.py，近12日330条样本）：
        #   高位组(≥-5%) T+3 胜率仅 17%、T+5 26%/均 -3.23%（最差）；排除后 T+3 41%→50%。
        if max_pos60 is not None:
            p60 = _pos60_pct(snaps)
            if p60 is not None and p60 > max_pos60:
                ctx.notes.append("[%s] ❌ %s(%s) 距60日高 %+.1f%% > %.0f%%（高位追高闸："
                                 "实验高位组T+3胜率17%%/均-3.2%%）"
                                 % (node.id, name, cid, p60, max_pos60))
                continue
        if "trend" not in bypass:
            tm = _trend_match_3way(snaps)
            if tm["label"] == "下跌":
                # 2026-11-29 长线价值豁免：过了「高息×周期×分红融资比」价值闸的长线票，
                # 不因「趋势=下跌」被拦 —— 周期股在周期低位天然处于下跌趋势，
                # 用短线入场闸会把长线价值宇宙清空（实测 6 只 → 0 单）。
                # 只对 long 周期 + 价值闸白名单生效，其他周期口径不变。
                if _value_keep(ctx, cid):
                    ctx.notes.append("[%s] 🟢 %s(%s) 长线价值票：趋势=下跌不拦截"
                                     "（高息×周期×分红融资比>1 已过闸，周期低位属常态）"
                                     % (node.id, name, cid))
                    tm = {"label": "非下跌", "detail": tm.get("detail") or ""}
                else:
                    tm = tm
            if tm["label"] == "下跌":
                # 2026-10-25 动态日内闸门（intradayGate = off / report / on，默认 report）
                #   隔离回测（gate_isolation_intraday.py，2019-2026 全池、65991 个「下跌+超跌」事件）：
                #     被硬拦的这批 fwd1/3/5 **均值全为正**（+0.11~+1.36），胜率 50~57% —— 一刀切在丢好票。
                #     最优被误杀子集 = SELL_OFF(收在振幅下1/3且跌>3%) + pos60<=-35：fwd5 +3.60%/胜率 57.2%；
                #     唯一该拦的是 PULL_BACK + 中度超跌（-35~-20）：fwd5 -0.01%/胜率 46.8%。
                _ig = str(node.config.get("intradayGate")
                          or os.environ.get("INTRADAY_GATE", "report")).strip().lower()
                if _bear_mode:
                    _ig = "on"   # 熊市超跌反弹：只豁免急跌/深跌（CRASH/SELL_OFF深跌），阴跌连跌仍拦
                _ex = _intraday_exempt(snaps) if _ig in ("report", "on") else None
                if _ex and _ex.get("pass") and _ig == "on":
                    ctx.notes.append("[%s] 🟢 %s(%s) 趋势=下跌但命中「一路拉低+深跌」日内豁免"
                                     "（rp=%.2f pos60=%s → 回测 fwd5 +3.6%%/胜率57.2%%），放行"
                                     % (node.id, name, cid, _ex["rp"], _ex["pos60"]))
                else:
                    if _ig == "report" and _ex and _ex.get("pass"):
                        ctx.notes.append("[%s] 📝 %s(%s) 趋势=下跌本可豁免"
                                         "（%s rp=%.2f pos60=%s），intradayGate=report 暂不放行"
                                         % (node.id, name, cid, _ex["shape"], _ex["rp"], _ex["pos60"]))
                    else:
                        ctx.notes.append("[%s] ❌ %s(%s) 趋势匹配=下跌(%s)%s，直接拦截不生成订单"
                                         % (node.id, name, cid, tm["detail"],
                                            "" if not _ex else "（日内 %s rp=%.2f）"
                                            % (_ex["shape"], _ex["rp"])))
                    continue
        if "pattern" not in bypass:
            pat = _candle_veto_bearish(snaps)
            if pat:
                ctx.notes.append("[%s] ❌ %s(%s) 近端命中看空形态[%s·看空]，否决买入"
                                 "（形态仅标注，看涨才买入）" % (node.id, name, cid, pat))
                continue
        if "idiom" not in bypass:
            veto = _idiom_buy_veto(snaps)
            if veto:
                ctx.notes.append("[%s] ❌ %s(%s) 口诀买前否决[%s]（连续大涨/陡拉/冲高回踩/缓跌放量）"
                                 % (node.id, name, cid, veto))
                continue
        # 2026-09-19 用户需求④：**顶背离不买**——统一放在本拦截链（所有 usecase 的
        # 选股/持仓镜像/精选一次生效：三周期 + ETF 扫描 + 机构链非直达票）。
        # 直达票（level0/level4/机构保送）在上方已 continue，不受此否决约束。
        # 2026-11-04：vetoTopDiv 支持三档 true / false / soft（扣分不否决）。
        #   依据 state3_ab_bt.py 周度 A/B（60 周锚点，短线三态链）：
        #     true  → 空仓 42/60、每轮 0.68 只、top-5 5日 +0.06%/51%、20日 +3.38%/59%
        #     false → 空仓 23/60、每轮 1.65 只、top-5 5日 +0.52%/55%、20日 +1.71%/54%
        #   顶背离本质是「位置偏高」的提醒而非方向信号，故提供 soft 档：保留票、只扣分。
        _td_mode = str(node.config.get("vetoTopDiv", "true")).strip().lower()
        if _td_mode not in ("false", "0", "off", "no"):
            _td = _top_divergence(snaps)
            if _td:
                if _td_mode in ("soft", "penalty"):
                    _td_pen = float(node.config.get("topDivPenalty") or 8)
                    sc = max(0.0, sc - _td_pen)
                    ctx.notes.append("[%s] ⚠ %s(%s) MACD 顶背离[%s] → 扣 %.0f 分（soft 档不否决）"
                                     % (node.id, name, cid, _td, _td_pen))
                else:
                    ctx.notes.append("[%s] ❌ %s(%s) MACD 顶背离[%s] → 否决买入"
                                     "（全 usecase 统一；vetoTopDiv=false/soft 可关闭或降档）"
                                     % (node.id, name, cid, _td))
                    continue
        # 2026-09-28 变盘信号分数微调（仅 buy_dip 侧，数据支持）：
        #   恐慌 → 超跌票(pos60≤-8%) 加分（反弹概率高）；过热侧不干预。
        sc_use = sc
        if _ls_on and _ls_bias == "buy_dip":
            _p60 = _pos60_pct(snaps)
            if _p60 is not None and _p60 <= -8.0:
                sc_use = sc + 3.0
        orders.append({"secid": cid, "score": sc_use, "reason": "pipeline"})
        if len(orders) >= loop_cap:
            break
    if _bg_mode != "off" and scored:
        _bg_bench_txt = ""
        try:
            _first_b = _bench_states.get("sh000001") or _bench_states.get("sz399006") \
                or _bench_states.get("sh000688")
            if _first_b:
                _bg_bench_txt = "｜上证 %.2f %sMA20" % (
                    _first_b["close"], "站上" if _first_b["above"] else "跌破")
        except Exception:  # noqa: BLE001
            pass
        ctx.notes.append("[%s] 🧭 大盘闸(%s)%s：候选 %d 只，拦截 %d 只%s"
                         % (node.id, _bg_mode, _bg_bench_txt, len(scored), len(_bench_blocked),
                            ("（%s）" % "、".join(_bench_blocked[:6])) if _bench_blocked else ""))
    # 2026-10-28：TopK + buffer 滞回（放在硬截断之后，用完整候选跟持仓比）
    if hold_aware and orders:
        try:
            orders = _hold_aware_trim(
                ctx, node.id, orders, max_hold, hold_buffer, swap_margin, min_hold_days)
        except Exception as e:  # noqa: BLE001
            ctx.notes.append("[%s] 持仓滞回不可用（退回硬截断）：%s" % (node.id, e))
            orders = orders[:max_hold]
    ctx.orders = orders
    # 2026-09-24 ② 动态卖出价：给每个订单附 sellPlan（替代静态 -3% 止损）。
    # 大盘代理 = 上证最近两收涨跌%；实盘 APK 用次日真实开盘重算。APK 端无此模块时优雅跳过。
    try:
        from t import dynamic_sell as _ds 
        _period = node.config.get("period") or "SHORT"
        _bench = (cache.get("sh000001") or cache.get("sh000300") or {}).get("snaps") or []
        _mkt = 0.0
        if len(_bench) >= 2 and _bench[-2].get("close"):
            _mkt = (_bench[-1]["close"] / _bench[-2]["close"] - 1) * 100
        for o in orders:
            _c = o.get("secid")
            _sn = (cache.get(_c) or {}).get("snaps") or []
            if _sn:
                # 2026-09-24 ③：超短/短线硬止损改 ATR×3 波动率止损（atr 缺失时回退固定%）
                _atr = _ds.atr14(_sn, len(_sn) - 1)
                # 2026-11-03：熊市超跌反弹票强制「弹了就跑」（峰值止盈 +0.5~1% + 紧止损 -3%）
                o["sellPlan"] = _ds.build_plan(_sn[-1].get("close", 0.0), _period,
                                               day=0, lots=1, mkt_open_chg=_mkt, atr=_atr,
                                               bear_rebound=bool(_bear_mode))
        ctx.notes.append("[%s] 💡 已为 %d 只订单附动态卖出计划（sellPlan）"
                         % (node.id, len(orders)))
    except Exception as e:  # noqa: BLE001
        ctx.notes.append("[%s] 动态卖出价不可用（按原逻辑执行）：%s" % (node.id, e))
    return ctx.orders


# ══════════════════════════════════════════════════════════════════════════
# 月内机构买入检测（inst_buy_recent，2026-09-17 用户需求）
#   「ETF 全行业扫描 + ETF top5 + 三大周期 + 持仓个票 → 对所有准备筛选的股票，
#    分析最近一个月内是否有国家队/社保/基金/大机构资金买入；命中票直接保送到
#    生成订单的 node（是否买入或拦截由买入订单 node 的最终操作决定）；即使
#    最终没有买入，也要在 view log 里红色标注（🚨 前缀 → APK 执行日志红色）。」
#   判定口径（与 APK InstBuyRecentNode 同构）：
#     · 披露日 NOTICE_DATE 距今 ≤ noticeDays(35) 天的十大流通股东最新一期；
#     · HOLD_NUM_CHANGE > 0（环比增持）；
#     · HOLDER_NAME 命中机构身份（国家队/社保养老/大基金/公募/险资/QFII外资/北向）。
#   数据源：东财 datacenter RPT_F10_EH_FREEHOLDERS（在线，逐票）；
#   当日缓存 data/_inst_buy_recent_YYYYMMDD.json（按 code 复用，避免重复抓取）。
# ══════════════════════════════════════════════════════════════════════════

_IBR_KINDS = (
    # 2026-09-27 用户校正：国家队家族含 汇金/证金/国新投资/梧桐树/中央汇金资管/国家队基金/宽基ETF；
    # 社保养老亦属国家队（与 国家队 并列、同权重）。
    ("国家队", ("汇金", "证金", "国新投资", "梧桐树投资", "中央汇金资产管理", "国家队基金", "宽基ETF")),
    ("社保养老", ("社保", "养老")),
    ("大基金", ("国家集成电路", "国家制造业", "国家大基金", "先进制造产业投资基金")),
    ("公募基金", ("基金", "易方达", "华夏", "嘉实", "富国", "中欧", "广发", "南方", "博时",
                 "招商", "兴全", "景顺", "银华", "工银", "建信", "交银", "农银", "汇添富",
                 "华安", "国泰", "鹏华", "大成", "万家", "天弘", "诺安", "长信", "海富通")),
    ("险资", ("人寿", "平安资管", "平安人寿", "太保", "新华", "泰康", "人保", "阳光人寿", "大家资产")),
    ("QFII外资", ("高盛", "瑞银", "摩根", "贝莱德", "淡马锡", "阿布扎比", "挪威央行",
                 "新加坡政府投资", "巴克莱", "施罗德", "科威特政府")),
    ("北向", ("香港中央结算",)),
)
_IBR_KIND_SCORE = {"国家队": 95, "社保养老": 95, "大基金": 88, "公募基金": 78,
                   "险资": 76, "QFII外资": 74, "北向": 72}


def _ibr_holder_kind(holder_name):
    n = str(holder_name or "")
    # 「香港中央结算(代理人)有限公司」= H股登记处（H股股东托管），
    # ≠「香港中央结算有限公司」(北向资金)。代理人误判为北向会污染信号
    #（2026-09-17 回测发现，实测海南橡胶曾误命中 chg+0.0%）→ 直接排除。
    if "代理人" in n:
        return None
    for kind, kws in _IBR_KINDS:
        for kw in kws:
            if kw in n:
                return kind
    return None


def _ibr_fetch_holders(code6, timeout=8):
    """东财 datacenter：单票十大流通股东全部记录（END_DATE 倒序）。失败返回 []。"""
    try:
        import urllib.request
        secu = "%s.%s" % (code6, "SH" if code6[:1] in "569" else "SZ")
        url = ("https://datacenter-web.eastmoney.com/api/data/v1/get"
               "?reportName=RPT_F10_EH_FREEHOLDERS&columns=ALL"
               "&filter=(SECUCODE%%3D%%22%s%%22)"
               "&sortColumns=END_DATE,HOLDER_RANK&sortTypes=-1,1&pageSize=60" % secu)
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
            "Referer": "https://emweb.securities.eastmoney.com/"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            d = json.loads(resp.read().decode("utf-8"))
        rows = (((d or {}).get("result") or {}).get("data")) or []
        out = []
        for r in rows:
            out.append({
                "HOLDER_NAME": r.get("HOLDER_NAME") or "",
                "HOLD_NUM": r.get("HOLD_NUM") or 0,
                "HOLD_NUM_CHANGE": r.get("HOLD_NUM_CHANGE") or 0,
                "CHANGE_RATIO": r.get("CHANGE_RATIO") or 0,
                "FREE_HOLDNUM_RATIO": r.get("FREE_HOLDNUM_RATIO") or 0,
                "END_DATE": str(r.get("END_DATE") or "")[:10],
                "NOTICE_DATE": str(r.get("NOTICE_DATE") or "")[:10],
            })
        return out
    except Exception:  # noqa: BLE001
        return []


def _ibr_cache_file(today_s):
    return os.path.join(_REPO_ROOT, "data", "_inst_buy_recent_%s.json" % today_s)


def _ibr_holders(code6, today_s, cache):
    """十大流通股东记录（当日磁盘缓存 + 内存缓存）。"""
    if code6 in cache:
        return cache[code6]
    try:
        with open(_ibr_cache_file(today_s), encoding="utf-8") as f:
            disk = json.load(f)
        cache.update(disk)
    except Exception:  # noqa: BLE001
        pass
    if code6 in cache:
        return cache[code6]
    recs = _ibr_fetch_holders(code6)
    cache[code6] = recs
    try:
        os.makedirs(os.path.dirname(_ibr_cache_file(today_s)), exist_ok=True)
        with open(_ibr_cache_file(today_s), "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False)
    except Exception:  # noqa: BLE001
        pass
    return recs


def _ibr_check(code6, name, recs, today, notice_days=35, end_days=130):
    """月内机构买入判定 → (hits, exits)（同票多机构可多条）。

    2026-09-17 用户需求①（机构增持保送前，先看当天选股前是否已退出）：
    按 HOLDER_NAME 只看该机构「最新一条」记录（END_DATE/NOTICE_DATE 最大）判定——
    · 机构最新报告期 < 票级最新报告期（从最新一期十大流通股东中消失）→ 已退出，
      旧增持作废不保送（exits 返回供日志标注）；
    · 最新披露已非增持（HOLD_NUM_CHANGE<=0）→ 减持/持平，不保送；
    · 其余走原窗口判定（披露≤noticeDays + 报告期≤endDays + 增持 + 机构身份）。
    """
    import datetime as _dt

    def _key(r):
        return (str(r.get("END_DATE") or ""), str(r.get("NOTICE_DATE") or ""))

    latest_period = max((str(r.get("END_DATE") or "") for r in recs), default="")
    own = {}
    for r in recs:
        h = r.get("HOLDER_NAME") or ""
        if h and (h not in own or _key(r) > _key(own[h])):
            own[h] = r
    hits, exits, holds = [], [], []
    for holder, r in own.items():
        kind = _ibr_holder_kind(holder)
        if not kind:
            continue
        notice = r.get("NOTICE_DATE") or r.get("END_DATE") or ""
        try:
            nd = _dt.date.fromisoformat(notice[:10])
            ed = _dt.date.fromisoformat((r.get("END_DATE") or "")[:10])
        except Exception:  # noqa: BLE001
            continue
        own_period = str(r.get("END_DATE") or "")
        # 2026-09-19 用户需求「只要没有卖出就算可以买入」：该机构**最新一期**仍在
        # 十大流通股东名单中、且 HOLDER_STATE 不是「减持」→ 记入 holds（持有中）。
        # ⚠️ 披露滞后风险：社保/大基金在报告期后卖出，要等下一期（最长约 1 个季度）
        # 才出现在公告里——holds 只能保证「截至最新已披露期未卖出」，不能保证今天没卖。
        _state = str(r.get("HOLDER_STATE") or "")
        if own_period == latest_period and _state not in ("减持",) \
                and (today - ed).days <= end_days:
            holds.append({
                "code": code6, "name": name, "holder": holder, "kind": kind,
                "state": _state or "不变",
                "ratio": round(float(r.get("FREE_HOLDNUM_RATIO") or 0), 2),
                "end_date": r.get("END_DATE"), "notice_date": notice[:10],
                "days_ago": (today - nd).days,
            })
        if latest_period and own_period < latest_period:
            # 该机构未出现在最新一期十大流通股东 → 已退出（曾增持过才提示）
            ever_buy = False
            try:
                for r2 in recs:
                    if (r2.get("HOLDER_NAME") or "") == holder and \
                            float(r2.get("HOLD_NUM_CHANGE") or 0) > 0:
                        ever_buy = True
                        break
            except Exception:  # noqa: BLE001
                pass
            if ever_buy:
                exits.append({"code": code6, "name": name, "holder": holder,
                              "kind": kind, "end_date": own_period})
            continue
        try:
            chg = float(r.get("HOLD_NUM_CHANGE") or 0)
        except Exception:  # noqa: BLE001
            chg = 0.0
        if chg <= 0:
            continue
        if (today - nd).days > notice_days or (today - ed).days > end_days:
            continue
        try:
            ratio = float(r.get("CHANGE_RATIO") or 0)
        except Exception:  # noqa: BLE001
            ratio = 0.0
        hits.append({
            "code": code6, "name": name, "holder": holder,
            "kind": kind, "chg_num": int(chg), "chg_ratio": round(ratio, 2),
            "hold_ratio": round(float(r.get("FREE_HOLDNUM_RATIO") or 0), 2),
            "end_date": r.get("END_DATE"), "notice_date": notice[:10],
            "days_ago": (today - nd).days,
            "score": round(_IBR_KIND_SCORE.get(kind, 70) + min(25.0, max(0.0, ratio)), 1),
        })
    return hits, exits, holds


def _top_divergence(snaps):
    """MACD 顶背离检测 → 描述文本或 None（2026-09-19 用户需求④）。

    用户要求「所有 usecase 选股都加入（参与否决）：顶背离不买」——
    因此判定放在 `generate_orders` 的统一拦截链里（一处改动，全部 usecase 生效：
    三周期 + ETF 扫描 + 精选 + 机构保送链的非直达票）。
    注：**直达票（level0 超级权限 / level4 资金流 / 机构保送）不否决**——那是人工
    确认过的最高置信度信号（用户 2026-09-17 明确要求机构增持票跳过三重拦截）。
    """
    try:
        T = _st("signals.technicals")
        d = T.macd_divergence(snaps[-120:] if len(snaps) > 120 else snaps) or {}
        if str(d.get("kind") or "") == "top":
            return T.divergence_text(d) or "MACD顶背离"
    except Exception:  # noqa: BLE001
        return None
    return None


def _ema_ser(vals, n):
    """指数移动平均（节点内自用，避免跨模块依赖）。"""
    k, out, e = 2.0 / (n + 1), [], None
    for v in vals:
        e = v if e is None else v * k + e * (1 - k)
        out.append(e)
    return out


@register("reversal_confirm")
def _reversal_confirm(ctx, node, inputs):
    """背离确认 + 趋势K线法则（2026-09-19 用户需求，出自《PEG_营收增速_超跌反转.txt》）。

    补齐代码里的三处空白（原先 MACD 背离只有 `_technicals.macd_divergence` 函数、
    只做报表标记、**没有任何 DAG 节点消费**；「底背离三步法」「趋势K线法则」零实现）：

    ① MACD 背离：顶/底背离（柱与 DIF 双口径，near/cross 档位）——直接复用 `_technicals`。
    ② 底背离三步法（文档口径，专门过滤**假底背离**）：
         第1步 价格创阶段新低；
         第2步 MACD 绿柱不再放大、开始拐头（柱底抬高 → 底背离）；
         第3步 右侧确认：**缩量回踩不破低 且 放量向上突破**。
       三步齐 → 「真底背离」；只满足前两步 → 「假背离(待确认)」
       （文档：下跌趋势中第一次底背离 70% 是假的，不可直接满仓）。
    ③ 趋势K线法则（择时）：
         上涨：取近端「最高价不再创新高」的 0 号K线 → 后数 3 根，用第 3 根**最低点**画支撑；
               价格在线上 → 持有；有效跌破 → 离场。
         下跌：取近端「最低价不再创新低」的 0 号K线 → 后数 3 根，用第 3 根**最高点**画压力；
               突破 → 买入候选；未破 → 观望。

    config：lookback=60（参与计算的K线根数）、vetoTop=true（顶背离票标记为「不建议买入」）。
    输出：{n, rows:[{code,name,dv,dvTxt,three,trendK,support,resist,close}],
           stats:{topDiv,botDiv,realBottom,fakeBottom,exitWarn,buyTrigger}}
    """
    cfg = node.config or {}
    lookback = int(cfg.get("lookback", 60) or 60)
    cache = ctx.cache or {}
    try:
        T = _st("signals.technicals")
    except Exception as e:  # noqa: BLE001
        ctx.notes.append("[%s] ⚠ _technicals 不可用：%s" % (node.id, e))
        return {"n": 0, "rows": [], "stats": {}}
    rows = []
    st = {"topDiv": 0, "botDiv": 0, "realBottom": 0, "fakeBottom": 0,
          "exitWarn": 0, "buyTrigger": 0}
    for code in list(cache.keys()):
        ent = cache.get(code) or {}
        snaps = ent.get("snaps") or []
        if len(snaps) < 30:
            continue
        sl = snaps[-lookback:]
        closes = [float(s.get("close") or 0) for s in sl]
        lows = [float(s.get("low") or c) for s, c in zip(sl, closes)]
        highs = [float(s.get("high") or c) for s, c in zip(sl, closes)]
        vols = [float(s.get("volume") or 0) for s in sl]
        if not closes[-1]:
            continue
        # ① MACD 背离（复用既有实现）
        dv, dv_txt = "", ""
        try:
            d = T.macd_divergence(sl) or {}
            dv = str(d.get("kind") or "")
            dv_txt = T.divergence_text(d) if dv else ""
            if dv == "top":
                st["topDiv"] += 1
            elif dv == "bottom":
                st["botDiv"] += 1
        except Exception:  # noqa: BLE001
            pass
        # ② 底背离三步法
        dif = _ema_ser(closes, 12)
        dea = _ema_ser(dif, 9)
        hist = [a - b for a, b in zip(dif, dea)]
        n = len(closes)
        w = min(25, n - 1)
        s1 = min(lows[-5:]) < min(lows[-w:-5]) if n > w else False
        hr, hp = min(hist[-5:]), min(hist[-w:-5])
        s2 = (hr > hp) or (hist[-1] > hist[-2] and hist[-2] < 0)   # 柱不创新低 / 拐头
        vr = sum(vols[-5:]) / 5.0
        vp = (sum(vols[-w:-5]) / max(1, w - 5)) * 1.0
        s3a = vr < vp if vp else False                             # 缩量回踩
        s3b = closes[-1] > max(closes[-6:-1]) and vols[-1] > vp * 1.2 if vp else False
        three = ""
        if s1 and s2 and s3a and s3b:
            three = "真底背离"
            st["realBottom"] += 1
        elif s1 and s2:
            three = "假背离(待确认)"
            st["fakeBottom"] += 1
        # ③ 趋势K线法则（0 号K线 + 3 根偏移定支撑/压力）
        trend_k, sup, res = "", None, None
        m = min(20, n - 4)
        if m > 3:
            hi_i = max(range(n - m, n), key=lambda i: highs[i])
            lo_i = min(range(n - m, n), key=lambda i: lows[i])
            if hi_i + 3 < n:
                sup = round(lows[hi_i + 3], 2)
                if closes[-1] < sup:
                    trend_k = "跌破支撑→离场"
                    st["exitWarn"] += 1
                else:
                    trend_k = "支撑上方→持有"
            if lo_i + 3 < n:
                res = round(highs[lo_i + 3], 2)
                if closes[-1] > res:
                    if not trend_k or "持有" in trend_k:
                        trend_k = "突破压力→买入候选"
                        st["buyTrigger"] += 1
                elif not trend_k:
                    trend_k = "未破压力→观望"
        rows.append({"code": code, "name": ent.get("name") or code,
                     "close": round(closes[-1], 2), "dv": dv, "dvTxt": dv_txt[:40],
                     "three": three, "trendK": trend_k, "support": sup, "resist": res})
    ctx.notes.append("[%s] 🔍 背离/趋势K：顶背离%d 底背离%d（真底%d/假底%d）｜"
                     "趋势K 离场预警%d 买入触发%d（扫描%d只）"
                     % (node.id, st["topDiv"], st["botDiv"], st["realBottom"],
                        st["fakeBottom"], st["exitWarn"], st["buyTrigger"], len(rows)))
    real = [r for r in rows if r["three"] == "真底背离"]
    if real:
        ctx.notes.append("[%s] ✅ 真底背离（三步齐）：%s" % (
            node.id, "、".join("%s(%s)" % (r["name"], r["code"]) for r in real[:8])))
    return {"n": len(rows), "rows": rows, "stats": st}


@register("news_context")
def _news_context(ctx, node, inputs):
    """新闻情报上下文（2026-09-19 用户需求）：把**当日累积的盘中消息**整理成
    「板块/主题 → 提及次数 + 多空情绪」，供选股参考。

    用户原话：「虽然是累积到缓存，你在盘中选股时候也需要参考（usecase 都有参考
    新闻因子等，把这些信息整理后分析）」。

    数据：`smalltools/records/_news_accum_YYYYMMDD.jsonl`（`_market_scan` 盘中写入，
          普通快讯；重大快讯不落此处，已即时推）
    出参：{day, n, keywords:[{kw,n,sample}], hotSectors[], sentiment:{pos,neg}}
    下游可用：`ctx.get("n_news")` 读 keywords/hotSectors 做选股加分或过滤，
             也可仅作日志展示（当前 `generate_orders` 尚未耦合，避免改变既有胜率口径）。
    config：topN=12（关键词条数）、day=""（默认当日）。
    """
    import os as _os
    cfg = node.config or {}
    top_n = int(cfg.get("topN", 12) or 12)
    import datetime as _dt
    day = str(cfg.get("day") or "") or _dt.date.today().strftime("%Y%m%d")
    rec_dir, root = "", ""
    try:
        from news import daily_intel as _di 
        rec_dir = _os.path.dirname(_di.LEDGER)
        root = _os.path.dirname(_os.path.dirname(_os.path.dirname(_di.LEDGER)))
    except Exception:  # noqa: BLE001
        pass
    texts = []
    if rec_dir:
        try:
            with open(_os.path.join(rec_dir, "_news_accum_%s.jsonl" % day),
                      encoding="utf-8") as f:
                for ln in f:
                    try:
                        x = (json.loads(ln) or {}).get("x") or ""
                    except ValueError:
                        continue
                    t = x.split("|", 1)[-1].strip()
                    if t:
                        texts.append(t)
        except OSError:
            pass
    kw = {}
    if root and texts:
        try:
            with open(_os.path.join(root, "data", "board_index.json"),
                      encoding="utf-8") as f:
                bi = json.load(f)
            names = []
            for kind in ("industry", "subindustry", "concept"):
                names.extend(list((bi.get(kind) or {}).keys()))
            for nm in names:
                _n = str(nm).strip()
                if len(_n) < 2:
                    continue
                c = sum(1 for t in texts if _n in t)
                if c:
                    kw[_n] = c
        except Exception:  # noqa: BLE001
            pass
    POS = ("利好", "上涨", "突破", "涨价", "超预期", "增长", "扩产", "中标", "订单")
    NEG = ("利空", "下跌", "暴跌", "低于预期", "下滑", "亏损", "减持", "处罚", "退市")
    pos = sum(1 for t in texts if any(w in t for w in POS))
    neg = sum(1 for t in texts if any(w in t for w in NEG))
    top = sorted(kw.items(), key=lambda kv: -kv[1])[:top_n]
    out = {"as_of": ctx.asof, "day": day, "n": len(texts),
           "keywords": [{"kw": k, "n": v,
                         "sample": next((t for t in texts if k in t), "")[:60]}
                        for k, v in top],
           "hotSectors": [k for k, _ in top[:8]],
           "sentiment": {"pos": pos, "neg": neg},
           "source": "盘中消息累积(_market_scan) + 板块关键词提及统计"}
    ctx.stage(node.id, out)
    if texts:
        ctx.notes.append("[%s] 📰 新闻上下文：累积 %d 条（利多词 %d/利空词 %d）；热议板块 %s"
                         % (node.id, len(texts), pos, neg,
                            "、".join("%s×%d" % (k, v) for k, v in top[:6]) or "—"))
    else:
        ctx.notes.append("[%s] 新闻上下文：%s 无累积消息（盘中普通快讯会累积到此）"
                         % (node.id, day))
    return out


@register("etf_flow_leader")
def _etf_flow_leader(ctx, node, inputs):
    """ETF 资金流 → 板块 → **放量大阳线**个股 = 主力建仓信号（2026-09-19 用户需求）。

    算法（业界有正式名称：Wyckoff 吸筹的 SOS「Sign of Strength」＝ 放量突破大阳线，
    配合量价异动 VPA 与资金流确认；本项目已有件全用上，不引入新数据源）：

      ① 板块层（钱先进来）：ETF 资金流榜净流入 > 0 的主题
         （`_market_context.fetch_etf_flow`，东财 ETF 榜 f62/f66）
         ∪ 行业板块主力净流入 TopN（`_sector_fundflow.fetch_board_flow`）
      ② 个股层（放量大阳线＝主力动手）：涨幅 ≥ bigYangPct(默认5%)
         ＋ 量比 ≥ volRatio(默认1.8×20日均量) ＋ 收盘位于当日振幅上 30%（非长上影）
      ③ 低位层（建仓在低位）：距 60 日高 ≤ -lowPos(默认10%)，过滤追高

    权限：**level=1** —— 低于三机构同时持有(level=0 超级权限)，高于 level=4 通用资金流直达
    （用户 2026-09-19：「比三大机构持有的权限稍微低一点」）。命中写 efDirectHits →
    `generate_orders(directField="efDirectHits")` 直达（跳过趋势/形态/口诀/顶背离拦截）。

    config：bigYangPct=5、volRatio=1.8、lowPos=10、topN=10、level=1。
    输出：{n, rows, hits, efDirectHits, level, themes, boards, source}
    """
    cfg = node.config or {}
    big_pct = float(cfg.get("bigYangPct", 5) or 5) / 100.0
    vr_min = float(cfg.get("volRatio", 1.8) or 1.8)
    low_pos = float(cfg.get("lowPos", 10) or 10)
    top_n = int(cfg.get("topN", 10) or 10)
    level = int(cfg.get("level", 1) or 1)
    cache = ctx.cache or {}

    # ① 资金流入方向（ETF 主题 + 板块净流入）
    themes, boards = [], []
    try:
        _mc = _st("market.market_context")
        for it in ((_mc.fetch_etf_flow() or [])):
            if (it.get("in_yi") or 0) > 0:
                themes.append(it)
    except Exception as e:  # noqa: BLE001
        ctx.notes.append("[%s] ⚠ ETF 资金流不可用：%s" % (node.id, e))
    try:
        from sector import sector_fundflow as _sff 
        for b, v in sorted((_sff.fetch_board_flow() or {}).items(),
                           key=lambda kv: -(kv[1].get("main_yi") or 0))[:top_n]:
            if (v.get("main_yi") or 0) > 0:
                boards.append(b)
    except Exception as e:  # noqa: BLE001
        ctx.notes.append("[%s] ⚠ 板块资金流不可用：%s" % (node.id, e))
    hot_kw = [str(it.get("name") or "") for it in themes if it.get("name")] + boards

    # code → [板块名] 反查表（board_index.json，2026-09-19 用户需求：
    # 让「钱进的板块」真正落到个股上——cache 里没有 industry 字段，原先只能拿股票名
    # 去匹配板块名，几乎全不中，方向语义形同失效）
    code2board = {}
    try:
        import os as _os
        from news import daily_intel as _di 
        # _di.LEDGER = data/selection_records/engine_live/pick_ledger.jsonl → 上溯到项目根 data/
        _root = _os.path.dirname(_os.path.dirname(_os.path.dirname(_di.LEDGER)))
        with open(_os.path.join(_root, "data", "board_index.json"),
                  encoding="utf-8") as _f:
            _bi = json.load(_f)
        for _kind in ("industry", "subindustry", "concept"):
            for _bname, _codes in (_bi.get(_kind) or {}).items():
                for _c in (_codes or []):
                    _cs = str(_c)
                    code2board.setdefault(_cs, []).append(str(_bname))
                    code2board.setdefault(_cs[2:], []).append(str(_bname))
    except Exception as _e:  # noqa: BLE001
        ctx.notes.append("[%s] ⚠ board_index 反查表不可用：%s" % (node.id, _e))

    # ②③ 个股层
    hits, rows = [], []
    for code in list(cache.keys()):
        ent = cache.get(code) or {}
        snaps = ent.get("snaps") or []
        if len(snaps) < 25:
            continue
        name = ent.get("name") or str(code)
        # 方向匹配（2026-09-19）：命中"钱进来的板块/主题" → **加分优先**（不做硬过滤，
        # 否则个股缺 industry 映射时会整段 0 命中；方向是权重而非门槛）。
        hit_dir = False
        if hot_kw:
            ind = str(ent.get("industry") or "")
            _bds = code2board.get(str(code)) or code2board.get(str(code)[2:]) or []
            # 双向匹配：热点词出现在板块名里，或板块名出现在热点词里
            # （"半导体" ↔ "半导体及元件" 两种口径都能对上）
            hit_dir = any(
                k and (k in ind or k in name
                       or any(b and (k in b or b in k) for b in _bds))
                for k in hot_kw)
        c, p = snaps[-1], snaps[-2]
        try:
            close, pc = float(c.get("close") or 0), float(p.get("close") or 0)
        except (TypeError, ValueError):
            continue
        if close <= 0 or pc <= 0:
            continue
        chg = close / pc - 1
        vols = [float(s.get("volume") or 0) for s in snaps[-21:-1]]
        vmean = (sum(vols) / len(vols)) if vols else 0
        try:
            vlast = float(c.get("volume") or 0)
        except (TypeError, ValueError):
            vlast = 0.0
        vr = (vlast / vmean) if vmean else 0.0
        hi = float(c.get("high") or close)
        lo = float(c.get("low") or close)
        upper = (close - lo) / ((hi - lo) or 1e-9)
        hi60 = max((float(s.get("high") or 0) for s in snaps[-60:]), default=close)
        pos60 = (close / hi60 - 1) * 100 if hi60 else 0.0
        if not (chg >= big_pct and vr >= vr_min and upper >= 0.7
                and pos60 <= -low_pos):
            continue
        cid = str(code)
        bare = cid[2:] if cid[:2].lower() in ("sh", "sz", "bj") else cid
        secid = cid if cid[:2].lower() in ("sh", "sz", "bj") else (
            ("sh" if bare[:1] in "569" else "sz") + bare)
        reason = ("💰ETF资金流+大阳线(涨%+.1f%% 量比%.1f 距60高%+.0f%%%s)"
                  % (chg * 100, vr, pos60, "·钱进方向✓" if hit_dir else ""))
        hits.append({"code": bare, "secid": secid, "name": name,
                     "score": round(60.0 + chg * 100 + min(10.0, vr * 2)
                                    + (20.0 if hit_dir else 0.0), 1),
                     "reason": reason})
        rows.append({"code": bare, "name": name, "chg": round(chg * 100, 2),
                     "vr": round(vr, 2), "pos60": round(pos60, 1),
                     "efl": reason})
    hits.sort(key=lambda h: -h["score"])
    top = hits[:top_n]
    out = {"n": len(rows), "rows": rows, "hits": top, "efDirectHits": top,
           "level": level, "scored": [(h["secid"], h["score"]) for h in top],
           "themes": [t.get("name") for t in themes[:6]], "boards": boards[:6],
           "source": "ETF资金流→板块→放量大阳线(主力建仓, level=%d)" % level}
    ctx.stage(node.id, out)
    if top:
        ctx.notes.append("[%s] 💰 ETF资金流共振命中 %d 只（level%d 直达订单）：%s"
                         % (node.id, len(top), level,
                            "、".join("%s(%s)" % (r["name"], r["efl"].split("(")[-1].rstrip(")"))
                                      for r in rows[:5])))
        ctx.notes.append("[%s] 钱进方向：ETF %s ｜ 板块 %s" % (
            node.id, "、".join(x for x in out["themes"] if x) or "—",
            "、".join(out["boards"]) or "—"))
    else:
        ctx.notes.append("[%s] ETF资金流共振：0 命中（ETF方向 %d 个 / 板块 %d 个，"
                         "扫描 %d 只，阈 涨≥%.0f%% 量比≥%.1f 距60高≤-%.0f%%）"
                         % (node.id, len(themes), len(boards), len(cache),
                            big_pct * 100, vr_min, low_pos))
    return out


@register("super_holder_gate")
def _super_holder_gate(ctx, node, inputs):
    """★ 超级权限闸（priority level = 0，2026-09-19 用户需求）。

    语义：**国家队（汇金/证金/国新/梧桐树）+ 社保养老 同时**在近期披露买入同一票 →
    视为最高置信度信号，写成 superDirectHits 直达生成订单 node（跳过趋势/形态/口诀
    三重拦截），优先级高于 level 4 的资金流直达（ffDirectHits）与机构保送（instBuyHits）——
    等级体系：0 超级权限 > 4 直达 > 3 激进 > 2 常规 > 1 严格。

    口径（用户原话"如果 9.10 左右买入，那我们就认为这是一只超级好的股票，直接生成订单"）：
      · 数据来源 = 上游 `inst_buy_recent` 的 hits（每条含 kind/notice_date/days_ago/chg_ratio）；
        ⚠️ **持仓披露是季度粒度，"买入时间"只能用披露日 NOTICE_DATE 近似**（真实成交日
        公开数据不可得）——即口径为「近 N 天内**披露**的增持」。
      · `noticeDays` 默认 7（"一个星期之内"）：days_ago ≤ 7 才算"近期买入"；
      · `requireBoth` 默认 true：同一票必须**同时**出现「国家队」与「社保养老」两条命中；
        置 false 则任一即可（宽松档）；
      · 透传上游 scored/rows，接在 inst_buy_recent 之后不破坏原保送链。

    config：sourceNode=n_inst_buy、noticeDays=7、requireBoth=true、level=0。
    """
    cfg = dict(node.config or {})
    src = ctx.get(cfg.get("sourceNode") or "n_inst_buy") or inputs
    src = src if isinstance(src, dict) else {}
    notice_days = int(cfg.get("noticeDays", 7) or 7)
    require_both = str(cfg.get("requireBoth", "true")).lower() != "false"
    level = int(cfg.get("level", 0) or 0)
    # 2026-09-19 用户需求：mode 两档（严格 vs "没卖出就能买"）
    #   mode=recent（默认，严格）：近 noticeDays 天内**披露增持**（hits）
    #   mode=hold  （宽松）：只要最新一期仍持有且未减持（holds）——
    #            即"没卖出就算可以买"，不要求近期有增持动作。
    #   ⚠️ 两者共同风险：披露滞后（季报）。社保/大基金若在报告期后卖出，要等下一期
    #      公告才知道 —— 所以 hold 档可能买到"其实已卖"的票（下方 soldRisk 标注提示）。
    mode = str(cfg.get("mode") or "recent").lower()
    if mode in ("hold", "triple"):
        pool = list(src.get("holds") or src.get("holdHits") or [])
    else:
        pool = list(src.get("hits") or src.get("instBuyHits") or [])
    by_code = {}
    for h in pool:
        by_code.setdefault(str(h.get("code") or ""), []).append(h)
    # 2026-09-19 用户需求②：mode=triple = **国家队 + 大基金 + 社保 同时持有**（未减持）。
    # 回测（super_holder_backtest.py，2019 起）该口径最优：47 样本，T+5 胜率 66%、
    # 均 +2.17%（是宽松档 +0.75% 的近 3 倍、严格档 +1.26% 的 1.7 倍），✅+◐ 44.7%。
    if mode == "triple":
        need = {"国家队", "大基金", "社保养老"}
    else:
        need = {"国家队", "社保养老"}
    # 卖出风险：hits 里有、但最新一期已不在 holds 里 → 该票已被减持/退出（滞后警示）
    _sold = set()
    if mode == "hold":
        _hd = {str(h.get("code") or "") for h in (src.get("holds") or [])}
        _sold = {str(h.get("code") or "") for h in (src.get("hits") or [])
                 if str(h.get("code") or "") and str(h.get("code")) not in _hd}
    out_hits = []
    for c6, hs in by_code.items():
        if not c6:
            continue
        recent = (list(hs) if mode in ("hold", "triple")
                  else [h for h in hs if int(h.get("days_ago") or 999) <= notice_days])
        kinds = {str(h.get("kind") or "") for h in recent}
        if mode == "triple" and notice_days > 0:
            # 用户 2026-09-19 需求①：在"三机构同时持有（未退出）"基础上，再要求
            # **近 noticeDays 天内有买入动作**（回测 D30：胜率 70%/T+10 +3.32% 最优）。
            # 注：必须同时满足"当前交易日未退出"——holds 本身即未减持快照 ✓
            _fresh = {str(h0.get("kind") or "") for h0 in (src.get("hits") or [])
                      if str(h0.get("code") or "") == c6
                      and int(h0.get("days_ago") or 999) <= notice_days}
            if not _fresh:
                continue
            kinds = kinds | _fresh
        ok = need.issubset(kinds) if require_both else bool(kinds & need)
        if not ok:
            continue
        if mode == "hold":
            best = max(recent, key=lambda h: h.get("ratio") or 0)
            _detail = "、".join("%s%s(持仓%.2f%%,%d天前披露)" % (
                h.get("kind"), h.get("state") or "不变", h.get("ratio") or 0,
                h.get("days_ago") or 0)
                for h in sorted(recent, key=lambda x: -(x.get("ratio") or 0))[:3])
            _head = "★超级权限(level%d,未卖出)：%s" % (level, "+".join(sorted(kinds & need)))
        else:
            best = max(recent, key=lambda h: h.get("score") or 0)
            _detail = "、".join("%s %+.1f%%(%d天前披露)" % (
                h.get("kind"), h.get("chg_ratio") or 0, h.get("days_ago") or 0)
                for h in sorted(recent, key=lambda x: -(x.get("score") or 0))[:3])
            _head = "★超级权限(level%d)：%s 近%d天同时买入" % (
                level, "+".join(sorted(kinds & need)), notice_days)
        row = dict(best)
        row["secid"] = ("sh" if c6[:1] in "569" else "sz") + c6
        row["level"] = level
        row["mode"] = mode
        row["superKinds"] = sorted(kinds & need)
        row["reason"] = _head + "（" + _detail + "）"
        if c6 in _sold:
            row["soldRisk"] = "⚠️最新一期已减持/退出（披露滞后，可能已卖出）"
        out_hits.append(row)
    out_hits.sort(key=lambda h: -(h.get("score") or 0))
    scored = [((h.get("secid") or ""), h.get("score") or 95) for h in out_hits]
    out = {"as_of": src.get("as_of") or ctx.asof, "n": len(by_code),
           "superDirectHits": out_hits, "hits": out_hits,
           "level": level, "requireBoth": require_both, "noticeDays": notice_days,
           "mode": mode, "n_sold_risk": len(_sold & {str(h.get("code")) for h in out_hits}),
           "rows": src.get("rows") or [],
           "scored": scored or (src.get("scored") or []),
           "source": ("★超级权限(level=%d,未卖出即可)：国家队+社保 同时持有未减持" % level
                      if mode == "hold" else
                      "★超级权限(level=%d)：国家队+社保 近%d天双买入" % (level, notice_days))}
    ctx.stage(node.id, out)
    if out_hits:
        for h in out_hits[:10]:
            ctx.notes.append("[%s] ★ 超级权限(level%d) %s(%s) %s" % (
                node.id, level, h.get("name"), h.get("code"), h.get("reason")))
        ctx.notes.append("[%s] ★ 超级权限命中 %d 只 → 直达生成订单（跳过三重拦截）"
                         % (node.id, len(out_hits)))
    else:
        ctx.notes.append("[%s] 超级权限(level%d)：0 命中（检查 %d 只，noticeDays=%d，"
                         "requireBoth=%s）" % (node.id, level, len(by_code),
                                               notice_days, require_both))
    return out


@register("main_force_stage")
def _main_force_stage_node(ctx, node, inputs):
    """主力行为分阶段识别：建仓 / 拉升 / 洗盘 / 出货（2026-09-19 用户需求）。

    补齐此前只有「主力建仓」（inst_buy_recent 十大流通股东）的缺口，形成完整生命周期：
        建仓 BUILD → 拉升 PULL → 洗盘 WASH → 出货 DUMP
    与 Kotlin `MainForceStageNode` 及 `smalltools/signals/main_force.py::detect()` **同口径同阈值**
    （单一事实源在 main_force.py，Kotlin 侧为其移植）。

    config：sourceNode=n_direction、topN=120。
    输出：{as_of, n, n_tagged, counts{BUILD/PULL/WASH/DUMP/NONE},
           rows:[…+ mfStage/mfConf/mfReasons 标注], source}。
    下游用法：WASH/BUILD 加分；PULL 提示追高风险。
    ⚠️ DUMP 不要一律一票否决（2026-09-25 回测 smalltools/flow/mf_dump_backtest.py：
    DUMP 组 fwd5 +0.81% 优于基线，低位缓跌放量 fwd10 +1.41% 是反弹前兆）；
    仅「高位 chg20>=20 + 放量滞涨 conf>=0.8」才剔除（fwd5 -3.12%、下跌概率 68.6%）。
    """
    cfg = dict(node.config or {})
    src = ctx.get(cfg.get("sourceNode") or "n_direction")
    if not isinstance(src, dict) or not src.get("rows"):
        src = _upstream_rows(inputs, ("n_direction",)) or {"rows": []}
    src = src if isinstance(src, dict) else {"rows": []}
    top_n = int(cfg.get("topN", 120) or 120)
    rows = list(src.get("rows") or [])[:top_n]
    asof = getattr(ctx, "asof", "") or ""

    try:
        from signals import main_force as _MF # noqa: PLC0415
        store = _asof_store(asof)
    except Exception as e:                 # noqa: BLE001
        out = {"as_of": asof, "n": 0, "n_tagged": 0, "counts": {}, "rows": rows,
               "source": "主力行为识别(不可用: %s)" % e}
        ctx.stage(node.id, out)
        return out

    counts = {}
    n_tag = 0
    for r in rows:
        secid = r.get("secid") or ""
        if not secid:
            c6 = str(r.get("code") or "")
            if len(c6) == 6 and c6.isdigit():
                secid = ("sh" if c6[0] == "6" else "sz") + c6
            else:
                continue
        ent = store.get(secid) or {}
        snaps = (ent.get("snaps") or [])[-120:]
        if len(snaps) < 25:
            continue
        try:
            res = _MF.detect(snaps)
        except Exception:                  # noqa: BLE001
            continue
        r["mfStage"] = res["stage"]
        r["mfConf"] = res["conf"]
        r["mfReasons"] = res["reasons"]
        counts[res["stage"]] = counts.get(res["stage"], 0) + 1
        if res["stage"] != "NONE":
            n_tag += 1
    out = {"as_of": asof, "n": len(rows), "n_tagged": n_tag, "counts": counts,
           "rows": rows, "source": "主力行为识别(建仓/拉升/洗盘/出货)"}
    ctx.stage(node.id, out)
    return out


@register("main_force_continuity")
def _main_force_continuity_node(ctx, node, inputs):
    """主力连续性二次过滤（2026-10-12 用户需求）：中线独有。

    对上游候选逐只票，用近 `windowDays` 天日 K 滑窗调 `_main_force.detect()`，
    要求最近 `minStableDays` 天主力阶段持续 ∈ {BUILD, PULL}（建仓/拉升未中断），
    剔除阶段抖动（频繁 DUMP/NONE）或已转弱的票。默认软降权（与 d5_gate/smart_money_filter
    一致，不硬删），避免误删好票。与 `main_force_stage` 同源（_main_force.detect 单一事实源）。

    config：sourceNode=n_smart、windowDays=8、minStableDays=3、veto=false、penalty=0、
            stableStages=BUILD,PULL。
    """
    cfg = dict(node.config or {})
    src = ctx.get(cfg.get("sourceNode") or "n_mf_stage")
    if not isinstance(src, dict) or not src.get("rows"):
        src = _upstream_rows(inputs, ("n_mf_stage", "n_smart", "n_direction")) or {"rows": []}
    src = src if isinstance(src, dict) else {"rows": []}
    rows = list(src.get("rows") or [])
    asof = getattr(ctx, "asof", "") or ""
    window = int(cfg.get("windowDays", 8) or 8)
    min_stable = int(cfg.get("minStableDays", 3) or 3)
    veto = str(cfg.get("veto", "false")).lower() in ("1", "true", "yes")
    penalty = float(cfg.get("penalty", 0) or 0)
    stable_set = set(str(cfg.get("stableStages", "BUILD,PULL")).split(",")) or {"BUILD", "PULL"}

    try:
        from signals import main_force as _MF # noqa: PLC0415
        store = _asof_store(asof)
    except Exception as e:                 # noqa: BLE001
        out = {"as_of": asof, "n": len(rows), "kept": len(rows), "removed": 0,
               "rows": rows, "source": "主力连续性二次过滤(不可用:%s)" % e}
        ctx.stage(node.id, out)
        return out

    kept, removed = [], 0
    for r in rows:
        secid = r.get("secid") or ""
        if not secid:
            c6 = str(r.get("code") or "")
            if len(c6) == 6 and c6.isdigit():
                secid = ("sh" if c6[0] == "6" else "sz") + c6
            else:
                kept.append(r); continue
        snaps = (store.get(secid) or {}).get("snaps") or []
        n = len(snaps)
        if n < 25:
            kept.append(r); continue   # 数据不足不剔除
        stable = True
        for back in range(0, min_stable):
            end = n - 1 - back
            if end < 24:
                break
            sub = snaps[max(0, end - 119): end + 1]
            try:
                res = _MF.detect(sub)
            except Exception:           # noqa: BLE001
                break
            if res["stage"] not in stable_set:
                stable = False
                break
        if stable:
            kept.append(r)
        else:
            removed += 1
            if not veto and penalty:
                r["score"] = (r.get("score") or 0) - penalty
                kept.append(r)
    out = {"as_of": asof, "n": len(rows), "kept": len(kept), "removed": removed,
           "rows": kept,
           "source": "主力连续性二次过滤(窗口%d天/稳定%d天%s)" % (window, min_stable, "硬剔除" if veto else "软降权")}
    ctx.stage(node.id, out)
    return out


@register("oversold_relax")
def _oversold_relax_node(ctx, node, inputs):
    """超跌反转 + 政策维稳 → **冷板块放宽闸门**（2026-09-21 用户思路，万科A 案例）。

    用户逻辑（已量化，见 `smalltools/signals/oversold_relax.py`）：
        C1 超跌    连跌 ≥8 天 **或** 近 10 日累计 ≤ -12%
        C2 反转形态 锤子 / **刺穿线** / 早晨之星 / 看涨吞没
        C3 缩量    量比 ≤ 0.85（下跌末端抛压枯竭）
        C4 维稳环境 指数近 20 日 ≤ -3%（越弱 → 政策"拉一把"动机越强）
    四者同时满足 → 该票**豁免板块闸门**（冷板块也放行），并打 `relax` 标记。

    config：sourceNode=n_direction、topN=120。
    输出：{as_of, n, n_relax, rows:[…+ relax/relaxPattern/relaxReasons]}
    下游用法：命中票的 `mfStage`/板块闸门判定应放宽；可在 generate_orders 前加权。
    """
    cfg = dict(node.config or {})
    src = ctx.get(cfg.get("sourceNode") or "n_direction")
    if not isinstance(src, dict) or not src.get("rows"):
        src = _upstream_rows(inputs, ("n_direction",)) or {"rows": []}
    src = src if isinstance(src, dict) else {"rows": []}
    top_n = int(cfg.get("topN", 120) or 120)
    rows = list(src.get("rows") or [])[:top_n]
    asof = getattr(ctx, "asof", "") or ""

    try:
        from signals import oversold_relax as OR # noqa: PLC0415
    except Exception as e:                    # noqa: BLE001
        out = {"as_of": asof, "n": 0, "n_relax": 0, "rows": rows,
               "source": "超跌反转放宽(不可用: %s)" % e}
        ctx.stage(node.id, out)
        return out

    n_relax = 0
    for r in rows:
        secid = r.get("secid") or ""
        if not secid:
            c6 = str(r.get("code") or "")
            if len(c6) == 6 and c6.isdigit():
                secid = ("sh" if c6[0] == "6" else "sz") + c6
            else:
                continue
        try:
            res = OR.evaluate(secid, asof)
        except Exception:                     # noqa: BLE001
            continue
        r["relax"] = bool(res.get("relax"))
        r["relaxPattern"] = res.get("pattern") or ""
        r["relaxReasons"] = res.get("reasons") or []
        r["relaxConds"] = res.get("conditions") or {}
        if r["relax"]:
            n_relax += 1
    out = {"as_of": asof, "n": len(rows), "n_relax": n_relax, "rows": rows,
           "source": "超跌反转+政策维稳放宽(连跌/累计跌幅 + 锤子/刺穿/晨星/吞没 + 缩量 + 指数弱)"}
    ctx.stage(node.id, out)
    return out


@register("inst_buy_recent")
def _inst_buy_recent_node(ctx, node, inputs):
    """月内机构买入检测（2026-09-17 用户需求，详见模块注释）。

    config：sourceNode=n_inst_pool（检测范围=三周期+ETF扫描+ETFtop5+实仓全池）、
      topN=80（在线检测上限，实仓必检）、noticeDays=35、endDays=130。
    输出：{as_of, n, hits/instBuyHits:[{code,name,holder,kind,chg_num,chg_ratio,
      end_date,notice_date,days_ago,score}], rows:[…+instBuy 标注], scored,
      source}。scored 供 generate_orders 保送（score=身份权重+增持幅度）。"""
    cfg = dict(node.config or {})
    src = ctx.get(cfg.get("sourceNode") or "n_inst_pool")
    if not isinstance(src, dict) or not src.get("rows"):
        src = _upstream_rows(inputs, ("n_inst_pool",)) or {"rows": []}
    src = src if isinstance(src, dict) else {"rows": []}
    import datetime as _dt
    today = _dt.date.today()
    today_s = today.strftime("%Y%m%d")
    top_n = int(cfg.get("topN", 80) or 80)
    notice_days = int(cfg.get("noticeDays", 35) or 35)
    end_days = int(cfg.get("endDays", 130) or 130)

    rows = list(src.get("rows") or [])
    queue = [r for r in rows if "实仓" in (r.get("from") or "")] + \
            [r for r in rows if "实仓" not in (r.get("from") or "")]
    queue = queue[:top_n]
    cache = {}
    hits, holds = [], []
    for r in queue:
        c6 = str(r.get("code") or "")
        if not (len(c6) == 6 and c6.isdigit()):
            continue
        recs = _ibr_holders(c6, today_s, cache)
        if recs:
            hs, exs, hds = _ibr_check(c6, r.get("name") or "", recs, today,
                                      notice_days, end_days)
            hits.extend(hs)
            holds.extend(hds)
            for e in exs:
                ctx.notes.append(
                    "[%s] ⚠ [月内机构买入] %s(%s) %s·%s 曾增持但已退出最新一期"
                    "十大流通股东（%s 后消失），不作保送"
                    % (node.id, e["name"], e["code"], e["kind"],
                       e["holder"], e["end_date"]))
    by_code = {}
    for h in hits:
        by_code.setdefault(h["code"], []).append(h)
    for h in hits:
        h["reason"] = "月内机构买入保送(%s·%s %+.1f%%)" % (
            h["kind"], h["holder"], h["chg_ratio"])
    out_rows = []
    for r in rows:
        row = dict(r)
        hs = by_code.get(str(row.get("code") or "")) or []
        if hs:
            h0 = max(hs, key=lambda x: x["score"])
            row["instBuy"] = "🚨 %s·%s %+.1f%%(%d天前披露)" % (
                h0["kind"], h0["holder"], h0["chg_ratio"], h0["days_ago"])
            row["instBuyHits"] = len(hs)
        out_rows.append(row)
    scored = []
    for c6, hs in by_code.items():
        h0 = max(hs, key=lambda x: x["score"])
        secid = ("sh" if c6[:1] in "569" else "sz") + c6
        scored.append((secid, h0["score"]))
    scored.sort(key=lambda x: -x[1])
    out = {"as_of": ctx.asof, "n": len(rows), "n_check": len(queue),
           "hits": hits, "instBuyHits": hits, "rows": out_rows, "scored": scored,
           "n_hit_codes": len(by_code),
           # 2026-09-19：holds = 「最新一期仍持有且未减持」（用户"没卖出就能买"口径）
           "holds": holds, "holdHits": holds,
           "n_hold_codes": len({h["code"] for h in holds}),
           "source": "月内机构买入检测(国家队/社保/大基金/公募/险资/QFII/北向 增持)"}
    ctx.stage(node.id, out)
    if hits:
        for h in hits[:10]:
            ctx.notes.append("[%s] 🚨 [月内机构买入] %s(%s) %s·%s 增持%+.1f%%（%s披露，%d天前）"
                             % (node.id, h["name"], h["code"], h["kind"], h["holder"],
                                h["chg_ratio"], h["notice_date"], h["days_ago"]))
        ctx.notes.append("[%s] 🚨 月内机构买入命中 %d 只 / 检测 %d 只（命中票保送 %s，"
                         "是否买入由买入订单 node 最终操作决定）"
                         % (node.id, len(by_code), len(queue), node.id.replace("n_inst_buy", "n_orders")))
    else:
        ctx.notes.append("[%s] 月内机构买入检测: 0 命中（检测 %d 只，noticeDays=%d）"
                         % (node.id, len(queue), notice_days))
    return out


# ──────────────────────────────────────────────────────────────────────────
# 主力建仓 + 机构资金 直达命中 精选（2026-09-27 用户需求）
#   聚合 instBuyHits / ffDirectHits / efDirectHits / superDirectHits，
#   按「未来5交易日正增长(fwd5>0)概率」重排，掐 ≤maxHoldings。
#   依据近一年回溯(2025-08~2026-08, 无未来函数)：
#     机构增持 fwd5胜53%(基线49%) >> 大阳线45%(噪声) ≈ WASH47%；BUILD 51%(略胜)
#   → 权重 super>instBuy>ffDirect>efDirect；同源自按 recency(就近优先)，
#     机构增持不按增持幅度堆权(实测幅度与收益反向)。
# ──────────────────────────────────────────────────────────────────────────
_MF_FOCUS_W = {"super": 1000, "instBuy": 900, "ffDirect": 800, "efDirect": 500, "cyc": 700}


def _mf_focus_raw(h):
    """单条直达命中 → 原始权重分（与 _mf_focus_rank 同口径，供归一化/聚合用）。"""
    src = h.get("source")
    w = _MF_FOCUS_W.get(src, 300)
    d = h.get("days_ago")
    rec = 0.0
    if d is not None:
        try:
            rec = max(0.0, 30.0 - float(d)) / 30.0
        except (TypeError, ValueError):
            rec = 0.0
    # 机构增持不按增持幅度堆权(幅度与收益反向)；其余源保留 score 作微调
    extra = 0.0 if src == "instBuy" else float(h.get("score") or 0.0)
    return w + rec * 50.0 + extra


def _mf_focus_rank(hits):
    """hits: [{code,name,source,score,days_ago,...}] → 按 fwd5>0 概率降序。"""
    scored = []
    for h in hits:
        src = h.get("source")
        w = _MF_FOCUS_W.get(src, 300)
        d = h.get("days_ago")
        rec = 0.0
        if d is not None:
            try:
                rec = max(0.0, 30.0 - float(d)) / 30.0
            except (TypeError, ValueError):
                rec = 0.0
        # 机构增持不按增持幅度堆权(幅度与收益反向)；其余源保留 score 作微调
        extra = 0.0 if src == "instBuy" else float(h.get("score") or 0.0)
        s = w + rec * 50.0 + extra
        scored.append((s, h))
    scored.sort(key=lambda x: -x[0])
    return [h for _, h in scored]


@register("mf_focus_consolidate")
def _mf_focus_consolidate_node(ctx, node, inputs):
    """主力建仓+机构资金 加权节点（2026-09-27 重构：由「捷径 gate」改为「权重叠加」）。

    设计（用户需求）：不单独掐 top3 保送，而是把主力建仓/机构资金信号折算成
    mfFocusScore(0~100)，**叠加**到上游 composite scored 上，流进所有下游 node
    （趋势/形态/VPA/祖训/smart…）与最终 generate_orders，让既有排序自然吸收。
    命中率是否更好见 smalltools/flow/mf_weight_backtest.py 对照。

    config：maxHoldings=3(仅展示段用)、lambda=20(权重强度)、
            sourceNode=n_merge(上游 composite scored 来源)。
    聚合：n_inst_buy→instBuyHits、n_super→superDirectHits、
          n_ff_level→ffDirectHits、n_etf_flow→efDirectHits；并扫描所有 stageOutputs 兜底。
    输出：scored[(secid, score)]（boosted，供下游）、mfFocusScore{secid:0~100}、
          hits/mfFocusHits（按 mfFocusScore 排序的 topN，仅供 UI「主力建仓精选」展示）。"""
    cfg = dict(node.config or {})
    topn = int(cfg.get("maxHoldings", 3) or 3)
    lam = float(cfg.get("lambda", 20) or 20)
    up = cfg.get("sourceNode") or "n_merge"

    src_map = {
        "n_inst_buy": ("instBuyHits", "instBuy"),
        "n_super": ("superDirectHits", "super"),
        "n_ff_level": ("ffDirectHits", "ffDirect"),
        "n_etf_flow": ("efDirectHits", "efDirect"),
    }
    hits = []
    raw_by = {}      # secid -> 原始权重分（取该票最佳信号）

    def add_from(stage_key, field, source):
        s = ctx.get(stage_key)
        if not isinstance(s, dict):
            return
        for h in (s.get(field) or []):
            h = dict(h)
            h["source"] = source
            hits.append(h)
            raw = _mf_focus_raw(h)
            code = str(h.get("code") or "")
            sid = h.get("secid") or (("sh" if code[:1] in "569" else "sz") + code if code else "")
            if sid:
                raw_by[sid] = max(raw_by.get(sid, 0.0), raw)

    for sk, (fld, src) in src_map.items():
        add_from(sk, fld, src)
    if hasattr(ctx, "stages"):
        for sk, s in (getattr(ctx, "stages") or {}).items():
            if not isinstance(s, dict) or sk in src_map:
                continue
            for fld, src in (("instBuyHits", "instBuy"), ("superDirectHits", "super"),
                             ("ffDirectHits", "ffDirect"), ("efDirectHits", "efDirect")):
                if fld in s:
                    add_from(sk, fld, src)

    # 2026-09-27 周期股低位+吸筹 埋伏：并入直达信号（boost）+ 进精选主流
    try:
        _cyc = _cyc_ambush_core(ctx)
        for h in (_cyc.get("cycHits") or []):
            h = dict(h)
            h["source"] = "cyc"
            hits.append(h)
            raw = _mf_focus_raw(h)
            sid = h.get("secid") or (("sh" if str(h.get("code") or "")[:1] in "569" else "sz") + str(h.get("code") or ""))
            if sid:
                raw_by[sid] = max(raw_by.get(sid, 0.0), raw)
        _cyc_scored = _cyc.get("scored") or []
    except Exception as e:  # noqa: BLE001
        ctx.notes.append("[%s] ⚠️ 周期埋伏并入失败：%s" % (node.id, e))
        _cyc_scored = []

    # 归一化到 0~100（raw 约 500~1100，避免压过其他信号）
    mf_score = {sid: max(0.0, min(100.0, (raw - 500.0) / 6.0)) for sid, raw in raw_by.items()}

    # 上游 composite；存在则加权叠加，否则以 mf_score 自构 scored
    up_scored = None
    if up and up != node.id:
        v = ctx.get(up)
        if isinstance(v, list):
            up_scored = v
        elif isinstance(v, dict):
            up_scored = v.get("scored") or v.get("hits")
    # 周期埋伏候选折入精选主流（让未进入 n_merge 的周期股也获得精选机会）
    if up_scored is None:
        up_scored = []
    _seen = set()
    for it in up_scored:
        if isinstance(it, (list, tuple)) and len(it) >= 1:
            _seen.add(str(it[0]))
        elif isinstance(it, dict) and "secid" in it:
            _seen.add(str(it["secid"]))
    for c, s in _cyc_scored:
        if str(c) not in _seen:
            up_scored.append((str(c), float(s)))
            _seen.add(str(c))
    if up_scored:
        scored = []
        for item in up_scored:
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                cid, sc = item[0], float(item[1] or 0)
            elif isinstance(item, dict) and "secid" in item:
                cid, sc = item["secid"], float(item.get("score") or 0)
            else:
                continue
            scored.append((cid, sc + lam * mf_score.get(cid, 0.0)))
    else:
        scored = [(sid, 100.0 + m) for sid, m in mf_score.items()]

    ranked = _mf_focus_rank(hits)
    top = ranked[:topn]
    out = {
        "n": len(hits), "n_ranked": len(ranked),
        "scored": scored, "mfFocusScore": mf_score,
        "hits": top, "mfFocusHits": top,
        "lambda": lam, "sourceNode": up,
        "source": "主力建仓+机构资金 加权叠加(λ=%.0f)→流进所有下游 node" % lam,
    }
    ctx.stage(node.id, out)
    if top:
        ctx.notes.append("[%s] 🎯 主力建仓+机构资金加权命中 %d 只(展示top%d): %s" % (
            node.id, len(hits), len(top),
            "、".join("%s(%s)" % (h.get("name", ""), h.get("source")) for h in top)))
    else:
        ctx.notes.append("[%s] 主力建仓+机构资金: 0 命中（无直达信号）" % node.id)
    return out


@register("swap_weak", "position_merge")
def _swap_and_merge(ctx, node, inputs):
    return ctx.orders


# ──────────────────────────────────────────────────────────────────────────
# ETF 低位低吸（etf_dip usecase · 与 APK EtfDipNodes.kt 同源）
# ──────────────────────────────────────────────────────────────────────────
# 规则/参数全部在 app/src/main/assets/usecases/etf_dip_pipeline.xml（单一事实源），
# 本实现与 APK EtfDipNodes.kt 逐行同构（sma/rsi 对齐 smalltools/screen/etf_buy.py）。
# 数据 = ctx.cache（smalltools/_etf_cache.json：13 只 ETF + sh000300 前复权日K）。

def _etf_sma(vals, n):
    out, acc, q = [], 0.0, []
    for v in vals:
        acc += v
        q.append(v)
        if len(q) > n:
            acc -= q.pop(0)
        out.append(acc / len(q))
    return out


def _etf_kdj(closes, highs, lows, n=9):
    """KDJ(9,3,3) 末值 → (K, D, J)。"""
    k = d = 50.0
    for i in range(len(closes)):
        lo = min(lows[max(0, i - n + 1):i + 1])
        hi = max(highs[max(0, i - n + 1):i + 1])
        rsv = 50.0 if hi <= lo else (closes[i] - lo) / (hi - lo) * 100.0
        k = 2.0 / 3.0 * k + 1.0 / 3.0 * rsv
        d = 2.0 / 3.0 * d + 1.0 / 3.0 * k
    return k, d, 3.0 * k - 2.0 * d


def _etf_rsi(vals, n=6):
    out = [50.0]
    gains, losses = [], []
    for i in range(1, len(vals)):
        ch = vals[i] - vals[i - 1]
        gains.append(max(ch, 0.0))
        losses.append(max(-ch, 0.0))
        if len(gains) > n:
            gains.pop(0)
            losses.pop(0)
        ag = sum(gains) / len(gains)
        al = sum(losses) / len(losses)
        out.append(100.0 if al == 0 else 100 - 100 / (1 + ag / al))
    return out


# ── 技术假设摘要（2026-09-10 双端同源）────────────────────────────────────
# 与 APK `strategy/analysis/TechTags.kt` 逐行同口径，同时对齐
# smalltools/signals/technicals.py 的 rich_tag 命名。ETF 行 / 三周期选股结果表共用。
def _etf_ema(vals, n):
    """EMA 序列（种子取首值），与 APK TechTags.emaSeries 同口径。"""
    if not vals:
        return []
    k = 2.0 / (n + 1)
    out = [vals[0]]
    for i in range(1, len(vals)):
        out.append(vals[i] * k + out[-1] * (1 - k))
    return out


def _etf_parabolic_sar(highs, lows, closes):
    """Wilder 抛物线 SAR（step=0.02 max=0.2），与 APK TechTags.parabolicSar 同口径。"""
    n = len(closes)
    sar = [None] * n
    if n < 3:
        return sar
    if closes[1] >= closes[0]:
        trend_up, ep = True, highs[1]
    else:
        trend_up, ep = False, lows[1]
    af = 0.02
    sar[0] = lows[0] if trend_up else highs[0]
    for i in range(1, n):
        base = sar[i - 1] if sar[i - 1] is not None else (lows[i - 1] if trend_up else highs[i - 1])
        s = base + af * (ep - base)
        if trend_up:
            s = min(s, lows[i - 1])
            if i >= 2:
                s = min(s, lows[i - 2])
        else:
            s = max(s, highs[i - 1])
            if i >= 2:
                s = max(s, highs[i - 2])
        if trend_up and lows[i] < s:
            sar[i], trend_up, ep, af = ep, False, lows[i], 0.02
        elif (not trend_up) and highs[i] > s:
            sar[i], trend_up, ep, af = ep, True, highs[i], 0.02
        else:
            sar[i] = s
            if trend_up and highs[i] > ep:
                ep, af = highs[i], min(af + 0.02, 0.2)
            elif (not trend_up) and lows[i] < ep:
                ep, af = lows[i], min(af + 0.02, 0.2)
    return sar


def _etf_sar_text(closes, highs, lows):
    """SAR 摘要：刚翻红 / 红↑N / 刚翻绿N天 / 绿↓N（与 APK TechTags.sarText 同口径）。"""
    n = len(closes)
    if n < 3:
        return ""
    sar = _etf_parabolic_sar(highs, lows, closes)
    i = n - 1
    while i >= 0 and sar[i] is None:
        i -= 1
    if i < 0:
        return ""
    last_up = closes[i] >= sar[i]
    bars, flip = 0, None
    j = i
    while j >= 0 and sar[j] is not None:
        up = closes[j] >= sar[j]
        if up == last_up:
            bars += 1
            j -= 1
        else:
            flip = "UP" if up else "DOWN"
            break
    if last_up and flip == "UP" and 1 <= bars <= 3:
        return "刚翻红"
    if last_up:
        return "红↑%d" % bars
    if flip == "DOWN" and 1 <= bars <= 3:
        return "刚翻绿%d天" % bars
    return "绿↓%d" % bars


def _etf_macd_text(closes):
    """MACD(12,26,9) 摘要：金叉 / 死叉 / 红绿柱收窄-扩大（与 APK TechTags.macdText 同口径）。"""
    if len(closes) < 26:
        return ""
    dif = _etf_ema(closes, 12)
    dea = _etf_ema(dif, 9)
    hist = dif[-1] - dea[-1]
    prev = (dif[-2] - dea[-2]) if len(dif) > 1 else hist
    if prev <= 0 and hist > 0:
        return "金叉"
    if prev >= 0 and hist < 0:
        return "死叉"
    color = "红柱" if hist >= 0 else "绿柱"
    trend = "收窄" if abs(hist) < abs(prev) else "扩大"
    return color + trend


def _etf_obv_text(closes, vols):
    """OBV(20日均线)方向：OBV上行 / OBV下行；数据不足返回 None（与 APK TechTags.obvText 同口径）。"""
    if len(closes) < 21:
        return None
    obv = [0.0]
    for i in range(1, len(closes)):
        if closes[i] > closes[i - 1]:
            obv.append(obv[-1] + vols[i])
        elif closes[i] < closes[i - 1]:
            obv.append(obv[-1] - vols[i])
        else:
            obv.append(obv[-1])
    obv20 = sum(obv[-20:]) / 20.0
    if obv20 == 0:
        return None
    return "OBV上行" if obv[-1] >= obv20 else "OBV下行"


# ══════════════════════════════════════════════════════════════════
# 多理论投票止损（2026-09-12 新增；参考《设置止损线.txt》六理论）
# 与 APK StopLossVoteNode.kt 同口径：六路各自给止损价 → 取最保守（最高）者，
# 再叠加「动量收紧」上浮与「棘轮」只上移不下移。
# ══════════════════════════════════════════════════════════════════

# 周期 → (ATR 倍数, 移动止盈回撤%, 趋势均线, 固定比例止损%, 最高价参考窗口)
_STOP_PROFILE = {
    "SHORT": (2.0, 6.0, 20, 8.0, 20),
    "MID": (2.5, 8.0, 60, 10.0, 40),
    "LONG": (3.0, 12.0, 120, 15.0, 60),
}


def _atr(snaps, n=14):
    """Wilder ATR(n)（绝对值，单位同价格）；样本不足返回 None。"""
    if len(snaps) < n + 1:
        return None
    trs = []
    for i in range(1, len(snaps)):
        h = float(snaps[i].get("high") or 0)
        l = float(snaps[i].get("low") or 0)
        pc = float(snaps[i - 1].get("close") or 0)
        if not (h and l and pc):
            continue
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    if len(trs) < n:
        return None
    atr = sum(trs[:n]) / n
    for tr in trs[n:]:
        atr = (atr * (n - 1) + tr) / n
    return atr


def _stop_loss_vote(snaps, period="SHORT", entry=0.0, highest=0.0,
                    prev_stop=0.0, market_state="OSCILLATION"):
    """六理论投票 → 最终止损价（取最保守，即六路中最高的那个）。

    ① ATR 吊灯：最高价 − k×ATR(14)（超短 k=1.5 … 长线 k=3.0）
    ② 结构止损：信号 K 线低点（近 10 日最低 low，近似"起涨那根 K 的低点"）
    ③ 趋势止损：跌破周期均线（超短/短 MA20、中 MA60、长 MA120）
    ④ 风险预算：入场价 ×(1 − 固定止损%)；弱市(BEARISH)固定比例 ×0.7 收紧
    ⑤ 移动止盈：最高价 ×(1 − 回撤%)（超短 4% … 长线 12%）
    ⑥ 动量收紧：MACD 死叉 / SAR 刚翻绿或绿↓ / OBV 下行 → 最终止损上浮 1.5%
    棘轮：prev_stop 更高时取 prev_stop（只上移，永不下移）。

    返回 {"stop","stopPct","spacePct","broken","action","theory":{名:价},
          "momentum","votes","surge"}；样本不足返回 stop=0 的骨架。
    """
    out = {"stop": 0.0, "stopPct": 0.0, "spacePct": 0.0, "broken": False,
           "action": "", "theory": {}, "momentum": "", "votes": 0, "surge": 0.0}
    n = len(snaps or [])
    if n < 25:
        return out
    try:
        closes = [float(s.get("close") or 0) for s in snaps]
        highs = [float(s.get("high") or 0) for s in snaps]
        lows = [float(s.get("low") or 0) for s in snaps]
        vols = [float(s.get("volume") or 0) for s in snaps]
    except (TypeError, ValueError):
        return out
    px = closes[-1]
    if not px:
        return out

    key = str(period or "SHORT").upper()
    prof = _STOP_PROFILE.get(key, _STOP_PROFILE["SHORT"])
    k, trail, ma_win, fixed_pct, hi_win = prof
    if str(market_state or "").upper() == "BEARISH":
        fixed_pct *= 0.7                       # 弱市：固定比例止损收紧 30%
    top = max(highest or 0.0, max(highs[-hi_win:]))

    cand = {}
    atr = _atr(snaps, 14)
    if atr:
        cand["①ATR吊灯"] = top - k * atr
    cand["②结构低点"] = min(lows[-10:])
    ma = _idiom_ma(closes, ma_win, n - 1)
    if ma:
        cand["③趋势MA%d" % ma_win] = ma
    cand["④固定比例"] = (entry or px) * (1 - fixed_pct / 100.0)
    cand["⑤移动止盈"] = top * (1 - trail / 100.0)

    macd_t = _etf_macd_text(closes) if len(closes) >= 26 else ""
    sar_t = _etf_sar_text(closes, highs, lows)
    obv_t = _etf_obv_text(closes, vols) or ""
    weak = (macd_t == "死叉") or sar_t.startswith("刚翻绿") \
        or sar_t.startswith("绿↓") or obv_t == "OBV下行"

    stop = max(cand.values())
    if weak:
        stop *= 1.015
    if prev_stop and prev_stop > 0:
        stop = max(stop, prev_stop)

    action = max(cand, key=lambda x: cand[x])
    if px <= stop:
        action = "已破位→清仓"
    out.update({
        "stop": round(stop, 3), "stopPct": round((stop / px - 1) * 100, 2),
        "spacePct": round((px / stop - 1) * 100, 2) if stop > 0 else 0.0,
        "broken": px <= stop, "action": action,
        "theory": {kk: round(vv, 3) for kk, vv in cand.items()},
        "momentum": (("动量转弱⚠️ " if weak else "动量仍强✅ ") +
                     " ".join([x for x in (macd_t, sar_t, obv_t) if x])).strip(),
        "votes": len(cand),
        "surge": round((px / max(stop, 1e-9) - 1) * 100, 2) if stop > 0 else 0.0,
    })
    return out


@register("stop_loss_vote")
def _stop_loss_vote_node(ctx, node, inputs):
    """多理论投票止损节点（实仓 / ETF 两用）。

    输入优先级（同一节点可复用）：
      ① ETF：`n_etf_signal`/`n_etf_exit` 的 {as_of, rows[]}（rows 里带 code）；
      ② 实仓：`ctx.get("n_rh_eval")` 或 `ctx.real_holdings`（[{code, cost/entry, shares}]）；
      ③ 打分链 `n_ai`/`n_idiom`/`n_ancestral`（仅算不落地，用于给候选附止损参考）。
    config：target=auto|etf|holding|picks、period=SHORT|MID|LONG（缺省取 ctx.adaptive）、
      marketState=auto、trailUp=true（棘轮）、sourceNode=上游节点 id（target=picks 时可指定）。

    输出：与输入同形的 dict，每行附 stop/stopPct/broken/action/momentum/surge，
    并 stage 到本节点 id（pipeline 固定 n_stopvote / n_etf_stop / n_rh_stop）。
    """
    cfg = dict(node.config or {})
    period = str(cfg.get("period") or (ctx.adaptive or {}).get("period") or "SHORT").upper()
    mkt = str(cfg.get("marketState") or "").upper()
    if not mkt or mkt == "AUTO":
        mkt = str((ctx.adaptive or {}).get("marketState")
                  or (ctx.market or {}).get("state")
                  or (ctx.stage_outputs.get("n_market") or {}).get("state")
                  or ctx.direction or "OSCILLATION").upper()
    ratchet = str(cfg.get("trailUp", "true")).lower() in ("1", "true", "yes", "on")
    cache = ctx.cache or {}

    def _feed(code, entry=0.0, prev=0.0):
        ent = cache.get(code) or {}
        snaps = ent.get("snaps") or []
        hi = float(ent.get("highest") or 0)
        return _stop_loss_vote(snaps, period=period, entry=entry, highest=hi,
                               prev_stop=(prev if ratchet else 0.0), market_state=mkt)

    # ⓪ 个股清单（ETF 全行业扫描 / ETF 持股 top5 的输出行）—— target=picks
    #    优先用行内嵌的 `bars`（上游节点打包的近期K线），否则回退 ctx.cache[code]。
    if str(cfg.get("target") or "").lower() == "picks":
        data = None
        src_id = cfg.get("sourceNode")
        if src_id:
            data = ctx.get(src_id)
        if not isinstance(data, dict):
            data = _upstream_rows(
                inputs, ("n_industry_scan", "n_holdings_top5", "n_holdings_rank"))
        if not isinstance(data, dict):
            for k in ("n_industry_scan", "n_holdings_top5", "n_holdings_rank"):
                if isinstance(ctx.get(k), dict) and (ctx.get(k) or {}).get("rows"):
                    data = ctx.get(k)
                    break
        data = data if isinstance(data, dict) else {}
        rows = []
        priced = 0
        for r in (data.get("rows") or []):
            code = str(r.get("code") or r.get("secid") or "")
            bars = r.get("bars")
            entry = float(r.get("entry") or r.get("cost") or 0)
            prev = float(r.get("stop") or 0)
            if isinstance(bars, list) and len(bars) >= 25:
                v = _stop_loss_vote(bars, period=period, entry=entry, highest=0.0,
                                    prev_stop=(prev if ratchet else 0.0), market_state=mkt)
            else:
                v = _feed(code, entry, prev)
            row = dict(r)
            row.pop("bars", None)
            row.update({"stop": v["stop"], "stopPct": v["stopPct"],
                        "spacePct": v["spacePct"], "broken": v["broken"],
                        "stopAction": v["action"], "momentum": v["momentum"],
                        "surge": v["surge"], "stopTheory": v["theory"]})
            if v["stop"]:
                priced += 1
            rows.append(row)
        out = dict(data)
        out.update({"as_of": data.get("as_of") or ctx.asof, "period": period,
                    "marketState": mkt, "rows": rows, "priced": priced,
                    "n_broken": sum(1 for r in rows if r.get("broken")),
                    "stop_vote": "period=%s k=%s trail=%s%% ma=MA%s market=%s" % (
                        period, _STOP_PROFILE.get(period, _STOP_PROFILE["SHORT"])[0],
                        _STOP_PROFILE.get(period, _STOP_PROFILE["SHORT"])[1],
                        _STOP_PROFILE.get(period, _STOP_PROFILE["SHORT"])[2], mkt)})
        ctx.stage(node.id, out)
        ctx.notes.append("[%s] 🛑 止损投票(个股 %s): %d 只定价 / %d 只 · %d 只已破位"
                         % (node.id, period, priced, len(rows), out["n_broken"]))
        return out

    # ① ETF 行（sourceNode / 上游输入优先，兼容 etf_dip 与 etf_pure_screen 两种上游）
    sig = ctx.get(cfg.get("sourceNode")) if cfg.get("sourceNode") else None
    if not (isinstance(sig, dict) and sig.get("rows")):
        sig = _upstream_rows(inputs, ("n_etf_signal", "n_pure_screen", "n_etf_gate"))
    if not (isinstance(sig, dict) and sig.get("rows")):
        sig = ctx.get("n_etf_signal") or ctx.get("n_etf_exit") or ctx.get("n_etf_gate")
    if isinstance(sig, dict) and sig.get("rows"):
        rows = []
        for r in sig["rows"]:
            code = str(r.get("code") or r.get("secid") or "")
            v = _feed(code, float(r.get("cost") or 0), float(r.get("stop") or 0))
            row = dict(r)
            row.update({"stop": v["stop"], "stopPct": v["stopPct"],
                        "broken": v["broken"], "stopAction": v["action"],
                        "momentum": v["momentum"], "surge": v["surge"]})
            rows.append(row)
        out = dict(sig)
        out["rows"] = rows
        out["as_of"] = sig.get("as_of") or ctx.asof
        out["period"] = period
        out["marketState"] = mkt
        out["stop_vote"] = "period=%s k=%s trail=%s%% ma=MA%s market=%s" % (
            period, _STOP_PROFILE.get(period, _STOP_PROFILE["SHORT"])[0],
            _STOP_PROFILE.get(period, _STOP_PROFILE["SHORT"])[1],
            _STOP_PROFILE.get(period, _STOP_PROFILE["SHORT"])[2], mkt)
        n_stop = sum(1 for r in rows if r.get("stop"))
        n_brk = sum(1 for r in rows if r.get("broken"))
        ctx.stage(node.id, out)
        ctx.notes.append("[%s] 🛑 止损投票(%s): %d 只定价 · %d 只已破位"
                         % (node.id, period, n_stop, n_brk))
        return out

    # ② 实仓持仓
    holds = ctx.get("n_rh_eval")
    if not isinstance(holds, list):
        holds = (getattr(ctx, "real_holdings", None)
                 or (ctx.market or {}).get("holdings") or [])
    if holds and isinstance(holds[0], dict):
        rows = []
        for h in holds:
            code = str(h.get("code") or h.get("secid") or "")
            v = _feed(code, float(h.get("cost") or h.get("entry") or 0),
                      float(h.get("stop") or 0))
            row = dict(h)
            row.update({"stop": v["stop"], "stopPct": v["stopPct"],
                        "broken": v["broken"], "stopAction": v["action"],
                        "momentum": v["momentum"], "surge": v["surge"]})
            rows.append(row)
        out = {"as_of": ctx.asof, "period": period, "marketState": mkt,
               "holdings": rows,
               "n_broken": sum(1 for r in rows if r.get("broken"))}
        ctx.stage(node.id, out)
        ctx.notes.append("[%s] 🛑 止损投票(实仓 %s): %d 只 · %d 只已破位"
                         % (node.id, period, len(rows), out["n_broken"]))
        return out

    # ③ 打分链兜底（只算不落地）
    scored = ctx.get("n_ai") or ctx.get("n_idiom") or ctx.get("n_ancestral") or []
    rows = []
    for cid, _sc in scored[:20]:
        v = _feed(cid)
        if v["stop"]:
            rows.append({"code": cid, "stop": v["stop"], "stopPct": v["stopPct"],
                         "broken": v["broken"], "stopAction": v["action"],
                         "momentum": v["momentum"]})
    out = {"as_of": ctx.asof, "period": period, "marketState": mkt, "holdings": rows}
    ctx.stage(node.id, out)
    ctx.notes.append("[%s] 🛑 止损投票(参考 %s): %d 只" % (node.id, period, len(rows)))
    return out


def _etf_kline_desc(closes, i):
    """跌后K形态摘要（±1.5% 分界：大阳/小阳/小阴/大阴），与 APK TechTags.klineDesc 同口径。"""
    chg = (closes[i] / closes[i - 1] - 1) * 100 if i >= 1 and closes[i - 1] > 0 else 0.0
    if chg >= 1.5:
        size = "大阳"
    elif chg > 0:
        size = "小阳"
    elif chg >= -1.5:
        size = "小阴"
    else:
        size = "大阴"
    down, j = 0, i
    while j > 0 and closes[j] < closes[j - 1]:
        down += 1
        j -= 1
    if down >= 1:
        return "连跌%d·%s" % (down, size)
    down_ex, k = 0, i - 1
    while k > 0 and closes[k] < closes[k - 1]:
        down_ex += 1
        k -= 1
    return "跌%d后%s" % (down_ex, size) if down_ex >= 1 else "今日%s" % size


@register("etf_gate")
def _etf_gate(ctx, node, inputs):
    """阶段1：沪深300 结构多头门控 close>MA20>MA60（大盘不弱才出手）。"""
    cfg = node.config
    idx = cfg.get("indexCode", "sh000300")
    fast = int(cfg.get("maFast", 20))
    slow = int(cfg.get("maSlow", 60))
    mn = int(cfg.get("minSnapshots", 60))
    snaps = (ctx.cache or {}).get(idx, {}).get("snaps", [])
    if len(snaps) < mn:
        avail = bool(ctx.cache)
        note = ("本地无 ETF 行情缓存(etf_cache.json)，请先推送/同步行情" if not avail
                else "%s 数据不足(%d 根 < %d)" % (idx, len(snaps), mn))
        ctx.notes.append("[%s] %s" % (node.id, note))
        return {"ok": False, "available": avail, "date": "", "note": note}
    closes = [s["close"] for s in snaps]
    mf, ms = _etf_sma(closes, fast), _etf_sma(closes, slow)
    # 2026-09-09 修复：门控只看【最新交易日】是否 close>MA20>MA60（与 APK
    # EtfGateNode、_etf_buy.apply_gate 口径一致）。原回溯会显示历史多头日
    # （如 2026-07-01）并在空头行情误报"可低吸"。
    j = len(snaps) - 1
    if j >= slow and closes[j] > mf[j] > ms[j]:
        note = "沪深300 close(%.0f)>MA%d(%.0f)>MA%d(%.0f)" % (closes[j], fast, mf[j], slow, ms[j])
        return {"ok": True, "date": snaps[j]["date"], "note": note, "available": True, "state": "bull"}
    last = snaps[-1]["date"] if snaps else ""
    # 2026-09-09 三态化：非多头 ≠ 一律"空头"（可能均线纠缠），按实际排列给标签（与 APK EtfGateNode 同步）
    if j >= slow:
        if closes[j] < mf[j] < ms[j]:
            note = "沪深300 空头排列 close(%.0f)<MA%d(%.0f)<MA%d(%.0f)" % (closes[j], fast, mf[j], slow, ms[j])
            return {"ok": False, "date": last, "note": note, "available": True, "state": "bear"}
        note = "沪深300 均线纠缠（未呈多头排列）MA%d(%.0f) MA%d(%.0f)" % (fast, mf[j], slow, ms[j])
        return {"ok": False, "date": last, "note": note, "available": True, "state": "mixed"}
    return {"ok": False, "date": last,
            "note": "沪深300 数据不足(<%d 根)，门控无法判定" % slow, "available": True, "state": "mixed"}


def _etf_trend_label(snaps):
    """ETF 趋势图列（2026-09-10）：经典K线形态匹配 → 『↑上涨·早晨之星 / →中性 / ↓下跌·三乌鸦』。

    口径与 DAG 选股表的趋势图列完全一致（_trend_match_3way），形态库＝
    assets/trend_charts/index.html；APK 侧对应 TrendClassGate + CandlePatternDetector。
    """
    try:
        if not snaps or len(snaps) < 30:
            return "—"
        m = _trend_match_3way(snaps)
        lab = m.get("label") or "中性"
        nm = m.get("bull") or m.get("bear") or ""
        arrow = {"上涨": "↑", "下跌": "↓"}.get(lab, "→")
        return "%s%s%s" % (arrow, lab, ("·" + nm) if nm else "")
    except Exception:  # noqa: BLE001
        return "—"


@register("etf_dip_signal")
def _etf_dip_signal(ctx, node, inputs):
    """阶段2：dip_buy v0.3 低吸扫描（参数取自 XML config，与 APK EtfDipSignalNode 同构）。"""
    cfg = node.config

    def f(key, dflt):
        return float(cfg.get(key, dflt))

    dd_lo = f("ddLo", -25.0)
    dd_hi = f("ddHi", -12.0)
    rsi_max = f("rsiMax", 30.0)
    req_above = cfg.get("above250", "true").lower() == "true"
    req_up = cfg.get("upCloseOrRsiTurn", "true").lower() == "true"
    req_notnew = cfg.get("notNew5", "true").lower() == "true"
    dd_win = int(cfg.get("ddWin", 60))
    ma_year = int(cfg.get("maYear", 250))
    min_snaps = int(cfg.get("minSnapshots", 900))
    watch_dd = f("watchDdMax", -8.0)
    watch_rsi = f("watchRsiMax", 45.0)
    cache = ctx.cache or {}
    if not cache:
        ctx.notes.append("[%s] 本地无 ETF 行情缓存" % node.id)
        raise RuntimeError("本地无 ETF 行情缓存(etf_cache.json)，请先推送/同步行情")
    gate_ok = bool((ctx.stage_outputs.get("n_etf_gate") or {}).get("ok"))
    rows, as_of = [], None
    for code, ent in cache.items():
        if code.startswith(("sh000", "sz399")):
            continue  # 指数（sh000300 门控）不入池
        snaps = ent.get("snaps") or []
        if len(snaps) < min_snaps:
            continue
        closes = [s["close"] for s in snaps]
        opens = [s["open"] for s in snaps]
        highs = [float(s.get("high") or s["close"]) for s in snaps]
        lows = [float(s.get("low") or s["close"]) for s in snaps]
        vols = [float(s.get("volume") or 0) for s in snaps]
        dates = [s["date"] for s in snaps]
        i = len(closes) - 1
        if i < max(ma_year, dd_win):
            continue
        c = closes[i]
        ma_y = _etf_sma(closes, ma_year)[i]
        r6 = _etf_rsi(closes, 6)
        r6v = r6[i]
        r6p = r6[i - 1] if i >= 1 else r6v
        run = closes[max(0, i - dd_win + 1):i + 1]
        dd60 = (c / max(run) - 1.0) * 100.0
        above = c > ma_y
        up = c > opens[i]
        turn = r6v > r6p
        not_new5 = c > min(closes[max(0, i - 5):i])
        dip_ok = (dd_lo <= dd60 <= dd_hi and r6v < rsi_max
                  and (above if req_above else True)
                  and ((up or turn) if req_up else True)
                  and (not_new5 if req_notnew else True))
        watch_ok = (not dip_ok) and dd60 <= watch_dd and r6v < watch_rsi and above
        row = {"code": code, "name": ent.get("name", code), "date": dates[i],
               "close": round(c, 3), "dd60": round(dd60, 2), "rsi6": round(r6v, 1),
               "above250": above, "up_close": up, "rsi_turn": turn, "not_new5": not_new5,
               "gate": gate_ok, "dip": (dip_ok or watch_ok) and gate_ok,
               "dip_ok": dip_ok, "watch_ok": watch_ok,
               # 2026-09-10 技术假设摘要列（与 APK EtfDipNodes · TechTags 同口径）
               "sar": _etf_sar_text(closes, highs, lows),
               "macd": _etf_macd_text(closes),
               "obv": _etf_obv_text(closes, vols) or "OBV走平",
               "kline": _etf_kline_desc(closes, i),
               "trend": _etf_trend_label(snaps)}
        rows.append(row)
        if as_of is None or dates[i] > as_of:
            as_of = dates[i]
    ctx.notes.append("[%s] ETF 扫描完成 %d 只（数据截至 %s）" % (node.id, len(rows), as_of))
    return {"as_of": as_of, "rows": rows}


def _etf_dip_score(r):
    """ETF 低吸质量分 0~100（2026-10-27，与 APK `EtfExitPolicyNode.dipScore` 同口径）。

    回撤深度30 + RSI6 25 + 非5日新低15 + 当日收阳10 + RSI拐头10 + 领涨10 + 埋伏共振15。
    用途：把「一屏几十只低吸」压成每日 3 只强信号 + 5 只观察。
    """
    s = 0.0
    dd = float(r.get("dd60") or 0.0)
    if dd <= -20:
        s += 30
    elif dd <= -16:
        s += 24
    elif dd <= -12:
        s += 18
    elif dd <= -8:
        s += 8
    r6 = float(r.get("rsi6") or 50.0)
    if r6 < 20:
        s += 25
    elif r6 < 25:
        s += 20
    elif r6 < 30:
        s += 14
    elif r6 < 40:
        s += 6
    if r.get("not_new5"):
        s += 15
    if r.get("up_close"):
        s += 10
    if r.get("rsi_turn"):
        s += 10
    if r.get("lead"):
        s += 10
    if r.get("ambush_match"):
        s += 15
    return min(100.0, s)


@register("etf_exit_policy")
def _etf_exit_policy(ctx, node, inputs):
    """阶段3：离场参数 + 发布口径打包（tp/sl/hold/topN 取自 XML）。
    2026-10-11：消费埋伏三信号（n_sector_ambush / n_etf_ambush / n_cyclical_ambush 的 rows），
    与 ETF 低吸候选做「持仓代码重叠 / 板块名」匹配，命中则标记 ambush_match 并优先排序。
    2026-10-27：加低吸质量分 + 分档（topApproach 3 / topWatch 5 / minScore 55）——
    用户反馈「每天可低吸的太多了」，改成只输出真正值得做的几只。"""
    import datetime as _dt
    import re as _re
    cfg = node.config
    # 2026-10-27：默认出场改 +6%/-3%（原 +2%/-6% 胜率高但期望为负，见 _etf_fund_stat 扫描）
    tp = float(cfg.get("tp", 6.0))
    sl = float(cfg.get("sl", -3.0))
    hold = int(cfg.get("hold", 30))
    top_a = int(cfg.get("topApproach", 3))
    top_w = int(cfg.get("topWatch", 5))
    min_score = float(cfg.get("minScore", 55.0))
    gate = ctx.stage_outputs.get("n_etf_gate") or {}
    sig = ctx.stage_outputs.get("n_etf_signal") or {}
    rows = sig.get("rows") or []

    # ── 埋伏三信号代码/板块集 ──
    ambush_codes, ambush_sectors = set(), set()
    for stage in ("n_sector_ambush", "n_etf_ambush", "n_cyclical_ambush"):
        jo = ctx.stage_outputs.get(stage)
        if not jo:
            continue
        for r in (jo.get("rows") or []):
            c = _re.sub(r"^(sh|sz|bj)", "", str(r.get("code", "")))
            if c:
                ambush_codes.add(c)
            sec = r.get("sector", "")
            if sec:
                ambush_sectors.add(sec)

    # ── ETF code → 重仓代码（data/etf_holdings.json）──
    etf_holds = {}
    d = _etf_holdings_data()
    if d:
        for f in (d.get("funds") or []):
            code = _re.sub(r"^(sh|sz|bj)", "", str(f.get("code", "")))
            holds = []
            for t in (f.get("top") or []):
                c = _re.sub(r"^(sh|sz|bj)", "", str(t.get("code", "")))
                if c:
                    holds.append(c)
            if code:
                etf_holds[code] = holds

    def ambush_hit(r):
        code = _re.sub(r"^(sh|sz|bj)", "", str(r.get("code", "")))
        holds = etf_holds.get(code) or []
        n = sum(1 for h in holds if h in ambush_codes)
        if n > 0:
            return True, n
        name = r.get("name", "")
        if any(s and s in name for s in ambush_sectors):
            return True, 1
        return False, 0

    appr, watch = [], []
    for r in rows:
        if ambush_codes or ambush_sectors:
            hit, n = ambush_hit(r)
            if hit:
                r["ambush_match"] = True
                r["ambush_hits"] = n
        if r.get("dip"):
            appr.append(r)
        elif r.get("watch_ok"):
            watch.append(r)
    # 埋伏命中优先（同档再按 dd60 升序）
    appr.sort(key=lambda r: (not r.get("ambush_match", False), r.get("dd60", 0.0)))
    watch.sort(key=lambda r: (not r.get("ambush_match", False), r.get("dd60", 0.0)))
    default_text = ("v0.3 dip_buy: 距60日高回撤-25%~-12% + RSI6小于30 + 年线上方"
                    " + 收阳/RSI拐头 + 非5日新低 + 沪深300结构多头门控(参数见 etf_dip_pipeline.xml)")
    # 2026-10-27：质量分 + 分档（与 APK EtfExitPolicyNode.dipScore 同口径）
    for r in appr:
        r["tier"] = "buy"
        r["dip_score"] = round(_etf_dip_score(r), 1)
    for r in watch:
        r["tier"] = "watch"
        r["dip_score"] = round(_etf_dip_score(r), 1)
    strong = [r for r in appr if r.get("dip_score", 0.0) >= min_score]
    strong.sort(key=lambda r: -r.get("dip_score", 0.0))
    weak = [r for r in appr if r.get("dip_score", 0.0) < min_score] + watch
    weak.sort(key=lambda r: -r.get("dip_score", 0.0))
    ctx.notes.append("[%s] 低吸分档：强信号 %d 只→取 %d；观察 %d 只→取 %d（minScore=%.0f）"
                     % (node.id, len(strong), min(top_a, len(strong)),
                        len(weak), min(top_w, len(weak)), min_score))
    return {"generated_at": _dt.date.today().isoformat(), "as_of": sig.get("as_of", ""),
            "gate": gate, "signal_today": strong[:top_a], "approach": weak[:top_w],
            "strategy": cfg.get("strategyText") or default_text,
            "exit": {"tp": tp, "sl": sl, "hold": hold}}


# ──────────────────────────────────────────────────────────────────────────
# 恐慌日抄底 dip_buy（超短线周期专用，规则参数取自 dip_buy_pipeline.xml，双端同源）
# 统计支撑: AutoQuant/backtest_logs/_dip_rebound_report.md（2015~2026-09-07）
# ──────────────────────────────────────────────────────────────────────────
def _dip_row_at(ctx, snaps):
    """定位 asof（回放）或数据最后一天（实盘）的下标。"""
    if not snaps:
        return -1
    if ctx.asof:
        dts = [s["date"] for s in snaps]
        if ctx.asof in dts:
            return dts.index(ctx.asof)
    return len(snaps) - 1


@register("dip_market_gate")
def _dip_market_gate(ctx, node, inputs):
    """大盘买点闸（2026-12-26 改版）：三类买点任一成立即放行抄底——
    ① 恐慌性买点（跌停家数 TOP3+成倍 / 全池跌幅 TOP3+成倍）
    ② 左侧共振买点（四指数连续3日不创新低+收阳止跌）
    ③ 右侧确认买点（左侧后5日内上证中阳>=1% + 多数指数放量>=1.2倍）
    单一事实源 smalltools/market/buy_point_signal.py；APK 镜像 BuyPointGate.kt。
    """
    asof = getattr(ctx, "asof", None)
    store = ctx.cache or {}
    if not store:
        try:
            from kline import kline_store as KS
            store = KS.load_store()
        except Exception:  # noqa: BLE001
            store = {}
    try:
        from market import buy_point_signal as BPS
        state = BPS.evaluate(store=store, asof=asof)
    except Exception as exc:  # noqa: BLE001
        note = "买点判定失败:%s" % str(exc)[:80]
        ctx.notes.append("[%s] %s" % (node.id, note))
        return {"ok": False, "date": "", "streak": 0, "fired": [], "note": note,
                "label": "无数据", "types": [], "points": {}}
    ok = bool(state.get("any_ok"))
    label = state.get("label") or "无买点"
    types = state.get("types") or []
    note = state.get("note") or label
    ctx.notes.append("[%s] 大盘买点闸:%s | %s" % (node.id, "触发 " + label if ok else "未触发", note))
    return {"ok": ok, "date": state.get("date") or "", "streak": 0, "fired": types,
            "note": note, "label": label, "types": types,
            "points": {"panic": state.get("panic") or {},
                       "left": state.get("left") or {},
                       "right": state.get("right") or {}}}


@register("dip_stock_signal")
def _dip_stock_signal(ctx, node, inputs):
    """热门跌透龙头扫描（恐慌日才执行）：
    前期热门(近60日涨幅前 hotRatio)∩自身连跌≥streakDown∩连跌段跌幅≥-deepDrop∩缩量 → 低吸候选。
    只做热门跌透龙头、不碰冷门（回溯统计：冷门连跌股 H1-H3 胜率仅 43-52%）。"""
    cfg = node.config
    gate = ctx.stage_outputs.get("n_dip_gate") or {}
    if not gate.get("ok"):
        ctx.notes.append("[%s] 大盘无恐慌/深度回调信号(门控关闭)，跳过抄底扫描" % node.id)
        return {"as_of": gate.get("date", ""), "gate": gate, "rows": [], "scanned": 0}
    hot_days = int(cfg.get("ret60Days", 60))
    hot_ratio = float(cfg.get("hotRatio", 0.35))
    # 2026-10-14 "热门"判据：
    #   momentum(默认) = 近 hot_days 日涨幅前 hot_ratio（原口径；但深跌票按定义排最后，永不合格）
    #   activity       = 近20日平均成交额前 hot_ratio（资金关注度高=热门票，跌深了仍合格）
    #   sector         = 所属行业在热门板块榜内（hotSectorNodes 提供）
    hot_mode = cfg.get("hotMode", "momentum")
    hot_sectors = cfg.get("hotSectorNodes", "") or ""
    # 2026-10-14 扫描池：all=全池；hot=只扫「ETF持仓 ∪ 近一年热门板块」池
    # （data/hot_sector_pool.json，见 smalltools/data/hot_sector_pool.py）。
    # 目的：既不错过东山精密这类"无ETF持有的热门板块超跌票"，又不扩到全市场增加负担。
    scan_pool = cfg.get("scanPool", "all")
    hot_pool = None
    if scan_pool == "hot":
        try:
            from tools.data.hot_sector_pool import load_pool
            hot_pool = load_pool()
        except Exception:
            hot_pool = None
    streak_req = int(cfg.get("streakDown", 3))
    deep = float(cfg.get("deepDrop", -6.0))          # deepDrop 为负
    vol_shrink = float(cfg.get("volShrink", 0.9))
    # 2026-10-14：连跌≥streakNoShrink 时**不再要求缩量**（支持「连跌9天 或 连跌8天且缩量」）；
    # 0=不启用（仍按原逻辑：必须缩量）
    streak_no_shrink = int(cfg.get("streakNoShrink", 0))
    # 2026-10-14 超跌档：连跌≥altStreak 且 连跌段跌幅≥altDrop 且 RSI6≤altRsiMax 且 WR10≥altWrMin
    # 即可入选（不必死守连跌天数）。用于抓住「连跌4-6天但跌得深+已超卖」的票
    # （如光迅科技连跌6天/-12.6%、东山精密连跌4天/-18.4%，均不满足连跌8/9但已超跌超卖）。
    alt_streak = int(cfg.get("altStreak", 0))
    alt_drop = float(cfg.get("altDrop", 12.0))
    alt_rsi = float(cfg.get("altRsiMax", 25.0))
    alt_wr = float(cfg.get("altWrMin", 80.0))
    min_snaps = int(cfg.get("minSnapshots", 120))
    top_n = int(cfg.get("topN", 6))
    cache = ctx.cache or {}
    asof = None
    scan = []
    for code, ent in cache.items():
        if code.startswith(("sh000", "sz399")):
            continue  # 指数不入池
        if hot_pool is not None and str(code)[-6:] not in hot_pool:
            continue  # 只扫热门池（ETF持有 ∪ 热门板块）
        snaps = ent.get("snaps") or []
        if len(snaps) < min_snaps:
            continue
        i = _dip_row_at(ctx, snaps)
        if i < hot_days or not snaps[i].get("close"):
            continue
        c0 = snaps[i - hot_days]["close"]
        if not c0:
            continue
        ret60 = (snaps[i]["close"] / c0 - 1) * 100
        # 近20日平均成交额（"资金关注度"代理，用于 activity 热门判据）
        amt20 = 0.0
        w20 = snaps[max(0, i - 19):i + 1]
        if w20:
            amt20 = sum((x.get("volume") or 0) * (x.get("close") or 0) for x in w20) / len(w20)
        scan.append((code, ent, snaps, i, ret60, amt20))
        if asof is None or snaps[i]["date"] > asof:
            asof = snaps[i]["date"]
    if not scan:
        ctx.notes.append("[%s] 股票池为空(数据不足)" % node.id)
        return {"as_of": asof, "gate": gate, "rows": [], "scanned": 0}
    # 热门排序：activity=成交额关注度，m/sector=涨幅
    if hot_mode == "activity":
        scan.sort(key=lambda x: x[5], reverse=True)
        hot_key = "成交额关注度"
    else:
        scan.sort(key=lambda x: x[4], reverse=True)
        hot_key = "近%d日涨幅" % hot_days
    n_hot = max(1, int(len(scan) * hot_ratio))
    rows = []
    for code, ent, snaps, i, ret60, amt20 in scan[:n_hot]:
        chgs = [x.get("changePct") for x in snaps[max(0, i - 14):i + 1]]
        chgs = [c for c in chgs if c is not None]
        streak = 0
        for c in reversed(chgs):
            if c < 0:
                streak += 1
            elif abs(c) < 0.01:
                # 2026-10-14：平盘/停牌日(0.00%)不打断连跌（跳过），否则连跌天数被严重低估
                # （如光迅科技 09-28/09-29/10-08 均 0.00%，导致连跌被切成 2 天）
                continue
            else:
                break
        if streak < streak_req:
            continue
        ck = snaps[i]["close"]
        ck0 = snaps[i - streak]["close"]
        if not ck or not ck0:
            continue
        drop_pct = (ck0 / ck - 1.0) * 100.0          # 连跌段累计跌幅(正=跌了多少)
        if drop_pct < -deep:                         # 跌得不够深，继续观察
            continue
        # ── 超跌档指标：连跌段内 RSI6 / WR10 ──
        rsi6 = wr10 = None
        if alt_streak > 0:
            w = snaps[max(0, i - 20):i + 1]
            cl = [x.get("close") for x in w]
            if len(cl) >= 7:
                up = dn = 0.0
                for k in range(len(cl) - 6, len(cl)):
                    if cl[k] and cl[k - 1]:
                        d = cl[k] - cl[k - 1]
                        if d > 0:
                            up += d
                        else:
                            dn -= d
                if up + dn > 0:
                    rsi6 = up / (up + dn) * 100
            if len(w) >= 10:
                hh = max([x.get("high") or 0 for x in w[-10:]])
                ll = min([x.get("low") or 1e18 for x in w[-10:]])
                if hh > ll:
                    wr10 = (hh - ck) / (hh - ll) * 100
        # 缩量检查：连跌期均量 vs 更早基线均量（无量能字段时放行）
        def _avg_vol(lo, hi):
            vs = [snaps[j].get("volume") or 0 for j in range(max(0, lo), min(hi, len(snaps)))]
            vs = [v for v in vs if v]
            return (sum(vs) / len(vs)) if vs else None
        vr = None
        base_lo, base_hi = i - streak - 10, i - streak + 1
        v_rec = _avg_vol(i - streak + 1, i + 1)
        v_base = _avg_vol(base_lo, base_hi)
        if v_rec and v_base:
            vr = v_rec / v_base
        # 连跌足够深(streak>=streakNoShrink)时免除缩量要求
        need_shrink = not (streak_no_shrink > 0 and streak >= streak_no_shrink)
        shrink_ok = (vr is None) or (not need_shrink) or (vr <= vol_shrink)
        # 主条件：连跌达标 + 缩量达标
        main_ok = streak >= streak_req and shrink_ok
        # 超跌档：连跌≥altStreak + 段跌≥altDrop + RSI6超卖 + WR超卖（不看缩量）
        alt_ok = (alt_streak > 0 and streak >= alt_streak and drop_pct >= alt_drop
                  and rsi6 is not None and rsi6 <= alt_rsi
                  and wr10 is not None and wr10 >= alt_wr)
        if not (main_ok or alt_ok):
            continue
        # ── 2026-11-07 右侧结构确认闸门（用户口径：不要左侧抄底，只做确定性右侧）──
        # 右侧结构定义：收盘已站上 5 日线（短期趋势翻多）且当日由跌转涨（反弹已启动）。
        # 仅满足「跌透超卖」但仍在左侧创新低的票，一律剔除并标注禁止抄底——
        # 真正恐慌日几乎所有票都在左侧，故恐慌日几乎不出候选（符合"千万不要抄底"）。
        ma5 = None
        if i >= 4 and all(snaps[j].get("close") for j in range(i - 4, i + 1)):
            ma5 = sum(snaps[j]["close"] for j in range(i - 4, i + 1)) / 5.0
        last_chg = snaps[i].get("changePct") or 0.0
        # 2026-11-14 修 bug：原判据要求「当日涨幅 > 0」，但本节点只在「今日仍在连跌(streak>=streakReq)」
        #   时才会走到这里（streak 把今日 changePct<0 计入），两者互斥 → rightSide **恒为 False**，
        #   抄底链因此永远 0 候选。改为「收盘站上 MA5 且今日接近止跌(跌幅<1%)」，作为**软标记**（不硬剔除）。
        right_side = bool(ma5 and ck > ma5 and last_chg > -1.0)
        row = {"code": code, "name": ent.get("name", code),
               "date": snaps[i]["date"], "close": round(ck, 2),
               "ret60": round(ret60, 2), "streak": streak,
               "drop_pct": round(drop_pct, 2), "vr": round(vr, 2) if vr else None,
               "rightSide": right_side}
        rows.append(row)
    # 2026-11-14 回测口径（smalltools/dip/dip_right_side_bt.py，2018 起 25909 个超跌事件）：
    #   左侧(不确认) 5日 +1.58%/胜52.7%/破低73.3%，右侧(收盘>MA5且翻红) 仅 +1.16%/50.8% → **硬剔除左侧反而更差**。
    # 因此 rightSide 改为**软标记**：只做展示与优先排序，不再剔除左侧标的。
    left_cnt = sum(1 for r in rows if not r["rightSide"])
    right_cnt = len(rows) - left_cnt
    rows.sort(key=lambda r: (0 if r["rightSide"] else 1, -r["drop_pct"], -r["ret60"]))
    top = rows[:top_n]
    ctx.notes.append("[%s] 热门池%d只(前%.0f%% %d只,按%s) 跌透龙头%d只 → 右侧确认%d只/左侧%d只(仅标记不剔除) → top%d" %
                     (node.id, len(scan), hot_ratio * 100, n_hot, len(scan),
                      len(rows), right_cnt, left_cnt, len(top)))
    return {"as_of": asof, "gate": gate, "rows": top, "scanned": n_hot,
            "rightSideCount": right_cnt, "leftDropped": left_cnt}


@register("dip_exit_policy")
def _dip_exit_policy(ctx, node, inputs):
    """抄底离场参数 + 发布口径打包（tp/sl/hold 取自 XML config）。"""
    import datetime as _dt
    cfg = node.config
    sig = ctx.stage_outputs.get("n_dip_signal") or {}
    rows = sig.get("rows") or []
    default_text = ("恐慌日抄底 dip_buy: 上证/科创50 连跌>=3且5日跌>=4%(或5日<=-6%、或当日恐慌大跌) 收盘后"
                    " → 买前期热门(前60日涨幅前35%)∩自身连跌>=3∩缩量的跌透龙头；持<=3日 tp+4%/sl-2.5%")
    return {"generated_at": _dt.date.today().isoformat(),
            "as_of": sig.get("as_of", ""), "gate": sig.get("gate") or {},
            "signal_today": rows, "scanned": sig.get("scanned", 0),
            "strategy": cfg.get("strategyText") or default_text,
            "exit": {"tp": float(cfg.get("tp", 4.0)), "sl": float(cfg.get("sl", -2.5)),
                     "hold": int(cfg.get("hold", 3))}}


# ──────────────────────────────────────────────────────────────────────────
# UseCase 执行器
# ──────────────────────────────────────────────────────────────────────────
def _eval_if(cond, ctx):
    """if 条件：${n_market_direction}.direction == 'BULLISH' 形式。"""
    if not cond:
        return True
    try:
        lhs, rhs = cond.split("==")
    except ValueError:
        return True
    rhs = rhs.strip().strip("'\"")
    lhs = lhs.strip()
    # 兼容 ${node}.field（花括号外带字段）与 ${node.field}（字段在花括号内）两种写法
    if lhs.startswith("${") and "}" in lhs:
        close = lhs.rfind("}")
        var = (lhs[2:close] + lhs[close + 1:]).strip().lstrip(".")
        node_id, _, field = var.partition(".")
        node_id = node_id.strip()
        field = (field or "").strip() or None
        val = ctx.stage_outputs.get(node_id) or ctx.market
        if isinstance(val, dict) and field:
            # 2026-10-25 兜底：历史归档/播种数据里 n_market_direction 可能只有 state 没有
            # direction，按 direction↔state 互认，避免「取不到就回退 ctx.direction=UNKNOWN」。
            actual = val.get(field)
            if actual in (None, "") and field == "direction":
                actual = val.get("state")
            if actual in (None, ""):
                actual = ctx.direction
        else:
            actual = ctx.direction
        return str(actual).strip().upper() == rhs.strip().upper()
    return True


class UseCaseRunner:
    """单个 usecase 的执行器：按 `<steps>` 顺序跑各 pipeline，共享同一 Ctx。

    与 APK `UseCaseLoader.run()` 对齐：ctx.stage_outputs 以 node_id 为键跨 pipeline
    传递，支持 seed_stage_outputs 预置上游结果、overrides 无侵入调参；
    `run(with_stages=True)` 额外返回每个节点的中间输出供逐节点归因诊断。
    """

    def __init__(self, usecase_id, cache=None, asof=None, all_dates=None,
                 date_to_idx=None, period="short", overrides=None,
                 seed_stage_outputs=None):
        """overrides: {module: {param: value}} —— 拟合实验时覆盖 XML node config，
        不改 XML 文件即可调参（None 或空 dict 表示不覆盖）。

        seed_stage_outputs（2026-10-25 新增）：预置 stage_outputs —— 与 APK
        `UseCaseLoader.run(..., seedStageOutputs=)` 同口径。用于「先跑 common 公共研判，
        再把 n_market_direction / n_pool / n_adaptive 播种给 *_period_usecase」的调用方式；
        不播种则三态步骤的 `if="${n_market_direction}.direction == ..."` 全部不满足 →
        一条 pipeline 都不跑（返回 0 只但表面 success）。
        """
        self.usecase_id = usecase_id
        self.period = period
        self.overrides = overrides or {}
        self.ctx = Ctx(cache=cache, asof=asof, all_dates=all_dates,
                       date_to_idx=date_to_idx)
        if seed_stage_outputs:
            self.ctx.stage_outputs.update(dict(seed_stage_outputs))
            # 播种 n_market_direction 时同步 ctx.direction（APK 端 seedStageOutputs 同口径）：
            # 否则本 runner 的 ctx.direction 仍是 UNKNOWN，节点内部按方向分支的实现会走错档。
            _md = self.ctx.stage_outputs.get("n_market_direction")
            if isinstance(_md, dict):
                _d = _md.get("direction") or _md.get("state")
                if _d:
                    self.ctx.direction = str(_d).strip().upper()
                    self.ctx.market.setdefault("state", self.ctx.direction)
            self.ctx.market = self.ctx.market or {}
        if cache is not None and not all_dates:
            ds = sorted({d for e in cache.values()
                         for s in e.get("snaps", []) for d in [s["date"]]})
            self.ctx.all_dates = ds
            self.ctx.date_to_idx = {d: i for i, d in enumerate(ds)}

    def run(self, usecase=None, with_stages=False):
        u = usecase or load_usecase(self.usecase_id)
        self.ctx.adaptive["period"] = self.period
        # 2026-11-01：把 usecase 的 <config> 注入 ctx，供四相链按「周期 x 三态」取参数。
        # 9 个 usecase 共用同一条 phase_select 结构，只有 config 不同（结构唯一才好回溯）。
        try:
            self.ctx.usecase_cfg = dict(u.get("config") or {})
        except Exception:
            self.ctx.usecase_cfg = {}
        _t_uc = time.time()
        _n_pl = 0
        _dag("■ UseCase 开始: %s (period=%s, asof=%s, steps=%d, 预置stage=%d)"
             % (self.usecase_id, self.period, self.ctx.asof, len(u["steps"]),
                len(self.ctx.stage_outputs)))
        # 2026-09-28 涨停/跌停密度「变盘信号」：每条 usecase 启动即算一次，写入共享 ctx，
        # 因此**每一个 *.xml pipeline 都自动吃到**（无需逐个 XML 加节点）。limit_stats 节点
        # 也存在（供 APK / 显式引用），此处 eager 计算保证覆盖面绝对完整。
        try:
            _ls = _st("stats.limit_stats").signal_from_cache(self.ctx.cache, self.ctx.asof)
            if _ls:
                self.ctx.limit_stats = _ls
                self.ctx.market.setdefault("limit_stats", _ls)
                self.ctx.stage("n_limit_stats", _ls)
        except Exception as _e:  # noqa: BLE001
            self.ctx.notes.append("limit_stats 计算失败: %s" % type(_e).__name__)
        for ref, cond, name in u["steps"]:
            if not _eval_if(cond, self.ctx):
                _dag("  ⊘ 跳过 pipeline（if 条件不满足）: %s  cond=%s"
                     % (name or os.path.basename(ref), cond))
                continue
            path = os.path.normpath(os.path.join(USECASES_DIR, "..", ref))
            if not os.path.exists(path):
                path = ref
            pl = parse_pipeline(path)
            _n_pl += 1
            _t_pl = time.time()
            _pl_file = os.path.basename(ref)
            _dag("▶ Pipeline 开始: %s → %s (%d nodes, %d links)"
                 % (self.usecase_id, _pl_file, len(pl.nodes), len(pl.links)))
            _dag_ev(_pl_file, event="pipeline_start", n_out=len(pl.nodes), phase="ALL")
            _ph_stat = {}   # 相 -> {"nodes": 节点数, "ms": 累计耗时, "last": 该相末节点输出条数}
            # 聚合本 pipeline 的模块参数（strict_selection/signal_merge 覆盖用）
            for n in pl.nodes.values():
                if n.config:
                    self.ctx.node_configs[n.module] = dict(n.config)
            # 拟合覆盖注入（最高优先级）
            if self.overrides:
                for mod, kv in self.overrides.items():
                    self.ctx.node_configs.setdefault(mod, {}).update(kv)
            for nid in pl.order:
                node = pl.nodes[nid]
                # 拟合覆盖注入（最高优先级）：同时写入 node.config，
                # 供只读 `node.config` 的节点（如 stop_loss_vote/inst_pool_build）也生效。
                if self.overrides and node.module in self.overrides:
                    node.config = dict(node.config or {})
                    node.config.update(self.overrides[node.module])
                # 分相统计：相归属由 _phase_registry 统一裁定（node_id 前缀 > module 映射）
                _ph = ""
                _rg = _phreg()
                if _rg:
                    try:
                        _ph = _rg.phase_of(module=node.module, node_id=nid)
                    except Exception:  # noqa: BLE001
                        _ph = ""
                _ps = _ph_stat.setdefault(_ph, {"nodes": 0, "ms": 0.0, "last": None})
                _ps["nodes"] += 1
                fn = NODE_IMPLS.get(node.module)
                if fn is None:
                    self.ctx.notes.append("[%s] 未实现 module=%s" % (nid, node.module))
                    _dag("   ✗ %-18s %-22s 未实现 module（跳过）" % (nid, node.module), "warning")
                    _dag_ev(_pl_file, nid, node.module, "no_impl", level="warning", phase=_ph)
                    continue
                _n0 = len(self.ctx.notes)
                _t_n = time.time()
                # 消融实验：命中的 node 直接透传上游（等于把该 Node 从 XML 里删掉）
                if nid in _DROP_SET:
                    _inp = _inputs(self.ctx, node)
                    self.ctx.stage(nid, _inp)
                    self.ctx.notes.append("[%s] 消融：已跳过（透传 in=%s）" % (nid, _cnt(_inp)))
                    _dag("   ○ %-18s %-22s 消融跳过 in=%s"
                         % (nid, node.module, _cnt(_inp)), "warning")
                    continue
                if _DAG_LEVEL == "debug":
                    _dag("   → %-18s %-22s 进入 in=%s"
                         % (nid, node.module, _cnt(_inputs(self.ctx, node))))
                try:
                    out = fn(self.ctx, node, _inputs(self.ctx, node))
                    self.ctx.stage(nid, out)
                    _ms_n = (time.time() - _t_n) * 1000
                    _ps["ms"] += _ms_n
                    _ps["last"] = _cnt(out)
                    _dag("   ● %-18s %-22s 完成 out=%-4s %5.0fms%s"
                         % (nid, node.module, _cnt(out), _ms_n,
                            ("  notes+%d" % (len(self.ctx.notes) - _n0))
                            if len(self.ctx.notes) > _n0 else ""))
                    _dag_ev(_pl_file, nid, node.module, "node_done", out=out, ms=_ms_n, phase=_ph)
                except Exception as e:
                    self.ctx.notes.append("[%s] %s 执行失败: %s"
                                          % (nid, node.module, type(e).__name__))
                    _dag("   ✗ %-18s %-22s 失败 %s: %s"
                         % (nid, node.module, type(e).__name__, str(e)[:120]), "warning")
                    _dag_ev(_pl_file, nid, node.module, "node_fail",
                            ms=(time.time() - _t_n) * 1000, level="warning", phase=_ph)
            _pl_ms = (time.time() - _t_pl) * 1000
            _dag("◀ Pipeline 完成: %s  %d nodes  %.0fms  订单 %d"
                 % (_pl_file, len(pl.order), _pl_ms, len(self.ctx.orders)))
            # 分相票数流：A -> B -> C -> D -> E 各相末节点输出条数，一眼看出哪一相砍了多少票
            _flow = "  ".join("%s=%s" % (ph, st["last"] if st["last"] is not None else "-")
                              for ph, st in sorted(_ph_stat.items()) if ph)
            if _flow:
                _dag("   ⇢ 分相票数流: %s" % _flow)
            _dag_ev(_pl_file, event="pipeline_done", n_out=len(self.ctx.orders),
                    ms=_pl_ms, phase="ALL")
            for _ph, _s in _ph_stat.items():
                if _ph:
                    # E 相的「末节点」是发布（n_publish），输出条数没有意义；
                    # 对这一相报真实订单数，票数流才读得懂。
                    _n = len(self.ctx.orders) if _ph == "E" else _s["last"]
                    _dag_ev(_pl_file, event="phase_summary", n_out=_n,
                            ms=_s["ms"], phase=_ph)
        _dag("■ UseCase 完成: %s  %d pipelines  %.0fms  订单 %d  notes %d  direction=%s"
             % (self.usecase_id, _n_pl, (time.time() - _t_uc) * 1000,
                len(self.ctx.orders), len(self.ctx.notes), self.ctx.direction))
        res = {"orders": self.ctx.orders,
               "market_state": self.ctx.market,
               "direction": self.ctx.direction,
               "candidates": self.ctx.candidates,
               "notes": self.ctx.notes}
        if with_stages:
            res["stages"] = {k: v for k, v in self.ctx.stage_outputs.items() if v is not None}
        return res


# ──────────────────────────────────────────────────────────────────────────
# 热门板块埋伏 sector_ambush（规则参数取自 sector_ambush_pipeline.xml，双端同源）
#
# 设计（参考公开的行业轮动 + 主力吸筹形态研究）：
#   ① 先选板块再选个股：资金从弱板块流向强板块（行业/题材轮动是 A 股最稳定的规律之一）；
#   ② 启动形态：连续 2~3 根阳线（刚启动，不追已连涨多日的高位票）；
#   ③ 趋势确认：close > MA5 > MA10 > MA20 且 MA20 抬升；
#   ④ 主力埋伏三证据：梯量温和放量（既非无量也非天量出货）、OBV 上行、启动前缩量洗盘不破 MA20；
#   ⑤ 位置不高：距 60 日高点回撤 -25% ~ -1%（既不破位也不追高）。
#
# 板块→成分股映射：PC 侧取 AutoQuant/ui/hot_sector_config.py 的 HOT_SECTOR_CONFIG；
# APK 侧取 sector_daily_record（板块热度）+ sector_stocks（成分股）——下游规则完全一致。
# ──────────────────────────────────────────────────────────────────────────
def _amb_secid_to_key(secid):
    """'601969.SH' -> 'sh601969'（对齐 ctx.cache 的键格式）。"""
    s = str(secid).strip().upper()
    if "." in s:
        num, suf = s.split(".", 1)
        return {"SH": "sh", "SZ": "sz", "BJ": "bj"}.get(suf, "sz") + num
    return s.lower()


def _load_hot_sector_config():
    """加载 hot_sector_config.HOT_SECTOR_CONFIG（多重回退，找不到返回 None）。"""
    for mod in ("hot_sector_config", "ui.hot_sector_config"):
        try:
            m = importlib.import_module(mod)
            cfg = getattr(m, "HOT_SECTOR_CONFIG", None)
            if cfg:
                return cfg
        except Exception:
            pass
    # 兜底：按仓库根定位 AutoQuant/ui（_REPO_ROOT 在文件头已自举）
    try:
        cand = os.path.join(_REPO_ROOT, "AutoQuant", "ui")
        if os.path.isfile(os.path.join(cand, "hot_sector_config.py")):
            if cand not in sys.path:
                sys.path.insert(0, cand)
            m = importlib.import_module("hot_sector_config")
            return getattr(m, "HOT_SECTOR_CONFIG", None)
    except Exception:
        pass
    return None


def _amb_avg_vol(vols, lo, hi):
    vs = [vols[j] for j in range(max(0, lo), min(hi, len(vols))) if vols[j]]
    return (sum(vs) / len(vs)) if vs else 0.0


def _amb_eval_stock(code, name, sector, snaps, i, p):
    """单只个股埋伏信号评估（与 Kotlin SectorAmbushSignalNode.evalStock 同规则）。"""
    n = i + 1
    if n < p["min_snaps"] + p["ma_l"] + 5:
        return None
    closes = [s.get("close") or 0.0 for s in snaps[:n]]
    vols = [int(s.get("volume") or 0) for s in snaps[:n]]
    chgs = [s.get("changePct") or 0.0 for s in snaps[:n]]

    # ① 连续阳线根数
    bull = 0
    j = i
    while j >= 0 and chgs[j] > 0:
        bull += 1
        j -= 1
    if bull < p["bull_min"] or bull > p["bull_max"]:
        return None

    def _ma(idx, win):
        if idx < win - 1:
            return None
        return sum(closes[idx - win + 1: idx + 1]) / win

    # ② 均线多头排列 + MA20 抬升
    ma5, ma10, ma20 = _ma(i, p["ma_s"]), _ma(i, p["ma_m"]), _ma(i, p["ma_l"])
    ma20p = _ma(i - 5, p["ma_l"])
    if ma5 is None or ma10 is None or ma20 is None or ma20p is None:
        return None
    if not (closes[i] > ma5 > ma10 > ma20):
        return None
    if ma20 <= ma20p:
        return None

    # ③ 位置：距 ddWin 日高点回撤
    hi = max(closes[max(0, i - p["dd_win"] + 1): i + 1])
    if hi <= 0:
        return None
    dd = (closes[i] / hi - 1) * 100
    if dd < p["dd_lo"] or dd > p["dd_hi"]:
        return None

    # ④ 主力埋伏①：梯量/温和放量
    if vols[i] <= 0:
        return None
    bull_lo = i - bull + 1
    v_bull = _amb_avg_vol(vols, bull_lo, i + 1)
    v_base = _amb_avg_vol(vols, max(0, bull_lo - 10), bull_lo)
    if v_bull <= 0 or v_base <= 0:
        return None
    vr = v_bull / v_base
    if vr < p["vol_expand"] or vr > p["vol_expand_max"]:
        return None
    for k in range(bull_lo + 1, i + 1):        # 阶梯式放大（5% 容差）
        if vols[k] < vols[k - 1] * 0.95:
            return None

    # ⑤ 主力埋伏②：OBV 上行
    if i < 5:
        return None
    obv = 0.0
    obv_arr = [0.0] * n
    for k in range(1, n):
        obv += (1.0 if chgs[k] > 0 else (-1.0 if chgs[k] < 0 else 0.0)) * vols[k]
        obv_arr[k] = obv
    obv_up = obv_arr[i] > obv_arr[i - 5]
    if p["require_obv"] and not obv_up:
        return None

    # ⑥ 主力埋伏③：启动前缩量洗盘且不破 MA20
    wash = False
    if p["require_wash"]:
        w_hi, w_lo = bull_lo - 1, max(p["ma_l"], bull_lo - 11)
        if w_hi - w_lo >= 3:
            shrink, hold = False, True
            for k in range(w_lo, w_hi + 1):
                v20 = _amb_avg_vol(vols, max(0, k - 20), k)
                if v20 > 0 and vols[k] < v20 * 0.9:
                    shrink = True
                mk = _ma(k, p["ma_l"])
                if mk and closes[k] < mk * 0.97:
                    hold = False
            wash = shrink and hold
        if not wash:
            return None

    # 评分：连阳根数 + 量能放大 + OBV + 洗盘 + 位置合适度（越接近 -8% 回撤越好）
    pos = max(0.0, 1.0 - abs(dd + 8.0) / 17.0) * 2.0
    score = (bull * 2.0 + vr * 1.5 + (1.5 if obv_up else 0.0)
             + (1.0 if wash else 0.0) + pos)
    return {"code": code, "name": name, "sector": sector,
            "date": snaps[i]["date"], "close": round(closes[i], 2),
            "bull": bull, "vr": round(vr, 2), "dd60": round(dd, 2),
            "obvUp": obv_up, "wash": wash, "score": round(score, 2)}


def _etf_ambush_scan(ctx, node, p, cfg, cache, top_sectors, scan_cap, top_n, lookback):
    """universe=etf：全部行业/主题 ETF 前五重仓 → 埋伏信号扫描（2026-09-17）。

    候选池与 etf_industry_scan 同源（data/etf_holdings.json，剔除宽基/科创板可选）；
    主题动量 = 成分股近 10/20/5 日均值收益加权（与 hot_sector 模式同一公式），
    前 topSectors 个主题的成分股享受热度加分，但**扫描范围 = 全部主题的全部候选**。
    行情取数：ctx.cache → data/etf_top5_hist.json 兜底（_etf_snaps_for）。
    """
    ind_only = _bool_cfg(cfg.get("industryOnly"), True)
    base_themes = set(x.strip() for x in str(cfg.get("baseThemes", "宽基")).split(",")
                      if x.strip())
    ex_star = _bool_cfg(cfg.get("excludeStar"), True)
    min_etf = int(cfg.get("minETF", 1))

    d = _etf_holdings_data()
    if not d:
        ctx.notes.append("[%s] ⚠️ 缺 data/etf_holdings.json（ETF 全景埋伏数据资产），"
                         "请先跑 smalltools/screen/etf_holdings.py update" % node.id)
        return {"as_of": "", "rows": [], "scanned": 0, "hotSectors": []}

    # ① 行业/主题 ETF → 前五重仓股（候选 + 归属主题/ETF 列表）
    cand = {}
    theme_codes = {}
    for f in d.get("funds") or []:
        theme = str(f.get("theme") or "")
        if ind_only and theme in base_themes:
            continue
        codes_of_fund = []
        for s in f.get("top") or []:
            c6 = _etf_code6(s.get("code"))
            if not c6:
                continue
            if ex_star and c6[:2] in ("68", "69"):
                continue
            e = cand.setdefault(c6, {"name": s.get("name") or "", "themes": [],
                                     "etfs": []})
            if theme and theme not in e["themes"]:
                e["themes"].append(theme)
            fn = str(f.get("name") or f.get("code"))
            if fn not in e["etfs"]:
                e["etfs"].append(fn)
            codes_of_fund.append(c6)
        if theme:
            theme_codes.setdefault(theme, []).extend(codes_of_fund)
    cand = {k: v for k, v in cand.items() if len(v["etfs"]) >= min_etf}
    if not cand:
        ctx.notes.append("[%s] ⚠️ ETF 持仓矩阵无候选（industryOnly=%s）" % (node.id, ind_only))
        return {"as_of": "", "rows": [], "scanned": 0, "hotSectors": []}

    def _ret(c6, win):
        snaps = _etf_snaps_for(cache, c6, win + 2)
        i = _dip_row_at(ctx, snaps)
        if i < win or not snaps[i].get("close"):
            return None
        c0 = snaps[i - win].get("close")
        if c0:
            return (snaps[i]["close"] / c0 - 1) * 100
        return None

    def _theme_mom(theme):
        rs = []
        for c6 in set(theme_codes.get(theme) or []):
            r = _ret(c6, 10)
            if r is not None:
                rs.append(r)
        if not rs:
            return None
        return sum(rs) / len(rs)

    # ② 主题动量排序（近10日为主，近20/5日加权），取前 topSectors 个给加分
    ranked = []
    for theme in theme_codes:
        r10 = _theme_mom(theme)
        if r10 is None:
            continue
        ranked.append((theme, r10))
    ranked.sort(key=lambda x: -x[1])
    hot = ranked[:top_sectors]
    rank_of = {t: i + 1 for i, (t, _r) in enumerate(hot)}

    # ③ 逐只评估（全部候选，扫描上限 scan_cap；加分 = 热门主题排名）
    rows, asof, scanned = [], "", 0
    for c6, meta in cand.items():
        if scanned >= scan_cap:
            break
        snaps = _etf_snaps_for(cache, c6, p["min_snaps"] + p["ma_l"])
        i = _dip_row_at(ctx, snaps)
        if i < p["min_snaps"] + p["ma_l"]:
            continue
        scanned += 1
        # 个股趋势闸（2026-09-30 用户需求）：要求 现价 ≥ MA(trendGateMA) 且 20 日动量 ≥ 阈值，
        # 避免把无动量的笨重 ETF 重仓（如格力）当埋伏标的。（注：评估函数本已要求多头排列，
        # 此闸是更早的粗筛，成本更低。）
        _tg_ma = int(cfg.get("trendGateMA", 60) or 0)
        _tg_mom = float(cfg.get("trendGateMinMom20", -6.0))
        if _tg_ma > 0 and i + 1 >= _tg_ma:
            _cl = [snaps[j].get("close") or 0.0 for j in range(i - _tg_ma + 1, i + 1)]
            if all(_cl):
                _ma_g = sum(_cl) / _tg_ma
                _mom_g = (_cl[-1] / _cl[0] - 1) * 100
                if _cl[-1] < _ma_g or _mom_g < _tg_mom:
                    ctx.notes.append("[%s] ⏭️ %s 个股趋势闸未过（现价%.2f<MA%d%.2f 或 20日动量%+.1f%%）"
                                     % (node.id, meta["name"] or c6, _cl[-1], _tg_ma, _ma_g, _mom_g))
                    continue
        best = min((rank_of.get(t, top_sectors + 1) for t in meta["themes"]),
                   default=top_sectors + 1)
        sec_name = "/".join(meta["themes"][:2]) or "/".join(meta["etfs"][:2])[:12]
        row = _amb_eval_stock(_etf_prefixed(c6), meta["name"] or c6, sec_name,
                              snaps, i, p)
        if not row:
            continue
        if best <= top_sectors:
            row["score"] = round(row["score"] + (top_sectors - best + 1), 2)
        row["etfs"] = len(meta["etfs"])
        rows.append(row)
        if row["date"] > asof:
            asof = row["date"]

    top = sorted(rows, key=lambda r: -r["score"])[:top_n]
    hot_txt = "、".join("%s(近10日%+.1f%%)" % (t, r) for t, r in hot)
    ctx.notes.append("[%s] ETF全景埋伏：候选%d只(主题%d个) | 热门主题：%s | 扫描%d只 → 命中%d只"
                     % (node.id, len(cand), len(theme_codes), hot_txt or "—", scanned, len(top)))
    return {"as_of": asof, "rows": top, "scanned": scanned,
            "hotSectors": [t for t, _r in hot], "universe": len(cand)}


# ══════════════════════════════════════════════════════════════════════════
# 周期股低位 + 资金流入 + 主力悄咪咪建仓 埋伏（2026-09-27 用户需求）
#   周期性板块（煤炭/银行/有色/钢铁/化工/航运/建材/地产/证券/工程机械/资源…）
#   处低位（距60高回撤≥18%）且有主力资金净流入 → 取成分股中「有成交量但股价不涨」
#   的悄咪咪建仓票：
#     · _vp.institutional_accumulation phase==accumulation（吸筹相位）
#     · _vp.obv_divergence=="bottom"（OBV 底背离）
#     · 近5日均量较前5日放量>20% 但 近5日涨幅|<6%（放量不涨）
#     · _chip_dist 主力成本贴近现价 且 套牢盘<60%（建仓中未被套）
#   输出 cycHits（供 n_mf_consol 保送/直达、UI「主力建仓精选」）+ scored（进精选主流）。
#   数据：板块资金流(_sector_fundflow) / 板块成分(_board_index) / 个股K线(kline_store，本地)。
#   ⚠️ 全本地计算、无 LLM；按日缓存避免多周期重复扫描。
# ══════════════════════════════════════════════════════════════════════════
CYCLICAL_KEYWORDS = ["煤炭", "银行", "有色", "钢铁", "化工", "化肥", "航运", "港口", "水泥", "建材",
    "房地产", "地产", "证券", "券商", "工程机械", "专用设备", "石油", "石化", "电力", "燃气",
    "机场", "船舶", "锂", "矿", "稀土", "铜", "铝", "钴", "镍", "黄金", "资源", "能源", "运输", "基建", "采掘"]

_CYC_CACHE = {}


def _cyc_ambush_core(ctx):
    """周期埋伏核心（无 stage，供 mf_focus_consolidate 与 cyc_ambush 节点复用）。按日缓存。"""
    import datetime as _dt
    today = _dt.date.today().isoformat()
    if today in _CYC_CACHE:
        return _CYC_CACHE[today]
    cfg = (dict(getattr(ctx, "node_configs", {}) or {}).get("cyc_ambush", {})) or {}
    enabled = str(cfg.get("enabled", "true")).lower() != "false"
    out = {"as_of": today, "cycHits": [], "scored": [], "rows": [], "n": 0, "sectors": []}
    if enabled:
        try:
            out = _cyc_ambush_compute(ctx, cfg)
        except Exception as e:  # noqa: BLE001
            ctx.notes.append("[cyc_ambush] ⚠️ 计算异常：%s" % e)
    _CYC_CACHE[today] = out
    return out


def _cyc_ambush_compute(ctx, cfg):
    import datetime as _dt
    today = _dt.date.today().isoformat()
    take = int(cfg.get("take", 12))
    max_sectors = int(cfg.get("maxSectors", 12))
    per_sector = int(cfg.get("perSector", 25))
    # 板块资金流（当日）
    try:
        board = _st("sector.sector_fundflow").fetch_board_flow() or {}
    except Exception as e:  # noqa: BLE001
        ctx.notes.append("[cyc_ambush] ⚠️ 板块资金流失败：%s" % e)
        board = {}
    # 板块→成分股
    try:
        bidx = {_k: _v for _k, _v in (_st("market.build_board_index").build() or {}).items() if _k in ("industry", "concept", "subindustry")}
    except Exception:  # noqa: BLE001
        bidx = {}
    all_names = set(board)
    for _cat, m in (bidx or {}).items():
        all_names |= set(m)
    cyc_set = {n for n in all_names if any(k in n for k in CYCLICAL_KEYWORDS)}
    # 有净流入的周期性板块优先
    inflow = {s: (board.get(s, {}) or {}).get("main_yi", 0.0) for s in cyc_set}
    cyc_sectors = sorted([s for s in cyc_set if inflow.get(s, 0) > 0],
                         key=lambda s: -inflow.get(s, 0))[:max_sectors]
    if not cyc_sectors:
        cyc_sectors = sorted(cyc_set)[:max_sectors]
    # 成分股扁平化（限每板块 per_sector 只，控扫描量）
    secs_of = {}
    for s in cyc_sectors:
        lst = []
        for _cat, m in (bidx or {}).items():
            if s in m:
                lst += [x for x in (m.get(s) or []) if x not in lst]
        secs_of[s] = lst[:per_sector]
    # 本地 K 线（避免网络）
    try:
        ks = _st("kline.kline_store").load_store()
    except Exception:  # noqa: BLE001
        ks = {}
    vp = _st("signals.vp")
    cd = _st("signals.chip_dist")
    rows, hits = [], []
    for s in cyc_sectors:
        inflow_yi = inflow.get(s, 0.0)
        for secid in secs_of[s]:
            code = secid[2:] if isinstance(secid, str) and secid[:2].lower() in ("sh", "sz", "bj") else str(secid)
            snaps = (ks.get(code) if isinstance(ks, dict) else None) or []
            if not snaps or len(snaps) < 40:
                continue
            close = snaps[-1].get("close") or 0
            hi60 = max((x.get("high") or 0) for x in snaps[-60:])
            dd60 = (close / hi60 - 1.0) * 100 if hi60 else 0
            # 硬闸①：位置在低位（距60高回撤≥18%）—— 吸筹只发生在低位，高位放量=派发（解决放量不涨的歧义）
            if dd60 > -18:
                continue
            closes = [x.get("close") or 0 for x in snaps]
            highs = [x.get("high") or 0 for x in snaps]
            lows = [x.get("low") or 0 for x in snaps]
            vols = [x.get("volume") or 0 for x in snaps]
            n = len(snaps)
            # 近期涨幅（还没拉硬闸）
            def _pct(i):
                return (close / closes[n - 1 - i] - 1.0) * 100 if n - 1 - i >= 0 and closes[n - 1 - i] else 0.0
            chg5 = _pct(5)
            chg10 = _pct(10)
            chg20 = _pct(20)
            # 硬闸②：还没拉（主力悄咪咪建仓只小幅震荡，绝不会突然暴涨；已拉完=派发末端，剔除避免追高接盘）
            if chg5 > 6.0 or chg10 > 12.0 or chg20 > 18.0:
                continue
            # ── 量能：RVOL 温和放量（20日均量 1.3~3.0 倍阶梯式放大，剔除单日爆量>4倍=消息/climax 非吸筹）──
            v20 = sum(vols[-20:]) / 20.0
            v5 = sum(vols[-5:]) / 5.0
            rvol_ratio = (v5 / v20) if v20 else 0.0
            vol_up = (rvol_ratio - 1.0) * 100.0  # 兼容旧字段（对20日均量的百分比提升）
            max_rvol1 = (max(vols[-20:]) / v20) if v20 else 0.0
            gentle = (1.3 <= rvol_ratio <= 3.0) and (max_rvol1 <= 4.0)
            # ── CMF(20) 蔡金货币流量：>0 表示资金在上涨交易日净流入（吸筹的标准量化指标）──
            cmf = 0.0
            if n >= 21:
                num = den = 0.0
                for x in snaps[-20:]:
                    hi = x.get("high") or 0
                    lo = x.get("low") or 0
                    cl = x.get("close") or 0
                    vv = x.get("volume") or 0
                    clv = ((cl - lo) - (hi - cl)) / (hi - lo) if hi > lo else 0.0
                    num += clv * vv
                    den += vv
                cmf = (num / den) if den else 0.0
            # ── VPA 量价偏多（Effort vs Result）：上涨日量能占比，跌时无量/涨时带量=吸筹 ──
            up_v = dn_v = 0.0
            for i in range(max(1, n - 20), n):
                if closes[i] >= closes[i - 1]:
                    up_v += vols[i]
                else:
                    dn_v += vols[i]
            vol_skew = (up_v / (up_v + dn_v)) if (up_v + dn_v) else 0.5
            # ── O'Neil 吸筹日净额：近20日 (涨且放量) - (跌且放量) ──
            net_acc = 0
            for i in range(max(1, n - 20), n):
                vup = vols[i] > vols[i - 1]
                if closes[i] > closes[i - 1] and vup:
                    net_acc += 1
                elif closes[i] < closes[i - 1] and vup:
                    net_acc -= 1
            # ── OBV 上行 / 底背离（近20日）──
            try:
                obv_div = vp.obv_divergence(snaps, lookback=20)
            except Exception:  # noqa: BLE001
                obv_div = "none"
            obv_up = False
            if n >= 21:
                o = 0.0
                for i in range(max(1, n - 20), n):
                    o += (1 if closes[i] > closes[i - 1] else (-1 if closes[i] < closes[i - 1] else 0)) * vols[i]
                obv_up = o > 0
            # ── 机构吸筹相位 ──
            try:
                acc = vp.institutional_accumulation(snaps, lookback=20) or {}
            except Exception:  # noqa: BLE001
                acc = {}
            phase = acc.get("phase")
            # ── 结构：波幅收窄磨底 + 重心抬高(更高低点) + 弹簧震仓(Wyckoff spring) ──
            atr20 = (sum((highs[i] - lows[i]) for i in range(n - 20, n)) / 20.0) / close if n >= 20 and close else 0
            atr60 = (sum((highs[i] - lows[i]) for i in range(max(0, n - 60), n)) / 60.0) / close if n >= 60 and close else 0
            contract = (atr20 > 0 and atr60 > 0 and atr20 < atr60 * 0.85)
            recent_low = min(lows[-10:]) if n >= 10 else 0
            prior_low = min(lows[-30:-10]) if n >= 30 else 0
            higher_low = prior_low > 0 and recent_low > prior_low * 0.995
            # 弹簧：近20日内曾假破位创20日新低(low20)，但当根收盘回收至上半部，且现已站回该低上方
            spring = False
            if n >= 25:
                low20 = min(lows[-25:-5])
                if any(lows[i] < low20 for i in range(max(0, n - 20), n - 5)):
                    bday = max(i for i in range(max(0, n - 20), n - 5) if lows[i] < low20)
                    hr = ((closes[bday] - lows[bday]) / (highs[bday] - lows[bday])) if highs[bday] > lows[bday] else 0
                    spring = (hr > 0.5 and close > low20 * 1.01)
            # ── 筹码：主力成本贴近 + 套牢<60%（低位单峰密集）──
            try:
                chip = cd.compute(snaps[-120:], window=120) or {}
            except Exception:  # noqa: BLE001
                chip = {}
            main_cost = chip.get("main_cost") or 0
            trapped = chip.get("trapped_ratio") or 0
            cost_near = (abs(close - main_cost) / close * 100 < 12) if main_cost else False
            # ── 多信号共振评分（业界共识：单一信号不可靠，需共振；纯 churn 骗线需有真实资金流入方向）──
            factors = []  # (label, score)
            if cmf > 0.05:
                factors.append(("CMF吸筹", 12))
            if vol_skew > 0.55:
                factors.append(("量价偏多", 10))
            if gentle:
                factors.append(("温和放量", 12))
            if obv_up or obv_div == "bottom":
                factors.append(("OBV↑/底背离", 10))
            if phase == "accumulation":
                factors.append(("吸筹相位", 12))
            if higher_low:
                factors.append(("重心抬高", 8))
            if contract:
                factors.append(("波幅收窄磨底", 6))
            if spring:
                factors.append(("弹簧震仓", 10))
            if net_acc > 0:
                factors.append(("吸筹日+%d" % net_acc, 8))
            if cost_near and trapped < 0.6:
                factors.append(("主力成本贴近", 8))
            # 必须有真实资金流入方向之一（否则只是放量震荡 / 对倒吸引注意力，非真吸筹）
            has_flow = (cmf > 0.05) or (vol_skew > 0.55) or (phase == "accumulation") or obv_up or (obv_div == "bottom")
            if not has_flow:
                continue
            # 至少 3 项共振（位置低位 + 还没拉 两道硬闸已通过）
            if len(factors) < 3:
                continue
            score = 50.0 + min(20.0, -dd60) + sum(f[1] for f in factors)
            score = min(100.0, score)
            sid = ("sh" if code[:1] in "569" else "sz") + code
            name = snaps[-1].get("name") or ""
            reasons = [f[0] for f in factors]
            h = {"code": code, "secid": sid, "name": name, "score": round(score, 1),
                 "sector": s, "dd60": round(dd60, 1), "inflow_yi": round(inflow_yi, 2),
                 "vol_up": round(vol_up, 1), "rvol": round(rvol_ratio, 2), "cmf": round(cmf, 3),
                 "vol_skew": round(vol_skew, 3), "net_acc": net_acc,
                 "chg5": round(chg5, 1), "chg10": round(chg10, 1), "chg20": round(chg20, 1),
                 "spring": spring, "contract": contract, "higher_low": higher_low,
                 "reasons": reasons, "days_ago": 0}
            hits.append(h)
            rows.append({"code": code, "name": name, "sector": s, "score": round(score, 1),
                         "dd60": round(dd60, 1), "inflow_yi": round(inflow_yi, 2),
                         "vol_up": round(vol_up, 1), "rvol": round(rvol_ratio, 2), "cmf": round(cmf, 3),
                         "vol_skew": round(vol_skew, 3), "net_acc": net_acc,
                         "chg5": round(chg5, 1), "chg10": round(chg10, 1), "chg20": round(chg20, 1),
                         "reasons": "、".join(reasons)})
    hits.sort(key=lambda h: -h["score"])
    scored = [(h["secid"], h["score"]) for h in hits]
    top = hits[:take]
    return {"as_of": today, "cycHits": top, "scored": scored, "rows": rows,
            "n": len(hits), "sectors": cyc_sectors,
            "source": "周期股低位+资金流入+主力悄咪咪建仓 埋伏"}


@register("cyc_ambush")
def _cyc_ambush_scan(ctx, node, inputs):
    out = _cyc_ambush_core(ctx)
    ctx.stage(node.id, out)
    if out.get("cycHits"):
        ctx.notes.append("[%s] 🔄 周期埋伏命中 %d 只（板块%s）：%s" % (
            node.id, out["n"], "、".join(out.get("sectors", [])[:6]),
            "、".join("%s(%s)" % (h["name"], h["sector"]) for h in out["cycHits"][:8])))
    else:
        ctx.notes.append("[%s] 周期埋伏：0 命中（无低位+吸筹的周期股）" % node.id)
    return out


# ══════════════════════════════════════════════════════════════════════════
# 资金流选股 DAG（fund_flow_sector / fund_flow_screen / fund_flow_level，2026-09-18 用户需求）
#   设计口径 = 配套文档《资金流选股策略_优化设计方案_v2.1.md》：
#     ① fund_flow_sector 板块资金流榜（净流入 TopN / 净流出 BottomN）→ 定位热门方向；
#     ② fund_flow_screen 个股资金流 v2.1 双层评分（趋势分 0-6 + 质量分 0-4 = 0~10）；
#     ③ fund_flow_level  级别闸（level 1~4）：级别越高放行越多；
#        level=4（最高级）命中票写入 ffDirectHits → 直达 generate_orders；
#     ④ generate_orders  directField 指定的直达票跳过趋势/形态/口诀三重拦截
#        （与机构保送 instBuyHits 同一机制，评分阈值/同日重复/仓位预算仍走）。
#   数据源：板块=东财 push2delay；个股=新浪历史资金流（见 smalltools/stock/stock_fundflow.py）。
# ══════════════════════════════════════════════════════════════════════════

@register("fund_flow_sector")
def _fund_flow_sector(ctx, node, inputs):
    """① 板块资金流榜：主力净流入 TopN / 净流出 BottomN（东财行业板块，实时）。"""
    import datetime as _dt
    cfg = node.config
    top_n = int(cfg.get("topN", 15))
    today = _dt.date.today().isoformat()
    empty = {"as_of": today, "inflowTop": [], "outflowBottom": [], "flowMap": {}}
    try:
        full = _st("sector.sector_fundflow").fetch_board_flow()
    except Exception as e:  # noqa: BLE001
        ctx.notes.append("[%s] ⚠️ 板块资金流获取失败：%s" % (node.id, e))
        return empty
    if not full:
        ctx.notes.append("[%s] ⚠️ 板块资金流为空（接口不可达），跳过板块榜" % node.id)
        return empty

    def _row(name, v):
        return {"name": name, "code": v.get("code") or "",
                "main_yi": round(float(v.get("main_yi") or 0.0), 2),
                "main_pct": round(float(v.get("main_pct") or 0.0), 2),
                "zdf_pct": round(float(v.get("zdf_pct") or 0.0), 2)}

    ranked = sorted(full.items(), key=lambda kv: -(kv[1].get("main_yi") or 0.0))
    inflow = [_row(n, v) for n, v in ranked[:top_n] if (v.get("main_yi") or 0) > 0]
    outflow = [_row(n, v) for n, v in ranked[-top_n:] if (v.get("main_yi") or 0) < 0]
    ctx.notes.append("[%s] 板块资金流：净流入Top%d（%s）｜净流出Top%d（%s）"
                     % (node.id, len(inflow),
                        "、".join("%s%+.1f亿" % (r["name"], r["main_yi"]) for r in inflow[:8]),
                        len(outflow),
                        "、".join("%s%+.1f亿" % (r["name"], r["main_yi"]) for r in outflow[:5])))
    return {"as_of": today, "inflowTop": inflow, "outflowBottom": outflow,
            "flowMap": {r["name"]: r["main_yi"] for r in inflow}}


@register("fund_flow_screen")
def _fund_flow_screen(ctx, node, inputs):
    """② 个股资金流 v2.1 双层评分（趋势分 0-6 + 质量分 0-4）。

    候选池 = ctx.cache（当日 K 线缓存里的全池代码，与其它 pipeline 同源）；
    snaps 传入评分器用于「距均线过远」的价格位置惩罚。输出 stocks 供级别闸消费。
    """
    import datetime as _dt
    cfg = node.config
    top_n = int(cfg.get("topN", 20))
    min_score = float(cfg.get("minScore", 4.0))
    scan_cap = int(cfg.get("scanCap", 600))
    src = cfg.get("sourceNode") or ""
    flow_map = {}
    if src:
        up = ctx.get(src)
        if isinstance(up, dict):
            flow_map = up.get("flowMap") or {}
    cache = ctx.cache or {}
    # cache 键为 secid（如 sz300308，与 kline_store 同源）→ 提取裸码并保留原键回填
    key_of, codes = {}, []
    for c in cache.keys():
        if not isinstance(c, str):
            continue
        bare = c[2:] if c[:2].lower() in ("sh", "sz", "bj") else c
        if len(bare) == 6 and bare.isdigit() and bare not in key_of:
            key_of[bare] = c
            codes.append(bare)
    codes = codes[:scan_cap]
    if not codes:
        ctx.notes.append("[%s] ⚠️ 候选池为空（ctx.cache 无有效代码），跳过资金流选股" % node.id)
        return {"as_of": _dt.date.today().isoformat(), "stocks": [], "n": 0,
                "scanned": 0, "sectorFlow": flow_map}
    snaps_map = {c: (cache.get(key_of.get(c, c)) or {}).get("snaps") or [] for c in codes}
    try:
        res = _st("stock.stock_fundflow").batch(codes, snaps_map=snaps_map, workers=8)
    except Exception as e:  # noqa: BLE001
        ctx.notes.append("[%s] ⚠️ 资金流评分失败：%s" % (node.id, e))
        return {"as_of": _dt.date.today().isoformat(), "stocks": [], "n": 0,
                "scanned": 0, "sectorFlow": flow_map}
    for r in res:
        ent = cache.get(key_of.get(r["code6"], r["code6"])) or {}
        r["name"] = ent.get("name") or r["code6"]
        r["secid"] = key_of.get(r["code6"], r["code6"])   # 供 generate_orders 用 cache 反查
    keep = [r for r in res if r["score"] >= min_score][:top_n]
    dist = {}
    for r in keep:
        dist[r["signal"]] = dist.get(r["signal"], 0) + 1
    ctx.notes.append("[%s] 资金流选股：扫描%d只 → ≥%.1f分 %d只（%s）｜板块净流入Top：%s"
                     % (node.id, len(res), min_score, len(keep),
                        "、".join("%s%d" % (k, v) for k, v in dist.items()) or "无",
                        "、".join(list(flow_map.keys())[:6]) or "—"))
    return {"as_of": _dt.date.today().isoformat(), "stocks": keep, "n": len(keep),
            "scanned": len(res), "sectorFlow": flow_map}


@register("fund_flow_level")
def _fund_flow_level(ctx, node, inputs):
    """③ 级别闸：level 1~4 决定放行范围与是否直达生成订单。

    level 口径（用户 2026-09-18 需求「设计不同的级别，某些级别可以通过某些 node，
    最高级别是直达生成订单的 node」）：
      1 = strict     仅 STRONG_BUY（≥8 分）放行，走全部拦截
      2 = normal     STRONG_BUY + BUY（≥6 分）放行，走全部拦截（默认）
      3 = aggressive ≥5 分放行（含 WATCH），仍走全部拦截
      4 = direct     最高级：≥8 分（STRONG_BUY）写 ffDirectHits → 直达订单节点
    评分映射：资金流 0~10 分 ×10 → 0~100，与 DAG 其它节点/评分阈值同刻度。
    """
    cfg = node.config
    level = int(cfg.get("level", 2))
    src = cfg.get("sourceNode") or ""
    up = ctx.get(src) if src else inputs
    stocks = (up.get("stocks") or []) if isinstance(up, dict) else (up or [])
    lv_map = {1: (8.0, False), 2: (6.0, False), 3: (5.0, False), 4: (8.0, True)}
    min_score, direct = lv_map.get(level, lv_map[2])
    scored, hits = [], []
    for s in stocks:
        try:
            sc = float(s.get("score") or 0)
        except (TypeError, ValueError):
            continue
        if sc < min_score:
            continue
        cid = str(s.get("secid") or s.get("code6") or s.get("code") or "")
        if not cid:
            continue
        sc100 = round(sc * 10, 1)
        scored.append((cid, sc100))
        if direct:
            hits.append({"code": cid, "secid": cid,
                         "name": s.get("name") or cid, "score": sc100,
                         "reason": "资金流直达(level%d:%s)" % (
                             level, s.get("signal") or "STRONG_BUY")})
    lv_name = {1: "strict", 2: "normal", 3: "aggressive", 4: "direct"}.get(level, "normal")
    ctx.notes.append("[%s] 💰 资金流级别 level=%d(%s)：放行 ≥%.1f 分 → %d 只%s"
                     % (node.id, level, lv_name, min_score, len(scored),
                        "，其中 %d 只直达订单" % len(hits) if hits else ""))
    return {"scored": scored, "ffDirectHits": hits, "level": level,
            "n": len(scored), "sectorFlow": (up.get("sectorFlow") if isinstance(up, dict) else {}) or {}}


@register("sector_ambush_signal")
def _sector_ambush_signal(ctx, node, inputs):
    """「2~3连阳 + 多头趋势 + 主力埋伏」扫描（universe=hot_sector|etf|cyclical，2026-09-17）。

    hot_sector（默认）：hot_sector_config 板块热度 Top5 → 成分股；
    etf：全部行业/主题 ETF 前五重仓股（data/etf_holdings.json，与 etf_industry_scan
    同源），主题动量排序取前 topSectors 个给加分，但**扫描范围 = 全部主题**。
    """
    cfg = node.config
    p = {
        "bull_min": int(cfg.get("bullMin", 2)), "bull_max": int(cfg.get("bullMax", 3)),
        "ma_s": int(cfg.get("maShort", 5)), "ma_m": int(cfg.get("maMid", 10)),
        "ma_l": int(cfg.get("maLong", 20)),
        "vol_expand": float(cfg.get("volExpand", 1.2)),
        "vol_expand_max": float(cfg.get("volExpandMax", 3.0)),
        "require_obv": str(cfg.get("requireObvUp", "true")).lower() == "true",
        "require_wash": str(cfg.get("requireWash", "true")).lower() == "true",
        "dd_win": int(cfg.get("ddWin", 60)),
        "dd_lo": float(cfg.get("dd60Lo", -25)), "dd_hi": float(cfg.get("dd60Hi", -1)),
        "min_snaps": int(cfg.get("minSnapshots", 60)),
    }
    top_sectors = int(cfg.get("topSectors", 10))
    # 2026-09-18 用户需求：埋伏从「5 个热门板块」升级为「10 个热门板块
    # + 10 个资金净流入（远超流出）板块」→ inflowSectors 控制第二个榜的数量。
    inflow_sectors = int(cfg.get("inflowSectors", 10))
    scan_cap = int(cfg.get("scanCap", 400))
    top_n = int(cfg.get("topN", 10))
    lookback = int(cfg.get("lookbackDays", 20))
    universe = str(cfg.get("universe", "hot_sector")).lower()
    cache = ctx.cache or {}

    if universe == "etf":
        return _etf_ambush_scan(ctx, node, p, cfg, cache,
                                top_sectors, scan_cap, top_n, lookback)

    if universe == "cyclical":
        # 周期股低位 + 主力悄咪咪建仓埋伏（资金流入榜）；逻辑见 _cyc_ambush_compute
        cyc_cfg = {"take": top_n, "maxSectors": inflow_sectors,
                   "perSector": int(cfg.get("perSector", 25))}
        return _cyc_ambush_compute(ctx, cyc_cfg)

    hs = _load_hot_sector_config()
    if not hs:
        ctx.notes.append("[%s] ⚠️ 未找到 hot_sector_config.HOT_SECTOR_CONFIG，"
                         "无法定位热门板块，跳过埋伏扫描" % node.id)
        return {"as_of": "", "rows": [], "scanned": 0, "hotSectors": []}

    # ① 板块 → 成分股
    sec_members = {}
    for board, bv in hs.items():
        codes = set()
        for _sub, sv in (bv.get("sub_sectors") or {}).items():
            for secid in (sv.get("leaders") or {}):
                codes.add(_amb_secid_to_key(secid))
        if codes:
            sec_members[board] = sorted(codes)

    def _avg_ret(codes, win):
        rs = []
        for c in codes:
            snaps = (cache.get(c) or {}).get("snaps") or []
            i = _dip_row_at(ctx, snaps)
            if i < win or not snaps[i].get("close"):
                continue
            c0 = snaps[i - win].get("close")
            if c0:
                rs.append((snaps[i]["close"] / c0 - 1) * 100)
        return (sum(rs) / len(rs)) if rs else None

    # ② 板块动量排序（近10日为主，叠加近20/5日）
    ranked = []
    for board, codes in sec_members.items():
        r5, r10, r20 = _avg_ret(codes, 5), _avg_ret(codes, 10), _avg_ret(codes, lookback)
        if r10 is None:
            continue
        ranked.append((board, codes, 0.5 * r10 + 0.3 * (r20 or 0.0) + 0.2 * (r5 or 0.0),
                       r5, r10, r20))
    if not ranked:
        ctx.notes.append("[%s] ⚠️ 板块成分股在缓存中无数据，无法计算板块热度" % node.id)
        return {"as_of": "", "rows": [], "scanned": 0, "hotSectors": []}
    ranked.sort(key=lambda x: -x[2])
    hot_mom = ranked[:top_sectors]

    # ②b 资金净流入榜（2026-09-18 用户需求）：东财板块主力净流入 TopN（main_yi>0）
    #     「资金流入远超流出」= 主力净流入为正且按净额降序取前 N，与动量榜并集去重。
    ranked_map = {item[0]: item for item in ranked}
    ff_hot, ff_note = [], ""
    if inflow_sectors > 0:
        try:
            from sector import sector_fundflow as _sff 
            ff = _sff.get_sector_fundflow([b for b, _c, _s, _5, _10, _20 in ranked])
            cand = sorted(((b, float(v.get("main_yi") or 0.0)) for b, v in ff.items()),
                          key=lambda x: -x[1])
            for b, yi in cand[:inflow_sectors]:
                if b in ranked_map and yi > 0:
                    ff_hot.append((ranked_map[b], yi))
            if ff_hot:
                ff_note = "、".join("%s(%+.1f亿)" % (it[0], yi) for it, yi in ff_hot)
        except Exception as e:  # noqa: BLE001
            ctx.notes.append("[%s] ⚠️ 板块资金流获取失败(%s)，仅按动量选板块"
                             % (node.id, type(e).__name__))
    hot = list(hot_mom)
    _seen = {x[0] for x in hot}
    for item, _yi in ff_hot:
        if item[0] not in _seen:
            hot.append(item)
            _seen.add(item[0])
    rank_of = {b: i + 1 for i, (b, _c, _s, _5, _10, _20) in enumerate(hot)}

    # ③ 逐只评估（合并去重，扫描上限 scan_cap）
    merged, sec_of = [], {}
    for board, codes, _s, _5, _10, _20 in hot:
        for c in codes:
            if c not in sec_of:
                sec_of[c] = board
                merged.append(c)
    rows, asof, scanned = [], "", 0
    for code in merged:
        if scanned >= scan_cap:
            break
        if code.startswith(("sh000", "sz399", "sh880", "bj")):
            continue
        ent = cache.get(code) or {}
        snaps = ent.get("snaps") or []
        i = _dip_row_at(ctx, snaps)
        if i < 0:
            continue
        scanned += 1
        row = _amb_eval_stock(code, ent.get("name") or code, sec_of[code], snaps, i, p)
        if not row:
            continue
        row["score"] = round(row["score"] + (len(hot) - rank_of[row["sector"]] + 1), 2)
        rows.append(row)
        if row["date"] > asof:
            asof = row["date"]

    top = sorted(rows, key=lambda r: -r["score"])[:top_n]
    hot_txt = "、".join("%s(近10日%+.1f%%)" % (b, (r10 or 0.0))
                        for b, _c, _s, _r5, r10, _r20 in hot)
    if ff_note:
        hot_txt += " ｜💰资金净流入榜：%s" % ff_note
    ctx.notes.append("[%s] 热门板块埋伏(近%d日，动量%d个+资金流榜%d个 → 并集%d个)：%s "
                     "| 扫描%d只 → 命中%d只"
                     % (node.id, lookback, len(hot_mom), len(ff_hot), len(hot),
                        hot_txt, scanned, len(top)))
    return {"as_of": asof, "rows": top, "scanned": scanned,
            "hotSectors": [b for b, _c, _s, _r5, _r10, _r20 in hot]}





# ══════════════════════════════════════════════════════════════════════════
# 2026-12-20：sector_ambush_hot/cyclical 老 usecase 已删，节点注册同步移除（实现保留供回溯）。
def _sector_ambush_hot(ctx, node, inputs):
    """热门板块埋伏（动量榜）—— 2026-12-20 起只作为 etf_dip 内部节点，独立 usecase 已删。"""
    node.config = dict(node.config or {}); node.config["universe"] = "hot_sector"
    return _sector_ambush_signal(ctx, node, inputs)


def _sector_ambush_cyclical(ctx, node, inputs):
    """周期股埋伏（资金流入榜）—— 2026-12-20 起只作为 etf_dip 内部节点，独立 usecase 已删。"""
    node.config = dict(node.config or {}); node.config["universe"] = "cyclical"
    return _sector_ambush_signal(ctx, node, inputs)


#  ETF 三个独立 usecase 引擎节点（2026-09-12）
#    ① etf_holdings_rank   ETF 持股 top5（前五重仓覆盖矩阵）
#    ② etf_industry_scan   ETF 全行业扫描（行业ETF→前五重仓→低吸打分 topN）
#    ③ etf_pure_screen     纯 ETF 本体筛选（RS绿转红/MACD/OBV/RSI6/250日回撤/流动性）
#
#  为何拆三个独立 usecase（见 usecase XML 头注）：
#    · 入口不同：行业板块 / ETF 前五重仓覆盖 / ETF 本身；
#    · 输出表不同：个股低吸清单 / 覆盖矩阵 / ETF 底仓&做T信号；
#    · 生命周期不同：前两者炒个股，第三者炒 ETF 本体（做 T 降本）。
#
#  规则出处：E:\Android\work\dev\选股思路\ETF选股思路.txt
#    §1 初选池：主题赛道 + 流动性(日均额≥5000万) + PE分位20~40%(成长≤50%)
#              + RS绿转红 + 距250日高回撤 40%~60%
#    §2 日线底仓 base_buy = RS绿转红 & DIF>DEA & OBV>OBV_MA20 & RSI6∈[30,55]
#              & drawdown∈[0.4,0.6]
#    §3 做T t_buy/t_sell = RSI6≤30/≥70 且 MACD 柱收窄/扩张
#  数据资产：data/etf_holdings.json（ETF→前五重仓矩阵，APK 内置同名资产）
#           ctx.cache / data/etf_top5_hist.json（个股日K）
#           ctx.cache ETF 日K + sh000300（纯 ETF 筛选的基准）
# ══════════════════════════════════════════════════════════════════════════

_ETF_HOLDINGS_FILE = os.path.join(_REPO_ROOT, "data", "etf_holdings.json")
_ETF_TOP5_HIST_FILE = os.path.join(_REPO_ROOT, "data", "etf_top5_hist.json")
_ETF_HOLD_MEM = {"key": None, "data": None}
_ETF_TOP5_MEM = {"key": None, "data": None}


def _bool_cfg(v, d=True):
    """XML config 布尔解析（缺省 d）。"""
    if v is None:
        return d
    return str(v).strip().lower() in ("1", "true", "yes", "on")


def _load_json_lazy(path, mem):
    """按 mtime 缓存的 JSON 加载（大文件只解析一次）。"""
    try:
        key = os.path.getmtime(path)
    except OSError:
        return None
    if mem.get("key") == key and mem.get("data") is not None:
        return mem["data"]
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return None
    mem["key"], mem["data"] = key, d
    return d


def _etf_holdings_data():
    """ETF→前五重仓矩阵（data/etf_holdings.json）。缺失返回 None。"""
    return _load_json_lazy(_ETF_HOLDINGS_FILE, _ETF_HOLD_MEM)


def _etf_top5_hist():
    """行业ETF前五重仓个股的全史日K（data/etf_top5_hist.json），仅作行情兜底。"""
    return _load_json_lazy(_ETF_TOP5_HIST_FILE, _ETF_TOP5_MEM)


def _upstream_rows(inputs, preferred=()):
    """从上游输入中取第一个带 `rows` 的输出。

    注意 `_inputs()` 返回的是 ctx.stage_outputs 的**整个 dict**（{node_id: out}），
    不是列表 —— 这里兼容 dict / list 两种形态，并按 preferred 节点 id 优先。
    """
    cands = []
    if isinstance(inputs, dict):
        for k in preferred:
            if k in inputs:
                cands.append(inputs[k])
        cands.extend(v for k, v in inputs.items() if k not in preferred)
    elif isinstance(inputs, (list, tuple)):
        cands = list(inputs)
    for c in cands:
        if isinstance(c, dict) and c.get("rows"):
            return c
    return None


def _etf_hist_snaps(code6):
    """从 data/etf_top5_hist.json 取某只个股的全史日K（兜底行情源）。"""
    h = _etf_top5_hist() or {}
    codes = h.get("codes") or {}
    v = codes.get(code6) or codes.get(_etf_prefixed(code6))
    return ((v.get("snaps") if isinstance(v, dict) else v) or [])


def _etf_snaps_for(cache, code6, min_bars=25):
    """个股行情：ctx.cache 优先 → etf_top5_hist.json 兜底；不足 min_bars 返回 []。"""
    ent = (cache or {}).get(_etf_prefixed(code6)) or (cache or {}).get(code6) or {}
    snaps = ent.get("snaps") or []
    if len(snaps) < min_bars:
        hs = _etf_hist_snaps(code6)
        if len(hs) > len(snaps):
            snaps = hs
    return snaps if len(snaps) >= min_bars else []


def _etf_code6(code):
    c = str(code or "").strip().lower()
    return c[2:] if c[:2] in ("sh", "sz", "bj") else c


def _etf_prefixed(code):
    c = _etf_code6(code)
    if c[:1] in ("6", "9"):
        return "sh" + c
    if c[:1] in ("0", "3"):
        return "sz" + c
    return c


def _bars_pack(snaps, limit=140):
    """snaps → 精简 K 线（供下游 stop_loss_vote target=picks 内嵌，免二次取数）。"""
    out = []
    for s in (snaps or [])[-limit:]:
        out.append({"date": s.get("date", ""),
                    "open": float(s.get("open") or 0), "high": float(s.get("high") or 0),
                    "low": float(s.get("low") or 0), "close": float(s.get("close") or 0),
                    "volume": float(s.get("volume") or 0)})
    return out


def _lsq_slope(vals):
    """最小二乘斜率（x=0..n-1）——与 np.polyfit(deg=1) 同解、与 APK 同口径。"""
    n = len(vals)
    if n < 2:
        return 0.0
    xm = (n - 1) / 2.0
    ym = sum(vals) / n
    num = sum((i - xm) * (vals[i] - ym) for i in range(n))
    den = sum((i - xm) ** 2 for i in range(n))
    return (num / den) if den else 0.0


def _ras_slope_series(etf_closes, bench_closes, win=20):
    """RS 相对强度(ETF/沪深300) 的 win 日滚动斜率序列；样本不足返回 []。"""
    m = min(len(etf_closes or []), len(bench_closes or []))
    if m < win + 1:
        return []
    ec, bc = etf_closes[-m:], bench_closes[-m:]
    rs = [(ec[i] / bc[i] if bc[i] else 0.0) for i in range(m)]
    return [_lsq_slope(rs[i - win + 1:i + 1]) for i in range(win - 1, m)]


def _etf_market_state(cache, index_code="sh000300"):
    """大盘三态（与 ctx.market / n_market 同口径）：沪深300 close 与 MA20/MA60 关系。

    BULLISH:  close > MA20 > MA60（结构多头）
    BEARISH:  close < MA20 < MA60（结构空头）
    其余     : OSCILLATION
    """
    snaps = ((cache or {}).get(index_code) or {}).get("snaps") or []
    closes = [float(x.get("close") or 0) for x in snaps]
    if len(closes) < 60:
        return "OSCILLATION"
    c = closes[-1]
    ma20 = sum(closes[-20:]) / 20.0
    ma60 = sum(closes[-60:]) / 60.0
    if c > ma20 > ma60:
        return "BULLISH"
    if c < ma20 < ma60:
        return "BEARISH"
    return "OSCILLATION"


def _sar_state(closes, highs, lows):
    """SAR 状态 → (dir, bars, fresh_up)。

    fresh_up = 当前红(dir=UP) 且前一段为绿 且翻转≤3日（与 PC `_technicals.flip_dir/flip_ago` 同语义）。
    """
    n = len(closes)
    if n < 3:
        return "", 0, False
    sar = _etf_parabolic_sar(highs, lows, closes)
    i = n - 1
    while i >= 0 and sar[i] is None:
        i -= 1
    if i < 0:
        return "", 0, False
    dirs = []
    j = i
    while j >= 0 and sar[j] is not None:
        dirs.append("UP" if closes[j] >= sar[j] else "DOWN")
        j -= 1
    cur = dirs[0]
    bars = 0
    for d in dirs:
        if d == cur:
            bars += 1
        else:
            break
    fresh_up = bool(cur == "UP" and len(dirs) > bars
                    and dirs[bars] == "DOWN" and bars <= 3)
    return cur, bars, fresh_up


def _etf_kdj_j(highs, lows, closes, n=9, k1=3, d1=3):
    """KDJ(n,k1,d1) 末值 J=3K-2D（RSV 递推，K/D 种子 50，与行情软件口径近似）。"""
    if len(closes) < n + 1:
        return None
    k = d = 50.0
    for i in range(len(closes)):
        hi = max(highs[max(0, i - n + 1):i + 1])
        lo = min(lows[max(0, i - n + 1):i + 1])
        rsv = 50.0 if hi <= lo else (closes[i] - lo) / (hi - lo) * 100.0
        k = (k1 - 1) / k1 * k + rsv / k1
        d = (d1 - 1) / d1 * d + k / d1
    return 3.0 * k - 2.0 * d


def _etf_kdj_prev_j(highs, lows, closes, n=9):
    """前一日的 KDJ J 值（判『超卖回升』用）。"""
    if len(closes) < n + 2:
        return None
    return _etf_kdj_j(highs[:-1], lows[:-1], closes[:-1], n)


def _etf_boll(closes, n=20, w=2.0):
    """BOLL(n,w) → (mid, up, lo) 末值（总体标准差）。样本不足返回 None。"""
    if len(closes) < n:
        return None
    win = closes[-n:]
    mid = sum(win) / n
    var = sum((x - mid) ** 2 for x in win) / n
    sd = var ** 0.5
    return mid, mid + w * sd, mid - w * sd


def _etf_cci(highs, lows, closes, n=14):
    """CCI(n) 末值。样本不足返回 None。"""
    if len(closes) < n:
        return None
    tps = [(highs[i] + lows[i] + closes[i]) / 3.0 for i in range(len(closes))]
    win = tps[-n:]
    ma = sum(win) / n
    md = sum(abs(x - ma) for x in win) / n
    if md <= 1e-12:
        return 0.0
    return (tps[-1] - ma) / (0.015 * md)


def _etf_cci_prev(highs, lows, closes, n=14):
    """前一日 CCI（判『穿越-100回升』用）。"""
    if len(closes) < n + 1:
        return None
    return _etf_cci(highs[:-1], lows[:-1], closes[:-1], n)


def _etf_adx(highs, lows, closes, n=14):
    """Wilder ADX(n) → (adx, pdi, mdi)。样本不足返回 None。"""
    if len(closes) < 2 * n + 1:
        return None
    tr_l, pdm_l, mdm_l = [], [], []
    for i in range(1, len(closes)):
        tr = max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]),
                 abs(lows[i] - closes[i - 1]))
        up = highs[i] - highs[i - 1]
        dn = lows[i - 1] - lows[i]
        pdm = up if (up > dn and up > 0) else 0.0
        mdm = dn if (dn > up and dn > 0) else 0.0
        tr_l.append(tr); pdm_l.append(pdm); mdm_l.append(mdm)
    def _wma(vals):
        out, acc = [], 0.0
        for i, v in enumerate(vals):
            if i < n:
                acc += v
            else:
                acc = acc - acc / n + v
            out.append(acc)
        return out
    tr_s, pdm_s, mdm_s = _wma(tr_l), _wma(pdm_l), _wma(mdm_l)
    dx_l = []
    for i in range(len(tr_s)):
        if tr_s[i] <= 1e-12:
            continue
        pdi = 100.0 * pdm_s[i] / tr_s[i]
        mdi = 100.0 * mdm_s[i] / tr_s[i]
        if pdi + mdi > 1e-12:
            dx_l.append(100.0 * abs(pdi - mdi) / (pdi + mdi))
    if len(dx_l) < n:
        return None
    adx = sum(dx_l[:n]) / n
    for dx in dx_l[n:]:
        adx = (adx * (n - 1) + dx) / n
    pdi = 100.0 * pdm_s[-1] / tr_s[-1] if tr_s[-1] > 1e-12 else 0.0
    mdi = 100.0 * mdm_s[-1] / tr_s[-1] if tr_s[-1] > 1e-12 else 0.0
    return adx, pdi, mdi


def _etf_pick_score(closes, opens, highs, lows, vols, pos60):
    """低吸打分（自包含，双端同口径）。返回 None=样本不足；否则 dict。

    硬门控：SAR 绿（下跌趋势）直接排除（对齐 smalltools/_etf_holdings._decide_pick）。
    权重与 APK `EtfIndustryScanNode` 逐项一致，任何调整请同步改 pipeline XML 注释。

    2026-09-16 技术因子扩容（用户需求：ETF 全行业扫描/top5 不能只看 SAR）：
      · KDJ(9,3,3)：J<20 超卖区 +1.2；J 从 <0 上穿 0（超卖回升）再 +0.5
      · BOLL(20,2)：下影触下轨收回 +1.0；站上中轨 +0.8
      · CCI(14)：从 <-100 上穿 -100（超卖回升）+1.0；|CCI|<100 中性 +0.3
      · 均线：MA5>MA10>MA20>MA60 多头排列 +1.0；四线粘合(振幅≤3%) +0.8
      · 趋势线：MA20 近 20 日斜率>0 +0.4
      · ADX(14)：ADX≥25 且 PDI>MDI（多头趋势确立）+0.8；ADX<20（无趋势·低吸更安全）+0.4
    """
    n = len(closes)
    if n < 60:
        return None
    c, o = closes[-1], opens[-1]
    d, sar_bars, fresh = _sar_state(closes, highs, lows)
    if d != "UP":
        return None
    macd_t = _etf_macd_text(closes)
    obv_t = _etf_obv_text(closes, vols) or ""
    rsi6 = _etf_rsi(closes, 6)[-1]
    ma5 = sum(closes[-5:]) / 5.0
    ma10 = sum(closes[-10:]) / 10.0
    three_no_low = all(lows[-3 + i] >= lows[-4] for i in range(3))
    up_day = c > o
    v5 = (sum(vols[-6:-1]) / 5.0) if n >= 6 else 0.0
    vr = (vols[-1] / v5) if v5 > 0 else 1.0
    # 放量企稳（双端可复现口径）：收阳 + 量比≥1.05 + 站上 MA5 + 三日不新低
    stable = bool(up_day and vr >= 1.05 and c > ma5 and three_no_low)
    # ── 2026-09-16 新增技术因子（与 Kotlin EtfScreenMath.pickScore 逐项同口径）──
    ma20 = sum(closes[-20:]) / 20.0 if n >= 20 else None
    ma60 = sum(closes[-60:]) / 60.0 if n >= 60 else None
    kdj_j = _etf_kdj_j(highs, lows, closes)
    kdj_j_prev = _etf_kdj_prev_j(highs, lows, closes)
    boll = _etf_boll(closes)
    cci = _etf_cci(highs, lows, closes)
    cci_prev = _etf_cci_prev(highs, lows, closes)
    adx_t = _etf_adx(highs, lows, closes)
    # 均线形态
    ma_stack = bool(ma20 and ma60 and ma5 > ma10 > ma20 > ma60)
    ma_glu = False
    if ma20 and ma60 and ma60 > 0:
        mas = [ma5, ma10, ma20, ma60]
        ma_glu = (max(mas) / min(mas) - 1.0) <= 0.03
    # 趋势线斜率：MA20 的 20 日变化
    ma20_slope_up = False
    if n >= 40:
        ma20_prev = sum(closes[-40:-20]) / 20.0
        ma20_slope_up = ma20 > ma20_prev if ma20_prev > 0 else False
    # 因子文本
    kdj_s = ""
    if kdj_j is not None:
        kdj_s = "J=%.0f%s" % (kdj_j, "↑回升" if (kdj_j_prev is not None
                          and kdj_j_prev < 0 <= kdj_j) else "")
    boll_s = ""
    if boll:
        _mid, _up, _lo = boll
        boll_s = ("下轨" if (lows[-1] <= _lo * 1.005 and c > _lo) else
                  ("中轨上" if c > _mid else ("中轨下" if c > _lo else "破下轨")))
    cci_s = ""
    if cci is not None:
        cci_s = "%d" % round(cci)
    adx_s = ""
    if adx_t:
        _adx, _pdi, _mdi = adx_t
        adx_s = "%.0f%s" % (_adx, "多头" if _pdi > _mdi else "空头")
    s = 0.0
    if stable:
        s += 3.0
    if fresh:
        s += 2.0
    if macd_t == "金叉":
        s += 2.2
    elif macd_t.startswith("红柱"):
        s += 1.0
    if obv_t == "OBV上行":
        s += 1.5
    if 20 <= rsi6 <= 55:
        s += 0.8
    if pos60 is not None:
        s += (2.0 if pos60 <= -20 else
              (1.5 if pos60 <= -12 else (1.0 if pos60 <= -6 else 0.3)))
    if c > ma5:
        s += 0.8
    if c > ma10:
        s += 0.4
    if three_no_low:
        s += 1.2
    if up_day:
        s += 0.6
    if up_day and 1.0 <= vr <= 3.5:
        s += 1.0
    # ── 新增因子打分（低吸语义：超卖+企稳+趋势转折，不追强）──
    if kdj_j is not None and kdj_j < 20:
        s += 1.2
        if kdj_j_prev is not None and kdj_j_prev < 0 <= kdj_j:
            s += 0.5
    if boll:
        _mid, _up, _lo = boll
        if lows[-1] <= _lo * 1.005 and c > _lo:
            s += 1.0
        if c > _mid:
            s += 0.8
    if cci is not None:
        if cci_prev is not None and cci_prev < -100 <= cci:
            s += 1.0
        elif abs(cci) < 100:
            s += 0.3
    if ma_stack:
        s += 1.0
    if ma_glu:
        s += 0.8
    if ma20_slope_up:
        s += 0.4
    if adx_t:
        _adx, _pdi, _mdi = adx_t
        if _adx >= 25 and _pdi > _mdi:
            s += 0.8
        elif _adx < 20:
            s += 0.4
    core = bool(stable or fresh or macd_t == "金叉")
    return {"score": round(s, 2), "core": core,
            "sar": ("SAR红↑%d" % sar_bars) if not fresh else "SAR刚翻红",
            "sarDir": d, "sarBars": sar_bars, "freshUp": fresh,
            "macd": macd_t, "obv": obv_t, "rsi6": rsi6, "pos60": pos60,
            "above5": bool(c > ma5), "above10": bool(c > ma10),
            "threeNoLow": three_no_low, "upDay": up_day,
            "volRatio": round(vr, 2), "stable": stable,
            # 2026-09-16 新增因子（推送表/APK 行可直接读）
            "kdj": kdj_s, "boll": boll_s, "cci": cci_s, "adx": adx_s,
            "kdjJ": round(kdj_j, 1) if kdj_j is not None else None,
            "cciVal": round(cci, 0) if cci is not None else None,
            "adxVal": round(adx_t[0], 1) if adx_t else None,
            "maStack": ma_stack, "maGlu": ma_glu, "ma20SlopeUp": ma20_slope_up}


# ══════════════════════════════════════════════════════════════════════════
# 机构持续加仓（2026-09-12 新增；规则出处《机构持续加仓自动选股池.txt》）
#   数据资产：data/inst_holdings.json（每周由 smalltools/screen/inst_holdings.py --update-pool 刷新）
#             data/inst_pool.json（推送时由 smalltools/publish_candidates.py 写出的选股池清单）
#   链：inst_pool_build（汇总选股池+实仓）→ inst_holding_judge（A/B/C）→ stop_loss_vote
#   ★ 判定算法单一事实源 = smalltools/screen/inst_holdings.py；资产里已含 grade，双端只读不算，
#     避免 Python 节点 / Kotlin 节点 / 推送表三处口径漂移。机构季报滞后 1-3 月，非实时信号。
# ══════════════════════════════════════════════════════════════════════════

_INST_HOLDINGS_FILE = os.path.join(_REPO_ROOT, "data", "inst_holdings.json")
_INST_POOL_FILE = os.path.join(_REPO_ROOT, "data", "picks", "inst_pool.json")
_INST_HOLD_MEM = {"key": None, "data": None}
_INST_POOL_MEM = {"key": None, "data": None}
_INST_POOL_SRC = (("n_industry_scan", "ETF全行业扫描"), ("n_holdings_top5", "ETFtop5"),
                  ("n_holdings_rank", "ETFtop5"), ("n_etf_signal", "ETF信号"),
                  ("n_etf_gate", "ETF信号"), ("n_ai", "三周期选股"), ("n_strict", "三周期选股"))
_INST_GRADE_LABEL = {"A": "A·机构加仓", "B": "B·机构参与", "C": "C·散户票"}
_INST_GRADE_VERDICT = {"A": "机构真加仓·强趋势", "B": "机构温和参与·观察", "C": "机构撤退/散户票"}


def _inst_holdings_data():
    """机构持仓判定快照（data/inst_holdings.json）。缺失返回 None。"""
    return _load_json_lazy(_INST_HOLDINGS_FILE, _INST_HOLD_MEM)


def _inst_pool_data():
    """落盘选股池（data/inst_pool.json，推送时写出）。缺失返回 None。"""
    return _load_json_lazy(_INST_POOL_FILE, _INST_POOL_MEM)


def _inst_bars(code, cache, limit=140, min_bars=25):
    """取该股近期日K（ctx.cache 优先，ETF 行情兜底），不足 min_bars 返回 []。"""
    c6 = _etf_code6(code)
    ent = None
    for k in (_etf_prefixed(c6), c6):
        e = (cache or {}).get(k)
        if e and (e.get("snaps") or []):
            ent = e
            break
    snaps = list((ent or {}).get("snaps") or [])
    if len(snaps) < min_bars:
        try:
            hs = _etf_hist_snaps(c6)
        except Exception:  # noqa: BLE001
            hs = []
        if len(hs) > len(snaps):
            snaps = hs
    return snaps[-limit:] if len(snaps) >= min_bars else []


def _inst_pool_rows(ctx, cfg):
    """汇总「三大周期选股 + ETF全行业扫描 + ETF top5 + 实仓」全部股票（6 位码去重，from 合并）。

    来源优先级（可多来源叠加到同一行的 from）：
      ① data/inst_pool.json —— 推送时由 _publish_candidates 写出的当日真实选股池（最完整）；
      ② 本次会话已 stage 的各链输出（ETF 扫描 / top5 / ETF 信号 / 三周期打分链）；
      ③ real_holdings（实仓）。
    """
    rows, idx = [], {}

    def _add(code, name="", src="", entry=0.0):
        c6 = _etf_code6(code)
        if len(c6) != 6 or not c6.isdigit():
            return
        r = idx.get(c6)
        if r is None:
            r = {"code": c6, "name": name or "", "from": src or "",
                 "entry": float(entry or 0)}
            idx[c6] = r
            rows.append(r)
            return
        if src and src not in r["from"]:
            r["from"] = (r["from"] + "+" + src) if r["from"] else src
        if name and not r["name"]:
            r["name"] = name
        if entry and not r["entry"]:
            r["entry"] = float(entry or 0)

    p = _inst_pool_data() or {}
    for r in (p.get("rows") or []):
        _add(r.get("code"), r.get("name"), r.get("from") or "选股池", r.get("entry") or 0)
    # ①b PC 离线兜底（无推送落盘时，直接读 exe 侧当日产出的选股文件）——
    #     AutoQuant/data/dag_screen_latest.json（三周期 DAG 选股）+
    #     data/etf_ds_picks.json（ETF top5 选股）。文件不存在则静默跳过。
    try:
        _ds = _load_json_lazy(os.path.join(_REPO_ROOT, "AutoQuant", "data",
                                           "dag_screen_latest.json"),
                              _INST_POOL_MEM.setdefault("_ds", {"key": None, "data": None}))
        for label, items in ((_ds or {}).get("result") or {}).items():
            for it in (items or []):
                if isinstance(it, dict):
                    _add(it.get("code"), it.get("name"),
                         "三周期选股" if label not in ("抄底",) else "抄底", 0)
    except Exception:  # noqa: BLE001
        pass
    try:
        _ds = _load_json_lazy(os.path.join(_REPO_ROOT, "data", "picks", "etf_ds_picks.json"),
                              _INST_POOL_MEM.setdefault("_ds5", {"key": None, "data": None}))
        for it in ((_ds or {}).get("picks") or []):
            if isinstance(it, dict):
                _add(it.get("code"), it.get("name"), "ETFtop5", 0)
    except Exception:  # noqa: BLE001
        pass
    for nid, label in _INST_POOL_SRC:
        o = (ctx.stage_outputs or {}).get(nid)
        for r in ((o or {}).get("rows") or []):
            _add(r.get("code") or r.get("secid"), r.get("name"), label,
                 r.get("entry") or r.get("cost") or r.get("close") or 0)
    for k in ("n_ai", "n_strict"):
        v = ctx.get(k)
        if isinstance(v, list) and v and isinstance(v[0], (list, tuple)):
            for t in v:
                _add(t[0], "", "三周期选股")
    holds = ctx.get("n_rh_eval")
    if not isinstance(holds, list) or not (holds and isinstance(holds[0], dict)):
        holds = (getattr(ctx, "real_holdings", None)
                 or (getattr(ctx, "market", None) or {}).get("holdings") or [])
    for h in (holds or []):
        if isinstance(h, dict):
            _add(h.get("code") or h.get("secid"), h.get("name"), "实仓",
                 h.get("cost") or h.get("entry") or 0)
    return rows[:int(cfg.get("maxRows", 200) or 200)]


@register("inst_pool_build")
def _inst_pool_build_node(ctx, node, inputs):
    """选股池 + 实仓汇总（机构判定链入口）。

    汇总口径见 `_inst_pool_rows`：data/inst_pool.json（推送落盘）→ 本次会话各链 stage 输出
    → real_holdings。按 6 位代码去重，`from` 记录命中来源（多来源用 + 连接）。
    config：includeHoldings=true、maxRows=200、embedBars=true、barsLimit=140。
    输出：{as_of, n, rows:[{code,name,from,entry,bars?}], source}
    """
    cfg = dict(node.config or {})
    rows = _inst_pool_rows(ctx, cfg)
    if not _bool_cfg(cfg.get("includeHoldings"), True):
        rows = [r for r in rows if "实仓" not in (r.get("from") or "")]
    if _bool_cfg(cfg.get("embedBars"), True):
        limit = int(cfg.get("barsLimit", 140) or 140)
        for r in rows:
            bars = _inst_bars(r["code"], ctx.cache, limit)
            if bars:
                r["bars"] = bars
                r["close"] = round(float(bars[-1].get("close") or 0), 3)
                r["date"] = bars[-1].get("date", "")
    n_bar = sum(1 for r in rows if r.get("bars"))
    out = {"as_of": ctx.asof, "n": len(rows), "rows": rows,
           "source": "选股池(三周期+ETF全行业扫描+ETFtop5)+实仓",
           "n_bars": n_bar}
    ctx.stage(node.id, out)
    srcs = sorted({s for r in rows for s in (r.get("from") or "").split("+") if s})
    ctx.notes.append("[%s] 🏛️ 机构判定池: %d 只（内嵌日K %d 只）｜来源: %s"
                     % (node.id, len(rows), n_bar, "/".join(srcs[:6])))
    return out


# 2026-12-20：inst_holding 老 usecase 已删，inst_holding_judge 节点注册同步移除（实现保留供回溯）。
def _inst_holding_judge_node(ctx, node, inputs):
    """机构持仓判定（A 精选 / B 观察 / C 散户票）。

    数据源：data/inst_holdings.json（东财 RPT_MAIN_ORGHOLD 机构持股一览表 +
      RPT_HOLDERNUMLATEST 股东户数；每周 smalltools/screen/inst_holdings.py --update-pool 刷新）。
    判定口径（与 smalltools/_inst_holdings.judge_series 完全一致，资产内已含 grade）：
      口径A 连续 ≥2 期持股比例环比增持 >0.5pp；口径B 全程净增持 >1pp；
      score = 0.6×机构加仓分 + 0.4×集中度（股东户数下降加分）；
      A=口径A 且 ≥75 分｜B=(A或B) 且 ≥50 分｜C=其余（散户票）。
    config：sourceNode=n_inst_pool、gradeFilter=""（"A"/"AB" 可只看精选）、maxRows=200。
    输出：{as_of, n, a, b, c, period, available, rows:[…+grade/score/label/hold_ratio/
      latest_chg/streak/net_chg/n_funds/holder_chg_pct/instVerdict]}（按 A→B→C、分数降序）
    """
    cfg = dict(node.config or {})
    src = ctx.get(cfg.get("sourceNode") or "n_inst_pool")
    if not isinstance(src, dict) or not src.get("rows"):
        src = _upstream_rows(inputs, ("n_inst_pool",)) or src
    src = src if isinstance(src, dict) else {"rows": []}
    d = _inst_holdings_data()
    if not d or not d.get("stocks"):
        ctx.notes.append("[%s] ✗ 缺 data/inst_holdings.json（机构持仓数据资产）" % node.id)
        out = dict(src)
        out.update({"available": False, "rows": src.get("rows") or [],
                    "note": "缺 data/inst_holdings.json；先跑 smalltools/screen/inst_holdings.py"})
        ctx.stage(node.id, out)
        return out
    stocks = d.get("stocks") or {}
    f = str(cfg.get("gradeFilter") or "").strip().upper()
    rows, cnt = [], {"A": 0, "B": 0, "C": 0}
    for r in (src.get("rows") or []):
        row = dict(r)
        v = stocks.get(row.get("code")) or {}
        grade = (v.get("grade") or "") if v else ""
        if not grade:
            row.update({"grade": "", "label": "—", "instVerdict": "无季报数据"})
        else:
            cnt[grade] = cnt.get(grade, 0) + 1
            row.update({"grade": grade, "score": v.get("score"),
                        "hold_ratio": v.get("hold_ratio"), "latest_chg": v.get("latest_chg"),
                        "streak": v.get("streak"), "net_chg": v.get("net_chg"),
                        "n_funds": v.get("n_funds"),
                        "holder_chg_pct": v.get("holder_chg_pct"),
                        "label": _INST_GRADE_LABEL.get(grade, "—"),
                        "instVerdict": _INST_GRADE_VERDICT.get(grade, "—")})
        rows.append(row)
    if f:
        rows = [r for r in rows if (r.get("grade") or "") in list(f)]
    rows.sort(key=lambda x: (0 if x.get("grade") == "A" else
                             (1 if x.get("grade") == "B" else 2), -(x.get("score") or 0)))
    rows = rows[:int(cfg.get("maxRows", 200) or 200)]
    out = dict(src)
    out.update({"as_of": src.get("as_of") or ctx.asof, "available": True,
                "period": d.get("period"), "prev_period": d.get("prev_period"),
                "rule": d.get("rule"), "n": len(rows),
                "a": cnt.get("A", 0), "b": cnt.get("B", 0), "c": cnt.get("C", 0),
                "rows": rows})
    ctx.stage(node.id, out)
    ctx.notes.append("[%s] 🏛️ 机构判定(%s): %d 只 → A %d / B %d / C %d"
                     % (node.id, d.get("period"), len(rows),
                        cnt.get("A", 0), cnt.get("B", 0), cnt.get("C", 0)))
    return out


# ══════════════════════════════════════════════════════════════════════════
# 国家队 / 大基金持有进出（national_flow，2026-09-13 新增；同日 v2 扩直接持股通道）
#   规则出处：E:\Android\work\dev\选股思路\国家队资金研究.md
#             E:\Android\work\dev\选股思路\机构突破指南.md（§8 FundFlowAnalyzer）
#   数据资产：data/national_flow_hist.json（smalltools/national_flow.py --build）
#   三条通道 —— ①free 十大流通股东（季报）②lock 十大股东锁定部分（限售=定增锁定，季报）
#             ③ann 股东增减持+定增获配公告（T+1）
#   ★ 判定算法单一事实源 = smalltools/national_flow.py；资产内 snap 已含判定结果，
#     Python 节点 / Kotlin 节点 / 推送表三处只读不算，避免口径漂移。
# ══════════════════════════════════════════════════════════════════════════

_NF_FILE = os.path.join(_REPO_ROOT, "data", "national_flow_hist.json")
_NF_MEM = {"key": None, "data": None}


def _national_flow_data():
    """国家队/大基金持有进出资产（data/national_flow_hist.json）。缺失返回 None。"""
    return _load_json_lazy(_NF_FILE, _NF_MEM)


@register("national_flow")
def _national_flow_node(ctx, node, inputs):
    """国家队（中央汇金/证金）+ 大基金（国家集成电路产业投资基金等）持有进出判定。

    ★ 三条直接持股通道（2026-09-13 v2，回答「国家队/社保会不会**直接买某只股票**」）：
      ① free 季报十大流通股东（HOLDER_NAME 分类 nat/big/ss）；
      ② lock 锁定通道 = 十大股东（RPT_F10_EH_HOLDERS）可见、十大流通榜**不可见**的 nat/big/ss
         持股 ⇒ 限售/非流通（大基金定增锁定 18 个月、战投、发起人股）。原口径硬缺口：
         锁定股不进「十大流通股东」排名，季报流通通道最长漏 18 个月。占比口径=占总股本%。
         注意：「退出」**不计分**（锁定股退出十大股东最常见是**解禁转流通**，非减持）；
      ③ ann 公告通道 = 股东增减持 + 定增获配（T+1，比季报快 1-3 个月）。窗口 365 天，
         窗口内参与计分并置 annFresh=True；超窗口仍保留 annDir/annNotice 供展示「时间点」。
    ★ 硬约束（research 文档 §7.4「实盘红线」）：
      1) 身份只取法定披露（十大股东/十大流通股东/增减持·定增公告）—— ETF 申赎、
         估算资金流一律不进本节点的 nat/big/ss 口径（ETF 另见 national_etf_share 节点）；
      2) NOTICE_DATE/公告日 ≤ 信号日（无未来函数，由 `_national_flow` 保证）；
      3) 季报滞后 1-3 月（公告通道 T+1）→ 仍非实时信号；看不见前十大之后的仓位。
    ★ 关键口径：「退出」= 曾进前十大、现**连续 ≥2 期缺席**（每季披露，连续缺席即已退出）。
       否则会把 2015 年一次新进一路带到 2026 年 —— 实测 002371 国家队披露停在 2021Q1、
       300308 停在 2020Q2，与 research 文档「汇金 2015 后个股可见度下降、转向 ETF」一致。
    ★ 计分：flowScore = 50 + Σ(渠道权重×方向)，国家队/大基金 1.0、社保 0.9；
       流入按连续确认期数放大 1.35（国家队 ≥3 期、大基金/社保 ≥2 期才算 strong）；
       流出扣满权重、退出按 0.6 折算（可能仅掉出十名之外）。

    config：
      sourceNode  上游节点 id（缺省 n_holdings_top5；也接 n_industry_scan / n_inst_pool）
      mode        annotate（默认，只贴标签、保持上游顺序）/ filter（按下面门槛筛）
      requireNat  filter 下要求国家队「流入」
      requireBig  filter 下要求大基金「流入」
      minScore    filter 下要求 flowScore ≥（默认 50）
      excludeOut  filter 下剔除国家队「流出/退出」
      requireLock filter 下要求锁定通道「流入」（十大股东新增锁定持股=定增/战投在建仓）
      requireAnn  filter 下要求公告通道「流入」（近一年增减持/定增公告净买入）
      annInWindow requireAnn 时是否只认窗口内公告（默认 true；false 会认超窗口的历史公告）
      minDirect   filter 下要求 directScore ≥（默认 0=不过滤）
      maxRows     限行（默认 200）
    输出：{as_of, judge_day, n, counts{流入,流出,退出,持稳,无}, rows:[…+natState/natStrong/
      natRatio/natChg/natEnd/natNotice/natNames/bigState/…/ssState/…/flowScore/directScore/
      lockState/lockKind/lockRatio/lockEnd/lockNotice/lockTypes/lockNames/
      annState/annDir/annKind/annNotice/annFresh/annN/annNames/annDetail/flowLabel/semi]}
    """
    cfg = dict(node.config or {})
    src_id = str(cfg.get("sourceNode") or "n_holdings_top5")
    src = ctx.get(src_id)
    if not isinstance(src, dict) or not src.get("rows"):
        src = _upstream_rows(inputs, (src_id,)) or src
    src = src if isinstance(src, dict) else {"rows": []}
    rows = [dict(r) for r in (src.get("rows") or [])]
    d = _national_flow_data()
    if not d or not d.get("snap"):
        ctx.notes.append("[%s] ✗ 缺 data/national_flow_hist.json（国家队/大基金数据资产）" % node.id)
        out = dict(src)
        out.update({"available": False, "rows": rows,
                    "note": "缺数据资产：先跑 smalltools/national_flow.py --build"})
        ctx.stage(node.id, out)
        return out
    snap = d.get("snap") or {}
    cnt = {"流入": 0, "流出": 0, "退出": 0, "持稳": 0, "无": 0}
    lkc = {"流入": 0, "流出": 0, "退出": 0, "持稳": 0, "无": 0}
    anc = {"流入": 0, "流出": 0, "历史": 0, "无": 0}
    for r in rows:
        s = snap.get(_etf_code6(r.get("code"))) or {}
        st = s.get("natState") or "无"
        cnt[st] = cnt.get(st, 0) + 1
        lkc[s.get("lockState") or "无"] = lkc.get(s.get("lockState") or "无", 0) + 1
        _an = s.get("annState") or "无"
        if _an != "无" and not s.get("annFresh"):
            _an = "历史"
        anc[_an] = anc.get(_an, 0) + 1
        r.update({"natState": st, "natStrong": bool(s.get("natStrong")),
                  "natRatio": s.get("natRatio"), "natChg": s.get("natChg"),
                  "natEnd": s.get("natEnd"), "natNotice": s.get("natNotice"),
                  "natNames": s.get("natNames") or [],
                  "bigState": s.get("bigState") or "无", "bigStrong": bool(s.get("bigStrong")),
                  "bigRatio": s.get("bigRatio"), "bigChg": s.get("bigChg"),
                  "bigEnd": s.get("bigEnd"), "bigNotice": s.get("bigNotice"),
                  "ssState": s.get("ssState") or "无", "ssRatio": s.get("ssRatio"),
                  # ① 锁定通道（十大股东可见/流通榜不可见＝限售，如大基金定增锁定中）
                  "lockState": s.get("lockState") or "无",
                  "lockStrong": bool(s.get("lockStrong")),
                  "lockKind": s.get("lockKind") or "", "lockRatio": s.get("lockRatio"),
                  "lockEnd": s.get("lockEnd"), "lockNotice": s.get("lockNotice"),
                  "lockTypes": s.get("lockTypes") or [], "lockNames": s.get("lockNames") or [],
                  # ② 公告通道（股东增减持/定增获配，T+1）
                  "annState": s.get("annState") or "无", "annDir": s.get("annDir") or "",
                  "annKind": s.get("annKind") or "", "annRatio": s.get("annRatio"),
                  "annNotice": s.get("annNotice") or "", "annEnd": s.get("annEnd") or "",
                  "annSrc": s.get("annSrc") or "", "annFresh": bool(s.get("annFresh")),
                  "annN": s.get("annN", 0), "annNames": s.get("annNames") or [],
                  "annDetail": s.get("annDetail") or [],
                  "flowScore": s.get("flowScore", 50.0),
                  "directScore": s.get("directScore", 50.0),
                  "flowLabel": s.get("flowLabel") or "无披露",
                  "semi": bool(s.get("semi"))})
    if str(cfg.get("mode") or "annotate").lower() == "filter":
        min_score = float(cfg.get("minScore", 50) or 0)
        req_nat = _bool_cfg(cfg.get("requireNat"), False)
        req_big = _bool_cfg(cfg.get("requireBig"), False)
        ex_out = _bool_cfg(cfg.get("excludeOut"), False)
        # 直接持股通道（2026-09-13 v2）：锁定持股 / 近一年公告增持
        req_lock = _bool_cfg(cfg.get("requireLock"), False)
        req_ann = _bool_cfg(cfg.get("requireAnn"), False)
        min_direct = float(cfg.get("minDirect", 0) or 0)
        ann_win_only = _bool_cfg(cfg.get("annInWindow"), True)

        def _keep(r):
            if req_nat and r.get("natState") != "流入":
                return False
            if req_big and r.get("bigState") != "流入":
                return False
            if ex_out and r.get("natState") in ("流出", "退出"):
                return False
            if req_lock and r.get("lockState") != "流入":
                return False
            if req_ann:
                if r.get("annState") != "流入":
                    return False
                if ann_win_only and not r.get("annFresh"):
                    return False          # 超窗口的公告只是「历史时间点」，不能当买入信号
            if min_direct and float(r.get("directScore") or 0) < min_direct:
                return False
            return float(r.get("flowScore") or 0) >= min_score

        rows = [r for r in rows if _keep(r)]
    rows = rows[:int(cfg.get("maxRows", 200) or 200)]
    out = dict(src)
    out.update({"as_of": src.get("as_of") or ctx.asof, "available": True,
                "judge_day": d.get("judge_day"), "built": d.get("built"),
                "rule": d.get("rule"), "states": d.get("states"),
                "n": len(rows), "counts": cnt,
                "counts_lock": lkc, "counts_ann": anc, "rows": rows})
    ctx.stage(node.id, out)
    ctx.notes.append("[%s] 🏛️ 国家队/大基金(%s): %d 只 → 流入 %d / 流出 %d / 退出 %d / 持稳 %d"
                     " ｜锁定 流入%d ｜公告 流入%d"
                     % (node.id, d.get("judge_day"), len(rows),
                        cnt["流入"], cnt["流出"], cnt["退出"], cnt["持稳"],
                        lkc["流入"], anc["流入"]))
    return out


# ══════════════════════════════════════════════════════════════════════════
# 国家队（汇金）宽基 ETF 份额动向（national_etf_share，2026-09-13 新增）
#   规则出处：E:\Android\work\dev\选股思路\国家队资金研究.md、
#             机构突破指南.md（§8 FundFlowAnalyzer 流入/流出扫描）
#   数据资产：data/etf_share_signal.json（当日拐点信号，smalltools/_etf_share_flow.py）
#             data/etf_share_hist.json（逐只宽基 ETF 份额四象限 + 持有人结构）
#   ★ 与 national_flow 的分工（互补，勿合并）：
#     national_flow 读「十大流通股东」——**个股**级、季报滞后、汇金 2015 后披露稀少；
#     national_etf_share 读「宽基 ETF 份额」——**市场/宽基**级、每日可观测；
#     汇金 2015 年后主要借道宽基 ETF，份额(申赎)才是其进出的直接计量。
#   ★ 判定算法单一事实源 = smalltools/_etf_share_flow.py；资产内 judge 已含结论，
#     Python 节点 / Kotlin 节点 / 推送表三处只读不算，避免口径漂移。
#   ★ 四象限（份额 vs 单位净值）：份额↑&价↓=低位承接(买) / 份额↓&价↑=高位派发(卖)；
#     汇金身份取**年度报告**§9.2「期末上市基金前十名持有人」（半年报无此子项，只能年报点名）。
#   ★ 本节点是**市场级横幅**：只贴标签、不改上游顺序、不筛行。
# ══════════════════════════════════════════════════════════════════════════

_ETF_SHARE_SIGNAL_FILE = os.path.join(_REPO_ROOT, "data", "etf_share_signal.json")
_ETF_SHARE_HIST_FILE = os.path.join(_REPO_ROOT, "data", "etf_share_hist.json")
_ETF_SHARE_SIGNAL_MEM = {"key": None, "data": None}
_ETF_SHARE_HIST_MEM = {"key": None, "data": None}


def _etf_share_signal():
    """当日 ETF 份额拐点信号（data/etf_share_signal.json）。缺失返回 None。"""
    return _load_json_lazy(_ETF_SHARE_SIGNAL_FILE, _ETF_SHARE_SIGNAL_MEM)


def _etf_share_hist():
    """宽基 ETF 份额历史 + 持有人（data/etf_share_hist.json）。缺失返回 None。"""
    return _load_json_lazy(_ETF_SHARE_HIST_FILE, _ETF_SHARE_HIST_MEM)


@register("national_etf_share")
def _national_etf_share_node(ctx, node, inputs):
    """国家队（汇金）宽基 ETF 份额动向：市场级横幅，透传上游 rows，不改顺序、不筛行。

    config：
      sourceNode  上游节点 id（缺省取第一个带 rows 的上游；仅作透传）
      maxFunds    逐只 ETF 明细条数（默认 10）
      emitFunds   是否附带 funds 明细（默认 true；false 只回 judge 摘要）
    输出（在上游输出之外追加）：
      {available, updated, verdict, level, lines[],
       quarterly{current,at,net_sub,turns[]}, lastTurn{at,dir,net_sub},
       huijin{code,pct,names}, attr{...}, daily{...},
       dailyLead{from,to,n,outflow[],inflow[]}, recentDaily{from,to,d_pct,lead,board},
       push, why[],
       funds:[{code,name,last,dSharesPct,dNavPct,netSub,quadrant}], rule}
    缺失资产时 available=false 并透传上游（不阻断链路）。
    """
    cfg = dict(node.config or {})
    src_id = str(cfg.get("sourceNode") or "")
    src = ctx.get(src_id) if src_id else None
    if not isinstance(src, dict) or not src.get("rows"):
        src = _upstream_rows(inputs, (src_id,) if src_id else ()) or src
    src = src if isinstance(src, dict) else {}
    sig = _etf_share_signal()
    j = (sig or {}).get("judge") or {}
    if not sig or not j.get("lines"):
        ctx.notes.append("[%s] ✗ 缺 data/etf_share_signal.json（国家队ETF份额资产）" % node.id)
        out = dict(src)
        out.update({"available": False,
                    "note": "缺数据资产：先跑 smalltools/_etf_share_flow.py（或 --snap）"})
        ctx.stage(node.id, out)
        return out
    max_funds = int(cfg.get("maxFunds", 10) or 10)
    funds = []
    if _bool_cfg(cfg.get("emitFunds"), True):
        for code, w in ((_etf_share_hist() or {}).get("width") or {}).items():
            per = w.get("periods") or []
            last = per[-1] if per else {}
            funds.append({"code": code, "name": w.get("name") or "",
                          "last": last.get("end"),
                          "dSharesPct": last.get("d_shares_pct"),
                          "dNavPct": last.get("d_nav_pct"),
                          "netSub": last.get("net_sub"),
                          "quadrant": last.get("quadrant")})
        funds.sort(key=lambda x: (x.get("last") or "", x.get("code") or ""), reverse=True)
        funds = funds[:max_funds]
    q = j.get("quarterly") or {}
    lt = j.get("last_turn") or {}
    out = dict(src)
    out.update({
        "as_of": src.get("as_of") or ctx.asof,
        "available": True,
        "updated": sig.get("as_of"),
        "verdict": j.get("verdict"), "level": j.get("level"),
        "lines": j.get("lines") or [],
        "quarterly": q,
        "lastTurn": ({"at": lt.get("at"), "dir": lt.get("dir"),
                      "netSub": lt.get("net_sub")} if lt else None),
        "huijin": j.get("huijin"), "attr": j.get("attr"),
        "attrCode": j.get("attr_code"), "daily": j.get("daily"),
        "dailyLead": j.get("daily_lead"), "recentDaily": j.get("recent_daily"),
        "push": bool(sig.get("push")), "why": sig.get("why") or [],
        "funds": funds,
        "rule": ("宽基ETF份额(申赎)四象限：份额↑&价↓=低位承接(买) / 份额↓&价↑=高位派发(卖)；"
                 "汇金身份取年报§9.2前十名持有人（法定披露，滞后；半年报无此子项）；"
                 "日频快照每交易日追加，季度披露给方向、日频给拐点时点"),
    })
    ctx.stage(node.id, out)
    # 横幅取「季度方向 + 日频近端」两条：季度给方向、日频给拐点时点（9.11 净申购等）
    ls = [x for x in (j.get("lines") or []) if x]
    core = ([ls[0]] if ls else [])
    for x in ls:
        if ("日频净申购领先" in x or "背离" in x) and x not in core:
            core.append(x)
    if len(core) < 2:
        for x in ls[1:]:
            if x.startswith("日频") and x not in core:
                core.append(x)
                break
    ctx.notes.append("[%s] 🏛️ 国家队ETF份额: %s（置信 %s）｜%s"
                     % (node.id, j.get("verdict"), j.get("level"), "；".join(core[:2])))
    return out


@register("etf_holdings_rank")
def _etf_holdings_rank_node(ctx, node, inputs):
    """ETF 持股 top5：被多只核心（行业/主题）ETF 前五重仓覆盖的个股排行。

    输入：`data/etf_holdings.json` 的 `stocks` 覆盖矩阵（排行本身无需行情）。
    config：topN=10、minCoverage=2、industryOnly=true、baseThemes=宽基、
      embedBars=true、barsLimit=140、minBars=60（内嵌行情供下游止损定价）、
      strategyText=""（发布口径文案）。
    输出：{as_of, updated, fundsTotal, stocksTotal, rows:[{code,name,n,funds[],themes[],
      sumRatio,pos60,stopPct 建议口径}], note}
    """
    cfg = dict(node.config or {})
    top_n = int(cfg.get("topN", 10))
    min_cov = int(cfg.get("minCoverage", 2))
    ind_only = _bool_cfg(cfg.get("industryOnly"), True)
    base_themes = set(x.strip() for x in str(cfg.get("baseThemes", "宽基")).split(",") if x.strip())
    d = _etf_holdings_data()
    if not d:
        ctx.notes.append("[%s] ✗ 缺 data/etf_holdings.json（ETF 持股 top5 数据资产）" % node.id)
        out = {"as_of": ctx.asof, "available": False, "rows": [],
               "note": "缺 data/etf_holdings.json：请先跑 smalltools/screen/etf_holdings.py update"}
        ctx.stage(node.id, out)
        return out
    funds = {}
    for f in d.get("funds") or []:
        funds[_etf_code6(f.get("code"))] = f
    stocks = d.get("stocks") or {}
    rows = []
    for code, st in stocks.items():
        fl = [_etf_code6(x) for x in (st.get("funds") or []) if _etf_code6(x) in funds]
        if ind_only:
            fl = [x for x in fl if str(funds[x].get("theme") or "") not in base_themes]
        if len(fl) < min_cov:
            continue
        themes = list(dict.fromkeys(str(funds[x].get("theme") or "") for x in fl))
        rows.append({
            "code": _etf_prefixed(code), "code6": _etf_code6(code),
            "name": st.get("name") or "", "n": len(fl),
            "funds": [str(funds[x].get("name") or x) for x in fl],
            "themes": [t for t in themes if t],
            "sumRatio": round(float(st.get("sum_ratio") or 0), 2),
            "pos60": st.get("pos60"),
        })
    rows.sort(key=lambda r: (-r["n"], -r["sumRatio"],
                             r["pos60"] if isinstance(r["pos60"], (int, float)) else 0.0))
    rows = rows[:top_n]
    # 附近期行情（内嵌 bars）→ 下游 stop_loss_vote target=picks 可直接定价；无行情则留空降级
    embed = _bool_cfg(cfg.get("embedBars"), True)
    if embed:
        cache = ctx.cache or {}
        bars_limit = int(cfg.get("barsLimit", 140))
        min_bars = int(cfg.get("minBars", 60))
        miss = 0
        for r in rows:
            snaps = _etf_snaps_for(cache, r["code6"], max(25, min_bars))
            if not snaps:
                miss += 1
                continue
            closes = [float(x.get("close") or 0) for x in snaps]
            r["bars"] = _bars_pack(snaps, bars_limit)
            r["date"] = snaps[-1].get("date", "")
            r["close"] = round(closes[-1], 3)
        if miss:
            ctx.notes.append("[%s] ⚠ %d 只覆盖股无本地行情（止损仅按固定比例降级）"
                             % (node.id, miss))
    out = {"as_of": ctx.asof, "available": True, "updated": d.get("updated", ""),
           "fundsTotal": len(funds), "stocksTotal": len(stocks), "rows": rows,
           "industryOnly": ind_only, "minCoverage": min_cov,
           "note": ("ETF 前五重仓覆盖矩阵（季报级）：n=覆盖该股的行业ETF数；"
                    + ("仅被宽基覆盖的个股已剔除。" if ind_only else "")),
           "strategy": cfg.get("strategyText") or ""}
    ctx.stage(node.id, out)
    ctx.notes.append("[%s] 🧺 ETF 持股 top5: %d 只（覆盖≥%d 只行业ETF）"
                     % (node.id, len(rows), min_cov))
    return out


# 2026-12-20：control_identify 老 usecase 已删，节点注册同步移除（实现保留供回溯）。
def _control_identify_node(ctx, node, inputs):
    """控盘识别（2026-09-30）：对「四周期+ETF全行业+ETFtop5」选股并集逐只标注控盘性质
    （游资主导 / 单主力控盘 / 多机构·多主力共持 / 无控盘），输出 controlHits 供下游
    generate_orders 加减分（不拦截）。详见 docs/选股思路/如何识别高控盘.md。"""
    try:
        from node import control_identify as ci 
    except Exception as e:  # noqa
        ctx.notes.append("[%s] 控盘识别模块导入失败：%s" % (node.id, e))
        out = {"available": False, "controlHits": {}, "note": str(e)}
        ctx.stage(node.id, out)
        return out
    store, snap, inst, pool = ci._load()
    codes = ci._union_codes()
    hits = {}
    for c in codes:
        r = ci.classify(c, store, snap, inst)
        if r:
            hits[c] = {"name": r["name"], "label": r["label"],
                       "score_delta": r["score_delta"], "reasons": r["reasons"]}
    out = {"available": True, "controlHits": hits, "n": len(hits)}
    ctx.stage(node.id, out)
    ctx.notes.append("[%s] 控盘识别 %d 只：%s" % (
        node.id, len(hits),
        ", ".join("%s=%s(%+d)" % (h["name"], h["label"], h["score_delta"]) for h in hits.values())))
    return out


@register("etf_industry_scan")
def _etf_industry_scan_node(ctx, node, inputs):
    """ETF 全行业扫描：行业/主题 ETF → 前五重仓 → 逐股低吸打分 → topN。

    行情的取数顺序：ctx.cache[code].snaps → data/etf_top5_hist.json 全史日K。
    输出行内嵌 `bars`（近 barsLimit 根），供下游 `stop_loss_vote target=picks` 直接定价。

    config：topN=10、minScore=5.0、minBars=60、ddWin=60、industryOnly=true、
      baseThemes=宽基、excludeStar=true、barsLimit=140、embedBars=true、
      minETF=1（至少被 1 只行业ETF 前五重仓）、strategyText=""
      + 大盘自适应：marketAdapt=true、indexCode=sh000300、oscScoreAdd=1.0、
        oscPos60Max=-12、bearishPause=true。
    """
    cfg = dict(node.config or {})
    top_n = int(cfg.get("topN", 10))
    min_score = float(cfg.get("minScore", 5.0))
    min_bars = int(cfg.get("minBars", 60))
    dd_win = int(cfg.get("ddWin", 60))
    min_etf = int(cfg.get("minETF", 1))
    ind_only = _bool_cfg(cfg.get("industryOnly"), True)
    base_themes = set(x.strip() for x in str(cfg.get("baseThemes", "宽基")).split(",") if x.strip())
    ex_star = _bool_cfg(cfg.get("excludeStar"), True)
    bars_limit = int(cfg.get("barsLimit", 140))
    embed = _bool_cfg(cfg.get("embedBars"), True)
    # 大盘三态自适应（回答「ETF 选股要不要看大盘」）：BULLISH 正常 / OSCILLATION 提门槛且要求更低吸 /
    # BEARISH 暂停开仓仅观察。门控取自沪深300（与 n_market / etf_gate 同口径）。
    cache = ctx.cache or {}
    mkt = (_etf_market_state(cache, cfg.get("indexCode", "sh000300"))
           if _bool_cfg(cfg.get("marketAdapt"), True) else "OSCILLATION")
    eff_min = min_score + (float(cfg.get("oscScoreAdd", 1.0)) if mkt == "OSCILLATION" else 0.0)
    osc_pos_max = float(cfg.get("oscPos60Max", -12))
    bear_pause = bool(_bool_cfg(cfg.get("bearishPause"), True) and mkt == "BEARISH")
    d = _etf_holdings_data()
    if not d:
        ctx.notes.append("[%s] ✗ 缺 data/etf_holdings.json（ETF 全行业扫描数据资产）" % node.id)
        out = {"as_of": ctx.asof, "available": False, "rows": [],
               "note": "缺 data/etf_holdings.json：请先跑 smalltools/screen/etf_holdings.py update"}
        ctx.stage(node.id, out)
        return out

    # ① 行业/主题 ETF → 前五重仓股（候选 + 归属 ETF/主题/合计权重）
    cand = {}
    for f in d.get("funds") or []:
        theme = str(f.get("theme") or "")
        if ind_only and theme in base_themes:
            continue
        for s in f.get("top") or []:
            c6 = _etf_code6(s.get("code"))
            if not c6:
                continue
            if ex_star and c6[:2] in ("68", "69"):
                continue
            e = cand.setdefault(c6, {"name": s.get("name") or "", "etfs": [],
                                     "themes": [], "ratio": 0.0})
            fn = str(f.get("name") or f.get("code"))
            if fn not in e["etfs"]:
                e["etfs"].append(fn)
            if theme and theme not in e["themes"]:
                e["themes"].append(theme)
            e["ratio"] += float(s.get("ratio") or 0)
    cand = {k: v for k, v in cand.items() if len(v["etfs"]) >= min_etf}

    # ② 逐股取行情 + 打分
    rows, skipped = [], []
    for c6, meta in cand.items():
        snaps = _etf_snaps_for(cache, c6, min_bars)
        if not snaps:
            skipped.append(c6)
            continue
        try:
            closes = [float(x.get("close") or 0) for x in snaps]
            opens = [float(x.get("open") or 0) for x in snaps]
            highs = [float(x.get("high") or 0) for x in snaps]
            lows = [float(x.get("low") or 0) for x in snaps]
            vols = [float(x.get("volume") or 0) for x in snaps]
        except (TypeError, ValueError):
            skipped.append(c6)
            continue
        # 个股趋势闸（2026-09-30 用户需求）：避免把「无动量/破位的大市值 ETF 重仓」（如格力）
        # 当低吸标的输出（含降级观察行 → 会被推送）。要求 收盘 ≥ MA(trendGateMA) 且 20 日动量 ≥ 阈值。
        tg_ma = int(cfg.get("trendGateMA", 60) or 0)
        tg_mom = float(cfg.get("trendGateMinMom20", -6.0))
        if tg_ma > 0 and len(closes) >= tg_ma:
            _ma_g = sum(closes[-tg_ma:]) / tg_ma
            _mom_g = (closes[-1] / closes[-tg_ma] - 1) * 100 if closes[-tg_ma] else 0.0
            if closes[-1] < _ma_g or _mom_g < tg_mom:
                skipped.append(c6)
                continue
        pos60 = None
        if len(closes) >= 21:
            hi = max(closes[-dd_win:])
            if hi > 0:
                pos60 = round((closes[-1] / hi - 1) * 100, 2)
        sc = _etf_pick_score(closes, opens, highs, lows, vols, pos60)
        if not sc:
            skipped.append(c6)
            continue
        ok = bool(sc["core"] and sc["score"] >= eff_min)
        if ok and mkt == "OSCILLATION" and pos60 is not None and pos60 > osc_pos_max:
            ok = False                                  # 震荡市：只接「更深回撤」的低吸
        if ok and bear_pause:
            ok = False                                  # 熊市：暂停开仓，降级为观察
        row = {"code": _etf_prefixed(c6), "code6": c6, "name": meta["name"],
               "date": snaps[-1].get("date", ""), "close": round(closes[-1], 3),
               "score": sc["score"], "ok": ok,
               "etfs": meta["etfs"], "themes": meta["themes"],
               "sumRatio": round(meta["ratio"], 2), "pos60": pos60,
               "sar": sc["sar"], "freshUp": sc["freshUp"], "macd": sc["macd"],
               "obv": sc["obv"], "rsi6": round(sc["rsi6"], 1),
               "volRatio": sc["volRatio"], "stable": sc["stable"],
               "above5": sc["above5"], "above10": sc["above10"],
               "threeNoLow": sc["threeNoLow"], "upDay": sc["upDay"],
               # 2026-09-16 新增技术因子（ETF 全行业扫描不再只看 SAR）
               "kdj": sc.get("kdj", ""), "boll": sc.get("boll", ""),
               "cci": sc.get("cci", ""), "adx": sc.get("adx", ""),
               "maStack": sc.get("maStack", False), "maGlu": sc.get("maGlu", False),
               "ma20SlopeUp": sc.get("ma20SlopeUp", False),
               "kline": _etf_kline_desc(closes, len(closes) - 1),
               "trend": _etf_trend_label(snaps)}
        if embed:
            row["bars"] = _bars_pack(snaps, bars_limit)
        rows.append(row)

    rows.sort(key=lambda r: -r["score"])
    picked = [r for r in rows if r["ok"]][:top_n]
    degraded = not picked
    if degraded:
        picked = rows[:top_n]
    out = {"as_of": ctx.asof, "available": True, "updated": d.get("updated", ""),
           "universe": len(cand), "scanned": len(rows), "skipped": len(skipped),
           "rows": picked, "degraded": degraded, "marketState": mkt,
           "minScore": eff_min, "industryOnly": ind_only,
           "strategy": cfg.get("strategyText") or "",
           "marketNote": ("🐮 多头：正常扫描" if mkt == "BULLISH" else
                          ("🐻 空头：暂停开仓，仅输出观察清单" if mkt == "BEARISH" else
                           "↔ 震荡：门槛 +%.1f 且要求 pos60≤%.0f%%"
                           % (eff_min - min_score, osc_pos_max))),
           "note": ("行业ETF前五重仓 → 低吸打分（SAR红为硬门控；score≥%.1f 且含转折确认）"
                    % eff_min) + ("；⚠ 无达标标的，已降级输出打分前 %d（仅供观察）"
                                  % len(picked) if degraded else "")}
    ctx.stage(node.id, out)
    ctx.notes.append("[%s] 🔭 ETF 全行业扫描(%s): 候选 %d 只 → 打分 %d 只 → %s %d 只（跳过 %d 只无行情）"
                     % (node.id, mkt, len(cand), len(rows),
                        "降级观察" if degraded else "入选", len(picked), len(skipped)))
    return out


@register("etf_pure_screen")
def _etf_pure_screen_node(ctx, node, inputs):
    """纯 ETF 本体筛选：ETF 自身 RS/MACD/OBV/RSI6/250日回撤/流动性 → 底仓与做T信号。

    与 smalltools 的 dip_buy 不同：本节点筛的是 **ETF 本体**（不是成分股），
    规则直接落地 ETF选股思路.txt §1~§3 的 select_etf / base_buy / t_buy / t_sell。

    config：indexCode=sh000300、ddLo=0.40、ddHi=0.60、growthRelax=true、
      relaxLo=0.35、relaxHi=0.65、ddWin=250、rsiLo=30、rsiHi=55、rsiSell=70、
      rasWin=20、amountWin=20、volLot=100、minAmountYi=0.5、topN=5、minBars=250、
      requireRas=true、requireMacd=true、requireObv=true、strategyText=""
      + 大盘自适应：marketAdapt=true、bearishPause=true、bullLo=0.45、bullHi=0.72、bullRsiHi=60。
    """
    cfg = dict(node.config or {})
    index_code = cfg.get("indexCode", "sh000300")
    dd_lo, dd_hi = float(cfg.get("ddLo", 0.40)), float(cfg.get("ddHi", 0.60))
    if _bool_cfg(cfg.get("growthRelax"), True):
        dd_lo, dd_hi = float(cfg.get("relaxLo", 0.35)), float(cfg.get("relaxHi", 0.65))
    dd_win = int(cfg.get("ddWin", 250))
    rsi_lo = float(cfg.get("rsiLo", 30))
    rsi_hi = float(cfg.get("rsiHi", 55))
    rsi_sell = float(cfg.get("rsiSell", 70))
    ras_win = int(cfg.get("rasWin", 20))
    amt_win = int(cfg.get("amountWin", 20))
    vol_lot = float(cfg.get("volLot", 100))
    min_amt = float(cfg.get("minAmountYi", 0.5))
    top_n = int(cfg.get("topN", 5))
    min_bars = int(cfg.get("minBars", dd_win))
    req_ras = _bool_cfg(cfg.get("requireRas"), True)
    req_macd = _bool_cfg(cfg.get("requireMacd"), True)
    req_obv = _bool_cfg(cfg.get("requireObv"), True)
    # 2026-12-20：ETF 低位买点补充 —— WBO 波浪低吸（ElliotWave wave_signals）
    # 仅在「距250日高回撤≥30%」的低位且非熊市底仓暂停时生效；不改五条件原口径。
    # 回测（data/cache/_etf_cache.json 13只ETF 2015~2026，tp5/sl-8/hold60）：
    #   五条件原版 + 门控 n=0；WBO低位(n=31, 震荡/多头) 胜率87.1% PF9.32 累计+291.9% 回撤-8.5%。
    # 样本高度集中在 2016/2022 底部（有效事件≈3段），仅作低位补充信号，默认可在 XML 关闭。
    _wbo_low = _bool_cfg(cfg.get("wboLowBuy"), True)
    try:
        from wave.elliott_wave import wave_signals as _wave_signals
    except Exception:  # noqa: BLE001
        _wave_signals = None
    try:
        from util.stock_filter import is_etf as _is_etf_code
    except Exception:  # noqa: BLE001
        def _is_etf_code(code):
            return str(code or "")[-6:][:2] in ("51", "56", "58", "15", "16", "18")

    cache = ctx.cache or {}
    # 大盘三态自适应（回答「ETF 选股要不要看大盘」）：
    #   BULLISH  → 位置门槛放宽（ddLo~ddHi→bullLo~bullHi、rsiHi→bullRsiHi），回撤不必那么深；
    #   OSCILLATION → 标准档（思路文档原口径）；
    #   BEARISH  → 底仓 base_buy 全部关闭，仅保留做 T（tBuy/tSell）观察。
    mkt = (_etf_market_state(cache, index_code)
           if _bool_cfg(cfg.get("marketAdapt"), True) else "OSCILLATION")
    if mkt == "BULLISH":
        dd_lo, dd_hi = float(cfg.get("bullLo", 0.45)), float(cfg.get("bullHi", 0.72))
        rsi_hi = float(cfg.get("bullRsiHi", 60))
    bear_pause = bool(_bool_cfg(cfg.get("bearishPause"), True) and mkt == "BEARISH")
    # 宽基 ETF（β 标的，思路文档口径：宽基只用来做 T，不作低位底仓）：行内打 broad 标记；
    # excludeBroadBaseBuy=true 时禁止其 baseBuy（本地 13 只池以宽基为主，故默认 false）。
    broad_set = set(_etf_code6(x) for x in str(cfg.get(
        "broadCodes",
        "510300,159915,510050,510500,510180,510880,159919,510330,510900,159901,159905,159949"
    )).split(",") if x.strip())
    excl_broad = _bool_cfg(cfg.get("excludeBroadBaseBuy"), False)
    bench = ((cache.get(index_code) or {}).get("snaps") or [])
    bench_closes = [float(x.get("close") or 0) for x in bench]
    rows, skipped = [], []
    for code, ent in cache.items():
        if str(code).startswith("sh000") or str(code).startswith("sz399"):
            continue
        snaps = (ent or {}).get("snaps") or []
        if len(snaps) < min_bars or len(bench_closes) < ras_win + 1:
            skipped.append(code)
            continue
        try:
            closes = [float(x.get("close") or 0) for x in snaps]
            opens = [float(x.get("open") or 0) for x in snaps]
            highs = [float(x.get("high") or 0) for x in snaps]
            lows = [float(x.get("low") or 0) for x in snaps]
            vols = [float(x.get("volume") or 0) for x in snaps]
        except (TypeError, ValueError):
            skipped.append(code)
            continue
        c = closes[-1]
        h250 = max(closes[-dd_win:])
        if h250 <= 0:
            skipped.append(code)
            continue
        dd = c / h250                                    # 1.0=在250日高点；0.4~0.6=低位
        rsi6 = _etf_rsi(closes, 6)[-1]
        dif = _etf_ema(closes, 12)
        dea = _etf_ema(dif, 9)
        macd_bar = (dif[-1] - dea[-1]) * 2
        prev_bar = ((dif[-2] - dea[-2]) * 2) if len(dif) > 1 else macd_bar
        macd_t = _etf_macd_text(closes)
        obv_t = _etf_obv_text(closes, vols) or ""
        slopes = _ras_slope_series(closes, bench_closes, ras_win)
        g2r = bool(len(slopes) >= 2 and slopes[-2] < 0 <= slopes[-1])
        lo250 = min(lows[-dd_win:])
        amt_yi = (sum(vols[-amt_win + i] * closes[-amt_win + i] * vol_lot
                      for i in range(amt_win)) / float(amt_win) / 1e8)
        cond_ras = (g2r or not req_ras)
        cond_macd = (dif[-1] > dea[-1] or not req_macd)
        cond_obv = (obv_t == "OBV上行" or not req_obv)
        cond_rsi = (rsi_lo <= rsi6 <= rsi_hi)
        cond_pos = (dd_lo <= dd <= dd_hi)
        cond_amt = (amt_yi >= min_amt)
        base_buy = bool(cond_ras and cond_macd and cond_obv and cond_rsi and cond_pos and cond_amt)
        if bear_pause:
            base_buy = False                            # 熊市：底仓关闭，只留做 T
        # WBO 低位买点（2026-12-20）：距250日高回撤≥30%（dd<=0.70）且当前 bar 出现波浪低吸/突破
        wbo_low_buy = False
        if (_wbo_low and _wave_signals is not None and _is_etf_code(code)
                and not bear_pause and dd <= 0.70):
            try:
                _ws = _wave_signals(highs, lows, closes, mode="both", adaptive=True, k=3.0)
                wbo_low_buy = (len(closes) - 1) in _ws
            except Exception:  # noqa: BLE001
                wbo_low_buy = False
        if wbo_low_buy:
            base_buy = True
        is_broad = _etf_code6(code) in broad_set
        if is_broad and excl_broad:
            base_buy = False                            # 宽基：只做 T，不作低位底仓
        # 2026-12-21：KDJ(9,3,3) 叠加 ETF 做T（回测：ETF 红区超买J>=80 反T PF 1.68、
        # 绿区超卖J<=20/KD死叉更优、绿区KD金叉不追；个股无显著增益）。
        kdj_k, kdj_d, kdj_j = _etf_kdj(closes, highs, lows)
        _kd_gold = kdj_k > kdj_d
        _macd_state = ("red_to_green" if (prev_bar > 0 >= macd_bar) else
                       ("green_to_red" if (prev_bar <= 0 < macd_bar) else
                        ("red" if macd_bar > 0 else "green")))
        ma20 = (sum(closes[-20:]) / 20.0) if len(closes) >= 20 else c
        # 2026-12-20 用户口径：ETF 做T只在大盘震荡/向上（OSCILLATION/BULLISH）；
        # 大盘下跌趋势（BEARISH）→ 禁止低吸 t_buy，直接给清仓信号 tSell/clear。
        if mkt == "BEARISH":
            t_buy = False
            t_sell = True
        else:
            # KDJ 确认：低吸要求超卖(J<=20)或 KD 金叉；高抛在红区要求超买/金叉、绿区要求超卖/死叉
            _kdj_buy_ok = (kdj_j <= 20.0 or _kd_gold)
            _kdj_sell_ok = ((kdj_j >= 80.0 or _kd_gold) if macd_bar > 0
                            else (kdj_j <= 20.0 or not _kd_gold))
            t_buy = bool(rsi6 <= rsi_lo and macd_bar < prev_bar and _kdj_buy_ok)
            t_sell = bool(rsi6 >= rsi_sell and macd_bar > prev_bar and _kdj_sell_ok)
            if _macd_state == "red_to_green":
                t_sell = True          # 红转绿：卖多留少（降仓信号）
        # 2026-12-21：暴跌/弱势清仓（绿柱且跌破 MA20）或大盘 BEARISH
        _etf_clear = bool(mkt == "BEARISH" or (macd_bar <= 0 and c < ma20))
        pos_score = (2.0 if dd <= dd_lo + 0.08 else
                     (1.5 if dd <= dd_lo + 0.16 else 1.0)) if cond_pos else 0.0
        score = ((2.0 if g2r else 0.0) + (2.0 if dif[-1] > dea[-1] else 0.0)
                 + (1.5 if obv_t == "OBV上行" else 0.0)
                 + (1.0 if cond_rsi else 0.0) + pos_score
                 + (2.0 if wbo_low_buy else 0.0))
        rows.append({
            "code": code, "name": ent.get("name") or code, "date": snaps[-1].get("date", ""),
            "close": round(c, 3), "dd250": round(dd, 3), "pos250": round(dd * 100, 1),
            "rsi6": round(rsi6, 1), "macd": macd_t, "obv": obv_t,
            "rasGreen2Red": g2r, "rasSlope": round(slopes[-1], 6) if slopes else None,
            "amountYi": round(amt_yi, 2), "minAmountYi": min_amt, "broad": is_broad,
            "baseBuy": base_buy, "wboLowBuy": wbo_low_buy, "tBuy": t_buy, "tSell": t_sell,
            "clear": _etf_clear, "etfRegime": mkt, "score": round(score, 2),
            "macdState": _macd_state, "kdjK": round(kdj_k, 1), "kdjD": round(kdj_d, 1),
            "kdjJ": round(kdj_j, 1),
            "positionHint": ("清仓（绿柱跌破MA20）" if (macd_bar <= 0 and c < ma20) else
                             ("卖多留少（红转绿降仓）" if _macd_state == "red_to_green" else
                              ("转红分批加回（优先回原仓，单次≤3成）" if _macd_state == "green_to_red" else ""))),
            "gates": {"ras": cond_ras, "macd": cond_macd, "obv": cond_obv,
                      "rsi": cond_rsi, "pos": cond_pos, "amount": cond_amt},
            "kline": _etf_kline_desc(closes, len(closes) - 1),
            "trend": _etf_trend_label(snaps),
            "exit": {"tpRsi": 75.0, "sl250": round(lo250 * 0.95, 3),
                     "note": "底仓止盈: RSI6>75 或 RS转绿；底仓止损: 跌破250日低点下方5%"}})
    rows.sort(key=lambda r: (-r["score"], r["dd250"]))
    n_base = len([r for r in rows if r["baseBuy"]])
    picked = [r for r in rows if r["baseBuy"]][:top_n]
    degraded = not picked
    if degraded:
        picked = rows[:top_n]
    watch = [r for r in rows if not r["baseBuy"]][:top_n]
    out = {"as_of": ctx.asof, "available": bool(bench_closes), "bench": index_code,
           "pool": len(cache), "scanned": len(rows), "skipped": len(skipped),
           "rows": picked, "watch": watch, "degraded": degraded, "nBaseBuy": n_base,
           "marketState": mkt,
           "marketNote": ("🐮 多头：位置门槛放宽到 %.2f~%.2f / RSI上限 %.0f" % (dd_lo, dd_hi, rsi_hi)
                          if mkt == "BULLISH" else
                          ("🐻 空头：底仓关闭，仅保留做 T 观察" if mkt == "BEARISH" else
                           "↔ 震荡：标准档 %.2f~%.2f" % (dd_lo, dd_hi))),
           "rule": {"ddWindow": dd_win, "ddRange": [dd_lo, dd_hi],
                    "rsi6": [rsi_lo, rsi_hi], "rsiSell": rsi_sell,
                    "rasWin": ras_win, "minAmountYi": min_amt},
           "strategy": cfg.get("strategyText") or "",
           "note": ("纯ETF本体筛选：baseBuy=五个门控全过（本次达标 %d 只）" % n_base) + (
               "；⚠ 无达标标的，已降级输出打分前 %d（仅供观察）" % len(picked) if degraded else "")}
    ctx.stage(node.id, out)
    ctx.notes.append("[%s] 🎯 纯ETF筛选: 池 %d → 可判 %d → base_buy %d 只（跳过 %d 只样本不足）"
                     % (node.id, len(cache), len(rows), n_base, len(skipped)))
    return out


# ──────────────────────────────────────────────────────────────────────────
# 做T链路入口：t_trade_import（对齐 APK T_TradeImportNode）
#
# 其余 t_trade / real_holding 节点（t_holdings_load / t_inst_intent /
# t_signal_synthesize / t_recommend_save / t_trade_eval / sector_leader_analysis /
# t1_auto_sell）的 Kotlin 实现全部依赖 Android Room 持仓库
# （realPositionDao / strategyTradeOrderDao / tTradeRecordDao）+ 实时行情 +
# 分时 + 墙上时钟时段，PC 回测环境无对应数据源（已实测：手机镜像
# real_positions / strategy_trade_orders / t_trade_records 三张表均为空），
# 因此按既有约定在 _passthrough 中声明式降级（原因见 _PASSTHROUGH_WHY），
# 不做「永远跑不出结果」的空实现。
# ──────────────────────────────────────────────────────────────────────────
@register("t_trade_import")
def _n_t_trade_import(ctx, node, inputs):
    """做T交易日导入：对齐 T_TradeImportNode 的 isTradingDay/tradeDate 语义。

    PC 口径按 ctx.asof 的工作日近似（无 A 股节假日表；节假日会误判为交易日，
    但下游 t_holdings_load 因无持仓库仍降级，不影响选股主线结论）。
    """
    d = None
    try:
        d = _dt.date.fromisoformat(str(ctx.asof or "")[:10])
    except Exception:
        pass
    is_td = True if d is None else (d.weekday() < 5)
    out = {"isTradingDay": is_td, "tradeDate": ctx.asof or "",
           "source": "asof-weekday(PC 近似)"}
    ctx.stage(node.id, out)
    ctx.stage("t_import", out)
    ctx.notes.append("[%s] 📅 做T交易日 %s：%s（PC 按工作日近似，无节假日表）"
                     % (node.id, out["tradeDate"], "✅ 交易日" if is_td else "⛔ 非交易日"))
    return out


# ══════════════════════════════════════════════════════════════════════════
# vp_quality_gate —— 统一量价/资金评估门控（2026-09-22 新增）
#
# ## 为什么注册成节点而不是各链路自己拼
#
# `NODE_IMPLS` 是「module -> fn(ctx, node, inputs)」注册表，**任何 usecase XML
# 只要在 `<Node module="vp_quality_gate"/>` 就能引用**，不必改执行引擎。
# 这样「主力在场 / 机构扫货 / 量价 / 基本面」四个维度在超短/短/中/长四类
# usecase 里是**同一套口径**，不会出现同一只票在两个 usecase 里结论相反。
#
# ## 可选参数（写在 XML 的 Node config 里）
#   period      周期，决定权重（超短/短/中/长，见 _vp_pipeline.WEIGHTS）
#   min_score   最低综合分（默认 50）
#   keep_blocked 是否保留被否决项（默认否）
#
# ⚠️ 导入失败时**静默跳过**（不注册），保证新增能力不会拖垮既有引擎 ——
#    节点未注册时 XML 引用它会被记为「未实现 module」并降级透传，而非崩溃。
# ══════════════════════════════════════════════════════════════════════════


def _register_vp_gate():
    try:
        from signals import vp_pipeline as _vp_pipeline 
        NODE_IMPLS["vp_quality_gate"] = _vp_pipeline.run
        return True
    except Exception as _e:  # noqa: BLE001
        return False


VP_GATE_REGISTERED = _register_vp_gate()


def _register_swing_bottom():
    # 波段底线扫描（swing_bottom，2026-10-22）：算法实现见 smalltools/swing/swing_bottom.py（四大功能单一事实源）
    try:
        from swing.swing_bottom import _n_sb_load, _n_sb_compute, _n_sb_output
        @register("swing_bottom_load")
        def _sb_load(ctx, node, inputs):
            return _n_sb_load(ctx, node, inputs)
        @register("swing_bottom_compute")
        def _sb_compute(ctx, node, inputs):
            return _n_sb_compute(ctx, node, inputs)
        @register("swing_bottom_output")
        def _sb_output(ctx, node, inputs):
            return _n_sb_output(ctx, node, inputs)
        return True
    except Exception as _e:  # noqa: BLE001
        return False


SB_REGISTERED = _register_swing_bottom()


def _register_ambush_pool():
    """2026-12-05：短线链「埋伏池前置」节点（PC 端 smalltools/screen/ambush_pool.py）。"""
    try:
        from screen.ambush_pool import _n_ambush_pool
        @register("ambush_pool")
        def _run(ctx, node, inputs):
            return _n_ambush_pool(ctx, node, inputs)
    except Exception:  # noqa: BLE001
        pass


def _register_wbo():
    """WBO 短线主战场（2026-11-26）：替换三态短线的三节点 DAG。"""
    try:
        from wbo.wbo_short import _n_wbo_load, _n_wbo_scan, _n_wbo_output
        @register("wbo_load")
        def _w_load(ctx, node, inputs):
            return _n_wbo_load(ctx, node, inputs)
        @register("wbo_scan")
        def _w_scan(ctx, node, inputs):
            return _n_wbo_scan(ctx, node, inputs)
        @register("wbo_output")
        def _w_output(ctx, node, inputs):
            return _n_wbo_output(ctx, node, inputs)
        return True
    except Exception as _e:  # noqa: BLE001
        return False


WBO_REGISTERED = _register_wbo()

def _register_pre_launch():
    try:
        from screen.pre_launch_scanner import _n_pl_load, _n_pl_compute, _n_pl_output
        @register('pre_launch_load')
        def _pl_load(ctx, node, inputs):
            return _n_pl_load(ctx, node, inputs)
        @register('pre_launch_compute')
        def _pl_compute(ctx, node, inputs):
            return _n_pl_compute(ctx, node, inputs)
        @register('pre_launch_output')
        def _pl_output(ctx, node, inputs):
            return _n_pl_output(ctx, node, inputs)
        return True
    except Exception as _e:
        return False

PL_REGISTERED = _register_pre_launch()

def _register_crash_recovery():
    try:
        from crash.crash_recovery import _n_cr_load, _n_cr_compute, _n_cr_output
        @register('crash_recovery_load')
        def _cr_load(ctx, node, inputs):
            return _n_cr_load(ctx, node, inputs)
        @register('crash_recovery_compute')
        def _cr_compute(ctx, node, inputs):
            return _n_cr_compute(ctx, node, inputs)
        @register('crash_recovery_output')
        def _cr_output(ctx, node, inputs):
            return _n_cr_output(ctx, node, inputs)
        return True
    except Exception as _e:
        return False

CR_REGISTERED = _register_crash_recovery()




if __name__ == "__main__":
    # 自检样例：python app/src/main/assets/usecases/usecase_pipeline.py
    import json
    cache = json.load(open(_kline_store.store_path(),
                           encoding="utf-8"))
    runner = UseCaseRunner("short_term", cache=cache, asof="2026-08-15", period="short")
    res = runner.run()
    print("方向:", res["direction"])
    print("候选池:", len(res["candidates"]))
    print("订单:", [(o["secid"], cache.get(o["secid"], {}).get("name", ""), o["score"])
                    for o in res["orders"]])
    print("降级记录:", len(res["notes"]))


# ── 做T链路 PC 端注册（2026-10-07）：让与 APK 同一份 t_trade_pipeline.xml 在 PC 守护也能跑通 ──
try:
    import os as _ttos, sys as _ttsys
    def _tt_repo():
        d = _ttos.path.dirname(_ttos.path.abspath(__file__))
        while d and d != _ttos.path.dirname(d):
            if _ttos.path.isdir(_ttos.path.join(d, "smalltools")):
                return d
            d = _ttos.path.dirname(d)
        return _ttos.getcwd()
    _tt_root = _tt_repo()
    # 2026-10-13 修复：_t_trade_usecase / _signal_lib 内部是包形式导入
    #   `import smalltools.signals.signal_lib` / `from smalltools.kline.kline_store import ...`
    # 只把 smalltools/ 目录加进 sys.path 会报 No module named 'smalltools'
    # （守护日志表现为 "t_trade modules register skipped"，做T链路节点静默不可用）。
    # 必须同时把仓库根加入，smalltools 才能作为包被解析。
    if _tt_root not in _ttsys.path:
        _ttsys.path.insert(0, _tt_root)
    _tt_small = _ttos.path.join(_tt_root, "smalltools")
    if _tt_small not in _ttsys.path:
        _ttsys.path.insert(0, _tt_small)
    from t.t_trade_usecase import register_t_trade_modules
    register_t_trade_modules()
except Exception as _tte:
    import sys as _tts2
    _tts2.stderr.write("t_trade modules register skipped: " + str(_tte))



# ══════════════════════════════════════════════════════════════════════════
# A/B 复盘沉淀节点接主链（2026-10-25 补齐 Python 端）
#   cyclical_tag / main_force_score 此前**只有 Kotlin 注册**（ReviewPickNodes.kt），
#   PC/exe 跑 short_term_*_bullish_pipeline.xml 时被记为「未实现 module」降级透传，
#   于是同一条链在 APK 有周期打标+主力调分、在 PC 没有。此处补齐，逐条对齐 Kotlin。
# ══════════════════════════════════════════════════════════════════════════
# 与 Kotlin MainForceScoreNode.DELTA 一一对应（回测 smalltools/flow/mf_dump_backtest.py 标定）
MF_SCORE_DELTA = {'DUMP': -8.0, 'PULL': 0.0, 'WASH': 9.0, 'BUILD': 5.0, 'NONE': 0.0}
MF_SCORE_ENV_MULT = {
    'bullish': {'PULL': 1.0, 'WASH': 0.9, 'BUILD': 0.8},
    'oscillation': {'PULL': 1.0, 'WASH': 1.2, 'BUILD': 1.1},
    'bearish': {'PULL': 1.0, 'WASH': 1.1, 'BUILD': 1.2},
}
MF_HARD_DUMP_CHG20 = 20.0   # 硬剔除：高位（chg20>=20）且
MF_HARD_DUMP_CONF = 0.8     # 放量滞涨（conf>=0.8）→ 回测 fwd5 -3.12%/跌概率 68.6%
MF_CHASE_PENALTY = -3.0     # PULL 且判为追高/涨幅过大 → 额外扣分


def _pf_code6(v):
    # secid(8位 sh600000) 或 code6 都归一成 6 位代码
    s = str(v or '')
    if len(s) == 8 and s[:2] in ('sh', 'sz', 'bj'):
        return s[2:]
    return s[-6:] if len(s) >= 6 else s


def _register_review_pick_nodes():
    try:
        _rn = __import__('review_nodes')
    except Exception:
        return False

    @register('cyclical_tag')
    def _cyc_tag_node(ctx, node, inputs):
        # A 周期股标记：只打标、不改分数（_review_backtest a：TURN 中位 +16.59% vs 基准 +15.23%，无超额）
        cfg = dict(node.config or {})
        roe_low = float(cfg.get('roeLow', 8.0) or 8.0)
        pool = ctx.get(cfg.get('sourceNode') or 'n_smart')
        if not isinstance(pool, list):
            pool = ctx.get('n_smart') or []
        if not isinstance(pool, list) or not pool:
            return pool
        try:
            sec = _stock_sector_map() or {}
        except Exception:
            sec = {}
        perf = {}
        try:
            from market import board_peg_report as _bpr 
            codes = [_pf_code6(p[0]) for p in pool if isinstance(p, (list, tuple)) and p]
            perf = _bpr.em_perf_map(tuple(codes), log=lambda *a, **k: None) or {}
        except Exception:
            perf = {}
        n_tag, n_low, n_loss = 0, 0, 0
        for p in pool:
            cid = p[0] if isinstance(p, (list, tuple)) and p else ''
            c6 = _pf_code6(cid)
            sectors = sec.get(c6) or sec.get(cid) or []
            if not _rn.is_cyclical('', ' '.join([str(x) for x in sectors])):
                continue
            ent = perf.get(c6) or {}
            roe = ent.get('roe')
            if roe is None:
                roe = ent.get('roeTTM')
            pe = ent.get('pe')
            try:
                roe = float(roe) if roe is not None else None
                pe = float(pe) if pe is not None else None
            except Exception:
                roe, pe = None, None
            if pe is not None and roe is not None and pe <= 0 and roe <= 0:
                n_tag += 1
                n_loss += 1
            elif roe is not None and 0 < roe <= roe_low:
                n_tag += 1
                n_low += 1
        ctx.notes.append('[%s] 周期股打标 %d 只（低位 %d / 亏损 %d），分数一律不动'
                         % (node.id, n_tag, n_low, n_loss))
        return pool

    @register('main_force_score')
    def _mf_score_node(ctx, node, inputs):
        # B 主力阶段接主链：把 main_force_stage 的 rows 转成主链打分的桥
        cfg = dict(node.config or {})
        env = str(cfg.get('env') or 'oscillation')
        drop = str(cfg.get('dropDump', '1')).strip().lower() not in ('0', 'false', 'no', 'off')
        pool = ctx.get(cfg.get('sourceNode') or 'n_cyc_tag')
        if not isinstance(pool, list):
            pool = ctx.get('n_smart') or []
        if not isinstance(pool, list) or not pool:
            return pool
        # 2026-11-04 修：上游节点 id 是 `n_mf_stage`，原来只读 'main_force_stage'
        # → 恒取不到、该节点在 PC 端一直是纯 passthrough（主力阶段调分从未生效）。
        src = ctx.get('main_force_stage') or ctx.get('n_mf_stage')
        rows = src.get('rows') if isinstance(src, dict) else None
        if not rows:
            ctx.notes.append('[%s] 无 main_force_stage 数据，透传不调分' % node.id)
            return pool
        stages = {}
        for r in rows:
            if not isinstance(r, dict):
                continue
            c6 = _pf_code6(r.get('code') or r.get('secid') or '')
            if not c6:
                continue
            chg20 = r.get('chg20')
            if chg20 is None:
                chg20 = r.get('chg20d')
            try:
                chg20 = float(chg20) if chg20 is not None else None
            except Exception:
                chg20 = None
            stages[c6] = (r.get('mfStage') or 'NONE', float(r.get('mfConf') or 0.0),
                          chg20, list(r.get('mfReasons') or []))
        mults = MF_SCORE_ENV_MULT.get(env) or MF_SCORE_ENV_MULT['oscillation']
        out, n_hard, n_soft, n_chg = [], 0, 0, 0
        for p in pool:
            cid = p[0] if isinstance(p, (list, tuple)) and p else ''
            sc = float(p[1]) if isinstance(p, (list, tuple)) and len(p) > 1 else 0.0
            st = stages.get(_pf_code6(cid))
            if not st:
                out.append(p)
                continue
            stage, conf, chg20, reasons = st
            if drop and stage == 'DUMP' and conf >= MF_HARD_DUMP_CONF and (chg20 or 0.0) >= MF_HARD_DUMP_CHG20:
                n_hard += 1
                continue
            if stage == 'DUMP':
                n_soft += 1
            delta = MF_SCORE_DELTA.get(stage, 0.0) * (mults.get(stage) or 1.0) * max(conf, 0.35)
            if stage == 'PULL' and any((('追高' in x) or ('涨幅过大' in x)) for x in reasons):
                delta += MF_CHASE_PENALTY
            ns = max(0.0, min(100.0, sc + delta))
            if abs(ns - sc) >= 0.01:
                n_chg += 1
            out.append((cid, ns))
        ctx.notes.append('[%s] 主力阶段调分：高位出货硬剔除 %d，DUMP 扣分 %d，实际调分 %d'
                         % (node.id, n_hard, n_soft, n_chg))
        return out

    return True


REVIEW_PICK_NODES_REGISTERED = _register_review_pick_nodes()


def _register_nine_turn():
    """九转抄底节点（2026-10-25 用户需求：九转 Pipeline 必须加大盘行情）。

    统计依据（`smalltools/nine_turn.nine_turn_market_bt.py`，719 只 / 2015-2026）：
      TD9 全样本 T+5 胜率 53.1%/+1.14%；但「上证 MA20 上方」负期望（44.6%/-0.41%）；
      「MA20 下方 + 当日跌1~2%」赔率最优（56.1%/+2.79%/盈亏比1.78）；
      「MA20 下方 + 当日跌>2%」胜率 57.9% 但盈亏比仅 0.75（自由落体，禁）。
      「8连跌+红十字星」无增益（n=48，T+5 50.0%）→ 主信号用 TD9。
    """
    try:
        def _as_bool(v, default=True):
            if isinstance(v, bool):
                return v
            s = str(v).strip().lower()
            return default if s == "" else s not in ("false", "0", "no", "off")

        @register("nine_turn_scan")
        def _nine_turn_scan(ctx, node, inputs):
            try:
                from nine_turn.nine_turn import scan as _scan          # noqa: PLC0415
            except Exception as e:                            # noqa: BLE001
                out = {"as_of": getattr(ctx, "asof", ""), "n": 0, "rows": [],
                       "signal_today": [], "note": "九转模块不可用: %s" % e}
                ctx.notes.append("[%s] %s" % (node.id, out["note"]))
                ctx.stage(node.id, out)
                return out
            cfg = node.config or {}
            # inputs 可能是 list 或 dict（按 nodeId 索引），两种都兼容
            src = None
            if isinstance(inputs, (list, tuple)):
                src = inputs[0] if inputs else None
            elif isinstance(inputs, dict):
                src = next(iter(inputs.values()), None)
            pool = None
            if isinstance(src, dict):
                pool = [r.get("code") for r in (src.get("rows") or [])
                        if isinstance(r, dict) and r.get("code")]
            res = _scan(getattr(ctx, "asof", "") or "",
                        pool=pool or None,
                        min_td=int(cfg.get("minTd") or 9),
                        top_n=int(cfg.get("topN") or 6),
                        index_secid=cfg.get("indexCode") or "sh000001",
                        require_below_ma=_as_bool(cfg.get("requireBelowMa20"), True),
                        max_day_drop=float(cfg.get("maxDayDrop") or -3.5))
            ctx.notes.append("[%s] %s" % (node.id, res.get("note") or ""))
            ctx.stage(node.id, res)
            return res
        return True
    except Exception:                                         # noqa: BLE001
        return False


NINE_TURN_REGISTERED = _register_nine_turn()


def _register_dividend_watch():
    """高股息周期股埋伏（2026-10-27）：算法见 smalltools/dividend/dividend_watch.py。

    XML = usecases/dividend_watch_pipeline.xml（exe/PC 端跑 scan 打分；
    APK 端 DividendWatchNode 读 PC 同步的 data/dividend_watch.json 缓存展示，
    两端共用同一份 usecase XML）。
    """
    try:
        from dividend.dividend_watch import _n_dw_scan, _n_dw_output

        @register("dividend_scan")
        def _dw_scan(ctx, node, inputs):
            return _n_dw_scan(ctx, node, inputs)

        @register("dividend_output")
        def _dw_output(ctx, node, inputs):
            return _n_dw_output(ctx, node, inputs)
        return True
    except Exception:                                         # noqa: BLE001
        return False


DIVIDEND_WATCH_REGISTERED = _register_dividend_watch()


# ═══════════════ 技术指标多信号打分（2026-10-30 移植 maosheng 分支 TechSignalEngine）═══════════════
def _register_tech_signal_node():
    """6 信号 x 20 分打分（MACD(6,13,9)/WR1+WR2/RSI6/OBV+MAOBV30/SKDJ(9,3)/BIAS-QL）。

    结论前置（docs/量化统计与算法手册.md §17）：该评分对选股无正向 alpha
    （满分 120 fwd20 +1.78% 低于基线 2.28%，T+1~T+3 近随机），
    故本节点只做「扫描/展示」，不产生订单、不进选股主链、不参与做T择时。
    """
    try:
        from tech import tech_signal as _TS 
    except Exception:  # noqa
        return

    @register("tech_signal_score")
    def _tech_signal_score(ctx, node, inputs):
        top_n = int(node.config.get("topN", 50) or 0)
        min_score = int(node.config.get("minScore", 0) or 0)
        src = node.config.get("sourceNode") or "n_pool"
        first = None
        if isinstance(inputs, dict):
            first = inputs.get(src)
            if first is None and inputs:
                first = list(inputs.values())[-1]
        elif isinstance(inputs, (list, tuple)) and inputs:
            first = inputs[0]
        codes = []
        if isinstance(first, (list, tuple)):
            codes = list(first)
        elif isinstance(first, dict) and isinstance(first.get("codes"), list):
            codes = list(first["codes"])
        if not codes:
            codes = list(ctx.stock_pool or [])
        hits = []
        for c in codes:
            entry = ctx.cache.get(c) or {}
            snaps = entry.get("snaps") or []
            if len(snaps) < 40:
                continue
            bars = _TS.to_bars(snaps[-120:])
            r = _TS.evaluate(bars)
            if not r:
                continue
            closes = [b[4] for b in bars[-60:]]
            hi, lo = max(closes), min(closes)
            pos60 = round((closes[-1] - lo) / (hi - lo), 3) if hi > lo else 0.5
            if r["total"] < min_score:
                continue
            hits.append({
                "code": c,
                "name": entry.get("name") or c,
                "total": r["total"],
                "hit": r["hit_count"],
                "enabled": r["enabled_count"],
                "pos60": pos60,
                "sigs": [e["sig"] for e in r["evals"] if e["enabled"] and e["bullish"]],
            })
        hits.sort(key=lambda x: (-x["total"], x["pos60"]))
        if top_n:
            hits = hits[:top_n]
        out = {"available": True, "hits": hits, "rows": hits, "n": len(hits),
               "note": "仅展示，不产生订单（依据 docs/量化统计与算法手册.md §17）"}
        ctx.stage(node.id, out)
        return out


_register_tech_signal_node()


def _register_phase_nodes():
    """四相选股（2026-11-01）：phase_prior / phase_screen / phase_score / phase_veto
    -> smalltools/phase/phase_core.py。不修改任何三态，仅供 phase_select_usecase 使用。"""
    try:
        _st_dir = os.path.join(_REPO_ROOT, "smalltools")
        if _st_dir not in sys.path:
            sys.path.insert(0, _st_dir)
        from phase.phase_core import (phase_prior as _fn_prior,
                                 phase_screen as _fn_screen,
                                 phase_score as _fn_score,
                                 phase_veto as _fn_veto,
                                 phase_gate as _fn_gate)
    except Exception as _e:
        logging.warning("phase_core 不可用，四相节点降级为空操作: %s", _e)
        return

    @register("phase_prior")
    def _node_phase_prior(ctx, node, inputs):
        return _fn_prior(ctx, node, inputs)

    @register("phase_screen")
    def _node_phase_screen(ctx, node, inputs):
        return _fn_screen(ctx, node, inputs)

    @register("phase_score")
    def _node_phase_score(ctx, node, inputs):
        return _fn_score(ctx, node, inputs)

    @register("phase_veto")
    def _node_phase_veto(ctx, node, inputs):
        return _fn_veto(ctx, node, inputs)

    @register("phase_gate")
    def _node_phase_gate(ctx, node, inputs):
        """通用轮次闸门（ETF/分红/抄底链复用同一份大盘×科创判定）。"""
        return _fn_gate(ctx, node, inputs)


_register_phase_nodes()


def _register_long_value_gate():
    """长线价值闸（2026-11-29）：高股息 × 周期 × 分红融资比>1 × 不ST。

    双端镜像：APK `LongValueGateNode.kt` + NodeRegistry("long_value_gate")。
    """
    @register("long_value_gate")
    def _node_long_value_gate(ctx, node, inputs):
        from term.long_value_gate import long_value_gate as _fn
        return _fn(ctx, node, inputs)


_register_long_value_gate()


def _register_macd_hist_gate():
    """MACD 绿区过滤闸（2026-12-17）：中线/长线/波段链剔除 HIST<0 的候选。

    双端镜像：APK `MacdHistGateNode.kt` + NodeRegistry("macd_hist_gate")。
    只在目标链 XML 挂载；短线三态/做T 不改（回测 §194 显示短线过滤无益）。
    """
    @register("macd_hist_gate")
    def _node_macd_hist_gate(ctx, node, inputs):
        from signals.macd_hist_gate import macd_hist_gate as _fn
        return _fn(ctx, node, inputs)


_register_macd_hist_gate()


def _register_board_pos_gate_node():
    """板块位置闸节点（2026-11-08）：可插拔版，供独立 pipeline 复用。

    与 `_generate_orders` 里的内联闸门**同一份实现**（smalltools/board_pos_gate.py），
    口径不会走形。三态链/四相链走内联（默认生效），本节点用于「只想过滤不下单」的链。

    config:
      sourceNode  上游节点 id（默认 n_pool）
      mode        report(默认,只记录命中量) / bonus(分数+8/−4/−12 不删票,推荐) /
                  coef(分数×0.85/0.70,旧口径) / veto(硬剔,仅对照) / off
    env BOARD_POS_BONUS="8,-4,-12" 可调三档分值；BOARD_POS_STRICT=0 只影响 veto 口径（默认严格）。
    输出 = 加权/过滤后的 list（bonus/coef 会按新分数重排），可直接接下游。
    """
    try:
        from bt import board_pos_gate as _BPG # noqa: PLC0415
    except Exception as _e:                  # noqa: BLE001
        logging.warning("_board_pos_gate 不可用，board_pos_gate 节点降级为透传: %s", _e)
        return

    # 2026-12-20：board_pos_gate 老 usecase 已删，节点注册同步移除（实现保留供回溯）。
    def _node_board_pos_gate(ctx, node, inputs):
        src = ctx.get(node.config.get("sourceNode") or "n_pool") or []
        if isinstance(src, dict):
            src = src.get("rows") or src.get("scored") or src.get("hits") or []
        mode = str(node.config.get("mode")
                   or os.environ.get("BOARD_POS_GATE", "report")).strip().lower()
        if mode == "off":
            return src
        kept, note = _BPG.apply(src, mode=mode)
        if note:
            ctx.notes.append("[%s] 🧭 板块位置(%s)：%s" % (node.id, mode, note))
        ctx.stage(node.id, kept)
        return kept


_register_board_pos_gate_node()


# ──────────────────────────────────────────────────────────────────────────
# 2026-11-01 sub_pipeline：一相内编排多条已有 pipeline
#   用户需求：「每一层（相）可以添加几个 pipeline」。
#   一个 sub_pipeline 节点 = 该相的一个子编排槽位，不用为了加算法就改整条链拓扑。
#
#   config:
#     refs       逗号分隔的 pipeline 文件名（相对 usecases/），例：
#                "agent_score_agent_pipeline.xml,tech_signal_pipeline.xml"
#     phase      所属相（A/B/C/D/E，只用于分层日志标注）
#     merge      合并策略 union(默认,按票去重) / score(并集后按分排序) / append(直接串接)
#     keyField   去重字段（默认 code，兼容 stock_code）
#     sortField  排序字段（默认 score，回落 total/hit/pts）
#     maxOut     合并后截断条数（0=不截断）
#
#   隔离约定：子链共享同一 Ctx（能读父链 n_pool 等上游），但跑完**回滚**
#   stage_outputs 到进入前快照 —— 否则子链同名节点（n_pool/n_orders…）会
#   覆盖父链结果，回溯时看到的就不是真实执行路径了。
# ──────────────────────────────────────────────────────────────────────────

def _sub_rows(out):
    """从任意节点输出里提取「票列表」（兼容 list 与常见 dict 键）。"""
    if isinstance(out, (list, tuple)):
        return list(out)
    if isinstance(out, dict):
        for k in ("rows", "picks", "candidates", "orders", "scored", "hits", "list"):
            v = out.get(k)
            if isinstance(v, (list, tuple)):
                return list(v)
    return []


@register("sub_pipeline")
def _node_sub_pipeline(ctx, node, inputs):
    cfg = node.config or {}
    raw = str(cfg.get("refs") or "").replace(";", ",")
    refs = [x.strip() for x in raw.split(",") if x.strip()]
    ph = str(cfg.get("phase") or "")
    merge = str(cfg.get("merge") or "union").lower()
    key_f = str(cfg.get("keyField") or "code")
    sort_f = str(cfg.get("sortField") or "score")
    try:
        max_out = int(cfg.get("maxOut") or 0)
    except Exception:  # noqa: BLE001
        max_out = 0
    if not refs:
        return {"rows": [], "n": 0, "note": "sub_pipeline 未声明 refs"}

    merged = []
    detail = []
    for ref in refs:
        # refs 三种写法都认："usecases/x.xml"（usecase 里的标准写法）/ "x.xml" / "sub/x.xml"
        path = ""
        for _c in (os.path.normpath(os.path.join(USECASES_DIR, "..", ref)),
                   os.path.join(USECASES_DIR, ref),
                   os.path.join(USECASES_DIR, os.path.basename(ref))):
            if os.path.exists(_c):
                path = _c
                break
        tag = os.path.basename(ref).replace(".xml", "")
        if not path:
            detail.append("%s: 文件不存在" % tag)
            _dag("   ✗ sub_pipeline 子链不存在: %s" % ref, "warning")
            _dag_ev(tag, event="sub_missing", level="warning", phase=ph)
            continue
        try:
            sub = parse_pipeline(path)
        except Exception as e:  # noqa: BLE001
            detail.append("%s: 解析失败 %s" % (tag, type(e).__name__))
            continue
        snap = dict(ctx.stage_outputs)   # 子链跑完回滚，不污染父链
        rows = []
        t0 = time.time()
        try:
            for sid in sub.order:
                sn = sub.nodes[sid]
                fn = NODE_IMPLS.get(sn.module)
                if fn is None:
                    _dag_ev(tag, sid, sn.module, "sub_no_impl", level="warning", phase=ph)
                    continue
                try:
                    o = fn(ctx, sn, _inputs(ctx, sn))
                    ctx.stage(sid, o)
                    _r = _sub_rows(o)
                    if _r:
                        rows = _r
                    _dag_ev(tag, sid, sn.module, "sub_done", out=o, phase=ph)
                except Exception as e:  # noqa: BLE001
                    ctx.notes.append("[sub %s/%s] %s" % (tag, sid, type(e).__name__))
                    _dag_ev(tag, sid, sn.module, "sub_fail", level="warning", phase=ph)
        finally:
            ctx.stage_outputs.clear()
            ctx.stage_outputs.update(snap)
        detail.append("%s: %d 条 %.0fms" % (tag, len(rows), (time.time() - t0) * 1000))
        _dag("   ⇢ sub_pipeline %s → %d 条" % (tag, len(rows)))
        _dag_ev(tag, event="sub_summary", n_out=len(rows), phase=ph)
        merged.extend(rows)

    def _sv(x):
        """取一条票的分值，用于「去重保留高分」与 score 排序。"""
        if not isinstance(x, dict):
            return 0.0
        for k in (sort_f, "score", "total", "hit", "pts"):
            v = x.get(k)
            if isinstance(v, (int, float)):
                return float(v)
        return 0.0

    if merge == "append":
        out_rows = merged
    else:
        # 去重保留「分值更高」的那条 —— 多条子链命中同一只票时，
        # 先出现的不一定是更强的信号（实测 union 会丢掉 t_b 的 9 分、留 t_a 的 3 分）。
        idx = {}
        out_rows = []
        for r in merged:
            if not isinstance(r, dict):
                out_rows.append(r)
                continue
            k = r.get(key_f) or r.get("stock_code") or r.get("code") or ""
            if not k:
                out_rows.append(r)
                continue
            if k in idx:
                i = idx[k]
                if _sv(r) > _sv(out_rows[i]):
                    out_rows[i] = r
                continue
            idx[k] = len(out_rows)
            out_rows.append(r)
        if merge == "score":
            out_rows.sort(key=_sv, reverse=True)
    if max_out:
        out_rows = out_rows[:max_out]

    out = {"rows": out_rows, "n": len(out_rows), "merge": merge,
           "sources": detail, "phase": ph}
    ctx.stage(node.id, out)
    _dag("  ● sub_pipeline 合并 %d 条（%s）" % (len(out_rows), merge))
    return out


# ══════════════════════════════════════════════════════════════════════════
# 2026-11-04：补齐 5 个此前在 PC/exe 上「声明式透传」的选股节点
#   ① inst_tips        机构线索加分（对齐 APK InstitutionalTipsNode）
#   ② news_strength    新闻力度 0~100（对齐 APK NewsStrengthNode）
#   ③ news_guard       新闻黑名单拦截 + 4 条技术过滤（对齐 APK NewsGuardNode）
#   ④ financial_health 财务排雷/评分（对齐 APK FinancialHealthNode；软模式默认不剔）
#   ⑤ candle_pattern   K 线经典形态侦测（对齐 APK CandlePatternDetector，旁支不改候选）
#
# 为什么要补：这 5 个 module 原先只登记在 `_passthrough` 里（APK 有 Kotlin 真实现，
# PC/exe 直接透传）→ 三态与四相链在 PC 上都少了一整层「排雷/加分/形态」，
# 与 APK 结果天然不一致。本段用同一套口径补齐，**数据缺失时一律不改候选**
# （对齐 Kotlin 的容错约定：拿不到财务/新闻就放行，绝不清空池子）。
#
# ⚠️ 段落位置必须在本文件 `_passthrough` 注册之后（register 后写覆盖先写）。
# ══════════════════════════════════════════════════════════════════════════

_NEWS_POS = ("利好", "增持", "回购", "中标", "突破", "创新高", "超预期", "扭亏",
             "涨价", "订单", "签约", "获批", "业绩预增")
_NEWS_NEG = ("跌停", "利空", "减持", "亏损", "下滑", "调查", "问询", "退市",
             "不及预期", "预警", "处罚", "业绩变脸")
_GUARD_STRONG = ("退市", "立案", "面值退市", "业绩变脸")
_GUARD_WEAK = ("调查", "问询函", "警示函", "处罚", "减持", "风险警示")
_HIGH_DEBT_EXEMPT = ("银行", "保险", "证券", "券商", "多元金融")
_INST_TIP_POINTS = 8      # APK InstitutionalTipsNode：每条线索 +8，单票上限 +20
_INST_TIP_MAX = 20

_FIN_CACHE = {"day": None, "map": {}}
_NEWS_CACHE = {"ts": 0.0, "items": []}


def _repo_root():
    """仓库根（本文件在 <root>/app/src/main/assets/usecases/）。"""
    p = _HERE
    for _ in range(5):
        p = os.path.dirname(p)
    return p


def _news_items():
    """本机新闻条目：`smalltools/last_scan.json` + 非交易时段新闻池（5 分钟缓存）。

    与做T链 `_t_trade_usecase._tt_news_items` 同源同口径；无数据时返回 []。
    """
    now = time.time()
    if _NEWS_CACHE["items"] and now - _NEWS_CACHE["ts"] < 300:
        return _NEWS_CACHE["items"]
    items = []
    st = os.path.join(_repo_root(), "smalltools")
    try:
        with open(os.path.join(st, "last_scan.json"), encoding="utf-8") as f:
            d = json.load(f)
        for k in ("news", "flash", "alerts", "headlines"):
            v = d.get(k)
            if isinstance(v, list):
                for it in v:
                    items.append(str(it.get("title") or it.get("text") or "")
                                 if isinstance(it, dict) else str(it))
        rot = d.get("rotation")
        if isinstance(rot, list):
            for it in rot:
                if isinstance(it, dict):
                    items.append(str(it.get("catalyst") or it.get("name") or ""))
    except Exception:
        pass
    try:
        p = os.path.join(st, "records", "_offhour_news_pool.jsonl")
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                for ln in f.read().splitlines()[-60:]:
                    ln = ln.strip()
                    if not ln:
                        continue
                    try:
                        o = json.loads(ln)
                        items.append(str(o.get("title") or o.get("text") or ""))
                    except Exception:
                        items.append(ln)
    except Exception:
        pass
    items = [x for x in items if x]
    _NEWS_CACHE["items"] = items
    _NEWS_CACHE["ts"] = now
    return items


def _news_score():
    """新闻力度 0~100：无新闻=50，无相关=40，异常=50（对齐 APK NewsStrengthNode）。"""
    try:
        items = _news_items()
        if not items:
            return 50
        pos = neg = 0
        for t in items:
            if any(w in t for w in _NEWS_POS):
                pos += 1
            if any(w in t for w in _NEWS_NEG):
                neg += 1
        if pos + neg == 0:
            return 40
        sentiment = (pos - neg) / float(pos + neg)
        impact = min(100.0, 40.0 + 6.0 * len(items))
        return max(0, min(100, int(round(impact * (0.5 + sentiment * 0.3)))))
    except Exception:
        return 50


def _inst_tip_codes(asof):
    """机构线索命中集合：读 PC 端「机构近期增持」缓存（`_inst_buy_recent_YYYYMMDD.json`）。

    文件不存在 → 空集（= 原样通过，绝不改变候选）。结构兼容 list / dict 两种落盘。
    """
    day = str(asof or "").replace("-", "")
    p = os.path.join(_repo_root(), "data", "_inst_buy_recent_%s.json" % day)
    try:
        if not os.path.exists(p):
            return set()
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        return set()
    codes = set()

    def _eat(x):
        if isinstance(x, str):
            codes.add(x)
        elif isinstance(x, dict):
            c = x.get("code") or x.get("stock_code") or x.get("cid")
            if isinstance(c, str):
                codes.add(c)
            for v in x.values():
                if isinstance(v, (list, dict)):
                    _eat(v)
        elif isinstance(x, list):
            for y in x:
                _eat(y)

    _eat(d)
    return codes


def _fin_of(codes, asof):
    """财务快照（PE/PB/市值/ROE/负债率）。**只读本机缓存，不联网**。

    优先级：`data/_fin_snapshot.json`（PC 生成）→ 东财业绩当日缓存
    `data/_em_perf_YYYYMMDD.json`（只有营收/净利/ROE，PE/PB 留空）。
    两者都没有 → 返回 {}（调用方按「数据缺失 → 不剔除」处理）。
    """
    day = str(asof or "")
    if _FIN_CACHE["day"] == day and _FIN_CACHE["map"]:
        return _FIN_CACHE["map"]
    out = {}
    root = _repo_root()
    try:
        p = os.path.join(root, "data", "_fin_snapshot.json")
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                d = json.load(f)
            if isinstance(d, dict):
                for k, v in d.items():
                    if isinstance(v, dict):
                        out[k] = v
    except Exception:
        pass
    if not out:
        try:
            p = os.path.join(root, "data", "_em_perf_%s.json" % day.replace("-", ""))
            if not os.path.exists(p):
                p = os.path.join(root, "data", "_em_perf_hist.json")
            if os.path.exists(p):
                with open(p, encoding="utf-8") as f:
                    d = json.load(f)
                perf = d.get("perf") if isinstance(d, dict) else None
                if isinstance(perf, dict) and perf:
                    first = next(iter(perf.values()))
                    if isinstance(first, dict) and ("roe" in first or "sjltz" in first):
                        # 形态 A：{code: {ystz,sjltz,roe}}（_board_peg_report.em_perf_map 当日快照）
                        for k, v in perf.items():
                            if isinstance(v, dict):
                                out[k] = {"roe": v.get("roe"), "sjltz": v.get("sjltz"),
                                          "ystz": v.get("ystz")}
                    else:
                        # 形态 B：{report_date: {code: [净利同比, ROE]}}（历史季度面板）
                        keys = sorted(x for x in perf.keys() if str(x) <= day) or sorted(perf.keys())
                        if keys:
                            snap = perf.get(keys[-1]) or {}
                            for k, v in snap.items():
                                if isinstance(v, (list, tuple)) and v:
                                    out[k] = {"sjltz": v[0],
                                              "roe": v[1] if len(v) > 1 else None}
        except Exception:
            pass
    # key 统一成 6 位裸码（调用方会用裸码再兜一次）
    if out and any(len(k) == 6 for k in out):
        out = {(k if len(k) == 6 else k[-6:]): v for k, v in out.items()}
    _FIN_CACHE["day"] = day
    _FIN_CACHE["map"] = out
    return out


def _fin_score(pe, pb, roe, debt, cap, debt_exempt):
    """财务健康评分 0~100（口径与 APK FinancialHealthNode.scoreOf 一致）。"""
    if pe is not None and pe <= 0:
        return 0                                        # 亏损
    if (not debt_exempt) and debt is not None and debt > 70.0:
        return 0                                        # 高负债（非豁免）
    if roe is not None and 0.0 < roe < 1.0:
        return 0                                        # 盈利质量极差
    roe_s = int(min(roe, 20.0) / 20.0 * 30) if (roe is not None and roe >= 1.0) else 20
    if debt_exempt or debt is None or debt <= 40.0:
        debt_s = 25
    else:
        debt_s = int(max(0.0, min(25.0, (70.0 - debt) / 30.0 * 25)))
    if pe is None:
        pe_s = 10
    elif pe <= 30:
        pe_s = 15
    elif pe <= 60:
        pe_s = int(15 * (60 - pe) / 30)
    else:
        pe_s = 5
    pb_s = int(max(0.0, 15 * (3.0 - min(pb or 3.0, 3.0)) / 3.0))
    cap_s = int(max(0.0, 15 * min((cap or 0.0) / 100_0000_0000.0, 1.0)))
    return roe_s + debt_s + pe_s + pb_s + cap_s


@register("inst_tips")
def _inst_tips(ctx, node, inputs):
    """机构线索加分（对齐 APK）：命中机构近期增持的票 +8/条，单票上限 +20。

    PC 数据源 = `data/_inst_buy_recent_{asof}.json`；无文件 → 原样透传（不改候选）。
    """
    pool, _bad = _as_score_pairs(inputs if inputs else (ctx.get("n_idiom") or ctx.get("n_ancestral") or []))
    hits = _inst_tip_codes(getattr(ctx, "asof", "") or "")
    if not hits or not pool:
        ctx.stage(node.id, pool)
        return pool
    out, boosted = [], 0
    for cid, sc in pool:
        if cid in hits:
            sc = min(100.0, float(sc) + _INST_TIP_POINTS * 2)   # 命中≈2 条线索的口径
            boosted += 1
        out.append((cid, sc))
    out.sort(key=lambda x: -x[1])
    if boosted:
        ctx.notes.append("[%s] 🏦 机构线索加分 %d 只（+%d）" % (node.id, boosted, _INST_TIP_POINTS * 2))
    ctx.stage(node.id, out)
    return out


@register("news_strength")
def _news_strength(ctx, node, inputs):
    """新闻力度 0~100（对齐 APK）。**返回候选透传**，分数写 `news_strength_score`。

    注：PC 端目前没有节点消费该分数；返回候选而非 int 是为了不让
    「n_news_str → n_smart」这条边把 int 当成候选池灌进主力资金过滤。
    """
    sc = _news_score()
    ctx.stage("news_strength_score", sc)
    pool, _bad = _as_score_pairs(inputs if inputs else [])
    ctx.stage(node.id, pool)
    ctx.notes.append("[%s] 📰 新闻力度 %d/100（%d 条新闻）" % (node.id, sc, len(_news_items())))
    return pool


@register("news_guard")
def _news_guard(ctx, node, inputs):
    """新闻黑名单拦截 + 4 条技术过滤（对齐 APK NewsGuardNode）。

    拦截规则：
      ① 个股新闻命中强/弱利空词（需新闻里出现股票名或代码）
      ② 当日跌幅 ≤ -7%
      ③ 一字板（(high-low)/high < 0.1%）
      ④ 空头排列（close < MA5 < MA10 < MA20）

    关闭技术过滤：环境变量 `NEWS_GUARD_TECH=0`（新闻拦截仍生效）。
    PC 回测无新闻 → 只跑技术过滤，与 APK 盘中行为一致。
    """
    if inputs:
        pool, _bad = _as_score_pairs_loose(inputs)
    else:
        pool = []
        for _key in ("n_smart", "n_newsguard", "n_heat", "heat_score",
                     "n_defensive", "defensive_dividend"):
            pool, _bad = _as_score_pairs_loose(ctx.get(_key) or [])
            if pool:
                break
    if not pool:
        ctx.stage(node.id, pool)
        return pool
    cfg = node.config or {}
    tech_on = str(os.environ.get("NEWS_GUARD_TECH", "1")).lower() not in ("0", "false", "off", "no")
    items = _news_items()
    cache = ctx.cache or {}
    blocked, tech, passed, reasons = [], [], [], {}
    for cid, sc in pool:
        snaps = cache.get(cid) or []
        nm = ((cache.get(cid) or {}).get("name") or "")
        hit = None
        for t in items:
            if not ((nm and nm in t) or (cid in t)):
                continue
            for w in _GUARD_STRONG:
                if w in t:
                    hit = w
                    break
            if hit:
                break
            for w in _GUARD_WEAK:
                if w in t:
                    hit = w
                    break
            if hit:
                break
        if hit:
            blocked.append(cid)
            reasons[cid] = "利空拦截: 个股新闻含「%s」" % hit
            continue
        if tech_on and len(snaps) >= 20:
            s = snaps[-1]
            try:
                c = float(s.get("close") or 0)
                h = float(s.get("high") or 0)
                lo = float(s.get("low") or 0)
                pc = float((snaps[-2].get("close") or c) or c)
            except Exception:
                c = h = lo = pc = 0.0
            if pc > 0 and (c - pc) / pc <= -0.07:
                tech.append(cid)
                continue
            if h > 0 and lo > 0 and (h - lo) / h < 0.001:
                tech.append(cid)
                continue
            cl = _closes(snaps)
            if len(cl) >= 20:
                ma5 = sum(cl[-5:]) / 5.0
                ma10 = sum(cl[-10:]) / 10.0
                ma20 = sum(cl[-20:]) / 20.0
                if cl[-1] < ma5 < ma10 < ma20:
                    tech.append(cid)
                    continue
        passed.append((cid, sc))
    ctx.stage("news_guard_detail", {"blockedCodes": blocked, "blockedReasons": reasons,
                                    "technicalFilteredCodes": tech,
                                    "passedCodes": [c for c, _ in passed]})
    if blocked or tech:
        ctx.notes.append("[%s] 🚫 新闻拦截 %d 只%s｜技术过滤 %d 只" % (
            node.id, len(blocked),
            ("(" + "、".join(list(reasons.values())[:3]) + ")") if reasons else "",
            len(tech)))
    ctx.stage(node.id, passed)
    return passed


@register("financial_health")
def _financial_health(ctx, node, inputs):
    """财务排雷 + 评分（对齐 APK FinancialHealthNode）。

    XML 默认 `veto=false, penalty=0` → **软模式不改候选**，只把每只票的财务分写进
    `ctx.stage("finance_scores")` 与日志，供复盘/推送展示与后续调参。
    `veto=true` 时才真正剔除（去掉 stage 里的这些票）。
    财务数据缺失 → 一律放行（Kotlin 同口径）。
    """
    cfg = node.config or {}
    min_score = float(cfg.get("minScore", 60) or 60)
    veto = str(cfg.get("veto", "true")).lower() not in ("0", "false", "no", "off")
    penalty = float(cfg.get("penalty", 0) or 0)
    src = cfg.get("sourceNode")
    # 2026-11-04：上游兜底要足够宽 —— 三态顺序是 n_smart → n_newsguard → n_finance，
    # 但四相 C 相把节点重排成一条直线（n_finance 会早于 n_smart/n_newsguard 执行），
    # 只认这两个 key 会拿到空池 → 节点输出 0 只、把下游 sourceNode=n_finance 的
    # n_d5gate 逼去回落更上游的小池子。这里一路兜到最早的非空候选。
    raw = (inputs
           or (ctx.get(src) if src else None)
           or ctx.get("n_newsguard") or ctx.get("n_smart")
           or ctx.get("n_rot_pen") or ctx.get("n_direction")
           or ctx.get("n_inst_tips") or ctx.get("n_idiom")
           or ctx.get("n_ancestral") or ctx.get("n_strict")
           or ctx.get("n_newsguard") or ctx.get("n_heat") or ctx.get("heat_score")
           or ctx.get("n_defensive") or ctx.get("defensive_dividend") or [])
    pool, _bad = _as_score_pairs_loose(raw)
    if not pool:
        ctx.stage(node.id, pool)
        return pool
    fin = _fin_of([c for c, _ in pool], getattr(ctx, "asof", "") or "")
    if not fin:
        ctx.stage(node.id, pool)
        ctx.notes.append("[%s] 💤 无财务快照（data/_fin_snapshot.json 未生成），原样通过 %d 只"
                         % (node.id, len(pool)))
        return pool
    cache = ctx.cache or {}
    scores = {}
    out, dropped, soft = [], [], 0
    for cid, sc in pool:
        f = fin.get(cid) or fin.get(cid[-6:]) or {}
        nm = ((cache.get(cid) or {}).get("name") or "")
        if not f:
            scores[cid] = None
            out.append((cid, sc))
            continue
        exempt = any(kw in nm for kw in _HIGH_DEBT_EXEMPT)
        s = _fin_score(f.get("pe"), f.get("pb"), f.get("roe"),
                       f.get("debt"), f.get("cap"), exempt)
        scores[cid] = s
        if s >= min_score:
            out.append((cid, sc))
        elif veto:
            dropped.append("%s财务%d分" % (nm or cid, s))
        else:
            out.append((cid, max(0.0, float(sc) - penalty)))
            soft += 1
    ctx.stage("finance_scores", scores)
    if dropped:
        ctx.notes.append("[%s] 🧾 财务排雷剔除 %d 只：%s" % (node.id, len(dropped), "；".join(dropped[:5])))
    elif soft:
        ctx.notes.append("[%s] 🧾 财务未达 %d 分软保留 %d 只（-%.0f）" % (node.id, int(min_score), soft, penalty))
    else:
        ctx.notes.append("[%s] ✅ 财务筛选 %d 只全部达标(%d分线)" % (node.id, len(out), int(min_score)))
    ctx.stage(node.id, out)
    return out


@register("candle_pattern")
def _candle_pattern(ctx, node, inputs):
    """K 线经典形态侦测（对齐 APK CandlePatternDetector，旁支，**不改候选**）。

    输出 `stage[node.id] = {code: [形态...]}`，供报告/推送展示；
    返回候选透传，保证「n_smart → n_candle」这条边不影响主链。
    """
    pool, _bad = _as_score_pairs(inputs if inputs else (ctx.get("n_smart") or []))
    cache = ctx.cache or {}
    alerts, names = {}, {}
    for cid, _sc in pool:
        snaps = cache.get(cid) or []
        if len(snaps) < 5:
            continue
        try:
            tail = snaps[-6:] if len(snaps) >= 6 else snaps
            bn, bs, rn_, rs = _near_pattern_tail(tail)
        except Exception:
            continue
        pats = []
        if bn:
            pats.append({"patternName": bn, "direction": "BULLISH", "kStrength": int(bs or 3)})
        if rn_:
            pats.append({"patternName": rn_, "direction": "BEARISH", "kStrength": int(rs or 3)})
        if pats:
            alerts[cid] = pats
            names[cid] = (cache.get(cid) or {}).get("name") or cid
    ctx.stage(node.id, alerts)
    if alerts:
        ctx.notes.append("[%s] 🕯 侦测到形态 %d 只：%s" % (
            node.id, len(alerts),
            "；".join("%s(%s) %s" % (names[c], c, "/".join(p["patternName"] for p in v))
                      for c, v in list(alerts.items())[:4])))
    else:
        ctx.notes.append("[%s] 🕯 未侦测到经典形态（%d 只候选）" % (node.id, len(pool)))
    return pool


# ══════════════════════════════════════════════════════════════════════════
# 绿盘强势筛选（2026-11-04 用户需求）：当天没涨/绿盘 + 均线趋势没走坏（+ 基本面可选）
#   独立链：green_strong_pipeline.xml（stock_pool → 本节点 → crosstab_publish）
#   加权用：任意已打分的池子，命中者 +bonus（默认 8），不删票（dropUnhit=false）
# ══════════════════════════════════════════════════════════════════════════
def _gnum(v, dflt=None):
    try:
        return float(v)
    except (TypeError, ValueError):
        return dflt


def _green_fund_ok(cid, cache):
    """基本面闸（可选）：净利润同比>0 且 0<PE<=60。取不到数据一律放行（宁缺毋滥）。"""
    try:
        from signals.fund_guard import fetch_fund  # noqa: WPS433
        f = fetch_fund(cid) or {}
        pe = _gnum(f.get("pe"), None)
        g = _gnum(f.get("profit_yoy"), None)
        if pe is not None and (pe <= 0 or pe > 60):
            return False
        if g is not None and g <= 0:
            return False
    except Exception:  # noqa: BLE001
        return True
    return True


@register("green_strong_screen")
def _green_strong_screen(ctx, node, inputs):
    """绿盘强势：当日涨幅<=maxChg（没涨/绿盘）、收盘站上 MA20（默认 0.98 容差）、
    MA20>=MA60（趋势未走坏），可选要求基本面。命中者 +bonus；dropUnhit=true 时只留命中。"""
    cfg = node.config or {}
    src = cfg.get("sourceNode")
    pool = (ctx.get(src) if src else None) or ctx.get("n_merge") or ctx.get("n_cand") or []
    if pool and isinstance(pool[0], str):
        pool = [(x, 0.0) for x in pool]
    pool, bad = _as_score_pairs(pool)
    max_chg = _gnum(cfg.get("maxChg"), 0.5)
    ma_tol = _gnum(cfg.get("maTol"), 0.98)
    bonus = _gnum(cfg.get("bonus"), 8.0)
    req_ma60 = str(cfg.get("requireMa60Up", "true")).lower() not in ("0", "false", "no", "off")
    req_fund = str(cfg.get("requireFundamental", "false")).lower() in ("1", "true", "yes", "on")
    drop_unhit = str(cfg.get("dropUnhit", "false")).lower() in ("1", "true", "yes", "on")
    cache = ctx.cache or {}
    out, hits = [], 0
    for cid, sc in pool:
        snaps = sorted((cache.get(cid) or {}).get("snaps") or [], key=lambda s: s["date"])
        ok = False
        if len(snaps) >= 65:
            last = snaps[-1]
            chg = _gnum(last.get("changePct"), None)
            if chg is None:
                c0 = _gnum(last.get("close"), 0.0)
                c1 = _gnum(snaps[-2].get("close"), 0.0)
                chg = (c0 / c1 - 1.0) * 100.0 if c1 > 0 else 0.0
            closes = [_gnum(s.get("close"), 0.0) for s in snaps]
            ma20 = sum(closes[-20:]) / 20.0
            ma60 = sum(closes[-60:]) / 60.0
            trend_ok = closes[-1] >= ma20 * ma_tol and (not req_ma60 or ma20 >= ma60)
            fund_ok = _green_fund_ok(cid, cache) if req_fund else True
            ok = chg <= max_chg and trend_ok and fund_ok
        if ok:
            hits += 1
            out.append((cid, min(100.0, float(sc) + bonus)))
        elif not drop_unhit:
            out.append((cid, float(sc)))
    out.sort(key=lambda x: -x[1])
    ctx.notes.append("[%s] 🌱 绿盘强势命中 %d/%d 只（maxChg=%.1f%% bonus=%.0f dropUnhit=%s）"
                     % (node.id, hits, len(pool), max_chg, bonus, drop_unhit))
    return out


def _register_streak_gate():
    """§37 B 连板闸门（2026-11-05）：lazy import + @register 装饰器。

    ⚠ 不能用 `NODE_IMPLS["streak_gate"] = fn` 自注册 —— `xml_sync_audit.py`
    的 py_registered() 只扫本文件里的 `@register(...)` 字面量，否则会误报
    「Python 未注册（PC/exe 死节点）」。
    """
    try:
        from tools.streak_gate import run as _sg_run

        @register("streak_gate")
        def _streak_gate_node(ctx, node, inputs):
            return _sg_run(ctx, node, inputs)

        return True
    except Exception:  # noqa: BLE001
        return False


STREAK_GATE_REGISTERED = _register_streak_gate()


def _register_resonance_gate():
    """个股买共振闸（2026-11-17 用户需求）：lazy import + @register 装饰器。

    算法单一事实源 = smalltools/resonance/resonance_gate.py（状态）+ resonance_gate_run.py（DAG 适配）。
    接线：三条三态短线 XML n_d5gate → n_resgate → n_lc_boost，mode 默认 report 只记 notes；
    env RESONANCE_GATE = boost/filter 可全局切换（回测 A/B）。
    ⚠ 不能用 NODE_IMPLS["resonance_gate"] = fn 自注册 —— xml_sync_audit.py 的
    py_registered() 只扫本文件里的 @register(...) 字面量。
    """
    try:
        from trade.resonance_gate_run import run as _rg_run

        @register("resonance_gate")
        def _resonance_gate_node(ctx, node, inputs):
            return _rg_run(ctx, node, inputs)

        return True
    except Exception:  # noqa: BLE001
        return False


RESONANCE_GATE_REGISTERED = _register_resonance_gate()

# ── 2026-11-20：拉高出货风险识别节点（供选股/做T多 usecase 共用）──
def _register_distribution_risk():
    """注册 distribution_risk：对候选池每票算急拉出货风险，输出 [(code, risk, score)] 并降权/标记。
    算法单一事实源 = smalltools/distribution_risk.py；APK 镜像 = DistributionRiskNode.kt。
    """
    try:
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'smalltools'))
        import distribution_risk as _dr

        @register("distribution_risk")
        def _distribution_risk_node(ctx, node, inputs):
            cfg = node.config or {}
            src = cfg.get("sourceNode") or ""
            mode = cfg.get("mode") or "report"   # report=只标记 boost=降权 filter=剔除高风险
            pool = ctx.get(src) if src else (inputs.get("n_merge") if isinstance(inputs, dict) else None)
            out = []
            try:
                items = list(pool or [])
            except Exception:  # noqa: BLE001
                items = []
            for it in items:
                code = it[0] if isinstance(it, (list, tuple)) else (it.get("code") if isinstance(it, dict) else None)
                if not code:
                    continue
                snaps = None
                try:
                    from kline.kline_store import load_store
                    snaps = (load_store().get(code) or {}).get("snaps") or []
                except Exception:  # noqa: BLE001
                    pass
                r = _dr.score(snaps)
                mult = _dr.multiplier(r)
                out.append((code, r["risk"], r["score"], mult))
                if mode in ("boost", "filter") and isinstance(it, dict):
                    it["risk_score"] = r["score"]
                    it["risk_label"] = r["risk"]
                    if mode == "boost":
                        it["score"] = float(it.get("score") or 0) * mult
            ctx.stage(node.id, out)
            return out

        return True
    except Exception:  # noqa: BLE001
        return False


DISTRIBUTION_RISK_REGISTERED = _register_distribution_risk()


def _register_wave_boost():
    """2026-11-22 短线wave化：历史wave强票+未退潮 → 加分，让短线优先选wave票。
    数据源 data/stats_archive/wave_history_stats.json + _wave_decay 退潮过滤。
    config: sourceNode(默认n_boost), bonus(默认8), cut(退潮判定阈值)。
    """
    try:
        @register("wave_boost")
        def _wave_boost_node(ctx, node, inputs):
            cfg = node.config or {}
            src = cfg.get("sourceNode") or ""
            bonus = float(cfg.get("bonus") or 8)
            pool = ctx.get(src) if src else (inputs.get("n_merge") if isinstance(inputs, dict) else None)
            if not pool:
                pool = ctx.get("n_boost") or ctx.get("n_strict") or ctx.get("n_merge") or []
            try:
                items = list(pool or [])
            except Exception:  # noqa: BLE001
                items = []
            import json as _j, os as _os
            _root = _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))))
            _wp = _os.path.join(_root, 'data', 'stats_archive', 'wave_history_stats.json')
            scores = {}
            try:
                _d = _j.load(open(_wp, encoding='utf-8'))
                for r in (_d.get('top') or []):
                    c = str(r.get('code') or '')
                    bare = c[2:] if c[:2].isalpha() else c
                    scores[bare] = float(r.get('score') or 0)
            except Exception:  # noqa: BLE001
                pass
            from kline.kline_store import load_store
            store = {}
            try: store = load_store()
            except Exception:  # noqa: BLE001
                pass
            out = []
            for it in items:
                code = it[0] if isinstance(it, (list, tuple)) else (it.get('code') if isinstance(it, dict) else None)
                if not code: continue
                bare = str(code)[-6:]
                ws = scores.get(bare) or scores.get(str(code)) or 0
                if ws < 70:
                    out.append(it); continue
                # 退潮检测
                snaps = (store.get(code) or {}).get('snaps') or []
                decayed = False
                try:
                    from tools import wave_decay as _WD 
                    if snaps:
                        ds = _WD.detect(snaps)
                        decayed = ds.get('state') in ('DECAY', 'STABLE')
                except Exception:  # noqa: BLE001
                    pass
                if decayed:
                    out.append(it); continue
                add_sc = bonus if ws >= 75 else bonus * 0.6
                if isinstance(it, dict):
                    it['wave_score'] = ws
                    it['score'] = float(it.get('score') or 0) + add_sc
                out.append(it)
            ctx.stage(node.id, out)
            return out
        return True
    except Exception:  # noqa: BLE001
        return False


WAVE_BOOST_REGISTERED = _register_wave_boost()

_register_ambush_pool()


# ══════════════════════════════════════════════════════════════════════════
# rally4_scan —— 大涨前四特征通用 Pipeline 节点（2026-12-20 用户口径）
#   独立 usecase `rally4`（rally4_usecase.xml → rally4_pipeline.xml），
#   也可被任意选股链引用；四特征 = 涨停/连阳/放量/向上跳空缺口。
#   默认输出全部候选按特征分降序（passed=四特征全中）；硬筛由调用方/环境决定。
# ══════════════════════════════════════════════════════════════════════════
@register("rally4_scan")
def _rally4_scan_node(ctx, node, inputs):
    """扫描候选池，输出四特征明细（PC/APK 同口径，算法见 smalltools/screen/rally4.py）。"""
    try:
        from screen import rally4 as _R4
    except Exception as e:  # noqa: BLE001
        ctx.notes.append("[%s] rally4 不可用: %s" % (node.id, e))
        return {"rows": [], "count": 0}
    cache = ctx.cache or {}
    pool = None
    try:
        pool = ctx.stock_pool or None
    except Exception:  # noqa: BLE001
        pool = None
    codes = list(pool) if pool else [c for c in cache.keys()]
    rows = []
    for cid in codes:
        if str(cid).startswith(("sh000", "sz399")):
            continue
        ent = cache.get(cid) or {}
        snaps = [s for s in (ent.get("snaps") or [])
                 if s.get("close") and (not ctx.asof or str(s.get("date")) <= str(ctx.asof))]
        if len(snaps) < 60:
            continue
        name = ent.get("name") or cid
        f = _R4.evaluate(snaps, code=cid, name=name)
        if f["count"] <= 0 and not _bool_cfg(node.config.get("includeZero"), False):
            continue
        rows.append({
            "code": cid, "name": name, "score": f["score"], "count": f["count"],
            "passed": f["passed"], "a": f["a"], "b": f["b"], "c": f["c"], "d": f["d"],
            "features": "".join(k for k in "abcd" if f[k]),
            "reason": "大涨前4特征(%s%s)" % (
                "".join(k for k in "abcd" if f[k]), "·全中" if f["passed"] else ""),
        })
    rows.sort(key=lambda r: (-r["score"], r["code"]))
    out = {"rows": rows, "count": len(rows),
           "passed": sum(1 for r in rows if r["passed"]),
           "note": "rally4_scan: 四特征全中 %d 只 / 命中特征 %d 只" % (
               sum(1 for r in rows if r["passed"]), len(rows))}
    ctx.stage(node.id, out)
    return out
