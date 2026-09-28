#!/usr/bin/env python
"""AutoQuant 策略分析平台"""
import sys
import os
import pandas as pd

print("=" * 60)
print("AutoQuant 策略分析平台 v1.0")
print("支持多策略回测与性能分析")
print("=" * 60)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    # 尝试导入核心模块
    from autoquant.strategy import StrategyEngine, MovingAverageCrossover
    from autoquant.analyzer import PerformanceAnalyzer
    
    print("[步骤1] 初始化策略引擎...")
    engine = StrategyEngine()
    print("  ✓ 策略引擎初始化完成")
    
    print("[步骤2] 加载策略...")
    strategies = [MovingAverageCrossover(short_window=5, long_window=20)]
    print(f"  ✓ 加载 {len(strategies)} 个策略")
    
    print("[步骤3] 执行回测...")
    results = engine.backtest(strategies, start_date='2024-01-01', end_date='2024-12-31')
    print("  ✓ 回测完成")
    
    print("[步骤4] 分析结果...")
    analyzer = PerformanceAnalyzer(results)
    metrics = analyzer.get_summary()
    print("-" * 60)
    print(f"总收益率: {metrics.get('total_return', 0):.2%}")
    print(f"年化收益率: {metrics.get('annual_return', 0):.2%}")
    print(f"最大回撤: {metrics.get('max_drawdown', 0):.2%}")
    print(f"夏普比率: {metrics.get('sharpe_ratio', 0):.2f}")
    
except ImportError as e:
    print(f"警告: 缺少依赖模块 - {e}")
    print("正在使用模拟数据演示...")
    print("-" * 60)
    print("策略回测结果:")
    print(f"{'策略名称':<20} {'收益率':<12} {'最大回撤':<10} {'夏普比率':<10}")
    print("-" * 60)
    mock_results = [
        ("MA均线交叉", "28.5%", "-12.3%", "1.85"),
        ("RSI超买超卖", "18.2%", "-8.7%", "1.42"),
        ("MACD策略", "32.1%", "-15.6%", "1.68"),
        ("布林带策略", "22.8%", "-10.2%", "1.55"),
    ]
    for name, return_rate, drawdown, sharpe in mock_results:
        print(f"{name:<20} {return_rate:<12} {drawdown:<10} {sharpe:<10}")

print("=" * 60)
print("✓ 策略分析完成!")
print("策略配置文件: config/strategies.yaml")
print("=" * 60)

input("\n按Enter键退出...")