"""单扩展独立运行（扩展开发调试用，不挂核心鉴权）。

用法：
    python -m app.extension.standalone <扩展目录> [--port 8620]
"""
from __future__ import annotations

import argparse
from pathlib import Path

from fastapi import FastAPI

from app.config import settings
from app.extension.loader import _load_module
from app.extension.manifest import load_manifest


def create_standalone_app(ext_dir: Path) -> FastAPI:
    ext_dir = ext_dir.resolve()
    manifest = load_manifest(ext_dir, check_dir_name=True, core_version=settings.version)
    app = FastAPI(title=f"DataHub Extension Standalone: {manifest.key}", version=manifest.version)

    backend_dir = ext_dir / "backend"
    router_file = backend_dir / "router.py"
    if router_file.is_file():
        module = _load_module(router_file, f"datahub_ext_{manifest.key.replace('-', '_')}_router")
        ext_router = getattr(module, "router", None)
        if ext_router is not None:
            app.include_router(ext_router, prefix=f"/api/extensions/{manifest.key}")

    @app.get(f"/api/extensions/{manifest.key}/health")
    def health() -> dict:
        return {"key": manifest.key, "version": manifest.version, "status": "enabled"}

    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="独立运行单个扩展")
    parser.add_argument("ext_dir", type=Path)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8620)
    args = parser.parse_args()

    import uvicorn

    uvicorn.run(create_standalone_app(args.ext_dir), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
