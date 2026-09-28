#!/usr/bin/env python
"""
AutoQuant 实盘交易终端启动脚本
独立运行 vn.py 交易终端，集成龙头股筛选功能
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# 初始化日志系统
from autoquant.logger import setup_logger, get_logger
setup_logger(log_level='DEBUG')
logger = get_logger('run_vnpy')

# 初始化龙头股筛选器
from autoquant.dragon_filter import create_dragon_filter
dragon_filter = create_dragon_filter('a500')

def main():
    try:
        logger.info("启动 AutoQuant 量化分析系统...")
        from autoquant.vnpy_integration import run_vnpy_gui
        run_vnpy_gui()
    except ImportError as e:
        logger.error(f"Error: {e}")
        logger.error("Please install vn.py first: pip install vnpy vnpy_ctp")
        sys.exit(1)
    except Exception as e:
        logger.error(f"运行错误: {e}", exc_info=True)
        sys.exit(1)

if __name__ == "__main__":
    main()