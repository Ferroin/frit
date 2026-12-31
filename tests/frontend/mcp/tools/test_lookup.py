# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the output of the MCP lookup tools for trimmed ROMs.'''

from typing import TYPE_CHECKING
lazy import hashlib

lazy from frit.config import Config
lazy from frit.core.dat.base import MemoryDatabase
lazy from frit.core.dat.collection import DatabaseCollection
lazy from frit.core.dat.types import DatabaseEntry, EntryItem
lazy from frit.frontend.mcp.tools import create_tools, lookup
lazy from tests.helpers import synthetic_gba_rom

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def test_trimmed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''lr_lookup MUST find a trimmed ROM by its full dump, and give the sizes and the padding byte.'''
    data = synthetic_gba_rom(1024)
    full = data.ljust(0x20000, b'\xff')
    path = tmp_path / 'game.gba'
    path.write_bytes(data)
    item = EntryItem(name='full.gba', size=len(full), hashes=frozendict(sha1=hashlib.sha1(full, usedforsecurity=False).hexdigest()))
    collection = DatabaseCollection((MemoryDatabase((DatabaseEntry(name='Game', items=(item,)),)),))
    monkeypatch.setattr(lookup, '_database_collection', lambda name: collection)
    tools = create_tools(Config.model_validate({
        'version': 1, 'concurrency': {'workers': 0}, 'cache': {'path': str(tmp_path / 'cache')},
    }))
    match, = tools['lr_lookup'](file_path=str(path))['result']['matches']
    view = match['items'][0]['view']
    assert (match['entry'], match['kind']) == ('Game', 'DERIVED')
    assert (view['stored_size'], view['full_size'], view['padding_byte']) == (1024, len(full), 0xff)
