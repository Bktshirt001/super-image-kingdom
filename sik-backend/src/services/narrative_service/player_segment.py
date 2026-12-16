"""玩家侧片段：把玩家这一轮说的话变成一条属于玩家自己的 speech 片段。

为什么需要它：整条链路原来只有「旁白 + NPC 台词」，玩家输入只落在 `timeline_node.user_input`，
聊天记录里看不到玩家自己说了什么——读起来像在偷听别人聊天。

拆句规则（纯规则，零 Token）：
  * 有引号（「」『』“”""）→ 引号内是台词 text，引号前是动作 action；
  * 有冒号且冒号前不长 → 冒号前是动作 action，冒号后是台词 text；
  * 都没有 → 整句当台词（玩家在描述自己的动作时，这条气泡就是「我做了什么」的记录）。

duration 固定 0、time_weight 固定 0.0：玩家说话不消耗剧情时间，且编排时永远排在本轮最前面。
"""

from __future__ import annotations

import re

from src.core.schemas.segment import SpeechSegment

PLAYER_TEXT_MAX = 400
PLAYER_ACTION_MAX = 200
# 冒号前超过这个长度就不当动作拆了（多半是长句里夹了个冒号，不是「他说：……」）
COLON_SPLIT_MAX = 40

QUOTE_RE = re.compile(r"[「『“\"]([^」』”\"]{1,400})[」』”\"]")
COLON_RE = re.compile(r"\s*[：:]\s*")
_TRAILING = " \t　，,、；;：:"


def _squash(text: str) -> str:
    """合并连续空白（含全角空格），让气泡文本不出现奇怪换行。"""
    return " ".join((text or "").split())


def _trim_action(text: str) -> str | None:
    head = text.strip().strip(_TRAILING)
    if not head:
        return None
    return head[:PLAYER_ACTION_MAX]


def build_player_segment(
    user_input: str,
    *,
    char_id: str,
    name: str,
) -> SpeechSegment | None:
    """把玩家输入拆成一条 speech 片段；空输入返回 None。"""
    raw = _squash(user_input)
    if not raw:
        return None

    action: str | None = None
    text = raw

    quoted = QUOTE_RE.search(raw)
    if quoted is not None:
        inner = _squash(quoted.group(1))
        if inner:
            text = inner
            action = _trim_action(raw[: quoted.start()])
    elif COLON_RE.search(raw):
        parts = COLON_RE.split(raw, maxsplit=1)
        if len(parts) == 2:
            head, tail = parts
            tail = _squash(tail)
            if tail and len(head) <= COLON_SPLIT_MAX:
                text = tail
                action = _trim_action(head)

    text = text[:PLAYER_TEXT_MAX].strip()
    if not text:
        return None

    return SpeechSegment(
        type="speech",
        char_id=char_id,
        name=name,
        avatar_ref=None,
        action=action,
        text=text,
        duration=0,
        time_weight=0.0,
    )
