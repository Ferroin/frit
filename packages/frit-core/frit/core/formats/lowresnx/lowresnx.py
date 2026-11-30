# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''BASIC program files and embedded ROM data for LowRes NX.'''

import re

from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from .._platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta
from ...rom.header.fields import FieldType, HeaderFieldMeta
lazy from ...rom.header.exceptions import BadHeader
lazy from ...types.format import FormatMatch
lazy from ...util import stream_lock

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Final, Self

    from ...file import FileObjectInfo
    from ...rom.header.core import BaseHeader, VariableHeader
    from ...types.file import ROBinary

_PROBE_SIZE: Final = 16 * 1024
_TEXT_LIMIT: Final = 1024 * 1024
_ROM_LIMIT: Final = 32 * 1024
_ENTRY: Final = re.compile(rb'#([0-9]{1,2}):(.*)')
_HEX: Final = re.compile(rb'[0-9a-fA-F]*')
_TAG: Final = re.compile(rb"'[ \t]*(TITLE|AUTHOR)[ \t]*:[ \t]*(.*)", re.IGNORECASE)
# Detect complete command forms. In particular, a keyword followed by a
# colon or arbitrary prose is not enough evidence to identify renamed files.
_PAIR: Final = rb'-?\d+[ \t]*,[ \t]*-?\d+'
_NEXT_NUMBER: Final = rb'[ \t]*,[ \t]*-?\d+'
_NX_STATEMENT: Final = re.compile(
    rb'(?:WAIT[ \t]+VBL|ON[ \t]+(?:VBL|RASTER)[ \t]+(?:GOSUB|CALL)[ \t]+[A-Z0-9_]+'
    rb'|GAMEPAD[ \t]+[12]|TOUCHSCREEN|SPRITE[ \t]+VIEW[ \t]+(?:ON|OFF)'
    rb'|(?:SPRITE|CELL)[ \t]+' + _PAIR + rb'(?:' + _NEXT_NUMBER + rb'){1,3}'
    rb'|CELL(?:\.A|\.C|[ \t]+SIZE)[ \t]+' + _PAIR +
    rb'|BG[ \t]+COPY[ \t]+' + _PAIR + _NEXT_NUMBER + _NEXT_NUMBER + rb'[ \t]+TO[ \t]+' + _PAIR +
    rb'|BG[ \t]+SCROLL[ \t]+' + _PAIR + rb'[ \t]+TO[ \t]+' + _PAIR + rb'[ \t]+STEP[ \t]+' + _PAIR +
    rb')(?:[ \t]*\'.*)?',
    re.IGNORECASE,
)
_NX_COMMAND: Final = re.compile(
    rb'(?:ON[ \t]+(?:VBL|RASTER)|GAMEPAD|TOUCHSCREEN|SPRITE|CELL(?:\.A|\.C)?)(?:[ \t]|$)',
    re.IGNORECASE,
)
_BASIC_STATEMENT: Final = re.compile(
    rb'(?:PRINT|INPUT|FOR|IF|DO|DIM|END|GOTO|GOSUB|RETURN|CLS|CLW|DATA|RANDOMIZE|SUB|WAIT|FILL|'
    rb'TEXT|BG|PALETTE|SOUND|MUSIC|COLOR|ATTR|KEYBOARD|TRACE|SCROLL|FONT)(?:[ \t:"\']|$)'
    rb'|[A-Z][A-Z0-9_]*[$%]?(?:\([^)]*\))?[ \t]*=',
    re.IGNORECASE,
)


@dataclass(kw_only=True, frozen=True, slots=True)
class _Program:
    title: str | None
    author: str | None
    entries: tuple[int, ...]
    strong_match: bool


def _read_program(data: bytes, *, partial: bool = False) -> _Program:
    if len(data) > _TEXT_LIMIT or re.search(rb'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', data):
        raise BadHeader('LowRes NX files must be text and fit the size limit')

    tags: dict[bytes, str] = {}
    entries = {}
    current = None
    basic = strong = False
    for line in data.removeprefix(b'\xef\xbb\xbf').splitlines():
        if line.startswith(b'#'):
            entry = _ENTRY.fullmatch(line)
            if not entry:
                raise BadHeader('Invalid LowRes NX ROM entry header')
            current = int(entry[1])
            if current > 15 or current in entries:
                raise BadHeader('Duplicate or out-of-range LowRes NX ROM entry')
            entries[current] = 0
        elif current is not None:
            hex_data = line.replace(b' ', b'').replace(b'\t', b'')
            if not _HEX.fullmatch(hex_data):
                raise BadHeader('Invalid hexadecimal data in LowRes NX ROM entry')
            entries[current] += len(hex_data)
        elif tag := _TAG.fullmatch(line.lstrip()):
            tags.setdefault(tag[1].upper(), tag[2].strip().decode('utf-8', errors='replace'))
        else:
            statement = line.strip()
            strong |= bool(_NX_STATEMENT.fullmatch(statement))
            basic |= bool(_BASIC_STATEMENT.match(statement) or _NX_COMMAND.match(statement))

    if any(length % 2 for entry, length in entries.items() if not partial or entry != current) or sum(entries.values()) > _ROM_LIMIT * 2:
        raise BadHeader('Incomplete or oversized LowRes NX ROM data')
    strong |= any(length >= 2 for length in entries.values())
    if not basic and not strong and not entries:
        raise BadHeader('No recognizable LowRes NX program or ROM entries')
    return _Program(title=tags.get(b'TITLE'), author=tags.get(b'AUTHOR'), entries=tuple(entries), strong_match=strong)


def _title(header: BaseHeader) -> str | None:
    return cast('LowResNXHeader', header)._program.title


def _author(header: BaseHeader) -> str | None:
    return cast('LowResNXHeader', header)._program.author


def _entries(header: BaseHeader) -> list[int]:
    return list(cast('LowResNXHeader', header)._program.entries)


class LowResNXHeader(
    FixedHeader,
    name='LowRes NX program',
    regex=re.compile(rb'[^\x00]'),
    fields=(HeaderFieldMeta(name='First Byte', type=FieldType.INTEGER, size=1),),
    data=(
        HeaderDataMeta(name='Title', parser=_title),
        HeaderDataMeta(name='Author', parser=_author),
        HeaderDataMeta(name='ROM Entries', parser=_entries),
    ),
):
    '''Optional program tags and the indexes of its embedded ROM entries.'''
    __slots__ = ('_program',)

    _program: _Program

    def _init_header(self: Self, file: ROBinary) -> None:
        super()._init_header(file)
        with stream_lock(file):
            file.seek(0)
            data = file.read(_TEXT_LIMIT + 1)
        self._program = _read_program(data)


class LowResNX(
    FlatROM,
    name='LowRes NX Program',
    id='lowresnx-nx',
    file_extensions=frozenset({'.nx'}),
    platform=Platform.LOWRESNX,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=FileSizeConstraint(maximum=_TEXT_LIMIT),
    headers=(LowResNXHeader,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''LowRes NX source text with optional inline cartridge data.'''
    __slots__ = ()

    @classmethod
    def _probe_structure(cls: type[FlatROM], file: ROBinary, size: int) -> bool:
        data = file.read(_PROBE_SIZE)
        partial = len(data) < size
        if partial:
            data = data.rpartition(b'\n')[0]
        try:
            return _read_program(data, partial=partial).strong_match
        except BadHeader:
            return False

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch,
    ) -> FormatMatch:
        header = cast('LowResNXHeader', headers[LowResNXHeader.META.name])
        if result == FormatMatch.FULL_MATCH or header._program.strong_match:
            return result
        return FormatMatch.NO_MATCH


FORMATS: Final = (LowResNX,)
