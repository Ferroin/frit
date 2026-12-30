# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the generic TeleDisk (TD0) floppy disk fallback format.'''

from typing import TYPE_CHECKING

from frit.core.formats import REGISTRY as FORMAT_REGISTRY
from frit.core.formats.fallback.td0 import GenericTD0
from frit.core.formats.platform import Platform
from frit.core.formats.sinclair.zx_spectrum import TD0 as SpectrumTD0
from frit.core.rom.base import ROMMedia
from frit.core.rom.magnetic.disk.td0 import td0_crc
from frit.core.types.format import FormatMatch
lazy from tests.upstream_ids import check_ids

if TYPE_CHECKING:
    from pathlib import Path


def _td0_header(signature: bytes = b'TD', *, sides: int = 1, stepping: int = 0) -> bytes:
    body = signature + bytes((0, 0, 21, 0, 3, stepping, 0, sides))
    return body + td0_crc(body).to_bytes(2, 'little')


def _build_trd_td0() -> bytes:
    '''Build a minimal normal-compression TD0 image holding a valid TR-DOS filesystem.'''
    sector_info = bytearray(256)
    sector_info[227] = 0x16  # 80 tracks, double-sided
    sector_info[231] = 0x10  # TR-DOS signature
    sector_info[245:253] = b'TESTDISK'
    empty_sector = bytes(256)

    out = bytearray(_td0_header(sides=1))
    # Single track (cyl 0, side 0) with 16 sectors of 256 bytes (size_code=1)
    out.extend((16, 0, 0, 0))
    for sector_id in range(1, 17):
        payload = bytes(sector_info) if sector_id == 9 else empty_sector
        # Sector header: cyl, side, sector_id, size_code, flags, crc
        out.extend((0, 0, sector_id, 1, 0, 0))
        # Data block: length (257), encoding (0 = raw), payload
        out.extend((257).to_bytes(2, 'little'))
        out.append(0)
        out.extend(payload)
    out.append(0xff)
    return bytes(out)


def test_generic_td0_detection_and_metadata(tmp_path: Path) -> None:
    # Normal-compression TD0 without a Spectrum filesystem falls back to GenericTD0.
    path = tmp_path / 'generic.td0'
    path.write_bytes(_td0_header(sides=2) + b'\xff')

    assert FORMAT_REGISTRY.detect_format(path) == [(GenericTD0, FormatMatch.FULL_MATCH)]
    assert SpectrumTD0.file_match(path) is FormatMatch.NO_MATCH
    rom = GenericTD0(path)
    check_ids(rom, path.read_bytes())
    assert rom.META.platform is Platform.UNKNOWN
    assert rom.media is ROMMedia.UNKNOWN
    assert rom.info['version'] == '2.1'
    assert rom.info['sides'] == 2
    assert rom.info['tracks'] == 0

    # Advanced-compression TD0 also falls back to GenericTD0.
    adv = tmp_path / 'advanced.td0'
    adv.write_bytes(_td0_header(b'td', sides=1) + b'\x01\x02\x03')
    assert FORMAT_REGISTRY.detect_format(adv) == [(GenericTD0, FormatMatch.FULL_MATCH)]
    assert SpectrumTD0.file_match(adv) is FormatMatch.NO_MATCH
    assert GenericTD0(adv).info['advanced_compression'] is True


def test_spectrum_td0_takes_precedence_over_generic(tmp_path: Path) -> None:
    path = tmp_path / 'spectrum.td0'
    path.write_bytes(_build_trd_td0())

    assert FORMAT_REGISTRY.detect_format(path) == [(SpectrumTD0, FormatMatch.FULL_MATCH)]
    rom = SpectrumTD0(path)
    assert 'fs0' in rom


def test_td0_invalid_structure(tmp_path: Path) -> None:
    bad = tmp_path / 'bad.td0'
    bad.write_bytes(b'TD' + bytes(11))
    assert GenericTD0.file_match(bad) is FormatMatch.BAD_STRUCTURE
    assert SpectrumTD0.file_match(bad) is FormatMatch.BAD_STRUCTURE
