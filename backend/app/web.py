"""Demo mode: serve the built web app from FastAPI (ADR-019).

Only enabled with FINWOVEN_SERVE_WEB=true. Hashed bundles under /assets are served as static
files; every other non-API GET returns index.html so client-side routes work on reload.
The strict CSP from RequestContextMiddleware applies to every response, including these.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.core.logging import get_logger

log = get_logger(__name__)

_RESERVED_PREFIXES = ("api/", "assets/")


def mount_web(app: FastAPI, dist: Path) -> None:
    index = dist / "index.html"
    if not index.is_file():
        raise RuntimeError(
            f"FINWOVEN_SERVE_WEB=true but {index} is missing. Run: python scripts/dev.py demo"
        )
    root = dist.resolve()
    app.mount("/assets", StaticFiles(directory=root / "assets"), name="web-assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str, request: Request) -> FileResponse:
        if path == "api" or path.startswith(_RESERVED_PREFIXES):
            raise HTTPException(status_code=404)
        candidate = (root / path).resolve() if path else index
        # Top-level files from the build (favicon etc.), never anything outside dist.
        if path and candidate.is_file() and candidate.is_relative_to(root):
            return FileResponse(candidate)
        return FileResponse(index, headers={"cache-control": "no-cache"})

    log.info("web.mounted", dist=str(root))
