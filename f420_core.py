#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""f420_core.py - Motor de datos para Icom IC-F420-11 (CS-F300 / formato .ICF).

Contenido de este módulo:

  * Lectura y escritura del formato .ICF de Icom (archivo de texto con líneas
    ``AAAA LL<datos en hexadecimal>``).  El formato .ICF NO lleva checksum por
    línea (confirmado con los respaldos reales de la radio y con CHIRP); lo que
    sí lleva checksum es cada bloque E4 del protocolo serie, que este módulo
    calcula y verifica.
  * Mapa de memoria del IC-F420 (2048 bytes = 128 bloques de 16):
      - 0x0000  cabecera / identificación de modelo (p. ej. ``20 55 02 00``)
      - 0x01F0  tabla de canales: 32 registros de 18 bytes
                (2 bancos x 16 canales)
      - 0x0430  tabla auxiliar por canal (32 x 6 bytes)
      - 0x0540  nombres de canal: 8 bytes por canal (16 por banco)
      - 0x07E8  número de serie / texto final
  * Registro de canal (18 bytes), deducido de los .ICF reales:
      0..2  frecuencia RX  (BCD de 6 dígitos, unidad = 1 kHz)
      3..5  frecuencia TX  (BCD de 6 dígitos, unidad = 1 kHz)
      6..17 ajustes del canal (potencia, ancho, tonos, scan...).  Se conservan
            como bytes opacos para no corromper configuraciones no verificadas.
  * Validación estricta de banda del IC-F420-11 (según la ayuda de CS-F300):
      400-430 / 450-470 / 470-490 / 490-512 MHz, pasos de 5 y 6.25 kHz.
  * Importación/exportación CSV con la misma validación.
  * Comunicación serie (9600 8N1, cable de 1 hilo con eco local) reutilizando
    la lógica física del script probado ``icom_f420_probe.py``.

Uso de línea de comandos (Paso 1, tabla decodificada en consola)::

    python3 f420_core.py ruta/al/respaldo.ICF

El módulo no depende de la GUI ni de pyserial salvo al usar la radio.
"""

from __future__ import annotations

import csv
import io
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Optional

# ---------------------------------------------------------------------------
# Constantes del formato
# ---------------------------------------------------------------------------

MEM_SIZE = 0x800                 # 2048 bytes
LINE_BYTES = 16                 # bytes de datos por línea .ICF

CHANNEL_TABLE = 0x1F0
CHANNEL_COUNT = 32              # 2 bancos x 16 canales
CHANNEL_RECORD = 18            # bytes por registro de canal
BANK_SIZE = 16
CHANNEL_RX_OFF = 0
CHANNEL_TX_OFF = 3
CHANNEL_TAIL_OFF = 6

NAME_TABLE = 0x540
NAME_LEN = 8

DEFAULT_MODEL = "20550200"
EMPTY_RECORD = bytes.fromhex("ff 00 00 00 00 00 80 08 00 03 02 30 00 00 00 81 00 00")

#: Límites de banda del IC-F420 (texto de ayuda de CS-F300 Rev.2.1).
BAND_SPLITS = (
    ("L", "L (400-430 MHz)", 400.0, 430.0),
    ("ML", "ML (450-470 MHz)", 450.0, 470.0),
    ("MH", "MH (470-490 MHz)", 470.0, 490.0),
    ("H", "H (490-512 MHz)", 490.0, 512.0),
)
DEFAULT_BAND = "ML"

#: Pasos válidos admitidos por el IC-F420: 5 y 6.25 kHz (12.5 y 25 son
#: múltiplos de 6.25 kHz).
VALID_STEPS_KHZ = (5.0, 6.25, 12.5, 25.0)

#: Potencia de transmisión: nibble bajo del byte 9 del registro.
POWER_VALUES = {1: "Baja 1", 2: "Baja 2", 3: "Alta"}
POWER_BY_LABEL = {v: k for k, v in POWER_VALUES.items()}

#: Ancho de banda: nibble alto del byte 12 (0 = 25 kHz, 8 = 12.5 kHz).
WIDTH_WIDE = 0
WIDTH_NARROW = 8
WIDTH_VALUES = {WIDTH_WIDE: "Ancho (25 kHz)", WIDTH_NARROW: "Estrecho (12.5 kHz)"}
WIDTH_BY_LABEL = {v: k for k, v in WIDTH_VALUES.items()}

#: Tonos CTCSS estándar (EIA) - se usan en la interfaz y en CSV.
CTCSS_TONES = (
    67.0, 69.3, 71.9, 74.4, 77.0, 79.7, 82.5, 85.4, 88.5, 91.5, 94.8, 97.4,
    100.0, 103.5, 107.2, 110.9, 114.8, 118.8, 123.0, 127.3, 131.8, 136.5,
    141.3, 146.2, 151.4, 156.7, 159.8, 162.2, 165.5, 167.9, 171.3, 173.8,
    177.3, 179.9, 183.5, 186.2, 189.9, 192.8, 196.6, 199.5, 203.5, 206.5,
    210.7, 213.8, 218.1, 221.3, 225.7, 229.1, 233.6, 241.8, 250.3, 254.1,
)

#: Códigos DCS estándar.
DCS_CODES = (
    "023", "025", "026", "031", "032", "036", "043", "047", "051", "053",
    "054", "065", "071", "072", "073", "074", "114", "115", "116", "122",
    "125", "131", "132", "134", "143", "145", "152", "155", "156", "162",
    "165", "172", "174", "205", "212", "223", "225", "226", "243", "244",
    "245", "246", "251", "252", "255", "261", "263", "265", "266", "271",
    "274", "306", "311", "315", "325", "331", "332", "343", "346", "351",
    "356", "364", "365", "371", "411", "412", "413", "423", "431", "432",
    "445", "446", "452", "454", "455", "462", "464", "465", "466", "503",
    "506", "516", "523", "526", "532", "546", "565", "606", "612", "624",
    "627", "631", "632", "654", "662", "664", "703", "712", "723", "731",
    "732", "734", "743", "754",
)


# ---------------------------------------------------------------------------
# Excepciones
# ---------------------------------------------------------------------------

class IcfError(ValueError):
    """El archivo .ICF no es válido o no corresponde al IC-F420."""


class FrequencyError(ValueError):
    """Frecuencia fuera de banda, fuera de paso o no representable."""


# ---------------------------------------------------------------------------
# Banda y validación de frecuencias
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Band:
    key: str
    label: str
    low_mhz: float
    high_mhz: float

    def contains(self, hz: int) -> bool:
        mhz = hz / 1_000_000
        return self.low_mhz - 1e-9 <= mhz <= self.high_mhz + 1e-9

    @property
    def low_hz(self) -> int:
        return int(round(self.low_mhz * 1_000_000))

    @property
    def high_hz(self) -> int:
        return int(round(self.high_mhz * 1_000_000))

    def describe(self) -> str:
        return f"{self.low_mhz:.3f}-{self.high_mhz:.3f} MHz"


def get_band(key: str) -> Band:
    for k, label, lo, hi in BAND_SPLITS:
        if k == key:
            return Band(k, label, lo, hi)
    raise KeyError(f"Banda desconocida: {key}")


def all_bands() -> list[Band]:
    return [Band(*b) for b in BAND_SPLITS]


def is_valid_step(hz: int) -> bool:
    """True si la frecuencia cae en la rejilla de 5 kHz o de 6.25 kHz."""
    if hz <= 0:
        return False
    # 6.25 kHz: hz/6250 entero -> hz*4/25000 entero
    if (hz * 4) % 25_000 == 0:
        return True
    return hz % 5_000 == 0


def validate_frequency(hz: int, band: Band, what: str = "Frecuencia") -> None:
    """Valida una frecuencia RX/TX contra la banda y el paso del IC-F420-11.

    Lanza FrequencyError con un mensaje claro en español si no es válida.
    El valor 0 se interpreta como canal vacío y no se valida.
    """
    if hz == 0:
        return
    if hz < 0:
        raise FrequencyError(f"{what}: valor negativo ({hz}).")
    if hz % 1000:
        raise FrequencyError(
            f"{what}: {format_mhz(hz)} MHz no es representable. Este equipo "
            "guarda la frecuencia en múltiplos de 1 kHz (1000 Hz)."
        )
    if not is_valid_step(hz):
        raise FrequencyError(
            f"{what}: {format_mhz(hz)} MHz no cae en un paso válido "
            "(5 / 6.25 / 12.5 / 25 kHz)."
        )
    if not band.contains(hz):
        raise FrequencyError(
            f"{what}: {format_mhz(hz)} MHz está fuera del rango del IC-F420-11 "
            f"para esta banda ({band.describe()})."
        )


def format_mhz(hz: int) -> str:
    return f"{hz / 1_000_000:.4f}".rstrip("0").rstrip(".")


def parse_mhz(text: str) -> int:
    """Convierte '461.500' (MHz) a Hz enteros."""
    text = str(text).strip().replace(",", ".").replace(" ", "")
    if not text:
        return 0
    try:
        mhz = float(text)
    except ValueError as exc:
        raise FrequencyError(f"Valor de frecuencia no válido: {text!r}") from exc
    if mhz < 0:
        raise FrequencyError("La frecuencia no puede ser negativa.")
    return int(round(mhz * 1_000_000))


# ---------------------------------------------------------------------------
# BCD de frecuencia (3 bytes = 6 dígitos, unidad 1 kHz)
# ---------------------------------------------------------------------------

def bcd_to_hz(data: bytes) -> Optional[int]:
    """Decodifica 3 bytes BCD (6 dígitos) a Hz.  None si no es BCD."""
    if len(data) != 3:
        return None
    digits = []
    for b in data:
        hi, lo = b >> 4, b & 0x0F
        if hi > 9 or lo > 9:
            return None
        digits.append(f"{hi}{lo}")
    return int("".join(digits)) * 1000


def hz_to_bcd(hz: int) -> bytes:
    """Codifica Hz en 3 bytes BCD (6 dígitos, unidad 1 kHz)."""
    if hz <= 0:
        return b"\xff\x00\x00"
    if hz % 1000:
        raise FrequencyError(
            f"{format_mhz(hz)} MHz no es representable: la radio usa pasos de 1 kHz."
        )
    khz = hz // 1000
    text = f"{khz:06d}"
    if len(text) != 6:
        raise FrequencyError(f"Frecuencia fuera de rango de 6 dígitos: {hz} Hz")
    return bytes(int(text[i:i + 2], 16) for i in (0, 2, 4))


# ---------------------------------------------------------------------------
# Canal
# ---------------------------------------------------------------------------

@dataclass
class Channel:
    """Un canal del IC-F420.

    ``tail`` son los 12 bytes de ajustes del registro (potencia, ancho, tonos,
    scan...).  Se conservan tal cual porque el significado exacto de cada bit
    no está verificado; así nunca se corrompe una configuración existente.
    """

    number: int                       # 1..32
    rx_hz: int = 0
    tx_hz: int = 0
    name: str = ""
    tail: bytes = b"\x80\x08\x00\x03\x02\x30\x00\x00\x00\x81\x00\x00"
    raw_name: bytes = b""             # nombre tal cual estaba en el .ICF
    raw_record: bytes = b""           # registro tal cual estaba en el .ICF

    @property
    def bank(self) -> int:
        return (self.number - 1) // BANK_SIZE + 1

    @property
    def channel_in_bank(self) -> int:
        return (self.number - 1) % BANK_SIZE + 1

    @property
    def enabled(self) -> bool:
        return self.rx_hz > 0

    # -- atributos verificados (ver README) --------------------------------
    @property
    def power(self) -> int:
        """1=Baja1, 2=Baja2, 3=Alta (nibble bajo del byte 9)."""
        return self.tail[3] & 0x0F

    @power.setter
    def power(self, value: int) -> None:
        if value not in POWER_VALUES:
            raise ValueError(f"Potencia no válida: {value}")
        t = bytearray(self.tail)
        t[3] = (t[3] & 0xF0) | value
        self.tail = bytes(t)

    @property
    def narrow(self) -> bool:
        """True = 12.5 kHz (nibble alto del byte 12 == 8)."""
        return ((self.tail[6] >> 4) & 0x0F) == WIDTH_NARROW

    @narrow.setter
    def narrow(self, value: bool) -> None:
        t = bytearray(self.tail)
        t[6] = (t[6] & 0x0F) | ((WIDTH_NARROW if value else WIDTH_WIDE) << 4)
        self.tail = bytes(t)

    def clone(self) -> "Channel":
        return Channel(self.number, self.rx_hz, self.tx_hz, self.name,
                       self.tail, self.raw_name, self.raw_record)


def _decode_name(raw: bytes) -> str:
    raw = raw[:NAME_LEN]
    cut = raw.split(b"\x00", 1)[0]
    text = cut.decode("latin-1", "replace").rstrip()
    return "".join(ch for ch in text if 32 <= ord(ch) <= 126)


def _encode_name(name: str) -> bytes:
    raw = name.encode("latin-1", "replace")[:NAME_LEN]
    if len(raw) < NAME_LEN:
        raw = raw + b" " * (NAME_LEN - 1 - len(raw)) + b"\x00"
    return raw


# ---------------------------------------------------------------------------
# Archivo .ICF
# ---------------------------------------------------------------------------

@dataclass
class IcfFile:
    """Imagen de memoria de un IC-F420 junto con la cabecera del .ICF."""

    model: str = DEFAULT_MODEL
    comment: str = "#"
    memory: bytearray = field(default_factory=lambda: bytearray(MEM_SIZE))
    source: Optional[Path] = None
    warnings: list[str] = field(default_factory=list)

    # -- carga / guardado ---------------------------------------------------
    @classmethod
    def loads(cls, text: str, source: Optional[Path] = None) -> "IcfFile":
        lines = text.splitlines()
        if len(lines) < 3:
            raise IcfError("El archivo .ICF está vacío o incompleto.")
        model = lines[0].strip()
        if not re.fullmatch(r"[0-9A-Fa-f]{8}", model):
            raise IcfError(
                f"Primera línea del .ICF no válida: {model[:40]!r} "
                "(se esperaban 8 dígitos hexadecimales)."
            )
        comment = lines[1]
        memory = bytearray(MEM_SIZE)
        written = bytearray(MEM_SIZE)
        warnings: list[str] = []
        seen: set[int] = set()
        for lineno, line in enumerate(lines[2:], 3):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if not re.fullmatch(r"[0-9A-Fa-f]+", line) or len(line) % 2:
                raise IcfError(f"Línea {lineno}: contenido hexadecimal no válido.")
            raw = bytes.fromhex(line)
            if len(raw) < 3:
                raise IcfError(f"Línea {lineno}: demasiado corta.")
            addr = int.from_bytes(raw[0:2], "big")
            count = raw[2]
            data = raw[3:]
            if len(data) != count:
                raise IcfError(
                    f"Línea {lineno}: la longitud declarada ({count}) no coincide "
                    f"con los datos ({len(data)} bytes)."
                )
            if addr + count > MEM_SIZE:
                raise IcfError(
                    f"Línea {lineno}: dirección 0x{addr:04X}+{count} fuera de la "
                    f"memoria del IC-F420 (0x{MEM_SIZE:04X} bytes). ¿Es un .ICF de otro modelo?"
                )
            if addr in seen:
                warnings.append(f"Dirección 0x{addr:04X} repetida; prevalece la última.")
            seen.add(addr)
            memory[addr:addr + count] = data
            written[addr:addr + count] = b"\x01" * count
        if not written[0]:
            raise IcfError("El .ICF no contiene datos de memoria.")
        gaps = written.count(0)
        if gaps:
            warnings.append(
                f"{gaps} byte(s) sin datos en el .ICF; se rellenan con 0x00."
            )
        if not memory[0:2] == b"\x20\x55":
            warnings.append(
                "La cabecera de memoria no empieza por 20 55; puede no ser un "
                "archivo de la serie IC-F300/F400."
            )
        obj = cls(model=model.upper(), comment=comment, memory=memory,
                  source=source, warnings=warnings)
        return obj

    @classmethod
    def load(cls, path: str | os.PathLike) -> "IcfFile":
        p = Path(path)
        try:
            text = p.read_bytes().decode("latin-1")
        except OSError as exc:
            raise IcfError(f"No se puede leer {p}: {exc}") from exc
        return cls.loads(text, source=p)

    def dumps(self) -> str:
        out = [self.model, self.comment]
        for addr in range(0, MEM_SIZE, LINE_BYTES):
            block = bytes(self.memory[addr:addr + LINE_BYTES])
            out.append(f"{addr:04X}{len(block):02X}{block.hex().upper()}")
        return "\r\n".join(out) + "\r\n"

    def save(self, path: str | os.PathLike) -> None:
        p = Path(path)
        tmp = p.with_name(p.name + ".tmp")
        try:
            tmp.write_bytes(self.dumps().encode("latin-1"))
            os.replace(tmp, p)
        except OSError as exc:
            raise IcfError(f"No se puede guardar {p}: {exc}") from exc
        self.source = p

    # -- canales ------------------------------------------------------------
    def channel_record(self, number: int) -> bytes:
        base = CHANNEL_TABLE + (number - 1) * CHANNEL_RECORD
        return bytes(self.memory[base:base + CHANNEL_RECORD])

    def get_channel(self, number: int) -> Channel:
        if not 1 <= number <= CHANNEL_COUNT:
            raise IndexError(f"Canal fuera de rango: {number}")
        rec = self.channel_record(number)
        rx = bcd_to_hz(rec[0:3]) or 0
        tx = bcd_to_hz(rec[3:6]) or 0
        if rec[0:3] == b"\xff\x00\x00":
            rx = tx = 0
        name_off = NAME_TABLE + (number - 1) * NAME_LEN
        raw_name = bytes(self.memory[name_off:name_off + NAME_LEN])
        return Channel(
            number=number, rx_hz=rx, tx_hz=tx,
            name=_decode_name(raw_name),
            tail=rec[CHANNEL_TAIL_OFF:],
            raw_name=raw_name, raw_record=rec,
        )

    def channels(self) -> list[Channel]:
        return [self.get_channel(n) for n in range(1, CHANNEL_COUNT + 1)]

    def update_channel(self, ch: Channel, band: Optional[Band] = None) -> None:
        """Escribe un canal conservando los bytes que no hayan cambiado."""
        if not 1 <= ch.number <= CHANNEL_COUNT:
            raise IndexError(f"Canal fuera de rango: {ch.number}")
        if band is not None:
            validate_frequency(ch.rx_hz, band, f"RX canal {ch.number}")
            validate_frequency(ch.tx_hz, band, f"TX canal {ch.number}")
        elif ch.rx_hz or ch.tx_hz:
            for hz, what in ((ch.rx_hz, "RX"), (ch.tx_hz, "TX")):
                if hz and hz % 1000:
                    raise FrequencyError(
                        f"{what} canal {ch.number}: resolución no representable."
                    )
        base = CHANNEL_TABLE + (ch.number - 1) * CHANNEL_RECORD
        rec = bytes(self.memory[base:base + CHANNEL_RECORD])
        new = bytearray(rec)
        if ch.rx_hz != (bcd_to_hz(rec[0:3]) or 0) or rec[0:3] == b"\xff\x00\x00":
            new[0:3] = hz_to_bcd(ch.rx_hz)
        if ch.tx_hz != (bcd_to_hz(rec[3:6]) or 0):
            new[3:6] = hz_to_bcd(ch.tx_hz)
        tail = ch.tail[:CHANNEL_RECORD - CHANNEL_TAIL_OFF]
        if tail and tail != rec[CHANNEL_TAIL_OFF:]:
            new[CHANNEL_TAIL_OFF:] = tail
        self.memory[base:base + CHANNEL_RECORD] = new
        name_off = NAME_TABLE + (ch.number - 1) * NAME_LEN
        raw_name = bytes(self.memory[name_off:name_off + NAME_LEN])
        if ch.name != _decode_name(raw_name):
            self.memory[name_off:name_off + NAME_LEN] = _encode_name(ch.name)

    def set_channel(self, number: int, rx_hz: int, tx_hz: int, name: str = "",
                    band: Optional[Band] = None) -> Channel:
        ch = self.get_channel(number)
        ch.rx_hz, ch.tx_hz, ch.name = rx_hz, tx_hz, name
        self.update_channel(ch, band)
        return self.get_channel(number)

    def first_free_channel(self) -> Optional[int]:
        for n in range(1, CHANNEL_COUNT + 1):
            if not self.get_channel(n).enabled:
                return n
        return None

    def band_hint(self) -> Optional[Band]:
        """Banda que contiene todas las frecuencias programadas (si existe)."""
        freqs = [h for c in self.channels() for h in (c.rx_hz, c.tx_hz) if h]
        if not freqs:
            return None
        for band in all_bands():
            if all(band.contains(h) for h in freqs):
                return band
        return None


def new_icf(model: str = DEFAULT_MODEL, comment: str = "#") -> IcfFile:
    """Imagen vacía (32 canales libres) sin datos de configuración."""
    mem = bytearray(MEM_SIZE)
    mem[0:4] = bytes.fromhex(model)
    for i in range(CHANNEL_COUNT):
        base = CHANNEL_TABLE + i * CHANNEL_RECORD
        mem[base:base + CHANNEL_RECORD] = EMPTY_RECORD
        name = NAME_TABLE + i * NAME_LEN
        mem[name:name + NAME_LEN] = b" " * (NAME_LEN - 1) + b"\x00"
    return IcfFile(model=model, comment=comment, memory=mem)


# ---------------------------------------------------------------------------
# CSV
# ---------------------------------------------------------------------------

CSV_COLUMNS = ("channel", "bank", "name", "rx_mhz", "tx_mhz", "power",
               "wide", "settings_hex")


def export_csv(icf: IcfFile, path: str | os.PathLike,
               only_enabled: bool = True) -> int:
    rows = 0
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(CSV_COLUMNS)
        for ch in icf.channels():
            if only_enabled and not ch.enabled:
                continue
            writer.writerow([
                ch.number, ch.bank, ch.name,
                f"{ch.rx_hz / 1e6:.4f}" if ch.rx_hz else "",
                f"{ch.tx_hz / 1e6:.4f}" if ch.tx_hz else "",
                POWER_VALUES.get(ch.power, ""),
                "si" if ch.narrow else "no",
                ch.tail.hex().upper(),
            ])
            rows += 1
    return rows


def import_csv(icf: IcfFile, path: str | os.PathLike, band: Band,
               replace: bool = True) -> int:
    """Importa canales de un CSV validando banda y pasos. Devuelve cuántos."""
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        if not reader.fieldnames or "rx_mhz" not in reader.fieldnames:
            raise IcfError(
                "El CSV no tiene la columna 'rx_mhz'. Columnas esperadas: "
                + ", ".join(CSV_COLUMNS)
            )
        rows = list(reader)
    if replace:
        for n in range(1, CHANNEL_COUNT + 1):
            cur = icf.get_channel(n)
            cur.rx_hz = cur.tx_hz = 0
            cur.name = ""
            icf.update_channel(cur)
    count = 0
    for idx, row in enumerate(rows):
        try:
            number = int(row.get("channel") or 0)
        except ValueError:
            number = 0
        if not 1 <= number <= CHANNEL_COUNT:
            free = icf.first_free_channel()
            if free is None:
                raise IcfError(
                    f"Fila {idx + 2}: no hay canales libres para importar más filas."
                )
            number = free
        rx = parse_mhz(row.get("rx_mhz") or "")
        if not rx:
            continue
        tx = parse_mhz(row.get("tx_mhz") or "") or rx
        validate_frequency(rx, band, f"RX fila {idx + 2}")
        validate_frequency(tx, band, f"TX fila {idx + 2}")
        name = (row.get("name") or "").strip()[:NAME_LEN]
        ch = icf.get_channel(number)
        ch.rx_hz, ch.tx_hz, ch.name = rx, tx, name
        power = (row.get("power") or "").strip()
        if power in POWER_BY_LABEL:
            ch.power = POWER_BY_LABEL[power]
        wide = (row.get("wide") or "").strip().lower()
        if wide in ("si", "sí", "yes", "1", "true"):
            ch.narrow = False
        elif wide in ("no", "narrow", "estrecho", "0", "false"):
            ch.narrow = True
        settings = (row.get("settings_hex") or "").strip()
        if settings:
            try:
                raw = bytes.fromhex(settings)
            except ValueError:
                raw = b""
            if len(raw) == CHANNEL_RECORD - CHANNEL_TAIL_OFF:
                ch.tail = raw
        icf.update_channel(ch, band)
        count += 1
    return count


# ---------------------------------------------------------------------------
# Protocolo serie (ICF clone mode)
# ---------------------------------------------------------------------------

ICF_PC = 0xEE
ICF_RADIO = 0xEF
CMD_ID = 0xE0
CMD_MODEL = 0xE1
CMD_CLONE_OUT = 0xE2
CMD_CLONE_IN = 0xE3
CMD_DATA = 0xE4
CMD_CLONE_END = 0xE5
CMD_CLONE_OK = 0xE6

BAUD = 9600
BYTE_DELAY = 0.0013          # ~1.3 ms entre bytes, como CS-F300
MAX_DUMP_BYTES = 1024 * 1024


def frame_checksum(data: bytes) -> int:
    """Checksum Icom: complemento a dos de la suma de los bytes."""
    return ((sum(data) ^ 0xFFFF) + 1) & 0xFF


def build_frame(cmd: int, payload: bytes = b"") -> bytes:
    return bytes([0xFE, 0xFE, ICF_PC, ICF_RADIO, cmd]) + payload + bytes([0xFD])


def build_data_frame(address: int, data: bytes) -> bytes:
    """Trama E4: dirección(2) + longitud(1) + datos + checksum."""
    body = address.to_bytes(2, "big") + bytes([len(data)]) + data
    return build_frame(CMD_DATA, body + bytes([frame_checksum(body)]))


def parse_data_frame(frame: bytes) -> tuple[int, bytes, bool]:
    """Devuelve (dirección, datos, checksum_ok) de una trama E4."""
    if len(frame) < 9 or frame[4] != CMD_DATA or frame[-1] != 0xFD:
        raise IcfError("La trama no es una trama de datos E4 válida.")
    body = frame[5:-1]
    addr = int.from_bytes(body[0:2], "big")
    length = body[2]
    data = body[3:3 + length]
    if len(data) != length or len(body) != 3 + length + 1:
        raise IcfError("Longitud inconsistente en la trama E4.")
    checksum = body[3 + length]
    return addr, data, checksum == frame_checksum(body[:3 + length])


def split_frames(buf: bytearray) -> tuple[list[bytes], bytes]:
    """Extrae tramas FE FE ... FD de un búfer (igual que la sonda)."""
    frames: list[bytes] = []
    garbage = bytearray()
    while True:
        idx = buf.find(b"\xfe\xfe")
        if idx < 0:
            if len(buf) > 1:
                garbage += buf[:-1]
                del buf[:-1]
            break
        if idx > 0:
            dropped = bytes(buf[:idx])
            del buf[:idx]
            if dropped.strip(b"\xfe"):
                garbage += dropped
        run = 0
        while run < len(buf) and buf[run] == 0xFE:
            run += 1
        if run == len(buf):
            if len(buf) > 2:
                del buf[:-2]
            break
        if run > 2:
            del buf[:run - 2]
        end = buf.find(b"\xfd", 2)
        if end < 0:
            if len(buf) > 8192:
                garbage += bytes(buf)
                buf.clear()
            break
        frames.append(bytes(buf[:end + 1]))
        del buf[:end + 1]
    return frames, bytes(garbage)


def is_icf_frame(frame: bytes) -> bool:
    return (len(frame) >= 6 and frame[:2] == b"\xfe\xfe" and frame[-1] == 0xFD
            and frame[2:4] in (bytes([ICF_PC, ICF_RADIO]),
                              bytes([ICF_RADIO, ICF_PC])))


def discover_ports() -> list[str]:
    """Puertos serie presentes en /dev."""
    import glob
    found: list[str] = []
    for pattern in ("/dev/ttyUSB*", "/dev/ttyACM*", "/dev/ttyS*", "/dev/ttyAMA*"):
        found.extend(sorted(glob.glob(pattern)))
    real = []
    seen = set()
    for p in found:
        try:
            r = os.path.realpath(p)
            if r not in seen and os.path.exists(p):
                seen.add(r)
                real.append(p)
        except OSError:
            continue
    if "/dev/ttyS0" in real:
        real.remove("/dev/ttyS0")
        real.insert(0, "/dev/ttyS0")
    return real


class RadioLink:
    """Puerto serie 9600 8N1 con descarte del eco local (cable de 1 hilo)."""

    def __init__(self, port: str, timeout: float = 1.0,
                 log: Optional[Callable[[str], None]] = None):
        try:
            import serial  # pyserial
        except ImportError as exc:
            raise IcfError(
                "pyserial no está instalado. Instala con: pip install pyserial"
            ) from exc
        self._serial = serial
        self.port = port
        self.timeout = timeout
        self.log = log or (lambda msg: None)
        self.echo_known: Optional[bool] = None
        self.ser = serial.Serial(
            port=port, baudrate=BAUD,
            bytesize=serial.EIGHTBITS, parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE, timeout=timeout,
            write_timeout=2.0, xonxoff=False, rtscts=False, dsrdtr=False,
        )
        self.ser.reset_input_buffer()
        self.ser.reset_output_buffer()
        time.sleep(0.05)
        self.ser.reset_input_buffer()
        self.log(f"Puerto abierto: {port} @ 9600 8N1 (sin control de flujo)")

    # -- ciclo de vida ------------------------------------------------------
    def close(self) -> None:
        try:
            if self.ser and self.ser.is_open:
                self.ser.close()
        except Exception:
            pass

    def __enter__(self) -> "RadioLink":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # -- despertar / apagar (idéntico a la sonda) ---------------------------
    def wakeup(self) -> None:
        s = self.ser
        s.dtr = False
        s.rts = False
        time.sleep(0.02)
        for _ in range(5):
            s.dtr = True
            s.rts = False
        s.rts = True
        time.sleep(0.023)
        _ = s.read(s.in_waiting or 0)
        s.rts = False
        s.dtr = False
        for _ in range(5):
            s.dtr = True
            s.rts = False
        s.rts = True
        time.sleep(0.090)
        _ = s.read(s.in_waiting or 0)

    def shutdown(self) -> None:
        try:
            self.ser.rts = False
            self.ser.dtr = False
        except Exception:
            pass

    # -- envío / recepción --------------------------------------------------
    def send(self, frame: bytes, byte_delay: float = BYTE_DELAY,
             label: str = "") -> bytes:
        """Envía una trama y descarta el eco local. Devuelve el resto leído."""
        if label:
            self.log(f"TX {label}: {frame.hex(' ').upper()}")
        self.ser.reset_input_buffer()
        for b in frame:
            self.ser.write(bytes([b]))
            if byte_delay:
                time.sleep(byte_delay)
        self.ser.flush()
        got = bytearray()
        while len(got) < len(frame):
            chunk = self.ser.read(len(frame) - len(got))
            if not chunk:
                break
            got += chunk
        remainder = b""
        if got:
            raw = bytes(got)
            if raw[:len(frame)] == frame:
                remainder = raw[len(frame):]
                if self.echo_known is not True:
                    self.log("Eco local detectado (TX/RX puenteados): se descarta.")
                self.echo_known = True
            elif len(raw) < len(frame) and frame.startswith(raw):
                self.echo_known = True
            else:
                remainder = raw
                if self.echo_known is None:
                    self.log("Cable sin eco local detectado.")
                self.echo_known = False
        return remainder

    def read_frames(self, first: bytes = b"", first_timeout: float = 1.0,
                    quiet_timeout: float = 0.25,
                    max_bytes: int = MAX_DUMP_BYTES,
                    stop_on: Optional[Callable[[bytes], bool]] = None,
                    progress: Optional[Callable[[int, str], None]] = None,
                    ) -> tuple[list[bytes], bytes]:
        buf = bytearray(first)
        frames: list[bytes] = []
        total = len(first)
        last_data = time.monotonic()
        while True:
            extracted, garbage = split_frames(buf)
            if garbage:
                self.log(f"RX sin trama: {garbage.hex(' ').upper()}")
            for fr in extracted:
                if is_icf_frame(fr) and fr[2] == ICF_PC and fr[3] == ICF_RADIO:
                    continue  # eco
                frames.append(fr)
                self.log(f"RX: {fr.hex(' ').upper()}")
                if progress:
                    progress(total, f"{len(frames)} tramas recibidas")
                if stop_on and stop_on(fr):
                    return frames, bytes(buf)
            if total >= max_bytes:
                self.log(f"Límite de lectura alcanzado ({max_bytes} bytes).")
                break
            in_waiting = self.ser.in_waiting
            if in_waiting:
                chunk = self.ser.read(in_waiting)
                if chunk:
                    buf += chunk
                    total += len(chunk)
                    last_data = time.monotonic()
                    continue
            wait_for = quiet_timeout if (frames or total > 0) else first_timeout
            remaining = wait_for - (time.monotonic() - last_data)
            if remaining <= 0:
                break
            self.ser.timeout = max(0.02, min(0.5, remaining))
            try:
                chunk = self.ser.read(1)
            finally:
                self.ser.timeout = self.timeout
            if chunk:
                buf += chunk
                total += len(chunk)
                last_data = time.monotonic()
                continue
            if time.monotonic() - last_data >= wait_for - 0.01:
                break
        return frames, bytes(buf)


def _model_payload(model: bytes) -> bytes:
    return model[:4].ljust(4, b"\x00")


def read_from_radio(port: str,
                    progress: Optional[Callable[[int, str], None]] = None,
                    log: Optional[Callable[[str], None]] = None,
                    timeout: float = 1.0) -> tuple[bytes, bytes]:
    """Lee la memoria de la radio. Devuelve (modelo_4B, imagen_de_memoria).

    Secuencia: despertar DTR/RTS + 22 FE + E0 (ID) -> E1 (modelo);
    22 FE + E2 (clone out) -> tramas E4 con los datos -> E5 (fin).
    """
    log = log or (lambda m: None)
    progress = progress or (lambda p, m: None)
    with RadioLink(port, timeout=timeout, log=log) as link:
        link.wakeup()
        try:
            id_frame = b"\xfe" * 20 + build_frame(CMD_ID, b"\x20\x55\x00\x00")
            rem = link.send(id_frame, label="ID E0")
            frames, _ = link.read_frames(first=rem, first_timeout=timeout,
                                         quiet_timeout=0.3)
            model = b""
            for fr in frames:
                if (is_icf_frame(fr) and fr[2] == ICF_RADIO
                        and fr[3] == ICF_PC and fr[4] == CMD_MODEL):
                    model = fr[5:-1][:4]
                    break
            if not model:
                raise IcfError(
                    "La radio no respondió a la identificación (E1). Comprueba "
                    "que está encendida, el cable y el puerto."
                )
            log(f"Modelo identificado: {model.hex(' ').upper()}")
            progress(5, "Radio identificada")
            out_frame = b"\xfe" * 20 + build_frame(CMD_CLONE_OUT,
                                                 _model_payload(model))
            rem = link.send(out_frame, label="Clone out E2")
        finally:
            link.shutdown()

        def is_end(fr: bytes) -> bool:
            return is_icf_frame(fr) and fr[2] == ICF_RADIO and fr[4] == CMD_CLONE_END

        frames, _ = link.read_frames(
            first=rem, first_timeout=2.0, quiet_timeout=3.0,
            stop_on=is_end, progress=lambda n, m: progress(
                5 + min(90, n * 90 // MEM_SIZE), m),
        )
        segments: dict[int, bytes] = {}
        end_seen = False
        for fr in frames:
            if not is_icf_frame(fr) or fr[2] != ICF_RADIO:
                continue
            if fr[4] == CMD_CLONE_END:
                end_seen = True
                continue
            if fr[4] != CMD_DATA:
                continue
            addr, data, ok = parse_data_frame(fr)
            if not ok:
                log(f"AVISO: checksum incorrecto en 0x{addr:04X}")
            segments[addr] = data
        if not segments:
            raise IcfError("La radio no envió datos de memoria (E4).")
        end = max(a + len(d) for a, d in segments.items())
        if end > MAX_DUMP_BYTES:
            raise IcfError(f"Tamaño de memoria inesperado: {end} bytes.")
        image = bytearray(end)
        for addr, data in segments.items():
            image[addr:addr + len(data)] = data
        if not end_seen:
            log("AVISO: no se recibió la trama de fin de volcado (E5).")
        progress(100, "Lectura completada")
        return model, bytes(image)


def build_write_plan(model: bytes, memory: bytes,
                     block_size: int = LINE_BYTES) -> list[bytes]:
    """Construye las tramas de escritura sin enviarlas (para pruebas)."""
    plan = [b"\xfe" * 20 + build_frame(CMD_CLONE_IN, _model_payload(model))]
    for addr in range(0, len(memory), block_size):
        block = memory[addr:addr + block_size]
        plan.append(build_data_frame(addr, block))
    plan.append(build_frame(CMD_CLONE_END))
    return plan


def write_to_radio(port: str, model: bytes, memory: bytes,
                   progress: Optional[Callable[[int, str], None]] = None,
                   log: Optional[Callable[[str], None]] = None,
                   timeout: float = 1.0,
                   dry_run: bool = False) -> bool:
    """Escribe la memoria en la radio (E3 + E4 + E5, espera E6).

    ADVERTENCIA: esta ruta no se ha podido probar contra un equipo real en este
    entorno; el protocolo de escritura sigue la misma estructura documentada
    que la lectura (clone-in E3, bloques E4 con checksum, fin E5, acuse E6).
    """
    log = log or (lambda m: None)
    progress = progress or (lambda p, m: None)
    plan = build_write_plan(model, memory)
    if dry_run:
        log(f"Simulación: {len(plan)} tramas preparadas, no se envía nada.")
        return True
    with RadioLink(port, timeout=timeout, log=log) as link:
        link.wakeup()
        try:
            rem = link.send(plan[0], label="Clone in E3")
            frames, _ = link.read_frames(first=rem, first_timeout=timeout,
                                         quiet_timeout=0.3)
            if not any(is_icf_frame(f) and f[2] == ICF_RADIO for f in frames):
                log("AVISO: la radio no acusó E3; se continúa a petición del usuario.")
            total = len(plan) - 2
            for idx, frame in enumerate(plan[1:-1], 1):
                link.send(frame, byte_delay=0.0)
                progress(idx * 100 // max(1, total),
                         f"Escribiendo bloque {idx}/{total}")
            rem = link.send(plan[-1], label="Fin E5")
            frames, _ = link.read_frames(first=rem, first_timeout=2.0,
                                         quiet_timeout=0.5)
            ok = any(is_icf_frame(f) and f[4] == CMD_CLONE_OK for f in frames)
            if ok:
                log("La radio confirmó la escritura (E6).")
            else:
                log("No se recibió confirmación E6 de la radio.")
            progress(100, "Escritura finalizada")
            return ok
        finally:
            link.shutdown()


# ---------------------------------------------------------------------------
# CLI de diagnóstico (Paso 1: tabla decodificada)
# ---------------------------------------------------------------------------

def describe_file(icf: IcfFile) -> str:
    out = []
    out.append(f"Archivo : {icf.source or '(memoria)'}")
    out.append(f"Modelo  : {icf.model}    Comentario: {icf.comment.strip()!r}")
    hint = icf.band_hint()
    out.append(f"Banda detectada por frecuencias: "
               f"{hint.label if hint else 'ninguna / vacía'}")
    for w in icf.warnings:
        out.append(f"AVISO: {w}")
    out.append("")
    out.append(f"{'CH':>3} {'BANCO':>5} {'NOMBRE':<8} {'RX (MHz)':>10} "
               f"{'TX (MHz)':>10} {'POTENCIA':<9} {'ANCHO':<18} AJUSTES (12 B)")
    out.append("-" * 100)
    for ch in icf.channels():
        if not ch.enabled:
            continue
        out.append(
            f"{ch.number:>3} {ch.bank:>5} {ch.name[:8]:<8} "
            f"{format_mhz(ch.rx_hz):>10} {format_mhz(ch.tx_hz):>10} "
            f"{POWER_VALUES.get(ch.power, '?'):<9} "
            f"{WIDTH_VALUES.get(WIDTH_NARROW if ch.narrow else WIDTH_WIDE, '?'):<18} "
            f"{ch.tail.hex(' ').upper()}"
        )
    out.append("")
    out.append("Cabecera de memoria (0x0000-0x001F):")
    for off in range(0, 0x20, 16):
        out.append(f"  {off:04X}: {bytes(icf.memory[off:off + 16]).hex(' ').upper()}")
    return "\n".join(out)


def main(argv: Optional[list[str]] = None) -> int:
    import sys
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        print(__doc__)
        return 0 if args else 1
    path = args[0]
    icf = IcfFile.load(path)
    print(describe_file(icf))
    if len(args) > 1 and args[1] == "--csv":
        out = str(Path(path).with_suffix(".csv"))
        n = export_csv(icf, out)
        print(f"\nExportados {n} canales a {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
