# smsgw — self-hosted SMS gateway for USB modems

[![CI](https://github.com/gaep90/sms-gateway/actions/workflows/ci.yml/badge.svg)](https://github.com/gaep90/sms-gateway/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB.svg)
![Docker](https://img.shields.io/badge/docker-ready-2496ED.svg)

**English** · [Italiano](README.it.md)

Send and receive SMS from your own SIM card through a USB modem, with a REST API that is
compatible with [openapi.com SMS v2](https://console.openapi.com/apis/sms/documentation).
Your applications keep the same code: switch between openapi.com and your own gateway by
changing only the base URL and the token.

```mermaid
flowchart LR
    App["Your application"] -- "REST API + token" --> GW["smsgw"]
    GW -- "AT commands" --> Modem["USB modem + SIM"]
    Modem <--> Net(("Mobile network"))
    GW -- "webhook: SMS received" --> Hook["Your endpoint"]
```

## Features

- **Send SMS and OTP codes** from your SIM: long messages split automatically (GSM-7 or UCS-2),
  OTP codes queued ahead of other messages.
- **Drop-in API** compatible with openapi.com SMS v2 (`POST /IT-messages`, `POST /otp`,
  `GET /messages`), same request and response format, same error codes.
- **Receive SMS**: read them with `GET /received-messages` or get them pushed to your webhook,
  with multipart messages joined.
- **Delivery reports** from the network: each message moves to `DELIVERED` or `UNDELIVERABLE`.
- **One token per application**: each token sees only its own messages; tokens are stored hashed.
- **Interactive API reference** at `/docs` (Swagger UI) on your gateway.
- **Small footprint**: one Python process and a SQLite file; runs on a Raspberry Pi.
- **Try it without hardware**: a built-in modem simulator answers like a real modem.

## Quick start (no hardware needed)

With [Docker](https://docs.docker.com/get-docker/), start the gateway with a simulated modem:

```sh
git clone https://github.com/gaep90/sms-gateway.git && cd sms-gateway
docker compose -f compose.demo.yaml up -d
docker compose -f compose.demo.yaml exec smsgw smsgw token add demo   # prints your token
```

Send a message and read it back:

```sh
TOKEN=<the token printed above>
curl -s http://127.0.0.1:8080/IT-messages \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"recipient": "+393331234567", "message": "Hello from smsgw"}'
curl -s http://127.0.0.1:8080/messages -H "Authorization: Bearer $TOKEN"
```

Then open <http://127.0.0.1:8080/docs> to explore the API.

## Installation

| Method | Best for | Guide |
|---|---|---|
| Docker Compose | Any Linux host with Docker | [Docker with a real modem](docs/installation.md#docker-with-a-real-modem) |
| systemd service | Debian, Ubuntu, Raspberry Pi OS | [Linux with systemd](docs/installation.md#linux-with-systemd) |
| pip | Evaluation on Windows, macOS or Linux | [Manual install](docs/installation.md#manual-install-with-pip) |
| Remote modem | Modem plugged into another machine | [Modem on another machine](docs/installation.md#modem-on-another-machine) |

Before you start, check the [hardware guide](docs/hardware.md): which modems work and how to
prepare the host.

## API at a glance

| Method | Path | Description |
|---|---|---|
| `POST` | `/IT-messages` | Send an SMS to an Italian mobile number |
| `POST` | `/otp` | Generate an OTP code and send it by SMS |
| `GET` | `/messages` | List the messages sent with your token |
| `GET` | `/messages/{id}` | One sent message, with its delivery state |
| `GET` | `/received-messages` | List the SMS received by the gateway |
| `GET` | `/received-messages/{id}` | One received SMS |

Every request needs `Authorization: Bearer <token>`. Full reference with examples:
[API guide](docs/api.md), or `/docs` on your gateway.

## Documentation

- [Installation](docs/installation.md): Docker, systemd, pip, remote modem
- [Hardware](docs/hardware.md): supported modems, host preparation, troubleshooting
- [Configuration](docs/configuration.md): environment variables, command line, tokens, exposing the API securely, backups
- [API guide](docs/api.md): endpoints, examples, message states, error codes
- [Receiving SMS](docs/receiving.md): inbox, multipart messages, webhook
- [Compatibility with openapi.com](docs/compatibility.md): what is the same and what differs
- [Postman collection](tools/postman/smsgw.postman_collection.json)

## Limitations

- Italian mobile numbers (`+39`) only.
- One modem at a time.
- `/ES-messages`, `/WW-messages`, `/senders` and delivery-status callbacks are not implemented.

## Security

Keep the gateway on a private network or behind a reverse proxy with TLS: see
[Exposing the API securely](docs/configuration.md#exposing-the-api-securely). To report a vulnerability, see
[SECURITY.md](SECURITY.md).

## License

[MIT](LICENSE) © Gaetano Palma.

smsgw is an independent project, not affiliated with or endorsed by openapi.com. It implements
the public interface of the openapi.com SMS v2 API; the API description served at
`/openapi.json` is derived from openapi.com's OpenAPI file, licensed under the
[Apache License 2.0](src/smsgw/static/LICENSE-APACHE-2.0).
