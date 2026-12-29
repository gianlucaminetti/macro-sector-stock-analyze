import asyncio
import hashlib
import html
import re
from datetime import datetime, timezone
from typing import Any

import httpx

from app.config import Settings
from app.providers.base import DataProvider, ProviderResult
from app.providers.http import get_with_retries
from app.services.fundamental_history import analyze_fundamental_history


FACT_TAGS = {
    "revenue": ("RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet", "Revenue"),
    "net_income": ("NetIncomeLoss", "ProfitLoss"),
    "operating_income": ("OperatingIncomeLoss", "ProfitLossFromOperatingActivities"),
    "assets": ("Assets",),
    "equity": ("StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest", "Equity"),
    "operating_cash_flow": ("NetCashProvidedByUsedInOperatingActivities", "CashFlowsFromUsedInOperatingActivities"),
    "capital_expenditure": ("PaymentsToAcquirePropertyPlantAndEquipment", "PurchaseOfPropertyPlantAndEquipment"),
    "diluted_eps": ("EarningsPerShareDiluted", "DilutedEarningsLossPerShare"),
}
FORMS = {"10-K", "10-Q", "8-K", "20-F", "40-F", "6-K"}
ANNUAL_FORMS = {"10-K", "10-K/A", "20-F", "20-F/A", "40-F", "40-F/A"}
INSTANT_METRICS = {"assets", "equity"}


def _risk_factor_excerpt(document: str, max_chars: int = 12000) -> str | None:
    text = re.sub(r"<[^>]+>", " ", html.unescape(document or ""))
    text = re.sub(r"\s+", " ", text).strip()
    start = re.search(r"\bitem\s+1a[.\s:–-]+risk\s+factors\b", text, flags=re.IGNORECASE)
    if not start:
        return None
    remainder = text[start.end() :]
    end = re.search(r"\bitem\s+1b[.\s:–-]+", remainder, flags=re.IGNORECASE)
    excerpt = remainder[: end.start() if end else max_chars].strip()
    return excerpt[:max_chars] or None


def _latest_annual_filing_url(cik: int, submissions: dict[str, Any]) -> str | None:
    recent = submissions.get("filings", {}).get("recent", {})
    for index, form in enumerate(recent.get("form", [])):
        if form not in {"10-K", "10-K/A", "20-F", "20-F/A", "40-F", "40-F/A"}:
            continue
        accession = recent.get("accessionNumber", [])[index]
        primary = recent.get("primaryDocument", [])[index]
        return f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace('-', '')}/{primary}"
    return None


def _latest_fact(companyfacts: dict[str, Any], tags: tuple[str, ...]) -> dict[str, Any] | None:
    candidates: list[dict[str, Any]] = []
    for taxonomy in ("us-gaap", "ifrs-full"):
        facts = companyfacts.get("facts", {}).get(taxonomy, {})
        for tag in tags:
            concept = facts.get(tag)
            if not concept:
                continue
            for unit, values in concept.get("units", {}).items():
                for value in values:
                    if value.get("form") not in FORMS or value.get("val") is None:
                        continue
                    candidates.append(
                        {
                            "value": value["val"],
                            "unit": unit,
                            "start": value.get("start"),
                            "end": value.get("end"),
                            "filed": value.get("filed"),
                            "form": value.get("form"),
                            "fiscal_period": value.get("fp"),
                            "accession_number": value.get("accn"),
                            "taxonomy": taxonomy,
                            "concept": tag,
                            "label": concept.get("label"),
                        }
                    )
    if not candidates:
        return None
    return max(candidates, key=lambda row: (row.get("filed") or "", row.get("end") or "", bool(row.get("start"))))


def _annual_history(companyfacts: dict[str, Any], max_years: int = 4) -> list[dict[str, Any]]:
    """Estrae esercizi annuali comparabili, conservando unità e provenienza XBRL."""
    by_metric: dict[str, dict[int, dict[str, Any]]] = {}
    for metric, tags in FACT_TAGS.items():
        candidates: list[dict[str, Any]] = []
        for taxonomy in ("us-gaap", "ifrs-full"):
            facts = companyfacts.get("facts", {}).get(taxonomy, {})
            for tag_priority, tag in enumerate(tags):
                concept = facts.get(tag)
                if not concept:
                    continue
                for unit, values in concept.get("units", {}).items():
                    for value in values:
                        if value.get("form") not in ANNUAL_FORMS or value.get("val") is None:
                            continue
                        start, end = value.get("start"), value.get("end")
                        if not end:
                            continue
                        if metric not in INSTANT_METRICS:
                            if not start:
                                continue
                            try:
                                duration_days = (
                                    datetime.fromisoformat(end) - datetime.fromisoformat(start)
                                ).days
                            except ValueError:
                                continue
                            if not 250 <= duration_days <= 440:
                                continue
                        # L'anno di chiusura mantiene allineate le metriche anche
                        # per esercizi non coincidenti con l'anno solare (es. gennaio).
                        fiscal_year = int(end[:4])
                        candidates.append(
                            {
                                "fiscal_year": fiscal_year,
                                "value": value["val"],
                                "unit": unit,
                                "start": start,
                                "end": end,
                                "filed": value.get("filed"),
                                "form": value.get("form"),
                                "accession_number": value.get("accn"),
                                "taxonomy": taxonomy,
                                "concept": tag,
                                "tag_priority": tag_priority,
                            }
                        )
        if not candidates:
            continue
        unit_counts: dict[str, set[int]] = {}
        for candidate in candidates:
            unit_counts.setdefault(candidate["unit"], set()).add(candidate["fiscal_year"])
        preferred_unit = max(unit_counts, key=lambda unit: (len(unit_counts[unit]), unit))
        yearly: dict[int, dict[str, Any]] = {}
        for candidate in (row for row in candidates if row["unit"] == preferred_unit):
            year = candidate["fiscal_year"]
            current = yearly.get(year)
            priority = (
                -int(candidate["tag_priority"]),
                candidate.get("filed") or "",
                candidate.get("end") or "",
            )
            current_priority = (
                -int(current["tag_priority"]),
                current.get("filed") or "",
                current.get("end") or "",
            ) if current else None
            if current is None or priority > current_priority:
                yearly[year] = candidate
        by_metric[metric] = yearly

    years = sorted({year for values in by_metric.values() for year in values})[-max_years:]
    history = []
    for year in years:
        facts = {}
        for metric, yearly in by_metric.items():
            candidate = yearly.get(year)
            if not candidate:
                continue
            facts[metric] = {
                key: value
                for key, value in candidate.items()
                if key not in {"fiscal_year", "tag_priority"}
            }
        history.append({"fiscal_year": year, "facts": facts})
    return history


def _filing_events(symbol: str, cik: int, submissions: dict[str, Any], max_items: int = 5) -> list[dict]:
    recent = submissions.get("filings", {}).get("recent", {})
    events: list[dict] = []
    for index, form in enumerate(recent.get("form", [])):
        if form not in FORMS or len(events) >= max_items:
            continue
        accession = recent.get("accessionNumber", [])[index]
        primary = recent.get("primaryDocument", [])[index]
        filing_date = recent.get("filingDate", [])[index]
        accepted = recent.get("acceptanceDateTime", [filing_date])[index] or filing_date
        url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace('-', '')}/{primary}"
        event_id = hashlib.sha256(f"{symbol}:{accession}".encode()).hexdigest()[:20]
        events.append(
            {
                "event_id": f"sec-{event_id}",
                "title": f"{symbol}: deposito {form} presso SEC/EDGAR",
                "source": "SEC EDGAR",
                "url": url,
                "author": submissions.get("name"),
                "published_at": accepted,
                "event_at": filing_date,
                "acquired_at": datetime.now(timezone.utc).isoformat(),
                "companies": [symbol],
                "sectors": [],
                "geographies": ["Stati Uniti"],
                "category": "risultati societari" if form in {"10-K", "10-Q", "20-F", "40-F", "6-K"} else "comunicato societario",
                "summary": f"Filing ufficiale {form}; il contenuto non viene interpretato automaticamente come positivo o negativo.",
                "sentiment": "non classificato",
                "relevance": 0.85 if form in {"10-K", "10-Q", "20-F", "40-F"} else 0.65,
                "source_reliability": 0.99,
                "related_urls": [],
                "kind": "deposito regolamentare verificato",
                "form": form,
                "accession_number": accession,
                "demo": False,
            }
        )
    return events


class SECEdgarProvider(DataProvider):
    name = "sec_edgar"
    kind = "fondamentali e filing"
    tickers_url = "https://www.sec.gov/files/company_tickers.json"

    def __init__(self, settings: Settings, symbols: list[str] | None = None):
        self.settings = settings
        self.symbols = list(dict.fromkeys(symbol.upper() for symbol in (symbols or [])))[: settings.sec_max_companies]

    async def _company(self, client: httpx.AsyncClient, symbol: str, cik: int, name: str) -> dict:
        cik_padded = f"{cik:010d}"
        submissions_response, facts_response = await asyncio.gather(
            get_with_retries(client, self.settings, f"https://data.sec.gov/submissions/CIK{cik_padded}.json"),
            get_with_retries(client, self.settings, f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik_padded}.json"),
        )
        submissions, companyfacts = submissions_response.json(), facts_response.json()
        facts = {metric: _latest_fact(companyfacts, tags) for metric, tags in FACT_TAGS.items()}
        annual_history = _annual_history(companyfacts)
        risk_factor_excerpt = None
        if self.settings.llm_provider == "ollama":
            annual_url = _latest_annual_filing_url(cik, submissions)
            if annual_url:
                try:
                    annual_response = await get_with_retries(client, self.settings, annual_url)
                    risk_factor_excerpt = _risk_factor_excerpt(annual_response.text)
                except Exception:
                    risk_factor_excerpt = None
        return {
            "symbol": symbol,
            "cik": cik_padded,
            "name": companyfacts.get("entityName") or name,
            "facts": facts,
            "available_fact_count": sum(value is not None for value in facts.values()),
            "annual_history": annual_history,
            "history_analysis": analyze_fundamental_history(annual_history),
            "risk_factor_excerpt": risk_factor_excerpt,
            "events": _filing_events(symbol, cik, submissions),
            "source": "SEC EDGAR XBRL",
            "source_url": f"https://www.sec.gov/edgar/browse/?CIK={cik_padded}",
            "demo": False,
            "limitation": "Valori XBRL dichiarati e ultimi quattro esercizi disponibili; nessuna interpolazione o normalizzazione automatica tra US GAAP e IFRS.",
        }

    async def fetch(self) -> ProviderResult:
        symbols = self.symbols
        if not self.settings.sec_enabled:
            return ProviderResult(self.name, {}, False, missing=["SEC disabilitato"])
        if not self.settings.sec_user_agent:
            return ProviderResult(
                self.name,
                {},
                False,
                missing=["SEC_USER_AGENT con nome applicazione e contatto"],
            )
        if not symbols:
            return ProviderResult(self.name, {}, False, missing=["shortlist dinamica SEC vuota"])
        companies: list[dict] = []
        errors: list[str] = []
        try:
            headers = {"User-Agent": self.settings.sec_user_agent, "Accept-Encoding": "gzip, deflate"}
            async with httpx.AsyncClient(
                timeout=self.settings.request_timeout_seconds, follow_redirects=True, headers=headers
            ) as client:
                mapping_response = await get_with_retries(client, self.settings, self.tickers_url)
                mapping = {
                    str(row["ticker"]).upper(): (int(row["cik_str"]), row["title"])
                    for row in mapping_response.json().values()
                }
                semaphore = asyncio.Semaphore(2)

                async def fetch_company(symbol: str) -> dict:
                    async with semaphore:
                        return await self._company(client, symbol, *mapping[symbol])

                tasks = [fetch_company(symbol) for symbol in symbols if symbol in mapping]
                missing_symbols = [symbol for symbol in symbols if symbol not in mapping]
                results = await asyncio.gather(*tasks, return_exceptions=True)
            for result in results:
                if isinstance(result, Exception):
                    errors.append(f"SEC EDGAR: {result}")
                else:
                    companies.append(result)
        except Exception as exc:
            missing_symbols = symbols
            errors.append(f"SEC EDGAR non disponibile: {exc}")
        return ProviderResult(
            self.name,
            {
                "companies": companies,
                "events": [event for company in companies for event in company["events"]],
                "acquired_at": datetime.now(timezone.utc).isoformat(),
            },
            False,
            errors,
            [f"SEC mapping/facts: {symbol}" for symbol in missing_symbols],
        )
