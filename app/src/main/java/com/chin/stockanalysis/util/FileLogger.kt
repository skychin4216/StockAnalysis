package com.chin.stockanalysis.util

import android.content.Context
import android.util.Log
import java.io.File
import java.io.FileWriter
import java.io.BufferedWriter
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.atomic.AtomicBoolean

/**
 * ## logcat 自动落盘
 *
 * 进程启动后后台线程持续执行 `logcat -v time --pid=<pid>`，按天写入
 * `filesDir/logs/log_yyyyMMdd.txt`。
 *
 * 特性：
 * - 每次进程启动时删除上一次运行留下的全部日志，日志目录只保留本次运行记录
 * - 当日日志由 [readTodayLog] 读取，供「上传今日数据」时随数据包同步到 COS
 * - 所有方法线程安全，多次调用 [start] 幂等
 */
object FileLogger {

    private const val TAG = "FileLogger"
    private const val LOG_DIR = "logs"
    /** 上传日志上限（超过则只读尾部，防止整文件 readText 导致 OOM）。 */
    private const val MAX_UPLOAD_BYTES = 3 * 1024 * 1024
    /** 单行上限：logcat 偶发超长行会让 readLine() 一次分配巨大 String。 */
    private const val MAX_LOG_LINE_CHARS = 4096
    /** 单日落盘上限：长跑进程日志可涨到数百 MB，到顶就停止当日落盘。 */
    private const val MAX_LOG_FILE_BYTES = 32L * 1024 * 1024

    private val started = AtomicBoolean(false)
    @Volatile private var logDir: File? = null
    // SimpleDateFormat 非线程安全且原实现每日志行 new Date()+format，高日志量下
    // 每秒数千次短命分配把堆顶满（2026-12-05/07 dumpstate: FileLogger OOM FATAL）。
    @Volatile private var stampCache: String = ""
    @Volatile private var stampCacheAtMs = 0L

    /** 启动后台日志捕获（幂等，可在 MainActivity / Application 调用）。 */
    fun start(context: Context) {
        if (!started.compareAndSet(false, true)) return
        val dir = File(context.filesDir, LOG_DIR).apply { mkdirs() }
        logDir = dir
        cleanupOldLogs(dir)
        Thread({
            captureLoop(dir)
        }, "file-logger").apply {
            isDaemon = true
            start()
        }
        Log.i(TAG, "FileLogger started -> ${dir.absolutePath}")
    }

    /**
     * 读取当日日志文本（无当日文件时返回空串）。
     *
     * 安全保护：日志文件可能高达数百 MB（logcat 全量落盘），直接 readText 会整文件
     * 读入内存导致 OOM（曾在上传 COS 时 FATAL）。因此超过 [MAX_UPLOAD_BYTES] 时
     * 仅从文件尾部流式读取，并丢弃可能被截断的半行，保证上传包小而稳。
     */
    fun readTodayLog(): String {
        val dir = logDir ?: return ""
        val f = todayFile(dir)
        return try {
            if (!f.exists()) ""
            else if (f.length() <= MAX_UPLOAD_BYTES) f.readText()
            else {
                val sb = StringBuilder(MAX_UPLOAD_BYTES + 64)
                sb.append("…[日志过大 ${f.length() / (1024 * 1024)}MB，已截断，仅保留尾部]\n")
                val skip = f.length() - MAX_UPLOAD_BYTES
                f.inputStream().use { ins ->
                    ins.skip(skip)
                    // 丢弃可能被截断的半个多字节字符，定位到下一行行首再开始读
                    var b: Int
                    while (ins.read().also { b = it } != -1 && b != '\n'.code) { }
                    val tail = ins.readBytes()
                    sb.append(String(tail, Charsets.UTF_8))
                }
                sb.toString()
            }
        } catch (e: Exception) {
            Log.w(TAG, "readTodayLog: ${e.message}")
            ""
        }
    }

    /** 追加一行到当日日志（供广播命令等非 logcat 来源写入）。 */
    @Synchronized
    fun append(line: String) {
        val dir = logDir ?: return
        try {
            val f = File(dir, "log_${todayStamp()}.txt")
            f.appendText(line + "\n", Charsets.UTF_8)
        } catch (e: Exception) {
            Log.w(TAG, "append: ${e.message}")
        }
    }

    /** 落盘线程专用行缓冲：定长复用，避免每行重新分配 String/CharArray。 */
    private val lineChars = CharArray(MAX_LOG_LINE_CHARS + 16)

    /**
     * 有界读一行：最多保留 [MAX_LOG_LINE_CHARS] 字符，超长部分丢弃并打标记，
     * 返回有效字符数；流结束且无内容返回 -1。
     */
    private fun readBoundedLine(reader: java.io.BufferedReader): Int {
        var n = 0
        var truncated = false
        while (true) {
            val c = reader.read()
            if (c == -1) return if (n == 0) -1 else n
            if (c == '\n'.code) break
            if (n < MAX_LOG_LINE_CHARS) lineChars[n++] = c.toChar() else truncated = true
        }
        if (truncated) {
            val mark = "[TRUNC]"
            var i = 0
            while (i < mark.length && n < lineChars.size) lineChars[n++] = mark[i++]
        }
        return n
    }

    private fun captureLoop(dir: File) {
        var writer: BufferedWriter? = null
        try {
            val pid = android.os.Process.myPid()
            val proc = Runtime.getRuntime().exec(arrayOf("logcat", "-v", "time", "--pid=$pid"))
            val reader = proc.inputStream.bufferedReader(Charsets.UTF_8)
            var currentDate = todayStamp()
            writer = openWriter(dir, currentDate)
            var lineCount = 0
            while (true) {
                val n = readBoundedLine(reader)
                if (n < 0) break
                val date = todayStamp()
                if (date != currentDate) {
                    writer?.flush()
                    writer?.close()
                    currentDate = date
                    writer = openWriter(dir, currentDate)
                    lineCount = 0
                }
                writer?.write(lineChars, 0, n)
                writer?.write('\n'.code)
                lineCount++
                // 每 200 行刷盘 + 查体积，避免进程被杀时丢日志 / 单日无限增长
                if (lineCount % 200 == 0) {
                    writer?.flush()
                    if (File(dir, "log_$currentDate.txt").length() > MAX_LOG_FILE_BYTES) {
                        Log.w(TAG, "当日日志超过 ${MAX_LOG_FILE_BYTES / (1024 * 1024)}MB，停止落盘")
                        break
                    }
                }
            }
        } catch (t: Throwable) {
            // OutOfMemoryError 是 Error 不是 Exception；日志落盘失败绝不能杀掉主进程。
            // 这里只打固定短串，避免 OOM 状态下再分配字符串/堆栈导致二次抛出。
            try { Log.w(TAG, "captureLoop stopped, logging disabled") } catch (_: Throwable) {}
        } finally {
            try { writer?.flush(); writer?.close() } catch (_: Throwable) {}
        }
    }

    private fun openWriter(dir: File, date: String): BufferedWriter =
        BufferedWriter(FileWriter(File(dir, "log_$date.txt"), true), 64 * 1024)

    private fun todayFile(dir: File): File = File(dir, "log_${todayStamp()}.txt")

    /** 启动时清理上一次运行留下的日志（每次启动日志目录从零开始）。 */
    private fun cleanupOldLogs(dir: File) {
        try {
            dir.listFiles()?.forEach { f ->
                if (f.isFile) f.delete()
            }
        } catch (e: Exception) {
            Log.w(TAG, "cleanupOldLogs: ${e.message}")
        }
    }

    /** 日期戳缓存 1s：跨线程安全（SimpleDateFormat 非线程安全），且消除每行分配。 */
    @Synchronized
    private fun todayStamp(): String {
        val now = System.currentTimeMillis()
        if (stampCache.isEmpty() || now < stampCacheAtMs || now - stampCacheAtMs >= 1000L) {
            stampCache = SimpleDateFormat("yyyyMMdd", Locale.CHINA).format(Date(now))
            stampCacheAtMs = now
        }
        return stampCache
    }
}
