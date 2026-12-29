(() => {
  let latestReport = null;
  let scoutingRequest = 0;
  let batchRunning = false;
  let batchCancelRequested = false;
  let batchAbort = null;
  let latestManualReport = null;
  let manualRequest = 0;
  let manualAbort = null;
  let sortCol = "rank";
  let sortDir = 1;
  let rankingOffset = 0;
  let rankingRequest = 0;
  let rankingAbort = null;
  let searchDebounceTimer = null;
  const rankingPageSize = 50;
  let manualSortCol = "final_score";
  let manualSortDir = -1;
  const SCOUTING_STORAGE_KEY = "etf_scouting_inputs_v2";

  const PRESETS = {
    core_default: {
      asset_class: "equity",
      exposure_tier: "core_and_dividend",
      strategy: "any",
      income_policy: "acc",
      require_eur_hedged: "false",
      exclude_leveraged_and_inverse: "true",
      max_ter_pct: "0.40",
      min_aum_eur_m: "100",
      evaluation_window_years: "5",
      rank_by_net_tax: "true",
    },
    core_only: {
      asset_class: "equity",
      exposure_tier: "core_broad",
      strategy: "any",
      income_policy: "acc",
      require_eur_hedged: "false",
      exclude_leveraged_and_inverse: "true",
      max_ter_pct: "0.35",
      min_aum_eur_m: "100",
      evaluation_window_years: "5",
      rank_by_net_tax: "true",
    },
    dividend: {
      asset_class: "equity",
      exposure_tier: "all",
      strategy: "dividend",
      income_policy: "both",
      require_eur_hedged: "false",
      exclude_leveraged_and_inverse: "true",
      max_ter_pct: "0.40",
      min_aum_eur_m: "100",
      evaluation_window_years: "5",
      rank_by_net_tax: "true",
    },
    bond_wl: {
      asset_class: "bond",
      exposure_tier: "all",
      strategy: "any",
      income_policy: "acc",
      require_eur_hedged: "false",
      exclude_leveraged_and_inverse: "true",
      max_ter_pct: "0.30",
      min_aum_eur_m: "100",
      evaluation_window_years: "5",
      rank_by_net_tax: "true",
    },
    money_market: {
      asset_class: "money_market",
      exposure_tier: "all",
      strategy: "any",
      income_policy: "acc",
      require_eur_hedged: "false",
      exclude_leveraged_and_inverse: "true",
      max_ter_pct: "0.25",
      min_aum_eur_m: "100",
      evaluation_window_years: "5",
      rank_by_net_tax: "true",
    },
    all_equity: {
      asset_class: "equity",
      exposure_tier: "all",
      strategy: "any",
      income_policy: "both",
      require_eur_hedged: "false",
      exclude_leveraged_and_inverse: "true",
      max_ter_pct: "0.40",
      min_aum_eur_m: "100",
      evaluation_window_years: "5",
      rank_by_net_tax: "true",
    },
  };

  async function loadIbkrStatus() {
    const pill = document.getElementById("ibkrStatusPill");
    if (!pill) return;
    const textEl = pill.querySelector(".ibkr-text");
    pill.className = "ibkr-pill is-loading";
    if (textEl) textEl.textContent = "IBKR: verifica…";
    try {
      const resp = await fetch("/api/providers/ibkr/status");
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const st = await resp.json();
      const ports = (st.candidate_ports || [st.port]).join(", ");
      if (!st.enabled) {
        pill.className = "ibkr-pill is-disabled";
        if (textEl) textEl.textContent = "IBKR disabilitato";
        pill.title = "IBKR disabilitato (.env IBKR_ENABLED=false). Clicca per ricontrollare.";
      } else if (!st.ibapi_installed) {
        pill.className = "ibkr-pill is-offline";
        if (textEl) textEl.textContent = "IBKR: ibapi assente";
        pill.title = "Libreria Python ibapi non installata. Clicca per ricontrollare.";
      } else if (st.connected) {
        const isPaper = st.account_mode === "paper";
        pill.className = `ibkr-pill ${isPaper ? "is-paper" : "is-live"}`;
        const modeTag = isPaper ? "Demo" : st.account_mode === "live" ? "Live" : "Custom";
        const clientShort = st.client_type === "IB Gateway" ? "Gateway" : (st.client_type || "API");
        if (textEl) textEl.textContent = `IBKR ${modeTag} · ${clientShort} :${st.active_port}`;
        pill.title = `Connesso in sola lettura su ${st.host}:${st.active_port} (${st.port_label || "IBKR"}) · Market data: ${st.requested_market_data_label}. Auto-rilevamento porte: ${ports}. Clicca per ricontrollare.`;
      } else {
        pill.className = "ibkr-pill is-offline";
        if (textEl) textEl.textContent = "IBKR offline";
        pill.title = `Nessun IB Gateway / TWS raggiungibile su ${st.host} (porte controllate: ${ports}). Avvia TWS o IB Gateway (Live o Demo) e clicca per ricontrollare.`;
      }
    } catch (err) {
      pill.className = "ibkr-pill is-offline";
      if (textEl) textEl.textContent = "IBKR: stato n/d";
      pill.title = `Impossibile verificare lo stato IBKR: ${err.message}`;
    }
  }

  function saveScoutingInputs() {
    try {
      const state = { form: {}, filters: {}, manual: {} };
      const form = document.getElementById("scoutingForm");
      if (form) {
        form.querySelectorAll("input, select, textarea").forEach((el) => {
          if (!el.name) return;
          state.form[el.name] = el.type === "checkbox" ? el.checked : el.value;
        });
      }
      const searchEl = document.getElementById("searchFilter");
      const statusEl = document.getElementById("statusFilter");
      if (searchEl) state.filters.search = searchEl.value;
      if (statusEl) state.filters.status = statusEl.value;
      const manualInput = document.getElementById("manualTickersInput");
      const manualRefresh = document.getElementById("manualRefreshCheck");
      if (manualInput) state.manual.tickers = manualInput.value;
      if (manualRefresh) state.manual.refresh = manualRefresh.checked;
      localStorage.setItem(SCOUTING_STORAGE_KEY, JSON.stringify(state));
    } catch (_) {
      // Ignore storage quota/privacy errors
    }
  }

  function restoreScoutingInputs() {
    try {
      const raw = localStorage.getItem(SCOUTING_STORAGE_KEY);
      if (!raw) return;
      const state = JSON.parse(raw);
      const form = document.getElementById("scoutingForm");
      if (form && state.form) {
        form.querySelectorAll("input, select, textarea").forEach((el) => {
          if (!el.name || !(el.name in state.form)) return;
          if (el.type === "checkbox") el.checked = Boolean(state.form[el.name]);
          else el.value = String(state.form[el.name] ?? "");
        });
      }
      const searchEl = document.getElementById("searchFilter");
      const statusEl = document.getElementById("statusFilter");
      if (searchEl && state.filters && typeof state.filters.search === "string") {
        searchEl.value = state.filters.search;
      }
      if (statusEl && state.filters && typeof state.filters.status === "string") {
        if ([...statusEl.options].some((o) => o.value === state.filters.status)) {
          statusEl.value = state.filters.status;
        }
      }
      const manualInput = document.getElementById("manualTickersInput");
      const manualRefresh = document.getElementById("manualRefreshCheck");
      if (manualInput && state.manual && typeof state.manual.tickers === "string") {
        manualInput.value = state.manual.tickers;
      }
      if (manualRefresh && state.manual && typeof state.manual.refresh === "boolean") {
        manualRefresh.checked = state.manual.refresh;
      }
    } catch (_) {
      // Ignore malformed storage
    }
  }

  const fmtPct = (v, d = 2) => (v === null || v === undefined ? "n.d." : `${(v * 100).toFixed(d)}%`);
  const fmtNum = (v, d = 2) => (v === null || v === undefined ? "n.d." : Number(v).toFixed(d));
  const fmtEur = (v) =>
    v === null || v === undefined
      ? "n.d."
      : new Intl.NumberFormat("it-IT", { style: "currency", currency: "EUR" }).format(v);
  const esc = (v) =>
    String(v ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  const safeUrl = (url) => (/^https?:\/\//i.test(String(url || "")) ? esc(url) : "#");

  function showAlert(msg, isError = false) {
    const el = document.getElementById("scoutingAlert");
    if (!msg) {
      el.hidden = true;
      return;
    }
    el.hidden = false;
    el.textContent = msg;
    el.style.borderColor = isError ? "#ef4444" : "#3b82f6";
  }

  function buildQueryParams(forceRefresh = false) {
    const form = document.getElementById("scoutingForm");
    const fd = new FormData(form);
    const params = new URLSearchParams();
    for (const [k, v] of fd.entries()) {
      if (v !== null && String(v).trim() !== "") {
        params.set(k, String(v).trim());
      }
    }
    if (forceRefresh) params.set("refresh", "true");
    return params;
  }

  function getSortValue(row, col) {
    const g1 = row.gate1 || {};
    const g2 = row.gate2 || {};
    switch (col) {
      case "rank": return row.rank;
      case "ticker": return resolveTicker(row);
      case "isin": return row.isin;
      case "status": return g1.status;
      case "area": return row.area;
      case "sector_label": return row.sector_label;
      case "income_policy": return row.income_policy;
      case "domicile": return row.domicile;
      case "ter_pct": return row.ter_pct;
      case "aum_eur_m": return row.aum_eur_m;
      case "history_years": return g1.history_years;
      case "ret_5y": return (g2.returns_by_horizon || {})["5Y"];
      default: return g2[col];
    }
  }

  function renderKpis(report) {
    const s = report.summary;
    const b = report.basket || {};
    const mg = b.metrics_gross || {};
    const tx = report.tax_italy || {};
    const fmtInt = (n) => new Intl.NumberFormat("it-IT").format(n || 0);
    const strip = document.getElementById("kpiStrip");
    const cards = [
      ["ETF nell'universo (Xetra)", fmtInt(s.universe_total)],
      ["Idonei Gate 1", `${fmtInt(s.eligible_count)} su ${fmtInt(s.universe_total)}`],
      ["Da verificare", fmtInt(s.needs_review_count)],
      ["Storia insufficiente", fmtInt(s.insufficient_history_count)],
      ["Esclusi Gate 1", fmtInt(s.excluded_count)],
      ["Paniere selezionato", `${s.basket_size} ETF`],
      ["CAGR Lordo Paniere", fmtPct(mg.cagr_total)],
      ["R² Paniere", fmtNum(mg.r_squared, 3)],
      ["Netto Liquidabile IT", fmtEur(tx.final_net_liquidable_eur)],
    ];
    strip.innerHTML = cards
      .map(([k, v]) => `<div class="kpi-box"><div class="kpi-label">${k}</div><div class="kpi-val">${v}</div></div>`)
      .join("");
    const noteEl = document.getElementById("universeSummaryNote");
    if (noteEl) {
      noteEl.textContent = `Universo ufficiale Xetra + catalogo verificato: ${fmtInt(s.universe_total)} ETF · Idonei Gate 1: ${fmtInt(s.eligible_count)} · Da verificare: ${fmtInt(s.needs_review_count)} · Storia insufficiente: ${fmtInt(s.insufficient_history_count)} · Esclusi Gate 1: ${fmtInt(s.excluded_count)}`;
      if (s.cross_checked_count !== undefined) {
        noteEl.textContent += ` · Catalogo verificato: ${fmtInt(s.issuer_catalog_count)} · Anagrafiche incrociate: ${fmtInt(s.cross_checked_count)}`;
      }
      const xetra = s.universe_total - s.issuer_catalog_count;
      if (xetra > 0 && s.cross_checked_count !== undefined) {
        const pct = (100 * s.cross_checked_count / xetra).toLocaleString("it-IT", { maximumFractionDigits: 2 });
        noteEl.textContent += ` su ${fmtInt(xetra)} aggiunte da Xetra (${pct}%)`;
      }
      if (s.complete_count !== undefined && s.universe_total > 0) {
        const coverage = (100 * s.complete_count / s.universe_total).toLocaleString("it-IT", { maximumFractionDigits: 2 });
        noteEl.textContent += ` | AUM e TER/OCF disponibili: ${fmtInt(s.complete_count)} (${coverage}%)`;
      }
      if (s.aum_missing_count !== undefined) {
        noteEl.textContent += ` · AUM mancanti: ${fmtInt(s.aum_missing_count)} · TER mancanti: ${fmtInt(s.ter_missing_count)}`;
      }
    }
  }

  function resolveTicker(row) {
    if (row.ticker && row.ticker !== "n.d.") return row.ticker;
    const md = row.market_data || {};
    if (md.ticker_used) return String(md.ticker_used).trim().toUpperCase().split(".")[0];
    return "n.d.";
  }

  function renderAuditDrawer(row, drawerId = "auditDrawer") {
    const drawer = document.getElementById(drawerId);
    if (!drawer) return;
    drawer.hidden = false;
    const g1 = row.gate1;
    const md = row.market_data;
    const ma = row.metadata_audit;
    const g2 = row.gate2;
    const calRows = Object.entries(g2.calendar_returns || {})
      .map(([y, v]) => `<span><strong>${esc(y)}</strong>: ${esc(fmtPct(v))}</span>`)
      .join(" · ");
    const horRows = Object.entries(g2.returns_by_horizon || {})
      .map(([h, v]) => `<span><strong>${esc(h)}</strong>: ${esc(fmtPct(v))}</span>`)
      .join(" · ");
    const auditItems = (g1.audit || [])
      .map(
        (a) =>
          `<li><code>${esc(a.field)}</code> = <strong>${esc(JSON.stringify(a.value))}</strong> · fonte: ${esc(a.source)} · data: ${esc(a.as_of || "n.d.")} · conf: <em>${esc(a.confidence)}</em>${a.note ? ` (${esc(a.note)})` : ""}</li>`
      )
      .join("");
    const financialSources = Object.entries(ma.financial_fields || {}).filter(([key]) => key !== "profile").map(([field, item]) =>
      `<a href="${safeUrl(item.source_url)}" target="_blank" rel="noopener">${field === "aum_eur_m" ? "Fonte AUM" : "Fonte TER"} · ${esc(item.source)}</a>`
    ).join(" · ");
    const tv = resolveTradingView(row);
    const closeId = `closeAuditBtn_${drawerId}`;
    drawer.innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:center;">
        <h3>Audit Trail · ${esc(resolveTicker(row))} · ${esc(row.isin)} — ${esc(row.name)}</h3>
        <button type="button" id="${esc(closeId)}">Chiudi</button>
      </div>
      <p><strong>Settore:</strong> ${esc(resolveSector(row))} · <strong>Ruolo:</strong> ${esc(row.exposure_tier || "n.d.")} · <strong>White List:</strong> ${row.white_list_pct !== undefined ? esc(row.white_list_pct) + "%" : "0%"} · <strong>Grafico:</strong> <a href="${safeUrl(tv.url)}" target="_blank" rel="noopener">Apri ${esc(tv.sym)} su TradingView ↗</a></p>
      ${row.tax_efficiency ? `<p><strong>Efficienza fiscale (IT):</strong> <strong>${esc(row.tax_efficiency.label)}</strong> — ${esc(row.tax_efficiency.reason)}${g2.net_cagr_it !== null && g2.net_cagr_it !== undefined ? ` · CAGR Netto IT: <strong>${esc(fmtPct(g2.net_cagr_it))}</strong>` : ""}${g2.tax_drag_annual_bps !== null && g2.tax_drag_annual_bps !== undefined ? ` · Fiscal drag: ${esc(g2.tax_drag_annual_bps.toFixed(0))} bps/anno` : ""}</p>` : ""}
      <p><strong>Fonte prezzi:</strong> ${esc(md.source)} (${esc(md.ticker_used || "n.d.")} · ${esc(md.exchange_used || "n.d.")} · valuta ${esc(md.original_currency)}, obs=${esc(md.observations)}, dividendi=${esc(md.dividends_count)}${md.avg_daily_turnover_eur ? `, scambi medi ~${esc(fmtEur(md.avg_daily_turnover_eur))}/g` : ""}, confidenza=${esc(md.confidence)})</p>
      <p><strong>Anagrafica:</strong> ${esc(ma.source)} (as_of ${esc(ma.as_of || "n.d.")}, copertura holdings ${esc(ma.holdings_coverage_pct)}%, settori ${esc(ma.sector_coverage_pct)}%)${ma.source_url ? ` · <a href="${safeUrl(ma.source_url)}" target="_blank" rel="noopener">${ma.profile_verified ? "Profilo ETF" : "Scheda ufficiale"}</a>` : ""}</p>
      ${ma.profile_verified && ma.financial_fields?.profile ? `<p><strong>Controllo ISIN</strong> ${esc(ma.financial_fields.profile.note)} <a href="${safeUrl(ma.financial_fields.profile.second_url)}" target="_blank" rel="noopener">Seconda fonte</a></p>` : ""}
      ${financialSources ? `<p>${financialSources}</p>` : ""}
      <p><strong>Orizzonti annualizzati:</strong> ${horRows || "n.d."}</p>
      <p><strong>Rendimenti per anno solare:</strong> ${calRows || "n.d."}</p>
      ${g1.hard_fail_reasons.length ? `<p style="color:#ef4444;"><strong>Motivi esclusione Gate 1:</strong> ${esc(g1.hard_fail_reasons.join(" | "))}</p>` : ""}
      ${g1.review_reasons?.length ? `<p><strong>Da verificare:</strong> ${esc(g1.review_reasons.join(" | "))}</p>` : ""}
      ${g1.preference_flags.length ? `<p style="color:#f59e0b;"><strong>Flag preferenze:</strong> ${esc(g1.preference_flags.join(" | "))}</p>` : ""}
      ${md.warnings.length ? `<p style="color:#f59e0b;"><strong>Avvisi serie:</strong> ${esc(md.warnings.join(" | "))}</p>` : ""}
      <details open><summary>Campi auditati (${(g1.audit || []).length})</summary><ul>${auditItems}</ul></details>
    `;
    document.getElementById(closeId).onclick = () => {
      drawer.hidden = true;
    };
  }

  const EX_MAP = {
    IBIS: "XETR", IBIS2: "XETR", XETRA: "XETR", GER: "XETR",
    BVME: "MIL", "BVME.ETF": "MIL", MIL: "MIL",
    AEB: "EURONEXT", AMS: "EURONEXT", SBF: "EURONEXT", EPA: "EURONEXT",
    LSE: "LSE", LSEETF: "LSE", EBS: "SIX", SWX: "SIX",
  };

  const SECTOR_PATTERNS = [
    [/\bTECH|\bINF\.?\s*TECH|\bSEMICON|\bCYBER|\bDIGITAL/i, "Tecnologia"],
    [/\bHEALTH|\bPHARMA|\bBIOTECH/i, "Salute"],
    [/\bFINAN|\bBANK|\bINSUR/i, "Finanziari"],
    [/\bCLEAN\s*EN|\bRENEW|\bSOLAR/i, "Energia pulita"],
    [/\bENERG|\bOIL\b|\bGAS\b/i, "Energia"],
    [/\bUTILIT/i, "Utilities"],
    [/\bINDUS|\bAERO|\bDEFEN|\bINFRA/i, "Industriali"],
    [/\bREAL\s*EST|\bPROP|\bREIT/i, "Immobiliare"],
    [/\bCOMMUN|\bTELECOM|\bMEDIA/i, "Comunicazioni"],
    [/\bSTAPLE|\bFOOD\b/i, "Consumi difensivi"],
    [/\bDISCRET|\bLUXURY|\bRETAIL/i, "Consumi ciclici"],
    [/\bMATER|\bMINING|\bGOLD/i, "Materiali / Commodity"],
  ];

  function resolveSector(row) {
    if (row.sector_label) return row.sector_label;
    const name = String(row.name || "");
    for (const [re, label] of SECTOR_PATTERNS) {
      if (re.test(name)) return label;
    }
    if (row.strategy === "bond") return "Obbligazionario";
    if (row.strategy === "commodity") return "Commodity";
    return "Azionario multisettore";
  }

  function resolveTradingView(row) {
    if (row.tradingview_url && !row.tradingview_url.includes(`symbol=${row.isin}`)) {
      return { url: row.tradingview_url, sym: row.tradingview_symbol || row.isin };
    }
    const md = row.market_data || {};
    if (md.ticker_used) {
      let t = String(md.ticker_used).trim().toUpperCase();
      let ex = EX_MAP[String(md.exchange_used || "").trim().toUpperCase()] || "XETR";
      if (t.endsWith(".DE")) { t = t.slice(0, -3); ex = "XETR"; }
      else if (t.endsWith(".MI")) { t = t.slice(0, -3); ex = "MIL"; }
      else if (t.endsWith(".AS") || t.endsWith(".PA")) { t = t.slice(0, -3); ex = "EURONEXT"; }
      const sym = `${ex}:${t}`;
      return { url: `https://it.tradingview.com/chart/?symbol=${encodeURIComponent(sym)}`, sym };
    }
    return { url: `https://it.tradingview.com/search/?query=${encodeURIComponent(row.isin)}`, sym: row.isin };
  }

  function buildRowHtml(r, includeNetCols = true) {
    const g1 = r.gate1;
    const g2 = r.gate2;
    const badgeCls =
      g1.status === "manual"
        ? "badge-manual"
        : g1.status === "eligible"
          ? "badge-eligible"
          : g1.status === "insufficient_history"
            ? "badge-insufficient"
            : g1.status === "needs_review"
              ? "badge-review"
              : "badge-excluded";
    const r5 = (g2.returns_by_horizon || {})["5Y"];
    const flags = r.quality_flags.length ? r.quality_flags.slice(0, 2).join(", ") : "OK";
    const tv = resolveTradingView(r);
    const ticker = resolveTicker(r);
    const taxEff = r.tax_efficiency || { tier: "unknown", label: "n.d.", reason: "" };
    const rowTaxCls =
      taxEff.tier === "high"
        ? "tax-eff-high"
        : taxEff.tier === "medium"
          ? "tax-eff-medium"
          : taxEff.tier === "low"
            ? "tax-eff-low"
            : "";
    return `
      <tr class="${rowTaxCls}" title="${esc(taxEff.reason ? `Efficienza fiscale ${taxEff.label}: ${taxEff.reason}` : "")}">
        <td>${esc(r.rank)}</td>
        <td><code><strong>${esc(ticker)}</strong></code></td>
        <td>
          <strong>${esc(r.isin)}</strong>
          ${r.in_basket ? '<span class="badge badge-basket">Paniere</span>' : ""}
          ${r.white_list_pct >= 50 ? `<span class="badge badge-eligible" title="Quota stimata titoli di Stato White List (12,5%)">WL ${esc(Math.round(r.white_list_pct))}%</span>` : ""}
          <a href="${safeUrl(tv.url)}" target="_blank" rel="noopener" title="Apri grafico ${esc(tv.sym)} su TradingView" style="margin-left:0.4rem; font-size:0.78rem; font-weight:600;">📈 TradingView ↗</a>
          <br><small>${esc(r.name)}</small>
        </td>
        <td><span class="badge ${badgeCls}">${esc(g1.status_label)}</span></td>
        <td>${esc(r.area)}</td>
        <td><small>${esc(resolveSector(r))}</small></td>
        <td>${r.income_policy === "unknown" ? "n.d." : esc(r.income_policy)}</td>
        <td>${esc(r.domicile)}</td>
        <td>${r.ter_pct !== null ? r.ter_pct.toFixed(2) : "n.d."}</td>
        <td>${r.aum_eur_m !== null ? r.aum_eur_m.toFixed(0) : "n.d."}${r.aum_scope === "share_class" ? " <small>(classe)</small>" : ""}</td>
        <td>${g1.history_years.toFixed(2)}${g2.window_comparable === false && g2.observations > 0 ? '<br><small class="badge badge-review" title="Serie storica inferiore alla finestra di confronto richiesta">Finestra parziale</small>' : ""}</td>
        <td>${fmtPct(g2.cagr_reg)}</td>
        ${includeNetCols ? `<td>${fmtPct(g2.net_cagr_it)}</td>` : ""}
        <td>${fmtNum(g2.r_squared, 3)}</td>
        <td>${fmtPct(g2.primary_score)}</td>
        <td>${includeNetCols ? fmtPct(g2.final_score) : `<strong>${fmtPct(g2.final_score)}</strong>`}</td>
        ${includeNetCols ? `<td><strong>${fmtPct(g2.net_final_score)}</strong></td>` : ""}
        <td>${fmtNum(g2.calmar, 2)}</td>
        <td>${fmtNum(g2.sharpe, 2)}</td>
        <td>${fmtNum(g2.sortino, 2)}</td>
        <td>${fmtPct(g2.volatility)}</td>
        <td>${fmtPct(g2.max_drawdown)}</td>
        <td>${fmtPct(g2.ulcer_index)}</td>
        <td>${fmtPct(r5)}</td>
        <td>${fmtNum(g2.rank_instability, 2)}</td>
        <td>${r.gate2.tracking_difference_pct !== null ? r.gate2.tracking_difference_pct.toFixed(2) + "%" : "n.d."}</td>
        <td><small>${esc(flags)}</small><br><button type="button" data-audit="${esc(r.isin)}">Audit</button>
          ${r.pac_available ? `<button type="button" data-pac="${esc(r.isin)}" aria-label="Simula PAC ${esc(r.isin)}">PAC</button>` : ""}
          ${g1.status === "manual" ? `<button type="button" data-pac-compare="${esc(r.input_token || r.isin)}" title="Aggiungi questo ETF al confronto nel Simulatore PAC">+ PAC</button>` : ""}</td>
      </tr>
    `;
  }

  async function renderRankingTable() {
    if (!latestReport) return;
    const request = ++rankingRequest;
    if (rankingAbort) {
      try { rankingAbort.abort(); } catch (_) {}
    }
    rankingAbort = typeof AbortController !== "undefined" ? new AbortController() : null;
    const reportId = latestReport.report_id;
    const previous = document.getElementById("rankingPrev");
    const next = document.getElementById("rankingNext");
    const status = document.getElementById("rankingPageStatus");
    previous.disabled = next.disabled = true;
    const params = new URLSearchParams({
      report_id: reportId,
      status: document.getElementById("statusFilter").value,
      q: document.getElementById("searchFilter").value.trim(),
      sort_by: sortCol,
      ascending: sortDir > 0,
      offset: rankingOffset,
      limit: rankingPageSize,
    });
    try {
      const response = await fetch(`/api/etf-scouting/ranking?${params}`, rankingAbort ? { signal: rankingAbort.signal } : undefined);
      const page = await response.json();
      if (request !== rankingRequest || reportId !== latestReport.report_id) return;
      if (!response.ok) throw new Error(typeof page.detail === "string" ? page.detail : "Impossibile caricare la classifica.");
      renderRankingRows(page.rows, page.pac_isins, reportId);
      status.textContent = page.total
        ? `${rankingOffset + 1}–${rankingOffset + page.rows.length} di ${page.total} ETF` : "Nessun ETF corrispondente.";
      previous.disabled = rankingOffset === 0;
      next.disabled = rankingOffset + rankingPageSize >= page.total;
    } catch (error) {
      if (error && error.name === "AbortError") return;
      if (request !== rankingRequest || reportId !== latestReport.report_id) return;
      renderRankingRows([], [], reportId);
      status.textContent = error.message;
    }
  }

  function renderRankingRows(rows, pacIsins, reportId) {
    const body = document.getElementById("rankingBody");
    body.innerHTML = rows.map((r) => buildRowHtml(r, true)).join("");
    document.dispatchEvent(new CustomEvent("etf:ranking", {
      detail: { reportId, isins: pacIsins },
    }));
    body.querySelectorAll("button[data-pac]").forEach(button => button.addEventListener("click", () => {
      document.dispatchEvent(new CustomEvent("etf:pac-select", { detail: button.dataset.pac }));
      document.getElementById("pac").scrollIntoView();
    }));

    body.querySelectorAll("button[data-audit]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const isin = btn.getAttribute("data-audit");
        const row = rows.find((x) => x.isin === isin);
        if (row) renderAuditDrawer(row, "auditDrawer");
      });
    });
  }

  function renderManualTable() {
    const body = document.getElementById("manualBody");
    if (!body || !latestManualReport) return;
    let rows = [...(latestManualReport.ranking || [])];
    if (!rows.length) {
      body.innerHTML = '<tr><td colspan="25" class="empty">Nessun risultato per i ticker inseriti.</td></tr>';
      return;
    }
    rows.sort((a, b) => {
      const va = getSortValue(a, manualSortCol);
      const vb = getSortValue(b, manualSortCol);
      if (va === null || va === undefined) return 1;
      if (vb === null || vb === undefined) return -1;
      if (typeof va === "string" && typeof vb === "string") return va.localeCompare(vb) * manualSortDir;
      return (va - vb) * manualSortDir;
    });
    body.innerHTML = rows.map((r) => buildRowHtml(r, false)).join("");
    document.dispatchEvent(new CustomEvent("etf:manual", {
      detail: {
        rows: rows.map((r) => ({
          token: r.input_token || r.isin,
          isin: r.isin,
          ticker: resolveTicker(r),
          name: r.name,
        })),
      },
    }));
    body.querySelectorAll("button[data-pac-compare]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const token = btn.getAttribute("data-pac-compare");
        if (token) {
          document.dispatchEvent(new CustomEvent("etf:pac-compare-add", { detail: { token } }));
          document.getElementById("pac")?.scrollIntoView({ behavior: "smooth" });
        }
      });
    });
    body.querySelectorAll("button[data-audit]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const isin = btn.getAttribute("data-audit");
        const row = latestManualReport.ranking.find((x) => x.isin === isin);
        if (row) renderAuditDrawer(row, "manualAuditDrawer");
      });
    });
  }

  function clearManualResults(emptyMessage) {
    latestManualReport = null;
    const body = document.getElementById("manualBody");
    if (body) {
      body.innerHTML = `<tr><td colspan="25" class="empty">${esc(emptyMessage)}</td></tr>`;
    }
    const drawer = document.getElementById("manualAuditDrawer");
    if (drawer) {
      drawer.hidden = true;
      drawer.innerHTML = "";
    }
    document.dispatchEvent(new CustomEvent("etf:manual", { detail: { rows: [] } }));
  }

  async function runManualTickers() {
    const raw = (document.getElementById("manualTickersInput")?.value || "").trim();
    const statusEl = document.getElementById("manualStatus");
    const request = ++manualRequest;
    if (manualAbort) {
      try { manualAbort.abort(); } catch (_) {}
      manualAbort = null;
    }
    if (!raw) {
      clearManualResults("Nessun ticker manuale analizzato.");
      if (statusEl) statusEl.textContent = "Inserisci almeno un ticker o ISIN.";
      return;
    }
    clearManualResults("Analisi ticker manuali in corso…");
    if (statusEl) statusEl.textContent = "Analisi ticker manuali in corso…";
    const controller = typeof AbortController !== "undefined" ? new AbortController() : null;
    manualAbort = controller;
    try {
      const params = new URLSearchParams({ tickers: raw });
      const asOf = document.querySelector('#scoutingForm input[name="as_of_date"]')?.value;
      if (asOf) params.set("as_of_date", asOf);
      if (document.getElementById("manualRefreshCheck")?.checked) params.set("refresh", "true");
      const resp = await fetch(
        `/api/etf-scouting/manual?${params.toString()}`,
        controller ? { signal: controller.signal } : undefined
      );
      const report = await resp.json();
      if (request !== manualRequest) return;
      if (!resp.ok) throw new Error(typeof report.detail === "string" ? report.detail : `Errore HTTP ${resp.status}`);
      latestManualReport = report;
      if (statusEl) {
        const count = Number(latestManualReport.count || 0);
        const countLabel = count === 1 ? "Analizzato 1 ETF manuale" : `Analizzati ${count} ETF manuali`;
        const conflictNotes = (latestManualReport.provider_notes || []).filter(
          (note) => typeof note === "string" && note.includes("Conflitto piazza")
        );
        const baseMsg = `${countLabel} (${latestManualReport.requested_tickers.join(", ")}).`;
        statusEl.textContent = conflictNotes.length ? `${baseMsg} ${conflictNotes.join(" ")}` : baseMsg;
      }
      renderManualTable();
    } catch (err) {
      if (err && err.name === "AbortError") return;
      if (request !== manualRequest) return;
      clearManualResults("Nessun risultato disponibile per l’ultima richiesta.");
      if (statusEl) statusEl.textContent = `Errore analisi manuale: ${err.message}`;
    } finally {
      if (manualAbort === controller) manualAbort = null;
    }
  }

  function renderCharts(report) {
    if (typeof Plotly === "undefined") return;
    const b = report.basket || {};
    const tx = report.tax_italy || {};
    const baseLayout = {
      paper_bgcolor: "rgba(0,0,0,0)",
      plot_bgcolor: "rgba(0,0,0,0)",
      font: { color: "#e2e8f0", size: 11 },
      margin: { t: 20, r: 20, b: 40, l: 60 },
      legend: { orientation: "h", y: -0.2 },
    };

    for (const id of ["basketEquityChart", "individualEquityChart", "corrHeatmap", "sectorOverlapHeatmap"]) {
      Plotly.purge(id);
    }
    const netCurve = tx.equity_curve_net || [];
    const grossCurve = b.equity_curve_gross || [];
    if (grossCurve.length) {
      Plotly.newPlot(
        "basketEquityChart",
        [
          { x: grossCurve.map((p) => p.date), y: grossCurve.map((p) => p.value_eur), name: "Paniere Lordo (€)", type: "scatter", mode: "lines", line: { color: "#38bdf8", width: 2.2 } },
          { x: netCurve.map((p) => p.date), y: netCurve.map((p) => p.net_liquidable_eur), name: "Paniere Netto Liquidabile IT (€)", type: "scatter", mode: "lines", line: { color: "#10b981", width: 2.2 } },
        ],
        { ...baseLayout, yaxis: { title: "Valore (€)" } },
        { responsive: true }
      );
    }

    const indTraces = [];
    Object.entries(report.individual_curves || {}).forEach(([isin, item]) => {
      const c = item.curve || [];
      indTraces.push({
        x: c.map((p) => p.date),
        y: c.map((p) => p.gross_value_eur),
        name: `${isin} Lordo`,
        type: "scatter",
        mode: "lines",
      });
      indTraces.push({
        x: c.map((p) => p.date),
        y: c.map((p) => p.net_liquidable_eur),
        name: `${isin} Netto IT`,
        type: "scatter",
        mode: "lines",
        line: { dash: "dot" },
      });
    });
    if (indTraces.length) {
      Plotly.newPlot("individualEquityChart", indTraces, { ...baseLayout, yaxis: { title: "Valore (€)" } }, { responsive: true });
    }

    // Correlation heatmap
    const corrMat = b.correlation_matrix || {};
    const corrKeys = Object.keys(corrMat);
    if (corrKeys.length) {
      const z = corrKeys.map((r) => corrKeys.map((c) => corrMat[r][c]));
      Plotly.newPlot(
        "corrHeatmap",
        [{ x: corrKeys, y: corrKeys, z, type: "heatmap", colorscale: "RdBu", reversescale: true, zmin: -1, zmax: 1 }],
        { ...baseLayout, margin: { t: 15, r: 20, b: 80, l: 100 } },
        { responsive: true }
      );
    }

    // Sector overlap heatmap
    const secMat = b.sector_overlap_matrix || {};
    const secKeys = Object.keys(secMat);
    if (secKeys.length) {
      const z = secKeys.map((r) => secKeys.map((c) => (secMat[r][c] !== null ? +(secMat[r][c] * 100).toFixed(1) : null)));
      Plotly.newPlot(
        "sectorOverlapHeatmap",
        [{ x: secKeys, y: secKeys, z, type: "heatmap", colorscale: "YlOrRd", zmin: 0, zmax: 100 }],
        { ...baseLayout, margin: { t: 15, r: 20, b: 80, l: 100 } },
        { responsive: true }
      );
    }
  }

  function renderBasketAndTax(report) {
    const b = report.basket || {};
    const selectedIsins = b.selected_isins || [];
    const byIsin = new Map((report.ranking || []).map((r) => [r.isin, r]));
    const mg = b.metrics_gross || {};
    const tx = report.tax_italy || {};
    document.getElementById("basketMeta").textContent =
      selectedIsins.length
        ? `${selectedIsins.length} ETF a pesi uguali · Corr. max: ${b.max_observed_correlation !== null && b.max_observed_correlation !== undefined ? Number(b.max_observed_correlation).toFixed(2) : "n.d."}${b.max_observed_downside_correlation !== null && b.max_observed_downside_correlation !== undefined ? ` · Corr. ribassi max: ${Number(b.max_observed_downside_correlation).toFixed(2)}` : ""}${mg.max_drawdown !== null && mg.max_drawdown !== undefined ? ` · MaxDD paniere: ${fmtPct(mg.max_drawdown)}` : ""}${tx.net_cagr !== null && tx.net_cagr !== undefined ? ` · CAGR Netto IT: ${fmtPct(tx.net_cagr)}` : ""}`
        : "Nessun paniere costruito";

    const validityBox = document.getElementById("basketValidityBox");
    const val = b.validity || null;
    if (validityBox) {
      if (!val || !selectedIsins.length) {
        validityBox.hidden = true;
        validityBox.replaceChildren();
      } else {
        const statusKey = val.status || "initial";
        validityBox.hidden = false;
        validityBox.className = `basket-validity-box is-${statusKey}`;
        const badgeClass = statusKey === "maintained" ? "badge-eligible" : statusKey === "changed" ? "badge-insufficient" : "badge-review";
        const badgeLabel = statusKey === "maintained" ? "Paniere confermato (stabile)" : statusKey === "changed" ? "Paniere aggiornato" : "Prima definizione";
        const macroTxt = val.macro_regime ? `Regime macro: <strong>${esc(val.macro_regime)}</strong>` : "Regime macro: <em>non rilevato</em>";
        const diffParts = [];
        if (Array.isArray(val.added_isins) && val.added_isins.length && statusKey === "changed") {
          diffParts.push(`<span class="pac-diff-pos">+ Entrati: ${esc(val.added_isins.join(", "))}</span>`);
        }
        if (Array.isArray(val.removed_isins) && val.removed_isins.length && statusKey === "changed") {
          diffParts.push(`<span class="pac-diff-neg">− Usciti: ${esc(val.removed_isins.join(", "))}</span>`);
        }
        const hist = Array.isArray(val.history) ? val.history : [];
        const histHtml = hist.length > 1
          ? `<details style="margin-top:0.25rem;"><summary style="font-size:0.8rem;">Storico modifiche del paniere (${hist.length})</summary><ul style="margin:0.35rem 0 0 1.1rem; font-size:0.8rem;">${hist.map(h => `<li><strong>${esc(h.valid_since)}</strong> (${esc(h.status === "initial" ? "creato" : "modificato")}${h.macro_regime ? ` · macro: ${esc(h.macro_regime)}` : ""}): <code>${esc((h.selected_isins || []).join(", "))}</code> — ${esc(h.change_reason || "")}</li>`).join("")}</ul></details>`
          : "";
        validityBox.innerHTML = `
          <div class="basket-validity-head">
            <div><span class="badge ${badgeClass}">${badgeLabel}</span> <strong style="margin-left:0.45rem;">Valido dal ${esc(val.valid_since || "n.d.")}</strong></div>
            <div class="basket-validity-meta">
              <span>Ultimo controllo: ${esc(val.last_verified_date || "n.d.")}</span>
              <span>${macroTxt}</span>
            </div>
          </div>
          <div><strong>Motivo ultima modifica:</strong> ${esc(val.change_reason || "n.d.")}</div>
          ${val.stability_note ? `<div class="section-note" style="margin:0;">${esc(val.stability_note)}</div>` : ""}
          ${diffParts.length ? `<div style="display:flex; gap:1rem; flex-wrap:wrap; font-size:0.82rem;">${diffParts.join("")}</div>` : ""}
          ${histHtml}
        `;
      }
    }

    const jumpBtn = document.getElementById("jumpBasketPacBtn");
    if (jumpBtn) jumpBtn.disabled = selectedIsins.length < 2;

    const sumBody = document.getElementById("basketSummaryBody");
    const roleMap = b.basket_roles || {};
    if (sumBody) {
      if (!selectedIsins.length) {
        sumBody.innerHTML = '<tr><td colspan="9" class="empty">Nessun paniere costruito con i filtri correnti.</td></tr>';
      } else {
        const wMap = b.weights || {};
        sumBody.innerHTML = selectedIsins.map((isin) => {
          const row = byIsin.get(isin);
          const weightPct = wMap[isin] !== undefined ? `${(wMap[isin] * 100).toFixed(1)}%` : `${(100 / selectedIsins.length).toFixed(1)}%`;
          const roleLabel = roleMap[isin] || "Diversificatore";
          const roleCls = roleLabel === "Core" ? "basket-role-core" : roleLabel === "Difensivo" ? "basket-role-defensive" : "basket-role-diversifier";
          const roleBadge = `<span class="basket-role-badge ${roleCls}">${esc(roleLabel)}</span>`;
          if (!row) {
            return `<tr><td><code>n.d.</code></td><td><strong>${esc(isin)}</strong></td><td>${roleBadge}</td><td>n.d.</td><td>n.d.</td><td>${esc(weightPct)}</td><td>n.d.</td><td>n.d.</td><td>n.d.</td></tr>`;
          }
          const tv = resolveTradingView(row);
          const g2 = row.gate2 || {};
          return `
            <tr>
              <td><code><strong>${esc(resolveTicker(row))}</strong></code></td>
              <td><strong>${esc(row.isin)}</strong> <a href="${safeUrl(tv.url)}" target="_blank" rel="noopener" style="font-size:0.78rem; margin-left:0.35rem;">📈 TradingView ↗</a><br><small>${esc(row.name)}</small></td>
              <td>${roleBadge}</td>
              <td>${esc(row.area)}</td>
              <td>${esc(row.income_policy)}</td>
              <td><strong>${esc(weightPct)}</strong></td>
              <td>${row.ter_pct !== null && row.ter_pct !== undefined ? row.ter_pct.toFixed(2) + "%" : "n.d."}</td>
              <td><strong>${fmtPct(g2.net_cagr_it)}</strong></td>
              <td>${fmtPct(g2.max_drawdown)}</td>
            </tr>
          `;
        }).join("");
      }
    }

    const wMap = b.weights || {};
    const basketItems = selectedIsins.map((isin) => {
      const row = byIsin.get(isin);
      const weightPct = wMap[isin] !== undefined ? `${(wMap[isin] * 100).toFixed(1)}%` : `${(100 / selectedIsins.length).toFixed(1)}%`;
      return {
        isin,
        ticker: row ? resolveTicker(row) : isin,
        name: row?.name || isin,
        policy: row?.income_policy || "n.d.",
        weightPct,
      };
    });
    document.dispatchEvent(new CustomEvent("etf:basket", {
      detail: { reportId: report.report_id, isins: selectedIsins, items: basketItems },
    }));

    const warnUl = document.getElementById("basketWarnings");
    warnUl.replaceChildren(
      ...(b.constraint_warnings || []).map((w) => {
        const li = document.createElement("li");
        li.textContent = w;
        return li;
      })
    );

    const taxNotes = document.getElementById("taxNotes");
    const unavailable = report.tax_unavailable_isins || [];
    const notes = [...(tx.notes || [])];
    if (unavailable.length) notes.push("Simulazione netta sospesa: prezzi non rettificati o distribuzioni non disponibili per " + unavailable.join(", ") + ".");
    taxNotes.replaceChildren(...notes.map(note => {
      const item = document.createElement("p");
      item.textContent = note;
      return item;
    }));
    const taxBody = document.getElementById("taxBody");
    taxBody.innerHTML = (tx.annual_summary || [])
      .map(
        (r) => `
          <tr>
            <td><strong>${r.year}</strong></td>
            <td>${r.end_date}</td>
            <td>${fmtEur(r.gross_value_eur)}</td>
            <td>${fmtEur(r.cost_basis_eur)}</td>
            <td>${fmtEur(r.distribution_tax_paid_eur)}</td>
            <td>${fmtEur(r.rebalance_cg_tax_paid_eur)}</td>
            <td>${fmtEur(r.stamp_duty_paid_eur)}</td>
            <td>${fmtEur(r.latent_tax_eur)}</td>
            <td>${fmtEur(r.uncompensated_etf_losses_eur)}</td>
            <td><strong>${fmtEur(r.net_liquidable_eur)}</strong></td>
          </tr>
        `
      )
      .join("");

    const manifestEl = document.getElementById("manifestBox");
    if (manifestEl) {
      manifestEl.textContent = JSON.stringify(
        { reproducibility: report.reproducibility, provider_notes: report.provider_notes },
        null,
        2
      );
    }
    document.getElementById("disclaimerBar").textContent = report.disclaimer || "";
  }

  function applyScoutingReport(report) {
    latestReport = report;
    rankingOffset = 0;
    for (const [id, format] of [["exportCsvLink", "csv"], ["exportJsonLink", "json"]]) {
      const link = document.getElementById(id);
      if (!link) continue;
      link.href = "/api/etf-scouting/export/" + format + "?report_id=" + encodeURIComponent(report.report_id);
      link.hidden = false;
    }
    renderKpis(latestReport);
    renderRankingTable();
    renderBasketAndTax(latestReport);
    if (document.getElementById("picDetailsSection")?.open) {
      renderCharts(latestReport);
    }
  }

  function updateBatchBanner(report) {
    const bar = document.getElementById("batchCompletionBar");
    const textEl = document.getElementById("batchCompletionText");
    const startBtn = document.getElementById("completeAllBatchesBtn");
    const stopBtn = document.getElementById("stopBatchesBtn");
    const track = document.getElementById("batchTrack");
    if (!bar || !textEl) return;

    const deferred = Number(report?.summary?.deferred_price_count || 0);
    if (deferred <= 0) {
      bar.hidden = true;
      if (track) track.hidden = true;
      if (stopBtn) stopBtn.hidden = true;
      if (startBtn) startBtn.disabled = false;
      return;
    }
    const estBatches = Math.max(1, Math.ceil(deferred / 80));
    bar.hidden = false;
    if (!batchRunning) {
      textEl.textContent = `Copertura prezzi parziale: ${deferred} ETF ancora da acquisire (~${estBatches} ${estBatches === 1 ? "lotto" : "lotti"} da 80). Paniere provvisorio.`;
      if (startBtn) {
        startBtn.hidden = false;
        startBtn.disabled = false;
      }
      if (stopBtn) stopBtn.hidden = true;
      if (track) track.hidden = true;
    }
  }

  async function completeAllBatches() {
    if (batchRunning) return;
    const initialDeferred = Number(latestReport?.summary?.deferred_price_count || 0);
    if (initialDeferred <= 0) return;

    batchRunning = true;
    batchCancelRequested = false;
    const request = ++scoutingRequest;

    const refreshBtn = document.getElementById("refreshLiveBtn");
    const submitBtn = document.querySelector('#scoutingForm button[type="submit"]');
    const startBtn = document.getElementById("completeAllBatchesBtn");
    const stopBtn = document.getElementById("stopBatchesBtn");
    const textEl = document.getElementById("batchCompletionText");
    const track = document.getElementById("batchTrack");
    const fill = document.getElementById("batchFill");

    if (refreshBtn) refreshBtn.disabled = true;
    if (submitBtn) submitBtn.disabled = true;
    if (startBtn) startBtn.disabled = true;
    if (stopBtn) {
      stopBtn.hidden = false;
      stopBtn.disabled = false;
    }
    if (track) track.hidden = false;
    if (fill) fill.style.width = "4%";

    const maxRuns = Math.min(40, Math.ceil(initialDeferred / 20) + 5);
    const estTotal = Math.max(1, Math.ceil(initialDeferred / 80));
    let currentDeferred = initialDeferred;
    let step = 0;

    try {
      while (currentDeferred > 0 && !batchCancelRequested && step < maxRuns) {
        step += 1;
        if (textEl) {
          textEl.textContent = `Acquisizione automatica in corso · lotto ${step}/${Math.max(step, estTotal)} · mancanti: ${currentDeferred} ETF (iniziali: ${initialDeferred})…`;
        }
        showAlert(`Acquisizione automatica lotto ${step}: scaricamento dati prezzi per i prossimi 80 ETF…`);

        batchAbort = new AbortController();
        const params = buildQueryParams(false);
        const resp = await fetch(`/api/etf-scouting/run?${params.toString()}`, { signal: batchAbort.signal });
        if (!resp.ok) throw new Error(`Errore HTTP ${resp.status}`);
        const report = await resp.json();
        if (request !== scoutingRequest) return;

        applyScoutingReport(report);
        const nextDeferred = Number(report?.summary?.deferred_price_count || 0);
        const doneCount = Math.max(0, initialDeferred - nextDeferred);
        const pctDone = initialDeferred > 0 ? Math.min(100, Math.round((doneCount / initialDeferred) * 100)) : 100;
        if (fill) fill.style.width = `${Math.max(5, pctDone)}%`;

        if (nextDeferred <= 0) {
          currentDeferred = 0;
          showAlert("Acquisizione completata: tutti gli ETF idonei hanno ora i dati di prezzo in cache.");
          break;
        }
        if (nextDeferred >= currentDeferred) {
          currentDeferred = nextDeferred;
          showAlert(
            `Acquisizione automatica fermata: nessun ulteriore progresso nell'ultimo lotto (restano ${nextDeferred} ETF in attesa).`,
            true
          );
          break;
        }
        currentDeferred = nextDeferred;
      }

      if (batchCancelRequested && currentDeferred > 0) {
        showAlert(`Acquisizione automatica interrotta dall'utente. Restano ${currentDeferred} ETF da acquisire.`);
      }
    } catch (err) {
      if (err && err.name === "AbortError") {
        showAlert(`Acquisizione automatica interrotta. Restano ${currentDeferred} ETF da acquisire.`);
      } else if (request === scoutingRequest) {
        showAlert(`Errore durante l'acquisizione automatica: ${err.message}`, true);
      }
    } finally {
      batchAbort = null;
      batchRunning = false;
      batchCancelRequested = false;
      if (request === scoutingRequest) {
        if (refreshBtn) refreshBtn.disabled = false;
        if (submitBtn) submitBtn.disabled = false;
        updateBatchBanner(latestReport);
      }
    }
  }

  async function runScouting(forceRefresh = false) {
    if (batchRunning) {
      batchCancelRequested = true;
      if (batchAbort) batchAbort.abort();
    }
    const request = ++scoutingRequest;
    const refreshBtn = document.getElementById("refreshLiveBtn");
    const submitBtn = document.querySelector('#scoutingForm button[type="submit"]');
    const startBtn = document.getElementById("completeAllBatchesBtn");
    if (refreshBtn) refreshBtn.disabled = true;
    if (submitBtn) submitBtn.disabled = true;
    if (startBtn) startBtn.disabled = true;
    showAlert(forceRefresh ? "Aggiornamento dati live dai provider (IBKR / fallback) in corso…" : "Calcolo scouting ETF in corso…");
    try {
      const params = buildQueryParams(forceRefresh);
      const resp = await fetch(`/api/etf-scouting/run?${params.toString()}`);
      if (!resp.ok) throw new Error(`Errore HTTP ${resp.status}`);
      const report = await resp.json();
      if (request !== scoutingRequest) return;
      applyScoutingReport(report);
      const alertNotes = (report.provider_notes || []).filter(note =>
        note.startsWith("Anagrafica datata indisponibile") || note.startsWith("Snapshot Xetra indisponibile")
      );
      showAlert(alertNotes.join(" "));
      updateBatchBanner(report);
    } catch (err) {
      if (request !== scoutingRequest) return;
      showAlert(`Errore esecuzione scouting: ${err.message}`, true);
    } finally {
      if (request === scoutingRequest) {
        if (refreshBtn) refreshBtn.disabled = false;
        if (submitBtn) submitBtn.disabled = false;
        if (startBtn) startBtn.disabled = false;
      }
    }
  }

  function initHeaderTooltips() {
    const tooltip = document.getElementById("colTooltip");
    if (!tooltip) return;

    const positionTooltip = (x, y) => {
      const margin = 12;
      const rect = tooltip.getBoundingClientRect();
      let left = x + 12;
      let top = y + 16;
      if (left + rect.width + margin > window.innerWidth) {
        left = Math.max(margin, window.innerWidth - rect.width - margin);
      }
      if (top + rect.height + margin > window.innerHeight) {
        top = Math.max(margin, y - rect.height - 12);
      }
      tooltip.style.left = `${left}px`;
      tooltip.style.top = `${top}px`;
    };

    const showTip = (th, x, y) => {
      const tip = th.getAttribute("data-tip");
      if (!tip) return;
      const heading = document.createElement("strong");
      heading.textContent = th.textContent.trim();
      const body = document.createTextNode(tip);
      tooltip.replaceChildren(heading, body);
      tooltip.hidden = false;
      positionTooltip(x, y);
    };

    const hideTip = () => {
      tooltip.hidden = true;
    };

    document.querySelectorAll("th[data-tip]").forEach((th) => {
      th.setAttribute("tabindex", "0");
      th.addEventListener("mouseenter", (e) => showTip(th, e.clientX, e.clientY));
      th.addEventListener("mousemove", (e) => {
        if (!tooltip.hidden) positionTooltip(e.clientX, e.clientY);
      });
      th.addEventListener("mouseleave", hideTip);
      th.addEventListener("focus", () => {
        const r = th.getBoundingClientRect();
        showTip(th, r.left, r.bottom);
      });
      th.addEventListener("blur", hideTip);
    });
  }

  document.addEventListener("DOMContentLoaded", () => {
    restoreScoutingInputs();
    initHeaderTooltips();
    const scoutingForm = document.getElementById("scoutingForm");
    document.querySelectorAll(".preset-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const presetKey = btn.getAttribute("data-preset");
        const preset = PRESETS[presetKey];
        if (!preset) return;
        document.querySelectorAll(".preset-btn").forEach((b) => b.classList.toggle("primary", b === btn));
        Object.entries(preset).forEach(([k, v]) => {
          const el = scoutingForm.elements[k];
          if (el) el.value = v;
        });
        sortCol = "rank";
        sortDir = 1;
        rankingOffset = 0;
        saveScoutingInputs();
        runScouting(false);
      });
    });
    scoutingForm.addEventListener("input", saveScoutingInputs);
    scoutingForm.addEventListener("change", saveScoutingInputs);
    scoutingForm.addEventListener("submit", (e) => {
      e.preventDefault();
      saveScoutingInputs();
      runScouting(false);
    });
    document.getElementById("refreshLiveBtn").addEventListener("click", () => runScouting(true));
    document.getElementById("statusFilter").addEventListener("change", () => {
      saveScoutingInputs();
      rankingOffset = 0;
      renderRankingTable();
    });
    const searchEl = document.getElementById("searchFilter");
    if (searchEl) {
      searchEl.addEventListener("input", () => {
        saveScoutingInputs();
        rankingOffset = 0;
        if (searchDebounceTimer) clearTimeout(searchDebounceTimer);
        searchDebounceTimer = setTimeout(() => {
          renderRankingTable();
        }, 180);
      });
    }
    const ASC_COLS = new Set(["rank", "isin", "ticker", "area", "sector_label", "domicile", "status", "ter_pct", "volatility", "ulcer_index", "rank_instability"]);
    document.querySelectorAll(".sortable-th").forEach((th) => {
      th.addEventListener("click", () => {
        const col = th.getAttribute("data-sort");
        if (sortCol === col) sortDir *= -1;
        else {
          sortCol = col;
          sortDir = ASC_COLS.has(col) ? 1 : -1;
        }
        rankingOffset = 0;
        renderRankingTable();
      });
    });
    document.getElementById("rankingPrev").addEventListener("click", () => {
      rankingOffset = Math.max(0, rankingOffset - rankingPageSize);
      renderRankingTable();
    });
    document.getElementById("rankingNext").addEventListener("click", () => {
      rankingOffset += rankingPageSize;
      renderRankingTable();
    });
    const manualForm = document.getElementById("manualForm");
    if (manualForm) {
      manualForm.addEventListener("input", saveScoutingInputs);
      manualForm.addEventListener("change", saveScoutingInputs);
      manualForm.addEventListener("submit", (e) => {
        e.preventDefault();
        saveScoutingInputs();
        runManualTickers();
      });
    }
    document.querySelectorAll(".sortable-th-manual").forEach((th) => {
      th.addEventListener("click", () => {
        const col = th.getAttribute("data-sort");
        if (manualSortCol === col) manualSortDir *= -1;
        else {
          manualSortCol = col;
          manualSortDir = ASC_COLS.has(col) ? 1 : -1;
        }
        renderManualTable();
      });
    });
    const picDetails = document.getElementById("picDetailsSection");
    if (picDetails) {
      picDetails.addEventListener("toggle", () => {
        if (picDetails.open && latestReport) {
          renderCharts(latestReport);
        }
      });
    }
    const jumpBasketPacBtn = document.getElementById("jumpBasketPacBtn");
    if (jumpBasketPacBtn) {
      jumpBasketPacBtn.addEventListener("click", () => {
        document.getElementById("basketPacSection")?.scrollIntoView({ behavior: "smooth" });
        const basketForm = document.getElementById("basketPacForm");
        const runBtn = document.getElementById("runBasketPacBtn");
        if (basketForm && runBtn && !runBtn.disabled) {
          if (typeof basketForm.requestSubmit === "function") basketForm.requestSubmit();
          else runBtn.click();
        }
      });
    }
    document.getElementById("ibkrStatusPill")?.addEventListener("click", loadIbkrStatus);
    document.getElementById("completeAllBatchesBtn")?.addEventListener("click", completeAllBatches);
    document.getElementById("stopBatchesBtn")?.addEventListener("click", () => {
      batchCancelRequested = true;
      if (batchAbort) batchAbort.abort();
    });
    void loadIbkrStatus();
    runScouting(false);
  });
})();
