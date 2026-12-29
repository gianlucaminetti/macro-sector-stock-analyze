from __future__ import annotations

import json
import re
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from math import isfinite
from pathlib import Path
from threading import Lock

from app.etf_scouting.finect import FINECT, ONVISTA, read_profiles
from app.etf_scouting.data_provider import DEFAULT_CACHE_DIR, _atomic_write_bytes, _to_eur_rate, hub_urlopen
from app.etf_scouting.models import ETFMetadata
from app.etf_scouting.official_fund_feeds import (
    AMUNDI_DE, STATE_STREET_XLSX, amundi_request, parse_amundi, parse_state_street,
)

from app.etf_scouting.xtrackers import SITE, read_xtrackers

ISHARES_PAGE = "https://www.ishares.com/uk/professionals/en/products/product-list"
ISHARES_FEED = (
    "https://www.ishares.com/varnish-api/blk-product-screener-server/api/v1/product-screener/product-data"
    "?country=gb&language=en&siteName=ishares-uk&userType=institutional"
)
ETFMCAP_FEED = "https://etfmcap.com/data/search.json"
_ISIN = re.compile(r"[A-Z]{2}[A-Z0-9]{9}[0-9]")
_FEEDS = {
    "ishares": ("iShares", ISHARES_FEED, dict),
    "etfmcap": ("ETFMCap", ETFMCAP_FEED, list),
}
_OFFICIAL_FEEDS = {
    "amundi_de": ("Amundi Germania", AMUNDI_DE),
    "state_street": ("State Street", STATE_STREET_XLSX),
}
_FEED_LOCK = Lock()


def _number(value: object, *, positive: bool = False) -> float | None:
    if type(value) not in (int, float) or not isfinite(value):
        return None
    if value < 0 or (positive and value == 0):
        return None
    return float(value)


def _date(value: object) -> date | None:
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


def _feed_has_records(payload: object, shape: type) -> bool:
    if not isinstance(payload, shape):
        return False
    rows = payload.values() if isinstance(payload, dict) else payload
    return any(isinstance(row, dict) and isinstance(row.get("isin"), str) for row in rows)


def _read_feed(key: str, cache_dir: Path, refresh: bool) -> tuple[object, date, str]:
    request_body = None
    parse = json.loads
    if key in _OFFICIAL_FEEDS:
        name, url = _OFFICIAL_FEEDS[key]
        shape = list
        if key == "amundi_de":
            url, request_body = amundi_request()
            parse = parse_amundi
        else:
            parse = parse_state_street
    else:
        name, url, shape = _FEEDS[key]
    path = cache_dir / f"{key}.json"
    now = datetime.now(timezone.utc)
    cached = None
    try:
        document = json.loads(path.read_bytes())
        downloaded = datetime.fromisoformat(document["downloaded"])
        if _feed_has_records(document["payload"], shape) and downloaded <= now:
            cached = document["payload"], downloaded
            if not refresh and now - downloaded < timedelta(hours=24):
                return document["payload"], downloaded.date(), f"{name}: cache del {downloaded.date()}."
    except (OSError, ValueError, TypeError, KeyError):
        pass

    try:
        headers = {"User-Agent": "MacroSectorStockAnalyzer-ETFScouting/1.0"}
        if request_body is not None:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=request_body, headers=headers)
        with hub_urlopen(request, timeout=8) as response:
            raw = response.read(16 * 1024 * 1024 + 1)
        if len(raw) > 16 * 1024 * 1024:
            raise ValueError("dimensione del feed inattesa")
        payload = parse(raw)
        if not _feed_has_records(payload, shape):
            raise ValueError("schema del feed non riconosciuto")
    except (OSError, ValueError):
        if cached and now - cached[1] <= timedelta(days=7):
            return cached[0], cached[1].date(), f"{name}: fonte indisponibile, usata cache del {cached[1].date()}."
        return shape(), now.date(), f"{name}: fonte indisponibile, nessuna cache recente."

    try:
        _atomic_write_bytes(path, json.dumps({"downloaded": now.isoformat(), "payload": payload}).encode())
    except OSError:
        return payload, now.date(), f"{name}: feed scaricato del {now.date()}, cache non scrivibile."
    return payload, now.date(), f"{name}: feed scaricato del {now.date()}."


def _raw(row: dict, key: str) -> object:
    field = row.get(key)
    return field.get("r") if isinstance(field, dict) else None


def _observations(ishares: dict, ish_day: date, etfmcap: list, cap_day: date, isins: set[str]) -> dict:
    output = {}
    for row in etfmcap:
        if not isinstance(row, dict):
            continue
        isin = row.get("isin")
        if not isinstance(isin, str) or isin not in isins:
            continue
        ter = _number(row.get("ter"))
        observed = _date(row.get("data_date"))
        aum_day = _date(row.get("aum_data_date")) or observed
        if aum_day is None or aum_day > cap_day or cap_day - aum_day > timedelta(days=35):
            aum_day = None
        source_url = f"https://etfmcap.com/data/etf/{isin}.json"
        result = {}
        if ter is not None:
            result["ter_pct"] = (ter, {
                "source": "ETFMCap", "source_url": source_url, "as_of": cap_day.isoformat(),
                "confidence": "media",
                "note": f"TER osservato nello snapshot. Data del record ETFMCap: {observed or 'non disponibile'}",
            })
        if aum_day and row.get("data_status") == "valid":
            aum = _number(row.get("compartment_aum_eur"), positive=True)
            scope = "fund"
            if aum is None:
                aum = _number(row.get("share_class_aum_eur"), positive=True)
                scope = "share_class"
            if aum is not None:
                scope_label = "intero comparto" if scope == "fund" else "classe"
                result["aum_eur_m"] = (aum / 1e6, {
                    "source": "ETFMCap", "source_url": source_url, "as_of": aum_day.isoformat(),
                    "confidence": "media", "scope": scope, "note": f"Valore EUR pubblicato da ETFMCap per {scope_label}",
                })
        output[isin] = result

    fx_available = True
    for row in ishares.values():
        if not isinstance(row, dict):
            continue
        isin = row.get("isin")
        views = row.get("productView")
        if not isinstance(isin, str) or isin not in isins or not isinstance(views, list) or "etf" not in views:
            continue
        result = output.setdefault(isin, {})
        url = row.get("productPageUrl")
        source_url = f"https://www.ishares.com{url}" if isinstance(url, str) and url.startswith("/uk/") else ISHARES_PAGE
        ter = _number(_raw(row, "ter"))
        if ter is not None:
            result["ter_pct"] = (ter, {
                "source": "iShares", "source_url": source_url, "as_of": ish_day.isoformat(),
                "confidence": "alta", "note": "TER osservato nel listino ufficiale",
            })
        aum = _number(_raw(row, "totalNetAssets"), positive=True)
        currency = row.get("seriesBaseCurrencyCode")
        nav_date_raw = str(_raw(row, "navAmountAsOf"))
        nav_day = _date(f"{nav_date_raw[:4]}-{nav_date_raw[4:6]}-{nav_date_raw[6:8]}")
        old_aum = result.get("aum_eur_m")
        if (
            aum is None or not nav_day or not 0 <= (ish_day - nav_day).days <= 35
            or not isinstance(currency, str) or not re.fullmatch(r"[A-Z]{3}", currency)
            or (old_aum and old_aum[1]["scope"] == "fund")
        ):
            continue
        if currency != "EUR" and not fx_available:
            continue
        try:
            rate = _to_eur_rate(currency, nav_day)
        except ValueError:
            continue
        except OSError:
            fx_available = False
            continue
        result["aum_eur_m"] = (aum * rate / 1e6, {
            "source": "iShares", "source_url": source_url, "as_of": ish_day.isoformat(),
            "confidence": "alta", "scope": "share_class",
            "note": f"Patrimonio di classe in {currency}. Cambio BCE sul riferimento NAV {nav_day}",
        })
    return output


def enrich_financial_metadata(
    universe: list[ETFMetadata], *, as_of: date | None = None, refresh: bool = False,
    cache_dir: Path = DEFAULT_CACHE_DIR / "fund_metadata",
) -> tuple[list[ETFMetadata], list[str]]:
    if as_of is not None and as_of < datetime.now(timezone.utc).date():
        return universe, ["AUM/TER: i feed correnti sono omessi per le analisi storiche."]
    missing = {etf.isin for etf in universe if etf.aum_eur_m is None or etf.ter_pct is None}
    isins = {isin for isin in missing if _ISIN.fullmatch(isin)}
    if not isins:
        return universe, []
    keys = [*_FEEDS, *_OFFICIAL_FEEDS]
    with _FEED_LOCK, ThreadPoolExecutor(max_workers=len(keys)) as pool:
        feeds = dict(zip(keys, pool.map(lambda key: _read_feed(key, cache_dir, refresh), keys)))
    ishares, ish_day, _ = feeds["ishares"]
    etfmcap, cap_day, _ = feeds["etfmcap"]
    observations = _observations(ishares, ish_day, etfmcap, cap_day, isins)
    notes = [feed[2] for feed in feeds.values()]
    enriched, baseline_gains = _apply_observations(universe, observations)
    notes.append(
        f"iShares ed ETFMCap: +{baseline_gains[0]} AUM, +{baseline_gains[1]} costi annui, "
        f"+{baseline_gains[2]} ISIN completi."
    )
    for key, (name, url) in _OFFICIAL_FEEDS.items():
        payload, downloaded, _ = feeds[key]
        enriched, gains = _apply_observations(
            enriched, _official_observations(payload, downloaded, name, url, enriched),
        )
        notes.append(f"{name}: +{gains[0]} AUM, +{gains[1]} costi annui, +{gains[2]} ISIN completi.")
    remaining = {e.isin for e in enriched if e.isin in isins and (e.aum_eur_m is None or e.ter_pct is None)}
    if remaining:
        rows, downloaded, note = read_xtrackers(remaining, cache_dir, refresh)
        enriched, gains = _apply_observations(
            enriched, _official_observations(rows, downloaded, "Xtrackers", SITE, enriched),
        )
        notes.extend([note, f"Xtrackers: +{gains[0]} AUM, +{gains[1]} costi annui, +{gains[2]} ISIN completi."])
    for name, site in (("Finect", FINECT), ("Onvista", ONVISTA)):
        residual = {e.isin for e in enriched if e.isin in isins and (e.aum_eur_m is None or e.ter_pct is None)}
        if not residual:
            break
        rows, downloaded, pending = read_profiles(residual, cache_dir, refresh, site)
        enriched, gains = _apply_observations(
            enriched, _official_observations(rows, downloaded, name, site, enriched),
        )
        notes.append(f"{name}: +{gains[0]} AUM, +{gains[1]} costi annui, +{gains[2]} ISIN completi.")
        if pending:
            notes.append(f"{name}: {pending} schede da aggiornare in background. Rieseguire lo scouting per acquisire i dati.")
    return enriched, notes


def _official_observations(rows: list, downloaded: date, name: str, url: str, universe: list[ETFMetadata]) -> dict:
    missing = {etf.isin: etf for etf in universe if etf.aum_eur_m is None or etf.ter_pct is None}
    results = {}
    fx_available = True
    for row in rows:
        if not isinstance(row, dict):
            continue
        isin = row.get("isin")
        observed = _date(row.get("date"))
        if not isinstance(isin, str) or isin not in missing or not observed or not 0 <= (downloaded - observed).days <= 35:
            continue
        etf = missing[isin]
        fields = {}
        audit = {"source": name, "source_url": url, "as_of": observed.isoformat(), "confidence": "alta"}
        if name == "Xtrackers":
            audit["source_url"] = f"{SITE}/en/{isin}/"
        if name in ("Finect", "Onvista"):
            audit.update(source_url=url + isin, confidence="media")
            if name == "Finect":
                audit["as_of"] = row["downloaded"][:10]
        ter = _number(row.get("ter"))
        if etf.ter_pct is None and ter is not None:
            cost_label = "TER pubblicato da State Street"
            if name == "Amundi Germania":
                cost_label = "Commissioni di gestione e altri costi amministrativi o di esercizio pubblicati da Amundi"
            if name == "Xtrackers":
                cost_label = "All-in-fee (TER) osservata sulla scheda Xtrackers"
            fee_day = row.get("downloaded", "")[:10] if name == "Xtrackers" else observed.isoformat()
            if name in ("Finect", "Onvista"):
                cost_label = f"{row['kind']} della classe osservato su {name}"
                fee_day = row["downloaded"][:10]
            fields["ter_pct"] = (ter, {**audit, "as_of": fee_day, "note": cost_label})
        if etf.aum_eur_m is None:
            for prefix, scope, label in (("fund", "fund", "comparto"), ("class", "share_class", "classe")):
                amount = _number(row.get(f"{prefix}_aum"), positive=True)
                currency = row.get(f"{prefix}_currency")
                if amount is None or not isinstance(currency, str) or not re.fullmatch(r"[A-Z]{3}", currency):
                    continue
                if currency != "EUR" and not fx_available:
                    continue
                try:
                    rate = _to_eur_rate(currency, observed)
                except ValueError:
                    continue
                except OSError:
                    fx_available = False
                    continue
                note = f"Patrimonio di {label}."
                if name == "Finect":
                    note += f" Valore osservato su Finect, data patrimonio non indicata. Ultima quotazione {observed}."
                if currency != "EUR":
                    note += f" Valuta {currency} convertita con fixing BCE al riferimento {observed}."
                fields["aum_eur_m"] = (amount * rate / 1e6, {**audit, "scope": scope, "note": note})
                break
        if fields:
            results[isin] = fields
    return results


def _apply_observations(universe: list[ETFMetadata], observations: dict) -> tuple[list[ETFMetadata], tuple[int, int, int]]:
    added = {"aum_eur_m": 0, "ter_pct": 0}
    complete = 0
    enriched = []
    for etf in universe:
        values = {}
        metadata = dict(etf.financial_metadata)
        for field, (value, audit) in observations.get(etf.isin, {}).items():
            if getattr(etf, field) is None:
                values[field] = value
                metadata[field] = audit
                added[field] += 1
        if "aum_eur_m" in values:
            values["aum_scope"] = metadata["aum_eur_m"]["scope"]
        updated = replace(etf, **values, financial_metadata=metadata) if values else etf
        if values and updated.aum_eur_m is not None and updated.ter_pct is not None:
            complete += 1
        enriched.append(updated)
    return enriched, (added["aum_eur_m"], added["ter_pct"], complete)
