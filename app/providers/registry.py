from dataclasses import dataclass

from app.config import Settings
from app.providers.ibkr_common import ibapi_installed


@dataclass(frozen=True)
class ProviderStatus:
    name: str
    kind: str
    state: str
    limitation: str


def provider_catalog(settings: Settings) -> list[ProviderStatus]:
    catalog = [
        ProviderStatus(
            "Banca centrale europea",
            "tassi ufficiali e EUR/USD",
            "attivo" if settings.ecb_enabled else "disabilitato",
            "API SDMX ufficiale senza chiave; dati correnti e ultime osservazioni",
        ),
        ProviderStatus(
            "Eurostat",
            "macro area euro",
            "attivo" if settings.eurostat_enabled else "disabilitato",
            "HICP ECOICOP 2, PIL, disoccupazione, produzione industriale e vendite; dati revisionabili",
        ),
        ProviderStatus(
            "World Bank Open Data",
            "macro strutturale",
            "attivo" if settings.world_bank_enabled else "disabilitato",
            "Serie annuali senza chiave; utili come contesto, non come indicatore ciclico tempestivo",
        ),
        ProviderStatus(
            "World Bank — Pink Sheet",
            "prezzo mensile dell'oro",
            "attivo" if settings.commodities_enabled else "disabilitato",
            "Prezzo medio mensile in USD/oncia; conversione in EUR con il cambio di riferimento BCE",
        ),
        ProviderStatus(
            "Interactive Brokers — oro COMEX",
            "storico settimanale dell'oro",
            "attivo" if settings.ibkr_enabled and ibapi_installed() else "fallback mensile World Bank",
            "Barre settimanali del future continuo GC, sola lettura e soggette ai permessi di mercato IBKR; i calcoli macro restano basati sulla serie mensile World Bank",
        ),
        ProviderStatus(
            "FRED",
            "macro USA",
            "configurato" if settings.fred_api_key else "non configurato",
            "Fed funds, CPI USA e disoccupazione; richiede FRED_API_KEY",
        ),
        ProviderStatus(
            "SEC EDGAR",
            "filing e fondamentali XBRL",
            (
                "attivo"
                if settings.sec_enabled and settings.sec_user_agent
                else "in attesa del contatto SEC_USER_AGENT"
                if settings.sec_enabled
                else "disabilitato"
            ),
            "Sola lettura; acquisisce fino a quattro esercizi XBRL per i candidati USA dei settori favoriti, senza interpolazioni o normalizzazioni inventate",
        ),
        ProviderStatus(
            "Comunicati ufficiali BCE",
            "news macro e monetarie",
            "attivo" if settings.official_news_enabled else "disabilitato",
            "Feed RSS primari; nessuna analisi automatica del sentiment",
        ),
        ProviderStatus(
            "Consiglio UE + ONU Peace and Security",
            "geopolitica e trasmissione settoriale",
            "attivo" if settings.geopolitical_enabled else "disabilitato",
            "Feed istituzionali; classificazione rule-based con evidenze, recenza, confidenza e meccanismo di trasmissione",
        ),
        ProviderStatus(
            "Interactive Brokers — universo dinamico",
            "scanner USA/Europa/Cina, consensus Refinitiv, settori e fondamentali",
            (
                "attivo"
                if settings.ibkr_enabled and settings.ibkr_universe_enabled and ibapi_installed()
                else "abilitato ma incompleto"
                if settings.ibkr_enabled and settings.ibkr_universe_enabled
                else "disabilitato"
            ),
            "Solo lettura; integra rank relativi per target/prezzo, rating e copertura analisti. L'API scanner non restituisce i valori numerici mostrati nelle colonne TWS. Shanghai e Shenzhen dirette richiedono permessi Stock Connect aggiuntivi.",
        ),
        ProviderStatus(
            "iShares + Interactive Brokers — ETF settoriali",
            "ETF UCITS, costi e storico di mercato",
            "attivo" if settings.ibkr_enabled and ibapi_installed() else "anagrafica UCITS disponibile",
            "TER e caratteristiche da fonti ufficiali iShares; rendimenti, liquidità e volatilità da prezzi adjusted IBKR delayed. La linea di quotazione va verificata nel proprio account prima dell'acquisto.",
        ),
        ProviderStatus(
            "Provider news",
            "news/calendario",
            "feed commerciale disabilitato" if settings.news_provider == "disabled" else "adapter commerciale da configurare",
            "I comunicati BCE e i filing SEC sono già separati; resta opzionale un feed licenziato per copertura globale",
        ),
        ProviderStatus(
            "Modello linguistico",
            "analisi linguistica",
            (
                f"Ollama locale · {settings.ollama_model}"
                if settings.llm_provider == "ollama"
                else "disabilitato"
            ),
            "Solo endpoint localhost; sintetizza documenti SEC/BCE. I punteggi non dipendono dal modello linguistico",
        ),
    ]
    if settings.demo_mode:
        catalog.append(
            ProviderStatus(
                "Fixture di test",
                "test automatici",
                "modalità demo esplicita",
                "Dati sintetici; non disponibili nella pipeline reale",
            )
        )
    return catalog
