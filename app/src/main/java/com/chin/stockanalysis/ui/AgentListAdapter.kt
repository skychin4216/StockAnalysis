package com.chin.stockanalysis.ui

import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import androidx.recyclerview.widget.DiffUtil
import androidx.recyclerview.widget.ListAdapter
import androidx.recyclerview.widget.RecyclerView
import com.chin.stockanalysis.agent.Agent
import com.chin.stockanalysis.databinding.ItemAgentBinding

class AgentListAdapter(
    private val onAgentClick: (Agent) -> Unit,
    private val onAgentMoreClick: (Agent, View) -> Unit,
    private val onAgentToggle: (Agent) -> Unit
) : ListAdapter<Agent, AgentListAdapter.VH>(DIFF) {

    /** 组合选择模式：开启后点击列表项 = 切换选中，而非打开对话 */
    var selectionMode: Boolean = false
    var selectedIds: MutableSet<String> = mutableSetOf()

    override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): VH {
        val b = ItemAgentBinding.inflate(LayoutInflater.from(parent.context), parent, false)
        return VH(b)
    }

    override fun onBindViewHolder(holder: VH, position: Int) {
        val agent = getItem(position)
        holder.bind(
            agent,
            selectionMode,
            selectedIds.contains(agent.id),
            onAgentClick,
            onAgentMoreClick,
            onAgentToggle
        )
    }

    class VH(private val b: ItemAgentBinding) : RecyclerView.ViewHolder(b.root) {
        fun bind(
            agent: Agent,
            selectionMode: Boolean,
            isSelected: Boolean,
            onClick: (Agent) -> Unit,
            onMoreClick: (Agent, View) -> Unit,
            onToggle: (Agent) -> Unit
        ) {
            b.tvAgentIcon.text = agent.icon
            b.tvAgentName.text = agent.name
            b.tvAgentDesc.text = agent.description.ifBlank { "暂无描述" }
            b.tvUsageCount.text = "${agent.usageCount}次"
            b.tvSelected.visibility = if (selectionMode && isSelected) View.VISIBLE else View.GONE
            b.root.setBackgroundColor(if (selectionMode && isSelected) 0xFFE3F2FD.toInt() else 0x00000000)
            b.btnAgentMore.visibility = if (selectionMode) View.GONE else View.VISIBLE
            b.root.setOnClickListener {
                if (selectionMode) onToggle(agent) else onClick(agent)
            }
            b.btnAgentMore.setOnClickListener { onMoreClick(agent, it) }
        }
    }

    companion object {
        private val DIFF = object : DiffUtil.ItemCallback<Agent>() {
            override fun areItemsTheSame(o: Agent, n: Agent) = o.id == n.id
            override fun areContentsTheSame(o: Agent, n: Agent) =
                o.name == n.name && o.description == n.description &&
                    o.usageCount == n.usageCount && o.icon == n.icon && o.enabled == n.enabled
        }
    }
}
