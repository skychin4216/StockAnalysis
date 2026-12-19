package com.chin.stockanalysis.strategy.trade

import androidx.room.ColumnInfo
import androidx.room.Dao
import androidx.room.Entity
import androidx.room.Index
import androidx.room.Insert
import androidx.room.OnConflictStrategy
import androidx.room.PrimaryKey
import androidx.room.Query

/**
 * 超仓仅巡诊候选（2026-12-19 用户口径：按日期入库，方便搜索/查询，替代 filesDir/pick_patrol.json）。
 *
 * AutoTradeExecutor.autoBuyNew 被「持仓数≥3 / 仓位市值≥6层仓」挡住时写入；
 * TPatrolFragment 读取并按入选价回看 D+1~D+5 最高价（成功=窗口最高 ≥ 入选价×1.001）。
 */
@Entity(
    tableName = "pick_patrol",
    indices = [Index(value = ["date", "code"], unique = true)]
)
data class PickPatrolEntity(
    @PrimaryKey(autoGenerate = true) val id: Long = 0,
    val date: String,                                  // 入选日 yyyy-MM-dd
    val code: String,                                  // 6位裸代码
    val name: String = "",
    val score: Int = 0,
    val price: Double = 0.0,                           // 入选价（信号价）
    val reason: String = "",                           // 仅巡诊原因（持仓超标/仓位超标）
    val held: Int = 0,                                 // 当时持仓只数
    @ColumnInfo(name = "created_at") val createdAt: Long = System.currentTimeMillis()
)

@Dao
interface PickPatrolDao {
    @Insert(onConflict = OnConflictStrategy.IGNORE)
    suspend fun insertAll(rows: List<PickPatrolEntity>): List<Long>

    @Query("SELECT code FROM pick_patrol WHERE date = :date")
    suspend fun codesOn(date: String): List<String>

    @Query("SELECT * FROM pick_patrol WHERE date >= :since ORDER BY date DESC, score DESC, code ASC")
    suspend fun getSince(since: String): List<PickPatrolEntity>

    @Query("SELECT * FROM pick_patrol WHERE code LIKE '%' || :code6 ORDER BY date DESC LIMIT :limit")
    suspend fun byCode(code6: String, limit: Int = 50): List<PickPatrolEntity>

    @Query("DELETE FROM pick_patrol WHERE date < :before")
    suspend fun pruneBefore(before: String)
}
