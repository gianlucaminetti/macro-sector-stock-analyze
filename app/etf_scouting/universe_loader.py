from __future__ import annotations

import csv
import re
import threading
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

from app.config import ROOT_DIR
from app.etf_scouting.config import DEFAULT_UNIVERSE_PATH, load_etf_universe
from app.etf_scouting.models import ETFMetadata

try:
    from modules.http import urlopen as hub_urlopen
except ImportError:  # pragma: no cover
    from urllib.request import urlopen as hub_urlopen

XETRA_ALL_TRADABLE_URL = (
    "https://www.xetra.com/resource/blob/1528/244c992b28557c1486b420572496215a/data/"
    "t7-xetr-allTradableInstruments.csv"
)
XETRA_CACHE_PATH = ROOT_DIR / "data" / "etf_scouting_cache" / "xetra_all_tradable.csv"
XETRA_USER_AGENT = "MacroSectorStockAnalyzer-ETFScouting/1.0 (official-exchange-catalog)"
_XETRA_LOCK = threading.Lock()

_ISIN_DOMICILE = {
    "IE": "Ireland",
    "LU": "Luxembourg",
    "DE": "Germany",
    "FR": "France",
    "NL": "Netherlands",
    "CH": "Switzerland",
    "GB": "United Kingdom",
    "ES": "Spain",
    "IT": "Italy",
    "BG": "Bulgaria",
}

_DIVIDEND_RE = re.compile(
    r"\bDIV(?:IDEND|DAX|\.)|\bARIST|\bHI\.?DI|\bHDIV|\bHIDIV|\bSEL\.?DIV|\bYIELD|\bINCOME|\bINC\.?\b|\bDIV\.",
    re.IGNORECASE,
)
_BOND_NAME_RE = re.compile(
    r"\bBOND|\bTREASURY|\bGOV(?:T|ERN)|\bCORP\b|\bSOV(?:EREIGN|\.)|\bAGGREGATE|\bGILTS|\bBTP|\bBUND|\bIG\b|\bHY\b|\bHIGH YIELD CORP|\bLIQ\.SOV|\bINFLATION|\bT-BILL|\bMONEY MARKET|\bOVERNIGHT|\bEURIBOR|\bESTR\b|\bFIX\.INC",
    re.IGNORECASE,
)
_HEDGED_EUR_RE = re.compile(
    r"\bEUR\s*H(?:DG|EDGED)|\bH(?:DG|EDGED)?\s*EUR|\bHEUR\b|\bEUR-H\b|\(EUR\s*H",
    re.IGNORECASE,
)
_USA_RE = re.compile(r"\bU\.?S\.?A?\b|\bS&P\s*500|\bS&P\s*US|\bNASDAQ|\bRUSSELL|\bDOW\s*JONES|\bDJ\s*U\.S\.|\bNORTH\s*AM", re.IGNORECASE)
_EUROZONE_RE = re.compile(
    r"\bEURO\s*STOXX|\bEO\s*ST|\bEMU\b|\bEUROZONA|\bEURO\s*DIV|\bEUR\s*DIV|\bDAX|\bCAC|\bFTSE\s*MIB|\bIBEX|\bAEX|\bGERMANY|\bFRANCE|\bITALY",
    re.IGNORECASE,
)
_EUROPE_RE = re.compile(r"\bEUROP|\bSTOXX\s*EU|\bMSCI\s*EU|\bFTSE\s*DEV\.?\s*EU|\bEUR\.?\s*SEL", re.IGNORECASE)
_EM_RE = re.compile(r"\bEMERG|\bEM\b|\bCHINA|\bINDIA|\bBRAZIL|\bKOREA|\bTAIWAN|\bASIA|\bLATAM|\bAFRICA", re.IGNORECASE)
_WORLD_RE = re.compile(r"\bWORLD|\bGLOBAL|\bALL[- ]?WORLD|\bACWI|\bDEVELOPED|\bINTL|\bG[LB]L\b", re.IGNORECASE)


def _download_xetra_csv(
    cache_path: Path = XETRA_CACHE_PATH,
    ttl_seconds: int = 86400,
    force_refresh: bool = False,
    timeout: float = 25.0,
) -> tuple[str | None, str]:
    with _XETRA_LOCK:
        if not force_refresh and cache_path.exists():
            age = datetime.now(timezone.utc).timestamp() - cache_path.stat().st_mtime
            if age <= ttl_seconds:
                return cache_path.read_text(encoding="utf-8", errors="replace"), "cache locale Xetra"

        try:
            req = urllib.request.Request(XETRA_ALL_TRADABLE_URL, headers={"User-Agent": XETRA_USER_AGENT})
            with hub_urlopen(req, timeout=timeout) as resp:
                text = resp.read().decode("utf-8", errors="replace")
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=cache_path.parent, delete=False) as handle:
                temp_path = Path(handle.name)
                try:
                    handle.write(text)
                except Exception:
                    handle.close()
                    temp_path.unlink(missing_ok=True)
                    raise
            try:
                temp_path.replace(cache_path)
            finally:
                temp_path.unlink(missing_ok=True)
            return text, "download live Deutsche Börse Xetra"
        except Exception as exc:
            if cache_path.exists():
                return cache_path.read_text(encoding="utf-8", errors="replace"), f"cache scaduta Xetra (errore live: {exc})"
            return None, f"Xetra non disponibile: {exc}"


def _classify_xetra_row(row: dict[str, str], as_of: str | None) -> ETFMetadata:
    isin = (row.get("ISIN") or "").strip().upper()
    name = (row.get("Instrument") or isin).strip()
    mnemonic = (row.get("Mnemonic") or "").strip().upper()
    currency = (row.get("Currency") or "EUR").strip().upper()
    pag = (row.get("Product Assignment Group Description") or "").upper()

    is_bond = ("RENTEN" in pag) or bool(_BOND_NAME_RE.search(name))
    asset_class = "bond" if is_bond else "equity"

    if is_bond:
        strategy = "bond"
    elif _DIVIDEND_RE.search(name):
        strategy = "dividend"
    else:
        strategy = "broad_market"

    if _EUROZONE_RE.search(name):
        area = "Europa"
        eurozone_eur = currency == "EUR"
    elif _EUROPE_RE.search(name):
        area = "Europa"
        eurozone_eur = False
    elif _USA_RE.search(name):
        area = "USA"
        eurozone_eur = False
    elif _EM_RE.search(name):
        area = "Emergenti"
        eurozone_eur = False
    elif _WORLD_RE.search(name):
        area = "Mondo"
        eurozone_eur = False
    else:
        area = "n.d."
        eurozone_eur = False

    hedged_eur = bool(_HEDGED_EUR_RE.search(name))

    domicile = _ISIN_DOMICILE.get(isin[:2], "Altro")
    issuer = name.split()[0].title() if name else "n.d."

    return ETFMetadata(
        isin=isin,
        name=name,
        issuer=issuer,
        asset_class=asset_class,
        strategy=strategy,
        area=area,
        currency_hedged_eur=hedged_eur,
        eurozone_eur=eurozone_eur,
        listing_currency=currency,
        income_policy="unknown",
        domicile=domicile,
        aum_eur_m=None,
        ter_pct=None,
        replication="unknown",
        exchanges=["Xetra"],
        yahoo_tickers=[f"{mnemonic}.DE"] if mnemonic else [],
        inception_date=None,
        benchmark_name=None,
        tracking_difference_pct=None,
        source_url="https://www.xetra.com/xetra-en/instruments/etfs-etps",
        source="Deutsche Börse Xetra Master CSV (classificazione da anagrafica ufficiale; AUM/TER non presenti nel feed)",
        as_of=as_of,
        confidence="media",
        sector_weights={},
        top_holdings={},
        issuer_verified=False,
    )


def load_full_ucits_universe(
    *,
    universe_path: Path | None = None,
    include_xetra_catalog: bool = True,
    force_refresh: bool = False,
    cache_path: Path = XETRA_CACHE_PATH,
    cache_ttl_seconds: int = 86400,
    as_of: date | None = None,
) -> tuple[list[ETFMetadata], str, list[str]]:
    """Carica il catalogo curato YAML e lo unisce all'intero listino ufficiale ETF di Deutsche Börse Xetra."""
    curated, uni_sha = load_etf_universe(universe_path or DEFAULT_UNIVERSE_PATH)
    notes: list[str] = [f"Catalogo anagrafica verificata: {len(curated)} ETF."]

    if not include_xetra_catalog:
        return curated, uni_sha, notes

    text, load_note = _download_xetra_csv(
        cache_path=cache_path,
        ttl_seconds=cache_ttl_seconds,
        force_refresh=force_refresh,
    )
    if not text:
        notes.append(f"Espansione Xetra saltata ({load_note}); uso solo catalogo curato.")
        return curated, uni_sha, notes

    lines = text.splitlines()
    catalog_date: str | None = None
    for line in lines[:10]:
        if line.startswith("Date Last Update:;"):
            raw_d = line.split(";", 1)[1].strip()
            try:
                catalog_date = datetime.strptime(raw_d, "%d.%m.%Y").date().isoformat()
            except ValueError:
                pass
            break

    if as_of and (catalog_date is None or date.fromisoformat(catalog_date) > as_of):
        notes.append(f"Snapshot Xetra indisponibile al {as_of.isoformat()}. Uso il catalogo curato.")
        return curated, uni_sha, notes

    # A published list can already carry the next trading day's date.
    # Only live scouting can use the observation date. Historical requests
    # must pass the original snapshot check above, including explicit today.
    metadata_date = catalog_date
    today = date.today()
    if as_of is None and catalog_date and date.fromisoformat(catalog_date) > today:
        metadata_date = today.isoformat()
        notes.append(
            f"Xetra: listino datato {catalog_date}, osservato il {metadata_date}. "
            "Classificazione indicativa per lo scouting corrente."
        )

    hdr_idx = next((i for i, l in enumerate(lines) if l.startswith("Product Status;")), None)
    if hdr_idx is None:
        notes.append("Intestazione CSV Xetra non riconosciuta; uso solo catalogo curato.")
        return curated, uni_sha, notes

    reader = csv.DictReader(lines[hdr_idx:], delimiter=";")
    xetra_by_isin: dict[str, dict[str, str]] = {}
    for row in reader:
        if (row.get("Instrument Type") or "").strip().upper() != "ETF":
            continue
        status = (row.get("Product Status") or "").strip().upper()
        if status and status != "ACTIVE":
            continue
        isin = (row.get("ISIN") or "").strip().upper()
        if not isin:
            continue
        cur = (row.get("Currency") or "").strip().upper()
        # Preferisci la linea di quotazione in EUR se lo stesso ISIN ha più valute su Xetra
        if isin not in xetra_by_isin or (cur == "EUR" and (xetra_by_isin[isin].get("Currency") or "").upper() != "EUR"):
            xetra_by_isin[isin] = row

    curated_by_isin = {e.isin: e for e in curated}
    merged: list[ETFMetadata] = []

    # 1. Mantieni tutti i curati (arricchendo eventuale ticker Xetra mancante)
    for etf in curated:
        xrow = xetra_by_isin.get(etf.isin)
        if xrow:
            mn = (xrow.get("Mnemonic") or "").strip().upper()
            if mn and f"{mn}.DE" not in etf.yahoo_tickers:
                etf.yahoo_tickers.append(f"{mn}.DE")
            if "Xetra" not in etf.exchanges:
                etf.exchanges.append("Xetra")
        merged.append(etf)

    # 2. Aggiungi tutti gli altri ETF ufficiali quotati su Xetra (universo completo!)
    added = 0
    for isin, xrow in xetra_by_isin.items():
        if isin in curated_by_isin:
            continue
        merged.append(_classify_xetra_row(xrow, metadata_date))
        added += 1

    notes.append(
        f"Listino ufficiale Deutsche Börse Xetra ({load_note}, aggiornamento {catalog_date or 'n.d.'}): "
        f"{len(xetra_by_isin)} ISIN ETF unici caricati (+{added} oltre ai {len(curated)} con anagrafica completa)."
    )
    return merged, uni_sha, notes
