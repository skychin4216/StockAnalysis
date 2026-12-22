package com.chin.stockanalysis.stock.database

import android.content.Context
import android.util.Log
import androidx.room.*
import androidx.sqlite.db.SupportSQLiteDatabase
import kotlinx.coroutines.flow.Flow

/**
 * ## 股票基本信息实体
 */
@Entity(tableName = "stock_basics")
data class StockBasicEntity(
    @PrimaryKey @ColumnInfo(name = "code") val code: String,
    @ColumnInfo(name = "name") val name: String,
    @ColumnInfo(name = "business") val business: String,
    @ColumnInfo(name = "chain_rationale") val chainRationale: String = ""
)

@Entity(tableName = "sector_stocks", indices = [Index(value = ["sector_key", "stock_code"], unique = true)])
data class SectorStockEntity(
    @PrimaryKey(autoGenerate = true) val id: Long = 0,
    @ColumnInfo(name = "sector_key") val sectorKey: String,
    @ColumnInfo(name = "sector_name") val sectorName: String,
    @ColumnInfo(name = "stock_code") val stockCode: String
)

@Entity(tableName = "weight_calibrations", indices = [Index(value = ["strategy_id", "calibrate_date"], unique = true)])
data class WeightCalibrationEntity(
    @PrimaryKey(autoGenerate = true) val id: Long = 0,
    @ColumnInfo(name = "strategy_id") val strategyId: String,
    @ColumnInfo(name = "calibrate_date") val calibrateDate: String,
    @ColumnInfo(name = "predict_date") val predictDate: String,
    @ColumnInfo(name = "hit_count") val hitCount: Int,
    @ColumnInfo(name = "accuracy") val accuracy: Double,
    @ColumnInfo(name = "weight_snapshot") val weightSnapshot: String,
    @ColumnInfo(name = "created_at") val createdAt: Long
)

// ── DAOs ──────────────────────────────────────────

@Dao
interface StockBasicDao {
    @Query("SELECT * FROM stock_basics WHERE code = :code") suspend fun getByCode(code: String): StockBasicEntity?
    @Query("SELECT * FROM stock_basics WHERE code IN (:codes)") suspend fun getByCodes(codes: List<String>): List<StockBasicEntity>
    @Query("SELECT * FROM stock_basics WHERE name LIKE '%' || :keyword || '%'") suspend fun searchByName(keyword: String): List<StockBasicEntity>
    @Query("SELECT * FROM stock_basics") suspend fun getAll(): List<StockBasicEntity>
    @Query("SELECT COUNT(*) FROM stock_basics") suspend fun count(): Int
    @Insert(onConflict = OnConflictStrategy.REPLACE) suspend fun insert(stock: StockBasicEntity)
    @Insert(onConflict = OnConflictStrategy.REPLACE) suspend fun insertAll(stocks: List<StockBasicEntity>)
}

@Dao
interface SectorStockDao {
    @Query("SELECT stock_code FROM sector_stocks WHERE sector_key = :sectorKey") suspend fun getStockCodesBySector(sectorKey: String): List<String>
    @Query("SELECT DISTINCT sector_name FROM sector_stocks WHERE sector_key = :sectorKey LIMIT 1") suspend fun getSectorName(sectorKey: String): String?
    @Query("SELECT DISTINCT sector_key FROM sector_stocks") suspend fun getAllSectorKeys(): List<String>
    @Query("SELECT DISTINCT sector_key FROM sector_stocks") fun getAllSectorKeysFlow(): Flow<List<String>>
    @Query("SELECT COUNT(*) FROM sector_stocks WHERE sector_key = :sectorKey") suspend fun countBySector(sectorKey: String): Int
    @Insert(onConflict = OnConflictStrategy.REPLACE) suspend fun insertAll(entries: List<SectorStockEntity>)
    @Query("DELETE FROM sector_stocks") suspend fun clearAll()
    @Query("SELECT stock_code FROM sector_stocks") suspend fun getAllStockCodes(): List<String>
    @Query("SELECT DISTINCT sector_name FROM sector_stocks WHERE stock_code = :stockCode LIMIT 3") suspend fun getSectorNamesByStockCode(stockCode: String): List<String>
    @Query("SELECT stock_code, sector_name FROM sector_stocks GROUP BY stock_code") suspend fun getAllStockSectorPairs(): List<StockSectorPair>
    /** 2026-10-10：快照反推板块热度用——返回 股票代码→板块键→板块名 三元组 */
    @Query("SELECT stock_code, sector_key, sector_name FROM sector_stocks") suspend fun getAllStockSectorTriples(): List<StockSectorTriple>
    /** 差集清理：删除该板块下已不在指定成分列表中的旧行（含历史错配脏数据） */
    @Query("DELETE FROM sector_stocks WHERE sector_key = :sectorKey AND stock_code NOT IN (:keepCodes)")
    suspend fun pruneSectorKeyNotIn(sectorKey: String, keepCodes: List<String>)
    /** 按板块键批量删除（升级清理历史"别名键"脏数据用） */
    @Query("DELETE FROM sector_stocks WHERE sector_key IN (:keys)")
    suspend fun deleteSectorKeys(keys: List<String>)
}

data class StockSectorPair(val stock_code: String, val sector_name: String)
data class StockSectorTriple(val stock_code: String, val sector_key: String, val sector_name: String)

@Dao
interface WeightCalibrationDao {
    @Insert(onConflict = OnConflictStrategy.REPLACE) suspend fun insert(entity: WeightCalibrationEntity)
    @Query("SELECT * FROM weight_calibrations WHERE strategy_id = :strategyId ORDER BY calibrate_date DESC LIMIT :limit") suspend fun getByStrategy(strategyId: String, limit: Int = 30): List<WeightCalibrationEntity>
    @Query("DELETE FROM weight_calibrations WHERE strategy_id = :strategyId") suspend fun deleteByStrategy(strategyId: String)
}

/** 用户自选股 DAO */
@Dao
interface UserWatchlistDao {
    @Query("SELECT * FROM user_watchlist WHERE status = :status ORDER BY added_date DESC") suspend fun getByStatus(status: String): List<UserWatchlistEntity>
    @Query("SELECT * FROM user_watchlist ORDER BY added_date DESC") suspend fun getAll(): List<UserWatchlistEntity>
    @Query("SELECT * FROM user_watchlist WHERE stock_code = :code LIMIT 1") suspend fun getByCode(code: String): UserWatchlistEntity?
    @Query("SELECT DISTINCT source FROM user_watchlist WHERE source != '' ORDER BY source") suspend fun getDistinctSources(): List<String>
    @Query("SELECT * FROM user_watchlist WHERE source = :source ORDER BY added_date DESC") suspend fun getBySource(source: String): List<UserWatchlistEntity>
    @Query("SELECT * FROM user_watchlist WHERE source = :source AND added_date = :date ORDER BY added_date DESC") suspend fun getBySourceAndDate(source: String, date: String): List<UserWatchlistEntity>
    @Insert(onConflict = OnConflictStrategy.REPLACE) suspend fun insert(entity: UserWatchlistEntity)
    @Insert(onConflict = OnConflictStrategy.REPLACE) suspend fun insertAll(entities: List<UserWatchlistEntity>)
    @Update suspend fun update(entity: UserWatchlistEntity)
    @Query("DELETE FROM user_watchlist WHERE stock_code = :code") suspend fun deleteByCode(code: String)
    @Query("DELETE FROM user_watchlist WHERE source = :source AND added_date = :date") suspend fun deleteBySourceAndDate(source: String, date: String)
    @Query("DELETE FROM user_watchlist") suspend fun clearAll()
}

/** AI 精选股 DAO */
@Dao
interface AiSelectedStockDao {
    @Query("SELECT * FROM ai_selected_stock WHERE selected_date = :date ORDER BY created_at DESC") suspend fun getByDate(date: String): List<AiSelectedStockEntity>
    @Query("SELECT * FROM ai_selected_stock ORDER BY created_at DESC") suspend fun getAll(): List<AiSelectedStockEntity>
    @Query("SELECT * FROM ai_selected_stock WHERE selected_date = :date ORDER BY created_at DESC") fun getByDateFlow(date: String): kotlinx.coroutines.flow.Flow<List<AiSelectedStockEntity>>
    @Insert(onConflict = OnConflictStrategy.REPLACE) suspend fun insert(entity: AiSelectedStockEntity)
    @Insert(onConflict = OnConflictStrategy.REPLACE) suspend fun insertAll(entities: List<AiSelectedStockEntity>)
    @Query("DELETE FROM ai_selected_stock WHERE selected_date != :today") suspend fun keepOnlyToday(today: String)
    @Query("DELETE FROM ai_selected_stock WHERE selected_date < :minDate") suspend fun deleteBeforeDate(minDate: String)
    @Query("SELECT * FROM ai_selected_stock WHERE selected_date >= :minDate ORDER BY created_at DESC")
    suspend fun getRecentDays(minDate: String): List<AiSelectedStockEntity>
    @Query("SELECT * FROM ai_selected_stock WHERE selected_date = (SELECT MAX(selected_date) FROM ai_selected_stock) ORDER BY created_at DESC")
    suspend fun getLatestBatch(): List<AiSelectedStockEntity>
    @Query("DELETE FROM ai_selected_stock") suspend fun clearAll()
    @Query("DELETE FROM ai_selected_stock WHERE selected_date = :date") suspend fun deleteByDate(date: String)
    @Query("DELETE FROM ai_selected_stock WHERE selected_date = :date AND source LIKE :prefix") suspend fun deleteByDateAndSourcePrefix(date: String, prefix: String)
    @Query("DELETE FROM ai_selected_stock WHERE stock_code = :code")
    suspend fun deleteByCode(code: String)
}

// ── Room Database ────────────────────────────────

@Database(
    entities = [
        StockBasicEntity::class, SectorStockEntity::class,
        com.chin.stockanalysis.conversation.ConversationEntity::class,
        com.chin.stockanalysis.memory.KeyMemoryEntity::class,
        com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity::class,
        com.chin.stockanalysis.strategy.backtest.DailySnapshotArchiveEntity::class,
        com.chin.stockanalysis.strategy.backtest.StrategyPredictionEntity::class,
        com.chin.stockanalysis.strategy.backtest.StrategyWeightSnapshotEntity::class,
        com.chin.stockanalysis.strategy.backtest.SectorDailyRecordEntity::class,
        com.chin.stockanalysis.news.NewsFactorEntity::class,
        WeightCalibrationEntity::class,
        com.chin.stockanalysis.strategy.trade.DailyPeriodResultEntity::class,
        com.chin.stockanalysis.strategy.trade.StrategyTradeFittingParamEntity::class,
        com.chin.stockanalysis.strategy.trade.DailyNewsHotPickEntity::class,
        com.chin.stockanalysis.strategy.trade.StrategyTradeOrderEntity::class,
        com.chin.stockanalysis.strategy.trade.StrategyTradeBacktestEntity::class,
        UserWatchlistEntity::class,
        AiSelectedStockEntity::class,
        com.chin.stockanalysis.strategy.topology.nodes.InstitutionalTipEntity::class,
        com.chin.stockanalysis.strategy.trade.PeriodHoldingProfitEntity::class,
        com.chin.stockanalysis.strategy.trade.TTradeRecordEntity::class,
        com.chin.stockanalysis.strategy.trade.TTradeRecommendationEntity::class,
        com.chin.stockanalysis.strategy.trade.TUnwindRecordEntity::class,
        com.chin.stockanalysis.strategy.trade.RealPositionEntity::class,
        com.chin.stockanalysis.strategy.backtest.SectorPeriodSummaryEntity::class,
        com.chin.stockanalysis.strategy.sector.UserFocusSectorEntity::class,
        com.chin.stockanalysis.strategy.backtest.IntradayKlineEntity::class,
        InstitutionalPickEntity::class,
        BacktestMetaEntity::class,
        BacktestSelectedStockEntity::class,
        DailyIntelEntity::class,
        PushRecordEntity::class,
        com.chin.stockanalysis.notification.NotifEntity::class,
        com.chin.stockanalysis.strategy.trade.PickPatrolEntity::class
    ],
    version = 39,
    exportSchema = false
)
abstract class StockDatabase : RoomDatabase() {
    abstract fun stockBasicDao(): StockBasicDao
    abstract fun sectorStockDao(): SectorStockDao
    abstract fun conversationDao(): com.chin.stockanalysis.conversation.ConversationDao
    abstract fun keyMemoryDao(): com.chin.stockanalysis.memory.KeyMemoryDao
    abstract fun dailySnapshotDao(): com.chin.stockanalysis.strategy.backtest.DailySnapshotDao
    abstract fun strategyPredictionDao(): com.chin.stockanalysis.strategy.backtest.StrategyPredictionDao
    abstract fun strategyWeightSnapshotDao(): com.chin.stockanalysis.strategy.backtest.StrategyWeightSnapshotDao
    abstract fun sectorDailyRecordDao(): com.chin.stockanalysis.strategy.backtest.SectorDailyRecordDao
    abstract fun sectorPeriodSummaryDao(): com.chin.stockanalysis.strategy.backtest.SectorPeriodSummaryDao
    abstract fun newsFactorDao(): com.chin.stockanalysis.news.NewsFactorDao
    abstract fun weightCalibrationDao(): WeightCalibrationDao
    abstract fun dailyPeriodResultDao(): com.chin.stockanalysis.strategy.trade.DailyPeriodResultDao
    abstract fun strategyTradeFittingParamDao(): com.chin.stockanalysis.strategy.trade.StrategyTradeFittingParamDao
    abstract fun dailyNewsHotPickDao(): com.chin.stockanalysis.strategy.trade.DailyNewsHotPickDao
    abstract fun strategyTradeOrderDao(): com.chin.stockanalysis.strategy.trade.StrategyTradeOrderDao
    abstract fun strategyTradeBacktestDao(): com.chin.stockanalysis.strategy.trade.StrategyTradeBacktestDao
    abstract fun userWatchlistDao(): UserWatchlistDao
    abstract fun aiSelectedStockDao(): AiSelectedStockDao
    abstract fun institutionalTipDao(): com.chin.stockanalysis.strategy.topology.nodes.InstitutionalTipDao
    abstract fun periodHoldingProfitDao(): com.chin.stockanalysis.strategy.trade.PeriodHoldingProfitDao
    abstract fun tTradeRecordDao(): com.chin.stockanalysis.strategy.trade.TTradeRecordDao
    abstract fun tTradeRecommendationDao(): com.chin.stockanalysis.strategy.trade.TTradeRecommendationDao
    abstract fun tUnwindRecordDao(): com.chin.stockanalysis.strategy.trade.TUnwindRecordDao
    abstract fun realPositionDao(): com.chin.stockanalysis.strategy.trade.RealPositionDao
    abstract fun userFocusSectorDao(): com.chin.stockanalysis.strategy.sector.UserFocusSectorDao
    abstract fun intradayKlineDao(): com.chin.stockanalysis.strategy.backtest.IntradayKlineDao
    abstract fun institutionalPickDao(): InstitutionalPickDao
    abstract fun backtestMetaDao(): BacktestMetaDao
    abstract fun backtestSelectedStockDao(): BacktestSelectedStockDao

    // 每日节奏（08:00 盘前情报 / 09:00 亚太情报 / 15:20 表格化复盘）
    abstract fun dailyIntelDao(): DailyIntelDao
    abstract fun pushRecordDao(): PushRecordDao

    // 通知中心（2026-09-25：通知历史落库，点击通知可看详情）
    abstract fun notifDao(): com.chin.stockanalysis.notification.NotifDao

    // 超仓仅巡诊候选（2026-12-19：按日期入库，替代 pick_patrol.json）
    abstract fun pickPatrolDao(): com.chin.stockanalysis.strategy.trade.PickPatrolDao

    companion object {
        const val DATABASE_NAME = "stock_analysis.db"
        private const val TAG = "StockDB"

        /**
         * 破坏性迁移回调：数据库版本升级时自动重建
         * 用户可先通过 DataExportImport 导出数据，升级后再导入
         */
        private val destructiveCallback = object : RoomDatabase.Callback() {
            override fun onDestructiveMigration(db: SupportSQLiteDatabase) {
                super.onDestructiveMigration(db)
                Log.w(TAG, "⚠️ 数据库结构变更，旧数据已清除。请使用『数据 → 导入』恢复数据。")
            }
        }

        @Volatile private var INSTANCE: StockDatabase? = null

        /**
         * v12 → v13 迁移：新增 institutional_tips 表（不破坏已有数据）
         */
        private val MIGRATION_12_13 = object : androidx.room.migration.Migration(12, 13) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL("""
                    CREATE TABLE IF NOT EXISTS `institutional_tips` (
                        `id` INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
                        `stock_code` TEXT NOT NULL,
                        `stock_name` TEXT NOT NULL DEFAULT '',
                        `sector` TEXT NOT NULL DEFAULT '',
                        `source` TEXT NOT NULL DEFAULT 'ai_chat',
                        `tip_type` TEXT NOT NULL DEFAULT 'research',
                        `summary` TEXT NOT NULL DEFAULT '',
                        `chat_id` TEXT NOT NULL DEFAULT '',
                        `created_date` TEXT NOT NULL DEFAULT '',
                        `expire_date` TEXT NOT NULL DEFAULT ''
                    )
                """.trimIndent())
                db.execSQL("CREATE INDEX IF NOT EXISTS `index_institutional_tips_stock_code` ON `institutional_tips` (`stock_code`)")
                db.execSQL("CREATE INDEX IF NOT EXISTS `index_institutional_tips_expire_date` ON `institutional_tips` (`expire_date`)")
                Log.i(TAG, "✅ v12→v13 迁移完成：已创建 institutional_tips 表（保留已有数据）")
            }
        }

        private val MIGRATION_13_14 = object : androidx.room.migration.Migration(13, 14) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL("""
                    CREATE TABLE IF NOT EXISTS `period_holding_profit` (
                        `id` INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
                        `period_type` TEXT NOT NULL,
                        `trade_date` TEXT NOT NULL,
                        `holding_count` INTEGER NOT NULL,
                        `total_cost` REAL NOT NULL,
                        `total_value` REAL NOT NULL,
                        `total_pnl` REAL NOT NULL,
                        `total_pnl_pct` REAL NOT NULL,
                        `stock_codes` TEXT NOT NULL DEFAULT '',
                        `created_at` INTEGER NOT NULL
                    )
                """.trimIndent())
                db.execSQL("CREATE UNIQUE INDEX IF NOT EXISTS `index_period_holding_profit_period_type_trade_date` ON `period_holding_profit` (`period_type`, `trade_date`)")
                Log.i(TAG, "✅ v13→v14 迁移完成：已创建 period_holding_profit 表（各周期持有收益独立固化）")
            }
        }

        /**
         * v14 → v15 迁移：新增 t_trade_records 表（做T/反T 日内交易记录）
         */
        private val MIGRATION_14_15 = object : androidx.room.migration.Migration(14, 15) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL("""
                    CREATE TABLE IF NOT EXISTS `t_trade_records` (
                        `id` INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
                        `stockCode` TEXT NOT NULL,
                        `stockName` TEXT NOT NULL,
                        `tradeDate` TEXT NOT NULL,
                        `tradeType` TEXT NOT NULL,
                        `quantity` INTEGER NOT NULL,
                        `price` REAL NOT NULL,
                        `pairedPrice` REAL NOT NULL,
                        `profit` REAL NOT NULL,
                        `profitPct` REAL NOT NULL,
                        `status` TEXT NOT NULL,
                        `periodType` TEXT NOT NULL,
                        `basePositionQty` INTEGER NOT NULL,
                        `createdAt` INTEGER NOT NULL
                    )
                """.trimIndent())
                Log.i(TAG, "✅ v14→v15 迁移完成：已创建 t_trade_records 表（做T/反T日内交易记录）")
            }
        }

        /**
         * v15 → v16 迁移：新增 real_positions 表（真实持仓手动导入）
         */
        private val MIGRATION_15_16 = object : androidx.room.migration.Migration(15, 16) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL("""
                    CREATE TABLE IF NOT EXISTS `real_positions` (
                        `id` INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
                        `stockCode` TEXT NOT NULL,
                        `stockName` TEXT NOT NULL,
                        `quantity` INTEGER NOT NULL,
                        `avgBuyPrice` REAL NOT NULL,
                        `buyDate` TEXT NOT NULL,
                        `periodType` TEXT NOT NULL DEFAULT '',
                        `sector` TEXT NOT NULL DEFAULT '',
                        `notes` TEXT NOT NULL DEFAULT '',
                        `isActive` INTEGER NOT NULL DEFAULT 1,
                        `createdAt` INTEGER NOT NULL,
                        `updatedAt` INTEGER NOT NULL
                    )
                """.trimIndent())
                Log.i(TAG, "✅ v15→v16 迁移完成：已创建 real_positions 表（真实持仓手动导入）")
            }
        }

        /**
         * v16 → v17 迁移：新增 t_trade_recommendations 表（做T推荐记录）
         */
        private val MIGRATION_16_17 = object : androidx.room.migration.Migration(16, 17) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL("""
                    CREATE TABLE IF NOT EXISTS `t_trade_recommendations` (
                        `id` INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
                        `stock_code` TEXT NOT NULL,
                        `stock_name` TEXT NOT NULL DEFAULT '',
                        `trade_date` TEXT NOT NULL,
                        `signal_type` TEXT NOT NULL,
                        `suggested_price` REAL NOT NULL,
                        `target_price` REAL NOT NULL,
                        `quantity` INTEGER NOT NULL,
                        `expected_profit_pct` REAL NOT NULL,
                        `reason` TEXT NOT NULL DEFAULT '',
                        `status` TEXT NOT NULL DEFAULT 'PENDING',
                        `source` TEXT NOT NULL DEFAULT 'REAL',
                        `executed_price` REAL NOT NULL DEFAULT 0,
                        `executed_at` INTEGER NOT NULL DEFAULT 0,
                        `created_at` INTEGER NOT NULL
                    )
                """.trimIndent())
                db.execSQL("CREATE UNIQUE INDEX IF NOT EXISTS `index_t_trade_recommendations_stock_code_trade_date_signal_type` ON `t_trade_recommendations` (`stock_code`, `trade_date`, `signal_type`)")
                db.execSQL("CREATE INDEX IF NOT EXISTS `index_t_trade_recommendations_status` ON `t_trade_recommendations` (`status`)")
                db.execSQL("CREATE INDEX IF NOT EXISTS `index_t_trade_recommendations_trade_date` ON `t_trade_recommendations` (`trade_date`)")
                Log.i(TAG, "✅ v16→v17 迁移完成：已创建 t_trade_recommendations 表（做T推荐记录）")
            }
        }

        /**
         * v17 → v18 迁移：t_trade_recommendations 新增做T结果跟踪字段
         */
        private val MIGRATION_17_18 = object : androidx.room.migration.Migration(17, 18) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL("ALTER TABLE `t_trade_recommendations` ADD COLUMN `period_type` TEXT NOT NULL DEFAULT ''")
                db.execSQL("ALTER TABLE `t_trade_recommendations` ADD COLUMN `peak_price_after` REAL NOT NULL DEFAULT 0.0")
                db.execSQL("ALTER TABLE `t_trade_recommendations` ADD COLUMN `trough_price_after` REAL NOT NULL DEFAULT 0.0")
                db.execSQL("ALTER TABLE `t_trade_recommendations` ADD COLUMN `target_hit` INTEGER NOT NULL DEFAULT 0")
                db.execSQL("ALTER TABLE `t_trade_recommendations` ADD COLUMN `virtual_profit_pct` REAL NOT NULL DEFAULT 0.0")
                Log.i(TAG, "✅ v17→v18 迁移完成：做T推荐新增跟踪字段（period_type, peak/trough, target_hit, virtual_profit）")
            }
        }

        /**
         * 2026-11-18 审查修：v18 → v19 迁移断链。旧版 addMigrations 缺 18→19，
         * v18 用户覆盖安装到 v34 时 Room 找不到路径 → fallbackToDestructiveMigration 清库，
         * 自选股/持仓全丢。当前 18→19 无 schema 变更（版本 bump 用于其它用途），补空迁移即可保住数据。
         */
        private val MIGRATION_18_19 = object : androidx.room.migration.Migration(18, 19) {
            override fun migrate(db: SupportSQLiteDatabase) {
                // v18→v19 无表结构变更：显式空迁移，阻止 destructive fallback 清库
            }
        }

        /**
         * v19 → v20 迁移：新增 user_focus_sectors 表（用户关注板块历史记录）
         */
        private val MIGRATION_19_20 = object : androidx.room.migration.Migration(19, 20) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL("""
                    CREATE TABLE IF NOT EXISTS `user_focus_sectors` (
                        `id` INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
                        `sector_name` TEXT NOT NULL,
                        `is_active` INTEGER NOT NULL DEFAULT 1,
                        `created_at` INTEGER NOT NULL DEFAULT 0
                    )
                """.trimIndent())
                db.execSQL("CREATE UNIQUE INDEX IF NOT EXISTS `index_user_focus_sectors_sector_name` ON `user_focus_sectors` (`sector_name`)")
                Log.i(TAG, "✅ v19→v20 迁移完成：已创建 user_focus_sectors 表")
            }
        }

        /**
         * v20 → v21 迁移：新增 intraday_kline 表（盘中分钟 K 线）
         */
        private val MIGRATION_20_21 = object : androidx.room.migration.Migration(20, 21) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL("""
                    CREATE TABLE IF NOT EXISTS `intraday_kline` (
                        `id` INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
                        `code` TEXT NOT NULL,
                        `name` TEXT NOT NULL DEFAULT '',
                        `datetime` TEXT NOT NULL,
                        `date` TEXT NOT NULL,
                        `open` REAL NOT NULL,
                        `close` REAL NOT NULL,
                        `high` REAL NOT NULL,
                        `low` REAL NOT NULL,
                        `volume` INTEGER NOT NULL,
                        `amount` REAL NOT NULL DEFAULT 0.0,
                        `interval_min` INTEGER NOT NULL DEFAULT 5
                    )
                """.trimIndent())
                db.execSQL("CREATE UNIQUE INDEX IF NOT EXISTS `index_intraday_kline_code_datetime_interval_min` ON `intraday_kline` (`code`, `datetime`, `interval_min`)")
                db.execSQL("CREATE INDEX IF NOT EXISTS `index_intraday_kline_date` ON `intraday_kline` (`date`)")
                Log.i(TAG, "✅ v20→v21 迁移完成：已创建 intraday_kline 表（盘中分钟 K 线）")
            }
        }

        /**
         * v21 → v22 迁移：新增 institutional_picks 表（机构推荐股票）
         */
        private val MIGRATION_21_22 = object : androidx.room.migration.Migration(21, 22) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL("""
                    CREATE TABLE IF NOT EXISTS `institutional_picks` (
                        `id` INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
                        `institution_name` TEXT NOT NULL,
                        `stock_code` TEXT NOT NULL,
                        `stock_name` TEXT NOT NULL DEFAULT '',
                        `recommend_date` TEXT NOT NULL DEFAULT '',
                        `target_price` REAL NOT NULL DEFAULT 0.0,
                        `reason` TEXT NOT NULL DEFAULT '',
                        `source_type` TEXT NOT NULL DEFAULT 'manual',
                        `sub_group` TEXT NOT NULL DEFAULT '',
                        `notes` TEXT NOT NULL DEFAULT '',
                        `created_at` INTEGER NOT NULL DEFAULT 0
                    )
                """.trimIndent())
                db.execSQL("CREATE INDEX IF NOT EXISTS `index_institutional_picks_institution_name` ON `institutional_picks` (`institution_name`)")
                db.execSQL("CREATE INDEX IF NOT EXISTS `index_institutional_picks_stock_code` ON `institutional_picks` (`stock_code`)")
                Log.i(TAG, "✅ v21→v22 迁移完成：已创建 institutional_picks 表（机构推荐股票）")
            }
        }

        /**
         * v22 → v23 迁移：user_watchlist 新增 notes 字段（统一推荐备注）
         */
        private val MIGRATION_22_23 = object : androidx.room.migration.Migration(22, 23) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL("ALTER TABLE `user_watchlist` ADD COLUMN `notes` TEXT NOT NULL DEFAULT ''")
                Log.i(TAG, "✅ v22→v23 迁移完成：user_watchlist 新增 notes 字段")
            }
        }

        /**
         * v23 → v24 迁移：real_positions 新增 currentPrice/pe/turnoverRate 字段（OCR 后网络行情增强）
         */
        private val MIGRATION_23_24 = object : androidx.room.migration.Migration(23, 24) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL("ALTER TABLE `real_positions` ADD COLUMN `currentPrice` REAL NOT NULL DEFAULT 0.0")
                db.execSQL("ALTER TABLE `real_positions` ADD COLUMN `pe` REAL NOT NULL DEFAULT 0.0")
                db.execSQL("ALTER TABLE `real_positions` ADD COLUMN `turnoverRate` REAL NOT NULL DEFAULT 0.0")
                Log.i(TAG, "✅ v23→v24 迁移完成：real_positions 新增 currentPrice/pe/turnoverRate 字段")
            }
        }

        /**
         * v24 → v25 迁移：新增 strategy_trade_backtests 表（历史回溯结果落库，按周期分别保存）
         */
        private val MIGRATION_24_25 = object : androidx.room.migration.Migration(24, 25) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL("""
                    CREATE TABLE IF NOT EXISTS `strategy_trade_backtests` (
                        `id` INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
                        `period_key` TEXT NOT NULL,
                        `strategy_id` TEXT NOT NULL,
                        `strategy_name` TEXT NOT NULL,
                        `trade_date` TEXT NOT NULL,
                        `total_days` INTEGER NOT NULL,
                        `signal_count` INTEGER NOT NULL,
                        `correct_count` INTEGER NOT NULL,
                        `accuracy` REAL NOT NULL,
                        `avg_return` REAL NOT NULL,
                        `max_gain` REAL NOT NULL,
                        `max_loss` REAL NOT NULL,
                        `created_at` INTEGER NOT NULL
                    )
                """.trimIndent())
                db.execSQL("CREATE UNIQUE INDEX IF NOT EXISTS `index_strategy_trade_backtests_period_key_strategy_id_trade_date` ON `strategy_trade_backtests` (`period_key`, `strategy_id`, `trade_date`)")
                Log.i(TAG, "✅ v24→v25 迁移完成：已创建 strategy_trade_backtests 表（回溯结果落库）")
            }
        }

        /**
         * v25 → v26 迁移：新增 backtest_meta（增量回溯状态/拟合矩阵）与
         * backtest_selected_stock（历史选中记录，中/长线长期保留、短期30天）
         */
        private val MIGRATION_25_26 = object : androidx.room.migration.Migration(25, 26) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL("""
                    CREATE TABLE IF NOT EXISTS `backtest_meta` (
                        `meta_key` TEXT NOT NULL,
                        `meta_value` TEXT NOT NULL,
                        PRIMARY KEY(`meta_key`)
                    )
                """.trimIndent())
                db.execSQL("""
                    CREATE TABLE IF NOT EXISTS `backtest_selected_stock` (
                        `id` INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
                        `period` TEXT NOT NULL,
                        `code` TEXT NOT NULL,
                        `name` TEXT NOT NULL,
                        `signal_date` TEXT NOT NULL,
                        `market_state` TEXT NOT NULL,
                        `buy_date` TEXT NOT NULL,
                        `buy_price` REAL NOT NULL,
                        `sell_date` TEXT,
                        `sell_price` REAL,
                        `ret_pct` REAL NOT NULL,
                        `exit_reason` TEXT NOT NULL,
                        `t_profit_pct` REAL NOT NULL,
                        `created_at` INTEGER NOT NULL
                    )
                """.trimIndent())
                db.execSQL("CREATE UNIQUE INDEX IF NOT EXISTS `index_backtest_selected_stock_period_signal_date_code` ON `backtest_selected_stock` (`period`, `signal_date`, `code`)")
                db.execSQL("CREATE INDEX IF NOT EXISTS `index_backtest_selected_stock_signal_date` ON `backtest_selected_stock` (`signal_date`)")
                Log.i(TAG, "✅ v25→v26 迁移完成：已创建 backtest_meta / backtest_selected_stock 表（增量回溯与选中记录）")
            }
        }

        /**
         * v26 → v27 迁移：新增每日节奏情报表 daily_intel（08:00 盘前 / 09:00 亚太 / 15:20 复盘）
         * 与推送账本 push_record。字段与 PC 侧 market_data.db.intel_report / push_record 一一对应。
         */
        private val MIGRATION_26_27 = object : androidx.room.migration.Migration(26, 27) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL("""
                    CREATE TABLE IF NOT EXISTS `daily_intel` (
                        `id` INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
                        `tradeDate` TEXT NOT NULL,
                        `slot` TEXT NOT NULL,
                        `createdAt` TEXT NOT NULL,
                        `title` TEXT NOT NULL,
                        `digest` TEXT NOT NULL,
                        `macroJson` TEXT NOT NULL,
                        `sectorsJson` TEXT NOT NULL,
                        `picksJson` TEXT NOT NULL,
                        `newsJson` TEXT NOT NULL,
                        `content` TEXT NOT NULL,
                        `pushed` INTEGER NOT NULL
                    )
                """.trimIndent())
                db.execSQL("CREATE INDEX IF NOT EXISTS `index_daily_intel_tradeDate` ON `daily_intel` (`tradeDate`)")
                db.execSQL("CREATE INDEX IF NOT EXISTS `index_daily_intel_slot` ON `daily_intel` (`slot`)")
                db.execSQL("""
                    CREATE TABLE IF NOT EXISTS `push_record` (
                        `id` INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
                        `tradeDate` TEXT NOT NULL,
                        `slot` TEXT NOT NULL,
                        `createdAt` TEXT NOT NULL,
                        `kind` TEXT NOT NULL,
                        `title` TEXT NOT NULL,
                        `codes` TEXT NOT NULL,
                        `ok` INTEGER NOT NULL,
                        `err` TEXT NOT NULL,
                        `content` TEXT NOT NULL
                    )
                """.trimIndent())
                db.execSQL("CREATE INDEX IF NOT EXISTS `index_push_record_tradeDate` ON `push_record` (`tradeDate`)")
                db.execSQL("CREATE INDEX IF NOT EXISTS `index_push_record_slot` ON `push_record` (`slot`)")
                Log.i(TAG, "✅ v26→v27 迁移完成：已创建 daily_intel / push_record 表（每日节奏情报与推送账本）")
            }
        }

        /**
         * v27 → v28 迁移：`sector_daily_record` 增加「板块市值 / 换手率」两列。
         *
         * 用途：板块资金流热力图需要把**绝对净流入**归一化成跨板块可比的强度
         * （净流入 ÷ 总市值）。老数据补默认 0，上层检测到市值<=0 时自动退化到
         * 板块内 Z-score 归一化，不会出现除零或整片同色。
         */
        private val MIGRATION_27_28 = object : androidx.room.migration.Migration(27, 28) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL("ALTER TABLE `sector_daily_record` ADD COLUMN `market_cap` REAL NOT NULL DEFAULT 0")
                db.execSQL("ALTER TABLE `sector_daily_record` ADD COLUMN `turnover_rate` REAL NOT NULL DEFAULT 0")
                // 实仓市净率：实体原先**根本没这列**，导致 PB 无论数据源有没有都存不进来
                // （用户反馈"实仓 PE/PB 是空的"）。
                db.execSQL("ALTER TABLE `real_positions` ADD COLUMN `pb` REAL NOT NULL DEFAULT 0")
                Log.i(TAG, "✅ v27→v28 迁移完成：sector_daily_record +market_cap/turnover_rate（热力图）；real_positions +pb（实仓估值）")
            }
        }

        private val MIGRATION_28_29 = object : androidx.room.migration.Migration(28, 29) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL("ALTER TABLE `real_positions` ADD COLUMN `accountId` TEXT NOT NULL DEFAULT 'main'")
                Log.i(TAG, "✅ v28→v29 迁移完成：real_positions +accountId（多账号持仓：量化持仓/华宝/同花顺…）")
            }
        }

        private val MIGRATION_29_30 = object : androidx.room.migration.Migration(29, 30) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL(
                    "CREATE TABLE IF NOT EXISTS `notif_record` (" +
                        "`id` INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL, " +
                        "`ts` INTEGER NOT NULL, " +
                        "`kind` TEXT NOT NULL, " +
                        "`title` TEXT NOT NULL, " +
                        "`content` TEXT NOT NULL, " +
                        "`tag` TEXT NOT NULL, " +
                        "`read` INTEGER NOT NULL)"
                )
                db.execSQL("CREATE INDEX IF NOT EXISTS `index_notif_record_ts` ON `notif_record` (`ts`)")
                db.execSQL("CREATE INDEX IF NOT EXISTS `index_notif_record_tag` ON `notif_record` (`tag`)")
                Log.i(TAG, "✅ v29→v30 迁移完成：notif_record（通知中心历史，点击通知可看详情）")
            }
        }

        /**
         * v30→v31：实仓增加「核心仓」标记 `is_core`（组合纪律个性化上限用）。
         * 默认 0（否），不破坏老数据。
         */
        private val MIGRATION_30_31 = object : androidx.room.migration.Migration(30, 31) {
            override fun migrate(db: SupportSQLiteDatabase) {
                // 包 try/catch：兼容上次崩溃残留的半迁移库（is_core 列已存在），避免 "duplicate column" 二次崩溃
                try {
                    db.execSQL("ALTER TABLE `real_positions` ADD COLUMN `is_core` INTEGER NOT NULL DEFAULT 0")
                } catch (_: Exception) {
                    Log.w(TAG, "⚠️ v30→v31 迁移：is_core 列已存在（半迁移残留），跳过 ADD COLUMN")
                }
                Log.i(TAG, "✅ v30→v31 迁移完成：real_positions +is_core（核心仓标记→组合纪律个性化单票上限）")
            }
        }

        /**
         * v31→v32：做T推荐表增加区间位置 + 时机（复刻 PC range_context，本地做T引擎计算）。
         * 默认 NULL（历史记录无该数据不报错）。
         */
        private val MIGRATION_31_32 = object : androidx.room.migration.Migration(31, 32) {
            override fun migrate(db: SupportSQLiteDatabase) {
                try {
                    db.execSQL("ALTER TABLE `t_trade_recommendations` ADD COLUMN `range_pos` REAL")
                } catch (_: Exception) {
                    Log.w(TAG, "⚠️ v31→v32 迁移：range_pos 列已存在（半迁移残留），跳过")
                }
                try {
                    db.execSQL("ALTER TABLE `t_trade_recommendations` ADD COLUMN `range_timing` TEXT")
                } catch (_: Exception) {
                    Log.w(TAG, "⚠️ v31→v32 迁移：range_timing 列已存在（半迁移残留），跳过")
                }
                Log.i(TAG, "✅ v31→v32 迁移完成：t_trade_recommendations +range_pos +range_timing")
            }
        }

        private val MIGRATION_32_33 = object : androidx.room.migration.Migration(32, 33) {
            override fun migrate(db: SupportSQLiteDatabase) {
                // 2026-10-11：t_trade_records 增加 source 列，区分真实持仓(REAL)与模拟跟随(SIM)
                db.execSQL("ALTER TABLE t_trade_records ADD COLUMN source TEXT NOT NULL DEFAULT 'REAL'")
            }
        }

        /**
         * v33→v34：新增 t_unwind_records 表（解套成交表，统计解套策略真实准确率）
         */
        private val MIGRATION_33_34 = object : androidx.room.migration.Migration(33, 34) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL("""
                    CREATE TABLE IF NOT EXISTS `t_unwind_records` (
                        `id` INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
                        `stockCode` TEXT NOT NULL,
                        `stockName` TEXT NOT NULL DEFAULT '',
                        `tradeDate` TEXT NOT NULL,
                        `action` TEXT NOT NULL DEFAULT 'HOLD',
                        `quantity` INTEGER NOT NULL DEFAULT 0,
                        `price` REAL NOT NULL DEFAULT 0.0,
                        `pairedPrice` REAL NOT NULL DEFAULT 0.0,
                        `profit` REAL NOT NULL DEFAULT 0.0,
                        `profitPct` REAL NOT NULL DEFAULT 0.0,
                        `status` TEXT NOT NULL DEFAULT 'OPEN',
                        `periodType` TEXT NOT NULL DEFAULT '',
                        `basePositionQty` INTEGER NOT NULL DEFAULT 0,
                        `createdAt` INTEGER NOT NULL DEFAULT 0,
                        `source` TEXT NOT NULL DEFAULT 'SIM'
                    )
                """.trimIndent())
                db.execSQL("CREATE UNIQUE INDEX IF NOT EXISTS `index_t_unwind_records_stockCode_tradeDate_action` ON `t_unwind_records` (`stockCode`, `tradeDate`, `action`)")
                Log.i(TAG, "✅ v33→v34 迁移完成：已创建 t_unwind_records 表（解套成交表，统计解套真实准确率）")
            }
        }

        /**
         * v34→v35：ai_selected_stock 增加结构化基本信息列
         * （六维波谷级别 wave_level / 股息档位 dividend_tier / 共振标记 resonance / 共振强度 resonance_strength）。
         * 历史记录默认空/0，弹窗检测到空值自动不展示，不破坏旧台账。
         */
        /** 2026-12-04：冷热分层 —— 新增日线冷表（与热表同列）。 */
        private val MIGRATION_35_36 = object : androidx.room.migration.Migration(35, 36) {
            override fun migrate(db: androidx.sqlite.db.SupportSQLiteDatabase) {
                db.execSQL(
                    "CREATE TABLE IF NOT EXISTS `daily_snapshot_archive` (" +
                        "`id` INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL, `code` TEXT NOT NULL, " +
                        "`name` TEXT NOT NULL, `date` TEXT NOT NULL, `open` REAL NOT NULL, " +
                        "`close` REAL NOT NULL, `high` REAL NOT NULL, `low` REAL NOT NULL, " +
                        "`volume` INTEGER NOT NULL, `amount` REAL NOT NULL, `change_pct` REAL NOT NULL, " +
                        "`turnover_rate` REAL NOT NULL, `main_net_inflow` REAL NOT NULL, `pe` REAL NOT NULL, " +
                        "`pb` REAL NOT NULL, `market_cap` REAL NOT NULL, `roe_ttm` REAL NOT NULL, " +
                        "`gross_margin_ttm` REAL NOT NULL, `debt_to_asset` REAL NOT NULL, " +
                        "`operating_cash_flow` REAL NOT NULL)"
                )
                db.execSQL("CREATE INDEX IF NOT EXISTS `index_daily_snapshot_archive_date` ON `daily_snapshot_archive` (`date`)")
                db.execSQL("CREATE UNIQUE INDEX IF NOT EXISTS `index_daily_snapshot_archive_code_date` ON `daily_snapshot_archive` (`code`, `date`)")
            }
        }

        private val MIGRATION_34_35 = object : androidx.room.migration.Migration(34, 35) {
            override fun migrate(db: SupportSQLiteDatabase) {
                try {
                    db.execSQL("ALTER TABLE `ai_selected_stock` ADD COLUMN `wave_level` TEXT NOT NULL DEFAULT ''")
                } catch (_: Exception) {
                    Log.w(TAG, "⚠️ v34→v35：wave_level 列已存在（半迁移残留），跳过")
                }
                try {
                    db.execSQL("ALTER TABLE `ai_selected_stock` ADD COLUMN `dividend_tier` TEXT NOT NULL DEFAULT ''")
                } catch (_: Exception) {
                    Log.w(TAG, "⚠️ v34→v35：dividend_tier 列已存在（半迁移残留），跳过")
                }
                try {
                    db.execSQL("ALTER TABLE `ai_selected_stock` ADD COLUMN `resonance` INTEGER NOT NULL DEFAULT 0")
                } catch (_: Exception) {
                    Log.w(TAG, "⚠️ v34→v35：resonance 列已存在（半迁移残留），跳过")
                }
                try {
                    db.execSQL("ALTER TABLE `ai_selected_stock` ADD COLUMN `resonance_strength` REAL NOT NULL DEFAULT 0")
                } catch (_: Exception) {
                    Log.w(TAG, "⚠️ v34→v35：resonance_strength 列已存在（半迁移残留），跳过")
                }
                Log.i(TAG, "✅ v34→v35 迁移完成：ai_selected_stock +wave_level/dividend_tier/resonance/resonance_strength")
            }
        }

        private val MIGRATION_36_37 = object : androidx.room.migration.Migration(36, 37) {
            override fun migrate(db: SupportSQLiteDatabase) {
                // 2026-12-11：修代码前缀串码（如 sh300548 实为深市创业板）。
                // 先删与正确前缀重复的旧行，再把剩余错前缀改为正确前缀；否则详情页会拿到停更的旧K线，
                // 表现为「最后一根长柱子/价格不更新」。
                val wrong = "(code LIKE 'sh3%' OR code LIKE 'sh002%' OR code LIKE 'sh003%' OR code LIKE 'sz6%' OR code LIKE 'sz688%')"
                db.execSQL("DELETE FROM `daily_snapshot` WHERE $wrong AND EXISTS " +
                    "(SELECT 1 FROM `daily_snapshot` d2 WHERE d2.code = " +
                    "CASE WHEN substr(`daily_snapshot`.code,1,2)='sh' THEN 'sz' ELSE 'sh' END || " +
                    "substr(`daily_snapshot`.code,3))")
                db.execSQL("UPDATE `daily_snapshot` SET code = " +
                    "CASE WHEN substr(code,1,2)='sh' THEN 'sz' ELSE 'sh' END || substr(code,3) WHERE $wrong")
                Log.i(TAG, "✅ v36→v37：daily_snapshot 代码前缀归一化")
            }
        }

        private val MIGRATION_37_38 = object : androidx.room.migration.Migration(37, 38) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL("CREATE TABLE IF NOT EXISTS `pick_patrol` (" +
                    "`id` INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL, " +
                    "`date` TEXT NOT NULL, `code` TEXT NOT NULL, `name` TEXT NOT NULL, " +
                    "`score` INTEGER NOT NULL, `price` REAL NOT NULL, `reason` TEXT NOT NULL, " +
                    "`held` INTEGER NOT NULL, `created_at` INTEGER NOT NULL)")
                db.execSQL("CREATE UNIQUE INDEX IF NOT EXISTS `index_pick_patrol_date_code` " +
                    "ON `pick_patrol` (`date`, `code`)")
                Log.i(TAG, "✅ v37→v38：新增 pick_patrol（超仓仅巡诊候选）表")
            }
        }

        /**
         * v38 → v39：并入 maosheng 线两项变更（本机线 v31/v32 曾单独占用版本号，dev 线未包含）：
         * ① daily_snapshot 成交量单位统一为「股」（东财 f56 为手，与新浪/clist 股混存差 100 倍）；
         * ② 补齐本地线曾加的列（is_core / market_cap / turnover_rate / pb / range_pos / range_timing），
         *    dev 线的 30→31、31→32 对本地线老库不会执行，故在此幂等补齐，避免 schema 校验失败走 destructive 清库。
         */
        private val MIGRATION_38_39 = object : androidx.room.migration.Migration(38, 39) {
            private fun hasColumn(db: SupportSQLiteDatabase, table: String, col: String): Boolean {
                db.query("PRAGMA table_info(`$table`)").use { c ->
                    val i = c.getColumnIndex("name")
                    while (c.moveToNext()) {
                        if (i >= 0 && c.getString(i) == col) return true
                    }
                }
                return false
            }

            private fun addColumn(db: SupportSQLiteDatabase, table: String, col: String, ddl: String) {
                if (!hasColumn(db, table, col)) {
                    runCatching { db.execSQL("ALTER TABLE `$table` ADD COLUMN $ddl") }
                        .onFailure { Log.w(TAG, "⚠️ v38→v39：$table.$col 已存在，跳过") }
                }
            }

            override fun migrate(db: SupportSQLiteDatabase) {
                // ① 成交量单位修复（幂等：修复后比值≈1，不再命中；amount 缺失的行不动）
                db.execSQL(
                    "UPDATE daily_snapshot SET volume = volume * 100 " +
                        "WHERE volume > 0 AND close > 0 AND amount > 1000 " +
                        "AND amount / (close * volume) BETWEEN 50 AND 200"
                )
                // ② 补齐本地线新增列
                addColumn(db, "real_positions", "is_core", "`is_core` INTEGER NOT NULL DEFAULT 0")
                addColumn(db, "real_positions", "pb", "`pb` REAL NOT NULL DEFAULT 0")
                addColumn(db, "sector_daily_record", "market_cap", "`market_cap` REAL NOT NULL DEFAULT 0")
                addColumn(db, "sector_daily_record", "turnover_rate", "`turnover_rate` REAL NOT NULL DEFAULT 0")
                addColumn(db, "t_trade_recommendations", "range_pos", "`range_pos` REAL")
                addColumn(db, "t_trade_recommendations", "range_timing", "`range_timing` TEXT")
                Log.i(TAG, "✅ v38→v39：成交量单位归一股 + 本地线列补齐")
            }
        }

        fun getInstance(context: Context): StockDatabase {
            return INSTANCE ?: synchronized(this) {
                INSTANCE ?: Room.databaseBuilder(
                    context.applicationContext,
                    StockDatabase::class.java,
                    DATABASE_NAME
                )
                    .addMigrations(MIGRATION_12_13, MIGRATION_13_14, MIGRATION_14_15, MIGRATION_15_16, MIGRATION_16_17, MIGRATION_17_18, MIGRATION_18_19, MIGRATION_19_20, MIGRATION_20_21, MIGRATION_21_22, MIGRATION_22_23, MIGRATION_23_24, MIGRATION_24_25, MIGRATION_25_26, MIGRATION_26_27, MIGRATION_27_28, MIGRATION_28_29, MIGRATION_29_30, MIGRATION_30_31, MIGRATION_31_32, MIGRATION_32_33, MIGRATION_33_34, MIGRATION_34_35, MIGRATION_35_36, MIGRATION_36_37, MIGRATION_37_38, MIGRATION_38_39)
                    .fallbackToDestructiveMigration()
                    .addCallback(destructiveCallback)
                    .build()
                    .also { INSTANCE = it }
            }
        }

        /**
         * 清除 Room 实例缓存（从 SAF 备份恢复后调用，强制重新打开数据库）
         */
        fun clearInstance() {
            synchronized(this) {
                INSTANCE?.close()
                INSTANCE = null
                Log.i(TAG, "🔁 数据库实例已清除")
            }
        }
    }
}