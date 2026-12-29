import json
from typing import Any

import httpx

from app.config import Settings
from app.providers.base import DataProvider, ProviderResult
from app.schemas import LocalLLMResponse


OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "sec": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string"},
                    "summary": {"type": "string"},
                    "factors": {"type": "array", "items": {"type": "string"}},
                    "uncertainties": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["symbol", "summary", "factors", "uncertainties"],
            },
        },
        "ecb": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "url": {"type": "string"},
                    "summary": {"type": "string"},
                    "factors": {"type": "array", "items": {"type": "string"}},
                    "uncertainties": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["url", "summary", "factors", "uncertainties"],
            },
        },
    },
    "required": ["sec", "ecb"],
}


class OllamaProvider(DataProvider):
    name = "ollama_local"
    kind = "sintesi linguistica locale non usata nello scoring"

    def __init__(
        self,
        settings: Settings,
        sec_companies: list[dict[str, Any]] | None = None,
        ecb_events: list[dict[str, Any]] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.settings = settings
        self.sec_companies = sec_companies or []
        self.ecb_events = ecb_events or []
        self.transport = transport

    def _documents(self) -> dict[str, list[dict[str, str]]]:
        sec = [
            {
                "symbol": str(company.get("symbol", "")),
                "source_url": str(company.get("source_url", "")),
                "risk_factor_excerpt": str(company.get("risk_factor_excerpt", ""))[:12000],
            }
            for company in self.sec_companies
            if company.get("risk_factor_excerpt")
        ][: self.settings.ollama_max_documents]
        ecb = [
            {
                "url": str(event.get("url", "")),
                "title": str(event.get("title", "")),
                "official_summary": str(event.get("summary", ""))[:1500],
            }
            for event in self.ecb_events
            if "Banca centrale europea" in str(event.get("source", ""))
        ][: self.settings.ollama_max_documents]
        return {"sec": sec, "ecb": ecb}

    async def fetch(self) -> ProviderResult:
        if self.settings.llm_provider != "ollama":
            return ProviderResult(self.name, {}, False, missing=["Ollama disabilitato"])
        documents = self._documents()
        if not documents["sec"] and not documents["ecb"]:
            return ProviderResult(self.name, {}, False, missing=["testi SEC/BCE da sintetizzare"])
        prompt = (
            "Sintetizza esclusivamente i fatti presenti nei documenti JSON. Non attribuire sentiment, "
            "non formulare previsioni e non colmare informazioni mancanti. Mantieni symbol e url identici. "
            "Se una conclusione non è supportata, inseriscila in uncertainties. Rispondi secondo lo schema JSON.\n\n"
            + json.dumps(documents, ensure_ascii=False)
        )
        try:
            async with httpx.AsyncClient(
                base_url=self.settings.ollama_base_url,
                timeout=self.settings.ollama_timeout_seconds,
                transport=self.transport,
            ) as client:
                response = await client.post(
                    "/api/generate",
                    json={
                        "model": self.settings.ollama_model,
                        "prompt": prompt,
                        "stream": False,
                        "format": OUTPUT_SCHEMA,
                        "options": {"temperature": 0},
                    },
                )
                response.raise_for_status()
                raw = response.json().get("response", "{}")
                parsed = LocalLLMResponse.model_validate_json(raw)
            return ProviderResult(
                self.name,
                {
                    "model": self.settings.ollama_model,
                    "endpoint": self.settings.ollama_base_url,
                    "score_dependency": False,
                    "sec": [item.model_dump() for item in parsed.sec],
                    "ecb": [item.model_dump() for item in parsed.ecb],
                },
                False,
            )
        except (httpx.HTTPError, ValueError, TypeError, json.JSONDecodeError) as exc:
            return ProviderResult(
                self.name,
                {},
                False,
                errors=[f"Ollama locale non disponibile o risposta non valida: {exc}"],
                missing=["sintesi LLM locale"],
            )
