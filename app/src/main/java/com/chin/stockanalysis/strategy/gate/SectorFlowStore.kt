package com.chin.stockanalysis.strategy.gate

import android.content.Context
import android.util.Log
import org.json.JSONObject
import java.io.File

/**
 * ## 板块资金流强度快照（APK 侧只读，2026-11-08）
 *
 * 数据来源：PC `smalltools/_sector_flow_strength.py --export --upload` 产出的
 * `sector_flow_strength.json`（COS 键 `stockanalysis/quant/sector_flow_strength.json`），
 * 由 `CloudSyncManager.downloadSectorFlowStrength()` 落到 `filesDir/sector_flow_strength.json`。
 *
 * 结构：`{asof, updated, universe, sectors{板块名: {chg, b_pct, p3, pos120, score, mark, ...}},
 *        top[], bottom[], ambush[], avoid[]}`
 *
 * ⚠ 实测结论（手册 §56）：单日强度/持续性**无预测力**，唯一有效的是 `pos120`（板块位置）。
 *   所以本类只做两件事：① 给「板块位置」提供板块级原始字段（`pos120` 等）；
 *   ② 给 UI 展示埋伏/回避板块清单。**不参与打分排序**（排序走 [BoardPosGate] 的 bonus 加减分）。
 */
object SectorFlowStore {

    private const val TAG = "SectorFlowStore"
    private const val FILE_NAME = "sector_flow_strength.json"

    /** 单个板块的快照（只取 UI 会用到的字段，避免整份 JSON 常驻对象树）。 */
    data class Board(
        val name: String,
        val date: String,
        val chg: Double,
        val bPct: Double,
        val p3: Double,
        val pos120: Double,
        val score: Double,
        val diverge: String,
        val mark: String
    )

    @Volatile
    private var boards: Map<String, Board> = emptyMap()

    @Volatile
    private var topList: List<String> = emptyList()

    @Volatile
    private var bottomList: List<String> = emptyList()

    @Volatile
    private var asof: String = ""

    @Volatile
    private var loadedMtime: Long = -1L

    fun ready(ctx: Context): Boolean = ensure(ctx).isNotEmpty()

    fun asofText(ctx: Context): String {
        ensure(ctx)
        return asof
    }

    fun of(ctx: Context, board: String): Board? = ensure(ctx)[board]

    /** 强度榜前 N 名板块名（按 PC 的 score 排序结果，已落 top[]）。 */
    fun topBoards(ctx: Context, n: Int = 12): List<String> {
        ensure(ctx)
        return topList.take(n)
    }

    fun bottomBoards(ctx: Context, n: Int = 12): List<String> {
        ensure(ctx)
        return bottomList.take(n)
    }

    /** 一句话概览（设置页/远程面板用）。 */
    fun summaryLine(ctx: Context): String {
        val m = ensure(ctx)
        if (m.isEmpty()) return "🌊 板块资金流：未下载快照"
        val low = m.values.count { it.pos120 <= BoardPosGate.AMBUSH_POS }
        val high = m.values.count { it.pos120 > BoardPosGate.MAX_POS }
        return "🌊 板块 $asof · ${m.size} 个（低位 $low / 高位 $high）"
    }

    private fun ensure(ctx: Context): Map<String, Board> {
        val f = File(ctx.applicationContext.filesDir, FILE_NAME)
        if (!f.exists()) {
            boards = emptyMap()
            loadedMtime = -2L
            return boards
        }
        val mt = f.lastModified()
        if (mt == loadedMtime) return boards
        synchronized(this) {
            if (mt == loadedMtime) return boards
            try {
                val root = JSONObject(f.readText())
                asof = root.optString("asof", "")
                topList = names(root, "top")
                bottomList = names(root, "bottom")
                val sec = root.optJSONObject("sectors")
                val m = HashMap<String, Board>()
                if (sec != null) {
                    for (k in sec.keys()) {
                        val o = sec.optJSONObject(k) ?: continue
                        m[k] = Board(
                            name = k,
                            date = o.optString("date", ""),
                            chg = o.optDouble("chg", 0.0),
                            bPct = o.optDouble("b_pct", 0.0),
                            p3 = o.optDouble("p3", 0.0),
                            pos120 = o.optDouble("pos120", Double.NaN),
                            score = o.optDouble("score", 0.0),
                            diverge = o.optString("diverge", ""),
                            mark = o.optString("mark", "")
                        )
                    }
                }
                boards = m
                loadedMtime = mt
                Log.i(TAG, "板块资金流快照已加载 ${m.size} 个 · asof=$asof")
            } catch (e: Exception) {
                Log.w(TAG, "解析 sector_flow_strength.json 失败: ${e.message}")
            }
            return boards
        }
    }

    private fun names(root: JSONObject, key: String): List<String> {
        val a = root.optJSONArray(key) ?: return emptyList()
        val out = ArrayList<String>(a.length())
        for (i in 0 until a.length()) {
            val o = a.optJSONObject(i) ?: continue
            val n = o.optString("name", "")
            if (n.isNotBlank()) out.add(n)
        }
        return out
    }
}
