package com.chin.stockanalysis.strategy.trade

import androidx.room.Entity
import androidx.room.PrimaryKey
import androidx.room.ColumnInfo
import androidx.room.Dao
import androidx.room.Insert
import androidx.room.Query
import androidx.room.OnConflictStrategy
import androidx.room.Delete

/**
 * 真实持仓记录（手动导入）
 *
 * 用户从券商APP查看真实持仓后，手动输入到本表。
 * 系统对真实持仓生成做T信号和持仓规划建议，
 * 但不直接下单到券商——仅提供决策参考。
 *
 * 使用场景：
 * 1. 用户在券商APP查看持仓 → 手动录入到此 → 系统生成做T建议
 * 2. 用户按建议在券商APP手动执行 → 回来记录做T结果
 * 3. 系统统计真实持仓的做T收益
 */
@Entity(tableName = "real_positions")
data class RealPositionEntity(
    @PrimaryKey(autoGenerate = true) val id: Long = 0,
    val stockCode: String,            // 股票代码 sh600xxx / sz000xxx
    val stockName: String,            // 股票名称
    val quantity: Int,                // 持有数量（股）
    val avgBuyPrice: Double,          // 买入均价
    val buyDate: String,              // 首次买入日期 yyyy-MM-dd
    val periodType: String = "",      // 分类：ShortTermQuant / MidTermQuant / LongTermQuant（空串=未分类）
    val sector: String = "",          // 板块
    val notes: String = "",           // 备注
    val isActive: Boolean = true,     // 是否仍持有（false=已清仓）
    val currentPrice: Double = 0.0,   // 最新价（网络API获取）
    val pe: Double = 0.0,             // 市盈率（PE-TTM，实时行情 f9）
    // 2026-09-22 补：此前**实体里根本没有 pb 列**，所以市净率无论数据源有没有都写不进来
    // （用户反馈"实仓 PE/PB 是空的"）。与 pe 同源（东财 f23）。
    @ColumnInfo(defaultValue = "0")
    val pb: Double = 0.0,             // 市净率
    val turnoverRate: Double = 0.0,   // 换手率
    // 2026-09-24 多账号持仓：main=量化持仓（主账户）；其余为其他券商/账号（华宝/同花顺…）
    @ColumnInfo(defaultValue = "main")
    val accountId: String = "main",
    val createdAt: Long = System.currentTimeMillis(),
    val updatedAt: Long = System.currentTimeMillis(),
    // 2026-10-06：核心仓标记。组合纪律卡片据此放宽单票上限（核心仓允许到硬上限 50%，
    // 其余按 healthScore 个性化 30%~50%）。默认 false，迁移列 is_core 默认 0。
    // ⚠️ 必须显式指定 name="is_core"：Room 不会自动把 isCore 转成 is_core，
    //    否则期望列名(isCore) 与磁盘实际列名(is_core) 不符 → 架构校验崩溃。
    @ColumnInfo(name = "is_core", defaultValue = "0")
    val isCore: Boolean = false
)

@Dao
interface RealPositionDao {
    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun insert(position: RealPositionEntity): Long

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun insertAll(positions: List<RealPositionEntity>)

    @Delete
    suspend fun delete(position: RealPositionEntity)

    /** 2026-12-05：模拟建仓时本机还没有该票日线 → 成本价 0；导入 K 线后回填。 */
    @Query("UPDATE real_positions SET avgBuyPrice = :px, currentPrice = :px, updatedAt = :ts WHERE id = :id AND avgBuyPrice <= 0")
    suspend fun fixZeroCost(id: Long, px: Double, ts: Long = System.currentTimeMillis())

    @Query("SELECT * FROM real_positions WHERE isActive = 1")
    suspend fun activePositions(): List<RealPositionEntity>

    @Query("DELETE FROM real_positions WHERE id = :id")
    suspend fun deleteById(id: Long)

    @Query("DELETE FROM real_positions WHERE stockCode = :code")
    suspend fun deleteByCode(code: String)

    @Query("DELETE FROM real_positions WHERE REPLACE(REPLACE(REPLACE(stockCode, 'sh', ''), 'sz', ''), 'bj', '') = :bareCode")
    suspend fun deleteByBareCode(bareCode: String)

    @Query("UPDATE real_positions SET isActive = 0, updatedAt = :updatedAt WHERE id = :id")
    suspend fun markInactive(id: Long, updatedAt: Long = System.currentTimeMillis())

    @Query("UPDATE real_positions SET quantity = :quantity, avgBuyPrice = :avgBuyPrice, updatedAt = :updatedAt WHERE id = :id")
    suspend fun updateQuantity(id: Long, quantity: Int, avgBuyPrice: Double, updatedAt: Long = System.currentTimeMillis())

    @Query("UPDATE real_positions SET stockName = :name, updatedAt = :updatedAt WHERE id = :id")
    suspend fun updateStockName(id: Long, name: String, updatedAt: Long = System.currentTimeMillis())

    @Query("UPDATE real_positions SET quantity = :quantity, avgBuyPrice = :avgBuyPrice, stockName = :name, sector = :sector, notes = :notes, is_core = :isCore, updatedAt = :updatedAt WHERE id = :id")
    suspend fun updatePosition(id: Long, quantity: Int, avgBuyPrice: Double, name: String, sector: String, notes: String, isCore: Boolean, updatedAt: Long = System.currentTimeMillis())

    /** 仅更新股票代码（编辑持仓允许修正误填的代码，如把名称改成正确代码） */
    @Query("UPDATE real_positions SET stockCode = :stockCode, updatedAt = :updatedAt WHERE id = :id")
    suspend fun updatePositionCode(id: Long, stockCode: String, updatedAt: Long = System.currentTimeMillis())

    @Query("SELECT * FROM real_positions WHERE isActive = 1 ORDER BY updatedAt DESC")
    suspend fun getAllActive(): List<RealPositionEntity>

    @Query("SELECT * FROM real_positions WHERE isActive = 1 AND periodType = :period ORDER BY updatedAt DESC")
    suspend fun getByPeriod(period: String): List<RealPositionEntity>

    @Query("SELECT * FROM real_positions WHERE stockCode = :code AND isActive = 1 LIMIT 1")
    suspend fun getByCode(code: String): RealPositionEntity?

    @Query("SELECT * FROM real_positions WHERE accountId = :accountId AND stockCode = :code AND isActive = 1 LIMIT 1")
    suspend fun getByAccountAndCode(accountId: String, code: String): RealPositionEntity?

    @Query("SELECT COUNT(*) FROM real_positions WHERE isActive = 1")
    suspend fun getActiveCount(): Int

    @Query("SELECT * FROM real_positions ORDER BY updatedAt DESC")
    suspend fun getAll(): List<RealPositionEntity>

    @Query("SELECT * FROM real_positions WHERE isActive = 1 AND accountId = :accountId ORDER BY updatedAt DESC")
    suspend fun getAllActiveByAccount(accountId: String): List<RealPositionEntity>

    /** 某账户全部记录（含已清仓），用于模拟精选的「5 日内不重复买入」与 5 日统计 */
    @Query("SELECT * FROM real_positions WHERE accountId = :accountId ORDER BY updatedAt DESC")
    suspend fun getAllByAccount(accountId: String): List<RealPositionEntity>

    /** 删除某账户全部持仓（2026-09-26 修复：原 getAllActive() 会清掉所有账户） */
    @Query("DELETE FROM real_positions WHERE accountId = :accountId")
    suspend fun deleteByAccount(accountId: String)

    @Query("SELECT COUNT(*) FROM real_positions WHERE isActive = 1 AND accountId = :accountId")
    suspend fun getActiveCountByAccount(accountId: String): Int

    @Query("SELECT COALESCE(MAX(id), 0) FROM real_positions")
    suspend fun getMaxId(): Long

    /**
     * 回写实仓的行情价与估值。
     *
     * ## ★ 2026-09-22 两处修正（用户反馈"实仓 PE/PB 是空的"）
     *
     * **1. 补 `pb`** —— 旧签名**根本没有这个参数**，所以市净率无论数据源有没有
     *    都写不进实仓表。这是"PB 永远为空"的直接原因。
     *
     * **2. `pe` / `pb` / `turnoverRate` 改为「仅在 > 0 时才覆盖」**
     *    实仓日K补拉走的是东财**日K接口**，该接口**不含基本面**（没有 f9/f23），
     *    返回的 pe/pb 恒为 0。旧写法无条件覆盖，会把 `FundamentalsProvider`
     *    辛苦填好的 PE **反向清零** —— 这比"数据缺失"更糟：本来有值，同步一次变空。
     *    `currentPrice` 仍然无条件覆盖（价格必须来自刚拉的 K 线，调用处已校验 > 0）。
     */
    @Query(
        """UPDATE real_positions SET
             currentPrice = :currentPrice,
             pe = CASE WHEN :pe > 0 THEN :pe ELSE pe END,
             pb = CASE WHEN :pb > 0 THEN :pb ELSE pb END,
             turnoverRate = CASE WHEN :turnoverRate > 0 THEN :turnoverRate ELSE turnoverRate END,
             updatedAt = :updatedAt
           WHERE id = :id"""
    )
    suspend fun updateMarketData(
        id: Long, currentPrice: Double, pe: Double, pb: Double,
        turnoverRate: Double, updatedAt: Long = System.currentTimeMillis()
    )
}
