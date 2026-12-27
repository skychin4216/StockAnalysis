# -*- coding: utf-8 -*-
"""四个后台守护的统一控制层（2026-09-19 用户需求）。

## 为什么需要

原先只有 `daemon_start/stop/status.ps1`（PowerShell）能管守护 → exe（PyQt）与
codebuddy 想控制/监控就得各自 shell out 到 PS，容易出现三套实现漂移。
本模块把「启动/停止/状态/日志/发指令」收敛成**唯一实现**，三方共用：

    exe（AutoQuant 守护 Tab） ─┐
    codebuddy（stock-daemon skill）─┼→  python smalltools/daemon/daemon_ctl.py <cmd>
    命令行手工排查              ─┘

## 守护清单（python 控制层权威；daemon_start.ps1 为兼容封装）

    data_api        -m ui.data_service          本机远程控制 API（:8888，relay 调用）
    relay           -m ui.relay_worker          APK↔PC 命令中继（COS 轮询，对话/guard/status）
    publish         publish_candidates.py --daemon     盘段推送（选股/情报/复盘）
    scan            market_scan.py --daemon            盘中情报扫描（快讯/研报）
    holdings_flow   daemon/holdings_flow_daemon.py --daemon   持仓/板块资金流监控
    bridge          daemon/bridge_daemon.py            手机桥（与 scan 强依赖）
    responder       msg_responder.py --daemon          APK消息常驻应答（秒级ACK+AI分析）

## 用法

    python smalltools/daemon/daemon_ctl.py status              # 表格：名称/pid/状态/心跳/日志尾部
    python smalltools/daemon/daemon_ctl.py status --json       # 机器可读（exe、codebuddy 用）
    python smalltools/daemon/daemon_ctl.py start [name|all]    # 启动（默认 all）
    python smalltools/daemon/daemon_ctl.py stop [name|all]
    python smalltools/daemon/daemon_ctl.py restart [name|all]
    python smalltools/daemon/daemon_ctl.py logs <name> [n]     # 日志尾部 n 行（默认 30）
    python smalltools/daemon/daemon_ctl.py send <name> <text>  # 写指令到 data/inbox/（守护轮询消费）

## 状态字段

    running   进程存活（pid 文件 + 存活探测）
    stale     进程在但**心跳超时**（日志 stale_min 分钟未更新）→ 疑假死，建议 restart
    stopped   无 pid 文件或进程已退出
"""
import argparse
import datetime as dt
import json
import os
import signal
import subprocess
import sys
import time

# 2026-12-03：pid / meta / log / lock / deps 等运行态文件统一落 smalltools/daemon/run/，
# 不再污染 smalltools 根；HERE 仍指 smalltools 根（脚本按此拼接）。
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT
DATA = os.path.join(ROOT, "data")
RECORDS = os.path.join(HERE, "records")
RUN = os.path.join(_HERE, "run")            # 运行态文件（pid/meta/log/lock）
os.makedirs(RUN, exist_ok=True)
STATE = os.path.join(RECORDS, "_daemons.json")
STALE_MIN = 20          # 心跳超时（分钟）
TAIL_LINES = 30

# 2026-12-16：GUI（exe）内每 5s 轮询守护状态 → 每次都 spawn 一次 tasklist，
# Windows 会给它开一个控制台窗口 → 用户看到「黑色 cmd 框一闪即逝」反复刷屏。
# 对策：① 存活探测优先走 psutil（纯 API，不 spawn 任何进程，根本不弹窗）；
#       ② tasklist 仅作无 psutil 时的兜底，且必须带 CREATE_NO_WINDOW 隐藏窗口。
_NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if os.name == "nt" else 0


def _psutil_alive(pid):
    """psutil 探测 pid 存活（不 spawn 子进程 → 不会弹控制台窗口）。

    返回 True/False；psutil 不可用或探测异常时返回 None（交给兜底逻辑）。
    """
    try:
        import psutil
    except Exception:  # noqa: BLE001
        return None
    try:
        return bool(psutil.pid_exists(pid))
    except Exception:  # noqa: BLE001
        return None

DAEMONS = [
    # module 型守护的日志由 AutoQuant 自己的 logging 写入 AutoQuant/logs/autoquant.log，
    # 不写 smalltools/_daemon_<tag>.log → 必须显式指定 log，否则心跳恒陈旧（stale 误报）。
    # 2026-11-18 审查修 P0：data_api/relay 由 bridge 守护(bridge_daemon.py)作为子进程统一管理，
    # 曾在此单列导致 restart all 双起两份（抢 8888 端口 + 双 COS 轮询 + taskkill 误杀 bridge 进程树）。
    # 如需单独看它们的状态，看 bridge 日志/子进程，不再作为独立守护项。
    # 2026-11-18 审查修 P0：按依赖拓扑排序——bridge(含 data_api/relay 子进程)必须先起，
    # scan 依赖 bridge；publish 依赖 scan 产出的情报。旧顺序 publish→scan→bridge 是反的。
    {"name": "bridge", "script": "daemon/bridge_daemon.py", "args": [],
     "desc": "手机桥（含data_api/relay子进程，与 scan 强依赖）"},
    {"name": "scan", "script": "market/market_scan.py", "args": ["--daemon"],
     "desc": "盘中情报扫描（快讯/研报/亚太）", "stale_min": 90},
    # 2026-11-07 与 APK AutoPickRhythm.DEFAULT_INTERVAL_MS=10min 及 daemon 时刻表对齐：
    # 2026-11-26：间隔可由环境变量 PUBLISH_INTERVAL 覆盖（默认600=10分钟，与APK对齐；
    #   设60=1分钟，用于 QMT 实时数据接入后的高频扫描）。
    {"name": "publish", "script": "publish_candidates.py",
     "args": ["--daemon", "--interval", os.environ.get("PUBLISH_INTERVAL", "600")],
     "desc": "盘段推送（选股/情报/复盘，默认10分钟，PUBLISH_INTERVAL可改1分钟）"},
    {"name": "holdings_flow", "script": "daemon/holdings_flow_daemon.py", "args": ["--daemon"],
     "desc": "持仓+板块资金流监控"},
    # 2026-12-15 根治「心跳过期 529 分钟」：常驻每 15s 续 QMT 授权心跳/令牌（TTL 30s）。
    # 原 qmt_order_keepalive 只在有未消费订单期间续 300s，无单时无人刷新 → 几小时就过期，
    # exe 误报「需重启 QMT 策略」（QMT 其实在跑）。闸关闭时 live_token 自写 live=False 撤单，
    # 不放宽任何安全闸。always=True = 休市日也续（否则周末预检阻塞）。
    {"name": "qmt_heartbeat", "script": "daemon/qmt_heartbeat_daemon.py", "args": [],
     "always": True, "desc": "QMT授权心跳常驻续期（15s<TTL30s，fail-closed）"},
    # 2026-12-21 用户重点：QMT 挂单实时监控（买入遇暴跌撤单/卖出转弱改价/收盘前撤单/成交后反T回补）
    {"name": "qmt_order_monitor", "script": "qmt/qmt_order_monitor.py", "args": ["--daemon"],
     "desc": "QMT挂单实时监控/自动撤单/反T(5s；仅交易时段动作)"},
    {"name": "responder", "script": "daemon/msg_responder.py", "args": ["--daemon"],
     "desc": "APK消息常驻应答（秒级ACK+AI分析）"},
    # 2026-12-14 根治「休市收盘退出后，下一交易日 08:00 没人拉起」：
    # 把常驻自愈巡检纳入受管清单（以前它只能手工起，且不在开机自启里 → 全停后无人接管）。
    # always=True = 休市日也不许跳（它自己要活到周一 08:00 去拉起别人）。
    {"name": "watchdog", "script": "daemon/watchdog.py", "args": [], "always": True,
     "desc": "常驻自愈巡检（60s；休市日守到下一交易日 08:00 再拉起全守护）"},
]
BY_NAME = {d["name"]: d for d in DAEMONS}
ALIAS = {"holdings": "holdings_flow", "holding_flow": "holdings_flow"}

# 2026-12-06 用户口径：「非交易日就没必要运行了」。
# 默认休市日全部不启动（盘段选股/情报/持仓流 + APK 桥/应答），status 标 rest 而不是
# stopped，避免被当成「挂了要立刻重启」。想周末调试用 `start all --force`；
# 想保留个别进程（例如 APK 远程命令）设 DAEMON_REST_KEEP=bridge,responder。
REST_SKIP_ALL = True


def rest_day():
    """今天是否 A 股休市日（周末/节假日）；日历不可用时按周末兜底。"""
    try:
        from trade import trade_calendar as _tc
        return not _tc.is_trading_day()
    except Exception:                                            # noqa: BLE001
        return dt.date.today().weekday() >= 5


def skip_on_rest(name):
    """休市日是否跳过该守护。开关单一事实源 = trade_calendar.daemon_rest_skip()。"""
    # always=True 的守护（watchdog）休市日也必须活着——它就是周一 08:00 的拉起者。
    if (BY_NAME.get(name) or {}).get("always"):
        return False
    try:
        from trade import trade_calendar as _tc
        off = not _tc.daemon_rest_skip()
    except Exception:                                            # noqa: BLE001
        off = not rest_day()
    if off:
        return False
    keep = {x.strip() for x in (os.environ.get("DAEMON_REST_KEEP") or "").split(",") if x.strip()}
    keep = {ALIAS.get(x, x) for x in keep}
    if not REST_SKIP_ALL and name not in ("publish", "scan", "holdings_flow"):
        return False
    return name not in keep


def next_open_at():
    """下一交易日 08:00（rest-wait 唤醒点）。"""
    try:
        from trade import trade_calendar as _tc
        return _tc.next_trading_at(dt.datetime.now(), 8, 0)
    except Exception:                                            # noqa: BLE001
        d = dt.date.today()
        while d.weekday() >= 5:
            d += dt.timedelta(days=1)
        return dt.datetime.combine(d, dt.time(8, 0))


def _pid_file(tag):
    return os.path.join(RUN, "_daemon_%s.pid" % tag)


def _meta_file(tag):
    """守护元信息（启动时间等）。与 pid 文件分开存，避免破坏 pid 文件的纯数字格式。"""
    return os.path.join(RUN, "_daemon_%s.meta.json" % tag)


def _read_started_at(tag):
    """读守护启动时间（供「代码陈旧」粗判）。"""
    try:
        with open(_meta_file(tag), encoding="utf-8") as f:
            v = float(json.load(f).get("started_at") or 0)
        return v or None
    except Exception:                                            # noqa: BLE001
        return None


def _log_file(tag):
    """守护日志文件。module 型守护（data_api/relay）写 AutoQuant/logs/autoquant.log，
    由 DAEMONS 的 "log" 字段显式指定；其余守护写 smalltools/daemon/run/_daemon_<tag>.log。"""
    custom = (BY_NAME.get(tag) or {}).get("log")
    if custom:
        return custom if os.path.isabs(custom) else os.path.join(ROOT, custom)
    return os.path.join(RUN, "_daemon_%s.log" % tag)


def _read_pid(tag):
    try:
        with open(_pid_file(tag), encoding="utf-8") as f:
            return int((f.read() or "").strip() or 0)
    except Exception:  # noqa: BLE001
        return 0


def _alive(pid):
    """跨平台进程存活探测（不依赖 psutil）。"""
    if not pid or pid <= 0:
        return False
    # 2026-12-16：先走 psutil（不 spawn 进程 → 不弹黑框）；失败才回落 tasklist。
    _ps = _psutil_alive(pid)
    if _ps is not None:
        return _ps
    if os.name == "nt":
        try:
            out = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid],
                                 capture_output=True, text=True, timeout=8,
                                 creationflags=_NOWIN)
            return str(pid) in (out.stdout or "")
        except Exception:  # noqa: BLE001
            return False
    try:
        os.kill(pid, 0)
        return True
    except Exception:  # noqa: BLE001
        return False


def _tail(path, n=TAIL_LINES):
    """日志尾部 n 行（大文件只读末 64KB，避免慢）。"""
    if not os.path.exists(path):
        return []
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            if size > 65536:
                f.seek(size - 65536)
                f.readline()
            raw = f.read().decode("utf-8", errors="replace")
        lines = [x for x in raw.splitlines() if x.strip()]
        return lines[-n:]
    except Exception:  # noqa: BLE001
        return []


def stale_limit():
    """心跳超时阈值 —— **按交易时段动态**（2026-09-19：原先固定 20 分钟会误报）。

    守护在非交易时段本就该安静（publish 盘后不推、scan 等到下一盘段），
    用固定 20 分钟会把正常休眠误判成假死（实测周六 19:58 把 publish/holdings_flow
    都标成 stale）。故：
      · 交易日盘中（09:00-11:30 / 13:00-15:20）→ 20 分钟（真卡死要能立刻发现）
      · 交易日午休（11:30-13:00）           → 120 分钟
        （2026-12-14：午休 publish 正常空档 90 分钟「下一动作 13:00」，
          原 20 分钟阈值会把空闲误判 stale → watchdog 每 5 分钟重启一次 publish，
          13:00 还会叠加"段首必跑"重复出票）
      · 交易日盘后                         → 3 小时
      · 非交易日（周末/节假日）             → 4 小时
    """
    try:
        from trade import trade_calendar as _tc
        if not _tc.is_trading_day():
            return 240.0
        now = dt.datetime.now()
        hm = now.hour * 60 + now.minute
        if (11 * 60 + 30) <= hm < (13 * 60):
            return 120.0
        if (9 * 60) <= hm <= (15 * 60 + 20):
            return STALE_MIN
        return 180.0
    except Exception:  # noqa: BLE001
        return STALE_MIN


def _effective_pid(d, heal=True):
    """返回本守护真实存活的 pid；pid 文件失效时按进程扫描兜底并回写（自愈）。

    2026-11-13：module 型守护（relay/data_api）曾被「接管」写成已退出的旧 pid，
    导致 status 恒报 stopped、stop/restart 又管不到真进程。这里统一在 pid 文件
    不存活时用 _proc_alive_for 找真实进程并回写 pid 文件，返回 0 表示确实没在跑。
    """
    tag = d["tag"] if "tag" in d else d["name"]
    pid = _read_pid(tag)
    if pid and _alive(pid):
        return pid
    real = _proc_alive_for(d)
    if real:
        if heal:
            try:
                with open(_pid_file(tag), "w", encoding="utf-8") as f:
                    f.write(str(real))
            except Exception:                                        # noqa: BLE001
                pass
        return real
    return 0


def status_of(d, stale_min=None):
    tag = d["tag"] if "tag" in d else d["name"]
    pid = _effective_pid(d)
    log = _log_file(tag)
    mt = os.path.getmtime(log) if os.path.exists(log) else 0
    age_min = (time.time() - mt) / 60.0 if mt else None
    rest_skip = skip_on_rest(d["name"])
    # 2026-12-16：存活真相源统一到 daemon_health.probe_alive（三态）。
    # 旧口径「pid 文件 > 0 或 10 分钟内写过日志」会把「探不到」当成「活着」，
    # 也会把「日志刚好没写」当成「死了」→ 误判频繁。
    probe = {"state": "unknown", "pid": None, "source": "none", "detail": ""}
    hb_age = None
    try:
        from daemon import daemon_health as DH
        probe = DH.probe_alive(tag)
        hb_age = DH.heartbeat_age_min(tag)
    except Exception:                                            # noqa: BLE001
        pass
    if probe.get("state") == "alive":
        alive = True
        pid_unknown = False
        pid = probe.get("pid") or pid
    elif probe.get("state") == "dead":
        alive = False
        pid_unknown = False
    else:
        # UNKNOWN：探不到 → 不能判死。用日志心跳兜底（保守：判活着，避免误杀）
        hb_alive = age_min is not None and age_min <= 10
        alive = hb_alive
        pid_unknown = True
    if not alive:
        state = "rest" if rest_skip else "stopped"
    elif hb_age is not None:
        # 有独立心跳 → 以心跳为准（更准：日志不写不等于没干活）
        state = "stale" if hb_age > (stale_min or STALE_MIN) else "running"
    elif age_min is not None and age_min > stale_min:
        state = "stale"
    else:
        state = "running"

    # ★ 2026-09-22 代码新鲜度（见 _codeguard 模块头的事故说明）：
    #   守护进程只在启动那一刻读一次磁盘，之后改的代码**不会生效**。
    #   2026-09-22 就因此出现「表头改了但推送没变」——进程比改动早启动两天。
    #   这里同时报给 status，让"改了没重启"一眼可见，而不是靠人事后发现。
    code = {"stale": False, "n": 0, "files": []}
    started_at = _read_started_at(tag)
    try:
        from util import codeguard as _codeguard 
        code = _codeguard.describe(tag, started_at)
    except Exception:                                            # noqa: BLE001
        pass

    return {
        "name": d["name"], "desc": d["desc"], "pid": pid, "state": state,
        "alive": alive, "pid_unknown": pid_unknown, "rest_skip": rest_skip,
        "stale_min": stale_min,
        "probe_state": probe.get("state"), "probe_src": probe.get("source"),
        "hb_age_min": hb_age,
        "log": log, "log_age_min": round(age_min, 1) if age_min is not None else None,
        "log_mtime": (dt.datetime.fromtimestamp(mt).strftime("%Y-%m-%d %H:%M:%S")
                      if mt else ""),
        "started_at": (dt.datetime.fromtimestamp(started_at).strftime("%Y-%m-%d %H:%M")
                       if started_at else ""),
        "code": code,
        "tail": _tail(log, 3),
    }


def status_all(stale_min=None):
    lim = stale_min or stale_limit()
    # 每个守护可自带 stale_min 覆盖（scan 每 1 小时才写一次心跳，20 分钟阈值必误报 stale）
    return [status_of(d, d.get("stale_min") or lim) for d in DAEMONS]


def _proc_alive_for(d):
    """进程去重：扫描运行中 python 进程，按 module/script 命令行匹配本守护实例。

    手动启动的同名进程（无 pid 文件）也视为「在运行」，避免 `restart all`
    重复拉起导致端口冲突 / 双份 COS 轮询。返回已存在 pid，无则 None。
    """
    key = d.get("module") or os.path.basename(d["script"])
    try:
        import psutil
    except Exception:                                            # noqa: BLE001
        return None
    cands = []
    for p in psutil.process_iter(["pid", "cmdline", "create_time"]):
        try:
            cl = " ".join(p.info.get("cmdline") or [])
        except Exception:                                        # noqa: BLE001
            continue
        if key in cl and _alive(p.info["pid"]):
            cands.append((p.info["pid"], p.info.get("create_time") or 0.0))
    if not cands:
        return None
    # 2026-10-28 修竞态：`restart` 先 stop 再 start，stop 后可能还有「刚被拉起又要退出」
    # 的进程（例如端口被抢后自杀的实例）仍能匹配 cmdline，直接接管会把 pid 文件写成
    # 尸体 → status 显示 stopped 而真实进程在跑。这里隔 0.4s 复核，只认仍在跑的，
    # 全灭则返回 None 让调用方真正启动一个新实例。
    time.sleep(0.4)
    for pid, _ct in sorted(cands, key=lambda x: -x[1]):          # 最新启动的优先
        try:
            pr = psutil.Process(pid)
            if pr.is_running() and pr.status() not in ("stopping", "zombie"):
                return pid
        except Exception:                                        # noqa: BLE001
            continue
    return None


import contextlib

try:
    import msvcrt  # Windows 文件锁（跨进程串行）
except Exception:                                            # noqa: BLE001
    msvcrt = None


def _lock_file(tag):
    return os.path.join(RUN, "_daemon_%s.lock" % tag)


@contextlib.contextmanager
def _spawn_lock(tag):
    """跨进程串行锁：防止多个 `start all` 并发执行时重复拉起同一守护（竞态会产生双进程）。

    获取锁失败（被其他 start 进程持有）→ 放行为「跳过」，避免重复 spawn。
    非 Windows / 锁文件不可用 → 降级为放行（不阻断启动）。
    """
    if msvcrt is None:
        yield True
        return
    try:
        f = open(_lock_file(tag), "a+")
    except Exception:                                        # noqa: BLE001
        yield True
        return
    try:
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        yield True
    except Exception:                                        # noqa: BLE001
        yield False
    finally:
        try:
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        except Exception:                                    # noqa: BLE001
            pass
        f.close()


def _daemon_is_running(tag):
    """这个守护是不是真的在跑（cmdline 复核过的真相源，PID 回收免疫）。

    2026-12-16 新增：pid 文件里的 pid 可能已被系统回收给别的进程，
    盲信 pid 文件会误判「已在运行」（实测 holdings_flow 的 pid 15220
    被分给了 bridge 的 data_api 子进程 `python -u -m ui.data_service`）。
    """
    try:
        from daemon import daemon_health as DH
        st = DH.probe_alive(tag)
        if st.get("state") == DH.ALIVE:
            return True
        if st.get("state") == DH.DEAD:
            return False
        # UNKNOWN：探针不可用 → 退回老口径（pid 活着就算在跑，保守不重复拉起）
        return _alive(_read_pid(tag))
    except Exception:                                            # noqa: BLE001
        return _alive(_read_pid(tag))


def start_one(d, force=False):
    tag = d["name"]
    if skip_on_rest(tag) and not force:
        return {"name": tag, "ok": True, "skipped": True,
                "msg": "休市日（非交易日）按设置不启动；--force 可强制"}
    # 2026-12-16：不再盲信 pid 文件 —— PID 会被系统回收给别的进程
    # （实测 holdings_flow 的 pid 被分给了 bridge 的 data_api 子进程），
    # 那样会误判「已在运行」→ 该守护永远起不来。改用 cmdline 复核的真相源。
    if _daemon_is_running(tag):
        return {"name": tag, "ok": True, "msg": "已在运行"}
    # 进程去重：接管手动启动的同名进程（写 pid 文件，下次 stop/restart 能管到）
    existing = _proc_alive_for(d)
    if existing:
        with open(_pid_file(tag), "w", encoding="utf-8") as f:
            f.write(str(existing))
        try:
            with open(_meta_file(tag), "w", encoding="utf-8") as f:
                json.dump({"pid": existing, "started_at": time.time(),
                           "started_str": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                           "script": d.get("module") or d["script"],
                           "took_over": True}, f, ensure_ascii=False)
        except Exception:                                        # noqa: BLE001
            pass
        return {"name": tag, "ok": True, "pid": existing, "msg": "已在运行(接管)"}
    # 跨进程串行锁：防止并发 start 重复拉起（竞态会产生双进程）
    with _spawn_lock(tag) as _locked:
        if not _locked:
            return {"name": tag, "ok": True, "msg": "其他 start 进行中，跳过"}
        # 锁内复核：获取锁的间隙可能已被别的实例拉起
        if _daemon_is_running(tag) or _proc_alive_for(d):
            return {"name": tag, "ok": True, "msg": "已在运行(锁内复核)"}
        if "module" in d:
            cmd = [sys.executable, "-u", "-m", d["module"]] + list(d["args"])
            cwd = os.path.join(ROOT, "AutoQuant")
        else:
            script = os.path.join(HERE, d["script"])
            if not os.path.exists(script):
                return {"name": tag, "ok": False, "msg": "脚本不存在: %s" % script}
            cmd = [sys.executable, "-u", script] + list(d["args"])
            cwd = HERE
        # 2026-12-28：经 daemon_shim 派生真正守护，支持协作式停止（无需 taskkill）。
        # 子进程命令行仍含原 module/script，probe_alive 的 cmdline 匹配不受影响。
        shim = os.path.join(HERE, "daemon_shim.py")
        if os.path.isfile(shim):
            kind, target = ("--module", d["module"]) if "module" in d else ("--script", d["script"])
            cmd = [sys.executable, "-u", shim, tag, kind, target] + list(d.get("args") or [])
        log = _log_file(tag)
        # 2026-12-08：publish 日志一天涨到 59MB（每轮 DAG 全量日志），启动前按大小截断，
        # 只留尾部 5MB（保留最近排障信息，避免无限增长）。
        try:
            if os.path.exists(log) and os.path.getsize(log) > 30 * 1024 * 1024:
                with open(log, "rb") as _f:
                    _f.seek(-5 * 1024 * 1024, os.SEEK_END)
                    _tail = _f.read()
                with open(log, "wb") as _f:
                    _f.write(b"...(truncated 30MB+ before start)...\n" + _tail)
        except OSError:
            pass
        try:
            os.makedirs(os.path.dirname(log), exist_ok=True)
            with open(log, "ab") as f:
                f.write(("\n=== %s 启动 %s ===\n" % (
                    tag, dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))).encode("utf-8"))
                # 2026-09-20：COS 域名在本机 TLS 层**时好时坏**（证书链被安全软件/网络设备
                # 替换，表现为 `SSL CERTIFICATE_VERIFY_FAILED: Hostname mismatch`）——
                # 实测同一份代码不同时段结果不同，与业务代码无关。
                # 守护统一注入 COS_INSECURE_TLS=1，让 cos_utils 跳过证书校验；
                # 否则 bridge / relay / 推送会间歇性断（典型现象：图片能发、文字发不出）。
                # 外部若已显式设置该变量则以外部为准（便于临时恢复严格校验）。
                _env = {**os.environ}
                _env.setdefault("COS_INSECURE_TLS", "1")
                # 2026-12-01：宿主（IDE 沙箱 / 运行时装）会往 PYTHONPATH 注入 `sandbox-center-runtime-kit`
                # shim 目录。守护自身能跑，但它派生的子进程（`update_cache_inc.py` /
                # `usecase_screen.py` / `cloud_download.py`）会秒退 `exit=5`、stdout 一行都没有，
                # 表现为盘段首刷永远「下载K线缓存 失败」。这里先把这类外来目录剥掉（守护不需要它们）；
                # ⚠ 实测：单纯剥离 PYTHONPATH **不足以**恢复（还存在进程创建层面的限制），
                # 遇到 exit=5 请在**系统终端**（非 IDE 沙箱）执行 `python smalltools/daemon/daemon_ctl.py restart all`。
                _pp = _env.get("PYTHONPATH") or ""
                if _pp:
                    _keep = [x for x in _pp.split(os.pathsep)
                             if x and "sandbox-center-runtime-kit" not in x.lower()]
                    if _keep:
                        _env["PYTHONPATH"] = os.pathsep.join(_keep)
                    else:
                        _env.pop("PYTHONPATH", None)
                # 2026-12-16：必须**脱离会话**（DETACHED_PROCESS）。
                # 原来只有 CREATE_NEW_PROCESS_GROUP（新建进程组），父会话结束时
                # 进程仍会被连带回收 → 实测 21:28 起的 7 个守护在 21:47 全部消失，
                # 收盘后 qmt_heartbeat/watchdog 也一起没了（它们本该活到次日 08:00）。
                # DETACHED_PROCESS 让守护不依赖启动它的终端会话，独立存活。
                # 2026-12-16 追加 CREATE_NO_WINDOW：守护本体及其派生子进程都不得
                # 再开控制台窗口（GUI 里看到「黑色 cmd 框一闪即逝」）。
                _flags = 0
                if os.name == "nt":
                    _flags = (subprocess.CREATE_NEW_PROCESS_GROUP
                              | subprocess.DETACHED_PROCESS | _NOWIN)
                # 2026-12-25 事故根因：DETACHED_PROCESS 只脱离**控制台会话**，不脱离
                # **Windows 作业对象(Job Object)**。从 IDE/工具的终端会话拉起守护时，
                # 守护仍挂在该会话的 Job 里；08:51:23 会话关闭清场 → 8 个守护
                #（publish/scan/holdings_flow/bridge/responder/qmt_heartbeat/
                #  qmt_order_monitor/watchdog）在同一秒全部消失且无任何异常日志。
                # CREATE_BREAKAWAY_FROM_JOB 让新进程**不加入父进程所在 Job**，
                # 合成 Job(KILL_ON_JOB_CLOSE) 实测：关闭 Job 后子进程存活。
                # 若宿主 Job 不允许 breakaway（CreateProcess 拒绝 0xC0000022），
                # 回退原标志，不阻断启动。
                _breakaway = getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0x01000000)
                try:
                    p = subprocess.Popen(cmd, cwd=cwd, stdout=f, stderr=subprocess.STDOUT,
                                         env=_env, creationflags=_flags | _breakaway)
                except OSError:
                    p = subprocess.Popen(cmd, cwd=cwd, stdout=f, stderr=subprocess.STDOUT,
                                         env=_env, creationflags=_flags)
            with open(_pid_file(tag), "w", encoding="utf-8") as f:
                f.write(str(p.pid))
            # 记录启动时间 → status 用它做「代码比进程新吗」的粗判（覆盖所有守护，
            # 无需逐个改造）。精确判定由守护自己调 _codeguard.snapshot() 提供。
            try:
                with open(_meta_file(tag), "w", encoding="utf-8") as f:
                    json.dump({"pid": p.pid, "started_at": time.time(),
                               "started_str": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                               "script": d.get("module") or d["script"]}, f, ensure_ascii=False)
            except Exception:                                        # noqa: BLE001
                pass
            # 2026-12-16 启动自验：拉起后等一小段时间，确认「进程活着」且「心跳已建立」。
            # 目的：拦住**半死进程**（进程在但立刻卡死/秒退）——它会让 watchdog 以为
            # 「活着」而永远不再拉起，同时用户看到的是「后台停止」。
            # 未建立心跳 → 杀掉并把退出码翻译成人话（exit=5 = 沙箱拦截，不是代码 bug）。
            ok, msg = _verify_started(tag, p)
            return {"name": tag, "ok": ok, "pid": p.pid, "msg": msg}
        except Exception as e:  # noqa: BLE001
            return {"name": tag, "ok": False, "msg": "启动失败: %s" % e}


def _verify_started(tag, proc, wait=25.0):
    """启动自验：等待心跳建立；不成立则杀掉进程并归因。

    返回 (ok, msg)。

    ⚠ 心跳周期各守护不同（bridge 每 10s、publish 每轮、scan 每轮），
    所以先给一段「进程存活」宽限，再要求心跳出现；两者都失败才算启动失败。
    """
    try:
        from daemon import daemon_health as DH
    except Exception:                                        # noqa: BLE001
        return True, "已启动（健康模块不可用，跳过自验）"
    deadline = time.time() + wait
    hb_seen = False
    # 2026-12-18：旧心跳不能算「新进程已建立心跳」——
    # 曾把前一进程刚写的 publish.json 误判为新启动成功，实际新子进程卡死在 4MB/0 CPU，
    # watchdog 却打印「已启动（心跳已建立）」并放行。要求心跳属于新 pid（或写入时间晚于启动）。
    _t_proc = None
    try:
        _t_proc = time.time()
    except Exception:                                            # noqa: BLE001
        pass
    _hb_path = DH.heartbeat_path(tag)
    while time.time() < deadline:
        if proc.poll() is not None:
            rc = proc.returncode
            cls = DH.classify_exit(rc)
            DH.ops_note("start_failed", "%s 启动后秒退 rc=%s (%s)" % (tag, rc, cls["label"]))
            return False, "已启动但 %ds 内退出 rc=%s（%s）→ %s" % (
                wait, rc, cls["label"], cls["hint"])
        try:
            _hb = DH.read_heartbeat(tag) or {}
            _pid_ok = (_hb.get("pid") == proc.pid) if _hb.get("pid") is not None else False
            _mtime_ok = (os.path.isfile(_hb_path)
                         and os.path.getmtime(_hb_path) >= (_t_proc or 0) - 1.0)
            if (_pid_ok or _mtime_ok) and (DH.heartbeat_age_min(tag) or 99) <= 1.5:
                hb_seen = True
                break
        except Exception:                                        # noqa: BLE001
            pass
        time.sleep(0.5)
    if hb_seen:
        return True, "已启动（心跳已建立）"
    # 心跳没建立：进程还活着但可能卡死 → 杀掉，避免半死进程占位
    if proc.poll() is None:
        try:
            proc.terminate()
        except Exception:                                    # noqa: BLE001
            pass
        DH.ops_note("start_no_heartbeat", "%s 启动后 %ds 未建立心跳，已终止" % (tag, wait))
        return False, "已启动但 %ds 未建立心跳 → 已终止（疑似卡死）" % wait
    return True, "已启动（进程存活，心跳待下一轮）"


def stop_one(d):
    tag = d["name"]
    # 2026-12-16：杀之前必须用 cmdline 复核 pid 归属 ——
    # PID 会被系统回收给别的进程，`taskkill /PID <被回收的pid> /T /F`
    # 会**连坐杀掉无关进程树**（实测把 4 个守护一起带走、无任何日志）。
    # 复核不通过 → 只清 pid 文件，绝不动别的进程。
    pid = 0
    try:
        from daemon import daemon_health as DH
        st = DH.probe_alive(tag)
        if st.get("state") == DH.ALIVE:
            pid = st.get("pid") or 0
        elif st.get("state") == DH.UNKNOWN:
            return {"name": tag, "ok": False,
                    "msg": "探针不可用（无法确认进程归属），为避免误杀无关进程树，本次不执行停止"}
    except Exception:                                            # noqa: BLE001
        pid = _effective_pid(d, heal=False) or _read_pid(tag)
    if not pid:
        pid = _effective_pid(d, heal=False) or _read_pid(tag)
    if not pid or not _alive(pid):
        try:
            os.remove(_pid_file(tag))
        except OSError:
            pass
        return {"name": tag, "ok": True, "msg": "未在运行"}
    # 2026-12-28：优先走协作停止（写 run/stop/stop_<tag>.flag，由 daemon_shim 消费）。
    # 只终止 shim 自己派生的子进程，不调用 taskkill → IDE 沙箱下也能 restart。
    try:
        from daemon import daemon_health as DH
        DH.request_stop(tag, pid)
        for _ in range(16):
            if not _alive(pid):
                break
            time.sleep(0.5)
        if not _alive(pid):
            spid = _read_pid(tag)
            if spid and spid != pid:
                for _ in range(8):
                    if not _alive(spid):
                        break
                    time.sleep(0.5)
            try:
                os.remove(_pid_file(tag))
            except OSError:
                pass
            DH.clear_stop(tag)
            return {"name": tag, "ok": True, "msg": "已停止（协作式）"}
        DH.clear_stop(tag)
    except Exception:  # noqa: BLE001
        pass
    try:
        if os.name == "nt":
            r = subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                               capture_output=True, timeout=15,
                               creationflags=_NOWIN)
            # 2026-12-27：沙箱/权限拒绝时 taskkill 返回非 0 但进程仍活，
            # 旧逻辑吞掉 returncode 误报「已停止」→ 必须复核退出码与存活。
            if r.returncode != 0:
                err = (r.stderr or r.stdout or b"").decode("utf-8", "ignore").strip()[:120]
                return {"name": tag, "ok": False,
                        "msg": "停止失败（taskkill rc=%s，进程仍可能存活）：%s" % (r.returncode, err)}
        else:
            os.kill(pid, signal.SIGTERM)
    except Exception as e:  # noqa: BLE001
        return {"name": tag, "ok": False, "msg": "停止失败: %s" % e}
    for _ in range(10):
        if not _alive(pid):
            break
        time.sleep(0.5)
    if _alive(pid):
        return {"name": tag, "ok": False,
                "msg": "停止失败：pid=%s 仍存活（请检查权限/沙箱设置）" % pid}
    try:
        os.remove(_pid_file(tag))
    except OSError:
        pass
    return {"name": tag, "ok": True, "msg": "已停止"}


def resolve(name):
    """名称 → 守护列表（all/空 = 全部）。"""
    if not name or name == "all":
        return DAEMONS
    n = ALIAS.get(name, name)
    d = BY_NAME.get(n)
    return [d] if d else []


def send_cmd(name, text):
    """写指令文件到 data/inbox/（守护可轮询消费；也兼容 _daemon_<name>.cmd）。"""
    n = ALIAS.get(name, name)
    if n not in BY_NAME:
        return {"ok": False, "msg": "未知守护: %s" % name}
    os.makedirs(DATA, exist_ok=True)
    p = os.path.join(DATA, "inbox", "daemon_%s_%s.cmd"
                     % (n, dt.datetime.now().strftime("%Y%m%d_%H%M%S")))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(json.dumps({"to": n, "cmd": text,
                            "at": dt.datetime.now().isoformat()}, ensure_ascii=False))
    return {"ok": True, "path": p, "msg": "指令已入队"}


def rest_wait():
    """休市守夜（可选）：睡到下一交易日 08:00 再 `start all`，然后退出。

    只在用户显式执行 `daemon_ctl.py rest-wait` 时存在，不会偷偷常驻；
    它不做选股/情报/采集，只解决「休市跳过启动后周一谁把守护拉起来」。
    按 Ctrl+C 或 kill 即可取消。
    """
    target = next_open_at()
    print("🌙 休市守夜：等到 %s 自动启动全部守护（Ctrl+C 取消）"
          % target.strftime("%Y-%m-%d %H:%M"), flush=True)
    while True:
        now = dt.datetime.now()
        if now >= target and not rest_day():
            break
        time.sleep(min(300.0, max(5.0, (target - now).total_seconds())))
    out = []
    for d in DAEMONS:
        r = start_one(d, force=True)
        out.append(r)
        print("[%s] %s" % (r["name"], r["msg"]), flush=True)
    print_status(status_all())
    return out


def print_status(rows, as_json=False):
    rest = rest_day() and any(r.get("rest_skip") for r in rows)
    note = ("休市日按设置不启动（DAEMON_SKIP_NONTRADING=1）；"
            "交易日自动恢复请跑 rest-wait，或当天 start all")
    if as_json:
        print(json.dumps({"ts": dt.datetime.now().isoformat(),
                          "rest_day": rest, "rest_note": note if rest else "",
                          "daemons": rows}, ensure_ascii=False, indent=1))
        return
    icon = {"running": "🟢", "stale": "🟡", "stopped": "🔴", "rest": "⚪",
            "unknown": "❔"}
    print("==== 后台守护状态（%s）====" % dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    if rest:
        print("⚪ %s ｜下一开盘 %s" % (note, next_open_at().strftime("%m-%d %H:%M")))
    for r in rows:
        hb = r.get("hb_age_min")
        hb_txt = ("心跳 %s 分钟前" % hb) if hb is not None else "无独立心跳"
        print("%s %-14s pid=%-7s %-8s %-10s｜日志 %s（%s 分钟前）  %s"
              % (icon.get(r["state"], "?"), r["name"],
                 r["pid"] or "-", r["state"], hb_txt,
                 r["log_mtime"] or "无",
                 r["log_age_min"] if r["log_age_min"] is not None else "-",
                 r["desc"]))
        for t in r["tail"][-1:]:
            print("      └ %s" % t[:120])
        # ★ 代码陈旧告警：守护只在启动那一刻读一次磁盘，之后改的代码**不生效**。
        #   2026-09-22 真实踩过（改了推送表头但推送没变，进程比改动早启动两天）。
        #   行尾标出来，让"改了没重启"在 status 里一眼可见。
        c = r.get("code") or {}
        if c.get("stale") and r["state"] != "rest":
            extra = "（粗判：启动时间对比）" if c.get("rough") else ""
            print("      ⚠️ 代码陈旧%s：%d 个已加载文件比进程新（%s）"
                  " → 请 %s"
                  % (extra, c.get("n", 0), ", ".join(c.get("files") or [])[:60],
                     "python smalltools/daemon/daemon_ctl.py restart %s" % r["name"]))


def health(as_json=False):
    """统一体检（2026-12-16）：一个命令看清「死循环 / 后台停止 / 心脏停止」三件事。

    输出四块：
      ① 探针自检（探针自己能不能用 —— 探针失效时 watchdog 会跳过动手）
      ② 三态存活（ALIVE / DEAD / UNKNOWN）+ 独立心跳年龄
      ③ 失败退避表（哪些槽位正在退避 = 死循环的早期信号）
      ④ 最近运维留痕（探针异常 / 启动失败 / 退出码归因）
    """
    try:
        from daemon import daemon_health as DH
    except Exception as e:                                    # noqa: BLE001
        print("健康模块不可用：%s" % e)
        return 1
    st = DH.probe_self_test()
    rows = status_all()
    bo = DH.backoff_all()
    ops = []
    op_path = os.path.join(RUN, "_daemon_ops.jsonl")
    try:
        if os.path.exists(op_path):
            with open(op_path, encoding="utf-8", errors="replace") as f:
                ops = [json.loads(x) for x in f.read().splitlines()[-12:] if x.strip()]
    except Exception:                                        # noqa: BLE001
        ops = []
    doc = {"ts": dt.datetime.now().isoformat(), "probe": st, "daemons": rows,
           "backoff": bo, "ops": ops}
    if as_json:
        print(json.dumps(doc, ensure_ascii=False, indent=1))
        return 0
    print("════ 守护健康体检（%s）════" % dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    print("① 探针自检：%s  %s" % ("✅ 可用" if st["ok"] else "❌ 失效（watchdog 将跳过拉起）",
                                  st["detail"]))
    print("② 存活与心跳：")
    for r in rows:
        hb = r.get("hb_age_min")
        print("   %-14s %-8s pid=%-7s 探针=%-8s 心跳=%-10s 日志=%s 分钟前"
              % (r["name"], r["state"], r["pid"] or "-", r.get("probe_state") or "-",
                 ("%s 分钟前" % hb) if hb is not None else "无",
                 r.get("log_age_min") if r.get("log_age_min") is not None else "-"))
    print("③ 失败退避表（正在退避 = 死循环早期信号）：")
    if bo:
        for k, v in bo.items():
            print("   %-22s 连续失败 %d 次，等待 %.0fs" % (k, v.get("tries", 0), v.get("wait", 0)))
    else:
        print("   （空）")
    print("④ 最近运维留痕：")
    for o in ops[-8:]:
        print("   [%s] %s: %s" % (o.get("ts"), o.get("kind"), str(o.get("msg"))[:110]))
    if not ops:
        print("   （空）")
    return 0


def main():
    ap = argparse.ArgumentParser(description="StockAnalysis 后台守护统一控制层")
    ap.add_argument("cmd", choices=["status", "start", "stop", "restart",
                                    "logs", "send", "list", "rest-wait", "health"])
    ap.add_argument("target", nargs="?", default="all")
    ap.add_argument("extra", nargs="?", default="")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--force", action="store_true",
                    help="start/restart 时忽略「非交易日不启动」，用于周末调试")
    ap.add_argument("--stale-min", type=float, default=None,
                    help="心跳超时分钟数；不填则按交易时段自动（盘中20/盘后180/非交易日240）")
    a = ap.parse_args()
    if a.cmd == "rest-wait":
        rest_wait()
        return
    if a.cmd == "list":
        for d in DAEMONS:
            print("%-14s %-30s %s" % (d["name"], d.get("module") or d["script"], d["desc"]))
        return
    if a.cmd == "status":
        print_status(status_all(a.stale_min), as_json=a.json)
        return
    if a.cmd == "health":
        health(as_json=a.json)
        return
    if a.cmd == "logs":
        n = int(a.extra or TAIL_LINES)
        for d in resolve(a.target):
            print("==== %s（%s）====" % (d["name"], _log_file(d["name"])))
            for ln in _tail(_log_file(d["name"]), n):
                print(ln)
        return
    if a.cmd == "send":
        r = send_cmd(a.target, a.extra)
        print(json.dumps(r, ensure_ascii=False) if a.json else r["msg"])
        return
    # start / stop / restart
    out = []
    for d in resolve(a.target):
        ok = True
        if a.cmd in ("stop", "restart"):
            sr = stop_one(d)
            out.append(sr)
            ok = sr.get("ok", False)
        if a.cmd in ("start", "restart") and (a.cmd == "start" or ok):
            out.append(start_one(d, force=a.force))
    if a.json:
        print(json.dumps(out, ensure_ascii=False, indent=1))
    else:
        for r in out:
            print("[%s] %s%s" % (r["name"], r["msg"],
                                 " pid=%s" % r.get("pid") if r.get("pid") else ""))
        print_status(status_all(a.stale_min))


if __name__ == "__main__":
    main()
