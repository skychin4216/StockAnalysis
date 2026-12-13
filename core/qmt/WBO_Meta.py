# coding:utf-8
# ===== WBO_Meta 版本台账（便于回溯，勿删；改代码后请同步更新本块） =====
# 版本    : v20261213b
# 规模    : 562 行 / 14 个顶层函数
# 角色    : 纯数据策略（与 WBO.py 下单实例分离，META_POLL_SEC=600s 一轮）
# 产出    : meta_full_export.json（API 探测 + 合约/持仓/指数全量）、cb_export.json（可转债）
# 部署说明: D:/QMT/python/WBO_Meta.py 是 base64 密文（磁盘实际名 WBO_META.py，单行），
#           **不能在里面加注释**；版本信息在伴随文件
#           WBO_Meta.version.json + WBO_Meta.sha256（记录密文 sha256/mtime/来源 commit）。
#           2026-12-09 核查：D 盘密文 sha256:1f156d42… / 39006 字节 / mtime 2026-12-07 23:22，
#           明文最后保存 2026-12-07 02:13 → 密文晚于明文，但密文无法反推版本；
#           改过本文件就必须重新加密部署，否则 QMT 跑的还是旧版。
# 生成    : python smalltools/qmt/qmt_wbo_version.py --write
# ===============================================================
"""QMT 独立数据策略 WBO_Meta（2026-12-06，手册 §13.6）。

## 为什么单独一个策略文件
`core/qmt/WBO.py` 是**下单执行器**：每轮要读 orders / 验 live+token+心跳+HMAC /
passorder / 写 fills，还要导出 K 线、分钟线、竞价全推，实测 70~140s 一轮。
把手册 §13.2 的几十个 API 全塞进去会继续拖慢轮询，而心跳 TTL 只有 30s
（这正是之前全 `BLOCKED(>30s)` 的根因）。所以拆成第二个、纯数据的策略：

    WBO.py      = 唯一下单实例 + 核心导出（orders/fills/heartbeat/kline/auction/extended）
    WBO_Meta.py = 可选数据实例，600s 一轮，只写 meta_full_export.json / cb_export.json

**本文件绝不读写** `orders.json` / `fills.json` / `live_heartbeat.json` /
`sim_mode.flag` / `qmt_hmac.key`，**不调用** `passorder` / `cancel`，
不注册订单回调，也不改任何选股/风控口径。两个策略各写各的文件，互不冲突。

## 全部 API 都「用上」的含义
`API_PROBES` 把手册 §13.2 十一类高价值接口 + ContextInfo 面剩余接口逐项调用一次，
结果写 `api_ok` / `api_fail`。极简版不同 build / 权限下并非都实现：
`xtdata` 系（需 miniqmt 服务）在当前只跑 XtItClient 的环境里大概率是
`missing` 或 `err:无法连接xtquant服务`——**这是真实探测结果，不是伪造数据**。
有写副作用的下发/订阅/下载类接口列在 `SKIPPED_WRITE`，不自动执行。

## 可转债（T+0）
`cb_export.json` 导出可转债合约信息、转股价变动、赎回/回售、剩余规模。
沪深可转债确实实行 **T+0 回转交易**（当日买入可当日卖出），无涨跌幅但
有 20% / 30% 临时停牌；但**本策略不下单**，原因见 `TRADE_BLOCKERS`：
主板代码闸、passorder 参数、模拟账号权限、T+1 持仓口径、临停/强赎风控
全部不适配。要做 T+0 必须先单独立风控与账号口径，不能悄悄放进现有模拟盘。

## 部署（QMT 模型交易里新建第二个模型）
1. 新建 Python 策略模型，Ctrl+A 粘贴本文件，保存为 `WBO_Meta.py`。
2. 周期建议「日线」（见下）：本策略不下单、不依赖逐笔轮询，handlebar 只是驱动源；
   主 WBO（下单实例）必须保持「1分钟」。
3. 日志出现 `[StockAnalysis][WBO_META_BUILD] v20261213b` + `META_FULL_EXPORT` 即生效；
   所有日志格式为 `[英文TAG] [中文说明]`，中文说明解释当前在做什么。
4. 主 WBO 仍必须单独在「模型交易」界面运行；**不要**把本文件当作下单模型。

## ⚠ 2026-12-06 二次实测：第二个模型连 handlebar 也不触发
手册 §8.6：QMT「模拟模式」的 `run_time` 定时器不触发；主 `WBO.py` 正常是因为它的
`handlebar` 每根 1m K 都会调 `resonance_poll`。`v20261206c` 改成 handlebar 兜底后，
21:02:25 启动并打印 INIT，但此后 1 小时没有任何一次 `meta_poll` —— 即**第二个独立模型
在本机 QMT 里既不触发 run_time、也不触发 handlebar**（主 WBO 同期每 ~76s 有输出）。
`v20261206d` 因此把首轮导出直接放进 `init()`：只要模型启动成功（banner 出现），
`meta_full_export.json` / `cb_export.json` 立即写一次，不再依赖任何定时器；
`handlebar` 仍保留 600s 节流续跑，并加 `[WBO_META][HANDLEBAR]` 心跳用于判断是否被调用。
"""
import json
import os
import time

RECORDED_REPO = r'E:\Android\StockAnalysis'
META_POLL_SEC = 600       # 实际导出节流：10 分钟一轮
META_TIMER_SEC = 60       # run_time 触发间隔（实盘模式补充；模拟模式靠 handlebar）
BRIEF_CAP = 260
MAX_CB_CODES = 80

# 模块级加载标记：QMT 加载策略文件（编译/启动模型交易）时最先打印。
# 若日志里有 WBO_Meta 实例却连这一行都没有 → QMT 跑的是旧缓存/旧部署文件，
# 不是本源码；先在模型编辑器 Ctrl+A 重粘贴并重编译。
try:
    print('[StockAnalysis][WBO_META_LOAD] v20261213b 策略文件已加载；'
          '随后应有 [WBO_META_BUILD] 与 [META_FULL_EXPORT] 两行')
except Exception:
    pass

# 有写副作用 / 需回调 / 会占用订阅名额的接口：只登记，不自动调用。
SKIPPED_WRITE = {
    'download_financial_data': '会下载财报覆盖本地缓存',
    'download_financial_data2': '会下载财报覆盖本地缓存',
    'download_sector_data': '会下载板块数据',
    'download_holiday_data': '会下载节假日数据',
    'download_his_st_data': '会下载 ST 历史',
    'download_etf_info': '会下载 ETF 资料',
    'gen_factor_index': '会生成因子索引文件',
    'create_formula': '会写入 QMT 公式库',
    'del_formula': '会删除 QMT 公式',
    'import_formula': '会导入 QMT 公式',
    'bind_formula': '会绑定公式',
    'subscribe_formula': '会注册公式订阅，占用名额',
    'unsubscribe_formula': '会取消订阅',
    'call_formula': '需要 request_id 且会注册订阅',
    'push_custom_data': '会向 QMT 推自定义数据（写操作）',
    'watch_xtquant_status': '需要注册回调，常驻监听',
    'subscribe_quote': '会占用 500 个订阅名额且无法单独释放',
    'subscribe_whole_quote': '全推订阅，占用名额',
    'set_universe': '会改写策略股票池',
    'schedule_run': '与 run_time 定时器职责重复',
    'read_feather/write_feather/generate_index_data': '与本项目数据层重复',
    'download_index_weight': '会下载指数权重覆盖本地缓存',
    'download_cb_data': '会下载可转债资料覆盖本地缓存',
    'reset_market_trading_day_list': '会重置 QMT 全局交易日历缓存',
}

# 不下单的硬约束：要开可转债 T+0 必须先逐条解决并做 A/B + 账号确认。
TRADE_BLOCKERS = [
    'MAIN_BOARD_ONLY=True 且 _is_main_board() 只认 600/601/603/605/000/001/002/003，'
    '可转债 110/111/113/118/123/127/128 开头会被 REJECTED',
    'passorder(23/24, 1101, prType=11) 是 A 股限价；可转债数量单位=张（10 张起）、'
    '价格精度与临停规则不同，需要独立下单参数',
    '模拟账号 910900002205 是否开通可转债交易权限未确认',
    'sim_positions.json 的 available 按 T+1 假设，T+0 回转需要重写持仓可用口径',
    '六道安全闸（live/token/心跳/HMAC/主板/单笔3万）没有可转债专属风控：'
    '20%/30% 临停、强赎、剩余规模、转股溢价',
    '现有 XML DAG / APK 选股链没有可转债候选与打分口径',
]

# (类别, 函数名, 来源, 位置参数)。来源：ctx=ContextInfo 方法 / xtdata=xtquant.xtdata /
# global=QMT 注入到策略命名空间的全局函数。所有调用都 fail-soft。
API_PROBES = (
    # ① 竞价 / L2 微观量
    ('L2竞价微观量', 'get_l2_quote', 'xtdata', ([], '000001.SZ', '', '', 1)),
    ('L2竞价微观量', 'get_l2_order', 'xtdata', ([], '000001.SZ', '', '', 1)),
    ('L2竞价微观量', 'get_l2_transaction', 'xtdata', ([], '000001.SZ', '', '', 1)),
    ('L2竞价微观量', 'get_fullspeed_orderbook', 'xtdata', (['000001.SZ'],)),
    ('L2竞价微观量', 'get_transactioncount', 'xtdata', (['000001.SZ'],)),
    ('L2竞价微观量', 'get_full_kline', 'xtdata', ([], ['000001.SZ'], '1d', '', '', 10)),
    ('行情补充', 'get_full_tick', 'global', (['000001.SZ'],)),
    ('行情补充', 'get_local_data', 'xtdata', ('000001.SZ', '20260101', '20261206', '1d')),
    ('行情补充', 'get_local_data', 'ctx', ('000001.SZ', '20260101', '20261206', '1d', 'none', 10)),

    # ② 交易时段判定
    ('交易时段判定', 'get_trading_period', 'xtdata', ('000001.SZ',)),
    ('交易时段判定', 'get_kline_trading_period', 'xtdata', ('000001.SZ',)),
    ('交易时段判定', 'get_all_trading_periods', 'xtdata', ()),
    ('交易时段判定', 'get_all_kline_trading_periods', 'xtdata', ()),
    ('交易时段判定', 'get_period_list', 'xtdata', ()),
    ('交易时段判定', 'get_authorized_market_list', 'xtdata', ()),
    ('交易时段判定', 'get_trading_contract_list', 'xtdata', ('SH',)),

    # ③ 板块与成分 / 指数权重
    ('板块与成分', 'get_sector_list', 'global', ()),
    ('板块与成分', 'get_sector_list', 'xtdata', ()),
    ('板块与成分', 'get_sector_info', 'global', ('沪深A股',)),
    ('板块与成分', 'get_stock_list_in_sector', 'xtdata', ('沪深A股',)),
    ('板块与成分', 'get_stock_list_in_sector', 'ctx', ('沪深A股',)),
    ('板块与成分', 'get_index_weight', 'xtdata', ('000300.SH',)),
    ('板块与成分', 'get_weight_in_index', 'ctx', ('000300.SH', '000001.SZ')),
    ('板块与成分', 'get_sector', 'ctx', ('沪深A股',)),
    ('板块与成分', 'get_industry', 'ctx', ('房地产',)),
    ('板块与成分', 'download_index_weight', 'xtdata', ('000300.SH',)),

    # ④ 合约基础信息 / ST / 涨跌停
    ('合约基础信息', 'get_instrument_detail', 'xtdata', ('000001.SZ',)),
    ('合约基础信息', 'get_instrument_detail', 'ctx', ('000001.SZ',)),
    ('合约基础信息', 'get_instrument_detail_list', 'xtdata', (['000001.SZ'],)),
    ('合约基础信息', 'get_instrument_type', 'xtdata', ('000001.SZ',)),
    ('合约基础信息', 'is_stock_type', 'xtdata', ('000001.SZ', 'ST')),
    ('合约基础信息', 'get_his_st_data', 'xtdata', ('000001.SZ',)),
    ('合约基础信息', 'get_his_st_data', 'ctx', ('000001.SZ',)),
    ('合约基础信息', 'get_his_index_data', 'ctx', ('000001.SH',)),
    ('合约基础信息', 'is_suspended_stock', 'ctx', ('000001.SZ',)),
    ('合约基础信息', 'get_open_date', 'ctx', ('000001.SZ',)),
    ('合约基础信息', 'get_stock_type', 'ctx', ('000001.SZ',)),
    ('合约基础信息', 'get_stock_name', 'ctx', ('000001.SZ',)),
    ('合约基础信息', 'get_instrumentdetail', 'ctx', ('000001.SZ',)),
    ('合约基础信息', 'stockcode_in_rzrk', 'ctx', ('000001.SZ',)),

    # ⑤ 交易日历（替代 tm_wday>=5 粗判）
    ('交易日历', 'get_trading_dates', 'xtdata', ('SH', '20260101', '20261231')),
    ('交易日历', 'get_trading_dates', 'ctx', ('', '', '', 10, '1d')),
    ('交易日历', 'get_trading_calendar', 'xtdata', ('SH', '20260101', '20261231')),
    ('交易日历', 'get_holidays', 'xtdata', ()),
    ('交易日历', 'get_market_last_trade_date', 'xtdata', ('SH',)),
    ('交易日历', 'compute_coming_trading_calendar', 'xtdata', ('SH', '20261206', '20261231')),
    ('交易日历', 'reset_market_trading_day_list', 'xtdata', ()),

    # ⑥ 财务与因子 / 除权因子
    ('财务与因子', 'get_financial_data', 'xtdata', (['000001.SZ'], ['Balance'], '20250101', '20261206')),
    ('财务与因子', 'get_financial_data', 'ctx', ('ROE', '000001.SZ', '20200101', '20261206', 'report_time', -1)),
    ('财务与因子', 'get_financial_data_ori', 'xtdata', (['000001.SZ'], [], '20250101', '20261206')),
    ('财务与因子', 'get_divid_factors', 'xtdata', ('000001.SZ', '20200101', '20261206')),
    ('财务与因子', 'get_divid_factors', 'ctx', ('000001.SZ', '20200101')),
    ('财务与因子', 'get_raw_financial_data', 'ctx', (['ROE'], ['000001.SZ'], '20250101', '20261206')),
    ('财务与因子', 'get_tabular_data', 'xtdata', ([], ['000001.SZ'], '1d')),
    ('财务与因子', 'get_factor_data', 'ctx', ('000001.SZ',)),
    ('财务与因子', 'get_field_list', 'xtdata', ('Balance',)),
    ('财务与因子', 'get_finance', 'ctx', (['000001.SZ'],)),

    # ⑦ 账户 / 委托 / 成交（xttrader 需 trader 实例 + miniqmt，仅记可用性）
    ('账户委托成交', 'query_account_infos', 'xttrader', ()),
    ('账户委托成交', 'query_account_status', 'xttrader', ()),
    ('账户委托成交', 'query_stock_order', 'xttrader', ()),
    ('账户委托成交', 'query_stock_orders', 'xttrader', ()),
    ('账户委托成交', 'query_stock_trades', 'xttrader', ()),
    ('账户委托成交', 'query_stock_asset', 'xttrader', ()),
    ('账户委托成交', 'query_stock_positions', 'xttrader', ()),
    ('账户委托成交', 'sync_transaction_from_external', 'xttrader', ()),
    ('账户委托成交', 'get_trade_detail_data', 'global', ('910900002205', 'STOCK', 'POSITION')),

    # ⑧ 连接健康 / 订阅数上限
    ('连接健康', 'get_quote_server_status', 'xtdata', ()),
    ('连接健康', 'show_quote_server_status', 'xtdata', ()),
    ('连接健康', 'get_quote_server_config', 'xtdata', ()),
    ('连接健康', 'fetch_quote_server_from_config', 'xtdata', ()),
    ('连接健康', 'get_current_connect_sub_info', 'xtdata', ()),
    ('连接健康', 'get_all_sub_info', 'xtdata', ()),
    ('连接健康', 'get_all_subscription', 'ctx', ()),
    ('连接健康', 'hello', 'xtdata', ()),

    # ⑨ 自定义数据 / 公式（只读的）
    ('自定义数据与公式', 'get_formulas', 'xtdata', ()),
    ('自定义数据与公式', 'get_formula_result', 'xtdata', ('', '', '', 1, 1)),
    ('自定义数据与公式', 'get_tabular_formula', 'xtdata', ()),

    # ⑩ 新股 / ETF / 可转债
    ('新股ETF可转债', 'get_ipo_info', 'xtdata', ('20260101', '20261206')),
    ('新股ETF可转债', 'get_etf_info', 'xtdata', ()),
    ('新股ETF可转债', 'get_ETF_list', 'ctx', ('SH', '')),
    ('新股ETF可转债', 'download_cb_data', 'xtdata', ()),
    ('新股ETF可转债', 'get_cb_info', 'xtdata', ('113050.SH',)),
    ('新股ETF可转债', 'bnd_get_conversion_price', 'xtdata', ('113050.SH', '20250101', '20261206')),
    ('新股ETF可转债', 'bnd_get_call_info', 'xtdata', ('113050.SH', '20250101', '20261206')),
    ('新股ETF可转债', 'bnd_get_put_info', 'xtdata', ('113050.SH', '20250101', '20261206')),
    ('新股ETF可转债', 'bnd_get_amount_change', 'xtdata', ('113050.SH', '20250101', '20261206')),

    # ⑪ 其它 ContextInfo 剩余高价值（机构/情绪/规模/期货期权属性，只探测不交易）
    ('其它内置接口', 'get_holder_num', 'ctx', (['000001.SZ'], '', '', 'report_time')),
    ('其它内置接口', 'get_top10_share_holder', 'ctx', (['000001.SZ'], 'HOLDER_NAME', '20250101', '20261206')),
    ('其它内置接口', 'get_longhubang', 'ctx', (['000001.SZ'], '', '', 5)),
    ('其它内置接口', 'get_north_finance_change', 'ctx', ('1d',)),
    ('其它内置接口', 'get_turnover_rate', 'ctx', (['000001.SZ'], '20261101', '20261206')),
    ('其它内置接口', 'get_float_caps', 'ctx', ('000001.SZ',)),
    ('其它内置接口', 'get_total_share', 'ctx', ('000001.SZ',)),
    ('其它内置接口', 'get_last_close', 'ctx', ('000001.SZ',)),
    ('其它内置接口', 'get_last_volume', 'ctx', ('000001.SZ',)),
    ('其它内置接口', 'get_net_value', 'ctx', ('000001.SZ',)),
    ('其它内置接口', 'get_turn_over_rate', 'ctx', ('000001.SZ',)),
    ('其它内置接口', 'get_scale_and_rank', 'ctx', ('000001.SZ',)),
    ('其它内置接口', 'get_scale_and_stock', 'ctx', ('000001.SZ',)),
    ('其它内置接口', 'get_hkt_details', 'ctx', ('00700.HK',)),
    ('其它内置接口', 'get_hkt_statistics', 'ctx', ('00700.HK',)),
    ('其它内置接口', 'get_option_list', 'ctx', ('510050.SH', '20261206', '')),
    ('其它内置接口', 'get_his_contract_list', 'ctx', ('IF',)),
    ('其它内置接口', 'get_contract_multiplier', 'ctx', ('IF',)),
    ('其它内置接口', 'get_main_contract', 'ctx', ('IF',)),
    ('其它内置接口', 'is_future', 'ctx', ('000001.SZ',)),
    ('其它内置接口', 'get_commission', 'ctx', ()),
    ('其它内置接口', 'get_slippage', 'ctx', ()),
    ('其它内置接口', 'get_universe', 'ctx', ()),
    ('其它内置接口', 'request_general_file', 'ctx', ()),
    ('其它内置接口', 'get_all_subscription', 'ctx', ()),
)


# 2026-12-09：QMT 打开模型卡 5 分钟的真因 = init 里同步跑 111 项 API 探测，
# 其中 52 个 xtdata + 8 个 xttrader 在没起 miniqmt 服务时逐个等超时；
# cb_export 又对 20 个券逐个跑 9 项探测。默认只跑纯本地 12 项 + 前 5 个券，
# 需要全量时由 PC 写 data/qmt_bridge/meta_probe_request.json 触发（跑完自动消费）。
MAX_CB_QUICK = 5


def _quick_probes():
    return (tuple(p for p in API_PROBES if p[2] == 'global')
            + tuple(p for p in API_PROBES if p[2] == 'ctx')[:8])


def _full_requested():
    try:
        p = os.path.join(_bridge_dir(), 'meta_probe_request.json')
        if not os.path.isfile(p):
            return False
        with open(p, encoding='utf-8') as f:
            d = json.load(f) or {}
        want = bool(d.get('full')) or str(d.get('mode') or '').lower() == 'full'
        if want:
            os.remove(p)
            _log('PROBE_REQUEST_CONSUMED')
        return want
    except Exception:
        return False


def _bridge_dir():
    """与 WBO.py 同口径：新目录优先、旧目录兜底，支持多盘符。"""
    subs = (os.path.join('data', 'qmt_bridge'),
            os.path.join('data', '_qmt_bridge'))
    cands = [os.environ.get('STOCKANALYSIS_ROOT', ''), RECORDED_REPO]
    try:
        import string
        for letter in string.ascii_uppercase:
            drive = letter + ':\\'
            if os.path.isdir(drive):
                cands.append(os.path.join(drive, 'Android', 'StockAnalysis'))
                cands.append(os.path.join(drive, 'StockAnalysis'))
    except Exception:
        pass
    for root in cands:
        if not root:
            continue
        for s in subs:
            p = os.path.join(root, s)
            if os.path.isdir(p):
                return p
    return os.path.join(RECORDED_REPO, 'data', 'qmt_bridge')


# 日志动作中文对照：保留 [英文TAG] 不变（qmt_status.py 按 TAG 计数），只追加中文说明。
LOG_CN_META = {
    'INIT': '初始化数据策略', 'META_FULL_EXPORT': '全量API探测导出完成',
    'CB_EXPORT': '可转债数据导出完成', 'META_INIT_FAIL': '首轮导出失败',
    'META_POLL_FAIL': '轮询导出异常', 'BRIDGE_MISSING': '桥接目录不存在',
    'EXPORT_FAIL': '写文件失败', 'XTDATA_IMPORT_FAIL': 'xtquant.xtdata 不可用',
    'XTTRADER_IMPORT_FAIL': 'xtquant.xttrader 不可用',
}


def _log(action, **kw):
    """统一日志：[StockAnalysis][WBO_META][TAG] [中文说明] {json}"""
    cn = LOG_CN_META.get(action, '')
    tag = '[StockAnalysis][WBO_META][%s]%s' % (action, (' [%s]' % cn) if cn else '')
    try:
        print('%s %s' % (tag, json.dumps(kw, ensure_ascii=False, default=str)[:400]))
    except Exception:
        print(tag)


def _brief(v, cap=BRIEF_CAP):
    try:
        if v is None:
            return None
        if isinstance(v, bool) or isinstance(v, (int, float)):
            return v
        if isinstance(v, str):
            return v[:cap]
        if isinstance(v, dict):
            return {str(k): _brief(x, cap) for k, x in list(v.items())[:20]}
        if isinstance(v, (list, tuple, set)):
            return [_brief(x, cap) for x in list(v)[:20]]
        if hasattr(v, 'to_dict'):
            return _brief(v.to_dict(), cap)
        return str(v)[:cap]
    except Exception:
        return None


_xd_cache = None
_xt_cache = None


def _xdata():
    """xtquant.xtdata 在本 QMT 进程里能否 import；失败只记一次，不反复重试。"""
    global _xd_cache
    if _xd_cache is None:
        try:
            import xtquant.xtdata as xd
            _xd_cache = xd
        except Exception as e:
            _xd_cache = False
            _log('XTDATA_IMPORT_FAIL', reason=str(e)[:100])
    return _xd_cache or None


def _xttrader():
    global _xt_cache
    if _xt_cache is None:
        try:
            import xtquant.xttrader as xt
            _xt_cache = xt
        except Exception as e:
            _xt_cache = False
            _log('XTTRADER_IMPORT_FAIL', reason=str(e)[:100])
    return _xt_cache or None


def _probe(name, src, args, ContextInfo):
    """→ (值, 'ok'|'missing'|'err:...')；所有异常吞掉，绝不影响主策略。"""
    try:
        if src == 'ctx':
            fn = getattr(ContextInfo, name, None)
        elif src == 'global':
            fn = globals().get(name)
        elif src == 'xtdata':
            xd = _xdata()
            fn = getattr(xd, name, None) if xd else None
        elif src == 'xttrader':
            xt = _xttrader()
            # 这些是 XtQuantTrader 的实例方法，不能当模块级函数调用。
            # 只登记符号存在，不实例化、不连账户、不下单；状态单列为 stub，
            # 避免把「模块里有这个名字」误报成「接口调用成功」。
            fn = getattr(xt, name, None) if xt else None
            return (('需要 XtQuantTrader 实例 + miniqmt', 'stub')
                    if fn else (None, 'missing'))
        else:
            fn = None
        if fn is None:
            return None, 'missing'
        return _brief(fn(*args)), 'ok'
    except Exception as e:
        return None, 'err:' + str(e)[:80]


def _cb_codes(ContextInfo, bd):
    """可转债票池：PC 指定 > 板块成分 > 空（不编造代码）。"""
    try:
        p = os.path.join(bd, 'cb_request.json')
        if os.path.isfile(p):
            doc = json.load(open(p, encoding='utf-8'))
            codes = [str(x) for x in (doc.get('codes') or []) if x]
            if codes:
                return codes[:MAX_CB_CODES], 'cb_request.json'
    except Exception:
        pass
    for sec in ('可转债', '沪深可转债', 'CB', '转债'):
        for src in ('xtdata', 'ctx'):
            v, st = _probe('get_stock_list_in_sector', src, (sec,), ContextInfo)
            if isinstance(v, list) and v:
                return [str(x) for x in v[:MAX_CB_CODES]], '%s:%s' % (src, sec)
    return [], '未取得可转债列表（PC 可写 cb_request.json 指定）'


def _export_cb(ContextInfo, bd, quick=False):
    """可转债数据导出：T+0 规则 + 合约/转股价/赎回/回售/余额，绝不下单。"""
    codes, src = _cb_codes(ContextInfo, bd)
    shown = codes[:MAX_CB_QUICK] if quick else codes
    ok, fail = {}, {}
    rows = {}
    for c in shown:
        row = {}
        for key, fn, args in (() if quick else (
                ('cb_info', 'get_cb_info', (c,)),
                ('conversion_price', 'bnd_get_conversion_price', (c, '20250101', '20261206')),
                ('call_info', 'bnd_get_call_info', (c, '20250101', '20261206')),
                ('put_info', 'bnd_get_put_info', (c, '20250101', '20261206')),
                ('amount_change', 'bnd_get_amount_change', (c, '20250101', '20261206')))):
            v, st = _probe(fn, 'xtdata', args, ContextInfo)
            if st == 'ok' and v is not None:
                ok[fn] = ok.get(fn, 0) + 1
                row[key] = v
            else:
                fail[fn] = st if st != 'ok' else 'empty'
        # xtdata 的 cb/bnd 系列需 miniqmt；极简版只跑 XtItClient 时全部失败，
        # 因此用内置 ContextInfo 兜底合约详情，保证 cb_export 至少有真实数据。
        for fn, src2 in (('get_instrument_detail', 'ctx'),
                         ('get_last_close', 'ctx'), ('get_last_volume', 'ctx')):
            v, st = _probe(fn, src2, (c,), ContextInfo)
            if st == 'ok' and v is not None:
                ok['ctx.%s' % fn] = ok.get('ctx.%s' % fn, 0) + 1
                row[fn] = v
            else:
                fail['ctx.%s' % fn] = st if st != 'ok' else 'empty'
        # 盘口快照（L1）：可转债也是 get_full_tick 取
        v, st = _probe('get_full_tick', 'global', ([c],), ContextInfo)
        if st == 'ok' and v is not None:
            ok['global.get_full_tick'] = ok.get('global.get_full_tick', 0) + 1
            row['tick'] = v
        else:
            fail['global.get_full_tick'] = st if st != 'ok' else 'empty'
        rows[c] = row
    out = {
        'ts': time.time(), 'asof': time.strftime('%Y-%m-%d %H:%M:%S'),
        'count': len(shown), 'total_codes': len(codes),
        'mode': 'quick' if quick else 'full', 'source': src, 'codes': rows,
        'api_ok': ok, 'api_fail': fail,
        't0_rule': {
            't0': True,
            'market': '沪深可转债',
            'note': '当日买入可当日卖出（T+0 回转）；无涨跌幅限制，但有 20%/30% 临时停牌；'
                    '申报单位=张（10 张起），价格最小变动 0.001 元。',
        },
        'trade_gate': {
            'enabled': False,
            'reason': '本轮只做数据导出与监视，不接单；T+0 交易需独立风控/账号/持仓口径。',
            'blockers': TRADE_BLOCKERS,
        },
    }
    _write(os.path.join(bd, 'cb_export.json'), out)
    _log('CB_EXPORT', codes=len(shown), total=len(codes),
         mode='quick' if quick else 'full', source=src, ok=len(ok), fail=len(fail))


def _write(p, doc):
    tmp = p + '.tmp'
    try:
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(doc, f, ensure_ascii=False, default=str)
        os.replace(tmp, p)
    except Exception as e:
        _log('EXPORT_FAIL', file=os.path.basename(p), reason=str(e)[:100])


def meta_poll(ContextInfo, full=None):
    """full=None 时看 meta_probe_request.json；日常默认快探测。"""
    """600s 节流的导出入口：全量 API 探测 + 可转债。不碰任何订单/心跳文件。

    QMT 模拟模式 `run_time` 不触发，所以 `handlebar` 也会调本函数；
    实盘模式 60s 定时器与 handlebar 共用同一节流，不会重复导出。
    """
    if full is None:
        full = _full_requested()
    now = time.time()
    if not full and now - float(getattr(ContextInfo, 'meta_last_poll', 0) or 0) < META_POLL_SEC:
        return
    ContextInfo.meta_last_poll = now
    try:
        _meta_poll_once(ContextInfo, full=full)
    except Exception as e:
        _log('META_POLL_FAIL', reason=str(e)[:160])


def _meta_poll_once(ContextInfo, full=True):
    t0 = time.time()
    bd = _bridge_dir()
    if not os.path.isdir(bd):
        _log('BRIDGE_MISSING', path=bd)
        return
    ok, fail, stub, groups, skipped = {}, {}, {}, {}, {}
    n_ok = n_fail = n_stub = n_skip = 0
    probes = API_PROBES if full else _quick_probes()
    for cat, name, src, args in probes:
        key = '%s.%s' % (src, name)
        if name in SKIPPED_WRITE:
            skipped.setdefault(cat, {})[key] = SKIPPED_WRITE[name]
            n_skip += 1
            continue
        v, st = _probe(name, src, args, ContextInfo)
        if st == 'stub':
            stub[key] = v
            n_stub += 1
        elif st == 'ok' and v is not None:
            ok[key] = ok.get(key, 0) + 1
            groups.setdefault(cat, {})[key] = v
            n_ok += 1
        else:
            fail[key] = st if st != 'ok' else 'empty'
            n_fail += 1
    out = {
        'ts': time.time(), 'asof': time.strftime('%Y-%m-%d %H:%M:%S'),
        'probes': len(probes), 'invoked': n_ok + n_fail + n_stub,
        'mode': 'full' if full else 'quick',
        'counts': {'ok': n_ok, 'fail': n_fail, 'stub': n_stub, 'skipped': n_skip},
        'api_ok': ok, 'api_fail': fail, 'api_stub': stub,
        'groups': groups, 'skipped_write': SKIPPED_WRITE,
        'skipped_invoked': skipped,
        'elapsed_sec': round(time.time() - t0, 2),
        'note': 'api_fail 是真实探测结果：xtdata/xttrader 需 miniqmt 服务；'
                'api_stub 只确认模块符号存在，不等于调用成功；'
                'skipped_write 有写副作用故未调用；'
                '本文件不读写 orders/fills/heartbeat，不调用 passorder。',
    }
    _write(os.path.join(bd, 'meta_full_export.json'), out)
    _log('META_FULL_EXPORT', probes=len(probes), mode=out['mode'], ok=n_ok, fail=n_fail,
         stub=n_stub, skipped=n_skip, sec=out['elapsed_sec'])
    _export_cb(ContextInfo, bd, quick=not full)


def init(ContextInfo):
    print('[StockAnalysis][WBO_META_BUILD] v20261213b | 中文日志版 | 全量API探测 + 可转债(T+0)数据导出 | 不下单')
    _period = getattr(ContextInfo, 'period', None) or getattr(ContextInfo, 'cycle', None) or '?'
    print('[StockAnalysis][WBO_META][启动] init 入口 @%s ｜版本=v20261213b ｜周期=%s ｜主图=%s'
          % (time.strftime('%Y-%m-%d %H:%M:%S'), _period,
             getattr(ContextInfo, 'stockcode', '?') or '?'))
    print('[StockAnalysis][WBO_META][启动] init 首导出与模型周期无关：日线/1分钟都会立即导一次')
    ContextInfo.meta_bridge_dir = _bridge_dir()
    ContextInfo.meta_last_poll = 0
    ContextInfo.meta_hb_last = 0
    # run_time 在模拟模式不触发，只作为实盘模式补充（保留，不影响首导出）。
    _timer_ok = True
    try:
        ContextInfo.run_time('meta_poll', '%dnSecond' % META_TIMER_SEC,
                             '2020-01-01 00:00:00', 'SH')
    except Exception:
        try:
            ContextInfo.run_time('meta_poll', '%dnSecond' % META_TIMER_SEC,
                                 '2020-01-01 00:00:00')
        except Exception:
            _timer_ok = False
    print('[StockAnalysis][WBO_META][启动] run_time 注册=%s（模拟模式可能不触发，不依赖它）'
          % ('成功' if _timer_ok else '失败'))
    _log('INIT', bridge=ContextInfo.meta_bridge_dir,
         timer='%ds(work)/%ds(tick)' % (META_POLL_SEC, META_TIMER_SEC),
         driver='init_first_export+handlebar+run_time', probes=len(API_PROBES),
         period=_period)
    # ★ v20261206d：init 里直接导一次。实测第二个独立模型连 handlebar 都不触发，
    #   只把导出挂在定时器/handlebar 上会永远没有 meta_full_export.json。
    #   _probe 内部吞异常、111 个探测都是本地符号/轻量接口，init 里同步跑是安全的。
    try:
        print('[StockAnalysis][WBO_META][启动] 快探测 %d 项 + CB 前 %d 只（跳过 xtdata 超时等待，QMT 秒开）'
              % (len(_quick_probes()), MAX_CB_QUICK))
        meta_poll(ContextInfo, full=False)
        print('[StockAnalysis][WBO_META][启动] 首轮导出已结束；请查看下方 META_FULL_EXPORT / CB_EXPORT 两行')
    except Exception as e:
        _log('META_INIT_FAIL', reason=str(e)[:160])


def after_init(ContextInfo):
    """QMT 生命周期钩子：再打一条日志，便于区分「文件已加载 / init 没被调用」。"""
    print('[StockAnalysis][WBO_META][生命周期] after_init @%s（首导出已在 init 完成）'
          % time.strftime('%Y-%m-%d %H:%M:%S'))


def handlebar(ContextInfo):
    """600s 节流的续跑驱动 + 可观测心跳（首导出已在 init 完成）。"""
    now = time.time()
    if now - float(getattr(ContextInfo, 'meta_hb_last', 0) or 0) >= META_POLL_SEC:
        ContextInfo.meta_hb_last = now
        print('[StockAnalysis][WBO_META][心跳] handlebar 被调用 @%s（续跑驱动，600s 节流）'
              % time.strftime('%Y-%m-%d %H:%M:%S'))
    meta_poll(ContextInfo)


# ===== END OF WBO_Meta v20261213b =====
