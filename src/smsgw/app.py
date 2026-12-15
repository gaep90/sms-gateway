"""Applicazione FastAPI.

Infrastruttura (database, autenticazione, formato degli errori) e gli endpoint
dell'interfaccia di api.py. `get_conn` e `require_token` stanno in deps.py e sono
reimportati qui per chi li importa da `smsgw.app`.

`app.state.current_sim` (SIM da usare quando `sender` manca) e
`app.state.notify_new_message` (sveglia chi invia) sono no-op senza chiavetta. Con
SMSGW_MODEM impostato il lavoratore (worker.py) parte all'avvio, li sostituisce e si
ferma allo spegnimento; resta in `app.state.worker` (None senza chiavetta).

Con SMSGW_RECEIVE_URL parte anche il thread delle callback degli SMS ricevuti
(notifier.py), svegliato dal lavoratore a ogni SMS ricomposto: `app.state.notifier`.

/openapi.json è il file static/openapi.json (derivato da quello di openapi.com, generato
fuori dal pacchetto): FastAPI non saprebbe descrivere i corpi, che api.py legge a mano.
/docs è Swagger UI su quel file. Senza token; si spengono con SMSGW_DOCS=0.
"""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from importlib import resources

from fastapi import FastAPI
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import HTMLResponse, JSONResponse

from . import __version__, api, db, errors
from .config import Settings
from .deps import get_conn, require_token
from .notifier import Notifier
from .worker import Worker

__all__ = ["create_app", "get_conn", "require_token"]


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Migrazioni e WAL una volta all'avvio; le richieste aprono connessioni proprie
        db.connect(settings.db_path).close()
        notifier = None
        if settings.receive_url:
            notifier = Notifier(settings)
            app.state.notifier = notifier
            notifier.start()
        worker = None
        if settings.modem_url:
            worker = Worker(settings)
            if notifier is not None:
                worker.on_received = notifier.wake
            app.state.worker = worker
            app.state.current_sim = worker.current_sim
            app.state.notify_new_message = worker.wake
            worker.start()
        try:
            yield
        finally:
            # Entro TimeoutStopSec di systemd (30 s): il thread delle callback si avvisa
            # subito, così non aspetta il lavoratore prima di abbandonare un POST lento
            if notifier is not None:
                notifier.signal_stop()
            if worker is not None:
                worker.stop()
            if notifier is not None:
                notifier.stop()

    app = FastAPI(
        title="Gateway SMS",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.settings = settings
    app.state.current_sim = lambda: None
    app.state.notify_new_message = lambda: None
    app.state.worker = None
    app.state.notifier = None
    errors.install_handlers(app)
    app.include_router(api.router)
    if settings.docs:
        _install_docs(app)
    return app


def _install_docs(app: FastAPI) -> None:
    spec = json.loads(resources.files("smsgw").joinpath("static/openapi.json").read_text(encoding="utf-8"))
    spec["info"]["version"] = __version__

    @app.get("/openapi.json", include_in_schema=False)
    def openapi_json() -> JSONResponse:
        return JSONResponse(spec)

    @app.get("/docs", include_in_schema=False)
    def swagger_ui() -> HTMLResponse:
        return get_swagger_ui_html(openapi_url="/openapi.json", title="smsgw API")
