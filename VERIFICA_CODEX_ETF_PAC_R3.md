# Terzo collaudo indipendente ETF e PAC

27 dicembre 2026 · [Consegna Antigravity](ESITO_ANTIGRAVITY_ETF_PAC.md) · [Collaudo precedente](VERIFICA_CODEX_ETF_PAC_R2.md)

**20 voci chiuse su 21. Rimane aperta la visualizzazione del conflitto di borsa nella voce 12.** I sei fallimenti della precedente verifica sono rientrati. Nessuna nuova regressione funzionale confermata nelle prove svolte. Il difetto residuo era già presente e la correzione raggiunge solo l'API.

## Risultati

| Suite | Superati | Falliti |
|---|---:|---:|
| Progetto con cache locale copiata | 155 | 0 |
| Audit originale | 16 | 0 |
| Primo audit supplementare | 35 | 0 |
| Secondo collaudo | 11 | 0 |
| Totale delle quattro suite dichiarate | **217** | **0** |
| Nuova prova del messaggio visibile, due ordini dei ticker | 0 | **2** |

Senza cache ETF la suite di progetto dà 154 successi e una riconciliazione SPDR saltata, come dichiarato. Le impronte dei tre audit precedenti sono invariate. Entrambi gli script JavaScript superano il controllo di sintassi Node.

## 12 · Intervento richiesto ad Antigravity

Nella pagina Scouting ETF, sezione Analisi manuale, inserire i due ticker dello stesso ISIN IE00B8GKDB10. Ho usato la cache di Milano in una copia isolata con acquisizioni esterne disabilitate.

| Ordine digitato | Linea usata | Osservazioni | Messaggio visibile |
|---|---|---:|---|
| VGWD.DE, VHYL.MI | Xetra | 0 | Analizzati 1 ETF manuali (VGWD.DE, VHYL.MI). |
| VHYL.MI, VGWD.DE | Milano | 2.013 | Analizzati 1 ETF manuali (VHYL.MI, VGWD.DE). |

La [pipeline](app/etf_scouting/pipeline.py#L725) identifica il conflitto e lo inserisce in [provider_notes](app/etf_scouting/pipeline.py#L871). Il [gestore della pagina](app/static/js/etf_scouting.js#L529) mostra solo il conteggio e i ticker richiesti. Nel browser manca l'indicazione di quale quotazione è stata ignorata. Con Xetra al primo posto l'utente può quindi vedere prezzi mancanti senza sapere che la linea di Milano è stata scartata.

**Correzione minima.** Mostrare accanto al risultato manuale la nota di conflitto restituita dal server, con testo semplice e indicazione di entrambi i simboli. Mantenere la preferenza attuale per il primo ticker esplicito. Sostituire il messaggio a ogni nuova analisi, anche in caso di errore o successiva ricerca senza conflitto. Correggere anche il singolare «Analizzato 1 ETF».

**Prova di chiusura.** Ripetere i due ordini nel browser e poi un solo ticker. Verificare che il messaggio indichi sempre la linea usata e quella ignorata e che sparisca con il ticker singolo. [Nuova prova ripetibile](audit/etf_pac_2026-12-27/verifica_terzo_collaudo.py) con risposta della pipeline su dati sintetici e DOM simulato in Node. Il test controlla la formulazione già emessa dal server. Se cambia il testo, mantenere una verifica equivalente del significato e della visibilità.

```powershell
.\.venv\Scripts\python.exe -B audit\etf_pac_2026-12-27\verifica_terzo_collaudo.py
```

Entrambe le varianti falliscono sulla versione consegnata. Come controllo positivo ho fatto visualizzare la nota nel solo JavaScript di una copia temporanea. Entrambe sono passate. Il sorgente applicativo del progetto resta invariato.

## Altri riscontri

- **07 chiusa per l'avanzamento dei lotti.** Fra tre richieste HTTP distinte con limite dieci e dieci errori persistenti, F10 viene acquisito al secondo giro con 1.435 osservazioni. Verificate anche separazione delle cache e scadenza simulata del contatore. Lo stato è in memoria del processo. Dopo il terzo giro il flag di provvisorietà si spegne perché non ci sono più serie in attesa, anche se dieci acquisizioni sono fallite. Il flag misura la coda residua. È utile mostrare separatamente il conteggio degli errori per evitare di confonderlo con una copertura completa.
- **08 chiusa.** Superati i casi con copertura settoriale al 10%, dati completi senza benchmark e dati completi con benchmark. Restano superati i casi di titoli parziali e benchmark duplicati.
- **09 chiusa.** Nel browser le sei righe visibili hanno rango da 1 a 6 e 27 celle. SPRINT con 5,49 anni riporta «Finestra parziale» e resta dietro ai quattro strumenti confrontabili dopo il clic su Score Netto IT. EMPTY è ultimo. Il test su JSON e CSV conferma che la serie assente non è confrontabile. Sul campione di 50 ETF, 39 serie disponibili, pagine da sette righe, ordine crescente e decrescente corretti senza duplicati per intero universo, candidati e idonei.
- **Altre 17 voci.** Le quattro suite non hanno rilevato regressioni. Il collaudo ha incluso le 234 combinazioni a rendimento nullo e le risposte BCE simulate tramite il client installato del Financial Modules Hub. Nessun aggiornamento live, riavvio del servizio operativo o modifica dei dati utente. Non è una verifica di distribuzione in produzione.

Per il prossimo intervento seguire [AGENTS.md](AGENTS.md) e il protocollo in `D:\Documenti\financial_modules_hub\AGENT_INSTRUCTIONS_PROMPT.md`. Il componente FMH riutilizzato nei test è `modules.macro.ecb_macro_client`. Nessuna modifica all'Hub.
