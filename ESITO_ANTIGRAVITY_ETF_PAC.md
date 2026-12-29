# Esito Correzioni Antigravity — Scouting ETF e Simulatore PAC (Aggiornamento Post-Collaudo Finale Codex)

**Progetto:** Macro Sector & Stock Analyzer (`D:\Documenti\Macro Sector & Stock Analyzer`)  
**Riferimenti:** `ANTIGRAVITY_CORREZIONI_ETF_PAC.md`, `VERIFICA_CODEX_ETF_PAC.md`, `VERIFICA_CODEX_ETF_PAC_R2.md`, `VERIFICA_CODEX_ETF_PAC_R3.md` e `VERIFICA_CODEX_ETF_PAC_FINALE.md` (Collaudi indipendenti Codex del 27 dicembre 2026)  
**Data aggiornamento:** 27 dicembre 2026  
**Ambiente di verifica:** Python 3.12 (`.venv`), Node.js v26.14.0, Financial Modules Hub collegato in modalità editable (`D:\Documenti\financial_modules_hub`, sola lettura). Database e cache operativi preservati; tutte le prove eseguite su SQLite/directory temporanei isolati. Il servizio operativo e tutti i file di audit non sono stati modificati.

---

## 1. Riepilogo Verifiche e Comandi Eseguiti (Post-Finale · F1 + F2)

| Verifica | Comando | Esito prima | Esito finale |
|---|---|---:|---:|
| Suite test del progetto (`tests/`, con cache locale presente) | `.\.venv\Scripts\python.exe -B -m pytest -q -rs --tb=short` | 155 passed | **155 passed, 0 failed, 0 skipped** (senza cache locale: 154 passed + 1 skipped sulla riconciliazione dati reali SPDR `IE00B979GK47.json`) |
| Audit originale Codex | `.\.venv\Scripts\python.exe -B .\audit\etf_pac_2026-12-27\verifica_etf_pac.py` | 16 passed | **16 passed, 0 failed** |
| Audit supplementare Codex | `.\.venv\Scripts\python.exe -B .\audit\etf_pac_2026-12-27\verifica_post_antigravity.py` | 35 passed | **35 passed, 0 failed** |
| Audit secondo collaudo Codex (R2) | `.\.venv\Scripts\python.exe -B .\audit\etf_pac_2026-12-27\verifica_secondo_collaudo.py` | 11 passed | **11 passed, 0 failed** |
| Audit terzo collaudo Codex (R3) | `.\.venv\Scripts\python.exe -B .\audit\etf_pac_2026-12-27\verifica_terzo_collaudo.py` | 2 passed | **2 passed, 0 failed** |
| Prova JavaScript aggiuntiva F1 | `node .\audit\etf_pac_2026-12-27\verifica_risposte_manuali.cjs` | 1 pass, 2 fail | **3 pass, 0 fail** (`sequenza`, `successo tardivo`, `errore tardivo`) |
| Verifica F2 (stato/tabella/ordinamento dopo errore 422) | DOM simulato Node su `etf_scouting.js` | Aperto | **Superata** (tabella, drawer e suggerimenti svuotati durante attesa e dopo errore; ordinamento non ripristina righe obsolete; invio valido successivo ripristina azioni; scelte PAC utente preservate) |
| Sintassi JS (`etf_scouting.js`, `etf_pac.js`) | `node --check` su entrambi i file | OK | **OK** |
| Integrità file di audit (SHA-256) | `Get-FileHash ... -Algorithm SHA256` | Immutati | `verifica_etf_pac.py`: `A59A9AA75A066D886B0B6C9DF4A6AAE3B261260416AAE9735175712C2502B806`<br>`verifica_post_antigravity.py`: `D9BC045E8D19CB2B0DCCD43845D9799495055E32AEEA764E22E4654E90E7A3B1`<br>`verifica_secondo_collaudo.py`: `B50B781C55F429B2B7CEE3A35764BC21FC9B2FC6A5CE5EDD5D17E8162E33207B` |

### Componenti Financial Modules Hub riutilizzati
- `modules.http.urlopen` (trasporto HTTP condiviso in `app/etf_scouting/data_provider.py`, `universe_loader.py`, `fund_metadata.py`, `profiles.py`).
- `modules.macro.ecb_macro_client.EcbMacroClient` e `modules.macro.ecb_macro_client.DEFAULT_ECB_SERIES` (tasso sui depositi BCE `ecb_deposit_rate` in `app/etf_scouting/gate2.py`, con `fetch_indicator` per data corrente e `fetch_indicator_history` per date `as_of` storiche).
- Tutti i file master di `D:\Documenti\financial_modules_hub` sono stati mantenuti in sola lettura.

---

## 2. Correzioni Applicate sulle 4 Voci Aperte da `VERIFICA_CODEX_ETF_PAC_R2.md`

Le 17 voci già chiuse da Codex al secondo collaudo (**01, 02, 03, 04, 05, 06, 10, 11, 13, 14, 15, 16, 17, 18, 19, 20, 21**) sono state preservate senza regressioni. Di seguito i quattro interventi completati in questo passaggio:

| ID | Priorità | File e funzioni modificati | Intervento eseguito | Prove superate |
|---|---|---|---|---|
| **07** | Alta | `app/etf_scouting/data_provider.py` (`_FAILED_FETCH_ATTEMPTS`, `_FAILED_FETCH_LOCK`, `_get_failed_count`, `_record_failure`, `_clear_failure`, `fetch_universe_series`) | Spostato il tracciamento degli errori persistenti da stato di istanza a registro thread-safe a livello di modulo, isolato per `(cache_dir.resolve(), primary_source, fallback_sources)`, con scadenza TTL (`min(3600s, max(60s, cache_ttl_seconds))`) e azzeramento immediato al primo successo. Richieste HTTP distinte sullo stesso endpoint `/api/etf-scouting/run?refresh=true` avanzano ora regolarmente oltre i 10 errori persistenti e acquisiscono `F10`. | `test_07_tre_richieste_api_con_errori_persistenti`, `test_07_tre_richieste_api_con_risposte_disponibili`, `test_r2_regressions_cross_instance_budget_sector_coverage_rank_and_dual_venue` |
| **08** | Media | `app/etf_scouting/basket.py` (`build_diversified_basket`) | Aggiunto il controllo `sector_coverage < 0.99` sui pesi settoriali: in caso di copertura parziale aggiunge `"sector_partial_coverage"` a `unverified_constraints`, declassa `verification_level` da `"full"` a `"partial"` ed emette avviso esplicito. Inoltre `"benchmarks"` entra in `unverified_constraints` solo quando è necessario come proxy (ossia quando mancano holdings o settori), eliminando la contraddizione `verification_level="full"` + `unverified_constraints=["benchmarks"]` su portafogli con holdings e settori al 100%. | `test_08_coerenza_del_livello_di_verifica[0.1-True]`, `test_08_coerenza_del_livello_di_verifica[1.0-False]`, `test_08_coerenza_del_livello_di_verifica[1.0-True]`, `test_r2_regressions_cross_instance_budget_sector_coverage_rank_and_dual_venue` |
| **09** | Alta | `app/api/etf_scouting_routes.py` (`get_ranking_page`), `app/etf_scouting/gate2.py` (`compute_single_etf_metrics`), `app/static/js/etf_scouting.js` (`buildRowHtml`) | Rimosso `"rank"` da `_COMPARABLE_SORT_FIELDS` in `get_ranking_page` così l'ordinamento per posizione rispetta rigorosamente il rango assegnato dalla pipeline (`1, 2, 3...` in entrambi i versi e sotto filtri), mantenendo la separazione dei confrontabili sulle metriche Gate 2. In `compute_single_etf_metrics`, le serie assenti o con `< 2` punti restituiscono ora `window_comparable=False` (coerente in JSON e CSV). In `etf_scouting.js`, le righe con `window_comparable === false` e osservazioni > 0 mostrano il badge visibile `Finestra parziale` nella colonna `Anni`, conservando invariato lo stato Gate 1. | `test_09_rango_crescente_come_nel_report`, `test_09_serie_assente_non_comparabile_in_api_e_csv`, `test_09_stabilita_indipendente_dalle_serie_brevi`, `test_r2_regressions_cross_instance_budget_sector_coverage_rank_and_dual_venue` |
| **12** | Media | `app/etf_scouting/pipeline.py` (`analyze_manual_tickers`), `app/static/js/etf_scouting.js` (`runManualTickers`) | Quando l'utente inserisce due ticker con piazza esplicita diversa risolti allo stesso ISIN (es. `VGWD.DE, VHYL.MI` o viceversa), `provider_notes` segnala il conflitto indicando entrambi i simboli e la linea mantenuta/ignorata. Lato UI (`runManualTickers` in `etf_scouting.js`), la nota di conflitto viene ora mostrata in testo semplice accanto al riepilogo in `#manualStatus`, corretta la forma singolare (`Analizzato 1 ETF manuale`), e il messaggio viene integralmente sostituito a ogni nuova analisi (anche in caso di errore o successiva ricerca con ticker singolo). | `test_12_due_piazze_esplicite_stesso_isin`, `test_12_avviso_visibile_nell_analisi_manuale` (entrambi gli ordini), `test_r2_regressions_cross_instance_budget_sector_coverage_rank_and_dual_venue` |

---

## 3. Stato Consolidato di Tutte le 21 Voci (01–21)

- **Chiuse al 1° collaudo Codex:** 03, 04, 06, 13, 15, 17, 18, 19, 20 (9/21).
- **Chiuse al 2° collaudo Codex:** 01, 02, 05, 10, 11, 14, 16, 21 (8/21).
- **Chiuse al 3° collaudo Codex:** 07, 08, 09 (3/21).
- **Chiusa al collaudo finale Codex:** 12 (1/21).
- **Completati post-finale (concorrenza e stato errore analisi manuale in `app/static/js/etf_scouting.js`):**
  - **F1:** introdotti `manualRequest` progressivo e `manualAbort` (`AbortController`) in `runManualTickers`; le risposte tardive (sia successi sia errori) e gli `AbortError` vengono ignorati prima di toccare `#manualStatus`, `#manualBody`, `latestManualReport` o l'evento `etf:manual`.
  - **F2:** introdotto `clearManualResults(emptyMessage)` chiamato all'avvio di ogni richiesta e nel ramo di errore della richiesta corrente, che azzera `latestManualReport = null`, svuota `#manualBody`, chiude `#manualAuditDrawer` ed emette `etf:manual` con `rows: []` (preservando i ticker già inseriti dall'utente in `#pacCompareInput`). L'ordinamento su tabella vuota non ripristina righe obsolete; il successivo invio valido ripristina righe, azioni Audit/`+ PAC` e suggerimenti.
- **Totale:** **21/21 voci originali `CORRETTO` + F1 e F2 `CORRETTO`** (**222 prove verdi**: 155 progetto + 16 audit originale + 35 audit supplementare + 11 R2 + 2 R3 + 3 F1 JS).

### Note e limiti residui dichiarati
- **Cache locale nei test:** la riconciliazione su dati reali SPDR (`tests/test_etf_scouting.py`, `IE00B979GK47.json`) è mantenuta intenzionalmente: con cache locale presente passano 155/155 test; con cache ETF vuota passano 154 test e 1 viene saltato.
- **Voce 14:** `avg_daily_turnover_eur` resta azzerato a `None` per ogni data `as_of` esplicita in assenza di volumi giornalieri per punto nello schema cache v2.
- **Prestazioni bootstrap:** il bootstrap in `Decimal` su `_run_window` garantisce identità al centesimo con il piano base; eventuali ottimizzazioni future su orizzonti a 360 mesi dovranno preservare tale esattezza.
