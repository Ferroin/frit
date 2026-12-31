# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for conditional header stripping and line ending normalization in streaming MD5 hashes.

   A toy header isolates the hashing contract without parsing a ROM format.
   Expected digests are computed independently with the standard library.
'''

import re
import zlib

from contextlib import contextmanager
from io import BytesIO
from types import SimpleNamespace
from typing import TYPE_CHECKING, ClassVar, Self, cast
lazy import hashlib

lazy from concurrent.futures import ThreadPoolExecutor
lazy from functools import partial
lazy from threading import Barrier, Event, get_ident
lazy from zipfile import ZipFile

import pytest
lazy import blake3
lazy import xxhash

import frit.core.rom.hash as hash_module

from frit.core.rom.hash import (
    DEFAULT_HASHES,
    HASH_SELECTORS,
    IDENTIFIER_HASHES,
    OPTIONAL_HASHES,
    SKIPPED,
    BLAKE3Hash,
    ContainerHash,
    DeferredHash,
    FullHash,
    Hashes,
    HashlibHash,
    LibRetroCRC,
    RAFullMD5,
    RAHeaderlessMD5,
    RATextMD5,
    RecordedDigest,
    ShakeHash,
    XXH3Hash,
    apply_hash_selection,
    available_hashes,
    get_verify_recorded_hashes,
    hash_data,
    normalize_hash_names,
    parse_hash_selection,
    select_hashes,
    set_verify_recorded_hashes,
    update_hashes,
    verify_recorded_hashes,
)
from frit.core.rom.trim import TrimRules
lazy from frit.core.formats.sega.sms import SMSModern
lazy from frit.core.rom.base import ROMFile, ROMView, ROMViewRole
lazy from frit.core.rom.cache import HashValue
lazy from frit.core.rom.trim import PaddedPart, Padding
lazy from frit.core.threads import reserve_threads, set_max_threads

if TYPE_CHECKING:
    from collections.abc import Buffer, Callable, Generator
    from pathlib import Path
    from typing import Final, Literal

    from frit.core.rom.base import ROM


@pytest.fixture
def hash_threads() -> Generator[None, None, None]:
    set_max_threads(3)
    try:
        yield
    finally:
        set_max_threads(None)


class _RecordingHash(HashlibHash, name='recording'):
    __slots__ = ('threads',)

    def __init__(self: Self) -> None:
        super().__init__('sha256')
        self.threads: list[int] = []

    def update(self: Self, data: bytes) -> None:
        self.threads.append(get_ident())
        super().update(data)


@pytest.mark.parametrize('held', (0, 1, 2))
def test_update_hashes_uses_available_threads(hash_threads: None, held: int) -> None:
    prefix = b'prefix'
    data = b'a' * (1024 * 1024) + b'b'
    stream = BytesIO(prefix + data)
    stream.seek(len(prefix))
    digests = (_RecordingHash(), _RecordingHash(), _RecordingHash())
    caller = get_ident()

    with reserve_threads(held):
        update_hashes(stream, digests)

    expected = hashlib.sha256(data).hexdigest()
    assert stream.tell() == len(prefix) + len(data)
    assert all(digest.value == expected for digest in digests)
    assert all(len(digest.threads) == 2 for digest in digests)
    assert digests[0].threads == [caller, caller]
    offloaded = {
        thread for digest in digests for thread in digest.threads
        if thread != caller
    }
    if held == 2:
        assert not offloaded
    else:
        assert 1 <= len(offloaded) <= 2 - held
        assert caller not in digests[-1].threads


def test_update_hashes_overlaps_decoded_rom_file(hash_threads: None) -> None:
    from frit.core.rom.base import ROMFile

    update_started = Event()
    next_read = Event()
    caller = get_ident()
    first = b'a' * (1024 * 1024)

    class DecodedStream(BytesIO):
        __slots__ = ()

        _overlap_hashing = True

        def read(self: Self, size: int | None = -1) -> bytes:
            assert get_ident() == caller
            if self.tell() == len(first):
                assert update_started.wait(5)
                next_read.set()
            return super().read(size)

    class WaitingHash(_RecordingHash, name='waiting'):
        __slots__ = ()

        def update(self: Self, data: bytes) -> None:
            if len(data) == len(first):
                update_started.set()
                assert next_read.wait(5)
            super().update(data)

    stream = ROMFile(file=DecodedStream(first + b'b'), name='decoded')
    digest = WaitingHash()
    update_hashes(stream, (digest,))
    assert all(thread != caller for thread in digest.threads)
    assert digest.value == hashlib.sha256(first + b'b').hexdigest()


def test_overlapped_hash_failure_restores_stream_position(hash_threads: None) -> None:
    class DecodedStream(BytesIO):
        __slots__ = ()

        _overlap_hashing = True

    class FailingHash(_RecordingHash, name='failing overlap'):
        __slots__ = ()

        def update(self: Self, data: bytes) -> None:
            raise OSError('digest failed')

    data = bytes(1024 * 1024)
    stream = DecodedStream(data + b'b')
    with pytest.raises(OSError, match='digest failed'):
        update_hashes(stream, (FailingHash(),))
    assert stream.tell() == len(data)
    assert stream.read() == b'b'
    with reserve_threads(2) as reservation:
        assert reservation.count == 2


def test_update_hashes_repeated_digest(hash_threads: None) -> None:
    first = b'a' * (1024 * 1024)
    last = b'b'
    digest = _RecordingHash()
    update_hashes(BytesIO(first + last), (digest, digest))
    assert digest.threads == [get_ident()] * 4
    assert digest.value == hashlib.sha256(first + first + last + last).hexdigest()


def test_update_hashes_small_input_stays_on_calling_thread(hash_threads: None) -> None:
    data = b'abcd'
    digests = (_RecordingHash(), _RecordingHash())
    update_hashes(BytesIO(data), digests)
    assert all(digest.threads == [get_ident()] for digest in digests)
    assert all(digest.value == hashlib.sha256(data).hexdigest() for digest in digests)


def test_hash_stream_respects_size(hash_threads: None) -> None:
    data = b'abcd' * (64 * 1024)
    stream = BytesIO(data + b'trailer')
    stream.seek(2)
    digests = (_RecordingHash(), _RecordingHash())
    hash_module._hash_stream(stream, digests, size=len(data))

    assert stream.tell() == 2
    assert all(digest.value == hashlib.sha256(data).hexdigest() for digest in digests)
    assert get_ident() not in digests[1].threads

    with pytest.raises(ValueError, match='Truncated stream data'):
        hash_module._hash_stream(stream, digests, size=len(data) + len(b'trailer') + 1)

    assert stream.tell() == 2


def test_hash_stream_releases_threads_on_worker_failure(hash_threads: None) -> None:
    caller = get_ident()

    class FailingHash(_RecordingHash, name='failing'):
        __slots__ = ()

        def update(self: Self, data: bytes) -> None:
            assert get_ident() != caller
            raise OSError('worker failed')

    stream = BytesIO(b'data' * (64 * 1024))
    stream.seek(2)
    with pytest.raises(OSError, match='worker failed'):
        hash_module._hash_stream(stream, (_RecordingHash(), FailingHash()))

    assert stream.tell() == 2
    with reserve_threads(2) as reservation:
        assert reservation.count == 2


class _HeaderHash(RAHeaderlessMD5, header_size=4, header_regex=re.compile(b'HEAD')):
    __slots__ = ()


@pytest.mark.parametrize('header', (b'', b'HEAD'))
@pytest.mark.parametrize('payload', (b'', b'x', b'abc', b'abcd', b'abcdefgh', bytes(range(32))))
@pytest.mark.parametrize('chunk_size', (1, 3, 8, 64))
def test_headerless_md5(header: bytes, payload: bytes, chunk_size: int) -> None:
    '''Hashes MUST include every payload byte regardless of header presence or chunk boundaries.'''
    state = _HeaderHash()
    data = header + payload
    state.update(b'')

    for offset in range(0, len(data), chunk_size):
        state.update(data[offset:offset + chunk_size])

    state.update(b'')
    expected = hashlib.md5(payload, usedforsecurity=False).hexdigest()
    assert state.value == expected
    assert state.value == expected


@pytest.mark.parametrize('data', (b'HEADabcdefghijkl', b'abcdefghijklmnop'))
def test_digest_during_updates(data: bytes) -> None:
    '''Reading a digest MUST preserve buffered data and allow subsequent updates.'''
    state = _HeaderHash()

    for length in range(1, len(data) + 1):
        state.update(data[length - 1:length])
        prefix = data[:length]
        expected_data = prefix[4:] if prefix.startswith(b'HEAD') else prefix
        expected = hashlib.md5(expected_data, usedforsecurity=False).hexdigest()
        assert state.value == expected
        assert state.value == expected


@pytest.mark.parametrize('data, normalized', (
    (b'', b'\n'),
    (b'abc', b'abc\n'),
    (b'abc\n', b'abc\n'),
    (b'abc\r\n', b'abc\n'),
    (b'abc\r', b'abc\n'),
    (b'\n', b'\n'),
    (b'\r', b'\n'),
    (b'\r\n', b'\n'),
    (b'a\nb', b'a\nb\n'),
    (b'a\r\nb\r\n', b'a\nb\n'),
    (b'a\rb\rc', b'a\nb\nc\n'),
    (b'a\n\nb\n', b'a\n\nb\n'),
    (b'a\r\n\r\nb', b'a\n\nb\n'),
    (b'a\r\rb', b'a\n\nb\n'),
    (b'a\n\rb', b'a\n\nb\n'),
    (b'a\r\r\nb', b'a\n\nb\n'),
    (b':00000001FF\r\n', b':00000001FF\n'),
))
@pytest.mark.parametrize('chunk_size', (1, 2, 3, 64))
def test_text_md5(data: bytes, normalized: bytes, chunk_size: int) -> None:
    '''Every line ending MUST be hashed as a line feed, and one MUST be added to data without a final line ending.

       The expected data follows rc_hash_text() of rcheevos, which ends
       a line at a carriage return or a line feed, hashes a line feed
       after every line, and skips one carriage return followed by one
       line feed:
       https://github.com/RetroAchievements/rcheevos/blob/master/src/rhash/hash_rom.c'''
    state = RATextMD5()
    state.update(b'')

    for offset in range(0, len(data), chunk_size):
        state.update(data[offset:offset + chunk_size])

    state.update(b'')
    expected = hashlib.md5(normalized, usedforsecurity=False).hexdigest()
    assert state.value == expected
    assert state.value == expected


def test_text_md5_digest_during_updates() -> None:
    '''Reading a digest MUST NOT consume a pending carriage return or add a line ending to later data.'''
    state = RATextMD5()
    state.update(b'a\r')
    assert state.value == hashlib.md5(b'a\n', usedforsecurity=False).hexdigest()
    state.update(b'\nb')
    assert state.value == hashlib.md5(b'a\nb\n', usedforsecurity=False).hexdigest()
    state.update(b'c\n')
    assert state.value == hashlib.md5(b'a\nbc\n', usedforsecurity=False).hexdigest()


class _FakeROM:
    '''Provides the parts of a ROM used by Hashes.'''
    __slots__ = ('_hash_data', 'hashes')

    _hash_components: ClassVar[frozendict[str, BytesIO]] = frozendict()
    _hash_container: ClassVar[frozendict[str, ContainerHash]] = frozendict()
    _component_storage_digests: ClassVar[frozendict[str, frozendict[str, RecordedDigest]]] = frozendict()
    _whole_storage_digests: ClassVar[frozendict[str, RecordedDigest]] = frozendict()

    @property
    def _whole_hash_data(self: Self) -> BytesIO:
        return self._hash_data

    def __init__(self: Self, data: bytes) -> None:
        self._hash_data = BytesIO(data)
        self.hashes: Hashes | None = None


class _FailingHash(DeferredHash, name='Failing'):
    '''Deferred hash that fails a set number of times before succeeding.'''
    __slots__ = ()
    failures: ClassVar[int] = 0

    def update(self: Self, rom: ROM) -> None:
        if _FailingHash.failures:
            _FailingHash.failures -= 1
            raise OSError('hash failed')

    @property
    def value(self: Self) -> str:
        return 'ok'


def _hashes(data: bytes) -> Hashes:
    rom = _FakeROM(data)
    hashes = Hashes(cast('ROM', rom), _FailingHash, LibRetroCRC)
    rom.hashes = hashes
    return hashes


def test_hashes_populate() -> None:
    '''Every hash MUST be computed, including deferred hashes that use other hashes of the ROM.'''
    _FailingHash.failures = 0
    hashes = _hashes(b'abc')
    crc = f'{zlib.crc32(b"abc"):08x}'
    assert len(hashes) == len(available_hashes())
    assert 'md5' in hashes
    assert hashes['md5'] == hashlib.md5(b'abc', usedforsecurity=False).hexdigest()
    assert hashes.info['libretro_crc'] == f'{str(hashes["crc32"]).upper()}|crc'
    assert hashes['crc32'] == crc
    assert set(hashes.info) == {*(HASH_SELECTORS[name] for name in DEFAULT_HASHES), 'components', 'container'}


#: The names of the standard digests, which are CRC32, every algorithm in hashlib.algorithms_guaranteed, BLAKE2b with a
#: 32-byte digest, BLAKE3, and the 64 and 128 bit XXH3 hashes.
STANDARD: Final = (
    'crc32', 'md5', 'sha1', 'sha224', 'sha256', 'sha384', 'sha512', 'sha3_224', 'sha3_256', 'sha3_384', 'sha3_512', 'blake2b',
    'blake2b_256', 'blake2s', 'blake3', 'shake_128', 'shake_256', 'xxh3_64', 'xxh3_128',
)

#: The names of the standard digests that need an optional dependency.
OPTIONAL: Final = ('blake3', 'xxh3_64', 'xxh3_128')


def _standard_digest(name: str, data: bytes) -> str:
    match name:
        case 'crc32':
            return f'{zlib.crc32(data):08x}'
        case 'blake2b_256':
            return hashlib.blake2b(data, digest_size=32).hexdigest()
        case 'shake_128':
            return hashlib.shake_128(data).hexdigest(0x20)
        case 'shake_256':
            return hashlib.shake_256(data).hexdigest(0x40)
        case 'blake3':
            return blake3.blake3(data).hexdigest()
        case 'xxh3_64':
            return xxhash.xxh3_64_hexdigest(data)
        case 'xxh3_128':
            return xxhash.xxh3_128_hexdigest(data)
        case _:
            return hashlib.new(name, data).hexdigest()


def test_hash_selectors_cover_hashlib() -> None:
    '''Every algorithm in hashlib.algorithms_guaranteed and the optional hashes MUST be selectable, before the identifiers.'''
    assert set(STANDARD) == {'crc32', *hashlib.algorithms_guaranteed, 'blake2b_256', *OPTIONAL}
    assert OPTIONAL_HASHES == {'blake3': 'blake3', 'xxh3_64': 'xxhash', 'xxh3_128': 'xxhash'}
    assert tuple(HASH_SELECTORS) == (*STANDARD, 'ra_hash', 'lr_crc', 'libretro_derived_id')
    assert DEFAULT_HASHES == ('crc32', 'md5', 'sha1', 'sha256', 'ra_hash', 'lr_crc', 'libretro_derived_id')


def test_all_standard_digests() -> None:
    '''Every standard digest MUST match the standard library, with 256 and 512 bit SHAKE128 and SHAKE256 digests.'''
    _FailingHash.failures = 0
    data = b'abc' * 0x1000
    hashes = _hashes(data)
    names = tuple(name for name in STANDARD if name not in OPTIONAL)
    expected = {name: _standard_digest(name, data) for name in names}

    with select_hashes(names):
        info = hashes.info

    assert {name: info[name] for name in names} == expected
    assert {name: hashes[name] for name in names} == expected


# RFC 7693 gives test values only for BLAKE2b-512 and BLAKE2s-256, and no authoritative source publishes BLAKE2b-256
# values, so these were computed once with hashlib.blake2b(digest_size=32). The test checks that the 32-byte digest size
# is passed through.
@pytest.mark.parametrize(('data', 'expected'), (
    (b'', '0e5751c026e543b2e8ab2eb06099daa1d1e5df47778f7787faab45cdf12fe3a8'),  # pragma: allowlist secret
    (b'abc', 'bddd813c634239723171ef3fee98579b94964e3bb1cb3e427262c8c068d52319'),  # pragma: allowlist secret
))
def test_blake2b_256(data: bytes, expected: str) -> None:
    '''BLAKE2b-256 MUST give the 32-byte BLAKE2b digest, be available, be part of all, and not be a default hash.'''
    digest = HashlibHash('blake2b', digest_size=32)
    digest.update(data)

    assert digest.value == expected
    assert 'blake2b_256' in available_hashes()
    assert 'blake2b_256' in parse_hash_selection('all')
    assert 'blake2b_256' not in DEFAULT_HASHES
    with select_hashes(('blake2b_256',)):
        assert _hashes(data).info['blake2b_256'] == expected


def test_hashlib_hash_digest_size() -> None:
    '''HashlibHash MUST pass a digest size to BLAKE2s, and MUST reject one for algorithms that do not take it.'''
    digest = HashlibHash('blake2s', digest_size=16)
    digest.update(b'abc')

    assert digest.value == hashlib.blake2s(b'abc', digest_size=16).hexdigest()
    with pytest.raises(ValueError, match='sha256 does not take a digest size'):
        HashlibHash('sha256', digest_size=16)


@pytest.mark.parametrize(('name', 'length'), (('blake3', 0x40), ('xxh3_64', 0x10), ('xxh3_128', 0x20)))
def test_optional_digests(name: str, length: int) -> None:
    '''The optional digests MUST match one-shot hashing with their packages, and continue after being read.'''
    pytest.importorskip(OPTIONAL_HASHES[name])
    expected = _standard_digest(name, b'abc')
    digest = BLAKE3Hash() if name == 'blake3' else XXH3Hash(64 if name == 'xxh3_64' else 128)
    digest.update(b'a')
    assert digest.value
    digest.update(b'bc')

    assert digest.value == expected
    assert len(digest.value) == length
    assert name in available_hashes()
    with select_hashes((name,)):
        assert _hashes(b'abc').info[name] == expected


@pytest.mark.usefixtures('missing_optional_hashes')
def test_optional_digests_missing() -> None:
    '''Hashes whose package is missing MUST NOT be available, selected, or part of Hashes, with an error naming the extra.'''
    expected = tuple(name for name in HASH_SELECTORS if name not in OPTIONAL)
    assert available_hashes() == expected
    assert parse_hash_selection('all') == expected
    assert normalize_hash_names(('md5', 'SHA256')) == ('md5', 'sha256')

    with pytest.raises(ValueError, match=re.escape("Unavailable hash names: 'xxh3_128' (install frit-core[xxhash] to use them)")):
        normalize_hash_names(('md5', 'xxh3_128'))

    with pytest.raises(ValueError, match=re.escape("'blake3', 'xxh3_64' (install frit-core[blake3], frit-core[xxhash] to")):
        normalize_hash_names(('xxh3_64', 'BLAKE3'))

    with pytest.raises(ValueError, match=re.escape("Unavailable hash names: 'xxh3_64'")):
        parse_hash_selection('+xxh3_64')

    with pytest.raises(ValueError, match='Unavailable hash names'), select_hashes(('blake3',)):
        pytest.fail('The selection was applied')

    _FailingHash.failures = 0
    hashes = _hashes(b'abc')
    identifiers = ('retroachievements_hash', 'libretro_crc', 'libretro_derived_id')
    assert tuple(hashes) == (*(name for name in STANDARD if name not in OPTIONAL), *identifiers)
    assert 'blake3' not in hashes

    with select_hashes(expected):
        assert set(hashes.info) == {*expected[:-3], *identifiers, 'components', 'container'}


@pytest.mark.parametrize(('name', 'length'), (('shake_128', 0x20), ('shake_256', 0x40)))
def test_shake_hash(name: Literal['shake_128', 'shake_256'], length: int) -> None:
    '''SHAKE digests MUST cover all updates, and reading them MUST NOT prevent further updates.'''
    shake = hashlib.shake_128 if name == 'shake_128' else hashlib.shake_256
    digest = ShakeHash(name)
    assert digest.value == shake(b'').hexdigest(length)
    digest.update(b'ab')
    assert digest.value == shake(b'ab').hexdigest(length)
    digest.update(b'c')
    assert digest.value == shake(b'abc').hexdigest(length)


def test_hashes_retry_after_failure() -> None:
    '''A failure while computing a hash MUST NOT leave it partially computed, and MUST NOT affect other hashes.'''
    _FailingHash.failures = 1
    hashes = _hashes(b'abc')
    assert hashes['md5'] == hashlib.md5(b'abc', usedforsecurity=False).hexdigest()

    with pytest.raises(OSError, match='hash failed'):
        hashes['retroachievements_hash']

    assert hashes['retroachievements_hash'] == 'ok'
    assert hashes['sha1'] == hashlib.sha1(b'abc', usedforsecurity=False).hexdigest()


class _CountingStream(BytesIO):
    '''Counts the reads made from it.'''
    __slots__ = ('reads',)

    def __init__(self: Self, data: bytes) -> None:
        super().__init__(data)
        self.reads = 0

    def read(self: Self, size: int | None = -1, /) -> bytes:
        self.reads += 1
        return super().read(size)


def test_hashes_computed_on_demand() -> None:
    '''A deferred hash MUST NOT require reading the data of the ROM, and full hashes MUST be computed in one pass.'''
    _FailingHash.failures = 0
    data = bytes(range(256)) * 0x2000
    rom = _FakeROM(b'')
    stream = _CountingStream(data)
    rom._hash_data = stream
    hashes = Hashes(cast('ROM', rom), _FailingHash, LibRetroCRC)
    rom.hashes = hashes

    assert hashes['retroachievements_hash'] == 'ok'
    assert stream.reads == 0

    # The libretro CRC uses the CRC32, which computes every full hash.
    assert hashes['libretro_crc'] == f'{zlib.crc32(data):08X}|crc'
    reads = stream.reads
    assert reads == 3
    assert hashes['sha256'] == hashlib.sha256(data, usedforsecurity=False).hexdigest()
    assert hashes['md5'] == hashlib.md5(data, usedforsecurity=False).hexdigest()
    assert hashes.info['sha1'] == hashlib.sha1(data, usedforsecurity=False).hexdigest()
    assert stream.reads == reads


class _SelfReferentialHash(DeferredHash, name='Self'):
    '''Deferred hash that uses itself.'''
    __slots__ = ()

    def update(self: Self, rom: ROM) -> None:
        rom.hashes['retroachievements_hash']

    @property
    def value(self: Self) -> str:
        return ''


def test_hashes_errors() -> None:
    rom = _FakeROM(b'abc')
    hashes = Hashes(cast('ROM', rom), _SelfReferentialHash, LibRetroCRC)
    rom.hashes = hashes

    with pytest.raises(RuntimeError, match='retroachievements_hash hash requires itself'):
        hashes['retroachievements_hash']

    with pytest.raises(KeyError):
        hashes['unknown']

    invalid = Hashes(cast('ROM', rom), cast('type[DeferredHash]', object), LibRetroCRC)

    with pytest.raises(RuntimeError, match='Invalid type for the retroachievements_hash hash'):
        invalid['retroachievements_hash']


class _FlakyStream(BytesIO):
    '''Fails the second read once, after the first block has been hashed.'''
    __slots__ = ('reads', 'failed')

    def __init__(self: Self, data: bytes) -> None:
        super().__init__(data)
        self.reads = 0
        self.failed = False

    def read(self: Self, size: int | None = -1, /) -> bytes:
        self.reads += 1

        if self.reads == 2 and not self.failed:
            self.failed = True
            raise OSError('read failed')

        return super().read(size)


def test_hashes_retry_after_read_failure() -> None:
    '''A read failure part way through hashing MUST NOT corrupt the hashes computed on retry.'''
    _FailingHash.failures = 0
    data = bytes(range(256)) * 0x1000 * 2
    rom = _FakeROM(b'')
    rom._hash_data = _FlakyStream(data)
    hashes = Hashes(cast('ROM', rom), _FailingHash, LibRetroCRC)
    rom.hashes = hashes

    with pytest.raises(OSError, match='read failed'):
        hashes['md5']

    assert hashes['md5'] == hashlib.md5(data, usedforsecurity=False).hexdigest()
    assert hashes['libretro_crc'] == f'{str(hashes["crc32"]).upper()}|crc'


def test_hashes_concurrent_full_and_deferred() -> None:
    '''Concurrent full and deferred hash lookups MUST NOT corrupt stream reads or raise spurious recursion errors.'''
    from threading import Barrier, Thread
    from time import sleep

    data = bytes(range(256)) * 0x1000 * 2

    class SlowStream(BytesIO):
        __slots__ = ('inside', 'overlaps')

        def __init__(self: Self, raw: bytes) -> None:
            super().__init__(raw)
            self.inside = 0
            self.overlaps = 0

        def read(self: Self, size: int | None = -1, /) -> bytes:
            self.inside += 1
            if self.inside > 1:
                self.overlaps += 1
            sleep(0.005)
            try:
                return super().read(size)
            finally:
                self.inside -= 1

    class SlowDeferred(DeferredHash, name='slow_deferred'):
        __slots__ = ('_value',)

        def __init__(self: Self) -> None:
            self._value = ''

        def update(self: Self, rom: ROM) -> None:
            sleep(0.02)
            self._value = f'deferred:{rom.hashes["crc32"]}'

        @property
        def value(self: Self) -> str:
            return self._value

    stream = SlowStream(data)
    rom = _FakeROM(b'')
    rom._hash_data = stream
    hashes = Hashes(cast('ROM', rom), SlowDeferred, LibRetroCRC)
    rom.hashes = hashes

    expected_md5 = hashlib.md5(data, usedforsecurity=False).hexdigest()
    expected_sha1 = hashlib.sha1(data, usedforsecurity=False).hexdigest()

    barrier = Barrier(4)
    results: dict[str, str | None] = {}
    errors: list[BaseException] = []

    def lookup(key: str, slot: str) -> None:
        barrier.wait()
        try:
            results[slot] = hashes[key]
        except BaseException as exc:
            errors.append(exc)

    threads = [
        Thread(target=lookup, args=('md5', 'md5')),
        Thread(target=lookup, args=('sha1', 'sha1')),
        Thread(target=lookup, args=('retroachievements_hash', 'ra1')),
        Thread(target=lookup, args=('retroachievements_hash', 'ra2')),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    assert stream.overlaps == 0
    assert results['md5'] == expected_md5
    assert results['sha1'] == expected_sha1
    assert results['ra1'] == results['ra2'] == f'deferred:{hashes["crc32"]}'


ALL: Final = DEFAULT_HASHES


@pytest.mark.parametrize(('value', 'current', 'expected'), (
    ('', ALL, ()),
    (' , ', ALL, ()),
    ('sha1,crc32', ALL, ('crc32', 'sha1')),
    ('SHA1, Ra_Hash', ALL, ('sha1', 'ra_hash')),
    ('md5,+sha1,-md5', ALL, ('sha1',)),
    ('md5,sha1,md5', ALL, ('md5', 'sha1')),
    ('-sha256', ALL, ('crc32', 'md5', 'sha1', 'ra_hash', 'lr_crc', 'libretro_derived_id')),
    ('-sha256', ('md5', 'sha256'), ('md5',)),
    ('+lr_crc', ('md5',), ('md5', 'lr_crc')),
    ('-md5,crc32', ('md5', 'sha1'), ('crc32', 'sha1')),
    ('default', ('md5',), ALL),
    ('default,-ra_hash', (), ('crc32', 'md5', 'sha1', 'sha256', 'lr_crc', 'libretro_derived_id')),
    ('-md5,DEFAULT', ('md5',), ALL),
    ('crc32,default,-sha1', (), ('crc32', 'md5', 'sha256', 'ra_hash', 'lr_crc', 'libretro_derived_id')),
    ('-crc32', (), ()),
    ('all', ('md5',), available_hashes()),
    ('ALL,-ra_hash,-lr_crc,-LIBRETRO_DERIVED_ID', (), tuple(name for name in STANDARD if name in available_hashes())),
    ('sha3_256,+BLAKE2B', ALL, ('sha3_256', 'blake2b')),
    ('+shake_256,-md5', ALL, ('crc32', 'sha1', 'sha256', 'shake_256', 'ra_hash', 'lr_crc', 'libretro_derived_id')),
    ('all,default', (), ALL),
))
def test_parse_hash_selection(value: str, current: tuple[str, ...], expected: tuple[str, ...]) -> None:
    '''Selections MUST apply their items in order, starting from `current` unless the first item is a bare hash name.'''
    assert parse_hash_selection(value, current) == expected


def test_parse_hash_selection_default_current() -> None:
    '''Selections MUST start from the default hashes when no current selection is given.'''
    assert parse_hash_selection('-md5') == ('crc32', 'sha1', 'sha256', 'ra_hash', 'lr_crc', 'libretro_derived_id')


@pytest.mark.parametrize('value', ('bogus', '+', 'md5,-bogus', '*md5', 'md5;sha1', '+-md5', '--md5'))
def test_parse_hash_selection_unknown(value: str) -> None:
    '''Unknown hash names MUST be rejected.'''
    with pytest.raises(ValueError, match='Unknown hash names'):
        parse_hash_selection(value)


@pytest.mark.parametrize(('items', 'current', 'expected'), (
    ((), ALL, ()),
    ((' sha1 ', 'CRC32'), ALL, ('crc32', 'sha1')),
    (('-md5', '+lr_crc'), ('md5', 'sha1'), ('sha1', 'lr_crc')),
    (('default', '-ra_hash'), (), ('crc32', 'md5', 'sha1', 'sha256', 'lr_crc', 'libretro_derived_id')),
    (('all', '-crc32'), (), tuple(name for name in available_hashes() if name != 'crc32')),
    (('sha512', 'shake_128'), ALL, ('sha512', 'shake_128')),
))
def test_apply_hash_selection(items: tuple[str, ...], current: tuple[str, ...], expected: tuple[str, ...]) -> None:
    '''Selection items MUST be applied in order, starting from `current` unless the first item is a bare hash name.'''
    assert apply_hash_selection(items, current) == expected


@pytest.mark.parametrize('items', (('',), ('md5', ' '), ('md5,sha1',), ('+',), ('+-md5',)))
def test_apply_hash_selection_invalid(items: tuple[str, ...]) -> None:
    '''Empty items and items that are not a single hash name MUST be rejected.'''
    with pytest.raises(ValueError, match='Unknown hash names'):
        apply_hash_selection(items)


def test_normalize_hash_names() -> None:
    '''Hash names MUST be matched ignoring case and returned once each in their canonical order.'''
    assert normalize_hash_names(('LR_CRC', 'md5', 'Md5', 'crc32')) == ('crc32', 'md5', 'lr_crc')
    assert normalize_hash_names(()) == ()

    assert normalize_hash_names(('SHAKE_256', 'sha3_224', 'blake2s')) == ('sha3_224', 'blake2s', 'shake_256')

    with pytest.raises(ValueError, match="Unknown hash names: 'all', 'default', 'x'"):
        normalize_hash_names(('md5', 'x', 'default', 'all'))


@pytest.fixture
def hashlib_names(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    '''Record the algorithms of the hashlib digests that Hashes computes over data, once for each digest.'''
    names: list[str] = []

    class Recording(HashlibHash, name='recording'):
        __slots__ = ('algorithm', 'updated')

        def __init__(self: Self, name: str, *, digest_size: int | None = None) -> None:
            super().__init__(name, digest_size=digest_size)
            self.algorithm = name
            self.updated = False

        def update(self: Self, data: bytes) -> None:
            if not self.updated:
                self.updated = True
                names.append(self.algorithm)

            super().update(data)

    monkeypatch.setattr(hash_module, 'HashlibHash', Recording)
    return names


def test_select_hashes_info(hashlib_names: list[str]) -> None:
    '''Unselected standard digests MUST be left out and not computed, and unselected identifiers MUST be Skipped.'''
    _FailingHash.failures = 0
    hashes = _hashes(b'abc')
    crc = f'{zlib.crc32(b"abc"):08x}'

    with select_hashes(('crc32', 'lr_crc')):
        assert hashes.info == {
            'crc32': crc,
            'retroachievements_hash': SKIPPED,
            'libretro_crc': f'{crc.upper()}|crc',
            'libretro_derived_id': SKIPPED,
            'components': {},
            'container': {},
        }

    assert hashlib_names == []

    with select_hashes(()):
        assert hashes.info == {
            **dict.fromkeys(('retroachievements_hash', 'libretro_crc', 'libretro_derived_id'), SKIPPED), 'components': {}, 'container': {},
        }

    # Direct access is not limited by the selection.
    with select_hashes(('crc32',)):
        assert hashes['md5'] == hashlib.md5(b'abc', usedforsecurity=False).hexdigest()

    assert hashlib_names == ['md5']
    info = hashes.info
    assert info['sha1'] == hashlib.sha1(b'abc', usedforsecurity=False).hexdigest()
    assert info['retroachievements_hash'] == 'ok'
    assert sorted(hashlib_names) == ['md5', 'sha1', 'sha256']


def test_select_hashes_unknown() -> None:
    '''Selecting unknown hash names MUST be rejected.'''
    with pytest.raises(ValueError, match='Unknown hash names'), select_hashes(('md5', 'retroachievements_hash')):
        pytest.fail('The selection was applied')


class _ComponentROM:
    '''Provides the parts of a ROM used by Hashes, with separate whole, identifier, and component streams.'''
    __slots__ = ('_hash_components', '_hash_data', '_whole_hash_data', 'hashes')

    _hash_container: ClassVar[frozendict[str, ContainerHash]] = frozendict()
    _component_storage_digests: ClassVar[frozendict[str, frozendict[str, RecordedDigest]]] = frozendict()
    _whole_storage_digests: ClassVar[frozendict[str, RecordedDigest]] = frozendict()

    def __init__(self: Self) -> None:
        self._hash_data = BytesIO(b'legacy')
        self._whole_hash_data = BytesIO(b'whole')
        self._hash_components = frozendict({'part': BytesIO(b'part'), 'all': self._whole_hash_data})
        self.hashes: Hashes | None = None


def _digests(data: bytes, names: tuple[str, ...]) -> dict[str, str]:
    return {name: f'{zlib.crc32(data):08x}' if name == 'crc32' else hashlib.new(name, data).hexdigest() for name in names}


def test_select_hashes_components_and_identifiers(hashlib_names: list[str]) -> None:
    '''Components and identifier inputs MUST only compute the selected digests and those the identifiers need.'''
    rom = _ComponentROM()
    hashes = Hashes(cast('ROM', rom), RAFullMD5, LibRetroCRC)
    rom.hashes = hashes

    with select_hashes(('sha1', 'ra_hash')):
        assert hashes.info == {
            'sha1': _digests(b'whole', ('sha1',))['sha1'],
            'retroachievements_hash': _digests(b'legacy', ('md5',))['md5'],
            'libretro_crc': SKIPPED,
            'libretro_derived_id': SKIPPED,
            'components': {'part': _digests(b'part', ('sha1',)), 'all': _digests(b'whole', ('sha1',))},
            'container': {},
        }

    # The identifier input is hashed with MD5 for RetroAchievements, together with the selected SHA1.
    assert sorted(hashlib_names) == ['md5', 'sha1', 'sha1', 'sha1']
    hashlib_names.clear()

    with select_hashes(('crc32', 'sha1')):
        assert hashes.components == {'part': _digests(b'part', ('crc32', 'sha1')), 'all': _digests(b'whole', ('crc32', 'sha1'))}

    assert hashlib_names == []
    standard = ('crc32', 'md5', 'sha1', 'sha256')
    info = hashes.info
    assert info['components'] == {'part': _digests(b'part', standard), 'all': _digests(b'whole', standard)}
    assert info['libretro_crc'] == f'{zlib.crc32(b"legacy"):08X}|crc'
    assert {k: info[k] for k in standard} == _digests(b'whole', standard)

    # Digests of the identifier input and of components are kept, so they are not computed again.
    hashlib_names.clear()
    assert hashes._legacy_digest('md5') == _digests(b'legacy', ('md5',))['md5']
    assert hashes.components == info['components']
    assert hashlib_names == []


class _StoredROM:
    '''A ROM whose container records a CRC32 for its whole byte stream.'''
    __slots__ = ('_hash_data', '_whole_storage_digests', 'hashes')

    _hash_components: ClassVar[frozendict[str, BytesIO]] = frozendict()
    _hash_container: ClassVar[frozendict[str, ContainerHash]] = frozendict()
    _component_storage_digests: ClassVar[frozendict[str, frozendict[str, RecordedDigest]]] = frozendict()

    @property
    def _whole_hash_data(self: Self) -> BytesIO:
        return self._hash_data

    def __init__(self: Self, data: bytes, recorded: str) -> None:
        self._hash_data = BytesIO(data)
        self.hashes: Hashes | None = None
        self._whole_storage_digests = frozendict({'game.bin:crc32': RecordedDigest(type='crc32', value=recorded)})


@pytest.fixture
def verify_recorded() -> Generator[None, None, None]:
    '''Verify recorded digests for the duration of a test.'''
    set_verify_recorded_hashes(True)
    try:
        yield
    finally:
        set_verify_recorded_hashes(False)


def test_verify_recorded_hashes_setting(verify_recorded: None) -> None:
    '''The verification setting MUST be reported as it was last set.'''
    assert get_verify_recorded_hashes()
    set_verify_recorded_hashes(False)
    assert not get_verify_recorded_hashes()


def test_recorded_digest_trusted() -> None:
    '''Recorded digests MUST be used without reading the data, and reported as unverified, by default.'''
    rom = _StoredROM(b'data', 'deadbeef')
    hashes = Hashes(cast('ROM', rom), LibRetroCRC, RAFullMD5)

    with select_hashes(('crc32',)):
        assert hashes['crc32'] == 'deadbeef'
    assert rom._hash_data.tell() == 0
    assert hashes['md5'] == hashlib.md5(b'data', usedforsecurity=False).hexdigest()
    assert hashes['crc32'] == 'deadbeef'
    assert hashes.container == {'game.bin:crc32': ContainerHash(type='crc32', value='deadbeef', valid=None)}


@pytest.mark.parametrize('matches', (False, True))
def test_recorded_digest_verified(matches: bool, verify_recorded: None) -> None:
    '''Verified recorded digests MUST be compared against the digests computed from the data.'''
    crc = f'{zlib.crc32(b"data"):08x}'
    hashes = Hashes(cast('ROM', _StoredROM(b'data', crc if matches else 'deadbeef')), LibRetroCRC, RAFullMD5)

    assert hashes['crc32'] == crc
    assert hashes.container['game.bin:crc32'].valid is matches


def test_trusted_digest_reverified() -> None:
    '''A digest trusted before verification was enabled MUST be computed again when the container is verified.'''
    hashes = Hashes(cast('ROM', _StoredROM(b'data', 'deadbeef')), LibRetroCRC, RAFullMD5)

    assert hashes['crc32'] == 'deadbeef'
    set_verify_recorded_hashes(True)
    try:
        assert hashes.container['game.bin:crc32'].valid is False
    finally:
        set_verify_recorded_hashes(False)
    assert hashes['crc32'] == f'{zlib.crc32(b"data"):08x}'


def test_verify_recorded_hashes_block(verify_recorded: None) -> None:
    '''The setting of a block MUST replace that of the process, and that of any block around it, until the block is left.'''
    with verify_recorded_hashes(False):
        assert not get_verify_recorded_hashes()
        with verify_recorded_hashes():
            assert get_verify_recorded_hashes()
        set_verify_recorded_hashes(True)
        assert not get_verify_recorded_hashes()
        with pytest.raises(KeyError), verify_recorded_hashes():
            raise KeyError
        assert not get_verify_recorded_hashes()
    assert get_verify_recorded_hashes()


def test_verify_recorded_hashes_threads() -> None:
    '''A block in one thread MUST NOT change the setting of another thread.'''
    entered, checked = Event(), Event()

    def verify() -> bool:
        with verify_recorded_hashes():
            entered.set()
            assert checked.wait(10)
            return get_verify_recorded_hashes()

    with ThreadPoolExecutor(1) as executor:
        future = executor.submit(verify)
        assert entered.wait(10)
        try:
            assert not get_verify_recorded_hashes()
        finally:
            checked.set()
        assert future.result()


def test_verify_recorded_hashes_archive(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''A wrong CRC32 recorded by a ZIP archive MUST be trusted outside of a block, and MUST NOT be returned in one.'''
    path = tmp_path / 'game.zip'
    # The header is far from the end of the data, as reading that far would already check the CRC32.
    data = get_test_data('synthetic.sms').read_bytes() + bytes(0x20_0000)
    recorded = zlib.crc32(data)
    with ZipFile(path, 'w') as archive:
        archive.writestr('game.sms', data)
    path.write_bytes(path.read_bytes().replace(recorded.to_bytes(4, 'little'), (recorded ^ 1).to_bytes(4, 'little')))

    with select_hashes(('crc32',)):
        assert SMSModern(path / 'game.sms').hashes['crc32'] == f'{recorded ^ 1:08x}'

        with verify_recorded_hashes(), pytest.raises(Exception, match='CRC'):
            SMSModern(path / 'game.sms').hashes['crc32']


def test_recorded_digest_unknown_type() -> None:
    '''Recorded digests of an unknown type MUST NOT replace computed digests.'''
    rom = _StoredROM(b'data', 'deadbeef')
    rom._whole_storage_digests = frozendict({'game.bin:other': RecordedDigest(type='other', value='deadbeef')})
    hashes = Hashes(cast('ROM', rom), LibRetroCRC, RAFullMD5)

    assert hashes['crc32'] == f'{zlib.crc32(b"data"):08x}'


class _StoredComponentROM:
    '''A ROM with archive-recorded CRC32s for a separate component and a component that is the whole stream.'''
    __slots__ = ('_component_storage_digests', '_hash_components', '_hash_data', '_whole_hash_data', 'hashes')

    _hash_container: ClassVar[frozendict[str, ContainerHash]] = frozendict()
    _whole_storage_digests: ClassVar[frozendict[str, RecordedDigest]] = frozendict()

    def __init__(self: Self) -> None:
        self._hash_data = BytesIO(b'whole')
        self._whole_hash_data = self._hash_data
        self._hash_components = frozendict({'part': BytesIO(b'part'), 'all': self._whole_hash_data})
        self._component_storage_digests = frozendict({
            name: frozendict({f'{name}.bin:crc32': RecordedDigest(type='crc32', value='deadbeef')}) for name in ('part', 'all')
        })
        self.hashes: Hashes | None = None


def test_recorded_component_digests() -> None:
    '''Recorded component digests MUST be used by default, and computed again from the data once verification is enabled.'''
    hashes = Hashes(cast('ROM', _StoredComponentROM()), LibRetroCRC, RAFullMD5)

    with select_hashes(('crc32',)):
        assert hashes.components['part'] == {'crc32': 'deadbeef'}
        set_verify_recorded_hashes(True)
        try:
            container = hashes.container
        finally:
            set_verify_recorded_hashes(False)
        assert hashes.components['part'] == {'crc32': f'{zlib.crc32(b"part"):08x}'}
    assert container == {
        f'{name}.bin:crc32': ContainerHash(type='crc32', value='deadbeef', valid=False) for name in ('part', 'all')
    }


def test_recorded_component_digests_unselected(verify_recorded: None) -> None:
    '''Recorded component digests that are not selected MUST still be verified against the data.'''
    rom = _StoredComponentROM()
    crc = f'{zlib.crc32(b"part"):08x}'
    rom._component_storage_digests = frozendict({
        'part': frozendict({'part.bin:crc32': RecordedDigest(type='crc32', value=crc)}),
        'all': frozendict({'all.bin:other': RecordedDigest(type='other', value='deadbeef')}),
    })
    hashes = Hashes(cast('ROM', rom), LibRetroCRC, RAFullMD5)

    with select_hashes(('md5',)):
        container = hashes.container
    assert container['part.bin:crc32'].valid is True
    assert container['all.bin:other'].valid is False


@pytest.mark.parametrize(('value', 'current', 'expected'), (
    ('+sha512', None, ('crc32', 'md5', 'sha512')),
    ('-md5', None, ('crc32',)),
    ('-md5', ('md5', 'sha1'), ('sha1',)),
    ('sha1', None, ('sha1',)),
    ('sha1,default', None, ('crc32', 'md5')),
    ('all', None, ('crc32', 'md5', 'sha1', 'sha512')),
    ('', None, ()),
))
def test_hash_selection_allowed(value: str, current: tuple[str, ...] | None, expected: tuple[str, ...]) -> None:
    '''Selections MUST use the given default, and only the given names.'''
    allowed, default = ('sha512', 'sha1', 'md5', 'crc32'), ('md5', 'crc32')
    items = [item for item in value.split(',') if item]
    assert parse_hash_selection(value, current, allowed=allowed, default=default) == expected
    assert apply_hash_selection(items, current, allowed=allowed, default=default) == expected


@pytest.mark.parametrize('value', ('sha256', '+ra_hash', '-lr_crc'))
def test_hash_selection_not_allowed(value: str) -> None:
    '''Names that are not allowed MUST be rejected, listing only the allowed ones.'''
    with pytest.raises(ValueError, match=re.escape('(known names: crc32, md5)')):
        parse_hash_selection(value, allowed=('md5', 'crc32'), default=('md5',))


def test_hash_selection_default_iterator() -> None:
    '''A default that can only be iterated once MUST be usable for the starting selection and every `default` item.'''
    selected = apply_hash_selection(('+sha512', 'default', '-md5', 'default'), default=iter(('md5', 'crc32')))
    assert selected == ('crc32', 'md5')


def test_hash_data_without_algorithms() -> None:
    '''Data MUST NOT be read if no hashes are requested.'''
    class Unreadable(BytesIO):
        __slots__ = ()

        def read(self: Self, size: int | None = -1) -> bytes:
            pytest.fail('The data was read')

    assert hash_data(Unreadable(b'data'), ()) == {}


def _rows(hashes: Hashes) -> dict[tuple[str, str], tuple[str | None, int | None, bool | None]]:
    '''Return what Hashes.known() returns by view and algorithm.'''
    known = hashes.known()
    rows = {(value.view, value.algorithm): (value.value, value.size, value.valid) for value in known}
    assert len(rows) == len(known)
    return rows


def test_known_hashes(hashlib_names: list[str]) -> None:
    '''known() MUST return exactly the hashes computed so far, by view, without computing any.'''
    hashes = Hashes(cast('ROM', _ComponentROM()), RAFullMD5, LibRetroCRC)
    assert hashes.known() == ()

    whole = _digests(b'whole', ('sha1',))['sha1']
    with select_hashes(('sha1',)):
        assert hashes['sha1'] == whole
        # A component that is the whole ROM shares its digests.
        assert _rows(hashes) == {
            ('rom', 'sha1'): (whole, 5, None),
            ('rom/components/all', 'sha1'): (whole, 5, None),
        }
        assert hashes.components
    hashlib_names.clear()
    assert _rows(hashes) == {
        ('rom', 'sha1'): (whole, 5, None),
        ('rom/components/all', 'sha1'): (whole, 5, None),
        ('rom/components/part', 'sha1'): (_digests(b'part', ('sha1',))['sha1'], 4, None),
    }
    assert hashlib_names == []


def test_known_hashes_without_whole_stream() -> None:
    '''Hashes that do not apply MUST be returned by known() as None, with the size of all components.'''
    rom = _ComponentROM()
    rom._hash_components = frozendict({'a': BytesIO(b'part'), 'b': BytesIO(b'other')})
    setattr(rom, '_whole_hash_data', None)
    hashes = Hashes(cast('ROM', rom), LibRetroCRC, RAFullMD5)

    with select_hashes(('crc32',)):
        assert hashes['crc32'] is None
        assert hashes.components
    assert _rows(hashes) == {
        ('rom', 'crc32'): (None, 9, None),
        ('rom/components/a', 'crc32'): (_digests(b'part', ('crc32',))['crc32'], 4, None),
        ('rom/components/b', 'crc32'): (_digests(b'other', ('crc32',))['crc32'], 5, None),
    }


def test_known_container_hashes() -> None:
    '''known() MUST return checksums of the container, once they were all worked out.'''
    hashes = Hashes(cast('ROM', _StoredROM(b'data', 'deadbeef')), LibRetroCRC, RAFullMD5)
    assert hashes.container
    assert _rows(hashes) == {('container/game.bin:crc32', 'crc32'): ('deadbeef', 0, None)}


def test_preload_hashes(hashlib_names: list[str]) -> None:
    '''Preloaded hashes MUST be used instead of being computed, and other hashes MUST still be computed.'''
    original = _ComponentROM()
    source = original.hashes = Hashes(cast('ROM', original), RAFullMD5, LibRetroCRC)
    with select_hashes(('sha1', 'ra_hash')):
        expected = source.info
    known = source.known()

    rom = _ComponentROM()
    hashes = Hashes(cast('ROM', rom), RAFullMD5, LibRetroCRC)
    hashes.preload(known)
    hashlib_names.clear()
    with select_hashes(('sha1', 'ra_hash')):
        assert hashes.info == expected
    assert hashlib_names == []
    assert rom._whole_hash_data.tell() == 0
    assert set(hashes.known()) == set(known)

    with select_hashes(('md5',)):
        assert hashes['md5'] == _digests(b'whole', ('md5',))['md5']
        assert hashes.components == {name: _digests(data, ('md5',)) for name, data in (('part', b'part'), ('all', b'whole'))}


def test_preload_container_hashes(verify_recorded: None) -> None:
    '''Preloaded checksums of the container MUST be used without verifying them again.'''
    rom = _StoredROM(b'data', 'deadbeef')
    hashes = Hashes(cast('ROM', rom), LibRetroCRC, RAFullMD5)
    hashes.preload((HashValue(view='container/game.bin:crc32', algorithm='crc32', value='deadbeef', size=0, valid=False),))
    assert hashes.container == {'game.bin:crc32': ContainerHash(type='crc32', value='deadbeef', valid=False)}
    assert rom._hash_data.tell() == 0


def test_preload_ignores_unusable() -> None:
    '''preload() MUST ignore unknown algorithms and views, and keep that a hash does not apply.'''
    hashes = Hashes(cast('ROM', _FakeROM(b'data')), LibRetroCRC, RAFullMD5)
    hashes.preload((
        HashValue(view='rom', algorithm='unknown', value='x', size=4),
        HashValue(view='rom', algorithm='libretro_crc', value=None, size=4),
        HashValue(view='rom/components/a', algorithm='unknown', value='x', size=4),
        HashValue(view='rom/components/a', algorithm='crc32', value=None, size=4),
        HashValue(view='files/a/rom', algorithm='crc32', value='x', size=4),
    ))
    assert _rows(hashes) == {('rom', 'libretro_crc'): (None, 4, None), ('rom', 'libretro_derived_id'): (None, 4, None)}
    assert all(hashes[name] is None for name in ('libretro_crc', 'libretro_derived_id'))


@pytest.mark.parametrize('access', ('whole', 'components', 'container', 'preload'))
def test_preload_after_use(access: str) -> None:
    '''preload() MUST fail once any hash is known.'''
    hashes = Hashes(cast('ROM', _StoredComponentROM()), LibRetroCRC, RAFullMD5)
    value = HashValue(view='rom', algorithm='md5', value='x', size=5)
    with select_hashes(('md5',)):
        match access:
            case 'whole':
                assert hashes['md5']
            case 'components':
                assert hashes.components
            case 'container':
                assert hashes.container
            case _:
                hashes.preload((value,))
    with pytest.raises(RuntimeError, match='before any'):
        hashes.preload((value,))


class _ViewROM:
    '''Provides the parts of a ROM used by Hashes.match_digests(), with a view of the whole byte stream and views of other data.'''
    __slots__ = ('_hash_data', '_whole_hash_data', '_whole_storage_digests', 'hashes', 'match_views')

    _hash_components: ClassVar[frozendict[str, BytesIO]] = frozendict()
    _hash_container: ClassVar[frozendict[str, ContainerHash]] = frozendict()
    _component_storage_digests: ClassVar[frozendict[str, frozendict[str, RecordedDigest]]] = frozendict()
    META: ClassVar[SimpleNamespace] = SimpleNamespace(trimming=None)

    def __init__(self: Self, *views: tuple[str, bytes], recorded: str | None = None) -> None:
        self._hash_data = self._whole_hash_data = ROMFile(file=BytesIO(b'whole'), name='game.bin')
        self._whole_storage_digests = frozendict(
            {} if recorded is None else {'game.bin:crc32': RecordedDigest(type='crc32', value=recorded)},
        )
        self.match_views = (
            ROMView(name='game.bin', role=ROMViewRole.STORED, data=self._whole_hash_data, part='raw'),
            *(ROMView(name=name, role=ROMViewRole.DERIVED, data=ROMFile(file=BytesIO(data), name=name)) for name, data in views),
        )
        self.hashes = Hashes(cast('ROM', self), RAFullMD5, LibRetroCRC)


def test_match_digests(hashlib_names: list[str]) -> None:
    '''The digests of a view MUST be kept with the other hashes, computing only those that are missing.'''
    rom = _ViewROM(('track.bin', b'track'))
    view = rom.match_views[1]
    assert rom.hashes.match_digests(view, ('sha1', 'md5')) == _digests(b'track', ('sha1', 'md5'))
    assert hashlib_names == ['sha1', 'md5']

    hashlib_names.clear()
    assert rom.hashes.match_digests(view, ('md5',)) == _digests(b'track', ('md5',))
    assert rom.hashes.match_digests(view, ('sha1', 'sha256')) == _digests(b'track', ('sha1', 'sha256'))
    assert hashlib_names == ['sha256']
    assert _rows(rom.hashes) == {
        ('match//derived/5/track.bin', name): (value, 5, None) for name, value in _digests(b'track', ('sha1', 'md5', 'sha256')).items()
    }


def test_match_digests_beside_unreadable_view() -> None:
    '''A view whose data cannot be read MUST NOT affect the digests of the others, which are kept only once all views can be read.'''
    class Unreadable(ROMFile):
        __slots__ = ()
        broken = True

        @property
        def size(self: Self) -> int:
            if self.broken:
                raise OSError('unreadable')
            return super().size

    rom = _ViewROM(('a', b'a'))
    broken = ROMView(name='b', role=ROMViewRole.DERIVED, data=Unreadable(file=BytesIO(b'b'), name='b'))
    rom.match_views = (*rom.match_views, broken)
    view = rom.match_views[1]

    for _ in range(2):
        assert rom.hashes.match_digests(view, ('sha1',)) == _digests(b'a', ('sha1',))
        assert _rows(rom.hashes) == {}
        with pytest.raises(OSError, match='unreadable'):
            rom.hashes.match_digests(broken, ('sha1',))

    Unreadable.broken = False
    assert rom.hashes.match_digests(view, ('sha1',)) == _digests(b'a', ('sha1',))
    assert list(_rows(rom.hashes)) == [('match//derived/1/a', 'sha1')]


def test_match_digests_of_whole_stream(hashlib_names: list[str]) -> None:
    '''The digests of a view of the whole byte stream MUST be shared with those of the ROM.'''
    rom = _ViewROM()
    view = rom.match_views[0]
    with select_hashes(('md5',)):
        assert rom.hashes['md5'] == _digests(b'whole', ('md5',))['md5']
    hashlib_names.clear()
    # The selection has no effect.
    with select_hashes(('sha512',)):
        assert rom.hashes.match_digests(view, ('md5', 'sha1')) == _digests(b'whole', ('md5', 'sha1'))
    assert hashlib_names == ['sha1']
    assert {key[0] for key in _rows(rom.hashes)} == {'rom'}
    with select_hashes(('sha1',)):
        assert rom.hashes['sha1'] == _digests(b'whole', ('sha1',))['sha1']
    assert hashlib_names == ['sha1']


@pytest.mark.parametrize('verify', (False, True))
def test_match_digests_recorded(verify: bool) -> None:
    '''Digests recorded by a container MUST be used for the whole byte stream, unless they are verified.'''
    set_verify_recorded_hashes(verify)
    try:
        rom = _ViewROM(recorded='deadbeef')
        expected = _digests(b'whole', ('crc32',))['crc32'] if verify else 'deadbeef'
        assert rom.hashes.match_digests(rom.match_views[0], ('crc32',)) == {'crc32': expected}
    finally:
        set_verify_recorded_hashes(False)


def test_match_digests_of_equal_views() -> None:
    '''Digests MUST NOT be kept if it is not known which of several views they belong to.'''
    rom = _ViewROM(('a', b'first'), ('a', b'other'), ('b', b'third'))
    for view, data in zip(rom.match_views[1:], (b'first', b'other', b'third'), strict=True):
        assert rom.hashes.match_digests(view, ('md5',)) == _digests(data, ('md5',))
    assert {key[0] for key in _rows(rom.hashes)} == {'match//derived/5/b'}


def test_preload_match_digests(hashlib_names: list[str]) -> None:
    '''Preloaded digests of views MUST be used, even if several ROMs have views with the same names.'''
    source = _ViewROM(('track.bin', b'track'))
    for view in source.match_views:
        source.hashes.match_digests(view, ('md5',))

    rom = _ViewROM(('track.bin', b'track'))
    rom.hashes.preload((*source.hashes.known(), HashValue(view='match//derived/5/track.bin', algorithm='unknown', value='x', size=5)))
    hashlib_names.clear()
    for view, data in zip(rom.match_views, (b'whole', b'track'), strict=True):
        assert rom.hashes.match_digests(view, ('md5',)) == _digests(data, ('md5',))
    assert hashlib_names == []
    assert set(rom.hashes.known()) == set(source.hashes.known())
    with pytest.raises(RuntimeError, match='before any'):
        rom.hashes.preload(())


class _TrimmedViewROM(_ViewROM):
    '''A ROM whose format has trimming rules, with views of the full data for two candidates of the same size.'''
    __slots__ = ('untrimmed',)

    META: ClassVar[SimpleNamespace] = SimpleNamespace(trimming=TrimRules(sizes=(8,), part='trimmed'))

    def __init__(self: Self, *views: tuple[str, bytes]) -> None:
        super().__init__(*views)
        self.untrimmed = tuple(
            ROMView(name='game.bin', role=ROMViewRole.DERIVED, data=PaddedPart(self._whole_hash_data, padding), part=padding.part)
            for padding in (Padding(size=8, byte=0x00), Padding(size=8, byte=0xff))
        )


def test_match_digests_of_candidates(hashlib_names: list[str]) -> None:
    '''The digests of the full data for each candidate MUST be kept separately, even if only the padding byte differs.'''
    source = _TrimmedViewROM()
    expected = tuple(_digests(data, ('sha1',)) for data in (b'whole\0\0\0', b'whole\xff\xff\xff'))
    assert tuple(source.hashes.match_digests(view, ('sha1',)) for view in source.untrimmed) == expected
    assert set(_rows(source.hashes)) == {
        ('match/untrimmed-8-00/derived/8/game.bin', 'sha1'),
        ('match/untrimmed-8-ff/derived/8/game.bin', 'sha1'),
    }

    rom = _TrimmedViewROM()
    rom.hashes.preload(source.hashes.known())
    hashlib_names.clear()
    assert tuple(rom.hashes.match_digests(view, ('sha1',)) for view in rom.untrimmed) == expected
    assert hashlib_names == []


def test_match_digests_of_trimmed_part() -> None:
    '''The digests of the part without its padding MUST be kept, even if it is not a view for matching and others cannot be read.'''
    class Unreadable(ROMFile):
        __slots__ = ()

        @property
        def size(self: Self) -> int:
            raise OSError('unreadable')

    rom = _TrimmedViewROM()
    rom.match_views = (*rom.match_views, ROMView(name='b', role=ROMViewRole.DERIVED, data=Unreadable(file=BytesIO(b'b'), name='b')))
    trimmed = ROMView(name='game.bin', role=ROMViewRole.DERIVED, data=ROMFile(file=BytesIO(b'who'), name='game.bin'), part='trimmed')
    assert rom.hashes.match_digests(trimmed, ('crc32',)) == _digests(b'who', ('crc32',))
    assert rom.hashes.match_digests(rom.untrimmed[0], ('crc32',)) == _digests(b'whole\0\0\0', ('crc32',))
    assert {key[0] for key in _rows(rom.hashes)} == {'match/trimmed/derived/3/game.bin', 'match/untrimmed-8-00/derived/8/game.bin'}


@contextmanager
def _enter(entered: list[str], name: str) -> Generator[None]:
    '''Record that a context manager with a name was entered.'''
    entered.append(name)
    yield


def test_compute_within_threads() -> None:
    '''Threads that use the same instance MUST only compute hashes in their own contexts, in whatever order the blocks end.'''
    entered: list[str] = []
    rom = _ComponentROM()
    rom._whole_hash_data = BytesIO(b'whole')
    hashes = rom.hashes = Hashes(cast('ROM', rom), RAFullMD5, LibRetroCRC)

    def names() -> set[str]:
        '''Return the names of the contexts used since the last call.'''
        found = set(entered)
        entered.clear()
        return found

    with ThreadPoolExecutor(1) as first, ThreadPoolExecutor(1) as second, ThreadPoolExecutor(1) as other:
        blocks = tuple(hashes.compute_within(partial(_enter, entered, name)) for name in ('first', 'second'))
        # Each block is entered and left by one thread, but they overlap. The hashes are not among the default ones, as the first
        # computation includes those.
        first.submit(blocks[0].__enter__).result()
        second.submit(blocks[1].__enter__).result()
        assert other.submit(hashes.__getitem__, 'sha224').result()
        assert names() == set()
        assert first.submit(hashes.__getitem__, 'sha384').result()
        assert names() == {'first'}
        first.submit(blocks[0].__exit__, None, None, None).result()
        assert second.submit(hashes.__getitem__, 'sha512').result()
        assert names() == {'second'}
        second.submit(blocks[1].__exit__, None, None, None).result()

        for thread, algorithm in ((first, 'blake2b'), (second, 'blake2s')):
            assert thread.submit(hashes.__getitem__, algorithm).result()
        assert names() == set()


def test_compute_within_overlapping_blocks() -> None:
    '''Only the innermost block MUST be used, and one that ends early MUST NOT affect the others.'''
    entered: list[str] = []
    rom = _ComponentROM()
    rom._whole_hash_data = BytesIO(b'whole')
    hashes = rom.hashes = Hashes(cast('ROM', rom), RAFullMD5, LibRetroCRC)
    outer, inner = (hashes.compute_within(partial(_enter, entered, name)) for name in ('outer', 'inner'))
    outer.__enter__()
    inner.__enter__()
    outer.__exit__(None, None, None)
    assert hashes['md5']
    assert set(entered) == {'inner'}
    inner.__exit__(None, None, None)
    entered.clear()
    assert hashes['sha1']
    assert entered == []


def test_compute_within() -> None:
    '''Every computation MUST run in the context given for it, and only while it is active.'''
    active: list[str] = []
    entered: list[str] = []

    @contextmanager
    def context() -> Generator[None]:
        entered.append('+')
        active.append('+')
        yield
        active.pop()

    class Stream(BytesIO):
        __slots__ = ()

        def read(self: Self, size: int | None = -1, /) -> bytes:
            assert active
            return super().read(size)

        def readinto(self: Self, buffer: Buffer, /) -> int:
            assert active
            return super().readinto(buffer)

    rom = _ComponentROM()
    rom._whole_hash_data = Stream(b'whole')
    hashes = rom.hashes = Hashes(cast('ROM', rom), RAFullMD5, LibRetroCRC)
    with hashes.compute_within(context), select_hashes(('md5', 'ra_hash')):
        assert hashes['md5'] == _digests(b'whole', ('md5',))['md5']
        assert hashes.components
        assert hashes.container == {}
        count = len(entered)
        assert hashes['md5']
        assert len(entered) == count
    assert count > 0
    assert active == []
    with select_hashes(('sha1',)), pytest.raises(AssertionError):
        assert hashes['sha1']


class _CountingID(DeferredHash, name='Counting'):
    '''Deferred hash that counts how often it is computed.'''
    __slots__ = ()
    computed: ClassVar[int] = 0

    def update(self: Self, rom: ROM) -> None:
        _CountingID.computed += 1

    @property
    def value(self: Self) -> str:
        return 'DERIVED|serial'


class _CountingCRC(FullHash, name='Counting CRC32'):
    '''Full hash that counts how often it is given data.'''
    __slots__ = ('__state',)
    updates: ClassVar[int] = 0

    def __init__(self: Self) -> None:
        self.__state = 0

    def update(self: Self, value: bytes) -> None:
        _CountingCRC.updates += 1
        self.__state = zlib.crc32(value, self.__state)

    @property
    def value(self: Self) -> str:
        return f'{self.__state:08X}|crc'


@pytest.fixture
def counters(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Start counting how often the libretro IDs are computed.'''
    monkeypatch.setattr(_CountingID, 'computed', 0)
    monkeypatch.setattr(_CountingCRC, 'updates', 0)


CRC_ID: Final = f'{zlib.crc32(b"abc"):08X}|crc'


def test_identifier_hashes() -> None:
    '''IDENTIFIER_HASHES MUST hold the keys of all selectable hashes that are not standard digests.'''
    assert IDENTIFIER_HASHES == {key for name, key in HASH_SELECTORS.items() if name not in STANDARD}


def _abc_hashes(libretro_id: type[FullHash | DeferredHash], derived_id: type[FullHash | DeferredHash] | None = None) -> Hashes:
    '''Get the hashes of a ROM that holds `abc`.'''
    rom = _FakeROM(b'abc')
    hashes = rom.hashes = Hashes(cast('ROM', rom), RAFullMD5, libretro_id, derived_id)
    return hashes


@pytest.mark.usefixtures('counters')
@pytest.mark.parametrize('names', (
    ('libretro_crc', 'libretro_derived_id'), ('libretro_derived_id', 'libretro_crc'), ('crc32', 'libretro_derived_id', 'libretro_crc'),
))
@pytest.mark.parametrize('explicit', (False, True))
def test_derived_id_alias(names: tuple[str, ...], explicit: bool) -> None:
    '''The libretro ID MUST be used as the derived one, and computed once, if there is no separate hash class for that.'''
    hashes = _abc_hashes(_CountingCRC, _CountingCRC) if explicit else _abc_hashes(_CountingCRC)
    values = {name: hashes[name] for name in names}
    assert values['libretro_crc'] == values['libretro_derived_id'] == CRC_ID
    assert hashes.info['libretro_derived_id'] == CRC_ID
    assert _CountingCRC.updates == 1


@pytest.mark.usefixtures('counters')
def test_derived_id_alias_deferred() -> None:
    '''A deferred libretro ID MUST be computed once if it is also the derived one.'''
    hashes = _abc_hashes(_CountingID)
    assert hashes['libretro_derived_id'] == hashes['libretro_crc'] == 'DERIVED|serial'
    assert _CountingID.computed == 1


@pytest.mark.usefixtures('counters')
def test_derived_id_alias_same_pass() -> None:
    '''Selecting only the derived ID MUST compute the libretro ID it is taken from in the same pass as other hashes.'''
    hashes = _abc_hashes(_CountingCRC)
    with select_hashes(('md5', 'libretro_derived_id')):
        assert hashes['md5'] == hashlib.md5(b'abc', usedforsecurity=False).hexdigest()
        assert _CountingCRC.updates == 1
        info = hashes.info
    assert info['libretro_crc'] == SKIPPED
    assert info['libretro_derived_id'] == CRC_ID
    assert _CountingCRC.updates == 1


@pytest.mark.usefixtures('counters')
def test_derived_id_distinct() -> None:
    '''A separate hash class for the derived libretro ID MUST be used, without computing one ID for the other.'''
    hashes = _abc_hashes(_CountingCRC, _CountingID)
    assert hashes['libretro_derived_id'] == 'DERIVED|serial'
    assert _CountingCRC.updates == 0
    assert _rows(hashes) == {('rom', 'libretro_derived_id'): ('DERIVED|serial', 3, None)}
    assert hashes['libretro_crc'] == CRC_ID

    with select_hashes(('lr_crc',)):
        info = hashes.info
        assert (info['libretro_crc'], info['libretro_derived_id']) == (CRC_ID, SKIPPED)
    with select_hashes(('libretro_derived_id',)):
        info = hashes.info
        assert (info['libretro_crc'], info['libretro_derived_id']) == (SKIPPED, 'DERIVED|serial')
    assert _CountingID.computed == 1


@pytest.mark.usefixtures('counters')
def test_derived_id_distinct_full() -> None:
    '''A derived libretro ID computed from the data MUST be computed in the same pass as the other selected hashes.'''
    hashes = _abc_hashes(_CountingID, _CountingCRC)
    assert hashes['retroachievements_hash'] == hashlib.md5(b'abc', usedforsecurity=False).hexdigest()
    assert _CountingCRC.updates == 1
    assert hashes['libretro_derived_id'] == CRC_ID
    assert hashes['libretro_crc'] == 'DERIVED|serial'
    assert _CountingCRC.updates == 1


@pytest.mark.usefixtures('counters')
@pytest.mark.parametrize('stored', ('libretro_crc', 'libretro_derived_id'))
def test_derived_id_preload(stored: str) -> None:
    '''Both libretro IDs MUST be known if they are the same and either is, and MUST be kept apart otherwise.'''
    values = (HashValue(view='rom', algorithm=stored, value=CRC_ID, size=3),)
    hashes = _abc_hashes(_CountingCRC)
    hashes.preload(values)
    assert hashes['libretro_crc'] == hashes['libretro_derived_id'] == CRC_ID
    assert _CountingCRC.updates == 0
    assert _rows(hashes) == dict.fromkeys((('rom', 'libretro_crc'), ('rom', 'libretro_derived_id')), (CRC_ID, 3, None))

    distinct = _abc_hashes(_CountingCRC, _CountingID)
    distinct.preload(values)
    assert set(_rows(distinct)) == {('rom', stored)}


@pytest.mark.usefixtures('counters')
def test_derived_id_concurrent() -> None:
    '''Threads asking for either libretro ID at once MUST all get it, and it MUST only be computed once.'''
    hashes = _abc_hashes(_CountingID)
    names = ('libretro_crc', 'libretro_derived_id') * 4
    barrier = Barrier(len(names))

    def get(name: str) -> str | None:
        barrier.wait(timeout=30)
        return hashes[name]

    with ThreadPoolExecutor(len(names)) as pool:
        assert set(pool.map(get, names)) == {'DERIVED|serial'}
    assert _CountingID.computed == 1
