"""Dialogo a comandi AT con una porta della chiavetta (3GPP TS 27.005 e TS 27.007).

La porta è un oggetto tipo `serial.Serial` aperto con `timeout=0`: `read` non blocca
mai e qui si legge a righe con una scadenza (`time.monotonic`), dormendo pochi
millisecondi quando non arriva niente.

Cose che le chiavette vere fanno e che qui si tollerano:

- l'eco del comando (prima di ATE0) e l'eco del PDU dopo il prompt;
- righe non richieste in mezzo alle risposte: +CDS (seguita dalla riga del PDU),
  +CMTI, +CREG, RING... vanno a `on_urc`; le righe proprietarie (Huawei ^RSSI, ^BOOT,
  ^MODE; ZTE +ZPASR, +ZUSIMR...) si scartano. Mai mescolate alla risposta;
- il prompt "> " di AT+CMGS senza fine riga;
- risposte lente a +CMGS (la rete può metterci decine di secondi);
- risposte arrivate dopo la scadenza di un comando: si scartano prima del comando dopo,
  così non vengono scambiate per la sua risposta.

Le notifiche raccolte durante un comando si consegnano a `on_urc` alla fine del comando,
non nel mezzo: così il gestore può anche dare altri comandi senza rientrare nella lettura.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable

log = logging.getLogger("smsgw.modem")

CTRL_Z = b"\x1a"
ESC = b"\x1b"

_IDLE_SLEEP = 0.01          # pausa quando la porta non ha niente da leggere (≤ 20 ms)
_PROMPT_TIMEOUT = 10.0      # attesa del prompt "> " di AT+CMGS: arriva in pochi ms
_ABORT_SETTLE = 1.0         # attesa della risposta all'ESC che annulla un invio

_LINE_END = re.compile(rb"[\r\n]")
_HEX = re.compile(r"[0-9A-Fa-f]+")
_CMD_NAME = re.compile(r"AT([+^][A-Z0-9]+)", re.IGNORECASE)
_EXT_ERROR = re.compile(r"\+(CMS|CME) ERROR:\s*(.*)", re.IGNORECASE)
_CMGS = re.compile(r"\+CMGS:\s*(\d+)", re.IGNORECASE)

# Errori finali senza codice. "COMMAND NOT SUPPORT" e "TOO MANY PARAMETERS" li danno
# alcuni firmware ZTE al posto di ERROR.
_PLAIN_ERRORS = {"ERROR", "COMMAND NOT SUPPORT", "TOO MANY PARAMETERS"}

# Notifiche seguite da una riga di dati (TS 27.005, 3.4.1): in modo PDU il PDU stesso
_URC_WITH_DATA = {"+CDS", "+CBM", "+CMT"}
# Notifiche di una sola riga
_URC = {"+CMTI", "+CDSI", "+CBMI", "+CRING", "+CLIP", "+CUSD", "+CGEV", "RING", "NO CARRIER"}
# Notifiche di registrazione: la risposta a AT+CREG? ha sempre almeno due valori
_URC_REG = {"+CREG", "+CGREG", "+CEREG"}


class AtError(Exception):
    """Il comando è finito con un errore o non ha avuto risposta in tempo.

    `kind`: "ERROR", "CMS" (+CMS ERROR), "CME" (+CME ERROR) o "TIMEOUT".
    `code`: codice numerico di +CMS/+CME, None se assente o testuale (es. "SIM busy").
    """

    def __init__(self, kind: str, code: int | None, command: str, detail: str | None = None):
        self.kind = kind
        self.code = code
        self.command = command
        self.detail = detail
        if kind == "TIMEOUT":
            text = "nessuna risposta in tempo"
        elif kind in ("CMS", "CME"):
            text = f"+{kind} ERROR: {code if code is not None else detail}"
        else:
            text = detail or "ERROR"
        super().__init__(f"{command}: {text}")


@dataclass(frozen=True)
class Urc:
    """Notifica non richiesta della chiavetta."""

    name: str          # es. "+CDS", "+CMTI", "+CREG", "RING"
    args: str          # testo dopo "NOME: "
    pdu: str | None    # per +CDS (e +CMT, +CBM): la riga che segue


def _command_name(cmd: str) -> str | None:
    """Nome del comando esteso ("+CREG", "^SYSINFO"), None per i comandi semplici."""
    m = _CMD_NAME.match(cmd.strip())
    return m.group(1).upper() if m else None


# Righe entro cui deve arrivare il PDU di +CDS/+CMT/+CBM
_DATA_LINES = 3


def _data_length(args: str) -> int | None:
    """<length> di +CMT (ultimo campo: "[<alfa>],<length>"), +CDS e +CBM."""
    last = args.rsplit(",", 1)[-1].strip()
    return int(last) if last.isdigit() else None


def _data_matches(urc_name: str, expected: int | None, line: str) -> bool:
    if expected is None:
        return True
    if urc_name == "+CBM":
        return len(line) == 2 * expected     # PDU di cell broadcast, senza SMSC
    from smsgw.modem.pdu import length_matches
    return length_matches(line, expected)


def _is_pdu_echo(line: str, pdu_hex: str) -> bool:
    """Eco (anche a pezzi) del PDU scritto dopo il prompt."""
    text = line.lstrip("> ").strip()
    return bool(text) and _HEX.fullmatch(text) is not None and text.upper() in pdu_hex.upper()


class AtPort:
    def __init__(self, ser, *, on_urc: Callable[[Urc], None] | None = None):
        self.ser = ser
        self.on_urc = on_urc
        self._buf = bytearray()
        self._urcs: deque[Urc] = deque()
        # +CDS/+CMT/+CBM letta, manca la riga del PDU: (nome, argomenti, righe ancora attese)
        self._waiting_data: tuple[str, str, int] | None = None
        self._lock = threading.RLock()

    # --- interfaccia ---------------------------------------------------------

    def command(self, cmd: str, timeout: float = 5.0) -> list[str]:
        """Invia `cmd` e restituisce le righe informative, senza eco, notifiche e OK.

        Lancia AtError per ERROR, +CMS ERROR, +CME ERROR o se scade `timeout`.
        """
        with self._lock:
            try:
                self._discard_stale()
                log.debug("-> %s", cmd)
                self._write(cmd.encode("ascii") + b"\r")
                info, _ = self._response(cmd, time.monotonic() + timeout)
                return info
            finally:
                self._after_command()

    def send_pdu(self, tpdu_length: int, pdu_hex: str, timeout: float = 60.0,
                 *, prompt_timeout: float = _PROMPT_TIMEOUT) -> int:
        """AT+CMGS in modo PDU: restituisce TP-MR letto da "+CMGS: <mr>".

        `timeout` vale per la risposta dopo Ctrl-Z, che arriva quando la rete ha
        accettato il messaggio. Se il prompt non arriva si manda ESC (annulla l'invio)
        e si lancia AtError TIMEOUT: in quel caso il messaggio sicuramente non è partito.
        """
        cmd = f"AT+CMGS={tpdu_length}"
        with self._lock:
            try:
                self._discard_stale()
                log.debug("-> %s", cmd)
                self._write(cmd.encode("ascii") + b"\r")
                try:
                    self._response(cmd, time.monotonic() + min(prompt_timeout, timeout),
                                   want_prompt=True)
                except AtError as exc:
                    if exc.kind == "TIMEOUT":
                        log.warning("%s: prompt non arrivato, invio annullato con ESC", cmd)
                        self._abort(cmd)
                    raise
                log.debug("-> PDU di %d ottetti + Ctrl-Z", tpdu_length)
                self._write(pdu_hex.encode("ascii") + CTRL_Z)
                info, _ = self._response(cmd, time.monotonic() + timeout, pdu_echo=pdu_hex)
                for line in info:
                    m = _CMGS.match(line)
                    if m:
                        return int(m.group(1))
                raise AtError("ERROR", None, cmd, f"OK senza +CMGS: {info!r}")
            finally:
                self._after_command()

    def abort_input(self, settle: float | None = None) -> None:
        """Annulla un eventuale invio lasciato a metà (chiavetta ferma sul prompt "> ").

        Se il processo precedente è caduto dopo AT+CMGS, la chiavetta tratterebbe i comandi
        successivi come testo del PDU. ESC annulla l'invio; il CR dopo chiude la riga se la
        chiavetta invece era in attesa di comandi (risponde ERROR, che si scarta).
        """
        with self._lock:
            try:
                self._discard_stale()
                self._write(ESC + b"\r")
                self._settle("ESC", _ABORT_SETTLE if settle is None else settle)
            finally:
                self._after_command()

    def poll(self, wait: float = 0.0) -> None:
        """Legge le righe non richieste e le consegna a `on_urc`.

        Con `wait` > 0 aspetta fino a `wait` secondi, ma torna appena ha consegnato
        almeno una notifica completa.
        """
        with self._lock:
            deadline = time.monotonic() + wait
            try:
                while True:
                    # Tutto quello che è già arrivato, non un solo blocco: con socket://
                    # pyserial dà in_waiting 0 o 1 e read legge un byte per volta, e
                    # poll(0) lascerebbe le notifiche a metà
                    got = False
                    while self._fill():
                        got = True
                    self._process_idle()
                    if self._urcs and self._waiting_data is None:
                        return
                    if time.monotonic() >= deadline:
                        return
                    if not got:
                        time.sleep(_IDLE_SLEEP)
            finally:
                self._dispatch()

    def close(self) -> None:
        try:
            self.ser.close()
        except Exception:  # noqa: BLE001 - la chiavetta può essere già sparita
            log.debug("chiusura della porta non riuscita", exc_info=True)

    # --- lettura --------------------------------------------------------------

    def _write(self, data: bytes) -> None:
        self.ser.write(data)

    def _fill(self) -> bool:
        """Legge quello che c'è sulla porta, senza aspettare. True se è arrivato qualcosa."""
        waiting = self.ser.in_waiting
        data = self.ser.read(waiting if waiting > 0 else 1)
        if data:
            self._buf += data
            return True
        return False

    def _take_line(self) -> str | None:
        """Prossima riga completa e non vuota del buffer, None se non ce n'è."""
        while True:
            m = _LINE_END.search(self._buf)
            if m is None:
                return None
            raw = bytes(self._buf[:m.start()])
            del self._buf[:m.end()]
            line = raw.decode("latin-1").replace("\x1a", "").replace("\x00", "").strip()
            if line:
                return line

    def _prompt_waiting(self) -> bool:
        """Il prompt "> " è arrivato senza fine riga (come fanno le chiavette)."""
        return bytes(self._buf).lstrip(b"\r\n").startswith(b">")

    def _response(self, cmd: str, deadline: float, *, want_prompt: bool = False,
                  pdu_echo: str | None = None) -> tuple[list[str], str]:
        """Legge fino a OK (o al prompt) e restituisce (righe informative, "OK"|"PROMPT")."""
        name = _command_name(cmd)
        echo: str | None = cmd.strip().upper()
        info: list[str] = []
        while True:
            line = self._take_line()
            if line is None:
                if want_prompt and self._prompt_waiting():
                    self._buf.clear()
                    return info, "PROMPT"
                if self._fill():
                    continue
                if time.monotonic() >= deadline:
                    raise AtError("TIMEOUT", None, cmd)
                time.sleep(_IDLE_SLEEP)
                continue

            if self._unsolicited(line, name):
                continue
            if echo is not None and not info and line.upper() == echo:
                echo = None          # eco del comando (chiavetta con ATE1)
                continue
            if pdu_echo is not None and _is_pdu_echo(line, pdu_echo):
                continue
            if want_prompt and line.startswith(">"):
                return info, "PROMPT"
            log.debug("<- %s", line)

            upper = line.upper()
            if upper == "OK":
                return info, "OK"
            if upper in _PLAIN_ERRORS:
                raise AtError("ERROR", None, cmd, line)
            m = _EXT_ERROR.fullmatch(line)
            if m:
                value = m.group(2).strip()
                code = int(value) if value.isdigit() else None
                raise AtError(m.group(1).upper(), code, cmd, value)
            info.append(line)

    def _unsolicited(self, line: str, name: str | None) -> bool:
        """Se `line` è una notifica (o il suo PDU) la mette in coda e restituisce True.

        `name` è il comando in corso ("+CREG"...): una riga con lo stesso nome è la sua
        risposta, non una notifica. None quando non c'è nessun comando in corso.
        """
        if self._waiting_data is not None:
            urc_name, args, left = self._waiting_data
            expected = _data_length(args)
            if expected is None and urc_name == "+CMT":
                # +CMT in modo testo porta il testo, non un PDU: si prende la riga così com'è
                self._waiting_data = None
                self._urcs.append(Urc(urc_name, args, line))
                return True
            # Durante un comando la lunghezza deve tornare: la riga può essere della sua
            # risposta (il PDU di un SMS di AT+CMGL). A riposo una riga esadecimale dopo la
            # notifica è il suo PDU
            if _HEX.fullmatch(line) and (name is None or _data_matches(urc_name, expected, line)):
                self._waiting_data = None
                self._urcs.append(Urc(urc_name, args, line))
                return True
            # Riga d'altro (una notifica proprietaria, o una riga di un comando in corso,
            # per esempio il PDU di un SMS di AT+CMGL): si tratta normalmente e il PDU si
            # aspetta ancora per qualche riga, invece di prendere quella sbagliata
            if left <= 1:
                self._waiting_data = None
                log.warning("%s senza la riga del PDU (arrivato %r)", urc_name, line)
                self._urcs.append(Urc(urc_name, args, None))
            else:
                self._waiting_data = (urc_name, args, left - 1)
            # la riga si tratta normalmente qui sotto

        head, sep, rest = line.partition(":")
        urc_name = head.strip().upper() if sep else line.strip().upper()
        args = rest.strip()

        if line.startswith("^") or urc_name.startswith("+Z"):
            # Righe proprietarie (Huawei ^RSSI/^BOOT/^MODE, ZTE +ZPASR/+ZUSIMR...): scartate,
            # salvo che siano la risposta a un comando proprietario con lo stesso nome
            if name is not None and urc_name == name:
                return False
            log.debug("riga proprietaria ignorata: %s", line)
            return True
        if name is not None and urc_name == name and not (urc_name in _URC_REG and "," not in args):
            return False
        if sep and urc_name in _URC_WITH_DATA:
            # In modo PDU +CDS e +CBM hanno solo la lunghezza; altrimenti non segue niente
            if urc_name == "+CMT" or args.isdigit():
                self._waiting_data = (urc_name, args, _DATA_LINES)
            else:
                self._urcs.append(Urc(urc_name, args, None))
            return True
        if urc_name in _URC_REG and sep:
            self._urcs.append(Urc(urc_name, args, None))
            return True
        if urc_name in _URC:
            self._urcs.append(Urc(urc_name, args, None))
            return True
        return False

    def _process_idle(self) -> None:
        """Righe arrivate senza un comando in corso: notifiche in coda, il resto scartato."""
        while True:
            line = self._take_line()
            if line is None:
                return
            if not self._unsolicited(line, None):
                log.debug("riga inattesa scartata: %s", line)

    def _discard_stale(self) -> None:
        """Prima di un comando: legge e smaltisce quello che è arrivato nel frattempo.

        Toglie di mezzo le risposte tardive di un comando scaduto; le notifiche restano.
        """
        while self._fill():
            pass
        self._process_idle()

    def _settle(self, cmd: str, wait: float) -> None:
        """Smaltisce la risposta a un comando di servizio (OK o ERROR), al massimo `wait` s."""
        try:
            self._response(cmd, time.monotonic() + wait)
        except AtError:
            pass

    def _abort(self, cmd: str) -> None:
        self._write(ESC)
        self._settle(cmd, _ABORT_SETTLE)

    def _after_command(self) -> None:
        """Dopo un comando: notifiche già nel buffer in coda, poi consegna a `on_urc`."""
        self._process_idle()
        self._dispatch()

    def _dispatch(self) -> None:
        while self._urcs:
            urc = self._urcs.popleft()
            log.debug("notifica %s: %s", urc.name, urc.args)
            if self.on_urc is None:
                continue
            try:
                self.on_urc(urc)
            except Exception:  # noqa: BLE001 - un gestore che sbaglia non deve fermare la porta
                log.exception("errore nel gestore della notifica %s", urc.name)
