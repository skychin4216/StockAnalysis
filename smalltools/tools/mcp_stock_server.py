# -*- coding: utf-8 -*-
"""
股票数据 MCP server（stdio，纯 JSON-RPC，不依赖 mcp 第三方包，任何 python 环境可跑）。

暴露 4 个工具，底层复用 smalltools/ingest/ask_data.py（离线 kline_store + 腾讯实时接口）：
  · get_kline       近 N 日 OHLC + 振幅体制(§4.9)
  · get_realtime    腾讯实时价 / 涨跌幅
  · get_fundamentals PE/PB/营收/净利/总市值
  · screen_stocks   按振幅体制筛选(§4.9)

CodeBuddy 接入（Settings → MCP → Add MCP → 选 stdio，填入）：
{
  "mcpServers": {
    "stock-data": {
      "type": "stdio",
      "command": "python",
      "args": ["E:/Android/StockAnalysis/smalltools/mcp_stock_server.py"],
      "env": {"PYTHONIOENCODING": "utf-8"}
    }
  }
}

调试：echo '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' | python smalltools/mcp_stock_server.py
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

import json
import sys
import types

# ── 协议原语 ──
def _send(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _result(rid, text, is_error=False):
    _send({"jsonrpc": "2.0", "id": rid,
           "result": {"content": [{"type": "text", "text": str(text)}], "isError": is_error}})


def _error(rid, code, msg):
    _send({"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": msg}})


TOOLS = [
    {"name": "get_kline", "description": "近 N 日 OHLC 摘要 + 振幅体制（高/低振幅、扩张/高位活跃）",
     "inputSchema": {"type": "object", "properties": {
         "code": {"type": "string", "description": "6位代码，如 600519"},
         "days": {"type": "integer", "description": "回溯天数，默认 60"}}, "required": ["code"]}},
    {"name": "get_realtime", "description": "腾讯实时价与涨跌幅（需联网）",
     "inputSchema": {"type": "object", "properties": {
         "codes": {"type": "string", "description": "逗号分隔代码，如 600519,000001"}}, "required": ["codes"]}},
    {"name": "get_fundamentals", "description": "PE/PB/营收%/净利%/总市值（腾讯，需联网）",
     "inputSchema": {"type": "object", "properties": {
         "code": {"type": "string"}}, "required": ["code"]}},
    {"name": "screen_stocks", "description": "按振幅体制全池筛选（§4.9）：低位+扩张启动=加分，死水/高位活跃=扣分",
     "inputSchema": {"type": "object", "properties": {
         "grp": {"type": "string", "description": "振幅体制分组：沉寂(低振幅)/收缩中/扩张启动/高位活跃/常态"},
         "zone": {"type": "string", "description": "价位：低位/中位/高位"},
         "min_a20": {"type": "number", "description": "最小近20日振幅%"},
         "max_a20": {"type": "number", "description": "最大近20日振幅%"},
         "rel": {"type": "number", "description": "最小 rel=A20/自身常态倍数"},
         "limit": {"type": "integer", "description": "返回条数，默认 20"}}}},
]


def _dispatch(name, args):
    from ingest import ask_data as ad 
    a = types.SimpleNamespace
    if name == "get_kline":
        return ad.cmd_kline(a(code=args.get("code"), days=int(args.get("days", 60))))
    if name == "get_realtime":
        return ad.cmd_realtime(a(codes=args.get("codes", "")))
    if name == "get_fundamentals":
        return ad.cmd_fundamentals(a(code=args.get("code")))
    if name == "screen_stocks":
        return ad.cmd_screen(a(grp=args.get("grp"), zone=args.get("zone"),
                               min_a20=float(args.get("min_a20", 0.0)),
                               max_a20=float(args.get("max_a20", 99.0)),
                               rel=float(args.get("rel", 0.0)),
                               limit=int(args.get("limit", 20))))
    raise ValueError("unknown tool: " + name)


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:  # noqa: BLE001
            continue
        method = req.get("method")
        rid = req.get("id")
        if method == "initialize":
            _send({"jsonrpc": "2.0", "id": rid, "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "stock-data", "version": "1.0"}}})
        elif method == "notifications/initialized":
            pass
        elif method == "tools/list":
            _send({"jsonrpc": "2.0", "id": rid, "result": {"tools": TOOLS}})
        elif method == "tools/call":
            try:
                params = req.get("params", {})
                text = _dispatch(params.get("name", ""), params.get("arguments", {}))
                _result(rid, text)
            except Exception as ex:  # noqa: BLE001
                _result(rid, "调用失败: %s" % ex, is_error=True)
        elif rid is not None:
            _error(rid, -32601, "method not found: %s" % method)


if __name__ == "__main__":
    main()
