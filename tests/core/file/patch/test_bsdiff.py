# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''BSDIFF40 vectors follow Colin Percival’s reference bspatch.c.

https://www.daemonology.net/bsdiff/
Controls use sign-magnitude integers and three independent bzip2 streams.
These generic binary patches do not parse ROM formats.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'bz2', 'json', 'pathlib', 'frit.core.file', 'frit.core.file.patch.bsdiff', 'frit.core.file.patch.exceptions',
    'frit.core.types.format', 'io', 'pytest', 'tests.core.file.patch.helpers', 'typing',
)

import bz2
import json

from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest

from frit.core.file import open_file
from frit.core.file.patch.bsdiff import BSDiffPatch, _add_bytes
from frit.core.file.patch.exceptions import InvalidPatch
from frit.core.types.format import FormatMatch

from .helpers import bsdiff_encode as encode, bsdiff_number as number

if TYPE_CHECKING:
    from typing import Final

    from frit.core.types.file import RWBinaryFile


def test_signed_seeks_and_addition(tmp_path: Path) -> None:
    path = tmp_path / 'example.bsdiff'
    # Backward and forward seeks, zero-output controls, negative source
    # positions, source EOF, byte wraparound, and literal copies.
    path.write_bytes(encode(((2, 1, -4), (4, 0, 6), (0, 0, -2), (2, 1, 0)),
                            b'\x01\x02AB\xff\x01XY', b'!?', 10))
    expected = b'\x00\x03!AB\xfe\x02XY?'
    source = BytesIO(b'\xff\x01')
    source.seek(1)
    with BSDiffPatch(path, source) as patch:
        assert patch.read() == expected
        assert source.tell() == 1
        patch.seek(2)
        assert patch.read(4) == expected[2:6]
        assert patch.verify(BytesIO(b''))
        assert patch.info['patched_file_size'] == 10
        with BSDiffPatch(path) as duplicate:
            assert duplicate == patch
            assert hash(duplicate) == hash(patch)
            assert not duplicate.verify()
            assert duplicate != object()
        target = BytesIO(b'stale output to truncate')
        patch.apply(source, cast('RWBinaryFile', target))
        assert target.read() == expected
        with (tmp_path / 'inplace').open('w+b') as file:
            file.write(b'\xff\x01')
            patch.apply(cast('RWBinaryFile', file))
            file.seek(0)
            assert file.read() == expected


@pytest.mark.parametrize('source, extra', ((b'', b''), (b'old', b''), (b'', b'new')))
def test_empty_and_literal(source: bytes, extra: bytes, tmp_path: Path) -> None:
    path = tmp_path / 'literal.bdf'
    path.write_bytes(encode(((0, len(extra), 0),) if extra else (), b'', extra, len(extra)))
    with BSDiffPatch(path, BytesIO(source)) as patch:
        assert patch.read() == extra


@pytest.mark.parametrize('data', (
    b'BSDIFF40', b'BSDIFF40' + number(-1) + number(0) * 2,
    b'BSDIFF40' + number(100) + number(0) * 2,
    b'BSDIFF40' + number(0) * 3,
    encode((), b'', b'', 0) + b'trailing',
    b'BSDIFF40' + number(1) + number(0) * 2 + b'x',
    encode(((-1, 0, 0),), b'', b'', 0), encode(((0, -1, 0),), b'', b'', 0),
    encode(((2, 0, 0),), b'ab', b'', 1), encode(((2, 0, 0),), b'a', b'', 2),
    encode(((0, 2, 0),), b'', b'a', 2), encode((), b'', b'', 1),
    encode((), b'a', b'', 0), encode((), b'', b'a', 0),
    encode(((0, 1, 0),), b'', b'a', 1)[:-1],
    b'BSDIFF40' + number(len(bz2.compress(b'x'))) + number(len(bz2.compress(b''))) + number(0)
    + bz2.compress(b'x') + bz2.compress(b'') * 2,
))
def test_invalid(data: bytes, tmp_path: Path) -> None:
    path = tmp_path / 'bad.bsdiff'
    path.write_bytes(data)
    with pytest.raises(InvalidPatch):
        BSDiffPatch(path)


def test_detection(tmp_path: Path) -> None:
    path = tmp_path / 'patch.unknown'
    path.write_bytes(encode((), b'', b'', 0))
    assert BSDiffPatch._match_format(path) == FormatMatch.STRUCTURE_MATCH
    info = open_file(path)
    try:
        info.file.seek(3)
        assert BSDiffPatch._match_format(info) == FormatMatch.STRUCTURE_MATCH
        assert info.file.tell() == 3
        with BSDiffPatch(info) as patch:
            assert patch.size == 0
    finally:
        info.file.close()
    path = tmp_path / 'patch.bsdiff'
    path.write_bytes(b'bad')
    assert BSDiffPatch._match_format(path) == FormatMatch.NO_MATCH


def test_reference_vectors(tmp_path: Path) -> None:
    '''Read patches made by Colin Percival’s unmodified reference encoder.'''
    vectors = json.loads(Path(__file__).with_name('bsdiff_vectors.json').read_text())['vectors']
    for vector in vectors:
        path = tmp_path / f'{vector["name"]}.bsdiff'
        path.write_bytes(bytes.fromhex(vector['patch']))
        with BSDiffPatch(path, BytesIO(bytes.fromhex(vector['source']))) as patch:
            assert patch.read() == bytes.fromhex(vector['target']), vector['name']


def test_equality_ignores_source(tmp_path: Path) -> None:
    '''Attaching sources of any size does not change patch equality or hashing.'''
    path = tmp_path / 'patch.bsdiff'
    path.write_bytes(encode(((2, 0, 0),), b'\x01\x01', b'', 2))
    with BSDiffPatch(path) as detached, BSDiffPatch(path, BytesIO(b'ab')) as attached, attached.with_source(BytesIO(b'a' * 64)) as larger:
        assert detached == attached == larger
        assert hash(detached) == hash(attached) == hash(larger)
        assert len({detached, attached, larger}) == 1


def test_seek_requires_source(tmp_path: Path) -> None:
    '''Seeking fails without an attached source and succeeds once one is attached.'''
    path = tmp_path / 'patch.bsdiff'
    path.write_bytes(encode(((2, 0, 0),), b'\x01\x01', b'', 2))
    with BSDiffPatch(path) as detached:
        with pytest.raises(OSError, match='No source file attached'):
            detached.seek(0)
        with detached.with_source(BytesIO(b'ab')) as attached:
            assert attached.seek(1) == 1


def _reference_add(a: bytes, b: bytes) -> bytes:
    '''Bytewise addition modulo 256, one byte at a time, as in the BSDIFF40 format.'''
    return bytes((x + y) & 0xff for x, y in zip(a, b, strict=True))


@pytest.mark.parametrize('a, b', (
    (b'', b''),
    (b'\xff', b'\x01'),
    (b'\x80', b'\x80'),
    (b'\xff' * 9, b'\xff' * 9),
    (b'\x7f\x80\xff\x00\x01', b'\x01\x80\x01\xff\x7f'),
    (bytes(range(256)), bytes(reversed(range(256)))),
    (bytes(range(256)) * 3, bytes((index * 37) & 0xff for index in range(768))),
))
def test_add_bytes(a: bytes, b: bytes) -> None:
    '''Block addition MUST match bytewise addition modulo 256, without carries between bytes.'''
    assert _add_bytes(a, b) == _reference_add(a, b)
    assert _add_bytes(bytearray(a), b) == _reference_add(a, b)


def test_apply_large_blocks(tmp_path: Path) -> None:
    '''Diff data added to partially overlapping source data MUST match bytewise addition across 64 KiB blocks.'''
    source = bytes((index * 13) & 0xff for index in range(0x18000))
    diff = bytes((index * 7 + 3) & 0xff for index in range(0x20000))
    path = tmp_path / 'large.bsdiff'
    path.write_bytes(encode(((len(diff), 0, 0),), diff, b'', len(diff)))
    expected = _reference_add(source + bytes(len(diff) - len(source)), diff)
    with BSDiffPatch(path, BytesIO(source)) as patch:
        assert patch.read() == expected
