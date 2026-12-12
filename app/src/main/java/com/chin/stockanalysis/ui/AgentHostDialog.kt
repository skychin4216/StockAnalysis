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
            // 长摁智能体 → 直接进多组合选择模式（start_combo=true）
            val f = AgentTabFragment()
            if (arguments?.getBoolean(ARG_START_COMBO, false) == true) {
                f.arguments = Bundle().apply { putBoolean(ARG_START_COMBO, true) }
            } else if (arguments?.getBoolean(ARG_RUN_DEFAULT_COMBO, false) == true) {
                f.arguments = Bundle().apply { putBoolean(ARG_RUN_DEFAULT_COMBO, true) }
            }
            childFragmentManager.beginTransaction()
                .replace(view.id, f)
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

    companion object {
        const val ARG_START_COMBO = "start_combo"
        const val ARG_RUN_DEFAULT_COMBO = "run_default_combo"
        /** @param startCombo true=打开即进入多组合选择模式（对应长摁智能体控件） */
        fun newInstance(startCombo: Boolean = false, runDefaultCombo: Boolean = false): AgentHostDialog {
            val d = AgentHostDialog()
            val b = Bundle()
            if (startCombo) b.putBoolean(ARG_START_COMBO, true)
            if (runDefaultCombo) b.putBoolean(ARG_RUN_DEFAULT_COMBO, true)
            if (!b.isEmpty()) d.arguments = b
            return d
        }
    }
}
