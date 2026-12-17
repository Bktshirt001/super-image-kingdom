"""统一异常：错误码即契约，前端按 code 做分支，不看 message 文本。"""

from __future__ import annotations

from typing import Any


class AppError(Exception):
    """业务异常基类。所有对外错误必须带 code。"""

    http_status = 400

    def __init__(self, code: str, message: str = "", *, status: int | None = None,
                 detail: dict[str, Any] | None = None) -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message or code
        self.status = status or self.http_status
        self.detail = detail or {}

    def to_payload(self) -> dict[str, Any]:
        return {"ok": False, "code": self.code, "message": self.message, "detail": self.detail}


class NotFoundError(AppError):
    http_status = 404

    def __init__(self, code: str, message: str = "", **kw: Any) -> None:
        super().__init__(code, message, **kw)


class ConflictError(AppError):
    http_status = 409


# ------------------------- 错误码集中登记 -------------------------
# 时间轴
E_TIME_BACKWARD = "E_TIME_BACKWARD"
E_TIME_TOO_LONG = "E_TIME_TOO_LONG"
E_TIME_NO_NODE = "E_TIME_NO_NODE"
E_TIME_SNAPSHOT_MISSING = "E_TIME_SNAPSHOT_MISSING"
E_NODE_NOT_FOUND = "E_NODE_NOT_FOUND"
# 记忆
E_MEM_SUMMARY_FAIL = "E_MEM_SUMMARY_FAIL"
E_MEM_OVERSIZED_L1 = "E_MEM_OVERSIZED_L1"
E_MEM_REPO = "E_MEM_REPO"
E_MEM_BRANCH_MISS = "E_MEM_BRANCH_MISS"
# 世界观
E_WORLD_CONFLICT = "E_WORLD_CONFLICT"
E_WORLD_SCHEMA = "E_WORLD_SCHEMA"
E_WORLD_MD_PARSE = "E_WORLD_MD_PARSE"
E_WORLD_TOPIC_LOCKED = "E_WORLD_TOPIC_LOCKED"
E_DERIVED_NOT_FOUND = "E_DERIVED_NOT_FOUND"
# 行文
E_NARR_SCHEMA = "E_NARR_SCHEMA"
E_NARR_BOUNDARY = "E_NARR_BOUNDARY"
E_NARR_EMPTY = "E_NARR_EMPTY"
E_NARR_TIMEOUT = "E_NARR_TIMEOUT"
# 控制
E_CTRL_CHAIN_LIMIT = "E_CTRL_CHAIN_LIMIT"
E_CTRL_LOOP = "E_CTRL_LOOP"
E_CTRL_EMPTY_TURN = "E_CTRL_EMPTY_TURN"
E_CTRL_STATE = "E_CTRL_STATE"
# 注意力
E_ATT_EMPTY_POOL = "E_ATT_EMPTY_POOL"
E_ATT_NO_GRAPH = "E_ATT_NO_GRAPH"
E_ATT_LLM_FAIL = "E_ATT_LLM_FAIL"
E_ATT_SCORE_NAN = "E_ATT_SCORE_NAN"
# 空间
E_SPACE_EXTRACT_FAIL = "E_SPACE_EXTRACT_FAIL"
E_SPACE_NO_GRAPH = "E_SPACE_NO_GRAPH"
E_SPACE_BAD_EDGE = "E_SPACE_BAD_EDGE"
E_SPACE_OVERFLOW = "E_SPACE_OVERFLOW"
E_SPACE_RESTORE = "E_SPACE_RESTORE"
# 角色
E_CHAR_DUP_SUSPECT = "E_CHAR_DUP_SUSPECT"
E_CHAR_SCHEMA = "E_CHAR_SCHEMA"
E_CHAR_CAP = "E_CHAR_CAP"
E_CHAR_NOT_FOUND = "E_CHAR_NOT_FOUND"
E_CHAR_STATIC_MISS = "E_CHAR_STATIC_MISS"
# sik
E_SIK_MAGIC = "E_SIK_MAGIC"
E_SIK_TAIL = "E_SIK_TAIL"
E_SIK_CRC = "E_SIK_CRC"
E_SIK_SHA = "E_SIK_SHA"
E_SIK_NO_CARD = "E_SIK_NO_CARD"
E_SIK_SCHEMA = "E_SIK_SCHEMA"
E_SIK_UNSAFE_ASSET = "E_SIK_UNSAFE_ASSET"
E_SIK_BLOCK_OVERFLOW = "E_SIK_BLOCK_OVERFLOW"
# 角色卡转换器
E_NO_CHARA = "E_NO_CHARA"
E_BAD_BASE64 = "E_BAD_BASE64"
E_BAD_JSON = "E_BAD_JSON"
E_UNSUPPORTED_SPEC = "E_UNSUPPORTED_SPEC"
E_TOO_LARGE = "E_TOO_LARGE"
E_CHARX_UNSAFE = "E_CHARX_UNSAFE"
E_DUPLICATE = "E_DUPLICATE"
E_TASK_NOT_FOUND = "E_TASK_NOT_FOUND"
E_IMPORT_TASK_NOT_FOUND = "E_IMPORT_TASK_NOT_FOUND"
# LLM
E_LLM_TIMEOUT = "E_LLM_TIMEOUT"
E_LLM_AUTH = "E_LLM_AUTH"
E_LLM_FORMAT = "E_LLM_FORMAT"
E_LLM_PARAM = "E_LLM_PARAM"
E_LLM_FALLBACK = "E_LLM_FALLBACK"
E_LLM_NOT_CONFIGURED = "E_LLM_NOT_CONFIGURED"
# 会话
E_SESSION_NOT_FOUND = "E_SESSION_NOT_FOUND"
E_TURN_BUSY = "E_TURN_BUSY"
E_TURN_CANCELLED = "E_TURN_CANCELLED"
E_BAD_REQUEST = "E_BAD_REQUEST"