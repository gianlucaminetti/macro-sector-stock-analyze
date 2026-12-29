import asyncio
import hashlib
import html
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from xml.etree import ElementTree

import httpx

from app.config import Settings
from app.providers.base import DataProvider, ProviderResult
from app.providers.http import get_with_retries


def _text(element: ElementTree.Element | None) -> str:
    if element is None or element.text is None:
        return ""
    return element.text.strip()


def _clean_html(value: str) -> str:
    value = re.sub(r"<[^>]+>", " ", html.unescape(value or ""))
    return re.sub(r"\s+", " ", value).strip()


def _iso_date(value: str) -> str:
    if not value:
        return datetime.now(timezone.utc).isoformat()
    try:
        parsed = parsedate_to_datetime(value)
        return (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).astimezone(timezone.utc).isoformat()
    except (TypeError, ValueError):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).astimezone(timezone.utc).isoformat()
        except ValueError:
            return datetime.now(timezone.utc).isoformat()


def _category(title: str) -> str:
    lowered = title.casefold()
    rules = {
        "tassi d'interesse": ("interest rate", "monetary policy", "rates", "tassi"),
        "inflazione": ("inflation", "consumer prices", "hicp"),
        "crescita o recessione": ("gdp", "growth", "recession", "output"),
        "occupazione": ("employment", "unemployment", "labour"),
        "energia": ("energy", "oil", "gas"),
        "regolamentazione": ("supervision", "regulation", "regulatory"),
    }
    for category, tokens in rules.items():
        if any(token in lowered for token in tokens):
            return category
    return "politica monetaria e dati ufficiali"


def parse_feed(content: bytes, source: str, max_items: int) -> list[dict]:
    root = ElementTree.fromstring(content)
    entries = root.findall(".//item")
    atom = False
    if not entries:
        entries = root.findall(".//{http://www.w3.org/2005/Atom}entry")
        atom = True
    rows: list[dict] = []
    for entry in entries[:max_items]:
        if atom:
            ns = "{http://www.w3.org/2005/Atom}"
            title = _text(entry.find(f"{ns}title"))
            summary = _text(entry.find(f"{ns}summary")) or _text(entry.find(f"{ns}content"))
            published = _text(entry.find(f"{ns}published")) or _text(entry.find(f"{ns}updated"))
            link_node = entry.find(f"{ns}link")
            url = link_node.attrib.get("href", "") if link_node is not None else ""
        else:
            title = _text(entry.find("title"))
            summary = _text(entry.find("description"))
            published = _text(entry.find("pubDate")) or _text(entry.find("date"))
            url = _text(entry.find("link"))
        if not title or not url:
            continue
        published_at = _iso_date(published)
        identifier = hashlib.sha256(url.encode("utf-8")).hexdigest()[:20]
        rows.append(
            {
                "event_id": f"official-{identifier}",
                "title": title,
                "source": source,
                "url": url,
                "author": None,
                "published_at": published_at,
                "event_at": published_at,
                "acquired_at": datetime.now(timezone.utc).isoformat(),
                "companies": [],
                "sectors": [],
                "geographies": ["Area euro"],
                "category": _category(title),
                "summary": _clean_html(summary)[:700] or "Sintesi non fornita dal feed ufficiale.",
                "sentiment": "non classificato",
                "relevance": 0.65,
                "source_reliability": 0.98,
                "related_urls": [],
                "kind": "comunicato di fonte primaria",
                "demo": False,
            }
        )
    return rows


class OfficialNewsProvider(DataProvider):
    name = "official_news"
    kind = "news e comunicati"
    feeds = (
        ("Banca centrale europea", "https://www.ecb.europa.eu/rss/press.html"),
        ("Banca centrale europea — statistiche", "https://www.ecb.europa.eu/rss/statpress.html"),
    )

    def __init__(self, settings: Settings):
        self.settings = settings

    async def _feed(self, client: httpx.AsyncClient, source: str, url: str) -> list[dict]:
        response = await get_with_retries(client, self.settings, url)
        return parse_feed(response.content, source, self.settings.official_news_max_items)

    async def fetch(self) -> ProviderResult:
        if not self.settings.official_news_enabled:
            return ProviderResult(self.name, {}, False, missing=["comunicati BCE"])
        rows: list[dict] = []
        errors: list[str] = []
        try:
            async with httpx.AsyncClient(
                timeout=self.settings.request_timeout_seconds,
                follow_redirects=True,
                headers={"User-Agent": self.settings.public_api_user_agent},
            ) as client:
                results = await asyncio.gather(
                    *(self._feed(client, source, url) for source, url in self.feeds),
                    return_exceptions=True,
                )
            for result in results:
                if isinstance(result, Exception):
                    errors.append(f"Feed ufficiale: {result}")
                else:
                    rows.extend(result)
        except Exception as exc:
            errors.append(f"Feed ufficiali non disponibili: {exc}")
        unique = {row["url"]: row for row in rows}
        ordered = sorted(unique.values(), key=lambda row: row["published_at"], reverse=True)
        return ProviderResult(
            self.name,
            {"events": ordered[: self.settings.official_news_max_items], "acquired_at": datetime.now(timezone.utc).isoformat()},
            False,
            errors,
            [] if ordered else ["comunicati BCE"],
        )
