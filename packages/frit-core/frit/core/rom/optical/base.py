# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Classes and image loaders for optical-media ROMs.

   An optical-media ROM is one that was dumped from or created to replicate
   physical media such as a CD-ROM, GD-ROM, DVD-ROM, or BD-ROM.

   The image loaders locate and open tracks in BIN/CUE, cdrdao TOC, CHD, CloneCD (CCD/IMG), CDI, GDI, ISO, MDS/MDF, and NRG images.
   Checking that the tracks have the structure a particular platform needs is left to the ROM format using them.'''

from abc import abstractmethod
from collections.abc import Collection, Iterator, Mapping
from dataclasses import dataclass
from enum import StrEnum, unique
from typing import TYPE_CHECKING, Any, ClassVar, Final, Self
lazy import zlib

lazy from pathlib import Path

from .cue import CUESheet, CUETrack, CUETrackType, _iter_sector_data
from ..base import ROM, CanonicalData, CanonicalFile, ROMConverter, ROMFile, ROMPart, ROMView, ROMViewRole, ViewDerivation, _ROMMeta
from ..hash import DeferredHash, FullHash
lazy from .ccd import CCDImage
lazy from .cdi import read_cdi
lazy from .chd.cd import CHDCD
lazy from .chd.content import open_chd_file
lazy from .chd.file import CHDMissingParentError
lazy from .gdi import GDISheet
lazy from .mds import MDS_SIGNATURE, InterleavedTrack, MDSDescriptor
lazy from .nrg import read_nrg
lazy from .subchannel import SUBCHANNEL_SIZE, channel_subchannel, parse_sbi, synthesize_subchannel, track_sectors
lazy from .toc import TOCSheet
lazy from ...file import file_source, open_file, retain_loaded_resources
lazy from ...file.node import join_sibling
lazy from ...types.exceptions import FRITException
lazy from ...util import file_size, preserve_stream_position, stream_lock

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from contextlib import AbstractContextManager
    from threading import RLock

    from .chd.file import CHDFile, CHDTuning
    from ...file import FileObjectInfo
    from ...types.file import ROBinary
    from ...types.info import InfoDict

CD_USER_DATA_SIZE: Final = 0x800

# Text descriptors larger than this are not parsed while detecting formats, so that large unrelated files are not read in full.
MAX_CUE_SIZE: Final = 0x1_0000
CHD_MAGIC: Final = b'MComprHD'
ISO_SECTOR_SIZE: Final = 0x800

# Offset of the 2048 bytes of user data within each sector of a CD track, by track type. Raw Mode 1 sectors have a
# 16-byte sync pattern and header, raw Mode 2 (CD-ROM XA) and CD-i sectors add an 8-byte subheader after that, and
# 2336-byte sectors are raw sectors with the sync pattern and header removed (ECMA-130 section 14, and the System
# Description CD-ROM XA).
_USER_DATA_OFFSETS: Final = frozendict({
    CUETrackType.MODE1_2048: 0,
    CUETrackType.MODE1_2352: 0x10,
    CUETrackType.MODE2_2048: 0,
    CUETrackType.MODE2_2336: 0x8,
    CUETrackType.MODE2_2352: 0x18,
    CUETrackType.CDI_2336: 0x8,
    CUETrackType.CDI_2352: 0x18,
})

# Disc numbers RetroArch's `cue_find_disc_number()` assigns to each letter after a `(Disc ` marker in a file name.
_LIBRETRO_DISC_LETTERS: Final = frozendict({letter: index + 1 for index, letter in enumerate(b'ABCDEFGHI')})
_LIBRETRO_DISC_MARKERS: Final = (b'(Disc ', b'(disc ', b'(Disk ', b'(disk ')


@unique
class OpticalMedia(StrEnum):
    '''Enumeration of known optical media types.

       Values are user-facing descriptions of the associated media types.'''
    CD = 'CD-ROM'
    DVD_5 = 'DVD-ROM (Single Layer)'
    DVD_9 = 'DVD-ROM (Dual Layer)'
    DVD_10 = 'DVD-ROM (Double Sided, Two Total Layers)'
    DVD_14 = 'DVD-ROM (Double Sided, Three Total Layers)'
    DVD_18 = 'DVD-ROM (Double Sided, Four Total Layers)'
    UMD_SL = 'Universal Media Disc (Single Layer)'
    UMD_DL = 'Universal Media Disc (Dual Layer)'
    BD_SL = 'BD-ROM (Single Layer)'
    BD_DL = 'BD-ROM (Dual Layer)'
    SACD_HYBRID = 'Super Audio CD (Hybrid)'
    GD_ROM = 'GD-ROM'
    LASERDISC = 'LaserDisc'
    GCGD = 'Nintendo GameCube Game Disc'
    WOD_SL = 'Nintendo Wii Optical Disc (Single Layer)'
    WOD_DL = 'Nintendo Wii Optical Disc (Dual Layer)'
    WUOD = 'Nintendo Wii U Optical Disc'
    XGD = 'Microsoft Xbox Game Disc'


@dataclass(kw_only=True, frozen=True, slots=True)
class _OpticalFormatInfo:
    '''Dataclass describing parameters of a recognized optical media format.'''
    max_size: int
    sector_size: int


#: Byte capacities and sector sizes of sector-based optical media.
OPTICAL_MEDIA_TYPES: Final = frozendict({
    OpticalMedia.CD: _OpticalFormatInfo(
        max_size=847_000_000,
        sector_size=2352,
    ),
    OpticalMedia.DVD_5: _OpticalFormatInfo(
        max_size=4_699_979_776,
        sector_size=2048,
    ),
    OpticalMedia.DVD_9: _OpticalFormatInfo(
        max_size=8_511_160_320,
        sector_size=2048,
    ),
    OpticalMedia.DVD_10: _OpticalFormatInfo(
        max_size=9_414_639_616,
        sector_size=2048,
    ),
    OpticalMedia.DVD_14: _OpticalFormatInfo(
        max_size=13_300_000_000,
        sector_size=2048,
    ),
    OpticalMedia.DVD_18: _OpticalFormatInfo(
        max_size=17_087_332_352,
        sector_size=2048,
    ),
    OpticalMedia.UMD_SL: _OpticalFormatInfo(
        max_size=943_718_400,
        sector_size=2048,
    ),
    OpticalMedia.UMD_DL: _OpticalFormatInfo(
        max_size=1_932_735_283,
        sector_size=2048,
    ),
    OpticalMedia.BD_SL: _OpticalFormatInfo(
        max_size=25_025_314_816,
        sector_size=2048,
    ),
    OpticalMedia.BD_DL: _OpticalFormatInfo(
        max_size=50_050_629_632,
        sector_size=2048,
    ),
    OpticalMedia.SACD_HYBRID: _OpticalFormatInfo(
        max_size=4_699_979_776,
        sector_size=2048,
    ),
    OpticalMedia.GD_ROM: _OpticalFormatInfo(
        max_size=1_068_544_000,
        sector_size=2352,
    ),
    OpticalMedia.GCGD: _OpticalFormatInfo(
        max_size=1_459_978_240,
        sector_size=2048,
    ),
    OpticalMedia.WOD_SL: _OpticalFormatInfo(
        max_size=4_699_979_776,
        sector_size=2048,
    ),
    OpticalMedia.WOD_DL: _OpticalFormatInfo(
        max_size=8_511_160_320,
        sector_size=2048,
    ),
    OpticalMedia.WUOD: _OpticalFormatInfo(
        max_size=50_050_629_632,
        sector_size=2048,
    ),
    OpticalMedia.XGD: _OpticalFormatInfo(
        max_size=8_511_160_320,
        sector_size=2048,
    ),
})


class CDUserData(ROMPart):
    '''Read-only view of the 2048 bytes of user data in each sector of a CD data track.

       User data is located using the track type, as described for `_USER_DATA_OFFSETS`. Cooked 2048-byte tracks
       are passed through unchanged. Mode 2 Form 2 sectors are read as though they were Form 1 sectors, so only the
       first 2048 bytes of their 2324 bytes of user data are exposed, which is how CD-ROM XA filesystem structures
       and executables are read by most software. A trailing partial sector is ignored.

       Seeking past the end is allowed, and reads there return no data. Seeking to a negative position raises
       ValueError. Tracks without 2048-byte user data, such as audio tracks, raise ValueError.

       The track is positioned and read while holding its frit.core.util.stream_lock(), as for the views of shared
       streams described there. __weakref__ is included in __slots__ so that views can be passed to stream_lock().'''
    __slots__ = (
        '__lock',
        '__name',
        '__offset',
        '__position',
        '__sector_size',
        '__size',
        '__track',
        '__weakref__',
    )

    def __init__(self: Self, track: CUETrack, /, *, name: str | None = None) -> None:
        if track.track_type not in _USER_DATA_OFFSETS:
            raise ValueError(f'{track.track_type} tracks do not contain 2048-byte user data')

        self.__track = track
        self.__lock = stream_lock(track)
        self.__name = track.name if name is None else name
        self.__offset = _USER_DATA_OFFSETS[track.track_type]
        self.__sector_size = track.sector_size
        self.__size = track.size // self.__sector_size * CD_USER_DATA_SIZE
        self.__position = 0

    def read(self: Self, size: int = -1) -> bytes:
        remaining = max(0, self.__size - self.__position)
        count = remaining if size < 0 else min(size, remaining)

        if self.__sector_size == CD_USER_DATA_SIZE:
            with self.__lock:
                self.__track.seek(self.__position)
                ret = self.__track.read(count)
            self.__position += len(ret)
            return ret

        chunks = []

        for chunk, length in _iter_sector_data(
            self.__track, self.__lock, start=0, stride=self.__sector_size, offset=self.__offset, size=CD_USER_DATA_SIZE,
            position=self.__position, count=count,
        ):
            chunks.append(chunk)
            self.__position += length

        return b''.join(chunks)

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        match whence:
            case 0:
                position = offset
            case 1:
                position = self.__position + offset
            case 2:
                position = self.__size + offset
            case _:
                raise ValueError('Invalid seek origin')

        if position < 0:
            raise ValueError('Negative seek position')

        self.__position = position
        return position

    def tell(self: Self) -> int:
        return self.__position

    @property
    def size(self: Self) -> int:
        return self.__size

    @property
    def name(self: Self) -> str:
        return self.__name


class LBAUserData(ROMPart):
    '''Read-only view of the user data of the data tracks of a disc, each placed at its logical block address.

       `tracks` holds pairs of the logical block address (LBA) of a track and its user data, in order of
       increasing address. The user data of each track starts at 2048 times its LBA within the view, so that
       positions within the view are the positions filesystems recorded on the disc refer to. The parts of the disc
       not covered by the tracks, such as audio tracks and the gaps between tracks, read as zero bytes. The view
       ends at the end of the last track.

       Seeking past the end is allowed, and reads there return no data. Seeking to a negative position raises
       ValueError, as do tracks that overlap or are not in order.

       Each track is positioned and read while holding its frit.core.util.stream_lock(). __weakref__ is included in
       __slots__ so that views can be passed to stream_lock(), such as by filesystems read from them.'''
    __slots__ = (
        '__name',
        '__position',
        '__size',
        '__tracks',
        '__weakref__',
    )

    def __init__(self: Self, tracks: Sequence[tuple[int, CDUserData]], /, *, name: str) -> None:
        self.__tracks = tuple((lba * CD_USER_DATA_SIZE, data, stream_lock(data)) for lba, data in tracks)
        self.__name = name
        self.__position = 0
        self.__size = 0

        for start, data, _ in self.__tracks:
            if start < self.__size:
                raise ValueError('Tracks overlap or are not in order')

            self.__size = start + data.size

    def read(self: Self, size: int = -1) -> bytes:
        remaining = max(0, self.__size - self.__position)
        count = remaining if size < 0 else min(size, remaining)
        end = self.__position + count
        chunks = []

        for start, data, lock in self.__tracks:
            if self.__position >= end:
                break

            if start + data.size <= self.__position:
                continue

            if start > self.__position:
                gap = min(end, start) - self.__position
                chunks.append(bytes(gap))
                self.__position += gap

            if self.__position < end:
                with lock:
                    data.seek(self.__position - start)
                    chunk = data.read(end - self.__position)
                chunks.append(chunk)
                self.__position += len(chunk)

        return b''.join(chunks)

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        match whence:
            case 0:
                position = offset
            case 1:
                position = self.__position + offset
            case 2:
                position = self.__size + offset
            case _:
                raise ValueError('Invalid seek origin')

        if position < 0:
            raise ValueError('Negative seek position')

        self.__position = position
        return position

    def tell(self: Self) -> int:
        return self.__position

    @property
    def size(self: Self) -> int:
        return self.__size

    @property
    def name(self: Self) -> str:
        return self.__name


class ConcatenatedROMPart(ROMPart):
    '''Read-only view of several binary streams placed one after another.

       The size of each stream is determined once, when the view is created, by seeking to its end. The positions
       of the streams are not preserved. Seeking past the end is allowed, and reads there return no data. Seeking to
       a negative position raises ValueError. A stream that ends early while being read raises ValueError.

       Each stream is positioned and read while holding its frit.core.util.stream_lock(). __weakref__ is included in
       __slots__ so that views can be passed to stream_lock(), such as by filesystems read from them.'''
    __slots__ = (
        '__locks',
        '__name',
        '__position',
        '__sizes',
        '__streams',
        '__weakref__',
    )

    def __init__(self: Self, streams: Sequence[ROBinary], /, *, name: str) -> None:
        self.__streams = tuple(streams)
        self.__locks = tuple(map(stream_lock, self.__streams))
        self.__sizes = tuple(self.__size_of(stream, lock) for stream, lock in zip(self.__streams, self.__locks, strict=True))
        self.__name = name
        self.__position = 0

    @staticmethod
    def __size_of(stream: ROBinary, lock: RLock) -> int:
        with lock:
            return stream.seek(0, 2)

    @property
    def _stream_sizes(self: Self) -> tuple[int, ...]:
        return self.__sizes

    @property
    def streams(self: Self) -> tuple[ROBinary, ...]:
        '''The streams this view places one after another, in order.'''
        return self.__streams

    def read(self: Self, size: int = -1) -> bytes:
        remaining = max(0, self.size - self.__position)
        count = remaining if size < 0 else min(size, remaining)
        offset = self.__position
        chunks = []

        for stream, length, lock in zip(self.__streams, self.__sizes, self.__locks, strict=True):
            if not count:
                break

            if offset >= length:
                offset -= length
                continue

            with lock:
                stream.seek(offset)

                while count and offset < length:
                    data = stream.read(min(count, length - offset))

                    if not data:
                        raise ValueError('Truncated stream data')

                    chunks.append(data)
                    offset += len(data)
                    count -= len(data)
                    self.__position += len(data)

            offset = 0

        return b''.join(chunks)

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        match whence:
            case 0:
                position = offset
            case 1:
                position = self.__position + offset
            case 2:
                position = self.size + offset
            case _:
                raise ValueError('Invalid seek origin')

        if position < 0:
            raise ValueError('Negative seek position')

        self.__position = position
        return position

    def tell(self: Self) -> int:
        return self.__position

    @property
    def size(self: Self) -> int:
        return sum(self.__sizes)

    @property
    def name(self: Self) -> str:
        return self.__name


def libretro_disc_suffix(name: str) -> str:
    '''The multi-disc suffix RetroArch appends to a disc serial number based on the name of the file it was read from.

       This replicates `cue_append_multi_disc_suffix()` from RetroArch\'s `tasks/task_database_cue.c`. The first
       of the markers `(Disc `, `(disc `, `(Disk `, and `(disk ` found in the name, checked in that order, selects
       the character following it. The letters A through I, in either case, give the disc numbers 1 through 9.
       Any other character gives its character code minus that of `0`, so `2` gives 2, but `J` gives 26. A
       disc number of at least 1 produces a suffix of a hyphen followed by one less than the disc number. Names
       are compared as UTF-8, and bytes outside the ASCII range give no suffix, as RetroArch uses signed
       characters for this calculation on the platforms it is normally built for.'''
    data = name.encode('utf-8', 'surrogateescape')

    for marker in _LIBRETRO_DISC_MARKERS:
        index = data.find(marker)

        if index >= 0:
            break
    else:
        return ''

    position = index + len(marker)
    character = data[position] if position < len(data) else 0
    upper = character & ~0x20 if 0x61 <= character <= 0x7a else character
    number = _LIBRETRO_DISC_LETTERS.get(upper, character - 0x30 if character < 0x80 else 0)

    return f'-{number - 1}' if number >= 1 else ''


def _same_data(part: ROMPart, other: ROMPart | None) -> bool:
    '''Whether `other` is known to present exactly the data of `part`.

       This is the case when they are the same object, or when `other` is a ConcatenatedROMPart of a single stream
       that is either `part` or the stream `part`, a CUETrack or ROMFile, is a region of, with the region covering
       all of it.'''
    if part is other:
        return True

    if not isinstance(other, ConcatenatedROMPart) or len(other.streams) != 1:
        return False

    (stream,) = other.streams

    if isinstance(part, ROMFile):
        return part._presents(stream)

    return stream is part or (isinstance(part, CUETrack) and part.file is stream and part.start == 0 and part.size == other.size)


class _DiscHashPart(ConcatenatedROMPart):
    '''The whole disc, assembled from named hash components in disc order.'''

    __slots__ = ('components',)

    def __init__(self: Self, components: tuple[tuple[str, ROBinary], ...], /) -> None:
        super().__init__(tuple(stream for _, stream in components), name='Disc image')
        self.components = tuple(
            (name, stream, size)
            for (name, stream), size in zip(components, self._stream_sizes, strict=True)
        )


class LibRetroSerial(
    DeferredHash,
    name='Disc serial number, or CRC32 of the primary data track',
):
    '''Deferred hash for the libretro playlist ID of an optical-media ROM.

       RetroArch identifies disc images by their serial number when it can detect one, recording the ID as
       `<serial><disc suffix>|serial`, where the disc suffix is as described for libretro_disc_suffix(). When no
       serial number is detected, it falls back to the CRC32 of the primary data track, recorded as `<CRC32>|crc`
       with the CRC32 written as 8 uppercase hexadecimal digits.

       The serial number, the name the disc suffix is derived from, and the primary data track are obtained from
       the `_libretro_serial`, `_libretro_source`, and `_libretro_crc_data` properties of the OpticalROM. If no
       serial number is detected and no primary data track is available, or part of it is in the parent of a CHD image,
       which RetroArch does not open, the value is `Not Supported`.'''
    __slots__ = (
        '__value',
    )

    def __init__(self: Self) -> None:
        self.__value = ''

    def update(self: Self, rom: ROM) -> None:
        if not isinstance(rom, OpticalROM):
            raise TypeError('LibRetroSerial can only hash optical-media ROMs')

        serial = rom._libretro_serial

        if serial is not None:
            self.__value = f'{serial}{libretro_disc_suffix(rom._libretro_source)}|serial'
            return

        data = rom._libretro_crc_data

        if data is None:
            self.__value = 'Not Supported'
            return

        # On single-track discs, the primary data track is usually all the hashed data, whose CRC32 is computed anyway.
        if _same_data(data, rom._hash_data):
            crc_value = rom.hashes._legacy_digest('crc32')
            assert crc_value is not None
            self.__value = f'{crc_value.upper()}|crc'
            return

        crc = 0
        with preserve_stream_position(data):
            data.seek(0)

            try:
                while block := data.read(0x10_0000):
                    crc = zlib.crc32(block, crc)
            except CHDMissingParentError:
                self.__value = 'Not Supported'
                return

        self.__value = f'{crc:08X}|crc'

    @property
    def value(self: Self) -> str:
        return self.__value


class LibRetroDescriptorCRC(
    DeferredHash,
    name='CRC32 of the image descriptor file',
):
    '''Deferred hash for the libretro playlist ID of disc images that RetroArch does not read as disc images.

       RetroArch's database scanner only reads the tracks of BIN/CUE, GDI, ISO, CHD, and PBP images. Other disc
       images, such as CloneCD, MDS/MDF, CSO, and GCZ images, are identified by the CRC32 of the file that was scanned,
       which for CloneCD and MDS/MDF images is the descriptor file (the CCD or MDS file) holding no disc data. The
       value is that CRC32 of the unpatched `raw` part, recorded as `<CRC32>|crc` with the CRC32 written as 8
       uppercase hexadecimal digits.'''
    __slots__ = (
        '__value',
    )

    def __init__(self: Self) -> None:
        self.__value = ''

    def update(self: Self, rom: ROM) -> None:
        crc = 0
        data = rom['raw']
        with preserve_stream_position(data):
            data.seek(0)

            while block := data.read(0x10_0000):
                crc = zlib.crc32(block, crc)

        self.__value = f'{crc:08X}|crc'

    @property
    def value(self: Self) -> str:
        return self.__value


class UnscannedImageMixin:
    '''Mixin for formats of compressed disc images that RetroArch's database scanner does not read as disc images.

       The libretro ID of such an image is the CRC32 of the whole file, which can be several gigabytes. The databases of
       libretro list the serial number or CRC32 of the disc instead, so they are searched for the derived ID first. The
       mixin MUST come before the class of the disc in the bases of a format.'''
    __slots__ = ()

    @property
    def libretro_derived_id_first(self: Self) -> bool:
        return True


@dataclass(kw_only=True, frozen=True, slots=True)
class _OpticalROMMeta(_ROMMeta):
    '''Dataclass providing information about an OpticalROM format.

       `name` is a user-friendly name for the format. This should include
       the name of the platform the ROM is for.

       `id` is a unique ID for the format type. The ID may only contain
       lowercase ASCII characters, the ASCII digits 0-9, '-', '_', or
       '.', and the first character must be a letter or digit.

       Format IDs should be kept terse but descriptive. If there is a
       de-facto standard abbreviation for the platform name the ROM is
       for, that should be included in the format name. If more than
       one format exists for a platform, all formats for that platform
       should share a common prefix.

       `aliases` is an optional frozenset of format ID aliases that
       should map to this format. Aliases have the same restrictions
       that format IDs do.

       `file_extensions` is a frozenset of file extensions that are
       used for the ROM format. If the format is a multi-file format,
       then only the extensions for the primary file should be listed
       (for example, for optical media formats that support bin/cue,
       only '.cue' should be listed).

       `platform` is a string describing the platform the ROM is for.

       `media` is a tuple of strings describing the media types
       supported for this ROM format, given as `media_types` when
       subclassing. OpticalMedia instances should be used when possible.

       `supports_softpatching` is a boolean indicating whether the format
       supports soft patching.

       `converter` is an optional frit.core.rom.convert.ROMConverter instance
       describing how to convert other formats to this format.

       `multi_file` is a boolean indicating whether a ROM in this format
       may consist of more than one file. It defaults to False.

       `ra_hash` is a DeferredHash or FullHash subclass that implements the
       RetroAchievements hash for the ROM format.

       `lr_crc` is a DeferredHash or FullHash subclass that implements the libretro
       'crc32' ID for the ROM format.

       Other fields, such as `tuning`, are inherited from _ROMMeta and
       are described for the class parameters of ROM.'''
    supports_softpatching: bool = False


class OpticalROM(
    ROM,
    meta=_OpticalROMMeta,
    base=True,
):
    '''Base class for optical-media ROMs.

       Subclasses must provide the following named parts:

       - `raw`: Provides direct access to the underlying file data of the file used to open the ROM without any applied patches. For example,
         for a ROM in BIN/CUE format, this should provide access to the CUE file.
       - `file01` through `file99`: Provides direct access to the individual files that make up the ROM, such as the associated BIN files
         for a BIN/CUE format ROM. The file represented by the `raw` part should not be provided. Only parts for files that are actually used
         need to be provided. If the ROM is a single file (such as a CHD file), then no parts need to be provided.
       - `data`: Provides a view of the decoded data of the ROM.
       - `track01` through `track99`: Provides access to the data of the indicated track within the disc image. If the media format has
         multiple regions, tracks will be numbered starting with the first region. If the media format does not have any tracks, the
         full data will be exposed as `track01`. Data tracks containing recognized filesystems will be represented using an appropriate
         frit.core.rom.base.ROMFSImage subclass. Only parts for the tracks that actually exist in the ROM should be provided.

       Subclasses must support the following properties in addition to those required by the ROM base class:

       - `media`: Indicates the detected media type of the ROM.
       - `serial`: Indicates the disc serial number of the ROM, or None if one cannot be determined.
       - `disc_regions`: Allows lookup of tracks by index within the region of the disc containing them.
    '''
    __slots__ = (
        '__extracted',
        '_disc_source',
    )

    META: ClassVar[_OpticalROMMeta]

    # Whether the `data` part of a format that does not load its image as a DiscSource is exactly the ISO image it was
    # made from, as is needed for canonical_data.
    _CANONICAL_IMAGE: ClassVar[bool] = False

    def __init__(self: Self, path: Path, *, skip_container_formats: Collection[str] = (), **kwargs: Any) -> None:
        super().__init__(path, skip_container_formats=skip_container_formats, **kwargs)

        # The DiscSource the image was loaded from, used by match_views. Subclasses that load their image as a DiscSource
        # should set this to it after calling this method.
        self._disc_source: DiscSource | None = None
        # The parts used for the files of the image, so that match_views always gives the same ones.
        self.__extracted: dict[str, ROMFile] = {}

    @classmethod
    def __init_subclass__(
        cls: type[OpticalROM],
        /, *,
        meta: type[_OpticalROMMeta],
        media_types: tuple[str, ...] = (),
        base: bool = False,
        name: str | None = None,
        id: str | None = None,
        aliases: frozenset[str] = frozenset(),
        file_extensions: frozenset[str] = frozenset(),
        platform: str | None = None,
        ra_hash: type[DeferredHash | FullHash] | None = None,
        lr_crc: type[DeferredHash | FullHash] | None = None,
        converter: ROMConverter | None = None,
        supports_softpatching: bool = False,
        multi_file: bool = False,
        **kwargs: Any,
    ) -> None:
        super().__init_subclass__(
            meta=meta,
            base=base,
            name=name,
            id=id,
            aliases=aliases,
            file_extensions=file_extensions,
            platform=platform,
            ra_hash=ra_hash,
            lr_crc=lr_crc,
            converter=converter,
            media_types=media_types,
            supports_softpatching=supports_softpatching,
            multi_file=multi_file,
            **kwargs,
        )

    @property
    def _conversion_source(self: Self) -> DiscSource | None:
        '''Track layout for export, or None for a flat disc data stream.'''
        return self._disc_source

    @property
    def _hash_disc_sources(self: Self) -> tuple[DiscSource, ...]:
        source = self._disc_source if self._disc_source is not None else self._conversion_source
        return () if source is None else (source,)

    @property
    def _whole_hash_data(self: Self) -> ROMPart | None:
        sources = self._hash_disc_sources
        if not sources:
            return self._hash_data
        if len(sources) != 1:
            return None

        source = sources[0]
        if not source.has_raw_sectors or not source.tracks or len(source.tracks) != len(source.lbas):
            return None

        end = min(0, source.lbas[0] - source.tracks[0].stored_pregap)
        for track, lba in zip(source.tracks, source.lbas, strict=True):
            if lba - track.stored_pregap != end or track.postgap or track.size % track.sector_size:
                return None
            end = lba + track.size // track.sector_size

        streams = tuple(disc_track_stream(track) for track in source.tracks)
        if len(streams) == 1:
            stream, track = streams[0], source.tracks[0]
            if isinstance(stream, ROMPart) and (stream is track or stream is track.packed_data):
                return stream
        return _DiscHashPart(tuple(
            (f'track{track.number:02}', stream) for track, stream in zip(source.tracks, streams, strict=True)
        ))

    @property
    def _hash_components(self: Self) -> Mapping[str, ROBinary]:
        sources = self._hash_disc_sources
        if not sources:
            whole = self._whole_hash_data
            tracks = {name: part for name, part in self.items() if name.startswith('track')}
            if whole is not None and len(tracks) == 1:
                return dict.fromkeys(tracks, whole)
            return tracks

        parts: dict[str, ROBinary] = {}
        for source in sources:
            if source.separate_files:
                parts[source.raw.name] = source.raw
            parts.update(source.auxiliary_files)
        if len(sources) == 1:
            parts.update((f'track{track.number:02}', disc_track_stream(track)) for track in sources[0].tracks)
        else:
            all_tracks = (track for source in sources for track in source.tracks)
            parts.update((f'track{number:02}', disc_track_stream(track)) for number, track in enumerate(all_tracks, 1))
        return parts

    @property
    def _hash_chds(self: Self) -> tuple[CHDFile, ...]:
        '''The CHD readers supplying optical hash data.'''
        return tuple(source.chd for source in self._hash_disc_sources if source.chd is not None)

    @property
    def _storage_hash_paths(self: Self) -> tuple[Path, ...]:
        paths = [self.path]
        sources = self._hash_disc_sources
        if not sources:
            paths.extend(map(self._sibling_path, self._separate_names))
        for source in sources:
            if source.separate_files:
                paths.extend(self._sibling_path(name) for name in source.files)
            paths.extend(self._sibling_path(name) for name in source.auxiliary_files)
        return tuple(dict.fromkeys(paths))

    @property
    def _separate_names(self: Self) -> tuple[str, ...]:
        '''The names of the `file01` part and onwards, which hold the other files of an image without a DiscSource.'''
        return tuple(part.name for name, part in self.items() if name.startswith('file'))

    @property
    def _shared_names(self: Self) -> Mapping[str, str]:
        '''The files given by renamable_files, by their names relative to the directory holding the path of the ROM.'''
        return frozendict() if self._disc_source is None else self._disc_source.shared_names

    @property
    def renamable_files(self: Self) -> Mapping[Path, str]:
        '''The files of the image that can be renamed together, as described for frit.core.rom.base.ROM.

           These are the sheet of the image, if it has one, and the files
           found by its name. Files that a sheet names are left out.'''
        return frozendict(
            (self.path if name == self.path.name else self._sibling_path(name), ending) for name, ending in self._shared_names.items()
        )

    @property
    def _has_subcodes(self: Self) -> bool:
        '''Whether the ROM holds separate subcode data not included in its track streams.'''
        return False

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'serial': self.serial,
            'tracks': len([x for x in self.keys() if x.startswith('track')]),
        }

    @property
    def match_views(self: Self) -> tuple[ROMView, ...]:
        '''The data of the ROM that may be compared against records of individual files, as described for ROM.

           If `_disc_source` is None, this is the default implementation
           of the ROM base class. Otherwise, the `raw` data of the source is
           provided as a STORED view, followed by its files.

           Files separate from the file the image was loaded from are
           STORED views, followed by the companion files of the image, such
           as subchannel and CD-TEXT files. Files decoded when loading the
           image are instead DERIVED views with the derivation
           `DECOMPRESSED`. Companion files with the same data source as an
           earlier view are left out.

           If the files are not separate, they are DERIVED views of the
           files the image would be extracted to, with the derivation
           `EXTRACTED`, leaving out any file with the same data source as
           the `raw` data.'''
        source = self._disc_source

        if source is None:
            return super().match_views

        parts = {id(part): name for name, part in self._parts.items()}
        views = [ROMView(
            name=source.raw.name, role=ROMViewRole.STORED, data=source.raw, part=parts.get(id(source.raw)), path=self._stored_path(source.raw),
        )]
        raw_source = file_source(source.raw)

        for index, (name, stream) in enumerate(source.files.items(), 1):
            if source.separate_files:
                part = f'file{index:02}'
                views.append(self._separate_file_view(
                    source, name,
                    self._parts[part] if part in self._parts else ROMFile(file=stream, name=name),
                    part if part in self._parts else None,
                ))
            elif raw_source is None or file_source(stream) != raw_source:
                views.append(ROMView(
                    name=name, role=ROMViewRole.DERIVED, data=self._extracted_part(name, stream),
                    derivations=frozenset({ViewDerivation.EXTRACTED}),
                ))

        if source.separate_files:
            seen = {raw_source, *map(file_source, source.files.values())} - {None}

            for name, stream in source.auxiliary_files.items():
                stream_source = file_source(stream)

                if stream_source not in seen:
                    if stream_source is not None:
                        seen.add(stream_source)

                    # Companion files may be empty, which ROMFile only accepts if the size is given.
                    views.append(self._separate_file_view(source, name, ROMFile(file=stream, name=name, size=file_size(stream))))

        return tuple(views)

    def _extracted_part(self: Self, name: str, stream: ROBinary) -> ROMFile:
        '''Return the part for a file extracted from the image, which is the same one each time.'''
        return self.__extracted.get(name) or self.__extracted.setdefault(name, ROMFile(file=stream, name=name))

    def _canonical_image(self: Self) -> CanonicalData | None:
        '''The canonical form of an image whose `data` part is exactly the ISO image it was made from.'''
        return next((
            CanonicalData(files=(CanonicalFile(view=view, ending='.iso'),))
            for view in self.match_views if view.part == 'data' and view.role is ROMViewRole.DERIVED
        ), None)

    @property
    def canonical_data(self: Self) -> CanonicalData | None:
        '''The files the image was made from, as described for frit.core.rom.base.ROM.

           An image is only described if its format declares that its data
           is exact, with `exact` of its DiscSource, or with
           `_CANONICAL_IMAGE` if it has none. The files are the ISO image,
           or one BIN file for each track.'''
        source = self._disc_source

        if source is None:
            return self._canonical_image() if self._CANONICAL_IMAGE else None

        views = tuple(view for view in self.match_views if view.name in source.files and ViewDerivation.EXTRACTED in view.derivations)

        # Every file needs a view, as the entry would otherwise lack it.
        if not source.exact or source.separate_files or not views or len(views) != len(source.files):
            return None

        return canonical_tracks(views, source)

    def _separate_file_view(self: Self, source: DiscSource, name: str, data: ROMPart, part: str | None = None) -> ROMView:
        '''The view of a file separate from the one the image was loaded from.'''
        if name in source.stored_files:
            derivations = frozenset({ViewDerivation.DECOMPRESSED})
            return ROMView(name=name, role=ROMViewRole.DERIVED, data=data, part=part, derivations=derivations)
        return ROMView(name=name, role=ROMViewRole.STORED, data=data, part=part, path=self._stored_path(data))

    @property
    def match_unreproducible(self: Self) -> frozenset[str]:
        '''Extensions of files that a record of the ROM may include, but that the ROM cannot reproduce exactly.

           If match_views provides DERIVED views of files extracted from
           the image, the CUE or GDI sheet describing them cannot be
           reproduced, so `.cue` and `.gdi` are returned. Otherwise, an
           empty set is returned.'''
        source = self._disc_source

        if source is None or source.separate_files:
            return frozenset()

        if any(view.role is ROMViewRole.DERIVED for view in self.match_views):
            return frozenset({'.cue', '.gdi'})

        return frozenset()

    @property
    def _libretro_serial(self: Self) -> str | None:
        '''The serial number RetroArch detects for the ROM, without any multi-disc suffix, or None if it detects none.

           Used by LibRetroSerial. Defaults to the `serial` property. Subclasses should override this if RetroArch's
           serial number detection for the platform differs from the `serial` property.'''
        return self.serial

    @property
    def _libretro_source(self: Self) -> str:
        '''The name of the file RetroArch reads the serial number from, used to derive the multi-disc suffix.

           Used by LibRetroSerial. Defaults to the path used to load the ROM.'''
        return str(self.path)

    @property
    def _libretro_crc_data(self: Self) -> ROMPart | None:
        '''The data RetroArch computes a CRC32 of when it detects no serial number, or None if there is none.

           Used by LibRetroSerial. Defaults to None. Subclasses should override this to provide the primary data
           track of the ROM, as RetroArch reads it.'''
        return None

    @property
    @abstractmethod
    def serial(self: Self) -> str | None:
        '''The disc serial number of the ROM if it can be determined, otherwise None.'''

    @property
    @abstractmethod
    def disc_regions(self: Self) -> frozendict[str, tuple[ROMPart, ...]]:
        '''A mapping of names of regions on the media to regions on the original media the ROM was dumped from.

           Most types of media only have a single region, in which case this mapping should contain a single entry named `whole_disc`.

           A region is either a physically distinct area on the media (such as the normal and high density regions on a GD-ROM disc), or a
           session on a multi-session disc.

           The actual region itself is represented as a tuple of the tracks within that region in the order they are defined (track one has
           index 0, track two has index 1, etc).

           The actual track objects should be the same objects as the corresponding `track01` through `track99` objects in the regular ROM parts.'''


@dataclass(frozen=True, slots=True, kw_only=True)
class DiscSource:
    '''The files a disc image was loaded from.

       `raw` is the unpatched file the image was loaded from. `files` maps the names of the files holding the track
       data to their data, in the order they are used, and `separate_files` indicates whether those are files
       separate from the one the image was loaded from. `libretro_source` is the name of the file RetroArch reads
       the serial number from. `lbas` holds the logical block address of each track, in the same order as
       `tracks`, as described for the module that read the image. `dvd` indicates whether the image records that
       it is of a DVD. `gd_rom` indicates that a TOC descriptor marks a high-density area.
       `session_starts` holds the number of the first track of each recorded CD session.
       `auxiliary_files` holds companion files other than the track data or descriptor.
       `stored_files` maps the names of the separate files whose data in `files` was decoded, such as compressed images,
       to their data as stored.
       `shared_names` maps the names of the files that can be renamed together to the ends of their names, as described
       for frit.core.rom.base.ROM.renamable_files.
       `chd` is the CHD reader when the image was loaded from a CHD.
       `has_raw_sectors` indicates that the tracks expose sector data.
       `exact` indicates that the files are exactly those the image was made from, as is needed for
       frit.core.rom.base.ROM.canonical_data. It has to be set explicitly, as nothing can find a wrong value.
       `sheet` is the extension of the sheet that described the files, such as `.cue`, if the image does not hold
       that sheet, and None if they are a single ISO image without one.
       `compressed` indicates that the image holds a single track in a compressed format that RetroArch does not read.
       Its IDs for the track, as if it was stored in a format that it does read, are then available from
       frit.core.rom.optical.retroarch.disc_serial() and disc_crc_data().'''
    raw: ROMPart
    files: frozendict[str, ROBinary]
    separate_files: bool
    tracks: tuple[CUETrack, ...]
    libretro_source: str
    lbas: tuple[int, ...]
    dvd: bool = False
    gd_rom: bool = False
    session_starts: tuple[int, ...] = ()
    auxiliary_files: frozendict[str, ROBinary] = frozendict()
    stored_files: frozendict[str, ROBinary] = frozendict()
    shared_names: frozendict[str, str] = frozendict()
    chd: CHDFile | None = None
    has_raw_sectors: bool = True
    exact: bool = False
    sheet: str | None = None
    compressed: bool = False


def canonical_tracks(views: Sequence[ROMView], source: DiscSource) -> CanonicalData | None:
    '''Return the canonical form of an image, given the views of its files in order, or None if they are not one for each track.

       The names of the files end as those of Redump do. A disc with a single
       track has no track number in its name, and the numbers have two
       digits if there are ten or more tracks.'''
    if len(views) != len(source.tracks):
        return None

    if source.sheet is None:
        return CanonicalData(files=(CanonicalFile(view=views[0], ending='.iso'),)) if len(views) == 1 else None

    if len(views) == 1:
        return CanonicalData(files=(CanonicalFile(view=views[0], ending='.bin'),), sheets=(source.sheet,))

    digits = 2 if len(views) >= 10 else 1
    return CanonicalData(
        files=tuple(
            CanonicalFile(view=view, ending=f' (Track {track.number:0{digits}}).bin') for view, track in zip(views, source.tracks, strict=True)
        ),
        sheets=(source.sheet,),
    )


def retain_disc_sources(*sources: DiscSource, borrowed: tuple[object, ...] = ()) -> AbstractContextManager[None]:
    '''Close owned streams and decoders if analysis of the loaded discs fails.'''
    return retain_loaded_resources(
        *(resource for source in sources for resource in (
            *source.stored_files.values(), *source.files.values(), *source.auxiliary_files.values(), source.chd,
        )),
        borrowed=borrowed,
    )


def track_stream(track: CUETrack) -> ROBinary:
    '''Return a stream covering a track's stored pregap and program data.'''
    if track.stored_pregap:
        count = track.stored_pregap * track.sector_size
        return ROMFile(file=track.file, start=track.start - count, size=count + track.size, name=track.name)
    return track


def disc_track_stream(track: CUETrack) -> ROBinary:
    '''Return stored track bytes, including interleaved subchannels when available.'''
    return track_stream(track) if track.packed_data is None else track.packed_data


class SiblingFiles(Mapping[str, 'ROBinary']):
    '''Lazily opened files next to a CUE or GDI sheet, keyed by the names used in the sheet.

       Files are kept in the order they are first opened. Files that cannot be opened raise KeyError. Files are
       opened with the container formats listed in `skip_container_formats` excluded, as described for
       frit.core.file.node.get_node(). If `decode` is given, it returns the stream to use for each opened file, and
       `stored` holds the streams of the files for which it returned another one.'''
    __slots__ = ('__directory', '__files', '__skip_container_formats', '__decode', '__stored')

    def __init__(
        self: Self, directory: Path, skip_container_formats: Collection[str] = (), *,
        decode: Callable[[FileObjectInfo], ROBinary] | None = None,
    ) -> None:
        self.__directory = directory
        self.__files: dict[str, ROBinary] = {}
        self.__skip_container_formats = frozenset(skip_container_formats)
        self.__decode = decode
        self.__stored: dict[str, ROBinary] = {}

    def __getitem__(self: Self, key: str) -> ROBinary:
        if key not in self.__files:
            try:
                opened = open_file(self.path(key), skip_container_formats=self.__skip_container_formats)
                stream = opened.file if self.__decode is None else self.__decode(opened)
            except (FRITException, OSError, ValueError) as exc:
                raise KeyError(key) from exc

            if stream is not opened.file:
                self.__stored[key] = opened.file
            self.__files[key] = stream

        return self.__files[key]

    def __iter__(self: Self) -> Iterator[str]:
        return iter(self.__files)

    def __len__(self: Self) -> int:
        return len(self.__files)

    @property
    def stored(self: Self) -> frozendict[str, ROBinary]:
        '''The data as stored of the opened files whose data was decoded.'''
        return frozendict(self.__stored)

    def path(self: Self, name: str) -> Path:
        '''The path of the file with the given name.'''
        return join_sibling(self.__directory, name, self.__skip_container_formats)


def load_cue(file: FileObjectInfo, *, decode: Callable[[FileObjectInfo], ROBinary] | None = None) -> DiscSource:
    '''Load the tracks of a BIN/CUE disc image from a CUE sheet opened by frit.core.file.open_file().

       The files named by the CUE sheet are found relative to the directory containing it, including within the
       same archive when the CUE sheet is an archive member, with the container formats excluded when the CUE
       sheet was opened also excluded. A CUE sheet in an archive cannot refer to files outside of the archive, as
       described for frit.core.file.node.join_sibling(). The CUE sheet is read as UTF-8, or as Latin-1 if it is
       not valid UTF-8. CUE sheets larger than `MAX_CUE_SIZE` or containing a null byte are rejected without being
       parsed.

       If an SBI file, found as the files named by the CUE sheet are, has the same name as the CUE sheet but the
       extension `.sbi`, and the tracks hold raw sector data, it is recorded as an auxiliary file, and the subchannel
       data of each track, synthesized from the TOC with the Q subchannel frames it records, is attached to the track
       as its `subchannel`, as described for frit.core.rom.optical.subchannel and
       frit.core.rom.optical.cue.CUETrack.

       Raises ValueError, KeyError, OSError, or a FRITException if the file is not a usable CUE sheet or SBI file, and
       NotImplementedError if the SBI file holds unsupported entries.'''
    return _load_sheet(file, CUESheet, 'CUE', decode=decode)


def load_toc(file: FileObjectInfo) -> DiscSource:
    '''Load a cdrdao TOC disc image, resolving companion files as described for load_cue().'''
    return _load_sheet(file, TOCSheet, 'TOC')


def load_gdi(file: FileObjectInfo) -> DiscSource:
    '''Load the tracks of a GD-ROM image from a GDI sheet opened by frit.core.file.open_file().

       The files named by the GDI sheet are found, and the sheet is decoded, as described for load_cue(). GDI
       sheets larger than `MAX_CUE_SIZE` or containing a null byte are rejected without being parsed.

       Raises ValueError, KeyError, OSError, or a FRITException if the file is not a usable GDI sheet.'''
    return _load_sheet(file, GDISheet, 'GDI')


def _load_sheet(
    file: FileObjectInfo, sheet_type: Callable[..., CUESheet | GDISheet | TOCSheet], description: str, *,
    decode: Callable[[FileObjectInfo], ROBinary] | None = None,
) -> DiscSource:
    '''Load the tracks described by a sheet of the given type, as described for load_cue().'''
    size = file.file.seek(0, 2)

    if size > MAX_CUE_SIZE:
        raise ValueError(f'File is too large to be a {description} sheet')

    files = SiblingFiles(file.path.parent, file.node.skip_container_formats, decode=decode)

    try:
        file.file.seek(0)
        sheet = sheet_type(file.file, files=files, name=file.path.name)
    except UnicodeDecodeError:
        file.file.seek(0)
        sheet = sheet_type(file.file, files=files, name=file.path.name, encoding='latin-1')

    file.file.seek(0)
    first = sheet.tracks[0]

    if isinstance(sheet, GDISheet):
        # RetroArch reads the first track of a GDI sheet that is not an audio track.
        first = next((track for track in sheet.tracks if track.track_type is not CUETrackType.AUDIO), first)

    track_files = frozendict(files)
    auxiliary = {}
    shared = {file.path.name: file.path.suffix}
    if isinstance(sheet, CUESheet):
        for name in sheet.cd_text_files:
            if name not in track_files:
                try:
                    auxiliary[name] = files[name]
                except KeyError:
                    continue
        sbi_name = f'{file.path.stem}.sbi'
        if sbi_name not in track_files and sheet.has_raw_sectors:
            try:
                sbi = files[sbi_name]
            except KeyError:
                pass
            else:
                auxiliary[sbi_name] = sbi
                shared[sbi_name] = '.sbi'
                with stream_lock(sbi):
                    replacements = parse_sbi(sbi)
                for track, lba in zip(sheet.tracks, sheet.lbas, strict=True):
                    track.subchannel = synthesize_subchannel(track, lba, replacements)

    return DiscSource(
        raw=ROMFile(file=file.unpatched_file, name=file.path.name),
        files=track_files,
        auxiliary_files=frozendict(auxiliary),
        stored_files=files.stored,
        shared_names=frozendict(shared),
        has_raw_sectors=not isinstance(sheet, CUESheet) or sheet.has_raw_sectors,
        separate_files=True,
        tracks=sheet.tracks,
        libretro_source=str(files.path(first.file_name)),
        lbas=sheet.lbas,
        gd_rom=isinstance(sheet, TOCSheet) and sheet.gd_rom,
    )


def load_ccd(file: FileObjectInfo) -> DiscSource:
    '''Load the tracks of a CloneCD image from a CCD file opened by frit.core.file.open_file().

       The IMG file is the file next to the CCD file with the same name and the extension `.img`, found as the files
       named by a CUE sheet are for load_cue(). The CCD file is decoded as a CUE sheet is, and is read as described for
       frit.core.rom.optical.ccd. The optional SUB file, found as the IMG file is but with the extension `.sub`, is
       recorded as an auxiliary file, and the subchannel data it holds for each track is attached to the track as its
       `subchannel`, as described for frit.core.rom.optical.cue.CUETrack; tracks that lie outside it raise ValueError.
       CCD files larger than
       `MAX_CUE_SIZE` or containing a null byte are rejected without being parsed.

       Raises ValueError, KeyError, NotImplementedError, OSError, or a FRITException if the file is not a usable CCD
       file.'''
    if file.file.seek(0, 2) > MAX_CUE_SIZE:
        raise ValueError('File is too large to be a CCD file')

    files = SiblingFiles(file.path.parent, file.node.skip_container_formats)
    name = f'{file.path.stem}.img'
    image = files[name]

    try:
        file.file.seek(0)
        ccd = CCDImage(file.file, image=image, image_name=name)
    except UnicodeDecodeError:
        file.file.seek(0)
        ccd = CCDImage(file.file, image=image, image_name=name, encoding='latin-1')

    file.file.seek(0)

    sub_name = f'{file.path.stem}.sub'
    try:
        sub = SiblingFiles(file.path.parent, file.node.skip_container_formats)[sub_name]
    except KeyError:
        auxiliary = frozendict()
    else:
        auxiliary = frozendict({sub_name: sub})
        with stream_lock(sub):
            sub_sectors = sub.seek(0, 2) // SUBCHANNEL_SIZE
        for track in ccd.tracks:
            first = track.start // track.sector_size - track.stored_pregap
            if first + track_sectors(track) > sub_sectors:
                raise ValueError('CCD track lies outside the SUB file')
            track.subchannel = channel_subchannel(sub, first=first, sectors=track_sectors(track))

    return DiscSource(
        raw=ROMFile(file=file.unpatched_file, name=file.path.name),
        files=frozendict(files),
        auxiliary_files=auxiliary,
        shared_names=frozendict({file.path.name: file.path.suffix, name: '.img'} | dict.fromkeys(auxiliary, '.sub')),
        separate_files=True,
        tracks=ccd.tracks,
        libretro_source=str(file.path),
        lbas=ccd.lbas,
    )


def load_mds(file: FileObjectInfo, *, dvd: bool | None = False) -> DiscSource:
    '''Load the tracks of a CD image in Alcohol 120% MDS/MDF format, or of a DVD image if `dvd`, from an MDS file.

       If `dvd` is None, images of either are loaded.

       The MDS file is opened by frit.core.file.open_file() and read as described for frit.core.rom.optical.mds. The data
       files it names are found as the files named by a CUE sheet are for load_cue(). DVD images hold a single
       track of 2048-byte sectors, exposed as a Mode 1 track.

       Raises ValueError, KeyError, NotImplementedError, OSError, or a FRITException if the file is not a usable MDS
       file holding the requested medium.'''
    file.file.seek(0)

    if file.file.read(len(MDS_SIGNATURE)) != MDS_SIGNATURE:
        raise ValueError('File is not an MDS file')

    files = SiblingFiles(file.path.parent, file.node.skip_container_formats)
    descriptor = MDSDescriptor(file.file, files=files, name=file.path.name)
    file.file.seek(0)

    if dvd is not None and descriptor.dvd is not dvd:
        raise ValueError(f'MDS file does not hold a {"DVD" if dvd else "CD"}')

    return DiscSource(
        raw=ROMFile(file=file.unpatched_file, name=file.path.name),
        files=frozendict((name, files[name]) for name in descriptor.files_used),
        shared_names=frozendict({file.path.name: file.path.suffix} | descriptor.wildcard_files),
        separate_files=True,
        tracks=descriptor.tracks,
        libretro_source=str(file.path),
        lbas=descriptor.lbas,
        dvd=descriptor.dvd,
    )


def load_nrg(file: FileObjectInfo, *, dvd: bool | None = False) -> DiscSource:
    '''Load embedded CD or DVD tracks from a Nero Burning ROM image.

       The data streams cover each track and its stored pregap. The original file,
       including the track directory and footer, is exposed separately as raw data.'''
    name = file.path.name
    image = read_nrg(
        file.file, name=name, cd_limit=OPTICAL_MEDIA_TYPES[OpticalMedia.CD].max_size,
        dvd_limit=OPTICAL_MEDIA_TYPES[OpticalMedia.DVD_9].max_size,
    )
    if dvd is not None and image.dvd is not dvd:
        raise ValueError(f'NRG file does not hold a {"DVD" if dvd else "CD"}')

    files = {}
    for track in image.tracks:
        gap = track.stored_pregap * track.sector_size
        files[f'{name} (Track {track.number:02})'] = ROMFile(
            file=track.file, start=track.start - gap, size=gap + track.size, name=track.name,
        )
    return DiscSource(
        raw=ROMFile(file=file.unpatched_file, name=name),
        files=frozendict(files),
        separate_files=False,
        tracks=image.tracks,
        libretro_source=str(file.path),
        lbas=image.lbas,
        dvd=image.dvd,
        session_starts=image.session_starts,
    )


def load_cdi(file: FileObjectInfo, *, gd_rom: bool = False) -> DiscSource:
    '''Load the tracks of an embedded DiscJuggler disc image.'''
    name = file.path.name
    tracks, lbas, session_starts = read_cdi(file.file, name=name, gd_rom=gd_rom)
    return DiscSource(
        raw=ROMFile(file=file.unpatched_file, name=name),
        files=frozendict({name: file.file}),
        separate_files=False,
        tracks=tracks,
        libretro_source=str(file.path),
        lbas=lbas,
        session_starts=session_starts,
    )


def load_chd(file: FileObjectInfo, *, gd_rom: bool = False, tuning: CHDTuning | None = None) -> DiscSource:
    '''Load the tracks of a CD image in MAME CHD format, as created by `chdman createcd`, or of a GD-ROM image if `gd_rom`.

       The files of the source are the track data as `chdman extractcd` would write it, with one BIN file per track.
       Pass `tuning` to override the CHDTuning used by the underlying readers.

       Raises ValueError, KeyError, NotImplementedError, OSError, or a FRITException if the file is not a CHD file
       containing a CD, or a GD-ROM if `gd_rom`.'''
    file.file.seek(0)
    if file.file.read(len(CHD_MAGIC)) != CHD_MAGIC:
        raise ValueError('File is not a CHD file')

    view = open_chd_file(file, tuning=tuning)

    if not isinstance(view, CHDCD) or view.gd_rom is not gd_rom:
        raise ValueError(f'CHD file does not contain a {"GD-ROM" if gd_rom else "CD"}')

    return DiscSource(
        raw=ROMFile(file=file.unpatched_file, name=file.path.name),
        files=frozendict(view.files),
        separate_files=False,
        tracks=view.tracks,
        libretro_source=str(file.path),
        lbas=view.lbas,
        chd=view.chd,
        exact=view.pregaps_exposed,
        sheet=view.sheet_extension,
    )


def load_iso(file: FileObjectInfo, *, track_type: CUETrackType) -> DiscSource:
    '''Load an ISO image of a single data track with 2048-byte sectors, holding only the user data of each sector.

       The image is exposed as track 1 of the given type, which must be one of the types with 2048-byte sectors,
       starting at logical block address 0. Since an ISO image holds no sector headers, the type of the track is not
       recorded in the image, and is given by the caller from the type the platform requires. The files of the
       source are the image itself.

       Raises ValueError, OSError, or a FRITException if the file is empty or not a whole number of sectors.'''
    if track_type.sector_size != ISO_SECTOR_SIZE:
        raise ValueError(f'{track_type} tracks cannot be stored in ISO images')

    return _load_single_track(file, track_type=track_type)


def load_raw_cd(file: FileObjectInfo, *, sector_size: int = 2352, start: int = 0) -> DiscSource:
    '''Load a descriptorless CD data track.

       2336-byte sectors are Mode 2 sectors without sync and address fields. 2352- and 2448-byte
       sectors must start with a Mode 1 or Mode 2 header. 2448-byte sectors include interleaved
       subchannel data that is kept in the packed track view. Bytes before start are skipped.
    '''
    if sector_size == 2336:
        return _load_single_track(file, track_type=CUETrackType.MODE2_2336, start=start)

    if sector_size not in (2352, 2448):
        raise ValueError(f'Unsupported raw CD sector size {sector_size}')

    with stream_lock(file.file):
        position = file.file.tell()
        try:
            file.file.seek(start)
            header = file.file.read(16)
        finally:
            file.file.seek(position)

    if len(header) != 16 or header[:12] != b'\x00' + b'\xff' * 10 + b'\x00' or header[15] not in (1, 2):
        raise ValueError('Track does not start with a raw Mode 1 or Mode 2 sector')

    kind = CUETrackType.MODE1_2352 if header[15] == 1 else CUETrackType.MODE2_2352
    return _load_single_track(file, track_type=kind, start=start, subcode_size=sector_size - kind.sector_size)


def load_raw_mode1(file: FileObjectInfo) -> DiscSource:
    '''Load a single Mode 1 CD data track stored as raw 2352-byte sectors.'''
    source = load_raw_cd(file)
    if source.tracks[0].track_type is not CUETrackType.MODE1_2352:
        raise ValueError('Track does not start with a raw Mode 1 sector')
    return source


def _load_single_track(
    file: FileObjectInfo, *, track_type: CUETrackType, start: int = 0, subcode_size: int = 0,
) -> DiscSource:
    '''Expose a file region as one track starting at logical block address 0.'''
    with stream_lock(file.file):
        position = file.file.tell()
        try:
            size = file.file.seek(0, 2) - start
        finally:
            file.file.seek(position)

    stride = track_type.sector_size + subcode_size
    if start < 0 or size <= 0 or size % stride:
        raise ValueError(f'Track is not a whole number of {stride}-byte sectors')

    name = file.path.name
    if subcode_size:
        unpacked = InterleavedTrack(
            file.file, start=start, sectors=size // stride, skip=subcode_size, number=1, track_type=track_type, file_name=name,
        )
        packed = ROMFile(file=file.file, start=start, size=size, name=name)
        track = CUETrack(
            unpacked, start=0, size=unpacked.size, number=1, track_type=track_type, file_name=name,
            subcode_type='RW_RAW', packed_data=packed,
        )
    else:
        track = CUETrack(file.file, start=start, size=size, number=1, track_type=track_type, file_name=name)

    return DiscSource(
        raw=ROMFile(file=file.unpatched_file, name=name),
        files=frozendict({name: file.file}),
        separate_files=False,
        tracks=(track,),
        libretro_source=str(file.path),
        lbas=(0,),
    )
