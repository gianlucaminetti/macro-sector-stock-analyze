from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from app.etf_scouting.config import Gate1Config
from app.etf_scouting.models import AuditRecord, ETFMarketSeries, ETFMetadata, Gate1Status

_LEVERAGED_RE = re.compile(
    r"\b(?:2x|3x|4x|5x|levdax|leveraged|daily\s*\(?\s*[23]x\s*\)?|ultra\s+pro)\b",
    re.IGNORECASE,
)
_INVERSE_RE = re.compile(
    r"\b(?:shortdax|short\s+euro\s+stoxx|short\s+stoxx|short\s+s&p|short\s+nasdaq|short\s+msci|inverse|double\s+short|-\s*[123]x)\b"
    r"|\bshort\b(?!\s*(?:duration|maturity|term|dated|bond|treasury|gov|govt|corp|credit|high\s+yield|ig|hy|euro|usd|gbp|rate|dated))",
    re.IGNORECASE,
)
_OPTION_INCOME_RE = re.compile(
    r"\b(?:equity\s+premium\s+income|covered\s+call|option\s+income|buywrite|high\s+income\s+active)\b",
    re.IGNORECASE,
)
_SECTOR_THEMATIC_RE = re.compile(
    r"\b(?:semiconduc\w*|information\s+tech\w*|inf\.?\s*tech|technology|tech\w*\s+sector|artificial\s+intelligence|\bai\b|big\s+data|robotics|automation|cyber\w*|blockchain|crypto|cloud\s+comput\w*|gaming|esports|clean\s+energy|renewable|solar|hydrogen|uranium|lithium|battery|defence|defense|aerospace|biotech\w*|pharma\w*|health\s*care|financials?\b|banks?\b|insurance|energy\b|oil\s*&?\s*gas|utilities|industrials|materials|consumer\s+(?:staples|discretionary)|communication\s+services|telecom\w*|real\s+estate|property|reit\b|infrastructure|listed\s+private\s+equity|gold\s+miners|silver\s+miners|luxury|metaverse|space\b|water\b|timber\b|agribusiness|fintech|electric\s+vehicl\w*|future\s+mobility|digital\s+sec\w*)\b",
    re.IGNORECASE,
)
_LOW_VOL_RE = re.compile(r"\b(?:min(?:imum)?\s*vol(?:atility)?|low\s*vol(?:atility)?)\b", re.IGNORECASE)
_SINGLE_COUNTRY_RE = re.compile(
    r"\b(?:dax\b|mdax\b|sdax\b|tecdax\b|cac\s*40|ibex\s*35|ftse\s*mib|aex\b|smi\b|ftse\s*100|ftse\s*250|nikkei|topix|hang\s+seng|csi\s*300)\b"
    r"|(?<!ex[- ])(?<!ex\s)\b(?:germany|france|italy|spain|switzerland|united\s+kingdom|japan|china|india|brazil|korea|taiwan|canada|australia|sweden|netherlands|poland|greece|austria|mexico|turkey|saudi|norway|denmark|finland|belgium|portugal|ireland|israel|singapore|hong\s+kong)\b",
    re.IGNORECASE,
)
_GOV_BOND_RE = re.compile(
    r"\b(?:gov(?:t|ernment)?|sovereign|treasury|treasuries|bund|btp|oat\b|gilt|govies|t-bill|tbill|tips\b|inflation[- ]linked\s+gov|euro\s+gov|us\s+treasury|state\s+bond)\b",
    re.IGNORECASE,
)
_NON_WL_BOND_RE = re.compile(
    r"\b(?:corp(?:orate)?|high\s+yield|\bhy\b|credit|emerg(?:ing)?|\bem\b|fallen\s+angels|convertible|at1\b|coco\b|subordinated|covered\s+bond|mbs\b|abs\b)\b",
    re.IGNORECASE,
)
_AGG_BOND_RE = re.compile(r"\b(?:aggregate|\bagg\b|global\s+bond|euro\s+bond\s+all)\b", re.IGNORECASE)
_ESTR_MM_RE = re.compile(r"\b(?:estr|€str|overnight|euribor|money\s+market|cash\s+swap)\b", re.IGNORECASE)


def detect_leveraged_inverse(etf: ETFMetadata) -> tuple[bool, bool]:
    """Rileva ETF a leva (2x/3x) o inversi/short da flag anagrafici o nome ufficiale."""
    is_lev = bool(etf.is_leveraged or _LEVERAGED_RE.search(etf.name))
    is_inv = bool(etf.is_inverse)
    if not is_inv and etf.asset_class not in {"bond", "money_market"}:
        is_inv = bool(_INVERSE_RE.search(etf.name))
    elif not is_inv and re.search(r"\b(?:inverse|short\s+bund|short\s+btp|short\s+treasury|-\s*[123]x)\b", etf.name, re.I):
        is_inv = True
    return is_lev, is_inv


def classify_exposure_tier(etf: ETFMetadata) -> str:
    """Classifica il ruolo dell'ETF per distinguere Core diversificati da settoriali/tematici/obbligazionari."""
    if etf.exposure_tier:
        return etf.exposure_tier
    ac = (etf.asset_class or "equity").casefold()
    if ac == "bond":
        if _GOV_BOND_RE.search(etf.name) and not _NON_WL_BOND_RE.search(etf.name):
            return "bond_gov"
        return "bond_corp"
    if ac == "money_market":
        return "money_market"
    if ac == "commodity":
        return "commodity"
    if ac != "equity":
        return "other"

    strat = (etf.strategy or "broad_market").casefold()
    if strat == "dividend":
        return "dividend_quality"
    if strat == "low_volatility" or _LOW_VOL_RE.search(etf.name):
        return "low_vol"
    if etf.sector_weights and max(etf.sector_weights.values(), default=0.0) >= 0.50:
        return "sector_thematic"
    if _SECTOR_THEMATIC_RE.search(etf.name):
        return "sector_thematic"
    if _SINGLE_COUNTRY_RE.search(etf.name):
        return "single_country"
    return "core_broad"


def estimate_white_list_pct(etf: ETFMetadata) -> tuple[float, str]:
    """Stima la quota di titoli di Stato White List (tassati al 12,5% in Italia anziché 26%)."""
    if etf.white_list_pct is not None:
        val = max(0.0, min(100.0, float(etf.white_list_pct)))
        return val, "Quota White List dichiarata in anagrafica"
    ac = (etf.asset_class or "equity").casefold()
    if ac == "bond":
        if _GOV_BOND_RE.search(etf.name) and not _NON_WL_BOND_RE.search(etf.name) and not _AGG_BOND_RE.search(etf.name):
            return 100.0, "Stima 100% White List (obbligazionario governativo): verificare scheda fiscale emittente"
        if _AGG_BOND_RE.search(etf.name) and not _NON_WL_BOND_RE.search(etf.name):
            return 50.0, "Stima 50% White List (obbligazionario aggregato misto): verificare quota effettiva"
        return 0.0, "Obbligazionario corporate / high yield / emergenti: aliquota ordinaria 26%"
    if ac == "money_market":
        if _GOV_BOND_RE.search(etf.name) and not _NON_WL_BOND_RE.search(etf.name):
            return 100.0, "Stima 100% White List (monetario governativo): verificare scheda fiscale emittente"
        if _ESTR_MM_RE.search(etf.name) and not _NON_WL_BOND_RE.search(etf.name):
            return 95.0, "Stima 95% White List (monetario €STR/Overnight): verificare paniere collaterale"
        return 0.0, "Monetario non classificabile come governativo: aliquota prudenziale 26%"
    return 0.0, "Strumento non obbligazionario governativo: aliquota ordinaria 26%"


def effective_italian_tax_rate(
    etf: ETFMetadata,
    *,
    standard_rate: float = 0.26,
    white_list_rate: float = 0.125,
) -> float:
    wl_pct, _ = estimate_white_list_pct(etf)
    wl_frac = wl_pct / 100.0
    return wl_frac * white_list_rate + (1.0 - wl_frac) * standard_rate


@dataclass
class Gate1Evaluation:
    isin: str
    status: Gate1Status
    eligible: bool
    insufficient_history: bool
    hard_fail_reasons: list[str] = field(default_factory=list)
    preference_flags: list[str] = field(default_factory=list)
    review_reasons: list[str] = field(default_factory=list)
    history_years: float = 0.0
    domicile_preferred: bool = False
    replication_preferred: bool = False
    audit: list[AuditRecord] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "isin": self.isin,
            "status": self.status,
            "status_label": (
                "Idoneo"
                if self.status == "eligible"
                else "Storia insufficiente"
                if self.status == "insufficient_history"
                else "Da verificare" if self.status == "needs_review" else "Escluso Gate 1"
            ),
            "eligible": self.eligible,
            "insufficient_history": self.insufficient_history,
            "hard_fail_reasons": self.hard_fail_reasons,
            "preference_flags": self.preference_flags,
            "review_reasons": self.review_reasons,
            "history_years": round(self.history_years, 2),
            "domicile_preferred": self.domicile_preferred,
            "replication_preferred": self.replication_preferred,
            "audit": [a.to_dict() for a in self.audit],
        }


def _history_years(etf: ETFMetadata, series: ETFMarketSeries | None, as_of: date | None) -> tuple[float, str]:
    if series and len(series.points) >= 2:
        return series.history_years, f"Serie storica ({series.start_date} -> {series.end_date})"
    if etf.inception_date:
        try:
            inc = date.fromisoformat(etf.inception_date)
            ref = as_of or date.today()
            yrs = max(0.0, (ref - inc).days / 365.25)
            return yrs, f"Data lancio anagrafica ({etf.inception_date} -> {ref.isoformat()})"
        except ValueError:
            pass
    return 0.0, "Storia non determinabile"


def metadata_available_as_of(etf: ETFMetadata, as_of: date) -> bool:
    try:
        return bool(etf.as_of and date.fromisoformat(etf.as_of) <= as_of)
    except ValueError:
        return False


def evaluate_gate1(
    etf: ETFMetadata,
    series: ETFMarketSeries | None,
    config: Gate1Config,
    *,
    as_of: date | None = None,
    prefilter: bool = False,
    is_deferred: bool = False,
) -> Gate1Evaluation:
    hard_fails: list[str] = []
    pref_flags: list[str] = []
    audit: list[AuditRecord] = []
    review: list[str] = []
    reference_date = as_of or date.today()
    if (as_of or etf.as_of) and not metadata_available_as_of(etf, reference_date):
        return Gate1Evaluation(
            isin=etf.isin,
            status="needs_review",
            eligible=False,
            insufficient_history=False,
            review_reasons=["Anagrafica datata indisponibile alla data di analisi"],
            audit=[AuditRecord("metadata_as_of", etf.as_of, etf.source, etf.as_of, confidence="mancante")],
        )
    verified = etf.issuer_verified or (as_of is None and etf.profile_verified)
    if not verified:
        review.append("Anagrafica da verificare sui documenti dell’emittente")

    def classification_conflict(reason: str) -> None:
        if verified or prefilter:
            hard_fails.append(reason)
        else:
            review.append(f"Classificazione indicativa da verificare: {reason}")

    # 0. Esclusione strumenti a leva / inversi / option income / attivi
    is_lev, is_inv = detect_leveraged_inverse(etf)
    if config.exclude_leveraged_and_inverse and (is_lev or is_inv):
        kind = "a leva" if is_lev else "short/inverso"
        hard_fails.append(f"Strumento {kind} escluso per investimento di medio-lungo termine")
    audit.append(
        AuditRecord(
            "complex_structure",
            "leveraged" if is_lev else ("inverse" if is_inv else "standard"),
            etf.source,
            etf.as_of,
            confidence=etf.confidence,
        )
    )

    is_option_income = (etf.strategy or "").casefold() == "option_income" or bool(_OPTION_INCOME_RE.search(etf.name))
    if config.exclude_option_income and is_option_income:
        hard_fails.append("Strategia con premi da opzioni (covered call / option income) esclusa")

    if not config.allow_active_etfs and (etf.replication or "").casefold() == "active":
        hard_fails.append("ETF a gestione attiva escluso dalla configurazione")

    # 1. Asset class ("all"/"any" = tutte le asset class)
    if config.asset_class and config.asset_class.casefold() not in {"any", "all", "*"}:
        if etf.asset_class.casefold() != config.asset_class.casefold():
            classification_conflict(f"Asset class '{etf.asset_class}' != '{config.asset_class}'")
    audit.append(AuditRecord("asset_class", etf.asset_class, etf.source, etf.as_of, confidence=etf.confidence))

    # 2. Strategia (es. dividend)
    if config.strategy and config.strategy.casefold() not in {"any", "all", "*"}:
        if etf.strategy.casefold() != config.strategy.casefold():
            classification_conflict(f"Strategia '{etf.strategy}' != '{config.strategy}'")
    audit.append(AuditRecord("strategy", etf.strategy, etf.source, etf.as_of, confidence=etf.confidence))

    # 2b. Ruolo / Exposure Tier (es. core_broad, core_and_dividend, dividend_quality, low_vol, sector_thematic)
    tier = classify_exposure_tier(etf)
    if config.exposure_tier and config.exposure_tier.casefold() not in {"any", "all", "*"}:
        req_tier = config.exposure_tier.casefold()
        if req_tier == "core_and_dividend":
            allowed_tiers = {"core_broad", "dividend_quality", "low_vol", "bond_gov", "bond_corp", "money_market"}
            if tier not in allowed_tiers:
                classification_conflict(f"Ruolo '{tier}' fuori da 'core_and_dividend'")
        elif tier.casefold() != req_tier:
            classification_conflict(f"Ruolo '{tier}' != '{config.exposure_tier}'")
    audit.append(AuditRecord("exposure_tier", tier, etf.source, etf.as_of, confidence=etf.confidence))

    wl_pct, wl_note = estimate_white_list_pct(etf)
    audit.append(
        AuditRecord(
            "white_list_pct",
            round(wl_pct, 1),
            etf.source,
            etf.as_of,
            confidence="alta" if etf.white_list_pct is not None else "media",
            note=wl_note,
        )
    )

    # 3. Area geografica (non vincolante su monetario/commodity o se areas contiene any/all)
    allowed_areas = {a.casefold() for a in config.areas}
    non_geo_asset = etf.asset_class.casefold() in {"money_market", "commodity"}
    if allowed_areas and not (allowed_areas & {"any", "all", "*"}) and not non_geo_asset:
        if etf.area.casefold() not in allowed_areas:
            classification_conflict(f"Area '{etf.area}' fuori da {config.areas}")
    audit.append(AuditRecord("area", etf.area, etf.source, etf.as_of, confidence=etf.confidence))

    # 4. Copertura valutaria EUR hedged oppure quotazione EUR Eurozona
    if config.require_eur_hedged_for_non_eurozone and not non_geo_asset:
        is_eurozone_eur = etf.area.casefold() in {"europa", "eurozona"} and (
            etf.eurozone_eur
        )
        if not (etf.currency_hedged_eur or is_eurozone_eur):
            classification_conflict(f"Non EUR hedged per area '{etf.area}' (valuta listing: {etf.listing_currency})")
    audit.append(
        AuditRecord(
            "currency_hedge",
            "EUR hedged" if etf.currency_hedged_eur else ("EUR Eurozona" if etf.eurozone_eur else "Non coperto"),
            etf.source,
            etf.as_of,
            currency=etf.listing_currency,
            confidence=etf.confidence,
        )
    )

    # 5. Politica dei proventi (acc / dist / both)
    if etf.income_policy == "unknown":
        review.append("Politica dei proventi sconosciuta")
    elif config.income_policy != "both" and etf.income_policy != config.income_policy:
        hard_fails.append(f"Politica proventi '{etf.income_policy}' != '{config.income_policy}'")
    audit.append(AuditRecord("income_policy", etf.income_policy, etf.source, etf.as_of, confidence=etf.confidence))

    # 6. Domicilio (preferenza o vincolo configurabile; "any" = nessuna preferenza)
    if not config.preferred_domicile or config.preferred_domicile.casefold() in {"any", "all", "*"}:
        domicile_pref = True
    else:
        domicile_pref = etf.domicile.casefold() == config.preferred_domicile.casefold()
        if not domicile_pref:
            if config.domicile_mode == "required":
                classification_conflict(f"Domicilio '{etf.domicile}' != '{config.preferred_domicile}'")
            else:
                pref_flags.append(f"Domicilio non preferito: {etf.domicile} (preferito: {config.preferred_domicile})")
    audit.append(AuditRecord("domicile", etf.domicile, etf.source, etf.as_of, confidence=etf.confidence))

    # 7. Patrimonio minimo (AUM in M€)
    if etf.aum_eur_m is None:
        if config.require_verified_aum_ter:
            hard_fails.append("Patrimonio (AUM) non disponibile dalle fonti configurate")
        else:
            review.append("Patrimonio (AUM) da verificare")
    elif etf.aum_eur_m < config.min_aum_eur_m:
        if etf.aum_scope == "share_class":
            review.append("AUM della classe sotto soglia: patrimonio dell’intero fondo da verificare")
        else:
            hard_fails.append(f"AUM {etf.aum_eur_m:.1f} M€ < soglia {config.min_aum_eur_m:.1f} M€")
    aum_audit = etf.financial_metadata.get("aum_eur_m", {})
    audit.append(
        AuditRecord(
            "aum_eur_m",
            etf.aum_eur_m,
            aum_audit.get("source", etf.source),
            aum_audit.get("as_of", etf.as_of),
            currency="EUR",
            confidence=aum_audit.get("confidence", etf.confidence) if etf.aum_eur_m is not None else "mancante",
            note=aum_audit.get("note"),
        )
    )

    # 8. TER massimo
    if etf.ter_pct is None:
        if config.require_verified_aum_ter:
            hard_fails.append("TER non disponibile dalle fonti configurate")
        else:
            review.append("TER da verificare")
    elif etf.ter_pct > config.max_ter_pct + 1e-9:
        hard_fails.append(f"TER {etf.ter_pct:.2f}% > soglia {config.max_ter_pct:.2f}%")
    ter_audit = etf.financial_metadata.get("ter_pct", {})
    audit.append(
        AuditRecord(
            "ter_pct",
            etf.ter_pct,
            ter_audit.get("source", etf.source),
            ter_audit.get("as_of", etf.as_of),
            confidence=ter_audit.get("confidence", etf.confidence) if etf.ter_pct is not None else "mancante",
            note=ter_audit.get("note"),
        )
    )

    # 9. Replica fisica (preferenza o vincolo configurabile)
    repl_pref = etf.replication.casefold() == config.preferred_replication.casefold()
    if etf.replication == "unknown":
        review.append("Metodo di replica da verificare")
    elif not repl_pref:
        if config.replication_mode == "required":
            hard_fails.append(f"Replica '{etf.replication}' != '{config.preferred_replication}'")
        else:
            pref_flags.append(f"Replica non preferita: {etf.replication} (preferita: {config.preferred_replication})")
    audit.append(AuditRecord("replication", etf.replication, etf.source, etf.as_of, confidence=etf.confidence))

    # 10. Quotazione su Borsa Italiana o Xetra
    allowed_ex = {e.casefold() for e in config.allowed_exchanges}
    etf_ex = {e.casefold() for e in etf.exchanges}
    if allowed_ex and not (allowed_ex & etf_ex):
        hard_fails.append(f"Quotazione {etf.exchanges} non inclusa in {config.allowed_exchanges}")
    audit.append(AuditRecord("exchanges", etf.exchanges, etf.source, etf.as_of, confidence=etf.confidence))

    # 11. Storia minima (es. 5 anni): distingue in attesa, errore fonte e storia realmente insufficiente
    hist_years, hist_note = _history_years(etf, series, as_of)
    deferred_flag = bool(is_deferred or (series and series.source == "in attesa di acquisizione"))
    is_source_error = bool(series and not series.points and series.error and not deferred_flag)
    insufficient_history = (
        not deferred_flag
        and not is_source_error
        and (hist_years < config.min_history_years or not series or len(series.points) < 2)
    )
    if deferred_flag:
        review.append("Prezzi in attesa di acquisizione (lotto rinviato: rieseguire lo scouting)")
    elif is_source_error:
        review.append(f"Acquisizione prezzi in errore: {series.error}")
    if series and series.points:
        if (reference_date - series.points[-1].obs_date).days > 7:
            review.append("Ultima seduta disponibile troppo distante dalla data di analisi")
        if any((b.obs_date - a.obs_date).days > 10 for a, b in zip(series.points, series.points[1:])):
            review.append("Lo storico contiene un’interruzione superiore a 10 giorni")
        if any(
            a.adj_close_eur > 0 and (b.adj_close_eur / a.adj_close_eur > 1.8 or b.adj_close_eur / a.adj_close_eur < 0.55)
            for a, b in zip(series.points, series.points[1:])
        ):
            review.append("Anomalia serie prezzi (salto giornaliero estremo): verificare split o rettifiche")
        if series.has_incomplete_adj_close or any("close grezzo" in w for w in series.warnings):
            review.append("Serie total return non disponibile")
    audit.append(
        AuditRecord(
            "history_years",
            round(hist_years, 2),
            series.source if (series and series.points) else etf.source,
            series.end_date.isoformat() if (series and series.end_date) else etf.as_of,
            confidence=series.confidence if (series and series.points) else "bassa",
            note=hist_note,
        )
    )

    if hard_fails:
        status: Gate1Status = "excluded"
        eligible = False
    elif review:
        status = "needs_review"
        eligible = False
    elif insufficient_history:
        status = "insufficient_history"
        eligible = False
    else:
        status = "eligible"
        eligible = True

    return Gate1Evaluation(
        isin=etf.isin,
        status=status,
        eligible=eligible,
        insufficient_history=insufficient_history,
        hard_fail_reasons=hard_fails,
        preference_flags=pref_flags,
        review_reasons=review,
        history_years=hist_years,
        domicile_preferred=domicile_pref,
        replication_preferred=repl_pref,
        audit=audit,
    )
