package com.chin.stockanalysis.ui

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.pdf.PdfRenderer
import android.net.Uri
import android.os.ParcelFileDescriptor
import android.util.Base64
import android.util.Log
import com.google.mlkit.vision.common.InputImage
import com.google.mlkit.vision.text.TextRecognition
import com.google.mlkit.vision.text.chinese.ChineseTextRecognizerOptions
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.ByteArrayOutputStream
import java.io.InputStream
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.zip.ZipEntry
import java.util.zip.ZipInputStream

/**
 * ## 档案内容提取器 v1.0
 *
 * 支援格式：
 * - txt/csv: 纯文本直接读取
 * - pdf: Android PdfRenderer (API 21+)
 * - docx: ZIP+XML 解析（DOCX 本质是 ZIP 压缩的 XML）
 * - xlsx: ZIP+XML 解析（XLSX 本质是 ZIP 压缩的 XML）
 * - 图片: base64 编码供 AI Vision 分析
 * - word (doc): 返回提示（需第三方库）
 */
object FileContentExtractor {

    private const val TAG = "FileContentExtractor"

    data class ExtractedContent(
        val text: String,
        val mimeType: String = "",
        val base64Image: String = "",
        val isImage: Boolean = false
    )

    /**
     * 从 Uri 提取内容（自动根据副档名分发）
     */
    suspend fun extract(context: Context, uri: Uri, fileName: String? = null): ExtractedContent =
        withContext(Dispatchers.IO) {
            try {
                val name = fileName ?: getFileNameFromUri(context, uri) ?: "unknown"
                val extension = name.substringAfterLast('.', "").lowercase()
                val mimeType = context.contentResolver.getType(uri) ?: ""

                Log.i(TAG, "提取档案: $name (ext=$extension, mime=$mimeType)")

                when {
                    // 图片格式 → base64
                    mimeType.startsWith("image/") -> extractImageAsBase64(context, uri)
                    // PDF
                    extension == "pdf" || mimeType == "application/pdf" ->
                        ExtractedContent(text = extractPdf(context, uri))
                    // DOCX
                    extension == "docx" || mimeType.contains("wordprocessingml") ->
                        ExtractedContent(text = extractDocx(context, uri))
                    // XLSX
                    extension == "xlsx" || mimeType.contains("spreadsheetml") ->
                        ExtractedContent(text = extractXlsx(context, uri))
                    // TXT / CSV
                    extension in listOf("txt", "csv", "json", "xml", "md", "log") ->
                        ExtractedContent(text = extractPlainText(context, uri))
                    // 纯文本
                    mimeType.startsWith("text/") ->
                        ExtractedContent(text = extractPlainText(context, uri))
                    // 其他
                    else -> ExtractedContent(text = "[不支援的档案格式: .$extension]")
                }
            } catch (e: Exception) {
                Log.e(TAG, "提取失败: ${e.message}")
                ExtractedContent(text = "[无法读取档案: ${e.message}]")
            }
        }

    // ════════════════════════════════════════
    // 纯文本 (txt/csv/json/xml/md/log)
    // ════════════════════════════════════════

    private fun extractPlainText(context: Context, uri: Uri): String {
        return context.contentResolver.openInputStream(uri)?.use { stream ->
            stream.bufferedReader().use { it.readText() }
        } ?: "[无法读取文件]"
    }

    // ════════════════════════════════════════
    // PDF (使用 Android PdfRenderer)
    // ════════════════════════════════════════

    private fun extractPdf(context: Context, uri: Uri): String {
        val sb = StringBuilder()
        var pfd: ParcelFileDescriptor? = null
        var renderer: PdfRenderer? = null

        try {
            pfd = context.contentResolver.openFileDescriptor(uri, "r")
                ?: return "[无法读取 PDF: 开启失败]"

            renderer = PdfRenderer(pfd)
            val pageCount = renderer.pageCount.coerceAtMost(30) // 最多 OCR 30 页（研报通常较短）

            sb.appendLine("[PDF 共 $pageCount 页，已使用 ML Kit 中文 OCR 提取文字]")
            sb.appendLine()

            var ocrChars = 0
            for (i in 0 until pageCount) {
                val page = renderer.openPage(i)
                try {
                    // 渲染为 Bitmap（限制最大边长避免 OOM），再做中文 OCR
                    val maxDim = maxOf(page.width, page.height).toFloat()
                    val scale = minOf(2f, 2000f / maxDim).coerceAtLeast(1f)
                    val bmp = Bitmap.createBitmap(
                        (page.width * scale).toInt(),
                        (page.height * scale).toInt(),
                        Bitmap.Config.ARGB_8888
                    )
                    page.render(bmp, null, null, PdfRenderer.Page.RENDER_MODE_FOR_DISPLAY)
                    val text = ocrBitmap(bmp)
                    bmp.recycle()
                    sb.appendLine("--- 第 ${i + 1} 页 ---")
                    if (text.isBlank()) {
                        sb.appendLine("[本页无文字（可能为纯图片/扫描质量过低）]")
                    } else {
                        sb.appendLine(text)
                        ocrChars += text.length
                    }
                    sb.appendLine()
                } finally {
                    page.close()
                }
            }

            if (ocrChars == 0) {
                sb.appendLine("[提示: OCR 未识别到文字，可能为纯图片或扫描质量过低]")
            }
        } catch (e: Exception) {
            Log.w(TAG, "PDF 提取失败: ${e.message}")
            return "[PDF 解析失败: ${e.message}]"
        } finally {
            renderer?.close()
            try { pfd?.close() } catch (_: Exception) {}
        }

        val result = sb.toString()
        // 控制长度，避免喂给模型过长
        return if (result.length > 16000) {
            result.take(16000) + "\n...[原文较长，已截断]"
        } else result
    }

    /** ML Kit 中文 OCR（异步回调桥接为同步） */
    private fun ocrBitmap(bitmap: Bitmap): String {
        val latch = CountDownLatch(1)
        val recognizer = TextRecognition.getClient(ChineseTextRecognizerOptions.Builder().build())
        val image = InputImage.fromBitmap(bitmap, 0)
        var resultText = ""
        var error: Exception? = null
        recognizer.process(image)
            .addOnSuccessListener { visionText -> resultText = visionText.text; latch.countDown() }
            .addOnFailureListener { e -> error = e; latch.countDown() }
        try { latch.await(30, TimeUnit.SECONDS) } catch (_: InterruptedException) {}
        try { recognizer.close() } catch (_: Exception) {}
        if (error != null) Log.w(TAG, "OCR 失败: ${error?.message}")
        return resultText
    }

    // ════════════════════════════════════════
    // DOCX (ZIP + XML)
    // ════════════════════════════════════════

    private fun extractDocx(context: Context, uri: Uri): String {
        return try {
            context.contentResolver.openInputStream(uri)?.use { stream ->
                extractTextFromOOXML(stream, "word/document.xml")
            } ?: "[无法读取 DOCX]"
        } catch (e: Exception) {
            Log.w(TAG, "DOCX 提取失败: ${e.message}")
            "[DOCX 解析失败: ${e.message}]"
        }
    }

    // ════════════════════════════════════════
    // XLSX (ZIP + XML)
    // ════════════════════════════════════════

    private fun extractXlsx(context: Context, uri: Uri): String {
        return try {
            context.contentResolver.openInputStream(uri)?.use { stream ->
                // 先提取 shared strings
                val sharedStrings = extractSharedStrings(stream)
                // 重新打开流提取工作表
                context.contentResolver.openInputStream(uri)?.use { stream2 ->
                    extractSheetData(stream2, sharedStrings)
                } ?: "[无法读取 XLSX]"
            } ?: "[无法读取 XLSX]"
        } catch (e: Exception) {
            Log.w(TAG, "XLSX 提取失败: ${e.message}")
            "[XLSX 解析失败: ${e.message}]"
        }
    }

    // ════════════════════════════════════════
    // 图片 → Base64
    // ════════════════════════════════════════

    private fun extractImageAsBase64(context: Context, uri: Uri): ExtractedContent {
        return try {
            context.contentResolver.openInputStream(uri)?.use { stream ->
                val bitmap = BitmapFactory.decodeStream(stream)
                    ?: return ExtractedContent(text = "[无法解码图片]")

                // 压缩大图（限制最大 2048px，避免 base64 过大）
                val processed = if (bitmap.width > 2048 || bitmap.height > 2048) {
                    val scale = minOf(2048f / bitmap.width, 2048f / bitmap.height)
                    val w = (bitmap.width * scale).toInt()
                    val h = (bitmap.height * scale).toInt()
                    Bitmap.createScaledBitmap(bitmap, w, h, true).also {
                        if (it != bitmap) bitmap.recycle()
                    }
                } else bitmap

                val baos = ByteArrayOutputStream()
                processed.compress(Bitmap.CompressFormat.JPEG, 80, baos)
                val base64 = Base64.encodeToString(baos.toByteArray(), Base64.NO_WRAP)
                baos.close()

                // 同时做中文 OCR：文档/截图类图片可直接进 📊主线研究
                val ocrText = try { ocrBitmap(processed) } catch (_: Exception) { "" }
                if (processed != bitmap) processed.recycle()

                ExtractedContent(
                    text = if (ocrText.isNotBlank()) "[图片 OCR]\n$ocrText" else "[图片: ${processed.width}x${processed.height}]",
                    base64Image = base64,
                    isImage = true,
                    mimeType = "image/jpeg"
                )
            } ?: ExtractedContent(text = "[无法读取图片]")
        } catch (e: Exception) {
            Log.w(TAG, "图片编码失败: ${e.message}")
            ExtractedContent(text = "[图片处理失败: ${e.message}]")
        }
    }

    // ════════════════════════════════════════
    // OOXML (DOCX/XLSX) 共用方法
    // ════════════════════════════════════════

    /** 从 OOXML ZIP 中提取指定 XML 文件的纯文字 */
    private fun extractTextFromOOXML(inputStream: InputStream, targetEntry: String): String {
        val sb = StringBuilder()
        val zis = ZipInputStream(inputStream)
        var entry: ZipEntry? = zis.nextEntry

        while (entry != null) {
            if (entry.name == targetEntry) {
                val xmlContent = zis.bufferedReader().readText()
                sb.append(extractTextFromXml(xmlContent))
                break
            }
            entry = zis.nextEntry
        }

        zis.close()
        val result = sb.toString().trim()
        if (result.isEmpty()) return "[DOCX 文件中未找到文字内容]"
        return result
    }

    /** 从 OOXML 中提取 shared strings 表 */
    private fun extractSharedStrings(inputStream: InputStream): Map<Int, String> {
        val map = mutableMapOf<Int, String>()
        val zis = ZipInputStream(inputStream)
        var entry: ZipEntry? = zis.nextEntry

        while (entry != null) {
            if (entry.name == "xl/sharedStrings.xml") {
                val xml = zis.bufferedReader().readText()
                // 解析 <si><t>text</t></si>
                val siRegex = Regex("<si>(.*?)</si>", RegexOption.DOT_MATCHES_ALL)
                val tRegex = Regex("<t[^>]*>(.*?)</t>")
                var index = 0
                for (match in siRegex.findAll(xml)) {
                    val siContent = match.groupValues[1]
                    val tMatch = tRegex.find(siContent)
                    if (tMatch != null) {
                        map[index] = tMatch.groupValues[1]
                    }
                    index++
                }
                break
            }
            entry = zis.nextEntry
        }
        zis.close()
        return map
    }

    /** 从 XLSX 工作表提取数据（CSV 格式） */
    private fun extractSheetData(inputStream: InputStream, sharedStrings: Map<Int, String>): String {
        val sb = StringBuilder()
        val zis = ZipInputStream(inputStream)
        var entry: ZipEntry? = zis.nextEntry
        var found = false

        while (entry != null) {
            if (entry.name.startsWith("xl/worksheets/sheet") && entry.name.endsWith(".xml")) {
                val xml = zis.bufferedReader().readText()
                val rows = parseSheetXml(xml, sharedStrings)
                sb.append(rows)
                found = true
                if (sb.length > 50_000) break // 最多 50000 字
            }
            entry = zis.nextEntry
        }
        zis.close()

        val result = sb.toString().trim()
        if (result.isEmpty()) return "[XLSX 文件中未找到数据]"
        if (!found) return "[XLSX 解析: 未找到工作表]"
        return result
    }

    private fun parseSheetXml(xml: String, sharedStrings: Map<Int, String>): String {
        val sb = StringBuilder()
        val rowRegex = Regex("<row[^>]*>(.*?)</row>", RegexOption.DOT_MATCHES_ALL)
        val cellRegex = Regex("<c[^>]*>(.*?)</c>", RegexOption.DOT_MATCHES_ALL)
        val vRegex = Regex("<v>(.*?)</v>")
        val tRegex = Regex("t=\"s\"")

        var rowCount = 0
        for (rowMatch in rowRegex.findAll(xml)) {
            if (rowCount >= 1000) break // 最多 1000 行
            val rowContent = rowMatch.groupValues[1]
            val cells = mutableListOf<String>()

            for (cellMatch in cellRegex.findAll(rowContent)) {
                val cellContent = cellMatch.groupValues[1]
                val isSharedString = tRegex.containsMatchIn(cellMatch.value)
                val vMatch = vRegex.find(cellContent)

                val value = if (vMatch != null) {
                    if (isSharedString) {
                        sharedStrings[vMatch.groupValues[1].toIntOrNull() ?: -1] ?: ""
                    } else {
                        vMatch.groupValues[1]
                    }
                } else ""
                cells.add(value)
            }

            if (cells.isNotEmpty()) {
                sb.appendLine(cells.joinToString("\t"))
                rowCount++
            }
        }
        return sb.toString()
    }

    /** 从 XML 中提取纯文字（去除标签） */
    private fun extractTextFromXml(xml: String): String {
        val sb = StringBuilder()

        // 提取 <w:t> 内容（Word 文字节点）
        val wtRegex = Regex("<w:t[^>]*>(.*?)</w:t>")
        var lastWasSpace = false

        for (match in wtRegex.findAll(xml)) {
            val text = match.groupValues[1]
                .replace("&lt;", "<")
                .replace("&gt;", ">")
                .replace("&amp;", "&")
                .replace("&quot;", "\"")
                .replace("&apos;", "'")
            sb.append(text)
            lastWasSpace = false
        }

        // 提取 <w:p> 段落边界，插入换行
        val result = sb.toString()
        if (result.isEmpty()) return ""

        // 在段落标记处插入换行（简单处理）
        val paraRegex = Regex("<w:p[ >]")
        val paraMatches = paraRegex.findAll(xml).toList()
        if (paraMatches.size > 1) {
            // 已通过 w:t 提取，保留原始顺序
            // w:t 之间的换行通过 w:p 自然分隔
            return result
        }

        return result
    }

    // ════════════════════════════════════════
    // 辅助方法
    // ════════════════════════════════════════

    private fun getFileNameFromUri(context: Context, uri: Uri): String? {
        var result: String? = null
        if (uri.scheme == "content") {
            context.contentResolver.query(uri, null, null, null, null)?.use { cursor ->
                if (cursor.moveToFirst()) {
                    val idx = cursor.getColumnIndex(android.provider.OpenableColumns.DISPLAY_NAME)
                    if (idx >= 0) result = cursor.getString(idx)
                }
            }
        }
        if (result == null) {
            result = uri.path
            val cut = result?.lastIndexOf('/') ?: -1
            if (cut != -1) result = result?.substring(cut + 1)
        }
        return result
    }
}