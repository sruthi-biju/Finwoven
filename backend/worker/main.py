"""Worker loop: wakes on LISTEN/NOTIFY (channel finwoven_outbox), polls as fallback (ADR-020)."""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import socket
import uuid

import psycopg

from app.core.db import create_engine_for
from app.core.logging import configure_logging, get_logger
from app.core.loop import loop_factory
from app.core.settings import Settings, assert_synthetic, get_settings
from app.graph.driver import create_driver
from worker.outbox import heartbeat, process_batch

log = get_logger("finwoven.worker")
CHANNEL = "finwoven_outbox"


def worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"


async def wait_for_notify(conn: psycopg.AsyncConnection, wait_seconds: float) -> bool:
    """True if a notification arrived before the timeout (False = poll fallback)."""
    async for _ in conn.notifies(timeout=wait_seconds, stop_after=1):
        return True
    return False


async def run(settings: Settings, stop: asyncio.Event, *, owner: str | None = None) -> None:
    assert_synthetic(settings)
    owner = owner or worker_id()
    engine = create_engine_for(settings, "worker")
    driver = create_driver(settings)
    listener = await psycopg.AsyncConnection.connect(
        settings.pg_conninfo("worker"), autocommit=True
    )
    await listener.execute(f"LISTEN {CHANNEL}")
    log.info("worker_started", owner=owner)
    try:
        while not stop.is_set():
            await heartbeat(engine, settings, owner)
            result = await process_batch(engine, driver, settings, owner)
            if result.claimed:
                log.info("batch_processed", **result.__dict__)
                continue  # keep draining while there is work
            notify = asyncio.ensure_future(wait_for_notify(listener, settings.worker_poll_seconds))
            stopper = asyncio.ensure_future(stop.wait())
            _done, pending = await asyncio.wait(
                {notify, stopper}, return_when=asyncio.FIRST_COMPLETED
            )
            for task in pending:
                task.cancel()
            # Let cancelled waits finish unwinding (psycopg removes its socket reader) before
            # the next iteration or listener.close(); Windows' select loop fails on a closed fd.
            await asyncio.gather(*pending, return_exceptions=True)
    finally:
        await listener.close()
        await driver.close()
        await engine.dispose()
        log.info("worker_stopped", owner=owner)


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    stop = asyncio.Event()

    async def runner() -> None:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            # Windows has no add_signal_handler; Ctrl+C raises KeyboardInterrupt instead.
            with contextlib.suppress(NotImplementedError):
                loop.add_signal_handler(sig, stop.set)
        await run(settings, stop)

    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(runner(), loop_factory=loop_factory())


if __name__ == "__main__":
    main()
