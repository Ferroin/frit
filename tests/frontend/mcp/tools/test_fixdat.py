# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the MCP tool that writes DATs of missing files.'''

from typing import TYPE_CHECKING, Any
lazy import inspect

lazy from threading import Event

import pytest
lazy import anyio

lazy from click.testing import CliRunner
lazy from mcp.server.mcpserver.exceptions import ToolError

from tests.frontend.mcp.helpers import JobServer
lazy import frit.frontend.mcp.tools.fixdat as fixdat_module

lazy from frit.core.dat.collection import DatabaseCollection
lazy from frit.core.dat.write import DATConversionError
lazy from frit.frontend._common import fixdat as common
lazy from frit.frontend.cli.core import CLI
lazy from tests.frontend.mcp.helpers import TIMEOUT, call, finished
lazy from tests.helpers import require_permissions, synthetic_gb_rom

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path
    from typing import Self

    from mcp import Client


class Server(JobServer):
    '''A server with a library that holds the first of two games in the DAT `dat`.'''
    __slots__ = ('output',)

    def __init__(self: Self, directory: Path) -> None:
        super().__init__(directory)
        self.output = directory / 'fixdats'
        self.library.write('game.gb', synthetic_gb_rom(0))
        self.library.dat('dat', {'Game': {'game.gb': synthetic_gb_rom(0)}, 'Other': {'other.gb': synthetic_gb_rom(0x80)}})
        self.configure()

    def arguments(self: Self, **arguments: Any) -> dict[str, Any]:
        return {
            'source': str(self.library.roms), 'output_path': str(self.output), 'dats': [str(self.library.dats)], 'raw_fallback': True,
            **arguments,
        }

    def fixdat(self: Self, **arguments: Any) -> dict[str, Any]:
        '''Run a job to its end, and return its status.'''
        return self.run(lambda client: call(client, 'dat_fixdat', self.arguments(wait=True, **arguments)))

    def usage_error(self: Self, **arguments: Any) -> str:
        '''Return the error of a call that MUST fail without starting a job.'''
        error = self.call_error('dat_fixdat', self.arguments(**arguments))
        assert self.controller._MCPServerController__tool_state.jobs._JobManager__job is None  # type: ignore[attr-defined]
        return error


def _entries(directory: Path) -> list[dict[str, list[str]]]:
    '''Return the names of the files in each fixdat by game.'''
    return [{entry.name: [item.name for item in entry.items] for entry in database} for database in DatabaseCollection.scan(directory)]


@pytest.fixture
def server(tmp_path: Path) -> Iterator[Server]:
    server = Server(tmp_path)
    yield server
    server.close()


@pytest.mark.parametrize('workers', (0, pytest.param(2, marks=pytest.mark.sandbox_unsafe)))
def test_fixdat(workers: int, server: Server) -> None:
    '''CUJ 3: a job MUST write a fixdat that `dat_match` matches a found file with, with the same entries as that of the command.'''
    server.close()
    server.workers = workers
    server.configure()

    async def scenario(client: Client) -> None:
        started = await call(client, 'dat_fixdat', server.arguments())
        assert (started['reason'], started['summary']) == (None, None)
        status = await finished(client, started['job_id'])
        assert (status['state'], status['phase'], status['completed'], status['total']) == ('done', 'write', 1, 1)
        dat, = status['summary']['dats']
        assert (dat['status'], dat['files_missing'], dat['games_uncheckable'], status['summary']['stopped']) == ('written', 1, 0, None)

        found = server.library.write('new/found.gb', synthetic_gb_rom(0x80))
        matched = await call(client, 'dat_match', {'dat_path': dat['path'], 'file_path': str(found)})
        assert [(match['entry'], match['kind']) for match in matched['matches']] == [('Other', 'EXACT')]
        found.unlink()

    server.run(scenario)
    other = server.directory / 'other'
    result = CliRunner().invoke(CLI, ('dat', 'fixdat', '--dat', str(server.library.dats), str(server.library.roms), str(other)))
    assert result.exit_code == 0, result.output
    assert _entries(server.output) == _entries(other) == [{'Other': ['other.gb']}]


def test_options(server: Server) -> None:
    '''The arguments MUST have the effect of the options of the command.'''
    server.library.dat('absent', {'Game': {'x': b'x'}, 'Left out': {'y': b'y'}})
    (server.library.dats / 'sizes.dat').write_text(
        '<?xml version="1.0"?><datafile><header><name>sizes</name></header>'
        '<game name="Game"><rom name="a" size="1"/><rom name="b" size="1"/></game></datafile>', encoding='utf-8',
    )
    summary = server.fixdat(
        dat_format='logiqx-xml', flags={'doctype': False}, skip_absent_dats=True, match_hashes=['sha1'], autopatch=False, raw_fallback=False,
        filters={'filter_regex_exclude': ['^Left']}, exclude_rom_formats=['unknown-cue'], exclude_patch_formats=['ips'],
        exclude_container_formats=['rar'], exclude_dat_formats=['fdat'],
    )['summary']

    assert [(dat['name'], dat['status'], dat['filtered'], dat['games_uncheckable']) for dat in summary['dats']] == [
        ('absent', 'skipped', 1, 0), ('dat', 'written', 0, 0), ('sizes', 'unchecked', 0, 1),
    ]
    path, = server.output.iterdir()
    assert '<!DOCTYPE' not in path.read_text(encoding='utf-8')
    settings = summary['settings']
    assert (settings['match_hashes'], settings['autopatch'], settings['raw_fallback']) == (['sha1'], False, False)
    for kind, name in (('rom', 'unknown-cue'), ('patch', 'ips'), ('container', 'rar'), ('dat', 'fdat')):
        assert name in settings[f'exclude_{kind}_formats']


def test_configured_dats(server: Server) -> None:
    '''Without dats and db_ids, the configured DATs MUST be used once they are cached, and there MUST be some.'''
    assert 'dats or db_ids' in server.usage_error(dats=None)
    server.close()
    server.configure(f"dats: '{server.library.dats}'\n")
    assert [dat['status'] for dat in server.fixdat(dats=None)['summary']['dats']] == ['written']
    assert [dat['status'] for dat in server.fixdat(dats=['default'], output_path=str(server.directory / 'b'))['summary']['dats']] == ['written']


def test_databases(server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Managed databases MUST be loaded as other tools load them, and an error of one MUST fail the job.'''
    monkeypatch.setattr(fixdat_module, '_database_collection', lambda db_id: DatabaseCollection.scan(server.library.dats))
    assert server.fixdat(dats=None, db_ids=['redump'])['summary']['dats'][0]['status'] == 'written'

    def fail(db_id: str) -> None:
        raise ToolError('Fetch it with the db_update tool.')

    monkeypatch.setattr(fixdat_module, '_database_collection', fail)
    status = server.fixdat(dats=['db:redump'], output_path=str(server.directory / 'other'))
    assert (status['state'], status['summary']) == ('failed', None)
    assert 'db_update tool' in status['reason']


@pytest.mark.parametrize(('phase', 'state'), (('scanning', 'cancelled'), ('writing', 'done')))
def test_cancel(phase: str, state: str, server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A job MUST write nothing if it is cancelled before it writes, and else finish. Other jobs MUST be refused while it runs.'''
    entered, release = Event(), Event()
    original = getattr(fixdat_module._Frontend, phase)

    def begin(frontend: object, *args: object) -> object:
        result = original(frontend, *args)
        entered.set()
        assert release.wait(TIMEOUT)
        return result

    monkeypatch.setattr(fixdat_module._Frontend, phase, begin)

    async def scenario(client: Client) -> None:
        job_id = (await call(client, 'dat_fixdat', server.arguments()))['job_id']
        assert await anyio.to_thread.run_sync(entered.wait, TIMEOUT)

        for name, arguments in (
            ('dat_fixdat', server.arguments()),
            ('dat_generate', {'source': str(server.library.roms), 'output_path': str(server.directory / 'new.dat')}),
            ('manage', {'source': str(server.library.roms), 'target': str(server.directory / 'target'), 'dats': ['none']}),
        ):
            second = await client.call_tool(name, arguments)
            assert second.is_error
            assert job_id in str(second.content)

        assert (await call(client, 'job_cancel', {'job_id': job_id}))['state'] == 'cancelling'
        release.set()
        assert (await finished(client, job_id))['state'] == state

    server.run(scenario)
    assert server.output.exists() is (state == 'done')


def test_failures(server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A job that cannot read its source or its DATs, or cannot write, MUST fail with the reason.'''
    def convert(*_: object, **__: object) -> None:
        raise DATConversionError('Not possible')

    with monkeypatch.context() as patch:
        patch.setattr(common, 'convert_collection', convert)
        status = server.fixdat()
        assert (status['state'], status['reason'], status['summary']) == ('failed', 'Could not make the fixdats: Not possible', None)

    require_permissions(server.directory)
    server.library.roms.chmod(0)
    try:
        status = server.fixdat()
    finally:
        server.library.roms.chmod(0o755)
    assert status['state'] == 'failed'
    assert 'Could not make the fixdats: Cannot read' in status['reason']

    (server.library.dats / 'dat.dat').write_text('<?xml version="1.0"?><datafile><game name="cut">', encoding='utf-8')
    status = server.fixdat()
    assert status['state'] == 'failed'
    assert 'dat.dat' in status['reason']
    assert not server.output.exists()


@pytest.mark.parametrize(('arguments', 'message'), (
    ({'dat_format': 'nope'}, 'nope'),
    ({'flags': {'nope': 1}}, 'nope'),
    ({'match_hashes': ['nope']}, 'nope'),
    ({'filters': {'filter_regex': ['(']}}, 'Invalid filters'),
    ({'dats': None, 'db_ids': ['no-such']}, 'Unknown database'),
    ({'db_ids': ['redump']}, 'cannot be given together'),
    ({'dats': ['none']}, 'a source DAT is needed'),
    ({'dats': ['missing.dat']}, 'missing.dat'),
    ({'source': 'missing'}, 'missing'),
))
def test_usage_errors(arguments: dict[str, Any], message: str, server: Server) -> None:
    '''Arguments that cannot be used MUST be errors of the call, and MUST NOT start a job.'''
    assert message in server.usage_error(**arguments)
    assert 'output_path: ' in server.usage_error(output_path=str(server.library.roms))


def test_local_files(server: Server) -> None:
    '''The tool MUST NOT be offered without local files, and MUST refuse calls if that changes after it was looked up.'''
    tool = server.controller._MCPServerController__tools['dat_fixdat']  # type: ignore[attr-defined]
    server.write_config('mcp:\n  local-files: false\n')

    async def scenario(_client: Client) -> None:
        assert await server.controller.reload()
        assert 'dat_fixdat' not in {tool.name for tool in await server.controller.server.list_tools()}

        with pytest.raises(Exception, match=r'dat_fixdat requires mcp\.local-files'):
            await tool(None, 'a', 'b')

    server.run(scenario)


def test_description(server: Server) -> None:
    '''The description MUST have no indented lines, which some clients show as code.'''
    tool = server.controller._MCPServerController__tools['dat_fixdat']  # type: ignore[attr-defined]
    assert not any(line.startswith(' ') for line in (inspect.getdoc(tool) or ' ').splitlines())
