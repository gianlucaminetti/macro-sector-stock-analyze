import hashlib
from datetime import datetime, timezone
from math import sqrt
from statistics import mean, pstdev
from typing import Any

from app.schemas import UserSettings
from app.scoring import ALGORITHM_VERSION
from app.services.live_ranking import LIVE_RANKING_VERSION, build_live_rankings

MACRO_RULE_VERSION = "2.1.0-official-macro-cycle-outlook"


def _change(latest: float, prior: float) -> float | None:
    if prior == 0:
        return None
    return round((latest / prior - 1) * 100, 2)


def _inflation_analysis(
    indicators: list[dict[str, Any]], geopolitical_risks: list[dict[str, Any]]
) -> dict[str, Any]:
    by_id = {item["id"]: item for item in indicators if item.get("id")}
    inflation = by_id.get("ea_inflation")
    if not inflation:
        return {
            "status": "evidenza insufficiente",
            "classification": "non determinabile",
            "short_term": "Dati HICP dell'area euro non disponibili.",
            "medium_term": "Scenario non formulato senza una serie ufficiale aggiornata.",
            "confidence": 0.0,
            "history": [],
        }

    observations = sorted(inflation.get("observations", []), key=lambda row: row["date"])
    values = [float(row["value"]) for row in observations]
    current = float(inflation["value"])
    three_month_delta = None
    if len(values) >= 6:
        three_month_delta = round(mean(values[-3:]) - mean(values[-6:-3]), 2)
    growth = [
        by_id[key]
        for key in ("ea_gdp_qoq", "ea_industrial_production", "ea_retail_sales")
        if key in by_id
    ]
    weak_growth = [item for item in growth if float(item["value"]) < 0]
    energy_risk = max(
        (
            float(risk.get("score", 0))
            for risk in geopolitical_risks
            if risk.get("id") in {"middle-east", "russia-ukraine", "shipping-routes"}
        ),
        default=0.0,
    )

    if current < 0:
        classification = "deflazione"
        explanation = "Il livello generale dei prezzi HICP è in calo su base annua."
    elif current >= 3 and len(weak_growth) >= 2:
        classification = "stagflazione"
        explanation = "Inflazione superiore al 3% e almeno due segnali reali di attività sono negativi."
    elif (three_month_delta is not None and three_month_delta <= -0.1) or inflation.get("trend") == "in diminuzione":
        classification = "disinflazione"
        explanation = "I prezzi continuano a crescere, ma il ritmo dell'inflazione si sta riducendo."
    elif current >= 2.5 or inflation.get("trend") == "in aumento":
        classification = "inflazione"
        explanation = "L'inflazione è positiva e mostra pressione o permanenza sopra l'area di stabilità."
    else:
        classification = "stabilità dei prezzi"
        explanation = "L'inflazione è positiva ma contenuta, senza un chiaro segnale di accelerazione."

    if classification == "deflazione":
        short_term = "Bias deflazionistico nel breve: probabile debolezza della domanda finché l'HICP non torna positivo."
        medium_term = "Nel medio termine è più plausibile una normalizzazione che una deflazione persistente, ma dipende dalla ripresa dell'attività e dalla risposta BCE."
    elif classification == "stagflazione":
        short_term = "Pressioni sui prezzi e attività debole possono coesistere; il margine per un rapido allentamento monetario resta limitato."
        medium_term = "La normalizzazione richiede attenuazione degli shock energetici e recupero dell'offerta; crescita e margini restano vulnerabili."
    elif classification == "disinflazione":
        short_term = "Il rallentamento dell'inflazione può proseguire, con possibili oscillazioni mensili legate soprattutto a energia e servizi."
        medium_term = "Lo scenario centrale è un avvicinamento graduale alla stabilità dei prezzi, se salari, servizi ed energia non riaccelerano."
    elif classification == "inflazione":
        short_term = "È probabile che le pressioni restino visibili nel breve; un rientro lineare non è ancora confermato dai dati."
        medium_term = "Il rientro dipenderà dalla trasmissione dei tassi e dall'assenza di nuovi shock energetici o commerciali."
    else:
        short_term = "Inflazione verosimilmente vicina all'area di stabilità, con variazioni mensili non necessariamente indicative di un nuovo regime."
        medium_term = "Lo scenario resta equilibrato, ma servizi, salari ed energia determineranno l'eventuale deviazione dal target BCE."

    risks = ["inflazione dei servizi e dinamica salariale", "trasmissione dei tassi BCE alla domanda"]
    if energy_risk >= 75:
        risks.insert(0, "shock energetici e logistici: rischio al rialzo rilevante nella mappa geopolitica")
    confidence = round(min(0.88, 0.5 + min(len(observations), 12) * 0.02 + len(growth) * 0.04), 2)
    return {
        "status": "disponibile",
        "classification": classification,
        "current": round(current, 2),
        "unit": inflation["unit"],
        "date": inflation["date"],
        "trend": inflation.get("trend"),
        "three_month_delta": three_month_delta,
        "explanation": explanation,
        "short_term": short_term,
        "medium_term": medium_term,
        "drivers": [
            f"HICP area euro {current:.2f}% a/a",
            f"attività negativa in {len(weak_growth)} indicatori su {len(growth)} disponibili",
            f"rischio geopolitico energia/logistica {energy_risk:.0f}/100",
        ],
        "risks": risks,
        "confidence": confidence,
        "history": observations[-13:],
        "source": inflation["source"],
        "source_url": inflation["source_url"],
        "kind": f"scenario condizionale rule-based ({MACRO_RULE_VERSION}), non previsione certa",
    }


def _gold_analysis(
    indicators: list[dict[str, Any]],
    inflation_analysis: dict[str, Any],
    geopolitical_risks: list[dict[str, Any]],
    weekly_history: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    by_id = {item["id"]: item for item in indicators}
    gold = by_id.get("gold_usd_oz")
    eur_usd = by_id.get("eur_usd")
    if not gold:
        return {
            "status": "evidenza insufficiente",
            "trend": "non determinabile",
            "short_term": "Prezzi mensili ufficiali dell'oro non disponibili.",
            "medium_term": "Scenario non formulato senza uno storico verificabile.",
            "confidence": 0.0,
            "history": [],
        }

    gold_rows = sorted(gold.get("observations", []), key=lambda row: row["date"])
    usd_values = [float(row["value"]) for row in gold_rows]
    rates_by_month: dict[str, list[float]] = {}
    for row in (eur_usd or {}).get("observations", []):
        month = str(row["date"])[:7]
        rates_by_month.setdefault(month, []).append(float(row["value"]))
    monthly_rates = {month: mean(values) for month, values in rates_by_month.items()}
    history = []
    for row in gold_rows:
        rate = monthly_rates.get(row["date"])
        history.append(
            {
                "date": row["date"],
                "usd_oz": round(float(row["value"]), 2),
                "eur_oz": round(float(row["value"]) / rate, 2) if rate else None,
            }
        )
    comparable_eur = [row for row in history if row["eur_oz"] is not None]

    def period_change(values: list[float], months: int) -> float | None:
        return _change(values[-1], values[-months - 1]) if len(values) > months else None

    usd_changes = {period: period_change(usd_values, months) for period, months in (("1m", 1), ("3m", 3), ("12m", 12))}
    eur_values = [float(row["eur_oz"]) for row in comparable_eur]
    eur_changes = {period: period_change(eur_values, months) for period, months in (("1m", 1), ("3m", 3), ("12m", 12))}
    signal = eur_changes["3m"] if eur_changes["3m"] is not None else usd_changes["3m"]
    if signal is None:
        trend = "non determinabile"
    elif signal > 3:
        trend = "rialzista"
    elif signal < -3:
        trend = "ribassista"
    else:
        trend = "laterale/consolidamento"

    monthly_returns = [
        usd_values[index] / usd_values[index - 1] - 1
        for index in range(max(1, len(usd_values) - 12), len(usd_values))
        if usd_values[index - 1]
    ]
    volatility = round(pstdev(monthly_returns) * sqrt(12) * 100, 1) if len(monthly_returns) >= 2 else None
    one_month = eur_changes["1m"] if eur_changes["1m"] is not None else usd_changes["1m"]
    if one_month is not None and signal is not None and one_month > 0 and signal > 0:
        short_term = "Momentum ancora positivo, ma dopo rialzi rapidi aumenta la probabilità di consolidamenti e volatilità."
    elif one_month is not None and signal is not None and one_month < 0 and signal < 0:
        short_term = "Momentum debole nel breve; il primo segnale di stabilizzazione sarebbe l'interruzione della sequenza mensile negativa."
    else:
        short_term = "Segnali misti: scenario più coerente con consolidamento e volatilità che con una direzione lineare."

    geopolitical_score = max((float(risk.get("score", 0)) for risk in geopolitical_risks), default=0.0)
    inflation_regime = inflation_analysis.get("classification", "non determinabile")
    if geopolitical_score >= 75:
        medium_term = "Il rischio geopolitico elevato sostiene la funzione di bene rifugio; tassi reali, dollaro e prese di profitto possono però produrre correzioni anche ampie."
    elif inflation_regime in {"disinflazione", "stabilità dei prezzi"}:
        medium_term = "Un eventuale calo dei tassi reali sarebbe favorevole, mentre euro forte e riduzione dell'avversione al rischio limiterebbero il prezzo in EUR."
    else:
        medium_term = "Scenario bilanciato: protezione da inflazione e incertezza da confrontare con il costo opportunità di tassi reali elevati."

    chart_history = history[-13:]
    chart_frequency = "mensile"
    if weekly_history:
        weekly_chart = []
        for row in weekly_history:
            month = str(row.get("date", ""))[:7]
            rate = monthly_rates.get(month)
            if isinstance(row.get("value"), (int, float)):
                weekly_chart.append({"date": row["date"], "usd_oz": round(float(row["value"]), 2), "eur_oz": round(float(row["value"]) / rate, 2) if rate else None})
        if weekly_chart:
            chart_history, chart_frequency = weekly_chart[-53:], "settimanale IBKR (COMEX)"
    latest_eur = history[-1]["eur_oz"] if history else None
    return {
        "status": "disponibile",
        "trend": trend,
        "date": gold["date"],
        "current_usd_oz": round(float(gold["value"]), 2),
        "current_eur_oz": latest_eur,
        "changes_usd": usd_changes,
        "changes_eur": eur_changes,
        "annualized_volatility": volatility,
        "short_term": short_term,
        "medium_term": medium_term,
        "drivers": [
            f"momentum a 3 mesi: {signal:+.2f}%" if signal is not None else "momentum a 3 mesi non disponibile",
            f"massimo rischio geopolitico rilevato: {geopolitical_score:.0f}/100",
            "conversione EUR influenzata dal cambio EUR/USD BCE",
        ],
        "risks": ["tassi reali in aumento", "rafforzamento dell'euro per il rendimento in EUR", "rapida riduzione dell'avversione al rischio"],
        "confidence": round(min(0.86, 0.48 + min(len(gold_rows), 13) * 0.02 + (0.1 if latest_eur else 0)), 2),
        "history": chart_history,
        "chart_frequency": chart_frequency,
        "source": gold["source"],
        "source_url": gold["source_url"],
        "kind": f"scenario condizionale rule-based ({MACRO_RULE_VERSION}), non target di prezzo",
    }


def _macro_regime(indicators: list[dict]) -> dict[str, Any]:
    by_id = {item["id"]: item for item in indicators}
    relevant_ids = {
        "ea_inflation",
        "ea_gdp_qoq",
        "ea_unemployment",
        "ea_industrial_production",
        "ea_retail_sales",
        "ecb_deposit_rate",
        "eur_usd",
    }
    relevant = [by_id[key] for key in relevant_ids if key in by_id]
    if len(relevant) < 4:
        return {
            "regime": "evidenza insufficiente",
            "classification": "deduzione rule-based non eseguita: copertura insufficiente",
            "confidence": round(len(relevant) / len(relevant_ids) * 0.5, 2),
            "trend": "non determinabile",
            "supporting": [],
            "contrary": [],
            "indicators": indicators,
        }

    inflation = by_id.get("ea_inflation")
    growth = [
        by_id[key]
        for key in ("ea_gdp_qoq", "ea_industrial_production", "ea_retail_sales")
        if key in by_id
    ]
    negative_growth = [item for item in growth if float(item["value"]) < 0]
    positive_growth = [item for item in growth if float(item["value"]) > 0]
    inflation_value = float(inflation["value"]) if inflation else None
    inflation_trend = inflation.get("trend") if inflation else None

    if len(negative_growth) >= 2 and inflation_value is not None and inflation_value > 3:
        regime = "stagflazione"
    elif len(negative_growth) >= 2:
        regime = "crescita in rallentamento"
    elif inflation_value is not None and inflation_value > 3 and inflation_trend == "in aumento":
        regime = "inflazione persistente"
    elif inflation and inflation_trend == "in diminuzione" and len(positive_growth) >= len(negative_growth):
        regime = "disinflazione"
    elif len(positive_growth) >= 2:
        regime = "crescita in accelerazione"
    else:
        regime = "scenario incerto o misto"

    descriptions = [
        f"{item['name']}: {item['value']} {item['unit']} ({item['date']}, {item['trend']})"
        for item in relevant
    ]
    supporting: list[str] = []
    contrary: list[str] = []
    for item, description in zip(relevant, descriptions, strict=True):
        value = float(item["value"])
        supports = True
        if regime == "disinflazione":
            supports = item["id"] == "ea_inflation" and item["trend"] == "in diminuzione" or item["id"] in {row["id"] for row in positive_growth}
        elif regime in {"crescita in rallentamento", "stagflazione"}:
            supports = item["id"] in {row["id"] for row in negative_growth} or (item["id"] == "ea_inflation" and value > 3)
        elif regime == "inflazione persistente":
            supports = item["id"] == "ea_inflation" and value > 3
        elif regime == "crescita in accelerazione":
            supports = item["id"] in {row["id"] for row in positive_growth}
        else:
            supports = item.get("trend") in {"in aumento", "stabile"}
        (supporting if supports else contrary).append(description)

    confidence = round(min(0.82, 0.3 + len(relevant) * 0.07), 2)
    return {
        "regime": regime,
        "classification": f"deduzione rule-based ({MACRO_RULE_VERSION}), non previsione",
        "confidence": confidence,
        "trend": "valutato sulle ultime due osservazioni disponibili per serie",
        "supporting": supporting,
        "contrary": contrary,
        "indicators": indicators,
    }


def build_business_cycle_analysis(indicators: list[dict[str, Any]]) -> dict[str, Any]:
    """Classifica il ciclo con regole esplicite su PIL, produzione, consumi e lavoro."""
    by_id = {item["id"]: item for item in indicators if item.get("id")}
    gdp = by_id.get("ea_gdp_qoq")
    production = by_id.get("ea_industrial_production")
    retail = by_id.get("ea_retail_sales")
    unemployment = by_id.get("ea_unemployment")
    required = [gdp, production, retail, unemployment]
    coverage = sum(item is not None for item in required)
    guide_url = "https://it.wikipedia.org/wiki/Ciclo_economico#Fasi_del_ciclo_economico"
    if not gdp or coverage < 3:
        return {
            "status": "evidenza insufficiente",
            "phase": "non determinabile",
            "label": "Fase ciclica non determinabile",
            "confidence": round(coverage / 4 * 0.5, 2),
            "short_term": {"phase": "non determinabile", "confidence": 0.0, "explanation": "Copertura insufficiente per uno scenario a 0–6 mesi."},
            "medium_term": {"phase": "non determinabile", "confidence": 0.0, "explanation": "Copertura insufficiente per uno scenario a 6–18 mesi."},
            "evidence": [],
            "contrary": ["Servono almeno PIL e due indicatori tra produzione, vendite e disoccupazione."],
            "source_url": guide_url,
        }

    def value(item: dict[str, Any] | None) -> float | None:
        try:
            return float(item["value"]) if item is not None else None
        except (KeyError, TypeError, ValueError):
            return None

    gdp_value = value(gdp)
    production_value = value(production)
    retail_value = value(retail)
    unemployment_value = value(unemployment)
    gdp_history = [
        float(row["value"])
        for row in sorted(gdp.get("observations", []), key=lambda row: str(row["date"]))
        if row.get("value") is not None
    ]
    if not gdp_history and gdp_value is not None:
        gdp_history = [gdp_value]
    previous_gdp = gdp_history[-2] if len(gdp_history) >= 2 else None
    two_negative_quarters = len(gdp_history) >= 2 and all(item < 0 for item in gdp_history[-2:])
    gdp_improving = previous_gdp is not None and gdp_value is not None and gdp_value > previous_gdp
    activity_values = [item for item in (gdp_value, production_value, retail_value) if item is not None]
    positive_activity = sum(item > 0 for item in activity_values)
    negative_activity = sum(item < 0 for item in activity_values)
    unemployment_trend = str((unemployment or {}).get("trend", "non determinabile"))

    if (
        two_negative_quarters
        and production_value is not None
        and production_value <= 0
        and unemployment_value is not None
        and unemployment_value >= 8
        and unemployment_trend != "in diminuzione"
    ):
        phase = "depressione"
        label = "Depressione / ristagno profondo"
        explanation = "Contrazione del PIL confermata, produzione non positiva e disoccupazione elevata soddisfano la regola più restrittiva del modello."
    elif two_negative_quarters:
        phase = "recessione"
        label = "Recessione"
        explanation = "Il PIL reale risulta negativo per almeno due trimestri consecutivi, criterio usato dalla guida per identificare una recessione."
    elif gdp_value is not None and gdp_value > 0 and previous_gdp is not None and previous_gdp <= 0:
        phase = "ripresa"
        label = "Ripresa"
        explanation = "Il PIL è tornato positivo dopo una lettura non positiva; produzione, consumi e lavoro determinano quanto la ripresa sia diffusa."
    elif gdp_value is not None and gdp_value > 0:
        phase = "espansione"
        label = "Espansione" if positive_activity >= 3 else "Espansione debole / disomogenea"
        explanation = "Il PIL è positivo; l'intensità della fase dipende dalla conferma di produzione, vendite e occupazione."
    else:
        phase = "transizione"
        label = "Rallentamento — recessione non confermata"
        explanation = "Il PIL non è positivo, ma non risultano due trimestri consecutivi di contrazione: il modello non dichiara una recessione."

    evidence = [f"PIL reale area euro: {gdp_value:+.2f}% t/t" if gdp_value is not None else "PIL non disponibile"]
    if previous_gdp is not None:
        evidence.append(f"trimestre precedente: {previous_gdp:+.2f}% t/t")
    if production_value is not None:
        evidence.append(f"produzione industriale: {production_value:+.2f}% m/m")
    if retail_value is not None:
        evidence.append(f"vendite al dettaglio: {retail_value:+.2f}% m/m")
    if unemployment_value is not None:
        evidence.append(f"disoccupazione: {unemployment_value:.2f}% ({unemployment_trend})")
    contrary = []
    if positive_activity and negative_activity:
        contrary.append(f"segnali reali discordanti: {positive_activity} positivi e {negative_activity} negativi")
    if len(gdp_history) < 2:
        contrary.append("storico PIL insufficiente per verificare due trimestri consecutivi")

    policy = by_id.get("ecb_deposit_rate")
    inflation = by_id.get("ea_inflation")
    momentum = (1 if (gdp_value or 0) > 0 else -1) + (1 if (production_value or 0) > 0 else -1) + (1 if (retail_value or 0) > 0 else -1)
    if unemployment_trend == "in diminuzione":
        momentum += 1
    elif unemployment_trend == "in aumento":
        momentum -= 1
    if policy and policy.get("trend") == "in diminuzione":
        momentum += 0.5
    elif policy and policy.get("trend") == "in aumento":
        momentum -= 0.5
    if inflation and value(inflation) is not None and value(inflation) > 3 and inflation.get("trend") == "in aumento":
        momentum -= 0.5

    if phase == "espansione":
        short_phase = "espansione" if momentum >= 1 else "espansione debole / rischio di rallentamento"
        short_explanation = "La crescita resta lo scenario centrale, ma richiede conferma congiunta da produzione, consumi e lavoro."
    elif phase == "ripresa":
        short_phase = "espansione" if momentum >= 2 else "ripresa"
        short_explanation = "Il passaggio a un'espansione più stabile dipende dalla diffusione dei segnali positivi oltre il PIL."
    elif phase in {"recessione", "depressione"}:
        short_phase = "ripresa" if gdp_improving and momentum >= 0 else phase
        short_explanation = "Un'inversione richiede PIL in miglioramento e conferme da produzione, domanda e occupazione."
    else:
        short_phase = "ripresa" if momentum >= 1 else "rischio recessivo" if momentum <= -1 else "transizione"
        short_explanation = "I segnali non consentono una fase classica univoca; il saldo degli indicatori determina il bias di breve."

    policy_easing = bool(policy and policy.get("trend") == "in diminuzione")
    if short_phase == "ripresa" and momentum >= 1:
        medium_phase = "espansione"
        medium_explanation = "Scenario condizionale: la ripresa può evolvere in espansione se domanda e produzione restano positive."
    elif short_phase in {"recessione", "depressione", "rischio recessivo"} and policy_easing and gdp_improving:
        medium_phase = "ripresa"
        medium_explanation = "Scenario condizionale: miglioramento del PIL e politica meno restrittiva rendono plausibile una ripresa, non ancora confermata."
    elif short_phase.startswith("espansione"):
        medium_phase = "espansione" if momentum >= 1 else "transizione / rallentamento"
        medium_explanation = "La permanenza in espansione dipende dalla tenuta dell'attività reale e dall'assenza di nuove restrizioni monetarie o shock."
    else:
        medium_phase = short_phase
        medium_explanation = "Non emerge un catalizzatore verificabile sufficiente per ipotizzare un cambio di fase nel medio termine."

    agreement = max(positive_activity, negative_activity) / max(1, len(activity_values))
    confidence = min(0.86, 0.4 + coverage * 0.07 + (0.06 if len(gdp_history) >= 2 else 0) + agreement * 0.08)
    if phase == "transizione":
        confidence = min(confidence, 0.58)
    confidence = round(confidence, 2)
    return {
        "status": "disponibile",
        "phase": phase,
        "label": label,
        "confidence": confidence,
        "date": gdp.get("date"),
        "explanation": explanation,
        "short_term": {"phase": short_phase, "confidence": round(max(0.35, confidence - 0.08), 2), "explanation": short_explanation},
        "medium_term": {"phase": medium_phase, "confidence": round(max(0.3, confidence - 0.16), 2), "explanation": medium_explanation},
        "evidence": evidence,
        "contrary": contrary,
        "metrics": {
            "positive_activity": positive_activity,
            "negative_activity": negative_activity,
            "two_negative_gdp_quarters": two_negative_quarters,
            "momentum_balance": momentum,
        },
        "method": f"classificazione rule-based ({MACRO_RULE_VERSION}); scenari condizionali, non previsione certa",
        "source": "Guida concettuale alle fasi del ciclo economico",
        "source_url": guide_url,
    }


def _news_with_decay(payloads: list[dict], half_life_days: int, now: datetime) -> list[dict]:
    unique: dict[str, dict] = {}
    for payload in payloads:
        for event in payload.get("events", []):
            unique[event["url"]] = dict(event)
    for event in unique.values():
        try:
            published = datetime.fromisoformat(event["published_at"].replace("Z", "+00:00"))
            if published.tzinfo is None:
                published = published.replace(tzinfo=timezone.utc)
            age_days = max(0.0, (now - published.astimezone(timezone.utc)).total_seconds() / 86400)
        except (KeyError, ValueError):
            age_days = 0.0
        event["decayed_relevance"] = round(
            float(event.get("relevance", 0.5)) * (0.5 ** (age_days / half_life_days)), 4
        )
    return sorted(
        unique.values(), key=lambda row: (row["decayed_relevance"], row.get("published_at", "")), reverse=True
    )


def build_real_result(
    settings: UserSettings,
    macro_data: list[dict[str, Any]] | None = None,
    fundamentals_data: dict[str, Any] | None = None,
    etf_data: dict[str, Any] | None = None,
    news_data: list[dict[str, Any]] | None = None,
    universe_data: dict[str, Any] | None = None,
    geopolitics_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    macro_indicators = [
        indicator
        for payload in (macro_data or [])
        for indicator in payload.get("indicators", [])
    ]
    weekly_gold_history = next((payload.get("weekly_gold_history", []) for payload in (macro_data or []) if payload.get("weekly_gold_history")), [])
    macro_indicators = list({item["id"]: item for item in macro_indicators}.values())
    macro_indicators.sort(key=lambda item: (item.get("structural_only", False), item["name"]))
    companies = (fundamentals_data or {}).get("companies", [])
    etfs = (etf_data or {}).get("etfs", [])
    history_by_symbol = {
        str(company.get("symbol") or "").upper(): company
        for company in companies
        if company.get("annual_history")
    }
    effective_universe = dict(universe_data or {})
    effective_universe["instruments"] = [
        {
            **instrument,
            **(
                {
                    "fundamental_history": history_by_symbol[str(instrument.get("symbol") or "").upper()]["annual_history"],
                    "fundamental_history_analysis": history_by_symbol[str(instrument.get("symbol") or "").upper()]["history_analysis"],
                    "fundamental_history_source": "SEC EDGAR XBRL",
                }
                if str(instrument.get("symbol") or "").upper() in history_by_symbol
                else {}
            ),
        }
        for instrument in (universe_data or {}).get("instruments", [])
    ]
    news = _news_with_decay(news_data or [], settings.news_half_life_days, now)
    geopolitical_risks = (geopolitics_data or {}).get("risks", [])
    macro_result = _macro_regime(macro_indicators)
    macro_result["business_cycle"] = build_business_cycle_analysis(macro_indicators)
    inflation_analysis = _inflation_analysis(macro_indicators, geopolitical_risks)
    gold_analysis = _gold_analysis(macro_indicators, inflation_analysis, geopolitical_risks, weekly_gold_history)
    macro_result["inflation_analysis"] = inflation_analysis
    macro_result["gold_analysis"] = gold_analysis
    rankings = build_live_rankings(settings, macro_result, effective_universe, news, geopolitical_risks)
    universe_instruments = effective_universe.get("instruments", [])

    missing = [
        "politica fiscale e industriale strutturata",
        "universo total-market completo USA/Europa/Cina (il ranking usa un campione dinamico IBKR; Cina via Hong Kong)",
        "fondamentali europei non depositati in SEC/EDGAR",
        "valori numerici di target e rating medi Refinitiv non restituiti dal callback scanner IBKR",
    ]
    if len(macro_indicators) < 4:
        missing.append("copertura macro ufficiale sufficiente")
    if gold_analysis.get("status") != "disponibile":
        missing.append("prezzo mensile dell'oro World Bank")
    if not companies:
        missing.append("filing SEC/EDGAR normalizzati")
    if not universe_instruments:
        missing.append("universo dinamico e ratios fondamentali IBKR")
    elif not any(stock.get("analyst_consensus", {}).get("status") == "disponibile" for stock in rankings["stocks"]):
        missing.append("consensus Refinitiv non disponibile nella shortlist corrente")
    if universe_instruments and not (universe_data or {}).get("consensus_revision_comparable_count"):
        missing.append("storico revisioni EPS NTM non ancora confrontabile")
    if not news:
        missing.append("news e comunicati ufficiali")
    if not geopolitical_risks:
        missing.append("rischi geopolitici da fonti istituzionali")
    if not etfs:
        missing.append("ETF UCITS collegati ai settori favoriti")

    sources: list[dict] = []
    for indicator in macro_indicators:
        sources.append(
            {
                "id": f"macro-{indicator['id']}",
                "name": f"{indicator['source']} — {indicator['dataset_code']}",
                "url": indicator["source_url"],
                "published_at": indicator.get("date"),
                "accessed_at": now.isoformat(),
                "source_type": "primary",
                "demo": False,
            }
        )
    if companies:
        sources.extend(
            {
                "id": f"sec-{company['cik']}",
                "name": f"SEC EDGAR — {company['name']}",
                "url": company["source_url"],
                "published_at": None,
                "accessed_at": (fundamentals_data or {}).get("acquired_at", now.isoformat()),
                "source_type": "primary",
                "demo": False,
            }
            for company in companies
        )
    if universe_instruments:
        sources.append(
            {
                "id": "ibkr-dynamic-universe",
                "name": "IBKR scanner Refinitiv, ContractDetails e Fundamental Ratios 258",
                "url": "https://ibkrcampus.com/campus/ibkr-api-page/twsapi-doc/",
                "published_at": None,
                "accessed_at": (universe_data or {}).get("acquired_at", now.isoformat()),
                "source_type": "primary",
                "demo": False,
            }
        )
    for etf in etfs:
        sources.append(
            {
                "id": f"etf-{etf['isin']}",
                "name": f"iShares — {etf['name']}",
                "url": etf["source_url"],
                "published_at": etf.get("metadata_as_of"),
                "accessed_at": now.isoformat(),
                "source_type": "primary",
                "demo": False,
            }
        )
    for event in news:
        sources.append(
            {
                "id": f"news-{event['event_id']}",
                "name": event["source"],
                "url": event["url"],
                "published_at": event["published_at"],
                "accessed_at": event.get("acquired_at", now.isoformat()),
                "source_type": "primary",
                "demo": False,
            }
        )
    for risk in geopolitical_risks:
        for evidence in risk.get("evidence", []):
            sources.append(
                {
                    "id": f"geopolitical-{risk['id']}-{hashlib.sha256(evidence['url'].encode()).hexdigest()[:12]}",
                    "name": evidence["source"],
                    "url": evidence["url"],
                    "published_at": evidence.get("published_at"),
                    "accessed_at": (geopolitics_data or {}).get("acquired_at", now.isoformat()),
                    "source_type": "primary",
                    "demo": False,
                }
            )
    sources = list({item["url"]: item for item in sources}.values())

    macro_coverage = min(1.0, len(macro_indicators) / 12)
    fundamental_coverage = min(1.0, len(universe_instruments) / 50)
    news_coverage = min(1.0, len(news) / 10)
    geopolitical_coverage = min(1.0, len(geopolitical_risks) / 4)
    completeness = round(
        0.35 * macro_coverage + 0.35 * fundamental_coverage + 0.15 * news_coverage + 0.15 * geopolitical_coverage,
        2,
    )

    return {
        "algorithm_version": ALGORITHM_VERSION,
        "macro_rule_version": MACRO_RULE_VERSION,
        "live_ranking_version": LIVE_RANKING_VERSION,
        "as_of": effective_universe.get("acquired_at", now.isoformat()),
        "demo": False,
        "mode": "live-partial",
        "data_label": "DATI REALI — COPERTURA PARZIALE",
        "macro": macro_result,
        "geopolitical_risks": geopolitical_risks,
        "sectors": rankings["sectors"],
        "favored_sectors": rankings["favored_sectors"],
        "penalized_sectors": rankings["penalized_sectors"],
        "stocks": rankings["stocks"],
        "etfs": etfs,
        "etf_methodology": (etf_data or {}).get("methodology"),
        "ranking_audit": rankings["audit"],
        "fundamentals": {
            "companies": companies,
            "coverage_count": len(companies),
            "ibkr_universe_count": len(universe_instruments),
            "ibkr_sector_count": len(rankings["sectors"]),
            "ibkr_consensus_ranked_count": effective_universe.get("consensus_ranked_count", 0),
            "consensus_revision_comparable_count": effective_universe.get("consensus_revision_comparable_count", 0),
            "historical_company_count": len(history_by_symbol),
            "methodology": effective_universe.get("methodology"),
        },
        "universe": effective_universe or {"instruments": [], "cache_status": "unavailable"},
        "news": news,
        "sources": sources,
        "quality": {
            "completeness": completeness,
            "freshness": 1.0 if effective_universe.get("cache_status") == "fresh" else 0.7,
            "source_quality": 0.95 if sources else 0.0,
            "note": "Ranking e shortlist reali derivati dal campione dinamico IBKR, inclusi i rank consensus Refinitiv; i limiti di copertura restano espliciti nell'audit.",
            "coverage": {
                "macro": round(macro_coverage, 2),
                "fundamentals": round(fundamental_coverage, 2),
                "news": round(news_coverage, 2),
                "geopolitics": round(geopolitical_coverage, 2),
            },
            "missing": missing,
        },
        "missing_data": missing,
        "settings": settings.model_dump(),
        "disclaimer": "Strumento di ricerca. Non costituisce consulenza finanziaria né una promessa di rendimento.",
    }
