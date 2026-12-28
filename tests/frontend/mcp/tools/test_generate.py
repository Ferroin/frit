# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the MCP tool that generates DATs.'''

from typing import TYPE_CHECKING, Any
lazy import inspect
lazy import json

lazy from threading import Event

import pytest
lazy import anyio

from tests.frontend.mcp.helpers import JobServer
lazy import frit.frontend._common.generate as common
lazy import frit.frontend.mcp.tools._job as job_module
lazy import frit.frontend.mcp.tools.generate as generate_module

lazy from frit.frontend.mcp._jobs import Job
lazy from tests.frontend.mcp.helpers import TIMEOUT, call, finished
lazy from tests.helpers import synthetic_gb_rom, synthetic_sms_rom

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path
    from typing import Self

    from mcp import Client


class Server(JobServer):
    '''A server with a library that holds the ROM game.gb, and other.sms in an archive.'''
    __slots__ = ('output',)

    def __init__(self: Self, directory: Path) -> None:
        super().__init__(directory)
        self.output = directory / 'out.dat'
        self.library.write('game.gb', synthetic_gb_rom(0))
        self.library.zip('pack.zip', {'other.sms': synthetic_sms_rom()})
        self.configure()

    def arguments(self: Self, **arguments: Any) -> dict[str, Any]:
        return {'source': str(self.library.roms), 'output_path': str(self.output), **arguments}

    def generate(self: Self, **arguments: Any) -> dict[str, Any]:
        '''Run a job to its end, and return its status.'''
        return self.run(lambda client: call(client, 'dat_generate', self.arguments(wait=True, **arguments)))

    def usage_error(self: Self, **arguments: Any) -> str:
        '''Return the error of a call that MUST fail without starting a job.'''
        error = self.call_error('dat_generate', self.arguments(**arguments))
        assert self.controller._MCPServerController__tool_state.jobs._JobManager__job is None  # type: ignore[attr-defined]
        return error


class PhaseGate:
    '''Holds a job when it begins one of its phases until `release` is set. `entered` is set when it does.'''
    __slots__ = ('entered', 'release')

    def __init__(self: Self, monkeypatch: pytest.MonkeyPatch, phase: str) -> None:
        self.entered = Event()
        self.release = Event()
        original = getattr(generate_module._Frontend, phase)

        def begin(frontend: object, *args: object) -> object:
            result = original(frontend, *args)
            self.entered.set()
            assert self.release.wait(TIMEOUT)
            return result

        monkeypatch.setattr(generate_module._Frontend, phase, begin)


@pytest.fixture
def server(tmp_path: Path) -> Iterator[Server]:
    server = Server(tmp_path)
    yield server
    server.close()


@pytest.mark.parametrize('workers', (0, pytest.param(2, marks=pytest.mark.sandbox_unsafe)))
def test_generate(workers: int, server: Server) -> None:
    '''CUJ 1: the DAT MUST be written by a job, and MUST match its source with the other tools.'''
    server.close()
    server.workers = workers
    server.configure()

    async def scenario(client: Client) -> None:
        started = await call(client, 'dat_generate', server.arguments(header={'name': 'Mine', 'author': 'Me'}))
        assert (started['reason'], started['summary']) == (None, None)
        status = await finished(client, started['job_id'])
        assert (status['state'], status['phase'], status['completed'], status['total']) == ('done', 'write', 1, 1)
        summary = status['summary']
        assert (summary['entries'], summary['errors'], summary['left_out'], summary['stopped']) == (2, [], [], None)
        assert (summary['reports'][0]['name'], summary['reports'][0]['format']) == ('Mine', 'fdat')

        report = await call(client, 'dat_report', {'directory': str(server.library.roms), 'dat_path': str(server.output)})
        assert {row['matches'][0]['kind'] for row in json.loads(report['report'])['rows']} == {'EXACT'}
        assert report['reported'] == 2

    server.run(scenario)


def test_options(server: Server) -> None:
    '''The arguments MUST have the effect of the options of the command.'''
    server.library.write('notes.xyz', b'text')
    server.output.mkdir()
    summary = server.generate(
        dat_format='logiqx-xml', flags={'doctype': False}, hashes=['crc32'], split_by_platform=True, raw_fallback=True, autopatch=False,
        include_extensions=['gb', '.xyz', 'sms'], exclude_extensions=['sms'], header={'name': 'Mine', 'version': '1'},
        filters={'filter_regex_exclude': ['^nothing$']},
    )['summary']
    assert summary['entries'] == 2
    assert [report['name'] for report in summary['reports']] == ['Mine - Nintendo Game Boy', 'Mine - Unknown']
    (path, _) = sorted(server.output.iterdir())
    text = path.read_text(encoding='utf-8')
    assert '<version>1</version>' in text
    assert 'crc=' in text
    assert 'sha1=' not in text
    assert '<!DOCTYPE' not in text
    assert (summary['settings']['autopatch'], summary['match_options']['raw_fallback']) == (False, True)

    second = str(server.directory / 'second.dat')
    assert server.generate(filters={'filter_regex': ['^other$']}, output_path=second)['summary']['entries'] == 1


@pytest.mark.parametrize(('phase', 'expected'), (
    ('scanning', ('scan', None)),
    ('hashing', ('hash', 2)),
    ('writing', ('write', 1)),
))
def test_cancel(phase: str, expected: tuple[str, int | None], server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A job MUST stop in each phase without writing anything, and other jobs MUST be refused while it runs.'''
    gate = PhaseGate(monkeypatch, phase)

    async def scenario(client: Client) -> None:
        job_id = (await call(client, 'dat_generate', server.arguments()))['job_id']
        assert await anyio.to_thread.run_sync(gate.entered.wait, TIMEOUT)
        status = await call(client, 'job_status', {'job_id': job_id})
        assert (status['state'], status['phase'], status['total']) == ('running', *expected)

        for name, arguments in (
            ('dat_generate', server.arguments()),
            ('manage', {'source': str(server.library.roms), 'target': str(server.directory / 'target'), 'dats': ['none']}),
        ):
            second = await client.call_tool(name, arguments)
            assert second.is_error
            assert job_id in str(second.content)

        assert (await call(client, 'job_cancel', {'job_id': job_id}))['state'] == 'cancelling'
        gate.release.set()
        status = await finished(client, job_id)
        assert (status['state'], status['reason'], status['summary']['stopped']) == ('cancelled', 'job-cancel', 'cancelled')
        assert status['summary']['reports'] == []

    server.run(scenario)
    assert not server.output.exists()
    assert server.generate()['summary']['entries'] == 2


def test_wait_progress(server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    '''With wait, progress MUST increase over the phases, and name the phase.'''
    monkeypatch.setattr(job_module, '_PROGRESS_INTERVAL', 0.01)
    advance = Job.advance
    reported = Event()
    reports: list[tuple[float, float | None, str | None]] = []

    def advance_and_wait(job: Job) -> None:
        reported.clear()
        advance(job)
        assert reported.wait(TIMEOUT)

    async def progress(value: float, total: float | None, message: str | None) -> None:
        reports.append((value, total, message))
        reported.set()

    async def scenario(client: Client) -> None:
        status = await call(client, 'dat_generate', server.arguments(wait=True), progress_callback=progress)
        assert status['state'] == 'done'
        assert await call(client, 'job_status', {'job_id': status['job_id']}) == status

    # The job is held after each step until it was reported, so the reports do not depend on when the progress is polled. It MUST NOT
    # be held at the start of a phase, which is not reported if the last step before it was, as the progress is still the same.
    monkeypatch.setattr(Job, 'advance', advance_and_wait)
    server.run(scenario)
    scanned = len(reports) - 3
    assert scanned > 0
    assert reports == [
        *((count, None, f'Scanning the source: {count} paths checked') for count in range(1, scanned + 1)),
        (scanned + 1, scanned + 2, 'Hashing ROMs: 1 of 2 done'),
        (scanned + 2, scanned + 2, 'Hashing ROMs: 2 of 2 done'),
        (scanned + 3, scanned + 3, 'Writing files: 1 of 1 done'),
    ]


def test_failed_files(server: Server, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A job MUST be done with the errors in its summary and in the log if ROMs were left out.'''
    server.library.write('disc.cue', b'FILE "missing.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n')
    status = server.generate()
    assert (status['state'], status['summary']['entries']) == ('done', 2)
    (game,) = status['summary']['left_out']
    assert game['path'].endswith('disc.cue')

    monkeypatch.setattr(common, 'describe_views', lambda *_: ())
    summary = server.generate(output_path=str(server.directory / 'second.dat'))['summary']
    assert (summary['entries'], len(summary['left_out'])) == (0, 3)
    assert 'Failed to process' in caplog.text


def test_write_error(server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A job that cannot write its DAT MUST fail with the reason.'''
    def fail(*_args: object, **_options: object) -> None:
        raise OSError(28, 'No space left on device')

    monkeypatch.setattr(generate_module, 'run_generate', fail)
    status = server.generate()
    assert (status['state'], status['summary']) == ('failed', None)
    assert 'Could not generate the DAT' in status['reason']
    assert 'No space left on device' in status['reason']


def test_nothing_to_list(server: Server) -> None:
    '''A job that finds nothing to list MUST end without a DAT.'''
    status = server.generate(include_extensions=['zzz'])
    assert (status['state'], status['summary']['reports'], status['summary']['entries']) == ('done', [], 0)
    assert not server.output.exists()


@pytest.mark.parametrize(('arguments', 'message'), (
    ({'dat_format': 'nope'}, 'nope'),
    ({'flags': {'nope': 1}}, 'nope'),
    ({'hashes': ['nope']}, 'nope'),
    ({'filters': {'filter_regex': ['(']}}, 'Invalid filters'),
    ({'filters': {'filter_category_regex': ['x']}}, 'filter_category_regex'),
    ({'filters': {'no_device': True}}, 'no_device'),
    ({'header': {'nope': 'x'}}, 'nope'),
    ({'source': 'missing'}, 'missing'),
))
def test_usage_errors(arguments: dict[str, Any], message: str, server: Server) -> None:
    '''Arguments that cannot be used MUST be errors of the call, and MUST NOT start a job.'''
    assert message in server.usage_error(**arguments)


def test_archives(server: Server) -> None:
    '''Archives MUST be listed as files if asked for, and MUST match with the arguments in the summary.'''
    summary = server.generate(archives='files')['summary']
    options = summary['match_options']
    assert (summary['entries'], options) == (2, {'exclude_container_formats': ['zip'], 'raw_fallback': True})

    async def scenario(client: Client) -> None:
        target = server.directory / 'target'
        status = await call(client, 'manage', {
            'source': str(server.library.roms), 'target': str(target), 'dats': [str(server.output)], 'wait': True, 'dir_dat_name': False,
            **options,
        })
        assert status['summary']['games_written'] == 2
        assert (target / 'pack.zip').read_bytes() == (server.library.roms / 'pack.zip').read_bytes()

    server.run(scenario)
    source = str(server.library.roms / 'pack.zip' / 'x')
    server.library.zip('pack.zip', {'x/other.sms': synthetic_sms_rom()})
    assert 'not in an archive' in server.call_error('dat_generate', server.arguments(archives='files', source=source, output_path='second.dat'))


def test_canonical_form(server: Server) -> None:
    '''ROMs MUST be listed without their headers if asked for.'''
    server.library.write('nes.nes', b'NES\x1a\1\1' + bytes(10) + bytes(0x6000))
    summary = server.generate(form='canonical', include_extensions=['nes'])['summary']
    assert (summary['entries'], summary['settings']['form'], summary['stored_instead']) == (1, 'canonical', [])
    assert '24576' in server.output.read_text(encoding='utf-8')


def test_source_in_archive(server: Server) -> None:
    '''The source MAY be a directory in an archive.'''
    server.library.zip('set.zip', {'a/one.gb': synthetic_gb_rom(1), 'b/two.gb': synthetic_gb_rom(2)})
    source = server.library.roms / 'set.zip'
    assert server.generate(source=str(source / 'a'))['summary']['entries'] == 1
    assert 'does not exist' in server.call_error('dat_generate', server.arguments(source=str(source / 'c')))


def test_existing_output(server: Server) -> None:
    '''An existing file MUST NOT be replaced.'''
    server.output.write_bytes(b'old')
    assert 'exists' in server.usage_error()
    assert server.output.read_bytes() == b'old'


def test_local_files(server: Server) -> None:
    '''The tool MUST NOT be offered without local files, and MUST refuse calls if that changes after it was looked up.'''
    tool = server.controller._MCPServerController__tools['dat_generate']  # type: ignore[attr-defined]
    server.write_config('mcp:\n  local-files: false\n')

    async def scenario(_client: Client) -> None:
        assert await server.controller.reload()
        assert 'dat_generate' not in {tool.name for tool in await server.controller.server.list_tools()}

        with pytest.raises(Exception, match=r'dat_generate requires mcp\.local-files'):
            await tool(None, 'a', 'b')

    server.run(scenario)


def test_description(server: Server) -> None:
    '''The description MUST have no indented lines, which some clients show as code.'''
    tool = server.controller._MCPServerController__tools['dat_generate']  # type: ignore[attr-defined]
    assert not any(line.startswith(' ') for line in (inspect.getdoc(tool) or ' ').splitlines())
