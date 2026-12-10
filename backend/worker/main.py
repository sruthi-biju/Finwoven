"""Worker loop: wakes on LISTEN/NOTIFY (channel finwoven_outbox), polls as fallback (ADR-020)."""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import socket
import time
import uuid

import psycopg

from app.core.db import create_engine_for
from app.core.logging import configure_logging, get_logger
from app.core.loop import loop_factory
from app.core.settings import Settings, assert_synthetic, get_settings
from app.graph.driver import create_driver
from worker import insights, research, retention
from worker.outbox import heartbeat, process_batch

log = get_logger("finwoven.worker")
CHANNEL = "finwoven_outbox"
DAILY_CHECK_SECONDS = 3600  # look for parties whose insights are from an earlier day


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
    last_daily = float("-inf")
    try:
        while not stop.is_set():
            await heartbeat(engine, settings, owner)
            result = await process_batch(engine, driver, settings, owner)
            if result.claimed:
                log.info("batch_processed", **result.__dict__)
                continue  # keep draining while there is work
            refreshed = await insights.process_refresh(engine)
            if refreshed.claimed:
                log.info("insights_refreshed", **refreshed.__dict__)
                continue
            if time.monotonic() - last_daily >= DAILY_CHECK_SECONDS:
                last_daily = time.monotonic()
                purged = await retention.purge_assistant_gaps(
                    engine, settings.assistant_gap_retention_days
                )
                if purged:
                    log.info("assistant_gaps_purged", rows=purged)
                if settings.feature_wealth:
                    refreshed_sectors = await research.refresh_dossiers(engine)
                    if refreshed_sectors:
                        log.info("sector_dossiers_refreshed", sectors=refreshed_sectors)
                keys = await retention.purge_wealth_requests(engine)
                if keys:
                    log.info("wealth_requests_purged", rows=keys)
                sessions = await retention.purge_expired_sessions(engine)
                if sessions:
                    log.info("expired_sessions_purged", rows=sessions)
                queued = await insights.enqueue_daily(engine)
                if queued:
                    log.info("insights_daily_queued", parties=queued)
                    continue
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
