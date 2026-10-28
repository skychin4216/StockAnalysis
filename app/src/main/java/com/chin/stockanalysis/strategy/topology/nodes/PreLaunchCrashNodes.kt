package com.chin.stockanalysis.strategy.topology.nodes

import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.topology.core.PipelineContext
import com.chin.stockanalysis.strategy.topology.core.PipelineNode
import com.chin.stockanalysis.strategy.topology.core.NodeType
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

/**
 * 启动前扫描(pre_launch) 与 暴跌后龙头恢复(crash_recovery) 的 APK 镜像节点。
 *
 * 算法单一事实源在 PC 端 smalltools/_pre_launch_scanner.py / _crash_recovery.py：
 * 全池跑 _control_identify + _main_force + _phase_trace 筛「启动前状态(试盘/洗盘/建仓/机构接力/拉升)」
 * 或「龙头崩盘且处于恢复/建仓相位」的票。APK 端不重算（跨语言无法 import Python），改为读取 PC 预计算产物
 * data/pre_launch_candidates.json / data/crash_recovery_candidates.json（经云端同步到 filesDir），
 * 解析候选并落盘，供三周期+ETF(可埋伏)流程展示。无产物时优雅返回空（不报错）。
 */

private fun readPrecomputed(ctx: android.content.Context, name: String): List<Map<String, Any?>> {
    val f = File(ctx.filesDir, name)
    if (!f.exists()) return emptyList()
    return try {
        val obj = JSONObject(f.readText())
        val arr = obj.optJSONArray("candidates") ?: JSONArray()
        val out = ArrayList<Map<String, Any?>>()
        for (i in 0 until arr.length()) {
            val o = arr.optJSONObject(i) ?: continue
            val m = HashMap<String, Any?>()
            o.keys().forEach { m[it] = o.opt(it) }
            out.add(m)
        }
        out
    } catch (e: Exception) { emptyList() }
}

// ───────────── pre_launch ─────────────

class PreLaunchLoadNode : PipelineNode<Any?, Any?> {
    override val nodeId = "pre_launch_load"; override val nodeName = "全池K线载入"; override val nodeType = NodeType.DATA_SOURCE
    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        val codes = withContext(Dispatchers.IO) {
            try { StockDatabase.getInstance(context.androidContext).stockBasicDao().getAll().map { it.code } }
            catch (e: Exception) { emptyList<String>() }
        }
        context.stageOutputs["pl_codes"] = codes
        return mapOf("pool" to codes.size)
    }
}

class PreLaunchComputeNode : PipelineNode<Any?, Any?> {
    override val nodeId = "pre_launch_compute"; override val nodeName = "控盘+主力+相位扫描"; override val nodeType = NodeType.STRATEGY
    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        val cands = readPrecomputed(context.androidContext, "pre_launch_candidates.json")
        context.stageOutputs["pl_cands"] = cands
        return mapOf("candidates" to cands.size)
    }
}

class PreLaunchOutputNode : PipelineNode<Any?, Any?> {
    override val nodeId = "pre_launch_output"; override val nodeName = "候选输出"; override val nodeType = NodeType.STRATEGY
    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        val cands = (context.stageOutputs["pl_cands"] as? List<*>) ?: emptyList<Any?>()
        val lines = ArrayList<String>()
        for (r in cands) {
            val m = r as? Map<*, *> ?: continue
            val fmt = { k: String -> (m[k] ?: "").toString() }
            lines.add("%s(%s) 相位=%s 主力=%s 控盘=%s 价=%s 20日涨=%s 量比=%s".format(
                fmt("name"), fmt("code"), fmt("phase"), fmt("stage"), fmt("ctrl"), fmt("price"), fmt("gain20"), fmt("volr")))
        }
        context.stageOutputs["pl_lines"] = lines
        return mapOf("lines" to lines.size)
    }
}

// ───────────── crash_recovery ─────────────

class CrashRecoveryLoadNode : PipelineNode<Any?, Any?> {
    override val nodeId = "crash_recovery_load"; override val nodeName = "全池K线载入"; override val nodeType = NodeType.DATA_SOURCE
    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        val codes = withContext(Dispatchers.IO) {
            try { StockDatabase.getInstance(context.androidContext).stockBasicDao().getAll().map { it.code } }
            catch (e: Exception) { emptyList<String>() }
        }
        context.stageOutputs["cr_codes"] = codes
        return mapOf("pool" to codes.size)
    }
}

class CrashRecoveryComputeNode : PipelineNode<Any?, Any?> {
    override val nodeId = "crash_recovery_compute"; override val nodeName = "崩盘识别+相位扫描"; override val nodeType = NodeType.STRATEGY
    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        val cands = readPrecomputed(context.androidContext, "crash_recovery_candidates.json")
        context.stageOutputs["cr_cands"] = cands
        return mapOf("candidates" to cands.size)
    }
}

class CrashRecoveryOutputNode : PipelineNode<Any?, Any?> {
    override val nodeId = "crash_recovery_output"; override val nodeName = "候选输出"; override val nodeType = NodeType.STRATEGY
    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        val cands = (context.stageOutputs["cr_cands"] as? List<*>) ?: emptyList<Any?>()
        val lines = ArrayList<String>()
        for (r in cands) {
            val m = r as? Map<*, *> ?: continue
            val fmt = { k: String -> (m[k] ?: "").toString() }
            lines.add("%s(%s) 相位=%s 主力=%s 距前高跌=%s%% 已反弹=%s 埋伏空间=%s%% 价=%s".format(
                fmt("name"), fmt("code"), fmt("phase"), fmt("stage"), fmt("drop_pct"), fmt("recovery"), fmt("upside_pct"), fmt("price")))
        }
        context.stageOutputs["cr_lines"] = lines
        return mapOf("lines" to lines.size)
    }
}
