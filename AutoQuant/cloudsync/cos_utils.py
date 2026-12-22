# -*- coding: utf-8 -*-
"""
腾讯云 COS 签名 V5 + 上传/下载 工具（纯标准库，无第三方依赖）
========================================================================
与 App 端 `CosSigner.kt` 算法完全一致（HMAC-SHA1），供 PC 端（AutoQuant）复用：
- cloud_download.py         下载手机上传的数据包（ZIP → data.json）用于回溯对比
- auto_cloud_pipeline.py    一键闭环：下载 → 拟合 → 生成 App 参数 → 上传回流
- cloud_upload_params.py    把拟合好的 backtest_params.json 上传回流

签名规则（官方文档 436/7778）：
    signKey      = HMAC-SHA1(SecretKey, KeyTime)
    HttpString   = Method\\n UriPathname \\n HttpParameters \\n HttpHeaders \\n
    StringToSign = "sha1\\n" + KeyTime + "\\n" + SHA1(HttpString) + "\\n"
    Signature    = HMAC-SHA1(signKey, StringToSign)

注意：UriPathname 中的 `/` 分隔符**不编码**；参数/头按 key 字典序，值做
RFC3986 编码（保留 -_.~）。

配置来源（按优先级）：
  1. AutoQuant 根目录 cloud_config.json  （推荐，与 App 的 cloud_sync 区块同构）
  2. AutoQuant/data/cloud_config.json 或 cloudsync/cloud_config.json
  3. 环境变量 COS_BUCKET / COS_REGION / COS_SECRET_ID / COS_SECRET_KEY
     / COS_PREFIX / COS_PARAMS_KEY
  4. 回退到 StockAnalysis 工程的 app/src/main/assets/data/app_config.json
     （与手机端共用同一份配置，无需重复填写）
"""
import hashlib
import hmac
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

# ── 路径解析 ──────────────────────────────────────────────────────────────
_SOURCE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if getattr(sys, "frozen", False):
    # PyInstaller onefile：cos_utils 可能被收集在归档根（顶层）或 cloudsync 包内，
    # 用 __file__ 推导会指向临时目录上层，导致读不到打包进 exe 的 cloud_config.json。
    # 直接以 _MEIPASS（解压根）作为源码根，保证配置/密钥路径解析正确。
    _SOURCE_ROOT = getattr(sys, "_MEIPASS", _SOURCE_ROOT)


def _frozen_repo_root():
    """2026-12-22：frozen 时找真实仓库根（含 core/qmt/WBO.py + data/），避免读写 exe 旁旧 data。"""
    cands = [os.environ.get("STOCKANALYSIS_ROOT", "")]
    exe_dir = os.path.dirname(os.path.abspath(sys.executable))
    cur = exe_dir
    for _ in range(7):
        cands.append(cur)
        nxt = os.path.dirname(cur)
        if nxt == cur:
            break
        cur = nxt
    cands += [r"E:\Android\StockAnalysis", r"D:\StockAnalysis"]
    for c in cands:
        if c and os.path.isfile(os.path.join(c, "core", "qmt", "WBO.py")) \
                and os.path.isdir(os.path.join(c, "data")):
            return os.path.normpath(c)
    return ""


def base_dir():
    """可写数据根目录：打包成 exe 时优先真实仓库根（与源码/守护同一份 data/），
    找不到仓库才回退 exe 所在目录。"""
    if getattr(sys, "frozen", False):
        return _frozen_repo_root() or os.path.dirname(sys.executable)
    return _SOURCE_ROOT


def data_dir():
    d = os.path.join(base_dir(), "data")
    os.makedirs(d, exist_ok=True)
    return d


def _find_stockanalysis_app_config():
    """优先按相对位置找 StockAnalysis 的 app_config.json，再试固定路径。"""
    cur = _SOURCE_ROOT
    for _ in range(4):
        p = os.path.join(cur, "app", "src", "main", "assets", "data", "app_config.json")
        if os.path.exists(p):
            return p
        cur = os.path.dirname(cur)
    for p in (r"E:/Android/work/dev/StockAnalysis/app/src/main/assets/data/app_config.json",
              r"E:\Android\work\dev\StockAnalysis\app\src\main\assets\data\app_config.json",
              r"D:/Android/work/dev/StockAnalysis/app/src/main/assets/data/app_config.json"):
        if os.path.exists(p):
            return p
    return None


def load_cloud_config():
    """按优先级读取 COS 配置，返回统一 dict。

    优先级（frozen/exe 场景）：
      1. exe 同级目录 cloud_config.json（用户可在 exe 旁放置/编辑，最优先）
      2. _SOURCE_ROOT 内打包的 cloud_config.json（源码=AutoQuant 根目录）
      3. 各候选目录的 data/cloudsync 子目录
      4. 回退 StockAnalysis 工程的 app_config.json
    """
    cfg = {}
    source = ""
    exe_dir = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else None
    candidates = []
    if exe_dir:
        candidates.append(os.path.join(exe_dir, "cloud_config.json"))
        candidates.append(os.path.join(exe_dir, "data", "cloud_config.json"))
    candidates += [
        os.path.join(_SOURCE_ROOT, "cloud_config.json"),
        os.path.join(_SOURCE_ROOT, "data", "cloud_config.json"),
        os.path.join(_SOURCE_ROOT, "cloudsync", "cloud_config.json"),
    ]
    for path in candidates:
        if os.path.exists(path):
            try:
                with open(path, encoding="utf-8-sig") as f:
                    raw = json.load(f)
                cfg = raw.get("cloud_sync") or raw
                source = path
                break
            except (OSError, ValueError):
                continue
    if not cfg:
        sa = _find_stockanalysis_app_config()
        if sa:
            try:
                with open(sa, encoding="utf-8-sig") as f:
                    cfg = (json.load(f).get("cloud_sync") or {})
                source = sa
            except (OSError, ValueError):
                pass

    # 环境变量覆盖（显式提供 COS_* 即视为启用云端同步）
    env_map = (("bucket", "COS_BUCKET"), ("region", "COS_REGION"),
               ("secret_id", "COS_SECRET_ID"), ("secret_key", "COS_SECRET_KEY"),
               ("prefix", "COS_PREFIX"), ("params_key", "COS_PARAMS_KEY"))
    env_set = False
    for k, env in env_map:
        v = os.environ.get(env)
        if v:
            cfg[k] = v
            env_set = True
    if env_set and (os.environ.get("COS_SECRET_ID") or os.environ.get("COS_SECRET_KEY")):
        cfg["enabled"] = True

    # 解密可提交的密文（cloud_config.json 的 secret_enc / 或 app_config.json 的 secret_enc）
    # 主密钥来自本地 ai_keys.properties 的 secret_master_key（不进 git）
    if cfg.get("secret_enc") and not cfg.get("secret_id"):
        mk = _load_master_key()
        if mk:
            try:
                try:
                    from util.secrets_util import decrypt_payload  # 源码模式
                except ImportError:
                    from cloudsync.secrets_util import decrypt_payload  # frozen 模式
                plain = json.loads(decrypt_payload(cfg["secret_enc"], mk))
                cfg["secret_id"] = cfg["secret_id"] or plain.get("cloud_sync.secret_id", "")
                cfg["secret_key"] = cfg["secret_key"] or plain.get("cloud_sync.secret_key", "")
            except Exception:
                pass

    return {
        "enabled": bool(cfg.get("enabled", False)),
        "bucket": cfg.get("bucket", ""),
        "region": cfg.get("region", "ap-guangzhou"),
        "secret_id": cfg.get("secret_id", ""),
        "secret_key": cfg.get("secret_key", ""),
        "prefix": cfg.get("prefix", "stockanalysis/phone"),
        "params_key": cfg.get("params_key", "stockanalysis/params/backtest_params.json"),
        "config_source": source,
    }


def _load_master_key():
    """读取本地 ai_keys.properties 的 secret_master_key（源码=AutoQuant/，exe=exe 同级）。"""
    candidates = []
    if getattr(sys, "frozen", False):
        candidates.append(os.path.join(os.path.dirname(sys.executable), "ai_keys.properties"))
    candidates.append(os.path.join(_SOURCE_ROOT, "ai_keys.properties"))
    for p in candidates:
        if os.path.exists(p):
            try:
                with open(p, encoding="utf-8-sig") as f:
                    for line in f:
                        line = line.strip()
                        if line.startswith("secret_master_key="):
                            return line.split("=", 1)[1].strip()
            except OSError:
                pass
    return ""


# ── 签名 / 请求 ───────────────────────────────────────────────────────────
def _url_encode(s, keep_slash=False):
    """RFC3986 编码：保留 -_.~；keep_slash=True 时保留 `/`（UriPathname 用）"""
    out = urllib.parse.quote(s, safe="-_.~")
    if keep_slash:
        out = out.replace("%2F", "/")
    return out


def _hmac_sha1_hex(key, data):
    return hmac.new(key.encode("utf-8"), data.encode("utf-8"), hashlib.sha1).hexdigest()


def _sha1_hex(data):
    return hashlib.sha1(data.encode("utf-8")).hexdigest()


def sign(secret_id, secret_key, method, uri_pathname,
         http_params=None, http_headers=None, start_time=None, end_time=None):
    """生成 COS 请求 Authorization 头。

    Args:
        method: "put" / "get"（小写）
        uri_pathname: 以 `/` 开头的对象路径，如 "/stockanalysis/phone_x.zip"
        http_params: URL 查询参数 dict（如 {"prefix": "..."}）
        http_headers: 请求头 dict（小写 key，必须含 "host"）
        start_time / end_time: Unix 秒；缺省取当前时间 / +600
    """
    http_params = {k.lower(): v for k, v in (http_params or {}).items()}
    http_headers = {k.lower(): v for k, v in (http_headers or {}).items()}
    if start_time is None:
        start_time = int(time.time())
    if end_time is None:
        end_time = start_time + 600
    key_time = "%d;%d" % (start_time, end_time)
    sign_key = _hmac_sha1_hex(secret_key, key_time)

    param_str = "&".join(
        "%s=%s" % (_url_encode(k), _url_encode(v))
        for k, v in sorted(http_params.items()))
    header_str = "&".join(
        "%s=%s" % (_url_encode(k), _url_encode(v))
        for k, v in sorted(http_headers.items()))
    http_string = "%s\n%s\n%s\n%s\n" % (
        method.lower(), _url_encode(uri_pathname, keep_slash=True),
        param_str, header_str)
    string_to_sign = "sha1\n%s\n%s\n" % (key_time, _sha1_hex(http_string))
    signature = _hmac_sha1_hex(sign_key, string_to_sign)

    header_list = ";".join(sorted(http_headers.keys()))
    param_list = ";".join(sorted(http_params.keys()))
    return ("q-sign-algorithm=sha1&q-ak=%s&q-sign-time=%s&q-key-time=%s"
            "&q-header-list=%s&q-url-param-list=%s&q-signature=%s" % (
                secret_id, key_time, key_time, header_list, param_list, signature))


def endpoint(host, uri_pathname, http_params=None, use_https=True):
    scheme = "https" if use_https else "http"
    query = urllib.parse.urlencode(http_params or {})
    url = "%s://%s%s" % (scheme, host, uri_pathname)
    if query:
        url += "?" + query
    return url


def request(secret_id, secret_key, bucket, region, method,
            uri_pathname, http_params=None, http_headers=None,
            body=None, timeout=60):
    """签名并发送 COS 请求，返回 (status, headers, body_bytes)。"""
    host = "%s.cos.%s.myqcloud.com" % (bucket, region)
    headers = {k.lower(): v for k, v in (http_headers or {}).items()}
    headers.setdefault("host", host)
    auth = sign(secret_id, secret_key, method, uri_pathname,
                http_params=http_params, http_headers=headers)
    url = endpoint(host, uri_pathname, http_params)
    req = urllib.request.Request(url, data=body, method=method.upper())
    req.add_header("Authorization", auth)
    for k, v in headers.items():
        req.add_header(k, v)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # 禁用系统代理，直连
    try:
        with opener.open(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()
    except urllib.error.URLError as e:
        return -1, {}, str(e).encode("utf-8")


def configured(cfg):
    return bool(cfg.get("bucket") and cfg.get("region")
                and cfg.get("secret_id") and cfg.get("secret_key"))


def require_config(cfg):
    if not configured(cfg):
        print("错误：cloud_sync 未配置。请在 AutoQuant 根目录 cloud_config.json "
              "（或环境变量 COS_*）填写 bucket/secret_id/secret_key，"
              "或通过 --bucket/--secret-id/--secret-key 传入。")
        sys.exit(2)
    if not cfg.get("enabled"):
        print("警告：cloud_sync.enabled=false（配置区块已存在，仅未启用）。继续使用已填写的密钥。")
