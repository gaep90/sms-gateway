# Receiving SMS

**English** · [Italiano](it/ricezione.md)

The gateway receives the SMS sent to the number of its SIM card. Received messages are stored in the database, exposed through `GET /received-messages` and, if you configure a webhook, pushed to your application as they arrive. Receiving is an extension of the gateway: openapi.com SMS v2 has no equivalent endpoint.

## How it works

1. The modem stores each incoming SMS in the SIM memory and notifies the gateway with a `+CMTI` notification.
2. The gateway reads the SIM memory when the modem is opened, on every `+CMTI` notification and, in any case, every 60 seconds. The periodic read catches messages whose notification was lost.
3. Each message is saved in the database first and deleted from the SIM only after it has been saved. If the deletion fails, the message is read again at the next scan and recognised as already saved, so it is never stored twice.
4. Multipart messages are joined (see below) and the complete message becomes visible in the API and, if configured, is sent to the webhook.

Messages already on the SIM when the gateway starts, including those received before the first installation, are imported in the same way. If the modem delivers a message directly instead of storing it on the SIM, the gateway saves it as well.

The gateway works with one modem and one SIM at a time.

## Multipart messages

A long SMS arrives as several parts. The gateway groups the parts by sender, by the concatenation reference set by the sender's phone and by the declared number of parts, and joins them in order when all of them have arrived. Because phones reuse references, parts whose network timestamps are more than 10 minutes apart are treated as different messages. A part delivered twice by the network is counted once.

If a part never arrives, the message is exposed 24 hours after the gateway saved its first part, with the text of the parts that did arrive, joined in order. Nothing marks the gap in the text.

| Field | Meaning for multipart messages |
|---|---|
| `messageCount` | Number of parts declared by the sender, also when some parts are missing |
| `message` | Text of all received parts, joined |
| `encoding` | Encoding of the parts; `UCS-2` if the parts use different encodings |
| `receivedAt` | Network timestamp of part 1, or of the lowest-numbered part that arrived |

The API does not report how many parts were actually received. An incomplete message is logged with a warning that lists the missing part numbers.

## Reading received SMS

Use `GET /received-messages` for the list, most recent first, and `GET /received-messages/{id}` for a single message. Both require a token, like the other API endpoints. Received messages are visible to every token: unlike `GET /messages`, which shows each token only the messages it sent, there is no per-token filtering.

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
      "recipient": "Office",
      "message": "Confirmed for tomorrow at 10.",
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

| Field | Description |
|---|---|
| `id` | Unique ID of the received message, 24 hexadecimal characters |
| `sender` | Phone number of the sender as digits without `+` (for example `393331234567`), or the name of an alphanumeric sender |
| `recipient` | The SIM that received the message: its name, otherwise its number without `+39`; `null` if unknown |
| `message` | Text of the message, with all parts joined |
| `encoding` | `GSM-7`, `UCS-2` or `8-bit` (binary data, returned as Latin-1 text of the bytes) |
| `messageCount` | Number of parts declared by the sender |
| `receivedAt` | Network timestamp of the first part, in UTC, format `YYYY-MM-DD HH:MM:SS +00:00`. If the network timestamp cannot be read, the time the gateway saved the part |

The list is ordered by the time the gateway made each message available, newest first. Pagination uses `skip` (default `0`) and `limit` (default `100`, maximum `1000`). An empty page returns `404` with code `1010`; a malformed ID returns `400` with code `1011`; an unknown ID returns `404` with code `1012`. See [API reference](api.md) for the full details.

## Webhook callback

Set `SMSGW_RECEIVE_URL` and the gateway sends every received message to your application as soon as it is available.

| Variable | Default | Description |
|---|---|---|
| `SMSGW_RECEIVE_URL` | empty | URL called for every received SMS. Empty: no callback |
| `SMSGW_RECEIVE_HEADERS` | empty | Extra HTTP headers, as a JSON object of strings |
| `SMSGW_RECEIVE_RETRY` | `3` | Number of new attempts after a failed one, from `0` to `5` |

Example, in the environment file of the service:

```sh
SMSGW_RECEIVE_URL=https://app.example.com/sms/inbound
SMSGW_RECEIVE_HEADERS='{"Authorization": "Bearer <webhook-secret>"}'
SMSGW_RECEIVE_RETRY=3
```

See [Configuration](configuration.md) for where to set these variables in a systemd or Docker installation.

### Request

For each message the gateway sends a `POST` to `SMSGW_RECEIVE_URL` with a UTF-8 JSON body `{"data": <received message>}`. The message object is the same one returned by `GET /received-messages/{id}`:

```http
POST /sms/inbound HTTP/1.1
Host: app.example.com
Content-Type: application/json
User-Agent: smsgw/<version>
Authorization: Bearer <webhook-secret>

{"data": {"id": "6762a1f0c3b8e4a9d2f1b0c7", "sender": "393331234567", "recipient": "Office", "message": "Confirmed for tomorrow at 10.", "encoding": "GSM-7", "messageCount": 1, "receivedAt": "2026-12-15 09:30:12 +00:00"}}
```

The headers in `SMSGW_RECEIVE_HEADERS` are added to `Content-Type` and `User-Agent`, and override them if they use the same name.

### Success, failure and retries

- Any `2xx` response is a success. The response body is ignored.
- Any other status, a network or TLS error, or no complete response within 30 seconds is a failure. The 30 seconds cover the whole attempt, name resolution included.
- Redirects are not followed: a `3xx` response is a failure. Configure the final URL.

After a failure the gateway tries again, up to `SMSGW_RECEIVE_RETRY` times, waiting longer each time:

| Attempt | Sent |
|---|---|
| 1 | As soon as the message is available |
| 2 | 30 s after the first failure |
| 3 | 60 s after the second failure |
| 4 | 120 s after the third failure |
| 5 | 240 s after the fourth failure |
| 6 | 480 s after the fifth failure |

With the default `SMSGW_RECEIVE_RETRY=3` there are at most four attempts. When the last one fails the gateway stops trying for that message; the message stays available through `GET /received-messages`.

Callbacks are sent one at a time, oldest first. A message waiting for its next attempt does not hold back newer messages.

### Delivery guarantees

- **At least once.** If an attempt times out or the gateway stops while a request is in flight, your application may have processed the message without the gateway knowing it. The same message can then arrive more than once. Deduplicate by `id`.
- **Survives restarts.** The state of each callback is kept in the database. Pending callbacks, including scheduled retries, resume when the gateway starts again.
- **Only while configured.** Messages received while `SMSGW_RECEIVE_URL` is empty are not sent later when you set it: read them through the API. Callbacks still pending when you clear the variable wait until it is set again.

Answer quickly with `2xx` and process the message afterwards, so slow processing does not cause timeouts and duplicates.

### URL rules

The gateway refuses to start if `SMSGW_RECEIVE_URL` is not valid:

- the scheme must be `http://` or `https://`, with a host name;
- only printable ASCII characters, no spaces: percent-encode anything else;
- no credentials in the URL (`https://user:password@host/...`). Put them in `SMSGW_RECEIVE_HEADERS`, for example an `Authorization` header;
- the port, if present, must be valid.

`SMSGW_RECEIVE_HEADERS` must be a JSON object whose keys and values are all strings. In a systemd environment file or a Docker Compose `.env` file, wrap the value in single quotes. Use `https://` whenever the webhook crosses a network you do not control: the message text and your headers travel in the request.

## Unreadable messages

A message that the gateway cannot decode is not lost and does not block the SIM:

- It is saved in the `received_quarantine` table of the database, with the raw PDU, the reason and the time.
- A message read from the SIM is deleted from the SIM only when a second read finds the same content: the first read leaves it in place, so a message that was only garbled during one read is decoded normally at the next scan. A message delivered directly by the modem, not stored on the SIM, is quarantined immediately.
- Quarantined messages do not appear in the API and are not sent to the webhook. A warning is logged when a message is quarantined.

A message whose length does not match the length announced by the modem is left on the SIM and logged once: in that case the gateway cannot be sure which SIM slot the data belongs to, and deleting it could remove a different message. It is read again at the next scan.

To inspect the quarantine on a systemd installation:

```sh
sudo -u smsgw sqlite3 -readonly /var/lib/smsgw/smsgw.db \
  "SELECT id, source, reason, stored_at, pdu FROM received_quarantine ORDER BY id"
```

With Docker Compose, the image has no `sqlite3` tool; use Python instead:

```sh
docker compose exec smsgw python -c "import sqlite3; c = sqlite3.connect('file:/data/smsgw.db?mode=ro', uri=True); [print(*r, sep=' | ') for r in c.execute('SELECT id, source, reason, stored_at, pdu FROM received_quarantine ORDER BY id')]"
```

`source` is `SIM` for messages read from the SIM memory and `CMT` for messages delivered directly by the modem.

The same approach shows callbacks that did not succeed:

```sql
SELECT id, callback_state, callback_attempts, callback_next_at, callback_error
FROM received_messages
WHERE callback_state IN ('PENDING', 'FAILED');
```

and messages exposed with missing parts:

```sql
SELECT id, sender, message_count, parts_received
FROM received_messages
WHERE parts_received < message_count;
```

## Delivery reports for sent messages

The modem also receives delivery reports for the messages you send. With `SMSGW_DELIVERY_REPORTS=1` (the default) the gateway asks the network for a report for every part it sends:

- when every part is reported delivered, the message becomes `DELIVERED` and `deliveredAt` is set;
- when a part is reported as permanently undeliverable, the message becomes `UNDELIVERABLE`;
- a temporary error keeps the message `PENDING` while the network retries.

Reports are applied whether the modem forwards them directly or stores them on the SIM. With `SMSGW_DELIVERY_REPORTS=0`, or with a modem that cannot provide reports, sent messages stay `PENDING` until they become `EXPIRED` 48 hours after creation. The gateway does not send delivery-status callbacks: read the status with `GET /messages/{id}` (see [API reference](api.md)).

## See also

- [API reference](api.md)
- [Configuration](configuration.md)
- [Installation](installation.md)
- [Supported hardware](hardware.md)
- [Compatibility with openapi.com](compatibility.md)
