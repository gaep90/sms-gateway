"""Codifica dei testi e PDU degli SMS (3GPP TS 23.038 e TS 23.040), senza I/O.

- `analyze`: codifica e conteggio come li calcola openapi.com (specifica, paragrafo 3).
  È quello che finisce in `encoding`, `charactersCount` e `messageCount`.
- `build_submit_pdus`: PDU di SMS-SUBMIT per AT+CMGS in modo PDU, in una o più parti.
  Le parti fisiche possono essere più di `messageCount` (es. 36 emoji: 1 per openapi.com,
  2 sulla rete): il conteggio segue openapi.com, la rete segue lo standard.
- `parse_status_report` e `report_outcome`: rapporti di consegna ricevuti con +CDS.
- `parse_deliver`: SMS ricevuti (SMS-DELIVER), letti dalla memoria con +CMGL.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

GSM7 = "GSM-7"
UCS2 = "UCS-2"
OCTET8 = "8-bit"       # solo negli SMS ricevuti: dati binari, il testo è il latin-1 degli ottetti

# Alfabeto base GSM 03.38 (TS 23.038, 6.2.1): la posizione nella stringa è il codice.
# 0x1B è l'escape verso l'estensione, non un carattere. 0x09 è Ç maiuscola.
_BASIC = (
    "@£$¥èéùìòÇ\nØø\rÅå"
    "Δ_ΦΓΛΩΠΨΣΘΞ\x1bÆæßÉ"
    " !\"#¤%&'()*+,-./"
    "0123456789:;<=>?"
    "¡ABCDEFGHIJKLMNO"
    "PQRSTUVWXYZÄÖÑÜ§"
    "¿abcdefghijklmno"
    "pqrstuvwxyzäöñüà"
)
assert len(_BASIC) == 128
_BASIC_CODE = {ch: code for code, ch in enumerate(_BASIC) if code != 0x1B}

# Estensione (TS 23.038, 6.2.1.1): ogni carattere costa 2 settetti, 0x1B + codice
_ESCAPE = 0x1B
_EXT_CODE = {
    "\f": 0x0A, "^": 0x14, "{": 0x28, "}": 0x29, "\\": 0x2F,
    "[": 0x3C, "~": 0x3D, "]": 0x3E, "|": 0x40, "€": 0x65,
}
_BASIC_BY_CODE = {code: ch for ch, code in _BASIC_CODE.items()}
_EXT_BY_CODE = {code: ch for ch, code in _EXT_CODE.items()}

# openapi.com tratta `\` e il form feed come fuori dall'alfabeto: tutto il testo passa
# in UCS-2 (misurato sulla sandbox, specifica paragrafo 3). Vale solo per il conteggio.
_EXT_OPENAPI = frozenset(_EXT_CODE) - {"\\", "\f"}

# Capacità: parte singola e parte di un messaggio concatenato (UDH di 6 ottetti)
GSM7_SINGLE, GSM7_PART = 160, 153          # settetti
UCS2_SINGLE, UCS2_PART = 70, 67            # caratteri per il conteggio di openapi.com
_UD_MAX = 140                              # ottetti di TP-UD
_UCS2_PART_OCTETS = 134                    # 140 - UDH di 6 ottetti

# Primo ottetto di SMS-SUBMIT (TS 23.040, 9.2.2.2)
_MTI_SUBMIT = 0x01
_VPF_RELATIVE = 0x10
_SRR = 0x20
_UDHI = 0x40
# TP-VP relativo (9.2.3.12.1): 168 → (168 - 166) giorni = 48 ore, la scadenza della specifica
_VALIDITY_48H = 0xA8
_DCS = {GSM7: 0x00, UCS2: 0x08}
_TOA_INTERNATIONAL = 0x91

# Formato delle date del gateway (come la sandbox), sempre in UTC
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S +00:00"


@dataclass(frozen=True)
class TextInfo:
    encoding: str            # "GSM-7" | "UCS-2"
    characters_count: int    # come openapi.com
    message_count: int       # come openapi.com


@dataclass(frozen=True)
class SubmitPdu:
    hex: str          # PDU completo per AT+CMGS, con SMSC vuoto in testa ("00"), maiuscolo
    tpdu_length: int  # ottetti senza la parte SMSC: è l'argomento di AT+CMGS=<n>


@dataclass(frozen=True)
class StatusReport:
    mr: int
    recipient_digits: str        # TP-RA senza '+'
    status: int                  # TP-ST
    discharge_time: str | None   # TP-DT nel formato date del gateway, None se illeggibile


@dataclass(frozen=True)
class DeliverPdu:
    sender: str                  # TP-OA: cifre senza '+', o testo per un mittente alfanumerico
    timestamp: str | None        # TP-SCTS nel formato date del gateway, None se illeggibile
    encoding: str                # GSM7, UCS2 o OCTET8
    text: str                    # testo della parte
    payload: bytes               # ottetti del testo (UCS-2 e 8 bit): per unire le parti
    concat: tuple[int, int, int] | None   # (riferimento, parti, numero) dall'UDH


def length_matches(pdu_hex: str, length: int) -> bool:
    """Il <length> di +CMGL/+CMT/+CDS corrisponde al PDU.

    Per lo standard è la TPDU senza SMSC; si accetta anche il PDU intero, che alcune
    chiavette scrivono. Basta a non abbinare il PDU di un altro messaggio."""
    tpdu = tpdu_length(pdu_hex)
    return tpdu is not None and length in (tpdu, len(pdu_hex.strip()) // 2)


def tpdu_length(pdu_hex: str) -> int | None:
    """Ottetti della TPDU di un PDU con SMSC in testa (il <length> di +CMGL, +CMT, +CDS).

    None se la riga non è un PDU di lunghezza coerente."""
    text = pdu_hex.strip()
    if len(text) < 2 or len(text) % 2:
        return None
    try:
        smsc = int(text[:2], 16)
        int(text, 16)
    except ValueError:
        return None
    length = len(text) // 2 - 1 - smsc
    return length if length > 0 else None


def message_type(pdu_hex: str) -> int:
    """TP-MTI di un PDU con SMSC in testa: 0 SMS-DELIVER, 1 SMS-SUBMIT, 2 SMS-STATUS-REPORT."""
    octets = _octets(pdu_hex)
    try:
        return octets[1 + octets[0]] & 0x03
    except IndexError:
        raise ValueError("PDU troncato") from None


# --- conteggio come openapi.com ---------------------------------------------

def _count(n: int, single: int, part: int) -> int:
    return 1 if n <= single else -(-n // part)


def analyze(text: str) -> TextInfo:
    """Codifica e conteggio come openapi.com.

    GSM-7: settetti (estensione = 2). UCS-2: code point Python, quindi un'emoji vale 1
    anche se sulla rete occupa due unità UTF-16: è il conteggio misurato sulla sandbox.
    """
    septets = 0
    for ch in text:
        if ch in _BASIC_CODE:
            septets += 1
        elif ch in _EXT_OPENAPI:
            septets += 2
        else:
            n = len(text)
            return TextInfo(UCS2, n, _count(n, UCS2_SINGLE, UCS2_PART))
    return TextInfo(GSM7, septets, _count(septets, GSM7_SINGLE, GSM7_PART))


# --- SMS-SUBMIT -------------------------------------------------------------

def _encode_address(digits: str) -> bytes:
    """TP-DA internazionale: numero di cifre, tipo 0x91, semi-ottetti invertiti (F di riempimento)."""
    if not re.fullmatch(r"\d{1,20}", digits):
        raise ValueError(f"numero non valido per TP-DA: {digits!r}")
    padded = digits + ("F" if len(digits) % 2 else "")
    swapped = "".join(padded[i + 1] + padded[i] for i in range(0, len(padded), 2))
    return bytes([len(digits), _TOA_INTERNATIONAL]) + bytes.fromhex(swapped)


def _gsm7_units(text: str) -> list[tuple[int, ...]]:
    """Settetti del testo raggruppati per carattere: un escape resta unito al suo carattere."""
    units: list[tuple[int, ...]] = []
    for ch in text:
        if ch in _BASIC_CODE:
            units.append((_BASIC_CODE[ch],))
        elif ch in _EXT_CODE:
            units.append((_ESCAPE, _EXT_CODE[ch]))
        else:
            raise ValueError(f"carattere fuori dall'alfabeto GSM 03.38: {ch!r}")
    return units


def _ucs2_units(text: str) -> list[bytes]:
    """UTF-16-BE raggruppato per carattere: una coppia surrogata (emoji) resta intera."""
    return [ch.encode("utf-16-be") for ch in text]


def _split(units: list, capacity: int) -> list[list]:
    """Riempie le parti in ordine senza spezzare un gruppo tra due parti."""
    parts: list[list] = [[]]
    used = 0
    for unit in units:
        if used + len(unit) > capacity:
            parts.append([])
            used = 0
        parts[-1].append(unit)
        used += len(unit)
    return parts


def _pack7(septets: list[int], fill_bits: int) -> bytes:
    """Impacchetta i settetti (TS 23.038, 6.1.2.1.1), dopo `fill_bits` bit di riempimento.

    Il riempimento serve dopo l'UDH, perché il testo cominci al limite di un settetto.
    """
    value = 0
    for i, s in enumerate(septets):
        value |= s << (fill_bits + 7 * i)
    nbits = fill_bits + 7 * len(septets)
    return value.to_bytes((nbits + 7) // 8, "little")


def build_submit_pdus(recipient_digits: str, text: str, encoding: str, *,
                      status_report: bool, concat_ref: int) -> list[SubmitPdu]:
    """PDU di SMS-SUBMIT per `text`, una parte o più parti concatenate (UDH 8 bit, IEI 0x00).

    `encoding` è la codifica fisica, quella data da `analyze` (es. `\\` viaggia in UCS-2).
    TP-MR è 0: lo assegna la chiavetta e lo restituisce con +CMGS.
    """
    address = _encode_address(recipient_digits)
    if encoding == GSM7:
        units: list = _gsm7_units(text)
        single, part = GSM7_SINGLE, GSM7_PART
    elif encoding == UCS2:
        units = _ucs2_units(text)
        single, part = _UD_MAX, _UCS2_PART_OCTETS
    else:
        raise ValueError(f"codifica sconosciuta: {encoding!r}")

    chunks = [units] if sum(len(u) for u in units) <= single else _split(units, part)
    total = len(chunks)
    if total > 255:
        raise ValueError(f"testo troppo lungo: {total} parti (massimo 255)")

    first = _MTI_SUBMIT | _VPF_RELATIVE | (_SRR if status_report else 0) | (_UDHI if total > 1 else 0)
    head = bytes([first, 0x00]) + address + bytes([0x00, _DCS[encoding], _VALIDITY_48H])

    pdus = []
    for number, chunk in enumerate(chunks, start=1):
        udh = bytes([0x05, 0x00, 0x03, concat_ref & 0xFF, total, number]) if total > 1 else b""
        if encoding == GSM7:
            septets = [s for unit in chunk for s in unit]
            header_bits = len(udh) * 8
            fill = (7 - header_bits % 7) % 7
            udl = (header_bits + fill) // 7 + len(septets)   # in settetti, UDH compreso
            ud = udh + _pack7(septets, fill)
        else:
            data = b"".join(chunk)
            udl = len(udh) + len(data)                       # in ottetti, UDH compreso
            ud = udh + data
        tpdu = head + bytes([udl]) + ud
        pdus.append(SubmitPdu(hex=("00" + tpdu.hex()).upper(), tpdu_length=len(tpdu)))
    return pdus


# --- SMS-STATUS-REPORT ------------------------------------------------------

def _unpack7(data: bytes, count: int) -> list[int]:
    value = int.from_bytes(data, "little")
    return [(value >> (7 * i)) & 0x7F for i in range(count)]


def _decode_address(length: int, toa: int, raw: bytes) -> str:
    """Indirizzo in semi-ottetti; `length` è il numero di cifre utili."""
    if (toa >> 4) & 0x07 == 0x05:   # alfanumerico: settetti GSM, `length` in semi-ottetti
        text = []
        escape = False
        count = min(length * 4 // 7, len(raw) * 8 // 7)
        septets = _unpack7(raw, count)
        # Alcune reti scrivono come lunghezza il doppio degli ottetti invece dei semi-ottetti
        # utili: con 7 caratteri (49 bit in 7 ottetti) ne risulterebbe un ottavo, '@', fatto
        # dei bit di riempimento (zero, o <CR> come in TS 23.038 6.1.2.3.1). Un '@' o un
        # <CR> finale che chiude esattamente l'ultimo ottetto si scarta: nessun mittente
        # alfanumerico finisce così
        if count and count * 7 == len(raw) * 8 and septets[-1] in (0x00, 0x0D):
            septets = septets[:-1]
        for s in septets:
            if escape:
                text.append(_EXT_BY_CODE.get(s, " "))
                escape = False
            elif s == _ESCAPE:
                escape = True
            else:
                text.append(_BASIC_BY_CODE.get(s, " "))
        return "".join(text)
    digits = []
    for octet in raw:
        digits += [octet & 0x0F, octet >> 4]
    return "".join("0123456789*#abc"[d] for d in digits[:length] if d != 0x0F)


def _parse_timestamp(ts: bytes) -> str | None:
    """TP-SCTS/TP-DT (TS 23.040, 9.2.3.11) in UTC nel formato del gateway; None se illeggibile."""
    def bcd(octet: int) -> int:
        low, high = octet & 0x0F, octet >> 4
        if low > 9 or high > 9:
            raise ValueError("semi-ottetto non decimale")
        return low * 10 + high

    try:
        year, month, day, hour, minute, second = (bcd(o) for o in ts[:6])
        tz = ts[6]
        tens, units = tz & 0x07, tz >> 4        # bit 3 del primo semi-ottetto: segno
        if units > 9:
            return None
        quarters = (tens * 10 + units) * (-1 if tz & 0x08 else 1)
        # Il secolo non è nel PDU: i rapporti sono di messaggi recenti
        local = datetime(2000 + year, month, day, hour, minute, second,
                         tzinfo=timezone(timedelta(minutes=15 * quarters)))
    except (ValueError, IndexError):
        return None
    return local.astimezone(timezone.utc).strftime(_DATE_FORMAT)


def parse_status_report(pdu_hex: str) -> StatusReport:
    """Legge un SMS-STATUS-REPORT (TS 23.040, 9.2.2.3) come arriva dopo +CDS, SMSC in testa.

    Lancia ValueError se il PDU non è esadecimale, è troncato o non è un rapporto.
    """
    octets = _octets(pdu_hex)
    try:
        pos = 1 + octets[0]                  # salta la parte SMSC
        first = octets[pos]
        if first & 0x03 != 0x02:
            raise ValueError("il PDU non è un SMS-STATUS-REPORT")
        mr = octets[pos + 1]
        ra_len, toa = octets[pos + 2], octets[pos + 3]
        ra_end = pos + 4 + (ra_len + 1) // 2
        raw_ra = octets[pos + 4:ra_end]
        dt = octets[ra_end + 7:ra_end + 14]  # dopo TP-SCTS
        status = octets[ra_end + 14]
    except IndexError:
        raise ValueError("PDU di rapporto troncato") from None
    return StatusReport(
        mr=mr,
        recipient_digits=_decode_address(ra_len, toa, raw_ra),
        status=status,
        discharge_time=_parse_timestamp(dt),
    )


def report_outcome(status: int) -> str:
    """Esito di TP-ST (TS 23.040, 9.2.3.15): "DELIVERED", "PENDING" o "UNDELIVERABLE".

    0x00-0x02 consegnato; 0x20-0x3F errore temporaneo, il centro riprova: resta in attesa;
    il resto (riservati, specifici del centro, errori permanenti, temporanei senza più
    tentativi) non arriverà: non consegnabile.
    """
    if 0x00 <= status <= 0x02:
        return "DELIVERED"
    if 0x20 <= status <= 0x3F:
        return "PENDING"
    return "UNDELIVERABLE"


# --- SMS-DELIVER ------------------------------------------------------------

def _octets(pdu_hex: str) -> bytes:
    try:
        return bytes.fromhex(pdu_hex.strip())
    except ValueError:
        raise ValueError("PDU non esadecimale") from None


def _alphabet(dcs: int) -> str:
    """Alfabeto di TP-DCS (TS 23.038, 4). Valori riservati: GSM 7 bit, come dice lo standard."""
    group = dcs >> 4
    if group <= 0x7:                         # 00xx e 01xx: codifica generale
        if dcs & 0x20:                       # testo compresso: non decodificabile, si dà così
            return OCTET8
        return {0x0: GSM7, 0x4: OCTET8, 0x8: UCS2}.get(dcs & 0x0C, GSM7)
    if group == 0xE:                         # indicazione di messaggi in attesa, UCS-2
        return UCS2
    if group == 0xF:                         # classe del messaggio: bit 2 = dati a 8 bit
        return OCTET8 if dcs & 0x04 else GSM7
    return GSM7                              # 1000-1011 riservati, 1100-1101 MWI in GSM 7 bit


def _decode_gsm7(septets: list[int]) -> str:
    out = []
    escape = False
    for s in septets:
        if escape:
            # Codice d'estensione sconosciuto: il carattere base (TS 23.038, 6.2.1.1)
            out.append(_EXT_BY_CODE.get(s) or _BASIC_BY_CODE.get(s, " "))
            escape = False
        elif s == _ESCAPE:
            escape = True
        else:
            out.append(_BASIC_BY_CODE[s])
    return "".join(out)


def _concat(udh: bytes) -> tuple[int, int, int] | None:
    """Riferimento, totale e numero della parte da un UDH (IEI 0x00 e 0x08), None se assente."""
    pos = 0
    while pos + 2 <= len(udh):
        iei, length = udh[pos], udh[pos + 1]
        value = udh[pos + 2:pos + 2 + length]
        if len(value) < length:
            break
        if iei == 0x00 and length == 3:
            ref, total, number = value
        elif iei == 0x08 and length == 4:
            ref, total, number = (value[0] << 8) | value[1], value[2], value[3]
        else:
            pos += 2 + length
            continue
        # Valori impossibili: l'elemento si ignora (TS 23.040, 9.2.3.24.1)
        if total >= 1 and 1 <= number <= total:
            return ref, total, number
        return None
    return None


def parse_deliver(pdu_hex: str) -> DeliverPdu:
    """Legge un SMS-DELIVER (TS 23.040, 9.2.2.1) come lo dà +CMGL in modo PDU, SMSC in testa.

    Lancia ValueError se il PDU non è esadecimale, è troncato o non è un SMS-DELIVER.
    """
    octets = _octets(pdu_hex)
    try:
        pos = 1 + octets[0]                          # salta la parte SMSC
        first = octets[pos]
        if first & 0x03 != 0x00:
            raise ValueError("il PDU non è un SMS-DELIVER")
        oa_len, toa = octets[pos + 1], octets[pos + 2]
        oa_end = pos + 3 + (oa_len + 1) // 2
        raw_oa = octets[pos + 3:oa_end]
        dcs = octets[oa_end + 1]                     # dopo TP-PID
        scts = octets[oa_end + 2:oa_end + 9]
        udl = octets[oa_end + 9]
        ud = octets[oa_end + 10:]
        if len(scts) < 7:
            raise IndexError
    except IndexError:
        raise ValueError("PDU di SMS troncato") from None

    encoding = _alphabet(dcs)
    udh = b""
    if first & _UDHI:
        if not ud or len(ud) < 1 + ud[0]:
            raise ValueError("UDH troncato")
        udh = ud[1:1 + ud[0]]
    header_octets = 1 + len(udh) if first & _UDHI else 0

    if encoding == GSM7:
        header_bits = header_octets * 8
        fill = (7 - header_bits % 7) % 7
        count = udl - (header_bits + fill) // 7
        if count < 0 or len(ud) * 8 < header_bits + fill + 7 * count:
            raise ValueError("testo GSM 7 bit troncato")
        value = int.from_bytes(ud, "little") >> (header_bits + fill)
        septets = [(value >> (7 * i)) & 0x7F for i in range(count)]
        text = _decode_gsm7(septets)
        payload = b""
    else:
        if len(ud) < udl:
            raise ValueError("testo troncato")
        payload = bytes(ud[header_octets:udl])
        if encoding == UCS2:
            # Una coppia surrogata può restare a metà tra due parti: si ricompone unendo
            # gli ottetti delle parti (vedi received.py); qui la metà diventa U+FFFD
            text = payload[:len(payload) & ~1].decode("utf-16-be", errors="replace")
        else:
            text = payload.decode("latin-1")

    return DeliverPdu(
        sender=_decode_address(oa_len, toa, raw_oa),
        timestamp=_parse_timestamp(scts),
        encoding=encoding,
        text=text,
        payload=payload,
        concat=_concat(udh),
    )


def join_parts(parts: list[DeliverPdu]) -> str:
    """Testo di un messaggio dalle sue parti, già in ordine.

    Le parti UCS-2 si uniscono come ottetti prima di decodificarle: un'emoji spezzata tra
    due parti torna intera.
    """
    if parts and all(p.encoding == UCS2 for p in parts):
        data = b"".join(p.payload for p in parts)
        return data[:len(data) & ~1].decode("utf-16-be", errors="replace")
    return "".join(p.text for p in parts)
