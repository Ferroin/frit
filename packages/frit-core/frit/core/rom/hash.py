# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Code for handling hashing of ROMs.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'abc',
    'collections.abc',
    'frit.core.types.frozen',
    'frit.core.types.info',
    'hashlib',
    'typing',
    'zlib',
)

import hashlib
import zlib

from abc import ABC, abstractmethod
from collections.abc import Iterator, Mapping
from typing import TYPE_CHECKING

from ..types.frozen import frozendict
from ..types.info import InfoDict, ObjectInfo

if TYPE_CHECKING:
    import re

    from typing import Any, ClassVar, Final, Self

    from .base import ROM


class _ROMHash(ABC):
    '''Base class for a ROM hash.

       All actual hash classes should subclass FullHash or DeferredHash
       instead of this class.'''
    __slots__ = ()
    NAME: ClassVar[str]

    @classmethod
    def __init_subclass__(
        cls: type[_ROMHash],
        /, *,
        name: str,
    ) -> None:
        cls.NAME = name

    @property
    @abstractmethod
    def value(self: Self) -> str:
        '''Returns a string containing the current value of the hash.'''


class FullHash(
    _ROMHash,
    name='',
):
    '''Class for full hashes.

       A FullHash will have its update method called repeatedly with subsequent blocks of the data to be hashed.'''
    __slots__ = ()

    @abstractmethod
    def update(self: Self, data: bytes) -> None:
        '''Update the hash state based on the specified data.'''


class DeferredHash(
    _ROMHash,
    name='',
):
    '''Class for deferred hashes.

       A deferred hash will have its update method called once after
       all FullHash instances have been processed for a ROM, and will
       be passed the ROM object to be hashed.'''
    __slots__ = ()

    @abstractmethod
    def update(self: Self, rom: ROM) -> None:
        '''Update the hash state based on the ROM object.'''


type ROMHash = FullHash | DeferredHash


class CRC32(
    FullHash,
    name='crc32',
):
    '''CRC32 checksum of ROM.'''
    __slots__ = (
        '__value',
    )

    def __init__(self: Self) -> None:
        self.__value = 0

    def update(self: Self, data: bytes) -> None:
        self.__value = zlib.crc32(data, self.__value)

    @property
    def value(self: Self) -> str:
        return f'{self.__value:08x}'


class HashlibHash(
    FullHash,
    name='hashlib',
):
    '''Class for hashes using hashlib.'''
    __slots__ = (
        '__name',
        '__state',
    )

    def __init__(self: Self, name: str) -> None:
        self.__name = name
        self.__state = hashlib.new(name, usedforsecurity=False)

    def update(self: Self, data: bytes) -> None:
        self.__state.update(data)

    @property
    def value(self: Self) -> str:
        return self.__state.hexdigest()


class RAFullMD5(
    DeferredHash,
    name='MD5',
):
    '''Deferred hash for full-file MD5 for RetroAchievements Hash'''
    __slots__ = (
        '__value',
    )

    def __init__(self: Self) -> None:
        self.__value = ''

    def update(self: Self, rom: ROM) -> None:
        self.__value = rom.hashes['md5']

    @property
    def value(self: Self) -> str:
        return self.__value


class RAHeaderlessMD5(
    FullHash,
    name='Custom (MD5 of headerless ROM)',
):
    '''Full hash for using MD5 of headerless ROM.

       This needs to be subclassed to actually work. Subclasses must
       provide the following subclass parameters:

       `header_size`: Specifies how many bytes at the start of the data
       to ignore.

       `header_regex`: Specifies a compiled regular expression object
       that will return a match if the data has a header. This has
       its match() method called on the data the hash is passed,
       and thus must anchor on the beginning of the file.

       Updates buffer at least twice the header size before matching.
       Reading value also hashes shorter buffered inputs without consuming
       them, so subsequent updates remain valid.'''
    __slots__ = (
        '__match_data',
        '__matched',
        '__state',
    )
    _HEADER_SIZE: int
    _HEADER_REGEX: re.Pattern

    def __init__(self: Self) -> None:
        self.__state = hashlib.md5(usedforsecurity=False)
        self.__matched = False
        self.__match_data = b''

    @classmethod
    def __init_subclass__(
        cls: type[RAHeaderlessMD5],
        /, *,
        header_size: int,
        header_regex: re.Pattern,
    ) -> None:
        cls._HEADER_SIZE = header_size
        cls._HEADER_REGEX = header_regex

    def update(self: Self, data: bytes) -> None:
        if not self.__matched:
            self.__match_data += data

            if len(self.__match_data) < 2 * self._HEADER_SIZE:
                return

            if self._HEADER_REGEX.match(self.__match_data):
                data = self.__match_data[self._HEADER_SIZE:]
            else:
                data = self.__match_data

            self.__matched = True
            self.__match_data = b''

        self.__state.update(data)

    @property
    def value(self: Self) -> str:
        state = self.__state.copy()

        if not self.__matched:
            data = self.__match_data

            if self._HEADER_REGEX.match(data):
                data = data[self._HEADER_SIZE:]

            state.update(data)

        return state.hexdigest()


class RATextMD5(
    FullHash,
    name='Custom (MD5 of text with normalized line endings)',
):
    '''Full hash for using the MD5 of a text file with normalized line endings.

       This is how RetroAchievements identifies ROMs in text formats.
       Every line ending, whether it is a carriage return, a line feed,
       or a carriage return followed by a line feed, is hashed as a
       single line feed, and a line feed is hashed at the end of data
       that does not end with a line ending, including empty data.

       Reading value hashes a pending line ending without consuming it,
       so subsequent updates remain valid.'''
    __slots__ = (
        '__pending_cr',
        '__state',
        '__terminated',
    )

    def __init__(self: Self) -> None:
        self.__state = hashlib.md5(usedforsecurity=False)

        # Whether the data so far ends with a carriage return, which is
        # not hashed until it is known whether a line feed follows it.
        self.__pending_cr = False

        # Whether the data hashed so far ends with a line ending.
        self.__terminated = False

    def update(self: Self, data: bytes) -> None:
        if self.__pending_cr:
            data = b'\r' + data

        self.__pending_cr = data.endswith(b'\r')

        if self.__pending_cr:
            data = data[:-1]

        if data:
            data = data.replace(b'\r\n', b'\n').replace(b'\r', b'\n')
            self.__terminated = data.endswith(b'\n')
            self.__state.update(data)

    @property
    def value(self: Self) -> str:
        state = self.__state.copy()

        if self.__pending_cr or not self.__terminated:
            state.update(b'\n')

        return state.hexdigest()


class RANotSupported(
    DeferredHash,
    name='Not Supported',
):
    '''Deferred hash for marking a format as not supported by RetroAchievements.'''
    __slots__ = ()
    def update(self: Self, rom: ROM) -> None: ...

    @property
    def value(self: Self) -> str:
        return 'Not Supported'


class RARequiresEncryptionKey(
    DeferredHash,
    name='Requires Encryption Key',
):
    '''Deferred hash for marking a ROM as requiring an encryption key for RetroAchievements.'''
    __slots__ = ()
    def update(self: Self, rom: ROM) -> None: ...

    @property
    def value(self: Self) -> str:
        return 'Requires Encryption Key'


class LibRetroCRC(
    DeferredHash,
    name='CRC32 of ROM',
):
    '''Deferred hash for libretro CRC key as CRC32 of ROM.'''
    __slots__ = (
        '__value',
    )

    def __init__(self: Self) -> None:
        self.__value = ''

    def update(self: Self, rom: ROM) -> None:
        self.__value = rom.hashes['crc32']

    @property
    def value(self: Self) -> str:
        return f'{self.__value}|crc'


class Hashes(ObjectInfo, Mapping[str, str]):
    '''Class for representing a collection of ROM hashes.

       Provides a mapping interface for accessing the individual
       hash values.

       All hashes will be populated on first access of any hash. If
       computing any hash fails, no hash is retained, and the next
       access computes all of them again from scratch.'''
    __slots__ = (
        '__factories',
        '__map',
        '__partial',
        '__rom',
    )

    def __init__(self: Self, rom: ROM, ra_hash: type[ROMHash], lr_crc: type[ROMHash]) -> None:
        self.__rom = rom
        self.__map: frozendict[str, ROMHash] | None = None
        self.__partial: dict[str, ROMHash] | None = None
        self.__factories = frozendict({
            'crc32': CRC32,
            'md5': lambda: HashlibHash('md5'),
            'sha1': lambda: HashlibHash('sha1'),
            'sha256': lambda: HashlibHash('sha256'),
            'retroachievements_hash': ra_hash,
            'libretro_crc': lr_crc,
        })

    def __contains__(self: Self, key: Any) -> bool:
        return key in self.__factories

    def __len__(self: Self) -> int:
        return len(self.__factories)

    def __iter__(self: Self) -> Iterator[str]:
        return iter(self.__factories)

    def __getitem__(self: Self, key: str) -> str:
        return self.__populate_hashes()[key].value

    def __populate_hashes(self: Self) -> Mapping[str, ROMHash]:
        if self.__map is not None:
            return self.__map

        # Deferred hashes may look up other hashes of the same ROM, such
        # as the CRC32, while they are being computed.
        if self.__partial is not None:
            return self.__partial

        hashes = {k: f() for k, f in self.__factories.items()}
        full = tuple(h for h in hashes.values() if isinstance(h, FullHash))
        deferred = tuple(h for h in hashes.values() if isinstance(h, DeferredHash))

        if len(full) + len(deferred) != len(hashes):
            raise RuntimeError

        self.__partial = hashes

        try:
            self.__rom._hash_data.seek(0, 0)

            while block := self.__rom._hash_data.read(1024 * 1024):
                for fh in full:
                    fh.update(block)

            for dh in deferred:
                dh.update(self.__rom)

            self.__map = frozendict(hashes)
        finally:
            self.__partial = None

        return self.__map

    @property
    def info(self: Self) -> InfoDict:
        return {
            k: v.value for k, v in self.__populate_hashes().items()
        }
