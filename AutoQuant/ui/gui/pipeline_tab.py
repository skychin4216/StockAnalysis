# -*- coding: utf-8 -*-
"""Pipeline 编辑器（PC 端，2026-11-02 新建；镜像 APK TopologyEditorActivity 的能力）。

APK 那边有 `TopologyEditorActivity`（节点增删 / 连边 / 配置 / 保存 / 执行），
PC 端此前**完全没有**（只有只读的 pipeline_visualizer）。本页补上，做成表格式编辑器，
面向 `app/src/main/assets/usecases/*.xml` —— 注意这是**三端共用**的单一事实源：
  · PC/exe：`usecase_pipeline.py` 直接读这些 XML
  · APK   ：`assets/usecases/*.xml` 打包进 APK，Kotlin `PipelineXmlParser` 读同一份
所以在本页改完并保存后，记得同步到仓库 + APK 重新打包（页面底部有提示）。

功能：
  · 左：pipeline 文件列表（可搜索）；右：节点表 + 连线表
  · 节点：增/删/改 id/name/module、编辑 `<config><param name value>` 列表
  · 连线：增/删，直接编辑四要素（SourceNodeId / SourcePortId / TargetNodeId / TargetPortId）
  · 保存：**保留文件头注释与 DagPipeline 属性**，只重建 NodeList / Links 两段
  · 校验：空 module、孤立节点、连线指向不存在的节点、自环

写回格式统一用「标准四元素 Link」（属性简写 `source=/target=` 也兼容，但保存时归一）。
"""
import os
import re
import sys

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QSplitter, QListWidget, QListWidgetItem,
    QTableWidget, QTableWidgetItem, QPushButton, QLabel, QDialog, QTextEdit,
    QDialogButtonBox, QMessageBox, QLineEdit, QComboBox, QHeaderView, QInputDialog,
)

_HERE = os.path.dirname(os.path.abspath(__file__))


def _resolve_usecase_dir():
    """源码/仓库/冻结包三种布局下定位 usecases 目录（2026-12-22 修冻结版列表为空）。"""
    cands = [
        os.path.normpath(os.path.join(_HERE, "..", "..", "..", "app", "src", "main", "assets", "usecases")),
        os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "..", "..", "..",
                                      "app", "src", "main", "assets", "usecases")),
    ]
    try:
        from ui.paths import resource_path
        cands.append(os.path.join(resource_path(), "app", "src", "main", "assets", "usecases"))
    except Exception:  # noqa: BLE001
        pass
    mp = getattr(sys, "_MEIPASS", "")
    if mp:
        cands.append(os.path.join(mp, "app", "src", "main", "assets", "usecases"))
    try:
        from ui.gui import py_runner
        rr = py_runner.repo_root()
        if rr:
            cands.append(os.path.join(rr, "app", "src", "main", "assets", "usecases"))
    except Exception:  # noqa: BLE001
        pass
    for c in cands:
        if c and os.path.isdir(c):
            return os.path.normpath(c)
    return os.path.normpath(cands[0])


USECASE_DIR = _resolve_usecase_dir()


# ────────────────────────── XML 解析 / 序列化 ──────────────────────────
def parse_pipeline(path):
    """解析一个 pipeline XML → {id,name,desc,head,nodes,links,tail}。"""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    m = re.search(r"<DagPipeline\b([^>]*)>", text)
    attrs = {}
    if m:
        for k, v in re.findall(r'(\w+)\s*=\s*"([^"]*)"', m.group(1)):
            attrs[k] = v
    head = text[:text.index("<NodeList>")] if "<NodeList>" in text else text
    lt = text.find("</Links>")
    tail = text[lt + len("</Links>"):] if lt >= 0 else ""

    nodes = []
    nl = re.search(r"<NodeList>(.*?)</NodeList>", text, re.S)
    for nm in re.finditer(r"<Node\b([^>]*?)(/>|>(.*?)</Node>)", nl.group(1) if nl else "", re.S):
        a = dict(re.findall(r'(\w+)\s*=\s*"([^"]*)"', nm.group(1)))
        params = []
        body = nm.group(3) or ""
        for pm in re.finditer(r'<param\b([^>]*?)/?>', body):
            pa = dict(re.findall(r'(\w+)\s*=\s*"([^"]*)"', pm.group(1)))
            params.append((pa.get("name", ""), pa.get("value", "")))
        nodes.append({"id": a.get("id", ""), "name": a.get("name", ""),
                      "module": a.get("module", ""), "params": params})

    links = []
    lk = re.search(r"<Links>(.*?)</Links>", text, re.S)
    for lm in re.finditer(r"<Link\b([^>]*?)(/>|>(.*?)</Link>)", lk.group(1) if lk else "", re.S):
        body = lm.group(3) or ""
        a = dict(re.findall(r'(\w+)\s*=\s*"([^"]*)"', lm.group(1)))
        if body.strip():
            def _t(tag):
                mm = re.search(r"<%s>\s*([^<]*?)\s*</%s>" % (tag, tag), body)
                return mm.group(1) if mm else ""
            links.append((_t("SourceNodeId"), _t("SourcePortId"),
                          _t("TargetNodeId"), _t("TargetPortId")))
        else:                                   # 属性简写
            links.append((a.get("source") or a.get("from", ""), a.get("sourcePort", "out"),
                          a.get("target") or a.get("to", ""), a.get("targetPort", "in")))
    return {"id": attrs.get("id", ""), "name": attrs.get("name", ""),
            "desc": attrs.get("description", ""), "head": head,
            "nodes": nodes, "links": links, "tail": tail}


def dump_pipeline(d):
    """按 APK/Python 都能解析的标准格式重建 NodeList / Links（保留文件头注释）。"""
    out = [d["head"].rstrip()]
    out.append("  <NodeList>")
    for n in d["nodes"]:
        out.append('    <Node id="%s" name="%s" module="%s">'
                   % (n["id"], _esc(n["name"]), n["module"]))
        if n.get("params"):
            out.append("      <config>")
            for k, v in n["params"]:
                out.append('        <param name="%s" value="%s" />' % (k, _esc(v)))
            out.append("      </config>")
        out.append("    </Node>")
    out.append("  </NodeList>")
    out.append("  <Links>")
    for s, sp, t, tp in d["links"]:
        out.append("    <Link>")
        out.append("      <SourceNodeId>%s</SourceNodeId>" % s)
        out.append("      <SourcePortId>%s</SourcePortId>" % (sp or "out"))
        out.append("      <TargetNodeId>%s</TargetNodeId>" % t)
        out.append("      <TargetPortId>%s</TargetPortId>" % (tp or "in"))
        out.append("    </Link>")
    out.append("  </Links>")
    out.append(d["tail"].strip())
    return "\n".join(out) + "\n"


def _esc(s):
    return str(s or "").replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;")


# ────────────────────────── 配置编辑对话框 ──────────────────────────
class ParamDialog(QDialog):
    def __init__(self, parent, params):
        super().__init__(parent)
        self.setWindowTitle("节点参数（每行一条：name=value）")
        self.resize(420, 300)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("一行一个参数；空行忽略。留空 = 该节点无 <config>。"))
        self.ed = QTextEdit()
        self.ed.setPlainText("\n".join("%s=%s" % (k, v) for k, v in params))
        lay.addWidget(self.ed, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def value(self):
        out = []
        for line in self.ed.toPlainText().splitlines():
            line = line.strip()
            if not line or "=" not in line:
                continue
            k, v = line.split("=", 1)
            out.append((k.strip(), v.strip()))
        return out


# ────────────────────────── 主页面 ──────────────────────────
class PipelineEditorTab(QWidget):
    """Pipeline 编辑器（表格式）。"""

    NODE_HEAD = ["NodeId", "名称", "module", "参数(config)"]
    LINK_HEAD = ["From", "Port", "To", "ToPort"]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.path = None
        self.doc = None
        self._init_ui()
        # 本地目录列表，进入即显示；右上角「刷新列表」可重读。
        self.reload_list()

    # ── UI ─────────────────────────────────────────────────────────
    def _init_ui(self):
        root = QVBoxLayout(self)
        top = QHBoxLayout()
        self.ed_filter = QLineEdit()
        self.ed_filter.setPlaceholderText("过滤文件名（如 phase / etf / t_trade）…")
        self.ed_filter.setFixedWidth(260)
        self.ed_filter.textChanged.connect(self.reload_list)
        top.addWidget(self.ed_filter)
        for txt, fn, w in (("重载", self._load_current, 80),
                           ("💾 保存", self._save, 80),
                           ("🧾 校验", self._validate, 80),
                           ("📊 流程图", self._preview_flow, 100),
                           ("📂 打开目录", self._open_dir, 100)):
            b = QPushButton(txt)
            b.setFixedWidth(w)
            b.clicked.connect(fn)
            top.addWidget(b)
        top.addStretch()
        self.lb_path = QLabel("（未打开）")
        self.lb_path.setStyleSheet("color:#888;")
        top.addWidget(self.lb_path)
        b_ref = QPushButton("🔄 刷新列表")
        b_ref.clicked.connect(self.reload_list)
        top.addWidget(b_ref)
        root.addLayout(top)

        sp = QSplitter(Qt.Horizontal)
        self.lst = QListWidget()
        self.lst.setFixedWidth(240)
        self.lst.itemDoubleClicked.connect(lambda _i: self._load_current())
        self.lst.currentItemChanged.connect(lambda *_: self._load_current())
        sp.addWidget(self.lst)

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)

        hdr1 = QHBoxLayout()
        hdr1.addWidget(QLabel("节点（双击参数列编辑 config）"))
        hdr1.addStretch()
        for txt, fn in (("＋节点", self._add_node), ("－节点", self._del_node),
                        ("↑", lambda: self._move_node(-1)), ("↓", lambda: self._move_node(1))):
            b = QPushButton(txt)
            b.setFixedWidth(64 if len(txt) > 1 else 34)
            b.clicked.connect(fn)
            hdr1.addWidget(b)
        rl.addLayout(hdr1)
        self.tb_nodes = QTableWidget(0, len(self.NODE_HEAD))
        self.tb_nodes.setHorizontalHeaderLabels(self.NODE_HEAD)
        self.tb_nodes.verticalHeader().setVisible(False)
        self.tb_nodes.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        for i, w in enumerate((150, 170, 150, 320)):
            self.tb_nodes.setColumnWidth(i, w)
        self.tb_nodes.cellDoubleClicked.connect(self._edit_params)
        rl.addWidget(self.tb_nodes, 3)

        hdr2 = QHBoxLayout()
        hdr2.addWidget(QLabel("连线（可直接改单元格）"))
        hdr2.addStretch()
        for txt, fn in (("＋连线", self._add_link), ("－连线", self._del_link)):
            b = QPushButton(txt)
            b.setFixedWidth(80)
            b.clicked.connect(fn)
            hdr2.addWidget(b)
        rl.addLayout(hdr2)
        self.tb_links = QTableWidget(0, len(self.LINK_HEAD))
        self.tb_links.setHorizontalHeaderLabels(self.LINK_HEAD)
        self.tb_links.verticalHeader().setVisible(False)
        for i, w in enumerate((180, 90, 180, 90)):
            self.tb_links.setColumnWidth(i, w)
        rl.addWidget(self.tb_links, 2)

        tip = QLabel("这份 XML 是三端共用单一事实源：PC/exe 直接读，APK 打包进 assets。"
                     "改完请提交仓库并重新打包 APK；PC 侧守护需 restart 才加载新 XML。")
        tip.setStyleSheet("color:#B26A00;")
        tip.setWordWrap(True)
        rl.addWidget(tip)
        sp.addWidget(right)
        sp.setStretchFactor(1, 1)
        root.addWidget(sp, 1)

    # ── 文件列表 ────────────────────────────────────────────────────
    def reload_list(self):
        cur = self.path
        kw = (self.ed_filter.text() or "").strip().lower()
        self.lst.clear()
        if not os.path.isdir(USECASE_DIR):
            self.lb_path.setText("找不到目录：%s" % USECASE_DIR)
            return
        files = sorted(f for f in os.listdir(USECASE_DIR)
                       if f.endswith("_pipeline.xml") or f.endswith("_usecase.xml"))
        for f in files:
            if kw and kw not in f.lower():
                continue
            it = QListWidgetItem(f)
            it.setData(Qt.UserRole, os.path.join(USECASE_DIR, f))
            self.lst.addItem(it)
            if cur and os.path.join(USECASE_DIR, f) == cur:
                self.lst.setCurrentItem(it)

    def _open_dir(self):
        try:
            os.startfile(USECASE_DIR)  # noqa: S606 (Windows)
        except Exception as e:  # noqa: BLE001
            QMessageBox.information(self, "目录", "%s\n(%s)" % (USECASE_DIR, e))

    def _preview_flow(self):
        """渲染当前 pipeline 为流程图 HTML（真实 SVG 连线）并用默认浏览器打开。"""
        if not self.path or not os.path.isfile(self.path):
            QMessageBox.information(self, "流程图", "请先在左侧选择一个 pipeline XML")
            return
        try:
            try:
                from ui.gui import pipeline_flow
            except Exception:  # noqa: BLE001
                if _HERE not in sys.path:
                    sys.path.insert(0, _HERE)
                import pipeline_flow
            info = pipeline_flow.render_xml(self.path)
            import webbrowser
            webbrowser.open("file:///" + info["out"].replace("\\", "/"))
            QMessageBox.information(
                self, "流程图",
                "已生成：%s\n节点 %d / 连线 %d / %d 段\n已在默认浏览器打开"
                % (info["out"], info["nodes"], info["edges"], info["stages"]))
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "流程图", "渲染失败：%s" % e)

    # ── 载入 / 保存 ─────────────────────────────────────────────────
    def _load_current(self):
        it = self.lst.currentItem()
        if it is None:
            return
        p = it.data(Qt.UserRole)
        try:
            self.doc = parse_pipeline(p)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "解析失败", "%s\n%s" % (p, e))
            return
        self.path = p
        self.lb_path.setText("%s  ·  %s" % (os.path.basename(p),
                                            self.doc.get("name") or self.doc.get("id")))
        self._fill()

    def _fill(self):
        d = self.doc or {"nodes": [], "links": []}
        self.tb_nodes.setRowCount(len(d["nodes"]))
        for i, n in enumerate(d["nodes"]):
            self.tb_nodes.setItem(i, 0, QTableWidgetItem(n["id"]))
            self.tb_nodes.setItem(i, 1, QTableWidgetItem(n["name"]))
            self.tb_nodes.setItem(i, 2, QTableWidgetItem(n["module"]))
            self.tb_nodes.setItem(i, 3, QTableWidgetItem(
                "; ".join("%s=%s" % (k, v) for k, v in n.get("params") or []) or "—"))
            if i == 0:
                f = QFont()
                f.setBold(True)
                for c in range(4):
                    if self.tb_nodes.item(i, c):
                        self.tb_nodes.item(i, c).setFont(f)
        self.tb_links.setRowCount(len(d["links"]))
        for i, (s, sp, t, tp) in enumerate(d["links"]):
            for c, v in enumerate((s, sp, t, tp)):
                self.tb_links.setItem(i, c, QTableWidgetItem(v))

    def _sync_from_tables(self):
        d = self.doc
        d["nodes"] = []
        for i in range(self.tb_nodes.rowCount()):
            def cell(c):
                it = self.tb_nodes.item(i, c)
                return (it.text() if it else "").strip()
            nid = cell(0)
            if not nid:
                continue
            old = next((n for n in (self.doc.get("_old_nodes") or []) if n["id"] == nid), None)
            d["nodes"].append({"id": nid, "name": cell(1), "module": cell(2),
                               "params": old.get("params") if old else []})
        d["links"] = []
        for i in range(self.tb_links.rowCount()):
            vals = []
            for c in range(4):
                it = self.tb_links.item(i, c)
                vals.append((it.text() if it else "").strip())
            if vals[0] and vals[2]:
                d["links"].append(tuple(vals))

    def _save(self):
        if not self.doc or not self.path:
            return
        self.doc["_old_nodes"] = list(self.doc["nodes"])
        self._sync_from_tables()
        self.doc.pop("_old_nodes", None)
        try:
            with open(self.path, "w", encoding="utf-8") as f:
                f.write(dump_pipeline(self.doc))
            QMessageBox.information(self, "已保存", self.path)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "保存失败", str(e))

    # ── 编辑 ────────────────────────────────────────────────────────
    def _edit_params(self, row, col):
        if col != 3 or not self.doc:
            return
        nid = (self.tb_nodes.item(row, 0).text() or "").strip()
        node = next((n for n in self.doc["nodes"] if n["id"] == nid), None)
        if node is None:
            return
        dlg = ParamDialog(self, node.get("params") or [])
        if dlg.exec_() == QDialog.Accepted:
            node["params"] = dlg.value()
            self.tb_nodes.setItem(row, 3, QTableWidgetItem(
                "; ".join("%s=%s" % (k, v) for k, v in node["params"]) or "—"))

    def _add_node(self):
        if not self.doc:
            return
        nid, ok = QInputDialog.getText(self, "新增节点", "NodeId（唯一，如 n_my_node）：")
        if not ok or not nid.strip():
            return
        mod, ok2 = QInputDialog.getText(self, "新增节点", "module（Python/Kotlin 注册名）：")
        if not ok2 or not mod.strip():
            return
        self.doc["nodes"].append({"id": nid.strip(), "name": nid.strip(),
                                  "module": mod.strip(), "params": []})
        self._fill()

    def _del_node(self):
        if not self.doc:
            return
        row = self.tb_nodes.currentRow()
        if row < 0:
            return
        nid = (self.tb_nodes.item(row, 0).text() or "").strip()
        if QMessageBox.question(self, "删除节点", "删除 %s（相关连线也会删）？" % nid) != QMessageBox.Yes:
            return
        self.doc["nodes"] = [n for n in self.doc["nodes"] if n["id"] != nid]
        self.doc["links"] = [l for l in self.doc["links"] if l[0] != nid and l[2] != nid]
        self._fill()

    def _move_node(self, delta):
        if not self.doc:
            return
        row = self.tb_nodes.currentRow()
        j = row + delta
        if row < 0 or not (0 <= j < len(self.doc["nodes"])):
            return
        ns = self.doc["nodes"]
        ns[row], ns[j] = ns[j], ns[row]
        self._fill()
        self.tb_nodes.setCurrentCell(j, 0)

    def _add_link(self):
        if not self.doc:
            return
        ids = [n["id"] for n in self.doc["nodes"]]
        if len(ids) < 2:
            return
        src, ok = QInputDialog.getItem(self, "连线", "Source：", ids, 0, False)
        if not ok:
            return
        dst, ok = QInputDialog.getItem(self, "连线", "Target：", ids, 0, False)
        if not ok:
            return
        self.doc["links"].append((src, "out", dst, "in"))
        self._fill()

    def _del_link(self):
        if not self.doc:
            return
        row = self.tb_links.currentRow()
        if 0 <= row < len(self.doc["links"]):
            self.doc["links"].pop(row)
            self._fill()

    # ── 校验 ────────────────────────────────────────────────────────
    def _validate(self):
        if not self.doc:
            return
        self.doc["_old_nodes"] = list(self.doc["nodes"])
        self._sync_from_tables()
        self.doc.pop("_old_nodes", None)
        d = self.doc
        ids = [n["id"] for n in d["nodes"]]
        msgs = []
        if len(set(ids)) != len(ids):
            msgs.append("NodeId 有重复")
        for n in d["nodes"]:
            if not n["module"]:
                msgs.append("%s 缺少 module" % n["id"])
        indeg = {i: 0 for i in ids}
        linked = set()
        for s, _sp, t, _tp in d["links"]:
            if s not in indeg or t not in indeg:
                msgs.append("连线指向不存在的节点：%s → %s" % (s, t))
                continue
            if s == t:
                msgs.append("自环：%s" % s)
            indeg[t] += 1
            linked.add(s)
            linked.add(t)
        if len(ids) > 1:
            for i in ids:
                if i not in linked:
                    msgs.append("孤立节点（未连线，会落在 Layer0 并行执行）：%s" % i)
            roots = [i for i, v in indeg.items() if v == 0]
            if len(roots) > 1:
                msgs.append("ℹ 入口节点 %d 个：%s" % (len(roots), ", ".join(roots[:6])))
        QMessageBox.information(self, "校验结果",
                                "\n".join(msgs) if msgs else "结构检查通过（无重复/无悬空连线）")
