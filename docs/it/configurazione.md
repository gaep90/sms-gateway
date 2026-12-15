# Configurazione e gestione

[English](../configuration.md) · **Italiano**

Questa pagina raccoglie tutto ciò che si imposta o si esegue dopo l'installazione: variabili d'ambiente, il comando `smsgw`, token, SIM, esposizione sicura, backup, log e SMS ricevuti illeggibili.

## Variabili d'ambiente

smsgw legge tutta la configurazione dalle variabili d'ambiente all'avvio.

| Variabile | Predefinito | Descrizione |
|---|---|---|
| `SMSGW_DB` | `data/smsgw.db` | Percorso del database SQLite. Un percorso relativo è risolto a partire dalla directory di lavoro corrente. La cartella viene creata se non esiste. |
| `SMSGW_HOST` | `127.0.0.1` | Indirizzo su cui il servizio HTTP resta in ascolto. |
| `SMSGW_PORT` | `8080` | Porta su cui il servizio HTTP resta in ascolto. |
| `SMSGW_MODEM` | vuoto | Porta seriale del modem: `/dev/serial/by-id/...`, `/dev/ttyACM0`, `/dev/ttyUSB0`, `COM3`, oppure `socket://127.0.0.1:7001` per il simulatore. Se vuota non c'è modem: l'API accetta i messaggi e li tiene in coda. |
| `SMSGW_MODEM_BAUD` | `115200` | Velocità della porta seriale. |
| `SMSGW_DELIVERY_REPORTS` | `1` | `1` chiede alla rete le conferme di consegna, così i messaggi passano a `DELIVERED` o `UNDELIVERABLE`. `0` non le chiede: i messaggi inviati restano `PENDING` finché non scadono dopo 48 ore. |
| `SMSGW_RECEIVE_URL` | vuoto | URL chiamato con `POST` per ogni SMS ricevuto, con corpo `{"data": <message>}`. Deve iniziare con `http://` o `https://`, contenere solo caratteri ASCII stampabili senza spazi e nessuna credenziale (`user:password@`). Se vuoto, nessun callback. |
| `SMSGW_RECEIVE_HEADERS` | vuoto | Header aggiuntivi per il callback, come oggetto JSON di stringhe, ad esempio `{"Authorization": "Bearer <secret>"}`. |
| `SMSGW_RECEIVE_RETRY` | `3` | Tentativi ripetuti quando il callback non risponde con uno stato 2xx, da `0` a `5`. Le attese partono da 30 secondi e raddoppiano ogni volta, fino a un massimo di un'ora. |
| `SMSGW_DOCS` | `1` | `0` disattiva `/docs` e `/openapi.json`. |
| `SMSGW_OTP_TEXT` | vuota | Testo dell'SMS inviato da `POST /otp`, con `{code}` una sola volta al posto del codice, al massimo 300 caratteri, per esempio `Your verification code is: {code}`. Vuota: `Il tuo codice di verifica è: {code}`, il testo che openapi.com invia ai numeri italiani. |

Le variabili booleane (`SMSGW_DELIVERY_REPORTS`, `SMSGW_DOCS`) sono disattivate con `0`, `false`, `no` o `off`, e attive con qualsiasi altro valore.

smsgw non si avvia, e ogni comando `smsgw` fallisce, se `SMSGW_RECEIVE_URL`, `SMSGW_RECEIVE_HEADERS` o `SMSGW_RECEIVE_RETRY` non sono validi, oppure se `SMSGW_PORT` o `SMSGW_MODEM_BAUD` non sono numeri. Gli errori relativi a `SMSGW_RECEIVE_URL` e `SMSGW_RECEIVE_HEADERS` non riportano il valore, perché potrebbe contenere un segreto.

Ogni tentativo di callback ha un limite di 30 secondi. I redirect non vengono seguiti: una risposta 3xx conta come fallimento. I callback in sospeso sopravvivono a un riavvio. La consegna è di tipo "almeno una volta", quindi il tuo endpoint può ricevere occasionalmente lo stesso SMS due volte. Vedi [Ricezione degli SMS](ricezione.md).

### Dove impostarle

**systemd** (installazione con `deploy/install.sh`): modifica `/etc/smsgw/smsgw.env`, di proprietà `root:smsgw` con permessi `640`, poi riavvia il servizio.

```sh
sudo nano /etc/smsgw/smsgw.env
sudo systemctl restart smsgw
```

Racchiudi i valori JSON tra apici singoli:

```ini
SMSGW_RECEIVE_URL=https://app.example.com/sms/inbound
SMSGW_RECEIVE_HEADERS='{"Authorization": "Bearer <secret>"}'
```

**Docker Compose**: `compose.yaml` legge queste variabili da un file `.env` posto nella stessa cartella:

| Variabile in `.env` | Effetto |
|---|---|
| `SMSGW_DEVICE` | Percorso sull'host della porta AT del modem, mappato su `/dev/modem` nel container. Obbligatoria. |
| `SMSGW_DEVICE_GID` | Gruppo numerico della porta AT sull'host, assegnato al container perché possa aprirla. Predefinito `20` (`dialout` su Debian, Ubuntu e Raspberry Pi OS). Si ricava con `stat -c %g <porta>`. |
| `SMSGW_DELIVERY_REPORTS` | Come sopra. |
| `SMSGW_RECEIVE_URL` | Come sopra. |
| `SMSGW_RECEIVE_HEADERS` | Come sopra. |
| `SMSGW_RECEIVE_RETRY` | Come sopra. |
| `SMSGW_OTP_TEXT` | Come sopra. |

```ini
SMSGW_DEVICE=/dev/serial/by-id/usb-<vendor>_<model>-if01-port0
SMSGW_RECEIVE_URL=https://app.example.com/sms/inbound
SMSGW_RECEIVE_HEADERS='{"Authorization": "Bearer <secret>"}'
```

L'immagine imposta già `SMSGW_DB=/data/smsgw.db`, `SMSGW_HOST=0.0.0.0` e `SMSGW_PORT=8080`, e `compose.yaml` imposta `SMSGW_MODEM=/dev/modem`. Non cambiare la porta all'interno del container, perché l'health check chiama `127.0.0.1:8080`: cambia invece la porta pubblicata. Per impostare qualsiasi altra variabile, come `SMSGW_DOCS`, crea un file `compose.override.yaml`, che Docker Compose unisce automaticamente:

```yaml
services:
  smsgw:
    environment:
      SMSGW_DOCS: "0"
```

Applica le modifiche con `docker compose up -d`.

**Shell**: imposta le variabili per un singolo comando.

```sh
SMSGW_DB=/srv/smsgw/smsgw.db SMSGW_MODEM=/dev/ttyACM0 smsgw serve
```

## Riferimento della riga di comando

Ogni comando legge `SMSGW_DB` per trovare il database, quindi eseguilo con lo stesso valore usato dal servizio. L'output dei comandi e i messaggi di log sono in inglese.

| Comando | Scopo |
|---|---|
| `smsgw db init` | Crea il database, o lo aggiorna allo schema corrente. |
| `smsgw token add NAME` | Crea un token e lo stampa una sola volta. |
| `smsgw token list` | Elenca i token con data di creazione e stato. |
| `smsgw token revoke NAME` | Revoca un token attivo. |
| `smsgw sim list` | Elenca le SIM che il servizio ha rilevato. |
| `smsgw sim name SIM NAME` | Assegna a una SIM un nome utilizzabile in `sender`. |
| `smsgw sim number SIM NUMBER` | Imposta il numero di telefono di una SIM. |
| `smsgw serve` | Avvia il servizio HTTP e, se `SMSGW_MODEM` è impostata, il worker del modem. |
| `smsgw simulator [--host HOST] [--port PORT]` | Avvia un modem simulato via TCP. |

`smsgw --help` e `smsgw <command> --help` mostrano le stesse informazioni.

### Eseguire i comandi su un'installazione

Con l'installazione systemd, esegui i comandi come utente `smsgw` e con il database del servizio. Un alias evita di riscrivere tutto ogni volta:

```sh
alias smsgw='sudo -u smsgw SMSGW_DB=/var/lib/smsgw/smsgw.db /opt/smsgw/venv/bin/smsgw'
smsgw token list
```

Con Docker Compose, eseguili all'interno del container:

```sh
docker compose exec smsgw smsgw token list
```

### db init

```sh
smsgw db init
```

Crea il database se non esiste e applica gli eventuali aggiornamenti di schema in sospeso. Non cancella mai dati. Il servizio systemd lo esegue prima di ogni avvio, e anche `smsgw serve` aggiorna lo schema all'avvio, quindi raramente serve lanciarlo a mano.

### token add, list, revoke

```sh
smsgw token add myapp
smsgw token list
smsgw token revoke myapp
```

`token add` stampa il token sullo standard output e un promemoria sullo standard error. Un nome ha da 1 a 64 caratteri: lettere, cifre, punto, trattino e underscore. `token revoke` ha effetto dalla richiesta successiva. Un nome revocato resta nel database e non può essere riutilizzato.

### sim list, name, number

```sh
smsgw sim list
smsgw sim name 6650f1c2a8e4b7d9c0123456 Ufficio
smsgw sim number 6650f1c2a8e4b7d9c0123456 3331234567
```

`sim list` mostra, per ogni SIM, id, nome, numero, IMSI, ICCID, l'IMEI del modem in cui è stata vista per ultima e quando è stata vista o modificata l'ultima volta. Una SIM compare solo dopo che il servizio l'ha rilevata nel modem.

In `sim name` e `sim number`, `SIM` è l'id, l'IMSI o l'ICCID mostrato da `sim list`. Le regole sono descritte in [SIM e mittenti](#sim-e-mittenti).

### serve

```sh
smsgw serve
```

Avvia l'API HTTP su `SMSGW_HOST:SMSGW_PORT`. Con `SMSGW_MODEM` impostata, apre anche il modem, invia i messaggi in coda, applica le conferme di consegna e legge gli SMS ricevuti. Senza, i messaggi vengono accettati e restano in coda. Se il modem scompare, smsgw lo riapre con attese crescenti fino a 30 secondi.

### simulator

```sh
smsgw simulator --port 7001
```

Avvia un modem simulato che risponde come uno reale, così puoi provare l'intero flusso senza hardware. Valori predefiniti: `--host 127.0.0.1`, `--port 7001`. In un secondo terminale:

```sh
SMSGW_MODEM=socket://127.0.0.1:7001 smsgw serve
```

`compose.demo.yaml` esegue la stessa configurazione con Docker.

## Token

Ogni richiesta all'API richiede `Authorization: Bearer <your-token>`.

- Crea un token per ogni applicazione. Il nome del token è il campo `username` dei messaggi che invia.
- Ogni token vede solo i messaggi che ha inviato, in `GET /messages` e `GET /messages/{id}`.
- Gli SMS ricevuti (`GET /received-messages`) sono visibili a tutti i token.
- Il database conserva solo l'hash SHA-256 di ogni token. Il token viene mostrato una sola volta, al momento della creazione: se lo perdi, revocalo e creane uno nuovo con un nome diverso. Il nuovo nome non vedrà i messaggi inviati con quello vecchio.

## SIM e mittenti

Quando il servizio apre il modem, registra la SIM tramite il suo IMSI, così la stessa SIM mantiene id e impostazioni in qualsiasi modem. smsgw usa un solo modem alla volta.

Il numero della SIM viene letto dalla SIM quando disponibile, e salvato se è un numero mobile italiano non già usato da un'altra SIM. Molte SIM non memorizzano il proprio numero: in quel caso impostalo con `smsgw sim number`. Un numero impostato a mano non viene mai sovrascritto.

| Impostazione | Regole |
|---|---|
| Nome (`sim name`) | Da 3 a 11 caratteri, senza spazi iniziali o finali, univoco tra le SIM. |
| Numero (`sim number`) | Numero mobile italiano senza `+39`, ad esempio `3331234567`, univoco tra le SIM. |

Le modifiche hanno effetto dal messaggio successivo, senza riavvio.

Il campo `sender` di una richiesta di invio sceglie la SIM:

| `sender` | Risultato |
|---|---|
| Omesso o vuoto | Il messaggio parte dalla SIM presente nel modem. Nella risposta `sender` diventa il nome di quella SIM, oppure il suo numero senza `+39` se non ha un nome. Se nessuna SIM è pronta, viene valorizzato al momento dell'invio. |
| Il nome di una SIM (esatto, distingue maiuscole e minuscole) | Il messaggio parte da quella SIM. |
| Il numero di una SIM senza `+39`, ad esempio `3331234567` | Il messaggio parte da quella SIM. Se un nome coincide con il numero di un'altra SIM, prevale il nome. |
| Qualsiasi altro valore | `422` con codice di errore `2065`. |

Un messaggio destinato a una SIM che non è nel modem resta in coda finché quella SIM non viene collegata, e scade dopo 48 ore. Vedi [Riferimento API](api.md).

## Esporre l'API in sicurezza

smsgw serve HTTP in chiaro e per impostazione predefinita resta in ascolto su `127.0.0.1:8080`; Docker Compose lo pubblica solo su `127.0.0.1:8080`. I token viaggiano in ogni richiesta, quindi non esporre mai HTTP in chiaro su internet o su una rete non fidata. Scegli una di queste opzioni.

### Tailscale serve

Pubblica il servizio in HTTPS solo verso i dispositivi della tua tailnet. Nella console di amministrazione di Tailscale, alla voce DNS, attiva MagicDNS e HTTPS Certificates. Poi, sul gateway:

```sh
sudo tailscale serve --bg 8080
tailscale serve status
```

I client usano l'indirizzo `https://<machine>.<tailnet>.ts.net` mostrato da `tailscale serve status`. Non usare `tailscale funnel`, che pubblica su internet.

### Reverse proxy con TLS

Esegui il proxy sullo stesso host e lascia smsgw su `127.0.0.1`.

Caddy (`/etc/caddy/Caddyfile`), con certificati automatici:

```caddyfile
gateway.example.com {
    reverse_proxy 127.0.0.1:8080
}
```

nginx:

```nginx
server {
    listen 80;
    server_name gateway.example.com;
    return 301 https://$host$request_uri;
}

server {
    listen 443 ssl;
    server_name gateway.example.com;

    ssl_certificate     /etc/letsencrypt/live/gateway.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/gateway.example.com/privkey.pem;

    client_max_body_size 2m;

    location / {
        proxy_pass http://127.0.0.1:8080;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

smsgw accetta corpi di richiesta fino a 2 MiB; `client_max_body_size 2m` permette a nginx di inoltrarli.

### Pagine di documentazione pubbliche

`/docs` (Swagger UI) e `/openapi.json` rispondono senza token. Descrivono l'API ma non espongono dati. Per disattivarle, imposta `SMSGW_DOCS=0` e riavvia.

## Dati e backup

Tutto lo stato risiede in un unico file SQLite: token (hash), SIM, messaggi inviati, SMS ricevuti e callback in sospeso.

| Installazione | Database |
|---|---|
| systemd (`deploy/install.sh`) | `/var/lib/smsgw/smsgw.db` |
| Docker Compose (`compose.yaml`) | `/data/smsgw.db` nel volume `smsgw-data` |
| Demo (`compose.demo.yaml`) | `/data/smsgw.db` nel volume `demo-data` |
| Manuale | `SMSGW_DB`, predefinito `data/smsgw.db` nella directory di lavoro |

Docker Compose antepone ai nomi dei volumi il nome del progetto; `docker volume ls` mostra il nome completo.

Il database lavora in modalità WAL, quindi mentre il servizio è in esecuzione accanto al file ci sono anche `smsgw.db-wal` e `smsgw.db-shm`. Non copiare il solo `smsgw.db` con il servizio attivo: usa il backup online di SQLite, che è sicuro anche con il servizio in esecuzione.

Installazione systemd (`sqlite3` è installato da `deploy/install.sh`):

```sh
sudo -u smsgw sqlite3 /var/lib/smsgw/smsgw.db ".backup /var/lib/smsgw/backup.db"
sudo mv /var/lib/smsgw/backup.db /path/to/backups/smsgw-$(date +%F).db
```

Docker Compose (l'immagine non include il comando `sqlite3`, quindi se ne occupa Python):

```sh
docker compose exec smsgw python -c "import sqlite3; s = sqlite3.connect('/data/smsgw.db'); d = sqlite3.connect('/data/backup.db'); s.backup(d); d.close()"
docker compose cp smsgw:/data/backup.db ./smsgw-$(date +%F).db
docker compose exec smsgw rm /data/backup.db
```

Per il ripristino, ferma il servizio, sostituisci `smsgw.db` con il backup, cancella eventuali `smsgw.db-wal` e `smsgw.db-shm` rimasti, verifica che il file appartenga all'utente `smsgw` e riavvia il servizio.

I backup contengono numeri di telefono e testi dei messaggi: custodiscili con la stessa cura riservata al gateway.

## Log

smsgw scrive sullo standard error: richieste HTTP, stato del modem, messaggi inviati, conferme di consegna, SMS ricevuti ed esito dei callback. I log includono i numeri dei mittenti degli SMS ricevuti e il PDU grezzo di quelli illeggibili, quindi limitane l'accesso.

```sh
journalctl -u smsgw -f            # systemd
docker compose logs -f smsgw      # Docker Compose
```

## SMS ricevuti illeggibili

Se il modem restituisce un SMS ricevuto che smsgw non riesce a decodificare, smsgw salva il PDU grezzo nella tabella `received_quarantine` e lo rimuove dalla SIM, così pochi messaggi malformati non possono riempire la memoria della SIM. Un SMS letto dalla memoria della SIM viene rimosso solo quando una seconda lettura trova lo stesso PDU, così un messaggio letto male una volta non va perso. Questi messaggi non sono visibili tramite l'API.

| Colonna | Contenuto |
|---|---|
| `id` | Numero di riga. |
| `sim_id` | SIM che lo ha ricevuto (vedi `smsgw sim list`). |
| `pdu` | PDU grezzo, in esadecimale. |
| `source` | `SIM` (letto dalla memoria della SIM) o `CMT` (consegnato direttamente dal modem). |
| `reason` | Motivo per cui non è stato possibile decodificarlo. |
| `stored_at` | Quando è stato salvato. |

Consulta la tabella con `sqlite3`:

```sh
sudo -u smsgw sqlite3 -header -column /var/lib/smsgw/smsgw.db \
  "SELECT id, sim_id, source, reason, stored_at, pdu FROM received_quarantine ORDER BY id;"
```

Con Docker Compose:

```sh
docker compose exec smsgw python -c "import sqlite3; [print(*r, sep=' | ') for r in sqlite3.connect('/data/smsgw.db').execute('SELECT id, sim_id, source, reason, stored_at, pdu FROM received_quarantine ORDER BY id')]"
```

Puoi decodificare un PDU con un qualsiasi decoder di PDU SMS. smsgw non rilegge mai questa tabella: cancella le righe dopo averle esaminate.

## Vedi anche

- [Installazione](installazione.md)
- [Riferimento API](api.md)
- [Ricezione degli SMS](ricezione.md)
- [Hardware supportato](hardware.md)
- [Compatibilità con openapi.com](compatibilita.md)
