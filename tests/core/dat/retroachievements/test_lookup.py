# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for shared RetroAchievements source selection and lookup.'''

from typing import TYPE_CHECKING
lazy import hashlib
lazy import importlib

import pytest

lazy from frit.core.dat.retroachievements.api import Console, Game, GameHash
lazy from frit.core.dat.retroachievements.lookup import client as make_client, default_source, lookup
lazy from frit.core.dat.retroachievements.snapshot import Snapshot, write_snapshot
lazy from frit.core.formats.nec.pcfx import PCFXCUE
lazy from frit.core.formats.sega.sms import SMSModern
lazy from frit.core.formats.snk.neocd import NeoGeoCDCUE
lazy from frit.core.formats.snk.neosd import NeoGeoAESNeoSD
lazy from frit.core.types.exceptions import FRITException

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from frit.core.dat.retroachievements.api import RetroAchievementsClient

    from .conftest import FakeAPI


def test_sources(tmp_path: Path) -> None:
    '''Only numerical console directories MUST select the local source.'''
    root = tmp_path / 'db'
    assert default_source(root) == 'remote'
    root.mkdir()
    assert default_source(root) == 'remote'
    (root / 'notes').mkdir()
    (root / '25').write_text('not a directory')
    assert default_source(root) == 'remote'
    (root / '11').mkdir()
    assert default_source(root) == 'local'


def test_client() -> None:
    '''Missing credentials MUST explain how to obtain a key, and created clients MUST share a rate limiter.'''
    with pytest.raises(ValueError, match='https://retroachievements.org/settings'):
        make_client(None)
    first = make_client('synthetic-key')
    second = make_client('synthetic-key')
    assert 'hidden' in repr(first)
    module = importlib.import_module('frit.core.dat.retroachievements.lookup')
    assert module._RATE_LIMITER is not None
    assert first is not second


def test_client_base_url(monkeypatch: pytest.MonkeyPatch) -> None:
    '''A base URL MUST replace the base URL of the web API, without a trailing slash.'''
    module = importlib.import_module('frit.core.dat.retroachievements.lookup')
    bases: list[str] = []

    def transport(timeout: float, *, base_url: str) -> Callable[[str, object], bytes]:
        bases.append(base_url)
        return lambda path, headers: b''

    monkeypatch.setattr(module, '_https_transport', transport)
    make_client('synthetic-key', base_url='https://ra.invalid/')
    assert bases == ['https://ra.invalid']


def test_lookup(
    tmp_path: Path, get_test_data: Callable[[str], Path], client: RetroAchievementsClient,
    fake_api: FakeAPI, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Remote and local lookups MUST identify the same game with hash details.'''
    rom = SMSModern(get_test_data('synthetic.sms'), autopatch=False)
    md5 = rom.hashes['retroachievements_hash']
    fake_api.responses[('API_GetGameList.php', '11')] = [
        {'ID': 42, 'Title': 'Synthetic Game', 'ConsoleID': 11, 'NumAchievements': 3, 'Points': 25, 'Hashes': [md5]},
    ]
    fake_api.responses[('API_GetGameHashes.php', '42')] = {'Results': [{'MD5': md5, 'Name': 'Synthetic.sms'}]}
    module = importlib.import_module('frit.core.dat.retroachievements.lookup')
    monkeypatch.setattr(module, 'client', lambda key, *, connection_retries=0, base_url=None: client)
    completed: list[int] = []
    remote = lookup(rom, local_db=tmp_path, source='remote', api_key='test-api-key', progress=completed.append)
    assert completed == [0, 1, 2]
    assert len(remote) == 1
    assert remote[0].details['game_id'] == 42
    assert remote[0].details['hash_name'] == 'Synthetic.sms'
    games = client.games(11)
    write_snapshot(Snapshot(console=Console(id=11, name='Master System'), created='2026-01-01', games=games), tmp_path)
    local = lookup(rom, local_db=tmp_path)
    assert local[0].entry.name == remote[0].entry.name
    with pytest.raises(ValueError, match='directory does not exist'):
        lookup(rom, local_db=tmp_path / 'missing', source='local')
    assert lookup(rom, local_db=tmp_path / '11', source='local') == ()
    with pytest.raises(ValueError, match='source must'):
        lookup(rom, local_db=tmp_path, source='invalid')
    (tmp_path / '11' / 'index.json').write_text('{}')
    with pytest.raises(FRITException, match='snapshot'):
        lookup(rom, local_db=tmp_path, source='local')


@pytest.mark.parametrize('unsupported_hash', (True, False))
def test_unsupported(unsupported_hash: bool, tmp_path: Path) -> None:
    '''Unmapped platforms and unsupported hashes MUST produce no matches without reading ROM data.'''
    from types import SimpleNamespace
    from typing import cast

    from frit.core.rom.base import ROM
    rom = cast(ROM, SimpleNamespace(META=SimpleNamespace(
        id='synthetic',
        platform='Sega Master System / Mark III' if unsupported_hash else 'Unknown',
        ra_hash=SimpleNamespace(NAME='Not Supported'),
    )))
    assert lookup(rom, local_db=tmp_path, source='local') == ()


@pytest.mark.parametrize('console', (49, 56))
def test_disc_lookup(
    console: int, tmp_path: Path, client: RetroAchievementsClient, fake_api: FakeAPI, monkeypatch: pytest.MonkeyPatch, api_key: str,
) -> None:
    '''Existing disc digests MUST match both live and snapshot records for their consoles.'''
    from tests.core.formats.sony.conftest import Disc, build_track

    path = tmp_path / 'disc.cue'
    path.write_text('FILE "disc.bin" BINARY\n  TRACK 01 MODE1/2048\n    INDEX 01 00:00:00\n')
    if console == 49:
        header = bytes(32) + b'\x02\0\0\0\x01\0\0\0' + bytes(88)
        program = b'example program'.ljust(2048, b'\0')
        data = b'PC-FX:Hu_CD-ROM'.ljust(2048, b'\0') + header.ljust(2048, b'\0') + program
        digest_input = header + program
        reader: type[PCFXCUE | NeoGeoCDCUE] = PCFXCUE
    else:
        program = b'example program'
        raw = build_track(Disc(files={'IPL.TXT': b'GAME.PRG,0,0\r\n', 'GAME.PRG': program}, mode=1, license=False))
        data = b''.join(raw[offset + 16:offset + 2064] for offset in range(0, len(raw), 2352))
        digest_input = program
        reader = NeoGeoCDCUE

    (tmp_path / 'disc.bin').write_bytes(data)
    md5 = hashlib.md5(digest_input, usedforsecurity=False).hexdigest()
    fake_api.responses[('API_GetGameList.php', str(console))] = [
        {'ID': 42, 'Title': 'Synthetic Game', 'ConsoleID': console, 'NumAchievements': 1, 'Points': 5, 'Hashes': [md5]},
    ]
    fake_api.responses[('API_GetGameHashes.php', '42')] = {'Results': [{'MD5': md5, 'Name': 'Synthetic.cue'}]}
    module = importlib.import_module('frit.core.dat.retroachievements.lookup')
    monkeypatch.setattr(module, 'client', lambda key, *, connection_retries=0, base_url=None: client)

    rom = reader(path)
    assert lookup(rom, local_db=tmp_path, source='remote', api_key=api_key)[0].details['game_id'] == 42
    write_snapshot(Snapshot(console=Console(id=console, name='Synthetic Console'), created='2026-01-01', games=client.games(console)), tmp_path)
    assert lookup(rom, local_db=tmp_path)[0].details['game_id'] == 42


def test_geolith_lookup(tmp_path: Path) -> None:
    '''NeoSD payload digests MUST be identified by the Arcade snapshot.'''
    header = bytearray(4096)
    header[:8] = b'NEO\x01\x03\0\0\0'
    path = tmp_path / 'game.neo'
    payload = b'ROM'
    path.write_bytes(header + payload)
    rom = NeoGeoAESNeoSD(path)
    digest = hashlib.md5(payload, usedforsecurity=False).hexdigest()
    assert rom.hashes['retroachievements_hash'] == digest
    game = Game(id=42, title='Synthetic Game', console_id=27, achievements=1, hashes=(GameHash(md5=digest),))
    write_snapshot(Snapshot(console=Console(id=27, name='Arcade'), created='2026-01-01', games=(game,)), tmp_path)
    assert lookup(rom, local_db=tmp_path)[0].details['game_id'] == 42


@pytest.mark.parametrize('extended', (False, True))
def test_shared_dsk_lookup(tmp_path: Path, extended: bool) -> None:
    '''Shared disk formats MUST use the same digest for CPC and Spectrum matching.'''
    from frit.core.formats.amstrad.cpc import CPCDSK, CPCExtendedDSK

    signature = b'EXTENDED CPC DSK File\r\nDisk-Info\r\n' if extended else b'MV - CPCEMU Disk-File\r\nDisk-Info\r\n'
    header = bytearray(signature.ljust(256, b'\0'))
    header[0x30:0x35] = b'\x01\x01\x00\x01\x01'
    data = header + b'Track-Info\r\n'.ljust(256, b'\0')
    path = tmp_path / 'game.dsk'
    path.write_bytes(data)
    rom = (CPCExtendedDSK if extended else CPCDSK)(path)
    digest = hashlib.md5(data, usedforsecurity=False).hexdigest()

    for console in (59, 37):
        game = Game(id=console, title='Synthetic Game', console_id=console, achievements=1, hashes=(GameHash(md5=digest),))
        write_snapshot(Snapshot(console=Console(id=console, name='Synthetic Console'), created='2026-01-01', games=(game,)), tmp_path)
        assert lookup(rom, local_db=tmp_path, console=console)[0].details['game_id'] == console
        if console == 59:
            assert tuple(match.details['game_id'] for match in lookup(rom, local_db=tmp_path)) == (59,)

    assert tuple(match.details['game_id'] for match in lookup(rom, local_db=tmp_path)) == (37, 59)
    assert lookup(rom, local_db=tmp_path, console=27) == ()


def test_playlist_lookup(tmp_path: Path, get_test_data: Callable[[str], Path]) -> None:
    '''A playlist MUST match the first media file using that ROM's console.'''
    from frit.core.dat.formats.ra_json import RetroAchievementsSnapshot
    from frit.core.formats.media.m3u import M3UPlaylist

    data = get_test_data('synthetic.sms').read_bytes()
    (tmp_path / 'game.sms').write_bytes(data)
    playlist = tmp_path / 'game.m3u'
    playlist.write_text('# first disc\ngame.sms\nmissing.sms\n')
    digest = hashlib.md5(data, usedforsecurity=False).hexdigest()
    game = Game(id=42, title='Synthetic Game', console_id=11, achievements=1, hashes=(GameHash(md5=digest),))
    write_snapshot(Snapshot(console=Console(id=11, name='Master System'), created='2026-01-01', games=(game,)), tmp_path)
    rom = M3UPlaylist(playlist)
    assert lookup(rom, local_db=tmp_path)[0].details['game_id'] == 42
    database = RetroAchievementsSnapshot(tmp_path / '11' / 'index.json')
    assert database.match(rom)[0].details['game_id'] == 42
    playlist.write_text('missing.sms\ngame.sms\n')
    assert lookup(M3UPlaylist(playlist), local_db=tmp_path) == ()
