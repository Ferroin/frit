# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''DOOM engine format tests.

   WAD headers and directory entries follow id Software's original structures:
   https://github.com/id-Software/DOOM/blob/master/linuxdoom-1.10/w_wad.h

   PK3 namespaces come from the GZDoom filesystem and its packaged resources:
   https://github.com/ZDoom/gzdoom/blob/master/src/common/filesystem/source/filesystem.cpp

   Classic DeHackEd signatures and BEX syntax are described by Chocolate Doom and PrBoom:
   https://github.com/chocolate-doom/chocolate-doom/blob/master/src/doom/deh_doom.c
   https://github.com/libretro/libretro-prboom/blob/master/doc/dehacked.txt
'''

from struct import pack
from typing import TYPE_CHECKING
lazy from io import BytesIO
lazy from zipfile import ZipFile

import pytest

from frit.core.formats.doom.doom import BEX, PK3, WAD, DeHackEd, DoomPatchHeader, PK3Header, WADHeader
from frit.core.types.format import FormatMatch
from tests.upstream_ids import check_ids
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.header.exceptions import BadHeader

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final, Self

_DOOM_FORMATS: Final = ('doom-bex', 'doom-deh', 'doom-pk3', 'doom-wad')
_DEH_PREAMBLE: Final = b'Patch File for DeHackEd v3.0\nDoom version = 19\nPatch format = 6\n\n'


@pytest.mark.parametrize('signature', (b'IWAD', b'PWAD'))
def test_wad(signature: bytes, tmp_path: Path) -> None:
    '''Read ordered lumps, preserving marker and duplicate names and permitting overlapping data.'''
    path = tmp_path / 'game.WAD'
    wad = pack('<4sii', signature, 4, 0x10) + b'abcd' + b''.join((
        pack('<ii8s', -1, 0, b'S_START'),
        pack('<ii8s', 0x0c, 4, b'EXAMPLE1'),
        pack('<ii8s', 0x0e, 2, b'EXAMPLE1'),
        pack('<ii8s', 0, 0, b'S_END'),
    ))
    path.write_bytes(wad)

    assert FORMAT_REGISTRY.detect_format(path) == [(WAD, FormatMatch.FULL_MATCH)]
    rom = WAD(path)
    check_ids(rom, wad)
    header = rom.headers[WADHeader.META.name]
    assert header['Signature'].value == signature
    assert header['Directory Offset'].value == 0x10
    assert header['Lump Count'].value == 4
    assert header['Lumps'].value == ['S_START', 'EXAMPLE1', 'EXAMPLE1', 'S_END']
    assert rom['data'].read() == wad


@pytest.mark.parametrize('wad', (
    pack('<4sii', b'PWAD', -1, 0x0c),
    pack('<4sii', b'PWAD', 1, 0x0b) + bytes(16),
    pack('<4sii', b'PWAD', 1, 0x0c) + bytes(15),
    pack('<4sii', b'PWAD', 1, 0x0c) + pack('<ii8s', 0x0c, -1, b'LUMP'),
    pack('<4sii', b'PWAD', 1, 0x0c) + pack('<ii8s', 0, 1, b'LUMP'),
    pack('<4sii', b'PWAD', 1, 0x0c) + pack('<ii8s', 0x1b, 2, b'LUMP'),
    pack('>I4sI', 0x20, b'Is\0\0', 0),  # Wii package header, sharing the .wad extension.
))
def test_bad_wad(wad: bytes, tmp_path: Path) -> None:
    path = tmp_path / 'invalid.wad'
    path.write_bytes(wad)
    assert WAD.file_match(path) == FormatMatch.BAD_STRUCTURE
    with pytest.raises(BadHeader):
        WAD(path)


def test_wad_short_directory_read() -> None:
    '''Reject a directory that can no longer be read in full after checking its bounds.'''
    class ShortDirectory(BytesIO):
        __slots__ = ()

        def read(self: Self, size: int | None = -1) -> bytes:
            return super().read(15 if self.tell() == 0x0c else size)

    wad = pack('<4sii', b'PWAD', 1, 0x0c) + pack('<ii8s', 0, 0, b'S_START')
    with pytest.raises(BadHeader):
        WADHeader(ShortDirectory(wad))


def test_wad_in_zip(tmp_path: Path) -> None:
    wad = pack('<4sii', b'PWAD', 0, 0x0c)
    path = tmp_path / 'bundle.zip'
    with ZipFile(path, 'w') as archive:
        archive.writestr('sub/game.wad', wad)

    assert FORMAT_REGISTRY.detect_format(path, formats=_DOOM_FORMATS) == [(WAD, FormatMatch.FULL_MATCH)]
    assert WAD(path)['data'].read() == wad


@pytest.mark.parametrize('resource', ('Sprites/thing.png', 'MAPINFO.txt', 'demo.wad', 'filter/doom.id/gldefs.txt'))
def test_pk3(resource: str, tmp_path: Path) -> None:
    path = tmp_path / 'mod.pk3'
    with ZipFile(path, 'w') as archive:
        archive.writestr('sounds/', b'')
        archive.writestr('README.txt', b'Description')
        archive.writestr(resource, b'')
        archive.writestr('filter/', b'')

    assert FORMAT_REGISTRY.detect_format(path) == [(PK3, FormatMatch.FULL_MATCH)]
    rom = PK3(path)
    check_ids(rom, path.read_bytes())
    assert rom.headers[PK3Header.META.name]['Members'].value == ['README.txt', resource]
    assert rom['data'].read() == path.read_bytes()


@pytest.mark.parametrize('member', ('notes.txt', 'sprites/', 'filter/readme', 'filter/other/notes.txt', 'filter//gldefs.txt'))
def test_non_doom_zip(member: str, tmp_path: Path) -> None:
    path = tmp_path / 'unrelated.pk3'
    with ZipFile(path, 'w') as archive:
        archive.writestr(member, b'')
    assert PK3.file_match(path) == FormatMatch.BAD_STRUCTURE


def test_pk3_bad_zip(tmp_path: Path) -> None:
    path = tmp_path / 'truncated.pk3'
    path.write_bytes(b'PK\x03\x04' + bytes(32))
    assert PK3.file_match(path) == FormatMatch.BAD_STRUCTURE


@pytest.mark.parametrize('extension', ('.deh', '.bex'))
def test_shared_patch_syntax(extension: str, tmp_path: Path) -> None:
    '''The .bex suffix selects BEX when both dialects can read the patch.'''
    path = tmp_path / f'mod{extension}'
    fmt = DeHackEd if extension == '.deh' else BEX
    # The text payload is exactly 16 bytes after normalizing CRLF. Its [PARS]
    # line is replacement text and must not classify the patch as BEX.
    data = (_DEH_PREAMBLE + b'Thing 1 (Player)\nHit points = 10\n\nText 7 9\n[PARS]\nnew text!\n\nFrame 2\n').replace(b'\n', b'\r\n')
    path.write_bytes(data)

    assert FORMAT_REGISTRY.detect_format(path) == [(fmt, FormatMatch.FULL_MATCH)]
    assert FORMAT_REGISTRY.detect_format(path, ignore_extensions=True, formats=_DOOM_FORMATS) == [
        (DeHackEd, FormatMatch.STRUCTURE_MATCH),
    ]
    rom = fmt(path)
    check_ids(rom, data)
    header = rom.headers[DoomPatchHeader.META.name]
    assert header['DeHackEd Version'].value == '3.0'
    assert header['Sections'].value == ['Thing', 'Text', 'Frame']
    assert rom['data'].read() == data


@pytest.mark.parametrize('preamble', (b'', b'\xef\xbb\xbf' + _DEH_PREAMBLE))
def test_bex_extensions(preamble: bytes, tmp_path: Path) -> None:
    path = tmp_path / 'extended.deh'
    data = preamble + b'# Comment\n[strings]\nHUSTR_1 = continued\\\n[HELPER]\\\nextra\n\n[CODEPTR]\nFRAME 2 = NULL\n\nINCLUDE other.deh'
    path.write_bytes(data)

    assert FORMAT_REGISTRY.detect_format(path) == [(BEX, FormatMatch.STRUCTURE_MATCH)]
    header = BEX(path).headers[DoomPatchHeader.META.name]
    assert header['DeHackEd Version'].value == ('3.0' if preamble else None)
    assert header['Sections'].value == ['[STRINGS]', '[CODEPTR]', 'INCLUDE']


@pytest.mark.parametrize('patch', (
    b'Just a comment about DeHackEd v3.0\n',
    _DEH_PREAMBLE + b'Text 4 5\nshort',
    _DEH_PREAMBLE + b'\0',
    _DEH_PREAMBLE + b'#' * (1024 * 1024),
))
def test_bad_patch(patch: bytes) -> None:
    with pytest.raises(BadHeader):
        DoomPatchHeader(BytesIO(patch))


@pytest.mark.parametrize('data', (
    b'[strings]\nhello = world\n',
    b'[sounds]\nvolume = 50\n',
    b'[strings]\nDISPLAY_NAME = sample\n',
    b'[STRINGS]\n[other]\nHUSTR_1 = config value\n',
    b'INCLUDE common.ini\n',
    b'Text 0 30\n[STRINGS]\nHUSTR_1 = fake text\n',
))
def test_bex_probe_rejects_ordinary_text(data: bytes, tmp_path: Path) -> None:
    path = tmp_path / 'settings.ini'
    path.write_bytes(data)
    assert BEX.file_match(path) == FormatMatch.NO_MATCH
