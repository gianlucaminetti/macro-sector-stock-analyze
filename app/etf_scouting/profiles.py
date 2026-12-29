"""Class-level checks for the official Xetra universe, independent of price history."""
import json
import re
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Lock, Thread
from time import sleep
from urllib.request import Request

from app.etf_scouting.data_provider import DEFAULT_CACHE_DIR, _atomic_write_bytes, hub_urlopen
from app.etf_scouting.finect import FINECT
from app.etf_scouting import justetf
from app.etf_scouting.onvista import ONVISTA
from app.etf_scouting.xtrackers import SITE
from app.etf_scouting.universe_loader import _HEDGED_EUR_RE

_LOCK = Lock()
_POLICY = {"Thesaurierend": "acc", "Ausschüttend": "dist"}
_REPLICATION = {"vollreplizierend": "physical", "sampling": "physical", "synthetisch": "synthetic",
                "aktiv gemanagt": "active", "hybrid": "hybrid"}
_REGIONS = {"Europa": "Europa", "Euroland": "Europa", "International": "Mondo",
            "Nordamerika": "Nord America", "Südamerika": "Sud America", "Afrika": "Africa",
            "Schwellenländer": "Emergenti", "Asien": "Asia", "Asien/Pazifik": "Asia"}
_CLASSES = {"Aktien": "equity", "Anleihen": "bond", "Rohstoffaktien": "equity", "Geldmarkt": "money_market",
            "Immobilien": "real_estate"}
_COUNTRIES = {"Irland": "Ireland", "Deutschland": "Germany", "Luxemburg": "Luxembourg", "Bulgarien": "Bulgaria",
              "Frankreich": "France", "Niederlande": "Netherlands", "Italien": "Italy",
              "Schweiz": "Switzerland", "Spanien": "Spain", "Großbritannien": "United Kingdom"}


# Exact share-class evidence for ambiguous product labels, never a family-wide alias.
_DOCUMENTS = {
    "IE00BYSX4283": ("Fidelity", "Fidelity Europe Quality Income UCITS ETF EUR Acc",
                     "https://www.fidelityinternational.com/FILPS/Documents/en/current/ret.en.gb.IE00BYSX4283.pdf"),
    "IE000YUTMIU2": ("Fidelity", "Fidelity Global Quality Income UCITS ETF USD Acc",
                     "https://www.fidelityinternational.com/FILPS/Documents/en/current/pro.en.xx.IE000YUTMIU2.pdf"),
    "IE00BYXVGY31": ("Fidelity", "Fidelity US Quality Income UCITS ETF Acc",
                     "https://www.fidelityinternational.com/FDS/KIID/FIC1/en-gb/"
                     "FIDELITY%20US%20QUALITY%20INCOME%20UCITS%20ETF%20ACC_STRD_en-gb_IE00BYXVGY31.pdf"),
    "IE00BYV1Y969": ("Fidelity", "Fidelity US Quality Income UCITS ETF EUR Hedged Acc",
                     "https://www.fidelityinternational.com/FDS/KIID/FETF/en-gb/"
                     "FETF-Fidelity%20US%20Quality%20Income%20UCITS%20ETF%20EUR%20%28hedged%29%20Acc_strd_en-gb_IE00BYV1Y969.pdf"),
    "LU1681041973": ("Amundi", "Amundi Index Solutions - Amundi MSCI Europe High Dividend Factor UCITS ETF-C",
                     "https://www.amundietf.com/pdfDocuments/kid-priips/LU1681041973/ENG/LUX/20260408"),
}


_DIVIDEND_NAME = re.compile(r"\b(?:super)?dividends?\b|\bdivdax\b", re.I)
_INDEX_RULES = {
    "IE00BYSX4846": ("Fidelity Emerging Markets Quality Income", "https://www.fidelityinternational.com/FILPS/Documents/en/current/ret.en.xx.IE00BYSX4846.pdf"),
    "IE00BYSX4739": ("Fidelity Emerging Markets Quality Income", "https://www.fidelityinternational.com/FILPS/Documents/en/current/ret.en.xx.IE00BYSX4739.pdf"),
    "IE00BYV1YH46": ("Fidelity Global Quality Income", "https://www.fidelityinternational.com/FDS/KIID/FETF/en-gb/FETF-Fidelity%20Global%20Quality%20Income%20UCITS%20ETF%20Income%20EUR%20%28Hedged%29%20Shares_strd_en-gb_IE00BYV1YH46.pdf"),
    "IE00BD6GCF16": ("First Trust US Equity Income", "https://indexes.nasdaqomx.com/docs/Methodology_NQUSHEI.pdf"),
}
for _isin, _market, _ticker in (
    ("IE00B0M63284", "European", "ipre"), ("IE00B1FZS244", "Asia", "iasp"),
    ("IE00BGDPWV87", "Asia", "iasp"), ("IE00B1FZS350", "Developed Markets", "iwdp"),
    ("IE00B1FZSF77", "US", "iusp"),
):
    _title = f"iShares {_market} Property Yield"
    _INDEX_RULES[_isin] = (_title, "https://www.ishares.com/gls-download/literature/fact-sheet/"
                           f"{_ticker}-{_title.lower().replace(' ', '-')}-ucits-etf-fund-fact-sheet-en-gb.pdf")


def _strategy(isin, asset, name, focus, explicit_dividend):
    """Keep income from options separate from a dividend-based security screen."""
    if asset != "equity":
        return asset, ""
    rule = _INDEX_RULES.get(isin)
    if rule and rule[0].casefold() in name.casefold():
        return "dividend", " | Selezione per dividendo documentata: " + rule[1]
    if explicit_dividend or _DIVIDEND_NAME.search(name):
        return "dividend", ""
    if re.search(r"equity premium income|covered call|ishares .*equity high income active", name + " " + focus, re.I):
        return "option_income", " | Strategia con premi da opzioni"
    return "broad_market", ""


def _label(details, key):
    return (details.get(key) or {}).get("name")


def _policy(name):
    acc = re.search(r"\b(?:acc|accumulating|accumulation|capitalisation|capitalization|thesaurierend)\b", name, re.I)
    dist = re.search(r"\b(?:dis|dist|distributing|distribution|distribucion|ausschüttend)\b", name, re.I)
    if bool(acc) == bool(dist):
        return None
    return "acc" if acc else "dist"


def _issuer_classes(folder, now):
    """Match the exact share class in the existing official iShares feed."""
    try:
        feed = json.loads((folder / "ishares.json").read_bytes())
        stamp = datetime.fromisoformat(feed["downloaded"])
        if not timedelta() <= now - stamp <= timedelta(days=7):
            return {}
        classes = {}
        for record in feed["payload"].values():
            policy = {"Accumulating": "acc", "Distributing": "dist"}.get(record.get("useOfProfits"))
            isin = record.get("isin")
            path = record.get("productPageUrl") or ""
            if policy and isin and path.startswith("/uk/") and record.get("fundName"):
                classes[isin] = {"isin": isin, "name": record["fundName"], "manager": "iShares",
                                 "policy": policy, "url": "https://www.ishares.com" + path,
                                 "downloaded": feed["downloaded"], "asset": record.get("aladdinAssetClass")}
        return classes
    except (ValueError, KeyError, TypeError, AttributeError, OSError):
        return {}


def _xtrackers_class(path, isin, now):
    try:
        row = json.loads(path.read_bytes())
        stamp = datetime.fromisoformat(row["downloaded"])
        if (row["isin"] == isin and timedelta() <= now - stamp <= timedelta(days=7)
                and row.get("policy") in ("acc", "dist") and row.get("official_name")):
            return {"isin": isin, "name": row["official_name"], "manager": "Xtrackers",
                    "policy": row["policy"], "url": SITE + "/en/" + isin + "/",
                    "downloaded": row["downloaded"]}
    except (ValueError, KeyError, TypeError, OSError):
        pass
    return None


def reconcile(etf, profile, identity):
    if etf.issuer_verified or profile["isin"] != etf.isin or identity["isin"] != etf.isin:
        return etf
    details = profile["details"]
    name = details["officialName"]
    policy = _POLICY.get(_label(details, "fundsTypeCapitalisation"))
    replica = _REPLICATION.get(_label(details, "fundsTypeReplication"))
    asset = _CLASSES.get(_label(details, "etfType"))
    region = _label(details, "fundsInvestmentRegion")
    area = _REGIONS.get(region)
    focus = details.get("nameInvestmentFocus") or ""
    if _label(details, "etfType") == "Sonstige":
        if focus == "Commodities":
            asset = "commodity"
        elif details.get("nameTypeFund") == "Dachfonds":
            asset = "fund_of_funds"
        elif details.get("nameTypeFund") == "Alternative Investments":
            asset = "alternative"
    if region == "Nordamerika" and (re.match(r"^Aktien USA\b", focus)
                                    or re.search(r"\b(?:USA?|S&P 500|NASDAQ)\b", name, re.I)):
        area = "USA"
    domicile = _COUNTRIES.get(profile["base"].get("nameCountry"))
    manager = identity.get("manager")
    if not all((policy, asset, replica, area, manager, domicile, focus)) or domicile != etf.domicile:
        return etf
    if identity.get("asset") in ("Equity", "Fixed Income") and asset != {"Equity": "equity", "Fixed Income": "bond"}[identity["asset"]]:
        return etf
    document = _DOCUMENTS.get(etf.isin)
    if document and (identity["name"] != document[1] or _policy(identity["name"]) == "dist" or policy != "acc" or asset != "equity"
                     or ("dividendenstrategie" not in focus.lower()
                         and not (document[0] == "Fidelity" and "quality income" in name.lower()))):
        return etf
    second_policy = identity.get("policy", _policy(identity["name"]))
    if second_policy is None and re.search(r"\bUCITS ETF\b", identity["name"], re.I):
        if re.search(r"\bInc$", identity["name"], re.I):
            second_policy = "dist"
        elif re.search(r"\b(?:EUR|USD|GBP|CHF) Cap$", identity["name"], re.I):
            second_policy = "acc"
    if document and second_policy is None:
        second_policy = "acc"
    # Finect often omits the payout suffix. Its exact traded class identifies
    # the fund; Onvista supplies both the structured field and class suffix.
    combined = name + " " + identity["name"]
    suffix = re.search(r"\b(ACC|DIS)(?: H)?$", name)
    policy_note = ""
    if (second_policy is None and suffix and _policy(name) == policy
            and identity.get("date") and re.search(r"\bUCITS\b", identity["name"], re.I)
            and re.search(r"\bETF\b", identity["name"], re.I)
            and not re.search(r"\b(?:Inc|Income Shares|Cap|Div)\s*$", identity["name"], re.I)):
        second_policy = policy
        policy_note = " | Proventi da Onvista (campo e suffisso concordi), classe per ISIN da Finect"
    if not re.search(r"\bUCITS\b", combined, re.I) or second_policy != policy or _policy(identity["name"]) not in (None, policy):
        return etf
    if not identity.get("name") or _policy(name) not in (None, policy):
        return etf
    if not re.search(r"\bETF\b", combined, re.I):
        return etf
    if not isinstance(manager, str) or not manager.strip() or re.search(r"non[- ]ucits", combined, re.I):
        return etf
    strategy, evidence = _strategy(etf.isin, asset, name, focus, bool(document) or "dividendenstrategie" in focus.lower())
    if strategy == "dividend" and not document and not evidence and not _DIVIDEND_NAME.search(identity["name"]):
        return etf
    policy_note += evidence
    observed = max(profile["downloaded"], identity["downloaded"])[:10]
    second = manager if "url" in identity else "Finect"
    link = identity.get("url", FINECT + etf.isin)
    if document:
        second, _, link = document
    return replace(etf, name=name, issuer=manager, asset_class=asset, income_policy=policy,
                   area=area, strategy=strategy, replication=replica,
                   currency_hedged_eur=bool(_HEDGED_EUR_RE.search(name)), eurozone_eur=region == "Euroland" and etf.listing_currency == "EUR",
                   profile_verified=True, confidence="media",
                   source=f"Xetra (ISIN e quotazione), Onvista (profilo), {second} (classe e gestore)",
                   source_url=ONVISTA + etf.isin, as_of=observed,
                   financial_metadata={**etf.financial_metadata, "profile": {
                       "source": f"Onvista + {second}", "source_url": ONVISTA + etf.isin,
                       "as_of": observed, "confidence": "media",
                       "second_url": link, "note": f"{link} | {identity['name']} | {focus} | {region}" + policy_note + (f" | {FINECT}{etf.isin}" if document else "")}})


def reconcile_justetf(etf, facts, records):
    """Use structured share-class fields, veto conflicting policy or domicile."""
    if (facts.get("isin") != etf.isin or facts.get("Legal structure") != "ETF"
            or facts.get("UCITS compliance") != "Yes" or etf.issuer_verified):
        return etf
    name = facts["name"]
    manager = facts.get("Fund Provider")
    policy = {"Accumulating": "acc", "Distributing": "dist"}.get(facts.get("Distribution policy"))
    if not manager or not policy or facts.get("Fund domicile") != etf.domicile or _policy(name) not in (None, policy):
        return etf
    focus = facts.get("Investment focus", "")
    parts = focus.split(", ")
    asset = {"Equity": "equity", "Bonds": "bond", "Money Market": "money_market",
             "Commodities": "commodity", "Precious Metals": "commodity", "Real Estate": "real_estate",
             "Multi-asset": "multi_asset", "Cryptocurrencies": "crypto"}.get(parts[0])
    region_map = {"United States": "USA", "World": "Mondo", "Europe": "Europa", "Eurozone": "Europa",
                  "Emerging Markets": "Emergenti", "Asia Pacific": "Asia", "Asia": "Asia",
                  "North America": "Nord America", "Latin America": "America Latina"}
    area = next((region_map[s] for s in parts if s in region_map), None)
    replica = {"Physical": "physical", "Synthetic": "synthetic"}.get(facts.get("Replication", "").partition(" ")[0])
    if facts.get("Investment approach") == "Actively managed" or (
            not replica and re.search(r"\bActive UCITS ETF\b", name, re.I)):
        replica = "active"
    sources = []
    for row in records:
        if row["isin"] != etf.isin:
            return etf
        if "details" in row:
            d = row["details"]
            if (_POLICY.get(_label(d, "fundsTypeCapitalisation")) not in (None, policy)
                    or _COUNTRIES.get(row["base"].get("nameCountry")) not in (None, etf.domicile)):
                return etf
            other = _CLASSES.get(_label(d, "etfType"))
            if {other, asset} == {"equity", "bond"}:
                return etf
            asset = asset or other
            area = area or _REGIONS.get(_label(d, "fundsInvestmentRegion"))
            replica = replica or _REPLICATION.get(_label(d, "fundsTypeReplication"))
            sources.append(ONVISTA + etf.isin)
        else:
            if row.get("policy") not in (None, policy) or _policy(row["name"]) not in (None, policy):
                return etf
            sources.append(row.get("url", FINECT + etf.isin))
    if not area and len(parts) > 1:
        country = parts[1]
        if country in ("Germany", "France", "Italy", "Spain", "Switzerland", "United Kingdom",
                       "Bulgaria", "Poland", "Netherlands", "Sweden", "Greece", "Austria"):
            area = "Europa"
        elif country in ("Japan", "China", "India", "Korea", "Taiwan"):
            area = "Asia"
    if not area and asset in ("commodity", "crypto"):
        area = "Non geografico"
    if not all((area, replica, asset, sources)):
        return etf
    index = facts.get("Index", "")
    dividend = "Dividend" in parts or (bool(_DIVIDEND_NAME.search(index))
                                      and not re.search(r"dividend (?:withholding|tax)", index, re.I))
    strategy, evidence = _strategy(etf.isin, asset, name, focus, dividend)
    url = justetf.SITE + etf.isin
    observed = max([facts["downloaded"]] + [row["downloaded"] for row in records])[:10]
    return replace(etf, name=name, issuer=manager, asset_class=asset, income_policy=policy,
                   area=area, strategy=strategy, replication=replica, profile_verified=True,
                   currency_hedged_eur=bool(_HEDGED_EUR_RE.search(name)) and facts.get("Currency hedged") != "No",
                   eurozone_eur="Eurozone" in parts and etf.listing_currency == "EUR",
                   source="Xetra + justETF", source_url=url, as_of=observed, confidence="media",
                   financial_metadata={**etf.financial_metadata, "profile": {
                       "source": "Xetra + justETF", "source_url": url, "as_of": observed, "confidence": "media",
                       "second_url": sources[0], "note": " | ".join([focus, replica, policy, *sources]) + evidence}})


def _download(isin, site):
    if site == justetf.SITE:
        return justetf.download(isin)
    req = Request(site + isin, headers={"User-Agent": "MacroSectorStockAnalyzer-ETFScouting/1.0"})
    with hub_urlopen(req, timeout=10) as response:
        raw = response.read(4000001)
    if len(raw) > 4000000:
        raise ValueError("Scheda troppo grande")
    html = raw.decode()
    if site == ONVISTA:
        data = html.partition('id="__NEXT_DATA__" type="application/json">')[2].lstrip()
        snap = json.JSONDecoder().raw_decode(data)[0]["props"]["pageProps"]["data"]["snapshot"]
        if snap["instrument"]["isin"] != isin:
            raise ValueError("ISIN Onvista discordante")
        return {"details": snap["fundsDetails"], "base": snap["fundsBaseData"]}
    state = json.JSONDecoder().raw_decode(html.partition("window.INITIAL_STATE=")[2].lstrip())[0]
    fund = (json.loads(state) if isinstance(state, str) else state)["fund"]["fund"]["model"]
    if fund["isin"] != isin:
        raise ValueError("ISIN Finect discordante")
    share, = [c for c in fund["classes"] if c["isin"] == isin and c["id"] == fund["class"]["id"]]
    return {"name": share["name"], "manager": fund["managementCompany"]["name"],
            "date": fund["lastQuote"]["datetime"][:10]}


def _refresh(queue):
    try:
        failures = 0
        for isin, path, site in queue:
            try:
                row = _download(isin, site)
                row.update(isin=isin, downloaded=datetime.now(timezone.utc).isoformat())
                _atomic_write_bytes(path, json.dumps(row).encode())
                failures = 0
            except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
                if getattr(exc, "code", None) == 404:
                    failures = 0
                    sleep(0.5)
                    continue
                failures += 1
                if failures >= 8 or getattr(exc, "code", None) in (403, 429):
                    break
            sleep(0.5)
    finally:
        _LOCK.release()


def enrich_profiles(universe, *, as_of=None, folder: Path = DEFAULT_CACHE_DIR / "fund_metadata"):
    if as_of is not None:
        return universe, []
    now = datetime.now(timezone.utc)
    official = _issuer_classes(folder, now)
    queue = []
    output = []
    matched = 0
    for etf in universe:
        if etf.issuer_verified or not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}\d", etf.isin):
            output.append(etf)
            continue
        if etf.isin not in official:
            dws = _xtrackers_class(folder / "xtrackers" / f"{etf.isin}.json", etf.isin, now)
            if dws:
                official[etf.isin] = dws
        records = []
        for directory, site in (("onvista_profiles", ONVISTA), ("finect_identity", FINECT)):
            if site == FINECT and etf.isin in official:
                records.append(official[etf.isin])
                continue
            path = folder / directory / f"{etf.isin}.json"
            try:
                record = json.loads(path.read_bytes())
                age = now - datetime.fromisoformat(record["downloaded"])
                if record["isin"] != etf.isin or not timedelta() <= age <= timedelta(days=7):
                    raise ValueError("Scheda scaduta")
                records.append(record)
            except (ValueError, KeyError, OSError, TypeError):
                queue.append((etf.isin, path, site))
        if len(records) == 2:
            matched += 1
            try:
                etf = reconcile(etf, *records)
            except (TypeError, KeyError, AttributeError):
                pass
        if not etf.profile_verified:
            path = folder / "justetf" / f"{etf.isin}.json"
            try:
                facts = json.loads(path.read_bytes())
                age = now - datetime.fromisoformat(facts["downloaded"])
                if facts["isin"] != etf.isin or not timedelta() <= age <= timedelta(days=7):
                    raise ValueError("Scheda scaduta")
                etf = reconcile_justetf(etf, facts, records)
                if len(records) == 1 and etf.profile_verified:
                    matched += 1
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                queue.append((etf.isin, path, justetf.SITE))
        output.append(etf)
    if queue and _LOCK.acquire(blocking=False):
        Thread(target=_refresh, args=(queue,), daemon=True).start()
    verified = sum(e.profile_verified for e in output)
    return output, [f"Xetra: {matched} ISIN con doppia fonte, {verified} anagrafiche confermate con Onvista, iShares/Xtrackers/Finect o justETF. "
                    f"{len(queue)} schede da acquisire. Eseguire di nuovo lo scouting per leggere gli aggiornamenti."]
