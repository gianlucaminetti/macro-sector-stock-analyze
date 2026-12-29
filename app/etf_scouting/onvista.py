"""Onvista supplies dated EUR fund assets and ongoing charges for residual ISINs."""
import json
from datetime import datetime, timezone
from urllib.request import Request

from app.etf_scouting.data_provider import _atomic_write_bytes, hub_urlopen

ONVISTA = "https://www.onvista.de/etf/"


def parse_onvista(html: str, isin: str):
    state = html.partition('id="__NEXT_DATA__" type="application/json">')[2].lstrip()
    snapshot = json.JSONDecoder().raw_decode(state)[0]["props"]["pageProps"]["data"]["snapshot"]
    if snapshot["instrument"]["isin"] != isin:
        raise ValueError("ISIN Onvista discordante")
    data = snapshot["fundsBaseData"]
    row = {"isin": isin, "fund_currency": "EUR", "fund_aum": data.get("volumeFundEuro"),
           "date": (data.get("dateVolume") or "")[:10]}
    cost = data.get("ongoingCharges")
    if type(cost) in (float, int):
        row.update(ter=round(cost, 6), kind="OGC")
    return row


def fetch_onvista(isin, folder):
    request = Request(ONVISTA + isin, headers={"User-Agent": "MacroSectorStockAnalyzer-ETFScouting/1.0"})
    with hub_urlopen(request, timeout=10) as response:
        raw = response.read(4000001)
    if len(raw) > 4000000:
        raise ValueError("Scheda troppo grande")
    row = parse_onvista(raw.decode(), isin)
    row["downloaded"] = datetime.now(timezone.utc).isoformat()
    _atomic_write_bytes(folder / f"{isin}.json", json.dumps(row).encode())
