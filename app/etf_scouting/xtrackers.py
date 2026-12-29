"""Xtrackers public product sheets. Refresh individual products outside the GUI request."""
import json
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Lock, Thread
from urllib.request import Request

from app.etf_scouting.data_provider import _atomic_write_bytes, hub_urlopen

SITE = "https://etf.deutsche-am.com"
SITEMAP = SITE + "/de-de/sitemap.xml"
HEADERS = {"User-Agent": "MacroSectorStockAnalyzer-ETFScouting/1.0"}
_LOCK = Lock()


def parse_header(header: dict, isin: str) -> dict:
    identifiers = [item["value"] for item in header["identifier"] if item.get("key") == "ISIN"]
    if identifiers != [isin]:
        raise ValueError("ISIN Xtrackers discordante")
    fields = {item["key"]: item for item in header["tableValues"]}
    assets = fields["Total AUM of fund"]
    day = datetime.strptime(assets["date"], "As of %d/%m/%Y").date()
    row = {"isin": isin, "date": day.isoformat()}
    amount = re.fullmatch(
        r"((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?) (?:([KMB]) )?([A-Z]{3})",
        str(assets.get("value")),
    )
    if amount:
        row["fund_aum"] = float(amount[1].replace(",", "")) * {None: 1, "K": 1e3, "M": 1e6, "B": 1e9}[amount[2]]
        row["fund_currency"] = amount[3]
    policy = fields.get("Distribution policy", {}).get("value")
    if policy in ("Capitalizing", "Distributing"):
        row["policy"] = "acc" if policy == "Capitalizing" else "dist"
        row["official_name"] = header.get("texts", {}).get("title")
    fee = re.fullmatch(r"(\d+(?:\.\d+)?)%", str(fields.get("All-in-fee (TER)", {}).get("value")))
    if fee:
        row["ter"] = float(fee[1])
    if not amount and not fee:
        raise ValueError("Scheda Xtrackers vuota")
    return row


def _download(url, headers):
    with hub_urlopen(Request(url, headers=headers), timeout=6) as response:
        data = response.read(4000001)
    if len(data) > 4000000:
        raise ValueError("Risposta Xtrackers troppo grande")
    return data


def _refresh(folder, targets):
    try:
        failures = 0
        for isin in targets:
            try:
                raw = _download(f"{SITE}/api/pdp/en/etf/{isin}/pdpMetaTagsTealium",
                                {**HEADERS, "Accept": "application/json", "client-id": "passive-frontend",
                                 "Content-Type": "application/json"})
                header = json.loads(raw)["pdpResult"]["pageFrame"]["productHeader"]
                row = parse_header(header, isin)
                row["downloaded"] = datetime.now(timezone.utc).isoformat()
                _atomic_write_bytes(folder / f"{isin}.json", json.dumps(row).encode())
                failures = 0
            except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
                failures += 1
                if failures >= 4 or getattr(exc, "code", None) == 429:
                    break
            time.sleep(0.35)
    finally:
        _LOCK.release()


def read_xtrackers(missing: set[str], cache_dir: Path, refresh: bool):
    folder = cache_dir / "xtrackers"
    now = datetime.now(timezone.utc)
    catalog = folder / "catalog.json"
    age = timedelta.max
    try:
        snapshot = json.loads(catalog.read_bytes())
        age = now - datetime.fromisoformat(snapshot["downloaded"])
        ids = set(snapshot["ids"]) if timedelta() <= age <= timedelta(days=7) else set()
    except (OSError, ValueError, TypeError, KeyError):
        ids = set()
    if refresh or not ids or age >= timedelta(days=1):
        try:
            xml = _download(SITEMAP, HEADERS).decode()
            found = set(re.findall(r"<loc>[^<]+/([A-Z]{2}[A-Z0-9]{9}\d)-", xml))
            if found:
                ids = found
                _atomic_write_bytes(catalog, json.dumps({"downloaded": now.isoformat(), "ids": sorted(ids)}).encode())
        except (OSError, ValueError):
            pass
    rows = []
    pending = []
    for isin in sorted(missing & ids):
        try:
            row = json.loads((folder / f"{isin}.json").read_bytes())
            elapsed = now - datetime.fromisoformat(row["downloaded"])
            if row["isin"] == isin and timedelta() <= elapsed <= timedelta(days=7):
                rows.append(row)
                if elapsed < timedelta(days=1) and not refresh:
                    continue
        except (OSError, ValueError, TypeError, KeyError):
            pass
        pending.append(isin)
    if pending and _LOCK.acquire(blocking=False):
        Thread(target=_refresh, args=(folder, pending), daemon=True).start()
    note = f"Xtrackers: {len(rows)} schede disponibili su {len(missing & ids)} ISIN incompleti nel catalogo."
    if pending:
        note += " Aggiornamento in background. Rieseguire lo scouting per acquisire le nuove schede."
    if not ids:
        note += " Catalogo indisponibile."
    return rows, now.date(), note
