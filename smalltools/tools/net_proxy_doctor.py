# -*- coding: utf-8 -*-
"""网络体检 / 系统代理修复工具（2026-12-21，exe 命令表「网络」分组）。

背景：本机若开着 XSUS 等代理/VPN（TUN + 系统代理 127.0.0.1:12450），
切到 CMCC-1013 等 Wi-Fi 后节点不可达就会被代理劫持成「已连接但上不了网」；
部分 push 流程也可能临时打开系统代理。这里提供一个固定入口：
  python smalltools/tools/net_proxy_doctor.py          # 只读体检（= --check）
  python smalltools/tools/net_proxy_doctor.py --fix    # 关系统代理 + 清 WinHTTP 代理 + flushdns

修复只做安全动作：ProxyEnable=0、删 AutoConfigURL、flushdns；不杀进程、不改网卡，
浏览器若仍不通请关闭 XSUS/VPN 的 TUN 或重启 Wi-Fi。
"""
from __future__ import print_function

import argparse
import ctypes
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.request

try:
    import winreg  # type: ignore
except Exception:  # noqa: BLE001
    winreg = None

PROXY_PROC_NAMES = (
    "xsus", "core", "clash", "clash-verge", "mihomo", "v2ray", "xray",
    "sing-box", "tun2socks", "nekoray", "flclash", "v2rayn",
)
PROXY_PORTS = ("12440", "12450", "63322", "7890", "7891", "1080", "10808", "10809")
TEST_URLS = ("https://www.baidu.com", "http://www.baidu.com")


def _run(argv, timeout=12):
    try:
        p = subprocess.run(argv, capture_output=True, timeout=timeout)
        out = (p.stdout or b"") + (p.stderr or b"")
        enc = "mbcs" if os.name == "nt" else "utf-8"
        try:
            return p.returncode, out.decode(enc, "ignore")
        except Exception:  # noqa: BLE001
            return p.returncode, out.decode("utf-8", "ignore")
    except Exception as e:  # noqa: BLE001
        return -1, str(e)


def _inet_settings():
    """读 HKCU WinINET 系统代理设置。"""
    out = {"ProxyEnable": None, "ProxyServer": "", "AutoConfigURL": ""}
    if winreg is None or os.name != "nt":
        return out
    try:
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                           r"Software\Microsoft\Windows\CurrentVersion\Internet Settings")
        for name in list(out):
            try:
                v, _t = winreg.QueryValueEx(k, name)
                out[name] = v
            except FileNotFoundError:
                pass
        winreg.CloseKey(k)
    except Exception as e:  # noqa: BLE001
        out["error"] = str(e)[:80]
    return out


def _env_proxies():
    keys = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
            "http_proxy", "https_proxy", "all_proxy", "no_proxy")
    return {k: os.environ.get(k) for k in keys if os.environ.get(k)}


def _proxy_processes():
    if os.name != "nt":
        return []
    rc, out = _run(["tasklist", "/FO", "CSV", "/NH"], timeout=10)
    hits = []
    for line in out.splitlines():
        low = line.lower()
        if any(n in low for n in PROXY_PROC_NAMES):
            parts = [x.strip('"') for x in line.split('","')]
            if len(parts) >= 2:
                hits.append("%s(pid=%s)" % (parts[0], parts[1]))
    return hits


def _listen_ports():
    if os.name != "nt":
        return []
    rc, out = _run(["netstat", "-ano", "-p", "tcp"], timeout=10)
    hits = []
    for line in out.splitlines():
        if "LISTENING" not in line.upper():
            continue
        for port in PROXY_PORTS:
            if re.search(r"[:.]%s\s" % port, line):
                hits.append(line.strip()[:110])
                break
    return hits


def _winhttp_proxy():
    if os.name != "nt":
        return ""
    rc, out = _run(["netsh", "winhttp", "show", "proxy"], timeout=10)
    return " | ".join(x.strip() for x in out.splitlines() if x.strip())


def _net_adapters():
    if os.name != "nt":
        return []
    rc, out = _run(["ipconfig"], timeout=10,)
    rows, cur = [], ""
    for line in out.splitlines():
        s = line.strip()
        if not s:
            continue
        if "适配器" in s or "adapter" in s.lower():
            cur = s
        elif any(k in s for k in ("IPv4", "默认网关", "Default Gateway")) and cur:
            rows.append("%s :: %s" % (cur[:20], s[:80]))
    return rows[:10]


def _direct_http(url, timeout=6):
    """强制直连（忽略系统代理和环境代理）测 HTTP/HTTPS 可达性。"""
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        t0 = time.time()
        req = urllib.request.Request(url, headers={"User-Agent": "net-proxy-doctor/1.0"})
        with opener.open(req, timeout=timeout) as r:
            code = getattr(r, "status", None) or r.getcode()
            return True, code, round((time.time() - t0) * 1000)
    except Exception as e:  # noqa: BLE001
        return False, str(e)[:100], -1


def _dns_probe(host="www.baidu.com"):
    try:
        t0 = time.time()
        info = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
        return True, sorted({x[4][0] for x in info})[:4], round((time.time() - t0) * 1000)
    except Exception as e:  # noqa: BLE001
        return False, str(e)[:80], -1


def check():
    print("=" * 60)
    print("网络体检  %s" % time.strftime("%Y-%m-%d %H:%M:%S"))
    print("=" * 60)
    proxy = _inet_settings()
    print("[1] 系统代理（WinINET）: ProxyEnable=%s  ProxyServer=%s  AutoConfigURL=%s"
          % (proxy.get("ProxyEnable"), proxy.get("ProxyServer") or "(空)",
             proxy.get("AutoConfigURL") or "(空)"))
    envs = _env_proxies()
    print("[2] 本进程环境代理: %s"
          % (", ".join("%s=%s" % (k, v) for k, v in envs.items()) if envs else "(无)"))
    wp = _winhttp_proxy()
    print("[3] WinHTTP 代理: %s" % (wp or "(无输出)"))
    procs = _proxy_processes()
    print("[4] 代理/VPN 进程: %s" % (", ".join(procs) if procs else "(未发现)"))
    ports = _listen_ports()
    print("[5] 本地代理端口监听: %s" % ("\n    " + "\n    ".join(ports) if ports else "(无)"))
    ports_eff = proxy.get("ProxyEnable") in (1, "1", True) or bool(envs) or bool(ports)
    if ports_eff:
        print("[6] 已配置代理: 系统代理=%s 环境变量=%s 本地端口=%s"
              % (bool(proxy.get("ProxyEnable") in (1, "1", True)), bool(envs), bool(ports)))
        adapters = _net_adapters()
        if adapters:
            print("    当前 IPv4/网关:\n      " + "\n      ".join(adapters))
        dns_ok, dns_vals, dns_ms = _dns_probe()
        print("    DNS %s%s" % ("OK " + str(dns_vals) if dns_ok else "FAIL " + str(dns_vals),
                                 " (%dms)" % dns_ms if dns_ms >= 0 else ""))
        all_ok = True
        for url in TEST_URLS:
            ok, code, ms = _direct_http(url)
            all_ok = all_ok and ok
            print("    直连 %-24s %s %s (%sms)" % (url, "OK" if ok else "FAIL", code, ms))
        print("  结论: " + ("直连正常；如浏览器不通，多半是 XSUS/代理的 TUN 或节点问题 → 关 XSUS 或切直连。"
                          if all_ok else
                          "直连失败；关闭 XSUS/系统代理后仍失败 → 检查 CMCC 认证页/网关/DNS。"))
    else:
        print("[6] 当前未发现系统代理/本地代理端口；跳过代理拦截检查。")
        dns_ok, dns_vals, dns_ms = _dns_probe()
        print("    DNS %s %s" % ("OK" if dns_ok else "FAIL", dns_vals))
        for url in TEST_URLS:
            ok, code, ms = _direct_http(url)
            print("    直连 %-24s %s %s (%sms)" % (url, "OK" if ok else "FAIL", code, ms))
    print("=" * 60)
    print("修复命令: python smalltools/tools/net_proxy_doctor.py --fix（关系统代理+清WinHTTP+flushdns）")
    return 0


def fix():
    print("正在修复系统代理 ...")
    if winreg is None or os.name != "nt":
        print("非 Windows 或无 winreg，跳过注册表修复。")
    else:
        path = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
        try:
            k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE)
        except PermissionError:
            k = None
        if k is not None:
            # 1) 关闭 ProxyEnable，2) 清 AutoConfigURL（若有）
            try:
                winreg.SetValueEx(k, "ProxyEnable", 0, winreg.REG_DWORD, 0)
                print("  [ok] ProxyEnable=0")
            except Exception as e:  # noqa: BLE001
                print("  [fail] ProxyEnable: %s" % e)
            try:
                winreg.DeleteValue(k, "AutoConfigURL")
                print("  [ok] 删除 AutoConfigURL")
            except FileNotFoundError:
                print("  [ok] 无 AutoConfigURL")
            except Exception as e:  # noqa: BLE001
                print("  [warn] AutoConfigURL: %s" % e)
            winreg.CloseKey(k)
        try:
            ctypes.windll.wininet.InternetSetOptionW(0, 39, None, 0)
            ctypes.windll.wininet.InternetSetOptionW(0, 37, None, 0)
        except Exception:  # noqa: BLE001
            pass
    if os.name == "nt":
        rc, out = _run(["netsh", "winhttp", "reset", "proxy"], timeout=10)
        print("  [netsh winhttp reset proxy] rc=%s %s" % (rc, (out or "").strip()[:120]))
        rc, out = _run(["ipconfig", "/flushdns"], timeout=10)
        print("  [ipconfig /flushdns] rc=%s" % rc)
    if _proxy_processes():
        print("  ⚠ 检测到代理/VPN 进程仍在运行: %s" % ", ".join(_proxy_processes()))
        print("    TUN 虚拟网卡仍会接管路由；若仍不通请关闭 XSUS/VPN 的 TUN 或退出客户端。")
    print("修复完成（系统代理已关、DNS已清）。本命令环境变量里的 HTTP_PROXY/HTTPS_PROXY")
    print("需在新终端生效；旧终端可执行 set HTTP_PROXY= & set HTTPS_PROXY= 。")
    print()
    check()
    return 0


def main():
    ap = argparse.ArgumentParser(description="网络体检 / 系统代理修复（exe 命令表用）")
    ap.add_argument("--check", action="store_true", help="只读体检（默认）")
    ap.add_argument("--fix", action="store_true", help="关闭系统代理 + 清 WinHTTP 代理 + flushdns")
    a = ap.parse_args()
    return fix() if a.fix else check()


if __name__ == "__main__":
    sys.exit(main())
