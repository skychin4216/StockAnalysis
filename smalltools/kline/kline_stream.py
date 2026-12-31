# -*- coding: utf-8 -*-
"""低内存流式读取全历史 data/kline_store.json（417MB，避免一次性 load 撑爆内存）。

逐票产出 (code, item_dict)，峰值额外内存仅 ~几 MB（4MB 滑动缓冲）。
"""
from __future__ import annotations

import json


def iter_kline_store(path, chunk=4 << 20):
    dec = json.JSONDecoder()
    with open(path, encoding="utf-8") as f:
        buf = f.read(chunk)
        pos = buf.find("{") + 1
        while True:
            while True:
                while pos < len(buf) and buf[pos] in " \r\n,":
                    pos += 1
                if pos < len(buf) and buf[pos] == "}":
                    return
                try:
                    _k, end = dec.raw_decode(buf, pos)
                    break
                except json.JSONDecodeError:
                    more = f.read(chunk)
                    if not more:
                        return
                    buf = buf[pos:] + more
                    pos = 0
            pos = end
            while True:
                while pos < len(buf) and buf[pos] in " \r\n:":
                    pos += 1
                try:
                    val, end = dec.raw_decode(buf, pos)
                    break
                except json.JSONDecodeError:
                    more = f.read(chunk)
                    if not more:
                        return
                    buf = buf[pos:] + more
                    pos = 0
            pos = end
            yield _k, val
