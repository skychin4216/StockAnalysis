# -*- coding: utf-8 -*-
"""Pipeline 流程图生成器（PC 端，2026-11-11 新建）。

相比 APK PipelineFlowChart.kt 旧版「只画层间通用 ↓ 箭头」的改进：
  · 真实绘制【节点之间】的 SVG 贝塞尔连线 + 箭头，可追踪数据流从哪个节点到哪个节点
  · 最长路径分层（minimal layers），避免线性链被拉成几十层
  · 现代深色主题卡片 + 分类配色 + 图例；单段 / 多段（四相 A~E）合并展示
  · 自包含 HTML（无外部依赖），可直接在浏览器 / APK WebView 打开

先于 APK 在 exe 验证（本文件可独立把任意 pipeline XML 渲染成 HTML），
同一套布局 + 配色逻辑再 port 到 APK PipelineFlowChart.kt。

用法：
  python pipeline_flow.py <usecase.xml> [out.html]
  python pipeline_flow.py app/src/main/assets/usecases/short_term_bullish_pipeline.xml
"""
import os
import re
import sys
import html
import argparse
from collections import deque

_HERE = os.path.dirname(os.path.abspath(__file__))
# gui → ui → AutoQuant → StockAnalysis（3 层）
_ROOT = os.path.normpath(os.path.join(_HERE, "..", "..", ".."))
try:
    from ui.paths import repo_data_dir
    _DATA_ROOT = repo_data_dir() or os.path.join(_ROOT, "data")
except Exception:  # noqa: BLE001
    _DATA_ROOT = os.path.join(_ROOT, "data")
USECASE_DIR = os.path.join(_ROOT, "app", "src", "main", "assets", "usecases")
PREVIEW_OUT = os.path.normpath(os.path.join(_DATA_ROOT, "pipeline_flow_preview.html"))

# 分类配色（深色主题，卡片渐变起点 + 中文标签）
CATS = {
    "data":   ("#2D6A4F", "数据"),
    "env":    ("#1B4965", "环境"),
    "pool":   ("#6C4AB6", "股票池"),
    "strat":  ("#B3541E", "策略"),
    "ai":     ("#9B2226", "AI过滤"),
    "order":  ("#0B525B", "交易操作"),
}


def classify(nid):
    s = (nid or "").lower()
    if any(k in s for k in ("data", "holdings_load", "pool_load", "t_holdings")):
        return "data"
    if any(k in s for k in ("order", "swap", "merge", "sell", "signal_synth",
                            "trade_import", "trade_eval", "inst_intent",
                            "recommend", "exec", "t1_", "t_signal", "n_orders")):
        return "order"
    if any(k in s for k in ("ai", "filter", "gate", "score", "smart", "candle",
                            "news", "predic", "eval", "strict", "boost", "finance",
                            "inst_tip", "rot_pen", "d5gate", "idiom", "mf_score",
                            "newsguard", "ancestral", "direction", "cyc_tag",
                            "veto", "select", "n_score", "n_cand", "n_merge",
                            "n_pool", "n_stage", "n_prior", "n_screen")):
        return "ai"
    if any(k in s for k in ("pool", "holding", "candidate", "sector_stock",
                            "intraday_analysis", "diagnostic", "data_import",
                            "load", "crosstab", "cross_day", "market",
                            "adaptive", "bg_", "multi_period", "env")):
        return "pool"
    if any(k in s for k in ("market", "adaptive", "bg_", "crosstab", "cross_day",
                            "multi_period")):
        return "env"
    return "strat"


def parse_pipeline(path):
    """解析一个 usecase XML（可能含多段 <Pipeline>），返回 [{name,nodes,links}, ...]。"""
    import xml.etree.ElementTree as ET
    tree = ET.parse(path)
    root = tree.getroot()
    pipelines = []
    for pl in root.iter("Pipeline"):
        nodes = []
        links = []
        nl = pl.find("NodeList")
        if nl is not None:
            for nd in nl.findall("Node"):
                nodes.append({
                    "id": nd.get("id", ""),
                    "name": nd.get("name", "") or nd.get("id", ""),
                    "module": nd.get("module", "") or nd.get("id", ""),
                })
        lk = pl.find("Links")
        if lk is not None:
            for ln in lk.findall("Link"):
                s = ln.get("source") or ln.get("from") or ""
                t = ln.get("target") or ln.get("to") or ""
                # 子元素写法 <SourceNodeId>..</SourceNodeId>
                if not s:
                    c = ln.find("SourceNodeId")
                    if c is not None and c.text:
                        s = c.text.strip()
                if not t:
                    c = ln.find("TargetNodeId")
                    if c is not None and c.text:
                        t = c.text.strip()
                if s and t:
                    links.append((s, t))
        pipelines.append({"name": pl.get("name", ""), "nodes": nodes, "links": links})
    if not pipelines:
        # 退化：直接看 NodeList / Links 顶层
        nodes, links = [], []
        nl = root.find("NodeList")
        if nl is not None:
            for nd in nl.findall("Node"):
                nodes.append({"id": nd.get("id", ""), "name": nd.get("name", "") or nd.get("id", ""),
                              "module": nd.get("module", "") or nd.get("id", "")})
        lk = root.find("Links")
        if lk is not None:
            for ln in lk.findall("Link"):
                s = ln.get("source") or ln.get("from") or ""
                t = ln.get("target") or ln.get("to") or ""
                # 标准四元素写法：<SourceNodeId>/<TargetNodeId>
                if not s:
                    c = ln.find("SourceNodeId")
                    if c is not None and c.text:
                        s = c.text.strip()
                if not t:
                    c = ln.find("TargetNodeId")
                    if c is not None and c.text:
                        t = c.text.strip()
                if s and t:
                    links.append((s, t))
        pipelines.append({"name": root.get("name", ""), "nodes": nodes, "links": links})
    return pipelines


def layout(nodes, links):
    ids = [n["id"] for n in nodes if n["id"]]
    idset = set(ids)
    adj = {i: [] for i in ids}
    rev = {i: [] for i in ids}
    edges = []
    for s, t in links:
        if s in idset and t in idset and s != t:
            adj[s].append(t)
            rev[t].append(s)
            edges.append((s, t))
    # 最长路径分层（Kahn 拓扑；若有环则剩余节点追加，破除回边）
    indeg = {i: len(rev[i]) for i in ids}
    q = deque([i for i in ids if indeg[i] == 0])
    order = []
    indeg2 = dict(indeg)
    while q:
        u = q.popleft()
        order.append(u)
        for v in adj[u]:
            indeg2[v] -= 1
            if indeg2[v] == 0:
                q.append(v)
    if len(order) < len(ids):
        for i in ids:
            if i not in order:
                order.append(i)
    layer = {i: 0 for i in ids}
    for u in order:
        for v in adj[u]:
            layer[v] = max(layer[v], layer[u] + 1)
    layers = {}
    for i in ids:
        layers.setdefault(layer[i], []).append(i)
    maxlayer = max(layers) if layers else 0
    posx = {}
    for L in range(maxlayer + 1):
        members = layers.get(L, [])
        def _key(i, rev=rev, posx=posx):
            preds = rev[i]
            return (sum(posx.get(p, 0) for p in preds) / len(preds)) if preds else 0
        members.sort(key=lambda i: (_key(i), i))
        for idx, i in enumerate(members):
            posx[i] = idx
    by_id = {n["id"]: n for n in nodes}
    return layer, posx, edges, maxlayer, by_id, ids


def _stage_html(dag, title):
    nodes = dag["nodes"]
    layer, posx, edges, maxlayer, by_id, ids = layout(nodes, dag["links"])
    NW, NH, CG, RG = 156, 58, 48, 56
    px, py, maxx = {}, {}, 0
    for n in nodes:
        i = n["id"]
        x = posx[i] * (NW + CG)
        y = layer[i] * (NH + RG)
        px[i], py[i] = x, y
        maxx = max(maxx, x)
    W = maxx + NW + 36
    H = maxlayer * (NH + RG) + NH + 36

    edge_svg = ['<defs><marker id="arw" markerWidth="9" markerHeight="9" refX="6.5" '
                'refY="3" orient="auto"><path d="M0,0 L6.5,3 L0,6 Z" fill="#6E92C0"/></marker></defs>']
    for s, t in edges:
        sx = px[s] + NW / 2
        sy = py[s] + NH
        tx = px[t] + NW / 2
        ty = py[t]
        cy = (ty - sy) / 2
        edge_svg.append('<path class="edge" marker-end="url(#arw)" '
                        'd="M%.1f %.1f C %.1f %.1f %.1f %.1f %.1f %.1f"/>'
                        % (sx, sy, sx, sy + cy, tx, ty - cy, tx, ty))

    node_html = []
    for n in nodes:
        i = n["id"]
        cat = classify(i)
        color, _ = CATS[cat]
        nm = html.escape(n["name"] or i)
        sub = html.escape(n["module"] or i)
        if len(sub) > 22:
            sub = sub[:21] + "…"
        node_html.append(
            '<div class="node cat-%s" style="left:%dpx;top:%dpx;width:%dpx;height:%dpx">'
            '<div class="nm">%s</div><div class="sub">%s</div></div>'
            % (cat, px[i], py[i], NW, NH, nm, sub))

    sep = '<div class="stg">%s</div>' % html.escape(title) if title else ''
    svg = ('<svg width="%d" height="%d">%s</svg>' % (W, H, "".join(edge_svg)))
    # .fit 与 APK 端共用同一套「只按宽度缩放」逻辑，保证两端渲染一致
    body = ('%s<div class="fit"><div class="stagewrap" style="width:%dpx;height:%dpx">'
            '%s%s</div></div>') % (sep, W, H, svg, "".join(node_html))
    return body, W, H, len(nodes), len(edges)


def build_usecase_html(pipelines, use_case_id):
    legend = "".join('<span class="lg" style="background:%s">%s</span>'
                     % (color, nm) for c, (color, nm) in CATS.items())
    stages = []
    total_n = total_e = 0
    for idx, dag in enumerate(pipelines):
        title = dag["name"] or ("段 %d" % (idx + 1))
        body, W, H, nn, ee = _stage_html(dag, title)
        total_n += nn
        total_e += ee
        stages.append(body)
    style = """
      *{box-sizing:border-box;}
      body{background:#1A1D29;color:#E6EDF7;font-family:-apple-system,Segoe UI,Roboto,'Microsoft YaHei',sans-serif;margin:0;padding:18px;}
      h2{font-size:15px;text-align:center;color:#7EB6FF;margin:0 0 6px;}
      .legend{text-align:center;margin:4px 0 14px;}
      .lg{display:inline-block;color:#fff;font-size:15px;padding:2px 10px;border-radius:10px;margin:0 4px;}
      .stg{text-align:center;color:#9FB4D6;font-size:15px;font-weight:700;margin:18px 0 8px;letter-spacing:1px;}
      /* 2026-12-06：默认可读优先，长链不再整页缩到 0.3；改为可读缩放 + 横向滚动看全貌 */
      .fit{width:100%;overflow-x:auto;overflow-y:hidden;position:relative;}
      .stagewrap{position:absolute;left:0;top:0;margin:0;transform-origin:top left;}
      .zoombar{display:inline-flex;gap:6px;align-items:center;background:#141824;
               padding:4px 6px;border-radius:8px;margin:6px 0 10px;border:1px solid #33415C;}
      .zoombar button{color:#E6EDF7;background:#2D4263;border:1px solid #4A6A99;
               border-radius:6px;font-size:15px;padding:2px 9px;cursor:pointer;}
      .zoomtip{color:#8FA3C0;font-size:15px;margin-right:4px;white-space:nowrap;}
      svg{position:absolute;left:0;top:0;}
      .edge{fill:none;stroke:#6E92C0;stroke-width:1.7;opacity:.72;}
      .node{position:absolute;border-radius:11px;padding:6px 9px;color:#fff;
            box-shadow:0 3px 8px rgba(0,0,0,.38);border:1px solid rgba(255,255,255,.20);
            display:flex;flex-direction:column;justify-content:center;overflow:hidden;}
      .node .nm{font-size:15px;font-weight:700;line-height:1.15;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
      .node .sub{font-size:15px;opacity:.82;margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
      .cat-data{background:linear-gradient(160deg,#2D6A4F,#1E4D39);}
      .cat-env{background:linear-gradient(160deg,#1B4965,#123247);}
      .cat-pool{background:linear-gradient(160deg,#6C4AB6,#4A3180);}
      .cat-strat{background:linear-gradient(160deg,#B3541E,#7E3A14);}
      .cat-ai{background:linear-gradient(160deg,#9B2226,#6B1417);}
      .cat-order{background:linear-gradient(160deg,#0B525B,#073A41);}
    """
    # 与 APK FLOW_FIT_JS 同一口径（2026-12-06）：默认给初始缩放一个「可读下限」，
    # 中线/长线/基金长链不再被压到 0.3 看不清；「全览」一键回到按宽度适配，
    # 仍可横向滚动 / 浏览器缩放。短线链保持原来的 1.0。
    fit_js = ("<script>(function(){var fits=document.querySelectorAll('.fit');"
              "for(var k=0;k<fits.length;k++){var fit=fits[k],"
              "inner=fit.querySelector('.stagewrap');if(!inner)continue;"
              "var MIN_INIT=0.85,sc=1;"
              "var avail=(fit.clientWidth||document.body.clientWidth)-16,w=inner.offsetWidth||1;"
              "var fitScaled=Math.min(1,avail/w);"
              "var sp=document.createElement('div');sp.className='fitspacer';"
              "sp.style.cssText='height:1px;';fit.appendChild(sp);"
              "function apply(){inner.style.transform='scale('+sc+')';"
              "fit.style.height=(inner.offsetHeight*sc)+'px';"
              "sp.style.width=Math.ceil(w*sc)+'px';}"
              "var bar=document.createElement('div');bar.className='zoombar';"
              "var tip=document.createElement('span');tip.className='zoomtip';"
              "tip.textContent='可横向滚动 · 全览看全图';bar.appendChild(tip);"
              "var names=['+','−','复位','全览'];"
              "for(var i=0;i<names.length;i++){(function(idx){var b=document.createElement('button');"
              "b.textContent=names[idx];b.onclick=function(){"
              "if(idx===0)sc=Math.min(2,sc*1.25);"
              "else if(idx===1)sc=Math.max(0.25,sc/1.25);"
              "else if(idx===2)sc=Math.max(MIN_INIT,fitScaled);"
              "else sc=fitScaled;apply();};bar.appendChild(b);})(i);}"
              "fit.parentNode.insertBefore(bar,fit.nextSibling);"
              "sc=Math.max(MIN_INIT,fitScaled);apply();}})();</script>")
    full = ('<!DOCTYPE html><html><head><meta charset="UTF-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<style>%s</style></head><body>'
            '<h2>%s · 流程图</h2><div class="legend">%s</div>%s%s'
            '</body></html>') % (style, html.escape(use_case_id), legend,
                                "".join(stages), fit_js)
    return full, total_n, total_e


def render_xml(xml_path, out_path=None):
    pipelines = parse_pipeline(xml_path)
    uc_id = os.path.splitext(os.path.basename(xml_path))[0]
    h, n, e = build_usecase_html(pipelines, uc_id)
    out = out_path or PREVIEW_OUT
    with open(out, "w", encoding="utf-8") as f:
        f.write(h)
    return {"uc": uc_id, "stages": len(pipelines), "nodes": n, "edges": e,
            "out": out, "size": os.path.getsize(out), "html": h}


def preview_xml(xml_path):
    """exe 可视化预览：渲染成自包含 HTML 后交给系统默认浏览器。

    本环境（及冻结版 exe）不带 PyQt5.QtWebEngineWidgets，故不强依赖内嵌 WebView；
    浏览器打开可放大/缩小、可另存，验证效果更直观。
    """
    import webbrowser
    info = render_xml(xml_path)
    webbrowser.open("file:///" + info["out"].replace("\\", "/"))
    return info


def _validate(pipelines):
    problems = []
    for dag in pipelines:
        ids = {n["id"] for n in dag["nodes"]}
        for s, t in dag["links"]:
            if s not in ids:
                problems.append("link source 缺失: %s -> %s" % (s, t))
            if t not in ids:
                problems.append("link target 缺失: %s -> %s" % (s, t))
    return problems


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("xml")
    ap.add_argument("out", nargs="?", default=None)
    ap.add_argument("--open", action="store_true", help="渲染后用默认浏览器打开")
    args = ap.parse_args()
    pipelines = parse_pipeline(args.xml)
    problems = _validate(pipelines)
    info = render_xml(args.xml, args.out)
    # 结构校验：HTML 里 node/edge 数量与解析一致
    node_div = info["html"].count('class="node ')
    edge_path = info["html"].count('class="edge"')
    print("usecase   :", info["uc"])
    print("段数       :", info["stages"])
    print("节点数     :", info["nodes"], "(HTML div:", node_div, ")")
    print("连线数     :", info["edges"], "(HTML path:", edge_path, ")")
    print("输出文件   :", info["out"], "(%d 字节)" % info["size"])
    if problems:
        print("⚠ 连线端点问题 %d 处:" % len(problems))
        for p in problems[:10]:
            print("   ", p)
    else:
        print("✅ 所有连线端点均落在实际节点上")
    if args.open:
        import os as _os
        _os.startfile(info["out"])


if __name__ == "__main__":
    main()
