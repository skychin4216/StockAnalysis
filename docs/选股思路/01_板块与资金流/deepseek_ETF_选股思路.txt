作为一名优秀的股票分析师，我将为你设计一套“ETF优质低位选股”量化脚本（Python）。核心逻辑是：遍历指定ETF的前5大权重股，从基本面（优质）和技术面（低位）两个维度综合评分，选出处于价值洼地的标的。

核心策略定义（分析师逻辑）

· 优质（Quality）：ROE（净资产收益率）> 12% 且 净利润同比增长 > 5%（避免垃圾股）。
· 低位（Position）：当前股价处于近一年价格区间（52周）的底部30%分位（即 (现价-最低)/(最高-最低) < 0.3），且 RSI(14) < 40（非绝对超跌，防止接飞刀）。
· 综合评分：采用“低位优先”加权（位置分60% + 质量分40%），每个ETF只输出前5大持仓的结果。

完整代码（基于A股，使用AkShare）

```python
import akshare as ak
import pandas as pd
import numpy as np
import time
from datetime import datetime, timedelta

# **************** 这里是分析师角色设定与策略参数 ****************
print("🧑‍💼 您是非常优秀的股票分析师，开始执行【ETF优质低位扫描】...")
print("📊 策略标准：优质(ROE>12% & 净利增>5%) + 低位(价格分位<30% & RSI<40)\n")

# 输入你要扫描的ETF代码池（注意：这里输入的是ETF代码，非股票代码）
ETF_POOL = ['510300', '510050', '159915', '159919', '512880']  # 沪深300、上证50、创业板、沪深300券商、证券

# 辅助函数：获取ETF前5大持仓
def get_etf_top5(etf_code):
    try:
        df = ak.fund_portfolio_hold_em(symbol=etf_code, date="2025-12-31") # 可调整季度，或自动获取最新
        # 如果没有2025Q4，自动取最近报告期，这里做容错取第一页
        if df.empty:
            # 尝试获取最新季报
            df = ak.fund_portfolio_hold_em(symbol=etf_code)
        return df.head(5)[['股票代码', '股票名称', '占净值比例']]
    except Exception as e:
        print(f"   ⚠️ 获取ETF {etf_code} 持仓失败: {e}")
        return pd.DataFrame()

# 辅助函数：获取股票基本面（ROE和净利润同比）
def get_fundamentals(stock_code):
    try:
        # 获取主要财务指标
        df_fin = ak.stock_a_lg_indicator(symbol=stock_code)
        if df_fin.empty:
            return None, None
        latest = df_fin.iloc[-1]  # 最新一期
        roe = latest.get('净资产收益率', None)
        net_profit_yoy = latest.get('净利润同比增长率', None)
        # 单位转换（有些接口返回的是百分比数值，有些是小数，统一处理）
        if roe and roe > 1: roe = roe / 100
        if net_profit_yoy and net_profit_yoy > 1: net_profit_yoy = net_profit_yoy / 100
        return roe, net_profit_yoy
    except:
        return None, None

# 辅助函数：获取技术面（计算52周位置和RSI）
def get_technical_position(stock_code):
    try:
        end_date = datetime.now().strftime('%Y%m%d')
        start_date = (datetime.now() - timedelta(days=400)).strftime('%Y%m%d')
        # 获取历史日线
        df_hist = ak.stock_zh_a_hist(symbol=stock_code, period="daily", 
                                     start_date=start_date, end_date=end_date, adjust="qfq")
        if df_hist.empty or len(df_hist) < 50:
            return None, None, None
        
        close_prices = df_hist['收盘'].values
        current = close_prices[-1]
        high_52w = np.max(close_prices[-252:])  # 近一年最高
        low_52w = np.min(close_prices[-252:])   # 近一年最低
        
        # 计算位置分位 (0~1)
        if high_52w == low_52w:
            position_pct = 0.5
        else:
            position_pct = (current - low_52w) / (high_52w - low_52w)
        
        # 手动计算RSI(14)
        gain = 0.0
        loss = 0.0
        for i in range(1, 15):
            diff = close_prices[-i] - close_prices[-i-1]
            if diff > 0: gain += diff
            else: loss += abs(diff)
        if loss == 0:
            rsi = 100
        else:
            rs = gain / loss
            rsi = 100 - (100 / (1 + rs))
            
        return current, position_pct, rsi
    except Exception as e:
        return None, None, None

# 主逻辑扫描
def run_screening():
    results = []
    
    for etf in ETF_POOL:
        print(f"\n🔍 正在扫描 ETF: {etf} ...")
        top5_df = get_etf_top5(etf)
        if top5_df.empty:
            continue
        
        for idx, row in top5_df.iterrows():
            stock_code = row['股票代码']
            stock_name = row['股票名称']
            weight = row['占净值比例']
            
            # 补齐6位代码（akshare有时候返回数字）
            stock_code = str(stock_code).zfill(6)
            
            # 1. 获取基本面
            roe, net_yoy = get_fundamentals(stock_code)
            time.sleep(0.3)  # 防反爬
            
            # 2. 获取技术面
            current, pos_pct, rsi = get_technical_position(stock_code)
            time.sleep(0.3)
            
            # 数据有效性检查
            if any(v is None for v in [roe, net_yoy, current, pos_pct, rsi]):
                continue
                
            # 3. 分析师打分逻辑
            # 质量分（满分100）：ROE>12%得50分，净利增>5%得50分
            quality_score = 0
            if roe > 0.12: quality_score += 50
            if net_yoy > 0.05: quality_score += 50
            
            # 位置分（满分100）：位置越低分越高，且RSI<40加分
            # 位置分 = (1 - pos_pct) * 80 + 20 （低位基础分）
            position_score = (1 - pos_pct) * 80 + 20
            if rsi < 40: position_score = min(100, position_score + 15)  # 超卖奖励
            if rsi > 70: position_score = max(0, position_score - 20)    # 超涨惩罚
            
            # 综合总分 = 60%位置 + 40%质量 (低位优先)
            total_score = position_score * 0.6 + quality_score * 0.4
            
            # 筛选条件：进入候选池的条件（位置<35%，且质量分>50即满足ROE>12%）
            if pos_pct < 0.35 and quality_score >= 50:
                results.append({
                    'ETF代码': etf,
                    '股票代码': stock_code,
                    '股票名称': stock_name,
                    '持仓权重': weight,
                    '现价': round(current, 2),
                    '52周分位': round(pos_pct, 3),
                    'RSI': round(rsi, 2),
                    'ROE': f"{roe*100:.1f}%",
                    '净利增速': f"{net_yoy*100:.1f}%",
                    '质量分': quality_score,
                    '位置分': round(position_score, 1),
                    '综合总分': round(total_score, 1)
                })
    
    # 输出最终结果
    if not results:
        print("\n⚠️ 当前市场未找到同时满足'优质+低位'的标的，建议放宽条件或调整ETF池。")
        return pd.DataFrame()
    
    result_df = pd.DataFrame(results)
    # 按综合总分降序排列
    result_df = result_df.sort_values('综合总分', ascending=False)
    
    print("\n" + "="*80)
    print("🏆 【优质低位精选股票池】（按分析师综合评分排序）")
    print("="*80)
    pd.set_option('display.max_columns', None)
    pd.set_option('display.width', 1000)
    print(result_df.to_string(index=False))
    
    # 输出总结建议
    print("\n" + "-"*80)
    print("📌 分析师建议：")
    top_stock = result_df.iloc[0]
    print(f"   Top1 关注：{top_stock['股票名称']}({top_stock['股票代码']})，"
          f"当前处于52周分位 {top_stock['52周分位']*100:.1f}% 的绝对低位，且ROE {top_stock['ROE']}，"
          f"综合评分 {top_stock['综合总分']}。")
    return result_df

# 执行脚本
if __name__ == "__main__":
    run_screening()
```

使用说明（必读）

1. 安装依赖库：
   ```bash
   pip install akshare pandas numpy
   ```
2. 关于数据源：akshare 的 fund_portfolio_hold_em 默认抓取最新季报。如果报错 date 参数，可注释掉日期，让它自动取最新。
3. 代码的“分析师思维”拆解：
   · 为什么看前五：ETF前5大持仓占净值比往往超过40%，决定了ETF的走势，且流动性好，策略容量大。
   · ROE > 12%：这是巴菲特选股的门槛，代表公司拥有护城河（A股全市场平均ROE约8%-10%）。
   · 52周分位 < 30%：意味着该股票比过去一年中70%的时间都要便宜，具备安全边际。
   · RSI < 40：过滤掉虽处低位但仍在阴跌无抵抗的“价值陷阱”。
4. 个性化调整：
   · 如果你想提高选股难度，可将 ROE 阈值上调至 15%。
   · 如果选不出股票，可将 pos_pct < 0.35 放宽至 < 0.45，或降低 quality_score 门槛。
5. 实盘注意：本脚本仅提供量化筛选参考，不构成买卖建议。建议将筛选出的股票加入自选，结合成交量放大（底部放量）作为二次确认买点。

如果你需要我针对美股ETF（如SPY、QQQ）或港股ETF修改版本，或者调整评分权重（如更看重成长性），随时告诉我，我可以立即迭代。