# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Code for handling hashing of ROMs.'''

import contextlib
import functools

from abc import ABC, abstractmethod
from collections.abc import Iterator, Mapping
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, cast, overload
lazy import hashlib
lazy import zlib

lazy from collections import Counter
lazy from concurrent.futures import ThreadPoolExecutor
lazy from importlib import import_module
lazy from itertools import chain
lazy from threading import RLock

lazy import blake3
lazy import xxhash

from ..types.info import InfoDict, ObjectInfo
lazy from .cache import HashValue
lazy from .optical.base import OpticalROM, _DiscHashPart
lazy from .trim import Padding
lazy from ..threads import get_max_threads, reserve_threads
lazy from ..util import _read_ahead, file_size, stream_lock

if TYPE_CHECKING:
    import re

    from collections.abc import Callable, Collection, Generator, Iterable
    from contextlib import AbstractContextManager
    from typing import Any, ClassVar, Literal, Self

    from .base import ROM, ROMPart, ROMView
    from .optical.chd.file import CHDFile
    from ..types.file import ROBinary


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

       A FullHash receives subsequent blocks of data in order. Updates
       to distinct instances may run in parallel on worker threads.'''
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
        '__state',
    )

    def __init__(self: Self, name: str, *, digest_size: int | None = None) -> None:
        '''Use the hashlib algorithm `name`. `digest_size` sets the digest length in bytes and is accepted only for
           blake2b and blake2s, raising ValueError for any other algorithm.'''
        if digest_size is None:
            self.__state: hashlib._Hash | hashlib.blake2b | hashlib.blake2s = cast('hashlib._Hash', hashlib.new(name, usedforsecurity=False))
        elif name == 'blake2b':
            self.__state = hashlib.blake2b(digest_size=digest_size, usedforsecurity=False)
        elif name == 'blake2s':
            self.__state = hashlib.blake2s(digest_size=digest_size, usedforsecurity=False)
        else:
            raise ValueError(f'{name} does not take a digest size')

    def update(self: Self, data: bytes) -> None:
        self.__state.update(data)

    @property
    def value(self: Self) -> str:
        return self.__state.hexdigest()


class ShakeHash(
    FullHash,
    name='shake',
):
    '''Class for the SHAKE extendable-output functions from hashlib.

       Each digest is twice as long as the security strength of its
       function, giving 256 bits for SHAKE128 and 512 bits for SHAKE256,
       as for SHA3-256 and SHA3-512.'''
    __slots__ = (
        '__length',
        '__state',
    )

    def __init__(self: Self, name: Literal['shake_128', 'shake_256']) -> None:
        if name == 'shake_128':
            self.__state = hashlib.shake_128(usedforsecurity=False)
            self.__length = 0x20
        else:
            self.__state = hashlib.shake_256(usedforsecurity=False)
            self.__length = 0x40

    def update(self: Self, data: bytes) -> None:
        self.__state.update(data)

    @property
    def value(self: Self) -> str:
        return self.__state.hexdigest(self.__length)


class XXH3Hash(
    FullHash,
    name='xxh3',
):
    '''Class for the 64 and 128 bit XXH3 hashes from the optional xxhash package.'''
    __slots__ = (
        '__state',
    )

    def __init__(self: Self, bits: Literal[64, 128]) -> None:
        self.__state = xxhash.xxh3_64() if bits == 64 else xxhash.xxh3_128()

    def update(self: Self, data: bytes) -> None:
        self.__state.update(data)

    @property
    def value(self: Self) -> str:
        return self.__state.hexdigest()


class BLAKE3Hash(
    FullHash,
    name='blake3',
):
    '''Class for the 256 bit BLAKE3 hash from the optional blake3 package.

       Hashing uses only the calling thread.'''
    __slots__ = (
        '__state',
    )

    def __init__(self: Self) -> None:
        self.__state = blake3.blake3()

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
        value = rom.hashes._legacy_digest('md5')
        assert value is not None
        self.__value = value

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
    '''Deferred hash for libretro CRC key as CRC32 of ROM.

       The value is recorded as `<CRC32>|crc` with the CRC32 written as 8
       uppercase hexadecimal digits, as RetroArch's database scanner does.'''
    __slots__ = (
        '__value',
    )

    def __init__(self: Self) -> None:
        self.__value = ''

    def update(self: Self, rom: ROM) -> None:
        value = rom.hashes._legacy_digest('crc32')
        assert value is not None
        self.__value = value.upper()

    @property
    def value(self: Self) -> str:
        return f'{self.__value}|crc'


def update_hashes(stream: ROBinary, hashes: Collection[FullHash]) -> None:
    '''Update all supplied digests in a single pass from the current position.'''
    _update_hashes(stream, hashes, size=None)


def _hash_blocks(stream: ROBinary, size: int | None) -> Iterator[bytes]:
    block_size = 1024 * 1024
    while size is None or size:
        block = stream.read(block_size if size is None else min(size, block_size))
        if not block:
            if size is not None:
                raise ValueError('Truncated stream data')
            return
        yield block
        if size is not None:
            size -= len(block)


def _update_digest_group(digests: tuple[FullHash, ...], block: bytes) -> None:
    for digest in digests:
        digest.update(block)


def _overlap_hashes(
    stream: ROBinary,
    blocks: Iterator[bytes],
    digests: tuple[FullHash, ...],
    workers: int,
) -> None:
    # Keep stream access on the caller, which may hold stream locks. Only
    # one block of digest updates is outstanding while it decodes the next.
    groups = tuple(digests[index::workers] for index in range(workers))
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix='frit-hash') as executor:
        block = next(blocks, None)
        while block is not None:
            position = stream.tell()
            updates = tuple(executor.submit(_update_digest_group, group, block) for group in groups)
            try:
                block = next(blocks, None)
            finally:
                try:
                    for update in updates:
                        update.result()
                except BaseException:
                    # Leave the stream after the block whose update failed.
                    stream.seek(position)
                    raise


def _update_hashes(stream: ROBinary, hashes: Collection[FullHash], *, size: int | None) -> None:
    digests = tuple(hashes)
    stop = stream.tell() + size if size is not None else None
    # Leave room for hashing even at small reader limits, and avoid
    # reserving more digest workers than the scan can use.
    keep_threads = min(len(digests), max(1, (get_max_threads() - 1) // 2))
    with _read_ahead(stream, stop=stop, keep_threads=keep_threads):
        _hash_decoded_blocks(stream, digests, size=size)


def _hash_decoded_blocks(stream: ROBinary, digests: tuple[FullHash, ...], *, size: int | None) -> None:
    # Repeated references must be updated in their original order.
    distinct = len({id(digest) for digest in digests}) == len(digests)
    wanted = max(0, len(digests) - 1) if distinct else 0
    overlap = bool(digests) and distinct and getattr(stream, '_overlap_hashing', False) is True
    remaining = _hash_blocks(stream, size)
    for block in remaining:
        # Small blocks cost less to hash inline than to start workers for.
        # Reading first also lets the stream start its read-ahead workers.
        if (wanted > 0 or overlap) and len(block) >= 256 * 1024:
            break
        for digest in digests:
            digest.update(block)
    else:
        return

    blocks = chain((block,), remaining)
    if overlap:
        with reserve_threads(len(digests)) as reservation:
            if reservation.count:
                _overlap_hashes(stream, blocks, digests, reservation.count)
                return

    with reserve_threads(wanted) as reservation:
        workers = reservation.count
        if not workers:
            for block in blocks:
                for digest in digests:
                    digest.update(block)
            return

        local_count = (len(digests) + workers) // (workers + 1)
        local_digests = digests[:local_count]
        worker_digests = digests[local_count:]
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix='frit-hash') as executor:
            for block in blocks:
                updates = tuple(executor.submit(digest.update, block) for digest in worker_digests)
                for digest in local_digests:
                    digest.update(block)
                for update in updates:
                    update.result()


#: The hashlib algorithms used for standard digests, in their canonical order, which are those of
#: hashlib.algorithms_guaranteed other than the SHAKE functions.
_HASHLIB_ALGORITHMS: Final = (
    'md5',
    'sha1',
    'sha224',
    'sha256',
    'sha384',
    'sha512',
    'sha3_224',
    'sha3_256',
    'sha3_384',
    'sha3_512',
    'blake2b',
    'blake2s',
)

#: The names of the standard digests that need an optional dependency, each mapped to the name of the module that
#: provides it, which is also the name of the frit-core extra that installs that module.
OPTIONAL_HASHES: Final = frozendict({
    'blake3': 'blake3',
    'xxh3_64': 'xxhash',
    'xxh3_128': 'xxhash',
})


def _hashlib_factory(name: str) -> Callable[[], FullHash]:
    return lambda: HashlibHash(name)


#: Factories for the standard digests, keyed by name in their canonical order.
_DIGESTS: Final = frozendict({
    'crc32': CRC32,
    **{name: _hashlib_factory(name) for name in _HASHLIB_ALGORITHMS[:_HASHLIB_ALGORITHMS.index('blake2b') + 1]},
    'blake2b_256': lambda: HashlibHash('blake2b', digest_size=32),
    **{name: _hashlib_factory(name) for name in _HASHLIB_ALGORITHMS[_HASHLIB_ALGORITHMS.index('blake2b') + 1:]},
    'blake3': BLAKE3Hash,
    'shake_128': lambda: ShakeHash('shake_128'),
    'shake_256': lambda: ShakeHash('shake_256'),
    'xxh3_64': lambda: XXH3Hash(64),
    'xxh3_128': lambda: XXH3Hash(128),
})

#: The names that select which hashes are reported, in their canonical order, each mapped to the key of the hash it
#: selects in Hashes.
HASH_SELECTORS: Final = frozendict({
    **{name: name for name in _DIGESTS},
    'ra_hash': 'retroachievements_hash',
    'lr_crc': 'libretro_crc',
    'libretro_derived_id': 'libretro_derived_id',
})

#: The keys in Hashes of the hashes that identify a ROM to other software instead of describing the bytes of its data.
IDENTIFIER_HASHES: Final = frozenset({'retroachievements_hash', 'libretro_crc', 'libretro_derived_id'})

#: The names of the hashes that are reported by default, in their canonical order.
DEFAULT_HASHES: Final = ('crc32', 'md5', 'sha1', 'sha256', 'ra_hash', 'lr_crc', 'libretro_derived_id')

#: The value reported for the hashes in IDENTIFIER_HASHES when they are not selected.
SKIPPED: Final = 'Skipped'

#: The value that selects DEFAULT_HASHES in a selection parsed by parse_hash_selection().
DEFAULT_SELECTION: Final = 'default'

#: The value that selects every hash returned by available_hashes() in a selection parsed by parse_hash_selection().
ALL_SELECTION: Final = 'all'

#: The keys of the hashes selected by select_hashes() in the current context.
_SELECTED: Final = ContextVar('frit_selected_rom_hashes', default=frozenset(HASH_SELECTORS[name] for name in DEFAULT_HASHES))


@dataclass(frozen=True, slots=True, eq=False)
class _ComputeContext:
    '''A block of Hashes.compute_within().'''
    hashes: Hashes
    context: Callable[[], AbstractContextManager[object]]


#: The blocks of Hashes.compute_within() that are active in the current context, with the innermost one last.
_COMPUTE_CONTEXTS: Final[ContextVar[tuple[_ComputeContext, ...]]] = ContextVar('frit_hash_compute_contexts', default=())


@functools.cache
def _module_available(name: str) -> bool:
    '''Return whether the module named `name` can be imported.

       The result is cached, as Python does not cache failed imports.'''
    try:
        import_module(name)
    except ImportError:
        return False

    return True


def available_hashes() -> tuple[str, ...]:
    '''Return the keys of HASH_SELECTORS whose optional dependencies, listed in OPTIONAL_HASHES, are installed.

       The names are returned in their canonical order.'''
    return tuple(name for name in HASH_SELECTORS if name not in OPTIONAL_HASHES or _module_available(OPTIONAL_HASHES[name]))


def available_file_hashes() -> tuple[str, ...]:
    '''Return the supported whole-file digest names in canonical order.'''
    return tuple(name for name in available_hashes() if name in _DIGESTS)


def hash_stream(stream: ROBinary, algorithm: str) -> str:
    '''Hash the bytes from the stream's current position to EOF and return lowercase hexadecimal.'''
    digest = _DIGESTS[algorithm]()
    update_hashes(stream, (digest,))
    return digest.value


def hash_data(stream: ROBinary, algorithms: Iterable[str]) -> frozendict[str, str]:
    '''Hash the whole of a stream with several algorithms in a single pass, keeping the position of the stream.

       Returns a mapping of the names in `algorithms`, which are those
       returned by available_file_hashes(), to lowercase hexadecimal
       digests. The stream is locked while it is read, as described for
       frit.core.util.stream_lock(). It is not read if `algorithms` is
       empty.'''
    digests = {name: _DIGESTS[name]() for name in algorithms}

    if not digests:
        return frozendict()

    _hash_stream(stream, digests.values())
    return frozendict({name: digest.value for name, digest in digests.items()})


def normalize_hash_names(names: Iterable[str], *, allowed: Collection[str] = HASH_SELECTORS) -> tuple[str, ...]:
    '''Return the hash names in `names`, matched ignoring case, without duplicates, in their canonical order.

       Raises ValueError if any of the names is not in `allowed`, which
       holds keys of HASH_SELECTORS, or names a hash whose optional
       dependency is not installed.'''
    selected = {name.lower() for name in names}
    known = tuple(name for name in HASH_SELECTORS if name in allowed)

    if unknown := sorted(selected.difference(known)):
        raise ValueError(f'Unknown hash names: {", ".join(map(repr, unknown))} (known names: {", ".join(known)})')

    if missing := sorted(name for name in selected & OPTIONAL_HASHES.keys() if not _module_available(OPTIONAL_HASHES[name])):
        extras = ', '.join(sorted({f'frit-core[{OPTIONAL_HASHES[name]}]' for name in missing}))
        raise ValueError(f'Unavailable hash names: {", ".join(map(repr, missing))} (install {extras} to use them)')

    return tuple(name for name in HASH_SELECTORS if name in selected)


def apply_hash_selection(
    items: Iterable[str],
    current: Iterable[str] | None = None,
    *,
    allowed: Collection[str] = HASH_SELECTORS,
    default: Iterable[str] = DEFAULT_HASHES,
) -> tuple[str, ...]:
    '''Apply a sequence of hash selection items, returning the selected hash names in their canonical order.

       Each item is a hash name from `allowed`, which holds keys of
       HASH_SELECTORS, optionally prefixed with `+` to add it to the
       selection or `-` to remove it, DEFAULT_SELECTION, which replaces
       the selection with the hash names in `default`, or ALL_SELECTION,
       which replaces the selection with the allowed hash names returned
       by available_hashes(). Items are applied in order, starting from
       the hash names in `current`, or those in `default` if it is None,
       except that the selection starts out empty if the first item is a
       hash name without a prefix. Names are matched ignoring case and
       whitespace around items is ignored. No items select nothing.

       Raises ValueError for hash names that are not allowed, including
       empty items, and for hashes whose optional dependency is not
       installed.'''
    items = [item.strip() for item in items]

    if not items:
        return ()

    # The default may be needed more than once.
    default = tuple(default)
    replace = items[0][:1] not in ('+', '-') and items[0].lower() not in (DEFAULT_SELECTION, ALL_SELECTION)
    selected = set() if replace else set(normalize_hash_names(default if current is None else current, allowed=allowed))

    for item in items:
        if item.lower() == DEFAULT_SELECTION:
            selected = set(default)
            continue

        if item.lower() == ALL_SELECTION:
            selected = {name for name in available_hashes() if name in allowed}
            continue

        prefix = item[:1]
        names = normalize_hash_names((item[1:] if prefix in ('+', '-') else item,), allowed=allowed)

        if prefix == '-':
            selected.difference_update(names)
        else:
            selected.update(names)

    return normalize_hash_names(selected, allowed=allowed)


def parse_hash_selection(
    value: str,
    current: Iterable[str] | None = None,
    *,
    allowed: Collection[str] = HASH_SELECTORS,
    default: Iterable[str] = DEFAULT_HASHES,
) -> tuple[str, ...]:
    '''Parse a comma-separated hash selection, returning the selected hash names in their canonical order.

       The items of `value` are applied as described for
       apply_hash_selection(), which also describes the other parameters.
       Empty items are skipped, so an empty `value` selects nothing.

       Raises ValueError for hash names that are not allowed and for
       hashes whose optional dependency is not installed.'''
    return apply_hash_selection([item for item in value.split(',') if item.strip()], current, allowed=allowed, default=default)


@contextlib.contextmanager
def select_hashes(names: Iterable[str]) -> Generator[None, None, None]:
    '''Limit the hashes reported by Hashes in the current context to those named in `names`.

       The names are keys of HASH_SELECTORS, matched ignoring case. While
       this is in effect, the info property of Hashes leaves out the
       standard digests that are not selected, reports SKIPPED for the
       RetroAchievements hash and the libretro identifier if they are not
       selected, and only lists the selected standard digests of
       components, while container checksums are always reported. Hashes
       that are not selected are only computed if they are needed for
       ones that are, or are accessed directly through the mapping
       interface of Hashes, which is not limited by the selection.

       Raises ValueError for unknown hash names and for hashes whose
       optional dependency is not installed.'''
    token = _SELECTED.set(frozenset(HASH_SELECTORS[name] for name in normalize_hash_names(names)))

    try:
        yield
    finally:
        _SELECTED.reset(token)


def _hash_stream(stream: ROBinary, digests: Collection[FullHash], *, size: int | None = None) -> None:
    with stream_lock(stream):
        position = stream.tell()
        try:
            stream.seek(0)
            _update_hashes(stream, digests, size=size)
        finally:
            stream.seek(position)


#: Whether digests recorded by containers are verified against the data they describe, as set by
#: set_verify_recorded_hashes().
_VERIFY_RECORDED = False

#: The setting of the innermost verify_recorded_hashes() block, or None outside of any.
_VERIFY_OVERRIDE: Final[ContextVar[bool | None]] = ContextVar('_VERIFY_OVERRIDE', default=None)


def set_verify_recorded_hashes(enabled: bool) -> None:
    '''Set whether digests recorded by containers are verified against the data they describe.

       When this is False, the default, a standard digest of a ROM whose
       whole byte stream is stored as is in a container that records that
       digest, such as the CRC32 of a ZIP member, is taken from the
       container without reading the data, and the matching container
       checksum is reported with a `valid` of None. When it is True, the
       digest is computed from the data, in the same pass as the other
       digests of the ROM, and the container checksum is verified against
       it. Hashes that were already computed keep their values.'''
    global _VERIFY_RECORDED

    _VERIFY_RECORDED = bool(enabled)


def get_verify_recorded_hashes() -> bool:
    '''Return whether digests recorded by containers are verified.

       This is the value of the innermost verify_recorded_hashes() block that
       the caller is in, or else the one set by set_verify_recorded_hashes().'''
    override = _VERIFY_OVERRIDE.get()

    return _VERIFY_RECORDED if override is None else override


@contextlib.contextmanager
def verify_recorded_hashes(enabled: bool = True) -> Generator[None, None, None]:
    '''Context manager setting whether digests recorded by containers are verified for the code in its block.

       This has the effect of set_verify_recorded_hashes(), but only for the
       current context, as described for the contextvars module, so that it
       does not affect other threads. Blocks can be nested. Hashes that were
       already computed keep their values, so ROMs should be loaded in the
       block, and results from a cache should be looked up in it.'''
    token = _VERIFY_OVERRIDE.set(bool(enabled))

    try:
        yield
    finally:
        _VERIFY_OVERRIDE.reset(token)


@dataclass(frozen=True, kw_only=True, slots=True)
class RecordedDigest:
    '''A digest recorded by a container for data it stores, which has not been verified against that data.

       `type` is the name of the standard digest, a key of HASH_SELECTORS,
       and `value` is its value, formatted as the standard digest is.'''
    type: str
    value: str


@dataclass(frozen=True, kw_only=True, slots=True)
class ContainerHash:
    '''A recorded digest, its algorithm, and whether it matches the stored data.

       `valid` is None if the digest was trusted without being verified,
       as described for set_verify_recorded_hashes().'''
    type: str
    value: str
    valid: bool | None


@dataclass(frozen=True, kw_only=True, slots=True)
class _RecordedValue:
    '''A standard digest of a ROM taken from a RecordedDigest instead of being computed.'''
    value: str


@dataclass(frozen=True, kw_only=True, slots=True)
class _PreloadedValue:
    '''A hash of a ROM given to Hashes.preload(), or computed by Hashes.match_digests().'''
    value: str


_COMPONENT_VIEW: Final = 'rom/components/'
_CONTAINER_VIEW: Final = 'container/'
_MATCH_VIEW: Final = 'match/'


def _match_view_id(view: ROMView) -> str:
    '''Return the text that identifies a view of a ROM used for matching among the hashes of the ROM.'''
    return f'{_MATCH_VIEW}{view.part or ""}/{view.role}/{view.data.size}/{view.name}'


def _stream_size(stream: ROBinary) -> int:
    '''Return the size of the data of a part of a ROM or another stream.'''
    size = getattr(stream, 'size', None)
    return size if isinstance(size, int) else file_size(stream)


class Hashes(ObjectInfo, Mapping[str, str | None]):
    '''Class for representing a collection of ROM hashes.

       Provides a mapping interface for accessing the individual
       hash values.

       The standard digests, which are CRC32, the algorithms of
       hashlib.algorithms_guaranteed, BLAKE2b with a 32-byte digest
       (blake2b_256), and the hashes in OPTIONAL_HASHES,
       describe the entire ROM byte stream and return None when there is
       no such stream. Hashes in OPTIONAL_HASHES whose optional dependency
       was not installed when the instance was created are not part of
       the mapping. RetroAchievements and
       libretro identifiers use their own format-specific data. Hashes
       are computed on demand.

       The derived libretro identifier is that of the data of the ROM in a
       format that RetroArch recognizes. If the format of the ROM has no
       hash class of its own for it, it is the libretro identifier, which
       is then only computed once.

       Disc tracks that form the whole stream share a read with the
       selected whole-disc digests, and a single track that is the whole
       disc reports those digests instead of computing its own. CHD container
       checksums can be verified from the same logical reads as the tracks.
       Standard digests that a container records for the whole byte stream
       are reused as described for set_verify_recorded_hashes().

       The components and container properties hold the additional
       digest mappings. They are included in serialized metadata.

       select_hashes() limits the hashes that the info and components
       properties report and compute. The mapping interface is not
       limited by it.

       match_digests() returns the digests of a single view of the ROM, as
       used for matching.

       known() returns the hashes that were computed so far, which can be
       given to preload() of another instance for the same data, so that
       only other hashes are computed.

       If computing a hash fails, nothing computed as part of that
       attempt is retained, and the next access computes it again.'''
    __slots__ = (
        '__aliased_derived',
        '__chd_container',
        '__component_recorded',
        '__component_streams',
        '__computed',
        '__components',
        '__container',
        '__legacy',
        '__factories',
        '__in_progress',
        '__lock',
        '__match_sizes',
        '__match_values',
        '__recorded',
        '__rom',
        '__shared_match_views',
        '__trusted_components',
    )

    def __init__(
        self: Self, rom: ROM, ra_hash: type[ROMHash], lr_crc: type[ROMHash], libretro_derived_id: type[ROMHash] | None = None,
    ) -> None:
        self.__rom = rom
        # If True, the derived libretro identifier is only kept as the libretro identifier.
        self.__aliased_derived = libretro_derived_id is None or libretro_derived_id is lr_crc
        self.__chd_container: dict[CHDFile, frozendict[str, ContainerHash]] = {}
        self.__component_streams: frozendict[str, ROBinary] | None = None
        self.__components: dict[str, dict[str, str]] = {}
        self.__container: frozendict[str, ContainerHash] | None = None
        self.__legacy: dict[str, str] = {}
        self.__computed: dict[str, ROMHash | _PreloadedValue | _RecordedValue | None] = {}
        self.__recorded: frozendict[str, RecordedDigest] | None = None
        self.__component_recorded: frozendict[str, frozendict[str, RecordedDigest]] | None = None
        self.__trusted_components: set[tuple[str, str]] = set()
        self.__in_progress: set[str] = set()
        # The digests of views used for matching, and the sizes of those that were asked for, by the identifiers of the views.
        self.__match_values: dict[str, dict[str, str]] = {}
        self.__match_sizes: dict[str, int] = {}
        # The identifiers that several views have, once they are known.
        self.__shared_match_views: frozenset[str] | None = None
        self.__lock = RLock()
        self.__factories = frozendict({
            **{name: _DIGESTS[name] for name in available_hashes() if name in _DIGESTS},
            'retroachievements_hash': ra_hash,
            'libretro_crc': lr_crc,
            'libretro_derived_id': lr_crc if libretro_derived_id is None else libretro_derived_id,
        })

    def __contains__(self: Self, key: Any) -> bool:
        return key in self.__factories

    def __len__(self: Self) -> int:
        return len(self.__factories)

    def __iter__(self: Self) -> Iterator[str]:
        return iter(self.__factories)

    @overload
    def __getitem__(self: Self, key: Literal['retroachievements_hash', 'libretro_crc', 'libretro_derived_id']) -> str: ...

    @overload
    def __getitem__(self: Self, key: str) -> str | None: ...

    def __getitem__(self: Self, key: str) -> str | None:
        key = self.__stored_key(key)

        with self.__lock:
            if key not in self.__computed:
                with self.__computing():
                    self.__compute(key)

            result = self.__computed[key]
            return result.value if result is not None else None

    def __stored_key(self: Self, key: str) -> str:
        '''Return the key that the value of a hash is kept under.'''
        return 'libretro_crc' if self.__aliased_derived and key == 'libretro_derived_id' else key

    def __compute(self: Self, key: str) -> None:
        if key in self.__in_progress:
            raise RuntimeError(f'Computing the {key} hash requires itself')

        hash_obj = self.__factories[key]()

        match hash_obj:
            case FullHash():
                self.__compute_full(key)
            case DeferredHash():
                self.__in_progress.add(key)

                try:
                    hash_obj.update(self.__rom)
                finally:
                    self.__in_progress.discard(key)

                self.__computed[key] = hash_obj
            case _:
                raise RuntimeError(f'Invalid type for the {key} hash: {type(hash_obj)}')

    def __recorded_digests(self: Self) -> frozendict[str, RecordedDigest]:
        if self.__recorded is None:
            self.__recorded = frozendict(self.__rom._whole_storage_digests)
        return self.__recorded

    def __component_recorded_digests(self: Self) -> frozendict[str, frozendict[str, RecordedDigest]]:
        if self.__component_recorded is None:
            self.__component_recorded = frozendict({
                name: frozendict(digests) for name, digests in self.__rom._component_storage_digests.items()
            })
        return self.__component_recorded

    def __use_recorded_components(self: Self) -> None:
        '''Take the component digests that archives record from them instead of computing them, unless verifying.'''
        if get_verify_recorded_hashes():
            return
        for name, digests in self.__component_recorded_digests().items():
            cached = self.__components.setdefault(name, {})
            for recorded in digests.values():
                if recorded.type in _DIGESTS and recorded.type not in cached:
                    cached[recorded.type] = recorded.value
                    self.__trusted_components.add((name, recorded.type))

    def __use_recorded(self: Self) -> None:
        '''Take the digests of the whole stream that a container records from it instead of computing them, unless verifying.'''
        if get_verify_recorded_hashes():
            return
        for recorded in self.__recorded_digests().values():
            if recorded.type in _DIGESTS and recorded.type in self.__factories:
                self.__computed.setdefault(recorded.type, _RecordedValue(value=recorded.value))

    @contextlib.contextmanager
    def compute_within(self: Self, context: Callable[[], AbstractContextManager[object]], /) -> Generator[None, None, None]:
        '''Compute hashes within a context manager returned by `context` while this one is active, whatever they are needed for.

           This can record which files are read to compute the hashes of one
           of several ROMs that are used together. Context managers can be
           nested, if a hash needs another one.

           Like select_hashes(), this only affects the current context, so
           several threads can use it for the same instance at once, and
           each only computes hashes within its own context managers. A hash
           that another thread has computed is not computed again. `context`
           is called with the lock of the instance held, so it MUST NOT wait
           for a thread that uses the instance.'''
        entry = _ComputeContext(self, context)
        _COMPUTE_CONTEXTS.set((*_COMPUTE_CONTEXTS.get(), entry))

        try:
            yield
        finally:
            # Blocks do not have to end in the reverse order, so only this one is taken out.
            _COMPUTE_CONTEXTS.set(tuple(other for other in _COMPUTE_CONTEXTS.get() if other is not entry))

    def __computing(self: Self) -> AbstractContextManager[object]:
        '''Return the context manager to compute hashes in, which is that of the innermost compute_within() block of the current context.'''
        entry = next((entry for entry in reversed(_COMPUTE_CONTEXTS.get()) if entry.hashes is self), None)
        return contextlib.nullcontext() if entry is None else entry.context()

    def match_digests(self: Self, view: ROMView, names: Iterable[str], /) -> frozendict[str, str]:
        '''Return standard digests of a view of the ROM, by name.

           The view MUST be one of ROM.match_views, one that
           ROM.untrimmed_view() returned, or one of the part that the
           `trimming` rules of the format name.

           `names` are names returned by available_file_hashes(). Those that
           are not known yet are computed in a single pass, and kept like
           the other hashes, so known() and preload() include them.

           If the view presents the whole byte stream of the ROM, these are
           the standard digests of the ROM, and those that a container
           records are reused as described for set_verify_recorded_hashes().
           Selections made with select_hashes() have no effect.'''
        names = tuple(names)
        with self.__lock:
            if view.data is self.__rom._whole_hash_data:
                return self.__whole_digests(view.data, names)

            view_id = _match_view_id(view)
            unique = self.__is_trim_view(view)
            if not unique and self.__shared_match_views is None:
                # If the data of another view cannot be read, its size may not be known either, for which the libraries that read
                # archives raise many kinds of errors. This does not affect the data of this view.
                with contextlib.suppress(Exception):
                    counts = Counter(map(_match_view_id, self.__rom.match_views))
                    self.__shared_match_views = frozenset(other for other, count in counts.items() if count > 1)
            if not unique and (self.__shared_match_views is None or view_id in self.__shared_match_views):
                # It is not known which of the views a digest belongs to.
                with self.__computing():
                    return hash_data(view.data, names)

            self.__match_sizes[view_id] = view.data.size
            known = self.__match_values.get(view_id, {})
            if missing := tuple(name for name in names if name not in known):
                with self.__computing():
                    known = known | hash_data(view.data, missing)
                self.__match_values[view_id] = known
            return frozendict({name: known[name] for name in names})

    def __is_trim_view(self: Self, view: ROMView) -> bool:
        '''Return whether a view presents a part used to restore padding, whose name is enough to identify its data.'''
        rules = self.__rom.META.trimming
        return rules is not None and view.part is not None and (view.part == rules.part or Padding.from_part(view.part) is not None)

    def __whole_digests(self: Self, whole: ROMPart, names: tuple[str, ...]) -> frozendict[str, str]:
        '''Return digests of the whole byte stream, computing only those that are missing.'''
        self.__use_recorded()
        known = {name: result.value for name in names if (result := self.__computed.get(name)) is not None}
        if missing := tuple(name for name in names if name not in known):
            with self.__computing():
                computed = hash_data(whole, missing)
            self.__computed.update((name, _PreloadedValue(value=value)) for name, value in computed.items())
            known |= computed
        return frozendict({name: known[name] for name in names})

    def __compute_full(self: Self, key: str) -> None:
        self.__use_recorded()
        if key in self.__computed:
            return

        whole = self.__rom._whole_hash_data
        legacy = self.__rom._hash_data
        standard = key in _DIGESTS
        include_standard = standard or whole is legacy
        include_ids = not standard or whole is legacy
        selected = frozenset(map(self.__stored_key, _SELECTED.get()))
        full = {}
        for name, factory in self.__factories.items():
            if name != self.__stored_key(name):
                continue
            if name in self.__computed or not (include_standard if name in _DIGESTS else include_ids):
                continue
            # Other hashes are only computed in the same pass if they are selected.
            if name != key and name not in selected:
                continue
            digest = factory()
            if isinstance(digest, FullHash):
                full[name] = digest

        part = whole if standard else legacy
        if part is None:
            self.__computed.update(dict.fromkeys(full))
        else:
            if part is not whole or not self.__compute_disc(whole, full):
                _hash_stream(part, full.values())
            self.__computed.update(full)

    def __compute_disc(self: Self, whole: ROMPart | None, full: Mapping[str, FullHash]) -> bool:
        if not isinstance(self.__rom, OpticalROM):
            return False
        self.__use_recorded_components()
        chds = self.__rom._hash_chds
        if not chds and not isinstance(whole, _DiscHashPart):
            return False

        tracks: tuple[tuple[str, ROBinary, int | None], ...]
        if isinstance(whole, _DiscHashPart):
            tracks = whole.components
        else:
            streams = self.__get_component_streams()
            tracks = tuple((name, stream, None) for name, stream in streams.items() if name.startswith('track'))

        selected = _SELECTED.get()
        # A lone track that is the whole disc reuses the whole-disc digests instead of computing its own.
        single = isinstance(whole, _DiscHashPart) and len(tracks) == 1
        pending = []
        for name, stream, size in tracks:
            cached = self.__components.setdefault(name, {})
            wanted = tuple(k for k in _DIGESTS if k in selected and k not in cached)
            if single or stream is whole:
                for k in wanted:
                    if k not in full and (computed := self.__computed.get(k)) is not None:
                        cached[k] = computed.value
                digests = {k: full[k] if k in full else _DIGESTS[k]() for k in wanted if k not in cached}
                combined = (*full.values(), *(digest for digest in digests.values() if digest not in full.values()))
            else:
                digests = {k: _DIGESTS[k]() for k in wanted}
                combined = (*full.values(), *digests.values()) if isinstance(whole, _DiscHashPart) else tuple(digests.values())
            if combined:
                pending.append((name, stream, size, digests, combined))

        if not pending:
            return False
        with contextlib.ExitStack() as stack:
            scans = {
                chd: stack.enter_context(chd._scan_logical_hashes()) for chd in dict.fromkeys(chds)
                if chd not in self.__chd_container
            }
            if full and not isinstance(whole, _DiscHashPart) and whole is not None:
                if all(stream is not whole for _, stream, _, _, _ in pending):
                    _hash_stream(whole, full.values())
            for _, stream, size, _, combined_digests in pending:
                _hash_stream(stream, combined_digests, size=size)
            container = {chd: scan.finish() for chd, scan in scans.items()}

        for name, _, _, digests, _ in pending:
            self.__components.setdefault(name, {}).update((k, digest.value) for k, digest in digests.items())
        self.__chd_container.update(container)
        return True

    def __compute_selected_disc(self: Self, whole: ROMPart | None, selected: tuple[str, ...]) -> None:
        if not selected:
            return
        if whole is not None:
            if missing := next((k for k in selected if k not in self.__computed and k in self.__factories), None):
                self[missing]
        self.__compute_disc(whole, {})

    def __get_component_streams(self: Self) -> frozendict[str, ROBinary]:
        if self.__component_streams is None:
            self.__component_streams = frozendict(self.__rom._hash_components)
        return self.__component_streams

    def _legacy_digest(self: Self, algorithm: str) -> str | None:
        '''Return a standard digest of the original identifier input.

           Other selected standard digests that have not been computed yet
           are computed in the same pass.'''
        with self.__lock:
            part = self.__rom._hash_data
            if part is None:
                return None
            if part is self.__rom._whole_hash_data:
                return self[algorithm]
            if algorithm not in self.__legacy:
                selected = _SELECTED.get()
                digests = {
                    name: factory() for name, factory in _DIGESTS.items()
                    if name not in self.__legacy and (name == algorithm or name in selected)
                }
                _hash_stream(part, digests.values())
                self.__legacy.update((name, digest.value) for name, digest in digests.items())
            return self.__legacy[algorithm]

    @property
    def components(self: Self) -> frozendict[str, frozendict[str, str]]:
        '''Map component names to their standard digests.

           Only the digests selected by select_hashes() are computed and
           listed.'''
        with self.__lock, self.__computing():
            streams = self.__get_component_streams()
            self.__use_recorded_components()
            selected = tuple(k for k in _DIGESTS if k in _SELECTED.get())
            whole = self.__rom._whole_hash_data
            if isinstance(self.__rom, OpticalROM) and (isinstance(whole, _DiscHashPart) or self.__rom._hash_chds):
                self.__compute_selected_disc(whole, selected)
            components: dict[str, frozendict[str, str]] = {}
            for name, stream in streams.items():
                if stream is whole:
                    components[name] = frozendict({k: value for k in selected if (value := self[k]) is not None})
                    continue
                cached = self.__components.setdefault(name, {})
                if digests := {k: _DIGESTS[k]() for k in selected if k not in cached}:
                    _hash_stream(stream, digests.values())
                    cached.update((k, digest.value) for k, digest in digests.items())
                components[name] = frozendict({k: cached[k] for k in selected})
            return frozendict(components)

    @property
    def container(self: Self) -> frozendict[str, ContainerHash]:
        '''Map storage checksum names to their recorded values and verification results.

           CHD verification shares its logical scan with the selected disc
           digests. Digests that a container records for the whole byte
           stream of the ROM are trusted or verified against the standard
           digests of the ROM, as set by set_verify_recorded_hashes().
        '''
        with self.__lock, self.__computing():
            if self.__container is None:
                result = dict(self.__rom._hash_container)
                verify = get_verify_recorded_hashes()
                for name, digest in self.__recorded_digests().items():
                    if verify and isinstance(self.__computed.get(digest.type), _RecordedValue):
                        # A value trusted before verification was enabled is not evidence of validity.
                        del self.__computed[digest.type]
                    valid = self[digest.type] == digest.value if verify else None
                    result[name] = ContainerHash(type=digest.type, value=digest.value, valid=valid)
                result.update(self.__component_container(verify))
                if isinstance(self.__rom, OpticalROM):
                    chds = self.__rom._hash_chds
                    if any(chd not in self.__chd_container and chd._recorded_hash_values for chd in chds):
                        selected = tuple(k for k in _DIGESTS if k in _SELECTED.get())
                        self.__compute_selected_disc(self.__rom._whole_hash_data, selected)
                    for chd in chds:
                        checksums = self.__chd_container.get(chd)
                        result.update(chd.recorded_hashes() if checksums is None else checksums)
                self.__container = frozendict(result)
            return self.__container

    def __component_container(self: Self, verify: bool) -> dict[str, ContainerHash]:
        '''Report the digests archives record for components, verifying them against the data if `verify` is True.

           Selected component digests are verified from the pass that
           computes them, and others from a pass of their own.'''
        recorded = self.__component_recorded_digests()
        if verify and recorded:
            for name, kind in self.__trusted_components:
                # A value trusted before verification was enabled is not evidence of validity.
                self.__components.get(name, {}).pop(kind, None)
            self.__trusted_components.clear()
            self.components
            streams = self.__get_component_streams()
            whole = self.__rom._whole_hash_data
            for name, digests in recorded.items():
                cached = self.__components.setdefault(name, {})
                stream = streams[name]
                if stream is whole:
                    cached.update(
                        (d.type, value) for d in digests.values()
                        if d.type in _DIGESTS and d.type not in cached and (value := self[d.type]) is not None
                    )
                elif missing := {d.type: _DIGESTS[d.type]() for d in digests.values() if d.type in _DIGESTS and d.type not in cached}:
                    _hash_stream(stream, missing.values())
                    cached.update((k, digest.value) for k, digest in missing.items())
        return {
            key: ContainerHash(
                type=digest.type, value=digest.value,
                valid=self.__components.get(name, {}).get(digest.type) == digest.value if verify else None,
            )
            for name, digests in recorded.items() for key, digest in digests.items()
        }

    def preload(self: Self, values: Iterable[HashValue], /) -> None:
        '''Use hashes that known() returned for the same data instead of computing them.

           The data MUST have been loaded in the same way, and with the same
           setting for set_verify_recorded_hashes(). If there are checksums
           of the container among the values, they MUST be all that it has.
           Values for other views, and for algorithms that are not available,
           are ignored.

           Raises RuntimeError if any hash was already computed.'''
        with self.__lock:
            if (
                self.__computed or self.__legacy or self.__chd_container or self.__container is not None or self.__match_values
                or any(self.__components.values())
            ):
                raise RuntimeError('Hashes can only be preloaded before any of them are computed')

            container = {}
            for value in values:
                if value.view == 'rom':
                    if value.algorithm in self.__factories:
                        self.__computed[self.__stored_key(value.algorithm)] = None if value.value is None else _PreloadedValue(value=value.value)
                elif value.value is None:
                    continue
                elif value.view.startswith(_COMPONENT_VIEW):
                    if value.algorithm in _DIGESTS:
                        name = value.view.removeprefix(_COMPONENT_VIEW)
                        self.__components.setdefault(name, {})[value.algorithm] = value.value
                elif value.view.startswith(_MATCH_VIEW):
                    if value.algorithm in _DIGESTS:
                        self.__match_values.setdefault(value.view, {})[value.algorithm] = value.value
                elif value.view.startswith(_CONTAINER_VIEW):
                    name = value.view.removeprefix(_CONTAINER_VIEW)
                    container[name] = ContainerHash(type=value.algorithm, value=value.value, valid=value.valid)
            if container:
                self.__container = frozendict(container)

    def known(self: Self) -> tuple[HashValue, ...]:
        '''Return the hashes that are known so far, without computing any, including those given to preload().

           The views are those described for frit.core.rom.cache.HashValue,
           and hashes that do not apply to the ROM have a value of None.
           The size of the identifiers, and of the digests of a ROM without a
           single byte stream, is that of the whole ROM. Checksums of the
           container are only included once all of them were worked out, and
           their size is 0. So is that of digests given to preload() for a
           view that match_digests() was not called for. Digests of the
           original identifier input are left out. If the derived libretro
           identifier is the libretro identifier, both are included.'''
        with self.__lock:
            values: list[HashValue] = []
            if self.__computed or any(self.__components.values()):
                whole = self.__rom._whole_hash_data
                streams = self.__get_component_streams()
                sizes = {name: _stream_size(stream) for name, stream in streams.items()}
                if isinstance(whole, _DiscHashPart):
                    sizes |= {name: size for name, _, size in whole.components if size is not None}
                size = sum(sizes.values()) if whole is None else _stream_size(whole)
                computed = {key: None if result is None else result.value for key, result in self.__computed.items()}
                if self.__aliased_derived and 'libretro_crc' in computed:
                    computed['libretro_derived_id'] = computed['libretro_crc']
                values.extend(HashValue(view='rom', algorithm=key, value=value, size=size) for key, value in computed.items())
                for name in dict.fromkeys((*streams, *self.__components)):
                    digests = dict(self.__components.get(name, {}))
                    if whole is not None and streams.get(name) is whole:
                        digests |= {key: value for key, value in computed.items() if key in _DIGESTS and value is not None}
                    values.extend(
                        HashValue(view=f'{_COMPONENT_VIEW}{name}', algorithm=key, value=value, size=sizes.get(name, size))
                        for key, value in digests.items()
                    )
            values.extend(
                HashValue(view=view, algorithm=key, value=value, size=self.__match_sizes.get(view, 0))
                for view, digests in self.__match_values.items() for key, value in digests.items()
            )
            if self.__container is not None:
                values.extend(
                    HashValue(view=f'{_CONTAINER_VIEW}{name}', algorithm=digest.type, value=digest.value, size=0, valid=digest.valid)
                    for name, digest in self.__container.items()
                )
            return tuple(values)

    @property
    def info(self: Self) -> InfoDict:
        '''The hashes of the ROM, limited to those selected by select_hashes().

           Standard digests that are not selected are left out, as are
           those of a ROM with no single byte stream, and identifiers that
           are not selected are reported as SKIPPED.'''
        selected = _SELECTED.get()
        info: InfoDict = {}
        for k in self.__factories:
            if k in selected:
                if (value := self[k]) is not None:
                    info[k] = value
            elif k not in _DIGESTS:
                info[k] = SKIPPED
        components: InfoDict = {name: {k: value for k, value in digests.items()} for name, digests in self.components.items()}
        container: InfoDict = {name: digest for name, digest in self.container.items()}
        return info | {'components': components, 'container': container}
