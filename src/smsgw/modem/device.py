"""Una chiavetta: apertura della porta, inizializzazione, stato della rete, invio dei PDU
e lettura degli SMS ricevuti dalla memoria della SIM.

Sopra `AtPort` mette la sequenza di comandi provata sulle chiavette (specifica,
paragrafo 9), in modo PDU perché il modo testo non basta per UCS-2 e messaggi lunghi.

In produzione la porta si apre con `serial.serial_for_url`, che accetta `/dev/ttyACM0`,
`/dev/ttyUSB0`, `COM3` e anche `socket://127.0.0.1:7001` (il simulatore TCP).
Nei test si passa direttamente un oggetto porta (`simulator.FakeSerial`).
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from typing import Callable, Protocol

from smsgw.modem.at import AtError, AtPort, Urc

log = logging.getLogger("smsgw.modem")

# Attese dei comandi di inizializzazione (secondi). Variabili di modulo: i test le accorciano.
AT_PROBE_TIMEOUT = 2.0     # per ciascuno dei tentativi di "AT"
AT_PROBE_ATTEMPTS = 3
COMMAND_TIMEOUT = 5.0
SEND_TIMEOUT = 60.0        # +CMGS arriva quando la rete ha accettato: può volerci molto
SIM_BUSY_RETRIES = 5       # +CME ERROR: 14 (SIM busy) subito dopo l'accensione
SIM_BUSY_WAIT = 1.0

LIST_TIMEOUT = 20.0        # AT+CMGL con la memoria piena: decine di PDU

# +CNMI (TS 27.005, 3.4.1): SMS in arrivo salvati in memoria e segnalati con +CMTI (mt=1),
# rapporti di consegna diretti con +CDS (ds=1) se richiesti. Se mode=2 non è accettato si
# prova mode=1, che per noi è uguale: differisce solo quando la porta è occupata da una
# connessione dati. Se la chiavetta rifiuta ds=1 si tengono almeno le notifiche degli SMS.
_CNMI_MODES = (2, 1)

# Memoria degli SMS (TS 27.005, 3.2.2): la SIM per lettura, scrittura e ricezione
_CPMS_SIM = 'AT+CPMS="SM","SM","SM"'

# Stati di +CMGL in modo PDU (TS 27.005, 3.1): 0 ricevuto non letto, 1 ricevuto letto,
# 2 da inviare, 3 inviato, 4 tutti
CMGL_ALL = 4
RECEIVED_STATES = (0, 1)

_CMGL = re.compile(r"\+CMGL:\s*(\d+)\s*,\s*(\d+)", re.IGNORECASE)
# Con l'ultimo campo, la lunghezza della TPDU: "+CMGL: <indice>,<stato>,[<alfa>],<lunghezza>"
_CMGL_LENGTH = re.compile(r"\+CMGL:\s*(\d+)\s*,\s*(\d+)\s*(?:,.*)?,\s*(\d+)\s*$", re.IGNORECASE)
_CPMS_NAME = re.compile(r'"([A-Za-z]+)"')
_HEX_LINE = re.compile(r"[0-9A-Fa-f]+")

CME_SIM_BUSY = 14


class ModemError(Exception):
    """La chiavetta non è utilizzabile (non risponde, IMSI illeggibile, porta non aperta)."""


class SimNotReady(ModemError):
    """La SIM manca, è guasta o chiede il PIN: AT+CPIN? non risponde READY."""


class _PduLike(Protocol):
    hex: str
    tpdu_length: int


@dataclass(frozen=True)
class StoredSms:
    """SMS nella memoria della chiavetta, come lo elenca +CMGL."""

    index: int
    stat: int          # 0-3, vedi CMGL_ALL
    pdu: str           # PDU con SMSC in testa


def _parse_cmgl(lines: list[str], mismatched: set[tuple[int, str]] | None = None) -> list[StoredSms]:
    """Righe di AT+CMGL in modo PDU: "+CMGL: <indice>,<stato>,[<alfa>],<lunghezza>" e il PDU.

    Un PDU vale solo se la sua lunghezza è quella dell'intestazione: una notifica arrivata
    in mezzo (+CDS e il suo PDU) non deve far abbinare a un indice il PDU sbagliato, che
    il lavoratore cancellerebbe dalla SIM. Un PDU scartato così si segnala una volta sola
    per (indice, PDU) se si passa `mismatched`.
    """
    from smsgw.modem.pdu import length_matches

    stored: list[StoredSms] = []
    header: tuple[int, int, int | None] | None = None
    for line in lines:
        m = _CMGL_LENGTH.match(line) or _CMGL.match(line)
        if m:
            length = int(m.group(3)) if m.re is _CMGL_LENGTH else None
            header = (int(m.group(1)), int(m.group(2)), length)
        elif header is not None and _HEX_LINE.fullmatch(line):
            if header[2] is None or length_matches(line, header[2]):
                stored.append(StoredSms(header[0], header[1], line.upper()))
            elif mismatched is None or (header[0], line.upper()) not in mismatched:
                if mismatched is not None:
                    mismatched.add((header[0], line.upper()))
                log.warning("+CMGL: PDU dell'SMS %d di lunghezza diversa da quella attesa (%d),"
                            " lasciato sulla SIM", header[0], header[2])
            header = None
        else:
            log.debug("+CMGL: riga inattesa %r", line)
    return stored


@dataclass(frozen=True)
class ModemInfo:
    manufacturer: str | None
    model: str | None
    revision: str | None
    imei: str | None
    imsi: str
    iccid: str | None
    msisdn: str | None       # senza '+', None se +CNUM è vuoto
    smsc: str | None


def _strip_prefix(line: str, name: str) -> str:
    """Toglie "+CGMI:" e simili, che alcune chiavette mettono davanti al valore."""
    if line.upper().startswith(name.upper() + ":"):
        line = line[len(name) + 1:]
    return line.strip().strip('"').strip()


def _first_value(lines: list[str], name: str) -> str | None:
    for line in lines:
        value = _strip_prefix(line, name)
        if value:
            return value
    return None


def _digits(lines: list[str], name: str, pattern: str) -> str | None:
    """Primo gruppo di cifre che corrisponde a `pattern` (IMEI, IMSI)."""
    for line in lines:
        m = re.search(pattern, _strip_prefix(line, name))
        if m:
            return m.group(0)
    return None


def _parse_iccid(lines: list[str]) -> str | None:
    """ICCID da "+CCID: 89...", "^ICCID: 89..." o solo cifre; la F di riempimento si toglie."""
    for line in lines:
        value = re.sub(r"^[+^]?I?CCID:\s*", "", line.strip(), flags=re.IGNORECASE).strip('"').strip()
        m = re.fullmatch(r"(\d{18,20})[Ff]?", value)
        if m:
            return m.group(1)
    return None


def _parse_cnum(lines: list[str]) -> str | None:
    """Numero della SIM da +CNUM: "<alpha>","<numero>",<tipo>. Cifre senza '+'."""
    for line in lines:
        if not line.upper().startswith("+CNUM:"):
            continue
        fields = re.findall(r'"([^"]*)"', line)
        if len(fields) >= 2:
            digits = re.sub(r"\D", "", fields[1])
            if digits:
                return digits
    return None


def _decode_ucs2_hex(value: str) -> str:
    """Con AT+CSCS="UCS2" la chiavetta scrive i numeri in esadecimale UTF-16 ("002B0033...")."""
    if len(value) >= 8 and len(value) % 4 == 0 and re.fullmatch(r"[0-9A-Fa-f]+", value):
        try:
            decoded = bytes.fromhex(value).decode("utf-16-be")
        except UnicodeDecodeError:
            return value
        if re.fullmatch(r"\+?\d+", decoded):
            return decoded
    return value


def _parse_csca(lines: list[str]) -> str | None:
    for line in lines:
        if line.upper().startswith("+CSCA:"):
            m = re.search(r'"([^"]*)"', line)
            if m and m.group(1):
                return _decode_ucs2_hex(m.group(1))
    return None


def _ints(lines: list[str], name: str) -> list[int] | None:
    """Valori numerici di una risposta "+NOME: a,b,..." (quelli non numerici diventano -1)."""
    for line in lines:
        if line.upper().startswith(name.upper() + ":"):
            return [int(v) if v.strip().isdigit() else -1
                    for v in line.split(":", 1)[1].split(",")]
    return None


class Modem:
    def __init__(self, url: str | None = None, *, baudrate: int = 115200, serial_obj=None,
                 on_urc: Callable[[Urc], None] | None = None):
        if url is None and serial_obj is None:
            raise ValueError("serve url o serial_obj")
        self.url = url
        self.baudrate = baudrate
        self.on_urc = on_urc
        self._serial_obj = serial_obj
        self._port: AtPort | None = None
        self.info: ModemInfo | None = None
        # True se la chiavetta ha accettato +CNMI per i rapporti di consegna
        self.delivery_reports_enabled = False
        # True se segnala gli SMS in arrivo con +CMTI; altrimenti si leggono solo a intervalli
        self.incoming_notifications = False
        # True se la chiavetta ha accettato la memoria della SIM per gli SMS
        self.sim_storage = False
        # Memoria che AT+CMGL elenca e AT+CMGD cancella (mem1 di +CPMS), se nota
        self.read_memory: str | None = None
        self._default_read_memory: str | None = None
        # Memorie che la chiavetta usava prima del passaggio alla SIM: possono contenere SMS
        # arrivati prima (o mentre la SIM era rifiutata). Il lavoratore le legge e svuota
        self.previous_memories: set[str] = set()
        self._cmgl_mismatched: set[tuple[int, str]] = set()

    @property
    def port(self) -> AtPort:
        if self._port is None:
            raise ModemError("chiavetta non aperta")
        return self._port

    def open(self) -> None:
        ser = self._serial_obj
        if ser is None:
            import serial  # pyserial: importato qui, i test con FakeSerial non ne hanno bisogno

            # timeout=0: read non blocca, le attese le gestisce AtPort
            ser = serial.serial_for_url(self.url, baudrate=self.baudrate, timeout=0)
        self._port = AtPort(ser, on_urc=self.on_urc)
        log.info("porta aperta: %s", self.url or ser)

    def init(self, *, delivery_reports: bool) -> ModemInfo:
        """Prepara la chiavetta all'invio in modo PDU e ne legge l'identità.

        Lancia ModemError se la chiavetta non risponde, SimNotReady se la SIM non è
        pronta, AtError se rifiuta il modo PDU.
        """
        port = self.port
        port.abort_input()
        self._probe()
        port.command("ATE0", COMMAND_TIMEOUT)
        port.command("AT+CMEE=1", COMMAND_TIMEOUT)
        self._check_sim()
        port.command("AT+CMGF=0", COMMAND_TIMEOUT)

        self.sim_storage = False
        self.read_memory = self._default_read_memory = None
        self.previous_memories = set()
        self._use_sim_storage()
        self.incoming_notifications, self.delivery_reports_enabled = self._enable_notifications(delivery_reports)

        info = ModemInfo(
            manufacturer=_first_value(self._query("AT+CGMI"), "+CGMI"),
            model=_first_value(self._query("AT+CGMM"), "+CGMM"),
            revision=_first_value(self._query("AT+CGMR"), "+CGMR"),
            imei=_digits(self._query("AT+CGSN"), "+CGSN", r"\d{14,17}"),
            imsi=self._imsi(),
            iccid=_parse_iccid(self._query("AT+CCID")),
            msisdn=_parse_cnum(self._query("AT+CNUM")),
            smsc=_parse_csca(self._query("AT+CSCA?")),
        )
        self.info = info
        log.info("chiavetta pronta: %s %s rev %s, IMEI %s, IMSI %s, ICCID %s, numero %s",
                 info.manufacturer, info.model, info.revision, info.imei, info.imsi,
                 info.iccid, info.msisdn)
        return info

    def registration(self) -> int | None:
        """Stato di registrazione di AT+CREG? (1 = rete di casa, 5 = roaming)."""
        values = _ints(self._query("AT+CREG?"), "+CREG")
        if values is None or len(values) < 2 or values[1] < 0:
            return None
        return values[1]

    def signal(self) -> int | None:
        """rssi di AT+CSQ (0-31), None se sconosciuto (99)."""
        values = _ints(self._query("AT+CSQ"), "+CSQ")
        if not values or not 0 <= values[0] <= 31:
            return None
        return values[0]

    def operator(self) -> str | None:
        for line in self._query("AT+COPS?"):
            if line.upper().startswith("+COPS:"):
                m = re.search(r'"([^"]*)"', line)
                return m.group(1) if m and m.group(1) else None
        return None

    def send(self, pdu: _PduLike) -> int:
        """Invia un PDU con AT+CMGS e restituisce TP-MR. Errori: AtError."""
        return self.port.send_pdu(pdu.tpdu_length, pdu.hex, SEND_TIMEOUT)

    def poll(self, wait: float = 0.0) -> None:
        self.port.poll(wait)

    def list_stored(self, memory: str | None = None) -> list[StoredSms]:
        """Tutti gli SMS nella memoria (AT+CMGL=4): quella predefinita, o `memory` (per
        esempio "ME", segnalata da +CMTI). Errori: AtError."""
        self.use_read_memory(memory)
        return _parse_cmgl(self.port.command(f"AT+CMGL={CMGL_ALL}", LIST_TIMEOUT), self._cmgl_mismatched)

    def delete_stored(self, index: int, memory: str | None = None) -> None:
        """Cancella un SMS dalla memoria (AT+CMGD), come in list_stored. Errori: AtError."""
        self.use_read_memory(memory)
        self.port.command(f"AT+CMGD={index}", COMMAND_TIMEOUT)

    def use_read_memory(self, memory: str | None) -> None:
        """Sceglie la memoria che AT+CMGL e AT+CMGD usano (mem1); None: quella predefinita."""
        memory = (memory or self._default_read_memory or "").upper() or None
        if memory is None or memory == self.read_memory:
            return
        try:
            self.port.command(f'AT+CPMS="{memory}"', COMMAND_TIMEOUT)
        except AtError as exc:
            if exc.kind == "TIMEOUT":
                raise
            # Chiavetta che vuole tutte e tre le memorie: si cambia solo la prima
            current = self._memories()
            if len(current) < 3:
                raise
            self.port.command(f'AT+CPMS="{memory}","{current[1]}","{current[2]}"', COMMAND_TIMEOUT)
        self.read_memory = memory

    def retry_setup(self, *, delivery_reports: bool) -> None:
        """Riprova memoria della SIM e notifiche, se all'apertura la chiavetta le aveva
        rifiutate (succede nei primi secondi dopo l'accensione, prima che gli SMS siano
        pronti). Il lavoratore lo chiama a ogni lettura della memoria."""
        if not self.sim_storage:
            self._use_sim_storage(quiet=True)
        if not self.incoming_notifications:
            self.incoming_notifications, self.delivery_reports_enabled = self._enable_notifications(
                delivery_reports, quiet=True)

    def close(self) -> None:
        if self._port is not None:
            self._port.close()
            self._port = None

    # --- passi dell'inizializzazione ------------------------------------------

    def _probe(self) -> None:
        last: AtError | None = None
        for attempt in range(AT_PROBE_ATTEMPTS):
            try:
                self.port.command("AT", AT_PROBE_TIMEOUT)
                return
            except AtError as exc:
                log.debug("AT, tentativo %d: %s", attempt + 1, exc)
                last = exc
        raise ModemError("la chiavetta non risponde ad AT") from last

    def _check_sim(self) -> None:
        for attempt in range(SIM_BUSY_RETRIES + 1):
            try:
                lines = self.port.command("AT+CPIN?", COMMAND_TIMEOUT)
            except AtError as exc:
                if exc.kind == "TIMEOUT":
                    raise
                busy = exc.code == CME_SIM_BUSY or "BUSY" in (exc.detail or "").upper()
                if busy and attempt < SIM_BUSY_RETRIES:
                    time.sleep(SIM_BUSY_WAIT)
                    continue
                raise SimNotReady(f"SIM assente o non leggibile ({exc})") from exc
            state = _first_value(lines, "+CPIN")
            if state is not None and state.upper() == "READY":
                return
            # "SIM PIN", "SIM PUK"...: la SIM va preparata a mano (PIN tolto)
            raise SimNotReady(f"SIM non pronta: {state or lines!r}")

    def _use_sim_storage(self, *, quiet: bool = False) -> None:
        """SMS salvati sulla SIM. Se la chiavetta rifiuta, resta la memoria che usa già
        (riprovata da retry_setup)."""
        before = self._memories()
        if before and self.read_memory is None:
            self.read_memory = self._default_read_memory = before[0]
        try:
            self.port.command(_CPMS_SIM, COMMAND_TIMEOUT)
        except AtError as exc:
            if exc.kind == "TIMEOUT":
                raise
            if not quiet:
                log.warning("la chiavetta rifiuta la memoria della SIM (%s): resta %s", exc,
                            ",".join(before) or "sconosciuta")
            return
        self.sim_storage = True
        self.read_memory = self._default_read_memory = "SM"
        self.previous_memories |= {m for m in before if m != "SM"}
        after = self._memories()
        if len(after) >= 3 and after[0] != after[2]:
            # Gli SMS nuovi finirebbero in una memoria che AT+CMGL non elenca: si leggono
            # dalla memoria che +CMTI indica (lavoratore)
            log.warning("memoria degli SMS: lettura %s, arrivo %s", after[0], after[2])
        log.info("memoria degli SMS: SIM (prima: %s)", ",".join(before) or "sconosciuta")

    def _memories(self) -> list[str]:
        """Memorie di +CPMS? (lettura, scrittura, arrivo); vuoto se la chiavetta non risponde."""
        for line in self._query("AT+CPMS?"):
            if line.upper().startswith("+CPMS"):
                return [m.upper() for m in _CPMS_NAME.findall(line)]
        return []

    def _enable_notifications(self, delivery_reports: bool, *, quiet: bool = False) -> tuple[bool, bool]:
        """+CNMI: restituisce (notifica degli SMS in arrivo, rapporti di consegna)."""
        for ds in ((1, 0) if delivery_reports else (0,)):
            for mode in _CNMI_MODES:
                cmd = f"AT+CNMI={mode},1,0,{ds},0"
                try:
                    self.port.command(cmd, COMMAND_TIMEOUT)
                except AtError as exc:
                    if exc.kind == "TIMEOUT":
                        raise
                    log.debug("%s rifiutato: %s", cmd, exc)
                    continue
                if delivery_reports and not ds:
                    log.warning("la chiavetta rifiuta i rapporti di consegna in +CNMI")
                return True, bool(ds)
        if not quiet:
            log.warning("la chiavetta rifiuta +CNMI: niente rapporti di consegna, SMS in arrivo letti a intervalli")
        return False, False

    def _imsi(self) -> str:
        try:
            imsi = _digits(self.port.command("AT+CIMI", COMMAND_TIMEOUT), "+CIMI", r"\d{6,15}")
        except AtError as exc:
            if exc.kind == "TIMEOUT":
                raise
            raise ModemError(f"IMSI non leggibile ({exc})") from exc
        if imsi is None:
            raise ModemError("IMSI non leggibile: risposta senza cifre")
        return imsi

    def _query(self, cmd: str) -> list[str]:
        """Comando di sola lettura: un errore della chiavetta dà nessuna riga.

        La scadenza invece si propaga: una chiavetta che non risponde va riaperta.
        """
        try:
            return self.port.command(cmd, COMMAND_TIMEOUT)
        except AtError as exc:
            if exc.kind == "TIMEOUT":
                raise
            log.debug("%s: %s", cmd, exc)
            return []
