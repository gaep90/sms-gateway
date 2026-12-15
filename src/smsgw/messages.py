"""Messaggi: convalida delle richieste di invio, salvataggio, lettura.

Codici, messaggi d'errore e ordine dei controlli sono quelli di openapi.com, registrati
sulla sandbox (specifica, paragrafo 3, e data/probe.json). Le risposte hanno le chiavi
nello stesso ordine della sandbox; quelle nulle (`sentAt`, `deliveredAt`, `callback`)
mancano, come sulla sandbox.

In fase 1 si accoda soltanto: l'invio vero lo fa il lavoratore della chiavetta.
"""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from . import errors, ids, timefmt
from .errors import ApiError
from .modem.pdu import analyze

DEFAULT_SKIP = 0
DEFAULT_LIMIT = 100
# Tetto delle righe per pagina: senza, una sola GET con limit enorme carica in memoria
# tutta la tabella. La sandbox non mostra il suo (proposta, specifica paragrafo 2)
MAX_LIMIT = 1000
_MAX_SQLITE_INT = 2**63 - 1

# Separatori che la sandbox toglie dal numero, come libphonenumber
_SEPARATORS = re.compile(r"[\s\-().\/]")
_IT_MOBILE = re.compile(r"^3[0-9]{8,9}$")
_IT_FIXED = re.compile(r"^0[0-9]{5,10}$")
_VATICAN = "06698"     # +39 06 698: numerazione del Vaticano, paese diverso per openapi.com

IT_PREFIX = "39"
IT_COUNTRY = "IT"

MSG_MISSING_RECIPIENT = "Invalid Recipient"
MSG_INVALID_RECIPIENT = "Invalid mobile phone number. Use E.164 format."
MSG_NOT_MOBILE = "Invalid or unknown mobile phone number."
MSG_WRONG_COUNTRY = "The recipient number does not belong to the supported country for this endpoint (IT)."
MSG_CALLBACK_URL = "malformed 'url' parameter, must be a valid url in 'callback'"
MSG_CALLBACK_SCHEME = "'url' parameter must start with 'http' or 'https'"
MSG_CALLBACK_RETRY = "Invalid retry Parameter min:0 max:5"
_HEADERS_MAX_BITS = 2048       # 256 byte, specifica paragrafo 4.3
MSG_EMPTY_MESSAGE = "Empty Message"
MSG_MESSAGES_NOT_FOUND = "No messages found."
MSG_WRONG_ID = "Wrong id."
MSG_MESSAGE_NOT_FOUND = "No messages found."


@dataclass(frozen=True)
class SimRef:
    id: str
    name: str | None
    msisdn: str | None   # senza '+', prefisso incluso (es. "393331234567")


def find_sim(conn: sqlite3.Connection, sender: str) -> SimRef | None:
    """SIM indicata in `sender`: per nome esatto, o per numero scritto senza +39.

    Se un nome coincide con il numero di un'altra SIM vince il nome.
    """
    row = conn.execute(
        "SELECT id, name, msisdn FROM sims WHERE name = ? OR msisdn = ? "
        "ORDER BY (name IS NOT NULL AND name = ?) DESC LIMIT 1",
        (sender, IT_PREFIX + sender, sender),
    ).fetchone()
    return SimRef(row["id"], row["name"], row["msisdn"]) if row else None


def _sim_sender(sim: SimRef | None) -> str | None:
    """Come si scriverebbe la SIM in `sender`: il nome, altrimenti il numero senza 39."""
    if sim is None:
        return None
    if sim.name:
        return sim.name
    if sim.msisdn:
        return sim.msisdn[len(IT_PREFIX):] if sim.msisdn.startswith(IT_PREFIX) else sim.msisdn
    return None


# --- convalida --------------------------------------------------------------

def _normalize_number(value: str) -> str | None:
    """Cifre del numero internazionale, o None se non è un numero con il '+'.

    Imita la sandbox, che sembra usare libphonenumber: toglie spazi e separatori
    (- ( ) . /), accetta "++", lettere in coda (es. "x") e cifre non latine.
    """
    text = _SEPARATORS.sub("", value)
    text = "".join(str(unicodedata.decimal(c)) if c.isdecimal() else c for c in text)
    if not text.startswith("+"):
        return None
    text = text.lstrip("+")
    text = re.sub(r"[A-Za-z]+$", "", text)
    if not re.fullmatch(r"[1-9][0-9]{2,16}", text):
        return None
    return text


def _check_recipient(value: Any) -> str:
    """Destinatario solo cifre (senza '+' e separatori), oppure ApiError.

    Codici come la sandbox: valore vuoto 2010, non leggibile 2011, numero che non
    risulta un cellulare valido di un paese o di un altro paese 2013, fisso italiano 2012.
    """
    if not value or (isinstance(value, str) and not value.strip()):
        raise ApiError(422, errors.MISSING_RECIPIENT, MSG_MISSING_RECIPIENT)
    digits = _normalize_number(value) if isinstance(value, str) else None
    if digits is None:
        raise ApiError(422, errors.INVALID_RECIPIENT, MSG_INVALID_RECIPIENT)
    national = digits[len(IT_PREFIX):]
    if not digits.startswith(IT_PREFIX) or national.startswith(_VATICAN):
        raise ApiError(422, errors.WRONG_COUNTRY, MSG_WRONG_COUNTRY)
    if _IT_MOBILE.match(national):
        return digits
    if _IT_FIXED.match(national):
        raise ApiError(422, errors.NOT_MOBILE, MSG_NOT_MOBILE)
    # Lunghezza sbagliata: per openapi.com non è un numero valido di nessun paese
    raise ApiError(422, errors.WRONG_COUNTRY, MSG_WRONG_COUNTRY)


def _valid_url(value: Any) -> bool:
    """URL leggibile: ASCII, senza spazi, con schema e host (lo schema si controlla dopo)."""
    if not isinstance(value, str) or not value.isascii() or re.search(r"\s", value):
        return False
    try:
        parts = urlsplit(value)
        parts.port  # porta non numerica: ValueError
    except ValueError:
        return False
    return bool(parts.scheme) and bool(parts.netloc) and bool(parts.hostname)


def _retry(value: Any) -> int:
    """retry convertito come la sandbox: "3" → 3, 3.5 → 3, true → 1, illeggibile → 0."""
    try:
        return int(float(value)) if not isinstance(value, bool) else int(value)
    except (TypeError, ValueError, OverflowError):
        return 0


def _check_callback(value: Any) -> dict | None:
    """Callback nella forma restituita dalla sandbox, o None se non richiesta.

    Le callback si salvano ma non si eseguono in fase 1. Codici e normalizzazione
    misurati sulla sandbox (704, 706, 711, 740; method e retry corretti, retry ≤ 5).
    """
    if value is None or isinstance(value, str):     # la sandbox ignora una callback stringa
        return None
    if not isinstance(value, dict) or not _valid_url(value.get("url")):
        raise ApiError(422, errors.CALLBACK_URL, MSG_CALLBACK_URL)
    if not value["url"].startswith(("http://", "https://")):
        raise ApiError(422, errors.CALLBACK_SCHEME, MSG_CALLBACK_SCHEME)
    headers = value.get("headers") or {}
    bits = len(json.dumps(headers, separators=(",", ":"), ensure_ascii=False).encode("utf-8")) * 8
    if bits > _HEADERS_MAX_BITS:
        raise ApiError(422, errors.CALLBACK_HEADERS, f"Exceeded maximum length (2kb) of the headers: {bits}")
    retry = _retry(value.get("retry"))
    if retry < 0:
        raise ApiError(422, errors.CALLBACK_RETRY, MSG_CALLBACK_RETRY)
    field = value.get("field")
    return {
        "method": value.get("method") if value.get("method") in ("POST", "JSON") else "JSON",
        "url": value["url"],
        "field": "data" if field is None else field,
        "headers": headers,
        "retry": min(retry, 5),
        "custom": value.get("custom"),
    }


def _message_text(value: Any) -> str | None:
    """Testo del messaggio come lo legge la sandbox, o None se vuoto.

    Numeri e true diventano testo ("123", "1.5", "1"); valori falsy e testo fatto solo
    di spazi ASCII sono vuoti (lo spazio non separabile U+00A0 invece no).
    """
    if not value:
        return None
    if value is True:
        return "1"
    if isinstance(value, (int, float)):
        return json.dumps(value)
    if not isinstance(value, str) or not value.strip(" \t\n\r\v\f"):
        return None
    return value


def _flag(options: Any, name: str) -> bool:
    """Opzione attiva solo se vale esattamente JSON true: sulla sandbox `"true"`
    come stringa non vale come prova e il messaggio parte davvero."""
    return isinstance(options, dict) and options.get(name) is True


# --- risposte ---------------------------------------------------------------

def _number(value: Any) -> Any:
    """Prezzi interi quando lo sono (0 e non 0.0, come la sandbox)."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def common_fields(row: Mapping[str, Any]) -> dict:
    """Campi comuni a SMS e OTP, da `id` a `totalPrice`, nell'ordine della sandbox."""
    data: dict[str, Any] = {
        "id": row["id"],
        "username": row["username"],
        "state": row["state"],
        "sender": row["sender"],
        "recipient": row["recipient"],
        "internationalPrefix": row["international_prefix"],
        "countryCode": row["country_code"],
        "message": row["message"],
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
    }
    if row["sent_at"] is not None:
        data["sentAt"] = row["sent_at"]
    if row["delivered_at"] is not None:
        data["deliveredAt"] = row["delivered_at"]
    data.update({
        "charactersCount": row["characters_count"],
        "messageCount": row["message_count"],
        "price": _number(row["price"]),
        "totalPrice": _number(row["total_price"]),
    })
    return data


def to_response(row: Mapping[str, Any]) -> dict:
    """Riga della tabella messages (o dizionario con le stesse colonne) → `data` della risposta.

    Gli OTP hanno chiavi e ordine propri (otp.to_response), anche in GET /messages.
    """
    if "otp" in row.keys() and row["otp"] is not None:
        from . import otp      # import circolare: otp usa le funzioni di questo modulo
        return otp.to_response(row)
    options = json.loads(row["options_json"]) if row["options_json"] else {}
    data = common_fields(row)
    data["blocklisted"] = bool(row["blocklisted"])
    if row["blocklisted"] and row["blocklisted_reason"]:
        data["blocklistedReason"] = row["blocklisted_reason"]
    data["options"] = {
        "dryRun": options.get("dryRun") is True,
        "failOnMultipleMessages": options.get("failOnMultipleMessages") is True,
    }
    data["encoding"] = row["encoding"]
    if row["callback_json"]:
        data["callback"] = json.loads(row["callback_json"])
    return data


# --- operazioni -------------------------------------------------------------

def create_it_message(conn: sqlite3.Connection, username: str, body: Any, *,
                      auto_sim: SimRef | None) -> dict:
    """POST /IT-messages: convalida, salva (se non è una prova) e restituisce `data`.

    `auto_sim` è la SIM da indicare quando `sender` manca; può essere None: il
    messaggio resta in coda finché una SIM è disponibile.
    """
    if not isinstance(body, dict):
        raise ApiError(422, errors.MISSING_RECIPIENT, MSG_MISSING_RECIPIENT)

    # La sandbox controlla la callback prima del destinatario
    callback = _check_callback(body.get("callback"))
    recipient = _check_recipient(body.get("recipient"))

    requested_sender = body.get("sender")
    if isinstance(requested_sender, str):
        requested_sender = requested_sender.strip()     # come la sandbox
    if requested_sender is None or requested_sender == "":
        requested_sender = None
        sim = None
        sender = _sim_sender(auto_sim)
    else:
        sim = find_sim(conn, requested_sender) if isinstance(requested_sender, str) else None
        if sim is None:
            raise ApiError(
                422, errors.SENDER_NOT_APPROVED,
                f"Sender '{requested_sender}' is not approved for country 'IT'. "
                "Registration and approval required before sending.",
            )
        sender = requested_sender

    text = _message_text(body.get("message"))
    if text is None:
        raise ApiError(422, errors.EMPTY_MESSAGE, MSG_EMPTY_MESSAGE)
    info = analyze(text)

    options = body.get("options")
    dry_run = _flag(options, "dryRun")
    fail_on_multiple = _flag(options, "failOnMultipleMessages")
    if fail_on_multiple and info.message_count > 1:
        raise ApiError(422, errors.TOO_LONG,
                       f"Message too long. It will be sent as {info.message_count} messages.")

    now = timefmt.now()
    row = {
        "id": ids.new_id(),
        "username": username,
        "endpoint": IT_COUNTRY,
        "state": "NEW",
        "sender": sender,
        "requested_sender": requested_sender,
        "sim_id": sim.id if sim else None,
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
        "options_json": json.dumps({"dryRun": dry_run, "failOnMultipleMessages": fail_on_multiple}),
        "callback_json": json.dumps(callback, ensure_ascii=False) if callback is not None else None,
        "created_at": now,
        "updated_at": now,
        "sent_at": None,
        "delivered_at": None,
    }
    if not dry_run:
        # Una prova non si salva: sulla sandbox non compare in GET /messages
        columns = [c for c in row if c not in ("sent_at", "delivered_at")]
        conn.execute(
            f"INSERT INTO messages ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})",
            [row[c] for c in columns],
        )
    return to_response(row)


def get_message(conn: sqlite3.Connection, username: str, message_id: str) -> dict:
    """GET /messages/{id}: solo i messaggi del token chiamante; quello di un altro token
    risponde come un id inesistente (404 1012)."""
    message_id = message_id.lower()     # la sandbox trova l'id anche in maiuscolo
    if not ids.is_object_id(message_id):
        raise ApiError(400, errors.WRONG_ID, MSG_WRONG_ID)
    row = conn.execute("SELECT * FROM messages WHERE id = ? AND username = ?",
                       (message_id, username)).fetchone()
    if row is None:
        raise ApiError(404, errors.MESSAGE_NOT_FOUND, MSG_MESSAGE_NOT_FOUND)
    return to_response(row)


def _int_param(value: Any, default: int, *, minimum: int, maximum: int = _MAX_SQLITE_INT) -> int:
    """Parametro intero della query; valori non numerici o sotto il minimo → predefinito,
    sopra il massimo → massimo."""
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    if number < minimum:
        return default
    return min(number, maximum)


def list_messages(conn: sqlite3.Connection, username: str, *, skip: Any, limit: Any) -> list[dict]:
    """GET /messages: dal più recente, solo i messaggi del token chiamante (come un account
    di openapi.com). Elenco vuoto → 404 1010."""
    skip = _int_param(skip, DEFAULT_SKIP, minimum=0)
    limit = _int_param(limit, DEFAULT_LIMIT, minimum=1, maximum=MAX_LIMIT)
    rows = conn.execute(
        "SELECT * FROM messages WHERE username = ? ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
        (username, limit, skip),
    ).fetchall()
    if not rows:
        raise ApiError(404, errors.MESSAGES_NOT_FOUND, MSG_MESSAGES_NOT_FOUND)
    return [to_response(r) for r in rows]
