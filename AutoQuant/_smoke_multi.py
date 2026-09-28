# -*- coding: utf-8 -*-
"""临时冒烟：无头验证 EtfTab/AgentTab/规划解析（验证后删除）"""
import os
import sys

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PyQt5.QtWidgets import QApplication  # noqa: E402
app = QApplication([])

from autoquant.gui.etf_tab import EtfTab, _LIVE_JSON  # noqa: E402
print("json exists:", os.path.exists(_LIVE_JSON))
et = EtfTab()
print("EtfTab OK gate=", et.gate_label.text()[:40])

from autoquant.gui.agent_tab import AgentTab  # noqa: E402
at = AgentTab()
print("AgentTab OK multi_chk:", at.multi_chk.text())

from autoquant.multi_agent import _parse_steps  # noqa: E402
s = _parse_steps('{"title":"t","steps":[{"agent":"板块员","role":"你是板块专家","task":"查询轮动"}]}')
print("parse ok:", s[0]["agent"] if s else None)
print("ALL SMOKE OK")
