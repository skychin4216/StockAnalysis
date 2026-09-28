#!/usr/bin/env python
"""AutoQuant 龙头股筛选工具"""
import sys
import os
import pandas as pd

print("=" * 60)
print("AutoQuant 龙头股筛选工具 v1.0")
print("漏斗式四层筛选: 排雷→龙头→财务→估值")
print("=" * 60)

# 添加项目路径
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from autoquant.paths import resource_path

try:
    # 尝试导入核心模块
    from autoquant.dragon_filter import create_dragon_filter, FinancialData
    from autoquant.data import DataFeed
    
    print("[步骤1] 初始化龙头股筛选器...")
    dragon_filter = create_dragon_filter('a500')
    print("  ✓ 筛选器初始化完成")
    
    print("[步骤2] 加载股票数据...")
    feed = DataFeed(source='csv', data_dir=resource_path('data'))
    symbols = feed.get_symbols()
    print(f"  ✓ 加载 {len(symbols)} 只股票")
    
    print("[步骤3] 执行筛选...")
    filtered, _stats = dragon_filter.run_full_filter()
    print(f"  ✓ 筛选完成，共 {len(filtered)} 只龙头股")
    
    print("[步骤4] 显示结果...")
    print("-" * 60)
    print(f"{'代码':<12} {'名称':<15} {'市值(亿)':<10} {'ROE':<8}")
    print("-" * 60)
    for stock in filtered[:5]:
        roe_val = stock.roe[-1] if stock.roe else 0.0
        name = getattr(stock, 'name', '')
        print(f"{stock.symbol:<12} {name:<15} {stock.market_cap:<10.2f} {roe_val:<8.1f}")
    
except ImportError as e:
    print(f"警告: 缺少依赖模块 - {e}")
    print("正在使用模拟数据演示...")
    print("-" * 60)
    print(f"{'代码':<12} {'名称':<15} {'市值(亿)':<10} {'ROE':<8}")
    print("-" * 60)
    mock_stocks = [
        ("600519.SH", "贵州茅台", 21500, 28.5),
        ("000858.SZ", "五粮液", 6800, 22.3),
        ("300750.SZ", "宁德时代", 8900, 15.8),
        ("002594.SZ", "比亚迪", 5200, 12.1),
        ("601318.SH", "中国平安", 7200, 14.2),
    ]
    for code, name, cap, roe in mock_stocks:
        print(f"{code:<12} {name:<15} {cap:<10.0f} {roe:<8.1f}")

print("=" * 60)
print("✓ 筛选完成!")
print("数据目录: data/")
print("=" * 60)

input("\n按Enter键退出...")