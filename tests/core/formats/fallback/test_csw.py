# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the generic Compressed Square Wave (CSW) cassette fallback format.'''

import zlib

from functools import reduce
from operator import xor
from typing import TYPE_CHECKING

from frit.core.formats import REGISTRY as FORMAT_REGISTRY
from frit.core.formats.fallback.csw import GenericCSW
from frit.core.formats.platform import Platform
from frit.core.formats.sinclair.zx_spectrum import CSW as SpectrumCSW
from frit.core.rom.magnetic.tape.csw import CSW_MAGIC
from frit.core.types.format import FormatMatch
lazy from tests.upstream_ids import check_ids

if TYPE_CHECKING:
    from pathlib import Path


def _encode_spectrum_csw_pulses(block: bytes, sample_rate: int = 44100) -> bytes:
    '''Encode a ZX Spectrum ROM tape block as CSW RLE pulse bytes.'''
    pilot = round(2168 * sample_rate / 3_500_000)
    sync1 = round(667 * sample_rate / 3_500_000)
    sync2 = round(735 * sample_rate / 3_500_000)
    zero = round(855 * sample_rate / 3_500_000)
    one = round(1710 * sample_rate / 3_500_000)
    out = bytearray([pilot] * 80 + [sync1, sync2])
    for byte in block:
        for shift in range(7, -1, -1):
            pulse = one if (byte >> shift) & 1 else zero
            out.extend((pulse, pulse))
    return bytes(out)


def _spectrum_header_block() -> bytes:
    body = b'\x00\x00' + b'DEMO'.ljust(10) + b'\x10\x00\x00\x80\x10\x00'
    return body + bytes((reduce(xor, body, 0),))


def _csw_v1(rle: bytes, sample_rate: int = 44100) -> bytes:
    return CSW_MAGIC + b'\x01\x01' + sample_rate.to_bytes(2, 'little') + b'\x01\x00\x00\x00\x00' + rle


def _csw_v2(rle: bytes, *, sample_rate: int = 44100, compressed: bool = False) -> bytes:
    payload = zlib.compress(rle) if compressed else rle
    compression = 2 if compressed else 1
    return (
        CSW_MAGIC
        + b'\x02\x00'
        + sample_rate.to_bytes(4, 'little')
        + len(rle).to_bytes(4, 'little')
        + bytes((compression, 0, 0))
        + bytes(16)
        + payload
    )


def test_generic_csw_detection_and_metadata(tmp_path: Path) -> None:
    # Non-Spectrum CSW v1 falls back to GenericCSW.
    v1 = tmp_path / 'generic_v1.csw'
    v1.write_bytes(_csw_v1(b'\x0a\x0b\x0c'))
    assert FORMAT_REGISTRY.detect_format(v1) == [(GenericCSW, FormatMatch.FULL_MATCH)]
    assert SpectrumCSW.file_match(v1) is FormatMatch.NO_MATCH
    rom = GenericCSW(v1)
    check_ids(rom, v1.read_bytes())
    assert rom.META.platform is Platform.UNKNOWN
    assert rom.info['version'] == '1.1'
    assert rom.info['sample_rate'] == 44100
    assert rom.info['compression'] == 'RLE'

    # Non-Spectrum CSW v2 Z-RLE (including invalid zlib stream) falls back to GenericCSW.
    v2 = tmp_path / 'generic_v2.csw'
    v2.write_bytes(_csw_v2(b'\x0a\x0b\x0c', compressed=True))
    assert FORMAT_REGISTRY.detect_format(v2) == [(GenericCSW, FormatMatch.FULL_MATCH)]
    assert SpectrumCSW.file_match(v2) is FormatMatch.NO_MATCH
    assert GenericCSW(v2).info['compression'] == 'Z-RLE'


def test_spectrum_csw_takes_precedence_over_generic(tmp_path: Path) -> None:
    # Header block in CSW v1 RLE
    v1 = tmp_path / 'spectrum_v1.csw'
    v1.write_bytes(_csw_v1(_encode_spectrum_csw_pulses(_spectrum_header_block())))
    assert FORMAT_REGISTRY.detect_format(v1) == [(SpectrumCSW, FormatMatch.FULL_MATCH)]

    # Data block in CSW v2 Z-RLE
    data_body = b'\xff\x01\x02\x03'
    data_block = data_body + bytes((reduce(xor, data_body, 0),))
    v2 = tmp_path / 'spectrum_v2.csw'
    v2.write_bytes(_csw_v2(_encode_spectrum_csw_pulses(data_block), compressed=True))
    assert FORMAT_REGISTRY.detect_format(v2) == [(SpectrumCSW, FormatMatch.FULL_MATCH)]


def test_csw_invalid_structure(tmp_path: Path) -> None:
    bad = tmp_path / 'bad.csw'
    bad.write_bytes(CSW_MAGIC + b'\x09\x00' + bytes(20))
    assert GenericCSW.file_match(bad) is FormatMatch.BAD_STRUCTURE
    assert SpectrumCSW.file_match(bad) is FormatMatch.BAD_STRUCTURE
