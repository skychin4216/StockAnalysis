# -*- coding: utf-8 -*-
"""
自动闭环流水线：COS 新数据 → 拟合 → App 参数回流
========================================================================
一次运行完成：
    1. 检查配置（cloud_config.json / 环境变量 / 回退 StockAnalysis 配置）
    2. 增量下载 COS 上新出现的 phone_*.zip（记录在 data/cloud_records/.seen.json）
    3. 若有新数据 → 自动运行 auto_fit_backtest.run_fit()（信号缓存可复用）
    4. 若拟合出通过 OOS 验证的 recommended → 基于 App 参数基准生成新参数
       （data/params/backtest_params.json 优先 → COS params_key → StockAnalysis 资产）
    5. 参数有变化则上传回流 COS params_key，手机端下次「参数同步」即生效
    6. 全程记录到 data/cloud_records/pipeline.jsonl

用法（命令行）：
    python cloudsync/auto_cloud_pipeline.py
    python cloudsync/auto_cloud_pipeline.py --max 7 --force-fit
    python cloudsync/auto_cloud_pipeline.py --skip-fit        # 只下载，不拟合

GUI：AutoQuant 启动时自动在后台线程调用 run_pipeline()，无感执行。
"""
import argparse
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import cos_utils  # noqa: E402
    import cloud_download  # noqa: E402
    import cloud_upload_params  # noqa: E402
    import build_app_params  # noqa: E402
except ImportError:  # PyInstaller frozen：收集为 cloudsync 包
    from cloudsync import cos_utils  # noqa: E402
    from cloudsync import cloud_download  # noqa: E402
    from cloudsync import cloud_upload_params  # noqa: E402
    from cloudsync import build_app_params  # noqa: E402

STATE_FILE = os.path.join(cos_utils.data_dir(), "cloud_records", ".seen.json")
LOG_FILE = os.path.join(cos_utils.data_dir(), "cloud_records", "pipeline.jsonl")
FIT_RESULT_FILE = os.path.join(cos_utils.data_dir(), "params", "last_fit.json")
PARAMS_LOCAL = os.path.join(cos_utils.data_dir(), "params", "backtest_params.json")

# 寻找手机 App 参数基准的回退路径
_STOCK_APP_PARAMS_CANDIDATES = (
    r"E:/Android/work/dev/StockAnalysis/app/src/main/assets/backtest_params.json",
    r"E:\Android\work\dev\StockAnalysis\app\src\main\assets\backtest_params.json",
    r"D:/Android/work/dev/StockAnalysis/app/src/main/assets/backtest_params.json",
)


# ── 状态管理 ──────────────────────────────────────────────────────────────
def load_seen():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return set((json.load(f).get("seen") or []))
    except (OSError, ValueError):
        return set()


def save_seen(seen):
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump({"seen": sorted(seen)}, f, ensure_ascii=False, indent=2)


def append_log(entry):
    entry = dict(entry)
    entry["ts"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def resolve_base_params(cfg):
    """返回 (params_dict, source_desc)；找不到返回 (None, "")。"""
    if os.path.exists(PARAMS_LOCAL):
        try:
            with open(PARAMS_LOCAL, encoding="utf-8-sig") as f:
                return json.load(f), PARAMS_LOCAL
        except (OSError, ValueError):
            pass
    # 尝试从 COS params_key 拉取当前线上参数
    tmp = os.path.join(cos_utils.data_dir(), "params", "_remote_params.json")
    if cfg.get("params_key") and cloud_download.download_object(cfg, cfg["params_key"], tmp):
        try:
            with open(tmp, encoding="utf-8-sig") as f:
                return json.load(f), "cos://" + cfg["params_key"]
        except (OSError, ValueError):
            pass
    # 回退到 StockAnalysis 工程内置参数
    for p in _STOCK_APP_PARAMS_CANDIDATES:
        if os.path.exists(p):
            try:
                with open(p, encoding="utf-8-sig") as f:
                    return json.load(f), p
            except (OSError, ValueError):
                continue
    return None, ""


def _params_changed(old, new):
    """仅比较 4 个周期的 default.maxHold 是否变化。"""
    if not isinstance(old, dict) or not isinstance(new, dict):
        return True
    for cn in build_app_params.PERIOD_MAP.values():
        os_ = (old.get("sell_rules") or {}).get(cn) or {}
        ns = (new.get("sell_rules") or {}).get(cn) or {}
        if os_.get("default", {}).get("maxHold") != ns.get("default", {}).get("maxHold"):
            return True
    return False


# ── 拟合（延迟导入，避免 GUI 启动变慢） ────────────────────────────────────
def _run_fit(start, end, skip_fit, refresh, capital, progress_cb, cancel=None):
    if cancel and cancel():
        raise RuntimeError("用户取消")
    if progress_cb:
        progress_cb("运行自动拟合（首次可能需构建信号缓存，耗时较长）…")
    sys.path.insert(0, cos_utils._SOURCE_ROOT)
    try:
        import auto_fit_backtest as afb
    except ImportError:
        raise RuntimeError("无法导入 auto_fit_backtest.py（项目根目录不在 sys.path）")
    return afb.run_fit(start=start, end=end, skip_fit=skip_fit,
                       refresh=refresh, capital=capital)


# ── walk-forward 回溯拟合结果 → 云端参数回流 ────────────────────────────────
def upload_wf_params(cfg=None, wf_result=None, wf_json=None,
                     dry_run=False, progress_cb=None):
    """把 walk-forward（smalltools 引擎）回溯拟合推荐参数上传回流 COS。

    与 run_pipeline 共用 build_app_params + 上传链路，仅拟合来源不同：
    hold 直接取自 wf_result（AutoQuant/walk_forward.py 桥接层的 fitted_hold）。

    Args:
        wf_result: walk_forward.run_walk_forward() 返回的结构化 dict
        wf_json:   或指定结果 JSON 路径
    Returns:
        summary dict（含 uploaded/params_updated/messages）
    """
    cfg = cfg or cos_utils.load_cloud_config()
    msgs = []

    def log(m):
        msgs.append(m)
        if progress_cb:
            progress_cb(m)
        else:
            print(m)

    summary = {"skipped": None, "recommended": None, "params_updated": False,
               "uploaded": False, "messages": msgs}
    if not cos_utils.configured(cfg):
        log("[云同步] 未配置腾讯云密钥，跳过。")
        return {**summary, "skipped": "not_configured"}
    if not cfg.get("enabled"):
        log("[云同步] cloud_sync.enabled=false，跳过。")
        return {**summary, "skipped": "disabled"}

    if wf_result is None:
        if not wf_json:
            log("[云同步] 缺少回溯拟合结果（wf_result/wf_json）。")
            return {**summary, "skipped": "no_wf_result"}
        with open(wf_json, "r", encoding="utf-8") as f:
            wf_result = json.load(f)

    # 延迟导入（引擎桥接层位于项目根目录）
    root = cos_utils._SOURCE_ROOT
    if root not in sys.path:
        sys.path.insert(0, root)
    try:
        from walk_forward import export_recommended_hold
    except ImportError:
        log("[云同步] 无法导入 walk_forward.py，跳过。")
        return {**summary, "skipped": "no_walk_forward"}
    hold, window = export_recommended_hold(wf_result)
    if not hold:
        log("[云同步] 回溯拟合结果无可推荐参数（各窗口均无拟合样本）。")
        return {**summary, "skipped": "no_hold"}
    recommended = {"hold": hold, "step": {}}
    summary["recommended"] = recommended
    start, end = (window[0], window[1]) if window and window[0] else (None, None)
    log("[云同步] 回溯拟合推荐 HOLD_DAYS=%s（窗口 %s）" % (hold, window))

    base, base_src = resolve_base_params(cfg)
    if not base:
        log("[云同步] 找不到 App 参数基准（本地/线上/StockAnalysis 均无），跳过上传。")
        return {**summary, "skipped": "no_base_params"}
    updated, _changed = build_app_params.build_updated_params(
        base, recommended, start=start, end=end,
        source_note="walk_forward_smalltools %s"
                    % datetime.datetime.now().strftime("%Y%m%d_%H%M"))
    if not _params_changed(base, updated):
        log("[云同步] 与现有参数一致，无需上传。")
        return {**summary, "skipped": "no_change"}
    summary["params_updated"] = True

    os.makedirs(os.path.dirname(PARAMS_LOCAL), exist_ok=True)
    with open(PARAMS_LOCAL, "w", encoding="utf-8") as f:
        json.dump(updated, f, ensure_ascii=False, indent=2)
    log("[云同步] 已生成新参数 v%s -> %s（基准 %s）"
        % (updated.get("version", "?"), PARAMS_LOCAL, base_src))
    if dry_run:
        log("[云同步] DRY-RUN：跳过实际上传。")
    else:
        ok, detail = cloud_upload_params.upload_params_file(cfg, PARAMS_LOCAL)
        summary["uploaded"] = ok
        log("[云同步] %s" % detail)
    append_log({"step": "wf_upload", "base": base_src, **summary})
    return summary


# ── 主流程 ────────────────────────────────────────────────────────────────
def run_pipeline(cfg=None, start=None, end=None, max_packages=7,
                 skip_fit=False, refresh=False, capital=0,
                 force_fit=False, dry_run=False, progress_cb=None,
                 cancel=None):
    """一键闭环。返回 summary dict（GUI 线程可直接展示）。"""
    cfg = cfg or cos_utils.load_cloud_config()
    msgs = []

    def log(m):
        msgs.append(m)
        if progress_cb:
            progress_cb(m)
        else:
            print(m)

    if not cos_utils.configured(cfg):
        log("[云同步] 未配置腾讯云密钥，跳过。"
            "（在 AutoQuant 根目录建 cloud_config.json 或设置 COS_* 环境变量，"
            "或复用 StockAnalysis app_config.json）")
        return {"skipped": "not_configured", "messages": msgs}
    if not cfg.get("enabled"):
        log("[云同步] cloud_sync.enabled=false，跳过。"
            "若已填写密钥，请将 enabled 置为 true 后重启生效。")
        return {"skipped": "disabled", "messages": msgs}

    records_dir = os.path.join(cos_utils.data_dir(), "cloud_records")
    os.makedirs(records_dir, exist_ok=True)
    seen = load_seen()
    summary = {"skipped": None, "new_packages": [], "downloaded": 0,
               "fit_ran": False, "recommended": None, "params_updated": False,
               "uploaded": False, "messages": msgs}

    # 1) 增量下载
    log("[云同步] 检查 COS 新数据包（prefix=%s, 已处理 %d 个）…"
        % (cfg["prefix"], len(seen)))
    try:
        objs = cloud_download.list_packages(cfg)
    except SystemExit as e:
        log("[云同步] 获取对象列表失败：%s" % e)
        return summary
    new_objs = [o for o in objs if o["Key"] not in seen]
    if max_packages and max_packages > 0:
        new_objs = new_objs[:max_packages]
    summary["new_packages"] = [o["Key"] for o in new_objs]
    log("[云同步] 新数据包 %d 个" % len(new_objs))

    downloaded = 0
    for o in new_objs:
        if cancel and cancel():
            log("[云同步] 用户取消")
            return summary
        if dry_run:
            log("  [DRY-RUN] %s" % o["Key"])
            continue
        dj = cloud_download.save_package(cfg, o, records_dir)
        if dj:
            seen.add(o["Key"])
            downloaded += 1
            log("  已下载 %s" % o["Key"])
        else:
            log("  下载失败 %s" % o["Key"])
    summary["downloaded"] = downloaded
    save_seen(seen)

    # 2) 拟合（有更新才拟合；--force-fit 强制）
    if skip_fit:
        log("[云同步] --skip-fit：不运行拟合。")
        append_log({"step": "skip_fit", **summary})
        return summary
    if downloaded == 0 and not force_fit:
        log("[云同步] 无新数据，无需拟合。")
        append_log({"step": "no_new_data", **summary})
        return summary

    summary["fit_ran"] = True
    try:
        fit = _run_fit(start, end, False, refresh, capital, progress_cb, cancel)
    except Exception as e:  # 拟合失败不应影响 GUI
        log("[云同步] 拟合失败：%s" % e)
        append_log({"step": "fit_error", "error": str(e), **summary})
        return summary

    os.makedirs(os.path.dirname(FIT_RESULT_FILE), exist_ok=True)
    with open(FIT_RESULT_FILE, "w", encoding="utf-8") as f:
        json.dump({"start": fit["start"], "end": fit["end"],
                   "recommended": fit["recommended"],
                   "report": fit["report"]}, f, ensure_ascii=False, indent=2)

    if not fit.get("recommended"):
        log("[云同步] 拟合完成：无周期通过 OOS 验证，维持现有参数。"
            "（报告 %s）" % fit["report"])
        append_log({"step": "no_recommend", "report": fit["report"], **summary})
        return summary

    recommended = fit["recommended"]
    summary["recommended"] = recommended
    log("[云同步] 拟合推荐 HOLD_DAYS=%s STEP_DAYS=%s"
        % (recommended["hold"], recommended["step"]))

    # 3) 生成 App 参数
    base, base_src = resolve_base_params(cfg)
    if not base:
        log("[云同步] 找不到 App 参数基准（本地/线上/StockAnalysis 均无），跳过上传。")
        append_log({"step": "no_base_params", **summary})
        return summary
    updated, _changed = build_app_params.build_updated_params(
        base, recommended, start=fit["start"], end=fit["end"],
        source_note="auto_cloud_pipeline %s" % datetime.datetime.now().strftime("%Y%m%d_%H%M"))
    if not _params_changed(base, updated):
        log("[云同步] 拟合结果与现有参数一致，无需上传。")
        append_log({"step": "no_change", **summary})
        return summary
    summary["params_updated"] = True

    os.makedirs(os.path.dirname(PARAMS_LOCAL), exist_ok=True)
    with open(PARAMS_LOCAL, "w", encoding="utf-8") as f:
        json.dump(updated, f, ensure_ascii=False, indent=2)
    log("[云同步] 已生成新参数 v%s -> %s（基准 %s）"
        % (updated.get("version", "?"), PARAMS_LOCAL, base_src))

    # 4) 上传回流
    if dry_run:
        log("[云同步] DRY-RUN：跳过实际上传。")
    else:
        ok, detail = cloud_upload_params.upload_params_file(cfg, PARAMS_LOCAL)
        summary["uploaded"] = ok
        log("[云同步] %s" % detail)
    append_log({"step": "done", "base": base_src, **summary})
    return summary


def main():
    p = argparse.ArgumentParser(description="AutoQuant 云端自动闭环")
    p.add_argument("--start", default=None, help="拟合起始日（默认最近3个月）")
    p.add_argument("--end", default=None, help="拟合结束日（默认今天）")
    p.add_argument("--max", type=int, default=7, help="最多下载新数据包数")
    p.add_argument("--skip-fit", action="store_true", help="只下载不拟合")
    p.add_argument("--force-fit", action="store_true", help="无新数据也强制拟合")
    p.add_argument("--refresh", action="store_true", help="强制重建信号缓存")
    p.add_argument("--capital", type=float, default=0, help="资金模拟本金（默认关闭）")
    p.add_argument("--dry-run", action="store_true", help="不实际上传")
    args = p.parse_args()
    run_pipeline(start=args.start, end=args.end, max_packages=args.max,
                 skip_fit=args.skip_fit, force_fit=args.force_fit,
                 refresh=args.refresh, capital=args.capital, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
