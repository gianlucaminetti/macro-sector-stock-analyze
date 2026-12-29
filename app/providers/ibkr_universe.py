import asyncio
import threading
import time
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Callable, Protocol

from app.config import Settings
from app.providers.base import DataProvider, ProviderResult
from app.providers.ibkr_common import ibapi_installed, market_data_label, resolve_ibkr_port


CORE_SCAN_CODES = {
    "liquidity": {"US": "MOST_ACTIVE_USD", "EU": "MOST_ACTIVE", "CN": "MOST_ACTIVE"},
    "quality": {"US": "HIGH_RETURN_ON_EQUITY", "EU": "HIGH_RETURN_ON_EQUITY", "CN": "HIGH_RETURN_ON_EQUITY"},
    "growth": {"US": "HIGH_GROWTH_RATE", "EU": "HIGH_GROWTH_RATE", "CN": "HIGH_GROWTH_RATE"},
    "valuation": {"US": "LOW_PE_RATIO", "EU": "LOW_PE_RATIO", "CN": "LOW_PE_RATIO"},
    "margins": {"US": "SCAN_operatingMarginTTM_DESC", "EU": "SCAN_operatingMarginTTM_DESC", "CN": "SCAN_operatingMarginTTM_DESC"},
}
ANALYST_SCAN_CODES = {
    "analyst_upside": {region: "SCAN_avgAnalystTarget2PriceRatio_DESC" for region in ("US", "EU", "CN")},
    "analyst_rating": {region: "SCAN_avgRating_ASC" for region in ("US", "EU", "CN")},
    "analyst_coverage": {region: "SCAN_numRatings_DESC" for region in ("US", "EU", "CN")},
}
# Alias mantenuto per compatibilitÃ  con integrazioni che importavano il nome precedente.
SCAN_CODES = CORE_SCAN_CODES
REGIONS = {
    "US": ("STK", "STK.US.MAJOR"),
    "EU": ("STOCK.EU", "STK.EU"),
    "CN": ("STOCK.HK", "STK.HK.SEHK"),
}
ALLOWED_REGION_CURRENCIES = {
    "EU": {"EUR", "GBP", "CHF", "DKK", "NOK", "SEK", "PLN"},
    "CN": {"HKD", "CNY", "CNH"},
}


def candidate_priority(row: dict[str, Any]) -> tuple[float, ...]:
    """Dà priorità all'eccellenza in almeno uno scanner fondamentale."""
    hits = list(row.get("scan_hits", []))
    core_hits = [hit for hit in hits if hit.get("component") in CORE_SCAN_CODES]
    ranked_hits = core_hits or hits
    normalized = [
        (max(0, int(hit.get("rank", 0))) + 1) / max(1, int(hit.get("scan_limit") or 1))
        for hit in ranked_hits
    ]
    best_rank = min(normalized, default=1.0)
    average_rank = sum(normalized) / len(normalized) if normalized else 1.0
    return (
        0.0 if core_hits else 1.0,
        best_rank,
        -float(len(core_hits)),
        average_rank,
        -float(len(hits)),
    )


def parse_fundamental_ratios(value: str) -> dict[str, float | str | None]:
    parsed: dict[str, float | str | None] = {}
    for part in value.split(";"):
        if not part or "=" not in part:
            continue
        key, raw = part.split("=", 1)
        raw = raw.strip()
        if not raw:
            parsed[key] = None
            continue
        try:
            number = float(raw)
            parsed[key] = None if number in {-99999.99, -99999.0} else number
        except ValueError:
            parsed[key] = raw
    return parsed


def canonical_sector(industry: str | None) -> str | None:
    value = (industry or "").casefold()
    mapping = (
        (("technology", "tecnologia"), "Tecnologia"),
        (("financial", "finance"), "Finanziari"),
        (("health", "medical", "biotech"), "Salute"),
        (("consumer, cyclical", "consumer cyclical"), "Consumi ciclici"),
        (("consumer, non-cyclical", "consumer non-cyclical"), "Consumi difensivi"),
        (("industrial",), "Industriali"),
        (("energy", "oil", "gas"), "Energia"),
        (("utility", "utilities"), "Utilities"),
        (("basic materials", "materials"), "Materiali"),
        (("communications", "communication"), "Comunicazioni"),
        (("real estate",), "Immobiliare"),
    )
    for tokens, sector in mapping:
        if any(token in value for token in tokens):
            return sector
    return industry.strip() if industry else None


class IBKRUniverseClientProtocol(Protocol):
    def fetch(
        self,
        *,
        scanner_rows: int,
        max_symbols: int,
        min_market_cap_m: float,
        market_data_type: int,
        ratio_batch_size: int,
        timeout_seconds: float,
    ) -> dict[str, Any]: ...


class TWSIBKRUniverseClient:
    """Scanner, classificazione e ratios IBKR. Non contiene metodi di gestione ordini."""

    def __init__(self, host: str, port: int, client_id: int):
        self.host = host
        self.port = port
        self.client_id = client_id

    def fetch(
        self,
        *,
        scanner_rows: int,
        max_symbols: int,
        min_market_cap_m: float,
        market_data_type: int,
        ratio_batch_size: int,
        timeout_seconds: float,
    ) -> dict[str, Any]:
        from ibapi.client import EClient
        from ibapi.scanner import ScannerSubscription
        from ibapi.ticktype import TickTypeEnum
        from ibapi.wrapper import EWrapper

        if not hasattr(TickTypeEnum, "FUNDAMENTAL_RATIOS"):
            raise RuntimeError(
                "la TWS API installata non supporta più i Fundamental Ratios (tick 258). "
                "Il ranking IBKR fresco richiede una fonte di fondamentali alternativa."
            )

        connected = threading.Event()
        details_done = threading.Event()
        candidates: dict[int, dict[str, Any]] = {}
        scanner_ends: set[int] = set()
        scanner_rejected: set[int] = set()
        scanner_cancellations: set[int] = set()
        detail_ends: set[int] = set()
        request_scan: dict[int, tuple[str, str, str, int]] = {}
        detail_request_to_conid: dict[int, int] = {}
        ratio_request_to_conid: dict[int, int] = {}
        ratios: dict[int, str] = {}
        ratio_rejected: set[int] = set()
        market: dict[int, dict[str, Any]] = defaultdict(dict)
        errors: list[dict[str, Any]] = []
        warnings: list[dict[str, Any]] = []
        informational_codes = {2104, 2106, 2107, 2108, 2119, 2158}
        non_blocking_market_codes = {300, 354, 492, 2129, 10167}

        class ReadOnlyUniverseApp(EWrapper, EClient):
            def __init__(self):
                EClient.__init__(self, self)

            def nextValidId(self, _order_id):
                connected.set()

            def scannerData(self, reqId, rank, details, _distance, _benchmark, _projection, _legs):
                contract = details.contract
                conid = int(contract.conId)
                region, component, scan_code, scan_limit = request_scan[reqId]
                row = candidates.setdefault(
                    conid,
                    {
                        "contract": contract,
                        "conid": conid,
                        "symbol": contract.symbol,
                        "local_symbol": contract.localSymbol,
                        "currency": contract.currency,
                        "exchange": contract.exchange,
                        "primary_exchange": contract.primaryExchange,
                        "region": region,
                        "scan_hits": [],
                    },
                )
                row["scan_hits"].append(
                    {
                        "component": component,
                        "scan_code": scan_code,
                        "rank": int(rank),
                        "scan_limit": scan_limit,
                    }
                )

            def scannerDataEnd(self, reqId):
                scanner_ends.add(reqId)

            def contractDetails(self, reqId, details):
                conid = detail_request_to_conid.get(reqId)
                if conid not in candidates:
                    return
                candidates[conid].update(
                    contract=details.contract,
                    symbol=details.contract.symbol,
                    local_symbol=details.contract.localSymbol,
                    currency=details.contract.currency,
                    exchange=details.contract.exchange,
                    primary_exchange=details.contract.primaryExchange,
                    name=details.longName,
                    industry=details.industry,
                    category=details.category,
                    subcategory=details.subcategory,
                    stock_type=getattr(details, "stockType", None),
                    isin=next(
                        (item.value for item in (details.secIdList or []) if item.tag == "ISIN"), None
                    ),
                )

            def contractDetailsEnd(self, reqId):
                detail_ends.add(reqId)
                if len(detail_ends) >= len(detail_request_to_conid):
                    details_done.set()

            def tickString(self, reqId, tickType, value):
                if tickType == 47 and reqId in ratio_request_to_conid:
                    ratios[ratio_request_to_conid[reqId]] = value

            def tickPrice(self, reqId, tickType, price, _attrib):
                if reqId not in ratio_request_to_conid or price is None or price < 0:
                    return
                field = {4: "last", 9: "close", 37: "mark", 68: "last", 75: "close"}.get(tickType)
                if field:
                    market[ratio_request_to_conid[reqId]][field] = float(price)

            def tickSize(self, reqId, tickType, size):
                if reqId in ratio_request_to_conid and tickType == 21:
                    market[ratio_request_to_conid[reqId]]["average_volume_raw"] = float(size)

            def marketDataType(self, reqId, actual_type):
                if reqId in ratio_request_to_conid:
                    market[ratio_request_to_conid[reqId]]["market_data_type"] = int(actual_type)

            def error(self, reqId, *args):
                if len(args) >= 4:
                    _error_time, code, message, _advanced = args[:4]
                elif len(args) >= 2:
                    code, message = args[:2]
                else:
                    return
                error = {"request_id": reqId, "code": int(code), "message": str(message)}
                if code == 10359 and reqId in request_scan:
                    scanner_rejected.add(reqId)
                    region, _, scan_code, _ = request_scan[reqId]
                    error.update(region=region, scan_code=scan_code)
                if code == 10358 and reqId in ratio_request_to_conid:
                    ratio_rejected.add(ratio_request_to_conid[reqId])
                scanner_cancelled = (
                    (code == 365 and reqId in scanner_cancellations)
                    or (code == 162 and "cancel" in str(message).casefold())
                )
                scanner_progress = code == 165
                if code in non_blocking_market_codes:
                    warnings.append(error)
                elif code not in informational_codes and not scanner_cancelled and not scanner_progress:
                    errors.append(error)

        app = ReadOnlyUniverseApp()
        app.connect(self.host, self.port, clientId=self.client_id)
        thread = threading.Thread(target=app.run, name="ibkr-universe-read-only", daemon=True)
        thread.start()
        if not connected.wait(timeout=min(timeout_seconds, 10)):
            app.disconnect()
            raise TimeoutError(f"IB Gateway non raggiungibile su {self.host}:{self.port}")

        request_id = 5000
        # IBKR permette al massimo 10 scanner API attivi. I 15 scanner fondamentali
        # usano due batch; i 9 scanner consensus Refinitiv un terzo batch separato.
        scan_batches = (
            (("US", "EU"), CORE_SCAN_CODES),
            (("CN",), CORE_SCAN_CODES),
            (("US", "EU", "CN"), ANALYST_SCAN_CODES),
        )
        for region_batch, scan_codes in scan_batches:
            batch_request_ids: list[int] = []
            for region in region_batch:
                instrument, location = REGIONS[region]
                for component, regional_codes in scan_codes.items():
                    analyst_scan = component.startswith("analyst_")
                    scan_limit = 30 if analyst_scan else (
                        max(scanner_rows, 40) if component == "liquidity" else scanner_rows
                    )
                    scan_code = regional_codes[region]
                    scan = ScannerSubscription()
                    scan.numberOfRows = scan_limit
                    scan.instrument = instrument
                    scan.locationCode = location
                    scan.scanCode = scan_code
                    scan.stockTypeFilter = "CORP"
                    scan.marketCapAbove = min_market_cap_m
                    request_scan[request_id] = (region, component, scan_code, scan_limit)
                    batch_request_ids.append(request_id)
                    app.reqScannerSubscription(request_id, scan, [], [])
                    request_id += 1
                    time.sleep(0.04)
            deadline = time.monotonic() + min(timeout_seconds, 30)
            batch_ids = set(batch_request_ids)
            while time.monotonic() < deadline and not batch_ids.issubset(scanner_ends | scanner_rejected):
                time.sleep(0.1)
            for req_id in batch_request_ids:
                if req_id not in scanner_rejected:
                    scanner_cancellations.add(req_id)
                    app.cancelScannerSubscription(req_id)

        if not candidates:
            app.disconnect()
            thread.join(timeout=2)
            return {"instruments": [], "errors": errors, "warnings": warnings, "scan_count": len(request_scan)}

        # Favorisce i nomi presenti in più scansioni, senza perdere i primi classificati di ogni criterio.
        ordered_candidates: list[dict[str, Any]] = []
        for region in REGIONS:
            regional = [row for row in candidates.values() if row["region"] == region]
            ordered_candidates.extend(
                sorted(
                    regional,
                    key=candidate_priority,
                )[:max_symbols]
            )
        for index, row in enumerate(ordered_candidates):
            req_id = 7000 + index
            detail_request_to_conid[req_id] = row["conid"]
            app.reqContractDetails(req_id, row["contract"])
            time.sleep(0.025)
        details_done.wait(timeout=min(timeout_seconds, 30))

        enriched = []
        for row in ordered_candidates:
            if not row.get("industry") or not row.get("name"):
                continue
            allowed_currencies = ALLOWED_REGION_CURRENCIES.get(row["region"])
            if allowed_currencies and row.get("currency") not in allowed_currencies:
                continue
            row["sector"] = canonical_sector(row.get("industry"))
            if row["sector"]:
                enriched.append(row)

        # Campionamento equilibrato per regione e settore.
        region_sector_groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        for row in enriched:
            region_sector_groups[(row["region"], row["sector"])].append(row)
        selected: list[dict[str, Any]] = []
        positions: dict[tuple[str, str], int] = defaultdict(int)
        while len(selected) < max_symbols:
            added = False
            for region in REGIONS:
                sectors = sorted(
                    sector for group_region, sector in region_sector_groups if group_region == region
                )
                for sector in sectors:
                    key = (region, sector)
                    position = positions[key]
                    if position >= len(region_sector_groups[key]):
                        continue
                    selected.append(region_sector_groups[key][position])
                    positions[key] += 1
                    added = True
                    if len(selected) >= max_symbols:
                        break
                if len(selected) >= max_symbols:
                    break
            if not added:
                break

        app.reqMarketDataType(market_data_type)
        for batch_start in range(0, len(selected), ratio_batch_size):
            batch = selected[batch_start : batch_start + ratio_batch_size]
            batch_request_ids = []
            for offset, row in enumerate(batch):
                req_id = 10000 + batch_start + offset
                ratio_request_to_conid[req_id] = row["conid"]
                batch_request_ids.append(req_id)
                app.reqMktData(req_id, row["contract"], "258", False, False, [])
                time.sleep(0.025)
            deadline = time.monotonic() + min(8.0, timeout_seconds / 4)
            batch_conids = {row["conid"] for row in batch}
            while time.monotonic() < deadline and not batch_conids.issubset(ratios.keys() | ratio_rejected):
                time.sleep(0.1)
            for req_id in batch_request_ids:
                app.cancelMktData(req_id)

        app.disconnect()
        thread.join(timeout=2)

        instruments = []
        for row in selected:
            fundamental = parse_fundamental_ratios(ratios.get(row["conid"], ""))
            market_cap = fundamental.get("MKTCAP")
            if not isinstance(market_cap, (int, float)) or market_cap < min_market_cap_m:
                continue
            instruments.append(
                {
                    **{key: value for key, value in row.items() if key != "contract"},
                    "fundamentals": fundamental,
                    "fundamental_field_count": sum(value is not None for value in fundamental.values()),
                    "quote": market.get(row["conid"], {}),
                    "market_data_label": market_data_label(
                        int(market.get(row["conid"], {}).get("market_data_type", market_data_type))
                    ),
                    "source": "Interactive Brokers TWS API — scanner, ContractDetails e Fundamental Ratios 258",
                    "demo": False,
                }
            )
        selected_region_counts: dict[str, int] = defaultdict(int)
        for row in selected:
            selected_region_counts[row["region"]] += 1
        region_counts: dict[str, int] = defaultdict(int)
        for row in instruments:
            region_counts[row["region"]] += 1
        return {
            "instruments": instruments,
            "errors": errors,
            "warnings": warnings,
            "scan_count": len(request_scan),
            "candidate_count": len(candidates),
            "classified_count": len(enriched),
            "selected_count": len(selected),
            "selected_region_counts": dict(selected_region_counts),
            "region_counts": dict(region_counts),
            "coverage_regions": ["USA", "Europa", "Cina/Hong Kong"],
        }


def summarize_ibkr_universe_errors(errors: list[dict[str, Any]]) -> list[str]:
    rejected_scans: dict[str, set[str]] = defaultdict(set)
    rejected_ratios: set[int] = set()
    messages = []
    for error in errors:
        code = error["code"]
        if code == 10359 and error.get("scan_code"):
            rejected_scans[error["scan_code"]].add(error["region"])
        elif code == 10358:
            rejected_ratios.add(error["request_id"])
        else:
            messages.append(f"IBKR universe {code}: {error['message']}")
    if rejected_scans:
        scans = ", ".join(
            f"{scan_code} ({'/'.join(sorted(regions))})"
            for scan_code, regions in sorted(rejected_scans.items())
        )
        messages.append(f"IBKR 10359. Scanner rifiutati da TWS/Gateway: {scans}.")
    if rejected_ratios:
        messages.append(
            f"IBKR 10358. Fundamental Ratios (tick 258) rifiutati. "
            f"Richieste interessate: {len(rejected_ratios)}. La copertura del ranking aggiornato può ridursi. "
            "Per classificare un titolo serve la sua capitalizzazione."
        )
    return list(dict.fromkeys(messages))


class IBKRUniverseProvider(DataProvider):
    name = "ibkr-tws-universe"
    kind = "universo, settori e fondamentali"

    def __init__(
        self,
        settings: Settings,
        min_market_cap_m: float,
        client_factory: Callable[[str, int, int], IBKRUniverseClientProtocol] = TWSIBKRUniverseClient,
    ):
        self.settings = settings
        self.min_market_cap_m = min_market_cap_m
        self.client_factory = client_factory

    async def fetch(self) -> ProviderResult:
        if not self.settings.ibkr_enabled or not self.settings.ibkr_universe_enabled:
            return ProviderResult(self.name, {}, False, missing=["universo dinamico IBKR disabilitato"])
        if not ibapi_installed():
            return ProviderResult(self.name, {}, False, errors=["ibapi ufficiale non installata"], missing=["universo IBKR"])
        try:
            port = resolve_ibkr_port(
                self.settings.ibkr_host,
                self.settings.ibkr_port,
                auto_detect=self.settings.ibkr_auto_detect_port,
            )
            client = self.client_factory(
                self.settings.ibkr_host,
                port,
                self.settings.ibkr_universe_client_id,
            )
            data = await asyncio.to_thread(
                client.fetch,
                scanner_rows=self.settings.ibkr_scanner_rows,
                max_symbols=self.settings.ibkr_universe_max_symbols,
                min_market_cap_m=self.min_market_cap_m,
                market_data_type=self.settings.ibkr_market_data_type,
                ratio_batch_size=self.settings.ibkr_ratio_batch_size,
                timeout_seconds=self.settings.ibkr_universe_timeout_seconds,
            )
            data.update(
                acquired_at=datetime.now(timezone.utc).isoformat(),
                cache_status="fresh",
                methodology=(
                    f"Fino a {self.settings.ibkr_scanner_rows} risultati per scanner fondamentale "
                    "di liquidità, ROE, crescita, P/E e margine operativo e fino a 30 per scanner consensus Refinitiv "
                    "(potenziale rispetto al target, rating medio e copertura analisti) su USA, Europa e Cina/Hong Kong; "
                    f"priorità ai vertici di almeno un criterio, campionamento fino a {self.settings.ibkr_universe_max_symbols} titoli "
                    "equilibrato per regione e settore e ratios fondamentali IBKR 258. "
                    "Il campione corrente usa le risposte degli scanner e i ratios disponibili. "
                    "Shanghai/Shenzhen dirette escluse finché lo scanner Stock Connect non dispone dei permessi di mercato."
                ),
            )
            provider_errors = summarize_ibkr_universe_errors(data.pop("errors", []))
            return ProviderResult(
                self.name,
                data,
                False,
                provider_errors,
                [] if data["instruments"] else ["titoli con fondamentali IBKR sufficienti"],
            )
        except (RuntimeError, TimeoutError, ValueError, OSError) as exc:
            return ProviderResult(
                self.name,
                {},
                False,
                errors=[f"Universo dinamico IBKR non disponibile: {exc}"],
                missing=["universo dinamico USA/Europa/Cina"],
            )
