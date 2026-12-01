package com.chin.stockanalysis.config

import android.content.Context
import androidx.appcompat.app.AppCompatDelegate

/**
 * 夜间模式管理器：跟随系统 / 浅色 / 深色。
 * 持久化到 SharedPreferences，App 启动时应用。
 */
object NightModeManager {

    private const val PREFS = "night_mode_prefs"
    private const val KEY_MODE = "night_mode"

    /** 跟随系统 */
    const val MODE_FOLLOW_SYSTEM = 0
    /** 浅色 */
    const val MODE_LIGHT = 1
    /** 深色 */
    const val MODE_DARK = 2

    fun getMode(context: Context): Int =
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getInt(KEY_MODE, MODE_FOLLOW_SYSTEM)

    fun setMode(context: Context, mode: Int) {
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            .edit().putInt(KEY_MODE, mode).apply()
        apply(mode)
    }

    /** 应用到全局（App 启动时调用） */
    fun apply(context: Context) {
        apply(getMode(context))
    }

    private fun apply(mode: Int) {
        val nightMode = when (mode) {
            MODE_LIGHT -> AppCompatDelegate.MODE_NIGHT_NO
            MODE_DARK -> AppCompatDelegate.MODE_NIGHT_YES
            else -> AppCompatDelegate.MODE_NIGHT_FOLLOW_SYSTEM
        }
        AppCompatDelegate.setDefaultNightMode(nightMode)
    }

    fun modeName(mode: Int): String = when (mode) {
        MODE_LIGHT -> "浅色"
        MODE_DARK -> "深色"
        else -> "跟随系统"
    }
}
