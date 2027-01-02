# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the MCP file and configuration workflows.'''

import errno
import sqlite3

from typing import TYPE_CHECKING
lazy import base64
lazy import json
lazy import os
lazy import tomllib

lazy from pathlib import Path

import pytest
lazy import anyio
lazy import yaml

lazy from mcp.server.mcpserver import Context
lazy from mcp.server.mcpserver.exceptions import ToolError
lazy from mcp.types import CallToolResult

lazy from frit.config import Config
lazy from frit.core import util
lazy from frit.core.rom.cache import ROMDiskCache
lazy from frit.frontend._common.rom_cache import close_rom_caches
lazy from frit.frontend.mcp.server import create_server_controller
lazy from frit.frontend.mcp.tools import create_tools
lazy from tests.core.formats.threedo.conftest import RAW_SECTOR, build_track

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Any


@pytest.fixture
def workflows(tmp_path: Path) -> dict[str, Callable[..., dict[str, Any]]]:
    return create_tools(Config.model_validate({
        'version': 1, 'concurrency': {'workers': 0}, 'cache': {'path': str(tmp_path / 'cache')},
    }))


def test_patch_tools(workflows: dict[str, Callable[..., dict[str, Any]]], tmp_path: Path) -> None:
    '''BPS creation, verification, application, conversion, and local discovery must interoperate.'''
    original = {'data': 'YWJj', 'filename': 'game.bin'}
    changed = {'target_data': 'YWJk', 'target_filename': 'changed.bin'}
    bps = workflows['patch_create']('bps', **original, **changed)['result']
    patch = {'patch_data': bps, 'patch_filename': 'game.bps'}
    assert workflows['patch_check'](**original, **patch)['result'] is True
    assert workflows['patch_check'](data='YWJk', filename='wrong.bin', **patch)['result'] is False
    assert workflows['patch_apply'](**original, **patch)['result'] == 'YWJk'
    ips = workflows['patch_convert']('ips', **original, **patch)['result']
    assert workflows['patch_apply'](**original, patch_data=ips, patch_filename='game.ips')['result'] == 'YWJk'

    source, patch_file, output = (tmp_path / name for name in ('game.bin', 'game.bps', 'patched.bin'))
    source.write_bytes(b'abc')
    patch_file.write_bytes(base64.b64decode(bps))
    assert workflows['patch_auto_list'](str(source))['result'] == [str(patch_file)]
    assert workflows['patch_auto_apply'](str(source), str(output))['result'] == {'path': str(output), 'size': 3}
    assert output.read_bytes() == b'abd'
    with pytest.raises(ToolError, match='Output already exists'):
        workflows['patch_auto_apply'](str(source), str(output))



def test_xdelta3_alias(workflows: dict[str, Callable[..., dict[str, Any]]]) -> None:
    '''Choosing the xdelta3 alias MUST set its flag unless the flag is given, as in the CLI.'''
    files = {'data': 'YWJj', 'filename': 'game.bin', 'target_data': 'YWJk', 'target_filename': 'changed.bin'}
    alias = workflows['patch_create']('xdelta3', **files)['result']
    assert alias == workflows['patch_create']('vcdiff', flags={'xdelta3': True}, **files)['result']
    plain = workflows['patch_create']('vcdiff', **files)['result']
    assert workflows['patch_create']('xdelta3', flags={'xdelta3': False}, **files)['result'] == plain
    patch = {'patch_data': alias, 'patch_filename': 'game.vcdiff'}
    assert workflows['patch_convert']('xdelta3', data='YWJj', filename='game.bin', **patch)['result'] == alias


@pytest.mark.parametrize(('tool', 'args', 'message'), (
    ('patch_create', ('bogus',), 'bogus is not a recognized patch format ID'),
    ('patch_convert', ('bogus',), 'bogus is not a recognized patch format ID'),
    ('container_create', ('bogus',), 'bogus is not a recognized container format ID'),
    ('rom_convert', ('bogus',), 'bogus is not a recognized ROM format ID'),
))
def test_unknown_output_format(workflows: dict[str, Callable[..., dict[str, Any]]], tool: str, args: tuple[str, ...], message: str) -> None:
    '''Unknown output formats MUST be reported by name.'''
    files = {'data': 'YWJj', 'filename': 'game.bin'}
    if tool == 'patch_create':
        files |= {'target_data': 'YWJk', 'target_filename': 'changed.bin'}
    elif tool == 'patch_convert':
        files |= {'patch_data': 'UEFUQ0hFT0Y=', 'patch_filename': 'game.ips'}
    with pytest.raises(ToolError, match=message):
        workflows[tool](*args, **files)


@pytest.mark.parametrize(('tool', 'min_match', 'message'), (
    ('rom_report', 'bogus', 'bogus is not a recognized detection level'),
    ('rom_report', 'undetectable', 'undetectable is not a recognized detection level'),
    ('dat_report', 'bogus', 'bogus is not a recognized match kind'),
))
def test_unknown_min_match(
    workflows: dict[str, Callable[..., dict[str, Any]]], tmp_path: Path, tool: str, min_match: str, message: str,
) -> None:
    '''Unknown or unusable min_match values MUST be reported by name.'''
    extra: dict[str, Any] = {}
    if tool == 'dat_report':
        dat = tmp_path / 'test.dat'
        dat.write_text('<?xml version="1.0"?><datafile><header><name>Test</name></header></datafile>')
        extra = {'dat_path': str(dat)}
    with pytest.raises(ToolError, match=message):
        workflows[tool](str(tmp_path), min_match=min_match, **extra)


@pytest.mark.parametrize(('tool', 'args', 'message'), (
    ('patch_apply', {'data': 'YWJj', 'filename': 'game.bin', 'patch_data': 'UEFUQ0hFT0Y='},
     r'Specify both patch_data and patch_filename, or specify patch_path'),
    ('patch_create', {'data': 'YWJj', 'filename': 'game.bin', 'target_data': 'YWJk'},
     r'Specify both target_data and target_filename, or specify target_path'),
    ('rom_verify', {'data': 'YWJj', 'filename': 'game.bin', 'patches': [{'data': 'YWJj'}]},
     r'Specify both patches\[0\]\.data and patches\[0\]\.filename'),
))
def test_partial_secondary_input(
    workflows: dict[str, Callable[..., dict[str, Any]]], tool: str, args: dict[str, Any], message: str,
) -> None:
    '''Errors about incomplete secondary inputs MUST name their own arguments.'''
    with pytest.raises(ToolError, match=message):
        workflows[tool](**({'output_format': 'bps'} if tool == 'patch_create' else {}), **args)

def test_container_tools(workflows: dict[str, Callable[..., dict[str, Any]]], tmp_path: Path) -> None:
    '''Create, convert, browse, read, and copy an archive with Base64 input.'''
    original = {'data': 'YWJj', 'filename': 'game.bin'}
    archive = workflows['container_create']('zip', **original)['result']
    submitted = {'data': archive, 'filename': 'game.zip', 'format': 'zip'}
    assert workflows['container_ls'](**submitted)['result'] == [{'name': 'game.bin', 'type': 'file'}]
    assert workflows['container_stat'](path='game.bin', **submitted)['result'] == {'name': 'game.bin', 'type': 'file', 'size': 3}
    assert workflows['container_cat'](path='game.bin', offset=1, length=2, **submitted)['result'] == 'YmM='
    converted = workflows['container_convert']('zip', **submitted)['result']
    assert workflows['container_cat'](path='game.bin', data=converted, filename='converted.zip', format='zip')['result'] == 'YWJj'

    target = tmp_path / 'tree'
    assert workflows['container_cp'](path='/', destination=str(target), **submitted)['result'] == {'path': str(target)}
    assert (target / 'game.bin').read_bytes() == b'abc'
    with pytest.raises(ToolError, match='Output already exists'):
        workflows['container_cp'](path='/', destination=str(target), **submitted)


@pytest.mark.parametrize(('recorded', 'opens'), ((6, 0), (None, 1), (2, 1)))
def test_container_cat_limit(recorded: int | None, opens: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The cat limit MUST preflight known sizes and bound reads even with missing or understated sizes.'''
    from zipfile import ZipFile

    from frit.core.file.container.zip import Zip

    source = tmp_path / 'game.zip'
    with ZipFile(source, 'w') as archive:
        archive.writestr('game.bin', b'abcdef')
    cat = create_tools(Config.model_validate({
        'version': 1, 'concurrency': {'workers': 0}, 'mcp': {'max-cat-size': 2},
        'cache': {'path': str(tmp_path / 'cache')},
    }))['container_cat']
    opened: list[str] = []
    original_open = Zip.open_member

    def open_member(self: Zip, member: str) -> Any:
        opened.append(member)
        return original_open(self, member)

    monkeypatch.setattr(Zip, 'open_member', open_member)
    monkeypatch.setattr(Zip, 'member_recorded_size', lambda self, member: recorded)
    arguments = {'file_path': str(source), 'path': 'game.bin', 'format': 'zip'}
    with pytest.raises(ToolError, match='use offset and length'):
        cat(**arguments, offset=1)
    assert len(opened) == opens
    assert cat(**arguments, offset=4, length=100)['result'] == 'ZWY='
    assert cat(**arguments, offset=7)['result'] == ''


def test_config_formats(workflows: dict[str, Callable[..., dict[str, Any]]]) -> None:
    '''Config dump must serialize each supported format.'''
    for format, parse in (('json', json.loads), ('toml', tomllib.loads), ('yaml', yaml.safe_load)):
        assert parse(workflows['config_dump'](format)['result'])['version'] == 1
    assert workflows['config_dump']('yaml')['result'].startswith('---\n')
    assert not workflows['config_dump']()['result'].startswith('---')


def test_config_setup_elicits_then_writes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The registered MCP tool must ask for input, preserve omitted keys, and write only accepted changes.'''
    from types import SimpleNamespace

    path = tmp_path / 'config.json'
    path.write_text('{"version": 1, "concurrency": {"workers": 0}}')
    controller = create_server_controller(config_file=path)
    action = 'decline'
    proposed = '{"mcp": {"local-files": false}}'

    async def elicit(ctx: Context[Any, Any], message: str, schema: type[Any]) -> Any:
        assert 'configuration changes' in message
        data = schema(changes=proposed) if action == 'accept' else None
        return SimpleNamespace(action=action, data=data)

    monkeypatch.setattr(Context, 'elicit', elicit)

    async def check() -> None:
        nonlocal action, proposed
        result = await controller.server.call_tool('config_setup', {})
        assert isinstance(result, CallToolResult)
        assert result.structured_content == {'result': {'status': 'decline'}}
        assert 'mcp' not in json.loads(path.read_text())
        action = 'accept'
        result = await controller.server.call_tool('config_setup', {})
        assert isinstance(result, CallToolResult)
        assert result.structured_content == {'result': {'status': 'saved', 'path': str(path), 'warnings': []}}
        saved = json.loads(path.read_text())
        assert saved == {'version': 1, 'concurrency': {'workers': 0}, 'mcp': {'local-files': False}}
        proposed = '{"mcp": {"local-files": "invalid"}}'
        with pytest.raises(ToolError, match='Configuration changes did not validate'):
            await controller.server.call_tool('config_setup', {})
        assert json.loads(path.read_text()) == saved

    anyio.run(check)


@pytest.mark.parametrize('existing', (False, True))
def test_config_setup_default_path(config_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, existing: bool) -> None:
    '''Setup discovers existing files or creates config.yaml and then reloads it.'''
    from types import SimpleNamespace

    path = config_home / ('config.json' if existing else 'config.yaml')
    if existing:
        path.write_text('{"version": 1, "concurrency": {"workers": 0}}')

    config = Config.model_validate({'version': 1, 'concurrency': {'workers': 0}, 'cache': {'path': str(tmp_path / 'cache')}})
    controller = create_server_controller(config)

    async def elicit(ctx: Context[Any, Any], message: str, schema: type[Any]) -> Any:
        return SimpleNamespace(action='accept', data=schema(changes='{"concurrency": {"workers": 0}, "mcp": {"local-files": false}}'))

    monkeypatch.setattr(Context, 'elicit', elicit)

    async def check() -> None:
        result = await controller.server.call_tool('config_setup', {})
        assert isinstance(result, CallToolResult)
        assert result.structured_content == {'result': {'status': 'saved', 'path': str(path), 'warnings': []}}
        parse = json.loads if existing else yaml.safe_load
        assert parse(path.read_text()) == {'version': 1, 'concurrency': {'workers': 0}, 'mcp': {'local-files': False}}
        assert await controller.reload()
        assert controller.config.mcp is not None and controller.config.mcp.local_files is False

    anyio.run(check)


def test_rom_report_scans_archive_members(workflows: dict[str, Callable[..., dict[str, Any]]], tmp_path: Path) -> None:
    '''Directory reports must include ROMs stored inside archives and allow a local report destination.'''
    from zipfile import ZipFile

    roms = tmp_path / 'roms'
    roms.mkdir()
    with ZipFile(roms / 'games.zip', 'w') as archive:
        archive.writestr('test.nes', b'NES\x1a' + bytes((1, 1)) + bytes(10 + 24 * 1024))
    output = tmp_path / 'report.json'
    result = workflows['rom_report'](str(roms), hashes=[], output_path=str(output))['result']
    assert not result['errors']
    assert result['reported'] == 1
    row, = json.loads(output.read_text())['rows']
    assert row['path'] == os.path.join('games.zip', 'test.nes')


def test_rom_report_multi_file_rom(workflows: dict[str, Callable[..., dict[str, Any]]], tmp_path: Path) -> None:
    '''The other files of a multi-file ROM must not be reported or counted, even when they are scanned before the ROM.'''
    from tests.dolphin_images import write_split_wbfs

    roms = tmp_path / 'roms'
    roms.mkdir()
    write_split_wbfs(roms)
    (roms / 'test.nes').write_bytes(b'NES\x1a' + bytes((1, 1)) + bytes(10 + 24 * 1024))
    (roms / 'readme.txt').write_text('readme', encoding='utf-8')
    result = workflows['rom_report'](str(roms), hashes=[], min_match='FULL_MATCH')['result']
    assert result['errors'] == []
    assert result['ignored'] == 1
    assert sorted(row['path'] for row in json.loads(result['report'])['rows']) == ['game.wbfs', 'test.nes']


def test_dat_cache_tools(workflows: dict[str, Callable[..., dict[str, Any]]], tmp_path: Path) -> None:
    '''Cache a local DAT, inspect the cache, and remove the stale entry after the source is deleted.'''
    dat = tmp_path / 'test.dat'
    dat.write_text('<?xml version="1.0"?><datafile><header><name>Test</name></header><game name="Test">'
                   '<rom name="test.bin" size="3" crc="352441c2"/></game></datafile>')
    assert workflows['dat_cache'](file_path=str(dat))['result']['added'] == 1
    assert workflows['cache_stat']()['result']['dat']['entries'] == 1
    dat.unlink()
    # The cache of older versions is deleted as well.
    old = tmp_path / 'cache' / 'dats'
    old.mkdir()
    (old / 'index.json').write_bytes(bytes(100))
    pruned = workflows['cache_prune']()['result']
    assert pruned['dat'] == {'removed': 1, 'freed': pruned['dat']['freed'], 'old-directory': True}
    assert pruned['freed'] == pruned['dat']['freed'] > 100
    assert not (old / 'index.json').exists()
    assert pruned['removed'] == pruned['dat']['removed'] + pruned['rom']['removed'] + pruned['submission']['removed'] == 1
    assert pruned['submission'] == {'removed': 0, 'freed': 0}
    stats = workflows['cache_stat']()['result']
    assert stats['dat']['entries'] == 0
    assert set(stats['submission']) == {'path', 'entries', 'size'}


def test_rom_cache_tools(workflows: dict[str, Callable[..., dict[str, Any]]], tmp_path: Path) -> None:
    '''A local ROM MUST be cached until it is deleted, and submitted files MUST NOT be cached.'''
    data = b'NES\x1a\x04\x01' + bytes(10 + 0x12000)
    path = tmp_path / 'game.nes'
    path.write_bytes(data)
    counts = ('entries', 'selection', 'content', 'metadata')
    submitted = workflows['rom_info'](data=base64.b64encode(data).decode(), filename='game.nes')['result']
    assert [workflows['cache_stat']()['result']['rom'][key] for key in counts] == [0, 0, 0, 0]
    results = [workflows['rom_info'](file_path=str(path))['result'] for _ in range(2)]
    assert results[0] == results[1]
    assert results[0]['hashes'] == submitted['hashes']
    assert [workflows['cache_stat']()['result']['rom'][key] for key in counts] == [3, 1, 1, 1]
    close_rom_caches()
    path.unlink()
    pruned = workflows['cache_prune'](check=True)['result']
    assert pruned['rom'] == {
        'removed': 3, 'freed': pruned['rom']['freed'], 'selection': 1, 'content': 1, 'metadata': 1, 'compacted': True, 'old-database': None,
    }


@pytest.mark.parametrize(('tool', 'target', 'message'), (
    ('cache_stat', 'frit.core.dat.diskcache.DiskCache.stat', 'Failed to read the DAT cache: unavailable'),
    ('cache_prune', 'frit.core.dat.diskcache.DiskCache.prune', 'Failed to prune the DAT cache: unavailable'),
    ('cache_prune', 'frit.frontend.mcp.tools.dat.delete_old_cache', 'Failed to prune the DAT cache: unavailable'),
))
def test_dat_cache_tool_errors(
    tool: str, target: str, message: str, workflows: dict[str, Callable[..., dict[str, Any]]], monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Errors of the DAT cache, including the one of older versions, MUST be reported as errors of the tool.'''
    def broken(*args: object) -> None:
        raise OSError('unavailable')

    monkeypatch.setattr(target, broken)
    with pytest.raises(ToolError, match=message):
        workflows[tool]()


@pytest.mark.parametrize(('tool', 'method'), (('cache_stat', 'stat'), ('cache_prune', 'prune')))
def test_rom_cache_tool_errors(
    tool: str, method: str, workflows: dict[str, Callable[..., dict[str, Any]]], monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''A ROM cache that cannot be used MUST be reported as an error of the tool.'''
    def fail(_cache: ROMDiskCache, **_options: object) -> None:
        raise sqlite3.OperationalError('broken')

    monkeypatch.setattr(ROMDiskCache, method, fail)
    with pytest.raises(ToolError, match='the ROM cache: broken'):
        workflows[tool]()


def test_rom_convert_and_dat_report(workflows: dict[str, Callable[..., dict[str, Any]]], tmp_path: Path) -> None:
    '''Convert an iNES ROM, then report matching and missing entries from an uploaded DAT.'''
    from zlib import crc32

    payload = bytes(24 * 1024)
    data = b'NES\x1a' + bytes((1, 1)) + bytes(10) + payload
    result = workflows['rom_convert'](
        'nintendo-entertainment-system-raw', data=base64.b64encode(data).decode('ascii'), filename='test.nes', format='ines',
    )
    assert base64.b64decode(result['result']) == payload

    roms = tmp_path / 'roms'
    roms.mkdir()
    (roms / 'test.nes').write_bytes(data)
    dat = (
        '<?xml version="1.0"?><datafile><header><name>Test</name></header>'
        f'<game name="Test"><rom name="test.nes" size="{len(data)}" crc="{crc32(data):08x}"/></game>'
        '<game name="Missing"><rom name="missing.nes" size="3" crc="352441c2"/></game></datafile>'
    )
    report = workflows['dat_report'](
        str(roms), dat_data=base64.b64encode(dat.encode()).decode('ascii'), dat_filename='test.dat', min_match='MISSING',
    )['result']
    assert report['errors'] == report['dat_errors'] == []
    matched, missing = json.loads(report['report'])['rows']
    assert matched['path'] == 'test.nes'
    assert matched['matches'][0]['entry'] == 'Test'
    assert missing == {'path': '', 'kind': 'MISSING', 'database': 'Test', 'entry': 'Missing'}



def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode('ascii')


def _two_track_disc() -> dict[str, str]:
    '''Return a synthetic 3DO BIN/CUE image with a data and an audio track, as a mapping of filenames to Base64 data.'''
    data = build_track()
    sheet = (
        'FILE "disc.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n'
        f'  TRACK 02 AUDIO\n    INDEX 01 00:00:{len(data) // RAW_SECTOR:02}\n'
    )
    return {'disc.cue': _b64(sheet.encode()), 'disc.bin': _b64(data + b'\x5a' * RAW_SECTOR * 4)}


def _sheet_files(sheet: bytes) -> list[str]:
    return [line.split('"')[1] for line in sheet.decode().splitlines() if line.startswith('FILE ')]


def test_multi_file_submission(workflows: dict[str, Callable[..., dict[str, Any]]]) -> None:
    '''Accept a ROM made of several files as one submission, with filename naming its primary file.'''
    files = _two_track_disc()
    info = workflows['rom_info'](files=files, filename='disc.cue', skip_hashes=True)['result']
    assert info['format'].endswith('(BIN/CUE)')
    assert info['tracks'] == 2

    with pytest.raises(ToolError, match='together with data or file_path'):
        workflows['rom_info'](data=files['disc.bin'], filename='disc.cue', files=files)
    with pytest.raises(ToolError, match='Specify filename'):
        workflows['rom_info'](files=files)
    with pytest.raises(ToolError, match='must be one of the submitted files'):
        workflows['rom_info'](files=files, filename='other.cue')


def test_rom_convert_multi_file_base64(workflows: dict[str, Callable[..., dict[str, Any]]]) -> None:
    '''Return every file of a multi-file output, and accept the result again as a submission.'''
    track = build_track()
    single = workflows['rom_convert']('3do-3do-cue', data=_b64(track), filename='disc.iso')['result']
    assert single['primary'] == 'output.cue'
    assert sorted(single['files']) == ['output.bin', 'output.cue']
    assert _sheet_files(base64.b64decode(single['files']['output.cue'])) == ['output.bin']
    back = workflows['rom_convert']('3do-3do-iso', files=single['files'], filename=single['primary'])
    assert base64.b64decode(back['result']) == track

    chd = workflows['rom_convert']('3do-3do-chd', files=_two_track_disc(), filename='disc.cue')['result']
    result = workflows['rom_convert']('3do-3do-cue', data=chd, filename='disc.chd')['result']
    names = _sheet_files(base64.b64decode(result['files'][result['primary']]))
    assert names == ['output (Track 01).bin', 'output (Track 02).bin']
    assert sorted(result['files']) == sorted([*names, 'output.cue'])
    assert base64.b64decode(result['files'][names[0]]) == track
    assert workflows['rom_convert']('3do-3do-chd', files=result['files'], filename=result['primary'])['result'] == chd


def test_rom_convert_options(workflows: dict[str, Callable[..., dict[str, Any]]]) -> None:
    '''Conversion options MUST be passed to the converter, and checked before the ROM is read.'''
    convert = workflows['rom_convert']
    layout = {'bin-layout': 'rom', 'line-ending': 'crlf'}
    chd = convert('3do-3do-chd', files=_two_track_disc(), filename='disc.cue', options={'codecs': []})['result']
    assert base64.b64decode(chd)[16:32] == bytes(16)
    result = convert('3do-3do-cue', data=chd, filename='disc.chd', options=layout)['result']
    assert sorted(result['files']) == ['output.bin', 'output.cue']
    assert b'\r\n' in base64.b64decode(result['files']['output.cue'])

    invalid: tuple[tuple[str, dict[str, object]], ...] = (
        ('3do-3do-cue', {'no-such': 1}), ('3do-3do-cue', {'bin-layout': ['rom']}), ('3do-3do-chd', {'codecs': ['cdxx']}),
    )
    for target, options in invalid:
        with pytest.raises(ToolError, match='Invalid options'):
            convert(target, data='', filename='disc.iso', options=options)
    with pytest.raises(ToolError, match='Conversion to unknown-raw is not supported'):
        convert('unknown-raw', data='', filename='disc.iso')


def test_rom_convert_source_dependent_options(workflows: dict[str, Callable[..., dict[str, Any]]]) -> None:
    '''Options that turn out to be unusable for the given ROM MUST be reported with the reason.'''
    convert = workflows['rom_convert']
    with pytest.raises(ToolError, match='multiple of 2448 bytes for this type of CHD'):
        convert('unknown-chd', files=_two_track_disc(), filename='disc.cue', format='unknown-cue', options={'hunk-size': 2048})
    with pytest.raises(ToolError, match='requires a GD-ROM image'):
        convert('unknown-chd', files=_two_track_disc(), filename='disc.cue', format='unknown-cue', options={'chd-type': 'gd'})


def test_rom_convert_multi_file_size_limit(tmp_path: Path) -> None:
    '''mcp.max-cat-size MUST limit the total size of the files of a multi-file output.'''
    track = build_track()
    tools = create_tools(Config.model_validate({
        'version': 1, 'concurrency': {'workers': 0}, 'cache': {'path': str(tmp_path / 'cache')},
        'mcp': {'local-files': False, 'max-cat-size': len(track) + 1},
    }))
    with pytest.raises(ToolError, match='exceeds mcp.max-cat-size'):
        tools['rom_convert']('3do-3do-cue', data=_b64(track), filename='disc.iso')
    assert isinstance(tools['rom_convert']('3do-3do-chd', data=_b64(track), filename='disc.iso')['result'], str)


def test_rom_convert_multi_file_local(workflows: dict[str, Callable[..., dict[str, Any]]], tmp_path: Path) -> None:
    '''Publish every file of a multi-file output, or none of them.'''
    out = tmp_path / 'out'
    out.mkdir()
    disc = {'disc.chd': workflows['rom_convert']('3do-3do-chd', files=_two_track_disc(), filename='disc.cue')['result']}
    names = ['converted (Track 01).bin', 'converted (Track 02).bin', 'converted.cue']

    (out / names[1]).write_bytes(b'existing')
    with pytest.raises(ToolError, match='Track 02'):
        workflows['rom_convert']('3do-3do-cue', files=disc, filename='disc.chd', output_path=str(out / 'converted.cue'))
    assert sorted(x.name for x in out.iterdir()) == [names[1]]
    (out / names[1]).unlink()

    calls: list[Path] = []
    real = util.publish_new_output

    def failing(temporary: Path, target: Path, **kwargs: Any) -> None:
        if target.parent == out:
            calls.append(target)
            if len(calls) == 2:
                raise OSError('publication failed')
        real(temporary, target, **kwargs)

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(util, 'publish_new_output', failing)
        with pytest.raises(ToolError, match='publication failed'):
            workflows['rom_convert']('3do-3do-cue', files=disc, filename='disc.chd', output_path=str(out / 'converted.cue'))
    assert list(out.iterdir()) == []

    result = workflows['rom_convert']('3do-3do-cue', files=disc, filename='disc.chd', output_path=str(out / 'converted.cue'))['result']
    assert result['path'] == str(out / 'converted.cue')
    assert [Path(each['path']).name for each in result['files']] == names
    assert sorted(x.name for x in out.iterdir()) == names
    assert all(each['size'] == Path(each['path']).stat().st_size for each in result['files'])
    assert _sheet_files((out / 'converted.cue').read_bytes()) == names[:2]
    assert (out / names[0]).read_bytes() == build_track()
    assert workflows['rom_info'](file_path=str(out / 'converted.cue'), skip_hashes=True)['result']['format'].endswith('(BIN/CUE)')


@pytest.mark.parametrize('extension', ('toml', 'json', 'yaml'))
def test_config_setup_serializes_nullable_settings(extension: str, tmp_path: Path) -> None:
    from frit.frontend.mcp._configuration import serialize_config, update_config

    path = tmp_path / f'config.{extension}'
    path.write_text(serialize_config({'version': 1, 'dats': 'old'}, extension))
    update_config(path, json.dumps({
        'dats': None, 'plugins': {'frit.core.file.patch': None, 'frit.core.formats': {'nintendo_wii': None}},
    }))
    if extension == 'toml':
        saved = tomllib.loads(path.read_text())
        assert 'dats' not in saved
        assert saved['plugins'] == {'frit.core.file.patch': False, 'frit.core.formats': {'nintendo_wii': False}}
    else:
        saved = (json.loads if extension == 'json' else yaml.safe_load)(path.read_text())
        assert saved['dats'] is None
        assert saved['plugins'] == {'frit.core.file.patch': None, 'frit.core.formats': {'nintendo_wii': None}}


def test_toml_config_setup_rejects_unrepresentable_null(tmp_path: Path) -> None:
    from frit.config import ConfigError
    from frit.frontend.mcp._configuration import update_config

    path = tmp_path / 'config.toml'
    original = 'version = 1\n'
    path.write_text(original)
    with pytest.raises(ConfigError, match=r'unknown.items\[0\]'):
        update_config(path, json.dumps({'plugins': {'frit.core.formats': {'unknown': {'items': [None]}}}}))
    assert path.read_text() == original



def test_toml_config_setup_can_clear_a_nullable_plugin_option(tmp_path: Path) -> None:
    from frit.frontend.mcp._configuration import update_config

    path = tmp_path / 'config.toml'
    path.write_text('version = 1\n[plugins."frit.core.formats".nintendo_ds]\n')
    update_config(path, json.dumps({'plugins': {'frit.core.formats': {'nintendo_ds': {'dsi_common_key': None}}}}))
    assert tomllib.loads(path.read_text())['plugins']['frit.core.formats']['nintendo_ds'] == {}


@pytest.mark.parametrize(('code', 'unsupported'), ((errno.EPERM, True), (errno.EOPNOTSUPP, True), (errno.EACCES, False)))
def test_output_file_without_links(
    code: int, unsupported: bool, workflows: dict[str, Callable[..., dict[str, Any]]], tmp_path: Path,
) -> None:
    '''Publication MUST fall back for unsupported links and clean up after other link errors.'''
    original = {'data': 'YWJj', 'filename': 'game.bin'}
    bps = workflows['patch_create']('bps', **original, target_data='YWJk', target_filename='changed.bin')['result']
    output = tmp_path / 'out' / 'patched.bin'
    output.parent.mkdir()

    def link(*args: object, **kwargs: object) -> None:
        raise OSError(code, os.strerror(code))

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(os, 'link', link)
        if unsupported:
            workflows['patch_apply'](**original, patch_data=bps, patch_filename='game.bps', output_path=str(output))
            assert output.read_bytes() == b'abd'
        else:
            with pytest.raises(ToolError, match=os.strerror(code)):
                workflows['patch_apply'](**original, patch_data=bps, patch_filename='game.bps', output_path=str(output))
    assert list(output.parent.iterdir()) == ([output] if unsupported else [])



@pytest.mark.parametrize('local_files', (True, False))
def test_configured_dats_paths(tmp_path: Path, local_files: bool) -> None:
    '''Without local files, cache_stat MUST leave out paths and dat_match MUST show configured DAT paths relative to them.'''
    from zlib import crc32

    rom = b'NES\x1a' + bytes((1, 1)) + bytes(10 + 24 * 1024)
    dats = tmp_path / 'dats'
    (dats / 'sub').mkdir(parents=True)
    (dats / 'sub' / 'test.dat').write_text(
        '<?xml version="1.0"?><datafile><header><name>Test</name></header><game name="Test">'
        f'<rom name="test.bin" size="{len(rom)}" crc="{crc32(rom):08x}"/></game></datafile>',
    )
    (dats / 'sub' / 'bad.dat').write_text('<?xml version="1.0"?><datafile><header>')
    tools = create_tools(Config.model_validate({
        'version': 1, 'concurrency': {'workers': 0}, 'cache': {'path': str(tmp_path / 'cache')}, 'dats': str(dats),
        'mcp': {'local-files': local_files},
    }))
    result = tools['dat_match'](data=base64.b64encode(rom).decode(), filename='game.nes')['result']
    assert result['matched'] is True
    bad = dats / 'sub' / 'bad.dat'
    assert [error['path'] for error in result['errors']] == [str(bad) if local_files else 'sub/bad.dat'.replace('/', os.sep)]
    stats = tools['cache_stat']()['result']
    assert ('path' in stats['dat']) is local_files
    assert ('path' in stats['submission']) is local_files
    assert ('path' in stats['rom']) is local_files

    single = create_tools(Config.model_validate({
        'version': 1, 'concurrency': {'workers': 0}, 'cache': {'path': str(tmp_path / 'cache')}, 'dats': str(bad),
        'mcp': {'local-files': local_files},
    }))
    with pytest.raises(ToolError) as error:
        single['dat_match'](data=base64.b64encode(rom).decode(), filename='game.nes', strict=True)
    assert (str(tmp_path) in str(error.value)) is local_files
    missing = create_tools(Config.model_validate({
        'version': 1, 'concurrency': {'workers': 0}, 'cache': {'path': str(tmp_path / 'cache')}, 'dats': str(tmp_path / 'none'),
        'mcp': {'local-files': local_files},
    }))
    with pytest.raises(ToolError, match='does not exist') as error:
        missing['dat_match'](data=base64.b64encode(rom).decode(), filename='game.nes')
    assert (str(tmp_path) in str(error.value)) is local_files


def test_format_ids_ignore_case(workflows: dict[str, Callable[..., dict[str, Any]]]) -> None:
    '''Format ID arguments MUST be matched ignoring case, as in the CLI.'''
    for kind, format_id in (('rom', 'nes'), ('patch', 'ips'), ('container', 'zip'), ('dat', 'logiqx')):
        expected = workflows[f'{kind}_format_info'](format_id)['result']
        assert workflows[f'{kind}_format_info'](format_id.upper())['result'] == expected
    original = {'data': 'YWJj', 'filename': 'game.bin'}
    bps = workflows['patch_create']('BPS', **original, target_data='YWJk', target_filename='changed.bin')['result']
    patch = {'patch_data': bps, 'patch_filename': 'game.bps'}
    assert workflows['patch_apply'](**original, format='BPS', **patch)['result'] == 'YWJk'
    archive = workflows['container_create']('ZIP', **original)['result']
    assert workflows['container_ls'](data=archive, filename='game.zip', format='ZIP')['result'] == [{'name': 'game.bin', 'type': 'file'}]
    detected = workflows['patch_format_detect'](data=bps, filename='game.bps', formats=['BPS'])['result']
    assert 'bps' in detected
