# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM classes for 3DO Interactive Multiplayer disc images.

   3DO discs hold an Opera filesystem in a Mode 1 data track 1, whose volume header occupies the first 132 bytes of
   sector 0. The layouts used here follow the OperaFS format description at
   https://github.com/barbeque/3dodump/blob/master/OperaFS-Format.md, which is based on the documentation of the
   operafs implementation for Linux. A disc is recognized when track 1 is a Mode 1 data track whose first sector
   starts with a volume header with record type 1, five 0x5a sync bytes, and record version 1. Other tracks may be of
   any type.

   Detection uses the volume header, as the requirements of the boot ROM for them are not documented.
   3DO discs carry no serial number.
'''

import struct

from dataclasses import dataclass
from typing import TYPE_CHECKING, cast
lazy import hashlib

lazy from pathlib import Path

from ..platform import Platform
from ...rom.base import CompoundROMFormat, ROMFile
from ...rom.hash import DeferredHash
from ...rom.optical.base import (
    CDUserData,
    ConcatenatedROMPart,
    DiscSource,
    LibRetroDescriptorCRC,
    LibRetroSerial,
    OpticalMedia,
    OpticalROM,
    _OpticalROMMeta,
    load_ccd,
    load_chd,
    load_cue,
    load_iso,
    load_mds,
    load_nrg,
    load_raw_mode1,
    load_toc,
)
from ...rom.optical.convert import optical_converter
from ...rom.optical.cue import CUETrackType
from ...types.exceptions import FRITException
from ...types.format import PRIORITY_MULTI_FILE
lazy from ...file import open_file, retain_opened_file
lazy from ...rom.fs.operafs import OperaFSImage
lazy from ...rom.optical.base import retain_disc_sources
lazy from ...rom.optical.isz import isz_capacity, load_isz
lazy from ...types.format import FormatMatch, InvalidFormat

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence
    from typing import Any, Final, Self

    from ...file import FileObjectInfo
    from ...file.patch import Patch
    from ...rom.base import ROM, ROMPart
    from ...rom.optical.cue import CUETrack
    from ...types.info import InfoDict, InfoProp

PLATFORM: Final = Platform.THREEDO

_SECTOR_SIZE: Final = 0x800
_VOLUME_SIGNATURE: Final = b'\x01\x5a\x5a\x5a\x5a\x5a\x01'

# Track types able to hold Mode 1 data.
_DATA_TRACK_TYPES: Final = frozenset((CUETrackType.MODE1_2048, CUETrackType.MODE1_2352))

# Volume header layout: the record type, sync bytes, and record version, the volume flags, comment, and label, the
# volume identifier, block size, and block count, the root directory identifier, size in blocks, block size, and
# number of additional copies, and the locations of the root directory and its 7 possible copies.
_VOLUME_HEADER: Final = struct.Struct('>7xB32s32s7L8L')
_VOLUME_FIELDS: Final = (
    'volume_flags',
    'volume_comment',
    'volume_label',
    'volume_id',
    'block_size',
    'block_count',
    'root_directory_id',
    'root_directory_blocks',
    'root_directory_block_size',
    'root_directory_copies',
)

# Constants from rc_hash_3do() in rcheevos (src/hash/rc_hash_disc.c).
_RA_HEADER_SIZE: Final = 132
_RA_ENTRY_SIZE: Final = 0x48
_RA_LAUNCHME: Final = b'launchme'
_RA_NOT_3DO: Final = 'Hashing failed: Not a 3DO CD'
_RA_NO_LAUNCHME: Final = 'Hashing failed: Could not find LaunchMe'


class NotThreeDODisc(FRITException, ValueError):
    '''Raised when a disc image does not have the structure of a 3DO disc.'''
    __slots__ = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class _Disc:
    '''The structure of a 3DO disc.'''
    tracks: tuple[CUETrack, ...]
    user_data: CDUserData
    volume_header: frozendict[str, InfoProp]


def parse_volume_header(data: bytes) -> frozendict[str, InfoProp]:
    '''Parse the Opera filesystem volume header at the start of sector 0 of track 1.

       The fields are returned under the keys in `_VOLUME_FIELDS`, followed by `root_directory_locations`, a tuple
       of the block numbers of the root directory and each of its copies. The comment and label are returned as
       strings up to their first NUL byte, decoded as ASCII with any other bytes kept as Latin-1 characters. The
       number of copies is the number of locations beyond the first, and at most 7 are used. Raises NotThreeDODisc
       if the data is too short to hold a volume header, or does not start with the record type, sync bytes, and
       record version of one.'''
    if len(data) < _VOLUME_HEADER.size or not data.startswith(_VOLUME_SIGNATURE):
        raise NotThreeDODisc('Track 1 does not start with an Opera filesystem volume header')

    values = _VOLUME_HEADER.unpack_from(data)
    fields: dict[str, InfoProp] = {
        name: value.split(b'\0', 1)[0].decode('latin-1') if isinstance(value, bytes) else value
        for name, value in zip(_VOLUME_FIELDS, values, strict=False)
    }
    copies = min(cast(int, fields['root_directory_copies']), 7)
    fields['root_directory_locations'] = tuple(values[len(_VOLUME_FIELDS):][:copies + 1])

    return frozendict(fields)


def _analyze(tracks: Sequence[CUETrack]) -> _Disc:
    '''Check that a disc has the structure of a 3DO disc, and parse that structure.

       Raises NotThreeDODisc if it does not, or ValueError for malformed tracks.'''
    if not tracks or tracks[0].number != 1 or tracks[0].track_type not in _DATA_TRACK_TYPES:
        raise NotThreeDODisc('Track 1 is not a Mode 1 data track')

    user_data = CDUserData(tracks[0])
    user_data.seek(0)
    volume_header = parse_volume_header(user_data.read(_VOLUME_HEADER.size))

    return _Disc(
        tracks=tuple(tracks),
        user_data=user_data,
        volume_header=volume_header,
    )


class _SectorBuffer:
    '''The sector buffer of rc_hash_3do(), which keeps the bytes of earlier reads that later reads do not replace.'''
    __slots__ = ('data', '__user_data')

    def __init__(self: Self, user_data: CDUserData) -> None:
        self.__user_data = user_data
        self.data = bytearray(_SECTOR_SIZE)

    def read(self: Self, sector: int, size: int = _SECTOR_SIZE) -> int:
        '''Read up to `size` bytes from the start of a sector into the buffer, returning the number read.'''
        self.__user_data.seek(sector * _SECTOR_SIZE)
        chunk = self.__user_data.read(size)
        self.data[:len(chunk)] = chunk
        return len(chunk)

    def u24(self: Self, offset: int) -> int:
        '''The low 24 bits of the big-endian 32-bit value at an offset, as rcheevos reads them.'''
        return int.from_bytes(self.data[offset + 1:offset + 4], 'big')


def retroachievements_hash(user_data: CDUserData) -> str:
    '''Compute the RetroAchievements hash of a 3DO disc from the user data of track 1.

       This replicates rc_hash_3do() in rcheevos: the MD5 of the 132-byte volume header, followed by the contents of
       the first file named `LaunchMe`, without regard to ASCII case, in the root directory. The root directory is
       read from its first location, following continuation blocks, and file contents are read as contiguous
       sectors. As rcheevos does, only the low 24 bits of most 32-bit fields are used, only the low 16 bits of the
       next block field of a directory block are used, with 0xffff ending the directory, a block whose end of
       entries is beyond its first 2048 bytes ends the directory, and data beyond the end of the track is taken
       from earlier reads. A file named `LaunchMe` that is empty is skipped, but its block size and location are
       used to locate the next block of the directory, as rcheevos stores them in the variables it uses for that.

       rcheevos does not terminate for directories whose blocks form a cycle. Such directories are treated as not
       containing `LaunchMe` once a block is reached a second time.

       If rcheevos would fail to produce a hash, a message describing the failure is returned instead, matching
       the error rcheevos reports.'''
    buffer = _SectorBuffer(user_data)

    if buffer.read(0, _RA_HEADER_SIZE) < _RA_HEADER_SIZE or not buffer.data.startswith(_VOLUME_SIGNATURE):
        return _RA_NOT_3DO

    digest = hashlib.md5(buffer.data[:_RA_HEADER_SIZE], usedforsecurity=False)
    block_size = buffer.u24(0x4c)
    block_location = buffer.u24(0x64) * block_size
    sector = block_location // _SECTOR_SIZE
    size = 0
    visited = set()

    while sector not in visited:
        visited.add(sector)
        buffer.read(sector)
        offset = int.from_bytes(buffer.data[0x12:0x14], 'big')
        stop = buffer.u24(0xc)

        if stop >= _SECTOR_SIZE:
            break

        while offset < stop and offset < _SECTOR_SIZE - _RA_ENTRY_SIZE:
            name = buffer.data[offset + 0x20:].split(b'\0', 1)[0]

            if buffer.data[offset + 3] == 0x02 and name.lower() == _RA_LAUNCHME:
                # rcheevos reuses these variables, so an empty LaunchMe changes where the directory continues.
                block_size = buffer.u24(offset + 0xc)
                block_location = buffer.u24(offset + 0x44) * block_size
                size = buffer.u24(offset + 0x10)
                break

            offset += _RA_ENTRY_SIZE + buffer.data[offset + 0x43] * 4

        if size:
            break

        next_block = int.from_bytes(buffer.data[2:4], 'big')

        if next_block == 0xffff:
            break

        sector = (block_location + next_block * block_size) // _SECTOR_SIZE

    if not size:
        return _RA_NO_LAUNCHME

    sector = block_location // _SECTOR_SIZE

    while size > _SECTOR_SIZE:
        buffer.read(sector)
        digest.update(buffer.data)
        sector += 1
        size -= _SECTOR_SIZE

    buffer.read(sector, size)
    digest.update(buffer.data[:size])
    return digest.hexdigest()


class RAThreeDOHash(
    DeferredHash,
    name='Custom (MD5 of volume header and LaunchMe)',
):
    '''Deferred hash implementing the RetroAchievements hash for 3DO discs.

       See retroachievements_hash() for details.'''
    __slots__ = (
        '__value',
    )

    def __init__(self: Self) -> None:
        self.__value = ''

    def update(self: Self, rom: ROM) -> None:
        if not isinstance(rom, ThreeDODisc):
            raise TypeError('RAThreeDOHash can only hash 3DO disc images')

        self.__value = retroachievements_hash(rom._user_data)

    @property
    def value(self: Self) -> str:
        return self.__value


class ThreeDODisc(
    OpticalROM,
    meta=_OpticalROMMeta,
    base=True,
):
    '''Base class for 3DO disc images.

       The `track01` part and the other tracks hold raw track data. The `fs0` part exposes the Opera filesystem
       on track 1 when its root directory is readable. The `data` part joins the files making up the image in the
       order they are used and supplies the data hashed by the standard hashes.

       RetroArch's database scanner has no serial number detection for 3DO discs, so their libretro ID is always
       the CRC32 of the primary data track for CUE and CHD images, as described for frit.core.rom.optical.base.LibRetroSerial.

       Raises frit.core.types.format.InvalidFormat if the image is not a 3DO disc.'''
    __slots__ = (
        '__disc',
        '__source',
    )

    def __init__(self: Self, path: Path, /, *, skip_container_formats: Collection[str] = (), **kwargs: Any) -> None:
        super().__init__(path, skip_container_formats=skip_container_formats)

        try:
            with retain_opened_file(open_file(path, skip_container_formats=skip_container_formats)) as opened:
                self.__source = self._load(opened)
                self._disc_source = self.__source

                with retain_disc_sources(self.__source):
                    self.__disc = _analyze(self.__source.tracks)
        except (FRITException, KeyError, NotImplementedError, OSError, ValueError) as exc:
            raise InvalidFormat(f'{path} is not a 3DO disc image: {exc}') from exc

        self._parts['raw'] = self.__source.raw

        if self.__source.separate_files:
            for index, (name, stream) in enumerate(self.__source.files.items(), 1):
                self._parts[f'file{index:02}'] = ROMFile(file=stream, name=name)

        self._parts['data'] = ConcatenatedROMPart(tuple(self.__source.files.values()), name='ROM data')

        for track in self.__disc.tracks:
            self._parts[f'track{track.number:02}'] = track

        header = self.volume_header
        try:
            self._parts['fs0'] = OperaFSImage(
                CDUserData(self.__disc.tracks[0]),
                block_size=cast(int, header['block_size']),
                block_count=cast(int, header['block_count']),
                root_block_size=cast(int, header['root_directory_block_size']),
                root_blocks=cast(int, header['root_directory_blocks']),
                root_avatars=cast(tuple[int, ...], header['root_directory_locations']),
            )
        except (OSError, ValueError):
            # A damaged directory does not prevent reading the disc's tracks.
            pass

    @classmethod
    def _load(cls: type[ThreeDODisc], file: FileObjectInfo) -> DiscSource:
        '''Load the tracks of a disc image from a file opened by frit.core.file.open_file().

           Raises ValueError, KeyError, NotImplementedError, OSError, or a FRITException if the file is not a disc
           image in the format of the class.'''
        raise NotImplementedError

    @classmethod
    def _match_format(
        cls: type[ThreeDODisc],
        file: Path | FileObjectInfo,
        *args: Any,
        patches: Sequence[str | Path | Patch] = (),
        autopatch: bool = False,
        skip_container_formats: Collection[str] = (),
        ignore_extensions: bool = False,
        **kwargs: Any,
    ) -> FormatMatch:
        base_match = super()._match_format(
            file,
            skip_container_formats=skip_container_formats,
            ignore_extensions=ignore_extensions,
        )

        if base_match is FormatMatch.UNDETECTABLE:
            return base_match

        try:
            if isinstance(file, Path):
                with open_file(file, skip_container_formats=skip_container_formats) as opened:
                    _analyze(cls._load(opened).tracks)
            else:
                _analyze(cls._load(file).tracks)
        except (FRITException, KeyError, NotImplementedError, OSError, ValueError):
            return FormatMatch.BAD_STRUCTURE

        return FormatMatch.FULL_MATCH if base_match is FormatMatch.EXTENSION_MATCH else FormatMatch.STRUCTURE_MATCH

    @property
    def _hash_data(self: Self) -> ROMPart:
        return self._parts['data']

    @property
    def _user_data(self: Self) -> CDUserData:
        return self.__disc.user_data

    @property
    def _libretro_crc_data(self: Self) -> ROMPart | None:
        # RetroArch uses the largest data track, preferring the earliest of equally large tracks.
        data = [track for track in self.__disc.tracks if track.track_type is not CUETrackType.AUDIO]
        return max(data, key=lambda track: track.size)

    @property
    def serial(self: Self) -> None:
        '''Always None, as 3DO discs carry no serial number.'''
        return None

    @property
    def volume_label(self: Self) -> str:
        '''The volume label from the volume header, which is `CD-ROM` on most discs.'''
        return cast(str, self.__disc.volume_header['volume_label'])

    @property
    def volume_header(self: Self) -> frozendict[str, InfoProp]:
        '''The parsed volume header, as for parse_volume_header().'''
        return self.__disc.volume_header

    @property
    def disc_regions(self: Self) -> frozendict[str, tuple[ROMPart, ...]]:
        return frozendict({
            'whole_disc': tuple(self._parts[f'track{track.number:02}'] for track in self.__disc.tracks),
        })

    @property
    def info(self: Self) -> InfoDict:
        # Mappings are invariant in their key type, so this is not recognized as frozendict[str | int, InfoProp].
        return super().info | {
            'volume_label': self.volume_label,
            'volume_header': cast('InfoProp', self.volume_header),
        }


class ThreeDOTOC(
    ThreeDODisc,
    meta=_OpticalROMMeta,
    name='3DO Interactive Multiplayer Disc Image (cdrdao TOC)',
    id='3do-3do-toc',
    priority=PRIORITY_MULTI_FILE,
    aliases=frozenset({
        '3do-toc',
    }),
    file_extensions=frozenset({
        '.toc',
    }),
    multi_file=True,
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RAThreeDOHash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Disc images described by a cdrdao TOC file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[ThreeDOTOC], file: FileObjectInfo) -> DiscSource:
        return load_toc(file)


class ThreeDOCUE(
    ThreeDODisc,
    meta=_OpticalROMMeta,
    name='3DO Interactive Multiplayer Disc Image (BIN/CUE)',
    id='3do-3do-cue',
    priority=PRIORITY_MULTI_FILE,
    aliases=frozenset({
        '3do-cue',
    }),
    file_extensions=frozenset({
        '.cue',
    }),
    multi_file=True,
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RAThreeDOHash,
    lr_crc=LibRetroSerial,
    converter=optical_converter('cue', '3do-3do', 'nrg', 'toc', 'ccd', 'chd', 'iso', 'isz', 'mds'),
):
    '''3DO disc images in BIN/CUE format.

       CUE sheets are loaded as described for frit.core.rom.optical.base.load_cue(). `file01` and onwards are the files
       named by the CUE sheet, in the order they appear.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[ThreeDOCUE], file: FileObjectInfo) -> DiscSource:
        return load_cue(file)


class ThreeDOCCD(
    ThreeDODisc,
    meta=_OpticalROMMeta,
    name='3DO Interactive Multiplayer Disc Image (CloneCD)',
    id='3do-3do-ccd',
    priority=PRIORITY_MULTI_FILE,
    aliases=frozenset({
        '3do-ccd',
    }),
    file_extensions=frozenset({
        '.ccd',
    }),
    multi_file=True,
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RAThreeDOHash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''3DO disc images in CloneCD (CCD/IMG) format.

       Images are loaded as described for frit.core.rom.optical.base.load_ccd(). `file01` is the IMG file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[ThreeDOCCD], file: FileObjectInfo) -> DiscSource:
        return load_ccd(file)


class ThreeDOMDS(
    ThreeDODisc,
    meta=_OpticalROMMeta,
    name='3DO Interactive Multiplayer Disc Image (MDS/MDF)',
    id='3do-3do-mds',
    priority=PRIORITY_MULTI_FILE,
    aliases=frozenset({
        '3do-mds',
    }),
    file_extensions=frozenset({
        '.mds',
    }),
    multi_file=True,
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RAThreeDOHash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''3DO disc images in Alcohol 120% MDS/MDF format.

       Images are loaded as described for frit.core.rom.optical.base.load_mds(). `file01` is the MDF file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[ThreeDOMDS], file: FileObjectInfo) -> DiscSource:
        return load_mds(file)


class ThreeDONRG(
    ThreeDODisc,
    meta=_OpticalROMMeta,
    name='3DO Interactive Multiplayer Disc Image (Nero NRG)',
    id='3do-3do-nrg',
    aliases=frozenset({
        '3do-nrg',
    }),
    file_extensions=frozenset({
        '.nrg',
    }),
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RAThreeDOHash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Nero Burning ROM CD disc images.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[ThreeDONRG], file: FileObjectInfo) -> DiscSource:
        return load_nrg(file)


class ThreeDOCHD(
    ThreeDODisc,
    meta=_OpticalROMMeta,
    name='3DO Interactive Multiplayer Disc Image (CHD)',
    id='3do-3do-chd',
    aliases=frozenset({
        '3do-chd',
    }),
    file_extensions=frozenset({
        '.chd',
    }),
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RAThreeDOHash,
    lr_crc=LibRetroSerial,
    converter=optical_converter('chd-cd', '3do-3do', 'nrg', 'ccd', 'cue', 'toc', 'iso', 'isz', 'mds', plugin_id='threedo_threedo'),
):
    '''3DO disc images in MAME CHD format, loaded as described for frit.core.rom.optical.base.load_chd().'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[ThreeDOCHD], file: FileObjectInfo) -> DiscSource:
        return load_chd(file)


class ThreeDOCooked(
    ThreeDODisc,
    meta=_OpticalROMMeta,
    name='3DO Interactive Multiplayer Disc Image (Cooked)',
    id='3do-3do-cooked',
    file_extensions=frozenset({'.bin', '.iso'}),
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=RAThreeDOHash,
    lr_crc=LibRetroSerial,
):
    '''3DO disc images stored as a single Mode 1 data track with 2048-byte sectors.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[ThreeDOCooked], file: FileObjectInfo) -> DiscSource:
        return load_iso(file, track_type=CUETrackType.MODE1_2048)

    @property
    def _libretro_crc_data(self: Self) -> ROMPart | None:
        return None


class ThreeDOISO(
    ThreeDODisc,
    meta=_OpticalROMMeta,
    name='3DO Interactive Multiplayer Disc Image (ISO)',
    id='3do-3do-iso',
    aliases=frozenset({
        '3do-iso',
    }),
    file_extensions=frozenset({
        '.bin',
        '.iso',
    }),
    preferred_extension='.iso',
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RAThreeDOHash,
    lr_crc=LibRetroSerial,
    converter=optical_converter('raw', '3do-3do', 'nrg', 'ccd', 'chd', 'cue', 'toc', 'mds', 'isz'),
):
    '''Single raw Mode 1 data track stored in a BIN or ISO file with 2352-byte sectors.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[ThreeDOISO], file: FileObjectInfo) -> DiscSource:
        return load_raw_mode1(file)

    @property
    def _libretro_crc_data(self: Self) -> ROMPart | None:
        # RetroArch only identifies ISO images by serial number, and 3DO discs have no serial number.
        return None


class ThreeDOISZ(
    ThreeDOISO,
    meta=_OpticalROMMeta,
    name='3DO Interactive Multiplayer Disc Image (ISZ)',
    id='3do-3do-isz',
    aliases=frozenset({
        '3do-isz',
    }),
    file_extensions=frozenset({'.isz'}),
    priority=PRIORITY_MULTI_FILE,
    platform=PLATFORM,
    multi_file=True,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RAThreeDOHash,
    lr_crc=LibRetroSerial,
):
    '''UltraISO compressed image of the corresponding disc.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[ThreeDOISZ], file: FileObjectInfo) -> DiscSource:
        return load_isz(file, max_size=isz_capacity(cls.META.media), allow_raw=True)


THREEDO: Final = CompoundROMFormat(
    name='3DO Interactive Multiplayer Disc Image',
    id='3do-3do',
    aliases=frozenset({
        '3do',
    }),
    platform=PLATFORM,
    formats=(
        ThreeDOCUE,
        ThreeDOTOC,
        ThreeDOCCD,
        ThreeDOMDS, ThreeDONRG,
        ThreeDOCHD,
        ThreeDOISO,
        ThreeDOISZ,
        ThreeDOCooked,
    ),
)


#: The formats provided by this module.
FORMATS: Final = (
    THREEDO,
    ThreeDOCCD,
    ThreeDOCHD,
    ThreeDOCooked,
    ThreeDOCUE,
    ThreeDOISO,
    ThreeDOISZ,
    ThreeDOMDS,
    ThreeDONRG,
    ThreeDOTOC,
)
