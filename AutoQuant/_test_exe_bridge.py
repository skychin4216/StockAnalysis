# -*- coding: utf-8 -*-
"""临时：验证 exe 的 C/S + 消息桥（用后即删）"""
import json
import os
import sys
import time
import urllib.request
import urllib.error

BASE = 'http://127.0.0.1:8888'
DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'dist', 'data')
TOK_FILE = os.path.join(DATA_DIR, 'remote_token.txt')


def call(method, path, body=None, token=''):
    headers = {'X-Token': token}
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode('utf-8')
        headers['Content-Type'] = 'application/json'
    req = urllib.request.Request(f'{BASE}/{path}', method=method, headers=headers, data=data)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read().decode('utf-8'))
    except urllib.error.HTTPError as e:
        return {'_http': e.code, 'body': e.read().decode('utf-8', 'ignore')[:200]}


# 1. 首次触发（403 正常，同时生成 token 文件）
r0 = call('GET', 'remote/status', token='x')
print('1 首探(预期403):', r0.get('_http'), r0.get('body', '')[:60])
time.sleep(1)
token = ''
if os.path.exists(TOK_FILE):
    token = open(TOK_FILE, encoding='utf-8').read().strip()
print('2 token:', token[:12], '...' if len(token) > 12 else '')

# 2. remote/status
s = call('GET', 'remote/status', token=token)
print('3 remote/status ok:', s.get('ok'), '| server:', s.get('server'))

# 3. 消息桥：发消息
m = call('POST', 'remote/msg', {'content': 'exe测试消息：帮我做季度复盘', 'sender': 'apk'}, token)
print('4 发消息:', m)
assert m.get('ok')
mid = m['msg_id']

# 4. inbox 拉取
ib = call('GET', 'remote/msg/inbox?state=pending', token=token)
print('5 inbox count:', ib.get('count'), '| content:', ib['messages'][-1]['content'] if ib.get('messages') else None)

# 5. 回复
rep = call('POST', 'remote/msg/reply', {'msg_id': mid, 'content': '收到，正在执行季度复盘。'}, token)
print('6 回复:', rep)
assert rep.get('ok')

# 6. outbox 拉取
ob = call('GET', 'remote/msg?after=0', token=token)
print('7 outbox:', ob.get('total'), '条 | 最新:', ob['messages'][-1]['content'] if ob.get('messages') else None)
assert ob.get('messages')

# 7. 任务：提交 backtest.quarter
t = call('POST', 'task/submit', {'task_type': 'backtest.quarter', 'params': {}, 'requester': 'apk'}, token)
print('8 提交任务:', t.get('ok'), t.get('task_id'), t.get('error', ''))
if t.get('ok'):
    tid = t['task_id']
    for i in range(15):
        time.sleep(2)
        g = call('POST', 'task/get', {'id': tid}, token)
        st = g.get('state')
        print(f'   轮询{i}: state={st} exit={g.get("exit_code")}')
        if st in ('success', 'failed', 'cancelled'):
            tail = (g.get('log_tail') or [])
            print('   日志尾部:', tail[:3])
            break

print('\n[PASS] exe C/S + 消息桥验证完成')
