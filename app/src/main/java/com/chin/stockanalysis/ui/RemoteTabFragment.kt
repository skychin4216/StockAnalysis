package com.chin.stockanalysis.ui

import android.graphics.Color
import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import androidx.fragment.app.Fragment
import com.chin.stockanalysis.strategy.trade.RemoteControlPanel

/**
 * ## 底部 Tab「远程」：远程控制面板（2026-09-26 用户需求 ②）
 *
 * 用户希望把「远程控制」放在**「对话」与「智能体」之间**，这样可以一键切过去
 * 直接跟 CodeBuddy 说话（原来要先进对话页再点「📡 远程」按钮开全屏对话框）。
 *
 * 实现：直接复用现有 [RemoteControlPanel]（`compact = false`，与全屏对话框同一套 UI），
 * 不复制任何业务逻辑 —— 面板的 `onAttachedToWindow` 会自动启动消息/推送轮询，
 * `onDetachedFromWindow`/`shutdown()` 会停掉，与 Dialog 入口行为一致。
 */
class RemoteTabFragment : Fragment() {

    private var panel: RemoteControlPanel? = null

    override fun onCreateView(
        inflater: LayoutInflater,
        container: ViewGroup?,
        savedInstanceState: Bundle?
    ): View {
        val root = FrameLayout(requireContext()).apply { setBackgroundColor(Color.WHITE) }
        val p = RemoteControlPanel(requireContext(), compact = false)
        panel = p
        root.addView(p, FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.MATCH_PARENT,
            FrameLayout.LayoutParams.MATCH_PARENT
        ))
        return root
    }

    override fun onDestroyView() {
        panel?.shutdown()
        panel = null
        super.onDestroyView()
    }
}
