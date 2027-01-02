# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes for NEC PC-8000 / PC-8800 floppy disk images.'''

from typing import TYPE_CHECKING, cast

from ..platform import Platform
from ...rom.base import FileSizeConstraint
from ...rom.fs.n88 import LAYOUT_1D, LAYOUT_2D, LAYOUT_2HD, has_n88_fat_track, open_d88_n88, open_n88_from_sectors
from ...rom.hash import LibRetroCRC, RAFullMD5, RANotSupported
from ...rom.header.exceptions import BadHeader
from ...rom.magnetic.base import MagneticMedia, MagneticROM, _MagneticROMMeta
from ...rom.magnetic.disk.d88 import D88ROM, MEDIA_1D, MEDIA_2D
from ...rom.magnetic.disk.mfm import MFM_HEADER_SIZE, MFMHeader, read_mfm_track_sectors
from ...rom.magnetic.disk.td0 import TD0_MIN_SIZE, TD0Header, read_td0_sectors
from ...rom.magnetic.disk.td0_convert import td0_converter
from ...types.format import PRIORITY_HEURISTIC
lazy from ...rom.magnetic.disk.td0_convert import td0_from_d88, td0_from_mfm

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Any, Final, Self

    from ...file.tempfile import SpooledCompressedTempFile
    from ...rom.base import ROM
    from ...rom.fs.n88 import N88Image
    from ...rom.magnetic.disk.d88 import D88Disk
    from ...rom.magnetic.disk.td0 import TD0Disk
    from ...types.file import ROBinary
    from ...types.info import InfoDict

_N88_LAYOUTS: Final = (LAYOUT_2HD, LAYOUT_2D, LAYOUT_1D)


class PC88D88(
    D88ROM,
    meta=_MagneticROMMeta,
    name='NEC PC-8000 / PC-8800 Disk Image (D88)',
    id='nec-pc-88-d88',
    priority=PRIORITY_HEURISTIC,
    aliases=frozenset({
        'pc88-d88',
    }),
    file_extensions=frozenset({
        '.d88',
        '.u88',
    }),
    platform=Platform.NEC_PC_8000_8800,
    media_types=(MagneticMedia.FLOPPY_525,),
    file_size=FileSizeConstraint(
        minimum=0x2b0,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''Class for PC-8000 / PC-8800 floppy disk images in D88 format.

       Files are reported as heuristic matches if a disk in them is a 2D or 1D disk, or
       holds an N88-BASIC filesystem. The filesystem is read from 2D, 1D, and 2HD disks,
       using the layout for their media type; 1DD and 2DD disks are not supported.'''
    __slots__ = ()

    @classmethod
    def _open_filesystem(cls: type[PC88D88], disk: D88Disk, source: ROBinary) -> N88Image | None:
        return open_d88_n88(disk, source)

    @classmethod
    def _platform_match(cls: type[PC88D88], disk: D88Disk, source: ROBinary) -> bool:
        return disk.media in (MEDIA_2D, MEDIA_1D) or cls._open_filesystem(disk, source) is not None


class PC88MFMHeader(
    MFMHeader,
    name='HxC MFM floppy header',
    regex=MFMHeader.META.regex,
    fields=MFMHeader.META.fields,
    data=MFMHeader.META.data,
):
    '''19-byte HxC MFM floppy image header for NEC PC-8000 / PC-8800 disks.'''
    __slots__ = ()

    def _init_header(self: Self, file: ROBinary) -> None:
        super()._init_header(file)
        total_tracks = self.tracks * self.sides
        for layout in _N88_LAYOUTS:
            if layout.sides != self.sides:
                continue
            dir_cyl, dir_side = divmod(layout.directory_track, self.sides)
            entry = self.track_table.get((dir_cyl, dir_side))
            if entry is not None and has_n88_fat_track(read_mfm_track_sectors(file, entry[0], entry[1]), layout, total_tracks):
                return
        raise BadHeader('HxC MFM image does not contain a recognized N88-BASIC filesystem')


class PC88MFM(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='NEC PC-8000 / PC-8800 Floppy Disk Image (HxC MFM)',
    id='nec-pc-88-mfm',
    file_extensions=frozenset({'.mfm'}),
    platform=Platform.NEC_PC_8000_8800,
    media_types=(MagneticMedia.FLOPPY_525,),
    headers=(PC88MFMHeader,),
    file_size=FileSizeConstraint(minimum=MFM_HEADER_SIZE),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''A NEC PC-8000 / PC-8800 floppy disk image in HxC MFM bitstream format.'''
    __slots__ = ('_decoded', '_filesystem')

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self._decoded: SpooledCompressedTempFile | None = None
        self._filesystem: N88Image | None = None
        hdr = cast(PC88MFMHeader, self.headers[PC88MFMHeader.META.name])
        src = self._parts['patched']
        track_sectors = {
            key: read_mfm_track_sectors(src, offset, size)
            for key, (offset, size) in hdr.track_table.items()
        }
        opened = open_n88_from_sectors(track_sectors, hdr.tracks, hdr.sides)
        if opened is not None:
            self._decoded, self._filesystem = opened
            self._parts['data'] = self._filesystem
            self._parts['fs0'] = self._filesystem

    @property
    def filesystem(self: Self) -> N88Image | None:
        '''The N88-BASIC filesystem decoded from the MFM tracks, or None.'''
        return self._filesystem

    @property
    def info(self: Self) -> InfoDict:
        filesystem = self._filesystem
        return super().info | {
            'filesystem': None if filesystem is None else 'N88-BASIC',
            'files': () if filesystem is None else tuple(filesystem.children),
        }


class PC88TD0Header(
    TD0Header,
    name='TeleDisk floppy header',
    regex=TD0Header.META.regex,
    fields=TD0Header.META.fields,
    data=TD0Header.META.data,
):
    '''12-byte Sydex TeleDisk (TD0) floppy image header for NEC PC-8000 / PC-8800 disks.'''
    __slots__ = ()

    def _init_header(self: Self, file: ROBinary) -> None:
        super()._init_header(file)
        tracks = read_td0_sectors(file)
        if tracks:
            total_tracks = (max(cyl for cyl, _ in tracks) + 1) * self.sides
            for layout in _N88_LAYOUTS:
                if layout.sides != self.sides:
                    continue
                dir_cyl, dir_side = divmod(layout.directory_track, self.sides)
                dir_secs = tracks.get((dir_cyl, dir_side))
                if dir_secs is not None and has_n88_fat_track(dir_secs, layout, total_tracks):
                    return
        raise BadHeader('TeleDisk image does not contain a recognized N88-BASIC filesystem')


def _d88_to_td0(rom: PC88D88) -> TD0Disk:
    return td0_from_d88(rom.disks, rom['patched'], drive_525=True)


def _mfm_to_td0(rom: ROM) -> TD0Disk:
    return td0_from_mfm(rom['patched'], drive_525=True)


class PC88TD0(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='NEC PC-8000 / PC-8800 Floppy Disk Image (TeleDisk)',
    id='nec-pc-88-td0',
    file_extensions=frozenset({'.td0'}),
    platform=Platform.NEC_PC_8000_8800,
    media_types=(MagneticMedia.FLOPPY_525,),
    headers=(PC88TD0Header,),
    file_size=FileSizeConstraint(minimum=TD0_MIN_SIZE),
    converter=td0_converter({
        'nec-pc-88-d88': _d88_to_td0,
        'nec-pc-88-mfm': _mfm_to_td0,
    }, PC88TD0Header),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''A NEC PC-8000 / PC-8800 floppy disk image in Sydex TeleDisk (TD0) format.'''
    __slots__ = ('_decoded', '_filesystem')

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self._decoded: SpooledCompressedTempFile | None = None
        self._filesystem: N88Image | None = None
        hdr = cast(PC88TD0Header, self.headers[PC88TD0Header.META.name])
        track_sectors = read_td0_sectors(self._parts['patched'])
        if track_sectors:
            tracks = max(cyl for cyl, _ in track_sectors) + 1
            opened = open_n88_from_sectors(track_sectors, tracks, hdr.sides)
            if opened is not None:
                self._decoded, self._filesystem = opened
                self._parts['data'] = self._filesystem
                self._parts['fs0'] = self._filesystem

    @property
    def filesystem(self: Self) -> N88Image | None:
        '''The N88-BASIC filesystem decoded from the TeleDisk sectors, or None.'''
        return self._filesystem

    @property
    def info(self: Self) -> InfoDict:
        filesystem = self._filesystem
        return super().info | {
            'filesystem': None if filesystem is None else 'N88-BASIC',
            'files': () if filesystem is None else tuple(filesystem.children),
        }


#: The formats provided by this module.
FORMATS: Final = (
    PC88D88,
    PC88MFM,
    PC88TD0,
)
