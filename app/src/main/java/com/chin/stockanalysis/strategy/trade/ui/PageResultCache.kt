package com.chin.stockanalysis.strategy.trade.ui

/**
 * 2026-12-13 用户口径：页面「先显示上次结果，用力下拉才重算」。
 *
 * 只解决**进程内**首屏：切页时宿主会 remove 旧 Fragment 再新建（AmbushFragment.select），
 * 实例字段随之丢失 → 每次进页都全池重算 5~20 秒。把上次算好的结果放这里，
 * 新实例进页先渲染它，用户下拉时才重算。
 *
 * 刻意不做磁盘序列化：抄底/雷达的行结构字段多且带索引引用，
 * 落 JSON 再还原容易与渲染逻辑走形（apk-ui-style 同款教训）。
 */
object PageResultCache {
    private val map = java.util.concurrent.ConcurrentHashMap<String, Any>()

    fun put(key: String, value: Any) { map[key] = value }

    @Suppress("UNCHECKED_CAST")
    fun <T> get(key: String): T? = map[key] as? T

    fun has(key: String): Boolean = map.containsKey(key)

    fun drop(key: String) { map.remove(key) }
}
