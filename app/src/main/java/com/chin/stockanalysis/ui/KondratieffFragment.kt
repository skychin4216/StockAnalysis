package com.chin.stockanalysis.ui

import android.graphics.Color
import android.graphics.Paint
import android.graphics.Typeface
import android.os.Bundle
import android.view.Gravity
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.cloud.CloudSyncManager
import com.google.android.material.bottomsheet.BottomSheetDialogFragment
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.File

/**
 * ## 🌊 康波周期（长波）页面 — 2026-12-14 用户口径
 *
 * **按需下载**：不随每日推送下发，进页面时只读本机 `filesDir/kondratieff.json`；
 * 用户点「⬇ 下载最新」才去 COS 拉（`CloudSyncManager.downloadKondratieff`，约 30KB）。
 * 一天点一次就够，不必让 609KB 的静态包每天多背一份。
 *
 * 数据由 PC `smalltools/macro/kondratieff.py --upload` 生成（口径见手册 §171）：
 *  · 国别阶段 = 通胀方向 × 增长方向四象限
 *  · 长波位置 = 美国 CPI 同比 10 年长均线的峰谷
 * 这是「可复现定位」，不是预测；页面里把这句话直接写给用户看。
 */
class KondratieffFragment : BottomSheetDialogFragment() {

    private lateinit var root: LinearLayout
    private lateinit var statusTv: TextView
    private var doc: JSONObject? = null

    override fun onCreateView(
        inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?
    ): View {
        val ctx = requireContext()
        root = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(16), dp(18), dp(16), dp(24))
            setBackgroundColor(Color.WHITE)
        }
        val title = TextView(ctx).apply {
            text = "🌊 康波周期（长波）定位"
            textSize = 17f
            setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#1A1A2E"))
        }
        root.addView(title)

        statusTv = TextView(ctx).apply {
            textSize = 10.5f
            setTextColor(Color.parseColor("#78909C"))
            setPadding(0, dp(3), 0, dp(6))
        }
        root.addView(statusTv)

        // 操作条：宽高只包文字（apk-ui-style）
        val bar = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        bar.addView(btn("⬇ 下载最新（按需）", "#2E7D32") { downloadAndRender() })
        bar.addView(btn("↻ 重读本机", "#546E7A") { loadLocalAndRender() })
        root.addView(bar)

        val body = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(0, dp(8), 0, 0)
        }
        root.addView(body)
        scrollBody = body

        val sv = ScrollView(ctx).apply {
            isVerticalScrollBarEnabled = false
            addView(root, ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        }
        loadLocalAndRender()
        return sv
    }

    private var scrollBody: LinearLayout? = null

    private fun btn(text: String, color: String, onClick: () -> Unit): TextView =
        TextView(requireContext()).apply {
            this.text = text
            textSize = 11.5f
            setTextColor(Color.WHITE)
            setPadding(dp(10), dp(4), dp(10), dp(4))
            background = android.graphics.drawable.GradientDrawable().apply {
                setColor(Color.parseColor(color))
                cornerRadius = dp(6).toFloat()
            }
            minHeight = 0
            minWidth = 0
            setOnClickListener { onClick() }
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { marginEnd = dp(6) }
        }

    // ───────────────────────── 数据 ─────────────────────────

    private fun localFile(): File = File(requireContext().filesDir, "kondratieff.json")

    private fun loadLocalAndRender() {
        val f = localFile()
        val txt = runCatching { if (f.exists() && f.length() > 2) f.readText() else null }.getOrNull()
        if (txt.isNullOrBlank()) {
            doc = null
            statusTv.text = "本机还没有康波数据。点「⬇ 下载最新」从云端拉一次（不随每日推送）。"
            scrollBody?.removeAllViews()
            scrollBody?.addView(hint("说明：康波 = 40~60 年长波假说，PC 用「国别四象限 + 美国 CPI 10 年长均线峰谷」做可复现定位，不是预测未来。"))
            return
        }
        doc = runCatching { JSONObject(txt) }.getOrNull()
        if (doc == null) {
            statusTv.text = "本机文件解析失败，重新下载一次即可覆盖。"
            return
        }
        statusTv.text = "数据 " + doc!!.optString("built", "—").replace("T", " ") +
            " ｜ 本机文件 " + fmtSize(f.length())
        render(doc!!)
    }

    private fun downloadAndRender() {
        statusTv.text = "正在从云端下载康波数据…"
        viewLifecycleOwner.lifecycleScope.launch {
            val mgr = CloudSyncManager(requireContext().applicationContext)
            val cfg = mgr.loadConfig()
            if (!mgr.isConfigured(cfg)) {
                statusTv.text = "云同步未配置（设置 → 云同步 填 bucket/key 后才能下载）"
                return@launch
            }
            val r = withContext(Dispatchers.IO) { mgr.downloadKondratieff(cfg) }
            if (!isAdded) return@launch
            if (r.isSuccess) loadLocalAndRender()
            else statusTv.text = "下载失败：" + (r.exceptionOrNull()?.message ?: "未知错误")
        }
    }

    private fun render(d: JSONObject) {
        val body = scrollBody ?: return
        body.removeAllViews()
        val ctx = requireContext()

        // ① 长波卡
        val lw = d.optJSONObject("long_wave")
        if (lw != null && lw.optBoolean("ok")) {
            val phase = lw.optString("phase")
            val leg = lw.optString("leg")
            val prog = lw.optDouble("progress", 0.0)
            val last = lw.optJSONObject("last_turn")
            val card = LinearLayout(ctx).apply {
                orientation = LinearLayout.VERTICAL
                setPadding(dp(10), dp(8), dp(10), dp(8))
                setBackgroundColor(Color.parseColor("#F3F6FB"))
            }
            card.addView(TextView(ctx).apply {
                text = "长波位置：$phase（$leg 段 ${(prog * 100).toInt()}%）"
                textSize = 14f
                setTypeface(null, Typeface.BOLD)
                setTextColor(phaseColor(phase))
            })
            card.addView(TextView(ctx).apply {
                text = "上一拐点 ${last?.optInt("year") ?: 0}${last?.optString("kind") ?: ""}" +
                    " ｜ 均段长 ${lw.optDouble("avg_leg_years", 0.0)} 年" +
                    " ｜ 下一${lw.optString("next_turn")}约 ${lw.optInt("next_turn_year")} 年\n" +
                    "方法：" + lw.optString("method", "10 年长均线峰谷法") +
                    " ｜ 均线现值 ${lw.optDouble("ma_now", 0.0)}%（3 年前 ${lw.optDouble("ma_3y_ago", 0.0)}%）"
                textSize = 10.5f
                setTextColor(Color.parseColor("#546E7A"))
                setPadding(0, dp(3), 0, 0)
            })
            body.addView(card)
            // 波形
            val ma = lw.optJSONObject("fit")?.optJSONArray("ma")
            val keys = lw.optJSONObject("fit")?.optJSONArray("keys")
            if (ma != null && ma.length() > 12) {
                body.addView(WaveView(ctx, ma, keys, lw), LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT, dp(150)
                ).apply { topMargin = dp(6) })
            }
        } else {
            body.addView(hint("长波拟合不可用：" + (lw?.optString("why") ?: "缺 long_wave 段")))
        }

        // ② 国别表
        val cs = d.optJSONObject("countries")
        if (cs != null && cs.length() > 0) {
            body.addView(TextView(ctx).apply {
                text = "各国当前阶段（近 3 年 vs 前 3 年，阈值 ±0.25pp）"
                textSize = 12f
                setTypeface(null, Typeface.BOLD)
                setTextColor(Color.parseColor("#1A1A2E"))
                setPadding(0, dp(10), 0, dp(4))
            })
            val names = mapOf(
                "USA" to "美国", "CHN" to "中国", "RUS" to "俄罗斯", "JPN" to "日本",
                "KOR" to "韩国", "GBR" to "英国", "FRA" to "法国", "DEU" to "德国"
            )
            for (code in cs.keys()) {
                val o = cs.optJSONObject(code) ?: continue
                val row = LinearLayout(ctx).apply {
                    orientation = LinearLayout.HORIZONTAL
                    gravity = Gravity.CENTER_VERTICAL
                    setPadding(dp(2), dp(5), dp(2), dp(5))
                }
                row.addView(TextView(ctx).apply {
                    text = names[code] ?: code
                    textSize = 12f
                    setTextColor(Color.parseColor("#263238"))
                    layoutParams = LinearLayout.LayoutParams(dp(52), LinearLayout.LayoutParams.WRAP_CONTENT)
                })
                row.addView(TextView(ctx).apply {
                    text = o.optString("phase")
                    textSize = 11.5f
                    setTextColor(Color.WHITE)
                    setTypeface(null, Typeface.BOLD)
                    setPadding(dp(7), dp(1), dp(7), dp(1))
                    background = android.graphics.drawable.GradientDrawable().apply {
                        setColor(phaseColor(o.optString("phase")))
                        cornerRadius = dp(4).toFloat()
                    }
                    minHeight = 0
                    minWidth = 0
                })
                row.addView(TextView(ctx).apply {
                    text = "  增长Δ" + fmtSigned(o.optDouble("gdp_delta", 0.0)) +
                        " ｜ 通胀Δ" + fmtSigned(o.optDouble("cpi_delta", 0.0)) +
                        " ｜ 增长 " + (o.optJSONObject("gdp_latest")?.optInt("year") ?: 0) + "年"
                    textSize = 10.5f
                    setTextColor(Color.parseColor("#607D8B"))
                })
                body.addView(row)
            }
        }

        body.addView(TextView(ctx).apply {
            text = "⚠ 康波是 40~60 年长波假说，没有公认可复现判据；这里给的是「按当前宏观数据落在哪个象限/哪一段」" +
                "的可复现定位，不是对未来点位的预测。数据：世界银行（各国 GDP/CPI）+ 本机 FRED 缓存（美国 CPI）。"
            textSize = 10f
            setTextColor(Color.parseColor("#90A4AE"))
            setPadding(0, dp(10), 0, 0)
        })
    }

    // ───────────────────────── 波形 ─────────────────────────

    /** 长均线折线 + 峰谷点 + 当前点（Canvas 自绘，不引第三方库）。 */
    private class WaveView(
        ctx: android.content.Context,
        private val ma: org.json.JSONArray,
        private val keys: org.json.JSONArray?,
        private val lw: JSONObject
    ) : View(ctx) {
        private val line = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#37474F"); strokeWidth = 2.4f; style = Paint.Style.STROKE
        }
        private val axis = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#CFD8DC"); strokeWidth = 1f
        }
        private val dot = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.FILL }
        private val txt = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#546E7A"); textSize = 20f
        }
        private val nowPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#D81B60"); strokeWidth = 1.6f; style = Paint.Style.STROKE
        }

        override fun onDraw(canvas: android.graphics.Canvas) {
            val n = ma.length()
            if (n < 2) return
            val padL = 34f; val padR = 10f; val padT = 12f; val padB = 18f
            val w = width - padL - padR
            val h = height - padT - padB
            if (w <= 0 || h <= 0) return
            var lo = Double.MAX_VALUE
            var hi = -Double.MAX_VALUE
            val vals = DoubleArray(n)
            for (i in 0 until n) {
                val v = ma.optDouble(i, 0.0)
                vals[i] = v
                if (v < lo) lo = v
                if (v > hi) hi = v
            }
            if (hi - lo < 1e-6) { hi += 1; lo -= 1 }
            val span = hi - lo
            fun yOf(v: Double) = (padT + h - (v - lo) / span * h).toFloat()
            fun xOf(i: Int) = padL + i * w / (n - 1).toFloat()

            // 零线 / 参考线
            if (lo < 0 && hi > 0) {
                val y0 = yOf(0.0)
                canvas.drawLine(padL, y0, padL + w, y0, axis)
            }
            canvas.drawLine(padL, padT.toFloat(), padL, padT + h, axis)
            canvas.drawLine(padL, padT + h, padL + w, padT + h, axis)

            // 折线
            val path = android.graphics.Path()
            for (i in 0 until n) {
                val x = xOf(i); val y = yOf(vals[i])
                if (i == 0) path.moveTo(x, y) else path.lineTo(x, y)
            }
            canvas.drawPath(path, line)

            // 峰谷点
            val turns = lw.optJSONArray("turns")
            if (turns != null && keys != null) {
                for (t in 0 until turns.length()) {
                    val o = turns.optJSONObject(t) ?: continue
                    val year = o.optInt("year")
                    var idx = -1
                    for (i in 0 until keys.length()) {
                        if (keys.optString(i).take(4).toIntOrNull() == year) { idx = i; break }
                    }
                    if (idx < 0) continue
                    dot.color = if (o.optString("kind") == "峰")
                        Color.parseColor("#E53935") else Color.parseColor("#1E88E5")
                    canvas.drawCircle(xOf(idx), yOf(o.optDouble("ma", 0.0)), 5f, dot)
                    txt.textSize = 19f
                    canvas.drawText("$year${o.optString("kind")}", xOf(idx) - 16f, yOf(o.optDouble("ma", 0.0)) - 9f, txt)
                }
            }
            // 当前点
            val xNow = xOf(n - 1); val yNow = yOf(vals[n - 1])
            canvas.drawLine(xNow, padT.toFloat(), xNow, padT + h, nowPaint)
            dot.color = Color.parseColor("#D81B60")
            canvas.drawCircle(xNow, yNow, 5.5f, dot)

            // 首末年刻度
            val k0 = keys?.optString(0)?.take(4) ?: ""
            val k1 = keys?.optString(n - 1)?.take(4) ?: ""
            txt.textSize = 18f
            canvas.drawText(k0, padL, height - 4f, txt)
            canvas.drawText(k1, padL + w - 34f, height - 4f, txt)
            canvas.drawText(String.format("%.1f", hi), 2f, padT + 10f, txt)
            canvas.drawText(String.format("%.1f", lo), 2f, padT + h, txt)
        }
    }

    // ───────────────────────── 小工具 ─────────────────────────

    private fun phaseColor(p: String): Int = when (p) {
        "繁荣" -> Color.parseColor("#D32F2F")
        "滞胀", "衰退" -> Color.parseColor("#F57C00")
        "萧条" -> Color.parseColor("#1976D2")
        "回升" -> Color.parseColor("#2E7D32")
        else -> Color.parseColor("#78909C")
    }

    private fun fmtSigned(v: Double) = (if (v >= 0) "+" else "") + String.format("%.2f", v)

    private fun fmtSize(b: Long) = if (b >= 1024) String.format("%.1fKB", b / 1024.0) else "${b}B"

    private fun hint(t: String): TextView = TextView(requireContext()).apply {
        text = t
        textSize = 10.5f
        setTextColor(Color.parseColor("#90A4AE"))
    }

    private fun dp(v: Int): Int = (v * resources.displayMetrics.density).toInt()

    companion object {
        fun show(fm: androidx.fragment.app.FragmentManager) {
            KondratieffFragment().show(fm, "kondratieff")
        }
    }
}
