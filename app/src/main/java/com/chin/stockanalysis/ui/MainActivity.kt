package com.chin.stockanalysis.ui

import android.app.AlertDialog
import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.util.Log
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import androidx.viewpager2.adapter.FragmentStateAdapter
import androidx.viewpager2.widget.ViewPager2
import com.chin.stockanalysis.ApiConfigManager
import com.chin.stockanalysis.config.FeatureFlagManager
import com.chin.stockanalysis.strategy.backtest.BacktestParamsLoader
import com.chin.stockanalysis.config.LanguageManager
import com.chin.stockanalysis.R
import com.chin.stockanalysis.conversation.ConversationRepository
import com.chin.stockanalysis.databinding.ActivityMainBinding
import com.chin.stockanalysis.news.HotSectorNewsUpdater
import com.chin.stockanalysis.service.SsaAlertOverlayService
import com.chin.stockanalysis.stock.database.StockDataCenter
import com.chin.stockanalysis.strategy.ssa.SsaAlertStore
import com.chin.stockanalysis.storage.BackupManager
import com.chin.stockanalysis.update.AppUpdateManager
import com.google.android.material.bottomnavigation.BottomNavigationView
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * 主 Activity — 风格五 Tab 布局
 *
 * 对话(0) | 智能体(1) | 股票(2) | 量化选股(3) | 我的(4)
 */
class MainActivity : AppCompatActivity() {

    private lateinit var binding: ActivityMainBinding
    private lateinit var viewPager: ViewPager2
    private lateinit var bottomNav: BottomNavigationView

    companion object {
        private const val REQUEST_BACKUP_FOLDER = 9001
        /** 通知点击携带：希望切换到的「工作台」顶部视图模式（0选股/1做T/2解套/3回测/4SSA/5统计） */
        const val EXTRA_TRADE_MODE = "trade_mode"
    }

    // Material BottomNavigationView **硬上限 5 项**（6 项 → FATAL 打不开 App）。
    // 2026-12-17 用户口径：对话改为全屏弹窗(AiChatHostDialog)，底栏第 2 位换成最高频的持仓。
    // ChatTabFragment 类保留（作为弹窗内容），AnalysisMode 等依赖不受影响。
    private val tabFragments: List<Fragment> by lazy {
        listOf(
            StrategyFragment(),    // 0 - 工作台
            StockTabFragment(),    // 1 - 股池
            com.chin.stockanalysis.strategy.trade.HoldingsMergedFragment(),  // 2 - 持仓（原对话位）
            RemoteTabFragment(),   // 3 - 远程
            SettingsFragment()     // 4 - 我的
        )
    }

    override fun attachBaseContext(newBase: Context) {
        super.attachBaseContext(LanguageManager.applyLanguage(newBase))
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        // 应用夜间模式（跟随系统/浅色/深色），须在 super.onCreate 之前
        com.chin.stockanalysis.config.NightModeManager.apply(this)
        super.onCreate(savedInstanceState)
        // 2026-10-24：每次构建 versionCode 递增，启动打印版本便于通过 logcat 确认装的是哪一版
        Log.i(
            "AppVersion",
            "StockAnalysis 启动 | versionName=v${AppUpdateManager.currentVersionName(this)} | versionCode=${AppUpdateManager.currentVersionCode(this)}"
        )
        binding = ActivityMainBinding.inflate(layoutInflater)
        setContentView(binding.root)
        initGlobalServices()
        // 加载三年 walk-forward 固化参数（assets/backtest_params.json），失败时静默降级到代码默认
        BacktestParamsLoader.load(applicationContext)
        setupSystemBars()
        // 2026-11-12：大盘突发异动走系统通知；Android 13+ 首次进入补运行时通知权限申请。
        com.chin.stockanalysis.service.MarketShockStore.requestNotificationPermissionIfNeeded(this)
        setupViewPager()
        setupBottomNavigation()
        // 处理启动时的分享意图
        handleShareIntent(intent)
        // 处理通知点击：直接切到对应工作台 tab（不再打开全屏通知中心）
        handleTradeModeIntent(intent)
        // 2026-11-14：点「盘段守护」通知 → 弹出守护状态框
        handleDaemonStatusIntent(intent)
        // 返回键：智能体对话页返回时应回到智能体列表，而非退出 App
        onBackPressedDispatcher.addCallback(this, object : androidx.activity.OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                val agentChatFragment = supportFragmentManager.findFragmentByTag("agent_chat")
                if (agentChatFragment != null) {
                    val agentTab = supportFragmentManager.fragments
                        .firstOrNull { it is AgentTabFragment } as? AgentTabFragment
                    if (agentTab != null) {
                        agentTab.closeAgentChat()
                        return
                    }
                }
                isEnabled = false
                onBackPressedDispatcher.onBackPressed()
            }
        })
    }

    override fun onNewIntent(intent: android.content.Intent?) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleShareIntent(intent)
        handleTradeModeIntent(intent)
        handleDaemonStatusIntent(intent)
    }

    /** 2026-11-14：点「盘段守护」通知后的状态框（原先通知没有 contentIntent，点了没反应）。 */
    private fun handleDaemonStatusIntent(intent: android.content.Intent?) {
        if (intent == null) return
        if (!intent.getBooleanExtra("open_daemon_status", false)) return
        intent.removeExtra("open_daemon_status")
        // 2026-11-26 用户要求：不只显示文字，直接列出候选股票，点击进详情页
        DaemonStatusDialog.show(this, lifecycleScope) { code, name ->
            runCatching {
            val detailIntent = StockDetailFragment.buildIntent(this, code, name)
            startActivity(detailIntent)
            }
        }
    }

    /**
     * 通知点击：在当前 UI 内直接切换工作台对应子视图（0选股/1做T/2解套/3回测/4SSA/5统计），
     * 行为同「统计/回溯」圆形按钮 —— 只切 inner 模式（左右切换），不切底栏、不开全屏通知中心。
     * 若用户当前不在工作台 tab，模式会由 CrossTabBus.pendingTradeMode 兜底，回到工作台即生效。
     */
    private fun handleTradeModeIntent(intent: android.content.Intent?) {
        if (intent == null) return
        val mode = intent.getIntExtra(EXTRA_TRADE_MODE, -1)
        if (mode !in 0..6) return
        com.chin.stockanalysis.ui.CrossTabBus.pendingTradeMode = mode
        // 不切底栏：像「统计」按钮一样只切工作台 inner 圆形按钮（setViewMode）
        lifecycleScope.launch {
            com.chin.stockanalysis.ui.CrossTabBus.postCommand(
                com.chin.stockanalysis.ui.CrossTabCommand("SWITCH_TRADE_MODE", extraParams = mapOf("mode" to mode.toString()))
            )
        }
    }

    /**
     * 处理其他应用分享的图片/PDF/文字 → 路由到 AI 对话框
     * AI 分析后询问是否保存到机构推荐
     */
    private fun handleShareIntent(intent: android.content.Intent?) {
        if (intent == null) return
        val action = intent.action ?: return
        if (action != android.content.Intent.ACTION_SEND) return

        @Suppress("DEPRECATION")
        val sharedUri = intent.getParcelableExtra<android.net.Uri>(android.content.Intent.EXTRA_STREAM)
        val sharedText = intent.getStringExtra(android.content.Intent.EXTRA_TEXT)

        // 2026-12-17：对话改为弹窗。分享内容走弹窗的 initial prompt
        // （图片/文件 URI 无法直接塞进 prompt，退化为文本提示 + 让 AI 引导）
        val sharedHint = buildString {
            append("请分析我分享的内容")
            if (!sharedText.isNullOrBlank()) append("：\n").append(sharedText)
            if (sharedUri != null) append("\n（分享文件：").append(sharedUri.lastPathSegment).append("）")
        }
        AiChatLauncher.open(this, sharedHint.trim())
    }

    private fun initGlobalServices() {
        FeatureFlagManager.init(applicationContext)
        ApiConfigManager.getInstance(applicationContext)
        // 统一数据源配置
        com.chin.stockanalysis.config.DataConfig.load(applicationContext)
        // 事件拦截闸（2026-10-31：定增/减持/问询/立案 → 下单前直接拦截）
        com.chin.stockanalysis.strategy.trade.trading.PlacementGate.init(applicationContext)
        // 数据备份初始化
        initBackupSystem()
        // 统一后台调度器
        com.chin.stockanalysis.stock.database.AppBackgroundRunner.start(applicationContext, com.chin.stockanalysis.daemon.AutoPickDaemon.scope(applicationContext))
        // OS 级兜底：每交易日 11:35/15:05 自动补齐实仓日K（WorkManager，App 后台/被杀也会到点执行）
        com.chin.stockanalysis.sync.RealPositionDailySyncScheduler.schedule(applicationContext)
        // logcat 自动落盘（供「上传今日数据」同步日志到 COS）
        com.chin.stockanalysis.util.FileLogger.start(applicationContext)
        migrateLegacyConversations()
        // 后台拉取热点板块新闻
        lifecycleScope.launch(Dispatchers.IO) {
            HotSectorNewsUpdater(applicationContext).updateIfNeeded()
        }
        // 构建股票名称 Trie 词典（供意图解析使用）
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                if (!com.chin.stockanalysis.stock.data.StockNameTrie.isBuilt) {
                    com.chin.stockanalysis.stock.data.StockNameTrie.build(applicationContext)
                    android.util.Log.i("MainActivity", "StockNameTrie 构建完成")
                }
            } catch (e: Exception) {
                android.util.Log.w("MainActivity", "StockNameTrie 构建失败: ${e.message}")
            }
        }
        // 后台预热 sector_stocks：自动拉取热门板块成分股写入本地数据库
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                prefetchSectorStocks()
            } catch (e: Exception) {
                android.util.Log.w("MainActivity", "sector_stocks 预热失败: ${e.message}")
            }
        }
        // 后台检查 App 更新（延迟执行，避免与启动流程竞争）
        lifecycleScope.launch(Dispatchers.IO) {
            delay(8000)
            AppUpdateManager.checkForUpdate(applicationContext) { info ->
                if (info != null) {
                    runOnUiThread { AppUpdateManager.showUpdateDialog(this@MainActivity, info) }
                }
            }
        }
        // 首次启动（按安装）发一条欢迎通知，避免「通知中心」为空
        lifecycleScope.launch(Dispatchers.IO) {
            val firstRun = getSharedPreferences("app_first_run", MODE_PRIVATE)
            if (!firstRun.getBoolean("notif_seeded", false)) {
                firstRun.edit().putBoolean("notif_seeded", true).apply()
                try {
                    com.chin.stockanalysis.notification.TradeNotifier.sendSystemOnly(
                        this@MainActivity,
                        "📊 StockAnalysis 已就绪",
                        "欢迎使用。交易信号 / 复盘 / 云端推送等通知都会汇总到「工作台 → 通知」。",
                        "welcome_seed",
                        com.chin.stockanalysis.notification.TradeNotifier.KIND_NOTICE
                    )
                } catch (e: Exception) {
                    android.util.Log.w("MainActivity", "首次欢迎通知失败: ${e.message}")
                }
            }
        }
    }

    private fun initBackupSystem() {
        // 仅首次启动弹备份引导框，避免每次启动都打扰用户
        val prefs = getSharedPreferences("backup_setup", MODE_PRIVATE)
        if (!prefs.getBoolean("setup_prompted", false)) {
            BackupManager.initialize(
                this,
                onNeedSetup = {
                    runOnUiThread {
                        prefs.edit().putBoolean("setup_prompted", true).apply()
                        AlertDialog.Builder(this)
                            .setTitle("💾 数据备份")
                            .setMessage("选择备份文件夹可保护你的数据（卸载重装后可恢复）。\n\n建议选择 /Documents/StockAnalysis")
                            .setPositiveButton("选择文件夹") { _, _ ->
                                BackupManager.openFolderPicker(this, REQUEST_BACKUP_FOLDER)
                            }
                            .setNegativeButton("稍后", null)
                            .show()
                    }
                },
                onRestored = {
                    runOnUiThread {
                        Toast.makeText(this, "✅ 数据已从备份恢复", Toast.LENGTH_LONG).show()
                    }
                }
            )
        }
    }

    /**
     * 后台预热 sector_stocks 表：启动时自动拉取热门板块成分股。
     * 仅拉取热门板块，不影响 App 主流程。
     * 如果 24 小时内已拉取过，则跳过。
     */
    private fun prefetchSectorStocks() {
        val sectorSource = com.chin.stockanalysis.stock.data.sources.EastMoneySectorSource()
        val db = com.chin.stockanalysis.stock.database.StockDatabase.getInstance(applicationContext)
        val prefs = applicationContext.getSharedPreferences("sector_stock_prefetch", 0)
        val lastFetch = prefs.getLong("last_prefetch_time", 0)
        // 24小时内不重复拉取
        if (System.currentTimeMillis() - lastFetch < 24 * 3600 * 1000L) {
            android.util.Log.i("MainActivity", "sector_stocks 预热跳过: 24小时内已拉取")
            return
        }

        lifecycleScope.launch(Dispatchers.IO) {
            android.util.Log.i("MainActivity", "sector_stocks 预热开始...")
            // 别名逐个遍历；板块代码与官方板块名均从东财板块清单运行时解析。
            // （2026-09 事故：旧静态 BK 表把 BK1045(房地产服务)整批写成"稀土/碳中和"，
            //   详见 EastMoneySectorSource 注释；故不再按别名硬编码落库。）
            val keywords = com.chin.stockanalysis.stock.data.sources.EastMoneySectorSource.SECTOR_KEYWORDS
            val writtenKeys = LinkedHashSet<String>()
            var successCount = 0
            for (kw in keywords) {
                try {
                    val result = sectorSource.fetchByName(kw, topN = 30, excludeKcb = false, excludeCyb = false)
                    if (result == null || result.second.isEmpty()) continue
                    val (officialName, stocks) = result
                    if (!writtenKeys.add(officialName)) continue   // 同一官方板块多别名只拉一次
                    val codes = stocks.map { it.code }
                    // 差集清理：移除该官方板块下已不在成分列表中的旧行（含历史脏数据）
                    db.sectorStockDao().pruneSectorKeyNotIn(officialName, codes)
                    db.sectorStockDao().insertAll(stocks.map {
                        com.chin.stockanalysis.stock.database.SectorStockEntity(
                            sectorKey = officialName,
                            sectorName = officialName,
                            stockCode = it.code
                        )
                    })
                    successCount++
                } catch (e: Exception) {
                    android.util.Log.w("MainActivity", "预热板块[$kw]失败: ${e.message}")
                }
                runCatching { Thread.sleep(350L) }   // 节流：避免一次性猛拉 45 个板块触发东财限流
            }
            // 一次性清理历史"别名键"脏数据（旧版把板块别名当 key 落库，
            // BK 代码漂移时污染了 稀土/钢铁/AI 等键；官方名入库后别名键已无意义）
            if (successCount > 0 && !prefs.getBoolean("alias_keys_v2_cleaned", false)) {
                val legacyKeys = (keywords - writtenKeys).toList()
                if (legacyKeys.isNotEmpty()) {
                    db.sectorStockDao().deleteSectorKeys(legacyKeys)
                    android.util.Log.i("MainActivity", "已清除 ${legacyKeys.size} 个历史别名板块键")
                }
                prefs.edit().putBoolean("alias_keys_v2_cleaned", true).apply()
            }
            prefs.edit().putLong("last_prefetch_time", System.currentTimeMillis()).apply()
            android.util.Log.i("MainActivity", "sector_stocks 预热完成: $successCount/${writtenKeys.size} 个官方板块")
        }
    }

    /** 处理备份文件夹选择结果 */
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode == REQUEST_BACKUP_FOLDER && resultCode == RESULT_OK && data?.data != null) {
            BackupManager.onFolderSelected(this, data.data!!)
            // 立即做一次备份
            lifecycleScope.launch(Dispatchers.IO) {
                BackupManager.backupNow(this@MainActivity)
                withContext(Dispatchers.Main) {
                    Toast.makeText(this@MainActivity, "✅ 备份文件夹已设置", Toast.LENGTH_SHORT).show()
                }
            }
        }
    }

    /** App 回到前台：清扫 Provider + 收起后台悬浮提醒（maosheng 浮窗同款前后台语义）。 */
    override fun onStart() {
        super.onStart()
        // 回到前台：收起系统悬浮小浮窗（避免遮挡）
        SsaAlertOverlayService.stop(this)
        // App 回到前台时清扫过期 AI Provider 占用（应对系统冻结导致的释放遗漏）
        com.chin.stockanalysis.ai.AiProviderPool.sweepExpired()
        com.chin.stockanalysis.service.PickAlertOverlayService.stop(this)
    }

    override fun onResume() {
        super.onResume()
        // 进程解冻后强制清理 Provider 锁（Samsung Nandswap）
        com.chin.stockanalysis.ai.AiProviderPool.emergencyReset("onResume")
        // 用户从"安装未知应用"设置页返回后，继续未完成的 APK 安装
        AppUpdateManager.retryPendingInstall(this)
    }

    override fun onStop() {
        super.onStop()
        lifecycleScope.launch(Dispatchers.IO) {
            BackupManager.backupNow(this@MainActivity)
        }
        // 退出到后台：若用户已开启预警浮窗，则拉起前台服务显示系统浮窗
        if (!isFinishing && !isChangingConfigurations && SsaAlertStore.isOverlayEnabled(this)) {
            SsaAlertOverlayService.start(this)
        }
        // 2026-11-07：退到后台才挂浮窗（授权 + 开关自检在 start() 内，未开启不会启动）。
        com.chin.stockanalysis.service.PickAlertOverlayService.start(this)
    }

    private fun migrateLegacyConversations() {
        lifecycleScope.launch {
            val count = withContext(Dispatchers.IO) {
                ConversationRepository(applicationContext).migrateLegacyConversations()
            }
            if (count > 0) {
                withContext(Dispatchers.Main) {
                    Toast.makeText(
                        this@MainActivity,
                        "✅ 已从旧版本导入 $count 条历史对话",
                        Toast.LENGTH_LONG
                    ).show()
                }
            }
        }
    }

    private fun setupSystemBars() {
        ViewCompat.setOnApplyWindowInsetsListener(binding.root) { view, insets ->
            val systemBars = insets.getInsets(WindowInsetsCompat.Type.systemBars())
            view.setPadding(systemBars.left, systemBars.top, systemBars.right, 0)
            insets
        }
    }

    private fun setupViewPager() {
        viewPager = binding.viewPager
        viewPager.adapter = MainTabAdapter(this, tabFragments)
        viewPager.isUserInputEnabled = true   // 允许左右滑动切换 Tab
        viewPager.offscreenPageLimit = tabFragments.size - 1
        viewPager.setCurrentItem(0, false)   // 默认「工作台」tab
    }

    private fun setupBottomNavigation() {
        bottomNav = binding.bottomNav
        // 服务端/布局已用 app:menu 注入菜单；Material 底栏**硬上限 5 项**，
        // 故菜单里不放「智能体」（它已移到对话页 🤖 按钮 → AgentHostDialog）
        bottomNav.selectedItemId = R.id.nav_strategy

        bottomNav.setOnItemSelectedListener { item ->
            val pageIndex = when (item.itemId) {
                R.id.nav_strategy  -> 0
                R.id.nav_stock     -> 1
                R.id.nav_holdings  -> 2
                R.id.nav_remote    -> 3
                R.id.nav_mine      -> 4
                else -> -1
            }
            if (pageIndex >= 0) {
                viewPager.setCurrentItem(pageIndex, false)
                true
            } else false
        }

        viewPager.registerOnPageChangeCallback(object : ViewPager2.OnPageChangeCallback() {
            override fun onPageSelected(position: Int) {
                val itemId = when (position) {
                    0 -> R.id.nav_strategy
                    1 -> R.id.nav_stock
                    2 -> R.id.nav_holdings
                    3 -> R.id.nav_remote
                    4 -> R.id.nav_mine
                    else -> R.id.nav_strategy
                }
                if (bottomNav.selectedItemId != itemId) {
                    bottomNav.selectedItemId = itemId
                }
            }
        })
    }

    fun switchToStrategyTab() {
        viewPager.setCurrentItem(0, false)     // 工作台
        bottomNav.selectedItemId = R.id.nav_strategy
    }

    fun switchToStockTab() {
        viewPager.setCurrentItem(1, false)     // 股池
        bottomNav.selectedItemId = R.id.nav_stock
    }

    /** 导航到精选股票 → 机构推荐 Tab */
    fun navigateToInstitutional() {
        switchToStockTab()
        viewPager.postDelayed({
            val stockTab = supportFragmentManager.fragments
                .firstOrNull { it is StockTabFragment } as? StockTabFragment
            stockTab?.switchToInstitutional()
        }, 300)
    }

    /** 导航到「工作台 → 技术扫描」页并聚焦某只股票的形态图谱（个股详情页等联动入口） */
    fun navigateToTrendPattern(stockCode: String, stockName: String) {
        // 2026-12-17：技术扫描已移到股池页 → 切到股池并聚焦（原调 StrategyFragment）
        viewPager.setCurrentItem(1, false)
        bottomNav.selectedItemId = R.id.nav_stock
        viewPager.postDelayed({
            val stock = supportFragmentManager.fragments
                .firstOrNull { it is StockTabFragment } as? StockTabFragment
            stock?.openTrendPattern(stockCode, stockName)
        }, 350)
    }

    private class MainTabAdapter(
        activity: AppCompatActivity,
        private val fragments: List<Fragment>
    ) : FragmentStateAdapter(activity) {
        override fun getItemCount() = fragments.size
        override fun createFragment(position: Int) = fragments[position]
    }
}