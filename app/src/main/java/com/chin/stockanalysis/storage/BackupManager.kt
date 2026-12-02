package com.chin.stockanalysis.storage

import android.content.Context
import android.content.Intent
import android.content.SharedPreferences
import android.net.Uri
import android.os.Environment
import android.provider.DocumentsContract
import android.util.Log
import androidx.documentfile.provider.DocumentFile
import java.io.File
import java.io.FileInputStream
import java.io.FileOutputStream
import java.text.SimpleDateFormat
import java.util.*
import kotlinx.coroutines.*
import org.json.JSONObject
import android.os.Build
import android.provider.MediaStore
import android.content.ContentValues
import android.content.ContentUris

/**
 * ## SAF 数据库备份/恢复管理器
 *
 * 解决卸载重装后 Room 数据库丢失的问题：
 * - 首次使用 → 引导用户选择备份文件夹（/Documents/StockAnalysis）
 * - App 启动 → 检测内部 DB 为空时自动从 SAF 恢复
 * - 手动备份 → 数据中心菜单调用 backupNow()
 * - 自动备份 → App 进入后台时触发
 */
object BackupManager {

    private const val TAG = "BackupManager"
    private const val PREFS_NAME = "backup_prefs"
    private const val KEY_BACKUP_URI = "backup_uri"
    private const val KEY_LAST_BACKUP = "last_backup_time"
    private const val BACKUP_FOLDER_NAME = "StockAnalysis"
    private const val DB_NAME = "stock_analysis.db"

    /** 需额外备份的 SharedPreferences（持仓账户列表 + 总资金）；其余 SP 不备份 */
    private val SP_NAMES = listOf("holding_accounts", "holding_account_capital")

    /** 后台异步触发一次完整备份（DB + 持仓 SP），不阻塞调用方 */
    fun scheduleBackup(context: Context) {
        CoroutineScope(Dispatchers.IO).launch { backupNow(context) }
    }

    private var backupUri: Uri? = null
    private var prefs: SharedPreferences? = null

    /**
     * 初始化：检查是否已选择备份文件夹，启动后检查是否需要恢复
     */
    fun initialize(activity: android.app.Activity, onNeedSetup: () -> Unit, onRestored: () -> Unit) {
        prefs = activity.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
        val uriString = prefs?.getString(KEY_BACKUP_URI, null)
        backupUri = if (uriString != null) Uri.parse(uriString) else null

        val internalDb = getInternalDbFile(activity)
        val isEmpty = !internalDb.exists() || internalDb.length() < 1024
        if (isEmpty) {
            Log.i(TAG, "🔔 内部DB为空，尝试自动恢复...")
            // 优先从本机镜像自动恢复（无需授权，卸载后仍可读取，命中即静默恢复）
            if (restoreFromMirror(activity)) {
                Log.i(TAG, "✅ 自动从本机镜像恢复成功")
                onRestored(); return
            }
            // 其次尝试之前选择的 SAF 备份目录（需仍有授权）
            if (backupUri != null && restoreFromBackup(activity)) {
                Log.i(TAG, "✅ 从已选备份目录恢复成功")
                onRestored(); return
            }
            if (backupUri == null) {
                Log.i(TAG, "🔔 首次使用，需要选择备份文件夹")
                onNeedSetup()
            } else {
                Log.w(TAG, "⚠️ 备份中没有数据，需重新导入")
            }
            return
        }
        Log.i(TAG, "✅ 内部DB正常，跳过恢复 (${internalDb.length()/1024}KB)")
    }

    /**
     * 打开系统文件夹选择器，让用户选择备份目录
     */
    fun openFolderPicker(activity: android.app.Activity, requestCode: Int) {
        val intent = Intent(Intent.ACTION_OPEN_DOCUMENT_TREE).apply {
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or
                     Intent.FLAG_GRANT_WRITE_URI_PERMISSION)
            // 尝试定位到 /Documents 目录
            putExtra(DocumentsContract.EXTRA_INITIAL_URI,
                DocumentsContract.buildDocumentUri(
                    "com.android.externalstorage.documents",
                    "primary:Documents"
                ))
        }
        activity.startActivityForResult(intent, requestCode)
    }

    /**
     * 处理文件夹选择结果
     */
    fun onFolderSelected(context: Context, uri: Uri) {
        // 永久保存权限
        context.contentResolver.takePersistableUriPermission(
            uri,
            Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION
        )
        backupUri = uri
        prefs?.edit()?.putString(KEY_BACKUP_URI, uri.toString())?.apply()
        Log.i(TAG, "✅ 备份文件夹已设置: $uri")
    }

    /**
     * 立即备份（SAF 文件夹 + 本机镜像双写）。
     * 本机镜像写入 Downloads/StockAnalysis（按包名归属 App，卸载后仍可被自动恢复），
     * 即使未设置 SAF 文件夹也会执行，确保重装后可自动找回。
     */
    fun backupNow(context: Context): Boolean {
        // 1) 镜像备份到下载目录（无需授权，卸载后仍可自动恢复）
        var ok = false
        try { ok = backupMirror(context) } catch (e: Exception) { Log.w(TAG, "镜像备份异常: ${e.message}") }

        // 2) SAF 备份（用户选择的目录，可空）
        if (backupUri == null) {
            if (!ok) Log.w(TAG, "⚠️ 未设置 SAF 备份文件夹，且无本机镜像")
            return ok
        }
        val safOk = try {
            val internalDb = getInternalDbFile(context)
            if (!internalDb.exists()) { Log.w(TAG, "⚠️ 内部DB不存在，跳过 SAF 备份"); false }
            else {
                val rootDoc = DocumentFile.fromTreeUri(context, backupUri!!) ?: null
                val backupDir = rootDoc?.findFile(BACKUP_FOLDER_NAME) ?: rootDoc?.createDirectory(BACKUP_FOLDER_NAME)
                if (backupDir == null) { Log.w(TAG, "⚠️ 无法定位/创建 SAF 备份目录"); false }
                else {
                    val dbFiles = listOf(internalDb, File(internalDb.parent, "$DB_NAME-wal"), File(internalDb.parent, "$DB_NAME-shm"))
                    var copied = 0
                    for (file in dbFiles) {
                        if (!file.exists()) continue
                        backupDir.findFile(file.name)?.delete()
                        val newFile = backupDir.createFile("application/octet-stream", file.name) ?: continue
                        context.contentResolver.openOutputStream(newFile.uri)?.use { output ->
                            FileInputStream(file).use { input -> input.copyTo(output) }
                        }
                        copied++
                    }
                    prefs?.edit()?.putString(KEY_LAST_BACKUP,
                        SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.getDefault()).format(Date()))?.apply()
                    exportSharedPreferences(context, backupDir)
                    Log.i(TAG, "✅ SAF 备份完成: ${copied}个文件 (${internalDb.length()/1024}KB)")
                    true
                }
            }
        } catch (e: Exception) { Log.e(TAG, "❌ SAF 备份失败: ${e.message}"); false }
        return ok || safOk
    }

    /**
     * 从 SAF 备份恢复数据库到内部存储
     */
    private fun restoreFromBackup(context: Context): Boolean {
        if (backupUri == null) return false

        return try {
            val rootDoc = DocumentFile.fromTreeUri(context, backupUri!!) ?: return false
            val backupDir = rootDoc.findFile(BACKUP_FOLDER_NAME) ?: return false

            val dbFile = backupDir.findFile(DB_NAME) ?: return false
            val internalDb = getInternalDbFile(context)

            // 复制主 DB 文件
            internalDb.parentFile?.mkdirs()
            context.contentResolver.openInputStream(dbFile.uri)?.use { input ->
                FileOutputStream(internalDb).use { output ->
                    input.copyTo(output)
                }
            }

            // 恢复 WAL 和 SHM 文件（如果存在）
            listOf("$DB_NAME-wal", "$DB_NAME-shm").forEach { name ->
                val backupFile = backupDir.findFile(name) ?: return@forEach
                val targetFile = File(internalDb.parent, name)
                context.contentResolver.openInputStream(backupFile.uri)?.use { input ->
                    FileOutputStream(targetFile).use { output ->
                        input.copyTo(output)
                    }
                }
            }

            // 恢复持仓账户 SharedPreferences（账户列表 + 总资金）
            importSharedPreferences(context, backupDir)

            // 删除旧的 Room 实例缓存，强制重新打开
            com.chin.stockanalysis.stock.database.StockDatabase.clearInstance()

            Log.i(TAG, "✅ 恢复完成: ${internalDb.length()/1024}KB")
            true
        } catch (e: Exception) {
            Log.e(TAG, "❌ 恢复失败: ${e.message}")
            false
        }
    }

    /** 把持仓相关 SharedPreferences 导出为 JSON 存入 SAF 备份目录 */
    private fun exportSharedPreferences(context: Context, backupDir: DocumentFile) {
        for (name in SP_NAMES) {
            val sp = context.getSharedPreferences(name, Context.MODE_PRIVATE)
            if (sp.all.isEmpty()) continue
            val j = JSONObject()
            sp.all.forEach { (k, v) -> j.put(k, v) }
            backupDir.findFile("sp_$name.json")?.delete()
            val nf = backupDir.createFile("application/json", "sp_$name.json") ?: continue
            context.contentResolver.openOutputStream(nf.uri)?.use { os ->
                os.write(j.toString().toByteArray())
            }
        }
    }

    /** 从 SAF 备份目录恢复持仓 SharedPreferences */
    private fun importSharedPreferences(context: Context, backupDir: DocumentFile) {
        for (name in SP_NAMES) {
            val f = backupDir.findFile("sp_$name.json") ?: continue
            val text = context.contentResolver.openInputStream(f.uri)?.use { it.bufferedReader().readText() } ?: continue
            if (text.isBlank()) continue
            val j = JSONObject(text)
            val sp = context.getSharedPreferences(name, Context.MODE_PRIVATE).edit()
            val it = j.keys()
            while (it.hasNext()) {
                val k = it.next()
                when (val v = j.opt(k)) {
                    is Boolean -> sp.putBoolean(k, v)
                    is Int -> sp.putInt(k, v)
                    is Long -> sp.putLong(k, v)
                    is Float -> sp.putFloat(k, v)
                    is Double -> sp.putFloat(k, v.toFloat())
                    is String -> sp.putString(k, v)
                }
            }
            sp.apply()
        }
    }

    // ───────────────────────────────────────────────────────────
    // 本机镜像备份：写入 Downloads/StockAnalysis（MediaStore，按包名归属 App，
    // 卸载后同包名仍可读，无需重新授权）。重装首次打开即自动恢复，找不到再询问。
    // ───────────────────────────────────────────────────────────
    private fun mirrorDir(): String = "${Environment.DIRECTORY_DOWNLOADS}/StockAnalysis"

    /**
     * 2026-12-02：镜像文件用独立别名写。
     * 原因：Download/StockAnalysis 下的 `stock_analysis.db` 等**基础名文件是外部 push 的**
     * （MediaStore owner_package_name=NULL），App 无权删除；若继续用原名 insert，
     * MediaStore 只能不断生成 `(1)…(31)` 副本，超过上限就 "Failed to build unique file"，
     * 镜像备份从此永久失败。改用 `_mirror` 后缀后名字唯一且由 App 自己拥有，
     * 下次备份即可正常覆盖。
     */
    private fun mirrorAlias(name: String): String = when {
        name.endsWith(".db-wal") -> name.removeSuffix(".db-wal") + "_mirror.db-wal"
        name.endsWith(".db-shm") -> name.removeSuffix(".db-shm") + "_mirror.db-shm"
        name.endsWith(".db") -> name.removeSuffix(".db") + "_mirror.db"
        name.endsWith(".json") -> name.removeSuffix(".json") + "_mirror.json"
        else -> name + "_mirror"
    }

    // ── 镜像读写改为**流式**（2026-11-12 修 OOM）：原先 backupMirror 用 f.readBytes()
    // 把整个 DB（可达 200MB+）一次性读进内存 → onStop 触发时直接 OutOfMemoryError 崩。
    // 改为 FileInputStream → MediaStore/文件 的流式 copy，恒定小块内存占用；restore 同理。
    private fun openMirrorOutputStream(context: Context, name: String): java.io.OutputStream? =
        if (Build.VERSION.SDK_INT >= 29) openMirrorOutApi29(context, name) else openMirrorOutLegacy(name)

    @androidx.annotation.RequiresApi(29)
    private fun openMirrorOutApi29(context: Context, name: String): java.io.OutputStream? {
        val resolver = context.contentResolver
        val coll = MediaStore.Downloads.EXTERNAL_CONTENT_URI
        // 2026-12-02：MediaStore 的 RELATIVE_PATH 实际存的是带结尾 / 的 "Download/StockAnalysis/"，
        // 原来只用不带 / 的 mirrorDir() 做等值匹配 → 删不到旧行 → insert 触发
        // "Failed to build unique file"，镜像备份从此一直失败。两种写法都匹配。
        val dir = mirrorDir()
        val dirSlash = if (dir.endsWith("/")) dir else "$dir/"
        val fname = mirrorAlias(name)
        val sel = "(${MediaStore.Downloads.RELATIVE_PATH}=? OR ${MediaStore.Downloads.RELATIVE_PATH}=?)" +
            " AND ${MediaStore.Downloads.DISPLAY_NAME}=?"
        val selArgs = arrayOf(dir, dirSlash, fname)
        resolver.query(coll, arrayOf(MediaStore.Downloads._ID), sel, selArgs, null)?.use { c ->
            while (c.moveToNext()) resolver.delete(ContentUris.withAppendedId(coll, c.getLong(0)), null, null)
        }
        val cv = ContentValues().apply {
            put(MediaStore.Downloads.DISPLAY_NAME, fname)
            put(MediaStore.Downloads.RELATIVE_PATH, dirSlash)
            put(MediaStore.Downloads.MIME_TYPE, "application/octet-stream")
        }
        val uri = resolver.insert(coll, cv) ?: return null
        return resolver.openOutputStream(uri)
    }

    private fun openMirrorOutLegacy(name: String): java.io.OutputStream? {
        val dir = java.io.File(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS), "StockAnalysis")
        if (!dir.exists()) dir.mkdirs()
        return try { java.io.FileOutputStream(java.io.File(dir, name)) } catch (e: Exception) { null }
    }

    private fun openMirrorInputStream(context: Context, name: String): java.io.InputStream? =
        if (Build.VERSION.SDK_INT >= 29) openMirrorInApi29(context, name) else openMirrorInLegacy(name)

    @androidx.annotation.RequiresApi(29)
    private fun openMirrorInApi29(context: Context, name: String): java.io.InputStream? {
        val resolver = context.contentResolver
        val coll = MediaStore.Downloads.EXTERNAL_CONTENT_URI
        val dir = mirrorDir()
        val dirSlash = if (dir.endsWith("/")) dir else "$dir/"
        val sel = "(${MediaStore.Downloads.RELATIVE_PATH}=? OR ${MediaStore.Downloads.RELATIVE_PATH}=?)" +
            " AND ${MediaStore.Downloads.DISPLAY_NAME}=?"

        fun findId(display: String): Long? {
            var id: Long? = null
            runCatching {
                resolver.query(coll, arrayOf(MediaStore.Downloads._ID), sel,
                    arrayOf(dir, dirSlash, display), null)?.use { c ->
                    if (c.moveToFirst()) id = c.getLong(0)
                }
            }
            return id
        }

        // 新名优先；旧版本写的是原名，保留回退（升级用户仍可恢复）
        val id = findId(mirrorAlias(name)) ?: findId(name) ?: return null
        return runCatching {
            resolver.openInputStream(ContentUris.withAppendedId(coll, id))
        }.getOrNull()
    }

    private fun openMirrorInLegacy(name: String): java.io.InputStream? {
        val f = java.io.File(java.io.File(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS), "StockAnalysis"), name)
        return if (f.exists()) java.io.FileInputStream(f) else null
    }

    /**
     * 清理历史遗留的自动改名副本（`xxx (1).db` 等）。这些行由 App 自己创建、可删除；
     * 外部 push 的基础名文件（owner=NULL）删不掉，跳过即可。
     */
    @androidx.annotation.RequiresApi(29)
    private fun cleanupMirrorDupes(context: Context) {
        val resolver = context.contentResolver
        val coll = MediaStore.Downloads.EXTERNAL_CONTENT_URI
        val dir = mirrorDir()
        val dirSlash = if (dir.endsWith("/")) dir else "$dir/"
        val sel = "(${MediaStore.Downloads.RELATIVE_PATH}=? OR ${MediaStore.Downloads.RELATIVE_PATH}=?)"
        runCatching {
            resolver.query(coll, arrayOf(MediaStore.Downloads._ID, MediaStore.Downloads.DISPLAY_NAME),
                sel, arrayOf(dir, dirSlash), null)?.use { c ->
                while (c.moveToNext()) {
                    val nm = c.getString(1) ?: ""
                    if (nm.contains(" (")) {
                        runCatching {
                            resolver.delete(ContentUris.withAppendedId(coll, c.getLong(0)), null, null)
                        }
                    }
                }
            }
        }
    }

    private fun backupMirror(context: Context): Boolean {
        if (Build.VERSION.SDK_INT >= 29) cleanupMirrorDupes(context)
        val db = getInternalDbFile(context)
        val files = listOf(db, File(db.parent, "$DB_NAME-wal"), File(db.parent, "$DB_NAME-shm"))
        var ok = true
        for (f in files) {
            if (!f.exists()) continue
            val copied = try {
                java.io.FileInputStream(f).use { input ->
                    openMirrorOutputStream(context, f.name)?.use { out -> input.copyTo(out); true } ?: false
                }
            } catch (e: Exception) { Log.w(TAG, "镜像写失败 ${f.name}: ${e.message}"); false }
            ok = ok && copied
        }
        for (name in SP_NAMES) {
            val sp = context.getSharedPreferences(name, Context.MODE_PRIVATE)
            if (sp.all.isEmpty()) continue
            val j = JSONObject(); sp.all.forEach { (k, v) -> j.put(k, v) }
            ok = writeMirrorFile(context, "sp_$name.json", j.toString().toByteArray()) && ok
        }
        Log.i(TAG, "📦 本机镜像备份" + (if (ok) "完成" else "部分失败") + " -> " + mirrorDir())
        return ok
    }

    private fun restoreFromMirror(context: Context): Boolean {
        val db = getInternalDbFile(context)
        db.parentFile?.mkdirs()
        if (!restoreMirrorFile(context, DB_NAME, db)) return false
        for (name in listOf("$DB_NAME-wal", "$DB_NAME-shm")) {
            restoreMirrorFile(context, name, File(db.parent, name))
        }
        for (spName in SP_NAMES) {
            val ins = openMirrorInputStream(context, "sp_$spName.json") ?: continue
            val text = try { ins.bufferedReader().readText() } catch (e: Exception) { "" } finally { ins.close() }
            if (text.isBlank()) continue
            try {
                val j = JSONObject(text)
                val sp = context.getSharedPreferences(spName, Context.MODE_PRIVATE).edit()
                val it = j.keys()
                while (it.hasNext()) {
                    val k = it.next()
                    when (val v = j.opt(k)) {
                        is Boolean -> sp.putBoolean(k, v)
                        is Int -> sp.putInt(k, v)
                        is Long -> sp.putLong(k, v)
                        is Float -> sp.putFloat(k, v)
                        is Double -> sp.putFloat(k, v.toFloat())
                        is String -> sp.putString(k, v)
                    }
                }
                sp.apply()
            } catch (e: Exception) { Log.w(TAG, "镜像恢复 SP $spName 失败: ${e.message}") }
        }
        com.chin.stockanalysis.stock.database.StockDatabase.clearInstance()
        Log.i(TAG, "✅ 从本机镜像恢复完成")
        return true
    }

    private fun restoreMirrorFile(context: Context, name: String, target: File): Boolean {
        val ins = openMirrorInputStream(context, name) ?: return false
        return try {
            java.io.FileOutputStream(target).use { out -> ins.copyTo(out) }
            true
        } catch (e: Exception) { Log.e(TAG, "镜像恢复 $name 失败: ${e.message}"); false }
        finally { ins.close() }
    }

    private fun writeMirrorFile(context: Context, name: String, bytes: ByteArray): Boolean =
        if (Build.VERSION.SDK_INT >= 29) writeMirrorFileApi29(context, name, bytes) else writeMirrorFileLegacy(name, bytes)

    private fun readMirrorFile(context: Context, name: String): ByteArray? =
        if (Build.VERSION.SDK_INT >= 29) readMirrorFileApi29(context, name) else readMirrorFileLegacy(name)

    @androidx.annotation.RequiresApi(29)
    private fun writeMirrorFileApi29(context: Context, name: String, bytes: ByteArray): Boolean {
        val resolver = context.contentResolver
        val coll = MediaStore.Downloads.EXTERNAL_CONTENT_URI
        val sel = "${MediaStore.Downloads.RELATIVE_PATH}=? AND ${MediaStore.Downloads.DISPLAY_NAME}=?"
        val selArgs = arrayOf(mirrorDir(), name)
        return try {
            resolver.query(coll, arrayOf(MediaStore.Downloads._ID), sel, selArgs, null)?.use { c ->
                while (c.moveToNext()) resolver.delete(ContentUris.withAppendedId(coll, c.getLong(0)), null, null)
            }
            val cv = ContentValues().apply {
                put(MediaStore.Downloads.DISPLAY_NAME, name)
                put(MediaStore.Downloads.RELATIVE_PATH, mirrorDir())
                put(MediaStore.Downloads.MIME_TYPE, "application/octet-stream")
            }
            val uri = resolver.insert(coll, cv) ?: return false
            resolver.openOutputStream(uri)?.use { it.write(bytes) }
            true
        } catch (e: Exception) { Log.w(TAG, "镜像写失败 $name: ${e.message}"); false }
    }

    @androidx.annotation.RequiresApi(29)
    private fun readMirrorFileApi29(context: Context, name: String): ByteArray? {
        val resolver = context.contentResolver
        val coll = MediaStore.Downloads.EXTERNAL_CONTENT_URI
        val sel = "${MediaStore.Downloads.RELATIVE_PATH}=? AND ${MediaStore.Downloads.DISPLAY_NAME}=?"
        val selArgs = arrayOf(mirrorDir(), name)
        return try {
            resolver.query(coll, arrayOf(MediaStore.Downloads._ID), sel, selArgs, null)?.use { c ->
                if (c.moveToFirst()) {
                    val uri = ContentUris.withAppendedId(coll, c.getLong(0))
                    resolver.openInputStream(uri)?.use { it.readBytes() }
                } else null
            }
        } catch (e: Exception) { Log.w(TAG, "镜像读失败 $name: ${e.message}"); null }
    }

    private fun writeMirrorFileLegacy(name: String, bytes: ByteArray): Boolean {
        val dir = java.io.File(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS), "StockAnalysis")
        if (!dir.exists()) dir.mkdirs()
        return try { java.io.FileOutputStream(java.io.File(dir, name)).use { it.write(bytes) }; true }
        catch (e: Exception) { Log.w(TAG, "镜像写(legacy)失败 $name: ${e.message}"); false }
    }

    private fun readMirrorFileLegacy(name: String): ByteArray? {
        val f = java.io.File(java.io.File(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS), "StockAnalysis"), name)
        return try { if (f.exists()) f.readBytes() else null } catch (e: Exception) { null }
    }

    /**
     * 获取内部存储的数据库文件路径
     */
    private fun getInternalDbFile(context: Context): File {
        return context.getDatabasePath(DB_NAME)
    }

    /**
     * 获取上次备份时间
     */
    fun getLastBackupTime(): String {
        return prefs?.getString(KEY_LAST_BACKUP, "从未备份") ?: "从未备份"
    }

    /**
     * 是否已设置备份文件夹
     */
    fun isSetup(): Boolean = backupUri != null
}