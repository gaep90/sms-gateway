"""Formato delle date del gateway, come la sandbox di openapi.com: `2026-12-04 14:15:11 +00:00`.

Sempre in UTC, anche nel database: le stringhe così si ordinano come le date.
Non è RFC 3339 come dichiara il file ufficiale (specifica, paragrafo 2).
"""

from __future__ import annotations

from datetime import datetime, timezone

DATE_FORMAT = "%Y-%m-%d %H:%M:%S +00:00"


def format(dt: datetime) -> str:  # noqa: A001 - nome fissato dal progetto della fase 1
    """Data nel formato del gateway. Una data senza fuso è considerata già in UTC."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime(DATE_FORMAT)


def now() -> str:
    return format(datetime.now(timezone.utc))
