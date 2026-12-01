"""What each GPIO of the supported chips can do and what to watch out for.

Sources: the Espressif datasheets and technical reference manuals (ESP32, ESP32-S2,
ESP32-S3, ESP32-C3: "Pin Overview", "Strapping Pins", "ADC", "Touch Sensor", "DAC",
"RTC GPIO") and the RP2040 / Raspberry Pi Pico (W) datasheets. Board-level facts (the
on-board LED, PSRAM on a module) are marked as such in the notes.

Severities: ``error`` — using the pin this way does not work or crashes the board;
``warning`` — it works only under conditions that often bite (boot, REPL, PSRAM, WiFi);
``info`` — worth knowing (strapping pin, JTAG), never a diagnostic by itself.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

type Severity = Literal["error", "warning", "info"]


@dataclass(frozen=True)
class Note:
    severity: Severity
    text: str
    tag: str  # short badge for the pinout pane: "flash", "strap", "uart0" …


@dataclass(frozen=True)
class PinInfo:
    gpio: int
    adc: str | None = None  # "ADC1_CH4"
    touch: str | None = None  # "T9"
    dac: str | None = None  # "DAC1"
    rtc: bool = False  # an RTC GPIO: wakes from deep sleep, keeps its state there
    input_only: bool = False
    no_pull: bool = False  # no internal pull-up / pull-down
    notes: tuple[Note, ...] = ()

    @property
    def adc2(self) -> bool:
        return bool(self.adc and self.adc.startswith("ADC2"))

    def worst(self) -> Severity | None:
        order = {"error": 0, "warning": 1, "info": 2}
        return min((n.severity for n in self.notes), key=order.__getitem__, default=None)


@dataclass(frozen=True)
class Board:
    id: str
    name: str
    chip: str
    pins: dict[int, PinInfo]
    # Pin("LED") and other names MicroPython accepts on this board (None: not a GPIO)
    named: dict[str, int | None] = field(default_factory=dict)
    adc2_needs_wifi_off: bool = False
    adc_channels: dict[int, int] = field(default_factory=dict)  # rp2: ADC(n) → GPIO
    adc_internal: dict[int, str] = field(default_factory=dict)  # rp2: ADC(4) → "temperature"
    esptool_chip: str | None = None  # None: not flashed with esptool (UF2 instead)
    firmware_offset: int = 0

    def pin(self, gpio: int) -> PinInfo | None:
        return self.pins.get(gpio)


def _note(severity: Severity, tag: str, text: str) -> Note:
    return Note(severity, text, tag)


def _pins(numbers: list[int], **extra: Mapping[int, Any]) -> dict[int, PinInfo]:
    """Build the pin table from per-attribute maps: ``adc={32: "ADC1_CH4"}`` …"""
    out: dict[int, PinInfo] = {}
    for n in numbers:
        kwargs: dict = {}
        notes: list[Note] = []
        for key, table in extra.items():
            if n not in table:
                continue
            if key == "notes":
                notes.extend(table[n])
            else:
                kwargs[key] = table[n]
        out[n] = PinInfo(n, notes=tuple(notes), **kwargs)
    return out


def _add(notes: dict[int, list[Note]], gpios: list[int] | range, note: Note) -> None:
    for g in gpios:
        notes.setdefault(g, []).append(note)


# -- ESP32 (classic: WROOM / WROVER modules, DevKitC, most "ESP32 dev boards") -----------------
def _esp32() -> Board:
    numbers = [*range(0, 20), 21, 22, 23, 25, 26, 27, *range(32, 40)]
    adc = {
        36: "ADC1_CH0", 37: "ADC1_CH1", 38: "ADC1_CH2", 39: "ADC1_CH3", 32: "ADC1_CH4",
        33: "ADC1_CH5", 34: "ADC1_CH6", 35: "ADC1_CH7",
        4: "ADC2_CH0", 0: "ADC2_CH1", 2: "ADC2_CH2", 15: "ADC2_CH3", 13: "ADC2_CH4",
        12: "ADC2_CH5", 14: "ADC2_CH6", 27: "ADC2_CH7", 25: "ADC2_CH8", 26: "ADC2_CH9",
    }  # fmt: skip
    touch = {4: "T0", 0: "T1", 2: "T2", 15: "T3", 13: "T4", 12: "T5", 14: "T6", 27: "T7",
             33: "T8", 32: "T9"}  # fmt: skip
    rtc = {g: True for g in [0, 2, 4, 12, 13, 14, 15, 25, 26, 27, *range(32, 40)]}
    only_in = {g: True for g in range(34, 40)}
    notes: dict[int, list[Note]] = {}
    _add(notes, range(6, 12), _note("error", "flash",
         "Connected to the module's SPI flash: using it crashes the board."))  # fmt: skip
    _add(notes, [0], _note("info", "strap",
         "Strapping pin: low at reset enters the bootloader (the BOOT button)."))  # fmt: skip
    _add(notes, [2], _note("info", "strap",
         "Strapping pin: must be low or floating at reset to enter the bootloader. "
         "The on-board LED of many DevKit boards."))  # fmt: skip
    _add(notes, [5], _note("info", "strap", "Strapping pin (SDIO timing): high at reset."))
    _add(notes, [12], _note("warning", "strap",
         "Strapping pin MTDI: high at reset selects 1.8 V flash and the board does not boot "
         "(an external pull-up or a connected part that pulls it high)."))  # fmt: skip
    _add(notes, [15], _note("info", "strap",
         "Strapping pin MTDO: low at reset silences the boot log."))  # fmt: skip
    _add(notes, [1], _note("warning", "uart0",
         "UART0 TX: the REPL and the boot log; using it cuts the editor's REPL."))  # fmt: skip
    _add(notes, [3], _note("warning", "uart0",
         "UART0 RX: the REPL; using it cuts the editor's REPL."))  # fmt: skip
    _add(notes, [16, 17], _note("warning", "psram",
         "Used by the PSRAM on WROVER modules (and boards with \"SPIRAM\" firmware)."))  # fmt: skip
    _add(notes, [12, 13, 14, 15], _note("info", "jtag", "JTAG (MTDI, MTCK, MTMS, MTDO)."))
    _add(notes, range(34, 40), _note("info", "in",
         "Input only, no internal pull-up or pull-down."))  # fmt: skip
    _add(notes, [37, 38], _note("info", "nc",
         "Not on the pin header of most modules (SENSOR_CAPP / CAPN)."))  # fmt: skip
    return Board(
        "esp32", "ESP32 (WROOM / WROVER, DevKitC)", "ESP32",
        _pins(numbers, adc=adc, touch=touch, dac={25: "DAC1", 26: "DAC2"}, rtc=rtc,
              input_only=only_in, no_pull=only_in, notes=notes),
        named={}, adc2_needs_wifi_off=True, esptool_chip="esp32", firmware_offset=0x1000,
    )  # fmt: skip


# -- ESP32-S2 ---------------------------------------------------------------------------------
def _esp32s2() -> Board:
    numbers = [*range(0, 22), *range(26, 47)]
    adc = {g: f"ADC1_CH{g - 1}" for g in range(1, 11)} | {
        g: f"ADC2_CH{g - 11}" for g in range(11, 21)
    }
    touch = {g: f"T{g}" for g in range(1, 15)}
    rtc = {g: True for g in range(0, 22)}
    notes: dict[int, list[Note]] = {}
    _add(notes, range(26, 33), _note("error", "flash",
         "Connected to the SPI flash / PSRAM: using it crashes the board."))  # fmt: skip
    _add(notes, [0], _note("info", "strap", "Strapping pin: low at reset enters the bootloader."))
    _add(notes, [45], _note("warning", "strap",
         "Strapping pin VDD_SPI: high at reset selects 1.8 V flash."))  # fmt: skip
    _add(notes, [46], _note("info", "strap", "Strapping pin (boot mode), input only."))
    _add(notes, [19, 20], _note("warning", "usb",
         "Native USB (D- / D+): the REPL of boards that use it; using it cuts it."))  # fmt: skip
    _add(notes, [43], _note("warning", "uart0", "UART0 TX: the boot log and a UART REPL."))
    _add(notes, [44], _note("warning", "uart0", "UART0 RX: a UART REPL."))
    _add(notes, range(39, 43), _note("info", "jtag", "JTAG (MTCK, MTDO, MTDI, MTMS)."))
    return Board(
        "esp32s2", "ESP32-S2 (Saola, S2 Mini)", "ESP32-S2",
        _pins(numbers, adc=adc, touch=touch, dac={17: "DAC1", 18: "DAC2"}, rtc=rtc,
              input_only={46: True}, notes=notes),
        adc2_needs_wifi_off=True, esptool_chip="esp32s2", firmware_offset=0x1000,
    )  # fmt: skip


# -- ESP32-S3 ---------------------------------------------------------------------------------
def _esp32s3() -> Board:
    numbers = [*range(0, 22), *range(26, 49)]
    adc = {g: f"ADC1_CH{g - 1}" for g in range(1, 11)} | {
        g: f"ADC2_CH{g - 11}" for g in range(11, 21)
    }
    touch = {g: f"T{g}" for g in range(1, 15)}
    rtc = {g: True for g in range(0, 22)}
    notes: dict[int, list[Note]] = {}
    _add(notes, range(26, 33), _note("error", "flash",
         "Connected to the SPI flash / PSRAM: using it crashes the board."))  # fmt: skip
    _add(notes, range(33, 38), _note("warning", "psram",
         "Used by octal PSRAM / flash on N…R8 modules (e.g. ESP32-S3-WROOM-1-N16R8)."))  # fmt: skip
    _add(notes, [0], _note("info", "strap", "Strapping pin: low at reset enters the bootloader."))
    _add(notes, [3], _note("info", "strap", "Strapping pin (JTAG source)."))
    _add(notes, [45], _note("warning", "strap",
         "Strapping pin VDD_SPI: high at reset selects 1.8 V flash."))  # fmt: skip
    _add(notes, [46], _note("info", "strap", "Strapping pin (boot mode / ROM log)."))
    _add(notes, [19, 20], _note("warning", "usb",
         "Native USB (D- / D+): the REPL of boards that use it; using it cuts it."))  # fmt: skip
    _add(notes, [43], _note("warning", "uart0", "UART0 TX: the boot log and a UART REPL."))
    _add(notes, [44], _note("warning", "uart0", "UART0 RX: a UART REPL."))
    _add(notes, range(39, 43), _note("info", "jtag", "JTAG (MTCK, MTDO, MTDI, MTMS)."))
    _add(notes, [48], _note("info", "led", "The RGB LED (WS2812) of the DevKitC-1 v1.1."))
    return Board(
        "esp32s3", "ESP32-S3 (DevKitC-1, WROOM-1)", "ESP32-S3",
        _pins(numbers, adc=adc, touch=touch, rtc=rtc, notes=notes),
        adc2_needs_wifi_off=True, esptool_chip="esp32s3", firmware_offset=0x0,
    )  # fmt: skip


# -- ESP32-C3 ---------------------------------------------------------------------------------
def _esp32c3() -> Board:
    numbers = list(range(0, 22))
    adc = {g: f"ADC1_CH{g}" for g in range(0, 5)} | {5: "ADC2_CH0"}
    rtc = {g: True for g in range(0, 6)}
    notes: dict[int, list[Note]] = {}
    _add(notes, range(12, 18), _note("error", "flash",
         "Connected to the SPI flash: using it crashes the board."))  # fmt: skip
    _add(notes, [2], _note("info", "strap", "Strapping pin: must be high at reset to boot."))
    _add(notes, [8], _note("warning", "strap",
         "Strapping pin: must be high at reset to enter the bootloader; the RGB LED of "
         "the DevKitM-1 and the blue LED of many C3 boards."))  # fmt: skip
    _add(notes, [9], _note("info", "strap",
         "Strapping pin: low at reset enters the bootloader (the BOOT button)."))  # fmt: skip
    _add(notes, [18, 19], _note("warning", "usb",
         "USB Serial/JTAG (D- / D+): the REPL of boards without a USB-UART chip."))  # fmt: skip
    _add(notes, [20], _note("warning", "uart0", "UART0 RX: a UART REPL."))
    _add(notes, [21], _note("warning", "uart0", "UART0 TX: the boot log and a UART REPL."))
    _add(notes, [5], _note("warning", "adc2",
         "ADC2 on the C3 gives wrong readings (Espressif: do not use it)."))  # fmt: skip
    _add(notes, range(4, 8), _note("info", "jtag", "JTAG (MTMS, MTDI, MTCK, MTDO)."))
    return Board(
        "esp32c3", "ESP32-C3 (DevKitM-1, C3 Mini)", "ESP32-C3",
        _pins(numbers, adc=adc, rtc=rtc, notes=notes),
        adc2_needs_wifi_off=True, esptool_chip="esp32c3", firmware_offset=0x0,
    )  # fmt: skip


# -- RP2040: Raspberry Pi Pico / Pico W -------------------------------------------------------
def _rp2040(wireless: bool) -> Board:
    numbers = list(range(0, 30))
    adc = {26: "ADC0", 27: "ADC1", 28: "ADC2", 29: "ADC3"}
    notes: dict[int, list[Note]] = {}
    if wireless:
        _add(notes, [23, 24, 25, 29], _note("error", "wifi",
             "Used by the CYW43 wireless chip on the Pico W (not on the header); "
             "the LED is Pin(\"LED\")."))  # fmt: skip
    else:
        _add(notes, [23], _note("warning", "power",
             "Pico: the regulator's power-save mode (not on the header)."))  # fmt: skip
        _add(notes, [24], _note("warning", "power", "Pico: VBUS sense (not on the header)."))
        _add(notes, [25], _note("info", "led", 'Pico: the on-board LED (also Pin("LED")).'))
        _add(notes, [29], _note("warning", "power",
             "Pico: VSYS / 3 through a divider, for ADC(3) (not on the header)."))  # fmt: skip
    return Board(
        "rp2040w" if wireless else "rp2040",
        "Raspberry Pi Pico W (RP2040)" if wireless else "Raspberry Pi Pico (RP2040)",
        "RP2040",
        _pins(numbers, adc=adc, notes=notes),
        named={"LED": None if wireless else 25},
        adc_channels={0: 26, 1: 27, 2: 28, 3: 29},
        adc_internal={4: "the internal temperature sensor"},
    )


BOARDS: dict[str, Board] = {
    b.id: b for b in (_esp32(), _esp32s2(), _esp32s3(), _esp32c3(), _rp2040(False), _rp2040(True))
}
ALIASES = {
    "esp32": "esp32", "esp32s2": "esp32s2", "esp32-s2": "esp32s2", "s2": "esp32s2",
    "esp32s3": "esp32s3", "esp32-s3": "esp32s3", "s3": "esp32s3", "esp32c3": "esp32c3",
    "esp32-c3": "esp32c3", "c3": "esp32c3", "rp2040": "rp2040", "rp2": "rp2040",
    "pico": "rp2040", "rp2040w": "rp2040w", "picow": "rp2040w", "pico_w": "rp2040w",
    "pico-w": "rp2040w",
}  # fmt: skip
DEFAULT_BOARD = "esp32"


def board(name: str | None) -> Board | None:
    if not name:
        return None
    key = ALIASES.get(name.strip().lower().replace(" ", ""))
    return BOARDS.get(key) if key else None
