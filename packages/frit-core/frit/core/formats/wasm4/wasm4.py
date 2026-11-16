# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM class for WASM-4 cartridges.

   A cartridge for the WASM-4 fantasy console is a WebAssembly module
   in the binary format of the WebAssembly specification, version 1
   (https://webassembly.github.io/spec/core/binary/modules.html). The
   console provides the memory of the module, which the module has to
   import as `memory` from the module `env`, along with the functions of
   the console that it uses. The console in turn calls the functions
   `start` and `update` if the cartridge exports them.'''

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
    'os',
    're',
    'typing',
)

import os
import re

from dataclasses import dataclass
from typing import TYPE_CHECKING

from .._platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RAFullMD5
from ...rom.header.core import BaseHeader, FixedHeader
from ...rom.header.data import HeaderDataMeta, validate_via_header_regex
from ...rom.header.fields import FieldType, HeaderFieldMeta

if TYPE_CHECKING:
    from typing import Final, Self

    from ...rom.header.data import ValidationStatus
    from ...types.file import ROBinary

WASM4_HEADER_REGEX: Final = re.compile(rb'\0asm\x01\0\0\0')

# The largest cartridge that the console accepts.
_MAX_CART_SIZE: Final = 64 * 1024

# The module that the console provides its memory and functions as.
_ENV_MODULE: Final = 'env'

# The name that the console provides its memory under.
_MEMORY_NAME: Final = 'memory'

# The functions that the console calls if a cartridge exports them.
_CALLBACKS: Final = ('start', 'update')

# IDs of the sections of a module that are inspected.
_IMPORT_SECTION: Final = 2
_EXPORT_SECTION: Final = 7

# Kinds of imports and exports.
_KIND_FUNCTION: Final = 0
_KIND_TABLE: Final = 1
_KIND_MEMORY: Final = 2
_KIND_GLOBAL: Final = 3
_KIND_TAG: Final = 4

# The largest number of bytes in the encoding of a 32-bit integer.
_MAX_U32_BYTES: Final = 5


class _Reader:
    '''Sequential reader for the binary format of WebAssembly modules.

       Raises ValueError when reading past the end of the data, or when
       the data is not validly encoded.'''
    __slots__ = (
        '__data',
        '__pos',
    )

    def __init__(self: Self, data: bytes) -> None:
        self.__data = data
        self.__pos = 0

    @property
    def remaining(self: Self) -> int:
        '''The number of bytes that are left to read.'''
        return len(self.__data) - self.__pos

    def read(self: Self, size: int) -> bytes:
        '''Read exactly `size` bytes.'''
        if size > self.remaining:
            raise ValueError('Unexpected end of data')

        ret = self.__data[self.__pos:self.__pos + size]
        self.__pos += size

        return ret

    def byte(self: Self) -> int:
        '''Read a single byte.'''
        return self.read(1)[0]

    def u32(self: Self) -> int:
        '''Read an unsigned 32-bit integer in LEB128 encoding.'''
        ret = 0

        for shift in range(0, 7 * _MAX_U32_BYTES, 7):
            b = self.byte()
            ret |= (b & 0x7f) << shift

            if not b & 0x80:
                return ret

        raise ValueError('Integer encoding is too long')

    def name(self: Self) -> str:
        '''Read a name, which is a length-prefixed UTF-8 string.'''
        return self.read(self.u32()).decode('utf-8', errors='replace')

    def limits(self: Self) -> None:
        '''Skip the limits of a table or memory.'''
        flags = self.byte()
        self.u32()

        if flags & 0x01:
            self.u32()


@dataclass(kw_only=True, frozen=True, slots=True)
class _Module:
    '''The parts of a WebAssembly module that identify and describe a cartridge.

       `imports` holds the module name, the name, and the kind of each
       import, and `exports` the name and the kind of each export.'''
    imports: tuple[tuple[str, str, int], ...] = ()
    exports: tuple[tuple[str, int], ...] = ()


def _read_import(reader: _Reader) -> tuple[str, str, int]:
    '''Read one entry of the import section.'''
    module = reader.name()
    name = reader.name()
    kind = reader.byte()

    match kind:
        case 0x00:  # Function: the index of its type.
            reader.u32()
        case 0x01:  # Table: the type of its elements and its limits.
            reader.byte()
            reader.limits()
        case 0x02:  # Memory: its limits.
            reader.limits()
        case 0x03:  # Global: its type and its mutability.
            reader.read(2)
        case 0x04:  # Tag: its attribute and the index of its type.
            reader.byte()
            reader.u32()
        case _:
            raise ValueError(f'Unknown import kind {kind:#04x}')

    return (module, name, kind)


def _read_export(reader: _Reader) -> tuple[str, int]:
    '''Read one entry of the export section.'''
    name = reader.name()
    kind = reader.byte()
    reader.u32()

    return (name, kind)


def _read_module(file: ROBinary) -> _Module | None:
    '''Read the imports and exports of a WebAssembly module, or None if its sections cannot be parsed.'''
    file.seek(WASM4Header.META.size, os.SEEK_SET)
    reader = _Reader(file.read(_MAX_CART_SIZE))
    imports: tuple[tuple[str, str, int], ...] = ()
    exports: tuple[tuple[str, int], ...] = ()

    try:
        while reader.remaining:
            section = reader.byte()
            contents = _Reader(reader.read(reader.u32()))

            if section == _IMPORT_SECTION:
                imports = tuple([_read_import(contents) for _ in range(contents.u32())])
            elif section == _EXPORT_SECTION:
                exports = tuple([_read_export(contents) for _ in range(contents.u32())])
    except ValueError:
        return None

    return _Module(imports=imports, exports=exports)


def _parse_memory_import(_header: BaseHeader, file: ROBinary) -> bool:
    '''Parse whether the module imports the memory that the console provides.'''
    module = _read_module(file)

    return module is not None and (_ENV_MODULE, _MEMORY_NAME, _KIND_MEMORY) in module.imports


def _validate_memory_import(imported: bool) -> ValidationStatus:
    '''Validate that the module imports the memory that the console provides.'''
    if imported:
        return (True, '')

    return (False, f'Module does not import {_ENV_MODULE}.{_MEMORY_NAME}')


def _parse_callbacks(_header: BaseHeader, file: ROBinary) -> list[str]:
    '''Parse which of the functions that the console calls are exported by the module.'''
    module = _read_module(file)

    if module is None:
        return []

    return [x for x in _CALLBACKS if (x, _KIND_FUNCTION) in module.exports]


def _parse_imported_functions(_header: BaseHeader, file: ROBinary) -> list[str]:
    '''Parse the names of the functions of the console that the module imports.'''
    module = _read_module(file)

    if module is None:
        return []

    return [x[1] for x in module.imports if x[0] == _ENV_MODULE and x[2] == _KIND_FUNCTION]


class WASM4Header(
    FixedHeader,
    name='WebAssembly module preamble',
    regex=WASM4_HEADER_REGEX,
    offset=0,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='Magic',
            type=FieldType.FIXED_STRING,
            size=4,
        ),
        HeaderFieldMeta(
            name='Version',
            type=FieldType.INTEGER,
            size=4,
            little_endian=True,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='Magic',
            type=bytes,
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Version',
            type=int,
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Memory Import',
            parser=_parse_memory_import,
            validator=_validate_memory_import,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Callbacks',
            parser=_parse_callbacks,
        ),
        HeaderDataMeta(
            name='Imported Functions',
            parser=_parse_imported_functions,
        ),
    ),
):
    '''Class for the preamble of WebAssembly modules that are WASM-4 cartridges.

       Every WebAssembly module in the binary format starts with the
       magic bytes 0x00 ‘asm’, followed by the version of the format
       as a little-endian 32-bit integer, which is 1. Both must be
       present for the class to recognize the header.

       The preamble is followed by the sections of the module, which
       have no fixed layout and are not part of the header. The
       remaining data entries are parsed from them instead:

       - ‘Memory Import’ indicates whether the module imports the
         memory `memory` from the module `env`, which is how the
         console provides its memory to a cartridge. A module that
         does not is not a WASM-4 cartridge, and is not recognized.
       - ‘Callbacks’ lists which of the functions `start` and `update`
         the module exports for the console to call.
       - ‘Imported Functions’ lists the functions that the module
         imports from the module `env`, which are those of the console
         that the cartridge uses.

       These are empty, or false, for modules whose sections cannot
       be parsed.'''
    __slots__ = ()


class WASM4(
    FlatROM,
    name='WASM-4 Cartridge',
    id='wasm4-wasm4',
    aliases=frozenset({
        'w4',
        'wasm-4',
        'wasm4',
    }),
    file_extensions=frozenset({
        '.wasm',
    }),
    platform=Platform.WASM_4,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=FileSizeConstraint(
        minimum=WASM4Header.META.size,
        maximum=_MAX_CART_SIZE,
    ),
    headers=(
        WASM4Header,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for WASM-4 cartridges.

       These are WebAssembly modules in the binary format of at most
       64 KiB in size that import their memory from the console. Other
       WebAssembly modules, which use the same file extension, are not
       recognized.'''
    __slots__ = ()
