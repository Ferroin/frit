# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM formats for DOOM engine WADs, PK3s, and DeHackEd patches.'''

import re

from struct import Struct
from typing import TYPE_CHECKING, cast
lazy import zipfile

from .._platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...types.format import PRIORITY_DIRECTORY
lazy from ...rom.header.exceptions import BadHeader
lazy from ...types.format import FormatMatch
lazy from ...util import file_size, stream_lock

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from typing import Final

    from ...file import FileObjectInfo
    from ...rom.header.core import BaseHeader, VariableHeader
    from ...rom.header.data import ValidationStatus
    from ...types.file import ROBinary

# WAD directory entries use signed little-endian offsets and lengths.
_WAD_LUMP: Final = Struct('<ii8s')
_WAD_HEADER_SIZE: Final = 12


def _wad_lumps(header: BaseHeader, file: ROBinary) -> list[str] | None:
    '''Read the directory in file order, retaining duplicate names and markers.'''
    count = cast(int, header.fields['Lump Count'])
    directory = cast(int, header.fields['Directory Offset'])

    with stream_lock(file):
        size = file_size(file)

        if count < 0 or directory < _WAD_HEADER_SIZE or directory + count * _WAD_LUMP.size > size:
            return None

        file.seek(directory)
        names = []

        # Read the directory in batches to avoid buffering the entire table.
        for start in range(0, count, 4096):
            length = min(count - start, 4096) * _WAD_LUMP.size
            entries = file.read(length)

            if len(entries) != length:
                return None

            for offset, length, name in _WAD_LUMP.iter_unpack(entries):
                if length < 0 or (length and (offset < _WAD_HEADER_SIZE or offset + length > size)):
                    return None
                names.append(name.split(b'\0', 1)[0].decode('ascii', errors='replace'))

    return names


def _valid_wad_lumps(names: list[str] | None) -> ValidationStatus:
    if names is None:
        return (False, 'WAD directory or lump is outside the file')
    return (True, '')


class WADHeader(
    FixedHeader,
    name='WAD header',
    regex=re.compile(rb'[IP]WAD.{8}', re.DOTALL),
    fields=(
        HeaderFieldMeta(name='Signature', type=FieldType.FIXED_STRING, size=4),
        HeaderFieldMeta(name='Lump Count', type=FieldType.SIGNED_INTEGER, size=4, little_endian=True),
        HeaderFieldMeta(name='Directory Offset', type=FieldType.SIGNED_INTEGER, size=4, little_endian=True),
    ),
    data=(
        HeaderDataMeta(name='Signature', type=bytes),
        HeaderDataMeta(name='Lump Count', type=int),
        HeaderDataMeta(name='Directory Offset', type=int),
        HeaderDataMeta(name='Lumps', parser=_wad_lumps, validator=_valid_wad_lumps, must_validate=True),
    ),
):
    '''Identify IWAD and PWAD archives and check the bounds of their directories and nonempty lumps.'''
    __slots__ = ()


# ZIP paths used as resource namespaces or for engine data outside a namespace.
_PK3_DIRECTORIES: Final = frozenset({
    'acs', 'brightmaps', 'colormaps', 'flats', 'graphics', 'hires', 'maps', 'models', 'music',
    'patches', 'sounds', 'sprites', 'textures', 'voxels', 'zscript',
})
_PK3_ROOT_LUMPS: Final = frozenset({
    'animdefs', 'cvarinfo', 'decorate', 'dehacked', 'gameinfo', 'gldefs', 'iwadinfo', 'keyconf', 'language',
    'loadacs', 'mapinfo', 'menudef', 'modeldef', 'playpal', 'sbarinfo', 'sndinfo', 'sndseq', 'terrain',
    'texture1', 'texture2', 'umapinfo', 'zmapinfo', 'zscript',
})


def _pk3_resource(name: str) -> bool:
    '''Recognize a DOOM resource path without opening its payload.'''
    path = name.lower()
    if path.startswith('filter/'):
        game, _, path = path.removeprefix('filter/').partition('/')
        if not game:
            return False

    root, slash, _ = path.partition('/')
    if slash:
        return root in _PK3_DIRECTORIES

    return root.endswith('.wad') or root.rsplit('.', 1)[0] in _PK3_ROOT_LUMPS


def _pk3_members(_header: BaseHeader, file: ROBinary) -> list[str] | None:
    '''Read file names from the central directory without decompressing or extracting members.'''
    try:
        with stream_lock(file), zipfile.ZipFile(file) as archive:
            names = [entry.filename for entry in archive.infolist() if not entry.is_dir()]
    except (zipfile.BadZipFile, UnicodeError, OSError, ValueError, NotImplementedError):
        return None

    return names


def _valid_pk3_members(names: list[str] | None) -> ValidationStatus:
    if names is None:
        return (False, 'Invalid ZIP directory')
    if not any(map(_pk3_resource, names)):
        return (False, 'ZIP directory has no recognized DOOM resources')
    return (True, '')


class PK3Header(
    FixedHeader,
    name='PK3 directory',
    regex=re.compile(rb'PK\x03\x04'),
    fields=(
        HeaderFieldMeta(name='Signature', type=FieldType.FIXED_STRING, size=4),
    ),
    data=(
        HeaderDataMeta(name='Members', parser=_pk3_members, validator=_valid_pk3_members, must_validate=True),
    ),
):
    '''Recognize ZIP files that contain DOOM engine resources.'''
    __slots__ = ()


_PATCH_SIGNATURE_SIZE: Final = 4096
_PATCH_PROBE_SIZE: Final = 16 * 1024
_PATCH_SIZE: Final = 1024 * 1024
_PATCH_SIGNATURE: Final = re.compile(rb'Patch File for DeHackEd v(\d+(?:\.\d+)+)', re.IGNORECASE)
_CLASSIC_SECTION: Final = re.compile(
    rb'(Thing|Frame|Pointer|Sound|Ammo|Weapon|Sprite|Cheat|Misc)\s+\d+(?:\s+\([^)]*\))?',
    re.IGNORECASE,
)
_TEXT_SECTION: Final = re.compile(rb'Text\s+(\d{1,10})\s+(\d{1,10})', re.IGNORECASE)
_EXTENDED_SECTION: Final = re.compile(rb'\[(STRINGS|PARS|CODEPTR|HELPER|SPRITES|SOUNDS|MUSIC)\]', re.IGNORECASE)
_INCLUDE: Final = re.compile(rb'INCLUDE\s+\S.*', re.IGNORECASE)


# Use recognizable patch records as evidence when there is no signature or
# usable extension. In particular, arbitrary INI keys are not BEX evidence.
_BEX_RECORDS: Final = {
    b'[STRINGS]': re.compile(
        rb'(?:[PT]?HUSTR_[A-Z0-9_]+|GOT[A-Z0-9]+|PD_[A-Z0-9_]+|[ECTP]\d+TEXT|QUITMSG)'
        rb'[ \t]*=[ \t]*\S.*', re.IGNORECASE,
    ),
    b'[CODEPTR]': re.compile(rb'FRAME[ \t]+\d+[ \t]*=[ \t]*[A-Z_][A-Z0-9_]*', re.IGNORECASE),
    b'[HELPER]': re.compile(rb'TYPE[ \t]*=[ \t]*\d+', re.IGNORECASE),
    b'[PARS]': re.compile(rb'PAR[ \t]+\d+[ \t]+\d+(?:[ \t]+\d+)?', re.IGNORECASE),
}


def _patch_signature(first_line: bytes) -> re.Match[bytes] | None:
    return _PATCH_SIGNATURE.fullmatch(first_line.removeprefix(b'\xef\xbb\xbf').strip())


def _patch_version(_header: BaseHeader, file: ROBinary) -> str | None:
    with stream_lock(file):
        file.seek(0)
        first_line = file.read(_PATCH_SIGNATURE_SIZE).partition(b'\n')[0]

    signature = _patch_signature(first_line)
    return signature[1].decode('ascii') if signature else None


def _scan_patch(data: bytes, *, partial: bool = False) -> tuple[list[str], bool]:
    '''Index sections and find distinctive BEX records outside of text payloads.'''
    if len(data) > _PATCH_SIZE or b'\0' in data:
        raise BadHeader('Patch is not text or exceeds the size limit')

    data = data.removeprefix(b'\xef\xbb\xbf').replace(b'\r\n', b'\n')
    sections = []
    pos = 0
    continuation = False
    extended = b''
    distinctive = False

    while pos < len(data):
        end = data.find(b'\n', pos)
        end = len(data) if end == -1 else end
        line = data[pos:end].strip()
        pos = min(end + 1, len(data))

        if continuation:
            continuation = line.endswith(b'\\')
        elif section := _EXTENDED_SECTION.fullmatch(line):
            sections.append(section[0].decode('ascii').upper())
            extended = section[0].upper()
        elif section := _CLASSIC_SECTION.fullmatch(line):
            sections.append(section[1].decode('ascii').title())
            extended = b''
        elif section := _TEXT_SECTION.fullmatch(line):
            sections.append('Text')
            extended = b''
            pos += int(section[1]) + int(section[2])
            if pos > len(data):
                if partial:
                    break
                raise BadHeader('Truncated DeHackEd text replacement')
        elif _INCLUDE.fullmatch(line):
            sections.append('INCLUDE')
        elif line.startswith(b'[') and line.endswith(b']'):
            extended = b''
        elif extended:
            record = _BEX_RECORDS.get(extended)
            distinctive |= record is not None and record.fullmatch(line.rstrip(b'\\').rstrip()) is not None
            if extended == b'[STRINGS]' and b'=' in line and not line.startswith(b'#'):
                continuation = line.endswith(b'\\')

    return sections, distinctive


def _patch_sections(_header: BaseHeader, file: ROBinary) -> list[str]:
    with stream_lock(file):
        file.seek(0)
        return _scan_patch(file.read(_PATCH_SIZE + 1))[0]


def _uses_bex(sections: Sequence[object]) -> bool:
    return any(isinstance(section, str) and (section.startswith('[') or section == 'INCLUDE') for section in sections)


def _is_bex_patch(header: BaseHeader) -> bool:
    sections = header['Sections'].value
    return isinstance(sections, list) and _uses_bex(sections)


def _valid_patch(sections: list[str], header: BaseHeader, _file: ROBinary) -> ValidationStatus:
    if not _uses_bex(sections) and header['DeHackEd Version'].value is None:
        return (False, 'No DeHackEd signature or BEX extension found')
    return (True, '')


class DoomPatchHeader(
    FixedHeader,
    name='DeHackEd patch',
    regex=re.compile(rb'[^\x00]'),
    fields=(
        HeaderFieldMeta(name='First Byte', type=FieldType.INTEGER, size=1),
    ),
    data=(
        HeaderDataMeta(name='DeHackEd Version', parser=_patch_version),
        HeaderDataMeta(name='Sections', parser=_patch_sections, validator=_valid_patch, must_validate=True),
    ),
):
    '''Read a DeHackEd signature and index the recognized patch sections.'''
    __slots__ = ()


class BEX(
    FlatROM,
    name='Boom Extended DeHackEd Patch',
    id='doom-bex',
    file_extensions=frozenset({'.bex'}),
    platform=Platform.DOOM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=FileSizeConstraint(minimum=1, maximum=_PATCH_SIZE),
    headers=(DoomPatchHeader,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''A DeHackEd patch that uses Boom extensions or has a BEX filename.'''
    __slots__ = ()

    @classmethod
    def _probe_structure(cls: type[FlatROM], file: ROBinary, size: int) -> bool:
        data = file.read(_PATCH_PROBE_SIZE)
        if _patch_signature(data[:_PATCH_SIGNATURE_SIZE].partition(b'\n')[0]):
            return True
        partial = len(data) < size
        if partial:
            data = data.rpartition(b'\n')[0]
        try:
            return _scan_patch(data, partial=partial)[1]
        except BadHeader:
            return False

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch,
    ) -> FormatMatch:
        if result == FormatMatch.FULL_MATCH or _is_bex_patch(headers[DoomPatchHeader.META.name]):
            return result
        return FormatMatch.NO_MATCH


class DeHackEd(
    FlatROM,
    name='DeHackEd Patch',
    id='doom-deh',
    file_extensions=frozenset({'.deh'}),
    platform=Platform.DOOM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=FileSizeConstraint(minimum=1, maximum=_PATCH_SIZE),
    headers=(DoomPatchHeader,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''A classic text-format DeHackEd patch.'''
    __slots__ = ()

    @classmethod
    def _probe_structure(cls: type[FlatROM], file: ROBinary, size: int) -> bool:
        return _patch_signature(file.read(_PATCH_SIGNATURE_SIZE).partition(b'\n')[0]) is not None

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch,
    ) -> FormatMatch:
        if _is_bex_patch(headers[DoomPatchHeader.META.name]):
            return FormatMatch.NO_MATCH
        return result


class PK3(
    FlatROM,
    name='DOOM Engine Mod Archive in PK3 Format',
    id='doom-pk3',
    priority=PRIORITY_DIRECTORY,
    file_extensions=frozenset({'.pk3'}),
    platform=Platform.DOOM,
    media_types=(ROMMedia.DIGITAL_ARCHIVE,),
    file_size=FileSizeConstraint(minimum=22),
    headers=(PK3Header,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''A ZIP archive of resources for a DOOM engine game.'''
    __slots__ = ()


class WAD(
    FlatROM,
    name='DOOM Engine WAD Archive',
    id='doom-wad',
    priority=PRIORITY_DIRECTORY,
    file_extensions=frozenset({'.wad'}),
    platform=Platform.DOOM,
    media_types=(ROMMedia.DIGITAL_ARCHIVE,),
    file_size=FileSizeConstraint(minimum=_WAD_HEADER_SIZE),
    headers=(WADHeader,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''An IWAD or PWAD archive of DOOM engine lumps.'''
    __slots__ = ()


FORMATS: Final = (
    BEX,
    DeHackEd,
    PK3,
    WAD,
)
