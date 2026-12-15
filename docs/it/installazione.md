# Installazione

[English](../installation.md) · **Italiano**

smsgw gira come un unico processo: un'API HTTP più un worker che pilota una chiavetta USB. Scegli il metodo più adatto alla tua macchina.

| Metodo | Ideale per | Serve |
|---|---|---|
| [Demo con chiavetta simulata](#prova-senza-hardware) | Valutare l'API, sviluppare un'integrazione | Docker con Compose |
| [Docker con una chiavetta reale](#docker-con-una-chiavetta-reale) | Host Linux che già eseguono container | Linux, Docker con Compose, `usb-modeswitch` sull'host |
| [Linux con systemd](#linux-con-systemd) | Una macchina dedicata con Debian, Ubuntu o Raspberry Pi OS | `apt`, Python 3.11+, `sudo` |
| [Installazione manuale con pip](#installazione-manuale-con-pip) | Altre distribuzioni, Windows, configurazioni personalizzate | Python 3.11+ |
| [Chiavetta collegata a un altro computer](#chiavetta-collegata-a-un-altro-computer) | La chiavetta è collegata a una macchina diversa da quella del gateway | Python 3 e `pyserial` sulla macchina Linux della chiavetta, SSH |

## Requisiti

- **Una chiavetta USB supportata** con una porta per i comandi AT, in grado di inviare SMS in modalità PDU. I modelli provati sono elencati in [Hardware](hardware.md). smsgw usa una sola chiavetta alla volta.
- **Una SIM con il PIN disattivato.** smsgw non inserisce codici PIN: se la SIM non risponde `READY`, la chiavetta non viene usata e i messaggi restano in coda fino alla scadenza, dopo 48 ore. Disattiva il PIN inserendo prima la SIM in un telefono.
- **Python 3.11 o successivo**, oppure **Docker** con il plugin Compose.
- I destinatari devono essere numeri di cellulare italiani (`+39`).

Scarica il codice:

```sh
git clone https://github.com/gaep90/sms-gateway.git
cd sms-gateway
```

## Prova senza hardware

`compose.demo.yaml` avvia due container: una chiavetta simulata, che risponde ai comandi AT come una reale, e il gateway collegato a essa via TCP. Non viene trasmesso nulla.

Avviala (al primo avvio viene costruita l'immagine):

```sh
docker compose -f compose.demo.yaml up -d
```

Crea un token di accesso. Viene mostrato una sola volta, quindi copialo:

```sh
docker compose -f compose.demo.yaml exec smsgw smsgw token add myapp
```

Invia un SMS di prova:

```sh
TOKEN=<your-token>
curl -s -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
     -d '{"recipient": "+393331234567", "message": "Hello from smsgw"}' \
     http://127.0.0.1:8080/IT-messages
```

La risposta contiene l'id del messaggio in `data.id`. Controllane lo stato, che passa a `DELIVERED` entro pochi secondi:

```sh
curl -s -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8080/messages/<id>
```

Apri <http://127.0.0.1:8080/docs> per la documentazione interattiva dell'API. Fai clic su **Authorize** e incolla il token per provare gli endpoint dal browser.

Ferma la demo con `docker compose -f compose.demo.yaml down`. Aggiungi `-v` per eliminare anche il suo volume dati.

## Docker con una chiavetta reale

`compose.yaml` esegue il gateway passando la chiavetta al container come `/dev/modem`. Serve un host Linux: Docker Desktop su Windows e macOS non può passare un dispositivo seriale USB a un container.

### 1. Prepara il sistema host

Molte chiavette USB si presentano inizialmente come unità CD-ROM. `usb-modeswitch` le porta automaticamente in modalità modem e deve girare sull'host:

```sh
sudo apt install usb-modeswitch
```

ModemManager, se installato, apre le porte dei modem e invia i propri comandi AT, interferendo con il gateway. Installa la regola udev che gli indica di ignorare le chiavette supportate:

```sh
sudo cp deploy/99-smsgw-modem.rules /etc/udev/rules.d/
sudo udevadm control --reload
sudo udevadm trigger
```

La regola elenca le chiavette provate tramite il loro ID USB. Per un'altra chiavetta, aggiungi una riga con il suo vendor ID e product ID in modalità modem (li trovi con `lsusb`). Se l'host non ha alcun bisogno di ModemManager, in alternativa puoi disattivarlo: `sudo systemctl disable --now ModemManager`.

### 2. Individua la porta AT

Collega la chiavetta con la SIM e attendi una decina di secondi per il cambio di modalità. Poi elenca le porte con i loro nomi stabili:

```sh
ls -l /dev/serial/by-id/
```

Di solito una chiavetta espone più di una porta. Sulla ZTE K3806-Z la porta AT è quella il cui nome contiene `-if01`. Usa sempre il nome `/dev/serial/by-id/...` invece di `/dev/ttyACM0`: se la chiavetta si resetta può ricomparire come `ttyACM2`, mentre il nome `by-id` resta lo stesso.

Per verificare quale porta risponde, costruisci l'immagine e invia `AT` alla porta candidata:

```sh
docker build -t smsgw:latest .
docker run --rm --entrypoint python \
  --device /dev/serial/by-id/<port-name>:/dev/modem smsgw:latest -c "
import serial, time
s = serial.Serial('/dev/modem', 115200, timeout=1)
s.write(b'AT\r'); time.sleep(0.5); print(s.read(200))"
```

La porta AT stampa `b'AT\r\r\nOK\r\n'` oppure `b'\r\nOK\r\n'`.

### 3. Configura e avvia

Crea un file `.env` nella stessa cartella di `compose.yaml`:

```sh
SMSGW_DEVICE=/dev/serial/by-id/<port-name>
```

`compose.yaml` legge dallo stesso file anche `SMSGW_DELIVERY_REPORTS`, `SMSGW_RECEIVE_URL`, `SMSGW_RECEIVE_HEADERS` e `SMSGW_RECEIVE_RETRY`. Vedi [Configurazione](configurazione.md).

Avvia il gateway e crea un token:

```sh
docker compose up -d
docker compose exec smsgw smsgw token add myapp
docker compose logs -f
```

Come è configurato il container:

| Voce | Valore |
|---|---|
| Indirizzo dell'API | `127.0.0.1:8080` sull'host |
| Dati | Volume con nome `smsgw-data`, montato su `/data` (database `/data/smsgw.db`) |
| Utente del processo | `smsgw` (UID 10001), membro di `dialout` |
| Politica di riavvio | `unless-stopped` |
| Health check | Il servizio HTTP risponde sulla porta 8080 (`docker compose ps` mostra `healthy`) |

Il container entra nel gruppo `dialout` per poter aprire la porta seriale. Sugli host basati su Debian le porte seriali appartengono a `dialout` (GID 20), che corrisponde a quello dell'immagine. Se la tua distribuzione usa un gruppo diverso per le porte seriali (verificalo con `ls -l` sul dispositivo), imposta `group_add` in `compose.yaml` con il GID numerico di quel gruppo.

Docker risolve il link `by-id` quando crea il container. Se la chiavetta ricompare con un nodo di dispositivo diverso, per esempio dopo essere stata scollegata, ricrea il container:

```sh
docker compose up -d --force-recreate
```

Gli altri comandi `smsgw` si eseguono allo stesso modo, per esempio `docker compose exec smsgw smsgw sim list`.

### Aggiornamento

```sh
git pull
docker compose up -d --build
```

Il database resta nel volume e il suo schema viene aggiornato automaticamente all'avvio.

### Backup del database

L'immagine non contiene il programma a riga di comando `sqlite3`; usa il backup online di Python, che è sicuro anche con il gateway in funzione:

```sh
docker compose exec smsgw python -c "
import sqlite3
sqlite3.connect('/data/smsgw.db').backup(sqlite3.connect('/data/backup.db'))"
docker compose cp smsgw:/data/backup.db ./smsgw-backup.db
```

## Linux con systemd

`deploy/install.sh` installa o aggiorna smsgw come servizio systemd su Debian, Ubuntu e Raspberry Pi OS. La distribuzione deve fornire Python 3.11 o successivo (`python3 --version`).

### 1. Individua la porta AT

Collega la chiavetta con la SIM, attendi una decina di secondi e segui [Individua la porta AT](#2-individua-la-porta-at) qui sopra per trovarla sotto `/dev/serial/by-id/`. Per provare una porta senza Docker, esegui le righe Python di quell'esempio con un qualsiasi Python che abbia `pyserial` installato, come utente del gruppo `dialout`, sostituendo `/dev/modem` con il percorso `by-id`.

### 2. Esegui l'installer

Dalla cartella del repository clonato:

```sh
sudo apt update
sudo SMSGW_MODEM=/dev/serial/by-id/<port-name> sh deploy/install.sh
```

Lo script:

1. installa `python3-venv`, `usb-modeswitch` e `sqlite3`;
2. crea l'utente di sistema `smsgw`, membro di `dialout`;
3. copia il codice in `/opt/smsgw/src` e lo installa in un ambiente virtuale in `/opt/smsgw/venv`;
4. installa la regola udev che tiene ModemManager lontano dalla chiavetta;
5. crea `/etc/smsgw/smsgw.env` a partire da `deploy/smsgw.env.example`, con `SMSGW_MODEM` impostato sulla porta indicata (solo se il file non esiste ancora);
6. installa, abilita e riavvia il servizio `smsgw`, e ne mostra lo stato.

Se non indichi `SMSGW_MODEM`, impostalo in seguito in `/etc/smsgw/smsgw.env` ed esegui `sudo systemctl restart smsgw`.

| Voce | Percorso |
|---|---|
| Codice | `/opt/smsgw/src` |
| Ambiente Python | `/opt/smsgw/venv` |
| Configurazione | `/etc/smsgw/smsgw.env` (proprietario `root`, gruppo `smsgw`, permessi 640) |
| Database | `/var/lib/smsgw/smsgw.db` |
| Unit del servizio | `/etc/systemd/system/smsgw.service` |
| Regola udev | `/etc/udev/rules.d/99-smsgw-modem.rules` |

Per impostazione predefinita il servizio è in ascolto su `127.0.0.1:8080`. Il gateway non fornisce HTTPS: per raggiungerlo da altre macchine, pubblicalo dietro un reverse proxy con TLS o tramite una VPN, invece di metterlo in ascolto su un indirizzo pubblico. Vedi [Configurazione](configurazione.md).

### 3. Crea un token

I comandi `smsgw` vanno eseguiti come utente `smsgw` e sul database del servizio. Un alias comodo:

```sh
alias smsgw='sudo -u smsgw SMSGW_DB=/var/lib/smsgw/smsgw.db /opt/smsgw/venv/bin/smsgw'
smsgw token add myapp       # mostrato una sola volta: copialo subito
smsgw sim list
```

### 4. Verifica il servizio

```sh
systemctl status smsgw
journalctl -u smsgw -f
```

Dopo l'avvio il log riporta la SIM trovata e la registrazione della chiavetta sulla rete.

Valida una richiesta senza inviare nulla, con `dryRun`:

```sh
TOKEN=<your-token>
curl -s -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
     -d '{"recipient": "+393331234567", "message": "Test", "options": {"dryRun": true}}' \
     http://127.0.0.1:8080/IT-messages
```

La risposta contiene `"state": "NEW"` e non viene trasmesso nulla. Per inviare un SMS reale togli il campo `options` e usa il tuo numero, tenendo d'occhio il log.

### Aggiornamento

Scarica il nuovo codice ed esegui di nuovo l'installer dalla cartella del repository:

```sh
git pull
sudo sh deploy/install.sh
```

Lo script non tocca mai il database e lascia invariato `/etc/smsgw/smsgw.env` se esiste già. Il servizio esegue `smsgw db init` prima di ogni avvio, quindi lo schema del database viene aggiornato automaticamente.

### Backup del database

Puoi copiare il database anche con il servizio in funzione:

```sh
sudo -u smsgw sqlite3 /var/lib/smsgw/smsgw.db ".backup /var/lib/smsgw/backup.db"
```

## Note sul Raspberry Pi

smsgw è stato installato con `deploy/install.sh` su un Raspberry Pi 2 Model B (32 bit, 1 GB di RAM) con Raspberry Pi OS Lite basato su Debian 13 e una ZTE K3806-Z. Il sistema operativo a 32 bit funziona; le dipendenze si installano da piwheels senza compilazione.

L'alimentazione è l'aspetto più delicato. Le chiavette USB assorbono picchi di corrente durante la trasmissione e le porte USB del Pi erogano poca corrente:

- Sul Pi 2 le quattro porte USB insieme erogano 600 mA, oppure 1,2 A con `max_usb_current=1` in `/boot/firmware/config.txt` e un alimentatore da almeno 2 A.
- Un **hub USB alimentato** è la soluzione più sicura.
- `vcgencmd get_throttled` dovrebbe stampare `throttled=0x0`. Qualsiasi altro valore indica che la tensione di alimentazione è scesa.
- Se la chiavetta si scollega dal bus USB subito dopo un invio, sospetta l'alimentatore. Il log mostra la chiavetta che diventa non disponibile e il gateway ritenta il messaggio (al massimo 3 tentativi interrotti, dopo i quali il messaggio viene marcato `UNDELIVERABLE`).

Subito dopo l'installazione invia un SMS reale di prova, per verificare che la chiavetta resti collegata durante la trasmissione.

## Installazione manuale con pip

Usa questo metodo su qualsiasi sistema operativo per cui nessun altro metodo è adatto, Windows compreso.

### Linux

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install .
export SMSGW_DB=$PWD/data/smsgw.db
export SMSGW_MODEM=/dev/serial/by-id/<port-name>
smsgw db init
smsgw token add myapp
smsgw serve
```

Su Linux il tuo utente deve poter accedere alla porta seriale: `sudo usermod -aG dialout $USER`, poi esci e rientra nella sessione. Le indicazioni su ModemManager in [Prepara il sistema host](#1-prepara-il-sistema-host) valgono anche qui.

### Windows

In PowerShell:

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install .
$env:SMSGW_MODEM = "COM3"
smsgw db init
smsgw token add myapp
smsgw serve
```

Imposta `SMSGW_MODEM` sulla porta COM dell'interfaccia AT della chiavetta, come mostrata in Gestione dispositivi. Windows ha bisogno di un driver che esponga quell'interfaccia come porta COM.

### Note

- `SMSGW_DB` vale per impostazione predefinita `data/smsgw.db`, relativo alla cartella corrente. Imposta un percorso assoluto se avvii smsgw da cartelle diverse.
- Per impostazione predefinita il servizio è in ascolto su `127.0.0.1:8080` (`SMSGW_HOST`, `SMSGW_PORT`).
- Senza `SMSGW_MODEM` l'API funziona e accetta messaggi, che restano in coda finché non viene configurata una chiavetta.
- Per usare la chiavetta simulata, avviala in un terminale e collega il gateway da un altro:

  ```sh
  smsgw simulator --port 7001
  SMSGW_MODEM=socket://127.0.0.1:7001 smsgw serve
  ```

Tutte le variabili sono elencate in [Configurazione](configurazione.md).

## Chiavetta collegata a un altro computer

`tools/serial_bridge.py` espone una porta seriale via TCP, così il gateway può usare una chiavetta collegata a un'altra macchina Linux (o a WSL). Sulla macchina con la chiavetta servono solo Python 3 e `pyserial`:

```sh
python3 tools/serial_bridge.py /dev/serial/by-id/<port-name> --port 7010
```

| Opzione | Predefinito | Significato |
|---|---|---|
| `device` | (obbligatorio) | Porta seriale della chiavetta |
| `--port` | `7010` | Porta TCP su cui restare in ascolto |
| `--host` | `127.0.0.1` | Indirizzo su cui restare in ascolto |
| `--baudrate` | `115200` | Velocità seriale |

Il bridge accetta una connessione alla volta e non prevede autenticazione: chiunque raggiunga la porta controlla la chiavetta, può inviare SMS e leggere la SIM. Per questo è in ascolto solo su `127.0.0.1`. Per usarlo dalla macchina del gateway, apri un tunnel SSH:

```sh
ssh -N -L 7010:127.0.0.1:7010 <user>@<modem-host>
```

Poi collega il gateway al tunnel:

```sh
SMSGW_MODEM=socket://127.0.0.1:7010 smsgw serve
```

Con il servizio systemd, imposta lo stesso valore in `/etc/smsgw/smsgw.env` e riavvialo.

Usa `--host` con un altro indirizzo solo su una rete di cui ti fidi completamente.

### WSL

Su Windows puoi collegare la chiavetta a WSL con [usbipd-win](https://github.com/dorssel/usbipd-win). Da un PowerShell avviato come amministratore:

```powershell
usbipd list
usbipd bind --busid <busid>
usbipd attach --wsl --busid <busid>
```

La chiavetta compare quindi in WSL sotto `/dev/serial/by-id/`. Esegui smsgw dentro WSL, oppure esegui lì il bridge e collegati a esso dal gateway. Le chiavette collegate tramite usbipd si sono scollegate in alcuni casi durante la trasmissione, quindi in produzione preferisci un host Linux nativo.

## Prossimi passi

1. Imposta le conferme di consegna, il webhook per gli SMS ricevuti e le altre opzioni in [Configurazione](configurazione.md).
2. Invia messaggi e leggine lo stato con l'[API](api.md). Nella cartella `tools/postman/` trovi una collection Postman.
3. Raccogli gli SMS in arrivo: [Ricezione degli SMS](ricezione.md).

## Vedi anche

- [Configurazione](configurazione.md)
- [Riferimento dell'API](api.md)
- [Ricezione degli SMS](ricezione.md)
- [Hardware](hardware.md)
- [Compatibilità con openapi.com](compatibilita.md)
