# Scouting ETF e PAC · Secondo collaudo indipendente Codex

27 dicembre 2026 · Verifica della seconda consegna di Antigravity

**17 voci chiuse su 21. Restano da completare 07, 08, 09 e 12.** I 20 fallimenti del primo collaudo sono rientrati nelle stesse prove, senza modifiche ai file di audit. Il passaggio attraverso l'API e i casi aggiuntivi evidenziano sei controlli ancora falliti. La priorità è rendere affidabili l'avanzamento delle acquisizioni e la classifica.

[Incarico originale](ANTIGRAVITY_CORREZIONI_ETF_PAC.md) · [Primo collaudo](VERIFICA_CODEX_ETF_PAC.md) · [Consegna di Antigravity](ESITO_ANTIGRAVITY_ETF_PAC.md) · [Nuove prove ripetibili](audit/etf_pac_2026-12-27/verifica_secondo_collaudo.py)

## Risultati riprodotti

| Verifica | Esito |
|---|---|
| Progetto, campione di 50 serie aggiornato dalla cache locale | 154 superati |
| Progetto, cache conservata prima del primo intervento | 154 superati |
| Progetto, cache ETF vuota e rete disabilitata | 153 superati, 1 saltato |
| [Audit originale](audit/etf_pac_2026-12-27/verifica_etf_pac.py) | 16 superati |
| [Audit supplementare](audit/etf_pac_2026-12-27/verifica_post_antigravity.py) | 35 superati, contro 15 al primo collaudo |
| [Nuove prove del secondo collaudo](audit/etf_pac_2026-12-27/verifica_secondo_collaudo.py) | **5 superate e 6 fallite**, esito ripetuto due volte |
| JavaScript e browser | Sintassi valida per entrambi i file. Prove sulla pagina reale servita da una copia temporanea, con ETF e risposte dei provider simulati |

Le impronte SHA-256 dei due audit precedenti coincidono con quelle registrate. Le tre esecuzioni della suite di progetto usano gli stessi test con cache diverse. Le 205 prove preesistenti sono 154 + 16 + 35. I sei fallimenti riguardano i nuovi controlli.

Il test manuale ora usa dati controllati. L'affermazione «zero dipendenza da cache locale» ha ancora un'eccezione. [La riconciliazione SPDR](tests/test_etf_scouting.py#L327) viene saltata senza il file `IE00B979GK47.json`. Mantenerla come prova su dati reali, dichiarando separatamente il risultato senza cache.

## Interventi richiesti ad Antigravity

### 07 · Alta priorità · I lotti possono fermarsi tra richieste successive

**Confermato sul percorso HTTP con provider simulato.** Tre richieste successive a `GET /api/etf-scouting/run?refresh=true`, stesso processo e stessa cache, undici ETF e limite dieci. I primi dieci non restituiscono dati. L'undicesimo avrebbe prezzi validi.

| Richiesta | Simboli richiesti | Osservazioni F10 | Paniere provvisorio |
|---|---|---:|---|
| 1 | F00–F09 | 0 | Sì |
| 2 | F00–F09 | 0 | Sì |
| 3 | F00–F09 | 0 | Sì |

Nel controllo positivo con tutti i simboli disponibili, F10 viene acquisito al secondo giro, con 1.435 osservazioni. La segnalazione del paniere provvisorio funziona.

**Causa.** Il [test esistente](tests/test_etf_scouting.py#L2101) conserva la stessa istanza del provider. Invece [l'endpoint](app/api/etf_scouting_routes.py#L246) entra ogni volta nella [pipeline](app/etf_scouting/pipeline.py#L296), che crea un nuovo provider. Il [contatore degli errori](app/etf_scouting/data_provider.py#L647) riparte vuoto prima dell'[ordinamento dei tentativi](app/etf_scouting/data_provider.py#L744). Il pulsante di aggiornamento non garantisce quindi l'avanzamento promesso.

**Chiusura richiesta.** Conservare la priorità degli strumenti mai tentati fra chiamate distinte sullo stesso insieme di dati. Isolare lo stato per cache e sorgente, prevedere scadenza e azzeramento dopo il successo. Con i primi dieci errori persistenti deve essere acquisito anche F10. Non basta riusare il provider solo nel test. [Prova API](audit/etf_pac_2026-12-27/verifica_secondo_collaudo.py#L98).

### 09 · Alta priorità · Rango incoerente e serie assenti dichiarate confrontabili

**Correzioni confermate.** L'ETF sintetico SPRINT con 5,49 anni rimane fuori dal paniere decennale. Ordinando per «Score Netto IT» rimane dietro agli strumenti confrontabili. Aggiungere lo storico breve non modifica la stabilità dei due ETF decennali provati. In R35 e R36 tutte le 3.169 righe per report prive del vecchio flag vengono esportate con il campo vuoto, compreso LU1834983477.

**Regressione nell'ordinamento per posizione.** La nuova [partizione delle righe](app/api/etf_scouting_routes.py#L298) comprende anche `rank`, già assegnato dalla [pipeline](app/etf_scouting/pipeline.py#L517). L'API cambia l'ordine senza ricalcolare i numeri.

- Nel browser, finestra 10 anni e filtro iniziale, la colonna «#» mostra **1, 2, 3, 4, 6, 5**. EMPTY con zero prezzi precede SPRINT. Nel caso minimo via API l'ordine è **1, 3, 2**.
- Con 50 serie locali, finestra 10 anni, filtro candidati, nessun vincolo di copertura valutaria e cache di Milano per VHYL, la sequenza passa da **26 a 39 e poi a 27**. Il n. 39 è «da verificare». Il problema si presenta quindi anche con prezzi locali disponibili.
- [Gate2Metrics](app/etf_scouting/gate2.py#L289) parte da `window_comparable=True`. Il [ritorno anticipato](app/etf_scouting/gate2.py#L363) con meno di due punti lascia il valore invariato. Un ETF con zero osservazioni viene dichiarato confrontabile anche nel CSV appena generato. In tabella SPRINT è indicato come idoneo al Gate 1 senza un avviso esplicito che i suoi punteggi non coprono i dieci anni.

**Chiusura richiesta.** Stabilire il rango una volta e rispettarlo nelle pagine, nei due versi e nei filtri. Mantenere la separazione sulle metriche Gate 2. Con finestra richiesta e prezzi assenti indicare falso o indisponibile in JSON e CSV. Rendere distinguibile a video il mancato confronto, conservando lo stato Gate 1. [Prove su rango, CSV e stabilità](audit/etf_pac_2026-12-27/verifica_secondo_collaudo.py#L132).

### 08 · Priorità media · La verifica di diversificazione può ancora risultare completa con dati parziali

I casi già segnalati di titoli coperti solo al 10% e benchmark duplicati ora passano. Ho provato separatamente altri due casi in modalità `proxy_fallback`, con due ETF e titoli integralmente documentati.

| Dati del test | Risultato osservato |
|---|---|
| Benchmark distinti, pesi settoriali disponibili solo per il 10% di ogni fondo | `verification_level=full`, vincoli soddisfatti, nessun avviso |
| Settori al 100%, entrambi i benchmark assenti | `verification_level=full` insieme a `unverified_constraints=["benchmarks"]`, nessun avviso |

In [basket.py](app/etf_scouting/basket.py#L469) i settori sono considerati presenti se il dizionario è valorizzato. Il [controllo della somma dei pesi](app/etf_scouting/basket.py#L503) riguarda solo i titoli. Inoltre la mancanza del benchmark da sola può lasciare il livello integrale.

**Portata.** Sono casi sintetici. Nei metadati PAC di R35 e R36 non ho trovato pesi settoriali valorizzati con somma inferiore al 99%. Nessuna conclusione di errore sui panieri effettivi di quei due report.

**Chiusura richiesta.** Esplicitare la copertura dei settori e rendere coerenti livello, vincoli e avvisi. Se un benchmark è facoltativo quando sono presenti i dati completi di portafoglio, distinguerlo dai vincoli richiesti non verificati. Conservare il caso di controllo con dati completi. [Tre prove di copertura](audit/etf_pac_2026-12-27/verifica_secondo_collaudo.py#L110).

### 12 · Priorità media · Una seconda piazza esplicita viene ignorata

**Correzioni confermate.** Con la cache iniziale, `IE00B4L5Y983` recupera di nuovo le 2.559 osservazioni AEB. Una richiesta esplicita di `EUNL.DE` scarta quel dato. Con `IE00B8GKDB10` e `VHYL.MI` prevale Milano in entrambi gli ordini. La mappa con serie omessa non genera più `NameError`.

**Caso aggiuntivo con dati locali.** Entrambi i ticker seguenti corrispondono nel catalogo a `IE00B8GKDB10`. Prova senza rete, con soli prezzi MIL.

| Input | Unica riga ottenuta | Osservazioni |
|---|---|---:|
| `VGWD.DE, VHYL.MI` | VGWD.DE | 0 |
| `VHYL.MI, VGWD.DE` | VHYL.MI | 2.013 |

La [deduplicazione per ISIN](app/etf_scouting/pipeline.py#L725) conserva il primo token quando entrambi specificano la borsa. L'utente perde una richiesta senza avviso. Il problema è distinto dall'uso di una quotazione errata per un singolo suffisso.

**Chiusura richiesta.** Conservare entrambe le linee, oppure segnalare chiaramente il conflitto indicando i due simboli e la linea utilizzata. Non occorre imporre due righe se il prodotto prevede un solo risultato per ISIN. [Prova delle due piazze](audit/etf_pac_2026-12-27/verifica_secondo_collaudo.py#L176).

## Voci chiuse

| ID | Esito del secondo passaggio |
|---|---|
| 01 | A rendimento nullo, per 18 configurazioni e 234 combinazioni di allocazione e politica, P10, P50 e P90 coincidono al centesimo con il piano. Nel caso rinviato, piano e mediana danno **11.000,64 €** e l'obiettivo di 11.050 € ha probabilità **0%**. Nessun ripiego sulla classe Acc nel test della Dist breve. |
| 02 | Stessa applicazione del limite e del rendimento manuale in entrambi i ruoli. Lo storico breve non è più descritto come quinquennale. |
| 03, 04, 06 | Restano superate le prove su cassa, costi, validazione di report e strumenti, distribuzioni, ritenute e rifiuto delle serie inadatte. |
| 05 | Nel browser ho modificato da 400 a 410 € la rata durante una risposta ritardata di 3 secondi. Il pulsante è tornato subito disponibile. Il nuovo calcolo, senza ripetere lo scouting, ha riportato 49.200 € su 120 rate per quattro ETF. |
| 10 | Nel browser la classifica ha 27 colonne, la tabella manuale 25. Per ATWO si leggono CAGR netto 5,66%, R² 0,998, score netto 5,57% e Sharpe 2,28 nelle posizioni corrette. |
| 11 | Il manuale storico rispetta la data. Con prima risposta BCE assente e poi risposta al 3%, tre letture hanno restituito il ripiego configurato allo 0,5%, poi 3% e 3%, con due chiamate al client simulato. |
| 13, 14, 15 | Prezzi obsoleti, invariabilità storica del controvalore e potere d'acquisto superano le prove. Per qualsiasi data esplicita, anche oggi, il controvalore viene omesso. Rimane il limite dei volumi giornalieri assenti. |
| 16 | Su ciascuno dei due report R35 e R36, 434 etichette diverse, di cui 428 abbinate per nome e 6 con indice verificato. Nel browser il filtro per un solo ISIN nasconde la coppia e lascia la classe scelta. |
| 17 | Superato il test di conservazione della politica dei proventi dai profili Xetra del report. |
| 18 | Importazione e pagina funzionanti nella copia temporanea. Dipendenze e launcher invariati dal primo collaudo, in cui l'installazione da zero era riuscita. Non ho ripetuto l'installazione pulita. |
| 19, 20 | La ricerca «vanguard» su R35 dà 107 risultati e 107 ISIN PAC con una sola lettura completa per otto prefissi. Restano superate le prove di ripetibilità e sensibilità dell'impronta. Non ho rimisurato il picco di memoria. |
| 21 | Confermata la selezione dei soli strumenti Dist nel paniere misto con rendimento manuale. |

Nel browser ho completato anche il percorso dalla riga filtrata al piano con 120 rate da 400 €. Selezionando «Solo liquidità», la pagina mostra 48.000 €, ammanco 8.000 € e «Non raggiungibile» per l'obiettivo di 56.000 €.

### Prestazioni da tenere sotto osservazione

Con 300 simulazioni su serie sintetiche, una misura locale di `evaluate_plan` ha richiesto circa 1,07 s per un Acc a 120 mesi, 3,37 s per una coppia a 120 mesi e 9,77 s per una coppia a 360 mesi. Nell'ultimo caso il calcolo senza bootstrap richiedeva 0,075 s. Sono misure del motore, esclusi rete e browser. Non c'è un limite di tempo concordato. Eventuali ottimizzazioni devono conservare la coerenza al centesimo.

## Ripetizione e consegna

Dalla radice di una copia isolata, con Python dell'ambiente applicativo, Financial Modules Hub e Node disponibili, eseguire le quattro suite. Tenere i tre file di audit nella stessa cartella, perché il nuovo riusa i dati di prova dei precedenti.

```powershell
.\.venv\Scripts\python.exe -B -m pytest -q -rs --tb=short
.\.venv\Scripts\python.exe -B audit\etf_pac_2026-12-27\verifica_etf_pac.py
.\.venv\Scripts\python.exe -B audit\etf_pac_2026-12-27\verifica_post_antigravity.py
.\.venv\Scripts\python.exe -B audit\etf_pac_2026-12-27\verifica_secondo_collaudo.py
node --check app\static\js\etf_scouting.js
node --check app\static\js\etf_pac.js
```

Per Antigravity, conservare gli audit, aggiungere le regressioni in `tests/` e aggiornare l'esito per i quattro ID. Ripetere lo scouting con richieste distinte e controllare nel browser la sequenza dei ranghi. Per modifiche al codice finanziario seguire [AGENTS.md](AGENTS.md) e `D:\Documenti\financial_modules_hub\AGENT_INSTRUCTIONS_PROMPT.md`.

**Perimetro.** Codice dell'applicazione, configurazione, servizio operativo e dati utente sono rimasti invariati. I report sono stati letti in sola lettura, le scritture di prova sono avvenute in copie temporanee. Ho riutilizzato `modules.macro.ecb_macro_client.EcbMacroClient` e `DEFAULT_ECB_SERIES` dell'Hub installato con risposte simulate. Nessuna modifica all'Hub. Il controllo riguarda il software locale. Non certifica provider in diretta, rendimenti, fiscalità o versione effettivamente in esecuzione sul servizio operativo.
