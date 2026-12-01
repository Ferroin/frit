# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''WASM-4 cartridges are WebAssembly modules that import their memory from the console.

   Binary format of modules (preamble, sections, LEB128 integers, names, limits, imports, and exports):
   https://webassembly.github.io/spec/core/binary/modules.html
   https://webassembly.github.io/spec/core/binary/types.html
   https://webassembly.github.io/spec/core/binary/values.html

   The tag kind of imports, from the exception handling extension of the format:
   https://webassembly.github.io/exception-handling/core/binary/modules.html

   The 64 KiB memory of the console, its functions, and the `start` and `update` callbacks:
   https://wasm4.org/docs/reference/memory
   https://wasm4.org/docs/reference/functions

   Import of the memory and of the functions from the module `env`, and the 64 KiB limit on the size of a
   cartridge:
   https://github.com/aduros/wasm4/blob/main/runtimes/native/src/runtime.c
   https://github.com/aduros/wasm4/blob/main/cli/lib/bundle.js

   RetroAchievements identifies cartridges by the MD5 of the whole file:
   https://docs.retroachievements.org/developer-docs/game-identification.html
'''

from typing import TYPE_CHECKING
lazy from io import BytesIO

import pytest

from frit.core.formats.wasm4 import WASM4, WASM4Header
from frit.core.types.format import FormatMatch
lazy from frit.core.formats.wasm4.wasm4 import _parse_callbacks, _parse_imported_functions, _parse_memory_import
lazy from frit.core.registry import FORMAT_REGISTRY

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

    from tests.core.formats.conftest import HeaderFactory

_PREAMBLE: Final = b'\0asm\x01\0\0\0'
_HEADER_NAME: Final = WASM4Header.META.name


def _u32(value: int) -> bytes:
    '''Encode an unsigned integer in LEB128.'''
    ret = bytearray()

    while True:
        byte = value & 0x7f
        value >>= 7

        if not value:
            ret.append(byte)
            return bytes(ret)

        ret.append(byte | 0x80)


def _name(name: str) -> bytes:
    '''Encode a name as a length-prefixed UTF-8 string.'''
    raw = name.encode('utf-8')

    return _u32(len(raw)) + raw


def _vec(items: tuple[bytes, ...]) -> bytes:
    '''Encode a vector of already encoded items.'''
    return _u32(len(items)) + b''.join(items)


def _section(section: int, contents: bytes) -> bytes:
    '''Encode a section with the given ID.'''
    return bytes((section,)) + _u32(len(contents)) + contents


def _import(module: str, name: str, description: bytes) -> bytes:
    '''Encode an import with an already encoded description.'''
    return _name(module) + _name(name) + description


def _export(name: str, kind: int, index: int = 0) -> bytes:
    '''Encode an export.'''
    return _name(name) + bytes((kind,)) + _u32(index)


# Import descriptions: a function with type index 0, a memory of exactly one page, and a memory of at least one page.
_FUNCTION: Final = b'\x00\x00'
_MEMORY: Final = b'\x02\x01\x01\x01'
_MEMORY_UNBOUNDED: Final = b'\x02\x00\x01'

_MEMORY_IMPORT: Final = _import('env', 'memory', _MEMORY)

# The type section of a module with a single function type taking and returning nothing.
_TYPES: Final = _section(1, _vec((b'\x60\x00\x00',)))


def _build_cart(
    *,
    imports: tuple[bytes, ...] = (_MEMORY_IMPORT,),
    exports: tuple[bytes, ...] = (_export('start', 0), _export('update', 0, 1)),
    trailer: bytes = b'',
) -> bytes:
    '''Build a synthetic module holding a type section, the given imports and exports, and a custom section.'''
    return (
        _PREAMBLE + _TYPES + _section(2, _vec(imports)) + _section(7, _vec(exports)) + _section(0, _name('name') + b'\0' * 0x80) + trailer
    )


@pytest.mark.parametrize('ext, expected', (('.wasm', FormatMatch.FULL_MATCH), ('.bin', FormatMatch.STRUCTURE_MATCH)))
@pytest.mark.parametrize('memory', (_MEMORY, _MEMORY_UNBOUNDED))
def test_detection(ext: str, expected: FormatMatch, memory: bytes, tmp_path: Path) -> None:
    '''Modules that import their memory from the console MUST be detected, whatever its limits are.'''
    path = tmp_path / f'cart{ext}'
    path.write_bytes(_build_cart(imports=(_import('env', 'memory', memory),)))
    assert WASM4.file_match(path) == expected
    assert tuple(map(lambda x: x[0], FORMAT_REGISTRY.detect_format(path))) == (WASM4,)
    rom = WASM4(path)
    header = rom.headers[_HEADER_NAME]
    assert header['Magic'].value == b'\0asm'
    assert header['Version'].value == 1
    assert header['Memory Import'].value is True
    assert rom.hashes['retroachievements_hash'] == rom.hashes['md5']
    assert rom.hashes['libretro_crc'] == f'{str(rom.hashes["crc32"]).upper()}|crc'


def test_imported_functions(monkeypatch: pytest.MonkeyPatch) -> None:
    '''The functions imported from the console MUST be listed in the order of their imports.'''
    imports = (
        _import('env', 'blit', _FUNCTION),
        _MEMORY_IMPORT,
        _import('env', 'tone', _FUNCTION),
        _import('other', 'helper', _FUNCTION),  # a function of another module
        _import('env', 'table', b'\x01\x70\x00\x01'),  # a table of function references with a minimum size
        _import('env', 'limited', b'\x01\x70\x01\x01\x02'),  # a table with a minimum and a maximum size
        _import('env', 'global', b'\x03\x7f\x00'),  # an immutable 32-bit integer global
        _import('env', 'tag', b'\x04\x00\x00'),  # an exception tag with type index 0
        _import('env', 'textUtf8', _FUNCTION),
    )
    from unittest.mock import Mock

    import frit.core.formats.wasm4.wasm4 as implementation

    source = BytesIO(_build_cart(imports=imports))
    source.seek(3)
    parse = Mock(wraps=implementation._read_module)
    monkeypatch.setattr(implementation, '_read_module', parse)
    header = WASM4Header(source)
    assert header['Memory Import'].value is True
    assert header['Imported Functions'].value == ['blit', 'tone', 'textUtf8']
    assert header['Callbacks'].value == ['start', 'update']
    parse.assert_called_once_with(source)
    assert source.tell() == 3


@pytest.mark.parametrize('exports, expected', (
    ((_export('start', 0), _export('update', 0, 1)), ['start', 'update']),
    ((_export('update', 0), _export('start', 0, 1)), ['start', 'update']),
    ((_export('update', 0),), ['update']),
    ((_export('start', 0),), ['start']),
    ((), []),
    ((_export('other', 0), _export('update', 3)), []),  # a global named like a callback
    ((_export('_start', 0), _export('Update', 0)), []),
))
def test_callbacks(exports: tuple[bytes, ...], expected: list[str]) -> None:
    '''Only functions exported as `start` or `update` MUST be listed as callbacks.'''
    assert WASM4Header(BytesIO(_build_cart(exports=exports)))['Callbacks'].value == expected


def test_no_import_or_export_sections(tmp_path: Path) -> None:
    '''A module without imports MUST NOT match, as it does not use the memory of the console.'''
    path = tmp_path / 'cart.wasm'
    path.write_bytes(_PREAMBLE + _TYPES)
    assert WASM4.file_match(path) == FormatMatch.BAD_STRUCTURE


@pytest.mark.parametrize('imports', (
    (),
    (_import('env', 'blit', _FUNCTION),),
    (_import('env', 'mem', _MEMORY),),  # another name
    (_import('wasi_snapshot_preview1', 'memory', _MEMORY),),  # another module
    (_import('env', 'memory', _FUNCTION),),  # a function named like the memory
))
def test_other_modules(imports: tuple[bytes, ...], tmp_path: Path) -> None:
    '''WebAssembly modules that do not import the memory of the console MUST NOT match.'''
    path = tmp_path / 'cart.wasm'
    path.write_bytes(_build_cart(imports=imports))
    assert WASM4.file_match(path) == FormatMatch.BAD_STRUCTURE


@pytest.mark.parametrize('preamble', (b'\0asm\x02\0\0\0', b'\0asm\0\0\0\x01', b'\x7fELF\x01\0\0\0', b'wasm\x01\0\0\0'))
def test_bad_preamble(preamble: bytes, tmp_path: Path) -> None:
    '''Files without the magic bytes and version 1 of the binary format MUST NOT match.'''
    path = tmp_path / 'cart.wasm'
    path.write_bytes(preamble + _build_cart()[len(_PREAMBLE):])
    assert WASM4.file_match(path) == FormatMatch.BAD_STRUCTURE


@pytest.mark.parametrize('data', (
    _PREAMBLE + _section(2, _vec((_MEMORY_IMPORT,)))[:-1],  # section cut off by the end of the file
    _PREAMBLE + b'\x02',  # section without a size
    _PREAMBLE + _section(2, _u32(2) + _MEMORY_IMPORT),  # fewer imports than counted
    _PREAMBLE + _section(2, _vec((_MEMORY_IMPORT, _import('env', 'x', b'\x05\x00')))),  # unknown kind of import
    _PREAMBLE + _section(2, _vec((_MEMORY_IMPORT,))) + _section(7, _u32(1) + _name('update')),  # export cut off
    _PREAMBLE + b'\x02\x80\x80\x80\x80\x80\x00',  # section size encoded in more than five bytes
    _PREAMBLE + _section(2, _vec((_MEMORY_IMPORT,))) + b'\x07\xff',  # section size cut off
))
def test_malformed_sections(data: bytes, tmp_path: Path, header_factory: HeaderFactory) -> None:
    '''Modules whose sections cannot be parsed MUST NOT match, and MUST NOT report imports or exports.'''
    path = tmp_path / 'cart.wasm'
    path.write_bytes(data)
    assert WASM4.file_match(path) == FormatMatch.BAD_STRUCTURE
    header = header_factory(frozendict())
    assert _parse_memory_import(header, BytesIO(data)) is False
    assert _parse_callbacks(header, BytesIO(data)) == []
    assert _parse_imported_functions(header, BytesIO(data)) == []


@pytest.mark.parametrize('size, expected', (
    (0x7, False),
    (0x8, True),
    (0x1_0000, True),
    (0x1_0001, False),
))
def test_size_limits(size: int, expected: bool) -> None:
    '''Cartridges MUST hold a whole preamble and be at most 64 KiB in size.'''
    assert (size in WASM4.META.file_size) is expected


def test_largest_cart(tmp_path: Path) -> None:
    '''A cartridge of exactly 64 KiB MUST be detected, and a larger one MUST be invalid.'''
    cart = _build_cart()
    padding = 0x1_0000 - len(cart)
    # A custom section whose size takes three bytes to encode, so that its ID, size, and contents add up to the padding.
    path = tmp_path / 'cart.wasm'
    path.write_bytes(cart + _section(0, b'\0' * (padding - 4)))
    assert path.stat().st_size == 0x1_0000
    assert WASM4.file_match(path) == FormatMatch.FULL_MATCH
    path.write_bytes(cart + _section(0, b'\0' * (padding - 3)))
    assert WASM4.file_match(path) == FormatMatch.INVALID
