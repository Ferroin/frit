# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Vectors based on the restored xdelta1/xd.ser and libedsio/default.c.

https://github.com/jmacd/xdelta/tree/main/xdelta1
Synthetic controls cover the historical compatibility decoder as well as
modern serialization. These patches operate on generic binary data.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.file', 'frit.core.file.patch', 'frit.core.file.patch.base',
    'frit.core.file.patch.exceptions', 'frit.core.file.patch.xdelta1',
    'frit.core.types.format', 'gzip', 'hashlib', 'io', 'json', 'pathlib', 'pytest', 'typing',
)

import gzip
import json

from hashlib import md5
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest

from frit.core.file import open_file
from frit.core.file.patch import REGISTRY
from frit.core.file.patch.base import CreatablePatch, PatchLimits
from frit.core.file.patch.exceptions import ApplyFailed, InvalidPatch, InvalidSource
from frit.core.file.patch.xdelta1 import XDelta1Patch
from frit.core.types.format import FormatMatch

if TYPE_CHECKING:
    from typing import Final

    from frit.core.types.file import RWBinaryFile


def uint(value: int) -> bytes:
    result = bytearray()
    while value >= 128:
        result.append((value & 127) | 128)
        value >>= 7
    return bytes((*result, value))


def digest(value: bytes) -> bytes:
    return md5(value, usedforsecurity=False).digest()


def wrap(control: bytes, data: bytes = b'!', version: int = 4, flags: int = 0, names: bytes = b'oldnew') -> bytes:
    magic = f'%XDZ00{version}%'.encode()
    if flags & 8:
        data, control = gzip.compress(data, mtime=0), gzip.compress(control, mtime=0)
    header = magic + flags.to_bytes(4, 'big') + bytes.fromhex('00030003') + bytes(16) + names
    return header + data + control + (len(header) + len(data)).to_bytes(4, 'big') + (magic if version != 2 else b'')


def control(
    records: tuple[tuple[int, int, int], ...] = ((1, 0, 3), (0, 0, 1)),
    sources: tuple[bytes, ...] | None = None, target: bytes = b'old!',
    has_data: int = 1,
) -> bytes:
    if sources is None:
        sources = (uint(4) + b'data' + digest(b'!') + uint(1) + b'\x01\x01',
                   uint(3) + b'old' + digest(b'old') + uint(3) + b'\x00\x00')
    return (bytes.fromhex('0000800300000000') + digest(target) + uint(len(target)) + bytes((has_data,)) + uint(len(sources))
            + b''.join(sources) + uint(len(records)) + b''.join(uint(x) for record in records for x in record))


def legacy(records: tuple[tuple[int, int], ...] = ((0, 3 << 6 | 2), (0, 1 << 6 | 3)), normalized: bool = False) -> bytes:
    return (bytes.fromhex('0000200300000000') + bytes((normalized,)) + uint(1)
            + digest(b'!') + digest(b'old!') + uint(4) + uint(1) + digest(b'old') * 2 + uint(3)
            + uint(len(records)) + b''.join(uint(x) for record in records for x in record))


@pytest.mark.parametrize('version', (2, 3, 4))
@pytest.mark.parametrize('compressed', (False, True))
def test_apply(version: int, compressed: bool, tmp_path: Path) -> None:
    path = tmp_path / 'patch.XDELTA'
    path.write_bytes(wrap(control() if version == 4 else legacy(), version=version, flags=8 if compressed else 0))
    source = BytesIO(b'old')
    source.seek(2)
    with XDelta1Patch(path, source) as patch:
        assert patch.read() == b'old!'
        patch.seek(1)
        assert patch.read(2) == b'ld'
        assert source.tell() == 2
        assert patch.verify()
        assert not patch.verify(BytesIO(b'bad'))
        assert not patch.verify(BytesIO(b''))
        assert patch.info['source_name'] == 'old'
        assert patch.info['target_name'] == 'new'
        assert patch.info['records'] == 2
        assert patch.info['patched_file_size'] == 4
        assert not isinstance(patch, CreatablePatch)
        target = BytesIO(b'stale trailing bytes')
        patch.apply(source, cast('RWBinaryFile', target))
        assert target.read() == b'old!'
        with XDelta1Patch(path) as duplicate:
            assert duplicate == patch
            assert hash(duplicate) == hash(patch)
            assert duplicate != object()
            assert not duplicate.verify()
        with (tmp_path / 'inplace').open('w+b') as inplace:
            inplace.write(b'old')
            patch.apply(cast('RWBinaryFile', inplace))
            inplace.seek(0)
            assert inplace.read() == b'old!'


@pytest.mark.parametrize('flag', (2, 4, 6, 16))
def test_unsupported_flags(flag: int, tmp_path: Path) -> None:
    path = tmp_path / 'bad.xdelta'
    path.write_bytes(wrap(control(), flags=flag))
    with pytest.raises(InvalidPatch):
        XDelta1Patch(path)


@pytest.mark.parametrize('data', (
    wrap(control())[:8], wrap(control())[:-1],
    wrap(control())[:-12] + bytes(4) + b'%XDZ004%',
    wrap(control())[:-12] + (0xffff).to_bytes(4, 'big') + b'%XDZ004%',
    wrap(control() + b'x'), wrap(b''), wrap(b'12345678'),
    wrap(control(records=((2, 0, 1),))),
    wrap(control(records=((1, 3, 1),))),
    wrap(control(records=())), wrap(control(records=((1, 0, 3), (1, 0, 3)))),
    wrap(control(has_data=0)), wrap(control(sources=())),
    wrap(control(), data=b'??'),
    wrap(legacy(normalized=True), version=2),
    wrap(legacy(records=((0, 0),)), version=3),
    wrap(legacy(records=((0, 1),)), version=3),
    wrap(legacy(records=((0, 3 << 6 | 16 | 2),)), version=3),
    wrap(control()[:-1] + b'\x80' * 5),
    wrap(control()[:-1] + b'\xff\xff\xff\xff\x10'),
    wrap(control(), flags=8)[:-13] + b'X' + b'%XDZ004%',
    wrap(control(), flags=8)[:40] + wrap(control(), flags=8)[41:],
))
def test_invalid(data: bytes, tmp_path: Path) -> None:
    path = tmp_path / 'bad.xdelta'
    path.write_bytes(data)
    with pytest.raises(InvalidPatch):
        XDelta1Patch(path)


@pytest.mark.parametrize('compressed', (False, True))
@pytest.mark.parametrize('limits', (
    PatchLimits(max_patch_size=0), PatchLimits(max_decoded_size=1),
    PatchLimits(max_output_size=3), PatchLimits(max_records=1), PatchLimits(max_metadata_size=2),
))
def test_limits(compressed: bool, limits: PatchLimits, tmp_path: Path) -> None:
    path = tmp_path / 'limit.xdelta'
    path.write_bytes(wrap(control(), flags=8 if compressed else 0))
    with pytest.raises(InvalidPatch, match='budget'):
        XDelta1Patch(path, limits=limits)


def test_checksums(tmp_path: Path) -> None:
    path = tmp_path / 'checksum.xdelta'
    path.write_bytes(wrap(control()))
    with pytest.raises(InvalidSource):
        XDelta1Patch(path, BytesIO(b'bad'))
    with XDelta1Patch(path) as patch:
        target = BytesIO(b'preserved')
        with pytest.raises(InvalidSource):
            patch.apply(BytesIO(b'bad'), cast('RWBinaryFile', target))
        assert target.getvalue() == b'preserved'
    path.write_bytes(wrap(control(target=b'bad!')))
    with XDelta1Patch(path) as patch:
        target = BytesIO(b'preserved')
        with pytest.raises(ApplyFailed):
            patch.apply(BytesIO(b'old'), cast('RWBinaryFile', target))
        assert target.getvalue() == b'preserved'
    path.write_bytes(wrap(control(), flags=1))
    with XDelta1Patch(path, BytesIO(b'bad')) as patch:
        assert patch.read() == b'bad!'
        assert not patch.info['checksums_enabled']
        assert not patch.verify(BytesIO(b''))


def test_sequential_and_empty(tmp_path: Path) -> None:
    path = tmp_path / 'sequential.xdelta1'
    sources = (uint(0) + digest(b'abcd') + uint(4) + b'\0\1',)
    path.write_bytes(wrap(control(((0, 999, 2), (0, 999, 2)), sources, b'abcd', 0), data=b''))
    with XDelta1Patch(path, BytesIO(b'abcd')) as patch:
        assert patch.read() == b'abcd'
    path.write_bytes(wrap(control((), (), b'', 0), data=b''))
    with XDelta1Patch(path, BytesIO()) as patch:
        assert patch.read() == b''
        patch.apply(BytesIO(), cast('RWBinaryFile', BytesIO()))


def test_detection_and_autopatch(tmp_path: Path) -> None:
    path = tmp_path / 'game.xdelta'
    path.write_bytes(wrap(control()))
    assert REGISTRY['xdelta1'] is XDelta1Patch
    assert REGISTRY['xdelta'] is XDelta1Patch
    assert XDelta1Patch._match_format(path) == FormatMatch.FULL_MATCH
    assert XDelta1Patch._match_format(path, ignore_extensions=True) == FormatMatch.STRUCTURE_MATCH
    info = open_file(path)
    info.file.seek(5)
    assert XDelta1Patch._match_format(info) == FormatMatch.FULL_MATCH
    assert info.file.tell() == 5
    rom = tmp_path / 'game.bin'
    rom.write_bytes(b'old')
    loaded = open_file(rom, autopatch=True)
    assert loaded.file.read() == b'old!'
    assert isinstance(loaded.patches[0], XDelta1Patch)
    skipped = open_file(rom, autopatch=True, skip_patch_formats=('xdelta',))
    assert skipped.file.read() == b'old'
    path.write_bytes(b'invalid')
    assert XDelta1Patch._match_format(path) == FormatMatch.NO_MATCH
    assert XDelta1Patch._match_format(open_file(path)) == FormatMatch.NO_MATCH


@pytest.mark.parametrize('sources', (
    (uint(0) + bytes(16) + uint(0) + b'\0\0',) * 2,
    (uint(0) + bytes(16) + uint(0) + b'\1\0',) * 2,
))
def test_multiple_sources(sources: tuple[bytes, ...], tmp_path: Path) -> None:
    path = tmp_path / 'multiple.xdelta'
    path.write_bytes(wrap(control((), sources, b'', int(sources[0][-2] != 0)), data=b''))
    with pytest.raises(InvalidPatch, match='multiple input'):
        XDelta1Patch(path)


@pytest.mark.parametrize('suffix', (b'', b'trailing', bytes(70000)))
def test_gzip_framing(suffix: bytes, tmp_path: Path) -> None:
    path = tmp_path / 'gzip.xdelta'
    packed = gzip.compress(b'!', mtime=0)
    packed = packed[:-1] if not suffix else packed + suffix
    path.write_bytes(wrap(gzip.compress(control(), mtime=0), data=packed, flags=0))
    raw = bytearray(path.read_bytes())
    raw[11] = 8
    path.write_bytes(raw)
    with pytest.raises(InvalidPatch, match='gzip'):
        XDelta1Patch(path)


def test_large_compressed_payload(tmp_path: Path) -> None:
    path = tmp_path / 'large.xdelta'
    payload = b'A' * 200000
    sources = (uint(0) + digest(payload) + uint(len(payload)) + b'\1\1',)
    path.write_bytes(wrap(control(((0, 0, len(payload)),), sources, payload), data=payload, flags=8))
    with XDelta1Patch(path, BytesIO()) as patch:
        assert patch.read() == payload


def test_metadata_limit(tmp_path: Path) -> None:
    path = tmp_path / 'metadata.xdelta'
    sources = (uint(4) + b'name' + digest(b'') + uint(0) + b'\0\0',)
    path.write_bytes(wrap(control((), sources, b'', 0), data=b''))
    with pytest.raises(InvalidPatch, match='metadata'):
        XDelta1Patch(path, limits=PatchLimits(max_metadata_size=3))


def test_upstream_vectors(tmp_path: Path) -> None:
    vectors = json.loads(Path(__file__).with_name('xdelta1_vectors.json').read_text())['vectors']
    for vector in vectors:
        path = tmp_path / 'upstream.xdelta'
        path.write_bytes(bytes.fromhex(vector['patch']))
        with XDelta1Patch(path, BytesIO(bytes.fromhex(vector['source']))) as patch:
            assert patch.read() == bytes.fromhex(vector['target']), vector['description']
