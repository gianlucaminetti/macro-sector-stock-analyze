"""Secondo collaudo indipendente ETF/PAC. Eseguire dalla radice con Python -B.
Usa le fixture dei due audit precedenti. Nessuna quotazione viene richiesta in rete.
"""
import csv
import io
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
if __name__ == "__main__":
    sys.path.insert(0, str(Path.cwd()))
    raise SystemExit(pytest.main([
        "-p", "no:cacheprovider", "-c", "pytest.ini", f"--confcutdir={HERE}",
        f"--rootdir={HERE}", "-q", "--tb=short", str(Path(__file__).resolve()),
    ]))

from fastapi import FastAPI
from fastapi.testclient import TestClient

import verifica_etf_pac as v
from verifica_post_antigravity import (
    A, B, TODAY, api, config, current, date, p, plan, prices, replace, scouting, SimpleNamespace
)
from app.etf_scouting import data_provider as dp, gate2


def flat_matrix():
    d = replace(B, income_policy="dist")
    series = {A.isin: prices(A, 0), d.isin: prices(d, 0)}
    samples = 0
    worst = 0
    for frac in [False, True]:
        for freq in [1, 3, 12]:
            for initial, initial_pct in [(0, None), (1200, 0), (5000, 70)]:
                q = plan(months=12, amount_eur=89, target_eur=1700, start_month=date(2027, 10, 1),
                         initial_eur=initial, initial_etf_pct=initial_pct, annual_return_pct=0,
                         annual_yield_pct=6, payouts_per_year=4, frequency_months=freq,
                         fractional=frac, spread_bps=20, commission_eur=2, annual_levy_pct=.3,
                         inflation_pct=2, bootstrap_simulations=3)
                result = v.evaluate_plan((A, d), series, q, TODAY)
                for opt in result["comparisons"]:
                    base = opt["scenarios"]["base"]
                    key = f"{opt['allocation_pct']}-{opt['policy']}" if opt["allocation_pct"] else "0"
                    bs = result["bootstrap"][key]
                    assert base["available_real_eur"] == base["curve"][-1]["available_real_eur"]
                    for n in ("p10_net_eur", "p50_net_eur", "p90_net_eur"):
                        worst = max(worst, abs(bs[n] - base["available_eur"]))
                    assert bs["prob_reach_target_pct"] == (100 if base["available_eur"] >= q.target_eur else 0)
                    samples += 1
    return samples, worst


def test_01_calendario_e_contabilita_a_rendimento_nullo():
    samples, worst = flat_matrix()
    assert samples > 0 and worst == 0, (samples, worst)


def exercise_budget(directory, failures=True):
    app = FastAPI()
    app.include_router(api.etf_scouting_router)
    cfg = config()
    funds = [v.fund(f"F{i:02d}") for i in range(11)]
    seen = []

    def fetch(self, e, **kw):
        seen.append(e.isin)
        if failures and e.isin != "F10":
            return None
        return current(e)
    results = []

    override = app.dependency_overrides.copy()
    app.dependency_overrides[api._query_config] = lambda: cfg
    try:
        with patch.object(api, "REPORT_DATABASE", directory / "reports.db"), \
             patch.object(dp, "DEFAULT_CACHE_DIR", directory / "quotes"), \
             patch.object(p, "load_full_ucits_universe", return_value=(funds, "", [])), \
             patch.object(dp.YahooScoutingPriceSource, "fetch_series", fetch):
            client = TestClient(app)
            for _ in range(3):
                seen.clear()
                response = client.get("/api/etf-scouting/run", params={"refresh": True})
                assert response.status_code == 200
                data = response.json()
                last = next(r for r in data["ranking"] if r["isin"] == "F10")
                results.append((sorted(seen), data["summary"]["deferred_price_count"],
                                data["summary"]["basket_provisional"],last["market_data"]["observations"]))
        return results
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(override)


def test_07_tre_richieste_api_con_errori_persistenti(tmp_path):
    runs = exercise_budget(tmp_path)
    assert any("F10" in ids and obs > 0 for ids, _, _, obs in runs), runs


def test_07_tre_richieste_api_con_risposte_disponibili(tmp_path):
    runs = exercise_budget(tmp_path, failures=False)
    assert runs[0][1:3] == (1, True)
    assert runs[-1][1:3] == (0, False) and runs[-1][-1] > 0


@pytest.mark.parametrize("sectors,benchmark", [(0.1, True), (1.0, False), (1.0, True)])
def test_08_coerenza_del_livello_di_verifica(sectors, benchmark):
    funds = [replace(e, top_holdings={e.isin: 1.0}, sector_weights={e.isin: sectors},
                     benchmark_name=e.isin if benchmark else None) for e in (A, B)]
    b = scouting(funds)["basket"]
    info = {k: b[k] for k in ("constraints_satisfied", "verification_level",
                               "unverified_constraints", "constraint_warnings")}
    if sectors == 1.0 and benchmark:
        assert b["verification_level"] == "full" and not b["unverified_constraints"], info
    elif sectors < 1:
        assert b["verification_level"] != "full", info
    else:
        assert not (b["verification_level"] == "full" and b["unverified_constraints"]), info


def rank_case():
    c = v.fund("CCC")
    r = scouting([A, B, c], config(10), {A.isin: current(A, .30, 2010), B.isin: current(B, .07, 3660)})
    with patch.object(api, "_load_report", return_value=r):
        page = api.get_ranking_page("R", q="", status="candidates", sort_by="rank", ascending=True, offset=0, limit=50)
    return r, page


def test_09_rango_crescente_come_nel_report():
    _, page = rank_case()
    ranks = [r["rank"] for r in page["rows"]]
    assert ranks == sorted(ranks), ranks


def test_09_serie_assente_non_comparabile_in_api_e_csv():
    report, _ = rank_case()
    empty = next(row for row in report["ranking"] if row["isin"] == "CCC")
    exported = next(r for r in csv.DictReader(io.StringIO(api.export_ranking_csv(report)))
                    if r["isin"] == "CCC")
    assert empty["gate2"]["observations"] == 0
    assert empty["gate2"].get("window_comparable") in (False, None)
    assert exported["window_comparable"].lower() in {"false", "0", ""}


def test_09_stabilita_indipendente_dalle_serie_brevi():
    c = v.fund("CCC")
    data = {A.isin: current(A, .30, 2010), B.isin: current(B, .07, 3660),
            c.isin: current(c, .08, 3660)}
    with_short = scouting([A, B, c], config(10), data)
    without = scouting([B, c], config(10), {k: s for k, s in data.items() if k != A.isin})
    for report in (with_short, without):
        assert A.isin not in report["basket"]["selected_isins"]

    def metrics(report):
        return {r["isin"]: (r["gate2"]["rank_instability"], r["effective_score"])
                for r in report["ranking"] if r["isin"] != A.isin}

    assert metrics(with_short) == metrics(without)


def test_11_fallback_temporaneo_e_recupero_bce(tmp_path):
    from modules.macro.ecb_macro_client import EcbMacroClient
    cfg = config().gate2
    cfg.use_ecb_risk_free_rate = True
    cfg.risk_free_rate_annual = .005
    with patch.object(EcbMacroClient, "fetch_indicator", side_effect=[
            None, SimpleNamespace(value=3., period="2026-12-23")]) as fetch:
        rates = [gate2.resolve_risk_free_rate(cfg, cache_path=tmp_path / "ecb.json")[0]
                 for _ in range(3)]
    assert rates == [.005, .03, .03] and fetch.call_count == 2, rates


def test_12_due_piazze_esplicite_stesso_isin(tmp_path):
    e = replace(A, isin="IE00B8GKDB10", yahoo_tickers=["VGWD.DE", "VHYL.MI"])
    cached = replace(current(e), ticker_used="VHYL.MI", exchange_used="MIL")
    provider = dp.ETFScoutingDataProvider(config().data, cache_dir=tmp_path,
        yahoo_source=SimpleNamespace(fetch_series=lambda *args, **kw: None))
    with patch.object(p, "load_full_ucits_universe", return_value=([e], "", [])), \
         patch.object(provider, "_read_cache", return_value=cached):
        for text in ("VGWD.DE, VHYL.MI", "VHYL.MI, VGWD.DE"):
            try:
                result = p.analyze_manual_tickers(text, config=config(), provider=provider)
            except ValueError as exc:
                assert str(exc)
                continue
            rows = {r["input_token"]: r["market_data"] for r in result["ranking"]}
            if set(rows) == {"VGWD.DE", "VHYL.MI"}:
                assert rows["VHYL.MI"]["exchange_used"] == "MIL"
                assert not rows["VGWD.DE"]["observations"]
            else:
                notes = " ".join(result["provider_notes"])
                assert "VGWD.DE" in notes and "VHYL.MI" in notes, (text, list(rows), notes)
