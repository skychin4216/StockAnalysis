package com.chin.stockanalysis.strategy.trade

import android.content.Context
import android.graphics.Color
import android.os.Bundle
import android.view.Gravity
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.EditText
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import android.text.InputType
import androidx.appcompat.app.AlertDialog
import androidx.fragment.app.Fragment
import androidx.viewpager2.adapter.FragmentStateAdapter
import androidx.viewpager2.widget.ViewPager2
import org.json.JSONArray
import org.json.JSONObject

/**
 * ## 量化持仓（多账号）容器
 *
 * 2026-09-24 用户需求③+④：
 * - 主账号固定为「apk 精选」（id=main，由 APK 侧管理）；第二位固定「pc 精选」（id=quant_auto，由 PC 自动量化持仓云同步）；
 * - 右侧可动态新增账号标签页 ID1 / ID2 / …（点「＋」），每个标签承载一个
 *   [RealHoldingQuantFragment] 实例，UI 与量化持仓完全一致，用于记录 OTHER 券商/账号
 *   （华宝证券、同花顺…）的真实持仓，由 APP 帮忙监控分析；
 * - 账号列表持久化在 SharedPreferences（key=holding_accounts），重启不丢。
 */
class HoldingsAccountsFragment : Fragment() {

    private data class Account(val id: String, val label: String)

    private val prefsName = "holding_accounts"
    private val accounts = mutableListOf<Account>()

    private lateinit var accountStrip: LinearLayout
    private lateinit var pager: ViewPager2
    private lateinit var adapter: AccountPagerAdapter

    private fun dp(v: Int) = (v * resources.displayMetrics.density).toInt()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        loadAccounts()
    }

    override fun onCreateView(
        inflater: LayoutInflater,
        container: ViewGroup?,
        savedInstanceState: Bundle?
    ): View {
        val ctx = requireContext()
        val root = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.parseColor("#F5F6FA"))
            layoutParams = ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
            )
        }

        // ── 账号标签条（横向滚动）：量化持仓 | ID1 | ID2 | ＋ ──
        accountStrip = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setBackgroundColor(Color.WHITE)
            setPadding(dp(4), dp(4), dp(4), dp(4))
        }
        val scroll = HorizontalScrollView(ctx).apply {
            isHorizontalScrollBarEnabled = false
            addView(accountStrip)
        }
        root.addView(scroll, ViewGroup.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
        ))

        // ── 各账号持仓内容（ViewPager2） ──
        adapter = AccountPagerAdapter(this@HoldingsAccountsFragment)
        pager = ViewPager2(ctx).apply {
            this.adapter = this@HoldingsAccountsFragment.adapter
            offscreenPageLimit = 1
        }
        pager.registerOnPageChangeCallback(object : ViewPager2.OnPageChangeCallback() {
            override fun onPageSelected(position: Int) {
                renderStrip()
            }
        })
        root.addView(pager, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f
        ))

        renderStrip()
        return root
    }

    /** 读取持久化的账号列表（固定：main=apk精选 第一位；quant_auto=pc精选 第二位；动态 IDx 其后） */
    private fun loadAccounts() {
        accounts.clear()
        accounts.add(Account("main", "apk 精选"))
        accounts.add(Account("quant_auto", "pc 精选"))
        val sp = requireContext().getSharedPreferences(prefsName, Context.MODE_PRIVATE)
        val json = sp.getString("accounts", "[]") ?: "[]"
        try {
            val arr = JSONArray(json)
            for (i in 0 until arr.length()) {
                val o = arr.optJSONObject(i) ?: continue
                val id = o.optString("id")
                val label = o.optString("label")
                // 固定账户不重复加入（避免与持久化的旧数据冲突）
                if (id.isEmpty() || id == "main" || id == "quant_auto") continue
                accounts.add(Account(id, if (label.isEmpty()) id else label))
            }
        } catch (_: Exception) {
            // 损坏的 JSON 忽略，保留固定账号
        }
    }

    /** 持久化「除 main 外」的账号 */
    private fun saveAccounts() {
        val arr = JSONArray()
        accounts.filter { it.id != "main" && it.id != "quant_auto" }.forEach {
            arr.put(JSONObject().put("id", it.id).put("label", it.label))
        }
        requireContext().getSharedPreferences(prefsName, Context.MODE_PRIVATE)
            .edit().putString("accounts", arr.toString()).apply()
    }

    /** 重建账号标签条（含高亮当前 + ＋ 按钮） */
    private fun renderStrip() {
        if (!::accountStrip.isInitialized) return
        accountStrip.removeAllViews()
        val cur = pager.currentItem
        accounts.forEachIndexed { idx, a ->
            val selected = idx == cur
            val btn = TextView(requireContext()).apply {
                text = a.label
                textSize = 12f
                setPadding(dp(18), dp(8), dp(18), dp(8))
                setBackgroundColor(if (selected) Color.parseColor("#E65100") else Color.WHITE)
                setTextColor(if (selected) Color.WHITE else Color.parseColor("#333333"))
                isClickable = true
                setOnClickListener { pager.currentItem = idx }
                // 2026-10-07：长按账号标签 → 编辑（改名 IDx / 设置总资金）
                setOnLongClickListener { editAccount(idx); true }
            }
            accountStrip.addView(btn)
        }
        val plus = TextView(requireContext()).apply {
            text = "＋"
            textSize = 18f
            setPadding(dp(18), dp(2), dp(18), dp(4))
            setTextColor(Color.parseColor("#1565C0"))
            isClickable = true
            setOnClickListener { addAccount() }
        }
        accountStrip.addView(plus)
    }

    /** 新增账号：默认名 ID<n>（n=已有子账号数+1），可自定义；并填写总资金 */
    private fun addAccount() {
        val ctx = requireContext()
        val nextIdx = accounts.count { it.id != "main" } + 1
        val nameInput = EditText(ctx).apply {
            hint = "账号名（如 华宝证券 / 同花顺）"
            setText("ID$nextIdx")
            setPadding(dp(16), dp(12), dp(16), dp(12))
        }
        val capitalInput = EditText(ctx).apply {
            hint = "总资金（元，支持「万」如 50万）"
            inputType = InputType.TYPE_CLASS_NUMBER or InputType.TYPE_NUMBER_FLAG_DECIMAL
            setPadding(dp(16), dp(12), dp(16), dp(12))
        }
        val box = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            addView(nameInput)
            addView(capitalInput)
        }
        val scroll = android.widget.ScrollView(ctx).apply { addView(box) }
        AlertDialog.Builder(ctx)
            .setTitle("➕ 新增持仓账号")
            .setMessage("新增后将以独立标签页记录该账号的真实持仓（与量化持仓同款 UI）")
            .setView(scroll)
            .setPositiveButton("添加") { _, _ ->
                val name = nameInput.text.toString().trim().ifEmpty { "ID$nextIdx" }
                val capital = parseCapital(capitalInput.text.toString())
                val id = "acc_${System.currentTimeMillis()}"
                accounts.add(Account(id, name))
                saveAccounts()
                setCapital(ctx, id, capital)
                adapter.notifyDataSetChanged()
                pager.currentItem = accounts.size - 1
                renderStrip()
                Toast.makeText(ctx, "已新增账号：$name", Toast.LENGTH_SHORT).show()
            }
            .setNegativeButton("取消", null)
            .show()
    }

    /** 每个账号页 = 一个 RealHoldingQuantFragment（带 accountId + 显示名） */
    private val fragMap = mutableMapOf<Int, Fragment>()
    private inner class AccountPagerAdapter(f: Fragment) : FragmentStateAdapter(f) {
        override fun getItemCount() = accounts.size
        override fun createFragment(position: Int): Fragment {
            val a = accounts[position]
            val frag = RealHoldingQuantFragment.newInstance(a.id, a.label, true)
            fragMap[position] = frag
            return frag
        }
        override fun getItemId(position: Int) = accounts[position].id.hashCode().toLong()
        override fun containsItem(itemId: Long) =
            accounts.any { it.id.hashCode().toLong() == itemId }
    }

    /** 长按账号标签 → 编辑账号名（仅动态 IDx 可改名）+ 总资金 */
    private fun editAccount(idx: Int) {
        val ctx = requireContext()
        val a = accounts[idx]
        val isFixed = a.id == "main" || a.id == "quant_auto"
        val nameInput = EditText(ctx).apply {
            setText(a.label)
            isEnabled = !isFixed
            setPadding(dp(16), dp(12), dp(16), dp(12))
        }
        val capitalInput = EditText(ctx).apply {
            hint = "总资金（元，支持「万」如 50万）"
            setText(if (getCapital(ctx, a.id) > 0) formatCapitalInput(getCapital(ctx, a.id)) else "")
            inputType = InputType.TYPE_CLASS_NUMBER or InputType.TYPE_NUMBER_FLAG_DECIMAL
            setPadding(dp(16), dp(12), dp(16), dp(12))
        }
        val box = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            addView(nameInput)
            addView(capitalInput)
        }
        val scroll = android.widget.ScrollView(ctx).apply { addView(box) }
        AlertDialog.Builder(ctx)
            .setTitle("✏️ 编辑账号：${a.label}")
            .setMessage(if (isFixed) "固定账号（不可改名，仅设置总资金）" else "可修改账号名与总资金")
            .setView(scroll)
            .setPositiveButton("保存") { _, _ ->
                val newName = nameInput.text.toString().trim().ifEmpty { a.label }
                if (!isFixed) {
                    accounts[idx] = a.copy(label = newName)
                    saveAccounts()
                }
                setCapital(ctx, a.id, parseCapital(capitalInput.text.toString()))
                renderStrip()
                fragMap[idx]?.let { (it as? RealHoldingQuantFragment)?.refreshCapitalSummary(ctx) }
                Toast.makeText(ctx, "已保存：${if (isFixed) a.label else newName}", Toast.LENGTH_SHORT).show()
            }
            .setNegativeButton("取消", null)
            .show()
    }

    /** 总资金输入反格式化：整除 1 万则带「万」后缀，否则纯数字 */
    private fun formatCapitalInput(v: Double): String =
        if (v >= 10000 && v % 10000 == 0.0) "${v.toInt() / 10000}万" else v.toInt().toString()

    /** 解析总资金输入：支持「万」后缀与千分位逗号，单位统一为元 */
    private fun parseCapital(s: String): Double {
        val t = s.trim().replace(",", "")
        if (t.isEmpty()) return 0.0
        val mul = if (t.endsWith("万")) 10000.0 else 1.0
        val num = t.removeSuffix("万").toDoubleOrNull() ?: 0.0
        return num * mul
    }

    companion object {
        private const val PREFS_CAPITAL = "holding_account_capital"
        fun getCapital(ctx: Context, accountId: String): Double {
            val sp = ctx.getSharedPreferences(PREFS_CAPITAL, Context.MODE_PRIVATE)
            return sp.getFloat(accountId, 0f).toDouble()
        }
        fun setCapital(ctx: Context, accountId: String, capital: Double) {
            ctx.getSharedPreferences(PREFS_CAPITAL, Context.MODE_PRIVATE)
                .edit().putFloat(accountId, capital.toFloat()).apply()
        }
    }
}
