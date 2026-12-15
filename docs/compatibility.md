# Compatibility with openapi.com SMS v2

**English** · [Italiano](it/compatibilita.md)

smsgw exposes the same REST API as the [openapi.com SMS v2](https://console.openapi.com/apis/sms/documentation) service, version 1.6.2. The goal is interchangeability: an application written for openapi.com can send through smsgw, and later move back, by changing only the base URL and the token.

The request bodies, field names, validation rules, error codes, response envelope, date format (`2026-12-15 10:42:29 +00:00`) and recipient format (digits only, prefix included, no `+`) follow what openapi.com returns. This page lists where smsgw differs, because a gateway that sends through a SIM card cannot behave exactly like a cloud service.

smsgw is an independent project, not affiliated with or endorsed by openapi.com.

## Endpoints

| Endpoint | openapi.com | smsgw |
|---|---|---|
| `POST /IT-messages` | Send to Italy | Implemented |
| `POST /otp` | Generate and send a one-time code | Implemented, see [OTP](#otp) |
| `GET /messages` | List sent messages | Implemented, see [Tokens and visibility](#tokens-and-visibility) |
| `GET /messages/{id}` | Message details | Implemented |
| `POST /ES-messages` | Send to Spain | Not implemented (404) |
| `POST /WW-messages` | Send worldwide | Not implemented (404) |
| `/senders`, `/senders/{id}`, `/senders/alias` | Manage sender aliases | Not implemented (404) |
| Delivery-status callbacks | Called on state changes | Not implemented: `callback` is validated, stored and returned, but never called |
| `GET /received-messages`, `GET /received-messages/{id}` | None | Extension of smsgw, see [Received messages](#received-messages) |
| `GET /docs`, `GET /openapi.json` | None | Interactive reference and OpenAPI document, no token required; disabled with `SMSGW_DOCS=0` |

A request to an endpoint that does not exist returns `404` in the usual error envelope, with `error` and `code` set to `404`.

## Differences at a glance

| Topic | openapi.com | smsgw |
|---|---|---|
| Recipients | Italy on `/IT-messages`, other countries on the other endpoints | Italian mobile numbers (`+39`) only. `/IT-messages` rejects other countries with `422`, code `2013`, as openapi.com does. `/otp` rejects them with `422`, code `9001` |
| `sender` | A registered and approved alias, required (`422`, `2064` if missing) | A SIM of the gateway: its configured name or its number without `+39`. Optional: if omitted, the connected SIM is used |
| Unknown `sender` | Alias not approved: `422`, `2065` | No SIM matches: `422`, `2065`, same message format |
| What the recipient sees | The alias | The phone number of the SIM. A SIM cannot send an alphanumeric sender |
| `price`, `totalPrice` | Cost of the message | Always `0` |
| `blocklisted` | `true` if the text is blocked by the forbidden-words filter | Always `false`: there is no content filter. As on openapi.com, OTP responses do not include the field |
| Anti-spam limits per recipient | Applied | Not applied |
| Delivery-status callbacks | Called | Accepted and stored, never called. Poll `GET /messages/{id}` instead |
| Token scope | One account per token | Each token sees only the messages sent with it, like separate accounts |
| Error body | `success`, `message`, `error`, `data` | The same fields plus `code`, equal to `error` |
| Request without `Authorization` | `403` with an HTML page | `401` with a JSON body, code `125.18` "Missing Token" |
| Request body size | No visible limit | Up to 2 MiB; larger bodies get `413`, code `9002` "Request body too large" |
| `limit` on list endpoints | No visible maximum | At most 1000; higher values are treated as 1000, without error |
| Throughput | Cloud service | One modem, one message at a time |

## Sender

On openapi.com, `sender` is an alias you register and get approved. On smsgw, `sender` selects the SIM that sends the message:

- **SIM name**: a name of 3 to 11 characters you assign with `smsgw sim name <sim> <name>`, matched exactly.
- **SIM number**: the SIM's number written without `+39`, for example `3331234567`. Set it with `smsgw sim number <sim> 3331234567` if the gateway cannot read it from the SIM.
- **Omitted or empty**: the message is sent from the connected SIM. When the message is sent, `sender` in the stored message becomes the name of that SIM, or its number without `+39` if it has no name. If no modem is connected at request time, `sender` can be `null` in the immediate response.

A named SIM must be known to the gateway, that is, seen at least once in the modem. A message for a known SIM that is not in the modem currently connected stays queued until that SIM is back, or until it expires after 48 hours.

A `sender` that matches no SIM is rejected with `422`, code `2065`:

```json
{
  "success": false,
  "message": "Sender 'MyCompany' is not approved for country 'IT'. Registration and approval required before sending.",
  "error": 2065,
  "code": 2065,
  "data": null
}
```

Whatever the value of `sender`, the recipient sees the SIM's phone number.

## OTP

`POST /otp` accepts the same request as openapi.com (`recipient`, `length`, `alphanumeric`, `cacheSeconds`, `antiPumping`, `options`, `callback`) with the same validation, code `3010` for a `length` outside 4–10, and the same response shape (`isOtp`, `otp`, `otpOptions`). The differences:

| Topic | openapi.com | smsgw |
|---|---|---|
| Recipients | Any country | Italian mobile numbers only; other countries get `422`, code `9001` "This gateway only sends to Italian (+39) numbers." |
| Text | Depends on the recipient's country; in Italian: "Il tuo codice di verifica è: <code>" | "Il tuo codice di verifica è: <code>" by default; your own text with `SMSGW_OTP_TEXT` |
| Sender | `OpenapiOTP` | The connected SIM, chosen automatically. `sender` in the request is ignored |
| `cacheSeconds` | Reuses the code for the same recipient within the window | Same, but the cache is kept per token: two applications with different tokens never share a code |
| `antiPumping` | Documented as blocking high-risk countries (`3013`) | Accepted, no effect; `otpOptions.antiPumping` is always `false` |

Also note:

- Within the `cacheSeconds` window, every request that is not a `dryRun` sends a new SMS carrying the reused code.
- OTP messages are sent before other queued messages. A message whose parts are already being sent is completed first.
- With `alphanumeric` set to `true`, codes use uppercase letters A–Z and digits 0–9.

## Tokens and visibility

On openapi.com a token belongs to an account. On smsgw you create one token per application with `smsgw token add <name>`; the name is returned as `username` in every message. Each token behaves like a separate account:

- `GET /messages` lists only the messages sent with that token.
- `GET /messages/{id}` for a message sent with another token returns `404`, code `1012`, as if the id did not exist.
- The OTP cache is separate for each token.

Received messages are the exception: every token sees all of them.

## Errors

Every error uses the same envelope, with both `error` (the field openapi.com returns) and `code` (the field in the openapi.com OpenAPI document), always equal:

```json
{
  "success": false,
  "message": "The recipient number does not belong to the supported country for this endpoint (IT).",
  "error": 2013,
  "code": 2013,
  "data": null
}
```

Some codes are decimal, as on openapi.com, for example `125.18`. Successful responses use `{"data": ..., "success": true, "message": "", "error": null}`.

Authentication errors:

| Request | openapi.com | smsgw |
|---|---|---|
| No `Authorization` header | `403`, HTML page | `401`, code `125.18` "Missing Token" |
| Scheme other than `Bearer` (for example lowercase `bearer`) | `401`, code `125.18` | `401`, code `125.18` |
| Unknown or revoked token | `401`, code `125.22` | `401`, code `125.22` "Wrong Token" |

Codes in the `9xxx` range are specific to smsgw:

| Code | Status | Meaning |
|---|---|---|
| `9001` | `422` | `/otp` recipient is not an Italian number |
| `9002` | `413` | Request body larger than 2 MiB |

## Message states

smsgw uses the same `state` values as openapi.com. This is when a message enters each state:

| State | Meaning in smsgw |
|---|---|
| `NEW` | Accepted and queued; not yet confirmed by the modem |
| `PENDING` | The modem confirmed that all parts were handed to the network; `sentAt` is set |
| `DELIVERED` | Delivery reports arrived for all parts; `deliveredAt` is set |
| `UNDELIVERABLE` | The network rejected the message, a delivery report signalled a failure, or sending was interrupted 3 times without a clear outcome |
| `EXPIRED` | Still `NEW` or `PENDING` 48 hours after it was created |
| `REJECTED` | Refused by the gateway: the text does not fit in 255 parts |

`DELIVERED` requires delivery reports, which are requested by default (`SMSGW_DELIVERY_REPORTS=1`). If they are disabled or the modem does not support them, a sent message stays `PENDING` and becomes `EXPIRED` after 48 hours. A message that is already `EXPIRED` stays so even if a delivery report arrives later.

A message sent with `options.dryRun` set to `true` is validated and returned with state `NEW`, but it is not stored and does not appear in `GET /messages`, as on openapi.com.

## Received messages

smsgw also receives SMS on its SIM. This is an extension with no equivalent on openapi.com:

- `GET /received-messages` and `GET /received-messages/{id}`, with the same envelope, `skip`/`limit` pagination and error codes as `GET /messages`.
- An optional callback, configured on the gateway with `SMSGW_RECEIVE_URL`, receives each message as `{"data": <received message>}`.

If you plan to move back to openapi.com, keep the code that reads received messages separate: it will have no counterpart there. See [Receiving SMS](receiving.md).

## Migrating an application

From openapi.com to smsgw:

1. Create a token for the application on the gateway, for example `smsgw token add myapp`. The token is printed once.
2. Replace the base URL, for example `https://sms.openapi.com` with `https://gateway.example.com`, and the token in `Authorization: Bearer <your-token>`.
3. Replace the alias in `sender` with a SIM name or the SIM number without `+39`, or remove `sender` to use the connected SIM.
4. Make sure every recipient is an Italian mobile number (`+39`). Calls to `/ES-messages` and `/WW-messages` return `404`.
5. Remove calls to `/senders`: they return `404`.
6. If you rely on delivery-status callbacks, poll `GET /messages/{id}` instead.
7. Do not rely on `price` and `totalPrice`: they are always `0`.
8. Handle `401` with a JSON body for missing tokens, `413` (code `9002`) for oversized bodies, and request at most 1000 items per page.
9. Send a test with `"options": {"dryRun": true}` to check the request without sending an SMS.

From smsgw back to openapi.com:

1. Register and get approval for a sender alias, and always set `sender`: openapi.com requires it.
2. Replace the base URL and the token.
3. Remove or replace the code that uses `/received-messages`.

## See also

- [API reference](api.md)
- [Configuration](configuration.md)
- [Receiving SMS](receiving.md)
- [Installation](installation.md)
