# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''RIFF and RIFX WAVE framing and generic fallback detection.'''

from typing import TYPE_CHECKING
lazy import hashlib

lazy from struct import pack

import pytest

lazy from frit.core.formats.fallback import GenericWAV
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.types.format import FormatMatch
lazy from tests.upstream_ids import check_ids

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(('signature', 'endian'), ((b'RIFF', '<'), (b'RIFX', '>')))
def test_generic_wav(tmp_path: Path, signature: bytes, endian: str) -> None:
    fmt = pack(f'{endian}HHIIHH', 1, 1, 8000, 8000, 1, 8)
    chunks = b'fmt ' + pack(f'{endian}I', len(fmt)) + fmt
    chunks += b'JUNK' + pack(f'{endian}I', 1) + b'x\0'
    chunks += b'data' + pack(f'{endian}I', 8) + bytes((128,)) * 8
    data = signature + pack(f'{endian}I', len(chunks) + 4) + b'WAVE' + chunks
    path = tmp_path / 'sound.wav'
    path.write_bytes(data)

    assert FORMAT_REGISTRY['wav'] is GenericWAV
    assert FORMAT_REGISTRY.detect_format(path) == [(GenericWAV, FormatMatch.FULL_MATCH)]
    rom = GenericWAV(path)
    check_ids(rom, path.read_bytes())
    assert rom.info['channels'] == 1
    assert rom.info['sample_rate'] == 8000
    assert rom.info['sample_width'] == 8
    assert rom['data'].read() == data
    assert rom.hashes['sha256'] == hashlib.sha256(data).hexdigest()

    renamed = tmp_path / 'sound.bin'
    renamed.write_bytes(data)
    assert GenericWAV.file_match(renamed) is FormatMatch.STRUCTURE_MATCH

    truncated = tmp_path / 'truncated.wav'
    truncated.write_bytes(data[:-1])
    assert GenericWAV.file_match(truncated) is FormatMatch.BAD_STRUCTURE


@pytest.mark.parametrize(('signature', 'chunks'), (
    (b'RF64', b''),
    (b'RIFF', b'fmt '),
    (b'RIFF', b'JUNK\x01\0\0\0x'),
    (b'RIFF', b'fmt ' + bytes(4)),
    (b'RIFF', b'fmt \x10\0\0\0' + bytes(16)),
    (b'RIFF', b'data' + bytes(4)),
))
def test_invalid_wav(tmp_path: Path, signature: bytes, chunks: bytes) -> None:
    path = tmp_path / 'bad.wav'
    path.write_bytes(signature + pack('<I', len(chunks) + 4) + b'WAVE' + chunks)
    assert GenericWAV.file_match(path) is FormatMatch.BAD_STRUCTURE
