"""SIM conosciute: registrazione da parte del lavoratore, nome e numero impostati a mano.

Una SIM si riconosce dall'IMSI, non dalla porta (specifica, paragrafo 8). Il numero
(`msisdn`) è salvato con il prefisso e senza '+' ("393331234567"); in `sender` si
scrive senza +39 ("3331234567"), come deciso da Gae (paragrafo 5.1).
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass

from . import ids, timefmt
from .messages import IT_PREFIX, SimRef

# Numero italiano di cellulare senza +39, come lo accetta /IT-messages per i destinatari
_IT_MOBILE = re.compile(r"^3[0-9]{8,9}$")


class SimError(ValueError):
    pass


@dataclass(frozen=True)
class SimInfo:
    id: str
    name: str | None
    msisdn: str | None
    imsi: str
    iccid: str | None
    imei: str | None
    created_at: str
    updated_at: str


def _info(row: sqlite3.Row) -> SimInfo:
    return SimInfo(row["id"], row["name"], row["msisdn"], row["imsi"], row["iccid"],
                   row["imei"], row["created_at"], row["updated_at"])


def ref(conn: sqlite3.Connection, sim_id: str) -> SimRef | None:
    row = conn.execute("SELECT id, name, msisdn FROM sims WHERE id = ?", (sim_id,)).fetchone()
    return SimRef(row["id"], row["name"], row["msisdn"]) if row else None


def register_seen(conn: sqlite3.Connection, *, imsi: str, iccid: str | None, imei: str | None,
                  msisdn: str | None, now: str | None = None) -> tuple[SimRef, bool]:
    """Registra o aggiorna la SIM vista in una chiavetta. Restituisce (SIM, nuova).

    Il numero letto con +CNUM si salva solo se la SIM non ne ha già uno (impostato a
    mano vince), se è un cellulare italiano e se nessun'altra SIM lo usa. Un numero
    senza prefisso ("3331234567") riceve il 39: le SIM sono italiane (scelta di Gae,
    specifica paragrafo 2).
    """
    now = now or timefmt.now()
    if msisdn is not None and _IT_MOBILE.match(msisdn):
        msisdn = IT_PREFIX + msisdn
    if msisdn is not None:
        if not (msisdn.startswith(IT_PREFIX) and _IT_MOBILE.match(msisdn[len(IT_PREFIX):])):
            msisdn = None
        elif conn.execute("SELECT 1 FROM sims WHERE msisdn = ? AND imsi <> ?", (msisdn, imsi)).fetchone():
            msisdn = None
    row = conn.execute("SELECT id FROM sims WHERE imsi = ?", (imsi,)).fetchone()
    if row is None:
        sim_id = ids.new_id()
        conn.execute(
            "INSERT INTO sims (id, imsi, iccid, imei, msisdn, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (sim_id, imsi, iccid, imei, msisdn, now, now),
        )
        new = True
    else:
        sim_id = row["id"]
        conn.execute(
            "UPDATE sims SET iccid = COALESCE(?, iccid), imei = COALESCE(?, imei),"
            " msisdn = COALESCE(msisdn, ?), updated_at = ? WHERE id = ?",
            (iccid, imei, msisdn, now, sim_id),
        )
        new = False
    sim = ref(conn, sim_id)
    assert sim is not None
    return sim, new


def list_all(conn: sqlite3.Connection) -> list[SimInfo]:
    rows = conn.execute("SELECT * FROM sims ORDER BY created_at, id").fetchall()
    return [_info(r) for r in rows]


def find(conn: sqlite3.Connection, key: str) -> SimInfo:
    """SIM indicata da id, IMSI o ICCID (come la stampa `smsgw sim list`)."""
    rows = conn.execute(
        "SELECT * FROM sims WHERE id = ? OR imsi = ? OR iccid = ?", (key, key, key)
    ).fetchall()
    if not rows:
        raise SimError(f"No SIM with id, IMSI or ICCID '{key}'.")
    if len(rows) > 1:
        raise SimError(f"'{key}' matches more than one SIM: use the id.")
    return _info(rows[0])


def set_name(conn: sqlite3.Connection, key: str, name: str) -> SimInfo:
    """Nome usabile in `sender`: 3-11 caratteri, come `sender` nel file ufficiale."""
    if not 3 <= len(name) <= 11 or name != name.strip():
        raise SimError("Invalid name: 3 to 11 characters, without leading or trailing spaces.")
    sim = find(conn, key)
    try:
        conn.execute("UPDATE sims SET name = ?, updated_at = ? WHERE id = ?",
                     (name, timefmt.now(), sim.id))
    except sqlite3.IntegrityError:
        raise SimError(f"The name '{name}' is already used by another SIM.") from None
    return find(conn, sim.id)


def set_number(conn: sqlite3.Connection, key: str, number: str) -> SimInfo:
    """Numero della SIM scritto senza +39 (come in `sender`); si salva come "39" + numero."""
    if not _IT_MOBILE.match(number):
        raise SimError("Invalid number: an Italian mobile number without +39, e.g. 3331234567.")
    sim = find(conn, key)
    try:
        conn.execute("UPDATE sims SET msisdn = ?, updated_at = ? WHERE id = ?",
                     (IT_PREFIX + number, timefmt.now(), sim.id))
    except sqlite3.IntegrityError:
        raise SimError(f"The number {number} already belongs to another SIM.") from None
    return find(conn, sim.id)
