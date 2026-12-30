# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Creative VOC framing and generic fallback detection.'''

from typing import TYPE_CHECKING
lazy import hashlib

lazy from struct import pack

import pytest

lazy from frit.core.formats.amstrad.cpc import CPCVOC
lazy from frit.core.formats.fallback import GenericVOC
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.types.format import FormatMatch
lazy from tests.upstream_ids import check_ids

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize('codec', (0, 1))
def test_generic_voc(tmp_path: Path, codec: int) -> None:
    version = 0x0114
    header = pack('<20sHHH', b'Creative Voice File\x1a', 28, version, (~version + 0x1234) & 0xffff)
    # A type 1 sound block, a type 5 comment, and the one-byte terminator.
    audio = b'\x01\x06\0\0' + bytes((231, codec, 128, 128, 128, 128))
    comment = b'\x05\x02\0\0x\0'
    data = header + bytes(2) + audio + comment + b'\0'
    path = tmp_path / 'sound.voc'
    path.write_bytes(data)

    assert FORMAT_REGISTRY['voc'] is GenericVOC
    assert CPCVOC.file_match(path) is FormatMatch.NO_MATCH
    assert FORMAT_REGISTRY.detect_format(path) == [(GenericVOC, FormatMatch.FULL_MATCH)]
    rom = GenericVOC(path)
    check_ids(rom, path.read_bytes())
    assert rom.info['version'] == (1, 20)
    assert rom.info['data_offset'] == 28
    assert rom.info['blocks'] == 2
    assert rom['data'].read() == data
    assert rom.hashes['sha256'] == hashlib.sha256(data).hexdigest()

    renamed = tmp_path / 'sound.bin'
    renamed.write_bytes(data)
    assert GenericVOC.file_match(renamed) is FormatMatch.STRUCTURE_MATCH

    truncated = tmp_path / 'truncated.voc'
    truncated.write_bytes(data[:-2])
    assert GenericVOC.file_match(truncated) is FormatMatch.BAD_STRUCTURE

    checksum = tmp_path / 'bad-header.voc'
    checksum.write_bytes(header[:24] + bytes(2) + data[26:])
    assert GenericVOC.file_match(checksum) is FormatMatch.BAD_STRUCTURE
