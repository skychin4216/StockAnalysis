package com.chin.stockanalysis.strategy.backtest

import androidx.room.*

@Entity(
    tableName = "sector_daily_record",
    indices = [Index(value = ["date"]), Index(value = ["sector_code", "date"], unique = true)]
)
data class SectorDailyRecordEntity(
    @PrimaryKey(autoGenerate = true)
    val id: Long = 0,
    @ColumnInfo(name = "date") val date: String,
    @ColumnInfo(name = "sector_code") val sectorCode: String,
    @ColumnInfo(name = "sector_name") val sectorName: String,
    @ColumnInfo(name = "change_pct") val changePct: Double,
    @ColumnInfo(name = "main_net_inflow") val mainNetInflow: Double,
    @ColumnInfo(name = "hot_score") val hotScore: Double,
    @ColumnInfo(name = "composite_score") val compositeScore: Double,
    @ColumnInfo(name = "rank") val rank: Int,
    @ColumnInfo(name = "is_hot") val isHot: String,
    @ColumnInfo(name = "consecutive_hot_days") val consecutiveHotDays: Int = 0,

    /**
     * 板块**总市值**（亿元，东财 `f20`）。2026-09-22 随热力图一起新增。
     *
     * 为什么需要它：`mainNetInflow` 是**绝对额**，跨板块不可比 ——
     * 银行板块日净流入 10 亿 vs 小盘题材 2 亿，看起来银行强 5 倍；
     * 但银行总市值约 5 万亿、题材约 300 亿，**单位市值承载的资金差 80 倍**，
     * 真正的"资金涌入"是题材。所以必须除以市值才是可比强度。
     *
     * 0 = 未知（2026-09-22 之前的历史数据），此时上层退化为**板块内 Z-score**。
     */
    @ColumnInfo(name = "market_cap", defaultValue = "0") val marketCap: Double = 0.0,

    /**
     * 板块**换手率**（%，东财 `f8`）。与资金流强度互为印证：
     * 高换手 + 高净流入 = 真活跃；高换手 + 净流出 = 出货。
     */
    @ColumnInfo(name = "turnover_rate", defaultValue = "0") val turnoverRate: Double = 0.0
)

/**
 * 资金流强度（%）= 主力净流入 / 总市值 × 100。
 *
 * 热力图着色的**主指标**。绝对净流入会系统性偏向大市值板块，除市值后
 * 表示"每 100 元市值今天净流入多少钱"，跨板块可比 —— 即**换手率 + CMF 的思路**。
 *
 * @return 市值未知（<=0，老数据）时返回 null，由上层退化到板块内 Z-score。
 */
fun SectorDailyRecordEntity.flowIntensity(): Double? =
    if (marketCap > 0) mainNetInflow / marketCap * 100.0 else null

@Dao
interface SectorDailyRecordDao {
    @Query("SELECT * FROM sector_daily_record WHERE date = :date ORDER BY rank ASC")
    suspend fun getByDate(date: String): List<SectorDailyRecordEntity>

    @Query("SELECT * FROM sector_daily_record WHERE sector_code = :code ORDER BY date DESC LIMIT :limit")
    suspend fun getBySectorCode(code: String, limit: Int = 30): List<SectorDailyRecordEntity>

    @Query("SELECT * FROM sector_daily_record WHERE date IN (SELECT DISTINCT date FROM sector_daily_record ORDER BY date DESC LIMIT :days)")
    suspend fun getRecentDays(days: Int = 60): List<SectorDailyRecordEntity>

    @Query("SELECT DISTINCT date FROM sector_daily_record ORDER BY date DESC LIMIT :limit")
    suspend fun getAvailableDates(limit: Int = 60): List<String>

    /** 总行数（2026-10-25：热力图磁盘缓存的数据指纹用，轻量 COUNT 不扫明细） */
    @Query("SELECT COUNT(*) FROM sector_daily_record")
    suspend fun countAll(): Int

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun insertAll(records: List<SectorDailyRecordEntity>)

    @Query("DELETE FROM sector_daily_record WHERE date < :beforeDate")
    suspend fun deleteOlderThan(beforeDate: String): Int

    @Query("SELECT sector_code, COUNT(*) as cnt, SUM(CASE WHEN is_hot IN ('S','A') THEN 1 ELSE 0 END) as hot_cnt FROM sector_daily_record GROUP BY sector_code ORDER BY hot_cnt DESC LIMIT :limit")
    suspend fun getTopHotSectors(limit: Int = 10): List<HotSectorStat>
}

data class HotSectorStat(
    val sector_code: String,
    val cnt: Int,
    val hot_cnt: Int
)