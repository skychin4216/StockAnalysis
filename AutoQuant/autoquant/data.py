import pandas as pd
import numpy as np
import os
import sys
import time
from datetime import datetime, timedelta
from typing import Optional, Dict, List, Union
from abc import ABC, abstractmethod

try:
    from .logger import get_logger
except ImportError:  # pragma: no cover - supports direct script execution
    from logger import get_logger

logger = get_logger(__name__)


# yfinance/tushare/akshare 改为懒加载:
# yfinance 导入时会联网初始化(实测可达 30~60 秒), 顶层导入会拖垮 GUI 启动。
yf = None
ts = None
ak = None


def _get_yf():
    global yf
    if yf is None:
        try:
            import yfinance as _yf
            yf = _yf
        except ImportError:  # pragma: no cover - optional dependency
            yf = False
    return yf or None


def _get_ts():
    global ts
    if ts is None:
        try:
            import tushare as _ts
            ts = _ts
        except ImportError:  # pragma: no cover - optional dependency
            ts = False
    return ts or None


def _disable_system_proxy():
    """禁用 requests/urllib 对 Windows 系统代理的读取。

    背景：若 Windows 系统代理被设置为 127.0.0.1:12450 但代理软件未运行，
    requests/akshare 所有联网请求都会失败（连接被拒）。AKShare 数据源
    应为直连，这里通过环境变量 NO_PROXY=* 让 urllib 优先跳过代理
    （urllib 先查环境变量，未命中才读注册表系统代理），统一规避该问题。
    """
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        os.environ.pop(k, None)
    os.environ["NO_PROXY"] = "*"
    os.environ["no_proxy"] = "*"


def _get_ak():
    global ak
    if ak is None:
        try:
            import akshare as _ak
            ak = _ak
            _disable_system_proxy()  # akshare 直连，不读系统代理
        except ImportError:  # pragma: no cover - optional dependency
            ak = False
    return ak or None


class DataSource(ABC):
    @abstractmethod
    def get_price(self, symbol: str, start_date: str, end_date: str, frequency: str = 'D') -> pd.DataFrame:
        pass

    @abstractmethod
    def get_symbols(self, market: str = 'stock') -> List[str]:
        pass


class YahooDataSource(DataSource):
    def get_price(self, symbol: str, start_date: str, end_date: str, frequency: str = 'D') -> pd.DataFrame:
        yf = _get_yf()
        if yf is None:
            logger.error("yfinance is not installed. Install it or use source='csv'.")
            return pd.DataFrame()

        freq_map = {'D': '1d', 'W': '1wk', 'M': '1mo', '60min': '1h', '30min': '30m', '15min': '15m'}
        interval = freq_map.get(frequency, '1d')
        
        try:
            data = yf.download(symbol, start=start_date, end=end_date, interval=interval)
            if data.empty:
                logger.warning(f"No data found for {symbol}")
                return pd.DataFrame()
            
            data = data[['Open', 'High', 'Low', 'Close', 'Volume']]
            data.columns = ['open', 'high', 'low', 'close', 'volume']
            data['symbol'] = symbol
            data['date'] = data.index
            return data.reset_index(drop=True)
        except Exception as e:
            logger.error(f"Error fetching data from Yahoo: {e}")
            return pd.DataFrame()

    def get_symbols(self, market: str = 'stock') -> List[str]:
        return ['AAPL', 'GOOGL', 'MSFT', 'AMZN', 'TSLA']


class TushareDataSource(DataSource):
    def __init__(self, token: Optional[str] = None):
        ts = _get_ts()
        if ts is None:
            raise ImportError("tushare is not installed. Install it to use source='tushare'.")

        self.token = token or os.environ.get('TUSHARE_TOKEN')
        if self.token:
            ts.set_token(self.token)
        self.pro = ts.pro_api()

    def get_price(self, symbol: str, start_date: str, end_date: str, frequency: str = 'D') -> pd.DataFrame:
        freq_map = {'D': 'D', 'W': 'W', 'M': 'M'}
        freq = freq_map.get(frequency, 'D')
        
        try:
            data = self.pro.daily(ts_code=symbol, start_date=start_date, end_date=end_date)
            if data.empty:
                data = self.pro.weekly(ts_code=symbol, start_date=start_date, end_date=end_date) if freq == 'W' else data
                data = self.pro.monthly(ts_code=symbol, start_date=start_date, end_date=end_date) if freq == 'M' else data
            
            if not data.empty:
                data = data[['trade_date', 'open', 'high', 'low', 'close', 'vol']]
                data = data.rename(columns={'vol': 'volume', 'trade_date': 'date'})
                data['date'] = pd.to_datetime(data['date'])
                data['symbol'] = symbol
                return data.sort_values('date').reset_index(drop=True)
            return pd.DataFrame()
        except Exception as e:
            logger.error(f"Error fetching data from Tushare: {e}")
            return pd.DataFrame()

    def get_symbols(self, market: str = 'stock') -> List[str]:
        try:
            data = self.pro.stock_basic(exchange='', list_status='L', fields='ts_code')
            return data['ts_code'].tolist()
        except Exception as e:
            logger.error(f"Error getting symbols from Tushare: {e}")
            return []


class AKShareDataSource(DataSource):
    # 熔断器（2026-09-16 exe 卡顿根因修复）：exe 里 py_mini_racer.dll 缺失/
    # 网络异常时，akshare 每只 7s 超时 × 116 只 ≈ 13 分钟失败循环，界面
    # 长时间无响应。连续 N 只失败 → 熔断 M 分钟，期间直接返回空（走本地库）。
    _fail_streak = 0
    _breaker_until = 0.0

    @staticmethod
    def _compact_date(d: str) -> str:
        return d.replace('-', '')

    @staticmethod
    def _to_sina_symbol(symbol: str) -> str:
        """'600519.SH' -> 'sh600519'；无后缀按代码首位推断。"""
        code = symbol.split('.')[0]
        suffix = symbol.split('.')[1].lower() if '.' in symbol else ''
        if suffix in ('sh', 'sz', 'bj'):
            return suffix + code
        if code.startswith('6'):
            return 'sh' + code
        if code.startswith(('4', '8')):
            return 'bj' + code
        return 'sz' + code

    def get_price(self, symbol: str, start_date: str, end_date: str, frequency: str = 'D') -> pd.DataFrame:
        ak = _get_ak()
        if ak is None:
            logger.error("akshare is not installed. Install it to use source='akshare'.")
            return pd.DataFrame()

        start_c = self._compact_date(start_date)
        end_c = self._compact_date(end_date)
        freq_map = {'D': 'daily', 'W': 'weekly', 'M': 'monthly'}
        freq = freq_map.get(frequency, 'daily')

        # 熔断中：跳过 akshare（见类头注释），直接空数据走本地库
        if time.time() < AKShareDataSource._breaker_until:
            return pd.DataFrame()

        # 主通道：东财（重试1次，接口偶发断连）
        for attempt in range(2):
            try:
                data = ak.stock_zh_a_hist(symbol=symbol.split('.')[0], period=freq,
                                          start_date=start_c, end_date=end_c)
                if data is not None and not data.empty:
                    data = data[['日期', '开盘', '最高', '最低', '收盘', '成交量']]
                    data.columns = ['date', 'open', 'high', 'low', 'close', 'volume']
                    data['date'] = pd.to_datetime(data['date'])
                    data['symbol'] = symbol
                    AKShareDataSource._fail_streak = 0
                    return data.sort_values('date').reset_index(drop=True)
                break
            except Exception:
                time.sleep(0.15 * (attempt + 1))

        # 备用通道：新浪（仅日线）
        if freq == 'daily':
            try:
                data = ak.stock_zh_a_daily(symbol=self._to_sina_symbol(symbol),
                                           start_date=start_c, end_date=end_c, adjust='qfq')
                if data is not None and not data.empty:
                    data = data[['date', 'open', 'high', 'low', 'close', 'volume']].copy()
                    data['date'] = pd.to_datetime(data['date'])
                    data['symbol'] = symbol
                    AKShareDataSource._fail_streak = 0
                    return data.sort_values('date').reset_index(drop=True)
            except Exception as e:
                logger.error(f"Error fetching data from AKShare: {e}")
        # 失败熔断计数：连续 3 只无数据 → 熔断 15 分钟
        AKShareDataSource._fail_streak += 1
        if AKShareDataSource._fail_streak >= 3:
            AKShareDataSource._breaker_until = time.time() + 900
            logger.warning("AKShare 连续 %d 只失败，熔断 15 分钟（走本地库/缓存）"
                           % AKShareDataSource._fail_streak)
        logger.warning(f"No data found for {symbol}")
        return pd.DataFrame()

    def get_symbols(self, market: str = 'stock') -> List[str]:
        ak = _get_ak()
        if ak is None:
            logger.error("akshare is not installed. Install it to use source='akshare'.")
            return []

        try:
            data = ak.stock_zh_a_spot()
            return data['代码'].tolist()
        except Exception as e:
            logger.error(f"Error getting symbols from AKShare: {e}")
            return []


class CSVDataSource(DataSource):
    def __init__(self, data_dir: str = 'data'):
        self.data_dir = data_dir
        self._file_map = {}  # 文件名映射：代码 -> 完整文件名
    
    def _build_file_map(self):
        """构建文件名映射，支持带中文描述的文件名"""
        if not os.path.exists(self.data_dir):
            return
        
        for f in os.listdir(self.data_dir):
            if f.endswith('.csv'):
                # 从文件名提取股票代码
                # 格式: 600519.SH_贵州茅台-白酒龙头.csv 或 AAPL_苹果-科技龙头(美股).csv
                code = f.split('_')[0]  # 取第一部分作为代码
                self._file_map[code] = f
    
    def get_price(self, symbol: str, start_date: str, end_date: str, frequency: str = 'D') -> pd.DataFrame:
        try:
            # 构建文件映射
            if not self._file_map:
                self._build_file_map()
            
            # 查找文件
            file_name = self._file_map.get(symbol, f"{symbol}.csv")
            file_path = os.path.join(self.data_dir, file_name)
            
            if not os.path.exists(file_path):
                # 尝试直接使用symbol作为文件名
                file_path = os.path.join(self.data_dir, f"{symbol}.csv")
                if not os.path.exists(file_path):
                    logger.warning(f"CSV file not found for symbol: {symbol}")
                    return pd.DataFrame()
            
            data = pd.read_csv(file_path)
            data['date'] = pd.to_datetime(data['date'])
            
            start_dt = pd.to_datetime(start_date)
            end_dt = pd.to_datetime(end_date)
            data = data[(data['date'] >= start_dt) & (data['date'] <= end_dt)]
            
            data['symbol'] = symbol
            return data[['date', 'open', 'high', 'low', 'close', 'volume', 'symbol']].reset_index(drop=True)
        except Exception as e:
            logger.error(f"Error reading CSV file: {e}")
            return pd.DataFrame()

    def get_symbols(self, market: str = 'stock') -> List[str]:
        if not os.path.exists(self.data_dir):
            return []
        
        # 构建文件映射
        if not self._file_map:
            self._build_file_map()
        
        # 返回股票代码列表（不含中文描述）
        return list(self._file_map.keys())


class SQLiteDataSource(DataSource):
    """公共数据库数据源（StockAnalysis/data/market_data.db）。

    该库由 smalltools 侧统一维护（K线/公告/新闻/拟合参数），
    exe 与 smalltools 共用同一数据源，symbol 格式兼容：
    exe 用 '000338_SZ'，smalltools 用 'sz000338'，查询时自动映射。
    """

    def __init__(self, db_path: Optional[str] = None):
        if db_path is None:
            if getattr(sys, 'frozen', False):
                # exe 保鲜修复(2026-09-15)：frozen 模式 __file__ 指向 _MEIPASS 临时目录，
                # 库应放 exe 同级 data/（与 _market_db.DB_PATH 一致，启动时自动补数据）。
                db_path = os.path.join(
                    os.path.dirname(os.path.abspath(sys.executable)),
                    'data', 'market_data.db')
            else:
                # AutoQuant/autoquant/data.py → StockAnalysis 根目录的 data/market_data.db
                here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # AutoQuant
                db_path = os.path.join(os.path.dirname(here), 'data', 'market_data.db')
        self.db_path = db_path
        self._conn = None

    def _get_conn(self):
        if self._conn is None:
            import sqlite3
            if not os.path.exists(self.db_path):
                logger.warning(f"公共数据库不存在: {self.db_path}，请先运行 smalltools/_market_db.py --build")
                self._conn = False
            else:
                self._conn = sqlite3.connect(self.db_path)
                self._conn.row_factory = sqlite3.Row
        return self._conn

    @staticmethod
    def _to_secid(symbol: str) -> str:
        """exe symbol → smalltools secid。兼容四种格式：
        000338_SZ / 601969.SH（tushare）/ sh600519 / 000338（短代码）
        """
        s = symbol.strip().lower()
        if s.startswith(('sh', 'sz', 'bj')):
            return s
        if '_' in s:
            code, mkt = s.rsplit('_', 1)
            return mkt + code
        if '.' in s:
            code, mkt = s.rsplit('.', 1)
            return mkt + code
        if s.startswith('6'):
            return 'sh' + s
        if s.startswith(('4', '8')):
            return 'bj' + s
        return 'sz' + s

    @staticmethod
    def _norm_date(d) -> str:
        """'20260813' 或 datetime → 'YYYY-MM-DD'。"""
        if hasattr(d, 'strftime'):
            return d.strftime('%Y-%m-%d')
        s = str(d)
        if len(s) == 8 and s.isdigit():
            return f"{s[:4]}-{s[4:6]}-{s[6:]}"
        return s[:10]

    def get_price(self, symbol: str, start_date: str, end_date: str, frequency: str = 'D') -> pd.DataFrame:
        conn = self._get_conn()
        if not conn:
            return pd.DataFrame()
        secid = self._to_secid(symbol)
        start, end = self._norm_date(start_date), self._norm_date(end_date)
        try:
            rows = conn.execute(
                "SELECT date,open,high,low,close,volume FROM kline"
                " WHERE secid=? AND date>=? AND date<=? ORDER BY date",
                (secid, start, end)).fetchall()
        except Exception as e:
            logger.error(f"公共数据库查询失败 {secid}: {e}")
            return pd.DataFrame()
        if not rows:
            return pd.DataFrame()
        data = pd.DataFrame([dict(r) for r in rows])
        data['date'] = pd.to_datetime(data['date'])
        data['symbol'] = symbol
        data = data[['date', 'open', 'high', 'low', 'close', 'volume', 'symbol']]
        # 周/月线重采样（公共库为日K，按周/月聚合）
        if frequency == 'W':
            data = data.set_index('date').resample('W').agg(
                {'open': 'first', 'high': 'max', 'low': 'min', 'close': 'last', 'volume': 'sum'}).dropna()
            data = data.reset_index()
        elif frequency == 'M':
            data = data.set_index('date').resample('M').agg(
                {'open': 'first', 'high': 'max', 'low': 'min', 'close': 'last', 'volume': 'sum'}).dropna()
            data = data.reset_index()
        return data.reset_index(drop=True)

    def get_symbols(self, market: str = 'stock') -> List[str]:
        conn = self._get_conn()
        if not conn:
            return []
        # 排除指数（sh000001/sz399001 等），返回短代码（与 CSVDataSource 一致）
        try:
            rows = conn.execute(
                "SELECT DISTINCT secid FROM kline"
                " WHERE secid NOT IN ('sh000001','sh000300','sh000905','sh000688',"
                " 'sz399001','sz399006','sz399300','sz399905') ORDER BY secid").fetchall()
            return [r[0][2:] for r in rows]
        except Exception as e:
            logger.error(f"公共数据库读取标的失败: {e}")
            return []


class DataFeed:
    def __init__(self, source: str = 'yahoo', **kwargs):
        self.source_map = {
            'yahoo': YahooDataSource,
            'tushare': TushareDataSource,
            'akshare': AKShareDataSource,
            'csv': CSVDataSource,
            'sqlite': SQLiteDataSource,
        }
        self.source = source.lower()
        self.datasource = self._create_datasource(**kwargs)
        logger.info(f"DataFeed initialized with {self.source} source")

    def _create_datasource(self, **kwargs) -> DataSource:
        if self.source not in self.source_map:
            raise ValueError(f"Unsupported data source: {self.source}")
        return self.source_map[self.source](**kwargs)

    def get_price(self, symbol: str, start_date: str, end_date: str, frequency: str = 'D') -> pd.DataFrame:
        return self.datasource.get_price(symbol, start_date, end_date, frequency)

    def get_prices(self, symbols: List[str], start_date: str, end_date: str, frequency: str = 'D') -> Dict[str, pd.DataFrame]:
        result = {}
        for symbol in symbols:
            data = self.get_price(symbol, start_date, end_date, frequency)
            if not data.empty:
                result[symbol] = data
            else:
                logger.warning(f"No data for {symbol}")
        return result

    def get_symbols(self, market: str = 'stock') -> List[str]:
        return self.datasource.get_symbols(market)

    def save_to_csv(self, data: pd.DataFrame, symbol: str, data_dir: str = 'data'):
        os.makedirs(data_dir, exist_ok=True)
        file_path = os.path.join(data_dir, f"{symbol}.csv")
        data.to_csv(file_path, index=False)
        logger.info(f"Data saved to {file_path}")

    @staticmethod
    def preprocess_data(data: pd.DataFrame) -> pd.DataFrame:
        df = data.copy()
        df['returns'] = df['close'].pct_change()
        df['log_returns'] = np.log(df['close'] / df['close'].shift(1))
        df['volatility'] = df['returns'].rolling(window=20).std() * np.sqrt(252)
        df['sma_20'] = df['close'].rolling(window=20).mean()
        df['sma_60'] = df['close'].rolling(window=60).mean()
        previous_close = df['close'].shift(1)
        true_range = pd.concat(
            [
                df['high'] - df['low'],
                (df['high'] - previous_close).abs(),
                (df['low'] - previous_close).abs(),
            ],
            axis=1,
        ).max(axis=1)
        df['atr'] = true_range.rolling(window=14).mean()
        return df.dropna()
