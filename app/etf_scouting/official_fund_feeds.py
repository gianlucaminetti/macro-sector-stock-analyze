from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from io import BytesIO
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

AMUNDI_DE = "https://www.amundietf.de/de/privatanleger/etf-produkte/suche"
STATE_STREET_XLSX = "https://www.ssga.com/library-content/products/fund-data/etfs/emea/spdr-product-data-de-en.xlsx"
_ISIN = re.compile(r"[A-Z]{2}[A-Z0-9]{9}[0-9]")
_XLSX_NS = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def amundi_request() -> tuple[str, bytes]:
    body = {
        "context": {
            "countryCode": "DEU", "countryName": "Germany", "domainName": "www.amundietf.de",
            "languageCode": "de", "languageName": "German", "userProfileName": "RETAIL",
            "userProfileSlug": "retail",
        },
        "characteristics": ["ISIN", "TER", "FUND_AUM_IN_EURO", "AUM_IN_EURO", "NAV_DATE_DISPLAYED"],
        "productType": "ALL", "filters": [], "metrics": [], "historics": [], "sortCriterias": [],
    }
    return "https://www.amundietf.de/mapi/ProductAPI/getProductsData", json.dumps(body).encode()


def parse_amundi(raw: bytes) -> list[dict]:
    payload = json.loads(raw)
    if not isinstance(payload, dict) or not isinstance(payload.get("products"), list):
        raise ValueError("schema Amundi non riconosciuto")
    rows = []
    for product in payload["products"]:
        if not isinstance(product, dict) or product.get("productType") != "PRODUCT":
            continue
        fields = product.get("characteristics")
        if not isinstance(fields, dict):
            continue
        isin = fields.get("ISIN")
        if not isinstance(isin, str) or not _ISIN.fullmatch(isin) or product.get("productId") != isin:
            continue
        try:
            as_of = datetime.fromtimestamp(fields["NAV_DATE_DISPLAYED"] / 1000, tz=timezone.utc).date().isoformat()
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            as_of = None
        rows.append({
            "isin": isin, "ter": fields.get("TER"), "date": as_of,
            "fund_aum": fields.get("FUND_AUM_IN_EURO"), "fund_currency": "EUR",
            "class_aum": fields.get("AUM_IN_EURO"), "class_currency": "EUR",
        })
    return rows


def _sheet_rows(raw: bytes):
    def read_xml(archive: ZipFile, path: str):
        if archive.getinfo(path).file_size > 16 * 1024 * 1024:
            raise ValueError("dimensione inattesa del foglio State Street")
        return ElementTree.fromstring(archive.read(path))

    try:
        with ZipFile(BytesIO(raw)) as archive:
            shared = []
            if "xl/sharedStrings.xml" in archive.namelist():
                shared = [
                    "".join(node.text or "" for node in item.findall(".//s:t", _XLSX_NS))
                    for item in read_xml(archive, "xl/sharedStrings.xml")
                ]
            sheet = read_xml(archive, "xl/worksheets/sheet1.xml")
            for entry in sheet.findall("s:sheetData/s:row", _XLSX_NS):
                row = {}
                for cell in entry:
                    coord = cell.get("r", "")
                    column = coord.rstrip("0123456789")
                    value = cell.findtext("s:v", namespaces=_XLSX_NS)
                    if cell.get("t") == "s" and value is not None:
                        value = shared[int(value)]
                    elif cell.get("t") == "inlineStr":
                        value = "".join(node.text or "" for node in cell.findall(".//s:t", _XLSX_NS))
                    if value is not None:
                        row[column] = value.strip()
                yield row
    except (BadZipFile, ElementTree.ParseError, IndexError, KeyError) as exc:
        raise ValueError("foglio State Street non riconosciuto") from exc


def parse_state_street(raw: bytes) -> list[dict]:
    required = {
        "ISIN", "UCITS", "NAV as of Date", "TER (%)",
        "Total Fund Assets Raw", "Base Fund Currency", "Share Class Assets Raw", "Share Class Currency",
    }
    columns = {}
    rows = []
    for row in _sheet_rows(raw):
        if not columns:
            if required <= set(row.values()):
                columns = {value: key for key, value in row.items() if value in required}
            continue
        isin = row.get(columns["ISIN"], "")
        if not _ISIN.fullmatch(isin) or row.get(columns["UCITS"]) != "Yes":
            continue
        try:
            as_of = datetime.strptime(row.get(columns["NAV as of Date"], ""), "%d %b %Y").date().isoformat()
        except ValueError:
            as_of = None
        def number(header: str) -> float | None:
            try:
                return float(row.get(columns[header], ""))
            except ValueError:
                return None

        rows.append({
            "isin": isin, "ter": number("TER (%)"), "date": as_of,
            "fund_aum": number("Total Fund Assets Raw"), "fund_currency": row.get(columns["Base Fund Currency"]),
            "class_aum": number("Share Class Assets Raw"), "class_currency": row.get(columns["Share Class Currency"]),
        })
    return rows
