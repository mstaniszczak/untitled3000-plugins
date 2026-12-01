# Changelog — ESP Pin Doctor (`esp_pin_doctor`)

All notable changes to this plugin are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the plugin uses
[Semantic Versioning](https://semver.org/). Releases are tagged `esp_pin_doctor/vX.Y.Z`.

## [Unreleased]

The first version. Needs Untitled 3000 0.5.0 (plugin API 1.3).

### Added

- **Diagnostics** in MicroPython files (those that import `machine`), as you type:
  - errors: pins wired to the SPI flash, input-only pins used as outputs (`Pin.OUT`, PWM,
    `scl`, `tx` …), ADC / touch / DAC on pins that have none, GPIOs the chip does not
    have, the Pico W's wireless-chip pins;
  - warnings: strapping pins that stop the boot (ESP32 GPIO 12, S2 / S3 GPIO 45), the
    REPL's UART0 / USB pins, PSRAM pins, pull-ups on pins without them, ADC2 in a file
    that uses WiFi, one pin used by two peripherals.
- **Hover** on a pin (`Pin(34)`, `ADC(Pin(4))`, `scl=Pin(22)`, `LED = 2` then `Pin(LED)`,
  `Pin("LED")`, the Pico's `ADC(0)`): its ADC / touch / DAC / RTC functions and pitfalls,
  the other lines that use it.
- **Pinout pane**: every GPIO of the board with its functions, badges and notes, the pins
  the file uses (click to go to the line), filters (used, ADC, touch, safe), the board
  picker.
- Boards: ESP32 (WROOM / WROVER), ESP32-S2, ESP32-S3, ESP32-C3, Raspberry Pi Pico and
  Pico W; setting `esp_pin_doctor.board`, or `# board: esp32s3` in a file;
  **ESP Pin Doctor: Choose Board…**.
- **ESP Pin Doctor: Flash MicroPython Firmware…**: esptool in a backend in the plugin's
  own environment (the firmware file, the serial port, erase first or not; progress in the
  status bar; the editor's MicroPython connection is closed meanwhile and opened again
  after); a UF2 copy to the RPI-RP2 drive for the Pico.
