"""
AutoQuant 数据服务模块

提供跨进程数据共享服务，支持：
- 龙头股数据查询
- 板块配置查询
- 实时数据更新
- HTTP API接口
"""

import os
import sys
import json
import time
import threading
from datetime import datetime
from typing import Dict, List, Any, Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    from autoquant.logger import get_logger, setup_logger
    from autoquant.hot_sector_config import HOT_SECTOR_CONFIG, get_main_board_leaders, get_all_leaders
    from autoquant.dragon_filter import DragonStockFilter, StockFilterConfig
    from autoquant.remote_control import RemoteControl, get_token, TASK_TYPES, TASKS_FILE
except ImportError:
    from logger import get_logger, setup_logger
    from hot_sector_config import HOT_SECTOR_CONFIG, get_main_board_leaders, get_all_leaders
    from dragon_filter import DragonStockFilter, StockFilterConfig
    from remote_control import RemoteControl, get_token, TASK_TYPES, TASKS_FILE

# ★ 2026-09-13：局域网直连已废弃（见 docs/桥接中继设计.md）。
# HTTP 仅监听本机回环，供 relay_worker 中继调用；APK 走 COS 中继，不再填 IP、不要求同一 WiFi。
# 改回 0.0.0.0 会把 PC 端口暴露给整个局域网，请勿回退。
DEFAULT_HOST = '127.0.0.1'
DEFAULT_PORT = 8888


def _allowed_cors_origin(origin: str) -> str:
    """2026-11-11 安全收敛：CORS 不再通配 `*`。

    通配 `*` 会让任意网页在用户浏览器里跨域调用本机 8888 端口的
    task/submit（远程选股/交易任务）接口，属 CSRF 面。这里只允许本机
    调试页；需要额外来源时显式设 DATA_API_CORS_ORIGINS（逗号分隔）。
    """
    allow = [x.strip() for x in (
        os.environ.get('DATA_API_CORS_ORIGINS') or
        'http://127.0.0.1,http://localhost').split(',') if x.strip()]
    return origin if origin in allow else ''
if getattr(sys, 'frozen', False):
    # PyInstaller onefile：可写数据目录 = exe 同级/data（防止写入临时解压目录重启丢失）
    DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(sys.executable)), 'data')
else:
    DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'data')
CANDIDATES_FILE = os.path.join(DATA_DIR, 'candidates_quant.json')

# ── APK ↔ CodeBuddy 消息桥 ──
# inbox:  APK 发来的待 CodeBuddy 处理的消息
# outbox: CodeBuddy 回复给 APK 的消息
MSG_INBOX_FILE = os.path.join(DATA_DIR, 'cb_inbox.json')
MSG_OUTBOX_FILE = os.path.join(DATA_DIR, 'cb_outbox.json')


def _load_msgs(path: str) -> List[Dict]:
    try:
        if os.path.exists(path):
            with open(path, encoding='utf-8') as f:
                data = json.load(f)
                return data if isinstance(data, list) else []
    except Exception:
        pass
    return []


def _save_msgs(path: str, msgs: List[Dict]) -> None:
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(msgs, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except Exception:
        pass


class DataService:
    """AutoQuant数据服务"""
    
    def __init__(self, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT):
        self.host = host
        self.port = port
        self.is_running = False
        self.server_thread = None
        self.server = None
        self.logger = get_logger('DataService')
        self._cached_leaders = None
        self._cached_config = None
        self._cache_time = None
        self.start_time = None
        self.request_count = 0
        self.error_count = 0
        self._last_device_id = ''  # 最近已知 APK 设备 ID（PC 主动推状态用）
        self.remote = None  # RemoteControl 延迟初始化，仅当有远程任务请求时才启动

    def _ensure_remote(self):
        if self.remote is None:
            self.remote = RemoteControl(logger=self.logger, svc=self)
            self.logger.info("远程控制服务已初始化 (token 见 data/remote_token.txt)")
        return self.remote

    # ─────────────────────── APK ↔ CodeBuddy 消息桥 ───────────────────────

    def post_msg(self, content: str, sender: str = 'apk', device_id: str = None) -> Dict:
        """APK 发消息给 CodeBuddy：写入 inbox，返回消息 id。

        @param device_id ★ 2026-09-22 新增：**发消息的设备 ID**。
            多 APK 共用一台 PC 时必须有它 —— 否则所有设备共享同一个
            inbox/outbox，**A 手机会看到 B 手机的提问与 AI 回答**（串台 + 隐私泄露）。
            该字段会随 `reply_msg` 带到 outbox，供 APK 侧按设备过滤。
        """
        content = (content or '').strip()
        self._last_device_id = (device_id or '').strip() or self._last_device_id
        if not content:
            return {'ok': False, 'error': '消息内容为空'}
        if len(content) > 2000:
            content = content[:2000]
        import uuid
        msg_id = uuid.uuid4().hex[:12]
        inbox = _load_msgs(MSG_INBOX_FILE)
        inbox.append({
            'id': msg_id, 'ts': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'sender': sender, 'content': content, 'status': 'pending',
            'reply': None, 'reply_ts': None,
            'device_id': (device_id or '').strip() or None,
        })
        _save_msgs(MSG_INBOX_FILE, inbox)
        self.logger.info(f"收到来自APK的消息: {msg_id} ({content[:40]}...)")
        # ★ 2026-10-07：减仓决策关键词触发（发"减仓/trim/持仓建议/T计划"即推，零新增命令）
        self._maybe_trigger_trim(content)
        return {'ok': True, 'msg_id': msg_id, 'status': 'pending'}

    def _maybe_trigger_trim(self, content: str):
        """减仓决策关键词触发：命中即后台触发持仓减仓决策推送（零新增命令，发句话就推）。"""
        keys = ("减仓决策", "减仓", "trim", "持仓决策", "持仓建议", "t计划", "做t计划")
        low = (content or "").lower()
        if not any(k.lower() in low for k in keys):
            return
        now = time.time()
        if getattr(self, "_trim_last", 0) and now - self._trim_last < 300:
            return  # 5 分钟冷却防抖
        self._trim_last = now
        try:
            import subprocess, threading, sys
            root = os.path.dirname(os.path.dirname(
                os.path.dirname(os.path.abspath(__file__))))
            script = os.path.join(root, "smalltools", "_holdings_flow_daemon.py")
            threading.Thread(
                target=lambda: subprocess.Popen(
                    [sys.executable, script, "--trim"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=0x08000000 if sys.platform == "win32" else 0),
                daemon=True).start()
            self.logger.info("减仓决策关键词命中，已触发后台推送: %s" % content[:30])
        except Exception as e:  # noqa: BLE001
            self.logger.error("触发减仓决策推送失败: %s" % e)

    def get_inbox(self, state: str = 'pending', limit: int = 50) -> Dict:
        """CodeBuddy 侧拉取待处理消息（可指定状态过滤）。"""
        msgs = _load_msgs(MSG_INBOX_FILE)
        result = [m for m in msgs if m.get('status') == state]
        return {'ok': True, 'count': len(result), 'messages': result[-limit:]}

    def reply_msg(self, msg_id: str, content: str, detail: str = None) -> Dict:
        """CodeBuddy 回复消息：写入 outbox，inbox 消息标记 replied。

        ★ 2026-09-21「结论 vs 过程」分工（与 APK 四个 Tab 对齐）：
          - `content` = **结论**：一句话 + 结果，APK 放入「对话」Tab（一行、超长自动折叠）
          - `detail`  = **过程**：分步明细/耗时/被过滤掉的原因等，APK 放入「日志」Tab
        两者都可选填 detail；不填时若 content 本身是多行长文，APK 会自动把
        「对话」折叠成摘要、把完整原文转入「日志」。
        """
        content = (content or '').strip()
        if not content:
            return {'ok': False, 'error': '回复内容为空'}
        inbox = _load_msgs(MSG_INBOX_FILE)
        target = next((m for m in inbox if m.get('id') == msg_id), None)
        if target is not None:
            self._last_device_id = target.get('device_id') or self._last_device_id
        if target is None:
            return {'ok': False, 'error': f'消息不存在: {msg_id}'}
        target['status'] = 'replied'
        target['reply'] = content
        target['reply_ts'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        if detail:
            target['detail'] = detail
        _save_msgs(MSG_INBOX_FILE, inbox)
        import uuid
        outbox = _load_msgs(MSG_OUTBOX_FILE)
        entry = {
            'id': uuid.uuid4().hex[:12], 'ts': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'in_reply_to': msg_id, 'content': content,
            # ★ 归属设备：从提问消息带过来，APK 据此只拉自己的回复（多设备隔离）
            'device_id': target.get('device_id'),
        }
        if detail:
            entry['detail'] = detail
        outbox.append(entry)
        _save_msgs(MSG_OUTBOX_FILE, outbox)
        # ── 2026-09-28 ★「本地 outbox → COS」同步（补齐缺失的一环）──
        # APK 是从 COS `pc/outbox/{device}/` 拉回复的；此前 reply_msg 只写本地
        # cb_outbox.json，导致手机上只看到 relay_worker 的「已收到」占位（356B），
        # responder 真正生成的 AI 答案永远传不上去（用户反馈"点了读取没响应"）。
        try:
            self._push_outbox_cos(entry)
        except Exception as e:  # noqa: BLE001
            self.logger.warning("outbox→COS 同步失败（本地已存，不影响 PC 侧）: %s" % e)
        self.logger.info(f"CodeBuddy 已回复消息: {msg_id}"
                         + (f"（含过程明细 {len(detail.splitlines())} 行）" if detail else ""))
        return {'ok': True, 'msg_id': msg_id}

    def post_apk_status(self, text: str) -> Dict:
        """PC 主动推一条状态消息到 APK 对话 Tab（任务进度：命令到达/执行中/完成）。

        与 reply_msg 不同：不依赖某条具体用户消息，device_id 用最近已知值
        （单用户场景足够；多设备请走 reply_msg 绑定具体消息）。
        """
        text = (text or '').strip()
        if not text:
            return {'ok': False, 'error': 'empty'}
        import uuid
        dev = (self._last_device_id or '').strip()
        try:
            outbox = _load_msgs(MSG_OUTBOX_FILE)
            entry = {
                'id': uuid.uuid4().hex[:12],
                'ts': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                'in_reply_to': '',
                'content': text,
                'device_id': dev,
                'kind': 'status',
            }
            outbox.append(entry)
            _save_msgs(MSG_OUTBOX_FILE, outbox)
            try:
                self._push_outbox_cos(entry)
            except Exception as e:  # noqa: BLE001
                self.logger.warning("outbox->COS 同步失败（本地已存）: %s" % e)
            self.logger.info("PC 状态推送: %s" % text[:80])
            return {'ok': True}
        except Exception as e:  # noqa: BLE001
            self.logger.warning("post_apk_status 失败: %s" % e)
            return {'ok': False, 'error': str(e)}

    def _push_outbox_cos(self, entry: Dict) -> None:
        """把一条本地 outbox 回复同步到 COS（pc/outbox/{device}/），供 APK 拉取。

        2026-09-28：补齐「本地 outbox → COS」缺失环节。信封与 relay_worker 的 resp
        同构（kind=resp / method=msg.reply），APK 侧无需改动即可拉到。

        失败只记 warning —— 本地 cb_outbox.json 已落盘，PC 侧（GUI/日志）不受影响。
        """
        dev = (entry.get("device_id") or "").strip()
        if not dev:
            return
        try:
            try:
                from autoquant.cos_relay import (  # type: ignore
                    load_cfg, device_token, make_envelope, send_msg)
            except ImportError:
                from cos_relay import (  # type: ignore
                    load_cfg, device_token, make_envelope, send_msg)
        except Exception:  # noqa: BLE001
            return
        cfg = load_cfg()
        if not cfg or not cfg.get("secret_key"):
            return
        token = device_token(cfg["secret_key"])
        env = make_envelope(
            "resp", "msg.reply", device_id=dev,
            seq=max(int(time.time()), 1),
            reply_to=entry.get("in_reply_to") or "",
            ok=True,
            data={"content": entry.get("content") or "",
                  "detail": entry.get("detail") or "",
                  "id": entry.get("id") or "",
                  "ts": entry.get("ts") or ""},
            err=None)
        send_msg(cfg, token, "pc/outbox", env)

    def done_msg(self, msg_id: str) -> Dict:
        """CodeBuddy 标记消息已处理（无回复，如只是执行任务）。"""
        inbox = _load_msgs(MSG_INBOX_FILE)
        target = next((m for m in inbox if m.get('id') == msg_id), None)
        if target is None:
            return {'ok': False, 'error': f'消息不存在: {msg_id}'}
        target['status'] = 'done'
        _save_msgs(MSG_INBOX_FILE, inbox)
        return {'ok': True, 'msg_id': msg_id}

    # ───────────────────────── 交易风控闸门（2026-09-26）─────────────────────────
    def _guard(self):
        """懒加载 smalltools/_trade_guard.py（单一事实源 data/trade_guard.json）。"""
        try:
            import _trade_guard as g                            # noqa: PLC0415
            return g
        except Exception:                                        # noqa: BLE001
            import sys as _sys
            here = os.path.dirname(os.path.abspath(__file__))
            small = os.path.join(os.path.dirname(os.path.dirname(here)), 'smalltools')
            if small not in _sys.path:
                _sys.path.insert(0, small)
            import _trade_guard as g                            # noqa: PLC0415
            return g

    def get_guard(self) -> Dict:
        """读取风控闸门（手机「远程」面板显示用）。"""
        try:
            return {'ok': True, 'guard': self._guard().load()}
        except Exception as e:                                   # noqa: BLE001
            return {'ok': False, 'error': '读取风控闸门失败: %s' % e}

    def set_guard(self, patch: Dict) -> Dict:
        """局部更新风控闸门（开关 / 单笔股数 / 单价上限 / 每日笔数…），返回新值。"""
        try:
            cfg = self._guard().update(patch or {}, by='apk')
            self.logger.info('交易风控闸门已更新(来自APK): %s' % cfg)
            return {'ok': True, 'guard': cfg}
        except Exception as e:                                   # noqa: BLE001
            return {'ok': False, 'error': '写入风控闸门失败: %s' % e}

    # ───────────────────────── 实盘三闸（2026-11-20，手机紧急停手）─────────────────────────
    @staticmethod
    def _live_switch():
        import sys as _sys
        here = os.path.dirname(os.path.abspath(__file__))
        small = os.path.join(os.path.dirname(os.path.dirname(here)), 'smalltools')
        if small not in _sys.path:
            _sys.path.insert(0, small)
        import _live_trade_switch as lts                        # noqa: PLC0415
        return lts

    def get_gates(self) -> Dict:
        """读实盘三闸状态（手机远程页显示用）。"""
        try:
            return {'ok': True, 'gates': self._live_switch().status()}
        except Exception as e:                                   # noqa: BLE001
            return {'ok': False, 'error': '读取实盘闸失败: %s' % e}

    def set_gates(self, patch: Dict, by: str = 'apk') -> Dict:
        """写实盘闸（手机远程页紧急停手/开启）。拒绝无效键，写后返回状态。"""
        try:
            lts = self._live_switch()
            lts.set_flags(patch or {})
            st = lts.status()
            self.logger.info('实盘闸已更新(by=%s): effective=%s' % (by, st.get('effective')))
            return {'ok': True, 'gates': st}
        except Exception as e:                                   # noqa: BLE001
            return {'ok': False, 'error': '写入实盘闸失败: %s' % e}

    def get_outbox(self, after: int = 0, limit: int = 50, device_id: str = None) -> Dict:
        """APK 拉取 CodeBuddy 回复：after 为已读的最后一条序号(0 起)。

        @param device_id ★ 2026-09-22 新增：只返回**该设备**（或广播）的回复。
            - 传 device_id → 只返回 `device_id` 匹配的消息
            - 不传 → 返回全部（**保持旧行为**，避免破坏现有单设备调用）

            多 APK 场景每台手机必须传自己的 deviceId，否则会看到别的手机
            的问答（串台）。
        """
        outbox = _load_msgs(MSG_OUTBOX_FILE)
        total = len(outbox)
        dev = (device_id or '').strip() or None
        messages = []
        for i, m in enumerate(outbox):
            if i < after:
                continue
            # 未指定设备 → 全量；指定了 → 只匹配该设备（None 视为广播，不投给具体设备）
            if dev is not None and (m.get('device_id') or None) != dev:
                continue
            messages.append(dict(m, seq=i + 1))
        return {'ok': True, 'after': max(after, total), 'total': total,
                'messages': messages[-limit:]}
    
    def _load_config(self):
        self._cached_config = HOT_SECTOR_CONFIG
        self._cached_leaders = get_main_board_leaders()
        self._cache_time = datetime.now()
        self.logger.info(f"配置数据加载完成: {len(self._cached_leaders)} 只龙头股")
    
    def _get_cached_data(self):
        if self._cached_leaders is None or (datetime.now() - self._cache_time).seconds > 300:
            self._load_config()
        return self._cached_leaders, self._cached_config
    
    def get_all_sectors(self) -> List[str]:
        _, config = self._get_cached_data()
        return list(config.keys())
    
    def get_sector_info(self, sector_name: str) -> Optional[Dict]:
        _, config = self._get_cached_data()
        return config.get(sector_name)
    
    def get_sub_sectors(self, sector_name: str) -> Optional[List[str]]:
        sector_info = self.get_sector_info(sector_name)
        if sector_info and 'sub_sectors' in sector_info:
            return list(sector_info['sub_sectors'].keys())
        return None
    
    def get_sub_sector_leaders(self, sector_name: str, sub_sector_name: str) -> Optional[Dict]:
        sector_info = self.get_sector_info(sector_name)
        if sector_info and 'sub_sectors' in sector_info:
            sub_sectors = sector_info['sub_sectors']
            if sub_sector_name in sub_sectors:
                return sub_sectors[sub_sector_name].get('leaders', {})
        return None
    
    def get_main_board_leaders(self) -> Dict:
        leaders, _ = self._get_cached_data()
        return leaders
    
    def get_all_leaders(self) -> Dict:
        return get_all_leaders()
    
    def run_dragon_filter(self, main_board_only: bool = True) -> Dict:
        try:
            config = StockFilterConfig(main_board_only=main_board_only)
            dragon_filter = DragonStockFilter(config=config)
            stocks, stats = dragon_filter.run_full_filter()
            
            result = {
                'success': True,
                'stocks': [{
                    'symbol': stock.symbol,
                    'name': stock.name,
                    'market_cap': stock.market_cap,
                    'roe': stock.roe,
                    'pe': stock.pe,
                    'pb': stock.pb,
                    'revenue_growth': stock.revenue_growth,
                    'net_profit_growth': stock.net_profit_growth,
                    'debt_ratio': stock.debt_ratio,
                    'score': stock.score
                } for stock in stocks],
                'stats': stats,
                'count': len(stocks)
            }
            self.logger.info(f"龙头股筛选完成: {len(stocks)} 只")
            return result
        except Exception as e:
            self.logger.error(f"龙头股筛选失败: {str(e)}", exc_info=True)
            return {'success': False, 'error': str(e)}
    
    def run_rotation_engine(self) -> Dict:
        """调用 smalltools 板块动量轮动引擎, 返回轮动板块清单。"""
        try:
            smalltools = os.path.join(
                os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                '..', 'smalltools')
            sys.path.insert(0, os.path.abspath(smalltools))
            import _rotation_engine as reng
            cache = reng.load_cache()
            industry = reng.build_industry()
            all_dates = sorted({s['date'] for ent in cache.values()
                                for s in ent.get('snaps', [])})
            asof = all_dates[-1] if all_dates else None
            rows = reng.rotate(cache, asof, industry, top=10)
            return {'asof': asof, 'rotation': rows}
        except Exception as e:
            self.logger.error(f"轮动引擎调用失败: {str(e)}", exc_info=True)
            return {'error': f'轮动引擎调用失败: {str(e)}', 'rotation': []}

    def get_service_status(self) -> Dict:
        leaders, _ = self._get_cached_data()
        return {
            'is_running': self.is_running,
            'start_time': self.start_time.isoformat() if self.start_time else None,
            'current_time': datetime.now().isoformat(),
            'request_count': self.request_count,
            'error_count': self.error_count,
            'leader_count': len(leaders),
            'sector_count': len(HOT_SECTOR_CONFIG),
            'cache_time': self._cache_time.isoformat() if self._cache_time else None,
            'candidates_exists': os.path.exists(CANDIDATES_FILE),
            'candidates_mtime': os.path.getmtime(CANDIDATES_FILE) if os.path.exists(CANDIDATES_FILE) else None,
        }
    
    def start(self):
        if self.is_running:
            self.logger.warning("服务已在运行中")
            return
        
        self.is_running = True
        self.start_time = datetime.now()
        self._load_config()
        
        # 在新线程中启动HTTP服务
        self.server_thread = threading.Thread(target=self._run_http_server, daemon=True)
        self.server_thread.start()
        
        self.logger.info(f"数据服务启动成功: http://{self.host}:{self.port}（仅本机，不对局域网开放）")
        self.logger.info(
            "APK↔PC 通道: 联网中继(COS)，APK 无需填 IP/token；"
            "请另起 python -m autoquant.relay_worker 作为中继守护")
        try:
            self.logger.info(f"远程 Token: {get_token()}")
        except Exception:
            pass
    
    def stop(self):
        self.is_running = False
        if self.server:
            self.server.shutdown()
        if self.server_thread:
            self.server_thread.join(timeout=5)
        self.logger.info("数据服务已停止")
    
    def _run_http_server(self):
        """运行HTTP服务器"""
        try:
            from http.server import HTTPServer, BaseHTTPRequestHandler
            import urllib.parse
            
            service = self
            
            class RequestHandler(BaseHTTPRequestHandler):
                def do_GET(self):
                    service.request_count += 1
                    try:
                        parsed = urllib.parse.urlparse(self.path)
                        path = parsed.path.lstrip('/')
                        params = urllib.parse.parse_qs(parsed.query)

                        # 远程控制 API 鉴权（GET 只读端点）
                        if path.startswith('task/') or path.startswith('remote'):
                            if self.headers.get('X-Token', '') != get_token():
                                self.send_response(403)
                                self.send_header('Content-Type', 'application/json; charset=utf-8')
                                self.end_headers()
                                self.wfile.write(b'{"error":"unauthorized"}')
                                return

                        response = self._handle_request(path, params)
                        
                        self.send_response(200)
                        self.send_header('Content-Type', 'application/json; charset=utf-8')
                        _cors = _allowed_cors_origin(self.headers.get('Origin') or '')
                        if _cors:
                            self.send_header('Access-Control-Allow-Origin', _cors)
                            self.send_header('Vary', 'Origin')
                        self.end_headers()
                        self.wfile.write(json.dumps(response, ensure_ascii=False).encode('utf-8'))
                        
                    except Exception as e:
                        service.error_count += 1
                        service.logger.error(f"HTTP请求处理失败: {str(e)}", exc_info=True)
                        self.send_error(500, str(e))

                def do_POST(self):
                    service.request_count += 1
                    try:
                        parsed = urllib.parse.urlparse(self.path)
                        path = parsed.path.lstrip('/')
                        # 远程控制 API 鉴权
                        if path.startswith('task/') or path.startswith('remote'):
                            expect = get_token()
                            if expect and self.headers.get('X-Token', '') != expect:
                                self._write_json({'ok': False, 'error': 'unauthorized'}, 403)
                                return
                        # 读取 JSON body
                        length = int(self.headers.get('Content-Length', 0))
                        body = b''
                        if length > 0:
                            body = self.rfile.read(length)
                        payload = json.loads(body.decode('utf-8')) if body else {}
                        response = self._handle_post(path, payload)
                        self._write_json(response)
                    except Exception as e:
                        service.error_count += 1
                        service.logger.error(f"POST请求处理失败: {str(e)}", exc_info=True)
                        self._write_json({'ok': False, 'error': str(e)}, 500)

                def _write_json(self, obj, code=200):
                    self.send_response(code)
                    self.send_header('Content-Type', 'application/json; charset=utf-8')
                    _cors = _allowed_cors_origin(self.headers.get('Origin') or '')
                    if _cors:
                        self.send_header('Access-Control-Allow-Origin', _cors)
                        self.send_header('Vary', 'Origin')
                    self.end_headers()
                    self.wfile.write(json.dumps(obj, ensure_ascii=False).encode('utf-8'))

                def _handle_post(self, path: str, payload: Dict) -> Dict:
                    remote = service._ensure_remote()
                    if path == 'task/submit':
                        task_type = payload.get('task_type') or payload.get('type')
                        params = payload.get('params') or {}
                        if not task_type:
                            return {'ok': False, 'error': '缺少 task_type'}
                        if task_type not in TASK_TYPES and task_type not in ('codebuddy.prompt', 'shell.cmd'):
                            return {'ok': False, 'error': f'未知任务类型: {task_type}', 'available': list(TASK_TYPES.keys())}
                        dev = (payload.get('device_id') or '').strip()
                        if dev:
                            self._last_device_id = dev
                        return remote.submit(task_type, params, requester=payload.get('requester', 'apk'))
                    if path == 'task/cancel':
                        return remote.cancel(payload.get('id', ''))
                    if path == 'task/get':
                        t = remote.get(payload.get('id', ''))
                        return t if t else {'ok': False, 'error': '任务不存在'}
                    if path == 'task/list':
                        return {'tasks': remote.list(payload.get('state'), payload.get('limit', 50))}
                    if path == 'task/logs':
                        return remote.logs(payload.get('id', ''), payload.get('cursor', 0))
                    if path == 'remote/msg':
                        # ★ 2026-09-22：透传 device_id（多 APK 隔离的依据）
                        return service.post_msg(payload.get('content'),
                                                payload.get('sender', 'apk'),
                                                payload.get('device_id'))
                    if path == 'remote/msg/reply':
                        return service.reply_msg(
                            payload.get('msg_id', ''), payload.get('content'),
                            payload.get('detail'))   # detail=过程明细，APK 侧进「日志」Tab
                    if path == 'remote/msg/done':
                        return service.done_msg(payload.get('msg_id', ''))
                    if path == 'guard/set':
                        # 交易风控闸门写入（2026-09-26）：手机改开关/股数/单价上限
                        return service.set_guard(payload)
                    if path == 'gate/set':
                        # 实盘三闸写入（2026-11-20）：手机远程紧急停手/开启
                        return service.set_gates(payload)
                    return {'ok': False, 'error': f'未知POST路径: {path}'}
                
                def _handle_request(self, path: str, params: Dict) -> Dict:
                    handlers = {
                        'health': self._handle_health,
                        'status': self._handle_status,
                        'sectors': self._handle_sectors,
                        'sector': self._handle_sector,
                        'subsectors': self._handle_subsectors,
                        'leaders': self._handle_leaders,
                        'filter': self._handle_filter,
                        'all_leaders': self._handle_all_leaders,
                        'candidates': self._handle_candidates,
                        'rotation': self._handle_rotation,
                        'push': self._handle_push,
                        'etf_live': self._handle_etf_live,
                    }
                    
                    # 交易风控闸门（2026-09-26）——独立只读端点。
                    # ⚠️ 必须放在下面 `task/|remote` 守卫**之外**：guard 不匹配那两个前缀，
                    #    放进去会直接落到 handlers → 返回「未知路径: guard」（踩过一次）
                    if path == 'guard':
                        return service.get_guard()
                    if path == 'gate':
                        return service.get_gates()

                    # 远程任务查询类端点（GET 只读，do_GET 已做鉴权）
                    if path.startswith('task/') or path.startswith('remote'):
                        remote = service._ensure_remote()
                        if path == 'task/get':
                            t = remote.get(params.get('id', [''])[0])
                            return t if t else {'ok': False, 'error': '任务不存在'}
                        if path == 'task/list':
                            return {'tasks': remote.list(params.get('state', [None])[0])}
                        if path == 'task/logs':
                            return remote.logs(params.get('id', [''])[0], int(params.get('cursor', ['0'])[0]))
                        if path == 'task/types':
                            return {'types': [{'id': k, 'name': v['name'], 'desc': v['desc'], 'long_running': v.get('long_running', False)} for k, v in TASK_TYPES.items()]}
                        if path == 'remote/status':
                            return {
                                'ok': True, 'server': 'AutoQuant Remote Control',
                                'token': get_token(), 'tasks_dir': TASKS_FILE,
                                'running': service.request_count,
                            }
                        if path == 'remote/msg':
                            # ★ 2026-09-22：按 device_id 过滤，只回本机（或广播）的回复
                            dev = (params.get('device_id', [None])[0] if 'device_id' in params else None)
                            return service.get_outbox(int(params.get('after', ['0'])[0]),
                                                      device_id=dev)
                        if path == 'remote/msg/inbox':
                            return service.get_inbox(
                                params.get('state', ['pending'])[0],
                                int(params.get('limit', ['50'])[0]))
                    handler = handlers.get(path)
                    if handler:
                        return handler(params)
                    else:
                        return {'error': f'未知路径: {path}', 'available': list(handlers.keys())}

                def _handle_candidates(self, params: Dict) -> Dict:
                    """返回 smalltools 发布的最新 PC 候选清单(candidates_quant.json)。"""
                    try:
                        if not os.path.exists(CANDIDATES_FILE):
                            return {'error': '候选文件不存在',
                                    'hint': '请先在 PC 端运行 smalltools/_publish_candidates.py'}
                        mtime = os.path.getmtime(CANDIDATES_FILE)
                        with open(CANDIDATES_FILE, encoding='utf-8') as f:
                            data = json.load(f)
                        data['_file_mtime'] = mtime
                        return data
                    except Exception as e:
                        service.error_count += 1
                        return {'error': f'读取候选文件失败: {str(e)}'}

                def _handle_etf_live(self, params: Dict) -> Dict:
                    """返回 ETF 低位选股名单(smalltools/data/_etf_live_picks.json, _etf_buy.py --live 生成)。"""
                    try:
                        p = os.path.abspath(os.path.join(
                            os.path.dirname(os.path.dirname(os.path.dirname(
                                os.path.abspath(__file__)))),  # AutoQuant/autoquant/__file__ → 仓库根
                            'smalltools', 'data', '_etf_live_picks.json'))
                        if not os.path.exists(p):
                            return {'error': 'ETF 名单未生成',
                                    'hint': '请在 PC 端运行: python smalltools/_etf_buy.py --live'}
                        mtime = os.path.getmtime(p)
                        with open(p, encoding='utf-8') as f:
                            data = json.load(f)
                        data['_file_mtime'] = mtime
                        return data
                    except Exception as e:  # noqa: BLE001
                        service.error_count += 1
                        return {'error': f'读取 ETF 名单失败: {e}'}

                def _handle_rotation(self, params: Dict) -> Dict:
                    """返回候选清单中的板块轮动(rotation)字段, 无则返回轮动引擎实时结果。"""
                    try:
                        if os.path.exists(CANDIDATES_FILE):
                            with open(CANDIDATES_FILE, encoding='utf-8') as f:
                                data = json.load(f)
                            if data.get('rotation'):
                                return {'asof': data.get('asof'), 'rotation': data['rotation']}
                        # 兜底:调用轮动引擎
                        return service.run_rotation_engine()
                    except Exception as e:
                        service.error_count += 1
                        return {'error': f'读取轮动数据失败: {str(e)}'}

                def _handle_push(self, params: Dict) -> Dict:
                    """长轮询:客户端传入 since(mtime), 若候选文件已更新则返回新数据, 否则 30s 内返回空。"""
                    try:
                        since = float(params.get('since', ['0'])[0])
                        deadline = time.time() + 30
                        while time.time() < deadline:
                            if os.path.exists(CANDIDATES_FILE):
                                mtime = os.path.getmtime(CANDIDATES_FILE)
                                if mtime > since:
                                    with open(CANDIDATES_FILE, encoding='utf-8') as f:
                                        data = json.load(f)
                                    data['_file_mtime'] = mtime
                                    data['_pushed'] = True
                                    return data
                            time.sleep(2)
                        return {'_pushed': False, '_file_mtime': os.path.getmtime(CANDIDATES_FILE) if os.path.exists(CANDIDATES_FILE) else 0}
                    except Exception as e:
                        service.error_count += 1
                        return {'error': f'长轮询失败: {str(e)}'}
                
                def _handle_health(self, params: Dict) -> Dict:
                    return {'status': 'ok', 'service': 'AutoQuant Data Service'}
                
                def _handle_status(self, params: Dict) -> Dict:
                    return service.get_service_status()
                
                def _handle_sectors(self, params: Dict) -> Dict:
                    return {'sectors': service.get_all_sectors()}
                
                def _handle_sector(self, params: Dict) -> Dict:
                    sector_name = params.get('name', [None])[0]
                    if sector_name:
                        info = service.get_sector_info(sector_name)
                        if info:
                            return {'sector': sector_name, 'info': info}
                        else:
                            return {'error': f'板块不存在: {sector_name}'}
                    else:
                        return {'error': '缺少参数: name'}
                
                def _handle_subsectors(self, params: Dict) -> Dict:
                    sector_name = params.get('sector', [None])[0]
                    if sector_name:
                        subsectors = service.get_sub_sectors(sector_name)
                        if subsectors:
                            return {'sector': sector_name, 'subsectors': subsectors}
                        else:
                            return {'error': f'板块不存在或无子板块: {sector_name}'}
                    else:
                        return {'error': '缺少参数: sector'}
                
                def _handle_leaders(self, params: Dict) -> Dict:
                    sector_name = params.get('sector', [None])[0]
                    sub_sector = params.get('sub_sector', [None])[0]
                    main_board_only = params.get('main_board', ['true'])[0].lower() == 'true'
                    
                    if sector_name and sub_sector:
                        leaders = service.get_sub_sector_leaders(sector_name, sub_sector)
                        if leaders:
                            return {'sector': sector_name, 'sub_sector': sub_sector, 'leaders': leaders}
                        else:
                            return {'error': f'子板块不存在: {sector_name}/{sub_sector}'}
                    else:
                        leaders = service.get_main_board_leaders() if main_board_only else service.get_all_leaders()
                        return {'main_board_only': main_board_only, 'count': len(leaders), 'leaders': leaders}
                
                def _handle_all_leaders(self, params: Dict) -> Dict:
                    leaders = service.get_all_leaders()
                    return {'count': len(leaders), 'leaders': leaders}
                
                def _handle_filter(self, params: Dict) -> Dict:
                    main_board_only = params.get('main_board', ['true'])[0].lower() == 'true'
                    return service.run_dragon_filter(main_board_only)
                
                def log_message(self, format, *args):
                    pass
            
            from http.server import ThreadingHTTPServer
            self.server = ThreadingHTTPServer((self.host, self.port), RequestHandler)
            self.server.daemon_threads = True
            self.server.serve_forever()
                
        except Exception as e:
            self.error_count += 1
            self.logger.error(f"HTTP服务器启动失败: {str(e)}", exc_info=True)
            self.is_running = False


class DataServiceClient:
    """数据服务客户端"""
    
    def __init__(self, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT):
        self.host = host
        self.port = port
        self.base_url = f"http://{host}:{port}"
        self.logger = get_logger('DataServiceClient')
    
    def _request(self, path: str, params: Dict = None) -> Optional[Dict]:
        try:
            import urllib.request
            import urllib.parse
            
            url = f"{self.base_url}/{path}"
            if params:
                url += '?' + urllib.parse.urlencode(params)
            
            req = urllib.request.Request(url, headers={'Accept': 'application/json'})
            with urllib.request.urlopen(req, timeout=10) as response:
                data = response.read().decode('utf-8')
                return json.loads(data)
        except Exception as e:
            self.logger.error(f"请求失败 {url}: {str(e)}")
            return None
    
    def is_service_running(self) -> bool:
        result = self._request('health')
        return result is not None and result.get('status') == 'ok'
    
    def get_status(self) -> Optional[Dict]:
        return self._request('status')
    
    def get_sectors(self) -> Optional[List[str]]:
        result = self._request('sectors')
        return result.get('sectors') if result else None
    
    def get_sector_info(self, sector_name: str) -> Optional[Dict]:
        return self._request('sector', {'name': sector_name})
    
    def get_subsectors(self, sector_name: str) -> Optional[List[str]]:
        result = self._request('subsectors', {'sector': sector_name})
        return result.get('subsectors') if result else None
    
    def get_leaders(self, sector_name: str = None, sub_sector: str = None, main_board_only: bool = True) -> Optional[Dict]:
        params = {'main_board': 'true' if main_board_only else 'false'}
        if sector_name:
            params['sector'] = sector_name
        if sub_sector:
            params['sub_sector'] = sub_sector
        return self._request('leaders', params)
    
    def run_filter(self, main_board_only: bool = True) -> Optional[Dict]:
        return self._request('filter', {'main_board': 'true' if main_board_only else 'false'})

    def get_candidates(self) -> Optional[Dict]:
        """获取 PC 候选清单(candidates_quant.json)"""
        return self._request('candidates')

    def get_rotation(self) -> Optional[Dict]:
        """获取板块轮动清单"""
        return self._request('rotation')

    def wait_candidates(self, since: float = 0, timeout: int = 30) -> Optional[Dict]:
        """长轮询: 候选文件在 since 之后有更新则立即返回, 否则阻塞至 timeout 秒"""
        return self._request('push', {'since': str(since), 'timeout': str(timeout)})


def main():
    setup_logger(log_level='DEBUG')
    
    service = DataService()
    service.start()
    
    print(f"\nAutoQuant 数据服务已启动")
    print(f"服务地址: http://{service.host}:{service.port}")
    print("API端点:")
    print("  /health          - 健康检查")
    print("  /status          - 服务状态")
    print("  /sectors         - 获取所有板块")
    print("  /sector?name=XXX - 获取板块详情")
    print("  /subsectors?sector=XXX - 获取子板块")
    print("  /leaders         - 获取龙头股")
    print("  /filter          - 执行龙头股筛选")
    print("\n按 Ctrl+C 停止服务")
    
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        service.stop()
        print("\n服务已停止")


if __name__ == '__main__':
    main()