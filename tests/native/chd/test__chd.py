# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.native.chd._chd.

   Expected contents are the SHA-1 digests of the fixture source data recorded in tests/data/chd.md.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.native.chd',
    'hashlib',
    'io',
    'pathlib',
    'pytest',
    'typing',
)

from hashlib import sha1
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from frit.native.chd import CODECS, LIBCHDR_VERSION, ChdError, ChdReader

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Final, Self

pytestmark = pytest.mark.romtest

DVD_SHA1: Final = '0bf2ac64efe992e8a45836941c11a0aecd8eb89f'
CHILD_SHA1: Final = '8a99d7cc4453f81352536945ea465e0b3081684a'
RAW_SHA1: Final = 'aed8ff9226e96c0452c938bc7468fb1ee72d45c1'
TRACK1_SHA1: Final = '9c193f7f9f9db5f5d2bd393f317ff0db799d8bec'
TRACK2_SHA1: Final = 'e5f5843827891a1d7c23fd6802fed1d44f0d405d'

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
    '''The version of libchdr and the codecs it decodes MUST be reported.'''
    assert tuple(map(int, LIBCHDR_VERSION.split('.'))) >= (0, 3, 0)
    assert CODECS == {'cdfl', 'cdlz', 'cdzl', 'cdzs', 'flac', 'huff', 'lzma', 'zlib', 'zstd'}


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
