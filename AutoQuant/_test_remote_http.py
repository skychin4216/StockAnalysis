# -*- coding: utf-8 -*-
"""端到端测试：启动 data_service，走 HTTP 调用远程任务 API。"""
import json
import sys
import threading
import time
import urllib.request

sys.path.insert(0, '.')
from autoquant.data_service import DataService
from autoquant.remote_control import get_token

svc = DataService(host='127.0.0.1', port=8890)
svc.start()
time.sleep(1)

BASE = 'http://127.0.0.1:8890'
TOKEN = get_token()


def req(method, path, payload=None):
    data = json.dumps(payload).encode() if payload else None
    r = urllib.request.Request(BASE + path, data=data, method=method,
                               headers={'X-Token': TOKEN, 'Content-Type': 'application/json'})
    with urllib.request.urlopen(r, timeout=60) as resp:
        return json.loads(resp.read().decode('utf-8'))


# 1) 无 token 应被拒
try:
    r = urllib.request.Request(BASE + '/remote/status')
    urllib.request.urlopen(r, timeout=5)
    print('[FAIL] 无token未拒绝')
except Exception as e:
    print('[OK] 无token被拒:', type(e).__name__)

# 2) 带 token 状态
print('remote/status:', req('GET', '/remote/status'))

# 3) 提交 backtest.quarter
r = req('POST', '/task/submit', {'task_type': 'backtest.quarter', 'params': {}})
print('submit:', r['ok'], r.get('task_id'))
tid = r['task_id']

# 4) 轮询到结束
for _ in range(30):
    time.sleep(1)
    t = req('POST', '/task/get', {'id': tid})
    if t['state'] in ('success', 'failed', 'cancelled'):
        break
print('state:', t['state'], 'exit:', t['exit_code'])

# 5) 日志
logs = req('POST', '/task/logs', {'id': tid, 'cursor': 0})
print('logs count:', len(logs['logs']), '| last:', logs['logs'][-1])

# 6) 未知类型
print('unknown type:', req('POST', '/task/submit', {'task_type': 'bad.type'})['error'])

svc.stop()
print('ALL DONE')
