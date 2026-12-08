"""Event loop selection. psycopg's async mode cannot use Windows' default ProactorEventLoop,
so every entry point on Windows runs on a SelectorEventLoop."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Callable


def loop_factory() -> Callable[[], asyncio.AbstractEventLoop] | None:
    if sys.platform == "win32":
        return asyncio.SelectorEventLoop
    return None
