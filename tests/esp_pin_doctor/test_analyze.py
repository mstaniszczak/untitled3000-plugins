"""Finding the pin uses in MicroPython code and checking them on a board."""

from __future__ import annotations

import pytest

from esp_pin_doctor import analyze as an
from esp_pin_doctor.boards import BOARDS

HEAD = "from machine import Pin, ADC, I2C, SPI, UART, TouchPad, DAC, PWM\n"


def findings(body: str, board: str = "esp32") -> list[tuple[str, str, str]]:
    text = HEAD + body
    analysis = an.analyze(text)
    assert analysis is not None
    return [
        (f.severity, text[f.start : f.end], f.message) for f in an.check(analysis, BOARDS[board])
    ]


def test_not_micropython_or_broken() -> None:
    assert an.analyze("import os\nprint(1)\n") is None
    assert an.analyze("from machine import Pin\nPin(") is None


def test_uses_and_their_roles() -> None:
    text = HEAD + (
        "LED = 2\nled = Pin(LED, Pin.OUT)\nb = Pin(id=13, mode=Pin.IN, pull=Pin.PULL_UP)\n"
        "a = ADC(Pin(32))\ni2c = I2C(0, scl=Pin(22), sda=21)\nu = UART(1, tx=17, rx=16)\n"
        "p = PWM(machine.Pin(5))\nx = Pin(n)\n"
    )
    analysis = an.analyze(text)
    assert analysis is not None
    got = [(u.pin, u.role, u.output, u.pull, text[u.start : u.end]) for u in analysis.uses]
    assert got == [
        (2, "pin", True, False, "LED"),
        (13, "pin", False, True, "13"),
        (32, "adc", False, False, "32"),
        (22, "i2c.scl", True, False, "22"),
        (21, "i2c.sda", True, False, "21"),
        (17, "uart.tx", True, False, "17"),
        (16, "uart.rx", False, False, "16"),
        (5, "pwm", True, False, "5"),
    ]


@pytest.mark.parametrize(
    ("body", "want"),
    [
        ("Pin(6)\n", ("error", "6", "GPIO 6: Connected to the module's SPI flash")),
        ("Pin(34, Pin.OUT)\n", ("error", "34", "GPIO 34 is input only: Pin.OUT")),
        ("PWM(Pin(36))\n", ("error", "36", "GPIO 36 is input only: pwm")),
        ("Pin(35, Pin.IN, Pin.PULL_UP)\n", ("warning", "35", "GPIO 35 has no internal pull")),
        ("ADC(Pin(5))\n", ("error", "5", "GPIO 5 has no ADC on ESP32")),
        ("TouchPad(Pin(5))\n", ("error", "5", "GPIO 5 is no touch pin (these do: 0, 2, 4, 12-15")),
        ("DAC(Pin(27))\n", ("error", "27", "GPIO 27 has no DAC (these do: 25-26)")),
        ("Pin(24)\n", ("error", "24", "GPIO 24 does not exist on ESP32")),
        ("Pin(12, Pin.OUT)\n", ("warning", "12", "GPIO 12: Strapping pin MTDI")),
        ("UART(0, tx=1)\n", ("warning", "1", "GPIO 1: UART0 TX")),
    ],
)
def test_esp32_problems(body: str, want: tuple[str, str, str]) -> None:
    got = findings(body)
    assert any(s == want[0] and t == want[1] and m.startswith(want[2]) for s, t, m in got), got


def test_adc2_with_wifi() -> None:
    assert findings("ADC(Pin(4))\n") == []
    got = findings("import network\nADC(Pin(4))\n")
    assert got == [("warning", "4", "GPIO 4 is ADC2_CH0: ADC2 cannot read while WiFi is on")]


def test_good_code_is_quiet() -> None:
    body = "Pin(2, Pin.OUT)\nADC(Pin(34))\nI2C(0, scl=Pin(22), sda=Pin(21))\nDAC(Pin(25))\n"
    assert findings(body) == []


def test_two_peripherals_on_one_pin() -> None:
    got = findings("I2C(0, scl=22, sda=21)\nUART(1, tx=22)\n")
    assert ("warning", "22", "GPIO 22 is also i2c.scl on line 2") in got


def test_board_comment_and_other_boards() -> None:
    assert an.board_comment("# main\n# board: esp32-s3\nimport machine\n") == "esp32-s3"
    assert an.board_comment("import machine\n") is None
    assert findings("Pin(33)\n", "esp32s3")[0][2].startswith("GPIO 33: Used by octal PSRAM")
    assert (
        findings("Pin(26)\n", "esp32c3")[0][2]
        == "GPIO 26 does not exist on ESP32-C3 (DevKitM-1, C3 Mini)"
    )


def test_pico() -> None:
    assert findings('Pin("LED", Pin.OUT)\nADC(0)\nADC(4)\nADC(Pin(26))\n', "rp2040w") == []
    assert findings("Pin(25)\n", "rp2040w")[0][0] == "error"
    assert findings("ADC(7)\n", "rp2040")[0][2] == "Raspberry Pi Pico (RP2040) has no ADC channel 7"
    assert findings("ADC(Pin(5))\n", "rp2040")[0][2].startswith("GPIO 5 has no ADC")
    assert (
        findings('Pin("D4")\n', "rp2040")[0][2]
        == 'Raspberry Pi Pico (RP2040) has no pin named "D4"'
    )


def test_use_at_and_offsets_after_unicode() -> None:
    text = HEAD + "# żółw\nx = Pin(34)\n"
    analysis = an.analyze(text)
    assert analysis is not None
    pos = text.index("34")
    use = an.use_at(analysis, pos + 1)
    assert use is not None and text[use.start : use.end] == "34"
    assert an.use_at(analysis, 0) is None
