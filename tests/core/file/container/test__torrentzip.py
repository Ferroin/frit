# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for writing TorrentZip and RVZSTD archives.

   The expected structure of the archives is taken from the TorrentZip
   specification as documented by Igir (https://igir.io/misc/torrentzip/),
   which also covers RVZSTD, and from the RVZSTD specification of RomVault
   (https://wiki.romvault.com/doku.php?id=rvzstd), and is checked by a
   parser written from those documents rather than from the writer.

   Writing these archives requires frit.native.zip, so the tests that
   write them use it, and the remaining tests cover the behavior without
   it.'''

from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Final, Self
lazy import random
lazy import struct
lazy import sys
lazy import zlib

lazy from compression import zstd
lazy from io import BytesIO
lazy from threading import Barrier, get_ident
lazy from zipfile import ZipFile

import pytest

from frit.core.file.container._torrentzip import RVZSTD, TORRENTZIP, TorrentZipWriter, Variant
from tests.helpers import requires_native
lazy import frit.core.file.container._torrentzip as torrentzip

lazy from frit.core.file.container.zip import Zip
lazy from frit.core.file.exceptions import ContainerError
lazy from frit.core.file.node import observe_creation
lazy from frit.core.file.tempfile import SpooledCompressedTempFile
lazy from frit.core.threads import reserve_threads, set_max_threads

if TYPE_CHECKING:
    from collections.abc import Generator, Iterable
    from pathlib import Path

    from frit.core.types.file import ROBinaryFile

LIMIT_32: Final = 0xFFFF_FFFF
LIMIT_16: Final = 0xFFFF
VARIANTS: Final = {'torrentzip': TORRENTZIP, 'rvzstd': RVZSTD}


@dataclass(frozen=True, slots=True, kw_only=True)
class Spec:
    '''The values that differ between the two formats, from the tables of the specification.'''
    prefix: bytes
    time: int
    date: int


SPEC: Final = {
    'torrentzip': Spec(prefix=b'TORRENTZIPPED-', time=48128, date=8600),
    'rvzstd': Spec(prefix=b'RVZSTD-', time=0, date=0),
}


@dataclass(frozen=True, slots=True, kw_only=True)
class Member:
    '''A member of a parsed archive.'''
    name: bytes
    version: int
    flags: int
    method: int
    crc: int
    size: int
    compressed_size: int
    offset: int
    data: bytes


def zip64_fields(extra: bytes) -> tuple[int, ...]:
    '''Parse an extra field that consists of exactly one Zip64 record.'''
    if not extra:
        return ()

    header, size = struct.unpack_from('<HH', extra)
    assert header == 0x0001
    assert size == len(extra) - 4
    assert size % 8 == 0

    return struct.unpack_from(f'<{size // 8}Q', extra, 4)


def parse(data: bytes, kind: str, *, limit_32: int = LIMIT_32, limit_16: int = LIMIT_16) -> list[Member]:
    '''Parse an archive, asserting that it follows the specification.

       The central directory is parsed first, as it is the only place that
       records the sizes of members whose compressed size alone reaches the
       limit. The limits at which Zip64 records are required can be lowered
       to exercise them with small archives.'''
    spec = SPEC[kind]
    comment_length = len(spec.prefix) + 8
    end_position = len(data) - 22 - comment_length
    (signature, disk, start_disk, disk_count, count, central_size, central_start, length) = struct.unpack_from('<IHHHHIIH', data, end_position)

    assert (signature, disk, start_disk, length) == (0x0605_4B50, 0, 0, comment_length)
    assert disk_count == count

    if data[end_position - 20:end_position - 16] == b'PK\x06\x07':
        locator = struct.unpack_from('<IIQI', data, end_position - 20)
        assert locator == (0x0706_4B50, 0, end_position - 76, 1)
        record = struct.unpack_from('<IQHHIIQQQQ', data, end_position - 76)
        assert record[:6] == (0x0606_4B50, 44, 45, 45, 0, 0)
        assert record[6] == record[7]
        count, central_size, central_start, masked = record[6], record[8], record[9], (count, central_size, central_start)
        assert masked[0] == (LIMIT_16 if count >= limit_16 else count)
        assert masked[1] == (LIMIT_32 if central_size >= limit_32 else central_size)
        assert masked[2] == (LIMIT_32 if central_start >= limit_32 else central_start)
        assert central_size >= limit_32 or central_start >= limit_32 or count >= limit_16
        assert central_start + central_size == end_position - 76
    else:
        assert central_size < limit_32 and central_start < limit_32 and count < limit_16
        assert central_start + central_size == end_position

    directory = data[central_start:central_start + central_size]
    assert data[end_position + 22:] == spec.prefix + f'{zlib.crc32(directory):08X}'.encode('ascii')

    entries = []
    position = central_start

    for _ in range(count):
        (signature, made_by, version, flags, method, time, date, crc, csize, usize, name_length, extra_length, file_comment_length, disk,
         internal, external, offset) = struct.unpack_from('<IHHHHHHIIIHHHHHII', data, position)
        name = data[position + 46:position + 46 + name_length]
        zip64 = list(zip64_fields(data[position + 46 + name_length:position + 46 + name_length + extra_length]))

        assert signature == 0x0201_4B50
        assert made_by == 0
        assert (file_comment_length, disk, internal, external) == (0, 0, 0, 0)
        assert (time, date) == (spec.time, spec.date)
        assert flags in (0x0002, 0x0802)
        # Each value that reaches the limit has its own field in the Zip64 record, in this order.
        size = zip64.pop(0) if usize == LIMIT_32 else usize
        compressed_size = zip64.pop(0) if csize == LIMIT_32 else csize
        local_offset = zip64.pop(0) if offset == LIMIT_32 else offset
        assert zip64 == []
        assert (usize == LIMIT_32) == (size >= limit_32)
        assert (csize == LIMIT_32) == (compressed_size >= limit_32)
        assert (offset == LIMIT_32) == (local_offset >= limit_32)
        entries.append((name, version, flags, method, crc, size, compressed_size, local_offset, extra_length > 0))
        position += 46 + name_length + extra_length

    members = []
    position = 0

    for name, version, flags, method, crc, size, compressed_size, offset, central_zip64 in entries:
        assert offset == position, 'members MUST be stored contiguously in the order of the central directory'
        (signature, local_version, local_flags, local_method, time, date, local_crc, csize, usize, name_length, extra_length) = struct.unpack_from(
            '<IHHHHHIIIHH', data, position)
        local_name = data[position + 30:position + 30 + name_length]
        fields = zip64_fields(data[position + 30 + name_length:position + 30 + name_length + extra_length])

        assert signature == 0x0403_4B50
        assert (local_flags, local_method, time, date, local_crc, local_name) == (flags, method, spec.time, spec.date, crc, name)
        assert not flags & 0x0008, 'data descriptors are not used'
        # Both sizes are masked if either reaches the limit, but the local Zip64 record is only present for the uncompressed size.
        assert (csize, usize) == ((LIMIT_32, LIMIT_32) if size >= limit_32 or compressed_size >= limit_32 else (compressed_size, size))
        assert fields == (((size, compressed_size) + ((offset,) if offset >= limit_32 else ())) if size >= limit_32 else ())
        # The version needed in each header accounts for the Zip64 record in that header only.
        base = 63 if kind == 'rvzstd' and size else 20
        assert local_version == (max(base, 45) if fields else base)
        assert version == (max(base, 45) if central_zip64 else base)

        start = position + 30 + name_length + extra_length
        members.append(Member(
            name=name,
            version=local_version,
            flags=flags,
            method=method,
            crc=crc,
            size=size,
            compressed_size=compressed_size,
            offset=offset,
            data=data[start:start + compressed_size],
        ))
        position = start + compressed_size

    assert position == central_start

    return members


def check_member(member: Member, kind: str, name: str, contents: bytes) -> None:
    '''Assert that a parsed member holds the given contents as the specification requires.'''
    utf8 = any(ord(x) > 0x7F and x not in CP437_CHARACTERS for x in name)
    assert member.name == name.encode('utf-8' if utf8 else 'cp437')
    assert member.flags == (0x0802 if utf8 else 0x0002)
    assert member.crc == zlib.crc32(contents)
    assert member.size == len(contents)

    if kind == 'torrentzip':
        assert member.method == 8
        assert member.version in (20, 45)
        assert zlib.decompress(member.data, -15) == contents

        # The output of zlib 1.1.3, which the specification requires, is reproduced by later releases of zlib, but not by zlib-ng.
        if 'zlib-ng' not in zlib.ZLIB_RUNTIME_VERSION:
            compressor = zlib.compressobj(9, zlib.DEFLATED, -15)
            assert member.data == compressor.compress(contents) + compressor.flush()
    elif contents:
        assert member.method == 93
        assert member.version == 63
        assert zstd.decompress(member.data) == contents
        assert zstd.get_frame_info(member.data).decompressed_size is None
    else:
        assert member.method == 0
        assert member.version == 20
        assert member.data == b''


# The characters outside of ASCII that code page 437 can represent.
CP437_CHARACTERS: Final = frozenset(bytes(range(0x80, 0x100)).decode('cp437'))


def write(path: Path, variant: Variant, members: Iterable[tuple[str, bytes]]) -> bytes:
    '''Write an archive with the given members, in order, and return its contents.'''
    writer = TorrentZipWriter(path, variant)

    for name, contents in members:
        writer.add(name, BytesIO(contents))

    writer.close()
    return path.read_bytes()


MEMBERS: Final = (
    ('b.bin', b'second member' * 100),
    ('A.bin', b'first member'),
    ('a/nested.bin', bytes(range(256)) * 1000),
    ('zero.bin', b''),
    ('café.bin', b'code page 437'),
    ('日本.bin', b'UTF-8'),
)


@requires_native('zip')
@pytest.mark.parametrize('kind', ('torrentzip', 'rvzstd'))
def test_structure(kind: str, tmp_path: Path) -> None:
    '''Archives MUST follow the specification, with members sorted by lowercase name.'''
    data = write(tmp_path / 'test.zip', VARIANTS[kind], MEMBERS)
    members = parse(data, kind)
    expected = sorted(MEMBERS, key=lambda x: x[0].lower())

    assert len(members) == len(expected)

    for member, (name, contents) in zip(members, expected):
        check_member(member, kind, name, contents)

    with ZipFile(tmp_path / 'test.zip') as archive:
        assert {name: archive.read(name) for name in archive.namelist()} == dict(MEMBERS)
        assert archive.testzip() is None


@requires_native('zip')
@pytest.mark.parametrize('kind', ('torrentzip', 'rvzstd'))
def test_empty(kind: str, tmp_path: Path) -> None:
    '''An archive without members MUST consist of the end of central directory record with the checksum of no data.'''
    data = write(tmp_path / 'test.zip', VARIANTS[kind], ())

    assert parse(data, kind) == []
    assert data.endswith(SPEC[kind].prefix + b'00000000')


@requires_native('zip')
@pytest.mark.parametrize('kind', ('torrentzip', 'rvzstd'))
def test_deterministic(kind: str, tmp_path: Path) -> None:
    '''The archive MUST NOT depend on the order in which members are added, or on how their data is read.'''
    first = write(tmp_path / 'first.zip', VARIANTS[kind], MEMBERS)
    second = write(tmp_path / 'second.zip', VARIANTS[kind], reversed(MEMBERS))

    assert first == second


@requires_native('zip')
@pytest.mark.parametrize('kind', ('torrentzip', 'rvzstd'))
def test_case_order(kind: str, tmp_path: Path) -> None:
    '''Names that differ only in case MUST be ordered after other names by lowercase name, and among themselves deterministically.'''
    members = (('b', b'1'), ('B', b'2'), ('a', b'3'), ('C', b'4'), ('_', b'5'))
    first = parse(write(tmp_path / 'first.zip', VARIANTS[kind], members), kind)
    second = parse(write(tmp_path / 'second.zip', VARIANTS[kind], reversed(members)), kind)

    # '_' sorts after uppercase letters, but before lowercase ones.
    assert [x.name for x in first] == [x.name for x in second] == [b'_', b'a', b'B', b'b', b'C']


@requires_native('zip')
@pytest.mark.parametrize('kind', ('torrentzip', 'rvzstd'))
def test_utf16_order(kind: str, tmp_path: Path) -> None:
    '''Names MUST be compared by UTF-16 code units, which sorts characters outside of the BMP before the end of the BMP.'''
    members = (('￠', b'1'), ('\U0001F600', b'2'))
    parsed = parse(write(tmp_path / 'test.zip', VARIANTS[kind], members), kind)

    assert [x.name for x in parsed] == ['\U0001F600'.encode('utf-8'), '￠'.encode('utf-8')]


@requires_native('zip')
@pytest.mark.parametrize('kind', ('torrentzip', 'rvzstd'))
def test_directories(kind: str, tmp_path: Path) -> None:
    '''Directories MUST only have entries when nothing else implies them, which MUST be empty, and `\\` MUST be replaced by `/`.'''
    members = (('a\\', b''), ('a\\b\\c.bin', b'data'), ('a/b/', b''), ('empty/', b''), ('x/y/', b''), ('x/', b''))
    parsed = parse(write(tmp_path / 'test.zip', VARIANTS[kind], members), kind)

    assert [x.name for x in parsed] == [b'a/b/c.bin', b'empty/', b'x/y/']

    for member, name, contents in zip(parsed, ('a/b/c.bin', 'empty/', 'x/y/'), (b'data', b'', b'')):
        check_member(member, kind, name, contents)


@requires_native('zip')
@pytest.mark.parametrize('kind', ('torrentzip', 'rvzstd'))
@pytest.mark.parametrize('position', (0, 1))
def test_zip64(kind: str, position: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Zip64 records MUST be used exactly where sizes, offsets, or counts reach their limits.

       The limits are lowered so that small archives reach them. The
       first member is placed before or after one that pushes its offset
       over the limit, and the later members exceed the limit in their
       uncompressed size, in their compressed size, or not at all.'''
    limit = 0x200
    monkeypatch.setattr(torrentzip, '_LIMIT_32', limit)
    monkeypatch.setattr(torrentzip, '_LIMIT_16', 3)
    members = [
        ('1.bin', bytes(range(256)) * 4),
        ('2.bin', b'\0' * limit),
        ('3.bin', b''),
        ('4.bin', b'small'),
    ]

    if position:
        # Random data is incompressible, so this also reaches the limit in its compressed size.
        members.insert(0, ('0.bin', random.Random(0).randbytes(limit + 0x100)))

    data = write(tmp_path / 'test.zip', VARIANTS[kind], members)
    parsed = parse(data, kind, limit_32=limit, limit_16=3)

    for member, (name, contents) in zip(parsed, members):
        check_member(member, kind, name, contents)


@requires_native('zip')
@pytest.mark.parametrize('kind', ('torrentzip', 'rvzstd'))
def test_zip64_compressed_size(kind: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A member whose compressed size alone reaches the limit MUST have both sizes masked in its local header without a Zip64 record.'''
    limit = 0x100
    monkeypatch.setattr(torrentzip, '_LIMIT_32', limit)
    contents = random.Random(0).randbytes(limit - 1)
    data = write(tmp_path / 'test.zip', VARIANTS[kind], (('random.bin', contents),))
    (member,) = parse(data, kind, limit_32=limit)

    assert member.compressed_size >= limit
    assert struct.unpack_from('<II', data, 18) == (LIMIT_32, LIMIT_32)


@requires_native('zip')
@pytest.mark.parametrize('offset_from_end', (
    pytest.param(0x2D, id='locator-disk-count'),
    pytest.param(0x35, id='record-offset-out-of-bounds'),
    pytest.param(0x38, id='record-offset-misaligned'),
    pytest.param(0x41, id='central-directory-offset'),
    pytest.param(0x64, id='central-directory-disk'),
))
def test_bad_zip64_marker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, offset_from_end: int) -> None:
    '''A malformed ZIP64 footer MUST invalidate the TorrentZip marker.'''
    monkeypatch.setattr(torrentzip, '_LIMIT_16', 1)
    data = bytearray(write(tmp_path / 'test.zip', TORRENTZIP, (('chip', b'data'),)))
    assert torrentzip.has_torrentzip_comment(BytesIO(data))

    data[-offset_from_end] ^= 1
    assert not torrentzip.has_torrentzip_comment(BytesIO(data))


@requires_native('zip')
@pytest.mark.parametrize('short_read', (1, 2, 3, 4))
def test_truncated_torrentzip_marker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, short_read: int) -> None:
    '''If a ZIP64 marker or its central directory is truncated during reading, report no match.'''
    class ShortRead(BytesIO):
        __slots__ = ('reads',)
        reads: int

        def read(self: Self, size: int | None = -1, /) -> bytes:
            self.reads += 1
            if self.reads == short_read:
                return b''
            return super().read(size)

    monkeypatch.setattr(torrentzip, '_LIMIT_16', 1)
    data = write(tmp_path / 'test.zip', TORRENTZIP, (('chip', b'data'),))
    stream = ShortRead(data)
    stream.reads = 0

    assert not torrentzip.has_torrentzip_comment(stream)


def test_missing_torrentzip_footer() -> None:
    '''A short file or a ZIP64 marker without a locator MUST be rejected.'''
    assert not torrentzip.has_torrentzip_comment(BytesIO(b''))
    footer = struct.pack('<4s4H2IH', b'PK\x05\x06', 0, 0, LIMIT_16, LIMIT_16, LIMIT_32, LIMIT_32, 22)
    assert not torrentzip.has_torrentzip_comment(BytesIO(footer + b'TORRENTZIPPED-00000000'))


@requires_native('zip')
@pytest.mark.parametrize('name', ('', '/', '//'))
def test_invalid_name(name: str, tmp_path: Path) -> None:
    '''Members without a name MUST be rejected, and the archive MUST NOT be written.'''
    writer = TorrentZipWriter(tmp_path / 'test.zip', TORRENTZIP)

    with pytest.raises(ValueError, match='Invalid archive member name'):
        writer.add(name, BytesIO(b''))

    writer.close()
    assert (tmp_path / 'test.zip').read_bytes() == b''


@requires_native('zip')
def test_duplicate_name(tmp_path: Path) -> None:
    '''Duplicate names, including after replacing `\\`, MUST be rejected.'''
    writer = TorrentZipWriter(tmp_path / 'test.zip', TORRENTZIP)
    writer.add('a/b.bin', BytesIO(b'first'))

    with pytest.raises(ValueError, match='Duplicate archive member'):
        writer.add('a\\b.bin', BytesIO(b'second'))

    writer.close()
    assert (tmp_path / 'test.zip').read_bytes() == b''


@requires_native('zip')
def test_directory_contents(tmp_path: Path) -> None:
    '''Directory members MUST NOT have contents.'''
    writer = TorrentZipWriter(tmp_path / 'test.zip', RVZSTD)

    with pytest.raises(ValueError, match='has contents'):
        writer.add('dir/', BytesIO(b'data'))

    writer.close()


@requires_native('zip')
def test_add_after_close(tmp_path: Path) -> None:
    '''Members MUST NOT be added once the archive is closed, and closing it again MUST do nothing.'''
    writer = TorrentZipWriter(tmp_path / 'test.zip', TORRENTZIP)
    writer.close()
    data = (tmp_path / 'test.zip').read_bytes()

    with pytest.raises(ValueError, match='closed archive'):
        writer.add('a.bin', BytesIO(b''))

    writer.close()
    assert (tmp_path / 'test.zip').read_bytes() == data


@requires_native('zip')
def test_source_failure(tmp_path: Path) -> None:
    '''Errors from the source of a member MUST propagate, and the archive MUST NOT be written.'''
    class Failing(BytesIO):
        __slots__ = ()

        def read(self: Self, size: int | None = -1, /) -> bytes:
            raise OSError('simulated read failure')

    writer = TorrentZipWriter(tmp_path / 'test.zip', TORRENTZIP)

    with pytest.raises(OSError, match='simulated read failure'):
        writer.add('a.bin', Failing())

    writer.close()
    assert (tmp_path / 'test.zip').read_bytes() == b''


@requires_native('zip')
def test_truncated_spool(tmp_path: Path) -> None:
    '''Losing spooled data MUST raise an error instead of writing a corrupt archive.'''
    writer = TorrentZipWriter(tmp_path / 'test.zip', TORRENTZIP)
    writer.add('a.bin', BytesIO(b'data'))
    getattr(writer, '_TorrentZipWriter__spool').truncate(1)

    with pytest.raises(OSError, match='truncated'):
        writer.close()


@requires_native('zip')
def test_existing_target(tmp_path: Path) -> None:
    '''The target MUST be created exclusively.'''
    target = tmp_path / 'test.zip'
    target.write_bytes(b'existing')

    with pytest.raises(FileExistsError):
        TorrentZipWriter(target, TORRENTZIP)

    assert target.read_bytes() == b'existing'


class _FakeZstd:
    '''Records the number of workers a compressor was created with, and whether it was closed.'''
    __slots__ = ('closed', 'workers')

    def __init__(self: Self, workers: int) -> None:
        self.workers = workers
        self.closed = False

    def compress(self: Self, data: bytes, /) -> bytes:
        return data

    def finish(self: Self) -> bytes:
        return b'end'

    def close(self: Self) -> None:
        self.closed = True


@pytest.mark.parametrize('limit, expected', ((1, 1), (2, 2), (3, 3), (64, 4)))
def test_zstd_compressor_reserves_workers(limit: int, expected: int) -> None:
    '''zstd MUST use at least one worker, count the calling thread as one, reserve the others, and release them when closed.'''
    from frit.core.threads import reserve_threads, set_max_threads

    created: list[_FakeZstd] = []

    def factory(workers: int) -> _FakeZstd:
        created.append(_FakeZstd(workers))
        return created[-1]

    set_max_threads(limit)

    try:
        compressor = torrentzip._ZstdCompressor(factory)
        assert compressor.workers == created[0].workers == expected
        assert compressor.compress(b'data') == b'data'
        assert compressor.finish() == b'end'

        # The workers other than the calling thread are reserved, so a second compressor gets the rest.
        second = torrentzip._ZstdCompressor(factory)
        assert second.workers == min(limit - expected, 3) + 1
        second.close()

        with reserve_threads(limit) as remaining:
            assert remaining.count == limit - expected

        compressor.close()
        assert created[0].closed

        with reserve_threads(limit) as remaining:
            assert remaining.count == limit - 1
    finally:
        set_max_threads(None)


def test_zstd_compressor_creation_failure_releases_workers() -> None:
    '''Workers reserved for a compressor that cannot be created MUST be released.'''
    from frit.core.threads import reserve_threads, set_max_threads

    def factory(workers: int) -> _FakeZstd:
        raise MemoryError

    set_max_threads(3)

    try:
        with pytest.raises(MemoryError):
            torrentzip._ZstdCompressor(factory)

        with reserve_threads(3) as reservation:
            assert reservation.count == 2
    finally:
        set_max_threads(None)


@requires_native('zip')
@pytest.mark.parametrize('kind', ('torrentzip', 'rvzstd'))
def test_zip_create(kind: str, tmp_path: Path) -> None:
    '''Zip.create() MUST write archives of the type selected by its flags.'''
    source = tmp_path / 'source'
    (source / 'sub').mkdir(parents=True)
    (source / 'B.bin').write_bytes(b'second')
    (source / 'a.bin').write_bytes(b'first')
    (source / 'sub' / 'c.bin').write_bytes(b'')
    target = tmp_path / 'target.zip'

    result = Zip.create(source, target, {'type': kind})

    assert isinstance(result, Zip)
    assert result.members == ('a.bin', 'B.bin', 'sub/c.bin')
    members = parse(target.read_bytes(), kind)

    for member, (name, contents) in zip(members, (('a.bin', b'first'), ('B.bin', b'second'), ('sub/c.bin', b''))):
        check_member(member, kind, name, contents)


@requires_native('zip')
def test_zip_create_parallel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Parallel members MUST share the thread budget, preserve bytes, and report progress on the caller.'''
    source_path = tmp_path / 'source.zip'
    serial_path = tmp_path / 'serial.zip'
    parallel_path = tmp_path / 'parallel.zip'
    names = ('Z.bin', 'dir/first.bin', 'dir/Last.bin')
    random_bytes = random.Random(0)
    contents = {name: random_bytes.randbytes(0x10000) for name in names}
    with ZipFile(source_path, 'w') as source:
        for name, data in contents.items():
            source.writestr(name, data)

    monkeypatch.setattr(torrentzip, '_CHUNK_SIZE', 0x1000)
    monkeypatch.setattr(torrentzip, 'SpooledCompressedTempFile', lambda: SpooledCompressedTempFile(max_size=0x2000))
    source_node = Zip(source_path)
    set_max_threads(4)
    try:
        with reserve_threads(3):
            Zip.create(source_node, serial_path)

        barrier = Barrier(len(names), timeout=5)

        class ReadTogether(BytesIO):
            __slots__ = ('name',)

            def read(self: Self, size: int | None = -1, /) -> bytes:
                barrier.wait()
                return super().read(size)

        def open_member(self: Zip, name: str) -> ReadTogether:
            stream = ReadTogether(contents[name])
            stream.name = name
            return stream

        reported: list[int] = []
        caller = get_ident()

        def report(count: int) -> None:
            assert get_ident() == caller
            reported.append(count)

        monkeypatch.setattr(Zip, 'open_member', open_member)
        with reserve_threads(1), observe_creation(report):
            Zip.create(source_node, parallel_path)

        assert sum(reported) == sum(map(len, contents.values()))
        assert parallel_path.read_bytes() == serial_path.read_bytes()
    finally:
        set_max_threads(None)


@requires_native('zip')
def test_parallel_threshold(tmp_path: Path) -> None:
    '''Tiny batches MUST run on the caller after sampling, and large batches MUST resume parallel compression.'''
    caller = get_ident()

    def open_member(size: int, *, worker: bool = False) -> BytesIO:
        assert (get_ident() != caller) == worker
        return BytesIO(b'a' * size)

    members = (
        ('first', partial(open_member, 1)),
        ('second', partial(open_member, 1, worker=True)),
        ('third', partial(open_member, 0x1_0000)),
        ('fourth', partial(open_member, 0x1_0000)),
        ('fifth', partial(open_member, 1)),
        ('sixth', partial(open_member, 1, worker=True)),
    )
    writer = TorrentZipWriter(tmp_path / 'test.zip', TORRENTZIP)
    set_max_threads(2)
    try:
        writer.add_files(members)
    finally:
        set_max_threads(None)
        writer.close()

    assert len(parse((tmp_path / 'test.zip').read_bytes(), 'torrentzip')) == len(members)


@requires_native('zip')
def test_zip_create_worker_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A worker error MUST clean up the target and return its thread reservation.'''
    source_path = tmp_path / 'source.zip'
    target = tmp_path / 'target.zip'
    with ZipFile(source_path, 'w') as source:
        source.writestr('caller.bin', b'caller')
        source.writestr('worker.bin', b'worker')
    original = Zip.open_member
    caller = get_ident()

    def failed_open(self: Zip, name: str) -> ROBinaryFile:
        if name == 'worker.bin':
            assert get_ident() != caller
            raise OSError('simulated worker failure')
        return original(self, name)

    monkeypatch.setattr(Zip, 'open_member', failed_open)
    set_max_threads(2)
    try:
        with pytest.raises(OSError, match='simulated worker failure'):
            Zip.create(Zip(source_path), target)
        assert not target.exists()
        with reserve_threads(1) as reservation:
            assert reservation.count == 1
    finally:
        set_max_threads(None)


@requires_native('zip')
def test_zip_create_default(tmp_path: Path) -> None:
    '''Zip.create() MUST write TorrentZip archives when no type is given.'''
    source = tmp_path / 'source.bin'
    source.write_bytes(b'source')
    target = tmp_path / 'target.zip'

    Zip.create(source, target)

    (member,) = parse(target.read_bytes(), 'torrentzip')
    check_member(member, 'torrentzip', 'source.bin', b'source')


@requires_native('zip')
def test_zip_create_failure(tmp_path: Path) -> None:
    '''A member that cannot be added MUST remove the partial archive.'''
    source_path = tmp_path / 'source.zip'
    target = tmp_path / 'target.zip'

    with ZipFile(source_path, 'w') as source:
        source.writestr('dir/', b'')
        source.writestr('dir/x.bin', b'')
        source.writestr('a.bin', b'first')
        source.writestr('A.BIN', b'other')
        source.writestr('b\\c.bin', b'')
        source.writestr('b/c.bin', b'')

    with pytest.raises(ValueError, match='Duplicate archive member'):
        Zip.create(Zip(source_path), target)

    assert not target.exists()


def test_zip_create_regular(tmp_path: Path) -> None:
    '''Zip.create() MUST write regular ZIP archives, in the order of their members, for the zip type.'''
    source_path = tmp_path / 'source.zip'
    target = tmp_path / 'target.zip'

    with ZipFile(source_path, 'w') as source:
        source.writestr('b.bin', b'second')
        source.writestr('a.bin', b'first')

    Zip.create(Zip(source_path), target, {'type': 'zip'})

    with ZipFile(target) as archive:
        assert archive.namelist() == ['b.bin', 'a.bin']
        assert archive.comment == b''


@pytest.fixture
def without_native(monkeypatch: pytest.MonkeyPatch) -> Generator[None, None, None]:
    '''Run a test as if frit.native.zip were not installed.'''
    monkeypatch.setitem(sys.modules, 'frit.native.zip', None)
    torrentzip._native.cache_clear()
    yield
    torrentzip._native.cache_clear()


@requires_native('zip')
def test_available() -> None:
    '''The deterministic types MUST be reported as available when frit.native.zip is installed.'''
    assert torrentzip.available()


@pytest.mark.parametrize('variant', (TORRENTZIP, RVZSTD))
def test_writer_unavailable(variant: Variant, without_native: None, tmp_path: Path) -> None:
    '''Without frit.native.zip, writers MUST NOT be created, and the target MUST NOT be created.'''
    assert not torrentzip.available()

    with pytest.raises(RuntimeError, match='requires the frit-native-zip package'):
        TorrentZipWriter(tmp_path / 'test.zip', variant)

    assert not (tmp_path / 'test.zip').exists()


@pytest.mark.parametrize('kind', ('torrentzip', 'rvzstd'))
def test_zip_create_unavailable(kind: str, without_native: None, tmp_path: Path) -> None:
    '''Without frit.native.zip, the deterministic types MUST be rejected as flag values before the target is created.'''
    source = tmp_path / 'source.bin'
    source.write_bytes(b'source')

    with pytest.raises(ValueError, match=f"ZIP archive type '{kind}' requires the frit-native-zip package"):
        Zip.create(source, tmp_path / 'target.zip', {'type': kind})

    assert not (tmp_path / 'target.zip').exists()


def test_zip_create_default_unavailable(without_native: None, tmp_path: Path) -> None:
    '''Without frit.native.zip, Zip.create() MUST write regular ZIP archives by default.'''
    source_path = tmp_path / 'source.zip'
    target = tmp_path / 'target.zip'

    with ZipFile(source_path, 'w') as source:
        source.writestr('b.bin', b'second')
        source.writestr('a.bin', b'first')

    assert Zip.check_flags({}) == {'type': 'zip'}
    Zip.create(Zip(source_path), target)

    with ZipFile(target) as archive:
        assert archive.namelist() == ['b.bin', 'a.bin']
        assert archive.comment == b''


@requires_native('zip')
def test_compression_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Errors of the native compressors MUST be raised as ContainerError.'''
    from frit.native.zip import CompressionError

    def fail() -> torrentzip.Compressor:
        raise CompressionError('zlib failed')

    source = tmp_path / 'source.bin'
    source.write_bytes(b'source')
    monkeypatch.setattr(torrentzip, '_native', lambda: (fail, fail))

    with pytest.raises(ContainerError, match='zlib failed') as raised:
        Zip.create(source, tmp_path / 'target.zip', {'type': 'torrentzip'})

    assert type(raised.value.__cause__) is CompressionError
    assert not (tmp_path / 'target.zip').exists()
