"""A small JSON-over-HTTPS client for an OpenAI-compatible model gateway (ADR-052).

Standard library only (urllib in a worker thread), so the optional model gateway adds no runtime
dependency. TLS uses the system certificate store (on Windows that includes a company's root
certificates) or FINWOVEN_LLM_CA_BUNDLE. Proxy variables (HTTPS_PROXY) are honoured by urllib.

The API key is only ever placed in the Authorization header. Errors carry a short kind and the
HTTP status, never the key, the request body or the response body.
"""

from __future__ import annotations

import asyncio
import json
import ssl
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

MAX_RESPONSE_BYTES = 1_000_000


class GatewayError(Exception):
    """A failed gateway call. `kind` is one of: network, timeout, http, invalid_response."""

    def __init__(self, kind: str, status: int | None = None) -> None:
        super().__init__(f"model gateway call failed: {kind}" + (f" ({status})" if status else ""))
        self.kind = kind
        self.status = status


@dataclass(frozen=True)
class GatewayResponse:
    status: int
    headers: dict[str, str]
    body: Any


def _ssl_context(ca_bundle: str) -> ssl.SSLContext:
    ctx = ssl.create_default_context(cafile=ca_bundle or None)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx


def _request(
    method: str, url: str, api_key: str, body: Any, *, timeout: float, ca_bundle: str
) -> GatewayResponse:
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method)  # noqa: S310 - URL validated in settings
    req.add_header("Authorization", f"Bearer {api_key}")
    req.add_header("Accept", "application/json")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    context = _ssl_context(ca_bundle) if url.startswith("https://") else None
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=context) as resp:  # noqa: S310
            raw = resp.read(MAX_RESPONSE_BYTES + 1)
            status = resp.status
            headers = {k.lower(): v for k, v in resp.headers.items()}
    except urllib.error.HTTPError as exc:
        raise GatewayError("http", exc.code) from None
    except TimeoutError:
        raise GatewayError("timeout") from None
    except urllib.error.URLError as exc:
        kind = "timeout" if isinstance(exc.reason, TimeoutError) else "network"
        raise GatewayError(kind) from None
    except OSError:
        raise GatewayError("network") from None
    if len(raw) > MAX_RESPONSE_BYTES:
        raise GatewayError("invalid_response", status)
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except UnicodeDecodeError, json.JSONDecodeError:
        raise GatewayError("invalid_response", status) from None
    return GatewayResponse(status, headers, parsed)


class GatewayClient:
    def __init__(self, base_url: str, api_key: str, *, timeout: float, ca_bundle: str = "") -> None:
        self._base = base_url.rstrip("/")
        self._key = api_key
        self._timeout = timeout
        self._ca = ca_bundle

    def __repr__(self) -> str:  # never show the key
        return f"GatewayClient(base_url={self._base!r})"

    async def post(self, path: str, body: dict[str, Any]) -> GatewayResponse:
        return await asyncio.to_thread(
            _request,
            "POST",
            self._base + path,
            self._key,
            body,
            timeout=self._timeout,
            ca_bundle=self._ca,
        )

    async def get(self, path: str) -> GatewayResponse:
        return await asyncio.to_thread(
            _request,
            "GET",
            self._base + path,
            self._key,
            None,
            timeout=self._timeout,
            ca_bundle=self._ca,
        )
