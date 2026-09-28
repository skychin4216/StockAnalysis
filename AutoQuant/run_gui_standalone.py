"""AutoQuant GUI 独立启动脚本 - 不依赖 vnpy"""
import sys
import os

# 添加项目路径
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

print("=" * 60)
print("AutoQuant GUI v1.0")
print("=" * 60)

# 测试 PyQt5 是否安装
try:
    from PyQt5 import QtWidgets, QtCore, QtGui
    print("✓ PyQt5 已安装")
except ImportError as e:
    print("✗ PyQt5 未安装")
    print(f"  错误: {e}")
    print("请先安装 PyQt5: pip install PyQt5")
    print("=" * 60)
    input("\n按Enter键退出...")
    sys.exit(1)

# 尝试导入 autoquant.gui.app
try:
    # 直接导入 gui.app，不经过 autoquant.__init__
    import importlib.util
    spec = importlib.util.spec_from_file_location("autoquant.gui.app", 
        os.path.join(os.path.dirname(__file__), "autoquant", "gui", "app.py"))
    app_module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(app_module)
    print("✓ GUI模块导入成功")
except Exception as e:
    print(f"✗ GUI模块导入失败: {e}")
    import traceback
    traceback.print_exc()
    print("=" * 60)
    input("\n按Enter键退出...")
    sys.exit(1)

print("=" * 60)
print("启动 GUI...")
print("=" * 60)

try:
    app_module.main()
except Exception as e:
    print(f"GUI启动失败: {e}")
    import traceback
    traceback.print_exc()
    input("\n按Enter键退出...")