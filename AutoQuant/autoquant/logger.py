"""
AutoQuant 日志系统模块

提供统一的日志记录功能，支持：
- 文件日志
- 控制台日志
- 远程日志服务
- 日志级别控制
- 结构化日志输出

使用方法：
    from autoquant.logger import setup_logger, get_logger
    
    # 初始化日志系统
    setup_logger(log_level='DEBUG', log_file='autoquant.log')
    
    # 获取日志实例
    logger = get_logger(__name__)
    logger.info("应用启动")
    logger.error("发生错误", exc_info=True)
"""

import os
import sys
import logging
import logging.handlers
from datetime import datetime
from typing import Optional

# 全局日志配置
LOG_LEVELS = {
    'DEBUG': logging.DEBUG,
    'INFO': logging.INFO,
    'WARNING': logging.WARNING,
    'ERROR': logging.ERROR,
    'CRITICAL': logging.CRITICAL
}

# 默认配置
DEFAULT_LOG_LEVEL = 'INFO'
DEFAULT_LOG_FILE = 'autoquant.log'
LOG_FORMAT = '%(asctime)s - %(name)s - %(levelname)s - %(module)s:%(lineno)d - %(message)s'
LOG_DATE_FORMAT = '%Y-%m-%d %H:%M:%S'

# 日志目录
# - PyInstaller 打包(exe)模式: __file__ 落在 %TEMP%\_MEI* 临时目录, 无意义
#   → 写到 exe 所在路径下的 output/ 文件夹
# - 解释器模式: 保持项目根目录下的 logs/
def _resolve_log_dir() -> str:
    if getattr(sys, 'frozen', False):
        base = os.path.dirname(os.path.abspath(sys.executable))
        return os.path.join(base, 'output')
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'logs')


LOG_DIR = _resolve_log_dir()


class AutoQuantLogger:
    """AutoQuant日志系统核心类"""
    
    _instance = None
    _logger = None
    
    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._logger = None
        return cls._instance
    
    def initialize(self, log_level: str = 'INFO', log_file: str = DEFAULT_LOG_FILE,
                   console_output: bool = False, max_file_size: int = 10*1024*1024,
                   backup_count: int = 5):
        """
        初始化日志系统
        
        Args:
            log_level: 日志级别 (DEBUG, INFO, WARNING, ERROR, CRITICAL)
            log_file: 日志文件名
            console_output: 是否输出到控制台
            max_file_size: 单个日志文件最大大小（字节）
            backup_count: 备份日志文件数量
        """
        # 创建日志目录
        os.makedirs(LOG_DIR, exist_ok=True)
        
        # 创建根日志器
        self._logger = logging.getLogger('AutoQuant')
        self._logger.setLevel(LOG_LEVELS.get(log_level.upper(), logging.INFO))
        
        # 避免重复添加处理器
        if self._logger.handlers:
            return
        
        # 创建格式化器
        formatter = logging.Formatter(LOG_FORMAT, LOG_DATE_FORMAT)
        
        # 文件处理器（轮转）
        file_path = os.path.join(LOG_DIR, log_file)
        file_handler = logging.handlers.RotatingFileHandler(
            file_path,
            maxBytes=max_file_size,
            backupCount=backup_count,
            encoding='utf-8'
        )
        file_handler.setFormatter(formatter)
        self._logger.addHandler(file_handler)
        
        # 控制台处理器
        if console_output:
            console_handler = logging.StreamHandler(sys.stdout)
            console_handler.setFormatter(formatter)
            self._logger.addHandler(console_handler)
        
        # 记录初始化信息
        self._logger.info("="*60)
        self._logger.info(f"AutoQuant 日志系统初始化完成")
        self._logger.info(f"日志级别: {log_level}")
        self._logger.info(f"日志文件: {file_path}")
        self._logger.info(f"最大文件大小: {max_file_size/1024/1024:.1f} MB")
        self._logger.info(f"备份文件数: {backup_count}")
        self._logger.info("="*60)
    
    def get_logger(self, name: str) -> logging.Logger:
        """
        获取指定名称的日志器
        
        Args:
            name: 日志器名称
        
        Returns:
            日志器实例
        """
        if self._logger is None:
            self.initialize()
        
        child_logger = logging.getLogger(f'AutoQuant.{name}')
        child_logger.propagate = True
        return child_logger
    
    def log_exception(self, exc_type, exc_value, exc_traceback, context: str = ""):
        """
        记录异常信息
        
        Args:
            exc_type: 异常类型
            exc_value: 异常值
            exc_traceback: 异常追踪
            context: 上下文信息
        """
        if self._logger is None:
            self.initialize()
        
        self._logger.error(f"异常发生 - {context}", exc_info=(exc_type, exc_value, exc_traceback))
    
    def get_log_file_path(self) -> str:
        """获取日志文件路径"""
        return os.path.join(LOG_DIR, DEFAULT_LOG_FILE)


def setup_logger(log_level: str = 'INFO', log_file: str = DEFAULT_LOG_FILE,
                 console_output: bool = True) -> None:
    """
    设置日志系统（便捷函数）
    
    Args:
        log_level: 日志级别
        log_file: 日志文件名
        console_output: 是否输出到控制台
    """
    logger = AutoQuantLogger()
    logger.initialize(log_level, log_file, console_output)


def get_logger(name: str) -> logging.Logger:
    """
    获取日志器（便捷函数）
    
    Args:
        name: 日志器名称
    
    Returns:
        日志器实例
    """
    logger = AutoQuantLogger()
    return logger.get_logger(name)


def log_uncaught_exception(exc_type, exc_value, exc_traceback):
    """
    捕获未处理的异常并记录日志
    
    Args:
        exc_type: 异常类型
        exc_value: 异常值
        exc_traceback: 异常追踪
    """
    logger = AutoQuantLogger()
    logger.log_exception(exc_type, exc_value, exc_traceback, "未处理异常")
    
    # 调用默认处理程序
    sys.__excepthook__(exc_type, exc_value, exc_traceback)


# 设置全局异常捕获
sys.excepthook = log_uncaught_exception


# 数据服务状态类
class DataServiceStatus:
    """数据服务状态管理"""
    
    def __init__(self):
        self.is_running = False
        self.start_time = None
        self.last_access_time = None
        self.request_count = 0
        self.error_count = 0
    
    def start(self):
        """启动服务"""
        self.is_running = True
        self.start_time = datetime.now()
        self.last_access_time = self.start_time
        logger = get_logger('DataService')
        logger.info("数据服务启动")
    
    def stop(self):
        """停止服务"""
        self.is_running = False
        logger = get_logger('DataService')
        logger.info("数据服务停止")
    
    def record_request(self):
        """记录请求"""
        self.request_count += 1
        self.last_access_time = datetime.now()
    
    def record_error(self):
        """记录错误"""
        self.error_count += 1
    
    def get_status(self) -> dict:
        """获取服务状态"""
        return {
            'is_running': self.is_running,
            'start_time': self.start_time.isoformat() if self.start_time else None,
            'last_access_time': self.last_access_time.isoformat() if self.last_access_time else None,
            'request_count': self.request_count,
            'error_count': self.error_count
        }


# 全局数据服务状态
_data_service_status = DataServiceStatus()


def get_data_service_status() -> DataServiceStatus:
    """获取数据服务状态实例"""
    return _data_service_status


# 日志装饰器
def log_function_call(logger_name: str = 'decorator'):
    """
    装饰器：记录函数调用日志
    
    Args:
        logger_name: 日志器名称
    """
    def decorator(func):
        logger = get_logger(logger_name)
        
        def wrapper(*args, **kwargs):
            logger.debug(f"调用函数: {func.__name__}")
            try:
                result = func(*args, **kwargs)
                logger.debug(f"函数 {func.__name__} 执行成功")
                return result
            except Exception as e:
                logger.error(f"函数 {func.__name__} 执行失败: {str(e)}", exc_info=True)
                raise
        return wrapper
    return decorator


if __name__ == '__main__':
    # 测试日志系统
    setup_logger(log_level='DEBUG')
    
    logger = get_logger('test')
    logger.debug("调试信息")
    logger.info("普通信息")
    logger.warning("警告信息")
    logger.error("错误信息")
    logger.critical("严重错误")
    
    # 测试异常记录
    try:
        raise ValueError("测试异常")
    except ValueError:
        logger.exception("捕获到异常")
    
    print(f"日志文件位置: {os.path.join(LOG_DIR, DEFAULT_LOG_FILE)}")
