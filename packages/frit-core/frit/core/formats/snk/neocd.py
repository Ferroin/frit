# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM formats for SNK Neo Geo CD disc images.'''

from typing import TYPE_CHECKING
lazy import hashlib

from ..platform import Platform
from ...rom.base import CompoundROMFormat
from ...rom.optical.base import LibRetroDescriptorCRC, LibRetroSerial, OpticalMedia, _OpticalROMMeta
from ...rom.optical.bootable_cd import BootableCD, BootableCDHash
from ...rom.optical.convert import optical_converter
from ...rom.optical.cue import CUETrackType
from ...types.format import PRIORITY_MULTI_FILE
lazy from ...rom.base import ROMFSFile
lazy from ...rom.fs.iso9660 import ISO9660Image
lazy from ...rom.optical.base import CDUserData, load_ccd, load_chd, load_cue, load_mds, load_nrg, load_toc

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence
    from pathlib import Path
    from typing import Any, Final, Self

    from ...file import FileObjectInfo
    from ...rom.optical.base import DiscSource
    from ...rom.optical.cue import CUETrack


PLATFORM: Final = Platform.SNK_NEO_GEO_CD
_MODE1: Final = frozenset((CUETrackType.MODE1_2048, CUETrackType.MODE1_2352))


class NeoGeoCDDisc(BootableCD, meta=_OpticalROMMeta, base=True):
    '''Base class for SNK Neo Geo CD disc images.'''
    __slots__ = ()

    def __init__(self: Self, path: Path, /, *, skip_container_formats: Collection[str] = (), **kwargs: Any) -> None:
        super().__init__(path, skip_container_formats=skip_container_formats, **kwargs)
        self._parts['fs0'] = ISO9660Image(CDUserData(self._data_track))

    @classmethod
    def _identify(cls: type[NeoGeoCDDisc], tracks: Sequence[CUETrack]) -> CUETrack:
        if not tracks or tracks[0].number != 1 or tracks[0].track_type not in _MODE1:
            raise ValueError('Track 1 is not a Mode 1 data track')

        track = tracks[0]
        filesystem = ISO9660Image(CDUserData(track))
        if not any(name.upper() == 'IPL.TXT' and isinstance(entry, ROMFSFile) for name, entry in filesystem.children.items()):
            raise ValueError('Track 1 has no Neo Geo CD startup file')

        return track

    def _ra_digest(self: Self) -> str:
        # rcheevos hashes the PRG files in the order listed in the first 1023 bytes of IPL.TXT.
        files = {name.upper(): entry for name, entry in ISO9660Image(CDUserData(self._data_track)).children.items()}
        ipl = files['IPL.TXT']
        if not isinstance(ipl, ROMFSFile):
            return 'Hashing failed: Not a NeoGeo CD game disc'

        digest = hashlib.md5(usedforsecurity=False)
        for line in ipl.read(1023).split(b'\0', 1)[0].split(b'\x1a', 1)[0].splitlines():
            name = line.split(b',', 1)[0].decode('ascii', 'replace').upper()
            if name.endswith('.PRG'):
                entry = files.get(name)
                if not isinstance(entry, ROMFSFile):
                    return f'Hashing failed: Could not read {name[:16]}'

                while chunk := entry.read(65536):
                    digest.update(chunk)
                entry.seek(0)

        return digest.hexdigest()


class NeoGeoCDTOC(
    NeoGeoCDDisc,
    meta=_OpticalROMMeta,
    name='SNK Neo Geo CD Disc Image (cdrdao TOC)',
    id='snk-neo-geo-cd-toc',
    priority=PRIORITY_MULTI_FILE,
    file_extensions=frozenset({'.toc'}),
    multi_file=True,
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=BootableCDHash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Disc images described by a cdrdao TOC file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[NeoGeoCDTOC], file: FileObjectInfo) -> DiscSource:
        return load_toc(file)


class NeoGeoCDCUE(
    NeoGeoCDDisc,
    meta=_OpticalROMMeta,
    name='SNK Neo Geo CD Disc Image (BIN/CUE)',
    id='snk-neo-geo-cd-cue',
    priority=PRIORITY_MULTI_FILE,
    file_extensions=frozenset({'.cue'}),
    multi_file=True,
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=BootableCDHash,
    lr_crc=LibRetroSerial,
    converter=optical_converter('cue', 'snk-neo-geo-cd', 'nrg', 'toc', 'ccd', 'chd', 'mds'),
):
    '''SNK Neo Geo CD disc images in CUE format.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[NeoGeoCDCUE], file: FileObjectInfo) -> DiscSource:
        return load_cue(file)


class NeoGeoCDCCD(
    NeoGeoCDDisc,
    meta=_OpticalROMMeta,
    name='SNK Neo Geo CD Disc Image (CloneCD)',
    id='snk-neo-geo-cd-ccd',
    priority=PRIORITY_MULTI_FILE,
    file_extensions=frozenset({'.ccd'}),
    multi_file=True,
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=BootableCDHash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''SNK Neo Geo CD disc images in CloneCD (CCD/IMG) format.

       Images are loaded as described for frit.core.rom.optical.base.load_ccd(). `file01` is the IMG file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[NeoGeoCDCCD], file: FileObjectInfo) -> DiscSource:
        return load_ccd(file)


class NeoGeoCDMDS(
    NeoGeoCDDisc,
    meta=_OpticalROMMeta,
    name='SNK Neo Geo CD Disc Image (MDS/MDF)',
    id='snk-neo-geo-cd-mds',
    priority=PRIORITY_MULTI_FILE,
    file_extensions=frozenset({'.mds'}),
    multi_file=True,
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=BootableCDHash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''SNK Neo Geo CD disc images in Alcohol 120% MDS/MDF format.

       Images are loaded as described for frit.core.rom.optical.base.load_mds(). `file01` is the MDF file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[NeoGeoCDMDS], file: FileObjectInfo) -> DiscSource:
        return load_mds(file)


class NeoGeoCDNRG(
    NeoGeoCDDisc,
    meta=_OpticalROMMeta,
    name='SNK Neo Geo CD Disc Image (Nero NRG)',
    id='snk-neo-geo-cd-nrg',
    file_extensions=frozenset({'.nrg'}),
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=BootableCDHash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Nero Burning ROM CD disc images.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[NeoGeoCDNRG], file: FileObjectInfo) -> DiscSource:
        return load_nrg(file)


class NeoGeoCDCHD(
    NeoGeoCDDisc,
    meta=_OpticalROMMeta,
    name='SNK Neo Geo CD Disc Image (CHD)',
    id='snk-neo-geo-cd-chd',
    file_extensions=frozenset({'.chd'}),
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=BootableCDHash,
    lr_crc=LibRetroSerial,
    converter=optical_converter('chd-cd', 'snk-neo-geo-cd', 'nrg', 'ccd', 'cue', 'toc', 'mds', plugin_id='snk_neocd'),
):
    '''SNK Neo Geo CD disc images in CHD format.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[NeoGeoCDCHD], file: FileObjectInfo) -> DiscSource:
        return load_chd(file)


DISC: Final = CompoundROMFormat(
    name='SNK Neo Geo CD Disc Image',
    id='snk-neo-geo-cd',
    aliases=frozenset(),
    platform=PLATFORM,
    formats=(NeoGeoCDCUE, NeoGeoCDTOC, NeoGeoCDCCD, NeoGeoCDMDS, NeoGeoCDNRG, NeoGeoCDCHD),
)

FORMATS: Final = (DISC, NeoGeoCDCCD, NeoGeoCDCHD, NeoGeoCDCUE, NeoGeoCDMDS, NeoGeoCDNRG, NeoGeoCDTOC)
