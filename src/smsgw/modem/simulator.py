"""Chiavetta simulata: risponde ai comandi AT come le chiavette provate (3GPP TS 27.005/27.007).

Serve a provare il gateway senza hardware. Tre modi d'uso:

- `SimulatedModem`: macchina a stati pura, riceve byte con `feed()` e restituisce byte
  con `read_output()`.
- `FakeSerial`: oggetto con la stessa interfaccia minima di `serial.Serial` (pyserial),
  per i test nello stesso processo.
- `serve_tcp()`: server TCP; il gateway lo apre con
  `serial.serial_for_url("socket://127.0.0.1:7001")` come se fosse una porta seriale.
  Ogni connessione è una porta distinta della stessa chiavetta.

Risposte riprese dalle prove del 03-04/12/2026 (paragrafo 9 della specifica) dove note.
Dove non note (lettura dell'ICCID, memoria degli SMS, +CMGL) seguono lo standard 3GPP e
vanno verificate sulle chiavette vere.

SMS in arrivo: `SimulatedModem.receive(pdu)` mette un SMS-DELIVER nella memoria della SIM
e lo segnala come la chiavetta vera secondo +CNMI; `deliver_pdus()` costruisce i PDU.
"""

from __future__ import annotations

import re
import select
import socket
import socketserver
import threading
import time
from dataclasses import dataclass, field

from smsgw.modem import pdu as _pdu

CTRL_Z = 0x1A
ESC = 0x1B

# Codici +CMS ERROR (3GPP TS 27.005, 3.2.5)
CMS_OPERATION_NOT_SUPPORTED = 303
CMS_INVALID_PDU_PARAMETER = 304
CMS_INVALID_TEXT_PARAMETER = 305
CMS_SIM_NOT_INSERTED = 310
CMS_MEMORY_FAILURE = 320
CMS_INVALID_MEMORY_INDEX = 321
CMS_MEMORY_FULL = 322
CMS_NO_NETWORK_SERVICE = 331
CMS_UNKNOWN_ERROR = 500

# Codici +CME ERROR (3GPP TS 27.007, 9.2)
CME_SIM_NOT_INSERTED = 10
CME_INVALID_PARAMETER = 50

# +CNMI: valori ammessi per <mode>,<mt>,<bm>,<ds>,<bfr>. ds=2 (+CDSI) non è modellato.
_CNMI_ALLOWED = ({0, 1, 2}, {0, 1, 2, 3}, {0, 2}, {0, 1}, {0, 1})
_CNMI_TEST = ("(0-2)", "(0-3)", "(0,2)", "(0,1)", "(0,1)")


@dataclass
class SentSms:
    """Un invio accettato dalla chiavetta simulata."""

    mode: str              # "pdu" o "text"
    mr: int                # message reference restituito con +CMGS
    pdu: str | None = None     # PDU completo in esadecimale (modo PDU)
    tpdu: str | None = None    # PDU senza la parte SMSC (modo PDU)
    destination: str | None = None  # destinatario (modo testo)
    text: str | None = None         # testo (modo testo)


@dataclass
class ModemProfile:
    """Identità e stato della chiavetta simulata. Valori predefiniti come la ZTE provata."""

    manufacturer: str = "ZTE CORPORATION"
    model: str = "K3806-Z"
    revision: str = "EAGLE_R1.5.3.8_C"
    imei: str = "860000000000001"
    imsi: str = "222880000000001"
    iccid: str = "8939880000000000001"
    msisdn: str | None = None           # molte SIM non lo hanno salvato: +CNUM vuoto
    operator: str = "WINDTRE"
    access_technology: int = 2           # 2 = UTRAN (3G)
    smsc: str = "+393205858500"
    sim_inserted: bool = True
    registration: int = 1                # +CREG stat: 1 = registrata, rete di casa
    rssi: int = 20                       # +CSQ: 0-31, 99 = sconosciuto
    sim_capacity: int = 30               # SMS che la memoria della SIM può tenere


@dataclass
class _Settings:
    """Impostazioni della chiavetta, comuni a tutte le porte."""

    cmgf: int = 0
    cscs: str = "IRA"
    creg_n: int = 0
    cnmi: tuple[int, int, int, int, int] = (0, 0, 0, 0, 0)
    csmp: tuple[int, int, int, int] = (17, 167, 0, 0)
    cpms: tuple[str, str, str] = ("ME", "ME", "ME")


class Channel:
    """Una porta della chiavetta: riga in corso, testo dopo il prompt, uscita, eco.

    Le chiavette provate rispondono ai comandi su tutte e due le porte (paragrafo 9):
    ogni porta ha i suoi buffer, le impostazioni SMS e gli invii sono comuni.
    """

    def __init__(self, modem: "SimulatedModem"):
        self.modem = modem
        self.line = bytearray()
        self.input: bytearray | None = None          # testo/PDU dopo il prompt ">"
        self.pending: tuple[str, object] | None = None
        self.out = bytearray()
        self.echo = True
        self.cmee = 0

    def feed(self, data: bytes) -> None:
        self.modem.feed(data, self)

    def read_output(self, size: int | None = None) -> bytes:
        return self.modem.read_output(size, self)

    @property
    def output_waiting(self) -> int:
        return self.modem.output_waiting_on(self)


class SimulatedModem:
    def __init__(self, profile: ModemProfile | None = None, *, delivery_reports: bool = True):
        self.profile = profile or ModemProfile()
        # Se True e il PDU chiede il rapporto (TP-SRR) con +CNMI ds=1, emette +CDS subito
        self.delivery_reports = delivery_reports
        self.settings = _Settings()
        self.sent: list[SentSms] = []
        # Memoria degli SMS (una sola, comune a "SM" e "ME"): indice → (stato, PDU)
        # Memorie degli SMS: la SIM ("SM") e quella della chiavetta ("ME"; "MT" la usa anche lei)
        self.storage: dict[int, tuple[int, str]] = {}
        self.me_storage: dict[int, tuple[int, str]] = {}
        self.commands: list[str] = []
        # Errore +CMS da restituire al prossimo invio (prova dei fallimenti)
        self.fail_next_send: int | None = None
        self._mr = 0
        self._lock = threading.Lock()
        self._default = Channel(self)
        self._ch = self._default        # canale del comando in elaborazione
        self._urc = self._default       # canale delle notifiche: l'ultimo che ha impostato +CNMI

    # --- interfaccia a byte -------------------------------------------------

    def open_channel(self) -> "Channel":
        """Nuova porta della stessa chiavetta: buffer e eco propri, stato comune."""
        return Channel(self)

    def feed(self, data: bytes, channel: "Channel | None" = None) -> None:
        with self._lock:
            self._ch = channel or self._default
            for byte in data:
                self._feed_byte(byte)

    def read_output(self, size: int | None = None, channel: "Channel | None" = None) -> bytes:
        ch = channel or self._default
        with self._lock:
            if size is None or size >= len(ch.out):
                out, ch.out = bytes(ch.out), bytearray()
            else:
                out, ch.out = bytes(ch.out[:size]), ch.out[size:]
            return out

    def output_waiting_on(self, channel: "Channel | None" = None) -> int:
        with self._lock:
            return len((channel or self._default).out)

    @property
    def output_waiting(self) -> int:
        return self.output_waiting_on(None)

    def receive(self, pdu_hex: str) -> int | None:
        """Arriva un SMS: va in memoria (indice restituito) e si notifica secondo +CNMI.

        Con mt=2 l'SMS non si salva e arriva con +CMT; memoria piena: None, perso.
        """
        pdu_hex = pdu_hex.upper()
        with self._lock:
            mt = self.settings.cnmi[1]
            if mt in (2, 3):
                self._urc.out += f"\r\n+CMT: ,{_tpdu_length(pdu_hex)}\r\n{pdu_hex}\r\n".encode("ascii")
                return None
            store = self._memory(self.settings.cpms[2])
            free = [i for i in range(1, self.profile.sim_capacity + 1) if i not in store]
            if not free:
                return None
            index = free[0]
            store[index] = (0, pdu_hex)
            if mt == 1:
                self._urc.out += f'\r\n+CMTI: "{self.settings.cpms[2]}",{index}\r\n'.encode("ascii")
            return index

    def inject_unsolicited(self, text: str) -> None:
        """Mette in uscita una notifica non richiesta (es. +CMTI, +CDS) sul canale delle notifiche."""
        with self._lock:
            self._urc.out += b"\r\n" + text.encode("latin-1") + b"\r\n"

    # --- elaborazione -------------------------------------------------------

    def _feed_byte(self, byte: int) -> None:
        if self._ch.input is not None:
            if self._ch.echo and byte not in (CTRL_Z, ESC):
                self._ch.out.append(byte)
            if byte == CTRL_Z:
                data, self._ch.input = bytes(self._ch.input), None
                self._finish_send(data)
            elif byte == ESC:
                self._ch.input, self._ch.pending = None, None
                self._ok()
            else:
                self._ch.input.append(byte)
            return

        if self._ch.echo:
            self._ch.out.append(byte)
        if byte == 0x0D:            # CR chiude il comando
            line = self._ch.line.decode("latin-1").strip()
            self._ch.line.clear()
            if line:
                try:
                    self._command(line)
                except Exception:  # noqa: BLE001 - una chiavetta vera risponde ERROR e resta usabile
                    self._error()
        elif byte == 0x0A:          # LF dopo CR: ignorato
            pass
        else:
            self._ch.line.append(byte)

    def _command(self, line: str) -> None:
        self.commands.append(line)
        upper = line.upper()
        if not upper.startswith("AT"):
            self._error()
            return
        body = line[2:]
        body_upper = upper[2:]

        if body_upper == "":
            self._ok()
        elif re.fullmatch(r"E[01]?", body_upper):
            self._ch.echo = body_upper == "E1"
            self._ok()
        elif body_upper in ("Z", "&F"):
            self.settings = _Settings()
            self._ch.echo, self._ch.cmee = True, 0
            self._ok()
        elif body_upper.startswith("+"):
            self._extended(body, body_upper)
        else:
            self._error()

    def _extended(self, body: str, upper: str) -> None:
        p = self.profile
        s = self.settings
        m = re.fullmatch(r"\+([A-Z]+)(=\?|\?|=(.*))?", upper)
        if not m:
            self._error()
            return
        name, suffix = m.group(1), m.group(2) or ""
        raw_args = body[len(name) + 2:] if suffix.startswith("=") and suffix != "=?" else ""
        query, test, setter = suffix == "?", suffix == "=?", suffix.startswith("=") and suffix != "=?"

        sim_needed = {"CIMI", "CCID", "CNUM", "CSCA", "CMGS", "CPMS", "CMGL", "CMGR", "CMGD"}
        if name in sim_needed and not p.sim_inserted:
            if name.startswith("CM") or name == "CPMS":
                self._cms_error(CMS_SIM_NOT_INSERTED)
            else:
                self._cme_error(CME_SIM_NOT_INSERTED)
            return

        if name == "CMEE" and setter:
            if not re.fullmatch(r"[0-2]", raw_args):
                self._error()
                return
            self._ch.cmee = int(raw_args)
            self._ok()
        elif name == "CPIN" and query:
            if not p.sim_inserted:
                self._cme_error(CME_SIM_NOT_INSERTED)
            else:
                self._info("+CPIN: READY")
        elif name == "CREG" and query:
            self._info(f"+CREG: {s.creg_n},{p.registration}")
        elif name == "CREG" and setter:
            if not re.fullmatch(r"[0-2]", raw_args):
                self._cme_error(CME_INVALID_PARAMETER)
                return
            s.creg_n = int(raw_args)
            self._ok()
        elif name == "CSQ" and not suffix:
            self._info(f"+CSQ: {p.rssi},99")
        elif name == "COPS" and query:
            if p.registration in (1, 5):
                self._info(f'+COPS: 0,0,"{p.operator}",{p.access_technology}')
            else:
                self._info("+COPS: 0")
        elif name in ("CGSN", "GSN") and not suffix:
            self._info(p.imei)
        elif name == "CIMI" and not suffix:
            self._info(p.imsi)
        elif name == "CCID" and not suffix:
            self._info(f"+CCID: {p.iccid}")
        elif name in ("CGMI", "GMI") and not suffix:
            self._info(p.manufacturer)
        elif name in ("CGMM", "GMM") and not suffix:
            self._info(p.model)
        elif name in ("CGMR", "GMR") and not suffix:
            self._info(p.revision)
        elif name == "CNUM" and not suffix:
            if p.msisdn:
                self._info(f'+CNUM: "","{p.msisdn}",145')
            else:
                self._ok()
        elif name == "CMGF":
            if test:
                self._info("+CMGF: (0-1)")
            elif query:
                self._info(f"+CMGF: {s.cmgf}")
            elif raw_args in ("0", "1"):
                s.cmgf = int(raw_args)
                self._ok()
            else:
                self._error()
        elif name == "CSCS":
            if query:
                self._info(f'+CSCS: "{s.cscs}"')
            elif setter and re.fullmatch(r'"(GSM|IRA|UCS2|8859-1)"', raw_args.upper()):
                s.cscs = raw_args.strip('"').upper()
                self._ok()
            else:
                self._error()
        elif name == "CSCA" and query:
            toa = 145 if p.smsc.startswith("+") else 129
            self._info(f'+CSCA: "{p.smsc}",{toa}')
        elif name == "CSMP":
            if query:
                self._info("+CSMP: " + ",".join(str(v) for v in s.csmp))
            elif setter and re.fullmatch(r"\d+(,\d+){0,3}", raw_args):
                values = [int(v) for v in raw_args.split(",")] + list(s.csmp)[len(raw_args.split(",")):]
                s.csmp = tuple(values[:4])  # type: ignore[assignment]
                self._ok()
            else:
                self._error()
        elif name == "CNMI":
            if query:
                self._info("+CNMI: " + ",".join(str(v) for v in s.cnmi))
            elif test:
                self._info("+CNMI: " + ",".join(_CNMI_TEST))
            elif setter and re.fullmatch(r"\d(,\d){0,4}", raw_args):
                given = [int(v) for v in raw_args.split(",")]
                if any(v not in allowed for v, allowed in zip(given, _CNMI_ALLOWED)):
                    self._cms_error(CMS_OPERATION_NOT_SUPPORTED)
                    return
                s.cnmi = tuple(given + [0] * (5 - len(given)))  # type: ignore[assignment]
                self._urc = self._ch
                self._ok()
            else:
                self._error()
        elif name == "CMGS" and setter:
            self._start_send(raw_args)
        elif name == "CPMS":
            self._cpms(query, setter, raw_args)
        elif name == "CMGL" and setter:
            self._cmgl(raw_args)
        elif name == "CMGR" and setter:
            self._cmgr(raw_args)
        elif name == "CMGD" and setter:
            self._cmgd(raw_args)
        else:
            self._error()

    def _start_send(self, raw_args: str) -> None:
        if self.profile.registration not in (1, 5):
            self._cms_error(CMS_NO_NETWORK_SERVICE)
            return
        if self.settings.cmgf == 0:
            if not raw_args.isdigit() or not 1 <= int(raw_args) <= 164:
                self._cms_error(CMS_INVALID_PDU_PARAMETER)
                return
            self._ch.pending = ("pdu", int(raw_args))
        else:
            m = re.fullmatch(r'"(\+?\d{1,20})"(,(\d+))?', raw_args)
            if not m:
                self._cms_error(CMS_INVALID_TEXT_PARAMETER)
                return
            self._ch.pending = ("text", m.group(1))
        self._ch.input = bytearray()
        self._ch.out += b"\r\n> "

    def _finish_send(self, data: bytes) -> None:
        pending, self._ch.pending = self._ch.pending, None
        if pending is None:
            self._error()
            return
        if self.fail_next_send is not None:
            code, self.fail_next_send = self.fail_next_send, None
            self._cms_error(code)
            return
        kind, arg = pending
        mr = self._mr
        self._mr = (self._mr + 1) % 256
        if kind == "pdu":
            pdu = data.decode("latin-1").strip()
            tpdu = _check_submit_pdu(pdu, int(arg))  # type: ignore[arg-type]
            if tpdu is None:
                self._cms_error(CMS_INVALID_PDU_PARAMETER)
                return
            self.sent.append(SentSms(mode="pdu", mr=mr, pdu=pdu.upper(), tpdu=tpdu))
            self._info(f"+CMGS: {mr}")
            first_octet = int(tpdu[0:2], 16)
            mode, ds = self.settings.cnmi[0], self.settings.cnmi[3]
            if self.delivery_reports and first_octet & 0x20 and ds == 1 and mode in (1, 2):
                # Con mode 0 le notifiche resterebbero nella chiavetta: qui non sono modellate
                report = status_report_pdu(mr, tpdu)
                self._urc.out += f"\r\n+CDS: {len(report) // 2 - 1}\r\n{report}\r\n".encode("ascii")
        else:
            self.sent.append(
                SentSms(mode="text", mr=mr, destination=str(arg), text=data.decode("latin-1"))
            )
            self._info(f"+CMGS: {mr}")

    # --- memoria degli SMS ----------------------------------------------------

    def _memory(self, name: str) -> dict[int, tuple[int, str]]:
        return self.storage if name == "SM" else self.me_storage

    def _cpms_counts(self) -> str:
        total = self.profile.sim_capacity
        return ",".join(f"{len(self._memory(m))},{total}" for m in self.settings.cpms)

    def _cpms(self, query: bool, setter: bool, raw_args: str) -> None:
        if query:
            total = self.profile.sim_capacity
            self._info("+CPMS: " + ",".join(f'"{m}",{len(self._memory(m))},{total}' for m in self.settings.cpms))
            return
        names = [a.strip().strip('"').upper() for a in raw_args.split(",")] if setter else []
        if not names or len(names) > 3 or any(n not in ("SM", "ME", "MT") for n in names):
            self._cms_error(CMS_OPERATION_NOT_SUPPORTED)
            return
        self.settings.cpms = tuple(names + list(self.settings.cpms)[len(names):])  # type: ignore[assignment]
        self._info("+CPMS: " + self._cpms_counts())

    def _cmgl(self, raw_args: str) -> None:
        if self.settings.cmgf != 0 or not raw_args.isdigit() or int(raw_args) > 4:
            self._cms_error(CMS_OPERATION_NOT_SUPPORTED)
            return
        wanted = int(raw_args)
        for index in sorted(self._memory(self.settings.cpms[0])):
            stat, pdu_hex = self._memory(self.settings.cpms[0])[index]
            if wanted == 4 or stat == wanted:
                self._emit_line(f"+CMGL: {index},{stat},,{_tpdu_length(pdu_hex)}")
                self._ch.out += pdu_hex.encode("ascii") + b"\r\n"
                if stat == 0:
                    self._memory(self.settings.cpms[0])[index] = (1, pdu_hex)     # letto
        self._ok()

    def _cmgr(self, raw_args: str) -> None:
        if not raw_args.isdigit() or int(raw_args) not in self._memory(self.settings.cpms[0]):
            self._cms_error(CMS_INVALID_MEMORY_INDEX)
            return
        index = int(raw_args)
        stat, pdu_hex = self._memory(self.settings.cpms[0])[index]
        self._emit_line(f"+CMGR: {stat},,{_tpdu_length(pdu_hex)}")
        self._ch.out += pdu_hex.encode("ascii") + b"\r\n"
        if stat == 0:
            self._memory(self.settings.cpms[0])[index] = (1, pdu_hex)
        self._ok()

    def _cmgd(self, raw_args: str) -> None:
        m = re.fullmatch(r"(\d+)(,[0-4])?", raw_args)
        if not m or not 1 <= int(m.group(1)) <= self.profile.sim_capacity:
            self._cms_error(CMS_INVALID_MEMORY_INDEX)
            return
        self._memory(self.settings.cpms[0]).pop(int(m.group(1)), None)    # indice vuoto: OK, come le chiavette
        self._ok()

    # --- uscita -------------------------------------------------------------

    def _emit_line(self, text: str) -> None:
        self._ch.out += b"\r\n" + text.encode("latin-1") + b"\r\n"

    def _ok(self) -> None:
        self._ch.out += b"\r\nOK\r\n"

    def _info(self, text: str) -> None:
        self._emit_line(text)
        self._ok()

    def _error(self) -> None:
        self._ch.out += b"\r\nERROR\r\n"

    def _cme_error(self, code: int) -> None:
        if self._ch.cmee == 0:
            self._error()
        else:
            self._emit_line(f"+CME ERROR: {code}")

    def _cms_error(self, code: int) -> None:
        self._emit_line(f"+CMS ERROR: {code}")


# --- PDU -------------------------------------------------------------------

def _check_submit_pdu(pdu: str, declared_length: int) -> str | None:
    """Controlla un PDU di SMS-SUBMIT e restituisce la parte TPDU, o None se non valido.

    Controlla: esadecimale, lunghezza dichiarata in AT+CMGS (ottetti senza SMSC),
    tipo SMS-SUBMIT, indirizzo di destinazione leggibile. Non decodifica il testo.
    """
    if not re.fullmatch(r"([0-9A-Fa-f]{2})+", pdu):
        return None
    octets = bytes.fromhex(pdu)
    smsc_len = octets[0]
    tpdu = octets[1 + smsc_len:]
    if len(tpdu) != declared_length or len(tpdu) < 7:
        return None
    if tpdu[0] & 0x03 != 0x01:          # TP-MTI deve essere SMS-SUBMIT
        return None
    da_digits = tpdu[2]
    da_octets = (da_digits + 1) // 2
    if not 1 <= da_digits <= 20 or len(tpdu) < 3 + 1 + da_octets + 3:
        return None
    return tpdu.hex().upper()


def _destination_from_submit(tpdu: bytes) -> bytes:
    """Restituisce il campo TP-DA (lunghezza, tipo, cifre) di un SMS-SUBMIT."""
    da_digits = tpdu[2]
    return tpdu[2:4 + (da_digits + 1) // 2]


def _scts(now: float) -> bytes:
    """Timestamp nel formato TP-SCTS (semi-ottetti invertiti, fuso orario 0)."""
    t = time.gmtime(now)
    fields = [t.tm_year % 100, t.tm_mon, t.tm_mday, t.tm_hour, t.tm_min, t.tm_sec, 0]
    return bytes(((v % 10) << 4) | (v // 10) for v in fields)


def status_report_pdu(mr: int, submit_tpdu_hex: str, status: int = 0x00, now: float | None = None) -> str:
    """Costruisce il PDU di un SMS-STATUS-REPORT (TS 23.040, 9.2.2.3) per un invio.

    `status` è TP-ST: 0x00 = consegnato. Il PDU comincia con un SMSC vuoto (00).
    """
    now = time.time() if now is None else now
    tpdu = bytes.fromhex(submit_tpdu_hex)
    body = (
        bytes([0x06, mr])                       # TP-MTI = status report, TP-MR
        + _destination_from_submit(tpdu)        # TP-RA = destinatario dell'invio
        + _scts(now)                            # TP-SCTS
        + _scts(now)                            # TP-DT
        + bytes([status])                       # TP-ST
    )
    return ("00" + body.hex()).upper()


def _tpdu_length(pdu_hex: str) -> int:
    """Lunghezza senza la parte SMSC: quella che +CMGL, +CMGR e +CMT riportano."""
    return len(pdu_hex) // 2 - 1 - int(pdu_hex[:2], 16)


def _encode_oa(sender: str) -> bytes:
    """TP-OA: numero internazionale (cifre, '+' facoltativo) o mittente alfanumerico."""
    digits = sender.lstrip("+")
    if digits.isdigit():
        return _pdu._encode_address(digits)
    septets = [s for unit in _pdu._gsm7_units(sender) for s in unit]
    packed = _pdu._pack7(septets, 0)
    # TS 23.040 9.1.2.5: lunghezza in semi-ottetti utili, cioè 7 bit per settetto
    return bytes([(len(septets) * 7 + 3) // 4, 0xD0]) + packed


def deliver_pdus(sender: str, text: str, *, ref: int = 0x42, now: float | None = None,
                 smsc: str = "393205858500", ref16: bool = False) -> list[str]:
    """PDU di SMS-DELIVER come li consegna la rete, una o più parti (UDH con riferimento).

    `sender`: "+393331234567" o un nome ("TIM"). Codifica GSM 7 bit se il testo ci sta,
    altrimenti UCS-2. Con `ref16` l'UDH usa il riferimento a 16 bit (IEI 0x08).
    """
    now = time.time() if now is None else now
    encoding = _pdu.GSM7
    try:
        units: list = _pdu._gsm7_units(text)
        single, part_capacity = _pdu.GSM7_SINGLE, _pdu.GSM7_PART - (1 if ref16 else 0)
    except ValueError:
        encoding = _pdu.UCS2
        units = [ch.encode("utf-16-be") for ch in text]
        single, part_capacity = 140, 134 - (1 if ref16 else 0)
    chunks = [units] if sum(len(u) for u in units) <= single else _pdu._split(units, part_capacity)
    smsc_field = _pdu._encode_address(smsc)[1:]           # tipo + cifre, senza il conteggio
    head_smsc = bytes([len(smsc_field)]) + smsc_field
    out = []
    for number, chunk in enumerate(chunks, start=1):
        total = len(chunks)
        if total == 1:
            udh = b""
        elif ref16:
            udh = bytes([0x06, 0x08, 0x04, (ref >> 8) & 0xFF, ref & 0xFF, total, number])
        else:
            udh = bytes([0x05, 0x00, 0x03, ref & 0xFF, total, number])
        first = 0x04 | (0x40 if udh else 0)                 # TP-MMS: nessun altro messaggio
        if encoding == _pdu.GSM7:
            septets = [s for unit in chunk for s in unit]
            bits = len(udh) * 8
            fill = (7 - bits % 7) % 7
            udl = (bits + fill) // 7 + len(septets)
            ud = udh + _pdu._pack7(septets, fill)
        else:
            data = b"".join(chunk)
            udl = len(udh) + len(data)
            ud = udh + data
        tpdu = (bytes([first]) + _encode_oa(sender) + bytes([0x00, 0x00 if encoding == _pdu.GSM7 else 0x08])
                + _scts(now) + bytes([udl]) + ud)
        out.append((head_smsc + tpdu).hex().upper())
    return out


# --- adattatori ------------------------------------------------------------

@dataclass
class FakeSerial:
    """Interfaccia minima di serial.Serial sopra una SimulatedModem, per i test."""

    modem: SimulatedModem = field(default_factory=SimulatedModem)
    channel: Channel | None = None     # None = porta predefinita della chiavetta
    timeout: float | None = 0.0
    is_open: bool = True

    def write(self, data: bytes) -> int:
        self.modem.feed(data, self.channel)
        return len(data)

    def read(self, size: int = 1) -> bytes:
        return self.modem.read_output(size, self.channel)

    def read_all(self) -> bytes:
        return self.modem.read_output(None, self.channel)

    @property
    def in_waiting(self) -> int:
        return self.modem.output_waiting_on(self.channel)

    def reset_input_buffer(self) -> None:
        self.modem.read_output(None, self.channel)

    def flush(self) -> None:
        pass

    def close(self) -> None:
        self.is_open = False


class _Handler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        modem: SimulatedModem = self.server.modem  # type: ignore[attr-defined]
        channel = modem.open_channel()   # ogni connessione è una porta a sé
        sock: socket.socket = self.request
        try:
            while True:
                ready, _, _ = select.select([sock], [], [], 0.05)
                if ready:
                    data = sock.recv(4096)
                    if not data:
                        return
                    channel.feed(data)
                out = channel.read_output()
                if out:
                    sock.sendall(out)
        except ConnectionError:   # il client se n'è andato senza chiudere (Windows: WinError 10054)
            return


class _Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def make_tcp_server(host: str, port: int, modem: SimulatedModem | None = None) -> _Server:
    """Crea il server senza avviarlo. Una sola chiavetta: ogni connessione è una sua porta."""
    server = _Server((host, port), _Handler)
    server.modem = modem or SimulatedModem()  # type: ignore[attr-defined]
    return server


def serve_tcp(host: str = "127.0.0.1", port: int = 7001, modem: SimulatedModem | None = None) -> None:
    with make_tcp_server(host, port, modem) as server:
        server.serve_forever()
