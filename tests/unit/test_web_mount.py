"""Demo-mode web serving (ADR-019): SPA fallback, static assets, CSP, no API shadowing."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from app.core.middleware import CONTENT_SECURITY_POLICY
from app.core.settings import Settings
from app.main import create_app


@pytest.fixture
def dist(tmp_path: Path) -> Path:
    root = tmp_path / "dist"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text("<!doctype html><div id=root></div>", encoding="utf-8")
    (root / "assets" / "index-abc.js").write_text("console.log(1)", encoding="utf-8")
    (root / "favicon.svg").write_text("<svg/>", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("outside dist", encoding="utf-8")
    return root


@pytest.fixture
async def client(dist: Path):
    settings = Settings(_env_file=None, serve_web=True, web_dist=dist)
    app = create_app(settings)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="https://testserver") as c:
        yield c


async def test_index_and_client_routes_serve_the_app_with_csp(client: httpx.AsyncClient) -> None:
    for path in ("/", "/customers", "/health/details"):
        r = await client.get(path)
        assert r.status_code == 200, path
        assert "id=root" in r.text
        assert r.headers["content-security-policy"] == CONTENT_SECURITY_POLICY
        assert r.headers["x-frame-options"] == "DENY"


async def test_assets_and_top_level_files_are_served(client: httpx.AsyncClient) -> None:
    r = await client.get("/assets/index-abc.js")
    assert r.status_code == 200
    assert r.text == "console.log(1)"
    assert (await client.get("/favicon.svg")).text == "<svg/>"
    assert (await client.get("/assets/missing.js")).status_code == 404


async def test_unknown_api_paths_stay_problem_json(client: httpx.AsyncClient) -> None:
    r = await client.get("/api/v1/does-not-exist")
    assert r.status_code == 404
    assert r.headers["content-type"].startswith("application/problem+json")


async def test_no_files_outside_dist(client: httpx.AsyncClient) -> None:
    for path in ("/../secret.txt", "/%2e%2e/secret.txt", "/..%2fsecret.txt"):
        r = await client.get(path)
        assert "outside dist" not in r.text, path


def test_missing_build_fails_fast(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, serve_web=True, web_dist=tmp_path / "nope")
    with pytest.raises(RuntimeError, match=r"dev\.py demo"):
        create_app(settings)
