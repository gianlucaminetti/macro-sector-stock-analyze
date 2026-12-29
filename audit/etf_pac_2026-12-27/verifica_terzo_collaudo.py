"""Audit 12. Eseguire dalla radice con Python -B e Node disponibile."""
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
if __name__ == "__main__":
    sys.path.insert(0, str(Path.cwd()))
    raise SystemExit(pytest.main(["-q", "--tb=short", "-p", "no:cacheprovider",
                                  f"--confcutdir={HERE}", str(Path(__file__).resolve())]))

from verifica_post_antigravity import (
    A, config, current, ETFScoutingDataProvider, p, replace, run_js,
)


@pytest.mark.parametrize("first,second", [("VGWD.DE", "VHYL.MI"), ("VHYL.MI", "VGWD.DE")])
def test_12_avviso_visibile_nell_analisi_manuale(tmp_path, first, second):
    fund = replace(A, isin="IE00B8GKDB10", yahoo_tickers=["VGWD.DE", "VHYL.MI"])
    cached = replace(current(fund), ticker_used="VHYL.MI", exchange_used="MIL")
    provider = ETFScoutingDataProvider(config().data, cache_dir=tmp_path,
        yahoo_source=SimpleNamespace(fetch_series=lambda *args, **kw: None))
    with patch.object(p, "load_full_ucits_universe", return_value=([fund], "", [])), \
         patch.object(provider, "_read_cache", return_value=cached):
        report = p.analyze_manual_tickers([first, second], config=config(), provider=provider)
    assert any(first in note and second in note for note in report["provider_notes"])
    visible = run_js("etf_scouting.js", """
doc.querySelector=()=>null;
doc.getElementById("manualTickersInput").value=report.requested_tickers.join(", ");
env.fetch=async()=>({ok:true,json:async()=>report});
vm.runInNewContext(code.replace('document.addEventListener("DOMContentLoaded",',
    'globalThis.runManual=runManualTickers; document.addEventListener("DOMContentLoaded",'),env);
(async()=>{
 await env.runManual();
 out(Object.values(ids).filter(x=>!x.hidden).map(x=>x.textContent||x.innerText||"").join(" "));
})();
""", report)
    assert "Errore" not in visible, visible
    assert "mantenuta la linea " + first in visible and "ignorato " + second in visible, visible
