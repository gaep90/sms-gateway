"""Token di accesso: creazione, elenco, revoca, verifica.

Nel database si salva solo lo SHA-256 del token. Il token in chiaro si mostra una
sola volta, alla creazione. Il nome del token è il valore di `username` nei messaggi.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone

_NAME = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


class TokenError(ValueError):
    pass


@dataclass(frozen=True)
class TokenInfo:
    name: str
    created_at: str
    revoked_at: str | None


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def create(conn: sqlite3.Connection, name: str) -> str:
    """Crea un token con questo nome e lo restituisce in chiaro."""
    if not _NAME.match(name):
        raise TokenError("Nome non valido: 1-64 caratteri tra lettere, cifre, punto, trattino, trattino basso.")
    token = secrets.token_urlsafe(32)
    try:
        conn.execute(
            "INSERT INTO api_tokens (name, token_hash, created_at) VALUES (?, ?, ?)",
            (name, _hash(token), _now()),
        )
    except sqlite3.IntegrityError:
        raise TokenError(f"Esiste già un token con nome '{name}'.") from None
    return token


def list_all(conn: sqlite3.Connection) -> list[TokenInfo]:
    rows = conn.execute("SELECT name, created_at, revoked_at FROM api_tokens ORDER BY name").fetchall()
    return [TokenInfo(r["name"], r["created_at"], r["revoked_at"]) for r in rows]


def revoke(conn: sqlite3.Connection, name: str) -> None:
    cur = conn.execute(
        "UPDATE api_tokens SET revoked_at = ? WHERE name = ? AND revoked_at IS NULL",
        (_now(), name),
    )
    if cur.rowcount == 0:
        raise TokenError(f"Nessun token attivo con nome '{name}'.")


def verify(conn: sqlite3.Connection, token: str) -> str | None:
    """Restituisce il nome del token se è valido e non revocato, altrimenti None."""
    if not token:
        return None
    row = conn.execute(
        "SELECT name FROM api_tokens WHERE token_hash = ? AND revoked_at IS NULL",
        (_hash(token),),
    ).fetchone()
    return row["name"] if row else None
