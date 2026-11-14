# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Loading of CD and GD-ROM images in BIN/CUE, CHD, GDI, and ISO formats for disc-based ROM formats.

   The loaders in this module only locate and open the tracks of a disc image. Checking that the tracks have the
   structure a particular platform needs is left to the ROM format using them.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'collections.abc',
    'dataclasses',
    'frit.core.file',
    'frit.core.rom.base',
    'frit.core.rom.chd.cd',
    'frit.core.rom.chd.content',
    'frit.core.rom.cue',
    'frit.core.rom.gdi',
    'frit.core.types.exceptions',
    'frit.core.types.frozen',
    'pathlib',
    'typing',
)

from collections.abc import Collection, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from .base import ROMFile
from .chd.cd import CHDCD
from .chd.content import open_chd
from .cue import CUESheet, CUETrack, CUETrackType
from .gdi import GDISheet
from ..file import open_file
from ..types.exceptions import FRITException
from ..types.frozen import frozendict

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Final, Self

    from .base import ROMPart
    from ..file import FileObjectInfo
    from ..types.file import ROBinary

# CUE and GDI sheets larger than this are not parsed while detecting formats, so that large unrelated files are not read in full.
MAX_CUE_SIZE: Final = 0x10_0000
CHD_MAGIC: Final = b'MComprHD'
ISO_SECTOR_SIZE: Final = 0x800


@dataclass(frozen=True, slots=True, kw_only=True)
class DiscSource:
    '''The files a disc image was loaded from.

       `raw` is the unpatched file the image was loaded from. `files` maps the names of the files holding the track
       data to their data, in the order they are used, and `separate_files` indicates whether those are files
       separate from the one the image was loaded from. `libretro_source` is the name of the file RetroArch reads
       the serial number from. `lbas` holds the logical block address of each track, in the same order as
       `tracks`, as described for the module that read the image.'''
    raw: ROMPart
    files: frozendict[str, ROBinary]
    separate_files: bool
    tracks: tuple[CUETrack, ...]
    libretro_source: str
    lbas: tuple[int, ...]


class SiblingFiles(Mapping[str, 'ROBinary']):
    '''Lazily opened files next to a CUE or GDI sheet, keyed by the names used in the sheet.

       Files are kept in the order they are first opened. Files that cannot be opened raise KeyError. Files are
       opened with the container formats listed in `skip_container_formats` excluded, as described for
       frit.core.file.node.get_node().'''
    __slots__ = ('__directory', '__files', '__skip_container_formats')

    def __init__(self: Self, directory: Path, skip_container_formats: Collection[str] = ()) -> None:
        self.__directory = directory
        self.__files: dict[str, ROBinary] = {}
        self.__skip_container_formats = frozenset(skip_container_formats)

    def __getitem__(self: Self, key: str) -> ROBinary:
        if key not in self.__files:
            try:
                self.__files[key] = open_file(self.__directory / key, skip_container_formats=self.__skip_container_formats).file
            except (FRITException, OSError, ValueError) as exc:
                raise KeyError(key) from exc

        return self.__files[key]

    def __iter__(self: Self) -> Iterator[str]:
        return iter(self.__files)

    def __len__(self: Self) -> int:
        return len(self.__files)

    def path(self: Self, name: str) -> Path:
        '''The path of the file with the given name.'''
        return self.__directory / name


def load_cue(file: FileObjectInfo) -> DiscSource:
    '''Load the tracks of a BIN/CUE disc image from a CUE sheet opened by frit.core.file.open_file().

       The files named by the CUE sheet are found relative to the directory containing it, including within the
       same archive when the CUE sheet is an archive member, with the container formats excluded when the CUE
       sheet was opened also excluded. The CUE sheet is read as UTF-8, or as Latin-1 if it is
       not valid UTF-8. CUE sheets larger than `MAX_CUE_SIZE` are rejected without being parsed.

       Raises ValueError, KeyError, OSError, or a FRITException if the file is not a usable CUE sheet.'''
    return _load_sheet(file, CUESheet, 'CUE')


def load_gdi(file: FileObjectInfo) -> DiscSource:
    '''Load the tracks of a GD-ROM image from a GDI sheet opened by frit.core.file.open_file().

       The files named by the GDI sheet are found, and the sheet is decoded, as described for load_cue(). GDI
       sheets larger than `MAX_CUE_SIZE` are rejected without being parsed.

       Raises ValueError, KeyError, OSError, or a FRITException if the file is not a usable GDI sheet.'''
    return _load_sheet(file, GDISheet, 'GDI')


def _load_sheet(file: FileObjectInfo, sheet_type: Callable[..., CUESheet | GDISheet], description: str) -> DiscSource:
    '''Load the tracks described by a sheet of the given type, as described for load_cue().'''
    size = file.file.seek(0, 2)

    if size > MAX_CUE_SIZE:
        raise ValueError(f'File is too large to be a {description} sheet')

    files = SiblingFiles(file.path.parent, file.node.skip_container_formats)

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

    return DiscSource(
        raw=ROMFile(file=file.unpatched_file, name=file.path.name),
        files=frozendict(files),
        separate_files=True,
        tracks=sheet.tracks,
        libretro_source=str(files.path(first.file_name)),
        lbas=sheet.lbas,
    )


def load_chd(file: FileObjectInfo, *, gd_rom: bool = False) -> DiscSource:
    '''Load the tracks of a CD image in MAME CHD format, as created by `chdman createcd`, or of a GD-ROM image if `gd_rom`.

       CHD files with a parent CHD are not supported. The files of the source are the track data as `chdman
       extractcd` would write it, with one BIN file per track.

       Raises ValueError, KeyError, NotImplementedError, OSError, or a FRITException if the file is not a CHD file
       containing a CD, or a GD-ROM if `gd_rom`.'''
    file.file.seek(0)

    if file.file.read(len(CHD_MAGIC)) != CHD_MAGIC:
        raise ValueError('File is not a CHD file')

    file.file.seek(0)
    view = open_chd(file.file, name=file.path.name)

    if not isinstance(view, CHDCD) or view.gd_rom is not gd_rom:
        raise ValueError(f'CHD file does not contain a {"GD-ROM" if gd_rom else "CD"}')

    return DiscSource(
        raw=ROMFile(file=file.unpatched_file, name=file.path.name),
        files=frozendict(view.files),
        separate_files=False,
        tracks=view.tracks,
        libretro_source=str(file.path),
        lbas=view.lbas,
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

    size = file.file.seek(0, 2)
    file.file.seek(0)

    if not size or size % ISO_SECTOR_SIZE:
        raise ValueError('File is not a whole number of 2048-byte sectors')

    name = file.path.name
    track = CUETrack(file.file, start=0, size=size, number=1, track_type=track_type, file_name=name)

    return DiscSource(
        raw=ROMFile(file=file.unpatched_file, name=name),
        files=frozendict({name: file.file}),
        separate_files=False,
        tracks=(track,),
        libretro_source=str(file.path),
        lbas=(0,),
    )
