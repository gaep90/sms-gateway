"""Identificativi nel formato ObjectId (24 caratteri esadecimali), come openapi.com.

Struttura come MongoDB: 4 byte di secondi Unix, 5 byte casuali per processo,
3 byte di contatore. Gli id generati nello stesso processo sono crescenti nel tempo.
"""

from __future__ import annotations

import os
import re
import threading
import time

_OBJECT_ID = re.compile(r"^[0-9a-f]{24}$")
_lock = threading.Lock()
_process_random = os.urandom(5)
_counter = int.from_bytes(os.urandom(3), "big")


def new_id() -> str:
    global _counter
    with _lock:
        _counter = (_counter + 1) % 0x1000000
        counter = _counter
    return (
        int(time.time()).to_bytes(4, "big")
        + _process_random
        + counter.to_bytes(3, "big")
    ).hex()


def is_object_id(value: str) -> bool:
    return bool(_OBJECT_ID.match(value))
