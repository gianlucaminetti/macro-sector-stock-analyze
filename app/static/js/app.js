const state = { data: null, selectedTicker: null, portfolioSizing: null, portfolioSizingRequest: 0, portfolioMargins: {} };
const $ = (selector) => document.querySelector(selector);
const esc = (value) => String(value ?? "").replace(/[&<>'"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'}[c]));
const pct = (value) => `${Math.round(Number(value) * 100)}%`;
const dateTime = (value) => new Intl.DateTimeFormat('it-IT', {dateStyle:'medium', timeStyle:'short', timeZone:'Europe/Rome'}).format(new Date(value));
const marketNumber = (value, currency) => value == null ? '—' : new Intl.NumberFormat('it-IT', {style:'currency', currency, maximumFractionDigits:2}).format(value);
const NEWS_DISPLAY_RELEVANCE_THRESHOLD = 0.70;

async function api(path, options = {}) {
  const response = await fetch(path, options);
  if (!response.ok) throw new Error((await response.json().catch(() => ({}))).detail || `Errore HTTP ${response.status}`);
  return response.json();
}

function showAlert(message, type = 'warning') {
  const box = $('#alert'); box.hidden = !message; box.textContent = message || ''; box.dataset.type = type;
}

function summarizeProviderAlerts(errors) {
  const historicalLabels = {
    '10359': 'IBKR 10359. Scanner rifiutati',
    '10358': 'IBKR 10358. Richieste di dati fondamentali rifiutate',
    '365': 'IBKR 365. Sottoscrizioni scanner già chiuse o assenti',
  };
  const historicalCounts = new Map();
  const alerts = new Set();
  for (const error of errors) {
    const code = /^IBKR universe (10359|10358|365|2129):/.exec(error)?.[1];
    if (code === '2129') continue;
    if (code) {
      historicalCounts.set(code, (historicalCounts.get(code) || 0) + 1);
    } else {
      alerts.add(error);
    }
  }
  return [
    ...Array.from(historicalCounts, ([code, count]) => `${historicalLabels[code]} (${count}).`),
    ...alerts,
  ];
}

function renderMacro(data) {
  const macro = data.macro || {};
  $('#macroRegime').textContent = macro.regime || 'Evidenza insufficiente';
  $('#macroConfidence').textContent = `Confidenza ${pct(macro.confidence || 0)}`;
  $('#macroClassification').textContent = macro.classification || 'deduzione del sistema';
  $('#macroSupporting').innerHTML = (macro.supporting || []).map(x => `<li>${esc(x)}</li>`).join('') || '<li>Evidenza insufficiente</li>';
  $('#macroContrary').innerHTML = (macro.contrary || []).map(x => `<li>${esc(x)}</li>`).join('') || '<li>Nessun dato verificabile</li>';
  $('#macroIndicators').innerHTML = (macro.indicators || []).map(x => `<div class="indicator"><span>${esc(x.name)}</span><strong>${esc(x.value)} ${esc(x.unit)}</strong><small>${esc(x.date)} · ${esc(x.kind)}</small><small class="trend">${esc(x.trend)} · ${esc(x.source || '')}</small></div>`).join('') || '<div class="empty">Evidenza insufficiente: nessun indicatore macro ufficiale disponibile.</div>';
  renderBusinessCycle(macro.business_cycle || {});
  renderMacroOutlooks(macro);
}

function renderBusinessCycle(cycle) {
  if (cycle.status !== 'disponibile') {
    $('#businessCycle').innerHTML = `<div class="empty">${esc(cycle.label || 'Fase ciclica non determinabile')}. ${esc((cycle.contrary || [])[0] || 'Copertura insufficiente degli indicatori reali.')}</div>`;
    return;
  }
  const phases = ['espansione','recessione','depressione','ripresa'];
  const phaseStrip = phases.map(phase => `<div class="cycle-phase ${cycle.phase === phase ? 'active' : ''}"${cycle.phase === phase ? ' aria-current="true"' : ''}>${esc(phase)}</div>`).join('');
  const short = cycle.short_term || {};
  const medium = cycle.medium_term || {};
  $('#businessCycle').innerHTML = `<div class="cycle-phases" aria-label="Fasi classiche del ciclo economico">${phaseStrip}</div><div class="cycle-current"><div><span class="kind-label">Fase corrente</span><strong>${esc(cycle.label)}</strong><small>Dati ${esc(cycle.date || 'n.d.')} · confidenza ${pct(cycle.confidence)}</small></div><p>${esc(cycle.explanation)}</p></div><div class="cycle-outlooks"><div class="cycle-outlook"><span>Breve termine · 0–6 mesi</span><strong>${esc(short.phase)}</strong><small>confidenza ${pct(short.confidence)}</small><p>${esc(short.explanation)}</p></div><div class="cycle-outlook"><span>Medio termine · 6–18 mesi</span><strong>${esc(medium.phase)}</strong><small>confidenza ${pct(medium.confidence)}</small><p>${esc(medium.explanation)}</p></div></div><details><summary>Evidenze, segnali contrari e metodo</summary><div class="outlook-lists"><div><h4>Evidenze utilizzate</h4><ul>${(cycle.evidence || []).map(value=>`<li>${esc(value)}</li>`).join('')}</ul></div><div><h4>Cautele e segnali contrari</h4><ul>${(cycle.contrary || []).map(value=>`<li>${esc(value)}</li>`).join('') || '<li>Nessun segnale contrario strutturato.</li>'}</ul></div></div><p><small>${esc(cycle.method)}</small></p>${cycle.source_url ? `<a href="${esc(cycle.source_url)}" target="_blank" rel="noopener">${esc(cycle.source)}</a>` : ''}</details>`;
}

function signed(value, suffix = '%') {
  return value == null ? 'n.d.' : `${Number(value) > 0 ? '+' : ''}${Number(value).toFixed(2)}${suffix}`;
}

function outlookText(label, value) {
  return `<div class="outlook-horizon"><span>${esc(label)}</span><p>${esc(value || 'Evidenza insufficiente.')}</p></div>`;
}

function renderMacroOutlooks(macro) {
  const inflation = macro.inflation_analysis || {};
  if (inflation.status === 'disponibile') {
    $('#inflationOutlook').innerHTML = `<div class="outlook-lead"><span class="outlook-regime">${esc(inflation.classification)}</span><strong>${Number(inflation.current).toFixed(2)}%</strong><small>${esc(inflation.date)} · confidenza ${pct(inflation.confidence)}</small></div><p>${esc(inflation.explanation)}</p><div class="outlook-metrics"><div><span>Trend ultimo dato</span><strong>${esc(inflation.trend)}</strong></div><div><span>Variazione media 3 mesi</span><strong>${signed(inflation.three_month_delta, ' p.p.')}</strong></div></div>${outlookText('Breve termine · 0–6 mesi', inflation.short_term)}${outlookText('Medio termine · 6–18 mesi', inflation.medium_term)}<details><summary>Driver, rischi e metodo</summary><div class="outlook-lists"><div><h4>Driver osservati</h4><ul>${(inflation.drivers || []).map(x => `<li>${esc(x)}</li>`).join('')}</ul></div><div><h4>Rischi da monitorare</h4><ul>${(inflation.risks || []).map(x => `<li>${esc(x)}</li>`).join('')}</ul></div></div><small>${esc(inflation.kind)}</small> · <a href="${esc(inflation.source_url)}" target="_blank" rel="noopener">${esc(inflation.source)}</a></details>`;
  } else {
    $('#inflationOutlook').innerHTML = `<div class="empty">${esc(inflation.short_term || 'Evidenza HICP insufficiente.')}</div>`;
  }

  const gold = macro.gold_analysis || {};
  if (gold.status === 'disponibile') {
    const euroPrice = gold.current_eur_oz == null ? 'n.d.' : `${Number(gold.current_eur_oz).toLocaleString('it-IT', {maximumFractionDigits:2})} EUR/oz`;
    $('#goldOutlook').innerHTML = `<div class="outlook-lead gold"><span class="outlook-regime">${esc(gold.trend)}</span><strong>${euroPrice}</strong><small>${Number(gold.current_usd_oz).toLocaleString('it-IT', {maximumFractionDigits:2})} USD/oz · ${esc(gold.date)} · confidenza ${pct(gold.confidence)}</small></div><div class="outlook-metrics three"><div><span>1 mese · EUR</span><strong>${signed(gold.changes_eur?.['1m'])}</strong></div><div><span>3 mesi · EUR</span><strong>${signed(gold.changes_eur?.['3m'])}</strong></div><div><span>12 mesi · EUR</span><strong>${signed(gold.changes_eur?.['12m'])}</strong></div></div><p class="volatility">Volatilità annualizzata osservata: <strong>${gold.annualized_volatility == null ? 'n.d.' : `${Number(gold.annualized_volatility).toFixed(1)}%`}</strong></p>${outlookText('Breve termine · 0–6 mesi', gold.short_term)}${outlookText('Medio termine · 6–18 mesi', gold.medium_term)}<details><summary>Driver, rischi e metodo</summary><div class="outlook-lists"><div><h4>Driver osservati</h4><ul>${(gold.drivers || []).map(x => `<li>${esc(x)}</li>`).join('')}</ul></div><div><h4>Rischi da monitorare</h4><ul>${(gold.risks || []).map(x => `<li>${esc(x)}</li>`).join('')}</ul></div></div><small>${esc(gold.kind)}</small> · <a href="${esc(gold.source_url)}" target="_blank" rel="noopener">${esc(gold.source)}</a></details>`;
  } else {
    $('#goldOutlook').innerHTML = `<div class="empty">${esc(gold.short_term || 'Evidenza sul prezzo dell’oro insufficiente.')}</div>`;
  }
  renderMacroCharts(inflation, gold);
}

function plotLayout(yTitle) {
  return {margin:{l:55,r:22,t:12,b:42},xaxis:{gridcolor:'#e1e7e3'},yaxis:{title:yTitle,gridcolor:'#e1e7e3'},paper_bgcolor:'transparent',plot_bgcolor:'transparent',font:{family:'Segoe UI',color:'#172321'},legend:{orientation:'h',y:-.22}};
}

function renderMacroCharts(inflation, gold) {
  if (!window.Plotly) return;
  const hicp = inflation.history || [];
  if (hicp.length) {
    Plotly.react('inflationChart', [{type:'scatter',mode:'lines+markers',name:'HICP % a/a',x:hicp.map(x=>x.date),y:hicp.map(x=>x.value),line:{color:'#13a17e'}}], plotLayout('% a/a'), {responsive:true,displayModeBar:false});
  } else $('#inflationChart').innerHTML = '<div class="empty">Storico HICP ufficiale non disponibile.</div>';
  const goldRows = gold.history || [];
  if (goldRows.length) {
    Plotly.react('goldChart', [
      {type:'scatter',mode:'lines+markers',name:'USD/oz',x:goldRows.map(x=>x.date),y:goldRows.map(x=>x.usd_oz),line:{color:'#b77516'}},
      {type:'scatter',mode:'lines+markers',name:'EUR/oz',x:goldRows.map(x=>x.date),y:goldRows.map(x=>x.eur_oz),connectgaps:false,line:{color:'#142c3b'}}
    ], plotLayout('prezzo/oz'), {responsive:true,displayModeBar:false});
  } else $('#goldChart').innerHTML = '<div class="empty">Storico ufficiale dell’oro non disponibile.</div>';
}

function renderFundamentals(data) {
  const companies = data.fundamentals?.companies || [];
  const universeCount = Number(data.fundamentals?.ibkr_universe_count || 0);
  const sectorCount = Number(data.fundamentals?.ibkr_sector_count || 0);
  const consensusCount = Number(data.fundamentals?.ibkr_consensus_ranked_count || 0);
  const revisionCount = Number(data.fundamentals?.consensus_revision_comparable_count || 0);
  const historicalCount = Number(data.fundamentals?.historical_company_count || 0);
  const methodology = data.fundamentals?.methodology;
  const regionCounts = data.universe?.region_counts || {};
  const regionSummary = Object.entries(regionCounts).map(([region, count]) => `${region}: ${count}`).join(' · ');
  const labels = {revenue:'Ricavi',net_income:'Utile netto',operating_income:'Reddito operativo',assets:'Attività',equity:'Patrimonio netto',operating_cash_flow:'Cash flow operativo',capital_expenditure:'Capex',diluted_eps:'EPS diluito'};
  const universe = universeCount
    ? `<div class="source-item"><strong>${universeCount} titoli con ratios fondamentali IBKR</strong> · ${sectorCount} settori classificati${regionSummary ? ` · ${esc(regionSummary)}` : ''}<br><strong>Storico annuale SEC:</strong> ${historicalCount} società · <strong>Consensus Refinitiv:</strong> ${consensusCount} titoli nei top scanner · ${revisionCount} revisioni EPS NTM confrontabili<br><small>${esc(methodology || 'Scanner USA/Europa/Cina, consensus Refinitiv e Fundamental Ratios 258.')}</small></div>`
    : `<div class="empty">Universo dinamico IBKR non disponibile: il ranking titoli non viene sostituito con dati demo.</div>`;
  const sec = companies.map(company => {
    const facts = Object.entries(company.facts || {}).filter(([, value]) => value).map(([key, value]) => `<span class="tag" title="${esc(value.form)} · depositato ${esc(value.filed)}">${esc(labels[key] || key)}: ${esc(value.value)} ${esc(value.unit)}</span>`).join('');
    const years = company.history_analysis?.years || [];
    return `<div class="source-item"><strong>${esc(company.name)}</strong> · ${esc(company.symbol)} · ${company.available_fact_count}/8 campi · storico ${years.length ? esc(years.join('–')) : 'insufficiente'}<br><div>${facts || '<span class="tag">nessun fatto normalizzato</span>'}</div><small>${esc(company.limitation)}</small> · <a href="${esc(company.source_url)}" target="_blank" rel="noopener">filing SEC</a></div>`;
  }).join('');
  const secStatus = sec || `<div class="source-item"><small>Integrazione SEC/EDGAR non configurata; il ranking corrente usa i ratios IBKR e dichiara questa limitazione.</small></div>`;
  $('#fundamentalsCoverage').innerHTML = universe + secStatus;
}

function renderEtfs(data) {
  const rows = data.etfs || [];
  $('#etfList').innerHTML = rows.map(x => {
    const marketStatus = x.status === 'disponibile'
      ? `${marketNumber(x.price, x.currency)} · ${esc(x.price_date)}`
      : 'quotazione IBKR non disponibile';
    return `<article class="card etf-card"><div class="etf-card-head"><div><span class="sector-rank">SETTORE #${x.sector_rank}</span><h3>${esc(x.sector)}</h3></div><span class="score-pill">${Number(x.opportunity_score).toFixed(1)}</span></div><h4>${esc(x.symbol)} · ${esc(x.name)}</h4><p>${marketStatus}</p><div class="etf-metrics"><div><span>TER</span><strong>${Number(x.ter_pct).toFixed(2)}%</strong></div><div><span>Efficienza</span><strong>${Number(x.efficiency_score).toFixed(1)}/100</strong></div><div><span>3 mesi</span><strong>${signed(x.return_3m_pct)}</strong></div><div><span>1 anno</span><strong>${signed(x.return_1y_pct)}</strong></div><div><span>Volatilità</span><strong>${x.annualized_volatility_pct == null ? 'n.d.' : `${Number(x.annualized_volatility_pct).toFixed(1)}%`}</strong></div><div><span>Esposizione</span><strong>${esc(x.exposure)}</strong></div></div><p><span class="tag">UCITS</span><span class="tag">${esc(x.income_use)}</span><span class="tag">ISIN ${esc(x.isin)}</span></p><small>${esc(x.kind)}</small><p><a href="${esc(x.source_url)}" target="_blank" rel="noopener">Scheda ufficiale iShares</a></p></article>`;
  }).join('') || '<div class="card empty">Nessun ETF UCITS associato ai settori favoriti correnti.</div>';
  $('#etfMethodology').textContent = data.etf_methodology || '';
}

function renderRisks(data) {
  $('#riskMap').innerHTML = (data.geopolitical_risks || []).map(x => {
    const sectors = (x.affected || []).map(name => `<span class="tag">${esc(name)} · effetto ${Number(x.sector_effects?.[name] ?? 50).toFixed(0)}/100</span>`).join('');
    const evidence = (x.evidence || []).map(item => `<li><a href="${esc(item.url)}" target="_blank" rel="noopener">${esc(item.title)}</a><small>${esc(item.source)} · ${esc((item.published_at || '').slice(0,10))}</small></li>`).join('');
    return `<article class="risk-card ${x.level === 'alto' ? 'high' : x.level === 'medio' ? 'medium' : 'low'}"><div class="risk-top"><span class="level">Rischio ${esc(x.level)}</span><span class="score-pill">${Number(x.score).toFixed(1)}</span></div><h3>${esc(x.area)}</h3><p><strong>${esc(x.event)}</strong></p><p>${esc(x.summary)}</p><div>${sectors}</div><p class="risk-mechanism"><strong>Trasmissione:</strong> ${esc(x.mechanism)}</p><div class="risk-meta">Confidenza ${pct(x.confidence)} · ${x.event_count} evidenze · ${x.source_count} fonti · aggiornato ${esc((x.as_of || '').slice(0,10))}</div><details><summary>Evidenze istituzionali</summary><ul class="risk-evidence">${evidence}</ul></details><small>${esc(x.kind)}</small></article>`;
  }).join('') || '<div class="card empty">Evidenza insufficiente: nessun evento geopolitico classificabile nelle fonti istituzionali.</div>';
}

function sectorCard(x) {
  return `<div class="sector-summary"><header><strong>${esc(x.name)}</strong><span class="score-pill">${x.score.toFixed(1)}</span></header><p>${esc(x.drivers.join(' · '))}</p><small>${esc(x.evidence_status)} · confidenza ${pct(x.confidence)}</small></div>`;
}

function renderSectors(data) {
  const items = data.sectors || [];
  $('#sectorRows').innerHTML = items.map(x => `<tr><td><strong>${esc(x.name)}</strong><br><small>${esc(x.industry)}</small></td><td><span class="score-pill">${x.score.toFixed(1)}</span></td><td>${pct(x.confidence)}</td><td><span class="trend-spark" title="${esc(x.trend.join(', '))}">${x.trend.map((v,i,a) => i && v >= a[i-1] ? '╱' : '╲').join('')}</span></td></tr>`).join('');
  if (!items.length) $('#sectorRows').innerHTML = '<tr><td colspan="4">Evidenza insufficiente: ranking settoriale reale non ancora disponibile.</td></tr>';
  $('#favoredSectors').innerHTML = (data.favored_sectors || []).map(sectorCard).join('') || '<div class="empty">Nessuna classificazione reale disponibile.</div>';
  $('#penalizedSectors').innerHTML = (data.penalized_sectors || []).map(sectorCard).join('') || '<div class="empty">Nessuna classificazione reale disponibile.</div>';
  $('#sectorFilter').innerHTML = '<option value="all">Tutti i settori</option>' + items.map(x => `<option value="${esc(x.id)}">${esc(x.name)}</option>`).join('');
  if (window.Plotly && items.length) {
    Plotly.newPlot('sectorChart', [{type:'bar', orientation:'h', x:[...items].reverse().map(x=>x.score), y:[...items].reverse().map(x=>x.name), marker:{color:[...items].reverse().map(x=>x.score),colorscale:[[0,'#b55345'],[.5,'#e0b84f'],[1,'#0a8067']],cmin:0,cmax:100},hovertemplate:'%{y}: %{x:.1f}<extra></extra>'}], {margin:{l:120,r:20,t:10,b:35},xaxis:{range:[0,100],gridcolor:'#e1e7e3'},paper_bgcolor:'transparent',plot_bgcolor:'transparent',font:{family:'Segoe UI',color:'#172321'}},{responsive:true,displayModeBar:false});
  } else { $('#plotFallback').hidden = false; }
}

function renderStocks(data) {
  const sector = $('#sectorFilter').value;
  const items = (data.stocks || []).filter(x => sector === 'all' || x.sector_id === sector);
  const visibleSectors = (data.sectors || []).filter(x => sector === 'all' || x.id === sector);
  $('#stockList').innerHTML = visibleSectors.map(sectorItem => {
    const members = items.filter(x => x.sector_id === sectorItem.id);
    if (!members.length) return '';
    const cards = members.map(x => `<button class="stock-card ${state.selectedTicker===x.ticker?'active':''}" data-ticker="${esc(x.ticker)}"><header><span><b>#${x.rank_in_sector}</b> ${esc(x.company)}</span><span class="score-pill">${x.score.toFixed(1)}</span></header><div class="stock-card-meta"><span>${esc(x.profile?.label || 'Bilanciato')}</span><small>${esc(x.region_label || x.region || '')} · ${esc(x.ticker)} · ${esc(x.exchange)}</small></div><div class="stock-components"><small>Qualità <b>${x.components.quality.toFixed(0)}</b></small><small>Crescita <b>${x.components.growth.toFixed(0)}</b></small><small>Valutazione <b>${x.components.valuation.toFixed(0)}</b></small><small>Storico <b>${x.historical_fundamentals?.status === 'disponibile' ? Number(x.components.history).toFixed(0) : 'n.d.'}</b></small><small>Consensus <b>${Number(x.components.consensus ?? x.components.catalysts ?? 50).toFixed(0)}</b></small></div></button>`).join('');
    return `<section class="stock-sector-group"><div class="stock-sector-heading"><div><span class="sector-rank">SETTORE #${sectorItem.rank || members[0].sector_rank}</span><h3>${esc(sectorItem.name)}</h3></div><div><span class="score-pill">${sectorItem.score.toFixed(1)}</span><small>${members.length} titoli selezionati</small></div></div>${cards}</section>`;
  }).join('') || '<div class="card empty">Nessun titolo supera i filtri correnti.</div>';
  document.querySelectorAll('.stock-card').forEach(button => button.addEventListener('click', () => selectStock(button.dataset.ticker)));
  renderPeerMatrix(data);
  if (!state.selectedTicker && items[0]) selectStock(items[0].ticker);
  else if (state.selectedTicker) renderStockDetail(items.find(x => x.ticker === state.selectedTicker) || items[0]);
}

function renderPeerMatrix(data) {
  const filter = $('#peerSectorFilter');
  const sectors = data.sectors || [];
  const previous = filter.value;
  filter.innerHTML = sectors.map(x => `<option value="${esc(x.id)}">${esc(x.name)}</option>`).join('');
  const selectedStock = (data.stocks || []).find(x => x.ticker === state.selectedTicker);
  filter.value = sectors.some(x => x.id === previous) ? previous : (selectedStock?.sector_id || sectors[0]?.id || '');
  const rows = (data.stocks || []).filter(x => x.sector_id === filter.value);
  const columns = [
    {key:'pe',label:'P/E',better:'low',format:v=>`${v.toFixed(2)}x`},
    {key:'ev_ebitda',label:'EV/EBITDA',better:'low',format:v=>`${v.toFixed(2)}x`},
    {key:'roic',label:'ROIC / ROI TTM',better:'high',format:v=>`${v.toFixed(2)}%`},
    {key:'operating_margin',label:'Margine operativo',better:'high',format:v=>`${v.toFixed(2)}%`},
    {key:'revenue_cagr_3y',label:'CAGR ricavi 3a',better:'high',format:v=>`${v.toFixed(2)}%`},
    {key:'geopolitical_risk',label:'Rischio geopolitico',better:'low',format:v=>`${v.toFixed(1)}/100`},
    {key:'global_score',label:'Score globale',better:'high',format:v=>v.toFixed(1)}
  ];
  const valueOf = (stock, key) => key === 'global_score' ? Number(stock.score) : stock.peer_metrics?.[key];
  const best = Object.fromEntries(columns.map(column => {
    const values = rows.map(stock => valueOf(stock, column.key)).filter(Number.isFinite);
    return [column.key, values.length ? (column.better === 'low' ? Math.min(...values) : Math.max(...values)) : null];
  }));
  $('#peerMatrix').innerHTML = rows.length ? `<table class="peer-matrix"><thead><tr><th>Titolo</th>${columns.map(x=>`<th>${esc(x.label)}</th>`).join('')}</tr></thead><tbody>${rows.map(stock => `<tr data-peer-ticker="${esc(stock.ticker)}"><td><strong>${esc(stock.company)}</strong><br><small>${esc(stock.ticker)}</small></td>${columns.map(column => { const raw=valueOf(stock,column.key); const valid=Number.isFinite(raw); return `<td class="${valid && raw === best[column.key] ? 'best-cell' : ''}">${valid ? column.format(Number(raw)) : 'n.d.'}</td>`; }).join('')}</tr>`).join('')}</tbody></table>` : '<div class="empty">Nessun peer disponibile nel settore.</div>';
  document.querySelectorAll('[data-peer-ticker]').forEach(row => row.addEventListener('click', () => selectStock(row.dataset.peerTicker)));
}

function selectStock(ticker) { state.selectedTicker = ticker; renderStocks(state.data); }
function renderStockDetail(x) {
  if (!x) { $('#stockDetail').innerHTML = '<div class="empty">Nessun titolo selezionato.</div>'; return; }
  state.selectedTicker = x.ticker;
  const scenarios = Object.entries(x.scenarios || {}).map(([name,s]) => `<div class="scenario"><small>${esc(name)}</small><strong>${s.probability}% <em>stima</em></strong><span>${esc(s.text)}</span></div>`).join('');
  const componentLabels = {quality:'qualità',growth:'crescita',valuation:'valutazione',catalysts:'consensus Refinitiv',moat:'solidità competitiva',momentum:'momentum',sector_fit:'forza settore'};
  const audit = (x.score_explanation || []).map(a => `<div class="audit-row"><span>${esc(componentLabels[a.component] || a.component)}</span><span>${a.value}</span><span>${Math.round(a.weight*100)}%</span><strong>${a.contribution}</strong></div>`).join('');
  const price = x.price == null ? 'non disponibile' : marketNumber(x.price, x.currency || 'EUR');
  const marketCap = x.market_cap_m == null ? 'non disponibile' : `${Number(x.market_cap_m).toLocaleString('it-IT')} M ${esc(x.currency || '')}`;
  const catalysts = (x.catalysts || []).map(v => typeof v === 'string' ? `<span class="tag">${esc(v)}</span>` : `<span class="tag">${esc(v.expected_date)} · ${esc(v.event)}</span>`).join('') || '<span class="tag">nessun catalizzatore verificato</span>';
  const consensus = x.analyst_consensus || {};
  const consensusRanks = (consensus.metrics || []).map(item => `<span class="tag">${esc(item.label)} · rank #${item.rank}/${item.scan_limit}</span>`).join('') || '<span class="tag">nessun posizionamento nei top scanner</span>';
  const revision = consensus.revision;
  const revisionText = revision ? `${signed(revision.delta_pct)} · ${esc(revision.direction)} vs run #${revision.previous_run_id}` : 'non ancora confrontabile';
  const forwardEps = consensus.forward_eps_ntm == null ? 'n.d.' : Number(consensus.forward_eps_ntm).toFixed(3);
  const forwardPe = consensus.forward_pe == null ? 'n.d.' : `${Number(consensus.forward_pe).toFixed(2)}x`;
  const consensusPanel = `<h3>Consensus analisti Refinitiv</h3><div class="metric-row"><div><span>Segnale relativo</span><strong>${Number(consensus.score ?? 50).toFixed(1)}/100</strong></div><div><span>EPS atteso · prossimi 12 mesi</span><strong>${forwardEps}</strong></div><div><span>P/E forward derivato</span><strong>${forwardPe}</strong></div><div><span>Revisione EPS NTM</span><strong>${revisionText}</strong></div></div><div>${consensusRanks}</div><p class="section-note">${esc(consensus.kind || 'Rank scanner regionale.')} ${esc(consensus.limitation || '')}</p>`;
  const historical = x.historical_fundamentals || {};
  const annualRows = (x.fundamental_history || []).map(row => {
    const fact = key => row.facts?.[key]?.value;
    const compact = value => value == null ? 'n.d.' : Number(value).toLocaleString('it-IT', {notation:'compact', maximumFractionDigits:2});
    const revenue = fact('revenue'), income = fact('net_income'), cash = fact('operating_cash_flow'), capex = fact('capital_expenditure');
    const margin = revenue && income != null ? income / revenue * 100 : null;
    const fcf = cash != null && capex != null ? cash - capex : null;
    return `<tr><td>${row.fiscal_year}</td><td>${compact(revenue)}</td><td>${compact(income)}</td><td>${margin == null ? 'n.d.' : `${margin.toFixed(1)}%`}</td><td>${compact(fcf)}</td><td>${fact('diluted_eps') == null ? 'n.d.' : Number(fact('diluted_eps')).toFixed(2)}</td></tr>`;
  }).join('');
  const hm = historical.metrics || {};
  const historyPanel = historical.status === 'disponibile'
    ? `<h3>Evoluzione fondamentali · ${esc((historical.years || []).join('–'))}</h3><div class="metric-row"><div><span>Solidità storica</span><strong>${Number(historical.quality_score).toFixed(1)}/100</strong></div><div><span>Crescita storica</span><strong>${Number(historical.growth_score).toFixed(1)}/100</strong></div><div><span>CAGR ricavi</span><strong>${signed(hm.revenue_cagr_pct)}</strong></div><div><span>FCF positivo</span><strong>${hm.positive_fcf_years}/${hm.fcf_years} esercizi</strong></div></div><div id="stockFundamentalChart" class="fundamental-chart" aria-label="Grafico fondamentali annuali SEC XBRL"></div><div class="table-wrap history-table"><table><thead><tr><th>Esercizio</th><th>Ricavi</th><th>Utile</th><th>Margine netto</th><th>FCF</th><th>EPS</th></tr></thead><tbody>${annualRows}</tbody></table></div><p class="section-note">${esc(historical.limitation)} Fonte: SEC EDGAR XBRL.</p>`
    : `<h3>Evoluzione fondamentali</h3><div class="notice">Storico annuale verificabile insufficiente per incidere sul ranking. Il punteggio storico resta neutrale.</div>`;
  const localRisk = x.local_llm_risk_summary;
  const localRiskPanel = localRisk
    ? `<h3>Fattori di rischio SEC 10-K · sintesi Ollama locale</h3><p>${esc(localRisk.summary)}</p><div class="two-col"><div><h4>Fattori estratti</h4><ul>${(localRisk.factors || []).map(value=>`<li>${esc(value)}</li>`).join('')}</ul></div><div><h4>Incertezze dichiarate</h4><ul>${(localRisk.uncertainties || []).map(value=>`<li>${esc(value)}</li>`).join('') || '<li>Nessuna indicata dal modello.</li>'}</ul></div></div><p class="section-note">Sintesi linguistica locale, non usata nello scoring. ${localRisk.source_url ? `<a href="${esc(localRisk.source_url)}" target="_blank" rel="noopener">Verificare il filing SEC originale</a>.` : 'Verificare sempre il filing SEC originale.'}</p>`
    : '';
  const dataKind = x.demo ? 'DATI DEMO' : 'DATI REALI IBKR';
  $('#stockDetail').innerHTML = `<div class="stock-title"><div><p class="eyebrow">SETTORE #${x.sector_rank} · TITOLO #${x.rank_in_sector} · ${dataKind}</p><h2>${esc(x.company)}</h2><span>${esc(x.region_label || x.region || '')} · ${esc(x.ticker)} · ${esc(x.exchange)} · ${esc(x.industry)}</span><p><span class="tag">${esc(x.profile?.label || 'Bilanciato')}</span> ${esc(x.profile?.description || '')}</p></div><div><span class="big-score">${x.score.toFixed(1)}</span><small>/100</small></div></div><p class="selection-reason"><strong>Perché è in shortlist:</strong> ${esc(x.selection_reason)}</p><div class="metric-row"><div><span>Prezzo di riferimento</span><strong>${price} · ${esc(x.price_date)}</strong></div><div><span>Capitalizzazione</span><strong>${marketCap}</strong></div><div><span>Confidenza</span><strong>${pct(x.confidence)}</strong></div></div><h3>Tesi quantitativa</h3><p>${esc(x.thesis)}</p><div class="two-col"><div><h4>Elementi probatori</h4><ul>${(x.evidence || []).slice(0,5).map(v=>`<li>${esc(v)}</li>`).join('')}</ul></div><div><h4>Rischi e controargomentazioni</h4><ul>${(x.risks || []).slice(0,5).map(v=>`<li>${esc(v)}</li>`).join('')}</ul></div></div><h3>Scenari</h3><div class="scenario-grid">${scenarios}</div><h3>Catalizzatori verificati</h3>${catalysts}<h3>Condizioni di invalidazione</h3><ul>${(x.invalidation || []).map(v=>`<li>${esc(v)}</li>`).join('')}</ul><details><summary>Audit punteggio: lordo ${x.gross_score.toFixed(1)} − penalità ${x.penalty.toFixed(1)}</summary><div class="audit-list"><div class="audit-row"><b>Componente</b><b>Valore</b><b>Peso</b><b>Contributo</b></div>${audit}</div><p><strong>Penalità:</strong> ${(x.penalties || []).map(v=>`${esc(v.reason)} (−${v.points})`).join(', ') || 'nessuna'}.</p><p><strong>Dati da aggiornare:</strong> ${esc((x.data_to_update || []).join(', '))}. <strong>Mancanti:</strong> ${esc((x.missing_data || []).join(', ') || 'nessuno')}.</p></details>`;
  const primaryMetrics = $('#stockDetail .metric-row');
  if (primaryMetrics) primaryMetrics.insertAdjacentHTML('afterend', consensusPanel + historyPanel + localRiskPanel);
  renderFundamentalChart(x);
  const catalystHeading = [...document.querySelectorAll('#stockDetail h3')].find(node => node.textContent === 'Catalizzatori verificati');
  if (catalystHeading) catalystHeading.textContent = 'Segnali consensus e catalizzatori verificati';
}

function renderFundamentalChart(stock) {
  const target = $('#stockFundamentalChart');
  if (!target || !window.Plotly) return;
  const rows = stock.fundamental_history || [];
  const fact = (row, key) => row.facts?.[key]?.value ?? null;
  const years = rows.map(row => row.fiscal_year);
  const revenue = rows.map(row => fact(row, 'revenue'));
  const cash = rows.map(row => fact(row, 'operating_cash_flow'));
  const netMargin = rows.map((row,index) => revenue[index] && fact(row,'net_income') != null ? fact(row,'net_income') / revenue[index] * 100 : null);
  const operatingMargin = rows.map((row,index) => revenue[index] && fact(row,'operating_income') != null ? fact(row,'operating_income') / revenue[index] * 100 : null);
  Plotly.react(target, [
    {type:'scatter',mode:'lines+markers',name:'Ricavi',x:years,y:revenue,line:{color:'#0a6956'}},
    {type:'scatter',mode:'lines+markers',name:'Cash flow operativo',x:years,y:cash,line:{color:'#142c3b'}},
    {type:'scatter',mode:'lines+markers',name:'Margine operativo %',x:years,y:operatingMargin,yaxis:'y2',connectgaps:false,line:{color:'#b77516'}},
    {type:'scatter',mode:'lines+markers',name:'Margine netto %',x:years,y:netMargin,yaxis:'y2',connectgaps:false,line:{color:'#a83e35',dash:'dot'}}
  ], {margin:{l:65,r:55,t:15,b:45},xaxis:{dtick:1,gridcolor:'#e1e7e3'},yaxis:{title:'valore XBRL',gridcolor:'#e1e7e3'},yaxis2:{title:'margine %',overlaying:'y',side:'right',showgrid:false},paper_bgcolor:'transparent',plot_bgcolor:'transparent',font:{family:'Segoe UI',color:'#172321'},legend:{orientation:'h',y:-.22}}, {responsive:true,displayModeBar:false});
}

function renderNews(data) {
  const relevantNews = (data.news || []).filter(x => Number(x.decayed_relevance || 0) > NEWS_DISPLAY_RELEVANCE_THRESHOLD);
  $('#newsList').innerHTML = relevantNews.map(x => { const llm=x.local_llm_summary; return `<article class="news-card"><div class="meta"><span>${esc(x.category)}</span><span>Ril. ${Math.round((x.decayed_relevance || 0)*100)}%</span></div><h3>${esc(x.title)}</h3><p>${esc(x.summary)}</p>${llm ? `<div class="notice"><strong>Sintesi Ollama locale</strong><p>${esc(llm.summary)}</p><ul>${(llm.factors || []).map(value=>`<li>${esc(value)}</li>`).join('')}</ul><small>Non usata nello scoring; nessun sentiment generato.</small></div>` : ''}<small>Evento: ${esc((x.event_at || '').slice(0,10))} · Pubblicazione: ${esc((x.published_at || '').slice(0,10))}</small><p><a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.source)}</a> · affidabilità ${pct(x.source_reliability)}</p>${(x.related_urls || []).length ? `<span class="tag">${x.related_urls.length} duplicato collegato</span>` : ''}</article>`; }).join('') || '<div class="card empty">Nessuna news con rilevanza superiore al 70% nel run corrente.</div>';
}

function renderQuality(data) {
  const q = data.quality || {};
  $('#qualityContent').innerHTML = `<p>${esc(q.note || '')}</p><label>Completezza ${data.demo ? 'fixture' : 'dati reali'} <strong>${pct(q.completeness || 0)}</strong></label><div class="quality-meter"><div style="width:${(q.completeness||0)*100}%"></div></div><h3>Dati mancanti</h3><div>${(data.missing_data || []).map(x=>`<span class="tag">${esc(x)}</span>`).join('')}</div><h3>Provider</h3>${(data.provider_catalog||[]).map(x=>`<div class="source-item"><strong>${esc(x.name)}</strong> · ${esc(x.state)}<br><small>${esc(x.kind)} — ${esc(x.limitation)}</small></div>`).join('')}`;
  $('#sourceList').innerHTML = '<h3>Fonti usate</h3>' + (data.sources || []).map(x => `<div class="source-item"><a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.name)}</a><br><small>${esc(x.source_type)} · acquisita ${dateTime(x.accessed_at)}${x.demo?' · DEMO':''}</small></div>`).join('');
}

async function renderHistory() {
  const [history, backtest] = await Promise.all([api('/api/history?limit=8'), api('/api/backtest')]);
  $('#historyList').innerHTML = history.map(x => `<div class="history-item"><strong>#${x.id}</strong> · ${dateTime(x.created_at)} · ${esc(x.status)}<br><small>${esc(x.algorithm_version)} · ${esc(x.mode)} · mancanti: ${x.missing_data.length}</small></div>`).join('');
  const metrics = backtest.executed ? `<div class="metric-row"><div><span>Total Return</span><strong>${signed(backtest.metrics.total_return*100)}</strong></div><div><span>Hit Rate vs benchmark</span><strong>${pct(backtest.metrics.hit_rate)}</strong></div><div><span>Max Drawdown</span><strong>${signed(backtest.metrics.max_drawdown*100)}</strong></div><div><span>Excess Return</span><strong>${signed(backtest.metrics.excess_return*100)}</strong></div></div>` : '';
  $('#backtestBox').innerHTML = `<strong>${esc(backtest.status)}</strong><br>${esc(backtest.reason)}${metrics}<br><small>Look-ahead: ${esc(backtest.bias_controls.look_ahead)}</small>`;
}

function fillSettings(settings) {
  const form = $('#settingsForm'); Object.entries(settings).forEach(([key,value]) => { if (form.elements[key] && typeof value !== 'object') form.elements[key].value = value; });
  const labels = {catalysts:'consensus_refinitiv'};
  $('#weightsView').innerHTML = [...Object.entries(settings.sector_weights).map(([k,v])=>`<div class="weight-row"><span>Settore · ${esc(k)}</span><strong>${pct(v)}</strong></div>`),...Object.entries(settings.stock_weights).map(([k,v])=>`<div class="weight-row"><span>Titolo · ${esc(labels[k] || k)}</span><strong>${pct(v)}</strong></div>`)].join('');
}

function renderPortfolio(data) {
  const portfolio = data.portfolio_hypothesis;
  if (!portfolio) {
    $('#portfolioSummary').innerHTML = '<div class="empty">Ipotesi non disponibile per il run corrente.</div>';
    return;
  }
  const allocations = portfolio.allocations || [];
  const mix = portfolio.asset_mix || {};
  const invested = Number(mix.stock || 0) + Number(mix.sector_etf || 0);
  const positionCount = allocations.filter(item => !['reserve','gold'].includes(item.kind)).length;
  const largestSector = Object.entries(portfolio.sector_mix || {}).find(([name]) => !['Riserva','Copertura reale'].includes(name)) || ['n.d.', 0];
  $('#portfolioSummary').innerHTML = `<div class="portfolio-overview"><div class="portfolio-profile"><span class="kind-label">${esc(portfolio.status)}</span><strong>Profilo ${esc(portfolio.profile)}</strong><small>Valuta ${esc(portfolio.reference_currency)} · dati ${esc((portfolio.as_of || '').slice(0,10))}</small></div><div class="portfolio-stat"><span>Azioni + ETF</span><strong>${invested.toFixed(1)}%</strong><small>${positionCount} posizioni ipotetiche</small></div><div class="portfolio-stat"><span>Riserva</span><strong>${Number(mix.reserve || 0).toFixed(1)}%</strong><small>buffer prudenziale</small></div><div class="portfolio-stat"><span>Oro</span><strong>${Number(mix.gold || 0).toFixed(1)}%</strong><small>copertura condizionale</small></div><div class="portfolio-stat"><span>Settore maggiore</span><strong>${Number(largestSector[1]).toFixed(1)}%</strong><small>${esc(largestSector[0])}</small></div></div>`;

  const inputs = portfolio.inputs || {};
  const constraints = portfolio.constraints || {};
  $('#portfolioInputs').innerHTML = `<div class="portfolio-input-grid"><div class="portfolio-input"><span>Regime macro</span><strong>${esc(inputs.macro_regime || 'non determinabile')}</strong><small>confidenza ${pct(inputs.macro_confidence || 0)}</small></div><div class="portfolio-input"><span>Qualità dati</span><strong>${pct(inputs.data_completeness || 0)}</strong><small>buffer aggiuntivo ${Number(constraints.quality_buffer_pct || 0).toFixed(1)}%</small></div><div class="portfolio-input"><span>Rischio geopolitico massimo</span><strong>${Number(inputs.max_geopolitical_risk || 0).toFixed(1)}/100</strong><small>overlay di concentrazione</small></div><div class="portfolio-input"><span>Oro</span><strong>${esc(inputs.gold_trend || 'non disponibile')}</strong><small>trend osservato, non target</small></div><div class="portfolio-input"><span>Strumenti quotati</span><strong>${constraints.selected_quoted_instruments || 0}/${constraints.eligible_quoted_instruments || 0}</strong><small>riduzione deterministica ${constraints.instrument_reduction_pct || 0}%</small></div><div class="portfolio-input"><span>Universo usato</span><strong>${inputs.stock_count || 0} titoli · ${inputs.etf_count || 0} ETF</strong><small>${inputs.sector_count || 0} settori</small></div><div class="portfolio-input"><span>Contesto news</span><strong>${inputs.high_relevance_news_count || 0}/${inputs.news_count || 0} ad alta rilevanza</strong><small>nessuna direzione inventata</small></div></div><h4>Limiti di concentrazione</h4><p><span class="tag">Titolo max ${constraints.max_stock_pct}%</span><span class="tag">ETF max ${constraints.max_etf_pct}%</span><span class="tag">Settore max ${constraints.max_sector_pct}%</span></p><details><summary>Metodo, audit e condizioni di ribilanciamento</summary><p>${esc(portfolio.audit?.method)}</p><h4>Condizioni di ribilanciamento</h4><ul>${(portfolio.rebalance_triggers || []).map(value=>`<li>${esc(value)}</li>`).join('')}</ul><h4>Limiti del modello</h4><ul>${(portfolio.limitations || []).map(value=>`<li>${esc(value)}</li>`).join('')}</ul><small>Rendimenti attesi usati: no · LLM usato: no · ordini generati: no.</small></details>`;
  $('#portfolioDisclaimer').textContent = portfolio.disclaimer;
  $('#portfolioCapitalCurrency').textContent = portfolio.reference_currency;
  renderPortfolioAllocation(portfolio, null);
  void updatePortfolioSizing();

  if (window.Plotly && allocations.length) {
    Plotly.react('portfolioChart', [{type:'pie',hole:.52,labels:allocations.map(item=>item.symbol || item.name),values:allocations.map(item=>item.weight_pct),textinfo:'label+percent',hovertemplate:'%{label}: %{value:.2f}%<extra></extra>',marker:{line:{color:'#fff',width:2}}}], {margin:{l:10,r:10,t:10,b:10},paper_bgcolor:'transparent',font:{family:'Segoe UI',color:'#172321'},showlegend:false}, {responsive:true,displayModeBar:false});
  } else {
    $('#portfolioChart').innerHTML = '<div class="empty">Grafico non disponibile; consultare la tabella dei pesi.</div>';
  }
}

function renderPortfolioAllocation(portfolio, sizing) {
  const allocations = portfolio.allocations || [];
  const currency = portfolio.reference_currency || 'EUR';
  const defaultMargin = Number($('#portfolioDefaultMargin')?.value) || 100;
  const kindLabels = {stock:'Titolo',sector_etf:'ETF settoriale',gold:'Oro',reserve:'Riserva'};
  const tradingViewUrl = item => {
    if (!item.symbol || !['stock', 'sector_etf'].includes(item.kind)) return null;
    const symbol = item.exchange ? `${item.exchange}:${item.symbol}` : item.symbol;
    return `https://www.tradingview.com/chart/?symbol=${encodeURIComponent(symbol)}`;
  };
  const rows = allocations.map((item,index) => {
    const sized = sizing?.rows?.[index];
    const target = sized ? marketNumber(sized.target_amount,currency) : 'calcolo…';
    const referencePrice = sized?.price_reference_currency == null ? 'n.d.' : `${marketNumber(sized.price_reference_currency,currency)}${sized.price_currency && sized.price_currency !== currency ? `<br><small>da ${marketNumber(sized.price,sized.price_currency)}</small>` : ''}`;
    const units = sized?.units == null ? '—' : Number(sized.units).toLocaleString('it-IT');
    const sizingNote = sized ? `<br><small>${esc(sized.status)}${sized.price_date ? ` · prezzo ${esc(sized.price_date)}` : ''}</small>` : '';
    const tradable = ['stock','sector_etf'].includes(item.kind) && item.symbol;
    const marginPct = tradable ? Number(state.portfolioMargins[item.symbol] ?? defaultMargin) : null;
    const marginControl = tradable ? `<div class="portfolio-margin-cell"><label><input class="portfolio-margin-input" data-symbol="${esc(item.symbol)}" type="number" min="0.01" max="100" step="0.1" value="${marginPct}" aria-label="Margine iniziale IB ${esc(item.symbol)} (%)">%</label><small>leva eff. ${sized?.effective_leverage == null ? '—' : `${Number(sized.effective_leverage).toFixed(2)}×`}</small></div>` : '—';
    const marginUnits = sized?.margin_units == null ? '—' : Number(sized.margin_units).toLocaleString('it-IT');
    const marginDetail = sized?.margin_units == null ? '' : `<br><small>nozionale ${marketNumber(sized.leveraged_notional,currency)}<br>margine ${marketNumber(sized.initial_margin_required,currency)}</small>`;
    const chartUrl = tradingViewUrl(item);
    const instrument = chartUrl
      ? `<strong><a href="${chartUrl}" target="_blank" rel="noopener" title="Apri il grafico su TradingView">${esc(item.symbol)}</a></strong><br><small>${esc(item.name)} · <a href="${chartUrl}" target="_blank" rel="noopener">Grafico TradingView</a></small>`
      : `<strong>${esc(item.symbol || item.name)}</strong>${item.symbol ? `<br><small>${esc(item.name)}</small>` : ''}`;
    return `<tr><td><span class="portfolio-kind">${esc(kindLabels[item.kind] || item.kind)}</span></td><td>${instrument}</td><td>${esc(item.sector)}</td><td><span class="portfolio-weight">${Number(item.weight_pct).toFixed(2)}%</span></td><td><strong>${target}</strong></td><td>${referencePrice}</td><td><strong>${units}</strong>${sizingNote}</td><td>${marginControl}</td><td><strong>${marginUnits}</strong>${marginDetail}</td><td>${item.score == null ? 'n.d.' : Number(item.score).toFixed(1)}<br><small>conf. ${item.confidence == null ? 'n.d.' : pct(item.confidence)}</small></td><td><div>${esc(item.rationale)}</div><div class="portfolio-risks">${(item.risks || []).length ? `Rischi: ${esc(item.risks.join(' · '))}` : 'Nessun rischio specifico strutturato.'}${item.source_url ? ` · <a href="${esc(item.source_url)}" target="_blank" rel="noopener">fonte</a>` : ''}</div></td></tr>`;
  }).join('');
  $('#portfolioAllocation').innerHTML = allocations.length ? `<table><thead><tr><th>Tipo</th><th>Strumento</th><th>Settore</th><th>Peso</th><th>Importo target</th><th>Prezzo di riferimento</th><th>Quantità cash</th><th>Leva / margine IB</th><th>Quantità a margine</th><th>Score / conf.</th><th>Motivazione e rischi</th></tr></thead><tbody>${rows}</tbody></table>` : '<div class="empty">Nessuna allocazione calcolabile.</div>';
}

async function updatePortfolioSizing() {
  const portfolio = state.data?.portfolio_hypothesis;
  const capital = Number($('#portfolioCapital')?.value);
  const leverageMultiplier = Number($('#portfolioLeverage')?.value);
  const defaultInitialMarginPct = Number($('#portfolioDefaultMargin')?.value);
  if (!portfolio || !Number.isFinite(capital) || capital <= 0 || !Number.isFinite(leverageMultiplier) || leverageMultiplier < 1 || !Number.isFinite(defaultInitialMarginPct) || defaultInitialMarginPct <= 0 || defaultInitialMarginPct > 100) {
    $('#portfolioSizingSummary').innerHTML = '<div class="empty">Verifica disponibilità, leva (almeno 1×) e margine iniziale (0–100%).</div>';
    if (portfolio) renderPortfolioAllocation(portfolio, null);
    return;
  }
  const requestId = ++state.portfolioSizingRequest;
  $('#portfolioSizingSummary').innerHTML = '<div class="empty">Calcolo quantità in corso…</div>';
  try {
    const sizing = await api('/api/portfolio/size', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({capital,leverage_multiplier:leverageMultiplier,default_initial_margin_pct:defaultInitialMarginPct,margin_requirements:state.portfolioMargins})});
    if (requestId !== state.portfolioSizingRequest) return;
    state.portfolioSizing = sizing;
    const currency = sizing.reference_currency;
    const priced = sizing.rows.filter(row => row.units != null).length;
    const quoted = sizing.rows.filter(row => ['stock','sector_etf'].includes(row.kind)).length;
    $('#portfolioSizingSummary').innerHTML = `<div class="portfolio-sizing-stat"><span>Disponibilità</span><strong>${marketNumber(sizing.capital,currency)}</strong><small>input locale · ${priced}/${quoted} prezzi disponibili</small></div><div class="portfolio-sizing-stat"><span>Nozionale con leva</span><strong>${marketNumber(sizing.leveraged_notional_total,currency)}</strong><small>leva massima ${Number(sizing.leverage_multiplier).toFixed(2)}×</small></div><div class="portfolio-sizing-stat"><span>Margine iniziale stimato</span><strong>${marketNumber(sizing.initial_margin_total,currency)}</strong><small>percentuali inserite localmente</small></div><div class="portfolio-sizing-stat"><span>Liquidità residua</span><strong>${marketNumber(sizing.margin_cash_remaining,currency)}</strong><small>include riserva, arrotondamenti e dati mancanti</small></div>`;
    renderPortfolioAllocation(portfolio, sizing);
  } catch (error) {
    if (requestId !== state.portfolioSizingRequest) return;
    $('#portfolioSizingSummary').innerHTML = `<div class="alert">Calcolo quantità non riuscito: ${esc(error.message)}</div>`;
    renderPortfolioAllocation(portfolio, null);
  }
}

function render(data) {
  state.data = data; $('#lastUpdated').textContent = dateTime(data.run_created_at || data.generated_at);
  const ribbon = $('#modeRibbon');
  if (data.mode?.startsWith('live')) {
    ribbon.classList.add('live');
    ribbon.innerHTML = '<strong>MODALITÀ REALE</strong><span>Copertura parziale · nessun dato dimostrativo incluso</span>';
  } else {
    ribbon.classList.remove('live');
    ribbon.innerHTML = '<strong>MODALITÀ DEMO</strong><span>Dati sintetici — non usare per decisioni d’investimento</span>';
  }
  renderMacro(data); renderRisks(data); renderSectors(data); renderEtfs(data); renderFundamentals(data); renderStocks(data); renderNews(data); renderQuality(data); fillSettings(data.settings); renderPortfolio(data);
  const demoWarning = data.demo ? 'Tutti i dati correnti sono dimostrativi e non reali.' : '';
  const warnings = summarizeProviderAlerts(data.provider_errors || []);
  showAlert([...warnings, demoWarning].filter(Boolean).join(' '));
}

async function loadIbkrStatus() {
  const pill = $('#ibkrStatusPill');
  if (!pill) return;
  const textEl = pill.querySelector('.ibkr-text');
  pill.className = 'ibkr-pill is-loading';
  if (textEl) textEl.textContent = 'IBKR: verifica…';
  try {
    const st = await api('/api/providers/ibkr/status');
    const ports = (st.candidate_ports || [st.port]).join(', ');
    if (!st.enabled) {
      pill.className = 'ibkr-pill is-disabled';
      if (textEl) textEl.textContent = 'IBKR disabilitato';
      pill.title = 'IBKR disabilitato (.env IBKR_ENABLED=false). Clicca per ricontrollare.';
    } else if (!st.ibapi_installed) {
      pill.className = 'ibkr-pill is-offline';
      if (textEl) textEl.textContent = 'IBKR: ibapi assente';
      pill.title = 'Libreria Python ibapi non installata. Clicca per ricontrollare.';
    } else if (st.connected) {
      const isPaper = st.account_mode === 'paper';
      pill.className = `ibkr-pill ${isPaper ? 'is-paper' : 'is-live'}`;
      const modeTag = isPaper ? 'Demo' : st.account_mode === 'live' ? 'Live' : 'Custom';
      const clientShort = st.client_type === 'IB Gateway' ? 'Gateway' : (st.client_type || 'API');
      if (textEl) textEl.textContent = `IBKR ${modeTag} · ${clientShort} :${st.active_port}`;
      pill.title = `Connesso in sola lettura su ${st.host}:${st.active_port} (${st.port_label || 'IBKR'}) · Market data: ${st.requested_market_data_label}. Auto-rilevamento porte: ${ports}. Clicca per ricontrollare.`;
    } else {
      pill.className = 'ibkr-pill is-offline';
      if (textEl) textEl.textContent = 'IBKR offline';
      pill.title = `Nessun IB Gateway / TWS raggiungibile su ${st.host} (porte controllate: ${ports}). Avvia TWS o IB Gateway (Live o Demo) e clicca per ricontrollare.`;
    }
  } catch (err) {
    pill.className = 'ibkr-pill is-offline';
    if (textEl) textEl.textContent = 'IBKR: stato n/d';
    pill.title = `Impossibile verificare lo stato IBKR: ${err.message}`;
  }
}

async function load() {
  void loadIbkrStatus();
  try {
    const data = await api('/api/dashboard');
    if (!data.portfolio_hypothesis) data.portfolio_hypothesis = await api('/api/portfolio');
    render(data);
    await renderHistory();
  } catch (e) { showAlert(`Impossibile caricare la dashboard: ${e.message}`); }
}

async function pollRefreshStatus(jobId, update) {
  const deadline = Date.now() + 20 * 60 * 1000;
  while (Date.now() < deadline) {
    const status = await api(`/api/refresh/status?job_id=${encodeURIComponent(jobId)}`);
    update(status);
    if (status.status === 'completed') return;
    if (status.status === 'failed') throw new Error(status.detail || status.message || 'Aggiornamento non riuscito');
    await new Promise(resolve => setTimeout(resolve, 500));
  }
  throw new Error('Tempo massimo di aggiornamento superato');
}

async function waitForRefresh(job, update) {
  if (!job.stream_url) {
    update({percent:90, message:'Aggiornamento completato dal backend sincrono'});
    return;
  }
  await new Promise((resolve, reject) => {
    const stream = new EventSource(job.stream_url);
    let settled = false;
    let recovering = false;
    const finish = callback => {
      if (settled) return;
      settled = true;
      stream.close();
      callback();
    };
    stream.addEventListener('progress', event => update(JSON.parse(event.data)));
    stream.addEventListener('complete', event => {
      update(JSON.parse(event.data));
      finish(resolve);
    });
    stream.addEventListener('error', async event => {
      if (settled || recovering) return;
      if (event.data) {
        const failure = JSON.parse(event.data);
        finish(() => reject(new Error(failure.detail || failure.message)));
        return;
      }
      if (stream.readyState !== EventSource.CLOSED) return;
      recovering = true;
      try {
        await pollRefreshStatus(job.job_id, update);
        finish(resolve);
      } catch (error) {
        finish(() => reject(error));
      }
    });
  });
}

async function refresh() {
  const button=$('#refreshBtn'), wrap=$('#progressWrap'), bar=$('#progressBar'), text=$('#progressText');
  button.disabled=true; wrap.hidden=false; bar.style.width='0%'; text.textContent='Avvio aggiornamento…';
  try {
    const job = await api('/api/refresh',{method:'POST'});
    const update = progress => {
      bar.style.width = `${Math.max(0, Math.min(100, progress.percent || 0))}%`;
      text.textContent = progress.provider ? `${progress.message} · ${progress.provider}` : progress.message;
    };
    await waitForRefresh(job, update);
    await load(); bar.style.width='100%'; text.textContent='Aggiornamento completato'; setTimeout(()=>wrap.hidden=true,900);
  }
  catch(e){showAlert(`Aggiornamento non riuscito: ${e.message}`);wrap.hidden=true} finally {button.disabled=false}
}

$('#ibkrStatusPill')?.addEventListener('click', loadIbkrStatus);
$('#refreshBtn').addEventListener('click', refresh);
$('#sectorFilter').addEventListener('change', () => { state.selectedTicker=null; renderStocks(state.data); });
$('#peerSectorFilter').addEventListener('change', () => renderPeerMatrix(state.data));
$('#simulationForm').addEventListener('submit', async event => {
  event.preventDefault();
  const form = new FormData(event.target);
  const payload = {
    inflation_delta_pp: Number(form.get('inflation_delta_pp')),
    energy_geopolitical_risk: form.get('energy_geopolitical_risk') === '' ? null : Number(form.get('energy_geopolitical_risk'))
  };
  const resultBox = $('#simulationResult');
  resultBox.innerHTML = '<div class="empty">Ricalcolo deterministico in corso…</div>';
  try {
    const result = await api('/api/simulate', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
    resultBox.innerHTML = `<div class="table-wrap"><table><thead><tr><th>Settore</th><th>Ranking reale</th><th>Score reale</th><th>Ranking simulato</th><th>Score simulato</th><th>Δ score</th></tr></thead><tbody>${result.comparison.map(row => `<tr><td><strong>${esc(row.name)}</strong></td><td>#${row.current_rank}</td><td>${Number(row.current_score).toFixed(2)}</td><td>#${row.simulated_rank}</td><td>${Number(row.simulated_score).toFixed(2)}</td><td class="${row.score_delta > 0 ? 'delta-positive' : row.score_delta < 0 ? 'delta-negative' : ''}">${signed(row.score_delta,'')}</td></tr>`).join('')}</tbody></table></div><p class="notice"><strong>Metodo:</strong> ${esc(result.audit.method)}. ${esc(result.audit.disclaimer)} Nessuno stato è stato salvato.</p><details><summary>Regole applicate</summary><p>${esc(result.audit.inflation_rule)}</p><p>${esc(result.audit.energy_rule)}</p></details>`;
  } catch (error) {
    resultBox.innerHTML = `<div class="alert">Simulazione non riuscita: ${esc(error.message)}</div>`;
  }
});
$('#settingsForm').addEventListener('submit', async event => {
  event.preventDefault(); const current=state.data.settings, form=new FormData(event.target); const payload={...current};
  ['reference_currency','risk_profile'].forEach(k=>payload[k]=form.get(k)); ['horizon_months','min_market_cap_m','min_daily_liquidity_m','max_sectors','max_stocks_per_sector','news_half_life_days'].forEach(k=>payload[k]=Number(form.get(k)));
  try { await api('/api/settings',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)}); $('#saveStatus').textContent='Salvato'; await refresh(); } catch(e){ $('#saveStatus').textContent=`Errore: ${e.message}`; }
});
let portfolioSizingTimer;
try {
  const savedCapital = Number(localStorage.getItem('portfolioCapital'));
  if (savedCapital > 0) $('#portfolioCapital').value = savedCapital;
  const savedLeverage = Number(localStorage.getItem('portfolioLeverage'));
  if (savedLeverage >= 1) $('#portfolioLeverage').value = savedLeverage;
  const savedDefaultMargin = Number(localStorage.getItem('portfolioDefaultMargin'));
  if (savedDefaultMargin > 0 && savedDefaultMargin <= 100) $('#portfolioDefaultMargin').value = savedDefaultMargin;
  state.portfolioMargins = JSON.parse(localStorage.getItem('portfolioMargins') || '{}');
} catch (_error) {}
[['portfolioCapital','portfolioCapital'],['portfolioLeverage','portfolioLeverage'],['portfolioDefaultMargin','portfolioDefaultMargin']].forEach(([id,key]) => $(`#${id}`).addEventListener('input', event => {
  try { localStorage.setItem(key, event.target.value); } catch (_error) {}
  clearTimeout(portfolioSizingTimer);
  portfolioSizingTimer = setTimeout(updatePortfolioSizing, 250);
}));
$('#portfolioAllocation').addEventListener('input', event => {
  if (!event.target.classList.contains('portfolio-margin-input')) return;
  const value = Number(event.target.value);
  if (value > 0 && value <= 100) state.portfolioMargins[event.target.dataset.symbol] = value;
  try { localStorage.setItem('portfolioMargins', JSON.stringify(state.portfolioMargins)); } catch (_error) {}
  clearTimeout(portfolioSizingTimer);
  portfolioSizingTimer = setTimeout(updatePortfolioSizing, 250);
});
window.addEventListener('DOMContentLoaded', load);
