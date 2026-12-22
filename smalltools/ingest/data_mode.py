# -*- coding: utf-8 -*-
"""全局数据模式开关（2026-10-09）。

BACKTEST = 模拟/回溯：允许离线缓存源（kline_store + 腾讯/新浪 免费行情）做历史/仿真。
LIVE     = 实盘：只走券商 api，禁止腾讯/新浪/东财等免费源（保证 exe / smalltool 与实盘一致动作）。

所有 smalltools 行情抓取前先 check_live()；core/market_data.py 委托本模块作为唯一开关。
设置：DataMode.set_mode("live") + DataMode.set_broker(broker_api)；或环境变量 STOCK_DATA_MODE=live。
"""
import os

BACKTEST = "backtest"
LIVE = "live"
_MODE = os.environ.get("STOCK_DATA_MODE", BACKTEST)
if _MODE not in (BACKTEST, LIVE):
    _MODE = BACKTEST
_BROKER = None


class LiveModeRequiresBroker(RuntimeError):
    pass


def set_mode(mode):
    global _MODE
    assert mode in (BACKTEST, LIVE), mode
    _MODE = mode


def get_mode():
    return _MODE


def set_broker(b):
    global _BROKER
    _BROKER = b


def get_broker():
    return _BROKER


def is_live():
    return _MODE == LIVE


def check_live(source):
    """免费源（腾讯/新浪/东财...）在 LIVE 模式一律拒绝，强制走券商 api。"""
    if _MODE == LIVE and source != "broker":
        raise LiveModeRequiresBroker(
            "LIVE(实盘)模式禁止免费源(%s)，请经券商 api 获取（DataMode.set_broker + get_realtime）" % source
        )
