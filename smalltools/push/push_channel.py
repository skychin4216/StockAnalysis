# -*- coding: utf-8 -*-
"""微信推送统一入口（方案B：企业微信机器人优先，逐步摆脱第三方公众号依赖）。

渠道顺序：
  1. wecom_key  企业微信群机器人（本机 POST 直推，零审核，无需订阅公众号）
  2. pushplus_token（pushplus 公众号，兜底）
  3. serverchan_key（Server酱 公众号，兜底）

与各脚本原实现一致：显式禁用系统代理（urllib 默认读 IE 代理 127.0.0.1:12450，
代理软件未运行时会导致 WinError 10061）。

notify 配置（app_config.json）：
  "wecom_url":  "https://qyapi.weixin.qq.com/cgi-bin/webhook/send"
  "wecom_key":  "<企业微信群机器人 webhook key>"   # 为空则跳过本渠道
  "pushplus_url" / "pushplus_token" ...            # 兜底渠道（公众号）
  "serverchan_url" / "serverchan_key" ...          # 兜底渠道（公众号）

用法：
  from push import push_channel 
  sent = push_channel.push(title, content, cfg)    # cfg = app_config.json 的 notify 段
  push_channel.send_image(png_path, cfg)           # 图片（企微 image，≤2MB）
  push_channel.send_file(csv_path, cfg)            # 文件（企微 file，5B~20MB，如原始 CSV / 全左对齐 XLSX）
"""
import base64
import datetime as _dt
import hashlib
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import time
import urllib.parse
import urllib.request
import socket

# 与 cos_utils 一致（2026-09-23）：自动探测本地代理 127.0.0.1:12450
# （安全软件拦截直连时绕过；本机代理在跑，其他机器无此端口则直连）。
def _auto_detect_proxy():
    if os.environ.get("COS_PROXY") or os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy"):
        return
    for cand in ("127.0.0.1:12450",):
        try:
            s = socket.create_connection(cand.split(":"), timeout=0.5)
            s.close()
            os.environ["COS_PROXY"] = "http://%s" % cand
            break
        except OSError:
            pass

_auto_detect_proxy()

# 2026-09-19 用户需求：URL 统一走 data/datasources.json（_sources），缺失回退硬编码
try:
    from ingest import sources as _SRC 
    WECOM_BASE = _SRC.url("wechat_webhook")
    _WECOM_MEDIA = _SRC.url("wechat_upload_media")
    _PUSHPLUS = _SRC.url("pushplus")
    _SERVERCHAN = _SRC.host("serverchan")   # 取 base（url 模板含 {sendkey}，调用处自行拼 key）
except Exception:  # noqa: BLE001
    WECOM_BASE = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send"
    _WECOM_MEDIA = "https://qyapi.weixin.qq.com/cgi-bin/webhook/upload_media"
    _PUSHPLUS = "https://www.pushplus.plus/send"
    _SERVERCHAN = "https://sctapi.ftqq.com"
WECOM_IMAGE_LIMIT = 2 * 1024 * 1024  # 企业微信 image 消息单张 ≤ 2MB
WECOM_FILE_MIN = 5                   # 企业微信 file 消息 5B ~ 20MB
WECOM_FILE_MAX = 20 * 1024 * 1024
WECOM_TEXT_LIMIT = 2000  # 企业微信 text 单条上限 2048 字节，留余量按 UTF-8 字节切块
PUSH_HEADERS = {"User-Agent": "Mozilla/5.0", "Content-Type": "application/json"}

# ── notify 配置加载（2026-09-14 密钥迁移后的统一入口）──────────────────
# wecom_key / pushplus_token / serverchan_key 等推送密钥已从
# app/src/main/assets/data/app_config.json（随 APK 明文入库，泄露面大）迁至
# AutoQuant/cloud_config.json 的 notify 段 —— 该文件 AES-256-GCM 加密入库
# （AutoQuant/quant_secrets.py，明文只留本地）。各脚本原先自带的 load_notify_cfg()
# 一律转发到这里，勿再各写一份。
_ROOT = ROOT  # smalltools/ 上级 = 仓库根
CLOUD_CONFIG = os.path.join(_ROOT, "AutoQuant", "cloud_config.json")
CLOUD_ENC = CLOUD_CONFIG + ".enc"
_ASSET_CONFIG = os.path.join(_ROOT, "app", "src", "main", "assets", "data", "app_config.json")
_NOTIFY_CACHE = {}

# ── ★ 企业微信屏蔽开关（2026-09-22 用户企业微信被封）─────────────────────────
#
# ⚠️ 粒度澄清（2026-09-22 第一次实现**过度屏蔽**，已修正）：
#   用户原话是「**企业微信**群被封」→ 只该封**企业微信机器人**这一路，
#   **pushplus 与 serverchan 要继续可用**（它们是独立服务，不依赖企业微信）。
#   第一次误把三路一起封了，等于把可用通道也砍了。
#
# 屏蔽后：企微机器人不推、图片/文件不推（图片/文件只有企微支持），
#         但 **pushplus / serverchan / PC→APK 中继箱 照常**。
#
# 开启方式（任一为真即屏蔽，按运维便利性排序）：
#   1. 标记文件：`data/no_wecom.flag`（推荐）；兼容旧名 `data/_no_wechat.flag`
#   2. 环境变量：STOCK_NO_WECOM=1；兼容旧名 STOCK_NO_WECHAT=1
#   3. 配置：app_config.json 的 notify.wecom_enabled = false
#      （兼容旧名 wechat_enabled = false）
_NO_WECOM_ENV = "STOCK_NO_WECOM"
_NO_WECOM_ENV_LEGACY = "STOCK_NO_WECHAT"
_NO_WECOM_FLAG = os.path.join(_ROOT, "data", "no_wecom.flag")
_NO_WECOM_FLAG_LEGACY = os.path.join(_ROOT, "data", "_no_wechat.flag")
_WECOM_DISABLED_WARNED = []          # 只提示一次，避免刷屏


def wecom_disabled(cfg=None) -> bool:
    """**企业微信机器人**是否被屏蔽。

    注意：只影响企微这一路。pushplus / serverchan / APK 中继箱**不受影响**。
    """
    if os.path.exists(_NO_WECOM_FLAG) or os.path.exists(_NO_WECOM_FLAG_LEGACY):
        return True
    for var in (_NO_WECOM_ENV, _NO_WECOM_ENV_LEGACY):
        v = (os.environ.get(var) or "").strip().lower()
        if v in ("1", "true", "yes", "on"):
            return True
    if isinstance(cfg, dict):
        if cfg.get("wecom_enabled") is False:
            return True
        if cfg.get("wechat_enabled") is False:      # 兼容旧配置键
            return True
    return False


# 向后兼容旧名（上一版实现叫 wechat_disabled，语义是"全封"；
# 现在语义收窄为"只封企微"，保留别名避免调用方报错）
wechat_disabled = wecom_disabled


# ── ★ 附件屏蔽开关（2026-09-24 用户需求：pushplus 只收文本，xlsx/图片打不开）──
# 开启后：send_image / send_file / send_file_mail（QQ邮箱兜底附件）**全部跳过**，
# 所有推送只剩纯文本（pushplus/serverchan 本就文本；企微早已屏蔽）。
# 盘前(_daily_intel intel) / 盘中选股(_publish_candidates candidates) /
# 盘后总结(_review_tools) 的**文字部分照常推送**，仅去掉图与表。
# 开启方式：标记文件 data/_no_attach.flag
_NO_ATTACH_FLAG = os.path.join(_ROOT, "data", "_no_attach.flag")


def attach_disabled() -> bool:
    """是否屏蔽所有附件（图片/文件/xlsx）。仅影响 send_image/send_file/send_file_mail。"""
    return os.path.exists(_NO_ATTACH_FLAG)


# ── ★ 新闻推送屏蔽开关（2026-09-24 用户需求：只推 选股/总结/盘前，不推各种新闻）──
# 开启后：push(kind="news") 的整条消息**跳过**（含 APK 中继箱）。
# 标记新闻的调用点：_offhour_watch._light_push（非交易宏观快照）、
# _market_scan._push_wechat（盘中快讯/研报/亚太）。
# 盘前 / 盘中选股 / 盘后总结 / 实仓 / PEG早报 均非 news，照常。
_NO_NEWS_FLAG = os.path.join(_ROOT, "data", "no_news_push.flag")


def news_disabled() -> bool:
    """是否屏蔽 news 类推送（盘中快讯/研报、非交易宏观快照等）。"""
    return os.path.exists(_NO_NEWS_FLAG)


# ── ★ pushplus / serverchan 屏蔽开关（2026-10-21 用户需求：临时只走 QQ邮箱）──
# 开启方式（任一为真即屏蔽，按运维便利性排序）：
#   1. 标记文件：data/_no_pushplus.flag / data/_no_serverchan.flag
#   2. 环境变量：STOCK_NO_PUSHPLUS=1 / STOCK_NO_SERVERCHAN=1
#   3. 配置：app_config.json 的 notify.pushplus_enabled = false / serverchan_enabled = false
_NO_PUSHPLUS_FLAG = os.path.join(_ROOT, "data", "_no_pushplus.flag")
_NO_SERVERCHAN_FLAG = os.path.join(_ROOT, "data", "_no_serverchan.flag")


def pushplus_disabled(cfg=None) -> bool:
    """是否屏蔽 pushplus 公众号通道（只跳过这一路，不影响 QQ邮箱兜底/中继箱）。"""
    if os.path.exists(_NO_PUSHPLUS_FLAG):
        return True
    if (os.environ.get("STOCK_NO_PUSHPLUS") or "").strip().lower() in ("1", "true", "yes", "on"):
        return True
    if isinstance(cfg, dict) and cfg.get("pushplus_enabled") is False:
        return True
    return False


def serverchan_disabled(cfg=None) -> bool:
    """是否屏蔽 Server酱 公众号通道（只跳过这一路，不影响 QQ邮箱兜底/中继箱）。"""
    if os.path.exists(_NO_SERVERCHAN_FLAG):
        return True
    if (os.environ.get("STOCK_NO_SERVERCHAN") or "").strip().lower() in ("1", "true", "yes", "on"):
        return True
    if isinstance(cfg, dict) and cfg.get("serverchan_enabled") is False:
        return True
    return False


def _warn_once(tag: str, msg: str) -> None:
    if tag not in _WECOM_DISABLED_WARNED:
        _WECOM_DISABLED_WARNED.append(tag)
        print("[企业微信已屏蔽] %s" % msg)


def _decrypt_cloud_notify():
    """从 cloud_config.json.enc 内存解密出 notify 段（不落盘明文）。失败返回 None。"""
    aq = os.path.join(_ROOT, "AutoQuant")
    if aq not in sys.path:
        sys.path.insert(0, aq)
    import quant_secrets  # AutoQuant/quant_secrets.py（AES-256-GCM + scrypt）
    env_pw = os.environ.get(quant_secrets.ENV_PASS)
    if not env_pw and not quant_secrets.PASS_FILE.exists():
        return None  # 无口令（如 CI/换机器未恢复），静默走回退
    pw = env_pw.encode("utf-8") if env_pw else quant_secrets.load_passphrase(create=False)
    try:
        data = quant_secrets.decrypt_file("cloud_config.json", pw, write=False)
        return (json.loads(data.decode("utf-8")).get("notify")) or None
    except SystemExit as e:  # quant_secrets 用 SystemExit 报「口令不对/密文被篡改」
        print("cloud_config.json.enc 解密失败：%s" % e)
        return None


def load_notify_cfg():
    """加载 notify 推送配置（所有调用方的统一入口）。

    优先级：
      1. AutoQuant/cloud_config.json 明文的 notify 段（换机器后 python quant_secrets.py decrypt 还原）
      2. 同名 .enc 内存解密（明文不在时自动进行，无需预先 decrypt）
      3. 回退 assets app_config.json 的 notify 段（密钥已清空，仅剩 2 个 URL）
    """
    if "cfg" in _NOTIFY_CACHE:
        return _NOTIFY_CACHE["cfg"]
    cfg = None
    try:
        if os.path.isfile(CLOUD_CONFIG):
            with open(CLOUD_CONFIG, encoding="utf-8") as f:
                cfg = json.load(f).get("notify") or None
        elif os.path.isfile(CLOUD_ENC):
            cfg = _decrypt_cloud_notify()
    except (OSError, ValueError) as e:
        print("读取加密推送配置失败:", type(e).__name__, e)
    if not cfg:
        try:
            with open(_ASSET_CONFIG, encoding="utf-8") as f:
                cfg = json.load(f).get("notify") or {}
        except (OSError, ValueError):
            cfg = {}
    # 2026-09-14 修复：密钥迁移/换机器时可能先读到回退段（密钥已清空）。
    # 空密钥配置不缓存 —— cloud_config.json 迁移完成后无需重启守护即可恢复推送。
    has_key = any(cfg.get(k) for k in ("wecom_key", "pushplus_token", "serverchan_key"))
    if has_key:
        _NOTIFY_CACHE["cfg"] = cfg
    return cfg


def _opener():
    """统一代理策略（2026-09-23）：优先走本地代理隧道（绕过安全软件拦截），
    否则直连并禁用系统代理（避免代理软件未运行时 WinError 10061）。"""
    proxy = os.environ.get("COS_PROXY")
    if proxy:
        return urllib.request.build_opener(urllib.request.ProxyHandler({"https": proxy, "http": proxy}))
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _split_utf8(text, limit=WECOM_TEXT_LIMIT):
    """按 UTF-8 字节数切块（尽量在整行边界断开，超长单行才按字符切），
    保证单条不超企业微信长度限制，且每片可从独立行开始读。"""
    if len(text.encode("utf-8")) <= limit:
        return [text]
    chunks, cur = [], ""
    lines = text.split("\n")

    def flush():
        nonlocal cur
        if cur:
            chunks.append(cur)
            cur = ""

    def split_long_line(line):
        # 单行超限：退化为字符级切块（行内无换行）
        seg, nb = "", 0
        for ch in line:
            b = len(ch.encode("utf-8"))
            if nb + b > limit and seg:
                chunks.append(seg)
                seg, nb = "", 0
            seg += ch
            nb += b
        if seg:
            chunks.append(seg)

    for line in lines:
        cand = (cur + "\n" + line) if cur else line
        if len(cand.encode("utf-8")) <= limit:
            cur = cand
            continue
        flush()
        if len(line.encode("utf-8")) > limit:
            split_long_line(line)
        else:
            cur = line
    flush()
    return chunks or [text]


def push_wecom(title, content, cfg, opener=None):
    """企业微信群机器人直推。返回是否至少成功发送一条。"""
    key = (cfg.get("wecom_key") or "").strip()
    if not key:
        return False
    base = (cfg.get("wecom_url") or WECOM_BASE).rstrip("/")
    url = "%s?key=%s" % (base, urllib.parse.quote(key, safe=""))
    opener = opener or _opener()
    text = content if not title else "%s\n%s" % (title, content)
    chunks = _split_utf8(text)
    sent = False
    for i, chunk in enumerate(chunks):
        body = json.dumps({"msgtype": "text", "text": {"content": chunk}},
                          ensure_ascii=False).encode("utf-8")
        ok = False
        for attempt in range(3):
            try:
                req = urllib.request.Request(url, data=body, headers=PUSH_HEADERS,
                                             method="POST")
                with opener.open(req, timeout=10) as r:
                    resp = json.loads(r.read().decode("utf-8"))
                errcode = resp.get("errcode")
                ok = errcode in (0, "0")
                errmsg = resp.get("errmsg", "")
            except Exception as e:  # noqa: BLE001
                ok, errmsg = False, "%s: %s" % (type(e).__name__, e)
            if ok:
                break
            print("企微机器人 通知失败:%s(%d/%d) 第%d次" % (
                errmsg, i + 1, len(chunks), attempt + 1))
            if attempt < 2:
                # 45009=群机器人限频(20条/分钟)，睡足一个窗口再重试
                time.sleep(65 if "45009" in str(errmsg) or "Too many requests" in str(errmsg) else 3)
        print("企微机器人 通知%s(%d/%d)" % (
            "成功" if ok else "失败", i + 1, len(chunks)))
        sent = sent or ok
        if len(chunks) > 1:
            time.sleep(1.0)  # 多分片时降速，避免触发群机器人限频(20条/分钟)
    return sent


def _push_pushplus(title, content, cfg, opener=None):
    """pushplus 公众号渠道（兜底）。"""
    token = (cfg.get("pushplus_token") or "").strip()
    if not token:
        return False
    opener = opener or _opener()
    try:
        req = urllib.request.Request(
            cfg.get("pushplus_url", _PUSHPLUS),
            data=json.dumps({"token": token, "title": title, "content": content,
                             "template": "txt"}).encode("utf-8"),
            headers=PUSH_HEADERS, method="POST")
        with opener.open(req, timeout=10) as r:
            ok = json.loads(r.read().decode("utf-8")).get("code") in (200, "200")
        print("pushplus 通知 %s" % ("成功" if ok else "返回失败"))
        return ok
    except Exception as e:  # noqa: BLE001
        print("pushplus 通知失败:", type(e).__name__, e)
        return False


def _push_serverchan(title, content, cfg, opener=None):
    """Server酱 公众号渠道（兜底）。"""
    key = (cfg.get("serverchan_key") or "").strip()
    if not key:
        return False
    opener = opener or _opener()
    try:
        url = ("%s/%s.send?title=%s&desp=%s" % (
            cfg.get("serverchan_url", _SERVERCHAN), key,
            urllib.parse.quote(title), urllib.parse.quote(content)))
        with opener.open(url, timeout=10) as r:
            ok = json.loads(r.read().decode("utf-8")).get("code") == 0
        print("serverchan 通知 %s" % ("成功" if ok else "返回失败"))
        return ok
    except Exception as e:  # noqa: BLE001
        print("serverchan 通知失败:", type(e).__name__, e)
        return False


# ── ★ QQ 邮箱通道（2026-09-22 用户方案C：文件旁路 COS）───────────────────────
#
# ## 为什么需要它
# 企业微信被屏蔽后，**图片 / 文件没有合规的替代通道**：
#   - pushplus / serverchan：纯文本，**没有文件上传接口**
#   - 个人 QQ 第三方机器人（NapCat / go-cqhttp）：违反腾讯协议，**有封号风险**
#     —— 用户刚被微信教训过一次，不该再赌一个
#   - QQ 群官方机器人：需申请且腾讯近年持续收紧，附件能力不稳
#
# **QQ 邮箱走 SMTP，是唯一合规且支持附件**的旁路：
# 附件由**邮件服务器**承载，**不占我们的 COS**，也不消耗手机流量。
#
# ## 配置（app_config.json 的 notify 段）
#   qqmail_user  发件邮箱（如 123456@qq.com）
#   qqmail_auth  **授权码**（不是登录密码！在 QQ邮箱→设置→账户→SMTP 里生成）
#   qqmail_to    收件邮箱（可逗号分隔多个；缺省=发件人自己）
#
# ⚠️ 用授权码而非密码：QQ 邮箱 SMTP 只认授权码，且密码泄露风险高。
QQMAIL_HOST = "smtp.qq.com"
QQMAIL_PORT_SSL = 465


def qqmail_ready(cfg=None) -> bool:
    """是否配置了 QQ 邮箱（缺 user/auth 即视为未启用，静默跳过）。"""
    c = cfg or {}
    return bool((c.get("qqmail_user") or "").strip() and
                (c.get("qqmail_auth") or "").strip())


def _push_qqmail(title, content, cfg, attachments=None, html=False):
    """QQ 邮箱发送（SMTP_SSL 465）。

    @param attachments 本地文件路径列表 —— **这是它相对 pushplus/serverchan
                       的唯一关键优势：能带附件**（附件走邮件服务器，不占 COS）。
    @return 是否成功（失败打印原因，不抛异常）
    """
    # 2026-09-27 修正：附件屏蔽开关只该屏蔽【附件】，不该连带把纯文本邮件也掐掉。
    # 此前只要 data/_no_attach.flag 存在，QQ邮箱整条通道（含纯文本兜底）都不可用。
    if attachments and attach_disabled():
        print("[附件已屏蔽] 跳过 QQ邮箱附件（_no_attach.flag），仅发正文")
        attachments = None
    user = (cfg.get("qqmail_user") or "").strip()
    auth = (cfg.get("qqmail_auth") or "").strip()
    to = (cfg.get("qqmail_to") or user).strip()
    if not (user and auth and to):
        print("QQ邮箱未配置（notify.qqmail_user / qqmail_auth），跳过")
        return False
    try:
        import smtplib
        from email.header import Header
        from email.mime.application import MIMEApplication
        from email.mime.multipart import MIMEMultipart
        from email.mime.text import MIMEText
        from email.utils import formataddr, formatdate

        msg = MIMEMultipart()
        msg["Subject"] = Header(str(title)[:120], "utf-8")
        msg["From"] = formataddr(("StockAnalysis", user))
        msg["To"] = to
        msg["Date"] = formatdate(localtime=True)
        msg.attach(MIMEText(str(content or ""), ("html" if html else "plain"), "utf-8"))
        for p in (attachments or []):
            if not p or not os.path.isfile(p):
                continue
            with open(p, "rb") as f:
                part = MIMEApplication(f.read())
            # 中文文件名要用 RFC2231 形式，否则收件端显示乱码
            part.add_header("Content-Disposition", "attachment",
                            filename=("utf-8", "", os.path.basename(p)))
            msg.attach(part)
        with smtplib.SMTP_SSL(QQMAIL_HOST, QQMAIL_PORT_SSL, timeout=25) as s:
            s.login(user, auth)
            s.sendmail(user, [x.strip() for x in to.split(",") if x.strip()],
                       msg.as_string())
        return True
    except Exception as e:  # noqa: BLE001
        print("QQ邮箱发送失败: %s: %s" % (type(e).__name__, e))
        return False


# ── 推送时间门控（Task1 2026-10-24；2026-10-26 按用户要求收紧）──────────
# 允许窗口：08:00~17:00（交易日）。静默窗口：17:00~次日 08:00 **一律不推**
# （含盘中突发/重大新闻），唯一例外 = 调试模式 PUSH_DEBUG=1。
# 入口统一闸：push() / push_email_mirror() / flush_pending() 三处共用，
# 所以夜间排队消息也会被拦、次日 08:00 后由 flush_pending 补发。
PUSH_WINDOW_START = (8, 0)    # 08:00
PUSH_WINDOW_END = (17, 0)     # 17:00（收盘后不再推）
PUSH_QUIET_START = (17, 0)    # 静默窗口起点
PUSH_QUIET_END = (8, 0)       # 静默窗口终点
_MAJOR_NEWS_KW = ["利好", "利空", "加息", "降息", "降准", "战争", "关税", "崩盘", "暴涨",
                  "暴跌", "重大", "突发", "制裁", "违约", "熔断", "地震", "海啸", "疫情",
                  "非农", "决议", "黑天鹅", "停摆", "紧急", "警报", "停火", "开战"]


def _in_quiet_window(now=None):
    """17:00~次日 08:00（含跨零点）。"""
    now = now or _dt.datetime.now()
    hm = now.hour * 60 + now.minute
    return hm >= PUSH_QUIET_START[0] * 60 or hm < PUSH_QUIET_END[0] * 60


def _push_in_window(now=None):
    now = now or _dt.datetime.now()
    if now.weekday() >= 5:          # 周末不推送例行消息
        return False
    hm = now.hour * 60 + now.minute
    return PUSH_WINDOW_START[0] * 60 <= hm < PUSH_WINDOW_END[0] * 60


def _is_major_news(title, content):
    """保留给调试/诊断用：判断内容是否含重大关键词（不再用于突破静默窗口）。"""
    t = "%s %s" % (title or "", content or "")
    return any(k in t for k in _MAJOR_NEWS_KW)


def push_gate_ok(title, content, force=False):
    """返回 (allowed, reason)。

    2026-11-06 用户口径：收盘后 17:00~08:00 不推例行消息；重大新闻例外放行，
    但标题含「做T/计划/区间/持仓/日志/监控」的一律不放行。调试 PUSH_DEBUG=1 放行。
    """
    if force:
        return True, "force"
    if os.environ.get("PUSH_DEBUG") == "1":
        return True, "debug"
    if _in_quiet_window():
        if _is_major_news(title, content) and not any(k in (title or "") for k in ("\u505aT", "\u8ba1\u5212", "\u533a\u95f4", "\u6301\u4ed3", "\u65e5\u5fd7", "\u76d1\u63a7")):
            return True, "major_news"
        return False, "quiet_17to08"
    if _push_in_window():
        return True, "in_window"
    return False, "gated_offhour"


def push_html_mail(title, html, cfg=None, attachments=None):
    """Send a full HTML mail (tables / charts) via the QQ SMTP mirror."""
    cfg = cfg or load_notify_cfg() or {}
    if not qqmail_ready(cfg):
        return False
    _ok, _reason = push_gate_ok(title, html)
    if not _ok:
        print("[推送门控] 跳过非交易时段 HTML 邮件: %s | %s" % (title, _reason))
        return False
    try:
        return _push_qqmail(title, html, cfg, attachments=attachments, html=True)
    except Exception as e:
        print("HTML mail failed:", type(e).__name__, e)
        return False


def tplan_time_ok(now=None):
    """Trading-plan pushes are only allowed 08:30-15:30 on weekdays."""
    now = now or _dt.datetime.now()
    if now.weekday() >= 5:
        return False
    hm = now.hour * 60 + now.minute
    return 8 * 60 + 30 <= hm <= 15 * 60 + 30


def parts_to_html(title, parts, paths=None):
    """Render digest parts as a complete HTML mail body (header/rows stay a table)."""
    import html as _html
    e = _html.escape
    buf = ['<html><body style="font-family:Consolas,Microsoft YaHei,sans-serif;font-size:13px">']
    buf.append('<h2>' + e(str(title or '')) + '</h2>')
    for p in parts or []:
        if not isinstance(p, dict):
            continue
        buf.append('<h3>' + e(str(p.get('title') or '')) + '</h3>')
        hdr = p.get('header') or []
        raw_rows = p.get('table_rows') or p.get('rows') or []
        rows = raw_rows if isinstance(raw_rows, list) else []
        if hdr and rows:
            buf.append('<table border="1" cellspacing="0" cellpadding="4" style="border-collapse:collapse">')
            buf.append('<tr>' + ''.join('<th>' + e(str(x)) + '</th>' for x in hdr) + '</tr>')
            for r in rows:
                buf.append('<tr>' + ''.join('<td>' + e(str(x)) + '</td>' for x in r) + '</tr>')
            buf.append('</table>')
        body = str(p.get('body') or '')
        if body:
            buf.append('<pre style="white-space:pre-wrap">' + e(body) + '</pre>')
    buf.append("<h3>Charts (inline)</h3>")
    for p in parts or []:
        if not isinstance(p, dict):
            continue
        for f in (p.get("paths") or []):
            if not isinstance(f, str) or not f.lower().endswith((".png", ".jpg", ".jpeg")):
                continue
            if not os.path.isfile(f):
                continue
            try:
                import base64
                raw = base64.b64encode(open(f, "rb").read()).decode("ascii")
                mime = "image/jpeg" if f.lower().endswith((".jpg", ".jpeg")) else "image/png"
                buf.append('<div><img style="max-width:900px;height:auto" src="data:' + mime + ';base64,' + raw + '"></div>')
            except OSError:
                pass
    if paths:
        buf.append('<p>Attachments: ' + e(', '.join(os.path.basename(str(x)) for x in paths)) + '</p>')
    buf.append('</body></html>')
    return '\n'.join(buf)


def push_email_mirror(title, content, file_path=None, cfg=None):
    """把已推送的选股/复盘文本同步进 QQ 邮箱正文（2026-09-27 用户需求）。

    仅当 notify.qqmail 已配置才生效；失败时静默（不影响主推送链路）。
    file_path 非空则以附件发出（xlsx/zip/png 均可）—— 与「直接推送原生 xlsx 表格」
    的需求配套。附件被 _no_attach.flag 屏蔽时仍保证纯文本正文送达（_push_qqmail 内已处理）。
    """
    cfg = cfg or load_notify_cfg() or {}
    if not qqmail_ready(cfg):
        return False
    # 推送时间门控（Task1）：非交易时段例行消息不进 QQ 邮箱
    _ok, _reason = push_gate_ok(title, content)
    if not _ok:
        print("[推送门控] 跳过非交易时段 QQ邮箱镜像: %s | %s" % (title, _reason))
        return False
    try:
        return _push_qqmail(title, content, cfg,
                            attachments=[file_path] if file_path else None)
    except Exception as e:  # noqa: BLE001
        print("QQ邮箱镜像失败(不影响主推送):", type(e).__name__, e)
        return False


def send_file_mail(file_path, cfg, title=None, body=None):
    """把单个文件以邮件附件发出（文件旁路 COS 的入口）。

    与 `send_file`（企微）是并列关系：企微可用走企微，企微被屏蔽、
    而你又需要把文件留档/发给自己时，走这里。
    body：邮件正文（图片/文件随附的文本说明，如大盘四指数强弱结论）。
    """
    # 2026-11-06 用户口径：非交易时段不再发「盘外选股」文件/截图。
    _t = title or os.path.basename(str(file_path or ""))
    if "盘外选股" in _t or "盘外选股" in os.path.basename(str(file_path or "")):
        _ok, _why = push_gate_ok(_t, "")
        if not _ok:
            print("[推送门控] 跳过非交易时段盘外选股文件: %s | %s" % (_t, _why))
            return False
    if not qqmail_ready(cfg) or not os.path.isfile(file_path):
        return False
    name = os.path.basename(file_path)
    kb = os.path.getsize(file_path) / 1024.0
    content = "附件：%s（%.1f KB）" % (name, kb)
    if body:
        content += "\n\n" + body
    return _push_qqmail(
        title or "StockAnalysis 文件 · %s" % name,
        content, cfg, attachments=[file_path])


def send_image(png_path, cfg, body=None, title=None):
    """发送图片（企微信群机器人 image 消息；2026-09-27 起**优先走 QQ 群机器人**）。

    body：随图发送的文本内容（仅 QQ邮箱兜底通道会写入邮件正文；企微/QQ群为纯 image 消息）。
    2026-09-29 用户要求：图片推到 QQ邮箱时要同时粘贴文本说明（与微信群正文同源）。

    返回是否成功。图片必须 ≤2MB、jpg/png。

    ★ 2026-09-27：用户选型接 QQ 群官方机器人（合规），故先尝试 QQ 机器人上传
    （file_type=1 图片），成功即返回；未配置/失败再回落原有企微逻辑。

    ★ 2026-09-29 修（重要）：此前「企微屏蔽 → 直接 return False」，而 QQ 机器人
    三密钥从未配置 → **两路皆断**，大盘四指数图在 08:00/09:00/09:20/11:31/收盘
    各时段都生成成功（3060x1620）却恒推不出去，日志只有
    「大盘图未推送（渠道不支持 / 未配置企微机器人）」。
    现改为三段式：① QQ群机器人 → ② 企微机器人 → ③ **QQ邮箱附件兜底**。
    因 QQ 邮箱 SMTP 是**唯一合规且支持附件**的通道（pushplus/serverchan 都无附件能力），
    只要 qqmail 配好，图片必定送达；三路全无才返回 False。

    ★ 2026-11-06：非交易时段「盘外选股」图片一律不发（远程 push.round 调试
    曾导致 22:21 发出「图片 · 盘外选股_*.png」）。这类选股表格已改为邮件正文。
    """
    _t = title or os.path.basename(str(png_path or ""))
    if "盘外选股" in _t or "盘外选股" in os.path.basename(str(png_path or "")):
        _ok, _why = push_gate_ok(_t, "")
        if not _ok:
            print("[推送门控] 跳过非交易时段盘外选股图片: %s | %s" % (_t, _why))
            return False
    # ① QQ 群机器人（合规通道，用户 2026-09-27 选型）
    if qqbot_ready(cfg) and os.path.isfile(png_path) and not attach_disabled():
        try:
            ok = False
            for g in [x.strip() for x in (cfg.get("qqbot_group_openid") or "").split(",") if x.strip()]:
                info = _qqbot_upload_file(g, cfg, png_path, 1)
                fi = info.get("file_info") or info.get("FileInfo")
                if not fi:
                    continue
                _qqbot_post("/v2/groups/%s/messages" % g, cfg,
                            {"content": "", "msg_type": 7, "media": {"file_info": fi}})
                ok = True
            if ok:
                print("QQ群机器人图片已发送: %s" % os.path.basename(png_path))
                return True
        except Exception as e:  # noqa: BLE001
            print("QQ群机器人发图失败: %s: %s" % (type(e).__name__, e))
    if attach_disabled():
        print("[附件已屏蔽] 跳过图片推送（_no_attach.flag）")
        return False
    # ② 企微机器人（历史通道）。屏蔽/未配置时**不再直接 return**，继续往下走 ③ 邮箱兜底。
    #    2026-09-29 修：企微屏蔽(no_wecom.flag) + QQ机器人三密钥从未配置 → 两路皆断，
    #    大盘四指数图在 08:00/09:00/09:20/11:31/收盘 都生成成功，却恒被判
    #    "大盘图未推送（渠道不支持 / 未配置企微机器人）"。
    if wecom_disabled(cfg):
        _warn_once("image", "企业微信已屏蔽，图片改走 QQ邮箱附件兜底")
    else:
        key = (cfg.get("wecom_key") or "").strip()
        if not key:
            print("未配置 wecom_key，图片改走 QQ邮箱附件兜底")
        elif not os.path.isfile(png_path):
            print("图片文件不存在：%s" % png_path)
        else:
            raw = open(png_path, "rb").read()
            if len(raw) > WECOM_IMAGE_LIMIT:
                print("图片 %.1f MB 超过 2MB 企微限制，改走 QQ邮箱附件兜底"
                      % (len(raw) / 1024 / 1024))
            else:
                base = os.path.basename(png_path)
                b64 = base64.b64encode(raw).decode()
                md5 = hashlib.md5(raw).hexdigest()
                opener = _opener()
                wbase = (cfg.get("wecom_url") or WECOM_BASE).rstrip("/")
                url = "%s?key=%s" % (wbase, urllib.parse.quote(key, safe=""))
                body = json.dumps({"msgtype": "image", "image": {"base64": b64, "md5": md5}},
                                  ensure_ascii=False).encode("utf-8")
                try:
                    req = urllib.request.Request(url, data=body,
                                                 headers=PUSH_HEADERS, method="POST")
                    with opener.open(req, timeout=20) as r:
                        resp = json.loads(r.read().decode("utf-8"))
                    ok = resp.get("errcode") in (0, "0")
                    print("企微机器人 图片(%s) %s" % (
                        base, "成功" if ok else "失败:%s" % resp.get("errmsg")))
                    if ok:
                        return True
                except Exception as e:  # noqa: BLE001
                    print("企微机器人 图片发送失败:", type(e).__name__, e)
    # ③ QQ 邮箱附件兜底：企微屏蔽 + QQ机器人未配置时，唯一合规且支持附件的可用通道
    #    （附件走邮件服务器，不占 COS、不耗手机流量）。
    if qqmail_ready(cfg) and os.path.isfile(png_path) and not attach_disabled():
        try:
            if send_file_mail(png_path, cfg,
                              title=title or "📊 图片 · %s" % os.path.basename(png_path),
                              body=body):
                print("QQ邮箱 图片附件已发送: %s" % os.path.basename(png_path))
                return True
        except Exception as e:  # noqa: BLE001
            print("QQ邮箱 图片附件失败: %s: %s" % (type(e).__name__, e))
    return False


def send_file(file_path, cfg):
    """发送文件（企微 file 消息；2026-09-27 起**优先走 QQ 群机器人** file_type=4）。

    ★ xlsx/zip/csv 等表格文件：QQ 机器人上传后以富媒体消息发出，
      群成员可直接下载 —— 这是用户 2026-09-27「选股结果+表格文件推到 QQ」的落地路径。
    """
    if qqbot_ready(cfg) and os.path.isfile(file_path) and not attach_disabled():
        try:
            ok = False
            for g in [x.strip() for x in (cfg.get("qqbot_group_openid") or "").split(",") if x.strip()]:
                info = _qqbot_upload_file(g, cfg, file_path, 4)
                fi = info.get("file_info") or info.get("FileInfo")
                if not fi:
                    continue
                _qqbot_post("/v2/groups/%s/messages" % g, cfg,
                            {"content": "", "msg_type": 7, "media": {"file_info": fi}})
                ok = True
            if ok:
                print("QQ群机器人文件已发送: %s" % os.path.basename(file_path))
                return True
        except Exception as e:  # noqa: BLE001
            print("QQ群机器人发文件失败: %s: %s" % (type(e).__name__, e))
    return _send_file_wecom(file_path, cfg)


def _send_file_wecom(file_path, cfg):
    """发送文件（仅企业微信群机器人 file 消息，pushplus/serverchan 不支持）。

    流程：① 用 webhook key 上传「临时素材」换 media_id
    （`/cgi-bin/webhook/upload_media?key=..&type=file`，multipart/form-data）
    → ② 以 `msgtype=file` 发出。文件需 5B~20MB。

    返回是否成功。CSV/Excel 等原始表格文件经此推送后，微信里可直接下载。

    ★ 2026-09-22：企业微信屏蔽期间直接返回 False（**文件只有企微机器人支持**）。
    """
    if attach_disabled():
        print("[附件已屏蔽] 跳过文件推送（_no_attach.flag）")
        return False
    if wecom_disabled(cfg):
        _warn_once("file", "企业微信已屏蔽，跳过文件推送")
        return False
    key = (cfg.get("wecom_key") or "").strip()
    if not key:
        print("未配置 wecom_key，跳过文件推送（文件仅企微机器人支持）")
        return False
    if not os.path.isfile(file_path):
        print("文件不存在：%s" % file_path)
        return False
    size = os.path.getsize(file_path)
    if not (WECOM_FILE_MIN <= size <= WECOM_FILE_MAX):
        print("文件 %.1f KB 不在企微 file 消息允许区间(5B~20MB)" % (size / 1024.0))
        return False
    opener = _opener()
    base = (cfg.get("wecom_url") or WECOM_BASE).rstrip("/")
    upload_url = base.replace("/webhook/send", "/webhook/upload_media")
    if "/upload_media" not in upload_url:
        upload_url = _WECOM_MEDIA
    upload_url += "?key=%s&type=file" % urllib.parse.quote(key, safe="")
    fname = os.path.basename(file_path)
    boundary = "----StockAnalysis%s" % hashlib.md5(
        ("%s%d" % (fname, time.time())).encode("utf-8")).hexdigest()[:16]
    with open(file_path, "rb") as f:
        raw = f.read()
    body = b"".join([
        ("--%s\r\n" % boundary).encode("utf-8"),
        ('Content-Disposition: form-data; name="media"; filename="%s"\r\n'
         % fname).encode("utf-8"),
        b"Content-Type: application/octet-stream\r\n\r\n",
        raw,
        ("\r\n--%s--\r\n" % boundary).encode("utf-8"),
    ])
    media_id = None
    try:
        req = urllib.request.Request(
            upload_url, data=body, method="POST",
            headers={"User-Agent": "Mozilla/5.0",
                     "Content-Type": "multipart/form-data; boundary=%s" % boundary})
        with opener.open(req, timeout=60) as r:
            resp = json.loads(r.read().decode("utf-8"))
        if resp.get("errcode") in (0, "0") and resp.get("media_id"):
            media_id = resp["media_id"]
        else:
            print("企微素材上传失败: %s" % resp.get("errmsg"))
            return False
    except Exception as e:  # noqa: BLE001
        print("企微素材上传异常:", type(e).__name__, e)
        return False
    url = "%s?key=%s" % (base, urllib.parse.quote(key, safe=""))
    payload = json.dumps({"msgtype": "file", "file": {"media_id": media_id}},
                         ensure_ascii=False).encode("utf-8")
    try:
        req = urllib.request.Request(url, data=payload, headers=PUSH_HEADERS, method="POST")
        with opener.open(req, timeout=30) as r:
            resp = json.loads(r.read().decode("utf-8"))
            ok = resp.get("errcode") in (0, "0")
        print("企微机器人 文件(%s) %s" % (
            fname, "成功" if ok else "失败:%s" % resp.get("errmsg")))
        return ok
    except Exception as e:  # noqa: BLE001
        print("企微机器人 文件发送失败:", type(e).__name__, e)
        return False


def relay_push(title, content, cfg, kind="notice", payload=None, force=False):
    """P3：并联「PC → APK 中继箱」通道（best-effort，绝不影响企微结果）。

    企业微信把消息推给**人**，中继箱把消息推给**APK 本身** —— 两者职责不同，
    故并联而非替换（见 docs/桥接中继设计.md §6.2）。
    缺 COS 配置 / relay 模块不可用 / 无已登记设备时静默跳过，绝不抛异常。

    @param payload 结构化附加数据。APK 端**优先读它**：选股结果应传
                   {"list": [{"code","name","price","pct","reason"}, ...]}，
                   这样 APK 的「股票」Tab 能逐条建卡片，而不是去猜正文格式。
    @param force   True = 用户主动交互（远程对话回复），不受 17:00~08:00 静默限制。
    """
    if not force and os.environ.get("PUSH_DEBUG") != "1" and _in_quiet_window():
        print("[推送门控] 静默窗口(17:00~08:00) 跳过中继推送: %s" % title)
        return 0
    try:
        root = ROOT
        rp_dir = os.path.join(root, "AutoQuant", "ui")
        if os.path.isdir(rp_dir) and rp_dir not in sys.path:
            sys.path.insert(0, rp_dir)
        import relay_push as _rp  # 延迟导入：无 COS 依赖时不影响企微推送
        n = int(_rp.push(title, content, kind=kind, payload=payload) or 0)
        # ⚠️ 判据必须是**投递数 > 0**，不能靠"有没有抛异常" ——
        #    `relay_push.push` 内部把异常吞掉（print 后 return 0），
        #    所以 try 根本捕获不到。第一版写成 True 会**把失败记成成功**，
        #    反而让这个诊断机制失去意义（实测已踩到）。
        _record_relay(n > 0, n,
                      "" if n > 0 else "delivered=0（中继不可用或无已登记设备）")
        return n
    except Exception as e:  # noqa: BLE001
        print("中继推送跳过:", type(e).__name__, e)
        _record_relay(False, 0, repr(e))
        return 0


def _record_relay(ok: bool, delivered: int, err: str) -> None:
    """把**中继通道健康状态**落盘（2026-09-23 新增）。

    ## 为什么必须记录

    `relay_push` 是 best-effort：失败**静默返回 0**，而且 `push()` 的返回值
    （写进 `push_record.ok`）**只反映微信通道**，不含中继。后果是：
    微信推到 → `ok=1` → 看着"推送成功"，但 **APK 一条都没收到**，
    且没有任何地方能看出中继挂了 —— 用户反馈"只推到 plus+、没到 APK"
    时无从下手（本次排查就是靠手工实测才发现）。

    这里把最近一次结果落盘到 `records/_relay_status.json`，
    并保留连续失败计数，便于一眼判断"是不是中继这条腿断了"。
    """
    try:
        path = os.path.join(_ROOT, "smalltools", "records", "_relay_status.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        prev = {}
        if os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    prev = json.load(fh) or {}
            except Exception:  # noqa: BLE001
                prev = {}
        fails = int(prev.get("consecutive_failures") or 0)
        fails = 0 if ok else fails + 1
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({
                "last_ok": ok, "last_delivered": delivered, "last_error": err[:400],
                "consecutive_failures": fails,
                "last_time": _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "hint": ("正常" if ok else
                         "中继不可用：若错误含 CERTIFICATE_VERIFY_FAILED，"
                         "属本机 TLS 被改签（企业代理/安全软件），"
                         "可设环境变量 COS_INSECURE_TLS=1；"
                         "若为 403/404，多为代理拦截或密钥权限。"
                         "注意：微信通道可能同时是成功的，故 push_record.ok 看不出问题。"),
            }, fh, ensure_ascii=False, indent=1)
    except Exception:  # noqa: BLE001
        pass


# ── ★ QQ 群官方机器人（2026-09-27 用户选型：合规优先）────────────────────
#
# ## 为什么是它
# 用户要求推到 QQ，且**不愿走第三方协议破解**（NapCat / go-cqhttp 违反腾讯
# 用户协议、有封号风险 —— 微信已被封过一次）。故走**腾讯开放平台 QQ 机器人
# 官方 API**，合规、不封号。
#
# ## 局限（选型前已知）
#   · 只支持**群**，不支持给 QQ 号码私聊
#   · 需先申请资质/创建机器人，并拿到群的 group_openid
#   · 主动消息需机器人具备「主动消息」权限；附件走 /files 上传，能力弱于邮件
#
# ## 配置（AutoQuant/cloud_config.json 的 notify 段）
#   qqbot_appid         机器人 AppID（开放平台创建后获得）
#   qqbot_secret        机器人 AppSecret（**不要提交到仓库**）
#   qqbot_group_openid  目标群 openid（逗号分隔可多群）
#                       获取方式：机器人被拉进群后，平台事件推送里带 group_openid；
#                       也可在开放平台「机器人-群管理」处查看。
#
# 官方文档：https://bot.q.qq.com/wiki/develop/api-v2/
QQBOT_TOKEN_URL = "https://bots.qq.com/app/getAppAccessToken"
QQBOT_API = "https://api.s.qq.com"
_QQBOT_TOKEN = {"token": "", "exp": 0.0}


def qqbot_ready(cfg=None) -> bool:
    """是否配置了 QQ 群机器人（缺 appid/secret/群openid 即视为未启用，静默跳过）。"""
    c = cfg or {}
    return bool((c.get("qqbot_appid") or "").strip()
                and (c.get("qqbot_secret") or "").strip()
                and (c.get("qqbot_group_openid") or "").strip())


def _qqbot_token(cfg):
    """取/续 access_token（内存缓存，提前 60s 续期）。失败返回 ''。"""
    import time as _t
    now = _t.time()
    if _QQBOT_TOKEN["token"] and _QQBOT_TOKEN["exp"] - now > 60:
        return _QQBOT_TOKEN["token"]
    body = json.dumps({
        "appId": (cfg.get("qqbot_appid") or "").strip(),
        "clientSecret": (cfg.get("qqbot_secret") or "").strip(),
    }).encode("utf-8")
    req = urllib.request.Request(QQBOT_TOKEN_URL, data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as r:
        d = json.loads(r.read().decode("utf-8") or "{}")
    tok = (d.get("access_token") or "").strip()
    try:
        exp = float(d.get("expires_in") or 7200)
    except (TypeError, ValueError):
        exp = 7200.0
    if tok:
        _QQBOT_TOKEN["token"] = tok
        _QQBOT_TOKEN["exp"] = now + exp
    return tok


def _qqbot_post(path, cfg, payload, timeout=20):
    """调 QQ 机器人 API（JSON）。失败抛异常由调用方兜住。"""
    tok = _qqbot_token(cfg)
    if not tok:
        raise RuntimeError("QQ机器人 token 获取失败")
    req = urllib.request.Request(
        QQBOT_API + path, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "Authorization": "QQBot " + tok,
                 "X-Union-Appid": (cfg.get("qqbot_appid") or "").strip()})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8") or "{}")


def _qqbot_upload_file(openid, cfg, file_path, file_type=4):
    """上传群文件/图片，返回 file_info（用于 msg_type=7 富媒体消息）。

    file_type: 1=图片 2=视频 3=音频 4=文件
    """
    tok = _qqbot_token(cfg)
    if not tok:
        raise RuntimeError("QQ机器人 token 获取失败")
    boundary = "----SAFormBoundary%s" % int(time.time() * 1000)
    name = os.path.basename(file_path)
    with open(file_path, "rb") as f:
        data = f.read()
    parts = []
    parts.append(("--%s\r\nContent-Disposition: form-data; name=\"file_type\"\r\n\r\n%d\r\n"
                  % (boundary, file_type)).encode("utf-8"))
    parts.append(("--%s\r\nContent-Disposition: form-data; name=\"srv_send_msg\"\r\n\r\nfalse\r\n"
                  % boundary).encode("utf-8"))
    parts.append(("--%s\r\nContent-Disposition: form-data; name=\"file_data\"; filename=\"%s\"\r\n"
                  "Content-Type: application/octet-stream\r\n\r\n" % (boundary, name)
                  ).encode("utf-8"))
    parts.append(data)
    parts.append(("\r\n--%s--\r\n" % boundary).encode("utf-8"))
    body = b"".join(parts)
    req = urllib.request.Request(
        "%s/v2/groups/%s/files" % (QQBOT_API, openid), data=body,
        headers={"Content-Type": "multipart/form-data; boundary=%s" % boundary,
                 "Authorization": "QQBot " + tok,
                 "X-Union-Appid": (cfg.get("qqbot_appid") or "").strip()})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode("utf-8") or "{}")


def _push_qqbot(title, content, cfg, attachments=None):
    """推送到 QQ 群（官方机器人）。

    attachments 非空时先 /files 上传，再以 msg_type=7 富媒体消息发出；
    xlsx/zip→file_type=4，png/jpg→file_type=1。
    @return 至少一个群成功即 True
    """
    if not qqbot_ready(cfg):
        print("QQ群机器人未配置（notify.qqbot_appid / qqbot_secret / qqbot_group_openid），跳过")
        return False
    if attachments and attach_disabled():
        print("[附件已屏蔽] 跳过 QQ群机器人附件（_no_attach.flag），仅发正文")
        attachments = None
    groups = [x.strip() for x in (cfg.get("qqbot_group_openid") or "").split(",") if x.strip()]
    text = (title + "\n\n" + content) if title else content
    ok = False
    for g in groups:
        try:
            _qqbot_post("/v2/groups/%s/messages" % g, cfg,
                        {"content": text[:2000], "msg_type": 0})
            ok = True
        except Exception as e:  # noqa: BLE001
            print("QQ群机器人发消息失败(%s): %s: %s" % (g[:8], type(e).__name__, e))
        for p in (attachments or []):
            if not (p and os.path.isfile(p)):
                continue
            ext = os.path.splitext(p)[1].lower()
            ftype = 1 if ext in (".png", ".jpg", ".jpeg", ".gif") else 4
            try:
                info = _qqbot_upload_file(g, cfg, p, ftype)
                if not (info.get("file_info") or info.get("FileInfo")):
                    print("QQ群机器人上传无 file_info: %s" % str(info)[:120])
                    continue
                _qqbot_post("/v2/groups/%s/messages" % g, cfg,
                            {"content": "", "msg_type": 7,
                             "media": {"file_info": info.get("file_info") or info.get("FileInfo")}})
            except Exception as e:  # noqa: BLE001
                print("QQ群机器人上传附件失败(%s): %s: %s" % (os.path.basename(p), type(e).__name__, e))
    if ok:
        print("QQ群机器人通知 成功（%d 群）" % len(groups))
    return ok


_NOTIFY_HIST = os.path.join(_ROOT, "data", "notify_history.jsonl")
_NOTIFY_HIST_MAX = 1_000_000     # 超过 ~1MB 只保留最近 500 条
_NOTIFY_HIST_KEEP = 500


def _record_notify(title, content, kind="notice"):
    """best-effort：把本次推送摘要落盘 data/notify_history.jsonl（exe「持仓→通知」读取）。"""
    try:
        os.makedirs(os.path.dirname(_NOTIFY_HIST), exist_ok=True)
        rec = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "kind": kind or "notice",
               "title": str(title or "")[:200], "content": str(content or "")[:4000]}
        with open(_NOTIFY_HIST, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        try:
            if os.path.getsize(_NOTIFY_HIST) > _NOTIFY_HIST_MAX:
                with open(_NOTIFY_HIST, encoding="utf-8", errors="replace") as f:
                    lines = f.readlines()[-_NOTIFY_HIST_KEEP:]
                with open(_NOTIFY_HIST, "w", encoding="utf-8") as f:
                    f.writelines(lines)
        except Exception:  # noqa: BLE001
            pass
    except Exception:  # noqa: BLE001
        pass


def push(title, content, cfg, kind="notice", relay=True, payload=None,
         email_fallback=True, force=False):
    """统一微信推送入口。渠道顺序：企业微信机器人 > pushplus > serverchan。

    cfg 为 app_config.json 的 notify 段（dict）。返回是否至少一路发送成功。

    @param kind    推送类型，中继箱通道据此给 APK 分类：
                   notice / candidates(选股) / intel / signal
    @param relay   False = 只走微信通道，不写 PC→APK 中继箱
    @param payload 结构化附加数据，原样透传给中继箱（见 relay_push）
    @param email_fallback  False = 三路微信通道全失败时**不回落 QQ 邮箱、
                   也不落盘排队**（2026-11-06 用户口径：盘前合集已有 HTML
                   邮件，汇总文本再走邮箱兜底会变成第二封同标题邮件）。

    2026-09-15 加固（「无论如何都要推送」）：三通道全失败时消息**落盘排队**
    （records/_push_queue.jsonl，同 title 去重），之后任一次推送成功自动补发
    积压 —— 密钥迁移/网络抖动/企微限流期间消息不丢，恢复即送达。
    """
    # ★ 企业微信屏蔽（2026-09-22）：**只跳过企微这一路**，
    #   pushplus / serverchan 继续按原优先级回落 —— 它们是独立服务，
    #   不依赖企业微信，没有理由一起封掉（第一版误封三路，已修正）。
    # 渠道顺序：企业微信 > pushplus > serverchan > **QQ邮箱**（2026-09-22 新增）。
    # QQ 邮箱放最后：SMTP 比 webhook 慢，只作兜底；但它**能带附件**，
    # 是企微被屏蔽后唯一合规的文件通道。
    # ★ 推送时间门控（Task1 2026-10-24）：默认仅 08:00~15:30 推例行消息；
    #   夜间重大利好/利空或调试模式(PUSH_DEBUG=1)仍可推。
    _gate_ok, _gate_reason = push_gate_ok(title, content, force=force)
    if not _gate_ok:
        print("[推送门控] 跳过非交易时段例行推送: %s | %s" % (title, _gate_reason))
        return False
    # ★ 新闻屏蔽（2026-09-24）：news 类推送整条跳过（含 APK 中继箱），不落盘排队
    if news_disabled() and kind == "news":
        print("[新闻已屏蔽] 跳过 news 类推送：%s" % title)
        return False
    sent = False
    if wecom_disabled(cfg):
        _warn_once("wecom", "企业微信机器人已屏蔽，回落到 pushplus/serverchan/QQ邮箱 + APK 中继箱")
    else:
        sent = push_wecom(title, content, cfg)
    if not sent and not pushplus_disabled(cfg):
        sent = _push_pushplus(title, content, cfg)
    if not sent and not serverchan_disabled(cfg):
        sent = _push_serverchan(title, content, cfg)
    if not sent and email_fallback:
        sent = _push_qqmail(title, content, cfg)
    # ★ QQ 群官方机器人（2026-09-27 用户选型）：**并行**发送，不参与上面的兜底链。
    #   原因是兜底链里 pushplus 一旦成功，排在后面的 QQ 就永远不会触发；
    #   而用户要的是"推到 QQ"，故只要配置就绪就单独发一路（失败不影响其它通道）。
    if qqbot_ready(cfg):
        try:
            _push_qqbot(title, content, cfg)
        except Exception as e:  # noqa: BLE001
            print("QQ群机器人推送异常: %s: %s" % (type(e).__name__, e))
    if not sent and email_fallback:
        print("未配置推送(notify.wecom_key / pushplus_token / serverchan_key)或通道故障，"
              "已落盘排队待补发：\n%s\n%s" % (title, content))
        _enqueue_failed(title, content, kind, payload)
    elif not sent:
        print("[推送] 微信通道全部失败，按要求不回落 QQ邮箱 / 不排队补发：%s" % title)
    else:
        try:
            flush_pending()
        except Exception as e:  # noqa: BLE001
            print("积压补发异常:", type(e).__name__, e)
    # P3：并联中继箱。**无论企微成功与否都要写** —— 两者是互补通道，
    # 企微失败（限流/未配置）时 APK 更要能拿到消息。
    if relay:
        relay_push(title, content, cfg, kind=kind, payload=payload, force=force)
    _record_notify(title, content, kind)
    return sent


# ── 失败排队 + 自动补发（2026-09-15）────────────────────────────────────
_QUEUE_FILE = os.path.join(_ROOT, "smalltools", "records", "_push_queue.jsonl")
_QUEUE_MAX = 100  # 队列上限，防极端情况无限膨胀（超过丢最旧）


def _enqueue_failed(title, content, kind, payload=None):
    """三通道全失败的消息落盘排队（同 title 去重；队列超限丢最旧）。best-effort。"""
    try:
        os.makedirs(os.path.dirname(_QUEUE_FILE), exist_ok=True)
        pending = _read_queue()
        if any(it.get("title") == title for it in pending):
            return  # 同标题未发消息已在队列，不重复入队（守护重试会反复触发）
        pending.append({"ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                        "kind": kind, "title": title, "content": content,
                        "payload": payload})
        _write_queue(pending[-_QUEUE_MAX:])
    except Exception as e:  # noqa: BLE001
        print("排队落盘失败:", type(e).__name__, e)


def _read_queue():
    if not os.path.isfile(_QUEUE_FILE):
        return []
    with open(_QUEUE_FILE, encoding="utf-8") as f:
        items = []
        for ln in f:
            ln = ln.strip()
            if not ln:
                continue
            try:
                items.append(json.loads(ln))
            except Exception:  # noqa: BLE001
                pass  # 坏行丢弃
        return items


def _write_queue(items):
    tmp = _QUEUE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        for it in items:
            f.write(json.dumps(it, ensure_ascii=False) + "\n")
    os.replace(tmp, _QUEUE_FILE)


def flush_pending(max_n=10):
    """补发积压队列（通道恢复后由 push() 成功路径自动调用，也可手动调）。

    逐条尝试三通道，成功一条删一条；遇到仍失败立即停止（通道未恢复），
    避免空转。返回成功补发条数。
    """
    pending = _read_queue()
    if not pending:
        return 0
    cfg = load_notify_cfg()
    sent, remain = 0, list(pending)
    for it in pending[:max_n]:
        t, c = it.get("title", ""), it.get("content", "")
        # 推送时间门控（Task1）：非交易时段例行积压保留，待交易时段补发，不视为通道失败
        _gate_ok, _gate_reason = push_gate_ok(t, c)
        if not _gate_ok:
            print("[推送门控] 积压补发跳过(非交易时段): %s | %s" % (t, _gate_reason))
            continue
        ok = push_wecom(t, c, cfg) or _push_pushplus(t, c, cfg) or _push_serverchan(t, c, cfg)
        if ok:
            sent += 1
            remain.remove(it)
            time.sleep(1.0)  # 多条连发降速，避免企微群机器人限频(20条/分钟)
        else:
            break  # 通道仍不可用，剩余留队下次再试
    if sent or len(remain) != len(pending):
        _write_queue(remain)
    if sent:
        print("↩️ 已自动补发积压推送 %d 条（余 %d 条待通道恢复）" % (sent, len(remain)))
    return sent


# ═══════════ 邮件整合发送（2026-10-30）═══════════
# 约定：业务侧每个 build_xxx() 只「构建并返回内容」，一律不发送；
# 由一个流程函数把几份内容收进 list，最后调 send_mail_digest() 一次发出：
#   parts = [build_a(), build_b(), build_c()]
#   push_channel.send_mail_digest("🌅 盘前合集", parts)
def merge_parts(parts):
    """[{title, body, paths}] → (正文, 附件路径列表)；同标题+同正文只留一份，附件去重。"""
    bodies, paths, seen_t, seen_p = [], [], set(), set()
    for p in parts or []:
        if not isinstance(p, dict):
            continue
        t = (p.get("title") or "").strip()
        b = (p.get("body") or "").strip()
        if t or b:
            key = (t, b)
            if key not in seen_t:
                seen_t.add(key)
                bodies.append(("[%s]\n%s" % (t, b)) if (t and b) else (t or b))
        for f in (p.get("paths") or []):
            if f and os.path.isfile(f) and f not in seen_p:
                seen_p.add(f)
                paths.append(f)
    return "\n\n".join(bodies), paths


_DIGEST_SENT = os.path.join(_ROOT, "data", "mail_digest_sent.json")


def send_mail_digest(title, parts, cfg=None, force=False):
    """把多份内容整合成**一封**邮件（多附件）一次发出。返回是否成功。

    2026-11-06 用户口径：同一天同一标题**只发一次**。rhythm 标记丢失、
    09:00 分支被 pre9/pre_msg 两个 flag 重复触发、或网络抖动重试，都靠这个
    幂等锁兜住；force=True 才手动补发（锁文件按天覆盖，跨日自动失效）。
    """
    body, paths = merge_parts(parts)
    if not body and not paths:
        print("[邮件整合] 无内容可发: %s" % title)
        return False
    day = _dt.datetime.now().strftime("%Y-%m-%d")
    key = day + "|" + str(title)
    if not force:
        try:
            with open(_DIGEST_SENT, encoding="utf-8") as f:
                sent = json.load(f) or {}
        except (OSError, ValueError):
            sent = {}
        if sent.get(key):
            print("[邮件整合] 今日已发过，跳过（幂等锁）：%s" % title)
            return True
    cfg = cfg or load_notify_cfg() or {}
    try:
        html_body = parts_to_html(title, parts, paths)
        ok = bool(_push_qqmail(title, html_body, cfg, attachments=paths or None, html=True))
    except Exception as e:  # noqa: BLE001
        print("[邮件整合] 发送失败 %s: %s: %s" % (title, type(e).__name__, e))
        return False
    if ok:
        try:
            os.makedirs(os.path.dirname(_DIGEST_SENT), exist_ok=True)
            # 2026-11-24 修：原来是单键覆盖 → 只记住最后一封，前面的锁丢失导致重发
            try:
                with open(_DIGEST_SENT, encoding="utf-8") as _f:
                    _old = json.load(_f)
                if not isinstance(_old, dict):
                    _old = {}
            except Exception:
                _old = {}
            _old[key] = _dt.datetime.now().isoformat(timespec="seconds")
            _tmp = _DIGEST_SENT + ".tmp"
            with open(_tmp, "w", encoding="utf-8") as f:
                json.dump(_old, f, ensure_ascii=False)
            os.replace(_tmp, _DIGEST_SENT)
        except OSError:
            pass
    names = ", ".join(os.path.basename(x) for x in paths)
    print("[邮件整合] %s → %d 字 / 附件 %d 个%s"
          % (title, len(body), len(paths), (" (" + names + ")") if names else ""))
    return ok

