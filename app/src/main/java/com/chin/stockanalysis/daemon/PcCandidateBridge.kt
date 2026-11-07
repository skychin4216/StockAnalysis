package com.chin.stockanalysis.daemon

import android.content.Context
import org.json.JSONObject
import java.io.File
import java.time.LocalDate

/**
 * ## P2：APK 作为「PC 主算跟随者」的候选桥
 *
 * 分工口径：PC 有 714 只全历史 K 线 + 周拟合 + 宏观情报 + COS 中枢，是唯一主算；
 * APK 只有 daily_snapshot 种子，且两端四相打分口径历史上不一致 —— 若两端各自全量
 * 自动选股，会产生两套 `auto_*` 结果污染台账，胜率/收益/盈亏比都测不准。
 *
 * 因此：PC `candidates.json`（schema2，`groups.{短线/中线/长线}[].secid`）当日新鲜时
 * 直接作为本轮选股结果，本地 DAG 只在断网 / PC 未运行 / 候选过旧时兜底（source 带
 * `auto_local_*` 标记，便于事后区分统计口径）。
 */
object PcCandidateBridge {

    data class Pick(
        val code: String,
        val name: String,
        val period: String,
        val score: Int,
        val price: Double,
        val auction: Boolean = false
    )

    /** 返回当日 PC 候选；文件缺失 / 非当日 / 解析失败 / 空池一律返回 null（触发本地兜底）。 */
    fun readToday(c: Context): List<Pick>? {
        val f = File(c.filesDir, "pc_candidates.json")
        if (!f.exists() || f.length() < 20) return null
        val o = runCatching { JSONObject(f.readText()) }.getOrNull() ?: return null
        val today = LocalDate.now().toString()
        val generated = o.optString("generated_at", "")
        val asof = o.optString("asof", "")
        if (!generated.startsWith(today) && asof != today) return null
        val groups = o.optJSONObject("groups") ?: return null
        val out = LinkedHashMap<String, Pick>()
        for (period in groups.keys()) {
            val arr = groups.optJSONArray(period) ?: continue
            for (i in 0 until arr.length()) {
                val it = arr.optJSONObject(i) ?: continue
                val sid = it.optString("secid").ifBlank { it.optString("code") }
                if (sid.length < 6) continue
                val code = sid.takeLast(6)
                if (!code.all { it.isDigit() }) continue
                val name = it.optString("name").ifBlank { code }
                val score = it.optInt("score", it.optInt("total", 60))
                val price = it.optDouble("price", it.optDouble("buy_price", 0.0))
                val auction = it.optString("auction_direct", "").isNotBlank()
                if (!out.containsKey(code)) out[code] = Pick(code, name, period, score, price, auction)
            }
        }
        return out.values.toList().takeIf { it.isNotEmpty() }
    }
}
