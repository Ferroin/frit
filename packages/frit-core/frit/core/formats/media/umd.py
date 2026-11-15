# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Sony PlayStation Portable UMD Video disc images.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats.media._common',
    'frit.core.formats.sony.psp',
    'frit.core.rom.base',
    'frit.core.rom.cue',
    'frit.core.rom.fs.iso9660',
    'frit.core.rom.hash',
    'frit.core.rom.optical',
    'typing',
)

from typing import TYPE_CHECKING, cast

from ._common import PRIORITY, SingleTrackMediaDisc, fs_file, load_dvd_chd, require_single_mode1_data
from ..sony.psp import PLATFORM, parse_sfo
from ...rom.base import CompoundROMFormat
from ...rom.cue import CUETrackType
from ...rom.fs.iso9660 import ISO9660Image
from ...rom.hash import RANotSupported
from ...rom.optical import OPTICAL_MEDIA_TYPES, LibRetroSerial, OpticalMedia, _OpticalROMMeta, load_chd, load_cue, load_iso

if TYPE_CHECKING:
    from typing import Final, Self

    from ...file import FileObjectInfo
    from ...rom.base import ROMPart
    from ...rom.optical import DiscSource
    from ...types.info import InfoDict, InfoProp

_SFO_PATH: Final = ('UMD_VIDEO', 'PARAM.SFO')
_MAX_SFO_SIZE: Final = 0x10_0000
_UMD_MEDIA_TYPES: Final = (
    OpticalMedia.UMD_SL,
    OpticalMedia.UMD_DL,
)


class _UMDVideoDisc(SingleTrackMediaDisc, meta=_OpticalROMMeta, base=True):
    '''Base class for UMD Video disc images.'''
    __slots__ = ()

    @classmethod
    def _analyze(cls: type[_UMDVideoDisc], source: DiscSource) -> tuple[ROMPart, InfoDict]:
        data = require_single_mode1_data(source, max_media=OpticalMedia.UMD_DL)
        filesystem = ISO9660Image(data)
        sfo = fs_file(filesystem, _SFO_PATH)

        if sfo.size > _MAX_SFO_SIZE:
            raise ValueError('PARAM.SFO is too large')

        parameters = parse_sfo(sfo.read())

        if parameters.get('CATEGORY') != 'UV':
            raise ValueError('PARAM.SFO does not describe a UMD Video disc')

        extra: InfoDict = {'parameters': cast('InfoProp', parameters)}
        if 'REGION_CODE' in parameters:
            extra['region'] = parameters['REGION_CODE']

        return filesystem, extra

    @property
    def serial(self: Self) -> str | None:
        parameters = cast('frozendict[str, InfoProp]', self._extra_info['parameters'])
        value = parameters.get('DISC_ID')
        return value if isinstance(value, str) and value else None

    @property
    def media(self: Self) -> OpticalMedia:
        size = self._track_part.size
        return OpticalMedia.UMD_SL if size <= OPTICAL_MEDIA_TYPES[OpticalMedia.UMD_SL].max_size else OpticalMedia.UMD_DL


class UMDVideoCUE(
    _UMDVideoDisc,
    meta=_OpticalROMMeta,
    name='UMD Video Disc Image (BIN/CUE)',
    id='media-umd-video-cue',
    file_extensions=frozenset({'.cue'}),
    priority=PRIORITY,
    multi_file=True,
    platform=PLATFORM,
    media_types=_UMD_MEDIA_TYPES,
    ra_hash=RANotSupported,
    lr_crc=LibRetroSerial,
):
    '''UMD Video disc images in BIN/CUE format.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[UMDVideoCUE], file: FileObjectInfo) -> DiscSource:
        return load_cue(file)


class UMDVideoCHD(
    _UMDVideoDisc,
    meta=_OpticalROMMeta,
    name='UMD Video Disc Image (CHD)',
    id='media-umd-video-chd',
    file_extensions=frozenset({'.chd'}),
    priority=PRIORITY,
    platform=PLATFORM,
    media_types=_UMD_MEDIA_TYPES,
    ra_hash=RANotSupported,
    lr_crc=LibRetroSerial,
):
    '''UMD Video disc images in DVD-style CHD format (`chdman createdvd`).'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[UMDVideoCHD], file: FileObjectInfo) -> DiscSource:
        return load_dvd_chd(file)


class UMDVideoCHDCD(
    _UMDVideoDisc,
    meta=_OpticalROMMeta,
    name='UMD Video Disc Image (CD-style CHD)',
    id='media-umd-video-chd-cd',
    file_extensions=frozenset({'.chd'}),
    priority=PRIORITY,
    platform=PLATFORM,
    media_types=_UMD_MEDIA_TYPES,
    ra_hash=RANotSupported,
    lr_crc=LibRetroSerial,
):
    '''UMD Video disc images in CD-style CHD format (`chdman createcd`).'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[UMDVideoCHDCD], file: FileObjectInfo) -> DiscSource:
        return load_chd(file)


class UMDVideoISO(
    _UMDVideoDisc,
    meta=_OpticalROMMeta,
    name='UMD Video Disc Image (ISO)',
    id='media-umd-video-iso',
    file_extensions=frozenset({'.iso'}),
    priority=PRIORITY,
    platform=PLATFORM,
    media_types=_UMD_MEDIA_TYPES,
    ra_hash=RANotSupported,
    lr_crc=LibRetroSerial,
):
    '''UMD Video disc images in ISO format with 2048-byte sectors.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[UMDVideoISO], file: FileObjectInfo) -> DiscSource:
        return load_iso(file, track_type=CUETrackType.MODE1_2048)


UMD_VIDEO: Final = CompoundROMFormat(
    name='UMD Video Disc Image',
    id='media-umd-video',
    aliases=frozenset(),
    platform=PLATFORM,
    formats=(UMDVideoCUE, UMDVideoCHD, UMDVideoCHDCD, UMDVideoISO),
)
