# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.file.patch'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.file',
    'frit.file.patch',
    'frit.file.patch.bps',
    'frit.file.patch.bsdiff',
    'frit.file.patch.ips',
    'frit.file.patch.rup',
    'frit.file.patch.ups',
    'frit.file.patch.vcdiff',
    'gzip',
    'io',
    'pytest',
    'typing',
    'zipfile',
)

import gzip

from io import BytesIO
from typing import TYPE_CHECKING
from zipfile import ZipFile

import pytest

import frit.file.patch as export_module

from frit.file import open_file
from frit.file.patch import autopatch_candidates, get_autopatches
from frit.file.patch.bps import BPSPatch
from frit.file.patch.bsdiff import BSDiffPatch
from frit.file.patch.ips import IPSPatch
from frit.file.patch.rup import RUPPatch
from frit.file.patch.ups import UPSPatch
from frit.file.patch.vcdiff import VCDIFFPatch

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

    from frit.file.patch.base import CreatablePatch


SLOT_FILES: Final = tuple(f'test.ips{x}' for x in ('', *range(1, 11)))


# Lookup rules follow RetroArch tasks/task_patch.c and runloop.c (commit e9819f3).
@pytest.mark.parametrize('files, expected', (
    (('test.ips', 'test.ips1', 'test.ips2'), ('test.ips', 'test.ips1', 'test.ips2')),
    (('test.ips', 'test.bps', 'test.ups'), ('test.ips',)),
    (('test.bps', 'test.ips1'), ('test.bps', 'test.ips1')),
    (('test.ips', 'test.ips2'), ('test.ips',)),
    (('test.ips1',), ()),
    (('test.ips.txt', 'test.ipsfoo', 'test.base.ips', 'test1.ips', 'test.7z'), ()),
    (SLOT_FILES, SLOT_FILES[:-1]),
))
def test_get_autopatches(files: tuple[str, ...], expected: tuple[str, ...], tmp_path: Path) -> None:
    '''Only exact slot names MUST be used, stopping at the first empty slot.'''
    rom = tmp_path / 'test.base'
    rom.touch()
    for name in files:
        (tmp_path / name).touch()
    assert tuple(x.name for x in get_autopatches(rom)) == expected


def test_candidate_precedence(tmp_path: Path) -> None:
    '''Each slot MUST list RetroArch formats first, followed by frit's other formats.'''
    rom = tmp_path / 'test.base'
    rom.touch()
    extensions = ('.ips', '.bps', '.ups', '.xdelta', '.xdelta3', '.vcd', '.vcdiff', '.bsdiff', '.bdf', '.rup')
    for extension in reversed(extensions):
        (tmp_path / f'test{extension}').touch()
    (slot,) = autopatch_candidates(rom)
    assert tuple(path.name for path, _ in slot) == tuple(f'test{x}' for x in extensions)
    assert tuple(patch_type for _, patch_type in slot) == (
        IPSPatch, BPSPatch, UPSPatch, VCDIFFPatch, VCDIFFPatch, VCDIFFPatch, VCDIFFPatch, BSDiffPatch, BSDiffPatch, RUPPatch,
    )


def write_patch(path: Path, patch_type: type[CreatablePatch], source: bytes, target: bytes) -> None:
    '''Write a generated patch converting source into target.'''
    path.write_bytes(patch_type.generate(BytesIO(source), BytesIO(target)))


def test_apply_chain(tmp_path: Path) -> None:
    '''Slots MUST apply in order, each to the output of the previous slot.'''
    rom = tmp_path / 'game.sfc'
    rom.write_bytes(b'A' * 16)
    write_patch(tmp_path / 'game.bps', BPSPatch, b'A' * 16, b'B' * 16)
    write_patch(tmp_path / 'game.ips1', IPSPatch, b'B' * 16, b'C' * 16)
    info = open_file(rom, autopatch=True)
    assert info.file.read() == b'C' * 16
    assert tuple(type(x) for x in info.patches) == (BPSPatch, IPSPatch)


def test_apply_fallback(tmp_path: Path) -> None:
    '''A file that fails MUST fall through to the next file in its slot.'''
    rom = tmp_path / 'game.sfc'
    rom.write_bytes(b'A' * 16)
    (tmp_path / 'game.ips').write_bytes(b'not a patch')
    write_patch(tmp_path / 'game.bps', BPSPatch, b'A' * 16, b'B' * 16)
    info = open_file(rom, autopatch=True)
    assert info.file.read() == b'B' * 16
    assert tuple(type(x) for x in info.patches) == (BPSPatch,)


def test_apply_failed_slot_ends_chain(tmp_path: Path) -> None:
    '''A slot where nothing applies MUST end application.'''
    rom = tmp_path / 'game.sfc'
    rom.write_bytes(b'A' * 16)
    write_patch(tmp_path / 'game.bps', BPSPatch, b'Z' * 16, b'B' * 16)
    write_patch(tmp_path / 'game.ips1', IPSPatch, b'A' * 16, b'C' * 16)
    info = open_file(rom, autopatch=True)
    assert info.file.read() == b'A' * 16
    assert info.patches == ()


def test_compressed_file_names(tmp_path: Path) -> None:
    '''Compressed files MUST use the name of the uncompressed file.'''
    rom = tmp_path / 'game.sfc.gz'
    with gzip.open(rom, 'wb') as file:
        file.write(b'A' * 16)
    write_patch(tmp_path / 'game.ips', IPSPatch, b'A' * 16, b'B' * 16)
    (tmp_path / 'game.sfc.ips').touch()
    assert tuple(x.name for x in get_autopatches(rom)) == ('game.ips',)
    assert open_file(rom, autopatch=True).file.read() == b'B' * 16


def test_archive_names(tmp_path: Path) -> None:
    '''Archive members MUST use the member file name next to the archive.'''
    archive = tmp_path / 'set.zip'
    with ZipFile(archive, 'w') as file:
        file.writestr('dir/game.sfc', b'A' * 16)
    (tmp_path / 'game.ips').touch()
    (tmp_path / 'set.ips').touch()
    assert tuple(x.name for x in get_autopatches(archive / 'dir' / 'game.sfc')) == ('game.ips',)
    assert tuple(x.name for x in get_autopatches(archive)) == ('game.ips',)


def test_archive_without_default_member(tmp_path: Path) -> None:
    '''Archives without an identifiable default member MUST have no softpatches.'''
    archive = tmp_path / 'set.zip'
    with ZipFile(archive, 'w') as file:
        file.writestr('one.bin', b'1')
        file.writestr('two.bin', b'2')
    (tmp_path / 'one.ips').touch()
    assert get_autopatches(archive) == ()


def test_declared_exports() -> None:
    '''Every declared public export MUST be available at runtime.'''
    for name in export_module.__all__:
        assert hasattr(export_module, name), name
