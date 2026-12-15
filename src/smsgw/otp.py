"""POST /otp: genera un codice e lo invia come SMS (specifica, paragrafi 4.4 e 5.5).

Contratto: SendOTPRequest e OTPMessageResponse del file OpenAPI 1.6.2. Convalida, ordine
dei controlli, conversione dei valori e cache misurati sulla sandbox il 15/12/2026
(specifica, paragrafo 5.5):

- controlli nell'ordine `length` (3010), `callback` (704/706/711/740), `recipient`;
- `length` e `cacheSeconds` convertiti come `intval` di PHP ("6abc" → 6, 4.5 → 4,
  true → 1, "abc" → 0); `length` fuori da 4-10 dà 3010, `cacheSeconds` si porta in 0-600
  senza errore; `alphanumeric` vero o falso come in PHP ("0" e [] falsi, "false" vero);
- `antiPumping` accettato, e nella risposta sempre false come sulla sandbox: sul gateway la
  protezione non c'è (solo numeri italiani);
- cache: una richiesta con `cacheSeconds` > 0 crea il codice e lo tiene per `cacheSeconds`
  secondi; dentro quel tempo ogni richiesta con `cacheSeconds` > 0 allo stesso destinatario
  riceve lo stesso codice, qualunque siano `length` e `alphanumeric`; vale anche per i
  dryRun. Ogni richiesta invia comunque un SMS (confermato da Gae il 15/12/2026);
- la risposta ha le chiavi della sandbox, nel suo ordine: senza `blocklisted`, `options`
  con il solo `dryRun`, poi `isOtp`, `otp`, `otpOptions`, `encoding`.

Differenze volute (specifica, paragrafo 2): solo numeri +39 (gli altri 422 con 9001, la
sandbox li accetta); testo sempre "Il tuo codice di verifica è: <codice>"; mittente la SIM
scelta in automatico (la sandbox usa `OpenapiOTP`); gli OTP passano davanti agli altri SMS
in coda (confermato da Gae il 15/12/2026). Codice con `alphanumeric`: A-Z e 0-9 (confermato
da Gae il 15/12/2026), generato con `secrets`.
"""

from __future__ import annotations

import json
import re
import secrets
import sqlite3
import string
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from typing import Any

from . import errors, ids, timefmt
from .errors import ApiError
from .messages import (
    IT_COUNTRY, IT_PREFIX, MSG_INVALID_RECIPIENT, MSG_MISSING_RECIPIENT, MSG_NOT_MOBILE,
    SimRef, _IT_MOBILE, _VATICAN, _check_callback, _flag, _normalize_number, _sim_sender,
    common_fields,
)
from .modem.pdu import analyze

OTP_TEXT = "Il tuo codice di verifica è: {code}"
ENDPOINT = "OTP"

DEFAULT_LENGTH, MIN_LENGTH, MAX_LENGTH = 5, 4, 10
MAX_CACHE = 600

MSG_INVALID_LENGTH = "Length must be between 4 and 10."

_DIGITS = string.digits
_ALPHANUMERIC = string.ascii_uppercase + string.digits
# Prefisso numerico di una stringa come lo legge PHP 8 (cifre ASCII, decimali, esponente)
_LEADING_NUMBER = re.compile(r"[ \t\n\r\v\f]*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)")


_INT_MAX = 2**63 - 1


def php_intval(value: Any) -> int:
    """`intval` di PHP sui valori JSON: è la conversione che la sandbox applica."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if value != value or abs(value) == float("inf"):
            return 0
        return max(min(int(value), _INT_MAX), -_INT_MAX - 1)
    if isinstance(value, str):
        m = _LEADING_NUMBER.match(value)
        if not m:
            return 0
        number = m.group(1)
        if any(c in number for c in ".eE") or len(number.lstrip("+-").lstrip("0")) > 18:
            # "4.5" → 4, "1e1" → 10, "8e-1" → 0; le cifre oltre l'intero a 64 bit passano
            # da un double come in PHP (e int() non converte oltre 4300 cifre)
            return php_intval(float(number))
        return int(number)
    if isinstance(value, (list, dict)):
        return 1 if value else 0
    return 0


def php_truthy(value: Any) -> bool:
    """Vero o falso come in PHP: "", "0", 0, 0.0, null e array vuoti sono falsi."""
    if isinstance(value, str):
        return value not in ("", "0")
    return bool(value)


def _check_recipient(value: Any) -> str:
    """Destinatario solo cifre, o ApiError con i codici della sandbox per /otp.

    Un numero italiano che non è un cellulare valido (fisso, Vaticano, lunghezza sbagliata)
    dà 2012; un numero di un altro paese 9001 (proprio del gateway).
    """
    if not value or (isinstance(value, str) and not value.strip()):
        raise ApiError(422, errors.MISSING_RECIPIENT, MSG_MISSING_RECIPIENT)
    digits = _normalize_number(value) if isinstance(value, str) else None
    if digits is None:
        raise ApiError(422, errors.INVALID_RECIPIENT, MSG_INVALID_RECIPIENT)
    if not digits.startswith(IT_PREFIX):
        raise ApiError(422, errors.ONLY_ITALY, errors.ONLY_ITALY_MESSAGE)
    national = digits[len(IT_PREFIX):]
    if _IT_MOBILE.match(national) and not national.startswith(_VATICAN):
        return digits
    raise ApiError(422, errors.NOT_MOBILE, MSG_NOT_MOBILE)


def generate(length: int, alphanumeric: bool) -> str:
    alphabet = _ALPHANUMERIC if alphanumeric else _DIGITS
    return "".join(secrets.choice(alphabet) for _ in range(length))


def _code(conn: sqlite3.Connection, username: str, recipient: str, length: int, alphanumeric: bool,
          cache_seconds: int, now: datetime) -> str:
    """Codice da inviare: quello in cache se c'è, altrimenti uno nuovo (messo in cache se richiesto)."""
    if cache_seconds <= 0:
        return generate(length, alphanumeric)
    created = timefmt.format(now)
    row = conn.execute(
        "SELECT code FROM otp_cache WHERE username = ? AND recipient = ? AND expires_at > ?"
        " ORDER BY created_at DESC, id DESC LIMIT 1",
        (username, recipient, created),
    ).fetchone()
    if row is not None:
        return row["code"]
    code = generate(length, alphanumeric)
    conn.execute("DELETE FROM otp_cache WHERE expires_at <= ?", (created,))
    conn.execute(
        "INSERT INTO otp_cache (username, recipient, code, created_at, expires_at) VALUES (?, ?, ?, ?, ?)",
        (username, recipient, code, created, timefmt.format(now + timedelta(seconds=cache_seconds))),
    )
    return code


def to_response(row: Mapping[str, Any]) -> dict:
    """Riga di un OTP → `data`, con le chiavi e l'ordine della sandbox (anche in GET /messages)."""
    data = common_fields(row)
    options = json.loads(row["options_json"]) if row["options_json"] else {}
    data["options"] = {"dryRun": options.get("dryRun") is True}
    if row["callback_json"]:
        data["callback"] = json.loads(row["callback_json"])
    data["isOtp"] = True
    data["otp"] = row["otp"]
    data["otpOptions"] = json.loads(row["otp_options_json"])
    data["encoding"] = row["encoding"]
    return data


def create_otp(conn: sqlite3.Connection, username: str, body: Any, *,
               auto_sim: SimRef | None, now: datetime | None = None,
               text: str | None = None) -> dict:
    """POST /otp: convalida, genera (o riusa) il codice, accoda e restituisce `data`.

    `text`: modello dell'SMS con {code} (SMSGW_OTP_TEXT); None: OTP_TEXT.
    """
    if not isinstance(body, dict):
        raise ApiError(422, errors.MISSING_RECIPIENT, MSG_MISSING_RECIPIENT)
    raw_length = body.get("length")
    length = DEFAULT_LENGTH if raw_length is None else php_intval(raw_length)
    if not MIN_LENGTH <= length <= MAX_LENGTH:
        raise ApiError(422, errors.OTP_INVALID_LENGTH, MSG_INVALID_LENGTH)
    callback = _check_callback(body.get("callback"))
    recipient = _check_recipient(body.get("recipient"))
    cache_seconds = min(max(php_intval(body.get("cacheSeconds")), 0), MAX_CACHE)
    alphanumeric = php_truthy(body.get("alphanumeric"))

    options = body.get("options")
    dry_run = _flag(options, "dryRun")

    # Lettura e scrittura della cache in una transazione: due richieste insieme allo stesso
    # numero devono ricevere lo stesso codice (la seconda aspetta la prima, busy_timeout)
    conn.execute("BEGIN IMMEDIATE")
    try:
        data = _queue(conn, username, recipient, callback, length, alphanumeric, cache_seconds,
                      dry_run, auto_sim, now or datetime.now(timezone.utc), text or OTP_TEXT)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return data


def _queue(conn: sqlite3.Connection, username: str, recipient: str, callback: dict | None,
           length: int, alphanumeric: bool, cache_seconds: int, dry_run: bool,
           auto_sim: SimRef | None, now: datetime, template: str) -> dict:
    code = _code(conn, username, recipient, length, alphanumeric, cache_seconds, now)
    text = template.replace("{code}", code)   # non format(): il modello può avere altre graffe
    info = analyze(text)

    created = timefmt.format(now)
    row = {
        "id": ids.new_id(),
        "username": username,
        "endpoint": ENDPOINT,
        "state": "NEW",
        "sender": _sim_sender(auto_sim),
        "requested_sender": None,
        "sim_id": None,
        "recipient": recipient,
        "international_prefix": IT_PREFIX,
        "country_code": IT_COUNTRY,
        "message": text,
        "encoding": info.encoding,
        "characters_count": info.characters_count,
        "message_count": info.message_count,
        "price": 0,
        "total_price": 0,
        "blocklisted": 0,
        "blocklisted_reason": None,
        "options_json": json.dumps({"dryRun": dry_run}),
        "callback_json": json.dumps(callback, ensure_ascii=False) if callback is not None else None,
        "created_at": created,
        "updated_at": created,
        "otp": code,
        "otp_options_json": json.dumps({"length": length, "alphanumeric": alphanumeric,
                                        "cacheSeconds": cache_seconds, "antiPumping": False}),
        "priority": 1,
        "sent_at": None,
        "delivered_at": None,
    }
    if not dry_run:
        columns = [c for c in row if c not in ("sent_at", "delivered_at")]
        conn.execute(
            f"INSERT INTO messages ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})",
            [row[c] for c in columns],
        )
    return to_response(row)
