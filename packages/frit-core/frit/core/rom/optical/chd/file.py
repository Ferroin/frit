# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Version-independent access to the hunks and metadata of CHD files.

   CHDFile parses the header, hunk map, and metadata of CHD versions 3, 4, and
   5 from a seekable binary stream, which the caller continues to own. Header
   parsing and map decoding are performed by per-version `CHDHeader`
   subclasses registered in `HEADER_VERSIONS`, so support for further versions
   only requires a new subclass. Each map is normalized into a sequence of
   `HunkEntry` records describing where and how each hunk is stored.

   Hunks are decompressed on demand and cached. Every hunk is verified against
   the checksum stored in its map entry. Compressed hunks are decompressed with
   the native decoder when the optional frit.native.chd package is installed, and with the
   pure Python codecs otherwise, with identical results. With the native decoder, reads of
   logical data decompress the hunks they cover together, with up to four
   decoding threads. Sequential checksum verification overlaps reading the
   next window with consuming the current one when a thread can be reserved.
   The package also decodes compressed version 5 hunk maps, again with identical
   results. Hunks stored in a parent CHD require that parent to be supplied. Content-specific views, such as those for CDs
   and DVDs, are built on top of CHDFile in other modules.
'''

import struct

from abc import ABC, abstractmethod
from collections.abc import Sequence
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass
from enum import IntEnum, unique
from typing import TYPE_CHECKING, ClassVar, overload
lazy import hashlib
lazy import zlib

lazy from binascii import crc_hqx
lazy from concurrent.futures import ThreadPoolExecutor
lazy from contextvars import copy_context
lazy from threading import RLock

from ...exceptions import ROMException
from ....types.cache import Cache
from ....types.file import ROFileBase
lazy from ._bitstream import BitReader, BitWriter, HuffmanDecoder, HuffmanEncoder
lazy from ._native import NativeHunks, NativeMap, decode_map_v5, write_chd as native_write_chd
lazy from .codec import LEGACY_CODECS, get_codec
lazy from ...hash import ContainerHash
lazy from ....file.expansion import check_expanded_size
lazy from ....threads import reserve_threads
lazy from ....util import preserve_stream_position, read_exact

if TYPE_CHECKING:
    from collections.abc import Iterator
    from concurrent.futures import Future
    from typing import BinaryIO, Final, Self

    from .codec import CHDCodec
    from ....threads import ThreadReservation
    from ....types.file import ROBinary

MAGIC: Final = b'MComprHD'

# Metadata tags relevant to the content types currently understood.
METADATA_CD_SESSION: Final = b'CHSE'
METADATA_CD_TRACK_V1: Final = b'CHTR'
METADATA_CD_TRACK_V2: Final = b'CHT2'
METADATA_CD_LEGACY: Final = b'CHCD'
METADATA_GD_TRACK: Final = b'CHGD'
METADATA_GD_LEGACY: Final = b'CHGT'
METADATA_DVD: Final = b'DVD '
METADATA_HARD_DISK: Final = b'GDDD'
METADATA_AV: Final = b'AVAV'

# Number of decoded hunk maps kept by CHDHeader.read_map().
MAP_CACHE_SIZE: Final = 4

_MAX_DECODE_THREADS: Final = 4
_LOGICAL_HASH_SCANS: Final[ContextVar[frozendict[CHDFile, _LogicalHashScan]]] = ContextVar(
    'chd_logical_hash_scans', default=frozendict(),
)


class CHDError(ROMException, OSError, ValueError):
    '''Raised when a CHD file is damaged, or cannot be read or written.

       This is an OSError, like the errors of the native decoder, and a
       ValueError, like those for other invalid data. The error of the
       library or codec that caused it, if any, is its `__cause__`.'''


class CHDMissingParentError(CHDError):
    '''Raised when a hunk that is stored in the parent of a CHD is read without the parent.'''


@unique
class HunkStorage(IntEnum):
    '''How a hunk is stored, independent of the CHD version.'''
    __slots__ = ()

    COMPRESSED = 0
    UNCOMPRESSED = 1
    MINI = 2
    SELF = 3
    PARENT = 4
    UNALLOCATED = 5


@unique
class ChecksumType(IntEnum):
    __slots__ = ()

    NONE = 0
    CRC16 = 1
    CRC32 = 2


@dataclass(frozen=True, slots=True, kw_only=True)
class HunkEntry:
    '''Normalized location of a single hunk.

       `offset` is a file offset for compressed and uncompressed hunks, the
       eight data bytes for mini hunks, a hunk number for self references, and
       a byte offset into the parent's logical data for parent references.
       `codec` indexes `CHDHeader.codecs` for compressed hunks.'''
    storage: HunkStorage
    offset: int = 0
    length: int = 0
    codec: int = 0
    checksum: int = 0
    checksum_type: ChecksumType = ChecksumType.NONE


@dataclass(frozen=True, slots=True, kw_only=True)
class MetadataEntry:
    tag: bytes
    flags: int
    data: bytes


@dataclass(frozen=True, slots=True, kw_only=True)
class CHDHeader(ABC):
    '''Version-specific CHD header contents.

       Hashes absent from a version are None. `codecs` lists the codec tags
       that compressed hunk entries refer to by index.'''
    version: int
    codecs: tuple[str, ...]
    hunk_bytes: int
    hunk_count: int
    unit_bytes: int
    logical_bytes: int
    meta_offset: int
    sha1: bytes | None
    raw_sha1: bytes | None
    md5: bytes | None
    parent_sha1: bytes | None
    parent_md5: bytes | None

    VERSION: ClassVar[int]
    LENGTH: ClassVar[int]

    @classmethod
    @abstractmethod
    def parse(cls: type[Self], data: bytes) -> Self:
        '''Parse a header of LENGTH bytes, including the common prefix.'''

    def read_map(self: Self, file: ROBinary) -> Sequence[HunkEntry]:
        '''Read and normalize the hunk map.

           Decoded maps are cached by header and raw map contents, so that
           opening the same CHD repeatedly, as format detection does, only
           decodes its map once. Only the raw map is read on a cache hit.'''
        key = (self, self._read_map_data(file))
        try:
            return _MAP_CACHE[key]
        except KeyError:
            pass

        try:
            entries = self._decode_map(key[1])
        except CHDError:
            raise
        except ValueError as exc:
            raise CHDError(str(exc)) from exc

        _MAP_CACHE[key] = entries
        return entries

    @abstractmethod
    def _read_map_data(self: Self, file: ROBinary) -> bytes:
        '''Read the raw, still encoded hunk map.'''

    @abstractmethod
    def _decode_map(self: Self, data: bytes) -> Sequence[HunkEntry]:
        '''Decode a raw hunk map returned by _read_map_data().'''

    @property
    def has_parent(self: Self) -> bool:
        return any(self.parent_sha1 or b'') or any(self.parent_md5 or b'')

    def matches_parent(self: Self, parent: CHDHeader) -> bool:
        '''Return whether all recorded parent digests match the candidate header.'''
        return (
            (self.parent_sha1 is None or self.parent_sha1 == parent.sha1)
            and (self.parent_md5 is None or self.parent_md5 == parent.md5)
        )


def _nonzero(value: bytes) -> bytes | None:
    return value if any(value) else None


@dataclass(frozen=True, slots=True, kw_only=True)
class _LegacyHeader(CHDHeader):
    '''Shared handling for the 16-byte map entries of v3 and v4 headers.'''
    flags: int

    _ENTRY: ClassVar[struct.Struct] = struct.Struct('>QIHBB')
    _STORAGE: ClassVar[frozendict[int, HunkStorage]] = frozendict({
        1: HunkStorage.COMPRESSED,
        2: HunkStorage.UNCOMPRESSED,
        3: HunkStorage.MINI,
        4: HunkStorage.SELF,
        5: HunkStorage.PARENT,
    })

    @staticmethod
    def _codecs(compression: int) -> tuple[str, ...]:
        if compression == 0:
            return ()
        if compression not in LEGACY_CODECS:
            raise CHDError(f'Unknown CHD compression type: {compression}')
        return (LEGACY_CODECS[compression],)

    def _read_map_data(self: Self, file: ROBinary) -> bytes:
        file.seek(self.LENGTH)
        return read_exact(file, self.hunk_count * self._ENTRY.size)

    def _decode_map(self: Self, data: bytes) -> tuple[HunkEntry, ...]:
        entries = []
        for offset, crc, length_low, length_high, flags in self._ENTRY.iter_unpack(data):
            if (flags & 0xf) not in self._STORAGE:
                raise CHDError(f'Invalid CHD map entry type: {flags & 0xf}')
            storage = self._STORAGE[flags & 0xf]
            if storage is HunkStorage.COMPRESSED and not self.codecs:
                raise CHDError('CHD map references an undefined codec')
            # Parent references index hunks, which share the child's hunk size.
            entries.append(HunkEntry(
                storage=storage,
                offset=offset * self.hunk_bytes if storage is HunkStorage.PARENT else offset,
                length=length_low | (length_high << 16),
                checksum=crc,
                checksum_type=ChecksumType.NONE if flags & 0x10 else ChecksumType.CRC32,
            ))
        return tuple(entries)

    @property
    def has_parent(self: Self) -> bool:
        return bool(self.flags & 1)


@dataclass(frozen=True, slots=True, kw_only=True)
class CHDHeaderV3(_LegacyHeader):
    VERSION = 3
    LENGTH = 120

    @classmethod
    def parse(cls: type[Self], data: bytes) -> Self:
        flags, compression, hunks, logical, meta, md5, parent_md5, hunk_bytes, sha1, parent_sha1 = \
            struct.unpack_from('>IIIQQ16s16sI20s20s', data, 0x10)
        return cls(
            version=3, codecs=cls._codecs(compression), hunk_bytes=hunk_bytes, hunk_count=hunks, unit_bytes=hunk_bytes,
            logical_bytes=logical, meta_offset=meta, sha1=sha1, raw_sha1=None, md5=md5, parent_sha1=_nonzero(parent_sha1),
            parent_md5=_nonzero(parent_md5), flags=flags,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class CHDHeaderV4(_LegacyHeader):
    VERSION = 4
    LENGTH = 108

    @classmethod
    def parse(cls: type[Self], data: bytes) -> Self:
        flags, compression, hunks, logical, meta, hunk_bytes, sha1, parent_sha1, raw_sha1 = \
            struct.unpack_from('>IIIQQI20s20s20s', data, 0x10)
        return cls(
            version=4, codecs=cls._codecs(compression), hunk_bytes=hunk_bytes, hunk_count=hunks, unit_bytes=hunk_bytes,
            logical_bytes=logical, meta_offset=meta, sha1=sha1, raw_sha1=raw_sha1, md5=None, parent_sha1=_nonzero(parent_sha1),
            parent_md5=None, flags=flags,
        )


@unique
class _V5Code(IntEnum):
    '''Compression types used in compressed v5 maps.'''
    __slots__ = ()

    CODEC_0 = 0
    CODEC_1 = 1
    CODEC_2 = 2
    CODEC_3 = 3
    NONE = 4
    SELF = 5
    PARENT = 6
    RLE_SMALL = 7
    RLE_LARGE = 8
    SELF_0 = 9
    SELF_1 = 10
    PARENT_SELF = 11
    PARENT_0 = 12
    PARENT_1 = 13


@dataclass(frozen=True, slots=True, kw_only=True)
class CHDHeaderV5(CHDHeader):
    map_offset: int

    VERSION = 5
    LENGTH = 124

    @classmethod
    def parse(cls: type[Self], data: bytes) -> Self:
        *tags, logical, map_offset, meta, hunk_bytes, unit_bytes, raw_sha1, sha1, parent_sha1 = \
            struct.unpack_from('>4s4s4s4sQQQII20s20s20s', data, 0x10)
        codecs = []
        for tag in tags:
            if tag == bytes(4):
                break
            codecs.append(tag.decode('latin-1'))
        if not hunk_bytes or not unit_bytes or hunk_bytes % unit_bytes:
            raise CHDError('Invalid CHD hunk or unit size')
        return cls(
            version=5, codecs=tuple(codecs), hunk_bytes=hunk_bytes, hunk_count=-(-logical // hunk_bytes), unit_bytes=unit_bytes,
            logical_bytes=logical, meta_offset=meta, sha1=sha1, raw_sha1=raw_sha1, md5=None, parent_sha1=_nonzero(parent_sha1),
            parent_md5=None, map_offset=map_offset,
        )

    def _read_map_data(self: Self, file: ROBinary) -> bytes:
        file.seek(self.map_offset)
        if not self.codecs:
            return read_exact(file, self.hunk_count * 4)
        check_expanded_size(self.hunk_count * 12)
        header = read_exact(file, 0x10)
        return header + read_exact(file, int.from_bytes(header[0:4], 'big'))

    def _decode_map(self: Self, data: bytes) -> Sequence[HunkEntry]:
        if not self.codecs:
            return tuple(
                HunkEntry(storage=HunkStorage.UNCOMPRESSED, offset=block * self.hunk_bytes, length=self.hunk_bytes) if block
                else HunkEntry(storage=HunkStorage.PARENT if self.has_parent else HunkStorage.UNALLOCATED, offset=index * self.hunk_bytes)
                for index, (block,) in enumerate(struct.iter_unpack('>I', data))
            )
        native = decode_map_v5(
            data, hunk_count=self.hunk_count, hunk_bytes=self.hunk_bytes, unit_bytes=self.unit_bytes, codec_count=len(self.codecs),
        )
        if native is not None:
            return _NativeHunkMap(native, self.unit_bytes)
        header = data[:0x10]
        offset = int.from_bytes(header[4:10], 'big')
        length_bits, self_bits, parent_bits = header[12:15]
        bits = BitReader(data, 0x10)
        decoder = HuffmanDecoder(16, 8)
        decoder.import_tree_rle(bits)
        codes = []
        last = 0
        repeat = 0
        for _ in range(self.hunk_count):
            if repeat:
                repeat -= 1
            else:
                value = decoder.decode(bits)
                if value == _V5Code.RLE_SMALL:
                    repeat = 2 + decoder.decode(bits)
                elif value == _V5Code.RLE_LARGE:
                    repeat = 2 + 16 + (decoder.decode(bits) << 4)
                    repeat += decoder.decode(bits)
                else:
                    last = value
            codes.append(last)
        entries = []
        raw = bytearray()
        last_self = 0
        last_parent = 0
        units_per_hunk = self.hunk_bytes // self.unit_bytes
        for index, code in enumerate(codes):
            storage = HunkStorage.COMPRESSED
            entry_offset = 0
            entry_length = 0
            crc = 0
            match code:
                case _V5Code.CODEC_0 | _V5Code.CODEC_1 | _V5Code.CODEC_2 | _V5Code.CODEC_3 | _V5Code.NONE:
                    if code == _V5Code.NONE:
                        storage = HunkStorage.UNCOMPRESSED
                        entry_length = self.hunk_bytes
                    else:
                        entry_length = bits.read(length_bits)
                    entry_offset = offset
                    offset += entry_length
                    crc = bits.read(16)
                case _V5Code.SELF:
                    storage = HunkStorage.SELF
                    entry_offset = last_self = bits.read(self_bits)
                case _V5Code.SELF_0 | _V5Code.SELF_1:
                    storage = HunkStorage.SELF
                    last_self += code == _V5Code.SELF_1
                    entry_offset = last_self
                case _V5Code.PARENT:
                    storage = HunkStorage.PARENT
                    entry_offset = last_parent = bits.read(parent_bits)
                case _V5Code.PARENT_SELF:
                    storage = HunkStorage.PARENT
                    entry_offset = last_parent = index * units_per_hunk
                case _V5Code.PARENT_0 | _V5Code.PARENT_1:
                    storage = HunkStorage.PARENT
                    last_parent += units_per_hunk if code == _V5Code.PARENT_1 else 0
                    entry_offset = last_parent
                case _:
                    raise CHDError(f'Invalid CHD map entry type: {code}')
            if entry_length >= 1 << 24 or entry_offset >= 1 << 48:
                raise CHDError('CHD map entry length or offset exceeds its field width')
            # The map checksum covers MAME's 12-byte in-memory map entries.
            stored = {HunkStorage.SELF: _V5Code.SELF, HunkStorage.PARENT: _V5Code.PARENT}.get(storage, code)
            raw += bytes((stored,)) + entry_length.to_bytes(3, 'big') + entry_offset.to_bytes(6, 'big') + crc.to_bytes(2, 'big')
            if storage is HunkStorage.COMPRESSED and code >= len(self.codecs):
                raise CHDError('CHD map references an undefined codec')
            entries.append(HunkEntry(
                storage=storage,
                offset=entry_offset * self.unit_bytes if storage is HunkStorage.PARENT else entry_offset,
                length=entry_length,
                codec=code if storage is HunkStorage.COMPRESSED else 0,
                checksum=crc,
                checksum_type=ChecksumType.CRC16 if storage in (HunkStorage.COMPRESSED, HunkStorage.UNCOMPRESSED) else ChecksumType.NONE,
            ))
        if bits.overflowed or crc_hqx(raw, 0xffff) != int.from_bytes(header[10:12], 'big'):
            raise CHDError('Corrupt CHD map')
        return tuple(entries)


class _NativeHunkMap(Sequence[HunkEntry]):
    '''A version 5 hunk map decoded by frit.native.chd, whose entries are only normalized when they are first used.

       Normalizing all entries of a large map up front would take longer
       than decoding it.'''
    __slots__ = ('_types', '_lengths', '_offsets', '_crcs', '_unit_bytes', '_entries')

    def __init__(self: Self, decoded: NativeMap, unit_bytes: int) -> None:
        self._types, self._lengths, self._offsets, self._crcs = decoded
        self._unit_bytes = unit_bytes
        self._entries: list[HunkEntry | None] = [None] * len(self._types)

    def __len__(self: Self) -> int:
        return len(self._entries)

    @overload
    def __getitem__(self: Self, index: int) -> HunkEntry: ...

    @overload
    def __getitem__(self: Self, index: slice) -> tuple[HunkEntry, ...]: ...

    def __getitem__(self: Self, index: int | slice) -> HunkEntry | tuple[HunkEntry, ...]:
        if isinstance(index, slice):
            return tuple(map(self.__getitem__, range(len(self._entries))[index]))
        entry = self._entries[index]
        if entry is None:
            entry = self._entries[index] = self._entry(index)
        return entry

    def _entry(self: Self, index: int) -> HunkEntry:
        offset = self._offsets[index]
        match self._types[index]:
            case _V5Code.SELF:
                return HunkEntry(storage=HunkStorage.SELF, offset=offset)
            case _V5Code.PARENT:
                return HunkEntry(storage=HunkStorage.PARENT, offset=offset * self._unit_bytes)
            case code:
                return HunkEntry(
                    storage=HunkStorage.UNCOMPRESSED if code == _V5Code.NONE else HunkStorage.COMPRESSED, offset=offset,
                    length=self._lengths[index], codec=0 if code == _V5Code.NONE else code, checksum=self._crcs[index],
                    checksum_type=ChecksumType.CRC16,
                )


_MAP_CACHE: Final[Cache[tuple[CHDHeader, bytes], Sequence[HunkEntry]]] = Cache(maxsize=MAP_CACHE_SIZE)

HEADER_VERSIONS: Final = frozendict({
    header.VERSION: header for header in (CHDHeaderV3, CHDHeaderV4, CHDHeaderV5)
})


def read_header(file: ROBinary) -> CHDHeader:
    '''Parse the header of a CHD file, raising CHDError if it is not one.

       Recognized but unsupported versions raise NotImplementedError.'''
    with preserve_stream_position(file):
        file.seek(0)
        prefix = file.read(0x10)
        if len(prefix) < 0x10 or prefix[:8] != MAGIC:
            raise CHDError('Not a CHD file')
        length, version = struct.unpack_from('>II', prefix, 8)
        if version not in HEADER_VERSIONS:
            raise NotImplementedError(f'Unsupported CHD version: {version}')
        header_type = HEADER_VERSIONS[version]
        if length != header_type.LENGTH:
            raise CHDError('Invalid CHD header length')
        return header_type.parse(prefix + read_exact(file, length - 0x10))


def read_header_sha1(file: ROBinary) -> str | None:
    '''Return the overall SHA-1 recorded in a CHD header, preserving the stream position.

       Missing, invalid, and unsupported headers and absent or zero hashes
       return None. The map, metadata, parent, and hunks are not read.'''
    try:
        sha1 = read_header(file).sha1
    except (OSError, ValueError, NotImplementedError):
        return None

    return sha1.hex() if sha1 is not None and any(sha1) else None


def _read_metadata(file: ROBinary, offset: int) -> tuple[MetadataEntry, ...]:
    entries = []
    seen = set()
    while offset:
        if offset in seen:
            raise CHDError('CHD metadata chain contains a loop')
        seen.add(offset)
        file.seek(offset)
        tag, length, following = struct.unpack('>4sIQ', read_exact(file, 0x10))
        entries.append(MetadataEntry(tag=tag, flags=length >> 24, data=read_exact(file, length & 0xffffff)))
        offset = following
    return tuple(entries)


@dataclass(kw_only=True, frozen=True, slots=True)
class CHDTuning:
    '''Per-reader settings for CHD reads and logical hash scans.

       `hash_window_bytes` is the maximum requested scan window, rounded down
       to whole hunks and capped at four times `hunks_per_thread` hunks, with a
       minimum of one hunk. `hunks_per_thread` controls how many decode threads
       a batch of compressed hunks requests, up to four and within FRIT's
       reader thread budget. Both settings must be positive integers.'''
    hash_window_bytes: int = 32 * 1024 * 1024
    hunks_per_thread: int = 64

    def __post_init__(self: Self) -> None:
        for name, value in (('hash_window_bytes', self.hash_window_bytes), ('hunks_per_thread', self.hunks_per_thread)):
            if not isinstance(value, int) or isinstance(value, bool) or value < 1:
                raise ValueError(f'{name} must be a positive integer')


_DEFAULT_TUNING: Final = CHDTuning()


class CHDFile:
    '''Random access to the hunks, logical data, and metadata of a CHD file.

       Supply `parent` when the CHD depends on another CHD. The reader uses
       the parent to read inherited hunks and checks its header against any
       parent SHA-1 or legacy MD5 recorded in the child's header. Keep the
       streams for the child and its parent chain open while reading. Pass
       `tuning` to override the default CHDTuning for this reader.

       Hunks and logical data can be read partially, in which case codecs may
       leave redundant data that is costly to recompute zeroed, as described
       for CHDCodec.decompress_partial(). The checksums of hunks that are not
       read completely cannot be verified, and are not checked.'''
    __slots__ = (
        '_file', '_header', '_map', '_metadata', '_parent', '_codecs',
        '_cache', '_partial_cache', '_native', '_cache_hunks', '_lock', '_tuning', '__weakref__',
    )

    def __init__(
        self: Self,
        file: ROBinary,
        *,
        parent: CHDFile | None = None,
        cache_hunks: int = 16,
        tuning: CHDTuning | None = None,
    ) -> None:
        self._file = file
        self._tuning = _DEFAULT_TUNING if tuning is None else tuning
        self._lock = RLock()
        self._header = read_header(file)
        if self._header.codecs:
            check_expanded_size(max(self._header.logical_bytes, self._header.hunk_bytes))
        if self._header.has_parent:
            if parent is None:
                raise CHDError('CHD requires a parent')
            if not self._header.matches_parent(parent.header):
                raise CHDError('CHD parent does not match')
        self._parent = parent if self._header.has_parent else None
        try:
            self._codecs = tuple(map(lambda tag: get_codec(tag, self._header.hunk_bytes), self._header.codecs))
        except ValueError as exc:
            raise CHDError(str(exc)) from exc
        with preserve_stream_position(file):
            self._map = self._header.read_map(file)
            self._metadata = _read_metadata(file, self._header.meta_offset)
        self._cache_hunks = max(cache_hunks, 1)
        self._cache: Cache[int, bytes] = Cache(maxsize=self._cache_hunks)
        self._partial_cache: Cache[int, bytes] = Cache(maxsize=cache_hunks)
        self._native: NativeHunks | None = NativeHunks.open(
            file,
            hunk_bytes=self._header.hunk_bytes,
            hunk_count=len(self._map),
            parent=None if self._parent is None else self._parent._native,
            has_parent=self._parent is not None,
        )

    def without_parent(self: Self) -> CHDFile:
        '''A view of this CHD as presented by readers that open it without its parent, or this CHD if it has none.

           Reading hunks stored in the parent raises CHDMissingParentError, except for version 5 CHDs with an
           uncompressed map. That does not tell such hunks from unallocated ones, so they are read as zero bytes.'''
        if self._parent is None:
            return self

        view = CHDFile.__new__(CHDFile)
        view._file = self._file
        view._header = self._header
        view._map = self._map
        view._metadata = self._metadata
        view._parent = None
        view._codecs = self._codecs
        # The caches also hold hunks read from the parent. The native decoder is only used for hunks stored in this CHD.
        view._cache = Cache(maxsize=self._cache_hunks)
        view._partial_cache = Cache(maxsize=self._cache_hunks)
        view._native = self._native
        view._cache_hunks = self._cache_hunks
        view._lock = self._lock
        view._tuning = self._tuning

        if isinstance(self._header, CHDHeaderV5) and not self._header.codecs:
            view._map = tuple(
                HunkEntry(storage=HunkStorage.UNALLOCATED) if entry.storage is HunkStorage.PARENT else entry for entry in self._map
            )

        return view

    @property
    def header(self: Self) -> CHDHeader:
        return self._header

    @property
    def hunk_map(self: Self) -> Sequence[HunkEntry]:
        return self._map

    @property
    def codecs(self: Self) -> tuple[CHDCodec, ...]:
        return self._codecs

    @property
    def metadata(self: Self) -> tuple[MetadataEntry, ...]:
        '''All metadata entries, in file order.'''
        return self._metadata

    def find_metadata(self: Self, tag: bytes) -> Iterator[MetadataEntry]:
        '''Yield the metadata entries with the given tag, in order.'''
        return (entry for entry in self._metadata if entry.tag == tag)

    @property
    def _recorded_hash_values(self: Self) -> dict[str, bytes]:
        header = self.header
        return {name: value for name, value in (
            ('md5', header.md5), ('raw_sha1', header.raw_sha1), ('sha1', header.sha1),
        ) if value and any(value)}

    def recorded_hashes(self: Self) -> frozendict[str, ContainerHash]:
        '''Verify the nonzero whole-image hashes in this CHD header against its logical data and metadata.'''
        with self._scan_logical_hashes() as scan:
            return scan.finish()

    @contextmanager
    def _scan_logical_hashes(self: Self) -> Iterator[_LogicalHashScan]:
        '''Verify logical checksums while serving reads from sequential, complete windows.

           The scan applies to this context and reader for its lifetime.
           Reads outside the current and previous windows can still seek
           backwards without changing the checksum input order.
        '''
        scan = _LogicalHashScan(self)
        scans = dict(_LOGICAL_HASH_SCANS.get())
        scans[self] = scan
        token = _LOGICAL_HASH_SCANS.set(frozendict(scans))
        try:
            yield scan
        finally:
            _LOGICAL_HASH_SCANS.reset(token)
            scan.close()

    def read_hunk(self: Self, index: int, *, partial: bool = False) -> bytes:
        '''Return the decompressed contents of a hunk, or possibly partial contents if `partial` is set.

           References within this CHD share cached data with their source.
           A read that requires complete contents decodes and verifies the
           source if only its partial contents are cached.'''
        if not 0 <= index < len(self._map):
            raise IndexError('CHD hunk index out of range')
        return self._read_source(self._hunk_source(index), partial)

    def _read_source(self: Self, index: int, partial: bool) -> bytes:
        '''Read a resolved source, preferring verified complete contents.'''
        data = self._cache.get(index)
        if data is None and partial:
            data = self._partial_cache.get(index)
        if data is not None:
            return data
        data, complete = self._read_hunk(index, partial)
        if complete:
            self._cache[index] = data
        else:
            self._partial_cache[index] = data
        return data

    def _read_hunk(self: Self, index: int, partial: bool) -> tuple[bytes, bool]:
        '''Decode a resolved source, returning its data and whether it is complete.'''
        entry = self._map[index]
        size = self._header.hunk_bytes
        complete = True
        match entry.storage:
            case HunkStorage.COMPRESSED:
                # Data from the native decoder is always complete, and is only used if it passes the same verification as data
                # from the Python codecs, which otherwise decode the hunk and report any error in it. the native decoder has
                # already checked the CRC-16 of version 5 hunks, so only the CRC-32 of older versions is checked here.
                with self._lock:
                    native = None if self._native is None else self._native.read(index)
                if native is not None and (entry.checksum_type is ChecksumType.CRC16 or self._valid(entry, native)):
                    return native, True
                with preserve_stream_position(self._file):
                    self._file.seek(entry.offset)
                    compressed = read_exact(self._file, entry.length)
                codec = self._codecs[entry.codec]
                try:
                    data, complete = codec.decompress_partial(compressed, size) if partial else (codec.decompress(compressed, size), True)
                except ValueError as exc:
                    raise CHDError(str(exc)) from exc
            case HunkStorage.UNCOMPRESSED:
                with preserve_stream_position(self._file):
                    self._file.seek(entry.offset)
                    data = read_exact(self._file, size)
            case HunkStorage.MINI:
                data = (entry.offset.to_bytes(8, 'big') * -(-size // 8))[:size]
            case HunkStorage.PARENT:
                if self._parent is None:
                    raise CHDMissingParentError('CHD parent hunk referenced without a parent')
                parent_size = len(self._parent.hunk_map) * self._parent.header.hunk_bytes
                if entry.offset + size > parent_size:
                    raise CHDError('CHD parent hunk extends beyond the parent image')
                # Whether a partial read of the parent is complete is not known, so it is never treated as complete.
                return self._parent._read_range(entry.offset, size, partial=partial), not partial
            case HunkStorage.UNALLOCATED:
                return bytes(size), True
            case _:
                raise RuntimeError
        if not complete:
            return data, False
        if not self._valid(entry, data):
            raise CHDError(f'CHD hunk {index} failed checksum verification')
        return data, True

    @staticmethod
    def _valid(entry: HunkEntry, data: bytes) -> bool:
        '''Check the complete contents of a hunk against the checksum in its map entry, if it has one.'''
        match entry.checksum_type:
            case ChecksumType.CRC16:
                return crc_hqx(data, 0xffff) == entry.checksum
            case ChecksumType.CRC32:
                return zlib.crc32(data) == entry.checksum
            case _:
                return True

    def read_logical(self: Self, offset: int, size: int, *, partial: bool = False) -> bytes:
        '''Read up to `size` bytes of logical data starting at `offset`.

           Reads are truncated at the end of the logical data. If `partial` is
           set, hunks are read as for read_hunk() with `partial` set.'''
        size = max(0, min(size, self._header.logical_bytes - offset))
        scan = _LOGICAL_HASH_SCANS.get().get(self)
        if scan is not None and scan.has_checksums and offset >= 0 and size:
            return scan.read(offset, size)
        return self._read_range(offset, size, partial=partial)

    def _read_range(self: Self, offset: int, size: int, *, partial: bool) -> bytes:
        '''Read a range within the allocated hunks, including final-hunk padding.'''
        hunk_bytes = self._header.hunk_bytes
        last = (offset + size - 1) // hunk_bytes
        sources, decoded = self._read_native(offset // hunk_bytes, last, partial=partial) if size else ({}, {})
        chunks = []
        while size:
            hunk, start = divmod(offset, hunk_bytes)
            source = sources.get(hunk)
            if source is None:
                data = self.read_hunk(hunk, partial=partial)
            else:
                result = decoded[source]
                data = self._read_source(source, partial) if result is None else result[0]
            chunk = data[start:start + size]
            chunks.append(chunk)
            offset += len(chunk)
            size -= len(chunk)
        # Cache each complete source once, ordered by its last use. Defer this until the range
        # has been read so that publishing batched results cannot evict hunks still needed by the current read.
        recent = {}
        for source in reversed(sources.values()):
            result = decoded[source]
            if result is not None and result[1]:
                recent[source] = result[0]
                if len(recent) == self._cache_hunks:
                    break
        for source in reversed(recent):
            self._cache[source] = recent[source]
        return b''.join(chunks)

    def _read_native(self: Self, first: int, last: int, *, partial: bool) -> tuple[dict[int, int], dict[int, tuple[bytes, bool] | None]]:
        '''Batch-read uncached stored sources, leaving other hunks to read_hunk().'''
        native = self._native
        if native is None:
            return {}, {}
        sources: dict[int, int] = {}
        decoded: dict[int, tuple[bytes, bool] | None] = {}
        missing = []
        for index in range(first, last + 1):
            source = self._stored_source(index)
            if source is None:
                continue
            sources[index] = source
            if source in decoded:
                continue
            data = self._cache.get(source)
            if data is not None:
                decoded[source] = data, True
            elif partial and (data := self._partial_cache.get(source)) is not None:
                decoded[source] = data, False
            else:
                decoded[source] = None
                missing.append(source)

        indices = sorted(missing)
        if len(indices) < 2:
            return sources, decoded
        entries = [self._map[index] for index in indices]
        # Only compressed hunks need parallel decoding after the stored bytes have been read.
        compressed = sum(entry.storage is HunkStorage.COMPRESSED for entry in entries)
        threads = max(1, min(_MAX_DECODE_THREADS, -(-compressed // self._tuning.hunks_per_thread)))
        with self._lock, reserve_threads(threads - 1) as reserved:
            results = native.read_many(indices, reserved.count + 1)
        # As in _read_hunk(), the native decoder has already checked the CRC-16 of version 5 hunks.
        for index, entry, data in zip(indices, entries, results, strict=True):
            if data is not None and (entry.checksum_type is ChecksumType.CRC16 or self._valid(entry, data)):
                decoded[index] = data, True
        return sources, decoded

    def _stored_source(self: Self, index: int) -> int | None:
        '''Return the stored source of a hunk, following references within this CHD.

           Other storage types and invalid references are left to read_hunk().
        '''
        try:
            source = self._hunk_source(index)
        except ValueError:
            return None
        return source if self._map[source].storage in (HunkStorage.COMPRESSED, HunkStorage.UNCOMPRESSED) else None

    def _hunk_source(self: Self, index: int) -> int:
        '''Resolve a chain of SELF entries to its source within this CHD.'''
        hunk_map = self._map
        entry = hunk_map[index]
        if entry.storage is not HunkStorage.SELF:
            return index
        visited = {index}
        while True:
            index = entry.offset
            if index in visited or not 0 <= index < len(hunk_map):
                raise CHDError('Invalid CHD self reference')
            entry = hunk_map[index]
            if entry.storage is not HunkStorage.SELF:
                return index
            visited.add(index)

    @property
    def logical_bytes(self: Self) -> int:
        return self._header.logical_bytes


class _LogicalHashScan:
    '''A sequential stream of full hunks shared by logical reads and header checksum verification.'''

    __slots__ = (
        '_chd', '_stored', '_sha1', '_md5', '_window_size', '_current', '_previous', '_offset',
        '_executor', '_future', '_reservation',
    )

    def __init__(self: Self, chd: CHDFile) -> None:
        self._chd = chd
        header = chd.header
        self._stored = chd._recorded_hash_values
        self._sha1 = hashlib.sha1(usedforsecurity=False)
        self._md5 = hashlib.md5(usedforsecurity=False) if 'md5' in self._stored else None
        tuning = chd._tuning
        hunks = max(1, min(tuning.hunks_per_thread * _MAX_DECODE_THREADS, tuning.hash_window_bytes // header.hunk_bytes))
        self._window_size = hunks * header.hunk_bytes
        self._current = self._previous = b''
        self._offset = 0
        self._executor: ThreadPoolExecutor | None = None
        self._future: Future[bytes] | None = None
        self._reservation: ThreadReservation | None = None

    @property
    def has_checksums(self: Self) -> bool:
        return bool(self._stored)

    def close(self: Self) -> None:
        try:
            if self._executor is not None:
                self._executor.shutdown(cancel_futures=True)
        finally:
            if self._reservation is not None:
                self._reservation.release()

    def _load(self: Self, offset: int) -> bytes:
        size = min(self._window_size, self._chd.logical_bytes - offset)
        # Use the direct range reader so a worker cannot reenter a scan through an inherited context.
        return self._chd._read_range(offset, size, partial=False)

    def _advance(self: Self) -> None:
        if self._future is None:
            self._current = self._load(self._offset)
        else:
            self._current = self._future.result()
            self._future = None
        self._offset += len(self._current)
        if self._offset < self._chd.logical_bytes:
            if self._reservation is None and self._chd._native is not None:
                self._reservation = reserve_threads(1)
                if self._reservation.count:
                    self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='frit-chd-window')
            if self._executor is not None:
                # The context lets errors that occur when reading be noted.
                self._future = self._executor.submit(copy_context().run, self._load, self._offset)
        self._sha1.update(self._current)
        if self._md5 is not None:
            self._md5.update(self._current)

    def read(self: Self, offset: int, size: int) -> bytes:
        end = offset + size
        start = self._offset - len(self._current)
        previous_start = start - len(self._previous)
        chunks = []
        if offset < previous_start:
            # A nonsequential view can reread earlier data without hashing it again.
            count = min(end, previous_start) - offset
            chunks.append(self._chd._read_range(offset, count, partial=False))
            offset += count
        if offset < min(end, start):
            chunks.append(self._previous[offset - previous_start:min(end, start) - previous_start])
            offset = min(end, start)
        while offset < end:
            if offset >= self._offset:
                self._previous = self._current
                self._advance()
                start = self._offset - len(self._current)
            else:
                chunks.append(self._current[offset - start:end - start])
                offset = min(end, self._offset)
        return b''.join(chunks)

    def finish(self: Self) -> frozendict[str, ContainerHash]:
        '''Hash any remaining padding or track data and check the stored values.'''
        if not self._stored:
            return frozendict()
        while self._offset < self._chd.logical_bytes:
            self._advance()
        raw = self._sha1.digest()
        actual = {
            'md5': None if self._md5 is None else self._md5.digest(),
            'raw_sha1': raw,
            'sha1': raw if self._chd.header.version < 4 else _overall_sha1(raw, self._chd.metadata),
        }
        return frozendict({
            name: ContainerHash(type='md5' if name == 'md5' else 'sha1', value=value.hex(), valid=value == actual[name])
            for name, value in self._stored.items()
        })


class CHDLogicalFile(ROFileBase):
    '''Read-only file view of the logical data of a CHDFile.

       Closing the view does not close the underlying stream. Each view has its own seek
       position and is intended for use by one thread at a time.'''
    __slots__ = ('_chd', '_position', '_closed', '_name')

    def __init__(self: Self, chd: CHDFile, *, name: str = 'CHD') -> None:
        self._chd = chd
        self._position = 0
        self._closed = False
        self._name = name

    def _check(self: Self) -> None:
        if self._closed:
            raise ValueError('I/O operation on closed file')

    def read(self: Self, size: int = -1) -> bytes:
        self._check()
        if size < 0:
            size = max(0, self._chd.logical_bytes - self._position)
        data = self._chd.read_logical(self._position, size)
        self._position += len(data)
        return data

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        self._check()
        match whence:
            case 0:
                position = offset
            case 1:
                position = self._position + offset
            case 2:
                position = self._chd.logical_bytes + offset
            case _:
                raise ValueError('Invalid seek origin')
        if position < 0:
            raise ValueError('Negative seek position')
        self._position = position
        return position

    def tell(self: Self) -> int:
        self._check()
        return self._position

    def close(self: Self) -> None:
        self._closed = True

    @property
    def closed(self: Self) -> bool:
        return self._closed

    @property
    def name(self: Self) -> str:
        return self._name

    @property
    def chd(self: Self) -> CHDFile:
        return self._chd


def _serialize_metadata(entries: Sequence[MetadataEntry], start: int) -> bytes:
    '''Serialize metadata entries as a linked chain starting at file offset `start`.'''
    result = bytearray()
    for index, entry in enumerate(entries):
        following = 0 if index == len(entries) - 1 else start + len(result) + 0x10 + len(entry.data)
        result += struct.pack('>4sIQ', entry.tag, (entry.flags << 24) | (len(entry.data) & 0xffffff), following) + entry.data
    return bytes(result)


def _overall_sha1(raw_sha1: bytes, metadata: Sequence[MetadataEntry]) -> bytes:
    '''Compute the combined raw+metadata SHA-1 stored in a CHD header.'''
    items = [
        (entry.tag, hashlib.sha1(entry.data, usedforsecurity=False).digest())
        for entry in metadata
        if entry.flags & 1
    ]
    items.sort(key=lambda item: item)
    digest = hashlib.sha1(raw_sha1, usedforsecurity=False)
    for tag, meta_sha1 in items:
        digest.update(tag)
        digest.update(meta_sha1)
    return digest.digest()


def _compress_hunk(data: bytes, codecs: tuple[CHDCodec, ...]) -> tuple[int, bytes, int]:
    '''Compress `data` with each codec in `codecs`, returning `(code, payload, crc16)`.'''
    crc = crc_hqx(data, 0xffff)
    best_code = _V5Code.NONE
    best_data = data
    for index, codec in enumerate(codecs):
        try:
            compressed = codec.compress(data)
        except ValueError:
            continue
        if len(compressed) < len(best_data):
            best_code = _V5Code(index)
            best_data = compressed
    return best_code, best_data, crc


def _rle_encode_v5_codes(codes: Sequence[int]) -> list[int]:
    '''Run-length encode a sequence of `_V5Code` values into Huffman symbols.'''
    symbols: list[int] = []
    index = 0
    total = len(codes)
    while index < total:
        code = codes[index]
        symbols.append(code)
        index += 1
        run = 0
        while index + run < total and codes[index + run] == code and run < 274:
            run += 1
        if run >= 3:
            if run < 19:
                symbols.extend((_V5Code.RLE_SMALL, run - 3))
            else:
                rem = run - 19
                symbols.extend((_V5Code.RLE_LARGE, rem >> 4, rem & 0xf))
            index += run
    return symbols


def _encode_map_v5(
    entries: Sequence[tuple[int, int, int, int]],
    first_offset: int,
) -> bytes:
    '''Encode a compressed version 5 hunk map from `(code, length, offset_or_target, crc)` tuples.'''
    hunk_count = len(entries)
    map_codes: list[int] = []
    extra: list[tuple[int, int, int, int]] = []
    raw = bytearray()
    last_self = 0
    length_bits = 1
    self_bits = 1
    for code, length, target, crc in entries:
        if code == _V5Code.SELF:
            if target == last_self:
                map_code = _V5Code.SELF_0
            elif target == last_self + 1:
                map_code = _V5Code.SELF_1
            else:
                map_code = _V5Code.SELF
                self_bits = max(self_bits, target.bit_length())
            map_codes.append(map_code)
            last_self = target
            extra.append((map_code, 0, target, 0))
            raw += bytes((_V5Code.SELF,)) + bytes(3) + target.to_bytes(6, 'big') + bytes(2)
        else:
            map_codes.append(code)
            if code != _V5Code.NONE:
                length_bits = max(length_bits, length.bit_length())
            extra.append((code, length, target, crc))
            raw += bytes((code,)) + length.to_bytes(3, 'big') + target.to_bytes(6, 'big') + crc.to_bytes(2, 'big')

    symbols = _rle_encode_v5_codes(map_codes) if hunk_count else []
    freqs = [0] * 16
    for sym in symbols:
        freqs[sym] += 1
    encoder = HuffmanEncoder(freqs, 8)
    bits = BitWriter()
    encoder.export_tree_rle(bits)
    for sym in symbols:
        encoder.encode(bits, sym)
    for code, length, target, crc in extra:
        if code == _V5Code.SELF:
            bits.write(target, self_bits)
        elif code in (_V5Code.SELF_0, _V5Code.SELF_1):
            continue
        elif code == _V5Code.NONE:
            bits.write(crc, 16)
        else:
            bits.write(length, length_bits)
            bits.write(crc, 16)

    map_data = bits.tobytes()
    map_crc = crc_hqx(raw, 0xffff)
    header = struct.pack('>I', len(map_data)) + first_offset.to_bytes(6, 'big') + struct.pack(
        '>HBBBB', map_crc, length_bits, self_bits, 0, 0,
    )
    return header + map_data


def write_chd(
    output: BinaryIO,
    data: ROBinary,
    *,
    logical_bytes: int,
    hunk_bytes: int,
    unit_bytes: int,
    codecs: Sequence[str] = (),
    metadata: Sequence[MetadataEntry] = (),
) -> None:
    '''Write a version 5 CHD file to `output` from `data`.

       `output` must be a seekable binary stream opened for writing.
       `codecs` selects up to four compression codec tags (empty for
       uncompressed). `hunk_bytes` must be a positive multiple of
       `unit_bytes`. frit.native.chd writes the file when it is installed,
       with the same data, metadata, and SHA-1 hashes as the Python
       writer, but not necessarily the same layout.'''
    if logical_bytes <= 0:
        raise ValueError('CHD logical size must be positive')
    if hunk_bytes <= 0 or unit_bytes <= 0 or hunk_bytes % unit_bytes:
        raise ValueError('Invalid CHD hunk or unit size')
    if len(codecs) > 4:
        raise ValueError('CHD v5 supports at most four codecs')

    if 'avhu' in codecs:
        raise NotImplementedError('A/V Huffman encoding is not supported')

    codec_objs = tuple(get_codec(tag, hunk_bytes) for tag in codecs)
    if native_write_chd(
        output, data, logical_bytes=logical_bytes, hunk_bytes=hunk_bytes, unit_bytes=unit_bytes, codecs=codecs, metadata=metadata,
    ):
        return
    hunk_count = -(-logical_bytes // hunk_bytes)
    raw_hash = hashlib.sha1(usedforsecurity=False)
    data.seek(0)

    if not codec_objs:
        # Uncompressed v5 CHD: 124-byte header + 4-byte-per-hunk map, then data blocks, then metadata.
        map_offset = CHDHeaderV5.LENGTH
        data_start_block = -(-(map_offset + 4 * hunk_count) // hunk_bytes)
        output.seek(data_start_block * hunk_bytes)
        next_block = data_start_block
        blocks: list[int] = []
        remaining = logical_bytes
        for _ in range(hunk_count):
            to_read = min(hunk_bytes, remaining)
            chunk = read_exact(data, to_read)
            raw_hash.update(chunk)
            remaining -= to_read
            if len(chunk) < hunk_bytes:
                chunk += bytes(hunk_bytes - len(chunk))
            if any(chunk):
                output.write(chunk)
                blocks.append(next_block)
                next_block += 1
            else:
                blocks.append(0)
        meta_offset = next_block * hunk_bytes if metadata else 0
        if metadata:
            output.seek(meta_offset)
            output.write(_serialize_metadata(metadata, meta_offset))
        output.seek(map_offset)
        output.write(b''.join(struct.pack('>I', block) for block in blocks))
    else:
        meta_offset = CHDHeaderV5.LENGTH if metadata else 0
        meta_bytes = _serialize_metadata(metadata, meta_offset) if metadata else b''
        first_offset = CHDHeaderV5.LENGTH + len(meta_bytes)
        output.seek(CHDHeaderV5.LENGTH)
        if meta_bytes:
            output.write(meta_bytes)

        current_offset = first_offset
        seen: dict[bytes, int] = {}
        entries: list[tuple[int, int, int, int]] = []
        remaining = logical_bytes
        reservation = reserve_threads(hunk_count - 1)
        workers = reservation.count
        batch_size = workers + 1

        with reservation, (ThreadPoolExecutor(max_workers=workers) if workers > 0 else nullcontext()) as executor:
            hunk_index = 0
            while hunk_index < hunk_count:
                batch_count = min(batch_size, hunk_count - hunk_index)
                to_compress: list[bytes] = []
                batch_slots: list[tuple[int, int] | None] = []
                for offset_in_batch in range(batch_count):
                    to_read = min(hunk_bytes, remaining)
                    chunk = read_exact(data, to_read)
                    raw_hash.update(chunk)
                    remaining -= to_read
                    if len(chunk) < hunk_bytes:
                        chunk += bytes(hunk_bytes - len(chunk))
                    digest = hashlib.sha1(chunk, usedforsecurity=False).digest()
                    target = seen.get(digest)
                    if target is not None:
                        batch_slots.append((_V5Code.SELF, target))
                    else:
                        idx = hunk_index + offset_in_batch
                        seen[digest] = idx
                        batch_slots.append(None)
                        to_compress.append(chunk)

                if to_compress:
                    if executor is not None and len(to_compress) > 1:
                        futures = [executor.submit(_compress_hunk, c, codec_objs) for c in to_compress[1:]]
                        first = _compress_hunk(to_compress[0], codec_objs)
                        results = [first, *(f.result() for f in futures)]
                    else:
                        results = [_compress_hunk(c, codec_objs) for c in to_compress]
                    compressed_iter = iter(results)
                else:
                    compressed_iter = iter(())

                for slot in batch_slots:
                    if slot is not None:
                        entries.append((_V5Code.SELF, 0, slot[1], 0))
                    else:
                        code, payload, crc = next(compressed_iter)
                        output.write(payload)
                        entries.append((code, len(payload), current_offset, crc))
                        current_offset += len(payload)
                hunk_index += batch_count

        map_offset = current_offset
        output.write(_encode_map_v5(entries, first_offset))

    raw_sha1 = raw_hash.digest()
    sha1 = _overall_sha1(raw_sha1, metadata)
    tags = [tag.encode('latin-1') for tag in codecs] + [bytes(4)] * (4 - len(codecs))
    header = struct.pack(
        '>8sII4s4s4s4sQQQII20s20s20s',
        MAGIC, CHDHeaderV5.LENGTH, 5, *tags, logical_bytes, map_offset, meta_offset,
        hunk_bytes, unit_bytes, raw_sha1, sha1, bytes(20),
    )
    output.seek(0)
    output.write(header)
