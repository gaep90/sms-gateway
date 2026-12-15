# smsgw — gateway SMS self-hosted per chiavette USB

[![CI](https://github.com/gaep90/sms-gateway/actions/workflows/ci.yml/badge.svg)](https://github.com/gaep90/sms-gateway/actions/workflows/ci.yml)
[![Licenza: MIT](https://img.shields.io/badge/licenza-MIT-blue.svg)](LICENSE)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB.svg)
![Docker](https://img.shields.io/badge/docker-pronto-2496ED.svg)

[English](README.md) · **Italiano**

Invia e ricevi SMS dalla tua SIM attraverso una chiavetta USB, con un'API REST compatibile
con [openapi.com SMS v2](https://console.openapi.com/apis/sms/documentation). I tuoi
programmi non cambiano: per passare da openapi.com al tuo gateway, e viceversa, basta
cambiare l'indirizzo e il token.

```mermaid
flowchart LR
    App["Il tuo programma"] -- "API REST + token" --> GW["smsgw"]
    GW -- "comandi AT" --> Modem["Chiavetta USB + SIM"]
    Modem <--> Net(("Rete mobile"))
    GW -- "webhook: SMS ricevuto" --> Hook["Il tuo endpoint"]
```

## Funzionalità

- **Invio di SMS e codici OTP** dalla tua SIM: i testi lunghi si dividono da soli in più
  parti (GSM-7 o UCS-2), gli OTP passano davanti agli altri messaggi in coda.
- **API intercambiabile** con openapi.com SMS v2 (`POST /IT-messages`, `POST /otp`,
  `GET /messages`): stesso formato di richieste e risposte, stessi codici di errore.
- **Ricezione degli SMS**: si leggono con `GET /received-messages` o arrivano al tuo webhook,
  con i messaggi in più parti già ricomposti.
- **Rapporti di consegna** dalla rete: ogni messaggio passa a `DELIVERED` o `UNDELIVERABLE`.
- **Un token per programma**: ogni token vede solo i propri messaggi; i token si salvano
  solo come hash.
- **Documentazione interattiva dell'API** su `/docs` (Swagger UI) del tuo gateway.
- **Leggero**: un solo processo Python e un file SQLite; gira su un Raspberry Pi.
- **Si prova senza hardware**: una chiavetta simulata risponde come una vera.

## Avvio rapido (senza hardware)

Con [Docker](https://docs.docker.com/get-docker/), avvia il gateway con una chiavetta simulata:

```sh
git clone https://github.com/gaep90/sms-gateway.git && cd sms-gateway
docker compose -f compose.demo.yaml up -d
docker compose -f compose.demo.yaml exec smsgw smsgw token add demo   # stampa il token
```

Invia un messaggio e rileggilo:

```sh
TOKEN=<il token stampato sopra>
curl -s http://127.0.0.1:8080/IT-messages \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"recipient": "+393331234567", "message": "Ciao da smsgw"}'
curl -s http://127.0.0.1:8080/messages -H "Authorization: Bearer $TOKEN"
```

Poi apri <http://127.0.0.1:8080/docs> per esplorare l'API.

## Installazione

| Metodo | Adatto a | Guida |
|---|---|---|
| Docker Compose | Qualunque Linux con Docker | [Docker con una chiavetta vera](docs/it/installazione.md#docker-con-una-chiavetta-reale) |
| Servizio systemd | Debian, Ubuntu, Raspberry Pi OS | [Linux con systemd](docs/it/installazione.md#linux-con-systemd) |
| pip | Prove su Windows, macOS o Linux | [Installazione manuale](docs/it/installazione.md#installazione-manuale-con-pip) |
| Chiavetta remota | Chiavetta collegata a un'altra macchina | [Chiavetta su un'altra macchina](docs/it/installazione.md#chiavetta-collegata-a-un-altro-computer) |

Prima di cominciare leggi la [guida all'hardware](docs/it/hardware.md): quali chiavette
funzionano e come preparare la macchina.

## L'API in breve

| Metodo | Percorso | Descrizione |
|---|---|---|
| `POST` | `/IT-messages` | Invia un SMS a un cellulare italiano |
| `POST` | `/otp` | Genera un codice OTP e lo invia via SMS |
| `GET` | `/messages` | Elenco dei messaggi inviati con il tuo token |
| `GET` | `/messages/{id}` | Un messaggio inviato, con il suo stato di consegna |
| `GET` | `/received-messages` | Elenco degli SMS ricevuti dal gateway |
| `GET` | `/received-messages/{id}` | Un SMS ricevuto |

Ogni richiesta richiede `Authorization: Bearer <token>`. Riferimento completo con esempi:
[guida all'API](docs/it/api.md), oppure `/docs` sul tuo gateway.

## Documentazione

- [Installazione](docs/it/installazione.md): Docker, systemd, pip, chiavetta remota
- [Hardware](docs/it/hardware.md): chiavette supportate, preparazione della macchina, risoluzione dei problemi
- [Configurazione](docs/it/configurazione.md): variabili d'ambiente, riga di comando, token, esposizione sicura dell'API, backup
- [Guida all'API](docs/it/api.md): endpoint, esempi, stati dei messaggi, codici di errore
- [Ricezione degli SMS](docs/it/ricezione.md): messaggi ricevuti, messaggi in più parti, webhook
- [Compatibilità con openapi.com](docs/it/compatibilita.md): cosa è uguale e cosa cambia
- [Collezione Postman](tools/postman/smsgw.postman_collection.json)

## Limiti

- Solo cellulari italiani (`+39`).
- Una chiavetta alla volta.
- `/ES-messages`, `/WW-messages`, `/senders` e le callback di stato degli invii non sono implementati.

## Sicurezza

Tieni il gateway su una rete privata o dietro un reverse proxy con TLS: vedi
[Esporre l'API in modo sicuro](docs/it/configurazione.md#esporre-lapi-in-sicurezza). Per segnalare una vulnerabilità
vedi [SECURITY.md](SECURITY.md).

## Licenza

[MIT](LICENSE) © Gaetano Palma.

smsgw è un progetto indipendente, non affiliato a openapi.com né da essa approvato. Implementa
l'interfaccia pubblica dell'API SMS v2 di openapi.com; la descrizione dell'API servita su
`/openapi.json` deriva dal file OpenAPI di openapi.com, con licenza
[Apache 2.0](src/smsgw/static/LICENSE-APACHE-2.0).
