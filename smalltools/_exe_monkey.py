import ctypes, subprocess, time, random, sys, os, argparse

user32 = ctypes.windll.user32

def find_win(sub):
    res = [None]
    WCB = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_int, ctypes.c_int)
    def cb(hwnd, lparam):
        if user32.IsWindowVisible(hwnd):
            L = user32.GetWindowTextLengthW(hwnd)
            if L > 0:
                b = ctypes.create_unicode_buffer(L + 1)
                user32.GetWindowTextW(hwnd, b, L + 1)
                if sub.lower() in b.value.lower():
                    res[0] = hwnd
        return 1
    user32.EnumWindows(WCB(cb), 0)
    return res[0]

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--exe", default=r"E:\Android\StockAnalysis\AutoQuant\build\AutoQuant-GUI\AutoQuant-GUI.exe")
    ap.add_argument("--clicks", type=int, default=300)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--wait", type=int, default=90)
    a = ap.parse_args()
    cwd = os.path.dirname(a.exe)
    p = subprocess.Popen([a.exe], cwd=cwd)
    print("launched pid", p.pid, flush=True)
    hwnd = None
    for _ in range(a.wait):
        hwnd = find_win("AutoQuant")
        if hwnd: break
        if p.poll() is not None:
            print("EXE EXITED early rc", p.returncode, flush=True); return 3
        time.sleep(1)
    if not hwnd:
        print("NO WINDOW FOUND (need a display, or exe failed to start) rc", p.poll(), flush=True); return 4
    print("window hwnd", hwnd, flush=True)
    class RECT(ctypes.Structure):
        _fields_ = [("l",ctypes.c_long),("t",ctypes.c_long),("r",ctypes.c_long),("b",ctypes.c_long)]
    rect = RECT(); user32.GetWindowRect(hwnd, ctypes.byref(rect))
    W = rect.r - rect.l; H = rect.b - rect.t
    print("size", W, H, flush=True)
    random.seed(a.seed)
    clicks=0; errors=0; crashed=False; t0=time.time()
    for i in range(a.clicks):
        x = rect.l + random.randint(5, W-5); y = rect.t + random.randint(25, H-5)
        user32.SetCursorPos(x, y)
        user32.mouse_event(0x0002,0,0,0,0); user32.mouse_event(0x0004,0,0,0,0)
        clicks += 1
        if i % 12 == 0:
            vk = random.choice([0x09,0x0D,0x31,0x32,0x33,0x34])
            user32.keybd_event(vk,0,0,0); user32.keybd_event(vk,0,2,0)
        time.sleep(0.04)
        if find_win("Error") or find_win("Exception") or find_win("Qt Message"):
            errors += 1
        if p.poll() is not None:
            print("PROCESS EXITED at click", i, "rc", p.returncode, flush=True); crashed=True; break
    dt = time.time() - t0
    print("clicks", clicks, "error_dialogs", errors, "crashed", crashed, "dur_s", round(dt,1), "alive", p.poll() is None, flush=True)
    try: p.terminate()
    except Exception: pass
    return 0

if __name__ == "__main__":
    sys.exit(main())