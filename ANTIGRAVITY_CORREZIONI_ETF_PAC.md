# Antigravity · Correzioni Scouting ETF e simulatore PAC

**Progetto** — Macro Sector & Stock Analyzer · `D:\Documenti\Macro Sector & Stock Analyzer`  
**Audit di Codex del 27 dicembre 2026** · **Stato iniziale** — 21 voci aperte, comprese 3 inefficienze

## Incarico e responsabilità

Antigravity, correggi i problemi documentati qui sotto, aggiungi le prove di regressione mancanti e consegna gli esiti per singola voce. **Codex effettuerà un secondo collaudo indipendente dopo la consegna**. Conserva questo documento e la suite di audit come riferimento iniziale. Registra le modifiche e i risultati in un documento separato.

| Ordine proposto | Voci | Risultato da ottenere |
|---|---|---|
| 1 · PAC | 01–06 e 15 | Contabilità riconciliata, confronti omogenei e risultati riferiti alla selezione attiva |
| 2 · Dati e classifica | 07–14 | Copertura esplicita, periodi comparabili, vincoli verificabili e dati coerenti con la data e la sede richieste |
| 3 · Interfaccia e installazione | 16–18 | Coppie riconoscibili, metadati preservati e avvio riproducibile |
| 4 · Prestazioni | 19–21 | Misure prima e dopo a parità di dati, con risultati funzionali invariati |

### Indicazioni di lavoro

- Leggi [AGENTS.md](AGENTS.md) e applica il protocollo in `D:\Documenti\financial_modules_hub\AGENT_INSTRUCTIONS_PROMPT.md`. Consulta `CATALOG.md`, le sezioni pertinenti di `MODULES_INDEX.md` e `LESSONS.md` prima di intervenire sui moduli finanziari.
- Nel Financial Modules Hub sono rilevanti `modules.macro.ecb_macro_client.EcbMacroClient` e `DEFAULT_ECB_SERIES` per il tasso sui depositi, `modules.http.urlopen` per il trasporto e, se coinvolti, `modules.macro.ecb_fx_client` e `modules.market_data.yahoo_finance`. Controlla la copertura di prezzi rettificati, dividendi, cambi storici e sedi prima di riusare un componente. Mantieni i file master dell'Hub in sola lettura. Indica nel resoconto i componenti effettivamente riutilizzati.
- Conserva dati utente, impostazioni, report preesistenti e simulazioni. Usa copie isolate per prove, migrazioni e benchmark. Se il formato dei report cambia, verifica la lettura delle versioni precedenti. L'incarico riguarda le correzioni e il collaudo locale. Lascia il servizio operativo invariato.
- Preserva la scelta del PAC dalla **classifica visibile Gate 1 + Gate 2**. La ricerca e i filtri di stato devono valere anche per il selettore PAC e per entrambe le classi di una coppia. Mantieni separati piano prospettico e confronto storico.
- Le indicazioni tecniche sono proposte. Per ogni voce conta il comportamento verificabile indicato nel criterio di accettazione. Se un caso è già risolto nella tua versione, documenta la prova che lo dimostra.

## Base di confronto e comandi

Il repository era privo di commit al momento dell'audit. Le righe indicate sono quelle della versione esaminata. Prima delle modifiche annota la versione di partenza e i file che tocchi. I report operativi hanno durata limitata. Se sono scaduti, costruisci casi locali equivalenti partendo dalle condizioni descritte.

**Risultati iniziali** — 142 test del progetto superati con cache copiata. Senza cache, 140 superati e 2 saltati. I 16 controlli mirati fallivano tutti. Il numero di controlli è diverso dal numero di voci perché alcune hanno più prove e altre richiedono un test aggiuntivo.

La [suite di audit offline](audit/etf_pac_2026-12-27/verifica_etf_pac.py) è una copia dei 16 controlli originali. È esterna a `tests/` e va lanciata esplicitamente. I link “Prova” puntano ai casi correlati. Esegui i comandi PowerShell dalla radice di una copia isolata del progetto con Python 3.12, ambiente del progetto, Node e Hub configurati.

```powershell
.\.venv\Scripts\python.exe -B -m pytest -q -rs
.\.venv\Scripts\python.exe -B .\audit\etf_pac_2026-12-27\verifica_etf_pac.py
node --check .\app\static\js\etf_scouting.js
node --check .\app\static\js\etf_pac.js
```

I controlli JavaScript dell'audit usano un DOM simulato. Verifica anche nel browser il percorso completo dal filtro alla simulazione. Distingui nel resoconto test sintetici, prove su cache, browser, provider reali e servizio effettivamente avviato. Gli importi degli esempi sono dati di collaudo. La verifica riguarda la correttezza del software, senza certificare rendimenti o regole fiscali.

**Report citati** — R33, R34, R35 e R36 indicano i rispettivi `rowid` di `data/etf_scouting_reports.db` durante l'audit in sola lettura. R35 delle 13:47:06 contiene 3.169 ETF. R36 delle 13:47:21 riguarda lo scouting monetario. Per applicazione, API ed esportazioni usa il `report_id` dello snapshot.

## Risultati del PAC

### 01. La probabilità mostrata può riferirsi all'allocazione sbagliata

In una prova sintetica con 120 rate da 400 €, la sola liquidità raggiunge 48.000 € a fronte di un obiettivo di 56.000 €. Il rendering JavaScript con DOM simulato mostra **100% di probabilità** e una mediana di **90.285,92 €** sotto l'etichetta 0% ETF. Il server produce le fasce dal 25% in su. Se non trova la chiave 0, JavaScript usa la chiave 100.

Anche con l'allocazione corretta, il bootstrap ignora commissioni, spread, lotti interi e la gestione dei proventi della singola politica. Con prezzi costanti, 12 rate da 100 €, commissione di 10 € per ordine, quote frazionarie e altri costi azzerati, il piano restituisce 1.070 € dopo 12 acquisti e la vendita finale. La mediana bootstrap è 1.200 € e l'obiettivo di 1.150 € risulta raggiunto nel 100% delle prove.

**Intervento proposto.** Trattare la liquidità come valore certo. Riutilizzare la contabilità del piano su ciascuna traiettoria e distinguere le politiche di distribuzione. Finché i calcoli restano diversi, rendere esplicite le semplificazioni e sospendere la probabilità per le combinazioni non supportate.

[etf_pac.js L254](app/static/js/etf_pac.js#L254) · [pac_plan.py L233](app/etf_scouting/pac_plan.py#L233) · [pac_plan.py L390](app/etf_scouting/pac_plan.py#L390) · [pac.py L266](app/etf_scouting/pac.py#L266)

**Criterio di accettazione.** Con la liquidità a rendimento zero e 48.000 € versati, l’obiettivo di 56.000 € risulta irraggiungibile. A prezzo costante e con i costi della seconda prova, la mediana è 1.070 € e la probabilità di raggiungere 1.150 € è zero. Verifica anche quote intere, frazionarie e tutte le politiche dei proventi.

[Prova L97](audit/etf_pac_2026-12-27/verifica_etf_pac.py#L97) · [Prova L187](audit/etf_pac_2026-12-27/verifica_etf_pac.py#L187)

### 02. Il limite prudenziale vale soltanto per l'ETF principale

Ho confrontato due serie sintetiche identiche con crescita annua del 15%, limite dell'8%, 120 rate da 400 €, quote frazionarie e nessun costo di negoziazione o prelievo annuo. Il principale usa l'8% e produce **66.139,83 €**. Il confronto usa il 15% e produce **90.333,38 €**. Lo scarto di **24.193,55 €** dipende dal ruolo assegnato ai due ETF.

**Intervento proposto.** Calcolare con la stessa funzione il rendimento automatico, l'orizzonte effettivo e il limite. Scambiare i due strumenti nel test deve lasciare invariati i rispettivi risultati.

[pac_plan.py L291](app/etf_scouting/pac_plan.py#L291) · [pac_plan.py L546](app/etf_scouting/pac_plan.py#L546)

**Criterio di accettazione.** Scambiando i ruoli delle due serie, entrambe usano l’8% e restituiscono lo stesso capitale al centesimo. Un rendimento manuale esplicito mantiene la stessa semantica per entrambi i ruoli.

[Prova L89](audit/etf_pac_2026-12-27/verifica_etf_pac.py#L89)

### 03. Nel PAC multi-ETF le rate troppo piccole possono sparire

Due ETF, 12 versamenti da 10 €, commissione di 5 € per ordine e rendimento, spread e prelievo annuo a zero. Il programma registra **120 € versati, zero costi e zero valore finale** in entrambe le strategie. Il codice salta ciascun acquisto da 5 € senza conservare il denaro. Lo stesso rischio si presenta sulle piccole quote destinate ai fondi sottopeso e sui riacquisti dopo una vendita.

**Intervento proposto.** Mantenere un saldo di cassa tra le rate, conteggiarlo nel patrimonio e addebitare commissioni soltanto per ordini eseguiti. Verificare anche la quadratura dei costi di liquidazione, oggi dedotti dal netto ma esclusi dal totale dei costi di negoziazione.

[pac_plan.py L724](app/etf_scouting/pac_plan.py#L724) · [pac_plan.py L743](app/etf_scouting/pac_plan.py#L743) · [pac_plan.py L798](app/etf_scouting/pac_plan.py#L798) · [pac_plan.py L817](app/etf_scouting/pac_plan.py#L817)

**Criterio di accettazione.** In entrambe le strategie i 120 € restano riconciliabili tra patrimonio, liquidità e costi effettivi. In alternativa la richiesta incompatibile viene rifiutata con motivo esplicito. Ripeti con una sola quota sottopeso troppo piccola e con un riacquisto dopo la vendita.

[Prova L109](audit/etf_pac_2026-12-27/verifica_etf_pac.py#L109)

### 04. Il paniere accetta un report scaduto e attribuisce rendimenti a strumenti sconosciuti

Con provider simulato senza prezzi, report inesistente e due codici fittizi, l'API risponde HTTP 200. Applica l'8% annuo e mostra **65.181,11 €** su 48.000 € versati. Impostando il limite allo 0% passa al 6%, perché il valore zero attiva il ripiego. La risposta distingue la stima per strumento, ma il riquadro di sintesi non la mostra. L'API accetta anche codici estranei a un report valido.

**Intervento proposto.** Quando è fornito un report, verificarne validità e componenti. Separare le simulazioni manuali. Se manca lo storico, chiedere un'ipotesi esplicita o rendere indisponibile la simulazione automatica. Distinguere zero da valore assente.

[etf_scouting_routes.py L525](app/api/etf_scouting_routes.py#L525) · [pac_plan.py L684](app/etf_scouting/pac_plan.py#L684) · [etf_pac.js L809](app/static/js/etf_pac.js#L809)

**Criterio di accettazione.** Verifica separatamente report scaduto, report valido con ISIN estraneo, strumento sconosciuto, storico assente, limite zero e ipotesi manuale esplicita. Le richieste non valide restituiscono 404 o 422 con una spiegazione. Nessuna crescita automatica inventata.

[Prova L122](audit/etf_pac_2026-12-27/verifica_etf_pac.py#L122) · [Prova L131](audit/etf_pac_2026-12-27/verifica_etf_pac.py#L131)

### 05. Il risultato del vecchio paniere resta visibile dopo un cambio

Nella prova JavaScript, dopo il passaggio da due a tre ETF il sottotitolo elenca i tre nuovi strumenti e il risultato visibile si riferisce ancora ai due precedenti. Anche lo svuotamento del paniere lascia visibili dati precedenti. La richiesta legge l'identificativo dall'evento della classifica, che può arrivare dopo quello del paniere.

**Intervento proposto.** Memorizzare insieme identificativo del report e ISIN all'arrivo di `etf:basket`. Nascondere il risultato sui cambi di paniere o input e scartare risposte superate.

[etf_pac.js L547](app/static/js/etf_pac.js#L547) · [etf_pac.js L772](app/static/js/etf_pac.js#L772) · [etf_scouting.js L749](app/static/js/etf_scouting.js#L749)

**Criterio di accettazione.** Dopo A → B → paniere vuoto, i risultati di A spariscono. Ripeti facendo arrivare la risposta di A dopo quella di B. Controlla che l’ID inviato corrisponda sempre al paniere visualizzato.

[Prova L235](audit/etf_pac_2026-12-27/verifica_etf_pac.py#L235)

### 06. Il piano multi-ETF tratta le distribuzioni come accumulazione

Il ciclo mensile capitalizza il rendimento totale e contabilizza imposte sulle vendite. Non legge gli stacchi e non tratta diversamente le classi a distribuzione. Nel paniere di R35, `LU0994505336` ha 15 eventi nella serie utilizzata. Cambiando in memoria la sua politica da distribuzione ad accumulazione, a parità di serie, il risultato resta identico.

**Intervento proposto.** Esplicitare l'ipotesi nel risultato e limitare le simulazioni ai casi supportati, oppure modellare importi distribuiti, trattenute, cassa e reinvestimento in modo coerente con il PAC singolo.

[pac_plan.py L678](app/etf_scouting/pac_plan.py#L678) · [pac_plan.py L774](app/etf_scouting/pac_plan.py#L774) · [pac_plan.py L811](app/etf_scouting/pac_plan.py#L811)

**Criterio di accettazione.** A parità di rendimento totale, usa una classe Acc e una Dist con stacchi noti e trattenute positive. Riconcilia proventi, imposte e reinvestimenti senza contare due volte gli stacchi. Se la classe non è supportata, segnala il limite prima di produrre un netto.

**Prova da aggiungere**

## Classifica, dati e costruzione del paniere

### 07. La classifica sembra completa mentre mancano ancora prezzi

Con la stessa configurazione, i risultati salvati il 27 dicembre mostrano l'effetto del limite di 80 acquisizioni per esecuzione.

| Report | Ora locale | Idonei | Righe con zero osservazioni indicate come storia insufficiente | Posizione di LU0994505336 |
|---|---|---:|---:|---|
| R33 | 13:22:38 | 346 | 150 | 793 |
| R34 | 13:45:18 | 415 | 74 | 791 |
| R35 | 13:47:06 | 459 | 0 | 4, nel paniere |

Dei 150 casi di R33, 113 risultano idonei in R35. Per l'ETF in tabella, R35 contiene 2.535 osservazioni e 10 anni di storico. In R34 la nota del provider indica 75 acquisizioni rinviate. Il pannello principale filtra le note e non evidenzia questa incompletezza. Inoltre, forzando ogni volta l'aggiornamento, il codice riparte dai primi 80 candidati in ordine deterministico.

**Intervento proposto.** Separare “in attesa di acquisizione”, “fonte in errore” e “storia realmente insufficiente”. Indicare chiaramente la copertura e il carattere provvisorio del paniere, dando precedenza alle serie mancanti nei lotti successivi.

[data_provider.py L687](app/etf_scouting/data_provider.py#L687) · [gate1.py L376](app/etf_scouting/gate1.py#L376) · [pipeline.py L295](app/etf_scouting/pipeline.py#L295) · [etf_scouting.js L744](app/static/js/etf_scouting.js#L744)

**Criterio di accettazione.** Con un universo che supera il budget di acquisizione, esegui più lotti anche con aggiornamento forzato. La copertura avanza, le righe rinviate restano riconoscibili e il report segnala il paniere provvisorio. A parità di input completi, i risultati convergono indipendentemente dall’ordine dei lotti.

**Prova da aggiungere**

### 08. Il programma dichiara verificata la diversificazione con informazioni mancanti

In R35 e R36, tutti e quattro i componenti hanno benchmark assente e copertura nulla sia per i titoli sia per i settori. Entrambe le sovrapposizioni massime sono nulle nel senso di dato mancante (`null`). Il risultato è `constraints_satisfied=true` e la nota parla di benchmark distinti. La modalità `proxy_fallback` ignora le due sovrapposizioni mancanti e confronta i benchmark soltanto se li conosce entrambi.

**Intervento proposto.** Separare esito della correlazione, evidenza sui benchmark e verifica delle sovrapposizioni. Un paniere basato sulla sola correlazione può essere presentato come proposta parziale. Riportare quali vincoli restano da verificare.

[basket.py L158](app/etf_scouting/basket.py#L158) · [basket.py L168](app/etf_scouting/basket.py#L168) · [basket.py L418](app/etf_scouting/basket.py#L418) · [basket.py L442](app/etf_scouting/basket.py#L442)

**Criterio di accettazione.** Prova assenza totale, copertura parziale, benchmark uguali e dati completi. Se è disponibile solo la correlazione, interfaccia ed export descrivono il limite e non dichiarano i vincoli integralmente verificati.

[Prova L210](audit/etf_pac_2026-12-27/verifica_etf_pac.py#L210)

### 09. L'opzione “Ultimi 10 anni comuni” confronta anche 5 e 7 anni

Ripetendo il calcolo sui quattro componenti di R35 con finestra 10 anni e minimo Gate 1 di 5 anni, tutti rimangono idonei. I primi due usano serie dal 6 agosto 2021 e dal 25 marzo 2019. Gli altri due partono dal 23 dicembre 2016. I primi due ricevono un punteggio e partecipano al paniere anche se il valore della finestra applicata è `None`. Inoltre una copertura dell'85% basta a far risultare applicata la durata nominale.

**Intervento proposto.** Formare un gruppo comparabile con date e tolleranze esplicite. Mostrare separatamente gli strumenti con copertura parziale. Rendere visibile il periodo effettivo nella tabella e nell'export.

[gate2.py L74](app/etf_scouting/gate2.py#L74) · [gate2.py L329](app/etf_scouting/gate2.py#L329) · [basket.py L332](app/etf_scouting/basket.py#L332)

**Criterio di accettazione.** Con minimo di 5 anni e confronto a 10, le serie da 5 e 7 anni restano fuori dal confronto decennale e dal relativo paniere. Verifica anche la finestra a 5 anni e la modalità con tutta la serie.

**Prova da aggiungere**

### 10. Posizioni di classifica fiscale senza punteggio netto calcolato

In R35, 14 dei 459 idonei hanno punteggio netto assente. `IE00BMYDM919` è sesto pur avendo `net_final_score=null`. L'ordinamento sostituisce il dato mancante con lo score lordo positivo ridotto di un fattore fiscale. Il selettore del paniere segue un'altra regola e, nella configurazione corrente, scarta i distributivi privi di stacchi separati.

**Intervento proposto.** Distinguere le stime dal calcolo completo e usare un solo criterio per classifica e paniere. Esportare il punteggio effettivamente usato e la provenienza.

[pipeline.py L343](app/etf_scouting/pipeline.py#L343) · [pipeline.py L495](app/etf_scouting/pipeline.py#L495) · [basket.py L271](app/etf_scouting/basket.py#L271) · [basket.py L340](app/etf_scouting/basket.py#L340)

**Criterio di accettazione.** Con dati fiscali incompleti, il punteggio stimato o assente è riconoscibile. Classifica, ordinamento per score netto, selezione del paniere ed export applicano lo stesso criterio documentato.

**Prova da aggiungere**

### 11. Il client BCE viene invocato con quattro argomenti mancanti

La versione installata di `EcbMacroClient.fetch_indicator` richiede codice, etichetta, flusso, chiave e unità. Il programma passa soltanto il codice, intercetta l'eccezione e in assenza di cache usa il valore statico. Nei report R31–R36 si legge 0,00% come ripiego. Il difetto riguarda Sharpe e Sortino. Il punteggio principale non usa direttamente questi due indici.

Con un tasso di prova del 3%, sulla stessa serie locale e con identica finestra, lo Sharpe del singolo ETF è 0,4713 e quello del paniere composto dal solo ETF è 0,5786. Il secondo continua a usare lo 0% statico. Cambiando il tasso effettivo cambia il risultato, mentre l'impronta degli input rimane identica.

**Intervento proposto.** Usare i parametri della serie depositi in `DEFAULT_ECB_SERIES` del Financial Modules Hub, registrare gli errori e passare il medesimo tasso effettivo a tutti i calcoli e al registro degli input. Per le date storiche usare solo osservazioni disponibili a quella data.

[gate2.py L34](app/etf_scouting/gate2.py#L34) · [gate2.py L60](app/etf_scouting/gate2.py#L60) · [basket.py L241](app/etf_scouting/basket.py#L241) · [pipeline.py L324](app/etf_scouting/pipeline.py#L324) · [pipeline.py L548](app/etf_scouting/pipeline.py#L548)

**Criterio di accettazione.** Con risposta BCE simulata del 3%, il tasso usato è 0,03 e lo Sharpe di un paniere di un solo ETF coincide con quello del singolo sulla stessa finestra. Cambiando tasso cambia l’impronta. Prova anche risposta assente, cache scaduta e data storica.

[Prova L157](audit/etf_pac_2026-12-27/verifica_etf_pac.py#L157) · [Prova L173](audit/etf_pac_2026-12-27/verifica_etf_pac.py#L173) · [Prova L178](audit/etf_pac_2026-12-27/verifica_etf_pac.py#L178)

### 12. Il ticker esplicito può ricevere la quotazione di un'altra borsa

Richiedendo `VHYL.MI` all'endpoint manuale sulla copia della cache locale ho ottenuto HTTP 200, ticker IBKR `VHYL`, borsa `AEB`, nessun avviso e collegamento TradingView per Milano. La cache si basa sull'ISIN. Anche la scelta del contratto IBKR può usare un'altra sede.

**Intervento proposto.** Quando è richiesto un suffisso, verificare la sede sui dati in cache e sul risultato del provider. In assenza della linea esatta, segnalare l'indisponibilità. Generare il link dalla quotazione confermata.

[pipeline.py L115](app/etf_scouting/pipeline.py#L115) · [pipeline.py L592](app/etf_scouting/pipeline.py#L592) · [pipeline.py L686](app/etf_scouting/pipeline.py#L686) · [data_provider.py L229](app/etf_scouting/data_provider.py#L229) · [data_provider.py L690](app/etf_scouting/data_provider.py#L690)

**Criterio di accettazione.** Con dati AEB in cache, VHYL.MI usa una quotazione di Milano confermata oppure restituisce un’indisponibilità esplicita. Ripeti con cache vuota e verifica anche il link TradingView.

[Prova L221](audit/etf_pac_2026-12-27/verifica_etf_pac.py#L221)

## Altre correzioni

### 13. Prezzi obsoleti

Una serie ferma da 90 giorni passa Gate 1 con la data implicita. Specificando oggi viene segnalata. Applicare la stessa verifica di freschezza a entrambe le modalità.

[gate1.py L378](app/etf_scouting/gate1.py#L378)

**Criterio di accettazione.** Una serie ferma da 90 giorni produce lo stesso esito da verificare sia alla data implicita sia con la data di oggi esplicita.

[Prova L143](audit/etf_pac_2026-12-27/verifica_etf_pac.py#L143)

### 14. Dati futuri nell'analisi storica

Il ritaglio temporale mantiene il controvalore medio delle ultime 63 sedute della serie completa. Ricalcolarlo alla data richiesta oppure ometterlo quando mancano i volumi.

[data_provider.py L401](app/etf_scouting/data_provider.py#L401) · [data_provider.py L591](app/etf_scouting/data_provider.py#L591)

**Criterio di accettazione.** Aggiungendo osservazioni future, il controvalore e le segnalazioni di liquidità del report storico restano invariati. In assenza dei volumi necessari la media storica è indisponibile.

[Prova L150](audit/etf_pac_2026-12-27/verifica_etf_pac.py#L150)

### 15. Potere d'acquisto incoerente

Con prima rata a dicembre 2027, durata 12 mesi, inflazione 5% e data di prova 27 dicembre 2026, il totale reale è 4.716,30 € nel riepilogo e 4.507,64 € nell'ultimo punto della curva. Usare le stesse date per entrambi.

[pac_plan.py L361](app/etf_scouting/pac_plan.py#L361) · [pac_plan.py L370](app/etf_scouting/pac_plan.py#L370)

**Criterio di accettazione.** Alla data finale il riepilogo e l’ultimo punto della curva coincidono al centesimo, anche con versamento iniziale e rate rinviate.

[Prova L104](audit/etf_pac_2026-12-27/verifica_etf_pac.py#L104)

### 16. Coppie indistinguibili

In R35, 428 delle 431 coppie automatiche hanno benchmark assente. Anche tra le sole coppie idonee, 13 opzioni riportano la stessa dicitura “iShares · None (Acc / Dist)”. Includere il nome del fondo e i due ISIN. Distinguere le coppie basate sui nomi da quelle con indice verificato.

[pac.py L87](app/etf_scouting/pac.py#L87) · [pac.py L149](app/etf_scouting/pac.py#L149) · [etf_pac.js L524](app/static/js/etf_pac.js#L524)

**Criterio di accettazione.** Ogni coppia è distinguibile a video e nessuna etichetta contiene il valore tecnico None. Filtrando via una delle classi la coppia scompare.

[Prova L183](audit/etf_pac_2026-12-27/verifica_etf_pac.py#L183)

### 17. Confronto manuale di ETF Xetra

Il confronto ricarica l'universo di base e perde i profili verificati. Le tre classi ad accumulazione del paniere R35 diventano `unknown` e la proiezione restituisce “Politica dei proventi non verificata” con le stesse serie. Riutilizzare i metadati del report per gli ISIN noti.

[etf_scouting_routes.py L427](app/api/etf_scouting_routes.py#L427) · [universe_loader.py L150](app/etf_scouting/universe_loader.py#L150) · [pac_plan.py L517](app/etf_scouting/pac_plan.py#L517)

**Criterio di accettazione.** Uno stesso ISIN verificato conserva la propria politica dei proventi quando appare come principale o come confronto. Uno strumento sconosciuto resta esplicitamente da verificare.

**Prova da aggiungere**

### 18. Avvio in un ambiente pulito

Il codice importa `yaml` all'avvio, ma PyYAML non figura nelle dipendenze dichiarate. La versione installata localmente è 6.0.3. La verifica del launcher copre soltanto tre librerie. Aggiungere la dipendenza e controllare l'import dell'applicazione. Rilievo sul manifesto, senza reinstallare l'ambiente.

[config.py L10](app/etf_scouting/config.py#L10) · [requirements.txt L1](requirements.txt#L1) · [run_windows.bat L17](run_windows.bat#L17)

**Criterio di accettazione.** Da un ambiente isolato pulito, installa le dipendenze dichiarate e verifica l’import di app.main e l’apertura della pagina ETF.

**Prova da aggiungere**

## Prestazioni

### 19. Ricerca nella classifica

Il documento JSON di R35 occupa 27.417.835 byte. Ogni carattere avvia una richiesta che rilegge e decodifica l'intero report. Su una copia in SQLite, otto richieste consecutive da “v” a “vanguard” con FastAPI TestClient hanno richiesto 1,497 secondi complessivi, con mediana di 182,5 ms. Sono tempi di prova locale in sequenza. Il caricamento delle opzioni PAC ha richiesto altri 327 ms. Introdurre una breve attesa dopo la digitazione, annullare le richieste superate e separare i campi necessari per ricerca e paginazione dal documento di audit. [etf_scouting.js L850](app/static/js/etf_scouting.js#L850) · [etf_scouting_routes.py L189](app/api/etf_scouting_routes.py#L189) · [etf_scouting_routes.py L257](app/api/etf_scouting_routes.py#L257)

**Criterio di accettazione.** Ripeti la ricerca rapida “vanguard” e misura richieste, letture complete del report e tempi. L’ultima ricerca prevale anche con risposte fuori ordine. Paginazione e selettore PAC mantengono gli stessi risultati.

**Prova da aggiungere**

### 20. Memoria e tempo per l'impronta degli input

Su 50 serie locali, 111.834 osservazioni complessive, la costruzione del JSON intermedio ha prodotto 16.081.060 caratteri in 0,233 secondi, su 1,45 secondi totali della prova con serie già caricate. Valutare una serializzazione incrementale, preservando ordinamento e riproducibilità. [pipeline.py L548](app/etf_scouting/pipeline.py#L548)

**Criterio di accettazione.** Confronta tempo e picco di memoria sullo stesso campione prima e dopo. A input identici l’impronta resta deterministica. Documenta eventuali cambiamenti di versione del formato.

**Prova da aggiungere**

### 21. Richieste di prezzi superflue

Anche se l'utente specifica un rendimento manuale, l'endpoint del paniere interroga il provider. In questa modalità il simulatore non legge i prezzi per determinare la crescita. Evitare la chiamata dopo aver validato gli strumenti. [etf_scouting_routes.py L554](app/api/etf_scouting_routes.py#L554) · [pac_plan.py L684](app/etf_scouting/pac_plan.py#L684)

**Criterio di accettazione.** Con strumenti verificati e rendimento manuale che rende superflui i prezzi, un provider simulato registra zero richieste di prezzi. Il caso automatico continua ad acquisire i dati necessari.

**Prova da aggiungere**

## Consegna a Codex per la verifica successiva

A fine intervento prepara `ESITO_ANTIGRAVITY_ETF_PAC.md` nella radice del progetto. Dedica una riga a **ciascuna delle voci 01–21**. Usa gli stati `CORRETTO`, `PARZIALE`, `APERTO` o `NON RIPRODOTTO` e specifica le eventuali limitazioni.

| ID | Stato dichiarato da Antigravity | File e funzioni modificati | Prova eseguita e dati usati | Esito osservato prima e dopo | Limiti residui |
|---|---|---|---|---|---|
| 01 | … | … | … | … | … |

Allega al resoconto i comandi usati, il conteggio di test superati, falliti e saltati con relative motivazioni, le misure di prestazione e le prove dell'interfaccia. Annota se hai usato una copia o il servizio in esecuzione e quali dipendenze hai cambiato.

Aggiungi i nuovi test in `tests/`. Conserva intatta la copia di audit, la cui impronta SHA-256 iniziale è `A59A9AA75A066D886B0B6C9DF4A6AAE3B261260416AAE9735175712C2502B806`. Se una modifica legittima all'interfaccia rende incompatibile una prova che legge il sorgente JavaScript, documentalo e aggiungi una prova equivalente sul comportamento visibile. I test che controllano una singola etichetta o un singolo ramo non coprono l'intero criterio.

**Collaudo successivo di Codex.** Codex confronterà le modifiche con questo incarico, rieseguirà le suite, ripeterà i casi critici con dati indipendenti e verificherà i percorsi a video, le esportazioni e le misure di prestazione. Per ogni voce distinguerà tra risoluzione verificata, esito parziale, problema ancora presente e verifica impedita da dati o servizi mancanti.
