"""轻量「手机镜像 → PC 持仓」重建（供 `cloud_download.sync_holdings_if_changed` 每轮调用）。

## 为什么单独一个模块

`holdings_sync.py --apply` 是**手动全量命令**：会备份、会 `fill_kline()` 解析 240MB
kline_store、会按裸码去重丢账户分布、且镜像空持仓时直接拒绝写盘。它没有自动调用点，
结果就是：用户在 APK 清空 ID1/ID2 后，COS 镜像明明已是新包，PC 的
`data/holdings.json` 却还停留在几天前 → 做T/复盘/工作台全部按旧持仓出建议。

本模块只做「重建两个 JSON」，不补拉 K 线、不打印大段报告，守护每轮拉到新包才调一次。

## 两个关键口径（2026-11-06）

1. **复合键 `(account, code6)`**：同一只票可以同时属于 main / quant_auto / ID1，
   旧实现 `by_code = {code6: h}` 会让后写账户覆盖前一个，串数据。
2. **明确空镜像允许写空**：镜像里带 `real_positions: []` 表示用户真的清空了账户，
   必须把 PC 持仓同步清空；镜像缺该字段（老包/解析失败）仍拒绝写盘，防误清。
3. **账户标签来自 APK 上行的 `holding_accounts`**（含已删除账户的墓碑），
   PC 不再硬编码 `ACC_LABEL`；`main/quant_auto/FundQuant` 有中文兜底名。
"""
from __future__ import annotations

import datetime
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

# 2026-11-19：让 core.trading.instrument 单一事实源可 import（code+name 双键校验）
_ROOT = ROOT
_TOOLS = TOOLS
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from util import bootstrap as _bootstrap # noqa: E402
_bootstrap.ensure_path()  # 2026-12-02：QMT 子目录迁入 qmt/ 后仍需裸名可解析

from holding.holdings_sync import (
    ACCOUNTS, HOLDINGS, acct_key, code6, latest_mirror,
    load_exclude, mirror_buy_dates, read_mirror, secid_of,
)

FALLBACK_LABEL = {
    "main": "APK精选",
    "quant_auto": "PC精选",
    "qmt_live": "QMT实盘·银泰证券",
    "FundQuant": "基金量化",
    "ShortTermQuant": "短线量化",
    "MidTermQuant": "中线量化",
    "LongTermQuant": "长线量化",
}


def _labels_of(mirror_path):
    """读 APK 上行的账户清单；返回 ({id: label}, 已删除账户 id 集合)。"""
    labels, deleted = {}, set()
    try:
        with open(mirror_path, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return labels, deleted
    rows = doc.get("holding_accounts") or []
    for r in rows:
        if not isinstance(r, dict):
            continue
        aid = str(r.get("id") or "").strip()
        if not aid:
            continue
        if r.get("deleted") or r.get("active") is False:
            deleted.add(aid)
        labels[aid] = str(r.get("label") or "").strip()
    return labels, deleted


def _label(aid, labels):
    return labels.get(aid) or FALLBACK_LABEL.get(aid) or acct_key(aid)


def _cur_map(cur):
    return {
        (str(h.get("account") or "main"), code6(h.get("code"))): h
        for h in cur if isinstance(h, dict)
    }


def apply(mirror=None, log=print):
    """把最新手机镜像重建为 `data/holdings.json` + `data/holdings_accounts.json`。

    返回 `(n_positions, msg)`；任何异常都不抛出（守护路径绝不阻塞推送）。
    """
    mir = mirror or latest_mirror()
    if not mir or not os.path.isfile(mir):
        return 0, "无镜像"
    rows = read_mirror(mir)

    # 明确空镜像才允许清空；缺 real_positions 键视为老包/坏包，保持现状
    if not rows:
        try:
            with open(mir, encoding="utf-8") as f:
                has_key = "real_positions" in json.load(f)
        except (OSError, ValueError):
            has_key = False
        if not has_key:
            return 0, "镜像无 real_positions 字段，跳过（防误清）"

    cur = []
    if os.path.isfile(HOLDINGS):
        try:
            with open(HOLDINGS, encoding="utf-8") as f:
                cur = json.load(f)
        except (OSError, ValueError):
            cur = []
    old_map = _cur_map(cur)
    buy_dates = mirror_buy_dates(mir)
    ex = load_exclude()
    labels, deleted = _labels_of(mir)
    # 2026-12-21：APK 逐票实盘/模拟（stock_live: {code6: bool}）同步到 PC holdings.json
    stock_live = {}
    try:
        with open(mir, encoding="utf-8") as _f:
            stock_live = json.load(_f).get("stock_live") or {}
        if not isinstance(stock_live, dict):
            stock_live = {}
    except (OSError, ValueError):
        stock_live = {}

    out, groups = [], {}
    for c6, name, qty, avg, acct in rows:
        if c6 in ex:
            continue
        # 2026-11-19：code+name 双键校验——指数名配个股裸码(如 000001+"上证指数")是串码，
        # 告警提示（不擅自改用户持仓数据；真正修正在 APK 录入源）。
        try:
            from core.trading.instrument import resolve as _resolve
            _ins = _resolve(c6, name or "")
            # A股指数不可直接交易，持仓里出现 index 类型即为串码（ETF 名已被 resolve 排除）
            if _ins.kind == "index":
                print("[持仓校验] ⚠ 代码%s 名称「%s」解析为指数（指数不可直接持有，疑似串码）" % (c6, name),
                      file=sys.stderr)
        except Exception:  # noqa: BLE001
            pass
        old = old_map.get((acct, c6)) or {}
        out.append({
            "code": c6,
            "name": name or old.get("name") or c6,
            "secid": old.get("secid") or secid_of(c6),
            "qty": qty,
            "avg": avg or old.get("avg") or 0,
            "path": old.get("path") or "",
            "sector": old.get("sector") or "",
            "note": old.get("note") or "",
            "thresholds": old.get("thresholds") or [],
            "account": acct,
        })
        # 2026-12-25：真实买入日 → entered_date（原重建丢 buy_date，short_t_exit 只能
        # 把首次见到日期写成 entered_date=12-23，hold5 天数从第2日重算、永不到期）
        _bd = buy_dates.get((c6, acct)) or buy_dates.get((c6, "")) or old.get("entered_date")
        if _bd:
            out[-1]["entered_date"] = _bd
        # APK 上行 true 或 PC 原值 true 都保留；APK 旧包/默认 false 不会抹掉 PC 已授权实盘
        if stock_live.get(c6) or old.get("live"):
            out[-1]["live"] = True
        # 2026-12-24 P0：APK 镜像里存在 qmt_live 票时，下面 171 行的「缺行保留」不会触发，
        # 必须在此逐字段透传本地 UI/做T 状态，否则 588170 的 mode/live/清仓上限被抹掉 → 次日打模拟单。
        for _wk in ("mode", "locked", "core", "exit_cap_done", "exit_cap_keep",
                    "exit_cap_price", "exit_cap_ratio", "wave_sold_ratio", "wave_peak",
                    "wave_half_sold", "wave_pending_exit", "wave_t_keep"):
            if _wk in old:
                out[-1][_wk] = old[_wk]
        g = groups.setdefault(acct, {"label": _label(acct, labels), "positions": []})
        g["positions"].append({"code": c6, "name": name or c6, "qty": qty, "avg": avg})

    # 账户墓碑：APK 已删除的账户仍保留一条空分组，供 PC 展示「已清空」并停止出建议
    for aid in sorted(deleted):
        groups.setdefault(aid, {"label": _label(aid, labels), "positions": [], "deleted": True})

    # 2026-12-21：镜像重建前先保留旧 qmt_live 行的逐票元数据（mode/live/wave_* 等）。
    # APK 镜像里常缺 qmt_live 持仓（或数量较旧），直接重建会让 merge 只拿到新行而丢掉
    # mode/live 字段（实测神州数码/拓维信息解套+实盘标记被抹成默认 manual/模拟）。
    _out_keys = {(str(h.get("account") or "main"), str(h.get("code") or "")[-6:]) for h in out}
    for h in cur:
        if not isinstance(h, dict) or str(h.get("account") or "") != "qmt_live":
            continue
        c6 = str(h.get("code") or "")[-6:]
        if len(c6) == 6 and ("qmt_live", c6) not in _out_keys:
            out.append(h)
            _out_keys.add(("qmt_live", c6))

    # 内容未变则不写盘（避免每轮无谓备份与 mtime 抖动）；但 qmt_live 仍需合并一次
    changed = (out != cur)
    if changed:
        acc_doc = {
            "updated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "mirror": os.path.basename(os.path.dirname(mir)),
            "accounts": groups,
        }
        with open(HOLDINGS, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=2)
        with open(ACCOUNTS, "w", encoding="utf-8") as f:
            json.dump(acc_doc, f, ensure_ascii=False, indent=2)
    # 2026-11-19：合并 QMT 实盘(qmt_live)持仓。APK 镜像全量重建会抹掉它，
    # 故重建后把独立事实源 data/_qmt_live_positions.json 并回视图（单向，镜像不碰）。
    try:
        from qmt.qmt_live import merge_into_view as _merge_qmt
        qr = _merge_qmt(log=log) or {}
        if qr.get("ok") and qr.get("n"):
            msg_q = "；qmt_live +%d" % qr["n"]
        else:
            msg_q = ""
    except Exception:  # noqa: BLE001
        msg_q = ""
    if not changed:
        return len(out), "持仓未变" + msg_q
    msg = "持仓重建 %d 只 / %d 账户（%s）%s" % (
        len(out), len(groups), os.path.basename(os.path.dirname(mir)), msg_q)
    log(msg)
    return len(out), msg


if __name__ == "__main__":
    print(apply())
