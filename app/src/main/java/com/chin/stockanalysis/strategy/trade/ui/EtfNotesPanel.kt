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
            noteOf("死猫跳·下跌中继", "连跌8-9天后若仅弱反弹(首阳≤1.5%)，是下跌中继。实测468例：约90%在20日内跌破连跌段前低(下跌中继)，弱反弹日应减仓/做T卖出，不是买入。"),
            noteOf("死猫跳·底部反转", "关键反直觉：若弱反弹后20日内『前低未破』(最低点没下移)，则是底部反转而非死猫跳！该子集(n=44)历史20日均值+20.8%、胜率100%。→ 前低未破且满20日=确认底部，应持有/加仓，切勿在弱反弹日割肉。详见「死猫跳统计」页。"),
            noteOf("死猫跳·怎么做T", "弱反弹日(首阳≤1.5%)卖出，等跌破前低(20日内约90%会破)再回补。反弹第1-2天量能若继续萎缩，中继确认。"),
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
        page.addView(buildDocNotesSection(fragment))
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
        val notes = loadNotes(ctx)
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
            card.addView(TextView(ctx).apply {
                text = "🏷 ${n.optString("cat", "")}  ·  ${n.optString("date", "")}"
                textSize = 12f; setTypeface(null, Typeface.BOLD)
                setTextColor(Color.parseColor("#58A6FF")); setPadding(dp(ctx, 2), dp(ctx, 2), dp(ctx, 2), dp(ctx, 2))
            })
            card.addView(TextView(ctx).apply {
                text = n.optString("text", ""); textSize = 12f
                setTextColor(Color.parseColor("#E6EDF3")); setPadding(dp(ctx, 2), dp(ctx, 4), dp(ctx, 2), dp(ctx, 4))
            })
            card.addView(TextView(ctx).apply {
                text = "🗑 删除"; textSize = 11f; setTextColor(Color.parseColor("#8A8F98"))
                setPadding(dp(ctx, 2), dp(ctx, 2), dp(ctx, 2), dp(ctx, 2))
                setOnClickListener {
                    val list = loadNotes(ctx)
                    if (idx < list.size) { list.removeAt(idx); saveNotes(ctx, list); renderNotes(fragment, container) }
                }
            })
            container.addView(card)
        }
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
            setTextColor(Color.parseColor("#E6EDF3")); setPadding(dp(ctx, 4), dp(ctx, 8), dp(ctx, 4), dp(ctx, 4))
        }

    // ── 2026-10-22：A 文档经验笔记（assets/docs/选股思路 下递归列出 .md）──
    private fun collectMd(ctx: Context, dir: String, rel: String, out: MutableList<String>) {
        val kids = ctx.assets.list(dir) ?: return
        for (k in kids) {
            val childDir = if (dir.isEmpty()) k else "$dir/$k"
            val childRel = if (rel.isEmpty()) k else "$rel/$k"
            val isFile = try { ctx.assets.open(childDir).use { true } } catch (_: Exception) { false }
            if (isFile) { if (k.endsWith(".md")) out.add(childRel) }
            else collectMd(ctx, childDir, childRel, out)
        }
    }
    private fun readAsset(ctx: Context, path: String): String? = try {
        ctx.assets.open(path).bufferedReader().use { it.readText() }
    } catch (_: Exception) { null }
    private fun buildDocNotesSection(fragment: Fragment): LinearLayout {
        val ctx = fragment.requireContext()
        val sec = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(ctx,4), dp(ctx,8), dp(ctx,4), dp(ctx,8)) }
        sec.addView(sectionTitle(ctx, "A. 文档经验笔记 (docs/选股思路)"))
        val mds = mutableListOf<String>()
        collectMd(ctx, "docs/选股思路", "", mds)
        if (mds.isEmpty()) {
            sec.addView(TextView(ctx).apply { text = "(未打包文档笔记, 请把 docs/选股思路 放入 assets/docs)"; setTextColor(Color.parseColor("#8A8F98")); textSize = 12f; setPadding(dp(ctx,8),dp(ctx,8),dp(ctx,8),dp(ctx,8)) })
        } else {
            mds.sorted().forEach { rel ->
                val name = rel.substringAfterLast("/").removeSuffix(".md")
                val card = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(ctx,8),dp(ctx,6),dp(ctx,8),dp(ctx,6)); setBackgroundColor(Color.parseColor("#161B22")); layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { setMargins(dp(ctx,0),dp(ctx,4),dp(ctx,0),dp(ctx,4)) } }
                card.addView(TextView(ctx).apply { text = "📄 $name"; textSize = 12f; setTypeface(null, Typeface.BOLD); setTextColor(Color.parseColor("#58A6FF")); setPadding(dp(ctx,2),dp(ctx,2),dp(ctx,2),dp(ctx,2)) })
                card.isClickable = true
                card.setOnClickListener {
                    val txt = readAsset(ctx, "docs/选股思路/$rel")
                    if (txt != null) AlertDialog.Builder(ctx).setTitle(name).setMessage(txt.take(8000)).setPositiveButton("关闭", null).show()
                }
                sec.addView(card)
            }
        }
        return sec
    }
    // ── 2026-10-22：B PC 推送经验列表（data/experience_notes.json，filesDir 可覆盖）──
    private fun readExperienceJson(ctx: Context): List<JSONObject> {
        val raw = try {
            val f = java.io.File(ctx.filesDir, "experience_notes.json")
            if (f.exists()) f.readText() else (readAsset(ctx, "data/experience_notes.json") ?: return emptyList())
        } catch (_: Exception) { (readAsset(ctx, "data/experience_notes.json") ?: return emptyList()) }
        return try {
            val arr = org.json.JSONArray(raw); val list = mutableListOf<JSONObject>()
            for (i in 0 until arr.length()) list.add(arr.getJSONObject(i)); list
        } catch (_: Exception) { emptyList() }
    }
    private fun buildExperienceSection(fragment: Fragment): LinearLayout {
        val ctx = fragment.requireContext()
        val sec = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(ctx,4), dp(ctx,8), dp(ctx,4), dp(ctx,8)) }
        sec.addView(sectionTitle(ctx, "B. PC推送经验列表 (experience_notes.json)"))
        val items = readExperienceJson(ctx)
        if (items.isEmpty()) {
            sec.addView(TextView(ctx).apply { text = "(暂无, PC 可推送 data/experience_notes.json)"; setTextColor(Color.parseColor("#8A8F98")); textSize = 12f; setPadding(dp(ctx,8),dp(ctx,8),dp(ctx,8),dp(ctx,8)) })
        } else {
            items.forEach { item ->
                val card = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(ctx,8),dp(ctx,6),dp(ctx,8),dp(ctx,6)); setBackgroundColor(Color.parseColor("#161B22")); layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { setMargins(dp(ctx,0),dp(ctx,4),dp(ctx,0),dp(ctx,4)) } }
                card.addView(TextView(ctx).apply { text = "🏷 ${item.optString("title","")}  -  ${item.optString("date","")}"; textSize = 12f; setTypeface(null, Typeface.BOLD); setTextColor(Color.parseColor("#58A6FF")); setPadding(dp(ctx,2),dp(ctx,2),dp(ctx,2),dp(ctx,2)) })
                card.addView(TextView(ctx).apply { text = item.optString("content",""); textSize = 12f; setTextColor(Color.parseColor("#E6EDF3")); setPadding(dp(ctx,2),dp(ctx,4),dp(ctx,2),dp(ctx,4)) })
                sec.addView(card)
            }
        }
        return sec
    }

    private fun dp(ctx: Context, v: Int): Int = (v * ctx.resources.displayMetrics.density).toInt()
}
