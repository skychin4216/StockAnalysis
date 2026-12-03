# -*- coding: utf-8 -*-
"""一次性脚本：暂停全部自动化（解决自动化层 0/200 空烧 90 分钟的问题）。

用法：
    python smalltools/_tmp_pause_automations.py            # 查看状态
    python smalltools/_tmp_pause_automations.py --apply    # 备份后暂停全部 ACTIVE
    python smalltools/_tmp_pause_automations.py --restore <备份文件>   # 恢复

说明：自动化官方 API（automation_update）每次都会回吐全量快照，逐个改 7 个代价过高，
故直接操作 IDE 的自动化运行库；**改动前自动备份**。
"""
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import os
import shutil
import sqlite3
import sys
import time

DB = r"C:\Users\sky1c\AppData\Roaming\CodeBuddy CN\automations\automations.db"
# 保留为「鉴别诊断」用的一次性任务，其余全部停
KEEP_ACTIVE = {"automation-8"}


def show(con):
    cur = con.cursor()
    cur.execute("SELECT id, name, status, schedule_type, next_run_at FROM automations ORDER BY status, id")
    rows = cur.fetchall()
    print("=== 当前自动化状态（共 %d 个）===" % len(rows))
    for r in rows:
        nxt = ""
        if r[4]:
            try:
                nxt = time.strftime("%m-%d %H:%M", time.localtime(r[4] / 1000))
            except Exception:
                nxt = str(r[4])
        print("  %-14s %-8s %-9s next=%s  %s" % (r[0], r[2], r[3], nxt, (r[1] or "")[:36]))
    return rows


def main():
    apply = "--apply" in sys.argv
    restore = None
    if "--restore" in sys.argv:
        i = sys.argv.index("--restore")
        restore = sys.argv[i + 1] if len(sys.argv) > i + 1 else None

    if restore:
        if not os.path.isfile(restore):
            print("备份文件不存在:", restore)
            return 1
        shutil.copy2(restore, DB)
        print("已从备份恢复 ->", DB)
        return 0

    if not os.path.isfile(DB):
        print("找不到自动化运行库:", DB)
        return 1

    if not apply:
        con = sqlite3.connect("file:%s?mode=ro" % DB.replace("\\", "/"), uri=True)
        show(con)
        con.close()
        print("\n（只读模式。加 --apply 才会真正暂停）")
        return 0

    bak = DB + ".bak_pause_%s" % time.strftime("%Y%m%d_%H%M%S")
    shutil.copy2(DB, bak)
    print("已备份 ->", os.path.basename(bak))

    con = sqlite3.connect(DB, timeout=15)
    cur = con.cursor()
    show(con)
    print()
    total = 0
    for aid, name, status, *_ in cur.execute(
            "SELECT id, name, status FROM automations").fetchall():
        if status != "ACTIVE":
            print("  跳过 %-14s（非 ACTIVE：%s）" % (aid, status))
            continue
        if aid in KEEP_ACTIVE:
            print("  保留 %-14s（%s）—— 07:00 鉴别诊断用" % (aid, name[:30]))
            continue
        cur.execute("UPDATE automations SET status='PAUSED', updated_at=? WHERE id=?",
                    (int(time.time() * 1000), aid))
        print("  ⏸ 已暂停 %-12s %s" % (aid, name[:40]))
        total += 1
    con.commit()
    print("\n共暂停 %d 个" % total)
    print("\n=== 暂停后 ===")
    show(con)
    con.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
