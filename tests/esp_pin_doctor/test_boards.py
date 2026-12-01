"""The pin tables against the datasheets' key facts."""

from __future__ import annotations

import pytest

from esp_pin_doctor.boards import ALIASES, BOARDS, board


def test_esp32_classic() -> None:
    b = BOARDS["esp32"]
    assert sorted(b.pins) == [*range(0, 20), 21, 22, 23, 25, 26, 27, *range(32, 40)]
    assert all(b.pins[g].worst() == "error" for g in range(6, 12))
    assert all(b.pins[g].input_only and b.pins[g].no_pull for g in range(34, 40))
    assert not b.pins[33].input_only
    assert {g for g, p in b.pins.items() if p.dac} == {25, 26}
    assert len({p.touch for p in b.pins.values() if p.touch}) == 10
    assert b.pins[32].adc == "ADC1_CH4" and b.pins[4].adc == "ADC2_CH0" and b.pins[4].adc2
    assert b.pins[12].worst() == "warning"  # MTDI: 1.8 V flash
    assert b.esptool_chip == "esp32" and b.firmware_offset == 0x1000


@pytest.mark.parametrize("bid", list(BOARDS))
def test_adc_channels_are_unique(bid: str) -> None:
    adcs = [p.adc for p in BOARDS[bid].pins.values() if p.adc]
    assert len(adcs) == len(set(adcs))


def test_newer_chips() -> None:
    s3 = BOARDS["esp32s3"]
    assert 22 not in s3.pins and 48 in s3.pins and s3.firmware_offset == 0
    assert all(s3.pins[g].worst() == "error" for g in range(26, 33))
    assert s3.pins[1].adc == "ADC1_CH0" and s3.pins[20].adc == "ADC2_CH9"
    c3 = BOARDS["esp32c3"]
    assert sorted(c3.pins) == list(range(0, 22)) and not any(p.touch for p in c3.pins.values())
    assert BOARDS["esp32s2"].pins[46].input_only
    assert {g for g, p in BOARDS["esp32s2"].pins.items() if p.dac} == {17, 18}


def test_pico() -> None:
    pico, w = BOARDS["rp2040"], BOARDS["rp2040w"]
    assert pico.named["LED"] == 25 and w.named["LED"] is None
    assert w.pins[25].worst() == "error" and pico.pins[25].worst() == "info"
    assert pico.esptool_chip is None and pico.adc_channels[0] == 26


def test_aliases() -> None:
    assert all(v in BOARDS for v in ALIASES.values())
    assert board("ESP32-S3").id == "esp32s3"  # type: ignore[union-attr]
    assert board("Pico W").id == "rp2040w"  # type: ignore[union-attr]
    assert board("arduino") is None and board("") is None
