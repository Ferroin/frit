# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.rom.flat.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.file',
    'frit.core.file.patch.ips',
    'frit.core.formats.atari.a2600',
    'frit.core.formats.atari.a5200',
    'frit.core.formats.nintendo.gameboy',
    'frit.core.formats.sega.sms',
    'frit.core.registry',
    'frit.core.rom',
    'frit.core.rom.base',
    'frit.core.types.format',
    'gzip',
    'io',
    'pytest',
    'shutil',
    'typing',
    'zipfile',
)

import gzip

from io import BytesIO
from shutil import copyfile
from typing import TYPE_CHECKING
from zipfile import ZipFile

import pytest

from frit.core.file import open_file
from frit.core.file.patch.ips import IPSPatch
from frit.core.formats.atari.a2600 import Atari2600
from frit.core.formats.atari.a5200 import Atari5200
from frit.core.formats.nintendo.gameboy import GameBoyColor
from frit.core.formats.sega.sms import SMSModern
from frit.core.registry import FORMAT_REGISTRY
from frit.core.rom import flat
from frit.core.rom.base import ROMViewRole
from frit.core.types.format import FormatMatch

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

    from frit.core.rom.flat import FlatROM


@pytest.mark.parametrize('cls, name, expected', (
    (GameBoyColor, 'synthetic.sms', FormatMatch.BAD_STRUCTURE),
    (SMSModern, 'short.sms', FormatMatch.INVALID),
    (SMSModern, 'synthetic.sms', FormatMatch.FULL_MATCH),
))
def test_match_preserves_position(
    cls: type[FlatROM], name: str, expected: FormatMatch, get_test_data: Callable[[str], Path], tmp_path: Path,
) -> None:
    '''Format matching MUST restore the caller's file position whatever the result.'''
    path = tmp_path / name

    if name == 'short.sms':
        path.write_bytes(b'\0' * 1000)
    else:
        copyfile(get_test_data(name), path)

    info = open_file(path)
    info.file.seek(5)
    assert cls._match_format(info) == expected
    assert info.file.tell() == 5


@pytest.mark.parametrize('name, expected', (
    ('game.a26', FormatMatch.EXTENSION_MATCH),
    ('game.bin', FormatMatch.POSSIBLE_MATCH),
    ('game.md', FormatMatch.NO_MATCH),
))
def test_headerless_match_limited_to_extension(name: str, expected: FormatMatch, tmp_path: Path) -> None:
    '''Formats without headers MUST NOT report a better match than the extension check provides.'''
    path = tmp_path / name
    path.write_bytes(b'\0' * 4096)
    assert Atari2600.file_match(path) == expected


def test_headerless_size_mismatch_invalid(tmp_path: Path) -> None:
    '''Formats without headers MUST still reject files of an unsupported size.'''
    path = tmp_path / 'game.a26'
    path.write_bytes(b'\0' * 100)
    assert Atari2600.file_match(path) == FormatMatch.INVALID


def test_partial_header_match_beats_headerless(tmp_path: Path) -> None:
    '''A partially valid header match MUST outrank formats without headers.'''
    data = bytearray(0x8000)
    data[0x7ff0:0x7ff8] = b'TMR SEGA'
    data[0x7fff] = 0x4c
    path = tmp_path / 'game.sms'
    path.write_bytes(data)
    detected = tuple(map(lambda x: x[0], FORMAT_REGISTRY.detect_format(path)))
    assert Atari5200 not in detected
    assert SMSModern in detected


def test_headerless_mismatch_not_opened(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Formats without headers MUST NOT open a file whose extension does not match.'''
    path = tmp_path / 'game.md'
    path.write_bytes(b'\0' * 4096)

    def fail(*args: object, **kwargs: object) -> None:
        raise AssertionError('file opened for a header-less format with a mismatched extension')

    monkeypatch.setattr(flat, 'open_file', fail)
    assert Atari2600.file_match(path) == FormatMatch.NO_MATCH


def _sms_rom(tmp_path: Path, size: int, product: bytes = b'\0\0') -> Path:
    '''Write a zero-filled Master System ROM whose header reports a 32 KiB ROM size.'''
    data = bytearray(size)
    data[0x7ff0:0x7ff8] = b'TMR SEGA'
    data[0x7ffc:0x7ffe] = product
    data[0x7fff] = 0x4c  # Export Master System region, 32 KiB size code.
    path = tmp_path / 'game.sms'
    path.write_bytes(data)
    return path


@pytest.mark.parametrize('size, product, expected', (
    (0x8000, b'\0\0', FormatMatch.FULL_MATCH),
    (0x10000, b'\0\0', FormatMatch.SIZE_MISMATCH),
    (0x10000, b'RK', FormatMatch.PARTIAL_STRUCTURE_MATCH),
))
def test_size_mismatch_match(size: int, product: bytes, expected: FormatMatch, tmp_path: Path) -> None:
    '''ROM size check failures alone MUST yield SIZE_MISMATCH, while other validation failures MUST still yield a partial match.'''
    assert SMSModern.file_match(_sms_rom(tmp_path, size, product)) == expected


def test_size_mismatch_ranking() -> None:
    '''SIZE_MISMATCH MUST rank above partial structure matches and below full structure matches.'''
    assert FormatMatch.PARTIAL_STRUCTURE_MATCH < FormatMatch.SIZE_MISMATCH < FormatMatch.STRUCTURE_MATCH < FormatMatch.FULL_MATCH


def test_skip_container_formats(tmp_path: Path) -> None:
    '''Excluded container formats MUST NOT be used when detecting or loading a ROM.'''
    compressed = tmp_path / 'game.a26.gz'
    compressed.write_bytes(gzip.compress(bytes(4096)))
    archive = tmp_path / 'set.zip'

    with ZipFile(archive, 'w') as output:
        output.writestr('game.a26', bytes(4096))

    assert Atari2600.file_match(compressed) == FormatMatch.EXTENSION_MATCH
    assert Atari2600.file_match(compressed, skip_container_formats=('gz',)) == FormatMatch.NO_MATCH
    assert FORMAT_REGISTRY.detect_format(archive, formats=('atari-2600',)) == [(Atari2600, FormatMatch.EXTENSION_MATCH)]
    assert FORMAT_REGISTRY.detect_format(archive, formats=('atari-2600',), skip_container_formats=('zip',)) == []

    rom = Atari2600(compressed, skip_container_formats=('gzip',))
    assert rom.skip_container_formats == frozenset({'gzip'})
    assert rom['raw'].read() == compressed.read_bytes()
    assert Atari2600(archive).path == archive / 'game.a26'
    assert Atari2600(archive, skip_container_formats=('zip',)).path == archive


def test_ignore_extensions_flat_rom(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''FlatROM detection with ignore_extensions=True MUST run heuristic checks and report STRUCTURE_MATCH for headers.'''
    sms = _sms_rom(tmp_path, 0x8000, b'\0\0')
    sms_renamed = tmp_path / 'sms_rom.dat'
    sms_renamed.write_bytes(sms.read_bytes())

    assert SMSModern.file_match(sms, ignore_extensions=True) == FormatMatch.STRUCTURE_MATCH
    assert SMSModern.file_match(sms_renamed, ignore_extensions=True) == FormatMatch.STRUCTURE_MATCH

    a26_path = tmp_path / 'game.dat'
    a26_path.write_bytes(bytearray(4096))

    assert Atari2600.file_match(a26_path) == FormatMatch.NO_MATCH
    assert Atari2600.file_match(a26_path, ignore_extensions=True) == FormatMatch.NO_MATCH

    a26_heuristic_path = tmp_path / 'game2.dat'
    a26_heuristic_path.write_bytes(bytearray(4096))
    monkeypatch.setattr(Atari2600, '_heuristic_match', classmethod(lambda cls, file, size: True))
    assert Atari2600.file_match(a26_heuristic_path, ignore_extensions=True) == FormatMatch.HEURISTIC_MATCH


def test_match_views_unpatched(tmp_path: Path) -> None:
    '''An unpatched flat ROM MUST provide only its stored file as a view.'''
    rom = SMSModern(_sms_rom(tmp_path, 0x8000), autopatch=True)

    assert tuple((view.part, view.role, view.name) for view in rom.match_views) == (('raw', ROMViewRole.STORED, 'game.sms'),)
    assert rom.match_views[0].data is rom['raw']
    assert rom.match_unreproducible == frozenset()


def test_match_views_patched(tmp_path: Path) -> None:
    '''A patched flat ROM MUST provide its patched data as a DERIVED view after its stored file.'''
    path = _sms_rom(tmp_path, 0x8000)
    original = path.read_bytes()
    patched = b'\xff' + original[1:]
    patch = tmp_path / 'fix.ips'
    patch.write_bytes(IPSPatch.generate(BytesIO(original), BytesIO(patched)))
    rom = SMSModern(path, patches=(patch,))

    assert tuple((view.part, view.role) for view in rom.match_views) == (('raw', ROMViewRole.STORED), ('patched', ROMViewRole.DERIVED))
    rom.match_views[1].data.seek(0)
    assert rom.match_views[1].data.read() == patched


def test_match_views_copier_header(get_test_data: Callable[[str], Path]) -> None:
    '''A ROM with a copier header MUST provide the data without the header as a DERIVED view.'''
    rom = FORMAT_REGISTRY['nintendo-entertainment-system-ines'](get_test_data('240pee.nes'))

    assert tuple((view.part, view.role) for view in rom.match_views) == (('raw', ROMViewRole.STORED), ('data', ROMViewRole.DERIVED))
    assert rom.match_views[1].data.size == rom['raw'].size - 0x10

    rom._parts['data'] = rom['patched']

    assert tuple(view.part for view in rom.match_views) == ('raw',)
