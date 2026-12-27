# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.rom.optical.chd._native, and for its use by CHDFile.'''

from typing import TYPE_CHECKING
lazy import struct
lazy import sys

lazy from binascii import crc_hqx
lazy from dataclasses import replace
lazy from io import BytesIO
lazy from typing import cast

import pytest

from tests.helpers import requires_native
lazy import frit.core.rom.optical.chd._native as native_module

lazy from frit.core.rom.optical.chd._native import NativeHunks, decode_map_v5, extract_frames
lazy from frit.core.rom.optical.chd.file import (
    _MAP_CACHE,
    CHDError,
    CHDFile,
    CHDHeaderV5,
    ChecksumType,
    HunkStorage,
    _NativeHunkMap,
    read_header,
    write_chd,
)
lazy from frit.core.threads import reserve_threads, set_max_threads
lazy from frit.core.util import stream_lock

from .builder import V5Hunk, _Bits, build_legacy, build_v5, compressed_hunk, deflate

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence
    from typing import BinaryIO, Final, Self

    from frit.native.chd import ChdReader

HUNK: Final = 0x100


@pytest.fixture
def threads() -> Iterator[Callable[[int], None]]:
    '''Set the thread limit for a test, removing it again afterwards.'''
    yield set_max_threads
    set_max_threads(None)


@pytest.fixture
def spy(monkeypatch: pytest.MonkeyPatch) -> list[tuple[list[int], int]]:
    '''Record the arguments of every batch read.'''
    calls: list[tuple[list[int], int]] = []
    original = NativeHunks.read_many

    def read_many(self: NativeHunks, indices: Sequence[int], threads: int) -> list[bytes | None]:
        calls.append((list(indices), threads))
        return original(self, indices, threads)

    monkeypatch.setattr(NativeHunks, 'read_many', read_many)
    return calls


def without_native(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(native_module, '_load', lambda: None)
    _MAP_CACHE.clear()


def hunks(count: int) -> list[bytes]:
    return [bytes((index,)) * HUNK for index in range(count)]


def v5_file(entries: Sequence[V5Hunk], symbols: Sequence[int], *, cache_hunks: int = 16) -> CHDFile:
    data = build_v5(hunk_bytes=HUNK, unit_bytes=0x80, codecs=(b'zlib',), symbols=symbols, hunks=entries)
    return CHDFile(BytesIO(data), cache_hunks=cache_hunks)


def open_native(file: BinaryIO, *, hunk_bytes: int = 0x1000, parent: NativeHunks | None = None, has_parent: bool = False) -> NativeHunks | None:
    return NativeHunks.open(file, hunk_bytes=hunk_bytes, hunk_count=32, parent=parent, has_parent=has_parent)


def test_unavailable(chd_fixture: Callable[[str], BinaryIO], monkeypatch: pytest.MonkeyPatch) -> None:
    '''Without frit.native.chd, nothing MUST be opened, and CHDFile MUST still read hunks.'''
    monkeypatch.setitem(sys.modules, 'frit.native.chd', None)
    native_module._load.cache_clear()

    try:
        assert open_native(chd_fixture('dvd-zlib')) is None
        chd = CHDFile(chd_fixture('dvd-zlib'))
        assert chd._native is None
        assert len(chd.read_hunk(0)) == 0x1000
    finally:
        native_module._load.cache_clear()


@requires_native('chd')
def test_open(chd_fixture: Callable[[str], BinaryIO]) -> None:
    '''Files MUST only be opened when libchdr can read them and agrees with the parsed header.'''
    assert open_native(chd_fixture('dvd-zlib')) is not None
    assert open_native(chd_fixture('dvd-zlib'), hunk_bytes=0x800) is None
    assert open_native(BytesIO(bytes(0x1000))) is None


@requires_native('chd')
def test_source_uses_core_stream_lock(chd_fixture: Callable[[str], BinaryIO]) -> None:
    class LockedSource(BytesIO):
        __slots__ = ()

        def read(self: Self, size: int | None = -1) -> bytes:
            assert stream_lock(self).locked()
            return super().read(size)

        def seek(self: Self, offset: int, whence: int = 0) -> int:
            assert stream_lock(self).locked()
            return super().seek(offset, whence)

    source = LockedSource(chd_fixture('dvd-zlib').read())
    reader = open_native(source)
    assert reader is not None
    assert len(reader.read(0) or b'') == 0x1000


@requires_native('chd')
def test_parent(chd_fixture: Callable[[str], BinaryIO]) -> None:
    '''A CHD with a parent MUST only be opened along with its parent, and a parent MUST be ignored otherwise.'''
    parent = open_native(chd_fixture('dvd-parent'))
    assert parent is not None

    assert open_native(chd_fixture('dvd-child'), has_parent=True) is None
    assert open_native(chd_fixture('dvd-child'), parent=parent, has_parent=True) is not None
    assert open_native(chd_fixture('dvd-zlib'), parent=parent) is not None

    child = CHDFile(chd_fixture('dvd-child'), parent=CHDFile(chd_fixture('dvd-parent')))
    assert child._native is not None


@requires_native('chd')
def test_undecodable_hunk(chd_fixture: Callable[[str], BinaryIO]) -> None:
    '''A hunk libchdr cannot decode MUST be left to the Python codecs, which report the error.'''
    data = bytearray(chd_fixture('dvd-zlib').read())
    reference = CHDFile(BytesIO(bytes(data)))
    index = next(i for i, entry in enumerate(reference.hunk_map) if entry.storage is HunkStorage.COMPRESSED)
    entry = reference.hunk_map[index]
    data[entry.offset:entry.offset + entry.length] = bytes(entry.length)
    chd = CHDFile(BytesIO(bytes(data)))

    assert chd._native is not None
    assert chd._native.read(index) is None

    with pytest.raises(ValueError):
        chd.read_hunk(index)


@requires_native('chd')
@pytest.mark.parametrize('version', (3, 4))
def test_unverified_hunk(monkeypatch: pytest.MonkeyPatch, version: int) -> None:
    '''Data from libchdr that fails CRC-32 verification MUST be discarded in favor of the Python codecs.'''
    data = hunks(2)
    built = build_legacy(version, hunk_bytes=HUNK, hunks=[compressed_hunk(item) for item in data])
    calls: list[int] = []

    def wrong(_self: NativeHunks, hunk: int) -> bytes:
        calls.append(hunk)
        return bytes(HUNK)

    monkeypatch.setattr(NativeHunks, 'read', wrong)
    chd = CHDFile(BytesIO(built))

    assert all(entry.checksum_type is ChecksumType.CRC32 for entry in chd.hunk_map)
    assert chd.read_hunk(1) == data[1]
    assert calls == [1]


@pytest.mark.parametrize('available', (pytest.param(True, marks=requires_native('chd')), False))
@pytest.mark.parametrize('batch', (False, True))
def test_crc16_mismatch(threads: Callable[[int], None], monkeypatch: pytest.MonkeyPatch, available: bool, batch: bool) -> None:
    '''Version 5 hunks that do not match their CRC-16 MUST be rejected whether or not frit.native.chd is installed.'''
    if not available:
        without_native(monkeypatch)
    threads(2)
    data = hunks(2)
    entries = [V5Hunk(code=0, data=deflate(data[0]), plain=data[0]),
               V5Hunk(code=0, data=deflate(data[1]), plain=data[1], crc=crc_hqx(data[1], 0xffff) ^ 1)]
    chd = v5_file(entries, [0, 0])

    assert (chd._native is not None) is available
    if batch:
        with pytest.raises(CHDError, match='checksum'):
            chd.read_logical(0, 2 * HUNK)
    else:
        assert chd.read_hunk(0) == data[0]
        with pytest.raises(CHDError, match='checksum'):
            chd.read_hunk(1)


@requires_native('chd')
@pytest.mark.parametrize('name', ('cd', 'cd-cdzs', 'dvd-huff', 'dvd-lzma', 'dvd-zlib', 'dvd-child', 'raw-cdzl'))
def test_map(chd_fixture: Callable[[str], BinaryIO], monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    '''Compressed version 5 maps MUST be decoded natively, to the same entries as by the Python decoder.'''
    file = chd_fixture(name)
    header = read_header(file)
    assert isinstance(header, CHDHeaderV5)
    data = header._read_map_data(file)
    native = header._decode_map(data)
    assert isinstance(native, _NativeHunkMap)

    without_native(monkeypatch)
    expected = header._decode_map(data)
    assert isinstance(expected, tuple)
    assert tuple(native) == expected
    assert native[1:4] == expected[1:4]
    assert native[-1] is native[-1]


def map_data(tree: Sequence[int], body: Sequence[tuple[int, int]], *, length_bits: int = 24, offset: int = 0, crc: int = 0) -> bytes:
    '''Build a compressed version 5 map from the 4-bit fields of its Huffman tree and the fields that follow, given as value and width.'''
    bits = _Bits()
    for value in tree:
        bits.write(value, 4)
    for value, width in body:
        bits.write(value, width)
    encoded = bits.tobytes()
    return struct.pack('>I', len(encoded)) + offset.to_bytes(6, 'big') + struct.pack('>HBBBB', crc, length_bits, 8, 8, 0) + encoded


# A tree with a 4-bit code for each of the 16 symbols, in which symbol N has the code N.
_FLAT: Final = (4,) * 16
# The fields of a hunk compressed with the first codec, with a length of 1.
_HUNK: Final = ((1, 24), (0, 16))


@pytest.mark.parametrize('data, count', (
    pytest.param(map_data((1, 4, 15), ()), 1, id='run-exceeds-alphabet'),
    pytest.param(map_data((9,) + (4,) * 15, ()), 1, id='code-too-long'),
    pytest.param(map_data((2,) + (0,) * 15, ()), 1, id='incomplete-tree'),
    pytest.param(map_data((1, 1) * 16, ()), 1, id='overfull-tree'),
    pytest.param(map_data((1, 1) + (0,) * 15, ((0xff, 8),)), 1, id='invalid-code'),
    pytest.param(map_data(_FLAT, ((0, 4),)), 2, id='truncated'),
    pytest.param(map_data(_FLAT, ((0, 4), *_HUNK)), 1, id='checksum'),
    pytest.param(map_data(_FLAT, ((0, 4), (1, 25), (0, 16)), length_bits=25), 1, id='wide-length'),
    pytest.param(map_data(_FLAT, ((0, 4), *_HUNK), offset=(1 << 48) - 1), 1, id='large-offset'),
    pytest.param(map_data(_FLAT, ((14, 4),)), 1, id='entry-type'),
    pytest.param(map_data(_FLAT, ((1, 4), *_HUNK)), 1, id='undefined-codec'),
    pytest.param(map_data(_FLAT, ((0, 4), (7, 4), (1, 4), (8, 4), (0, 4), (1, 4)) + _HUNK * 23), 23, id='rle'),
))
def test_map_errors(monkeypatch: pytest.MonkeyPatch, data: bytes, count: int) -> None:
    '''Invalid maps MUST raise the same errors with and without frit.native.chd, which leaves maps it cannot represent to Python.'''
    header = CHDHeaderV5(
        version=5, codecs=('zlib',), hunk_bytes=HUNK, hunk_count=count, unit_bytes=0x80, logical_bytes=count * HUNK, meta_offset=0,
        sha1=None, raw_sha1=None, md5=None, parent_sha1=None, parent_md5=None, map_offset=0,
    )

    def outcome() -> object:
        try:
            return tuple(header.read_map(BytesIO(data)))
        except CHDError as exc:
            return str(exc)

    native = outcome()
    without_native(monkeypatch)
    assert outcome() == native


@pytest.mark.parametrize('data', (
    map_data(_FLAT, ((0, 4), (1, 25), (0, 16)), length_bits=25),
    map_data(_FLAT, ((0, 4), *_HUNK), offset=(1 << 48) - 1),
))
def test_map_unrepresentable(data: bytes) -> None:
    '''Maps that MAME could not hold in memory MUST be left to the Python decoder.'''
    assert decode_map_v5(data, hunk_count=1, hunk_bytes=HUNK, unit_bytes=0x80, codec_count=1) is None


def test_map_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Without frit.native.chd, maps MUST be left to the Python decoder, and frames MUST still be extracted.'''
    data = bytes(range(12))
    native = extract_frames(data, frame_size=6, offset=1, size=2)
    without_native(monkeypatch)

    assert decode_map_v5(b'', hunk_count=0, hunk_bytes=1, unit_bytes=1, codec_count=0) is None
    assert extract_frames(data, frame_size=6, offset=1, size=2) == native == bytes((1, 2, 7, 8))


@pytest.mark.parametrize(('frame_size', 'offset', 'size', 'error'), (
    (0, 0, 0, 'Invalid frame layout'),
    (-1, 0, 0, 'Invalid frame layout'),
    (4, -1, 0, 'Invalid frame layout'),
    (4, 0, -1, 'Invalid frame layout'),
    (4, 5, 0, 'Invalid frame layout'),
    (4, 3, 2, 'Invalid frame layout'),
    (4, 1, 2, 'Data does not contain whole frames'),
))
def test_extract_frames_invalid(
    monkeypatch: pytest.MonkeyPatch, frame_size: int, offset: int, size: int, error: str,
) -> None:
    with pytest.raises(ValueError, match=error):
        extract_frames(bytes(5), frame_size=frame_size, offset=offset, size=size)
    without_native(monkeypatch)
    with pytest.raises(ValueError, match=error):
        extract_frames(bytes(5), frame_size=frame_size, offset=offset, size=size)


@requires_native('chd')
@pytest.mark.parametrize(('count', 'expected_threads'), ((64, 1), (65, 2), (192, 3), (193, 4), (257, 4)))
def test_batch(
    threads: Callable[[int], None], spy: list[tuple[list[int], int]], count: int, expected_threads: int,
) -> None:
    '''Decode only the requested hunks, using one thread per group of 64 up to four.'''
    threads(8)
    data = hunks(min(count + 1, 256))
    data.extend(index.to_bytes(2, 'big') * (HUNK // 2) for index in range(len(data), count + 1))
    chd = v5_file([V5Hunk(code=0, data=deflate(item), plain=item) for item in data], [0] * len(data))

    assert chd.read_logical(0, count * HUNK) == b''.join(data[:count])
    assert spy == [(list(range(count)), expected_threads)]
    assert chd.read_logical((count - 1) * HUNK, 2 * HUNK) == b''.join(data[count - 1:])
    assert len(spy) == 1


@requires_native('chd')
def test_batch_shares_reserved_threads(threads: Callable[[int], None], spy: list[tuple[list[int], int]]) -> None:
    '''Batch reads MUST only use the threads that other callers have not reserved, and return them afterwards.'''
    threads(4)
    data = hunks(129)
    chd = v5_file([V5Hunk(code=0, data=deflate(item), plain=item) for item in data], [0] * len(data))

    with reserve_threads(2):
        assert chd.read_logical(0, len(data) * HUNK) == b''.join(data)

    assert spy == [(list(range(len(data))), 2)]

    with reserve_threads(3) as reservation:
        assert reservation.count == 3


@requires_native('chd')
def test_batch_single(threads: Callable[[int], None], spy: list[tuple[list[int], int]]) -> None:
    '''A single hunk MUST be read on its own, and a batch can include uncompressed hunks.'''
    threads(4)
    data = hunks(2)
    chd = v5_file([V5Hunk(code=0, data=deflate(data[0]), plain=data[0]), V5Hunk(code=4, data=data[1], plain=data[1])], [0, 4])

    assert chd.read_logical(0, 2 * HUNK) == b''.join(data)
    assert spy == [([0, 1], 1)]
    assert chd.read_logical(0, HUNK) == data[0]
    assert len(spy) == 1


@requires_native('chd')
def test_batch_references(threads: Callable[[int], None], spy: list[tuple[list[int], int]]) -> None:
    '''Hunks referring to compressed hunks MUST be decoded with them, and invalid references MUST be left to read_hunk().'''
    threads(2)
    data = hunks(2)
    entries = [V5Hunk(code=0, data=deflate(item), plain=item) for item in data] + [V5Hunk(code=5, value=1), V5Hunk(code=9, target=1)]
    chd = v5_file(entries, [0, 0, 5, 9])

    assert chd.read_logical(0, 4 * HUNK) == data[0] + data[1] * 3
    assert spy[0][0] == [0, 1]

    loop = v5_file([V5Hunk(code=0, data=deflate(data[0]), plain=data[0]), V5Hunk(code=5, value=1), V5Hunk(code=5, value=9)], [0, 5, 5])
    with pytest.raises(ValueError, match='self reference'):
        loop.read_logical(0, 2 * HUNK)
    with pytest.raises(ValueError, match='self reference'):
        loop.read_logical(2 * HUNK, HUNK)


@requires_native('chd')
def test_batch_reuses_referenced_sources(threads: Callable[[int], None], spy: list[tuple[list[int], int]]) -> None:
    '''A later batch MUST reuse sources decoded for other aliases in an earlier batch.'''
    threads(1)
    data = hunks(4)
    entries = [V5Hunk(code=0, data=deflate(item), plain=item) for item in data]
    entries.extend(V5Hunk(code=5, value=source) for source in (0, 1, 0, 2, 3))
    chd = v5_file(entries, [0] * 4 + [5] * 5, cache_hunks=2)

    assert chd.read_logical(4 * HUNK, 2 * HUNK) == data[0] + data[1]
    assert chd.read_logical(6 * HUNK, 3 * HUNK, partial=True) == data[0] + data[2] + data[3]
    assert [indices for indices, _ in spy] == [[0, 1], [2, 3]]
    assert tuple(chd._cache) == (2, 3)


@requires_native('chd')
@pytest.mark.parametrize('version', (3, 4))
def test_batch_crc32(threads: Callable[[int], None], monkeypatch: pytest.MonkeyPatch, version: int) -> None:
    '''Hunks with CRC-32 checksums MUST be verified after they are decoded, and those failing verification read again.'''
    threads(4)
    data = hunks(4)
    built = build_legacy(version, hunk_bytes=HUNK, hunks=[compressed_hunk(item) for item in data])
    assert CHDFile(BytesIO(built)).read_logical(0, 4 * HUNK) == b''.join(data)
    calls: list[list[int]] = []

    def wrong(_self: NativeHunks, indices: Sequence[int], _threads: int) -> list[bytes | None]:
        calls.append(list(indices))
        return [bytes(HUNK)] * (len(indices) - 1) + [None]

    monkeypatch.setattr(NativeHunks, 'read_many', wrong)
    chd = CHDFile(BytesIO(built))
    assert all(entry.checksum_type is ChecksumType.CRC32 for entry in chd.hunk_map)
    assert chd.read_logical(0, 4 * HUNK) == b''.join(data)
    assert calls == [[0, 1, 2, 3]]


@pytest.mark.parametrize('available', (pytest.param(True, marks=requires_native('chd')), False))
@pytest.mark.parametrize('partial', (False, True))
def test_corrupt_data(monkeypatch: pytest.MonkeyPatch, available: bool, partial: bool) -> None:
    '''Compressed data that cannot be decoded MUST raise CHDError whether or not frit.native.chd is installed.'''
    if not available:
        without_native(monkeypatch)
    plain = hunks(1)[0]
    chd = v5_file([V5Hunk(code=0, data=b'\xff' * 16, plain=plain)], [0])

    with pytest.raises(CHDError, match='Corrupt Deflate data') as raised:
        chd.read_hunk(0, partial=partial)

    assert isinstance(raised.value.__cause__, ValueError)


@requires_native('chd')
def test_batch_error(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Hunks MUST be read one at a time when the extension cannot read them together.'''
    from frit.native.chd import ChdError

    class Reader:
        '''A native reader that fails to read anything.'''
        __slots__ = ()

        def read_hunk(self: Self, index: int) -> bytes:
            raise ChdError(5, 'broken')

        def read_hunks(self: Self, indices: Sequence[int], *, threads: int) -> list[bytes | None]:
            raise ChdError(5, 'broken')

    data = hunks(3)
    chd = v5_file([V5Hunk(code=0, data=deflate(item), plain=item) for item in data], [0] * 3)
    monkeypatch.setattr(chd, '_native', NativeHunks(cast('ChdReader', Reader()), ChdError))
    assert chd.read_logical(0, 3 * HUNK) == b''.join(data)


@requires_native('chd')
def test_write_error(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Errors of the native writer MUST be raised as CHDError.'''
    from frit.native.chd import ChdError

    def fail(*_args: object, **_kwargs: object) -> None:
        raise ChdError(5, 'broken')

    loaded = native_module._load()
    assert loaded is not None
    monkeypatch.setattr(native_module, '_load', lambda: replace(loaded, write_chd=fail))

    with pytest.raises(CHDError, match='^broken$') as raised:
        write_chd(BytesIO(), BytesIO(bytes(HUNK)), logical_bytes=HUNK, hunk_bytes=HUNK, unit_bytes=HUNK)

    assert type(raised.value.__cause__) is ChdError
