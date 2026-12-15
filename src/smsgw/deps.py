"""Dipendenze FastAPI condivise dagli endpoint: connessione al database e token.

Stanno qui e non in app.py perché api.py le usa e app.py include api.py: tenerle in
app.py creerebbe un'importazione circolare. app.py le reimporta, così
`from smsgw.app import require_token` continua a funzionare.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator

from fastapi import Depends, Request

from . import db, errors, tokens


def get_conn(request: Request) -> Iterator[sqlite3.Connection]:
    """Una connessione SQLite per richiesta: una connessione condivisa tra i thread
    del threadpool non è sicura (risultati scambiati tra richieste)."""
    conn = db.open_connection(request.app.state.settings.db_path)
    try:
        yield conn
    finally:
        conn.close()


def require_token(request: Request, conn: sqlite3.Connection = Depends(get_conn)) -> str:
    """Verifica `Authorization: Bearer <token>` e restituisce il nome del token (username).

    Rigido come la sandbox: con `bearer` minuscolo o con due spazi prima del token
    risponde "Missing Token".
    """
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme != "Bearer" or not token.strip() or token[0].isspace():
        raise errors.ApiError(401, errors.MISSING_TOKEN, "Missing Token")
    username = tokens.verify(conn, token)
    if username is None:
        raise errors.ApiError(401, errors.WRONG_TOKEN, "Wrong Token")
    return username
