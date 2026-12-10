"""`dev.py llm-check`: check the optional model gateway (ADR-052) with one tiny prompt.

- `llm-check --models` lists the gateway's model ids (GET /models). It needs only
  FINWOVEN_LLM_BASE_URL and FINWOVEN_LLM_API_KEY, spends nothing, and works while disabled, so it
  also confirms the base URL.
- `llm-check` (needs FINWOVEN_LLM_ENABLED=true) confirms the configured model is listed, prints
  the gateway's own prices when it publishes them, sends one tiny prompt counted against the
  spend cap, and prints the reply, tokens, cost and total spend.

Never prints the key. Exit codes: 0 ok, 1 failed, 2 not configured.
"""

from __future__ import annotations

import asyncio
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlsplit

from app.assistant.llm import GatewayAdapter
from app.assistant.llm_budget import CapReached, PgSpendLedger, micro_to_usd
from app.assistant.llm_client import GatewayClient, GatewayError
from app.core.db import create_engine_for
from app.core.loop import loop_factory
from app.core.settings import Settings, get_settings

CHECK_PROMPT = "Reply with the single word: ready"

HINTS = {
    401: "the gateway refused the key: check FINWOVEN_LLM_API_KEY in .env (or rotate it)",
    403: "the key is not allowed to use this model or endpoint",
    404: "endpoint not found: FINWOVEN_LLM_BASE_URL usually ends in /v1",
    429: "rate limit or quota reached at the gateway",
}


def _explain(exc: GatewayError) -> str:
    if exc.kind == "http" and exc.status in HINTS:
        return f"HTTP {exc.status}: {HINTS[exc.status]}"
    if exc.kind == "http":
        return f"HTTP {exc.status} from the gateway"
    if exc.kind == "timeout":
        return "timed out (raise FINWOVEN_LLM_TIMEOUT_SECONDS, or check VPN/proxy)"
    if exc.kind == "network":
        return "could not connect (check the URL, VPN, HTTPS_PROXY or FINWOVEN_LLM_CA_BUNDLE)"
    return "the gateway's reply was not the expected JSON (is this an OpenAI-compatible URL?)"


def _client(settings: Settings) -> GatewayClient:
    return GatewayClient(
        settings.llm_base_url,
        settings.llm_api_key.get_secret_value(),
        timeout=settings.llm_timeout_seconds,
        ca_bundle=settings.llm_ca_bundle,
    )


def _model_ids(body: Any) -> list[str]:
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, list):
        raise GatewayError("invalid_response")
    return sorted(str(m["id"]) for m in data if isinstance(m, dict) and "id" in m)


def _per_mtok(value: Any) -> str | None:
    try:
        d = Decimal(str(value)) * 1_000_000
    except InvalidOperation:
        return None
    return f"{d.normalize():f}" if d.is_finite() and d >= 0 else None


async def _published_prices(client: GatewayClient, model: str) -> tuple[str, str] | None:
    """LiteLLM-style gateways publish per-token prices at /model/info; others may not."""
    try:
        resp = await client.get("/model/info")
    except GatewayError:
        return None
    data = resp.body.get("data") if isinstance(resp.body, dict) else None
    for entry in data if isinstance(data, list) else []:
        if not isinstance(entry, dict) or entry.get("model_name") != model:
            continue
        info = entry.get("model_info") or {}
        i = _per_mtok(info.get("input_cost_per_token"))
        o = _per_mtok(info.get("output_cost_per_token"))
        if i is not None and o is not None:
            return i, o
    return None


async def _list_models(settings: Settings) -> int:
    try:
        ids = _model_ids((await _client(settings).get("/models")).body)
    except GatewayError as exc:
        print(f"FAILED listing models: {_explain(exc)}")
        return 1
    print(f"Gateway answered with {len(ids)} model id(s):")
    for i in ids:
        print(f"  {i}")
    return 0


async def _check(settings: Settings) -> int:
    client = _client(settings)
    print(f"Model: {settings.llm_model}")
    try:
        ids = _model_ids((await client.get("/models")).body)
    except GatewayError as exc:
        print(f"FAILED listing models: {_explain(exc)}")
        return 1
    if settings.llm_model not in ids:
        print("FAILED: FINWOVEN_LLM_MODEL is not one of the gateway's model ids.")
        print("Run `python scripts/dev.py llm-check --models` and copy an id exactly.")
        return 1
    print("Model is listed by the gateway.")
    prices = await _published_prices(client, settings.llm_model)
    configured = (
        f"{settings.llm_price_input_per_mtok_usd} in / {settings.llm_price_output_per_mtok_usd}"
        " out USD per million tokens"
    )
    if prices:
        print(f"Gateway prices: {prices[0]} in / {prices[1]} out USD per million tokens")
        print(f"Configured:     {configured}")
        assert settings.llm_price_input_per_mtok_usd is not None
        assert settings.llm_price_output_per_mtok_usd is not None
        if (
            Decimal(prices[0]) > settings.llm_price_input_per_mtok_usd
            or Decimal(prices[1]) > settings.llm_price_output_per_mtok_usd
        ):
            print("WARNING: configured prices are below the gateway's; the cap would undercount.")
    else:
        print(f"Gateway does not publish prices; using configured {configured}.")
    engine = create_engine_for(settings, "app")
    try:
        adapter = GatewayAdapter(settings, PgSpendLedger(engine))
        try:
            done = await adapter.complete(
                [{"role": "user", "content": CHECK_PROMPT}], purpose="check"
            )
        except CapReached as exc:
            print(
                f"STOPPED: spend cap reached ({micro_to_usd(exc.spent_micro)} of"
                f" {micro_to_usd(exc.cap_micro)} USD). Raise FINWOVEN_LLM_SPEND_CAP_USD only if"
                " your credit allows."
            )
            return 1
        except GatewayError as exc:
            print(f"FAILED test prompt: {_explain(exc)}")
            return 1
        status = await adapter.status()
    finally:
        await engine.dispose()
    reply = " ".join(done.text.split())[:60]
    print(f"Reply: {reply!r}")
    print(
        f"Tokens: {done.input_tokens} in, {done.output_tokens} out;"
        f" cost {micro_to_usd(done.cost_micro)} USD"
    )
    print(f"Spent so far: {status['spent_usd']} of {status['cap_usd']} USD cap")
    print("OK: the assistant can use this model.")
    return 0


def run(*, models: bool = False) -> int:
    settings = get_settings()
    if models:
        url = urlsplit(settings.llm_base_url)
        local = url.scheme == "http" and url.hostname in {"127.0.0.1", "localhost"}
        if (url.scheme != "https" and not local) or not settings.llm_api_key.get_secret_value():
            print("Set FINWOVEN_LLM_BASE_URL (https://...) and FINWOVEN_LLM_API_KEY in .env first.")
            return 2
        return asyncio.run(_list_models(settings), loop_factory=loop_factory())
    if not settings.llm_enabled:
        print("Model gateway: disabled (FINWOVEN_LLM_ENABLED is not true). Nothing to check.")
        return 2
    return asyncio.run(_check(settings), loop_factory=loop_factory())
