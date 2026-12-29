from __future__ import annotations

import math
import threading
import time
from statistics import pstdev
from typing import Any, Callable, Protocol

from app.config import Settings
from app.providers.base import DataProvider, ProviderResult
from app.providers.ibkr_common import ibapi_installed, resolve_ibkr_port


ISHARES_BASE = "https://www.ishares.com/uk/individual/en/products"
SECTOR_ETF_CATALOG: dict[str, dict[str, Any]] = {
    "Tecnologia": {"symbol": "IUIT", "isin": "IE00B3WJKG14", "product": "280510", "name": "iShares S&P 500 Information Technology Sector UCITS ETF", "ter_pct": 0.15, "currency": "USD", "exposure": "USA"},
    "Industriali": {"symbol": "IUIS", "isin": "IE00B4LN9N13", "product": "287109", "name": "iShares S&P 500 Industrials Sector UCITS ETF", "ter_pct": 0.15, "currency": "USD", "exposure": "USA"},
    "Materiali": {"symbol": "IUMS", "isin": "IE00B4MKCJ84", "product": "287104", "name": "iShares S&P 500 Materials Sector UCITS ETF", "ter_pct": 0.15, "currency": "USD", "exposure": "USA"},
    "Consumi ciclici": {"symbol": "IUCD", "isin": "IE00B4MCHD36", "product": "280526", "name": "iShares S&P 500 Consumer Discretionary Sector UCITS ETF", "ter_pct": 0.15, "currency": "USD", "exposure": "USA"},
    "Finanziari": {"symbol": "IUFS", "isin": "IE00B4JNQZ49", "product": "280523", "name": "iShares S&P 500 Financials Sector UCITS ETF", "ter_pct": 0.15, "currency": "USD", "exposure": "USA"},
    "Energia": {"symbol": "IUES", "isin": "IE00B42NKQ00", "product": "280503", "name": "iShares S&P 500 Energy Sector UCITS ETF", "ter_pct": 0.15, "currency": "USD", "exposure": "USA"},
    "Salute": {"symbol": "IUHC", "isin": "IE00B43HR379", "product": "280507", "name": "iShares S&P 500 Health Care Sector UCITS ETF", "ter_pct": 0.15, "currency": "USD", "exposure": "USA"},
    "Consumi difensivi": {"symbol": "IUCS", "isin": "IE00B40B8R38", "product": "287102", "name": "iShares S&P 500 Consumer Staples Sector UCITS ETF", "ter_pct": 0.15, "currency": "USD", "exposure": "USA"},
    "Utilities": {"symbol": "IUUS", "isin": "IE00B4KBBD01", "product": "287115", "name": "iShares S&P 500 Utilities Sector UCITS ETF", "ter_pct": 0.15, "currency": "USD", "exposure": "USA"},
    "Comunicazioni": {"symbol": "IUCM", "isin": "IE00BDDRF478", "product": "304659", "name": "iShares S&P 500 Communication Sector UCITS ETF", "ter_pct": 0.15, "currency": "USD", "exposure": "USA"},
    "Immobiliare": {"symbol": "EXI5", "isin": "DE000A0Q4R44", "product": "251958", "name": "iShares STOXX Europe 600 Real Estate UCITS ETF (DE)", "ter_pct": 0.46, "currency": "EUR", "exposure": "Europa"},
}


class ETFMarketClientProtocol(Protocol):
    def fetch(self, catalog: list[dict[str, Any]], timeout_seconds: float) -> dict[str, Any]: ...


def _return_pct(closes: list[float], periods: int) -> float | None:
    if len(closes) <= periods or closes[-periods - 1] <= 0:
        return None
    return round((closes[-1] / closes[-periods - 1] - 1) * 100, 2)


def _percentile(values: list[float], value: float, inverse: bool = False) -> float:
    if len(values) <= 1:
        score = 50.0
    else:
        below = sum(item < value for item in values)
        equal = sum(item == value for item in values)
        score = 100 * (below + (equal - 1) / 2) / (len(values) - 1)
    return round(100 - score if inverse else score, 2)


def score_etfs(rows: list[dict[str, Any]], sector_scores: dict[str, float]) -> list[dict[str, Any]]:
    turnovers = [float(row["average_daily_turnover"]) for row in rows if isinstance(row.get("average_daily_turnover"), (int, float))]
    volatilities = [float(row["annualized_volatility_pct"]) for row in rows if isinstance(row.get("annualized_volatility_pct"), (int, float))]
    result = []
    for row in rows:
        components = {"cost": max(0.0, min(100.0, 100 - float(row["ter_pct"]) * 100))}
        if isinstance(row.get("average_daily_turnover"), (int, float)):
            components["liquidity"] = _percentile(turnovers, float(row["average_daily_turnover"]))
        if isinstance(row.get("annualized_volatility_pct"), (int, float)):
            components["volatility"] = _percentile(volatilities, float(row["annualized_volatility_pct"]), inverse=True)
        weights = {"cost": 0.5, "liquidity": 0.3, "volatility": 0.2}
        denominator = sum(weights[key] for key in components)
        efficiency = sum(components[key] * weights[key] for key in components) / denominator
        one_year = row.get("return_1y_pct")
        momentum = max(0.0, min(100.0, 50 + float(one_year))) if isinstance(one_year, (int, float)) else 50.0
        sector_score = float(sector_scores.get(row["sector"], 50.0))
        opportunity = 0.5 * sector_score + 0.3 * efficiency + 0.2 * momentum
        result.append(
            {
                **row,
                "efficiency_score": round(efficiency, 2),
                "opportunity_score": round(opportunity, 2),
                "components": {key: round(value, 2) for key, value in components.items()},
                "market_coverage": round((len(components) - 1) / 2, 2),
                "kind": "ETF UCITS settoriale; proxy investibile del settore, non replica del campione azionario dell'app.",
            }
        )
    return sorted(result, key=lambda row: (row.get("sector_rank", 999), -row["opportunity_score"]))


class TWSIBKRETFMarketClient:
    def __init__(self, host: str, port: int, client_id: int):
        self.host = host
        self.port = port
        self.client_id = client_id

    def fetch(self, catalog: list[dict[str, Any]], timeout_seconds: float) -> dict[str, Any]:
        from ibapi.client import EClient
        from ibapi.contract import Contract
        from ibapi.wrapper import EWrapper

        connected = threading.Event()
        detail_done: dict[int, threading.Event] = {}
        history_done: dict[int, threading.Event] = {}
        details: dict[int, list[Any]] = {}
        bars: dict[int, list[dict[str, Any]]] = {}
        errors: list[dict[str, Any]] = []
        informational = {2104, 2106, 2107, 2108, 2158}

        class ReadOnlyETFApp(EWrapper, EClient):
            def __init__(self):
                EClient.__init__(self, self)

            def nextValidId(self, _order_id):
                connected.set()

            def contractDetails(self, reqId, contractDetails):
                details.setdefault(reqId, []).append(contractDetails)

            def contractDetailsEnd(self, reqId):
                detail_done.setdefault(reqId, threading.Event()).set()

            def historicalData(self, reqId, bar):
                bars.setdefault(reqId, []).append(
                    {"date": str(bar.date), "close": float(bar.close), "volume": float(bar.volume)}
                )

            def historicalDataEnd(self, reqId, _start, _end):
                history_done.setdefault(reqId, threading.Event()).set()

            def error(self, reqId, *args):
                # ibapi 10.49+ includes errorTime before code/message; older builds do not.
                if len(args) >= 4:
                    _error_time, errorCode, errorString, _advanced_reject = args[:4]
                elif len(args) >= 2:
                    errorCode, errorString = args[:2]
                else:
                    return
                if errorCode not in informational:
                    errors.append({"request_id": reqId, "code": errorCode, "message": errorString})
                if errorCode in {200, 321, 366}:
                    detail_done.setdefault(reqId, threading.Event()).set()
                    history_done.setdefault(reqId, threading.Event()).set()

        app = ReadOnlyETFApp()
        app.connect(self.host, self.port, clientId=self.client_id)
        thread = threading.Thread(target=app.run, daemon=True)
        thread.start()
        if not connected.wait(timeout=min(10.0, timeout_seconds)):
            app.disconnect()
            raise TimeoutError(f"IB Gateway non raggiungibile su {self.host}:{self.port}")

        resolved: dict[int, Any] = {}
        for index, item in enumerate(catalog):
            req_id = 20000 + index
            detail_done[req_id] = threading.Event()
            contract = Contract()
            contract.secType = "STK"
            contract.exchange = "SMART"
            contract.currency = item["currency"]
            contract.secIdType = "ISIN"
            contract.secId = item["isin"]
            app.reqContractDetails(req_id, contract)
            time.sleep(0.05)
        for index, _item in enumerate(catalog):
            req_id = 20000 + index
            detail_done[req_id].wait(timeout=min(12.0, timeout_seconds))
            matches = details.get(req_id, [])
            if matches:
                resolved[index] = matches[0].contract

        for index, contract in resolved.items():
            req_id = 21000 + index
            history_done[req_id] = threading.Event()
            app.reqHistoricalData(req_id, contract, "", "1 Y", "1 day", "ADJUSTED_LAST", 1, 1, False, [])
            time.sleep(0.08)
        for index in resolved:
            req_id = 21000 + index
            history_done[req_id].wait(timeout=min(20.0, timeout_seconds))

        app.disconnect()
        thread.join(timeout=2)
        market_rows = []
        for index, item in enumerate(catalog):
            contract = resolved.get(index)
            observations = sorted(bars.get(21000 + index, []), key=lambda row: row["date"])
            closes = [row["close"] for row in observations if row["close"] > 0]
            returns = [math.log(current / previous) for previous, current in zip(closes, closes[1:]) if previous > 0 and current > 0]
            turnover = [row["close"] * row["volume"] for row in observations if row["close"] > 0 and row["volume"] > 0]
            market_rows.append(
                {
                    **item,
                    "conid": int(contract.conId) if contract else None,
                    "exchange": contract.primaryExchange if contract else None,
                    "local_symbol": contract.localSymbol if contract else None,
                    "price": closes[-1] if closes else None,
                    "price_date": observations[-1]["date"] if observations else None,
                    "return_1m_pct": _return_pct(closes, 21),
                    "return_3m_pct": _return_pct(closes, 63),
                    "return_1y_pct": _return_pct(closes, 250),
                    "annualized_volatility_pct": round(pstdev(returns) * math.sqrt(252) * 100, 2) if len(returns) >= 20 else None,
                    "average_daily_turnover": round(sum(turnover[-63:]) / len(turnover[-63:]), 2) if turnover else None,
                    "market_observation_count": len(observations),
                    "status": "disponibile" if observations else "solo anagrafica ufficiale",
                }
            )
        return {"rows": market_rows, "errors": errors}


class IBKRSectorETFProvider(DataProvider):
    name = "ibkr-sector-etfs"
    kind = "ETF UCITS settoriali e storico di mercato"

    def __init__(
        self,
        settings: Settings,
        sectors: list[dict[str, Any]],
        client_factory: Callable[[str, int, int], ETFMarketClientProtocol] = TWSIBKRETFMarketClient,
    ):
        self.settings = settings
        self.sectors = sectors
        self.client_factory = client_factory

    async def fetch(self) -> ProviderResult:
        selected = []
        sector_scores = {}
        for sector in self.sectors:
            item = SECTOR_ETF_CATALOG.get(sector.get("name"))
            if not item:
                continue
            selected.append(
                {
                    **item,
                    "sector": sector["name"],
                    "sector_rank": sector.get("rank"),
                    "sector_score": sector.get("score"),
                    "ucits": True,
                    "income_use": "Accumulating" if sector["name"] != "Immobiliare" else "Distributing",
                    "domicile": "Ireland" if sector["name"] != "Immobiliare" else "Germany",
                    "issuer": "BlackRock — iShares",
                    "source_url": f"{ISHARES_BASE}/{item['product']}",
                    "metadata_as_of": "2026-07",
                    "status": "solo anagrafica ufficiale",
                }
            )
            sector_scores[sector["name"]] = float(sector.get("score") or 50)
        if not selected:
            return ProviderResult(self.name, {"etfs": []}, False, missing=["ETF UCITS per i settori favoriti correnti"])
        if not self.settings.ibkr_enabled or not ibapi_installed():
            return ProviderResult(
                self.name,
                {"etfs": score_etfs(selected, sector_scores), "methodology": "Anagrafica ufficiale UCITS; dati di mercato IBKR non disponibili."},
                False,
                missing=["storico di mercato ETF tramite IBKR"],
            )
        try:
            port = resolve_ibkr_port(
                self.settings.ibkr_host,
                self.settings.ibkr_port,
                auto_detect=self.settings.ibkr_auto_detect_port,
            )
            client = self.client_factory(self.settings.ibkr_host, port, self.settings.ibkr_etf_client_id)
            data = await __import__("asyncio").to_thread(
                client.fetch, selected, self.settings.ibkr_etf_timeout_seconds
            )
            rows = score_etfs(data.get("rows", []), sector_scores)
            missing = [f"dati di mercato ETF: {row['symbol']}" for row in rows if row.get("status") != "disponibile"]
            return ProviderResult(
                self.name,
                {
                    "etfs": rows,
                    "methodology": "Anagrafica e TER da iShares; prezzi adjusted, volumi, rendimenti e volatilità da IBKR delayed. Score efficienza: costo 50%, liquidità 30%, volatilità 20% sui dati disponibili.",
                    "errors": data.get("errors", []),
                },
                False,
                missing=missing,
            )
        except (RuntimeError, TimeoutError, ValueError, OSError) as exc:
            fallback = score_etfs(selected, sector_scores)
            return ProviderResult(
                self.name,
                {"etfs": fallback, "methodology": "Anagrafica ufficiale UCITS; storico IBKR temporaneamente indisponibile."},
                False,
                errors=[f"ETF IBKR: {exc}"],
                missing=["storico di mercato ETF tramite IBKR"],
            )
