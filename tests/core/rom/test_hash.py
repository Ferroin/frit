# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for conditional header stripping in streaming MD5 hashes.

   A toy header isolates the hashing contract without parsing a ROM format.
   Expected digests are computed independently with the standard library.
'''

__lazy_modules__: Final = (
    'frit.core.rom.hash',
    'hashlib',
    'io',
    'pytest',
    're',
    'typing',
    'zlib',
)

import hashlib
import re
import zlib

from io import BytesIO
from typing import TYPE_CHECKING, ClassVar, Final, Self, cast

import pytest

from frit.core.rom.hash import DeferredHash, Hashes, LibRetroCRC, RAHeaderlessMD5

if TYPE_CHECKING:
    from frit.core.rom.base import ROM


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


class _FakeROM:
    '''Provides the parts of a ROM used by Hashes.'''
    __slots__ = ('_hash_data', 'hashes')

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
    assert len(hashes) == 6
    assert 'md5' in hashes
    assert hashes['md5'] == hashlib.md5(b'abc', usedforsecurity=False).hexdigest()
    assert hashes.info['libretro_crc'] == f'{hashes["crc32"]}|crc'
    assert hashes['crc32'].lower() == crc
    assert set(hashes) == set(hashes.info)


def test_hashes_retry_after_failure() -> None:
    '''A failure while computing hashes MUST NOT leave partially computed hashes behind.'''
    _FailingHash.failures = 1
    hashes = _hashes(b'abc')

    with pytest.raises(OSError, match='hash failed'):
        hashes['md5']

    assert hashes['md5'] == hashlib.md5(b'abc', usedforsecurity=False).hexdigest()
    assert hashes['sha1'] == hashlib.sha1(b'abc', usedforsecurity=False).hexdigest()
    assert hashes['retroachievements_hash'] == 'ok'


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
    assert hashes['libretro_crc'] == f'{hashes["crc32"]}|crc'
