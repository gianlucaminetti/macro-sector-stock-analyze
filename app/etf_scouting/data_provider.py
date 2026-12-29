from __future__ import annotations

import json
import re
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from math import isfinite
from tempfile import NamedTemporaryFile
from xml.etree import ElementTree
from pathlib import Path
from typing import Any, Protocol

from app.config import ROOT_DIR, Settings, get_settings
from app.etf_scouting.config import DataConfig
from app.etf_scouting.models import DividendEvent, ETFMarketSeries, ETFMetadata, PricePoint
from app.providers.ibkr_common import ibapi_installed, resolve_ibkr_port

try:
    from modules.http import urlopen as hub_urlopen
except ImportError:  # pragma: no cover - fallback solo se Hub non collegato
    from urllib.request import urlopen as hub_urlopen

YAHOO_CHART_BASE = "https://query1.finance.yahoo.com/v8/finance/chart/"
YAHOO_USER_AGENT = "MacroSectorStockAnalyzer-ETFScouting/1.0 (Mozilla/5.0 compatible)"
DEFAULT_CACHE_DIR = ROOT_DIR / "data" / "etf_scouting_cache"
SERIES_CACHE_VERSION = 2
_FAILED_FETCH_LOCK = threading.Lock()
_FAILED_FETCH_ATTEMPTS: dict[tuple[str, str, tuple[str, ...]], dict[str, tuple[int, float]]] = {}
_FAILED_FETCH_TTL_SECONDS = 3600.0
_SERIES_MEM_CACHE_LOCK = threading.Lock()
_SERIES_MEM_CACHE: dict[Path, tuple[int, int, int, str, datetime, ETFMarketSeries]] = {}


class PriceSourceProtocol(Protocol):
    name: str

    def fetch_series(self, etf: ETFMetadata, history_years: int, timeout_seconds: float) -> ETFMarketSeries | None: ...


ECB_FX_HISTORY_URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.xml"
ECB_FX_CACHE_PATH = DEFAULT_CACHE_DIR / "ecb_fx_hist.xml"
_ECB_FX_LOCK = threading.Lock()
_ISIN_RE = re.compile(r"^[A-Z]{2}[A-Z0-9]{10}$")
_SAFE_CACHE_KEY_RE = re.compile(r"[^A-Za-z0-9._-]+")
SUFFIX_EXCHANGES: dict[str, set[str]] = {
    ".MI": {"MIL", "XMIL", "BVME", "BVME.ETF"},
    ".DE": {"GER", "XETRA", "IBIS", "IBIS2"},
    ".AS": {"AMS", "XAMS", "AEB"},
    ".PA": {"PAR", "XPAR", "SBF", "EPA"},
    ".L": {"LSE", "LSEETF", "LON"},
    ".SW": {"EBS", "SWX", "SIX"},
}


def series_matches_requested_ticker(series: ETFMarketSeries, requested_ticker: str | None) -> bool:
    """Verifica che la serie (da cache o provider) appartenga alla sede di borsa del suffisso richiesto."""
    if not requested_ticker or "." not in requested_ticker:
        return True
    suffix = "." + requested_ticker.strip().upper().rsplit(".", 1)[1]
    allowed_ex = SUFFIX_EXCHANGES.get(suffix)
    if not allowed_ex:
        return True
    ex = (series.exchange_used or "").strip().upper()
    if ex in allowed_ex:
        return True
    tu = (series.ticker_used or "").strip().upper()
    return tu == requested_ticker.strip().upper() and not ex


def _atomic_write_bytes(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="wb", dir=target.parent, delete=False) as handle:
        temp_path = Path(handle.name)
        try:
            handle.write(data)
        except Exception:
            handle.close()
            temp_path.unlink(missing_ok=True)
            raise
    try:
        temp_path.replace(target)
    finally:
        temp_path.unlink(missing_ok=True)


def _safe_cache_stem(isin: str) -> str:
    raw = isin.strip()
    if not raw or ".." in raw or "\\" in raw:
        raise ValueError(f"Identificativo cache non valido: {isin!r}")
    cleaned = _SAFE_CACHE_KEY_RE.sub("_", raw.upper()).strip("._-")
    if not cleaned:
        raise ValueError(f"Identificativo cache non valido: {isin!r}")
    return cleaned


@lru_cache(maxsize=1)
def _load_ecb_history_cached(download_day: date) -> dict[date, dict[str, float]]:
    raw_xml: bytes | None = None
    if ECB_FX_CACHE_PATH.exists():
        try:
            mtime_day = datetime.fromtimestamp(ECB_FX_CACHE_PATH.stat().st_mtime, timezone.utc).date()
            if mtime_day >= download_day:
                raw_xml = ECB_FX_CACHE_PATH.read_bytes()
        except OSError:
            raw_xml = None
    if raw_xml is None:
        try:
            with hub_urlopen(ECB_FX_HISTORY_URL, timeout=15) as response:
                raw_xml = response.read()
            try:
                _atomic_write_bytes(ECB_FX_CACHE_PATH, raw_xml)
            except OSError:
                pass
        except Exception:
            if ECB_FX_CACHE_PATH.exists():
                raw_xml = ECB_FX_CACHE_PATH.read_bytes()
            else:
                raise
    root = ElementTree.fromstring(raw_xml)
    return {
        date.fromisoformat(node.attrib["time"]): {
            quote.attrib["currency"]: 1.0 / float(quote.attrib["rate"])
            for quote in node
        }
        for node in root.iter()
        if "time" in node.attrib
    }


def _load_ecb_history(download_day: date) -> dict[date, dict[str, float]]:
    with _ECB_FX_LOCK:
        return _load_ecb_history_cached(download_day)


def _to_eur_rate(currency: str, obs_date: date) -> float:
    raw_cur = currency.strip()
    if raw_cur.upper() == "EUR":
        return 1.0
    scale = 0.01 if raw_cur in {"GBp", "GBX", "GBx"} else 1.0
    lookup_cur = "GBP" if scale != 1.0 else raw_cur.upper()
    history = _load_ecb_history(datetime.now(timezone.utc).date())
    for lag in range(8):
        value = history.get(obs_date - timedelta(days=lag), {}).get(lookup_cur)
        if value is not None:
            return value * scale
    raise ValueError(f"Fixing storico BCE assente per {currency} al {obs_date}")


class IBKRScoutingPriceSource:
    """Fonte primaria: Interactive Brokers TWS / IB Gateway in sola lettura (ADJUSTED_LAST)."""

    name = "IBKR TWS/Gateway (ADJUSTED_LAST)"

    def __init__(self, settings: Settings):
        self.settings = settings

    def is_available(self) -> bool:
        return bool(self.settings.ibkr_enabled and ibapi_installed())

    def fetch_batch(
        self,
        etfs: list[ETFMetadata],
        history_years: int,
        timeout_seconds: float,
    ) -> tuple[dict[str, ETFMarketSeries], list[str]]:
        if not self.is_available():
            reason = (
                "IBKR disabilitato in configurazione (.env IBKR_ENABLED=false)"
                if not self.settings.ibkr_enabled
                else "Libreria ibapi non installata"
            )
            return {}, [reason]

        from ibapi.client import EClient
        from ibapi.contract import Contract
        from ibapi.wrapper import EWrapper

        connected = threading.Event()
        detail_done: dict[int, threading.Event] = {}
        history_done: dict[int, threading.Event] = {}
        details: dict[int, list[Any]] = {}
        bars: dict[int, list[dict[str, Any]]] = {}
        errors: list[str] = []
        informational = {2104, 2106, 2107, 2108, 2158}

        class ReadOnlyScoutingApp(EWrapper, EClient):
            def __init__(self) -> None:
                EClient.__init__(self, self)

            def nextValidId(self, _order_id: int) -> None:
                connected.set()

            def contractDetails(self, reqId: int, contractDetails: Any) -> None:
                details.setdefault(reqId, []).append(contractDetails)

            def contractDetailsEnd(self, reqId: int) -> None:
                detail_done.setdefault(reqId, threading.Event()).set()

            def historicalData(self, reqId: int, bar: Any) -> None:
                bars.setdefault(reqId, []).append({"date": str(bar.date), "close": float(bar.close)})

            def historicalDataEnd(self, reqId: int, _start: str, _end: str) -> None:
                history_done.setdefault(reqId, threading.Event()).set()

            def error(self, reqId: int, *args: Any) -> None:
                if len(args) >= 4:
                    _t, code, msg, _rej = args[:4]
                elif len(args) >= 2:
                    code, msg = args[:2]
                else:
                    return
                if code not in informational:
                    errors.append(f"IBKR req={reqId} code={code}: {msg}")
                if code in {162, 200, 321, 366}:
                    detail_done.setdefault(reqId, threading.Event()).set()
                    history_done.setdefault(reqId, threading.Event()).set()

        app = ReadOnlyScoutingApp()
        client_id = self.settings.ibkr_etf_client_id + 10
        port = resolve_ibkr_port(
            self.settings.ibkr_host,
            self.settings.ibkr_port,
            auto_detect=self.settings.ibkr_auto_detect_port,
        )
        thread: threading.Thread | None = None
        try:
            app.connect(self.settings.ibkr_host, port, clientId=client_id)
            thread = threading.Thread(target=app.run, daemon=True)
            thread.start()
            if not connected.wait(timeout=min(8.0, timeout_seconds)):
                return {}, [f"IBKR Gateway/TWS non raggiungibile su {self.settings.ibkr_host}:{port}"]

            deadline = time.monotonic() + timeout_seconds
            resolved: dict[int, Any] = {}
            requested_details: list[int] = []
            for idx, etf in enumerate(etfs):
                if not _ISIN_RE.fullmatch(etf.isin.strip().upper()):
                    continue
                if time.monotonic() >= deadline:
                    break
                req_id = 30000 + idx
                detail_done[req_id] = threading.Event()
                contract = Contract()
                contract.secType = "STK"
                contract.exchange = "SMART"
                contract.currency = etf.listing_currency or "EUR"
                contract.secIdType = "ISIN"
                contract.secId = etf.isin
                app.reqContractDetails(req_id, contract)
                requested_details.append(idx)
                time.sleep(0.05)

            for idx in requested_details:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                req_id = 30000 + idx
                detail_done[req_id].wait(timeout=min(10.0, remaining))
                matches = details.get(req_id, [])
                if matches:
                    preferred = next(
                        (
                            m.contract
                            for m in matches
                            if (m.contract.primaryExchange or "").upper() in {"IBIS", "IBIS2", "BVME", "BVME.ETF"}
                        ),
                        matches[0].contract,
                    )
                    resolved[idx] = preferred

            duration_str = f"{max(1, min(history_years, 15))} Y"
            requested_hist: list[int] = []
            for idx, contract in resolved.items():
                if time.monotonic() >= deadline:
                    break
                req_id = 31000 + idx
                history_done[req_id] = threading.Event()
                app.reqHistoricalData(req_id, contract, "", duration_str, "1 day", "ADJUSTED_LAST", 1, 1, False, [])
                requested_hist.append(idx)
                time.sleep(0.10)

            for idx in requested_hist:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                req_id = 31000 + idx
                history_done[req_id].wait(timeout=min(20.0, remaining))
        except Exception as exc:
            return {}, [f"Errore connessione IBKR: {exc}"]
        finally:
            try:
                app.disconnect()
            except Exception:
                pass
            if thread is not None:
                thread.join(timeout=2)

        fetched_at = datetime.now(timezone.utc).isoformat()
        results: dict[str, ETFMarketSeries] = {}

        for idx, etf in enumerate(etfs):
            contract = resolved.get(idx)
            raw_bars = bars.get(31000 + idx, [])
            if not contract or not raw_bars:
                continue
            cur = (contract.currency or "EUR").upper()
            points: list[PricePoint] = []
            for row in sorted(raw_bars, key=lambda r: r["date"]):
                raw_d = row["date"].strip().split()[0]
                try:
                    obs_d = (
                        datetime.strptime(raw_d, "%Y%m%d").date()
                        if len(raw_d) == 8 and raw_d.isdigit()
                        else date.fromisoformat(raw_d)
                    )
                except ValueError:
                    continue
                close = float(row["close"])
                if not isfinite(close) or close <= 0:
                    continue
                try:
                    fx_rate = _to_eur_rate(cur, obs_d)
                except (ValueError, OSError, ElementTree.ParseError) as exc:
                    errors.append(f"{etf.isin}: errore FX {cur}->EUR: {exc}")
                    points.clear()
                    break
                eur_val = close * fx_rate
                points.append(
                    PricePoint(
                        obs_date=obs_d,
                        adj_close_eur=eur_val,
                        raw_close_eur=0.0,  # ADJUSTED_LAST does not supply an execution price
                        original_currency=cur,
                        fx_rate_to_eur=fx_rate,
                    )
                )
            if points:
                warnings: list[str] = []
                if cur != "EUR":
                    warnings.append(f"Serie convertita da {cur} a EUR con fixing storico BCE")
                results[etf.isin] = ETFMarketSeries(
                    isin=etf.isin,
                    source=self.name,
                    ticker_used=contract.localSymbol or contract.symbol,
                    exchange_used=contract.primaryExchange or contract.exchange,
                    original_currency=cur,
                    converted_to_eur=(cur != "EUR"),
                    fx_source="Fixing storico BCE" if cur != "EUR" else None,
                    fetched_at=fetched_at,
                    points=points,
                    dividends=[],
                    confidence="alta" if cur == "EUR" else "media",
                    warnings=warnings,
                )
        return results, errors


class YahooScoutingPriceSource:
    """Fonte fallback: Yahoo Finance v8 chart API (adjclose Total Return + eventi dividendo)."""

    name = "Yahoo Finance (adjclose TR + dividendi)"

    def fetch_series(
        self,
        etf: ETFMetadata,
        history_years: int,
        timeout_seconds: float,
    ) -> ETFMarketSeries | None:
        if not etf.yahoo_tickers:
            return None
        time_range = f"{max(1, min(history_years, 15))}y"
        last_error: str | None = None
        best_series: ETFMarketSeries | None = None
        deadline = time.monotonic() + timeout_seconds

        for symbol in etf.yahoo_tickers:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                last_error = "Tempo disponibile per le quotazioni Yahoo esaurito"
                break
            encoded = urllib.parse.quote(symbol, safe="")
            url = f"{YAHOO_CHART_BASE}{encoded}?interval=1d&range={time_range}&events=div%2Csplits"
            req = urllib.request.Request(
                url,
                headers={"User-Agent": YAHOO_USER_AGENT, "Accept": "application/json,text/plain,*/*"},
            )
            try:
                with hub_urlopen(req, timeout=remaining) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                result_list = (payload.get("chart") or {}).get("result") or []
                if not result_list:
                    last_error = f"{symbol}: risposta vuota"
                    continue
                res = result_list[0]
                meta = res.get("meta") or {}
                raw_cur = str(meta.get("currency") or "").strip()
                cur = "GBX" if raw_cur in {"GBp", "GBX", "GBx"} else raw_cur.upper()
                if not cur or str(meta.get("symbol") or "").upper() != symbol.upper():
                    last_error = f"{symbol}: simbolo o valuta non confermati dalla fonte"
                    continue

                timestamps = res.get("timestamp") or []
                quote = ((res.get("indicators") or {}).get("quote") or [{}])[0]
                closes = quote.get("close") or []
                volumes = quote.get("volume") or []
                adj_list = ((res.get("indicators") or {}).get("adjclose") or [{}])[0].get("adjclose") or []

                by_date: dict[date, PricePoint] = {}
                turnovers: list[float] = []
                for i, ts in enumerate(timestamps):
                    adj_val = adj_list[i] if i < len(adj_list) else None
                    raw_val = closes[i] if i < len(closes) else None
                    if raw_val is None:
                        continue
                    adj_num = float(adj_val if adj_val is not None else raw_val)
                    raw_num = float(raw_val)
                    if not all(isfinite(price) and price > 0 for price in (adj_num, raw_num)):
                        continue
                    obs_d = datetime.fromtimestamp(ts, timezone.utc).date()
                    fx_rate = _to_eur_rate(cur, obs_d)
                    by_date[obs_d] = PricePoint(
                        obs_date=obs_d,
                        adj_close_eur=adj_num * fx_rate,
                        raw_close_eur=raw_num * fx_rate,
                        original_currency=cur,
                        fx_rate_to_eur=fx_rate,
                    )
                    vol_val = volumes[i] if i < len(volumes) else None
                    if vol_val is not None and isfinite(float(vol_val)) and float(vol_val) > 0:
                        turnovers.append(raw_num * fx_rate * float(vol_val))

                points = [by_date[d] for d in sorted(by_date)]
                if not points:
                    last_error = f"{symbol}: nessuna osservazione valida"
                    continue
                avg_turnover = round(sum(turnovers[-63:]) / len(turnovers[-63:]), 2) if turnovers else None

                raw_divs = ((res.get("events") or {}).get("dividends") or {}).values()
                dividends: list[DividendEvent] = []
                for dv in raw_divs:
                    amt = dv.get("amount")
                    dv_ts = dv.get("date")
                    if amt is None or dv_ts is None or float(amt) <= 0:
                        continue
                    div_date = datetime.fromtimestamp(dv_ts, timezone.utc).date()
                    fx_rate = _to_eur_rate(cur, div_date)
                    dividends.append(
                        DividendEvent(
                            ex_date=div_date,
                            amount_eur=float(amt) * fx_rate,
                            original_currency=cur,
                            fx_rate_to_eur=fx_rate,
                        )
                    )
                dividends.sort(key=lambda x: x.ex_date)

                warnings: list[str] = []
                if cur != "EUR":
                    warnings.append(f"Serie convertita da {cur} a EUR con fixing storico BCE")
                incomplete_adj = not adj_list or any(
                    close is not None and (i >= len(adj_list) or adj_list[i] is None)
                    for i, close in enumerate(closes)
                )
                if incomplete_adj:
                    warnings.append("Campo adjclose incompleto: usato close grezzo dove assente")

                candidate = ETFMarketSeries(
                    isin=etf.isin,
                    source=self.name,
                    ticker_used=symbol,
                    exchange_used=str(meta.get("exchangeName") or ""),
                    original_currency=cur,
                    converted_to_eur=(cur != "EUR"),
                    fx_source="Fixing storico BCE" if cur != "EUR" else None,
                    fetched_at=datetime.now(timezone.utc).isoformat(),
                    points=points,
                    dividends=dividends,
                    split_dates=sorted(
                        datetime.fromtimestamp(event["date"], timezone.utc).date()
                        for event in (res.get("events", {}).get("splits") or {}).values()
                    ),
                    has_incomplete_adj_close=incomplete_adj,
                    avg_daily_turnover_eur=avg_turnover,
                    confidence="alta" if (cur == "EUR" and not incomplete_adj) else "media",
                    warnings=warnings,
                )
                # Se la prima borsa ha già >= 5 anni di storico, usa subito; altrimenti prova eventuali altri ticker
                if candidate.history_years >= 5.0:
                    return candidate
                if best_series is None or candidate.history_years > best_series.history_years + 0.25:
                    best_series = candidate
            except Exception as exc:
                last_error = f"{symbol}: {exc}"
                continue

        if best_series is not None:
            return best_series

        return ETFMarketSeries(
            isin=etf.isin,
            source=self.name,
            ticker_used=etf.yahoo_tickers[0] if etf.yahoo_tickers else None,
            exchange_used=None,
            original_currency=etf.listing_currency,
            converted_to_eur=False,
            fx_source=None,
            fetched_at=datetime.now(timezone.utc).isoformat(),
            points=[],
            dividends=[],
            confidence="mancante",
            error=last_error,
        )


def _serialize_series(series: ETFMarketSeries) -> dict[str, Any]:
    return {
        "schema_version": SERIES_CACHE_VERSION,
        "isin": series.isin,
        "source": series.source,
        "ticker_used": series.ticker_used,
        "exchange_used": series.exchange_used,
        "original_currency": series.original_currency,
        "converted_to_eur": series.converted_to_eur,
        "fx_source": series.fx_source,
        "fetched_at": series.fetched_at,
        "confidence": series.confidence,
        "warnings": series.warnings,
        "error": series.error,
        "split_dates": [day.isoformat() for day in series.split_dates],
        "has_incomplete_adj_close": series.has_incomplete_adj_close,
        "avg_daily_turnover_eur": series.avg_daily_turnover_eur,
        "points": [
            {
                "d": p.obs_date.isoformat(),
                "a": p.adj_close_eur,
                "r": p.raw_close_eur,
                "c": p.original_currency,
                "fx": p.fx_rate_to_eur,
            }
            for p in series.points
        ],
        "dividends": [
            {"d": dv.ex_date.isoformat(), "a": dv.amount_eur, "c": dv.original_currency, "fx": dv.fx_rate_to_eur}
            for dv in series.dividends
        ],
    }


def _deserialize_series(payload: dict[str, Any]) -> ETFMarketSeries:
    legacy_ibkr = payload.get("schema_version", 1) == 1 and "ADJUSTED_LAST" in payload["source"]
    warnings = list(payload.get("warnings") or [])
    if legacy_ibkr and any(point.get("r", 0) > 0 for point in payload.get("points", [])):
        warnings.append("Cache IBKR precedente: provenienza dei prezzi di negoziazione non verificabile")
    return ETFMarketSeries(
        isin=payload["isin"],
        source=payload["source"],
        ticker_used=payload.get("ticker_used"),
        exchange_used=payload.get("exchange_used"),
        original_currency=payload.get("original_currency", "EUR"),
        converted_to_eur=bool(payload.get("converted_to_eur", False)),
        fx_source=payload.get("fx_source"),
        fetched_at=payload.get("fetched_at", ""),
        confidence=payload.get("confidence", "media"),
        warnings=warnings,
        error=payload.get("error"),
        split_dates=[date.fromisoformat(day) for day in payload.get("split_dates", [])],
        has_incomplete_adj_close=bool(
            payload.get(
                "has_incomplete_adj_close",
                any("close grezzo" in w for w in (payload.get("warnings") or [])),
            )
        ),
        avg_daily_turnover_eur=(
            float(payload["avg_daily_turnover_eur"])
            if isinstance(payload.get("avg_daily_turnover_eur"), (int, float))
            else None
        ),
        points=[
            PricePoint(
                obs_date=date.fromisoformat(p["d"]),
                adj_close_eur=float(p["a"]),
                raw_close_eur=0.0 if legacy_ibkr else float(p["r"]),
                original_currency=p.get("c", "EUR"),
                fx_rate_to_eur=float(p.get("fx", 1.0)),
            )
            for p in (payload.get("points") or [])
        ],
        dividends=[
            DividendEvent(
                ex_date=date.fromisoformat(dv["d"]),
                amount_eur=float(dv["a"]),
                original_currency=dv.get("c", "EUR"),
                fx_rate_to_eur=float(dv.get("fx", 1.0)),
            )
            for dv in (payload.get("dividends") or []) if not legacy_ibkr
        ],
    )


def slice_series_as_of(series: ETFMarketSeries, as_of: date | None) -> ETFMarketSeries:
    if as_of is None:
        return series
    sliced_points = [p for p in series.points if p.obs_date <= as_of]
    # Voce 14: avg_daily_turnover_eur è uno scalare privo di serie storica datata dei volumi,
    # quindi per qualsiasi data as_of storica non è verificabile e va azzerato in modo invariante.
    return ETFMarketSeries(
        isin=series.isin,
        source=series.source,
        ticker_used=series.ticker_used,
        exchange_used=series.exchange_used,
        original_currency=series.original_currency,
        converted_to_eur=series.converted_to_eur,
        fx_source=series.fx_source,
        fetched_at=series.fetched_at,
        points=sliced_points,
        dividends=[dv for dv in series.dividends if dv.ex_date <= as_of],
        confidence=series.confidence,
        warnings=list(series.warnings),
        error=series.error,
        split_dates=[day for day in series.split_dates if day <= as_of],
        has_incomplete_adj_close=series.has_incomplete_adj_close,
        avg_daily_turnover_eur=None,
    )


def _covers_ibkr_distribution(yahoo: ETFMarketSeries, ibkr: ETFMarketSeries) -> bool:
    return bool(
        yahoo.points and yahoo.dividends and not yahoo.has_incomplete_adj_close
        and yahoo.points[0].obs_date <= ibkr.points[0].obs_date + timedelta(days=7)
        and yahoo.points[-1].obs_date >= ibkr.points[-1].obs_date - timedelta(days=7)
        and all((b.obs_date - a.obs_date).days <= 10 for a, b in zip(yahoo.points, yahoo.points[1:]))
    )


class ETFScoutingDataProvider:
    """Orchestratore dati: cache locale -> IBKR primario -> Yahoo Finance fallback + FX BCE."""

    def __init__(
        self,
        data_config: DataConfig,
        settings: Settings | None = None,
        cache_dir: Path | None = None,
        ibkr_source: IBKRScoutingPriceSource | None = None,
        yahoo_source: YahooScoutingPriceSource | None = None,
    ):
        self.data_config = data_config
        self.settings = settings or get_settings()
        self.cache_dir = cache_dir or DEFAULT_CACHE_DIR
        self.ibkr_source = ibkr_source or IBKRScoutingPriceSource(self.settings)
        self.yahoo_source = yahoo_source or YahooScoutingPriceSource()
        self.last_deferred_isins: set[str] = set()

    def _failure_scope_key(self) -> tuple[str, str, tuple[str, ...]]:
        return (
            str(self.cache_dir.resolve()),
            self.data_config.primary_source,
            tuple(self.data_config.fallback_sources),
        )

    def _failure_ttl(self) -> float:
        return float(min(_FAILED_FETCH_TTL_SECONDS, max(60, self.data_config.cache_ttl_seconds)))

    def _get_failed_count(self, isin: str) -> int:
        scope = self._failure_scope_key()
        now = time.monotonic()
        ttl = self._failure_ttl()
        with _FAILED_FETCH_LOCK:
            bucket = _FAILED_FETCH_ATTEMPTS.get(scope)
            if not bucket:
                return 0
            entry = bucket.get(isin)
            if entry is None:
                return 0
            count, ts = entry
            if now - ts > ttl:
                bucket.pop(isin, None)
                return 0
            return count

    def _record_failure(self, isin: str) -> None:
        scope = self._failure_scope_key()
        now = time.monotonic()
        ttl = self._failure_ttl()
        with _FAILED_FETCH_LOCK:
            bucket = _FAILED_FETCH_ATTEMPTS.setdefault(scope, {})
            prev = bucket.get(isin)
            prev_count = prev[0] if (prev and now - prev[1] <= ttl) else 0
            bucket[isin] = (prev_count + 1, now)

    def _clear_failure(self, isin: str) -> None:
        scope = self._failure_scope_key()
        with _FAILED_FETCH_LOCK:
            bucket = _FAILED_FETCH_ATTEMPTS.get(scope)
            if bucket:
                bucket.pop(isin, None)

    def _cache_file(self, isin: str) -> Path:
        base = self.cache_dir.resolve()
        candidate = (base / f"{_safe_cache_stem(isin)}.json").resolve()
        if not candidate.is_relative_to(base):
            raise ValueError(f"Percorso cache fuori directory consentita per {isin!r}")
        return candidate

    def _read_cache(
        self, isin: str, allow_stale: bool = False, *, refresh_legacy_ibkr: bool = False,
    ) -> ETFMarketSeries | None:
        base = getattr(self, "_resolved_cache_dir", None)
        if base is None:
            base = self.cache_dir.resolve()
            self._resolved_cache_dir = base
        stem = _safe_cache_stem(isin)
        path = base / f"{stem}.json"
        if path.parent != base:
            raise ValueError(f"Percorso cache fuori directory consentita per {isin!r}")
        try:
            st = path.stat()
        except OSError:
            return None
        try:
            with _SERIES_MEM_CACHE_LOCK:
                mem = _SERIES_MEM_CACHE.get(path)
            if mem is not None and mem[0] == st.st_mtime_ns and mem[1] == st.st_size:
                _mtime, _size, version, source, fetched, series = mem
            else:
                payload = json.loads(path.read_text(encoding="utf-8"))
                version = payload.get("schema_version", 1)
                if version not in {1, SERIES_CACHE_VERSION}:
                    return None
                source = str(payload["source"])
                fetched = datetime.fromisoformat(payload["fetched_at"])
                series = _deserialize_series(payload)
                with _SERIES_MEM_CACHE_LOCK:
                    if len(_SERIES_MEM_CACHE) > 4000:
                        _SERIES_MEM_CACHE.clear()
                    _SERIES_MEM_CACHE[path] = (st.st_mtime_ns, st.st_size, version, source, fetched, series)

            if version not in {1, SERIES_CACHE_VERSION}:
                return None
            if refresh_legacy_ibkr and version == 1 and "ADJUSTED_LAST" in source:
                return None
            age = (datetime.now(timezone.utc) - fetched).total_seconds()
            if age <= self.data_config.cache_ttl_seconds or allow_stale:
                if series.isin != isin or (series.converted_to_eur and series.fx_source != "Fixing storico BCE"):
                    return None
                if age > self.data_config.cache_ttl_seconds:
                    return ETFMarketSeries(
                        isin=series.isin,
                        source=series.source,
                        ticker_used=series.ticker_used,
                        exchange_used=series.exchange_used,
                        original_currency=series.original_currency,
                        converted_to_eur=series.converted_to_eur,
                        fx_source=series.fx_source,
                        fetched_at=series.fetched_at,
                        points=series.points,
                        dividends=series.dividends,
                        confidence=series.confidence,
                        warnings=[*series.warnings, f"Usata cache scaduta ({int(age // 3600)}h) per indisponibilità fonte live"],
                        error=series.error,
                        split_dates=series.split_dates,
                        has_incomplete_adj_close=series.has_incomplete_adj_close,
                        avg_daily_turnover_eur=series.avg_daily_turnover_eur,
                    )
                return series
        except Exception:
            return None
        return None

    def _write_cache(self, series: ETFMarketSeries) -> None:
        if not series.points:
            return
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.cache_dir, delete=False) as handle:
            temp_path = Path(handle.name)
            try:
                json.dump(_serialize_series(series), handle, ensure_ascii=False)
            except Exception:
                handle.close()
                temp_path.unlink(missing_ok=True)
                raise
        target = self._cache_file(series.isin)
        try:
            temp_path.replace(target)
            with _SERIES_MEM_CACHE_LOCK:
                _SERIES_MEM_CACHE.pop(target, None)
        finally:
            temp_path.unlink(missing_ok=True)

    def read_cached_series(self, isin: str, as_of: date | None = None) -> ETFMarketSeries | None:
        cached = self._read_cache(isin)
        return slice_series_as_of(cached, as_of) if cached else None

    def fetch_universe_series(
        self,
        universe: list[ETFMetadata],
        *,
        as_of: date | None = None,
        force_refresh: bool = False,
        max_live_fetches: int | None = None,
        require_exact_venue: bool = False,
        exact_venue_isins: set[str] | None = None,
    ) -> tuple[dict[str, ETFMarketSeries], list[str]]:
        results: dict[str, ETFMarketSeries] = {}
        provider_notes: list[str] = []
        missing_cache: list[ETFMetadata] = []
        cached_refresh: list[ETFMetadata] = []
        use_yahoo = self.data_config.primary_source == "yahoo_finance" or (
            "yahoo_finance" in self.data_config.fallback_sources
        )

        def _requested_sym(etf: ETFMetadata) -> str | None:
            enforce = (etf.isin in exact_venue_isins) if exact_venue_isins is not None else require_exact_venue
            if enforce and len(etf.yahoo_tickers) == 1 and "." in etf.yahoo_tickers[0]:
                return etf.yahoo_tickers[0]
            return None

        for etf in universe:
            req_sym = _requested_sym(etf)
            cached = self._read_cache(
                etf.isin, refresh_legacy_ibkr=use_yahoo and etf.income_policy == "dist",
            )
            if cached and req_sym and not series_matches_requested_ticker(cached, req_sym):
                cached = None
            if not force_refresh and cached and cached.points:
                results[etf.isin] = slice_series_as_of(cached, as_of)
                continue
            if cached and cached.points:
                cached_refresh.append(etf)
            else:
                missing_cache.append(etf)

        # Voce 07: priorità assoluta alle serie mancanti in cache anche con force_refresh=True,
        # dando precedenza agli ISIN non ancora falliti rispetto a quelli con errori persistenti.
        missing_cache.sort(key=lambda e: self._get_failed_count(e.isin))
        to_fetch: list[ETFMetadata] = missing_cache + cached_refresh
        deferred: list[ETFMetadata] = []
        self.last_deferred_isins = set()
        if max_live_fetches is not None and len(to_fetch) > max_live_fetches:
            deferred = to_fetch[max_live_fetches:]
            provider_notes.append(
                f"{len(deferred)} ETF da aggiornare oltre il limite di {max_live_fetches} acquisizioni per esecuzione."
            )
            to_fetch = to_fetch[:max_live_fetches]
            for etf in deferred:
                cached = self.read_cached_series(etf.isin, as_of=as_of)
                if cached and cached.points:
                    results[etf.isin] = cached
                else:
                    self.last_deferred_isins.add(etf.isin)

        if not to_fetch:
            provider_notes.append(f"Tutti i {len(results)} ETF serviti da cache locale valida.")
            return results, provider_notes

        # 1. Primario: IBKR
        remaining: list[ETFMetadata] = list(to_fetch)
        ibkr_for_distribution: dict[str, ETFMarketSeries] = {}
        if self.data_config.primary_source == "ibkr":
            ibkr_map, ibkr_notes = self.ibkr_source.fetch_batch(
                to_fetch,
                history_years=self.data_config.history_years,
                timeout_seconds=self.data_config.ibkr_timeout_seconds,
            )
            provider_notes.extend(ibkr_notes)
            remaining = []
            for etf in to_fetch:
                req_sym = _requested_sym(etf)
                if etf.isin in ibkr_map and ibkr_map[etf.isin].points:
                    series = ibkr_map[etf.isin]
                    if req_sym and not series_matches_requested_ticker(series, req_sym):
                        remaining.append(etf)
                        continue
                    # Preserve a single listing and source for prices and corporate actions.
                    if etf.income_policy == "dist" and use_yahoo and etf.yahoo_tickers:
                        ibkr_for_distribution[etf.isin] = series
                        remaining.append(etf)
                        continue
                    self._clear_failure(etf.isin)
                    self._write_cache(series)
                    results[etf.isin] = slice_series_as_of(series, as_of)
                else:
                    remaining.append(etf)

        # 2. Yahoo Finance (primario se configurato oppure fallback)
        yahoo_errors: dict[str, ETFMarketSeries | None] = {}
        if remaining and use_yahoo:
            deadline = time.monotonic() + self.data_config.ibkr_timeout_seconds

            def fetch_yahoo(etf: ETFMetadata) -> ETFMarketSeries | None:
                available = deadline - time.monotonic()
                if available <= 0:
                    return None
                return self.yahoo_source.fetch_series(
                    etf, history_years=self.data_config.history_years, timeout_seconds=min(15.0, available),
                )

            with ThreadPoolExecutor(max_workers=min(6, len(remaining))) as pool:
                fetched_series = list(pool.map(fetch_yahoo, remaining))
            still_missing: list[ETFMetadata] = []
            if time.monotonic() >= deadline:
                provider_notes.append("Tempo di acquisizione Yahoo esaurito. Usate le serie disponibili.")
            for etf, series in zip(remaining, fetched_series):
                req_sym = _requested_sym(etf)
                if series and req_sym and not series_matches_requested_ticker(series, req_sym):
                    series = None
                baseline = ibkr_for_distribution.get(etf.isin)
                if baseline and (not series or not _covers_ibkr_distribution(series, baseline)):
                    series = baseline
                if series and series.points:
                    self._clear_failure(etf.isin)
                    self._write_cache(series)
                    results[etf.isin] = slice_series_as_of(series, as_of)
                else:
                    yahoo_errors[etf.isin] = series
                    still_missing.append(etf)
            remaining = still_missing

        # 3. Stale cache fallback o placeholder di errore per tutti gli ETF rimasti scoperti
        for etf in remaining:
            self._record_failure(etf.isin)
            req_sym = _requested_sym(etf)
            if self.data_config.allow_stale_cache_on_error:
                stale = self._read_cache(etf.isin, allow_stale=True)
                if stale and stale.points and (not req_sym or series_matches_requested_ticker(stale, req_sym)):
                    results[etf.isin] = slice_series_as_of(stale, as_of)
                    continue
            results[etf.isin] = yahoo_errors.get(etf.isin) or ETFMarketSeries(
                isin=etf.isin,
                source="nessuna fonte disponibile",
                ticker_used=None,
                exchange_used=None,
                original_currency=etf.listing_currency,
                converted_to_eur=False,
                fx_source=None,
                fetched_at=datetime.now(timezone.utc).isoformat(),
                points=[],
                dividends=[],
                confidence="mancante",
                error=f"Quotazione non disponibile sulla sede richiesta ({req_sym})" if req_sym else "Serie non ottenuta dalle fonti configurate",
            )

        return results, provider_notes
