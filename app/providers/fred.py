import asyncio
from datetime import datetime, timezone

import httpx

from app.config import Settings
from app.providers.base import DataProvider, ProviderResult


class FredMacroProvider(DataProvider):
    """Adapter FRED opzionale. Non viene interrogato senza una chiave esplicita."""

    name = "fred"
    kind = "macro"
    series = {
        "fed_funds": ("Federal funds effective rate", "FEDFUNDS", "% annuo"),
        "us_cpi_index": ("Indice CPI USA", "CPIAUCSL", "indice 1982-84=100"),
        "us_unemployment": ("Disoccupazione USA", "UNRATE", "% forza lavoro"),
    }

    def __init__(self, settings: Settings):
        self.settings = settings

    async def _series(self, client: httpx.AsyncClient, key: str, spec: tuple[str, str, str]) -> tuple[str, dict]:
        name, series_id, unit = spec
        url = "https://api.stlouisfed.org/fred/series/observations"
        response = await client.get(
            url,
            params={
                "series_id": series_id,
                "api_key": self.settings.fred_api_key,
                "file_type": "json",
                "sort_order": "desc",
                "limit": 2,
            },
        )
        response.raise_for_status()
        rows = [row for row in response.json().get("observations", []) if row.get("value") != "."]
        observations = [
            {"date": row["date"], "value": float(row["value"])} for row in reversed(rows)
        ]
        latest = observations[-1]
        trend = "non determinabile"
        if len(observations) >= 2:
            delta = observations[-1]["value"] - observations[-2]["value"]
            trend = "stabile" if abs(delta) < 1e-9 else "in aumento" if delta > 0 else "in diminuzione"
        return key, {
            "id": key,
            "name": name,
            "value": latest["value"],
            "unit": unit,
            "date": latest["date"],
            "frequency": "mensile",
            "trend": trend,
            "kind": "dato numerico ufficiale",
            "source": "Federal Reserve Bank of St. Louis — FRED",
            "source_url": f"https://fred.stlouisfed.org/series/{series_id}",
            "dataset_code": series_id,
            "observations": observations,
        }

    async def fetch(self) -> ProviderResult:
        if not self.settings.fred_api_key:
            return ProviderResult(
                provider=self.name,
                data={},
                demo=False,
                missing=list(self.series),
                errors=[],
            )
        try:
            timeout = httpx.Timeout(self.settings.request_timeout_seconds)
            async with httpx.AsyncClient(timeout=timeout) as client:
                tasks = [self._series(client, key, value) for key, value in self.series.items()]
                pairs = await asyncio.gather(*tasks, return_exceptions=True)
            indicators, errors = [], []
            for item in pairs:
                if isinstance(item, Exception):
                    errors.append(str(item))
                else:
                    indicators.append(item[1])
            data = {
                "indicators": indicators,
                "acquired_at": datetime.now(timezone.utc).isoformat(),
                "notice": "This product uses the FRED® API but is not endorsed or certified by the Federal Reserve Bank of St. Louis.",
            }
            return ProviderResult(
                provider=self.name,
                data=data,
                demo=False,
                errors=errors,
                missing=[key for key in self.series if key not in {row["id"] for row in indicators}],
            )
        except (httpx.HTTPError, TimeoutError) as exc:
            return ProviderResult(
                provider=self.name,
                data={},
                demo=False,
                errors=[f"FRED non disponibile: {exc}"],
                missing=list(self.series),
            )
