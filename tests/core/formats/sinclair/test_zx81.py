# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Program and tape cases from the Sinclair ZX and TZX format specifications.'''

from typing import TYPE_CHECKING

import pytest

from frit.core.registry import FORMAT_REGISTRY
from frit.core.types.format import FormatMatch
from tests.upstream_ids import check_ids

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


def _word(value: int, size: int = 2) -> bytes:
    return value.to_bytes(size, 'little')


def _program() -> bytes:
    memory = bytearray(116)
    memory[3:5] = _word(0x407d)
    memory[7:9] = _word(0x407e)
    memory[11:13] = _word(0x407f)
    return bytes(memory) + b'\x76\x80'


def _t81_block(name: bytes, value: int, data: bytes = b'') -> bytes:
    return name.ljust(32, b'\0') + str(value).encode().ljust(16, b'\0') + data


def _generalized(payload: bytes) -> bytes:
    header = _word(1000) + bytes(6) + _word(len(payload) * 8, 4) + b'\x12\x02'
    zero = b'\x03' + _word(530) * 7 + _word(4689) + bytes(20)
    one = b'\x03' + _word(530) * 17 + _word(4689)
    body = header + zero + one + payload
    return b'\x19' + _word(len(body), 4) + body


_TZX = b'ZXTape!\x1a\x01\x14'
_NAME = b'\x29\x2a\x32\xb4'  # DEMO


@pytest.mark.parametrize(('suffix', 'extension', 'data', 'field', 'expected'), (
    ('p', 'p', _program(), 'load_address', 0x4009),
    ('p', '81', _program() + b'padding', 'end_address', 0x407f),
    ('p81', 'p81', _NAME + _program(), 'title', 'DEMO'),
    ('p81', 'p81', b'\x26' * 126 + b'\xa6' + _program(), 'title', 'A' * 127),
    ('t81', 't81', b'EO81' + _t81_block(b'<Silence>', 1000) + _t81_block(b'DEMO', 1, b'\x80'),
     'program_names', ('DEMO',)),
    ('tzx', 'tzx', _TZX + _generalized(_NAME + _program()), 'program_names', ('DEMO',)),
    ('tzx', 'tzx', _TZX + _generalized(bytes(128)) + _generalized(_NAME + _program()), 'program_names', ('DEMO',)),
    ('tzx', 'tzx', _TZX + _generalized(_NAME + bytes(116)), 'program_names', ()),
    ('tzx', 'tzx', _TZX + b'\x33\x01\x00\x0c\x01', 'blocks', 1),
    ('tzx', 'tzx', _TZX + b'\x35' + b'ZX81'.ljust(16) + _word(1, 4) + b'\0', 'blocks', 1),
))
def test_zx81_format(
    tmp_path: Path, suffix: str, extension: str, data: bytes, field: str, expected: object,
) -> None:
    path = tmp_path / f'example.{extension}'
    path.write_bytes(data)
    fmt = FORMAT_REGISTRY.formats[f'sinclair-zx81-{suffix}']
    assert FORMAT_REGISTRY.match(fmt, path) >= FormatMatch.EXTENSION_MATCH
    rom = fmt(path)
    assert rom.info[field] == expected
    check_ids(rom, data)
    if suffix == 'tzx':
        assert FORMAT_REGISTRY.detect_format(path)[0][0] is fmt


@pytest.mark.parametrize(('suffix', 'data'), (
    ('p', bytes(200)),
    ('p', _program()[:-1]),
    ('p81', bytes(127) + _program()),
    ('p81', _NAME + _program()[:-1]),
    ('p81', b'\x26' * 127 + b'\xa6' + _program()),
    ('p81', b'\x26' * 126 + b'\xa6' + bytes(116)),
    ('t81', b'EO81' + _t81_block(b'DEMO', 2, b'\x80')),
    ('t81', b'EO81' + b'DEMO'.ljust(48, b'\0')),
    ('t81', b'EO81' + _t81_block(b'DEMO', 0)),
    ('t81', b'EO81' + _t81_block(b'<Silence>', -1)),
    ('t81', b'EO81' + _t81_block(b'DEMO', 2)[:-1]),
    ('tzx', _TZX + b'\x33\x01\x00\x0d\x03'),
    ('tzx', _TZX + _generalized(_program())[:-1]),
    ('tzx', _TZX + b'\x19\x01\0\0\0\0'),
    ('tzx', _TZX + b'\x35' + b'POKEs'.ljust(16) + _word(1, 4) + b'\0'),
))
def test_zx81_format_rejects_invalid_or_unrelated_data(tmp_path: Path, suffix: str, data: bytes) -> None:
    path = tmp_path / f'example.{suffix}'
    path.write_bytes(data)
    fmt = FORMAT_REGISTRY.formats[f'sinclair-zx81-{suffix}']
    assert FORMAT_REGISTRY.match(fmt, path) < FormatMatch.EXTENSION_MATCH


def test_spectrum_standard_data_still_detects_as_spectrum(tmp_path: Path) -> None:
    path = tmp_path / 'spectrum.tzx'
    path.write_bytes(_TZX + b'\x10\xe8\x03\x02\x00\xff\xff')
    assert FORMAT_REGISTRY.detect_format(path)[0][0].META.id == 'sinclair-zx-spectrum-tzx'


def test_zx81_homebrew_program(get_test_data: Callable[[str], Path]) -> None:
    path = get_test_data('mctemplate.p')
    fmt = FORMAT_REGISTRY.formats['sinclair-zx81-p']
    assert FORMAT_REGISTRY.match(fmt, path) == FormatMatch.HEURISTIC_MATCH
    rom = fmt(path)
    assert rom.info['display_address'] == 0x40ba
    assert rom.info['variables_address'] == 0x43d3
    assert rom.info['end_address'] == 0x43d4


@pytest.mark.parametrize(('offset', 'replacement'), (
    pytest.param(2, _word(1, 4), id='pilot-symbols'),
    pytest.param(8, _word(0, 4), id='no-data-symbols'),
    pytest.param(8, _word(9, 4), id='partial-byte'),
    pytest.param(8, _word(16, 4), id='inconsistent-payload-length'),
    pytest.param(12, b'\x11', id='too-few-pulses'),
    pytest.param(13, b'\x03', id='wrong-alphabet-size'),
    pytest.param(15, _word(1200), id='out-of-range-short-pulse'),
    pytest.param(29, _word(530), id='missing-silence-pulse'),
    pytest.param(31, _word(530), id='nonzero-symbol-padding'),
))
def test_tzx_rejects_invalid_generalized_data(tmp_path: Path, offset: int, replacement: bytes) -> None:
    block = bytearray(_generalized(b'\x80'))
    # The generalized block body follows its ID and four-byte length.
    block[5 + offset:5 + offset + len(replacement)] = replacement
    path = tmp_path / 'example.tzx'
    path.write_bytes(_TZX + block)
    fmt = FORMAT_REGISTRY.formats['sinclair-zx81-tzx']
    assert FORMAT_REGISTRY.match(fmt, path) == FormatMatch.BAD_STRUCTURE


def test_explicit_t81_read_rejects_invalid_signature(tmp_path: Path) -> None:
    path = tmp_path / 'example.t81'
    path.write_bytes(b'NO81' + _t81_block(b'DEMO', 1, b'\x80'))
    fmt = FORMAT_REGISTRY.formats['sinclair-zx81-t81']
    assert FORMAT_REGISTRY.match(fmt, path) == FormatMatch.BAD_STRUCTURE
    with pytest.raises(ValueError, match='Invalid ZX81 T81 signature'):
        fmt(path)
