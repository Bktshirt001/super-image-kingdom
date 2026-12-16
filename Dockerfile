# SIK 单容器镜像：API + SQLite + 本地静态资源
# 构建上下文为项目根目录：docker build -t sik:0.1.0 .

FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    SIK_DATA_DIR=/app/data \
    SIK_HOST=0.0.0.0 \
    SIK_PORT=8765

WORKDIR /app

# 依赖单独一层，代码改动不触发重装
COPY sik-backend/requirements.txt ./requirements.txt
RUN pip install -r requirements.txt

COPY sik-backend/src ./src
COPY sik-backend/scripts ./scripts
COPY sik-backend/migrations ./migrations
COPY sik-backend/web ./web

RUN mkdir -p /app/data
VOLUME ["/app/data"]
EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request,sys;sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8765/api/health',timeout=3).status==200 else 1)"

# 启动前自动迁移；必须单 worker（SQLite 单写者）
CMD ["sh", "-c", "python scripts/bootstrap.py && exec uvicorn src.main:app --host 0.0.0.0 --port 8765 --workers 1"]
