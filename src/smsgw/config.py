"""Configurazione letta dalle variabili d'ambiente.

Con systemd le variabili si impostano nel file di unità (Environment= o EnvironmentFile=).

    SMSGW_DB                 database SQLite (data/smsgw.db)
    SMSGW_HOST, SMSGW_PORT   indirizzo del servizio HTTP (127.0.0.1:8080)
    SMSGW_MODEM              porta della chiavetta: /dev/ttyACM0, COM3, socket://127.0.0.1:7001
                             (simulatore). Vuoto: nessuna chiavetta, i messaggi restano in coda
    SMSGW_MODEM_BAUD         velocità della porta seriale (115200)
    SMSGW_DELIVERY_REPORTS   1 per chiedere i rapporti di consegna alla rete, 0 per non chiederli (1)
    SMSGW_RECEIVE_URL        callback chiamata a ogni SMS ricevuto (POST JSON {"data": ...});
                             vuoto: nessuna callback
    SMSGW_RECEIVE_HEADERS    intestazioni della callback, oggetto JSON: '{"Authorization": "Bearer ..."}'
                             (nel file di systemd tra apici singoli)
    SMSGW_RECEIVE_RETRY      nuovi tentativi della callback se fallisce, 0-5 (3)
    SMSGW_DOCS               0 per non pubblicare /docs e /openapi.json (1)
    SMSGW_OTP_TEXT           testo dell'SMS di POST /otp, con {code} al posto del codice
                             ("Il tuo codice di verifica è: {code}", come openapi.com verso +39)
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

_FALSE = {"0", "false", "no", "off"}


def _flag(name: str, default: str) -> bool:
    return os.environ.get(name, default).strip().lower() not in _FALSE


@dataclass(frozen=True)
class Settings:
    db_path: Path
    host: str
    port: int
    # Valori predefiniti: così Settings(db_path=..., host=..., port=...) resta valido
    modem_url: str | None = None
    modem_baudrate: int = 115200
    delivery_reports: bool = True
    receive_url: str | None = None
    receive_headers: dict[str, str] = field(default_factory=dict)
    receive_retry: int = 3
    docs: bool = True
    otp_text: str | None = None   # None: il testo di openapi.com (otp.OTP_TEXT)

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            db_path=Path(os.environ.get("SMSGW_DB", "data/smsgw.db")),
            host=os.environ.get("SMSGW_HOST", "127.0.0.1"),
            port=int(os.environ.get("SMSGW_PORT", "8080")),
            modem_url=os.environ.get("SMSGW_MODEM", "").strip() or None,
            modem_baudrate=int(os.environ.get("SMSGW_MODEM_BAUD", "115200")),
            delivery_reports=_flag("SMSGW_DELIVERY_REPORTS", "1"),
            receive_url=_receive_url(os.environ.get("SMSGW_RECEIVE_URL", "")),
            receive_headers=_headers(os.environ.get("SMSGW_RECEIVE_HEADERS", "")),
            receive_retry=_retry(os.environ.get("SMSGW_RECEIVE_RETRY", "3")),
            docs=_flag("SMSGW_DOCS", "1"),
            otp_text=_otp_text(os.environ.get("SMSGW_OTP_TEXT", "")),
        )


def _receive_url(value: str) -> str | None:
    value = value.strip()
    if not value:
        return None
    if any(not 0x21 <= ord(c) <= 0x7E for c in value):
        # http.client rifiuterebbe ogni invio (spazi, DEL, lettere accentate da codificare)
        raise ValueError("SMSGW_RECEIVE_URL must contain only printable ASCII characters,"
                         " without spaces (percent-encode the others as %XX)")
    try:
        parts = urlsplit(value)
    except ValueError:
        raise ValueError("SMSGW_RECEIVE_URL is not valid") from None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        # Senza il valore: potrebbe contenere un segreto
        raise ValueError("SMSGW_RECEIVE_URL is not valid (http:// or https:// required)")
    if "@" in parts.netloc:
        # urllib non usa le credenziali nell'URL (e le mette nei messaggi d'errore)
        raise ValueError("SMSGW_RECEIVE_URL must not contain credentials:"
                         " use SMSGW_RECEIVE_HEADERS (e.g. Authorization)")
    try:
        port = parts.port
    except ValueError:
        port = 0
    if port == 0 and parts.netloc.rpartition("]")[2].count(":"):
        raise ValueError("SMSGW_RECEIVE_URL has an invalid port")
    return value


OTP_TEXT_MAX = 300


def _otp_text(value: str) -> str | None:
    value = value.strip()
    if not value:
        return None
    if value.count("{code}") != 1:
        raise ValueError("SMSGW_OTP_TEXT must contain {code} exactly once")
    if len(value) > OTP_TEXT_MAX:
        raise ValueError(f"SMSGW_OTP_TEXT must be at most {OTP_TEXT_MAX} characters")
    return value


def _headers(value: str) -> dict[str, str]:
    value = value.strip()
    if not value:
        return {}
    try:
        headers = json.loads(value)
    except ValueError:
        headers = None
    if not isinstance(headers, dict) or not all(isinstance(k, str) and isinstance(v, str)
                                                for k, v in headers.items()):
        # Il valore può contenere un segreto: non si ripete nel messaggio
        raise ValueError("SMSGW_RECEIVE_HEADERS must be a JSON object of strings")
    return headers


def _retry(value: str) -> int:
    try:
        retry = int(value.strip())
    except ValueError:
        retry = -1
    if not 0 <= retry <= 5:
        raise ValueError(f"SMSGW_RECEIVE_RETRY must be between 0 and 5: {value!r}")
    return retry
