"""Callback degli SMS ricevuti (specifica, paragrafo 7).

Un thread a parte, perché una callback lenta (fino a 30 secondi) non deve fermare la
chiavetta. Invia `POST <SMSGW_RECEIVE_URL>` con corpo JSON `{"data": <messaggio ricevuto>}`,
lo stesso oggetto di GET /received-messages/{id}, e le intestazioni di
SMSGW_RECEIVE_HEADERS. Riuscita: risposta 2xx. Altrimenti riprova fino a
SMSGW_RECEIVE_RETRY volte, con attese crescenti (RETRY_BASE, poi il doppio, ...).

I redirect non si seguono: urllib trasformerebbe il POST in un GET senza corpo e
manderebbe le intestazioni (anche Authorization) al nuovo indirizzo. Un 3xx è un fallimento.
Ogni tentativo ha un limite complessivo di TIMEOUT secondi, risoluzione del nome compresa:
il POST gira in un thread suo e, se non finisce in tempo, si abbandona e conta come fallito.
Il destinatario può quindi ricevere due volte lo stesso SMS (consegna almeno una volta).

Lo stato è nel database (callback_state): le callback in sospeso ripartono dopo un riavvio.
"""

from __future__ import annotations

import http.client
import json
import logging
import sqlite3
import threading
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Callable

from . import __version__, db, received, timefmt
from .config import Settings

log = logging.getLogger("smsgw.notifier")

TIMEOUT = 30.0          # come le callback di openapi.com
RETRY_BASE = 30.0       # secondi prima del primo nuovo tentativo
RETRY_MAX = 3600.0


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ARG002
        return None     # urllib restituisce allora il 3xx come HTTPError


_opener = urllib.request.build_opener(_NoRedirect)


def post_json(url: str, body: dict, headers: dict[str, str], timeout: float) -> int:
    """POST JSON; restituisce lo stato HTTP. Errori di rete: OSError, HTTPException."""
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(url, data=data, method="POST", headers={
        "Content-Type": "application/json",
        "User-Agent": f"smsgw/{__version__}",
        **headers,
    })
    try:
        with _opener.open(request, timeout=timeout) as response:
            return response.status
    except urllib.error.HTTPError as exc:
        return exc.code


def _describe(exc: BaseException) -> str:
    """Motivo di un errore, per log e database, senza il testo dell'eccezione.

    Il testo di alcune eccezioni di urllib e http.client contiene parti dell'URL, che
    potrebbero includere dati riservati; il tipo basta a capire il problema."""
    if isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, BaseException):
        return f"URLError({type(exc.reason).__name__})"
    if isinstance(exc, (TimeoutError, ConnectionError, http.client.HTTPException)):
        return type(exc).__name__
    if isinstance(exc, OSError) and exc.errno is not None:
        return f"{type(exc).__name__}(errno {exc.errno})"
    return type(exc).__name__


class _Deadline(Exception):
    """Il POST non è finito entro TIMEOUT."""


class Notifier:
    idle_wait = 5.0     # controllo delle callback in sospeso anche senza sveglia

    def __init__(self, settings: Settings, *, post: Callable[..., int] = post_json,
                 clock: Callable[[], datetime] | None = None):
        if not settings.receive_url:
            raise ValueError("serve SMSGW_RECEIVE_URL")
        self.settings = settings
        self._post = post
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._conn: sqlite3.Connection | None = None
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        # POST abbandonato allo scadere del tempo, che può restare vivo finché il server
        # manda qualcosa (il timeout di urllib vale per singola lettura): finché non finisce
        # non se ne apre un altro, così i thread e le connessioni non si accumulano
        self._abandoned: threading.Thread | None = None

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self.run, name="smsgw-notifier", daemon=True)
        self._thread.start()

    def signal_stop(self) -> None:
        """Chiede l'arresto senza aspettare: un POST in corso viene abbandonato."""
        self._stop.set()
        self._wake.set()

    def stop(self, timeout: float = 5.0) -> None:
        """Ferma il thread. Una callback in corso non si aspetta oltre `timeout`: resta in
        sospeso nel database e riparte al prossimo avvio."""
        self.signal_stop()
        if self._thread is not None:
            self._thread.join(timeout)
            if self._thread.is_alive():
                log.warning("il thread delle callback non si è fermato entro %.0f s", timeout)
            self._thread = None

    def wake(self) -> None:
        self._wake.set()

    def run(self) -> None:
        try:
            while not self._stop.is_set():
                try:
                    worked = self.step()
                except Exception:  # noqa: BLE001 - il thread non deve morire
                    log.exception("errore nell'invio delle callback")
                    worked = False
                if not worked:
                    self._wake.wait(self.idle_wait)
                    self._wake.clear()
        finally:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    @property
    def conn(self) -> sqlite3.Connection:
        if self._conn is None:
            self._conn = db.open_connection(self.settings.db_path)
        return self._conn

    def step(self) -> bool:
        """Invia la prossima callback dovuta. True se ne ha tentata una."""
        now = timefmt.format(self._clock())
        row = self.conn.execute(
            "SELECT * FROM received_messages WHERE callback_state = 'PENDING'"
            " AND (callback_next_at IS NULL OR callback_next_at <= ?)"
            " ORDER BY created_at, id LIMIT 1",
            (now,),
        ).fetchone()
        if row is None or self._stop.is_set():
            return False
        if self._abandoned is not None:
            if self._abandoned.is_alive():
                return False
            self._abandoned = None
        error = None
        try:
            status = self._post_with_deadline({"data": received.to_response(row)})
            if not isinstance(status, int) or not 200 <= status < 300:
                error = f"HTTP {status}"
        except _Deadline:
            error = f"nessuna risposta entro {TIMEOUT:.0f} s"
        except Exception as exc:  # noqa: BLE001 - rete, TLS, HTTP malformato, URL: tutti tentativi falliti
            error = _describe(exc)
        if self._stop.is_set() and error is not None:
            return False        # arresto durante il POST: il tentativo non conta
        attempts = row["callback_attempts"] + 1
        if error is None:
            self.conn.execute(
                "UPDATE received_messages SET callback_state = 'DONE', callback_attempts = ?,"
                " callback_next_at = NULL, callback_error = NULL WHERE id = ?",
                (attempts, row["id"]))
            log.info("callback dell'SMS ricevuto %s inviata", row["id"])
        elif attempts > self.settings.receive_retry:
            self.conn.execute(
                "UPDATE received_messages SET callback_state = 'FAILED', callback_attempts = ?,"
                " callback_next_at = NULL, callback_error = ? WHERE id = ?",
                (attempts, error, row["id"]))
            log.warning("callback dell'SMS ricevuto %s fallita dopo %d tentativi: %s", row["id"], attempts, error)
        else:
            wait = min(RETRY_BASE * 2 ** (attempts - 1), RETRY_MAX)
            next_at = timefmt.format(self._clock() + timedelta(seconds=wait))
            self.conn.execute(
                "UPDATE received_messages SET callback_attempts = ?, callback_next_at = ?,"
                " callback_error = ? WHERE id = ?",
                (attempts, next_at, error, row["id"]))
            log.warning("callback dell'SMS ricevuto %s non riuscita (%s): nuovo tentativo alle %s",
                        row["id"], error, next_at)
        return True

    def _post_with_deadline(self, body: dict) -> int:
        """Esegue il POST con un limite complessivo di TIMEOUT secondi.

        Il timeout di urllib vale per ogni singola operazione sul socket (e non per la
        risoluzione del nome): un server lento può tenerlo occupato molto più a lungo."""
        result: dict = {}

        def call() -> None:
            try:
                result["status"] = self._post(self.settings.receive_url, body,
                                              self.settings.receive_headers, TIMEOUT)
            except BaseException as exc:  # noqa: BLE001 - riportata al chiamante
                result["error"] = exc

        thread = threading.Thread(target=call, name="smsgw-callback-post", daemon=True)
        thread.start()
        deadline = TIMEOUT
        while thread.is_alive() and deadline > 0 and not self._stop.is_set():
            thread.join(min(0.5, deadline))
            deadline -= 0.5
        if thread.is_alive():
            self._abandoned = thread
            raise _Deadline()
        if "error" in result:
            raise result["error"]
        return result["status"]
