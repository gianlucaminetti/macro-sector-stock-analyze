# Macro Sector & Stock Analyzer

Applicazione locale per un investitore privato italiano: combina quadro macroeconomico, rischi geopolitici, ranking settoriale e shortlist azionaria in un flusso auditabile. È uno strumento di ricerca, non un consulente finanziario, non genera ordini e non promette rendimenti.

Per imparare a leggere e usare ogni sezione della dashboard, consultare il [Manuale utente](MANUALE_UTENTE.md). Questo README resta il riferimento per installazione, configurazione e dettagli tecnici.

Il runtime corrente opera in modalità **reale a copertura parziale**. Costruisce un universo dinamico circoscritto a USA, Europa e Cina/Hong Kong con gli scanner Interactive Brokers, acquisisce classificazione e Fundamental Ratios, classifica i settori e seleziona i migliori titoli dei settori in testa. BCE/Eurostat/World Bank/FRED alimentano il quadro macro; SEC/EDGAR integra i filing della shortlist. Nessuna lista manuale o fixture dimostrativa viene caricata nella pipeline reale.

## Funzioni incluse

- regime macro con indicatori favorevoli, contrari, trend, data e confidenza;
- fase del ciclo economico dell'area euro (espansione, recessione, depressione o ripresa) e scenari condizionali a 0–6 e 6–18 mesi, derivati in modo deterministico da PIL, produzione, vendite e disoccupazione;
- analisi del regime dei prezzi nell'area euro (inflazione, disinflazione, deflazione o stagflazione) con scenario condizionale a 0–6 e 6–18 mesi;
- andamento dell'oro in USD e in EUR, con grafico settimanale IBKR sugli ultimi 12 mesi quando disponibile (fallback mensile World Bank), momentum 1/3/12 mesi, volatilità e scenario breve/medio termine;
- grafici Plotly locali per HICP, oro EUR/USD e fondamentali SEC a quattro esercizi;
- mappa dei rischi geopolitici da comunicati istituzionali, con eventi, fonti, confidenza e trasmissione settoriale esplicita;
- ranking settoriale 0–100 con sette componenti, pesi modificabili e audit dei contributi;
- ranking titoli 0–100 con componenti tracciabili e penalità separate;
- tesi, prove, rischi, scenari, catalizzatori e condizioni di invalidazione;
- deduplica delle news per `event_id`, distinzione pubblicazione/evento e decadimento configurabile;
- storico immutabile delle analisi in SQLite, inclusi algoritmo, parametri, provider, errori e dati mancanti;
- esportazione CSV, JSON e report HTML;
- fallback controllato quando un provider non è disponibile;
- pannello Interactive Brokers separato per prezzi delayed e metriche storiche, con cache e provenienza per campo;
- universo dinamico USA/Europa/Cina ottenuto da scanner di liquidità, qualità, crescita, valutazione e margini;
- classificazione IBKR di settore/industria e Fundamental Ratios 258 per il confronto fondamentale;
- shortlist composta esclusivamente dai migliori titoli dei settori in testa, con numero massimo per settore configurabile;
- evoluzione fondamentale SEC/EDGAR fino a quattro esercizi, con CAGR, continuità di utili e free cash flow, margini e solidità patrimoniale incorporati nel ranking quando la serie è sufficiente;
- ETF settoriali UCITS collegati ai settori favoriti, con TER ufficiale iShares e rendimenti, liquidità e volatilità acquisiti da IBKR delayed;
- shortlist raggruppata per settore, con posizione settoriale, posizione del titolo e profilo fondamentale esplicito;
- indicatori macro ufficiali normalizzati, con ultime osservazioni, trend, dataset, geografia e link alla fonte;
- comunicati BCE e filing SEC trattati come eventi primari, senza sentiment inventato;
- copertura XBRL SEC visibile separatamente dal ranking fondamentale;
- impostazioni modificabili dalla dashboard;
- endpoint backtest che rifiuta esplicitamente di produrre metriche con fixture non point-in-time.
- refresh asincrono con avanzamento SSE, matrice peer e simulatore macro “What-If” non persistente;
- migrazioni Alembic automatiche e snapshot point-in-time immutabili a ogni run;
- backtest reale dopo almeno 30 giorni, solo con prezzi terminali e benchmark completi;
- sintesi opzionali SEC/BCE tramite Ollama locale, escluse dallo scoring.
- ipotesi finale di portafoglio deterministica per profilo di rischio, limitata al 50% dei candidati quotati, con pesi al 100%, riserva prudenziale e limiti espliciti per titolo, ETF e settore; la disponibilità inserita localmente produce quantità cash e a margine, applicando il minore tra leva massima impostata e leva implicita nel requisito iniziale inserito per strumento, senza generare ordini.

## Installazione su Windows 11

Prerequisito: Python 3.12 con il Python Launcher (`py`).

Via automatica:

```bat
run_windows.bat
```

Il batch crea `.venv`, installa le dipendenze se necessario, copia `.env.example` in `.env`, apre il browser e avvia il server soltanto su `127.0.0.1:8765`. Host e porta sono modificabili in `.env`.

Via manuale da PowerShell:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
python -m app
```

Aprire [http://127.0.0.1:8765](http://127.0.0.1:8765). La documentazione API è in [http://127.0.0.1:8765/docs](http://127.0.0.1:8765/docs).

## Test

I test non chiamano servizi live e usano SQLite in memoria:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Coprono scoring e contributi, penalità separate, deduplica, decadimento news, filtri, scenari al 100%, API, export, validazione impostazioni e rifiuto del backtest non affidabile.

## Configurazione

Modificare `.env` (ignorato da Git). Le impostazioni dell’universo sono salvabili anche dalla dashboard.

| Variabile | Default | Note |
|---|---:|---|
| `DEMO_MODE` | `false` | La pipeline reale non carica né usa fixture demo |
| `DATABASE_URL` | `sqlite:///./data/analyzer.db` | Cache, impostazioni e audit |
| `FRED_API_KEY` | vuota | Abilita l’adapter macro FRED quando `DEMO_MODE=false` |
| `ECB_ENABLED` | `true` | Tassi ufficiali BCE ed EUR/USD via API SDMX, senza chiave |
| `EUROSTAT_ENABLED` | `true` | HICP ECOICOP 2, PIL, disoccupazione, produzione industriale e vendite |
| `WORLD_BANK_ENABLED` | `true` | Contesto annuale USA/Italia/Germania, senza chiave |
| `COMMODITIES_ENABLED` | `true` | Oro mensile dal Pink Sheet World Bank, convertito in EUR con EUR/USD BCE |
| `OFFICIAL_NEWS_ENABLED` | `true` | Comunicati e statistiche BCE via RSS ufficiale |
| `GEOPOLITICAL_ENABLED` | `true` | Consiglio UE e ONU Peace and Security; non richiede chiavi |
| `GEOPOLITICAL_MAX_ITEMS` | `40` | Numero massimo di elementi acquisiti per ciascun feed istituzionale |
| `GEOPOLITICAL_LOOKBACK_DAYS` | `120` | Finestra temporale usata per classificare gli eventi |
| `SEC_ENABLED` | `true` | Abilita l’adapter SEC; le richieste partono solo con `SEC_USER_AGENT` |
| `SEC_USER_AGENT` | vuota | Nome app e contatto reale richiesti dalla SEC, es. `MacroSectorStockAnalyzer/1.9 nome@example.com` |
| `SEC_MAX_COMPANIES` | `30` | Numero massimo di candidati USA dei settori favoriti interrogati per run |
| `IBKR_ENABLED` | `false` | Abilita il collegamento locale read-only a TWS/IB Gateway |
| `IBKR_PORT` | `7497` | Porta socket: 7497 TWS paper, 7496 TWS live, 4002 Gateway paper, 4001 Gateway live |
| `IBKR_MARKET_DATA_TYPE` | `3` | `1` live, `2` frozen, `3` delayed, `4` delayed-frozen |
| `IBKR_UNIVERSE_ENABLED` | `true` | Abilita universo automatico USA/Europa/Cina per ranking e shortlist |
| `IBKR_SCANNER_ROWS` | `50` | Risultati richiesti per ciascuno scanner fondamentale; gli scanner consensus usano 30 righe, sempre in batch entro il limite IBKR |
| `IBKR_UNIVERSE_MAX_SYMBOLS` | `200` | Campione massimo, bilanciato per regione e settore |
| `IBKR_RATIO_BATCH_SIZE` | `20` | Richieste simultanee di Fundamental Ratios |
| `IBKR_UNIVERSE_TIMEOUT_SECONDS` | `60` | Attesa massima del provider universo |
| `IBKR_ETF_CLIENT_ID` | `93` | Client ID separato, sola lettura, per gli ETF settoriali |
| `IBKR_ETF_TIMEOUT_SECONDS` | `45` | Attesa massima per contratti e barre storiche ETF |
| `IBKR_GOLD_HISTORY_CLIENT_ID` | `94` | Client ID separato, sola lettura, per le barre settimanali del future continuo oro COMEX |
| `NEWS_PROVIDER` | `disabled` | Resta disabilitato finché non viene scelto un feed reale autorizzato |
| `LLM_PROVIDER` | `disabled` | L’LLM non è necessario e non determina i punteggi |
| `OLLAMA_BASE_URL` | `http://127.0.0.1:11434` | Accetta soltanto endpoint HTTP localhost |
| `OLLAMA_MODEL` | `qwen2.5` | Modello locale usato quando `LLM_PROVIDER=ollama` |
| `OLLAMA_TIMEOUT_SECONDS` | `90` | Timeout della sola sintesi locale |

Non inserire chiavi in file Python o nel repository. `.env` è escluso da `.gitignore`.

## Provider e limitazioni

| Provider | Stato | Copertura e limiti |
|---|---|---|
| Fixture sintetica | solo test/demo esplicita | Non viene caricata quando `DEMO_MODE=false` |
| BCE | attivo, senza chiave | Tassi ufficiali ed EUR/USD; API SDMX primaria |
| Eurostat | attivo, senza chiave | HICP, PIL, lavoro e attività area euro; il database espone l’ultima versione e può revisionare i dati |
| World Bank | attivo, senza chiave | Serie annuali strutturali; non è una fonte ciclica tempestiva |
| World Bank Pink Sheet | attivo, senza chiave | Prezzo medio mensile dell'oro in USD/oncia; frequenza delayed coerente con l'obiettivo dell'app |
| FRED | opzionale | Fed funds, indice CPI USA e disoccupazione; richiede chiave e mostra l’avviso FRED previsto dai termini |
| IBKR universo dinamico | richiede un client TWS API con Fundamental Ratios | Ventiquattro scanner USA/Europa/Cina-Hong Kong per fondamentali e consensus Refinitiv; ContractDetails e Fundamental Ratios 258; campione dinamico, non total market |
| SEC EDGAR | attivo con contatto dichiarato | Filing, eventi e ultimi quattro esercizi XBRL per i candidati USA dei settori favoriti; nessuna interpolazione e nessuna comparabilità automatica US GAAP/IFRS |
| iShares + IBKR ETF | attivo locale | Anagrafica e TER ufficiali di ETF settoriali UCITS; prezzi adjusted, volumi, rendimenti e volatilità da IBKR delayed |
| Feed BCE | attivo, senza chiave | Comunicati monetari e statistici ufficiali; sentiment lasciato non classificato |
| Consiglio UE + ONU Peace and Security | attivo, senza chiave | Eventi istituzionali classificati con regole verificabili; copertura selettiva, non un flusso globale esaustivo |
| Investor Relations europee | adapter da completare per emittente | Non esiste un’unica API primaria gratuita equivalente a EDGAR; nessuno scraping non autorizzato |
| Ollama | opzionale, solo localhost | Sintesi JSON strutturata di Item 1A SEC e comunicati BCE; temperatura zero, nessun sentiment e nessun impatto sui punteggi |

Ogni adapter registra errori e campi mancanti senza interrompere l’analisi. La cache può sostituire una risposta fallita soltanto con un precedente snapshot reale marcato `stale-fallback`. Se l’universo dinamico non restituisce evidenze comparabili, settori e shortlist restano vuoti invece di ricorrere a dati demo.

### Attivare SEC/EDGAR

La SEC richiede che gli accessi automatizzati dichiarino l’identità dell’applicazione e un contatto. Inserire nel file `.env` una stringa reale, senza password o token:

```dotenv
SEC_ENABLED=true
SEC_USER_AGENT=MacroSectorStockAnalyzer/1.8 nome.cognome@example.com
```

L’adapter rispetta l’uso in sola lettura e non invia richieste finché il campo è vuoto. I fatti XBRL mostrati sono gli ultimi valori depositati con unità, forma e data; non vengono trasformati silenziosamente in stime o multipli.

## Collegare Interactive Brokers

L’integrazione usa la **TWS API ufficiale** attraverso Trader Workstation o IB Gateway. Non salva username, password o token e non contiene chiamate per creare, modificare o cancellare ordini.

1. Installare **TWS API Latest per Windows** dalla [pagina ufficiale IBKR](https://interactivebrokers.github.io/) dopo aver letto e accettato la licenza. Alla data di questa versione, la Stable Windows non include Python mentre la Latest lo include; non usare pacchetti `ibapi` non ufficiali da PyPI.
2. Dalla cartella `source\pythonclient` installare `ibapi` nell’ambiente del progetto:

   ```powershell
   # Usare la cartella effettivamente scelta dall'installer.
   # Su questa macchina l'installazione 10.49.01 si trova in D:\TWS API.
   cd "D:\TWS API\source\pythonclient"
   "D:\Documenti\Macro Sector & Stock Analyzer\.venv\Scripts\python.exe" -m pip install .
   ```

3. In TWS/IB Gateway aprire **Global Configuration → API → Settings**:

   - abilitare i client socket;
   - selezionare **Read-Only API**;
   - accettare soltanto `127.0.0.1` tra gli indirizzi attendibili;
   - verificare che la porta coincida con `IBKR_PORT`.

4. Impostare in `.env`:

   ```dotenv
   DEMO_MODE=false
   IBKR_ENABLED=true
   IBKR_PORT=4001
   # Delayed è sufficiente per l'obiettivo dell'app.
   IBKR_MARKET_DATA_TYPE=3
   IBKR_UNIVERSE_ENABLED=true
   IBKR_SCANNER_ROWS=50
   IBKR_UNIVERSE_MAX_SYMBOLS=200
   ```

5. Avviare prima TWS/IB Gateway e completare normalmente il login, quindi eseguire `run_windows.bat` e premere **Aggiorna dati e news**.

Il provider universo, quando la TWS API espone i Fundamental Ratios, richiede cinque scanner per ciascuna regione (liquidità, ROE, crescita, P/E e margine operativo) e tre scanner consensus Refinitiv (potenziale target/prezzo, rating medio e numero di rating). Arricchisce i contratti con settore e industria e acquisisce i Fundamental Ratios 258 in batch. Ogni scanner fondamentale restituisce fino a 50 titoli e ogni scanner consensus fino a 30. USA ed Europa usano il primo batch di dieci scanner, Cina/Hong Kong un secondo batch di cinque e i nove scanner consensus un terzo batch, rispettando il limite IBKR di dieci scanner contemporanei. I candidati ai vertici di almeno un criterio fondamentale hanno priorità; a parità di eccellenza vengono favoriti i nomi confermati da più scanner. I callback scanner restituiscono rank e contratti ma non i valori numerici delle colonne target/rating visibili in TWS: l'app mostra quindi soltanto rank reali e l'EPS NTM `AFEEPSNTM`, senza ricostruire valori mancanti. Le fotografie successive dell'EPS NTM producono una revisione percentuale confrontabile per run. Il campione massimo di 200 titoli viene bilanciato per regione e settore, deduplicato per ISIN e filtrato per capitalizzazione minima. Un settore viene classificato soltanto se contiene almeno il numero di titoli richiesto per la shortlist, fino a un minimo di tre osservazioni, evitando che categorie isolate alterino la top five. La copertura cinese corrente usa SEHK; Shanghai e Shenzhen Stock Connect dirette richiedono permessi di mercato ulteriori. In caso di risposta parziale può essere usato l’ultimo campione reale più completo, marcato `stale-fallback`.

IBKR ha rimosso il tipo di tick `FUNDAMENTAL_RATIOS` dalla TWS API 10.47. Se il client installato manca di questa funzionalità, l'app salta l'acquisizione dell'universo, segnala il limite e può usare l'ultimo campione disponibile come dato storico. Un nuovo ranking richiede una fonte alternativa per i fondamentali. [Note ufficiali TWS API](https://www.ibkrguides.com/releasenotes/prod-2026.htm)

## Scoring spiegabile

Punteggio settore iniziale:

- regime macro 25%; politica 15%; geopolitica/commodity 15%; utili 15%; valutazione 10%; momentum 10%; news 10%.

La componente geopolitica parte da eventi recenti del Consiglio UE e di ONU Peace and Security. Regole versionate associano parole chiave a un’area di rischio e a un meccanismo di trasmissione; gravità, recenza e corroborazione determinano il livello del rischio. L’effetto settoriale viene attenuato in base a gravità e confidenza. È una deduzione rule-based citata, non sentiment automatico né previsione.

Il regime dei prezzi confronta HICP, direzione degli ultimi mesi e attività reale per distinguere inflazione, disinflazione, deflazione e stagflazione. L'oro usa prezzi medi mensili World Bank, conversione con EUR/USD BCE, momentum e volatilità. Le sezioni “breve” e “medio termine” sono scenari condizionali riproducibili: non sono target numerici né promesse previsionali.

Punteggio titolo iniziale:

- qualità 20%; crescita 20%; valutazione 15%; consensus Refinitiv/revisioni EPS NTM 15%; vantaggio competitivo 10%; momentum 10%; coerenza settoriale 10%.

Ogni output conserva `value × weight = contribution`. Per i titoli: `score finale = score lordo − penalità`. I dati mancanti riducono confidenza e/o punteggio; non vengono interpolati. Le soglie sono segnali normalizzati forniti dal provider, non un unico multiplo applicato indiscriminatamente a industrie diverse.

## API principali

- `GET /api/health`
- `POST /api/refresh`
- `GET /api/refresh/stream?job_id=...`
- `GET /api/refresh/status?job_id=...`
- `POST /api/simulate`
- `GET /api/portfolio`
- `POST /api/portfolio/size`
- `GET /api/dashboard`
- `GET /api/sectors`
- `GET /api/stocks/{ticker}`
- `GET /api/news`
- `GET /api/providers/ibkr/status`
- `GET /api/providers/status`
- `GET /api/history`
- `GET|PUT /api/settings`
- `GET /api/backtest`
- `GET /api/export/{csv|json|html}`
- `GET /etf-scouting` (interfaccia Scouting ETF UCITS e Simulatore PAC)
- `GET /api/etf-scouting/config` · `GET /api/etf-scouting/run` · `GET /api/etf-scouting/ranking` · `GET /api/etf-scouting/export/{csv|json}`
- `GET /api/etf-scouting/manual` · `GET /api/etf-scouting/pac/pairs` · `POST /api/etf-scouting/pac` · `POST /api/etf-scouting/pac/plan` · `POST /api/etf-scouting/pac/basket`

## Struttura

```text
app/
  api/routes.py              endpoint REST
  models/database.py         tabelle SQLite di audit, cache e impostazioni
  providers/                 IBKR, BCE, Eurostat, World Bank, FRED, SEC e feed ufficiali
  scoring/engine.py          ranking, penalità, deduplica e news decay
  services/                  orchestrazione, portafoglio, export e backtest
  static/css/app.css         dashboard responsive
  static/js/app.js           interazioni, filtri e Plotly
  templates/index.html       interfaccia italiana
  config.py, database.py, main.py
data/demo_fixture.json       fixture sintetica usata esclusivamente dai test/demo esplicita
tests/                       test unitari e API senza rete
alembic/                     revisioni automatiche dello schema SQLite
alembic.ini                  configurazione migrazioni
.env.example
requirements.txt
run_windows.bat
```

## Limiti aperti e seconda versione

Per uso reale servono ancora dataset con licenza adeguata per prezzi total return, fondamentali point-in-time, valori numerici completi del consensus, corporate actions, delisting e news. Il consensus corrente usa rank scanner Refinitiv ed EPS NTM reali; non inventa target o rating medi che il callback API non restituisce. La seconda versione dovrebbe:

1. archiviare le revisioni/vintage macro point-in-time per il backtest;
2. aggiungere fondamentali europei da filing ESEF/IR e una tassonomia settoriale concessa in licenza;
3. acquisire delisting return e total return per ampliare la copertura del backtest senza allentare i controlli anti-bias;
4. estendere cache e retry specifici ai provider macro/news (IBKR dispone già di cache, timeout e cadenza richieste);
5. aggiungere autenticazione locale opzionale e job schedulati;
6. aggiungere fair value soltanto con forecast e metodologia verificabili, incluse sensitività.

## Controlli di integrità

- Nessun dato mancante viene inventato: viene elencato e abbassa la confidenza.
- Con `DEMO_MODE=false` la fixture non viene caricata e non può entrare nell’output reale.
- Le news ripubblicate sono raggruppate per evento e non aumentano il peso.
- Il backtest non parte senza dati point-in-time, delisting e benchmark.
- I punteggi intermedi, i pesi e le penalità sono salvati nel risultato di ogni analisi.
- Nessuna chiave è presente nel codice o nella fixture di test; `.env` non viene versionato.
