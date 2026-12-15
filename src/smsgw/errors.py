"""Busta delle risposte e codici di errore, come li restituisce openapi.com.

Errori: la busta della sandbox più il campo `code` del file ufficiale, con lo stesso
valore di `error` (specifica, paragrafo 2):

    {"success": false, "message": "...", "error": 2013, "code": 2013, "data": null}

Risposte riuscite: `{"data": ..., "success": true, "message": "", "error": null}`.

`error`/`code` è un codice interno di openapi.com, non lo stato HTTP. I valori sono
quelli registrati sulla sandbox (specifica, paragrafo 3). Alcuni sono decimali (125.22).
I codici propri del gateway, dove openapi.com non ne ha uno, stanno nell'intervallo 9xxx.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

Code = int | float


class ApiError(Exception):
    def __init__(self, status: int, code: Code, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


# Registrati sulla sandbox il 04/12/2026
MISSING_TOKEN = 125.18         # 401 "Missing Token"; anche senza intestazione (la sandbox lì dà 403 HTML)
WRONG_TOKEN = 125.22           # 401 "Wrong Token"
INVALID_JSON = 141             # 415 "Invalid JSON body"
CALLBACK_URL = 704             # 422 "malformed 'url' parameter, must be a valid url in 'callback'"
CALLBACK_SCHEME = 706          # 422 "'url' parameter must start with 'http' or 'https'"
CALLBACK_HEADERS = 711         # 422 "Exceeded maximum length (2kb) of the headers: <bit>"
CALLBACK_RETRY = 740           # 422 "Invalid retry Parameter min:0 max:5"
MESSAGES_NOT_FOUND = 1010      # 404 "No messages found." (GET /messages senza messaggi)
WRONG_ID = 1011                # 400 "Wrong id."
MESSAGE_NOT_FOUND = 1012       # 404 "No messages found." (GET /messages/{id}); anche /senders vuoto
MISSING_RECIPIENT = 2010       # 422 "Invalid Recipient"
INVALID_RECIPIENT = 2011       # 422 "Invalid mobile phone number. Use E.164 format."
NOT_MOBILE = 2012              # 422 "Invalid or unknown mobile phone number."
WRONG_COUNTRY = 2013           # 422 "The recipient number does not belong to the supported country for this endpoint (IT)."
EMPTY_MESSAGE = 2030           # 422 "Empty Message"
TOO_LONG = 2031                # 422 "Message too long. It will be sent as 2 messages."
SENDER_NOT_APPROVED = 2065     # 422 "Sender 'X' is not approved for country 'IT'. ..."

# Dal file OpenAPI 1.6.2 (esempi di POST /otp), non ancora visti sulla sandbox
OTP_INVALID_LENGTH = 3010      # 422 "Length must be between 4 and 10."

# Propri del gateway (intervallo 9xxx)
ONLY_ITALY = 9001              # 422 su /ES-, /WW-messages e /otp verso un numero non +39
ONLY_ITALY_MESSAGE = "This gateway only sends to Italian (+39) numbers."
BODY_TOO_LARGE = 9002          # 413 corpo oltre api.MAX_BODY (la sandbox accetta almeno 1,1 MB)


def error_body(code: Code, message: str) -> dict[str, Any]:
    return {"success": False, "message": message, "error": code, "code": code, "data": None}


def data_body(data: Any) -> dict[str, Any]:
    return {"data": data, "success": True, "message": "", "error": None}


def install_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(error_body(exc.code, exc.message), status_code=exc.status)

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        # Percorsi e metodi inesistenti: openapi.com non ha un codice registrato
        message = exc.detail if isinstance(exc.detail, str) else "Error"
        return JSONResponse(error_body(exc.status_code, message), status_code=exc.status_code,
                            headers=getattr(exc, "headers", None))

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        problems = exc.errors()
        if any(p.get("type") == "json_invalid" for p in problems):
            return JSONResponse(error_body(INVALID_JSON, "Invalid JSON body"), status_code=415)
        # Provvisorio: ogni campo va convalidato dall'endpoint con il codice di openapi.com
        first = problems[0] if problems else {}
        where = ".".join(str(p) for p in first.get("loc", ()) if p != "body")
        message = f"{where}: {first.get('msg', 'invalid value')}" if where else first.get("msg", "Invalid request")
        return JSONResponse(error_body(422, message), status_code=422)
