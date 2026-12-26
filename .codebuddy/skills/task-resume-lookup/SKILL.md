---
name: task-resume-lookup
description: 切换账户/新开对话后查找历史未完成任务。当用户说「上一个账户/会话还有任务没完成」「继续历史未完成任务」「切换账户后怎么找回未完成任务」「刚 sky.chin 还有任务没完成」等时使用。
---

# 跨账户/跨会话查找历史未完成任务

CodeBuddy 的任务清单与会话日志存放在**本机 OS 用户目录**下，不与登录账户绑定；同一台机器换账户登录仍可读。

## 位置（Windows，本机用户 sky1c）
- 项目会话日志：`C:/Users/sky1c/.codebuddy/projects/e-Android-StockAnalysis/<sessionId>.jsonl`
- 每个会话的任务板：`C:/Users/sky1c/.codebuddy/tasks/<sessionId>/<序号>.json`
  - 字段：`subject` / `description` / `status`(`completed|pending|in_progress`) / `updatedAt`
- 会话附件/回滚目录：同项目目录下 `<sessionId>\`、`<sessionId>.file-rollback.ndjson`
- 当前会话可在环境变量/日志中确认自己的 sessionId；查找历史时**排除当前 sessionId**，按 mtime 倒序。

## 推荐步骤（只读，先查再做）
1. 列最近会话（排除当前）：
   ```bash
   ls -lt ~/.codebuddy/projects/e-Android-StockAnalysis/*.jsonl | head -10
   ```
2. 扫所有历史任务板，列出 `status != completed` 的条目（附 sessionId/subject/description）：
   ```bash
   python - <<'PY'
   import glob,json,os
   base=os.path.expandvars(r'%USERPROFILE%\.codebuddy\tasks')
   for d in sorted(glob.glob(base+r'\*'), key=os.path.getmtime, reverse=True):
       if not os.path.isdir(d): continue
       for p in sorted(glob.glob(d+r'\*.json')):
           try: t=json.load(open(p,encoding='utf-8'))
           except Exception: continue
           if t.get('status')!='completed':
               print(os.path.basename(d), t.get('id'), t.get('status'), t.get('subject'), '|', t.get('description','')[:160])
   PY
   ```
3. 最近会话里的**最后一条用户消息**往往就是遗留需求（任务板可能没来得及建）：
   ```bash
   python - <<'PY'
   import glob,json,os
   files=sorted(glob.glob(os.path.expanduser('~/.codebuddy/projects/e-Android-StockAnalysis/*.jsonl')), key=os.path.getmtime, reverse=True)
   for f in files[:5]:
       last=[]
       for ln in open(f,encoding='utf-8',errors='ignore'):
           try:
               o=json.loads(ln)
           except Exception: continue
           if o.get('role')=='user' or o.get('type')=='user':
               c=o.get('content')
               if isinstance(c,list): c=' '.join(x.get('text','') for x in c if isinstance(x,dict))
               if c and str(c).strip(): last.append(str(c)[:300])
       print('==',os.path.basename(f), os.path.getmtime(f)); print(' last_user:', last[-1] if last else '')
   PY
   ```
4. 与仓库现状交叉核对（避免重复/误判）：`git status --short`、`git log -5 --oneline`、`docs/量化统计与算法手册.md` 最后一节（§最新编号）、`data/stats_archive` 最近产物 mtime。以用户明确描述的任务清单为准，逐条登记 TaskCreate 并验证完成状态。
5. 若切换到另一 OS 用户/机器：把上面的 `~/.codebuddy` 替换为对应用户目录；不同机器的任务板需从 git/手册/用户描述恢复，无法直接读本机 `.codebuddy`。

## 注意
- `.codebuddy` 是项目数据目录，**不要删除**。
- 找到未完成任务后先向用户复述确认（或直接按用户最新指令执行），完成后标记 task completed 并在最终回复逐条汇报证据。
