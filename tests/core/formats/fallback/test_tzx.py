# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''TZX detection using the v1.20 specification's pause, pulse, and hardware blocks.'''

from typing import TYPE_CHECKING
lazy import hashlib

import pytest

lazy from frit.core.formats.amstrad.cpc import CPCCDT
lazy from frit.core.formats.fallback import GenericTZX
lazy from frit.core.formats.sinclair.zx_spectrum import TZX as SpectrumTZX
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.types.format import FormatMatch
lazy from tests.upstream_ids import check_ids

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

_HEADER: Final = b'ZXTape!\x1a\x01\x14'
_PULSES: Final = b'\x13\x02\x10\x00\x20\x00'
_PAUSE: Final = b'\x20\xe8\x03'


def test_generic_tzx(tmp_path: Path) -> None:
    # Hardware type 0 identifies a computer. ID 0x1b is Enterprise.
    data = _HEADER + b'\x33\x01\x00\x1b\x01' + _PULSES + _PAUSE
    path = tmp_path / 'tape.tzx'
    path.write_bytes(data)

    assert FORMAT_REGISTRY['tzx'] is GenericTZX
    assert SpectrumTZX.file_match(path) is FormatMatch.NO_MATCH
    assert FORMAT_REGISTRY.detect_format(path) == [(GenericTZX, FormatMatch.FULL_MATCH)]
    rom = GenericTZX(path)
    check_ids(rom, path.read_bytes())
    assert rom.info['version'] == '1.20'
    assert rom.info['blocks'] == 3
    assert rom['data'].read() == data
    assert rom.hashes['sha256'] == hashlib.sha256(data).hexdigest()
    assert SpectrumTZX(path).info['blocks'] == 3

    renamed = tmp_path / 'tape.dump'
    renamed.write_bytes(data)
    assert GenericTZX.file_match(renamed) is FormatMatch.STRUCTURE_MATCH

    truncated = tmp_path / 'truncated.tzx'
    truncated.write_bytes(data[:-1])
    assert GenericTZX.file_match(truncated) is FormatMatch.BAD_STRUCTURE
    assert FORMAT_REGISTRY.detect_format(truncated) == []


@pytest.mark.parametrize('evidence', (
    b'\x10\xe8\x03\x02\x00\xff\xff',  # Standard-speed block.
    b'\x2a' + bytes(4),  # Stop tape in 48K mode.
    b'\x33\x01\x00\x01\x00',  # Compatible with the ZX Spectrum 48K.
))
def test_spectrum_tzx_precedence(tmp_path: Path, evidence: bytes) -> None:
    path = tmp_path / 'tape.tzx'
    path.write_bytes(_HEADER + _PULSES + evidence)
    assert GenericTZX.file_match(path) is FormatMatch.FULL_MATCH
    assert FORMAT_REGISTRY.detect_format(path) == [(SpectrumTZX, FormatMatch.FULL_MATCH)]


def test_cpc_tzx_precedence(tmp_path: Path) -> None:
    path = tmp_path / 'cpc.tzx'
    path.write_bytes(_HEADER + b'\x33\x01\x00\x15\x01' + _PAUSE)
    assert GenericTZX.file_match(path) is FormatMatch.FULL_MATCH
    assert FORMAT_REGISTRY.detect_format(path) == [(CPCCDT, FormatMatch.STRUCTURE_MATCH)]
