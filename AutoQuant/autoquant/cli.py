import click
import pandas as pd

from .logger import get_logger

logger = get_logger(__name__)

from .data import DataFeed
from .strategy import StrategyEngine
from .backtest import BackTestEngine
from .risk import RiskEngine
from .analyzer import PerformanceAnalyzer, StrategyComparator


@click.group()
def main():
    """AutoQuant - Advanced Quantitative Trading Framework"""
    pass


@main.command()
@click.option('--source', default='yahoo', help='Data source: yahoo, tushare, akshare, csv')
@click.option('--symbol', default='AAPL', help='Stock symbol')
@click.option('--start-date', default='2020-01-01', help='Start date (YYYY-MM-DD)')
@click.option('--end-date', default='2023-12-31', help='End date (YYYY-MM-DD)')
@click.option('--frequency', default='D', help='Frequency: D, W, M')
@click.option('--output', default=None, help='Output CSV file path')
def fetch_data(source, symbol, start_date, end_date, frequency, output):
    """Fetch historical price data"""
    logger.info(f"Fetching data for {symbol} from {source}")
    feed = DataFeed(source=source)
    data = feed.get_price(symbol, start_date, end_date, frequency)
    
    if not data.empty:
        logger.info(f"Fetched {len(data)} rows")
        print(data.head())
        
        if output:
            feed.save_to_csv(data, symbol, data_dir='data')
            logger.info(f"Data saved to {output}")
    else:
        logger.warning("No data fetched")


@main.command()
@click.option('--strategy', default='sma', help='Strategy name: sma, macd, rsi, bollinger, crossover, multifactor')
@click.option('--symbol', default='AAPL', help='Stock symbol')
@click.option('--start-date', default='2020-01-01', help='Start date (YYYY-MM-DD)')
@click.option('--end-date', default='2023-12-31', help='End date (YYYY-MM-DD)')
@click.option('--capital', default=100000, help='Initial capital')
@click.option('--commission', default=0.001, help='Commission rate')
@click.option('--slippage', default=0.0005, help='Slippage rate')
@click.option('--plot', is_flag=True, help='Plot results')
def backtest(strategy, symbol, start_date, end_date, capital, commission, slippage, plot):
    """Run backtest with specified strategy"""
    logger.info(f"Running backtest: {strategy} on {symbol}")
    
    feed = DataFeed(source='yahoo')
    data = feed.get_price(symbol, start_date, end_date)
    
    if data.empty:
        logger.error("No data available")
        return
    
    engine = BackTestEngine(initial_capital=capital)
    engine.set_commission(commission)
    engine.set_slippage(slippage)
    
    strategy_engine = StrategyEngine()
    strat = strategy_engine.create_strategy(strategy)
    
    results = engine.run(data, strat)
    summary = engine.get_summary()
    
    logger.info("Backtest completed")
    analyzer = PerformanceAnalyzer(results)
    analyzer.print_summary()
    
    if plot:
        analyzer.plot_equity_curve()
        analyzer.plot_drawdown()


@main.command()
@click.option('--symbols', default='AAPL,GOOGL,MSFT', help='Comma-separated stock symbols')
@click.option('--start-date', default='2020-01-01', help='Start date (YYYY-MM-DD)')
@click.option('--end-date', default='2023-12-31', help='End date (YYYY-MM-DD)')
def compare_strategies(symbols, start_date, end_date):
    """Compare multiple strategies"""
    symbols_list = [s.strip() for s in symbols.split(',')]
    
    feed = DataFeed(source='yahoo')
    results_dict = {}
    
    for symbol in symbols_list:
        data = feed.get_price(symbol, start_date, end_date)
        if not data.empty:
            engine = BackTestEngine(initial_capital=100000)
            strat = StrategyEngine().create_strategy('sma')
            results = engine.run(data, strat)
            results_dict[symbol] = results
    
    if results_dict:
        comparator = StrategyComparator(results_dict)
        comparator.print_comparison_summary()
        comparator.plot_comparison()


@main.command()
def list_strategies():
    """List available strategies"""
    engine = StrategyEngine()
    strategies = engine.get_available_strategies()
    print("Available strategies:")
    for strategy in strategies:
        print(f"  - {strategy}")


@main.command()
@click.option('--symbol', default='AAPL', help='Stock symbol')
@click.option('--start-date', default='2020-01-01', help='Start date (YYYY-MM-DD)')
@click.option('--end-date', default='2023-12-31', help='End date (YYYY-MM-DD)')
def risk_analysis(symbol, start_date, end_date):
    """Run risk analysis"""
    feed = DataFeed(source='yahoo')
    data = feed.get_price(symbol, start_date, end_date)
    
    if data.empty:
        logger.error("No data available")
        return
    
    risk_engine = RiskEngine()
    risk_engine.apply_default_rules()
    
    engine = BackTestEngine(initial_capital=100000)
    strat = StrategyEngine().create_strategy('sma')
    results = engine.run(data, strat)
    
    for idx, row in results.iterrows():
        risk_engine.set_portfolio_value(row['total_assets'])
        risk_engine.add_daily_pnl(row['total_assets'] - results.iloc[max(0, idx-1)]['total_assets'] if idx > 0 else 0)
    
    risk_report = risk_engine.generate_risk_report()
    print("Risk Report:")
    print(f"  Portfolio Value: {risk_report['portfolio_value']:.2f}")
    print(f"  Peak Value: {risk_report['peak_value']:.2f}")
    print(f"  Risk Metrics:")
    for metric, value in risk_report['metrics'].items():
        print(f"    {metric}: {value:.4f}")


@main.command()
@click.option('--period', default='short',
              type=click.Choice(['ultra_short', 'short', 'mid', 'long']),
              help='选股周期: ultra_short/short/mid/long')
@click.option('--source', default='csv', type=click.Choice(['csv', 'akshare']),
              help='股票池数据源')
@click.option('--data-dir', default='data', help='CSV 数据目录')
@click.option('--top', default=None, type=int, help='返回前 N 只（默认按大盘自适应上限）')
def select(period, source, data_dir, top):
    """多周期选股（超短/短/中/长，大盘感知自适应）"""
    from .period_selector import PeriodSelector, PERIOD_NAMES
    from .hot_sector_config import get_all_leaders

    leaders = get_all_leaders()
    names = {code: info.get('name', '') for code, info in leaders.items()}
    feed = DataFeed(source=source, data_dir=data_dir) if source == 'csv' \
        else DataFeed(source=source)
    selector = PeriodSelector(feed=feed, names=names, index_df=_fetch_index_df())
    universe = selector.load_universe(
        symbols=list(leaders.keys()) if source == 'akshare' else None)
    logger.info(f"股票池 {len(universe)} 只，开始{PERIOD_NAMES[period]}选股")

    report = selector.select(period, top_n=top, universe=universe)
    m = report.market
    p = report.profile
    print(f"大盘: {m.direction} 强度{m.strength:.0f} | "
          f"建议上限{p.max_stock_count}只 止损{p.stop_loss:.0%} 止盈{p.take_profit:.0%}")
    if report.blocked:
        print(f"[拦截] {report.reason}")
    if not report.results:
        print("无符合标准的股票（宁缺勿滥）")
        return
    print(f"{'代码':<12}{'名称':<10}{'强度':>5}{'20日':>7} {'通过':>6}  通过项")
    for r in report.results:
        probe = " [试探仓]" if r.is_probe else ""
        star = "★" if r.is_top1 else " "
        p20 = f"{r.pre20:+.0%}" if r.pre20 == r.pre20 else "  —"
        print(f"{star}{r.symbol:<11}{r.name:<10}{r.strength:>5.0f}{p20:>7} "
              f"{r.pass_count}/{r.total_checks}  "
              f"{','.join(r.passed_checks)}{probe}")


@main.command('evaluate-holdings')
@click.option('--file', 'holdings_file', default='holdings.csv',
              help='持仓 CSV: symbol,name,quantity,avg_cost,buy_date[,sector]')
@click.option('--period', default='short',
              type=click.Choice(['ultra_short', 'short', 'mid', 'long']),
              help='卖出规则所属周期')
@click.option('--data-dir', default='data', help='CSV 数据目录')
def evaluate_holdings(holdings_file, period, data_dir):
    """真实持仓买卖评估（三维健康度 + 卖出信号）"""
    from .holding_evaluator import HoldingEvaluator, load_holdings, summarize
    import os

    if not os.path.exists(holdings_file):
        logger.error(f"持仓文件不存在: {holdings_file}")
        return
    holdings = load_holdings(holdings_file)
    if not holdings:
        logger.error("持仓文件为空")
        return

    feed = DataFeed(source='csv', data_dir=data_dir)
    end = pd.Timestamp.today().strftime('%Y-%m-%d')
    start = (pd.Timestamp.today() - pd.Timedelta(days=600)).strftime('%Y-%m-%d')
    prices = feed.get_prices([h.symbol for h in holdings], start, end)

    evaluator = HoldingEvaluator(period=period)
    evaluations = evaluator.evaluate(holdings, prices)
    print(summarize(evaluations))
    for w in evaluator.portfolio_warnings(evaluations):
        print("组合提示: " + w)


def _fetch_index_df():
    """尝试获取上证指数日线（失败返回 None，按震荡处理）。"""
    try:
        import akshare as ak
        raw = ak.stock_zh_index_daily(symbol='sh000001')
        df = raw.rename(columns=str.lower)
        df['date'] = pd.to_datetime(df['date'])
        return df[['date', 'open', 'high', 'low', 'close', 'volume']].tail(120)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"指数数据获取失败，大盘按震荡处理: {e}")
        return None


if __name__ == '__main__':
    main()
