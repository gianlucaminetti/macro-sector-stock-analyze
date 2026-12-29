import asyncio
import hashlib
import html
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any
from xml.etree import ElementTree

import httpx

from app.config import Settings
from app.providers.base import DataProvider, ProviderResult
from app.providers.http import get_with_retries


FEEDS = (
    (
        "Consiglio dell'Unione europea",
        "https://www.consilium.europa.eu/en/rss/pressreleases.ashx",
        "https://www.consilium.europa.eu/en/about-site/rss/",
    ),
    (
        "ONU — Peace and Security",
        "https://news.un.org/feed/subscribe/en/news/topic/peace-and-security/feed/rss.xml",
        "https://news.un.org/en/news/topic/peace-and-security",
    ),
)

RISK_RULES: tuple[dict[str, Any], ...] = (
    {
        "id": "russia-ukraine",
        "area": "Russia, Ucraina e sanzioni",
        "tokens": ("ukraine", "ukrainian", "russia", "russian", "kremlin", "crimea"),
        "base_score": 68,
        "affected": ["Energia", "Industriali", "Finanziari", "Materiali"],
        "sector_effects": {"Energia": 44, "Industriali": 46, "Finanziari": 42, "Materiali": 48},
        "mechanism": "sanzioni, prezzi energetici, catene di fornitura e premio per il rischio europeo",
    },
    {
        "id": "middle-east",
        "area": "Medio Oriente e rotte energetiche",
        "tokens": ("israel", "gaza", "iran", "lebanon", "syria", "yemen", "houthi", "hamas", "middle east"),
        "base_score": 70,
        "affected": ["Energia", "Industriali", "Materiali", "Consumi ciclici"],
        "sector_effects": {"Energia": 52, "Industriali": 44, "Materiali": 46, "Consumi ciclici": 42},
        "mechanism": "rischio su petrolio e gas, trasporti, assicurazioni e domanda discrezionale",
    },
    {
        "id": "trade-technology",
        "area": "Frammentazione commerciale e tecnologia",
        "tokens": ("tariff", "trade war", "export control", "semiconductor", "china", "taiwan", "technology restriction"),
        "base_score": 60,
        "affected": ["Tecnologia", "Industriali", "Consumi ciclici", "Materiali"],
        "sector_effects": {"Tecnologia": 40, "Industriali": 44, "Consumi ciclici": 43, "Materiali": 47},
        "mechanism": "dazi, controlli all'export, rilocalizzazione e accesso a semiconduttori e materie prime",
    },
    {
        "id": "cyber-hybrid",
        "area": "Cybersecurity e minacce ibride",
        "tokens": ("cyber", "hybrid threat", "hybrid activ", "disinformation", "sabotage", "critical infrastructure"),
        "base_score": 58,
        "affected": ["Tecnologia", "Finanziari", "Comunicazioni", "Utilities"],
        "sector_effects": {"Tecnologia": 56, "Finanziari": 42, "Comunicazioni": 44, "Utilities": 40},
        "mechanism": "costi di sicurezza, interruzioni operative e domanda per infrastrutture cyber",
    },
    {
        "id": "defense-security",
        "area": "Difesa e sicurezza europea",
        "tokens": ("defence", "defense", "military", "nato", "arms", "missile", "drone strike"),
        "base_score": 57,
        "affected": ["Industriali", "Tecnologia", "Materiali"],
        "sector_effects": {"Industriali": 64, "Tecnologia": 58, "Materiali": 55},
        "mechanism": "maggiore spesa per difesa, riarmo, aerospazio, elettronica e materiali strategici",
    },
    {
        "id": "shipping-routes",
        "area": "Rotte commerciali e logistica",
        "tokens": ("red sea", "shipping", "maritime", "strait", "port attack", "supply chain"),
        "base_score": 64,
        "affected": ["Industriali", "Energia", "Consumi ciclici"],
        "sector_effects": {"Industriali": 43, "Energia": 48, "Consumi ciclici": 41},
        "mechanism": "tempi di consegna, noli, assicurazioni e costo delle merci importate",
    },
    {
        "id": "africa-instability",
        "area": "Instabilità e conflitti in Africa",
        "tokens": ("sudan", "sahel", "congo", "drc", "somalia", "libya", "coup", "africa"),
        "base_score": 58,
        "affected": ["Materiali", "Energia", "Industriali"],
        "sector_effects": {"Materiali": 44, "Energia": 47, "Industriali": 46},
        "mechanism": "offerta di materie prime, sicurezza degli investimenti e infrastrutture regionali",
    },
)


def _clean(value: str) -> str:
    value = re.sub(r"<[^>]+>", " ", html.unescape(value or ""))
    return re.sub(r"\s+", " ", value).strip()


def _date(value: str) -> datetime:
    if not value:
        return datetime.now(timezone.utc)
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return datetime.now(timezone.utc)
    return (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def _matches_token(text: str, token: str) -> bool:
    if " " in token:
        return token in text
    return re.search(rf"\b{re.escape(token)}\b", text) is not None


def parse_geopolitical_feed(content: bytes, source: str, source_page: str, max_items: int) -> list[dict[str, Any]]:
    root = ElementTree.fromstring(content)
    rows: list[dict[str, Any]] = []
    atom_updated = "{http://www.w3.org/2005/Atom}updated"
    for item in root.findall(".//item")[:max_items]:
        title = _clean(item.findtext("title") or "")
        url = _clean(item.findtext("link") or "")
        summary = _clean(item.findtext("description") or "")
        published = item.findtext("pubDate") or item.findtext(atom_updated) or item.findtext("date") or ""
        categories = [_clean(node.text or "") for node in item.findall("category") if node.text]
        if not title or not url:
            continue
        published_at = _date(published).isoformat()
        rows.append(
            {
                "event_id": "geo-" + hashlib.sha256(url.encode("utf-8")).hexdigest()[:20],
                "title": title,
                "summary": summary[:900] or "Sintesi non fornita dal feed ufficiale.",
                "url": url,
                "source": source,
                "source_page": source_page,
                "published_at": published_at,
                "categories": categories,
                "demo": False,
            }
        )
    return rows


def build_geopolitical_risks(events: list[dict[str, Any]], lookback_days: int, now: datetime | None = None) -> list[dict[str, Any]]:
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=lookback_days)
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    rules = {rule["id"]: rule for rule in RISK_RULES}
    for event in events:
        published = _date(event.get("published_at", ""))
        if published < cutoff:
            continue
        text = " ".join([event.get("title", ""), event.get("summary", ""), *event.get("categories", [])]).casefold()
        matched = [rule for rule in RISK_RULES if any(_matches_token(text, token) for token in rule["tokens"])]
        for rule in matched:
            grouped[rule["id"]].append({**event, "published_at": published.isoformat()})

    risks: list[dict[str, Any]] = []
    for risk_id, matched_events in grouped.items():
        rule = rules[risk_id]
        matched_events.sort(key=lambda item: item["published_at"], reverse=True)
        latest_at = _date(matched_events[0]["published_at"])
        age_days = max(0, (now - latest_at).days)
        recency_bonus = max(0, 14 - age_days / max(1, lookback_days) * 14)
        corroboration = min(10, (len(matched_events) - 1) * 2)
        score = round(min(95, rule["base_score"] + recency_bonus + corroboration), 1)
        level = "alto" if score >= 75 else "medio" if score >= 55 else "basso"
        source_count = len({item["source"] for item in matched_events})
        confidence = round(min(0.92, 0.52 + source_count * 0.10 + min(0.20, len(matched_events) * 0.025)), 2)
        latest = matched_events[0]
        risks.append(
            {
                "id": risk_id,
                "area": rule["area"],
                "level": level,
                "score": score,
                "confidence": confidence,
                "event": latest["title"],
                "summary": latest["summary"],
                "affected": rule["affected"],
                "sector_effects": rule["sector_effects"],
                "mechanism": rule["mechanism"],
                "event_count": len(matched_events),
                "source_count": source_count,
                "as_of": latest["published_at"],
                "evidence": [
                    {
                        "title": item["title"],
                        "url": item["url"],
                        "source": item["source"],
                        "published_at": item["published_at"],
                    }
                    for item in matched_events[:3]
                ],
                "kind": "deduzione rule-based da comunicati istituzionali; non previsione",
                "demo": False,
            }
        )
    return sorted(risks, key=lambda item: (item["score"], item["as_of"]), reverse=True)


class GeopoliticalRiskProvider(DataProvider):
    name = "geopolitical_official"
    kind = "geopolitica e trasmissione settoriale"

    def __init__(self, settings: Settings):
        self.settings = settings

    async def _feed(self, client: httpx.AsyncClient, source: str, url: str, source_page: str) -> list[dict[str, Any]]:
        response = await get_with_retries(client, self.settings, url)
        return parse_geopolitical_feed(response.content, source, source_page, self.settings.geopolitical_max_items)

    async def fetch(self) -> ProviderResult:
        if not self.settings.geopolitical_enabled:
            return ProviderResult(self.name, {}, False, missing=["provider geopolitico disabilitato"])
        events: list[dict[str, Any]] = []
        errors: list[str] = []
        try:
            async with httpx.AsyncClient(
                timeout=self.settings.request_timeout_seconds,
                follow_redirects=True,
                headers={"User-Agent": self.settings.public_api_user_agent},
            ) as client:
                results = await asyncio.gather(
                    *(self._feed(client, source, url, page) for source, url, page in FEEDS),
                    return_exceptions=True,
                )
            for result in results:
                if isinstance(result, Exception):
                    errors.append(f"Feed geopolitico ufficiale: {result}")
                else:
                    events.extend(result)
        except Exception as exc:
            errors.append(f"Fonti geopolitiche ufficiali non disponibili: {exc}")
        unique_events = list({event["url"]: event for event in events}.values())
        risks = build_geopolitical_risks(unique_events, self.settings.geopolitical_lookback_days)
        return ProviderResult(
            self.name,
            {
                "events": sorted(unique_events, key=lambda item: item["published_at"], reverse=True),
                "risks": risks,
                "acquired_at": datetime.now(timezone.utc).isoformat(),
                "methodology": "Regole esplicite su comunicati Consiglio UE e notizie ONU Peace and Security; score da gravità base, recenza e numero di evidenze.",
            },
            False,
            errors,
            [] if risks else ["eventi geopolitici ufficiali classificabili nel periodo"],
        )
