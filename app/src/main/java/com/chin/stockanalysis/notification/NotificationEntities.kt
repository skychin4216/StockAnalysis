package com.chin.stockanalysis.notification

import androidx.room.Dao
import androidx.room.Entity
import androidx.room.Index
import androidx.room.Insert
import androidx.room.PrimaryKey
import androidx.room.Query
import kotlinx.coroutines.flow.Flow

/**
 * ## 通知中心账本（2026-09-25 用户需求）
 *
 * 背景：APK 会自动发通知（做T买入 / AutoQuant 决策 / PC 推送…），但点击通知只回到主界面，
 * **看不到详情、也没有历史**。故把每条发出的通知落库，配合 `NotificationCenterActivity`
 * 做「通知历史列表 + 全文详情」。
 *
 * @property kind  来源分类：t_trade(做T) / autoquant(AutoQuant 决策) / pc_push(PC 推送)
 *                 / intel(情报) / review(复盘) / notice(其它)
 * @property tag   去重/定位标签，通知点击用它（或 id）定位到具体一条
 */
@Entity(
    tableName = "notif_record",
    indices = [Index("ts"), Index("tag")]
)
data class NotifEntity(
    @PrimaryKey(autoGenerate = true) val id: Long = 0,
    val ts: Long = System.currentTimeMillis(),
    val kind: String = "notice",
    val title: String = "",
    val content: String = "",
    val tag: String = "",
    val read: Boolean = false
) {
    /** 来源中文名（列表徽标用） */
    val kindLabel: String
        get() = when (kind) {
            "t_trade" -> "做T"
            "autoquant" -> "自主决策"
            "pc_push" -> "云端推送"
            "intel" -> "情报"
            "review" -> "复盘"
            "signal" -> "信号"
            else -> "通知"
        }
}

@Dao
interface NotifDao {

    @Insert
    suspend fun insert(entity: NotifEntity): Long

    @Query("SELECT * FROM notif_record ORDER BY ts DESC LIMIT :limit")
    suspend fun recent(limit: Int = 200): List<NotifEntity>

    @Query("SELECT * FROM notif_record ORDER BY ts DESC LIMIT :limit")
    fun recentFlow(limit: Int = 200): Flow<List<NotifEntity>>

    @Query("SELECT * FROM notif_record WHERE kind = :kind ORDER BY ts DESC LIMIT :limit")
    suspend fun listByKind(kind: String, limit: Int = 50): List<NotifEntity>

    @Query("SELECT * FROM notif_record WHERE id = :id")
    suspend fun byId(id: Long): NotifEntity?

    @Query("SELECT * FROM notif_record WHERE tag = :tag ORDER BY ts DESC LIMIT 1")
    suspend fun byTag(tag: String): NotifEntity?

    @Query("UPDATE notif_record SET read = 1 WHERE id = :id")
    suspend fun markRead(id: Long)

    @Query("UPDATE notif_record SET read = 1 WHERE read = 0")
    suspend fun markAllRead()

    @Query("SELECT COUNT(*) FROM notif_record WHERE read = 0")
    suspend fun unreadCount(): Int

    @Query("SELECT COUNT(*) FROM notif_record WHERE read = 0 AND kind NOT IN (:kinds)")
    suspend fun unreadCountExcluding(kinds: List<String>): Int

    /** 只保留最近 N 天，避免无限膨胀 */
    @Query("DELETE FROM notif_record WHERE ts < :before")
    suspend fun clearBefore(before: Long): Int

    @Query("DELETE FROM notif_record")
    suspend fun clearAll()
}
