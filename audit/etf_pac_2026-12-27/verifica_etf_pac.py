"""Prove di regressione offline per Scouting ETF e PAC, 27 dicembre 2026.

Avviare dalla radice dell'applicazione con python -B e il percorso di questo file.
I casi documentano il comportamento atteso.
Non usano database operativi, credenziali o quotazioni esterne.
"""
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import patch

import pytest

if __name__ == "__main__":
    folder = Path(__file__).resolve().parent
    sys.path.insert(0, str(Path.cwd()))
    raise SystemExit(pytest.main([
        "-p", "no:cacheprovider", "-c", "pytest.ini", f"--confcutdir={folder}",
        f"--rootdir={folder}", "-q", "--tb=short", str(Path(__file__).resolve()),
    ]))

from fastapi import HTTPException

from app.api import etf_scouting_routes as api
from app.etf_scouting import gate2, pipeline
from app.etf_scouting.config import Gate1Config, Gate2Config, ScoutingConfig
from app.etf_scouting.data_provider import slice_series_as_of
from app.etf_scouting.gate1 import evaluate_gate1
from app.etf_scouting.models import ETFMetadata, ETFMarketSeries, PricePoint
from app.etf_scouting.pac import pair_details
from app.etf_scouting.pac_plan import (
    BasketPacRequest, PlanRequest, evaluate_plan, evaluate_plan_comparison,
    simulate_basket_pac,
)

TODAY = date(2026, 12, 27)


def fund(symbol, policy="acc"):
    return ETFMetadata(
        isin=symbol, name=f"Test fondo {symbol}", issuer="Test",
        asset_class="equity", strategy="broad_market", area="Mondo",
        currency_hedged_eur=True, listing_currency="EUR", income_policy=policy,
        domicile="Ireland", aum_eur_m=200, ter_pct=0.1, replication="physical",
        exchanges=["Xetra"], yahoo_tickers=[symbol + ".DE"], issuer_verified=True,
        as_of="2018-01-01",
    )


A, B = fund("AAA"), fund("BBB")


def prices(etf, growth=0.15, end=TODAY):
    first = end - timedelta(days=2010)
    pts = []
    for k in range(2010):
        day = first + timedelta(days=k)
        if day.weekday() < 5:
            value = 100 * (1 + growth) ** (k / 365.25)
            pts.append(PricePoint(day, value, value))
    return ETFMarketSeries(
        isin=etf.isin, ticker_used=etf.yahoo_tickers[0], exchange_used="GER",
        source="Test", original_currency="EUR", converted_to_eur=False,
        fx_source=None, fetched_at=end.isoformat(), points=pts,
    )


def plan(**inputs):
    opts = dict(group=A.isin, months=120, amount_eur=400, fractional=True,
                target_eur=56000, max_loss_eur=5000, prudent_return_cap_pct=8,
                commission_eur=0, annual_levy_pct=0, spread_bps=0)
    return PlanRequest(**(opts | inputs))


def simulate(request, growth=0.15):
    return evaluate_plan((A,), {A.isin: prices(A, growth)}, request, TODAY)


def full_result(report):
    return next(x["scenarios"]["base"] for x in report["comparisons"]
                if x["allocation_pct"] == 100 and x["policy"] == "acc")


def test_cap_coerente_fra_principale_e_confronto():
    req = plan()
    report = simulate(req)
    other = evaluate_plan_comparison(B, prices(B), req, TODAY)
    assert report["annual_return_pct"] == other["annual_return_pct"] == 8
    assert full_result(report)["available_eur"] == other["allocations"]["100"]["acc"]["available_eur"]


def test_bootstrap_a_prezzo_costante_considera_i_costi():
    report = simulate(plan(months=12, amount_eur=100, commission_eur=10, target_eur=1150), 0)
    assert full_result(report)["available_eur"] == 1070
    assert report["bootstrap"]["100"]["prob_reach_target_pct"] == 0
    assert report["bootstrap"]["100"]["p50_net_eur"] == 1070


def test_inflazione_rinvio_della_prima_rata():
    outcome = full_result(simulate(plan(start_month=date(2027, 12, 1), months=12, inflation_pct=5)))
    assert outcome["available_real_eur"] == outcome["curve"][-1]["available_real_eur"]


def test_rate_non_investibili_restano_in_cassa():
    req = BasketPacRequest(isins=["AAA", "BBB"], amount_eur=10, months=12,
                           annual_return_pct=0, commission_eur=5, spread_bps=0,
                           annual_levy_pct=0)
    try:
        report = simulate_basket_pac([A, B], {}, req, TODAY)
    except ValueError:
        return  # È accettabile anche rifiutare ordini non eseguibili.
    for mode in ("cashflow_rebalance", "annual_sell_rebalance"):
        result = report[mode]
        assert result["final_net_eur"] + result["trading_cost_eur"] == result["paid_in_eur"]


def test_senza_storico_non_si_supera_un_cap_zero():
    req = BasketPacRequest(isins=["AAA", "BBB"], amount_eur=400, prudent_return_cap_pct=0)
    try:
        result = simulate_basket_pac([A, B], {}, req, TODAY)
    except ValueError:
        return
    assert all(e["annual_return_pct"] <= 0 for e in result["etfs"])


def test_paniere_rifiuta_report_scaduto_e_strumenti_inesistenti(monkeypatch, tmp_path):
    monkeypatch.setattr(api, "REPORT_DATABASE", tmp_path / "empty.db")
    monkeypatch.setattr(api, "load_full_ucits_universe", lambda **kw: ([], "", []))
    monkeypatch.setattr(api.ETFScoutingDataProvider, "fetch_universe_series",
                        lambda *a, **kw: ({}, []))
    req = BasketPacRequest(isins=["ABCNOTREAL", "DEFNOTREAL"], amount_eur=400,
                           report_id="invalid-report")
    with pytest.raises(HTTPException) as ex:
        api.simulate_basket_pac_endpoint(req, settings=api.Settings(_env_file=None, ibkr_enabled=False))
    assert ex.value.status_code in {404, 422}


def test_gate1_rileva_ultimo_prezzo_vecchio_anche_senza_data_esplicita():
    s = prices(A, end=date.today() - timedelta(days=90))
    cfg = Gate1Config(strategy=None)
    assert not evaluate_gate1(A, s, cfg, as_of=date.today()).eligible
    assert not evaluate_gate1(A, s, cfg).eligible


def test_analisi_passata_non_eredita_il_controvalore_futuro():
    s = replace(prices(A), avg_daily_turnover_eur=987654.32)
    old = slice_series_as_of(s, date(2023, 1, 1))
    # La serie di test non contiene volumi da cui ricalcolare la media precedente.
    assert old.avg_daily_turnover_eur is None


def test_bce_rispetta_la_firma_del_client_fmh(tmp_path):
    from modules.macro.ecb_macro_client import EcbMacroClient
    obs = SimpleNamespace(value=Decimal("3.00"), period="2026-12-01")
    with patch.object(EcbMacroClient, "fetch_indicator", autospec=True, return_value=obs):
        rate, source = gate2.resolve_risk_free_rate(
            Gate2Config(use_ecb_risk_free_rate=True), cache_path=tmp_path / "rate.json")
    assert rate == pytest.approx(0.03), source


def one_asset(rate):
    cfg = ScoutingConfig(gate1=Gate1Config(strategy=None), gate2=Gate2Config(use_ecb_risk_free_rate=True))
    cfg.basket.min_etfs = cfg.basket.max_etfs = 1
    with patch.object(pipeline, "resolve_risk_free_rate", return_value=(rate, "test")):
        return pipeline.run_etf_scouting(config=cfg, universe_override=[A], series_override={"AAA": prices(A)})


def test_sharpe_del_paniere_con_un_solo_etf():
    report = one_asset(0.03)
    assert report["basket"]["metrics_gross"]["sharpe"] == report["ranking"][0]["gate2"]["sharpe"]


def test_impronta_include_il_tasso_effettivo():
    high, low = one_asset(0.03), one_asset(0)
    assert high["reproducibility"]["inputs_sha256"] != low["reproducibility"]["inputs_sha256"]


def test_etichetta_della_coppia_senza_benchmark():
    item = pair_details("auto-aaa-bbb", (A, replace(B, income_policy="dist")))
    assert "None" not in item["label"]

def test_solo_liquidita_non_usa_il_bootstrap_del_cento_per_cento():
    data = simulate(plan())
    # Una sola allocazione simulata rende immediatamente riconoscibile lo scambio.
    data["bootstrap"] = {"100": data["bootstrap"]["100"]}
    js = Path("app/static/js/etf_pac.js")
    check = """
const fs = require('node:fs'), vm = require('node:vm');
const source = fs.readFileSync(process.argv[1], 'utf8');
const report = JSON.parse(fs.readFileSync(0, 'utf8'));
function dummy(){return {replaceChildren(){}, append(){},insertRow:dummy,insertCell:dummy,addEventListener(){}}}
const ids={pacPlanPolicy:{value:'acc'},pacPlanAllocation:{value:'0'}};
const doc={addEventListener(){},getElementById:id=>ids[id]??=dummy(),createElement:dummy};
let env={document:doc};
vm.runInNewContext(source.replace('document.addEventListener("DOMContentLoaded",',
    'globalThis.renderForTest=renderPlan; document.addEventListener("DOMContentLoaded",'),env);
env.renderForTest(report);
console.log(ids.pacPlanInsights.innerHTML || '');
"""
    html = subprocess.run(["node", "-e", check, str(js)], input=json.dumps(data),
                          text=True, encoding="utf-8", capture_output=True, check=True).stdout
    assert '100.0%' not in html, html


def test_paniere_senza_benchmark_non_ne_dichiara_la_diversita():
    cfg = ScoutingConfig(gate1=Gate1Config(strategy=None))
    cfg.basket.min_etfs = cfg.basket.max_etfs = 2
    cfg.basket.missing_overlap_policy = "proxy_fallback"
    result = pipeline.run_etf_scouting(
        config=cfg, universe_override=[A, B],
        series_override={"AAA": prices(A), "BBB": prices(B, -0.02)})
    basket = result["basket"]
    assert not any("benchmark distinti" in msg for msg in basket["constraint_warnings"])


def test_ticker_milano_non_accetta_dati_aeb_in_cache(monkeypatch, tmp_path):
    cfg = ScoutingConfig()
    etf = replace(A, yahoo_tickers=["AAA.DE", "AAA.MI"])
    provider = api.ETFScoutingDataProvider(cfg.data, cache_dir=tmp_path)
    wrong = replace(prices(A), ticker_used="AAA", exchange_used="AEB")
    monkeypatch.setattr(pipeline, "load_full_ucits_universe", lambda **kw: ([etf], "", []))
    monkeypatch.setattr(provider, "_read_cache", lambda *a, **kw: wrong)
    monkeypatch.setattr(provider.ibkr_source, "fetch_batch", lambda *a, **kw: ({}, []))
    monkeypatch.setattr(provider.yahoo_source, "fetch_series", lambda *a, **kw: None)
    report = pipeline.analyze_manual_tickers("AAA.MI", config=cfg, provider=provider)
    row = report["ranking"][0]
    assert not row["market_data"]["observations"] or row["market_data"]["exchange_used"] != "AEB"


def test_cambio_paniere_invalida_i_risultati_precedenti():
    js = Path("app/static/js/etf_pac.js")
    check = """
const fs = require('node:fs'), vm = require('node:vm');
const code = fs.readFileSync(process.argv[1], 'utf8');
const ids = {};
function element(){
 const listeners={};
 return {elements:{},querySelectorAll:()=>[],addEventListener:(k,fn)=>listeners[k]=fn,
         emit:(k,detail)=>listeners[k]({detail}),replaceChildren(){},value:''};
}
const doc={...element(),getElementById:id=>ids[id]??=element(),createElement:()=>element()};
doc.getElementById('pacMode').value='plan';
const env={document:doc,FormData:class Data{* [Symbol.iterator](){yield ['amount_eur','400']}},
 fetch:async()=>({ok:true,json:async()=>({etfs:['A','B'],months:120,cashflow_rebalance:{},
 annual_sell_rebalance:{},assumptions:[]})})};
vm.runInNewContext(code,env);
doc.emit('DOMContentLoaded');
(async()=>{
 doc.emit('etf:basket',{isins:['A','B'],reportId:'A'});
 await ids.runBasketPacBtn.emit('click');
 if(ids.basketPacResult.hidden) throw Error('Simulazione A non visualizzata');
 doc.emit('etf:basket',{isins:['C','D','E'],reportId:'B'});
 console.log(JSON.stringify({hidden:ids.basketPacResult.hidden,
   status:ids.basketPacStatus.textContent,subtitle:ids.basketPacSubtitle.textContent}));
})();
"""
    res = subprocess.run(["node", "-e", check, str(js)], text=True,
                         encoding="utf-8", capture_output=True, check=True)
    state = json.loads(res.stdout)
    assert state["hidden"], state


