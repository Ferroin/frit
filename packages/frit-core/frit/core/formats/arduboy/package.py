# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM classes for Arduboy and Arduboy FX games in `.arduboy` packages.

   A package is a ZIP archive holding a file named `info.json` that
   describes a game, along with the files that it refers to: one or
   more programs in Intel HEX format, each built for a particular
   device, the data that those programs read from the flash memory
   chip of the Arduboy FX, and pictures. Packages whose programs use
   that chip are for the Arduboy FX, and all others for the Arduboy.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'dataclasses',
    'frit.core.formats._platform',
    'frit.core.rom.base',
    'frit.core.rom.flat',
    'frit.core.rom.hash',
    'frit.core.rom.header.core',
    'frit.core.rom.header.data',
    'frit.core.rom.header.fields',
    'frit.core.types.format',
    'frit.core.types.frozen',
    'hashlib',
    'io',
    'json',
    'os',
    're',
    'typing',
    'zipfile',
    'zlib',
)

import hashlib
import json
import os
import re
import zipfile
import zlib

from dataclasses import dataclass
from io import BytesIO
from typing import TYPE_CHECKING

from .._platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import DeferredHash, LibRetroCRC
from ...rom.header.core import BaseHeader, FixedHeader
from ...rom.header.data import HeaderDataMeta, validate_via_header_regex
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...types.format import FormatMatch
from ...types.frozen import frozendict

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from typing import Final, Self

    from ...file import FileObjectInfo
    from ...rom.base import ROM, ROMPart
    from ...rom.header.core import VariableHeader
    from ...rom.header.data import ValidationStatus
    from ...types.file import ROBinary

ARDUBOY_PACKAGE_HEADER_REGEX: Final = re.compile(rb'PK\x03\x04')

# The file that describes the game of a package.
_INFO_NAME: Final = 'info.json'

# The largest package that is read.
_MAX_FILE_SIZE: Final = 64 * 1024 * 1024

# The largest description of a game that is read.
_MAX_INFO_SIZE: Final = 1024 * 1024

# The keys of a binary that name the data and the saved data that its
# program keeps in the flash memory chip of the Arduboy FX.
_FLASH_KEYS: Final = ('flashdata', 'flashsave')

# The general purpose flag of an archive member that marks its name as
# being encoded in UTF-8 instead of code page 437.
_UTF8_NAME_FLAG: Final = 0x800

# The bit of the external attributes of an archive member that marks
# a directory.
_DIRECTORY_ATTRIBUTE: Final = 0x10

# The extensions of the archive members that RetroAchievements hashes.
_HASHED_EXTENSIONS: Final = ('.hex', '.bin')

# Translation of the upper case ASCII letters and the backslash in the
# name of an archive member for the RetroAchievements hash.
_HASH_NAME_TRANSLATION: Final = bytes.maketrans(b'ABCDEFGHIJKLMNOPQRSTUVWXYZ\\', b'abcdefghijklmnopqrstuvwxyz/')

# Errors that reading a damaged or unsupported archive can raise.
_ARCHIVE_ERRORS: Final = (zipfile.BadZipFile, zlib.error, NotImplementedError, RuntimeError, ValueError, OSError)


@dataclass(kw_only=True, frozen=True, slots=True)
class _Package:
    '''The parts of a package that identify and describe a game.

       `info` holds the description of the game, `binaries` the
       entries of its list of binaries that name a program, and
       `members` the names of the files in the archive.'''
    info: Mapping[str, object] = frozendict()
    binaries: tuple[Mapping[str, object], ...] = ()
    members: frozenset[str] = frozenset()


def _open_archive(file: ROBinary | ROMPart) -> zipfile.ZipFile:
    '''Open a package as an archive, from a copy of its data that is limited in size.'''
    file.seek(0, os.SEEK_SET)

    return zipfile.ZipFile(BytesIO(file.read(_MAX_FILE_SIZE)))


def _read_package(file: ROBinary) -> _Package:
    '''Read the description of the game of a package, which is empty if the package does not hold a usable one.'''
    try:
        with _open_archive(file) as archive:
            member = archive.getinfo(_INFO_NAME)

            if member.file_size > _MAX_INFO_SIZE:
                return _Package()

            info = json.loads(archive.read(member))
            members = frozenset(archive.namelist())
    except (*_ARCHIVE_ERRORS, KeyError, RecursionError):
        return _Package()

    binaries = info.get('binaries') if isinstance(info, dict) else None

    if not isinstance(binaries, list):
        return _Package()

    return _Package(
        info=info,
        binaries=tuple([x for x in binaries if isinstance(x, dict) and isinstance(x.get('filename'), str)]),
        members=members,
    )


def _parse_binaries(_header: BaseHeader, file: ROBinary) -> list[str]:
    '''Parse the names of the programs of the package.'''
    return [str(x['filename']) for x in _read_package(file).binaries]


def _validate_binaries(binaries: list[str]) -> ValidationStatus:
    '''Validate that the package describes at least one program.'''
    if binaries:
        return (True, '')

    return (False, f'Package has no {_INFO_NAME} that lists a program')


def _parse_text(key: str) -> Callable[[BaseHeader, ROBinary], str | None]:
    '''Factory function for creating parsing functions for values of the description of the game.'''
    def f(_header: BaseHeader, file: ROBinary) -> str | None:
        value = _read_package(file).info.get(key)

        return str(value) if isinstance(value, (str, int, float)) else None

    return f


def _parse_devices(_header: BaseHeader, file: ROBinary) -> list[str]:
    '''Parse the devices that the programs of the package are built for, without duplicates.'''
    return list(dict.fromkeys([str(x['device']) for x in _read_package(file).binaries if isinstance(x.get('device'), str)]))


def _parse_flash_data(_header: BaseHeader, file: ROBinary) -> bool:
    '''Parse whether a program of the package keeps data in the flash memory chip of the Arduboy FX.'''
    return any(isinstance(x.get(k), str) for x in _read_package(file).binaries for k in _FLASH_KEYS)


def _parse_missing_files(_header: BaseHeader, file: ROBinary) -> list[str]:
    '''Parse the names of the programs and flash memory data that the package refers to but does not hold.'''
    package = _read_package(file)
    names = [x[k] for x in package.binaries for k in ('filename', *_FLASH_KEYS) if isinstance(x.get(k), str)]

    return list(dict.fromkeys([str(x) for x in names if x not in package.members]))


def _validate_missing_files(missing: list[str]) -> ValidationStatus:
    '''Validate that the package holds every file that it refers to.'''
    if missing:
        return (False, f'Package does not hold {", ".join(missing)}')

    return (True, '')


class ArduboyPackageHeader(
    FixedHeader,
    name='Arduboy package header',
    regex=ARDUBOY_PACKAGE_HEADER_REGEX,
    offset=0,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='Signature',
            type=FieldType.FIXED_STRING,
            size=4,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='Signature',
            type=bytes,
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Binaries',
            parser=_parse_binaries,
            validator=_validate_binaries,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Schema Version',
            parser=_parse_text('schemaVersion'),
        ),
        HeaderDataMeta(
            name='Title',
            parser=_parse_text('title'),
        ),
        HeaderDataMeta(
            name='Author',
            parser=_parse_text('author'),
        ),
        HeaderDataMeta(
            name='Version',
            parser=_parse_text('version'),
        ),
        HeaderDataMeta(
            name='Date',
            parser=_parse_text('date'),
        ),
        HeaderDataMeta(
            name='Devices',
            parser=_parse_devices,
        ),
        HeaderDataMeta(
            name='Flash Data',
            parser=_parse_flash_data,
        ),
        HeaderDataMeta(
            name='Missing Files',
            parser=_parse_missing_files,
            validator=_validate_missing_files,
        ),
    ),
):
    '''Class for the headers of Arduboy packages.

       A package is a ZIP archive, so the only header that it has is
       the signature of the first file in the archive, which must be
       present for the class to recognize the header.

       The remaining data entries are parsed from the file
       `info.json` in the archive, which describes the game:

       - ‘Binaries’ lists the names of the programs of the package,
         from the `filename` of each entry of the list `binaries`. A
         package that does not list a program is not recognized.
       - ‘Schema Version’, ‘Title’, ‘Author’, ‘Version’, and ‘Date’
         are the values of the same names, and are None if the
         description does not hold them.
       - ‘Devices’ lists the devices that the programs are built for,
         from the `device` of each binary.
       - ‘Flash Data’ indicates whether any binary names data
         (`flashdata`) or saved data (`flashsave`) that its program
         keeps in the flash memory chip of the Arduboy FX.
       - ‘Missing Files’ lists the programs and flash memory data
         that the description names but the archive does not hold,
         and is validated to be empty.'''
    __slots__ = ()


class RAArduboyPackageMD5(
    DeferredHash,
    name='Custom (MD5 of names, CRC32s, and sizes of programs and flash data)',
):
    '''Deferred hash for the RetroAchievements hash of Arduboy packages.

       This is the MD5 of a record for each file in the archive whose
       name ends with `.hex` or `.bin`, with the records sorted as
       bytes. A record is the name of the file with upper case ASCII
       letters made lower case and backslashes replaced by slashes,
       a zero byte, the CRC32 of the file as a little-endian 32-bit
       integer, and its size as a little-endian 64-bit integer.

       The value is empty for packages that cannot be read.'''
    __slots__ = (
        '__value',
    )

    def __init__(self: Self) -> None:
        self.__value = ''

    def update(self: Self, rom: ROM) -> None:
        records = []

        try:
            with _open_archive(rom['patched']) as archive:
                members = archive.infolist()
        except _ARCHIVE_ERRORS:
            return

        for member in members:
            name = member.orig_filename.encode('utf-8' if member.flag_bits & _UTF8_NAME_FLAG else 'cp437')

            if name.endswith((b'/', b'\\')) or member.external_attr & _DIRECTORY_ATTRIBUTE:
                continue

            if len(name) > 4 and member.orig_filename.lower().endswith(_HASHED_EXTENSIONS):
                records.append(
                    name.translate(_HASH_NAME_TRANSLATION) + b'\0' + member.CRC.to_bytes(4, 'little') + member.file_size.to_bytes(8, 'little')
                )

        self.__value = hashlib.md5(b''.join(sorted(records)), usedforsecurity=False).hexdigest()

    @property
    def value(self: Self) -> str:
        return self.__value


def _match_flash_data(
    flash_data: bool,
    headers: Mapping[str, FixedHeader | VariableHeader],
    result: FormatMatch,
) -> FormatMatch:
    '''Decide whether a package is for the Arduboy FX, if `flash_data` is set, or for the Arduboy otherwise.'''
    if headers[ArduboyPackageHeader.META.name]['Flash Data'].value is not flash_data:
        return FormatMatch.BAD_STRUCTURE

    return result


_FILE_SIZE: Final = FileSizeConstraint(
    minimum=ArduboyPackageHeader.META.size + 1,
    maximum=_MAX_FILE_SIZE,
)


class ArduboyPackage(
    FlatROM,
    name='Arduboy Game Package',
    id='arduboy-arduboy-package',
    aliases=frozenset({
        'arduboy-package',
    }),
    file_extensions=frozenset({
        '.arduboy',
    }),
    platform=Platform.ARDUBOY,
    media_types=(ROMMedia.DIGITAL_ARCHIVE,),
    file_size=_FILE_SIZE,
    headers=(
        ArduboyPackageHeader,
    ),
    ra_hash=RAArduboyPackageMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for Arduboy games in `.arduboy` packages.

       These are ZIP archives holding a description of the game in
       the file `info.json` along with the programs that it lists.

       Packages with a program that keeps data in the flash memory
       chip of the Arduboy FX do not match.'''
    __slots__ = ()

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch
    ) -> FormatMatch:
        return _match_flash_data(False, headers, result)


class ArduboyFXPackage(
    FlatROM,
    name='Arduboy FX Game Package',
    id='arduboy-arduboy-fx-package',
    aliases=frozenset({
        'arduboy-fx-package',
    }),
    file_extensions=frozenset({
        '.arduboy',
    }),
    platform=Platform.ARDUBOY_FX,
    media_types=(ROMMedia.DIGITAL_ARCHIVE,),
    file_size=_FILE_SIZE,
    headers=(
        ArduboyPackageHeader,
    ),
    ra_hash=RAArduboyPackageMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for Arduboy FX games in `.arduboy` packages.

       These have the same structure as Arduboy packages, and
       additionally hold the data that their programs keep in the
       flash memory chip of the console.

       Packages without a program that keeps data in the flash memory
       chip do not match.'''
    __slots__ = ()

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch
    ) -> FormatMatch:
        return _match_flash_data(True, headers, result)
