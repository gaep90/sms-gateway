# Guida all'API

[English](../api.md) · **Italiano**

Questa pagina è rivolta agli sviluppatori che integrano un'applicazione con smsgw. Descrive tutti gli endpoint, il formato delle risposte, gli stati dei messaggi e i codici di errore.

## Panoramica

smsgw espone la stessa API REST di [openapi.com SMS v2](https://console.openapi.com/apis/sms/documentation) (versione 1.6.2) per gli endpoint che implementa, più due endpoint per gli SMS ricevuti:

| Metodo | Percorso | Scopo |
|---|---|---|
| `POST` | `/IT-messages` | Invia un SMS a un numero di cellulare italiano |
| `POST` | `/otp` | Genera un codice monouso e lo invia via SMS |
| `GET` | `/messages` | Elenca i messaggi inviati con il tuo token |
| `GET` | `/messages/{id}` | Restituisce un singolo messaggio inviato |
| `GET` | `/received-messages` | Elenca gli SMS ricevuti (estensione del gateway) |
| `GET` | `/received-messages/{id}` | Restituisce un singolo SMS ricevuto (estensione del gateway) |

L'URL di base è l'indirizzo del tuo gateway: `http://127.0.0.1:8080` sulla macchina del gateway con le impostazioni predefinite, oppure qualcosa come `https://gateway.example.com` dietro un reverse proxy. Gli esempi di questa pagina usano `https://gateway.example.com`.

Materiale di riferimento:

- La **Swagger UI** su `/docs` e il **documento OpenAPI** su `/openapi.json` del tuo gateway. Entrambi sono accessibili senza token; l'amministratore può disattivarli con `SMSGW_DOCS=0` (vedi [Configurazione](configurazione.md)).
- Una **collection Postman** in [`tools/postman/`](../../tools/postman/smsgw.postman_collection.json). Prima di iniziare imposta le variabili di collection `baseUrl`, `token` e `recipient`.

Tutti i corpi di richiesta e di risposta sono JSON in UTF-8. Le date sono stringhe in UTC nel formato `2026-12-15 09:30:12 +00:00`. Gli id dei messaggi sono stringhe esadecimali di 24 caratteri.

## Autenticazione

Ogni endpoint richiede un token di tipo bearer:

```http
Authorization: Bearer <your-token>
```

L'amministratore crea i token sul gateway con `smsgw token add <name>`, ad esempio `smsgw token add myapp`. Il token viene mostrato una sola volta; il gateway ne conserva solo l'hash. Il nome del token compare come `username` nei messaggi che invii, e ogni token vede soltanto i propri messaggi inviati. Usa un token diverso per ogni applicazione.

L'header viene controllato in modo rigoroso: lo schema va scritto `Bearer`, seguito da esattamente uno spazio e dal token.

| HTTP | Codice | Messaggio | Quando |
|---|---|---|---|
| 401 | `125.18` | `Missing Token` | L'header manca, è vuoto o è malformato (ad esempio `bearer` in minuscolo) |
| 401 | `125.22` | `Wrong Token` | Il token è sconosciuto o è stato revocato |

## Struttura della risposta

Una risposta di successo racchiude il risultato in `data`:

```json
{
  "data": { "id": "6b21543350aa1460c9632b10", "state": "NEW" },
  "success": true,
  "message": "",
  "error": null
}
```

Una risposta di errore riporta il codice due volte, in `error` e in `code`, e `data` vale `null`:

```json
{
  "success": false,
  "message": "Invalid mobile phone number. Use E.164 format.",
  "error": 2011,
  "code": 2011,
  "data": null
}
```

Il codice è un codice applicativo, non lo stato HTTP. Alcuni codici sono numeri decimali (`125.18`, `125.22`): interpretalo come numero, non come intero. L'elenco completo è in [Codici di errore](#codici-di-errore).

## Endpoint

### POST /IT-messages

Mette in coda un SMS per un numero di cellulare italiano.

| Campo | Tipo | Obbligatorio | Descrizione |
|---|---|---|---|
| `recipient` | string | Sì | Numero di cellulare italiano in formato internazionale, ad esempio `+393331234567` |
| `message` | string | Sì | Testo dell'SMS. I testi lunghi vengono suddivisi automaticamente in più parti |
| `sender` | string | No | Nome o numero della SIM da cui inviare. Se omesso, il gateway usa la SIM presente nella chiavetta |
| `options.dryRun` | boolean | No | `true` per validare la richiesta senza inviare nulla. Predefinito `false` |
| `options.failOnMultipleMessages` | boolean | No | `true` per rifiutare un testo che richiede più di una parte. Predefinito `false` |
| `callback` | object | No | Accettato per compatibilità; vedi sotto |

**Destinatario.** Il numero deve iniziare con `+` (è accettato anche `++`). Gli spazi e i caratteri `-`, `(`, `)`, `.` e `/` vengono ignorati, quindi `+39 333 123 4567` è valido. Il numero deve essere un cellulare italiano: `+39` seguito da `3` e da altre 8 o 9 cifre. Un numero senza `+` (`3331234567`) viene rifiutato con `2011`, un fisso italiano con `2012` e un numero di un altro paese con `2013`. Nelle risposte `recipient` contiene solo cifre, con il prefisso e senza `+`: `393331234567`.

**Mittente.** Un SMS inviato da una SIM mostra sempre al destinatario il numero di telefono della SIM; una SIM non può inviare con un mittente alfanumerico. Il campo `sender` seleziona la SIM: usa il nome che l'amministratore le ha assegnato con `smsgw sim name`, oppure il suo numero senza `+39` (ad esempio `3331234567` per una SIM il cui numero è `+393331234567`). Un valore che non corrisponde a nessuna SIM viene rifiutato con `2065`. Un messaggio indirizzato a una SIM parte solo da quella SIM; se quella SIM non è nella chiavetta, il messaggio resta in coda. Quando `sender` è omesso, la risposta mostra la SIM attualmente presente nella chiavetta (`null` se non è ancora nota) e, dopo l'invio, la SIM che ha effettivamente inviato il messaggio.

**Testo, codifica e parti.** Il gateway conta i caratteri nello stesso modo di openapi.com:

| Codifica | Usata quando | Una parte | Ogni parte di un messaggio più lungo |
|---|---|---|---|
| `GSM-7` | Tutti i caratteri appartengono all'alfabeto GSM 03.38 | 160 caratteri | 153 caratteri |
| `UCS-2` | Il testo contiene un carattere fuori da quell'alfabeto (ad esempio un'emoji o `ê`), `\` o un form feed | 70 caratteri | 67 caratteri |

In GSM-7 i caratteri `^ { } [ ] ~ | €` contano come due. La risposta riporta il risultato in `encoding`, `charactersCount` e `messageCount`. Un numero o `true` in `message` viene convertito in testo; un testo vuoto, o composto solo da spazi, viene rifiutato con `2030`.

**Prova a secco (dry run).** Con `"options": {"dryRun": true}` il gateway valida la richiesta e restituisce il messaggio come se fosse stato messo in coda, con un id, ma non salva e non invia nulla: il messaggio non compare in `GET /messages`. Solo il valore JSON `true` la attiva. La stringa `"true"` no, e il messaggio viene inviato.

**Callback.** L'oggetto `callback` (`url`, `method`, `field`, `headers`, `retry`, `custom`) viene validato come fa openapi.com e restituito nella risposta, ma il gateway non lo chiama mai: i callback sullo stato di consegna non sono implementati. Per seguire un messaggio interroga `GET /messages/{id}`. Regole di validazione: `callback` deve essere un oggetto (una stringa viene ignorata; qualsiasi altro tipo viene rifiutato con `704`); `url` deve essere un URL `http://` o `https://` valido (`704`, `706`); `headers`, serializzato in JSON, non deve superare 256 byte (`711`); un `retry` negativo viene rifiutato (`740`) e i valori superiori a 5 vengono ridotti a 5; `method` è `POST` o `JSON` (qualsiasi altro valore diventa `JSON`); `field` vale `data` se non indicato.

I controlli vengono eseguiti in quest'ordine: `callback`, `recipient`, `sender`, `message`, `failOnMultipleMessages`. Viene restituito il primo errore riscontrato.

```sh
curl -X POST https://gateway.example.com/IT-messages \
  -H "Authorization: Bearer <your-token>" \
  -H "Content-Type: application/json" \
  -d '{
    "recipient": "+393331234567",
    "message": "Hello! This is a test message.",
    "options": {"dryRun": false, "failOnMultipleMessages": false}
  }'
```

```json
{
  "data": {
    "id": "6b21543350aa1460c9632b10",
    "username": "myapp",
    "state": "NEW",
    "sender": "Office",
    "recipient": "393331234567",
    "internationalPrefix": "39",
    "countryCode": "IT",
    "message": "Hello! This is a test message.",
    "createdAt": "2026-12-15 09:30:12 +00:00",
    "updatedAt": "2026-12-15 09:30:12 +00:00",
    "charactersCount": 30,
    "messageCount": 1,
    "price": 0,
    "totalPrice": 0,
    "blocklisted": false,
    "options": {"dryRun": false, "failOnMultipleMessages": false},
    "encoding": "GSM-7"
  },
  "success": true,
  "message": "",
  "error": null
}
```

`price` e `totalPrice` valgono sempre `0` e `blocklisted` è sempre `false`. `sentAt` e `deliveredAt` vengono aggiunti quando il messaggio è stato inviato o consegnato, e `callback` è presente solo se ne hai indicato uno.

### POST /otp

Genera un codice monouso, mette in coda un SMS con il testo `Il tuo codice di verifica è: <code>` (quello di openapi.com; si cambia con [`SMSGW_OTP_TEXT`](configurazione.md#variabili-dambiente)) e restituisce il codice nella risposta, così la tua applicazione può verificarlo in seguito.

| Campo | Tipo | Obbligatorio | Descrizione |
|---|---|---|---|
| `recipient` | string | Sì | Numero di cellulare italiano, nello stesso formato di `/IT-messages` |
| `length` | integer | No | Lunghezza del codice, da 4 a 10. Predefinito 5. Fuori intervallo: `3010` |
| `alphanumeric` | boolean | No | `true` per un codice composto da `A-Z` e `0-9`; `false` (predefinito) per sole cifre |
| `cacheSeconds` | integer | No | Da 0 a 600. Predefinito 0. I valori fuori intervallo vengono riportati nei limiti senza errore |
| `antiPumping` | boolean | No | Accettato per compatibilità, senza effetto; nella risposta vale sempre `false` |
| `options.dryRun` | boolean | No | `true` per generare e restituire il codice senza inviarlo |
| `callback` | object | No | Validato e memorizzato come in `/IT-messages`, mai chiamato |

I campi numerici vengono convertiti in modo tollerante, come fa openapi.com: `"6"` e `6.7` valgono entrambi 6. I codici sono generati con un generatore casuale crittograficamente sicuro.

**Riutilizzo del codice.** Quando una richiesta ha `cacheSeconds` maggiore di 0, il codice viene conservato per quel numero di secondi. In quell'intervallo, ogni richiesta dello stesso token verso lo stesso destinatario che abbia anch'essa `cacheSeconds` maggiore di 0 riceve lo stesso codice, indipendentemente da `length` e `alphanumeric`. Anche le prove a secco usano e popolano la cache. Ogni richiesta che non sia una prova a secco invia un SMS, anche quando il codice viene riutilizzato.

**Invio.** L'SMS parte dalla SIM presente nella chiavetta; un eventuale campo `sender` viene ignorato. I messaggi OTP passano davanti agli altri messaggi in attesa nella coda. Un destinatario fuori dall'Italia viene rifiutato con `9001`; un numero italiano che non è un cellulare valido con `2012`. I controlli vengono eseguiti in quest'ordine: `length`, `callback`, `recipient`.

```sh
curl -X POST https://gateway.example.com/otp \
  -H "Authorization: Bearer <your-token>" \
  -H "Content-Type: application/json" \
  -d '{"recipient": "+393331234567", "length": 6, "cacheSeconds": 300}'
```

```json
{
  "data": {
    "id": "6b21543350aa1460c9632b12",
    "username": "myapp",
    "state": "NEW",
    "sender": "Office",
    "recipient": "393331234567",
    "internationalPrefix": "39",
    "countryCode": "IT",
    "message": "Il tuo codice di verifica è: 065511",
    "createdAt": "2026-12-15 09:31:40 +00:00",
    "updatedAt": "2026-12-15 09:31:40 +00:00",
    "charactersCount": 35,
    "messageCount": 1,
    "price": 0,
    "totalPrice": 0,
    "options": {"dryRun": false},
    "isOtp": true,
    "otp": "065511",
    "otpOptions": {"length": 6, "alphanumeric": false, "cacheSeconds": 300, "antiPumping": false},
    "encoding": "GSM-7"
  },
  "success": true,
  "message": "",
  "error": null
}
```

Un messaggio OTP non ha il campo `blocklisted` e le sue `options` contengono solo `dryRun`. Mantiene questa struttura, compreso `otp`, anche in `GET /messages` e `GET /messages/{id}`.

### GET /messages

Elenca i messaggi inviati con il tuo token, dal più recente. Sono inclusi i messaggi OTP. I messaggi inviati con altri token non vengono mai mostrati.

| Parametro di query | Predefinito | Descrizione |
|---|---|---|
| `skip` | 0 | Numero di messaggi da saltare |
| `limit` | 100 | Messaggi per pagina, al massimo 1000. I valori superiori vengono ridotti a 1000 |

I valori non numerici, o inferiori al minimo (0 per `skip`, 1 per `limit`), tornano al valore predefinito senza errore. Quando la pagina è vuota, ad esempio perché non hai ancora inviato nulla o perché `skip` va oltre la fine, il gateway risponde `404` con codice `1010`. Trattalo come un elenco vuoto.

```sh
curl "https://gateway.example.com/messages?skip=0&limit=50" \
  -H "Authorization: Bearer <your-token>"
```

```json
{
  "data": [
    {
      "id": "6b21543350aa1460c9632b10",
      "username": "myapp",
      "state": "DELIVERED",
      "sender": "Office",
      "recipient": "393331234567",
      "message": "Hello! This is a test message.",
      "createdAt": "2026-12-15 09:30:12 +00:00",
      "updatedAt": "2026-12-15 09:30:31 +00:00",
      "sentAt": "2026-12-15 09:30:14 +00:00",
      "deliveredAt": "2026-12-15 09:30:31 +00:00",
      "encoding": "GSM-7"
    }
  ],
  "success": true,
  "message": "",
  "error": null
}
```

Ogni elemento ha gli stessi campi della risposta di `POST /IT-messages` o di `POST /otp` (qui abbreviata).

### GET /messages/{id}

Restituisce un messaggio inviato con il tuo token.

```sh
curl https://gateway.example.com/messages/6b21543350aa1460c9632b10 \
  -H "Authorization: Bearer <your-token>"
```

```json
{
  "data": {
    "id": "6b21543350aa1460c9632b10",
    "username": "myapp",
    "state": "PENDING",
    "sender": "Office",
    "recipient": "393331234567",
    "message": "Hello! This is a test message.",
    "sentAt": "2026-12-15 09:30:14 +00:00",
    "messageCount": 1,
    "encoding": "GSM-7"
  },
  "success": true,
  "message": "",
  "error": null
}
```

L'id non distingue tra maiuscole e minuscole. Un id che non è composto da 24 caratteri esadecimali restituisce `400` con codice `1011`. Un id sconosciuto, o l'id di un messaggio inviato con un altro token, restituisce `404` con codice `1012`.

### GET /received-messages

Elenca gli SMS ricevuti dalla SIM del gateway, dal più recente. Questo endpoint è un'estensione del gateway e non ha equivalenti su openapi.com. I messaggi ricevuti sono visibili a tutti i token. La paginazione (`skip`, `limit`), i limiti e la risposta per l'elenco vuoto (`404`, `1010`) funzionano come in `GET /messages`.

```sh
curl "https://gateway.example.com/received-messages?limit=20" \
  -H "Authorization: Bearer <your-token>"
```

```json
{
  "data": [
    {
      "id": "6b2155a150aa1460c9632b20",
      "sender": "393331234567",
      "recipient": "Office",
      "message": "Yes, I confirm the appointment.",
      "encoding": "GSM-7",
      "messageCount": 1,
      "receivedAt": "2026-12-15 10:02:47 +00:00"
    }
  ],
  "success": true,
  "message": "",
  "error": null
}
```

| Campo | Descrizione |
|---|---|
| `id` | Id del messaggio ricevuto |
| `sender` | Chi lo ha inviato: cifre con il prefisso internazionale e senza `+`, oppure il nome di un mittente alfanumerico |
| `recipient` | La SIM che lo ha ricevuto, scritta come il campo `sender` degli endpoint di invio (nome, oppure numero senza `+39`) |
| `message` | Testo completo; i messaggi in più parti vengono ricomposti |
| `encoding` | `GSM-7`, `UCS-2` o `8-bit` |
| `messageCount` | Numero di parti |
| `receivedAt` | Ora in cui la rete ha ricevuto il messaggio (prima parte); se la rete non fornisce un orario, l'ora in cui il gateway lo ha salvato |

Il gateway può anche inoltrare alla tua applicazione ogni SMS ricevuto, man mano che arriva. Vedi [Ricezione degli SMS](ricezione.md).

### GET /received-messages/{id}

Restituisce un singolo SMS ricevuto, con i campi descritti sopra. Gli errori sono gli stessi di `GET /messages/{id}`: `400` con `1011` per un id malformato, `404` con `1012` per un id sconosciuto.

```sh
curl https://gateway.example.com/received-messages/6b2155a150aa1460c9632b20 \
  -H "Authorization: Bearer <your-token>"
```

```json
{
  "data": {
    "id": "6b2155a150aa1460c9632b20",
    "sender": "393331234567",
    "recipient": "Office",
    "message": "Yes, I confirm the appointment.",
    "encoding": "GSM-7",
    "messageCount": 1,
    "receivedAt": "2026-12-15 10:02:47 +00:00"
  },
  "success": true,
  "message": "",
  "error": null
}
```

## Stati dei messaggi

Il campo `state` di un messaggio inviato assume questi valori:

| Stato | Significato |
|---|---|
| `NEW` | Accettato e in attesa nella coda. Un messaggio resta `NEW` finché non c'è una chiavetta collegata, la SIM non è registrata sulla rete o la chiavetta segnala un guasto |
| `PENDING` | La chiavetta ha consegnato tutte le parti alla rete. `sentAt` è valorizzato |
| `DELIVERED` | I rapporti di consegna confermano che tutte le parti hanno raggiunto il telefono. `deliveredAt` è l'ora dell'ultimo rapporto |
| `UNDELIVERABLE` | La rete ha rifiutato il messaggio, un rapporto di consegna ha segnalato un errore, oppure l'invio è stato interrotto tre volte |
| `EXPIRED` | Il messaggio era ancora `NEW` o `PENDING` 48 ore dopo la creazione |
| `REJECTED` | Il gateway non è riuscito a comporre l'SMS, ad esempio perché il testo richiede più di 255 parti |

`DELIVERED` richiede i rapporti di consegna, che il gateway chiede per impostazione predefinita. Se l'amministratore li disattiva (`SMSGW_DELIVERY_REPORTS=0`) o la rete non li restituisce, un messaggio inviato resta `PENDING` e diventa `EXPIRED` dopo 48 ore. In quel caso, un messaggio con `sentAt` valorizzato è stato consegnato alla rete anche se il suo stato finale è `EXPIRED`.

Se l'invio si interrompe senza una risposta chiara dalla chiavetta, il gateway invia di nuovo la parte mancante, quindi il destinatario può occasionalmente ricevere una parte due volte.

## Codici di errore

| HTTP | Codice | Messaggio | Causa |
|---|---|---|---|
| 400 | `1011` | `Wrong id.` | L'id nel percorso non è composto da 24 caratteri esadecimali |
| 401 | `125.18` | `Missing Token` | Manca un header `Authorization: Bearer` valido |
| 401 | `125.22` | `Wrong Token` | Token sconosciuto o revocato |
| 404 | `1010` | `No messages found.` | `GET /messages` o `GET /received-messages` hanno restituito una pagina vuota |
| 404 | `1012` | `No messages found.` | Nessun messaggio con questo id (per i messaggi inviati: nessuno inviato con il tuo token) |
| 404 | `404` | `Not Found` | Percorso non implementato, ad esempio `/ES-messages`, `/WW-messages` o `/senders` |
| 405 | `405` | `Method Not Allowed` | Metodo non supportato su questo percorso |
| 413 | `9002` | `Request body too large` | Corpo della richiesta oltre 2 MiB |
| 415 | `141` | `Invalid JSON body` | Corpo vuoto, JSON non valido, non in UTF-8 o che inizia con un byte order mark |
| 422 | `704` | `malformed 'url' parameter, must be a valid url in 'callback'` | `callback` non è un oggetto, oppure `callback.url` manca o non è un URL valido |
| 422 | `706` | `'url' parameter must start with 'http' or 'https'` | `callback.url` usa un altro schema |
| 422 | `711` | `Exceeded maximum length (2kb) of the headers: <bits>` | `callback.headers` supera 256 byte |
| 422 | `740` | `Invalid retry Parameter min:0 max:5` | `callback.retry` negativo |
| 422 | `2010` | `Invalid Recipient` | `recipient` mancante o vuoto, oppure il corpo non è un oggetto JSON |
| 422 | `2011` | `Invalid mobile phone number. Use E.164 format.` | `recipient` non è un numero in formato internazionale (ad esempio, manca il `+`) |
| 422 | `2012` | `Invalid or unknown mobile phone number.` | Numero italiano che non è un cellulare |
| 422 | `2013` | `The recipient number does not belong to the supported country for this endpoint (IT).` | `/IT-messages`: numero di un altro paese, o di lunghezza errata |
| 422 | `2030` | `Empty Message` | `message` mancante o vuoto |
| 422 | `2031` | `Message too long. It will be sent as <n> messages.` | `failOnMultipleMessages` è `true` e il testo richiede più di una parte |
| 422 | `2065` | `Sender '<sender>' is not approved for country 'IT'. Registration and approval required before sending.` | `sender` non corrisponde a nessuna SIM |
| 422 | `3010` | `Length must be between 4 and 10.` | `/otp`: `length` fuori intervallo |
| 422 | `9001` | `This gateway only sends to Italian (+39) numbers.` | `/otp`: destinatario fuori dall'Italia |

I codici `9001` e `9002` sono specifici del gateway; tutti gli altri coincidono con quelli di openapi.com.

## Limiti

| Limite | Valore |
|---|---|
| Destinatari | Solo cellulari italiani (`+39`) |
| Corpo della richiesta | 2 MiB (`413`, codice `9002`) |
| `limit` negli elenchi | 1000 per pagina |
| Parti per SMS | 255; un testo più lungo viene accettato e poi passa a `REJECTED` |
| `length` dell'OTP | Da 4 a 10 caratteri |
| `cacheSeconds` dell'OTP | Da 0 a 600 |
| Scadenza dei messaggi | 48 ore dalla creazione |

Il gateway gestisce una chiavetta alla volta, quindi i messaggi vengono inviati uno dopo l'altro da una sola SIM.

## Passare da openapi.com al gateway

Il codice scritto per gli endpoint SMS v2 di openapi.com elencati sopra funziona con il gateway. Per passare al gateway, modifica due impostazioni nella tua applicazione:

1. L'URL di base, da openapi.com al tuo gateway, ad esempio `https://gateway.example.com`.
2. Il token, sostituendolo con uno creato sul gateway con `smsgw token add`.

Per tornare a openapi.com si procede allo stesso modo. Prima di passare, verifica i valori di `sender` che usi (sul gateway selezionano una SIM) e leggi [Compatibilità con openapi.com](compatibilita.md) per l'elenco completo delle differenze.

## Vedi anche

- [Compatibilità con openapi.com](compatibilita.md)
- [Ricezione degli SMS](ricezione.md)
- [Configurazione](configurazione.md)
- [Installazione](installazione.md)
- [Hardware supportato](hardware.md)
