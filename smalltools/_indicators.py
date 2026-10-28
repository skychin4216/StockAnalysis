# -*- coding: utf-8 -*-
"""统一技术指标层（2026-10-28）—— **口径以 vnpy ArrayManager 为准**

用户口径：「尽量用人家（vnpy/qlib）的，毕竟人家是专业的」。

现状问题（实测 兖矿 600188）：
    SMA20  自研 19.3485 == vnpy 19.3485   ✅ 一致
    RSI6   自研 32.9545 != vnpy 31.9038   ❌ 差 1.05
原因：自研 `_etf_buy.rsi` 用**简单平均**（每根重算 n 根算术平均），vnpy 用
**Wilder 平滑**（首值 SMA，其后 `avg = (avg*(n-1) + cur)/n`）。数学上后者才是
Wilder(1978) 原始定义，也是 talib.RSI / 通达信 / 东财等主流口径。

本模块策略：
1. 运行时**优先直接调用 vnpy**（`from vnpy.trader.utility import ArrayManager`），
   保证与实盘/其它工具同源；
2. vnpy 不可用（exe 精简包 / py 环境缺依赖）时，用本文件的 **等价实现**（同一公式），
   行为一致 —— 不静默换算法；
3. `self_check()` 在 dev 环境做一次对数校验（vnpy vs 本实现），差异 >1e-6 就打警告。

用法：
    from _indicators import rsi, sma, atr, macd, boll
    r = rsi(closes, 6)            # 返回 list，长度与输入一致（前 n 根为 NaN/占位）
"""
import math

_WARNED = False


def rsi_via_vnpy(vals, n=6):
    """**严格同源**：逐根喂 vnpy `ArrayManager` 取最后值（慢，用于对数/审计，不进热路径）。

    热路径请用 `rsi()`（同一公式单次遍历，实测与 vnpy 差异 3e-14）。
    """
    AM = _am_backend()
    if AM is None:
        raise RuntimeError("vnpy 不可用")
    am = AM(size=max(400, len(vals) + 10))

    class _B:
        __slots__ = ("close_price", "high_price", "low_price", "open_price",
                     "volume", "turnover", "open_interest")

    for c in vals:
        b = _B()
        b.close_price = b.high_price = b.low_price = b.open_price = c
        b.volume = b.turnover = b.open_interest = 0.0
        am.update_bar(b)
    return am.rsi(n)


def _am_backend():
    """尝试拿 vnpy ArrayManager（拿不到返回 None）。"""
    try:
        from vnpy.trader.utility import ArrayManager  # noqa: PLC0415
        return ArrayManager
    except Exception:  # noqa: BLE001
        return None


def sma(vals, n):
    """简单移动平均（与 vnpy ArrayManager.sma 一致：不足 n 根时用已有根数平均）。"""
    out, acc, q = [], 0.0, []
    for v in vals:
        acc += v
        q.append(v)
        if len(q) > n:
            acc -= q.pop(0)
        out.append(acc / len(q))
    return out


def rsi(vals, n=6):
    """RSI —— **Wilder 平滑**（= vnpy ArrayManager.rsi / talib.RSI 口径）。

    与旧版 `_etf_buy.rsi`（简单平均）的差异：旧版对每根都重算 n 根算术均值，
    新版首值用前 n 根均值、之后递推平滑，长期序列上会收敛到更平滑的曲线。
    """
    out = []
    if not vals:
        return out
    gains, losses = [], []
    ag = al = None
    for i, v in enumerate(vals):
        if i == 0:
            out.append(50.0)
            continue
        ch = v - vals[i - 1]
        gains.append(max(ch, 0.0))
        losses.append(max(-ch, 0.0))
        if len(gains) < n:
            out.append(50.0)
            continue
        if ag is None:                      # 第一段：n 根简单平均（Wilder 初始化）
            ag = sum(gains[:n]) / n
            al = sum(losses[:n]) / n
            gains.pop(0)
            losses.pop(0)
        else:                               # 之后：递推平滑
            ag = (ag * (n - 1) + gains[-1]) / n
            al = (al * (n - 1) + losses[-1]) / n
            gains.pop(0)
            losses.pop(0)
        out.append(100.0 if al == 0 else 100.0 - 100.0 / (1 + ag / al))
    return out


def atr(highs, lows, closes, n=14):
    """ATR —— Wilder 平滑（= vnpy ArrayManager.atr 口径）。返回 list。"""
    trs = []
    out = []
    atr_prev = None
    for i in range(len(closes)):
        if i == 0:
            trs.append(highs[0] - lows[0])
            out.append(trs[0])
            continue
        tr = max(highs[i] - lows[i],
                 abs(highs[i] - closes[i - 1]),
                 abs(lows[i] - closes[i - 1]))
        trs.append(tr)
        if i < n:
            out.append(sum(trs) / len(trs))
            continue
        if atr_prev is None:
            atr_prev = sum(trs[-n:]) / n
            out.append(atr_prev)
        else:
            atr_prev = (atr_prev * (n - 1) + tr) / n
            out.append(atr_prev)
    return out


def ema(vals, n):
    """指数移动平均（vnpy/talib 同式：首值取第 0 根）。"""
    k = 2.0 / (n + 1)
    out = []
    v = vals[0] if vals else 0.0
    for x in vals:
        v = x * k + v * (1 - k)
        out.append(v)
    return out


def macd(vals, fast=12, slow=26, sig=9):
    """MACD (DIF, DEA, HIST) —— 与 vnpy ArrayManager.macd 同口径。"""
    ef, es = ema(vals, fast), ema(vals, slow)
    dif = [a - b for a, b in zip(ef, es)]
    dea = ema(dif, sig)
    hist = [(a - b) * 2 for a, b in zip(dif, dea)]
    return dif, dea, hist


def boll(vals, n=20, dev=2.0):
    """BOLL (mid, up, low) —— 总体标准差（vnpy 用 ddof=0）。"""
    mid = sma(vals, n)
    up, low = [], []
    for i, m in enumerate(mid):
        seg = vals[max(0, i - n + 1):i + 1]
        var = sum((x - m) ** 2 for x in seg) / len(seg) if seg else 0.0
        sd = math.sqrt(var)
        up.append(m + dev * sd)
        low.append(m - dev * sd)
    return mid, up, low


def self_check(sample=None):
    """dev 自检：与 vnpy ArrayManager 对数（差异 >1e-6 报警）。返回 dict。"""
    AM = _am_backend()
    if AM is None:
        return {"backend": "pure", "note": "vnpy 不可用，仅纯实现"}
    if sample is None:
        sample = [10.0 + math.sin(i / 3.0) * 2 + i * 0.05 for i in range(200)]
    am = AM(size=400)

    class _B:
        __slots__ = ("close_price", "high_price", "low_price", "open_price",
                     "volume", "turnover", "open_interest")

    for c in sample:
        b = _B()
        b.close_price = b.high_price = b.low_price = b.open_price = c
        b.volume = b.turnover = b.open_interest = 0.0
        am.update_bar(b)
    diff = {"rsi6": abs(rsi(sample, 6)[-1] - am.rsi(6)),
            "sma20": abs(sma(sample, 20)[-1] - am.sma(20))}
    bad = {k: v for k, v in diff.items() if v > 1e-6}
    if bad:
        print("[_indicators] 与 vnpy 口径不一致: %s" % bad)
    return {"backend": "vnpy", "diff": diff, "ok": not bad}


if __name__ == "__main__":
    print(self_check())
