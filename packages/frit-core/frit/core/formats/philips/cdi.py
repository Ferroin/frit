# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM formats for Philips CD-i disc images.

   Discs are identified by the Disc Label described in chapter III of the CD-i Full Functional Specification (the
   Green Book), which starts at block 16 of track 1. Its first record is a File Structure Volume Descriptor: a record
   type of 1 (standard) or 2 (coded character set) at offset 0, the volume structure standard ID `CD-I ` at offset 0x01,
   the volume structure version 1 at offset 0x06, and a system identifier at offset 0x08 that holds `CD-RTOS` padded
   with spaces on every CD-i disc.'''

from typing import TYPE_CHECKING

from ..platform import Platform
from ...rom.base import CompoundROMFormat
from ...rom.hash import RANotSupported
from ...rom.optical.base import LibRetroDescriptorCRC, LibRetroSerial, OpticalMedia, _OpticalROMMeta
from ...rom.optical.bootable_cd import BootableCD
from ...rom.optical.convert import optical_converter
from ...rom.optical.cue import CUETrackType
from ...types.format import PRIORITY_MULTI_FILE
lazy from ...rom.fs.cdifs import CDiFSImage
lazy from ...rom.optical.base import CDUserData, load_ccd, load_chd, load_cue, load_mds, load_nrg, load_toc

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence
    from pathlib import Path
    from typing import Any, Final, Self

    from ...file import FileObjectInfo
    from ...rom.optical.base import DiscSource
    from ...rom.optical.cue import CUETrack
    from ...types.info import InfoDict


PLATFORM: Final = Platform.PHILIPS_CD_I
#: Track types holding the Mode 2 Form 1 sectors that the Disc Label is recorded in.
_MODE2: Final = frozenset((
    CUETrackType.MODE2_2048,
    CUETrackType.MODE2_2336,
    CUETrackType.MODE2_2352,
    CUETrackType.CDI_2336,
    CUETrackType.CDI_2352,
))
#: Block of track 1 that the Disc Label starts at.
_LABEL_BLOCK: Final = 16
_BLOCK_SIZE: Final = 0x800
_RECORD_TYPES: Final = frozenset((1, 2))
_STANDARD_ID: Final = b'CD-I '
_SYSTEM_ID: Final = b'CD-RTOS'


def _field(label: bytes, offset: int, length: int) -> str:
    '''Return a space-padded text field of the Disc Label without its padding.'''
    return label[offset:offset + length].split(b'\0', 1)[0].decode('latin-1').rstrip(' ')


class CDiDisc(BootableCD, meta=_OpticalROMMeta, base=True):
    '''Base class for Philips CD-i disc images.

       The CD-i filesystem of track 1 is exposed as `fs0`, as described for frit.core.rom.fs.cdifs, unless its Path
       Table or root directory cannot be read.'''
    __slots__ = ()

    def __init__(self: Self, path: Path, /, *, skip_container_formats: Collection[str] = (), **kwargs: Any) -> None:
        super().__init__(path, skip_container_formats=skip_container_formats, **kwargs)

        try:
            self._parts['fs0'] = CDiFSImage(self._data_track)
        except ValueError:
            pass

    @staticmethod
    def _read_label(track: CUETrack) -> bytes:
        '''Return the first File Structure Volume Descriptor of the Disc Label of a track, or raise ValueError.'''
        if track.track_type not in _MODE2:
            raise ValueError('Track 1 is not a Mode 2 data track')

        data = CDUserData(track)
        data.seek(_LABEL_BLOCK * _BLOCK_SIZE)
        label = data.read(_BLOCK_SIZE)

        if (
            len(label) != _BLOCK_SIZE
            or label[0] not in _RECORD_TYPES
            or label[0x01:0x06] != _STANDARD_ID
            or label[0x06] != 1
            or label[0x08:0x28].rstrip(b' \0') != _SYSTEM_ID
        ):
            raise ValueError('Track 1 has no CD-i Disc Label')

        return label

    @classmethod
    def _identify(cls: type[CDiDisc], tracks: Sequence[CUETrack]) -> CUETrack:
        if not tracks or tracks[0].number != 1:
            raise ValueError('The image does not start with track 1')

        cls._read_label(tracks[0])
        return tracks[0]

    @property
    def volume_label(self: Self) -> str:
        '''The volume identifier recorded in the Disc Label.'''
        return _field(self._read_label(self._data_track), 0x28, 32)

    @property
    def application(self: Self) -> str:
        '''The path name of the application that is run when the disc is mounted, from the Disc Label.'''
        return _field(self._read_label(self._data_track), 0x23e, 128)

    @property
    def info(self: Self) -> InfoDict:
        label = self._read_label(self._data_track)
        return super().info | {
            'volume_label': _field(label, 0x28, 32),
            'application': _field(label, 0x23e, 128),
        }


class CDiTOC(
    CDiDisc,
    meta=_OpticalROMMeta,
    name='Philips CD-i Disc Image (cdrdao TOC)',
    id='philips-cd-i-toc',
    priority=PRIORITY_MULTI_FILE,
    file_extensions=frozenset({'.toc'}),
    multi_file=True,
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Philips CD-i disc images described by a cdrdao TOC file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[CDiTOC], file: FileObjectInfo) -> DiscSource:
        return load_toc(file)


class CDiCUE(
    CDiDisc,
    meta=_OpticalROMMeta,
    name='Philips CD-i Disc Image (BIN/CUE)',
    id='philips-cd-i-cue',
    priority=PRIORITY_MULTI_FILE,
    file_extensions=frozenset({'.cue'}),
    multi_file=True,
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroSerial,
    converter=optical_converter('cue', 'philips-cd-i', 'nrg', 'toc', 'ccd', 'chd', 'mds'),
):
    '''Philips CD-i disc images in CUE format.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[CDiCUE], file: FileObjectInfo) -> DiscSource:
        return load_cue(file)


class CDiCCD(
    CDiDisc,
    meta=_OpticalROMMeta,
    name='Philips CD-i Disc Image (CloneCD)',
    id='philips-cd-i-ccd',
    priority=PRIORITY_MULTI_FILE,
    file_extensions=frozenset({'.ccd'}),
    multi_file=True,
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Philips CD-i disc images in CloneCD (CCD/IMG) format.

       Images are loaded as described for frit.core.rom.optical.base.load_ccd(). `file01` is the IMG file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[CDiCCD], file: FileObjectInfo) -> DiscSource:
        return load_ccd(file)


class CDiMDS(
    CDiDisc,
    meta=_OpticalROMMeta,
    name='Philips CD-i Disc Image (MDS/MDF)',
    id='philips-cd-i-mds',
    priority=PRIORITY_MULTI_FILE,
    file_extensions=frozenset({'.mds'}),
    multi_file=True,
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Philips CD-i disc images in Alcohol 120% MDS/MDF format.

       Images are loaded as described for frit.core.rom.optical.base.load_mds(). `file01` is the MDF file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[CDiMDS], file: FileObjectInfo) -> DiscSource:
        return load_mds(file)


class CDiNRG(
    CDiDisc,
    meta=_OpticalROMMeta,
    name='Philips CD-i Disc Image (Nero NRG)',
    id='philips-cd-i-nrg',
    file_extensions=frozenset({'.nrg'}),
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Philips CD-i disc images in Nero Burning ROM NRG format.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[CDiNRG], file: FileObjectInfo) -> DiscSource:
        return load_nrg(file)


class CDiCHD(
    CDiDisc,
    meta=_OpticalROMMeta,
    name='Philips CD-i Disc Image (CHD)',
    id='philips-cd-i-chd',
    file_extensions=frozenset({'.chd'}),
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroSerial,
    converter=optical_converter('chd-cd', 'philips-cd-i', 'nrg', 'ccd', 'cue', 'toc', 'mds', plugin_id='philips_cdi'),
):
    '''Philips CD-i disc images in CHD format.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[CDiCHD], file: FileObjectInfo) -> DiscSource:
        return load_chd(file)


CD_I: Final = CompoundROMFormat(
    name='Philips CD-i Disc Image',
    id='philips-cd-i',
    aliases=frozenset(),
    platform=PLATFORM,
    formats=(CDiCUE, CDiTOC, CDiCCD, CDiMDS, CDiNRG, CDiCHD),
)

FORMATS: Final = (CD_I, CDiCCD, CDiCHD, CDiCUE, CDiMDS, CDiNRG, CDiTOC)
