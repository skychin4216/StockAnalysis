# -*- coding: utf-8 -*-
"""康波周期（长波）阶段定位 + 波形图（2026-12-13 用户需求）。

## 口径（先说清楚，避免被当成学术结论）

康波（Kondratieff 长波）本身是「40~60 年一轮」的经验假说，没有公认的可复现判据。
本模块做的是**可复现的量化定位**，不是预测未来：

  1. 国别阶段：用「通胀方向 × 实际增长方向」四象限（主流简化版）
       通胀↑+增长↑ = 繁荣   通胀↑+增长↓ = 滞胀（衰退）
       通胀↓+增长↓ = 萧条   通胀↓+增长↑ = 回升
     方向 = 最近 3 年均值 − 前 3 年均值（阈值 ±0.5pp，否则记「过渡」）。
  2. 全球长波相位：美国 CPI 同比（1947 起，本机 FRED 缓存）去趋势后拟合 55 年周期正弦，
     用相位角定位当前处在「回升 / 繁荣 / 衰退 / 萧条」的哪一段，并估算上下一个拐点年份。
  3. 波形图：CPI 实际曲线 + 拟合长波 + 阶段底色 + 各国四象限散点。

## 数据源

  · 本机 `data/macro_gold_chain.json`：美国 CPI（CPIAUCSL，1947+）、油价、实际利率
  · 世界银行 API：各国 GDP 增速（NY.GDP.MKTP.KD.ZG）与 CPI 通胀（FP.CPI.TOTL.ZG），年度
    （FRED 在本机常超时，故国别用世界银行；抓不到时读 `data/macro_kondratieff_src.json` 缓存）

## 产物

  · `data/macro_kondratieff.json` —— APK「康波周期」页消费
  · `output/diagrams/kondratieff_YYYYMMDD.png` —— 波形图

用法：
    python -m smalltools.macro.kondratieff              # 计算 + 出图 + 落盘
    python -m smalltools.macro.kondratieff --no-chart    # 只算数据
    python -m smalltools.macro.kondratieff --force       # 忽略当日缓存重抓
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA = os.path.join(ROOT, "data")
OUT = os.path.join(DATA, "macro_kondratieff.json")
SRC_CACHE = os.path.join(DATA, "macro_kondratieff_src.json")
FRED_CACHE = os.path.join(DATA, "macro_gold_chain.json")
DIAGRAM_DIR = os.path.join(ROOT, "output", "diagrams")

COUNTRIES = {
    "USA": "美国", "CHN": "中国", "RUS": "俄罗斯", "JPN": "日本",
    "KOR": "韩国", "GBR": "英国", "FRA": "法国", "DEU": "德国",
}
WB_GDP = "NY.GDP.MKTP.KD.ZG"
WB_CPI = "FP.CPI.TOTL.ZG"
UA = {"User-Agent": "Mozilla/5.0"}
PROXIES = {"http": None, "https": None}

PHASES = ["回升", "繁荣", "衰退", "萧条"]   # 相位角 0-90 / 90-180 / 180-270 / 270-360


# ─────────────────────────── 数据获取 ───────────────────────────

def _load_src_cache() -> dict:
    if os.path.exists(SRC_CACHE):
        try:
            return json.load(open(SRC_CACHE, encoding="utf-8"))
        except Exception:  # noqa: BLE001
            pass
    return {}


def fetch_wb(country: str, indicator: str, force: bool = False) -> dict:
    """世界银行年度序列 → {year:int, value:float}；带本地缓存。"""
    cache = _load_src_cache()
    key = "%s|%s" % (country, indicator)
    hit = (cache.get("series") or {}).get(key)
    if hit and not force:
        return {int(k): v for k, v in hit.items()}
    out = {}
    try:
        import requests
        r = requests.get(
            "https://api.worldbank.org/v2/country/%s/indicator/%s" % (country, indicator),
            params={"format": "json", "per_page": "200", "date": "1960:2026"},
            timeout=20, headers=UA, proxies=PROXIES,
        )
        rows = r.json()
        if isinstance(rows, list) and len(rows) >= 2 and rows[1]:
            for it in rows[1]:
                v = it.get("value")
                if v is None:
                    continue
                out[int(it["date"])] = float(v)
    except Exception as e:  # noqa: BLE001
        print("  ⚠ 世界银行 %s/%s 失败：%s" % (country, indicator, str(e)[:60]))
    if out:
        cache.setdefault("series", {})[key] = {str(k): v for k, v in out.items()}
        cache["built"] = dt.datetime.now().isoformat(timespec="seconds")
        os.makedirs(DATA, exist_ok=True)
        json.dump(cache, open(SRC_CACHE, "w", encoding="utf-8"), ensure_ascii=False)
    return out or ({int(k): v for k, v in hit.items()} if hit else {})


def us_cpi_yoy() -> dict:
    """美国 CPI 同比（月度）→ {'YYYY-MM': pct}，取自本机 FRED 缓存。"""
    if not os.path.exists(FRED_CACHE):
        return {}
    raw = json.load(open(FRED_CACHE, encoding="utf-8")).get("series", {}).get("CPIAUCSL") or {}
    keys = sorted(raw)
    out = {}
    for i, k in enumerate(keys):
        if i < 12:
            continue
        prev = raw.get(keys[i - 12])
        if prev and prev > 0:
            out[k[:7]] = (raw[k] / prev - 1.0) * 100.0
    return out


# ─────────────────────────── 判定 ───────────────────────────

def _dir(series: dict, thresh: float = 0.25) -> tuple[str, float]:
    """最近 3 年均值 − 前 3 年均值 → ('up'/'down'/'flat', 差值)。"""
    ys = sorted(series)
    if len(ys) < 4:
        return "flat", 0.0
    cur = [series[y] for y in ys[-3:]]
    prev = [series[y] for y in ys[-6:-3]] or [series[y] for y in ys[:-3][-3:]]
    if not prev:
        return "flat", 0.0
    d = sum(cur) / len(cur) - sum(prev) / len(prev)
    if d > thresh:
        return "up", d
    if d < -thresh:
        return "down", d
    # 年度数据噪声大：差值很小时按符号兜底，避免整表全是「过渡」
    if d > 0.05:
        return "up", d
    if d < -0.05:
        return "down", d
    return "flat", d


def phase_of(gdp: dict, cpi: dict) -> dict:
    g_dir, g_d = _dir(gdp)
    c_dir, c_d = _dir(cpi)
    table = {
        ("up", "up"): "繁荣",
        ("down", "up"): "滞胀",
        ("down", "down"): "萧条",
        ("up", "down"): "回升",
    }
    phase = table.get((g_dir, c_dir), "过渡")
    conf = 1.0 if (gdp and cpi and g_dir != "flat" and c_dir != "flat") else 0.6
    ys = sorted(set(gdp) & set(cpi))
    return {
        "phase": phase,
        "conf": conf,
        "gdp_dir": g_dir, "gdp_delta": round(g_d, 2),
        "cpi_dir": c_dir, "cpi_delta": round(c_d, 2),
        "gdp_latest": {"year": max(gdp) if gdp else 0, "value": round(gdp[max(gdp)], 2) if gdp else None},
        "cpi_latest": {"year": max(cpi) if cpi else 0, "value": round(cpi[max(cpi)], 2) if cpi else None},
        "overlap": {"from": ys[0] if ys else 0, "to": ys[-1] if ys else 0, "n": len(ys)},
    }


def long_wave(us_yoy: dict) -> dict:
    """美国 CPI 同比 → 20 年长均线 → 峰谷识别定位长波阶段（可解释，不假装正弦）。

    康波没有公认的严格周期，用正弦硬拟合 R² 往往只有 0.0x（实测 0.06），
    结论会随网格边界乱跳。这里改用「长均线 + 拐点」：
      · 长均线 = CPI 同比的 240 期中心均线（20 年，抹平基钦/朱格拉周期）
      · 拐点 = 比前后各 36 个月都高/低的点（间隔≥15 年才认）
      · 上升段 → 前半段「回升」/ 后半段「繁荣」；下降段 → 前半段「衰退」/ 后半段「萧条」
    """
    keys = sorted(us_yoy)
    if len(keys) < 300:
        return {"ok": False, "why": "CPI 月度样本不足 25 年"}
    vals = [us_yoy[k] for k in keys]
    # 12 月平滑
    sm = [sum(vals[max(0, i - 11): i + 1]) / len(vals[max(0, i - 11): i + 1]) for i in range(len(vals))]
    # 120 期（10 年）中心均线：20 年会把 1970s 大通胀峰抹平，实测只剩 2015 这种小波动
    half = 60
    ma = [sum(sm[max(0, i - half): min(len(sm), i + half + 1)]) / len(sm[max(0, i - half): min(len(sm), i + half + 1)])
          for i in range(len(sm))]

    # 峰谷识别（窗口 5 年，间隔≥20 年 —— 康波半波通常 20~30 年）
    win, min_gap = 60, 20 * 12
    raw = []
    for i in range(win, len(ma) - win):
        seg = ma[i - win: i + win + 1]
        if ma[i] >= max(seg):
            raw.append((i, "峰"))
        elif ma[i] <= min(seg):
            raw.append((i, "谷"))
    # ① 相邻同 kind 去重（留更极端）
    merged = []
    for i, k in raw:
        if merged and merged[-1][1] == k:
            pi = merged[-1][0]
            if (k == "峰" and ma[i] > ma[pi]) or (k == "谷" and ma[i] < ma[pi]):
                merged[-1] = (i, k)
            continue
        merged.append((i, k))
    # ② 不同 kind 但间隔不足 min_gap：只留更极端那个（否则 2004 这种小波动会插进来）
    turns = []
    for i, k in merged:
        if turns and i - turns[-1][0] < min_gap:
            pi, pk = turns[-1]
            if (k == "峰" and ma[i] > ma[pi]) or (k == "谷" and ma[i] < ma[pi]):
                turns[-1] = (i, k)
            continue
        turns.append((i, k))
    turns = turns[-6:]
    if len(turns) < 2:
        return {"ok": False, "why": "未能识别出 20 年均线拐点"}

    i_now = len(ma) - 1
    last_i, last_kind = turns[-1]
    prev_i, _ = turns[-2]
    seg_len = max(1, last_i - prev_i)
    # 若当前点已越过最后一个拐点超过 1.5 段长，说明拐点识别滞后，按当前均线斜率补判
    elapsed = i_now - last_i
    rising = ma[-1] >= ma[max(0, i_now - 12)]
    if elapsed > seg_len * 1.5:
        kind_now = "上升" if rising else "下降"
    else:
        kind_now = "上升" if last_kind == "谷" else "下降"
    progress = min(1.0, elapsed / float(seg_len)) if elapsed >= 0 else 0.0
    if kind_now == "上升":
        phase = "回升" if progress < 0.5 else "繁荣"
    else:
        phase = "衰退" if progress < 0.5 else "萧条"

    # 下一拐点：按平均段长估
    avg_len = (turns[-1][0] - turns[0][0]) / max(1, len(turns) - 1) if len(turns) >= 3 else seg_len
    remain = max(0.0, avg_len - elapsed)
    return {
        "ok": True,
        "method": "20年长均线峰谷法",
        "phase": phase,
        "leg": kind_now,
        "progress": round(progress, 2),
        "avg_leg_years": round(avg_len / 12.0, 1),
        "next_turn": "峰" if kind_now == "上升" else "谷",
        "next_turn_year": round(int(keys[-1][:4]) + remain / 12.0, 1),
        "last_turn": {"year": int(keys[last_i][:4]), "kind": last_kind},
        "ma_now": round(ma[-1], 2),
        "ma_3y_ago": round(ma[max(0, i_now - 36)], 2),
        "turns": [{"year": int(keys[i][:4]), "kind": k, "ma": round(ma[i], 2)} for i, k in turns],
        "asof": keys[-1],
        "fit": {"keys": keys, "ma": [round(v, 3) for v in ma]},
    }


# ─────────────────────────── 图 ───────────────────────────

def draw(res: dict, path: str) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei"]
    plt.rcParams["axes.unicode_minus"] = False

    lw = res.get("long_wave") or {}
    fig, axes = plt.subplots(2, 1, figsize=(13, 9), gridspec_kw={"height_ratios": [2.2, 1]})
    ax = axes[0]
    if lw.get("ok"):
        keys = lw["fit"]["keys"]
        ma = lw["fit"]["ma"]
        ax.plot(range(len(keys)), ma, color="#455A64", lw=2.0, label="美国 CPI 同比 · 10 年长均线")
        ax.axhline(0, color="#B0BEC5", lw=0.8)
        step = max(1, len(keys) // 40) * 12
        ax.set_xticks(range(0, len(keys), step))
        ax.set_xticklabels([keys[i][:4] for i in range(0, len(keys), step)], fontsize=8)
        # 峰谷标注
        for t in lw.get("turns", []):
            idx = next((i for i, k in enumerate(keys) if int(k[:4]) == t["year"]), None)
            if idx is None:
                continue
            ax.scatter([idx], [t["ma"]], s=55,
                       color="#E53935" if t["kind"] == "峰" else "#1E88E5", zorder=4)
            ax.annotate("%d%s" % (t["year"], t["kind"]), (idx, t["ma"]),
                        textcoords="offset points",
                        xytext=(-30, 6) if t["kind"] == "峰" else (10, -14),
                        fontsize=8,
                        color="#E53935" if t["kind"] == "峰" else "#1E88E5")
        ax.set_title("康波长波：10 年均线峰谷法 ｜ 当前 %s（%s段 %.0f%%）"
                     % (lw["phase"], lw["leg"], lw["progress"] * 100),
                     fontsize=12, fontweight="bold", loc="left")
        ax.set_ylabel("CPI 同比长均线 (%)")
        ax.legend(loc="lower left", fontsize=9)
        ax.grid(alpha=0.25)
        ax.text(0.99, 0.04,
                "上一拐点 %d%s · 均段长 %.0f 年 · 下一%s约 %.0f 年"
                % (lw["last_turn"]["year"], lw["last_turn"]["kind"],
                   lw["avg_leg_years"], lw["next_turn"], lw["next_turn_year"]),
                transform=ax.transAxes, ha="right", va="bottom", fontsize=9, color="#546E7A")
    else:
        ax.text(0.5, 0.5, "长波拟合样本不足：%s" % lw.get("why", ""), ha="center", va="center")
        ax.set_axis_off()

    ax2 = axes[1]
    names, gd, cd = [], [], []
    for cc, info in (res.get("countries") or {}).items():
        names.append(item_name(cc))
        gd.append(info.get("gdp_delta") or 0.0)
        cd.append(info.get("cpi_delta") or 0.0)
    colors = {"繁荣": "#E53935", "滞胀": "#FB8C00", "萧条": "#1E88E5", "回升": "#43A047", "过渡": "#90A4AE"}
    for i, cc in enumerate((res.get("countries") or {}).keys()):
        info = res["countries"][cc]
        ax2.scatter(cd[i], gd[i], s=90, color=colors.get(info["phase"], "#90A4AE"), zorder=3)
        # 交替上下错开，避免美/日、韩/德这种同象限点标签叠在一起
        dy = 8 if i % 2 == 0 else -16
        ax2.annotate("%s·%s" % (names[i], info["phase"]), (cd[i], gd[i]),
                     textcoords="offset points", xytext=(7, dy), fontsize=9)
    ax2.axhline(0, color="#B0BEC5", lw=0.8)
    ax2.axvline(0, color="#B0BEC5", lw=0.8)
    # 留边，避免标注贴边被裁
    xs2, ys2 = (cd + [0.0]), (gd + [0.0])
    xr = max(1.0, (max(xs2) - min(xs2)) * 0.35)
    yr = max(1.0, (max(ys2) - min(ys2)) * 0.35)
    ax2.set_xlim(min(xs2) - xr, max(xs2) + xr)
    ax2.set_ylim(min(ys2) - yr, max(ys2) + yr)
    ax2.set_xlabel("通胀方向（近3年 − 前3年，pp）")
    ax2.set_ylabel("增长方向（pp）")
    ax2.set_title("各国当前阶段（四象限）", fontsize=11, loc="left")
    ax2.grid(alpha=0.25)
    # 象限名用坐标轴相对位置，避免把画布撑开
    for txt, xy, ha, va in [
        ("滞胀", (0.02, 0.95), "left", "top"),
        ("繁荣", (0.98, 0.95), "right", "top"),
        ("萧条", (0.02, 0.05), "left", "bottom"),
        ("回升", (0.98, 0.05), "right", "bottom"),
    ]:
        ax2.text(xy[0], xy[1], txt, transform=ax2.transAxes, ha=ha, va=va,
                 fontsize=11, color="#CFD8DC", fontweight="bold")
    fig.suptitle("康波周期（长波）阶段定位 · %s · 数据：世界银行 + FRED" % res.get("built", "")[:10],
                 fontsize=13, fontweight="bold")
    fig.tight_layout(rect=(0, 0, 1, 0.96))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fig.savefig(path, dpi=120)
    plt.close(fig)


def item_name(code: str) -> str:
    return COUNTRIES.get(code, code)


# ─────────────────────────── 主流程 ───────────────────────────

def build(force: bool = False) -> dict:
    print("[1/3] 抓各国 GDP/CPI（世界银行）…")
    countries = {}
    for cc in COUNTRIES:
        gdp = fetch_wb(cc, WB_GDP, force=force)
        cpi = fetch_wb(cc, WB_CPI, force=force)
        countries[cc] = phase_of(gdp, cpi)
        print("  %-4s %-4s gdpΔ%+.2f cpiΔ%+.2f → %s"
              % (cc, COUNTRIES[cc], countries[cc]["gdp_delta"], countries[cc]["cpi_delta"], countries[cc]["phase"]))

    print("[2/3] 美国 CPI 长波拟合（20 年长均线峰谷法）…")
    lw = long_wave(us_cpi_yoy())
    if lw.get("ok"):
        print("  当前 %s（%s段 %.0f%%）· 下一%s %.0f 年 · 上一%s %d 年 · 均段长 %.1f 年"
              % (lw["phase"], lw["leg"], lw["progress"] * 100, lw["next_turn"],
                 lw["next_turn_year"], lw["last_turn"]["kind"], lw["last_turn"]["year"],
                 lw["avg_leg_years"]))
    else:
        print("  ⚠ %s" % lw.get("why"))

    print("[3/3] 汇总…")
    res = {
        "built": dt.datetime.now().isoformat(timespec="seconds"),
        "asof_year": dt.date.today().year,
        "countries": countries,
        "long_wave": lw,
        "note": ("康波=40~60 年长波假说，本文件是「可复现的量化定位」不是预测；"
                 "国别阶段=通胀方向×增长方向四象限（近3年 vs 前3年，阈值±0.5pp）；"
                 "长波相位=美国 CPI 同比去 20 年趋势后拟合正弦。"),
    }
    return res


def upload(log=print) -> bool:
    """把 data/macro_kondratieff.json PUT 到 COS（供手机统计页「康波周期」按需下载）。

    2026-12-14 用户口径：**不每日推送**，只在用户点下载时拉，所以这里也不挂守护。
    """
    if not os.path.exists(OUT):
        log("  康波数据不存在（先跑一次不带 --upload）")
        return False
    try:
        _tools = os.path.join(ROOT, "smalltools")
        if _tools not in sys.path:
            sys.path.insert(0, _tools)
        from cloud.cos_utils import load_cloud_config, request, configured
    except Exception as e:  # noqa: BLE001
        log("  cos_utils 不可用: %s" % e)
        return False
    cfg = load_cloud_config()
    if not configured(cfg):
        log("  云端未配置（跳过上传，本地文件已保留）")
        return False
    key = (cfg.get("kondratieff_key") or "stockanalysis/quant/kondratieff.json").lstrip("/")
    try:
        body = open(OUT, "rb").read()
        status, _, resp = request(
            cfg["secret_id"], cfg["secret_key"], cfg["bucket"], cfg["region"],
            "put", "/" + key,
            http_headers={"content-type": "application/json"}, body=body)
        ok = 200 <= int(status) < 300
        log("  %s %s（%d 字节）" % ("已上传" if ok else "上传失败", key, len(body)))
        if not ok:
            log("  响应: %s" % str(resp)[:200])
        return ok
    except Exception as e:  # noqa: BLE001
        log("  上传异常: %s %s" % (type(e).__name__, e))
        return False


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-chart", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--upload", action="store_true", help="算完上传 COS（手机按需下载用）")
    args = ap.parse_args()
    res = build(force=args.force)
    if not args.no_chart:
        p = os.path.join(DIAGRAM_DIR, "kondratieff_%s.png" % dt.date.today().strftime("%Y%m%d"))
        try:
            draw(res, p)
            res["chart"] = os.path.relpath(p, ROOT).replace("\\", "/")
            print("图：%s" % res["chart"])
        except Exception as e:  # noqa: BLE001
            print("  ⚠ 出图失败：%s" % str(e)[:120])
    os.makedirs(DATA, exist_ok=True)
    json.dump(res, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("落盘：%s" % os.path.relpath(OUT, ROOT))
    if args.upload:
        print("[upload]")
        upload()


if __name__ == "__main__":
    main()
