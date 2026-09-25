package com.chin.stockanalysis.ui

import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import androidx.fragment.app.DialogFragment

/**
 * ## 「智能体」弹窗宿主（2026-09-26）
 *
 * ### 为什么不再放底栏
 * 底栏是 Material `BottomNavigationView`，**硬上限 5 项**：加「远程」变成 6 项后
 * 直接 `IllegalArgumentException: Maximum number of items supported by
 * BottomNavigationView is 5` → `activity_main` inflate 失败 → **App 一开就闪退**。
 *
 * 按用户方案：把「智能体」从底栏移到对话页「🧠 专家」旁边（🤖 按钮），
 * 点开就是本弹窗，内容仍是原来的 [AgentTabFragment]（用 childFragmentManager 承载，
 * 生命周期交给 FragmentManager 管，不能手工调它的 onCreateView）。
 */
class AgentHostDialog : DialogFragment() {

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setStyle(STYLE_NO_TITLE, 0)
    }

    override fun onCreateView(
        inflater: LayoutInflater,
        container: ViewGroup?,
        savedInstanceState: Bundle?
    ): View {
        // 给容器一个 id，供 childFragmentManager 挂载 AgentTabFragment
        return FrameLayout(requireContext()).apply { id = View.generateViewId() }
    }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        super.onViewCreated(view, savedInstanceState)
        if (childFragmentManager.findFragmentById(view.id) == null) {
            childFragmentManager.beginTransaction()
                .replace(view.id, AgentTabFragment())
                .commit()
        }
    }

    override fun onStart() {
        super.onStart()
        dialog?.window?.setLayout(
            ViewGroup.LayoutParams.MATCH_PARENT,
            ViewGroup.LayoutParams.MATCH_PARENT
        )
    }
}
