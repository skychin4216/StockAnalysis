package com.chin.stockanalysis.strategy.trade

import android.graphics.Color
import android.os.Bundle
import android.util.Log
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.cloud.CloudSyncManager
import com.chin.stockanalysis.strategy.data.DividendScanner
import com.chin.stockanalysis.strategy.trade.ui.QuantUiKit
import kotlinx.coroutines.launch
import org.json.JSONObject

/**
 * 工作台「💰 股息」页（mode 10）—— 2026-10-27 改为 **APK 端自算**。
 *
 * ## 两个按钮（用户 2026-10-27 口径）
 * - **⟳ 刷新**：本机用 `DividendScanner`（= PC `_dividend_watch.py` 的 Kotlin 镜像）现算一遍
 *   → 落盘 `filesDir/dividend_local.json` → 渲表格。数据源：东财分红接口 + 腾讯实时价 +
 *   设备端 `daily_snapshot` 日线（位置/52 周高）。
 * - **☁ 云同步**：把本机算出的结果上传 COS（`cloud_sync.dividend_apk_key`，
 *   默认 `stockanalysis/quant/dividend_apk.json`）→ PC 侧 `_dividend_watch.pull_apk()` 读取。
 *
 * 口径与 exe「💰 高股息」完全一致（打分 35/40/15/10，S≥70 A≥55 B≥42，
 * 股息率<2% 剔除、<3.5% 不给 S/A、ST 剔除、pos60≤0.45 才算埋伏区）。
 */
class DividendWatchFragment : Fragment() {

    private var p = QuantUiKit.DARK
    private lateinit var rootScroll: ScrollView
    private lateinit var inner: LinearLayout
    private lateinit var tableHost: LinearLayout
    private lateinit var pcHost: LinearLayout          // ☁ PC 端下发的方案区（2026-10-29）
    private lateinit var statusTv: TextView
    private var scanning = false
    private var doc: JSONObject? = null

    private val cols = listOf(
        "级", "名称", "代码", "板块", "现价", "股息率", "pos60", "距高", "得分", "状态",
        "建议买入", "做T提示"
    )
    private val widths = intArrayOf(26, 62, 66, 50, 50, 50, 44, 44, 40, 64, 54, 168)

    /** 2026-10-29：从「远程 → 下载」回来时重读 PC 方案，避免还得杀进程重进。 */
    override fun onResume() {
        super.onResume()
        if (::pcHost.isInitialized) renderPcPlan()
    }

    /** 工作台内切页用 hide/show 时不会走 onResume，这里补一次（重新显示即刷新）。 */
    override fun onHiddenChanged(hidden: Boolean) {
        super.onHiddenChanged(hidden)
        if (!hidden && ::pcHost.isInitialized) renderPcPlan()
    }

    override fun onCreateView(
        inflater: android.view.LayoutInflater,
        container: ViewGroup?,
        savedInstanceState: Bundle?
    ): View {
        val ctx = requireContext()
        p = QuantUiKit.DARK
        rootScroll = ScrollView(ctx).apply {
            layoutParams = ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT
            )
            setBackgroundColor(Color.parseColor(p.bg))
            isFillViewport = true
        }
        inner = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(10), dp(10), dp(10), dp(24))
        }
        rootScroll.addView(inner)

        val titleRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        titleRow.addView(TextView(ctx).apply {
            text = "💰 股息 · 周期股低位埋伏"
            textSize = 15f
            setTextColor(Color.parseColor(p.title))
            setTypeface(typeface, android.graphics.Typeface.BOLD)
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        })
        titleRow.addView(Button(ctx).apply {
            text = "⟳ 刷新"
            textSize = 12f
            // 2026-10-28 用户口径：高度/宽度刚好覆盖文字（对齐 ETF 页控件的紧凑观感）
            minHeight = 0; minimumHeight = 0; minWidth = 0; minimumWidth = 0
            setPadding(dp(10), dp(4), dp(10), dp(4))
            setOnClickListener { scanLocal() }
        })
        // 2026-10-28 用户口径：上传入口统一收到「远程 → 📥 同步 → 高股息自算结果」，
        // 本页不再放云同步钮（uploadToCloud() 保留供复用）。
        // 2026-10-28：选中之后怎么操盘 —— 分红日程/红利税/除权跳空/填权概率/做T摊薄
        titleRow.addView(Button(ctx).apply {
            text = "🧧 分红操盘"
            textSize = 12f
            minHeight = 0; minimumHeight = 0; minWidth = 0; minimumWidth = 0
            setPadding(dp(10), dp(4), dp(10), dp(4))
            setOnClickListener { showHoldPlan() }
        })
        inner.addView(titleRow)

        statusTv = TextView(ctx).apply {
            textSize = 10.5f
            setTextColor(Color.parseColor(p.subText))
            setPadding(0, dp(2), 0, dp(6))
        }
        inner.addView(statusTv)

        inner.addView(QuantUiKit.note(
            ctx, p,
            "本页算法在手机本地跑（DividendScanner = PC `_dividend_watch.py` 的镜像）：" +
                "东财分红 + 腾讯实时价 + 本机日线算 pos60/距52周高。口径：入场 pos60≤0.45 且 距高≤-25%，" +
                "出场 pos60≥0.85；埋伏段做T是负贡献 → 底仓不动吃趋势。",
            textSize = 10.5f, colorHex = p.tip
        ))

        // ── ☁ PC 端方案（2026-10-29 用户口径：远程下载完成后，本页直接列出 PC 选了哪些、怎么操作）──
        pcHost = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        inner.addView(pcHost)
        renderPcPlan()

        tableHost = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        inner.addView(tableHost)

        loadLocal()
        return rootScroll
    }

    /**
     * ☁ PC 端高股息方案（2026-10-29 用户口径）。
     *
     * 数据源 = 远程「📥 下载 → 高股息扫描」落盘的 `dividend_watch.json`
     * （PC `_dividend_watch.py` 产物：code/name/div_yield/score/grade/suggest_amount/state…）。
     * 不做「PC / 本机」页内切换 —— 两块上下并列，直接对比 PC 选了哪些、建议买多少。
     */
    private fun renderPcPlan() {
        if (!::pcHost.isInitialized) return
        val ctx = requireContext()
        pcHost.removeAllViews()
        val f = java.io.File(ctx.filesDir, "dividend_watch.json")
        if (!f.exists() || f.length() < 4) {
            pcHost.addView(QuantUiKit.note(ctx, p,
                "☁ PC 端高股息方案：未同步\n远程 → 📥 下载 → 高股息扫描；下载后这里直接列出 PC 选了哪些票、建议买多少。",
                textSize = 10.5f, colorHex = p.tip))
            return
        }
        val root = try { JSONObject(f.readText()) } catch (e: Exception) { null }
        val rows = root?.optJSONArray("rows")
        if (root == null || rows == null || rows.length() == 0) {
            pcHost.addView(QuantUiKit.note(ctx, p, "☁ PC 端高股息方案：本次为空（可能非交易时段生成）",
                textSize = 10.5f, colorHex = p.tip))
            return
        }
        pcHost.addView(TextView(ctx).apply {
            text = "☁ PC 端高股息方案 · ${root.optString("generated_at", "").take(16)} · 命中 ${rows.length()} 只"
            textSize = 12.5f
            setTypeface(null, android.graphics.Typeface.BOLD)
            setTextColor(Color.parseColor(p.title))
            setPadding(0, dp(4), 0, dp(4))
        })
        val cols = listOf("名称", "代码", "股息率", "得分", "级", "建议买入", "状态")
        val w = intArrayOf(56, 50, 50, 38, 24, 60, 56)
        val t = QuantUiKit.table(ctx, p, cols, w, pcHost)
        for (i in 0 until rows.length()) {
            val o = rows.optJSONObject(i) ?: continue
            val dy = o.optDouble("div_yield", 0.0)
            val amt = o.optDouble("suggest_amount", 0.0)
            t.addView(QuantUiKit.row(ctx, p, listOf(
                o.optString("name", ""),
                o.optString("code", ""),
                "%.2f%%".format(dy),
                "%.0f".format(o.optDouble("score", 0.0)),
                o.optString("grade", ""),
                if (amt > 0) "%.0f元".format(amt) else "—",
                o.optString("state", ""),
            ), w,
                aligns = intArrayOf(Gravity.START, Gravity.START, Gravity.END, Gravity.END,
                    Gravity.CENTER, Gravity.END, Gravity.START),
                colorOf = { idx, _ ->
                    when {
                        idx == 2 && dy >= 4.0 -> Color.parseColor(p.bad)
                        idx == 5 && amt > 0 -> Color.parseColor(p.ok)
                        else -> null
                    }
                }
            ))
        }
        pcHost.addView(QuantUiKit.note(ctx, p,
            "PC 操作口径：股息率≥2%% 才入池；pos60≤0.45 且距 52 周高≤-25%% 属入场区；" +
                "「建议买入」= 评分 × 资金档位；持有到 pos60≥0.85 再走（埋伏段做T是负贡献）。",
            textSize = 10f, colorHex = p.tip))
    }

    // ── 本地结果 ──
    private fun loadLocal() {
        val f = DividendScanner.localFile(requireContext())
        if (!f.exists() || f.length() < 4) {
            statusTv.text = "本机还没算过"
            tableHost.removeAllViews()
            tableHost.addView(QuantUiKit.emptyHint(
                requireContext(), p,
                "点右上「⟳ 刷新」在手机上现算一遍（约 10~30 秒，需本机有日线快照）。"
            ))
            return
        }
        val obj = try {
            JSONObject(f.readText())
        } catch (e: Exception) {
            statusTv.text = "本机结果解析失败"
            return
        }
        doc = obj
        render(obj, cached = true)
    }

    // ── ⟳ 刷新：本机现算 ──
    private fun scanLocal() {
        if (scanning) return
        scanning = true
        statusTv.text = "⟳ 正在本机扫描（分红接口 + 实时价 + 日线位置，约 10~30 秒）…"
        tableHost.removeAllViews()
        viewLifecycleOwner.lifecycleScope.launch {
            try {
                val r = DividendScanner.scan(requireContext(), capital = 100000.0)
                doc = r
                render(r, cached = false)
            } catch (e: Exception) {
                Log.w(TAG, "本机扫描失败: ${e.message}")
                statusTv.text = "扫描失败：${e.message}"
                tableHost.addView(QuantUiKit.emptyHint(requireContext(), p, "请检查网络后重试"))
            } finally {
                scanning = false
            }
        }
    }

    // ── ☁ 云同步：上传本机结果 ──
    private fun uploadToCloud() {
        val ctx = requireContext()
        val d = doc
        if (d == null) {
            statusTv.text = "先点「⟳ 刷新」算一次再同步"
            return
        }
        statusTv.text = "☁ 正在上传本机股息结果…"
        viewLifecycleOwner.lifecycleScope.launch {
            val mgr = CloudSyncManager(ctx)
            val cfg = mgr.loadConfig()
            if (!mgr.isConfigured(cfg)) {
                statusTv.text = "云端未配置（设置 → 云同步）"
                return@launch
            }
            val text = d.toString()
            val r = mgr.uploadDividendApk(cfg, text) { s ->
                requireActivity().runOnUiThread { statusTv.text = s }
            }
            statusTv.text = r.fold(
                { "☁ 已同步到云端（PC 端「💰 高股息 → 📱 取手机结果」可取）" },
                { e -> "同步失败：${e.message}" }
            )
        }
    }

    // ── 🧧 分红操盘（2026-10-28：改为 **APK 本机自算**，不再依赖 PC 上传/COS 下载）──
    //   原因：① 用户反馈 APK 下载 dividend_hold.json 经常失败；
    //         ② 用户要求「APK 实现自己的算法」+「建议买多少手/分批」+「小仓可做T，点击直接看方案」。
    //   算法在 DividendScanner.holdPlan()（PC `_dividend_hold.py` 同口径 + 手数/做T 增强）。
    private fun showHoldPlan() {
        val ctx = requireContext()
        statusTv.text = "🧧 分红操盘：本机计算中…"
        viewLifecycleOwner.lifecycleScope.launch {
            try {
                val db = com.chin.stockanalysis.stock.database.StockDatabase.getInstance(ctx)
                val pos = db.realPositionDao().getAllActive()
                if (pos.isEmpty()) {
                    tableHost.removeAllViews()
                    tableHost.addView(QuantUiKit.emptyHint(ctx, p, "无活跃持仓（先到「实仓」录入）"))
                    statusTv.text = "🧧 分红操盘：无活跃持仓"
                    return@launch
                }
                val holds = pos.map {
                    DividendScanner.HoldInput(
                        name = it.stockName,
                        bare = it.stockCode.takeLast(6),
                        qty = it.quantity,
                        cost = it.avgBuyPrice,
                        buyDate = it.buyDate,
                        price0 = it.currentPrice
                    )
                }
                val cap = try {
                    HoldingsAccountStore.getCapital(ctx, HoldingsAccountStore.ID_MAIN)
                } catch (e: Exception) {
                    0.0
                }
                val d = DividendScanner.holdPlan(ctx, holds, cap)
                renderHold(d)
            } catch (e: Exception) {
                // 2026-10-28：原先只显示 e.message（用户侧看到「conversion='/'」无从定位），
                // 这里把完整堆栈打进 logcat，并在状态行带上异常类型。
                android.util.Log.e("DividendWatch", "分红操盘计算失败", e)
                statusTv.text = "分红操盘计算失败：${e.javaClass.simpleName}: ${e.message?.take(200)}"
            }
        }
    }

    private fun renderHold(doc: JSONObject) {
        tableHost.removeAllViews()
        val arr = doc.optJSONArray("cards")
        val n = arr?.length() ?: 0
        // 2026-10-28 修：原来 20% / 10% 的裸 `%` 会被 String.format 当作格式说明符，
        // 后面跟 "/" 直接抛 java.util.UnknownFormatConversionException: Conversion = '/'
        // （用户侧表现为「分红操盘计算失败」）→ 字面百分号必须写成 %%。
        statusTv.text = "🧧 持仓分红操盘 %d 只 ｜ 生成 %s（红利税差别化：<1月20%% / 1月~1年10%% / ≥1年0）"
            .format(n, doc.optString("generated_at"))
        if (n == 0) {
            tableHost.addView(QuantUiKit.emptyHint(
                requireContext(), p, "PC 端还没生成（python smalltools/_dividend_hold.py --upload）"))
            return
        }
        for (i in 0 until n) {
            val c = arr!!.optJSONObject(i) ?: continue
            val name = c.optString("name")
            val bare = c.optString("bare")
            val qty = c.optDouble("qty", 0.0)
            val cost = c.optDouble("cost", 0.0)
            val price = c.optDouble("price", 0.0)
            val pnl = c.optDouble("pnl_pct", 0.0)
            tableHost.addView(TextView(requireContext()).apply {
                text = "🧧 %s %s ｜ %d股 成本%.3f→现价%.3f（%s） %+.1f%%".format(
                    name, bare, qty.toInt(), cost, price, c.optString("price_src"), pnl)
                textSize = 12.5f
                setTypeface(typeface, android.graphics.Typeface.BOLD)
                setTextColor(Color.parseColor(if (pnl >= 0) p.up else p.down))
                setPadding(0, dp(if (i == 0) 2 else 10), 0, dp(3))
            })
            val lines = ArrayList<String>()
            if (c.optBoolean("div_pending")) {
                lines.add("🧾 下次除权 %s ｜ 每股派息 %.4f 元（股息率 %.2f%%）".format(
                    c.optString("next_ex_date"), c.optDouble("dps_next"),
                    c.optDouble("div_yield")))
                lines.add("💰 按现持仓能拿：税前 %.0f → 税后 %.0f 元（红利税 %d%%%s）".format(
                    c.optDouble("gross_div"), c.optDouble("net_div"), c.optInt("tax_rate"),
                    if (c.optString("tax_free_day").isNotBlank())
                        "，免税日 " + c.optString("tax_free_day") else ""))
                lines.add("⚠️ 除权参考价 %.3f（=现价−派息），那天跌是机械除权，别当破位".format(
                    c.optDouble("ex_ref_price")))
                val fp = c.optJSONObject("fill_prob")
                lines.add("📈 填权概率 5/10/20日 = %s/%s/%s%%".format(
                    fp?.optString("5") ?: "-", fp?.optString("10") ?: "-", fp?.optString("20") ?: "-"))
            } else {
                lines.add("🧾 最近已除权 %s ｜ 派息 %.4f 元/股（年化股息率 %.2f%%）".format(
                    c.optString("last_ex_date"), c.optDouble("dps_next"),
                    c.optDouble("div_yield")))
                if (c.optDouble("gross_div") > 0) {
                    lines.add("💰 若按本次派息再持一年：约 税前 %.0f / 税后 %.0f 元（税 %d%%）".format(
                        c.optDouble("gross_div"), c.optDouble("net_div"), c.optInt("tax_rate")))
                }
            }
            lines.add("🔁 做T摊薄：近20日振幅中位 %.2f%%，动1/3仓一次约降本 %.0f 元%s".format(
                c.optDouble("amp20"), c.optDouble("one_t_benefit"),
                if (c.optInt("t_times_needed") > 0)
                    "，摊平约需 %d 次".format(c.optInt("t_times_needed")) else "（已浮盈，增厚）"))
            // 2026-10-28：建议买入手数（按本金×20% 目标仓位，分 3 批）+ 小仓可做T
            val sug = c.optInt("suggest_lots", 0)
            val bat = c.optInt("batch_lots", 0).coerceAtLeast(1)
            if (sug > 0) {
                lines.add("🛒 建议买入 %d手｜目标 %d手 / 现有 %d手｜分 3 批，每批约 %d手".format(
                    sug, c.optInt("target_lots", 0), c.optInt("hold_lots", 0), bat))
            } else {
                lines.add("🛒 现有 %d手已达目标 %d手 → 不追加（有闲钱优先小仓做T降本）".format(
                    c.optInt("hold_lots", 0), c.optInt("target_lots", 0)))
            }
            lines.add("🎯 " + c.optString("tt_hint"))
            if (c.optString("note").isNotBlank()) lines.add("ℹ️ " + c.optString("note"))
            lines.add("👉 点这一行直接看做T方案（低吸/高抛价 + 股数）")
            tableHost.addView(TextView(requireContext()).apply {
                text = lines.joinToString("\n")
                textSize = 11f
                setTextColor(Color.parseColor(p.subText))
                setLineSpacing(dp(3).toFloat(), 1f)
                setPadding(dp(2), 0, dp(2), dp(2))
                isClickable = true
                setOnClickListener { showTPlan(c) }
            })
        }
    }

    /** 点击卡片 → 直接弹「做T 方案」（用户要求：不要在页面里翻找做T页）。 */
    private fun showTPlan(c: JSONObject) {
        val name = c.optString("name")
        val bare = c.optString("bare")
        val price = c.optDouble("price")
        val amp = c.optDouble("amp20")
        val tLow = c.optDouble("t_low", price * 0.99)
        val tHigh = c.optDouble("t_high", price * 1.01)
        val tQty = c.optInt("t_qty", 100)
        val sb = StringBuilder()
        sb.append("现价 %.3f ｜ 近20日振幅中位 %.2f%%\n".format(price, amp))
        sb.append("低吸挂单 %.3f（-%.2f%%）\n".format(tLow, (1 - tLow / price) * 100))
        sb.append("高抛挂单 %.3f（+%.2f%%）\n".format(tHigh, (tHigh / price - 1) * 100))
        sb.append("每次 %d 股（约 %.0f 元）\n".format(tQty, tQty * tLow))
        sb.append("一进一出价差约 %.0f 元/次（未扣费约 0.35%%）\n".format((tHigh - tLow) * tQty))
        if (amp < 2.5) sb.append("\n⚠ 振幅 <2.5%%：做T空间不足，可不做（回测：窄幅做T是负贡献）\n")
        val pcRange = try {
            TPlanCache.rangeFor(bare)
        } catch (e: Exception) {
            null
        }
        if (!pcRange.isNullOrBlank()) sb.append("\nPC 次日预测区间：").append(pcRange)
        val sug = c.optInt("suggest_lots", 0)
        if (sug > 0) sb.append("\n\n🛒 另：建议买入 %d手（分 3 批，每批 %d手）"
            .format(sug, c.optInt("batch_lots", 0).coerceAtLeast(1)))
        android.app.AlertDialog.Builder(requireContext())
            .setTitle("🎯 %s %s 做T方案".format(name, bare))
            .setMessage(sb.toString())
            .setPositiveButton("知道了", null)
            .show()
    }

    private fun render(obj: JSONObject, cached: Boolean) {
        tableHost.removeAllViews()
        val rows = obj.optJSONArray("rows")
        val n = rows?.length() ?: 0
        val hit = obj.optInt("n_hit", n)
        val pool = obj.optInt("n_pool", 0)
        val skip = obj.optInt("skipped_no_bars", 0)
        val gen = obj.optString("generated_at")
        statusTv.text = "%s %s ｜ 池 %d 只 → 命中 %d 只 ｜ 无日线跳过 %d ｜ 本机自算".format(
            if (cached) "本机结果" else "刚算完", gen, pool, hit, skip)
        if (n == 0) {
            tableHost.addView(QuantUiKit.emptyHint(
                requireContext(), p,
                "本次 0 只命中（都不在埋伏区，或本机缺日线数据）。PC 端「💰 高股息」可看完整池。"))
            return
        }

        val table = QuantUiKit.table(requireContext(), p, cols, widths, tableHost)
        for (i in 0 until n) {
            val o = rows!!.optJSONObject(i) ?: continue
            val posV = o.optDouble("pos60", Double.NaN)
            val distV = o.optDouble("dist52w", Double.NaN)
            val vals = listOf(
                o.optString("grade"),
                o.optString("name"),
                o.optString("code"),
                o.optString("sector"),
                fmt("%.2f", o.optDouble("price", Double.NaN)),
                fmt("%.2f%%", o.optDouble("div_yield", Double.NaN)),
                if (posV.isNaN()) "—" else fmt("%.2f", posV),
                if (distV.isNaN()) "—" else fmt("%.0f%%", distV * 100),
                fmt("%.1f", o.optDouble("score", Double.NaN)),
                o.optString("state"),
                fmt("%.0f", o.optDouble("suggest_amount", Double.NaN)),
                o.optString("tt_hint")
            )
            table.addView(QuantUiKit.row(
                requireContext(), p, vals, widths,
                aligns = intArrayOf(
                    Gravity.CENTER, Gravity.START, Gravity.START, Gravity.CENTER,
                    Gravity.END, Gravity.END, Gravity.END, Gravity.END, Gravity.END,
                    Gravity.CENTER, Gravity.END, Gravity.START
                ),
                colorOf = { idx, v ->
                    when {
                        idx == 0 && v == "S" -> Color.parseColor(p.bad)
                        idx == 0 && v == "A" -> Color.parseColor(p.warn)
                        idx == 9 && v.contains("埋伏") -> Color.parseColor(p.ok)
                        idx == 9 && v.contains("观望") -> Color.parseColor(p.subText)
                        else -> null
                    }
                }
            ))
        }
    }

    private fun fmt(f: String, v: Double): String =
        if (v.isNaN()) "—" else String.format(java.util.Locale.US, f, v)

    private fun dp(v: Int): Int = (v * resources.displayMetrics.density).toInt()

    companion object {
        private const val TAG = "DividendWatch"
    }
}
