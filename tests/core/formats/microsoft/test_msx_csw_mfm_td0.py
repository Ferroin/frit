# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for MSX CSW, HxC MFM, and TeleDisk (TD0) formats.'''

from typing import TYPE_CHECKING
lazy import zlib

lazy from struct import pack

import pytest

from frit.core.formats._helpers.csw import CSW_MAGIC, CSWHeader
from frit.core.formats.microsoft.msx import MSXCassetteCSW
from frit.core.rom.base import ROMFSFile
from frit.core.types.format import FormatMatch
from tests.upstream_ids import check_ids
lazy from frit.core.formats.fallback import GenericCSW
lazy from frit.core.registry import FORMAT_REGISTRY

if TYPE_CHECKING:
    from pathlib import Path


def _msx_csw_pulses(blocks: list[bytes], *, rate: int = 48_000, baud: int = 1200) -> bytes:
    short = rate // (baud * 4)
    long = short * 2
    pulses: list[int] = []
    for block in blocks:
        pulses.extend([short] * 300)
        for byte in block:
            # Start bit (0)
            pulses.extend((long, long))
            # 8 data bits LSB-first
            for bit in range(8):
                if (byte >> bit) & 1:
                    pulses.extend((short, short, short, short))
                else:
                    pulses.extend((long, long))
            # 2 stop bits (1, 1)
            pulses.extend((short,) * 8)
        # Silence / gap between blocks
        pulses.append(250)
    return bytes(pulses)


def _csw_v1(payload: bytes, *, rate: int = 48_000) -> bytes:
    return CSW_MAGIC + pack('<BBHBB3x', 1, 1, rate, 1, 0) + payload


def _csw_v2(payload: bytes, *, rate: int = 48_000, compression: int = 2) -> bytes:
    body = zlib.compress(payload) if compression == 2 else payload
    return CSW_MAGIC + pack('<BBIIBBB16s', 2, 0, rate, len(payload), compression, 1, 0, b'frit-test'.ljust(16, b'\0')) + body


@pytest.mark.parametrize(('baud', 'version'), ((1200, 1), (2400, 2)))
def test_msx_csw(tmp_path: Path, baud: int, version: int) -> None:
    header_block = b'\xea' * 10 + b'HELLO '
    data_block = b'PRINT "HI"\x1a' + bytes(245)
    pulses = _msx_csw_pulses([header_block, data_block], baud=baud)
    data = _csw_v1(pulses) if version == 1 else _csw_v2(pulses)
    path = tmp_path / 'tape.csw'
    path.write_bytes(data)
    assert GenericCSW.file_match(path) is FormatMatch.FULL_MATCH
    assert FORMAT_REGISTRY.detect_format(path) == [(MSXCassetteCSW, FormatMatch.FULL_MATCH)]
    rom = MSXCassetteCSW(path)
    check_ids(rom, data)
    header = rom.headers[CSWHeader.META.name]
    assert header['Sample Rate'].value == 48_000
    assert rom.filesystem is not None
    assert rom.info['baud_rates'] == (baud,)
    assert rom['fs0'] is rom.filesystem
    assert rom['data'] is rom.filesystem
    assert 'cas' in rom
    node = rom.filesystem.children['HELLO']
    assert isinstance(node, ROMFSFile)
    assert node.read().startswith(b'PRINT "HI"')

    renamed = tmp_path / 'tape.dump'
    renamed.write_bytes(data)
    assert MSXCassetteCSW.file_match(renamed) is FormatMatch.STRUCTURE_MATCH


def test_msx_csw_rejects_non_msx_and_invalid(tmp_path: Path) -> None:
    low_rate = tmp_path / 'low.csw'
    low_rate.write_bytes(_csw_v1(bytes((10,)) * 400, rate=8_000))
    assert MSXCassetteCSW.file_match(low_rate) is FormatMatch.NO_MATCH
    assert FORMAT_REGISTRY.detect_format(low_rate) == [(GenericCSW, FormatMatch.FULL_MATCH)]

    non_msx = tmp_path / 'non-msx.csw'
    non_msx.write_bytes(_csw_v1(bytes((25,)) * 64))
    assert MSXCassetteCSW.file_match(non_msx) is FormatMatch.NO_MATCH

    bad_zrle = tmp_path / 'bad-zrle.csw'
    bad_zrle.write_bytes(CSW_MAGIC + pack('<BBIIBBB16s', 2, 0, 48_000, 10, 2, 0, 0, b'') + b'\xff\xff\xff')
    assert MSXCassetteCSW.file_match(bad_zrle) is FormatMatch.BAD_STRUCTURE
