package com.chin.stockanalysis.strategy.trade.ui

import android.app.AlertDialog
import android.content.Context
import android.graphics.Color
import android.util.Log
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

/**
 * 下载结果弹窗（2026-10-31 用户需求）。
 *
 * 原来「远程 → 下载」点完只在上方 hint 里留一行「✅ 已下载 xxx.json」+ 一行摘要，
 * 用户看不到下下来的是什么。这里把落盘 JSON 自动展开成表格弹窗：
 * - `items` 下每个 key（pick / signal / holdings …）按 `header + rows` 出一张表；
 * - 顶层 `rows` / `cards` / `picks` / `list` 数组按首行对象的字段名做表头；
 * - 单层对象退化成「字段 / 值」两列表；
 * - 非 JSON（如 kline_store.db）或内存导入（quant_holdings）只提示文件名与结果文本。
 */
object DownloadResultView {

    private const val MAX_ROWS = 10000
    private const val MAX_COLS = 1000

    fun show(ctx: Context, label: String, fileName: String?, msg: String) {
        val body = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(ctx, 6), dp(ctx, 4), dp(ctx, 6), dp(ctx, 4))
        }
        body.addView(TextView(ctx).apply {
            text = headline(ctx, msg, fileName)
            textSize = 11.5f
            setTextColor(Color.parseColor("#37474F"))
            setPadding(0, 0, 0, dp(ctx, 4))
        })
        val f = fileName?.let { File(ctx.filesDir, it) }
        if (f == null || !f.exists() || f.length() < 4L) {
            body.addView(info(ctx, if (fileName == null)
                "该通道不落文件，结果见上面的提示。"
            else "文件 $fileName 未落盘（可能是内存导入通道），结果见上面的提示。"))
            dialog(ctx, label, body)
            return
        }
        if (!f.name.endsWith(".json", true)) {
            body.addView(info(ctx, "已落盘：%s（%.1f MB），非 JSON 不展开明细"
                .format(f.name, f.length() / 1024.0 / 1024.0)))
            dialog(ctx, label, body)
            return
        }
        val txt = runCatching { f.readText() }.getOrNull().orEmpty()
        val root = runCatching { JSONObject(txt) }.getOrNull()
        if (root == null) {
            body.addView(info(ctx, "JSON 解析失败，前 400 字：\n" + txt.take(400)))
            dialog(ctx, label, body)
            return
        }
        // 2026-10-31 用户口径：下载完直接出图；先图后表，图看形状、表看精确值。
        if (!renderSections(ctx, root, body, "已完整展开(可上下 + 左右滑动查看全部行列)")) {
            body.addView(info(ctx, "文件结构（无可展示数组）：" +
                root.keys().asSequence().joinToString(" / ")))
        }
        dialog(ctx, label, body)
    }

    /**
     * 2026-11-07：通知页复用「远程 → 下载」的图表化能力。
     * 结构化 JSON、竖线/制表符表格、字段:值文本都能先出图、再出横滑表格；
     * 原文全文放在最后，不删文字。调用方套 HorizontalScrollView 即可左右滑。
     */
    fun buildInline(
        ctx: Context,
        content: String,
        label: String = "通知数据",
        includeText: Boolean = true
    ): LinearLayout {
        val root = rootOfContent(content, label)
        if (root != null) return buildInlineFromRoot(ctx, root, label, content, includeText)
        val body = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(ctx, 6), dp(ctx, 4), dp(ctx, 6), dp(ctx, 4))
        }
        body.addView(TextView(ctx).apply {
            text = label; textSize = 11.5f
            setTextColor(Color.parseColor("#37474F"))
            setPadding(0, 0, 0, dp(ctx, 4))
        })
        body.addView(info(ctx, "未识别到可图表化的结构化字段，保留原文。"))
        if (includeText) body.addView(originalTextView(ctx, content))
        return body
    }

    /** 已有 JSONObject（如本地 push_latest.json）直接渲染图 → 表 → 原文。 */
    fun buildInlineFromRoot(
        ctx: Context,
        root: JSONObject,
        label: String,
        originalText: String = "",
        includeText: Boolean = true
    ): LinearLayout {
        val body = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(ctx, 6), dp(ctx, 4), dp(ctx, 6), dp(ctx, 4))
        }
        body.addView(TextView(ctx).apply {
            text = label; textSize = 11.5f
            setTypeface(typeface, android.graphics.Typeface.BOLD)
            setTextColor(Color.parseColor("#37474F"))
            setPadding(0, 0, 0, dp(ctx, 4))
        })
        if (!renderSections(ctx, root, body,
                "图看形状、表看精确值；可上下 + 左右滑动查看全部行列")) {
            body.addView(info(ctx, "文件结构（无可展示数组）：" +
                root.keys().asSequence().joinToString(" / ")))
        }
        if (includeText) {
            body.addView(TextView(ctx).apply {
                text = "原文全文"; textSize = 11f
                setTextColor(Color.parseColor("#546E7A"))
                setPadding(0, dp(ctx, 8), 0, dp(ctx, 3))
            })
            body.addView(originalTextView(ctx, originalText.ifBlank { root.toString(2) }))
        }
        return body
    }

    /** 图 → 表 → 注释的统一渲染；下载弹窗与通知内联页共用。 */
    private fun renderSections(
        ctx: Context,
        root: JSONObject,
        body: LinearLayout,
        note: String
    ): Boolean {
        val p = QuantUiKit.LIGHT
        runCatching { JsonChartView.build(ctx, root).forEach { body.addView(it) } }
            .onFailure { Log.w("DownloadResultView", "图表构建失败: ${it.message}") }
        val sections = extract(root)
        if (sections.isEmpty()) return false
        for ((title, sec) in sections) {
            body.addView(TextView(ctx).apply {
                text = title
                textSize = 11.5f
                setTypeface(typeface, android.graphics.Typeface.BOLD)
                setTextColor(Color.parseColor("#6A1B9A"))
                setPadding(0, dp(ctx, 8), 0, dp(ctx, 3))
            })
            val w = widths(sec.first.size)
            val t = QuantUiKit.table(ctx, p, sec.first, w, body)
            for (r in sec.second) t.addView(QuantUiKit.row(ctx, p, r, w))
        }
        body.addView(QuantUiKit.note(ctx, p, note, textSize = 10f, colorHex = p.tip))
        return true
    }

    /** 通知正文兼容三种形态：JSON / 分隔表格 / 字段:值。 */
    private fun rootOfContent(content: String, label: String): JSONObject? {
        val t = content.trim()
        if (t.isBlank()) return null
        val json = runCatching {
            when {
                t.startsWith("{") -> JSONObject(t)
                t.startsWith("[") -> JSONObject().put("rows", JSONArray(t))
                else -> null
            }
        }.getOrNull()
        if (json != null) return json
        val lines = content.lines().map { it.trim() }.filter { it.isNotBlank() }
        val sep = lines.count { it.contains("|") || it.contains("｜") || it.contains("\t") || it.contains("  ") }
        if (sep >= 2) {
            val cols = splitCells(lines.first())
            val rows = lines.drop(1).map { splitCells(it) }.filter { it.isNotEmpty() }
            if (cols.size >= 2 && rows.isNotEmpty()) return sectionRoot(label, cols, rows)
        }
        val kv = ArrayList<List<String>>()
        for (line in lines) {
            val p = listOf("：", ":", "=").map { line.indexOf(it) }.filter { it >= 0 }.minOrNull() ?: continue
            val k = line.substring(0, p).trim().trimStart('·', '-', '•').trim()
            val v = line.substring(p + 1).trim()
            if (k.isNotBlank() && v.isNotBlank()) kv.add(listOf(k, v))
        }
        if (kv.size >= 2) return sectionRoot(label, listOf("字段", "值"), kv)
        return null
    }

    private fun splitCells(line: String): List<String> =
        line.split(Regex("[|｜\\t]|[ ]{2,}")).map { it.trim() }.filter { it.isNotEmpty() }

    private fun sectionRoot(label: String, cols: List<String>, rows: List<List<String>>): JSONObject {
        val h = JSONArray()
        for (c in cols.take(MAX_COLS)) h.put(c)
        val arr = JSONArray()
        for (r in rows.take(MAX_ROWS)) {
            val a = JSONArray()
            for (i in 0 until minOf(cols.size, MAX_COLS)) a.put(r.getOrNull(i).orEmpty())
            arr.put(a)
        }
        val sec = JSONObject().put("title", label).put("header", h).put("rows", arr)
        return JSONObject().put("items", JSONObject().put(label, sec))
    }

    private fun originalTextView(ctx: Context, text: String): TextView = TextView(ctx).apply {
        this.text = text
        textSize = 11f
        setTextColor(Color.parseColor("#333333"))
        typeface = android.graphics.Typeface.MONOSPACE
        setLineSpacing(0f, 1.25f)
        setTextIsSelectable(true)
        layoutParams = LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.WRAP_CONTENT,
            ViewGroup.LayoutParams.WRAP_CONTENT
        )
    }

    // ── 解析 ──

    fun extract(root: JSONObject): List<Pair<String, Pair<List<String>, List<List<String>>>>> {
        val out = ArrayList<Pair<String, Pair<List<String>, List<List<String>>>>>()
        root.optJSONObject("items")?.let { items ->
            val ks = items.keys()
            while (ks.hasNext()) {
                val k = ks.next()
                val o = items.optJSONObject(k) ?: continue
                val sec = sectionOf(o) ?: continue
                out.add((o.optString("title").ifBlank { k }) to sec)
            }
        }
        for (key in listOf("rows", "cards", "picks", "list", "funds")) {
            val a = root.optJSONArray(key) ?: continue
            val sec = arraySection(a) ?: continue
            out.add(key to sec)
        }
        if (out.isEmpty()) {
            kvSection(root)?.let { out.add("字段" to it) }
        }
        return out
    }

    private fun sectionOf(o: JSONObject): Pair<List<String>, List<List<String>>>? {
        val r = o.optJSONArray("rows") ?: return null
        val h = o.optJSONArray("header")
        if (h != null && h.length() > 0) {
            val cols = (0 until minOf(h.length(), MAX_COLS)).map { h.optString(it) }
            val rows = (0 until minOf(r.length(), MAX_ROWS)).map { i ->
                val rowA = r.optJSONArray(i)
                if (rowA != null) (0 until minOf(rowA.length(), cols.size)).map { j -> rowA.optString(j) }
                else emptyList()
            }
            return cols to rows
        }
        return arraySection(r)
    }

    private fun arraySection(a: JSONArray): Pair<List<String>, List<List<String>>>? {
        if (a.length() == 0) return null
        val first = a.optJSONObject(0)
            ?: return listOf("值") to (0 until minOf(a.length(), MAX_ROWS)).map { listOf(a.optString(it)) }
        val cols = first.keys().asSequence().take(MAX_COLS).toList()
        if (cols.isEmpty()) return null
        val rows = (0 until minOf(a.length(), MAX_ROWS)).map { i ->
            val o = a.optJSONObject(i) ?: JSONObject()
            cols.map { c -> o.optString(c) }
        }
        return cols to rows
    }

    private fun kvSection(o: JSONObject): Pair<List<String>, List<List<String>>>? {
        val ks = o.keys().asSequence()
            .filter { k -> val v = o.opt(k); v !is JSONObject && v !is JSONArray }
            .take(MAX_COLS + 6)
            .toList()
        if (ks.isEmpty()) return null
        return listOf("字段", "值") to ks.map { listOf(it, o.optString(it)) }
    }

    // ── UI ──

    private fun dialog(ctx: Context, label: String, body: LinearLayout) {
        val inner = ScrollView(ctx).apply {
            isFillViewport = false
            addView(body, FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.WRAP_CONTENT))
        }
        val outer = HorizontalScrollView(ctx).apply {
            isFillViewport = false
            addView(inner, FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.WRAP_CONTENT))
        }
        AlertDialog.Builder(ctx)
            .setTitle("✅ $label")
            .setView(outer)
            .setPositiveButton("知道了", null)
            .show()
    }

    /** 顶部摘要：下载函数返回的是 JSON 原文（downloadXxx → Result.success(jsonText)），
     *  不要把整段 JSON 当摘要显示，换成「已下载 文件名（N KB）」。 */
    private fun headline(ctx: Context, msg: String, fileName: String?): String {
        val t = msg.trimStart()
        if (t.startsWith("{") || t.startsWith("[")) {
            val f = fileName?.let { File(ctx.filesDir, it) }
            return if (f != null && f.exists())
                "已下载 %s（%.1f KB）".format(fileName, f.length() / 1024.0)
            else "已下载"
        }
        return msg
    }

    private fun info(ctx: Context, s: String): TextView = TextView(ctx).apply {
        text = s
        textSize = 11f
        setTextColor(Color.parseColor("#546E7A"))
        setPadding(0, dp(ctx, 4), 0, dp(ctx, 4))
    }

    private fun widths(n: Int): IntArray = IntArray(n) { if (n <= 4) 96 else 74 }

    private fun dp(ctx: Context, v: Int): Int =
        (v * ctx.resources.displayMetrics.density).toInt()
}
