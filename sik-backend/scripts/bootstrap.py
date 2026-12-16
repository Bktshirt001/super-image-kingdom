"""启动前检查与数据库初始化（幂等，只依赖标准库）。

做的事情：
  1. 解析数据目录（SIK_DATA_DIR / SIK_DB_PATH，与 src/core/settings.py 同一套语义）
  2. 建目录：data/{assets/{avatar,bg,uploads}, sik, worlds, logs}
  3. 校验 SQLite 版本（需 >= 3.35）
  4. 顺序执行 migrations/*.sql，用 schema_migration 记录版本
  5. 迁移前自动备份 sik.db（DB_BACKUP_ON_MIGRATE=false 可关）
  6. 打印数据目录与下一步提示

可选迁移：文件名包含 "optional" 的脚本失败只告警，不阻断启动（如缺少 FTS5）。

注意：本脚本必须在「应用进程能看到的那份数据目录」上工作。
Docker 里 scripts 位于 /app/scripts，若仍按「脚本位置推项目根」算 data，
会把库建到 /data 而应用打开 /app/data —— 所以这里统一尊重 SIK_DATA_DIR。
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
PROJECT_DIR = BACKEND_DIR.parent
MIGRATIONS_DIR = BACKEND_DIR / "migrations"
ENV_FILES = (PROJECT_DIR / ".env", BACKEND_DIR / ".env")


def _parse_env_file(path: Path) -> dict[str, str]:
    """极简 .env 解析：KEY=VALUE、支持 # 注释与成对引号，不做变量插值。"""
    data: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return data
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key:
            data[key] = value
    return data


def _load_env() -> dict[str, str]:
    """先读 .env 文件，再让真实环境变量覆盖（与 pydantic-settings 优先级一致）。"""
    merged: dict[str, str] = {}
    for f in ENV_FILES:
        merged.update(_parse_env_file(f))
    merged.update({k: v for k, v in os.environ.items() if k.startswith(("SIK_", "DB_", "HOT_", "TURN_", "TASK_", "REDIS_", "TZ"))})
    return merged


ENV = _load_env()


def env(key: str, default: str | None = None) -> str | None:
    value = ENV.get(key)
    return default if value is None or value == "" else value


def resolve_path(raw: str, *, base: Path | None = None) -> Path:
    """相对路径按项目根解析，与 settings.py 保持一致（不随 CWD 漂移）。"""
    p = Path(raw).expanduser()
    if not p.is_absolute():
        p = (base or PROJECT_DIR) / p
    return p.resolve()


DATA_DIR = resolve_path(env("SIK_DATA_DIR", str(PROJECT_DIR / "data")) or "data")
_db_raw = env("SIK_DB_PATH")
DB_PATH = resolve_path(_db_raw) if _db_raw else DATA_DIR / "sik.db"
BACKUP_ON_MIGRATE = str(env("DB_BACKUP_ON_MIGRATE", "true")).strip().lower() not in {
    "0", "false", "no", "off",
}

REQUIRED_DIRS = [
    DATA_DIR,
    DATA_DIR / "assets" / "avatar",
    DATA_DIR / "assets" / "bg",
    DATA_DIR / "assets" / "uploads",
    DATA_DIR / "sik",
    DATA_DIR / "worlds",
    DATA_DIR / "logs",
]

SCHEMA_TABLE = """
CREATE TABLE IF NOT EXISTS schema_migration (
  version    TEXT PRIMARY KEY,
  applied_at TEXT NOT NULL
)
"""


def log(msg: str) -> None:
    print(msg, flush=True)


def fail(msg: str, code: int = 1) -> None:
    print(f"[错误] {msg}", flush=True)
    sys.exit(code)


def ensure_dirs() -> None:
    for d in REQUIRED_DIRS:
        try:
            d.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            fail(
                f"无法创建目录 {d}：{exc}\n"
                "        常见原因：数据目录挂载为只读（Docker/NAS）。\n"
                "        Docker：确认 compose 里挂载了 ./data:/app/data，并执行 chown -R 1000:1000 ./data"
            )
    try:
        probe = DATA_DIR / ".write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        fail(f"数据目录不可写：{DATA_DIR}（{exc}）")


def check_sqlite() -> None:
    ver = sqlite3.sqlite_version_info
    if ver < (3, 35, 0):
        fail(f"SQLite 版本过低：{sqlite3.sqlite_version}（需要 3.35 以上，FTS5 支持）")
    log(f"[1/4] SQLite {sqlite3.sqlite_version}")


def backup_db() -> Path | None:
    if not DB_PATH.exists():
        return None
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = DB_PATH.with_name(f"{DB_PATH.name}.bak.{stamp}")
    try:
        src = sqlite3.connect(DB_PATH)
        dst = sqlite3.connect(target)
        with dst:
            src.backup(dst)
        src.close()
        dst.close()
        log(f"[2/4] 已备份数据库 → {target.name}")
        return target
    except Exception as exc:  # noqa: BLE001
        log(f"[警告] 备份失败（继续）：{exc}")
        return None


def applied_versions(con: sqlite3.Connection) -> set[str]:
    con.execute(SCHEMA_TABLE)
    con.commit()
    return {row[0] for row in con.execute("SELECT version FROM schema_migration")}


def pending_files(con: sqlite3.Connection) -> list[Path]:
    done = applied_versions(con)
    files = sorted(MIGRATIONS_DIR.glob("*.sql"))
    return [f for f in files if f.name not in done]


def run_migrations() -> int:
    if not MIGRATIONS_DIR.is_dir():
        fail(f"迁移目录不存在：{MIGRATIONS_DIR}")

    first_run = not DB_PATH.exists()
    try:
        con = sqlite3.connect(DB_PATH)
    except sqlite3.Error as exc:
        fail(f"无法打开数据库 {DB_PATH}：{exc}")
    con.execute("PRAGMA journal_mode=WAL")
    pending = pending_files(con)

    if not pending:
        con.close()
        log("[3/4] 数据库已是最新，无需迁移")
        return 0

    if not first_run:
        if BACKUP_ON_MIGRATE:
            backup_db()
        else:
            log("[2/4] 已按 DB_BACKUP_ON_MIGRATE=false 跳过备份")

    changed = 0
    for f in pending:
        optional = "optional" in f.name
        try:
            con.executescript(f.read_text(encoding="utf-8"))
            con.execute(
                "INSERT INTO schema_migration(version, applied_at) VALUES (?, ?)",
                (f.name, datetime.now().isoformat(timespec="seconds")),
            )
            con.commit()
            changed += 1
            log(f"      + {f.name}")
        except Exception as exc:  # noqa: BLE001
            con.rollback()
            if optional:
                log(f"      ! {f.name} 已跳过（可选）：{exc}")
                con.execute(
                    "INSERT OR IGNORE INTO schema_migration(version, applied_at) VALUES (?, ?)",
                    (f.name, datetime.now().isoformat(timespec="seconds")),
                )
                con.commit()
            else:
                con.close()
                fail(f"迁移失败：{f.name}\n{exc}")

    con.close()
    log(f"[3/4] 迁移完成，应用 {changed} 个脚本")
    return changed


def report() -> None:
    con = sqlite3.connect(DB_PATH)
    tables = con.execute(
        "SELECT count(*) FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    ).fetchone()[0]
    size = DB_PATH.stat().st_size if DB_PATH.exists() else 0
    con.close()
    log(f"[4/4] 数据目录：{DATA_DIR}")
    log(f"      数据库：{DB_PATH}（{tables} 张表，{size / 1024:.0f} KB）")


def main() -> int:
    log("=" * 46)
    log("  Super Image Kingdom · 初始化检查")
    log("=" * 46)
    ensure_dirs()
    check_sqlite()
    run_migrations()
    report()
    port = env("SIK_PORT", "8765") or "8765"
    log(f"      下一步：启动服务后浏览器打开 http://127.0.0.1:{port}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
