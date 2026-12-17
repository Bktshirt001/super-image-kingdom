"""全局配置：所有环境变量集中在此，带默认值，零配置可启动。"""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# sik-backend/
BACKEND_DIR = Path(__file__).resolve().parents[2]
# 项目根（包含 sik-backend / sik-frontend / sik-doc）
PROJECT_DIR = BACKEND_DIR.parent


def resolve_path(raw: str) -> Path:
    """相对路径一律按项目根解析。

    不能按进程 CWD 解析：start.bat 会先 `cd sik-backend` 再起 uvicorn，
    而 bootstrap.py 在项目根跑；若两者对 `./data` 解释不同，
    初始化好的库和服务打开的库就不是同一个文件（Docker 里表现为卷永远是空的）。
    """
    p = Path(raw).expanduser()
    if not p.is_absolute():
        p = PROJECT_DIR / p
    return p.resolve()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="",
        env_file=(PROJECT_DIR / ".env", BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # 数据
    sik_data_dir: str = str(PROJECT_DIR / "data")
    sik_db_path: str | None = None
    sik_web_dir: str = str(BACKEND_DIR / "web")
    sik_host: str = "127.0.0.1"
    sik_port: int = 8765
    sik_log_file: str | None = None

    # 队列
    task_queue_backend: str = "memory"
    redis_url: str | None = None

    # 引擎默认参数
    hot_window_min: int = 180
    turn_token_budget: int = 1200
    db_backup_on_migrate: bool = True

    # 向量检索（embedding）：默认关闭；设置 SIK_EMBEDDING_MODEL 后启用
    # 未设置 base_url / api_key 时复用聊天模型的 base_url 与 api_key（OpenAI 兼容 /embeddings）
    sik_embedding_model: str = ""
    sik_embedding_base_url: str | None = None
    sik_embedding_api_key: str | None = None

    # 元信息
    app_version: str = "0.1.0"
    schema_version: int = 1

    @property
    def data_dir(self) -> Path:
        return resolve_path(self.sik_data_dir)

    @property
    def db_file(self) -> Path:
        if self.sik_db_path:
            return resolve_path(self.sik_db_path)
        return self.data_dir / "sik.db"

    @property
    def web_dir(self) -> Path:
        return resolve_path(self.sik_web_dir)

    @property
    def assets_dir(self) -> Path:
        return self.data_dir / "assets"

    @property
    def sik_dir(self) -> Path:
        return self.data_dir / "sik"

    @property
    def worlds_dir(self) -> Path:
        return self.data_dir / "worlds"


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
