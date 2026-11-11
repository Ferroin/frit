# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Loading of CD images in BIN/CUE and CHD formats for disc-based ROM formats.

   The loaders in this module only locate and open the tracks of a disc image. Checking that the tracks have the
   structure a particular platform needs is left to the ROM format using them.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'collections.abc',
    'dataclasses',
    'frit.core.file',
    'frit.core.file.node',
    'frit.core.rom.base',
    'frit.core.rom.chd.cd',
    'frit.core.rom.chd.content',
    'frit.core.rom.cue',
    'frit.core.types.exceptions',
    'frit.core.types.frozen',
    'pathlib',
    'typing',
)

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from .base import ROMFile
from .chd.cd import CHDCD
from .chd.content import open_chd
from .cue import CUESheet
from ..file import open_file
from ..file.node import Archive
from ..types.exceptions import FRITException
from ..types.frozen import frozendict

if TYPE_CHECKING:
    from typing import Final, Self

    from .base import ROMPart
    from .cue import CUETrack
    from ..file import FileObjectInfo
    from ..types.file import ROBinary

# CUE sheets larger than this are not parsed while detecting formats, so that large unrelated files are not read in full.
MAX_CUE_SIZE: Final = 0x10_0000
CHD_MAGIC: Final = b'MComprHD'


@dataclass(frozen=True, slots=True, kw_only=True)
class DiscSource:
    '''The files a disc image was loaded from.

       `raw` is the unpatched file the image was loaded from. `files` maps the names of the files holding the track
       data to their data, in the order they are used, and `separate_files` indicates whether those are files
       separate from the one the image was loaded from. `libretro_source` is the name of the file RetroArch reads
       track 1 from.'''
    raw: ROMPart
    files: frozendict[str, ROBinary]
    separate_files: bool
    tracks: tuple[CUETrack, ...]
    libretro_source: str


class SiblingFiles(Mapping[str, 'ROBinary']):
    '''Lazily opened files next to a CUE sheet, keyed by the names used in the sheet.

       Files are kept in the order they are first opened. Files that cannot be opened raise KeyError.'''
    __slots__ = ('__directory', '__files')

    def __init__(self: Self, directory: Path) -> None:
        self.__directory = directory
        self.__files: dict[str, ROBinary] = {}

    def __getitem__(self: Self, key: str) -> ROBinary:
        if key not in self.__files:
            try:
                self.__files[key] = open_file(self.__directory / key).file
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
       same archive when the CUE sheet is an archive member. The CUE sheet is read as UTF-8, or as Latin-1 if it is
       not valid UTF-8. CUE sheets larger than `MAX_CUE_SIZE` are rejected without being parsed.

       Raises ValueError, KeyError, OSError, or a FRITException if the file is not a usable CUE sheet.'''
    size = file.file.seek(0, 2)

    if size > MAX_CUE_SIZE:
        raise ValueError('File is too large to be a CUE sheet')

    if isinstance(file.node, Archive) and file.node.default_member is not None:
        directory = file.node.path / Path(file.node.default_member).parent
    else:
        directory = file.path.parent

    files = SiblingFiles(directory)

    try:
        file.file.seek(0)
        sheet = CUESheet(file.file, files=files, name=file.path.name)
    except UnicodeDecodeError:
        file.file.seek(0)
        sheet = CUESheet(file.file, files=files, name=file.path.name, encoding='latin-1')

    file.file.seek(0)

    return DiscSource(
        raw=ROMFile(file=file.unpatched_file, name=file.path.name),
        files=frozendict(files),
        separate_files=True,
        tracks=sheet.tracks,
        libretro_source=str(files.path(sheet.tracks[0].file_name)),
    )


def load_chd(file: FileObjectInfo) -> DiscSource:
    '''Load the tracks of a CD image in MAME CHD format, as created by `chdman createcd`.

       CHD files with a parent CHD are not supported. The files of the source are the track data as `chdman
       extractcd` would write it, with one BIN file per track.

       Raises ValueError, KeyError, NotImplementedError, OSError, or a FRITException if the file is not a CHD file
       containing a CD.'''
    file.file.seek(0)

    if file.file.read(len(CHD_MAGIC)) != CHD_MAGIC:
        raise ValueError('File is not a CHD file')

    file.file.seek(0)
    view = open_chd(file.file, name=file.path.name)

    if not isinstance(view, CHDCD):
        raise ValueError('CHD file does not contain a CD')

    return DiscSource(
        raw=ROMFile(file=file.unpatched_file, name=file.path.name),
        files=frozendict(view.files),
        separate_files=False,
        tracks=view.tracks,
        libretro_source=str(file.path),
    )
