# -*- coding: utf-8 -*-
"""
题材维度打分原型（agent-as-scorer，两阶段：题材候选 → 维度专家打分 → 加权排序）。

设计要点（对比「共识交集」的失败）：
  - 不是「每个 agent 各选一遍取交集」（已证伪：短线方向近随机，交集只缩样本、严了空池）。
  - 而是「先有候选池（DAG 技术筛/题材命中），再让若干「维度专家 agent」各自给每只票打 0~10 分，
    最后加权求和排序取 Top」。交集→排序，空池问题消失，且 agent 补的是机械规则填不了的主观维度
    （卖水人 / 隐形冠军 BOM / 产能壁垒 / 业绩兑现 / 控盘时机）。

两条执行路径：
  - use_llm=auto/true：调用已配 key 的 provider（ai_config.resolve_provider，OpenAI 兼容 /chat/completions），
    每个维度一份聚焦 prompt，要求结构化输出 {score, evidence, reasoning}。
  - 无 key 或调用失败：退回 heuristic_score（离线可跑，控盘维度用真实 _main_force.detect，
    其余为轻量规则代理；LLM 上线后替换）。

validate()：用 kline_store 计算每个候选 asof 后 N 日前向收益，按总分分桶，
看高分桶是否真有超额 → 这是未来校准权重/阈值的定论工具（LLM 维度填满后才有意义）。
"""
import os
import sys
import json
import argparse
import time as _time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _kline_store import load_store
from _main_force import detect as mf_detect

# ── 维度定义：权重和为 1；权重越高 = 该维度对「是不是真受益票」判别力越强 ──
# 对齐说明（避免与手机端 Agent 2 / pipeline_agent_2 双写卖水人逻辑）：
#   shovel / hidden_champion / moat 三维度 == Agent 2 的 material/barrier/coverage/
#     irreplaceable/认证周期（Agent 2 是手机端「唯一打分核心」，单一事实源）；
#   earnings 维度 == V2 ProfitQualityAnalyzer（利润质量），也是 Agent 2 第10条；
#   mainforce 维度 == Agent 4 技术量价（控盘时机）；Agent 2 第11条 now also 输出
#     timing 定性软加减分（入场时机参考），但量化时机仍以 Agent 4 为准。
#   本 PC 工具是上述维度的「离线/无 LLM 也可跑」镜像：仅用于题材命令输出与历史回溯，
#   线上以 Agent 2 为准；维度口径变更需两端同步，禁止各自发散。
DIMENSIONS = {
    "shovel": dict(
        weight=0.225,
        title="卖水人（picks & shovels）",
        prompt=(
            "你是产业链分析师。给定「炒作题材」与「个股」，判断该公司是这轮炒作里的"
            "「卖铲子的人」还是「被炒作的下游/终端」。"
            "卖水人=供给炒作主线、自身不被终端需求波动绑架（如材料/设备/化学品/矿端/关键零部件），"
            "需求来自多方、涨价利润直接落袋；下游=电池厂/整车/终端品牌，利润被上游挤压、竞争激烈。"
            "只依据可核实事实（年报主营、客户结构、产品所处环节）。"
            "输出 JSON：{\"score\":0-10, \"evidence\":\"一句可核实依据\", \"reasoning\":\"简短\"}"
        ),
    ),
    "hidden_champion": dict(
        weight=0.27,
        title="隐形冠军 BOM 节点",
        prompt=(
            "你是供应链分析师。判断该公司在相关产品的「物料清单(BOM)」里是否处于垄断/稀缺节点："
            "唯一国产替代、市占率>40%、客户长协绑定、技术诀窍难复制。是则高分(8-10)，"
            "若为通用大宗品或充分竞争则低分(0-3)。依据可核实市占/客户/认证事实。"
            "输出 JSON：{\"score\":0-10, \"evidence\":\"一句依据\", \"reasoning\":\"简短\"}"
        ),
    ),
    "moat": dict(
        weight=0.135,
        title="产能壁垒",
        prompt=(
            "你是产能分析师。判断该公司扩产节奏/审批/技术诀窍是否构成 1~2 年护城河："
            "产能稀缺、审批/能评/客户认证长、工艺难复制→高分；产能同质化、随时可扩→低分。"
            "输出 JSON：{\"score\":0-10, \"evidence\":\"一句依据\", \"reasoning\":\"简短\"}"
        ),
    ),
    "earnings": dict(
        weight=0.135,
        title="业绩兑现度",
        prompt=(
            "你是财报分析师。判断「涨价/放量」是否已进财报、利润弹性是否真实："
            "已兑现且仍在上修→高分(8-10)；纯预期未兑现→中低(3-5)；已严重透支(涨过头)→低分(0-3)。"
            "输出 JSON：{\"score\":0-10, \"evidence\":\"一句依据\", \"reasoning\":\"简短\"}"
        ),
    ),
    "mainforce": dict(
        weight=0.135,
        title="控盘时机（主力阶段）",
        prompt=(
            "你是盘口分析师。依据近期量价判断主力阶段：洗盘/低位派发(游资低位)、建仓→高分(7-9，适合介入)；"
            "主升/拉升(已高潮)→低分(2-4，追高危险)；无明确信号→中性(5)。"
            "输出 JSON：{\"score\":0-10, \"evidence\":\"一句依据\", \"reasoning\":\"简短\"}"
        ),
    ),
    "theme_cycle": dict(
        weight=0.10,
        title="题材生命周期（LLM 叙事阶段）",
        prompt=(
            "你是 A股题材周期分析师。判断「当前炒作题材」截至评分基准日期处于生命周期哪一阶段"
            "（依据公开认知与题材演绎规律，不依赖单票量价）："
            "0-3=早期（逻辑刚被市场认知/刚催化，宜布局）；4-6=中段（业绩/订单开始确认，可参与）；"
            "7-8=高潮（全市场狂热、价格已充分反映预期，谨慎追高）；9-10=退潮/证伪（回避）。"
            "输出 JSON：{\"score\":0-10, \"evidence\":\"一句依据\", \"reasoning\":\"简短\"}"
        ),
    ),
}


# ───────────────────────── 离线数据辅助 ─────────────────────────
def normalize_code(code):
    """裸 6 位 → 带市场前缀（sz:0/3 开头，sh:6 开头）；已是全码则原样返回。"""
    code = code.strip().lower()
    if code[:2] in ("sz", "sh"):
        return code
    if len(code) == 6:
        return ("sh" if code[0] == "6" else "sz") + code
    return code


def _snaps_of(store, code):
    k = store.get(code)
    if not k or not k.get("snaps"):
        return None, None
    return k.get("name", code), k["snaps"]


def _feat_summary(snaps, n=60):
    s = snaps[-n:] if len(snaps) >= n else snaps
    closes = [x["close"] for x in s]
    vols = [x["volume"] for x in s]
    c = closes[-1]
    chg60 = (c / closes[0] - 1) * 100 if closes[0] else 0.0
    volr = (vols[-1] / (sum(vols[-20:]) / 20.0)) if vols[-20:] else 1.0
    hi = max(x["high"] for x in s)
    lo = min(x["low"] for x in s)
    return dict(chg60=round(chg60, 1), volr=round(volr, 2),
                amp60=round((hi / lo - 1) * 100, 1), last=round(c, 2))


def _mainforce_stage(snaps):
    try:
        r = mf_detect(snaps[-120:]) if len(snaps) >= 120 else mf_detect(snaps)
        return (r or {}).get("stage") or ""
    except Exception:
        return ""


# ───────────────────────── 入场时机硬闸（独立，不进加权） ─────────────────────────
def _entry_timing_gate(code, store, asof=None, theme_cycle=None):
    """独立「入场时机」硬闸：与产业链定性打分正交，故作为独立闸而非加权维度
    （权重化实验显示 timing 维度对排名近 0 影响，必须硬闸才有用）。

    两类信号叠加：
      (A) 价格/主力阶段（_main_force.detect）：仅高 conf DUMP→block，主升只 warn（不误杀赢家）。
      (B) LLM 题材生命周期（theme_cycle）：题材叙事阶段高潮/退潮→block，中段偏高潮→warn。
          —— 这正是纯价格闸抓不到的「题材顶」（锂电2021-09 输家反未被价闸拦、
              AI2023-04 赢家反被误判），靠 LLM 对题材所处生命周期的判断补足。
    返回 dict(phase, gate, note)，gate∈pass|warn|block。
    """
    snaps = store.get(code, {}).get("snaps")
    if not snaps:
        return dict(phase="数据不足", gate="pass", note="无K线")
    dates = [s["date"] for s in snaps]
    if asof is None:
        i = len(snaps) - 1
    elif asof in dates:
        i = dates.index(asof)
    else:
        cand = [d for d in dates if d <= asof]
        if not cand:
            return dict(phase="数据不足", gate="pass", note="asof无数据")
        i = dates.index(cand[-1])
    win = snaps[:i + 1]
    if len(win) < 60:
        return dict(phase="数据不足", gate="pass", note="不足60根")
    try:
        r = mf_detect(win[-120:]) if len(win) >= 120 else mf_detect(win)
        stage = (r or {}).get("stage") or ""
        conf = (r or {}).get("conf", 0) or 0
    except Exception:
        stage, conf = "", 0
    close = win[-1]["close"]
    hi60 = max(s["high"] for s in win[-60:])
    lo60 = min(s["low"] for s in win[-60:])
    dist_high = (hi60 - close) / hi60 if hi60 else 1.0
    c60 = win[-61]["close"] if len(win) > 61 else win[0]["close"]
    chg60 = (close / c60 - 1) * 100 if c60 else 0.0
    vol_recent = sum(s["volume"] for s in win[-5:]) / 5.0
    vol_base = sum(s["volume"] for s in win[-25:-5]) / 20.0
    vol_ratio = vol_recent / vol_base if vol_base else 1.0
    if stage == "DUMP":
        # 仅「高位+高 conf 确认的出货」才硬闸；低 conf 出货可能是震仓，只 warn 不误杀
        if conf >= 0.7:
            return dict(phase="出货(DUMP)", gate="block", note=f"主力出货确认(conf={conf})，硬闸拦下")
        return dict(phase="出货(DUMP)", gate="warn", note=f"出货信号(conf={conf})，谨慎")
    # (B) LLM 题材生命周期高潮闸：补价格位置抓不到的「题材顶」
    if theme_cycle is not None:
        if theme_cycle >= 8:
            return dict(phase="题材高潮/退潮", gate="block",
                        note=f"LLM 题材生命周期={theme_cycle}/10（高潮/证伪），硬闸拦下")
        if theme_cycle >= 6:
            return dict(phase="题材中段偏高潮", gate="warn",
                        note=f"LLM 题材生命周期={theme_cycle}/10，谨慎追高")
    if stage == "PULL":
        # 主升不做硬 block：回测证明主升/拉升也可能续涨（如 2023-04 新易盛 chg60=166% 后续 +35.8%），
        # 价格位置无法区分「仍在上行」与「即将见顶」，硬 block 会误杀赢家。只 warn。
        return dict(phase="主升(PULL)", gate="warn", note="主升拉升中，追高需谨慎")
    if stage == "WASH":
        return dict(phase="洗盘(WASH)", gate="pass", note="洗盘区间，可低吸")
    if stage == "BUILD":
        return dict(phase="建仓(BUILD)", gate="pass", note="建仓初期，时机佳")
    # 无明确阶段：位置启发式仅作 warn（不作 block，避免误杀仍在上行的主升票）
    if dist_high < 0.05 and vol_ratio > 1.6 and chg60 > 40:
        return dict(phase="高位放量滞涨", gate="warn",
                    note=f"贴近60日高且放量(chg60={chg60:.0f}%)，警惕派发")
    if dist_high < 0.08 and chg60 > 50:
        return dict(phase="接近高位", gate="warn", note=f"短期急涨(chg60={chg60:.0f}%)，等回调")
    return dict(phase="—", gate="pass", note="")


# ───────────────────────── LLM 路径 ─────────────────────────
def _call_llm(theme, stock_info, dim_def, asof=None, deep=False):
    try:
        import requests
        _aq = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "AutoQuant", "autoquant")
        if _aq not in sys.path:
            sys.path.insert(0, _aq)
        import ai_config  # AutoQuant/autoquant/ai_config.py
    except Exception as e:
        return None, f"no_ai_config:{e}"
    prov = ai_config.resolve_provider()
    if not prov or not prov.get("api_key"):
        return None, "no_key"
    url = prov["base_url"].rstrip("/") + "/chat/completions"
    sys_p = ("你是 A股产业链/供应链/财报/盘口多面手分析师，只输出紧凑 JSON，不解释、不寒暄。")
    user_p = (
        f"炒作题材：{theme}\n"
        f"个股：{stock_info['name']}({stock_info['code']}) 行业：{stock_info.get('industry','?')}\n"
        f"近期量价：{stock_info.get('feat')}\n"
        + (f"评分基准日期(asof)：{asof}\n\n" if asof else "\n")
        + f"任务：{dim_def['title']}\n{dim_def['prompt']}"
        + ("\n【深度模式】请先列出可核实证据链再给分，结论更谨慎、避免跟风。"
           if deep else "")
    )
    payload = {
        "model": prov["default_model"],
        "temperature": 0.4 if deep else 0.2,
        "messages": [
            {"role": "system", "content": sys_p},
            {"role": "user", "content": user_p},
        ],
        "response_format": {"type": "json_object"},
    }
    try:
        resp = requests.post(url, json=payload,
                             headers={"Authorization": f"Bearer {prov['api_key']}"},
                             timeout=40)
        txt = resp.json()["choices"][0]["message"]["content"]
        obj = json.loads(txt)
        sc = float(obj.get("score", 5))
        return {"score": max(0.0, min(10.0, sc)),
                "evidence": obj.get("evidence", ""),
                "reasoning": obj.get("reasoning", "")}, None
    except Exception as e:
        return None, f"llm_err:{e}"


def _call_llm_holistic(theme, stock_info, asof=None):
    """智能体档：单次整体 LLM 打分 0-100（综合产业链/业绩/控盘/题材周期）。无 key/失败返回 None。"""
    try:
        import requests
        _aq = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "AutoQuant", "autoquant")
        if _aq not in sys.path:
            sys.path.insert(0, _aq)
        import ai_config  # AutoQuant/autoquant/ai_config.py
    except Exception as e:
        return None, f"no_ai_config:{e}"
    prov = ai_config.resolve_provider()
    if not prov or not prov.get("api_key"):
        return None, "no_key"
    url = prov["base_url"].rstrip("/") + "/chat/completions"
    sys_p = ("你是 A股综合分析师，综合产业链/业绩/控盘/题材生命周期给单只票一个 0-100 整体评分，"
             "只输出紧凑 JSON，不解释、不寒暄。")
    user_p = (
        f"炒作题材：{theme}\n"
        f"个股：{stock_info['name']}({stock_info['code']}) 行业：{stock_info.get('industry','?')}\n"
        f"近期量价：{stock_info.get('feat')}\n"
        + (f"评分基准日期(asof)：{asof}\n\n" if asof else "\n")
        + "任务：给出该票在本题材下的整体受益/参与价值 0-100 分"
          "（卖水人/隐形冠军/产能壁垒/业绩兑现/控盘时机/题材生命周期综合权衡），"
          "JSON：{\"score\":0-100, \"evidence\":\"一句可核实依据\", \"reasoning\":\"简短\"}"
    )
    payload = {
        "model": prov["default_model"],
        "temperature": 0.3,
        "messages": [
            {"role": "system", "content": sys_p},
            {"role": "user", "content": user_p},
        ],
        "response_format": {"type": "json_object"},
    }
    try:
        resp = requests.post(url, json=payload,
                             headers={"Authorization": f"Bearer {prov['api_key']}"},
                             timeout=40)
        txt = resp.json()["choices"][0]["message"]["content"]
        obj = json.loads(txt)
        sc = float(obj.get("score", 50))
        return max(0.0, min(100.0, sc)), obj.get("evidence", "")
    except Exception as e:
        return None, f"llm_err:{e}"


# ───────────────────────── 启发式回退（离线可跑） ─────────────────────────
def _heuristic(theme, stock_info, dim):
    name = stock_info.get("name", "")
    ind = stock_info.get("industry", "") or ""
    feat = stock_info.get("feat", {}) or {}
    blob = (name + ind)
    if dim == "shovel":
        up = any(k in blob for k in ("材料", "化工", "矿", "锂盐", "PVDF", "六氟",
                                     "电解液", "正极", "负极", "隔膜", "设备", "机械", "电子化学品"))
        down = any(k in blob for k in ("电池", "整车", "储能系统", "动力"))
        return 9.0 if (up and not down) else (2.5 if down else 5.0), "启发式：产业链环节关键词"
    if dim == "hidden_champion":
        niche = any(k in blob for k in ("化工", "材料", "电子化学品", "特种", "精细"))
        return 8.0 if niche else 4.5, "启发式：细分化工/材料 niche 代理"
    if dim == "moat":
        amp = feat.get("amp60", 50)
        return 7.5 if amp < 40 else (4.0 if amp > 80 else 5.5), "启发式：60日振幅代理壁垒"
    if dim == "earnings":
        chg = feat.get("chg60", 0)
        if chg > 50:
            return 3.5, "启发式：60日已涨超50%透支"
        if 5 <= chg <= 35:
            return 8.0, "启发式：温和放量上行=兑现中"
        if chg < 0:
            return 3.0, "启发式：仍在下行未兑现"
        return 6.0, "启发式：中性"
    if dim == "mainforce":
        stage = stock_info.get("_stage", "")
        if stage in ("WASH", "DUMP"):
            return 8.5, f"真实信号：主力阶段={stage}（低位洗盘/派发可博弈）"
        if stage == "BUILD":
            return 7.0, "真实信号：建仓"
        if stage == "PULL":
            return 5.0, "真实信号：拉升"
        return 5.0, "真实信号：无明确阶段"
    if dim == "theme_cycle":
        return 5.0, "启发式：离线不判断题材生命周期（中性，不触发高潮闸）"
    return 5.0, "启发式：中性"


# ───────────────────────── 核心：单票打分 ─────────────────────────
def score_stock(theme, code, store, use_llm="auto", weights=None, asof=None, mode="expert"):
    name, snaps = _snaps_of(store, code)
    if not snaps:
        return None
    feat = _feat_summary(snaps)
    stage = _mainforce_stage(snaps)
    stock_info = dict(code=code, name=name, industry=store[code].get("industry", ""),
                      feat=feat, _stage=stage)
    if mode == "agent":
        # 智能体档：单次整体 LLM 打分 0-100 → 归一化到 0-10（便宜：1 次调用/票）
        if use_llm in ("auto", "true"):
            sc100, ev = _call_llm_holistic(theme, stock_info, asof=asof)
            if sc100 is not None:
                tot = round(sc100 / 10.0, 2)
                return dict(code=code, name=name, industry=stock_info["industry"],
                            total=tot, breakdown={"agent": tot}, evidence={"agent": ev or ""},
                            entry_gate={})
        return dict(code=code, name=name, industry=stock_info["industry"],
                    total=5.0, breakdown={"agent": 5.0},
                    evidence={"agent": "启发式：中性"}, entry_gate={})
    breakdown, evidences = {}, {}
    for dim, ddef in DIMENSIONS.items():
        if use_llm in ("auto", "true"):
            res, err = _call_llm(theme, stock_info, ddef, asof=asof, deep=(mode == "deep"))
            if res:
                breakdown[dim] = res["score"]
                evidences[dim] = res.get("evidence", "")
                continue
        sc, note = _heuristic(theme, stock_info, dim)
        breakdown[dim] = sc
        evidences[dim] = note
    wmap = weights or {d: DIMENSIONS[d]["weight"] for d in DIMENSIONS}
    total = sum(breakdown[d] * wmap[d] for d in DIMENSIONS)
    # 独立入场时机硬闸（不计权重，作为是否宜入场的判据；结合 LLM 题材生命周期高潮信号）
    entry_gate = _entry_timing_gate(code, store, asof, theme_cycle=breakdown.get("theme_cycle"))
    return dict(code=code, name=name, industry=stock_info["industry"],
                total=round(total, 2), breakdown=breakdown, evidence=evidences,
                entry_gate=entry_gate)


# ── 三档融合权重（2026-10-13 回测小结，n=52/臂）────────────────────────
#   expert 65.4% 胜率(+5.8pp vs baseline) / 均收益 +1.41%  → 主
#   deep   63.5%(+3.9pp) 但 5 日未保本率升到 100%          → 次
#   agent  57.7%(−1.9pp) 实测无增益                        → 最低，仅作补充参考
FUSED_WEIGHTS = {"quick": 0.1, "expert": 0.6, "deep": 0.2, "agent": 0.1}


def score_stock_fused(theme, code, store, use_llm="auto", weights=None, asof=None):
    """四层融合打分：0.1*quick + 0.6*expert + 0.2*deep + 0.1*agent（各档 0-10，融合后仍 0-10）。

    quick = 离线档（强制 use_llm=false，本地启发式；对应 APK 的本地四周期 DAG），
           不烧 token、无网也能出分，故占 0.1 保底。

    任一一档失败/缺失，按剩余档权重重新归一化；三档全失败返回 None。
    breakdown 保留各档分，便于排查「哪一层拉低/拉高」。
    """
    parts, wsum = {}, 0.0
    per_mode = {}
    for m, w in FUSED_WEIGHTS.items():
        try:
            if m == "quick":
                # 离线档：强制不调 LLM（本地启发式）
                r = score_stock(theme, code, store, use_llm="false", weights=weights,
                                asof=asof, mode="expert")
            else:
                r = score_stock(theme, code, store, use_llm=use_llm, weights=weights,
                                asof=asof, mode=m)
        except Exception:
            r = None
        if r and r.get("total") is not None:
            parts[m] = float(r["total"])
            wsum += w
            per_mode[m] = r
    if not parts:
        return None
    total = sum(parts[m] * (FUSED_WEIGHTS[m] / wsum) for m in parts)
    base = per_mode.get("expert") or per_mode.get("deep") or list(per_mode.values())[0]
    return dict(code=code, name=base.get("name", code),
                industry=base.get("industry", ""),
                total=round(total, 2),
                breakdown={"fused_" + m: round(v, 2) for m, v in parts.items()},
                evidence={"fused_" + m: (per_mode[m].get("evidence") or {}) for m in parts},
                entry_gate=base.get("entry_gate", {}),
                fused_parts=parts)


def score_candidates(theme, codes, store, use_llm="auto"):
    out = []
    for code in codes:
        r = score_stock(theme, code, store, use_llm)
        if r:
            out.append(r)
    out.sort(key=lambda x: x["total"], reverse=True)
    return out


# ───────────────────────── 验证：前向收益分桶 ─────────────────────────
def _fwd_return(snaps, asof, days=20):
    dates = [s["date"] for s in snaps]
    if asof not in dates:
        # 取不晚于 asof 的最近一根
        cand = [d for d in dates if d <= asof]
        if not cand:
            return None
        asof = cand[-1]
    i = dates.index(asof)
    if i + days >= len(snaps):
        return None
    p0 = snaps[i]["close"]
    p1 = snaps[i + days]["close"]
    return (p1 / p0 - 1) * 100 if p0 else None


def validate(theme, codes, store, asof, fwd=20, use_llm="auto"):
    rows = []
    for code in codes:
        _, snaps = _snaps_of(store, code)
        if not snaps:
            continue
        fr = _fwd_return(snaps, asof, fwd)
        if fr is None:
            continue
        r = score_stock(theme, code, store, use_llm)
        if r:
            rows.append((r["total"], fr, r["name"]))
    if not rows:
        return None
    rows.sort()
    n = len(rows)
    lo = rows[: n // 2]
    hi = rows[n // 2:]
    def _avg(b):
        return sum(x[1] for x in b) / len(b) if b else 0.0
    return dict(
        n=n, fwd=fwd,
        lo_score_avg=round(sum(x[0] for x in lo) / len(lo), 2),
        hi_score_avg=round(sum(x[0] for x in hi) / len(hi), 2),
        lo_fwd_avg=round(_avg(lo), 2),
        hi_fwd_avg=round(_avg(hi), 2),
        spread=round(_avg(hi) - _avg(lo), 2),
    )


# ───────────────────────── 演示 / CLI ─────────────────────────
DEMO_THEME = "锂电材料 PVDF / 六氟磷酸锂 涨价炒作"
DEMO_CODES = ["002407", "002709", "300750", "603659", "002326",
              "300343", "600160", "000422", "002648", "002466", "002460"]


def _print_table(ranked, title=""):
    if title:
        print(f"── {title} ──")
    print(f"{'排名':<4}{'代码':<8}{'名称':<10}{'行业':<14}{'总分':<6}{'卖水':<5}{'冠军':<5}{'壁垒':<5}{'兑现':<5}{'控盘':<5}{'周期':<5}{'闸':<6}")
    for i, r in enumerate(ranked, 1):
        b = r["breakdown"]
        g = r.get("entry_gate", {}) or {}
        gmark = {"block": "⛔", "warn": "⚠", "pass": "✓"}.get(g.get("gate", "pass"), "-")
        print(f"{i:<4}{r['code']:<8}{r['name'][:8]:<10}{(r['industry'] or '')[:12]:<14}"
              f"{r['total']:<6}{b['shovel']:<5}{b['hidden_champion']:<5}{b['moat']:<5}"
              f"{b['earnings']:<5}{b['mainforce']:<5}{b['theme_cycle']:<5}{gmark:<6}")
    print()
    for r in ranked[:3]:
        print(f"★ {r['name']}({r['code']}) 总分 {r['total']} ｜ 入场闸：{_gate_str(r.get('entry_gate'))}")
        for d, dd in DIMENSIONS.items():
            print(f"   - {dd['title']}: {r['breakdown'][d]} ｜ {r['evidence'].get(d, '')}")


def _gate_str(g):
    if not g:
        return "—"
    return f"{g.get('gate','pass')}（{g.get('phase','')}：{g.get('note','')}）"


def _auto_candidates(store, k=12):
    """演示用：从 store 扫描名称含材料/锂电关键词、且数据充足的票，作为候选。"""
    keys = ["锂", "材料", "化工", "PVDF", "六氟", "电解液", "正极", "负极",
            "隔膜", "氟", "钴", "镍", "稀土", "硅", "化肥"]
    out = []
    for code, v in store.items():
        nm = v.get("name", "")
        if any(x in nm for x in keys) and len(v.get("snaps", [])) >= 120:
            out.append(code)
        if len(out) >= k:
            break
    return out


# ───────────────────────── 接入 DAG 候选 + 缓存 + 守护钩子 ─────────────────────────
CACHE_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "data", "_score_layer_cache.json")
DEFAULT_LEDGER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                              "data", "selection_records", "engine_live", "_pick_ledger.jsonl")
# 线上实时打分账本（供主题感知 alpha 前向验证）：每行一条 LLM 打分 + 日期 + 题材
LIVE_LEDGER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "data", "agent2_live_scores.jsonl")
# 守护常驻开关：存在即启用（比环境变量 SCORE_LAYER=on 更易免重启切换）
SCORE_LAYER_FLAG = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "data", "_score_layer_on.flag")
_TTL_DAYS = 3  # 同 (code, theme) 评分缓存 3 天，避免每轮重复烧 LLM


def _now_days():
    return _time.time() / 86400.0


def _load_cache():
    try:
        with open(CACHE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _save_cache(c):
    try:
        os.makedirs(os.path.dirname(CACHE_FILE), exist_ok=True)
        with open(CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(c, f, ensure_ascii=False, indent=1)
    except Exception:
        pass


def enrich_candidates(theme, candidates, store=None, top_k=10, use_llm="auto",
                     ttl_days=_TTL_DAYS, weights=None, asof=None, mode="expert"):
    """题材维度打分接入候选列表（来自 DAG 账本 / 推送候选）。

    candidates: list[{code/secid, name, industry?}]
    返回带 total/breakdown/evidence 的排序列表。同 (code,theme) 命中缓存直接复用 → 省 LLM。
    """
    if store is None:
        store = load_store()
    cands = candidates[:top_k]
    cache = _load_cache()
    out, dirty = [], False
    for c in cands:
        code = normalize_code(c.get("code") or c.get("secid") or "")
        if not code or code not in store:
            continue
        # 2026-10-13：key 必须带 mode，否则三档（expert/deep/agent/fused）会互相污染缓存
        key = f"{code}|{theme}|{use_llm}|{mode}"
        now = _now_days()
        hit = cache.get(key)
        if hit and (now - hit.get("ts", 0)) <= ttl_days:
            r = hit["result"]
        else:
            r = (score_stock_fused(theme, code, store, use_llm=use_llm,
                                   weights=weights, asof=asof)
                 if mode == "fused"
                 else score_stock(theme, code, store, use_llm=use_llm,
                                  weights=weights, asof=asof, mode=mode))
            if r:
                cache[key] = {"ts": now, "result": r}
                dirty = True
        if r:
            out.append(r)
    if dirty:
        _save_cache(cache)
    out.sort(key=lambda x: x["total"], reverse=True)
    return out


def score_batch(theme, candidates, use_llm="auto", top_k=10, asof=None, mode="expert"):
    """统一的批量 Agent 打分接口（与 APK AgentScoreLayer.scoreBatch 同名同义）。

    输入候选 list[{code/secid, name, ...}]，返回 {code: total}（题材维度加权总分）。
    底层 = enrich_candidates（含 LLM 打分 + 缓存 + heuristic 兜底）。
    hook_enrich / enrich_candidates 均委托本函数，保持 PC/APK 接口一致：
      - APK：AgentScoreLayer.scoreBatch(context, candidates) -> Map<code, score>
      - PC ：_agent_score_layer.score_batch(theme, candidates)  -> Dict[code, score]
    """
    scored = enrich_candidates(theme, candidates, top_k=top_k, use_llm=use_llm, asof=asof, mode=mode)
    return {r["code"]: r["total"] for r in scored}


def _ledger_picks(ledger_path, days=3):
    """读 _pick_ledger.jsonl，取最近 days 个交易日的 picks（按 secid 去重）。"""
    if not os.path.exists(ledger_path):
        return [], None
    entries = []
    with open(ledger_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                entries.append(json.loads(line))
            except Exception:
                pass
    if not entries:
        return [], None
    entries.sort(key=lambda e: e.get("asof", ""))
    latest = entries[-1].get("asof", "")
    cutoff = None
    if days and latest:
        try:
            from datetime import datetime, timedelta
            d0 = datetime.strptime(latest, "%Y-%m-%d")
            cutoff = (d0 - timedelta(days=days)).strftime("%Y-%m-%d")
        except Exception:
            cutoff = None
    picks = {}
    for e in entries:
        if cutoff and e.get("asof", "") < cutoff:
            continue
        for p in e.get("picks", []):
            picks[p["secid"]] = p
    return list(picks.values()), latest


def from_ledger(theme, ledger_path, days=3, top_k=10, use_llm="auto", weights=None):
    """接 DAG 实盘账本：读 _pick_ledger.jsonl 最近候选并打分（证明「接 DAG 候选」可用）。"""
    picks, latest = _ledger_picks(ledger_path, days)
    if not picks:
        print("账本无候选。"); return []
    print(f"账本最新 asof={latest}，纳入打分候选 {len(picks)} 只（去重后）")
    store = load_store()
    return enrich_candidates(theme, picks, store=store, top_k=top_k,
                             use_llm=use_llm, weights=weights)


def hook_enrich(theme, picks, use_llm="auto", top_k=10):
    """守护钩子：在 _publish_candidates._round_legacy 末尾调用，接 DAG 候选。

    触发控制（避免每轮烧 LLM）：
      - 仅当环境变量 SCORE_LAYER=on 且传入 theme 时才调用 LLM；
      - 否则原样返回 picks（零成本）。
    命中缓存复用；把总分/维度分回填进原 picks 便于推送表展示。
    """
    if not (os.environ.get("SCORE_LAYER", "").lower() == "on" or os.path.exists(SCORE_LAYER_FLAG)) or not theme:
        return picks
    if not picks:
        return picks
    scored = enrich_candidates(theme, picks, top_k=top_k, use_llm=use_llm)
    by_code = {normalize_code(p.get("code") or p.get("secid") or ""): p for p in picks}
    for r in scored:
        tgt = by_code.get(r["code"])
        if tgt is not None:
            tgt["score_total"] = r["total"]
            tgt["score_breakdown"] = r["breakdown"]
    _log_live(theme, scored, use_llm, source="hook")
    return picks


def _log_live(theme, scored, use_llm, source=""):
    """把每次 LLM 打分落到 data/agent2_live_scores.jsonl，供日后前向收益验证（主题感知 alpha）。

    每行：date/theme/source/code/name/industry/total/breakdown/timing/use_llm
    timing 取自 breakdown.mainforce（控盘时机维度分，0-10），与 Agent 2 第11条对齐。
    """
    import datetime as _dt
    today = _dt.date.today().isoformat()
    rows = []
    for r in scored:
        bd = r.get("breakdown", {})
        rows.append(json.dumps({
            "date": today, "theme": theme, "source": source,
            "code": r["code"], "name": r.get("name", ""), "industry": r.get("industry", ""),
            "total": r["total"], "breakdown": bd, "timing": bd.get("mainforce"),
            "entry_gate": r.get("entry_gate"), "use_llm": use_llm,
        }, ensure_ascii=False))
    if rows:
        try:
            os.makedirs(os.path.dirname(LIVE_LEDGER), exist_ok=True)
            with open(LIVE_LEDGER, "a", encoding="utf-8") as f:
                f.write("\n".join(rows) + "\n")
        except Exception as e:
            print(f"[warn] 落盘 live ledger 失败: {e}")


def slugify(s, maxlen=24):
    import re
    s = re.sub(r"[^\w一-龥]+", "_", s).strip("_")
    return (s or "theme")[:maxlen]


def _persist(theme, ranked, source_label, use_llm):
    import datetime as _dt
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out_dir = os.path.join(root, "data", "combo_picks")
    os.makedirs(out_dir, exist_ok=True)
    d = _dt.date.today().isoformat()
    path = os.path.join(out_dir, f"{d}_{slugify(theme)}.json")
    payload = dict(
        tool="agent_score_layer",
        theme=theme,
        generated_at=_dt.datetime.now().isoformat(timespec="seconds"),
        source=source_label,
        use_llm=use_llm,
        ranked=[{k: r[k] for k in ("code", "name", "industry", "total", "breakdown", "evidence", "entry_gate")}
                for r in ranked],
    )
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    print(f"\n✓ 已落库 {path}（{len(ranked)} 只，供日后回溯定论）")
    return path


def _finish(scored, theme, src_label, use_llm, persist=True):
    if not scored:
        print("无可用候选（store 无匹配或数据不足）。")
        return
    blocked = [r for r in scored if (r.get("entry_gate") or {}).get("gate") == "block"]
    warned = [r for r in scored if (r.get("entry_gate") or {}).get("gate") == "warn"
              and r not in blocked]
    ok = [r for r in scored if r not in blocked and r not in warned]
    print(f"\n{'='*66}\n题材：{theme}\n来源：{src_label}  | LLM：{use_llm}  | 候选 {len(scored)} 只"
          f"（推荐 {len(ok)} / ⚠{len(warned)} / ⛔{len(blocked)}）\n{'='*66}")
    if ok:
        _print_table(ok, "✅ 推荐（已过入场时机闸）")
    if warned:
        _print_table(warned, "⚠ 谨慎（主升/接近高位，追高需谨慎）")
    if blocked:
        _print_table(blocked, "⛔ 被入场时机闸拦下（不推荐入场）")
    by_shovel = sorted(scored, key=lambda r: r["breakdown"]["shovel"], reverse=True)[:3]
    by_hc = sorted(scored, key=lambda r: r["breakdown"]["hidden_champion"], reverse=True)[:3]
    print("卖水人倾向 Top3：", "、".join(f"{r['name']}({r['code']}){r['breakdown']['shovel']}" for r in by_shovel))
    print("隐形冠军倾向 Top3：", "、".join(f"{r['name']}({r['code']}){r['breakdown']['hidden_champion']}" for r in by_hc))
    if persist:
        _persist(theme, scored, src_label, use_llm)
    _log_live(theme, scored, use_llm, source=f"cli:{src_label}")


def run_command(theme, source="ledger", codes=None, ledger=None, top_k=15,
                use_llm="auto", persist=True):
    """题材命令主入口：给定题材 + 候选来源 → 维度打分排名 + 落库。"""
    store = load_store()
    scored, src_label = [], ""
    if source == "codes":
        cands = [{"code": normalize_code(c)} for c in (codes or [])]
        if cands:
            scored = enrich_candidates(theme, cands, store=store, top_k=top_k, use_llm=use_llm)
            src_label = "codes"
    elif source == "ledger":
        picks, latest = _ledger_picks(ledger or DEFAULT_LEDGER, days=5)
        if picks:
            print(f"账本候选：asof={latest}，去重 {len(picks)} 只（近5日）")
            scored = enrich_candidates(theme, picks, store=store, top_k=top_k, use_llm=use_llm)
            src_label = f"ledger:{latest}"
        else:
            print("[warn] 账本无候选，回退扫描材料/锂电相关票")
            source = "auto"
    if source == "auto" or not scored:
        cands = [{"code": c} for c in _auto_candidates(store, k=top_k)]
        if cands:
            scored = enrich_candidates(theme, cands, store=store, top_k=top_k, use_llm=use_llm)
            src_label = "auto-scan"
    _finish(scored, theme, src_label, use_llm, persist=persist)
    return scored


def main():
    ap = argparse.ArgumentParser(
        description="题材维度打分命令：给定炒作题材+候选，输出卖水人/隐形冠军等维度排名。")
    ap.add_argument("--theme", default=None, help="炒作题材，如 '材料端 PVDF 涨价'；不填则跑内置演示")
    ap.add_argument("--source", choices=["ledger", "codes", "auto"], default="ledger",
                    help="候选来源：ledger=DAG 账本(默认) / codes=指定代码 / auto=扫描材料锂电票")
    ap.add_argument("--codes", default="", help="--source codes 时指定，逗号分隔 6 位代码")
    ap.add_argument("--ledger", nargs="?", const=DEFAULT_LEDGER, default=None,
                    help="DAG 账本路径（默认 selection_records/engine_live/_pick_ledger.jsonl）")
    ap.add_argument("--top-k", type=int, default=15, help="仅对 Top-K 候选打分（控 LLM 成本）")
    ap.add_argument("--use-llm", default="auto", choices=["auto", "true", "false"])
    ap.add_argument("--no-persist", action="store_true", help="不落库 data/combo_picks")
    ap.add_argument("--validate", metavar="ASOF", nargs="?", const="auto", default=None,
                    help="对打分集做前向收益分桶校准；ASOF=auto 取末前40日")
    args = ap.parse_args()

    theme = args.theme or DEMO_THEME
    if not args.theme:
        print("[演示模式] 未指定 --theme，使用内置锂电材料题材。")

    scored = run_command(
        theme, source=args.source,
        codes=[c for c in args.codes.split(",") if c.strip()],
        ledger=args.ledger, top_k=args.top_k,
        use_llm=args.use_llm, persist=not args.no_persist)

    if args.validate is not None and scored:
        store = load_store()
        asof = (store[scored[0]["code"]]["snaps"][-41]["date"]
                if args.validate == "auto" else args.validate)
        v = validate(theme, [r["code"] for r in scored], store, asof, fwd=20, use_llm=args.use_llm)
        if not v:
            print("无可用前向收益样本。")
        else:
            print(f"\n[校准] asof={asof} 前向{v['fwd']}日：低分桶{v['lo_score_avg']}→{v['lo_fwd_avg']}%；"
                  f"高分桶{v['hi_score_avg']}→{v['hi_fwd_avg']}%；分差{v['spread']}%")


if __name__ == "__main__":
    main()
