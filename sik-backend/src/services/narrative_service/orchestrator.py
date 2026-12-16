"""C 路：把 B（旁白）与 A（台词）合成一条有节奏的片段流。

纯函数，无 IO，可单测。合并规则：
  1. 按 time_weight 排序，同权重时旁白在前；
  2. 连续同类超过上限时丢弃多出来的（不是塞过渡句，避免废话）；
  3. 总片段数封顶，超出从尾部截断。
"""

from __future__ import annotations

from src.core.schemas.segment import NarrativeSegment, Segment, SpeechSegment

MAX_SEGMENTS = 8
MAX_NARRATIVE_RUN = 2
MAX_SPEECH_RUN = 3


def orchestrate(
    narratives: list[NarrativeSegment],
    speeches: list[SpeechSegment],
    *,
    max_segments: int = MAX_SEGMENTS,
    max_narrative_run: int = MAX_NARRATIVE_RUN,
    max_speech_run: int = MAX_SPEECH_RUN,
) -> tuple[list[Segment], list[str]]:
    dropped: list[str] = []
    tagged: list[tuple[float, int, Segment]] = []
    for i, seg in enumerate(narratives):
        tagged.append((seg.time_weight, i, seg))
    for i, seg in enumerate(speeches):
        # 同权重时旁白优先：type 权重 0 在前，台词 1 在后
        tagged.append((seg.time_weight, len(narratives) + i, seg))

    tagged.sort(key=lambda x: (x[0], 0 if x[2].type == "narrative" else 1, x[1]))

    out: list[Segment] = []
    run_type = ""
    run_len = 0
    for _weight, _idx, seg in tagged:
        if len(out) >= max_segments:
            dropped.append("max_segments")
            break

        if seg.type == run_type:
            run_len += 1
        else:
            run_type = seg.type
            run_len = 1

        limit = max_narrative_run if seg.type == "narrative" else max_speech_run
        if run_len > limit:
            dropped.append(f"{seg.type}_run")
            continue
        out.append(seg)

    return out, dropped


def total_duration(segments: list[Segment]) -> int:
    return sum(int(s.duration) for s in segments)


def closing_narrative(text: str = "对话暂时停了下来。") -> NarrativeSegment:
    return NarrativeSegment(content=text, duration=0, time_weight=9.9)