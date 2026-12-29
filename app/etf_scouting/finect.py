"""Finect ETF profiles, used only after the issuer feeds."""
import json
import re
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from threading import Lock, Thread
from app.etf_scouting.onvista import ONVISTA, fetch_onvista
from urllib.request import Request

from app.etf_scouting.data_provider import _atomic_write_bytes, hub_urlopen

FINECT = "https://www.finect.com/fondos-inversion/"
_LOCKS = {FINECT: Lock(), ONVISTA: Lock()}


def parse_finect(html: str, isin: str) -> dict:
    state = html.partition("window.INITIAL_STATE=")[2].lstrip()
    document = json.JSONDecoder().raw_decode(state)[0]
    if isinstance(document, str):
        document = json.loads(document)
    fund = document["fund"]["fund"]["model"]
    if fund["isin"] != isin:
        raise ValueError("ISIN Finect discordante")
    classes = [item for item in fund["classes"] if item.get("isin") == isin and item.get("id") == fund["class"]["id"]]
    if len(classes) != 1:
        raise ValueError("Classe Finect ambigua")
    fees = classes[0].get("fees") or {}
    # Finect displays both net asset metrics in EUR, even for USD denominated funds.
    row = {"isin": isin, "fund_aum": fund.get("totalNetAsset"), "fund_currency": "EUR",
           "class_aum": classes[0].get("classTotalNetAsset"), "class_currency": "EUR",
           "date": fund["lastQuote"]["datetime"][:10]}
    for key in ("ter", "ogc"):
        fee = fees.get(key) or {}
        if fee.get("type") == key.upper() and fee.get("unit") == "PERCENT" and type(fee.get("value")) in (float, int):
            row.update(ter=fee["value"], kind=key.upper())
            break
    return row


def fetch_profile(isin, folder):
    request = Request(FINECT + isin, headers={"User-Agent": "MacroSectorStockAnalyzer-ETFScouting/1.0"})
    with hub_urlopen(request, timeout=10) as response:
        raw = response.read(4000001)
    if len(raw) > 4000000:
        raise ValueError("Scheda troppo grande")
    row = parse_finect(raw.decode(), isin)
    row["downloaded"] = datetime.now(timezone.utc).isoformat()
    _atomic_write_bytes(folder / f"{isin}.json", json.dumps(row).encode())


def _update(folder, targets, fetch, lock):
    try:
        failures = 0
        for isin in targets:
            try:
                fetch(isin, folder)
                failures = 0
            except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
                if getattr(exc, "code", None) == 404:
                    empty = {"isin": isin, "downloaded": datetime.now(timezone.utc).isoformat(), "absent": True}
                    _atomic_write_bytes(folder / f"{isin}.json", json.dumps(empty).encode())
                    failures = 0
                else:
                    failures += 1
                if failures >= 8 or getattr(exc, "code", None) == 429:
                    break
            time.sleep(0.5)
    finally:
        lock.release()


def read_profiles(missing: set[str], cache_dir: Path, refresh: bool, site: str):
    lock = _LOCKS[site]
    folder = cache_dir / ("finect" if site == FINECT else "onvista")
    fetch = fetch_profile if site == FINECT else fetch_onvista
    now = datetime.now(timezone.utc)
    rows = []
    pending = []
    for isin in sorted(missing):
        if not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}\d", isin):
            continue
        try:
            row = json.loads((folder / f"{isin}.json").read_bytes())
            age = now - datetime.fromisoformat(row["downloaded"])
            if row["isin"] == isin and timedelta() <= age <= timedelta(days=7):
                if not row.get("absent"):
                    if site == FINECT:
                        # Initial snapshots stored the denomination alongside the EUR figure.
                        row["fund_currency"] = "EUR"
                    rows.append(row)
                if age < timedelta(days=1) and not refresh:
                    continue
        except (OSError, ValueError, TypeError, KeyError):
            pass
        pending.append(isin)
    if site == ONVISTA:
        pending = [isin for isin in pending if (cache_dir / "finect" / f"{isin}.json").exists()]
    if pending and lock.acquire(blocking=False):
        Thread(target=_update, args=(folder, pending, fetch, lock), daemon=True).start()
    return rows, now.date(), len(pending)

