"""SMS ricevuti: salvataggio delle parti, ricomposizione, lettura (specifica, paragrafo 7).

Estensione del gateway, fuori dall'interfaccia di openapi.com. Il lavoratore della
chiavetta legge i PDU dalla memoria della SIM e li salva con `store_part`; solo dopo il
salvataggio li cancella dalla SIM. `assemble` unisce le parti di un messaggio quando ci
sono tutte, o dopo INCOMPLETE_AFTER con quelle arrivate, e lo rende visibile in
GET /received-messages.

Campi della risposta (confermati da Gae il 15/12/2026): `id`, `sender` (chi ha scritto:
cifre con il prefisso, senza '+', o il nome di un mittente alfanumerico), `recipient` (la
SIM che ha ricevuto, scritta come in `sender` degli invii), `message`, `encoding`,
`messageCount`, `receivedAt` (data della rete, TP-SCTS, della prima parte).
"""

from __future__ import annotations

import logging
import re
import sqlite3
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from typing import Any

from . import errors, ids, messages, timefmt
from .errors import ApiError
from .messages import (
    DEFAULT_LIMIT, DEFAULT_SKIP, MSG_MESSAGE_NOT_FOUND, MSG_MESSAGES_NOT_FOUND, MSG_WRONG_ID,
    SimRef, _int_param, _sim_sender,
)
from .modem.pdu import join_parts, parse_deliver

log = logging.getLogger("smsgw.received")

# Parti mancanti: dopo questo tempo il messaggio si espone con le parti arrivate
INCOMPLETE_AFTER = timedelta(hours=24)
# Parti con lo stesso riferimento a più di questa distanza non sono dello stesso
# messaggio: le parti di un SMS hanno date della rete vicine (secondi). Senza data della
# rete si usa l'ora di salvataggio nel gateway, che dopo un'assenza può essere lontana
PART_WINDOW = timedelta(minutes=10)
PART_WINDOW_NO_SCTS = INCOMPLETE_AFTER


class _Bucket:
    """Parti di un messaggio in ricomposizione: per numero di parte, più i doppioni."""

    def __init__(self) -> None:
        self.parts: dict[int, tuple[sqlite3.Row, object]] = {}
        self.ids: list[int] = []
        self.times: list[datetime] = []


# Un PDU di SMS-DELIVER ha al massimo 176 ottetti più l'SMSC (12): 400 caratteri esadecimali
# bastano; una riga più lunga non è un PDU e se ne tiene solo l'inizio
_QUARANTINE_PDU_MAX = 1000
_QUARANTINE_REASON_MAX = 200
_HEX = re.compile(r"[0-9A-Fa-f]*")


def quarantine(conn: sqlite3.Connection, sim_id: str, pdu_hex: str, reason: str, now: str, *,
               source: str) -> bool:
    """Salva un PDU ricevuto che non si sa leggere. True se nuovo, False se già salvato.

    Un valore non esadecimale (riga di testo di un +CMT in modo testo) si salva com'è."""
    value = pdu_hex.strip()
    if _HEX.fullmatch(value):
        value = value.upper()
    cur = conn.execute(
        "INSERT OR IGNORE INTO received_quarantine (sim_id, pdu, source, reason, stored_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (sim_id, value[:_QUARANTINE_PDU_MAX], source,
         reason[:_QUARANTINE_REASON_MAX], now),
    )
    return cur.rowcount == 1


def store_part(conn: sqlite3.Connection, sim_id: str, pdu_hex: str, now: str) -> bool:
    """Salva un PDU di SMS-DELIVER letto dalla chiavetta. True se nuovo, False se già salvato.

    Lancia ValueError se il PDU non è leggibile.
    """
    pdu_hex = pdu_hex.strip().upper()
    deliver = parse_deliver(pdu_hex)
    ref, total, number = deliver.concat or (None, 1, 1)
    cur = conn.execute(
        "INSERT OR IGNORE INTO received_parts"
        " (sim_id, pdu, sender, concat_ref, part_total, part_no, stored_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (sim_id, pdu_hex, deliver.sender, ref, total, number, now),
    )
    return cur.rowcount == 1


def assemble(conn: sqlite3.Connection, sim: SimRef, now: datetime, *, callback: bool) -> list[str]:
    """Ricompone i messaggi completi (o scaduti) della SIM. Restituisce gli id creati.

    Con `callback` il messaggio nasce con la callback da inviare (stato PENDING).
    """
    rows = conn.execute(
        "SELECT id, pdu, sender, concat_ref, part_total, part_no, stored_at FROM received_parts"
        " WHERE message_id IS NULL AND sim_id = ? ORDER BY id",
        (sim.id,),
    ).fetchall()
    groups: dict[tuple, list[sqlite3.Row]] = {}
    for row in rows:
        if row["concat_ref"] is None:
            key: tuple = ("single", row["id"])
        else:
            key = (row["sender"], row["concat_ref"], row["part_total"])
        groups.setdefault(key, []).append(row)

    cutoff = timefmt.format(now - INCOMPLETE_AFTER)
    created = []
    for group in groups.values():
        total = group[0]["part_total"]
        for bucket in _split(group):
            by_number = {n: row for n, (row, _) in bucket.parts.items()}
            complete = len(by_number) == total
            if not complete and min(r["stored_at"] for r in by_number.values()) > cutoff:
                continue                                # si aspettano le altre parti
            ordered = [by_number[n] for n in sorted(by_number)]
            created.append(_create(conn, sim, ordered, bucket.ids, total, now, callback))
            if not complete:
                missing = sorted(set(range(1, total + 1)) - set(by_number))
                log.warning("messaggio ricevuto %s da %r incompleto: mancano le parti %s",
                            created[-1], group[0]["sender"], missing)
    return created


def _split(group: list[sqlite3.Row]) -> list[_Bucket]:
    """Divide le parti con lo stesso mittente, riferimento e totale nei messaggi a cui
    appartengono.

    Il riferimento ha 8 bit (o 16) e un mittente lo riusa: due messaggi diversi possono
    avere lo stesso. Una parte va nel messaggio a cui manca il suo numero, il più vicino
    per data della rete ed entro PART_WINDOW (10 minuti); una parte con numero, testo e data della rete
    uguali a una già presente è la stessa consegnata due volte e va con quella (un messaggio
    ripetuto dal mittente ha un'altra data). Altrimenti comincia un messaggio nuovo. Le
    parti arrivano in ordine di id.
    """
    buckets: list[_Bucket] = []
    for row in group:
        deliver = parse_deliver(row["pdu"])
        content = (deliver.encoding, deliver.text, deliver.payload, deliver.timestamp)
        when = _when(deliver.timestamp, row["stored_at"])
        window = PART_WINDOW if deliver.timestamp else PART_WINDOW_NO_SCTS
        number = row["part_no"]
        target = next((b for b in buckets if number in b.parts and b.parts[number][1] == content), None)
        if target is None:
            candidates = [b for b in buckets if number not in b.parts
                          and min(abs(when - t) for t in b.times) <= window]
            if candidates:
                target = min(candidates, key=lambda b: min(abs(when - t) for t in b.times))
                target.parts[number] = (row, content)
            else:
                target = _Bucket()
                target.parts[number] = (row, content)
                buckets.append(target)
        target.ids.append(row["id"])
        target.times.append(when)
    return buckets


def _when(timestamp: str | None, stored_at: str) -> datetime:
    for value in (timestamp, stored_at):
        if value:
            try:
                return datetime.strptime(value, "%Y-%m-%d %H:%M:%S %z")
            except ValueError:
                pass
    return datetime.min.replace(tzinfo=timezone.utc)


def _create(conn: sqlite3.Connection, sim: SimRef, ordered: list[sqlite3.Row], part_ids: list[int],
            total: int, now: datetime, callback: bool) -> str:
    delivers = [parse_deliver(r["pdu"]) for r in ordered]
    encodings = {d.encoding for d in delivers}
    first = delivers[0]
    message_id = ids.new_id()
    created_at = timefmt.format(now)
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "INSERT INTO received_messages (id, sim_id, sender, recipient, message, encoding,"
            " message_count, parts_received, received_at, created_at, callback_state)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (message_id, sim.id, first.sender, _sim_sender(sim), join_parts(delivers),
             first.encoding if len(encodings) == 1 else "UCS-2", total, len(delivers),
             first.timestamp or ordered[0]["stored_at"], created_at,
             "PENDING" if callback else None),
        )
        conn.executemany("UPDATE received_parts SET message_id = ? WHERE id = ?",
                         [(message_id, part_id) for part_id in part_ids])
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    log.info("SMS ricevuto %s da %r su SIM %s (%d parti)", message_id, first.sender, sim.id, len(delivers))
    return message_id


def to_response(row: Mapping[str, Any]) -> dict:
    return {
        "id": row["id"],
        "sender": row["sender"],
        "recipient": row["recipient"],
        "message": row["message"],
        "encoding": row["encoding"],
        "messageCount": row["message_count"],
        "receivedAt": row["received_at"],
    }


def get_received(conn: sqlite3.Connection, message_id: str) -> dict:
    """GET /received-messages/{id}: errori come GET /messages/{id}."""
    message_id = message_id.lower()
    if not ids.is_object_id(message_id):
        raise ApiError(400, errors.WRONG_ID, MSG_WRONG_ID)
    row = conn.execute("SELECT * FROM received_messages WHERE id = ?", (message_id,)).fetchone()
    if row is None:
        raise ApiError(404, errors.MESSAGE_NOT_FOUND, MSG_MESSAGE_NOT_FOUND)
    return to_response(row)


def list_received(conn: sqlite3.Connection, *, skip: Any, limit: Any) -> list[dict]:
    """GET /received-messages: dal più recente, paginazione e 404 come GET /messages."""
    skip = _int_param(skip, DEFAULT_SKIP, minimum=0)
    limit = _int_param(limit, DEFAULT_LIMIT, minimum=1, maximum=messages.MAX_LIMIT)
    rows = conn.execute(
        "SELECT * FROM received_messages ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
        (limit, skip),
    ).fetchall()
    if not rows:
        raise ApiError(404, errors.MESSAGES_NOT_FOUND, MSG_MESSAGES_NOT_FOUND)
    return [to_response(r) for r in rows]
