from __future__ import annotations

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel

from app.core.middleware import RequestContextMiddleware
from app.core.problems import PROBLEM_JSON, Problem, install_problem_handlers


class Body(BaseModel):
    amount_minor: int


def _app() -> FastAPI:
    app = FastAPI()
    install_problem_handlers(app)
    app.add_middleware(RequestContextMiddleware)

    @app.get("/problem")
    async def problem() -> None:
        raise Problem(409, "conflicting thing", extra={"code": "x"})

    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("secret internal SELECT * FROM app_user")

    @app.post("/validate")
    async def validate(body: Body) -> Body:
        return body

    return app


def _client(app: FastAPI | None = None, raise_errors: bool = True) -> AsyncClient:
    transport = ASGITransport(app=app or _app(), raise_app_exceptions=raise_errors)
    return AsyncClient(transport=transport, base_url="http://t")


async def test_problem_json_shape() -> None:
    r = await _client().get("/problem")
    assert r.status_code == 409
    assert r.headers["content-type"] == PROBLEM_JSON
    body = r.json()
    assert body["type"] == "about:blank"
    assert body["title"] == "Conflict"
    assert body["status"] == 409
    assert body["detail"] == "conflicting thing"
    assert body["instance"] == "/problem"
    assert body["code"] == "x"
    assert body["request_id"] == r.headers["x-request-id"]


async def test_not_found_is_problem_json() -> None:
    r = await _client().get("/nope")
    assert r.status_code == 404
    assert r.headers["content-type"] == PROBLEM_JSON


async def test_validation_error_is_problem_json_without_input_echo() -> None:
    r = await _client().post("/validate", json={"amount_minor": "SECRET-INPUT"})
    assert r.status_code == 422
    assert r.headers["content-type"] == PROBLEM_JSON
    assert "SECRET-INPUT" not in r.text
    assert r.json()["errors"][0]["loc"] == ["body", "amount_minor"]


async def test_unhandled_error_hides_internals() -> None:
    r = await _client(raise_errors=False).get("/boom")
    assert r.status_code == 500
    assert r.headers["content-type"] == PROBLEM_JSON
    assert "SELECT" not in r.text
    assert "RuntimeError" not in r.text


async def test_request_id_propagated_when_valid() -> None:
    r = await _client().get("/problem", headers={"x-request-id": "abcDEF12-345"})
    assert r.headers["x-request-id"] == "abcDEF12-345"
    r = await _client().get("/problem", headers={"x-request-id": "bad id<script>"})
    assert r.headers["x-request-id"] != "bad id<script>"


async def test_security_headers_present() -> None:
    r = await _client().get("/problem")
    csp = r.headers["content-security-policy"]
    assert "default-src 'self'" in csp
    assert "unsafe-inline" not in csp
    assert "frame-ancestors 'none'" in csp
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert r.headers["cross-origin-opener-policy"] == "same-origin"
