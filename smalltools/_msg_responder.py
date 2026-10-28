#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""APK ↔ PC「登录即聊」常驻应答器（无 GUI 版，2026-09-22）。

## 为什么要有这个脚本

自动应答能力原本只写在 GUI 面板里
（`AutoQuant/autoquant/gui/msg_consumer_tab.py` 的 `MsgConsumerWorker`），
必须 exe 开着、且手动点「启动」才工作 —— **GUI 一关，APK 发来的消息就一直
pending**，用户要等到有人（AI）在会话里主动去查才收到回复（实测 2 分钟级）。

本脚本把那个 worker 抽成**独立常驻守护**，接入 `_daemon_ctl` 统一管理：

- **秒级 ACK**：收到立刻回「⏳ 已收到…正在分析」，先消除"对方收到没"的等待焦虑
- **真 AI 分析**：走 `agent_loop.run_agent_plan`（Agent 模式，LLM 自行决定调哪些工具）
- **结论/过程分流**：conclusion → APK「对话」Tab；steps → 「日志」Tab
  （与 2026-09-21 定下的「结论 vs 过程」口径一致）
- **单实例锁**：`_msg_responder.lock` 记 PID，进程活着就直接退出，
  防止两个实例各自消费同一条指令（**同一条"每日选股"被跑两遍**）

## 用法

    python _msg_responder.py --daemon                  # 常驻（由 _daemon_ctl 调用）
    python _msg_responder.py --once                    # 处理完当前积压即退出
    python _msg_responder.py --daemon --poll 1.5 --max-turns 10

## 关于 ACK 的实现细节

`DataService.reply_msg` 会把 inbox 消息标记为 `replied` 并往 outbox 追加一条。
**它不检查当前状态**，所以可以被调用两次 —— 正好用来实现「先 ACK、再结论」：
第二次调用同样能找到该消息，再追加一条 outbox 记录。APK 侧因此会看到两条气泡：
`⏳ 已收到…` 然后 `💬 结论…`。
"""
from __future__ import annotations

import argparse
import atexit
import os
import sys
import time
import datetime
import threading
import queue

HERE = os.path.dirname(os.path.abspath(__file__))
LOCK = os.path.join(HERE, "_msg_responder.lock")

# AutoQuant/autoquant 里有 data_service / agent_loop / ai_config
_AQ = os.path.join(os.path.dirname(HERE), "AutoQuant", "autoquant")
if os.path.isdir(_AQ) and _AQ not in sys.path:
    sys.path.insert(0, _AQ)


def _log(msg: str) -> None:
    print("[%s] %s" % (datetime.datetime.now().strftime("%H:%M:%S"), msg), flush=True)


def _alive(pid: int) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except Exception:
        return False
    return True


def _acquire_lock() -> bool:
    """单实例锁：已有活着的实例则拒绝启动（防止重复消费同一条指令）。"""
    try:
        if os.path.exists(LOCK):
            try:
                with open(LOCK, encoding="utf-8") as f:
                    pid = int((f.read() or "").strip() or 0)
            except Exception:
                pid = 0
            if _alive(pid) and pid != os.getpid():
                _log("已有实例在运行（pid=%s），本次退出" % pid)
                return False
        with open(LOCK, "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
        return True
    except Exception as e:  # noqa: BLE001
        # 锁本身写不了不应该阻止应答（_daemon_ctl 另有 PID 兜底）
        _log("锁文件不可用（继续运行）: %s" % e)
        return True


def _release_lock() -> None:
    try:
        if os.path.exists(LOCK):
            with open(LOCK, encoding="utf-8") as f:
                if (f.read() or "").strip() == str(os.getpid()):
                    os.remove(LOCK)
    except Exception:
        pass


def _strip_md_headers(s: str) -> str:
    """去掉「### 分析结论」这类 Markdown 标题与开头分隔线（2026-09-23 用户口径：
    对话里不需要标题装饰，直接给结论文本）。"""
    if not s:
        return s
    lines = [l for l in s.splitlines()
             if not l.strip().startswith("#") and l.strip() not in ("---", "***", "___")]
    out = "\n".join(lines).strip()
    return out or s.strip()


def _detail_of(result: dict) -> str:
    """把 Agent 的执行步骤整理成「过程」明细 → APK「日志」Tab。"""
    steps = result.get("steps") or []
    if not steps:
        return ""
    lines = []
    for i, s in enumerate(steps, 1):
        if isinstance(s, dict):
            lines.append("%d. %s" % (i, s.get("text") or s.get("name") or str(s)))
        else:
            lines.append("%d. %s" % (i, str(s)))
    return "\n".join(lines)


def _is_review_cmd(content: str) -> bool:
    """是否为「要求生成/推送收盘复盘」的指令（2026-09-23 新增，2026-09-26 放宽）。

    ## 判定层级
    1. 不含「复盘」→ 否。
    2. 短指令式（去标点后 ≤ 8 字，如「复盘」「收盘复盘」「帮我复盘」
       「复盘并推送」）→ 直接走确定性收盘复盘路由（用户要的就是那张表）。
    3. 较长句子（多为开放式讨论，如「复盘一下今天亏在哪」）→ 仍需动作词
       （推送/发/生成…）才走路由，否则交给 LLM 分析。
    """
    import re
    c = re.sub(r"[\s\.。！!?？]+", "", content or "")
    if not c or "复盘" not in c:
        return False
    if len(c) <= 8:
        return True
    acts = ("推送", "发我", "发一份", "发给", "给我", "生成", "来一份",
            "出一份", "做一份", "发下", "发个", "看看复盘", "要复盘")
    return any(a in c for a in acts)


class Responder:
    def __init__(self, provider_id=None, max_turns=10, ack=True):
        self.provider_id = provider_id
        self.max_turns = max_turns
        self.ack = ack
        from data_service import DataService  # noqa: PLC0415
        self.svc = DataService()
        self._longq = LongTaskQueue(self)  # 后台长任务队列（回溯拟合等）
        try:
            from agent_loop import run_agent_plan  # noqa: PLC0415
            self.run_agent_plan = run_agent_plan
        except Exception as e:  # noqa: BLE001
            self.run_agent_plan = None
            _log("⚠️ agent_loop 不可用：%s（将只回 ACK 与错误提示）" % e)

    # ── 收盘复盘（2026-09-23 新增）──
    def _handle_review(self, msg_id: str, content: str) -> None:
        """执行收盘复盘，并以**表格**推送到 APK「股票」Tab。

        ## 为什么要子进程而不是直接 import 调用

        复盘要生成 CSV → 合并长图 → XLSX，耗时可达 1~2 分钟。
        responder 是**常驻进程**，同步调用会把消息轮询整段卡住（期间其它消息
        收不到 ACK）。子进程隔离后，主循环继续工作。

        ## 为什么要 kind="candidates"

        见 `_daily_intel.push_review`：APK 的「股票」Tab 只消费
        `kind="candidates"`，默认 `notice` 会落到别的分类 → 用户看不到表格。
        """
        import os as _os
        import subprocess
        try:
            self.svc.reply_msg(msg_id, "收到，正在生成收盘复盘表格（约 1~2 分钟），完成后自动推送到「股票」Tab…")
        except Exception:  # noqa: BLE001
            pass
        try:
            here = _os.path.dirname(_os.path.abspath(__file__))
            proc = subprocess.run(
                [sys.executable, "_daily_intel.py", "--slot", "review"],
                cwd=here, capture_output=True, text=True,
                timeout=900, encoding="utf-8", errors="replace")
            out = ((proc.stdout or "") + (proc.stderr or "")).strip()
            tail = [ln for ln in out.splitlines() if ln.strip()][-10:]
            if proc.returncode == 0 and "复盘完成" in out:
                head = "✅ 收盘复盘已生成并推送，请到「股票」Tab 查看表格。"
            elif proc.returncode == 0:
                head = "⚠️ 复盘脚本已执行，但未检测到「复盘完成」标记，请核对日志。"
            else:
                head = "⚠️ 复盘执行失败（返回码 %s）。" % proc.returncode
            self.svc.reply_msg(msg_id, head + ("\n\n" + "\n".join(tail) if tail else ""))
            _log("   ↳ 复盘执行完毕 rc=%s" % proc.returncode)
        except subprocess.TimeoutExpired:
            self.svc.reply_msg(msg_id, "⚠️ 复盘超时（>15 分钟），已放弃。请查看 PC 日志。")
        except Exception as e:  # noqa: BLE001
            self.svc.reply_msg(msg_id, "⚠️ 复盘执行异常：%r" % e)
            _log("   ↳ 复盘异常: %r" % e)

    # ── 按需导出 XLSX（2026-09-22 用户方案A）──
    def _handle_export(self, msg_id: str, content: str) -> None:
        """把**最近一轮**的 XLSX 上传到 COS，并把 key 回传 APK。

        ## 为什么改成按需
        用户方案A：长图不传、XLSX 也**不随每轮推送上传**（省流量）。
        只有 APK 点「导出 XLSX」时才由这里上传一次。
        实测结构化表格 payload 才 12.2 KB，而 XLSX + 长图是 MB 级 ——
        每轮都传纯属浪费（COS 入流量虽免费，但手机下载要花用户流量）。

        ## 为什么走确定性逻辑而不是 LLM
        结果必须可预期：模型可能选错文件、也可能编造一个不存在的路径。
        """
        import glob
        import hashlib
        import os as _os
        import re as _re
        try:
            root = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
            d = _os.path.join(root, "smalltools", "data", "round_tables")
            xs = sorted(glob.glob(_os.path.join(d, "*.xlsx")),
                        key=_os.path.getmtime, reverse=True)
            if not xs:
                self.svc.reply_msg(msg_id, "⚠️ 没有找到 XLSX（本轮未生成？）")
                return
            path = xs[0]
            aq = _os.path.join(root, "AutoQuant", "autoquant")
            if _os.path.isdir(aq) and aq not in sys.path:
                sys.path.insert(0, aq)
            import cos_relay as R
            conf = R.load_cfg()

            base = _os.path.basename(path)
            stem, ext = _os.path.splitext(base)
            # ★ COS key 必须 ASCII（中文名会在签名/URL 阶段报 'ascii' codec 失败，已实测）
            slug = _re.sub(r"[^A-Za-z0-9]+", stem.encode("ascii", "ignore").decode() or "")
            if not slug:
                slug = "x" + hashlib.md5(stem.encode("utf-8")).hexdigest()[:10]
            key = "stockanalysis/bridge/files/%s%s" % (slug, ext)
            body = open(path, "rb").read()
            R.put_bytes(conf, key, body, content_type=
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
            files = [{"name": base, "key": key, "type": "xlsx", "size": len(body)}]
            up_kb = len(body) / 1024.0

            # 2026-09-23 用户口径：长图与 XLSX 同改**按需**——顺带上传同一轮的分段 PNG
            #（文件名含同一时间戳 _YYYYMMDD_HHMMSS，按它配对）。股票 Tab 平时只收
            # 结构化表格（~13KB 压缩数据），点「导出」才花流量拉图。
            ts_m = _re.search(r"(\d{8}_\d{6})", stem)
            if ts_m:
                pngs = sorted(glob.glob(_os.path.join(d, "*%s*.png" % ts_m.group(1))),
                              key=_os.path.getmtime)
                for pp in pngs:
                    try:
                        pb = _os.path.basename(pp)
                        pk = "stockanalysis/bridge/files/%s" % pb  # 文件名本身 ASCII
                        img = open(pp, "rb").read()
                        if len(img) > 8 * 1024 * 1024:
                            continue
                        R.put_bytes(conf, pk, img, content_type="image/png")
                        files.append({"name": pb, "key": pk,
                                      "type": "image", "size": len(img)})
                        up_kb += len(img) / 1024.0
                    except Exception as e:  # noqa: BLE001
                        _log("   ↳ PNG 上传失败 %s: %s" % (pp, e))

            # 以 kind=candidates 回传：APK 的 appendStockFiles 直接消费，
            # 复用已有附件逻辑，不再新增一套消息类型。
            try:
                import push_channel as PC
                PC.relay_push("XLSX + 分段长图已就绪（按需导出）",
                              "共 %d 个文件（XLSX×1 + 长图×%d），%.0f KB\n"
                              "请在 APK「股票」Tab 点击下载，点图可缩放。" %
                              (len(files), len(files) - 1, up_kb),
                              {}, kind="candidates", payload={"files": files},
                              force=True)   # 用户主动请求 → 不受 17:00~08:00 静默限制
            except Exception as e:  # noqa: BLE001
                _log("   ↳ 中继回传失败: %s" % e)
            self.svc.reply_msg(msg_id,
                               "✅ 已上传 %d 个文件（%.0f KB）→ APK「股票」Tab 可下载" %
                               (len(files), up_kb))
            _log("   ↳ 按需导出完成: %d 个文件 (%.0f KB)" % (len(files), up_kb))
        except Exception as e:  # noqa: BLE001
            try:
                self.svc.reply_msg(msg_id, "⚠️ 导出失败: %s" % e)
            except Exception:
                pass
            _log("   ↳ 导出失败: %s" % e)

    # ── 实仓一键推送（2026-09-23 用户需求 ③）──
    def _handle_push_holdings(self, msg_id: str) -> None:
        """读 data/_holdings.json → 与选股**同一套列**推送到 APK「股票」Tab。

        为什么走确定性逻辑而不是 LLM：结果必须可预期（模型可能编造路径/结果）。
        列口径完全复用 `_push_holdings.py`（内部复用 _publish_candidates 的统一表）。
        """
        import subprocess
        try:
            p = subprocess.run(
                [sys.executable, os.path.join(HERE, "_push_holdings.py")],
                capture_output=True, text=True, timeout=240, cwd=HERE)
            out = [l for l in (p.stdout or "").strip().splitlines() if l.strip()]
            ok = (p.returncode == 0)
            last = out[-1] if out else ("exit=%d" % p.returncode)
            # 脚本自身已带 ✓/✗ 前缀，这里不再叠加 ✅（避免「✅ ✓ …」重复）
            self.svc.reply_msg(msg_id, last if ok else ("⚠️ " + last))
            _log("   ↳ 实仓推送: %s" % last)
        except Exception as e:  # noqa: BLE001
            try:
                self.svc.reply_msg(msg_id, "⚠️ 实仓推送失败：%s" % e)
            except Exception:  # noqa: BLE001
                pass
            _log("   ↳ 实仓推送失败: %s" % e)

    # ── 对话上下文（2026-09-22 新增）──
    def _recent_context(self, exclude_id: str, n: int = 6) -> str:
        """取最近 n 轮「我 / 你」问答，拼给本次提问当上下文。

        ## 为什么必须有

        用户实测：连问几句后收到「我目前还未收到你提出的具体量化交易相关需求哦」。
        查下来不是 AI 能力问题，而是**交互缺陷** ——
        原先 `handle()` 把**单条消息**直接丢给 `agent_loop`，
        每次都是全新会话，AI **确实看不到**前面的问答，于是老实回答"没收到"。

        这条链路（APK → inbox → agent_loop）天然无状态，
        所以上下文必须在**这一层**补，而不是指望模型记住。
        """
        try:
            inbox = self.svc.get_inbox(state="replied", limit=max(4, n * 3)).get("messages") or []
        except Exception:                                        # noqa: BLE001
            return ""
        lines = []
        for m in inbox:
            if (m.get("id") or "") == exclude_id:
                continue
            q = (m.get("content") or "").strip().replace("\n", " ")
            a = (m.get("reply") or "").strip().replace("\n", " ")
            if not q:
                continue
            lines.append("我: %s" % q[:120])
            if a:
                lines.append("你: %s" % a[:160])
        return "\n".join(lines[-n * 2:])

    # ── 单条消息 ──
    # 并发上限：agent 分析是重 IO（LLM 多轮），同时最多 2 条，防 provider 打满
    _INFLIGHT = threading.Semaphore(2)

    # ───────────────────────────────────────────────────────────────
    # 命令分类：
    #   quick —— 秒级~分钟级（确定性指令 / LLM 对话），走既有路径
    #           （LLM 占 _INFLIGHT 槽，最多 2 并发）
    #   long  —— 分钟~数十分钟（回溯拟合等重任务），进后台长任务队列：
    #           不占 LLM 槽、串行执行（避免多任务压垮 PC）、结果回写 outbox
    #           （APK 占位气泡原地更新）+ 顺带 relay 推「股票」Tab
    # 设计目标：① 长任务先回"收到，正在执行…"占位，绝不卡 90s 轮询；
    #          ② 长任务不占 _INFLIGHT，新来的快命令优先返回（互不影响）；
    #          ③ 长任务串行，避免 PC 同时跑多个重任务。
    # ───────────────────────────────────────────────────────────────
    def classify(self, content: str):
        c = (content or "").strip().lower()
        # 长任务：回溯拟合 / 自拟合 / 回测 / walk-forward 等
        if any(k in c for k in ("回溯拟合", "自拟合", "拟合", "回测", "selffit",
                                "backtest", "walkforward", "walk forward", "滚动拟合")):
            return "long", "selffit"
        # 确定性指令（秒级，不进 LLM）
        if c.startswith("/export") or _is_review_cmd(content) \
           or c.startswith("/pushholdings") or content.strip() in ("推送实仓", "推送实仓到股票"):
            return "quick", "deterministic"
        return "quick", "llm"

    def _safe_handle(self, m: dict) -> None:
        """线程包装：异常兜底并告知用户（2026-09-23 异步化）。"""
        try:
            self.handle(m)
        except Exception as e:  # noqa: BLE001
            _log("单条处理失败: %s" % e)
            try:
                self.svc.reply_msg(m.get("id") or "⚠️ 处理异常：%s" % e)
            except Exception:  # noqa: BLE001
                pass

    def _ack_label(self, content, ctype, kind):
        """从用户输入抽取 ACK 占位要显示的任务名（如 季度复盘）。"""
        c = (content or "").strip()
        if ctype == "long":
            cl = c.lower()
            if "walk" in cl or "滚动" in cl or "回测" in cl:
                return "滚动回测"
            if "拟合" in cl:
                return "回溯拟合"
            return "长任务分析"
        for kw, lab in (("季度复盘", "季度复盘"), ("复盘", "复盘"),
                        ("选股", "选股分析"), ("持仓", "持仓分析"),
                        ("风控", "风控分析"), ("板块", "板块分析"),
                        ("龙头", "龙头分析"), ("资金流", "资金流分析")):
            if kw in c:
                return lab
        return c[:6] if c else "分析"

    def handle(self, m: dict) -> None:
        msg_id = (m.get("id") or "")
        content = (m.get("content") or "").strip()
        if not msg_id:
            return
        short = content[:40] + ("…" if len(content) > 40 else "")
        _log("📩 收到 [%s]：%s" % (msg_id[:12], short))

        if not content:
            try:
                self.svc.done_msg(msg_id)
            except Exception:
                pass
            return

        # ① 分类（纯文本判断，无 IO）
        ctype, kind = self.classify(content)

        # ② 两段式状态：先「命令到达」、再「真正执行」（APK 把后者当占位气泡原地替换）
        label = self._ack_label(content, ctype, kind)
        if self.ack:
            try:
                self.svc.reply_msg(msg_id, "收到%s任务（命令到达）" % label)
                _log("   ↳ 已回 命令到达")
            except Exception as e:  # noqa: BLE001
                _log("   ↳ 命令到达回执失败（不影响后续）: %s" % e)

        # ③ 长任务 → 后台队列（不占 LLM 槽），由 worker 回写终态
        if ctype == "long":
            self._longq.submit(msg_id, content, kind)
            return

        # ── 确定性指令（不进 LLM）──
        if content.lower().startswith("/export"):
            self._handle_export(msg_id, content)
            return
        if _is_review_cmd(content):
            self._handle_review(msg_id, content)
            return
        if content.lower().startswith("/pushholdings") or content.strip() in ("推送实仓", "推送实仓到股票"):
            self._handle_push_holdings(msg_id)
            return

        # ④ 真 AI 分析（命令已到达，标记「真正执行」）
        if self.ack:
            try:
                self.svc.reply_msg(msg_id, "执行%s任务（真正执行）" % label)
            except Exception:  # noqa: BLE001
                pass
        if self.run_agent_plan is None:
            self.svc.reply_msg(msg_id, "⚠️ agent_loop 不可用，无法自动分析，请稍后在 PC 侧处理。")
            return

        goal = content
        try:
            ctx = self._recent_context(exclude_id=msg_id)
            if ctx:
                goal = ("【最近对话（仅供你理解上下文，回答时**不要**逐条复述）】\n"
                        "%s\n\n【本次问题】\n%s" % (ctx, content))
                _log("   ↳ 已附带 %d 行历史上下文" % ctx.count("\n"))
        except Exception as e:  # noqa: BLE001
            _log("   ↳ 上下文构建失败（按单条处理）: %s" % e)

        try:
            with Responder._INFLIGHT:
                result = self.run_agent_plan(
                    goal=goal,
                    provider_id=self.provider_id,
                    progress=lambda s: _log("   · %s" % str(s)[:120]),
                    max_turns=self.max_turns,
                )
        except Exception as e:  # noqa: BLE001
            try:
                self.svc.reply_msg(msg_id, "⚠️ 处理异常：%s" % e)
            except Exception:
                pass
            _log("❌ 处理异常: %s" % e)
            return

        if result.get("ok"):
            # 2026-09-23 用户口径：剥掉「### 分析结论」等 Markdown 标题装饰
            reply = _strip_md_headers((result.get("conclusion") or "").strip())
            if not reply:
                reply = "（已执行完毕，无文本结论，详见日志 Tab）"
        else:
            reply = "⚠️ 未能完成：" + str(result.get("error", "未知错误"))

        try:
            self.svc.reply_msg(msg_id, reply, detail=_detail_of(result))
            _log("💬 已回复 [%s]：%s" % (msg_id[:12], reply[:120].replace("\n", " ")))
        except Exception as e:  # noqa: BLE001
            _log("❌ 回复失败: %s" % e)

    # ── 长任务：回溯拟合 ──
    def _selffit_summary(self, out: str) -> str:
        """从 _self_fit_pipeline 日志抠各阶段胜率/累计，拼摘要。"""
        import re as _re
        rows = []
        period = ""
        for ln in (out or "").splitlines():
            hm = _re.search(r"\[(SHORT|short)\]", ln)
            if hm:
                period = {"short": "短线"}.get(hm.group(1))
            m = _re.search(
                r"(震荡|牛市|熊市)\s+--\s*订单=\s*(\d+)\s*模拟=\s*(\d+)\s*"
                r"胜率=\s*([\d.]+)%\s*平均=\s*([+-]?[\d.]+)%\s*累计=\s*([+-]?[\d.]+)%", ln)
            if m:
                phase, _od, _sim, wr, avg, cum = m.groups()
                rows.append("%s·%s 胜率%s%% 均%s%% 累计%s%%" % (period, phase, wr, avg, cum))
        if rows:
            return "\n".join(rows)
        tail = [l for l in (out or "").splitlines() if l.strip()][-12:]
        return ("（详情见 PC 日志）\n" + "\n".join(tail)) if tail else "（无输出）"

    def _handle_selffit(self, msg_id: str, content: str) -> None:
        """回溯拟合（长任务）：跑 _self_fit_pipeline.py --write，结果写回 XML 并推 APK。"""
        import re as _re
        import subprocess
        months = None
        mm = _re.search(r"(\d+)\s*个?月", content)
        if mm:
            months = int(mm.group(1))
        bars = 125 if months is None else max(40, int(months * 21))
        iters = int(os.environ.get("SELFFIT_ITERS_APK", "20"))
        here = os.path.dirname(os.path.abspath(__file__))
        aq = os.path.join(os.path.dirname(here), "AutoQuant")
        save = os.path.join(here, "data", "_selffit_apk.json")
        try:
            self.svc.reply_msg(msg_id,
                "🟡 回溯拟合已启动：窗口≈%s、迭代 %d 轮。处理中（预计数分钟~数十分钟），"
                "结果会回到这条对话并更新「股票」Tab。" %
                (("%d 个月" % months) if months else "默认", iters))
        except Exception:  # noqa: BLE001
            pass
        try:
            proc = subprocess.run(
                [sys.executable, "-X", "utf8", "_self_fit_pipeline.py",
                 "--write", "--recent-bars", str(bars), "--save", save, "--iters", str(iters)],
                cwd=aq, capture_output=True, text=True, timeout=3600,
                encoding="utf-8", errors="replace")
            out = ((proc.stdout or "") + (proc.stderr or "")).strip()
            summary = self._selffit_summary(out)
            ok = proc.returncode == 0 and ("已写" in out or "最优" in out)
            head = ("✅ 回溯拟合完成（窗口≈%d 交易日），参数已写回 XML：\n" % bars) if ok \
                   else ("⚠️ 拟合脚本返回码 %s，请核对 PC 日志：\n" % proc.returncode)
            final = head + summary
            self.svc.reply_msg(msg_id, final)
            # 顺带推「股票」Tab
            try:
                import push_channel as PC
                try:
                    from _daily_intel import load_notify_cfg
                    cfg = load_notify_cfg()
                except Exception:  # noqa: BLE001
                    cfg = {}
                PC.relay_push("【回溯拟合】选股参数已更新", summary, cfg,
                              kind="candidates",
                              payload={"type": "selffit", "window_bars": bars, "iters": iters},
                              force=True)   # 用户主动请求 → 不受静默限制
                _log("   ↳ selffit 结果已 relay 推送 APK")
            except Exception as e:  # noqa: BLE001
                _log("   ↳ selffit relay 推送失败: %s" % e)
            _log("   ↳ 回溯拟合完毕 rc=%s" % proc.returncode)
        except subprocess.TimeoutExpired:
            self.svc.reply_msg(msg_id, "⚠️ 回溯拟合超时（>60 分钟），已放弃。")
        except Exception as e:  # noqa: BLE001
            try:
                self.svc.reply_msg(msg_id, "⚠️ 回溯拟合异常：%r" % e)
            except Exception:  # noqa: BLE001
                pass
            _log("   ↳ 回溯拟合异常: %r" % e)

    # ── 线程安全包装（2026-09-27 修复）──
    def _handle_safe(self, m: dict) -> None:
        """在工作线程内执行 handle()，捕获一切异常并记日志/回执。

        2026-09-27 修复：run() 一直以 threading.Thread(target=self._handle_safe) 起线程，
        但本方法**从未定义** —— 每条消息都抛 AttributeError，常驻应答被打挂，
        APK/远程消息（如「你在干嘛」）无人应答且无任何提示。这里补上：
        异常不再沉默，同时给对端回一条错误提示。
        """
        msg_id = (m.get("id") or "")
        try:
            self.handle(m)
        except Exception as e:  # noqa: BLE001
            _log("❌ 处理消息 %s 异常: %r" % (msg_id[:12], e))
            try:
                self.svc.reply_msg(msg_id, "⚠️ PC 处理该消息时出错：%r" % e)
            except Exception:  # noqa: BLE001
                _log("   ↳ 且回执也失败（消息桥不可用？）")

    # ── 主循环 ──
    def run(self, poll: float, once: bool = False, hb: float = 600.0) -> None:
        _log("应答器已启动 · 轮询 %.1fs · max_turns=%d · ack=%s"
             % (poll, self.max_turns, self.ack))
        # 2026-09-22：原先只在"有消息可处理"时才写日志，导致长时间无消息时
        # `_daemon_ctl.py status` 按日志心跳判定为 stale（假死误报）——
        # 实测进程其实活着（PID/CPU 正常）。故补一个**周期心跳**，让健康探测准。
        last_hb = time.time()
        idle_rounds = 0
        while True:
            try:
                inbox = self.svc.get_inbox(state="pending", limit=50)
                msgs = inbox.get("messages") or []
            except Exception as e:  # noqa: BLE001
                _log("读取消息桥失败: %s" % e)
                msgs = []
            if msgs:
                idle_rounds = 0
            else:
                idle_rounds += 1
            for m in msgs:
                # ★ 2026-09-23：先标记 done 再异步处理 —— 单条 agent 卡死不再阻塞
                # 轮询线程。reply_msg 只按 id 查找、不检查状态（data_service.py），
                # 先 done 不影响回复写回。
                try:
                    self.svc.done_msg(m.get("id") or "")
                except Exception:  # noqa: BLE001
                    pass
                threading.Thread(target=self._handle_safe, args=(m,),
                                 daemon=True).start()
            if once:
                _log("--once：处理完毕，退出")
                return
            now = time.time()
            if now - last_hb >= hb:
                _log("[心跳] 运行中 · 轮询 %.1fs · 连续空转 %d 次 · 待处理已清空"
                     % (poll, idle_rounds))
                last_hb = now
            time.sleep(poll)


class LongTaskQueue:
    """后台长任务队列：单 worker 串行执行，结果经 responder 回写 outbox。

    APK 端把"收到，正在执行…"当占位气泡，结果到达时原地替换 —— 所以这里只需
    保证：① 立即 ACK 占位（handle() 已发）② 后台跑、不阻塞快命令 ③ 终态回写 outbox。
    """

    def __init__(self, responder):
        self.r = responder
        self._q = queue.Queue()
        self._worker = threading.Thread(target=self._loop, daemon=True)
        self._worker.start()

    def submit(self, msg_id, content, kind):
        # ACK 已由 handle() 统一发出（"收到，正在执行…"），此处只入队
        self._q.put((msg_id, content, kind))

    def _loop(self):
        while True:
            msg_id, content, kind = self._q.get()
            try:
                if self.r.ack:
                    try:
                        self.r.svc.reply_msg(msg_id, "执行%s任务（真正执行）" % self.r._ack_label(content, "long", kind))
                    except Exception:  # noqa: BLE001
                        pass
                _log("▶ 长任务开始: %s / %s" % (kind, (content or "")[:30]))
                if kind == "selffit":
                    self.r._handle_selffit(msg_id, content)
                else:
                    self.r.svc.reply_msg(msg_id, "⚠️ 未知长任务类型：%s" % kind)
            except Exception as e:  # noqa: BLE001
                try:
                    self.r.svc.reply_msg(msg_id, "⚠️ 长任务执行异常：%r" % e)
                except Exception:  # noqa: BLE001
                    pass
                _log("   ↳ 长任务异常: %r" % e)
            finally:
                self._q.task_done()


def main() -> int:
    ap = argparse.ArgumentParser(description="APK ↔ PC 消息常驻应答器（无 GUI）")
    ap.add_argument("--daemon", action="store_true", help="常驻循环（由 _daemon_ctl 调用）")
    ap.add_argument("--once", action="store_true", help="处理完当前积压即退出")
    ap.add_argument("--poll", type=float, default=1.5, help="轮询间隔秒（默认 1.5）")
    ap.add_argument("--max-turns", type=int, default=10, help="Agent 最大轮数（默认 10）")
    ap.add_argument("--provider", default=os.environ.get("RESPONDER_PROVIDER"),
                    help="指定 AI Provider id（默认自动；可用环境变量 RESPONDER_PROVIDER 覆盖，"
                         "如 RESPONDER_PROVIDER=codebuddy 切到 CodeBuddy 大脑）")
    ap.add_argument("--no-ack", action="store_true", help="关闭秒级 ACK")
    a = ap.parse_args()

    if not a.daemon and not a.once:
        ap.error("需指定 --daemon 或 --once")

    if not _acquire_lock():
        return 0
    atexit.register(_release_lock)

    try:
        Responder(provider_id=a.provider, max_turns=a.max_turns,
                  ack=not a.no_ack).run(a.poll, once=a.once)
    except KeyboardInterrupt:
        _log("🛑 已停止")
    return 0


if __name__ == "__main__":
    # ★ 2026-09-23：接入代码守卫（与 publish 一致）。记录本进程加载的模块与 mtime，
    # 供 _daemon_ctl status 检测「代码陈旧」—— 之前只有 publish 接了 _codeguard，
    # 其余守护改了代码/配置却不会提示重启（用户痛点：改了配置但没重启）。
    try:
        import _codeguard
        _codeguard.snapshot("msg_responder")
    except Exception:  # noqa: BLE001
        pass
    sys.exit(main())
