"""Collaudo supplementare dopo la prima consegna di Antigravity.
Eseguire con pytest indicando esplicitamente questo file. Dati sintetici.
"""
import sys
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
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

import verifica_etf_pac as v
from verifica_etf_pac import (
    A, B, prices, plan, simulate, full_result, api, pipeline as p, TODAY,
    ScoutingConfig, Gate1Config, Gate2Config, BasketPacRequest, simulate_basket_pac,
)
from app.etf_scouting.config import BasketConfig, DataConfig
from app.etf_scouting.data_provider import ETFScoutingDataProvider
from app.etf_scouting.models import DividendEvent, PricePoint
from app.etf_scouting.pac import load_pac_pairs, pair_details


def config(window=5):
    return ScoutingConfig(
        data=DataConfig(primary_source="yahoo_finance", max_price_fetches_per_run=10,
                        include_xetra_catalog=False, enrich_fund_metadata=False),
        gate1=Gate1Config(strategy=None),
        gate2=Gate2Config(evaluation_window_years=window, rank_by_net_tax=True),
        basket=BasketConfig(min_etfs=2, max_etfs=2, max_pairwise_correlation=1,
                            missing_overlap_policy="proxy_fallback",
                            holdings_overlap_mode="observed", allow_relaxed_fallback=True),
    )


def current(etf, growth=0.07, n=2010):
    end = date.today()
    first = end - timedelta(days=n)
    pts = []
    for k in range(n):
        day = first + timedelta(days=k)
        if day.weekday() < 5:
            x = 100 * (1 + growth) ** (k / 365.25)
            pts.append(PricePoint(day, x, x))
    return replace(prices(etf), points=pts, fetched_at=datetime.now(timezone.utc).isoformat())


def scouting(universe, cfg=None, series=None):
    if series is None:
        series = {e.isin: current(e, 0.05 + j * 0.03) for j, e in enumerate(universe)}
    return p.run_etf_scouting(config=cfg or config(), universe_override=universe,
                              series_override=series)


def test_01_intervallo_fra_versamento_e_prima_rata():
    req = plan(months=12, amount_eur=100, initial_eur=10000, start_month=date(2027, 12, 1),
               annual_levy_pct=1, target_eur=11050, bootstrap_simulations=10)
    r = simulate(req, 0)
    base = full_result(r)["available_eur"]
    bs = r["bootstrap"]["100"]
    assert base < req.target_eur
    assert bs["prob_reach_target_pct"] == 0, (base, bs)


@pytest.mark.parametrize("policy", ["dist_reinvest", "dist_cash"])
def test_01_stacchi_prima_della_prima_quota(policy):
    d = replace(B, income_policy="dist")
    req = plan(group="BBB", months=12, amount_eur=10, fractional=False, annual_yield_pct=12,
               payouts_per_year=12, annual_return_pct=0, bootstrap_simulations=10)
    r = v.evaluate_plan((d,), {d.isin: prices(d, 0)}, req, TODAY)
    base = next(c["scenarios"]["base"] for c in r["comparisons"]
                if c["allocation_pct"] == 100 and c["policy"] == policy)
    assert r["bootstrap"]["100-" + policy]["p50_net_eur"] == base["available_eur"]


@pytest.mark.parametrize("manual,expected", [(None, 8), (12, 12), (0, 0)])
def test_02_15_scambio_ruoli_e_potere_acquisto(manual, expected):
    for x, y in ((A, B), (B, A)):
        q = plan(group=x.isin, months=12, initial_eur=1500, start_month=date(2027, 12, 1),
                 annual_return_pct=manual, inflation_pct=5, bootstrap_simulations=0)
        main = v.evaluate_plan((x,), {x.isin: prices(x)}, q, TODAY)
        comp = v.evaluate_plan_comparison(y, prices(y), q, TODAY)
        assert main["annual_return_pct"] == comp["annual_return_pct"] == expected
        result = full_result(main)
        assert result["available_eur"] == comp["allocations"]["100"]["acc"]["available_eur"]
        assert result["available_real_eur"] == result["curve"][-1]["available_real_eur"]


def test_02_storico_breve_descritto_correttamente_anche_con_cap():
    a = prices(A)
    main = v.evaluate_plan((A,), {A.isin: replace(a, points=a.points[-525:])},
                           plan(months=12, bootstrap_simulations=0), TODAY)
    assert main["annual_return_pct"] == 8
    assert "storico 5Y" not in main["annual_return_source"]


def with_distributions(etf):
    return replace(prices(etf, 0), dividends=[
        DividendEvent(TODAY - timedelta(days=90 + i * 91), 1.) for i in range(10)
    ])


@pytest.mark.parametrize("amount,fee", [(10, 5), (11, 5), (100, 1), (12, 3), (2, 5)])
def test_03_06_conservazione_del_capitale_con_stacchi(amount, fee):
    d = replace(B, income_policy="dist")
    q = BasketPacRequest(isins=["AAA", "BBB"], months=24, amount_eur=amount, commission_eur=fee,
                         annual_levy_pct=0, spread_bps=0, annual_return_pct=0)
    with pytest.raises(ValueError):
        simulate_basket_pac([A, d], {d.isin: prices(d, 0)}, q, TODAY)
    r = simulate_basket_pac([A, d], {d.isin: with_distributions(d)}, q, TODAY)
    for mode in ("cashflow_rebalance", "annual_sell_rebalance"):
        z = r[mode]
        assert z["paid_in_eur"] == amount * 24
        assert z["distribution_tax_paid_eur"] > 0
        assert z["final_net_eur"] + z["trading_cost_eur"] + z["distribution_tax_paid_eur"] == pytest.approx(
            z["paid_in_eur"], abs=0.011
        )


def test_04_21_api_selezione_dati_e_cap():
    settings = api.Settings(_env_file=None, ibkr_enabled=False)
    report = scouting([A, B])
    req = BasketPacRequest(isins=["AAA", "BBB"], report_id="R", amount_eur=400, prudent_return_cap_pct=0)

    def invoke(**kwargs):
        return api.simulate_basket_pac_endpoint(req.model_copy(update=kwargs), settings=settings)

    with patch.object(api, "_load_report", return_value=report), \
         patch.object(api, "load_full_ucits_universe", return_value=([A, B], "", [])), \
         patch.object(ETFScoutingDataProvider, "fetch_universe_series", return_value=({}, [])) as fetch:
        for report_id in ("R", None):
            with pytest.raises(v.HTTPException) as ex:
                invoke(isins=["AAA", "EXTERNAL"], report_id=report_id, annual_return_pct=3)
            assert ex.value.status_code == 422
        assert all(e["annual_return_pct"] == 3 for e in invoke(annual_return_pct=3)["etfs"])
        assert fetch.call_count == 0
        with pytest.raises(v.HTTPException) as ex:
            invoke()
        assert ex.value.status_code == 422
        fetch.return_value = ({e.isin: current(e) for e in (A, B)}, [])
        assert all(e["annual_return_pct"] == 0 for e in invoke()["etfs"])
        assert fetch.call_count == 2


def test_07_avanzare_anche_dopo_errori_persistenti(tmp_path):
    cfg = config()
    funds = [v.fund(f"F{i:02d}") for i in range(11)]
    calls = []

    def fetch(e, **kwargs):
        calls.append(e.isin)
        return current(e) if e.isin == "F10" else None

    dp = ETFScoutingDataProvider(cfg.data, cache_dir=tmp_path, yahoo_source=SimpleNamespace(fetch_series=fetch))
    for _ in range(3):
        p.run_etf_scouting(config=cfg, universe_override=funds, provider=dp, force_refresh=True)
    assert "F10" in calls, calls


def test_08_copertura_titoli_parziale():
    funds = [replace(e, benchmark_name=e.isin, top_holdings={e.isin: 0.1},
                     sector_weights={e.isin: 1.0}) for e in (A, B)]
    b = scouting(funds)["basket"]
    assert b["verification_level"] != "full", b["unverified_constraints"]


def test_08_benchmark_uguali():
    b = scouting([replace(e, benchmark_name="BM") for e in (A, B)])["basket"]
    assert not any("benchmark distinti" in s for s in b["constraint_warnings"]), b["constraint_warnings"]


@pytest.mark.parametrize("days", [2010, 2560])
def test_09_confrontabilita_dopo_ordinamento_per_netto(days):
    c = v.fund("CCC")
    data = {"AAA": current(A, .30, days), "BBB": current(B, .07, 3660), "CCC": current(c, .08, 3660)}
    for window in (5, None, 10):
        report = scouting([A, B, c], config(window), data)
        with patch.object(api, "_load_report", return_value=report):
            result = api.get_ranking_page("R", q="", status="eligible", sort_by="net_final_score",
                                          ascending=False, offset=0, limit=20)
        if window == 10:
            assert A.isin not in report["basket"]["selected_isins"]
            assert result["rows"][0]["gate2"]["window_comparable"], result["rows"][0]["isin"]
        else:
            assert result["rows"][0]["isin"] == A.isin


def test_09_export_di_report_precedenti_non_inventa_la_comparabilita():
    import csv
    import io
    report = scouting([A, B], config(10))
    for row in report["ranking"]:
        row["gate2"].pop("window_comparable", None)
    rows = list(csv.DictReader(io.StringIO(api.export_ranking_csv(report))))
    assert rows and all(r["window_comparable"].lower() not in {"true", "1"} for r in rows)


def test_11_bce_storica_anche_in_analisi_manuale(tmp_path, monkeypatch):
    from modules.macro.ecb_macro_client import EcbMacroClient
    from app.etf_scouting import gate2 as g

    cfg = config()
    cfg.reproducibility.as_of_date = "2024-12-20"
    cfg.gate2.risk_free_rate_annual = .01
    monkeypatch.setattr(p, "load_full_ucits_universe", lambda **kw: ([A], "", []))
    obs = [SimpleNamespace(value=1., period="2024-12-19"), SimpleNamespace(value=3., period="2026-12-23")]
    monkeypatch.setattr(EcbMacroClient, "fetch_indicator", lambda *a, **k: obs[-1])
    monkeypatch.setattr(EcbMacroClient, "fetch_indicator_history", lambda *a, **k: obs)
    fetch = g._fetch_ecb_deposit_rate_cached

    def fake_cache(day, path, as_of_iso=None):
        return fetch(day, str(tmp_path / "test.json"), as_of_iso)

    monkeypatch.setattr(g, "_fetch_ecb_deposit_rate_cached", fake_cache)

    def sharpe():
        result = p.analyze_manual_tickers(A.isin, config=cfg, series_override={A.isin: prices(A)})
        return result["ranking"][0]["gate2"]["sharpe"]

    expected = sharpe()
    cfg.gate2.use_ecb_risk_free_rate = True
    assert g.resolve_risk_free_rate(cfg.gate2, as_of=date(2024, 12, 20))[0] == .01
    assert sharpe() == expected


def test_12_manuale_serie_omessa():
    with patch.object(p, "load_full_ucits_universe", return_value=([A], "", [])):
        r = p.analyze_manual_tickers(A.isin, config=config(), series_override={})
    assert r["ranking"][0]["market_data"]["observations"] == 0


def test_12_isin_senza_richiesta_di_sede(tmp_path, monkeypatch):
    etf = replace(A, isin="IE00B4L5Y983", yahoo_tickers=["EUNL.DE"], exchanges=["Xetra", "AEB"])
    dp = ETFScoutingDataProvider(config().data, cache_dir=tmp_path,
                                 yahoo_source=SimpleNamespace(fetch_series=lambda *a, **k: None))
    cached = replace(current(etf), ticker_used="IWDA", exchange_used="AEB")
    monkeypatch.setattr(dp, "_read_cache", lambda *a, **kw: cached)
    monkeypatch.setattr(p, "load_full_ucits_universe", lambda **kw: ([etf], "", []))
    exact = p.analyze_manual_tickers("EUNL.DE", config=config(), provider=dp)["ranking"][0]
    assert exact["market_data"]["observations"] == 0
    generic = p.analyze_manual_tickers(etf.isin, config=config(), provider=dp)["ranking"][0]
    assert generic["market_data"]["observations"] > 0, generic["market_data"]


def test_12_duplicato_con_sede_esplicita(tmp_path, monkeypatch):
    e = replace(A, isin="IE00B8GKDB10", yahoo_tickers=["VHYL.AS", "VHYL.MI"])
    dp = ETFScoutingDataProvider(config().data, cache_dir=tmp_path,
                                 yahoo_source=SimpleNamespace(fetch_series=lambda *a, **k: None))
    cached = replace(current(e), ticker_used="VHYL", exchange_used="AEB")
    monkeypatch.setattr(dp, "_read_cache", lambda *a, **kw: cached)
    monkeypatch.setattr(p, "load_full_ucits_universe", lambda **kw: ([e], "", []))
    for text in ("VHYL.MI, IE00B8GKDB10", "IE00B8GKDB10, VHYL.MI"):
        try:
            r = p.analyze_manual_tickers(text, config=config(), provider=dp)
        except ValueError as exc:
            assert str(exc)
            continue
        assert any(row["input_token"] == "VHYL.MI" and not row["market_data"]["observations"]
                   for row in r["ranking"]), text


def test_14_controvalore_e_avviso_indipendenti_dal_futuro():
    at_date = replace(prices(A), avg_daily_turnover_eur=1000.)
    extended = replace(at_date, points=at_date.points + [PricePoint(TODAY + timedelta(days=2), 100, 100)],
                       avg_daily_turnover_eur=500000.)

    def details(s):
        sliced = v.slice_series_as_of(s, TODAY)
        return sliced.avg_daily_turnover_eur, "liquidita_scambi_bassa" in p._quality_flags(A, sliced)

    assert details(at_date) == details(extended)


def test_16_una_sola_classe_con_indice_non_basta():
    a = replace(A, benchmark_name="Global Horizon Equity USD")
    b = replace(B, income_policy="dist", name="Global Horizon Equity EUR Dist")
    for group, pair in load_pac_pairs([a, b]).items():
        details = pair_details(group, pair)
        assert details["pair_basis"] != "benchmark_verified", details["label"]


def test_21_rendimento_manuale_paniere_misto():
    d = replace(B, income_policy="dist")
    req = BasketPacRequest(isins=["AAA", "BBB"], months=24, amount_eur=400, annual_return_pct=3)
    settings = api.Settings(_env_file=None, ibkr_enabled=False)
    requested = []

    def data(funds, **kwargs):
        requested.extend(e.isin for e in funds)
        return {d.isin: with_distributions(d)}, []

    with patch.object(api, "load_full_ucits_universe", return_value=([A, d], "", [])), \
         patch.object(ETFScoutingDataProvider, "fetch_universe_series", side_effect=data):
        api.simulate_basket_pac_endpoint(req, settings=settings)
    assert requested == [d.isin]


def run_js(filename, check, report=None):
    """Esegue il JS dell'applicazione con DOM minimo e risposte controllate."""
    import json
    import subprocess
    harness = """
const fs = require("node:fs"), vm = require("node:vm");
const code = fs.readFileSync(process.argv[1], "utf8");
const report = JSON.parse(fs.readFileSync(0, "utf8"));
const ids = {}, requests = [], events = [];
function element(){
 const listeners={};
 return {elements:{},querySelectorAll:()=>[],addEventListener:(k,fn)=>listeners[k]=fn,
         emit:(k,detail)=>listeners[k]({detail}),replaceChildren(){},value:"",
         append(){},insertRow:element,insertCell:element};
}
const doc={...element(),getElementById:id=>ids[id]??=element(),createElement:element,
           dispatchEvent:e=>events.push(e.detail)};
doc.getElementById("pacMode").value="plan";
const env={document:doc, URLSearchParams, AbortController,
 CustomEvent:class {constructor(k,v){this.detail=v.detail}},
 FormData:class Data{* [Symbol.iterator](){yield ["amount_eur","400"]}},
 fetch:(url,opts)=>new Promise(resolve=>requests.push({
   url,body:opts?.body ? JSON.parse(opts.body):null,
   respond:data=>resolve({ok:true,json:async()=>data})}))};
const out=data=>console.log(JSON.stringify(data));
const basket=(id,isin)=>doc.emit("etf:basket",{isins:isin,reportId:id});
const answer=(i,n)=>requests[i].respond({etfs:Array(n).fill({}), months:120,
  cashflow_rebalance:{},annual_sell_rebalance:{},assumptions:[]});
"""
    r = subprocess.run(["node", "-e", harness + check, "app/static/js/" + filename],
                       input=json.dumps(report), capture_output=True, text=True, encoding="utf-8", timeout=15)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_01_dist_con_storico_breve_non_eredita_la_probabilita_acc():
    d = replace(B, income_policy="dist")
    series = prices(d, 0)
    q = plan(months=12, annual_yield_pct=4, payouts_per_year=4,
             annual_return_pct=0, bootstrap_simulations=10)
    r = v.evaluate_plan((A, d), {A.isin: prices(A), d.isin: replace(series, points=series.points[-135:])},
                        q, TODAY)
    if "100-dist_cash" in r["bootstrap"]:
        assert r["bootstrap"]["100-dist_cash"]["policy"] == "dist_cash"
        return
    html = run_js("etf_pac.js", """
ids.pacPlanPolicy={value:"dist_cash"};
ids.pacPlanAllocation={value:"100"};
vm.runInNewContext(code.replace('document.addEventListener("DOMContentLoaded",',
    'globalThis.renderForTest=renderPlan; document.addEventListener("DOMContentLoaded",'),env);
env.renderForTest(report);
out(ids.pacPlanInsights.innerHTML || "");
""", r)
    assert "Prob. obiettivo (bootstrap)" not in html, html[-420:]


def test_05_risposte_invertite_e_paniere_vuoto():
    result = run_js("etf_pac.js", """
vm.runInNewContext(code,env);
doc.emit("DOMContentLoaded");
(async()=>{
 basket("A",["A","B"]);
 const first=ids.runBasketPacBtn.emit("click");
 basket("B",["C","D","E"]);
 const last=ids.runBasketPacBtn.emit("click");
 answer(1,3); await last;
 answer(0,2); await first;
 const status=ids.basketPacStatus.textContent;
 basket("C",[]);
 out({status,hidden:ids.basketPacResult.hidden,disabled:ids.runBasketPacBtn.disabled,
      sent:requests.map(q=>[q.body.report_id,q.body.isins])});
})();
""")
    assert result["sent"] == [["A", ["A", "B"]], ["B", ["C", "D", "E"]]]
    assert "3 ETF" in result["status"] and result["hidden"] and result["disabled"], result


def test_05_modifica_durante_richiesta_non_blocca_il_pulsante():
    result = run_js("etf_pac.js", """
vm.runInNewContext(code,env);
doc.emit("DOMContentLoaded");
(async()=>{
 basket("A",["A","B"]);
 const pending=ids.runBasketPacBtn.emit("click");
 ids.pacForm.emit("input");
 answer(0,2); await pending;
 out({hidden:ids.basketPacResult.hidden,disabled:ids.runBasketPacBtn.disabled});
})();
""")
    assert result["hidden"] and not result["disabled"], result


def ricerca_con_risposte_invertite():
    r = scouting([A, B])
    result = run_js("etf_scouting.js", """
vm.runInNewContext(code.replace('document.addEventListener("DOMContentLoaded",',
 'latestReport={report_id:"R"}; globalThis.search=renderRankingTable; document.addEventListener("DOMContentLoaded",'),env);
(async()=>{
 doc.getElementById("searchFilter").value="v";
 const old=env.search();
 ids.searchFilter.value="vanguard";
 const latest=env.search();
 requests[1].respond({rows:[report.ranking[0]],total:1,pac_isins:["NEW"]});await latest;
 requests[0].respond({rows:[],total:0,pac_isins:["OLD"]});await old;
 out({events,html:ids.rankingBody.innerHTML});
})();
""", r)
    return result


def test_19_ultima_ricerca_prevale():
    assert ricerca_con_risposte_invertite()["events"] == [{"reportId": "R", "isins": ["NEW"]}]


def test_10_colonne_fiscali():
    import re
    result = ricerca_con_risposte_invertite()
    template = Path("app/templates/etf_scouting.html").read_text(encoding="utf-8")
    table = template.split('id="rankingTable"', 1)[1].split("</thead>", 1)[0]
    assert len(re.findall(r"<td\b", result["html"])) == len(re.findall(r"<th\b", table))


def test_07_avanzamento_e_convergenza_se_le_risposte_arrivano(tmp_path):
    cfg = config()
    funds = [v.fund(f"F{i:02d}") for i in range(11)]
    base = {e.isin: current(e, 0.05 + k * 0.003) for k, e in enumerate(funds)}
    dp = ETFScoutingDataProvider(cfg.data, cache_dir=tmp_path, yahoo_source=SimpleNamespace(
        fetch_series=lambda e, **kw: base[e.isin]))
    for count in (1, 0):
        r = p.run_etf_scouting(config=cfg, universe_override=funds, provider=dp, force_refresh=True)
        assert r["summary"]["deferred_price_count"] == count
        assert r["summary"]["basket_provisional"] == bool(count)
    expected = scouting(funds, cfg, base)
    assert r["basket"]["selected_isins"] == expected["basket"]["selected_isins"]
    assert [z["isin"] for z in r["ranking"]] == [z["isin"] for z in expected["ranking"]]


def test_08_copertura_completa():
    funds = [replace(e, benchmark_name=e.isin, top_holdings={e.isin: 1.0},
                     sector_weights={e.isin: 1.0}) for e in (A, B)]
    b = scouting(funds)["basket"]
    assert b["verification_level"] == "full" and b["constraints_satisfied"]
    assert not b["unverified_constraints"]


def test_10_netto_assente_in_classifica_paniere_ed_export():
    import csv
    import io
    d = replace(v.fund("CCC"), income_policy="dist")
    report = scouting([A, B, d])
    last = report["ranking"][-1]
    assert last["isin"] == d.isin and last["score_source"] == "tax_unverified"
    assert last["effective_score"] is None and d.isin not in report["basket"]["selected_isins"]
    line = list(csv.DictReader(io.StringIO(api.export_ranking_csv(report))))[-1]
    assert line["score_source"] == "tax_unverified" and line["effective_score_pct"] == ""


def test_13_data_implicita_ed_esplicita():
    s = prices(A, end=date.today() - timedelta(days=90))
    implicit = v.evaluate_gate1(A, s, config().gate1)
    explicit = v.evaluate_gate1(A, s, config().gate1, as_of=date.today())
    assert implicit.status == explicit.status == "needs_review"
