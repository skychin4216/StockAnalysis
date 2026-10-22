package com.chin.stockanalysis.strategy.trade

import android.graphics.Color
import android.graphics.Typeface
import android.os.Bundle
import android.text.InputType
import android.view.Gravity
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.stock.database.StockDatabase
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * ## 账户管理页（2026-10-16 重新实现，独立页面）
 *
 * 入口：我的工作台 → 持仓（橙 #EF6C00）→「⚙ 账户管理 / ＋ 新增账户」。
 * 参考「选股 → 持仓 → ＋」的仓库级账户管理能力，这里**独立重新实现**（不内联、不复用
 * [com.chin.stockanalysis.strategy.trade.HoldingsAccountsFragment]），
 * 以便后续删除「选股 → 持仓」页签后，账户仓库仍可在工作台内完整维护。
 *
 * 能力：
 * - 账户仓库一览：每个账户一张卡片（名称 / 持仓只数 / 总资金 / 成本额 / 市值）；
 * - ＋ 新增账户：页面内表单（账号名 + 总资金），保存即写入 [HoldingsAccountStore]；
 * - ✏️ 编辑：改名（固定账户 apk精选/pc精选 不可改名）+ 改总资金；
 * - 🗑 删除：二次点击确认（避免误删），连同该账户下全部实仓持仓删除；
 * - 📦 持仓：跳到该账户的持仓页（宿主 [SignalWorkbenchFragment] 内联展开）。
 */
class HoldingsAccountManageFragment : Fragment() {

    private data class Stat(val count: Int, val cost: Double, val market: Double)

    private lateinit var titleTv: TextView
    private lateinit var listBox: LinearLayout
    private lateinit var formBox: LinearLayout
    private lateinit var formTitleTv: TextView
    private lateinit var nameInput: EditText
    private lateinit var capitalInput: EditText

    private val accounts = mutableListOf<HoldingsAccountStore.Account>()
    private val stats = HashMap<String, Stat>()

    /** 当前表单状态：null=未打开；""=新增；其它=编辑该 id */
    private var editingId: String? = null
    /** 待二次确认删除的账户 id */
    private var pendingDeleteId: String? = null

    /** 是否一进页面就展开新增表单（宿主点「＋ 新增账户」时传 true） */
    private var autoAdd: Boolean = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        autoAdd = arguments?.getBoolean("auto_add", false) ?: false
    }

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View {
        val ctx = requireContext()
        val root = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(8), dp(8), dp(8), dp(8))
        }

        // ── 顶部条：← 返回 | 标题 | ＋ 新增账户 ──
        root.addView(LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setBackgroundColor(Color.parseColor("#FFF3E0"))
            setPadding(dp(6), dp(6), dp(6), dp(6))
            addView(TextView(ctx).apply {
                text = "← 返回"; textSize = 12f; setTypeface(null, Typeface.BOLD)
                setTextColor(Color.parseColor("#1565C0")); setPadding(dp(6), dp(4), dp(10), dp(4))
                isClickable = true; setOnClickListener { host()?.closeManage() }
            })
            titleTv = TextView(ctx).apply {
                text = "⚙ 账户管理"; textSize = 12.5f; setTypeface(null, Typeface.BOLD)
                setTextColor(Color.parseColor("#E65100"))
                layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
            }
            addView(titleTv)
            addView(TextView(ctx).apply {
                text = "＋ 新增账户"; textSize = 11f
                setTextColor(Color.parseColor("#1565C0")); setPadding(dp(8), dp(4), dp(4), dp(4))
                isClickable = true; setOnClickListener { openForm(null, "") }
            })
        })

        // ── 内联表单区（新增 / 编辑；默认隐藏）──
        formBox = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            visibility = View.GONE
            setBackgroundColor(Color.WHITE)
            setPadding(dp(10), dp(10), dp(10), dp(10))
        }
        formTitleTv = TextView(ctx).apply {
            text = "➕ 新增持仓账号"; textSize = 12f; setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#333333")); setPadding(0, 0, 0, dp(6))
        }
        formBox.addView(formTitleTv)
        nameInput = EditText(ctx).apply {
            hint = "账号名（如 华宝证券 / 同花顺）"; setSingleLine(true)
            setPadding(dp(10), dp(8), dp(10), dp(8))
        }
        formBox.addView(nameInput)
        capitalInput = EditText(ctx).apply {
            hint = "总资金（元，支持「万」如 50万）"; setSingleLine(true)
            inputType = InputType.TYPE_CLASS_NUMBER or InputType.TYPE_NUMBER_FLAG_DECIMAL
            setPadding(dp(10), dp(8), dp(10), dp(8))
        }
        formBox.addView(capitalInput)
        formBox.addView(LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.END
            setPadding(0, dp(8), 0, 0)
            addView(actionBtn("取消", "#9E9E9E") { closeForm() })
            addView(actionBtn("保存", "#2E7D32") { saveForm() })
        })
        root.addView(formBox, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
        ).apply { bottomMargin = dp(8) })

        // ── 账户卡片列表 ──
        listBox = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        root.addView(ScrollView(ctx).apply { addView(listBox) }, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f
        ))

        return root
    }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        super.onViewCreated(view, savedInstanceState)
        if (autoAdd) {
            autoAdd = false
            openForm(null, "")
        }
        load()
    }

    private fun host(): SignalWorkbenchFragment? = parentFragment as? SignalWorkbenchFragment

    // ═══════════════════════════════════════════════════
    // 数据
    // ═══════════════════════════════════════════════════

    private fun load() {
        lifecycleScope.launch(Dispatchers.IO) {
            val ctx = requireContext()
            val accs = HoldingsAccountStore.load(ctx)
            val db = StockDatabase.getInstance(ctx)
            val map = HashMap<String, Stat>()
            for (a in accs) {
                val pos = try {
                    db.realPositionDao().getAllActiveByAccount(a.id)
                } catch (_: Exception) { emptyList() }
                var cost = 0.0
                var market = 0.0
                for (p in pos) {
                    cost += p.quantity * p.avgBuyPrice
                    val last = try {
                        db.dailySnapshotDao().getByCode(p.stockCode, 5).maxByOrNull { it.date }?.close
                    } catch (_: Exception) { null }
                    market += p.quantity * (last ?: p.avgBuyPrice)
                }
                map[a.id] = Stat(pos.size, cost, market)
            }
            withContext(Dispatchers.Main) {
                accounts.clear(); accounts.addAll(accs)
                stats.clear(); stats.putAll(map)
                titleTv.text = "⚙ 账户管理（${accounts.size}）"
                render()
            }
        }
    }

    private fun render() {
        listBox.removeAllViews()
        for (a in accounts) {
            listBox.addView(card(a, stats[a.id] ?: Stat(0, 0.0, 0.0)))
        }
        if (accounts.isEmpty()) {
            listBox.addView(TextView(requireContext()).apply {
                text = "（无账户，点右上「＋ 新增账户」创建）"; textSize = 12f
                setTextColor(Color.parseColor("#999999")); setPadding(0, dp(12), 0, dp(12))
            })
        }
    }

    private fun card(a: HoldingsAccountStore.Account, st: Stat): View {
        val ctx = requireContext()
        val fixed = HoldingsAccountStore.isFixed(a.id)
        val card = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.WHITE)
            setPadding(dp(10), dp(10), dp(10), dp(10))
        }
        // 名称行
        card.addView(LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            addView(TextView(ctx).apply {
                text = a.label; textSize = 13f; setTypeface(null, Typeface.BOLD)
                setTextColor(Color.parseColor("#212121"))
                layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
            })
            addView(TextView(ctx).apply {
                text = if (fixed) "固定账户" else "自定义"; textSize = 9.5f
                setTextColor(if (fixed) Color.parseColor("#1565C0") else Color.parseColor("#00897B"))
            })
        })
        // 摘要行
        card.addView(TextView(ctx).apply {
            text = "持仓 ${st.count} 只 · 总资金 ${money(HoldingsAccountStore.getCapital(ctx, a.id))}" +
                " · 成本 ${money(st.cost)} · 市值 ${money(st.market)}"
            textSize = 10.5f; setTextColor(Color.parseColor("#607D8B"))
            setPadding(0, dp(4), 0, dp(6))
        })
        // 操作行
        card.addView(LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            addView(actionBtn("📦 持仓", "#E65100") { host()?.openAccount(a.id, a.label, true) })
            addView(actionBtn(if (fixed) "✏️ 总资金" else "✏️ 编辑", "#00897B") { openForm(a.id, a.label) })
            if (!fixed) {
                val del = actionBtn("🗑 删除", "#C62828") { onDeleteClick(a) }
                if (pendingDeleteId == a.id) del.text = "⚠ 再点确认"
                addView(del)
            }
        })
        val lp = LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
        ).apply { bottomMargin = dp(8) }
        card.layoutParams = lp
        return card
    }

    private fun actionBtn(text: String, color: String, onClick: () -> Unit): TextView =
        TextView(requireContext()).apply {
            this.text = text; textSize = 10.5f; setTextColor(Color.parseColor(color))
            gravity = Gravity.CENTER; setPadding(dp(10), dp(5), dp(10), dp(5))
            isClickable = true; setOnClickListener { onClick() }
        }

    // ═══════════════════════════════════════════════════
    // 表单（新增 / 编辑）
    // ═══════════════════════════════════════════════════

    private fun openForm(id: String?, label: String) {
        editingId = id
        pendingDeleteId = null
        val fixed = id != null && HoldingsAccountStore.isFixed(id)
        formTitleTv.text = when {
            id == null -> "➕ 新增持仓账号"
            fixed -> "✏️ 编辑：${label}（固定账户，仅可改总资金）"
            else -> "✏️ 编辑：${label}"
        }
        nameInput.setText(label)
        nameInput.isEnabled = id == null || !fixed
        capitalInput.setText(
            if (id != null) {
                val cap = HoldingsAccountStore.getCapital(requireContext(), id)
                if (cap > 0) HoldingsAccountStore.formatCapital(cap) else ""
            } else ""
        )
        formBox.visibility = View.VISIBLE
        render()
    }

    private fun closeForm() {
        editingId = null
        formBox.visibility = View.GONE
        render()
    }

    private fun saveForm() {
        val ctx = requireContext()
        val name = nameInput.text.toString().trim()
        val capital = HoldingsAccountStore.parseCapital(capitalInput.text.toString())
        when (val id = editingId) {
            null -> {
                if (name.isEmpty()) {
                    Toast.makeText(ctx, "请填写账号名", Toast.LENGTH_SHORT).show()
                    return
                }
                HoldingsAccountStore.add(ctx, name, capital)
                Toast.makeText(ctx, "已新增账户：$name", Toast.LENGTH_SHORT).show()
            }
            else -> {
                HoldingsAccountStore.rename(ctx, id, name)
                HoldingsAccountStore.setCapital(ctx, id, capital)
                Toast.makeText(ctx, "已保存", Toast.LENGTH_SHORT).show()
            }
        }
        closeForm()
        load()
    }

    /** 删除：第一次点击置待确认态（按钮变「⚠ 再点确认」），第二次才真删 */
    private fun onDeleteClick(a: HoldingsAccountStore.Account) {
        if (pendingDeleteId != a.id) {
            pendingDeleteId = a.id
            render()
            return
        }
        pendingDeleteId = null
        lifecycleScope.launch(Dispatchers.IO) {
            HoldingsAccountStore.remove(requireContext(), a.id)
            withContext(Dispatchers.Main) {
                Toast.makeText(requireContext(), "已删除账户：${a.label}", Toast.LENGTH_SHORT).show()
                load()
            }
        }
    }

    private fun money(v: Double): String = when {
        v <= 0 -> "—"
        v >= 10000 -> "%.2f万".format(v / 10000.0)
        else -> "%.0f元".format(v)
    }

    private fun dp(v: Int): Int = (resources.displayMetrics.density * v + 0.5f).toInt()
}
