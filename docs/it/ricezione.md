# Ricezione degli SMS

[English](../receiving.md) · **Italiano**

Il gateway riceve gli SMS inviati al numero della sua SIM. I messaggi ricevuti vengono salvati nel database, esposti tramite `GET /received-messages` e, se configuri un webhook, inoltrati alla tua applicazione man mano che arrivano. La ricezione è un'estensione del gateway: openapi.com SMS v2 non ha un endpoint equivalente.

## Come funziona

1. La chiavetta salva ogni SMS in arrivo nella memoria della SIM e avvisa il gateway con una notifica `+CMTI`.
2. Il gateway legge la memoria della SIM all'apertura della chiavetta, a ogni notifica `+CMTI` e comunque ogni 60 secondi. La lettura periodica recupera i messaggi la cui notifica è andata persa.
3. Ogni messaggio viene prima salvato nel database e cancellato dalla SIM solo dopo il salvataggio. Se la cancellazione non riesce, il messaggio viene riletto alla scansione successiva e riconosciuto come già salvato, quindi non viene mai memorizzato due volte.
4. I messaggi in più parti vengono ricomposti (vedi sotto) e il messaggio completo diventa visibile nell'API e, se configurato, viene inviato al webhook.

I messaggi già presenti sulla SIM all'avvio del gateway, compresi quelli ricevuti prima della prima installazione, vengono importati allo stesso modo. Se la chiavetta consegna un messaggio direttamente invece di salvarlo sulla SIM, il gateway lo salva comunque.

Il gateway lavora con una sola chiavetta e una sola SIM alla volta.

## Messaggi in più parti

Un SMS lungo arriva diviso in più parti. Il gateway raggruppa le parti per mittente, per riferimento di concatenazione impostato dal telefono del mittente e per numero di parti dichiarato, e le unisce in ordine quando sono arrivate tutte. Poiché i telefoni riutilizzano i riferimenti, parti con timestamp di rete distanti più di 10 minuti vengono considerate messaggi diversi. Una parte consegnata due volte dalla rete viene contata una sola volta.

Se una parte non arriva mai, il messaggio viene esposto 24 ore dopo il salvataggio della sua prima parte, con il testo delle parti effettivamente arrivate, unite in ordine. Nel testo non c'è alcun segno del buco.

| Campo | Significato per i messaggi in più parti |
|---|---|
| `messageCount` | Numero di parti dichiarato dal mittente, anche se alcune parti mancano |
| `message` | Testo di tutte le parti ricevute, unite |
| `encoding` | Codifica delle parti; `UCS-2` se le parti usano codifiche diverse |
| `receivedAt` | Timestamp di rete della parte 1, oppure della parte arrivata con il numero più basso |

L'API non indica quante parti sono state effettivamente ricevute. Un messaggio incompleto viene registrato nel log con un avviso che elenca i numeri delle parti mancanti.

## Lettura degli SMS ricevuti

Usa `GET /received-messages` per l'elenco, dal più recente, e `GET /received-messages/{id}` per un singolo messaggio. Entrambi richiedono un token, come gli altri endpoint dell'API. I messaggi ricevuti sono visibili a tutti i token: a differenza di `GET /messages`, che mostra a ciascun token solo i messaggi che ha inviato, non c'è alcun filtro per token.

```sh
curl -H "Authorization: Bearer <your-token>" \
  "https://gateway.example.com/received-messages?skip=0&limit=50"
```

```json
{
  "data": [
    {
      "id": "6762a1f0c3b8e4a9d2f1b0c7",
      "sender": "393331234567",
      "recipient": "Ufficio",
      "message": "Confermato per domani alle 10.",
      "encoding": "GSM-7",
      "messageCount": 1,
      "receivedAt": "2026-12-15 09:30:12 +00:00"
    }
  ],
  "success": true,
  "message": "",
  "error": null
}
```

| Campo | Descrizione |
|---|---|
| `id` | ID univoco del messaggio ricevuto, 24 caratteri esadecimali |
| `sender` | Numero del mittente in sole cifre senza `+` (per esempio `393331234567`), oppure il nome di un mittente alfanumerico |
| `recipient` | La SIM che ha ricevuto il messaggio: il suo nome, altrimenti il suo numero senza `+39`; `null` se non noto |
| `message` | Testo del messaggio, con tutte le parti unite |
| `encoding` | `GSM-7`, `UCS-2` oppure `8-bit` (dati binari, restituiti come testo Latin-1 dei byte) |
| `messageCount` | Numero di parti dichiarato dal mittente |
| `receivedAt` | Timestamp di rete della prima parte, in UTC, nel formato `YYYY-MM-DD HH:MM:SS +00:00`. Se il timestamp di rete non è leggibile, l'ora in cui il gateway ha salvato la parte |

L'elenco è ordinato in base al momento in cui il gateway ha reso disponibile ciascun messaggio, dal più recente. La paginazione usa `skip` (predefinito `0`) e `limit` (predefinito `100`, massimo `1000`). Una pagina vuota restituisce `404` con codice `1010`; un ID malformato restituisce `400` con codice `1011`; un ID sconosciuto restituisce `404` con codice `1012`. Tutti i dettagli sono nel [riferimento dell'API](api.md).

## Callback webhook

Imposta `SMSGW_RECEIVE_URL` e il gateway invierà alla tua applicazione ogni messaggio ricevuto non appena è disponibile.

| Variabile | Predefinito | Descrizione |
|---|---|---|
| `SMSGW_RECEIVE_URL` | vuoto | URL chiamato per ogni SMS ricevuto. Vuoto: nessuna callback |
| `SMSGW_RECEIVE_HEADERS` | vuoto | Header HTTP aggiuntivi, come oggetto JSON di stringhe |
| `SMSGW_RECEIVE_RETRY` | `3` | Numero di nuovi tentativi dopo un tentativo fallito, da `0` a `5` |

Esempio, nel file di ambiente del servizio:

```sh
SMSGW_RECEIVE_URL=https://app.example.com/sms/inbound
SMSGW_RECEIVE_HEADERS='{"Authorization": "Bearer <webhook-secret>"}'
SMSGW_RECEIVE_RETRY=3
```

In [Configurazione](configurazione.md) trovi dove impostare queste variabili in un'installazione con systemd o con Docker.

### Richiesta

Per ogni messaggio il gateway invia una `POST` a `SMSGW_RECEIVE_URL` con un corpo JSON in UTF-8 `{"data": <messaggio ricevuto>}`. L'oggetto del messaggio è lo stesso restituito da `GET /received-messages/{id}`:

```http
POST /sms/inbound HTTP/1.1
Host: app.example.com
Content-Type: application/json
User-Agent: smsgw/<version>
Authorization: Bearer <webhook-secret>

{"data": {"id": "6762a1f0c3b8e4a9d2f1b0c7", "sender": "393331234567", "recipient": "Ufficio", "message": "Confermato per domani alle 10.", "encoding": "GSM-7", "messageCount": 1, "receivedAt": "2026-12-15 09:30:12 +00:00"}}
```

Gli header di `SMSGW_RECEIVE_HEADERS` si aggiungono a `Content-Type` e `User-Agent` e, se hanno lo stesso nome, li sostituiscono.

### Esito, errori e nuovi tentativi

- Qualsiasi risposta `2xx` è un successo. Il corpo della risposta viene ignorato.
- Qualsiasi altro stato, un errore di rete o TLS, oppure l'assenza di una risposta completa entro 30 secondi è un fallimento. I 30 secondi coprono l'intero tentativo, risoluzione del nome compresa.
- I redirect non vengono seguiti: una risposta `3xx` è un fallimento. Configura l'URL finale.

Dopo un fallimento il gateway riprova, fino a `SMSGW_RECEIVE_RETRY` volte, aspettando ogni volta più a lungo:

| Tentativo | Inviato |
|---|---|
| 1 | Appena il messaggio è disponibile |
| 2 | 30 s dopo il primo fallimento |
| 3 | 60 s dopo il secondo fallimento |
| 4 | 120 s dopo il terzo fallimento |
| 5 | 240 s dopo il quarto fallimento |
| 6 | 480 s dopo il quinto fallimento |

Con il valore predefinito `SMSGW_RECEIVE_RETRY=3` i tentativi sono al massimo quattro. Quando anche l'ultimo fallisce, il gateway smette di provare per quel messaggio; il messaggio resta comunque disponibile tramite `GET /received-messages`.

Le callback vengono inviate una alla volta, dalla più vecchia. Un messaggio in attesa del prossimo tentativo non blocca quelli più recenti.

### Garanzie di consegna

- **Almeno una volta.** Se un tentativo va in timeout o il gateway si ferma mentre una richiesta è in corso, la tua applicazione potrebbe aver elaborato il messaggio senza che il gateway lo sappia. Lo stesso messaggio può quindi arrivare più di una volta. Elimina i duplicati in base all'`id`.
- **Sopravvive ai riavvii.** Lo stato di ogni callback è conservato nel database. Le callback in sospeso, compresi i nuovi tentativi programmati, riprendono al riavvio del gateway.
- **Solo finché è configurato.** I messaggi ricevuti mentre `SMSGW_RECEIVE_URL` è vuoto non vengono inviati in seguito quando la imposti: leggili tramite l'API. Le callback ancora in sospeso quando svuoti la variabile restano in attesa finché non viene impostata di nuovo.

Rispondi subito con `2xx` ed elabora il messaggio dopo, così un'elaborazione lenta non provoca timeout e duplicati.

### Regole per l'URL

Il gateway non si avvia se `SMSGW_RECEIVE_URL` non è valido:

- lo schema deve essere `http://` o `https://`, con un nome host;
- solo caratteri ASCII stampabili, senza spazi: codifica con percent-encoding tutto il resto;
- niente credenziali nell'URL (`https://user:password@host/...`). Mettile in `SMSGW_RECEIVE_HEADERS`, per esempio in un header `Authorization`;
- la porta, se presente, deve essere valida.

`SMSGW_RECEIVE_HEADERS` deve essere un oggetto JSON con chiavi e valori tutti stringhe. In un file di ambiente di systemd o in un file `.env` di Docker Compose, racchiudi il valore tra apici singoli. Usa `https://` ogni volta che il webhook attraversa una rete che non controlli: il testo del messaggio e i tuoi header viaggiano nella richiesta.

## Messaggi illeggibili

Un messaggio che il gateway non riesce a decodificare non va perso e non blocca la SIM:

- Viene salvato nella tabella `received_quarantine` del database, con il PDU grezzo, il motivo e l'ora.
- Un messaggio letto dalla SIM viene cancellato dalla SIM solo quando una seconda lettura trova lo stesso contenuto: la prima lettura lo lascia al suo posto, quindi un messaggio arrivato corrotto in una sola lettura viene decodificato normalmente alla scansione successiva. Un messaggio consegnato direttamente dalla chiavetta, non salvato sulla SIM, viene messo subito in quarantena.
- I messaggi in quarantena non compaiono nell'API e non vengono inviati al webhook. Quando un messaggio finisce in quarantena viene registrato un avviso nel log.

Un messaggio la cui lunghezza non corrisponde a quella annunciata dalla chiavetta viene lasciato sulla SIM e registrato nel log una sola volta: in quel caso il gateway non può essere certo di quale slot della SIM contenga quei dati, e cancellarlo potrebbe eliminare un messaggio diverso. Viene riletto alla scansione successiva.

Per esaminare la quarantena in un'installazione con systemd:

```sh
sudo -u smsgw sqlite3 -readonly /var/lib/smsgw/smsgw.db \
  "SELECT id, source, reason, stored_at, pdu FROM received_quarantine ORDER BY id"
```

Con Docker Compose l'immagine non include lo strumento `sqlite3`; usa Python:

```sh
docker compose exec smsgw python -c "import sqlite3; c = sqlite3.connect('file:/data/smsgw.db?mode=ro', uri=True); [print(*r, sep=' | ') for r in c.execute('SELECT id, source, reason, stored_at, pdu FROM received_quarantine ORDER BY id')]"
```

`source` vale `SIM` per i messaggi letti dalla memoria della SIM e `CMT` per quelli consegnati direttamente dalla chiavetta.

Allo stesso modo puoi vedere le callback non andate a buon fine:

```sql
SELECT id, callback_state, callback_attempts, callback_next_at, callback_error
FROM received_messages
WHERE callback_state IN ('PENDING', 'FAILED');
```

e i messaggi esposti con parti mancanti:

```sql
SELECT id, sender, message_count, parts_received
FROM received_messages
WHERE parts_received < message_count;
```

## Rapporti di consegna dei messaggi inviati

La chiavetta riceve anche i rapporti di consegna dei messaggi che invii. Con `SMSGW_DELIVERY_REPORTS=1` (il valore predefinito) il gateway chiede alla rete un rapporto per ogni parte che invia:

- quando tutte le parti risultano consegnate, il messaggio passa a `DELIVERED` e viene valorizzato `deliveredAt`;
- quando una parte risulta definitivamente non consegnabile, il messaggio passa a `UNDELIVERABLE`;
- un errore temporaneo lascia il messaggio in `PENDING` mentre la rete ritenta.

I rapporti vengono applicati sia che la chiavetta li inoltri direttamente, sia che li salvi sulla SIM. Con `SMSGW_DELIVERY_REPORTS=0`, o con una chiavetta che non fornisce rapporti, i messaggi inviati restano `PENDING` finché non diventano `EXPIRED` 48 ore dopo la creazione. Il gateway non invia callback sullo stato di consegna: leggi lo stato con `GET /messages/{id}` (vedi il [riferimento dell'API](api.md)).

## Vedi anche

- [Riferimento dell'API](api.md)
- [Configurazione](configurazione.md)
- [Installazione](installazione.md)
- [Hardware supportato](hardware.md)
- [Compatibilità con openapi.com](compatibilita.md)
