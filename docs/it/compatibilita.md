# Compatibilità con openapi.com SMS v2

[English](../compatibility.md) · **Italiano**

smsgw espone la stessa API REST del servizio [openapi.com SMS v2](https://console.openapi.com/apis/sms/documentation), versione 1.6.2. L'obiettivo è l'intercambiabilità: un'applicazione scritta per openapi.com può inviare tramite smsgw, e in seguito tornare indietro, cambiando soltanto l'URL di base e il token.

Corpi delle richieste, nomi dei campi, regole di validazione, codici di errore, struttura della risposta, formato delle date (`2026-12-15 10:42:29 +00:00`) e formato dei destinatari (solo cifre, prefisso incluso, senza `+`) ricalcano quanto restituito da openapi.com. Questa pagina elenca i punti in cui smsgw si discosta, perché un gateway che invia tramite una SIM non può comportarsi esattamente come un servizio cloud.

smsgw è un progetto indipendente, non affiliato a openapi.com né da esso approvato.

## Endpoint

| Endpoint | openapi.com | smsgw |
|---|---|---|
| `POST /IT-messages` | Invio verso l'Italia | Implementato |
| `POST /otp` | Genera e invia un codice monouso | Implementato, vedi [OTP](#otp) |
| `GET /messages` | Elenco dei messaggi inviati | Implementato, vedi [Token e visibilità](#token-e-visibilità) |
| `GET /messages/{id}` | Dettaglio di un messaggio | Implementato |
| `POST /ES-messages` | Invio verso la Spagna | Non implementato (404) |
| `POST /WW-messages` | Invio verso il resto del mondo | Non implementato (404) |
| `/senders`, `/senders/{id}`, `/senders/alias` | Gestione degli alias mittente | Non implementato (404) |
| Callback sullo stato di consegna | Chiamata a ogni cambio di stato | Non implementato: `callback` viene validato, salvato e restituito, ma mai chiamato |
| `GET /received-messages`, `GET /received-messages/{id}` | Nessuno | Estensione di smsgw, vedi [Messaggi ricevuti](#messaggi-ricevuti) |
| `GET /docs`, `GET /openapi.json` | Nessuno | Riferimento interattivo e documento OpenAPI, senza token; si disattivano con `SMSGW_DOCS=0` |

Una richiesta verso un endpoint inesistente restituisce `404` nella consueta struttura di errore, con `error` e `code` impostati a `404`.

## Differenze in sintesi

| Aspetto | openapi.com | smsgw |
|---|---|---|
| Destinatari | Italia su `/IT-messages`, altri paesi sugli altri endpoint | Solo numeri di cellulare italiani (`+39`). `/IT-messages` rifiuta gli altri paesi con `422`, codice `2013`, come openapi.com. `/otp` li rifiuta con `422`, codice `9001` |
| `sender` | Un alias registrato e approvato, obbligatorio (`422`, `2064` se manca) | Una SIM del gateway: il nome configurato o il numero senza `+39`. Facoltativo: se omesso, si usa la SIM collegata |
| `sender` sconosciuto | Alias non approvato: `422`, `2065` | Nessuna SIM corrispondente: `422`, `2065`, con lo stesso formato del messaggio |
| Cosa vede il destinatario | L'alias | Il numero di telefono della SIM. Una SIM non può inviare con un mittente alfanumerico |
| `price`, `totalPrice` | Costo del messaggio | Sempre `0` |
| `blocklisted` | `true` se il testo è bloccato dal filtro sulle parole vietate | Sempre `false`: non c'è alcun filtro sul contenuto. Come su openapi.com, le risposte OTP non includono il campo |
| Limiti anti-spam per destinatario | Applicati | Non applicati |
| Callback sullo stato di consegna | Chiamata | Accettata e salvata, mai chiamata. Interroga invece `GET /messages/{id}` |
| Ambito del token | Un account per token | Ogni token vede solo i messaggi inviati con esso, come se fossero account separati |
| Corpo degli errori | `success`, `message`, `error`, `data` | Gli stessi campi più `code`, uguale a `error` |
| Richiesta senza `Authorization` | `403` con una pagina HTML | `401` con corpo JSON, codice `125.18` "Missing Token" |
| Dimensione del corpo della richiesta | Nessun limite visibile | Fino a 2 MiB; i corpi più grandi ricevono `413`, codice `9002` "Request body too large" |
| `limit` sugli endpoint di elenco | Nessun massimo visibile | Al massimo 1000; i valori superiori vengono trattati come 1000, senza errore |
| Capacità di invio | Servizio cloud | Una chiavetta, un messaggio alla volta |

## Mittente

Su openapi.com, `sender` è un alias che registri e fai approvare. Su smsgw, `sender` sceglie la SIM che invia il messaggio:

- **Nome della SIM**: un nome da 3 a 11 caratteri che assegni con `smsgw sim name <sim> <name>`, confrontato in modo esatto.
- **Numero della SIM**: il numero della SIM scritto senza `+39`, per esempio `3331234567`. Impostalo con `smsgw sim number <sim> 3331234567` se il gateway non riesce a leggerlo dalla SIM.
- **Omesso o vuoto**: il messaggio parte dalla SIM collegata. Al momento dell'invio, `sender` nel messaggio salvato diventa il nome di quella SIM, oppure il suo numero senza `+39` se non ha un nome. Se al momento della richiesta non è collegata alcuna chiavetta, nella risposta immediata `sender` può essere `null`.

Una SIM indicata per nome deve essere nota al gateway, cioè essere stata vista almeno una volta nella chiavetta. Un messaggio destinato a una SIM nota ma non inserita nella chiavetta collegata resta in coda finché quella SIM non torna disponibile, oppure finché non scade dopo 48 ore.

Un `sender` che non corrisponde ad alcuna SIM viene rifiutato con `422`, codice `2065`:

```json
{
  "success": false,
  "message": "Sender 'MyCompany' is not approved for country 'IT'. Registration and approval required before sending.",
  "error": 2065,
  "code": 2065,
  "data": null
}
```

Qualunque sia il valore di `sender`, il destinatario vede il numero di telefono della SIM.

## OTP

`POST /otp` accetta la stessa richiesta di openapi.com (`recipient`, `length`, `alphanumeric`, `cacheSeconds`, `antiPumping`, `options`, `callback`) con la stessa validazione, il codice `3010` per un `length` fuori dall'intervallo 4–10 e la stessa struttura di risposta (`isOtp`, `otp`, `otpOptions`). Le differenze:

| Aspetto | openapi.com | smsgw |
|---|---|---|
| Destinatari | Qualsiasi paese | Solo numeri di cellulare italiani; gli altri paesi ricevono `422`, codice `9001` "This gateway only sends to Italian (+39) numbers." |
| Testo | Dipende dal paese del destinatario; in italiano: "Il tuo codice di verifica è: <code>" | "Il tuo codice di verifica è: <code>" per impostazione predefinita; un testo a scelta con `SMSGW_OTP_TEXT` |
| Mittente | `OpenapiOTP` | La SIM collegata, scelta automaticamente. Il campo `sender` nella richiesta viene ignorato |
| `cacheSeconds` | Riutilizza il codice per lo stesso destinatario entro la finestra | Uguale, ma la cache è separata per token: due applicazioni con token diversi non condividono mai un codice |
| `antiPumping` | Documentato come blocco dei paesi ad alto rischio (`3013`) | Accettato, senza effetto; `otpOptions.antiPumping` è sempre `false` |

Tieni inoltre presente che:

- Entro la finestra `cacheSeconds`, ogni richiesta che non sia un `dryRun` invia un nuovo SMS con il codice riutilizzato.
- I messaggi OTP partono prima degli altri messaggi in coda. Un messaggio di cui si stanno già inviando le parti viene comunque completato per primo.
- Con `alphanumeric` impostato a `true`, i codici usano lettere maiuscole A–Z e cifre 0–9.

## Token e visibilità

Su openapi.com un token appartiene a un account. Su smsgw crei un token per ogni applicazione con `smsgw token add <name>`; il nome viene restituito come `username` in ogni messaggio. Ogni token si comporta come un account separato:

- `GET /messages` elenca solo i messaggi inviati con quel token.
- `GET /messages/{id}` per un messaggio inviato con un altro token restituisce `404`, codice `1012`, come se l'id non esistesse.
- La cache degli OTP è separata per ciascun token.

I messaggi ricevuti fanno eccezione: ogni token li vede tutti.

## Errori

Ogni errore usa la stessa struttura, con sia `error` (il campo restituito da openapi.com) sia `code` (il campo presente nel documento OpenAPI di openapi.com), sempre uguali:

```json
{
  "success": false,
  "message": "The recipient number does not belong to the supported country for this endpoint (IT).",
  "error": 2013,
  "code": 2013,
  "data": null
}
```

Alcuni codici sono decimali, come su openapi.com, per esempio `125.18`. Le risposte riuscite usano `{"data": ..., "success": true, "message": "", "error": null}`.

Errori di autenticazione:

| Richiesta | openapi.com | smsgw |
|---|---|---|
| Header `Authorization` assente | `403`, pagina HTML | `401`, codice `125.18` "Missing Token" |
| Schema diverso da `Bearer` (per esempio `bearer` minuscolo) | `401`, codice `125.18` | `401`, codice `125.18` |
| Token sconosciuto o revocato | `401`, codice `125.22` | `401`, codice `125.22` "Wrong Token" |

I codici nell'intervallo `9xxx` sono specifici di smsgw:

| Codice | Stato | Significato |
|---|---|---|
| `9001` | `422` | Il destinatario di `/otp` non è un numero italiano |
| `9002` | `413` | Corpo della richiesta più grande di 2 MiB |

## Stati dei messaggi

smsgw usa gli stessi valori di `state` di openapi.com. Ecco quando un messaggio entra in ciascuno stato:

| Stato | Significato in smsgw |
|---|---|
| `NEW` | Accettato e messo in coda; non ancora confermato dalla chiavetta |
| `PENDING` | La chiavetta ha confermato che tutte le parti sono state consegnate alla rete; `sentAt` è valorizzato |
| `DELIVERED` | Sono arrivate le conferme di consegna per tutte le parti; `deliveredAt` è valorizzato |
| `UNDELIVERABLE` | La rete ha rifiutato il messaggio, una conferma di consegna ha segnalato un errore, oppure l'invio si è interrotto 3 volte senza un esito certo |
| `EXPIRED` | Ancora `NEW` o `PENDING` 48 ore dopo la creazione |
| `REJECTED` | Rifiutato dal gateway: il testo non sta in 255 parti |

`DELIVERED` richiede le conferme di consegna, che vengono richieste per impostazione predefinita (`SMSGW_DELIVERY_REPORTS=1`). Se sono disattivate o la chiavetta non le supporta, un messaggio inviato resta `PENDING` e diventa `EXPIRED` dopo 48 ore. Un messaggio già `EXPIRED` resta tale anche se in seguito arriva una conferma di consegna.

Un messaggio inviato con `options.dryRun` impostato a `true` viene validato e restituito con stato `NEW`, ma non viene salvato e non compare in `GET /messages`, come su openapi.com.

## Messaggi ricevuti

smsgw riceve anche gli SMS sulla propria SIM. Si tratta di un'estensione senza equivalente su openapi.com:

- `GET /received-messages` e `GET /received-messages/{id}`, con la stessa struttura di risposta, la stessa paginazione `skip`/`limit` e gli stessi codici di errore di `GET /messages`.
- Una callback facoltativa, configurata sul gateway con `SMSGW_RECEIVE_URL`, riceve ogni messaggio nella forma `{"data": <received message>}`.

Se prevedi di tornare a openapi.com, tieni separato il codice che legge i messaggi ricevuti: lì non avrà una controparte. Vedi [Ricezione degli SMS](ricezione.md).

## Migrare un'applicazione

Da openapi.com a smsgw:

1. Crea un token per l'applicazione sul gateway, per esempio `smsgw token add myapp`. Il token viene mostrato una sola volta.
2. Sostituisci l'URL di base, per esempio `https://sms.openapi.com` con `https://gateway.example.com`, e il token in `Authorization: Bearer <your-token>`.
3. Sostituisci l'alias in `sender` con il nome di una SIM o con il numero della SIM senza `+39`, oppure rimuovi `sender` per usare la SIM collegata.
4. Verifica che ogni destinatario sia un numero di cellulare italiano (`+39`). Le chiamate a `/ES-messages` e `/WW-messages` restituiscono `404`.
5. Rimuovi le chiamate a `/senders`: restituiscono `404`.
6. Se ti affidi alle callback sullo stato di consegna, interroga invece `GET /messages/{id}`.
7. Non fare affidamento su `price` e `totalPrice`: valgono sempre `0`.
8. Gestisci `401` con corpo JSON per i token mancanti, `413` (codice `9002`) per i corpi troppo grandi, e richiedi al massimo 1000 elementi per pagina.
9. Fai una prova con `"options": {"dryRun": true}` per verificare la richiesta senza inviare un SMS.

Da smsgw di nuovo a openapi.com:

1. Registra un alias mittente e fallo approvare, e imposta sempre `sender`: openapi.com lo richiede.
2. Sostituisci l'URL di base e il token.
3. Rimuovi o sostituisci il codice che usa `/received-messages`.

## Vedi anche

- [Riferimento API](api.md)
- [Configurazione](configurazione.md)
- [Ricezione degli SMS](ricezione.md)
- [Installazione](installazione.md)
