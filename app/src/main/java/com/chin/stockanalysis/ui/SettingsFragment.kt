package com.chin.stockanalysis.ui

import android.content.Context
import android.util.Log
import android.graphics.Color
import android.os.Bundle
import android.text.Editable
import android.text.InputType
import android.text.TextWatcher
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.ArrayAdapter
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.Spinner
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AlertDialog
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.ApiConfigManager
import com.chin.stockanalysis.ApiProviderConfig
import com.chin.stockanalysis.cloud.CloudSyncManager

import com.chin.stockanalysis.config.FeatureFlagManager

import com.chin.stockanalysis.config.LanguageManager
import com.chin.stockanalysis.databinding.FragmentSettingsBinding
import com.chin.stockanalysis.notification.TradeNotifier
import com.chin.stockanalysis.R
import com.chin.stockanalysis.stock.StockService
import com.chin.stockanalysis.stock.data.StockDataSourceFactory
import com.chin.stockanalysis.strategy.HoldingPeriod
import com.chin.stockanalysis.update.AppUpdateManager
import android.content.Intent
import android.net.Uri
import android.provider.Settings
import android.widget.Button
import android.widget.ScrollView
import android.widget.Switch
import com.chin.stockanalysis.daemon.AutoPickDaemon
import com.chin.stockanalysis.daemon.AutoPickRhythm
import com.chin.stockanalysis.stock.database.AutoPickScheduler
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.coroutines.launch

class SettingsFragment : Fragment() {
    private var _binding: FragmentSettingsBinding? = null
    private val binding get() = _binding!!
    private lateinit var apiConfigManager: ApiConfigManager
    private val stockService: StockService by lazy {
        val multiSourceRepo = StockDataSourceFactory.createDefaultRepository(requireContext())
        StockService(repository = multiSourceRepo)
    }

    override fun onCreateView(
        inflater: LayoutInflater,
        container: ViewGroup?,
        savedInstanceState: Bundle?
    ): View {
        _binding = FragmentSettingsBinding.inflate(inflater, container, false)
        return binding.root
    }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        super.onViewCreated(view, savedInstanceState)
        apiConfigManager = ApiConfigManager.getInstance(requireContext())
        setupUI()
    }

    private fun setupUI() {
        refreshProviderInfo()
        refreshLanguageInfo()
        setupNightMode()
        binding.apply {
            btnChangeApiKey.setOnClickListener { showApiConfigDialog() }
            btnClearCache.setOnClickListener { clearAppCache() }
            btnLanguage.setOnClickListener { showLanguageDialog() }
            tvAbout.text = buildAboutText()
        }
        setupWechatNotification()
        setupAppUpdate()
        setupCloudSync()
        setupNotificationCenterEntry()
        setupAgent2Explain()
        setupDaemonControls()
    }

    /** 夜间模式设置：跟随系统 / 浅色 / 深色 */
    private fun setupNightMode() {
        val mode = com.chin.stockanalysis.config.NightModeManager.getMode(requireContext())
        val rbId = when (mode) {
            com.chin.stockanalysis.config.NightModeManager.MODE_LIGHT -> R.id.rbNightLight
            com.chin.stockanalysis.config.NightModeManager.MODE_DARK -> R.id.rbNightDark
            else -> R.id.rbNightFollow
        }
        binding.rgNightMode.check(rbId)
        binding.rgNightMode.setOnCheckedChangeListener { _, checkedId ->
            val newMode = when (checkedId) {
                R.id.rbNightLight -> com.chin.stockanalysis.config.NightModeManager.MODE_LIGHT
                R.id.rbNightDark -> com.chin.stockanalysis.config.NightModeManager.MODE_DARK
                else -> com.chin.stockanalysis.config.NightModeManager.MODE_FOLLOW_SYSTEM
            }
            com.chin.stockanalysis.config.NightModeManager.setMode(requireContext(), newMode)
            // 重建 Activity 以应用主题
            activity?.recreate()
        }
    }

    /**
     * 通知中心入口（2026-09-25 用户需求）：
     * 此前系统通知点击只回主界面、看不到详情也没有历史；现在所有发出的通知都会落库，
     * 这里给一个常驻入口翻历史（点击通知会直达对应那条）。
     */
    private fun setupNotificationCenterEntry() {
        val ctx = requireContext()
        val btn = TextView(ctx).apply {
            text = "📬 通知中心：查看历史通知与详情"
            textSize = 14f
            setTextColor(Color.parseColor("#1B7A3D"))
            setPadding(0, 4, 0, 12)
            setOnClickListener {
                startActivity(
                    android.content.Intent(
                        ctx,
                        com.chin.stockanalysis.notification.NotificationCenterActivity::class.java
                    )
                )
            }
        }
        binding.layoutWechatContent.addView(btn, 0)
        lifecycleScope.launch {
            val unread = runCatching {
                kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
                    com.chin.stockanalysis.stock.database.StockDatabase
                        .getInstance(ctx).notifDao().unreadCount()
                }
            }.getOrDefault(0)
            if (unread > 0) btn.text = "📬 通知中心：未读 $unread 条（点击查看）"
        }
    }

    /** 绑定做T 微信通知 & 自动执行 配置（Phase 11，可折叠） */
    private fun setupWechatNotification() {
        // 2026-10-28：标题即折叠开关，不带三角（原来下一行另有一颗「▶ 做T 微信通知 & 自动执行」已删除）
        setupCollapsible(binding.tvWechatSectionHeader, binding.layoutWechatContent, withArrow = false)
        binding.apply {
            swWechatEnabled.isChecked = TradeNotifier.isWechatEnabled(requireContext())
            swWechatEnabled.setOnCheckedChangeListener { _, isChecked ->
                TradeNotifier.setWechatEnabled(requireContext(), isChecked)
            }
            etServerChanKey.setText(TradeNotifier.getServerChanKey(requireContext()))
            etServerChanKey.addTextChangedListener(object : TextWatcher {
                override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
                override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {}
                override fun afterTextChanged(s: Editable?) {
                    TradeNotifier.setServerChanKey(requireContext(), s?.toString()?.trim().orEmpty())
                }
            })

            swPushPlusEnabled.isChecked = TradeNotifier.isPushPlusEnabled(requireContext())
            swPushPlusEnabled.setOnCheckedChangeListener { _, isChecked ->
                TradeNotifier.setPushPlusEnabled(requireContext(), isChecked)
            }
            etPushPlusToken.setText(TradeNotifier.getPushPlusToken(requireContext()))
            etPushPlusToken.addTextChangedListener(object : TextWatcher {
                override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
                override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {}
                override fun afterTextChanged(s: Editable?) {
                    TradeNotifier.setPushPlusToken(requireContext(), s?.toString()?.trim().orEmpty())
                }
            })

            swAutoExecute.isChecked = TradeNotifier.isAutoExecuteEnabled(requireContext())
            swAutoExecute.setOnCheckedChangeListener { _, isChecked ->
                TradeNotifier.setAutoExecuteEnabled(requireContext(), isChecked)
            }
            val threshold = TradeNotifier.getAutoExecuteThreshold(requireContext())
            etAutoExecThreshold.setText(if (threshold >= 0) "%.2f".format(threshold) else "0.70")
            etAutoExecThreshold.addTextChangedListener(object : TextWatcher {
                override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
                override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {}
                override fun afterTextChanged(s: Editable?) {
                    val v = s?.toString()?.trim()?.toDoubleOrNull() ?: return
                    if (v in 0.0..1.0) {
                        TradeNotifier.setAutoExecuteThreshold(requireContext(), v)
                    }
                }
            })
        }
    }

    /** 应用更新：显示当前版本、自动从云端配置（COS）读取更新清单、手动检查更新 */
    private fun setupAppUpdate() {
        binding.apply {
            val ctx = requireContext()
            tvUpdateVersion.text = "当前版本: v${AppUpdateManager.currentVersionName(ctx)}" +
                " (${AppUpdateManager.currentVersionCode(ctx)})"

            btnCheckUpdate.setOnClickListener {
                Toast.makeText(ctx, "正在检查更新…", Toast.LENGTH_SHORT).show()
                AppUpdateManager.checkForUpdateDetailed(ctx) { result ->
                    requireActivity().runOnUiThread {
                        when (result) {
                            is AppUpdateManager.CheckResult.NotConfigured ->
                                Toast.makeText(ctx, "未配置更新地址（app_config.json 中 update.manifest_url 或 cloud_sync 均未配置）", Toast.LENGTH_LONG).show()
                            is AppUpdateManager.CheckResult.NoUpdate ->
                                Toast.makeText(ctx, "当前已是最新版本", Toast.LENGTH_SHORT).show()
                            is AppUpdateManager.CheckResult.Failed ->
                                Toast.makeText(ctx, "检查更新失败: ${result.message}", Toast.LENGTH_LONG).show()
                            is AppUpdateManager.CheckResult.HasUpdate ->
                                AppUpdateManager.showUpdateDialog(requireActivity(), result.info)
                        }
                    }
                }
            }
        }
    }

    /** 云端数据同步（腾讯云 COS，可折叠）：显示状态、上传今日数据、下载最新拟合参数 */
    private fun maybeAutoPullParams() {
        val ctx = requireContext()
        val prefs = ctx.getSharedPreferences("autoquant", Context.MODE_PRIVATE)
        val now = System.currentTimeMillis()
        if (now - prefs.getLong("last_param_autopull", 0L) < 12 * 3600_000L) return
        lifecycleScope.launch {
            try {
                val mgr = CloudSyncManager(ctx)
                val cfg = mgr.loadConfig()
                if (cfg.bucket.isBlank() || cfg.paramsKey.isBlank()) return@launch
                mgr.downloadParams(cfg) { /* 静默：不弹 toast */ }
                    .onSuccess {
                        prefs.edit().putLong("last_param_autopull", System.currentTimeMillis()).apply()
                        Log.i("SettingsFragment", "静默自动拉取 PC 拟合参数成功")
                    }
                    .onFailure { Log.w("SettingsFragment", "静默自动拉取参数失败: ${it.message}") }
                // 2026-10-31：顺带静默刷新「事件拦截表」（定增/减持/问询/立案），
                // 让 PlacementGate 始终用最新规则拦单；失败不影响参数拉取。
                try {
                    mgr.downloadPlacement(cfg) { }
                } catch (e: Exception) {
                    Log.w("SettingsFragment", "静默拉取事件拦截表失败: ${e.message}")
                }
            } catch (e: Exception) {
                Log.w("SettingsFragment", "静默自动拉取参数异常: ${e.message}")
            }
        }
    }

    private fun setupCloudSync() {
        // 2026-10-28 用户口径：上传/下载入口全部迁到「远程 → 📥 上传 / 📥 下载」两页，
        // 「我的」页只保留「进入设置时静默拉取一次最新拟合参数」这个无感行为。
        maybeAutoPullParams()
    }

    /**
     * Agent 2（产业链卖水人）打分标注开关（2026-10-05）：
     * 绑定 FeatureFlagManager.enableAgent2Explain，仅做订单 reason 可解释性标注，
     * 不修改 compositeScore 排序。默认关，开启会消耗 LLM 配额。
     */
    private fun setupAgent2Explain() {
        // 2026-10-28 用户口径：去掉三角，点标题即展开/折叠（与「微信通知和自动执行」一致）
        setupCollapsible(binding.tvAgent2SectionHeader, binding.layoutAgent2Content, withArrow = false)
        binding.swAgent2Explain.isChecked = FeatureFlagManager.enableAgent2Explain
        binding.swAgent2Explain.setOnCheckedChangeListener { _, isChecked ->
            FeatureFlagManager.enableAgent2Explain = isChecked
            val msg = if (isChecked) {
                "已启用：订单 reason 将带「｜产业链分=X」（不修改排序，仅标注）"
            } else {
                "已关闭 Agent 2 产业链分标注"
            }
            Toast.makeText(requireContext(), msg, Toast.LENGTH_SHORT).show()
        }
    }

    /** 通用折叠效果：点击 header 展开/收起 content（▶/▼ 图标切换） */
    /**
     * 折叠区：点标题切换内容显隐。
     * 2026-10-28 用户口径：withArrow=false 时标题不加 ▶/▼ 三角（"我的"页直接点标题展开即可）。
     */
    private fun setupCollapsible(header: TextView, content: View, withArrow: Boolean = true) {
        header.setOnClickListener {
            val isExpanded = content.visibility == View.VISIBLE
            content.visibility = if (isExpanded) View.GONE else View.VISIBLE
            if (withArrow) {
                val arrow = if (isExpanded) "▶" else "▼"
                val text = header.text.toString()
                header.text = (if (text.startsWith("▶") || text.startsWith("▼")) text.drop(1) else text).let { arrow + it }
            }
        }
    }

    private fun refreshLanguageInfo() {
        val currentLang = LanguageManager.getCurrentLanguageName(requireContext())
        binding.tvCurrentLanguage.text = "当前语言: $currentLang"
    }

    private fun showLanguageDialog() {
        val context = requireContext()
        val languages = LanguageManager.SUPPORTED_LANGUAGES
        val currentLang = LanguageManager.getSavedLanguage(context)

        // 构建选项列表：第一项是"跟随系统"
        val displayNames = mutableListOf("跟随系统")
        displayNames.addAll(languages.map { it.second })

        val currentIndex = if (currentLang == null) 0
        else languages.indexOfFirst { it.first == currentLang } + 1

        AlertDialog.Builder(context)
            .setTitle("选择语言")
            .setSingleChoiceItems(
                displayNames.toTypedArray(),
                currentIndex
            ) { dialog, which ->
                val selectedCode = if (which == 0) null
                else languages[which - 1].first

                LanguageManager.setLanguage(context, selectedCode)
                refreshLanguageInfo()
                dialog.dismiss()

                // 重建 Activity 以应用新语言
                Toast.makeText(context, "语言已切换", Toast.LENGTH_SHORT).show()
                activity?.recreate()
            }
            .setNegativeButton("取消", null)
            .show()
    }

    private fun refreshProviderInfo() {
        val currentConfig = apiConfigManager.getCurrentProviderConfig()
        binding.apply {
            tvCurrentProvider.text = "当前 AI 提供商: ${currentConfig?.name ?: "未配置"}"
            val keyStatus = if (currentConfig?.apiKey.isNullOrBlank()) {
                "使用服务器端默认 Key"
            } else {
                "使用用户自定义 Key"
            }
            tvModel.text = "模型: ${currentConfig?.model ?: "N/A"}\nAPI Key: $keyStatus"
        }
    }

    private fun showApiConfigDialog() {
        val context = requireContext()
        val providers = apiConfigManager.builtInProviders
        val selectedProviderId = apiConfigManager.getSelectedProviderId()
        val providerIndex = providers.indexOfFirst { it.id == selectedProviderId }.coerceAtLeast(0)

        val root = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(48, 24, 48, 8)
        }

        val providerSpinner = Spinner(context)
        val providerAdapter = ArrayAdapter(
            context,
            android.R.layout.simple_spinner_dropdown_item,
            providers.map { providerLabel(it) }
        )
        providerSpinner.adapter = providerAdapter
        providerSpinner.setSelection(providerIndex)

        val modelSpinner = Spinner(context)
        val modelAdapter = ArrayAdapter<String>(
            context,
            android.R.layout.simple_spinner_dropdown_item,
            mutableListOf()
        )
        modelSpinner.adapter = modelAdapter

        val apiKeyInput = EditText(context).apply {
            hint = "可选：填写你自己的 API Key，留空则使用服务器默认 Key"
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD
            setText(apiConfigManager.getUserApiKey(providers[providerIndex].id).orEmpty())
            setSelection(text?.length ?: 0)
        }

        val descriptionView = TextView(context).apply {
            textSize = 12f
            setPadding(0, 12, 0, 8)
        }

        // ── 刷新对话框状态 ──
        fun refreshDialogForProvider(index: Int) {
            val provider = providers[index]
            val models = apiConfigManager.getProviderModels(provider.id)
            val selectedModel = apiConfigManager.getSelectedModel(provider.id)
            modelAdapter.clear()
            modelAdapter.addAll(models)
            modelAdapter.notifyDataSetChanged()
            modelSpinner.setSelection(models.indexOf(selectedModel).coerceAtLeast(0))
            apiKeyInput.setText(apiConfigManager.getUserApiKey(provider.id).orEmpty())
            apiKeyInput.setSelection(apiKeyInput.text?.length ?: 0)
            descriptionView.text = "${provider.description}\n\n不填写 API Key：使用服务器端默认 Key。\n填写 API Key：本机保存，并在请求时发送给服务器代理使用。"
        }

        // ── 添加自定义模型弹窗 ──
        fun showAddCustomModelDialog(providerIndex: Int) {
            val provider = providers[providerIndex]
            val input = EditText(context).apply {
                hint = "输入模型名称，如 doubao-seed-2-0-mini-260428"
                inputType = InputType.TYPE_CLASS_TEXT
                val currentModels = apiConfigManager.getUserCustomModels(provider.id)
                if (currentModels.isNotEmpty()) {
                    setText(currentModels.first())
                }
            }

            val customListLayout = LinearLayout(context).apply {
                orientation = LinearLayout.VERTICAL
                setPadding(32, 16, 32, 8)
            }

            val customModels = apiConfigManager.getUserCustomModels(provider.id)
            if (customModels.isNotEmpty()) {
                val title = TextView(context).apply {
                    text = "已添加的自定义模型："
                    textSize = 12f
                    setPadding(0, 0, 0, 4)
                }
                customListLayout.addView(title)
                for (cm in customModels) {
                    val row = LinearLayout(context).apply {
                        orientation = LinearLayout.HORIZONTAL
                    }
                    val modelText = TextView(context).apply {
                        text = "  • $cm"
                        textSize = 12f
                        layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
                    }
                    val deleteBtn = android.widget.Button(context).apply {
                        text = "✕"
                        textSize = 10f
                        layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, 44)
                        setPadding(8, 0, 8, 0)
                        setOnClickListener {
                            apiConfigManager.removeUserCustomModel(provider.id, cm)
                            refreshDialogForProvider(providerIndex)
                        }
                    }
                    row.addView(modelText)
                    row.addView(deleteBtn)
                    customListLayout.addView(row)
                }
                val spacer = View(context).apply {
                    layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 8)
                }
                customListLayout.addView(spacer)
            }

            customListLayout.addView(input)

            AlertDialog.Builder(context)
                .setTitle("添加自定义模型（${provider.name}）")
                .setView(customListLayout)
                .setNegativeButton("取消", null)
                .setPositiveButton("添加") { _, _ ->
                    val modelName = input.text?.toString()?.trim().orEmpty()
                    if (modelName.isNotBlank()) {
                        apiConfigManager.addUserCustomModel(provider.id, modelName)
                        refreshDialogForProvider(providerIndex)
                        Toast.makeText(context, "已添加模型: $modelName", Toast.LENGTH_SHORT).show()
                    }
                }
                .show()
        }

        // ── 添加自定义模型按钮 ──
        val addModelBtn = android.widget.Button(context).apply {
            text = "➕ 添加自定义模型"
            textSize = 12f
            setPadding(0, 8, 0, 8)
            setOnClickListener {
                showAddCustomModelDialog(providerSpinner.selectedItemPosition)
            }
        }

        providerSpinner.onItemSelectedListener = object : android.widget.AdapterView.OnItemSelectedListener {
            override fun onItemSelected(parent: android.widget.AdapterView<*>?, view: View?, position: Int, id: Long) {
                refreshDialogForProvider(position)
            }
            override fun onNothingSelected(parent: android.widget.AdapterView<*>?) = Unit
        }

        root.addView(label(context, "API 提供商"))
        root.addView(providerSpinner)
        root.addView(label(context, "模型"))
        root.addView(modelSpinner)
        root.addView(addModelBtn)
        root.addView(label(context, "用户 API Key（可选）"))
        root.addView(apiKeyInput)
        root.addView(descriptionView)

        refreshDialogForProvider(providerIndex)

        AlertDialog.Builder(context)
            .setTitle("API 配置")
            .setView(root)
            .setNegativeButton("取消", null)
            .setPositiveButton("保存") { _, _ ->
                val provider = providers[providerSpinner.selectedItemPosition]
                val model = modelSpinner.selectedItem?.toString().orEmpty()
                val apiKey = apiKeyInput.text?.toString().orEmpty()

                apiConfigManager.setSelectedProviderId(provider.id)
                if (model.isNotBlank()) {
                    apiConfigManager.setSelectedModel(provider.id, model)
                }
                apiConfigManager.saveUserApiKey(provider.id, apiKey)

                refreshProviderInfo()
                Toast.makeText(context, "API 配置已保存", Toast.LENGTH_SHORT).show()
            }
            .show()
    }

    private fun label(context: Context, text: String): TextView {
        return TextView(context).apply {
            this.text = text
            textSize = 13f
            setPadding(0, 12, 0, 4)
        }
    }

    private fun providerLabel(config: ApiProviderConfig): String {
        val tag = if (config.isFree) "🆓" else "💳"
        return "$tag ${config.name}"
    }

    private fun clearAppCache() {
        stockService.clearCache()
        binding.tvCacheInfo.text = "缓存已清除"
        Toast.makeText(requireContext(), "股票行情缓存已清除", Toast.LENGTH_SHORT).show()
    }

    private fun buildAboutText(): String = """
        StockAnalysis v2.0
        
        功能特性：
        • AI 智能聊天辅助（多 Provider / 多模型）
        • 实时股票行情查询（新浪 + 腾讯 + 东方财富自动降级）
        • 意图识别 + 股票数据自动注入 AI Prompt
        • K 线分析 + MA/MACD 技术指标
        • 3 秒智能缓存
        
        技术栈：
        • Kotlin + Android ViewBinding + Fragment
        • BottomNavigationView + ViewPager2
        • OkHttp + org.json/Gson
        • MPAndroidChart
        • DAG 拓扑引擎（Pipeline 并行调度）
        
        © 2026 StockAnalysis Team
    """.trimIndent()

    override fun onDestroyView() {
        super.onDestroyView()
        _binding = null
    }

    /** P1：后台守护开关 / 运行状态（程序化挂载，避免改动 XML 布局）。 */
    private fun setupDaemonControls() {
        val ctx = requireContext()
        val scroll = binding.root as? ScrollView ?: return
        val box = scroll.getChildAt(0) as? LinearLayout ?: return
        if (box.findViewWithTag<View>("daemon_panel") != null) return

        val panel = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            tag = "daemon_panel"
            setPadding(0, 0, 0, 12)
        }
        panel.addView(TextView(ctx).apply {
            text = "⚙ 后台盘段守护（PC 守护等价物）"
            textSize = 13f
            setTextColor(Color.rgb(0x1B, 0x5E, 0x20))
        })
        val status = TextView(ctx).apply { textSize = 11f; setTextColor(Color.GRAY) }
        fun refresh() { status.text = AutoPickRhythm.status(ctx) }
        refresh()

        fun sw(label: String, checked: Boolean, onChange: (Boolean) -> Unit): Switch =
            Switch(ctx).apply {
                text = label
                textSize = 12f
                isChecked = checked
                setPadding(0, 4, 0, 4)
                setOnCheckedChangeListener { _, v -> onChange(v); refresh() }
            }
        panel.addView(sw("后台自动选股（前台服务 + 开机自启）", AutoPickDaemon.isEnabled(ctx)) { v ->
            AutoPickDaemon.setEnabled(ctx, v)
        })
        panel.addView(sw("PC 主算优先（断网才本地兜底）", AutoPickDaemon.isFollowPcEnabled(ctx)) { v ->
            AutoPickDaemon.setFollowPcEnabled(ctx, v)
        })
        panel.addView(sw("自动做T / 自动买新（虚拟盘）", AutoPickDaemon.isAutoTradeEnabled(ctx)) { v ->
            AutoPickDaemon.setAutoTradeEnabled(ctx, v)
        })
        // 2026-11-10 §58.5：PC 主算结果默认优先消费；push_latest 缺失 / 非当日走本地 DAG 兜底时，
        // APK 用 daily_snapshot 本机数据独立算同口径首板三闸（Kotlin 镜像 PC _first_limit_gate.py，
        // AGENTS.md §3.2：PC 主算优先、APK 同算法独立实现）。
        panel.addView(sw("本地兜底启用首板三闸（§58.5）",
            AutoPickDaemon.isFirstLimitGateEnabled(ctx)) { v ->
            AutoPickDaemon.setFirstLimitGateEnabled(ctx, v)
        })
        // 2026-12-09：缩量低市值（§60）此前只有开关函数、设置页没有入口（默认 true 用户关不掉）。
        // 它会把命中票直接写进候选池（独立候选腿，source=auto_local_shrink_smallcap），
        // 只在本地 DAG 兜底路径跑，故归到「本地兜底」分组。
        panel.addView(sw("本地兜底启用缩量低市值（§60）",
            AutoPickDaemon.isShrinkSmallCapEnabled(ctx)) { v ->
            AutoPickDaemon.setShrinkSmallCapEnabled(ctx, v)
        })
        // 2026-11-07：参考 origin/maosheng 的悬浮预警设计，退到后台显示 PC 精选/做T。
        panel.addView(sw("后台悬浮提醒（PC 精选 / 做T）",
            com.chin.stockanalysis.service.PickAlertStore.isEnabled(ctx)) { v ->
            com.chin.stockanalysis.service.PickAlertStore.setEnabled(ctx, v)
            if (!v) com.chin.stockanalysis.service.PickAlertOverlayService.stop(ctx)
        })

        fun btn(label: String, onClick: () -> Unit): Button = Button(ctx).apply {
            text = label
            textSize = 11f
            isAllCaps = false
            minHeight = 0
            minimumHeight = 0
            setPadding((12 * resources.displayMetrics.density).toInt(),
                (5 * resources.displayMetrics.density).toInt(),
                (12 * resources.displayMetrics.density).toInt(),
                (5 * resources.displayMetrics.density).toInt())
            // 2026-12-17：去 Material 默认阴影 + 圆角描边扁平化（轮间隔/电池/悬浮框授权/立即跑一轮）
            stateListAnimator = null
            elevation = 0f
            background = android.graphics.drawable.GradientDrawable().apply {
                shape = android.graphics.drawable.GradientDrawable.RECTANGLE
                cornerRadius = 14f * resources.displayMetrics.density
                setColor(android.graphics.Color.parseColor("#F5F7FA"))
                setStroke(1, android.graphics.Color.parseColor("#D7DEE8"))
            }
            setTextColor(android.graphics.Color.parseColor("#37474F"))
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { setMargins(0, 0, (6 * resources.displayMetrics.density).toInt(), 0) }
            setOnClickListener { onClick() }
        }
        val row = LinearLayout(ctx).apply { orientation = LinearLayout.HORIZONTAL }
        val intervalBtn = btn("轮间隔 " + (AutoPickDaemon.intervalMs(ctx) / 60000L) + " 分钟") {}
        intervalBtn.setOnClickListener {
            val cur = (AutoPickDaemon.intervalMs(ctx) / 60000L).toInt()
            val next = when (cur) { 5 -> 10; 10 -> 15; 15 -> 30; else -> 5 }
            AutoPickDaemon.setIntervalMinutes(ctx, next)
            intervalBtn.text = "轮间隔 " + next + " 分钟"
            refresh()
        }
        row.addView(intervalBtn)
        row.addView(btn("忽略电池优化") {
            runCatching {
                val i = Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS)
                i.data = Uri.parse("package:" + ctx.packageName)
                startActivity(i)
            }
        })
        row.addView(btn("悬浮窗授权") {
            runCatching {
                val i = Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                    Uri.parse("package:" + ctx.packageName))
                startActivity(i)
            }
        })
        row.addView(btn("立即跑一轮") {
            lifecycleScope.launch(Dispatchers.IO) {
                val n = AutoPickScheduler.triggerRound(ctx)
                withContext(Dispatchers.Main) {
                    Toast.makeText(ctx, "本轮候选 " + n + " 只", Toast.LENGTH_SHORT).show()
                    refresh()
                }
            }
        })
        panel.addView(row)
        panel.addView(status)
        box.addView(panel, 1)
    }
}