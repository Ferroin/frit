# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''RUP vectors follow the original NINJA 2.0 wire specification.

https://github.com/vector-man/ninja2/blob/master/README
The 2048-byte metadata size follows the field lengths and original tool,
with user-confirmed precedence over the README’s 1024-byte summary.
Synthetic payloads exercise generic binary transformations, not ROM parsing.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.file', 'frit.core.file.patch.exceptions', 'frit.core.file.patch.rup',
    'frit.core.types.format', 'io', 'json', 'pathlib', 'pytest', 'tests.core.file.patch.helpers', 'typing',
)

import json

from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest

from frit.core.file import open_file
from frit.core.file.patch.exceptions import ApplyFailed, InvalidPatch, InvalidSource
from frit.core.file.patch.rup import RUPPatch
from frit.core.types.format import FormatMatch

from .helpers import rup_entry as entry, rup_header as header

if TYPE_CHECKING:
    from typing import Final

    from frit.core.types.file import RWBinaryFile


@pytest.mark.parametrize('source, target', (
    (b'', b''), (b'', b'new'), (b'old', b''), (b'abc', b'xyz'),
    (b'abc', b'ABCxyz'), (b'ABCxyz', b'abc'), (b'abc', b'abc'),
    (bytes(range(256)) * 2, b'x' * 512),
))
@pytest.mark.parametrize('reverse', (False, True))
def test_apply(source: bytes, target: bytes, reverse: bool, tmp_path: Path) -> None:
    path = tmp_path / 'example.rup'
    path.write_bytes(header() + entry(source, target) + b'\0')
    left, right = (target, source) if reverse else (source, target)
    stream = BytesIO(left)
    stream.seek(min(1, len(left)))
    position = stream.tell()
    with RUPPatch(path, stream) as patch:
        assert patch.size == len(right)
        assert patch.verify()
        assert patch.read() == right
        assert stream.tell() == position
        patch.seek(0)
        assert patch.read(1) == right[:1]
        assert patch.metadata['author'] == 'Author'
        assert patch.metadata['description'] == 'a\nb'
        assert patch.text_encoding == 1
        assert patch.info['author'] == 'Author'
        assert json.loads(patch.json)['files'][0]['source_size'] == len(source)
        assert patch.files[0].rom_type == 0
        with RUPPatch(path) as duplicate:
            assert duplicate == patch
            assert hash(duplicate) == hash(patch)
            assert duplicate != object()
            assert not duplicate.verify()
        output = BytesIO(b'stale bytes')
        patch.apply(stream, cast('RWBinaryFile', output))
        assert output.read() == right
        with (tmp_path / 'inplace').open('w+b') as inplace:
            inplace.write(left)
            patch.apply(cast('RWBinaryFile', inplace))
            inplace.seek(0)
            assert inplace.read() == right


def test_multifile_and_detection(tmp_path: Path) -> None:
    path = tmp_path / 'patch.unknown'
    path.write_bytes(header(0) + entry(b'abc', b'ABC', b'../first') + entry(b'xyz', b'XYZmore', b'second') + b'\0')
    assert RUPPatch._match_format(path) == FormatMatch.STRUCTURE_MATCH
    info = open_file(path)
    try:
        info.file.seek(5)
        assert RUPPatch._match_format(info) == FormatMatch.STRUCTURE_MATCH
        assert info.file.tell() == 5
        with RUPPatch(info) as patch:
            assert patch.size is None
            assert tuple(file.name for file in patch.files) == ('../first', 'second')
            assert patch.text_encoding == 0
            assert not patch.verify(BytesIO(b'bad'))
            with pytest.raises(InvalidSource):
                patch.apply(BytesIO(b'bad'), cast('RWBinaryFile', BytesIO()))
    finally:
        info.file.close()
    with RUPPatch(path, BytesIO(b'xyz')) as patch:
        assert patch.read() == b'XYZmore'
    with RUPPatch(path, BytesIO(b'XYZmore')) as patch:
        assert patch.read() == b'xyz'
    with pytest.raises(InvalidSource):
        RUPPatch(path, BytesIO(b'bad'))
    path.write_bytes(b'bad')
    assert RUPPatch._match_format(path) == FormatMatch.NO_MATCH


@pytest.mark.parametrize('payload', (
    b'NINJA2', b'NINJA2\x02', header() + b'\0', header() + b'\x03', header() + b'\x02',
    header() + b'\x01\xff', header() + b'\x01\x08' + b'\xff' * 8, header() + b'\x01\0\x0a',
    header()[:7] + b'\xff' + header()[8:] + b'\0',
    header() + b'\x01\x01\x01\xff',
    header() + entry(b'a', b'b')[:-1],
    header() + entry(b'a', b'bb').replace(b'A\x01\x01', b'M\x01\x01') + b'\0',
    header() + entry(b'a', b'bb').replace(b'A\x01\x01\x9d', b'A\x00') + b'\0',
    header() + entry(b'a', b'b') + b'\x02\x01\x01\x01\x01x\0',
    header() + entry(b'a', b'b') + b'\0junk',
))
def test_invalid(payload: bytes, tmp_path: Path) -> None:
    path = tmp_path / 'bad.rup'
    path.write_bytes(payload)
    with pytest.raises(InvalidPatch):
        RUPPatch(path)


def test_bad_output_checksum(tmp_path: Path) -> None:
    path = tmp_path / 'corrupt.rup'
    payload = bytearray(header() + entry(b'a', b'b') + b'\0')
    payload[-2] ^= 1
    path.write_bytes(payload)
    with RUPPatch(path) as patch:
        output = BytesIO(b'untouched')
        with pytest.raises(ApplyFailed):
            patch.apply(BytesIO(b'a'), cast('RWBinaryFile', output))
        assert output.getvalue() == b'untouched'


@pytest.mark.parametrize('kind', range(10))
def test_normalized_types(kind: int, tmp_path: Path) -> None:
    path = tmp_path / 'typed.rup'
    path.write_bytes(header() + entry(b'raw', b'new', kind=kind) + b'\0')
    with RUPPatch(path, BytesIO(b'raw')) as patch:
        assert patch.read() == b'new'


def test_explicit_entry_selection(tmp_path: Path) -> None:
    path = tmp_path / 'ambiguous.rup'
    path.write_bytes(header() + entry(b'abc', b'ONE', b'first') + entry(b'abc', b'TWO', b'second') + b'\0')
    with pytest.raises(InvalidSource, match='Ambiguous'):
        RUPPatch(path, BytesIO(b'abc'))
    with RUPPatch(path) as patch:
        assert not patch.verify(BytesIO(b'abc'))
    for selector in (1, 'second'):
        with RUPPatch(path, BytesIO(b'abc'), entry=selector) as patch:
            assert patch.read() == b'TWO'
            with patch.with_source(BytesIO(b'TWO')) as reverse:
                assert reverse.read() == b'abc'
    for selector in (-1, 2, 'missing'):
        with pytest.raises(InvalidPatch):
            RUPPatch(path, entry=selector)
    path.write_bytes(header() + entry(b'abc', b'ONE', b'same') + entry(b'abc', b'TWO', b'same') + b'\0')
    with pytest.raises(InvalidPatch, match='ambiguous'):
        RUPPatch(path, entry='same')
    with RUPPatch(path, BytesIO(b'abc'), entry=1) as patch:
        assert patch.read() == b'TWO'


def test_independent_reference_vectors(tmp_path: Path) -> None:
    '''Read and reverse fixtures generated and verified by RomPatcher.js.'''
    vectors = json.loads(Path(__file__).with_name('rup_vectors.json').read_text())['vectors']
    for vector in vectors:
        path = tmp_path / f'{vector["name"]}.rup'
        path.write_bytes(bytes.fromhex(vector['patch']))
        source, target = bytes.fromhex(vector['source']), bytes.fromhex(vector['target'])
        with RUPPatch(path, BytesIO(source)) as patch:
            assert patch.read() == target
        with RUPPatch(path, BytesIO(target)) as patch:
            assert patch.read() == source


def test_shared_normalization_candidates(tmp_path: Path) -> None:
    path = tmp_path / 'normalized-entries.rup'
    path.write_bytes(header() + entry(b'zzzz', b'ZZZZ', kind=1) + entry(b'abcd', b'ABCD', kind=1) + b'\0')
    source = BytesIO(b'NES\x1a' + bytes(12) + b'abcd')
    source.seek(2)
    with RUPPatch(path, source) as patch:
        assert source.tell() == 2
        assert patch.read() == b'NES\x1a' + bytes(12) + b'ABCD'
    with RUPPatch(path) as patch:
        assert not patch.verify(BytesIO(b'UNIF'))


def test_equality_ignores_source(tmp_path: Path) -> None:
    '''Attaching a source, in either direction, does not change patch equality or hashing.'''
    path = tmp_path / 'patch.rup'
    path.write_bytes(header() + entry(b'abc', b'xyzw') + b'\0')
    with RUPPatch(path) as detached, RUPPatch(path, BytesIO(b'abc')) as attached, attached.with_source(BytesIO(b'xyzw')) as reverse:
        assert detached == attached == reverse
        assert hash(detached) == hash(attached) == hash(reverse)
        assert len({detached, attached, reverse}) == 1


def test_seek_requires_source(tmp_path: Path) -> None:
    '''Seeking fails without an attached source and succeeds once one is attached.'''
    path = tmp_path / 'patch.rup'
    path.write_bytes(header() + entry(b'abc', b'xyzw') + b'\0')
    with RUPPatch(path) as detached:
        with pytest.raises(OSError, match='No source file attached'):
            detached.seek(0)
        with detached.with_source(BytesIO(b'abc')) as attached:
            assert attached.seek(1) == 1


@pytest.mark.parametrize('reverse', (False, True))
def test_apply_large_entries(reverse: bool, tmp_path: Path) -> None:
    '''XOR and overflow data spanning several blocks MUST be applied exactly.'''
    source = bytes((index * 13) & 0xff for index in range(0x18001))
    target = bytes((index * 7 + 3) & 0xff for index in range(0x2a003))
    path = tmp_path / 'large.rup'
    path.write_bytes(header() + entry(source, target) + b'\0')
    left, right = (target, source) if reverse else (source, target)
    with RUPPatch(path, BytesIO(left)) as patch:
        assert patch.read() == right
