# -*- coding: utf-8 -*-
"""为 smalltools 每个子目录生成 README.md（2026-12-03 建立目录规范时新增）。

用法：python smalltools/tools/gen_dir_readmes.py
  · 自动从每个模块 docstring 取首行作为「说明」，检测 __main__ 判断能否直接运行；
  · 目录用途/分层描述写在本文件的 PURPOSE / DATA_DIRS 表里，新增目录时补一条再跑；
  · 重跑会整体覆盖各目录 README.md（手改会被冲掉，请改本文件的表）。
"""
import ast
import glob
import os
import re

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PURPOSE = {
    'ai': ('AI 与机器学习', '因子打分（alpha158/LGB 排序）、Agent 评分层、模型导出与多 Agent 深度复盘'),
    'august': ('2026-08 历史专项', '单月窗口的拟合/诊断/复盘脚本，只读历史结论，不再进主链'),
    'backtest': ('选股回测引擎', '抄底/主力/广莫等 DAG 回测的可复用引擎与专项入口'),
    'bt': ('回测与拟合大本营', '一次性结论脚本（AB/网格/前向收益/特征挖掘），命名按主题，结论落 docs 手册'),
    'cloud': ('云同步与远程控制', 'COS 上传下载、手机上行包、远程指令、APK 精选同步'),
    'crash': ('暴跌熔断', '大盘暴跌的熔断清仓 / 恢复买入 / 看板 / 回测'),
    'daemon': ('盘段守护', 'bridge / scan / publish / holdings_flow / responder 五个守护 + 状态机'),
    'dag': ('XML DAG 直跑', '不经守护、直接跑 usecase 链或对链做历史回测'),
    'dip': ('抄底信号', '超跌、连跌、右侧确认、反弹统计与回测'),
    'dividend': ('高股息', '股息率扫描、填权/贴权、防御组合、长持与趋势择时'),
    'dragon': ('龙头识别', '技术突破 / 情绪领先 / 板块配合三维打分，确定性由本地日线判定'),
    'first_limit': ('首板与连板', '首板三闸、涨停共振、连板梯队与温度计'),
    'flow': ('资金流回测', '主力资金流（mf）权重/焦点/落库口径的对照实验'),
    'fund_etf': ('ETF 与基金', '份额流、持仓穿透、净值、轮动与基金闸门'),
    'highyield_t': ('高股息做T', '高股息标的的做T 与持有周期对照'),
    'holding': ('持仓管理', '组合镜像、持仓同步、风险与信号、持仓日报'),
    'ingest': ('数据接入层', '行情拉取/导入/缓存/复权/全池宇宙构建，唯一取数入口的前置层'),
    'intraday': ('日内分时', '实时分时、分段回测、日内做T 信号'),
    'kline': ('K 线与分钟线', '日线/分钟线重建、清洗、复权修复，`kline_store` 是全局取数入口'),
    'leader': ('龙头与题材扩散', '龙头打分、起点特征、题材扩散回测'),
    'live': ('实盘与模拟下单', 'QMT/vnpy 桥接、下单风控、模拟盘、交易自检'),
    'loss': ('亏损归因', '亏损票特征、过滤条件与共振分析'),
    'macro': ('宏观', '大盘环境打分、商品链、油金比价、美联储周期'),
    'market': ('大盘与指数', '三态/regime 判定、指数闸门、指数图、实时报价、市场宽度'),
    'news': ('新闻与情报', '权威六源、事件库、盘前简报、非交易时段新闻池'),
    'nine_turn': ('九转序列', 'TD 九转计数与指数级验证'),
    'node': ('DAG 节点级实验', '节点消融、权重拟合、全链回测、控盘识别'),
    'phase': ('四相五层链', 'A/B/C/D/E 五相核心、相位因子、轮次闸门与归因（PC 单一事实源）'),
    'pick': ('选股台账与质量', '命中率、评级、归档、复盘卡与候选质量闸'),
    'point6': ('0.6 分位实验', '分位阈值（pos60）相关的小样本验证'),
    'push': ('推送编排', '推送包组装、通道、去重清洗、演练与回放'),
    'qmt': ('QMT / 迅投', 'DAT 导入、历史补全、心跳状态、模拟持仓与成交回写'),
    'regime': ('市场状态系数', 'regime 系数的拟合与退出策略实验'),
    'report': ('复盘报告与表格', 'Markdown/CSV/PNG/Excel 产出、月度与专项复盘'),
    'resonance': ('信号共振', '买卖点聚类、强度分级、共振闸门与执行、共振回测'),
    'review': ('复盘与巡检', '历史巡检、节点复盘、复盘包、复盘工具'),
    'screen': ('选股池与闸门', '池维护、热度榜、质量/趋势/轮次闸、策略路由（选股主干）'),
    'sector': ('板块', '资金流、动量、生命周期、热力图、季节性与板块闸门'),
    'securities': ('证券基础数据', '合约/通道/数据源/虚拟交易等底层接口'),
    'signals': ('技术信号与因子', '形态、量价、OBV、背离、session、风格、信号台账'),
    'stats': ('统计口径与三态归因', '参数/涨停/方法/战争油价等统计口径 + state3 三态归因'),
    'stock': ('个股卡', '个股档案、简评、图表、诊断、资金流'),
    'swing': ('波段', '波段底部、指标与信号'),
    't': ('做T', '区间、决策、仓位建议、计划文本、台账与做T 回测'),
    'tech': ('技术择时', '低吸位置、技术信号与位置分位'),
    'term': ('中长线', '中线选股/锚点/龙头，长线价值与周期位置'),
    'tmp': ('临时脚本区', '**一次性探针/试验脚本唯一存放地**，用完即删或转正'),
    'tools': ('工具与运维', '数据修补、架构图、参数导出、E2E、密钥与自检'),
    'trace': ('链路追踪', '选股链路逐节点定位与 7 月案例回溯'),
    'trade': ('交易层', '交易日历、交易网关、风控、参数、工作台、共振闸执行'),
    'trend': ('趋势与 wave 组合', '入场模式、网格、成交率、组合回测'),
    'unwind': ('解套', '解套算法、回测与模拟'),
    'util': ('通用工具', '路径、密钥、标签、对比工具、行业映射'),
    'wave': ('Wave 形态体系', '洗盘/拉升形态、信号分级、ATR 出场、战况推演'),
    'wbo': ('WBO 短线', '突破/回踩、退出与做T 优化、WBO 回测'),
    'ab': ('A/B 对照回测', '开关/参数改动的对照实验（单变量、证伪、回滚）'),
    'fit': ('拟合与寻优', '参数拟合、网格搜索、系数校准（结论落手册）'),
    'forward': ('前向收益与事件研究', 'fwd5/fwd10 前向收益、反弹/回踩事件窗口'),
    'pattern': ('形态与打板回测', '首板/连板/形态/龙头情绪的历史验证'),
    'regime': ('大盘与周期', '牛熊/周期/风格/板块轮动的分档回测'),
    'arch': ('架构与图表', 'DAG/架构图生成、节点参数导出（产物 output/diagrams）'),
    'verify': ('验证与自检', 'E2E、审计、自检、参数一致性验证'),
    'data': ('数据修补与宇宙', 'K线补全/清洗、股票池与板块映射维护'),
    'workbench': ('工作台与可视化', 'GUI 动作、入库扫描、管线图、自评与调参'),
}

DATA_DIRS = {
    '_records': ('运行期记录', '推送/扫描/回测的中间产物（JSONL 为主），可随时清理不影响代码'),
    '_records_2020': ('历史记录备份', '2020 年窗口的旧记录，仅供追溯'),
    '_records_bak_2008run': ('历史记录备份', '2008 起回测跑批的旧记录，仅供追溯'),
    '_records_bak_oldgrid': ('历史记录备份', '旧网格搜索产物，仅供追溯'),
    '_ref': ('参考数据', '外部参考快照（只读）'),
    'data': ('快照与缓存', '运行期快照/缓存 JSON（非代码，不参与打包）'),
    'tasks': ('计划任务', 'Windows 计划任务用的 ps1 脚本'),
}


def first_line(path):
    try:
        src = open(path, encoding='utf-8', errors='ignore').read()
    except OSError:
        return ''
    try:
        doc = ast.get_docstring(ast.parse(src))
    except SyntaxError:
        doc = None
    if doc:
        for ln in doc.splitlines():
            s = ln.strip()
            if s:
                s = re.sub(r'^[#\-\*\s]+', '', s)
                return s[:78]
    for ln in src.splitlines():
        s = ln.strip()
        if s.startswith('#'):
            s = s.lstrip('#').strip()
            if s and not s.startswith('-*-'):
                return s[:78]
    return ''


def run_hint(path):
    try:
        src = open(path, encoding='utf-8', errors='ignore').read()
    except OSError:
        return False
    return '__main__' in src


def main():
    todo = []
    for d in sorted(glob.glob(os.path.join(BASE, '*/')) + glob.glob(os.path.join(BASE, '*', '*/'))):
        name = os.path.basename(os.path.dirname(d))
        if name in ('__pycache__',):   # 目录 README 由本脚本生成；仓库根 tmp/output 手写
            continue
        py = [p for p in sorted(glob.glob(os.path.join(d, '*.py')))
              if os.path.basename(p) != '__init__.py']
        title, desc = PURPOSE.get(name, DATA_DIRS.get(name, (name, '')))
        lines = ['# `smalltools/%s` — %s' % (name, title), '',
                 desc, '']
        if py:
            lines += ['- 脚本数：**%d**' % len(py),
                      '- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)',
                      '- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录', '']
            lines += ['## 文件', '',
                      '| 脚本 | 说明 | 可直接运行 |',
                      '|---|---|---|']
            for p in py:
                mod = os.path.basename(p)[:-3]
                d1 = first_line(p).replace('|', '/')
                run = '`python smalltools/%s/%s.py`' % (name, mod) if run_hint(p) else '—（库模块）'
                lines.append('| `%s.py` | %s | %s |' % (mod, d1 or '（无 docstring）', run))
        else:
            files = [f for f in sorted(os.listdir(d)) if os.path.isfile(os.path.join(d, f))]
            lines += ['- 非代码目录，当前文件数：**%d**' % len(files), '']
            if files:
                lines += ['## 内容示例', '']
                for f in files[:12]:
                    lines.append('- `%s`' % f)
                if len(files) > 12:
                    lines.append('- …… 其余 %d 个' % (len(files) - 12))
        out = os.path.join(d, 'README.md')
        open(out, 'w', encoding='utf-8', newline='').write('\n'.join(lines) + '\n')
        todo.append(name)
    print('README 生成：%d 个目录' % len(todo))


if __name__ == '__main__':
    main()
