# -*- coding: utf-8 -*-
"""data/kline_store.json 结构回归测试（由 _snap_probe.py 转正）。

校验 K 线统一存储（AutoQuant 桥接层 walk_forward 与 smalltools 引擎共用的单一数据源，
2026-09-16 起由 smalltools/_kline_store.py 提供路径）：
- 文件存在且非空；
- 每只代码都带 name 与按日期升序的 snaps；
- 每只代码最后一根快照字段齐全（date/open/high/low/close/volume）；
- 名称检索类别（如“黄金”龙头）仍能命中——防止池子维护时把 name 弄丢。

数据集成测试：本地缓存文件缺失时整组自动跳过（CI/无数据环境不误报）。
"""
import json
import os
import sys
from pathlib import Path

import pytest

SMALLTOOLS = Path(os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "smalltools")))
sys.path.insert(0, str(SMALLTOOLS))
import _kline_store  # noqa: E402

CACHE_FILE = Path(_kline_store.store_path())
REQUIRED_SNAP_FIELDS = ("date", "open", "high", "low", "close", "volume")


@pytest.fixture(scope="module")
def cache():
    if not CACHE_FILE.exists():
        pytest.skip("data/kline_store.json 不存在（本地缓存未生成）")
    with open(CACHE_FILE, encoding="utf-8") as f:
        return json.load(f)


def test_cache_file_not_empty(cache):
    assert cache, "K线缓存为空 dict"


def test_every_code_has_name_and_snaps(cache):
    empty = [k for k, v in cache.items() if not (v.get("name")) or not v.get("snaps")]
    assert not empty, "以下代码缺 name 或 snaps: %s" % empty[:10]


def test_snaps_ascending_by_date(cache):
    bad = []
    for code, info in cache.items():
        snaps = info.get("snaps") or []
        if not snaps:
            continue
        dates = [s.get("date") for s in snaps]
        if dates != sorted(dates):
            bad.append(code)
    assert not bad, "以下代码快照未按日期升序: %s" % bad[:10]


def test_last_snap_required_fields(cache):
    missing = []
    for code, info in cache.items():
        snaps = info.get("snaps") or []
        if not snaps:
            continue
        last = snaps[-1]
        for f in REQUIRED_SNAP_FIELDS:
            if f not in last:
                missing.append((code, f))
    assert not missing, "最后一根快照缺字段(前10): %s" % missing[:10]


def test_first_last_dates_monotonic(cache):
    bad = []
    for code, info in cache.items():
        snaps = info.get("snaps") or []
        if len(snaps) >= 2:
            first, last = snaps[0], snaps[-1]
            if first.get("date") >= last.get("date"):
                bad.append(code)
    assert not bad, "快照区间异常(首日期 >= 末日期的代码): %s" % bad[:10]


def test_gold_leader_category_present(cache):
    gold = [k for k, v in cache.items() if "黄金" in (v.get("name") or "")]
    assert gold, "缓存中没有名称含「黄金」的龙头股——检查池子/名称维护是否异常"
