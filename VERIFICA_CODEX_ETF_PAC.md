# Verifica Codex dopo le correzioni di Antigravity

**27 dicembre 2026 · Scouting ETF e simulatore PAC · Collaudo da completare**

**9 voci chiuse, 12 da completare.** Le prove originali passano tutte. I nuovi controlli hanno riprodotto errori che possono cambiare la lettura della classifica, la probabilità mostrata nel PAC e i dati disponibili per l'analisi. Prima di considerare concluso il lavoro, correggere almeno i problemi P1 e rieseguire l'intero collaudo.

Riferimenti locali — [incarico originale](ANTIGRAVITY_CORREZIONI_ETF_PAC.md) · [risposta di Antigravity](ESITO_ANTIGRAVITY_ETF_PAC.md) · [test supplementari](audit/etf_pac_2026-12-27/verifica_post_antigravity.py).

## Risultati delle prove

| Prova | Risultato | Interpretazione |
|---|---:|---|
| Suite di progetto con le 50 serie della cache aggiornate dalla cartella attuale | 150 superati | Confermato l'esito dichiarato per questa cache |
| Stessa suite con cache dell'audit iniziale, senza rete | 149 superati, 1 fallito | Il test manuale pretende un CAGR per VHYL.MI con soli prezzi AEB. Il rifiuto della sede errata è corretto |
| Stessa suite senza cache ETF, senza rete | 148 superati, 2 saltati | Due prove richiedono dati locali |
| [Audit originale](audit/etf_pac_2026-12-27/verifica_etf_pac.py) invariato | 16 superati su 16 | Riprodotte le verifiche di partenza |
| [Controlli aggiuntivi](audit/etf_pac_2026-12-27/verifica_post_antigravity.py) | **15 superati, 20 falliti** | Due esecuzioni concordi. Più varianti possono fallire per la stessa causa |
| Browser su due istanze temporanee | Riprodotti gli errori 05, 09 e 10 | Dati sintetici, interfaccia e API dell'applicazione |
| Ambiente Python nuovo | Import e HTTP 200 | Installazione da requirements, apertura pagina e configurazione ETF |
| JavaScript | Sintassi valida | Verificati entrambi gli script anche con Node e DOM simulato |

Ho classificato come chiusa ogni voce per cui i controlli previsti e quelli aggiuntivi pertinenti sono passati. Le voci 02 e 21 superano il caso principale. Restano aperte per un'etichetta e una richiesta superflua. Le altre dieci voci aperte hanno conseguenze funzionali o sulla qualità delle informazioni.

## Quali problemi sono nuovi

| Origine | Riscontro |
|---|---|
| Regressioni riscontrate confrontando le due versioni | Il pulsante PAC resta bloccato dopo una modifica in corso (05). Un ISIN senza suffisso viene forzato su una borsa (12). Una serie omessa nella mappa manuale causa un `NameError` (12). |
| Nuove informazioni fuorvianti introdotte dalla modifica | Il CSV di report precedenti assegna automaticamente `window_comparable=True` (09). Il nuovo livello di verifica può indicare `full` con copertura parziale (08). La nuova etichetta può affermare «indice verificato» con un solo indice noto (16). |
| Difetti già presenti o risolti solo in parte | Le due colonne fiscali mancavano già prima (10). Erano già presenti l'etichetta «storico 5Y» nel principale (02) e la perdita della seconda richiesta a parità di ISIN (12). Per gli altri casi il rilievo riguarda il comportamento attuale, senza attribuzione automatica alla modifica. |

Confronto con la copia precedente in `test-tmp/review-0ce6c4c1/`. Il progetto locale non offre una coppia di commit prima/dopo per questo intervento. I riferimenti di riga seguenti riguardano il sorgente verificato.

## Verifica delle 21 voci

| ID | Esito | Prova ed evidenza |
|---|---|---|
| 01 | **Parziale · P1** | La liquidità e il caso da 1.070 € sono corretti. Falliscono il versamento anticipato con rate rinviate, due politiche Dist a quote intere e la classe con storico breve. |
| 02 | **Parziale · P3** | Invertendo i ruoli, capitale uguale al centesimo con limite 8%, rendimento manuale 12% e 0%. L'origine dello storico breve viene descritta come quinquennale. |
| 03 | **Chiusa** | I 120 € iniziali sono riconciliati. Anche su 24 mesi e cinque combinazioni rata/commissione il netto più imposte sulle distribuzioni e costi coincide con il versato entro un centesimo in entrambe le modalità. |
| 04 | **Chiusa** | Report mancante o scaduto respinto, ISIN estraneo o sconosciuto e assenza di prezzi automatici respinti. Limite zero rispettato con serie in crescita. Ipotesi manuale esplicita funzionante. |
| 05 | **Parziale · P2** | A → B → vuoto e risposta tardiva di A gestiti bene, ID corretti. Cambiare la rata durante una richiesta blocca il pulsante. |
| 06 | **Chiusa** | Con stacchi noti e rendimento totale zero, su 2.400 € il caso da flussi restituisce 2.342,37 € + 50 € di costi + 7,63 € di trattenute. Con vendite annuali si ottengono 2.340,39 € + 52 € + 7,61 €. Dist senza stacchi rifiutata. |
| 07 | **Parziale · P2** | Con 11 ETF e limite 10, due cicli riusciti convergono al paniere calcolato con tutti i dati. Dieci errori persistenti impediscono di tentare l'undicesimo. |
| 08 | **Parziale · P1** | Corretti gli estremi di informazioni assenti e complete. Restano verifica integrale con solo il 10% dei titoli e messaggi contraddittori su benchmark uguali. |
| 09 | **Parziale · P1** | Le serie brevi sono fuori dal paniere decennale. Ordinamento interattivo, insieme usato per la stabilità e CSV dei vecchi report richiedono interventi. |
| 10 | **Parziale · P1** | Il server usa `tax_unverified` e lascia il netto vuoto anche in CSV. La tabella mostra valori sotto intestazioni errate. |
| 11 | **Parziale · P1** | Firma del client, tasso 3%, Sharpe a un ETF e impronta corretti. La data storica è rispettata nel percorso principale e ignorata nel manuale. |
| 12 | **Parziale · P2** | VHYL.MI isolato rifiuta AEB e accetta MIL. Restano il vincolo indebito sull'ISIN, la precedenza tra duplicati e l'errore nel caso di serie omessa. |
| 13 | **Chiusa** | Prezzo fermo da 90 giorni classificato `needs_review` con data di oggi implicita ed esplicita. |
| 14 | **Parziale · P2** | Il dato futuro non viene copiato. Aggiungere una seduta futura fa però scomparire il controvalore e il relativo avviso storici. |
| 15 | **Chiusa** | Riepilogo e ultimo punto reale coincidono anche con anticipo 1.500 €, inflazione 5% e prima rata a dicembre 2027. |
| 16 | **Parziale · P2** | 434 etichette distinte su 434 coppie in ciascuno dei due report R35 e R36, zero valori «None». Il filtro di una classe nasconde la coppia. Il caso con un solo indice noto è classificato male. |
| 17 | **Chiusa** | Nei percorsi principale e confronto, con metadati di R35 e prezzi sintetici, IE00B3Q19T94, IE00BFXR5Q31 e IE000I8KRLL9 restano Acc, LU0994505336 resta Dist. Un codice sconosciuto senza evidenze resta da verificare. |
| 18 | **Chiusa** | Installazione pulita con PyYAML 6.0.3. Import di `app.main`, pagina `/etf-scouting` e `/api/etf-scouting/config` riusciti. |
| 19 | **Chiusa** | Otto ricerche, una sola lettura completa. Paginazione e selettore PAC coerenti su 3.169 righe e sui 107 risultati «vanguard». La risposta obsoleta viene ignorata. |
| 20 | **Chiusa** | Impronta ripetibile, sensibile al tasso effettivo, versione `2.0-streaming`. Tempo e picco di memoria migliorati sullo stesso campione. |
| 21 | **Parziale · P3** | Con rendimento manuale e soli Acc le richieste sono zero. Il caso automatico scarica i prezzi. Nei panieri misti il provider riceve anche gli Acc superflui. |

## P1 · Correttezza dei risultati e della classifica

### 01 · Il bootstrap può invertire l'esito dell'obiettivo

[Calcolo delle traiettorie](app/etf_scouting/pac_plan.py#L266) · [Preparazione dei parametri](app/etf_scouting/pac_plan.py#L478) · [Scelta della probabilità in pagina](app/static/js/etf_pac.js#L255).

1. Con data 27/12/2026, storico piatto, 10.000 € subito, 12 rate da 100 € dal 01/12/2027, quote frazionarie, prelievo annuo 1%, costi e spread zero, il piano al 100% Acc arriva a **11.000,64 €**. Il bootstrap ha P10, P50 e P90 tutti a **11.093,50 €**. Per l'obiettivo di **11.050 €** mostra **100%**. I rendimenti campionati sono tutti zero. L'errore deriva dal calendario e dal prelievo. Il ciclo simula solo 12 mesi, senza il periodo in cui è già investito l'anticipo.
2. Con quota da 100 €, rata da 10 €, quote intere, stacchi mensili al 12% annuo e rendimento totale nullo, la mediana è 119,23 € contro 119,29 € con reinvestimento e 117,03 € contro 117,29 € con incasso. Il prezzo nel bootstrap scende allo stacco solo se si possiedono già quote.
3. Con una coppia Acc/Dist e solo 135 osservazioni della Dist, il backend omette la distribuzione statistica di quella classe. Nel DOM, selezionando `dist_cash`, compare comunque la mediana Acc di 5.081,56 €. Il ripiego `bsMap[alloc]` usa la classe principale.

**Correzione richiesta.** Allineare calendario, acquisti, stacchi e prelievi al motore del piano. Bloccare la probabilità se manca la combinazione precisa di politica e allocazione. A rendimenti tutti nulli il capitale deve coincidere al centesimo con lo scenario base. Per il primo caso è atteso 0%.

### 09 e 10 · Ordinamento, colonne e vecchi report

- [Classifica](app/static/js/etf_scouting.js#L466) e [intestazioni](app/templates/etf_scouting.html#L271). Nel browser ci sono **27 intestazioni e 25 celle** per riga. `buildRowHtml(r, false)` sopprime entrambe le colonne fiscali. Sotto «CAGR Netto IT» compare R² (0,998 nel caso ATWO) e sotto «Score Netto IT» compare Sharpe (2,28). Abilitare le colonne nella classifica principale, mantenere il layout previsto per la tabella manuale e verificare ogni indicatore per nome e posizione.
- [Ordinamento delle pagine](app/api/etf_scouting_routes.py#L287). Con finestra 10 anni e minimo 5, l'ETF sintetico SPRINT con 5,49 anni parte quinto e diventa la prima riga dopo il clic su «Score Netto IT». Rimane indicato come idoneo senza avviso di incomparabilità. Confermato via API con circa 5,5 e 7 anni. Separare le righe fuori finestra anche dopo ogni ordinamento per punteggio. Esporre periodo, comparabilità e origine del punteggio. Il [gruppo per la stabilità](app/etf_scouting/gate2.py#L491) include ancora gli storici brevi. Verificare che non alterino le posizioni dei comparabili.
- [CSV](app/etf_scouting/cli.py#L113). Ai vecchi report privi del flag viene assegnato automaticamente `True`. In R35, finestra 5 anni, ho contato **812 righe** con data iniziale, storia positiva sotto 4,75 anni e flag vero. Per LU1834983477 risultano 2,75 anni dal 25/03/2024 al 23/12/2026. Esportare «non determinato» o calcolarlo dai dati dello snapshot, senza alterare l'originale.

### 08 · Il livello di verifica sovrastima le informazioni disponibili

[Valutazione del paniere](app/etf_scouting/basket.py#L468). Con `proxy_fallback`, modalità `observed`, due benchmark diversi, settori completi e il 10% dei titoli per fondo, risultano `full`, `constraints_satisfied=true` e nessun vincolo non verificato. Il ramo che misura la copertura parziale è un `elif` che il percorso proxy salta. Con benchmark identici, titoli e settori assenti e compromesso consentito, la risposta contiene sia «Stesso benchmark dichiarato» sia «benchmark distinti».

Verificare sempre la copertura effettiva. Distinguere il rispetto della soglia sui dati osservati dalla verifica completa. Produrre messaggi coerenti con i controlli eseguiti anche nel compromesso.

### 11 · Analisi manuale con tasso successivo alla data scelta

[Analisi manuale](app/etf_scouting/pipeline.py#L775) · [Risoluzione tasso](app/etf_scouting/gate2.py#L465) · [Data passata dal browser](app/static/js/etf_scouting.js#L539).

Con data 20/12/2024 e due osservazioni simulate, 1% al 19/12/2024 e 3% al 23/12/2026, il percorso storico principale seleziona correttamente 0,01. Quello manuale usa 0,03 e produce Sharpe **21,6796** anziché **25,7164**. Il metodo manuale ritaglia i prezzi e omette il tasso datato. Propagare lo stesso tasso effettivo e la relativa fonte in entrambi i percorsi.

Nel test di indisponibilità il ripiego su cache precedente o valore statico è esplicito. Un primo errore resta memorizzato nella cache di processo per la stessa chiave giornaliera. Due richieste immediate hanno causato una sola chiamata. Prevedere un nuovo tentativo dopo un intervallo definito per gli errori temporanei.

## P2 · Funzionamento, copertura e qualità dei dati

### 05 · Pulsante bloccato dopo una modifica in corso

[Gestione richieste PAC](app/static/js/etf_pac.js#L781) · [Riattivazione](app/static/js/etf_pac.js#L878).

Nel browser, con quattro ETF, ho ritardato di tre secondi la risposta del server isolato. Ho avviato «Simula PAC sul paniere» e cambiato la rata da 400 a 410 €. La risposta viene scartata correttamente ma il pulsante rimane disabilitato, senza messaggio. Dopo un nuovo scouting la simulazione completa 120 mesi. Una modifica a risultato acquisito lo nasconde correttamente.

L'evento di modifica incrementa l'identificatore, così il blocco finale della richiesta invalidata non riattiva il pulsante. Quando si annulla il calcolo, ripristinare lo stato del comando in funzione del paniere e dell'eventuale richiesta ancora valida. Conservare il controllo sulle risposte tardive.

### 07 · Le richieste fallite bloccano i lotti successivi

[Ordinamento](app/etf_scouting/pipeline.py#L304) · [Limite per esecuzione](app/etf_scouting/data_provider.py#L740).

Con 11 strumenti, limite 10 e tre aggiornamenti forzati, se F00–F09 non producono prezzi, F10 non viene mai chiamato. Si contano 30 tentativi sui primi dieci. Dare precedenza anche alle serie mai tentate e ruotare i tentativi falliti. Distinguere le serie in attesa, già tentate senza successo e accettate da cache. Mantenere la segnalazione di copertura parziale.

### 12 · La sede deve dipendere dal testo digitato

[Interpretazione e deduplicazione](app/etf_scouting/pipeline.py#L721) · [Verifica della sede](app/etf_scouting/data_provider.py#L719) · [Serie mancante](app/etf_scouting/pipeline.py#L815).

| Input e dati disponibili | Risultato osservato | Risultato richiesto |
|---|---|---|
| `VHYL.MI`, cache AEB, nessuna risposta del provider | Zero osservazioni e indisponibilità per Milano | Corretto. Con cache MIL il CAGR è disponibile |
| `IE00B4L5Y983`, cache AEB, nessuna risposta del provider | Prima 2.559 osservazioni, ora zero e messaggio sulla «sede richiesta (EUNL.DE)» | Per il solo ISIN usare una linea valida dello stesso strumento indicando la sede effettiva. Rispettare il suffisso se digitato |
| `IE00B8GKDB10, VHYL.MI` con sola AEB | Mantiene AEB. Invertendo l'ordine segnala Milano indisponibile | Dare precedenza alla sede esplicita, mantenere entrambe le richieste distinte o rifiutare l'ambiguità |
| `analyze_manual_tickers("VHYL.MI", series_override={})` | Prima zero osservazioni, ora `NameError: deferred_isins` | Gestire la serie assente. La variabile è definita solo nel percorso di scouting generale |

L'ultimo caso riguarda un override o un provider che omette la chiave. Il provider ordinario di solito restituisce un oggetto con zero punti. Non è stato osservato un errore generalizzato dell'endpoint.

Rendere [il test manuale](tests/test_etf_scouting.py#L938) indipendente dalla cache dell'utente. Preparare separatamente dati MIL, AEB e nessun dato, controllando anche l'URL TradingView e l'assenza di metriche in caso di rifiuto. Il controllo attuale verifica la presenza del file di SPPD ma pretende anche prezzi milanesi per VHYL.

### 14 · Il segnale storico cambia aggiungendo una seduta futura

[Ritaglio](app/etf_scouting/data_provider.py#L595) · [Segnalazioni](app/etf_scouting/pipeline.py#L240).

Con serie terminata entro la data richiesta, controvalore 1.000 € e segnalazione di bassa liquidità, aggiungendo un unico punto futuro e aggiornando la media aggregata, allo stesso giorno il controvalore diventa `None` e la segnalazione scompare. La correzione elimina il valore futuro. Per garantire la ripetibilità servono una media datata o i volumi delle singole sedute. Se mancano le evidenze temporali, mantenere lo stato «non disponibile» in modo coerente nelle due prove.

### 16 · Una sola classe documentata non verifica l'indice della coppia

[Abbinamento](app/etf_scouting/pac.py#L88) · [Etichetta](app/etf_scouting/pac.py#L155).

Il caso sintetico con indice Acc «Global Horizon Equity USD» e sola denominazione Dist «Global Horizon Equity EUR Dist» produce «indice verificato». La funzione controlla solo la prima classe. Richiedere evidenze coerenti su entrambe, altrimenti indicare il confronto per nome o evitare la coppia. Questo caso limite non è emerso tra le 434 coppie di R35.

Nella prova a video la ricerca Vanguard con «Tutto l'universo» includeva tre strumenti e una coppia. Restringendo all'ISIN della classe Acc, la coppia e la Dist sono scomparse. Dal pulsante PAC della riga rimasta ho completato il piano a 120 rate da 400 €. La riga della liquidità indicava 48.000 € e un ammanco di 8.000 € sull'obiettivo di 56.000 €.

## P3 · Informazioni e richieste superflue

- **02 — Fonte del rendimento.** In [pac_plan.py](app/etf_scouting/pac_plan.py#L219), con 525 osservazioni giornaliere di borsa e limite all'8% lo storico è di circa due anni. L'etichetta lo presenta come «storico 5Y». Conservare la descrizione della durata calcolata prima di applicare il limite.
- **21 — Paniere misto.** In [etf_scouting_routes.py](app/api/etf_scouting_routes.py#L657), con rendimento manuale 3%, AAA Acc e BBB Dist, il provider riceve entrambi gli strumenti. Bastano i dati della Dist per lo stacco. Limitare la lista da inviare e mantenere il recupero completo in automatico. Il test conta i simboli passati al provider, senza dedurre il numero di richieste esterne effettive.

## Prestazioni e compatibilità

Misura ripetuta su copie del codice precedente e attuale, con gli stessi dati e lo stesso interprete. I tempi dipendono dal carico locale.

| Misura | Prima | Dopo |
|---|---:|---:|
| Otto richieste FastAPI TestClient per i prefissi da «v» a «vanguard», totale | 3.045 ms | 484,2 ms |
| Mediana per richiesta, compreso il primo accesso | 359,45 ms | 20,35 ms |
| Letture complete SQLite del report R35 a partire da cache in memoria vuota | 8 | 1 |
| Impronta di 50 serie, 111.834 punti, mediana di cinque esecuzioni | 313,3 ms | 148,2 ms |
| Picco di memoria Python del solo calcolo dell'impronta, misurato separatamente | 30,704 MiB | 0,105 MiB |

La ricerca è stata misurata inviando tutti gli otto prefissi di proposito, senza il ritardo di 180 ms applicato dall'interfaccia. Nei due casi la ricerca finale dà 107 righe e 107 ISIN PAC. La paginazione ricostruisce le 3.169 righe del report completo. La scadenza simulata di R35 restituisce 404 anche dopo un accesso in memoria. Gli export rispondono 200, con 3.169 record JSON e 3.170 righe CSV inclusa l'intestazione. Il problema del contenuto CSV è descritto alla voce 09.

Per l'impronta ho eseguito separatamente i due blocchi di codice con gli stessi dati in memoria, misurando con `perf_counter` e `tracemalloc`. Ogni versione è deterministica sul suo input. Le due versioni usano formati diversi.

## Come ripetere il collaudo

Usare una copia isolata dalla radice del progetto con Python dell'ambiente applicativo e Node disponibili. Le prove supplementari sono esterne alla raccolta automatica di `tests/`. Il loro esito attuale è intenzionalmente visibile come fallimento finché i comportamenti descritti persistono.

```powershell
.\.venv\Scripts\python.exe -B -m pytest -q -rs --tb=short
.\.venv\Scripts\python.exe -B audit\etf_pac_2026-12-27\verifica_etf_pac.py
.\.venv\Scripts\python.exe -B audit\etf_pac_2026-12-27\verifica_post_antigravity.py
node --check app\static\js\etf_pac.js
node --check app\static\js\etf_scouting.js
```

Per il prossimo passaggio, conservare i due file di audit e aggiungere i test di regressione del prodotto in `tests/`. Se cambia il contratto di una funzione o la struttura delle pagine, documentare la prova equivalente. Ripetere nel browser l'ordinamento a 10 anni, l'allineamento delle colonne, i filtri di coppia, il piano dalla singola riga e la modifica durante il PAC sul paniere. Registrare risultati e limiti per ID.

**Provenienza e limiti.** Il codice applicativo, le impostazioni e il servizio operativo sono rimasti invariati. I report R35 e R36 sono stati letti in sola lettura. Le prove di scrittura, i database di test, le cache copiate e le istanze web sono rimasti separati. I controlli finanziari usano dati sintetici o già disponibili. Non sono stati verificati nuovi prezzi o tassi in diretta, operatività del broker, corrispondenza con rendiconti fiscali o installazione in produzione.

Per gli interventi successivi seguire [AGENTS.md](AGENTS.md) e `D:\Documenti\financial_modules_hub\AGENT_INSTRUCTIONS_PROMPT.md`. In questa verifica ho riutilizzato l'installazione di Financial Modules Hub per `modules.macro.ecb_macro_client.EcbMacroClient` e `DEFAULT_ECB_SERIES`, con risposte controllate. I file master dell'Hub sono rimasti invariati. Il trasporto HTTP e i provider di mercato live restano fuori dal collaudo.
