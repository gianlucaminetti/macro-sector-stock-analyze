(() => {
  const formatMoney = new Intl.NumberFormat("it-IT", { style: "currency", currency: "EUR" });
  const compareColors = ["#f59e0b", "#ec4899", "#14b8a6", "#f97316", "#a855f7", "#eab308"];
  const scenarios = [
    ["acc", "Accumulazione", "#38bdf8"],
    ["dist_reinvest", "Distribuzione con reinvestimento", "#c084fc"],
    ["dist_cash", "Distribuzione con incasso", "#4ade80"],
  ];
  const metrics = [
    ["Totale netto, inclusi i proventi incassati", "total_net_eur"],
    ["Capitale versato", "paid_in_eur"],
    ["Controvalore netto liquidabile", "account_net_eur"],
    ["Proventi netti generati", "net_dividends_eur"],
    ["Proventi netti prelevati", "cash_distributed_eur"],
    ["Liquidità residua prima della vendita", "cash_residual_eur"],
    ["Commissioni e spread", "trading_cost_eur"],
    ["Imposta sui proventi", "dividend_tax_eur"],
    ["Imposta stimata alla vendita", "exit_gain_tax_eur"],
    ["Prelievo annuo stimato", "annual_levy_eur"],
    ["Mediana netta delle finestre storiche", "median_net_eur"],
    ["Peggiore finestra storica netta", "worst_net_eur"],
    ["Finestre con netto sotto il versato", "below_contributions_count"],
  ];

  function renderPlanCompareTable(report, allocation, policy, primaryOption) {
    const wrap = document.getElementById("pacPlanCompareWrap");
    const body = document.getElementById("pacPlanCompareBody");
    const errList = document.getElementById("pacPlanCompareErrors");
    if (!wrap || !body || !errList) return;
    const extras = report.benchmark_comparisons || [];
    if (!extras.length || !allocation) {
      wrap.hidden = true;
      body.replaceChildren();
      errList.replaceChildren();
      return;
    }
    wrap.hidden = false;
    body.replaceChildren();
    errList.replaceChildren();

    const primaryAvailable = primaryOption?.scenarios?.base?.available_eur ?? 0;
    const primaryGap = Math.max(0, ...Object.values(primaryOption?.scenarios ?? {}).map(item => item.target_gap_eur));
    const primaryRow = body.insertRow();
    const pName = document.createElement("th");
    pName.scope = "row";
    pName.textContent = (report.pair?.label || "ETF principale") + " (principale)";
    primaryRow.append(pName);
    primaryRow.insertCell().textContent = policy === "acc" ? "acc" : policy === "dist_reinvest" ? "dist (reinv.)" : "dist (incasso)";
    primaryRow.insertCell().textContent = Number(report.annual_return_pct || 0).toFixed(2) + "%";
    primaryRow.insertCell().textContent = formatMoney.format(primaryAvailable);
    primaryRow.insertCell().textContent = "—";
    primaryRow.insertCell().textContent = formatMoney.format(primaryGap);
    const pRes = primaryRow.insertCell();
    const pBadge = document.createElement("span");
    pBadge.className = "badge " + (primaryOption?.meets_limits ? "badge-eligible" : "badge-excluded");
    pBadge.textContent = planVerdict(primaryOption?.meets_limits, Number(report.shock_pct) > 0);
    pRes.append(pBadge);

    for (const comp of extras) {
      if (comp.error) {
        const li = document.createElement("li");
        li.textContent = `${comp.token || comp.isin}: ${comp.error}`;
        errList.append(li);
        continue;
      }
      const allocMap = (comp.allocations || {})[String(allocation)] || {};
      const compPolicy = allocMap[policy] ? policy : comp.primary_policy;
      const res = allocMap[compPolicy];
      if (!res) continue;
      const diff = res.available_eur - primaryAvailable;
      const diffPct = primaryAvailable > 0 ? (diff / primaryAvailable) * 100 : 0;
      const row = body.insertRow();
      const th = document.createElement("th");
      th.scope = "row";
      th.textContent = `${comp.ticker} · ${comp.name}`;
      row.append(th);
      row.insertCell().textContent = compPolicy === "acc" ? "acc" : compPolicy === "dist_reinvest" ? "dist (reinv.)" : "dist (incasso)";
      row.insertCell().textContent = Number(comp.annual_return_pct || 0).toFixed(2) + "%";
      row.insertCell().textContent = formatMoney.format(res.available_eur);
      const sign = diff >= 0 ? "+" : "";
      row.insertCell().textContent = `${sign}${formatMoney.format(diff)} (${sign}${diffPct.toFixed(1)}%)`;
      row.insertCell().textContent = formatMoney.format(res.target_gap_eur);
      const cell = row.insertCell();
      const badge = document.createElement("span");
      badge.className = "badge " + (res.meets_limits ? "badge-eligible" : "badge-excluded");
      badge.textContent = planVerdict(res.meets_limits, Number(report.shock_pct) > 0);
      cell.append(badge);
    }
  }

  function getPrimaryTicker(report) {
    const classes = report.pair?.classes || [];
    const acc = classes.find(c => c.income_policy === "acc") || classes[0];
    if (acc && report.quote_tickers && report.quote_tickers[acc.isin]) {
      return report.quote_tickers[acc.isin];
    }
    if (acc && report.data && report.data[acc.isin]?.ticker) {
      return report.data[acc.isin].ticker;
    }
    return report.pair?.label || "ETF principale";
  }

  let planChartRevision = 0;

  function renderPlanChart(report) {
    const policy = document.getElementById("pacPlanPolicy").value;
    const allocation = Number(document.getElementById("pacPlanAllocation").value);
    const option = report.comparisons.find(item =>
      item.allocation_pct === allocation && item.policy === (allocation ? policy : "cash")
    );
    if (!option) return;
    renderPlanCompareTable(report, allocation, policy, option);
    const primaryTicker = getPrimaryTicker(report);
    const noticeEl = document.getElementById("pacPlanCompareNotice");
    if (noticeEl) {
      const extras = report.benchmark_comparisons || [];
      const errMsgs = extras.filter(c => c.error).map(c => `${c.token || c.isin}: ${c.error}`);
      const validExtras = extras.filter(c => !c.error);
      const primaryRet = Number(report.annual_return_pct || 0);
      const sameRetComps = validExtras.filter(c => Math.abs(Number(c.annual_return_pct || 0) - primaryRet) < 0.01);
      const notes = [];
      if (extras.length && allocation === 0) {
        notes.push("Con 0% ETF (solo liquidità) gli ETF di confronto non sono tracciati nel grafico. Seleziona una quota ETF superiore a 0%.");
      }
      if (errMsgs.length) {
        notes.push("ETF di confronto non aggiunti al grafico — " + errMsgs.join(" · "));
      }
      if (allocation > 0 && sameRetComps.length) {
        const names = sameRetComps.map(c => c.ticker).join(", ");
        notes.push(
          `Nota: ${primaryTicker} e ${names} usano lo stesso rendimento annuo (${primaryRet.toFixed(2)}%, es. per effetto del Cap prudenziale), quindi le loro curve si sovrappongono; svuota o alza il Cap prudenziale per confrontare i rendimenti 5Y pieni.`
        );
      }
      if (notes.length) {
        noticeEl.hidden = false;
        noticeEl.textContent = notes.join(" | ");
      } else {
        noticeEl.hidden = true;
        noticeEl.textContent = "";
      }
    }
    if (typeof Plotly === "undefined") return;
    const hasShock = Number(report.shock_pct) > 0 && Boolean(option.scenarios.early && option.scenarios.late);
    const series = hasShock
      ? [
          ["base", `${primaryTicker} · Senza calo`, "#0284c7"],
          ["early", `${primaryTicker} · Calo all’inizio`, "#c084fc"],
          ["late", `${primaryTicker} · Calo all’uscita`, "#f97316"],
        ]
      : [["base", `${primaryTicker} · Principale (${Number(report.annual_return_pct || 0).toFixed(2)}%)`, "#0284c7"]];
    const dates = option.scenarios.base.curve.map(point => point.date);
    const traces = series.filter(([key]) => allocation || key === "base").map(([key, name, color]) => ({
      x: dates, y: option.scenarios[key].curve.map(point => point.available_eur),
      name: allocation ? name : "Liquidità", type: "scatter", mode: "lines", line: { color, width: key === "base" ? 3.2 : 2 },
    }));
    if (Number(report.inflation_pct) > 0 && option.scenarios.base.curve.some(p => p.available_real_eur !== undefined)) {
      traces.push({
        x: dates,
        y: option.scenarios.base.curve.map(point => point.available_real_eur),
        name: `Potere d'acquisto reale (infl. ${Number(report.inflation_pct).toFixed(1)}%)`,
        type: "scatter",
        mode: "lines",
        line: { color: "#10b981", dash: "dashdot", width: 1.8 },
      });
    }
    const compareDashes = ["dash", "dot", "longdash", "dashdot", "longdashdot", "dash"];
    if (allocation > 0) {
      (report.benchmark_comparisons || []).forEach((comp, idx) => {
        if (comp.error) return;
        const allocMap = (comp.allocations || {})[String(allocation)] || {};
        const compPolicy = allocMap[policy] ? policy : comp.primary_policy;
        const res = allocMap[compPolicy];
        if (!res || !res.curve) return;
        traces.push({
          x: res.curve.map(point => point.date),
          y: res.curve.map(point => point.available_eur),
          name: `${comp.ticker} (${Number(comp.annual_return_pct || 0).toFixed(2)}%)`,
          type: "scatter",
          mode: "lines",
          line: { color: compareColors[idx % compareColors.length], dash: compareDashes[idx % compareDashes.length], width: 2.2 },
        });
      });
    }
    traces.push({
      x: dates, y: option.scenarios.base.curve.map(point => point.paid_in_eur),
      name: "Versamenti cumulati", type: "scatter", mode: "lines", line: { color: "#94a3b8", dash: "dot" },
    }, {
      x: [dates[0], dates[dates.length - 1]], y: [report.target_eur, report.target_eur],
      name: "Obiettivo a scadenza", type: "scatter", mode: "lines", line: { color: "#22c55e", dash: "dash" },
    });
    const element = document.getElementById("pacPlanChart");
    Plotly.react(element, traces, {
      datarevision: ++planChartRevision,
      paper_bgcolor: "transparent", plot_bgcolor: "transparent", font: { color: getComputedStyle(element).color },
      margin: { t: 12, r: 12, b: 80, l: 70 }, legend: { orientation: "h", y: -0.24 },
      xaxis: { type: "date" }, yaxis: { title: "Capitale liquidabile (€)" },
    }, { responsive: true, displayModeBar: false });
  }

  function planVerdict(meetsLimits, hasShock) {
    const verdict = meetsLimits ? "Entro i vincoli" : "Fuori dai vincoli";
    return verdict + (hasShock ? " nelle prove" : " nello scenario base");
  }

  function renderPlan(report) {
    const table = document.getElementById("pacPlanMetrics");
    const head = document.getElementById("pacPlanHead");
    const policy = document.getElementById("pacPlanPolicy").value;
    const hasShock = Number(report.shock_pct) > 0;
    const showIncomeCol = Boolean(report.has_dist) && policy !== "acc";
    if (head) {
      const cols = hasShock
        ? [
            "Quota della rata in ETF", "Versamento iniziale destinato all’ETF",
            "Capitale finale senza calo aggiuntivo", "Capitale finale con calo all’inizio", "Capitale finale con calo all’uscita",
            "Ammanco peggiore rispetto all’obiettivo", "Perdita massima simulata sui versamenti",
            "Proventi minimi incassati nell’ultimo anno", "Esito negli scenari",
          ]
        : [
            "Quota della rata in ETF", "Versamento iniziale destinato all’ETF",
            "Capitale finale stimato", "Ammanco rispetto all’obiettivo", "Perdita simulata sui versamenti",
            ...(showIncomeCol ? ["Proventi incassati nell’ultimo anno"] : []),
            "Esito",
          ];
      head.replaceChildren(...cols.map(label => {
        const th = document.createElement("th");
        th.scope = "col";
        th.textContent = label;
        return th;
      }));
    }
    table.replaceChildren();
    for (const option of report.comparisons.filter(item => item.policy === "cash" || item.policy === policy)) {
      const { base, early, late } = option.scenarios;
      const outcomes = hasShock && early && late ? [base, early, late] : [base];
      const row = table.insertRow();
      const heading = document.createElement("th");
      heading.scope = "row";
      heading.textContent = option.allocation_pct ? option.allocation_pct + "%" : "Solo liquidità";
      row.append(heading);
      const amounts = hasShock && early && late
        ? [
            option.initial_etf_eur,
            base.available_eur, early.available_eur, late.available_eur,
            Math.max(...outcomes.map(item => item.target_gap_eur)),
            Math.max(...outcomes.map(item => item.loss_eur)),
            Math.min(...outcomes.map(item => item.income_last_year_eur)),
          ]
        : [
            option.initial_etf_eur,
            base.available_eur,
            base.target_gap_eur,
            base.loss_eur,
            ...(showIncomeCol ? [base.income_last_year_eur] : []),
          ];
      for (const amount of amounts) {
        row.insertCell().textContent = formatMoney.format(amount);
      }
      const result = row.insertCell();
      const badge = document.createElement("span");
      badge.className = "badge " + (option.meets_limits ? "badge-eligible" : "badge-excluded");
      badge.textContent = planVerdict(option.meets_limits, hasShock);
      result.append(badge);
    }

    const viable = report.comparisons.filter(item => item.meets_limits);
    const matching = viable.filter(item => item.policy === policy).map(item => item.allocation_pct + "%");
    const cashOk = viable.some(item => item.policy === "cash");
    const scenarioLabel = hasShock ? "nelle tre prove" : "nel solo scenario base";
    const summary = document.getElementById("pacPlanSummary");
    if (matching.length) {
      summary.textContent = "Con la politica selezionata, le quote ETF entro i tuoi vincoli " + scenarioLabel + " sono "
        + matching.join(", ") + "." + (cashOk ? " Anche la sola liquidità rispetta i vincoli." : "");
    } else if (cashOk) {
      summary.textContent = "La sola liquidità rispetta i vincoli " + scenarioLabel + ". Le quote ETF testate con questa politica superano almeno un limite.";
    } else if (viable.length) {
      const policies = scenarios.filter(([key]) => viable.some(item => item.policy === key)).map(([, label]) => label);
      summary.textContent = "Le quote testate con questa politica superano almeno un limite. Alternative entro i vincoli: "
        + policies.join(", ") + ".";
    } else {
      summary.textContent = "Nessuna combinazione testata rispetta tutti i vincoli " + scenarioLabel + ". "
        + "Confronta l’ammanco e la perdita simulata per capire quale vincolo pesa sul piano.";
    }
    document.getElementById("pacPlanCash").textContent =
      "Con il versamento iniziale indicato e sola liquidità a rendimento zero, per raggiungere l’obiettivo servono "
      + formatMoney.format(report.cash_only_rate_eur) + " a rata. Alle rate inserite, l’ammanco è "
      + formatMoney.format(report.cash_only_gap_eur) + ".";
    const retTxt = report.annual_return_pct !== undefined && report.annual_return_pct !== null
      ? "Rendimento annuo applicato: " + Number(report.annual_return_pct).toFixed(2) + "% (" + (report.annual_return_source || "media 5Y ETF") + ") · "
      : "";
    const yieldTxt = report.has_dist && report.annual_yield_pct !== undefined && report.annual_yield_pct !== null
      ? "Distribuzioni lorde storiche: " + Number(report.annual_yield_pct).toFixed(2) + "% (" + (report.yield_source || "media storica") + ") · "
      : "";
    document.getElementById("pacPlanQuotes").textContent = retTxt + yieldTxt + "Chiusure del " + report.quote_date + " · "
      + report.pair.classes.map(item => report.quote_tickers[item.isin] + " " + formatMoney.format(report.quotes[item.isin])).join(" · ");
    const insightsEl = document.getElementById("pacPlanInsights");
    if (insightsEl) {
      const alloc = String(document.getElementById("pacPlanAllocation")?.value || "100");
      const bsMap = report.bootstrap || {};
      const bs = alloc === "0"
        ? (bsMap["0"] || null)
        : (bsMap[`${alloc}-${policy}`] || (bsMap[alloc] && bsMap[alloc].policy === policy ? bsMap[alloc] : null));
      const cs = report.compounding_summary || {};
      const cards = [];
      if (cs.acc_real_eur !== undefined) {
        cards.push([
          `100% ETF Reale (infl. ${Number(report.inflation_pct || 0).toFixed(1)}%)`,
          formatMoney.format(cs.acc_real_eur),
        ]);
      }
      if (cs.acc_vs_dist_reinvest_eur !== undefined) {
        const sign = cs.acc_vs_dist_reinvest_eur >= 0 ? "+" : "";
        cards.push([
          "Vantaggio Acc vs Dist reinv.",
          `${sign}${formatMoney.format(cs.acc_vs_dist_reinvest_eur)} (${sign}${Number(cs.acc_vs_dist_reinvest_pct || 0).toFixed(1)}%)`,
        ]);
      }
      if (alloc === "0") {
        const cashOpt = report.comparisons.find(item => item.allocation_pct === 0);
        const cashAvail = cashOpt?.scenarios?.base?.available_eur ?? report.paid_in_eur ?? 0;
        const cashOk = cashAvail >= Number(report.target_eur || 0);
        cards.push(["Sola liquidità (0% ETF)", formatMoney.format(cashAvail)]);
        cards.push(["Obiettivo (0% ETF)", cashOk ? "Raggiunto (valore certo)" : "Non raggiungibile"]);
      } else if (bs) {
        cards.push([`Bootstrap P10 / P50 / P90 (${alloc}%)`, `${formatMoney.format(bs.p10_net_eur)} · ${formatMoney.format(bs.p50_net_eur)} · ${formatMoney.format(bs.p90_net_eur)}`]);
        cards.push(["Prob. obiettivo (bootstrap)", `${Number(bs.prob_reach_target_pct).toFixed(1)}%`]);
      }
      insightsEl.innerHTML = cards
        .map(([k, v]) => `<div class="kpi-box"><div class="kpi-label">${k}</div><div class="kpi-val" style="font-size:1.02rem;">${v}</div></div>`)
        .join("");
    }
    const assumptions = document.getElementById("pacPlanAssumptions");
    assumptions.replaceChildren(...report.assumptions.map(note => {
      const item = document.createElement("li");
      item.textContent = note;
      return item;
    }));
    document.getElementById("pacPlanResult").hidden = false;
    renderPlanChart(report);
  }

  function render(report) {
    const availableScenarios = scenarios.filter(([key]) => key in report.scenarios);
    const classes = document.getElementById("pacClasses");
    classes.textContent = report.pair.hedged_eur ? "Copertura in EUR · " : "Senza copertura in EUR · ";
    report.pair.classes.forEach((item, index) => {
      if (index) classes.append(" · ");
      const link = document.createElement("a");
      const rawUrl = String(item.source_url || "");
      link.href = /^https?:\/\//i.test(rawUrl) ? rawUrl : "#";
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = report.data[item.isin].ticker + " (" + item.isin + ")";
      classes.append(link);
    });

    const validComparisons = (report.comparisons || []).filter(item => !item.error && item.scenarios && item.primary_scenario);
    const errList = document.getElementById("pacCompareErrors");
    if (errList) {
      errList.replaceChildren(
        ...(report.comparisons || [])
          .filter(item => item.error)
          .map(item => {
            const li = document.createElement("li");
            li.textContent = `${item.token || item.isin}: ${item.error}`;
            return li;
          })
      );
    }

    const table = document.getElementById("pacMetrics");
    const header = document.getElementById("pacHistoryHead");
    const compHeaders = validComparisons.map(item =>
      `${item.ticker} (${item.income_policy === "acc" ? "Acc" : "Dist reinv."})`
    );
    header.replaceChildren(...["Indicatore", ...availableScenarios.map(([, label]) => label), ...compHeaders].map(label => {
      const cell = document.createElement("th");
      cell.scope = "col";
      cell.textContent = label;
      return cell;
    }));
    table.replaceChildren();
    for (const [label, key] of metrics) {
      const row = table.insertRow();
      const heading = document.createElement("th");
      heading.scope = "row";
      heading.textContent = label;
      row.append(heading);
      for (const [scenario] of availableScenarios) {
        const value = report.scenarios[scenario];
        row.insertCell().textContent = key === "below_contributions_count"
          ? value[key] + " su " + value.historical_windows
          : formatMoney.format(value[key]);
      }
      for (const comp of validComparisons) {
        const value = comp.scenarios[comp.primary_scenario];
        const v = value ? value[key] : undefined;
        row.insertCell().textContent = v === undefined || v === null
          ? "n.d."
          : key === "below_contributions_count"
            ? `${v} su ${value.historical_windows ?? "n.d."}`
            : formatMoney.format(v);
      }
    }

    const histInsights = document.getElementById("pacHistoryInsights");
    if (histInsights) {
      const cs = report.compounding_summary || {};
      const cards = [];
      if (cs.net_gain_eur !== undefined) {
        const sign = cs.net_gain_eur >= 0 ? "+" : "";
        cards.push(["Guadagno netto composto", `${sign}${formatMoney.format(cs.net_gain_eur)} (${sign}${Number(cs.net_gain_pct || 0).toFixed(1)}%)`]);
      }
      if (cs.acc_vs_dist_reinvest_eur !== undefined) {
        const sign = cs.acc_vs_dist_reinvest_eur >= 0 ? "+" : "";
        cards.push(["Vantaggio Acc vs Dist reinv.", `${sign}${formatMoney.format(cs.acc_vs_dist_reinvest_eur)} (${sign}${Number(cs.acc_vs_dist_reinvest_pct || 0).toFixed(1)}%)`]);
      }
      if (cs.reinvest_vs_cash_eur !== undefined) {
        const sign = cs.reinvest_vs_cash_eur >= 0 ? "+" : "";
        cards.push(["Reinvestimento vs Incasso cedole", `${sign}${formatMoney.format(cs.reinvest_vs_cash_eur)}`]);
      }
      histInsights.innerHTML = cards
        .map(([k, v]) => `<div class="kpi-box"><div class="kpi-label">${k}</div><div class="kpi-val" style="font-size:1.02rem;">${v}</div></div>`)
        .join("");
    }
    const assumptions = document.getElementById("pacAssumptions");
    assumptions.replaceChildren();
    const provenance = Object.values(report.data).map(item =>
      item.ticker + " · " + item.source + " · rilevazione " + item.fetched_at
    );
    const compProvenance = validComparisons.map(item =>
      `Confronto ${item.ticker} (${item.isin}) · ${item.source} · finestra ${item.start} → ${item.end}`
      + (item.policy_inferred ? " · politica proventi dedotta dagli stacchi storici" : "")
    );
    for (const note of [...report.assumptions, ...provenance, ...compProvenance]) {
      const item = document.createElement("li");
      item.textContent = note;
      assumptions.append(item);
    }
    const result = document.getElementById("pacResult");
    result.hidden = false;
    if (typeof Plotly !== "undefined") {
      const primaryTicker = getPrimaryTicker(report);
      const traces = availableScenarios.map(([key, name, color]) => ({
        x: report.scenarios[key].curve.map(point => point.date),
        y: report.scenarios[key].curve.map(point => point.total_eur),
        name: `${primaryTicker} · ${name}`, type: "scatter", mode: "lines", line: { color, width: 2.8 },
      }));
      validComparisons.forEach((comp, idx) => {
        const sc = comp.scenarios[comp.primary_scenario];
        if (!sc || !sc.curve) return;
        traces.push({
          x: sc.curve.map(point => point.date),
          y: sc.curve.map(point => point.total_eur),
          name: `Confronto ${comp.ticker}`,
          type: "scatter",
          mode: "lines",
          line: { color: compareColors[idx % compareColors.length], dash: "dash", width: 2.2 },
        });
      });
      traces.push({
        x: traces[0].x,
        y: report.scenarios[availableScenarios[0][0]].curve.map(point => point.paid_in_eur),
        name: "Versamenti", type: "scatter", mode: "lines", line: { color: "#94a3b8", dash: "dot" },
      });
      Plotly.react("pacChart", traces, {
        datarevision: ++planChartRevision,
        paper_bgcolor: "transparent", plot_bgcolor: "transparent",
        font: { color: getComputedStyle(result).color }, margin: { t: 12, r: 12, b: 80, l: 70 },
        legend: { orientation: "h", y: -0.24 }, yaxis: { title: "Valore (€)" },
      }, { responsive: true, displayModeBar: false });
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    const form = document.getElementById("pacForm");
    const dropdown = document.getElementById("pacPair");
    const button = document.getElementById("pacSubmit");
    const status = document.getElementById("pacStatus");
    const mode = document.getElementById("pacMode");
    const planInputs = document.getElementById("pacPlanInputs");
    const policy = document.getElementById("pacPlanPolicy");
    const allocationSelect = document.getElementById("pacPlanAllocation");
    const PAC_STORAGE_KEY = "etf_pac_inputs_v1";
    let activePlan = null;
    let requestId = 0;
    let reportId = null;
    let candidates = [];
    let visibleIsins = new Set();
    let pendingEtf = null;
    let savedGroup = null;
    let running = false;

    function savePacInputs() {
      try {
        const state = { fields: {}, mode: mode.value };
        form.querySelectorAll("input, select, textarea").forEach(el => {
          if (!el.name || el.name === "compare_tickers") return;
          if (el.name === "group") {
            if (el.value) state.group = el.value;
            else if (savedGroup) state.group = savedGroup;
            return;
          }
          state.fields[el.name] = el.type === "checkbox" ? el.checked : el.value;
        });
        if (policy && policy.value) state.planPolicy = policy.value;
        if (allocationSelect && allocationSelect.value) state.planAllocation = allocationSelect.value;
        localStorage.setItem(PAC_STORAGE_KEY, JSON.stringify(state));
      } catch (_) {
        // Ignore storage errors
      }
    }

    function restorePacInputs() {
      try {
        const raw = localStorage.getItem(PAC_STORAGE_KEY);
        if (!raw) return;
        const state = JSON.parse(raw);
        if (state.mode && [...mode.options].some(o => o.value === state.mode)) {
          mode.value = state.mode;
        }
        if (typeof state.group === "string" && state.group) {
          savedGroup = state.group;
        }
        if (state.fields) {
          form.querySelectorAll("input, select, textarea").forEach(el => {
            if (!el.name || el.name === "group" || el.name === "compare_tickers" || !(el.name in state.fields)) return;
            if (el.type === "checkbox") el.checked = Boolean(state.fields[el.name]);
            else el.value = String(state.fields[el.name] ?? "");
          });
        }
        if (policy && state.planPolicy && [...policy.options].some(o => o.value === state.planPolicy)) {
          policy.value = state.planPolicy;
        }
        if (allocationSelect && state.planAllocation && [...allocationSelect.options].some(o => o.value === state.planAllocation)) {
          allocationSelect.value = state.planAllocation;
        }
      } catch (_) {
        // Ignore malformed storage
      }
    }

    function clearResults() {
      requestId++;
      running = false;
      status.textContent = "";
      activePlan = null;
      document.getElementById("pacResult").hidden = true;
      document.getElementById("pacPlanResult").hidden = true;
      button.disabled = dropdown.disabled;
    }

    function selectedHasDist() {
      const option = candidates.find(item => item.group === dropdown.value);
      return Boolean(option && option.classes.some(item => item.income_policy === "dist"));
    }

    function syncDistFields() {
      const hasDist = selectedHasDist();
      const distTaxWrap = document.getElementById("pacDistTaxWrap");
      const incomeWrap = document.getElementById("pacIncomeNeededWrap");
      if (distTaxWrap) distTaxWrap.hidden = !hasDist;
      if (incomeWrap) incomeWrap.hidden = !hasDist;
      if (!hasDist && form.elements.income_needed_eur) {
        form.elements.income_needed_eur.value = "0";
      }
    }

    function updateExpectedReturnDisplay() {
      const display = document.getElementById("pacExpectedReturnDisplay");
      if (!display) return;
      const option = candidates.find(item => item.group === dropdown.value);
      if (!option) {
        display.value = "Auto (media 5Y ETF selezionato)";
        return;
      }
      const primary = option.classes.find(c => c.income_policy === "acc" && c.ret_5y_pct !== null && c.ret_5y_pct !== undefined)
        || option.classes.find(c => c.ret_5y_pct !== null && c.ret_5y_pct !== undefined);
      if (!primary) {
        display.value = "Calcolato da storico 5Y ETF";
        return;
      }
      const r5 = Number(primary.ret_5y_pct);
      const capRaw = form.elements.prudent_return_cap_pct?.value;
      const cap = capRaw !== undefined && String(capRaw).trim() !== "" ? Number(capRaw) : null;
      if (cap !== null && !Number.isNaN(cap) && r5 > cap) {
        display.value = `${r5.toFixed(2)}% (5Y) → cap ${cap.toFixed(2)}%`;
      } else {
        display.value = `${r5.toFixed(2)}% (media 5Y ETF)`;
      }
    }

    function showSelection() {
      const option = candidates.find(item => item.group === dropdown.value);
      document.getElementById("pacSelectionNote").textContent = option
        ? option.classes.map(item => item.isin + " · " + (item.ranking_status || "n.d.")).join(" | ")
        : "";
      syncDistFields();
      updateExpectedReturnDisplay();
    }

    function updateCandidates() {
      const previous = dropdown.value;
      const visible = candidates.filter(option => option.classes.every(item => visibleIsins.has(item.isin)));
      const options = visible.map(option => {
        const label = option.classes.length === 1
          ? option.label + " · " + option.classes[0].isin + " · " + (option.classes[0].ranking_status || "n.d.")
          : option.label;
        return new Option(label, option.group);
      });
      dropdown.replaceChildren(...(options.length ? options : [new Option("Nessun ETF simulabile nella vista corrente", "")]));
      if (visible.some(option => option.group === pendingEtf)) {
        dropdown.value = pendingEtf;
        pendingEtf = null;
      } else if (visible.some(option => option.group === previous)) {
        dropdown.value = previous;
      } else if (savedGroup && visible.some(option => option.group === savedGroup)) {
        dropdown.value = savedGroup;
      }
      if (dropdown.value) savedGroup = dropdown.value;
      if (dropdown.value !== previous) clearResults();
      dropdown.disabled = !visible.length;
      button.disabled = dropdown.disabled || running;
      showSelection();
      savePacInputs();
    }

    document.addEventListener("etf:ranking", async event => {
      visibleIsins = new Set(event.detail.isins);
      if (reportId === event.detail.reportId) {
        updateCandidates();
        return;
      }
      reportId = event.detail.reportId;
      const requestedReport = reportId;
      clearResults();
      candidates = [];
      dropdown.disabled = button.disabled = true;
      dropdown.replaceChildren(new Option("Carico gli ETF della classifica…", ""));
      try {
        const response = await fetch("/api/etf-scouting/pac/pairs?report_id=" + encodeURIComponent(requestedReport));
        if (!response.ok) throw new Error("Impossibile caricare gli ETF di questa classifica.");
        const options = await response.json();
        if (requestedReport !== reportId) return;
        candidates = options;
        updateCandidates();
      } catch (error) {
        if (requestedReport === reportId) {
          updateCandidates();
          status.textContent = error.message;
        }
      }
    });
    const compareInput = document.getElementById("pacCompareInput");
    const manualChips = document.getElementById("pacManualChips");
    let manualItems = [];

    function parseCompareTokens() {
      if (!compareInput) return [];
      const seen = new Set();
      return compareInput.value
        .split(/[\s,;]+/)
        .map(t => t.trim().toUpperCase())
        .filter(t => {
          if (!t || seen.has(t)) return false;
          seen.add(t);
          return true;
        })
        .slice(0, 6);
    }

    function setCompareTokens(tokens) {
      if (!compareInput) return;
      compareInput.value = tokens.slice(0, 6).join(", ");
      renderManualChips();
      savePacInputs();
    }

    function renderManualChips() {
      if (!manualChips) return;
      if (!manualItems.length) {
        manualChips.hidden = true;
        manualChips.replaceChildren();
        return;
      }
      const active = new Set(parseCompareTokens());
      manualChips.hidden = false;
      const label = document.createElement("span");
      label.textContent = "Aggiungi da analisi manuale:";
      const buttons = manualItems.map(item => {
        const tok = String(item.token || item.isin).trim().toUpperCase();
        const isSelected = active.has(tok);
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = isSelected ? "primary" : "";
        btn.style.cssText = "padding:0.2rem 0.55rem; font-size:0.78rem;";
        btn.textContent = `${isSelected ? "✓" : "+"} ${item.ticker && item.ticker !== "n.d." ? item.ticker : tok}`;
        btn.title = `${item.name} (${item.isin})`;
        btn.addEventListener("click", () => {
          const cur = parseCompareTokens();
          if (cur.includes(tok)) {
            setCompareTokens(cur.filter(x => x !== tok));
          } else if (cur.length < 6) {
            setCompareTokens([...cur, tok]);
          }
          clearResults();
        });
        return btn;
      });
      manualChips.replaceChildren(label, ...buttons);
    }

    document.addEventListener("etf:manual", event => {
      manualItems = event.detail?.rows || [];
      renderManualChips();
    });
    document.addEventListener("etf:pac-compare-add", event => {
      const tok = String(event.detail?.token || "").trim().toUpperCase();
      if (!tok) return;
      const cur = parseCompareTokens();
      if (!cur.includes(tok) && cur.length < 6) {
        setCompareTokens([...cur, tok]);
        clearResults();
      }
    });
    if (compareInput) {
      compareInput.addEventListener("input", () => renderManualChips());
    }
    const compareClearBtn = document.getElementById("pacCompareClearBtn");
    if (compareClearBtn) {
      compareClearBtn.addEventListener("click", () => {
        setCompareTokens([]);
        clearResults();
      });
    }

    document.addEventListener("etf:pac-select", event => {
      pendingEtf = event.detail;
      updateCandidates();
    });
    dropdown.addEventListener("change", () => {
      if (dropdown.value) savedGroup = dropdown.value;
      savePacInputs();
      clearResults();
      showSelection();
      button.disabled = dropdown.disabled;
    });
    function syncMode() {
      const planning = mode.value === "plan";
      planInputs.hidden = !planning;
      planInputs.disabled = !planning;
      if (form.elements.months) {
        form.elements.months.max = planning ? "360" : "120";
        if (!planning && Number(form.elements.months.value) > 120) {
          form.elements.months.value = "60";
        }
      }
      button.textContent = planning ? "Verifica il piano" : "Simula lo storico";
      document.getElementById("pacWindowNote").textContent = planning
        ? "Il versamento iniziale entra subito. Le rate partono il mese prossimo (fino a 360 mesi / 30 anni). Il rendimento atteso usa automaticamente la media 5Y dell’ETF selezionato (con eventuale cap prudenziale)."
        : "Il versamento iniziale si somma alla prima rata storica (fino a 120 mesi). Con il mese vuoto si usa l’ultima finestra mensile completa.";
    }
    mode.addEventListener("change", () => {
      clearResults();
      form.elements.start_month.value = "";
      syncMode();
      savePacInputs();
      button.disabled = dropdown.disabled;
    });
    form.addEventListener("input", () => {
      if (running || activePlan || !document.getElementById("pacResult").hidden) clearResults();
      updateExpectedReturnDisplay();
      savePacInputs();
    });
    form.addEventListener("change", () => {
      updateExpectedReturnDisplay();
      savePacInputs();
    });
    document.getElementById("pacPlanPolicy").addEventListener("change", () => {
      savePacInputs();
      if (activePlan) renderPlan(activePlan);
    });
    document.getElementById("pacPlanAllocation").addEventListener("change", () => {
      savePacInputs();
      if (activePlan) renderPlan(activePlan);
    });
    restorePacInputs();
    syncMode();
    form.addEventListener("submit", async event => {
      event.preventDefault();
      savePacInputs();
      const planning = mode.value === "plan";
      const currentRequest = ++requestId;
      running = true;
      button.disabled = true;
      status.textContent = planning ? "Verifica degli scenari in corso…" : "Calcolo delle finestre storiche in corso…";
      document.getElementById("pacResult").hidden = true;
      document.getElementById("pacPlanResult").hidden = true;
      activePlan = null;
      const inputs = Object.fromEntries(new FormData(form));
      inputs.report_id = reportId;
      inputs.fractional = inputs.fractional === "true";
      inputs.start_month = inputs.start_month ? inputs.start_month + "-01" : null;
      inputs.compare_tickers = parseCompareTokens();
      if (planning) {
        if (!inputs.initial_etf_pct) inputs.initial_etf_pct = null;
        inputs.annual_return_pct = null;
        inputs.prudent_return_cap_pct = inputs.prudent_return_cap_pct !== undefined && String(inputs.prudent_return_cap_pct).trim() !== ""
          ? inputs.prudent_return_cap_pct
          : null;
        inputs.annual_yield_pct = null;
        inputs.payouts_per_year = null;
        if (!selectedHasDist()) {
          inputs.income_needed_eur = 0;
        }
      }
      try {
        const response = await fetch(planning ? "/api/etf-scouting/pac/plan" : "/api/etf-scouting/pac", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(inputs),
        });
        const report = await response.json();
        if (currentRequest !== requestId) return;
        if (!response.ok) throw new Error(typeof report.detail === "string" ? report.detail : "Verifica i parametri inseriti.");
        if (planning) {
          activePlan = report;
          const previousPolicy = policy.value;
          const available = new Set(report.comparisons.map(item => item.policy));
          policy.replaceChildren(...scenarios.filter(([key]) => available.has(key)).map(([key, label]) => new Option(label, key)));
          if (Number(inputs.income_needed_eur) > 0 && available.has("dist_cash")) policy.value = "dist_cash";
          else if (available.has(previousPolicy)) policy.value = previousPolicy;
          renderPlan(report);
          const initial = report.initial_date
            ? formatMoney.format(report.initial_eur) + " iniziali il " + report.initial_date + " · "
            : "";
          status.textContent = initial + "Rate dal " + report.start + " al " + report.target_date + " · "
            + report.contribution_count + " rate · " + formatMoney.format(report.paid_in_eur) + " complessivi";
        } else {
          render(report);
          status.textContent = "Scenario dal " + report.start + " al " + report.end
            + " · finestre valide tra " + report.coverage.start + " e " + report.coverage.end
            + (report.coverage.rejected_windows ? " · " + report.coverage.rejected_windows + " finestre scartate dopo il controllo degli eventi" : "");
        }
      } catch (error) {
        if (currentRequest === requestId) status.textContent = error.message;
      } finally {
        if (currentRequest === requestId) {
          running = false;
          button.disabled = dropdown.disabled;
        }
      }
    });

    // PAC Multi-ETF sul paniere selezionato (sezione e parametri completamente indipendenti)
    const BASKET_STORAGE_KEY = "etf_basket_pac_inputs_v1";
    let latestBasketIsins = [];
    let latestBasketReportId = null;
    let basketPacRequestId = 0;
    const basketForm = document.getElementById("basketPacForm");
    const basketPacBtn = document.getElementById("runBasketPacBtn");
    const basketPacStatus = document.getElementById("basketPacStatus");
    const basketPacResult = document.getElementById("basketPacResult");
    const basketPacSubtitle = document.getElementById("basketPacSubtitle");
    const basketPacChips = document.getElementById("basketPacChips");
    const basketPacTableBody = document.getElementById("basketPacTableBody");

    function saveBasketPacInputs() {
      if (!basketForm) return;
      try {
        const fields = {};
        basketForm.querySelectorAll("input, select").forEach(el => {
          if (el.name) fields[el.name] = el.value;
        });
        localStorage.setItem(BASKET_STORAGE_KEY, JSON.stringify({ fields }));
      } catch (_) {
        // Ignore storage errors
      }
    }

    function restoreBasketPacInputs() {
      if (!basketForm) return;
      try {
        const raw = localStorage.getItem(BASKET_STORAGE_KEY);
        if (!raw) return;
        const state = JSON.parse(raw);
        if (!state.fields) return;
        basketForm.querySelectorAll("input, select").forEach(el => {
          if (el.name && el.name in state.fields) {
            el.value = String(state.fields[el.name] ?? "");
          }
        });
      } catch (_) {
        // Ignore malformed storage
      }
    }

    function clearBasketPacResult() {
      basketPacRequestId++;
      if (basketPacResult) basketPacResult.hidden = true;
      if (basketPacStatus) basketPacStatus.textContent = "";
      if (basketPacBtn) basketPacBtn.disabled = latestBasketIsins.length < 2;
    }

    function renderBasketChips(items, isins) {
      if (!basketPacChips) return;
      const list = Array.isArray(items) && items.length
        ? items
        : (isins || []).map(isin => ({
            isin,
            ticker: isin,
            name: isin,
            policy: "",
            weightPct: isins.length ? `${(100 / isins.length).toFixed(1)}%` : "",
          }));
      if (list.length < 2) {
        basketPacChips.hidden = true;
        basketPacChips.replaceChildren();
        return;
      }
      basketPacChips.hidden = false;
      basketPacChips.replaceChildren(...list.map(item => {
        const chip = document.createElement("span");
        chip.className = "pac-basket-chip";
        chip.title = `${item.name} (${item.isin})`;
        const strong = document.createElement("strong");
        strong.textContent = item.ticker || item.isin;
        const meta = document.createElement("span");
        meta.textContent = `${item.weightPct}${item.policy && item.policy !== "n.d." ? " · " + item.policy : ""}`;
        chip.append(strong, meta);
        return chip;
      }));
    }

    function renderBasketComparisonTable(data) {
      if (!basketPacTableBody) return;
      const cf = data.cashflow_rebalance;
      const sell = data.annual_sell_rebalance;
      const rows = [
        ["Capitale versato totale", cf.paid_in_eur, sell.paid_in_eur, false],
        ["Controvalore netto finale", cf.final_net_eur, sell.final_net_eur, true],
        [`Potere d’acquisto reale finale (infl. ${Number(data.inflation_pct).toFixed(1)}%)`, cf.final_real_eur, sell.final_real_eur, true],
        ["Imposte su vendite di ribilanciamento", cf.rebalance_tax_paid_eur, sell.rebalance_tax_paid_eur, false],
        ["Imposte su distribuzioni", cf.distribution_tax_paid_eur, sell.distribution_tax_paid_eur, false],
        ["Prelievo annuo stimato (bollo)", cf.annual_levy_eur, sell.annual_levy_eur, false],
        ["Commissioni e spread", cf.trading_cost_eur, sell.trading_cost_eur, false],
        ["Minusvalenze non compensabili", cf.uncompensated_losses_eur, sell.uncompensated_losses_eur, false],
        ["Liquidità residua finale", cf.cash_residual_eur, sell.cash_residual_eur, false],
      ];
      basketPacTableBody.replaceChildren();
      for (const [label, cfVal, sellVal, higherIsBetter] of rows) {
        const tr = basketPacTableBody.insertRow();
        const th = document.createElement("th");
        th.scope = "row";
        th.textContent = label;
        tr.append(th);
        tr.insertCell().textContent = formatMoney.format(cfVal ?? 0);
        tr.insertCell().textContent = formatMoney.format(sellVal ?? 0);
        const diffCell = tr.insertCell();
        const diff = Number(cfVal ?? 0) - Number(sellVal ?? 0);
        if (Math.abs(diff) < 0.005) {
          diffCell.textContent = "—";
        } else {
          const sign = diff > 0 ? "+" : "";
          diffCell.textContent = `${sign}${formatMoney.format(diff)}`;
          if (higherIsBetter) {
            diffCell.className = diff > 0 ? "pac-diff-pos" : "pac-diff-neg";
          } else {
            diffCell.className = diff < 0 ? "pac-diff-pos" : "pac-diff-neg";
          }
        }
      }
    }

    restoreBasketPacInputs();
    if (basketForm) {
      basketForm.addEventListener("input", () => {
        clearBasketPacResult();
        saveBasketPacInputs();
      });
      basketForm.addEventListener("change", () => {
        clearBasketPacResult();
        saveBasketPacInputs();
      });
    }

    document.addEventListener("etf:basket", event => {
      latestBasketIsins = event.detail?.isins || [];
      latestBasketReportId = event.detail?.reportId ?? null;
      clearBasketPacResult();
      renderBasketChips(event.detail?.items, latestBasketIsins);
      if (basketPacBtn) basketPacBtn.disabled = latestBasketIsins.length < 2;
      if (basketPacSubtitle) {
        basketPacSubtitle.textContent = latestBasketIsins.length >= 2
          ? `Paniere attivo con ${latestBasketIsins.length} ETF a pesi uguali (${(100 / latestBasketIsins.length).toFixed(1)}% ciascuno). Confronta ribilanciamento tramite nuove rate (0 € tasse anticipate) vs vendite annuali.`
          : "Nessun paniere attivo (servono almeno 2 ETF idonei per il PAC multi-ETF).";
      }
    });

    if (basketForm) {
      basketForm.addEventListener("submit", async event => {
        event.preventDefault();
        if (latestBasketIsins.length < 2) return;
        saveBasketPacInputs();
        const currentBasketReq = ++basketPacRequestId;
        if (basketPacBtn) basketPacBtn.disabled = true;
        if (basketPacStatus) basketPacStatus.textContent = "Simulazione PAC multi-ETF in corso…";
        if (basketPacResult) basketPacResult.hidden = true;
        const fd = Object.fromEntries(new FormData(basketForm));
        const payload = {
          isins: [...latestBasketIsins],
          report_id: latestBasketReportId,
          initial_eur: fd.initial_eur || 0,
          amount_eur: fd.amount_eur || 400,
          months: fd.months || 120,
          frequency_months: fd.frequency_months || 1,
          commission_eur: fd.commission_eur || 1,
          spread_bps: fd.spread_bps || 10,
          annual_levy_pct: fd.annual_levy_pct || 0.2,
          inflation_pct: fd.inflation_pct || 2.0,
          annual_return_pct: fd.annual_return_pct && String(fd.annual_return_pct).trim() !== "" ? fd.annual_return_pct : null,
          prudent_return_cap_pct: fd.prudent_return_cap_pct && String(fd.prudent_return_cap_pct).trim() !== "" ? fd.prudent_return_cap_pct : null,
        };
        try {
          const resp = await fetch("/api/etf-scouting/pac/basket", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
          });
          const data = await resp.json();
          if (currentBasketReq !== basketPacRequestId) return;
          if (!resp.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Errore simulazione PAC paniere.");
          const cf = data.cashflow_rebalance;
          const sell = data.annual_sell_rebalance;
          const kpis = document.getElementById("basketPacKpis");
          if (kpis) {
            const sign = data.cashflow_advantage_eur >= 0 ? "+" : "";
            const cards = [
              ["Versato totale", formatMoney.format(data.paid_in_eur)],
              ["Netto finale (ribil. da flussi)", formatMoney.format(cf.final_net_eur)],
              [`Reale finale (infl. ${Number(data.inflation_pct).toFixed(1)}%)`, formatMoney.format(cf.final_real_eur)],
              ["Netto finale (vendite annuali)", formatMoney.format(sell.final_net_eur)],
              ["Vantaggio ribil. da flussi", `${sign}${formatMoney.format(data.cashflow_advantage_eur)}`],
              ["Tasse vendite risparmiate", formatMoney.format(data.rebalance_tax_saved_eur)],
            ];
            kpis.innerHTML = cards
              .map(([k, v]) => `<div class="kpi-box"><div class="kpi-label">${k}</div><div class="kpi-val" style="font-size:1.05rem;">${v}</div></div>`)
              .join("");
          }
          renderBasketComparisonTable(data);
          const assump = document.getElementById("basketPacAssumptions");
          if (assump) {
            const etfNotes = (data.etfs || []).map(
              e => `${e.isin} (${e.income_policy || "n.d."}): rend. ${Number(e.annual_return_pct || 0).toFixed(2)}% (${e.return_source || "n.d."}) · aliquota IT ${Number(e.effective_tax_rate_pct || 26).toFixed(1)}%`
            );
            assump.replaceChildren(...[...(data.assumptions || []), ...etfNotes].map(note => {
              const li = document.createElement("li");
              li.textContent = note;
              return li;
            }));
          }
          if (basketPacResult) basketPacResult.hidden = false;
          if (typeof Plotly !== "undefined") {
            const el = document.getElementById("basketPacChart");
            Plotly.react(el, [
              { x: cf.curve.map(p => p.date), y: cf.curve.map(p => p.net_eur), name: "Ribilanciamento da flussi (Netto €)", type: "scatter", mode: "lines", line: { color: "#2563eb", width: 2.2 } },
              { x: sell.curve.map(p => p.date), y: sell.curve.map(p => p.net_eur), name: "Vendite annuali (Netto €)", type: "scatter", mode: "lines", line: { color: "#f59e0b", dash: "dash" } },
              { x: cf.curve.map(p => p.date), y: cf.curve.map(p => p.real_eur), name: "Potere d'acquisto reale (flussi)", type: "scatter", mode: "lines", line: { color: "#10b981", dash: "dashdot" } },
              { x: cf.curve.map(p => p.date), y: cf.curve.map(p => p.paid_in_eur), name: "Versamenti cumulati", type: "scatter", mode: "lines", line: { color: "#94a3b8", dash: "dot" } },
            ], {
              paper_bgcolor: "transparent", plot_bgcolor: "transparent", font: { color: getComputedStyle(el).color },
              margin: { t: 12, r: 12, b: 55, l: 70 }, legend: { orientation: "h", y: -0.22 },
              xaxis: { type: "date" }, yaxis: { title: "Valore (€)" },
            }, { responsive: true, displayModeBar: false });
          }
          if (basketPacStatus) basketPacStatus.textContent = `Simulazione completata su ${data.months} mesi (${(data.months / 12).toFixed(1)} anni) per ${data.etfs.length} ETF.`;
        } catch (err) {
          if (currentBasketReq === basketPacRequestId && basketPacStatus) basketPacStatus.textContent = err.message;
        } finally {
          if (currentBasketReq === basketPacRequestId && basketPacBtn) basketPacBtn.disabled = latestBasketIsins.length < 2;
        }
      });
    }
  });
})();

