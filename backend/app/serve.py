"""Run the API with uvicorn on 127.0.0.1 (`dev.py run` / `dev.py demo`)."""

from __future__ import annotations

import asyncio

import uvicorn

from app.core.loop import loop_factory
from app.core.settings import get_settings
from app.main import create_app


def main() -> None:
    settings = get_settings()
    config = uvicorn.Config(
        create_app(settings),
        host=settings.api_host,
        port=settings.api_port,
        proxy_headers=False,
        server_header=False,
        date_header=True,
        log_config=None,
        access_log=False,
        lifespan="on",
    )
    server = uvicorn.Server(config)
    asyncio.run(server.serve(), loop_factory=loop_factory())


if __name__ == "__main__":
    main()
