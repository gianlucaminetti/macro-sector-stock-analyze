# Chiusura del collaudo ETF e PAC

27 dicembre 2026 · [Segnalazioni F1 e F2](VERIFICA_CODEX_ETF_PAC_FINALE.md) · [Consegna Antigravity](ESITO_ANTIGRAVITY_ETF_PAC.md)

**Esito positivo.** Confermate le 21 chiusure precedenti e risolti F1 e F2. Nessuna ulteriore regressione rilevata nel perimetro verificato.

## Verifiche nel browser

- **F1.** Prima analisi di `VGWD.DE,VHYL.MI` con risposta ritardata di 10 secondi. Dopo circa 3 secondi è stata inviata la sola `VHYL.MI`. Dopo oltre 14 secondi dall’avvio, il campo, il riepilogo, la riga e il suggerimento PAC indicavano ancora Milano. Nessun avviso di conflitto obsoleto. I test JavaScript forzano anche la consegna delle risposte superate quando il trasporto ignora l’annullamento.
- **F2.** Con Audit aperto e VHYL.MI già aggiunto al confronto, l’invio di 31 ticker ha mostrato il limite di 30. Rimossi riga, azioni, dettagli e suggerimento precedenti. Il clic su Ticker non ha ripristinato dati superati. Il campo del confronto ha conservato VHYL.MI.
- **Recupero.** Una richiesta valida ha ripristinato Audit e + PAC. Riapertura dei dettagli riuscita e nessun duplicato dopo il secondo clic su + PAC. Verificata anche la pulizia durante l’attesa e dopo invio vuoto.
- **Voce 12.** In entrambi gli ordini il conflitto di borsa è visibile e viene mantenuta la prima linea. Selezionando Xetra come prima linea, il suggerimento diventa VGWD e la precedente scelta esplicita di Milano nel confronto resta invariata.

## Risultati automatici

| Suite | Superati |
|---|---:|
| Progetto con cache locale copiata | 155 |
| Audit originale | 16 |
| Audit supplementare | 35 |
| Secondo collaudo | 11 |
| Terzo collaudo | 2 |
| JavaScript precedente | 3 |
| JavaScript aggiuntivo | 5 |
| **Totale** | **227** |

Nessun fallimento o salto. Controllo sintattico dei due script ETF e PAC superato. I cinque test aggiuntivi coprono errore HTTP, errore di rete, invio vuoto durante l’attesa e tre richieste sovrapposte con e senza AbortController. Il test usa un DOM minimo. Il comportamento del confronto PAC è stato controllato anche nella pagina completa.

Dalla radice del progetto si possono ripetere le otto prove JavaScript con

```powershell
node --test audit/etf_pac_2026-12-27/verifica_risposte_manuali.cjs audit/etf_pac_2026-12-27/verifica_stato_manuale.cjs
```

## Ambiente e limiti

Suite Python su copie temporanee con cache locale e connessioni esterne bloccate. Browser su istanza isolata con prezzi di prova, storico locale e provider simulati. La suite riusa EcbMacroClient e DEFAULT_ECB_SERIES del Financial Modules Hub con risposte simulate.

La lettura HTTP del file statico sulla porta 18106 ha restituito lo stesso SHA-256 di `app/static/js/etf_scouting.js` collaudato, `D894CCE5F906D540A40A432289A6F51B30F0F9B3919BC9CE1C6B90D346676156`. Il controllo riguarda il file servito, senza garanzie sulle schede aperte prima della correzione. Nessun riavvio operativo o aggiornamento live dei provider. Nessuna modifica al codice applicativo.
