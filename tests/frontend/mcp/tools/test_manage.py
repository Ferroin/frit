# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the MCP tools that start and control jobs.'''

from typing import TYPE_CHECKING, Any
lazy import errno
lazy import inspect

import pytest
lazy import anyio

lazy from mcp import Client

from tests.frontend.mcp.helpers import JobServer
lazy import frit.frontend.mcp.tools._job as job_module
lazy import frit.frontend.mcp.tools.manage as manage_module

lazy from frit.core.dat.collection import DatabaseCollection
lazy from frit.core.plugin import active_plugin_manager
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.types.exceptions import FRITException
lazy from frit.core.util import ReflinkUnsupported
lazy from frit.frontend._common import write
lazy from tests.frontend.mcp.helpers import TIMEOUT, CopyGate, call, finished, gate_workers
lazy from tests.helpers import synthetic_gb_rom, synthetic_gba_rom, synthetic_n64_rom

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path
    from typing import Self



class Server(JobServer):
    '''A server with a library of the games A, with one file, and B, with two.'''
    __slots__ = ('target',)

    def __init__(self: Self, directory: Path) -> None:
        super().__init__(directory)
        games = {'A': {'a': b'1'}, 'B': {'x': b'2', 'y': b'3'}}
        self.library.dat('dat', games)
        for items in games.values():
            for data in items.values():
                self.library.write(data.decode(), data)
        self.target = directory / 'target'
        self.configure()

    def arguments(self: Self, **arguments: Any) -> dict[str, Any]:
        return {'source': str(self.library.roms), 'target': str(self.target), 'dats': [str(self.library.dats)], **arguments}

    def manage(self: Self, **arguments: Any) -> dict[str, Any]:
        '''Run a job to its end, and return its status.'''
        return self.run(lambda client: call(client, 'manage', self.arguments(wait=True, **arguments)))

    def error(self: Self, name: str = 'manage', **arguments: Any) -> str:
        '''Return the error of a call that MUST fail.'''
        return self.call_error(name, self.arguments(**arguments) if name == 'manage' else arguments)

    def files(self: Self) -> list[str]:
        return sorted(path.relative_to(self.target).as_posix() for path in self.target.rglob('*') if path.is_file())


async def stopping(client: Client, job_id: str) -> None:
    '''Wait until a job was told to stop.'''
    for _ in range(1000):
        if (await call(client, 'job_status', {'job_id': job_id}))['state'] != 'running':
            return
        await anyio.sleep(0.01)
    pytest.fail('The job was not cancelled')


@pytest.fixture
def server(tmp_path: Path) -> Iterator[Server]:
    server = Server(tmp_path)
    yield server
    server.close()


def test_job_cache_phase(server: Server) -> None:
    '''A full pre-load reaches the cache phase after the outputs are written.'''
    status = server.manage(cache_preload='full')
    assert status['state'] == 'done'
    assert status['phase'] == 'cache'
    assert status['summary']['files_written'] == 3
    assert status['summary']['cache_reused'] <= status['summary']['cache_preloaded']


def test_job(server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A job MUST be followed by its ID while other tools can be used, and its result kept until another is started.'''
    gate = CopyGate(monkeypatch)

    async def scenario(client: Client) -> None:
        started = await call(client, 'manage', server.arguments())
        job_id = started['job_id']
        assert (started['reason'], started['summary']) == (None, None)
        assert await anyio.to_thread.run_sync(gate.entered.wait, TIMEOUT)

        status = await call(client, 'job_status', {'job_id': job_id})
        assert status == {
            'job_id': job_id, 'state': 'running', 'reason': None, 'phase': 'write', 'completed': 0, 'total': 3, 'summary': None,
        }
        assert 'nes' in str((await client.call_tool('rom_format_list', {})).structured_content)

        second = await client.call_tool('manage', server.arguments())
        assert second.is_error
        assert job_id in str(second.content)

        gate.release.set()
        status = await finished(client, job_id)
        assert (status['state'], status['reason'], status['completed'], status['total']) == ('done', None, 3, 3)
        assert status['summary']['games_written'] == 2
        assert await call(client, 'job_status', {'job_id': job_id}) == status
        assert await call(client, 'job_cancel', {'job_id': job_id}) == status

        following = await call(client, 'manage', server.arguments(wait=True))
        assert following['summary']['files_present'] == 3
        assert (await client.call_tool('job_status', {'job_id': job_id})).is_error

    server.run(scenario)
    assert server.files() == ['dat/B/x', 'dat/B/y', 'dat/a']


def test_cancel(server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    '''job_cancel MUST stop the job, whose summary says what was not done, and another run MUST complete it.'''
    gate = CopyGate(monkeypatch)

    async def scenario(client: Client) -> None:
        job_id = (await call(client, 'manage', server.arguments()))['job_id']
        assert await anyio.to_thread.run_sync(gate.entered.wait, TIMEOUT)
        assert (await call(client, 'job_cancel', {'job_id': job_id}))['reason'] == 'job-cancel'
        status = await finished(client, job_id)
        assert (status['state'], status['reason'], status['summary']['stopped']) == ('cancelled', 'job-cancel', 'cancelled')
        assert status['summary']['files_not_attempted'] == 3

    server.run(scenario)
    assert server.files() == []
    gate.release.set()
    assert server.manage()['summary']['files_written'] == 3


@pytest.mark.sandbox_unsafe
def test_workers(server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A job in worker processes MUST be followed, cancelled in the middle of a copy, and completed by another through the tools.'''
    entered, release = gate_workers(monkeypatch)
    server.workers = 2
    server.configure()

    async def scenario(client: Client) -> None:
        job_id = (await call(client, 'manage', server.arguments()))['job_id']
        assert await anyio.to_thread.run_sync(entered.wait, TIMEOUT)
        status = await call(client, 'job_status', {'job_id': job_id})
        assert (status['state'], status['phase'], status['completed'], status['total']) == ('running', 'write', 0, 3)

        assert (await call(client, 'job_cancel', {'job_id': job_id}))['reason'] == 'job-cancel'
        status = await finished(client, job_id)
        assert (status['state'], status['reason'], status['summary']['stopped']) == ('cancelled', 'job-cancel', 'cancelled')
        assert status['summary']['files_not_attempted'] == 3
        assert server.files() == []

        release.set()
        job_id = (await call(client, 'manage', server.arguments()))['job_id']
        status = await finished(client, job_id)
        assert (status['state'], status['reason'], status['summary']['files_written']) == ('done', None, 3)

    server.run(scenario)
    assert server.files() == ['dat/B/x', 'dat/B/y', 'dat/a']


def test_wait_progress(server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    '''With wait, progress MUST be reported in increasing order, and the result MUST be that of job_status.'''
    monkeypatch.setattr(job_module, '_PROGRESS_INTERVAL', 0.01)
    gate = CopyGate(monkeypatch)
    reports: list[tuple[float, str | None]] = []

    async def progress(value: float, _total: float | None, message: str | None) -> None:
        reports.append((value, message))
        gate.release.set()

    async def scenario(client: Client) -> None:
        status = await call(client, 'manage', server.arguments(wait=True), progress_callback=progress)
        assert status['state'] == 'done'
        assert await call(client, 'job_status', {'job_id': status['job_id']}) == status

    server.run(scenario)
    values = [value for value, _ in reports]
    assert values
    assert values == sorted(set(values))
    assert all(message is not None and message.startswith(('Writing', 'Scanning')) for _, message in reports)


def test_progress_message() -> None:
    '''The message MUST name the phase, with the total only where it is known.'''
    from frit.frontend.mcp._jobs import JobPhase, JobState, JobStatus

    def message(phase: JobPhase, total: int | None) -> str:
        return job_module._progress_message(JobStatus(
            job_id='', state=JobState.RUNNING, reason=None, phase=phase, completed=2, total=total, earlier=0, summary=None,
        ))

    assert message(JobPhase.SCAN, None) == 'Scanning the source: 2 paths checked'
    assert message(JobPhase.HASH, 5) == 'Hashing ROMs: 2 of 5 done'
    assert message(JobPhase.WRITE, 5) == 'Writing files: 2 of 5 done'


def test_wait_abandoned(server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A job MUST continue if the client that waits for it gives up.'''
    gate = CopyGate(monkeypatch)
    jobs = server.controller._MCPServerController__tool_state.jobs  # type: ignore[attr-defined]

    async def scenario(client: Client) -> None:
        async with anyio.create_task_group() as group:
            group.start_soon(client.call_tool, 'manage', server.arguments(wait=True))
            assert await anyio.to_thread.run_sync(gate.entered.wait, TIMEOUT)
            group.cancel_scope.cancel()

        # The client never got the ID.
        job_id = jobs._JobManager__job.job_id
        assert (await call(client, 'job_status', {'job_id': job_id}))['state'] == 'running'
        gate.release.set()
        assert (await finished(client, job_id))['state'] == 'done'

    server.run(scenario)


def test_reload(server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A reload MUST cancel the job with that reason, unless the configuration is invalid, and running it again MUST complete it.'''
    gate = CopyGate(monkeypatch)

    async def scenario(client: Client) -> None:
        job_id = (await call(client, 'manage', server.arguments()))['job_id']
        assert await anyio.to_thread.run_sync(gate.entered.wait, TIMEOUT)

        server.config_file.write_text('version: 99\n', encoding='utf-8')
        assert not await server.controller.reload()
        assert (await call(client, 'job_status', {'job_id': job_id}))['state'] == 'running'

        server.write_config('mcp:\n  max-cat-size: 4096\n')
        assert await server.controller.reload()
        status = await call(client, 'job_status', {'job_id': job_id})
        assert (status['state'], status['reason']) == ('cancelled', 'reload')

        gate.release.set()
        assert (await call(client, 'manage', server.arguments(wait=True)))['summary']['files_written'] == 3

    server.run(scenario)


def test_reload_waits(server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    '''While a reload waits for the job to stop, other tools MUST answer, and no job MUST start.'''
    from threading import Event

    entered, release = Event(), Event()

    def block(*_: object) -> bytes:
        entered.set()
        assert release.wait(TIMEOUT)
        return b''

    monkeypatch.setattr('frit.frontend._common.write._pass_block', block)

    async def scenario(client: Client) -> None:
        job_id = (await call(client, 'manage', server.arguments(reflink='never')))['job_id']
        assert await anyio.to_thread.run_sync(entered.wait, TIMEOUT)

        async with anyio.create_task_group() as group:
            group.start_soon(server.controller.reload)
            await stopping(client, job_id)
            assert not (await client.call_tool('rom_format_list', {})).is_error
            assert 'being reloaded' in str((await client.call_tool('manage', server.arguments())).content)
            release.set()

        assert (await call(client, 'job_status', {'job_id': job_id}))['reason'] == 'reload'

    server.run(scenario)


def test_local_files(server: Server) -> None:
    '''The tools MUST NOT be offered without local files, and MUST refuse calls if that changes after they were looked up.'''
    tools = server.controller._MCPServerController__tools  # type: ignore[attr-defined]
    server.write_config('mcp:\n  local-files: false\n')

    async def scenario(client: Client) -> None:
        names = {'manage', 'job_status', 'job_cancel'}
        assert names <= {tool.name for tool in await server.controller.server.list_tools()}
        assert await server.controller.reload()
        assert not names & {tool.name for tool in await server.controller.server.list_tools()}

        for name, arguments in (('job_status', ('0',)), ('job_cancel', ('0',)), ('manage', (None, 'a', 'b'))):
            with pytest.raises(Exception, match=rf'{name} requires mcp\.local-files'):
                await tools[name](*arguments)

    server.run(scenario)


def test_usage_errors(server: Server) -> None:
    '''Arguments that cannot be used MUST be errors of the call, and MUST NOT start a job.'''
    rom = str(server.library.roms / '1')
    assert 'Not a directory' in server.error(source=rom)
    assert 'Not a directory' in server.error(target=rom)
    assert 'inside' in server.error(target=str(server.library.roms / 'target'))
    assert 'cannot be given together' in server.error(db_ids=['redump'])
    assert 'Unknown database' in server.error(dats=None, db_ids=['no-such'])
    assert 'missing' in server.error(dats=[str(server.directory / 'missing')])
    assert 'none' in server.error(dats=['none', 'db:redump'])
    assert 'without a DAT' in server.error(dats=['none'], filters={'no_device': True})
    assert 'Invalid filters' in server.error(filters={'filter_regex': ['(']})
    assert 'nope' in server.error(match_hashes=['nope'])
    assert 'overwrite' in server.error(overwrite='sometimes')
    assert 'dir_mirror and dir_dat_mirror cannot be used together' in server.error(dir_mirror=True, dir_dat_mirror=True)
    assert 'dir_letter_count cannot be used without dir_letter' in server.error(dir_letter_count=2)
    assert 'between' in server.error(dir_letter=True, dir_letter_count=0)
    assert 'dir_game_subdir' in server.error(dir_game_subdir='some')
    assert 'without a DAT' in server.error(dats=['none'], dir_dat_mirror=True)
    assert 'without a DAT' in server.error(dats=['none'], dir_dat_description=True)
    assert 'Unknown job' in server.error('job_status', job_id='0')
    assert 'Unknown job' in server.error('job_cancel', job_id='0')
    assert not server.target.exists()


def test_options(server: Server) -> None:
    '''The options MUST have the effect of those of the command.'''
    only_a: dict[str, Any] = {'filters': {'filter_regex': ['^A$']}, 'dir_dat_name': False}
    assert server.manage(**only_a)['summary']['files_written'] == 1
    assert server.files() == ['a']
    (server.target / 'a').write_bytes(b'?')
    assert server.manage(**only_a)['summary']['files_replaced'] == 0
    assert server.manage(**only_a, overwrite='mismatch')['summary']['files_replaced'] == 1
    assert (server.target / 'a').read_bytes() == b'1'

    server.library.write('game.gb', synthetic_gb_rom(0))
    server.target = server.directory / 'formats'
    assert server.manage(dats=['none'])['summary']['files_written'] == 1
    assert server.files() == ['Nintendo Game Boy/game.gb']
    assert server.manage(dats=['none'], raw_fallback=True)['summary']['files_written'] == 3
    server.target = server.directory / 'excluded'
    assert server.manage(dats=['none'], exclude_rom_formats=['gb'])['summary']['files_written'] == 0


def test_folders(server: Server) -> None:
    '''Each option for folders MUST have the effect of that of the command.'''
    server.library.dat('sub/more', {'C': {'c': b'4'}}, description='About')
    server.library.write('in/4', b'4')
    cases: tuple[tuple[dict[str, Any], str], ...] = (
        ({'dir_mirror': True}, 'in/more/c'),
        ({'dir_dat_mirror': True}, 'sub/more/c'),
        ({'dir_dat_name': False}, 'c'),
        ({'dir_dat_description': True}, 'more/About/c'),
        ({'dir_letter': True}, 'more/C/c'),
        ({'dir_game_subdir': 'always'}, 'more/C/c'),
        ({'dir_game_subdir': 'never'}, 'more/c'),
        (
            {'dir_dat_mirror': True, 'dir_dat_description': True, 'dir_letter': True, 'dir_letter_count': 2, 'dir_game_subdir': 'always'},
            'sub/more/About/CA/C/c',
        ),
    )
    for number, (options, expected) in enumerate(cases):
        server.target = server.directory / f'folders{number}'
        assert server.manage(filters={'filter_regex': ['^C$']}, **options)['summary']['files_written'] == 1
        assert server.files() == [expected]


def test_template(server: Server) -> None:
    '''The template MUST select the folders, and one that is not valid MUST be an error of the call.'''
    server.library.dat('more', {'C (USA, Europe)': {'c': b'4'}})
    server.library.write('4', b'4')
    selected: dict[str, Any] = {'filters': {'filter_regex': ['^C']}}
    assert server.manage(**selected, dir_template='{region}')['summary']['games_written'] == 1
    assert server.files() == ['EUR/c', 'USA/c']
    server.target = server.directory / 'named'
    server.manage(**selected, dir_template='x', dir_dat_name=True)
    assert server.files() == ['x/more/c']
    assert 'unknown token {genre}' in server.error(dir_template='{genre}')
    assert 'without a DAT' in server.error(dats=['none'], dir_template='{datVersion}')


def test_configured_dats(server: Server) -> None:
    '''Without dats and db_ids, the configured DATs MUST be used if there are any, and otherwise none.'''
    assert server.manage(dats=None)['summary']['files_written'] == 0
    server.controller._MCPServerController__tool_state.close()  # type: ignore[attr-defined]
    server.configure(f"dats: '{server.library.dats}'\n")
    assert server.manage(dats=None)['summary']['files_written'] == 3
    server.target = server.directory / 'default'
    assert server.manage(dats=['default'])['summary']['files_written'] == 3


def test_databases(server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Managed databases MUST be loaded as other tools load them, and an error of one MUST fail the job.'''
    from mcp.server.mcpserver.exceptions import ToolError

    loaded: list[str] = []

    def load(db_id: str) -> DatabaseCollection:
        loaded.append(db_id)
        if len(loaded) > 2:
            raise ToolError('Fetch it with the db_update tool.')
        return DatabaseCollection.scan(server.library.dats)

    monkeypatch.setattr(manage_module, '_database_collection', load)
    assert server.manage(dats=None, db_ids=['redump'])['summary']['files_written'] == 3
    assert server.manage(dats=['db:redump'])['summary']['files_present'] == 3
    status = server.manage(dats=['db:redump'])
    assert (status['state'], status['summary']) == ('failed', None)
    assert 'db_update tool' in status['reason']
    assert loaded == ['redump'] * 3


def test_write_errors(server: Server, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Files that cannot be written MUST be logged and listed in the summary of a job that is done.'''
    def fail(*_: object) -> bytes:
        raise FRITException('Damaged')

    monkeypatch.setattr('frit.frontend._common.write._pass_block', fail)
    status = server.manage(reflink='never')
    assert status['state'] == 'done'
    assert {error['error'] for error in status['summary']['errors']} == {'Damaged'}
    assert 'Damaged' in caplog.text


def test_descriptions(server: Server) -> None:
    '''The descriptions MUST have no indented lines, which some clients show as code.'''
    tools = server.controller._MCPServerController__tools  # type: ignore[attr-defined]

    for name in ('manage', 'job_status', 'job_cancel'):
        assert not any(line.startswith(' ') for line in (inspect.getdoc(tools[name]) or ' ').splitlines())


def test_containers(server: Server) -> None:
    '''The arguments for archives MUST have the effect of the options of the command.'''
    server.library.dat('dat', {'A': {'a': b'1'}, 'B': {'b.iso': b'2'}})
    options: dict[str, Any] = {'dir_dat_name': False, 'container': 'zip', 'container_flags': {'type': 'zip'}}
    assert server.manage(**options, container_exclude=['*.ISO'], copy_containers='none')['summary']['files_written'] == 2
    assert server.files() == ['A.zip', 'b.iso']

    (server.target / 'A.zip').write_bytes(b'damaged')
    options['container_exclude_regex'] = ['iso$']
    assert server.manage(**options)['summary']['files_present'] == 2
    assert server.manage(**options, overwrite='invalid')['summary']['files_replaced'] == 1


def test_container_errors(server: Server) -> None:
    '''Arguments for archives that cannot be used MUST be errors of the call.'''
    assert 'copy_containers cannot be used without container' in server.error(copy_containers='none')
    assert 'container_flags cannot be used without container' in server.error(container_flags={'type': 'zip'})
    assert 'copy_containers' in server.error(container='zip', copy_containers='some')
    assert 'Unknown container format' in server.error(container='no-such')
    assert 'must be one of' in server.error(container='zip', container_flags={'type': 'other'})
    assert 'cannot be combined' in server.error(container='rvzstd', container_flags={'type': 'zip'})
    assert 'regular expression' in server.error(container='zip', container_flags={'type': 'zip'}, container_exclude_regex=['('])
    assert not server.target.exists()


def test_convert(server: Server) -> None:
    '''ROMs MUST be converted as given by the argument, and a conversion that is not supported MUST be an error of the call.'''
    rom = synthetic_n64_rom(swapped=True)
    server.library.write('rom.v64', rom)
    server.library.dat('n64', {'Zelda': {'zelda.v64': rom}})
    summary = server.manage(convert={'nintendo-64-byte-swapped': 'nintendo-64-native'})['summary']

    assert (summary['files_written'], summary['not_converted']) == (4, 0)
    assert (server.target / 'n64' / 'Zelda.z64').read_bytes() == synthetic_n64_rom()
    assert 'is not supported' in server.error(convert={'nintendo-64-native': 'sega-dreamcast-cue'})
    assert 'Unknown ROM format' in server.error(convert={'nintendo-64-native': 'no-such'})


def test_convert_options(server: Server, get_test_data: Callable[[str], Path]) -> None:
    '''Conversion options MUST be used for a format, or for a pair of formats, and invalid ones MUST be an error of the call.'''
    (server.library.roms / 'Disc.chd').write_bytes(get_test_data('dreamcast-synthetic.chd').read_bytes())
    chd, cue = 'sega-dreamcast-chd', 'sega-dreamcast-cue'
    options = {cue: {'line-ending': 'crlf', 'bin-layout': 'session'}, f'{chd}={cue}': {'bin-layout': 'rom'}}
    server.manage(dats=['none'], convert={chd: cue}, convert_options=options)

    sheet, = server.target.rglob('*.cue')
    assert sheet.read_bytes().count(b'FILE') == 1
    assert b'\r\n' in sheet.read_bytes()
    assert 'no conversion uses' in server.error(convert={chd: cue}, convert_options={chd: {'codecs': []}})
    assert 'Unknown conversion option' in server.error(convert={chd: cue}, convert_options={cue: {'no-such': 1}})
    assert 'Invalid options' in server.error(convert={chd: cue}, convert_options={cue: {'bin-layout': ['rom']}})


@pytest.mark.parametrize(('options', 'ending'), (({}, True), ({'line-ending': None}, False)))
def test_convert_options_null(
    options: dict[str, None], ending: bool, server: Server, get_test_data: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''A null option MUST select the default of the format instead of the configured one, in all tools that convert ROMs.'''
    source = server.library.roms / 'Disc.chd'
    source.write_bytes(get_test_data('dreamcast-synthetic.chd').read_bytes())
    chd, cue = 'sega-dreamcast-chd', 'sega-dreamcast-cue'
    provider = active_plugin_manager().format_provider(FORMAT_REGISTRY[cue])
    assert provider is not None
    # The plugin is shared with other tests, and is not loaded again for the configuration of this server.
    monkeypatch.setattr(type(provider.config), 'conversion_defaults', lambda *_: {'line-ending': 'crlf'})
    output = server.target.with_name('output.cue')

    async def convert(client: Client) -> None:
        arguments = {'output_format': cue, 'file_path': str(source), 'output_path': str(output), 'options': options}
        result = await client.call_tool('rom_convert', arguments)
        assert not result.is_error, result.content

    server.run(convert)
    server.manage(dats=['none'], convert={chd: cue}, convert_options={cue: options})

    sheet, = server.target.rglob('*.cue')
    for path in (output, sheet):
        assert (b'\r\n' in path.read_bytes()) is ending


@pytest.mark.parametrize(('arguments', 'untrimmed'), (({}, True), ({'untrim': True}, True), ({'untrim': False}, False)))
def test_untrim(arguments: dict[str, bool], untrimmed: bool, server: Server) -> None:
    '''A trimmed ROM MUST be written as its full dump unless this is turned off, and the summary MUST count it.'''
    used = synthetic_gba_rom(0x4000) + b'\x5a' * 0x4000
    full = used.ljust(0x20000, b'\xff')
    server.library.write('trimmed.gba', used)
    server.library.dat('gba', {'Game': {'game.gba': full}})
    summary = server.manage(**arguments)['summary']

    assert (summary['files_untrimmed'], summary['files_kept_trimmed']) == (int(untrimmed), int(not untrimmed))
    assert (server.target / 'gba' / 'game.gba').read_bytes() == (full if untrimmed else used)


def test_reflink(server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Reflinks MUST be tried as given by the argument.'''
    def unsupported(source: Path, target: Path) -> None:
        raise ReflinkUnsupported(errno.EOPNOTSUPP, 'Not supported')

    monkeypatch.setattr(write, 'reflink_file', unsupported)
    assert len(server.manage(reflink='always')['summary']['errors']) == 2
    monkeypatch.setattr(write, 'reflink_file', lambda source, target: pytest.fail('A reflink was tried'))
    assert server.manage(reflink='never')['summary']['files_written'] == 3
    assert 'reflink' in server.error(reflink='some')


def _write_packages(server: Server) -> None:
    '''Write two DOSBox Pure packages whose overlays differ, but get the same name.'''
    games = {}
    for name in ('one', 'two'):
        server.library.zip(f'{name}/pack.dosc', {'SAVE.DAT': name.encode()})
        games[name] = {f'Pack.{name}': server.library.zip(f'{name}/pack.dosz', {'GAME.EXE': name.encode()}).read_bytes()}
    server.library.dat('dat', games)


def test_auxiliary_files(server: Server) -> None:
    '''Auxiliary files MUST be selected as with the CLI, and the summary MUST count them and say why any were left out.'''
    _write_packages(server)

    async def scenario(client: Client) -> dict[str, Any]:
        started = await call(client, 'manage', server.arguments())
        return await finished(client, started['job_id'])

    summary = server.run(scenario)['summary']
    assert (summary['files_written'], summary['auxiliary_written'], summary['auxiliary_skipped']) == (2, 1, 1)
    warning, = summary['auxiliary_warnings']
    assert 'already needs the path' in warning
    assert server.files() == ['dat/Pack.dosc', 'dat/Pack.one', 'dat/Pack.two']

    status = server.manage(dir_game_subdir='multi-aux', overwrite='always')
    assert (status['completed'], status['total'], status['summary']['auxiliary_written']) == (4, 4, 2)
    assert {'dat/one/Pack.dosc', 'dat/two/Pack.dosc'} <= set(server.files())
    assert server.manage(auxiliary_files=['none'], overwrite='always')['summary']['auxiliary_written'] == 0


@pytest.mark.parametrize('value', ([], [''], ['none', 'dosc'], ['-all']))
def test_bad_auxiliary_files(value: list[str], server: Server) -> None:
    '''A list of auxiliary files that is not valid MUST be an error of the call.'''
    assert 'auxiliary_files: ' in server.error(auxiliary_files=value)
    assert not server.target.exists()


@pytest.mark.parametrize(('settings', 'result'), (
    ({}, 'kept'), ({'strip_headers': 'always'}, 'stripped'), ({'match_headered': False}, None),
))
def test_header_options(settings: dict[str, Any], result: str | None, server: Server, get_test_data: Callable[[str], Path]) -> None:
    '''The MCP manage tool MUST pass both header settings and report what it writes.'''
    stored = get_test_data('240pee.nes').read_bytes()
    server.library.write('source.nes', stored)
    server.library.dat('headerless', {'Game': {'bare.nes': stored[16:]}})
    summary = server.manage(**settings)['summary']
    target = server.target / 'headerless' / 'bare.nes'
    assert (summary['files_header_kept'], summary['files_header_stripped']) == (int(result == 'kept'), int(result == 'stripped'))
    if result is None:
        assert not target.exists()
    else:
        assert target.read_bytes() == (stored if result == 'kept' else stored[16:])
