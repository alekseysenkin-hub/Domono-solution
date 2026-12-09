import argparse
import os
import secrets
import sys
import threading
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .api import router
from .config import Settings
from .pipeline import Pipeline
from .storage import Store

PUBLIC_PATHS = {"/health"}


def create_app(settings: Settings) -> FastAPI:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    app = FastAPI(title="DOMONO Incident Reports")
    app.state.settings = settings
    app.state.store = Store(settings.recordings_dir)
    app.state.pipeline = Pipeline(app.state.store, settings)
    app.state.tasks = set()

    @app.middleware("http")
    async def require_token(request: Request, call_next):
        if request.method != "OPTIONS" and request.url.path not in PUBLIC_PATHS:
            if not secrets.compare_digest(
                request.headers.get("x-auth-token", ""), settings.auth_token
            ):
                return JSONResponse({"detail": "unauthorized"}, status_code=401)
        return await call_next(request)

    # Added last so it wraps the auth middleware: 401s still carry CORS headers.
    # Renderer origin is the Vite dev server in dev and file:// ("null") when packaged.
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"^(http://localhost:\d+|null)$",
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok"}

    app.include_router(router)

    return app


def exit_when_parent_dies() -> None:
    """Electron holds our stdin pipe open; EOF means the parent is gone (even if it crashed)."""

    def watch() -> None:
        sys.stdin.buffer.read()
        os._exit(0)

    threading.Thread(target=watch, daemon=True, name="parent-watch").start()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--data-dir", type=Path, default=None)
    parser.add_argument(
        "--watch-parent", action="store_true", help="exit when stdin closes (set by Electron)"
    )
    args = parser.parse_args()

    settings = Settings(auth_token=os.environ.get("DOMONO_AUTH_TOKEN") or secrets.token_hex(16))
    if args.watch_parent:
        exit_when_parent_dies()
    if args.data_dir:
        settings.data_dir = args.data_dir
    uvicorn.run(create_app(settings), host="127.0.0.1", port=args.port, log_level="info")


if __name__ == "__main__":
    main()
