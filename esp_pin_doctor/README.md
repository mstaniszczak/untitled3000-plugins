# ESP Pin Doctor (`esp_pin_doctor`)

Checks how MicroPython code uses the pins of an **ESP32**, **ESP32-S2 / S3 / C3** or
**Raspberry Pi Pico (W)**, and flashes MicroPython onto the board. It pairs with the editor's
own MicroPython support (REPL, run, sync): that one talks to the board, this one knows its
pins.

Needs Untitled 3000 **0.5.0** or later (plugin API 1.3).

## What it does

- **Diagnostics as you type** in MicroPython files (files that import `machine`):

  | | Example | Why |
  |---|---|---|
  | error | `Pin(6)` on an ESP32 | GPIO 6–11 are wired to the SPI flash: the board crashes |
  | error | `Pin(34, Pin.OUT)`, `PWM(Pin(36))` | GPIO 34–39 are input only |
  | error | `ADC(Pin(5))`, `TouchPad(Pin(5))`, `DAC(Pin(27))` | the pin has no ADC / touch / DAC (the message lists the pins that do) |
  | error | `Pin(24)` on an ESP32, `Pin(25)` on a Pico W | no such GPIO / the wireless chip's pin |
  | warning | `Pin(12)` on an ESP32 | strapping pin MTDI: pulled high at reset, the board does not boot |
  | warning | `UART(0, tx=1)`, `Pin(19)` on an S3 | the REPL's UART0 / native USB pins |
  | warning | `ADC(Pin(4))` in a file that imports `network` | ADC2 cannot read while WiFi is on |
  | warning | `Pin(35, Pin.IN, Pin.PULL_UP)` | no internal pull: add a resistor |
  | warning | `I2C(scl=22)` and `UART(tx=22)` | one pin, two peripherals |

  A pin is a number, a module-level constant (`LED = 2`), a name the board knows
  (`Pin("LED")`) or a nested `Pin(…)`, in `Pin`, `Signal`, `ADC`, `TouchPad`, `DAC`, `PWM`,
  `I2C` / `SoftI2C`, `SPI` / `SoftSPI`, `UART`, `I2S`, `NeoPixel`, `OneWire` and
  `DHT11` / `DHT22`. Pins computed at run time are skipped. A file that does not parse
  while you type keeps its last diagnostics.
- **Hover** on a pin: its functions (ADC channel, touch, DAC, RTC / deep-sleep wake, input
  only, no pulls), its notes and the other lines that use it.
- **Pinout pane** (**ESP Pin Doctor: Toggle Pinout Pane**): every GPIO of the board with its
  functions and badges (`flash`, `strap`, `uart0`, `usb`, `psram`, `jtag`, `led` …), the pins
  the file uses (click to go to the line), filters and a board picker.
- **Flashing** (**ESP Pin Doctor: Flash MicroPython Firmware…**):
  - ESP32 family: pick the firmware `.bin` (from <https://micropython.org/download/>), the
    serial port (likely USB chips first) and whether to erase the whole flash first. esptool
    runs in a backend in the plugin's own environment, with the progress in the status bar.
    The editor's MicroPython connection is closed meanwhile and opened again after a
    success. The offset follows the chip (0x1000 for ESP32 / S2, 0 for S3 / C3).
  - Pico: pick the `.uf2`; it is copied to the **RPI-RP2** drive (hold BOOTSEL while
    plugging the board in).

## Boards

`esp32` (WROOM / WROVER, DevKitC), `esp32s2`, `esp32s3`, `esp32c3`, `rp2040` (Pico),
`rp2040w` (Pico W). The setting `esp_pin_doctor.board` (or **ESP Pin Doctor: Choose
Board…**, or the pane's picker) sets it for every file; a comment in the first 30 lines of a
file wins for that file:

```python
# board: esp32s3
from machine import Pin
```

Board-level facts (the DevKit's LED on GPIO 2, PSRAM on WROVER / N…R8 modules) are
warnings or notes, since they depend on the module.

## Commands

| Command | What it does |
|---|---|
| **ESP Pin Doctor: Toggle Pinout Pane** (`esp_pin_doctor.toggle_pinout`) | Show or hide the pinout pane |
| **ESP Pin Doctor: Choose Board…** (`esp_pin_doctor.choose_board`) | Pick the board files are checked against |
| **ESP Pin Doctor: Flash MicroPython Firmware…** (`esp_pin_doctor.flash_firmware`) | Write a firmware file to the board (esptool, or a UF2 copy) |

## Settings

| Setting | Default | What it does |
|---|---|---|
| `esp_pin_doctor.board` | `"esp32"` | The board: `esp32`, `esp32s2`, `esp32s3`, `esp32c3`, `rp2040`, `rp2040w` |
| `esp_pin_doctor.baud` | `460800` | The baud rate esptool writes at (lower it for flaky cables) |

## How it works

- `analyze.py` reads the file with `ast` (no code runs) and finds the pin uses;
  `boards.py` holds the pin tables (from the Espressif and Raspberry Pi datasheets);
  `check()` turns uses into findings, shown with `ctx.diagnostics("pins")`.
- The editor side imports only `untitled3000.api` and the standard library. The flasher
  backend (`flasher/server.py`, `env: "plugin"`, `requires: esptool`) runs
  `python -m esptool` and lists ports with pyserial (installed with esptool).

## Tests

`tests/esp_pin_doctor/`: the pin tables, the analysis, the plugin on a fake editor, the
flasher with a stand-in process, and the editor's install checks. `uv run pytest
tests/esp_pin_doctor`.
