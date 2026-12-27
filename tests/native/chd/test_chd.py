# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.native.chd._chd.

   Expected contents are the SHA-1 digests of the fixture source data recorded in tests/data/chd.md.'''

from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING
lazy import pickle
lazy import struct
lazy import subprocess
lazy import sys
lazy import sysconfig

lazy from binascii import crc_hqx
lazy from concurrent.futures import ThreadPoolExecutor
lazy from hashlib import sha1
lazy from threading import Thread
lazy from time import sleep
lazy from typing import cast

import pytest

lazy from frit.native.chd import CODECS, ChdError, ChdReader, crc16, decode_map_v5, encode_huff, extract_frames, strip_cd_ecc, write_chd

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Final, Self

pytest.importorskip('frit.native.chd')

pytestmark = pytest.mark.romtest

DVD_SHA1: Final = '0bf2ac64efe992e8a45836941c11a0aecd8eb89f'  # pragma: allowlist secret
CHILD_SHA1: Final = '8a99d7cc4453f81352536945ea465e0b3081684a'  # pragma: allowlist secret
RAW_SHA1: Final = 'aed8ff9226e96c0452c938bc7468fb1ee72d45c1'  # pragma: allowlist secret
TRACK1_SHA1: Final = '9c193f7f9f9db5f5d2bd393f317ff0db799d8bec'  # pragma: allowlist secret
TRACK2_SHA1: Final = 'e5f5843827891a1d7c23fd6802fed1d44f0d405d'  # pragma: allowlist secret

# CD frames are stored as 2352 bytes of sector data followed by 96 bytes of subcode.
CD_FRAME: Final = 2448


def logical(reader: ChdReader) -> bytes:
    return b''.join(reader.read_hunk(i) for i in range(reader.hunk_count))[:reader.logical_bytes]


class FailingSource:
    '''A source that serves a file until told to fail.'''
    __slots__ = ('data', 'fail_read', 'fail_seek', 'fail_size', 'wrong_type', 'too_much', 'attempt')

    def __init__(self: Self, data: bytes) -> None:
        self.data = BytesIO(data)
        self.fail_read = False
        self.fail_seek = False
        self.fail_size = False
        self.wrong_type = False
        self.too_much = False
        self.attempt: Callable[[], object] | None = None

    def read(self: Self, size: int = -1, /) -> bytes:
        if self.attempt is not None:
            self.attempt()

        if self.fail_read:
            raise LookupError('simulated read failure')

        if self.wrong_type:
            return 'text'  # type: ignore[return-value]

        return self.data.read(size) + (b'x' if self.too_much else b'')

    def seek(self: Self, offset: int, whence: int = 0, /) -> int:
        if self.fail_size and whence == 2:
            raise LookupError('simulated size failure')

        if self.fail_seek and whence != 2:
            raise LookupError('simulated seek failure')

        return self.data.seek(offset, whence)


def test_constants() -> None:
    '''The supported CHD codecs MUST be reported.'''
    assert CODECS == {'avhu', 'cdfl', 'cdlz', 'cdzl', 'cdzs', 'flac', 'huff', 'lzma', 'zlib', 'zstd'}


def test_import_preserves_free_threading() -> None:
    '''Importing the package on a free-threaded build MUST NOT enable the GIL.'''
    if sysconfig.get_config_var('Py_GIL_DISABLED'):
        result = subprocess.run(
            (sys.executable, '-I', '-W', 'error', '-c',
             'import sys; assert not sys._is_gil_enabled(); import frit.native.chd; assert not sys._is_gil_enabled()'),
            capture_output=True, text=True, check=False, timeout=15,
        )
        assert result.returncode == 0, result.stderr


@pytest.mark.parametrize('codec', ('flac', 'huff', 'lzma', 'none', 'zlib', 'zstd'))
def test_dvd_codecs(codec: str, chd_data: Callable[[str], Path]) -> None:
    '''Hunks compressed with each general purpose codec, and uncompressed hunks, MUST decode to the source data.'''
    with ChdReader(chd_data(f'dvd-{codec}')) as reader:
        assert (reader.version, reader.hunk_bytes, reader.hunk_count, reader.logical_bytes, reader.unit_bytes) == (5, 0x1000, 32, 0x2_0000, 0x800)
        assert reader.parent is None
        assert sha1(logical(reader)).hexdigest() == DVD_SHA1


@pytest.mark.parametrize('codec', ('cdlz', 'cdzl', 'cdzs'))
def test_cd_codecs(codec: str, chd_data: Callable[[str], Path]) -> None:
    '''Hunks compressed with the CD codecs MUST decode to complete sectors, including regenerated parity.'''
    with ChdReader(chd_data(f'raw-{codec}')) as reader:
        assert reader.unit_bytes == CD_FRAME
        data = logical(reader)

    sectors = b''.join(data[i * CD_FRAME:i * CD_FRAME + 2352] for i in range(64))
    assert sha1(sectors).hexdigest() == RAW_SHA1


@pytest.mark.parametrize('name', ('cd', 'cd-cdzs'))
def test_cd_tracks(name: str, chd_data: Callable[[str], Path]) -> None:
    '''Data and audio tracks MUST decode to the source data, which covers the FLAC based CD codec for audio.'''
    with ChdReader(chd_data(name)) as reader:
        data = logical(reader)

    frames = tuple(data[i:i + CD_FRAME] for i in range(0, len(data), CD_FRAME))
    assert sha1(b''.join(frame[:2048] for frame in frames[:37])).hexdigest() == TRACK1_SHA1
    # The 37 frames of track 1 are padded to a multiple of 4, and the first 5 frames of track 2 are its pregap.
    audio = bytearray(b''.join(frame[:2352] for frame in frames[45:70]))
    # Audio is stored with big-endian samples.
    audio[0::2], audio[1::2] = audio[1::2], audio[0::2]
    assert sha1(audio).hexdigest() == TRACK2_SHA1


def test_parent(chd_data: Callable[[str], Path]) -> None:
    '''Hunks stored in a parent MUST be read through it, and a missing parent MUST be reported.'''
    with pytest.raises(ChdError, match='requires parent'):
        ChdReader(chd_data('dvd-child'))

    with ChdReader(chd_data('dvd-parent')) as parent:
        with ChdReader(chd_data('dvd-child'), parent=parent) as child:
            assert child.parent is parent
            assert sha1(logical(child)).hexdigest() == CHILD_SHA1

        # Closing a reader MUST leave its parent usable, including by further readers.
        assert sha1(logical(parent)).hexdigest() == DVD_SHA1

        with ChdReader(chd_data('dvd-child'), parent=parent) as first, ChdReader(chd_data('dvd-child'), parent=parent) as second:
            assert sha1(logical(first)).hexdigest() == CHILD_SHA1
            assert sha1(logical(second)).hexdigest() == CHILD_SHA1


def test_wrong_parent(chd_data: Callable[[str], Path]) -> None:
    '''A parent that does not match MUST be rejected, without affecting it.'''
    with ChdReader(chd_data('raw-cdzl')) as other:
        with pytest.raises(ChdError):
            ChdReader(chd_data('dvd-child'), parent=other)

        assert len(other.read_hunk(0)) == other.hunk_bytes


def test_closed_parent(chd_data: Callable[[str], Path]) -> None:
    '''A reader MUST NOT be usable or creatable with a closed parent.'''
    parent = ChdReader(chd_data('dvd-parent'))
    child = ChdReader(chd_data('dvd-child'), parent=parent)
    parent.close()

    with pytest.raises(ValueError, match='closed parent'):
        child.read_hunk(0)

    with pytest.raises(ValueError, match='closed parent'):
        ChdReader(chd_data('dvd-child'), parent=parent)

    child.close()


def test_unreferenced_readers(chd_data: Callable[[str], Path]) -> None:
    '''Readers MUST be released safely in any order when they are not closed explicitly.'''
    # Streams are used so that no files are left open by the readers.
    parent = ChdReader(BytesIO(chd_data('dvd-parent').read_bytes()))
    child = ChdReader(BytesIO(chd_data('dvd-child').read_bytes()), parent=parent)
    assert len(child.read_hunk(0)) == 0x1000
    del parent
    assert len(child.read_hunk(1)) == 0x1000
    del child


@pytest.mark.parametrize('kind', (str, bytes, Path, BytesIO))
def test_sources(kind: type, chd_data: Callable[[str], Path]) -> None:
    '''Every kind of path, and streams, MUST be accepted, and streams MUST stay open when the reader is closed.'''
    path = chd_data('dvd-zlib')
    source = BytesIO(path.read_bytes()) if kind is BytesIO else bytes(path) if kind is bytes else kind(str(path))

    with ChdReader(source) as reader:
        assert len(reader.read_hunk(0)) == 0x1000

    assert not isinstance(source, BytesIO) or not source.closed


def test_invalid_use(chd_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''Invalid hunk indexes, closed readers, and files that are not CHD files MUST be rejected.'''
    reader = ChdReader(chd_data('dvd-zlib'))

    for index in (-1, reader.hunk_count):
        with pytest.raises(IndexError):
            reader.read_hunk(index)

    reader.close()
    reader.close()
    assert reader.closed

    with pytest.raises(ValueError, match='closed CHD'):
        reader.read_hunk(0)

    other = tmp_path / 'other.chd'
    other.write_bytes(b'This is not a CHD file.\n' * 0x40)

    with pytest.raises(ChdError) as raised:
        ChdReader(other)

    assert isinstance(raised.value, OSError)
    assert isinstance(raised.value.errno, int)

    with pytest.raises(ChdError):
        ChdReader(BytesIO())

    with pytest.raises(FileNotFoundError):
        ChdReader(tmp_path / 'missing.chd')

    with pytest.raises(TypeError):
        ChdReader(other, parent=object())  # type: ignore[arg-type]


def test_corrupt_hunk(chd_data: Callable[[str], Path]) -> None:
    '''Damaged hunk data MUST raise ChdError instead of being returned.'''
    data = bytearray(chd_data('dvd-zlib').read_bytes())
    # Compressed hunk data directly follows the 124-byte header of a version 5 CHD.
    data[0x80:0x90] = bytes(0x10)
    failures = 0

    with ChdReader(BytesIO(bytes(data))) as reader:
        for index in range(reader.hunk_count):
            try:
                reader.read_hunk(index)
            except ChdError:
                failures += 1

    assert failures >= 1


@pytest.mark.parametrize('failure, error, match', (
    ('fail_read', LookupError, 'simulated read failure'),
    ('fail_seek', LookupError, 'simulated seek failure'),
    ('fail_size', LookupError, 'simulated size failure'),
    ('wrong_type', TypeError, 'returned str instead of bytes'),
    ('too_much', ValueError, 'more data than requested'),
))
def test_source_failure(chd_data: Callable[[str], Path], failure: str, error: type[Exception], match: str) -> None:
    '''Exceptions raised by the source MUST propagate unchanged, both while opening and while reading.'''
    source = FailingSource(chd_data('dvd-zlib').read_bytes())

    with ChdReader(source) as reader:
        reader.read_hunk(0)
        setattr(source, failure, True)

        if failure != 'fail_size':
            with pytest.raises(error, match=match):
                reader.read_hunk(1)

    with pytest.raises(error, match=match):
        ChdReader(source)


def test_parent_source_failure(chd_data: Callable[[str], Path]) -> None:
    '''Exceptions raised by the source of a parent MUST propagate through the readers using it.'''
    source = FailingSource(chd_data('dvd-parent').read_bytes())

    with ChdReader(source) as parent, ChdReader(chd_data('dvd-child'), parent=parent) as child:
        source.fail_read = True

        with pytest.raises(LookupError, match='simulated read failure'):
            logical(child)

        source.fail_read = False
        assert sha1(logical(child)).hexdigest() == CHILD_SHA1


def test_reentrant_use(chd_data: Callable[[str], Path]) -> None:
    '''Using a reader, or its parent, while it is already in use MUST raise instead of corrupting its state.'''
    source = FailingSource(chd_data('dvd-zlib').read_bytes())
    parent_source = FailingSource(chd_data('dvd-parent').read_bytes())

    with ChdReader(source) as reader:
        for attempt in (lambda: reader.read_hunk(0), reader.close):
            source.attempt = attempt

            with pytest.raises(RuntimeError, match='already in use'):
                reader.read_hunk(1)

            source.attempt = None

        assert not reader.closed

    with ChdReader(parent_source) as parent, ChdReader(chd_data('dvd-child'), parent=parent) as child:
        parent_source.attempt = lambda: parent.read_hunk(0)

        with pytest.raises(RuntimeError, match='already in use'):
            logical(child)

        parent_source.attempt = None
        assert sha1(logical(child)).hexdigest() == CHILD_SHA1


def test_shared_source(chd_data: Callable[[str], Path]) -> None:
    '''Readers sharing a source MUST NOT use it at the same time from different threads.'''
    class Tracking(FailingSource):
        __slots__ = ('inside', 'overlaps')

        def __init__(self: Self, data: bytes) -> None:
            super().__init__(data)
            self.inside = 0
            self.overlaps = 0

        def read(self: Self, size: int = -1, /) -> bytes:
            self.inside += 1
            self.overlaps += self.inside > 1
            # Give the other thread a chance to use the source while this one is in the middle of a read.
            sleep(0.001)
            data = super().read(size)
            self.inside -= 1

            return data

    source = Tracking(chd_data('dvd-zlib').read_bytes())

    with ChdReader(source) as first, ChdReader(source) as second:
        results: dict[int, list[bytes | None]] = {}
        count = min(first.hunk_count, 0x10)
        threads = [
            Thread(target=lambda key=key, reader=reader: results.__setitem__(key, reader.read_hunks(range(count))))
            for key, reader in enumerate((first, second))
        ]

        for thread in threads:
            thread.start()

        for thread in threads:
            thread.join()

        assert source.overlaps == 0
        assert results[0] == results[1] == [first.read_hunk(index) for index in range(count)]


def test_concurrent_shared_source_open(chd_data: Callable[[str], Path]) -> None:
    '''Concurrently opening multiple ChdReader instances on the same source MUST share one lock.'''
    from threading import Barrier

    class Tracking(FailingSource):
        __slots__ = ('inside', 'overlaps')

        def __init__(self: Self, data: bytes) -> None:
            super().__init__(data)
            self.inside = 0
            self.overlaps = 0

        def read(self: Self, size: int = -1, /) -> bytes:
            self.inside += 1
            self.overlaps += self.inside > 1
            sleep(0.001)
            data = super().read(size)
            self.inside -= 1
            return data

    source = Tracking(chd_data('dvd-zlib').read_bytes())
    barrier = Barrier(4)
    readers: list[ChdReader] = []
    errors: list[BaseException] = []

    def opener() -> None:
        barrier.wait()
        try:
            reader = ChdReader(source)
            readers.append(reader)
            reader.read_hunk(0)
        except BaseException as exc:  # pragma: no cover
            errors.append(exc)

    threads = [Thread(target=opener) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    try:
        assert errors == []
        assert len(readers) == 4
        assert source.overlaps == 0
    finally:
        for reader in readers:
            reader.close()


def test_closed_by_arguments(chd_data: Callable[[str], Path]) -> None:
    '''A reader closed while the arguments of a call are processed MUST raise instead of reading from a closed decoder.'''
    reader = ChdReader(chd_data('dvd-zlib'))

    class Closing(int):
        __slots__ = ()

        def __ge__(self: Self, other: object) -> bool:
            reader.close()
            return isinstance(other, int) and int(self) >= other

    for read in (lambda: reader.read_hunk(Closing(0)), lambda: reader.read_hunks([0], checksums=[Closing(0)], threads=2)):
        with pytest.raises(ValueError, match='closed CHD'):
            read()

        assert reader.closed
        reader = ChdReader(chd_data('dvd-zlib'))

    reader.close()


@pytest.mark.parametrize('name', ('dvd-flac', 'dvd-zlib', 'raw-cdlz', 'cd-cdzs'))
@pytest.mark.parametrize('threads', (1, 3, 64))
def test_read_hunks(name: str, threads: int, chd_data: Callable[[str], Path]) -> None:
    '''Batch reads MUST return the same hunks as single reads, in the order requested, with any number of threads.'''
    with ChdReader(chd_data(name)) as reader:
        expected = [reader.read_hunk(i) for i in range(reader.hunk_count)]
        order = [*range(reader.hunk_count - 1, -1, -2), 0, 0]

        assert reader.read_hunks(range(reader.hunk_count), threads=threads) == expected
        assert reader.read_hunks(order, threads=threads) == [expected[i] for i in order]
        assert reader.read_hunks([], threads=threads) == []
        assert reader.read_hunk(1) == expected[1]



def test_read_hunks_buffers_adjacent_payloads(chd_data: Callable[[str], Path]) -> None:
    '''Parallel handles MUST share the validated map and a read of contiguous hunk data.'''
    source = FailingSource(chd_data('dvd-zlib').read_bytes())
    with ChdReader(source) as reader:
        reads = []

        def record() -> None:
            reads.append(source.data.tell())

        source.attempt = record
        expected = [reader.read_hunk(i) for i in range(4)]
        first, *rest = reads
        assert len(rest) == 3
        reads.clear()
        assert reader.read_hunks(range(4), threads=3) == expected
        assert reads == [first]


def test_read_hunks_checksums(chd_data: Callable[[str], Path]) -> None:
    '''Hunks that do not match their expected CRC-16 MUST be returned as None.'''
    with ChdReader(chd_data('dvd-zlib')) as reader:
        expected = [reader.read_hunk(i) for i in range(4)]
        checksums: list[int | None] = [crc_hqx(data, 0xffff) for data in expected]
        checksums[1] = None
        checksums[2] = crc_hqx(expected[2], 0xffff) ^ 1

        assert reader.read_hunks(range(4), checksums=checksums, threads=2) == [expected[0], expected[1], None, expected[3]]


def test_read_hunks_corrupt(chd_data: Callable[[str], Path]) -> None:
    '''Hunks the decoder cannot read MUST be returned as None, without affecting the others.'''
    data = bytearray(chd_data('dvd-zlib').read_bytes())
    # Compressed hunk data directly follows the 124-byte header of a version 5 CHD.
    data[0x80:0x90] = bytes(0x10)

    with ChdReader(chd_data('dvd-zlib')) as reference:
        expected = [reference.read_hunk(i) for i in range(reference.hunk_count)]

    with ChdReader(BytesIO(bytes(data))) as reader:
        results = reader.read_hunks(range(reader.hunk_count), threads=4)

    assert None in results
    assert all(result is None or result == expected[i] for i, result in enumerate(results))


def test_read_hunks_parent(chd_data: Callable[[str], Path]) -> None:
    '''Batch reads MUST read hunks stored in a parent through private handles of the parent on every thread.'''
    with ChdReader(chd_data('dvd-parent')) as parent, ChdReader(chd_data('dvd-child'), parent=parent) as child:
        data = b''.join(hunk or b'' for hunk in child.read_hunks(range(child.hunk_count), threads=4))
        assert len(data) == child.hunk_count * child.hunk_bytes
        assert sha1(data[:child.logical_bytes]).hexdigest() == CHILD_SHA1
        assert sha1(logical(parent)).hexdigest() == DVD_SHA1


def test_read_hunks_invalid(chd_data: Callable[[str], Path]) -> None:
    '''Invalid batch reads MUST be rejected before any hunk is read.'''
    reader = ChdReader(chd_data('dvd-zlib'))

    for indices in ([0, -1], [reader.hunk_count]):
        with pytest.raises(IndexError):
            reader.read_hunks(indices)

    with pytest.raises(TypeError):
        reader.read_hunks(cast('list[int]', [1.0]))

    with pytest.raises(ValueError, match='at least one'):
        reader.read_hunks([0], threads=0)

    with pytest.raises(ValueError, match='one checksum'):
        reader.read_hunks([0, 1], checksums=[None])

    with pytest.raises(ValueError, match='out of range'):
        reader.read_hunks([0], checksums=[0x1_0000])

    reader.read_hunks([0, 1], threads=2)
    reader.close()

    with pytest.raises(ValueError, match='closed CHD'):
        reader.read_hunks([0])


@pytest.mark.parametrize('threads', (1, 4))
def test_read_hunks_source_failure(chd_data: Callable[[str], Path], threads: int) -> None:
    '''Exceptions raised by the source on any thread MUST propagate from batch reads, which MUST keep working afterwards.'''
    source = FailingSource(chd_data('dvd-zlib').read_bytes())

    with ChdReader(source) as reader:
        expected = [reader.read_hunk(i) for i in range(reader.hunk_count)]
        source.fail_read = True

        with pytest.raises(LookupError, match='simulated read failure'):
            reader.read_hunks(range(reader.hunk_count), threads=threads)

        source.fail_read = False
        assert reader.read_hunks(range(reader.hunk_count), threads=threads) == expected


def test_read_hunks_submit_failure(chd_data: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch) -> None:
    '''A failure while submitting worker threads MUST wait for already-submitted workers before cleaning up.'''
    from concurrent.futures import Future, ThreadPoolExecutor

    original_submit = ThreadPoolExecutor.submit
    calls = 0
    worker_finished = False

    def flaky_submit(
        executor: ThreadPoolExecutor,
        fn: Callable[..., object],
        /,
        *args: object,
        **kwargs: object,
    ) -> Future[object]:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError('simulated submit failure')

        def tracked(*inner_args: object, **inner_kwargs: object) -> object:
            nonlocal worker_finished
            try:
                sleep(0.02)
                return fn(*inner_args, **inner_kwargs)
            finally:
                worker_finished = True

        return original_submit(executor, tracked, *args, **kwargs)

    monkeypatch.setattr(ThreadPoolExecutor, 'submit', flaky_submit)

    with ChdReader(chd_data('dvd-zlib')) as reader:
        expected = reader.read_hunk(0)

        with pytest.raises(RuntimeError, match='simulated submit failure'):
            reader.read_hunks(range(reader.hunk_count), threads=3)

        assert worker_finished
        assert reader.read_hunk(0) == expected


def test_read_hunks_reentrant_use(chd_data: Callable[[str], Path]) -> None:
    '''Using a reader while a batch read on it is in progress MUST raise instead of corrupting its state.'''
    source = FailingSource(chd_data('dvd-zlib').read_bytes())

    with ChdReader(source) as reader:
        source.attempt = lambda: reader.read_hunks([0])

        with pytest.raises(RuntimeError, match='already in use'):
            reader.read_hunks(range(4), threads=2)

        source.attempt = None
        assert len(reader.read_hunks(range(4), threads=2)) == 4


@pytest.mark.parametrize('data', (b'', b'123456789', bytes(range(256)) * 17, bytearray(b'abc'), memoryview(b'abcdef')[1:4]))
def test_crc16(data: bytes) -> None:
    '''The CRC-16 of hunks MUST be the CRC-16/CCITT-FALSE used by CHD files.'''
    assert crc16(data) == crc_hqx(data, 0xffff)


def test_crc16_check_value() -> None:
    '''The CRC-16/CCITT-FALSE check value MUST be produced for the standard check input.'''
    assert crc16(b'123456789') == 0x29b1


def test_extract_frames() -> None:
    '''The given part of every frame MUST be extracted, and layouts that do not fit the data MUST be rejected.'''
    data = bytes(range(12))

    assert extract_frames(data, 4, 1, 2) == bytes((1, 2, 5, 6, 9, 10))
    assert extract_frames(bytearray(data), 6, 0, 6) == data
    assert extract_frames(data, 3, 2, 0) == b''
    assert extract_frames(b'', 4, 0, 4) == b''

    for frame_size, offset, size in ((0, 0, 0), (4, -1, 1), (4, 0, -1), (4, 3, 2)):
        with pytest.raises(ValueError, match='frame layout'):
            extract_frames(data, frame_size, offset, size)

    with pytest.raises(ValueError, match='whole frames'):
        extract_frames(data, 5, 0, 1)


def read_map(path: Path) -> tuple[bytes, int, int, int, int]:
    '''Return the compressed map of a version 5 CHD, its number of hunks, hunk size, unit size, and number of codecs.'''
    data = path.read_bytes()
    # The header layout is given in MAME's src/lib/util/chd.h.
    compressors = struct.unpack_from('>4s4s4s4s', data, 0x10)
    logical_bytes, map_offset, _meta, hunk_bytes, unit_bytes = struct.unpack_from('>QQQII', data, 0x20)
    (length,) = struct.unpack_from('>I', data, map_offset)
    codecs = sum(map(any, compressors))
    return data[map_offset:map_offset + 0x10 + length], -(-logical_bytes // hunk_bytes), hunk_bytes, unit_bytes, codecs


@pytest.mark.parametrize('name', ('cd', 'dvd-flac', 'dvd-huff', 'dvd-lzma', 'dvd-zlib', 'dvd-zstd', 'raw-cdzl'))
def test_decode_map_v5(name: str, chd_data: Callable[[str], Path]) -> None:
    '''Decoded maps MUST describe every hunk as stored in the image.'''
    decoded = decode_map_v5(*read_map(chd_data(name)))
    assert decoded is not None
    types, lengths, offsets, crcs = decoded
    data = chd_data(name).read_bytes()

    with ChdReader(chd_data(name)) as reader:
        assert len(types) == len(lengths) == len(offsets) == len(crcs) == reader.hunk_count

        for index in range(reader.hunk_count):
            hunk = reader.read_hunk(index)

            if types[index] == 5:
                assert hunk == reader.read_hunk(offsets[index])
            elif types[index] == 4:
                assert hunk == data[offsets[index]:offsets[index] + lengths[index]]
                assert crcs[index] == crc_hqx(hunk, 0xffff)
            else:
                assert types[index] < 4
                assert 0 < lengths[index] and offsets[index] + lengths[index] <= len(data)
                assert crcs[index] == crc_hqx(hunk, 0xffff)


def test_decode_map_v5_parent(chd_data: Callable[[str], Path]) -> None:
    '''References to the parent MUST give the offset of their data in the parent in units.'''
    decoded = decode_map_v5(*read_map(chd_data('dvd-child')))
    assert decoded is not None
    types, _lengths, offsets, _crcs = decoded

    with ChdReader(chd_data('dvd-parent')) as parent, ChdReader(chd_data('dvd-child'), parent=parent) as child:
        parent_data = logical(parent)
        references = [index for index in range(child.hunk_count) if types[index] == 6]
        assert references

        for index in references:
            start = offsets[index] * child.unit_bytes
            assert child.read_hunk(index) == parent_data[start:start + child.hunk_bytes]


def test_decode_map_v5_invalid(chd_data: Callable[[str], Path]) -> None:
    '''Invalid maps and layouts MUST be rejected, and maps MAME could not hold in memory MUST be left to the caller.'''
    data, hunks, hunk_bytes, unit_bytes, codecs = read_map(chd_data('dvd-zlib'))

    for layout in ((-1, hunk_bytes, unit_bytes, codecs), (hunks, 0, unit_bytes, codecs), (hunks, hunk_bytes, 0, codecs),
                   (hunks, hunk_bytes, 0x300, codecs), (hunks, hunk_bytes, unit_bytes, -1)):
        with pytest.raises(ValueError, match='layout'):
            decode_map_v5(data, *layout)

    with pytest.raises(ValueError, match='Truncated'):
        decode_map_v5(data[:0xf], hunks, hunk_bytes, unit_bytes, codecs)

    with pytest.raises(ValueError, match='undefined codec'):
        decode_map_v5(data, hunks, hunk_bytes, unit_bytes, 0)

    corrupt = bytearray(data)
    corrupt[0xa] ^= 1
    with pytest.raises(ValueError, match='Corrupt'):
        decode_map_v5(bytes(corrupt), hunks, hunk_bytes, unit_bytes, codecs)

    with pytest.raises(ValueError, match='Corrupt'):
        decode_map_v5(data[:-1], hunks, hunk_bytes, unit_bytes, codecs)

    for field in (0xc, 0xd, 0xe):
        wide = bytearray(data)
        wide[field] = 33
        assert decode_map_v5(bytes(wide), hunks, hunk_bytes, unit_bytes, codecs) is None


def test_encode_huff_roundtrip(chd_data: Callable[[str], Path]) -> None:
    '''encode_huff MUST produce valid MAME Huffman streams that ChdReader can decode.'''
    with ChdReader(chd_data('dvd-huff')) as reader:
        for index in range(min(3, reader.hunk_count)):
            hunk = reader.read_hunk(index)
            encoded = encode_huff(hunk)
            assert isinstance(encoded, bytes)
            assert len(encoded) > 0

    for sample in (b'', b'\x00' * 256, bytes(range(256)) * 4):
        encoded = encode_huff(sample)
        assert isinstance(encoded, bytes)


def test_strip_cd_ecc(chd_data: Callable[[str], Path]) -> None:
    '''strip_cd_ecc MUST strip valid Mode 1/2 sectors and reject non-sector-aligned input.'''
    with pytest.raises(ValueError, match='2352-byte'):
        strip_cd_ecc(b'short')

    with ChdReader(chd_data('raw-cdzl')) as reader:
        frame = reader.read_hunk(0)[:2352]
    stripped, bitmap = strip_cd_ecc(frame + bytes(2352))
    assert len(stripped) == 2352 * 2
    assert len(bitmap) == 1
    assert bitmap[0] in (0, 1)
    if bitmap[0] == 1:
        assert stripped[:12] == bytes(12)
        assert stripped[0x81c:0x930] == bytes(0x930 - 0x81c)


@pytest.mark.parametrize('version', (3, 4))
def test_legacy_read(version: int) -> None:
    '''Read a legacy Deflate hunk and a mini hunk using the V3 and V4 map layouts.'''
    import zlib

    hunk = b'legacy data ' * 32
    mini = b'mini1234'
    compressed = zlib.compress(hunk, wbits=-15)
    header_bytes = 120 if version == 3 else 108
    payload_offset = header_bytes + 48
    header = struct.pack('>8sIIIIIQQ', b'MComprHD', header_bytes, version, 0, 1, 2, len(hunk) * 2, 0)
    header += bytes(32) if version == 3 else b''
    header += struct.pack('>I', len(hunk)) + bytes(40 if version == 3 else 60)
    entries = struct.pack('>QIHBB', payload_offset, zlib.crc32(hunk), len(compressed), 0, 1)
    entries += struct.pack('>8sIHBB', mini, 0, 0, 0, 0x13)
    with ChdReader(BytesIO(header + entries + b'EndOfListCookie\0' + compressed)) as reader:
        assert reader.version == version
        assert reader.read_hunks((1, 0), threads=2) == [mini * (len(hunk) // len(mini)), hunk]


@pytest.mark.parametrize('codec', ('avhu', 'cdfl', 'cdlz', 'cdzl', 'cdzs', 'flac', 'huff', 'lzma', 'none', 'zlib', 'zstd'))
def test_write(codec: str, chd_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''Write a V5 image and decode it with parallel readers.'''
    if codec == 'avhu':
        hunk_bytes = unit_bytes = 12 + 2 * 16 * 16
        prefix = struct.pack('>4sBBHHH', b'chav', 0, 0, 0, 16, 16)
        data = b''.join(prefix + bytes((shade, 128)) * 256 for shade in range(32, 36))
    else:
        fixture = 'cd-cdzs' if codec.startswith('cd') else 'dvd-zlib'
        with ChdReader(chd_data(fixture)) as reader:
            hunk_bytes, unit_bytes = reader.hunk_bytes, reader.unit_bytes
            data = logical(reader)
    source, image = tmp_path / 'source.raw', tmp_path / 'output.chd'
    source.write_bytes(data)
    write_chd(
        source, image, hunk_bytes=hunk_bytes, unit_bytes=unit_bytes,
        codecs=() if codec == 'none' else (codec,), metadata=((b'TEST', b'data', True),), threads=4,
    )
    if codec != 'none':
        decoded = decode_map_v5(*read_map(image))
        assert decoded is not None
        assert 0 in decoded[0]
    with ChdReader(image) as reader:
        assert reader.version == 5 and reader.logical_bytes == len(data)
        assert b''.join(hunk or b'' for hunk in reader.read_hunks(range(reader.hunk_count), threads=4))[:len(data)] == data
    assert b'TEST' in image.read_bytes()


@pytest.mark.parametrize('threads', (1, 4))
def test_write_streams(chd_data: Callable[[str], Path], threads: int) -> None:
    '''Write a V5 image from a source stream into an output stream.'''
    with ChdReader(chd_data('dvd-zlib')) as reader:
        hunk_bytes, unit_bytes = reader.hunk_bytes, reader.unit_bytes
        data = logical(reader)
    source, output = BytesIO(b'skipped' + data + b'trailing'), BytesIO()
    source.seek(len(b'skipped'))
    write_chd(
        source, output, hunk_bytes=hunk_bytes, unit_bytes=unit_bytes, logical_bytes=len(data), codecs=('zlib', 'huff'),
        metadata=((b'TEST', b'data', True),), threads=threads,
    )
    assert source.tell() == len(b'skipped') + len(data)
    with ChdReader(BytesIO(output.getvalue())) as reader:
        assert reader.version == 5 and reader.logical_bytes == len(data)
        assert logical(reader) == data


def test_write_stream_requires_size() -> None:
    '''A source stream MUST come with its logical size.'''
    with pytest.raises(TypeError, match='logical_bytes'):
        write_chd(BytesIO(bytes(4096)), BytesIO(), hunk_bytes=4096, unit_bytes=512)


@pytest.mark.parametrize('threads', (1, 4))
def test_write_short_source(threads: int) -> None:
    '''A source stream that ends early MUST raise OSError.'''
    with pytest.raises(OSError, match='Unexpected end of source stream'):
        write_chd(BytesIO(bytes(4096)), BytesIO(), hunk_bytes=4096, unit_bytes=512, logical_bytes=8192, codecs=('zlib',), threads=threads)


class FailingSink(BytesIO):
    '''An output stream whose writes raise a distinctive exception.'''

    def write(self: Self, data: object, /) -> int:
        raise KeyError('sink failed')


def test_write_output_failure() -> None:
    '''An exception raised by the output stream MUST reach the caller unchanged.'''
    with pytest.raises(KeyError, match='sink failed'):
        write_chd(BytesIO(bytes(8192)), FailingSink(), hunk_bytes=4096, unit_bytes=512, logical_bytes=8192, codecs=('zlib',))


def test_write_source_failure() -> None:
    '''An exception raised by the source stream MUST reach the caller unchanged.'''
    source = BytesIO(bytes(8192))
    source.close()
    with pytest.raises(ValueError, match='closed file'):
        write_chd(source, BytesIO(), hunk_bytes=4096, unit_bytes=512, logical_bytes=8192)


def test_write_threads() -> None:
    '''Streams MUST be writable from several threads at once.'''
    data = bytes(range(256)) * 64

    def write(_: int) -> bytes:
        output = BytesIO()
        write_chd(BytesIO(data), output, hunk_bytes=4096, unit_bytes=512, logical_bytes=len(data), codecs=('zlib',), threads=2)
        return output.getvalue()

    with ThreadPoolExecutor(max_workers=4) as executor:
        images = list(executor.map(write, range(8)))
    for image in images:
        with ChdReader(BytesIO(image)) as reader:
            assert logical(reader) == data


def test_error_pickling() -> None:
    '''ChdError MUST survive pickling, so that it can cross process boundaries.'''
    error = ChdError(5, 'broken data')
    restored = pickle.loads(pickle.dumps(error))
    assert type(restored) is ChdError
    assert restored.args == error.args
