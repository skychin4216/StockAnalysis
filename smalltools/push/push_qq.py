# -*- coding: utf-8 -*-
"""把内容**直达**推送到 QQ（QQ邮箱 SMTP）。

## 为什么需要这个脚本
`push_channel.push()` 的渠道顺序是 **企微 > pushplus > serverchan > QQ邮箱**，
QQ 只在前面**全部失败**时才兜底；而 pushplus 已配置并可用 → 正常流程下
**QQ 永远不会触发**。本脚本直接调 QQ 邮箱通道，用于"就只想发到 QQ"的场景。

## 配置（AutoQuant/cloud_config.json 的 notify 段）
    "qqmail_user": "123456@qq.com"     发件邮箱
    "qqmail_auth": "xxxxxxxxxxxxxxxx"  **授权码**（不是登录密码！）
    "qqmail_to":   "收件@qq.com"       收件邮箱（逗号分隔多个；可省=发件人自己）

授权码获取：QQ邮箱 → 设置 → 账户 → 开启 SMTP 服务 → 生成授权码。
配置也可放在加密库 AutoQuant/cloud_config.json.enc（优先读明文，无明文时内存解密）。

## 用法
    python smalltools/push/push_qq.py --title "标题" --content "正文"
    python smalltools/push/push_qq.py --file data/review_tables/xxx.png     # 以附件发
    python smalltools/push/push_qq.py --from-bt                             # 发 D5 回溯结论
    python smalltools/push/push_qq.py --check                               # 只检查配置是否就绪
"""
from __future__ import annotations

import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
_HERE = TOOLS
HERE = TOOLS
sys.path.insert(0, TOOLS)

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
from util import bootstrap as _bs_path 
_bs_path.ensure_path()

from push import push_channel as P # noqa: E402


def push_qq(title: str, content: str, file_path: str | None = None,
            use_bot: bool = True) -> bool:
    """推到 QQ。默认走**群机器人**（合规）；未配置机器人时回落 QQ 邮箱。

    file_path 非空则以附件发送（xlsx/zip/PNG 均可）。返回是否成功。
    """
    cfg = P.load_notify_cfg() or {}
    # 优先 QQ 群官方机器人（用户 2026-09-27 选型：合规、不封号）
    if use_bot and P.qqbot_ready(cfg):
        ok = P._push_qqbot(title, content, cfg,
                           attachments=[file_path] if file_path else None)
        print("✅ QQ群机器人已发送" if ok else "❌ QQ群机器人发送失败（见上方错误）")
        return ok
    if use_bot and not P.qqmail_ready(cfg):
        print("❌ 未配置任何 QQ 通道：\n"
              "   · 群机器人 → notify.qqbot_appid / qqbot_secret / qqbot_group_openid\n"
              "   · QQ邮箱   → notify.qqmail_user / qqmail_auth（授权码）")
        return False
    if not P.qqmail_ready(cfg):
        print("❌ QQ邮箱未配置：请在 AutoQuant/cloud_config.json 的 notify 段填 "
              "qqmail_user / qqmail_auth（授权码）")
        return False
    if file_path:
        if not os.path.isfile(file_path):
            print("❌ 文件不存在: %s" % file_path)
            return False
        ok = P.send_file_mail(file_path, cfg, title=title)
    else:
        ok = P._push_qqmail(title, content, cfg)
    print("✅ QQ邮箱已发送" if ok else "❌ QQ邮箱发送失败（见上方错误）")
    return ok


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--title", default="")
    ap.add_argument("--content", default="")
    ap.add_argument("--file", default="", help="以附件发送（本地文件路径）")
    ap.add_argument("--from-bt", action="store_true", help="发送 D5 回溯结论")
    ap.add_argument("--d0", default="2026-08-27")
    ap.add_argument("--d1", default="2026-09-27")
    ap.add_argument("--check", action="store_true", help="只检查配置是否就绪")
    a = ap.parse_args()

    cfg = P.load_notify_cfg() or {}
    if a.check:
        print("── QQ群机器人（推荐，合规）──")
        print("qqbot_ready    :", P.qqbot_ready(cfg))
        print("qqbot_appid    :", (cfg.get("qqbot_appid") or "未配置"))
        print("qqbot_secret   :", ("已配置" if cfg.get("qqbot_secret") else "未配置"))
        print("qqbot_group_openid:", (cfg.get("qqbot_group_openid") or "未配置"))
        print("── QQ邮箱（兜底）──")
        print("qqmail_ready:", P.qqmail_ready(cfg))
        print("qqmail_user :", (cfg.get("qqmail_user") or "未配置"))
        print("qqmail_auth :", ("已配置" if cfg.get("qqmail_auth") else "未配置"))
        print("qqmail_to   :", (cfg.get("qqmail_to") or "=发件人自己"))
        print("附件屏蔽开关:", os.path.isfile(os.path.join(
            os.path.dirname(_HERE), "data", "_no_attach.flag")))
        return 0

    title, content = a.title, a.content
    if a.from_bt:
        import push_bt_d5 as B
        content, _rows = B.build_report(a.d0, a.d1)
        title = title or "📊 短线回溯 %s~%s" % (a.d0[5:], a.d1[5:])
    if not content and not a.file:
        ap.error("需提供 --content / --from-bt / --file 之一")
    if not title:
        title = "StockAnalysis 通知"
    return 0 if push_qq(title, content, a.file or None) else 1


if __name__ == "__main__":
    sys.exit(main())
