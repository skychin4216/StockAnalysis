# 2026-11-05 启动提速：pandas / numpy / matplotlib / 四个引擎模块全部改成**惰性导入**。
#  实测 `import ui.gui.app` 3.76s（pandas 1.0 + matplotlib 0.9 + numpy 0.26 + 引擎 0.35），
#  冻结成 exe 还要为每个 .pyd 付一次杀软扫描，双击到窗口可达 20~125s。现在主窗口只依赖 PyQt5。
#  `from __future__ import annotations` 必须放第一行：让 `data: pd.DataFrame` 这类注解不求值，
#  否则 def 时就会触发 pandas 导入（注解是运行期求值的）。
from __future__ import annotations

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ui.paths import resource_path, app_path

import json
import threading
from datetime import datetime
from typing import Optional, Dict, List

from ui.lazyimports import pd, np   # 惰性模块代理，第一次用到才 import

from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QTextEdit, QLineEdit, QPushButton, QLabel, QComboBox, QSpinBox,
    QDoubleSpinBox, QTabWidget, QTableWidget, QTableWidgetItem,
    QSplitter, QGroupBox, QFormLayout, QProgressBar, QMessageBox,
    QFileDialog, QDateEdit, QCheckBox, QListWidget, QListWidgetItem,
    QScrollArea, QFrame, QSizePolicy, QDialog
)
from PyQt5.QtCore import Qt, QDate, QThread, pyqtSignal, QTimer
from PyQt5.QtGui import QFont, QColor, QPalette, QTextCursor

# matplotlib 也改成惰性（见 `_canvas_class()`）：图表只在「回测/拟合」页用到，
# 启动时不必为它加载几十个 .pyd。
# 另：`from ui.data/strategy/backtest/analyzer import ...` 已删除 —— 这 4 个模块
# 模块级就 `import pandas`，一 import 就等于把 pandas 拉起来。真实使用点只有 4 处，
# 改成函数内 `from ... import ...`（见 DataFeed / BackTestEngine / strategy_engine）。
# PerformanceAnalyzer 原本就只 import 未使用，已彻底移除。


class AIAssistant:
    """AI助手类 - 支持多种AI API"""
    
    def __init__(self, api_key: Optional[str] = None, provider: str = 'openai'):
        self.api_key = api_key or os.environ.get('OPENAI_API_KEY', '')
        self.provider = provider
        self.conversation_history = []
        self.system_prompt = """你是AutoQuant量化交易系统的AI助手。你具备以下能力：

1. **策略生成**: 根据用户描述自动生成量化策略代码
2. **参数优化**: 建议策略参数并进行优化
3. **市场分析**: 分析市场趋势和交易机会
4. **回测解释**: 解释回测结果和绩效指标
5. **风险管理**: 提供风险控制建议

当用户请求创建策略时，请返回完整的Python代码，格式如下：
```python
class StrategyName(BaseStrategy):
    def __init__(self, params=None):
        # 初始化参数
        pass
    
    def generate_signal(self, data):
        # 交易逻辑
        return SignalType.LONG / SignalType.SHORT / SignalType.HOLD
```

请用中文回复，保持专业和友好。"""

    def sys_prompt(self) -> str:
        """系统提示 + 记忆体（2026-11-05，与 APK 对话页「记忆体」同口径）。

        每次请求前动态读取 data/memory_body.json，用户刚编辑的记忆体立即生效。
        """
        try:
            from ui import memory_body
            return self.system_prompt + memory_body.suffix()
        except Exception:  # noqa: BLE001
            return self.system_prompt

    def chat(self, user_message: str) -> str:
        """发送消息到AI并获取回复"""
        self.conversation_history.append({"role": "user", "content": user_message})
        
        try:
            if self.provider == 'openai' and self.api_key:
                return self._call_openai()
            elif self.provider == 'anthropic' and self.api_key:
                return self._call_anthropic()
            else:
                return self._local_response(user_message)
        except Exception as e:
            return f"AI调用失败: {str(e)}\n\n请设置API密钥或使用本地模式。"
    
    def _call_openai(self) -> str:
        """调用OpenAI API"""
        import openai
        client = openai.OpenAI(api_key=self.api_key)
        
        response = client.chat.completions.create(
            model="gpt-4",
            messages=[
                {"role": "system", "content": self.sys_prompt()},
                *self.conversation_history
            ],
            temperature=0.7,
            max_tokens=2000
        )
        
        reply = response.choices[0].message.content
        self.conversation_history.append({"role": "assistant", "content": reply})
        return reply
    
    def _call_anthropic(self) -> str:
        """调用Anthropic Claude API"""
        import anthropic
        client = anthropic.Anthropic(api_key=self.api_key)
        
        response = client.messages.create(
            model="claude-3-opus-20240229",
            max_tokens=2000,
            system=self.sys_prompt(),
            messages=self.conversation_history
        )
        
        reply = response.content[0].text
        self.conversation_history.append({"role": "assistant", "content": reply})
        return reply
    
    def _local_response(self, user_message: str) -> str:
        """本地模式 - 模拟AI回复"""
        # 检测用户意图并生成相应回复
        if '策略' in user_message or 'strategy' in user_message.lower():
            if '均线' in user_message or 'sma' in user_message.lower():
                return """好的，我为您生成一个均线交叉策略：

```python
class SMACrossStrategy(BaseStrategy):
    def __init__(self, params=None):
        default_params = {'short_window': 10, 'long_window': 30}
        default_params.update(params or {})
        super().__init__(default_params)
    
    def generate_signal(self, data):
        if len(data) < self.params['long_window']:
            return SignalType.HOLD
        
        short_sma = data['close'].rolling(self.params['short_window']).mean().iloc[-1]
        long_sma = data['close'].rolling(self.params['long_window']).mean().iloc[-1]
        
        if short_sma > long_sma:
            return SignalType.LONG
        elif short_sma < long_sma:
            return SignalType.SHORT
        return SignalType.HOLD
```

您可以在策略面板中点击"添加策略"来使用这个策略。"""
            
            elif '动量' in user_message or 'momentum' in user_message.lower():
                return """好的，我为您生成一个动量策略：

```python
class MomentumStrategy(BaseStrategy):
    def __init__(self, params=None):
        default_params = {'lookback': 20, 'threshold': 0.02}
        default_params.update(params or {})
        super().__init__(default_params)
    
    def generate_signal(self, data):
        if len(data) < self.params['lookback']:
            return SignalType.HOLD
        
        momentum = (data['close'].iloc[-1] / data['close'].iloc[-self.params['lookback']] - 1)
        
        if momentum > self.params['threshold']:
            return SignalType.LONG
        elif momentum < -self.params['threshold']:
            return SignalType.SHORT
        return SignalType.HOLD
```

这个策略会在价格在lookback期内上涨超过threshold时买入，下跌超过threshold时卖出。"""
            
            else:
                return """我可以帮您创建多种量化策略：

1. **均线交叉策略** - SMA/EMA交叉
2. **动量策略** - 价格动量突破
3. **均值回归策略** - 统计套利
4. **趋势跟踪策略** - 趋势识别
5. **多因子策略** - 综合多个指标

请告诉我您想要什么类型的策略，我会为您生成代码。"""
        
        elif '回测' in user_message or 'backtest' in user_message.lower():
            return """回测功能说明：

1. 在左侧面板选择策略
2. 设置初始资金、股票代码、日期范围
3. 点击"开始回测"按钮
4. 查看右侧的绩效报告和图表

我可以帮您：
- 解释回测结果
- 优化策略参数
- 分析绩效指标
- 提供改进建议

请问您想了解什么？"""
        
        elif '参数' in user_message or 'optimize' in user_message.lower():
            return """参数优化建议：

对于均线策略，建议的参数范围：
- short_window: 5-20天
- long_window: 20-60天

对于RSI策略：
- period: 10-20天
- overbought: 70-80
- oversold: 20-30

您可以在策略参数面板中调整这些参数，然后运行回测查看效果。"""
        
        else:
            return """我是AutoQuant的AI助手，可以帮您：

**创建策略** - 描述您的交易想法，我生成代码
**优化参数** - 分析最佳参数组合
**解释结果** - 解读回测绩效指标
**风险建议** - 提供风控建议

请告诉我您需要什么帮助？"""


class AIThread(QThread):
    """AI调用线程"""
    response_signal = pyqtSignal(str)
    
    def __init__(self, ai_assistant: AIAssistant, message: str):
        super().__init__()
        self.ai_assistant = ai_assistant
        self.message = message
    
    def run(self):
        msg = self.message
        # 多Agent 模式：需求以 "多Agent " 开头 → 父规划器自动拆解多个子Agent执行
        stripped = msg.strip()
        if stripped.startswith(("多Agent", "多agent", "多agent:", "多Agent:")):
            goal = stripped.split(":", 1)[-1].strip() or stripped
            try:
                from ui import multi_agent
                lines = []
                result = multi_agent.run_multi_agent(
                    goal, progress=lambda s: lines.append(s))
                body = "\n".join(lines)
                if result.get("conclusion"):
                    body += "\n\n" + result["conclusion"]
                self.response_signal.emit(body)
                return
            except Exception as e:  # noqa: BLE001
                self.response_signal.emit(f"多Agent 执行失败: {e}")
                return
        response = self.ai_assistant.chat(self.message)
        self.response_signal.emit(response)


class ChatWidget(QWidget):
    """AI对话窗口"""
    
    def __init__(self, ai_assistant: AIAssistant):
        super().__init__()
        self.ai_assistant = ai_assistant
        self.ai_thread = None
        self.init_ui()
    
    def init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # ══ 顶部标题栏（对齐 APK ChatTabFragment 顶部栏）══
        header = QHBoxLayout()
        header.setContentsMargins(10, 8, 10, 8)
        title = QLabel("AI 助手")
        title.setStyleSheet("font-weight:bold; font-size:15px; color:#FF8A50;")
        header.addWidget(title)
        header.addStretch(1)
        self.history_btn = QPushButton("历史")
        self.history_btn.setMaximumHeight(28)
        self.history_btn.setToolTip("历史会话（APK 多会话管理，exe 端暂以本地日志呈现）")
        self.history_btn.clicked.connect(self.open_history)
        header.addWidget(self.history_btn)
        self.agent_btn = QPushButton("智能体")
        self.agent_btn.setMaximumHeight(28)
        self.agent_btn.setToolTip("打开 Agent 多智能体（APK AgentHostDialog）")
        self.agent_btn.clicked.connect(self.open_agent)
        header.addWidget(self.agent_btn)
        header_widget = QWidget()
        header_widget.setLayout(header)
        header_widget.setStyleSheet("background:#141A24; border-bottom:1px solid #232B36;")
        layout.addWidget(header_widget)

        # 聊天历史显示（气泡式，对齐 APK 对话页）
        self.chat_display = QTextEdit()
        self.chat_display.setReadOnly(True)
        self.chat_display.setFont(QFont('Microsoft YaHei', 10))
        self.chat_display.setStyleSheet(
            "QTextEdit{background:#0E1116; color:#E0E0E0; border:none;}")
        layout.addWidget(self.chat_display, 1)

        # ══ 底部输入栏 ══
        bottom = QWidget()
        bottom.setStyleSheet("background:#141A24; border-top:1px solid #232B36;")
        bl = QHBoxLayout(bottom)
        bl.setContentsMargins(10, 8, 10, 8)
        self.input_field = QLineEdit()
        self.input_field.setPlaceholderText("输入您的问题或策略需求…")
        self.input_field.returnPressed.connect(self.send_message)
        bl.addWidget(self.input_field, 1)
        self.send_button = QPushButton("发送")
        self.send_button.setMaximumHeight(30)
        self.send_button.clicked.connect(self.send_message)
        bl.addWidget(self.send_button)
        # 记忆体（镜像 APK 对话页「智能体」旁的记忆体入口）
        self.memory_btn = QPushButton("记忆体")
        self.memory_btn.setMaximumHeight(30)
        self.memory_btn.setToolTip("录入 板块/个股/方向 → 落 data/memory_body.json → 每次 AI 请求自动带上")
        self.memory_btn.clicked.connect(self.open_memory_body)
        bl.addWidget(self.memory_btn)
        layout.addWidget(bottom)

        self.add_message("AI助手",
                         "欢迎使用 AutoQuant AI 助手！我可以帮您创建策略、优化参数、分析回测结果。"
                         "请问有什么可以帮助您的？", is_ai=True)

    def add_message(self, sender: str, message: str, color: str = "#E0E0E0",
                   is_ai: bool = False):
        """气泡式消息（对齐 APK：AI 左 / 用户右）。"""
        timestamp = datetime.now().strftime("%H:%M")
        # 2026-11-11：原实现用 `%` 格式化拼 HTML，CSS 里的 `max-width:80%;`
        # 会被当成格式符 → ValueError: unsupported format character ';'，
        # 导致 ChatWidget 初始化抛异常（exe 启动日志里两条 Traceback）。
        # 改为纯字符串拼接，彻底避开字面 `%` 与 `%s` 冲突。
        if sender == "您":
            bubble = (
                '<div style="text-align:right; margin:6px 4px;">'
                '<span style="display:inline-block; background:#1B3A5C; color:#E0E0E0; '
                'padding:7px 11px; border-radius:10px; max-width:80%; text-align:left; '
                'white-space:pre-wrap;">' + self._esc(message) + '</span>'
                '<div style="color:#8A8F98; font-size:15px; margin-top:2px;">'
                + timestamp + '</div></div>')
        else:
            bubble = (
                '<div style="text-align:left; margin:6px 4px;">'
                '<span style="display:inline-block; background:#171E28; color:' + color + '; '
                'padding:7px 11px; border-radius:10px; max-width:80%; border:1px solid #232B36; '
                'white-space:pre-wrap;">' + self._esc(message) + '</span>'
                '<div style="color:#8A8F98; font-size:15px; margin-top:2px;">'
                + sender + ' · ' + timestamp + '</div></div>')
        self.chat_display.append(bubble)
        self.chat_display.moveCursor(QTextCursor.End)

    @staticmethod
    def _esc(text: str) -> str:
        return (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))

    def open_history(self):
        self.add_message("系统", "历史会话：APK 端支持多会话管理（历史 → 新建/搜索/删除）。"
                               "exe 端当前会话即本地日志，多会话管理将在后续对齐 APK。", is_ai=True)

    def open_agent(self):
        self.add_message("系统", "智能体：多智能体 / 主线研究 / 自动复盘 控制在「自动交易」"
                               "页与 Agent 面板。exe 端暂以该面板承载，详见对应页。", is_ai=True)

    def open_memory_body(self):
        """记忆体：录入 板块/个股/方向（与 APK 对话页「记忆体」同口径）。"""
        try:
            from ui.gui.memory_body_dialog import MemoryBodyDialog
            MemoryBodyDialog(self).exec_()
        except Exception as e:  # noqa: BLE001
            self.add_message("系统", "记忆体打开失败: %s" % e, is_ai=True)

    def send_message(self):
        """发送用户消息"""
        message = self.input_field.text().strip()
        if not message:
            return
        
        self.add_message("您", message, "#569cd6")
        self.input_field.clear()
        self.input_field.setDisabled(True)
        self.send_button.setDisabled(True)
        
        # 启动AI线程
        self.ai_thread = AIThread(self.ai_assistant, message)
        self.ai_thread.response_signal.connect(self.handle_response)
        self.ai_thread.start()
    
    def handle_response(self, response: str):
        """处理AI响应"""
        self.add_message("AI助手", response, "#4ec9b0")
        self.input_field.setDisabled(False)
        self.send_button.setDisabled(False)


_CANVAS_CLS = None


def _apply_cjk_font(matplotlib):
    """matplotlib 中文字体（避免图内中文标题/标签显示为方框）。"""
    for _f in ("Microsoft YaHei", "SimHei", "PingFang SC", "Noto Sans CJK SC"):
        try:
            matplotlib.rcParams["font.sans-serif"] = [_f]
            matplotlib.rcParams["axes.unicode_minus"] = False
            return
        except Exception:  # noqa: BLE001
            continue


def _canvas_class():
    """惰性构造 Matplotlib 画布基类 —— 第一次真正画图时才 import matplotlib。

    2026-11-05：原来 `class MatplotlibCanvas(FigureCanvas)` 在模块级继承，
    等价于 import app 就 import matplotlib（0.9s + 冻结版一堆 .pyd 被杀软扫）。
    """
    global _CANVAS_CLS
    if _CANVAS_CLS is not None:
        return _CANVAS_CLS
    import matplotlib
    matplotlib.use('Qt5Agg')
    from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg
    from matplotlib.figure import Figure
    _apply_cjk_font(matplotlib)

    class _MatplotlibCanvas(FigureCanvasQTAgg):
        """Matplotlib图表画布（深色主题）"""

        def __init__(self, parent=None, width=5, height=4, dpi=100):
            self.fig = Figure(figsize=(width, height), dpi=dpi)
            self.axes = self.fig.add_subplot(111)
            super().__init__(self.fig)
            self.fig.patch.set_facecolor('#1e1e1e')
            self.axes.set_facecolor('#1e1e1e')
            self.axes.tick_params(colors='#d4d4d4')
            for _side in ('bottom', 'top', 'left', 'right'):
                self.axes.spines[_side].set_color('#3c3c3c')

        def plot_equity(self, data):
            """绘制收益曲线"""
            self.axes.clear()
            self.axes.plot(data['date'], data['total_assets'], color='#4ec9b0', linewidth=2)
            self.axes.fill_between(data['date'], data['total_assets'], alpha=0.3, color='#4ec9b0')
            self.axes.set_title('收益曲线', color='#d4d4d4')
            self.axes.set_xlabel('日期', color='#d4d4d4')
            self.axes.set_ylabel('资产价值', color='#d4d4d4')
            self.axes.grid(True, alpha=0.3)
            self.draw()

        def plot_drawdown(self, data):
            """绘制回撤图"""
            self.axes.clear()
            drawdown = (data['total_assets'] - data['total_assets'].cummax()) / data['total_assets'].cummax()
            self.axes.plot(data['date'], drawdown, color='#f14c4c', linewidth=2)
            self.axes.fill_between(data['date'], drawdown, alpha=0.3, color='#f14c4c')
            self.axes.set_title('最大回撤', color='#d4d4d4')
            self.axes.set_xlabel('日期', color='#d4d4d4')
            self.axes.set_ylabel('回撤', color='#d4d4d4')
            self.axes.grid(True, alpha=0.3)
            self.draw()

    _CANVAS_CLS = _MatplotlibCanvas
    return _CANVAS_CLS


def MatplotlibCanvas(parent=None, width=5, height=4, dpi=100):
    """工厂函数（调用点无需改）：惰性创建画布实例。"""
    return _canvas_class()(parent, width, height, dpi)


class _LazyCanvas(QWidget):
    """画布占位：**第一次真正画图**时才创建 matplotlib 画布（2026-11-05）。

    原来 phase2 阶段就 new 了 4 个画布（权益/回撤/3D/对比），等于启动时就把
    matplotlib 拉起来（0.9s + 冻结版几十个 .pyd 被杀软逐个扫）。现在只放一个空 QWidget，
    任何属性访问/方法调用才实例化真画布。
    """

    def __init__(self, parent=None, width=5, height=4, dpi=100):
        super().__init__(parent)
        self._args = (width, height, dpi)
        self._canvas = None
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)

    def _ensure(self):
        if self._canvas is None:
            w, h, d = self._args
            self._canvas = MatplotlibCanvas(self, width=w, height=h, dpi=d)
            self._lay.addWidget(self._canvas)
        return self._canvas

    def __getattr__(self, item):
        # 只转发业务属性（plot_equity / fig / axes / draw…）；下划线开头的是自身字段，
        # 必须直接抛 AttributeError，否则构造期会无限递归。
        if item.startswith("_"):
            raise AttributeError(item)
        return getattr(self._ensure(), item)


class BacktestThread(QThread):
    """回测线程"""
    # 2026-11-05：惰性 pandas 代理不能当 Qt 类型用，改成 object（emit 时不做类型检查即可）
    finished_signal = pyqtSignal(object, dict)
    progress_signal = pyqtSignal(int)
    
    def __init__(self, data: pd.DataFrame, strategy: BaseStrategy, initial_capital: float):
        super().__init__()
        self.data = data
        self.strategy = strategy
        self.initial_capital = initial_capital
    
    def run(self):
        from ui.backtest import BackTestEngine   # 2026-11-05 惰性导入
        engine = BackTestEngine(initial_capital=self.initial_capital)
        results = engine.run(self.data, self.strategy)
        summary = engine.get_summary()
        self.finished_signal.emit(results, summary)


class SelectionWorker(QThread):
    """多周期选股后台线程：一次跑完全部周期，返回 {period: report}"""
    finished_signal = pyqtSignal(object)
    error_signal = pyqtSignal(str)

    def __init__(self, periods: List[str], source: str, data_dir: str, top: Optional[int],
                 parent=None):
        super().__init__(parent)
        self.periods = periods
        self.source = source
        self.data_dir = data_dir
        self.top = top

    def run(self):
        try:
            # smalltools 同引擎选股（与 exe 完全一致的代码路径，数据 data/kline_store.json）
            from screen_smalltools import load_cache, screen_as_reports, all_trading_dates

            cache = load_cache()
            asof = all_trading_dates(cache)[-1]
            names = {c: e.get("name") or "" for c, e in cache.items()}
            reports = screen_as_reports(cache, asof, periods=self.periods,
                                        top_n=self.top, names=names)
            self.finished_signal.emit(reports)
        except Exception as e:  # noqa: BLE001
            self.error_signal.emit(str(e))


class PositionWorker(QThread):
    """建仓计划后台线程：多周期选股→资金分配→整手订单。
    reports 非 None 时复用「①多周期选股」结果（勾选周期过滤），不重复选股。"""
    finished_signal = pyqtSignal(object, object)  # (plan, sectors)
    error_signal = pyqtSignal(str)

    def __init__(self, periods: List[str], source: str, data_dir: str,
                 capital: float, alloc_mode: str, reports: Optional[dict] = None,
                 parent=None):
        super().__init__(parent)
        self.periods = periods
        self.source = source
        self.data_dir = data_dir
        self.capital = capital
        self.alloc_mode = alloc_mode
        self.reports = reports

    def run(self):
        try:
            # smalltools 同引擎选股（与 exe 一致）→ 资金分配 → 整手订单
            from ui.hot_sector_config import get_all_leaders
            from ui.position_planner import build_position_plan
            from screen_smalltools import load_cache, screen_as_reports, all_trading_dates

            cache = load_cache()
            names = {c: e.get("name") or "" for c, e in cache.items()}
            prices = {}
            for c, e in cache.items():
                snaps = e.get("snaps") or []
                if snaps:
                    prices[c] = float(snaps[-1]["close"])
            if self.reports:
                # 复用「多周期选股」结果：只取勾选周期（引擎完全一致，免二次 screen）
                reports = {p: r for p, r in self.reports.items() if p in self.periods}
                if not reports:
                    self.error_signal.emit("勾选周期没有可用选股结果，请先运行①多周期选股")
                    return
            else:
                asof = all_trading_dates(cache)[-1]
                reports = screen_as_reports(cache, asof, periods=self.periods,
                                            top_n=5, names=names)
            leaders = get_all_leaders()
            sectors = {code: info.get('sector', '') for code, info in leaders.items()}
            plan = build_position_plan(reports, self.capital, self.alloc_mode,
                                       prices, names)
            self.finished_signal.emit(plan, sectors)
        except Exception as e:  # noqa: BLE001
            self.error_signal.emit(str(e))


class HoldingWorker(QThread):
    """持仓评估后台线程"""
    finished_signal = pyqtSignal(object, object)
    error_signal = pyqtSignal(str)

    def __init__(self, holdings_file: str, period: str, data_dir: str, parent=None):
        super().__init__(parent)
        self.holdings_file = holdings_file
        self.period = period
        self.data_dir = data_dir

    def run(self):
        try:
            from ui.holding_evaluator import HoldingEvaluator, load_holdings
            holdings = load_holdings(self.holdings_file)
            from ui.data import DataFeed   # 2026-11-05 惰性导入
            feed = DataFeed(source='csv', data_dir=self.data_dir)
            end = pd.Timestamp.today().strftime('%Y-%m-%d')
            start = (pd.Timestamp.today() - pd.Timedelta(days=600)).strftime('%Y-%m-%d')
            prices = feed.get_prices([h.symbol for h in holdings], start, end)
            # 2026-12-23：CSV 缓存只覆盖少数票 → 缺价用本地 kline 分片补（与持仓页同一数据源）
            try:
                miss = [h.symbol for h in holdings
                        if (prices.get(h.symbol) is None or len(prices.get(h.symbol)) == 0)]
                if miss:
                    from kline.kline_store import load_store_for
                    st = load_store_for(miss, bars=400)
                    for sym in miss:
                        it = st.get(sym)
                        if not it:
                            for k, v in (st or {}).items():
                                if str(k)[-6:] == str(sym)[-6:]:
                                    it = v
                                    break
                        snaps = (it or {}).get("snaps") or []
                        if snaps:
                            prices[sym] = pd.DataFrame([
                                {"date": pd.to_datetime(x.get("date")),
                                 "open": float(x.get("open") or x.get("close") or 0),
                                 "high": float(x.get("high") or x.get("close") or 0),
                                 "low": float(x.get("low") or x.get("close") or 0),
                                 "close": float(x.get("close") or 0),
                                 "volume": float(x.get("volume") or 0),
                                 "symbol": sym} for x in snaps if x.get("close")])
            except Exception:  # noqa: BLE001
                pass
            evaluator = HoldingEvaluator(period=self.period)
            evaluations = evaluator.evaluate(holdings, prices)
            warnings = evaluator.portfolio_warnings(evaluations)
            self.finished_signal.emit(evaluations, warnings)
        except Exception as e:  # noqa: BLE001
            self.error_signal.emit(str(e))


class ManualHoldingsDialog(QDialog):
    """手动录入持仓对话框：每行 代码,数量,成本价[,买入日期YYYY-MM-DD][,名称]。"""

    COLUMNS = ["代码", "数量", "成本价", "买入日期", "名称"]

    def __init__(self, parent=None, names: Optional[Dict[str, str]] = None):
        super().__init__(parent)
        self.names = names or {}
        self.setWindowTitle("手动录入持仓")
        self.resize(620, 520)
        layout = QVBoxLayout(self)

        hint = QLabel(
            "每行一条持仓，格式：代码,数量,成本价[,买入日期YYYY-MM-DD][,名称]\n"
            "示例：\n"
            "  sh600519,100,1500.00,2026-01-15,贵州茅台\n"
            "  sz000001,500,11.20\n"
            "代码支持 sh/sz 前缀；名称可留空，保存时自动从自选股补全。")
        hint.setStyleSheet("color:#888;")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.input_text = QTextEdit()
        self.input_text.setPlaceholderText("粘贴/输入持仓，每行一条…")
        layout.addWidget(self.input_text, 1)

        btns = QHBoxLayout()
        self.preview_btn = QPushButton("解析预览")
        self.preview_btn.clicked.connect(self.preview)
        btns.addWidget(self.preview_btn)
        btns.addStretch()
        self.save_btn = QPushButton("保存到 holdings.csv")
        self.save_btn.clicked.connect(self.save)
        btns.addWidget(self.save_btn)
        self.cancel_btn = QPushButton("取消")
        self.cancel_btn.clicked.connect(self.reject)
        btns.addWidget(self.cancel_btn)
        layout.addLayout(btns)

        self.preview_table = QTableWidget()
        self.preview_table.setColumnCount(len(self.COLUMNS))
        self.preview_table.setHorizontalHeaderLabels(self.COLUMNS)
        layout.addWidget(self.preview_table, 1)

    def parse_rows(self) -> List[dict]:
        rows: List[dict] = []
        for line in self.input_text.toPlainText().splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = [x.strip() for x in line.split(",")]
            if len(parts) < 3:
                continue
            code, qty_s, cost_s = parts[0], parts[1], parts[2]
            try:
                qty = int(float(qty_s))
                cost = float(cost_s)
            except ValueError:
                continue
            if qty <= 0 or cost <= 0:
                continue
            buy_date = parts[3] if len(parts) > 3 and parts[3] else \
                datetime.today().strftime("%Y-%m-%d")
            name = parts[4] if len(parts) > 4 and parts[4] else self.names.get(code, "")
            rows.append({"symbol": code, "name": name, "quantity": qty,
                         "avg_cost": cost, "buy_date": buy_date})
        return rows

    def preview(self):
        self._parsed = self.parse_rows()
        rows = self._parsed
        self.preview_table.setRowCount(len(rows))
        for row, r in enumerate(rows):
            self.preview_table.setItem(row, 0, QTableWidgetItem(r["symbol"]))
            self.preview_table.setItem(row, 1, QTableWidgetItem(str(r["quantity"])))
            self.preview_table.setItem(row, 2, QTableWidgetItem(f"{r['avg_cost']:.3f}"))
            self.preview_table.setItem(row, 3, QTableWidgetItem(r["buy_date"]))
            self.preview_table.setItem(row, 4, QTableWidgetItem(r["name"]))
        if not rows:
            QMessageBox.warning(self, "解析失败",
                                "没有解析到有效行。格式：代码,数量,成本价[,日期][,名称]")

    def save(self):
        rows = self.parse_rows()
        if not rows:
            QMessageBox.warning(self, "无有效数据",
                                "请至少输入一条有效持仓：代码,数量,成本价")
            return
        target = app_path("holdings.csv")
        existing: Dict[str, dict] = {}
        if os.path.exists(target):
            try:
                df = pd.read_csv(target, dtype=str)
                for _, r in df.iterrows():
                    sym = str(r.get("symbol", "")).strip()
                    if not sym:
                        continue
                    existing[sym] = {
                        "name": str(r.get("name", "") or "").strip(),
                        "quantity": float(r.get("quantity", 0) or 0),
                        "avg_cost": float(r.get("avg_cost", 0) or 0),
                        "buy_date": str(r.get("buy_date", "") or "").strip(),
                        "sector": str(r.get("sector", "") or "").strip(),
                    }
            except Exception:  # noqa: BLE001
                pass
        for r in rows:
            existing[r["symbol"]] = {
                "name": r["name"],
                "quantity": float(r["quantity"]),
                "avg_cost": r["avg_cost"],
                "buy_date": r["buy_date"],
                "sector": "",
            }
        out = pd.DataFrame([
            {"symbol": k, "name": v["name"], "quantity": v["quantity"],
             "avg_cost": v["avg_cost"], "buy_date": v["buy_date"], "sector": v["sector"]}
            for k, v in existing.items()
        ])
        out.to_csv(target, index=False, encoding="utf-8-sig")
        QMessageBox.information(self, "已保存",
                                f"已写入 {len(existing)} 条持仓：\n{target}")
        self.accept()


class BacktestSelectionWorker(QThread):
    """四周期 walk-forward 回测后台线程"""
    finished_signal = pyqtSignal(object)
    progress_signal = pyqtSignal(str)
    error_signal = pyqtSignal(str)

    def __init__(self, start: str, use_guard: bool, use_macro: bool,
                 end: str = None, periods: list = None, pool_source: str = "leaders",
                 parent=None):
        super().__init__(parent)
        # 注意：不能命名为 self.start（会覆盖 QThread.start() 方法）
        self.start_date = start
        self.end = end
        self.periods = periods
        self.use_guard = use_guard
        self.use_macro = use_macro
        self.pool_source = pool_source   # 2026-09-16：股票池来源切换

    def run(self):
        try:
            # 确保项目根目录在 sys.path（backtest_selection.py 位于根目录）
            root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            if root not in sys.path:
                sys.path.insert(0, root)
            from backtest_selection import run_backtest
            result = run_backtest(start=self.start_date, end=self.end,
                                  periods=self.periods,
                                  use_guard=self.use_guard,
                                  use_macro=self.use_macro,
                                  pool_source=self.pool_source,
                                  progress_cb=self.progress_signal.emit)
            if "error" in result:
                self.error_signal.emit(result["error"])
            else:
                self.finished_signal.emit(result)
        except Exception as e:  # noqa: BLE001
            self.error_signal.emit(str(e))


class WalkForwardWorker(QThread):
    """滚动回溯+拟合后台线程（支持 周/月 粒度，逐窗口输出拟合前后对比）。"""
    finished_signal = pyqtSignal(object)
    progress_signal = pyqtSignal(str)
    error_signal = pyqtSignal(str)

    def __init__(self, step: str, start: str, end: str = None,
                 fit_windows: int = None, use_guard: bool = True,
                 use_macro: bool = True, parent=None):
        super().__init__(parent)
        self.step = step
        # 注意：不能命名为 self.start（会覆盖 QThread.start() 方法）
        self.start_date = start
        self.end = end
        self.fit_windows = fit_windows
        self.use_guard = use_guard
        self.use_macro = use_macro

    def run(self):
        try:
            root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            if root not in sys.path:
                sys.path.insert(0, root)
            from bt.forward.walk_forward import run_walk_forward
            result = run_walk_forward(step=self.step, start=self.start_date, end=self.end,
                                      fit_windows=self.fit_windows,
                                      use_guard=self.use_guard,
                                      use_macro=self.use_macro,
                                      progress_cb=self.progress_signal.emit)
            if "error" in result:
                self.error_signal.emit(result["error"])
            else:
                self.finished_signal.emit(result)
        except Exception as e:  # noqa: BLE001
            self.error_signal.emit(str(e))


class CloudSyncWorker(QThread):
    """云端自动闭环后台线程：下载新数据 → 拟合 → 上传新参数（无感执行）"""
    progress_signal = pyqtSignal(str)
    finished_signal = pyqtSignal(object)
    error_signal = pyqtSignal(str)

    def __init__(self, max_packages: int = 7, force_fit: bool = False,
                 dry_run: bool = False, parent=None):
        super().__init__(parent)
        self.max_packages = max_packages
        self.force_fit = force_fit
        self.dry_run = dry_run
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        try:
            from cloudsync.auto_cloud_pipeline import run_pipeline
            summary = run_pipeline(
                max_packages=self.max_packages,
                force_fit=self.force_fit,
                dry_run=self.dry_run,
                capital=0,
                progress_cb=self.progress_signal.emit,
                cancel=lambda: self._cancel)
            self.finished_signal.emit(summary)
        except Exception as e:  # noqa: BLE001
            self.error_signal.emit(str(e))


class UploadWfWorker(QThread):
    """把回溯拟合结果（walk_forward 桥接层）推荐参数上传回流云端。"""
    progress_signal = pyqtSignal(str)
    finished_signal = pyqtSignal(object)
    error_signal = pyqtSignal(str)

    def __init__(self, wf_result, parent=None):
        super().__init__(parent)
        self.wf_result = wf_result

    def run(self):
        try:
            root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            if root not in sys.path:
                sys.path.insert(0, root)
            from cloudsync.auto_cloud_pipeline import upload_wf_params
            summary = upload_wf_params(wf_result=self.wf_result,
                                       progress_cb=self.progress_signal.emit)
            self.finished_signal.emit(summary)
        except Exception as e:  # noqa: BLE001
            self.error_signal.emit(str(e))


class UploadParamsFileWorker(QThread):
    """直接上传拟合产物 data/params/backtest_params.json 到 COS params_key（等价 CLI cloudsync/cloud_upload_params.py）。"""
    progress_signal = pyqtSignal(str)
    finished_signal = pyqtSignal(object)
    error_signal = pyqtSignal(str)

    def __init__(self, path, cfg, parent=None):
        super().__init__(parent)
        self.path = path
        self.cfg = cfg

    def run(self):
        try:
            root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            if root not in sys.path:
                sys.path.insert(0, root)
            from cloudsync import cloud_upload_params  # noqa: E402
            ok, detail = cloud_upload_params.upload_params_file(self.cfg, self.path)
            self.progress_signal.emit(detail)
            self.finished_signal.emit({"ok": ok})
        except Exception as e:  # noqa: BLE001
            self.error_signal.emit(str(e))


class MainWindow(QMainWindow):
    """主窗口"""
    
    def __init__(self):
        super().__init__()
        self.ai_assistant = AIAssistant()
        # 2026-11-05：改成惰性属性（见 strategy_engine property）—— StrategyEngine 会连带 import pandas
        self._strategy_engine = None
        self.current_strategy = None
        self.backtest_results = None
        self.backtest_thread = None
        self.init_ui()

    # ── 2026-11-05 启动提速：老策略引擎惰性化 ──
    @property
    def strategy_engine(self):
        """老策略引擎（6 个内置策略）。`ui.strategy` 模块级 import pandas，
        原来在 __init__ 里直接构造 → 主窗口出现前就要付 pandas 的 1s + 冻结版的 .pyd 扫描。
        现在第一次真正用到（打开策略列表/跑回测）才创建。"""
        if self._strategy_engine is None:
            from ui.strategy import StrategyEngine
            self._strategy_engine = StrategyEngine()
        return self._strategy_engine

    def _apply_default_geometry(self):
        """按屏幕可用区域设默认窗口：16:10 上限 1440x900，小屏自动收窄居中（2026-12-21）。"""
        try:
            from PyQt5.QtWidgets import QApplication
            scr = QApplication.primaryScreen()
            if scr is None:
                self.setGeometry(60, 40, 1280, 800)
                return
            av = scr.availableGeometry()
            w = min(1440, int(av.width() * 0.86))
            h = min(900, int(av.height() * 0.86))
            if w < 960:
                w = max(800, av.width() - 40)
            if h < 600:
                h = max(520, av.height() - 40)
            # 高宽比约束：过宽时按 16:10 收窄，避免横跨整屏
            max_by_ratio = int(h * 1.6)
            if w > max_by_ratio:
                w = max_by_ratio
            x = av.x() + max(0, (av.width() - w) // 2)
            y = av.y() + max(0, (av.height() - h) // 3)
            self.setGeometry(x, y, w, h)
        except Exception:  # noqa: BLE001
            self.setGeometry(60, 40, 1280, 800)

    def init_ui(self):
        self.setWindowTitle("AutoQuant - 智能量化交易系统")
        self._apply_default_geometry()
        self.setStyleSheet("""
            QMainWindow {
                background-color: #1e1e1e;
            }
            QWidget {
                background-color: #1e1e1e;
                color: #d4d4d4;
            }
            QGroupBox {
                border: 1px solid #3c3c3c;
                border-radius: 5px;
                margin-top: 10px;
                padding-top: 10px;
                font-weight: bold;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 5px;
            }
            QPushButton {
                background-color: #0e639c;
                color: white;
                border: none;
                border-radius: 5px;
                padding: 8px 15px;
                min-height: 25px;
            }
            QPushButton:hover {
                background-color: #1177bb;
            }
            QPushButton:disabled {
                background-color: #3c3c3c;
            }
            QComboBox {
                background-color: #2d2d2d;
                border: 1px solid #3c3c3c;
                border-radius: 5px;
                padding: 5px;
            }
            QComboBox::drop-down {
                border: none;
            }
            QSpinBox, QDoubleSpinBox {
                background-color: #2d2d2d;
                border: 1px solid #3c3c3c;
                border-radius: 5px;
                padding: 5px;
            }
            QDateEdit {
                background-color: #2d2d2d;
                border: 1px solid #3c3c3c;
                border-radius: 5px;
                padding: 5px;
            }
            QLineEdit {
                background-color: #2d2d2d;
                border: 1px solid #3c3c3c;
                border-radius: 5px;
                padding: 5px;
            }
            QTabWidget::pane {
                border: 1px solid #3c3c3c;
                background-color: #1e1e1e;
            }
            QTabBar::tab {
                background-color: #2d2d2d;
                color: #d4d4d4;
                padding: 8px 20px;
                border: 1px solid #3c3c3c;
            }
            QTabBar::tab:selected {
                background-color: #0e639c;
            }
            QTableWidget {
                background-color: #2d2d2d;
                border: 1px solid #3c3c3c;
                gridline-color: #3c3c3c;
            }
            QTableWidget::item {
                padding: 5px;
            }
            QHeaderView::section {
                background-color: #3c3c3c;
                padding: 5px;
                border: 1px solid #3c3c3c;
            }
            QListWidget {
                background-color: #2d2d2d;
                border: 1px solid #3c3c3c;
                border-radius: 5px;
            }
            QListWidget::item {
                padding: 5px;
            }
            QListWidget::item:selected {
                background-color: #0e639c;
            }
        """)
        
        # 主布局
        main_widget = QWidget()
        self.setCentralWidget(main_widget)
        main_layout = QHBoxLayout(main_widget)
        self._main_layout = main_layout
        # 2026-12-21：解除子页最小宽度对窗口的强制约束（原工作台内联参数面板 minHint 1765
        # → 左右边缘无法拖动）；窗口最小 820×560，内部页可被压缩/滚动。
        try:
            from PyQt5.QtWidgets import QLayout as _QLayout
            main_layout.setSizeConstraint(_QLayout.SetNoConstraint)
            self.setMinimumSize(820, 560)
        except Exception:  # noqa: BLE001
            pass

        # ── 第一阶段: 只建骨架, 让窗口立即显示 ──
        # 左侧面板 + 8个标签页里的重控件(首个QDateEdit就要~3秒)会阻塞窗口显示,
        # 延迟到事件循环启动后构建, 期间显示加载提示。
        self._loading_label = QLabel("⏳ 正在初始化界面, 请稍候 ...")
        self._loading_label.setAlignment(Qt.AlignCenter)
        self._loading_label.setStyleSheet("font-size: 18px; color: #9cdcfe;")
        main_layout.addWidget(self._loading_label)
        QTimer.singleShot(50, self._build_ui_phase2)

    def _load_strategy_names(self):
        """延迟填策略下拉（避开启动期 import pandas/ui.strategy 约0.9s）。"""
        try:
            names = self.strategy_engine.get_available_strategies()
            if not names:
                return
            self.strategy_combo.blockSignals(True)
            self.strategy_combo.clear()
            self.strategy_combo.addItems(names)
            self.strategy_combo.blockSignals(False)
        except Exception:
            pass

    def _build_ui_phase2(self):
        """第二阶段: 构建左侧面板与全部标签页(窗口已显示, 不阻塞启动)。"""
        import time as _time
        _t0 = _time.perf_counter()
        # 2026-10-29：分段计时（启动慢时直接看是哪个页拖的，写进日志便于复现）
        _marks = []

        def _mark(label):
            _marks.append((label, _time.perf_counter() - _t0))

        main_layout = self._main_layout
        main_layout.removeWidget(self._loading_label)
        self._loading_label.deleteLater()

        # 左侧控制面板
        left_panel = QWidget()
        left_layout = QVBoxLayout(left_panel)
        left_panel.setMaximumWidth(350)
        
        # 策略选择
        strategy_group = QGroupBox("策略设置")
        strategy_layout = QFormLayout()
        
        self.strategy_combo = QComboBox()
        # 2026-11-29 启动提速：get_available_strategies() 会 import ui.strategy
        # （含 pandas，冻结版约 0.9s）。先给占位让首屏先出，事件循环后再填真实列表。
        self.strategy_combo.addItem("加载中…")
        QTimer.singleShot(300, self._load_strategy_names)
        self.strategy_combo.currentTextChanged.connect(self.on_strategy_changed)
        strategy_layout.addRow("策略类型:", self.strategy_combo)
        
        # 参数设置
        self.param_short = QSpinBox()
        self.param_short.setRange(1, 100)
        self.param_short.setValue(20)
        strategy_layout.addRow("短期窗口:", self.param_short)
        
        self.param_long = QSpinBox()
        self.param_long.setRange(1, 200)
        self.param_long.setValue(60)
        strategy_layout.addRow("长期窗口:", self.param_long)
        
        strategy_group.setLayout(strategy_layout)
        left_layout.addWidget(strategy_group)
        
        # 回测设置
        backtest_group = QGroupBox("回测设置")
        backtest_layout = QFormLayout()
        
        self.symbol_input = QLineEdit("AAPL")
        backtest_layout.addRow("股票代码:", self.symbol_input)
        
        self.start_date = QDateEdit()
        self.start_date.setDate(QDate(2020, 1, 1))
        backtest_layout.addRow("开始日期:", self.start_date)
        
        self.end_date = QDateEdit()
        self.end_date.setDate(QDate(2023, 12, 31))
        backtest_layout.addRow("结束日期:", self.end_date)
        
        self.capital_input = QDoubleSpinBox()
        self.capital_input.setRange(1000, 10000000)
        self.capital_input.setValue(100000)
        self.capital_input.setPrefix("$ ")
        backtest_layout.addRow("初始资金:", self.capital_input)
        
        self.commission_input = QDoubleSpinBox()
        self.commission_input.setRange(0, 0.01)
        self.commission_input.setValue(0.001)
        self.commission_input.setDecimals(4)
        backtest_layout.addRow("佣金率:", self.commission_input)
        
        backtest_group.setLayout(backtest_layout)
        left_layout.addWidget(backtest_group)
        
        # 数据源设置
        data_group = QGroupBox("数据源")
        data_layout = QFormLayout()
        
        self.data_source_combo = QComboBox()
        self.data_source_combo.addItems(['yahoo', 'csv', 'sqlite'])
        data_layout.addRow("数据源:", self.data_source_combo)
        
        self.load_data_btn = QPushButton("加载CSV数据")
        self.load_data_btn.clicked.connect(self.load_csv_data)
        data_layout.addRow(self.load_data_btn)
        
        data_group.setLayout(data_layout)
        left_layout.addWidget(data_group)
        
        # 股票筛选设置
        filter_group = QGroupBox("股票筛选")
        filter_layout = QFormLayout()
        
        # 主板股票过滤复选框（默认勾选）
        self.main_board_checkbox = QCheckBox("只分析主板股票")
        self.main_board_checkbox.setChecked(True)  # 默认勾选
        self.main_board_checkbox.setToolTip(
            "主板股票:\n"
            "- 沪市主板: 600xxx, 601xxx, 603xxx\n"
            "- 深市主板: 000xxx, 001xxx\n\n"
            "排除:\n"
            "- 科创板 (688xxx)\n"
            "- 创业板 (300xxx)\n"
            "- 北交所 (8xxxxx)"
        )
        filter_layout.addRow(self.main_board_checkbox)
        
        # 指数选择
        self.index_combo = QComboBox()
        self.index_combo.addItems(['中证A500', '中证500', '沪深300', '全市场'])
        self.index_combo.setToolTip("选择参考指数成分股作为筛选范围")
        filter_layout.addRow("参考指数:", self.index_combo)
        
        # 获取主板股票按钮
        self.fetch_mainboard_btn = QPushButton("获取主板股票列表")
        self.fetch_mainboard_btn.clicked.connect(self.fetch_mainboard_stocks)
        filter_layout.addRow(self.fetch_mainboard_btn)
        
        # 显示当前股票数量
        self.stock_count_label = QLabel("主板股票: 0 只")
        filter_layout.addRow(self.stock_count_label)
        
        filter_group.setLayout(filter_layout)
        left_layout.addWidget(filter_group)
        
        # 操作按钮
        button_group = QGroupBox("操作")
        button_layout = QVBoxLayout()
        
        self.run_backtest_btn = QPushButton("▶ 开始回测")
        self.run_backtest_btn.clicked.connect(self.run_backtest)
        button_layout.addWidget(self.run_backtest_btn)
        
        self.compare_btn = QPushButton("策略对比")
        self.compare_btn.clicked.connect(self.compare_strategies)
        button_layout.addWidget(self.compare_btn)
        
        self.export_btn = QPushButton("💾 导出结果")
        self.export_btn.clicked.connect(self.export_results)
        button_layout.addWidget(self.export_btn)
        
        button_group.setLayout(button_layout)
        left_layout.addWidget(button_group)
        
        # 进度条
        self.progress_bar = QProgressBar()
        self.progress_bar.setVisible(False)
        left_layout.addWidget(self.progress_bar)
        
        left_layout.addStretch()
        main_layout.addWidget(left_panel)
        # 2026-10-26：APK 没有这块老参数栏（策略设置/回测设置/数据源/股票筛选）。
        # 为了「exe UI = APK UI」，默认隐藏，需要时点状态栏「参数面板」再展开。
        self.left_panel = left_panel
        left_panel.setVisible(False)
        _mark("左侧参数面板")
        
        # 右侧主区域
        right_panel = QTabWidget()
        # 2026-11-05：「雷达」页要按关键字在（重排后的）标签树里跳转，保留主标签树引用
        self.right_panel = right_panel
        
        # AI对话标签页（2026-11-29 惰性构造：首屏不 import agent 相关模块）
        from ui.gui.apk_layout import LazyTab
        self.chat_widget = LazyTab(lambda: ChatWidget(self.ai_assistant), "AI助手")
        right_panel.addTab(self.chat_widget, "AI助手")
        
        # Agent 智能体标签页（计划-执行循环 / 自动复盘 / 工具集）
        # 2026-11-05 用户要求：删除「量化选股 → AI 分析」页（即本 Agent 页），不再挂进主标签树。
        # 对象仍创建（供将来深链/调试取用），只是不上屏。
        from ui.gui.agent_tab import AgentTab
        self.agent_tab = AgentTab()
        _mark("AI助手+Agent(不上屏)")
        
        # 回测结果（老策略引擎）：2026-10-26 取消独立 Tab。
        # 原因：APK 无此页；回测能力已由「回测与拟合」「工作台回测」覆盖。
        # 控件与导出能力保留，回测结束后以弹窗呈现（见 _show_bt_result_dialog）。
        self._bt_result_host = QWidget()
        results_layout = QVBoxLayout(self._bt_result_host)

        # 绩效指标表格
        self.metrics_table = QTableWidget()
        self.metrics_table.setColumnCount(2)
        self.metrics_table.setHorizontalHeaderLabels(['指标', '数值'])
        self.metrics_table.horizontalHeader().setStretchLastSection(True)
        results_layout.addWidget(self.metrics_table)

        # 图表区域
        charts_splitter = QSplitter(Qt.Horizontal)

        # 2026-11-05：延迟到第一次画图才创建（见 _LazyCanvas）
        self.equity_canvas = _LazyCanvas(self, width=5, height=3)
        charts_splitter.addWidget(self.equity_canvas)

        self.drawdown_canvas = _LazyCanvas(self, width=5, height=3)
        charts_splitter.addWidget(self.drawdown_canvas)

        results_layout.addWidget(charts_splitter)
        self._bt_result_dialog = None
        
        # 策略页（2026-11-05 重写：**完全镜像 APK `ui/StrategyListFragment`**）
        #   旧实现只是 QListWidget + 6 个硬编码玩具策略（sma/macd/rsi/bollinger/crossover/multifactor），
        #   用户反馈「exe 的策略怎么只有几个」即此。新页读 `assets/usecases/*_usecase.xml`
        #   —— 与 APK/PC 选股同一条链的单一事实源，按 短线/中线/长线/基金 分组折叠，
        #   带「热门周期 / 交易日 / 仅主板 / 执行策略 / 导出报告」等与 APK 同款控件。
        try:
            from ui.gui.strategy_list_tab import StrategyListTab
            self.strategy_tab = LazyTab(lambda: StrategyListTab(), "策略列表")
            right_panel.addTab(self.strategy_tab, "策略列表")
        except Exception as _e:  # noqa: BLE001
            print(f"[gui] 策略页加载失败: {_e}")
        # 旧属性保留为 None，避免历史代码误引用（真正的「从AI添加策略」仍可用 add_strategy_from_ai）
        self.strategy_list = None
        self.add_strategy_btn = None

        # 注：选股推送守护已并入「选股建仓」页（self.daemon_tab 在那里创建，带 ⏰ 定时开关）

        # APK↔PC 登录即聊消息消费者（APK 远程发消息 → AI 回复回传 APK）
        from ui.gui.msg_consumer_tab import MsgConsumerTab
        self.msg_consumer_tab = LazyTab(lambda: MsgConsumerTab(), "消息消费")
        right_panel.addTab(self.msg_consumer_tab, "消息消费")
        
        # 合并持仓页（2026-12-17 镜像 APK HoldingsMergedFragment：账户/做T/解套/通知；
        # 「账户管理」「买卖评估」不占 Tab，挂账户工具条弹对话框）
        try:
            from ui.gui.holdings_merged_tab import HoldingsMergedTab
            self.holdings_merged_tab = HoldingsMergedTab()
            try:
                self.holdings_merged_tab.set_eval_factory(self._build_holding_tab)
            except Exception as _e2:  # noqa: BLE001
                print(f"[gui] 持仓评估入口注入失败(不影响其它页): {_e2}")
            right_panel.addTab(self.holdings_merged_tab, "合并持仓")
        except Exception as _e:  # noqa: BLE001
            print(f"[gui] 合并持仓 tab 加载失败(不影响其它页): {_e}")
            # 兜底：合并持仓不可用时，评估页退回独立 Tab（不丢功能）
            try:
                right_panel.addTab(self._build_holding_tab(), "持仓评估")
            except Exception:  # noqa: BLE001
                pass
        _mark("合并持仓(懒加载)")

        # 自选 / AI精选 统一视图（2026-10-23 镜像 APK WatchlistUnifiedFragment：
        # 自选=纯平面清单，AI精选=按周期分组 全部/短线/中线/长线；数据=手机云同步镜像）
        try:
            from ui.gui.watchlist_tab import WatchlistTab
            self.watchlist_tab = LazyTab(lambda: WatchlistTab(), "自选/AI精选")
            right_panel.addTab(self.watchlist_tab, "自选/AI精选")
        except Exception as _e:  # noqa: BLE001
            print(f"[gui] 自选/AI精选 tab 加载失败(不影响其它页): {_e}")

        # 2027-01-01：镜像 APK BuriedCompareFragment（ETF持仓/高息/因子/信号低吸 四源共振对照）
        try:
            from ui.gui.buried_compare_tab import BuriedCompareTab
            self.buried_compare_tab = LazyTab(lambda: BuriedCompareTab(), "埋伏对照")
            right_panel.addTab(self.buried_compare_tab, "埋伏对照")
        except Exception as _e:  # noqa: BLE001
            print(f"[gui] 埋伏对照 tab 加载失败(不影响其它页): {_e}")

        # 雷达（2026-11-05，镜像 APK 新页 AmbushFragment）：
        # 顶部 TOP5（data/picks/ambush_top5.json，与手机同一份）+ 五路入口跳转（抄底/ETF/高息/因子/指标）
        try:
            from ui.gui.ambush_tab import AmbushTab
            # 2026-12-11：AmbushTab.__init__ 会同步 load_store()（395MB），改 LazyTab 后只在点开时付一次。
            self.ambush_tab = LazyTab(
                lambda: AmbushTab(root_getter=lambda: getattr(self, "right_panel", None)), "雷达")
            right_panel.addTab(self.ambush_tab, "雷达")
        except Exception as _e:  # noqa: BLE001
            print(f"[gui] 雷达 tab 加载失败(不影响其它页): {_e}")

        # 2026-12-11 用户口径：补 exe「巡诊」页 —— 竞价龙头（D+1~D+5 + 历史台账）/
        # 股池（备选池）埋伏（D+1~D+5 + 汇总 + 观察区，可重算全池）。
        # 2026-12-12：这两个页的重量级 import 推迟到真正点开时，
        # 避免冻结 exe 启动阶段把 Qt 插件/页面模块一起加载导致启动崩溃。
        def _mk_auction_patrol():
            from ui.gui.auction_tab import AuctionPatrolTab
            return AuctionPatrolTab()
        def _mk_ambush_patrol():
            from ui.gui.ambush_patrol_tab import AmbushPatrolTab
            return AmbushPatrolTab()
        # 2026-12-30：改名「备选埋伏巡诊」，与 APK 备选池埋伏口径一致
        try:
            self.auction_patrol_tab = LazyTab(_mk_auction_patrol, "竞价龙头巡诊")
            right_panel.addTab(self.auction_patrol_tab, "竞价龙头巡诊")
        except Exception as _e:  # noqa: BLE001
            print(f"[gui] 竞价龙头巡诊 tab 加载失败(不影响其它页): {_e}")
        try:
            self.ambush_patrol_tab = LazyTab(_mk_ambush_patrol, "备选埋伏巡诊")
            right_panel.addTab(self.ambush_patrol_tab, "备选埋伏巡诊")
        except Exception as _e:  # noqa: BLE001
            print(f"[gui] 备选埋伏巡诊 tab 加载失败(不影响其它页): {_e}")
        # 2026-12-30 用户口径：账户管理→巡诊移入「自动交易 → 巡诊」，拆 paper 巡诊 / QMT 巡诊
        def _mk_scope_patrol(scope):
            from ui.gui.patrol_scope_tab import PatrolScopeTab
            return PatrolScopeTab(scope)
        for scope, title in (("paper", "paper 巡诊"), ("qmt", "QMT 巡诊")):
            try:
                tab = LazyTab(lambda s=scope: _mk_scope_patrol(s), title)
                setattr(self, ("paper_patrol_tab" if scope == "paper" else "qmt_patrol_tab"), tab)
                right_panel.addTab(tab, title)
            except Exception as _e:  # noqa: BLE001
                print(f"[gui] {title} 加载失败(不影响其它页): {_e}")

        # 2026-12-08 用户口径：exe 不再单列「共振埋伏」「共振交易」两页 ——
        # APK 已于 2026-11-16 把共振埋伏并入「雷达 TOP10」（共振≥3 为必要条件 + 共振列），
        # 从未有独立的「共振交易」页。exe 的 UI 必须与 APK 一致，故两页移除
        # （模块已归档 data/_deleted_20261208/）。

        # 抄底标签页（2026-10-14 与 APK 同步：连跌榜/超跌/ETF低吸/埋伏 四源合并 + ETF持有标注）
        try:
            from ui.gui.dip_tab import DipTab
            self.dip_tab = LazyTab(lambda: DipTab(), "抄底")
            right_panel.addTab(self.dip_tab, "抄底")
        except Exception as _e:  # noqa: BLE001
            print(f"[gui] 抄底 tab 加载失败(不影响其它页): {_e}")

        # ETF 低位选股标签页（紧邻实仓/持仓评估；引擎 smalltools/screen/etf_buy.py v0.3；2026-09-06 与 APK 工作台标题对齐为“ETF”）
        from ui.gui.etf_tab import EtfTab
        self.etf_tab = LazyTab(lambda: EtfTab(), "ETF")
        right_panel.addTab(self.etf_tab, "ETF")

        # 2026-12-17 口径（对齐 APK commit 2fc552a8）：APK 股池把「行业/概念」
        # 合并为一个「板块」入口（SectorBoardFragment 内部二级切行业/概念，
        # 因东财 t:2/t:3 数据源不同不能删）。exe 同步：只挂 龙头 + 板块 两个 tab，
        # 板块页用 MarketHotTab 自带的「行业/概念」下拉做内部切换，不再单列概念页。
        # 保留 self.market_hot_tab 指向「龙头」，兼容旧代码引用。
        from ui.gui.market_hot_tab import MarketHotTab
        self.market_hot_tab = LazyTab(lambda: MarketHotTab(concept=False), "龙头")
        right_panel.addTab(self.market_hot_tab, "龙头")
        self.sector_board_tab = LazyTab(lambda: MarketHotTab(concept=False), "板块")
        right_panel.addTab(self.sector_board_tab, "板块")
        _mark("自选/抄底/ETF/龙头/板块")

        # 2026-12-27 用户口径：热点新闻已在「行情」页，exe「我的」下不再单列热点新闻页
        self.news_tab = None

        # 复盘工具台标签页（2026-09-18：选股复盘/实仓扫描/加息影响表/埋伏扫描 一键PNG；
        # 引擎 = smalltools/review/review_tools.py，GUI 与命令行同一入口）
        from ui.gui.review_tab import ReviewTab
        self.review_tab = LazyTab(lambda: ReviewTab(), "复盘")
        right_panel.addTab(self.review_tab, "复盘")

        # 经验笔记（2026-10-25：与 APK「我的工作台 → 统计 → 经验笔记」同源，
        # 读同一份 app/src/main/assets/data/experience_notes.json；只读浏览）
        try:
            from ui.gui.notes_tab import NotesTab
            self.notes_tab = LazyTab(lambda: NotesTab(), "经验笔记")
            right_panel.addTab(self.notes_tab, "经验笔记")
        except Exception as _e:  # noqa: BLE001
            print(f"[gui] 经验笔记 tab 加载失败(不影响其它页): {_e}")

        # 四周期刷新（2026-10-26：等价 APK 工作台「选股 → 刷新」，
        # 引擎 smalltools/workbench/quad_refresh.py，与 APK 同一份 usecase XML，日志实时）
        try:
            from ui.gui.refresh_tab import RefreshTab
            self.refresh_tab = LazyTab(lambda: RefreshTab(), "四周期刷新")
            right_panel.addTab(self.refresh_tab, "四周期刷新")
        except Exception as _e:  # noqa: BLE001
            print(f"[gui] 四周期刷新 tab 加载失败(不影响其它页): {_e}")

        # Pipeline 编辑器（2026-11-02：PC 端从零补上，镜像 APK TopologyEditorActivity）
        # 直接读写三端共用的 app/src/main/assets/usecases/*.xml —— 这是选股单一事实源。
        try:
            from ui.gui.pipeline_tab import PipelineEditorTab
            self.pipeline_tab = LazyTab(lambda: PipelineEditorTab(), "Pipeline")
            right_panel.addTab(self.pipeline_tab, "Pipeline")
        except Exception as _e:  # noqa: BLE001
            print(f"[gui] Pipeline 编辑器 tab 加载失败(不影响其它页): {_e}")

        # 统计与信号（惰性构造；2026-12-08 改为静态 import 类 —— 原 `__import__` 动态写法
        # 在 PyInstaller 冻结包里不可见，打包后报 no module named 'ui.gui.stats_tab'）
        try:
            from ui.gui.apk_layout import LazyTab
            from ui.gui.stats_tab import StatsTab as _StatsTab
            self.stats_tab = LazyTab(lambda: _StatsTab(), "统计与信号")
            right_panel.addTab(self.stats_tab, "统计与信号")
        except Exception as _e:  # noqa: BLE001
            print(f"[gui] 统计与信号 tab 加载失败(不影响其它页): {_e}")

        # 股票标签页（参考 APK「股票」栏：K线趋势扫描+趋势标签 / 龙头自选，双击开K线图）
        from ui.gui.stock_tab import StockTab
        self.stock_tab = LazyTab(lambda: StockTab(), "股票")
        right_panel.addTab(self.stock_tab, "股票")

        # 2027-01-01：原「远程→守护」与「自动交易→交易与运维」重叠，已合并为
        # 交易与运维顶部「🟢 守护总控」弹窗（与 daemon_ctl.py 同源，单一入口）。
        # QMT 全景监控（惰性构造；2026-12-08 同样改静态 import，修冻结包 no module named
        # 'ui.gui.qmt_monitor_tab' —— 用户实测 exe 报错）
        try:
            from ui.gui.apk_layout import LazyTab
            from ui.gui.qmt_monitor_tab import QmtMonitorTab as _QmtMonitorTab
            # 2026-12-29 用户口径：QMT 页改名「账户管理」，内含 QMT / 模拟盘 两视角（PC账户已移除）；
            # 原「模拟盘」独立页删除（模拟盘数据已并入账户管理）。
            self.qmt_monitor_tab = LazyTab(lambda: _QmtMonitorTab(), "账户管理")
            right_panel.addTab(self.qmt_monitor_tab, "账户管理")
            from ui.gui.qmt_status_tab import QmtStatusTab as _QmtStatusTab
            self.qmt_status_tab = LazyTab(lambda: _QmtStatusTab(), "QMT系统状态")
            right_panel.addTab(self.qmt_status_tab, "QMT系统状态")
            # 2026-12-27 用户口径：QMT 日线/分时/账户/成交等数据单独放右侧页面
            from ui.gui.qmt_data_tab import QmtDataTab as _QmtDataTab
            self.qmt_data_tab = LazyTab(lambda: _QmtDataTab(), "QMT数据")
            right_panel.addTab(self.qmt_data_tab, "QMT数据")
            # 2026-12-27 用户口径：任务管理从账户管理分段提升为「自动交易 → 任务管理」独立二级页
            from ui.gui.auto_trade_tab import AutoTradeTab as _AutoTradeTab
            self.task_tab = LazyTab(lambda: _AutoTradeTab(), "任务管理")
            right_panel.addTab(self.task_tab, "任务管理")
        except Exception as _e:
            print(f"[gui] 账户管理 tab 加载失败(不影响其它页): {_e}")

        # 交易与运维（2026-12-09）：把原「自动交易」+「运维命令」并成一个场景化页面。
        # 按「什么时候用 → 点哪里 → 执行什么命令 → 结果怎么读」组织；
        # 原两页的完整能力收进新页底部「高级区」，能力不丢但首屏不再堆命令。
        try:
            from ui.gui.trade_ops_tab import TradeOpsTab
            self.trade_ops_tab = LazyTab(lambda: TradeOpsTab(), "交易与运维")
            right_panel.addTab(self.trade_ops_tab, "交易与运维")
        except Exception as _e:
            print(f"[gui] 交易与运维 tab 加载失败(不影响其它页): {_e}")
        _mark("新闻/复盘/笔记/刷新/统计/股票/守护/账户管理/交易与运维")
        
        # 2026-12-18 用户口径：取消「四周期刷新 / 选股建仓」两页区分 → 只保留单页选股（RefreshTab：
        # 刷新/停止/清空日志 + 选股结果保留 + 巡诊记录）。原选股建仓页不再上屏（方法保留，不挂 Tab）。
        # 回测与拟合标签页（合并原「四周期回测」+「回溯拟合」：
        # 子页1 参数评估=固定参数逐日回放（含昨日验证）；子页2 滚动拟合=样本外滚动调参）
        right_panel.addTab(self._build_bt_wf_tab(), "回测与拟合")
        _mark("回测与拟合")

        # 工作台统一回测标签页（对应 APK 我的工作台 回测能力，封装 smalltools/workbench/workbench.py 四策略）
        from ui.gui.workbench_tab import WorkbenchBacktestTab
        self.workbench_tab = LazyTab(lambda: WorkbenchBacktestTab(), "工作台回测")
        right_panel.addTab(self.workbench_tab, "工作台回测")

        # 2026-11-05 用户口径：**不要「着陆页」** —— APK 没有这一页，进「量化选股」直接落在
        # 「我的工作台 → 选股」。对象仍然创建（供 goto_deep/深链复用），但**不再挂进标签树**，
        # 否则它会被 apk_layout 的"未归类"逻辑收进「我的 → 未归类」。
        try:
            from ui.gui.workbench_home_tab import WorkbenchHomeTab
            self.workbench_home = WorkbenchHomeTab(main_tabs=right_panel)
        except Exception as _e:  # noqa: BLE001
            print(f"[gui] 我的工作台着陆页加载失败(不影响其它页): {_e}")

        # 因子研究（2026-10-27，工作台内页）：Alpha158 因子体检(IC/ICIR/分层) +
        # LGBM 排序选股回测；算法全在 smalltools/_alpha158|_factor_ic|lgb_rank.py，
        # 与 CLI 同一份实现（方法论出处 Qlib，不是 import qlib）
        try:
            from ui.gui.factor_tab import FactorTab
            self.factor_tab = LazyTab(lambda: FactorTab(), "因子")
            right_panel.addTab(self.factor_tab, "因子")
        except Exception as _e:  # noqa: BLE001
            print(f"[gui] 因子研究 tab 加载失败(不影响其它页): {_e}")

        # 高息埋伏（2026-10-27；2026-10-29 由「高股息」更名「高息」与 APK 同步）
        # 算法 = smalltools/dividend/dividend_watch.py，与 APK 共用 usecase/dividend_watch_pipeline.xml
        try:
            from ui.gui.dividend_tab import DividendTab
            self.dividend_tab = LazyTab(lambda: DividendTab(), "高息")
            right_panel.addTab(self.dividend_tab, "高息")
        except Exception as _e:  # noqa: BLE001
            print(f"[gui] 高息 tab 加载失败(不影响其它页): {_e}")

        # 2026-12-08 用户口径：APK 没有独立「强势」页 —— 强势是**埋伏结果页的一个列**
        # （WboShort.kt 趋势标签：c>MA20>MA60 且 20 日涨幅≥3%）。exe 已把该列并入「雷达」表，
        # 独立页删除（模块 strong_tab.py 同时删除，git 历史可恢复）。
        # 行情（2026-12-17 镜像 APK MarketOverviewFragment：A股状态 / 沪深成交额 / 全球指数 / 要闻）
        try:
            from ui.gui.market_overview_tab import MarketOverviewTab
            self.market_overview_tab = LazyTab(lambda: MarketOverviewTab(), "市场行情")
            right_panel.addTab(self.market_overview_tab, "市场行情")
        except Exception as _e:  # noqa: BLE001
            print(f"[gui] 行情 tab 加载失败(不影响其它页): {_e}")
        # 指标（K线趋势 / 六信号打分）：2026-12-17 起并入「股池 → 扫描」（StockTab 子页），
        # 不再单列一级 Tab（APK 同款）。

        # 自动交易原为一级 Tab；2026-12-09 已并入「交易与运维」高级区，
        # 模块 AutoTradeTab 仍保留并在高级区懒加载，不再单独挂载。

        # 实盘监控（2026-10-27）：vnpy MainEngine 执行层监控——持仓/委托/成交/撤单。
        # 与「自动交易」互补：自动交易页管策略与模拟盘，本页管真实柜台执行结果。
        # 2026-12-08 用户实测「本机没安装 vnpy」：冻结 exe 未内置 vnpy（vnpy_ctp 打不进 PyInstaller），
        # 打包版直接不挂这一页（A 股实盘走「QMT 持仓/委托/成交」）；源码运行且装了 vnpy 时才出现。
        try:
            from ui.gui.live_tab import LiveTab, vnpy_available
            if getattr(sys, "frozen", False) and not vnpy_available():
                print("[gui] 实盘监控 tab 跳过：冻结包未内置 vnpy（A股实盘用「账户管理」）")
            else:
                self.live_tab = LazyTab(lambda: LiveTab(), "实盘监控")
                right_panel.addTab(self.live_tab, "实盘监控")
        except Exception as _e:  # noqa: BLE001
            print(f"[gui] 实盘监控 tab 加载失败(不影响其它页): {_e}")

        # 设置（2026-10-26：镜像 APK「我的 → 设置」，AI 的 Provider/模型/API Key 统一在这里配，
        # AI 分析页内不再重复放设置项）
        try:
            from ui.gui.settings_tab import SettingsTab
            self.settings_tab = LazyTab(lambda: SettingsTab(), "设置")
            right_panel.addTab(self.settings_tab, "设置")
        except Exception as _e:  # noqa: BLE001
            print(f"[gui] 设置 tab 加载失败(不影响其它页): {_e}")

        # 2026-12-17 用户口径：删除独立「APK构建」页（编译安装已并入命令表一条命令）。

        # 命令表页（2026-12-17 上移为一级「命令表」，不再包在「🧰 工具」分组下）。
        #   组件宿主无关（只认命令表格式），命令清单来自内置 + 仓库/外部 JSON。
        try:
            from ui.gui.tools_tab import ToolsTab
            self.tools_tab = LazyTab(lambda: ToolsTab(), "工具命令表")
            right_panel.addTab(self.tools_tab, "工具命令表")
        except Exception as _e:  # noqa: BLE001
            print(f"[gui] 工具命令表 tab 加载失败(不影响其它页): {_e}")

        # ══ 2026-10-26：按 APK 的 5 一级导航（对话/远程/股票/量化选股/我的）重排标签页 ══
        # 只重排容器，不改页面实现；找不到归属的页面收进「我的 → 未归类」，不丢功能。
        try:
            from ui.gui.apk_layout import regroup_like_apk
            self._tab_items = regroup_like_apk(right_panel)
            print("[gui] 已按 APK 导航重排: %d 个一级页"
                  % right_panel.count(), [right_panel.tabText(i) for i in range(right_panel.count())])
        except Exception as _e:  # noqa: BLE001
            print(f"[gui] APK 导航重排失败(保留原扁平标签): {_e}")

        # 2026-12-21：长文本 QLabel 不换行会把主窗口最小宽度撑到 1700+（左右边缘拉不动）
        # → 统一给长标签开 wordWrap；小窗口可自由横向缩放。
        try:
            from PyQt5.QtWidgets import QLabel as _QLbl
            for _lab in right_panel.findChildren(_QLbl):
                if not _lab.wordWrap() and len(_lab.text() or "") > 28:
                    _lab.setWordWrap(True)
                    _lab.setMinimumWidth(0)
        except Exception:  # noqa: BLE001
            pass

        main_layout.addWidget(right_panel, 1)
        
        # 状态栏
        import logging as _logging
        # 2026-12-23：APK 备选池/雷达/龙头/板块都有「埋伏」按钮（点开强共振埋伏扫描面板），
        # exe 同步：这四个页面顶部统一加「🎯埋伏」按钮，跳到「备选埋伏巡诊」并触发扫描。
        def _goto_ambush():
            try:
                # 2026-12-30 修：regroup_like_apk 重排后「备选埋伏巡诊」在「自动交易」分组的
                # 内层 QTabWidget 里，right_panel.indexOf() 恒为 -1 → 按钮静默无反应。
                # 用 goto_deep 逐级跳转，先立即 reload 展示已有巡诊，再按需后台重扫。
                from ui.gui.apk_layout import goto_deep
                from PyQt5.QtCore import QTimer
                from PyQt5.QtWidgets import QTabWidget
                if not goto_deep(right_panel, "备选埋伏巡诊"):
                    return
                real = getattr(self.ambush_patrol_tab, "_lazy_real", None)
                if real is None and hasattr(self.ambush_patrol_tab, "_ensure_real"):
                    real = self.ambush_patrol_tab._ensure_real()
                if real is None:
                    return
                real.reload()

                def _select_ambush_exact():
                    # 直接按 widget 指针选中其父 QTabWidget，并逐级把祖先切到该分支
                    p = self.ambush_patrol_tab.parentWidget()
                    while p is not None and not isinstance(p, QTabWidget):
                        p = p.parentWidget()
                    if p is None:
                        return
                    i = p.indexOf(self.ambush_patrol_tab)
                    if i >= 0:
                        p.setCurrentIndex(i)
                    anc = p.parentWidget()
                    while anc is not None:
                        if isinstance(anc, QTabWidget):
                            j = anc.indexOf(p)
                            if j >= 0:
                                anc.setCurrentIndex(j)
                            p = anc
                        anc = anc.parentWidget()
                QTimer.singleShot(200, _select_ambush_exact)
                from ui.paths import repo_data_dir
                import time as _time
                p = os.path.join(repo_data_dir(), "picks", "resonance_ambush.json")
                age = _time.time() - os.path.getmtime(p) if os.path.isfile(p) else 1e9
                if age > 86400:
                    real.rescan()
                else:
                    real.status.setText("已显示最新备选埋伏巡诊；如需全池重算请点「重算全池」")
            except Exception:  # noqa: BLE001
                pass
        # 2026-12-24 修：上面的 tab 全是 LazyTab，直接取 .layout() 只会拿到「加载中」占位布局，
        # 按钮从未真正挂上；改为包一层 factory，保持惰性加载的同时覆盖股池 5 页（含「扫描」）。
        from PyQt5.QtWidgets import QVBoxLayout as _QVBox
        def _first_hbox(layout, depth=0):
            """在前两层布局里找第一条横向控制条（兼容 QWidget/QVBoxLayout 包装）。"""
            if layout is None or depth > 2:
                return None
            for i in range(layout.count()):
                it = layout.itemAt(i)
                if it is None:
                    continue
                if isinstance(it, QHBoxLayout):
                    return it
                w = it.widget()
                if w is not None:
                    found = _first_hbox(w.layout(), depth + 1)
                    if found is not None:
                        return found
                elif isinstance(it, _QVBox):
                    found = _first_hbox(it, depth + 1)
                    if found is not None:
                        return found
            return None

        self._goto_ambush_global = _goto_ambush
        def _attach_ambush(_real):
            try:
                # 2026-12-27：扫描页删除顶部空白行后，埋伏并入 K 线趋势行（trend_row，位于刷新之后）
                _target = getattr(_real, "trend_row", None) or _first_hbox(_real.layout())
                if _target is None:
                    return
                _b = QPushButton("🎯 埋伏")
                _b.setObjectName("ambush_entry_btn")
                _b.setToolTip("强共振埋伏扫描（与 APK 备选池/雷达/扫描/龙头/板块 埋伏同功能）")
                _b.setStyleSheet("background:#6A1B9A;color:#fff;font-size:15px;padding:4px 10px;border-radius:6px;")
                _b.clicked.connect(_goto_ambush)
                _target.addWidget(_b)
            except Exception:  # noqa: BLE001
                pass
        # 备选池/雷达五页已直接用 gui_kit.apk_pool_bar 内建「埋伏」，不再由这里重复注入
        for _tab in (getattr(self, "stock_tab", None),         # 扫描
                     getattr(self, "market_hot_tab", None),    # 龙头
                     getattr(self, "sector_board_tab", None)): # 板块
            if _tab is None or not hasattr(_tab, "_lazy_factory"):
                continue
            _old_fac = _tab._lazy_factory
            def _wrap(fac=_old_fac):
                def _make():
                    real = fac()
                    _attach_ambush(real)
                    return real
                return _make
            _tab._lazy_factory = _wrap()
            # 已在 _goto_ambush 之前构造过的页，直接补挂
            if getattr(_tab, "_lazy_real", None) is not None:
                _attach_ambush(_tab._lazy_real)
        _mark("其余页(工作台/因子/股息/自动交易/实盘/设置)")
        _logging.getLogger('AutoQuant.gui').info(
            f"界面第二阶段构建完成, 耗时 {_time.perf_counter()-_t0:.2f}s"
            + " | 分段: " + ", ".join("%s=%.2fs" % (k, v) for k, v in _marks))
        self.statusBar().showMessage("就绪 | AutoQuant v1.0.0")
        self.sync_btn = QPushButton("云端同步")
        self.sync_btn.setToolTip(
            "检查 COS 新数据 → 自动拟合 → 参数回流手机端\n"
            "2026-12-12 起：拟合闭环改为**手动触发**（在「自动交易 → 交易与运维」面板\n"
            "点「☁ 下载 7 包 → 拟合 → 上传参数」）。这里保留快速入口，等价于手动点击。")
        self.sync_btn.clicked.connect(self._sync_now)
        self.statusBar().addPermanentWidget(self.sync_btn)

        # 2026-10-26：老参数面板默认隐藏（APK 无此栏），状态栏留一个开关，功能不丢
        self.panel_btn = QPushButton("参数面板")
        self.panel_btn.setCheckable(True)
        self.panel_btn.setToolTip("显示/隐藏左侧旧参数面板（策略设置/回测设置/数据源/股票筛选）")
        self.panel_btn.toggled.connect(
            lambda on: getattr(self, "left_panel", None) and self.left_panel.setVisible(on))
        self.statusBar().addPermanentWidget(self.panel_btn)
        self.cloud_thread = None
        # 2026-12-12：启动**不再自动**跑「下载→拟合→上传」闭环。
        # 原因：拟合要构建信号缓存（加载 400MB 行情库），实测峰值 4~6GB 虚拟内存，
        # 启动 2s 后即抢占 CPU，2026-12-11 上午两次触发系统「低虚拟内存」告警
        # （python 6.2GB / AutoQuant-GUI 4.3GB）。用户口径：**放到「自动交易」面板，
        # 经手动点击之后再执行**（见 ui/gui/trade_ops_tab.py 的「☁ 下载 7 包 → 拟合 →
        # 上传参数」按钮）。启动这里只做**只读检查**（发现新包只提示，不下载不拟合）。
        # 2026-12-22 用户口径：exe 不自动刷新/不自动检查；状态栏「云端同步」按钮手动触发。

    # ── 云端自动闭环 ──────────────────────────────────────────────────────
    def _cloud_sync_startup_check(self):
        """启动只检查（不下载、不拟合）：有新包也只提示，等用户手动点按钮再跑。

        ⚠ 2026-12-12：原实现在这里会因 `AQ_CLOUD_AUTO=1` 或
        `cloud_config.auto_on_launch=true` 直接执行完整闭环 —— 与用户「手动点击才执行」
        的口径冲突，且拟合的内存峰值会把 GUI 拖垮。现已**移除自动执行分支**：
        无论环境变量/配置怎么写，启动都只做只读检查。
        """
        self._start_cloud_sync(dry=True)

    def _start_cloud_sync(self, dry=False):
        if self.cloud_thread is not None and self.cloud_thread.isRunning():
            return
        self.statusBar().showMessage(
            "云端同步：检查新数据…" if dry else "云端同步：下载新数据 → 拟合 → 上传…")
        self.sync_btn.setEnabled(False)
        self.cloud_thread = CloudSyncWorker(max_packages=7, dry_run=dry, parent=self)
        self.cloud_thread.progress_signal.connect(self._on_cloud_progress)
        self.cloud_thread.finished_signal.connect(self._on_cloud_finished)
        self.cloud_thread.error_signal.connect(self._on_cloud_error)
        self.cloud_thread.start()

    def _sync_now(self):
        self._start_cloud_sync()

    def _on_cloud_progress(self, msg: str):
        self.statusBar().showMessage("" + msg)

    def _hint_cloud_config(self):
        """未配置云密钥时的可操作提示（给出配置来源优先级）。"""
        import os as _os
        exe_dir = _os.path.dirname(_os.path.abspath(_os.sys.executable)) if getattr(_os.sys, "frozen", False) else "AutoQuant 根目录"
        QMessageBox.information(
            self, "云同步未配置",
            "腾讯云 COS 密钥未配置，已跳过上传。\n\n"
            "配置方式（任选其一）：\n"
            f"  1. 把 cloud_config.json 放到 exe 同级目录（{exe_dir}）\n"
            "     （源码运行时放 AutoQuant 根目录）\n"
            "  2. 或设置环境变量 COS_BUCKET / COS_SECRET_ID / COS_SECRET_KEY\n"
            "  3. 或复用 StockAnalysis 工程的 app_config.json（自动探测）\n\n"
            "若 cloud_config.json 用 secret_enc 密文，需同级的 ai_keys.properties 提供解密主密钥。")

    def _on_cloud_finished(self, summary: dict):
        self.sync_btn.setEnabled(True)
        msgs = summary.get("messages") or []
        # 2026-12-12：启动只做 dry 检查（不下载/不拟合）→ 明确告知用户有待处理的新包，
        # 否则状态栏只显示「无新数据」会让人以为云端已同步完。
        if summary.get("dry_run"):
            n = len(summary.get("new_packages") or [])
            if n:
                self.statusBar().showMessage(
                    "云端同步：发现 %d 个新数据包（启动只做检查，未下载）→ 点「☁ 云端同步」执行" % n)
                self.sync_btn.setToolTip(
                    "云端有 %d 个新数据包待处理：\n%s\n\n点「☁ 云端同步」开始下载→拟合→上传。"
                    % (n, "\n".join(summary.get("new_packages")[:10])))
            else:
                self.statusBar().showMessage("云端同步：检查完成，无新数据包")
            return
        if summary.get("skipped") == "not_configured":
            self.statusBar().showMessage(
                "云端同步：未配置密钥（在 exe 同级放 cloud_config.json，或设置 COS_* 环境变量）")
            self._hint_cloud_config()
            return
        if summary.get("skipped") == "disabled":
            self.statusBar().showMessage(
                "云端同步：cloud_sync.enabled=false，已跳过（可在 cloud_config.json 开启）")
            return
        if summary.get("uploaded"):
            self.statusBar().showMessage(
                "云端同步完成：新参数已回流手机端 ")
            QMessageBox.information(
                self, "云端同步完成",
                "已自动完成「下载新数据 → 拟合 → 上传新参数」闭环。\n\n"
                "手机端打开「参数同步」即可生效（无需重装 APK）。\n\n"
                + "\n".join(msgs[-5:]))
        elif summary.get("params_updated"):
            self.statusBar().showMessage("云端同步：新参数已生成待上传")
        elif summary.get("downloaded"):
            self.statusBar().showMessage(
                "云端同步：已下载 %d 个新数据包，拟合未产生新参数" % summary.get("downloaded", 0))
        else:
            self.statusBar().showMessage(
                "云端同步：无新数据，无需拟合")

    def _on_cloud_error(self, err: str):
        self.sync_btn.setEnabled(True)
        # 2026-10-26：启动 2s 后的自动云同步出错不再弹模态框（会挡住主界面），只落状态栏
        self.statusBar().showMessage("云端同步出错：" + err[:120])
        self.sync_btn.setToolTip("上次同步出错：\n" + str(err)[-800:])

    def closeEvent(self, event):
        # 用 getattr 兜底：_build_ui_phase2 是延迟构建的，若窗口在建完前关闭
        # （或 phase2 中途抛异常）self.cloud_thread 还不存在，直接访问会 AttributeError
        # 并中断后面的 daemon/消息消费清理。
        cloud_thread = getattr(self, "cloud_thread", None)
        if cloud_thread is not None and cloud_thread.isRunning():
            self.cloud_thread.cancel()
            if not self.cloud_thread.wait(3000):
                ret = QMessageBox.question(
                    self, "云端同步进行中",
                    "后台云端同步（拟合）尚未结束。\n"
                    "「是」强制退出（可能中断拟合），「否」等待完成后再退出。",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
                if ret == QMessageBox.Yes:
                    self.cloud_thread.terminate()
                    self.cloud_thread.wait(1000)
                else:
                    self.cloud_thread.wait(600000)
        daemon_tab = getattr(self, "daemon_tab", None)
        if daemon_tab is not None:
            daemon_tab.shutdown()
        _dc = getattr(self, "daemon_center_tab", None)      # 守护总控（只停刷新定时器）
        if _dc is not None:
            _dc.shutdown()
        msg_consumer = getattr(self, "msg_consumer_tab", None)
        if msg_consumer is not None:
            msg_consumer.shutdown()
        event.accept()

    def _build_selection_position_tab(self) -> QWidget:
        """选股建仓合并页（原「多周期选股」+「建仓计划」）：
        ① 多周期选股 → ② 复用①结果按资金规则生成整手订单（选股只跑一次）。
        2026-10-10 起页签/勾选只露 短/中/长 三档。
        上区=三周期选股结果（每周期一个子页签），下区=建仓订单。"""
        from ui.period_selector import PERIOD_NAMES
        widget = QWidget()
        layout = QVBoxLayout(widget)

        # 行1：数据源 + 参与②建仓的周期勾选 + Top（①选股始终跑全部三周期）
        row1 = QHBoxLayout()
        row1.addWidget(QLabel("数据源:"))
        self.sel_source_combo = QComboBox()
        self.sel_source_combo.addItems(["csv", "akshare"])
        row1.addWidget(self.sel_source_combo)
        self.pos_period_checks = {}
        defaults = {"short": ("短线", True),
                    "mid": ("中线", True), "long": ("长线", False)}
        for key, (label, checked) in defaults.items():
            cb = QCheckBox(label)
            cb.setChecked(checked)
            cb.setToolTip("勾选后参与②建仓（①选股始终跑全部周期）")
            self.pos_period_checks[key] = cb
            row1.addWidget(cb)
        row1.addWidget(QLabel("Top:"))
        self.sel_top_spin = QSpinBox()
        self.sel_top_spin.setRange(1, 50)
        self.sel_top_spin.setValue(10)
        row1.addWidget(self.sel_top_spin)
        row1.addStretch()
        layout.addLayout(row1)

        # 行2：总资金 + 配置 + 操作按钮
        row2 = QHBoxLayout()
        row2.addWidget(QLabel("总资金:"))
        self.pos_capital_spin = QDoubleSpinBox()
        self.pos_capital_spin.setRange(10_000, 1_000_000_000)
        self.pos_capital_spin.setSingleStep(100_000)
        self.pos_capital_spin.setDecimals(0)
        self.pos_capital_spin.setValue(1_000_000)
        row2.addWidget(self.pos_capital_spin)
        row2.addWidget(QLabel("配置:"))
        self.pos_alloc_combo = QComboBox()
        self.pos_alloc_combo.addItems(["短中线倾斜 (推荐)", "等权"])
        row2.addWidget(self.pos_alloc_combo)
        self.sel_run_btn = QPushButton("① 📶 多周期选股")
        self.sel_run_btn.setToolTip("一次跑完短/中/长三周期选股，结果填满上方周期页")
        self.sel_run_btn.clicked.connect(self.run_selection)
        row2.addWidget(self.sel_run_btn)
        self.pos_run_btn = QPushButton("② 🛒 生成建仓计划")
        self.pos_run_btn.setToolTip(
            "基于①选股结果按勾选周期+资金规则分配（单只≤20% 现金≥10% 整手）；"
            "若尚未①选股则自动回退选股")
        self.pos_run_btn.clicked.connect(self.run_position_plan)
        row2.addWidget(self.pos_run_btn)
        self.pos_export_btn = QPushButton("💾 导出CSV")
        self.pos_export_btn.clicked.connect(self.export_position_csv)
        self.pos_export_btn.setEnabled(False)
        row2.addWidget(self.pos_export_btn)
        self.pos_commit_btn = QPushButton("写入持仓(holdings.csv)")
        self.pos_commit_btn.clicked.connect(self.commit_position_holdings)
        self.pos_commit_btn.setEnabled(False)
        row2.addWidget(self.pos_commit_btn)
        row2.addStretch()
        layout.addLayout(row2)

        hint = QLabel("① 先跑四周期选股（每个周期一个子页签查看）；"
                      "② 再按勾选周期与资金规则生成整手订单（可导出CSV / 写入 holdings.csv 供「合并持仓」使用）。")
        hint.setStyleSheet("color:#888;")
        layout.addWidget(hint)

        status = QLabel("待运行 | ②建仓: 每周期只买强度第一 | 单只≤20% | 现金≥10% | 整手")
        self.sel_status_label = status  # 兼容 run_selection / on_selection_* 引用
        self.pos_status_label = status  # 兼容 run_position_plan / on_position_* 引用
        layout.addWidget(status)

        # 上下分割：上=选股结果（周期子页签），下=建仓订单
        self.sp_splitter = QSplitter(Qt.Vertical)
        # 2026-10-10 起不设独立页签
        self.sel_periods = ["short", "mid", "long"]
        self.sel_tabs = QTabWidget()
        self.sel_tables = {}
        for p in self.sel_periods:
            table = QTableWidget()
            table.setColumnCount(8)
            table.setHorizontalHeaderLabels(
                ["代码", "名称", "周期", "强度", "20日动量", "通过项", "通过检查", "备注"])
            table.horizontalHeader().setStretchLastSection(True)
            self.sel_tables[p] = table
            self.sel_tabs.addTab(table, PERIOD_NAMES.get(p, p))
        self.sp_splitter.addWidget(self.sel_tabs)

        bottom = QWidget()
        blay = QVBoxLayout(bottom)
        blay.setContentsMargins(0, 0, 0, 0)
        blay.addWidget(QLabel("建仓订单（①选股结果 → 资金分配 → 整手订单）"))
        self.pos_table = QTableWidget()
        self.pos_table.setColumnCount(13)
        self.pos_table.setHorizontalHeaderLabels(
            ["周期", "代码", "名称", "强度", "共振", "参考价", "限价",
             "金额", "股数", "止损价", "止盈价", "持有天", "备注"])
        self.pos_table.horizontalHeader().setStretchLastSection(True)
        blay.addWidget(self.pos_table)
        self.sp_splitter.addWidget(bottom)
        self.sp_splitter.setSizes([300, 260])
        layout.addWidget(self.sp_splitter, 1)

        # ── 选股推送(并入本页)：综合报告 = 四周期选股 + 板块轮动 + 资金流 + 实仓止损建议
        #    → 微信推送(pushplus/serverchan) + 上传 COS。开关=守护调度,关=仅手动。
        from ui.gui.daemon_tab import DaemonTab
        self.daemon_tab = DaemonTab()
        self.daemon_tab.start_btn.hide()
        self.daemon_tab.stop_btn.hide()
        self.daemon_tab.once_btn.hide()
        push_box = QGroupBox(
            "选股推送（综合报告：四大周期选股+板块轮动+资金流+实仓止损 → 微信 + COS）")
        push_layout = QVBoxLayout(push_box)
        push_layout.setContentsMargins(8, 4, 8, 4)
        push_row = QHBoxLayout()
        self.push_auto_chk = QCheckBox("⏰ 定时自动推送")
        self.push_auto_chk.setToolTip(
            "开启：交易时段自动跑——开盘先下载K线+回溯+拟合(约6~13分钟)，之后每15分钟一轮\n"
            "「四大周期选股 → 板块轮动/资金流/实仓止损建议综合报告 → 微信推送+COS上传」，\n"
            "非交易时段自动挂起、下一开盘续跑。\n\n"
            "关闭：不自动执行；仅点击上方「① 多周期选股 / ② 生成建仓计划」手动执行")
        self.push_auto_chk.toggled.connect(self._on_push_auto_toggled)
        push_row.addWidget(self.push_auto_chk)
        self.push_once_btn = QPushButton("📤 立即推送一轮")
        self.push_once_btn.setToolTip(
            "立即执行一轮「四大周期选股→综合报告→微信+COS」推送（交易时段内使用）")
        self.push_once_btn.clicked.connect(self.push_once_clicked)
        push_row.addWidget(self.push_once_btn)
        push_row.addStretch()
        push_layout.addLayout(push_row)
        # 2026-10-27 清理脏点：DaemonTab 的「启动/停止/单轮」三个按钮已被 ⏰/📤 接管（上面 hide 掉），
        # 但整块面板（空按钮行 + 状态行 + 大日志框）仍占版面。改为**默认折叠**的「守护状态/日志」，
        # 需要看日志时点开，默认不占空间。
        self.daemon_toggle_btn = QPushButton("守护状态 / 日志 ▾")
        self.daemon_toggle_btn.setCheckable(True)
        self.daemon_toggle_btn.toggled.connect(self._toggle_daemon_panel)
        push_layout.addWidget(self.daemon_toggle_btn)
        self.daemon_tab.setVisible(False)
        push_layout.addWidget(self.daemon_tab)
        layout.addWidget(push_box)

        self._pos_plan = None
        self._pos_sectors = {}
        self._sel_reports = None
        return widget

    # ── 选股推送开关 / 手动单轮推送 ─────────────────────────────
    def _toggle_daemon_panel(self, on: bool):
        """展开/收起守护状态与日志面板（默认收起，避免空按钮行占版面）。"""
        self.daemon_tab.setVisible(bool(on))
        self.daemon_toggle_btn.setText("守护状态 / 日志 ▴" if on else "守护状态 / 日志 ▾")

    def _on_push_auto_toggled(self, on: bool):
        """⏰ 定时自动推送开关：开→启动守护线程；关→停止（当前轮完成后退出）。"""
        if on:
            self.daemon_tab.start_daemon()
        else:
            self.daemon_tab.stop_daemon()

    def push_once_clicked(self):
        """📤 立即推送一轮：等效于旧「单轮推送」（选股→综合报告→微信+COS）。"""
        self.daemon_tab.run_once()

    def _build_holding_tab(self) -> QWidget:
        """构建持仓评估子页（2026-10-26 起挂在「合并持仓 → 评估」下，不再独立成 Tab）。"""
        widget = QWidget()
        layout = QVBoxLayout(widget)

        controls = QHBoxLayout()
        controls.addWidget(QLabel("持仓来源:"))
        self.holdings_file_edit = QLineEdit("")
        self.holdings_file_edit.setPlaceholderText("默认：当前持仓账户（data/holdings.json）；也可选择导出的 CSV 文件")
        self.holdings_file_edit.setMinimumWidth(320)
        controls.addWidget(self.holdings_file_edit)
        self.holding_browse_btn = QPushButton("📂 选择文件")
        self.holding_browse_btn.clicked.connect(self.browse_holdings_file)
        controls.addWidget(self.holding_browse_btn)
        controls.addWidget(QLabel("周期:"))
        self.hold_period_combo = QComboBox()
        self.hold_period_combo.addItems(["short", "mid", "long"])
        self.hold_period_combo.setCurrentText("short")
        controls.addWidget(self.hold_period_combo)
        self.hold_run_btn = QPushButton("评估持仓")
        self.hold_run_btn.clicked.connect(self.run_holding_eval)
        controls.addWidget(self.hold_run_btn)
        self.hold_manual_btn = QPushButton("➕ 手动录入")
        self.hold_manual_btn.clicked.connect(self.open_manual_holdings)
        controls.addWidget(self.hold_manual_btn)
        controls.addStretch()
        layout.addLayout(controls)

        self.hold_status_label = QLabel("待运行")
        layout.addWidget(self.hold_status_label)

        self.hold_table = QTableWidget()
        self.hold_table.setColumnCount(8)
        self.hold_table.setHorizontalHeaderLabels(
            ["代码", "名称", "现价", "盈亏%", "健康度", "技/险/资", "建议", "卖出信号"])
        self.hold_table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.hold_table)

        self.hold_warnings_text = QTextEdit()
        self.hold_warnings_text.setReadOnly(True)
        self.hold_warnings_text.setMaximumHeight(120)
        layout.addWidget(self.hold_warnings_text)
        return widget

    def run_selection(self):
        """启动多周期选股：一次跑完全部周期。"""
        source = self.sel_source_combo.currentText()
        top = self.sel_top_spin.value()
        data_dir = resource_path('data')
        self.sel_run_btn.setEnabled(False)
        self.sel_status_label.setText("选股中（全部周期）…")
        self.selection_thread = SelectionWorker(self.sel_periods, source, data_dir, top)
        self.selection_thread.finished_signal.connect(self.on_selection_done)
        self.selection_thread.error_signal.connect(self.on_selection_error)
        self.selection_thread.start()

    def on_selection_done(self, reports):
        from ui.period_selector import PERIOD_NAMES
        self.sel_run_btn.setEnabled(True)
        headers = []
        for p in self.sel_periods:
            report = reports.get(p)
            if report is None:
                continue
            m, prof = report.market, report.profile
            h = (f"{PERIOD_NAMES.get(p, p)}: 大盘 {m.direction}强度{m.strength:.0f} "
                 f"上限{prof.max_stock_count}只 止损{prof.stop_loss:.0%} 止盈{prof.take_profit:.0%}")
            if report.blocked:
                h += f" [拦截] {report.reason}"
            headers.append(h)
            table = self.sel_tables[p]
            table.setRowCount(len(report.results))
            for row, r in enumerate(report.results):
                code = ("★" if r.is_top1 else "") + r.symbol
                p20 = f"{r.pre20:+.1%}" if r.pre20 == r.pre20 else "—"
                table.setItem(row, 0, QTableWidgetItem(code))
                table.setItem(row, 1, QTableWidgetItem(r.name))
                # 2026-12-12：补「周期」列（原来只有 Tab 标题带周期，导出/截图后看不出每只票属于哪个周期）
                table.setItem(row, 2, QTableWidgetItem(PERIOD_NAMES.get(p, p)))
                table.setItem(row, 3, QTableWidgetItem(f"{r.strength:.0f}"))
                table.setItem(row, 4, QTableWidgetItem(p20))
                table.setItem(row, 5, QTableWidgetItem(f"{r.pass_count}/{r.total_checks}"))
                table.setItem(row, 6, QTableWidgetItem(",".join(r.passed_checks)))
                table.setItem(row, 7, QTableWidgetItem(
                    "[试探仓] " + r.advice if r.is_probe else r.advice))
        self.sel_status_label.setText(" | ".join(headers) if headers else "无结果")
        self._sel_reports = reports
        if reports:
            self.pos_status_label.setText(
                "① 选股完成，结果已保存供②复用 → 可点击「② 生成建仓计划」按勾选周期分配资金")

    def on_selection_error(self, msg):
        self.sel_run_btn.setEnabled(True)
        self.sel_status_label.setText(f"选股失败: {msg}")

    def browse_holdings_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择持仓CSV", "", "CSV 文件 (*.csv)")
        if path:
            self.holdings_file_edit.setText(path)

    def open_manual_holdings(self):
        """打开手动录入持仓对话框，保存后写回 holdings.csv。"""
        try:
            from ui.hot_sector_config import get_all_leaders
            leaders = get_all_leaders()
            names = {code: info.get('name', '') for code, info in leaders.items()}
        except Exception:  # noqa: BLE001
            names = {}
        dlg = ManualHoldingsDialog(self, names=names)
        if dlg.exec_():
            self.holdings_file_edit.setText("")
            self.hold_status_label.setText("持仓已更新，点击「评估持仓」开始评估")

    def run_holding_eval(self):
        """启动持仓评估：默认评估当前持仓账户（data/holdings.json），选了文件才用文件。"""
        holdings_file = self.holdings_file_edit.text().strip()
        period = self.hold_period_combo.currentText()
        data_dir = resource_path('data')
        if not holdings_file:
            try:
                import csv as _csv
                import tempfile as _tf
                from trade import trade_params as _tp
                hs = _tp.load_holdings() or []
                if not hs:
                    self.hold_status_label.setText("当前没有持仓（data/holdings.json 为空）")
                    return
                holdings_file = os.path.join(_tf.gettempdir(), "aq_eval_holdings.csv")
                with open(holdings_file, "w", encoding="utf-8-sig", newline="") as fh:
                    w = _csv.writer(fh)
                    w.writerow(["symbol", "name", "quantity", "avg_cost", "buy_date", "sector"])
                    for h in hs:
                        c = str(h.get("code") or "")
                        if not c:
                            continue
                        if len(c) == 6 and c.isdigit():
                            c = ("sh" if c[0] in "69" else "sz") + c
                        w.writerow([c, h.get("name") or "", int(float(h.get("qty") or 0)),
                                    float(h.get("avg") or 0), h.get("buy_date") or "",
                                    h.get("sector") or ""])
            except Exception as e:  # noqa: BLE001
                self.hold_status_label.setText("读取当前持仓失败: %s" % e)
                return
        if not os.path.exists(holdings_file):
            self.hold_status_label.setText("持仓文件不存在，请重新选择 CSV")
            return
        self.hold_run_btn.setEnabled(False)
        self.hold_status_label.setText("评估中…")
        self.holding_thread = HoldingWorker(holdings_file, period, data_dir)
        self.holding_thread.finished_signal.connect(self.on_holding_done)
        self.holding_thread.error_signal.connect(self.on_holding_error)
        self.holding_thread.start()

    def on_holding_done(self, evaluations, warnings):
        self.hold_run_btn.setEnabled(True)
        total_value = sum(e.market_value for e in evaluations)
        total_cost = sum(e.avg_cost * e.quantity for e in evaluations)
        pnl = (total_value / total_cost - 1.0) * 100.0 if total_cost > 0 else 0.0
        self.hold_status_label.setText(
            f"持仓{len(evaluations)}只 | 市值 {total_value:,.0f} | 盈亏 {pnl:+.1f}%")
        self.hold_table.setRowCount(len(evaluations))
        for row, e in enumerate(evaluations):
            sig = e.sell_signal
            sig_text = f"{sig.rule}({sig.action} {sig.ratio:.0%})" \
                if (sig and sig.action != "HOLD") else "—"
            self.hold_table.setItem(row, 0, QTableWidgetItem(e.symbol))
            self.hold_table.setItem(row, 1, QTableWidgetItem(e.name))
            self.hold_table.setItem(row, 2, QTableWidgetItem(f"{e.current_price:.2f}"))
            self.hold_table.setItem(row, 3, QTableWidgetItem(f"{e.profit_pct:+.1f}"))
            self.hold_table.setItem(row, 4, QTableWidgetItem(f"{e.health_score:.0f}"))
            self.hold_table.setItem(row, 5, QTableWidgetItem(
                f"{e.tech_score:.0f}/{e.risk_score:.0f}/{e.fund_score:.0f}"))
            self.hold_table.setItem(row, 6, QTableWidgetItem(e.advice))
            self.hold_table.setItem(row, 7, QTableWidgetItem(sig_text))
        lines = []
        for e in evaluations:
            for w in e.warnings:
                lines.append(f"{e.symbol}: {w}")
        lines.extend(f"组合: {w}" for w in warnings)
        self.hold_warnings_text.setPlainText("\n".join(lines) or "无警告")

    def on_holding_error(self, msg):
        self.hold_run_btn.setEnabled(True)
        self.hold_status_label.setText(f"评估失败: {msg}")

    def _build_bt_wf_tab(self) -> QWidget:
        """回测与拟合合并页（合并原「四周期回测」+「回溯拟合」顶层 tab）：
        子页1「参数评估」= 原四周期回测（backtest_selection，固定参数逐日回放，支持昨日验证）；
        子页2「滚动拟合」= 原回溯拟合（walk_forward，样本外滚动调参，可上传参数到云端）。"""
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        inner = QTabWidget()
        inner.addTab(self._build_bt4_tab(), "参数评估（固定参数回测）")
        inner.addTab(self._build_walkforward_tab(), "🔁 滚动拟合（样本外调参）")
        layout.addWidget(inner)
        return container

    def _build_bt4_tab(self) -> QWidget:
        """构建参数评估子页（原「四周期回测」页，固定参数回测+昨日验证）。"""
        widget = QWidget()
        layout = QVBoxLayout(widget)

        controls = QHBoxLayout()
        controls.addWidget(QLabel("起始日:"))
        self.bt4_start_date = QDateEdit()
        self.bt4_start_date.setCalendarPopup(True)
        self.bt4_start_date.setDisplayFormat("yyyy-MM-dd")
        self.bt4_start_date.setDate(QDate.currentDate().addMonths(-6))
        self.bt4_start_date.setMinimumDate(QDate(2024, 1, 1))
        self.bt4_start_date.setMaximumDate(QDate.currentDate())
        controls.addWidget(self.bt4_start_date)
        controls.addWidget(QLabel("结束日:"))
        self.bt4_end_date = QDateEdit()
        self.bt4_end_date.setCalendarPopup(True)
        self.bt4_end_date.setDisplayFormat("yyyy-MM-dd")
        self.bt4_end_date.setDate(QDate.currentDate())
        self.bt4_end_date.setMinimumDate(QDate(2024, 1, 1))
        self.bt4_end_date.setMaximumDate(QDate.currentDate())
        controls.addWidget(self.bt4_end_date)
        self.bt4_guard_chk = QCheckBox("大盘离场保护")
        self.bt4_guard_chk.setChecked(True)
        controls.addWidget(self.bt4_guard_chk)
        self.bt4_macro_chk = QCheckBox("宏观加减分")
        self.bt4_macro_chk.setChecked(True)
        controls.addWidget(self.bt4_macro_chk)
        self.bt4_yesterday_btn = QPushButton("📅 昨日选股")
        self.bt4_yesterday_btn.setToolTip("将窗口设为昨天一天，验证『昨天应该选到什么』")
        self.bt4_yesterday_btn.clicked.connect(self.set_bt4_yesterday)
        controls.addWidget(self.bt4_yesterday_btn)
        controls.addWidget(QLabel("股票池:"))
        self.bt4_pool_combo = QComboBox()
        from ui.pool_source import POOL_LABELS
        for k, v in POOL_LABELS.items():
            self.bt4_pool_combo.addItem(v, k)        # userData = source key
        self.bt4_pool_combo.setToolTip("股票池来源（2026-09-16 新增）\n"
                                       "• 旧池：ETF 重仓+机构池，~291 只主板龙头\n"
                                       "• 新池：cybc_pool.json 双创核心，~433 只\n"
                                       "• 并集：去重合并")
        controls.addWidget(self.bt4_pool_combo)
        self.bt4_run_btn = QPushButton("▶ 开始回测")
        self.bt4_run_btn.clicked.connect(self.run_bt4)
        controls.addWidget(self.bt4_run_btn)
        controls.addStretch()
        layout.addLayout(controls)

        self.bt4_status_label = QLabel("待运行 | 数据来自 akshare 缓存，首次运行需拉取约 100 只股票")
        layout.addWidget(self.bt4_status_label)

        layout.addWidget(QLabel("分周期汇总"))
        self.bt4_summary_table = QTableWidget()
        self.bt4_summary_table.setColumnCount(8)
        self.bt4_summary_table.setHorizontalHeaderLabels(
            ["周期", "信号日", "空选", "成交", "胜率%", "平均%", "累计%", "超额%"])
        self.bt4_summary_table.horizontalHeader().setStretchLastSection(True)
        self.bt4_summary_table.setMaximumHeight(180)
        layout.addWidget(self.bt4_summary_table)

        layout.addWidget(QLabel("逐笔明细"))
        self.bt4_trades_table = QTableWidget()
        self.bt4_trades_table.setColumnCount(11)
        self.bt4_trades_table.setHorizontalHeaderLabels(
            ["买入", "卖出", "代码", "名称", "周期", "通道", "持有天数",
             "离场原因", "收益%", "指数%", "超额%"])
        self.bt4_trades_table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.bt4_trades_table)
        return widget

    def set_bt4_yesterday(self):
        """快捷按钮：窗口=昨天一天，验证昨日选股。"""
        y = QDate.currentDate().addDays(-1)
        self.bt4_start_date.setDate(y)
        self.bt4_end_date.setDate(y)
        self.bt4_status_label.setText(f"已设为昨日 {y.toString('yyyy-MM-dd')}，点击『▶ 开始回测』")

    def run_bt4(self):
        """启动四周期回测。"""
        start = self.bt4_start_date.date().toString("yyyy-MM-dd")
        end = self.bt4_end_date.date().toString("yyyy-MM-dd")
        if pd.Timestamp(end) < pd.Timestamp(start):
            self.bt4_status_label.setText("结束日不能早于起始日")
            return
        self.bt4_run_btn.setEnabled(False)
        self.bt4_status_label.setText("回测中…")
        self.bt4_summary_table.setRowCount(0)
        self.bt4_trades_table.setRowCount(0)
        self.bt4_thread = BacktestSelectionWorker(
            start, self.bt4_guard_chk.isChecked(), self.bt4_macro_chk.isChecked(),
            end=end, pool_source=self.bt4_pool_combo.currentData() or "leaders")
        self.bt4_thread.progress_signal.connect(self.on_bt4_progress)
        self.bt4_thread.finished_signal.connect(self.on_bt4_done)
        self.bt4_thread.error_signal.connect(self.on_bt4_error)
        self.bt4_thread.start()

    def on_bt4_progress(self, text):
        self.bt4_status_label.setText(text)

    def on_bt4_done(self, result):
        from ui.period_selector import PERIOD_NAMES
        self.bt4_run_btn.setEnabled(True)
        header = (f"窗口 {result['start']} ~ {result['end']} | "
                  f"离场:{'开' if result['use_guard'] else '关'} "
                  f"宏观:{'开' if result['use_macro'] else '关'}")
        if result["use_guard"]:
            header += (f" | Guard 强平{result['guard_exits']}笔 "
                       f"拦截{result['guard_blocked']}次 "
                       f"宏观命中{result['macro_hits']}日")
        total = result.get("total")
        if total:
            header += (f" | 总计{total['n']}笔 胜率{total['win_rate']}% "
                       f"超额{total['excess']:+.2f}%")
        self.bt4_status_label.setText(header)

        # 汇总表（四周期 + 总计行）
        periods_order = ["short", "mid", "long"]
        rows = []
        for p in periods_order:
            pdata = result["periods"].get(p)
            if not pdata:
                continue
            s = pdata["summary"]
            rows.append([
                PERIOD_NAMES.get(p, p), str(pdata["n_signals"]), str(pdata["empty"]),
                str(len(pdata["trades"])),
                f"{s['win_rate']}" if s else "—",
                f"{s['avg_ret']}" if s else "—",
                f"{s['total_ret']}" if s else "—",
                f"{s['excess']}" if s else "—",
            ])
        if total:
            rows.append(["总计", "", "", str(total["n"]), str(total["win_rate"]),
                         str(total["avg_ret"]), str(total["total_ret"]),
                         str(total["excess"])])
        self.bt4_summary_table.setRowCount(len(rows))
        for row, vals in enumerate(rows):
            for col, v in enumerate(vals):
                item = QTableWidgetItem(v)
                if row == len(rows) - 1:
                    f = item.font()
                    f.setBold(True)
                    item.setFont(f)
                self.bt4_summary_table.setItem(row, col, item)

        # 逐笔明细
        trades = result["all_trades"]
        self.bt4_trades_table.setRowCount(len(trades))
        for row, t in enumerate(trades):
            excess = round(t["ret_pct"] - t["bench_pct"], 2)
            vals = [str(t["entry"]), str(t["exit"]), t["symbol"], t["name"],
                    PERIOD_NAMES.get(t["period"], t["period"]), t["channel"],
                    str(t["days"]), t["reason"], f"{t['ret_pct']:+.2f}",
                    f"{t['bench_pct']:+.2f}", f"{excess:+.2f}"]
            for col, v in enumerate(vals):
                item = QTableWidgetItem(v)
                if col == 8:  # 收益染色
                    item.setForeground(QColor("#f44747") if t["ret_pct"] >= 0
                                       else QColor("#4ec9b0"))
                self.bt4_trades_table.setItem(row, col, item)

    def on_bt4_error(self, msg):
        self.bt4_run_btn.setEnabled(True)
        self.bt4_status_label.setText(f"回测失败: {msg}")

    # ──────────────────────────── 回溯拟合页 ────────────────────────────
    def _build_walkforward_tab(self) -> QWidget:
        """构建回溯拟合页（滚动 walk-forward + 拟合前后对比 + 三维图）。"""
        widget = QWidget()
        layout = QVBoxLayout(widget)

        # 控制行：粒度 + 起点 + 拟合回看 + 开关
        controls = QHBoxLayout()
        controls.addWidget(QLabel("窗口粒度:"))
        self.wf_step_combo = QComboBox()
        self.wf_step_combo.addItem("月度 (逐月滚动)", "month")
        self.wf_step_combo.addItem("周度 (逐周滚动)", "week")
        controls.addWidget(self.wf_step_combo)
        controls.addWidget(QLabel("起点:"))
        self.wf_start_date = QDateEdit()
        self.wf_start_date.setCalendarPopup(True)
        self.wf_start_date.setDisplayFormat("yyyy-MM-dd")
        self.wf_start_date.setDate(QDate(2023, 8, 15))  # 对齐 codebuddy 全量起始窗口
        self.wf_start_date.setMinimumDate(QDate(2023, 8, 1))
        self.wf_start_date.setMaximumDate(QDate.currentDate())
        controls.addWidget(self.wf_start_date)
        controls.addWidget(QLabel("拟合数据:全部历史"))
        self.wf_fit_spin = QSpinBox()
        self.wf_fit_spin.setRange(0, 0)
        self.wf_fit_spin.setValue(0)
        self.wf_fit_spin.setVisible(False)
        controls.addWidget(self.wf_fit_spin)
        self.wf_guard_chk = QCheckBox("大盘离场保护(已并入引擎)")
        self.wf_guard_chk.setChecked(True)
        self.wf_guard_chk.setEnabled(False)
        self.wf_guard_chk.setToolTip("桥接 smalltools 引擎：大盘状态内置于选股/拟合流程")
        controls.addWidget(self.wf_guard_chk)
        self.wf_macro_chk = QCheckBox("宏观加减分(已并入引擎)")
        self.wf_macro_chk.setChecked(True)
        self.wf_macro_chk.setEnabled(False)
        self.wf_macro_chk.setToolTip("桥接 smalltools 引擎：指数/宏观状态内置于信号统计")
        controls.addWidget(self.wf_macro_chk)
        self.wf_run_btn = QPushButton("▶ 开始回溯拟合")
        self.wf_run_btn.clicked.connect(self.run_walkforward)
        controls.addWidget(self.wf_run_btn)
        self.wf_upload_btn = QPushButton("↗ 上传拟合参数到云端")
        self.wf_upload_btn.setToolTip("把最近窗口拟合出的 HOLD_DAYS 转成 App 参数并上传 COS，手机端下次「参数同步」生效")
        self.wf_upload_btn.clicked.connect(self.upload_wf_params_clicked)
        self.wf_upload_btn.setEnabled(False)
        controls.addWidget(self.wf_upload_btn)
        self.wf_uploadfile_btn = QPushButton("↗ 上传参数文件到云端")
        self.wf_uploadfile_btn.setToolTip(
            "等价于 CLI: python cloudsync/cloud_upload_params.py\n"
            "直接把拟合产物 data/params/backtest_params.json 上传到 COS params_key\n"
            "（PC 端 auto_fit_backtest.py / 回溯拟合脚本跑完后可用，无需先跑本页窗口拟合）")
        self.wf_uploadfile_btn.clicked.connect(self.upload_params_file_clicked)
        controls.addWidget(self.wf_uploadfile_btn)
        controls.addStretch()
        layout.addLayout(controls)

        self.wf_status_label = QLabel("待运行 | 引擎=smalltools 滚动拟合（与 codebuddy 结果一致）：上窗口拟合卖出参数 → 本窗口样本外验证，并与默认参数对比")
        self.wf_status_label.setWordWrap(True)
        layout.addWidget(self.wf_status_label)

        # 过程日志
        layout.addWidget(QLabel("过程日志（回溯+拟合过程）"))
        self.wf_log = QTextEdit()
        self.wf_log.setReadOnly(True)
        self.wf_log.setMaximumHeight(130)
        self.wf_log.setStyleSheet("background-color:#2d2d2d; color:#9cdcfe;"
                                  "font-family:Consolas, monospace; font-size:15px;")
        layout.addWidget(self.wf_log)

        # 对比表：每窗口 拟合前 vs 拟合后
        layout.addWidget(QLabel("逐窗口对比：拟合前（默认参数）vs 拟合后（拟合参数）"))
        self.wf_compare_table = QTableWidget()
        self.wf_compare_table.setColumnCount(10)
        self.wf_compare_table.setHorizontalHeaderLabels(
            ["窗口", "拟合hold", "拟合前成交", "拟合前胜率%", "拟合前累计%",
             "拟合后成交", "拟合后胜率%", "拟合后累计%", "拟合后超额%", "改善(累计%)"])
        self.wf_compare_table.horizontalHeader().setStretchLastSection(True)
        self.wf_compare_table.setMaximumHeight(200)
        layout.addWidget(self.wf_compare_table)

        # 三维数据图（收益+拟合+时间）与周/月对比图
        charts_row = QHBoxLayout()
        self.wf_3d_canvas = _LazyCanvas(self, width=6.5, height=4.2, dpi=100)
        charts_row.addWidget(self.wf_3d_canvas, 6)
        self.wf_compare_canvas = _LazyCanvas(self, width=5.5, height=4.2, dpi=100)
        charts_row.addWidget(self.wf_compare_canvas, 5)
        layout.addLayout(charts_row)

        # 周/月对比控制（可把当前结果复制到“对比库”，再跑另一粒度后对比）
        cmp_row = QHBoxLayout()
        cmp_row.addWidget(QLabel("周/月对比:"))
        self.wf_cmp_save_btn = QPushButton("保存当前结果为对比基准")
        self.wf_cmp_save_btn.clicked.connect(self.wf_save_comparison)
        cmp_row.addWidget(self.wf_cmp_save_btn)
        self.wf_cmp_label = QLabel("尚未保存基准")
        cmp_row.addWidget(self.wf_cmp_label)
        cmp_row.addStretch()
        layout.addLayout(cmp_row)
        self.wf_baseline = None
        return widget

    def run_walkforward(self):
        """启动滚动回溯+拟合。"""
        step = self.wf_step_combo.currentData()
        start = self.wf_start_date.date().toString("yyyy-MM-dd")
        fit_windows = self.wf_fit_spin.value()
        self.wf_run_btn.setEnabled(False)
        self.wf_status_label.setText("回溯拟合中…（加载 smalltools 缓存并逐窗口拟合）")
        self.wf_log.clear()
        self.wf_compare_table.setRowCount(0)
        self.wf_thread = WalkForwardWorker(
            step, start, fit_windows=fit_windows,
            use_guard=self.wf_guard_chk.isChecked(),
            use_macro=self.wf_macro_chk.isChecked())
        self.wf_thread.progress_signal.connect(self.on_wf_progress)
        self.wf_thread.finished_signal.connect(self.on_wf_done)
        self.wf_thread.error_signal.connect(self.on_wf_error)
        self.wf_thread.start()

    def on_wf_progress(self, text):
        self.wf_status_label.setText(text)
        self.wf_log.append(text)
        sb = self.wf_log.verticalScrollBar()
        sb.setValue(sb.maximum())

    def on_wf_done(self, result):
        self.wf_run_btn.setEnabled(True)
        agg = result.get("aggregate", {})
        b, a = agg.get("before"), agg.get("after")
        meta = result.get("meta", {})
        label = ("完成 | %s 粒度 %d 窗口 | 拟合前: %s | 拟合后: %s"
                 % (meta.get("step", "?"), len(result.get("windows", [])),
                    self._wf_fmt(agg.get("before")), self._wf_fmt(agg.get("after"))))
        self.wf_status_label.setText(label)
        self._wf_fill_compare_table(result)
        self._wf_plot_3d(result)
        self._wf_plot_cumulative(result)
        self.wf_last_result = result
        self.wf_upload_btn.setEnabled(True)

    def upload_wf_params_clicked(self):
        """把最近回溯拟合结果上传回流云端。"""
        if not self.wf_last_result:
            self.wf_log.append("[提示] 请先运行回溯拟合，再上传参数。")
            return
        self.wf_upload_btn.setEnabled(False)
        self.wf_upload_btn.setText("上传中…")
        self.wf_upload_thread = UploadWfWorker(self.wf_last_result)
        self.wf_upload_thread.progress_signal.connect(
            lambda m: self.wf_log.append("[云端] " + m))
        self.wf_upload_thread.finished_signal.connect(self.on_wf_upload_done)
        self.wf_upload_thread.error_signal.connect(self.on_wf_upload_error)
        self.wf_upload_thread.start()

    def on_wf_upload_done(self, summary):
        self.wf_upload_btn.setEnabled(True)
        self.wf_upload_btn.setText("↗ 上传拟合参数到云端")
        if summary.get("uploaded"):
            self.wf_status_label.setText("已上传拟合参数到云端，手机端「参数同步」即可生效")
            self.wf_log.append("[云端] 上传成功")
        else:
            self.wf_status_label.setText("上传已跳过：%s" % (summary.get("skipped") or "?"))

    def on_wf_upload_error(self, msg):
        self.wf_upload_btn.setEnabled(True)
        self.wf_upload_btn.setText("↗ 上传拟合参数到云端")
        self.wf_log.append("[云端] 失败: %s" % msg)
        self.wf_status_label.setText("上传拟合参数失败")

    def upload_params_file_clicked(self):
        """直接上传 data/params/backtest_params.json（等价 CLI cloud_upload_params.py）。"""
        try:
            root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            if root not in sys.path:
                sys.path.insert(0, root)
            from cloudsync import cos_utils  # noqa: E402
            cfg = cos_utils.load_cloud_config()
            # 注意：不能调 require_config()——它在未配置时 sys.exit(2) 会直接退出整个 GUI
            if not cos_utils.configured(cfg):
                self.wf_log.append("[云端] 未配置腾讯云密钥，已跳过上传。")
                self.wf_status_label.setText("上传参数文件失败：未配置腾讯云密钥")
                return
            path = os.path.join(cos_utils.data_dir(), "params", "backtest_params.json")
        except Exception as e:  # noqa: BLE001
            self.wf_log.append("[云端] 参数解析失败: %s" % e)
            self.wf_status_label.setText("上传参数文件失败：%s" % e)
            return
        if not os.path.exists(path):
            self.wf_log.append("[云端] 文件不存在: %s （请先运行回溯拟合生成参数）" % path)
            self.wf_status_label.setText("上传参数文件失败：data/params/backtest_params.json 不存在")
            return
        self.wf_uploadfile_btn.setEnabled(False)
        self.wf_uploadfile_btn.setText("上传中…")
        self.wf_uploadfile_thread = UploadParamsFileWorker(path, cfg)
        self.wf_uploadfile_thread.progress_signal.connect(
            lambda m: self.wf_log.append("[云端] " + m))
        self.wf_uploadfile_thread.finished_signal.connect(self.on_wf_uploadfile_done)
        self.wf_uploadfile_thread.error_signal.connect(self.on_wf_uploadfile_error)
        self.wf_uploadfile_thread.start()

    def on_wf_uploadfile_done(self, summary):
        self.wf_uploadfile_btn.setEnabled(True)
        self.wf_uploadfile_btn.setText("↗ 上传参数文件到云端")
        if summary.get("ok"):
            self.wf_status_label.setText("参数文件已上传到云端，手机端「参数同步」即可生效")
            self.wf_log.append("[云端] 上传成功")
        else:
            self.wf_status_label.setText("上传参数文件失败，见日志")

    def on_wf_uploadfile_error(self, msg):
        self.wf_uploadfile_btn.setEnabled(True)
        self.wf_uploadfile_btn.setText("↗ 上传参数文件到云端")
        self.wf_log.append("[云端] 失败: %s" % msg)
        self.wf_status_label.setText("上传参数文件失败：%s" % msg)

    def on_wf_error(self, msg):
        self.wf_run_btn.setEnabled(True)
        self.wf_status_label.setText(f"回溯拟合失败: {msg}")
        self.wf_log.append(f"[错误] {msg}")

    @staticmethod
    def _wf_fmt(s):
        if not s or not s.get("n"):
            return "0笔"
        return ("%d笔 胜率%.1f%% 均收%.2f%% 累计%.2f%% 超额%.2f%%"
                % (s["n"], s["win_rate"], s["avg_ret"], s["total_ret"], s["excess"]))

    def _wf_fill_compare_table(self, result):
        rows = result.get("windows", [])
        self.wf_compare_table.setRowCount(len(rows))
        for row, r in enumerate(rows):
            wl = " ~ ".join(r["window"])
            hold = ",".join("%s=%d" % (k[0].upper(), v)
                            for k, v in r["fitted_hold"].items())
            b, a = r["before"]["summary"], r["after"]["summary"]
            def _g(s, key):
                return s.get(key) if s else None
            b_n = _g(b, "n") or 0
            a_n = _g(a, "n") or 0
            b_wr = f"{b['win_rate']}" if b and b["n"] else "—"
            b_tr = f"{b['total_ret']}" if b and b["n"] else "—"
            a_wr = f"{a['win_rate']}" if a and a["n"] else "—"
            a_tr = f"{a['total_ret']}" if a and a["n"] else "—"
            a_ex = f"{a['excess']}" if a and a["n"] else "—"
            improve = "—"
            if b and a and b["n"] and a["n"]:
                improve = f"{a['total_ret'] - b['total_ret']:+.2f}"
            vals = [wl, hold, str(b_n), b_wr, b_tr, str(a_n), a_wr, a_tr, a_ex, improve]
            for col, v in enumerate(vals):
                item = QTableWidgetItem(str(v))
                if col == 9 and v not in ("—",):
                    try:
                        val = float(v)
                        item.setForeground(QColor("#4ec9b0") if val > 0
                                           else QColor("#f44747"))
                    except ValueError:
                        pass
                self.wf_compare_table.setItem(row, col, item)

    def _wf_plot_3d(self, result):
        """三维图：x=时间(窗口) y=拟合hold_days z=收益（拟合前/拟合后散点）。"""
        rows = result.get("windows", [])
        if not rows:
            return
        ax = self.wf_3d_canvas.fig.add_subplot(111, projection="3d")
        ax.clear()
        xs_b, ys_b, zs_b = [], [], []
        xs_a, ys_a, zs_a = [], [], []
        for i, r in enumerate(rows):
            ts = pd.Timestamp(r["window"][0])
            hold = r["fitted_hold"].get("short", 10)  # 用短线的 hold_days 代表拟合强度
            b, a = r["before"]["summary"], r["after"]["summary"]
            if b and b["n"]:
                xs_b.append(i); ys_b.append(hold); zs_b.append(b["total_ret"])
            if a and a["n"]:
                xs_a.append(i); ys_a.append(hold); zs_a.append(a["total_ret"])
        ax.scatter(xs_b, ys_b, zs_b, c="#569cd6", marker="o", s=40,
                   label="拟合前(默认参数)", alpha=0.85)
        ax.scatter(xs_a, ys_a, zs_a, c="#f14c4c", marker="^", s=50,
                   label="拟合后(拟合参数)", alpha=0.9)
        ax.set_xlabel("时间(窗口序号)", color="#d4d4d4", fontsize=9)
        ax.set_ylabel("拟合hold_days(短线)", color="#d4d4d4", fontsize=9)
        ax.set_zlabel("窗口收益%", color="#d4d4d4", fontsize=9)
        ax.tick_params(colors="#d4d4d4", labelsize=8)
        ax.set_title("收益 × 拟合参数 × 时间", color="#d4d4d4", fontsize=11)
        ax.legend(loc="upper left", fontsize=8, facecolor="#2d2d2d",
                  edgecolor="#3c3c3c", labelcolor="#d4d4d4")
        self.wf_3d_canvas.draw()

    def _wf_plot_cumulative(self, result):
        """双线累计收益对比 + 周/月基准叠加。"""
        rows = result.get("windows", [])
        if not rows:
            return
        ax = self.wf_compare_canvas.axes
        ax.clear()
        labels = ["%s" % r["window"][0][5:] for r in rows]  # MM-DD
        cum_b, cum_a = [], []
        cb, ca = 0.0, 0.0
        for r in rows:
            b, a = r["before"]["summary"], r["after"]["summary"]
            cb += (b["total_ret"] if b and b["n"] else 0.0)
            ca += (a["total_ret"] if a and a["n"] else 0.0)
            cum_b.append(cb); cum_a.append(ca)
        ax.plot(labels, cum_b, color="#569cd6", marker="o", ms=4, lw=1.8,
                label="拟合前(默认)")
        ax.plot(labels, cum_a, color="#f14c4c", marker="^", ms=4, lw=1.8,
                label="拟合后(拟合)")
        # 叠加周/月对比基准（若已保存）
        if getattr(self, "wf_baseline", None):
            bl = self.wf_baseline
            bcum, bcum_a = [], []
            c1, c2 = 0.0, 0.0
            for r in bl["windows"]:
                b, a = r["before"]["summary"], r["after"]["summary"]
                c1 += (b["total_ret"] if b and b["n"] else 0.0)
                c2 += (a["total_ret"] if a and a["n"] else 0.0)
                bcum.append(c1); bcum_a.append(c2)
            bstep = bl["meta"]["step"]
            ax.plot(bcum, color="#7abf6d", ls="--", lw=1.2,
                    label="基准拟合前(%s)" % bstep)
            ax.plot(bcum_a, color="#e8a33d", ls="--", lw=1.2,
                    label="基准拟合后(%s)" % bstep)
        ax.set_title("累计收益：拟合前 vs 拟合后", color="#d4d4d4")
        ax.set_xlabel("窗口", color="#d4d4d4")
        ax.set_ylabel("累计收益%", color="#d4d4d4")
        ax.tick_params(colors="#d4d4d4", labelsize=8)
        ax.tick_params(axis="x", labelrotation=45)
        ax.grid(True, alpha=0.25)
        ax.legend(fontsize=8, facecolor="#2d2d2d", edgecolor="#3c3c3c",
                  labelcolor="#d4d4d4")
        self.wf_compare_canvas.draw()

    def wf_save_comparison(self):
        """把当前结果保存为周/月对比基准。"""
        if not hasattr(self, "wf_last_result"):
            self.wf_status_label.setText("尚无结果可保存")
            return
        self.wf_baseline = self.wf_last_result
        step = self.wf_baseline["meta"]["step"]
        self.wf_cmp_label.setText("基准已保存: %s 粒度" % step)
        # 重绘累计图叠加基准
        self._wf_plot_cumulative(self.wf_last_result)

    def on_strategy_changed(self, strategy_name: str):
        """策略改变时更新参数"""
        self.current_strategy = self.strategy_engine.create_strategy(strategy_name)
        params = self.current_strategy.get_params()
        
        if 'short_window' in params:
            self.param_short.setValue(params['short_window'])
        if 'long_window' in params:
            self.param_long.setValue(params['long_window'])
    
    def load_csv_data(self):
        """加载CSV数据文件"""
        file_path, _ = QFileDialog.getOpenFileName(self, "选择CSV文件", "", "CSV Files (*.csv)")
        if file_path:
            self.statusBar().showMessage(f"已加载: {file_path}")
    
    def fetch_mainboard_stocks(self):
        """获取主板股票列表"""
        from ui.dragon_filter import DragonStockFilter
        
        # 获取数据目录中的所有股票（基于包位置动态推导）
        data_dir = resource_path('data')
        from ui.data import DataFeed   # 2026-11-05 惰性导入
        feed = DataFeed(source='csv', data_dir=data_dir)
        all_symbols = feed.get_symbols()
        
        # 根据主板过滤选项筛选
        main_board_only = self.main_board_checkbox.isChecked()
        
        if main_board_only:
            mainboard_symbols = [s for s in all_symbols if DragonStockFilter.is_main_board(s)]
            self.stock_count_label.setText(f"主板股票: {len(mainboard_symbols)} 只")
            self.statusBar().showMessage(f"已获取 {len(mainboard_symbols)} 只主板股票")
            
            # 显示股票列表
            if mainboard_symbols:
                stock_list_msg = "主板股票列表:\n" + "\n".join(mainboard_symbols[:20])
                if len(mainboard_symbols) > 20:
                    stock_list_msg += f"\n... 共 {len(mainboard_symbols)} 只"
                QMessageBox.information(self, "主板股票", stock_list_msg)
        else:
            self.stock_count_label.setText(f"全部股票: {len(all_symbols)} 只")
            self.statusBar().showMessage(f"已获取 {len(all_symbols)} 只全部股票")
    
    def run_backtest(self):
        """运行回测"""
        self.run_backtest_btn.setDisabled(True)
        self.progress_bar.setVisible(True)
        self.progress_bar.setValue(0)
        
        # 获取设置
        strategy_name = self.strategy_combo.currentText()
        params = {
            'short_window': self.param_short.value(),
            'long_window': self.param_long.value(),
        }
        
        symbol = self.symbol_input.text()
        start_date = self.start_date.date().toString('yyyy-MM-dd')
        end_date = self.end_date.date().toString('yyyy-MM-dd')
        capital = self.capital_input.value()
        
        self.statusBar().showMessage(f"正在获取 {symbol} 数据...")
        
        # 获取数据
        try:
            from ui.data import DataFeed   # 2026-11-05 惰性导入
            feed = DataFeed(source=self.data_source_combo.currentText())
            data = feed.get_price(symbol, start_date, end_date)
            
            if data.empty:
                QMessageBox.warning(self, "警告", "无法获取数据，请检查股票代码或日期范围")
                self.run_backtest_btn.setDisabled(False)
                self.progress_bar.setVisible(False)
                return
            
            # 创建策略
            strategy = self.strategy_engine.create_strategy(strategy_name, params)
            
            self.statusBar().showMessage(f"正在运行 {strategy_name} 回测...")
            self.progress_bar.setValue(50)
            
            # 启动回测线程
            self.backtest_thread = BacktestThread(data, strategy, capital)
            self.backtest_thread.finished_signal.connect(self.on_backtest_finished)
            self.backtest_thread.start()
            
        except Exception as e:
            QMessageBox.critical(self, "错误", f"回测失败: {str(e)}")
            self.run_backtest_btn.setDisabled(False)
            self.progress_bar.setVisible(False)
    
    def on_backtest_finished(self, results: pd.DataFrame, summary: dict):
        """回测完成处理"""
        self.backtest_results = results
        
        # 更新绩效表格
        self.metrics_table.setRowCount(len(summary))
        for i, (key, value) in enumerate(summary.items()):
            self.metrics_table.setItem(i, 0, QTableWidgetItem(key))
            if isinstance(value, float):
                if 'return' in key or 'rate' in key or 'drawdown' in key:
                    self.metrics_table.setItem(i, 1, QTableWidgetItem(f"{value:.2%}"))
                else:
                    self.metrics_table.setItem(i, 1, QTableWidgetItem(f"{value:.2f}"))
            else:
                self.metrics_table.setItem(i, 1, QTableWidgetItem(str(value)))
        
        # 绘制图表
        self.equity_canvas.plot_equity(results)
        self.drawdown_canvas.plot_drawdown(results)

        self.progress_bar.setValue(100)
        self.run_backtest_btn.setDisabled(False)
        self.progress_bar.setVisible(False)
        self.statusBar().showMessage(f"回测完成 | 总收益: {summary.get('total_return', 0):.2%}")
        self._show_bt_result_dialog(summary)

    def _show_bt_result_dialog(self, summary: dict = None):
        """老策略引擎回测结果弹窗（原「回测结果」Tab，2026-10-26 取消独立页）。"""
        try:
            from PyQt5.QtWidgets import QDialog
            if self._bt_result_dialog is None:
                dlg = QDialog(self)
                dlg.setWindowTitle("回测结果（老策略引擎）")
                dlg.resize(900, 700)
                lay = QVBoxLayout(dlg)
                lay.addWidget(self._bt_result_host)
                self._bt_result_dialog = dlg
            dlg = self._bt_result_dialog
            if summary:
                dlg.setWindowTitle(
                    f"回测结果 · 总收益 {summary.get('total_return', 0):.2%}")
            dlg.show()
            dlg.raise_()
            dlg.activateWindow()
        except Exception as e:  # noqa: BLE001
            print(f"[gui] 回测结果弹窗失败: {e}")
 
    def compare_strategies(self):
        """对比多个策略"""
        QMessageBox.information(self, "策略对比", "请在AI助手对话框中输入：\n'对比所有策略' 来运行策略对比")
    
    def export_results(self):
        """导出回测结果"""
        if self.backtest_results is None:
            QMessageBox.warning(self, "警告", "没有可导出的结果")
            return
        
        file_path, _ = QFileDialog.getSaveFileName(self, "保存结果", "", "CSV Files (*.csv)")
        if file_path:
            self.backtest_results.to_csv(file_path, index=False)
            self.statusBar().showMessage(f"已导出: {file_path}")
    
    def add_strategy_from_ai(self):
        """从AI添加策略"""
        QMessageBox.information(self, "添加策略", "请在AI助手对话框中描述您想要的策略，AI会为您生成代码")

    # ---------------- 建仓计划（并入「选股建仓」页 ②：复用①选股结果） ----------------
    def run_position_plan(self):
        """② 生成建仓计划：优先复用「①多周期选股」结果（按勾选周期过滤），
        未选股过时回退由 PositionWorker 内部重新选股（与原「选股建仓」行为一致）。"""
        periods = [p for p, cb in self.pos_period_checks.items() if cb.isChecked()]
        if not periods:
            QMessageBox.warning(self, "建仓计划", "请至少勾选一个周期")
            return
        capital = self.pos_capital_spin.value()
        alloc_mode = "tilt" if self.pos_alloc_combo.currentIndex() == 0 else "equal"
        reports = None
        if self._sel_reports:
            reports = {p: r for p, r in self._sel_reports.items() if p in periods}
            if not reports:
                QMessageBox.warning(
                    self, "建仓计划",
                    "最近一次①多周期选股未覆盖当前勾选周期\n请先重新点击「① 多周期选股」")
                return
        source = self.sel_source_combo.currentText()
        data_dir = resource_path('data')
        self.pos_run_btn.setEnabled(False)
        self.pos_status_label.setText(
            "生成建仓计划中…（复用①选股结果）" if reports
            else "未发现①选股结果，自动重新选股（每周期前5）后建仓…")
        self.position_thread = PositionWorker(periods, source, data_dir,
                                              capital, alloc_mode, reports=reports)
        self.position_thread.finished_signal.connect(self.on_position_done)
        self.position_thread.error_signal.connect(self.on_position_error)
        self.position_thread.start()

    def on_position_error(self, msg):
        self.pos_run_btn.setEnabled(True)
        self.pos_status_label.setText(f"建仓选股失败: {msg}")

    def on_position_done(self, plan, sectors):
        self.pos_run_btn.setEnabled(True)
        self._pos_plan = plan
        self._pos_sectors = sectors or {}
        rows, summary, notes = plan["rows"], plan["summary"], plan["notes"]
        direction = {"BULLISH": "多头", "BEARISH": "空头",
                     "SIDEWAYS": "震荡"}.get(summary["direction"], summary["direction"])
        header = (f"大盘:{direction} 仓位水阀:{summary['valve']:.0%} | "
                  f"建仓{summary['count']}只 投入{summary['invested']:,.0f}元 "
                  f"现金{summary['cash']:,.0f}元 仓位{summary['position']:.0%}")
        if notes:
            header += " | " + "; ".join(notes[:3])
        self.pos_status_label.setText(header)
        self.pos_table.setRowCount(len(rows))
        for row, x in enumerate(rows):
            vals = [x["period_name"], x["symbol"], x["name"], f"{x['strength']:.0f}",
                    x["resonance"], f"{x['price']:.2f}", f"{x['order_limit']:.2f}",
                    f"{x['amount']:,.0f}", str(x["qty"]),
                    f"{x['stop_price']:.2f}({x['stop_pct']})",
                    f"{x['tp_price']:.2f}({x['tp_pct']})", str(x["hold_days"]),
                    x["note"]]
            for col, v in enumerate(vals):
                self.pos_table.setItem(row, col, QTableWidgetItem(v))
        has_rows = bool(rows)
        self.pos_export_btn.setEnabled(has_rows)
        self.pos_commit_btn.setEnabled(has_rows)
        # 完成时把分割条移向订单区，便于直接查看订单
        if has_rows:
            total = self.sp_splitter.height() or 600
            self.sp_splitter.setSizes([max(140, int(total * 0.35)),
                                       max(140, int(total * 0.65))])

    def export_position_csv(self):
        if not self._pos_plan or not self._pos_plan["rows"]:
            return
        file_path, _ = QFileDialog.getSaveFileName(
            self, "导出建仓计划", "position_plan.csv", "CSV Files (*.csv)")
        if not file_path:
            return
        cols = ["period_name", "symbol", "name", "strength", "price",
                "order_limit", "amount", "qty", "stop_price", "tp_price",
                "hold_days", "note"]
        with open(file_path, "w", encoding="utf-8-sig") as f:
            f.write("周期,代码,名称,强度,参考价,限价,金额,股数,止损价,止盈价,持有天,备注\n")
            for x in self._pos_plan["rows"]:
                f.write(",".join(str(x[c]) for c in cols) + "\n")
        self.statusBar().showMessage(f"建仓计划已导出: {file_path}")

    def commit_position_holdings(self):
        """建仓确认: 写入 holdings.csv（供持仓评估页使用），已持有代码跳过。"""
        if not self._pos_plan or not self._pos_plan["rows"]:
            return
        from datetime import date
        path = app_path("holdings.csv")
        existing = set()
        if os.path.exists(path):
            with open(path, encoding="utf-8-sig") as f:
                for line in f.readlines()[1:]:
                    if line.strip():
                        existing.add(line.split(",")[0].strip())
        new_rows = [x for x in self._pos_plan["rows"] if x["symbol"] not in existing]
        skipped = len(self._pos_plan["rows"]) - len(new_rows)
        if not new_rows:
            QMessageBox.information(self, "写入持仓", "计划内个股均已在持仓中，无新增")
            return
        from ui.position_planner import plan_to_holdings_rows
        lines = plan_to_holdings_rows(new_rows, str(date.today()), self._pos_sectors)
        write_header = not os.path.exists(path)
        with open(path, "a", encoding="utf-8-sig") as f:
            if write_header:
                f.write("symbol,name,quantity,avg_cost,buy_date,sector\n")
            f.write("\n".join(lines) + "\n")
        QMessageBox.information(
            self, "写入持仓",
            f"已写入 {len(new_rows)} 笔到 holdings.csv"
            + (f"（{skipped} 笔已持有跳过）" if skipped else "")
            + "\n可在「合并持仓 → 评估」页跟踪卖出信号")
        self.pos_commit_btn.setEnabled(False)


def _ensure_defender_exclusion():
    """冻结态 exe 启动时的 Defender 排除（2026-11-20 终版：零子进程、零黑窗、零 UAC）。

    历史：旧实现每次启动都起 powershell -Command（弹黑窗），检测到非管理员还会
    Verb=runas 提权（弹第二个黑窗 + UAC），是「打开 exe 弹一堆黑窗口」的真凶。
    中间版改用 -WindowStyle Hidden 的 .ps1，仍会创建一个 conhost 黑窗。
    终版：默认完全不启动任何子进程。启动卡顿已由 kline_store pickle 缓存 +
    惰性 import 优化到 4~8s，无需 Defender 排除。
    若个别机器仍觉得慢，需排除时由用户手动（管理员）运行：
      smalltools/tasks/enable_defender_exclusion.ps1
    只有显式设 AQ_DEFENDER_EXCLUSION=auto 才恢复自动处理（极少用，会起隐藏 ps1）。
    """
    if not getattr(sys, "frozen", False):
        return
    if os.environ.get("AQ_DEFENDER_EXCLUSION", "off") != "auto":
        return  # 默认零子进程
    exe_dir = os.path.dirname(sys.executable)
    if not exe_dir:
        return
    import subprocess  # 局部导入，避免影响模块级依赖
    ps1 = (
        "$ep = '" + exe_dir.replace("'", "''") + "'.TrimEnd('\\');"

        "try { Add-MpPreference -ExclusionPath $ep -ErrorAction SilentlyContinue; "
        "Add-MpPreference -ExclusionProcess 'AutoQuant-GUI.exe' -ErrorAction SilentlyContinue } catch {}"
    )
    tmp = os.path.join(os.environ.get("TEMP", "."), "_aq_defender_exclusion.ps1")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(ps1)
        subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
             "-ExecutionPolicy", "Bypass", "-File", tmp],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
    except Exception:  # noqa: BLE001
        pass


def _boot_mark(msg):
    """冻结 exe 启动打点：直接追加文件，不依赖 sys.stdout 与 Qt 是否可用。"""
    try:
        import time as _t
        base = os.path.dirname(os.path.abspath(
            sys.executable if getattr(sys, 'frozen', False) else __file__))
        d = os.path.join(base, 'output')
        try:
            os.makedirs(d)
        except OSError:
            pass
        with open(os.path.join(d, 'gui_stderr.log'), 'a', encoding='utf-8') as f:
            f.write('[app %s] %s\n' % (_t.strftime('%H:%M:%S'), msg))
    except Exception:  # noqa: BLE001
        pass


def _ensure_qt_plugin_path():
    """冻结 exe：显式指定 PyQt5 平台插件目录。

    Qt 找不到 qwindows.dll 时会直接 abort（Qt5Core 0xc0000409，无 Python 栈）。
    """
    if not getattr(sys, 'frozen', False):
        return ''
    base = os.path.dirname(os.path.abspath(sys.executable))
    pp = os.path.join(base, '_internal', 'PyQt5', 'Qt5', 'plugins')
    if os.path.isdir(pp):
        # 只钉平台插件目录。**不**设 QT_PLUGIN_PATH：那会让 Qt 顺带扫描
        # styles/imageformats 等全部插件，打包版实测首帧渲染即 0xc0000409。
        os.environ.setdefault('QT_QPA_PLATFORM_PLUGIN_PATH',
                              os.path.join(pp, 'platforms'))
        return pp
    return ''


def main():
    _boot_mark('main() enter; plugin_path=%s' % (_ensure_qt_plugin_path() or '(none)'))
    app = QApplication(sys.argv)
    _boot_mark('QApplication ok, platform=%s' % app.platformName())
    app.setStyle('Fusion')
    # 2026-12-28：全局复制（QLabel 鼠标可选、表格 Ctrl+C），一处覆盖所有页面
    try:
        from ui.gui.copy_support import install_global_copy
        install_global_copy(app)
    except Exception:  # noqa: BLE001
        pass
    _boot_mark('setStyle ok')
    _ensure_defender_exclusion()
    _boot_mark('defender-exclusion ok')
    
    # 设置深色主题（对齐 APK QuantUiKit.DARK：navy#0E1116 / 橙#E65100 选中）
    palette = QPalette()
    palette.setColor(QPalette.Window, QColor(14, 17, 22))      # #0E1116
    palette.setColor(QPalette.WindowText, QColor(224, 224, 224))  # #E0E0E0
    palette.setColor(QPalette.Base, QColor(20, 26, 36))       # #141A24 card
    palette.setColor(QPalette.AlternateBase, QColor(23, 30, 40))  # #171E28 cell
    palette.setColor(QPalette.ToolTipBase, QColor(224, 224, 224))
    palette.setColor(QPalette.ToolTipText, QColor(224, 224, 224))
    palette.setColor(QPalette.Text, QColor(224, 224, 224))
    palette.setColor(QPalette.Button, QColor(27, 36, 48))     # #1B2430
    palette.setColor(QPalette.ButtonText, QColor(224, 224, 224))
    palette.setColor(QPalette.BrightText, QColor(255, 255, 255))
    palette.setColor(QPalette.Highlight, QColor(230, 81, 0))  # #E65100 橙
    palette.setColor(QPalette.HighlightedText, QColor(255, 255, 255))
    app.setPalette(palette)

    # 统一 QSS 样式（T6：工作台对齐 APK 配色，深色主题）
    try:
        _qss_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "styles.qss")
        if os.path.exists(_qss_path):
            with open(_qss_path, encoding="utf-8") as _f:
                app.setStyleSheet(_f.read())
    except Exception:  # noqa: BLE001
        pass

    window = MainWindow()
    _boot_mark('MainWindow ok')
    window.show()
    _boot_mark('show ok')

    # 关闭 PyInstaller 启动画面(仅 --splash 打包的 exe 存在该模块)
    # 前置检查环境变量，避免无 splash 的 exe import 时打印 KeyError 噪音
    if "_PYI_SPLASH_IPC" in os.environ:
        try:
            import pyi_splash  # noqa: PLC0415
            pyi_splash.close()
        except Exception:
            pass

    # 启动局域网数据服务(供 APK 客户端直连: 候选/轮动/实时推送)
    # 2026-11-07：延迟到事件循环启动后再起，避免阻塞首屏绘制与 splash 关闭。
    # 2026-12-22 用户口径：exe 端不要自动刷新/预热页面（启动后卡在「加载中：四周期刷新…」的
    # 根因就是这里 2.5s 后在 GUI 线程同步构造 12 个页面）→ 移除自动预热，全部改为点开再构建。
    QTimer.singleShot(800, lambda: _start_data_service(window))
    QTimer.singleShot(3000, lambda: _boot_mark('alive 3s'))
    QTimer.singleShot(10000, lambda: _boot_mark('alive 10s'))

    sys.exit(app.exec_())


def _start_data_service(window):
    """后台启动局域网数据服务（不阻塞首屏）。"""
    _boot_mark('data_service: enter')
    try:
        from ui.data_service import DataService  # noqa: PLC0415
        _boot_mark('data_service: imported')
        ds = DataService(host='0.0.0.0', port=8888)
        ds.start()
        _boot_mark('data_service: started')
        try:
            import socket  # noqa: PLC0415
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(('8.8.8.8', 80))
            lan_ip = s.getsockname()[0]
            s.close()
        except Exception:
            lan_ip = '127.0.0.1'
        window.setWindowTitle(window.windowTitle() + f'  |  APK直连: http://{lan_ip}:8888')
        window.statusBar().showMessage(f'实时服务已启动: http://{lan_ip}:8888  (APK 候选/轮动/推送)')
    except Exception as e:
        _boot_mark('data_service: FAILED %s: %s' % (type(e).__name__, e))
        print('[DataService] 启动失败:', e)


if __name__ == '__main__':
    main()