"""A fake OpenAI-compatible model gateway for tests (ADR-052). Test double only: it listens on
127.0.0.1, answers /models, /model/info and /chat/completions from Python callables, and records
every request so tests can check what would have left the machine. Nothing calls the network."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

MODELS = ["azure/example-model-mini", "example-model-large"]


@dataclass
class Seen:
    method: str
    path: str
    headers: dict[str, str]
    body: Any


def echo_wording(body: dict[str, Any]) -> str:
    """Reword every statement as 'In short: <original>' (keeps every number and id)."""
    payload = json.loads(body["messages"][-1]["content"])
    return json.dumps(
        {
            "summary": "Here is what the records show.",
            "statements": {str(s["n"]): f"In short: {s['text']}" for s in payload["statements"]},
        }
    )


@dataclass
class FakeGateway:
    url: str = ""
    seen: list[Seen] = field(default_factory=list)
    status: int = 200
    delay: float = 0.0
    reply: Callable[[dict[str, Any]], str] = echo_wording
    usage: dict[str, int] | None = field(
        default_factory=lambda: {"prompt_tokens": 1000, "completion_tokens": 200}
    )
    cost_header: str | None = None
    prices: dict[str, float] | None = None

    def chats(self) -> list[Seen]:
        return [s for s in self.seen if s.path.endswith("/chat/completions")]


def _handler(gw: FakeGateway) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            del format, args

        def _send(self, status: int, body: Any, headers: dict[str, str] | None = None) -> None:
            raw = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(raw)

        def _record(self, body: Any) -> None:
            gw.seen.append(
                Seen(self.command, self.path, {k.lower(): v for k, v in self.headers.items()}, body)
            )

        def do_GET(self) -> None:
            self._record(None)
            if gw.status != 200:
                self._send(gw.status, {"error": {"message": "refused"}})
            elif self.path == "/v1/models":
                self._send(200, {"object": "list", "data": [{"id": m} for m in MODELS]})
            elif self.path == "/v1/model/info" and gw.prices:
                info = {
                    "input_cost_per_token": gw.prices["in"],
                    "output_cost_per_token": gw.prices["out"],
                }
                self._send(200, {"data": [{"model_name": MODELS[0], "model_info": info}]})
            else:
                self._send(404, {"error": {"message": "not found"}})

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length) or b"{}")
            self._record(body)
            if gw.delay:
                time.sleep(gw.delay)
            if self.path != "/v1/chat/completions":
                self._send(404, {"error": {"message": "not found"}})
                return
            if gw.status != 200:
                self._send(gw.status, {"error": {"message": "refused"}})
                return
            out: dict[str, Any] = {
                "id": "chatcmpl-test",
                "object": "chat.completion",
                "model": body.get("model"),
                "choices": [
                    {"index": 0, "message": {"role": "assistant", "content": gw.reply(body)}}
                ],
            }
            if gw.usage is not None:
                out["usage"] = gw.usage
            headers = {"x-litellm-response-cost": gw.cost_header} if gw.cost_header else None
            self._send(200, out, headers)

    return Handler


@contextmanager
def fake_gateway() -> Iterator[FakeGateway]:
    gw = FakeGateway()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(gw))
    server.daemon_threads = True
    gw.url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield gw
    finally:
        server.shutdown()
        server.server_close()


class MemoryLedger:
    """In-memory spend ledger (test double for PgSpendLedger)."""

    def __init__(self) -> None:
        self.rows: dict[int, dict[str, Any]] = {}

    async def spent_micro(self) -> int:
        return sum(r["cost"] for r in self.rows.values())

    async def reserve(self, model: str, purpose: str, worst_micro: int, cap_micro: int) -> int:
        from app.assistant.llm_budget import CapReached

        spent = await self.spent_micro()
        uid = len(self.rows) + 1
        refused = spent + worst_micro > cap_micro
        self.rows[uid] = {
            "model": model,
            "purpose": purpose,
            "status": "refused_cap" if refused else "reserved",
            "cost": 0 if refused else worst_micro,
            "reserved": worst_micro,
        }
        if refused:
            raise CapReached(spent, cap_micro)
        return uid

    async def settle(self, usage_id: int, **kw: Any) -> None:
        row = self.rows[usage_id]
        row["status"] = kw["status"]
        row["cost"] = kw["cost_micro"]
        row.update({k: v for k, v in kw.items() if k not in {"status", "cost_micro"}})
