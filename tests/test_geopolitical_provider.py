from datetime import datetime, timezone

from app.providers.geopolitical import build_geopolitical_risks, parse_geopolitical_feed


def test_parse_consilium_rss_with_atom_updated():
    xml = b"""<?xml version="1.0" encoding="utf-8"?>
    <rss xmlns:a10="http://www.w3.org/2005/Atom"><channel><item>
      <title>EU restrictive measures concerning Russia</title>
      <link>https://www.consilium.europa.eu/en/press/example/</link>
      <description>Measures in response to the situation in Ukraine.</description>
      <a10:updated>2026-07-30T12:30:00Z</a10:updated>
      <category>Foreign affairs</category>
    </item></channel></rss>"""
    rows = parse_geopolitical_feed(
        xml,
        "Consiglio dell'Unione europea",
        "https://www.consilium.europa.eu/en/about-site/rss/",
        10,
    )
    assert len(rows) == 1
    assert rows[0]["title"] == "EU restrictive measures concerning Russia"
    assert rows[0]["published_at"] == "2026-07-30T12:30:00+00:00"
    assert rows[0]["categories"] == ["Foreign affairs"]
    assert rows[0]["demo"] is False


def test_parse_un_rss_pubdate():
    xml = b"""<?xml version="1.0" encoding="utf-8"?>
    <rss><channel><item>
      <title>Security Council discusses Sudan</title>
      <link>https://news.un.org/en/story/example</link>
      <description>Conflict and displacement remain severe.</description>
      <pubDate>Mon, 03 Aug 2026 16:00:00 +0000</pubDate>
    </item></channel></rss>"""
    rows = parse_geopolitical_feed(
        xml,
        "ONU — Peace and Security",
        "https://news.un.org/en/news/topic/peace-and-security",
        10,
    )
    assert rows[0]["published_at"] == "2026-08-03T16:00:00+00:00"
    assert rows[0]["source"] == "ONU — Peace and Security"


def test_build_risks_links_official_events_to_sector_effects():
    events = [
        {
            "title": "EU restrictive measures concerning Russia",
            "summary": "Measures respond to the war in Ukraine.",
            "url": "https://www.consilium.europa.eu/en/press/russia/",
            "source": "Consiglio dell'Unione europea",
            "published_at": "2026-07-30T12:30:00+00:00",
            "categories": ["Foreign affairs"],
        },
        {
            "title": "Gaza conflict raises regional tensions",
            "summary": "The Security Council discussed Israel and Gaza.",
            "url": "https://news.un.org/en/story/gaza/",
            "source": "ONU — Peace and Security",
            "published_at": "2026-08-03T16:00:00+00:00",
            "categories": [],
        },
        {
            "title": "Humanitarian crisis worsens in Sudan",
            "summary": "Conflict continues to affect Sudan.",
            "url": "https://news.un.org/en/story/sudan/",
            "source": "ONU — Peace and Security",
            "published_at": "2026-08-02T10:00:00+00:00",
            "categories": [],
        },
    ]
    risks = build_geopolitical_risks(
        events,
        lookback_days=120,
        now=datetime(2026, 8, 4, tzinfo=timezone.utc),
    )
    by_id = {risk["id"]: risk for risk in risks}
    assert {"russia-ukraine", "middle-east", "africa-instability"} <= set(by_id)
    assert by_id["russia-ukraine"]["level"] in {"medio", "alto"}
    assert by_id["russia-ukraine"]["sector_effects"]["Energia"] == 44
    assert by_id["middle-east"]["affected"]
    assert by_id["africa-instability"]["evidence"][0]["source"] == "ONU — Peace and Security"
    assert all(risk["confidence"] > 0 for risk in risks)
    assert all(risk["demo"] is False for risk in risks)


def test_whole_word_matching_does_not_treat_farms_as_arms():
    events = [
        {
            "title": "Support announced for farms",
            "summary": "Agricultural policy update.",
            "url": "https://example.test/farms",
            "source": "Test",
            "published_at": "2026-08-03T16:00:00+00:00",
            "categories": [],
        }
    ]
    risks = build_geopolitical_risks(
        events,
        lookback_days=30,
        now=datetime(2026, 8, 4, tzinfo=timezone.utc),
    )
    assert not any(risk["id"] == "defense-security" for risk in risks)
