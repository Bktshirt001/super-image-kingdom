"""演示模型：未配置 API Key 时启用，保证全链路离线可跑。

它只做两件事：识别任务类型（叙事 / 台词），返回结构合法的 JSON。
输出带「演示模式」标记，避免被误当成真实模型能力。
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator

from src.core.abstractions.llm_base import BaseLLMClient
from src.core.schemas.llm_common import ChatMessage, ChatResult, Usage


class MockAdapter(BaseLLMClient):
    provider = "mock"

    def __init__(self, reason: str = "未配置模型") -> None:
        self.reason = reason

    @staticmethod
    def _last_user_text(messages: list[ChatMessage]) -> str:
        for m in reversed(messages):
            if m.role == "user":
                return m.content
        return ""

    @staticmethod
    def _action(text: str) -> str:
        m = re.search(r"玩家行动[:：]\s*(.+)", text)
        raw = (m.group(1).strip() if m else text.strip()).strip("。！？!? ")
        # 玩家输入常以「我」开头，拼进「你……」句式会变成「你我……」
        raw = re.sub(r"^(我|咱|我们)", "", raw).strip()
        return raw[:40] or "环顾四周"

    def _narrative(self, text: str) -> dict:
        action = self._action(text)
        ambient = [
            "屋里的喧嚣压低了一档，木梁上的灰尘在灯下浮着。",
            "门被风顶开一线，灯焰歪了歪又立回来。",
            "吧台后传来杯子磕碰的轻响，没人抬头。",
            "炭盆里的火塌下去一角，暗红的光扫过墙上的旧钉子。",
        ]
        beat = [
            "有人把杯子往桌上一搁，杯底和木板碰出沉闷的一声。",
            "角落里有人笑了一声，随即被自己咽回去。",
            "窗纸上映过一个走过的影子，停了一瞬才继续。",
        ]
        seed = sum(ord(c) for c in action)
        return {
            "segments": [
                {"type": "narrative", "time_weight": 4,
                 "content": f"你{action}。{ambient[seed % len(ambient)]}",
                 "duration": 4},
                {"type": "narrative", "time_weight": 6,
                 "content": beat[seed % len(beat)],
                 "duration": 3},
            ]
        }

    def _speech(self, text: str) -> dict:
        found = re.findall(r"char_id=([\w\-]+)\s+name=(\S+)", text)
        # 演示模型不模仿真实模型的接话能力，只用几套模板轮换，
        # 保证「有人应答 → 话题被接住」的叙事节奏可被观察。
        lines = [
            "今晚风大，外乡人来得少。你想打听什么，坐下说。",
            "这话得小声讲——隔墙有耳，镇上的耳朵比墙还多。",
            "先喝一口热的，价钱的事待会儿再说。",
            "往北那条路最近不太平，夜里别一个人走。",
        ]
        segments = []
        for i, (cid, name) in enumerate(found[:2]):
            segments.append({
                "type": "speech", "char_id": cid, "name": name,
                "action": "压低声音" if i == 0 else "抬眼打量了一下",
                "text": lines[(len(name) + i) % len(lines)],
                "time_weight": 5 + i, "duration": 1,
            })
        return {"segments": segments}

    async def chat_completion(
        self,
        messages: list[ChatMessage],
        temperature: float = 0.7,
        max_tokens: int = 1024,
        response_format: str = "text",
        timeout_s: float = 60.0,
    ) -> ChatResult:
        joined = "\n".join(m.content for m in messages)
        is_speech = "task:speech" in joined
        data = self._speech(self._last_user_text(messages)) if is_speech else self._narrative(
            self._last_user_text(messages)
        )
        content = json.dumps(data, ensure_ascii=False)
        prompt_tokens = len(joined) // 2
        return ChatResult(
            content=content, raw_json=data,
            usage=Usage(prompt_tokens=prompt_tokens,
                        completion_tokens=len(content) // 2),
            provider=self.provider, model="mock",
        )

    async def stream_completion(
        self,
        messages: list[ChatMessage],
        temperature: float = 0.7,
        max_tokens: int = 1024,
    ) -> AsyncIterator[str]:
        result = await self.chat_completion(list(messages))
        for i in range(0, len(result.content), 24):
            yield result.content[i:i + 24]