// Eseguire con node dalla radice. Risposte pilotate senza rete e senza timer.
const vm = require("node:vm");
const test = require("node:test");
const assert = require("node:assert/strict");
const code = require("node:fs").readFileSync("app/static/js/etf_scouting.js", "utf8");
function page(abort = true) {
  const elements = {
    manualTickersInput: {}, manualStatus: {}, manualBody: {querySelectorAll:()=>[]},
    manualAuditDrawer: {}, pacCompareInput: {value:"VHYL.MI"}
  };
  const events = [], pending = [];
  const env = {
    URLSearchParams, AbortController:abort ? AbortController : undefined,
    CustomEvent:class {constructor(type,options){ this.type=type; this.detail=options.detail; }},
    document:{
      getElementById:id=>elements[id], querySelector:()=>null, addEventListener(){},
      dispatchEvent:e=>{if(e.type==="etf:manual") events.push(e.detail.rows);}
    },
    fetch:(url,opts)=>new Promise((resolve,reject)=>pending.push({resolve,reject,signal:opts?.signal}))
  };
  const marker='document.addEventListener("DOMContentLoaded",';
  vm.runInNewContext(code.replace(marker,'Object.assign(globalThis,{runManualTickers,renderManualTable}); '+marker),env);
  function send(token){
    elements.manualTickersInput.value=token;
    const job=env.runManualTickers();
    const req=pending.at(-1);
    return {
      job, signal:req?.signal,
      async finish(ok=true){
        const row={input_token:token,ticker:token,isin:"IE00B8GKDB10",name:token,ter_pct:null,aum_eur_m:null,
          gate1:{status:"manual",history_years:5},gate2:{tracking_difference_pct:null},quality_flags:[]};
        req.resolve({ok,json:async()=>ok ? {ranking:[row],count:1,requested_tickers:[token]} : {detail:"limite"}});
        await job;
      },
      async fail(){req.reject(new Error("offline"));await job;}
    };
  }
  function empty(){
    env.renderManualTable();
    assert.doesNotMatch(elements.manualBody.innerHTML,/data-audit|data-pac-compare|VHYL|VGWD/);
    assert.equal(elements.manualAuditDrawer.hidden,true);
    assert.equal(elements.manualAuditDrawer.innerHTML,"");
    assert.equal(events.at(-1).length,0);
    assert.equal(elements.pacCompareInput.value,"VHYL.MI");
  }
  return {send,empty,elements,events};
}
for(const kind of ["HTTP","rete"]){
  test("attesa, errore "+kind+", riordino e recupero",async()=>{
    const {send,empty,elements,events}=page();
    await send("VHYL.MI").finish();
    assert.match(elements.manualBody.innerHTML,/data-audit/);
    Object.assign(elements.manualAuditDrawer,{hidden:false,innerHTML:"VHYL"});
    const bad=send("TEST");
    empty();
    if(kind==="HTTP") await bad.finish(false); else await bad.fail();
    empty();
    assert.match(elements.manualStatus.textContent,/Errore analisi/);
    await send("VGWD.DE").finish();
    assert.match(elements.manualBody.innerHTML,/data-pac-compare/);
    assert.equal(events.at(-1)[0].token,"VGWD.DE");
  });
}
test("invio vuoto durante una richiesta",async()=>{
  const {send,empty,elements}=page();
  const first=send("VGWD.DE");
  await send("  ").job;
  assert.ok(first.signal.aborted);
  await first.finish();
  empty();
  assert.match(elements.manualStatus.textContent,/Inserisci almeno/);
});
for(const abort of [true,false]){
  test("tre invii fuori ordine, AbortController "+abort,async()=>{
    const {send,events,elements}=page(abort);
    const a=send("A"), b=send("B"), c=send("VHYL.MI");
    if(abort) assert.ok(a.signal.aborted && b.signal.aborted && !c.signal.aborted);
    await c.finish();
    const count=events.length;
    await a.finish();
    await b.fail();
    assert.equal(events.length,count);
    assert.equal(events.at(-1)[0].token,"VHYL.MI");
    assert.match(elements.manualStatus.textContent,/Analizzato 1 ETF manuale \(VHYL.MI\)/);
  });
}
