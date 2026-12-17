# -*- coding: utf-8 -*-
"""交易与运维（2026-12-09）：把原「自动交易」+「运维命令」并成一个页面。

用户口径：「功能复杂、描述乱、这两个功能我没参与过」→ 不要按脚本罗列功能，
按**人要做的事**组织，并且每一步都讲清三件事：

  ① 这一步干什么、什么时候用
  ② 点了之后实际执行哪条命令（原文可见、可复制）
  ③ 跑完的结果怎么读（自动从 stdout 提取结论，原始输出折叠保留）

页面结构
--------
  顶部：5 个场景（日常巡检 / 强制推单 / 自动任务 / 数据维护 / 异常处置）
  左栏：当前场景的步骤卡；右栏：结果解读 + 原始输出
  底部：折叠的「高级区」——完整任务管理（原 AutoTradeTab）+ 全部命令（原 TerminalPanel）
        保证老功能一个不丢，但不占首屏。

命令表 SCENARIOS 是单一事实源；所有 smalltools 脚本路径与原运维页完全一致。
"""
from __future__ import annotations

import collections
import datetime as dt
import json
import os
import re
import sys
import time

from PyQt5.QtCore import QProcess, QProcessEnvironment, Qt, QTimer
from PyQt5.QtGui import QColor, QFont
from PyQt5.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QFrame, QHBoxLayout, QLabel,
                             QPlainTextEdit, QPushButton, QScrollArea, QTabWidget, QToolButton,
                             QVBoxLayout, QWidget)

from ui.gui import py_runner
from ui.gui.apk_layout import LazyTab

_OK = QColor("#1B7A3D")
_BAD = QColor("#C62828")


def _step(title, why, cmd, script=None, args=(), expect="", analysis="generic",
          confirm=False, local=None):
    return {"title": title, "why": why, "cmd": cmd, "script": script, "args": list(args),
            "expect": expect, "analysis": analysis, "confirm": confirm, "local": local}


# ═══════════════ 场景 = 人要做的事，不是脚本清单 ═══════════════
SCENARIOS = [
    {
        "key": "daily", "title": "① 日常巡检", "when": "每天开盘前 08:30 / 收盘后 15:30",
        "intro": "先确认后台守护在跑、QMT 链路通、数据源档位对，再看今天有哪些候选。"
                 "任何一步异常，先处理异常再做推单。",
        "steps": [
            _step("看后台守护有没有在跑", "选股、情报、手机桥、持仓监控、消息应答、QMT心跳、watchdog 共 7 个守护。"
                  "只要有一个 stopped，当天选股/推送/QMT授权就可能缺轮（心跳停会让推单预检 BLOCKED）。",
                  "python smalltools/daemon/daemon_ctl.py status",
                  "daemon/daemon_ctl.py", ["status"],
                  "7 个守护都显示 running；stopped 的要看日志心跳时间。", "daemon"),
            _step("守护健康体检（探针/心跳/退避）", "2026-12-16 新增的统一体检：探针自检是否可用、"
                  "每个守护的存活三态 + 独立心跳年龄、失败退避表、最近运维留痕。"
                  "探针自检❌时说明当前会话探测不可信，**不要照着「stopped」去手工拉起**。",
                  "python smalltools/daemon/daemon_ctl.py health",
                  "daemon/daemon_ctl.py", ["health"],
                  "① 探针自检 ✅；② 关键守护 running 且心跳 < 2 分钟；③ 退避表为空；④ 无 start_no_heartbeat。",
                  "daemon_health"),
            _step("🔄 刷新授权心跳（应急）", "若下面预检报「心跳过期」：立即重签 token+刷新心跳（≈1秒）。"
                  "根治靠常驻守护 `daemon_ctl.py start qmt_heartbeat`（开机自启已含）；巡检本身只检查不续期。",
                  "python smalltools/daemon/qmt_heartbeat_daemon.py --once",
                  "daemon/qmt_heartbeat_daemon.py", ["--once"],
                  "输出 [once] OK 已签发新 token + 刷新心跳。", "generic"),
            _step("QMT 开盘预检", "检查 QMT 进程、桥接文件、心跳、账号、模拟盘开关，逐项给 ✅/❌。",
                  "python smalltools/qmt/qmt_preflight.py", "qmt/qmt_preflight.py", [],
                  "最后一行应为「预检结论: ✅全部通过」；有 ❌ 先按提示处理。", "preflight"),
            _step("QMT 全景状态（机器可读）", "一屏看数据源档位、心跳 age、未消费订单、成交回执分布、"
                  "日志 banner、元数据新鲜度。",
                  "python smalltools/qmt/qmt_status.py --json", "qmt/qmt_status.py", ["--json"],
                  "看解读区给出的档位 / 心跳 / BLOCKED 数 / 建议。", "qmt_status"),
            _step("今天选了哪些票（本地读取）", "读 push_latest.json 的 picks 段，这是 APK「PC 精选」看到的同一份候选。",
                  "（本地读取 data/push_latest.json，不执行命令）", local="picks",
                  expect="列出候选、周期、入选价和文件生成时间。", analysis="picks"),
        ],
    },
    {
        "key": "push", "title": "② 强制推单", "when": "想把今天的候选送进 QMT 模拟盘时",
        "intro": "推荐顺序：先预览 → 再推单+保活 → 最后对账。\n"
                 "不要点「推单+不保活」：QMT 轮询一轮 70~140 秒，而 token 只活 30 秒，"
                 "不保活的订单几乎必然 BLOCKED。",
        "steps": [
            _step("预览将要推哪些单", "只算不写：主板过滤、实时价、股数、单笔 3 万上限。",
                  "python smalltools/qmt/qmt_force_select.py --preview",
                  "qmt/qmt_force_select.py", ["--preview"],
                  "列出代码/名称/股数/金额；确认没有非主板或超单笔上限。", "force"),
            _step("推单 + 保活 300 秒（推荐）", "写 orders.json 后每 8 秒重签 token + 刷新心跳，"
                  "覆盖 QMT 至少两轮轮询；六道安全闸（live/token/心跳/HMAC/主板/3万）一个不放宽。",
                  "python smalltools/qmt/qmt_force_select.py --push --keepalive 300",
                  "qmt/qmt_force_select.py", ["--push", "--keepalive", "300"],
                  "输出 SENT/DEAL 表示 QMT 已接收；BLOCKED 表示令牌过期。", "force"),
            _step("成交对账", "从 fills.json + QMT 日志重建模拟持仓，核对已报未成交/已成交。",
                  "python smalltools/qmt/qmt_sim_audit.py", "qmt/qmt_sim_audit.py", [],
                  "每笔订单给出阶段：成交 / 已报未成交 / 已下发未执行 / 待下发。", "audit"),
            _step("模拟持仓视图", "把对账结果投影成 exe/APK 可展示的持仓视图。",
                  "python smalltools/qmt/qmt_sim_to_view.py", "qmt/qmt_sim_to_view.py", [],
                  "刷新 data/qmt_bridge 下的持仓视图。", "generic"),
        ],
    },
    {
        "key": "jobs", "title": "③ 自动交易任务", "when": "想让条件单自己盯盘时（默认模拟盘）",
        "intro": "引擎默认 paper + dry_run，绝不会自动下真单；要真单必须另设 TRADE_LIVE=1。"
                 "这里只看状态；新建/编辑任务到下方「高级 → 完整任务管理」。",
        "steps": [
            _step("看任务清单（本地读取）", "读 AutoQuant/data/auto_jobs.json，列出任务、模板、启用状态。",
                  "（本地读取 AutoQuant/data/auto_jobs.json，不执行命令）", local="jobs",
                  expect="任务数、启用数、各模板数量。", analysis="jobs"),
            _step("看最近执行流水（本地读取）", "读 auto_jobs_log.jsonl 尾部；filled 在 paper 下是模拟成交。",
                  "（本地读取 AutoQuant/data/auto_jobs_log.jsonl，不执行命令）", local="joblog",
                  expect="最近 10 条动作与结果。", analysis="joblog"),
            _step("网关风控自检", "检查 paper/qmt 网关、持仓/资金、风控常量（单票30%、总仓位50%、浮亏−8%禁开）。",
                  "python smalltools/trade/trade_gateway.py --check", "trade/trade_gateway.py", ["--check"],
                  "网关可用且风控常量符合预期。", "gateway"),
            _step("打开完整任务管理", "跳转到页面底部高级区的原「自动交易」面板（新建/保存/启停任务）。",
                  "（只切换页面，不执行命令）", local="advanced_trade",
                  expect="高级区切到「完整任务管理」。", analysis="generic"),
        ],
    },
    {
        "key": "data", "title": "④ 数据维护", "when": "K 线不新鲜、推送包没更新、事件库要刷新时",
        "intro": "都只是数据准备，不会下单。体检不写盘；只有「重建」「上传」才会改文件或推云端。",
        "steps": [
            _step("K 线库体检（不写盘）", "查 data/kline_store.json 的脏点/重复键/截断，不做任何修改。",
                  "python smalltools/kline/kline_rebuild.py --audit", "kline/kline_rebuild.py", ["--audit"],
                  "列出脏键数量与建议；如需修复再去运维命令行找「重建」。", "generic"),
            _step("补最新交易日 K 线", "增量更新价格事实源，约 1~2 分钟。",
                  "python smalltools/ingest/update_cache_inc.py", "ingest/update_cache_inc.py", [],
                  "写入最新交易日，不重建全历史。", "generic"),
            _step("上传精选推送包", "把 push_latest.json + 静态包推到 COS，APK 才能看到 PC 精选。",
                  "python smalltools/push/push_bundle.py --upload", "push/push_bundle.py", ["--upload"],
                  "主包约 62KB；静态包每天最多上传一次。", "generic"),
        ],
    },
    {
        "key": "fix", "title": "⑤ 异常处置", "when": "BLOCKED 太多、推错单、QMT 实例僵死时",
        "intro": "按顺序做：先看状态定位 → 再续心跳/清残留 → 最后才清空今日信号。"
                 "带⚠的步骤会先弹确认框，且执行前自动备份到 tmp/。",
        "steps": [
            _step("拉起 / 重启全部守护（含 watchdog 自愈）",
                  "watchdog 是保活核心（每 60s 巡检、缺谁拉谁，休市日守到下一交易日 08:00）。"
                  "守护全停 / 心跳停 / 反复秒退时，先用这一条把自愈链拉回来；"
                  "启动后会做自验（25 秒内没建立心跳就终止半死实例）。"
                  "⚠ 若本 exe 是在 IDE 里启动的，派生守护可能被沙箱拦（exit=5）——"
                  "请到系统终端执行 `python smalltools/daemon/daemon_ctl.py restart all`。",
                  "python smalltools/daemon/daemon_ctl.py restart all",
                  "daemon/daemon_ctl.py", ["restart", "all"],
                  "每个守护提示「已启动（心跳已建立）」；秒退会按退出码归因（5=沙箱拦截）。",
                  "daemon"),
            _step("🔄 刷新授权心跳（应急·立即）",
                  "PC 侧心跳 TTL 仅 30s；若守护没跑导致 BLOCKED/预检报「心跳过期」，"
                  "点这里立即重签 token+刷新心跳（≈1秒）。常驻根治用 "
                  "`daemon_ctl.py start qmt_heartbeat`（开机自启已含）。闸关闭时自动写 live=False 撤单。",
                  "python smalltools/daemon/qmt_heartbeat_daemon.py --once",
                  "daemon/qmt_heartbeat_daemon.py", ["--once"],
                  "输出 [once] OK 已签发新 token + 刷新心跳；再跑「QMT 开盘预检」应 ✅。", "generic"),
            _step("心跳续期 300 秒", "对已下单未消费的单重签 token/心跳，不改订单内容，安全闸不动。",
                  "python smalltools/qmt/qmt_force_select.py --keepalive 300",
                  "qmt/qmt_force_select.py", ["--keepalive", "300"],
                  "原本 BLOCKED 的单应在下一轮 QMT 轮询变 SENT。", "force"),
            _step("清空残留未消费单", "避免 QMT 模型重启后重放旧订单；不清历史成交。",
                  "python smalltools/qmt/qmt_force_select.py --clear",
                  "qmt/qmt_force_select.py", ["--clear"],
                  "orders.json 的未消费单清零。", "force", confirm=True),
            _step("实例/周期盘点（只读）", "看 WBO 与 WBO_Meta 各几个实例、周期设置、僵死 reqid。",
                  "python smalltools/qmt/qmt_instance_ctl.py --status", "qmt/qmt_instance_ctl.py", ["--status"],
                  "WBO 1 个 + WBO_Meta 1 个属正常；>1 个 WBO 才告警。", "generic"),
            _step("清空今日 QMT 信号（危险）", "清未消费单 + 今日 SENT/DEAL + 模拟持仓 + 当日去重，"
                  "同时清今日选股记录；BLOCKED 诊断默认保留。",
                  "python smalltools/pick/pick_reset.py --apply --qmt", "pick/pick_reset.py",
                  ["--apply", "--qmt"], "今日台账回到基线；备份在 tmp/pick_reset_<时间>/。",
                  "generic", confirm=True),
        ],
    },
]


# ═══════════════ 结果解读：把 stdout 变成几句人话 ═══════════════
def _json_obj(text):
    i, j = text.find("{"), text.rfind("}")
    if i < 0 or j <= i:
        return None
    try:
        return json.loads(text[i:j + 1])
    except Exception:  # noqa: BLE001
        return None


def _auto_file(name):
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cands = [os.path.join(here, "data", name),
             os.path.join(py_runner.data_dir() or "", name)]
    for p in cands:
        if os.path.isfile(p):
            return p
    return cands[0]


def interpret(step, text, code):
    """→ (结论行列表, 颜色)。只做提取与口径说明，不改任何数据。"""
    kind = step.get("analysis") or "generic"
    if code not in (0, None):
        tail = [x for x in (text or "").splitlines() if x.strip()][-3:]
        return ["❌ 执行失败（exit=%s）" % code] + tail, _BAD
    out = []
    if kind == "daemon":
        body = text or ""
        stopped = re.findall(r"^🔴\s+(\w+)", body, re.M)
        running = re.findall(r"^🟢\s+(\w+)", body, re.M)
        out.append("守护状态：运行中 %d 个，停止 %d 个。" % (len(running), len(stopped)))
        if stopped:
            out.append("停止：%s。请在系统终端执行 "
                       "`python smalltools/daemon/daemon_ctl.py restart all`"
                       "（IDE 沙箱派生子进程会被拦，报 exit=5）。" % "、".join(stopped))
        else:
            out.append("✅ 守护齐全，选股/推送链路可用。")
    elif kind == "daemon_health":
        body = text or ""
        line1 = (re.search(r"①[^\n]*", body) or [""])[0]
        probe_ok = "✅" in line1
        rows = re.findall(
            r"^\s*(\w+)\s+(running|stopped)\s+pid=(\S+)\s+探针=(\w+)\s+心跳=(.+?)\s+日志=",
            body, re.M)
        running = [r[0] for r in rows if r[1] == "running"]
        stopped = [r[0] for r in rows if r[1] != "running"]
        unknown = [r[0] for r in rows if r[3] == "unknown"]
        out.append("探针自检：%s" % ("✅ 可用" if probe_ok else
                                    "❌ 不可用 —— 当前会话探测失真，**别照着下面的 stopped 手工拉起**"))
        out.append("存活：运行中 %d 个（%s）；停止 %d 个（%s）。"
                   % (len(running), "、".join(running) or "-",
                      len(stopped), "、".join(stopped) or "-"))
        if unknown:
            out.append("⚠ 探不到（unknown）%s：探不到 ≠ 进程死了，先查探针自检。" % "、".join(unknown))
        sec3 = body.split("③")[-1].split("④")[0] if "③" in body else ""
        if "（空）" not in sec3 and sec3.strip():
            out.append("⚠ 有槽位正在退避（死循环早期信号）：%s"
                       % " ".join(sec3.split("\n")[1:3]).strip()[:120])
        # 运维留痕只看最近 60 分钟（ops jsonl 是追加式历史，历史条目不代表当前故障）
        recent = []
        for m in re.finditer(r"\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\][^\n]*", body):
            try:
                ts = dt.datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")
            except Exception:
                continue
            if (dt.datetime.now() - ts).total_seconds() <= 3600:
                recent.append(m.group(0))
        _snh = [x for x in recent if "start_no_heartbeat" in x]
        if _snh:
            _t = (_snh[-1].split("]")[0] + "]").strip("[]")
            out.append("⚠ 最近 60 分钟内有一次「启动后 25s 未建立心跳被终止」（%s）"
                       "——半死进程已被自动拦掉；若该守护现在仍 stopped，重拉一次即可。" % _t)
        if any("probe_failed" in x for x in recent):
            out.append("⚠ 探针自检失败过（watchdog 已跳过拉起，避免重复派生）。")
        if any("probe_unknown" in x for x in recent):
            out.append("⚠ 有守护探不到（unknown）：探不到 ≠ 死了，先看探针自检。")
    elif kind == "preflight":
        good = len(re.findall(r"✅", text or ""))
        bad = [x.strip() for x in (text or "").splitlines() if "❌" in x]
        out.append("预检通过 %d 项，阻塞 %d 项。" % (good, len(bad)))
        out.extend("· " + x for x in bad[:6])
        out.append("全部通过才可推单；有阻塞项按上面提示处理。")
    elif kind == "qmt_status":
        d = _json_obj(text or "") or {}
        hb = d.get("heartbeat") or {}
        fills = d.get("fills") or {}
        orders = d.get("orders") or {}
        meta = d.get("meta_export") or {}
        out.append("数据源档位：%s%s" % (d.get("data_source") or "?",
                   "（周末备份模式）" if d.get("weekend_backup") else ""))
        qa = d.get("qmt_alive") or {}
        qage = qa.get("age_sec")
        if isinstance(qage, (int, float)) and qage <= 300:
            out.append("✅ QMT 策略在运行：%s 于 %s 更新（%.0fs 前）。"
                       % (qa.get("source") or "-", qa.get("time") or "-", qage))
        elif isinstance(qage, (int, float)):
            out.append("❌ QMT 策略可能停了：%s 已 %.0f 分钟未更新。"
                       % (qa.get("source") or "-", qage / 60.0))
        age = hb.get("age_sec")
        out.append("PC 授权心跳：live=%s sim=%s age=%ss，超过 30s 的新单会 BLOCKED。"
                   % (hb.get("live"), hb.get("sim"), age))
        if isinstance(age, (int, float)) and age > 300 and isinstance(qage, (int, float)) and qage <= 300:
            out.append("⚠ PC 授权心跳已陈旧 %.1f 小时（QMT 本身在跑，但 PC 侧没续期）。"
                       "① 启动常驻守护：`python smalltools/daemon/daemon_ctl.py start qmt_heartbeat`"
                       "（每15s自动续，根治）；② 应急立即刷一次："
                       "`python smalltools/daemon/qmt_heartbeat_daemon.py --once`；"
                       "③ 刷完重跑本页「QMT 开盘预检」确认 ✅。**注意：日常巡检只检查、不续期**。"
                       % (age / 3600.0))
        elif isinstance(age, (int, float)) and age > 300:
            out.append("⚠ PC 授权心跳已陈旧 %.1f 小时：QMT 与守护都需检查。"
                       % (age / 3600.0))
        out.append("成交回执：%s；未消费订单：%s 条。"
                   % (fills.get("counts") or {}, len(orders.get("rows") or [])))
        out.append("回执是 fills.json 滚动最近 500 条，不全是今天的；"
                   "要按日看请用「强制推单 → 成交对账」。")
        if meta.get("stale"):
            out.append("⚠ 元数据导出陈旧：%s" % (meta.get("recommend") or "需在 QMT 重新运行策略"))
        out.append("完整明细在下方原始输出；这里只提炼最影响下单的四项。")
    elif kind == "picks":
        pass  # 本地动作已经写好结论
    elif kind == "jobs":
        pass
    elif kind == "joblog":
        pass
    elif kind == "force":
        blocked = len(re.findall(r"BLOCKED", text or ""))
        sent = len(re.findall(r"\bSENT\b", text or ""))
        deal = len(re.findall(r"\bDEAL\b", text or ""))
        out.append("本次输出：SENT %d / DEAL %d / BLOCKED %d。" % (sent, deal, blocked))
        if blocked:
            out.append("⚠ BLOCKED 的原因是 token 超过 30s 失效；"
                       "用「推单 + 保活 300 秒」或先做「心跳续期」。")
        if sent or deal:
            out.append("✅ QMT 已接收报单；是否成交以「成交对账」结果为准，SENT ≠ 成交。")
        if not (blocked or sent or deal):
            out.append("没有报单回执：确认 orders.json 有未消费单、QMT 模型在运行。")
    elif kind == "audit":
        stages = collections.Counter()
        for line in (text or "").splitlines():
            for k in ("成交", "已报未成交", "已下发未执行", "待下发"):
                if k in line:
                    stages[k] += 1
        out.append("阶段统计：%s。" % (dict(stages) or "未识别到订单阶段"))
        out.append("「已报未成交」正常；长时间停在「已下发未执行」说明 QMT 轮询没读到单。")
    elif kind == "gateway":
        if "❌" in (text or ""):
            out.append("⚠ 网关自检有失败项，先看下方原始输出。")
        else:
            out.append("✅ 网关自检通过。paper 模式不会真下单；真单需 TRADE_LIVE=1。")
    else:
        lines = [x for x in (text or "").splitlines() if x.strip()]
        warn = [x for x in lines if x.strip().startswith(("⚠", "❌", "[warn]"))]
        out.append("命令执行完成，输出 %d 行。" % len(lines))
        out.extend("· " + x.strip()[:120] for x in warn[:4])
        if not warn:
            out.append("没有发现告警；细节在下方原始输出。")
    return out or ["命令已执行，无输出。"], _OK


# ═══════════════ 执行器 + 结果面板 ═══════════════
class _ResultRunner(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.step = None
        self.proc = None
        self.queue = []
        self.status = QLabel("选一个步骤，点「▶ 执行」；结果会自动解读。")
        self.status.setStyleSheet("color:#666;")
        self.status.setWordWrap(True)
        self.conclusion = QPlainTextEdit()
        self.conclusion.setReadOnly(True)
        self.conclusion.setMaximumHeight(190)
        self.conclusion.setPlaceholderText("结果解读会显示在这里")
        self.raw = QPlainTextEdit()
        self.raw.setReadOnly(True)
        self.raw.setMaximumBlockCount(4000)
        self.raw.setPlaceholderText("原始输出（折叠）")
        f = QFont("Consolas")
        f.setPointSize(9)
        self.raw.setFont(f)
        self.raw.hide()
        self.toggle = QToolButton()
        self.toggle.setText("展开原始输出 ▾")
        self.toggle.setCheckable(True)
        self.toggle.toggled.connect(self.raw.setVisible)
        v = QVBoxLayout(self)
        v.setContentsMargins(2, 2, 2, 2)
        v.addWidget(self.status)
        v.addWidget(self.conclusion)
        h = QHBoxLayout()
        h.addWidget(self.toggle)
        h.addStretch(1)
        b = QPushButton("复制解读")
        b.clicked.connect(lambda: QApplication.clipboard().setText(self.conclusion.toPlainText()))
        h.addWidget(b)
        v.addLayout(h)
        v.addWidget(self.raw, 1)

    def run(self, step):
        self.step = step
        self.raw.clear()
        self.conclusion.clear()
        if step.get("local"):
            self._local(step)
            return
        st = py_runner.smalltools_dir()
        py = py_runner.python_exe()
        if not st or not py:
            self.status.setText("需要 smalltools 目录 + python 解释器")
            return
        path = os.path.join(st, step["script"])
        if not os.path.isfile(path):
            self.status.setText("未找到脚本 %s" % path)
            return
        full = ("python smalltools/%s %s" % (step["script"], " ".join(step["args"]))).rstrip()
        self.raw.appendPlainText("$ " + full)
        self.status.setText("⏳ 运行中：%s" % step["title"])
        self.proc = QProcess(self)
        self.proc.setWorkingDirectory(st)
        self.proc.setProcessChannelMode(QProcess.MergedChannels)
        py_runner.hide_qprocess_window(self.proc)
        penv = QProcessEnvironment.systemEnvironment()
        for k, val in py_runner.make_env().items():
            penv.insert(k, val)
        self.proc.setProcessEnvironment(penv)
        self.proc.readyReadStandardOutput.connect(self._on_out)
        self.proc.finished.connect(self._on_done)
        self.proc.start(py, [path] + list(step["args"]))

    def _on_out(self):
        if not self.proc:
            return
        raw = bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace")
        for line in raw.splitlines():
            if line.strip():
                self.raw.appendPlainText(line.rstrip())
        self.raw.verticalScrollBar().setValue(self.raw.verticalScrollBar().maximum())

    def _on_done(self, code, _st):
        text = self.raw.toPlainText()
        lines, color = interpret(self.step or {}, text, code)
        self.conclusion.setPlainText("\n".join(lines))
        self.conclusion.setStyleSheet("color:%s;" % color.name())
        self.status.setText(("✅ 完成 exit=%s" % code) if code == 0 else ("❌ 失败 exit=%s" % code))
        self.status.setStyleSheet("color:%s;" % color.name())

    # ── 本地读取类步骤（不起子进程，结论即结果） ──
    def _local(self, step):
        what = step["local"]
        lines, color = [], _OK
        try:
            if what == "picks":
                p = os.path.join(py_runner.data_dir() or "", "push_latest.json")
                d = json.load(open(p, encoding="utf-8"))
                items = (d.get("items") or {}).get("picks") or {}
                rows = items.get("rows") or []
                lines.append("推送包生成：%s ｜ 数据截止 %s ｜ 候选 %d 只"
                             % (d.get("generated_at"), d.get("asof"), len(rows)))
                # 2026-12-10：用户问「怎么还是昨天入选」——文件是今天 08:10 的 pre8_light
                # 复用包，但 DAG 最新结果还是 12-08，必须把真实来源日期摊开。
                _dag = os.path.join(py_runner.repo_root() or "", "AutoQuant", "data",
                                    "dag_screen_latest.json")
                try:
                    _dd = json.load(open(_dag, encoding="utf-8"))
                    _asof = str(_dd.get("asof") or "")[:10]
                    if _asof and _asof != time.strftime("%Y-%m-%d"):
                        lines.append("⚠ DAG 最新结果 asof=%s（今天尚未重选）；下面候选是上一轮复用的，"
                                     "不是今天新选出来的。" % _asof)
                except Exception:  # noqa: BLE001
                    lines.append("⚠ 未找到 DAG 结果文件，候选可能来自上一轮复用。")
                for r in rows[:10]:
                    lines.append("· %s %s ｜ %s ｜ 入选价 %s"
                                 % (r[0], r[1], r[4] if len(r) > 4 else "", r[10] if len(r) > 10 else ""))
                lines.append("解读：这是 APK「PC 精选」看到的同一份候选；入选价是记录价，不等于成交价。")
            elif what == "jobs":
                p = _auto_file("auto_jobs.json")
                d = json.load(open(p, encoding="utf-8"))
                jobs = d.get("jobs") or []
                on = [j for j in jobs if j.get("enabled")]
                lines.append("任务 %d 个，启用 %d 个 ｜ %s" % (len(jobs), len(on), p))
                c = collections.Counter(j.get("template") for j in jobs)
                lines.append("模板分布：%s" % dict(c))
                lines.append("解读：引擎默认 paper + dry_run，不会自动下真单；"
                             "「今日/累计」是触发次数，不是成交笔数。")
            elif what == "joblog":
                p = _auto_file("auto_jobs_log.jsonl")
                rows = [json.loads(x) for x in open(p, encoding="utf-8") if x.strip()][-10:]
                for r in reversed(rows):
                    lines.append("· %s %s %s → %s" % (r.get("ts", ""), r.get("name", ""),
                                                       r.get("action", ""), r.get("result", "")))
                lines.append("解读：filled 在 paper 下是模拟成交；真实下单请到「成交对账」看 SENT/DEAL。")
            elif what == "advanced_trade":
                self._goto_advanced("完整任务管理")
                lines.append("已切到高级区「完整任务管理」。")
        except Exception as e:  # noqa: BLE001
            lines, color = ["❌ 本地读取失败：%s" % e], _BAD
        self.conclusion.setPlainText("\n".join(lines))
        self.conclusion.setStyleSheet("color:%s;" % color.name())
        self.status.setText("✅ 本地读取完成（未执行命令）")
        self.status.setStyleSheet("color:%s;" % color.name())

    def _goto_advanced(self, title):
        fn = getattr(self, "goto_advanced", None)
        if fn:
            fn(title)


class TradeOpsTab(QWidget):
    """一个页面讲清「什么时候用 → 点哪里 → 执行什么命令 → 结果怎么读」。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.cur_scene = SCENARIOS[0]
        self.step_btns = []
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.main_tabs = QTabWidget()
        work = QWidget()
        v = QVBoxLayout(work)
        v.setContentsMargins(6, 6, 6, 6)
        head = QLabel("交易与运维 — 按场景操作")
        head.setStyleSheet("font-weight:bold; font-size:15px;")
        v.addWidget(head)
        self.intro = QLabel()
        self.intro.setWordWrap(True)
        self.intro.setStyleSheet("color:#555;")
        v.addWidget(self.intro)
        chips = QHBoxLayout()
        for s in SCENARIOS:
            b = QPushButton(s["title"])
            b.setCheckable(True)
            b.clicked.connect(lambda _c, key=s["key"]: self.select_scene(key))
            chips.addWidget(b)
            setattr(self, "_chip_" + s["key"], b)
        chips.addStretch(1)
        v.addLayout(chips)

        # 2026-12-10：复制策略源码是这个页最常用的动作，不再要求进「QMT 强制选择」子页。
        quick = QHBoxLayout()
        quick.addWidget(QLabel("策略源码"))
        self.quick_strategy = QComboBox()
        self.quick_strategy.addItems(["WBO.py", "WBO_Meta.py", "WBO_CB.py"])
        self.quick_strategy.view().setMinimumWidth(320)
        quick.addWidget(self.quick_strategy)
        b_copy = QPushButton("⧉ 复制到剪贴板")
        b_copy.clicked.connect(self._quick_copy_strategy)
        quick.addWidget(b_copy)
        # 2026-12-11 用户要求：粘贴按钮右侧直接显示当前统一版本，避免复制错版本。
        try:
            from ui.gui.ops_tab import STRATEGY_VERSION as _SV
        except Exception:
            _SV = "v20261209a"
        self.strategy_ver_lab = QLabel("当前版本 %s（三份源码统一）" % _SV)
        self.strategy_ver_lab.setStyleSheet("color:#E65100; font-weight:bold;")
        quick.addWidget(self.strategy_ver_lab)
        quick.addWidget(QLabel("（QMT 编辑器 Ctrl+A 后从第一列粘贴）"))
        self.quick_strategy.currentTextChanged.connect(
            lambda _t: self.strategy_ver_lab.setText(
                "当前版本 %s（三份源码统一）" % _SV))
        quick.addStretch(1)
        v.addLayout(quick)

        # 2026-12-12 用户口径：「app.py 启动 2 秒后自动跑『下载 7 包 → 拟合 → 上传参数』
        # 闭环，拟合要构建信号缓存（加载 400MB 行情库）」→ **放到自动交易面板，
        # 经用户手动点击之后再执行**。
        # 原因：拟合会加载 400MB 行情库构建信号缓存，峰值 4~6GB 虚拟内存；
        # 启动 2s 即自动跑会抢占 CPU、触发系统「低虚拟内存」告警。
        # 现在启动只做只读检查（发现 N 个新包 → 提示），真正执行由本面板按钮触发。
        cloud = QHBoxLayout()
        cloud.addWidget(QLabel("云端同步"))
        self.cloud_btn = QPushButton("☁ 下载 7 包 → 拟合 → 上传参数")
        self.cloud_btn.setToolTip(
            "手动执行云端闭环：下载 COS 新数据包 → 构建信号缓存并拟合 → 新参数回流手机端。\n"
            "会加载 400MB 行情库构建信号缓存（峰值数 GB 内存），建议空闲时执行。")
        self.cloud_btn.clicked.connect(self._run_cloud_sync)
        cloud.addWidget(self.cloud_btn)
        self.cloud_status = QLabel("就绪")
        self.cloud_status.setStyleSheet("color:#555;")
        cloud.addWidget(self.cloud_status, 1)
        v.addLayout(cloud)

        body = QHBoxLayout()
        self.step_area = QScrollArea()
        self.step_area.setWidgetResizable(True)
        self.step_area.setMinimumWidth(430)
        self.step_host = QWidget()
        self.step_layout = QVBoxLayout(self.step_host)
        self.step_layout.setContentsMargins(2, 2, 2, 2)
        self.step_area.setWidget(self.step_host)
        body.addWidget(self.step_area, 1)
        self.runner = _ResultRunner()
        self.runner.setMinimumWidth(520)
        body.addWidget(self.runner, 1)
        v.addLayout(body, 1)

        self.runner.goto_advanced = lambda title=None: self._goto_tab(title)
        self._adv_dialog = None

        self.select_scene("daily")

        readme = QPlainTextEdit()
        readme.setReadOnly(True)
        readme.setPlainText(
            "交易与运维 · 使用说明\n"
            "════════════════════════════════════════\n"
            "\n"
            "【怎么用】\n"
            "  按「人要做的事」分 5 个场景：日常巡检 / 强制推单 / 自动任务 / 数据维护 / 异常处置。\n"
            "  点场景胶囊 → 左侧看步骤卡（做什么、何时用）→ 右侧结果区看解读与原始输出。\n"
            "\n"
            "【策略源码 · 重要】\n"
            "  首屏下拉选 WBO.py / WBO_Meta.py / WBO_CB.py → 点「复制到剪贴板」\n"
            "  → 打开 QMT 模型编辑器 Ctrl+A 整段粘贴 → 重新加密运行。\n"
            "  三个策略版本统一 v20261209a；只改 PC 源码不生效，必须重粘进 QMT。\n"
            "\n"
            "【五个场景】\n"
            "  ① 日常巡检　确认 5 个守护在跑、QMT 链路通、数据源档位对，再看今日候选。\n"
            "  ② 强制推单　仅在候选/QMT/风控都正常时用；「预览订单」只算不写盘，「写入订单」才写盘。\n"
            "  ③ 自动任务　自动买卖/持仓同步/日切等常驻任务，非必要不手点。\n"
            "  ④ 数据维护　K线/板块/研报等补数；源码改动后守护需 restart 才生效。\n"
            "  ⑤ 异常处置　守护停 / 页面卡 / 心跳旧时按这里排查。\n"
            "\n"
            "【结果区】\n"
            "  绿色=通过　红色=阻塞　原始输出可折叠　命令原文可复制。\n"
            "  「高级」按钮打开完整任务管理（独立窗口），保留老功能。\n"
            "\n"
            "【与「QMT 持仓/委托/成交」页的分工】\n"
            "  那边只看执行结果/回执/巡诊；本页负责操作与命令，源码复制只在此处。")
        readme.setStyleSheet("background:#121A24; color:#CFD8E3; font-family:Consolas; font-size:11px;")
        self.main_tabs.addTab(work, "操作台")
        self.main_tabs.addTab(readme, "📖 README")
        # 2026-12-17：完整任务管理/全部命令放操作台旁边（原「高级」独立窗口按钮）
        self.main_tabs.addTab(LazyTab(
            lambda: __import__("ui.gui.auto_trade_tab", fromlist=["AutoTradeTab"]).AutoTradeTab(),
            "完整任务管理"), "完整任务管理")
        from ui.gui.ops_tab import TerminalPanel
        self.main_tabs.addTab(LazyTab(lambda: TerminalPanel(), "全部命令"), "全部命令")
        outer.addWidget(self.main_tabs, 1)

    def _run_cloud_sync(self):
        """手动触发云端闭环：下载 7 包 → 拟合 → 上传参数（2026-12-12 用户口径）。

        实现放在主窗口（`app.py::_start_cloud_sync`），本页只做入口，
        保证「下载 → 拟合 → 上传」逻辑仍只有一处（单一事实源）。
        """
        win = self.window()
        fn = getattr(win, "_start_cloud_sync", None)
        if not callable(fn):
            self.cloud_status.setText("❌ 当前窗口没有云端同步入口")
            return
        self.cloud_btn.setEnabled(False)
        self.cloud_status.setText("⏳ 云端同步进行中：下载新数据 → 拟合 → 上传…")
        try:
            fn(dry=False)
        except Exception as e:  # noqa: BLE001
            self.cloud_btn.setEnabled(True)
            self.cloud_status.setText("❌ 云端同步启动失败：%s" % e)
            return
        # 主窗口的 _on_cloud_finished 会把结果写进状态栏；这里轮询线程状态
        # 恢复按钮可用（不重复实现业务逻辑）。
        self._cloud_poll(0)

    def _cloud_poll(self, n):
        """轮询主窗口 cloud_thread 是否结束（最多 3 小时）。"""
        if n > 10800:
            self.cloud_btn.setEnabled(True)
            self.cloud_status.setText("⏱ 云端同步仍在运行（超时未结束）")
            return
        win = self.window()
        th = getattr(win, "cloud_thread", None)
        if th is not None and th.isRunning():
            QTimer.singleShot(1000, lambda: self._cloud_poll(n + 1))
            return
        self.cloud_btn.setEnabled(True)
        self.cloud_status.setText("✅ 云端同步已结束（结果见主窗口状态栏）")

    def _quick_copy_strategy(self):
        """首屏直取三个 QMT 策略源码；不进子页、不起子进程。"""
        name = self.quick_strategy.currentText()
        try:
            from ui.gui.ops_tab import STRATEGY_VERSION
            # 2026-12-11：exe 冻结后 __file__ 在 _internal/ui/gui，naive 三层上跳找不到仓库；
            # 改用 py_runner.repo_root（覆盖源码/onedir/多盘符），再逐个候选兜底。
            root = py_runner.repo_root()
            if not root:
                here = os.path.dirname(os.path.abspath(__file__))
                exe_dir = os.path.dirname(os.path.abspath(sys.executable))
                for c in (os.path.join(here, "..", "..", ".."),
                          os.path.join(exe_dir, "..", "..", ".."),
                          os.environ.get("STOCKANALYSIS_ROOT", ""),
                          r"E://Android//StockAnalysis", r"D://StockAnalysis"):
                    c = os.path.abspath(c) if c else ""
                    if c and os.path.isfile(os.path.join(c, "core", "qmt", name)):
                        root = c
                        break
            p = os.path.join(root or "", "core", "qmt", name)
            if not os.path.isfile(p):
                raise FileNotFoundError("找不到 %s（仓库根=%s）" % (p, root or "未定位"))
            s = open(p, encoding="utf-8").read()
            s = s.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
            lines = s.split("\n")
            if lines and lines[0][:1] in (" ", "\t"):
                lines[0] = lines[0].lstrip()
            QApplication.clipboard().setText("\n".join(lines))
            self.runner.status.setText("✅ 已复制 %s（%s）→ QMT 编辑器 Ctrl+A 后粘贴"
                                       % (name, STRATEGY_VERSION))
        except Exception as e:  # noqa: BLE001
            self.runner.status.setText("❌ 复制 %s 失败：%s" % (name, e))

    def _goto_tab(self, title=None):
        """runner 里的「打开完整任务管理」跳到操作台旁的同名 Tab。"""
        target = title or "完整任务管理"
        for i in range(self.main_tabs.count()):
            if self.main_tabs.tabText(i) == target:
                self.main_tabs.setCurrentIndex(i)
                return

    def _open_advanced(self, title=None):
        """兼容旧入口：改为切到操作台旁的 Tab（不再开独立窗口）。"""
        self._goto_tab(title)

    def select_scene(self, key):
        scene = next((s for s in SCENARIOS if s["key"] == key), SCENARIOS[0])
        self.cur_scene = scene
        for s in SCENARIOS:
            getattr(self, "_chip_" + s["key"]).setChecked(s["key"] == key)
        self.intro.setText("适用：%s\n%s" % (scene["when"], scene["intro"]))
        while self.step_layout.count():
            it = self.step_layout.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        for i, step in enumerate(scene["steps"], 1):
            self.step_layout.addWidget(self._card(i, step))
        # 2026-12-17：执行/复制统一放在步骤列表末尾（原每卡一个按钮太散）
        bar = QHBoxLayout()
        run = QPushButton("▶ 执行勾选的步骤")
        run.setStyleSheet("background:#2E7D32; color:white; font-weight:bold;")
        run.clicked.connect(self._run_checked)
        bar.addWidget(run)
        cp = QPushButton("复制勾选的命令")
        cp.clicked.connect(self._copy_checked)
        bar.addWidget(cp)
        allb = QPushButton("全选")
        allb.clicked.connect(lambda: self._toggle_all(True))
        bar.addWidget(allb)
        noneb = QPushButton("全不选")
        noneb.clicked.connect(lambda: self._toggle_all(False))
        bar.addWidget(noneb)
        bar.addStretch(1)
        self.step_layout.addLayout(bar)
        self.step_layout.addStretch(1)

    def _card(self, idx, step):
        card = QFrame()
        card.setFrameShape(QFrame.StyledPanel)
        lay = QVBoxLayout(card)
        # 2026-12-17 用户口径：序号改复选框（可勾选批量执行），执行/复制统一放到步骤列表末尾。
        lay.setContentsMargins(8, 3, 8, 3)
        lay.setSpacing(2)
        title = QCheckBox("%d. %s" % (idx, step["title"]))
        title.setChecked(True)
        title.setStyleSheet("font-weight:bold;")
        lay.addWidget(title)
        step["_chk"] = title  # 统一操作栏读取勾选状态
        why = QLabel(step["why"])
        why.setWordWrap(True)
        why.setStyleSheet("color:#555;")
        lay.addWidget(why)
        cmd = QLabel(step["cmd"])
        cmd.setWordWrap(True)
        cmd.setTextInteractionFlags(Qt.TextSelectableByMouse)
        f = QFont("Consolas")
        f.setPointSize(8)
        cmd.setFont(f)
        # 2026-12-09 真机冒烟发现：全局深色 QSS 下浅底+白字几乎看不清，必须显式配色。
        cmd.setStyleSheet("background:#202328; color:#E8E8E8; padding:3px;")
        lay.addWidget(cmd)
        exp = QLabel("预期：" + step["expect"])
        exp.setWordWrap(True)
        exp.setStyleSheet("color:#1B5E20;")
        lay.addWidget(exp)
        # 2026-12-17：每卡的「执行/复制命令」已统一移到步骤列表末尾的操作栏
        return card

    def _checked_steps(self):
        return [s for s in self.cur_scene["steps"] if s.get("_chk") and s["_chk"].isChecked()]

    def _toggle_all(self, on):
        for s in self.cur_scene["steps"]:
            if s.get("_chk"):
                s["_chk"].setChecked(on)

    def _copy_checked(self):
        cmds = [s["cmd"] for s in self._checked_steps() if s.get("cmd")]
        if not cmds:
            self.runner.status.setText("未勾选任何命令")
            return
        QApplication.clipboard().setText("\n".join(cmds))
        self.runner.status.setText("已复制 %d 条勾选的命令" % len(cmds))

    def _run_checked(self):
        steps = self._checked_steps()
        if not steps:
            self.runner.status.setText("未勾选任何步骤")
            return
        for s in steps:
            self._run(s)

    def _run(self, step):
        if step.get("confirm"):
            from PyQt5.QtWidgets import QMessageBox
            r = QMessageBox.question(self, "确认执行", step["title"] + "\n\n" + step["why"]
                                     + "\n\n该操作会改数据，执行前会自动备份。确定继续？")
            if r != QMessageBox.Yes:
                return
        self.runner.run(step)
