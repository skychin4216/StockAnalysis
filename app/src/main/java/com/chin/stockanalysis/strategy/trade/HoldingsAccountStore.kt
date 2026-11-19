package com.chin.stockanalysis.strategy.trade

import android.content.Context
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import com.chin.stockanalysis.storage.BackupManager

/**
 * ## 持仓账户（多账号）持久化与账户级操作 —— 唯一事实源
 *
 * 2026-10-16：把原先只存在于 [HoldingsAccountsFragment]（选股 → 持仓 tab）内部的账户逻辑抽出来，
 * 供「我的工作台 → 持仓」视图（[SignalWorkbenchFragment]）内联使用，
 * 目标是后续删除「选股 → 持仓」页签后，账户管理能力仍完整保留在工作台内。
 *
 * 账户构成：
 * - 固定账户：`main` = apk 精选（APK 侧管理）、`quant_auto` = pc 精选（PC 云同步），不可改名/删除；
 * - 动态账户：ID1 / ID2 / …（其它券商账号），由用户新建，可改名/删除（删除连同该账户持仓）。
 *
 * 持久化：SharedPreferences `holding_accounts`（账户列表，只存动态账户）
 *          SharedPreferences `holding_account_capital`（账户总资金，元）
 */
object HoldingsAccountStore {

    data class Account(val id: String, val label: String)

    private const val PREFS_ACCOUNTS = "holding_accounts"
    private const val PREFS_CAPITAL = "holding_account_capital"

    const val ID_MAIN = "main"
    const val ID_PC = "quant_auto"
    /** 2026-11-19：QMT 真实持仓账户（银泰证券），PC 端独立事实源，APK 只读展示 */
    const val ID_QMT_LIVE = "qmt_live"

    /** 固定账户（apk 精选 / pc 精选 / qmt实盘）：不可改名、不可删除，仅可设置总资金 */
    fun isFixed(id: String): Boolean = id == ID_MAIN || id == ID_PC || id == ID_QMT_LIVE

    /** 读取账户列表（固定三位在前，动态账户按其保存顺序在后） */
    fun load(ctx: Context): MutableList<Account> {
        val list = mutableListOf(
            Account(ID_MAIN, "apk 精选"),
            Account(ID_PC, "pc 精选"),
            Account(ID_QMT_LIVE, "QMT实盘·银泰证券")
        )
        val sp = ctx.getSharedPreferences(PREFS_ACCOUNTS, Context.MODE_PRIVATE)
        runCatching {
            val arr = JSONArray(sp.getString("accounts", "[]") ?: "[]")
            for (i in 0 until arr.length()) {
                val o = arr.optJSONObject(i) ?: continue
                val id = o.optString("id")
                val label = o.optString("label")
                if (id.isEmpty() || isFixed(id)) continue
                list.add(Account(id, if (label.isEmpty()) id else label))
            }
        }
        return list
    }

    private fun save(ctx: Context, accounts: List<Account>) {
        val arr = JSONArray()
        accounts.filter { !isFixed(it.id) }.forEach {
            arr.put(JSONObject().put("id", it.id).put("label", it.label))
        }
        ctx.getSharedPreferences(PREFS_ACCOUNTS, Context.MODE_PRIVATE)
            .edit().putString("accounts", arr.toString()).apply()
        BackupManager.scheduleBackup(ctx)
    }

    /** 新增动态账户（默认名由调用方给定，如 ID3），同时写入总资金 */
    fun add(ctx: Context, label: String, capital: Double): Account {
        val a = Account("acc_${System.currentTimeMillis()}", label)
        val list = load(ctx)
        list.add(a)
        save(ctx, list)
        setCapital(ctx, a.id, capital)
        BackupManager.scheduleBackup(ctx)
        return a
    }

    /** 改名（固定账户忽略） */
    fun rename(ctx: Context, id: String, label: String) {
        if (isFixed(id) || label.isBlank()) return
        val list = load(ctx)
        val i = list.indexOfFirst { it.id == id }
        if (i >= 0) {
            list[i] = list[i].copy(label = label.trim())
            save(ctx, list)
        }
    }

    /** 删除动态账户：连同该账户下全部实仓持仓一并删除（不可恢复） */
    suspend fun remove(ctx: Context, id: String) = withContext(Dispatchers.IO) {
        if (isFixed(id)) return@withContext
        runCatching {
            com.chin.stockanalysis.stock.database.StockDatabase.getInstance(ctx)
                .realPositionDao().deleteByAccount(id)
        }
        val list = load(ctx)
        // 2026-11-06：写墓碑，PC 才能从上传包里知道「ID1/ID2 已被删除」并停止出建议
        val sp = ctx.getSharedPreferences(PREFS_ACCOUNTS, Context.MODE_PRIVATE)
        val tombs = (sp.getStringSet("deleted_ids", emptySet()) ?: emptySet()).toMutableSet()
        tombs.add(id)
        sp.edit().putStringSet("deleted_ids", tombs).apply()
        list.removeAll { it.id == id }
        save(ctx, list)
        setCapital(ctx, id, 0.0)
        BackupManager.scheduleBackup(ctx)
    }

    // ── 总资金 ──
    fun getCapital(ctx: Context, id: String): Double =
        ctx.getSharedPreferences(PREFS_CAPITAL, Context.MODE_PRIVATE).getFloat(id, 0f).toDouble()

    fun setCapital(ctx: Context, id: String, capital: Double) {
        ctx.getSharedPreferences(PREFS_CAPITAL, Context.MODE_PRIVATE)
            .edit().putFloat(id, capital.toFloat()).apply()
        BackupManager.scheduleBackup(ctx)
    }

    /** 解析总资金输入：支持「万」后缀与千分位逗号，单位统一为元 */
    fun parseCapital(s: String): Double {
        val t = s.trim().replace(",", "")
        if (t.isEmpty()) return 0.0
        val mul = if (t.endsWith("万")) 10000.0 else 1.0
        return (t.removeSuffix("万").toDoubleOrNull() ?: 0.0) * mul
    }

    /** 总资金输入反格式化：整除 1 万则带「万」后缀，否则纯数字 */
    fun formatCapital(v: Double): String =
        if (v >= 10000 && v % 10000 == 0.0) "${v.toInt() / 10000}万" else v.toInt().toString()
}
