import re, io, subprocess
subprocess.run(['adb','shell','uiautomator','dump','/sdcard/ui.xml'],capture_output=True)
subprocess.run(['adb','pull','/sdcard/ui.xml','data/_ui.xml'],capture_output=True)
t=io.open('data/_ui.xml',encoding='utf-8').read()
# 找所有可点击的小控件（搜索按钮通常无text，用 content-desc 或类的 bounds）
for m in re.finditer(r'<node[^>]*content-desc="([^"]{1,20})"[^>]*bounds="(\[[0-9,]+\]\[[0-9,]+\])"',t):
    if m.group(1).strip():
        print('DESC:',m.group(1),m.group(2))
for m in re.finditer(r'text="(输入股票代码[^"]*)"[^>]*bounds="(\[[0-9,]+\]\[[0-9,]+\])"',t):
    print('ET:',m.group(1),m.group(2))
