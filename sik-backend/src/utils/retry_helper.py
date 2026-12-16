"""LLM 调用重试：只重试「值得重试」的错误，认证错误立即失败。"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import TypeVar

import httpx

from src.core.exceptions import E_LLM_AUTH, E_LLM_TIMEOUT, AppError

T = TypeVar("T")
log = logging.getLogger("sik.llm")


def _is_auth_error(exc: Exception) -> bool:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in (401, 403)
    return False


def _is_retryable(exc: Exception) -> bool:
    if isinstance(exc, httpx.TimeoutException | asyncio.TimeoutError):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in (408, 409, 429, 500, 502, 503, 504)
    if isinstance(exc, httpx.TransportError):
        return True
    return False


async def with_retry(
    fn: Callable[[], Awaitable[T]],
    *,
    retries: int = 2,
    base_delay: float = 1.5,
) -> T:
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            return await fn()
        except Exception as exc:  # noqa: BLE001
            last = exc
            if _is_auth_error(exc):
                raise AppError(E_LLM_AUTH, f"认证失败：{exc}") from exc
            if not _is_retryable(exc) or attempt == retries:
                break
            delay = base_delay**attempt
            log.warning("LLM 调用失败，%.1fs 后重试（%d/%d）：%s", delay, attempt + 1, retries, exc)
            await asyncio.sleep(delay)

    if isinstance(last, httpx.TimeoutException | asyncio.TimeoutError):
        raise AppError(E_LLM_TIMEOUT, "模型响应超时") from last
    if isinstance(last, Exception):
        raise AppError(E_LLM_TIMEOUT, str(last)) from last
    raise AppError(E_LLM_TIMEOUT, "未知模型错误")