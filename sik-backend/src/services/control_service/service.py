"""发言控制（backend-doc/05）：硬上限优先于模型 signal，循环检测防复读。

设计约束：
  - **纯函数**：输入轮次状态 + 本轮片段，输出 ControlDecision，可单测；
  - **硬上限优先**：人数 / 自动链轮次 / 累计时长 / Token 预算，任一项触顶即 break，
    不看模型怎么说；
  - **循环检测**：本轮新台词与近 3 条旧台词做字符级 Jaccard，≥阈值判复读；
  - 本服务不推进时间、不写库 —— 时间推进只在 TimelineService.advance（单一推进点）。
"""

from __future__ import annotations

from src.core.schemas.control import ControlDecision, RoundState
from src.core.schemas.segment import Segment

# ---- 硬上限 ----
MAX_SPEECH = 4          # 单轮最多几句台词
MAX_AUTO_CHAIN = 2      # 自动推进最多追加几轮
MAX_DURATION_SUM = 15   # 单轮片段时长合计上限（分钟）
TOKEN_BUDGET = 1600     # 单轮 Token 预算

# ---- 循环检测 ----
LOOP_THRESHOLD = 0.86
LOOP_WINDOW = 3

CLOSING_TEXT = "对话暂时停了下来。"


def similarity(a: str, b: str) -> float:
    """字符级 Jaccard：中文短句比词级更稳，不需要分词依赖。"""
    sa = {c for c in (a or "") if not c.isspace()}
    sb = {c for c in (b or "") if not c.isspace()}
    if not sa and not sb:
        return 0.0
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def detect_loop(new_texts: list[str], recent_texts: list[str],
                threshold: float = LOOP_THRESHOLD) -> bool:
    """本轮任一句台词与近期台词高度相似 → 判为复读。"""
    window = [t for t in (recent_texts or [])[-LOOP_WINDOW:] if t]
    if not window:
        return False
    for new in new_texts or []:
        if not new:
            continue
        for old in window:
            if similarity(new, old) >= threshold:
                return True
    return False


def speech_texts(segments: list[Segment]) -> list[str]:
    return [s.text for s in segments if getattr(s, "type", "") == "speech"]


def accumulate(state: RoundState, segments: list[Segment]) -> RoundState:
    """把本轮的产出累加进轮次状态（不改原对象，方便调试与单测）。"""
    speeches = [s for s in segments if getattr(s, "type", "") == "speech"]
    duration = sum(int(getattr(s, "duration", 0) or 0) for s in segments)
    return state.model_copy(update={
        "speech_count": state.speech_count + len(speeches),
        "total_duration": state.total_duration + duration,
        "token_used": state.token_used + sum(len(getattr(s, "text", "") or getattr(s, "content", ""))
                                             for s in segments),
    })


def hard_limit(state: RoundState) -> str:
    """返回触顶原因；没触顶返回空串。顺序即优先级。"""
    if state.speech_count >= MAX_SPEECH:
        return "max_speech"
    if state.chain_count >= MAX_AUTO_CHAIN:
        return "max_auto_chain"
    if state.total_duration >= MAX_DURATION_SUM:
        return "max_duration_sum"
    if state.token_used >= TOKEN_BUDGET:
        return "token_budget"
    return ""


def decide(state: RoundState, *, mode: str = "player", loop: bool = False,
           user_signal: str | None = None) -> ControlDecision:
    """裁决：硬上限 > 循环检测 > 玩家信号 > 模式默认。

    mode="player"（默认）一轮即停；mode="auto" 在未触顶时继续推进剧情。
    """
    limit = hard_limit(state)
    if limit:
        return ControlDecision(signal="break", hit_hard_limit=True, reason=limit,
                               add_closing_narrative=True)

    if loop:
        return ControlDecision(signal="stop", reason="loop_detected",
                               add_closing_narrative=True)

    if user_signal == "break":
        return ControlDecision(signal="break", reason="user_break")
    if user_signal == "stop":
        return ControlDecision(signal="stop", reason="user_stop")

    if mode == "auto":
        return ControlDecision(signal="continue", reason="auto_chain")
    return ControlDecision(signal="stop", reason="player_mode")
