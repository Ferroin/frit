# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Parsing of D88 floppy disk images, as used for NEC PC-88 and PC-98 and Fujitsu FM Towns disks.

   A D88 file holds one or more disk images back to back. Each starts with a 0x2B0-byte
   header holding the disk name (17 bytes, NUL-terminated), 9 reserved bytes, the write
   protection flag (0x00 or 0x10), the media type (0x00 2D, 0x10 2DD, 0x20 2HD, 0x30 1D,
   0x40 1DD), the size of the disk image, and a table of up to 164 track offsets relative
   to the start of the disk image (0 for missing tracks), indexed by cylinder × 2 + head.
   Some images use a shorter table, which then ends at the offset of the first track.

   Each track is a sequence of sectors, each a 16-byte header (cylinder, head, record, size
   code N, number of sectors in the track, density, deleted mark, FDC status, 5 reserved
   bytes, and the length of the data that follows) followed by its data.'''

from abc import abstractmethod
from dataclasses import dataclass
from typing import TYPE_CHECKING
lazy from pathlib import Path

from ...file.patch import DEFAULT_LIMITS
from ...rom.flat import FlatROM
from ...rom.fs.fat import MEDIA_GEOMETRY, PC98_2HD_GEOMETRY
from ...rom.magnetic.base import MagneticROM, _MagneticROMMeta
lazy from ...file import open_file
lazy from ...rom.base import ROMFile
lazy from ...rom.fs._filesystem import _Extent, _Stream
lazy from ...rom.fs.fat import FATImage
lazy from ...types.format import FormatMatch, InvalidFormat
lazy from ...util import preserve_stream_position

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence
    from typing import Any, Final, Self

    from ...file import FileObjectInfo
    from ...file.patch import Patch, PatchLimits
    from ...rom.base import ROMFSImage
    from ...types.file import ROBinary
    from ...types.info import InfoDict

HEADER_SIZE: Final = 0x2b0
_MAX_TRACKS: Final = 164
_FAT_GEOMETRIES: Final = frozendict({**MEDIA_GEOMETRY, **PC98_2HD_GEOMETRY})

MEDIA_2D: Final = 0x00
MEDIA_2DD: Final = 0x10
MEDIA_2HD: Final = 0x20
MEDIA_1D: Final = 0x30
MEDIA_1DD: Final = 0x40

MEDIA_NAMES: Final = frozendict({
    MEDIA_2D: '2D',
    MEDIA_2DD: '2DD',
    MEDIA_2HD: '2HD',
    MEDIA_1D: '1D',
    MEDIA_1DD: '1DD',
})


@dataclass(frozen=True, slots=True, kw_only=True)
class D88Sector:
    '''A sector of a D88 disk image, with the offset of its data within the file.'''
    cylinder: int
    head: int
    record: int
    size_code: int
    density: int
    deleted: bool
    status: int
    offset: int
    size: int


@dataclass(frozen=True, slots=True, kw_only=True)
class D88Disk:
    '''A disk image within a D88 file.'''
    offset: int
    size: int
    name: str
    write_protected: bool
    media: int
    tracks: tuple[tuple[D88Sector, ...], ...]

    @property
    def media_name(self: Self) -> str:
        '''The name of the media type, such as ‘2D’.'''
        return MEDIA_NAMES[self.media]

    @property
    def sides(self: Self) -> int:
        '''The number of sides of the media type.'''
        return 1 if self.media in (MEDIA_1D, MEDIA_1DD) else 2

    def stream(self: Self, source: ROBinary, sectors: int, sector_size: int, *, first: int = 1) -> _Stream:
        '''Present the sectors of the disk as a stream in logical order.

           The stream holds, for each track in table order, the sectors with records `first` to
           `first + sectors - 1`, each `sector_size` bytes. Missing sectors, and data beyond the
           data actually recorded for a sector, read as zeros.'''
        extents = []
        for track in self.tracks:
            by_record: dict[int, D88Sector] = {}
            for sector in track:
                by_record.setdefault(sector.record, sector)
            for record in range(first, first + sectors):
                found = by_record.get(record)
                length = 0
                if found is not None:
                    length = min(found.size, sector_size)
                    if length:
                        extents.append(_Extent(start=found.offset, size=length))
                if length < sector_size:
                    extents.append(_Extent(start=None, size=sector_size - length))
        return _Stream(source, tuple(extents), self.name)


def _read(source: ROBinary, offset: int, size: int) -> bytes:
    source.seek(offset)
    data = source.read(size)
    if len(data) != size:
        raise ValueError('Truncated D88 image')
    return data


def _disk(source: ROBinary, offset: int, file_size: int) -> D88Disk:
    header = _read(source, offset, HEADER_SIZE)
    size = int.from_bytes(header[0x1c:0x20], 'little')
    if header[0x1a] not in (0, 0x10) or header[0x1b] not in MEDIA_NAMES or not HEADER_SIZE <= size <= file_size - offset:
        raise ValueError('Invalid D88 disk header')
    # The table ends at the first track, so an offset shrinks the part of the header read as table.
    table: list[int] = []
    limit = _MAX_TRACKS
    while len(table) < limit:
        start = int.from_bytes(header[0x20 + len(table) * 4:0x24 + len(table) * 4], 'little')
        if start:
            if start < 0x20 + (len(table) + 1) * 4:
                raise ValueError('Invalid D88 track table')
            limit = min(limit, (start - 0x20) // 4)
        table.append(start)
    del table[limit:]
    while table and not table[-1]:
        table.pop()
    tracks: list[tuple[D88Sector, ...]] = []
    for start in table:
        if not start:
            tracks.append(())
            continue
        sectors = []
        position = start
        count = None
        while count is None or len(sectors) < count:
            if position + 0x10 > size:
                raise ValueError('D88 sector outside disk image')
            raw = _read(source, offset + position, 0x10)
            count = int.from_bytes(raw[4:6], 'little') if count is None else count
            length = int.from_bytes(raw[0xe:0x10], 'little')
            if position + 0x10 + length > size:
                raise ValueError('D88 sector outside disk image')
            sectors.append(D88Sector(
                cylinder=raw[0], head=raw[1], record=raw[2], size_code=raw[3], density=raw[6], deleted=raw[7] == 0x10,
                status=raw[8], offset=offset + position + 0x10, size=length,
            ))
            position += 0x10 + length
        tracks.append(tuple(sectors))
    name = header[:0x11].split(b'\0', 1)[0].decode('latin-1')
    return D88Disk(offset=offset, size=size, name=name, write_protected=bool(header[0x1a]), media=header[0x1b], tracks=tuple(tracks))


def read_d88(source: ROBinary) -> tuple[D88Disk, ...]:
    '''Parse every disk image in a D88 file, raising ValueError if the file is not a valid D88 image.'''
    file_size = source.seek(0, 2)
    disks = []
    offset = 0
    while offset < file_size:
        disk = _disk(source, offset, file_size)
        disks.append(disk)
        offset += disk.size
    if not disks:
        raise ValueError('Empty D88 image')
    return tuple(disks)


def open_fat(source: ROBinary) -> FATImage | None:
    '''Open FAT, using the PC-98 2HD geometry for disks with its shared media descriptor and no BPB.'''
    try:
        return FATImage(source, media_fallback=True, geometries=_FAT_GEOMETRIES)
    except ValueError:
        return None


def open_d88_fat(disk: D88Disk, source: ROBinary) -> FATImage | None:
    '''Check FAT using the first track's sector count, size and record numbering.'''
    if not disk.tracks or not disk.tracks[0]:
        return None
    first = disk.tracks[0]
    return open_fat(disk.stream(source, len(first), 0x80 << min(first[0].size_code, 7), first=min(s.record for s in first)))


class D88ROM(
    MagneticROM,
    meta=_MagneticROMMeta,
    base=True,
):
    '''Base class for D88 disk images, which may hold several disks.

       Each disk is exposed as a part named `diskNN`, numbered from 1, holding its
       filesystem if one is recognized and its raw image otherwise. The filesystem
       of the first disk on which one is recognized is the `data` part.

       Subclasses implement `_open_filesystem()`, and `_platform_match()` to report
       heuristic matches.'''
    __slots__ = ('_disks', '_filesystems')

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        source = self._parts['patched']
        try:
            self._disks = read_d88(source)
        except ValueError as exc:
            raise InvalidFormat(f'{path} is not a D88 disk image: {exc}') from exc
        self._filesystems = tuple(self._open_filesystem(disk, source) for disk in self._disks)
        for index, (disk, filesystem) in enumerate(zip(self._disks, self._filesystems), 1):
            self._parts[f'disk{index:02}'] = filesystem or ROMFile(file=source, name=disk.name, start=disk.offset, size=disk.size)
        self._parts.update((f'fs{index}', fs) for index, fs in enumerate(fs for fs in self._filesystems if fs is not None))
        first = next((fs for fs in self._filesystems if fs is not None), None)
        if first is not None:
            self._parts['data'] = first

    @classmethod
    @abstractmethod
    def _open_filesystem(cls: type[D88ROM], disk: D88Disk, source: ROBinary) -> ROMFSImage | None:
        '''Open the filesystem of a disk, returning None if none is recognized.'''

    @classmethod
    @abstractmethod
    def _platform_match(cls: type[D88ROM], disk: D88Disk, source: ROBinary) -> bool:
        '''Report whether a disk is likely to be for the platform of the format.'''

    @classmethod
    def _match_format(
        cls: type[D88ROM],
        file: Path | FileObjectInfo,
        *args: Any,
        patches: Sequence[str | Path | Patch] = (),
        autopatch: bool = False,
        skip_patch_formats: Collection[str] = (),
        skip_container_formats: Collection[str] = (),
        patch_limits: PatchLimits = DEFAULT_LIMITS,
        ignore_extensions: bool = False,
        **kwargs: Any,
    ) -> FormatMatch:
        extension = super(FlatROM, cls)._match_format(
            file, *args, skip_container_formats=skip_container_formats, ignore_extensions=ignore_extensions, **kwargs,
        )
        if extension < FormatMatch.NO_MATCH or (extension == FormatMatch.NO_MATCH and not ignore_extensions):
            return extension

        if isinstance(file, Path):
            file = open_file(
                file, patches=patches, autopatch=autopatch, skip_patch_formats=skip_patch_formats,
                skip_container_formats=skip_container_formats, patch_limits=patch_limits,
            )
        with preserve_stream_position(file.file):
            if file.file.seek(0, 2) not in cls.META.file_size:
                return FormatMatch.INVALID
            try:
                disks = read_d88(file.file)
                if not any(cls._platform_match(disk, file.file) for disk in disks):
                    return FormatMatch.NO_MATCH
            except ValueError:
                return FormatMatch.BAD_STRUCTURE

        if cls.META.fallback:
            return FormatMatch.FULL_MATCH if extension == FormatMatch.EXTENSION_MATCH else FormatMatch.STRUCTURE_MATCH
        return FormatMatch.HEURISTIC_MATCH

    @property
    def disks(self: Self) -> tuple[D88Disk, ...]:
        '''The disks in the image.'''
        return self._disks

    @property
    def filesystems(self: Self) -> tuple[ROMFSImage | None, ...]:
        '''The filesystem of each disk, or None for disks without a recognized filesystem.'''
        return self._filesystems

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'disks': tuple(
                frozendict({
                    'name': disk.name,
                    'media_type': disk.media_name,
                    'write_protected': disk.write_protected,
                    'filesystem': fs.FORMAT if isinstance(fs, _Stream) else None,
                })
                for disk, fs in zip(self._disks, self._filesystems)
            ),
        }
