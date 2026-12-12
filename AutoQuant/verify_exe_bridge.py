# -*- coding: utf-8 -*-
"""exe C/S + 消息桥端到端冒烟验证（由 _test_exe_bridge.py 转正）

前置: 本机已启动 AutoQuant exe（默认监听 127.0.0.1:8888）。首次探测 403 时
      exe 会在 dist/data/remote_token.txt 生成握手 token（本脚本自动读取）。

覆盖链路:
  1. 首探握手（预期 403 → 生成 token）
  2. remote/status 状态查询
  3. remote/msg 发消息（APK → exe）
  4. remote/msg/inbox 拉取待处理消息
  5. remote/msg/reply 回复
  6. remote/msg outbox 拉取
  7. task/submit backtest.quarter + 轮询结果（--no-task 跳过）

用法:
    python verify_exe_bridge.py
    python verify_exe_bridge.py --base http://127.0.0.1:8888
    python verify_exe_bridge.py --no-task          # 跳过第 7 步任务轮询
退出码: 0 全部通过 / 1 任一步骤失败（消息桥是 APK↔exe 协同的关键链路）
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request


def call(base, method, path, body=None, token=''):
    headers = {'X-Token': token}
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode('utf-8')
        headers['Content-Type'] = 'application/json'
    req = urllib.request.Request(f'{base}/{path}', method=method, headers=headers, data=data)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read().decode('utf-8'))
    except urllib.error.HTTPError as e:
        return {'_http': e.code, 'body': e.read().decode('utf-8', 'ignore')[:200]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--base', default='http://127.0.0.1:8888')
    ap.add_argument('--no-task', action='store_true', help='跳过第 7 步 backtest.quarter 任务轮询')
    args = ap.parse_args()

    here = os.path.dirname(os.path.abspath(__file__))
    tok_file = os.path.join(here, 'dist', 'data', 'remote_token.txt')
    steps = []

    # 1. 首次触发（403 正常，同时生成 token 文件）
    r0 = call(args.base, 'GET', 'remote/status', token='x')
    ok = r0.get('_http') == 403
    steps.append((1, '首探握手(预期403)', ok, f"{r0.get('_http')} {r0.get('body', '')[:60]}"))
    time.sleep(1)
    token = ''
    if os.path.exists(tok_file):
        token = open(tok_file, encoding='utf-8').read().strip()
    steps.append((2, '读取 token', bool(token), token[:12] + '...' if len(token) > 12 else token))

    # 2. remote/status
    s = call(args.base, 'GET', 'remote/status', token=token)
    steps.append((3, 'remote/status', bool(s.get('ok')), f"server={s.get('server')}"))

    # 3. 消息桥：发消息
    m = call(args.base, 'POST', 'remote/msg',
             {'content': 'exe测试消息：帮我做季度复盘', 'sender': 'apk'}, token)
    ok = bool(m.get('ok'))
    mid = m.get('msg_id')
    steps.append((4, 'remote/msg 发消息', ok, f"msg_id={mid}"))

    # 4. inbox 拉取
    ib = call(args.base, 'GET', 'remote/msg/inbox?state=pending', token=token)
    content = ib['messages'][-1]['content'] if ib.get('messages') else None
    steps.append((5, 'inbox 拉取', bool(ib.get('count')), f"count={ib.get('count')} content={content}"))

    # 5. 回复
    rep = call(args.base, 'POST', 'remote/msg/reply',
               {'msg_id': mid, 'content': '收到，正在执行季度复盘。'}, token)
    steps.append((6, 'remote/msg 回复', bool(rep.get('ok')), ''))

    # 6. outbox 拉取
    ob = call(args.base, 'GET', 'remote/msg?after=0', token=token)
    latest = ob['messages'][-1]['content'] if ob.get('messages') else None
    steps.append((7, 'outbox 拉取', bool(ob.get('messages')), f"total={ob.get('total')} 最新={latest}"))

    # 7. 任务：提交 backtest.quarter
    task_ok = True
    if not args.no_task:
        t = call(args.base, 'POST', 'task/submit',
                 {'task_type': 'backtest.quarter', 'params': {}, 'requester': 'apk'}, token)
        if not t.get('ok'):
            steps.append((8, '提交 backtest.quarter', False, str(t.get('error', ''))))
            task_ok = False
        else:
            tid = t['task_id']
            state, exit_code = '', None
            for i in range(15):
                time.sleep(2)
                g = call(args.base, 'POST', 'task/get', {'id': tid}, token)
                state = g.get('state')
                exit_code = g.get('exit_code')
                print(f'   轮询{i}: state={state} exit={exit_code}')
                if state in ('success', 'failed', 'cancelled'):
                    tail = g.get('log_tail') or []
                    print('   日志尾部:', tail[:3])
                    break
            task_ok = state == 'success'
            steps.append((8, '任务 backtest.quarter', task_ok, f"state={state} exit={exit_code}"))

    failed = [st for st in steps if not st[2]]
    for no, name, ok, extra in steps:
        print(f"{'PASS' if ok else 'FAIL'}  {no}. {name}" + (f'  | {extra}' if extra else ''))
    print(f'\n[{"PASS" if not failed else "FAIL"}] exe C/S + 消息桥验证：{len(steps) - len(failed)}/{len(steps)} 通过')
    return 1 if failed or not task_ok else 0


if __name__ == '__main__':
    sys.exit(main())
