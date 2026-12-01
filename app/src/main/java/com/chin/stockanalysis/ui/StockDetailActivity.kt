package com.chin.stockanalysis.ui

import android.os.Bundle
import android.widget.FrameLayout
import androidx.appcompat.app.AppCompatActivity

/**
 * 个股详情独立 Activity（2026-12-01）。
 *
 * 原先各入口用 `replace(android.R.id.content, StockDetailFragment)` 直接顶掉主界面
 * （ViewPager + 底部导航）；从守护弹窗进详情后，按返回键弹出详情 Fragment，回退栈为空，
 * MainActivity 被直接 finish，表现为「按 back 直接退出 App」。
 *
 * 改为独立 Activity 承载：详情页按返回自然 finish 回到主界面，主界面 ViewPager 未被破坏。
 * 全部入参沿用 [StockDetailFragment.newInstance] 的 arguments Bundle，经 Intent 透传。
 */
class StockDetailActivity : AppCompatActivity() {

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val container = FrameLayout(this).apply {
            id = FrameLayout.generateViewId()
            layoutParams = FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT
            )
        }
        setContentView(container)
        if (savedInstanceState == null) {
            val frag = StockDetailFragment()
            frag.arguments = intent.getBundleExtra(EXTRA_ARGS)
            supportFragmentManager.beginTransaction()
                .replace(container.id, frag)
                .commit()
        }
    }

    companion object {
        const val EXTRA_ARGS = "detail_args"
    }
}
