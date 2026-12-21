# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM formats for NEC PC-FX disc images.'''

from typing import TYPE_CHECKING
lazy import hashlib

from ..platform import Platform
from ...rom.base import CompoundROMFormat
from ...rom.optical.base import LibRetroDescriptorCRC, LibRetroSerial, OpticalMedia, _OpticalROMMeta
from ...rom.optical.bootable_cd import BootableCD, BootableCDHash
from ...rom.optical.convert import optical_converter
from ...rom.optical.cue import CUETrackType
from ...types.format import PRIORITY_MULTI_FILE
lazy from ...rom.optical.base import CDUserData, load_ccd, load_chd, load_cue, load_mds, load_nrg, load_toc

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Final, Self

    from ...file import FileObjectInfo
    from ...rom.optical.base import DiscSource
    from ...rom.optical.cue import CUETrack


PLATFORM: Final = Platform.NEC_PC_FX
_MODE1: Final = frozenset((CUETrackType.MODE1_2048, CUETrackType.MODE1_2352))


class PCFXDisc(BootableCD, meta=_OpticalROMMeta, base=True):
    '''Base class for NEC PC-FX disc images.'''
    __slots__ = ()

    @classmethod
    def _identify(cls: type[PCFXDisc], tracks: Sequence[CUETrack]) -> CUETrack:
        signature = b'PC-FX:Hu_CD-ROM'
        for track in tracks:
            if track.track_type in _MODE1 and CDUserData(track).read(len(signature)) == signature:
                return track

        raise ValueError('No data track has the PC-FX boot signature')

    def _ra_digest(self: Self) -> str:
        # rcheevos hashes the IPL header followed by the program it identifies.
        data = CDUserData(self._data_track)
        data.seek(0x0800)
        header = data.read(128)
        if len(header) != 128:
            return 'Hashing failed: Not a PC-FX CD'

        digest = hashlib.md5(header, usedforsecurity=False)
        sector = int.from_bytes(header[0x20:0x23], 'little')
        sectors = int.from_bytes(header[0x24:0x27], 'little')
        data.seek(sector * 0x0800)
        for _ in range(sectors):
            block = data.read(0x0800)
            if not block:
                return 'Hashing failed: Could not read boot program'

            digest.update(block)

        return digest.hexdigest()


class PCFXTOC(
    PCFXDisc,
    meta=_OpticalROMMeta,
    name='NEC PC-FX Disc Image (cdrdao TOC)',
    id='nec-pc-fx-toc',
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
    def _load(cls: type[PCFXTOC], file: FileObjectInfo) -> DiscSource:
        return load_toc(file)


class PCFXCUE(
    PCFXDisc,
    meta=_OpticalROMMeta,
    name='NEC PC-FX Disc Image (BIN/CUE)',
    id='nec-pc-fx-cue',
    priority=PRIORITY_MULTI_FILE,
    file_extensions=frozenset({'.cue'}),
    multi_file=True,
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=BootableCDHash,
    lr_crc=LibRetroSerial,
    converter=optical_converter('cue', 'nec-pc-fx', 'nrg', 'toc', 'ccd', 'chd', 'mds'),
):
    '''NEC PC-FX disc images in CUE format.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[PCFXCUE], file: FileObjectInfo) -> DiscSource:
        return load_cue(file)


class PCFXCCD(
    PCFXDisc,
    meta=_OpticalROMMeta,
    name='NEC PC-FX Disc Image (CloneCD)',
    id='nec-pc-fx-ccd',
    priority=PRIORITY_MULTI_FILE,
    file_extensions=frozenset({'.ccd'}),
    multi_file=True,
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=BootableCDHash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''NEC PC-FX disc images in CloneCD (CCD/IMG) format.

       Images are loaded as described for frit.core.rom.optical.base.load_ccd(). `file01` is the IMG file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[PCFXCCD], file: FileObjectInfo) -> DiscSource:
        return load_ccd(file)


class PCFXMDS(
    PCFXDisc,
    meta=_OpticalROMMeta,
    name='NEC PC-FX Disc Image (MDS/MDF)',
    id='nec-pc-fx-mds',
    priority=PRIORITY_MULTI_FILE,
    file_extensions=frozenset({'.mds'}),
    multi_file=True,
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=BootableCDHash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''NEC PC-FX disc images in Alcohol 120% MDS/MDF format.

       Images are loaded as described for frit.core.rom.optical.base.load_mds(). `file01` is the MDF file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[PCFXMDS], file: FileObjectInfo) -> DiscSource:
        return load_mds(file)


class PCFXNRG(
    PCFXDisc,
    meta=_OpticalROMMeta,
    name='NEC PC-FX Disc Image (Nero NRG)',
    id='nec-pc-fx-nrg',
    file_extensions=frozenset({'.nrg'}),
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=BootableCDHash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Nero Burning ROM CD disc images.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[PCFXNRG], file: FileObjectInfo) -> DiscSource:
        return load_nrg(file)


class PCFXCHD(
    PCFXDisc,
    meta=_OpticalROMMeta,
    name='NEC PC-FX Disc Image (CHD)',
    id='nec-pc-fx-chd',
    file_extensions=frozenset({'.chd'}),
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=BootableCDHash,
    lr_crc=LibRetroSerial,
    converter=optical_converter('chd-cd', 'nec-pc-fx', 'nrg', 'ccd', 'cue', 'toc', 'mds', plugin_id='nec_pcfx'),
):
    '''NEC PC-FX disc images in CHD format.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[PCFXCHD], file: FileObjectInfo) -> DiscSource:
        return load_chd(file)


DISC: Final = CompoundROMFormat(
    name='NEC PC-FX Disc Image',
    id='nec-pc-fx',
    aliases=frozenset(),
    platform=PLATFORM,
    formats=(PCFXCUE, PCFXTOC, PCFXCCD, PCFXMDS, PCFXNRG, PCFXCHD),
)

FORMATS: Final = (DISC, PCFXCCD, PCFXCHD, PCFXCUE, PCFXMDS, PCFXNRG, PCFXTOC)
