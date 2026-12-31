package com.chin.stockanalysis.strategy.trade.ui

import android.app.AlertDialog
import android.content.Context
import android.graphics.Color
import android.util.Log
import android.view.View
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
        // 2026-12-10 用户口径：选股/做T/竞价只发文字，不再画图/出表。
        if (label.contains("选股结果") || label.contains("做T")) {
            renderPickText(ctx, root, body)
            dialog(ctx, label, body)
            return
        }
        if (label.contains("竞价")) {
            renderAuctionText(ctx, root, body)
            dialog(ctx, label, body)
            return
        }
        // 2026-10-31 用户口径：下载完直接出图；先图后表，图看形状、表看精确值。
        if (!renderSections(ctx, root, body, "每个数值列一张图、各用各的刻度；单图可左右/上下滑动，表格单独横滑")) {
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
                "一指标一图、各用各的刻度；单图可左右/上下滑动，表格单独横滑")) {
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

    /** 表 → 图（折叠）→ 注释的统一渲染；下载弹窗与通知内联页共用。
     *  2026-11-10 真机实测修复：原来先铺 2~3 张 230dp 大图，表格被完全挤出首屏
     *  （工作台统计 3 张图占满一屏、板块资金流强度只露出表头、板块位置映射只剩一列板块名）。
     *  改为表格优先出、图表收进折叠区默认收起、点标题展开（APK 规范 §2：不加三角）。 */
    private fun renderSections(
        ctx: Context,
        root: JSONObject,
        body: LinearLayout,
        note: String
    ): Boolean {
        val p = QuantUiKit.LIGHT
        val sections = workbenchSections(root) ?: extract(root)
        if (sections.isEmpty()) return false
        // ① 表格先出：下载完首屏就能看到数据
        for ((title, sec) in sections) {
            body.addView(TextView(ctx).apply {
                text = title + if (sec.first.size >= 5) "（表格可左右滑动）" else ""
                textSize = 11.5f
                setTypeface(typeface, android.graphics.Typeface.BOLD)
                setTextColor(Color.parseColor("#6A1B9A"))
                setPadding(0, dp(ctx, 8), 0, dp(ctx, 3))
            })
            val w = widths(sec.first, sec.second)
            val t = QuantUiKit.table(ctx, p, sec.first, w, body)
            for (r in sec.second) t.addView(QuantUiKit.row(ctx, p, r, w))
        }
        // ② 图表区：**已按用户口径移除**（2026-12-16）。
        // 原来这里渲染「图表（3 张，点开查看）」折叠块，但：
        //   · 图表本身点开后看不了（折叠区里的图渲染异常/不完整）；
        //   · 当前内容**已经可以保存长图为图片**（走长图保存），折叠图表是冗余入口；
        //   · 用户此前明确要求去掉这个图表入口。
        // 表格 + 注释保留（表格才是信息本体）。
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

    private fun originalTextView(ctx: Context, text: String): View {
        val tv = TextView(ctx).apply {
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
        // 原文可能超宽：只让这一块自己横滚，不再把整个弹窗撑宽
        return HorizontalScrollView(ctx).apply {
            isHorizontalScrollBarEnabled = true
            addView(tv, FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            ))
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            )
        }
    }

    // ── 解析 ──

    /**
     * 2026-11-09 用户报「工作台统计数据都压缩在一起」：workbench_stats.json 是多段聚合 JSON，
     * 原 extract() 只认 items/rows 形态 → 整个文件掉进「字段:值」兜底，所有段落压成一坨。
     * 这里显式拆段（与 APK 统计页同源口径）；非统计文件返回 null 走原 extract()。
     */
    private fun workbenchSections(root: JSONObject): List<Pair<String, Pair<List<String>, List<List<String>>>>>? {
        if (!root.has("by_period") && !root.has("patrol")) return null
        val out = ArrayList<Pair<String, Pair<List<String>, List<List<String>>>>>()
        fun add(title: String, header: List<String>, rows: List<List<String>>) {
            if (rows.isNotEmpty()) out.add(title to (header to rows))
        }
        fun d(v: Double, f: String = "%.2f"): String = if (v.isNaN()) "—" else String.format(f, v)
        fun arr(title: String, a: JSONArray?) {
            if (a != null && a.length() > 0) arraySection(a)?.let { out.add(title to it) }
        }
        arr("📊 各周期胜率/盈亏比", root.optJSONArray("by_period"))
        arr("👥 账户统计（未实现浮盈口径）", root.optJSONArray("by_account"))
        root.optJSONObject("signal_types")?.let { st ->
            val h = listOf("信号类型", "N", "均值%", "赚率%", "盈亏比")
            val rows = ArrayList<List<String>>()
            val ks = st.keys()
            while (ks.hasNext()) {
                val k = ks.next()
                val o = st.optJSONObject(k) ?: continue
                rows.add(listOf(
                    k, o.optInt("n").toString(),
                    d(o.optDouble("avg%")), String.format("%.1f", o.optDouble("win%")),
                    if (o.isNull("pl")) "—" else String.format("%.2f", o.optDouble("pl")),
                ))
            }
            add("🧭 信号类型对照（前向 D+5）", h, rows)
        }
        root.optJSONArray("patrol")?.let { pa ->
            val h = listOf("名称", "代码", "周期", "入选日", "成本", "5日最高%", "回撤%", "判")
            val rows = ArrayList<List<String>>()
            for (i in 0 until minOf(pa.length(), 15)) {
                val o = pa.optJSONObject(i) ?: continue
                rows.add(listOf(
                    o.optString("name"), o.optString("code").takeLast(6), o.optString("period"),
                    o.optString("asof") + " " + o.optString("entry_time"),
                    String.format("%.2f", o.optDouble("entry")),
                    d(o.optDouble("max_gain%", Double.NaN), "%+.1f"),
                    d(o.optDouble("max_dd%", Double.NaN), "%+.1f"),
                    o.optString("judge"),
                ))
            }
            add("🔍 信号巡诊（D+1~D+5 · 前15行）", h, rows)
        }
        root.optJSONObject("dividend")?.let { dv ->
            dv.optJSONArray("top")?.let { ta ->
                val h = listOf("名称", "代码", "现价", "股息率", "级", "pos60")
                val rows = ArrayList<List<String>>()
                for (i in 0 until minOf(ta.length(), 10)) {
                    val o = ta.optJSONObject(i) ?: continue
                    rows.add(listOf(
                        o.optString("name"), o.optString("code"),
                        d(o.optDouble("price")), String.format("%.2f%%", o.optDouble("div_yield")),
                        o.optString("grade"), d(o.optDouble("pos60", Double.NaN)),
                    ))
                }
                add("💰 高息命中名单（前10）", h, rows)
            }
            dv.optJSONArray("picks")?.let { pk ->
                val h = listOf("名称", "代码", "级", "入选日", "成本", "现价", "股息率")
                val rows = ArrayList<List<String>>()
                for (i in 0 until pk.length()) {
                    val o = pk.optJSONObject(i) ?: continue
                    rows.add(listOf(
                        o.optString("name"), o.optString("code"), o.optString("grade"),
                        o.optString("since"),
                        d(o.optDouble("entry_price")), d(o.optDouble("price")),
                        String.format("%.2f%%", o.optDouble("div_yield")),
                    ))
                }
                add("💰 高息精选（≤5只·每10交易日跟踪）", h, rows)
            }
        }
        root.optJSONObject("radar")?.optJSONArray("track")?.let { tk ->
            val h = listOf("名称", "代码", "得分", "入榜日", "入榜价", "现价", "至今", "榜后5日")
            val rows = ArrayList<List<String>>()
            for (i in 0 until minOf(tk.length(), 10)) {
                val o = tk.optJSONObject(i) ?: continue
                rows.add(listOf(
                    o.optString("name"), o.optString("code").takeLast(6),
                    String.format("%.0f", o.optDouble("score")),
                    o.optString("listed_date").ifBlank { "今日上榜" },
                    d(o.optDouble("entry", Double.NaN)), d(o.optDouble("now", Double.NaN)),
                    d(o.optDouble("total_chg%", Double.NaN), "%+.1f"),
                    o.optJSONObject("fwd")?.let { d(it.optDouble("chg%", Double.NaN), "%+.1f") } ?: "—",
                ))
            }
            add("📡 雷达 TOP10（入榜后5日走势）", h, rows)
        }
        root.optJSONObject("first_limit")?.optJSONObject("rows")?.let { fr ->
            val h = listOf("窗口", "买入口径", "n", "D+1胜", "5日最高", "D+5胜", "D+5均", "中位", "连2板", "连3板")
            val rows = ArrayList<List<String>>()
            val ks = fr.keys()
            while (ks.hasNext()) {
                val w = ks.next()
                val wObj = fr.optJSONObject(w) ?: continue
                val ek = wObj.keys()
                while (ek.hasNext()) {
                    val e = ek.next()
                    val s = wObj.optJSONObject(e) ?: continue
                    rows.add(listOf(
                        "近" + w.removePrefix("W") + "日",
                        e.replace("E1_", "涨停价·").replace("E2_", "次日开盘·"),
                        s.optInt("n").toString(),
                        String.format("%.1f%%", s.optDouble("d1_win%")),
                        String.format("%.1f%%", s.optDouble("hi5_win%")),
                        String.format("%.1f%%", s.optDouble("d5_win%")),
                        String.format("%+.2f%%", s.optDouble("avg_d5%")),
                        String.format("%+.2f%%", s.optDouble("med_d5%")),
                        String.format("%.1f%%", s.optDouble("lian2%")),
                        String.format("%.1f%%", s.optDouble("lian3%")),
                    ))
                }
            }
            add("🚀 首板实绩（第一次涨停·D+1~D+5）", h, rows)
        }
        // 2026-11-10 用户需求①：年度温度计（连板率 + 合格/良/优秀率）
        root.optJSONObject("first_limit")?.optJSONObject("by_year")?.let { byYear ->
            val h = listOf("年份", "n", "合格率", "良率", "优秀率", "优(持有)", "连2板", "连3板", "D5胜", "均D5")
            val rows = ArrayList<List<String>>()
            val ks = byYear.keys()
            while (ks.hasNext()) {
                val y = ks.next()
                val e1 = byYear.optJSONObject(y)?.optJSONObject("E1") ?: continue
                rows.add(listOf(
                    y, e1.optInt("n").toString(),
                    String.format("%.1f%%", e1.optDouble("qual%")),
                    String.format("%.1f%%", e1.optDouble("good%")),
                    String.format("%.1f%%", e1.optDouble("exc%")),
                    String.format("%.1f%%", e1.optDouble("hold_exc%")),
                    String.format("%.1f%%", e1.optDouble("lian2%")),
                    String.format("%.1f%%", e1.optDouble("lian3%")),
                    String.format("%.1f%%", e1.optDouble("d5_win%")),
                    String.format("%+.2f%%", e1.optDouble("avg_d5%"))
                ))
            }
            add("🌡 首板年度温度计（2008~今）", h, rows)
        }
        return if (out.isEmpty()) null else out
    }

    /**
     * 2026-11-10 用户需求⑦：原来只认 `items` 对象 + 5 个固定数组键
     *（rows/cards/picks/list/funds），其它下载文件的数据整段被丢掉：
     *   雷达 `ambush_top5.json` 的 `items` 是数组 → 10 只票全不显示；
     *   板块位置 `ambush_boards/avoid_boards`、资金流 `top/bottom/ambush/avoid`、
     *   `sectors`/`codes` 这类 map-of-object → 弹窗只剩 3 行时间戳。
     * 现在通用化：① items 对象/数组 ② 顶层任意数组 ③ 顶层 map-of-object ④ 文件信息摘要。
     */
    fun extract(root: JSONObject): List<Pair<String, Pair<List<String>, List<List<String>>>>> {
        val out = ArrayList<Pair<String, Pair<List<String>, List<List<String>>>>>()
        var standardSections = 0
        // ① items = 段对象（推送表 / 通知）
        root.optJSONObject("items")?.let { items ->
            val ks = items.keys()
            while (ks.hasNext()) {
                val k = ks.next()
                val o = items.optJSONObject(k) ?: continue
                val sec = sectionOf(o) ?: continue
                out.add((o.optString("title").ifBlank { k }) to sec)
                standardSections++
            }
        }
        // ② items = 数组（雷达 TOP10 等）
        root.optJSONArray("items")?.let { a ->
            arraySection(a)?.let { out.add((root.optString("title").ifBlank { "清单" }) to it) }
        }
        // ③ 顶层 map-of-object（codes / sectors / inputs 等），最多 200 行防弹窗卡死。
        //    2026-11-10 真机修复：提前到标量数组**之前** —— board_pos_map.json 的 codes
        //    (5659 条) 原来是最后一张表，用户得先滚过 31 行板块名单才看得到主数据。
        val ks2 = root.keys()
        while (ks2.hasNext()) {
            val k = ks2.next()
            if (k == "items") continue
            val o = root.optJSONObject(k) ?: continue
            val sec = mapSection(o, maxRows = 200) ?: continue
            out.add("$k（前${sec.second.size}条）" to sec)
        }
        // ④ 顶层任意 JSONArray（不限白名单键）
        val ks = root.keys()
        while (ks.hasNext()) {
            val k = ks.next()
            if (k == "items") continue
            val a = root.optJSONArray(k) ?: continue
            val sec = arraySection(a) ?: continue
            out.add(k to sec)
        }
        // ⑤ 文件信息（生成时间/范围/计数）：标量 + 嵌套规模，不再空白一片。
        //    ⚠ push_latest.json 已有标准两段（选股主表 + 做T计划）时**不追加**——
        //    用户口径：推送表只保留这两段，别再冒出第三段。
        if (standardSections == 0) kvSection(root)?.let { out.add("文件信息" to it) }
        return out
    }

    /** {代码/板块: {字段: 值}} → 表（首列=键，其余=子字段）。
     *  2026-11-10 真机修复：原来「只要有一个值不是 JSONObject 就整表放弃」，
     *  导致 board_pos_map.json 的 codes（5659 条）完全不展开，1.2MB 只显示一列板块名。
     *  现在跳过非对象项、数组/嵌套值按紧凑 JSON 文本显示，大表取前 maxRows 条。 */
    private fun mapSection(o: JSONObject, maxRows: Int): Pair<List<String>, List<List<String>>>? {
        if (o.length() == 0) return null
        val keys = o.keys().asSequence().filter { o.opt(it) is JSONObject }.take(maxRows).toList()
        if (keys.isEmpty()) return null
        val cols = LinkedHashSet<String>()
        for (k in keys) {
            val sub = o.optJSONObject(k) ?: continue
            sub.keys().asSequence().forEach { cols.add(it) }
        }
        val colList = cols.take(MAX_COLS).toList()
        if (colList.isEmpty()) return null
        val header = listOf("键") + colList
        val rows = keys.map { k ->
            val sub = o.optJSONObject(k)
            listOf(k) + colList.map { c ->
                val v = sub?.opt(c)
                if (v == null) "" else when (v) {
                    is JSONArray, is JSONObject -> v.toString().take(80)
                    else -> v.toString()
                }
            }
        }
        return header to rows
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
        // 2026-11-10 审计修复：弹窗每格 new 一个 TextView、无 RecyclerView，
        // MAX_ROWS=10000 会让顶层大数组直接 ANR/OOM。表格最多 200 行足够看。
        val cap = 200
        val first = a.optJSONObject(0)
            ?: return listOf("值") to (0 until minOf(a.length(), cap)).map { listOf(a.optString(it)) }
        val cols = first.keys().asSequence().take(MAX_COLS).toList()
        if (cols.isEmpty()) return null
        val rows = (0 until minOf(a.length(), cap)).map { i ->
            val o = a.optJSONObject(i) ?: JSONObject()
            cols.map { c -> o.optString(c) }
        }
        return cols to rows
    }

    private fun kvSection(o: JSONObject): Pair<List<String>, List<List<String>>>? {
        // 2026-11-10：嵌套对象/数组不再直接跳过，给出「N 条 / N 项」摘要，
        // 避免下载弹窗只剩几个时间戳、看起来像没下到数据。
        val ks = o.keys().asSequence().take(MAX_COLS + 6).toList()
        if (ks.isEmpty()) return null
        val rows = ks.map { k ->
            val v = o.opt(k)
            val s = when (v) {
                is JSONObject -> "对象 · ${v.length()} 项"
                is JSONArray -> "数组 · ${v.length()} 条"
                else -> o.optString(k)
            }
            listOf(k, s)
        }
        return listOf("字段", "值") to rows
    }

    // ── UI ──

    /** 选股结果：只读 items.picks + items.tplan，纯文字，可点名称/代码进详情。 */
    private fun renderPickText(ctx: Context, root: JSONObject, body: LinearLayout) {
        val items = root.optJSONObject("items")
        body.addView(TextView(ctx).apply {
            text = "📋 选股结果 · asof=${root.optString("asof").ifBlank { "?" }}"
            textSize = 12f; setTypeface(typeface, android.graphics.Typeface.BOLD)
            setTextColor(Color.parseColor("#0D47A1")); setPadding(0, 0, 0, dp(ctx, 4))
        })
        val picks = items?.optJSONObject("picks")
        val hdr = picks?.optJSONArray("header")
        val rows = picks?.optJSONArray("rows")
        fun idx(vararg names: String): Int {
            if (hdr == null) return -1
            for (n in names) for (i in 0 until hdr.length()) if (hdr.optString(i) == n) return i
            return -1
        }
        val iName = idx("名称"); val iCode = idx("代码", "股票代码")
        val iPeriod = idx("周期"); val iPrice = idx("入选价", "低吸区", "现价")
        val iSrc = idx("来源", "信号")
        if (rows == null || rows.length() == 0) {
            body.addView(info(ctx, "今日尚未选股（不展示隔夜复用数据）"))
        } else {
            for (i in 0 until rows.length()) {
                val r = rows.optJSONArray(i) ?: continue
                val name = if (iName >= 0) r.optString(iName) else ""
                val code = if (iCode >= 0) r.optString(iCode) else ""
                val line = buildString {
                    append(if (name.isBlank()) code else "$name  $code")
                    if (iPeriod >= 0) append(" · ").append(r.optString(iPeriod))
                    if (iPrice >= 0) append(" · 入选价 ").append(r.optString(iPrice))
                    if (iSrc >= 0) append(" · ").append(r.optString(iSrc))
                }
                body.addView(clickRow(ctx, line, code, name))
            }
        }
        val tplan = items?.optJSONObject("tplan")
        val th = tplan?.optJSONArray("header"); val tr = tplan?.optJSONArray("rows")
        body.addView(TextView(ctx).apply {
            text = "⏱ 做T消息"
            textSize = 12f; setTypeface(typeface, android.graphics.Typeface.BOLD)
            setTextColor(Color.parseColor("#00695C")); setPadding(0, dp(ctx, 8), 0, dp(ctx, 4))
        })
        if (th == null || tr == null || tr.length() == 0) {
            body.addView(info(ctx, "今日暂无做T计划"))
        } else {
            fun ti(n: String): Int = (0 until th.length()).firstOrNull { th.optString(it) == n } ?: -1
            val nI = ti("名称"); val cI = ti("代码"); val loI = ti("低吸"); val hiI = ti("高抛")
            for (i in 0 until tr.length()) {
                val r = tr.optJSONArray(i) ?: continue
                val name = if (nI >= 0) r.optString(nI) else ""
                val code = if (cI >= 0) r.optString(cI) else ""
                val line = buildString {
                    append(if (name.isBlank()) code else "$name  $code")
                    if (loI >= 0) append(" · 低吸 ").append(r.optString(loI))
                    if (hiI >= 0) append(" · 高抛 ").append(r.optString(hiI))
                }
                body.addView(clickRow(ctx, line, code, name))
            }
        }
    }

    /** 竞价龙头：纯文字，名称/代码可点进详情。 */
    private fun renderAuctionText(ctx: Context, root: JSONObject, body: LinearLayout) {
        body.addView(TextView(ctx).apply {
            text = "🎯 竞价龙头 · asof=${root.optString("asof").ifBlank { "?" }}"
            textSize = 12f; setTypeface(typeface, android.graphics.Typeface.BOLD)
            setTextColor(Color.parseColor("#0D47A1")); setPadding(0, 0, 0, dp(ctx, 4))
        })
        val arr = root.optJSONArray("leaders") ?: root.optJSONArray("list")
        if (arr == null || arr.length() == 0) {
            body.addView(info(ctx, "无竞价龙头数据")); return
        }
        // 2026-12-30：标记 PC 9:25「稳定层低吸直达」pipeline 选中标的（APK 只消费 PC 结果）
        val directCodes = HashSet<String>()
        val directDoc = runCatching {
            java.io.File(ctx.filesDir, "auction_direct.json").readText()
        }.getOrNull()
        if (directDoc != null) {
            runCatching {
                val hits = org.json.JSONObject(directDoc).optJSONArray("hits") ?: org.json.JSONArray()
                for (k in 0 until hits.length()) {
                    val c = hits.optJSONObject(k)?.optString("code", "") ?: continue
                    if (c.length >= 6) directCodes.add(c.takeLast(6))
                }
            }
        }
        if (directCodes.isNotEmpty()) {
            body.addView(info(ctx, "⏱ 低吸直达命中 ${directCodes.size} 只（gap≥2% + 粘合≤4%）"))
        }
        for (i in 0 until arr.length()) {
            val o = arr.optJSONObject(i) ?: continue
            val code = o.optString("code").ifBlank { o.optString("secid") }
            val bare = code.takeLast(6)
            val rawName = o.optString("name")
            val name = if (rawName.isBlank() || rawName == bare)
                com.chin.stockanalysis.util.StockNameFix.nameOf(code, bare)
            else rawName
            val gap = o.opt("gap_pct")
            val fwd = o.optJSONObject("fwd")
            val direct: Boolean = directCodes.contains(bare)
                || (o.optJSONObject("extra")?.optBoolean("auction_direct") == true)
                || o.optString("reason", "").contains("竞价低吸直达")
            val line = buildString {
                if (direct) append("⏱低吸直达 ")
                append(name).append("  ").append(code)
                if (gap != null) append(" · 竞价 ").append(gap)
                if (fwd != null) {
                    val maxHi = fwd.opt("max_hi%")
                    if (maxHi != null) append(" · D+5最高 ").append(maxHi).append("%")
                    for (d in 1..5) {
                        val day = fwd.optJSONObject("d$d") ?: break
                        val hi = day.opt("hi%") ?: continue
                        append("\n    D+").append(d).append(" 高 ").append(hi).append("%")
                        val lo = day.opt("lo%")
                        if (lo != null) append(" / 低 ").append(lo).append("%")
                    }
                }
            }
            body.addView(clickRow(ctx, line, code, name))
        }
        body.addView(info(ctx, "点股票名称/代码可直接进详情页；仅文字，不再发表格或图。"))
    }

    private fun clickRow(ctx: Context, text: String, code: String, name: String): TextView =
        TextView(ctx).apply {
            this.text = text
            textSize = 12.5f
            setTextColor(Color.parseColor("#1565C0"))
            setPadding(0, dp(ctx, 3), 0, dp(ctx, 3))
            isClickable = true
            setOnClickListener {
                var c: android.content.Context? = ctx
                while (c is android.content.ContextWrapper && c !is android.app.Activity) c = c.baseContext
                val act = c as? androidx.fragment.app.FragmentActivity
                if (act != null) {
                    com.chin.stockanalysis.ui.StockDetailNavigator.navigateFromActivity(act, code, name)
                } else {
                    android.widget.Toast.makeText(ctx, "请在 App 内打开详情", android.widget.Toast.LENGTH_SHORT).show()
                }
            }
        }

    private fun dialog(ctx: Context, label: String, body: LinearLayout) {
        // 2026-11-08 用户口径：原来外层再套 HorizontalScrollView，宽表会把整个弹窗撑宽，
        // 看一张图得把整页左右拖。现在弹窗只保留纵向滚动；宽表由 QuantUiKit.table 自己横滚，
        // 每张图由 JsonChartView.wrap 自带双向滚动，三者互不干扰。
        val inner = ScrollView(ctx).apply {
            isFillViewport = false
            addView(body, FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.WRAP_CONTENT))
        }
        AlertDialog.Builder(ctx)
            .setTitle(label)
            .setView(inner)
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

    /**
     * 2026-11-09 用户报「下载弹窗表格都挤在一起」：原来 >4 列一律 74dp 固定宽，
     * 19 列主表的长文本列（低吸区间/入选理由等）被硬塞进 74dp 格子。
     * 改为按每列最长的内容估算宽度（CJK≈1 单位、ASCII≈0.6），夹在 [40,170]dp。
     * 表格仍由 QuantUiKit.table 内部横滚，弹窗宽度不变。
     */
    private fun widths(header: List<String>, rows: List<List<String>>): IntArray {
        fun units(s: String): Double = s.sumOf {
            if (it.code > 0x2E80) 1.0 else 0.6   // CJK/全角按 1，半角按 0.6
        }
        return IntArray(header.size) { i ->
            var maxU = units(header.getOrNull(i).orEmpty())
            for (r in rows) maxU = maxOf(maxU, units(r.getOrNull(i).orEmpty().take(60)))
            (40 + maxU * 6.5).toInt().coerceIn(40, 170)
        }
    }

    private fun dp(ctx: Context, v: Int): Int =
        (v * ctx.resources.displayMetrics.density).toInt()
}
