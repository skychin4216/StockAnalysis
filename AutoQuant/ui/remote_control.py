"""
AutoQuant 远程控制服务（C/S 架构 · PC 服务端）

职责：为 APK 提供"远程任务"能力 —— APK 通过局域网 HTTP 提交任务、
查询进度/日志/结果，PC 端在此执行 smalltools 脚本 / 回测 / CodeBuddy CLI。

通信约定（HTTP JSON）：
  POST /task/submit      {task_type, params}            -> {task_id}
  GET  /task/list?state=                                -> {tasks:[...]}
  GET  /task/get?id=xxx                                 -> {task:{...}}
  POST /task/cancel?id=xxx                              -> {ok:true}
  GET  /task/logs?id=xxx&cursor=0                       -> {logs:[...], cursor:n}
  GET  /task/types                                      -> {types:[{id,name,desc}]}
  GET  /remote/status                                   -> {server, queue, running}

状态机：queued -> running -> success | failed | cancelled
任务存储：AutoQuant/data/remote_tasks.json（持久化，重启可查历史）

安全性：局域网内使用；如需暴露公网，前置 token（见 _AUTH_TOKEN）。
"""
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Dict, List, Optional

IS_FROZEN = bool(getattr(sys, 'frozen', False))

if IS_FROZEN:
    # PyInstaller onefile：源码根=_MEIPASS（smalltools 等模块收集于此）；
    # 可写数据目录 = exe 同级（防止写入临时解压目录导致重启丢失）
    AUTOQUANT_DIR = getattr(sys, '_MEIPASS', os.path.dirname(os.path.abspath(sys.executable)))
    PROJECT_DIR = AUTOQUANT_DIR
    SMALLTOOLS_DIR = AUTOQUANT_DIR
    try:
        from ui.paths import repo_data_dir as _rdd
        DATA_DIR = _rdd()
    except Exception:
        DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(sys.executable)), 'data')
else:
    AUTOQUANT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    PROJECT_DIR = os.path.dirname(AUTOQUANT_DIR)
    SMALLTOOLS_DIR = os.path.join(PROJECT_DIR, 'smalltools')
    DATA_DIR = os.path.join(AUTOQUANT_DIR, 'data')
TASKS_FILE = os.path.join(DATA_DIR, 'remote_tasks.json')

# 简单鉴权：启动时生成并存到 data/remote_token.txt，APK 需携带 X-Token
TOKEN_FILE = os.path.join(DATA_DIR, 'remote_token.txt')

# 允许注册的任务类型定义
TASK_TYPES: Dict[str, Dict] = {
    'select.run': {
        'name': '每日选股+发布',
        'desc': '运行 smalltools/publish_candidates.py（选股→微信→COS）',
        'cmd': [sys.executable, os.path.join(SMALLTOOLS_DIR, 'publish_candidates.py'), '--once'],
        'cwd': SMALLTOOLS_DIR,
        'long_running': True,
    },
    'select.dry': {
        'name': '选股(仅生成清单)',
        'desc': '只跑选股生成候选清单，不推送微信',
        'cmd': [sys.executable, os.path.join(SMALLTOOLS_DIR, 'publish_candidates.py'), '--once', '--no-push'],
        'cwd': SMALLTOOLS_DIR,
        'long_running': True,
    },
    'push.round': {
        'name': '推送最新候选(完整轮)',
        'desc': '运行 smalltools/tools/publish_close_round.py：强制推送最新一轮候选（正文+长图+XLSX）到微信群',
        'cmd': [sys.executable, os.path.join(SMALLTOOLS_DIR, 'tools', 'publish_close_round.py')],
        'cwd': SMALLTOOLS_DIR,
        'long_running': True,
    },
    'backtest.walk': {
        'name': '三年滚动回测',
        'desc': '运行 smalltools/bt/forward/walk_forward.py 月度滚动拟合',
        'cmd': [sys.executable, os.path.join(SMALLTOOLS_DIR, 'bt/forward/walk_forward.py')],
        'cwd': SMALLTOOLS_DIR,
        'long_running': True,
    },
    'backtest.quarter': {
        'name': '季度复盘(Q12)',
        'desc': '运行 smalltools/tools/recent_regime.py 输出近期胜率/状态归因',
        'cmd': [sys.executable, os.path.join(SMALLTOOLS_DIR, 'tools', 'recent_regime.py')],
        'cwd': SMALLTOOLS_DIR,
        'long_running': False,
    },
    'fit.auto': {
        'name': '自动拟合参数',
        'desc': '运行 AutoQuant/auto_fit_backtest.py 重新拟合 backtest_params.json',
        'cmd': [sys.executable, os.path.join(AUTOQUANT_DIR, 'auto_fit_backtest.py')],
        'cwd': AUTOQUANT_DIR,
        'long_running': True,
    },
    'data.refresh': {
        'name': '增量刷新K线缓存',
        'desc': '运行 smalltools/ingest/update_cache_inc.py 刷新 data/kline_store.json',
        'cmd': [sys.executable, os.path.join(SMALLTOOLS_DIR, 'ingest/update_cache_inc.py')],
        'cwd': SMALLTOOLS_DIR,
        'long_running': True,
    },
    'cloud.upload': {
        # ★ 2026-09-26 修正：原路径 AUTOQUANT_DIR/cloudsync/cloud_upload_params.py 在本仓库
        #   并不存在（真实文件 = smalltools/cloud_upload_params.py），点了只会报文件找不到。
        #   该脚本上传的是**拟合参数** backtest_params.json（→ stockanalysis/params/），
        #   与 'select.run'（选股+推送+顺带传候选）不是一回事，故名称也改成不会误解的说法。
        'name': '上传拟合参数到COS',
        'desc': '运行 smalltools/cloud_upload_params.py（上传 backtest_params.json 到 COS，'
                '供手机「设置→云端同步→下载最新拟合参数」导入）',
        'cmd': [sys.executable, os.path.join(SMALLTOOLS_DIR, 'cloud', 'cloud_upload_params.py')],
        'cwd': SMALLTOOLS_DIR,
        'long_running': False,
    },
    # ── 2026-09-26 新增（用户需求 ③：远程控制面板补齐常用控件）──
    #   都是已转正的 smalltools 脚本，此处只是给它一个「手机上一点就跑」的入口
    'data.backfill': {
        'name': '强制拉全历史K线',
        'desc': '运行 cybc_pool.py --history --force（池内全部票 + 指数，重拉 2008 起全历史）',
        'cmd': [sys.executable, os.path.join(SMALLTOOLS_DIR, 'ingest/cybc_pool.py'),
                '--history', '--force'],
        'cwd': SMALLTOOLS_DIR,
        'long_running': True,
    },
    'backtest.dump': {
        'name': 'DUMP出货回测',
        'desc': '运行 mf_dump_backtest.py：主力出货信号后续收益（判「该不该全抛」）',
        'cmd': [sys.executable, os.path.join(SMALLTOOLS_DIR, 'flow/mf_dump_backtest.py'),
                '--years', '5', '--step', '2'],
        'cwd': SMALLTOOLS_DIR,
        'long_running': True,
    },
    'holdings.sync': {
        'name': '同步APK持仓',
        'desc': '运行 holdings_sync.py --apply：以 APK 云端镜像重建实仓清单，并自动补 K 线',
        'cmd': [sys.executable, os.path.join(SMALLTOOLS_DIR, 'holding/holdings_sync.py'), '--apply'],
        'cwd': SMALLTOOLS_DIR,
        'long_running': False,
    },
    'tplan.batch': {
        'name': '生成做T计划',
        'desc': '运行 cmd_tplan_trim.py：对全部持仓出次日做T高低区间，并顺带评估加仓/减仓决策',
        'cmd': [sys.executable, os.path.join(SMALLTOOLS_DIR, 't/cmd_tplan_trim.py')],
        'cwd': SMALLTOOLS_DIR,
        'long_running': False,
    },
    'adb.apk_refresh': {
        'name': '触发 APK 数据刷新',
        'desc': '通过 adb 广播让已连接手机上的 StockAnalysis 刷新数据',
        'cmd': None,  # 动态构造
        'long_running': False,
    },
    # ── 2026-12-28：APK「远程→消息」九宫格命令在 PC 端的接收缺口 ──
    #   之前 APK 点了只被 data_service 以「未知任务类型」拒掉，任务队列无留痕。
    #   emergency_stop 是真实安全动作（关实盘总闸/四周期闸，不下单）；
    #   close_all / adjust 属真实报单，先落安全护栏（接收并留痕，拒绝自动报单）。
    'trade.emergency_stop': {
        'name': '紧急停手',
        'desc': '运行 live_trade_switch.py --off：关闭实盘总闸与四周期闸（不下单）',
        'cmd': [sys.executable, os.path.join(SMALLTOOLS_DIR, 'live', 'live_trade_switch.py'), '--off'],
        'cwd': SMALLTOOLS_DIR,
        'long_running': False,
    },
    'trade.close_all': {
        'name': '一键清仓',
        'desc': '接收 APK 清仓指令并留痕；真实卖单需 PC 逐票确认（安全护栏）',
        'cmd': None,  # 动态构造
        'long_running': False,
    },
    'trade.adjust': {
        'name': '远程加减仓',
        'desc': '接收 APK 加仓/减仓指令并留痕；真实报单需 PC 确认（安全护栏）',
        'cmd': None,  # 动态构造
        'long_running': False,
    },
}

# 注册可自定义命令的任务类型（params.command 覆盖默认 cmd）
CUSTOM_CMD_TYPES = {'codebuddy.prompt', 'shell.cmd'}


def _ensure_files():
    os.makedirs(DATA_DIR, exist_ok=True)
    if not os.path.exists(TASKS_FILE):
        _save_tasks({})
    if not os.path.exists(TOKEN_FILE):
        # 固定 token 来源（预置场景：APK 内置同一 token 即可开箱即用）：
        #   1. 环境变量 AQ_REMOTE_TOKEN
        #   2. exe 同级 remote_token.txt（把 PC 的 token 随 exe 一起分发）
        tok = os.environ.get('AQ_REMOTE_TOKEN', '').strip()
        if not tok:
            sidecar = os.path.join(os.path.dirname(os.path.abspath(sys.executable)), 'remote_token.txt') \
                if IS_FROZEN else os.path.join(AUTOQUANT_DIR, 'remote_token.txt')
            try:
                if os.path.exists(sidecar):
                    tok = open(sidecar, encoding='utf-8').read().strip()
            except Exception:
                tok = ''
        if not tok:
            tok = uuid.uuid4().hex[:16]
        with open(TOKEN_FILE, 'w') as f:
            f.write(tok)
    # 2026-09-26：服务启动时把上次残留的 queued/running 任务收尾（只跑一次）
    _mark_stale_tasks()


LOG_DIR = os.path.join(DATA_DIR, 'remote_logs')
_STALE_CHECKED = {'done': False}


def _log_path(tid: str) -> str:
    os.makedirs(LOG_DIR, exist_ok=True)
    return os.path.join(LOG_DIR, '%s.log' % tid)


def _mark_stale_tasks():
    """把上次进程残留的 queued/running 任务标记为 interrupted（只跑一次）。

    2026-09-26 排障（用户反馈「远程控制里的控件点了没反应」）：
    任务执行模型是「**HTTP 服务进程内的线程池 + Popen 子进程**」，而守护重启
    （bridge/datasvc 重启，我们本来就会重启）会把它们**全部杀掉**，
    状态却留在 remote_tasks.json 里永远是 `running` —— 用户在 APK 上看到
    「任务一直在跑」，自然以为控件没实现。实测 09-25 18:05 的 select.run
    卡了一整夜就是这个原因。

    同时清理 7 天前的任务日志。
    """
    if _STALE_CHECKED['done']:
        return
    _STALE_CHECKED['done'] = True
    try:
        tasks = _load_tasks()
    except Exception:                                    # noqa: BLE001
        return
    changed = 0
    for _tid, t in (tasks or {}).items():
        if isinstance(t, dict) and t.get('state') in ('queued', 'running'):
            t['state'] = 'interrupted'
            t['finished_at'] = datetime.now().isoformat()
            t['error'] = 'PC 端任务服务重启，任务已中断（请重新提交）'
            changed += 1
    if changed:
        _save_tasks(tasks)
        print('[remote] ⚠️ %d 个残留任务已标记为 interrupted（进程重启导致）' % changed)
    # 清理 7 天前的任务日志
    try:
        cutoff = time.time() - 7 * 86400
        for fn in glob.glob(os.path.join(LOG_DIR, '*.log')):
            if os.path.getmtime(fn) < cutoff:
                os.remove(fn)
    except Exception:                                    # noqa: BLE001
        pass


def _load_tasks() -> Dict:
    try:
        with open(TASKS_FILE, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}


def _save_tasks(tasks: Dict):
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(TASKS_FILE, 'w', encoding='utf-8') as f:
            json.dump(tasks, f, ensure_ascii=False, indent=1)
    except Exception:
        pass


def get_token() -> str:
    _ensure_files()
    try:
        with open(TOKEN_FILE) as f:
            return f.read().strip()
    except Exception:
        return ''


class RemoteControl:
    """任务队列与执行器。"""

    def __init__(self, logger=None, svc=None):
        self.logger = logger
        self.svc = svc
        _ensure_files()
        self.tasks: Dict = _load_tasks()
        self.lock = threading.RLock()
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='RemoteTask')
        self.running: Dict[str, subprocess.Popen] = {}

    # ── 任务 CRUD ──────────────────────────────────────────
    def submit(self, task_type: str, params: Dict = None, requester: str = 'apk') -> Dict:
        params = params or {}
        with self.lock:
            tid = uuid.uuid4().hex[:12]
            t = {
                'id': tid,
                'type': task_type,
                'name': TASK_TYPES.get(task_type, {}).get('name', task_type),
                'params': params,
                'state': 'queued',
                'progress': 0,
                'created_at': datetime.now().isoformat(),
                'started_at': None,
                'finished_at': None,
                'exit_code': None,
                'logs': [],
                'requester': requester,
                'error': None,
            }
            self.tasks[tid] = t
            _save_tasks(self.tasks)
        self.pool.submit(self._run, tid)
        try:
            if self.svc is not None:
                self.svc.post_apk_status("收到%s任务（命令到达）" % t['name'])
        except Exception:  # noqa: BLE001
            pass
        return {'ok': True, 'task_id': tid, 'task': self._public(t)}

    def get(self, tid: str) -> Optional[Dict]:
        with self.lock:
            t = self.tasks.get(tid)
            return self._public(t) if t else None

    def list(self, state: str = None, limit: int = 50) -> List[Dict]:
        with self.lock:
            items = [self._public(t) for t in self.tasks.values()]
        items.sort(key=lambda x: x.get('created_at', ''), reverse=True)
        if state:
            items = [i for i in items if i.get('state') == state]
        return items[:limit]

    def cancel(self, tid: str) -> Dict:
        with self.lock:
            t = self.tasks.get(tid)
            if not t:
                return {'ok': False, 'error': '任务不存在'}
            if t['state'] in ('queued', 'running'):
                proc = self.running.get(tid)
                if proc:
                    try:
                        proc.terminate()
                    except Exception:
                        pass
                t['state'] = 'cancelled'
                t['finished_at'] = datetime.now().isoformat()
                t['exit_code'] = -1
                _save_tasks(self.tasks)
                return {'ok': True}
            return {'ok': False, 'error': f'任务已结束({t["state"]})'}

    def logs(self, tid: str, cursor: int = 0) -> Dict:
        """任务日志：优先读**落盘文件**（进程重启后仍在），读不到回退内存数组。"""
        with self.lock:
            t = self.tasks.get(tid)
            if not t:
                return {'error': '任务不存在', 'logs': [], 'cursor': 0}
            state = t.get('state')
            mem = t.get('logs', [])
        lines: List[Dict] = []
        try:
            p = _log_path(tid)
            if os.path.exists(p):
                with open(p, encoding='utf-8', errors='replace') as f:
                    for raw in f:
                        raw = raw.rstrip('\n')
                        if not raw:
                            continue
                        if raw.startswith('[') and len(raw) > 9 and raw[9] == ']':
                            lines.append({'ts': raw[1:9], 'line': raw[10:].lstrip()})
                        else:
                            lines.append({'ts': '', 'line': raw})
        except OSError:
            lines = []
        if not lines:
            lines = mem
        return {'logs': lines[cursor:], 'cursor': len(lines), 'state': state}

    # ── 执行 ──────────────────────────────────────────────
    def _run(self, tid: str):
        with self.lock:
            t = self.tasks[tid]
            t['state'] = 'running'
            t['started_at'] = datetime.now().isoformat()
            self._append_log(tid, '任务启动')
            _save_tasks(self.tasks)
            try:
                if self.svc is not None:
                    self.svc.post_apk_status("执行%s任务（真正执行）" % t['name'])
            except Exception:  # noqa: BLE001
                pass
        try:
            cmd, cwd = self._build_cmd(t['type'], t.get('params') or {})
            if cmd is None:
                self._finish(tid, 1, error='该任务类型在 PC 端不可用（可能缺少 CodeBuddy CLI 或 adb 设备）')
                return
            self._append_log(tid, f'执行: {" ".join(cmd)}')
            proc = subprocess.Popen(
                cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding='utf-8', errors='replace',
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0,
            )
            with self.lock:
                self.running[tid] = proc
            for line in iter(proc.stdout.readline, ''):
                line = line.rstrip()
                if line:
                    self._append_log(tid, line)
            code = proc.wait()
            self._finish(tid, code)
        except Exception as e:
            self.logger.error(f"任务{tid}异常: {traceback.format_exc()}" if self.logger else f"任务{tid}异常: {e}")
            self._finish(tid, 1, error=str(e))
        finally:
            self._cleanup_param_files()

    def _cleanup_param_files(self):
        """清理 frozen 模式下残留的临时任务参数文件（保留当天最多10个）。"""
        try:
            files = sorted(glob.glob(os.path.join(DATA_DIR, '_aq_params_*.json')),
                           key=os.path.getmtime, reverse=True)
            for f in files[10:]:
                os.remove(f)
        except Exception:
            pass

    def _build_cmd(self, task_type: str, params: Dict):
        spec = TASK_TYPES.get(task_type)
        if spec:
            if task_type == 'adb.apk_refresh':
                return self._build_adb_cmd(params), AUTOQUANT_DIR
            if task_type in ('trade.close_all', 'trade.adjust'):
                pfile = self._dump_params(task_type, params)
                return [sys.executable,
                        os.path.join(SMALLTOOLS_DIR, 'live', 'live_trade_switch.py'),
                        '--guard-order', task_type, pfile], SMALLTOOLS_DIR
            if IS_FROZEN:
                # onefile exe：通过 --aq-task 让 exe 自身分发执行（模块在 _MEIPASS 内）
                pfile = self._dump_params(task_type, params)
                return [sys.executable, '--aq-task', task_type, pfile], AUTOQUANT_DIR
            return list(spec['cmd']), spec.get('cwd', SMALLTOOLS_DIR)
        if task_type in CUSTOM_CMD_TYPES:
            if IS_FROZEN:
                return None, None  # exe 精简模式不开放自定义命令
            cmd = (params.get('command') or '').strip()
            if not cmd:
                return None, None
            if task_type == 'codebuddy.prompt':
                cb = shutil.which('codebuddy')
                if not cb:
                    return None, None  # 未安装 CodeBuddy CLI
                prompt = params.get('prompt') or params.get('command')
                return [cb, 'run', prompt], PROJECT_DIR
            return cmd.split(' '), PROJECT_DIR
        return None, None

    def _dump_params(self, task_type: str, params: Dict) -> str:
        """frozen 模式把任务参数写入临时文件，供子进程(--aq-task)读取。"""
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            p = os.path.join(DATA_DIR, f'_aq_params_{uuid.uuid4().hex[:8]}.json')
            with open(p, 'w', encoding='utf-8') as f:
                json.dump({'task_type': task_type, 'params': params}, f, ensure_ascii=False)
            return p
        except Exception:
            return ''

    @staticmethod
    def _build_adb_cmd(params: Dict):
        """构造 adb 广播命令：触发手机 StockAnalysis 刷新/上传。

        2026-11-12 修：APK `CommandReceiver` 监听的是
        action=`com.chin.stockanalysis.CMD`、String extra 名=`command`；
        旧默认 action `com.chin.stockanalysis.action.REFRESH_DATA` + `-e cmd`，
        手机端根本收不到 → 「触发 APK 数据刷新」任务长期空转、日线不同步。
        command 可选 status/sync/upload/download/kline/refresh 等；
        --ez force true 对应 APK 的强制刷新分支。
        """
        params = params or {}
        broadcast = params.get('broadcast') or 'com.chin.stockanalysis.CMD'
        command = params.get('extra') or params.get('command') or 'refresh'
        base = ['adb', 'shell', 'am', 'broadcast', '-a', broadcast,
                '--es', 'command', str(command)]
        if params.get('force'):
            base += ['--ez', 'force', 'true']
        if params.get('code') and str(command) == 'kline':
            base += ['--es', 'code', str(params['code'])]
        return base

    # ── 辅助 ──────────────────────────────────────────────
    def _append_log(self, tid: str, line: str, max_len: int = 3000):
        """追加任务日志：**落盘**（data/remote_logs/{tid}.log）+ 内存保留尾部 max_len 条。

        2026-09-26 改动原因：原实现只在内存数组里攒，且每条日志都 `_save_tasks`
        全量重写 remote_tasks.json（任务多时卡）+ **进程一重启日志全丢**
        → 用户在 APK「日志」Tab 看不到任何输出，任务失败也没有原因可查。
        """
        rec = {'ts': datetime.now().strftime('%H:%M:%S'), 'line': line[:2000]}
        try:
            with open(_log_path(tid), 'a', encoding='utf-8') as f:
                f.write('[%s] %s\n' % (rec['ts'], rec['line']))
        except OSError:
            pass
        with self.lock:
            t = self.tasks.get(tid)
            if not t:
                return
            t.setdefault('logs', []).append(rec)
            if len(t['logs']) > max_len:
                t['logs'] = t['logs'][-max_len:]
        # 刻意不再每条日志都写 tasks.json：状态变更处（submit/_finish/cancel）已保存

    def _finish(self, tid: str, code: int, error: str = None):
        with self.lock:
            t = self.tasks.get(tid)
            if not t:
                return
            t['exit_code'] = code
            t['finished_at'] = datetime.now().isoformat()
            t['progress'] = 100
            t['state'] = 'success' if code == 0 else 'failed'
            t['error'] = error
            name = t.get('name', tid)
            self.running.pop(tid, None)
        try:
            if self.svc is not None:
                if code == 0:
                    self.svc.post_apk_status("✅ %s任务完成（结果见「任务/日志」Tab）" % name)
                else:
                    self.svc.post_apk_status("⚠️ %s任务失败：%s" % (name, (error or '未知错误')[:60]))
        except Exception:  # noqa: BLE001
            pass
        # 2026-12-28 修：原两行误缩进在 except 的 pass 之后成为死代码，
        # 导致 remote_tasks.json 里的状态永远停在 queued、日志也不落盘。
        self._append_log(tid, f"任务结束 exit_code={code}" + (f" error={error}" if error else ''))
        _save_tasks(self.tasks)

    @staticmethod
    def _public(t: Dict) -> Dict:
        return {
            'id': t.get('id'),
            'type': t.get('type'),
            'name': t.get('name'),
            'state': t.get('state'),
            'progress': t.get('progress'),
            'created_at': t.get('created_at'),
            'started_at': t.get('started_at'),
            'finished_at': t.get('finished_at'),
            'exit_code': t.get('exit_code'),
            'error': t.get('error'),
            'requester': t.get('requester'),
            'log_tail': [l['line'] for l in t.get('logs', [])[-5:]],
            'log_count': len(t.get('logs', [])),
        }
