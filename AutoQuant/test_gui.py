"""测试脚本 - 检查PyQt5导入"""
import sys
import os

print("=" * 60)
print("测试 PyQt5 导入")
print("=" * 60)

# 添加项目路径
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# 测试 PyQt5 导入
try:
    from PyQt5 import QtWidgets
    print("✓ PyQt5.QtWidgets 导入成功")
    
    from PyQt5 import QtCore
    print("✓ PyQt5.QtCore 导入成功")
    
    from PyQt5 import QtGui
    print("✓ PyQt5.QtGui 导入成功")
    
except ImportError as e:
    print(f"✗ PyQt5 导入失败: {e}")
    print("请安装 PyQt5: pip install PyQt5")
    sys.exit(1)

# 测试 autoquant.gui.app 导入
try:
    from autoquant.gui.app import main
    print("✓ autoquant.gui.app 导入成功")
except ImportError as e:
    print(f"✗ autoquant.gui.app 导入失败: {e}")

print("=" * 60)
print("所有模块导入成功!")
print("=" * 60)

# 启动 GUI
try:
    print("启动 GUI...")
    main()
except Exception as e:
    print(f"GUI启动失败: {e}")
    import traceback
    traceback.print_exc()

input("\n按Enter键退出...")