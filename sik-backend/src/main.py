"""SIK 后端入口。

当前为「最小可运行切片」：会话 → 提交一轮 → 双路生成 → 合并 → 落库 → 前端渲染。
完整模块（注意力调度、听觉空间、记忆老化、.sik 打包、世界观衍生）按
`sik-doc/backend-doc/` 逐份接入，路由与容器已为其留好位置。
"""

from __future__ import annotations

import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from src.api.routes import (
    converter,
    game,
    importer,
    save,
    session,
    settings_api,
    sik,
    snapshot,
    world,
)
from src.api.ws import router as ws_router
from src.core import db
from src.core.di import get_container
from src.core.exceptions import AppError
from src.core.settings import settings

PLACEHOLDER = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>SIK · 前端未构建</title>
<style>
body{margin:0;background:#0f1115;color:#e6e8ec;font:15px/1.8 system-ui,"Microsoft YaHei",sans-serif;
display:flex;align-items:center;justify-content:center;height:100vh}
.card{max-width:520px;padding:32px 36px;background:#16191f;border:1px solid rgba(255,255,255,.08);border-radius:14px}
h1{margin:0 0 8px;font-size:20px;color:#c8a25b}
code{background:#1d2129;padding:1px 6px;border-radius:4px;font-size:13px}
p{margin:10px 0;color:#a3a9b5}
</style></head><body><div class="card">
<h1>后端已启动，前端尚未构建</h1>
<p>这是 <code>sik-backend/web</code> 缺失时的占位页。</p>
<p>开发者：<code>cd sik-frontend &amp;&amp; npm install &amp;&amp; npm run build</code></p>
<p>普通玩家：请使用发行包，其中已包含构建好的前端。</p>
<p>接口自检：<code>GET /api/health</code> · <code>GET /api/meta</code></p>
</div></body></html>"""


def assert_single_worker() -> None:
    """SQLite 单写者约束：多 worker 直接拒绝启动。"""
    workers = 1
    argv = sys.argv
    for i, arg in enumerate(argv):
        if arg in ("--workers", "-w") and i + 1 < len(argv):
            workers = int(argv[i + 1])
        elif arg.startswith("--workers="):
            workers = int(arg.split("=", 1)[1])
    env_workers = os.getenv("WEB_CONCURRENCY")
    if env_workers and env_workers.isdigit():
        workers = max(workers, int(env_workers))
    if workers > 1:
        print(
            f"[E_MULTI_WORKER] 检测到 workers={workers}。\n"
            "SQLite 单写者约束要求单进程运行，请去掉 --workers 参数后重启。",
            file=sys.stderr,
            flush=True,
        )
        raise SystemExit(2)


def _cli_port() -> int:
    """命令行 --port 优先于配置：启动日志要和真实监听端口一致。"""
    argv = sys.argv
    for i, arg in enumerate(argv):
        if arg in ("--port", "-p") and i + 1 < len(argv):
            try:
                return int(argv[i + 1])
            except ValueError:
                break
        elif arg.startswith("--port="):
            try:
                return int(arg.split("=", 1)[1])
            except ValueError:
                break
    return int(settings.sik_port)


@asynccontextmanager
async def lifespan(app: FastAPI):
    assert_single_worker()
    engine = db.init_engine(settings.db_file)
    if not await db.table_exists("session"):
        print(
            f"[E_DB_MIGRATION] 数据库缺少基础表：{settings.db_file}\n"
            "请先运行：python scripts/bootstrap.py",
            file=sys.stderr,
            flush=True,
        )
        raise SystemExit(3)
    get_container()          # 提前装配，配置错误在启动期暴露
    print(f"[sik] 数据目录 {settings.data_dir}", flush=True)
    print(f"[sik] 访问 http://{settings.sik_host}:{_cli_port()}", flush=True)
    yield
    await db.dispose()


app = FastAPI(title="Super Image Kingdom", version=settings.app_version, lifespan=lifespan)


# ------------------------- 异常 → 契约化响应 -------------------------
@app.exception_handler(AppError)
async def app_error_handler(_request: Request, exc: AppError) -> JSONResponse:
    return JSONResponse(status_code=exc.status, content=exc.to_payload())


# ------------------------- 路由 -------------------------
app.include_router(save.router)
app.include_router(session.router)
app.include_router(game.router)
app.include_router(snapshot.router)
app.include_router(sik.router)
app.include_router(converter.router)
app.include_router(importer.router)
app.include_router(world.router)
app.include_router(settings_api.router)
app.include_router(ws_router)


@app.get("/api/health")
async def health() -> dict:
    return {"ok": True, "version": settings.app_version}


@app.get("/api/meta")
async def meta() -> dict:
    counts = {}
    async with db.read_session() as s:
        for name in ("session", "hot_segment", "timeline_node", "character_state",
                     "event_memory", "sik_card", "world_derived"):
            row = await s.execute(text(f"SELECT count(*) FROM {name}"))  # noqa: S608
            counts[name] = int(row.scalar_one())
        schema_row = await s.execute(text("SELECT count(*) FROM schema_migration"))
        migrations = int(schema_row.scalar_one())

    return {
        "app": "sik",
        "version": settings.app_version,
        "schema_version": settings.schema_version,
        "migrations_applied": migrations,
        "db_path": str(settings.db_file),
        "data_dir": str(settings.data_dir),
        "queue_backend": settings.task_queue_backend,
        "engine": {
            "hot_window_min": settings.hot_window_min,
            "turn_token_budget": settings.turn_token_budget,
        },
        "counts": counts,
    }


# ------------------------- 静态资源 -------------------------
settings.assets_dir.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(settings.assets_dir)), name="static")

_web_assets = settings.web_dir / "assets"
if _web_assets.is_dir():
    app.mount("/assets", StaticFiles(directory=str(_web_assets)), name="web-assets")


# ------------------------- SPA 回退（必须最后注册） -------------------------
@app.get("/{full_path:path}")
async def spa(full_path: str):
    if full_path.startswith(("api/", "ws")):
        raise HTTPException(status_code=404, detail="not found")

    if full_path:
        candidate = (settings.web_dir / full_path).resolve()
        try:
            candidate.relative_to(settings.web_dir.resolve())
        except ValueError:
            raise HTTPException(status_code=404, detail="not found") from None
        if candidate.is_file():
            return FileResponse(candidate)

    index = settings.web_dir / "index.html"
    if index.is_file():
        return FileResponse(index, headers={"Cache-Control": "no-cache"})
    return HTMLResponse(PLACEHOLDER, status_code=200)
