# Manuale utente — Macro Sector & Stock Analyzer

Questo documento spiega come leggere e usare la pagina di output della dashboard. Descrive il significato dei risultati e delle interazioni disponibili; per installazione, configurazione dei provider e dettagli tecnici consultare il [README](README.md).

> **Avvertenza:** la dashboard è uno strumento di ricerca. Non è consulenza finanziaria, non formula raccomandazioni personalizzate e non invia ordini a Interactive Brokers o ad altri intermediari.

## Prima lettura: un flusso consigliato

1. Controllare in alto la modalità dei dati e la data dell'ultimo aggiornamento.
2. Impostare universo, profilo di rischio e orizzonte; quindi usare **Salva impostazioni e ricalcola**.
3. Leggere Macro, rischi geopolitici e ranking settoriale, in quest'ordine.
4. Approfondire ETF e titoli solo nei settori che risultano coerenti con il proprio scenario.
5. Verificare sempre qualità, fonti, dati mancanti e audit prima di usare l'ipotesi di portafoglio come base di ulteriore ricerca.

## Barra superiore e aggiornamento

Il nastro iniziale segnala se la dashboard sta caricando e qual è la provenienza dei dati. **Aggiorna dati e news** avvia una nuova analisi: la barra di avanzamento mostra lo stato del processo. L'orario a fianco del pulsante indica l'ultimo aggiornamento completato.

Un aggiornamento parziale non equivale a un errore: alcuni provider possono non restituire dati. In tal caso verificare la sezione **Fonti e qualità**, che espone copertura, limiti e campi mancanti.

La barra di navigazione permette di raggiungere direttamente ogni area della pagina.

## Impostazioni iniziali

Qui si definisce il perimetro della ricerca.

| Campo | Come usarlo |
|---|---|
| Valuta | Valuta di riferimento per gli importi e le sintesi della dashboard. |
| Orizzonte | Durata, in mesi, alla quale si vuole leggere lo scenario. |
| Rischio | Profilo basso, medio o alto: influenza le sintesi e l'ipotesi allocativa. |
| Market cap minima | Esclude società sotto la soglia indicata, espressa in milioni. |
| Liquidità giornaliera minima | Esclude strumenti con scambi medi inferiori alla soglia, espressa in milioni. |
| Numero massimo settori | Limita quanti settori possono entrare nella parte finale dell'analisi. |
| Massimo titoli per settore | Limita la numerosità della shortlist di ciascun settore. |
| Emivita news | Stabilisce quanto rapidamente l'effetto di una notizia diminuisce nel tempo. |

Il pulsante **Salva impostazioni e ricalcola** salva i valori e aggiorna l'analisi. Il riquadro espandibile **Pesi dell'algoritmo** rende visibili i pesi effettivamente applicati ai punteggi: serve per interpretare, non per modificare direttamente, il contributo delle componenti.

## Filtri ed esportazione

I filtri **Area**, **Settore**, **Profilo rischio** e **Orizzonte** restringono la visualizzazione per rendere più leggibile l'output. Non trasformano una classifica in una previsione e non sostituiscono le impostazioni salvate.

I collegamenti **CSV**, **JSON** e **HTML** scaricano l'output dell'analisi. CSV è utile per fogli di calcolo, JSON per analisi strutturate e HTML per una copia consultabile nel browser.

## 1. Panoramica macroeconomica

### Regime corrente e quadro sintetico

Il riquadro **Regime corrente** dà una classificazione sintetica del contesto macro, con:

- **confidenza**: quanto le evidenze disponibili sostengono la lettura;
- **indicatori a favore**: segnali coerenti con il regime mostrato;
- **indicatori contrari**: segnali che invitano alla cautela.

Il **Quadro sintetico** dettaglia gli indicatori utilizzati, con valore, trend e data. Confrontare sempre data e trend: un dato vecchio o in inversione ha un'utilità diversa da un dato recente e coerente.

### Ciclo economico dell'area euro

Mostra la fase corrente fra espansione, recessione, depressione e ripresa, ricavata da PIL, produzione, consumi e occupazione. Le caselle **0–6 mesi** e **6–18 mesi** sono scenari condizionali, non previsioni certe. Aprire **Evidenze, segnali contrari e metodo** per verificare dati impiegati, cautele, fonte e regola di classificazione.

### Inflazione e regime dei prezzi

Riporta classificazione del regime dei prezzi, tasso corrente, trend dell'ultimo dato e variazione media a tre mesi. Le sezioni breve e medio termine spiegano quali condizioni dovrebbero cambiare perché cambi lo scenario. Il pannello espandibile elenca driver, rischi e fonte primaria.

### Oro: trend e scenario

Mostra prezzo in EUR/oncia e USD/oncia, variazioni a 1, 3 e 12 mesi e volatilità annualizzata osservata. Le percentuali descrivono movimenti passati, non rendimenti attesi. Driver e rischi sono consultabili nel dettaglio espandibile.

### Serie storiche degli ultimi 12 mesi

I grafici HICP e oro EUR/USD aiutano a contestualizzare il dato corrente. L'HICP è mensile perché questa è la frequenza ufficiale della serie Eurostat. Per l'oro, con IBKR attivo e il permesso di mercato disponibile, il grafico usa barre settimanali COMEX degli ultimi dodici mesi; in caso contrario indica e usa il fallback mensile World Bank. Passare il cursore sui punti del grafico per leggere i valori; usare il grafico per osservare tendenze e discontinuità, non per estrapolare automaticamente il futuro.

## 2. Mappa dei rischi geopolitici

Ogni scheda riporta area di rischio, livello (basso/medio/alto), punteggio, evento, sintesi e canale di **trasmissione** verso i settori. La trasmissione descrive il possibile meccanismo economico, per esempio energia, commercio o catene di fornitura; non equivale a una certezza di impatto sul prezzo.

La riga finale espone confidenza, numero di evidenze, numero di fonti e data di aggiornamento. Aprire **Evidenze istituzionali** per controllare le fonti che sostengono la scheda.

## 3–4. Ranking settoriale

La classifica assegna a ogni settore uno **score 0–100**, una confidenza e un trend. Il grafico confronta immediatamente i punteggi; la tabella è preferibile per leggere valori esatti. I pannelli **Settori favoriti** e **Settori penalizzati** separano le due estremità della graduatoria.

Lo score è un ordinamento interno, non una probabilità di rendimento né un segnale operativo. Per interpretarlo correttamente:

1. confrontare prima settori con confidenza adeguata;
2. verificare che trend macro e rischi geopolitici non siano in contraddizione;
3. aprire i dettagli disponibili e controllare il contributo delle componenti rispetto ai pesi mostrati nelle impostazioni.

## 5. ETF settoriali UCITS

Le schede presentano uno strumento UCITS collegato a un settore favorito. I campi principali sono:

- **TER**: costo annuo ufficiale del fondo;
- **Efficienza**: misura comparativa interna della scheda;
- **3 mesi** e **1 anno**: rendimenti storici osservati;
- **Volatilità**: variabilità storica annualizzata;
- **Esposizione**: area o mercato coperto;
- **ISIN**: identificativo univoco dello strumento.

Il link alla scheda iShares consente di verificare caratteristiche ufficiali. I dati di mercato possono essere delayed: leggere sempre il relativo stato nella scheda e non usarli come quotazione eseguibile.

## 6. Shortlist per settore

La shortlist contiene i titoli meglio classificati **all'interno dei settori in testa**, non un universo completo di tutte le azioni disponibili.

### Copertura dinamica IBKR e SEC/EDGAR

Questo riquadro chiarisce quanto dell'universo è stato ottenuto da IBKR e quanto è stato integrato con fondamentali SEC/EDGAR. Se la copertura è parziale, non confrontare un valore mancante come se fosse negativo: controllare l'etichetta e la sezione qualità.

### Matrice di confronto tra peer

Scegliere un settore dal menu. La tabella confronta solo titoli omogenei nel settore; le celle verdi indicano il miglior valore osservabile nella rispettiva colonna. **n.d.** significa dato non disponibile, non valore pari a zero o giudizio negativo. Fare attenzione al verso della metrica: per alcuni indicatori un valore più alto è migliore, per altri può essere solo diverso.

### Elenco titoli e dettaglio

Le schede a sinistra mostrano posizione nel settore, score, profilo, area, ticker e componenti principali. Cliccare una scheda per aprire il dettaglio.

Nel dettaglio leggere nell'ordine:

1. **Perché è in shortlist**, prezzo di riferimento, capitalizzazione e confidenza;
2. **Tesi quantitativa**, elementi probatori e rischi/controargomentazioni;
3. **Scenari**, catalizzatori verificati e condizioni di invalidazione;
4. **Consensus analisti Refinitiv**: segnale relativo, EPS prospettico, P/E derivato e revisione EPS. I rank scanner sono confronti relativi, non target price;
5. **Evoluzione fondamentali**: quando disponibile, grafico e tabella pluriennale di ricavi, utile, margine, FCF ed EPS;
6. **Audit punteggio**: scomposizione di valore, peso e contributo, oltre alle penalità, dati da aggiornare e dati mancanti.

L'eventuale sintesi dei rischi SEC prodotta con Ollama è locale e non influenza lo scoring. Va sempre confrontata con il filing originale.

## 7. News ed eventi

Sono mostrati gli eventi con rilevanza superiore al 70%. Ogni scheda indica categoria, rilevanza dopo il decadimento temporale, data dell'evento, data di pubblicazione, fonte e affidabilità.

L'etichetta sui duplicati segnala pubblicazioni collegate allo stesso evento: non conta come conferma indipendente. Se presente, la sintesi Ollama è solo un aiuto di lettura locale e non partecipa ai punteggi.

## What-If Analysis

Il simulatore permette di applicare uno shock ipotetico a inflazione e rischio geopolitico dell'energia, poi ricalcola un ranking temporaneo. Il risultato è utile per capire la sensibilità del modello a uno scenario, non per stimare la probabilità che lo scenario accada.

I valori del simulatore non vengono salvati e non modificano la fotografia storica dell'analisi.

## 8. Fonti e qualità

**Completezza** misura la quota di dati disponibili per l'analisi. Una percentuale inferiore al 100% richiede di leggere i **Dati mancanti** e i limiti dei provider, non di colmare le lacune con supposizioni.

L'elenco **Provider** comunica stato, tipo e limitazioni di ogni sorgente. **Fonti usate** contiene i link diretti, il tipo di fonte e l'ora di acquisizione. È la sezione da consultare per verificare origine e aggiornamento di una conclusione.

## 9. Storico e audit

**Analisi salvate** consente di confrontare le fotografie precedenti dell'output. Usare le date per distinguere un cambiamento del modello da un cambiamento dei dati.

Il riquadro **Backtest** esplicita se il test storico è disponibile. Se dichiara che mancano dati point-in-time, benchmark o altri requisiti, non interpretare l'assenza del backtest come una performance implicita.

## 10. Ipotesi di portafoglio investitore

Questa sezione propone una composizione deterministica basata sui risultati della dashboard e sui limiti dichiarati. Non crea né trasmette ordini e non promette rendimenti.

### Sintesi, input e vincoli

La sintesi presenta l'allocazione proposta. Il riquadro **Input e vincoli applicati** chiarisce quali fattori l'hanno condizionata: regime macro, qualità dei dati, rischio geopolitico, trend dell'oro, ampiezza dell'universo e news rilevanti. Sono mostrati anche limiti massimi per singolo titolo, ETF e settore, nonché condizioni di ribilanciamento e limiti del modello.

### Importi, leva e quantità

Inserire:

- **Disponibilità da allocare**: capitale indicativo da ripartire;
- **Moltiplicatore leva IB massimo**: tetto locale alla leva;
- **Margine iniziale IB predefinito**: percentuale iniziale usata per il calcolo.

La tabella **Pesi, importi e quantità** traduce i pesi in importi e quantità indicative. Per gli strumenti quotati è possibile correggere il margine iniziale del singolo strumento. La leva effettiva applica il minore fra limite impostato e margine disponibile. Verificare sempre margini, prezzi e idoneità su TWS Preview prima di qualsiasi decisione esterna alla dashboard.

Per ogni titolo o ETF quotato, ticker e link **Grafico TradingView** aprono il Superchart in una nuova scheda. Quando disponibile, l'app passa a TradingView anche la sede di negoziazione; altrimenti passa il solo ticker, che TradingView può chiedere di confermare. La sessione TradingView già aperta nel browser resta utilizzata normalmente.

Il grafico di composizione serve a individuare concentrazioni. Il disclaimer finale riporta le cautele specifiche del risultato corrente.

## Come gestire dati mancanti o risultati vuoti

- Controllare prima la data di aggiornamento e la sezione **Fonti e qualità**.
- Se l'universo IBKR o un provider è incompleto, la shortlist o gli ETF possono restare vuoti: il sistema evita di sostituire automaticamente dati reali con dati dimostrativi.
- Usare il link alla fonte primaria per verificare un fatto rilevante.
- Ripetere l'aggiornamento solo dopo aver risolto l'eventuale indisponibilità del provider o del collegamento locale.

## 11. Scouting ETF UCITS e Simulatore PAC (`/etf-scouting`)

La pagina **Scouting ETF** (raggiungibile dalla barra di navigazione in alto) è dedicata alla selezione consapevole di ETF UCITS per il medio-lungo termine sull'universo ufficiale Deutsche Börse Xetra integrato con catalogo emittenti e fonti multi-provider.

### Preset rapidi e filtri Gate 1

La barra **Preset rapidi** permette di impostare in un click i profili principali:

- **Core + Dividend (Acc)** *(default)*: azionario globale/USA/Europa ad accumulazione, senza obbligo EUR hedged, con esclusione di strumenti a leva/short, option income e settoriali concentrati.
- **Solo Core Globale/EU (Acc)**: solo indici ampi diversificati (MSCI World, FTSE All-World, S&P 500, STOXX Europe 600, EMU).
- **Dividend Compounding**: strategie orientate ai dividendi (Acc e Dist).
- **Obbligazionario & White List 12,5%**: ETF obbligazionari con stima della quota titoli di Stato White List (tassati al 12,5% anziché al 26%).
- **Monetario / Liquidità**: ETF monetari €STR e governativi a brevissima scadenza (badge `WL %`).
- **Tutto Azionario (incl. Settoriali)**: include anche settoriali e tematici (mantenendo esclusi leva/short).

Gate 1 verifica UCITS, AUM minimo, TER massimo, esclusione leva/short, integrità della serie storica (interruzioni o salti giornalieri anomali) e stima White List.

### Classifica Gate 2, Score Netto IT e Audit

- **Finestra di confronto comune** (default 5 anni): confronta tutti gli ETF sullo stesso ciclo di mercato evitando bias tra fondi giovani (post-2020) e fondi decennali.
- **CAGR reg e R²**: rendimento composto da regressione log-lineare e regolarità della crescita.
- **CAGR Netto IT e Score Netto IT**: integrano la fiscalità italiana reale (26% o 12,5% White List su proventi e plusvalenze, bollo 0,2% annuo, nessuna compensazione tra minusvalenze e plusvalenze ETF), la penalità di instabilità rolling 3Y/5Y e la penalità **Ulcer Index / Max Drawdown**.
- **Risk-free dinamico**: Sharpe e Sortino usano il tasso depositi BCE (via Financial Modules Hub) quando disponibile.
- **Audit**: il pulsante **Audit** apre la provenienza per campo, link diretti a emittente e TradingView, liquidità media giornaliera stimata e fiscal drag annuo in bps.

### Paniere diversificato e Simulatore PAC

- Il **Paniere diversificato** seleziona 4–5 ETF con pre-selezione stratificata per area/ruolo, verifica di correlazione giornaliera e benchmark distinti, confrontando equity line lorda e netta liquidabile IT.
- **Simulatore PAC — Piano da oggi** (fino a **360 mesi / 30 anni**): permette di impostare un rendimento atteso manuale oppure usare lo storico 5Y con **cap prudenziale** (default 8%), stima il **potere d'acquisto reale** al netto dell'inflazione, mostra le fasce **bootstrap P10 / P50 / P90** dai rendimenti mensili storici reali e calcola il vantaggio dell'accumulazione rispetto alla distribuzione reinvestita.
- **Simulatore PAC — Confronto storico** (fino a **120 mesi**): testa tutte le finestre mensili storiche rolling con riconciliazione dei dividendi, commissioni e spread, scoprendo automaticamente anche le coppie Acc/Dist dallo stesso emittente/indice.
- **PAC Multi-ETF sul paniere selezionato**: confronta il **ribilanciamento tramite nuove rate** (che indirizza ogni rata agli ETF sottopeso evitando vendite e tasse anticipate) con il **ribilanciamento annuale tramite vendite** (soggetto a capital gain 26% / 12,5%).

## Glossario essenziale

| Termine | Significato nell'applicazione |
|---|---|
| Confidenza | Misura della solidità delle evidenze disponibili, non certezza. |
| Score | Punteggio comparativo interno da 0 a 100, non previsione di rendimento. |
| n.d. | Dato non disponibile. |
| Delayed | Dato di mercato non in tempo reale. |
| FCF | Free cash flow, flusso di cassa libero. |
| EPS NTM | Utile per azione atteso nei prossimi dodici mesi. |
| UCITS | Regime europeo per fondi armonizzati. |
| Point-in-time | Dato storicamente disponibile alla data dell'osservazione, necessario per backtest affidabili. |
