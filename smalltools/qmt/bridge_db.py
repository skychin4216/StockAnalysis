# -*- coding: utf-8 -*-
"""QMT 桥接数据 SQLite 缓存（2026-12-13）

背景：一次 `qmt_status.collect()` 会反复 `json.load` 同一批桥接文件（曾达 226 次，
含 6MB 的 kline_history_export），纯解析就吃掉 10s。JSON 文件仍由 QMT 写，本模块只做
**只读镜像**：按 (mtime, size) 判断文件变了才重新导入，读侧一律走单表查询。

表结构（意图保持简单，够 UI 用）：
  meta(name, mtime, size, ts)          —— 已导入哪个版本
  positions(code, qty, can_use, avg, ts)
  orders(ts, code, name, side, price, qty, tag, reason, consumed)
  deals(ts, code, price, qty, side, order_id)
  fills(status, ts, ts_epoch, reason, code, name, price, qty)

用法：
  from qmt import bridge_db
  bridge_db.sync()          # 增量导入（无变化时几乎零成本）
  bridge_db.positions()     # -> list[dict]
"""
from __future__ import print_function

import io
import json
import os
import sqlite3
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
ROOT = os.path.dirname(_TOOLS)
BR = os.path.join(ROOT, 'data', 'qmt_bridge')
DB = os.path.join(BR, 'bridge.db')

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(name TEXT PRIMARY KEY, mtime REAL, size INTEGER, ts REAL);
CREATE TABLE IF NOT EXISTS positions(code TEXT, qty INTEGER, can_use INTEGER, avg REAL, ts REAL);
CREATE TABLE IF NOT EXISTS orders(ts TEXT, code TEXT, name TEXT, side TEXT, price REAL,
                                  qty INTEGER, tag TEXT, reason TEXT, consumed INTEGER);
CREATE TABLE IF NOT EXISTS deals(ts TEXT, code TEXT, price REAL, qty INTEGER,
                                 side TEXT, order_id TEXT);
CREATE TABLE IF NOT EXISTS fills(status TEXT, ts TEXT, ts_epoch REAL, reason TEXT,
                                 code TEXT, name TEXT, price REAL, qty INTEGER);
CREATE INDEX IF NOT EXISTS ix_pos_code ON positions(code);
CREATE INDEX IF NOT EXISTS ix_ord_code ON orders(code);
CREATE INDEX IF NOT EXISTS ix_deal_code ON deals(code);
"""


def _conn():
    os.makedirs(BR, exist_ok=True)
    c = sqlite3.connect(DB, timeout=5)
    c.execute('PRAGMA journal_mode=WAL')
    return c


def _load(p, default=None):
    """读 JSON；解析失败返回 None（调用方必须**跳过替换**，不能把表清空）。"""
    try:
        return json.load(io.open(p, encoding='utf-8'))
    except Exception:
        return default


def _changed(conn, name, p):
    try:
        st = os.stat(p)
    except OSError:
        return None
    row = conn.execute('SELECT mtime, size FROM meta WHERE name=?', (name,)).fetchone()
    if row and abs(row[0] - st.st_mtime) < 1e-6 and row[1] == st.st_size:
        return None
    return st


def sync(_retry=True):
    """把变化的桥接 JSON 增量导入（返回导入的文件名列表）。

    并发（守护 + exe UI 同时 collect）抢锁时退避重试一次，仍失败则放弃（下次 mtime 仍会触发）。
    """
    out = []
    try:
        conn = _conn()
    except Exception:
        return out
    try:
        conn.executescript(_SCHEMA)
        # positions
        p = os.path.join(BR, 'positions_export.json')
        st = _changed(conn, 'positions', p)
        if st:
            doc = _load(p)
            if doc is None:
                st = None          # 解析失败：保留旧数据，下次 mtime 变了再试
        if st:
            rows = doc.get('positions') or []
            conn.execute('DELETE FROM positions')
            conn.executemany(
                'INSERT INTO positions(code,qty,can_use,avg,ts) VALUES(?,?,?,?,?)',
                [(str(r.get('code') or ''), int(r.get('qty') or 0),
                  int(r.get('can_use') or 0), float(r.get('avg') or 0),
                  float(doc.get('ts') or 0)) for r in rows])
            conn.execute('INSERT OR REPLACE INTO meta VALUES(?,?,?,?)',
                         ('positions', st.st_mtime, st.st_size, float(doc.get('ts') or 0)))
            out.append('positions')
        # deals
        p = os.path.join(BR, 'deals_export.json')
        st = _changed(conn, 'deals', p)
        if st:
            doc = _load(p)
            if doc is None:
                st = None
        if st:
            rows = doc.get('deals') or []
            conn.execute('DELETE FROM deals')
            conn.executemany(
                'INSERT INTO deals(ts,code,price,qty,side,order_id) VALUES(?,?,?,?,?,?)',
                [(str(r.get('time') or ''), str(r.get('code') or ''), float(r.get('price') or 0),
                  int(r.get('qty') or 0), str(r.get('side') or ''), str(r.get('order_id') or ''))
                 for r in rows])
            conn.execute('INSERT OR REPLACE INTO meta VALUES(?,?,?,?)',
                         ('deals', st.st_mtime, st.st_size, float(doc.get('ts') or 0)))
            out.append('deals')
        # orders
        p = os.path.join(BR, 'orders.json')
        st = _changed(conn, 'orders', p)
        if st:
            doc = _load(p)
            if doc is None:
                st = None
        if st:
            rows = doc.get('orders') or []
            conn.execute('DELETE FROM orders')
            conn.executemany(
                'INSERT INTO orders(ts,code,name,side,price,qty,tag,reason,consumed)'
                ' VALUES(?,?,?,?,?,?,?,?,?)',
                [(str(r.get('ts') or ''), str(r.get('qmt_code') or r.get('code') or ''),
                  str(r.get('name') or ''), str(r.get('side') or ''),
                  float(r.get('price') or 0), int(r.get('qty') or 0),
                  str(r.get('tag') or ''), str(r.get('reason') or ''),
                  1 if r.get('consumed') else 0) for r in rows])
            conn.execute('INSERT OR REPLACE INTO meta VALUES(?,?,?,?)',
                         ('orders', st.st_mtime, st.st_size, time.time()))
            out.append('orders')
        # fills（500+ 条，BLOCKED 居多）
        p = os.path.join(BR, 'fills.json')
        st = _changed(conn, 'fills', p)
        if st:
            doc = _load(p)
            if doc is None:
                st = None
        if st:
            rows = doc.get('fills') or doc.get('rows') or []
            conn.execute('DELETE FROM fills')
            conn.executemany(
                'INSERT INTO fills(status,ts,ts_epoch,reason,code,name,price,qty)'
                ' VALUES(?,?,?,?,?,?,?,?)',
                [(str(r.get('status') or ''), str(r.get('ts') or ''),
                  float(r.get('ts_epoch') or 0), str(r.get('reason') or '')[:200],
                  str(r.get('code') or ''), str(r.get('name') or ''),
                  float(r.get('price') or 0), int(r.get('qty') or 0)) for r in rows])
            conn.execute('INSERT OR REPLACE INTO meta VALUES(?,?,?,?)',
                         ('fills', st.st_mtime, st.st_size, time.time()))
            out.append('fills')
        conn.commit()
    except sqlite3.OperationalError:
        if _retry:
            time.sleep(0.25)
            return sync(_retry=False)
    finally:
        conn.close()
    return out


def _rows(sql, args=()):
    try:
        conn = _conn()
        cur = conn.execute(sql, args)
        cols = [d[0] for d in cur.description]
        out = [dict(zip(cols, r)) for r in cur.fetchall()]
        conn.close()
        return out
    except Exception:
        return []


def positions():
    return _rows('SELECT code,qty,can_use,avg,ts FROM positions')


def deals():
    return _rows('SELECT ts,code,price,qty,side,order_id FROM deals')


def orders():
    return _rows('SELECT ts,code,name,side,price,qty,tag,reason,consumed FROM orders')


def fills():
    return _rows('SELECT status,ts,ts_epoch,reason,code,name,price,qty FROM fills')


if __name__ == '__main__':
    t = time.time()
    ch = sync()
    print('同步:', ch or '无变化', '%.3fs' % (time.time() - t))
    print('positions=%d orders=%d deals=%d fills=%d'
          % (len(positions()), len(orders()), len(deals()), len(fills())))
