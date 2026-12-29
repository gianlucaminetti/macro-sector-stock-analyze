import asyncio
import csv
import io
from datetime import datetime, timezone
from typing import Any

import httpx

from app.config import Settings
from app.providers.base import DataProvider, ProviderResult
from app.providers.http import get_with_retries


def _trend(observations: list[dict[str, Any]]) -> str:
    usable = [row for row in observations if row.get("value") is not None]
    if len(usable) < 2:
        return "non determinabile"
    delta = float(usable[-1]["value"]) - float(usable[-2]["value"])
    if abs(delta) < 1e-9:
        return "stabile"
    return "in aumento" if delta > 0 else "in diminuzione"


def _indicator(
    identifier: str,
    name: str,
    unit: str,
    frequency: str,
    observations: list[dict[str, Any]],
    source: str,
    source_url: str,
    dataset_code: str,
) -> dict[str, Any]:
    observations = sorted(observations, key=lambda row: str(row["date"]))
    latest = observations[-1]
    return {
        "id": identifier,
        "name": name,
        "value": latest["value"],
        "unit": unit,
        "date": latest["date"],
        "frequency": frequency,
        "trend": _trend(observations),
        "kind": "dato numerico ufficiale",
        "source": source,
        "source_url": source_url,
        "dataset_code": dataset_code,
        "observations": observations,
    }


class ECBMacroProvider(DataProvider):
    name = "ecb"
    kind = "macro"
    base_url = "https://data-api.ecb.europa.eu/service/data"
    series = {
        "ecb_deposit_rate": (
            "Tasso sui depositi BCE",
            "FM",
            "D.U2.EUR.4F.KR.DFR.LEV",
            "% annuo",
            "giornaliera",
        ),
        "ecb_main_refinancing_rate": (
            "Tasso rifinanziamento principale BCE",
            "FM",
            "D.U2.EUR.4F.KR.MRR_FR.LEV",
            "% annuo",
            "giornaliera",
        ),
        "ecb_marginal_lending_rate": (
            "Tasso rifinanziamento marginale BCE",
            "FM",
            "D.U2.EUR.4F.KR.MLFR.LEV",
            "% annuo",
            "giornaliera",
        ),
        "eur_usd": (
            "EUR/USD di riferimento BCE",
            "EXR",
            "D.USD.EUR.SP00.A",
            "USD per EUR",
            "giornaliera",
            400,
        ),
    }

    def __init__(self, settings: Settings):
        self.settings = settings

    async def _fetch_series(self, client: httpx.AsyncClient, identifier: str, spec: tuple) -> dict:
        name, flow, key, unit, frequency, *observation_limit = spec
        response = await get_with_retries(
            client,
            self.settings,
            f"{self.base_url}/{flow}/{key}",
            params={
                "lastNObservations": observation_limit[0] if observation_limit else 2,
                "format": "csvdata",
                "detail": "dataonly",
            },
        )
        rows = list(csv.DictReader(io.StringIO(response.text.lstrip("\ufeff"))))
        observations = [
            {"date": row["TIME_PERIOD"], "value": float(row["OBS_VALUE"])}
            for row in rows
            if row.get("TIME_PERIOD") and row.get("OBS_VALUE") not in {None, ""}
        ]
        if not observations:
            raise ValueError(f"nessuna osservazione per {key}")
        return _indicator(
            identifier,
            name,
            unit,
            frequency,
            observations,
            "Banca centrale europea",
            f"https://data.ecb.europa.eu/data/datasets/{flow}/{flow}.{key}",
            f"{flow}.{key}",
        )

    async def fetch(self) -> ProviderResult:
        if not self.settings.ecb_enabled:
            return ProviderResult(self.name, {}, False, missing=list(self.series))
        errors: list[str] = []
        indicators: list[dict] = []
        try:
            async with httpx.AsyncClient(
                timeout=self.settings.request_timeout_seconds,
                follow_redirects=True,
                headers={"User-Agent": self.settings.public_api_user_agent},
            ) as client:
                results = await asyncio.gather(
                    *(self._fetch_series(client, key, spec) for key, spec in self.series.items()),
                    return_exceptions=True,
                )
            for result in results:
                if isinstance(result, Exception):
                    errors.append(f"BCE: {result}")
                else:
                    indicators.append(result)
        except Exception as exc:  # il provider non deve interrompere l'analisi
            errors.append(f"BCE non disponibile: {exc}")
        found = {row["id"] for row in indicators}
        return ProviderResult(
            self.name,
            {"indicators": indicators, "acquired_at": datetime.now(timezone.utc).isoformat()},
            False,
            errors,
            [key for key in self.series if key not in found],
        )


def _category_codes(dimension: dict[str, Any]) -> list[str]:
    index = dimension.get("category", {}).get("index", {})
    if isinstance(index, list):
        return index
    return [key for key, _ in sorted(index.items(), key=lambda pair: pair[1])]


def jsonstat_observations(payload: dict[str, Any]) -> list[dict[str, Any]]:
    ids, sizes = payload.get("id", []), payload.get("size", [])
    if not ids or not sizes or any(size == 0 for size in sizes):
        return []
    codes = [_category_codes(payload["dimension"][identifier]) for identifier in ids]
    values = payload.get("value", {})
    value_map = (
        {int(key): value for key, value in values.items()}
        if isinstance(values, dict)
        else {index: value for index, value in enumerate(values)}
    )
    rows: list[dict[str, Any]] = []
    for flat_index, value in value_map.items():
        if value is None:
            continue
        remainder = flat_index
        coordinates = [0] * len(sizes)
        for position in range(len(sizes) - 1, -1, -1):
            coordinates[position] = remainder % sizes[position]
            remainder //= sizes[position]
        row = {identifier: codes[pos][coordinates[pos]] for pos, identifier in enumerate(ids)}
        row["value"] = float(value)
        rows.append(row)
    return rows


class EurostatMacroProvider(DataProvider):
    name = "eurostat"
    kind = "macro"
    base_url = "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data"
    series = {
        "ea_inflation": (
            "Inflazione HICP area euro",
            "prc_hicp_minr",
            {"freq": "M", "unit": "RCH_A", "coicop18": "TOTAL"},
            "% a/a",
            "mensile",
        ),
        "ea_gdp_qoq": (
            "PIL reale area euro",
            "namq_10_gdp",
            {"freq": "Q", "unit": "CLV_PCH_PRE", "s_adj": "SCA", "na_item": "B1GQ"},
            "% t/t",
            "trimestrale",
        ),
        "ea_unemployment": (
            "Disoccupazione area euro",
            "une_rt_m",
            {"freq": "M", "s_adj": "SA", "age": "TOTAL", "unit": "PC_ACT", "sex": "T"},
            "% forza lavoro",
            "mensile",
        ),
        "ea_industrial_production": (
            "Produzione industriale area euro",
            "sts_inpr_m",
            {"freq": "M", "indic_bt": "PRD", "nace_r2": "B-D", "s_adj": "SCA", "unit": "PCH_PRE"},
            "% m/m",
            "mensile",
        ),
        "ea_retail_sales": (
            "Vendite al dettaglio area euro",
            "sts_trtu_m",
            {"freq": "M", "indic_bt": "VOL_SLS", "nace_r2": "G47", "s_adj": "SCA", "unit": "PCH_PRE"},
            "% m/m",
            "mensile",
        ),
    }

    def __init__(self, settings: Settings):
        self.settings = settings

    async def _fetch_series(self, client: httpx.AsyncClient, identifier: str, spec: tuple) -> dict:
        name, dataset, filters, unit, frequency = spec
        last_error: Exception | None = None
        for geo in self.settings.eurostat_geographies:
            try:
                params = {
                    "lang": "EN",
                    "geo": geo,
                    "sinceTimePeriod": str(datetime.now(timezone.utc).year - 2),
                    **filters,
                }
                response = await get_with_retries(
                    client, self.settings, f"{self.base_url}/{dataset}", params=params
                )
                payload = response.json()
                observations = [
                    {"date": row["time"], "value": row["value"]}
                    for row in jsonstat_observations(payload)
                ]
                if observations:
                    observations = sorted(observations, key=lambda row: row["date"])[-25:]
                    result = _indicator(
                        identifier,
                        name,
                        unit,
                        frequency,
                        observations,
                        "Eurostat",
                        f"https://ec.europa.eu/eurostat/databrowser/view/{dataset}/default/table?lang=en",
                        dataset,
                    )
                    result["geography"] = geo
                    result["dataset_updated_at"] = payload.get("updated")
                    return result
            except Exception as exc:
                last_error = exc
        raise ValueError(f"{dataset}: nessun dato nelle geografie configurate ({last_error})")

    async def fetch(self) -> ProviderResult:
        if not self.settings.eurostat_enabled:
            return ProviderResult(self.name, {}, False, missing=list(self.series))
        errors: list[str] = []
        indicators: list[dict] = []
        try:
            async with httpx.AsyncClient(
                timeout=self.settings.request_timeout_seconds,
                follow_redirects=True,
                headers={"User-Agent": self.settings.public_api_user_agent},
            ) as client:
                results = await asyncio.gather(
                    *(self._fetch_series(client, key, spec) for key, spec in self.series.items()),
                    return_exceptions=True,
                )
            for result in results:
                if isinstance(result, Exception):
                    errors.append(f"Eurostat: {result}")
                else:
                    indicators.append(result)
        except Exception as exc:
            errors.append(f"Eurostat non disponibile: {exc}")
        found = {row["id"] for row in indicators}
        return ProviderResult(
            self.name,
            {"indicators": indicators, "acquired_at": datetime.now(timezone.utc).isoformat()},
            False,
            errors,
            [key for key in self.series if key not in found],
        )


class WorldBankMacroProvider(DataProvider):
    name = "world_bank"
    kind = "macro strutturale"
    base_url = "https://api.worldbank.org/v2"
    series = {
        "gdp_growth_annual": ("Crescita PIL annua", "NY.GDP.MKTP.KD.ZG", "% annuo"),
        "inflation_annual": ("Inflazione CPI annua", "FP.CPI.TOTL.ZG", "% annuo"),
        "unemployment_annual": ("Disoccupazione annua", "SL.UEM.TOTL.ZS", "% forza lavoro"),
    }

    def __init__(self, settings: Settings):
        self.settings = settings

    async def _fetch_series(self, client: httpx.AsyncClient, country: str, identifier: str, spec: tuple) -> dict:
        name, code, unit = spec
        response = await get_with_retries(
            client,
            self.settings,
            f"{self.base_url}/country/{country}/indicator/{code}",
            params={"format": "json", "mrv": 2, "per_page": 10},
        )
        payload = response.json()
        rows = payload[1] if isinstance(payload, list) and len(payload) > 1 else []
        observations = [
            {"date": row["date"], "value": float(row["value"])}
            for row in reversed(rows)
            if row.get("value") is not None
        ]
        if not observations:
            raise ValueError(f"nessuna osservazione {country}/{code}")
        result = _indicator(
            f"{country.lower()}_{identifier}",
            f"{name} — {country}",
            unit,
            "annuale",
            observations,
            "World Bank Open Data",
            f"https://data.worldbank.org/indicator/{code}?locations={country}",
            code,
        )
        result["geography"] = country
        result["structural_only"] = True
        return result

    async def fetch(self) -> ProviderResult:
        expected = [f"{country.lower()}_{key}" for country in self.settings.world_bank_countries for key in self.series]
        if not self.settings.world_bank_enabled:
            return ProviderResult(self.name, {}, False, missing=expected)
        indicators: list[dict] = []
        errors: list[str] = []
        try:
            async with httpx.AsyncClient(
                timeout=self.settings.request_timeout_seconds,
                follow_redirects=True,
                headers={"User-Agent": self.settings.public_api_user_agent},
            ) as client:
                results = await asyncio.gather(
                    *(
                        self._fetch_series(client, country, key, spec)
                        for country in self.settings.world_bank_countries
                        for key, spec in self.series.items()
                    ),
                    return_exceptions=True,
                )
            for result in results:
                if isinstance(result, Exception):
                    errors.append(f"World Bank: {result}")
                else:
                    indicators.append(result)
        except Exception as exc:
            errors.append(f"World Bank non disponibile: {exc}")
        found = {row["id"] for row in indicators}
        return ProviderResult(
            self.name,
            {"indicators": indicators, "acquired_at": datetime.now(timezone.utc).isoformat()},
            False,
            errors,
            [key for key in expected if key not in found],
        )
