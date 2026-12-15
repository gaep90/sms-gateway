"""Lavoratore della chiavetta: invia i messaggi in coda e applica i rapporti di consegna.

Un thread per chiavetta (in fase 1 una sola). Il thread è l'unico a parlare con la
chiavetta e ha una connessione SQLite sua; l'API comunica con lui solo attraverso il
database, `wake()` (c'è un messaggio nuovo) e `current_sim()` (SIM per `sender` mancante).

Stati (specifica, paragrafo 6.1): NEW in coda → PENDING quando la chiavetta ha confermato
tutte le parti → DELIVERED / UNDELIVERABLE dai rapporti di consegna; NEW o PENDING da
più di 48 ore → EXPIRED.

Errori dell'invio:
- rifiuto del messaggio (+CMS ERROR 0-255: causa di rete o TP-FCS; 304/305: PDU non
  valido): UNDELIVERABLE, con il motivo nella colonna interna `error`;
- tutti gli altri (rete assente, SIM o chiavetta in errore, ERROR, nessuna risposta):
  guasti della chiavetta, non del messaggio. Il messaggio resta NEW e gli invii si
  sospendono per `retry_wait`: la coda non si svuota in UNDELIVERABLE per un guasto;
- testo che non entra in 255 parti: REJECTED (lo rifiuta il gateway, non la rete).

Le parti di un messaggio si salvano tutte prima di inviarle. Se un tentativo si
interrompe, il successivo invia solo le parti mancanti, con lo stesso PDU. Un tentativo
interrotto dopo che qualcosa può essere partito conta in `attempts`: oltre MAX_ATTEMPTS
il messaggio diventa UNDELIVERABLE, così una parte non si ripete all'infinito.

Prima di passare una parte alla chiavetta la si segna SENDING nel database. Se l'invio
non finisce con una risposta chiara (nessuna risposta, chiavetta staccata a metà,
processo caduto) la parte resta SENDING: può essere partita. Il tentativo successivo la
trova così e conta un tentativo prima di rimandarla. Prova del 04/12/2026: la ZTE si
staccava dalla USB subito dopo ogni invio e, senza questo conteggio, lo stesso SMS
ripartiva a ogni ricollegamento.

Se la chiavetta sparisce (errore della porta, nessuna risposta) il lavoratore la chiude e
riprova ad aprirla con attese crescenti fino a `reconnect_max`.

Coda: gli OTP (priority 1) partono prima degli altri messaggi in attesa; un messaggio già
iniziato finisce prima, perché le parti si inviano tutte nello stesso giro.

SMS ricevuti (specifica, paragrafo 7): la chiavetta li salva sulla SIM e li segnala con
+CMTI. Il lavoratore legge la memoria (AT+CMGL) all'apertura, a ogni +CMTI e comunque ogni
`inbox_interval`; salva ogni PDU nel database e solo dopo lo cancella dalla SIM. Anche gli
SMS già sulla SIM prima dell'avvio si importano. Un PDU illeggibile va nella tabella
`received_quarantine` e si cancella dalla SIM quando una seconda lettura lo trova uguale:
lasciato sulla SIM ne occuperebbe un posto per sempre, e pochi SMS malformati la
riempirebbero (decisione del 15/12/2026); la seconda lettura evita di cancellare un SMS buono
letto storpiato una volta. Resta sulla SIM un PDU di lunghezza diversa da quella di +CMGL
(modem/device.py): il suo indice non è affidabile e AT+CMGD potrebbe cancellare un altro SMS.
"""

from __future__ import annotations

import logging
import random
import sqlite3
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Callable

from . import db, received, sims, timefmt
from .config import Settings
from .messages import SimRef, _sim_sender
from .modem.at import AtError, Urc
from .modem.device import RECEIVED_STATES, Modem, ModemError
from .modem.pdu import build_submit_pdus, message_type, parse_status_report, report_outcome

log = logging.getLogger("smsgw.worker")

# Scadenza dei tentativi (specifica, paragrafo 4.6)
EXPIRY = timedelta(hours=48)

# +CMS ERROR transitori (TS 27.005, 3.2.5): SIM occupata, rete assente, timeout di rete.
# Gli altri (es. 500 errore sconosciuto, 304 PDU non valido) rendono il messaggio
# non consegnabile: riprovarli fermerebbe la coda per 48 ore.
TRANSIENT_CMS = frozenset({314, 331, 332})   # (solo per riferimento: vedi _message_rejected)

# Tentativi che potrebbero aver inviato qualcosa, prima di rinunciare al messaggio
MAX_ATTEMPTS = 3

# Registrazione di +CREG: 1 rete di casa, 5 roaming
_REGISTERED = (1, 5)


def _message_rejected(exc: AtError) -> bool:
    """Errore del messaggio e non della chiavetta (TS 27.005, 3.2.5): cause di rete e
    TP-FCS (0-255), PDU o testo non validi (304, 305)."""
    return exc.kind == "CMS" and exc.code is not None and (exc.code <= 255 or exc.code in (304, 305))


class _StoredPdu:
    """PDU salvato in message_parts, nella forma che Modem.send si aspetta."""

    def __init__(self, hex_pdu: str, tpdu_length: int):
        self.hex = hex_pdu
        self.tpdu_length = tpdu_length


class Worker:
    # Attese in secondi. Attributi di classe: i test li accorciano sull'istanza.
    idle_wait = 0.5               # attesa senza lavoro, interrotta da wake()
    registration_interval = 10.0  # ogni quanto si rilegge +CREG
    sim_refresh_interval = 2.0    # ogni quanto si rilegge la SIM (nome e numero cambiati a mano)
    expiry_interval = 60.0        # ogni quanto si cercano i messaggi scaduti
    retry_wait = 30.0             # pausa degli invii dopo un errore transitorio
    reconnect_initial = 1.0       # prima attesa prima di riaprire la chiavetta
    reconnect_max = 30.0          # attesa massima tra due tentativi
    inbox_interval = 60.0         # lettura della memoria della SIM anche senza +CMTI

    def __init__(self, settings: Settings, *, modem_factory: Callable[[], Modem] | None = None,
                 clock: Callable[[], datetime] | None = None):
        self.settings = settings
        self._factory = modem_factory or (
            lambda: Modem(settings.modem_url, baudrate=settings.modem_baudrate))
        # Orologio delle date salvate e della scadenza: i test lo spostano in avanti
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._conn: sqlite3.Connection | None = None
        self._modem: Modem | None = None
        self._sim: SimRef | None = None
        self._sim_lock = threading.Lock()
        self._reports: deque[str] = deque()
        self._incoming: deque[str] = deque()     # PDU arrivati con +CMT (non salvati sulla SIM)
        self._scan_inbox = False
        self._next_inbox = 0.0
        # Memorie indicate da +CMTI diverse da quella letta di solito (es. "ME")
        self._cmti_memories: set[str] = set()
        self._memory_warned: set[str] = set()
        # Chiamata dopo ogni SMS ricevuto e ricomposto (sveglia chi invia le callback)
        self.on_received: Callable[[], None] = lambda: None
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._registered = False
        self._next_registration = 0.0
        self._next_sim_refresh = 0.0
        self._next_expiry = 0.0
        self._pause_until = 0.0

    # --- interfaccia per l'applicazione ----------------------------------------

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self.run, name="smsgw-worker", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 10.0) -> None:
        """Ferma il thread. Un invio in corso finisce prima (al massimo SEND_TIMEOUT)."""
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout)
            if self._thread.is_alive():
                log.warning("il lavoratore non si è fermato entro %.0f s", timeout)
            self._thread = None

    def wake(self) -> None:
        """Un messaggio nuovo è in coda: interrompe l'attesa del thread."""
        self._wake.set()

    def current_sim(self) -> SimRef | None:
        """SIM della chiavetta collegata, None se nessuna è pronta. Sicura tra thread."""
        with self._sim_lock:
            return self._sim

    # --- ciclo del thread ---------------------------------------------------------

    def run(self) -> None:
        delay = self.reconnect_initial
        try:
            while not self._stop.is_set():
                try:
                    self.connect()
                    delay = self.reconnect_initial
                    while not self._stop.is_set():
                        if not self.step():
                            self._wake.wait(self.idle_wait)
                except (OSError, AtError, ModemError) as exc:
                    # OSError comprende serial.SerialException: chiavetta staccata
                    if not self._stop.is_set():
                        log.warning("chiavetta non disponibile: %s; nuovo tentativo tra %.0f s", exc, delay)
                except Exception:  # noqa: BLE001 - il thread non deve morire
                    if not self._stop.is_set():
                        log.exception("errore del lavoratore; nuovo tentativo tra %.0f s", delay)
                finally:
                    self.disconnect()
                self._pause(delay)
                delay = min(delay * 2, self.reconnect_max)
        finally:
            self.close()

    def connect(self) -> SimRef:
        """Apre e prepara la chiavetta, registra la SIM. Errori: OSError, AtError, ModemError."""
        modem = self._factory()
        modem.on_urc = self._on_urc
        self._modem = modem
        modem.open()
        info = modem.init(delivery_reports=self.settings.delivery_reports)
        sim, new = sims.register_seen(self.conn, imsi=info.imsi, iccid=info.iccid, imei=info.imei,
                                      msisdn=info.msisdn, now=self._now())
        with self._sim_lock:
            self._sim = sim
        self._registered = False
        self._next_registration = 0.0
        self._next_sim_refresh = time.monotonic() + self.sim_refresh_interval
        self._next_inbox = 0.0          # SMS già sulla SIM: si importano subito
        # _pause_until non si azzera: dopo un errore la pausa vale anche alla riapertura
        log.info("SIM %s %s (IMSI %s, nome %s, numero %s)", sim.id, "nuova" if new else "nota",
                 info.imsi, sim.name, sim.msisdn)
        if self.settings.delivery_reports and not modem.delivery_reports_enabled:
            log.warning("rapporti di consegna non disponibili: i messaggi resteranno PENDING fino alla scadenza")
        return sim

    def disconnect(self) -> None:
        with self._sim_lock:
            self._sim = None
        if self._modem is not None:
            self._modem.close()
            self._modem = None

    def close(self) -> None:
        self.disconnect()
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def step(self) -> bool:
        """Un giro del ciclo: notifiche, manutenzione, al più un messaggio. True se ha inviato.

        Non aspetta: l'attesa tra un giro e l'altro la fa `run`.
        """
        self._wake.clear()
        modem = self._require_modem()
        modem.poll(0)
        self._handle_reports()
        self._maybe_expire()
        now = time.monotonic()
        if now >= self._next_sim_refresh:
            self._refresh_sim()
            self._next_sim_refresh = now + self.sim_refresh_interval
        if self._scan_inbox or self._incoming or now >= self._next_inbox:
            self._read_inbox(modem)     # dopo il refresh: `recipient` con il nome attuale
            self._next_inbox = time.monotonic() + self.inbox_interval
        if now >= self._next_registration:
            self._check_registration(modem)
            self._next_registration = now + self.registration_interval
        if not self._registered or now < self._pause_until:
            return False
        sent = self._send_next(modem)
        self._handle_reports()
        return sent

    def expire(self) -> int:
        """NEW o PENDING accettati da più di 48 ore → EXPIRED. Restituisce quanti."""
        cutoff = timefmt.format(self._clock() - EXPIRY)
        cur = self.conn.execute(
            "UPDATE messages SET state = 'EXPIRED', updated_at = ?"
            " WHERE state IN ('NEW', 'PENDING') AND created_at < ?",
            (self._now(), cutoff),
        )
        if cur.rowcount:
            log.info("%d messaggi scaduti (più di 48 ore senza esito)", cur.rowcount)
        return cur.rowcount

    # --- dettagli -------------------------------------------------------------------

    @property
    def conn(self) -> sqlite3.Connection:
        """Connessione propria del lavoratore, aperta alla prima richiesta."""
        if self._conn is None:
            self._conn = db.open_connection(self.settings.db_path)
        return self._conn

    def _now(self) -> str:
        return timefmt.format(self._clock())

    def _require_modem(self) -> Modem:
        if self._modem is None:
            raise ModemError("chiavetta non aperta")
        return self._modem

    def _pause(self, seconds: float) -> None:
        """Attesa senza chiavetta: la scadenza dei messaggi continua a girare."""
        deadline = time.monotonic() + seconds
        while not self._stop.is_set():
            self._maybe_expire()
            left = deadline - time.monotonic()
            if left <= 0:
                return
            self._stop.wait(min(left, 1.0))

    def _maybe_expire(self) -> None:
        now = time.monotonic()
        if now >= self._next_expiry:
            self._next_expiry = now + self.expiry_interval
            try:
                self.expire()
            except sqlite3.Error:
                log.exception("scadenza dei messaggi non riuscita")

    def _refresh_sim(self) -> None:
        current = self.current_sim()
        if current is None:
            return
        fresh = sims.ref(self.conn, current.id)
        with self._sim_lock:
            if self._sim is not None and self._sim.id == current.id:
                self._sim = fresh

    def _check_registration(self, modem: Modem) -> None:
        stat = modem.registration()
        # None: la chiavetta non risponde a +CREG? (errore). Si prova a inviare: se la rete
        # manca la chiavetta risponde +CMS ERROR: 331, che sospende gli invii.
        registered = stat is None or stat in _REGISTERED
        if registered != self._registered:
            if registered:
                log.info("chiavetta registrata in rete (+CREG stat %s)", stat)
            else:
                log.warning("chiavetta non registrata in rete (+CREG stat %s): invii sospesi", stat)
        self._registered = registered

    # --- invio ------------------------------------------------------------------------

    def _send_next(self, modem: Modem) -> bool:
        """Invia il prossimo messaggio NEW per questa SIM. True se ne ha trattato uno.

        Ordine: prima un messaggio già iniziato (parti partite in un tentativo interrotto),
        poi gli OTP, poi il più vecchio.
        """
        sim = self.current_sim()
        if sim is None or self._stop.is_set():
            return False
        row = self.conn.execute(
            "SELECT id, recipient, message, encoding, attempts FROM messages"
            " WHERE state = 'NEW' AND (sim_id IS NULL OR sim_id = ?)"
            " ORDER BY EXISTS (SELECT 1 FROM message_parts p WHERE p.message_id = messages.id"
            "                  AND p.state <> 'NEW') DESC,"
            " priority DESC, created_at, id LIMIT 1",
            (sim.id,),
        ).fetchone()
        if row is None:
            return False
        # Nome e numero attuali (cambiati a mano?): con quelli si completa `sender`
        self._refresh_sim()
        sim = self.current_sim() or sim
        message_id = row["id"]
        attempts = row["attempts"]
        # Parte rimasta SENDING: il tentativo precedente si è interrotto quando la parte
        # poteva essere partita. Conta come tentativo, poi la parte torna da inviare.
        interrupted = self.conn.execute(
            "UPDATE message_parts SET state = 'NEW' WHERE message_id = ? AND state = 'SENDING'",
            (message_id,),
        ).rowcount
        if interrupted:
            attempts += 1
            self.conn.execute("UPDATE messages SET attempts = ? WHERE id = ?", (attempts, message_id))
            log.warning("messaggio %s: invio precedente interrotto, la parte può essere già partita"
                        " (tentativo %d di %d)", message_id, attempts, MAX_ATTEMPTS)
        if attempts >= MAX_ATTEMPTS:
            self._fail(message_id, sim, f"{attempts} tentativi interrotti: rinuncio per non ripetere le parti")
            return True

        parts = self.conn.execute(
            "SELECT part_no, pdu, sent_at FROM message_parts WHERE message_id = ? ORDER BY part_no",
            (message_id,),
        ).fetchall()
        if not parts:
            report = self.settings.delivery_reports and modem.delivery_reports_enabled
            try:
                pdus = build_submit_pdus(row["recipient"], row["message"], row["encoding"],
                                         status_report=report, concat_ref=random.randrange(256))
            except ValueError as exc:
                self._fail(message_id, sim, f"PDU non costruibile: {exc}", state="REJECTED")
                return True
            # Tutte le parti prima di inviarne una: un tentativo interrotto riprende da
            # quella mancante con lo stesso PDU (stesso riferimento di concatenazione)
            self.conn.executemany(
                "INSERT INTO message_parts (message_id, part_no, pdu, state) VALUES (?, ?, ?, 'NEW')",
                [(message_id, n, p.hex, ) for n, p in enumerate(pdus, start=1)],
            )
            # Da qui il messaggio è legato a questa SIM: le parti mancanti devono partire
            # dalla stessa, e i rapporti delle prime parti si cercano per SIM
            self.conn.execute("UPDATE messages SET sim_id = ? WHERE id = ?", (sim.id, message_id))
            parts = self.conn.execute(
                "SELECT part_no, pdu, sent_at FROM message_parts WHERE message_id = ? ORDER BY part_no",
                (message_id,),
            ).fetchall()

        sent_before = sum(1 for p in parts if p["sent_at"] is not None)
        sent_now = 0
        sending = None      # parte passata alla chiavetta e non ancora confermata
        try:
            for part in parts:
                if part["sent_at"] is not None:
                    continue
                if self._stop.is_set():
                    return True     # le parti mancanti partono al prossimo avvio
                hex_pdu = part["pdu"]
                sending = part["part_no"]
                # Segnata prima di scrivere sulla chiavetta (il database è in autocommit):
                # se da qui in poi qualcosa si interrompe, la parte può essere partita
                self.conn.execute(
                    "UPDATE message_parts SET state = 'SENDING' WHERE message_id = ? AND part_no = ?",
                    (message_id, sending),
                )
                mr = modem.send(_StoredPdu(hex_pdu, len(hex_pdu) // 2 - 1 - int(hex_pdu[:2], 16)))
                sending = None
                sent_now += 1
                self.conn.execute(
                    "UPDATE message_parts SET mr = ?, state = 'SENT', sent_at = ?"
                    " WHERE message_id = ? AND part_no = ?",
                    (mr, self._now(), message_id, part["part_no"]),
                )
        except AtError as exc:
            if _message_rejected(exc):
                self._fail(message_id, sim, str(exc))
                return True
            if exc.kind == "TIMEOUT":
                pass    # la parte resta SENDING: si conta al prossimo tentativo
            else:
                # Risposta chiara della chiavetta (ERROR, +CMS, +CME): la parte non è partita
                if sending is not None:
                    self.conn.execute(
                        "UPDATE message_parts SET state = 'NEW' WHERE message_id = ? AND part_no = ?",
                        (message_id, sending),
                    )
                if sent_now or sent_before:
                    self.conn.execute("UPDATE messages SET attempts = attempts + 1 WHERE id = ?", (message_id,))
            self._pause_until = time.monotonic() + self.retry_wait
            self._next_registration = 0.0
            log.warning("messaggio %s: %s; resta in coda, invii sospesi per %.0f s", message_id, exc, self.retry_wait)
            if exc.kind == "TIMEOUT":
                raise           # la chiavetta non risponde: va riaperta
            return True
        except BaseException:
            # Chiavetta sparita a metà: le parti mancanti partono alla riapertura. Una parte
            # rimasta SENDING si conta come tentativo quando si riprende il messaggio.
            if sending is None and (sent_now or sent_before):
                self.conn.execute("UPDATE messages SET attempts = attempts + 1 WHERE id = ?", (message_id,))
            raise

        now = self._now()
        self.conn.execute(
            "UPDATE messages SET state = 'PENDING', sent_at = ?, sim_id = ?,"
            " sender = CASE WHEN requested_sender IS NULL THEN ? ELSE sender END,"
            " updated_at = ? WHERE id = ? AND state = 'NEW'",
            (now, sim.id, _sim_sender(sim), now, message_id),
        )
        log.info("messaggio %s inviato in %d parti", message_id, len(parts))
        # Rapporti arrivati mentre il messaggio era ancora NEW (tentativi precedenti)
        self._settle(message_id)
        return True

    def _fail(self, message_id: str, sim: SimRef, error: str, *, state: str = "UNDELIVERABLE") -> None:
        log.warning("messaggio %s %s: %s", message_id, state, error)
        now = self._now()
        self.conn.execute(
            "UPDATE messages SET state = ?, error = ?, sim_id = COALESCE(sim_id, ?),"
            " sender = CASE WHEN requested_sender IS NULL THEN ? ELSE sender END,"
            " updated_at = ? WHERE id = ? AND state = 'NEW'",
            (state, error, sim.id, _sim_sender(sim), now, message_id),
        )

    # --- rapporti di consegna -----------------------------------------------------------

    def _on_urc(self, urc: Urc) -> None:
        """Notifiche della chiavetta. I rapporti si mettono da parte e si applicano tra un
        messaggio e l'altro: il +CDS può arrivare prima che AT+CMGS abbia restituito il
        riferimento, cioè prima che la parte sia salvata."""
        if urc.name == "+CDS" and urc.pdu:
            self._reports.append(urc.pdu)
        elif urc.name == "+CMTI":
            self._scan_inbox = True
            memory = urc.args.split(",", 1)[0].strip().strip('"').upper()
            if memory.isalpha():
                self._cmti_memories.add(memory)
        elif urc.name == "+CMT" and urc.pdu:
            self._incoming.append(urc.pdu)
        else:
            log.debug("notifica ignorata: %s %s", urc.name, urc.args)

    def _handle_reports(self) -> None:
        while self._reports:
            pdu = self._reports.popleft()
            try:
                self._apply_report(pdu)
            except ValueError as exc:
                log.warning("rapporto di consegna illeggibile (%s): %s", exc, pdu)

    def _apply_report(self, pdu_hex: str) -> None:
        report = parse_status_report(pdu_hex)
        sim = self.current_sim()
        if sim is None:
            return
        digits = report.recipient_digits
        # La parte più recente con quel riferimento, inviata da questa SIM, ancora senza
        # esito definitivo (un rapporto temporaneo 0x20-0x3F ne lascia arrivare un altro).
        # Il destinatario può tornare senza prefisso internazionale.
        row = self.conn.execute(
            "SELECT p.message_id, p.part_no FROM message_parts p"
            " JOIN messages m ON m.id = p.message_id"
            " WHERE p.mr = ? AND (p.status IS NULL OR p.status BETWEEN 32 AND 63)"
            " AND p.sent_at IS NOT NULL AND m.sim_id = ?"
            " AND (? = '' OR m.recipient = ? OR m.recipient = '39' || ?)"
            " ORDER BY p.sent_at DESC, p.rowid DESC LIMIT 1",
            (report.mr, sim.id, digits, digits, digits),
        ).fetchone()
        if row is None:
            log.info("rapporto senza parte corrispondente: mr %d, destinatario %s, TP-ST 0x%02X",
                     report.mr, digits, report.status)
            return
        outcome = report_outcome(report.status)
        when = report.discharge_time or self._now()
        self.conn.execute(
            "UPDATE message_parts SET status = ?, status_at = ?, state = ?"
            " WHERE message_id = ? AND part_no = ?",
            (report.status, when, outcome, row["message_id"], row["part_no"]),
        )
        log.info("messaggio %s parte %d: rapporto TP-ST 0x%02X (%s)",
                 row["message_id"], row["part_no"], report.status, outcome)
        self._settle(row["message_id"], report.status)

    def _settle(self, message_id: str, status: int | None = None) -> None:
        """Esito del messaggio dalle sue parti: DELIVERED se tutte consegnate,
        UNDELIVERABLE se una non lo sarà, altrimenti resta PENDING."""
        parts = self.conn.execute(
            "SELECT state, status, status_at FROM message_parts WHERE message_id = ?", (message_id,)
        ).fetchall()
        states = {p["state"] for p in parts}
        now = self._now()
        if "UNDELIVERABLE" in states:
            if status is None:
                status = max((p["status"] for p in parts if p["state"] == "UNDELIVERABLE"), default=0)
            self.conn.execute(
                "UPDATE messages SET state = 'UNDELIVERABLE', error = ?, updated_at = ?"
                " WHERE id = ? AND state = 'PENDING'",
                (f"rapporto di consegna: TP-ST 0x{status:02X}", now, message_id),
            )
        elif parts and states == {"DELIVERED"}:
            delivered_at = max(p["status_at"] for p in parts)
            self.conn.execute(
                "UPDATE messages SET state = 'DELIVERED', delivered_at = ?, updated_at = ?"
                " WHERE id = ? AND state = 'PENDING'",
                (delivered_at, now, message_id),
            )

    # --- SMS ricevuti ---------------------------------------------------------------------

    def _read_inbox(self, modem: Modem) -> None:
        """Salva gli SMS della memoria della SIM e li cancella; poi ricompone i messaggi."""
        self._scan_inbox = False
        sim = self.current_sim()
        if sim is None:
            return
        now = self._now()
        while self._incoming:
            # Si toglie dalla coda solo dopo il salvataggio: è l'unica copia
            pdu_hex = self._incoming[0]
            self._store(sim, pdu_hex, now, on_sim=False)
            self._incoming.popleft()
        # Prima la memoria in uso, poi le altre: se la memoria della SIM viene accettata
        # adesso, quella di prima si svuota comunque (previous_memories)
        self._import_memory(modem, sim, None, now)
        modem.retry_setup(delivery_reports=self.settings.delivery_reports)
        self._cmti_memories |= modem.previous_memories
        modem.previous_memories = set()
        extra = sorted(m for m in self._cmti_memories if m != modem.read_memory)
        try:
            for memory in extra:
                if self._import_memory(modem, sim, memory, now) == 0:
                    # Vuota: non si rilegge più, finché un +CMTI non la indica di nuovo
                    self._cmti_memories.discard(memory)
        finally:
            if extra:
                self._restore_read_memory(modem)
        if received.assemble(self.conn, sim, self._clock(), callback=bool(self.settings.receive_url)):
            self.on_received()

    def _import_memory(self, modem: Modem, sim: SimRef, memory: str | None, now: str) -> int | None:
        """Salva e cancella gli SMS di una memoria della chiavetta (None: quella solita).

        Restituisce quanti SMS ricevuti c'erano, None se la lettura non è riuscita."""
        try:
            stored = modem.list_stored(memory)
        except AtError as exc:
            if exc.kind == "TIMEOUT":
                raise
            key = memory or ""
            if key not in self._memory_warned:      # una volta, non a ogni lettura
                self._memory_warned.add(key)
                log.warning("lettura degli SMS ricevuti%s non riuscita: %s",
                            f" (memoria {memory})" if memory else "", exc)
            return None
        self._memory_warned.discard(memory or "")
        found = 0
        for sms in stored:
            if sms.stat not in RECEIVED_STATES:
                continue        # messaggi da inviare salvati sulla SIM: non nostri
            found += 1
            if not self._store(sim, sms.pdu, now):
                continue
            try:
                modem.delete_stored(sms.index, memory)
            except AtError as exc:
                if exc.kind == "TIMEOUT":
                    raise
                # Resta sulla SIM: alla prossima lettura il PDU risulta già salvato
                log.warning("SMS %d salvato ma non cancellato dalla SIM: %s", sms.index, exc)
        return found

    @staticmethod
    def _restore_read_memory(modem: Modem) -> None:
        try:
            modem.use_read_memory(None)
        except AtError as exc:
            if exc.kind == "TIMEOUT":
                raise
            log.warning("memoria di lettura degli SMS non ripristinata: %s", exc)

    def _store(self, sim: SimRef, pdu_hex: str, now: str, *, on_sim: bool = True) -> bool:
        """Salva un PDU ricevuto, o in quarantena se illeggibile.

        True se è nel database e si può cancellare dalla SIM. Un PDU illeggibile della SIM si
        cancella solo alla seconda lettura uguale (era già in quarantena); uno di +CMT subito,
        perché la coda è la sua unica copia. Un errore del database si propaga: il PDU resta
        sulla SIM (o nella coda dei +CMT)."""
        try:
            kind = message_type(pdu_hex)
            if kind == 2:
                # Rapporto di consegna salvato in memoria invece che inviato con +CDS
                self._apply_report(pdu_hex)
                return True
            if kind != 0:
                raise ValueError(f"tipo di messaggio {kind} inatteso")
            received.store_part(self.conn, sim.id, pdu_hex, now)
            return True
        except ValueError as exc:
            new = received.quarantine(self.conn, sim.id, pdu_hex, str(exc), now,
                                      source="SIM" if on_sim else "CMT")
            if new:
                log.warning("SMS ricevuto illeggibile (%s), messo in quarantena: %r", exc, pdu_hex)
            return not new if on_sim else True
