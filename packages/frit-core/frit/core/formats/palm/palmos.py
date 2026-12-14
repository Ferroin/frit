# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Palm OS record and resource databases.'''

import re

from struct import Struct
from typing import TYPE_CHECKING, cast

from .._platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...types.format import PRIORITY_DEFAULT, PRIORITY_STEP
lazy from ...util import file_size, stream_lock

if TYPE_CHECKING:
    from typing import Final

    from ...rom.header.core import BaseHeader
    from ...rom.header.data import ValidationStatus
    from ...types.file import ROBinary

_SIZE: Final = 0x4e
_RECORD: Final = Struct('>I4s')
_RESOURCE: Final = Struct('>4sHI')
_NUMERIC_FIELDS: Final = (
    'Creation Time', 'Modification Time', 'Backup Time', 'Modification Number', 'App Info Offset', 'Sort Info Offset',
)
_PALM_FIELDS: Final = (
    HeaderFieldMeta(name='Name', type=FieldType.FIXED_STRING, size=32),
    HeaderFieldMeta(name='Attributes', type=FieldType.INTEGER, size=2),
    HeaderFieldMeta(name='Version', type=FieldType.INTEGER, size=2),
    *(HeaderFieldMeta(name=name, type=FieldType.INTEGER, size=4) for name in _NUMERIC_FIELDS),
    HeaderFieldMeta(name='Type', type=FieldType.FIXED_STRING, size=4),
    HeaderFieldMeta(name='Creator', type=FieldType.FIXED_STRING, size=4),
    HeaderFieldMeta(name='Unique ID Seed', type=FieldType.INTEGER, size=4),
    HeaderFieldMeta(name='Next Record List', type=FieldType.INTEGER, size=4),
    HeaderFieldMeta(name='Entry Count', type=FieldType.INTEGER, size=2),
)


def _header_pattern(resource: bool, *, signature: bytes = b'') -> re.Pattern[bytes]:
    # On-disk names are nonempty, NUL-terminated strings, and bit zero of
    # the attributes selects the layout of the directory.
    attributes = re.escape(bytes(range(int(resource), 256, 2)))
    tail = rb'.{26}' + re.escape(signature) + rb'.{10}' if signature else rb'.{44}'
    return re.compile(
        rb'(?=[^\x00-\x1f\x7f]{1,31}\0).{33}[' + attributes + rb']' + tail,
        re.DOTALL,
    )


def _database_name(header: BaseHeader) -> str:
    return cast(bytes, header.fields['Name']).split(b'\0', 1)[0].decode('cp1252', errors='replace')


def _directory(header: BaseHeader, file: ROBinary) -> list[str] | None:
    fields = header.fields
    if fields['Next Record List'] != 0:
        return None

    # An untyped and unowned header can be indistinguishable from a
    # zero-filled area of a disk image or headerless cartridge.
    if fields['Type'] == fields['Creator'] == bytes(4):
        return None

    resource = bool(cast(int, fields['Attributes']) & 1)
    entry = _RESOURCE if resource else _RECORD
    length = cast(int, fields['Entry Count']) * entry.size
    end = _SIZE + length
    app_info = cast(int, fields['App Info Offset'])
    sort_info = cast(int, fields['Sort Info Offset'])

    with stream_lock(file):
        size = file_size(file)
        if end > size or any(offset and not end <= offset < size for offset in (app_info, sort_info)):
            return None
        file.seek(_SIZE)
        table = file.read(length)

    if len(table) != length:
        return None

    names = []
    for item in entry.iter_unpack(table):
        if resource:
            code, id_number, offset = item
            name = f'{code.decode("ascii", errors="replace")}:{id_number}'
        else:
            offset, flags_and_id = item
            name = flags_and_id[1:].hex()

        # Zero-length entries can point to EOF or share an offset.
        if not end <= offset <= size:
            return None
        names.append(name)
    return names


def _valid_directory(entries: list[str] | None) -> ValidationStatus:
    if entries is None:
        return (False, 'Palm OS database directory or data offset is invalid')
    return (True, '')


_PALM_DATA: Final[tuple[HeaderDataMeta, ...]] = (
    HeaderDataMeta(name='Name', parser=_database_name),
    *(HeaderDataMeta(name=name, type=int) for name in ('Attributes', 'Version', 'App Info Offset', 'Sort Info Offset', 'Entry Count')),
    HeaderDataMeta(name='Type', type=bytes),
    HeaderDataMeta(name='Creator', type=bytes),
    HeaderDataMeta(name='Entries', parser=_directory, validator=_valid_directory, must_validate=True),
)


class PDBHeader(FixedHeader, name='Palm OS record database header', regex=_header_pattern(False), fields=_PALM_FIELDS, data=_PALM_DATA):
    '''Database header and record IDs for a Palm OS record database.'''
    __slots__ = ()


class PRCHeader(FixedHeader, name='Palm OS resource database header', regex=_header_pattern(True), fields=_PALM_FIELDS, data=_PALM_DATA):
    '''Database header and resource types and IDs for a Palm OS resource database.'''
    __slots__ = ()


class PQAHeader(
    FixedHeader,
    name='Palm OS web clipping application header',
    regex=_header_pattern(False, signature=b'pqa clpr'),
    fields=_PALM_FIELDS,
    data=_PALM_DATA,
):
    '''Database header and record IDs for a Palm OS web clipping application.'''
    __slots__ = ()


class PDB(
    FlatROM,
    name='Palm OS Record Database',
    id='palm-pdb',
    file_extensions=frozenset({'.pdb'}),
    platform=Platform.PALM_OS,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=FileSizeConstraint(minimum=_SIZE),
    headers=(PDBHeader,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''A flat Palm OS database containing records.'''
    __slots__ = ()


class PRC(
    FlatROM,
    name='Palm OS Resource Database',
    id='palm-prc',
    file_extensions=frozenset({'.prc'}),
    platform=Platform.PALM_OS,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=FileSizeConstraint(minimum=_SIZE),
    headers=(PRCHeader,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''A flat Palm OS database containing typed resources.'''
    __slots__ = ()


class PQA(
    FlatROM,
    name='Palm OS Web Clipping Application',
    id='palm-pqa',
    file_extensions=frozenset({'.pqa'}),
    # PQA is a specialized Palm OS record database (`pqa ` / `clpr`) and must take precedence over generic PDB.
    priority=PRIORITY_DEFAULT - PRIORITY_STEP,
    platform=Platform.PALM_OS,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=FileSizeConstraint(minimum=_SIZE),
    headers=(PQAHeader,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''A Palm OS web clipping application stored in a record database.'''
    __slots__ = ()


FORMATS: Final = (PDB, PRC, PQA)
