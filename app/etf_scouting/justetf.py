"""ISIN-level justETF facts for incomplete Xetra profiles."""
import html
import re
from urllib.request import Request

from app.etf_scouting.data_provider import hub_urlopen

SITE = "https://www.justetf.com/en/etf-profile.html?isin="


def parse(page, isin):
    def header(field):
        match = re.search(r'data-testid="etf-profile-header_' + field + r'"[^>]*>([^<]+)<', page)
        return html.unescape(match[1]).strip() if match else ""

    if header("isin-value") != isin or not header("etf-name"):
        raise ValueError("ISIN justETF discordante")
    result = {"isin": isin, "name": header("etf-name")}
    for row in re.findall(r"<tr\b.*?</tr>", page, re.S):
        text = " ".join(html.unescape(re.sub("<[^>]+>", " ", row)).split())
        for key in ("Investment approach", "Investment focus", "Replication", "Distribution policy", "Fund domicile",
                    "Fund Provider", "Legal structure", "UCITS compliance", "Index", "Currency hedged"):
            if text.startswith(key + " "):
                result.setdefault(key, text[len(key)+1:])
    if result.get("Legal structure") != "ETF" or result.get("UCITS compliance") != "Yes":
        raise ValueError("Conformita UCITS ETF non confermata")
    return result


def download(isin):
    request = Request(SITE + isin, headers={"User-Agent": "MacroSectorStockAnalyzer-ETFScouting/1.0"})
    with hub_urlopen(request, timeout=10) as response:
        return parse(response.read(4000000).decode(), isin)
