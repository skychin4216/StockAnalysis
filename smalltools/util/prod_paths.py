# -*- coding: utf-8 -*-
"""产物目录统一入口（2026-12-01 路径收口前置，第一批）。

唯一事实源：各产物子目录名集中在此定义，脚本不再硬编码目录字符串。
**本轮只收口路径解析，不移动现有目录**；将来归集/搬迁时只改本模块映射。

分类与落点（2026-12-02 定稿）：
  persistent 持久台账：留 data/（selection_records/apk_picks/t_plans/records 等）
  backtest  回测/统计基线：留 data/（backtest/stats_archive/cycle/reports 等）
  runtime   QMT 桥接运行态：留 data/qmt_bridge（gitignore，不入库）
  review    复盘/选股图表产物：可再生，落 tmp/（review_tables/pick_charts）
  log       跑批/运行日志：可再生，落 tmp/（_logs/_apk_logs）
  board_peg 板块 PEG 日报 xlsx：可再生，落 tmp/
  cache     个股 K 线 csv 缓存：已入库 + 多脚本耦合读取，保留 data/
  inbox/outbox/processed：CS 网页↔PC 工作流通道与永不删归档，留 data/

红线：台账、回测基线、QMT 交易运行态三类一律留 data/，不进 tmp。

用法（smalltools 内裸名 import，与 _data_root 同机制）：
    from util.prod_paths import records_dir, stats_dir, review_dir, logs_dir, cache_dir
    ledger = os.path.join(records_dir(), "engine_live", "pick_ledger.jsonl")
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
_HERE = TOOLS
HERE = TOOLS
sys.path.insert(0, TOOLS)

_HERE = TOOLS
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from ingest.data_root import data_dir  # noqa: E402

# ── 子目录名常量（改名/归集只动这里）─────────────────────────────────────
DIR_SELECTION = "selection_records"
DIR_APK_PICKS = "apk_picks"
DIR_COMBO_PICKS = "combo_picks"
DIR_SIM_PICKS = "sim_picks"
DIR_T_PLANS = "t_plans"
DIR_MORPH = "morph"
DIR_RECORDS = "records"

DIR_BACKTEST = "backtest"
DIR_BT_ACC = "accuracy"
DIR_BT_WF = "wf_2008"
DIR_BT_REVHIST = "review_history"
DIR_BT_STATS = "stats"

DIR_BACKTEST_ACC = "backtest_accuracy"
DIR_WF_2008 = "wf_2008"
DIR_CYCLE = "cycle"
DIR_STATS = "stats"
DIR_STATS_MAIN = "stats_archive"
DIR_REPORTS = "reports"
DIR_REVIEW_HIST = "review_history"

DIR_REVIEW_TABLES = "review_tables"
DIR_PICK_CHARTS = "pick_charts"
DIR_CHARTS = "charts"
DIR_CONTROL_CHARTS = "control_charts"

DIR_LOGS = "_logs"
DIR_LOGS_FLAT = "logs"
DIR_APK_LOGS = "_apk_logs"

DIR_CACHE = "cache"
DIR_LOCKS = "_locks"
DIR_INBOX = "_inbox"
DIR_OUTBOX = "_outbox"
DIR_PROCESSED = "processed"
DIR_INTRADAY = "intraday"
DIR_MINUTE_HIST = "minute_history"
DIR_INTRADAY_MIN = "_intraday_minute"
DIR_AUCTION = "auction"
DIR_AUCTION_LEAD = "auction_leaders"
DIR_BOARD_PEG = "board_peg"
DIR_PARAMS = "params"
DIR_REFER_DOCS = "refer_docs"
DIR_QUAD_REFRESH = "quad_refresh"
DIR_POSTMORTEM = "postmortem"
DIR_DELETED = "_deleted_20261104"

DIR_BRIDGE = "qmt_bridge"

# 目录名 → 类别（供归集/审计脚本查询）
CATEGORY = {
    # persistent 持久台账
    DIR_SELECTION: "persistent", DIR_APK_PICKS: "persistent",
    DIR_COMBO_PICKS: "persistent", DIR_SIM_PICKS: "persistent",
    DIR_T_PLANS: "persistent", DIR_MORPH: "persistent", DIR_RECORDS: "persistent",
    # backtest 回测统计基线（归集根 data/backtest/）
    DIR_BACKTEST: "backtest",
    DIR_BACKTEST_ACC: "backtest", DIR_WF_2008: "backtest", DIR_CYCLE: "backtest",
    DIR_STATS: "backtest", DIR_STATS_MAIN: "backtest", DIR_REPORTS: "backtest",
    DIR_REVIEW_HIST: "backtest",
    # review 图表产物
    DIR_REVIEW_TABLES: "review", DIR_PICK_CHARTS: "review", DIR_CHARTS: "review",
    DIR_CONTROL_CHARTS: "review",
    # log 日志（规划迁 tmp/logs）
    DIR_LOGS: "log", DIR_LOGS_FLAT: "log", DIR_APK_LOGS: "log",
    # cache 缓存中间态（规划迁 tmp）
    DIR_CACHE: "cache", DIR_LOCKS: "cache", DIR_INBOX: "cache", DIR_OUTBOX: "cache",
    DIR_PROCESSED: "cache", DIR_INTRADAY: "cache", DIR_MINUTE_HIST: "cache",
    DIR_INTRADAY_MIN: "cache", DIR_AUCTION: "cache", DIR_AUCTION_LEAD: "cache",
    DIR_BOARD_PEG: "cache", DIR_PARAMS: "cache", DIR_REFER_DOCS: "cache",
    DIR_QUAD_REFRESH: "cache", DIR_POSTMORTEM: "cache", DIR_DELETED: "cache",
    # runtime 运行态
    DIR_BRIDGE: "runtime",
}


def root_dir():
    """仓库根绝对路径（源码态=smalltools 上两级；frozen=exe 目录；env 可覆盖）。"""
    env = os.environ.get("STOCKANALYSIS_ROOT")
    if env:
        return env
    if getattr(sys, "frozen", False):
        try:
            from util import bootstrap as _bs_root
            r = _bs_root.repo_root()
            if r and os.path.isfile(os.path.join(r, "core", "qmt", "WBO.py")) \
                    and os.path.isdir(os.path.join(r, "data")):
                return r
        except Exception:  # noqa: BLE001
            pass
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(_HERE)


def tmp_dir(*parts):
    """仓库统一临时目录（仅此一个 tmp/）。纯可重建产物落点，不入库。

    env STOCKANALYSIS_TMP_DIR 可覆盖；frozen 态在 exe 同级 tmp/。
    """
    env = os.environ.get("STOCKANALYSIS_TMP_DIR")
    if env:
        base = env
    elif getattr(sys, "frozen", False):
        base = os.path.join(root_dir(), "tmp")
    else:
        base = os.path.join(root_dir(), "tmp")
    return os.path.join(base, *parts) if parts else base


def _data_sub(name, *parts):
    return os.path.join(data_dir(), name, *parts) if parts else os.path.join(data_dir(), name)


# ── 便捷目录函数（命名语义化，替代散落的 os.path.join(DATA_DIR, "...")）─────
def records_dir(*parts):
    """持久台账：选股账本/推送记录（不进 tmp）。"""
    return _data_sub(DIR_SELECTION, *parts)


def apk_picks_dir(*parts):
    return _data_sub(DIR_APK_PICKS, *parts)


def t_plans_dir(*parts):
    return _data_sub(DIR_T_PLANS, *parts)


def stats_dir(*parts):
    """回测/统计基线（主 stats_archive）。"""
    return _data_sub(DIR_STATS_MAIN, *parts)


def reports_dir(*parts):
    return _data_sub(DIR_REPORTS, *parts)


def backtest_dir(*parts):
    """回测归集根 data/backtest/（2026-12-02 统一归集）。"""
    return _data_sub(DIR_BACKTEST, *parts)


def bt_accuracy_dir(*parts):
    """正确率归档（原 data/backtest_accuracy/）。"""
    return backtest_dir(DIR_BT_ACC, *parts)


def bt_wf_dir(*parts):
    """walk-forward 2008 归档（原 data/wf_2008/）。"""
    return backtest_dir(DIR_BT_WF, *parts)


def bt_review_history_dir(*parts):
    """复盘历史包归档（原 data/review_history/）。"""
    return backtest_dir(DIR_BT_REVHIST, *parts)


def bt_stats_dir(*parts):
    """工作台统计归档（原 data/stats/）。"""
    return backtest_dir(DIR_BT_STATS, *parts)


def review_dir(*parts):
    """复盘/选股图表产物目录（可再生，落 tmp/review_tables）。"""
    return tmp_dir(DIR_REVIEW_TABLES, *parts)


def logs_dir(*parts):
    """跑批/运行日志目录（可再生，落 tmp/_logs）。"""
    return tmp_dir(DIR_LOGS, *parts)


def apk_logs_dir(*parts):
    return tmp_dir(DIR_APK_LOGS, *parts)


def pick_charts_dir(*parts):
    """选股图表产物（可再生，落 tmp/pick_charts）。"""
    return tmp_dir(DIR_PICK_CHARTS, *parts)


def board_peg_dir(*parts):
    """板块 PEG 日报产物（可再生，落 tmp/board_peg）。"""
    return tmp_dir(DIR_BOARD_PEG, *parts)


def inbox_dir(*parts):
    """inbox 工作流收件目录（CS 网页↔PC 共享通道，留 data/）。"""
    return _data_sub(DIR_INBOX, *parts)


def outbox_dir(*parts):
    """inbox 分析报告出口（agent 二次解读来源，留 data/）。"""
    return _data_sub(DIR_OUTBOX, *parts)


def processed_dir(*parts):
    """inbox 已处理归档（永不删，留 data/）。"""
    return _data_sub(DIR_PROCESSED, *parts)


def cache_dir(*parts):
    """个股 K 线 csv 缓存（已入库 + 多脚本耦合读取，保留 data/）。"""
    return _data_sub(DIR_CACHE, *parts)


def bridge_dir(*parts):
    """QMT 文件桥接运行态（gitignore，不入库）。"""
    return _data_sub(DIR_BRIDGE, *parts)


def category_of(dir_name):
    """返回某子目录名的归类（未知返回 None）。"""
    return CATEGORY.get(dir_name)


if __name__ == "__main__":
    import json
    print(json.dumps({
        "root": root_dir(),
        "data": data_dir(),
        "tmp": tmp_dir(),
        "records": records_dir(),
        "stats": stats_dir(),
        "backtest": backtest_dir(),
        "bt_accuracy": bt_accuracy_dir(),
        "bt_wf": bt_wf_dir(),
        "bt_review_history": bt_review_history_dir(),
        "bt_stats": bt_stats_dir(),
        "review": review_dir(),
        "pick_charts": pick_charts_dir(),
        "board_peg": board_peg_dir(),
        "inbox": inbox_dir(),
        "outbox": outbox_dir(),
        "processed": processed_dir(),
        "logs": logs_dir(),
        "cache": cache_dir(),
        "bridge": bridge_dir(),
    }, ensure_ascii=False, indent=2))
