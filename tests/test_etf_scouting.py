from __future__ import annotations

import math
from dataclasses import replace
import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.etf_scouting.basket import (
    build_diversified_basket,
    compute_correlation_matrix,
    weights_overlap,
)
from app.etf_scouting.config import (
    BasketConfig,
    Gate1Config,
    Gate2Config,
    TaxItalyConfig,
    load_etf_universe,
    load_scouting_config,
)
from app.etf_scouting.data_provider import DEFAULT_CACHE_DIR, ETFScoutingDataProvider
from app.etf_scouting.gate1 import evaluate_gate1
from app.etf_scouting.gate2 import (
    annualized_horizon_return,
    compute_single_etf_metrics,
    evaluate_gate2_universe,
    log_linear_regression,
    max_drawdown_and_ulcer,
)
from app.etf_scouting.models import DividendEvent, ETFMarketSeries, ETFMetadata, PricePoint
from app.etf_scouting.tax_italy import simulate_italian_tax
from app.main import app


def _make_exp_series(
    isin: str,
    start: date,
    days: int,
    annual_growth: float,
    start_price: float = 100.0,
    dividends: list[DividendEvent] | None = None,
) -> ETFMarketSeries:
    pts: list[PricePoint] = []
    for k in range(days + 1):
        d = start + timedelta(days=k)
        if d.weekday() >= 5:
            continue
        t = k / 365.25
        p = start_price * ((1.0 + annual_growth) ** t)
        pts.append(PricePoint(obs_date=d, adj_close_eur=p, raw_close_eur=p))
    return ETFMarketSeries(
        isin=isin,
        source="synthetic",
        ticker_used=isin,
        exchange_used="Xetra",
        original_currency="EUR",
        converted_to_eur=False,
        fx_source=None,
        fetched_at="2026-11-30T00:00:00+00:00",
        points=pts,
        dividends=dividends or [],
        confidence="alta",
    )


def _make_meta(isin: str, **overrides) -> ETFMetadata:
    base = dict(
        isin=isin,
        name=f"Synthetic ETF {isin}",
        issuer="TestIssuer",
        asset_class="equity",
        strategy="dividend",
        area="USA",
        currency_hedged_eur=True,
        listing_currency="EUR",
        income_policy="acc",
        domicile="Ireland",
        aum_eur_m=500.0,
        ter_pct=0.25,
        replication="physical",
        exchanges=["Xetra"],
        as_of="2020-01-01",
        eurozone_eur=False,
        sector_weights={"Tecnologia": 0.5, "Salute": 0.5},
        top_holdings={"AAA": 0.1, "BBB": 0.1},
    )
    base.update(overrides)
    return ETFMetadata(**base)  # type: ignore[arg-type]


# --- 1. TEST UNITARI METRICHE SU SERIE SINTETICHE ---


def test_log_linear_regression_exact_exponential():
    series = _make_exp_series("SYN001", date(2020, 1, 2), 365 * 5 + 2, annual_growth=0.10)
    cagr_reg, r2 = log_linear_regression(series.points)
    assert cagr_reg is not None and r2 is not None
    assert math.isclose(cagr_reg, 0.10, abs_tol=1e-6)
    assert math.isclose(r2, 1.0, abs_tol=1e-9)

    max_dd, _, _, ulcer = max_drawdown_and_ulcer(series.points)
    assert max_dd == 0.0
    assert ulcer == 0.0

    r5 = annualized_horizon_return(series.points, 5)
    assert r5 is not None
    assert math.isclose(r5, 0.10, abs_tol=1e-4)


def test_max_drawdown_and_calmar_known_path():
    # Picco 200 -> valle 150 (-25% esatto) -> recupero 220
    dates = [date(2025, 1, 2) + timedelta(days=i * 30) for i in range(6)]
    prices = [100.0, 200.0, 180.0, 150.0, 190.0, 220.0]
    pts = [PricePoint(obs_date=d, adj_close_eur=p, raw_close_eur=p) for d, p in zip(dates, prices)]
    max_dd, peak_d, trough_d, ulcer = max_drawdown_and_ulcer(pts)
    assert max_dd is not None and math.isclose(max_dd, -0.25, abs_tol=1e-9)
    assert peak_d == dates[1]
    assert trough_d == dates[3]
    assert ulcer is not None and ulcer > 0.0


def test_negative_cagr_not_helped_by_low_r2():
    series = _make_exp_series("SYNNEG", date(2021, 1, 4), 365 * 5, annual_growth=-0.08)
    etf = _make_meta("SYNNEG")
    m = compute_single_etf_metrics(etf, series, Gate2Config())
    assert m.cagr_reg is not None and m.cagr_reg < 0
    assert m.primary_score == m.cagr_reg


# --- 2. TEST GATE 1 (FILTRI BINARI + STORIA INSUFFICIENTE) ---


def test_gate1_filters_and_insufficient_history_flag():
    cfg = Gate1Config()
    # Giovane (3 anni) ma con tutti gli altri criteri OK -> insufficient_history, NON excluded
    young_etf = _make_meta("YOUNG01", inception_date="2023-11-30")
    young_series = _make_exp_series("YOUNG01", date(2023, 11, 30), 365 * 3, 0.07)
    ev_young = evaluate_gate1(young_etf, young_series, cfg, as_of=date(2026, 11, 30))
    assert ev_young.status == "insufficient_history"
    assert ev_young.insufficient_history is True
    assert ev_young.hard_fail_reasons == []

    # TER troppo alto -> excluded
    expensive = _make_meta("EXP01", ter_pct=0.55)
    long_series = _make_exp_series("EXP01", date(2020, 1, 2), 365 * 6, 0.07)
    ev_exp = evaluate_gate1(expensive, long_series, cfg, as_of=date(2026, 11, 30))
    assert ev_exp.status == "excluded"
    assert any("TER" in r for r in ev_exp.hard_fail_reasons)

    # Domicilio Germania in modalità preference -> eligible con flag
    de_etf = _make_meta("DE001", domicile="Germany")
    ev_de_pref = evaluate_gate1(de_etf, long_series, cfg, as_of=long_series.end_date)
    assert ev_de_pref.status == "eligible"
    assert ev_de_pref.domicile_preferred is False
    assert len(ev_de_pref.preference_flags) == 1

    # Domicilio Germania in modalità required -> excluded
    cfg_req = Gate1Config(domicile_mode="required")
    ev_de_req = evaluate_gate1(de_etf, long_series, cfg_req, as_of=date(2026, 11, 30))
    assert ev_de_req.status == "excluded"

    # Politica proventi acc vs dist
    cfg_acc = Gate1Config(income_policy="acc")
    dist_etf = _make_meta("DIST01", income_policy="dist")
    ev_dist = evaluate_gate1(dist_etf, long_series, cfg_acc, as_of=date(2026, 11, 30))
    assert ev_dist.status == "excluded"


# --- 3. TEST PANIERE, CORRELAZIONE E OVERLAP ---


def test_overlap_and_basket_selection():
    assert weights_overlap({"A": 0.4, "B": 0.3}, {"B": 0.2, "C": 0.5}) == 0.2
    assert weights_overlap({}, {"A": 0.5}) is None

    # 4 ETF con serie differenti e overlap nullo
    start = date(2020, 1, 2)
    etfs = [
        _make_meta("ETF1", sector_weights={"S1": 1.0}, top_holdings={"H1": 1.0}),
        _make_meta("ETF2", sector_weights={"S2": 1.0}, top_holdings={"H2": 1.0}),
        _make_meta("ETF3", sector_weights={"S3": 1.0}, top_holdings={"H3": 1.0}),
        _make_meta("ETF4", sector_weights={"S4": 1.0}, top_holdings={"H4": 1.0}),
    ]
    # Costruisci rendimenti giornalieri con pattern sinusoidali ortogonali
    series_map: dict[str, ETFMarketSeries] = {}
    for idx, etf in enumerate(etfs):
        pts: list[PricePoint] = []
        price = 100.0
        for k in range(2000):
            d = start + timedelta(days=k)
            if d.weekday() >= 5:
                continue
            r = 0.0003 + 0.005 * math.sin((idx + 1) * k * 0.17 + idx * 1.1)
            price *= 1.0 + r
            pts.append(PricePoint(obs_date=d, adj_close_eur=price, raw_close_eur=price))
        series_map[etf.isin] = ETFMarketSeries(
            isin=etf.isin,
            source="synthetic",
            ticker_used=etf.isin,
            exchange_used="Xetra",
            original_currency="EUR",
            converted_to_eur=False,
            fx_source=None,
            fetched_at="2026-11-30T00:00:00+00:00",
            points=pts,
            confidence="alta",
        )

    corr = compute_correlation_matrix([e.isin for e in etfs], series_map)
    assert abs(corr["ETF1"]["ETF2"] or 0.0) < 0.3

    g1 = {e.isin: evaluate_gate1(e, series_map[e.isin], Gate1Config(), as_of=series_map[e.isin].end_date) for e in etfs}
    g2 = evaluate_gate2_universe(etfs, series_map, g1, Gate2Config())
    basket = build_diversified_basket(
        etfs,
        series_map,
        g1,
        g2,
        BasketConfig(min_etfs=4, max_etfs=4, max_pairwise_correlation=0.5, max_holdings_overlap=0.1, max_sector_overlap=0.1),
        Gate2Config(),
    )
    assert basket.constraints_satisfied is True
    assert len(basket.selected_isins) == 4
    assert basket.metrics_gross["final_value_eur"] > 100000.0
    etfs[0].top_holdings = {"H1": 0.2}
    unverified = build_diversified_basket(etfs, series_map, g1, g2, BasketConfig(), Gate2Config())
    assert not unverified.selected_isins
    assert not unverified.constraints_satisfied


# --- 4. TEST FISCALITA ITALIANA (26% NO-OFFSET ETF + BOLLO 0,2% + DIST) ---


def test_italian_tax_no_loss_offset_between_etfs():
    # 2 ETF ad accumulo senza ribilanciamento, bollo=0 per isolare il test sul divieto di compensazione:
    # Capitale iniziale 100.000 € (50.000 € su ETF_WIN, 50.000 € su ETF_LOSE).
    # ETF_WIN raddoppia (50k -> 100k, +50k plusvalenza); ETF_LOSE dimezza (50k -> 25k, -25k minusvalenza).
    # Valore lordo finale = 125.000 €.
    # In Italia la minusvalenza di ETF_LOSE NON compensa la plusvalenza di ETF_WIN:
    # Tassa latente = 26% * 50.000 = 13.000 € (NON 26% * 25.000 = 6.500 €).
    # Netto liquidabile = 125.000 - 13.000 = 112.000 €.
    d0, d1 = date(2025, 1, 2), date(2025, 12, 30)
    etf_win = _make_meta("WIN", income_policy="acc")
    etf_lose = _make_meta("LOSE", income_policy="acc")
    s_win = ETFMarketSeries(
        isin="WIN",
        source="syn",
        ticker_used="WIN",
        exchange_used="Xetra",
        original_currency="EUR",
        converted_to_eur=False,
        fx_source=None,
        fetched_at="",
        points=[PricePoint(d0, 100.0, 100.0), PricePoint(d1, 200.0, 200.0)],
    )
    s_lose = ETFMarketSeries(
        isin="LOSE",
        source="syn",
        ticker_used="LOSE",
        exchange_used="Xetra",
        original_currency="EUR",
        converted_to_eur=False,
        fx_source=None,
        fetched_at="",
        points=[PricePoint(d0, 100.0, 100.0), PricePoint(d1, 50.0, 50.0)],
    )
    tax_cfg = TaxItalyConfig(
        capital_gains_tax_rate=0.26,
        distribution_tax_rate=0.26,
        stamp_duty_rate=0.0,
        allow_etf_loss_offset=False,
    )
    sim = simulate_italian_tax(
        ["WIN", "LOSE"],
        {"WIN": etf_win, "LOSE": etf_lose},
        {"WIN": s_win, "LOSE": s_lose},
        100000.0,
        tax_cfg,
        rebalance_annual=False,
    )
    assert sim.final_gross_eur == Decimal("125000")
    assert sim.final_latent_tax_eur == Decimal("13000.00")
    assert sim.final_net_liquidable_eur == Decimal("112000.00")


def test_italian_tax_stamp_duty_and_dist_tax():
    # ETF dist con rendimento prezzo 0% ma dividendo 10€ su prezzo 100€ -> tax dist > 0 e bollo 0,2% > 0
    d0, d1, d2 = date(2025, 1, 2), date(2025, 6, 15), date(2025, 12, 30)
    etf_dist = _make_meta("DIST", income_policy="dist")
    s_dist = ETFMarketSeries(
        isin="DIST",
        source="syn",
        ticker_used="DIST",
        exchange_used="Xetra",
        original_currency="EUR",
        converted_to_eur=False,
        fx_source=None,
        fetched_at="",
        points=[
            PricePoint(d0, 100.0, 100.0),
            PricePoint(d1, 110.0, 100.0),
            PricePoint(d2, 110.0, 100.0),
        ],
        dividends=[DividendEvent(ex_date=d1, amount_eur=10.0)],
    )
    sim = simulate_italian_tax(
        ["DIST"],
        {"DIST": etf_dist},
        {"DIST": s_dist},
        100000.0,
        TaxItalyConfig(),
        rebalance_annual=False,
    )
    assert sim.total_distribution_tax_eur > Decimal("0")
    assert sim.total_stamp_duty_eur > Decimal("0")
    assert sim.final_net_liquidable_eur < sim.final_gross_eur


# --- 5. TEST DI RICONCILIAZIONE SU DATI REALI IN CACHE ---


@pytest.mark.skipif(
    not (DEFAULT_CACHE_DIR / "IE00B979GK47.json").exists(),
    reason="Cache locale di IE00B979GK47 non presente per riconciliazione offline",
)
def test_reconciliation_spdr_us_dividend_aristocrats_eur_hedged():
    """Riconciliazione SPDR S&P US Dividend Aristocrats EUR Hedged (IE00B979GK47) al 30/11/2026.

    Benchmark emittente (NAV ufficiale SPDR): 5,89% annuo a 5 anni al 30/11/2026.
    Tolleranza dichiarata: ±0,40 punti percentuali annui (scarto chiusura di borsa vs NAV ufficiale).
    Verifica inoltre che DE000A2QP380 al 30/11/2026 abbia storia insufficiente.
    """
    cfg, _ = load_scouting_config()
    universe, _ = load_etf_universe()
    provider = ETFScoutingDataProvider(cfg.data)
    as_of = date(2026, 11, 30)
    series_map, _ = provider.fetch_universe_series(universe, as_of=as_of, force_refresh=False)

    sppd = series_map["IE00B979GK47"]
    ret_5y = annualized_horizon_return(sppd.points, 5)
    assert ret_5y is not None
    assert abs(ret_5y - 0.0589) <= 0.0040, f"CAGR 5Y calcolato {ret_5y*100:.2f}% fuori tolleranza rispetto a 5,89%"

    by_isin = {e.isin: e for e in universe}
    ev_de = evaluate_gate1(by_isin["DE000A2QP380"], series_map["DE000A2QP380"], cfg.gate1, as_of=as_of)
    assert ev_de.insufficient_history
    assert not ev_de.eligible


# --- 6. TEST ENDPOINT FASTAPI & PAGINA WEB LOCALE ---


def test_etf_scouting_web_and_api_endpoints(tmp_path, monkeypatch):
    from app.api import etf_scouting_routes

    monkeypatch.setattr(etf_scouting_routes, "REPORT_DATABASE", tmp_path / "reports.db")
    client = TestClient(app)

    r_page = client.get("/etf-scouting")
    assert r_page.status_code == 200
    assert "Scouting" in r_page.text

    r_cfg = client.get("/api/etf-scouting/config")
    assert r_cfg.status_code == 200
    body_cfg = r_cfg.json()
    assert "config" in body_cfg and "config_sha256" in body_cfg

    if (DEFAULT_CACHE_DIR / "IE00B979GK47.json").exists():
        r_run = client.get("/api/etf-scouting/run", params={
            "as_of_date": "2026-11-30", "require_verified_aum_ter": "true", "max_ter_pct": 0.33,
        })
        assert r_run.status_code == 200
        payload = r_run.json()
        assert "ranking" in payload and "basket" in payload and "tax_italy" in payload
        assert "disclaimer" in payload and "reproducibility" in payload
        assert payload["summary"]["universe_total"] >= 20
        exported = client.get("/api/etf-scouting/export/json", params={"report_id": payload["report_id"]})
        full = exported.json()
        assert full["report_id"] == payload["report_id"]
        assert full["ranking"][:len(payload["ranking"])] == payload["ranking"]
        assert payload["config"]["gate1"]["max_ter_pct"] == 0.33
        assert payload["config"]["gate1"]["require_verified_aum_ter"]
        csv_exported = client.get("/api/etf-scouting/export/csv", params={"report_id": payload["report_id"]})
        assert csv_exported.status_code == 200
        assert len(csv_exported.text.splitlines()) == payload["summary"]["universe_total"] + 1
        assert client.get("/api/etf-scouting/export/json", params={"report_id": "missing"}).status_code == 404
        options = client.get("/api/etf-scouting/pac/pairs", params={"report_id": payload["report_id"]}).json()
        ranked_isins = {row["isin"] for row in full["ranking"]}
        assert options
        assert all(item["isin"] in ranked_isins for selection in options for item in selection["classes"])
        rejected = client.post("/api/etf-scouting/pac", json={
            "group": "NOT-IN-REPORT", "report_id": payload["report_id"], "amount_eur": 100,
        })
        assert rejected.status_code == 422


def test_scouting_pages_and_exports_share_full_saved_report(tmp_path, monkeypatch):
    from app.api import etf_scouting_routes as routes
    from app.etf_scouting.pipeline import run_etf_scouting

    etfs = [_make_meta(f"TEST{i:03}", ter_pct=0.1 if i < 10 else 1.0) for i in range(60)]

    def run(**kwargs):
        return run_etf_scouting(**kwargs, universe_override=etfs, series_override={})

    monkeypatch.setattr(routes, "REPORT_DATABASE", tmp_path / "reports.db")
    monkeypatch.setattr(routes, "run_etf_scouting", run)
    with TestClient(app) as client:
        report = client.get("/api/etf-scouting/run").json()
        assert len(report["ranking"]) == 50
    with TestClient(app) as client:
        params = {"report_id": report["report_id"]}
        page = client.get("/api/etf-scouting/ranking", params={**params, "status": "excluded", "offset": 45}).json()
        assert page["total"] == 50
        assert [row["isin"] for row in page["rows"]] == [f"TEST{i:03}" for i in range(55, 60)]
        found = client.get("/api/etf-scouting/ranking", params={**params, "q": "TEST059"}).json()
        assert found["total"] == 1
        full = client.get("/api/etf-scouting/export/json", params=params).json()
        assert len(full["ranking"]) == full["summary"]["universe_total"] == 60


def test_pac_includes_verified_xetra_from_current_ranking_only(tmp_path, monkeypatch):
    from app.api import etf_scouting_routes as routes
    from app.etf_scouting.pipeline import run_etf_scouting
    from app.etf_scouting.pac import pac_tickers

    etf = _make_meta("IE00BYXVGY31", issuer_verified=False, profile_verified=True,
                     yahoo_tickers=["FUSA.DE", "FUSA.MI"], exchanges=["Xetra"],
                     listing_currency="EUR", income_policy="acc", as_of=date.today().isoformat())
    assert pac_tickers(etf) == ["FUSA.DE"]
    for change in (dict(profile_verified=False), dict(income_policy="unknown"),
                   dict(listing_currency="USD"), dict(exchanges=["Borsa Italiana"])):
        assert not pac_tickers(replace(etf, **change))

    def run(**kwargs):
        return run_etf_scouting(**kwargs, universe_override=[etf], series_override={})

    monkeypatch.setattr(routes, "REPORT_DATABASE", tmp_path / "reports.db")
    monkeypatch.setattr(routes, "run_etf_scouting", run)
    with TestClient(app) as client:
        for args, expected in [({}, [etf.isin]), ({"as_of_date": date.today().isoformat()}, [])]:
            report = client.get("/api/etf-scouting/run", params=args).json()
            params = {"report_id": report["report_id"]}
            page = client.get("/api/etf-scouting/ranking", params=params).json()
            assert page["pac_isins"] == expected
            options = client.get("/api/etf-scouting/pac/pairs", params=params).json()
            assert [o["group"] for o in options] == expected


def test_identical_concurrent_scouting_requests_reuse_the_report(tmp_path, monkeypatch):
    from concurrent.futures import Future, ThreadPoolExecutor
    from threading import Event

    from app.api import etf_scouting_routes as routes
    from app.config import get_settings

    started, joined = Event(), Event()

    class ObservedFuture(Future):
        def result(self, timeout=None):
            joined.set()
            return super().result(timeout)

    def run(**kwargs):
        started.set()
        assert joined.wait(3)
        return {"summary": {"universe_total": 0}, "ranking": []}

    cfg, _ = load_scouting_config()
    monkeypatch.setattr(routes, "REPORT_DATABASE", tmp_path / "reports.db")
    monkeypatch.setattr(routes, "Future", ObservedFuture)
    monkeypatch.setattr(routes, "run_etf_scouting", run)
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(routes.run_etf_scouting_endpoint, cfg, False, get_settings())
        assert started.wait(3)
        second = pool.submit(routes.run_etf_scouting_endpoint, cfg, False, get_settings())
        assert first.result(5)["report_id"] == second.result(5)["report_id"]


def test_fund_metadata_fills_missing_fields_without_promoting_other_metadata(monkeypatch):
    from app.etf_scouting import fund_metadata

    today = datetime.now(timezone.utc).date()
    iso_day = today.isoformat()
    nav_day = int(today.strftime("%Y%m%d"))
    isin = "IE00B4K48X80"
    etf = _make_meta(isin, issuer_verified=False, aum_eur_m=None, ter_pct=None)
    issuer = {
        "1": {
            "isin": isin, "productView": ["etf"], "ter": {"r": 0.12},
            "totalNetAssets": {"r": 50_000_000}, "seriesBaseCurrencyCode": "USD",
            "navAmountAsOf": {"r": nav_day},
        },
    }
    aggregate = [{
        "isin": isin, "ter": 0.19, "data_date": iso_day, "data_status": "valid",
        "compartment_aum_eur": 150_000_000, "share_class_aum_eur": 40_000_000,
    }]
    payloads = {"ishares": issuer, "etfmcap": aggregate}
    monkeypatch.setattr(fund_metadata, "read_profiles", lambda *_: ([], today, 0))
    monkeypatch.setattr(fund_metadata, "read_xtrackers", lambda *_: ([], today, "offline"))
    monkeypatch.setattr(fund_metadata, "_read_feed", lambda key, *_: (payloads.get(key, []), today, key))
    monkeypatch.setattr(fund_metadata, "_to_eur_rate", lambda currency, day: 0.8)
    [enriched], _ = fund_metadata.enrich_financial_metadata([etf])
    assert enriched.aum_eur_m == 150
    assert enriched.aum_scope == "fund"
    assert enriched.ter_pct == 0.12
    assert enriched.financial_metadata["ter_pct"]["source"] == "iShares"
    assert enriched.financial_metadata["aum_eur_m"]["source"] == "ETFMCap"
    assert not enriched.issuer_verified

    aggregate[0]["data_status"] = "stale"
    [enriched], _ = fund_metadata.enrich_financial_metadata([etf])
    assert enriched.aum_eur_m == 40
    assert enriched.aum_scope == "share_class"
    result = evaluate_gate1(enriched, None, Gate1Config())
    assert any("intero fondo" in reason for reason in result.review_reasons)
    assert not any(reason.startswith("AUM") for reason in result.hard_fail_reasons)

    [preserved], _ = fund_metadata.enrich_financial_metadata([replace(etf, ter_pct=0.25)])
    assert preserved.ter_pct == 0.25
    assert "ter_pct" not in preserved.financial_metadata
    [historical], notes = fund_metadata.enrich_financial_metadata([etf], as_of=today - timedelta(days=1))
    assert historical == etf and "analisi storiche" in notes[0]


def test_fund_metadata_keeps_last_valid_snapshot_if_provider_schema_changes(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from io import BytesIO

    from app.etf_scouting import fund_metadata

    payload = [{"isin": "IE00B4K48X80", "ter": 0.12}]
    payloads = iter([json.dumps(payload).encode(), b'{"error": "temporarily unavailable"}'])
    monkeypatch.setattr(fund_metadata, "hub_urlopen", lambda *args, **kwargs: nullcontext(BytesIO(next(payloads))))
    first, first_day, _ = fund_metadata._read_feed("etfmcap", tmp_path, refresh=True)
    second, second_day, note = fund_metadata._read_feed("etfmcap", tmp_path, refresh=True)
    assert first == second == payload
    assert first_day == second_day
    assert "usata cache" in note


def test_amundi_fund_feed_uses_exact_active_isin_and_separates_asset_scopes():
    from app.etf_scouting.official_fund_feeds import parse_amundi

    isin = "LU1190417599"
    fields = {
        "ISIN": isin, "TER": 0.1, "FUND_AUM_IN_EURO": 300_000_000, "AUM_IN_EURO": 30_000_000,
        "NAV_DATE_DISPLAYED": int(datetime(2026, 12, 21, tzinfo=timezone.utc).timestamp() * 1000),
    }
    active = {"productId": isin, "productType": "PRODUCT", "characteristics": fields}
    payload = {"products": [
        active,
        {**active, "productType": "DELISTED_PRODUCT"},
        {**active, "productId": "LU0000000000"},
    ]}
    assert parse_amundi(json.dumps(payload).encode()) == [{
        "isin": isin, "ter": 0.1, "date": "2026-12-21",
        "fund_aum": 300_000_000, "fund_currency": "EUR",
        "class_aum": 30_000_000, "class_currency": "EUR",
    }]


def test_state_street_feed_reads_fund_assets_and_currency_by_header():
    from io import BytesIO
    from xml.etree import ElementTree
    from zipfile import ZipFile

    from app.etf_scouting.official_fund_feeds import parse_state_street

    sheet = ElementTree.Element("worksheet", xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main")
    data = ElementTree.SubElement(sheet, "sheetData")
    table = [
        ("TER (%)", "UCITS", "Total Fund Assets Raw", "ISIN", "Base Fund Currency",
         "NAV as of Date", "Share Class Currency", "Share Class Assets Raw"),
        ("0.24", "Yes", "3e8", "IE000BRX9DZ0", "USD", "22 Dec 2026", "EUR", "25e6"),
        ("0.24", "No", "3e8", "IE00020O1MD6", "USD", "22 Dec 2026", "EUR", "25e6"),
    ]
    for index, values in enumerate(table, 1):
        row = ElementTree.SubElement(data, "row")
        for letter, value in zip("ABCDEFGH", values):
            cell = ElementTree.SubElement(row, "c", r=f"{letter}{index}", t="inlineStr")
            ElementTree.SubElement(ElementTree.SubElement(cell, "is"), "t").text = value
    archive = BytesIO()
    with ZipFile(archive, "w") as workbook:
        workbook.writestr("xl/worksheets/sheet1.xml", ElementTree.tostring(sheet))

    assert parse_state_street(archive.getvalue()) == [{
        "isin": "IE000BRX9DZ0", "ter": 0.24, "date": "2026-12-22",
        "fund_aum": 300_000_000, "fund_currency": "USD",
        "class_aum": 25_000_000, "class_currency": "EUR",
    }]


def test_new_catalog_sources_fill_only_uncovered_fields_and_report_gains(monkeypatch):
    from app.etf_scouting import fund_metadata

    today = datetime.now(timezone.utc).date()
    target = _make_meta("IE000BRX9DZ0", aum_eur_m=None, ter_pct=0.11)
    stale = _make_meta("IE00020O1MD6", aum_eur_m=None, ter_pct=None)
    row = {
        "isin": target.isin, "ter": 0.3, "date": today.isoformat(),
        "fund_aum": 300_000_000, "fund_currency": "USD", "class_aum": 25_000_000, "class_currency": "EUR",
    }
    feeds = {"ishares": {}, "state_street": [
        row, {**row, "isin": stale.isin, "date": (today - timedelta(days=36)).isoformat()},
    ]}
    monkeypatch.setattr(fund_metadata, "read_profiles", lambda *_: ([], today, 0))
    monkeypatch.setattr(fund_metadata, "read_xtrackers", lambda *_: ([], today, "offline"))
    monkeypatch.setattr(fund_metadata, "_read_feed", lambda key, *_: (feeds.get(key, []), today, key))
    monkeypatch.setattr(fund_metadata, "_to_eur_rate", lambda currency, day: 0.8 if currency == "USD" else 1)
    result, notes = fund_metadata.enrich_financial_metadata([target, stale])
    assert result[0].aum_eur_m == 240
    assert result[0].ter_pct == 0.11 and result[0].aum_scope == "fund"
    assert result[0].financial_metadata["aum_eur_m"]["as_of"] == today.isoformat()
    assert result[1] == stale
    assert "State Street: +1 AUM, +0 costi annui, +1 ISIN completi." in notes


def test_unverified_listing_keeps_unknown_income_and_replication():
    from app.etf_scouting.universe_loader import _classify_xetra_row

    etf = _classify_xetra_row({
        "Instrument": "BNPPE-DIVIDEND EUROPE C", "ISIN": "LU1615090864", "Currency": "EUR",
    }, "2026-11-30")
    assert etf.income_policy == "unknown"
    assert etf.replication == "unknown"
    assert not etf.eurozone_eur
    gate = evaluate_gate1(etf, None, Gate1Config(require_eur_hedged_for_non_eurozone=False))
    assert gate.status == "needs_review"
    catalog, _ = load_etf_universe()
    by_isin = {item.isin: item for item in catalog}
    assert by_isin["LU1615090864"].income_policy == "acc"
    assert by_isin["FR0010717090"].income_policy == "acc"


def test_historical_fx_uses_observation_day_and_never_looks_forward(monkeypatch):
    from app.etf_scouting import data_provider

    monkeypatch.setattr(data_provider, "_load_ecb_history", lambda _: {
        date(2026, 11, 27): {"USD": 0.85},
        date(2026, 11, 30): {"USD": 0.90},
    })
    assert data_provider._to_eur_rate("USD", date(2026, 11, 28)) == 0.85
    assert data_provider._to_eur_rate("USD", date(2026, 11, 30)) == 0.90
    with pytest.raises(ValueError, match="Fixing storico"):
        data_provider._to_eur_rate("USD", date(2026, 11, 26))


def test_pac_same_dates_and_cash_flow_accounting():
    from app.etf_scouting.pac import PacRequest, compare_pac, load_pac_pairs

    group = "vanguard-ftse-all-world-xetra"
    acc, dist = pair = load_pac_pairs()[group]
    payouts = [date(2024, month, 15) for month in (3, 6, 9, 12)]
    payouts = [day + timedelta(days=(7 - day.weekday()) % 7) if day.weekday() >= 5 else day for day in payouts]
    calendar = [date(2024, 1, 1) + timedelta(days=offset) for offset in range(366)]
    days = [day for day in calendar if day.weekday() < 5]
    market = {}
    for etf, events in ((acc, []), (dist, payouts)):
        market[etf.isin] = ETFMarketSeries(
            isin=etf.isin, ticker_used=etf.yahoo_tickers[0], source="fixture",
            exchange_used="GER", original_currency="EUR", converted_to_eur=False,
            fx_source=None, fetched_at="2025-01-01T00:00:00Z",
            points=[PricePoint(day, 100 / 0.95 ** sum(event <= day for event in events), 100) for day in days],
            dividends=[DividendEvent(day, 5) for day in events],
        )
    request = PacRequest(
        group=group, amount_eur=100, months=12, commission_eur=0, spread_bps=0,
        gain_tax_pct=0, annual_levy_pct=0, distribution_tax_pct=25,
    )
    report = compare_pac(pair, market, request, date(2025, 1, 1))
    assert report["start"] == "2024-01-01"
    assert report["end"] == "2024-12-31"
    assert {item["paid_in_eur"] for item in report["scenarios"].values()} == {1200}
    assert report["scenarios"]["acc"]["total_net_eur"] == 1200
    assert report["scenarios"]["dist_cash"]["cash_distributed_eur"] == 112.50
    assert report["scenarios"]["dist_reinvest"]["cash_distributed_eur"] == 0
    assert report["scenarios"]["dist_reinvest"]["total_net_eur"] == 1312.50
    individual = compare_pac((dist,), {dist.isin: market[dist.isin]}, request, date(2025, 1, 1))
    assert set(individual["scenarios"]) == {"dist_reinvest", "dist_cash"}
    assert individual["scenarios"]["dist_cash"]["cash_distributed_eur"] == 112.50
    with_initial = compare_pac(
        pair, market, request.model_copy(update={"initial_eur": Decimal("1000")}), date(2025, 1, 1),
    )
    assert with_initial["scenarios"]["acc"]["paid_in_eur"] == 2200
    assert with_initial["scenarios"]["dist_cash"]["cash_distributed_eur"] == 262.50
    market[dist.isin].dividends.pop()
    with pytest.raises(ValueError, match="dividendi|Dividendi"):
        compare_pac(pair, market, request, date(2025, 1, 1))


@pytest.mark.parametrize(
    ("issue", "error"),
    [
        ("missing_june", "manca almeno un mese"),
        ("incomplete_total_return", "total return"),
        ("missing_distributions", "Dividendi"),
        ("unverified_policy", "Politica dei proventi"),
    ],
)
def test_pac_comparison_rejects_noncomparable_series(issue, error):
    from app.etf_scouting.pac import PacRequest, simulate_pac_comparison

    start, end = date(2025, 1, 1), date(2025, 12, 31)
    etf = _make_meta("COMPARISON")
    series = _make_exp_series(etf.isin, start, 364, annual_growth=0)
    request = PacRequest(group=etf.isin, amount_eur=100, months=12)
    baseline = simulate_pac_comparison(etf, series, request, start, end)
    assert baseline["scenarios"]["acc"]["paid_in_eur"] == 1200
    if issue == "missing_june":
        series.points = [point for point in series.points if point.obs_date.month != 6]
    elif issue == "incomplete_total_return":
        series.has_incomplete_adj_close = True
    elif issue == "missing_distributions":
        etf = replace(etf, income_policy="dist")
    else:
        etf = replace(etf, income_policy="unknown")
    result = simulate_pac_comparison(etf, series, request, start, end)
    assert error in result["error"]
    assert "scenarios" not in result


def test_pac_split_excludes_only_affected_windows():
    from app.etf_scouting.pac import PacRequest, compare_pac

    etf = _make_meta("FUND", yahoo_tickers=["FUND.DE"])
    series = _make_exp_series(etf.isin, date(2024, 8, 1), 517, annual_growth=0)
    series.ticker_used = "FUND.DE"
    series.exchange_used = "GER"
    series.split_dates = [date(2024, 10, 1)]
    request = PacRequest(group=etf.isin, amount_eur=100, months=12, start_month=date(2025, 1, 1))
    result = compare_pac((etf,), {etf.isin: series}, request, date(2026, 1, 1))
    assert result["start"] == "2025-01-01"
    assert result["scenarios"]["acc"]["paid_in_eur"] == 1200
    assert result["coverage"]["rejected_windows"] == 3
    with pytest.raises(ValueError, match="Frazionamento"):
        compare_pac(
            (etf,), {etf.isin: series},
            request.model_copy(update={"start_month": date(2024, 10, 1)}), date(2026, 1, 1),
        )


def test_pac_market_data_tries_next_listing_when_first_has_no_total_return(monkeypatch):
    from app.api import etf_scouting_routes as routes
    from app.config import get_settings
    from app.etf_scouting.pac import PacRequest

    etf = _make_meta("FUND", yahoo_tickers=["FUND.DE", "FUND.MI"])
    series = _make_exp_series(etf.isin, date(2024, 1, 1), 365, 0)
    calls = []

    def fetch_listing(self, listings, **kwargs):
        ticker = listings[0].yahoo_tickers[0]
        calls.append(ticker)
        incomplete = ticker.endswith(".DE")
        return {
            etf.isin: replace(
                series, ticker_used=ticker, exchange_used="GER" if incomplete else "MIL",
                has_incomplete_adj_close=incomplete,
            ),
        }, []

    monkeypatch.setattr(routes, "_pac_selection", lambda _: ({etf.isin: (etf,)}, {}))
    monkeypatch.setattr(ETFScoutingDataProvider, "fetch_universe_series", fetch_listing)
    request = PacRequest(group=etf.isin, amount_eur=100, months=12, start_month=date(2024, 1, 1))
    _, found = routes._pac_market_data(request, get_settings())
    assert calls == ["FUND.DE", "FUND.MI"]
    assert found[etf.isin].ticker_used == "FUND.MI"


def test_explicit_and_ambiguous_tickers_never_switch_listing_silently():
    from app.etf_scouting.pipeline import _resolve_manual_etf

    de = _make_meta("FIRST", yahoo_tickers=["SPPD.DE"])
    mi = _make_meta("SECOND", yahoo_tickers=["SPPD.MI"])
    assert _resolve_manual_etf("SPPD.DE", [de, mi]).isin == "FIRST"
    assert _resolve_manual_etf("SPPD.ZZ", [de, mi]).yahoo_tickers == ["SPPD.ZZ"]
    with pytest.raises(ValueError, match="ambiguo"):
        _resolve_manual_etf("SPPD", [de, mi])


def test_distribution_series_survives_cache_roundtrip_with_consistent_source(tmp_path):
    from types import SimpleNamespace

    from app.etf_scouting.data_provider import SERIES_CACHE_VERSION, _serialize_series

    etf = _make_meta("FUND", income_policy="dist", yahoo_tickers=["FUND.DE"])
    yahoo = _make_exp_series(etf.isin, date(2024, 1, 1), 365, 0)
    yahoo.source = "Yahoo Finance (adjclose TR + dividendi)"
    yahoo.ticker_used = "FUND.DE"
    yahoo.dividends = [DividendEvent(date(2024, 6, 3), 5)]
    ibkr = replace(yahoo, source="IBKR TWS/Gateway (ADJUSTED_LAST)", ticker_used="FUND")

    def fetch_ibkr(*args, **kwargs):
        return {etf.isin: replace(ibkr, points=[replace(p, raw_close_eur=0) for p in ibkr.points], dividends=[])}, []

    cfg, _ = load_scouting_config()
    provider = ETFScoutingDataProvider(
        cfg.data, cache_dir=tmp_path, ibkr_source=SimpleNamespace(fetch_batch=fetch_ibkr),
        yahoo_source=SimpleNamespace(fetch_series=lambda *args, **kwargs: yahoo),
    )
    yahoo.fetched_at = ibkr.fetched_at = datetime.now(timezone.utc).isoformat()
    legacy = _serialize_series(ibkr)
    del legacy["schema_version"]
    cache_file = tmp_path / f"{etf.isin}.json"
    cache_file.write_text(json.dumps(legacy), encoding="utf-8")
    assert provider.read_cached_series(etf.isin).points[0].raw_close_eur == 0
    live, _ = provider.fetch_universe_series([etf])
    cached, _ = provider.fetch_universe_series([etf])
    assert live == cached == {etf.isin: yahoo}
    assert cached[etf.isin].points[0].raw_close_eur == 100
    assert json.loads(cache_file.read_text(encoding="utf-8"))["schema_version"] == SERIES_CACHE_VERSION


def test_price_acquisition_budget_advances_past_cache_hits(tmp_path):
    from types import SimpleNamespace

    from app.etf_scouting.config import DataConfig

    etfs = [_make_meta("FIRST"), _make_meta("SECOND")]
    acquisitions = []

    def fetch(etf, **kwargs):
        acquisitions.append(etf.isin)
        item = _make_exp_series(etf.isin, date(2025, 1, 1), 365, 0)
        return replace(item, fetched_at=datetime.now(timezone.utc).isoformat())

    provider = ETFScoutingDataProvider(
        DataConfig(primary_source="yahoo_finance"), cache_dir=tmp_path,
        yahoo_source=SimpleNamespace(fetch_series=fetch),
    )
    first, notes = provider.fetch_universe_series(etfs, max_live_fetches=1)
    assert set(first) == {"FIRST"}
    assert any("oltre il limite" in note for note in notes)
    second, _ = provider.fetch_universe_series(etfs, max_live_fetches=1)
    assert set(second) == {"FIRST", "SECOND"}
    assert acquisitions == ["FIRST", "SECOND"]


def test_scouting_as_of_withholds_future_metadata_and_slices_prices():
    from app.etf_scouting.pipeline import run_etf_scouting

    cutoff = date(2025, 12, 31)
    dated = _make_meta("DATED", as_of="2025-12-30", yahoo_tickers=["DATED.DE"])
    future = _make_meta("FUTURE", as_of="2026-10-30", yahoo_tickers=["FUTURE.DE"])
    cfg, _ = load_scouting_config()
    cfg.reproducibility.as_of_date = cutoff.isoformat()
    report = run_etf_scouting(
        config=cfg, universe_override=[dated, future],
        series_override={
            e.isin: _make_exp_series(e.isin, date(2018, 1, 1), 3100, 0.05)
            for e in [dated, future]
        },
    )
    rows = {r["isin"]: r for r in report["ranking"]}
    assert rows["DATED"]["gate1"]["eligible"]
    assert rows["DATED"]["gate2"]["end_date"] == cutoff.isoformat()
    assert rows["FUTURE"]["gate1"]["status"] == "needs_review"
    assert not rows["FUTURE"]["pac_available"]
    assert "FUTURE" not in report["basket"]["selected_isins"]
    assert any("Anagrafica datata indisponibile" in note for note in report["provider_notes"])


def test_tax_on_portfolio_does_not_credit_dividend_before_holding_shares():
    etf = _make_meta("DIVFUND", income_policy="dist")
    start = date(2025, 2, 3)
    series = _make_exp_series(etf.isin, start, 1, 0, dividends=[DividendEvent(start, 5)])
    tax = simulate_italian_tax(
        [etf.isin], {etf.isin: etf}, {etf.isin: series}, 1000,
        TaxItalyConfig(stamp_duty_rate=0, reinvest_net_distributions=False),
    )
    assert tax.total_distribution_tax_eur == 0
    assert tax.final_net_liquidable_eur == 1000


def test_pac_plan_applies_future_constraints_and_checks_reference_quotes():
    from app.etf_scouting.pac import load_pac_pairs
    from app.etf_scouting.pac_plan import PlanRequest, evaluate_plan

    group = "vanguard-ftse-all-world-xetra"
    pair = load_pac_pairs()[group]
    market = {
        etf.isin: ETFMarketSeries(
            isin=etf.isin, ticker_used=etf.yahoo_tickers[0], source="fixture",
            exchange_used="GER", original_currency="EUR", converted_to_eur=False,
            fx_source=None, fetched_at="2025-01-21T00:00:00Z",
            points=[PricePoint(date(2025, 1, 20), 100, 100)],
        )
        for etf in pair
    }
    request = PlanRequest(
        group=group, amount_eur=100, months=12, commission_eur=0, spread_bps=0,
        gain_tax_pct=0, annual_levy_pct=0, distribution_tax_pct=0, annual_return_pct=0,
        annual_yield_pct=0, shock_pct=25, fractional=True, target_eur=1100, max_loss_eur=100,
    )
    report = evaluate_plan(pair, market, request, date(2025, 1, 21))
    assert report["start"] == "2025-02-01"
    assert report["target_date"] == "2026-01-31"
    assert report["paid_in_eur"] == 1200
    assert report["cash_only_rate_eur"] == 91.67
    options = {
        result["allocation_pct"]: result for result in report["comparisons"] if result["policy"] in {"cash", "acc"}
    }
    assert options[0]["meets_limits"]
    assert options[25]["meets_limits"]
    assert not options[50]["meets_limits"]
    assert options[100]["scenarios"]["early"]["loss_eur"] == 25
    assert options[100]["scenarios"]["late"]["loss_eur"] == 300
    assert options[100]["scenarios"]["late"]["target_gap_eur"] == 200
    individual = evaluate_plan((pair[0],), {pair[0].isin: market[pair[0].isin]}, request, date(2025, 1, 21))
    assert {option["policy"] for option in individual["comparisons"]} == {"cash", "acc"}
    with_initial = evaluate_plan(pair, market, request.model_copy(update={
        "initial_eur": Decimal("1000"), "initial_etf_pct": Decimal("40"),
    }), date(2025, 1, 21))
    partial = next(
        option for option in with_initial["comparisons"]
        if option["allocation_pct"] == 25 and option["policy"] == "acc"
    )
    assert with_initial["initial_date"] == "2025-01-21"
    assert with_initial["paid_in_eur"] == 2200
    assert with_initial["cash_only_rate_eur"] == 8.34
    assert partial["initial_etf_eur"] == 400
    assert partial["scenarios"]["base"]["curve"][0]["paid_in_eur"] == 1000
    assert partial["scenarios"]["early"]["loss_eur"] == 100
    assert partial["scenarios"]["late"]["loss_eur"] == 175
    with pytest.raises(ValueError, match="Chiusura in euro"):
        evaluate_plan(pair, market, request, date(2025, 1, 29))


def test_manual_tickers_analysis_endpoint_and_ticker_column(monkeypatch):
    from app.etf_scouting import pipeline as pl

    sppd = _make_meta("IE00B979GK47", name="SPDR S&P Pan Asia Dividend Aristocrats", yahoo_tickers=["SPPD.DE"])
    vhyl = _make_meta("IE00B8GKDB10", name="Vanguard FTSE All-World High Dividend", income_policy="dist", yahoo_tickers=["VHYL.MI"])
    fake_series = {
        "IE00B979GK47": replace(_make_exp_series("IE00B979GK47", date(2020, 1, 2), 365 * 5, 0.08), ticker_used="SPPD.DE", exchange_used="XETRA"),
        "IE00B8GKDB10": replace(_make_exp_series("IE00B8GKDB10", date(2020, 1, 2), 365 * 5, 0.06), ticker_used="VHYL.MI", exchange_used="MIL"),
    }
    monkeypatch.setattr(pl, "load_full_ucits_universe", lambda **kw: ([sppd, vhyl], "fake", []))
    monkeypatch.setattr(
        pl.ETFScoutingDataProvider, "fetch_universe_series",
        lambda self, etfs, **kw: ({e.isin: fake_series[e.isin] for e in etfs if e.isin in fake_series}, []),
    )
    client = TestClient(app)
    r = client.get("/api/etf-scouting/manual", params={"tickers": "SPPD, IE00B979GK47, VHYL.MI"})
    assert r.status_code == 200
    data = r.json()
    # SPPD e IE00B979GK47 risolvono allo stesso ETF -> deduplicati a 2 righe
    assert data["count"] == 2
    for row in data["ranking"]:
        assert row["ticker"] and row["ticker"] != "n.d."
        assert row["gate1"]["status"] == "manual"
        assert row["gate1"]["status_label"] == "MANUALE"
        assert row["gate2"]["cagr_reg"] is not None
        assert row["gate2"]["r_squared"] is not None
        assert row["tradingview_url"].startswith("https://it.tradingview.com/")


def test_cache_file_sanitizes_and_blocks_path_traversal(tmp_path: Path):
    from app.etf_scouting.config import DataConfig

    provider = ETFScoutingDataProvider(DataConfig(), cache_dir=tmp_path)
    safe = provider._cache_file("^GSPC")
    assert safe.parent == tmp_path.resolve()
    assert safe.name == "GSPC.json"

    slash = provider._cache_file("BRK/B")
    assert slash.parent == tmp_path.resolve()
    assert slash.name == "BRK_B.json"

    with pytest.raises(ValueError, match="non valido"):
        provider._cache_file("../../etc/passwd")


def test_gbx_pence_currency_conversion(monkeypatch):
    from app.etf_scouting import data_provider

    monkeypatch.setattr(data_provider, "_load_ecb_history", lambda _: {
        date(2026, 11, 30): {"GBP": 1.20},
    })
    assert math.isclose(data_provider._to_eur_rate("GBP", date(2026, 11, 30)), 1.20, rel_tol=1e-9)
    assert math.isclose(data_provider._to_eur_rate("GBp", date(2026, 11, 30)), 0.0120, rel_tol=1e-9)
    assert math.isclose(data_provider._to_eur_rate("GBX", date(2026, 11, 30)), 0.0120, rel_tol=1e-9)


def test_basket_observed_mode_and_relaxed_fallback():
    start = date(2020, 1, 2)
    etfs = [
        _make_meta("OBS1", sector_weights={"S1": 1.0}, top_holdings={"H1": 0.2}),
        _make_meta("OBS2", sector_weights={"S2": 1.0}, top_holdings={"H2": 0.2}),
        _make_meta("OBS3", sector_weights={"S3": 1.0}, top_holdings={"H3": 0.2}),
        _make_meta("OBS4", sector_weights={"S4": 1.0}, top_holdings={"H4": 0.2}),
    ]
    series_map = {}
    for idx, etf in enumerate(etfs):
        pts = []
        price = 100.0
        for k in range(2000):
            d = start + timedelta(days=k)
            if d.weekday() >= 5:
                continue
            price *= 1.0 + 0.0003 + 0.005 * math.sin((idx + 1) * k * 0.17 + idx * 1.1)
            pts.append(PricePoint(obs_date=d, adj_close_eur=price, raw_close_eur=price))
        series_map[etf.isin] = ETFMarketSeries(
            isin=etf.isin, source="synthetic", ticker_used=etf.isin, exchange_used="Xetra",
            original_currency="EUR", converted_to_eur=False, fx_source=None,
            fetched_at="2026-11-30T00:00:00+00:00", points=pts, confidence="alta",
        )
    g1 = {e.isin: evaluate_gate1(e, series_map[e.isin], Gate1Config(), as_of=series_map[e.isin].end_date) for e in etfs}
    g2 = evaluate_gate2_universe(etfs, series_map, g1, Gate2Config())

    observed = build_diversified_basket(
        etfs, series_map, g1, g2,
        BasketConfig(min_etfs=4, max_etfs=4, holdings_overlap_mode="observed"),
        Gate2Config(),
    )
    assert observed.constraints_satisfied is True
    assert len(observed.selected_isins) == 4
    assert any("copertura parziale" in w for w in observed.constraint_warnings)

    # Con vincolo di settore impossibile ma allow_relaxed_fallback=True, seleziona comunque il compromesso
    etfs[0].sector_weights = {"S1": 1.0}
    etfs[1].sector_weights = {"S1": 1.0}
    relaxed = build_diversified_basket(
        etfs, series_map, g1, g2,
        BasketConfig(min_etfs=4, max_etfs=4, max_sector_overlap=0.1, holdings_overlap_mode="observed", allow_relaxed_fallback=True),
        Gate2Config(),
    )
    assert relaxed.constraints_satisfied is False
    assert len(relaxed.selected_isins) == 4
    assert any("miglior compromesso" in w for w in relaxed.constraint_warnings)


def test_italian_tax_pro_rata_stamp_duty_and_loss_offset_flag():
    d0, d1 = date(2025, 1, 2), date(2025, 1, 11)  # 10 giorni -> pro-rata ~10/365
    etf_win = _make_meta("WIN2", income_policy="acc")
    etf_lose = _make_meta("LOSE2", income_policy="acc")
    s_win = ETFMarketSeries(
        isin="WIN2", source="syn", ticker_used="WIN2", exchange_used="Xetra",
        original_currency="EUR", converted_to_eur=False, fx_source=None, fetched_at="",
        points=[PricePoint(d0, 100.0, 100.0), PricePoint(d1, 200.0, 200.0)],
    )
    s_lose = ETFMarketSeries(
        isin="LOSE2", source="syn", ticker_used="LOSE2", exchange_used="Xetra",
        original_currency="EUR", converted_to_eur=False, fx_source=None, fetched_at="",
        points=[PricePoint(d0, 100.0, 100.0), PricePoint(d1, 50.0, 50.0)],
    )
    sim_offset = simulate_italian_tax(
        ["WIN2", "LOSE2"],
        {"WIN2": etf_win, "LOSE2": etf_lose},
        {"WIN2": s_win, "LOSE2": s_lose},
        100000.0,
        TaxItalyConfig(stamp_duty_rate=0.002, allow_etf_loss_offset=True),
        rebalance_annual=False,
    )
    # Bollo pro-rata su 10 giorni su 125.000 € (~6,85 €), molto minore di 250 € pieni
    assert Decimal("5.00") < sim_offset.total_stamp_duty_eur < Decimal("10.00")
    # Con compensazione attiva: plusvalenza netta ~25k -> tassa latente ~6.500 € (non 13.000 €)
    assert Decimal("6400.00") < sim_offset.final_latent_tax_eur < Decimal("6600.00")


def test_cli_sort_key_handles_strings_and_none():
    from app.etf_scouting.cli import _ASCENDING_SORT_FIELDS, _sort_key

    rows = [
        {"isin": "IE00B", "ter_pct": None, "gate2": {"final_score": 0.1}},
        {"isin": "IE00A", "ter_pct": 0.2, "gate2": {"final_score": None}},
        {"isin": "IE00C", "ter_pct": 0.1, "gate2": {"final_score": 0.2}},
    ]
    rows_by_isin = sorted(rows, key=lambda r: _sort_key(r, "isin", ascending=True))
    assert [r["isin"] for r in rows_by_isin] == ["IE00A", "IE00B", "IE00C"]

    rows_by_ter = sorted(rows, key=lambda r: _sort_key(r, "ter_pct", ascending="ter_pct" in _ASCENDING_SORT_FIELDS))
    assert [r["isin"] for r in rows_by_ter] == ["IE00C", "IE00A", "IE00B"]

    rows_by_score = sorted(rows, key=lambda r: _sort_key(r, "final_score", ascending=False), reverse=True)
    assert [r["isin"] for r in rows_by_score] == ["IE00C", "IE00B", "IE00A"]


def test_tax_efficiency_classification_and_ui_tooltips():
    from app.etf_scouting.pipeline import _classify_tax_efficiency

    # Alta (verde): accumulazione + Irlanda su USA/Mondo, oppure accumulazione Europa
    assert _classify_tax_efficiency(_make_meta("T1", income_policy="acc", area="USA", domicile="Ireland"))["tier"] == "high"
    assert _classify_tax_efficiency(_make_meta("T2", income_policy="acc", area="Europa", domicile="Luxembourg"))["tier"] == "high"
    assert _classify_tax_efficiency(_make_meta("T3", income_policy="acc", area="USA", domicile="Luxembourg", replication="synthetic"))["tier"] == "high"

    # Media (giallo): accumulazione sub-ottimale su USA/Mondo oppure distribuzione con domicilio efficiente
    assert _classify_tax_efficiency(_make_meta("T4", income_policy="acc", area="Mondo", domicile="Luxembourg", replication="physical"))["tier"] == "medium"
    assert _classify_tax_efficiency(_make_meta("T5", income_policy="dist", area="USA", domicile="Ireland"))["tier"] == "medium"
    assert _classify_tax_efficiency(_make_meta("T6", income_policy="dist", area="Europa", domicile="Germany"))["tier"] == "medium"

    # Bassa (rosso): distribuzione + domicilio sub-ottimale su USA/Mondo a replica fisica
    assert _classify_tax_efficiency(_make_meta("T7", income_policy="dist", area="Mondo", domicile="Luxembourg", replication="physical"))["tier"] == "low"

    # Non classificabile: politica proventi unknown
    assert _classify_tax_efficiency(_make_meta("T8", income_policy="unknown"))["tier"] == "unknown"

    client = TestClient(app)
    html = client.get("/etf-scouting").text
    assert 'id="colTooltip"' in html
    assert "data-tip=" in html
    assert "tr.tax-eff-high" in html and "tr.tax-eff-medium" in html and "tr.tax-eff-low" in html
    assert 'name="annual_return_pct"' in html
    assert 'name="inflation_pct"' in html
    assert 'name="shock_pct"' in html
    assert 'name="annual_yield_pct"' not in html
    assert 'name="payouts_per_year"' not in html


def test_pac_plan_auto_derives_5y_return_and_skips_shock_by_default():
    from app.etf_scouting.pac import load_pac_pairs
    from app.etf_scouting.pac_plan import PlanRequest, evaluate_plan

    group = "vanguard-ftse-all-world-xetra"
    acc, dist = load_pac_pairs()[group]
    exp_series = _make_exp_series(acc.isin, date(2020, 1, 2), 365 * 5 + 15, annual_growth=0.08)
    exp_series.ticker_used = acc.yahoo_tickers[0]
    exp_series.exchange_used = "GER"

    request = PlanRequest(
        group=group, amount_eur=200, months=24, commission_eur=0, spread_bps=0,
        gain_tax_pct=0, annual_levy_pct=0, distribution_tax_pct=0,
        fractional=True, target_eur=4500, max_loss_eur=500,
    )
    report = evaluate_plan((acc,), {acc.isin: exp_series}, request, date(2025, 1, 20))
    assert math.isclose(report["annual_return_pct"], 8.0, abs_tol=0.05)
    assert "5 anni" in report["annual_return_source"]
    assert report["has_dist"] is False
    assert report["annual_yield_pct"] == 0.0
    assert report["shock_pct"] == 0.0
    acc_100 = next(c for c in report["comparisons"] if c["allocation_pct"] == 100 and c["policy"] == "acc")
    assert set(acc_100["scenarios"].keys()) == {"base"}
    assert acc_100["scenarios"]["base"]["available_eur"] > 4800.0

    # Verifica derivazione automatica di yield e frequenza stacchi per ETF dist
    dist_divs = [
        DividendEvent(ex_date=date(yr, m, 15), amount_eur=1.0)
        for yr in range(2020, 2025)
        for m in (3, 6, 9, 12)
    ]
    dist_series = _make_exp_series(dist.isin, date(2020, 1, 2), 365 * 5 + 15, annual_growth=0.0, dividends=dist_divs)
    dist_series.ticker_used = dist.yahoo_tickers[0]
    dist_series.exchange_used = "GER"
    dist_report = evaluate_plan((dist,), {dist.isin: dist_series}, request, date(2025, 1, 20))
    assert dist_report["has_dist"] is True
    assert dist_report["payouts_per_year"] == 4
    assert math.isclose(dist_report["annual_yield_pct"], 4.0, abs_tol=0.15)


def test_pac_history_and_plan_manual_comparisons():
    from app.etf_scouting.pac import PacRequest, simulate_pac_comparison
    from app.etf_scouting.pac_plan import PlanRequest, evaluate_plan_comparison

    comp_etf = _make_meta("COMP01", income_policy="acc", yahoo_tickers=["COMP.DE"])
    comp_series = _make_exp_series("COMP01", date(2020, 1, 2), 365 * 5 + 15, annual_growth=0.10)
    comp_series.ticker_used = "COMP.DE"
    comp_series.exchange_used = "GER"

    # 1. Confronto storico sulla stessa finestra
    pac_req = PacRequest(
        group="vanguard-ftse-all-world-xetra", amount_eur=100, months=12,
        commission_eur=0, spread_bps=0, gain_tax_pct=0, annual_levy_pct=0,
        distribution_tax_pct=0, fractional=True, compare_tickers=["COMP.DE"],
    )
    hist_comp = simulate_pac_comparison(
        comp_etf, comp_series, pac_req, date(2024, 1, 2), date(2024, 12, 30), input_token="COMP.DE",
    )
    assert "error" not in hist_comp
    assert hist_comp["income_policy"] == "acc"
    assert hist_comp["policy_inferred"] is False
    assert hist_comp["scenarios"]["acc"]["paid_in_eur"] == 1200.0
    assert hist_comp["scenarios"]["acc"]["total_net_eur"] > 1200.0

    # Storico insufficiente per la finestra -> errore esplicito senza crash
    short_comp = simulate_pac_comparison(
        comp_etf, comp_series, pac_req, date(2018, 1, 2), date(2024, 12, 30), input_token="COMP.DE",
    )
    assert "error" in short_comp

    # 2. Confronto proiezione futura
    plan_req = PlanRequest(
        group="vanguard-ftse-all-world-xetra", amount_eur=200, months=24,
        commission_eur=0, spread_bps=0, gain_tax_pct=0, annual_levy_pct=0,
        distribution_tax_pct=0, fractional=True, target_eur=4500, max_loss_eur=500,
        compare_tickers=["COMP.DE"],
    )
    plan_comp = evaluate_plan_comparison(comp_etf, comp_series, plan_req, date(2025, 1, 20), input_token="COMP.DE")
    assert "error" not in plan_comp
    assert math.isclose(plan_comp["annual_return_pct"], 10.0, abs_tol=0.05)
    assert plan_comp["allocations"]["100"]["acc"]["available_eur"] > 4900.0

    # Verifica presenza controlli UI di confronto
    html = TestClient(app).get("/etf-scouting").text
    assert 'id="pacCompareInput"' in html
    assert 'id="pacManualChips"' in html
    assert 'id="pacPlanCompareWrap"' in html


def test_italian_tax_aligns_dividends_to_common_dates_and_respects_no_reinvest():
    # ETF A stacca dividendo il 2025-06-02 (giorno assente dal calendario di ETF B per festività locale)
    d0, d_div, d_next, d_y2 = date(2025, 1, 2), date(2025, 6, 2), date(2025, 6, 3), date(2026, 1, 2)
    etf_a = _make_meta("DIVA", income_policy="dist")
    etf_b = _make_meta("ACCB", income_policy="acc")
    s_a = ETFMarketSeries(
        isin="DIVA", source="syn", ticker_used="DIVA", exchange_used="Xetra",
        original_currency="EUR", converted_to_eur=False, fx_source=None, fetched_at="",
        points=[
            PricePoint(d0, 100.0, 100.0),
            PricePoint(d_div, 110.0, 100.0),
            PricePoint(d_next, 110.0, 100.0),
            PricePoint(d_y2, 110.0, 100.0),
        ],
        dividends=[DividendEvent(ex_date=d_div, amount_eur=10.0)],
    )
    s_b = ETFMarketSeries(
        isin="ACCB", source="syn", ticker_used="ACCB", exchange_used="Borsa Italiana",
        original_currency="EUR", converted_to_eur=False, fx_source=None, fetched_at="",
        points=[
            PricePoint(d0, 100.0, 100.0),
            # d_div mancante!
            PricePoint(d_next, 100.0, 100.0),
            PricePoint(d_y2, 100.0, 100.0),
        ],
    )
    sim = simulate_italian_tax(
        ["DIVA", "ACCB"],
        {"DIVA": etf_a, "ACCB": etf_b},
        {"DIVA": s_a, "ACCB": s_b},
        100000.0,
        TaxItalyConfig(stamp_duty_rate=0.0, reinvest_net_distributions=False),
        rebalance_annual=True,
    )
    # Il dividendo su d_div è stato riallineato a d_next (seduta comune) e tassato al 26%
    assert sim.total_distribution_tax_eur > Decimal("0")
    # Con reinvest_net_distributions=False il ribilanciamento 2026 non deve reinvestire la cassa dividendi:
    # il PMC complessivo resta invariato a 100.000 € (nessun aumento di PMC da reinvestimento proventi)
    assert sim.annual_summary[-1].to_dict()["cost_basis_eur"] == 100000.0
    assert sim.total_tax_drag_eur == sim.final_gross_eur - sim.final_net_liquidable_eur


def test_gate2_negative_score_penalty_continuity_and_basket_bounds():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        BasketConfig(min_etfs=5, max_etfs=4)

    # Verifica che la penalità di stabilità sia continua attorno a 0 (moltiplicativa anche per score < 0)
    etfs = [_make_meta("NEG1"), _make_meta("NEG2")]
    series_map = {
        "NEG1": _make_exp_series("NEG1", date(2020, 1, 2), 365 * 6, annual_growth=-0.001),
        "NEG2": _make_exp_series("NEG2", date(2020, 1, 2), 365 * 6, annual_growth=-0.05),
    }
    g1 = {e.isin: evaluate_gate1(e, series_map[e.isin], Gate1Config(), as_of=series_map[e.isin].end_date) for e in etfs}
    g2 = evaluate_gate2_universe(etfs, series_map, g1, Gate2Config(domicile_preference_tiebreak=0.0))
    m1 = g2["NEG1"]
    assert m1.primary_score is not None and m1.final_score is not None
    # Non deve subire un salto additivo (es. -0.05): resta proporzionale al primary_score
    assert abs(m1.final_score - m1.primary_score) < 0.001

    # Con len(pool) < min_etfs e allow_relaxed_fallback=True, propone comunque il compromesso disponibile
    basket = build_diversified_basket(
        etfs,
        series_map,
        g1,
        g2,
        BasketConfig(min_etfs=4, max_etfs=5, holdings_overlap_mode="observed", allow_relaxed_fallback=True),
        Gate2Config(),
    )
    assert basket.constraints_satisfied is False
    assert len(basket.selected_isins) == 2


def test_manual_endpoint_cap_and_cli_gate1_sort_and_pac_plan_shock():
    from app.etf_scouting.cli import _sort_key, export_ranking_csv
    from app.etf_scouting.pac_plan import PlanRequest, evaluate_plan_comparison

    # 1. Cap > 30 ticker sull'endpoint manuale
    client = TestClient(app)
    too_many = ",".join(f"T{i:02d}" for i in range(35))
    r = client.get("/api/etf-scouting/manual", params={"tickers": too_many})
    assert r.status_code == 422

    # 2. _sort_key risolve campi gate1 e CSV include ticker/sector_label/tax_efficiency
    sample_rows = [
        {
            "rank": 1, "ticker": "AAA", "isin": "IE00AAA", "name": "ETF A", "area": "USA",
            "sector_label": "Tecnologia", "strategy": "dividend", "income_policy": "acc",
            "domicile": "Ireland", "tax_efficiency": {"label": "Alta"}, "ter_pct": 0.2,
            "aum_eur_m": 500.0, "in_basket": True, "quality_flags": [],
            "gate1": {"status": "eligible", "history_years": 6.0},
            "gate2": {
                "cagr_reg": 0.08, "r_squared": 0.95, "primary_score": 0.076, "final_score": 0.075,
                "calmar": 0.5, "sharpe": 0.8, "sortino": 1.1, "volatility": 0.14,
                "max_drawdown": -0.16, "ulcer_index": 0.04, "returns_by_horizon": {"1Y": 0.1, "3Y": 0.08, "5Y": 0.08},
                "rank_instability": 0.05, "tracking_difference_pct": 0.1,
            },
            "market_data": {"source": "syn", "confidence": "alta"},
        },
        {
            "rank": 2, "ticker": "BBB", "isin": "IE00BBB", "name": "ETF B", "area": "Europa",
            "sector_label": "Finanziari", "strategy": "dividend", "income_policy": "dist",
            "domicile": "Germany", "tax_efficiency": {"label": "Media"}, "ter_pct": 0.3,
            "aum_eur_m": 300.0, "in_basket": False, "quality_flags": [],
            "gate1": {"status": "excluded", "history_years": 2.0},
            "gate2": {
                "cagr_reg": None, "r_squared": None, "primary_score": None, "final_score": None,
                "calmar": None, "sharpe": None, "sortino": None, "volatility": None,
                "max_drawdown": None, "ulcer_index": None, "returns_by_horizon": {},
                "rank_instability": None, "tracking_difference_pct": None,
            },
            "market_data": {"source": "syn", "confidence": "bassa"},
        },
    ]
    by_hist = sorted(sample_rows, key=lambda row: _sort_key(row, "history_years", ascending=False), reverse=True)
    assert [row["isin"] for row in by_hist] == ["IE00AAA", "IE00BBB"]
    csv_text = export_ranking_csv({"ranking": sample_rows})
    header = csv_text.splitlines()[0].split(",")
    assert "ticker" in header and "sector_label" in header and "tax_efficiency" in header

    # 3. evaluate_plan_comparison rispetta shock_pct > 0
    comp_etf = _make_meta("SHOCK1", income_policy="acc", yahoo_tickers=["SHOCK1.DE"])
    comp_series = _make_exp_series("SHOCK1", date(2020, 1, 2), 365 * 5 + 15, annual_growth=0.0)
    comp_series.ticker_used = "SHOCK1.DE"
    comp_series.exchange_used = "GER"
    plan_req = PlanRequest(
        group="vanguard-ftse-all-world-xetra", amount_eur=100, months=12,
        commission_eur=0, spread_bps=0, gain_tax_pct=0, annual_levy_pct=0,
        distribution_tax_pct=0, annual_return_pct=0, annual_yield_pct=0,
        shock_pct=25, fractional=True, target_eur=1100, max_loss_eur=100,
    )
    res = evaluate_plan_comparison(comp_etf, comp_series, plan_req, date(2025, 1, 20), input_token="SHOCK1.DE")
    assert res["allocations"]["100"]["acc"]["loss_eur"] == 300.0
    assert res["allocations"]["100"]["acc"]["meets_limits"] is False


def test_xtrackers_units_identity_and_fee():
    from app.etf_scouting.xtrackers import parse_header

    isin = "IE00003M6Z62"
    assets = {"key": "Total AUM of fund", "date": "As of 23/12/2026", "value": "30.96 B USD"}
    header = {"identifier": [{"key": "ISIN", "value": isin}],
              "tableValues": [assets, {"key": "All-in-fee (TER)", "value": "0.12%"}]}
    assert parse_header(header, isin) == {
        "isin": isin, "date": "2026-12-23", "ter": 0.12, "fund_currency": "USD", "fund_aum": 30960000000,
    }
    assets["value"] = "501,077.82 EUR"
    assert parse_header(header, isin)["fund_aum"] == 501077.82
    assets["value"] = "3 T EUR"
    assert "fund_aum" not in parse_header(header, isin)
    with pytest.raises(ValueError):
        parse_header(header, "IE00BJ0KDQ92")


def test_xtrackers_only_fills_remaining_fields(monkeypatch, tmp_path):
    from app.etf_scouting import fund_metadata

    today = datetime.now(timezone.utc).date()
    target = _make_meta("IE00003M6Z62", aum_eur_m=None, ter_pct=0.11)
    row = {"isin": target.isin, "ter": 0.05, "date": today.isoformat(), "downloaded": today.isoformat(),
           "fund_currency": "EUR", "fund_aum": 40690000}
    monkeypatch.setattr(fund_metadata, "_read_feed", lambda key, *_: ({} if key == "ishares" else [], today, key))
    monkeypatch.setattr(fund_metadata, "read_profiles", lambda *_: ([], today, 0))
    monkeypatch.setattr(fund_metadata, "read_xtrackers", lambda *_: ([row], today, "offline"))
    [result], notes = fund_metadata.enrich_financial_metadata([target], cache_dir=tmp_path)
    assert result.aum_eur_m == 40.69 and result.ter_pct == 0.11
    assert result.financial_metadata["aum_eur_m"]["source"] == "Xtrackers"
    assert "+1 ISIN completi" in notes[-1]
    row["date"] = (today - timedelta(days=36)).isoformat()
    assert fund_metadata.enrich_financial_metadata([target], cache_dir=tmp_path)[0] == [target]


def test_finect_matches_class_and_uses_ongoing_costs_only_as_fallback():
    import json
    from app.etf_scouting.finect import parse_finect

    isin = "LU1615090864"
    fees = {"ogc": {"type": "OGC", "value": 0.31, "unit": "PERCENT"}}
    fund = {"isin": isin, "class": {"id": "a"}, "totalNetAsset": 73000000,
            "currency": {"code": "USD"}, "lastQuote": {"datetime": "2026-12-23T00:00:00Z"},
            "classes": [{"isin": isin, "id": "b", "fees": {}}, {"isin": isin, "id": "a", "fees": fees, "classTotalNetAsset": 52000000}]}

    def profile():
        return "window.INITIAL_STATE=" + json.dumps(json.dumps({"fund": {"fund": {"model": fund}}}))

    result = parse_finect(profile(), isin)
    assert result["kind"] == "OGC"
    assert result["fund_currency"] == result["class_currency"] == "EUR"
    assert result["class_aum"] == 52000000
    fees["ter"] = {"type": "TER", "value": 0.30, "unit": "PERCENT"}
    assert parse_finect(profile(), isin)["ter"] == 0.30
    with pytest.raises(ValueError):
        parse_finect(profile(), "IE00003M6Z62")
    fund["classes"][1]["isin"] = "IE00003M6Z62"
    with pytest.raises(ValueError):
        parse_finect(profile(), isin)


def test_onvista_eur_volume_and_ongoing_costs():
    import json
    from app.etf_scouting.onvista import parse_onvista

    isin = "LU1615090864"
    snapshot = {"instrument": {"isin": isin}, "fundsBaseData": {
        "volumeFundEuro": 74865144, "volumeFund": 88000000, "dateVolume": "2026-12-22T00:00:00Z",
        "ongoingCharges": 0.44999998807907104}}
    html = '<script id="__NEXT_DATA__" type="application/json">' + json.dumps(
        {"props": {"pageProps": {"data": {"snapshot": snapshot}}}})
    row = parse_onvista(html, isin)
    assert row["fund_aum"] == 74865144 and row["ter"] == 0.45
    with pytest.raises(ValueError):
        parse_onvista(html, "IE00003M6Z62")


def test_profiles_fill_only_residual_fields_and_report_sources(monkeypatch, tmp_path):
    from app.etf_scouting import fund_metadata

    today = datetime.now(timezone.utc).date()
    target = _make_meta("LU1615090864", aum_eur_m=None, ter_pct=None)
    row = {"isin": target.isin, "date": today.isoformat(), "downloaded": today.isoformat(),
           "fund_currency": "EUR", "fund_aum": None, "ter": 0.3, "kind": "TER"}
    monkeypatch.setattr(fund_metadata, "_read_feed", lambda key, *_: ({} if key == "ishares" else [], today, key))
    monkeypatch.setattr(fund_metadata, "read_xtrackers", lambda *_: ([], today, "offline"))

    def read(missing, folder, refresh, site):
        assert missing == {target.isin}
        if site == fund_metadata.FINECT:
            return [row], today, 0
        return [{**row, "fund_aum": 74865144, "ter": 0.31, "kind": "OGC"}], today, 0

    monkeypatch.setattr(fund_metadata, "read_profiles", read)
    [result], notes = fund_metadata.enrich_financial_metadata([target], cache_dir=tmp_path)
    assert result.aum_eur_m == 74.865144 and result.ter_pct == 0.3
    assert result.financial_metadata["aum_eur_m"]["source"] == "Onvista"
    assert result.financial_metadata["ter_pct"]["source"] == "Finect"
    assert "+1 ISIN completi" in notes[-1]


def test_xetra_next_session_available_only_for_live_scouting(monkeypatch):
    from app.etf_scouting import universe_loader, gate1
    from app.etf_scouting.config import Gate1Config

    today = date.today()
    future = today + timedelta(days=2)
    csv = (f"Date Last Update:;{future:%d.%m.%Y}\n"
           "Product Status;Instrument Type;ISIN;Instrument;Currency;Mnemonic\n"
           "Active;ETF;IE0000000001;Example UCITS ETF;EUR;TEST\n")
    monkeypatch.setattr(universe_loader, "_download_xetra_csv", lambda **kwargs: (csv, "cache"))
    monkeypatch.setattr(universe_loader, "load_etf_universe", lambda *_: ([], "test"))
    [item], _, notes = universe_loader.load_full_ucits_universe()
    assert item.as_of == today.isoformat() and not item.issuer_verified
    assert any(future.isoformat() in note for note in notes)
    result = gate1.evaluate_gate1(item, None, Gate1Config(), prefilter=True)
    assert result.hard_fail_reasons
    assert not result.eligible
    for cutoff in (today - timedelta(days=1), today):
        assert universe_loader.load_full_ucits_universe(as_of=cutoff)[0] == []
    [dated], _, _ = universe_loader.load_full_ucits_universe(as_of=future)
    assert dated.as_of == future.isoformat()


def test_xetra_profiles_require_exact_isin_policy_and_replication():
    from app.etf_scouting.profiles import reconcile

    etf = _make_meta("IE000IMGE5W5", issuer_verified=False, income_policy="unknown", replication="unknown")
    observed = datetime.now(timezone.utc).isoformat()
    details = {"officialName": "Franklin European Quality Dividend UCITS ETF - EUR ACC",
               "fundsTypeCapitalisation": {"name": "Thesaurierend"},
               "fundsTypeReplication": {"name": "sampling"}, "etfType": {"name": "Aktien"},
               "fundsInvestmentRegion": {"name": "Europa"}, "nameInvestmentFocus": "Aktien Dividendenstrategie"}
    record = {"isin": etf.isin, "details": details, "base": {"nameCountry": "Irland"}, "downloaded": observed}
    identity = {"isin": etf.isin, "name": "Franklin European Quality Dividend UCITS ETF EUR Accumulation",
                "manager": "Franklin Templeton", "downloaded": observed}
    verified = reconcile(etf, record, identity)
    assert verified.profile_verified and not verified.issuer_verified
    assert (verified.income_policy, verified.replication, verified.strategy) == ("acc", "physical", "dividend")
    assert verified.isin in verified.financial_metadata["profile"]["second_url"]
    assert reconcile(etf, record, {**identity, "isin": "IE000MRIQ479"}) == etf
    assert reconcile(etf, record, {**identity, "name": "Franklin Dividend Dist"}) == etf
    assert reconcile(etf, record, {**identity, "name": "Franklin Dividend"}) == etf
    details["fundsTypeReplication"] = {}
    assert reconcile(etf, record, identity) == etf


def test_active_class_exact_isin_and_policy_conflicts():
    from app.etf_scouting.profiles import reconcile

    etf = _make_meta("IE000IMGE5W5", issuer_verified=False)
    stamp = datetime.now(timezone.utc).isoformat()
    details = {"officialName": "Example Equity UCITS ETF - EUR ACC",
               "fundsTypeCapitalisation": {"name": "Thesaurierend"},
               "fundsTypeReplication": {"name": "aktiv gemanagt"}, "etfType": {"name": "Aktien"},
               "fundsInvestmentRegion": {"name": "Nordamerika"}, "nameInvestmentFocus": "Aktien"}
    record = {"isin": etf.isin, "details": details, "base": {"nameCountry": "Irland"}, "downloaded": stamp}
    identity = {"isin": etf.isin, "name": "Example Equity UCITS ETF", "date": stamp[:10],
                "manager": "Example", "downloaded": stamp}
    checked = reconcile(etf, record, identity)
    assert checked.profile_verified and checked.replication == "active" and checked.area != "USA"
    assert "Proventi da Onvista" in checked.financial_metadata["profile"]["note"]
    details["nameInvestmentFocus"] = 'Aktien USA "Mid/Small Caps"'
    assert reconcile(etf, record, identity).area == "USA"
    for suffix in (" Inc", " Dist", " Dis"):
        assert reconcile(etf, record, dict(identity, name=identity["name"] + suffix)) == etf
    details["officialName"] = "Example Equity UCITS ETF"
    assert reconcile(etf, record, identity) == etf


@pytest.mark.parametrize("isin,name,expected", [
    ("DE000ETF9033", "AMUNDI DivDAX II UCITS ETF", "dividend"),
    ("IE00082MOBL9", "Global X European SuperDividend UCITS ETF", "dividend"),
    ("IE00BD6GCF16", "First Trust US Equity Income UCITS ETF", "dividend"),
    ("IE00BYSX4846", "Fidelity Emerging Markets Quality Income UCITS ETF", "dividend"),
    ("IE00BYSX4846", "Other Equity Income UCITS ETF", "broad_market"),
    ("IE000FJJZA01", "S&P 500 Quality Aristocrats UCITS ETF", "broad_market"),
    ("IE000WX7BVB0", "JPMorgan Global Equity Premium Income Active UCITS ETF", "option_income"),
    ("IE000EB0LQO5", "iShares World Equity High Income Active UCITS ETF", "option_income"),
    ("IE00BGDPWV87", "iShares Asia Property Yield UCITS ETF", "dividend"),
])
def test_equity_strategy_is_not_inferred_from_income_alone(isin, name, expected):
    from app.etf_scouting.profiles import _strategy
    assert _strategy(isin, "equity", name, "", False)[0] == expected
    assert _strategy(isin, "bond", name, "", False)[0] == "bond"


def test_justetf_only_same_ucits_share_class():
    from app.etf_scouting.justetf import parse
    from app.etf_scouting.profiles import reconcile_justetf

    etf = _make_meta("IE000IMGE5W5", issuer_verified=False)
    page = f'<span data-testid="etf-profile-header_isin-value">{etf.isin}</span>'
    page += '<h1 data-testid="etf-profile-header_etf-name">Example UCITS ETF Acc</h1>'
    for label in ["Legal structure ETF", "UCITS compliance Yes", "Distribution policy Accumulating",
                  "Fund domicile Ireland", "Investment focus Equity, World, Dividend",
                  "Fund Provider Example", "Replication Physical ( Sampling )"]:
        page += f"<tr><td>{label}</td></tr>"
    with pytest.raises(ValueError):
        parse(page, "IE000MRIQ479")
    with pytest.raises(ValueError):
        parse(page.replace("Yes", "No"), etf.isin)
    stamp = datetime.now(timezone.utc).isoformat()
    facts = dict(parse(page, etf.isin), downloaded=stamp)
    identity = dict(isin=etf.isin, name="Example UCITS ETF Acc", downloaded=stamp)
    checked = reconcile_justetf(etf, facts, [identity])
    assert checked.profile_verified and checked.strategy == "dividend" and checked.replication == "physical"
    assert reconcile_justetf(etf, facts, []) == etf
    assert reconcile_justetf(etf, facts, [dict(identity, policy="dist")]) == etf


def test_explicit_scouting_date_never_uses_live_profiles(tmp_path):
    from app.etf_scouting.profiles import enrich_profiles

    original = [_make_meta("IE000IMGE5W5", issuer_verified=False)]
    assert enrich_profiles(original, as_of=date.today(), folder=tmp_path) == (original, [])
    assert not list(tmp_path.iterdir())


def test_xetra_primary_income_conflict_no_auto_approval(tmp_path, monkeypatch):
    import json
    from app.etf_scouting.profiles import enrich_profiles

    original = _make_meta("IE000IMGE5W5", issuer_verified=False)
    stamp = datetime.now(timezone.utc)
    details = {"officialName": "Franklin European Quality Dividend UCITS ETF EUR Acc",
               "fundsTypeCapitalisation": {"name": "Thesaurierend"},
               "fundsTypeReplication": {"name": "sampling"}, "etfType": {"name": "Aktien"},
               "fundsInvestmentRegion": {"name": "Europa"}, "nameInvestmentFocus": "Aktien Dividendenstrategie"}
    profile = {"isin": original.isin, "details": details, "base": {"nameCountry": "Irland"},
               "downloaded": stamp.isoformat()}
    secondary = {"isin": original.isin, "name": "Franklin European Quality Dividend UCITS ETF Acc",
                 "manager": "Franklin", "downloaded": stamp.isoformat()}
    for key, row in (("onvista_profiles", profile), ("finect_identity", secondary)):
        folder = tmp_path / key
        folder.mkdir()
        (folder / f"{original.isin}.json").write_text(json.dumps(row))
    [verified], _ = enrich_profiles([original], folder=tmp_path)
    assert verified.profile_verified
    assert not verified.issuer_verified
    assert not verified.pac_group
    assert enrich_profiles([replace(original, issuer_verified=True)], folder=tmp_path)[0][0].issuer_verified
    expired = (stamp - timedelta(days=8)).isoformat()
    (tmp_path / "finect_identity" / f"{original.isin}.json").write_text(json.dumps({**secondary, "downloaded": expired}))
    monkeypatch.setattr("app.etf_scouting.profiles.Thread.start", lambda self: self.run())
    monkeypatch.setattr("app.etf_scouting.profiles._download", lambda *_: (_ for _ in ()).throw(OSError("offline")))
    monkeypatch.setattr("app.etf_scouting.profiles.sleep", lambda *_: None)
    assert enrich_profiles([original], folder=tmp_path)[0] == [original]


def test_income_strategy_uses_exact_issuer_document_and_respects_policy():
    from app.etf_scouting.profiles import reconcile

    stamp = datetime.now(timezone.utc).isoformat()
    etf = _make_meta("IE00BYXVGY31", issuer_verified=False)
    details = {"officialName": "Fidelity US Quality Income UCITS ETF - USD ACC",
               "fundsTypeCapitalisation": {"name": "Thesaurierend"},
               "fundsTypeReplication": {"name": "sampling"}, "etfType": {"name": "Aktien"},
               "fundsInvestmentRegion": {"name": "Nordamerika"}, "nameInvestmentFocus": "Aktien USA"}
    profile = {"isin": etf.isin, "details": details, "base": {"nameCountry": "Irland"}, "downloaded": stamp}
    identity = {"isin": etf.isin, "name": "Fidelity US Quality Income UCITS ETF Acc",
                "manager": "FIL", "downloaded": stamp}
    matched = reconcile(etf, profile, identity)
    assert matched.profile_verified and matched.strategy == "dividend"
    assert etf.isin in matched.financial_metadata["profile"]["second_url"]
    assert matched.income_policy == "acc"
    assert reconcile(etf, profile, {**identity, "name": "Fidelity US Quality Income UCITS ETF Dist"}) == etf
    assert reconcile(etf, profile, {**identity, "isin": "IE00BYV1Y969"}) == etf
    details["fundsTypeCapitalisation"] = {}
    assert reconcile(etf, profile, identity) == etf


# --- 7. TEST FASE 1 + FASE 2 (LEVA/SHORT, TIER, FINESTRA COMUNE, WHITE LIST 12,5%, RANKING NETTO, PANIERE) ---


def test_gate1_excludes_leveraged_and_inverse_but_allows_short_duration_bonds():
    from app.etf_scouting.gate1 import classify_exposure_tier, estimate_white_list_pct

    long_series = _make_exp_series("BASE", date(2020, 1, 2), 365 * 6, 0.08)
    cfg = Gate1Config(strategy=None, require_eur_hedged_for_non_eurozone=False)

    lev_etf = _make_meta("FR0010468983", name="Amundi EURO STOXX 50 Daily (2x) Leveraged UCITS ETF Acc", strategy="broad_market")
    ev_lev = evaluate_gate1(lev_etf, long_series, cfg)
    assert ev_lev.status == "excluded"
    assert any("leva" in r for r in ev_lev.hard_fail_reasons)

    short_etf = _make_meta("LU0292106241", name="Xtrackers ShortDAX Daily Swap UCITS ETF - 1C EUR ACC", strategy="broad_market")
    ev_short = evaluate_gate1(short_etf, long_series, cfg)
    assert ev_short.status == "excluded"
    assert any("short/inverso" in r for r in ev_short.hard_fail_reasons)

    # Obbligazionario governativo Short Duration NON deve essere scambiato per Short/Inverso!
    bond_cfg = Gate1Config(asset_class="bond", strategy=None, require_eur_hedged_for_non_eurozone=False)
    short_dur_bond = _make_meta(
        "IE00B3FH7618",
        name="iShares Euro Government Bond 0-1yr Short Duration UCITS ETF Acc",
        asset_class="bond",
        strategy="bond",
        area="Europa",
    )
    ev_bond = evaluate_gate1(short_dur_bond, long_series, bond_cfg, as_of=long_series.end_date)
    assert ev_bond.status == "eligible"
    assert classify_exposure_tier(short_dur_bond) == "bond_gov"
    assert estimate_white_list_pct(short_dur_bond)[0] == 100.0


def test_gate2_common_evaluation_window_and_drawdown_penalty():
    # ETF A: 10 anni di storia con crollo nel 2020 (-30%) e crescita costante +10% negli ultimi 5 anni
    # ETF B: 5.5 anni di storia con stessa crescita costante +10% negli ultimi 5 anni
    # Su finestra comune 5Y entrambi devono avere CAGR e MaxDD allineati (nessun bias da storia più breve)
    s_b = _make_exp_series("ETFB", date(2021, 6, 1), int(365.25 * 5.5), annual_growth=0.10)
    pts_a: list[PricePoint] = []
    start_a = date(2016, 12, 1)
    end_d = s_b.points[-1].obs_date
    cur = start_a
    while cur <= end_d:
        if cur.weekday() < 5:
            if cur < date(2020, 4, 1):
                p = 100.0
            elif cur < date(2021, 6, 1):
                p = 70.0  # crollo pre-finestra 5Y
            else:
                t = (cur - date(2021, 6, 1)).days / 365.25
                p = 100.0 * ((1.10) ** t)
            pts_a.append(PricePoint(obs_date=cur, adj_close_eur=p, raw_close_eur=p))
        cur += timedelta(days=1)
    s_a = ETFMarketSeries(
        isin="ETFA", source="synthetic", ticker_used="ETFA", exchange_used="Xetra",
        original_currency="EUR", converted_to_eur=False, fx_source=None,
        fetched_at="2026-11-30T00:00:00+00:00", points=pts_a, confidence="alta",
    )
    etfs = [_make_meta("ETFA"), _make_meta("ETFB")]
    series_map = {"ETFA": s_a, "ETFB": s_b}
    g1 = {e.isin: evaluate_gate1(e, series_map[e.isin], Gate1Config(), as_of=series_map[e.isin].end_date) for e in etfs}
    g2 = evaluate_gate2_universe(etfs, series_map, g1, Gate2Config(evaluation_window_years=5, drawdown_penalty_weight=0.25))
    assert g2["ETFA"].evaluation_window_years == 5
    assert g2["ETFB"].evaluation_window_years == 5
    assert math.isclose(g2["ETFA"].cagr_reg or 0.0, g2["ETFB"].cagr_reg or 0.0, abs_tol=1e-3)
    assert math.isclose(g2["ETFA"].max_drawdown or 0.0, 0.0, abs_tol=1e-6)


def test_white_list_12_5_tax_rate_and_net_ranking_favors_acc_over_dist():
    from app.etf_scouting.pipeline import run_etf_scouting
    from app.etf_scouting.config import ScoutingConfig

    # 1. Confronto fiscale White List 12,5% (gov bond) vs 26% (equity) a parità di crescita +100%
    d0, d1 = date(2021, 1, 4), date(2026, 1, 2)
    s_gov = _make_exp_series("GOV1", d0, (d1 - d0).days, annual_growth=0.05)
    s_eq = _make_exp_series("EQ1", d0, (d1 - d0).days, annual_growth=0.05)
    etf_gov = _make_meta("GOV1", name="iShares Euro Government Bond 3-5yr UCITS ETF Acc", asset_class="bond", strategy="bond")
    etf_eq = _make_meta("EQ1", name="iShares Core MSCI World UCITS ETF Acc", asset_class="equity", strategy="broad_market")
    tx_cfg = TaxItalyConfig(stamp_duty_rate=0.0)
    sim_gov = simulate_italian_tax(["GOV1"], {"GOV1": etf_gov}, {"GOV1": s_gov}, 10000.0, tx_cfg, rebalance_annual=False)
    sim_eq = simulate_italian_tax(["EQ1"], {"EQ1": etf_eq}, {"EQ1": s_eq}, 10000.0, tx_cfg, rebalance_annual=False)
    assert sim_gov.final_net_liquidable_eur > sim_eq.final_net_liquidable_eur
    assert sim_gov.final_latent_tax_eur < sim_eq.final_latent_tax_eur

    # 2. A parità di serie total return lorda, nel ranking netto IT l'ETF Acc batte l'ETF Dist
    div_dates = [date(yr, 6, 15) for yr in range(2021, 2026)]
    divs = [DividendEvent(ex_date=dd, amount_eur=4.0) for dd in div_dates]
    s_acc = _make_exp_series("ACC1", d0, (d1 - d0).days, annual_growth=0.10)
    s_dist = _make_exp_series("DIST1", d0, (d1 - d0).days, annual_growth=0.10, dividends=divs)
    etf_acc = _make_meta("ACC1", income_policy="acc", strategy="dividend")
    etf_dist = _make_meta("DIST1", income_policy="dist", strategy="dividend")
    cfg = ScoutingConfig(
        reproducibility={"as_of_date": d1.isoformat()},
        gate1=Gate1Config(strategy="dividend", income_policy="both", require_eur_hedged_for_non_eurozone=False),
        gate2=Gate2Config(evaluation_window_years=5, rank_by_net_tax=True),
        basket=BasketConfig(min_etfs=1, max_etfs=2, missing_overlap_policy="proxy_fallback"),
        tax_italy=TaxItalyConfig(enabled=True),
    )
    rep = run_etf_scouting(config=cfg, universe_override=[etf_dist, etf_acc], series_override={"ACC1": s_acc, "DIST1": s_dist})
    assert rep["ranking"][0]["isin"] == "ACC1"
    assert rep["ranking"][0]["gate2"]["net_cagr_it"] > rep["ranking"][1]["gate2"]["net_cagr_it"]


def test_basket_proxy_fallback_succeeds_without_holdings_when_uncorrelated():
    start = date(2020, 1, 2)
    etfs = [
        _make_meta("PX1", area="USA", benchmark_name="Index A", sector_weights={}, top_holdings={}),
        _make_meta("PX2", area="Europa", benchmark_name="Index B", sector_weights={}, top_holdings={}),
        _make_meta("PX3", area="Mondo", benchmark_name="Index C", sector_weights={}, top_holdings={}),
        _make_meta("PX4", area="USA", benchmark_name="Index D", sector_weights={}, top_holdings={}),
    ]
    series_map: dict[str, ETFMarketSeries] = {}
    for idx, etf in enumerate(etfs):
        pts: list[PricePoint] = []
        price = 100.0
        for k in range(2000):
            d = start + timedelta(days=k)
            if d.weekday() >= 5:
                continue
            price *= 1.0 + 0.0003 + 0.005 * math.sin((idx + 1) * k * 0.19 + idx * 1.3)
            pts.append(PricePoint(obs_date=d, adj_close_eur=price, raw_close_eur=price))
        series_map[etf.isin] = ETFMarketSeries(
            isin=etf.isin, source="synthetic", ticker_used=etf.isin, exchange_used="Xetra",
            original_currency="EUR", converted_to_eur=False, fx_source=None,
            fetched_at="2026-11-30T00:00:00+00:00", points=pts, confidence="alta",
        )
    g1 = {e.isin: evaluate_gate1(e, series_map[e.isin], Gate1Config(), as_of=series_map[e.isin].end_date) for e in etfs}
    g2 = evaluate_gate2_universe(etfs, series_map, g1, Gate2Config())
    basket = build_diversified_basket(
        etfs, series_map, g1, g2,
        BasketConfig(min_etfs=4, max_etfs=4, max_pairwise_correlation=0.5, missing_overlap_policy="proxy_fallback"),
        Gate2Config(),
    )
    assert basket.constraints_satisfied is True
    assert len(basket.selected_isins) == 4
    assert any("correlazione giornaliera" in w for w in basket.constraint_warnings)


# --- 8. TEST FASE 3 + FASE 4 (PAC 30 ANNI, CAP PRUDENZIALE, INFLAZIONE, BOOTSTRAP, AUTO-PAIRS, BASKET PAC) ---


def test_pac_plan_30y_prudent_cap_inflation_and_bootstrap():
    from app.etf_scouting.pac import load_pac_pairs
    from app.etf_scouting.pac_plan import PlanRequest, evaluate_plan

    group = "vanguard-ftse-all-world-xetra"
    acc, _ = load_pac_pairs()[group]
    pts: list[PricePoint] = []
    start = date(2020, 1, 2)
    price = 100.0
    for k in range(365 * 5 + 20):
        d = start + timedelta(days=k)
        if d.weekday() >= 5:
            continue
        price *= 1.0 + 0.00075 + 0.004 * math.sin(k * 0.13)
        pts.append(PricePoint(obs_date=d, adj_close_eur=price, raw_close_eur=price))
    high_series = ETFMarketSeries(
        isin=acc.isin, source="synthetic", ticker_used=acc.yahoo_tickers[0], exchange_used="GER",
        original_currency="EUR", converted_to_eur=False, fx_source=None,
        fetched_at="2026-11-30T00:00:00+00:00", points=pts, confidence="alta",
    )
    request = PlanRequest(
        group=group, amount_eur=300, months=240,
        commission_eur=1, spread_bps=10, gain_tax_pct=26, annual_levy_pct=0.2,
        distribution_tax_pct=26, fractional=True, target_eur=100000, max_loss_eur=50000,
        prudent_return_cap_pct=Decimal("8.0"), inflation_pct=Decimal("2.0"), bootstrap_simulations=100,
    )
    report = evaluate_plan((acc,), {acc.isin: high_series}, request, date(2025, 1, 21))
    assert report["annual_return_pct"] == 8.0
    assert report["raw_historical_return_pct"] > 8.0
    assert "Cap prudenziale" in report["annual_return_source"]
    assert report["inflation_pct"] == 2.0
    acc_100 = next(c for c in report["comparisons"] if c["allocation_pct"] == 100 and c["policy"] == "acc")
    base = acc_100["scenarios"]["base"]
    assert base["available_real_eur"] < base["available_eur"]
    assert "100" in report["bootstrap"]
    bs = report["bootstrap"]["100"]
    assert bs["p10_net_eur"] <= bs["p50_net_eur"] <= bs["p90_net_eur"]
    assert bs["p50_real_eur"] < bs["p50_net_eur"]


def test_auto_discover_acc_dist_pairs_from_verified_xetra():
    from app.etf_scouting.pac import load_pac_pairs

    acc = _make_meta(
        "IE00AUTOACC1", name="Invesco FTSE All-World UCITS ETF Acc", issuer="Invesco",
        income_policy="acc", issuer_verified=False, profile_verified=True,
        yahoo_tickers=["FWIA.DE"], exchanges=["Xetra"],
    )
    dist = _make_meta(
        "IE00AUTODIS1", name="Invesco FTSE All-World UCITS ETF Dist", issuer="Invesco",
        income_policy="dist", issuer_verified=False, profile_verified=True,
        yahoo_tickers=["FWRA.DE"], exchanges=["Xetra"],
    )
    pairs = load_pac_pairs([acc, dist])
    assert any(pair == (acc, dist) for pair in pairs.values())


def test_basket_pac_cashflow_rebalance_saves_taxes_vs_annual_sell():
    from app.etf_scouting.pac_plan import BasketPacRequest, simulate_basket_pac

    s1 = _make_exp_series("BP1", date(2020, 1, 2), 365 * 5 + 15, annual_growth=0.10)
    s2 = _make_exp_series("BP2", date(2020, 1, 2), 365 * 5 + 15, annual_growth=0.04)
    e1 = _make_meta("BP1", name="Global Equity Acc", asset_class="equity", strategy="broad_market")
    e2 = _make_meta("BP2", name="Euro Government Bond 3-5yr Acc", asset_class="bond", strategy="bond")
    req = BasketPacRequest(
        isins=["BP1", "BP2"], initial_eur=Decimal("20000"), amount_eur=Decimal("500"),
        months=120, frequency_months=1, commission_eur=Decimal("1"), spread_bps=Decimal("10"),
        annual_levy_pct=Decimal("0.20"), inflation_pct=Decimal("2.0"), prudent_return_cap_pct=None,
    )
    res = simulate_basket_pac([e1, e2], {"BP1": s1, "BP2": s2}, req, date(2025, 1, 25))
    assert res["cashflow_rebalance"]["rebalance_tax_paid_eur"] == 0.0
    assert res["annual_sell_rebalance"]["rebalance_tax_paid_eur"] > 0.0
    assert res["rebalance_tax_saved_eur"] == res["annual_sell_rebalance"]["rebalance_tax_paid_eur"]
    assert res["cashflow_rebalance"]["final_real_eur"] < res["cashflow_rebalance"]["final_net_eur"]
    assert res["etfs"][1]["white_list_pct"] == 100.0
    assert res["etfs"][1]["effective_tax_rate_pct"] == 12.5


# --- 9. PROVE DI REGRESSIONE AUDIT CODEX (VOCI 06, 07, 09, 10, 17, 18, 19, 20, 21) ---


def test_basket_pac_dist_withholds_tax_and_differs_from_acc():
    from app.etf_scouting.pac_plan import BasketPacRequest, simulate_basket_pac

    d0 = date(2020, 1, 2)
    divs = [DividendEvent(ex_date=date(yr, m, 15), amount_eur=1.0) for yr in range(2020, 2025) for m in (3, 6, 9, 12)]
    s_base = _make_exp_series("BASEA", d0, 365 * 5 + 15, annual_growth=0.08)
    s_acc = _make_exp_series("ACCB", d0, 365 * 5 + 15, annual_growth=0.08)
    s_dist = _make_exp_series("DISTB", d0, 365 * 5 + 15, annual_growth=0.08, dividends=divs)
    e_base = _make_meta("BASEA", income_policy="acc")
    e_acc = _make_meta("ACCB", income_policy="acc")
    e_dist = _make_meta("DISTB", income_policy="dist")

    req_acc = BasketPacRequest(isins=["BASEA", "ACCB"], amount_eur=Decimal("400"), months=60, prudent_return_cap_pct=None)
    req_dist = BasketPacRequest(isins=["BASEA", "DISTB"], amount_eur=Decimal("400"), months=60, prudent_return_cap_pct=None)
    res_acc = simulate_basket_pac([e_base, e_acc], {"BASEA": s_base, "ACCB": s_acc}, req_acc, date(2025, 1, 21))
    res_dist = simulate_basket_pac([e_base, e_dist], {"BASEA": s_base, "DISTB": s_dist}, req_dist, date(2025, 1, 21))

    assert res_acc["cashflow_rebalance"]["distribution_tax_paid_eur"] == 0.0
    assert res_dist["cashflow_rebalance"]["distribution_tax_paid_eur"] > 0.0
    assert res_dist["cashflow_rebalance"]["final_net_eur"] < res_acc["cashflow_rebalance"]["final_net_eur"]

    # Classe dist senza dividendi storici -> errore esplicito
    s_dist_nodiv = _make_exp_series("DISTB", d0, 365 * 5 + 15, annual_growth=0.08, dividends=[])
    with pytest.raises(ValueError, match="Distribuzioni storiche non disponibili"):
        simulate_basket_pac([e_base, e_dist], {"BASEA": s_base, "DISTB": s_dist_nodiv}, req_dist, date(2025, 1, 21))


def test_price_acquisition_budget_deferred_flag_and_provisional_basket(tmp_path):
    from types import SimpleNamespace
    from app.etf_scouting.config import DataConfig, ScoutingConfig
    from app.etf_scouting.pipeline import run_etf_scouting

    end_d = date.today()
    start_d = end_d - timedelta(days=365 * 6)
    etfs = [_make_meta(f"DEF{i:02d}", yahoo_tickers=[f"DEF{i:02d}.DE"]) for i in range(3)]

    def fetch(etf, **kwargs):
        item = _make_exp_series(etf.isin, start_d, (end_d - start_d).days, 0.08)
        return replace(item, ticker_used=etf.yahoo_tickers[0], fetched_at=datetime.now(timezone.utc).isoformat())

    cfg = ScoutingConfig(
        data=DataConfig(primary_source="yahoo_finance", max_price_fetches_per_run=10, include_xetra_catalog=False, enrich_fund_metadata=False),
        gate1=Gate1Config(strategy="dividend"),
        basket=BasketConfig(min_etfs=1, max_etfs=3, missing_overlap_policy="proxy_fallback", allow_relaxed_fallback=True),
    )
    cfg.data.max_price_fetches_per_run = 10  # override sotto tramite monkeypatch
    provider = ETFScoutingDataProvider(cfg.data, cache_dir=tmp_path, yahoo_source=SimpleNamespace(fetch_series=fetch))
    orig_fetch = provider.fetch_universe_series

    def capped_fetch(universe, **kwargs):
        return orig_fetch(universe, **{**kwargs, "max_live_fetches": 2})

    provider.fetch_universe_series = capped_fetch  # type: ignore[method-assign]
    rep1 = run_etf_scouting(config=cfg, universe_override=etfs, provider=provider)
    assert rep1["summary"]["deferred_price_count"] == 1
    assert rep1["summary"]["basket_provisional"] is True
    def_row = next(r for r in rep1["ranking"] if r["market_data"]["source"] == "in attesa di acquisizione")
    assert def_row["gate1"]["status"] == "needs_review"

    # Secondo lotto anche con force_refresh=True avanza la copertura fino al 100%
    rep2 = run_etf_scouting(config=cfg, universe_override=etfs, provider=provider, force_refresh=True)
    assert rep2["summary"]["deferred_price_count"] == 0
    assert rep2["summary"]["basket_provisional"] is False
    assert rep2["summary"]["eligible_count"] == 3


def test_common_window_10y_excludes_5y_and_7y_from_comparison_and_basket():
    from app.etf_scouting.config import ScoutingConfig
    from app.etf_scouting.pipeline import run_etf_scouting

    end_d = date(2026, 12, 23)
    s10a = _make_exp_series("TEN1", end_d - timedelta(days=int(365.25 * 10) + 10), int(365.25 * 10) + 10, 0.08)
    s10b = _make_exp_series("TEN2", end_d - timedelta(days=int(365.25 * 10) + 10), int(365.25 * 10) + 10, 0.07)
    s7 = _make_exp_series("SEV7", end_d - timedelta(days=int(365.25 * 7)), int(365.25 * 7), 0.14)
    s5 = _make_exp_series("FIV5", end_d - timedelta(days=int(365.25 * 5.2)), int(365.25 * 5.2), 0.18)
    etfs = [
        _make_meta("TEN1", benchmark_name="BM1", sector_weights={"S1": 1.0}, top_holdings={}),
        _make_meta("TEN2", benchmark_name="BM2", sector_weights={"S2": 1.0}, top_holdings={}),
        _make_meta("SEV7", benchmark_name="BM3", sector_weights={"S3": 1.0}, top_holdings={}),
        _make_meta("FIV5", benchmark_name="BM4", sector_weights={"S4": 1.0}, top_holdings={}),
    ]
    series_map = {"TEN1": s10a, "TEN2": s10b, "SEV7": s7, "FIV5": s5}

    cfg = ScoutingConfig(
        reproducibility={"as_of_date": end_d.isoformat()},
        gate1=Gate1Config(min_history_years=5.0),
        gate2=Gate2Config(evaluation_window_years=10),
        basket=BasketConfig(min_etfs=2, max_etfs=2, max_pairwise_correlation=1.0, missing_overlap_policy="proxy_fallback"),
    )
    rep = run_etf_scouting(config=cfg, universe_override=etfs, series_override=series_map)
    by_isin = {r["isin"]: r for r in rep["ranking"]}
    assert by_isin["TEN1"]["gate2"]["window_comparable"] is True
    assert by_isin["SEV7"]["gate2"]["window_comparable"] is False
    assert by_isin["FIV5"]["gate2"]["window_comparable"] is False
    # 5Y e 7Y restano fuori dal paniere decennale nonostante rendimenti più alti
    assert set(rep["basket"]["selected_isins"]) == {"TEN1", "TEN2"}


def test_net_tax_ranking_and_basket_share_unified_criterion_with_unverified_dist():
    from app.etf_scouting.config import ScoutingConfig
    from app.etf_scouting.pipeline import run_etf_scouting

    end_d = date(2026, 12, 23)
    start_d = end_d - timedelta(days=int(365.25 * 6))
    s_acc = _make_exp_series("ACC9", start_d, (end_d - start_d).days, 0.08)
    s_dist_nodiv = _make_exp_series("DIS9", start_d, (end_d - start_d).days, 0.20, dividends=[])
    e_acc = _make_meta("ACC9", income_policy="acc")
    e_dist = _make_meta("DIS9", income_policy="dist")

    cfg = ScoutingConfig(
        reproducibility={"as_of_date": end_d.isoformat()},
        gate1=Gate1Config(income_policy="both"),
        gate2=Gate2Config(rank_by_net_tax=True),
        basket=BasketConfig(min_etfs=1, max_etfs=2, missing_overlap_policy="proxy_fallback"),
    )
    rep = run_etf_scouting(config=cfg, universe_override=[e_dist, e_acc], series_override={"ACC9": s_acc, "DIS9": s_dist_nodiv})
    assert rep["ranking"][0]["isin"] == "ACC9"
    assert rep["ranking"][0]["score_source"] == "net_it_computed"
    assert rep["ranking"][1]["isin"] == "DIS9"
    assert rep["ranking"][1]["score_source"] == "tax_unverified"
    assert rep["ranking"][1]["effective_score"] is None
    assert rep["basket"]["selected_isins"] == ["ACC9"]


def test_pac_compare_preserves_verified_xetra_profile_from_report(tmp_path, monkeypatch):
    from app.api import etf_scouting_routes as api

    monkeypatch.setattr(api, "REPORT_DATABASE", tmp_path / "reports.db")
    xetra_verified = _make_meta(
        "IE00XETRAACC", name="Xetra Verified Acc ETF", income_policy="acc",
        issuer_verified=False, profile_verified=True, yahoo_tickers=["XACC.DE"], exchanges=["Xetra"],
    )
    saved = {
        "report_id": "rep-xetra-1",
        "ranking": [{"isin": xetra_verified.isin, "income_policy": "acc", "name": xetra_verified.name}],
        "pac_metadata": [vars(xetra_verified)],
    }
    api._save_report(saved)
    xetra_raw = replace(xetra_verified, income_policy="unknown", profile_verified=False)
    monkeypatch.setattr(api, "load_full_ucits_universe", lambda **kw: ([xetra_raw], "", []))
    monkeypatch.setattr(
        api.ETFScoutingDataProvider, "fetch_universe_series",
        lambda self, etfs, **kw: ({e.isin: _make_exp_series(e.isin, date(2020, 1, 2), 365 * 5, 0.08) for e in etfs}, []),
    )
    extras = api._pac_compare_market_data(
        [xetra_verified.isin, "UNKNOWN999"], set(), api.Settings(_env_file=None, ibkr_enabled=False), report_id="rep-xetra-1"
    )
    by_tok = {tok: meta for tok, meta, _ in extras}
    assert by_tok[xetra_verified.isin].income_policy == "acc"
    assert by_tok["UNKNOWN999"].income_policy == "unknown"


def test_requirements_include_pyyaml_and_app_main_importable():
    req_text = Path("requirements.txt").read_text(encoding="utf-8")
    assert "PyYAML" in req_text
    import app.main  # noqa: F401
    import yaml  # noqa: F401


def test_ranking_search_memory_cache_avoids_repeated_sqlite_decodes(tmp_path, monkeypatch):
    from app.api import etf_scouting_routes as api

    monkeypatch.setattr(api, "REPORT_DATABASE", tmp_path / "reports.db")
    api._report_mem_cache.clear()
    rows = [
        {
            "rank": i + 1, "isin": f"IE00TEST{i:04d}", "ticker": f"T{i}",
            "name": "Vanguard FTSE All-World" if i % 5 == 0 else f"Other ETF {i}",
            "pac_available": i % 5 == 0,
            "gate1": {"status": "eligible", "history_years": 6.0},
            "gate2": {"final_score": 0.1, "returns_by_horizon": {"5Y": 0.1}},
        }
        for i in range(100)
    ]
    api._save_report({"report_id": "perf-1", "ranking": rows})
    api._report_mem_cache.clear()

    sqlite_reads = 0
    orig_connect = api.sqlite3.connect

    def counting_connect(*a, **kw):
        nonlocal sqlite_reads
        sqlite_reads += 1
        return orig_connect(*a, **kw)

    monkeypatch.setattr(api.sqlite3, "connect", counting_connect)
    with TestClient(app) as client:
        for prefix in ("v", "va", "van", "vang", "vangu", "vangua", "vanguar", "vanguard"):
            r = client.get("/api/etf-scouting/ranking", params={"report_id": "perf-1", "q": prefix})
            assert r.status_code == 200
            assert r.json()["total"] == 20
            assert len(r.json()["pac_isins"]) == 20
    assert sqlite_reads == 1


def test_basket_pac_endpoint_skips_price_fetch_with_manual_return_on_acc(tmp_path, monkeypatch):
    from app.api import etf_scouting_routes as api
    from app.etf_scouting.pac_plan import BasketPacRequest

    e1, e2 = _make_meta("MAN1", income_policy="acc"), _make_meta("MAN2", income_policy="acc")
    monkeypatch.setattr(api, "load_full_ucits_universe", lambda **kw: ([e1, e2], "", []))
    fetch_calls = 0

    def spy_fetch(self, etfs, **kw):
        nonlocal fetch_calls
        fetch_calls += 1
        return {e.isin: _make_exp_series(e.isin, date(2020, 1, 2), 365 * 5 + 20, 0.08) for e in etfs}, []

    monkeypatch.setattr(api.ETFScoutingDataProvider, "fetch_universe_series", spy_fetch)
    settings = api.Settings(_env_file=None, ibkr_enabled=False)

    # Rendimento manuale su ETF acc -> zero chiamate al provider
    req_manual = BasketPacRequest(isins=["MAN1", "MAN2"], amount_eur=Decimal("400"), months=24, annual_return_pct=Decimal("6.0"))
    res_manual = api.simulate_basket_pac_endpoint(req_manual, settings=settings)
    assert fetch_calls == 0
    assert res_manual["cashflow_rebalance"]["final_net_eur"] > 0

    # Rendimento automatico -> chiama il provider
    req_auto = BasketPacRequest(isins=["MAN1", "MAN2"], amount_eur=Decimal("400"), months=24, annual_return_pct=None)
    api.simulate_basket_pac_endpoint(req_auto, settings=settings)
    assert fetch_calls == 1


def test_second_pass_regressions_bootstrap_and_cap_label():
    from app.etf_scouting.pac_plan import PlanRequest, evaluate_plan

    acc = _make_meta("IE00BOOTACC1", name="Test World Acc", income_policy="acc", yahoo_tickers=["ACC.DE"])
    start_d = date(2024, 1, 2)
    pts = [PricePoint(start_d + timedelta(days=i), 100.0, 100.0) for i in range(0, 365 * 2 + 10) if (start_d + timedelta(days=i)).weekday() < 5]
    s_flat = ETFMarketSeries(
        isin=acc.isin, source="yahoo_finance", ticker_used="ACC.DE", exchange_used="XETRA",
        original_currency="EUR", converted_to_eur=False, fx_source=None,
        fetched_at="2026-01-15T00:00:00+00:00", points=pts, dividends=[],
    )
    today = pts[-1].obs_date + timedelta(days=1)
    deferred_start = date(today.year, today.month, 1) + timedelta(days=340)
    deferred_start = date(deferred_start.year, deferred_start.month, 1)
    req = PlanRequest(
        group=acc.isin, initial_eur=Decimal("10000"), amount_eur=Decimal("100"),
        months=12, start_month=deferred_start, target_eur=Decimal("11150"),
        max_loss_eur=Decimal("5000"), annual_return_pct=Decimal("0"),
        annual_levy_pct=Decimal("0.20"), commission_eur=Decimal("0"), spread_bps=Decimal("0"),
        bootstrap_simulations=20,
    )
    res = evaluate_plan((acc,), {acc.isin: s_flat}, req, today)
    base_val = next(c for c in res["comparisons"] if c["allocation_pct"] == 100 and c["policy"] == "acc")["scenarios"]["base"]["available_eur"]
    bs_100 = res["bootstrap"]["100-acc"]
    assert bs_100["p50_net_eur"] == base_val

    s_fast = replace(_make_exp_series(acc.isin, date(2024, 1, 2), 365 * 2, 0.25), source="yahoo_finance", ticker_used="ACC.DE", exchange_used="XETRA")
    today_fast = s_fast.points[-1].obs_date + timedelta(days=1)
    req_cap = PlanRequest(
        group=acc.isin, amount_eur=Decimal("200"), months=24,
        target_eur=Decimal("5000"), max_loss_eur=Decimal("5000"),
        annual_return_pct=None, prudent_return_cap_pct=Decimal("8.0"),
        bootstrap_simulations=0,
    )
    res_cap = evaluate_plan((acc,), {acc.isin: s_fast}, req_cap, today_fast)
    assert "5Y" not in res_cap["annual_return_source"]
    assert "< 5 anni" in res_cap["annual_return_source"]


def test_second_pass_regressions_persistent_failures_and_as_of_turnover(tmp_path: Path):
    from types import SimpleNamespace
    from app.etf_scouting.config import DataConfig
    from app.etf_scouting.data_provider import slice_series_as_of

    funds = [_make_meta(f"IE00FAIL{i:04d}", yahoo_tickers=[f"F{i}.DE"]) for i in range(11)]
    good_series = _make_exp_series(funds[10].isin, date(2020, 1, 2), 365 * 5, 0.06)
    calls: list[str] = []

    def fake_fetch(etf, **kw):
        calls.append(etf.isin)
        return good_series if etf.isin == funds[10].isin else None

    dp = ETFScoutingDataProvider(
        DataConfig(primary_source="yahoo_finance", max_price_fetches_per_run=10),
        cache_dir=tmp_path,
        yahoo_source=SimpleNamespace(fetch_series=fake_fetch),
    )
    dp.fetch_universe_series(funds, max_live_fetches=10)
    assert funds[10].isin not in calls
    res2, _ = dp.fetch_universe_series(funds, max_live_fetches=10)
    assert funds[10].isin in calls
    assert len(res2[funds[10].isin].points) > 0

    s_at = replace(good_series, avg_daily_turnover_eur=50000.0)
    as_of_d = s_at.points[-1].obs_date
    s_ext = replace(s_at, points=list(s_at.points) + [PricePoint(as_of_d + timedelta(days=2), 200.0, 200.0)])
    assert slice_series_as_of(s_at, as_of_d).avg_daily_turnover_eur is None
    assert slice_series_as_of(s_ext, as_of_d).avg_daily_turnover_eur is None


def test_second_pass_regressions_basket_partial_coverage_and_duplicate_benchmarks():
    from app.etf_scouting.basket import build_diversified_basket
    from app.etf_scouting.config import BasketConfig, Gate1Config, Gate2Config
    from app.etf_scouting.gate1 import evaluate_gate1
    from app.etf_scouting.gate2 import evaluate_gate2_universe

    e1 = _make_meta("IE00PART0001", benchmark_name="MSCI World", top_holdings={"AAPL": 0.10}, sector_weights={"Tech": 0.3})
    e2 = _make_meta("IE00PART0002", benchmark_name="MSCI Europe", top_holdings={"ASML": 0.10}, sector_weights={"Tech": 0.2})
    smap = {
        e1.isin: _make_exp_series(e1.isin, date(2019, 1, 2), 365 * 6, 0.08),
        e2.isin: _make_exp_series(e2.isin, date(2019, 1, 2), 365 * 6, 0.06),
    }
    g1 = {e.isin: evaluate_gate1(e, smap[e.isin], Gate1Config(strategy=None), as_of=date(2025, 1, 1)) for e in (e1, e2)}
    g2 = evaluate_gate2_universe([e1, e2], smap, g1, Gate2Config(use_ecb_risk_free_rate=False))
    bcfg = BasketConfig(
        min_etfs=2, max_etfs=2, max_pairwise_correlation=1.0,
        missing_overlap_policy="proxy_fallback", holdings_overlap_mode="observed",
    )
    res = build_diversified_basket([e1, e2], smap, g1, g2, bcfg, Gate2Config(use_ecb_risk_free_rate=False, rank_by_net_tax=False))
    assert res.verification_level == "partial"
    assert "holdings_partial_coverage" in res.unverified_constraints

    e3 = replace(e2, isin="IE00SAME0002", benchmark_name="MSCI World", top_holdings={}, sector_weights={})
    e1_no_h = replace(e1, top_holdings={}, sector_weights={})
    smap2 = {e1_no_h.isin: smap[e1.isin], e3.isin: replace(smap[e2.isin], isin=e3.isin)}
    g1_2 = {e.isin: evaluate_gate1(e, smap2[e.isin], Gate1Config(strategy=None), as_of=date(2025, 1, 1)) for e in (e1_no_h, e3)}
    g2_2 = evaluate_gate2_universe([e1_no_h, e3], smap2, g1_2, Gate2Config(use_ecb_risk_free_rate=False))
    res2 = build_diversified_basket(
        [e1_no_h, e3], smap2, g1_2, g2_2,
        bcfg.model_copy(update={"allow_relaxed_fallback": True}),
        Gate2Config(use_ecb_risk_free_rate=False, rank_by_net_tax=False),
    )
    assert not any("benchmark distinti" in w for w in res2.constraint_warnings)


def test_second_pass_regressions_ranking_sort_csv_pair_and_mixed_basket(tmp_path: Path, monkeypatch):
    from app.api import etf_scouting_routes as api
    from app.etf_scouting.cli import export_ranking_csv
    from app.etf_scouting.pac import pair_details
    from app.etf_scouting.pac_plan import BasketPacRequest

    monkeypatch.setattr(api, "REPORT_DATABASE", tmp_path / "r9.db")
    api._report_mem_cache.clear()
    api._save_report({
        "report_id": "comp-1",
        "ranking": [
            {"rank": 1, "isin": "COMP", "ticker": "C", "name": "Comparable", "pac_available": True,
             "gate1": {"status": "eligible", "history_years": 6.0},
             "gate2": {"net_final_score": 0.05, "window_comparable": True, "returns_by_horizon": {"5Y": 0.05}}},
            {"rank": 2, "isin": "SHORT", "ticker": "S", "name": "Short", "pac_available": True,
             "gate1": {"status": "eligible", "history_years": 3.0},
             "gate2": {"net_final_score": 0.25, "window_comparable": False, "returns_by_horizon": {"5Y": None}}},
        ],
    })
    page = api.get_ranking_page(report_id="comp-1", q="", sort_by="net_final_score", ascending=False, offset=0, limit=50)
    assert [r["isin"] for r in page["rows"]] == ["COMP", "SHORT"]

    csv_out = export_ranking_csv({
        "ranking": [{
            "rank": 1, "isin": "LEG1", "name": "Legacy", "area": "Mondo", "strategy": "broad",
            "income_policy": "acc", "domicile": "Ireland", "ter_pct": 0.2, "aum_eur_m": 500,
            "in_basket": False, "quality_flags": [],
            "gate1": {"status": "eligible", "history_years": 5.0},
            "gate2": {"cagr_reg": 0.07, "net_cagr_it": 0.05, "r_squared": 0.9, "primary_score": 0.06,
                      "final_score": 0.06, "net_final_score": 0.045, "calmar": 1.0, "sharpe": 1.0,
                      "sortino": 1.2, "volatility": 0.12, "max_drawdown": -0.15, "ulcer_index": 0.04,
                      "rank_instability": 0.1, "tracking_difference_pct": None, "returns_by_horizon": {}},
            "market_data": {"source": "yahoo", "confidence": "alta"},
        }]
    })
    assert ",True," not in csv_out

    acc_m = _make_meta("IE00P1", income_policy="acc", benchmark_name="MSCI World", yahoo_tickers=["P1.DE"])
    dist_m = _make_meta("IE00P2", income_policy="dist", benchmark_name=None, yahoo_tickers=["P2.DE"])
    assert pair_details("g1", (acc_m, dist_m))["pair_basis"] == "name_matched"
    dist_m2 = _make_meta("IE00P2", income_policy="dist", benchmark_name="MSCI World", yahoo_tickers=["P2.DE"])
    assert pair_details("g1", (acc_m, dist_m2))["pair_basis"] == "benchmark_verified"

    e_acc = _make_meta("MIXACC", income_policy="acc")
    e_dist = _make_meta("MIXDIST", income_policy="dist")
    monkeypatch.setattr(api, "load_full_ucits_universe", lambda **kw: ([e_acc, e_dist], "", []))
    fetched_isins: list[str] = []

    def spy_mixed(self, etfs, **kw):
        fetched_isins.extend(e.isin for e in etfs)
        s_d = _make_exp_series(e_dist.isin, date(2021, 1, 4), 365 * 4, 0.06)
        s_d = replace(s_d, dividends=[DividendEvent(date(2022, 6, 15), 2.0), DividendEvent(date(2023, 6, 15), 2.1)])
        return {e_dist.isin: s_d}, []

    monkeypatch.setattr(api.ETFScoutingDataProvider, "fetch_universe_series", spy_mixed)
    req_mix = BasketPacRequest(isins=["MIXACC", "MIXDIST"], amount_eur=Decimal("400"), months=24, annual_return_pct=Decimal("6.0"))
    api.simulate_basket_pac_endpoint(req_mix, settings=api.Settings(_env_file=None, ibkr_enabled=False))
    assert fetched_isins == ["MIXDIST"]


def test_r2_regressions_cross_instance_budget_sector_coverage_rank_and_dual_venue(tmp_path: Path, monkeypatch):
    from types import SimpleNamespace
    from app.api import etf_scouting_routes as api
    from app.etf_scouting import pipeline as pl
    from app.etf_scouting.config import DataConfig

    # Voce 07: fallimenti persistenti conservano priorita tra istanze distinte di provider sulla stessa cache
    funds = [_make_meta(f"IE00R2F{i:05d}", yahoo_tickers=[f"R2F{i}.DE"]) for i in range(11)]
    good = _make_exp_series(funds[10].isin, date(2020, 1, 2), 365 * 5, 0.06)
    seen: list[str] = []

    def fake_fetch(etf, **kw):
        seen.append(etf.isin)
        return good if etf.isin == funds[10].isin else None

    dcfg = DataConfig(primary_source="yahoo_finance", max_price_fetches_per_run=10)
    dp1 = ETFScoutingDataProvider(dcfg, cache_dir=tmp_path / "q", yahoo_source=SimpleNamespace(fetch_series=fake_fetch))
    dp1.fetch_universe_series(funds, max_live_fetches=10)
    assert funds[10].isin not in seen
    dp2 = ETFScoutingDataProvider(dcfg, cache_dir=tmp_path / "q", yahoo_source=SimpleNamespace(fetch_series=fake_fetch))
    res2, _ = dp2.fetch_universe_series(funds, max_live_fetches=10)
    assert funds[10].isin in seen and len(res2[funds[10].isin].points) > 0

    # Voce 08: copertura settoriale parziale declassa da full; 100% holdings+settori senza benchmark non contraddice full
    e1 = _make_meta("IE00R2S00001", benchmark_name="BM1", top_holdings={"H1": 1.0}, sector_weights={"S1": 0.1})
    e2 = _make_meta("IE00R2S00002", benchmark_name="BM2", top_holdings={"H2": 1.0}, sector_weights={"S2": 0.1})
    smap = {
        e1.isin: _make_exp_series(e1.isin, date(2019, 1, 2), 365 * 6, 0.08),
        e2.isin: _make_exp_series(e2.isin, date(2019, 1, 2), 365 * 6, 0.06),
    }
    g1 = {e.isin: evaluate_gate1(e, smap[e.isin], Gate1Config(strategy=None), as_of=date(2025, 1, 1)) for e in (e1, e2)}
    g2 = evaluate_gate2_universe([e1, e2], smap, g1, Gate2Config(use_ecb_risk_free_rate=False))
    bcfg = BasketConfig(min_etfs=2, max_etfs=2, max_pairwise_correlation=1.0, missing_overlap_policy="proxy_fallback", holdings_overlap_mode="observed")
    b_partial_sec = build_diversified_basket([e1, e2], smap, g1, g2, bcfg, Gate2Config(use_ecb_risk_free_rate=False, rank_by_net_tax=False))
    assert b_partial_sec.verification_level == "partial"
    assert "sector_partial_coverage" in b_partial_sec.unverified_constraints

    e1_full = replace(e1, benchmark_name=None, sector_weights={"S1": 1.0})
    e2_full = replace(e2, benchmark_name=None, sector_weights={"S2": 1.0})
    b_full_nobm = build_diversified_basket([e1_full, e2_full], smap, g1, g2, bcfg, Gate2Config(use_ecb_risk_free_rate=False, rank_by_net_tax=False))
    assert b_full_nobm.verification_level == "full" and not b_full_nobm.unverified_constraints

    # Voce 09: serie assente ha window_comparable=False e ordinamento per rank rispetta 1, 2, 3
    g2_empty = compute_single_etf_metrics(e1, None, Gate2Config(evaluation_window_years=10, use_ecb_risk_free_rate=False))
    assert g2_empty.window_comparable is False
    monkeypatch.setattr(api, "REPORT_DATABASE", tmp_path / "r_rank.db")
    api._report_mem_cache.clear()
    api._save_report({
        "report_id": "rank-seq",
        "ranking": [
            {"rank": 1, "isin": "R1", "ticker": "R1", "name": "R1", "pac_available": True, "gate1": {"status": "eligible", "history_years": 10.0}, "gate2": {"window_comparable": True, "returns_by_horizon": {}}},
            {"rank": 2, "isin": "R2", "ticker": "R2", "name": "R2", "pac_available": True, "gate1": {"status": "eligible", "history_years": 5.0}, "gate2": {"window_comparable": False, "returns_by_horizon": {}}},
            {"rank": 3, "isin": "R3", "ticker": "R3", "name": "R3", "pac_available": True, "gate1": {"status": "needs_review", "history_years": 0.0}, "gate2": {"window_comparable": False, "returns_by_horizon": {}}},
        ],
    })
    page_asc = api.get_ranking_page(report_id="rank-seq", q="", sort_by="rank", ascending=True, offset=0, limit=50)
    assert [r["rank"] for r in page_asc["rows"]] == [1, 2, 3]

    # Voce 12: due piazze esplicite per lo stesso ISIN emettono avviso esplicito con entrambi i simboli
    dual = _make_meta("IE00B8GKDB10", yahoo_tickers=["VGWD.DE", "VHYL.MI"])
    monkeypatch.setattr(pl, "load_full_ucits_universe", lambda **kw: ([dual], "", []))
    res_dual = pl.analyze_manual_tickers("VGWD.DE, VHYL.MI", series_override={})
    notes_txt = " ".join(res_dual["provider_notes"])
    assert "VGWD.DE" in notes_txt and "VHYL.MI" in notes_txt


def _make_oscillating_series(isin: str, start: date, years: int, cagr: float, amp: float, phase: float) -> ETFMarketSeries:
    pts: list[PricePoint] = []
    days = int(years * 365.25)
    for k in range(days + 1):
        d = start + timedelta(days=k)
        if d.weekday() >= 5:
            continue
        t = k / 365.25
        wave = 1.0 + amp * math.sin(k * 0.17 + phase)
        p = 100.0 * ((1.0 + cagr) ** t) * wave
        pts.append(PricePoint(obs_date=d, adj_close_eur=p, raw_close_eur=p))
    return ETFMarketSeries(
        isin=isin,
        source="synthetic",
        ticker_used=isin,
        exchange_used="Xetra",
        original_currency="EUR",
        converted_to_eur=False,
        fx_source=None,
        fetched_at="2026-11-30T00:00:00+00:00",
        points=pts,
        dividends=[],
        confidence="alta",
    )


def test_basket_portfolio_score_downside_corr_roles_and_area_cap():
    from app.etf_scouting.basket import build_diversified_basket, compute_downside_correlation_matrix
    from app.etf_scouting.config import BasketConfig, Gate1Config, Gate2Config
    from app.etf_scouting.gate1 import evaluate_gate1
    from app.etf_scouting.gate2 import evaluate_gate2_universe

    # 4 ETF: 1 Core Mondo, 2 USA Diversifier (stessa area), 1 Difensivo Bond Europa
    e_core = _make_meta("CORE1", name="MSCI World Core UCITS ETF", area="Mondo", strategy="broad_market", asset_class="equity", income_policy="acc", benchmark_name="MSCI World", sector_weights={"Tecnologia": 0.25, "Finanziari": 0.25, "Energia": 0.25, "Consumi": 0.25}, top_holdings={"A1": 1.0})
    e_us1 = _make_meta("USA1", name="US Dividend Quality UCITS ETF", area="USA", strategy="dividend", asset_class="equity", income_policy="acc", benchmark_name="US Div 1", sector_weights={"Salute": 1.0}, top_holdings={"B1": 1.0})
    e_us2 = _make_meta("USA2", name="US Dividend Select UCITS ETF", area="USA", strategy="dividend", asset_class="equity", income_policy="acc", benchmark_name="US Div 2", sector_weights={"Industriali": 1.0}, top_holdings={"C1": 1.0})
    e_def = _make_meta("DEF1", name="Euro Govt Bond 3-7Y UCITS ETF", area="Europa", strategy="broad_market", asset_class="bond", income_policy="acc", benchmark_name="Euro Govt", sector_weights={"Obbligazionario": 1.0}, top_holdings={"D1": 1.0})

    etfs = [e_core, e_us1, e_us2, e_def]
    smap = {
        "CORE1": _make_oscillating_series("CORE1", start=date(2020, 1, 2), years=6, cagr=0.10, amp=0.05, phase=0.0),
        "USA1": _make_oscillating_series("USA1", start=date(2020, 1, 2), years=6, cagr=0.11, amp=0.05, phase=1.4),
        "USA2": _make_oscillating_series("USA2", start=date(2020, 1, 2), years=6, cagr=0.105, amp=0.05, phase=2.6),
        "DEF1": _make_oscillating_series("DEF1", start=date(2020, 1, 2), years=6, cagr=0.05, amp=0.02, phase=4.1),
    }
    g1_cfg = Gate1Config(asset_class="all", strategy=None, income_policy="both", areas=["Mondo", "USA", "Europa"], require_eur_hedged_for_non_eurozone=False)
    g1 = {e.isin: evaluate_gate1(e, smap[e.isin], g1_cfg, as_of=date(2026, 1, 2)) for e in etfs}
    g2_cfg = Gate2Config(use_ecb_risk_free_rate=False, rank_by_net_tax=False)
    g2 = evaluate_gate2_universe(etfs, smap, g1, g2_cfg)

    down_mat = compute_downside_correlation_matrix([e.isin for e in etfs], smap)
    assert down_mat["CORE1"]["CORE1"] == 1.0
    assert down_mat["CORE1"]["USA1"] is not None

    # Con max_etfs_per_area=1 e construction_mode=core_satellite su 3 ETF: deve prendere CORE1 (Core), 1 solo USA, e DEF1 (Difensivo)
    bcfg = BasketConfig(
        min_etfs=3,
        max_etfs=3,
        max_pairwise_correlation=0.95,
        max_downside_correlation=0.95,
        max_etfs_per_area=1,
        construction_mode="core_satellite",
        correlation_penalty_weight=0.025,
        downside_correlation_penalty_weight=0.020,
        missing_overlap_policy="proxy_fallback",
        holdings_overlap_mode="observed",
    )
    res = build_diversified_basket(etfs, smap, g1, g2, bcfg, g2_cfg, as_of_date_str="2026-12-01")
    assert res.constraints_satisfied is True
    assert set(res.selected_isins) == {"CORE1", "USA1", "DEF1"} or set(res.selected_isins) == {"CORE1", "USA2", "DEF1"}
    assert "Core" in res.basket_roles.values()
    assert "Difensivo" in res.basket_roles.values()
    assert res.portfolio_score is not None
    assert res.validity["status"] == "initial"
    assert res.validity["valid_since"] == "2026-12-01"


def test_basket_temporal_validity_hysteresis_and_macro_change(client):
    from app.etf_scouting.basket import build_diversified_basket
    from app.etf_scouting.config import BasketConfig, Gate1Config, Gate2Config
    from app.etf_scouting.gate1 import evaluate_gate1
    from app.etf_scouting.gate2 import evaluate_gate2_universe

    e1 = _make_meta("HYS1", area="Mondo", strategy="broad_market", income_policy="acc", benchmark_name="BM1", sector_weights={"Tecnologia": 1.0}, top_holdings={"H1": 1.0})
    e2 = _make_meta("HYS2", area="Europa", strategy="dividend", income_policy="acc", benchmark_name="BM2", sector_weights={"Salute": 1.0}, top_holdings={"H2": 1.0})
    e3 = _make_meta("HYS3", area="USA", strategy="dividend", income_policy="acc", benchmark_name="BM3", sector_weights={"Utilities": 1.0}, top_holdings={"H3": 1.0})
    etfs = [e1, e2, e3]
    # HYS3 batte leggermente HYS2 (+0.2% CAGR, sotto isteresi 5%)
    smap = {
        "HYS1": _make_oscillating_series("HYS1", start=date(2020, 1, 2), years=6, cagr=0.10, amp=0.04, phase=0.0),
        "HYS2": _make_oscillating_series("HYS2", start=date(2020, 1, 2), years=6, cagr=0.090, amp=0.04, phase=1.7),
        "HYS3": _make_oscillating_series("HYS3", start=date(2020, 1, 2), years=6, cagr=0.092, amp=0.04, phase=3.4),
    }
    g1_cfg = Gate1Config(asset_class="equity", strategy=None, income_policy="both", areas=["Mondo", "Europa", "USA"], require_eur_hedged_for_non_eurozone=False)
    g1 = {e.isin: evaluate_gate1(e, smap[e.isin], g1_cfg, as_of=date(2026, 1, 2)) for e in etfs}
    g2_cfg = Gate2Config(use_ecb_risk_free_rate=False, rank_by_net_tax=False)
    g2 = evaluate_gate2_universe(etfs, smap, g1, g2_cfg)
    bcfg = BasketConfig(
        min_etfs=2,
        max_etfs=2,
        max_pairwise_correlation=0.95,
        rebalance_hysteresis_pct=0.05,
        missing_overlap_policy="proxy_fallback",
        holdings_overlap_mode="observed",
    )

    prev = {
        "selected_isins": ["HYS1", "HYS2"],
        "valid_since": "2026-10-15",
        "macro_regime": "Espansione",
        "change_reason": "Prima definizione del paniere per questa configurazione.",
    }
    # Stesso regime macro + scarto sotto isteresi -> paniere mantenuto
    kept = build_diversified_basket(
        etfs, smap, g1, g2, bcfg, g2_cfg,
        previous_basket=prev, current_macro_regime="Espansione", as_of_date_str="2026-12-20",
    )
    assert set(kept.selected_isins) == {"HYS1", "HYS2"}
    assert kept.validity["status"] == "maintained"
    assert kept.validity["valid_since"] == "2026-10-15"
    assert kept.validity["last_verified_date"] == "2026-12-20"

    # Cambio regime macro -> aggiorna il paniere e registra data + motivazione
    changed = build_diversified_basket(
        etfs, smap, g1, g2, bcfg, g2_cfg,
        previous_basket=prev, current_macro_regime="Rallentamento", as_of_date_str="2026-12-29",
    )
    assert set(changed.selected_isins) == {"HYS1", "HYS3"}
    assert changed.validity["status"] == "changed"
    assert changed.validity["valid_since"] == "2026-12-29"
    assert "cambio regime macro" in changed.validity["change_reason"]
    assert changed.validity["added_isins"] == ["HYS3"]
    assert changed.validity["removed_isins"] == ["HYS2"]

    # Controlli UI presenti nella pagina scouting
    html = client.get("/etf-scouting").text
    assert 'name="max_downside_correlation"' in html
    assert 'name="max_etfs_per_area"' in html
    assert 'name="construction_mode"' in html
    assert 'id="basketValidityBox"' in html





