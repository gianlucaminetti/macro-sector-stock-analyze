import asyncio
import io
import re
import zipfile
from datetime import datetime, timezone
from pathlib import PurePosixPath
from typing import Any
from xml.etree import ElementTree

import httpx

from app.config import Settings
from app.providers.base import DataProvider, ProviderResult
from app.providers.http import get_with_retries
from app.providers.ibkr_common import ibapi_installed, resolve_ibkr_port
from app.providers.macro import _indicator


WORLD_BANK_MONTHLY_URL = (
    "https://thedocs.worldbank.org/en/doc/74e8be41ceb20fa0da750cda2f6b9e4e-0050012026/"
    "related/CMO-Historical-Data-Monthly.xlsx"
)
WORLD_BANK_COMMODITIES_PAGE = "https://www.worldbank.org/en/research/commodity-markets"
_MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PACKAGE_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"


def _column_index(reference: str) -> int:
    letters = re.match(r"[A-Z]+", reference.upper())
    if not letters:
        return 0
    value = 0
    for character in letters.group(0):
        value = value * 26 + ord(character) - 64
    return value - 1


def _shared_strings(archive: zipfile.ZipFile) -> list[str]:
    if "xl/sharedStrings.xml" not in archive.namelist():
        return []
    root = ElementTree.fromstring(archive.read("xl/sharedStrings.xml"))
    return ["".join(node.text or "" for node in item.findall(f".//{{{_MAIN_NS}}}t")) for item in root]


def xlsx_sheet_rows(content: bytes, sheet_name: str) -> list[list[Any]]:
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        workbook = ElementTree.fromstring(archive.read("xl/workbook.xml"))
        relationships = ElementTree.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        targets = {
            node.attrib["Id"]: node.attrib["Target"]
            for node in relationships.findall(f"{{{_PACKAGE_REL_NS}}}Relationship")
        }
        sheet = next(
            (
                node
                for node in workbook.findall(f".//{{{_MAIN_NS}}}sheet")
                if node.attrib.get("name") == sheet_name
            ),
            None,
        )
        if sheet is None:
            raise ValueError(f"foglio {sheet_name!r} non trovato")
        relationship_id = sheet.attrib.get(f"{{{_REL_NS}}}id")
        target = targets.get(relationship_id or "")
        if not target:
            raise ValueError(f"relazione del foglio {sheet_name!r} non trovata")
        sheet_path = str(PurePosixPath("xl") / target.lstrip("/"))
        root = ElementTree.fromstring(archive.read(sheet_path))
        shared = _shared_strings(archive)
        rows: list[list[Any]] = []
        for row_node in root.findall(f".//{{{_MAIN_NS}}}row"):
            values: dict[int, Any] = {}
            for cell in row_node.findall(f"{{{_MAIN_NS}}}c"):
                index = _column_index(cell.attrib.get("r", "A1"))
                cell_type = cell.attrib.get("t")
                value_node = cell.find(f"{{{_MAIN_NS}}}v")
                if cell_type == "inlineStr":
                    value: Any = "".join(
                        node.text or "" for node in cell.findall(f".//{{{_MAIN_NS}}}t")
                    )
                elif value_node is None or value_node.text is None:
                    value = None
                elif cell_type == "s":
                    value = shared[int(value_node.text)]
                elif cell_type in {"str", "e"}:
                    value = value_node.text
                else:
                    try:
                        value = float(value_node.text)
                    except ValueError:
                        value = value_node.text
                values[index] = value
            if values:
                rows.append([values.get(index) for index in range(max(values) + 1)])
        return rows


def parse_world_bank_gold_rows(rows: list[list[Any]]) -> list[dict[str, Any]]:
    header_index = -1
    gold_column = -1
    for row_index, row in enumerate(rows[:15]):
        for column, value in enumerate(row):
            if str(value or "").strip().casefold() == "gold":
                header_index, gold_column = row_index, column
                break
        if gold_column >= 0:
            break
    if gold_column < 0:
        raise ValueError("colonna Gold non trovata nel Pink Sheet")

    observations: list[dict[str, Any]] = []
    for row in rows[header_index + 1 :]:
        if len(row) <= gold_column:
            continue
        period = str(row[0] or "").strip()
        match = re.fullmatch(r"(\d{4})M(\d{2})", period)
        value = row[gold_column]
        if not match or not isinstance(value, (int, float)):
            continue
        observations.append(
            {
                "date": f"{match.group(1)}-{match.group(2)}",
                "value": round(float(value), 4),
            }
        )
    if not observations:
        raise ValueError("nessun prezzo mensile dell'oro trovato nel Pink Sheet")
    return observations


def normalize_ibkr_bar_date(value: Any) -> str:
    """Convert IBKR numeric bar dates to ISO dates so Plotly uses a time axis."""
    raw = str(value or "").strip()
    match = re.match(r"^(\d{4})(\d{2})(\d{2})", raw)
    if match:
        return f"{match.group(1)}-{match.group(2)}-{match.group(3)}"
    match = re.match(r"^(\d{4})(\d{2})$", raw)
    if match:
        return f"{match.group(1)}-{match.group(2)}-01"
    return raw


class WorldBankCommodityProvider(DataProvider):
    name = "world_bank_commodities"
    kind = "materie prime"

    def __init__(self, settings: Settings):
        self.settings = settings

    async def fetch(self) -> ProviderResult:
        if not self.settings.commodities_enabled:
            return ProviderResult(self.name, {}, False, missing=["gold_usd_oz"])
        errors: list[str] = []
        indicators: list[dict[str, Any]] = []
        try:
            async with httpx.AsyncClient(
                timeout=self.settings.request_timeout_seconds,
                follow_redirects=True,
                headers={"User-Agent": self.settings.public_api_user_agent},
            ) as client:
                response = await get_with_retries(client, self.settings, WORLD_BANK_MONTHLY_URL)
            observations = parse_world_bank_gold_rows(
                xlsx_sheet_rows(response.content, "Monthly Prices")
            )[-25:]
            indicators.append(
                _indicator(
                    "gold_usd_oz",
                    "Oro — prezzo medio mensile",
                    "USD/oncia troy",
                    "mensile",
                    observations,
                    "World Bank — Pink Sheet",
                    WORLD_BANK_COMMODITIES_PAGE,
                    "CMO-Historical-Data-Monthly",
                )
            )
        except Exception as exc:
            errors.append(f"World Bank commodities: {exc}")
        return ProviderResult(
            self.name,
            {"indicators": indicators, "acquired_at": datetime.now(timezone.utc).isoformat()},
            False,
            errors,
            [] if indicators else ["gold_usd_oz"],
        )


class IBKRWeeklyGoldProvider(DataProvider):
    """Read-only weekly COMEX continuous-gold history; never sends orders."""

    name = "ibkr-weekly-gold"
    kind = "storico settimanale oro COMEX"

    def __init__(self, settings: Settings):
        self.settings = settings

    async def fetch(self) -> ProviderResult:
        if not self.settings.ibkr_enabled or not ibapi_installed():
            return ProviderResult(self.name, {}, False, missing=["gold_weekly_history"])
        try:
            data = await asyncio.to_thread(self._fetch_sync)
            return ProviderResult(self.name, {"weekly_gold_history": data}, False)
        except Exception as exc:
            return ProviderResult(self.name, {}, False, errors=[f"IBKR oro settimanale: {exc}"], missing=["gold_weekly_history"])

    def _fetch_sync(self) -> list[dict[str, Any]]:
        from ibapi.client import EClient
        from ibapi.contract import Contract
        from ibapi.wrapper import EWrapper
        import threading

        connected, completed = threading.Event(), threading.Event()
        rows: list[dict[str, Any]] = []
        errors: list[str] = []

        class GoldApp(EWrapper, EClient):
            def __init__(self):
                EClient.__init__(self, self)

            def nextValidId(self, _order_id):
                connected.set()

            def historicalData(self, _req_id, bar):
                rows.append({"date": normalize_ibkr_bar_date(bar.date), "value": round(float(bar.close), 4)})

            def historicalDataEnd(self, _req_id, _start, _end):
                completed.set()

            def error(self, _req_id, *args):
                # ibapi 10.49+ includes errorTime before code/message; older builds do not.
                if len(args) >= 4:
                    _error_time, code, message, _advanced_reject = args[:4]
                elif len(args) >= 2:
                    code, message = args[:2]
                else:
                    return
                if code not in {2104, 2106, 2107, 2108, 2158}:
                    errors.append(f"{code}: {message}")
                if code in {200, 321, 162, 366}:
                    completed.set()

        app = GoldApp()
        port = resolve_ibkr_port(
            self.settings.ibkr_host,
            self.settings.ibkr_port,
            auto_detect=self.settings.ibkr_auto_detect_port,
        )
        app.connect(self.settings.ibkr_host, port, clientId=self.settings.ibkr_gold_history_client_id)
        thread = threading.Thread(target=app.run, daemon=True)
        thread.start()
        if not connected.wait(timeout=10):
            app.disconnect()
            raise TimeoutError(f"IB Gateway/TWS non raggiungibile su {self.settings.ibkr_host}:{port}")
        app.reqMarketDataType(self.settings.ibkr_market_data_type)
        contract = Contract()
        contract.symbol, contract.secType, contract.exchange, contract.currency = "GC", "CONTFUT", "COMEX", "USD"
        app.reqHistoricalData(94001, contract, "", "1 Y", "1 week", "TRADES", 1, 1, False, [])
        completed.wait(timeout=min(45, self.settings.ibkr_etf_timeout_seconds))
        app.disconnect()
        thread.join(timeout=2)
        if not rows:
            raise RuntimeError("nessuna barra settimanale ricevuta" + (f" ({'; '.join(errors)})" if errors else ""))
        return sorted(rows, key=lambda row: row["date"])[-53:]
