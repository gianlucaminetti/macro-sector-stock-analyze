# Collaudo finale ETF e PAC · 27 dicembre 2026

**Chiuse le 21 voci originali. Resta aperto un difetto di concorrenza nell’analisi manuale.** Le prove aggiuntive lo riproducono sia con una risposta valida sia con un errore. Nessuna regressione attribuibile all’ultima modifica nelle prove eseguite.

[Consegna Antigravity](ESITO_ANTIGRAVITY_ETF_PAC.md) · [Terzo collaudo](VERIFICA_CODEX_ETF_PAC_R3.md) · [Prova JavaScript aggiuntiva](audit/etf_pac_2026-12-27/verifica_risposte_manuali.cjs)

## Voce 12 chiusa

Nel browser, per IE00B8GKDB10, con richieste completate in sequenza ho osservato una sola riga in ciascun caso.

| Ticker inviati | Riga | Avviso |
|---|---|---|
| VGWD.DE, VHYL.MI | VGWD | Mantenuto VGWD.DE, ignorato VHYL.MI |
| VHYL.MI, VGWD.DE | VHYL | Mantenuto VHYL.MI, ignorato VGWD.DE |
| VHYL.MI | VHYL | Nessun conflitto residuo |

## F1 · Priorità alta · Una risposta superata può cambiare la piazza visualizzata

1. Ritardare di 10 secondi la risposta alla prima analisi di `VGWD.DE,VHYL.MI` sul server di prova.
2. Durante l’attesa inviare `VHYL.MI`. La tabella mostra VHYL con 7,93 anni di storico nella copia di prova.
3. All’arrivo della prima risposta il campo contiene ancora VHYL.MI, ma ricompaiono l’avviso di conflitto e la riga VGWD con prezzi mancanti. Se la prima richiesta fallisce, il test JavaScript mostra che il suo errore sostituisce il messaggio di successo più recente.

In `app/static/js/etf_scouting.js` righe 529–559 e 898–907 ogni invio può aggiornare lo stato a prescindere dall’ordine. Il rendering pubblica anche `etf:manual` alla riga 501. Il gestore in `app/static/js/etf_pac.js` riga 641 sostituisce i suggerimenti manuali per il confronto. Non ho osservato modifiche a piani salvati.

**Correzione richiesta ad Antigravity.** Assegnare un identificatore progressivo a ogni invio. Dopo le attese e nel ramo di errore ignorare le richieste superate prima di cambiare stato, tabella o suggerimenti PAC. L’annullamento della richiesta precedente può ridurre il lavoro inutile. Verificare che un errore o un successo tardivo lasci intatti tutti i risultati dell’ultimo invio.

**Attribuzione.** Ripristinando in memoria il solo testo di stato pre-R3, entrambi i casi continuano a fallire. Questo confronto indica un problema indipendente dall’avviso aggiunto. La ricostruzione riguarda soltanto quel blocco, senza un confronto integrale fra revisioni Git.

## F2 · Priorità media · Risultati precedenti dopo un errore

Nel browser, dopo VHYL.MI, inviare 31 ticker distinti da TEST0 a TEST30. L’interfaccia segnala correttamente il limite di 30 ma mantiene la riga VHYL con Audit e + PAC senza indicare che appartiene all’analisi precedente. La riga resta visibile anche durante l’attesa.

**Criterio di accettazione.** Distinguere chiaramente i dati precedenti e disabilitare le relative azioni, oppure svuotare tabella, stato manuale e suggerimenti collegati. Verificare che l’ordinamento non ripristini righe obsolete e che il successivo invio valido ripristini le azioni. Preservare le scelte PAC inserite esplicitamente dall’utente.

## Prove ripetibili

| Suite | Superati | Falliti |
|---|---:|---:|
| Progetto con cache locale copiata | 155 | 0 |
| Audit originale | 16 | 0 |
| Primo audit supplementare | 35 | 0 |
| Secondo collaudo | 11 | 0 |
| Terzo collaudo | 2 | 0 |
| Totale suite precedenti | 219 | 0 |
| Prove aggiuntive F1 | 1 | 2 |

Dalla radice del progetto eseguire `node audit/etf_pac_2026-12-27/verifica_risposte_manuali.cjs`. Il test usa il JavaScript dell’applicazione con DOM minimo e risposte controllate. Dopo la correzione sono attesi tre successi. Ripetere anche F2 nel browser.

Controllo sintattico Node superato sui due script. Senza cache ETF la suite di progetto ha 154 successi e un salto previsto per la riconciliazione SPDR IE00B979GK47. Prove Python 3.12 su copie isolate, con rete esterna bloccata. Browser su istanza temporanea con cache locale e provider simulati. Nessun aggiornamento live o verifica della versione distribuita sul servizio operativo.

SHA-256 di `app/static/js/etf_scouting.js` verificato al collaudo  
`2C29493DF92DD587F9FB7048CD4B0384F35DB9EAA654A7896C24694BCB4B3E52`
