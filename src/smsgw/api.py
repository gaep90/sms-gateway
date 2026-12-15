"""Endpoint dell'interfaccia copiata da openapi.com SMS v2, più la ricezione.

POST /IT-messages, POST /otp, GET /messages, GET /messages/{id}; estensione del gateway
(specifica, paragrafo 7): GET /received-messages, GET /received-messages/{id}. Il corpo e i
parametri si leggono a mano, non con modelli pydantic: la convalida deve dare i codici e i
messaggi di openapi.com, nell'ordine in cui li controlla la sandbox (vedi messages.py).
"""

from __future__ import annotations

import json
import sqlite3

from fastapi import APIRouter, Depends, Request
from starlette.concurrency import run_in_threadpool

from . import errors, messages, otp, received
from .deps import get_conn, require_token

router = APIRouter()

# Tetto del corpo delle POST: senza, una sola richiesta può esaurire la memoria del processo.
# Sopra 1,1 MB, il corpo più grande provato sulla sandbox, che lo accetta (specifica, paragrafo 3)
MAX_BODY = 2 * 1024 * 1024


def _reject_constant(name: str):
    raise ValueError(f"invalid JSON constant: {name}")


def _too_large() -> errors.ApiError:
    return errors.ApiError(413, errors.BODY_TOO_LARGE, "Request body too large")


async def _read_body(request: Request) -> bytes:
    """Il corpo, al massimo MAX_BODY byte: oltre, 413 senza leggere il resto."""
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_BODY:
        raise _too_large()
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_BODY:
            raise _too_large()
        chunks.append(chunk)
    return b"".join(chunks)


async def _json_body(request: Request):
    raw = await _read_body(request)
    try:
        # Come la sandbox: corpo vuoto e BOM sono JSON non valido (json.loads su bytes
        # accetterebbe il BOM), e così i surrogati isolati ("\ud83d"), che non si
        # potrebbero né salvare né restituire in UTF-8
        if raw.startswith(b"\xef\xbb\xbf"):
            raise ValueError("BOM")
        # NaN, Infinity e -Infinity non sono JSON (json_decode di PHP li rifiuta)
        body = json.loads(raw.decode("utf-8"), parse_constant=_reject_constant)
        # allow_nan=False: anche i numeri che traboccano (1e400 diventa inf), che PHP
        # accetterebbe ma che il gateway non saprebbe restituire in JSON
        json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
    # Anche UTF-8 non valido, e RecursionError: un JSON annidato troppo in profondità
    # ("[" * 100000) farebbe un 500 invece del 415
    except (ValueError, UnicodeError, RecursionError):
        raise errors.ApiError(415, errors.INVALID_JSON, "Invalid JSON body") from None
    return body


@router.post("/IT-messages")
async def post_it_message(request: Request, username: str = Depends(require_token),
                          conn: sqlite3.Connection = Depends(get_conn)):
    body = await _json_body(request)
    auto_sim = request.app.state.current_sim()
    # SQLite è bloccante: fuori dal ciclo degli eventi
    data = await run_in_threadpool(messages.create_it_message, conn, username, body, auto_sim=auto_sim)
    if not data["options"]["dryRun"]:
        request.app.state.notify_new_message()
    return errors.data_body(data)


@router.post("/otp")
async def post_otp(request: Request, username: str = Depends(require_token),
                   conn: sqlite3.Connection = Depends(get_conn)):
    body = await _json_body(request)
    auto_sim = request.app.state.current_sim()
    data = await run_in_threadpool(otp.create_otp, conn, username, body, auto_sim=auto_sim,
                                   text=request.app.state.settings.otp_text)
    if not data["options"]["dryRun"]:
        request.app.state.notify_new_message()
    return errors.data_body(data)


@router.get("/messages")
@router.get("/messages/")       # la sandbox risponde anche con la barra finale, senza redirect
def get_messages(request: Request, username: str = Depends(require_token),
                 conn: sqlite3.Connection = Depends(get_conn)):
    # Letti come testo: valori non numerici o negativi valgono i predefiniti, senza errore
    params = request.query_params
    return errors.data_body(messages.list_messages(conn, username, skip=params.get("skip"),
                                                   limit=params.get("limit")))


@router.get("/messages/{message_id}")
def get_message(message_id: str, username: str = Depends(require_token),
                conn: sqlite3.Connection = Depends(get_conn)):
    return errors.data_body(messages.get_message(conn, username, message_id))


@router.get("/received-messages")
@router.get("/received-messages/")
def get_received_messages(request: Request, _: str = Depends(require_token),
                          conn: sqlite3.Connection = Depends(get_conn)):
    params = request.query_params
    return errors.data_body(received.list_received(conn, skip=params.get("skip"), limit=params.get("limit")))


@router.get("/received-messages/{message_id}")
def get_received_message(message_id: str, _: str = Depends(require_token),
                         conn: sqlite3.Connection = Depends(get_conn)):
    return errors.data_body(received.get_received(conn, message_id))
