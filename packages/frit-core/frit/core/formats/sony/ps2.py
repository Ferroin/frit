# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM classes for Sony PlayStation 2 disc images and executables.

   A disc is recognized when it has the structure the PlayStation 2 BIOS needs to boot it:

   - Track 1 is a data track with 2048-byte user data (Mode 1 or Mode 2 for CDs, or 2048-byte sectors for DVDs).
     Other tracks are not used to boot, and may be of any type.
   - Track 1 holds an ISO 9660 filesystem.
   - The root directory holds a SYSTEM.CNF file whose BOOT2 entry names an ELF executable (`\\x7fELF`) present in
     the filesystem.

   File and directory names are matched without regard to ASCII case.
'''

import re
import struct

from dataclasses import dataclass
from typing import TYPE_CHECKING, cast
lazy import hashlib

lazy from pathlib import Path

from ..platform import Platform
from ...rom.base import CompoundROMFormat, ROMFile, ROMFSFile, ROMMedia, ROMTuning
from ...rom.flat import FlatROM
from ...rom.hash import DeferredHash, LibRetroCRC, RANotSupported
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta
from ...rom.header.fields import HeaderFieldMeta
from ...rom.helpers.executable.elf import ELF_MAGIC
from ...rom.optical.base import (
    CD_USER_DATA_SIZE,
    OPTICAL_MEDIA_TYPES,
    CDUserData,
    ConcatenatedROMPart,
    DiscSource,
    LibRetroDescriptorCRC,
    LibRetroSerial,
    OpticalMedia,
    OpticalROM,
    UnscannedImageMixin,
    _OpticalROMMeta,
    load_ccd,
    load_chd,
    load_cue,
    load_iso,
    load_mds,
    load_nrg,
    load_raw_cd,
    load_toc,
)
from ...rom.optical.chd.file import CHDTuning
from ...rom.optical.convert import optical_converter
from ...rom.optical.cue import CUETrack, CUETrackType
from ...rom.optical.retroarch import LibRetroBareImage
from ...struct import FieldType
from ...types.exceptions import FRITException
from ...types.format import PRIORITY_MULTI_FILE
lazy from ._ciso import load_ciso
lazy from .ps1 import _lookup, parse_boot_path, parse_system_config, serial_from_executable
lazy from ...file import open_file, retain_opened_file
lazy from ...rom.fs.iso9660 import ISO9660Image
lazy from ...rom.header.exceptions import BadHeader
lazy from ...rom.helpers.executable.elf import EM_MIPS, ET_EXEC, PT_LOAD, InvalidELF, parse_elf
lazy from ...rom.optical import retroarch
lazy from ...rom.optical.base import retain_disc_sources
lazy from ...rom.optical.block import BlockImage
lazy from ...rom.optical.chd.content import open_chd_file
lazy from ...rom.optical.chd.dvd import CHDDVD
lazy from ...rom.optical.isz import isz_capacity, load_isz
lazy from ...types.format import FormatMatch, InvalidFormat
lazy from ...util import read_exact, stream_lock

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence
    from typing import Any, ClassVar, Final, Self

    from ...file import FileObjectInfo
    from ...file.patch import Patch
    from ...rom.base import ROM, ROMPart
    from ...rom.header.core import BaseHeader
    from ...rom.helpers.executable.elf import ELFHeader, ELFSegment
    from ...types.file import ROBinary
    from ...types.info import InfoDict, InfoProp

PLATFORM: Final = Platform.SONY_PLAYSTATION_2

_MAX_SYSTEM_CNF_SIZE: Final = 0x10_0000
_RA_MAX_SIZE: Final = 64 * 1024 * 1024

# The BDV2 header holds the magic, the block size, the number of blocks on the disc, and an offset that is not used.
_BDV2_HEADER: Final = struct.Struct('<4sIIi')
_BDV2_LSN: Final = struct.Struct('<I')
# PCSX2 records 2048-byte blocks for DVD-ROMs and raw 2352-byte sectors for CD-ROMs.
_BDV2_TRACK_TYPES: Final = frozendict({
    2048: CUETrackType.MODE1_2048,
    2352: CUETrackType.MODE2_2352,
})
_BDV2_CHUNK_SIZE: Final = 0x10_0000

# Track types able to hold a 2048-byte-sector ISO 9660 filesystem.
_DATA_TRACK_TYPES: Final = frozenset((
    CUETrackType.MODE1_2048,
    CUETrackType.MODE1_2352,
    CUETrackType.MODE2_2048,
    CUETrackType.MODE2_2336,
    CUETrackType.MODE2_2352,
))


class NotPlayStation2Disc(FRITException, ValueError):
    '''Raised when a disc image does not have the structure needed to boot on a PlayStation 2.'''
    __slots__ = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class _Disc:
    '''The boot structure of a PlayStation 2 disc.'''
    tracks: tuple[CUETrack, ...]
    filesystem: ISO9660Image
    user_data: CDUserData
    system_config: frozendict[str, str]
    executable_path: tuple[str, ...]


def _analyze(tracks: Sequence[CUETrack]) -> _Disc:
    '''Check that a disc has the structure needed to boot on a PlayStation 2, and parse that structure.

       Raises NotPlayStation2Disc if it does not, or ValueError for malformed filesystems.'''
    if not tracks or tracks[0].number != 1 or tracks[0].track_type not in _DATA_TRACK_TYPES:
        raise NotPlayStation2Disc('Track 1 is not a supported data track')

    user_data = CDUserData(tracks[0])
    filesystem = ISO9660Image(user_data)
    config_file = _lookup(filesystem, ('SYSTEM.CNF',))

    if not isinstance(config_file, ROMFSFile):
        raise NotPlayStation2Disc('SYSTEM.CNF not found')

    if config_file.size > _MAX_SYSTEM_CNF_SIZE:
        raise NotPlayStation2Disc('SYSTEM.CNF is too large')

    config_file.seek(0)
    system_config = parse_system_config(config_file.read())
    boot2 = next((value for key, value in system_config.items() if key.upper() == 'BOOT2'), None)

    if boot2 is None:
        raise NotPlayStation2Disc('SYSTEM.CNF does not name a BOOT2 executable')

    try:
        path = parse_boot_path(boot2)
    except ValueError as exc:
        raise NotPlayStation2Disc(str(exc)) from exc

    executable = _lookup(filesystem, path)

    if not isinstance(executable, ROMFSFile):
        raise NotPlayStation2Disc(f'Boot executable {"\\".join(path)} not found')

    executable.seek(0)

    if executable.read(len(ELF_MAGIC)) != ELF_MAGIC:
        raise NotPlayStation2Disc('Boot executable is not an ELF executable')

    return _Disc(
        tracks=tuple(tracks),
        filesystem=filesystem,
        user_data=user_data,
        system_config=system_config,
        executable_path=path,
    )


def _load_bdv2(file: FileObjectInfo) -> DiscSource:
    '''Load a PCSX2 block dump in BDV2 format, as written by PCSX2's pcsx2/CDVD/OutputIsoFile.cpp.

       The dump is exposed as track 1 of the disc, with the number of blocks given in the header. The block size
       selects the type of the track, and whether the disc is a DVD-ROM, as described for `_BDV2_TRACK_TYPES`. As in
       PCSX2's pcsx2/CDVD/BlockdumpFileReader.cpp, the block offset in the header is ignored, the first record of a
       logical sector number is used if it is recorded more than once, and records of sectors past the end of the
       disc are never read. Reading a sector that is not recorded in the dump raises OSError. The files of the source
       are the dump itself, as the dump does not hold the whole disc.

       Raises ValueError, OSError, or a FRITException if the header is invalid or the records are truncated.'''
    stream = file.file

    with stream_lock(stream):
        size = stream.seek(0, 2)
        stream.seek(0)
        header = stream.read(_BDV2_HEADER.size)

    if len(header) != _BDV2_HEADER.size:
        raise ValueError('Truncated BDV2 header')

    magic, block_size, blocks, _ = _BDV2_HEADER.unpack(header)
    track_type = _BDV2_TRACK_TYPES.get(block_size)

    if magic != b'BDV2' or track_type is None or not blocks:
        raise ValueError('Invalid or unsupported BDV2 header')

    dvd = track_type is CUETrackType.MODE1_2048

    if dvd and blocks * block_size > OPTICAL_MEDIA_TYPES[OpticalMedia.DVD_9].max_size:
        raise ValueError('BDV2 block dump exceeds DVD-9 disc capacity')

    record_size = _BDV2_LSN.size + block_size
    count, remainder = divmod(size - _BDV2_HEADER.size, record_size)

    if remainder:
        raise ValueError('Truncated BDV2 record')

    records: dict[int, int] = {}
    per_chunk = max(1, _BDV2_CHUNK_SIZE // record_size)

    for first in range(0, count, per_chunk):
        number = min(per_chunk, count - first)
        start = _BDV2_HEADER.size + first * record_size

        with stream_lock(stream):
            stream.seek(start)
            chunk = read_exact(stream, number * record_size)

        for index in range(number):
            lsn, = _BDV2_LSN.unpack_from(chunk, index * record_size)
            if lsn < blocks:
                records.setdefault(lsn, start + index * record_size + _BDV2_LSN.size)

    offsets = frozendict(records)

    def read_block(lsn: int) -> bytes:
        offset = offsets.get(lsn)

        if offset is None:
            raise OSError(f'Sector {lsn} is not recorded in the block dump')

        with stream_lock(stream):
            stream.seek(offset)
            return read_exact(stream, block_size)

    name = file.path.name
    image = BlockImage(lambda first, count: map(read_block, range(first, first + count)), block_size=block_size, size=blocks * block_size, name=name)
    track = CUETrack(image, start=0, size=image.size, number=1, track_type=track_type, file_name=name)
    return DiscSource(
        raw=ROMFile(file=file.unpatched_file, name=name),
        files=frozendict({name: stream}),
        separate_files=False,
        tracks=(track,),
        libretro_source=str(file.path),
        lbas=(0,),
        dvd=dvd,
    )


class RAPlayStation2Hash(DeferredHash, name='Custom (MD5 of boot ELF name and contents)'):
    '''PCSX2 hashes the boot ELF basename followed by up to 64 MiB of its contents.'''
    __slots__ = ('__value',)

    def __init__(self: Self) -> None:
        self.__value = ''

    def update(self: Self, rom: ROM) -> None:
        if not isinstance(rom, PlayStation2Disc):
            raise TypeError('RAPlayStation2Hash can only hash PlayStation 2 disc images')

        self.__value = rom._retroachievements_hash()

    @property
    def value(self: Self) -> str:
        return self.__value


class PlayStation2Disc(
    OpticalROM,
    meta=_OpticalROMMeta,
    base=True,
):
    '''Base class for PlayStation 2 disc images.

       In addition to the parts required by OpticalROM, `track01` is the ISO 9660 filesystem of track 1, and any
       other tracks are the raw track data. The `data` part is the data of the files making up the image, joined
       in the order they are used.

       Raises frit.core.types.format.InvalidFormat if the image is not a bootable PlayStation 2 disc.'''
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
            raise InvalidFormat(f'{path} is not a PlayStation 2 disc image: {exc}') from exc

        self._parts['raw'] = self.__source.raw

        if self.__source.separate_files:
            for index, (name, stream) in enumerate(self.__source.files.items(), 1):
                self._parts[f'file{index:02}'] = ROMFile(file=stream, name=name)

        self._parts['data'] = ConcatenatedROMPart(tuple(self.__source.files.values()), name='ROM data')
        self._parts['fs0'] = self.__disc.filesystem

        for track in self.__disc.tracks:
            self._parts[f'track{track.number:02}'] = self.__disc.filesystem if track.number == 1 else track

    @classmethod
    def _load(cls: type[PlayStation2Disc], file: FileObjectInfo) -> DiscSource:
        '''Load the tracks of a disc image from a file opened by frit.core.file.open_file().

           Raises ValueError, KeyError, NotImplementedError, OSError, or a FRITException if the file is not a disc
           image in the format of the class.'''
        raise NotImplementedError

    @classmethod
    def _match_format(
        cls: type[PlayStation2Disc],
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

    def _retroachievements_hash(self: Self) -> str:
        '''Return the PCSX2 boot ELF hash, or an empty string when the ELF cannot be read.'''
        path = self.__disc.executable_path
        executable = _lookup(self.filesystem, path)

        if not isinstance(executable, ROMFSFile):
            return ''

        digest = hashlib.md5(path[-1].encode('latin-1'), usedforsecurity=False)
        remaining = min(executable.size, _RA_MAX_SIZE)

        try:
            with stream_lock(executable):
                position = executable.tell()
                try:
                    executable.seek(0)
                    while remaining:
                        block = read_exact(executable, min(remaining, 1024 * 1024))
                        digest.update(block)
                        remaining -= len(block)
                finally:
                    executable.seek(position)
        except OSError:
            return ''

        return digest.hexdigest()

    @property
    def _hash_data(self: Self) -> ROMPart:
        return self._parts['data']

    @property
    def _libretro_serial(self: Self) -> str | None:
        # RetroArch scans the data as it is stored, rather than parsing SYSTEM.CNF. LibRetroSerial adds the disc suffix.
        return retroarch.disc_serial(self.__source, self.path.name)

    @property
    def _libretro_source(self: Self) -> str:
        return self.__source.libretro_source

    @property
    def _libretro_crc_data(self: Self) -> ROMPart | None:
        return retroarch.disc_crc_data(self.__source, self.path.name)

    @property
    def filesystem(self: Self) -> ISO9660Image:
        '''The ISO 9660 filesystem of track 1.'''
        return self.__disc.filesystem

    @property
    def serial(self: Self) -> str | None:
        '''The disc serial number derived from the name of the boot executable, as for serial_from_executable().'''
        return serial_from_executable(self.__disc.executable_path[-1])

    @property
    def disc_regions(self: Self) -> frozendict[str, tuple[ROMPart, ...]]:
        return frozendict({
            'whole_disc': tuple(self._parts[f'track{track.number:02}'] for track in self.__disc.tracks),
        })

    @property
    def boot_executable(self: Self) -> str:
        '''The path of the boot executable within the filesystem, as named in SYSTEM.CNF, without a version number.'''
        return '\\'.join(self.__disc.executable_path)

    @property
    def system_config(self: Self) -> frozendict[str, str]:
        '''The entries of the SYSTEM.CNF file, as parsed by parse_system_config().'''
        return self.__disc.system_config

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'boot_executable': self.boot_executable,
            'system_config': cast('InfoProp', self.system_config),
        }


class PlayStation2TOC(
    PlayStation2Disc,
    meta=_OpticalROMMeta,
    name='Sony PlayStation 2 Disc Image (cdrdao TOC)',
    id='sony-playstation-2-toc',
    priority=PRIORITY_MULTI_FILE,
    aliases=frozenset({
        'sony-ps2-toc',
        'ps2-toc',
    }),
    file_extensions=frozenset({
        '.toc',
    }),
    multi_file=True,
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RAPlayStation2Hash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Disc images described by a cdrdao TOC file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[PlayStation2TOC], file: FileObjectInfo) -> DiscSource:
        return load_toc(file)


class PlayStation2CUE(
    PlayStation2Disc,
    meta=_OpticalROMMeta,
    name='Sony PlayStation 2 Disc Image (BIN/CUE)',
    id='sony-playstation-2-cue',
    priority=PRIORITY_MULTI_FILE,
    aliases=frozenset({
        'sony-ps2-cue',
        'ps2-cue',
    }),
    file_extensions=frozenset({
        '.cue',
    }),
    multi_file=True,
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RAPlayStation2Hash,
    lr_crc=LibRetroSerial,
    converter=optical_converter('cue', 'sony-playstation-2', 'nrg', 'toc', 'ccd', 'chd', 'chd-cd', 'cso', 'iso', 'isz', 'mds', 'zso'),
):
    '''PlayStation 2 CD-ROM disc images in BIN/CUE format.

       The files named by the CUE sheet are found relative to the directory containing it, including within the
       same archive when the CUE sheet is an archive member. The CUE sheet is read as UTF-8, or as Latin-1 if it is
       not valid UTF-8. `file01` and onwards are the files named by the CUE sheet, in the order they appear.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[PlayStation2CUE], file: FileObjectInfo) -> DiscSource:
        return load_cue(file)


class PlayStation2CCD(
    PlayStation2Disc,
    meta=_OpticalROMMeta,
    name='Sony PlayStation 2 Disc Image (CloneCD)',
    id='sony-playstation-2-ccd',
    priority=PRIORITY_MULTI_FILE,
    aliases=frozenset({
        'sony-ps2-ccd',
        'ps2-ccd',
    }),
    file_extensions=frozenset({
        '.ccd',
    }),
    multi_file=True,
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RAPlayStation2Hash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''PlayStation 2 CD-ROM disc images in CloneCD (CCD/IMG) format.

       Images are loaded as described for frit.core.rom.optical.base.load_ccd(). `file01` is the IMG file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[PlayStation2CCD], file: FileObjectInfo) -> DiscSource:
        return load_ccd(file)


class _PlayStation2DescribedDisc(PlayStation2Disc, meta=_OpticalROMMeta, base=True):
    __slots__ = ()

    @property
    def media(self: Self) -> OpticalMedia:
        source = self._disc_source
        assert source is not None

        if not source.dvd:
            return OpticalMedia.CD

        size = source.tracks[0].size
        return OpticalMedia.DVD_5 if size <= OPTICAL_MEDIA_TYPES[OpticalMedia.DVD_5].max_size else OpticalMedia.DVD_9


class PlayStation2BDV2(
    _PlayStation2DescribedDisc,
    meta=_OpticalROMMeta,
    name='Sony PlayStation 2 Disc Image (PCSX2 BDV2 Block Dump)',
    id='sony-playstation-2-bdv2',
    aliases=frozenset({
        'sony-ps2-bdv2',
        'ps2-bdv2',
    }),
    file_extensions=frozenset({
        '.dump',
    }),
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
        OpticalMedia.DVD_5,
        OpticalMedia.DVD_9,
    ),
    ra_hash=RAPlayStation2Hash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''PlayStation 2 block dumps in PCSX2's BDV2 format, holding the sectors PCSX2 read from a disc while running it.

       Images are loaded as described for _load_bdv2(). Reading a sector of `track01` that is not recorded in the
       dump raises OSError. Since the dump does not hold the whole disc, the `data` part is the dump itself, the
       standard digests are computed over it, and no individual components are hashed. RetroArch's database scanner
       does not decode block dumps, so the libretro ID is the CRC32 of the whole file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[PlayStation2BDV2], file: FileObjectInfo) -> DiscSource:
        return _load_bdv2(file)

    @property
    def _conversion_source(self: Self) -> DiscSource | None:
        return None

    @property
    def _hash_disc_sources(self: Self) -> tuple[DiscSource, ...]:
        return ()

    @property
    def _hash_components(self: Self) -> Mapping[str, ROBinary]:
        return {}


class PlayStation2MDS(
    _PlayStation2DescribedDisc,
    meta=_OpticalROMMeta,
    name='Sony PlayStation 2 Disc Image (MDS/MDF)',
    id='sony-playstation-2-mds',
    priority=PRIORITY_MULTI_FILE,
    aliases=frozenset({
        'sony-ps2-mds',
        'ps2-mds',
    }),
    file_extensions=frozenset({
        '.mds',
    }),
    multi_file=True,
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
        OpticalMedia.DVD_5,
        OpticalMedia.DVD_9,
    ),
    ra_hash=RAPlayStation2Hash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''PlayStation 2 CD-ROM and DVD-ROM disc images in Alcohol 120% MDS/MDF format.

       Images are loaded as described for frit.core.rom.optical.base.load_mds(). `file01` is the MDF file. The medium
       recorded in the MDS file selects between CD-ROM and DVD-ROM, and the layer count of DVD-ROMs is estimated from
       the size of track 1.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[PlayStation2MDS], file: FileObjectInfo) -> DiscSource:
        source = load_mds(file, dvd=None)

        if source.dvd and source.tracks[0].size > OPTICAL_MEDIA_TYPES[OpticalMedia.DVD_9].max_size:
            raise ValueError('DVD image exceeds disc capacity')

        return source


class PlayStation2NRG(
    _PlayStation2DescribedDisc,
    meta=_OpticalROMMeta,
    name='Sony PlayStation 2 Disc Image (Nero NRG)',
    id='sony-playstation-2-nrg',
    aliases=frozenset({
        'sony-ps2-nrg',
        'ps2-nrg',
    }),
    file_extensions=frozenset({
        '.nrg',
    }),
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
        OpticalMedia.DVD_5,
        OpticalMedia.DVD_9,
    ),
    ra_hash=RAPlayStation2Hash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Nero Burning ROM CD or DVD disc images.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[PlayStation2NRG], file: FileObjectInfo) -> DiscSource:
        return load_nrg(file, dvd=None)


class PlayStation2CHD(
    PlayStation2Disc,
    meta=_OpticalROMMeta,
    name='Sony PlayStation 2 Disc Image (CHD)',
    id='sony-playstation-2-chd',
    aliases=frozenset({
        'sony-ps2-chd',
        'ps2-chd',
    }),
    file_extensions=frozenset({
        '.chd',
    }),
    platform=PLATFORM,
    media_types=(
        OpticalMedia.DVD_5,
        OpticalMedia.DVD_9,
    ),
    ra_hash=RAPlayStation2Hash,
    lr_crc=LibRetroSerial,
    tuning=ROMTuning(chd=CHDTuning(hash_window_bytes=4 * 1024 * 1024, hunks_per_thread=128)),
    converter=optical_converter(
        'chd-dvd', 'sony-playstation-2', 'nrg', 'ccd', 'chd-cd', 'cso', 'cue', 'toc', 'iso', 'isz', 'mds', 'zso', plugin_id='sony_ps2',
    ),
):
    '''PlayStation 2 DVD-ROM disc images in MAME CHD format, as created by `chdman createdvd`.

       Layer count is estimated from decoded size.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[PlayStation2CHD], file: FileObjectInfo) -> DiscSource:
        view = open_chd_file(file, tuning=cls.META.tuning.chd)

        if not isinstance(view, CHDDVD):
            raise ValueError('CHD is not a DVD-style PlayStation 2 image')

        size = view.seek(0, 2)

        if not 0 < size <= OPTICAL_MEDIA_TYPES[OpticalMedia.DVD_9].max_size:
            raise ValueError('DVD image exceeds disc capacity or is empty')

        track = CUETrack(view, start=0, size=size, number=1, track_type=CUETrackType.MODE1_2048, file_name=file.path.name)
        return DiscSource(
            raw=ROMFile(file=file.unpatched_file, name=file.path.name),
            files=frozendict({file.path.name: view}),
            separate_files=False,
            tracks=(track,),
            libretro_source=str(file.path),
            lbas=(0,),
            chd=view.chd,
            exact=True,
        )

    @property
    def media(self: Self) -> OpticalMedia:
        size = self.filesystem.size
        return OpticalMedia.DVD_5 if size <= OPTICAL_MEDIA_TYPES[OpticalMedia.DVD_5].max_size else OpticalMedia.DVD_9


class PlayStation2CHDCD(
    PlayStation2Disc,
    meta=_OpticalROMMeta,
    name='Sony PlayStation 2 Disc Image (CD-style CHD)',
    id='sony-playstation-2-chd-cd',
    aliases=frozenset({
        'sony-ps2-chd-cd',
        'ps2-chd-cd',
    }),
    file_extensions=frozenset({
        '.chd',
    }),
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RAPlayStation2Hash,
    lr_crc=LibRetroSerial,
    converter=optical_converter(
        'chd-cd', 'sony-playstation-2', 'nrg', 'ccd', 'chd', 'cso', 'cue', 'toc', 'iso', 'isz', 'mds', 'zso', plugin_id='sony_ps2',
    ),
):
    '''PlayStation 2 CD-ROM disc images in MAME CHD format, as created by `chdman createcd`.

       The `data` part is the track data as `chdman extractcd` would write it, with one BIN file per track.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[PlayStation2CHDCD], file: FileObjectInfo) -> DiscSource:
        return load_chd(file)


class PlayStation2ISO(
    PlayStation2Disc,
    meta=_OpticalROMMeta,
    name='Sony PlayStation 2 Disc Image (ISO)',
    id='sony-playstation-2-iso',
    aliases=frozenset({
        'sony-ps2-iso',
        'ps2-iso',
    }),
    file_extensions=frozenset({
        '.iso',
    }),
    platform=PLATFORM,
    media_types=(
        OpticalMedia.DVD_5,
        OpticalMedia.DVD_9,
    ),
    ra_hash=RAPlayStation2Hash,
    lr_crc=LibRetroBareImage,
    converter=optical_converter('iso', 'sony-playstation-2', 'nrg', 'ccd', 'chd', 'chd-cd', 'cso', 'cue', 'toc', 'mds', 'zso', 'isz'),
):
    '''PlayStation 2 disc images in ISO format, holding only track 1 with 2048-byte sectors.

       Images are loaded as described for frit.core.rom.optical.base.load_iso(). CD-ROM images dumped as 2048-byte
       sectors are reported as single-layer DVD-ROMs because ISO images carry no media metadata. RetroArch
       identifies images with the `.iso` extension only by serial number, so their libretro ID is `Not Supported` when it
       detects none, and others by the CRC32 of the file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[PlayStation2ISO], file: FileObjectInfo) -> DiscSource:
        source = load_iso(file, track_type=CUETrackType.MODE1_2048)

        if not 0 < source.tracks[0].size <= OPTICAL_MEDIA_TYPES[OpticalMedia.DVD_9].max_size:
            raise ValueError('ISO image exceeds DVD-9 disc capacity or is empty')

        return source

    @property
    def media(self: Self) -> OpticalMedia:
        size = self.filesystem.size
        return OpticalMedia.DVD_5 if size <= OPTICAL_MEDIA_TYPES[OpticalMedia.DVD_5].max_size else OpticalMedia.DVD_9


class PlayStation2ISZ(
    UnscannedImageMixin,
    PlayStation2ISO,
    meta=_OpticalROMMeta,
    name='Sony PlayStation 2 Disc Image (ISZ)',
    id='sony-playstation-2-isz',
    aliases=frozenset({
        'sony-ps2-isz',
        'ps2-isz',
    }),
    file_extensions=frozenset({'.isz'}),
    priority=PRIORITY_MULTI_FILE,
    platform=PLATFORM,
    multi_file=True,
    media_types=(
        OpticalMedia.DVD_5,
        OpticalMedia.DVD_9,
    ),
    ra_hash=RAPlayStation2Hash,
    lr_crc=LibRetroDescriptorCRC,
    libretro_derived_id=LibRetroSerial,
):
    '''UltraISO compressed image of the corresponding disc.

       RetroArch's database scanner does not decode ISZ images, so the libretro ID is the CRC32 of the ISZ file.
       The derived libretro ID is that of the disc.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[PlayStation2ISZ], file: FileObjectInfo) -> DiscSource:
        return load_isz(file, max_size=isz_capacity(cls.META.media))


class PlayStation2CSO(
    PlayStation2Disc,
    meta=_OpticalROMMeta,
    name='Sony PlayStation 2 Disc Image (CSO)',
    id='sony-playstation-2-cso',
    aliases=frozenset({
        'sony-ps2-cso',
        'ps2-cso',
    }),
    file_extensions=frozenset({
        '.cso',
    }),
    platform=PLATFORM,
    media_types=(
        OpticalMedia.DVD_5,
        OpticalMedia.DVD_9,
    ),
    ra_hash=RAPlayStation2Hash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''PlayStation 2 disc images in CSO (CISO) format, holding a compressed ISO image of track 1.

       Images are loaded as described for frit.core.formats.sony._ciso.load_ciso(). Media types are reported as for
       ISO images. RetroArch's database scanner does not decode CSO images, so the libretro ID is the CRC32 of the
       whole file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[PlayStation2CSO], file: FileObjectInfo) -> DiscSource:
        return load_ciso(file, max_size=OPTICAL_MEDIA_TYPES[OpticalMedia.DVD_9].max_size)

    @property
    def media(self: Self) -> OpticalMedia:
        size = self.filesystem.size
        return OpticalMedia.DVD_5 if size <= OPTICAL_MEDIA_TYPES[OpticalMedia.DVD_5].max_size else OpticalMedia.DVD_9


class PlayStation2ZSO(
    PlayStation2Disc,
    meta=_OpticalROMMeta,
    name='Sony PlayStation 2 Disc Image (ZSO)',
    id='sony-playstation-2-zso',
    aliases=frozenset({
        'sony-ps2-zso',
        'ps2-zso',
    }),
    file_extensions=frozenset({
        '.zso',
    }),
    platform=PLATFORM,
    media_types=(
        OpticalMedia.DVD_5,
        OpticalMedia.DVD_9,
    ),
    ra_hash=RAPlayStation2Hash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''PlayStation 2 disc images in ZSO (ZISO) format: the CSO layout with LZ4 blocks.

       Images are loaded as described for frit.core.formats.sony._ciso.load_ciso(). Media types are reported as for
       ISO images. RetroArch's database scanner does not decode ZSO images, so the libretro ID is the CRC32 of the
       whole file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[PlayStation2ZSO], file: FileObjectInfo) -> DiscSource:
        return load_ciso(file, max_size=OPTICAL_MEDIA_TYPES[OpticalMedia.DVD_9].max_size, lz4=True)

    @property
    def media(self: Self) -> OpticalMedia:
        size = self.filesystem.size
        return OpticalMedia.DVD_5 if size <= OPTICAL_MEDIA_TYPES[OpticalMedia.DVD_5].max_size else OpticalMedia.DVD_9


class _PlayStation2Raw(PlayStation2Disc, meta=_OpticalROMMeta, base=True):
    '''Shared reader for bare CD images with raw sectors.'''
    __slots__ = ()

    sector_size: ClassVar[int]

    @classmethod
    def _load(cls: type[_PlayStation2Raw], file: FileObjectInfo) -> DiscSource:
        size = cls.sector_size
        # PCSX2 also tries a fixed 150 * 2048 byte prefix for full raw sectors.
        starts = (0,) if size == 2336 else (0, 150 * CD_USER_DATA_SIZE, 150 * size)

        for start in starts:
            try:
                source = load_raw_cd(file, sector_size=size, start=start)
            except ValueError:
                continue
            data = CDUserData(source.tracks[0])
            data.seek(16 * CD_USER_DATA_SIZE + 1)
            if data.read(5) == b'CD001':
                return source

        raise NotPlayStation2Disc(f'No ISO 9660 volume in {size}-byte sectors')


class PlayStation2Raw2336(
    _PlayStation2Raw,
    meta=_OpticalROMMeta,
    name='Sony PlayStation 2 Disc Image (Raw 2336)',
    id='sony-playstation-2-raw2336',
    file_extensions=frozenset({'.bin', '.img', '.iso', '.mdf'}),
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=RAPlayStation2Hash,
    lr_crc=LibRetroBareImage,
):
    '''A descriptorless PlayStation 2 CD image with 2336-byte sectors.'''
    __slots__ = ()
    sector_size = 2336


class PlayStation2Raw2352(
    _PlayStation2Raw,
    meta=_OpticalROMMeta,
    name='Sony PlayStation 2 Disc Image (Raw 2352)',
    id='sony-playstation-2-raw2352',
    file_extensions=frozenset({'.bin', '.img', '.iso', '.mdf'}),
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=RAPlayStation2Hash,
    lr_crc=LibRetroBareImage,
):
    '''A descriptorless PlayStation 2 CD image with 2352-byte sectors.'''
    __slots__ = ()
    sector_size = 2352


class PlayStation2Raw2448(
    _PlayStation2Raw,
    meta=_OpticalROMMeta,
    name='Sony PlayStation 2 Disc Image (Raw 2448)',
    id='sony-playstation-2-raw2448',
    file_extensions=frozenset({'.bin', '.img', '.iso', '.mdf'}),
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=RAPlayStation2Hash,
    lr_crc=LibRetroBareImage,
):
    '''A descriptorless PlayStation 2 CD image with 2448-byte sectors.'''
    __slots__ = ()
    sector_size = 2448


# GNU binutils' MIPS machine mask and R5900 machine value.
_MIPS_MACHINE_MASK: Final = 0x00FF_0000
_MIPS_R5900: Final = 0x0092_0000
_EE_RAM_START: Final = 0x0008_0000
_EE_RAM_END: Final = 0x0200_0000
_EE_SCRATCHPAD_START: Final = 0x7000_0000
_EE_SCRATCHPAD_END: Final = 0x7000_4000

# ps2-packer places a compressor signature, PackedELF address and five NOPs before its entry point.
_PACKER_PREFIX: Final = struct.Struct('<4sI20s')
_PACKER_SIGNATURES: Final = frozenset((b'LZMA', b'LZO1', b'NULL', b'ZLIB', b'\xff\xffO1'))


def _in_ee_memory(segment: ELFSegment) -> bool:
    start = segment.virtual_address
    end = start + segment.memory_size
    return (_EE_RAM_START <= start < _EE_RAM_END and end <= _EE_RAM_END
            or _EE_SCRATCHPAD_START <= start < _EE_SCRATCHPAD_END and end <= _EE_SCRATCHPAD_END)


def _has_packer_stub(file: ROBinary, offset: int, segments: tuple[ELFSegment, ...]) -> bool:
    read = read_exact
    with stream_lock(file):
        position = file.tell()
        try:
            file.seek(offset)
            prefix = read(file, _PACKER_PREFIX.size)
        except OSError:
            return False
        finally:
            file.seek(position)

    signature, packed_base, nops = _PACKER_PREFIX.unpack(prefix)
    return (signature in _PACKER_SIGNATURES and nops == bytes(len(nops)) and _EE_RAM_START <= packed_base < _EE_RAM_END
            and any(segment.file_offset(packed_base) is not None for segment in segments))


def _elf_entry_point(header: BaseHeader) -> int:
    return cast('PlayStation2ELFHeader', header).elf.entry_point


def _elf_load_segments(header: BaseHeader) -> tuple[ELFSegment, ...]:
    return cast('PlayStation2ELFHeader', header).load_segments


class PlayStation2ELFHeader(
    FixedHeader,
    name='PlayStation 2 ELF header',
    regex=re.compile(re.escape(ELF_MAGIC) + rb'.{48}', re.DOTALL),
    fields=(HeaderFieldMeta(name='ELF header', type=FieldType.FIXED_STRING, size=0x34),),
    data=(
        HeaderDataMeta(name='Entry Point', parser=_elf_entry_point),
        HeaderDataMeta(name='Load Segments', parser=_elf_load_segments),
    ),
):
    '''ELF header and load segments of an Emotion Engine executable.'''
    __slots__ = ('_elf', '_load_segments')

    @property
    def elf(self: Self) -> ELFHeader:
        '''Parsed ELF header, including every program header.'''
        return self._elf

    @property
    def load_segments(self: Self) -> tuple[ELFSegment, ...]:
        '''Segments loaded into Emotion Engine memory.'''
        return self._load_segments

    def _init_header(self: Self, file: ROBinary) -> None:
        with stream_lock(file):
            super()._init_header(file)

        try:
            elf = parse_elf(file)
        except InvalidELF as error:
            raise BadHeader(str(error)) from error

        if (elf.bits, elf.byte_order, elf.type, elf.machine) != (32, 'little', ET_EXEC, EM_MIPS):
            raise BadHeader('Expected a 32-bit little-endian MIPS executable')
        if elf.entry_point % 4:
            raise BadHeader('Emotion Engine entry point is not word-aligned')

        load_segments = tuple(segment for segment in elf.segments if segment.type == PT_LOAD)
        if any(segment.memory_size and not _in_ee_memory(segment) for segment in load_segments):
            raise BadHeader('ELF load segment lies outside Emotion Engine memory')

        for segment in load_segments:
            if segment.file_offset(elf.entry_point, 4) is None:
                continue
            if elf.flags & _MIPS_MACHINE_MASK == _MIPS_R5900:
                break
            if elf.flags == 0:
                stub = segment.file_offset(elf.entry_point - _PACKER_PREFIX.size, _PACKER_PREFIX.size + 4)
                if stub is not None and _has_packer_stub(file, stub, load_segments):
                    break
        else:
            raise BadHeader('ELF has no identifiable Emotion Engine entry point')

        self._elf = elf
        self._load_segments = load_segments


class PlayStation2ELF(
    FlatROM,
    name='Sony PlayStation 2 Executable (ELF)',
    id='sony-playstation-2-elf',
    file_extensions=frozenset({'.elf'}),
    platform=PLATFORM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    headers=(PlayStation2ELFHeader,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''A standalone Emotion Engine executable in ELF format.'''
    __slots__ = ()


_ET_SCE_IOPRELEXEC: Final = 0xff80
_ET_SCE_IOPRELEXEC2: Final = 0xff81
_PT_SCE_IOPMOD: Final = 0x7000_0080
_IOPMOD_STRUCT: Final = struct.Struct('<6IH')


def _irx_entry_point(header: BaseHeader) -> int:
    return cast(PlayStation2IRXHeader, header).elf.entry_point


def _irx_module_name(header: BaseHeader) -> str:
    return cast(PlayStation2IRXHeader, header).module_name


def _irx_module_version(header: BaseHeader) -> int | None:
    return cast(PlayStation2IRXHeader, header).module_version


class PlayStation2IRXHeader(
    FixedHeader,
    name='PlayStation 2 IRX header',
    regex=re.compile(re.escape(ELF_MAGIC) + rb'.{48}', re.DOTALL),
    fields=(HeaderFieldMeta(name='ELF header', type=FieldType.FIXED_STRING, size=0x34),),
    data=(
        HeaderDataMeta(name='Entry Point', parser=_irx_entry_point),
        HeaderDataMeta(name='Module Name', parser=_irx_module_name),
        HeaderDataMeta(name='Module Version', parser=_irx_module_version),
    ),
):
    '''ELF header and optional IOPMOD metadata of a PlayStation 2 IOP module.'''
    __slots__ = ('_elf', '_module_name', '_module_version')

    @property
    def elf(self: Self) -> ELFHeader:
        '''Parsed ELF header, including every program header.'''
        return self._elf

    @property
    def module_name(self: Self) -> str:
        '''Module name from the IOPMOD segment, or empty if absent.'''
        return self._module_name

    @property
    def module_version(self: Self) -> int | None:
        '''Module version from the IOPMOD segment, or None if absent.'''
        return self._module_version

    def _init_header(self: Self, file: ROBinary) -> None:
        with stream_lock(file):
            super()._init_header(file)

        try:
            elf = parse_elf(file)
        except InvalidELF as error:
            raise BadHeader(str(error)) from error

        if (elf.bits, elf.byte_order, elf.machine) != (32, 'little', EM_MIPS):
            raise BadHeader('Expected a 32-bit little-endian MIPS ELF module')
        if elf.type not in (_ET_SCE_IOPRELEXEC, _ET_SCE_IOPRELEXEC2):
            raise BadHeader('Expected a Sony IOP relocatable executable type')

        module_name = ''
        module_version: int | None = None
        for segment in elf.segments:
            if segment.type == _PT_SCE_IOPMOD and segment.file_size >= _IOPMOD_STRUCT.size:
                with stream_lock(file):
                    file.seek(segment.offset)
                    raw = file.read(min(segment.file_size, 0x200))
                if len(raw) >= _IOPMOD_STRUCT.size:
                    *_, module_version = _IOPMOD_STRUCT.unpack_from(raw, 0)
                    module_name = raw[_IOPMOD_STRUCT.size:].split(b'\0', 1)[0].decode('ascii', errors='replace').strip()
                break

        self._elf = elf
        self._module_name = module_name
        self._module_version = module_version


class PlayStation2IRX(
    FlatROM,
    name='Sony PlayStation 2 IOP Module (IRX)',
    id='sony-playstation-2-irx',
    file_extensions=frozenset({'.irx'}),
    platform=PLATFORM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    headers=(PlayStation2IRXHeader,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''A PlayStation 2 I/O Processor relocatable module in IRX format.'''
    __slots__ = ()


PLAYSTATION_2: Final = CompoundROMFormat(
    name='Sony PlayStation 2 Disc Image',
    id='sony-playstation-2',
    aliases=frozenset({
        'ps2',
        'sony-ps2',
    }),
    platform=PLATFORM,
    formats=(
        PlayStation2CUE,
        PlayStation2TOC,
        PlayStation2CCD,
        PlayStation2MDS, PlayStation2NRG,
        PlayStation2CHD,
        PlayStation2CHDCD,
        PlayStation2ISO,
        PlayStation2ISZ,
        PlayStation2Raw2336,
        PlayStation2Raw2352,
        PlayStation2Raw2448,
        PlayStation2CSO,
        PlayStation2ZSO,
        PlayStation2BDV2,
    ),
)


#: The formats provided by this module.
FORMATS: Final = (
    PLAYSTATION_2,
    PlayStation2BDV2,
    PlayStation2CCD,
    PlayStation2CHD,
    PlayStation2CHDCD,
    PlayStation2CSO,
    PlayStation2CUE,
    PlayStation2ELF,
    PlayStation2IRX,
    PlayStation2ISO,
    PlayStation2ISZ,
    PlayStation2MDS,
    PlayStation2NRG,
    PlayStation2Raw2336,
    PlayStation2Raw2352,
    PlayStation2Raw2448,
    PlayStation2TOC,
    PlayStation2ZSO,
)
