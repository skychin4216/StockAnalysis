import re, io, subprocess
subprocess.run(['adb','shell','uiautomator','dump','/sdcard/ui.xml'],capture_output=True)
subprocess.run(['adb','pull','/sdcard/ui.xml','data/_ui.xml'],capture_output=True)
t=io.open('data/_ui.xml',encoding='utf-8').read()
for m in re.finditer(r'text="([^"]*)"[^>]*bounds="(\[[0-9,]+\]\[[0-9,]+\])"',t):
    if '藏格矿业' in m.group(1):
        print(m.group(1)[:40],m.group(2))
