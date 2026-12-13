# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ZX80 raw program dump cases based on the Sinclair ZX format documentation.'''

from typing import TYPE_CHECKING

import pytest

from frit.core.formats import FRIT_PLUGINS
from frit.core.plugin import FormatPlugin, ROMInfoCacheAction
from frit.core.registry import FORMAT_REGISTRY
from frit.core.types.format import FormatMatch
from tests.upstream_ids import check_ids

if TYPE_CHECKING:
    from pathlib import Path


def _program(*, display: int = 0x4029, variables: int = 0x4028, end: int = 0x4029) -> bytes:
    system = bytearray(0x28)
    system[4:6] = display.to_bytes(2, 'little')
    system[8:10] = variables.to_bytes(2, 'little')
    system[10:12] = end.to_bytes(2, 'little')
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


@pytest.mark.parametrize(('extension', 'data', 'expected_end'), (
    pytest.param('.o', _program(display=0x402a, end=0), 0x4029, id='missing-e-line'),
    pytest.param('.80', _program(display=0x402a, end=0xffff) + b'padding', 0x4029, id='out-of-range-e-line'),
    pytest.param('.o', _program(display=0x402a, variables=0x4029, end=0), 0x4029, id='variables-at-mame-end'),
    pytest.param('.o', _program(display=0x402b) + b'padding', 0x4029, id='prefer-valid-e-line'),
))
def test_zx80_program_length_methods(tmp_path: Path, extension: str, data: bytes, expected_end: int) -> None:
    path = tmp_path / f'example{extension}'
    path.write_bytes(data)
    fmt = FORMAT_REGISTRY.formats['sinclair-zx80-o']
    assert FORMAT_REGISTRY.match(fmt, path) == FormatMatch.HEURISTIC_MATCH
    rom = fmt(path)
    assert rom.info['end_address'] == expected_end
    check_ids(rom, data)


@pytest.mark.parametrize('data', (
    _program()[:-1],
    bytes(80),
    _program(end=0x402a),
    _program(display=0x402b, end=0),
    _program(display=0x402a, variables=0x402a, end=0),
))
def test_zx80_program_rejects_invalid_memory_bounds(tmp_path: Path, data: bytes) -> None:
    path = tmp_path / 'example.o'
    path.write_bytes(data)
    fmt = FORMAT_REGISTRY.formats['sinclair-zx80-o']
    assert FORMAT_REGISTRY.match(fmt, path) < FormatMatch.EXTENSION_MATCH


@pytest.mark.parametrize(('format_id', 'previous', 'current', 'expected'), (
    ('sinclair-zx80-o', '0.1.0', '0.1.1', ROMInfoCacheAction.REFRESH_ALL),
    ('sinclair-zx80-o', '0.0.9', '0.2.0', ROMInfoCacheAction.REFRESH_ALL),
    ('sinclair-zx80-o', 'unknown', '0.1.1', ROMInfoCacheAction.REFRESH_ALL),
    ('sinclair-zx80-o', '0.2.0', '0.2.1', ROMInfoCacheAction.KEEP),
    ('sinclair-zx80-o', '0.1.0', '0.1.0', ROMInfoCacheAction.KEEP),
    ('sinclair-zx81-p', '0.1.0', '0.1.1', ROMInfoCacheAction.KEEP),
))
def test_zx80_length_cache_transition(format_id: str, previous: str, current: str, expected: ROMInfoCacheAction) -> None:
    plugin_type = FRIT_PLUGINS['sinclair_zx80']
    assert isinstance(plugin_type, type) and issubclass(plugin_type, FormatPlugin)
    plugin = plugin_type(None)
    assert plugin.rom_info_cache_action(format_id, previous, current) is expected
