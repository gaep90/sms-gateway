# API guide

**English** · [Italiano](it/api.md)

This page is for developers who integrate an application with smsgw. It describes every endpoint, the response format, the message states and the error codes.

## Overview

smsgw exposes the same REST API as [openapi.com SMS v2](https://console.openapi.com/apis/sms/documentation) (version 1.6.2) for the endpoints it implements, plus two endpoints for received SMS:

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/IT-messages` | Send an SMS to an Italian mobile number |
| `POST` | `/otp` | Generate a one-time code and send it by SMS |
| `GET` | `/messages` | List the messages sent with your token |
| `GET` | `/messages/{id}` | Get one sent message |
| `GET` | `/received-messages` | List received SMS (gateway extension) |
| `GET` | `/received-messages/{id}` | Get one received SMS (gateway extension) |

The base URL is the address of your gateway: `http://127.0.0.1:8080` on the gateway host with the default settings, or something like `https://gateway.example.com` behind a reverse proxy. The examples on this page use `https://gateway.example.com`.

Reference material:

- **Swagger UI** at `/docs` and the **OpenAPI document** at `/openapi.json` on your gateway. Both are served without a token; the operator can turn them off with `SMSGW_DOCS=0` (see [Configuration](configuration.md)).
- A **Postman collection** in [`tools/postman/`](../tools/postman/smsgw.postman_collection.json). Set the `baseUrl`, `token` and `recipient` collection variables before you start.

All request and response bodies are JSON in UTF-8. Dates are UTC strings in the form `2026-12-15 09:30:12 +00:00`. Message ids are 24-character hexadecimal strings.

## Authentication

Every endpoint requires a bearer token:

```http
Authorization: Bearer <your-token>
```

The operator creates tokens on the gateway with `smsgw token add <name>`, for example `smsgw token add myapp`. The token is printed once; the gateway stores only its hash. The token name appears as `username` in the messages you send, and each token sees only its own sent messages. Use one token per application.

The header is checked strictly: the scheme must be written `Bearer`, followed by exactly one space and the token.

| HTTP | Code | Message | When |
|---|---|---|---|
| 401 | `125.18` | `Missing Token` | The header is missing, empty or malformed (for example `bearer` in lowercase) |
| 401 | `125.22` | `Wrong Token` | The token is unknown or has been revoked |

## Response envelope

A successful response wraps the result in `data`:

```json
{
  "data": { "id": "6b21543350aa1460c9632b10", "state": "NEW" },
  "success": true,
  "message": "",
  "error": null
}
```

An error response carries the code twice, in `error` and in `code`, and `data` is `null`:

```json
{
  "success": false,
  "message": "Invalid mobile phone number. Use E.164 format.",
  "error": 2011,
  "code": 2011,
  "data": null
}
```

The code is an application code, not the HTTP status. Some codes are decimal numbers (`125.18`, `125.22`): parse it as a number, not as an integer. The full list is in [Error codes](#error-codes).

## Endpoints

### POST /IT-messages

Queues an SMS for an Italian mobile number.

| Field | Type | Required | Description |
|---|---|---|---|
| `recipient` | string | Yes | Italian mobile number in international format, for example `+393331234567` |
| `message` | string | Yes | Text of the SMS. Long texts are split into parts automatically |
| `sender` | string | No | Name or number of the SIM to send from. If omitted, the gateway uses the SIM in the modem |
| `options.dryRun` | boolean | No | `true` to validate the request without sending anything. Default `false` |
| `options.failOnMultipleMessages` | boolean | No | `true` to reject a text that needs more than one part. Default `false` |
| `callback` | object | No | Accepted for compatibility; see below |

**Recipient.** The number must start with `+` (`++` is also accepted). Spaces and the characters `-`, `(`, `)`, `.` and `/` are ignored, so `+39 333 123 4567` is valid. The number must be an Italian mobile number: `+39` followed by `3` and 8 or 9 more digits. A number without `+` (`3331234567`) is rejected with `2011`, an Italian landline with `2012`, and a number of another country with `2013`. In responses, `recipient` contains digits only, with the prefix and without `+`: `393331234567`.

**Sender.** An SMS sent from a SIM always shows the SIM's phone number to the recipient; a SIM cannot send with an alphanumeric sender. The `sender` field selects the SIM: use the name the operator gave it with `smsgw sim name`, or its number without `+39` (for example `3331234567` for a SIM whose number is `+393331234567`). A value that matches no SIM is rejected with `2065`. A message addressed to a SIM is sent only from that SIM; if that SIM is not in the modem, the message waits in the queue. When `sender` is omitted, the response shows the SIM currently in the modem (`null` if none is known yet), and after sending it shows the SIM that actually sent the message.

**Text, encoding and parts.** The gateway counts characters the same way openapi.com does:

| Encoding | Used when | One part | Each part of a longer message |
|---|---|---|---|
| `GSM-7` | Every character is in the GSM 03.38 alphabet | 160 characters | 153 characters |
| `UCS-2` | The text contains a character outside that alphabet (for example an emoji or `ê`), `\` or a form feed | 70 characters | 67 characters |

In GSM-7 the characters `^ { } [ ] ~ | €` count as two. The response reports the result in `encoding`, `charactersCount` and `messageCount`. A number or `true` in `message` is converted to text; an empty text, or one made only of spaces, is rejected with `2030`.

**Dry run.** With `"options": {"dryRun": true}` the gateway validates the request and returns the message as if it had been queued, with an id, but stores and sends nothing: the message does not appear in `GET /messages`. Only the JSON value `true` enables it. The string `"true"` does not, and the message is sent.

**Callback.** The `callback` object (`url`, `method`, `field`, `headers`, `retry`, `custom`) is validated like openapi.com does and returned in the response, but the gateway never calls it: delivery-status callbacks are not implemented. Poll `GET /messages/{id}` to follow a message. Validation rules: `callback` must be an object (a string is ignored; any other type is rejected with `704`); `url` must be a valid `http://` or `https://` URL (`704`, `706`); `headers`, serialized as JSON, must not exceed 256 bytes (`711`); a negative `retry` is rejected (`740`) and values above 5 are reduced to 5; `method` is `POST` or `JSON` (any other value becomes `JSON`); `field` defaults to `data`.

The checks run in this order: `callback`, `recipient`, `sender`, `message`, `failOnMultipleMessages`. The first failure is returned.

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

`price` and `totalPrice` are always `0` and `blocklisted` is always `false`. `sentAt` and `deliveredAt` are added once the message has been sent or delivered, and `callback` is present only if you sent one.

### POST /otp

Generates a one-time code, queues an SMS with the text `Il tuo codice di verifica è: <code>` (the openapi.com text; change it with [`SMSGW_OTP_TEXT`](configuration.md#environment-variables)) and returns the code in the response, so your application can verify it later.

| Field | Type | Required | Description |
|---|---|---|---|
| `recipient` | string | Yes | Italian mobile number, same format as `/IT-messages` |
| `length` | integer | No | Code length, 4 to 10. Default 5. Out of range: `3010` |
| `alphanumeric` | boolean | No | `true` for a code of `A-Z` and `0-9`; `false` (default) for digits only |
| `cacheSeconds` | integer | No | 0 to 600. Default 0. Values outside the range are clamped without error |
| `antiPumping` | boolean | No | Accepted for compatibility, with no effect; always `false` in the response |
| `options.dryRun` | boolean | No | `true` to generate and return the code without sending it |
| `callback` | object | No | Validated and stored as in `/IT-messages`, never called |

Numeric fields are converted leniently, like openapi.com: `"6"` and `6.7` both mean 6. Codes are generated with a cryptographically secure random generator.

**Code reuse.** When a request has `cacheSeconds` greater than 0, the code is kept for that many seconds. Within that time, every request from the same token to the same recipient that also has `cacheSeconds` greater than 0 gets the same code, whatever its `length` and `alphanumeric`. Dry runs use and fill the cache too. Every request that is not a dry run sends an SMS, even when the code is reused.

**Sending.** The SMS is sent from the SIM in the modem; a `sender` field is ignored. OTP messages go ahead of the other messages waiting in the queue. A recipient outside Italy is rejected with `9001`; an Italian number that is not a valid mobile number with `2012`. The checks run in this order: `length`, `callback`, `recipient`.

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

An OTP message has no `blocklisted` field and its `options` contain only `dryRun`. It keeps this shape, including `otp`, in `GET /messages` and `GET /messages/{id}`.

### GET /messages

Lists the messages sent with your token, newest first. OTP messages are included. Messages sent with other tokens are never shown.

| Query parameter | Default | Description |
|---|---|---|
| `skip` | 0 | Number of messages to skip |
| `limit` | 100 | Messages per page, at most 1000. Higher values are reduced to 1000 |

Values that are not numbers, or are below the minimum (0 for `skip`, 1 for `limit`), fall back to the default without an error. When the page is empty, for example when you have sent nothing yet or `skip` is past the end, the gateway answers `404` with code `1010`. Treat it as an empty list.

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

Each item has the same fields as the `POST /IT-messages` or `POST /otp` response (abridged above).

### GET /messages/{id}

Returns one message sent with your token.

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

The id is case-insensitive. An id that is not 24 hexadecimal characters returns `400` with code `1011`. An unknown id, or the id of a message sent with another token, returns `404` with code `1012`.

### GET /received-messages

Lists the SMS received by the gateway's SIM, newest first. This endpoint is an extension of the gateway and has no equivalent on openapi.com. Received messages are visible to every token. Pagination (`skip`, `limit`), limits and the empty-list answer (`404`, `1010`) work as in `GET /messages`.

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

| Field | Description |
|---|---|
| `id` | Id of the received message |
| `sender` | Who sent it: digits with the country prefix and without `+`, or the name of an alphanumeric sender |
| `recipient` | The SIM that received it, written as in `sender` of the sending endpoints (name, or number without `+39`) |
| `message` | Full text; messages in several parts are joined |
| `encoding` | `GSM-7`, `UCS-2` or `8-bit` |
| `messageCount` | Number of parts |
| `receivedAt` | Time the network received the message (first part); if the network gives no time, the time the gateway stored it |

The gateway can also push every received SMS to your application as it arrives. See [Receiving SMS](receiving.md).

### GET /received-messages/{id}

Returns one received SMS, with the fields above. Errors are the same as `GET /messages/{id}`: `400` with `1011` for a malformed id, `404` with `1012` for an unknown one.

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

## Message states

The `state` field of a sent message takes these values:

| State | Meaning |
|---|---|
| `NEW` | Accepted and waiting in the queue. A message stays `NEW` while no modem is connected, the SIM is not registered on the network, or the modem reports a fault |
| `PENDING` | The modem has handed every part to the network. `sentAt` is set |
| `DELIVERED` | Delivery reports confirm that every part reached the phone. `deliveredAt` is the time of the last report |
| `UNDELIVERABLE` | The network refused the message, a delivery report announced a failure, or sending was interrupted three times |
| `EXPIRED` | The message was still `NEW` or `PENDING` 48 hours after it was created |
| `REJECTED` | The gateway could not build the SMS, for example because the text needs more than 255 parts |

`DELIVERED` requires delivery reports, which the gateway requests by default. If the operator turns them off (`SMSGW_DELIVERY_REPORTS=0`) or the network does not return them, a sent message stays `PENDING` and becomes `EXPIRED` after 48 hours. In that case, a message with `sentAt` set was handed to the network even if its final state is `EXPIRED`.

If sending is interrupted without a clear answer from the modem, the gateway sends the missing part again, so the recipient may occasionally receive a part twice.

## Error codes

| HTTP | Code | Message | Cause |
|---|---|---|---|
| 400 | `1011` | `Wrong id.` | The id in the path is not 24 hexadecimal characters |
| 401 | `125.18` | `Missing Token` | No valid `Authorization: Bearer` header |
| 401 | `125.22` | `Wrong Token` | Unknown or revoked token |
| 404 | `1010` | `No messages found.` | `GET /messages` or `GET /received-messages` returned an empty page |
| 404 | `1012` | `No messages found.` | No message with this id (for sent messages: none sent with your token) |
| 404 | `404` | `Not Found` | Path not implemented, for example `/ES-messages`, `/WW-messages` or `/senders` |
| 405 | `405` | `Method Not Allowed` | Method not supported on this path |
| 413 | `9002` | `Request body too large` | Request body over 2 MiB |
| 415 | `141` | `Invalid JSON body` | Body empty, not valid JSON, not UTF-8, or starting with a byte order mark |
| 422 | `704` | `malformed 'url' parameter, must be a valid url in 'callback'` | `callback` is not an object, or `callback.url` is missing or not a valid URL |
| 422 | `706` | `'url' parameter must start with 'http' or 'https'` | `callback.url` uses another scheme |
| 422 | `711` | `Exceeded maximum length (2kb) of the headers: <bits>` | `callback.headers` larger than 256 bytes |
| 422 | `740` | `Invalid retry Parameter min:0 max:5` | Negative `callback.retry` |
| 422 | `2010` | `Invalid Recipient` | `recipient` missing or empty, or the body is not a JSON object |
| 422 | `2011` | `Invalid mobile phone number. Use E.164 format.` | `recipient` is not a number in international format (for example, no `+`) |
| 422 | `2012` | `Invalid or unknown mobile phone number.` | Italian number that is not a mobile number |
| 422 | `2013` | `The recipient number does not belong to the supported country for this endpoint (IT).` | `/IT-messages`: number of another country, or of the wrong length |
| 422 | `2030` | `Empty Message` | `message` missing or blank |
| 422 | `2031` | `Message too long. It will be sent as <n> messages.` | `failOnMultipleMessages` is `true` and the text needs more than one part |
| 422 | `2065` | `Sender '<sender>' is not approved for country 'IT'. Registration and approval required before sending.` | `sender` matches no SIM |
| 422 | `3010` | `Length must be between 4 and 10.` | `/otp`: `length` out of range |
| 422 | `9001` | `This gateway only sends to Italian (+39) numbers.` | `/otp`: recipient outside Italy |

Codes `9001` and `9002` are specific to the gateway; all other codes match openapi.com.

## Limits

| Limit | Value |
|---|---|
| Recipients | Italian mobile numbers (`+39`) only |
| Request body | 2 MiB (`413`, code `9002`) |
| `limit` in lists | 1000 per page |
| Parts per SMS | 255; a longer text is accepted and then becomes `REJECTED` |
| OTP `length` | 4 to 10 characters |
| OTP `cacheSeconds` | 0 to 600 |
| Message expiry | 48 hours from creation |

The gateway drives one modem at a time, so messages are sent one after another from a single SIM.

## Switching from openapi.com

Code written for the openapi.com SMS v2 endpoints above works with the gateway. To switch, change two settings in your application:

1. The base URL, from openapi.com to your gateway, for example `https://gateway.example.com`.
2. The token, to one created on the gateway with `smsgw token add`.

Switching back works the same way. Before you switch, check the `sender` values you use (on the gateway they select a SIM) and read [Compatibility with openapi.com](compatibility.md) for the full list of differences.

## See also

- [Compatibility with openapi.com](compatibility.md)
- [Receiving SMS](receiving.md)
- [Configuration](configuration.md)
- [Installation](installation.md)
- [Supported hardware](hardware.md)
