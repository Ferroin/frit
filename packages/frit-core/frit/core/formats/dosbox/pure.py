# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''DOSBox Pure game packages and configuration overlays.'''

import re

from typing import TYPE_CHECKING, Any, ClassVar, Final, Self, cast
lazy from datetime import datetime

from ..platform import Platform
from ...rom.base import AuxiliaryFile, AuxiliaryRole, FileSizeConstraint, ROMFSDir, ROMFSFile, ROMFSImage, ROMMedia, ROMPart
from ...rom.flat import FlatROM
from ...rom.fs.filesystem import _Extent, _Stream
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.header.core import BaseHeader, FixedHeader
from ...rom.header.data import HeaderDataMeta
from ...rom.helpers.zip_package import ZIP_SIGNATURE_FIELDS
from ...types.format import PRIORITY_DIRECTORY
lazy from ...file.expansion import open_zip_entry
lazy from ...rom.exceptions import ROMTooSmall
lazy from ...rom.header.exceptions import BadHeader
lazy from ...rom.helpers.zip_package import ZIP_ERRORS, open_rom_zip
lazy from ...types.exceptions import InvalidPath

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path
    from zipfile import ZipInfo

    from ...types.file import ROBinary
    from ...types.info import InfoDict

class _ZIPMember(_Stream, ROMFSFile):
    __slots__ = ('_entry', '_image')

    FORMAT: ClassVar[str] = 'DOSBox Pure ZIP'

    def __init__(self: Self, image: ZIPFilesystem, source: ROMPart, entry: ZipInfo, name: str) -> None:
        super().__init__(source, (_Extent(start=0, size=entry.file_size),), name)
        self._entry = entry
        self._image = image
        try:
            self._stat_metadata['modified'] = datetime(*entry.date_time).isoformat()
        except ValueError:
            pass

    @property
    def fs_image(self: Self) -> ROMFSImage:
        return self._image

    def _read_extent(self: Self, extent: _Extent, offset: int, count: int) -> bytes:
        try:
            with open_rom_zip(self._source) as archive, open_zip_entry(archive, self._entry) as member:
                member.seek(offset)
                return member.read(count)
        except ZIP_ERRORS as error:
            raise ValueError(f'Cannot read ZIP member {self._entry.filename!r}') from error


class _ZIPDirectory(ROMFSDir):
    __slots__ = ('_entries', '_image', '_name')

    def __init__(self: Self, image: ZIPFilesystem, name: str) -> None:
        self._entries: dict[str, _ZIPDirectory | _ZIPMember] = {}
        self._image = image
        self._name = name

    @property
    def children(self: Self) -> Mapping[str, ROMFSDir | ROMFSFile]:
        return frozendict(self._entries)

    @property
    def fs_image(self: Self) -> ROMFSImage:
        return self._image

    @property
    def name(self: Self) -> str:
        return self._name

    def add_directory(self: Self, name: str) -> _ZIPDirectory | None:
        entry = self._entries.get(name)
        if isinstance(entry, _ZIPMember):
            return None
        if entry is None:
            entry = _ZIPDirectory(self._image, name)
            self._entries[name] = entry
        return entry

    def add_member(self: Self, source: ROMPart, entry: ZipInfo, name: str) -> None:
        if name not in self._entries:
            self._entries[name] = _ZIPMember(self._image, source, entry, name)


def _zip_entry_is_dir(entry: ZipInfo) -> bool:
    '''Recognize directory markers written with either ZIP path separator.'''
    return entry.is_dir() or entry.orig_filename.endswith('\\')


class ZIPFilesystem(_Stream, ROMFSImage):
    '''The ZIP directory as a filesystem and the archive as its byte stream.'''
    __slots__ = ('_root',)

    FORMAT: ClassVar[str] = 'DOSBox Pure ZIP'

    def __init__(self: Self, source: ROMPart, entries: Sequence[ZipInfo]) -> None:
        super().__init__(source, (_Extent(start=0, size=source.size),), self.FORMAT)
        self._root = _ZIPDirectory(self, self.FORMAT)
        for entry in entries:
            path = entry.orig_filename.replace('\\', '/').removesuffix('/').split('/')
            if any(part in ('', '.', '..') or ':' in part or '\x00' in part for part in path):
                continue
            directory = self._root
            is_directory = _zip_entry_is_dir(entry)
            parents = path if is_directory else path[:-1]
            for name in parents:
                child = directory.add_directory(name)
                if child is None:
                    break
                directory = child
            else:
                if not is_directory:
                    directory.add_member(source, entry, path[-1])

    @property
    def fs_image(self: Self) -> ROMFSImage:
        return self

    @property
    def children(self: Self) -> Mapping[str, ROMFSDir | ROMFSFile]:
        return self._root.children


_ZIP_SIGNATURE: Final = re.compile(rb'PK(?:\x03\x04|\x05\x06)')


def _members(header: BaseHeader) -> list[str]:
    return [entry.filename for entry in cast('DOSBoxZIPHeader', header).entries if not _zip_entry_is_dir(entry)]


class DOSBoxZIPHeader(
    FixedHeader,
    name='DOSBox Pure ZIP directory',
    regex=_ZIP_SIGNATURE,
    fields=ZIP_SIGNATURE_FIELDS,
    data=(HeaderDataMeta(name='Members', parser=_members),),
):
    '''Validate the ZIP directory and expose the package members.'''
    __slots__ = ('entries',)
    entries: tuple[ZipInfo, ...]

    def _init_header(self: Self, file: ROBinary) -> None:
        super()._init_header(file)
        try:
            with open_rom_zip(file) as archive:
                self.entries = tuple(archive.infolist())
        except ZIP_ERRORS as error:
            raise BadHeader('Invalid DOSBox Pure ZIP directory') from error


class _DOSBoxArchive(FlatROM, base=True):
    '''Shared access to the ZIP filesystem of a DOSBox Pure package.'''
    __slots__ = ()

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        directory = cast('DOSBoxZIPHeader', self.headers['DOSBox Pure ZIP directory'])
        self._parts['fs0'] = ZIPFilesystem(self._parts['data'], directory.entries)

    @classmethod
    def _probe_structure(cls: type[FlatROM], file: ROBinary, size: int) -> bool:
        # ZIP framing alone cannot distinguish a DOSBox package.
        return False



class DOSZ(
    _DOSBoxArchive,
    name='DOSBox Pure Game Package (DOSZ)',
    id='dosbox-pure-dosz',
    priority=PRIORITY_DIRECTORY,
    file_extensions=frozenset({'.dosz'}),
    platform=Platform.MS_DOS,
    media_types=(ROMMedia.DIGITAL_ARCHIVE,),
    headers=(DOSBoxZIPHeader,),
    file_size=FileSizeConstraint(minimum=22),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''A DOSBox Pure DOS game archive.'''
    __slots__ = ('_overlay_paths',)

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        # The overlay has its own content and launch configurations. Preserve
        # it as a separate filesystem so examining the package never applies patches.
        self._overlay_paths: tuple[Path, ...] = ()
        try:
            overlay = DOSC(path.with_suffix('.dosc'), skip_container_formats=self.skip_container_formats)
        except (InvalidPath, OSError, BadHeader, ROMTooSmall):
            return
        self._parts['overlay'] = overlay['raw']
        self._parts['fs1'] = overlay['fs0']
        self._overlay_paths = (overlay.primary_path,)

    def _auxiliary_files(self: Self) -> tuple[AuxiliaryFile, ...]:
        '''The softpatches of the package, followed by the optional same-stem DOSC overlay when it opened successfully.'''
        files = super()._auxiliary_files()
        known = {item.path for item in files}
        return (*files, *(AuxiliaryFile(path=path, role=AuxiliaryRole.OTHER) for path in self._overlay_paths if path not in known))


class DOSC(
    _DOSBoxArchive,
    name='DOSBox Pure Configuration Overlay (DOSC)',
    id='dosbox-pure-dosc',
    priority=PRIORITY_DIRECTORY,
    file_extensions=frozenset({'.dosc'}),
    platform=Platform.MS_DOS,
    media_types=(ROMMedia.DIGITAL_ARCHIVE,),
    headers=(DOSBoxZIPHeader,),
    file_size=FileSizeConstraint(minimum=22),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''ZIP package containing an overlay for a DOSBox Pure game archive.'''
    __slots__ = ()

    @property
    def info(self: Self) -> InfoDict:
        directory = cast('DOSBoxZIPHeader', self.headers['DOSBox Pure ZIP directory'])
        roots = (entry.filename.replace('\\', '/').split('/', 1) for entry in directory.entries)
        configurations = sorted({root[1:-1] for root, *tail in roots if tail and len(root) > 2 and root[0] == '[' and root[-1] == ']'})
        return super().info | {'launch_configurations': tuple(configurations)}


FORMATS: Final = (DOSC, DOSZ)
