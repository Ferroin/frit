# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for matching ROMs that were trimmed by the tools listed in `tests/data/trim.md`.'''

import json

from typing import TYPE_CHECKING, Final, TypedDict, cast
lazy import hashlib

lazy from zlib import crc32

import pytest

from tests.conftest import TESTDATA
lazy from frit.core.dat.base import MemoryDatabase
lazy from frit.core.dat.collection import DatabaseCollection
lazy from frit.core.dat.match import MatchKind, MatchSubject
lazy from frit.core.dat.types import DatabaseEntry, EntryItem
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.base import ViewDerivation
lazy from frit.core.rom.trim import Padding
lazy from tests.trim_roms import TRIM_ROMS

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from frit.core.rom.base import ROM


class _Fixture(TypedDict):
    footer: bool
    full_sha256: str
    full_size: int
    matches: bool
    path: str
    rom: str
    sha256: str
    size: int


_FIXTURES: Final[tuple[_Fixture, ...]] = tuple(json.loads((TESTDATA / 'trim' / 'manifest.json').read_text(encoding='utf8')))

_FORMATS: Final = frozendict({
    '.gba': 'nintendo-gameboy-advance',
    '.nds': 'nintendo-ds-decrypted',
    '.dsi': 'nintendo-dsi-decrypted',
    '.cci': 'nintendo-3ds-cci',
    '.zcci': 'nintendo-3ds-zcci',
})

# The last partition of this image is incomplete, so it does not have a valid structure.
_UNRECOGNIZED: Final = frozenset({'retromultitools-3ds-tail.cci'})

EACH_FIXTURE: Final = pytest.mark.parametrize('fixture', _FIXTURES, ids=lambda fixture: fixture['path'])


@pytest.fixture(scope='module')
def full_dumps() -> DatabaseCollection:
    '''Provide a database of the full dumps of all ROMs, each checked against the manifest.'''
    entries = []
    for name, rom in TRIM_ROMS.items():
        data = rom.full()
        digest = hashlib.sha256(data).hexdigest()
        assert {(len(data), digest)} >= {(fixture['full_size'], fixture['full_sha256']) for fixture in _FIXTURES if fixture['rom'] == name}
        hashes = frozendict({'crc32': f'{crc32(data):08x}', 'sha1': hashlib.sha1(data, usedforsecurity=False).hexdigest()})
        entries.append(DatabaseEntry(name=name, items=(EntryItem(name=name, size=len(data), hashes=hashes),)))
    return DatabaseCollection((MemoryDatabase(tuple(entries)),))


def _open(path: Path) -> ROM:
    '''Load a file as the only format that is detected.'''
    (cls, _), = FORMAT_REGISTRY.detect_format(path)
    return cast('Callable[[Path], ROM]', cls)(path)


@EACH_FIXTURE
def test_fixture(fixture: _Fixture, get_test_data: Callable[[str], Path]) -> None:
    '''Each file MUST be as listed in the manifest, so that the results of the other tests are about the listed tools.'''
    data = get_test_data(f'trim/{fixture["path"]}').read_bytes()
    assert (len(data), hashlib.sha256(data).hexdigest()) == (fixture['size'], fixture['sha256'])


@EACH_FIXTURE
def test_trimmed_by_tool(fixture: _Fixture, get_test_data: Callable[[str], Path], full_dumps: DatabaseCollection) -> None:
    '''A trimmed ROM MUST match its own full dump and no other, unless the tool removed data or cut into a partition.'''
    path = get_test_data(f'trim/{fixture["path"]}')

    if path.name in _UNRECOGNIZED:
        assert FORMAT_REGISTRY.detect_format(path) == []
        return

    rom = _open(path)
    assert rom.META.id == _FORMATS[path.suffix] + ('-rom-weaver-trimmed' if fixture['footer'] else '')
    padding = Padding(size=fixture['full_size'], byte=TRIM_ROMS[fixture['rom']].byte)
    if fixture['footer']:
        assert rom.padding_candidates() == (padding,)
    matches = full_dumps.match_subject(MatchSubject(rom))

    if not fixture['matches']:
        assert rom.padding_candidates()
        assert matches == ()
        return

    match, = matches
    item, = match.items
    assert (match.entry.name, match.kind) == (fixture['rom'], MatchKind.DERIVED)
    assert item.view is not None
    assert item.view.padding == padding
    assert ViewDerivation.PADDING_RESTORED in item.view.derivations
