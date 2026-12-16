"""发行包打包（维护者用，只用标准库）。

产出（默认 dist/）：
    SIK-{version}-win64.zip     含 start.bat
    SIK-{version}-macos.tar.gz  含 start.sh（保留可执行位）
    SIK-{version}-linux.tar.gz  同上

包含：README.txt、README.md、start.bat、start.sh、sik-backend/{src,web,migrations,scripts,requirements.txt}、空的 data/ 占位目录。
不包含：data/ 里的任何内容、.venv、node_modules、.git、dist、__pycache__、日志。

用法：
    python sik-backend/scripts/pack_release.py                # 打包当前版本
    python sik-backend/scripts/pack_release.py --version 0.1.1
    python sik-backend/scripts/pack_release.py --check-only   # 只做打包前检查
"""

from __future__ import annotations

import argparse
import io
import os
import re
import sys
import tarfile
import zipfile
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
PROJECT_DIR = BACKEND_DIR.parent

DEFAULT_VERSION = "0.1.0"
VERSION_RE = re.compile(r'^\s*app_version\s*=\s*"([^"]+)"', re.MULTILINE)

TOP_FILES = ["README.txt", "README.md", "start.bat", "start.sh"]
BACKEND_PARTS = ["src", "web", "migrations", "scripts", "requirements.txt"]
SKIP_DIRS = {".venv", "node_modules", ".git", "__pycache__", "dist", ".idea", ".vscode"}
SKIP_SUFFIXES = {".pyc", ".pyo", ".log", ".db", ".db-wal", ".db-shm"}


def read_version() -> str:
    """从 src/core/settings.py 读 app_version，避免两处版本号漂移。"""
    settings_py = BACKEND_DIR / "src" / "core" / "settings.py"
    try:
        m = VERSION_RE.search(settings_py.read_text(encoding="utf-8"))
    except OSError:
        return DEFAULT_VERSION
    return m.group(1) if m else DEFAULT_VERSION


def iter_files() -> list[tuple[Path, str]]:
    """返回 (绝对路径, 包内相对路径) 列表。"""
    items: list[tuple[Path, str]] = []
    for name in TOP_FILES:
        p = PROJECT_DIR / name
        if p.is_file():
            items.append((p, name))
        else:
            print(f"[警告] 缺少顶层文件：{name}")

    for part in BACKEND_PARTS:
        base = BACKEND_DIR / part
        if not base.exists():
            print(f"[警告] 缺少后端文件/目录：sik-backend/{part}")
            continue
        if base.is_file():
            items.append((base, f"sik-backend/{part}"))
            continue
        for root, dirs, files in os.walk(base):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            for f in sorted(files):
                fp = Path(root) / f
                if fp.suffix in SKIP_SUFFIXES:
                    continue
                rel = fp.relative_to(PROJECT_DIR).as_posix()
                items.append((fp, rel))
    return sorted(items, key=lambda x: x[1])


def check() -> bool:
    ok = True
    index = BACKEND_DIR / "web" / "index.html"
    if not index.is_file():
        print("[检查] 前端产物缺失：sik-backend/web/index.html（先 cd sik-frontend && npm run build）")
        ok = False
    else:
        print(f"[检查] 前端产物就绪（{index.stat().st_size / 1024:.0f} KB index.html）")
    if not (BACKEND_DIR / "requirements.txt").is_file():
        print("[检查] 缺少 sik-backend/requirements.txt")
        ok = False
    if not (PROJECT_DIR / "README.txt").is_file():
        print("[检查] 缺少 README.txt（玩家说明）")
        ok = False
    for name in ("start.bat", "start.sh"):
        if not (PROJECT_DIR / name).is_file():
            print(f"[检查] 缺少 {name}")
            ok = False
    return ok


def write_zip(target: Path, items: list[tuple[Path, str]]) -> None:
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zf:
        for src, rel in items:
            zf.write(src, rel)
        zf.writestr("data/.gitkeep", "")


def write_targz(target: Path, items: list[tuple[Path, str]]) -> None:
    def reset(ti: tarfile.TarInfo) -> tarfile.TarInfo:
        ti.uid = ti.gid = 0
        ti.uname = ti.gname = ""
        if ti.name.endswith("start.sh"):
            ti.mode = 0o755
        elif ti.isdir():
            ti.mode = 0o755
        else:
            ti.mode = 0o644
        return ti

    with tarfile.open(target, "w:gz") as tf:
        for src, rel in items:
            tf.add(src, arcname=rel, filter=reset)

        # 空 data/ 占位（tar 里显式建目录）
        info = tarfile.TarInfo("data")
        info.type = tarfile.DIRTYPE
        info.mode = 0o755
        tf.addfile(info)
        keep = tarfile.TarInfo("data/.gitkeep")
        keep.size = 0
        keep.mode = 0o644
        tf.addfile(keep, io.BytesIO(b""))


def main() -> int:
    ap = argparse.ArgumentParser(description="打包 SIK 发行包")
    ap.add_argument("--version", default=None, help="覆盖版本号（默认读 settings.app_version）")
    ap.add_argument("--out", default=str(PROJECT_DIR / "dist"), help="输出目录")
    ap.add_argument("--check-only", action="store_true", help="只做打包前检查，不产出文件")
    args = ap.parse_args()

    version = args.version or read_version()
    out_dir = Path(args.out).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)

    print(f"[打包] 版本 {version}")
    ok = check()
    if args.check_only:
        return 0 if ok else 1
    if not ok:
        print("[打包] 检查未通过；仍继续（--check-only 可只看检查结果）")

    items = iter_files()
    print(f"[打包] 文件数 {len(items)}")

    targets = [
        (out_dir / f"SIK-{version}-win64.zip", write_zip),
        (out_dir / f"SIK-{version}-macos.tar.gz", write_targz),
        (out_dir / f"SIK-{version}-linux.tar.gz", write_targz),
    ]
    for path, writer in targets:
        writer(path, items)
        print(f"[打包] {path.name}  {path.stat().st_size / 1024 / 1024:.2f} MB")

    print("[打包] 完成。可选：docker build -t sik:%s . && docker save -o dist/sik-%s-image.tar sik:%s"
          % (version, version, version))
    return 0


if __name__ == "__main__":
    sys.exit(main())
