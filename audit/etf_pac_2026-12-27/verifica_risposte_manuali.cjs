// Eseguire con node dalla radice del progetto. Nessuna chiamata di rete.
const fs = require("node:fs");
const vm = require("node:vm");
const test = require("node:test");
const assert = require("node:assert/strict");
const source = fs.readFileSync("app/static/js/etf_scouting.js", "utf8");
function setup() {
  const elements = {manualTickersInput:{}, manualStatus:{}, manualBody:{querySelectorAll:()=>[]}};
  const events = [];
  const env = {
    URLSearchParams, AbortController,
    CustomEvent: class {constructor(type, opts){this.type=type; this.detail=opts.detail;}},
    document: {
      getElementById:id=>elements[id] || null, querySelector:()=>null,
      addEventListener(){}, dispatchEvent(e){if(e.type==="etf:manual") events.push(e.detail.rows);}
    }
  };
  const marker = 'document.addEventListener("DOMContentLoaded",';
  vm.runInNewContext(source.replace(marker, "globalThis.run=runManualTickers; "+marker), env);
  return {
    elements, events,
    submit(value) {
      elements.manualTickersInput.value = value;
      let finish;
      env.fetch = () => new Promise(resolve=>{finish=resolve;});
      const job = env.run();
      return async (ok=true) => {
        const requested_tickers=value.split(",");
        const ticker=requested_tickers[0];
        const report={count:1, requested_tickers, provider_notes: requested_tickers.length>1 ? ["Conflitto piazza"] : [],
          ranking:[{input_token:ticker, ticker, isin:"IE00B8GKDB10",name:ticker,ter_pct:null,aum_eur_m:null,gate1:{history_years:5},gate2:{tracking_difference_pct:null},quality_flags:[]}]};
        finish({ok, json:async()=>ok ? report : {detail:"Errore di prova"}});
        await job;
      };
    }
  };
}
for (const mode of ["sequenza", "successo tardivo", "errore tardivo"]) {
  test(mode, async()=>{
    const {submit,elements,events}=setup();
    const first=submit("VGWD.DE,VHYL.MI");
    if(mode==="sequenza"){
      await first();
      assert.match(elements.manualStatus.textContent,/Conflitto piazza/);
    }
    await submit("VHYL.MI")();
    const msg=elements.manualStatus.textContent;
    assert.match(msg,/VHYL\.MI/);
    assert.doesNotMatch(msg,/Conflitto/);
    assert.equal(events.at(-1)[0].token,"VHYL.MI");
    const count=events.length;
    if(mode!=="sequenza") await first(mode==="successo tardivo");
    assert.equal(elements.manualStatus.textContent,msg);
    assert.equal(events.length,count);
    assert.equal(events.at(-1)[0].token,"VHYL.MI");
    assert.doesNotMatch(elements.manualBody.innerHTML,/VGWD/);
  });
}

