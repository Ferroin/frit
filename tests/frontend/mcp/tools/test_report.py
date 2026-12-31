# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the MCP directory report tools.'''

from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast
lazy import base64
lazy import csv
lazy import hashlib
lazy import json
lazy import wave
lazy import zlib

lazy from inspect import unwrap
lazy from io import BytesIO, StringIO

import pytest

lazy from mcp.server.mcpserver.exceptions import ToolError

lazy import frit.core.dat.libretro as libretro_module
lazy import frit.core.dat.retroachievements.lookup as ra_lookup_module
lazy import frit.frontend._common.scan as scan_module
lazy import frit.frontend.mcp._worker as worker_module
lazy import frit.frontend.mcp.tools.report as report_module

lazy from frit.config import Config
lazy from frit.core.dat.collection import FilteredMatches
lazy from frit.core.file.patch.ips import IPSPatch
lazy from frit.frontend._common.scan import load_rom
lazy from frit.frontend.mcp.tools import ToolState, create_tools
lazy from tests.frontend.report_library import make_report_library
lazy from tests.helpers import require_symlinks, synthetic_gba_rom

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Any, Final, Self

    from frit.core.rom.base import ROM
    from frit.core.rom.flat import FlatROM

    type Tools = dict[str, Callable[..., dict[str, Any]]]

NES_FORMATS: Final = ('nintendo-entertainment-system-nes2.0', 'nintendo-entertainment-system-ines')
NES: Final = b'NES\x1a' + bytes((1, 1)) + bytes(10 + 24 * 1024)


class FakeCollection:
    '''Database collection that never matches.'''

    __slots__ = ('subjects',)

    def __init__(self: Self) -> None:
        self.subjects: list[object] = []

    def with_filter(self: Self, entry_filter: object) -> Self:
        return self

    def match_subject_filtered(self: Self, subject: object) -> FilteredMatches:
        self.subjects.append(subject)
        return FilteredMatches(matches=())


@pytest.fixture
def tools(tmp_path: Path) -> Tools:
    return create_tools(Config.model_validate({
        'version': 1, 'concurrency': {'workers': 0}, 'cache': {'path': str(tmp_path / 'cache')},
    }))


@pytest.fixture
def roms(tmp_path: Path) -> Path:
    '''Directory with one NES ROM.'''
    path = tmp_path / 'roms'
    path.mkdir()
    (path / 'test.nes').write_bytes(NES)
    return path


def test_not_a_directory(tools: Tools, roms: Path) -> None:
    with pytest.raises(ToolError, match='Not a directory'):
        tools['rom_report'](str(roms / 'test.nes'))


def test_csv_report(tools: Tools, roms: Path) -> None:
    '''CSV reports MUST put path first, sort the other columns, and encode nested values as JSON.'''
    result = tools['rom_report'](str(roms), hashes=['crc32'], report_format='csv')['result']
    assert result['reported'] == 1
    row, = csv.DictReader(StringIO(result['report'], newline=''))
    assert list(row) == ['path', 'format', 'format_match', 'rom']
    assert row['path'] == 'test.nes'
    assert isinstance(json.loads(row['rom']), dict)


def test_unrecognized_files_ignored(tools: Tools, roms: Path) -> None:
    (roms / 'notes').write_bytes(b'')
    result = tools['rom_report'](str(roms), hashes=[])['result']
    assert (result['reported'], result['ignored'], result['errors']) == (1, 1, [])


def test_errors_collected(tools: Tools, roms: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''An error opening one entry MUST be reported without ending the scan.'''
    (roms / 'bad.nes').write_bytes(NES)
    get_node = scan_module.get_node

    def failing(path: Path, **kwargs: Any) -> object:
        if path.name == 'bad.nes':
            raise OSError('unreadable')
        return get_node(path, **kwargs)

    monkeypatch.setattr(scan_module, 'get_node', failing)
    result = tools['rom_report'](str(roms), hashes=[])['result']
    assert result['reported'] == 1
    assert result['errors'] == [{'path': 'bad.nes', 'error': 'unreadable'}]


def test_dat_report_unmatched_ignored(tools: Tools, roms: Path) -> None:
    dat = ('<?xml version="1.0"?><datafile><header><name>Test</name></header>'
           '<game name="Other"><rom name="other.bin" size="3" crc="352441c2"/></game></datafile>')
    result = tools['dat_report'](str(roms), dat_data=base64.b64encode(dat.encode()).decode('ascii'), dat_filename='t.dat')['result']
    assert (result['reported'], result['ignored']) == (0, 1)


@pytest.mark.parametrize('include_patched', (False, True))
def test_dat_report_patched_data_only(tools: Tools, roms: Path, include_patched: bool) -> None:
    '''MCP DAT reports MUST match a ROM using only its patched contents when a patch is applied, and its own without autopatch.'''
    patched = NES[:0x20] + b'\xff' + NES[0x21:]
    (roms / 'test.ips').write_bytes(IPSPatch.generate(BytesIO(NES), BytesIO(patched)))
    games = [('Original', NES)]
    if include_patched:
        games.append(('Patched', patched))
    entries = ''.join(
        f'<game name="{name}"><rom name="test.nes" size="{len(data)}" crc="{zlib.crc32(data):08x}"/></game>'
        for name, data in games
    )
    dat = f'<?xml version="1.0"?><datafile><header><name>Test</name></header>{entries}</datafile>'
    submission = {'dat_data': base64.b64encode(dat.encode()).decode('ascii'), 'dat_filename': 't.dat'}

    def matches(**arguments: Any) -> list[tuple[str, str]]:
        result = tools['dat_report'](str(roms), **submission, **arguments)['result']
        assert result['errors'] == []
        rows = json.loads(result['report'])['rows']
        assert result['reported'] == len(rows)
        return [(match['entry'], match['kind']) for row in rows for match in row['matches']]

    assert matches() == ([('Patched', 'DERIVED')] if include_patched else [])
    assert matches(autopatch=False) == [('Original', 'EXACT')]


def test_trimmed(tools: Tools, tmp_path: Path) -> None:
    '''dat_report and dat_match MUST give the sizes and the padding byte for a trimmed ROM.'''
    data = synthetic_gba_rom(1024)
    full = data.ljust(0x20000, b'\xff')
    (tmp_path / 'trimmed').mkdir()
    path = tmp_path / 'trimmed' / 'game.gba'
    path.write_bytes(data)
    dat = tmp_path / 'full.dat'
    dat.write_text(
        '<?xml version="1.0"?>\n<datafile><header><name>Full</name></header><game name="Game"><description>Game</description>'
        f'<rom name="game.gba" size="{len(full)}" sha1="{hashlib.sha1(full, usedforsecurity=False).hexdigest()}"/></game></datafile>\n',
        encoding='utf-8',
    )
    row, = json.loads(tools['dat_report'](str(path.parent), dat_path=str(dat))['result']['report'])['rows']

    for matches in (row['matches'], tools['dat_match'](file_path=str(path), dat_path=str(dat))['result']['matches']):
        match, = matches
        view = match['items'][0]['view']
        assert (match['kind'], view['derivations']) == ('DERIVED', ['padding_restored'])
        assert (view['stored_size'], view['full_size'], view['padding_byte']) == (1024, len(full), 0xff)


def test_rom_report_invalid_hashes(tools: Tools, roms: Path) -> None:
    '''rom_report MUST raise ToolError itself for unknown hashes, as its wrapper only converts other errors without workers.'''
    with pytest.raises(ToolError, match='Unknown hash names'):
        unwrap(tools['rom_report'])(str(roms), hashes=['bogus'])


def test_match_hashes(tools: Tools, roms: Path, tmp_path: Path) -> None:
    '''dat_report and dat_match MUST match by the selected hashes, and warn about DATs that record none of them.'''
    dat = tmp_path / 'hashes.dat'
    dat.write_text(
        '<?xml version="1.0"?>\n<datafile><header><name>Hashes</name></header><game name="Game"><description>Game</description>'
        f'<rom name="test.nes" size="{len(NES)}" crc="{zlib.crc32(NES):08x}" sha1="{"0" * 40}"/></game></datafile>\n', encoding='utf-8',
    )

    def call(match_hashes: list[str] | None) -> tuple[int, bool, list[str]]:
        report = tools['dat_report'](str(roms), dat_path=str(dat), match_hashes=match_hashes)['result']
        match = tools['dat_match'](file_path=str(roms / 'test.nes'), dat_path=str(dat), match_hashes=match_hashes)['result']
        assert report['warnings'] == match['warnings']
        return report['reported'], match['matched'], [warning.partition(' records none')[0] for warning in match['warnings']]

    assert call(None) == (0, False, [])
    assert call(['crc32']) == (1, True, [])
    assert call(['sha512']) == (0, False, ['Hashes'])

    # The wrapper of the tools only converts other errors when it runs them without workers, so check the tools themselves.
    for name in ('dat_report', 'dat_match'):
        tool = unwrap(tools[name])
        for invalid, message in (([], 'No hashes are selected'), (['shake_128'], 'Unknown hash names')):
            with pytest.raises(ToolError, match=message):
                tool(str(roms), match_hashes=invalid)


def test_dat_report_source_conflict(tools: Tools, roms: Path) -> None:
    with pytest.raises(ToolError, match='Specify a DAT submission or db_ids'):
        tools['dat_report'](str(roms), dat_path=str(roms), db_ids=['redump'])


def test_dat_report_without_default(tools: Tools, roms: Path) -> None:
    with pytest.raises(ToolError, match='no default `dats` path configured'):
        tools['dat_report'](str(roms))



def test_dat_report_configured_dats(tmp_path: Path, roms: Path) -> None:
    '''Without a DAT or db_ids, dat_report MUST use the configured dats, and report a missing configured path.'''
    dats = tmp_path / 'dats'
    dats.mkdir()
    (dats / 't.dat').write_text('<?xml version="1.0"?><datafile><header><name>T</name></header></datafile>')
    for path in (dats, tmp_path / 'missing'):
        tools = create_tools(Config.model_validate({
            'version': 1, 'concurrency': {'workers': 0}, 'cache': {'path': str(tmp_path / 'cache')}, 'dats': str(path),
        }))
        if path == dats:
            result = tools['dat_report'](str(roms))['result']
            assert (result['reported'], result['ignored']) == (0, 1)
        else:
            with pytest.raises(ToolError, match='does not exist'):
                tools['dat_report'](str(roms))


@pytest.mark.parametrize('strict', (False, True))
def test_damaged_dat(strict: bool, tools: Tools, tmp_path: Path) -> None:
    '''A DAT of which only the header can be read MUST be handled like one that cannot be loaded by dat_match and dat_report.'''
    roms = tmp_path / 'library'
    roms.mkdir()
    (roms / 'game.nes').write_bytes(NES)
    dats = tmp_path / 'dats'
    dats.mkdir()
    game = f'<game name="Game"><rom name="game.nes" size="{len(NES)}" crc="{zlib.crc32(NES):08x}"/></game>'
    text = f'<?xml version="1.0"?><datafile><header><name>T</name></header>{game}'
    (dats / 'good.dat').write_text(f'{text}</datafile>')
    (dats / 'cut.dat').write_text(f'{text}<game name="cut">')

    def match() -> dict[str, Any]:
        return tools['dat_match'](file_path=str(roms / 'game.nes'), dat_path=str(dats), strict=strict)

    def report() -> dict[str, Any]:
        return tools['dat_report'](str(roms), dat_path=str(dats), strict=strict)

    if strict:
        for call in (match, report):
            with pytest.raises(ToolError, match='Invalid XML'):
                call()
        return

    result = match()['result']
    assert [entry['entry'] for entry in result['matches']] == ['Game']
    assert [Path(error['path']).name for error in result['errors']] == ['cut.dat']
    result = report()['result']
    assert (result['reported'], result['errors']) == (1, [])
    assert [Path(error['path']).name for error in result['dat_errors']] == ['cut.dat']


def test_dat_report_db_ids(tools: Tools, roms: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Managed databases MUST be combined into one collection.'''
    requested: list[list[str]] = []

    def collections(db_ids: list[str]) -> tuple[tuple[()], ...]:
        requested.append(db_ids)
        return ((), ())

    monkeypatch.setattr(report_module, '_database_collections', collections)
    result = tools['dat_report'](str(roms), db_ids=['a', 'b'])['result']
    assert requested == [['a', 'b']]
    assert (result['reported'], result['ignored'], result['dat_errors']) == (0, 1, [])


def test_lr_report_managed(tools: Tools, roms: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    collection = FakeCollection()
    monkeypatch.setattr(report_module, '_database_collection', lambda db_id: collection if db_id == 'libretro' else None)
    result = tools['lr_report'](str(roms))['result']
    assert result['reported'] == 1
    row, = json.loads(result['report'])['rows']
    assert row['matches'] == []
    assert row['libretro_id'] == row['libretro_derived_id'] is not None
    assert len(collection.subjects) == 1


def test_lr_report_local(tools: Tools, roms: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    loaded: list[dict[str, Any]] = []

    def load_database(**kwargs: Any) -> FakeCollection:
        loaded.append(kwargs)
        return FakeCollection()

    monkeypatch.setattr(libretro_module, 'load_database', load_database)
    tools['lr_report'](str(roms), database_path=str(tmp_path))
    assert loaded[0]['local_db'] == tmp_path


class FakeRAPlugin:
    '''RetroAchievements plugin with a configured API key and no snapshots.'''

    __slots__ = ()
    config = SimpleNamespace(consoles=(7,))
    source_url = 'https://example.invalid/'

    def cache(self: Self, *, api_key: str | None = None) -> str:
        return api_key or 'configured'


@pytest.mark.parametrize(('api_key', 'expected'), [(None, 'configured'), ('given', 'given')])
def test_ra_report(tools: Tools, roms: Path, monkeypatch: pytest.MonkeyPatch, api_key: str | None, expected: str) -> None:
    '''ra_report MUST look up each ROM with the given or configured API key and the local snapshots.'''
    calls: list[dict[str, Any]] = []

    def lookup(_rom: object, **kwargs: Any) -> list[object]:
        calls.append(kwargs)
        return [SimpleNamespace(serializable_info={'id': 1})]

    monkeypatch.setattr(report_module, '_database', lambda _db_id: FakeRAPlugin())
    monkeypatch.setattr(ra_lookup_module, 'lookup', lookup)
    result = tools['ra_report'](str(roms), api_key=api_key, console=7)['result']
    row, = json.loads(result['report'])['rows']
    assert row['matches'] == [{'id': 1}]
    assert calls == [{
        'cache': expected, 'consoles': (7,), 'console': 7,
    }]


def test_directory_cycle(tools: Tools, roms: Path) -> None:
    '''A directory reached again through a symbolic link MUST be scanned only once.'''
    require_symlinks(roms)
    (roms / 'loop').symlink_to(roms, target_is_directory=True)
    result = tools['rom_report'](str(roms), hashes=[])['result']
    assert (result['reported'], result['errors']) == (1, [])


def test_scan_report_skips_claimed_secondary_path(tools: Tools, tmp_path: Path) -> None:
    '''Secondary files claimed by a multi-file ROM scanned earlier MUST be skipped when popped.'''
    scan_dir = tmp_path / 'cue_scan'
    scan_dir.mkdir()
    (scan_dir / 'b.bin').write_bytes(b'\x00' * 2352)
    (scan_dir / 'a.cue').write_text('FILE "b.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n')
    result = tools['rom_report'](str(scan_dir), hashes=[])['result']
    rows = json.loads(result['report'])['rows']
    assert len(rows) == 1
    assert rows[0]['path'] == 'a.cue'


def test_dat_report_unreadable_configured_path(tmp_path: Path, roms: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''dat_report MUST raise ToolError when the configured DAT path is not readable.'''
    from frit.config import Config
    from frit.frontend.mcp.tools import create_tools

    dats_dir = tmp_path / 'dats'
    dats_dir.mkdir()
    cfg = Config.model_validate({'version': 1, 'dats': str(dats_dir), 'concurrency': {'workers': 0}, 'mcp': {'local-files': True}})
    local_tools = create_tools(cfg)
    monkeypatch.setattr('os.access', lambda _path, _mode: False)
    with pytest.raises(ToolError, match='is not readable'):
        local_tools['dat_report'](str(roms))


@pytest.mark.parametrize('kind', ('rom', 'dat', 'lr', 'ra'))
def test_recorded_output(kind: str, tmp_path: Path, database_manager: object) -> None:
    '''The full output of each report tool for the report library MUST be as recorded.'''
    from frit.config import load_plugin_modules

    library = make_report_library(tmp_path / 'library')
    library.seed_retroachievements(tmp_path / 'state')
    config = Config.model_validate({
        'version': 1, 'concurrency': {'workers': 0}, 'cache': {'path': str(tmp_path / 'cache')}, 'state-dir': str(tmp_path / 'state'),
    })
    load_plugin_modules(config)
    options: dict[str, dict[str, Any]] = {
        'dat': {'dat_path': str(library.dat), 'min_match': 'MISSING', 'raw_fallback': False},
        'lr': {'database_path': str(library.rdbs)},
    }
    arguments = options.get(kind, {})
    result = create_tools(config)[f'{kind}_report'](str(library.roms), **arguments)['result']
    library.check(f'mcp-{kind}', {**result, 'report': json.loads(result['report'])})


@pytest.mark.parametrize('kind', ('rom', 'dat', 'lr', 'ra'))
def test_autopatch_disabled(kind: str, tools: Tools, roms: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Each report tool MUST apply the patches beside a ROM only when autopatch is true.'''
    (roms / 'test.ips').write_bytes(IPSPatch.generate(BytesIO(NES), BytesIO(NES[:-1] + b'\x01')))
    monkeypatch.setattr(report_module, '_database', lambda _db_id: FakeRAPlugin())
    seen: list[ROM] = []

    def load(*args: Any, **kwargs: Any) -> ROM:
        seen.append(load_rom(*args, **kwargs))
        return seen[-1]

    monkeypatch.setattr(report_module, 'load_rom', load)
    monkeypatch.setattr(ra_lookup_module, 'lookup', lambda _rom, **_kwargs: [])
    monkeypatch.setattr(report_module, '_database_collection', lambda _db_id: FakeCollection())
    arguments: dict[str, Any] = {'dat_path': str(tmp_path / 'dats'), 'raw_fallback': False} if kind == 'dat' else {}
    (tmp_path / 'dats').mkdir()

    for autopatch in (True, False):
        tools[f'{kind}_report'](str(roms), autopatch=autopatch, **arguments)

    assert [len(cast('FlatROM', rom).patches) for rom in seen] == [1, 0]


def test_excluded_patch_formats(tmp_path: Path, roms: Path) -> None:
    '''Patches in the patch formats excluded by the configuration MUST NOT be applied.'''
    (roms / 'test.ips').write_bytes(IPSPatch.generate(BytesIO(NES), BytesIO(NES[:-1] + b'\x01')))
    hashes = []

    for excluded in ([], ['ips']):
        tools = create_tools(Config.model_validate({
            'version': 1, 'concurrency': {'workers': 0}, 'cache': {'path': str(tmp_path / 'cache')}, 'exclude-formats': {'patch': excluded},
        }))
        row, = json.loads(tools['rom_report'](str(roms), hashes=['crc32'])['result']['report'])['rows']
        hashes.append(row['rom']['hashes']['crc32'])

    assert hashes == [f'{zlib.crc32(data):08x}' for data in (NES[:-1] + b'\x01', NES)]


def test_scan_keeps_rom_cache(tmp_path: Path, roms: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A scan MUST NOT change which ROMs the server keeps loaded for its other tools.'''
    config = Config.model_validate({'version': 1, 'concurrency': {'workers': 0}, 'cache': {'path': str(tmp_path / 'cache')}})
    state = ToolState(config)
    submitted = tmp_path / 'submitted.nes'
    submitted.write_bytes(NES)
    options = (None, (), ())

    def load() -> ROM:
        return worker_module._load_rom(submitted, submitted.name, options)

    with state.roms.use(submitted, options, load) as rom:
        pass

    # More ROMs than the cache can hold, so that loading them through it would push out the submitted one.
    for index in range(state.submissions.max_entries + 1):
        (roms / f'{index}.nes').write_bytes(NES)

    monkeypatch.setattr(type(state.roms), 'use', lambda *_args, **_kwargs: pytest.fail('The scan used the cache of loaded ROMs'))
    result = create_tools(config, state=state)['rom_report'](str(roms), hashes=[])['result']
    assert (result['reported'], result['errors']) == (state.submissions.max_entries + 2, [])
    monkeypatch.undo()

    with state.roms.use(submitted, options, lambda: pytest.fail('The ROM was loaded again')) as again:
        assert again is rom


def test_fallback_format_below_min_match(tools: Tools, tmp_path: Path) -> None:
    '''A file that another format matches below min_match MUST be ignored, even if a fallback format matches it well enough.'''
    roms = tmp_path / 'roms'
    roms.mkdir()

    # Raw ROM formats possibly match any file with the extension .bin, while no format but the fallback one matches .wav.
    for name in ('sound.bin', 'sound.wav'):
        with wave.open(str(roms / name), 'wb') as sound:
            sound.setnchannels(1)
            sound.setsampwidth(1)
            sound.setframerate(8000)
            sound.writeframes(bytes(1024))

    result = tools['rom_report'](str(roms), min_match='STRUCTURE_MATCH', hashes=[])['result']
    assert (result['reported'], result['ignored'], result['errors']) == (1, 1, [])
    row, = json.loads(result['report'])['rows']
    assert (row['path'], row['format']) == ('sound.wav', 'unknown-wav')


def test_first_format() -> None:
    '''The format whose ID sorts first MUST be chosen when several match equally well.'''
    assert report_module._first_format(Path('game.bin'), ('b', 'a', 'c')) == 'a'


@pytest.mark.parametrize('failing', NES_FORMATS)
def test_load_failure(failing: str, tools: Tools, tmp_path: Path, get_test_data: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch) -> None:
    '''A ROM that cannot be loaded as the best format that matches it MUST be loaded as the next one.'''
    from frit.core.registry import FORMAT_REGISTRY
    from frit.core.types.exceptions import FRITException

    roms = tmp_path / 'roms'
    roms.mkdir()
    (roms / 'game.nes').write_bytes(get_test_data('240pee.nes').read_bytes())

    def fail(*_args: Any, **_kwargs: Any) -> None:
        raise FRITException('broken')

    monkeypatch.setattr(FORMAT_REGISTRY[failing], '__init__', fail)
    result = tools['rom_report'](str(roms), hashes=[])['result']
    assert result['errors'] == []
    row, = json.loads(result['report'])['rows']
    assert row['format'] == ({*NES_FORMATS} - {failing}).pop()


def test_raw_dat_tools(tools: Tools, tmp_path: Path) -> None:
    '''DAT tools MUST match raw input when enabled, using the same data in both commands.'''
    roms = tmp_path / 'roms'
    roms.mkdir()
    content = b'abc'
    (roms / 'data').write_bytes(content)
    dat = tmp_path / 'raw.dat'
    dat.write_text(
        '<datafile><header><name>Raw data</name></header>'
        '<game name="Raw game"><rom name="data" size="3" crc="352441c2"/></game></datafile>',
    )

    for enabled in (True, False):
        report = tools['dat_report'](str(roms), dat_path=str(dat), raw_fallback=enabled)['result']
        assert report['reported'] == int(enabled)

    args = {'data': base64.b64encode(content).decode('ascii'), 'filename': 'data', 'dat_path': str(dat)}
    assert tools['dat_match'](**args)['result']['matches'][0]['entry'] == 'Raw game'
    with pytest.raises(ToolError, match='Could not determine format'):
        tools['dat_match'](**args, raw_fallback=False)


@pytest.mark.parametrize('error', ('FRITException', 'ValueError'))
def test_dat_report_raw_after_load_failure(
    error: str, tools: Tools, tmp_path: Path, get_test_data: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''A ROM that no matching format can load MUST be matched as raw data, at the match level of the raw format.'''
    from frit.core.registry import FORMAT_REGISTRY
    from frit.core.types.exceptions import FRITException

    roms = tmp_path / 'roms'
    roms.mkdir()
    content = get_test_data('240pee.nes').read_bytes()
    (roms / 'game.nes').write_bytes(content)
    dat = tmp_path / 'raw.dat'
    dat.write_text(
        f'<datafile><header><name>Raw data</name></header><game name="Raw game">'
        f'<rom name="game.nes" size="{len(content)}" crc="{zlib.crc32(content):08x}"/></game></datafile>',
    )

    def fail(*_args: Any, **_kwargs: Any) -> None:
        raise {'FRITException': FRITException, 'ValueError': ValueError}[error]('broken')

    for fmt in NES_FORMATS:
        monkeypatch.setattr(FORMAT_REGISTRY[fmt], '__init__', fail)

    result = tools['dat_report'](str(roms), dat_path=str(dat), raw_fallback=True)['result']
    assert result['errors'] == []
    row, = json.loads(result['report'])['rows']
    assert (row['path'], row['format'], row['format_match']) == ('game.nes', 'unknown-raw', 'POSSIBLE_MATCH')

    result = tools['dat_report'](str(roms), dat_path=str(dat), raw_fallback=False)['result']
    assert (result['reported'], len(result['errors'])) == (0, 1)
