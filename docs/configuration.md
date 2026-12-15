# Configuration and operations

**English** · [Italiano](it/configurazione.md)

This page covers everything you set or run after installation: environment variables, the `smsgw` command, tokens, SIMs, secure exposure, backups, logs and unreadable received SMS.

## Environment variables

smsgw reads its whole configuration from environment variables when it starts.

| Variable | Default | Description |
|---|---|---|
| `SMSGW_DB` | `data/smsgw.db` | Path of the SQLite database. A relative path is resolved from the current working directory. The folder is created if missing. |
| `SMSGW_HOST` | `127.0.0.1` | Address the HTTP service listens on. |
| `SMSGW_PORT` | `8080` | Port the HTTP service listens on. |
| `SMSGW_MODEM` | empty | Serial port of the modem: `/dev/serial/by-id/...`, `/dev/ttyACM0`, `/dev/ttyUSB0`, `COM3`, or `socket://127.0.0.1:7001` for the simulator. Empty: no modem, the API accepts messages and keeps them queued. |
| `SMSGW_MODEM_BAUD` | `115200` | Serial port speed. |
| `SMSGW_DELIVERY_REPORTS` | `1` | `1` asks the network for delivery reports, so messages move to `DELIVERED` or `UNDELIVERABLE`. `0` does not ask: sent messages stay `PENDING` until they expire after 48 hours. |
| `SMSGW_RECEIVE_URL` | empty | URL called with `POST` for every received SMS, body `{"data": <message>}`. Must start with `http://` or `https://`, contain only printable ASCII without spaces, and contain no credentials (`user:password@`). Empty: no callback. |
| `SMSGW_RECEIVE_HEADERS` | empty | Extra headers for the callback, as a JSON object of strings, for example `{"Authorization": "Bearer <secret>"}`. |
| `SMSGW_RECEIVE_RETRY` | `3` | Retries when the callback does not answer with a 2xx status, from `0` to `5`. Waits start at 30 seconds and double each time, up to one hour. |
| `SMSGW_DOCS` | `1` | `0` disables `/docs` and `/openapi.json`. |
| `SMSGW_OTP_TEXT` | empty | Text of the SMS sent by `POST /otp`, with `{code}` exactly once where the code goes, up to 300 characters, for example `Your verification code is: {code}`. Empty: `Il tuo codice di verifica è: {code}`, the text openapi.com sends to Italian numbers. |

Boolean variables (`SMSGW_DELIVERY_REPORTS`, `SMSGW_DOCS`) are off with `0`, `false`, `no` or `off`, and on with any other value.

smsgw refuses to start, and every `smsgw` command fails, if `SMSGW_RECEIVE_URL`, `SMSGW_RECEIVE_HEADERS` or `SMSGW_RECEIVE_RETRY` is invalid, or if `SMSGW_PORT` or `SMSGW_MODEM_BAUD` is not a number. The errors for `SMSGW_RECEIVE_URL` and `SMSGW_RECEIVE_HEADERS` do not repeat the value, because it may contain a secret.

Each callback attempt has a 30-second limit. Redirects are not followed: a 3xx answer counts as a failure. Pending callbacks survive a restart. Delivery is at least once, so your endpoint may occasionally receive the same SMS twice. See [Receiving SMS](receiving.md).

### Where to set them

**systemd** (installation with `deploy/install.sh`): edit `/etc/smsgw/smsgw.env`, owned by `root:smsgw` with mode `640`, then restart the service.

```sh
sudo nano /etc/smsgw/smsgw.env
sudo systemctl restart smsgw
```

Put JSON values between single quotes:

```ini
SMSGW_RECEIVE_URL=https://app.example.com/sms/inbound
SMSGW_RECEIVE_HEADERS='{"Authorization": "Bearer <secret>"}'
```

**Docker Compose**: `compose.yaml` reads these variables from a `.env` file next to it:

| Variable in `.env` | Effect |
|---|---|
| `SMSGW_DEVICE` | Host path of the modem AT port, mapped to `/dev/modem` in the container. Required. |
| `SMSGW_DEVICE_GID` | Numeric group of the AT port on the host, given to the container so it can open the port. Default `20` (`dialout` on Debian, Ubuntu and Raspberry Pi OS). Find it with `stat -c %g <port>`. |
| `SMSGW_DELIVERY_REPORTS` | As above. |
| `SMSGW_RECEIVE_URL` | As above. |
| `SMSGW_RECEIVE_HEADERS` | As above. |
| `SMSGW_RECEIVE_RETRY` | As above. |
| `SMSGW_OTP_TEXT` | As above. |

```ini
SMSGW_DEVICE=/dev/serial/by-id/usb-<vendor>_<model>-if01-port0
SMSGW_RECEIVE_URL=https://app.example.com/sms/inbound
SMSGW_RECEIVE_HEADERS='{"Authorization": "Bearer <secret>"}'
```

The image already sets `SMSGW_DB=/data/smsgw.db`, `SMSGW_HOST=0.0.0.0` and `SMSGW_PORT=8080`, and `compose.yaml` sets `SMSGW_MODEM=/dev/modem`. Do not change the port inside the container, because the health check calls `127.0.0.1:8080`; change the published port instead. To set any other variable, such as `SMSGW_DOCS`, create a `compose.override.yaml`, which Docker Compose merges automatically:

```yaml
services:
  smsgw:
    environment:
      SMSGW_DOCS: "0"
```

Apply changes with `docker compose up -d`.

**Shell**: set the variables for a single command.

```sh
SMSGW_DB=/srv/smsgw/smsgw.db SMSGW_MODEM=/dev/ttyACM0 smsgw serve
```

## Command line reference

Every command reads `SMSGW_DB` to find the database, so run it with the same value the service uses. Command output and log messages are in English.

| Command | Purpose |
|---|---|
| `smsgw db init` | Create the database, or upgrade it to the current schema. |
| `smsgw token add NAME` | Create a token and print it once. |
| `smsgw token list` | List tokens with creation date and status. |
| `smsgw token revoke NAME` | Revoke an active token. |
| `smsgw sim list` | List the SIMs the service has seen. |
| `smsgw sim name SIM NAME` | Give a SIM a name usable in `sender`. |
| `smsgw sim number SIM NUMBER` | Set the phone number of a SIM. |
| `smsgw serve` | Start the HTTP service, and the modem worker if `SMSGW_MODEM` is set. |
| `smsgw simulator [--host HOST] [--port PORT]` | Start a simulated modem over TCP. |

`smsgw --help` and `smsgw <command> --help` show the same information.

### Running commands against an installation

With the systemd installation, run commands as the `smsgw` user with the service database. An alias saves typing:

```sh
alias smsgw='sudo -u smsgw SMSGW_DB=/var/lib/smsgw/smsgw.db /opt/smsgw/venv/bin/smsgw'
smsgw token list
```

With Docker Compose, run them inside the container:

```sh
docker compose exec smsgw smsgw token list
```

### db init

```sh
smsgw db init
```

Creates the database if it does not exist and applies any pending schema upgrade. It never deletes data. The systemd service runs it before every start, and `smsgw serve` also upgrades the schema at startup, so you rarely need it by hand.

### token add, list, revoke

```sh
smsgw token add myapp
smsgw token list
smsgw token revoke myapp
```

`token add` prints the token on standard output and a reminder on standard error. A name has 1 to 64 characters: letters, digits, dot, hyphen and underscore. `token revoke` takes effect on the next request. A revoked name stays in the database and cannot be reused.

### sim list, name, number

```sh
smsgw sim list
smsgw sim name 6650f1c2a8e4b7d9c0123456 Office
smsgw sim number 6650f1c2a8e4b7d9c0123456 3331234567
```

`sim list` prints, for each SIM, its id, name, number, IMSI, ICCID, the IMEI of the modem it was last seen in, and when it was last seen or changed. A SIM appears only after the service has seen it in the modem.

In `sim name` and `sim number`, `SIM` is the id, the IMSI or the ICCID shown by `sim list`. See [SIMs and senders](#sims-and-senders) for the rules.

### serve

```sh
smsgw serve
```

Starts the HTTP API on `SMSGW_HOST:SMSGW_PORT`. With `SMSGW_MODEM` set, it also opens the modem, sends queued messages, applies delivery reports and reads received SMS. Without it, messages are accepted and stay queued. If the modem disappears, smsgw reopens it with increasing waits of up to 30 seconds.

### simulator

```sh
smsgw simulator --port 7001
```

Starts a simulated modem that answers like a real one, so you can try the full flow without hardware. Defaults: `--host 127.0.0.1`, `--port 7001`. In a second terminal:

```sh
SMSGW_MODEM=socket://127.0.0.1:7001 smsgw serve
```

`compose.demo.yaml` runs the same setup with Docker.

## Tokens

Every API request needs `Authorization: Bearer <your-token>`.

- Create one token per application. The token name is the `username` field of the messages it sends.
- Each token sees only the messages it sent, in `GET /messages` and `GET /messages/{id}`.
- Received SMS (`GET /received-messages`) are visible to every token.
- The database stores only the SHA-256 hash of each token. The token is shown once, when you create it: if you lose it, revoke it and create a new one with a different name. The new name will not see the messages sent with the old one.

## SIMs and senders

When the service opens the modem, it registers the SIM by its IMSI, so the same SIM keeps its id and settings in any modem. smsgw uses one modem at a time.

The SIM number is read from the SIM when available and saved if it is an Italian mobile number not used by another SIM. Many SIMs do not store their number: set it with `smsgw sim number`. A number set by hand is never overwritten.

| Setting | Rules |
|---|---|
| Name (`sim name`) | 3 to 11 characters, no leading or trailing spaces, unique across SIMs. |
| Number (`sim number`) | Italian mobile number without `+39`, for example `3331234567`, unique across SIMs. |

Changes take effect on the next message, without a restart.

The `sender` field of a send request chooses the SIM:

| `sender` | Result |
|---|---|
| Omitted or empty | The message leaves from the SIM in the modem. `sender` in the response becomes that SIM's name, or its number without `+39` if it has no name. If no SIM is ready, it is filled in when the message is sent. |
| A SIM name (exact, case-sensitive) | The message leaves from that SIM. |
| A SIM number without `+39`, for example `3331234567` | The message leaves from that SIM. If a name equals another SIM's number, the name wins. |
| Anything else | `422` with error code `2065`. |

A message addressed to a SIM that is not in the modem stays queued until that SIM is connected, and expires after 48 hours. See [API reference](api.md).

## Exposing the API securely

smsgw serves plain HTTP and listens on `127.0.0.1:8080` by default; Docker Compose publishes it on `127.0.0.1:8080` only. Tokens travel in every request, so never expose plain HTTP to the internet or to an untrusted network. Choose one of these options.

### Tailscale serve

Publishes the service over HTTPS to devices in your tailnet only. In the Tailscale admin console, under DNS, enable MagicDNS and HTTPS Certificates. Then, on the gateway:

```sh
sudo tailscale serve --bg 8080
tailscale serve status
```

Clients use the `https://<machine>.<tailnet>.ts.net` address shown by `tailscale serve status`. Do not use `tailscale funnel`, which publishes to the internet.

### Reverse proxy with TLS

Run the proxy on the same host and keep smsgw on `127.0.0.1`.

Caddy (`/etc/caddy/Caddyfile`), with automatic certificates:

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

smsgw accepts request bodies of up to 2 MiB; `client_max_body_size 2m` lets nginx pass them through.

### Public documentation pages

`/docs` (Swagger UI) and `/openapi.json` answer without a token. They describe the API but expose no data. To turn them off, set `SMSGW_DOCS=0` and restart.

## Data and backups

All state lives in one SQLite file: tokens (hashes), SIMs, sent messages, received SMS and pending callbacks.

| Installation | Database |
|---|---|
| systemd (`deploy/install.sh`) | `/var/lib/smsgw/smsgw.db` |
| Docker Compose (`compose.yaml`) | `/data/smsgw.db` in the `smsgw-data` volume |
| Demo (`compose.demo.yaml`) | `/data/smsgw.db` in the `demo-data` volume |
| Manual | `SMSGW_DB`, default `data/smsgw.db` in the working directory |

Docker Compose prefixes volume names with the project name; `docker volume ls` shows the full name.

The database runs in WAL mode, so `smsgw.db-wal` and `smsgw.db-shm` sit next to it while the service is running. Do not copy `smsgw.db` alone while the service runs: use SQLite's online backup, which is safe with the service running.

systemd installation (`sqlite3` is installed by `deploy/install.sh`):

```sh
sudo -u smsgw sqlite3 /var/lib/smsgw/smsgw.db ".backup /var/lib/smsgw/backup.db"
sudo mv /var/lib/smsgw/backup.db /path/to/backups/smsgw-$(date +%F).db
```

Docker Compose (the image has no `sqlite3` command, so Python does the same):

```sh
docker compose exec smsgw python -c "import sqlite3; s = sqlite3.connect('/data/smsgw.db'); d = sqlite3.connect('/data/backup.db'); s.backup(d); d.close()"
docker compose cp smsgw:/data/backup.db ./smsgw-$(date +%F).db
docker compose exec smsgw rm /data/backup.db
```

To restore, stop the service, replace `smsgw.db` with the backup, delete any leftover `smsgw.db-wal` and `smsgw.db-shm`, make sure the file belongs to the `smsgw` user, and start the service again.

Backups contain phone numbers and message texts: store them with the same care as the gateway itself.

## Logs

smsgw writes to standard error: HTTP requests, modem state, messages sent, delivery reports, received SMS and callback results. Logs include the sender numbers of received SMS and the raw PDU of unreadable ones, so restrict access to them.

```sh
journalctl -u smsgw -f            # systemd
docker compose logs -f smsgw      # Docker Compose
```

## Unreadable received SMS

If the modem returns a received SMS that smsgw cannot decode, smsgw stores the raw PDU in the `received_quarantine` table and removes it from the SIM, so a few malformed messages cannot fill the SIM memory. An SMS read from SIM memory is removed only when a second read finds the same PDU, so a message misread once is not lost. These messages are not visible through the API.

| Column | Content |
|---|---|
| `id` | Row number. |
| `sim_id` | SIM that received it (see `smsgw sim list`). |
| `pdu` | Raw PDU, in hexadecimal. |
| `source` | `SIM` (read from SIM memory) or `CMT` (delivered directly by the modem). |
| `reason` | Why it could not be decoded. |
| `stored_at` | When it was stored. |

Inspect the table with `sqlite3`:

```sh
sudo -u smsgw sqlite3 -header -column /var/lib/smsgw/smsgw.db \
  "SELECT id, sim_id, source, reason, stored_at, pdu FROM received_quarantine ORDER BY id;"
```

With Docker Compose:

```sh
docker compose exec smsgw python -c "import sqlite3; [print(*r, sep=' | ') for r in sqlite3.connect('/data/smsgw.db').execute('SELECT id, sim_id, source, reason, stored_at, pdu FROM received_quarantine ORDER BY id')]"
```

You can decode a PDU with any SMS PDU decoder. smsgw never reads this table back: delete rows once you have reviewed them.

## See also

- [Installation](installation.md)
- [API reference](api.md)
- [Receiving SMS](receiving.md)
- [Supported hardware](hardware.md)
- [Compatibility with openapi.com](compatibility.md)
