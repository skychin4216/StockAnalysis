package com.chin.stockanalysis.ui

import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import androidx.fragment.app.DialogFragment
import androidx.fragment.app.FragmentActivity

/**
 * ## AI 对话弹窗宿主（2026-12-17）
 *
 * 对话从底栏移除后，改为**全屏弹窗**承载现有 [ChatTabFragment]（2098 行能力完整保留：
 * 流式/TTS/会话历史/ChatAdapter 全部复用，零重写）。
 *
 * 调用统一走 [AiChatLauncher.open(context, prompt)]：
 *   - 详情页「💬 向AI追问」带股票上下文弹窗；
 *   - 新闻详情/策略结果/量化选股/系统分享等外部问AI入口。
 *
 * 与 [AgentHostDialog]（弹的是智能体模块 AgentTabFragment）不同：这里弹的是**主对话 UI**。
 */
class AiChatHostDialog : DialogFragment() {

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setStyle(STYLE_NO_TITLE, 0)
    }

    override fun onCreateView(
        inflater: LayoutInflater,
        container: ViewGroup?,
        savedInstanceState: Bundle?
    ): View = FrameLayout(requireContext()).apply { id = View.generateViewId() }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        super.onViewCreated(view, savedInstanceState)
        if (childFragmentManager.findFragmentById(view.id) == null) {
            val f = ChatTabFragment()
            val prompt = arguments?.getString(ARG_INITIAL_PROMPT).orEmpty()
            if (prompt.isNotBlank()) {
                f.arguments = Bundle().apply { putString(ARG_INITIAL_PROMPT, prompt) }
            }
            childFragmentManager.beginTransaction().replace(view.id, f).commit()
        }
    }

    override fun onStart() {
        super.onStart()
        dialog?.window?.setLayout(
            ViewGroup.LayoutParams.MATCH_PARENT,
            ViewGroup.LayoutParams.MATCH_PARENT
        )
    }

    companion object {
        const val ARG_INITIAL_PROMPT = "initial_prompt"

        fun newInstance(prompt: String): AiChatHostDialog {
            val d = AiChatHostDialog()
            d.arguments = Bundle().apply { putString(ARG_INITIAL_PROMPT, prompt) }
            return d
        }
    }
}

/** 统一弹窗入口（所有"问AI"调用点只需这一行，不感知宿主是 Tab 还是 Dialog）。 */
object AiChatLauncher {
    @JvmStatic
    fun open(activity: FragmentActivity, prompt: String) {
        val host = activity.supportFragmentManager.findFragmentByTag("ai_chat_host")
        if (host is AiChatHostDialog && host.isAdded) host.dismissAllowingStateLoss()
        AiChatHostDialog.newInstance(prompt)
            .show(activity.supportFragmentManager, "ai_chat_host")
    }
}
