# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''DOSBox Pure game packages and configuration overlays.'''

import re

from typing import TYPE_CHECKING, cast

from .._helpers.zip_package import ZIP_ERRORS, ZIP_SIGNATURE_FIELDS, open_rom_zip
from .._platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import RANotSupported
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta
from ...types.exceptions import InvalidPath
from ...types.format import PRIORITY_DIRECTORY
lazy from ._filesystem import ZIPFilesystem
lazy from ...rom.header.exceptions import BadHeader

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Any, Final, Self
    from zipfile import ZipInfo

    from ...rom.header.core import BaseHeader
    from ...types.file import ROBinary
    from ...types.info import InfoDict

_ZIP_SIGNATURE: Final = re.compile(rb'PK(?:\x03\x04|\x05\x06)')


def _members(header: BaseHeader) -> list[str]:
    return [entry.filename for entry in cast('DOSBoxZIPHeader', header).entries if not entry.is_dir()]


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
    lr_crc=RANotSupported,
):
    '''A DOSBox Pure DOS game archive.'''
    __slots__ = ()

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        # The overlay has its own content and launch configurations. Preserve
        # it as a separate filesystem so examining the package never applies patches.
        try:
            overlay = DOSC(path.with_suffix('.dosc'))
        except (InvalidPath, FileNotFoundError, BadHeader):
            return
        self._parts['overlay'] = overlay['raw']
        self._parts['fs1'] = overlay['fs0']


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
    lr_crc=RANotSupported,
):
    '''ZIP package containing an overlay for a DOSBox Pure game archive.'''
    __slots__ = ()

    @property
    def info(self: Self) -> InfoDict:
        directory = cast('DOSBoxZIPHeader', self.headers['DOSBox Pure ZIP directory'])
        roots = (entry.filename.split('/', 1) for entry in directory.entries)
        configurations = sorted({root[1:-1] for root, *tail in roots if tail and root.startswith('[') and root.endswith(']')})
        return super().info | {'launch_configurations': tuple(configurations)}


FORMATS: Final = (DOSC, DOSZ)
