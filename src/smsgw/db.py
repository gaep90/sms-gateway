"""Database SQLite: apertura e migrazioni.

La versione dello schema è in PRAGMA user_version. Ogni voce di MIGRATIONS porta lo
schema dalla versione i alla i+1 e non va mai modificata dopo il rilascio: le
modifiche successive si aggiungono come nuove voci.
"""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

MIGRATIONS: list[str] = [
    # 0 -> 1: schema iniziale
    """
    CREATE TABLE api_tokens (
        id          INTEGER PRIMARY KEY,
        name        TEXT NOT NULL UNIQUE,
        token_hash  TEXT NOT NULL UNIQUE,
        created_at  TEXT NOT NULL,
        revoked_at  TEXT
    );

    -- Una riga per SIM conosciuta, riconosciuta dall'IMSI e non dalla porta.
    CREATE TABLE sims (
        id          TEXT PRIMARY KEY,               -- ObjectId, esposto da /senders
        name        TEXT UNIQUE,                    -- nome usabile in `sender`, 3-11 caratteri
        msisdn      TEXT UNIQUE,                    -- numero senza +39, usabile in `sender`
        imsi        TEXT NOT NULL UNIQUE,
        iccid       TEXT,
        imei        TEXT,                           -- chiavetta in cui è stata vista l'ultima volta
        created_at  TEXT NOT NULL,
        updated_at  TEXT NOT NULL,
        CHECK (name IS NULL OR length(name) BETWEEN 3 AND 11)
    );

    -- Messaggi inviati: i campi seguono MessageResponse del file OpenAPI ufficiale.
    CREATE TABLE messages (
        id                   TEXT PRIMARY KEY,      -- ObjectId
        username             TEXT NOT NULL,
        endpoint             TEXT NOT NULL CHECK (endpoint IN ('IT', 'ES', 'WW', 'OTP')),
        state                TEXT NOT NULL CHECK (state IN
                               ('NEW', 'PENDING', 'UNDELIVERABLE', 'DELIVERED', 'EXPIRED', 'REJECTED')),
        sender               TEXT,                  -- valore restituito nella risposta
        requested_sender     TEXT,                  -- valore ricevuto nella richiesta
        sim_id               TEXT REFERENCES sims(id),
        recipient            TEXT NOT NULL,
        international_prefix TEXT,
        country_code         TEXT,
        message              TEXT NOT NULL,
        encoding             TEXT NOT NULL CHECK (encoding IN ('GSM-7', 'UCS-2')),
        characters_count     INTEGER NOT NULL,
        message_count        INTEGER NOT NULL,
        price                REAL NOT NULL DEFAULT 0,
        total_price          REAL NOT NULL DEFAULT 0,
        blocklisted          INTEGER NOT NULL DEFAULT 0,
        blocklisted_reason   TEXT,
        options_json         TEXT,
        callback_json        TEXT,
        error                TEXT,                  -- motivo tecnico di un fallimento, solo interno
        created_at           TEXT NOT NULL,
        updated_at           TEXT NOT NULL,
        sent_at              TEXT,
        delivered_at         TEXT
    );
    CREATE INDEX messages_created ON messages (created_at, id);
    CREATE INDEX messages_recipient ON messages (recipient, created_at);

    -- Una riga per parte inviata: serve per i rapporti di consegna (riferimento +CMGS).
    CREATE TABLE message_parts (
        message_id   TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
        part_no      INTEGER NOT NULL,
        pdu          TEXT NOT NULL,
        mr           INTEGER,                       -- message reference restituito da +CMGS
        state        TEXT NOT NULL DEFAULT 'NEW',
        sent_at      TEXT,
        status_at    TEXT,
        status       INTEGER,                       -- TP-ST del rapporto di consegna
        PRIMARY KEY (message_id, part_no)
    );
    """,
    # 1 -> 2: lavoratore della chiavetta (fase 1). Solo aggiunte.
    # sims.msisdn è salvato con il prefisso e senza '+' ("393331234567"): il commento
    # della versione 1 ("senza +39") è superato, ma lo schema 1 non si tocca.
    # message_parts.state: NEW, SENDING (passata alla chiavetta, esito non noto), SENT,
    # PENDING (rapporto temporaneo), DELIVERED, UNDELIVERABLE.
    """
    -- Rapporto di consegna (+CDS): si cerca la parte per riferimento e stato
    CREATE INDEX message_parts_mr ON message_parts (mr, status);
    -- Coda del lavoratore e scadenza delle 48 ore
    CREATE INDEX messages_state ON messages (state, created_at);
    """,
    # 2 -> 3: tentativi d'invio per messaggio, per non ripetere senza limite le parti
    # che potrebbero essere già partite
    """
    ALTER TABLE messages ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0;
    """,
    # 3 -> 4: OTP (POST /otp) e SMS ricevuti (GET /received-messages)
    """
    -- OTP: codice e opzioni della risposta; priority 1 passa davanti agli SMS normali
    ALTER TABLE messages ADD COLUMN otp TEXT;
    ALTER TABLE messages ADD COLUMN otp_options_json TEXT;
    ALTER TABLE messages ADD COLUMN priority INTEGER NOT NULL DEFAULT 0;

    -- Codici OTP riusabili (cacheSeconds): anche quelli delle prove (dryRun), come la sandbox
    CREATE TABLE otp_cache (
        id          INTEGER PRIMARY KEY,
        username    TEXT NOT NULL,
        recipient   TEXT NOT NULL,
        code        TEXT NOT NULL,
        created_at  TEXT NOT NULL,
        expires_at  TEXT NOT NULL
    );
    CREATE INDEX otp_cache_lookup ON otp_cache (username, recipient, expires_at);

    -- SMS ricevuti, ricomposti dalle parti
    CREATE TABLE received_messages (
        id                 TEXT PRIMARY KEY,        -- ObjectId
        sim_id             TEXT REFERENCES sims(id),
        sender             TEXT NOT NULL,           -- cifre senza '+', o nome alfanumerico
        recipient          TEXT,                    -- SIM come si scrive in `sender`: nome o numero senza 39
        message            TEXT NOT NULL,
        encoding           TEXT NOT NULL,           -- GSM-7, UCS-2, 8-bit
        message_count      INTEGER NOT NULL,        -- parti dichiarate dal mittente
        parts_received     INTEGER NOT NULL,        -- minore di message_count: parti perse
        received_at        TEXT NOT NULL,           -- data della rete (TP-SCTS) della prima parte
        created_at         TEXT NOT NULL,           -- quando il gateway l'ha ricomposto
        callback_state     TEXT CHECK (callback_state IN ('PENDING', 'DONE', 'FAILED')),
        callback_attempts  INTEGER NOT NULL DEFAULT 0,
        callback_next_at   TEXT,
        callback_error     TEXT
    );
    CREATE INDEX received_created ON received_messages (created_at, id);
    CREATE INDEX received_callback ON received_messages (callback_state, callback_next_at);

    -- Una riga per PDU letto dalla chiavetta. Lo stesso PDU letto due volte (cancellazione
    -- dalla SIM non riuscita, processo caduto) non si duplica: UNIQUE (sim_id, pdu).
    CREATE TABLE received_parts (
        id           INTEGER PRIMARY KEY,
        sim_id       TEXT NOT NULL REFERENCES sims(id),
        pdu          TEXT NOT NULL,
        sender       TEXT NOT NULL,
        concat_ref   INTEGER,                       -- NULL per un SMS di una parte
        part_total   INTEGER NOT NULL,
        part_no      INTEGER NOT NULL,
        stored_at    TEXT NOT NULL,
        message_id   TEXT REFERENCES received_messages(id),   -- NULL finché non è ricomposto
        UNIQUE (sim_id, pdu)
    );
    CREATE INDEX received_parts_open ON received_parts (message_id, sim_id, sender, concat_ref);
    """,
    # 4 -> 5: GET /messages per token; quarantena degli SMS ricevuti illeggibili
    """
    CREATE INDEX messages_username ON messages (username, created_at, id);

    -- PDU ricevuti che il gateway non sa leggere: salvati qui e poi cancellati dalla SIM,
    -- così non ne occupano la memoria. Si esaminano a mano (sqlite3).
    CREATE TABLE received_quarantine (
        id         INTEGER PRIMARY KEY,
        sim_id     TEXT NOT NULL REFERENCES sims(id),
        pdu        TEXT NOT NULL,
        source     TEXT NOT NULL CHECK (source IN ('SIM', 'CMT')),  -- memoria della SIM o +CMT
        reason     TEXT NOT NULL,
        stored_at  TEXT NOT NULL,
        UNIQUE (sim_id, pdu)
    );
    """,
]

SCHEMA_VERSION = len(MIGRATIONS)


def open_connection(path: Path | str) -> sqlite3.Connection:
    """Apre una connessione senza toccare lo schema.

    Una connessione sqlite3 non va usata da più thread insieme: il servizio ne apre
    una per richiesta (vedi app.get_conn). check_same_thread=False serve solo perché
    FastAPI può aprire e chiudere la stessa connessione su thread diversi, mai insieme.
    """
    conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def connect(path: Path | str) -> sqlite3.Connection:
    """Apre il database, creando la cartella se serve, attiva WAL e applica le migrazioni.

    Da usare all'avvio e nei comandi, non per ogni richiesta.
    """
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = open_connection(path)
    try:
        if str(path) != ":memory:":
            _retry_locked(lambda: conn.execute("PRAGMA journal_mode = WAL"))
        migrate(conn)
    except BaseException:
        conn.close()
        raise
    return conn


def _retry_locked(action, timeout: float = 5.0):
    """Ripete un'azione finché il database è bloccato da un altro processo.

    Il passaggio a WAL su un file nuovo non rispetta busy_timeout.
    """
    deadline = time.monotonic() + timeout
    while True:
        try:
            return action()
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc) or time.monotonic() > deadline:
                raise
            time.sleep(0.05)


def migrate(conn: sqlite3.Connection) -> int:
    """Porta lo schema all'ultima versione. Restituisce la versione finale.

    La versione si rilegge dentro la transazione di scrittura: se due processi aprono
    insieme un database nuovo, il secondo trova le migrazioni già applicate.
    """
    while True:
        conn.execute("BEGIN IMMEDIATE")
        try:
            current = conn.execute("PRAGMA user_version").fetchone()[0]
            if current > SCHEMA_VERSION:
                raise RuntimeError(
                    f"Il database è alla versione {current}, più recente di questo programma ({SCHEMA_VERSION})."
                )
            if current == SCHEMA_VERSION:
                conn.execute("COMMIT")
                return SCHEMA_VERSION
            # executescript farebbe COMMIT da solo: le istruzioni si eseguono una per una.
            for statement in _split_sql(MIGRATIONS[current]):
                conn.execute(statement)
            conn.execute(f"PRAGMA user_version = {current + 1}")
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise


def _split_sql(script: str) -> list[str]:
    """Divide uno script in istruzioni complete, usando sqlite3.complete_statement."""
    statements: list[str] = []
    buffer = ""
    for line in script.splitlines(keepends=True):
        buffer += line
        if sqlite3.complete_statement(buffer):
            if buffer.strip():
                statements.append(buffer.strip())
            buffer = ""
    if buffer.strip():
        raise ValueError(f"Istruzione SQL incompleta: {buffer.strip()[:80]}")
    return statements
