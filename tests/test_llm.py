import json

import httpx
import pytest
from pydantic import ValidationError

from app.config import Settings
from app.providers.llm import OllamaProvider
from app.providers.sec import _risk_factor_excerpt


@pytest.mark.asyncio
async def test_ollama_provider_uses_local_structured_endpoint():
    output = {
        "sec": [{"symbol": "ABC", "summary": "Rischi operativi.", "factors": ["fornitura"], "uncertainties": []}],
        "ecb": [{"url": "https://ecb.example/item", "summary": "Decisione sui tassi.", "factors": ["inflazione"], "uncertainties": []}],
    }

    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "127.0.0.1"
        payload = json.loads(request.content)
        assert payload["stream"] is False
        assert payload["options"]["temperature"] == 0
        assert payload["format"]["type"] == "object"
        return httpx.Response(200, json={"response": json.dumps(output)})

    settings = Settings(_env_file=None, llm_provider="ollama", ollama_model="qwen2.5")
    provider = OllamaProvider(
        settings,
        sec_companies=[{"symbol": "ABC", "source_url": "https://sec.example", "risk_factor_excerpt": "Supply risk"}],
        ecb_events=[{"source": "Banca centrale europea", "url": "https://ecb.example/item", "title": "Rates", "summary": "Official"}],
        transport=httpx.MockTransport(handler),
    )
    result = await provider.fetch()
    assert result.errors == []
    assert result.data["score_dependency"] is False
    assert result.data["sec"][0]["symbol"] == "ABC"


def test_ollama_rejects_non_local_endpoint():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, ollama_base_url="https://cloud.example.com")


def test_sec_risk_factor_excerpt_is_bounded_to_item_1a():
    filing = "<h2>Item 1A. Risk Factors</h2><p>Supply chains may be disrupted.</p><h2>Item 1B. Unresolved Staff Comments</h2>Ignore"
    assert _risk_factor_excerpt(filing) == "Supply chains may be disrupted."
