# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared helpers and base classes for generic optical media formats.'''

from typing import TYPE_CHECKING
lazy from pathlib import Path

from ...rom.optical.base import OPTICAL_MEDIA_TYPES, CDUserData, ConcatenatedROMPart, DiscSource, OpticalMedia, OpticalROM, _OpticalROMMeta
from ...rom.optical.cue import CUETrack, CUETrackType
from ...types.exceptions import FRITException
from ...types.format import PRIORITY_MEDIA
lazy from ...file import open_file, retain_opened_file
lazy from ...rom.base import ROMFile, ROMFSDir, ROMFSFile, ROMFSImage
lazy from ...rom.fs.iso9660 import ISO9660Image
lazy from ...rom.fs.udf import UDFImage
lazy from ...rom.optical import retroarch
lazy from ...rom.optical.base import retain_disc_sources
lazy from ...rom.optical.chd.content import open_chd_file
lazy from ...rom.optical.chd.dvd import CHDDVD
lazy from ...types.format import FormatMatch, InvalidFormat

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence
    from typing import Any, Final, Self

    from ...file import FileObjectInfo
    from ...file.patch import Patch
    from ...rom.base import ROMPart
    from ...types.file import ROBinary
    from ...types.info import InfoDict

PRIORITY: Final = PRIORITY_MEDIA
ERRORS: Final = (FRITException, KeyError, NotImplementedError, OSError, ValueError)

MODE1_TRACK_TYPES: Final = frozenset((
    CUETrackType.MODE1_2048,
    CUETrackType.MODE1_2352,
))

MODE2_TRACK_TYPES: Final = frozenset((
    CUETrackType.MODE2_2048,
    CUETrackType.MODE2_2324,
    CUETrackType.MODE2_2336,
    CUETrackType.MODE2_2352,
))

DATA_TRACK_TYPES: Final = MODE1_TRACK_TYPES | MODE2_TRACK_TYPES


def load_dvd_chd(file: FileObjectInfo) -> DiscSource:
    '''Load a DVD-style CHD (`chdman createdvd`) as a single Mode 1 track DiscSource.'''
    view = open_chd_file(file)

    if not isinstance(view, CHDDVD):
        raise ValueError('CHD is not a DVD-style image')

    track = CUETrack(view, start=0, size=view.seek(0, 2), number=1, track_type=CUETrackType.MODE1_2048, file_name=file.path.name)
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


def require_single_mode1_data(source: DiscSource, *, max_media: OpticalMedia) -> CDUserData:
    '''Validate that `source` has exactly one Mode 1 data track within `max_media` capacity.'''
    if (len(source.tracks) != 1 or source.tracks[0].number != 1
            or source.tracks[0].track_type not in MODE1_TRACK_TYPES):
        raise ValueError('Disc image must contain exactly one Mode 1 data track')

    data = CDUserData(source.tracks[0])

    if not 0 < data.size <= OPTICAL_MEDIA_TYPES[max_media].max_size:
        raise ValueError('Disc image exceeds disc capacity or is empty')

    return data


def fs_file(filesystem: ROMFSDir, path: Sequence[str], *, case_insensitive: bool = False) -> ROMFSFile:
    '''Return the rewound ROMFSFile at `path`, or raise ValueError/KeyError.'''
    node: ROMFSDir | ROMFSFile = filesystem

    for component in path:
        if not isinstance(node, ROMFSDir):
            raise ValueError('Non-directory in disc file path')
        if component in node.children:
            node = node.children[component]
        elif case_insensitive:
            target = component.lower()
            match = next((child for name, child in node.children.items() if name.lower() == target), None)
            if match is None:
                raise KeyError(component)
            node = match
        else:
            raise KeyError(component)

    if not isinstance(node, ROMFSFile):
        raise ValueError('Disc file path names a directory')

    node.seek(0)
    return node


def open_filesystem(data: ROBinary, parsers: tuple[type[ISO9660Image] | type[UDFImage], ...]) -> ROMFSImage:
    '''Try each filesystem parser in order on `data`, raising ValueError if none succeed.'''
    for parser in parsers:
        try:
            return parser(data)
        except ERRORS:
            pass

    raise ValueError('No recognized filesystem found')


class SingleTrackMediaDisc(OpticalROM, meta=_OpticalROMMeta, base=True):
    '''Base class for single-track Mode 1 / 2048-byte sector media disc images.'''
    __slots__ = ('__source', '__track_part', '__extra_info')

    def __init__(self: Self, path: Path, /, *, skip_container_formats: Collection[str] = (), **kwargs: Any) -> None:
        super().__init__(path, skip_container_formats=skip_container_formats)

        try:
            with retain_opened_file(open_file(path, skip_container_formats=skip_container_formats)) as opened:
                self.__source = self._load(opened)
                self._disc_source = self.__source
                with retain_disc_sources(self.__source):
                    self.__track_part, self.__extra_info = self._analyze(self.__source)
        except ERRORS as exc:
            raise InvalidFormat(f'{path} is not a {self.META.name}: {exc}') from exc

        self._parts['raw'] = self.__source.raw
        self._parts['data'] = ConcatenatedROMPart(tuple(self.__source.files.values()), name='ROM data')
        self._parts['track01'] = self.__track_part
        if isinstance(self.__track_part, ROMFSImage):
            self._parts['fs0'] = self.__track_part

    @classmethod
    def _load(cls: type[SingleTrackMediaDisc], file: FileObjectInfo) -> DiscSource:
        raise NotImplementedError

    @classmethod
    def _analyze(cls: type[SingleTrackMediaDisc], source: DiscSource) -> tuple[ROMPart, InfoDict]:
        raise NotImplementedError

    @classmethod
    def _match_format(
        cls: type[SingleTrackMediaDisc], file: Path | FileObjectInfo, *args: Any,
        patches: Sequence[str | Path | Patch] = (), autopatch: bool = False,
        skip_container_formats: Collection[str] = (),
        ignore_extensions: bool = False, **kwargs: Any,
    ) -> FormatMatch:
        match = super()._match_format(
            file,
            skip_container_formats=skip_container_formats,
            ignore_extensions=ignore_extensions,
        )

        if match is FormatMatch.UNDETECTABLE:
            return match

        try:
            if isinstance(file, Path):
                with open_file(file, skip_container_formats=skip_container_formats) as opened:
                    cls._analyze(cls._load(opened))
            else:
                cls._analyze(cls._load(file))
        except ERRORS:
            return FormatMatch.BAD_STRUCTURE

        return FormatMatch.FULL_MATCH if match is FormatMatch.EXTENSION_MATCH else FormatMatch.STRUCTURE_MATCH

    @property
    def _hash_data(self: Self) -> ROMPart:
        return self._parts['data']

    @property
    def _track_part(self: Self) -> ROMPart:
        return self.__track_part

    @property
    def _extra_info(self: Self) -> InfoDict:
        return self.__extra_info

    @property
    def serial(self: Self) -> str | None:
        return None

    @property
    def _libretro_serial(self: Self) -> str | None:
        # LibRetroSerial adds the disc suffix.
        assert self._disc_source is not None
        return retroarch.disc_serial(self._disc_source, self.path.name)

    @property
    def _libretro_crc_data(self: Self) -> ROMPart | None:
        assert self._disc_source is not None
        return retroarch.disc_crc_data(self._disc_source, self.path.name)

    @property
    def disc_regions(self: Self) -> frozendict[str, tuple[ROMPart, ...]]:
        return frozendict({'whole_disc': (self.__track_part,)})

    @property
    def info(self: Self) -> InfoDict:
        return super().info | self.__extra_info
