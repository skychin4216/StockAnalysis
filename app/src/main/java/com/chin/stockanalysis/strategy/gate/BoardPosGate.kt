package com.chin.stockanalysis.strategy.gate

import android.content.Context
import android.util.Log
import org.json.JSONObject
import java.io.File

/**
 * ## 板块位置闸（APK 侧，2026-11-08）
 *
 * 数据来源：PC `smalltools/_sector_flow_strength.py --export --upload` 产出的
 * `board_pos_map.json`（COS 键 `stockanalysis/quant/board_pos_map.json`），
 * 由 `CloudSyncManager.downloadBoardPosMap()` 落到 `filesDir/board_pos_map.json`。
 *
 * 判定口径与 PC `smalltools/_board_pos_gate.py` **严格一致**：
 *  - `pos120` = 所属板块里最高的 120 日区间位置（0=最低，1=最高）
 *  - **独立因子加减分**（2026-11-08 用户定稿）：低位 ≤0.20 → +8 分 /
 *    中位 ≤0.50 → −4 分 / 高位 >0.50 → −12 分（不删票，只改排序）
 *  - 无映射数据的票 → 0 分放行（绝不误伤）
 *
 * ⚠ 用户 2026-11-08 定稿口径：「在个股排序上乘一个窄幅系数，本身不是有效手段」
 *   → 选股链继续 `mode=report`；APK 各页排序改用**加减分**（不是 ×0.85/×0.70）；
 *   **股池（备选池）开关打开时直接筛掉高位**（pos120>0.50），见 [filterOutHigh]。
 *   硬剔只用于股池展示，不进选股链（硬闸历史上多次误杀好票）。
 */
object BoardPosGate {

    private const val TAG = "BoardPosGate"
    private const val PREF_FILE = "board_pos"
    private const val KEY_ON = "on"
    private const val FILE_NAME = "board_pos_map.json"

    /** 档位阈值（与 PC `_board_pos_gate.MAX_POS / AMBUSH_POS` 同值）。 */
    const val AMBUSH_POS = 0.20
    const val MAX_POS = 0.50
    const val COEF_LOW = 1.00
    const val COEF_MID = 0.85
    const val COEF_HIGH = 0.70

    /** 独立因子加减分（2026-11-08 定稿；与 PC `BONUS_LOW/MID/HIGH` 同值）。 */
    const val BONUS_LOW = 8.0
    const val BONUS_MID = -4.0
    const val BONUS_HIGH = -12.0

    /** 单票映射。 */
    data class Info(
        val code: String,
        val posMin: Double,
        val posMax: Double,
        val boards: List<String>,
        val bestBoard: String,
        val mark: String
    ) {
        /** 判定用 posMax（严格口径：任一所属板块在高位即算高位）。 */
        val pos: Double get() = posMax

        val coef: Double
            get() = when {
                pos <= AMBUSH_POS -> COEF_LOW
                pos <= MAX_POS -> COEF_MID
                else -> COEF_HIGH
            }

        /** 独立因子分（低位 +8 / 中位 −4 / 高位 −12）—— 2026-11-08 起各页排序用它。 */
        val bonus: Double
            get() = when {
                pos <= AMBUSH_POS -> BONUS_LOW
                pos <= MAX_POS -> BONUS_MID
                else -> BONUS_HIGH
            }

        /** 是否高位（pos120 > 0.50）—— 股池筛选据此剔除。 */
        val isHigh: Boolean get() = pos > MAX_POS

        val band: String
            get() = when {
                pos <= AMBUSH_POS -> "低位"
                pos <= MAX_POS -> "中位"
                else -> "高位"
            }
    }

    @Volatile
    private var codes: Map<String, Info> = emptyMap()

    @Volatile
    private var ambushBoards: List<String> = emptyList()

    @Volatile
    private var avoidBoards: List<String> = emptyList()

    @Volatile
    private var asof: String = ""

    @Volatile
    private var loadedMtime: Long = -1L

    // ── 开关（默认关） ────────────────────────────────────────────────

    fun on(ctx: Context): Boolean = try {
        ctx.getSharedPreferences(PREF_FILE, Context.MODE_PRIVATE).getBoolean(KEY_ON, false)
    } catch (e: Exception) {
        false
    }

    fun setOn(ctx: Context, on: Boolean) {
        runCatching {
            ctx.getSharedPreferences(PREF_FILE, Context.MODE_PRIVATE)
                .edit().putBoolean(KEY_ON, on).apply()
        }
    }

    // ── 数据装载（mtime 变化才重解析） ────────────────────────────────

    fun ready(ctx: Context): Boolean = ensure(ctx).isNotEmpty()

    fun asofText(ctx: Context): String {
        ensure(ctx)
        return asof
    }

    fun ambushBoardList(ctx: Context): List<String> {
        ensure(ctx)
        return ambushBoards
    }

    fun avoidBoardList(ctx: Context): List<String> {
        ensure(ctx)
        return avoidBoards
    }

    private fun ensure(ctx: Context): Map<String, Info> {
        val f = File(ctx.applicationContext.filesDir, FILE_NAME)
        if (!f.exists()) {
            codes = emptyMap()
            loadedMtime = -2L
            return codes
        }
        val mt = f.lastModified()
        if (mt == loadedMtime) return codes
        synchronized(this) {
            if (mt == loadedMtime) return codes
            try {
                val root = JSONObject(f.readText())
                asof = root.optString("asof", "")
                ambushBoards = strList(root, "ambush_boards")
                avoidBoards = strList(root, "avoid_boards")
                val arr = root.optJSONObject("codes")
                val m = HashMap<String, Info>()
                if (arr != null) {
                    for (k in arr.keys()) {
                        val o = arr.optJSONObject(k) ?: continue
                        m[k.lowercase()] = Info(
                            code = k,
                            posMin = o.optDouble("pos_min", Double.NaN),
                            posMax = o.optDouble("pos_max", Double.NaN),
                            boards = strList(o, "boards"),
                            bestBoard = o.optString("best_board", ""),
                            mark = o.optString("mark", "")
                        )
                    }
                }
                codes = m
                loadedMtime = mt
                Log.i(TAG, "板块位置映射已加载 ${m.size} 只 · asof=$asof")
            } catch (e: Exception) {
                Log.w(TAG, "解析 board_pos_map.json 失败: ${e.message}")
            }
            return codes
        }
    }

    private fun strList(o: JSONObject, key: String): List<String> {
        val a = o.optJSONArray(key) ?: return emptyList()
        val out = ArrayList<String>(a.length())
        for (i in 0 until a.length()) {
            val s = a.optString(i, "")
            if (s.isNotBlank()) out.add(s)
        }
        return out
    }

    // ── 判定 ──────────────────────────────────────────────────────────

    /** 带市场前缀归一（裸码 600141 → sh600141，与 PC `prefixed()` 同规则）。 */
    fun prefixed(code: String): String {
        val c = code.trim().lowercase()
        if (c.isEmpty()) return ""
        if (c.startsWith("sh") || c.startsWith("sz") || c.startsWith("bj")) return c
        return when {
            c.startsWith("6") || c.startsWith("9") -> "sh$c"
            c.startsWith("4") || c.startsWith("8") -> "bj$c"
            else -> "sz$c"
        }
    }

    /** 单票信息；无映射返回 null（调用方按放行处理，绝不误伤）。 */
    fun info(ctx: Context, code: String): Info? {
        val m = ensure(ctx)
        if (m.isEmpty()) return null
        val p = prefixed(code)
        return m[p] ?: m[p.substring(2)]
    }

    /** 档位系数（旧口径，DAG 节点/对照用）；无映射 → 1.0。 */
    fun coefOf(ctx: Context, code: String): Double = info(ctx, code)?.coef ?: COEF_LOW

    /** 独立因子分（低位 +8 / 中位 −4 / 高位 −12）；无映射 → 0.0（不加不减）。 */
    fun bonusOf(ctx: Context, code: String): Double = info(ctx, code)?.bonus ?: 0.0

    /** 是否高位（pos120 > 0.50）；无映射 → false（放行）。 */
    fun isHigh(ctx: Context, code: String): Boolean = info(ctx, code)?.isHigh == true

    /**
     * 股池筛选（2026-11-08 用户口径「板块位置打开之后筛选掉 pos120」）：
     * 开关关闭 / 映射缺失 → 原样返回；开启 → 剔除 pos120 > 0.50 的高位票。
     *
     * 只给**股池展示**（备选池）用，不接进选股链（选股链仍 mode=report）。
     */
    fun <T> filterOutHigh(ctx: Context, rows: List<T>, codeOf: (T) -> String): List<T> {
        if (!on(ctx)) return rows
        val m = ensure(ctx)
        if (m.isEmpty()) return rows
        return rows.filterNot { isHigh(ctx, codeOf(it)) }
    }

    /**
     * 名称后缀标记（2026-11-08 用户反馈「其他页每只都一样，看不出效果」→ 三档必须**可区分**）：
     * 低位 ≤0.20 → `""`（不标，避免满屏标记）；中位 ≤0.50 → `"·中位"`；高位 >0.50 → `"·高位"`。
     * 2026-11-08 二次（用户要求删掉图标）：原来是 🧭 / 🧭↑ emoji，改为纯文字，不依赖 emoji 字体。
     */
    fun tagOf(ctx: Context, code: String): String {
        val i = info(ctx, code) ?: return ""
        return when {
            i.pos <= AMBUSH_POS -> ""
            i.pos <= MAX_POS -> "·中位"
            else -> "·高位"
        }
    }

    /**
     * 状态行提示（开着才给），让用户一眼确认「这个开关真的生效了、命中多少只」：
     * `板块位置：映射 5659 · 低位+8 3356 只 / 中位−4 1561 只 / 高位−12 742 只（加分不删票）`
     */
    fun statusHint(ctx: Context): String {
        if (!on(ctx)) return ""
        val m = ensure(ctx)
        if (m.isEmpty()) return "板块位置：未下载映射（远程→下载→板块位置映射）"
        var low = 0
        var mid = 0
        var high = 0
        for (v in m.values) {
            when {
                v.pos <= AMBUSH_POS -> low++
                v.pos <= MAX_POS -> mid++
                else -> high++
            }
        }
        return "板块位置：映射 ${m.size} · 低位%+.0f $low 只 / 中位%+.0f $mid 只 / 高位%+.0f $high 只（加分不删票）"
            .format(BONUS_LOW, BONUS_MID, BONUS_HIGH)
    }

    /**
     * 一行说明（卡片用）：`板块高位 0.72 · 半导体（−12 分）`；无映射 → ""。
     */
    fun describe(ctx: Context, code: String): String {
        val i = info(ctx, code) ?: return ""
        val board = i.bestBoard.ifBlank { i.boards.firstOrNull() ?: "—" }
        return "板块%s %.2f · %s（%+.0f 分）".format(i.band, i.pos, board, i.bonus)
    }

    /**
     * 稳定重排：按 `score **+** bonus` 降序（无分数时纯按 bonus 降序），**不删任何行**。
     * 关闭状态或映射缺失时原样返回。
     *
     * 2026-11-08 用户定稿：不再乘系数（×0.85/×0.70 压不住分数差），改成独立因子加减分。
     */
    fun <T> order(ctx: Context, rows: List<T>, codeOf: (T) -> String, scoreOf: (T) -> Double? = { null }): List<T> {
        if (!on(ctx)) return rows
        val m = ensure(ctx)
        if (m.isEmpty()) return rows
        return rows.sortedByDescending { r ->
            (scoreOf(r) ?: 0.0) + bonusOf(ctx, codeOf(r))
        }
    }

    /** 状态行一句话（页面顶部用）：映射只数 + 三档 + asof。 */
    fun summaryLine(ctx: Context): String {
        val m = ensure(ctx)
        if (m.isEmpty()) return "板块位置：未下载映射（远程 → 下载 → 板块位置）"
        var low = 0
        var mid = 0
        var high = 0
        for (v in m.values) {
            when {
                v.pos <= AMBUSH_POS -> low++
                v.pos <= MAX_POS -> mid++
                else -> high++
            }
        }
        return "板块位置 $asof · 映射 ${m.size} 只（低位%+.0f $low / 中位%+.0f $mid / 高位%+.0f $high，加减分不删票）"
            .format(BONUS_LOW, BONUS_MID, BONUS_HIGH)
    }
}
