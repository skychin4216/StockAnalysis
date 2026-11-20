# coding:utf-8
"""QMT 内置 Python 策略：共振交易文件桥接执行器（2026-11-18）。

部署方法：
  1. QMT 客户端 → 模型研究 → Python 模型 → 新建策略 → 粘贴本文件；
  2. 在 init() 里把 ACCOUNT_ID 改成你的资金账号（或从界面参数读）；
  3. 启动策略（模拟/实盘均可）。PC exe「共振交易」页下单时写 data/_qmt_bridge/orders.json，
     本策略 run_time 每 CHECK_INTERVAL_SEC 秒读一次 → passorder → 成交回调写回 fills.json。

安全：
  - 本脚本只读 orders.json，不改 PC 配置；账号只从 UI/常量来，密码不落盘（QMT 客户端登录态）。
  - prType=11（指定价）、quickTrade=2（定时器回调必须传 2，传 0/1 会被丢弃）。
  - 主板限制由 PC 侧负责（main_board_only），本脚本再兜底校验一次。
"""
import json
import os
import time
import hashlib
import hmac

# ── 用户在 UI 填好后会同步到这些常量；也可在 QMT 模型参数界面直接改 ──
ACCOUNT_ID = '910900002205'           # 银泰证券资金账号（2026-11-19 已填）
STRATEGY_NAME = 'StockAnalysisResonance'
CHECK_INTERVAL_SEC = 10
MAX_ORDER_AMOUNT = 30000.0
MAIN_BOARD_ONLY = True
# 2026-11-19：BRIDGE_DIR 改为智能探测（见 _bridge_dir），无需手填绝对路径。
# RECORDED_REPO = 当前仓库根（自动探测失败时的首选），换机后脚本会扫描各盘。
RECORDED_REPO = r'E:\Android\StockAnalysis'

# QMT 内置全局：ContextInfo 由客户端注入


def _bridge_dir():
    """智能探测 PC 仓库的 data/_qmt_bridge（2026-11-19）。

    脚本粘贴进 QMT 后 __file__ 指向 QMT 模型目录，无法推断仓库位置；旧版硬编码
    D:\\StockAnalysis 换机/改路径就失效。现按优先级探测，找到含 data\\_qmt_bridge 的仓库：
      ① 环境变量 STOCKANALYSIS_ROOT
      ② RECORDED_REPO（部署时记录的仓库根）
      ③ 遍历本机所有盘符 X:\\Android\\StockAnalysis
      ④ 遍历所有盘符根下 StockAnalysis
    全部找不到时回退 RECORDED_REPO（init 会打印醒目错误提示）。
    """
    import os
    sub = os.path.join('data', '_qmt_bridge')

    def ok(root):
        return bool(root) and os.path.isdir(os.path.join(root, sub))

    cands = [os.environ.get('STOCKANALYSIS_ROOT', ''), RECORDED_REPO]
    # 扫描所有盘符（Windows），找 X:\Android\StockAnalysis
    try:
        import string
        for letter in string.ascii_uppercase:
            drive = letter + ':\\'
            if not os.path.isdir(drive):
                continue
            cands.append(os.path.join(drive, 'Android', 'StockAnalysis'))
        for letter in string.ascii_uppercase:
            drive = letter + ':\\'
            if os.path.isdir(drive):
                cands.append(os.path.join(drive, 'StockAnalysis'))
    except Exception:
        pass
    for root in cands:
        if ok(root):
            return os.path.join(root, sub)
    return os.path.join(RECORDED_REPO, sub)


def _is_main_board(code):
    """600/601/603/605.SH + 000/001/002/003.SZ；排除科创/创业/北交。"""
    if '.' not in code:
        return False
    num, mkt = code.split('.')
    return (mkt == 'SH' and num[:3] in ('600', '601', '603', '605')) or \
           (mkt == 'SZ' and num[:3] in ('000', '001', '002', '003'))


def _append_fill(rec):
    """成交/拒单写回 fills.json（供 PC GUI 显示）。"""
    path = os.path.join(_bridge_dir(), 'fills.json')
    try:
        with open(path, 'r', encoding='utf-8') as f:
            d = json.load(f)
    except Exception:
        d = {'fills': []}
    rec = dict(rec)
    rec['ts_epoch'] = time.time()
    rec['ts'] = time.strftime('%Y-%m-%d %H:%M:%S')
    d.setdefault('fills', []).append(rec)
    d['fills'] = d['fills'][-500:]
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def init(ContextInfo):
    ContextInfo.accid = ACCOUNT_ID
    if ACCOUNT_ID:
        ContextInfo.set_account(ACCOUNT_ID)
    ContextInfo.bridge_dir = _bridge_dir()
    ContextInfo.processed = set()      # 防重复消费
    ContextInfo.token = ''
    if not os.path.isdir(ContextInfo.bridge_dir):
        print('[StockAnalysis] ❌ 桥接目录不存在，策略不会工作：', ContextInfo.bridge_dir,
              '→ 请确认 PC 仓库存在 data/_qmt_bridge，或设环境变量 STOCKANALYSIS_ROOT=仓库根路径')
        return
    # 2026-11-20 修：run_time 官方签名含第4参市场代码('SH')，旧版3参在部分QMT版本注册失败。
    # 起始时间用过去时间，确保立即生效。
    try:
        ContextInfo.run_time('resonance_poll', '{}nSecond'.format(max(1, CHECK_INTERVAL_SEC)),
                             '2020-01-01 00:00:00', 'SH')
    except Exception:
        # 兼容只接受3参的旧版QMT
        ContextInfo.run_time('resonance_poll', '{}nSecond'.format(max(1, CHECK_INTERVAL_SEC)),
                             '2020-01-01 00:00:00')
    print('[StockAnalysis] init ok, bridge=', ContextInfo.bridge_dir,
          'account=', ACCOUNT_ID or '(未设置)', 'timer=OK')


def _mark_consumed(ContextInfo, path, doc, keys):
    """消费后立即原子回写 consumed=True，防止 QMT 模型重启重放历史真单。"""
    for o in (doc.get('orders') or []):
        if str(o.get('id')) in keys:
            o['consumed'] = True
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def resonance_poll(ContextInfo):
    """定时器回调：读 orders.json → 校验 live+token → passorder（quickTrade=2）。"""
    path = os.path.join(ContextInfo.bridge_dir, 'orders.json')
    try:
        with open(path, 'r', encoding='utf-8') as f:
            doc = json.load(f)
    except Exception:
        return
    meta = doc.get('meta') or {}
    # ★ 2026-11-19 安全加固：四重校验，全部通过才报单
    #   ① meta.live=True  ② 三闸心跳 live=True 且未过期  ③ HMAC验签  ④ 账号/策略名匹配
    if not meta.get('live') or not meta.get('token'):
        return
    # ① 闸状态心跳（PC 关闸后立即写 live=False，QMT 下轮即停报，撤回旧指令）
    try:
        hb_path = os.path.join(ContextInfo.bridge_dir, 'live_heartbeat.json')
        with open(hb_path, 'r', encoding='utf-8') as f:
            hb = json.load(f)
        if not hb.get('live') or (time.time() - float(hb.get('ts', 0))) > 30:
            _append_fill({'status': 'BLOCKED', 'reason': '三闸心跳关闭/过期(>30s)，拒绝报单'})
            return
    except Exception:
        _append_fill({'status': 'BLOCKED', 'reason': '三闸心跳文件缺失/损坏，fail-closed 拒绝报单'})
        return
    token = str(meta['token'])
    # ② HMAC 验签（token = ts|account|strategy|sig，QMT 无法自造）
    parts = token.split('|')
    if len(parts) != 4:
        _append_fill({'status': 'BLOCKED', 'reason': 'token格式非法'})
        return
    ts, tacc, tst, sig = parts
    try:
        if abs(time.time() - float(ts)) > 30:
            _append_fill({'status': 'BLOCKED', 'reason': 'token过期(>30s)'})
            return
    except Exception:
        _append_fill({'status': 'BLOCKED', 'reason': 'token时间戳非法'})
        return
    # 密钥来自 PC 部署时复制的 .secret_pass（同 UserVault 口令源）
    try:
        with open(os.path.join(ContextInfo.bridge_dir, 'qmt_hmac.key'), 'rb') as f:
            key = hashlib.sha256(f.read().strip()).digest()
    except Exception:
        _append_fill({'status': 'BLOCKED', 'reason': 'qmt_hmac.key 缺失，无法验签，fail-closed'})
        return
    expect = hmac.new(key, ('|'.join(parts[:3])).encode('utf-8'), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expect):
        _append_fill({'status': 'BLOCKED', 'reason': 'token签名不匹配（伪造？）'})
        return
    if tacc != ACCOUNT_ID or tst != STRATEGY_NAME:
        _append_fill({'status': 'BLOCKED', 'reason': 'token账号/策略名不匹配'})
        return
    # ③ token 相同 = 同一批次，不重置去重集；只有批次 ID 变化才重置（用签名前3段做批次键）
    batch = '|'.join(parts[:3])
    if not hasattr(ContextInfo, 'batch') or ContextInfo.batch != batch:
        ContextInfo.batch = batch
        # 注意：不再清空 processed —— 防止"换批次重放旧订单"，去重集按订单 id 永久保留（进程内）
    # ④ 单笔上限从 meta 读取（GUI 改限额即时生效，不再用硬编码常量）
    limit = float(meta.get('max_order_amount') or MAX_ORDER_AMOUNT)
    consumed_now = set()
    for o in (doc.get('orders') or []):
        key = str(o.get('id') or (str(o.get('qmt_code')) + str(o.get('price')) + str(o.get('qty'))))
        if key in ContextInfo.processed or o.get('consumed'):
            continue
        code = o.get('qmt_code') or ''
        side = str(o.get('side') or 'buy').lower()
        qty = int(o.get('qty') or 0)
        price = float(o.get('price') or 0)
        amount = qty * price
        if not code or qty <= 0 or price <= 0 or not ACCOUNT_ID:
            _append_fill({'id': key, 'status': 'REJECTED', 'reason': '参数不全/账号未设置',
                          'code': code, 'qty': qty, 'price': price})
            ContextInfo.processed.add(key); consumed_now.add(key); continue
        if MAIN_BOARD_ONLY and not _is_main_board(code):
            _append_fill({'id': key, 'status': 'REJECTED', 'reason': '非主板标的（UI 主板开关）',
                          'code': code, 'qty': qty, 'price': price})
            ContextInfo.processed.add(key); consumed_now.add(key); continue
        if amount > limit:
            _append_fill({'id': key, 'status': 'REJECTED',
                          'reason': '单笔金额%.0f>上限%.0f' % (amount, limit),
                          'code': code, 'qty': qty, 'price': price})
            ContextInfo.processed.add(key); consumed_now.add(key); continue
        # opType: 23 买 / 24 卖；orderType 1101 按股；prType 11 指定价；quickTrade 2 定时器必须
        op = 23 if side == 'buy' else 24
        # 2026-11-19：把买卖方向编码进 userOrderId，成交回调 dealInfo.m_strRemark 可带回，
        # PC 侧据此判断加仓/减仓（否则成交记录无方向，无法回写 qmt_live 持仓）。
        user_order_id = ('B|' if side == 'buy' else 'S|') + str(o.get('tag') or key)
        try:
            ret = passorder(op, 1101, ACCOUNT_ID, code, 11, price, qty,
                            STRATEGY_NAME, 2, user_order_id, ContextInfo)
            ok = (ret == 0)
            _append_fill({'id': key, 'status': 'SENT' if ok else 'FAILED',
                          'ret': ret, 'code': code, 'qty': qty, 'price': price,
                          'side': side, 'tag': o.get('tag', ''), 'token': token})
        except Exception as e:
            ok = False
            _append_fill({'id': key, 'status': 'ERROR', 'reason': str(e),
                          'code': code, 'qty': qty, 'price': price, 'token': token})
        if ok:
            ContextInfo.processed.add(key); consumed_now.add(key)
        # 2026-11-19：失败单保持 consumed=false，下轮可重试（不计入 processed）
    if consumed_now:
        try:
            _mark_consumed(ContextInfo, path, doc, consumed_now)
        except Exception as e:
            _append_fill({'status': 'WARN', 'reason': 'consumed回写失败: %s' % e})


def deal_callback(ContextInfo, dealInfo):
    """成交回调（仅实盘）→ 写回 fills.json，带买卖方向供 PC 回写持仓。"""
    try:
        code = dealInfo.m_strInstrumentID + '.' + dealInfo.m_strExchangeID
        remark = getattr(dealInfo, 'm_strRemark', '') or ''
        # 从 userOrderId 前缀解析方向（B| buy / S| sell）；无前缀时按成交数量符号兜底
        side = 'buy' if remark.startswith('B|') else ('sell' if remark.startswith('S|') else '')
        _append_fill({'status': 'DEAL', 'code': code,
                      'qty': int(dealInfo.m_nVolume), 'price': float(dealInfo.m_dPrice),
                      'side': side, 'remark': remark})
    except Exception:
        pass


def order_callback(ContextInfo, orderInfo):
    """委托状态回调（50已报/55部成/56已成/57废单）。"""
    try:
        if int(orderInfo.m_nOrderStatus) == 57:
            _append_fill({'status': 'INVALID',
                          'code': getattr(orderInfo, 'm_strInstrumentID', ''),
                          'reason': getattr(orderInfo, 'm_strErrorMsg', '')})
    except Exception:
        pass


def handlebar(ContextInfo):
    """兜底驱动：run_time 定时器在部分环境未注册时，handlebar 也调一次轮询。

    2026-11-20：用户实测编辑器「模拟模式」日志只有 [quote]start simulation mode、
    fills.json 不生成——run_time 在该模式不触发。handlebar 在实盘/模拟运行下会触发，
    作为兜底保证至少能轮询（processed 去重，与 run_time 重复调用安全）。
    """
    try:
        resonance_poll(ContextInfo)
    except Exception:
        pass
