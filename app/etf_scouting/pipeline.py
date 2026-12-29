from __future__ import annotations

import hashlib
import json
import re
from dataclasses import replace
from datetime import date
from pathlib import Path
from threading import Lock
from typing import Any
from urllib.parse import quote

from app.config import Settings, get_settings
from app.etf_scouting.basket import build_diversified_basket, effective_ranking_score
from app.etf_scouting.config import (
    DEFAULT_CONFIG_PATH,
    DEFAULT_UNIVERSE_PATH,
    ScoutingConfig,
    build_reproducibility_manifest,
    load_etf_universe,
    load_scouting_config,
)
from app.etf_scouting.data_provider import ETFScoutingDataProvider, slice_series_as_of
from app.etf_scouting.profiles import enrich_profiles
from app.etf_scouting.fund_metadata import enrich_financial_metadata
from app.etf_scouting.gate1 import (
    classify_exposure_tier,
    effective_italian_tax_rate,
    estimate_white_list_pct,
    evaluate_gate1,
    metadata_available_as_of,
)
from app.etf_scouting.gate2 import (
    evaluate_gate2_universe,
    primary_linearity_score,
    resolve_risk_free_rate,
)
from app.etf_scouting.models import ETFMarketSeries, ETFMetadata
from app.etf_scouting.pac import pac_tickers
from app.etf_scouting.tax_italy import simulate_italian_tax
from app.etf_scouting.universe_loader import load_full_ucits_universe

DISCLAIMER_IT = (
    "Output esclusivamente informativo e analitico. Nessun ordine di compravendita viene generato né inviato. "
    "Non costituisce consulenza finanziaria o fiscale personalizzata. I rendimenti passati non sono indicativi "
    "di quelli futuri; i risultati dipendono dal periodo storico scelto, dalla disponibilità dei dati di borsa "
    "(prezzi di chiusura vs NAV ufficiale) e dalle ipotesi fiscali simulate."
)


def _downsample_curve(curve: list[dict[str, Any]], max_points: int = 400) -> list[dict[str, Any]]:
    if len(curve) <= max_points:
        return curve
    step = max(1, len(curve) // max_points)
    sampled = curve[::step]
    if sampled[-1] != curve[-1]:
        sampled.append(curve[-1])
    return sampled


_SECTOR_NAME_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bTECH|\bINF\.?\s*TECH|\bSEMICON|\bCYBER|\bDIGITAL|\bAI\b", re.I), "Tecnologia"),
    (re.compile(r"\bHEALTH|\bPHARMA|\bBIOTECH|\bMEDTECH", re.I), "Salute"),
    (re.compile(r"\bFINAN|\bBANK|\bINSUR", re.I), "Finanziari"),
    (re.compile(r"\bCLEAN\s*EN|\bRENEW|\bSOLAR|\bENERGY\s*TRAN", re.I), "Energia pulita"),
    (re.compile(r"\bENERG|\bOIL\b|\bGAS\b", re.I), "Energia"),
    (re.compile(r"\bUTILIT", re.I), "Utilities"),
    (re.compile(r"\bINDUS|\bAERO|\bDEFEN|\bINFRA", re.I), "Industriali"),
    (re.compile(r"\bREAL\s*EST|\bPROP|\bREIT", re.I), "Immobiliare"),
    (re.compile(r"\bCOMMUN|\bTELECOM|\bMEDIA", re.I), "Comunicazioni"),
    (re.compile(r"\bSTAPLE|\bFOOD\b|\bBEVERAGE", re.I), "Consumi difensivi"),
    (re.compile(r"\bDISCRET|\bLUXURY|\bRETAIL|\bAUTO", re.I), "Consumi ciclici"),
    (re.compile(r"\bMATER|\bMINING|\bGOLD\s*MIN|\bCHEMIC", re.I), "Materiali"),
]


def _derive_sector_label(etf: ETFMetadata) -> str:
    if etf.sector_weights:
        top_sec, top_w = max(etf.sector_weights.items(), key=lambda kv: kv[1])
        if top_w >= 0.50:
            return f"{top_sec} ({top_w * 100:.0f}%)"
        return f"Multisettore ({top_sec} {top_w * 100:.0f}%)"
    if etf.asset_class == "bond":
        return "Obbligazionario"
    if etf.asset_class == "commodity":
        return "Commodity"
    for pat, label in _SECTOR_NAME_PATTERNS:
        if pat.search(etf.name):
            return label
    return "Azionario multisettore"


_IBKR_TO_TRADINGVIEW_EXCHANGE = {
    "IBIS": "XETR",
    "IBIS2": "XETR",
    "XETRA": "XETR",
    "GER": "XETR",
    "FWB": "FWB",
    "BVME": "MIL",
    "BVME.ETF": "MIL",
    "MIL": "MIL",
    "AEB": "EURONEXT",
    "AMS": "EURONEXT",
    "SBF": "EURONEXT",
    "EPA": "EURONEXT",
    "ENEXT.BE": "EURONEXT",
    "LSE": "LSE",
    "LSEETF": "LSE",
    "EBS": "SIX",
    "SWX": "SIX",
    "GETTEX": "GETTEX",
    "TGATE": "TRADEGATE",
}


def _tradingview_link(etf: ETFMetadata, series: ETFMarketSeries | None) -> tuple[str, str]:
    # 1. Se la serie è confermata con osservazioni, usa la sede effettiva della quotazione (Voce 12)
    if series and series.points and series.ticker_used:
        raw_t = series.ticker_used.strip().upper()
        if raw_t.endswith(".DE"):
            tv_sym = f"XETR:{raw_t[:-3]}"
            return f"https://it.tradingview.com/chart/?symbol={quote(tv_sym)}", tv_sym
        if raw_t.endswith(".MI"):
            tv_sym = f"MIL:{raw_t[:-3]}"
            return f"https://it.tradingview.com/chart/?symbol={quote(tv_sym)}", tv_sym
        if raw_t.endswith(".AS") or raw_t.endswith(".PA"):
            tv_sym = f"EURONEXT:{raw_t[:-3]}"
            return f"https://it.tradingview.com/chart/?symbol={quote(tv_sym)}", tv_sym
        ex = (series.exchange_used or "").strip().upper()
        if ex in _IBKR_TO_TRADINGVIEW_EXCHANGE:
            tv_sym = f"{_IBKR_TO_TRADINGVIEW_EXCHANGE[ex]}:{raw_t.split('.')[0]}"
            return f"https://it.tradingview.com/chart/?symbol={quote(tv_sym)}", tv_sym

    # 2. Altrimenti usa eventuale ticker Yahoo con suffisso esplicito
    for sym in etf.yahoo_tickers:
        s = sym.strip().upper()
        if s.endswith(".DE"):
            tv_sym = f"XETR:{s[:-3]}"
            return f"https://it.tradingview.com/chart/?symbol={quote(tv_sym)}", tv_sym
        if s.endswith(".MI"):
            tv_sym = f"MIL:{s[:-3]}"
            return f"https://it.tradingview.com/chart/?symbol={quote(tv_sym)}", tv_sym
        if s.endswith(".AS") or s.endswith(".PA"):
            tv_sym = f"EURONEXT:{s[:-3]}"
            return f"https://it.tradingview.com/chart/?symbol={quote(tv_sym)}", tv_sym

    # 3. Fallback: ricerca TradingView per ISIN (TradingView /chart non accetta ISIN grezzi)
    return f"https://it.tradingview.com/search/?query={quote(etf.isin)}", etf.isin


def _derive_ticker(etf: ETFMetadata, series: ETFMarketSeries | None) -> str:
    if series and series.ticker_used:
        raw = series.ticker_used.strip().upper()
        return raw.split(".")[0] if "." in raw else raw
    for sym in etf.yahoo_tickers:
        s = sym.strip().upper()
        if s:
            return s.split(".")[0] if "." in s else s
    return "n.d."


def _classify_tax_efficiency(etf: ETFMetadata) -> dict[str, str]:
    """Classifica la convenienza fiscale strutturale per un investitore italiano:
    - high (verde): accumulazione + struttura/domicilio efficiente per l'area
    - medium (giallo): accumulazione con domicilio sub-ottimale su USA/Mondo, oppure distribuzione con domicilio efficiente
    - low (rosso): distribuzione + domicilio sub-ottimale su USA/Mondo
    - unknown: politica proventi non verificata
    """
    policy = (etf.income_policy or "unknown").casefold()
    if policy == "unknown":
        return {
            "tier": "unknown",
            "label": "n.d.",
            "reason": "Politica proventi non verificata: efficienza fiscale non classificabile.",
        }

    us_exposure = (etf.area or "").casefold() in {"usa", "mondo"}
    is_ireland = (etf.domicile or "").casefold() == "ireland"
    is_synthetic = (etf.replication or "").casefold() == "synthetic"
    wht_efficient = (not us_exposure) or is_ireland or is_synthetic
    wl_pct, _ = estimate_white_list_pct(etf)
    wl_note = f" + quota White List {wl_pct:.0f}% (aliquota ~{effective_italian_tax_rate(etf) * 100:.1f}%)" if wl_pct > 0 else ""

    if policy == "acc" and wht_efficient:
        dom_note = (
            "replica sintetica"
            if (us_exposure and is_synthetic)
            else "domicilio Irlanda"
            if us_exposure
            else f"area {etf.area}"
        )
        return {
            "tier": "high",
            "label": "Alta (White List)" if wl_pct >= 80 else "Alta",
            "reason": f"Indicatore basato su accumulazione e {dom_note}{wl_note}.",
        }

    if policy == "acc" and not wht_efficient:
        return {
            "tier": "medium",
            "label": "Media",
            "reason": (
                f"Indicatore basato su accumulazione, domicilio {etf.domicile} "
                f"e replica dichiarata per l’area {etf.area}."
            ),
        }

    if policy == "dist" and wht_efficient:
        dom_note = (
            "struttura/domicilio efficiente sui dividendi interni"
            if us_exposure
            else f"area {etf.area}"
        )
        return {
            "tier": "medium",
            "label": "Media",
            "reason": f"Indicatore basato su distribuzione e {dom_note}.",
        }

    return {
        "tier": "low",
        "label": "Bassa",
        "reason": (
            f"Indicatore basato su distribuzione, domicilio {etf.domicile} "
            f"e replica dichiarata per l’area {etf.area}."
        ),
    }


_SERIES_DIGEST_LOCK = Lock()
_SERIES_DIGEST_CACHE: dict[tuple[Any, ...], bytes] = {}
_SINGLE_TAX_LOCK = Lock()
_SINGLE_TAX_CACHE: dict[tuple[Any, ...], float | None] = {}


def _series_hash_digest(s: ETFMarketSeries) -> bytes:
    pts = s.points
    divs = s.dividends
    key = (
        s.isin,
        s.source,
        s.ticker_used,
        s.exchange_used,
        s.original_currency,
        s.converted_to_eur,
        s.fx_source,
        s.fetched_at,
        s.confidence,
        s.error,
        s.has_incomplete_adj_close,
        s.avg_daily_turnover_eur,
        tuple(s.warnings),
        tuple(s.split_dates),
        len(pts),
        pts[0].obs_date if pts else None,
        pts[-1].obs_date if pts else None,
        pts[0].adj_close_eur if pts else None,
        pts[-1].adj_close_eur if pts else None,
        pts[-1].raw_close_eur if pts else None,
        len(divs),
        divs[-1].ex_date if divs else None,
        divs[-1].amount_eur if divs else None,
    )
    with _SERIES_DIGEST_LOCK:
        cached = _SERIES_DIGEST_CACHE.get(key)
    if cached is not None:
        return cached

    h = hashlib.sha256()
    meta_part = {
        "isin": s.isin,
        "source": s.source,
        "ticker_used": s.ticker_used,
        "exchange_used": s.exchange_used,
        "original_currency": s.original_currency,
        "converted_to_eur": s.converted_to_eur,
        "fx_source": s.fx_source,
        "confidence": s.confidence,
        "warnings": s.warnings,
        "error": s.error,
        "split_dates": [d.isoformat() for d in s.split_dates],
        "has_incomplete_adj_close": s.has_incomplete_adj_close,
        "avg_daily_turnover_eur": s.avg_daily_turnover_eur,
    }
    h.update(json.dumps(meta_part, sort_keys=True, separators=(",", ":")).encode())
    for idx_p in range(0, len(pts), 500):
        chunk = "|".join(
            f"{p.obs_date.toordinal()},{p.adj_close_eur},{p.raw_close_eur},{p.original_currency},{p.fx_rate_to_eur}"
            for p in pts[idx_p : idx_p + 500]
        )
        h.update(chunk.encode())
    if divs:
        dchunk = "|D:".join(
            f"{dv.ex_date.toordinal()},{dv.amount_eur},{dv.original_currency},{dv.fx_rate_to_eur}"
            for dv in divs
        )
        h.update(b"|D:")
        h.update(dchunk.encode())
    digest = h.hexdigest().encode()
    with _SERIES_DIGEST_LOCK:
        if len(_SERIES_DIGEST_CACHE) > 4000:
            _SERIES_DIGEST_CACHE.clear()
        _SERIES_DIGEST_CACHE[key] = digest
    return digest


def _cached_single_etf_net_cagr(
    etf: ETFMetadata,
    sliced_s: ETFMarketSeries,
    tax_cfg: Any,
    etf_by_isin: dict[str, ETFMetadata],
) -> float | None:
    pts = sliced_s.points
    divs = sliced_s.dividends
    key = (
        etf.isin,
        etf.income_policy,
        etf.white_list_pct,
        etf.asset_class,
        etf.name,
        sliced_s.fetched_at,
        len(pts),
        pts[0].obs_date,
        pts[-1].obs_date,
        pts[0].adj_close_eur,
        pts[-1].adj_close_eur,
        len(divs),
        divs[-1].ex_date if divs else None,
        divs[-1].amount_eur if divs else None,
        tuple(sorted(tax_cfg.model_dump().items())),
    )
    with _SINGLE_TAX_LOCK:
        if key in _SINGLE_TAX_CACHE:
            return _SINGLE_TAX_CACHE[key]
    sim = simulate_italian_tax(
        [etf.isin],
        etf_by_isin,
        {etf.isin: sliced_s},
        10000.0,
        tax_cfg,
        rebalance_annual=False,
        build_curve=False,
    )
    with _SINGLE_TAX_LOCK:
        if len(_SINGLE_TAX_CACHE) > 8000:
            _SINGLE_TAX_CACHE.clear()
        _SINGLE_TAX_CACHE[key] = sim.net_cagr
    return sim.net_cagr


def _quality_flags(etf: ETFMetadata, series: ETFMarketSeries | None) -> list[str]:
    flags: list[str] = []
    if not series or not series.points:
        flags.append("prezzi_mancanti")
    else:
        if series.converted_to_eur:
            flags.append(f"fx_convertito_{series.original_currency}_EUR")
        if etf.income_policy == "dist" and not series.dividends:
            flags.append("dividendi_non_separati")
        if any(point.raw_close_eur <= 0 for point in series.points):
            flags.append("prezzi_negoziazione_non_disponibili")
        if series.avg_daily_turnover_eur is not None and series.avg_daily_turnover_eur < 50_000.0:
            flags.append("liquidita_scambi_bassa")
        if series.warnings:
            flags.append("avvisi_serie")
    if not etf.top_holdings:
        flags.append("holdings_non_disponibili")
    if not etf.sector_weights:
        flags.append("settori_non_disponibili")
    if etf.tracking_difference_pct is None:
        flags.append("td_non_disponibile")
    if etf.confidence != "alta":
        flags.append(f"confidenza_anagrafica_{etf.confidence}")
    return flags


def run_etf_scouting(
    *,
    config: ScoutingConfig | None = None,
    config_path: Path | None = None,
    universe_path: Path | None = None,
    settings: Settings | None = None,
    force_refresh: bool = False,
    provider: ETFScoutingDataProvider | None = None,
    universe_override: list[ETFMetadata] | None = None,
    series_override: dict[str, ETFMarketSeries] | None = None,
    previous_basket: dict[str, Any] | None = None,
    current_macro_regime: str | None = None,
) -> dict[str, Any]:
    loaded_cfg, cfg_sha = load_scouting_config(config_path or DEFAULT_CONFIG_PATH)
    cfg = config or loaded_cfg
    as_of = date.fromisoformat(cfg.reproducibility.as_of_date) if cfg.reproducibility.as_of_date else None
    universe_notes: list[str] = []
    if universe_override is not None:
        universe = universe_override
        _, uni_sha = load_etf_universe(universe_path or DEFAULT_UNIVERSE_PATH)
    else:
        universe, uni_sha, universe_notes = load_full_ucits_universe(
            universe_path=universe_path or DEFAULT_UNIVERSE_PATH,
            include_xetra_catalog=cfg.data.include_xetra_catalog,
            force_refresh=force_refresh,
            cache_ttl_seconds=cfg.data.cache_ttl_seconds,
            as_of=as_of,
        )
        if cfg.data.enrich_fund_metadata:
            universe, financial_notes = enrich_financial_metadata(universe, as_of=as_of, refresh=force_refresh)
            universe_notes.extend(financial_notes)
        if cfg.data.include_xetra_catalog:
            universe, profile_notes = enrich_profiles(universe, as_of=as_of)
            universe_notes.extend(profile_notes)

    deferred_isins: set[str] = set()
    if series_override is not None:
        series_map = {isin: slice_series_as_of(series, as_of) for isin, series in series_override.items()}
        provider_notes = universe_notes + ["Serie di mercato fornite direttamente in input (override/test)."]
    else:
        # Pre-filtro statico istantaneo sull'intero universo (es. ~3.175 ETF Xetra)
        # per scaricare i prezzi storici solo per i candidati non esclusi da Gate 1
        # (più i fondi già presenti in cache o con anagrafica completa).
        dp = provider or ETFScoutingDataProvider(cfg.data, settings=settings or get_settings())
        pre_g1 = {etf.isin: evaluate_gate1(etf, None, cfg.gate1, as_of=as_of, prefilter=True) for etf in universe}
        passing_static = [
            etf for etf in universe
            if (as_of is None or metadata_available_as_of(etf, as_of))
            and not pre_g1[etf.isin].hard_fail_reasons
            and (not cfg.gate1.require_verified_aum_ter or not pre_g1[etf.isin].review_reasons)
        ]
        # Ordina mettendo prima i fondi con anagrafica verificata (emittente + TER/AUM noti)
        passing_static.sort(key=lambda e: (not e.issuer_verified, e.ter_pct is None, e.aum_eur_m is None, e.isin))
        target_isins = {e.isin for e in passing_static}
        # Includi anche gli ETF già in cache locale (costo zero) per mostrare le metriche in tabella
        series_map, fetch_notes = dp.fetch_universe_series(
            passing_static, as_of=as_of, force_refresh=force_refresh,
            max_live_fetches=cfg.data.max_price_fetches_per_run,
        )
        deferred_isins = set(getattr(dp, "last_deferred_isins", set()))
        for etf in universe:
            if etf.isin not in target_isins:
                cached = dp.read_cached_series(etf.isin, as_of=as_of)
                if cached and cached.points:
                    series_map[etf.isin] = cached
        provider_notes = universe_notes + fetch_notes

    if as_of:
        temporal_gaps = sum(not metadata_available_as_of(etf, as_of) for etf in universe)
        if temporal_gaps:
            provider_notes.append(
                f"Anagrafica datata indisponibile al {as_of.isoformat()} per {temporal_gaps} ETF. "
                "I dati correnti di questi ETF sono solo informativi."
            )

    # Gate 1
    gate1_map = {
        etf.isin: evaluate_gate1(
            etf,
            series_map.get(etf.isin),
            cfg.gate1,
            as_of=as_of,
            is_deferred=(etf.isin in deferred_isins),
        )
        for etf in universe
    }

    # Gate 2 (con tasso risk-free BCE via FMH se abilitato e finestra comune)
    rf_rate, rf_source = resolve_risk_free_rate(cfg.gate2, as_of=as_of)
    provider_notes.append(f"Tasso risk-free Gate 2: {rf_rate * 100:.2f}% ({rf_source}).")
    gate2_map = evaluate_gate2_universe(universe, series_map, gate1_map, cfg.gate2, effective_risk_free_rate=rf_rate)

    # Fiscalità italiana individuale sui candidati non esclusi (per ranking netto fiscale IT)
    etf_by_isin = {e.isin: e for e in universe}
    if cfg.tax_italy.enabled:
        for etf in universe:
            g1 = gate1_map[etf.isin]
            m = gate2_map[etf.isin]
            s = series_map.get(etf.isin)
            if g1.status not in {"eligible", "insufficient_history"} or not s or len(s.points) < 20:
                continue
            eff_tax = effective_italian_tax_rate(
                etf,
                standard_rate=cfg.tax_italy.capital_gains_tax_rate,
                white_list_rate=cfg.tax_italy.white_list_tax_rate,
            )
            m.effective_tax_rate_it = eff_tax
            # Per ETF dist senza eventi dividendo separati, la simulazione netta non è verificabile
            if etf.income_policy == "dist" and (not s.dividends or any(p.raw_close_eur <= 0 for p in s.points)):
                continue
            # Allinea la serie alla stessa finestra di valutazione di Gate 2
            eval_start = date.fromisoformat(m.start_date) if m.start_date else s.points[0].obs_date
            eval_end = date.fromisoformat(m.end_date) if m.end_date else s.points[-1].obs_date
            sliced_s = replace(
                s,
                points=[p for p in s.points if eval_start <= p.obs_date <= eval_end],
                dividends=[dv for dv in s.dividends if eval_start < dv.ex_date <= eval_end],
            )
            if len(sliced_s.points) < 20:
                continue
            net_cagr = _cached_single_etf_net_cagr(etf, sliced_s, cfg.tax_italy, etf_by_isin)
            m.net_cagr_it = net_cagr
            elapsed = (sliced_s.points[-1].obs_date - sliced_s.points[0].obs_date).days / 365.25
            if net_cagr is not None and elapsed > 0 and sliced_s.points[0].adj_close_eur > 0:
                gross_cagr = (sliced_s.points[-1].adj_close_eur / sliced_s.points[0].adj_close_eur) ** (1.0 / elapsed) - 1.0
                m.tax_drag_annual_bps = max(0.0, (gross_cagr - net_cagr) * 10000.0)
            if net_cagr is not None and m.r_squared is not None:
                net_prim = primary_linearity_score(net_cagr, m.r_squared)
                if net_prim is not None:
                    tot_pen = min(0.85, m.stability_penalty + m.drawdown_penalty)
                    net_adj = net_prim * max(0.0, 1.0 - tot_pen) if net_prim >= 0 else net_prim * (1.0 + tot_pen)
                    if g1.domicile_preferred:
                        net_adj += cfg.gate2.domicile_preference_tiebreak
                    m.net_final_score = net_adj

    # Costruzione paniere + backtest lordo (con stesso tasso risk-free effettivo)
    basket = build_diversified_basket(
        universe,
        series_map,
        gate1_map,
        gate2_map,
        cfg.basket,
        cfg.gate2,
        effective_risk_free_rate=rf_rate,
        previous_basket=previous_basket,
        current_macro_regime=current_macro_regime,
        as_of_date_str=as_of.isoformat() if as_of else date.today().isoformat(),
    )

    # Fiscalità italiana (modulo separato) su paniere e su ciascun ETF selezionato
    tax_unavailable = [
        isin for isin in basket.selected_isins
        if etf_by_isin[isin].income_policy == "dist"
        and (not series_map[isin].dividends or any(p.raw_close_eur <= 0 for p in series_map[isin].points))
    ]
    basket_tax = (
        simulate_italian_tax(
            basket.selected_isins,
            etf_by_isin,
            series_map,
            cfg.basket.initial_capital_eur,
            cfg.tax_italy,
            rebalance_annual=True,
        )
        if cfg.tax_italy.enabled and basket.selected_isins and not tax_unavailable
        else None
    )

    individual_curves: dict[str, dict[str, Any]] = {}
    for isin in basket.selected_isins:
        s = series_map.get(isin)
        if not cfg.tax_italy.enabled or isin in tax_unavailable or not s or len(s.points) < 2:
            continue
        etf_tax = simulate_italian_tax(
            [isin],
            etf_by_isin,
            series_map,
            cfg.basket.initial_capital_eur,
            cfg.tax_italy,
            rebalance_annual=False,
        )
        individual_curves[isin] = {
            "name": etf_by_isin[isin].name,
            "income_policy": etf_by_isin[isin].income_policy,
            "final_gross_eur": float(etf_tax.final_gross_eur),
            "final_net_liquidable_eur": float(etf_tax.final_net_liquidable_eur),
            "net_cagr": etf_tax.net_cagr,
            "curve": _downsample_curve(etf_tax.equity_curve_net, max_points=300),
        }

    # Classifica completa (tutti gli ETF, ordinabili lato UI/CLI, default: idonei prima per final_score desc)
    status_order = {"eligible": 0, "insufficient_history": 1, "needs_review": 2, "excluded": 3}
    rows: list[dict[str, Any]] = []
    for etf in universe:
        g1 = gate1_map[etf.isin]
        g2 = gate2_map[etf.isin]
        s = series_map.get(etf.isin)
        tv_url, tv_sym = _tradingview_link(etf, s)
        eff_score, score_src = effective_ranking_score(g2, cfg.gate2)
        rows.append(
            {
                "isin": etf.isin,
                "ticker": _derive_ticker(etf, s),
                "name": etf.name,
                "issuer": etf.issuer,
                "asset_class": etf.asset_class,
                "exposure_tier": classify_exposure_tier(etf),
                "white_list_pct": round(estimate_white_list_pct(etf)[0], 1),
                "area": etf.area,
                "sector_label": _derive_sector_label(etf),
                "tradingview_url": tv_url,
                "tradingview_symbol": tv_sym,
                "strategy": etf.strategy,
                "income_policy": etf.income_policy,
                "benchmark_name": etf.benchmark_name,
                "pac_group": etf.pac_group,
                "pac_available": (etf.issuer_verified or as_of is None) and bool(pac_tickers(etf)) and (
                    not (as_of or etf.as_of) or metadata_available_as_of(etf, as_of or date.today())
                ),
                "pac_tickers": pac_tickers(etf),
                "currency_hedged_eur": etf.currency_hedged_eur,
                "eurozone_eur": etf.eurozone_eur,
                "listing_currency": etf.listing_currency,
                "domicile": etf.domicile,
                "replication": etf.replication,
                "aum_eur_m": etf.aum_eur_m,
                "aum_scope": etf.aum_scope,
                "ter_pct": etf.ter_pct,
                "exchanges": etf.exchanges,
                "in_basket": etf.isin in basket.selected_isins,
                "effective_score": round(eff_score, 6) if eff_score is not None else None,
                "score_source": score_src,
                "tax_efficiency": _classify_tax_efficiency(etf),
                "gate1": g1.to_dict(),
                "gate2": g2.to_dict(),
                "market_data": {
                    "source": s.source if s else ("in attesa di acquisizione" if etf.isin in deferred_isins else "nessuna fonte"),
                    "ticker_used": s.ticker_used if s else None,
                    "exchange_used": s.exchange_used if s else None,
                    "original_currency": s.original_currency if s else etf.listing_currency,
                    "converted_to_eur": s.converted_to_eur if s else False,
                    "fx_source": s.fx_source if s else None,
                    "fetched_at": s.fetched_at if s else None,
                    "observations": len(s.points) if s else 0,
                    "dividends_count": len(s.dividends) if s else 0,
                    "avg_daily_turnover_eur": s.avg_daily_turnover_eur if s else None,
                    "confidence": s.confidence if s else "mancante",
                    "warnings": s.warnings if s else [],
                    "error": s.error if s else None,
                },
                "quality_flags": _quality_flags(etf, s),
                "metadata_audit": {
                    "source": etf.source,
                    "source_url": etf.source_url,
                    "as_of": etf.as_of,
                    "confidence": etf.confidence,
                    "issuer_verified": etf.issuer_verified,
                    "profile_verified": etf.profile_verified,
                    "financial_fields": etf.financial_metadata,
                    "holdings_coverage_pct": round(sum(etf.top_holdings.values()) * 100, 1) if etf.top_holdings else 0.0,
                    "sector_coverage_pct": round(sum(etf.sector_weights.values()) * 100, 1) if etf.sector_weights else 0.0,
                },
            }
        )

    rows.sort(
        key=lambda r: (
            status_order.get(r["gate1"]["status"], 9),
            0 if r["gate2"].get("window_comparable", True) else 1,
            0 if r["effective_score"] is not None else 1,
            -(float(r["effective_score"]) if r["effective_score"] is not None else -999.0),
            -(float(r["gate2"]["final_score"]) if r["gate2"].get("final_score") is not None else -999.0),
            r["isin"],
        )
    )
    for rank_idx, r in enumerate(rows, start=1):
        r["rank"] = rank_idx

    basket_dict = basket.to_dict()
    basket_dict["equity_curve_gross"] = _downsample_curve(basket_dict["equity_curve_gross"], max_points=400)

    tax_dict = basket_tax.to_dict() if basket_tax else None
    if tax_dict is not None:
        tax_dict["equity_curve_net"] = _downsample_curve(tax_dict["equity_curve_net"], max_points=400)

    deferred_price_count = sum(1 for r in rows if r["market_data"]["source"] == "in attesa di acquisizione")
    summary = {
        "universe_total": len(universe),
        "cross_checked_count": sum(e.profile_verified for e in universe),
        "issuer_catalog_count": sum(e.issuer_verified for e in universe),
        "eligible_count": sum(1 for r in rows if r["gate1"]["status"] == "eligible"),
        "insufficient_history_count": sum(1 for r in rows if r["gate1"]["status"] == "insufficient_history"),
        "needs_review_count": sum(1 for r in rows if r["gate1"]["status"] == "needs_review"),
        "excluded_count": sum(1 for r in rows if r["gate1"]["status"] == "excluded"),
        "deferred_price_count": deferred_price_count,
        "basket_provisional": deferred_price_count > 0,
        "basket_size": len(basket.selected_isins),
        "effective_risk_free_rate": round(rf_rate, 6),
        "complete_count": sum(r["aum_eur_m"] is not None and r["ter_pct"] is not None for r in rows),
        "aum_missing_count": sum(r["aum_eur_m"] is None for r in rows),
        "ter_missing_count": sum(r["ter_pct"] is None for r in rows),
        "aum_share_class_count": sum(r["aum_scope"] == "share_class" for r in rows),
    }

    summary["ranking_rows_returned"] = len(rows)

    manifest = build_reproducibility_manifest(
        cfg,
        cfg_sha,
        uni_sha,
        config_path=config_path or DEFAULT_CONFIG_PATH,
        universe_path=universe_path or DEFAULT_UNIVERSE_PATH,
    )
    # Voce 20 + Voce 11: hash incrementale a bassa memoria che include il tasso risk-free effettivo
    manifest["inputs_hash_version"] = "2.0-streaming"
    manifest["effective_risk_free_rate"] = round(rf_rate, 6)
    hasher = hashlib.sha256()
    hasher.update(b"v2|cfg:")
    hasher.update(json.dumps(cfg.model_dump(mode="json"), sort_keys=True, separators=(",", ":")).encode())
    hasher.update(f"|rf:{rf_rate:.8f}|uni:".encode())
    for etf in universe:
        hasher.update(
            json.dumps(
                vars(etf),
                sort_keys=True,
                separators=(",", ":"),
                default=lambda obj: obj.isoformat() if isinstance(obj, date) else str(obj),
            ).encode()
        )
        hasher.update(b"\n")
    hasher.update(b"|ser:")
    for isin in sorted(series_map):
        hasher.update(_series_hash_digest(series_map[isin]))
        hasher.update(b"\n")
    manifest["inputs_sha256"] = hasher.hexdigest()

    return {
        "disclaimer": DISCLAIMER_IT,
        "summary": summary,
        "config": cfg.model_dump(),
        "reproducibility": manifest,
        "provider_notes": provider_notes,
        "ranking": rows,
        "pac_metadata": [vars(etf_by_isin[row["isin"]]) for row in rows if row["pac_available"]],
        "basket": basket_dict,
        "tax_italy": tax_dict,
        "tax_unavailable_isins": tax_unavailable if cfg.tax_italy.enabled else [],
        "individual_curves": individual_curves,
    }


def _parse_manual_tokens(raw_tickers: str | list[str]) -> list[str]:
    if isinstance(raw_tickers, str):
        parts = re.split(r"[\s,;]+", raw_tickers.strip())
    else:
        parts = []
        for item in raw_tickers:
            parts.extend(re.split(r"[\s,;]+", str(item).strip()))
    seen: set[str] = set()
    cleaned: list[str] = []
    for p in parts:
        tok = p.strip().upper()
        if tok and tok not in seen:
            seen.add(tok)
            cleaned.append(tok)
    return cleaned


def _resolve_manual_etf(token: str, universe: list[ETFMetadata]) -> ETFMetadata:
    # 1. Match esatto per ISIN
    for etf in universe:
        if etf.isin.upper() == token:
            return etf
    # 2. Match esatto per ticker con suffisso (es. SPPD.DE, VHYL.MI)
    for etf in universe:
        if any(t.upper() == token for t in etf.yahoo_tickers):
            return replace(etf, yahoo_tickers=[token])
    # 3. Match per ticker base senza suffisso (es. SPPD -> SPPD.DE, EUDV -> EUDV.MI)
    if "." not in token:
        matches = [etf for etf in universe if any(t.upper().split(".")[0] == token for t in etf.yahoo_tickers)]
        if len(matches) > 1:
            raise ValueError(f"Ticker {token} ambiguo: indica un ISIN o il ticker con suffisso di borsa.")
        if matches:
            matched_etf = matches[0]
            preferred = [t for t in matched_etf.yahoo_tickers if t.upper().split(".")[0] == token]
            others = [t for t in matched_etf.yahoo_tickers if t.upper().split(".")[0] != token]
            return replace(matched_etf, yahoo_tickers=preferred + others)
    # 4. Ticker esterno non presente nel catalogo: costruisci metadati trasparenti per il fetch
    yahoo_candidates = [token] if "." in token else [f"{token}.DE", f"{token}.MI", token]
    return ETFMetadata(
        isin=token,
        name=f"{token} (input manuale)",
        issuer="n.d.",
        asset_class="equity",
        strategy="manual",
        area="n.d.",
        currency_hedged_eur=False,
        eurozone_eur=False,
        listing_currency="EUR",
        income_policy="unknown",
        domicile="n.d.",
        aum_eur_m=None,
        ter_pct=None,
        replication="n.d.",
        exchanges=[],
        yahoo_tickers=yahoo_candidates,
        source="Input manuale utente",
        as_of=None,
        confidence="bassa",
        issuer_verified=False,
    )


def analyze_manual_tickers(
    raw_tickers: str | list[str],
    *,
    config: ScoutingConfig | None = None,
    config_path: Path | None = None,
    universe_path: Path | None = None,
    settings: Settings | None = None,
    force_refresh: bool = False,
    provider: ETFScoutingDataProvider | None = None,
    series_override: dict[str, ETFMarketSeries] | None = None,
) -> dict[str, Any]:
    """Analizza una lista manuale di ticker/ISIN con le stesse metriche Gate 2 dello scouting,
    marcando ogni riga con stato 'MANUALE'."""
    loaded_cfg, _ = load_scouting_config(config_path or DEFAULT_CONFIG_PATH)
    cfg = config or loaded_cfg
    tokens = _parse_manual_tokens(raw_tickers)
    if not tokens:
        return {
            "disclaimer": DISCLAIMER_IT,
            "requested_tickers": [],
            "count": 0,
            "provider_notes": [],
            "ranking": [],
        }

    universe, _, uni_notes = load_full_ucits_universe(
        universe_path=universe_path or DEFAULT_UNIVERSE_PATH,
        include_xetra_catalog=cfg.data.include_xetra_catalog,
        force_refresh=False,
    )

    resolved: list[tuple[str, ETFMetadata]] = []
    seen_idx: dict[str, int] = {}
    conflict_notes: list[str] = []
    for tok in tokens:
        etf = _resolve_manual_etf(tok, universe)
        if etf.isin in seen_idx:
            prev_tok, _ = resolved[seen_idx[etf.isin]]
            if "." in tok and "." not in prev_tok:
                resolved[seen_idx[etf.isin]] = (tok, etf)
            elif "." in tok and "." in prev_tok and tok.casefold() != prev_tok.casefold():
                conflict_notes.append(
                    f"Conflitto piazza per {etf.isin}: inseriti sia {prev_tok} sia {tok}; "
                    f"mantenuta la linea {prev_tok} (ignorato {tok})."
                )
            continue
        seen_idx[etf.isin] = len(resolved)
        resolved.append((tok, etf))

    manual_etfs = [etf for _, etf in resolved]
    exact_venue_isins = {etf.isin for tok, etf in resolved if "." in tok}
    as_of: date | None = date.fromisoformat(cfg.reproducibility.as_of_date) if cfg.reproducibility.as_of_date else None

    if series_override is not None:
        series_map = {isin: slice_series_as_of(series, as_of) for isin, series in series_override.items()}
        fetch_notes = ["Serie di mercato fornite direttamente in input (override/test)."]
    else:
        dp = provider or ETFScoutingDataProvider(cfg.data, settings=settings or get_settings())
        series_map, fetch_notes = dp.fetch_universe_series(
            manual_etfs,
            as_of=as_of,
            force_refresh=force_refresh,
            exact_venue_isins=exact_venue_isins,
        )

    # Costruisci una valutazione Gate 1 neutra con stato "manual" (label "MANUALE")
    # così evaluate_gate2_universe calcola anche la stabilità rolling tra i ticker manuali
    from app.etf_scouting.gate1 import Gate1Evaluation
    from app.etf_scouting.models import AuditRecord

    gate1_map: dict[str, Gate1Evaluation] = {}
    for tok, etf in resolved:
        s = series_map.get(etf.isin)
        hist_yrs = s.history_years if (s and len(s.points) >= 2) else 0.0
        gate1_map[etf.isin] = Gate1Evaluation(
            isin=etf.isin,
            status="eligible",  # interno per far girare la stabilità rolling su tutto il pool manuale
            eligible=True,
            insufficient_history=hist_yrs < cfg.gate1.min_history_years,
            hard_fail_reasons=[],
            preference_flags=[f"Input manuale: {tok}"],
            history_years=hist_yrs,
            domicile_preferred=False,
            replication_preferred=False,
            audit=[
                AuditRecord(
                    field="manual_input",
                    value=tok,
                    source="Input manuale utente",
                    as_of=s.end_date.isoformat() if (s and s.end_date) else None,
                    confidence=s.confidence if s else "mancante",
                )
            ],
        )

    rf_rate, rf_source = resolve_risk_free_rate(cfg.gate2, as_of=as_of)
    fetch_notes.append(f"Tasso risk-free Gate 2: {rf_rate * 100:.2f}% ({rf_source}).")
    gate2_map = evaluate_gate2_universe(
        manual_etfs, series_map, gate1_map, cfg.gate2, effective_risk_free_rate=rf_rate
    )

    rows: list[dict[str, Any]] = []
    for tok, etf in resolved:
        g1 = gate1_map[etf.isin]
        g2 = gate2_map[etf.isin]
        s = series_map.get(etf.isin)
        tv_url, tv_sym = _tradingview_link(etf, s)
        g1_dict = g1.to_dict()
        g1_dict["status"] = "manual"
        g1_dict["status_label"] = "MANUALE"
        display_ticker = _derive_ticker(etf, s)
        tok_base = tok.upper().split(".")[0]
        if tok.upper() != etf.isin.upper() and any(t.upper().split(".")[0] == tok_base for t in etf.yahoo_tickers):
            display_ticker = tok_base
        rows.append(
            {
                "input_token": tok,
                "isin": etf.isin,
                "ticker": display_ticker,
                "name": etf.name,
                "issuer": etf.issuer,
                "asset_class": etf.asset_class,
                "exposure_tier": classify_exposure_tier(etf),
                "white_list_pct": round(estimate_white_list_pct(etf)[0], 1),
                "area": etf.area,
                "sector_label": _derive_sector_label(etf),
                "tradingview_url": tv_url,
                "tradingview_symbol": tv_sym,
                "strategy": etf.strategy,
                "income_policy": etf.income_policy,
                "currency_hedged_eur": etf.currency_hedged_eur,
                "eurozone_eur": etf.eurozone_eur,
                "listing_currency": etf.listing_currency,
                "domicile": etf.domicile,
                "replication": etf.replication,
                "aum_eur_m": etf.aum_eur_m,
                "ter_pct": etf.ter_pct,
                "exchanges": etf.exchanges,
                "in_basket": False,
                "tax_efficiency": _classify_tax_efficiency(etf),
                "gate1": g1_dict,
                "gate2": g2.to_dict(),
                "market_data": {
                    "source": s.source if s else "nessuna fonte",
                    "ticker_used": s.ticker_used if s else None,
                    "exchange_used": s.exchange_used if s else None,
                    "original_currency": s.original_currency if s else etf.listing_currency,
                    "converted_to_eur": s.converted_to_eur if s else False,
                    "fx_source": s.fx_source if s else None,
                    "fetched_at": s.fetched_at if s else None,
                    "observations": len(s.points) if s else 0,
                    "dividends_count": len(s.dividends) if s else 0,
                    "avg_daily_turnover_eur": s.avg_daily_turnover_eur if s else None,
                    "confidence": s.confidence if s else "mancante",
                    "warnings": s.warnings if s else [],
                    "error": s.error if s else None,
                },
                "quality_flags": _quality_flags(etf, s),
                "metadata_audit": {
                    "source": etf.source,
                    "source_url": etf.source_url,
                    "as_of": etf.as_of,
                    "confidence": etf.confidence,
                    "holdings_coverage_pct": round(sum(etf.top_holdings.values()) * 100, 1) if etf.top_holdings else 0.0,
                    "sector_coverage_pct": round(sum(etf.sector_weights.values()) * 100, 1) if etf.sector_weights else 0.0,
                },
            }
        )

    rows.sort(
        key=lambda r: (
            -(r["gate2"]["final_score"] if r["gate2"]["final_score"] is not None else -999.0),
            r["isin"],
        )
    )
    for idx, r in enumerate(rows, start=1):
        r["rank"] = idx

    return {
        "disclaimer": DISCLAIMER_IT,
        "requested_tickers": tokens,
        "count": len(rows),
        "provider_notes": uni_notes + conflict_notes + fetch_notes,
        "ranking": rows,
    }
