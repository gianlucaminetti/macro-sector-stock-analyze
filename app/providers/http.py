import asyncio
from typing import Any

import httpx

from app.config import Settings


async def get_with_retries(
    client: httpx.AsyncClient,
    settings: Settings,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    """GET idempotente con backoff limitato per rate limit ed errori temporanei."""

    last_error: Exception | None = None
    for attempt in range(settings.max_retries + 1):
        try:
            response = await client.get(url, params=params, headers=headers)
            if response.status_code not in {429, 500, 502, 503, 504}:
                response.raise_for_status()
                return response
            last_error = httpx.HTTPStatusError(
                f"HTTP {response.status_code}", request=response.request, response=response
            )
        except (httpx.HTTPError, TimeoutError) as exc:
            last_error = exc
        if attempt < settings.max_retries:
            await asyncio.sleep(min(0.5 * (2**attempt), 4.0))
    assert last_error is not None
    raise last_error
