package com.chin.stockanalysis.daemon

import android.content.Context
import com.chin.stockanalysis.stock.database.ChinaMarketTradingHours
import org.json.JSONObject
import java.time.Instant
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter

/**
 * ## 盘段节奏状态机（APK 端）
 *
 * 一比一移植 PC `smalltools/_publish_candidates.py` 的 `_daemon_rhythm.json` 规范：
 *  1. 状态落 SharedPreferences，按 `date` 跨日自动重置（PC `:4630-4657`）；
 *  2. 段首必跑、唤醒后 `now - last >= interval - 30s` **补跑错过轮**（PC `:6383-6392`）；
 *  3. **无论成功失败都标记轮时刻**（PC `:5770-5791`）—— 否则异常会导致每轮重跑；
 *  4. 推送与计算解耦：换段首轮必推 / 内容指纹变化必推 / 空选 2h 节流（PC `:4484-4525`）；
 *  5. 一次性动作统一用 flag 原语（PC `:4753-4760`）；
 *  6. 睡眠一律按**墙钟重算**下一次醒来的绝对时刻，不用递减式 delay（PC `:4841-4850`）。
 *
 * ⚠️ 不要把这个 object 改成内存态：Doze / 进程回收后内存态丢失，正是要防的场景。
 */
object AutoPickRhythm {
    private const val PREFS = "auto_pick_rhythm"
    private const val TOLERANCE_MS = 30_000L
    private const val PUSH_THROTTLE_MS = 2 * 3600_000L
    private val DATE_FMT = DateTimeFormatter.ISO_LOCAL_DATE

    /** 盘中轮间隔（可配置，不写死：PC 文案 10 分钟但 CLI 默认 300s，历史踩过坑） */
    const val DEFAULT_INTERVAL_MS = 10 * 60_000L

    private fun prefs(c: Context) = c.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    private fun state(c: Context): JSONObject {
        val today = LocalDate.now().format(DATE_FMT)
        val raw = prefs(c).getString("state", "").orEmpty()
        val o = if (raw.isNotBlank()) {
            runCatching { JSONObject(raw) }.getOrDefault(JSONObject())
        } else JSONObject()
        return if (o.optString("date") != today) JSONObject().put("date", today) else o
    }

    private fun save(c: Context, o: JSONObject) {
        prefs(c).edit().putString("state", o.toString()).apply()
    }

    /** 盘段：am 09:30-11:30 / pm 13:00-15:00；午休(11:30-13:00)不算盘中。 */
    fun sessionAt(now: LocalDateTime): String? {
        val hm = now.hour * 60 + now.minute
        return when {
            hm >= 9 * 60 + 30 && hm < 11 * 60 + 30 -> "am"
            hm >= 13 * 60 && hm < 15 * 60 -> "pm"
            else -> null
        }
    }

    fun inSession(now: LocalDateTime): Boolean =
        now.dayOfWeek.value in 1..5 &&
            !ChinaMarketTradingHours.a股是否休市() &&
            sessionAt(now) != null

    /** 段内是否该跑一轮（段首无记录即跑；休眠唤醒后按容差补跑）。 */
    fun roundDue(c: Context, nowMs: Long, intervalMs: Long, session: String): Boolean {
        val rounds = state(c).optJSONObject("rounds") ?: return true
        val last = rounds.optLong(session, 0L)
        if (last == 0L) return true
        return nowMs - last >= intervalMs - TOLERANCE_MS
    }

    /** 必须在 finally 调用：失败也推进状态，防止异常后雪崩重跑。 */
    fun markRound(c: Context, session: String, nowMs: Long, ok: Boolean, note: String = "") {
        val o = state(c)
        val rounds = o.optJSONObject("rounds") ?: JSONObject()
        rounds.put(session, nowMs)
        o.put("rounds", rounds)
        o.put("last_round_at", nowMs)
        o.put("last_round_ok", ok)
        o.put("last_round_note", note)
        o.put("total_rounds", o.optInt("total_rounds", 0) + 1)
        save(c, o)
    }

    fun needFlag(c: Context, key: String): Boolean = !state(c).optBoolean("flag_$key", false)

    fun markFlag(c: Context, key: String) {
        val o = state(c)
        o.put("flag_$key", true)
        save(c, o)
    }

    fun flagRetries(c: Context, key: String): Int = state(c).optInt("retry_$key", 0)

    fun bumpFlagRetries(c: Context, key: String): Int {
        val o = state(c)
        val n = o.optInt("retry_$key", 0) + 1
        o.put("retry_$key", n)
        save(c, o)
        return n
    }

    /**
     * 推送闸门（PC `timed_push`）：计算每轮都做，但只在「换段首轮 / 名单变化 / 2h 心跳」时推。
     * 空池时 2h 节流更严格（PC `:4512`）。
     */
    fun shouldPush(c: Context, sig: String, session: String, nowMs: Long, emptyPool: Boolean): Boolean {
        val o = state(c)
        val lastSeg = o.optString("push_seg", "")
        val lastSig = o.optString("cand_sig", "")
        val lastAt = o.optLong("push_at", 0L)
        if (lastSeg != session || sig != lastSig) {
            recordPush(c, sig, session, nowMs)
            return true
        }
        if (nowMs - lastAt >= PUSH_THROTTLE_MS) {
            if (emptyPool) return false  // 空池不发 2h 心跳（PC 空选节流）
            recordPush(c, sig, session, nowMs)
            return true
        }
        return false
    }

    private fun recordPush(c: Context, sig: String, session: String, nowMs: Long) {
        val o = state(c)
        o.put("push_seg", session)
        o.put("cand_sig", sig)
        o.put("push_at", nowMs)
        save(c, o)
    }

    /** COS 上传限频（PC `:4526-4546`：15 分钟或指纹变化）。 */
    fun shouldUpload(c: Context, sig: String, nowMs: Long): Boolean {
        val o = state(c)
        if (o.optString("upload_sig", "") != sig) {
            o.put("upload_sig", sig).put("upload_at", nowMs)
            save(c, o)
            return true
        }
        if (nowMs - o.optLong("upload_at", 0L) >= 15 * 60_000L) {
            o.put("upload_at", nowMs)
            save(c, o)
            return true
        }
        return false
    }

    /**
     * 2026-11-07：APK精选即时上行的独立限频。
     * 新名单必传（每轮选到不同票即同步），名单不变最多 5 分钟心跳一次；
     * 不与每日 ZIP 的 `upload_sig/upload_at` 共用，避免收盘回流传包把盘中即时上行压掉。
     */
    fun shouldUploadPicks(c: Context, sig: String, nowMs: Long): Boolean {
        val o = state(c)
        if (o.optString("upload_picks_sig", "") != sig) {
            o.put("upload_picks_sig", sig).put("upload_picks_at", nowMs)
            save(c, o)
            return true
        }
        if (nowMs - o.optLong("upload_picks_at", 0L) >= 5 * 60_000L) {
            o.put("upload_picks_at", nowMs)
            save(c, o)
            return true
        }
        return false
    }

    /**
     * 下一次醒来的**绝对墙钟时刻**。盘中最多 60s 一醒（保证唤醒补跑不漏轮），
     * 盘外直接睡到下一个动作点。2026-11-07 与 PC `_publish_candidates._next_slot_at()`
     * 的 08:00 / 09:00 / 09:30 / 13:00 / 15:00 / 15:10 对齐，并保留 APK 独有的
     * 15:20 afterClose；次日 09:30 兜底。
     * 严禁改成「delay 固定值」递减式：跨周末/整夜长睡会漂移（PC `:4841` 注释）。
     */
    fun nextWakeAt(nowMs: Long): Long {
        val zone = ZoneId.systemDefault()
        val now = LocalDateTime.ofInstant(Instant.ofEpochMilli(nowMs), zone)
        if (inSession(now)) return nowMs + 60_000L
        val hm = now.hour * 60 + now.minute
        val today = now.toLocalDate()
        val points = listOf(
            8 * 60,            // 08:00 盘前情报
            9 * 60,            // 09:00 预热 / 盘前合集
            9 * 60 + 30,       // 09:30 上午段首
            13 * 60,           // 13:00 下午段首
            15 * 60,           // 15:00 尾盘
            15 * 60 + 10,      // 15:10 收盘总结
            15 * 60 + 20       // 15:20 APK afterClose（参数回流 + 胜率回写）
        )
        val nextMin = points.firstOrNull { it > hm }
        val target = if (nextMin != null) {
            LocalDateTime.of(today, java.time.LocalTime.of(nextMin / 60, nextMin % 60))
        } else {
            var d = today.plusDays(1)
            while (d.dayOfWeek.value !in 1..5) d = d.plusDays(1)
            LocalDateTime.of(d, java.time.LocalTime.of(9, 30))
        }
        val at = target.atZone(zone).toInstant().toEpochMilli()
        return if (at > nowMs) at else nowMs + 60_000L
    }

    /** 供设置页显示：本日轮次数 / 末轮时刻 / 成功与否。 */
    fun status(c: Context): String {
        val o = state(c)
        val n = o.optInt("total_rounds", 0)
        if (n == 0) return "守护已启动，本交易日暂无选股轮"
        val t = o.optLong("last_round_at", 0L)
        val hhmm = if (t > 0) {
            LocalDateTime.ofInstant(Instant.ofEpochMilli(t), ZoneId.systemDefault())
                .format(DateTimeFormatter.ofPattern("HH:mm:ss"))
        } else "—"
        return "本交易日 $n 轮 · 末轮 $hhmm · " +
            (if (o.optBoolean("last_round_ok", false)) "成功" else "失败") +
            (o.optString("last_round_note", "").takeIf { it.isNotBlank() }?.let { " ($it)" } ?: "")
    }
}
