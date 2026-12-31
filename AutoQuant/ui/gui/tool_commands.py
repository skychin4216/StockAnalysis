# -*- coding: utf-8 -*-
"""通用命令表（2026-12-16）：数据驱动的命令清单，供 exe「🧰 工具 → 命令表」页渲染执行。

设计要点（回应「StockAnalysis 应该在主 UI 之内、主 UI 包含很多 exe」的顾虑）：
  · **组件宿主无关**：本模块只定义「命令表长什么样 + 占位符怎么替换」，不含任何
    StockAnalysis 业务逻辑。别的 exe / 别的项目可以自带一份同格式的 JSON 命令表，
    通过环境变量 `AQ_TOOL_COMMANDS`（分号分隔）挂进来，同一个页面合并展示。
  · **命令表外置可编辑**：加载顺序 = 内置（本文件）→ 仓库 `data/tool_commands.json`
    → 环境变量指向的外部表。外部表里可以写任意绝对路径的脚本/exe（如 D:\\QMT、
    AlphaQuantSystem），于是「代码都在 StockAnalysis 下」的别扭自然消失。
  · **不重写算法**：所有命令都是调用 smalltools 现有脚本 / gradle / adb / git，
    exe 只做编排 + 展示（与 py_runner 纪律一致）。

命令条目 schema：
    {
      "group":   "APK",              # 分组名（表格第一列）
      "name":    "编译 APK",          # 显示名
      "desc":    "gradlew assembleDebug",  # 说明（表格第二列）
      "argv":    ["cmd.exe", "/c", "gradlew.bat", ":app:assembleDebug", "--no-daemon"],
      "cwd":     "{repo}",            # 工作目录（占位符可写），空=继承 exe 目录
      "shell":   False,              # True → 走 cmd.exe /c（.bat 用）
      "danger":  False,              # True → 运行按钮标红 + 二次确认
    }
占位符（执行前替换）：
    {python} 当前解释器（exe 模式自动找系统 python）· {repo} 仓库根
    {smalltools} smalltools 目录 · {data} data 目录 · {exe} exe 所在目录
"""
import json
import os

# ── 内置命令表（StockAnalysis 自带工具）────────────────────────────────
BUILTIN_COMMANDS = [
    # APK：编译 / 只安装 / 编译安装 / 设备
    {"group": "APK", "name": "编译 APK",
     "desc": "gradlew :app:assembleDebug（cwd=仓库根）",
     "argv": ["cmd.exe", "/c", "gradlew.bat", ":app:assembleDebug", "--no-daemon"],
     "cwd": "{repo}", "shell": True},
    # 2026-12-20：CodeBuddy 已编译好 APK 时，直接点这条安装，不再耗时重编译
    # 2026-12-30：APK 编译/安装属常规操作，不再弹「高风险命令」二次确认框
    {"group": "APK", "name": "安装 APK",
     "desc": "只装已编译的 app-debug.apk（不重新编译）",
     "argv": ["{python}", "{smalltools}/build_install_apk.py", "--install-only"],
     "cwd": "{repo}"},
    # 2026-12-17：编译+安装一条龙（原来单独的「安装 APK 到手机」只装不编译）
    {"group": "APK", "name": "编译安装 APK",
     "desc": "assembleDebug + adb install -r 一条龙",
     "argv": ["{python}", "{smalltools}/build_install_apk.py"],
     "cwd": "{repo}"},
    {"group": "APK", "name": "查设备",
     "desc": "adb devices（在线设备与授权状态）",
     "argv": ["{adb}", "devices"], "cwd": "{repo}"},
    {"group": "APK", "name": "抓取 APK 日志",
     "desc": "logcat 过滤 StockAnalysis 崩溃栈",
     "argv": ["{adb}", "logcat", "-d", "-t", "300",
              "AndroidRuntime:E", "com.chin.stockanalysis:V", "*:S"],
     "cwd": "{repo}"},

    # 守护：统一走 smalltools/daemon/daemon_ctl.py
    {"group": "守护", "name": "守护状态",
     "desc": "daemon_ctl status（存活/心跳/日志新鲜度）",
     "argv": ["{python}", "{smalltools}/daemon/daemon_ctl.py", "status"],
     "cwd": "{repo}"},
    {"group": "守护", "name": "守护健康体检",
     "desc": "daemon_ctl health（探针自检 + 失败退避表 + 最近运维留痕）",
     "argv": ["{python}", "{smalltools}/daemon/daemon_ctl.py", "health"],
     "cwd": "{repo}"},
    {"group": "守护", "name": "拉起全部守护",
     "desc": "daemon_ctl start all（休市日请带 --force）",
     "argv": ["{python}", "{smalltools}/daemon/daemon_ctl.py", "start", "all"],
     "cwd": "{repo}"},
    {"group": "守护", "name": "重启全部守护",
     "desc": "daemon_ctl restart all（改代码后加载新逻辑）",
     "argv": ["{python}", "{smalltools}/daemon/daemon_ctl.py", "restart", "all"],
     "cwd": "{repo}", "danger": True},
    {"group": "守护", "name": "重启单个守护",
     "desc": "daemon_ctl restart <守护名>；参数填 bridge / publish / holdings_flow 等（如 bridge）",
     "argv": ["{python}", "{smalltools}/daemon/daemon_ctl.py", "restart", "{args}"],
     "cwd": "{repo}"},
    {"group": "守护", "name": "publish 守护日志",
     "desc": "daemon_ctl logs publish 80",
     "argv": ["{python}", "{smalltools}/daemon/daemon_ctl.py", "logs", "publish", "80"],
     "cwd": "{repo}"},

    # 数据：体检与补数
    {"group": "数据", "name": "QMT 日线新鲜度体检",
     "desc": "qmt_dat_import --check（看 DAT 落后到哪天）",
     "argv": ["{python}", "{smalltools}/qmt/qmt_dat_import.py", "--check"],
     "cwd": "{repo}"},
    {"group": "数据", "name": "QMT K线融合检查",
     "desc": "qmt_kline_merge --check（QMT 下载是否比上次融合新）",
     "argv": ["{python}", "{smalltools}/qmt/qmt_kline_merge.py", "--check"],
     "cwd": "{repo}"},
    {"group": "数据", "name": "全市场 ETF 池更新（每日一次）",
     "desc": "etf_universe.py —— 刷新 1767 只全市场 ETF 名单并同步 APK，供雷达 ETF 搜索",
     "argv": ["{python}", "{smalltools}/market/etf_universe.py"],
     "cwd": "{repo}"},
    {"group": "数据", "name": "QMT K线融合到主库",
     "desc": "qmt_kline_merge.py —— QMT 覆盖末20日+补历史，刷新 data/kline_shards 并预建 QMT 硬切分片",
     "argv": ["{python}", "{smalltools}/qmt/qmt_kline_merge.py"],
     "cwd": "{repo}"},
    {"group": "数据", "name": "推送做T/解套/波段结论到通知页",
     "desc": "push_t_workbench.py —— 按持仓模式推逐只定性建议到 notify_history.jsonl（通知页分类查看）",
     "argv": ["{python}", "{smalltools}/push/push_t_workbench.py"],
     "cwd": "{repo}"},
    # 2026-12-27：用户找不到 QMT 客户端「数据管理 → 历史数据下载」。
    # 该菜单在 QMT 客户端内（极简版旧区间 1m 只能手工补），exe 侧提供直达数据目录入口；
    # 命令中心搜「历史数据下载」也能命中并跳转到 自动交易→QMT数据 页。
    {"group": "数据", "name": "打开 QMT 数据目录（历史数据下载）",
     "desc": "打开 D:\\QMT\\datadir；旧区间1m/日线缺口需在 QMT 客户端「数据管理 → 历史数据下载」手工补",
     "argv": ["cmd.exe", "/c", "start", "", "D:\\QMT\\datadir"],
     "cwd": "{repo}"},
    {"group": "自测", "name": "exe 页面切换自测（全页/内存/异常）",
     "desc": "exe_page_switch_probe.py —— 逐页切一级 Tab，记录耗时/内存Δ/「加载中/失败」异常；无交互桌面自动走进程内调试通道",
     "argv": ["{python}", "{smalltools}/tools/exe_page_switch_probe.py"],
     "cwd": "{repo}"},
    {"group": "自测", "name": "exe 下单撤单多场景模拟",
     "desc": "exe_cancel_sim.py —— 沙箱验证 exe 真实下单/撤单/改单、request_id 同号与人工撤单抑制（零生产写入）",
     "argv": ["{python}", "{smalltools}/qmt/exe_cancel_sim.py"],
     "cwd": "{repo}"},
    {"group": "数据", "name": "交易挂单全生命周期模拟",
     "desc": "order_lifecycle_sim.py —— 下单/撤单/未成交斜率涨跌/超时/冷却/日志全场景离线验证（不碰真实QMT队列）",
     "argv": ["{python}", "{smalltools}/qmt/order_lifecycle_sim.py"],
     "cwd": "{repo}"},
    {"group": "数据", "name": "K 线复权体检",
     "desc": "kline_rebuild --audit（价格事实源健康度）",
     "argv": ["{python}", "{smalltools}/kline/kline_rebuild.py", "--audit"],
     "cwd": "{repo}"},
    {"group": "数据", "name": "增量更新行情缓存",
     "desc": "update_cache_inc.py（守护平时也在跑，盘中慎用）",
     "argv": ["{python}", "{smalltools}/ingest/update_cache_inc.py"],
     "cwd": "{repo}"},
    {"group": "数据", "name": "K 线覆盖统计",
     "desc": "看全池日线覆盖与缺口票",
     "argv": ["{python}", "{smalltools}/kline/kline_store.py", "--coverage"],
     "cwd": "{repo}"},

    # Git
    # ⚠ 2026-12-16 实测：IDE 安全沙箱内，exe 派生的 **git 子进程会被拦**
    #   （git status → rc=5 ERROR_ACCESS_DENIED；git log → 输出串到别的仓）。
    #   adb / python / smalltools 脚本不受影响（实测 rc=0 且输出正确）。
    #   ⇒ git 类命令保留但注明限制，并提供「打开仓库终端」作为可靠替代。
    {"group": "Git", "name": "git status",
     "desc": "工作区改动（沙箱内可能 rc=5，失败请用「打开仓库终端」）",
     "argv": ["git", "status", "--short"], "cwd": "{repo}"},
    {"group": "Git", "name": "git log",
     "desc": "最近 20 条提交（沙箱内可能串仓，建议用终端）",
     "argv": ["git", "log", "--oneline", "-20"], "cwd": "{repo}"},
    {"group": "Git", "name": "git diff --stat",
     "desc": "当前未提交改动的文件统计（沙箱内可能 rc=5）",
     "argv": ["git", "diff", "--stat"], "cwd": "{repo}"},
    {"group": "Git", "name": "打开仓库终端",
     "desc": "新开 cmd 窗口停在仓库根（沙箱内跑 git 的可靠替代）",
     "argv": ["cmd.exe", "/c", "start", "", "cmd", "/k", "cd {repo}"], "cwd": "{repo}"},
    {"group": "Git", "name": "推送到 alpha dev",
     "desc": "git push alpha dev（AlphaQuantSystem 仓库；沙箱内建议在终端执行）",
     "argv": ["git", "push", "alpha", "dev"], "cwd": "{repo}", "danger": True},
    {"group": "Git", "name": "推送到 StockAnalysis (origin dev)",
     "desc": "git push origin dev（StockAnalysis 仓库；当前分支 dev，沙箱拦截时请在终端执行）",
     "argv": ["git", "push", "origin", "dev"], "cwd": "{repo}", "danger": True},

    # 网络（2026-12-21）：push 流程/代理客户端（XSUS 等）可能打开系统代理导致「连上 Wi-Fi 但上不了网」
    {"group": "网络", "name": "网络体检（代理/VPN/连通性）",
     "desc": "查系统代理 ProxyEnable/环境变量/WinHTTP/代理进程+端口/DNS/直连测试（只读）",
     "argv": ["{python}", "{smalltools}/tools/net_proxy_doctor.py", "--check"],
     "cwd": "{repo}"},
    {"group": "网络", "name": "网络修复（关系统代理+清DNS）",
     "desc": "关闭 WinINET 系统代理/清 AutoConfig/重置 WinHTTP 代理/flushdns（不杀进程）",
     "argv": ["{python}", "{smalltools}/tools/net_proxy_doctor.py", "--fix"],
     "cwd": "{repo}", "danger": True},

    # 构建（2026-12-17：删除「APK 编译（Kotlin）」—— 与「编译 APK」重复）
    {"group": "构建", "name": "打包 exe（并存新版，不关当前 exe）",
     "desc": "python AutoQuant/build.py --mode 1 --no-pause —— 当前 exe 在跑时自动顺延 AutoQuant-GUI1.exe..GUI9.exe 并存，不打断现有窗口",
     "argv": ["{python}", "{repo}/AutoQuant/build.py", "--mode", "1",
              "--no-pause"],
     "cwd": "{repo}", "danger": True},
    {"group": "构建", "name": "打包 exe（覆盖默认名，--kill）",
     "desc": "python AutoQuant/build.py --mode 1 --no-pause --kill —— 自动关闭 AutoQuant-GUI.exe 后覆盖原目录",
     "argv": ["{python}", "{repo}/AutoQuant/build.py", "--mode", "1",
              "--no-pause", "--kill"],
     "cwd": "{repo}", "danger": True},

    # 做T / 分时 / 冒烟复现命令（2026-12-27）
    {"group": "做T复现", "name": "588170 动态切换回测",
     "desc": "t_588170_dynamic_switch.py —— T-1+缺口每日一档动态切换，输出胜率/净利/PF/回撤到 stats_archive",
     "argv": ["{python}", "{smalltools}/bt/t_588170_dynamic_switch.py"],
     "cwd": "{repo}"},
    {"group": "做T复现", "name": "588170 策略优化回测",
     "desc": "t_588170_strategy_opt.py —— T-1指数/MA×缺口×强次日买回×正T对照（243日1m）",
     "argv": ["{python}", "{smalltools}/bt/t_588170_strategy_opt.py"],
     "cwd": "{repo}"},
    {"group": "做T复现", "name": "588170 做T预检",
     "desc": "t_preflight.py --code 588170 —— 当前缺口/T-1指数/MA5·10 → REVERSE_T/FORWARD_T/NO_T",
     "argv": ["{python}", "{smalltools}/t/t_preflight.py", "--code", "588170"],
     "cwd": "{repo}"},
    {"group": "做T复现", "name": "红利ETF+高息股 1m 分时下载",
     "desc": "dividend_minute_fetch.py —— 12红利ETF+94高息股分时落 data/minute_history/dividend_t/，供做T模拟",
     "argv": ["{python}", "{smalltools}/dividend/dividend_minute_fetch.py"],
     "cwd": "{repo}"},
    {"group": "做T复现", "name": "QMT 分钟补数状态",
     "desc": "qmt_minute_backfill.py --status —— 全池1m滚动补数进度与当日落盘数",
     "argv": ["{python}", "{smalltools}/qmt/qmt_minute_backfill.py", "--status"],
     "cwd": "{repo}"},
    {"group": "做T复现", "name": "备选池分时图下载（可输入个股/描述）",
     "desc": "参数留空=备选池；可输入 588170,002475 或「安装今天雷达top10的分时数据」「安装今天竞价龙头的分时数据」",
     "argv": ["{python}", "{smalltools}/qmt/qmt_minute_backfill.py", "--text", "{args}"],
     "cwd": "{repo}"},
    {"group": "做T复现", "name": "备选池分时覆盖",
     "desc": "qmt_minute_backfill.py --pool-status —— 备选池1m覆盖率与缺失票",
     "argv": ["{python}", "{smalltools}/qmt/qmt_minute_backfill.py", "--pool-status"],
     "cwd": "{repo}"},
    {"group": "做T复现", "name": "QMT 全景状态",
     "desc": "qmt_status.py —— QMT版本/心跳/K线导出/桥接文件新鲜度",
     "argv": ["{python}", "{smalltools}/qmt/qmt_status.py"],
     "cwd": "{repo}"},
    {"group": "做T复现", "name": "exe 全UI离屏冒烟",
     "desc": "exe_smoke_full.py —— 15组页面/按钮检查 + 模态弹窗自动确认，输出 output/exe_smoke_report.json",
     "argv": ["{python}", "{smalltools}/tools/exe_smoke_full.py"],
     "cwd": "{repo}"},
    {"group": "做T复现", "name": "exe 实机UIA全控件冒烟",
     "desc": "exe_ui_smoke_sweep.py —— 自动启动exe+UIA点遍页签/安全按钮+同PID弹窗自动点OK",
     "argv": ["{python}", "{smalltools}/tools/exe_ui_smoke_sweep.py"],
     "cwd": "{repo}"},
    {"group": "做T复现", "name": "588170 时段桶粒度与14:45 A/B",
     "desc": "t_588170_bucket_granularity.py —— 3/5/15/30min桶画像+5min启动网格+14:40→14:45对照",
     "argv": ["{python}", "{smalltools}/bt/t_588170_bucket_granularity.py"],
     "cwd": "{repo}"},
    {"group": "做T复现", "name": "做T时段参数（统计结论）",
     "desc": "t/t_common.py —— 显示 14:45 截止/统计自动分桶与最佳启动窗口（可在做T参数弹窗覆盖）",
     "argv": ["{python}", "{smalltools}/t/t_common.py"],
     "cwd": "{repo}"},
    {"group": "做T复现", "name": "588170 全面分析报告",
     "desc": "stock_deep_analysis.py --code 588170 —— M1~M7 七节报告，默认写回做T参数（M4 走 CodeBuddy/LLM）",
     "argv": ["{python}", "{smalltools}/analysis/stock_deep_analysis.py", "--code", "588170", "--print"],
     "cwd": "{repo}"},
    {"group": "做T复现", "name": "588170 做T时机(5/10min桶)",
     "desc": "t/t_timing.py --code 588170 —— 读1m分时按5/10min量能桶输出 DO_T/WATCH/WAIT",
     "argv": ["{python}", "{smalltools}/t/t_timing.py", "--code", "588170"],
     "cwd": "{repo}"},
    {"group": "做T复现", "name": "588170 三情景预测",
     "desc": "t/t_scenario.py 588170 —— 低开/平开/高开三档区间与概率（9:25竞价/9:30开盘可修正）",
     "argv": ["{python}", "{smalltools}/t/t_scenario.py", "588170"],
     "cwd": "{repo}"},
    {"group": "做T复现", "name": "做T参数·收盘系统自算",
     "desc": "t/t_auto_params.py 588170 --force —— 按最新已收日线重算做T参数（UI 可切换系统自算/用户设置）",
     "argv": ["{python}", "{smalltools}/t/t_auto_params.py", "588170", "--force"],
     "cwd": "{repo}"},
    {"group": "做T复现", "name": "做T信号推送APK(示例)",
     "desc": "t/t_signal_push.py --test —— 信号照发，经中继箱 signal 通道推 APK（价格条件只在下单前拦截）",
     "argv": ["{python}", "{smalltools}/t/t_signal_push.py", "--test"],
     "cwd": "{repo}"},
]


def _adb_path() -> str:
    """adb 可执行：PATH → ANDROID_HOME/SDK platform-tools。"""
    import shutil
    p = shutil.which("adb")
    if p:
        return p
    for base in (os.environ.get("ANDROID_HOME"), os.environ.get("ANDROID_SDK_ROOT"),
                 os.path.join(os.environ.get("LOCALAPPDATA", ""), "Android", "Sdk")):
        if base:
            cand = os.path.join(base, "platform-tools", "adb.exe")
            if os.path.isfile(cand):
                return cand
    return "adb"


def placeholders(args: str = "") -> dict:
    """占位符 → 实际路径。exe 模式下 python_exe 会去找系统 python。

    `{args}` = 命令表「参数」框输入；留空默认「备选池」（按需下载命令空输入即补备选池）。
    """
    ph = {"{exe}": os.path.dirname(os.path.abspath(__file__)),
          "{args}": (args or "").strip() or "备选池"}
    try:
        from ui.gui import py_runner as _pr
        ph["{python}"] = _pr.python_exe() or "python"
        ph["{repo}"] = _pr.repo_root() or ""
        ph["{smalltools}"] = _pr.smalltools_dir() or ""
        ph["{data}"] = _pr.data_dir() or ""
    except Exception:                                        # noqa: BLE001
        import sys
        ph.setdefault("{python}", sys.executable)
    ph["{adb}"] = _adb_path()
    return ph


def expand(text: str, ph: dict) -> str:
    if not isinstance(text, str):
        return text
    for k, v in ph.items():
        if k in text:
            text = text.replace(k, v or "")
    return text


def command_sources() -> list:
    """返回 [(来源标签, 文件路径)]：内置不算文件，外部表按加载顺序列出。"""
    out = []
    root = ""
    try:
        from ui.gui import py_runner as _pr
        root = _pr.repo_root() or ""
    except Exception:                                        # noqa: BLE001
        pass
    if root:
        p = os.path.join(root, "data", "tool_commands.json")
        if os.path.isfile(p):
            out.append(("仓库 data/tool_commands.json", p))
    for raw in (os.environ.get("AQ_TOOL_COMMANDS") or "").split(";"):
        p = raw.strip()
        if p and os.path.isfile(p):
            out.append(("外部：" + p, p))
    return out


def load_commands() -> tuple:
    """加载全部命令。返回 (commands, sources) —— sources 为已加载来源描述。"""
    cmds = [dict(c) for c in BUILTIN_COMMANDS]
    srcs = ["内置命令表（%d 条）" % len(cmds)]
    for label, path in command_sources():
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            items = data.get("commands") if isinstance(data, dict) else data
            if not isinstance(items, list):
                continue
            n = 0
            for it in items:
                if not isinstance(it, dict) or not it.get("argv"):
                    continue
                row = dict(it)
                row.setdefault("group", "自定义")
                row.setdefault("name", row["argv"][-1])
                row.setdefault("desc", "")
                cmds.append(row)
                n += 1
            srcs.append("%s（%d 条）" % (label, n))
        except Exception as e:                               # noqa: BLE001
            srcs.append("%s ⚠ 读取失败：%s" % (label, e))
    return cmds, srcs


def build_argv(cmd: dict, ph: dict) -> list:
    """把命令条目展开成可执行 argv（shell=True 时交给 cmd.exe /c 拼成一行）。"""
    argv = [expand(str(a), ph) for a in (cmd.get("argv") or [])]
    if cmd.get("shell"):
        line = " ".join(_quote(a) for a in argv)
        return ["cmd.exe", "/c", line]
    return argv


def _quote(s: str) -> str:
    if not s or any(c in s for c in ' \t"'):
        return '"%s"' % s.replace('"', '\\"')
    return s
