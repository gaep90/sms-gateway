# Hardware

[English](../hardware.md) · **Italiano**

smsgw comunica con una chiavetta USB attraverso la sua porta seriale per i comandi AT. Questa pagina descrive l'hardware necessario, le chiavette provate, la preparazione dell'host e la diagnosi dei problemi della chiavetta o della SIM.

## Cosa serve

| Componente | Requisiti |
|---|---|
| Chiavetta USB | Una chiavetta USB 3G/4G che esponga una porta seriale per i comandi AT e gestisca gli SMS in modalità PDU (`AT+CMGF=0`). Per gli SMS in arrivo e i rapporti di consegna deve supportare anche le notifiche `AT+CNMI`. |
| SIM | Servizio SMS attivo (e credito, se ricaricabile). Richiesta del PIN disattivata (vedi sotto). |
| Host | Linux (Raspberry Pi compreso) o Windows, con una porta USB libera. Su Raspberry Pi, un buon alimentatore o un hub USB alimentato. |

smsgw gestisce **una sola chiavetta alla volta**: `SMSGW_MODEM` contiene una sola porta. Vedi [Configurazione](configurazione.md).

### PIN della SIM

smsgw non inserisce il PIN. All'avvio invia `AT+CPIN?` e prosegue solo se la risposta è `+CPIN: READY`. Se la SIM chiede il PIN o il PUK, la chiavetta viene segnalata come non disponibile e smsgw riprova periodicamente (vedi [Risoluzione dei problemi](#risoluzione-dei-problemi)).

Disattiva la richiesta del PIN prima di usare la SIM: inseriscila in un telefono e disattiva il blocco SIM dalle impostazioni di sicurezza. In alternativa, da un terminale sulla porta AT della chiavetta (vedi [Provare la porta](#provare-la-porta)), sostituendo `<pin>` con il PIN attuale:

```text
AT+CLCK="SC",0,"<pin>"
```

### SMS già presenti sulla SIM

smsgw memorizza gli SMS in arrivo sulla SIM e li cancella dalla SIM dopo averli salvati nel proprio database. Quando apre la chiavetta importa anche gli SMS ricevuti già presenti sulla SIM o nella memoria interna della chiavetta, e poi li cancella. Non usare una SIM con messaggi che vuoi conservare. Vedi [Ricezione degli SMS](ricezione.md).

### Numero della SIM

Molte SIM non memorizzano il proprio numero di telefono (`AT+CNUM` non restituisce nulla). In questo caso impostalo con `smsgw sim number`, come descritto in [Configurazione](configurazione.md).

## Chiavette provate

| | ZTE K3806-Z | Huawei K3806 |
|---|---|---|
| Marchio | Vodafone | Vodafone |
| ID USB in modalità CD-ROM | `19d2:1013` | `12d1:14ad` |
| ID USB in modalità modem | `19d2:1015` | `12d1:14ae` |
| Porte su Linux | `ttyACM0`, `ttyACM1` | `ttyUSB0`, `ttyUSB1` |
| Driver del kernel | `cdc_acm` | `option` |
| Firmware | `EAGLE_R1.5.3.8_C` | `31.116.30.00.11` |
| Invio con smsgw | Funziona: messaggi singoli e in più parti, GSM-7 e UCS-2 (emoji comprese) | Non verificato (invio verificato con altro software) |
| Rapporti di consegna | Funzionano (`DELIVERED` pochi secondi dopo l'invio) | Non verificato |
| Ricezione con smsgw | Funziona, anche con messaggi in più parti e mittenti alfanumerici | Non verificato |
| OTP | Funziona | Non verificato |

Note:

- Entrambe le chiavette, appena collegate, si presentano come CD-ROM e vanno passate in modalità modem con `usb_modeswitch` (vedi sotto).
- Entrambe rispondono ai comandi AT su tutte e due le porte.
- Entrambe si sono registrate in rete in 3G. Con alcune SIM la ZTE si registra in 2G (GSM).
- La ZTE accetta la modalità testo e la modalità PDU, e le notifiche `AT+CNMI`.
- La ZTE non restituisce l'ICCID con `AT+CCID`, quindi `smsgw sim list` mostra `ICCID -` per la sua SIM.
- Per impostazione predefinita la ZTE memorizza gli SMS in arrivo nella propria memoria (`ME`). smsgw la imposta sulla SIM (`AT+CPMS="SM","SM","SM"`) e importa ciò che è rimasto nella memoria della chiavetta.

Altre chiavette con i requisiti indicati sopra dovrebbero funzionare, ma non sono state provate. Se la tua non è in tabella, aggiungi il suo ID USB in modalità modem alla regola udev descritta più avanti.

## Preparare l'host su Linux

Questi passaggi valgono sia per l'installazione nativa sia per Docker: la chiavetta si prepara sempre sull'host. Lo script di installazione `deploy/install.sh` (vedi [Installazione](installazione.md), sezione su Linux con systemd) installa per te `usb-modeswitch`, la regola udev e l'utente di servizio `smsgw`; i comandi qui sotto mostrano cosa fa e come verificarlo.

### 1. Passare la chiavetta in modalità modem

Quasi tutte le chiavette USB compaiono inizialmente come un CD-ROM virtuale che contiene il software Windows del produttore. Il pacchetto `usb-modeswitch` le passa automaticamente in modalità modem quando vengono collegate:

```sh
sudo apt install usb-modeswitch
```

Collega la chiavetta con la SIM inserita, attendi una decina di secondi e controlla il suo ID USB:

```sh
lsusb | grep -i -e 19d2 -e 12d1
```

Per le chiavette provate dovresti vedere l'ID della modalità modem (`19d2:1015` o `12d1:14ae`). Se vedi ancora l'ID del CD-ROM (`19d2:1013` o `12d1:14ad`), scollega la chiavetta, verifica che `usb-modeswitch` sia installato e ricollegala.

### 2. Tenere ModemManager lontano dalla chiavetta

ModemManager, installato di default su molte distribuzioni desktop e su alcune distribuzioni server, apre le porte di qualsiasi modem trovi e invia i propri comandi AT. Questi si mescolano con quelli di smsgw e causano timeout e risposte errate.

La regola `deploy/99-smsgw-modem.rules` imposta `ID_MM_DEVICE_IGNORE=1` sulle chiavette provate in modalità modem (`19d2:1015` e `12d1:14ae`), indicando a ModemManager di ignorarle. Non tocca nessun altro dispositivo. Installala con:

```sh
sudo cp deploy/99-smsgw-modem.rules /etc/udev/rules.d/
sudo udevadm control --reload
sudo udevadm trigger
```

Poi scollega e ricollega la chiavetta. Per una chiavetta diversa aggiungi una riga con il vendor ID e il product ID della modalità modem (ricavati da `lsusb`):

```text
ATTRS{idVendor}=="xxxx", ATTRS{idProduct}=="yyyy", ENV{ID_MM_DEVICE_IGNORE}="1"
```

Per verificare se ModemManager è attivo e se vede ancora la chiavetta:

```sh
systemctl is-active ModemManager   # "inactive" or "unknown": nothing to do
mmcli -L                           # the modem must not be listed
```

Se l'host non usa ModemManager per altro, puoi anche disattivarlo:

```sh
sudo systemctl disable --now ModemManager
```

### 3. Dare a smsgw l'accesso alla porta

Le porte delle chiavette (`/dev/ttyACM*`, `/dev/ttyUSB*`) appartengono al gruppo `dialout`. L'utente che esegue smsgw deve farne parte:

| Come esegui smsgw | Cosa fare |
|---|---|
| Servizio systemd da `deploy/` | Niente: l'utente `smsgw` viene creato nel gruppo `dialout` e la unit imposta `SupplementaryGroups=dialout`. |
| Docker (`compose.yaml`) | Niente su Debian, Ubuntu e Raspberry Pi OS: il container entra nel GID 20 (`dialout`). Altrove imposta `SMSGW_DEVICE_GID` (vedi [Configurazione](configurazione.md)). |
| Il tuo utente | `sudo usermod -aG dialout $USER`, poi esci e rientra nella sessione. |

### 4. Trovare la porta AT

I nomi di porta come `/dev/ttyACM0` possono cambiare quando la chiavetta viene ricollegata o si riavvia. Usa invece il nome stabile in `/dev/serial/by-id/`:

```sh
ls -l /dev/serial/by-id/
```

```text
usb-ZTE_..._...-if00-port0 -> ../../ttyACM0
usb-ZTE_..._...-if01-port0 -> ../../ttyACM1
```

Una chiavetta espone di solito più interfacce, identificate da `-ifNN` nel nome. Solo alcune accettano comandi AT; altre possono servire per la diagnostica o per la connessione dati. Prova ciascuna come indicato sotto e usa una che risponda `OK`. Le due chiavette provate rispondono su entrambe le porte; sulla ZTE K3806-Z usa quella il cui nome termina con `-if01-port0`.

Inserisci il percorso completo `/dev/serial/by-id/...` in `SMSGW_MODEM` (installazione nativa) o in `SMSGW_DEVICE` (Docker). Vedi [Configurazione](configurazione.md).

### Provare la porta

Prima ferma smsgw, se è in esecuzione (`sudo systemctl stop smsgw` o `docker compose stop`): due programmi sulla stessa porta mescolano comandi e risposte.

Con l'ambiente Python di un'installazione nativa (che include `pyserial`), eseguire la prova come utente `smsgw` verifica anche i permessi:

```sh
sudo -u smsgw /opt/smsgw/venv/bin/python - /dev/serial/by-id/<port-name> <<'EOF'
import serial, sys, time
s = serial.Serial(sys.argv[1], 115200, timeout=1)
for cmd in (b"AT", b"AT+CPIN?", b"AT+CREG?", b"AT+CSQ"):
    s.write(cmd + b"\r")
    time.sleep(0.5)
    print(s.read(500))
EOF
```

In alternativa usa un programma terminale come `picocom` (si esce con Ctrl-A Ctrl-X):

```sh
sudo apt install picocom
picocom -b 115200 /dev/serial/by-id/<port-name>
```

Cosa aspettarsi:

| Comando | Risposta corretta | Significato |
|---|---|---|
| `AT` | `OK` | La porta accetta comandi AT. Nessuna risposta: prova un'altra interfaccia. |
| `AT+CPIN?` | `+CPIN: READY` | La SIM è pronta. `SIM PIN` o `SIM PUK`: disattiva il PIN. Un errore: SIM assente o non leggibile. |
| `AT+CREG?` | `+CREG: 0,1` o `+CREG: 0,5` | Registrata sulla rete di casa (`1`) o in roaming (`5`). |
| `AT+CSQ` | `+CSQ: <rssi>,<ber>` | Intensità del segnale `rssi` da 0 a 31; `99` significa sconosciuta o assenza di segnale. |

## Windows

Su Windows la chiavetta compare come una o più porte COM.

1. Installa il driver della chiavetta. Molte chiavette USB lo contengono nel CD-ROM virtuale integrato; altrimenti scaricalo dal sito del produttore. Windows ha bisogno di un driver che esponga l'interfaccia AT come porta COM.
2. Apri Gestione dispositivi ed espandi **Porte (COM e LPT)**. Annota le porte COM che compaiono quando colleghi la chiavetta.
3. Chiudi il software di connessione del produttore, se installato: una porta COM può essere aperta da un solo programma alla volta.
4. Prova ogni porta e imposta `SMSGW_MODEM` su quella che risponde `OK`, ad esempio `COM3`.

Per provare una porta, dall'ambiente Python in cui è installato smsgw:

```powershell
python -c "import serial, sys, time; s = serial.Serial(sys.argv[1], 115200, timeout=1); s.write(b'AT\r'); time.sleep(0.5); print(s.read(200))" COM3
```

Il numero della porta COM può cambiare se colleghi la chiavetta a un'altra porta USB. Se smsgw registra nel log che la porta non si apre, ricontrolla Gestione dispositivi.

## Chiavetta su un'altra macchina

`SMSGW_MODEM` accetta anche un indirizzo `socket://<host>:<port>`. Lo strumento `tools/serial_bridge.py` (richiede solo `pyserial`) espone una porta seriale via TCP, così smsgw può usare una chiavetta collegata a un'altra macchina:

```sh
python3 tools/serial_bridge.py /dev/serial/by-id/<port-name> --port 7010
```

Il bridge non ha autenticazione: chiunque raggiunga la sua porta controlla la chiavetta, compreso l'invio di SMS e la lettura della SIM. Per impostazione predefinita resta in ascolto su `127.0.0.1`; raggiungilo tramite un tunnel SSH, oppure usa `--host` solo con un indirizzo su una rete fidata.

## Raspberry Pi

smsgw è stato provato su un Raspberry Pi 2 Model B (32 bit, 1 GB di RAM) con Raspberry Pi OS Lite basato su Debian 13 "trixie", Python 3.13 e la ZTE K3806-Z collegata direttamente al Pi. I passaggi di installazione sono in [Installazione](installazione.md).

### Alimentazione

Una chiavetta USB assorbe la corrente massima mentre trasmette, e in 2G (GSM) ne assorbe più che in 3G. Se l'alimentazione non regge, la chiavetta può sparire dal bus USB nel mezzo di un invio.

- Usa per il Pi un buon alimentatore, della potenza consigliata per il tuo modello.
- Le porte USB di un Raspberry Pi forniscono una corrente limitata. Su un Pi 2 le quattro porte insieme forniscono 600 mA per impostazione predefinita, oppure 1,2 A con `max_usb_current=1` in `/boot/firmware/config.txt` e un alimentatore da almeno 2 A.
- Nel dubbio, collega la chiavetta tramite un hub USB alimentato.

Dopo aver inviato qualche messaggio, controlla se ci sono stati cali di tensione:

```sh
vcgencmd get_throttled
```

`throttled=0x0` significa nessun problema. Qualsiasi altro valore indica che la tensione di alimentazione è scesa o che il Pi ha ridotto le prestazioni; il bit 0 (`0x1`) indica una sottotensione in corso, il bit 16 (`0x10000`) che si è verificata dall'avvio.

## Risoluzione dei problemi

### Dove leggere i log

| Come esegui smsgw | Comando |
|---|---|
| Servizio systemd | `journalctl -u smsgw -f` |
| Docker | `docker compose logs -f smsgw` |
| `smsgw serve` in un terminale | Standard error del processo |

smsgw scrive i messaggi di log in inglese. Le righe relative alla chiavetta e al worker provengono dai logger `smsgw.modem` e `smsgw.worker`. La tabella elenca i messaggi che è più probabile dover cercare.

| Messaggio di log | Significato |
|---|---|
| `port open: <port>` | La porta seriale è stata aperta. |
| `modem ready: <manufacturer> <model> rev <firmware>, IMEI ..., IMSI ...` | La chiavetta ha risposto e la SIM è pronta. |
| `SMS storage: SIM (previously: ...)` | La memoria degli SMS è stata impostata sulla SIM. |
| `modem registered on the network (+CREG stat 1)` | Registrata in rete: l'invio è abilitato. |
| `modem not registered on the network (+CREG stat N): sending paused` | Non registrata: i messaggi restano in coda. |
| `modem unavailable: <reason>; retrying in N s` | La chiavetta non è utilizzabile; smsgw chiude la porta e riprova dopo N secondi. |
| `message <id> sent in N parts` | Tutte le parti del messaggio sono state accettate dalla rete. |
| `message <id> part N: delivery report TP-ST 0x00 (DELIVERED)` | Ricevuto il rapporto di consegna di una parte. |
| `message <id>: <error>; kept in queue, sending paused for 30 s` | Errore temporaneo: il messaggio resta in coda e gli invii si fermano per 30 secondi. |
| `delivery reports unavailable: messages will stay PENDING until they expire` | I rapporti di consegna sono attivi ma la chiavetta li ha rifiutati. |

### Ripristino automatico

- **Riconnessione.** Se la porta scompare, non si apre o smette di rispondere, smsgw la chiude e riprova dopo 1 secondo, raddoppiando l'attesa a ogni fallimento fino a 30 secondi. Dopo una connessione riuscita l'attesa torna a 1 secondo. Nel frattempo i messaggi in coda restano in coda.
- **Controlli all'avvio.** A ogni connessione smsgw invia `AT` fino a 3 volte, poi `AT+CPIN?`. Se la SIM risponde "occupata" (frequente subito dopo l'accensione), riprova fino a 5 volte, a un secondo di distanza.
- **Registrazione in rete.** smsgw controlla `AT+CREG?` ogni 10 secondi e invia solo mentre la chiavetta è registrata (rete di casa o roaming).
- **Invii interrotti.** Una parte consegnata alla chiavetta senza conferma (ad esempio perché la chiavetta si è disconnessa) potrebbe essere partita. smsgw la invia di nuovo al tentativo successivo, ma conta ogni tentativo interrotto: dopo 3, il messaggio diventa `UNDELIVERABLE` invece di essere reinviato all'infinito. Il destinatario può quindi ricevere lo stesso testo più di una volta.
- **Scadenza.** I messaggi ancora `NEW` o `PENDING` 48 ore dopo l'accettazione diventano `EXPIRED`. Con `SMSGW_MODEM` impostata, questo controllo continua anche mentre la chiavetta è scollegata.

### Chiavetta non rilevata

| Sintomo | Causa e soluzione |
|---|---|
| Nessuna riga `port open` o `modem`; i messaggi restano `NEW` | `SMSGW_MODEM` è vuota. Senza di essa smsgw accetta i messaggi e li mette in coda, ma non li invia mai. Impostala (vedi [Configurazione](configurazione.md)). |
| `modem unavailable: ... could not open port ... No such file or directory` | Percorso errato, oppure la chiavetta è ancora in modalità CD-ROM. Controlla `lsusb` e `ls -l /dev/serial/by-id/`. |
| `modem unavailable: ... Permission denied` | L'utente di smsgw non fa parte del gruppo `dialout`. Con Docker: `SMSGW_DEVICE_GID` non corrisponde al gruppo della porta (`stat -c %g <porta>`). |
| `modem unavailable: ... Access is denied` (Windows) | Un altro programma, spesso il software di connessione del produttore, occupa la porta COM. |
| `modem unavailable: modem does not respond to AT` | La porta non è quella AT, oppure un altro programma la sta usando. Prova le altre interfacce e controlla ModemManager. |
| Con Docker, il container non si avvia | `SMSGW_DEVICE` non è impostata in `.env`, oppure il dispositivo non esiste quando il container parte. |

### Porta occupata da ModemManager

Su Linux due programmi possono aprire contemporaneamente la stessa porta seriale senza errori. Se anche ModemManager usa la chiavetta, smsgw riceve risposte destinate a ModemManager e perde le proprie. Sintomi tipici sono errori ripetuti `no response in time` o `modem does not respond to AT`, seguiti da riconnessioni, su una chiavetta che risponde correttamente quando la provi da sola.

Verifica con `mmcli -L`. Se la chiavetta compare nell'elenco, installa o estendi la regola udev (vedi [Tenere ModemManager lontano dalla chiavetta](#2-tenere-modemmanager-lontano-dalla-chiavetta)), ricollega la chiavetta oppure disattiva ModemManager. Assicurati inoltre che nessun programma terminale (`picocom`, `minicom`, lo script di prova) sia ancora collegato alla porta.

### SIM non pronta o non registrata

| Messaggio di log | Causa e soluzione |
|---|---|
| `SIM not ready: SIM PIN` o `SIM PUK` | La SIM chiede il PIN. Disattivalo (vedi [PIN della SIM](#pin-della-sim)). |
| `SIM missing or unreadable (...)` | SIM mancante, inserita al contrario o difettosa. |
| `IMSI unreadable` | La chiavetta non restituisce l'identità della SIM. Reinserisci la SIM e riavvia. |
| `modem not registered on the network (+CREG stat N)` | La chiavetta non è in rete. `0`: non cerca; `2`: in ricerca; `3`: registrazione negata (SIM non attiva o bloccata); `4`: sconosciuto. |

Se la registrazione non riesce, controlla il segnale con `AT+CSQ`, sposta la chiavetta (una corta prolunga USB aiuta), verifica che la SIM sia attiva e che in quel luogo il tuo operatore offra una tecnologia radio supportata dalla chiavetta (2G, 3G o 4G).

### SMS non ricevuti

- smsgw legge la memoria della SIM quando apre la chiavetta, ogni volta che la chiavetta segnala un nuovo SMS (`+CMTI`) e comunque ogni 60 secondi. Se la chiavetta rifiuta le notifiche, il log mostra `modem rejects +CNMI: no delivery reports, incoming SMS polled periodically` e gli SMS vengono raccolti solo con la lettura ogni 60 secondi.
- Gli SMS ricevuti vengono cancellati dalla SIM dopo il salvataggio: cercali con `GET /received-messages`, non sulla SIM.
- Un messaggio in più parti compare quando sono arrivate tutte le parti. Se dopo 24 ore mancano ancora delle parti, compare con quelle ricevute fino a quel momento e il log mostra `received message ... incomplete: missing parts ...`.
- `reading received SMS failed: ...` significa che la chiavetta ha rifiutato di elencare la propria memoria. `modem rejects SIM storage` significa che ha rifiutato di memorizzare gli SMS sulla SIM; smsgw mantiene la memoria attuale della chiavetta e riprova a ogni lettura.
- `unreadable received SMS (...), quarantined` significa che un messaggio non è stato decodificato. Viene tenuto da parte e rimosso dalla SIM la seconda volta che viene letto invariato.
- `+CMGL: PDU of SMS N does not match the expected length` significa che l'elenco è arrivato alterato, di solito per una notifica arrivata nel mezzo. L'SMS resta sulla SIM e viene riletto più tardi.
- Se i messaggi vengono salvati ma la tua applicazione non riceve notifiche, controlla le impostazioni del callback in [Ricezione degli SMS](ricezione.md).

### Rapporti di consegna mancanti

Senza rapporto di consegna un messaggio resta `PENDING` e diventa `EXPIRED` dopo 48 ore.

- `SMSGW_DELIVERY_REPORTS=0` disattiva i rapporti di consegna: smsgw non li richiede.
- `delivery reports unavailable: messages will stay PENDING until they expire` o `modem rejects delivery reports in +CNMI`: la chiavetta non inoltra i rapporti. Prova un'altra chiavetta.
- `delivery report with no matching part: ...`: è arrivato un rapporto che non corrisponde a nessun messaggio inviato da questa SIM, ad esempio uno inviato prima dell'azzeramento del database.
- Un rapporto con stato da `0x00` a `0x02` segna la parte come consegnata. Uno stato tra `0x20` e `0x3F` è temporaneo: la rete sta ancora tentando e il messaggio resta `PENDING`. Qualsiasi altro stato lo rende `UNDELIVERABLE`.
- Alcuni operatori o reti di destinazione non restituiscono i rapporti. In questo caso dal lato della chiavetta non c'è nulla da fare.

### Disconnessioni della chiavetta

Se il log mostra `modem unavailable` subito dopo un invio, spesso seguito da `previous send interrupted, the part may already have been sent (attempt N of 3)`, la chiavetta si è scollegata dal bus USB durante la trasmissione.

- **Alimentazione.** È la causa più probabile su un Raspberry Pi o su un portatile. Usa un hub USB alimentato e controlla `vcgencmd get_throttled` (vedi [Alimentazione](#alimentazione)).
- **Passthrough USB.** Sono state osservate disconnessioni con la chiavetta collegata a WSL tramite `usbipd`, e non con la stessa chiavetta e la stessa SIM collegate direttamente a un Raspberry Pi. Preferisci un collegamento diretto.
- **Cavo e porta.** Evita prolunghe lunghe o non alimentate e porte con contatti instabili.
- **Docker.** Il dispositivo viene mappato all'avvio del container. Se la chiavetta viene scollegata e ricollegata, esegui `docker compose restart` quando è di nuovo presente.

smsgw si riconnette da solo (vedi [Ripristino automatico](#ripristino-automatico)) e riprende l'invio dalla prima parte non confermata.

## Vedi anche

- [Installazione](installazione.md)
- [Configurazione](configurazione.md)
- [Ricezione degli SMS](ricezione.md)
- [Riferimento dell'API](api.md)
- [Compatibilità con openapi.com](compatibilita.md)
