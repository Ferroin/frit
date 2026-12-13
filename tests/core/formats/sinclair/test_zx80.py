# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ZX80 raw program dump cases based on the Sinclair ZX format documentation.'''

from typing import TYPE_CHECKING

import pytest

from frit.core.registry import FORMAT_REGISTRY
from frit.core.types.format import FormatMatch
from tests.upstream_ids import check_ids

if TYPE_CHECKING:
    from pathlib import Path


def _program() -> bytes:
    system = bytearray(0x28)
    system[4:6] = (0x4029).to_bytes(2, 'little')
    system[8:10] = (0x4028).to_bytes(2, 'little')
    system[10:12] = (0x4029).to_bytes(2, 'little')
    return bytes(system) + b'\x80'


@pytest.mark.parametrize(('extension', 'padding'), (('.o', b''), ('.80', b'padding')))
def test_zx80_program(tmp_path: Path, extension: str, padding: bytes) -> None:
    path = tmp_path / f'example{extension}'
    data = _program() + padding
    path.write_bytes(data)
    fmt = FORMAT_REGISTRY.formats['sinclair-zx80-o']
    assert FORMAT_REGISTRY.match(fmt, path) == FormatMatch.HEURISTIC_MATCH
    rom = fmt(path)
    assert rom.info['load_address'] == 0x4000
    assert rom.info['variables_address'] == 0x4028
    assert rom.info['end_address'] == 0x4029
    check_ids(rom, data)


@pytest.mark.parametrize('data', (_program()[:-1], bytes(80), _program()[:10] + b'\x2a\x40' + _program()[12:]))
def test_zx80_program_rejects_invalid_memory_bounds(tmp_path: Path, data: bytes) -> None:
    path = tmp_path / 'example.o'
    path.write_bytes(data)
    fmt = FORMAT_REGISTRY.formats['sinclair-zx80-o']
    assert FORMAT_REGISTRY.match(fmt, path) < FormatMatch.EXTENSION_MATCH
