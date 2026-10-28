package com.chin.stockanalysis.strategy.trade.ui

import android.app.AlertDialog
import android.content.Context
import android.graphics.Color
import android.graphics.Typeface
import java.text.SimpleDateFormat
import android.util.Log
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import androidx.fragment.app.Fragment
import org.json.JSONArray
import org.json.JSONObject
import java.util.Date
import java.util.Locale

/**
 * 历史经验笔记面板（原 EtfDipFragment「经验笔记」Tab，2026-10-20 抽离为独立可复用面板，
 * 现挂载到「统计」页底部）。
 *
 * 数据持久化到 <filesDir>/etf_dip_notes.json（沿用原文件名，保证历史笔记不丢）。
 * 支持分类（死猫跳 / 国家队 / 案例）增删；可在 UI 中一键引用统计结论为笔记。
 */
object EtfNotesPanel {

    private const val TAG = "EtfNotesPanel"
    private const val NOTES_CONTAINER_TAG = "etf_notes_container"

    fun notesFile(ctx: Context) = java.io.File(ctx.filesDir, "etf_dip_notes.json")

    fun noteOf(cat: String, text: String) = JSONObject().apply {
        put("cat", cat); put("text", text)
        put("date", SimpleDateFormat("yyyy-MM-dd", Locale.CHINA).format(Date()))
    }

    fun saveNotes(ctx: Context, list: List<JSONObject>) {
        try {
            val arr = JSONArray()
            list.forEach { arr.put(it) }
            notesFile(ctx).writeText(arr.toString(2))
        } catch (e: Exception) { Log.w(TAG, "保存经验笔记失败: ${e.message}") }
    }

    fun loadNotes(ctx: Context): MutableList<JSONObject> {
        val f = notesFile(ctx)
        if (!f.exists()) seedNotes(ctx)
        return try {
            val arr = JSONArray(f.readText())
            val list = mutableListOf<JSONObject>()
            for (i in 0 until arr.length()) list.add(arr.getJSONObject(i))
            list
        } catch (e: Exception) { mutableListOf() }
    }

    /** 首次进入用 #2 死猫跳/国家队/光迅科技 实证结论预置，便于用户在此基础上补充 */
    fun seedNotes(ctx: Context) {
        val seed = listOf(
            // 2026-10-28 用户口径：所有「死猫跳」合并为一条（原来 3 条占屏）
            noteOf("死猫跳", "【下跌中继】连跌8-9天后若仅弱反弹(首阳≤1.5%)，是下跌中继。实测468例：约90%在20日内跌破连跌段前低，弱反弹日应减仓/做T卖出，不是买入。" +
                "\n【底部反转】关键反直觉：若弱反弹后20日内『前低未破』(最低点没下移)，则是底部反转而非死猫跳！该子集(n=44)历史20日均值+20.8%、胜率100%。→ 前低未破且满20日=确认底部，应持有/加仓，切勿在弱反弹日割肉。详见「死猫跳统计」页。" +
                "\n【怎么做T】弱反弹日(首阳≤1.5%)卖出，等跌破前低(20日内约90%会破)再回补。反弹第1-2天量能若继续萎缩，中继确认。"),
            noteOf("国家队出手", "国家队(汇金/证金+沪深300ETF)通常在指数暴跌、破关键支撑、尾盘放量恐慌时出手护盘，多为下午至收盘前。护盘是稳指数不是抄底个股；死猫跳股票上的国家队买单只是暂时托底，不构成反转，应借反弹减仓而非加仓。"),
            noteOf("光迅科技案例", "光迅科技10-13为+4.06%强反弹(非弱反弹≤1.5%)，不满足死猫跳定义，故账户页死猫跳诊断显示『未命中』。若属连跌后弱反弹，历史90%概率继续探底；弱反弹日应减仓/做T卖出而非持仓不动。")
        )
        saveNotes(ctx, seed)
    }

    /** 构建笔记页内容（LinearLayout，由宿主 ScrollView 滚动）；追加到「统计」页底部。 */
    fun buildNotesPage(fragment: Fragment): LinearLayout {
        val ctx = fragment.requireContext()
        val page = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(ctx, 4), dp(ctx, 8), dp(ctx, 4), dp(ctx, 8))
        }
        page.addView(sectionTitle(ctx, "📒 历史经验笔记（死猫跳 / 国家队 / 案例）"))
        val listContainer = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            tag = NOTES_CONTAINER_TAG
        }
        page.addView(listContainer)
        // 2026-10-22：A=打包的 docs/选股思路 文档笔记；B=PC 可推送的 experience_notes.json
        page.addView(buildExperienceSection(fragment))
        page.addView(TextView(ctx).apply {
            text = "➕ 添加一条经验"; textSize = 13f; setTextColor(Color.parseColor("#58A6FF"))
            setPadding(dp(ctx, 8), dp(ctx, 8), dp(ctx, 8), dp(ctx, 8))
            setOnClickListener { showAddNoteDialog(fragment) }
        })
        renderNotes(fragment, listContainer)
        return page
    }

    /** 供外部（如「死猫跳统计」页）以预填内容唤起新增 */
    fun addNoteFrom(fragment: Fragment, cat: String, text: String) {
        val ctx = fragment.requireContext()
        val list = loadNotes(ctx); list.add(0, noteOf(cat, text)); saveNotes(ctx, list)
        rebuildNotes(fragment)
    }

    private fun renderNotes(fragment: Fragment, container: LinearLayout) {
        container.removeAllViews()
        val ctx = fragment.requireContext()
        val notes = mergeDeathCat(ctx, loadNotes(ctx))
        if (notes.isEmpty()) {
            container.addView(TextView(ctx).apply {
                text = "（暂无记录，点上方「➕ 添加一条经验」补充）"
                setTextColor(Color.parseColor("#8A8F98")); textSize = 12f
                setPadding(dp(ctx, 8), dp(ctx, 8), dp(ctx, 8), dp(ctx, 8))
            })
            return
        }
        notes.forEachIndexed { idx, n ->
            val card = LinearLayout(ctx).apply {
                orientation = LinearLayout.VERTICAL
                setPadding(dp(ctx, 8), dp(ctx, 6), dp(ctx, 8), dp(ctx, 6))
                setBackgroundColor(Color.parseColor("#161B22"))
                layoutParams = LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
                ).apply { setMargins(dp(ctx, 0), dp(ctx, 4), dp(ctx, 0), dp(ctx, 4)) }
            }
            // 2026-10-28 用户口径：默认只显示标题，点标题展开正文（折叠）
            val titleBase = "🏷 ${n.optString("cat", "")}  ·  ${n.optString("date", "")}"
            val bodyTv = TextView(ctx).apply {
                text = n.optString("text", ""); textSize = 12f
                setTextColor(Color.parseColor("#E6EDF3")); setPadding(dp(ctx, 2), dp(ctx, 4), dp(ctx, 2), dp(ctx, 4))
                visibility = View.GONE
            }
            val delTv = TextView(ctx).apply {
                text = "🗑 删除"; textSize = 11f; setTextColor(Color.parseColor("#8A8F98"))
                setPadding(dp(ctx, 2), dp(ctx, 2), dp(ctx, 2), dp(ctx, 2))
                visibility = View.GONE
                setOnClickListener {
                    val list = mergeDeathCat(ctx, loadNotes(ctx))
                    if (idx < list.size) { list.removeAt(idx); saveNotes(ctx, list); renderNotes(fragment, container) }
                }
            }
            val headTv = TextView(ctx).apply {
                text = "▸ $titleBase"
                textSize = 12f; setTypeface(null, Typeface.BOLD)
                setTextColor(Color.parseColor("#58A6FF")); setPadding(dp(ctx, 2), dp(ctx, 2), dp(ctx, 2), dp(ctx, 2))
                setOnClickListener {
                    val show = bodyTv.visibility != View.VISIBLE
                    bodyTv.visibility = if (show) View.VISIBLE else View.GONE
                    delTv.visibility = if (show) View.VISIBLE else View.GONE
                    text = (if (show) "▾ " else "▸ ") + titleBase
                }
            }
            card.addView(headTv)
            card.addView(bodyTv)
            card.addView(delTv)
            container.addView(card)
        }
    }

    /**
     * 2026-10-28：把多条含「死猫跳」的笔记合并成一条（正文拼接、日期取最新），并写回本地。
     * 老设备上早先 seed 过的 3 条死猫跳笔记靠这一步收敛，无需重装。
     */
    private fun mergeDeathCat(ctx: Context, notes: MutableList<JSONObject>): MutableList<JSONObject> {
        val hitIdx = notes.indices.filter {
            val cat = notes[it].optString("cat", "")
            cat.contains("死猫跳") || notes[it].optString("text", "").startsWith("【下跌中继】")
        }
        if (hitIdx.size < 2) return notes
        val bodies = hitIdx.map { notes[it].optString("text", "") }.filter { it.isNotBlank() }
        val latest = hitIdx.map { notes[it].optString("date", "") }.maxOrNull() ?: ""
        val merged = noteOf("死猫跳", bodies.joinToString("\n\n"))
        if (latest.isNotBlank()) merged.put("date", latest)
        val rest = notes.filterIndexed { i, _ -> i !in hitIdx }.toMutableList()
        rest.add(0, merged)
        saveNotes(ctx, rest)
        return rest
    }

    private fun showAddNoteDialog(fragment: Fragment, defCat: String = "", defText: String = "") {
        val ctx = fragment.requireContext()
        val catEt = EditText(ctx).apply { hint = "分类（如 死猫跳 / 国家队 / 光迅科技）"; setTextSize(13f); if (defCat.isNotEmpty()) setText(defCat) }
        val txtEt = EditText(ctx).apply { hint = "经验内容"; setTextSize(13f); minLines = 3; if (defText.isNotEmpty()) setText(defText) }
        val wrap = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL; setPadding(dp(ctx, 12), dp(ctx, 8), dp(ctx, 12), dp(ctx, 8))
            addView(catEt); addView(txtEt)
        }
        AlertDialog.Builder(ctx).setTitle("添加经验笔记").setView(wrap)
            .setPositiveButton("保存") { _, _ ->
                val cat = catEt.text.toString().trim().ifEmpty { "未分类" }
                val txt = txtEt.text.toString().trim()
                if (txt.isNotEmpty()) {
                    val list = loadNotes(ctx); list.add(0, noteOf(cat, txt)); saveNotes(ctx, list)
                    rebuildNotes(fragment)
                }
            }
            .setNegativeButton("取消", null).show()
    }

    /** 保存后重渲染当前笔记页（按 tag 在 fragment 视图树中找到列表容器刷新） */
    private fun rebuildNotes(fragment: Fragment) {
        val root = fragment.view ?: return
        val container = findNotesContainer(root) ?: return
        renderNotes(fragment, container)
    }

    private fun findNotesContainer(v: View): LinearLayout? {
        if (v is LinearLayout && v.tag == NOTES_CONTAINER_TAG) return v
        if (v is ViewGroup) {
            for (i in 0 until v.childCount) {
                findNotesContainer(v.getChildAt(i))?.let { return it }
            }
        }
        return null
    }

    private fun sectionTitle(ctx: Context, label: String): TextView =
        TextView(ctx).apply {
            text = label; textSize = 14f; setTypeface(null, Typeface.BOLD)
            // 2026-10-28 修：原来是 #E6EDF3（近白）—— 分节标题挂在页面浅底(#F5F6FA)上
            // 白字白底看不见。深色卡片(#161B22)里的正文仍用 #E6EDF3，不受影响。
            setTextColor(Color.parseColor("#1A1A2E")); setPadding(dp(ctx, 4), dp(ctx, 8), dp(ctx, 4), dp(ctx, 4))
        }

    // ── 2026-10-22：B PC 推送经验列表（data/experience_notes.json，filesDir 可覆盖）──
    private fun readAsset(ctx: Context, path: String): String? = try {
        ctx.assets.open(path).bufferedReader().use { it.readText() }
    } catch (_: Exception) { null }
    /** 解析 JSON 数组文本 → 列表（失败返回空）。 */
    private fun parseNotes(raw: String?): List<JSONObject> {
        if (raw.isNullOrBlank()) return emptyList()
        return try {
            val arr = org.json.JSONArray(raw); val list = mutableListOf<JSONObject>()
            for (i in 0 until arr.length()) list.add(arr.getJSONObject(i)); list
        } catch (_: Exception) { emptyList() }
    }

    /**
     * 2026-10-25：改为「内置 asset + filesDir(PC 推送) 合并」而不是二选一。
     * 原实现只要 filesDir 存在旧快照就完全遮蔽 asset → 新打包进 APK 的经验笔记永远不显示。
     * 合并规则：filesDir 条目优先（PC 推送可覆盖同名），asset 独有的新条目追加在后。
     */
    private fun readExperienceJson(ctx: Context): List<JSONObject> {
        val assetList = parseNotes(readAsset(ctx, "data/experience_notes.json"))
        val localList = try {
            val f = java.io.File(ctx.filesDir, "experience_notes.json")
            if (f.exists() && f.length() > 0) parseNotes(f.readText()) else emptyList()
        } catch (_: Exception) { emptyList() }
        if (localList.isEmpty()) return assetList
        val localTitles = localList.map { it.optString("title", "") }.toSet()
        return localList + assetList.filter { it.optString("title", "") !in localTitles }
    }
    private fun buildExperienceSection(fragment: Fragment): LinearLayout {
        val ctx = fragment.requireContext()
        val sec = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(ctx,4), dp(ctx,8), dp(ctx,4), dp(ctx,8)) }
        sec.addView(sectionTitle(ctx, "B. 精选经验笔记（回测/统计总结，可 PC 推送覆盖）"))
        val items = readExperienceJson(ctx)
        if (items.isEmpty()) {
            sec.addView(TextView(ctx).apply { text = "(暂无，PC 可推送 assets/data/experience_notes.json 覆盖)"; setTextColor(Color.parseColor("#8A8F98")); textSize = 12f; setPadding(dp(ctx,8),dp(ctx,8),dp(ctx,8),dp(ctx,8)) })
        } else {
            // 2026-10-28：默认折叠（只显示标题），且所有「死猫跳」条目合并为一条
            mergeExperienceDeath(items).forEach { item ->
                val card = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(ctx,8),dp(ctx,6),dp(ctx,8),dp(ctx,6)); setBackgroundColor(Color.parseColor("#161B22")); layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { setMargins(dp(ctx,0),dp(ctx,4),dp(ctx,0),dp(ctx,4)) } }
                val titleBase = "🏷 ${item.optString("title","")}  -  ${item.optString("date","")}"
                val bodyTv = TextView(ctx).apply { text = item.optString("content",""); textSize = 12f; setTextColor(Color.parseColor("#E6EDF3")); setPadding(dp(ctx,2),dp(ctx,4),dp(ctx,2),dp(ctx,4)); visibility = View.GONE }
                val headTv = TextView(ctx).apply {
                    text = "▸ $titleBase"; textSize = 12f; setTypeface(null, Typeface.BOLD)
                    setTextColor(Color.parseColor("#58A6FF")); setPadding(dp(ctx,2),dp(ctx,2),dp(ctx,2),dp(ctx,2))
                    setOnClickListener {
                        val show = bodyTv.visibility != View.VISIBLE
                        bodyTv.visibility = if (show) View.VISIBLE else View.GONE
                        text = (if (show) "▾ " else "▸ ") + titleBase
                    }
                }
                card.addView(headTv)
                card.addView(bodyTv)
                sec.addView(card)
            }
        }
        return sec
    }

    /** 2026-10-28：精选经验（asset + filesDir 合并结果）里所有含「死猫跳」的条目合成一条展示。 */
    private fun mergeExperienceDeath(items: List<JSONObject>): List<JSONObject> {
        val hit = items.filter { it.optString("title", "").contains("死猫跳") }
        if (hit.size < 2) return items
        val body = hit.map { "${it.optString("title")}\n${it.optString("content")}" }.joinToString("\n\n")
        val merged = JSONObject()
            .put("title", "死猫跳（合并 ${hit.size} 条）")
            .put("date", hit.map { it.optString("date", "") }.maxOrNull() ?: "")
            .put("content", body)
        return listOf(merged) + items.filter { !it.optString("title", "").contains("死猫跳") }
    }

    private fun dp(ctx: Context, v: Int): Int = (v * ctx.resources.displayMetrics.density).toInt()
}
