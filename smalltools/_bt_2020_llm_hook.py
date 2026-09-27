# -*- coding: utf-8 -*-
"""_bt_2020.py 的 (c) 真实 LLM 精选可插拔钩子。

启用方式：python _bt_2020.py --use-llm on
  → 本文件实现 call_llm(cands, anchor) 并返回 top-N 候选 [(sig, score)]。
  未实现时 _bt_2020 抛 NotImplementedError 并标记 (c) 跳过。

call_llm 入参：
  cands : [(sig, score)]  —— sig=[code, name, asof, buy_idx, state]
  anchor: 锚点日期(str, yyyy-mm-dd)
返回：
  [(sig, score)]  —— 同结构，长度建议 <= AI_TAKE(默认 5)

端点示例（任意厂商，遵循 AGENTS.md：脚本可用任意厂商，无需限定 DeepSeek）：
  import os, requests
  def call_llm(cands, anchor):
      endpoint = os.environ["BT_LLM_ENDPOINT"]
      apikey = os.environ.get("BT_LLM_KEY", "")
      lines = "\\n".join(
          f"{i+1}. {s[1]}({s[0]}) 基线分={round(c or 0,3)}"
          for i, (s, c) in enumerate(cands))
      prompt = (f"你是 A股选股分析师。锚点 {anchor}。候选列表：\\n{lines}\\n"
                f"结合当日大盘与板块语境，挑最值得买入的 {AI_TAKE} 只，"
                f"只回代码，逗号分隔。")
      resp = requests.post(endpoint, json={"prompt": prompt},
                           headers={"Authorization": f"Bearer {apikey}"}, timeout=30)
      chosen = [x.strip() for x in resp.json().get("text", "").split(",") if x.strip()]
      out = [(s, c) for s, c in cands if s[0] in chosen or s[1] in chosen]
      return out[:AI_TAKE] if out else cands[:AI_TAKE]
"""
from smalltools._bt_2020 import AI_TAKE  # 复用 take 常量（或字面 5）


# ── 在此实现你的端点调用 ──────────────────────────────────────────────
def call_llm(cands, anchor):
    raise NotImplementedError(
        "请在 _bt_2020_llm_hook.py 实现 call_llm(cands, anchor)；"
        "或改用 --use-llm stub 跑确定性伪LLM精排做 (c) 口径对比。"
    )
